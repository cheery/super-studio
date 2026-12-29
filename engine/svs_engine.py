"""Pluggable `FinnishSVSEngine` (`AudioEngine`) bridging Super Studio to our ~78.9M SVS 2.0 (`WRK-006`).

Features:
  - Pure-Python checkpoint resolution (`resolve_svs_checkpoint`), zero top-level `torch` import.
  - Persistent warm `--serve` worker (`engine/svs_worker.py`) keeping the ~78.9M SVS DiT +
    BigVGAN-v2 hot in `< 1 GB` VRAM (~1-2 s/clip warm on Intel Arc XPU / CUDA / CPU).
  - Supports optional zero-shot timbre cloning via `request.reference_audio_path`.
  - Runs pre-render Finnish syllable-to-note guard (`T04`) and post-render pitch fidelity metrics.
"""
from __future__ import annotations

import json
import math
import os
import random
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

import numpy as np

from core.vocal_clarity import analyze_vocal_clarity
from .audio_io import ensure_stereo_f32, read_audio_file
from .eval import measure_pitch_fidelity
from .finnish import align_lyrics_to_notes
from .guide_synth import render_notes_to_guide
from .protocol import RenderRequest, RenderResult, phrase_notes_to_guide_notes

DEFAULT_SVS_MODEL_REF = "finnish_svs_v2"

VALID_CHOIR_SECTIONS: tuple[str, ...] = ("mixed", "female", "male", "same")
CHOIR_MAX_VOICES = 6

_CHOIR_SECTION_FILES: dict[str, tuple[str, ...]] = {
    "mixed": (
        "fi_soprano_clear.flac",
        "fi_tenor_rock.flac",
        "fi_alto_pop.flac",
        "fi_baritone_pop.flac",
        "fi_female_ballad.flac",
        "fi_bass_folk.flac",
    ),
    "female": (
        "fi_soprano_clear.flac",
        "fi_alto_pop.flac",
        "fi_female_ballad.flac",
        "fi_mezzo_indie.flac",
        "human_soprano_de.wav",
        "human_alto_en.wav",
    ),
    "male": (
        "fi_tenor_rock.flac",
        "fi_baritone_pop.flac",
        "fi_male_soft.flac",
        "fi_bass_folk.flac",
        "human_tenor_de.wav",
        "human_bass_it.wav",
    ),
}

_CHOIR_PITCH_DRIFT_CENTS: tuple[float, ...] = (-8.0, 7.5, -5.0, 5.5, -9.5, 9.5)
_CHOIR_VIBRATO_RATES: tuple[float, ...] = (5.10, 5.72, 5.36, 5.96, 4.92, 6.18)


def default_voices_dir(repo_root: Path | None = None) -> Path:
    base = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parent.parent
    return base / "models" / "voices"


