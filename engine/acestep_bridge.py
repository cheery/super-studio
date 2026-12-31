"""ACE-Step 1.5 Stage 5 Dual-LoRA & 2B Turbo `AudioEngine` bridge (`engine/acestep_bridge.py`).

Enforces all harvested `~/daw` v1 traps:
- **T01**: Auto-prepends `[Chorus]` for sung Finnish vocal requests without an explicit section tag.
- **T03**: Resolves instrument adapters (`stage2_turbo_super` / `stage2_xl_super`) for `role="instrument"`,
  never defaulting non-vocal instruments to vocal LoRAs.
- **T04**: Runs pre-render Finnish syllable-to-note alignment (`align_lyrics_to_notes`) and attaches
  overflow warnings to `RenderResult.warnings`.
- **T06**: Serializes GPU execution behind a threading lock so concurrent 4B XL renders never collide
  on 28 GB Intel Arc XPU.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import SUPER_INSTRUMENT_INSTRUCTION
from .audio_io import ensure_stereo_f32, read_audio_file, write_audio_file
from .eval import measure_chroma_fidelity, measure_pitch_fidelity
from .finnish import align_lyrics_to_notes
from .guide_synth import render_notes_to_guide
from .protocol import RenderRequest, RenderResult, phrase_notes_to_guide_notes
from .registry import ResolvedAdapter, resolve_adapter

_DEFAULT_VOCAL_ADAPTER = "stage5_fi_vocal_xl"
_DEFAULT_INSTRUMENT_ADAPTER = "stage2_xl_super"
_TAG_PREFIX_RE = re.compile(r"^\s*\[[^\]]+\]")

_DEFAULT_PYTHON_CANDIDATES = (
    Path.home() / "miniforge3" / "envs" / "acestep" / "bin" / "python3",
    Path.home() / "daw" / ".venvs" / "inpainter" / "bin" / "python",
)

# T06: Single-GPU render lock (28 GB Intel Arc XPU fits only one 4B XL process at a time)
_GPU_RENDER_LOCK = threading.Lock()

WorkerExecutorFn = Callable[[dict[str, Any]], dict[str, Any]]


def resolve_acestep_python(explicit: Path | str | None = None) -> Path:
    if explicit is not None:
        return Path(explicit)
    for env_key in ("SUPER_STUDIO_ACESTEP_PYTHON", "SUPER_INSTRUMENT_PYTHON", "INPAINTER_PYTHON"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return Path(val).expanduser()
    for cand in _DEFAULT_PYTHON_CANDIDATES:
        if cand.exists():
            return cand
    return Path(sys.executable)


def format_vocal_lyrics(lyrics_text: str, *, default_tag: str = "[Chorus]") -> str:
    """Enforce T01: ensure sung vocal lyrics start with a bracketed section tag (default `[Chorus]`)."""
    cleaned = lyrics_text.strip()
    if not cleaned:
        return "[Instrumental]"
    if _TAG_PREFIX_RE.match(cleaned):
        return cleaned
    return f"{default_tag}\n{cleaned}"


class AceStepEngine:
    """Pluggable `AudioEngine` bridging Super Studio to local ACE-Step 1.5 + Dual-LoRA packs."""

    engine_id = "acestep"

    def __init__(
        self,
        *,
        python_executable: Path | str | None = None,
        worker_script: Path | str | None = None,
        search_roots: list[Path] | None = None,
        allow_download: bool = True,
        executor: WorkerExecutorFn | None = None,
        persistent: bool = True,
    ) -> None:
        self.python_executable = resolve_acestep_python(python_executable)
        self.worker_script = (
            Path(worker_script)
            if worker_script is not None
            else Path(__file__).resolve().parent / "acestep_worker.py"
        )
        self.search_roots = search_roots
        self.allow_download = allow_download
        self._executor = executor
        self._persistent = persistent
        self._proc: subprocess.Popen[str] | None = None

    def _resolve_voice_adapter(self, request: RenderRequest) -> ResolvedAdapter:
        ref = request.model_ref.strip()
        if not ref:
            # T03: Separate vocal vs. instrument LoRA defaults strictly
            ref = _DEFAULT_VOCAL_ADAPTER if request.voice_role == "vocal" else _DEFAULT_INSTRUMENT_ADAPTER
        return resolve_adapter(
            ref,
            search_roots=self.search_roots,
            allow_download=self.allow_download,
        )

    def build_worker_job(
        self,
        request: RenderRequest,
        *,
        guide_audio_path: Path,
        output_path: Path,
        duration_sec: float,
        target_samples: int,
        prefix_samples: int = 0,
        prefix_sec: float = 0.0,
    ) -> tuple[dict[str, Any], ResolvedAdapter, tuple[str, ...]]:
        """Resolve adapter, apply T01/T03/T04 guardrails, and build the worker job JSON payload."""
        adapter = self._resolve_voice_adapter(request)
        rec = dict(adapter.spec.recommended_params)
        overrides = dict(request.params or {})
        warnings: list[str] = []

        is_vocal = request.voice_role == "vocal"
        if is_vocal:
            # T04: Pre-render Finnish syllable-to-note alignment check
            align = align_lyrics_to_notes(request.lyrics_text, request.phrase_notes)
            warnings.extend(align.warnings)
            default_tag = str(rec.get("default_tag", "[Chorus]"))
            formatted_lyrics = format_vocal_lyrics(request.lyrics_text, default_tag=default_tag)
            vocal_language = request.language or "fi"
            is_spoken = formatted_lyrics.lstrip().lower().startswith("[spoken")
            default_decoder_scale = float(
                rec.get("spoken_decoder_scale", 0.70) if is_spoken else rec.get("decoder_scale", 0.82)
            )
            default_cfg = float(
                rec.get("spoken_guidance_scale", 2.4) if is_spoken else rec.get("guidance_scale", 2.6)
            )
        else:
            formatted_lyrics = "[Instrumental]"
            vocal_language = "unknown"
            default_decoder_scale = float(rec.get("decoder_scale", 1.0))
            default_cfg = float(rec.get("guidance_scale", 1.0 if "turbo" in adapter.spec.base_model else 2.0))

        steps = int(overrides.get("steps", rec.get("steps", 32 if is_vocal else 8)))
        guidance_scale = float(overrides.get("guidance_scale", default_cfg))
        lora_scale = float(overrides.get("decoder_scale", overrides.get("lora_scale", default_decoder_scale)))
        lyric_lora_scale = float(overrides.get("lyric_lora_scale", rec.get("lyric_lora_scale", 1.0)))
        shift = float(overrides.get("shift", rec.get("shift", 3.0)))
        use_adg = bool(overrides.get("use_adg", rec.get("use_adg", "turbo" not in adapter.spec.base_model)))

        job: dict[str, Any] = {
            "guide_audio_path": str(guide_audio_path),
            "output_path": str(output_path),
            "reference_audio_path": str(request.reference_audio_path) if request.reference_audio_path else None,
            "repainting_start": float(prefix_sec),
            "repainting_end": float(prefix_sec + duration_sec),
            "prefix_samples": int(prefix_samples),
            "target_samples": int(target_samples),
            "config_path": str(overrides.get("config_path", adapter.spec.base_model)),
            "lora_path": str(adapter.path),
            "lora_scale": lora_scale,
            "lyric_lora_scale": lyric_lora_scale,
            "instruction": str(overrides.get("instruction", SUPER_INSTRUMENT_INSTRUCTION)),
            "caption": request.caption or f"solo expressive {request.voice_name}",
            "lyrics": formatted_lyrics,
            "vocal_language": vocal_language,
            "bpm": float(request.bpm),
            "keyscale": request.key,
            "steps": steps,
            "guidance_scale": guidance_scale,
            "use_adg": use_adg,
            "shift": shift,
            "seed": int(request.seed),
            "device": str(overrides.get("device", "auto")),
        }
        return job, adapter, tuple(warnings)

    def _run_worker_subprocess(self, job: dict[str, Any]) -> dict[str, Any]:
        if self._executor is not None:
            return self._executor(job)

        if not self.python_executable.exists():
            raise FileNotFoundError(
                f"ACE-Step Python interpreter not found at {self.python_executable}. "
                "Set SUPER_STUDIO_ACESTEP_PYTHON."
            )

        payload_line = json.dumps(job, ensure_ascii=False) + "\n"
        if self._persistent:
            if self._proc is None or self._proc.poll() is not None:
                self._proc = subprocess.Popen(
                    [str(self.python_executable), str(self.worker_script), "--serve"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                )
            assert self._proc.stdin is not None and self._proc.stdout is not None
            self._proc.stdin.write(payload_line)
            self._proc.stdin.flush()
            resp_line = self._proc.stdout.readline()
            if not resp_line:
                self.close()
                raise RuntimeError("ACE-Step persistent worker exited unexpectedly")
            return json.loads(resp_line)

        proc = subprocess.run(
            [str(self.python_executable), str(self.worker_script)],
            input=payload_line,
            capture_output=True,
            text=True,
            check=False,
        )
        if not proc.stdout.strip():
            raise RuntimeError(f"ACE-Step worker failed (rc={proc.returncode}): {proc.stderr[-500:]}")
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def close(self) -> None:
        """Cleanly terminate any warm persistent subprocess worker."""
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
                self._proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                self._proc.kill()
            finally:
                self._proc = None

    def render(self, request: RenderRequest) -> RenderResult:
        """Render a `RenderRequest` via ACE-Step 1.5 (serialized behind T06 GPU lock)."""
        guide_notes, core_duration_sec = phrase_notes_to_guide_notes(
            request.phrase_notes,
            bpm=request.bpm,
            length_bars=request.length_bars,
            beats_per_bar=request.beats_per_bar,
        )
        tail_sec = max(0.0, float((request.params or {}).get("tail_sec", 0.0)))
        duration_sec = core_duration_sec + tail_sec
        guide_audio = render_notes_to_guide(guide_notes, duration_sec, sample_rate=request.sample_rate)
        core_samples = max(1, int(round(core_duration_sec * request.sample_rate)))
        target_samples = len(guide_audio)

        with tempfile.TemporaryDirectory(prefix="super-studio-acestep-") as tmpdir:
            tmp = Path(tmpdir)
            guide_wav = tmp / "guide.wav"
            out_wav = tmp / "output.wav"

            composite = guide_audio
            prefix_samples = 0
            prefix_sec = 0.0
            if request.prefix_audio_path and request.prefix_audio_path.is_file():
                pref, _ = read_audio_file(request.prefix_audio_path, target_sr=request.sample_rate)
                max_pref = int(round(5.0 * request.sample_rate))
                if len(pref) > max_pref:
                    pref = pref[-max_pref:]
                if len(pref) >= int(round(0.5 * request.sample_rate)):
                    composite = np.concatenate([pref, guide_audio], axis=0)
                    prefix_samples = len(pref)
                    prefix_sec = float(prefix_samples) / float(request.sample_rate)

            write_audio_file(guide_wav, composite, request.sample_rate)
            job, adapter, warnings = self.build_worker_job(
                request,
                guide_audio_path=guide_wav,
                output_path=out_wav,
                duration_sec=duration_sec,
                target_samples=target_samples,
                prefix_samples=prefix_samples,
                prefix_sec=prefix_sec,
            )

            # T06: Never run concurrent 4B XL renders on 28 GB Arc XPU
            with _GPU_RENDER_LOCK:
                resp = self._run_worker_subprocess(job)

            if not resp.get("ok"):
                raise RuntimeError(f"ACE-Step worker error: {resp.get('error', 'unknown')}")

            rendered_path = Path(str(resp.get("output_path", out_wav)))
            audio, sr = read_audio_file(rendered_path, target_sr=request.sample_rate)
            audio = ensure_stereo_f32(audio)

        # Apply smooth half-cosine release tail fade so overhang dissolves seamlessly over the next section
        actual_dur_sec = float(len(audio)) / float(sr)
        actual_tail_sec = round(max(0.0, actual_dur_sec - core_duration_sec), 4) if tail_sec > 0.0 else 0.0
        if actual_tail_sec > 0.05:
            fade_s = min(0.30, actual_tail_sec * 0.45)
            fade_n = min(len(audio) // 2, int(round(fade_s * sr)))
            if fade_n > 1:
                t = np.linspace(0.0, np.pi, fade_n, dtype=np.float32)
                curve = (0.5 * (1.0 + np.cos(t)))[:, None]
                audio = audio.copy()
                audio[-fade_n:] *= curve

        eval_len = min(len(guide_audio), len(audio), core_samples)
        pitch_metrics = measure_pitch_fidelity(guide_audio[:eval_len], audio[:eval_len], sample_rate=sr)
        chroma_metrics = measure_chroma_fidelity(guide_audio[:eval_len], audio[:eval_len], sample_rate=sr)
        metrics: dict[str, Any] = {
            "oct_fold": pitch_metrics["within_1_semitone_octave_folded"],
            "within_1_semitone": pitch_metrics["within_1_semitone"],
            "median_cents_err": pitch_metrics["median_cents_err"],
            "chroma_cosine": chroma_metrics["chroma_cosine"],
        }
        for timing_key in ("warm_hit", "load_sec", "gen_sec", "total_sec", "device"):
            if timing_key in resp:
                metrics[timing_key] = resp[timing_key]

        return RenderResult(
            audio=audio,
            sample_rate=sr,
            duration_sec=round(actual_dur_sec, 4),
            engine_id=self.engine_id,
            model_ref=adapter.name,
            tail_sec=actual_tail_sec,
            resolved_params={
                "config_path": job["config_path"],
                "lora_scale": job["lora_scale"],
                "lyric_lora_scale": job["lyric_lora_scale"],
                "steps": job["steps"],
                "guidance_scale": job["guidance_scale"],
                "use_adg": job["use_adg"],
                "shift": job["shift"],
                "tail_sec": actual_tail_sec,
                "lyrics_tag_applied": job["lyrics"].splitlines()[0] if request.voice_role == "vocal" else "[Instrumental]",
            },
            metrics=metrics,
            warnings=warnings,
        )
