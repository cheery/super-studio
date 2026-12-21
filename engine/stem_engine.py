"""Pluggable `StemSynthEngine` (`AudioEngine`) bridging Super Studio to our ~58.5M Stem Synth (`WRK-007-light`).

Features:
  - Pure-Python checkpoint resolution (`resolve_stem_checkpoint`), zero top-level `torch` import.
  - Persistent warm `--serve` worker (`engine/stem_worker.py`) in `< 1.2 GB` VRAM — runs
    CONCURRENTLY alongside `FinnishSVSEngine` (`79M`) on local Intel Arc XPU / CUDA / CPU!
  - Native `tail_sec` release overhang and automatic long-form seamless chunking (`> 22 s`).
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

from .audio_io import ensure_stereo_f32, read_audio_file
from .eval import measure_chroma_fidelity, measure_pitch_fidelity
from .guide_synth import render_notes_to_guide
from .protocol import RenderRequest, RenderResult, phrase_notes_to_guide_notes
from .stem_planner import STEM_INST_TO_ID, resolve_stem_instrument
from .svs_engine import default_svs_search_roots, resolve_svs_checkpoint, resolve_svs_python

DEFAULT_STEM_MODEL_REF = "stem_synth_v1"
_LEGACY_INST_MODEL_ALIASES = frozenset(STEM_INST_TO_ID) | frozenset({"piano_ballad", "upright_bass", "strings_ensemble"})

StemExecutorFn = Callable[[dict[str, Any]], dict[str, Any]]

_STEM_RENDER_LOCK = threading.Lock()


def resolve_stem_checkpoint(
    ref: str = "",
    *,
    search_roots: list[Path] | None = None,
) -> tuple[Path, str]:
    """Resolve a stem synth checkpoint ref/path to `(checkpoint_path, canonical_name)`.

    Legacy or misconfigured voices that stored an instrument class (e.g. ``"cello"``)
    in ``model_ref`` automatically fall back to ``stem_synth_v1`` (`BUG-025`).
    """
    cleaned = ref.strip() or DEFAULT_STEM_MODEL_REF
    roots = search_roots if search_roots is not None else default_svs_search_roots()
    try:
        return resolve_svs_checkpoint(cleaned, search_roots=roots)
    except FileNotFoundError:
        if cleaned.lower() in _LEGACY_INST_MODEL_ALIASES:
            return resolve_svs_checkpoint(DEFAULT_STEM_MODEL_REF, search_roots=roots)
        raise


class StemSynthEngine:
    """Pluggable `AudioEngine` for Super Studio's lightweight ~58.5M polyphonic MIDI-to-Stem synthesizer."""

    engine_id = "stem_synth"

    def __init__(
        self,
        *,
        python_executable: Path | str | None = None,
        worker_script: Path | str | None = None,
        search_roots: list[Path] | None = None,
        executor: StemExecutorFn | None = None,
        persistent: bool = True,
    ) -> None:
        self.python_executable = resolve_svs_python(python_executable)
        self.worker_script = (
            Path(worker_script)
            if worker_script is not None
            else Path(__file__).resolve().parent / "stem_worker.py"
        )
        self.search_roots = search_roots
        self._executor = executor
        self._persistent = persistent
        self._proc: subprocess.Popen[str] | None = None

    def build_worker_job(
        self,
        request: RenderRequest,
        *,
        output_path: Path,
        core_duration_sec: float,
    ) -> tuple[dict[str, Any], str]:
        ckpt_path, model_name = resolve_stem_checkpoint(request.model_ref, search_roots=self.search_roots)
        guide_notes, _ = phrase_notes_to_guide_notes(
            request.phrase_notes, bpm=request.bpm, length_bars=request.length_bars
        )
        p = dict(request.params or {})
        ref_low = request.model_ref.strip().lower()
        ref_inst = ref_low if ref_low in _LEGACY_INST_MODEL_ALIASES else ""
        inst_raw = str(p.get("instrument", "")).strip() or ref_inst or f"{request.voice_name} {request.caption}"
        inst_class = resolve_stem_instrument(inst_raw)
        tail_sec = max(0.0, float(p.get("tail_sec", 1.5)))

        job: dict[str, Any] = {
            "checkpoint_path": str(ckpt_path),
            "output_path": str(output_path),
            "device": str(p.get("device", "auto")),
            "core_duration_sec": round(float(core_duration_sec), 4),
            "tail_sec": round(tail_sec, 4),
            "instrument": inst_class,
            "sample_rate": int(request.sample_rate),
            "steps": int(p.get("steps", 24)),
            "guidance_scale": float(p.get("guidance_scale", 2.0)),
            "seed": int(request.seed),
            "reference_audio_path": str(request.reference_audio_path) if request.reference_audio_path else None,
            "notes": [
                {
                    "start_sec": round(n.start_sec, 4),
                    "end_sec": round(n.end_sec, 4),
                    "pitch": int(n.pitch),
                    "velocity": round(float(n.velocity), 3),
                }
                for n in guide_notes
            ],
        }
        return job, model_name

    def _run_subprocess_job(self, job: dict[str, Any]) -> dict[str, Any]:
        if not self._persistent:
            proc = subprocess.run(
                [str(self.python_executable), str(self.worker_script)],
                input=json.dumps(job),
                text=True,
                capture_output=True,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                raise RuntimeError(
                    f"Stem worker failed (rc={proc.returncode}): {(proc.stderr or proc.stdout).strip()[-500:]}"
                )
            return json.loads(proc.stdout.strip().splitlines()[-1])

        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                [str(self.python_executable), str(self.worker_script), "--serve"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        assert self._proc.stdin is not None and self._proc.stdout is not None
        self._proc.stdin.write(json.dumps(job) + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            err = self._proc.stderr.read() if self._proc.stderr else ""
            self.close()
            raise RuntimeError(f"Persistent stem worker closed unexpectedly: {err[-500:]}")
        return json.loads(line)

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
                self._proc.wait(timeout=3.0)
            except Exception:  # noqa: BLE001
                self._proc.kill()
            finally:
                self._proc = None

    def render(self, request: RenderRequest) -> RenderResult:
        guide_notes, core_dur = phrase_notes_to_guide_notes(
            request.phrase_notes, bpm=request.bpm, length_bars=request.length_bars
        )
        with tempfile.TemporaryDirectory(prefix="super-studio-stem-") as tmpdir:
            out_wav = Path(tmpdir) / "stem_out.wav"
            job, model_name = self.build_worker_job(request, output_path=out_wav, core_duration_sec=core_dur)
            with _STEM_RENDER_LOCK:
                resp = self._executor(job) if self._executor is not None else self._run_subprocess_job(job)
            if not resp.get("ok"):
                raise RuntimeError(f"Stem synth render failed: {resp.get('error', 'unknown error')}")
            rendered_path = Path(str(resp.get("output_path", out_wav)))
            audio, sr = read_audio_file(rendered_path, target_sr=request.sample_rate)
            audio = ensure_stereo_f32(audio)

        guide = render_notes_to_guide(guide_notes, core_dur, sample_rate=sr)
        eval_n = min(len(guide), len(audio))
        chroma = measure_chroma_fidelity(guide[:eval_n], audio[:eval_n], sample_rate=sr)
        pitch = measure_pitch_fidelity(guide[:eval_n], audio[:eval_n], sample_rate=sr)
        actual_dur = round(float(len(audio)) / float(sr), 4)
        actual_tail = round(max(0.0, actual_dur - core_dur), 4)

        metrics: dict[str, Any] = {
            "chroma_cosine": chroma["chroma_cosine"],
            "oct_fold": pitch["within_1_semitone_octave_folded"],
            "within_1_semitone": pitch["within_1_semitone"],
            "instrument": job["instrument"],
        }
        for key in ("warm_hit", "load_sec", "gen_sec", "total_sec", "device"):
            if key in resp:
                metrics[key] = resp[key]

        return RenderResult(
            audio=audio,
            sample_rate=sr,
            duration_sec=actual_dur,
            engine_id=self.engine_id,
            model_ref=model_name,
            tail_sec=actual_tail,
            resolved_params={
                "instrument": job["instrument"],
                "steps": job["steps"],
                "guidance_scale": job["guidance_scale"],
                "tail_sec": actual_tail,
            },
            metrics=metrics,
            warnings=(),
        )