def plan_choir_singers(
    choir_voices: int,
    *,
    choir_section: str = "mixed",
    choir_spread: float = 0.65,
    seed: int = 42,
    base_ref_path: str | Path | None = None,
    voices_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Deterministically plan per-singer voice refs, seeds, panning, micro-drift, and vibrato (`SPEC-061`)."""
    n = max(1, min(CHOIR_MAX_VOICES, int(choir_voices)))
    sec = str(choir_section or "mixed").strip().lower()
    if sec not in VALID_CHOIR_SECTIONS:
        raise ValueError(f"Invalid choir_section `{choir_section}`; expected one of {VALID_CHOIR_SECTIONS}")
    spread = max(0.0, min(1.0, float(choir_spread)))
    base_ref = str(Path(base_ref_path).expanduser()) if base_ref_path else None

    if n == 1:
        return [{
            "index": 0,
            "ref_path": base_ref,
            "voice_label": Path(base_ref).stem if base_ref else "default",
            "seed": int(seed),
            "pan": 0.0,
            "pitch_shift_cents": 0.0,
            "vibrato_rate_hz": 5.5,
            "timing_jitter_ms": 0.0,
        }]

    vdir = Path(voices_dir) if voices_dir is not None else default_voices_dir()
    roster: list[str] = []
    if sec != "same" and vdir.is_dir():
        for fname in _CHOIR_SECTION_FILES.get(sec, ()):
            cand = vdir / fname
            if cand.is_file():
                roster.append(str(cand.resolve()))

    raw_drifts = [_CHOIR_PITCH_DRIFT_CENTS[i % len(_CHOIR_PITCH_DRIFT_CENTS)] for i in range(n)]
    mean_drift = sum(raw_drifts) / float(n)
    drifts = [round(d - mean_drift, 2) for d in raw_drifts]

    singers: list[dict[str, Any]] = []
    for i in range(n):
        pan = round(-spread + (2.0 * spread) * (float(i) / float(n - 1)), 4)
        if sec == "same" or not roster:
            ref_p = base_ref
        else:
            ref_p = roster[i % len(roster)]
        s_seed = int(seed) if i == 0 else int(seed) + i * 1009 + 17
        jitter_ms = 6.0 if i == 0 else round(14.0 + (i % 3) * 4.0, 1)
        singers.append({
            "index": i,
            "ref_path": ref_p,
            "voice_label": Path(ref_p).stem if ref_p else f"singer_{i + 1}",
            "seed": s_seed,
            "pan": pan,
            "pitch_shift_cents": drifts[i],
            "vibrato_rate_hz": _CHOIR_VIBRATO_RATES[i % len(_CHOIR_VIBRATO_RATES)],
            "timing_jitter_ms": jitter_ms,
        })
    return singers


def _jitter_choir_notes(
    notes: list[dict[str, Any]],
    *,
    singer_seed: int,
    max_jitter_ms: float,
    duration_sec: float,
) -> list[dict[str, Any]]:
    """Apply subtle, safe, deterministic per-note onset/release micro-timing for natural ensemble blend."""
    if not notes or max_jitter_ms <= 0.0:
        return [dict(n) for n in notes]
    rng = random.Random(int(singer_seed) * 7919 + 131)
    max_j = float(max_jitter_ms) / 1000.0
    out: list[dict[str, Any]] = []
    for idx, raw in enumerate(notes):
        n = dict(raw)
        s0 = float(n["start_sec"])
        e0 = float(n["end_sec"])
        prev_end = float(out[-1]["end_sec"]) if out else 0.0
        next_start = float(notes[idx + 1]["start_sec"]) if idx + 1 < len(notes) else float(duration_sec)
        ds = rng.uniform(-max_j, max_j)
        de = rng.uniform(-max_j * 0.75, max_j * 0.75)
        ns = max(prev_end, min(max(prev_end, s0 + ds), max(prev_end, e0 - 0.06)))
        ne = max(ns + 0.06, min(float(duration_sec), next_start, e0 + de))
        if ne <= ns + 0.02:
            ns, ne = s0, e0
        n["start_sec"] = round(ns, 4)
        n["end_sec"] = round(ne, 4)
        out.append(n)
    return out

SVSExecutorFn = Callable[[dict[str, Any]], dict[str, Any]]

_SVS_RENDER_LOCK = threading.Lock()


def default_svs_search_roots(repo_root: Path | None = None) -> list[Path]:
    """Ordered local directories searched for `.pt` SVS checkpoints."""
    roots: list[Path] = []
    env_dir = os.environ.get("SUPER_STUDIO_SVS_DIR", "").strip()
    if env_dir:
        roots.append(Path(env_dir).expanduser())
    base = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parent.parent
    roots.append(base / "models")
    roots.append(Path.home() / "super-studio-models")
    return roots


def resolve_svs_checkpoint(
    ref: str = "",
    *,
    search_roots: list[Path] | None = None,
) -> tuple[Path, str]:
    """Resolve a model ref or path to `(checkpoint_path, canonical_name)`, raising `FileNotFoundError` if missing."""
    cleaned = ref.strip()
    if not cleaned:
        # Prefer `finnish_svs_v3` automatically when downloaded, falling back seamlessly to `finnish_svs_v2`!
        roots_pre = search_roots if search_roots is not None else default_svs_search_roots()
        for r0 in roots_pre:
            for rel0 in ("finnish_svs_v3.pt", "finnish_svs_v3/model.pt", "finnish_svs_v3/best/model.pt"):
                if (r0 / rel0).is_file():
                    return (r0 / rel0).resolve(), "finnish_svs_v3"
        cleaned = DEFAULT_SVS_MODEL_REF
    explicit = Path(cleaned).expanduser()
    if explicit.is_file():
        return explicit.resolve(), explicit.stem
    if explicit.is_dir() and (explicit / "model.pt").is_file():
        return (explicit / "model.pt").resolve(), explicit.name

    roots = search_roots if search_roots is not None else default_svs_search_roots()
    stem = cleaned[:-3] if cleaned.endswith(".pt") else cleaned
    candidates_checked: list[str] = []
    for root in roots:
        for rel in (f"{stem}.pt", f"{stem}/model.pt", f"{stem}/best/model.pt"):
            cand = root / rel
            candidates_checked.append(str(cand))
            if cand.is_file():
                return cand.resolve(), stem

    raise FileNotFoundError(
        f"Finnish SVS checkpoint {cleaned!r} not found. Checked: {', '.join(candidates_checked[:6])}. "
        f"Download trained weights with: "
        f"`modal volume get daw-instrument-vol runs/finnish_svs_v1/best/model.pt ./models/finnish_svs_v1.pt`"
    )


_DEFAULT_SVS_PYTHON_CANDIDATES = (
    Path("/home/henri/miniforge3/envs/acestep/bin/python3"),
    Path.home() / "daw" / ".venvs" / "inpainter" / "bin" / "python",
)


def resolve_svs_python(explicit: Path | str | None = None) -> Path:
    if explicit is not None:
        return Path(explicit)
    for env_key in ("SUPER_STUDIO_SVS_PYTHON", "SUPER_STUDIO_ACESTEP_PYTHON", "SUPER_INSTRUMENT_PYTHON"):
        env_py = os.environ.get(env_key, "").strip()
        if env_py:
            return Path(env_py).expanduser()
    for cand in _DEFAULT_SVS_PYTHON_CANDIDATES:
        if cand.exists():
            return cand
    return Path(sys.executable)


class FinnishSVSEngine:
    """Pluggable `AudioEngine` for Super Studio's lightweight ~78.9M Finnish Flow-Matching SVS."""

    engine_id = "finnish_svs"

    def __init__(
        self,
        *,
        python_executable: Path | str | None = None,
        worker_script: Path | str | None = None,
        search_roots: list[Path] | None = None,
        executor: SVSExecutorFn | None = None,
        persistent: bool = True,
    ) -> None:
        self.python_executable = resolve_svs_python(python_executable)
        self.worker_script = (
            Path(worker_script)
            if worker_script is not None
            else Path(__file__).resolve().parent / "svs_worker.py"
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
        duration_sec: float,
    ) -> tuple[dict[str, Any], str, tuple[str, ...]]:
        """Build a validated SVS worker JSON job from a canonical `RenderRequest`."""
        ckpt_path, model_name = resolve_svs_checkpoint(request.model_ref, search_roots=self.search_roots)
        guide_notes, _ = phrase_notes_to_guide_notes(
            request.phrase_notes,
            bpm=request.bpm,
            length_bars=request.length_bars,
            beats_per_bar=request.beats_per_bar,
        )
        warnings: list[str] = []
        syl_cnt = 0
        if request.lyrics_text.strip():
            rep = align_lyrics_to_notes(request.lyrics_text, guide_notes)
            syl_cnt = int(rep.syllable_count)
            warnings.extend(rep.warnings)

        p = dict(request.params or {})
        clarity = analyze_vocal_clarity(
            [{"start_sec": n.start_sec, "end_sec": n.end_sec, "pitch": n.pitch} for n in guide_notes],
            syllable_count=syl_cnt,
            bpm=request.bpm,
            length_bars=request.length_bars,
            beats_per_bar=request.beats_per_bar,
            timbre_ref_path=str(request.reference_audio_path) if request.reference_audio_path else None,
            params=p,
        )
        for c_issue in clarity.issues:
            if c_issue.severity in ("error", "warn") and c_issue.code != "syllable_overflow":
                warnings.append(c_issue.message)
        expr_mode = str(p.get("expression_mode", "auto")).strip().lower()
        expr_ckpt_raw = str(p.get("expression_checkpoint_path", "")).strip()
        expr_ckpt: str | None = None
        if expr_mode == "auto":
            # Empirically calibrated `WRK-099` / `SPEC-093`: crisp `humanize=0.35` halves median
            # pitch error (`13.9c -> 7.3c`) vs. `flow` while preserving natural organic vibrato;
            # users can still explicitly select `expression_mode="flow"` or `"learned"`.
            expr_mode = "humanize"
        elif expr_mode in ("learned", "flow"):
            if expr_ckpt_raw and Path(expr_ckpt_raw).expanduser().is_file():
                expr_ckpt = str(Path(expr_ckpt_raw).expanduser().resolve())
            else:
                default_ref = "finnish_svs_flow_expr_v2" if expr_mode == "flow" else "finnish_svs_expr_v1"
                try:
                    ep, _ = resolve_svs_checkpoint(default_ref, search_roots=self.search_roots)
                    expr_ckpt = str(ep)
                except FileNotFoundError:
                    expr_ckpt = None

        src_vocal = p.get("source_vocal_path")
        job: dict[str, Any] = {
            "checkpoint_path": str(ckpt_path),
            "output_path": str(output_path),
            "device": str(p.get("device", "auto")),
            "duration_sec": round(float(duration_sec), 4),
            "bpm": float(request.bpm),
            "sample_rate": int(request.sample_rate),
            "lyrics": request.lyrics_text,
            "mode": str(p.get("mode", "singing")),
            "steps": int(p.get("steps", 20)),
            "guidance_scale": float(p.get("guidance_scale", 2.0)),
            "solver": str(p.get("solver", "midpoint")),
            "expression_mode": expr_mode,
            "humanize": float(p.get("humanize", 0.35)),
            "expression_checkpoint_path": expr_ckpt,
            "expression_strength": float(p.get("expression_strength", 0.55 if expr_mode == "flow" else 1.0)),
            "expr_cfg": float(p.get("expr_cfg", 1.5)),
            "expr_steps": int(p.get("expr_steps", 16)),
            "vibrato_rate_hz": float(p.get("vibrato_rate_hz", 5.5)),
            "vibrato_depth_cents": float(p.get("vibrato_depth_cents", 10.0)),
            "portamento_sec": float(p.get("portamento_sec", 0.030)),
            "source_vocal_path": str(Path(str(src_vocal)).expanduser().resolve()) if src_vocal else None,
            "pitch_shift_semitones": float(p.get("pitch_shift_semitones", 0.0)),
            "vocal_loudness": (float(p["vocal_loudness"]) if p.get("vocal_loudness") is not None else None),
            "vocal_effort": (float(p["vocal_effort"]) if p.get("vocal_effort") is not None else None),
            "vocal_breathiness": (float(p["vocal_breathiness"]) if p.get("vocal_breathiness") is not None else None),
            "vocal_gesture": bool(p.get("vocal_gesture", False)),
            "vocal_curves": (dict(p["vocal_curves"]) if isinstance(p.get("vocal_curves"), dict) and p.get("vocal_curves") else None),
            "seed": int(request.seed),
            "reference_audio_path": str(request.reference_audio_path) if request.reference_audio_path else None,
            "notes": [
                {
                    "start_sec": round(n.start_sec, 4),
                    "end_sec": round(n.end_sec, 4),
                    "pitch": int(n.pitch),
                    "velocity": round(float(n.velocity), 3),
                    **({"shells": [dict(s) for s in n.shells]} if n.shells else {}),
                }
                for n in guide_notes
            ],
        }
        return job, model_name, tuple(warnings)

    def _run_subprocess_job(self, job: dict[str, Any]) -> dict[str, Any]:
        if not self._persistent:
            proc = subprocess.run(
                [str(self.python_executable), str(self.worker_script)],
                input=json.dumps(job),
                text=True,
                capture_output=True,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"SVS worker failed (rc={proc.returncode}): {proc.stderr[-800:]}")
            lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
            return json.loads(lines[-1])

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
        resp_line = self._proc.stdout.readline()
        if not resp_line:
            err = self._proc.stderr.read() if self._proc.stderr else ""
            self._proc = None
            raise RuntimeError(f"Persistent SVS worker exited unexpectedly: {err[-800:]}")
        return json.loads(resp_line)

    def close(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            try:
                assert self._proc.stdin is not None
                self._proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                self._proc.stdin.flush()
                self._proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                self._proc.kill()
        self._proc = None

    def render(self, request: RenderRequest) -> RenderResult:
        guide_notes, duration_sec = phrase_notes_to_guide_notes(
            request.phrase_notes,
            bpm=request.bpm,
            length_bars=request.length_bars,
            beats_per_bar=request.beats_per_bar,
        )
        guide_arr = render_notes_to_guide(guide_notes, duration_sec, sample_rate=request.sample_rate)

        p = dict(request.params or {})
        raw_cv = int(p.get("choir_voices", 1) or 1)
        choir_voices = max(1, min(CHOIR_MAX_VOICES, raw_cv))
        choir_section = str(p.get("choir_section", "mixed") or "mixed").strip().lower()
        choir_spread = max(0.0, min(1.0, float(p.get("choir_spread", 0.65))))

        with tempfile.TemporaryDirectory(prefix="ss_svs_") as tmp_s:
            out_wav = Path(tmp_s) / "svs_out.wav"
            job, model_name, pre_warnings = self.build_worker_job(
                request,
                output_path=out_wav,
                duration_sec=duration_sec,
            )

            if choir_voices <= 1:
                with _SVS_RENDER_LOCK:
                    resp = self._executor(job) if self._executor is not None else self._run_subprocess_job(job)

                if not resp.get("ok"):
                    raise RuntimeError(f"FinnishSVSEngine render failed: {resp.get('error', 'unknown')}")

                rendered_path = Path(resp.get("output_path", out_wav))
                audio, sr = read_audio_file(rendered_path, target_sr=request.sample_rate)
                audio = ensure_stereo_f32(audio)

                pf = measure_pitch_fidelity(guide_arr, audio, sr, fmin=65.0)
                all_warnings = list(pre_warnings) + [
                    str(w) for w in (resp.get("warnings") or []) if str(w) not in pre_warnings
                ]

                return RenderResult(
                    audio=audio,
                    sample_rate=sr,
                    duration_sec=round(float(len(audio)) / float(sr), 4),
                    engine_id=self.engine_id,
                    model_ref=model_name,
                    resolved_params={
                        "steps": job["steps"],
                        "guidance_scale": job["guidance_scale"],
                        "solver": job["solver"],
                        "mode": job["mode"],
                        "expression_mode": resp.get("expression_mode", job["expression_mode"]),
                        "humanize": job["humanize"],
                        "vibrato_rate_hz": job["vibrato_rate_hz"],
                        "vibrato_depth_cents": job["vibrato_depth_cents"],
                        "used_reference_timbre": bool(resp.get("used_reference_timbre", False)),
                        "used_svc": bool(resp.get("used_svc", False)),
                    },
                    metrics={
                        "oct_fold": pf["within_1_semitone_octave_folded"],
                        "within_1_semitone": pf["within_1_semitone"],
                        "median_cents_err": pf["median_cents_err"],
                        "gen_sec": resp.get("gen_sec"),
                        "warm_hit": resp.get("warm_hit"),
                        "device": resp.get("device"),
                        **({"tail_trimmed": bool(resp["tail_trimmed"])} if "tail_trimmed" in resp else {}),
                        **({"num_chunks": int(resp["num_chunks"])} if "num_chunks" in resp else {}),
                    },
                    warnings=tuple(all_warnings),
                )

            # Multi-singer choir ensemble (`SPEC-061` / `WRK-068`): run sequentially on the single
            # warm persistent worker (Trap T05), then pan & energy-blend into true stereo.
            singers = plan_choir_singers(
                choir_voices,
                choir_section=choir_section,
                choir_spread=choir_spread,
                seed=int(request.seed),
                base_ref_path=request.reference_audio_path,
            )
            singer_tracks: list[tuple[np.ndarray, float]] = []
            all_warnings = list(pre_warnings)
            total_gen_sec = 0.0
            last_resp: dict[str, Any] = {}
            sr = int(request.sample_rate)
            base_shift_st = float(job.get("pitch_shift_semitones", 0.0))

            for sg in singers:
                sg_wav = Path(tmp_s) / f"svs_choir_{sg['index']}.wav"
                sg_job = dict(job)
                sg_job["output_path"] = str(sg_wav)
                sg_job["seed"] = int(sg["seed"])
                sg_job["reference_audio_path"] = sg["ref_path"]
                sg_job["pitch_shift_semitones"] = round(base_shift_st + float(sg["pitch_shift_cents"]) / 100.0, 4)
                sg_job["vibrato_rate_hz"] = float(sg["vibrato_rate_hz"])
                sg_job["notes"] = _jitter_choir_notes(
                    job["notes"],
                    singer_seed=int(sg["seed"]),
                    max_jitter_ms=float(sg["timing_jitter_ms"]),
                    duration_sec=duration_sec,
                )

                with _SVS_RENDER_LOCK:
                    resp = self._executor(sg_job) if self._executor is not None else self._run_subprocess_job(sg_job)

                if not resp.get("ok"):
                    raise RuntimeError(
                        f"FinnishSVSEngine choir singer #{sg['index'] + 1} failed: {resp.get('error', 'unknown')}"
                    )
                last_resp = resp
                if resp.get("gen_sec") is not None:
                    total_gen_sec += float(resp["gen_sec"])
                for w in (resp.get("warnings") or []):
                    if str(w) not in all_warnings:
                        all_warnings.append(str(w))

                rendered_path = Path(resp.get("output_path", sg_wav))
                sg_audio, sr = read_audio_file(rendered_path, target_sr=request.sample_rate)
                sg_stereo = ensure_stereo_f32(sg_audio)
                mono = 0.5 * (sg_stereo[:, 0] + sg_stereo[:, 1])
                singer_tracks.append((mono.astype(np.float32, copy=False), float(sg["pan"])))

            max_len = max((len(m) for m, _ in singer_tracks), default=0)
            mix = np.zeros((max_len, 2), dtype=np.float32)
            for mono, pan in singer_tracks:
                theta = (max(-1.0, min(1.0, pan)) + 1.0) * (math.pi * 0.25)
                gl = float(math.cos(theta))
                gr = float(math.sin(theta))
                n_s = len(mono)
                mix[:n_s, 0] += mono * gl
                mix[:n_s, 1] += mono * gr

            # Energy-preserving normalization (`1 / sqrt(N)`) + gentle C^1 soft-knee ceiling
            mix *= float(1.0 / math.sqrt(float(len(singer_tracks))))
            peak = float(np.max(np.abs(mix))) if mix.size else 0.0
            if peak > 0.88:
                mix = (0.94 * np.tanh(mix / 0.94)).astype(np.float32)
            audio = ensure_stereo_f32(mix)

        pf = measure_pitch_fidelity(guide_arr, audio, sr, fmin=65.0)
        return RenderResult(
            audio=audio,
            sample_rate=sr,
            duration_sec=round(float(len(audio)) / float(sr), 4),
            engine_id=self.engine_id,
            model_ref=model_name,
            resolved_params={
                "steps": job["steps"],
                "guidance_scale": job["guidance_scale"],
                "solver": job["solver"],
                "mode": job["mode"],
                "expression_mode": last_resp.get("expression_mode", job["expression_mode"]),
                "humanize": job["humanize"],
                "vibrato_rate_hz": job["vibrato_rate_hz"],
                "vibrato_depth_cents": job["vibrato_depth_cents"],
                "used_reference_timbre": any(bool(sg["ref_path"]) for sg in singers),
                "used_svc": bool(last_resp.get("used_svc", False)),
                "choir_voices": len(singers),
                "choir_section": choir_section,
                "choir_spread": round(choir_spread, 3),
                "choir_singers": [
                    {"voice": sg["voice_label"], "pan": sg["pan"], "seed": sg["seed"]}
                    for sg in singers
                ],
            },
            metrics={
                "oct_fold": pf["within_1_semitone_octave_folded"],
                "within_1_semitone": pf["within_1_semitone"],
                "median_cents_err": pf["median_cents_err"],
                "gen_sec": round(total_gen_sec, 3) if total_gen_sec > 0.0 else last_resp.get("gen_sec"),
                "warm_hit": last_resp.get("warm_hit"),
                "device": last_resp.get("device"),
                "choir_voices": len(singers),
            },
            warnings=tuple(all_warnings),
        )
