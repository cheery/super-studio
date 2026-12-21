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
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

from .audio_io import ensure_stereo_f32, read_audio_file
from .eval import measure_pitch_fidelity
from .finnish import align_lyrics_to_notes
from .guide_synth import render_notes_to_guide
from .protocol import RenderRequest, RenderResult, phrase_notes_to_guide_notes

DEFAULT_SVS_MODEL_REF = "finnish_svs_v2"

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
    cleaned = ref.strip() or DEFAULT_SVS_MODEL_REF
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
            request.phrase_notes, bpm=request.bpm, length_bars=request.length_bars
        )
        warnings: list[str] = []
        if request.lyrics_text.strip():
            rep = align_lyrics_to_notes(request.lyrics_text, guide_notes)
            warnings.extend(rep.warnings)

        p = dict(request.params or {})
        expr_mode = str(p.get("expression_mode", "auto")).strip().lower()
        expr_ckpt_raw = str(p.get("expression_checkpoint_path", "")).strip()
        expr_ckpt: str | None = None
        if expr_mode == "auto":
            for cand_mode, cand_ref in (("flow", "finnish_svs_flow_expr_v2"), ("learned", "finnish_svs_expr_v1")):
                try:
                    ep, _ = resolve_svs_checkpoint(cand_ref, search_roots=self.search_roots)
                    expr_mode = cand_mode
                    expr_ckpt = str(ep)
                    break
                except FileNotFoundError:
                    continue
            if expr_mode == "auto":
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
            "humanize": float(p.get("humanize", 0.65)),
            "expression_checkpoint_path": expr_ckpt,
            "expression_strength": float(p.get("expression_strength", 0.55 if expr_mode == "flow" else 1.0)),
            "expr_cfg": float(p.get("expr_cfg", 1.5)),
            "expr_steps": int(p.get("expr_steps", 16)),
            "vibrato_rate_hz": float(p.get("vibrato_rate_hz", 5.5)),
            "vibrato_depth_cents": float(p.get("vibrato_depth_cents", 18.0)),
            "portamento_sec": float(p.get("portamento_sec", 0.045)),
            "source_vocal_path": str(Path(str(src_vocal)).expanduser().resolve()) if src_vocal else None,
            "pitch_shift_semitones": float(p.get("pitch_shift_semitones", 0.0)),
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
            request.phrase_notes, bpm=request.bpm, length_bars=request.length_bars
        )
        guide_arr = render_notes_to_guide(guide_notes, duration_sec, sample_rate=request.sample_rate)

        with tempfile.TemporaryDirectory(prefix="ss_svs_") as tmp_s:
            out_wav = Path(tmp_s) / "svs_out.wav"
            job, model_name, pre_warnings = self.build_worker_job(
                request,
                output_path=out_wav,
                duration_sec=duration_sec,
            )

            with _SVS_RENDER_LOCK:
                resp = self._executor(job) if self._executor is not None else self._run_subprocess_job(job)

            if not resp.get("ok"):
                raise RuntimeError(f"FinnishSVSEngine render failed: {resp.get('error', 'unknown')}")

            rendered_path = Path(resp.get("output_path", out_wav))
            audio, sr = read_audio_file(rendered_path, target_sr=request.sample_rate)
            audio = ensure_stereo_f32(audio)

        pf = measure_pitch_fidelity(guide_arr, audio, sr, fmin=65.0)
        all_warnings = list(pre_warnings) + [str(w) for w in (resp.get("warnings") or []) if str(w) not in pre_warnings]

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
            },
            warnings=tuple(all_warnings),
        )
