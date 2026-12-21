"""Pluggable `WasmSynthEngine` (`AudioEngine`) for Portable WASM Gesture-Controlled Synth Cartridges (`WRK-014`).

Bridges Super Studio's Provenance DAG & `GestureController` (`WRK-011`) to any Gestate-compatible
`.wasm` synth cartridge (`specs/013-wasm-gesture-synth-cartridges.md`), running in `< 50 ms` via
a persistent warm Node.js V8 WebAssembly worker (`engine/wasm_worker.mjs`).
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from typing import Any, Callable, Mapping

import numpy as np

from .audio_io import ensure_stereo_f32, read_audio_file, resample_linear
from .eval import measure_chroma_fidelity, measure_pitch_fidelity
from .gesture_engine import GestureController, _deterministic_physics_fallback
from .gesture_schema import (
    GESTURE_CHANNEL_NAMES,
    GESTURE_RATE_HZ,
    GestureStream,
    ScoreNote,
    resolve_gesture_style,
)
from .guide_synth import render_notes_to_guide
from .protocol import RenderRequest, RenderResult, phrase_notes_to_guide_notes
from .wasm_cartridge import (
    WasmCartridge,
    bind_gesture_slots,
    resolve_cartridge,
    schedule_voice_bank_events,
)

WasmExecutorFn = Callable[[dict[str, Any]], dict[str, Any]]
_WASM_RENDER_LOCK = threading.Lock()


class WasmSynthEngine:
    """Pluggable `AudioEngine` executing sandboxed `.wasm` synth cartridges (`engine_id = 'wasm_synth'`)."""

    engine_id = "wasm_synth"

    def __init__(
        self,
        *,
        node_executable: Path | str | None = None,
        worker_script: Path | str | None = None,
        search_roots: list[Path] | None = None,
        gesture_controller: GestureController | None = None,
        executor: WasmExecutorFn | None = None,
        persistent: bool = True,
    ) -> None:
        self.node_executable = str(node_executable) if node_executable else (shutil.which("node") or "node")
        self.worker_script = (
            Path(worker_script)
            if worker_script is not None
            else Path(__file__).resolve().parent / "wasm_worker.mjs"
        )
        self.search_roots = search_roots
        self._gesture_ctrl = gesture_controller
        self._executor = executor
        self._persistent = persistent
        self._proc: subprocess.Popen[str] | None = None

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                proc.stdin.flush()
                proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def _run_persistent_job(self, job: dict[str, Any]) -> dict[str, Any]:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                [self.node_executable, str(self.worker_script), "--serve"],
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
            err = self._proc.stderr.read() if self._proc.stderr is not None else ""
            self.close()
            raise RuntimeError(f"WASM worker exited unexpectedly: {err.strip()}")
        res = json.loads(line)
        if not res.get("ok"):
            raise RuntimeError(f"WASM synthesis failed: {res.get('error', 'unknown error')}")
        return res

    def _run_single_shot_job(self, job: dict[str, Any], tmp_dir: Path) -> dict[str, Any]:
        job_path = tmp_dir / "wasm_job.json"
        job_path.write_text(json.dumps(job), encoding="utf-8")
        proc = subprocess.run(
            [self.node_executable, str(self.worker_script), str(job_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"WASM worker failed (rc={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}")
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        if not res.get("ok"):
            raise RuntimeError(f"WASM synthesis failed: {res.get('error', 'unknown error')}")
        return res

    def _generate_gesture_stream(
        self,
        score_notes: list[ScoreNote],
        *,
        duration_sec: float,
        style: str,
        intensity: float,
        expression_strength: float,
        seed: int,
        use_physics_fallback: bool,
        device: str,
    ) -> GestureStream:
        _, canon_style = resolve_gesture_style(style)
        if use_physics_fallback:
            curves, nom_midi = _deterministic_physics_fallback(
                score_notes,
                duration_sec,
                style=canon_style,
                intensity=intensity,
                expression_strength=expression_strength,
                rate_hz=GESTURE_RATE_HZ,
            )
            return GestureStream(
                curves=curves,
                nominal_midi=nom_midi,
                notes=tuple(score_notes),
                style=canon_style,
                rate_hz=GESTURE_RATE_HZ,
                seed=seed,
                intensity=intensity,
                expression_strength=expression_strength,
                source_model="physics_fallback",
            )

        if self._gesture_ctrl is None:
            self._gesture_ctrl = GestureController(device=device)
        return self._gesture_ctrl.generate(
            score_notes,
            duration_sec=duration_sec,
            style=canon_style,
            intensity=intensity,
            expression_strength=expression_strength,
            seed=seed,
        )

    def render(self, request: RenderRequest) -> RenderResult:
        cart: WasmCartridge = resolve_cartridge(request.model_ref, search_roots=self.search_roots)
        guide_notes, core_dur = phrase_notes_to_guide_notes(
            request.phrase_notes, bpm=request.bpm, length_bars=request.length_bars
        )
        p = dict(request.params or {})
        tail_sec = max(0.0, float(p.get("tail_sec", cart.default_tail_sec)))
        total_dur = max(0.25, float(core_dur) + tail_sec)
        block_frames = int(p.get("block_frames", 64))
        total_frames = max(1, int(round(total_dur * cart.sample_rate)))

        score_notes = [
            ScoreNote(start_sec=n.start_sec, end_sec=n.end_sec, pitch=int(n.pitch), velocity=float(n.velocity))
            for n in guide_notes
        ]

        raw_knobs = p.get("knobs") if isinstance(p.get("knobs"), Mapping) else {}
        knob_overrides: dict[str, float] = {}
        for kdef in cart.knobs:
            if kdef.id in raw_knobs:
                knob_overrides[kdef.id] = kdef.clamp_value(raw_knobs[kdef.id])
            elif kdef.id in p:
                knob_overrides[kdef.id] = kdef.clamp_value(p[kdef.id])
            else:
                knob_overrides[kdef.id] = float(kdef.default)

        warnings: list[str] = []
        missing_optional: list[str] = []
        gesture_model = "none"
        gesture_style = str(p.get("gesture_style") or cart.default_gesture_style)

        with tempfile.TemporaryDirectory(prefix="ss_wasm_") as tmp:
            tmp_dir = Path(tmp)
            out_wav = tmp_dir / "render.wav"

            job: dict[str, Any] = {
                "wasm_path": str(cart.wasm_path),
                "output_path": str(out_wav),
                "sample_rate": int(cart.sample_rate),
                "channels": int(cart.channels),
                "state_bytes": int(cart.state_bytes),
                "slot_count": int(cart.slot_count),
                "slot_types": list(cart.slot_types),
                "block_frames": block_frames,
                "total_frames": total_frames,
                "mode": cart.polyphony_mode,
            }

            if cart.polyphony_mode == "voice_bank":
                init_slots, slot_changes = schedule_voice_bank_events(
                    cart, score_notes, knobs=knob_overrides, block_frames=block_frames
                )
                job["init_slots"] = init_slots
                job["slot_changes"] = slot_changes
            else:
                intensity = float(p.get("intensity", 0.72))
                expr_str = float(p.get("expression_strength", 1.0))
                use_phys = bool(p.get("use_physics_fallback", False))
                device = str(p.get("device", "auto"))
                stream = self._generate_gesture_stream(
                    score_notes,
                    duration_sec=total_dur,
                    style=gesture_style,
                    intensity=intensity,
                    expression_strength=expr_str,
                    seed=int(request.seed),
                    use_physics_fallback=use_phys,
                    device=device,
                )
                gesture_model = stream.source_model
                extra_ch = p.get("extra_gesture_channels") if isinstance(p.get("extra_gesture_channels"), Mapping) else None
                slot_frames, missing_optional = bind_gesture_slots(
                    cart,
                    stream,
                    knobs=knob_overrides,
                    bpm=float(request.bpm),
                    duration_sec=total_dur,
                    block_frames=block_frames,
                    extra_channels=extra_ch,
                )
                slots_bin = tmp_dir / "slots.f64"
                np.ascontiguousarray(slot_frames, dtype="<f8").tofile(slots_bin)
                job["slot_frames_path"] = str(slots_bin)

            with _WASM_RENDER_LOCK:
                if self._executor is not None:
                    worker_res = self._executor(job)
                elif self._persistent:
                    worker_res = self._run_persistent_job(job)
                else:
                    worker_res = self._run_single_shot_job(job, tmp_dir)

            audio, native_sr = read_audio_file(out_wav)
            audio = ensure_stereo_f32(audio)
            if native_sr != int(request.sample_rate):
                audio = resample_linear(audio, native_sr, int(request.sample_rate))

        nonfinite = int(worker_res.get("wasm_nonfinite_samples", 0))
        if nonfinite > 0:
            warnings.append(f"WASM cartridge `{cart.id}` emitted {nonfinite} non-finite/out-of-range samples (clamped).")
        if missing_optional:
            warnings.append(
                f"Optional gesture channels defaulted on `{cart.id}`: {', '.join(missing_optional)}"
            )

        # Evaluate pitch/chroma fidelity against guide (skip drum kits where MIDI notes are kit pieces!)
        metrics: dict[str, Any] = {
            "engine_id": self.engine_id,
            "model_ref": cart.id,
            "cartridge_id": cart.id,
            "cartridge_name": cart.name,
            "wasm_sha256": cart.wasm_sha256,
            "manifest_sha256": cart.manifest_sha256,
            "polyphony_mode": cart.polyphony_mode,
            "gesture_style": gesture_style if cart.polyphony_mode == "monophonic" else "voice_bank",
            "gesture_model": gesture_model,
            "knobs": knob_overrides,
            "missing_optional_channels": missing_optional,
            "wasm_nonfinite_samples": nonfinite,
            "render_ms": float(worker_res.get("render_ms", 0.0)),
            "warm_hit": bool(worker_res.get("warm_hit", False)),
            "warnings": warnings,
        }
        if not cart.drum_map and guide_notes:
            try:
                guide_audio = render_notes_to_guide(
                    guide_notes, sr=int(request.sample_rate), total_sec=float(core_dur), stereo=True
                )
                core_n = min(len(audio), len(guide_audio))
                if core_n > 2048:
                    pm = measure_pitch_fidelity(audio[:core_n], guide_audio[:core_n], sr=int(request.sample_rate))
                    cm = measure_chroma_fidelity(audio[:core_n], guide_audio[:core_n], sr=int(request.sample_rate))
                    metrics["oct_fold"] = round(float(pm.get("oct_fold", 0.0)), 4)
                    metrics["within_1_semitone"] = round(float(pm.get("within_1_semitone", 0.0)), 4)
                    metrics["chroma_cosine"] = round(float(cm.get("chroma_cosine", 0.0)), 4)
            except Exception:
                pass

        return RenderResult(
            audio=audio,
            sample_rate=int(request.sample_rate),
            duration_sec=round(float(len(audio)) / float(request.sample_rate), 4),
            engine_id=self.engine_id,
            model_ref=cart.id,
            lead_in_sec=0.0,
            tail_sec=round(tail_sec, 4),
            metrics=metrics,
            warnings=tuple(warnings),
        )
