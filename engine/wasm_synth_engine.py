"""Pluggable `WasmSynthEngine` (`AudioEngine`) for Portable WASM Gesture-Controlled Synth Cartridges (`WRK-014`).

Bridges Super Studio's Provenance DAG & `GestureController` (`WRK-011`) to any Gestate-compatible
`.wasm` synth cartridge (`specs/013-wasm-gesture-synth-cartridges.md`), running in `< 50 ms` via
a persistent warm Node.js V8 WebAssembly worker (`engine/wasm_worker.mjs`).
"""
from __future__ import annotations

import atexit
import json
import math
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from .audio_io import ensure_stereo_f32, read_audio_file, resample_linear
from core.shells import (
    effective_note_duration,
    evaluate_note_shells,
    find_note_shell,
    slide_pitch_offset_st,
)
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


def apply_shells_to_gesture_stream(
    stream: GestureStream,
    guide_notes: Sequence[Any],
    *,
    bpm: float = 120.0,
) -> GestureStream:
    """Overlay composable Note Shells (`slide`, `vibrato`, `tremolo`, `volume`, `swell`, `accent`, `staccato`) onto a 100 Hz `GestureStream`."""
    if not any(getattr(n, "shells", ()) for n in guide_notes):
        return stream

    curves = stream.curves.astype(np.float64, copy=True)
    nom_midi = stream.nominal_midi.astype(np.float64, copy=True)
    T = len(nom_midi)
    rate_hz = float(stream.rate_hz)
    t_grid = (np.arange(T, dtype=np.float64) + 0.5) / rate_hz
    sec_per_beat = 60.0 / max(1.0, float(bpm))

    # Resolve monophonic top-line timeline matching `rasterize_score_100hz`
    ordered = sorted(guide_notes, key=lambda n: (float(n.start_sec), int(n.pitch)))
    mono: list[tuple[float, float, int, tuple[dict[str, Any], ...]]] = []
    for nt in ordered:
        s0, s1, p = float(nt.start_sec), float(nt.end_sec), int(nt.pitch)
        sh = tuple(getattr(nt, "shells", ()) or ())
        if mono and s0 < mono[-1][1]:
            ps0, ps1, pp, psh = mono[-1]
            if abs(s0 - ps0) < 0.015:
                if p >= pp:
                    mono[-1] = (s0, s1, p, sh)
                continue
            mono[-1] = (ps0, max(ps0 + 0.01, s0), pp, psh)
        mono.append((s0, s1, p, sh))

    for s0, s1, _p, shells in mono:
        if not shells:
            continue
        raw_dur = max(0.02, s1 - s0)
        eff_dur = effective_note_duration(shells, raw_dur, sec_per_beat=sec_per_beat)
        slide_sh = find_note_shell(shells, "slide")
        vib_sh = find_note_shell(shells, "vibrato")
        non_slide_shells = [s for s in shells if s.get("type") != "slide"]

        # Sounding window [s0, s0 + eff_dur)
        idxs = np.where((t_grid >= s0) & (t_grid < s0 + eff_dur))[0]
        for k in idxs:
            tl = float(t_grid[k] - s0)
            if slide_sh is not None:
                sl_st = slide_pitch_offset_st(slide_sh, tl, eff_dur, sec_per_beat=sec_per_beat)
                nom_midi[k] += sl_st
                # Dampen neural pitch scoop while explicit slide is actively gliding
                if abs(sl_st) > 0.02:
                    curves[k, 0] *= 0.25
            pitch_st, amp_m, br_m, on_b = evaluate_note_shells(
                non_slide_shells, tl, raw_dur, sec_per_beat=sec_per_beat
            )
            if vib_sh is not None:
                # Replace passive neural vibrato with explicit shell vibrato cleanly
                curves[k, 0] = float(np.clip(pitch_st * 100.0, -200.0, 200.0))
            curves[k, 1] = float(np.clip(curves[k, 1] * amp_m, 0.0, 1.0))
            curves[k, 2] = float(np.clip(curves[k, 2] * br_m, 0.0, 1.0))
            if on_b > 0.0:
                curves[k, 4] = float(np.clip(max(curves[k, 4], on_b), 0.0, 1.0))

        # Staccato cutoff window [s0 + eff_dur, s1)
        if eff_dur < raw_dur - 1e-3:
            cut_idxs = np.where((t_grid >= s0 + eff_dur) & (t_grid < s1))[0]
            if len(cut_idxs):
                curves[cut_idxs, 1] *= 0.04
                curves[cut_idxs, 5] = 0.0

    return GestureStream(
        curves=curves.astype(np.float32),
        nominal_midi=nom_midi.astype(np.float32),
        notes=stream.notes,
        style=stream.style,
        rate_hz=stream.rate_hz,
        bpm=stream.bpm,
        seed=stream.seed,
        intensity=stream.intensity,
        expression_strength=stream.expression_strength,
        source_model=stream.source_model,
    )


class _WasmSynthWorkerClient:
    """One persistent Node.js V8 worker process for `WasmSynthEngine` (`BUG-068`)."""

    def __init__(self, node_executable: str, worker_script: Path) -> None:
        self._node = node_executable
        self._script = worker_script
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None

    def run_job(self, job: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._proc = subprocess.Popen(
                    [self._node, str(self._script), "--serve"],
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

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                proc.stdin.flush()
                proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


class _WasmSynthWorkerPool:
    """Multi-process pool of persistent warm Node.js V8 synth workers (`BUG-068`)."""

    def __init__(self, node_executable: str, worker_script: Path, max_workers: int | None = None) -> None:
        self._node = node_executable
        self._script = worker_script
        n_cpu = os.cpu_count() or 4
        self._max_workers = max(2, min(8, int(max_workers or n_cpu)))
        self._idle: queue.LifoQueue[_WasmSynthWorkerClient] = queue.LifoQueue()
        self._all: list[_WasmSynthWorkerClient] = []
        self._create_lock = threading.Lock()
        self._sem = threading.Semaphore(self._max_workers)

    def run_job(self, job: dict[str, Any]) -> dict[str, Any]:
        self._sem.acquire()
        worker: _WasmSynthWorkerClient | None = None
        try:
            try:
                worker = self._idle.get_nowait()
            except queue.Empty:
                with self._create_lock:
                    worker = _WasmSynthWorkerClient(self._node, self._script)
                    self._all.append(worker)
            return worker.run_job(job)
        finally:
            if worker is not None:
                self._idle.put(worker)
            self._sem.release()

    def close(self) -> None:
        with self._create_lock:
            workers = list(self._all)
            self._all.clear()
        for w in workers:
            w.close()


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
        max_workers: int | None = None,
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
        self._pool: _WasmSynthWorkerPool | None = (
            _WasmSynthWorkerPool(self.node_executable, self.worker_script, max_workers=max_workers)
            if persistent
            else None
        )
        self._proc: subprocess.Popen[str] | None = None

    def close(self) -> None:
        pool = self._pool
        if pool is not None:
            pool.close()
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
        if self._pool is None:
            self._pool = _WasmSynthWorkerPool(self.node_executable, self.worker_script)
        return self._pool.run_job(job)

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
        try:
            return self._gesture_ctrl.generate(
                score_notes,
                duration_sec=duration_sec,
                style=canon_style,
                intensity=intensity,
                expression_strength=expression_strength,
                seed=seed,
            )
        except (ImportError, ModuleNotFoundError, FileNotFoundError, RuntimeError):
            # Graceful zero-GPU/zero-torch fallback (`BUG-040`): monophonic WASM cartridges always render cleanly!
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

    def render(self, request: RenderRequest) -> RenderResult:
        p = dict(request.params or {})
        want_sha = str(p.get("wasm_sha256") or "").strip() or None
        cart: WasmCartridge = resolve_cartridge(
            request.model_ref,
            search_roots=self.search_roots,
            expected_sha256=want_sha,
        )
        guide_notes, core_dur = phrase_notes_to_guide_notes(
            request.phrase_notes, bpm=request.bpm, length_bars=request.length_bars
        )
        sec_per_beat_req = 60.0 / max(1.0, float(request.bpm))
        tm = p.get("tempo_map")
        use_tm = tm is not None and not getattr(tm, "is_constant", True)
        tm_off_b = float(p.get("tempo_map_offset_beat", 0.0)) if use_tm else 0.0
        tm_t0 = float(tm.beat_to_sec(tm_off_b)) if use_tm else 0.0
        if use_tm:
            phrase_beats = max(0.25, float(request.length_bars) * float(request.beats_per_bar))
            core_dur = max(0.25, float(tm.beat_to_sec(tm_off_b + phrase_beats)) - tm_t0)
        tail_sec = max(0.0, float(p.get("tail_sec", cart.default_tail_sec)))
        total_dur = max(0.25, float(core_dur) + tail_sec)
        block_frames = int(p.get("block_frames", 64))
        total_frames = max(1, int(round(total_dur * cart.sample_rate)))

        score_notes: list[ScoreNote] = []
        shell_notes: list[Any] = []
        for n in guide_notes:
            shells = tuple(n.shells or ())
            if use_tm:
                b_s = float(n.start_sec) / sec_per_beat_req
                b_e = float(n.end_sec) / sec_per_beat_req
                n_start_s = max(0.0, float(tm.beat_to_sec(tm_off_b + b_s)) - tm_t0)
                n_end_s = max(n_start_s + 0.02, float(tm.beat_to_sec(tm_off_b + b_e)) - tm_t0)
            else:
                n_start_s = float(n.start_sec)
                n_end_s = float(n.end_sec)
            raw_dur = max(0.02, n_end_s - n_start_s)
            eff_dur = effective_note_duration(shells, raw_dur, sec_per_beat=sec_per_beat_req) if (shells and cart.polyphony_mode == "voice_bank") else raw_dur
            vel = float(n.velocity)
            if shells and cart.polyphony_mode == "voice_bank":
                _p, a_m, _b, _o = evaluate_note_shells(shells, 0.01, raw_dur, sec_per_beat=sec_per_beat_req)
                vel = max(0.05, min(1.0, vel * a_m))
            score_notes.append(
                ScoreNote(start_sec=n_start_s, end_sec=n_start_s + eff_dur, pitch=int(n.pitch), velocity=vel)
            )
            if shells:
                shell_notes.append(type("_ShNote", (), {"start_sec": n_start_s, "end_sec": n_end_s, "pitch": int(n.pitch), "shells": shells})())

        raw_knobs = p.get("knobs") if isinstance(p.get("knobs"), Mapping) else {}
        knob_overrides: dict[str, float] = {}
        for kdef in cart.knobs:
            if kdef.id in raw_knobs:
                knob_overrides[kdef.id] = kdef.clamp_value(raw_knobs[kdef.id])
            elif kdef.id in p:
                knob_overrides[kdef.id] = kdef.clamp_value(p[kdef.id])
            else:
                knob_overrides[kdef.id] = float(kdef.default)

        # Evaluate optional continuous per-block knob automation curves (`SPEC-055` / `WRK-062`)
        n_blocks_tot = max(1, int(math.ceil(total_frames / float(block_frames))))
        knob_block_curves: dict[str, np.ndarray] = {}
        raw_kc = p.get("knob_curves")
        if isinstance(raw_kc, Mapping) and raw_kc:
            from .mixer_dsp import evaluate_automation_samples

            k_by_id = {kd.id: kd for kd in cart.knobs}
            block_sr_eff = float(cart.sample_rate) / float(block_frames)
            for kid, segs_or_pts in raw_kc.items():
                kdef = k_by_id.get(str(kid))
                if kdef is None or not segs_or_pts:
                    continue
                if isinstance(segs_or_pts, list) and segs_or_pts and isinstance(segs_or_pts[0], Mapping):
                    # Direct `curve.points` list spanning the phrase
                    max_b = max(
                        float(request.length_bars) * float(request.beats_per_bar),
                        max(float(pt.get("beat", 0.0)) for pt in segs_or_pts),
                    )
                    segs = [(0.0, max(0.25, max_b), segs_or_pts)]
                else:
                    segs = list(segs_or_pts)
                if use_tm and abs(tm_off_b) > 1e-9:
                    segs = [(float(s0) + tm_off_b, float(sd), spts) for s0, sd, spts in segs]
                # Evaluate at block rate (fast: ~750 samples/sec instead of 48,000!)
                arr_b = evaluate_automation_samples(
                    segs,
                    num_samples=n_blocks_tot,
                    sample_rate=max(1, int(round(block_sr_eff))),
                    bpm=float(request.bpm),
                    lead_in_sec=-tm_t0 if use_tm else 0.0,
                    default_value=float(knob_overrides.get(kdef.id, kdef.default)),
                    tempo_map=tm if use_tm else None,
                )
                knob_block_curves[kdef.id] = np.clip(arr_b, float(kdef.min_val), float(kdef.max_val))

        warnings: list[str] = []
        missing_optional: list[str] = []
        gesture_model = "none"
        gesture_style = str(p.get("gesture_style") or cart.default_gesture_style)

        ipc_root = "/dev/shm" if (self._executor is None and os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK)) else None
        use_raw_pcm = self._executor is None
        with tempfile.TemporaryDirectory(prefix="ss_wasm_", dir=ipc_root) as tmp:
            tmp_dir = Path(tmp)
            out_wav = tmp_dir / "render.wav"
            out_pcm = tmp_dir / "render.f32"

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
            if use_raw_pcm:
                job["output_pcm_path"] = str(out_pcm)

            if cart.polyphony_mode == "voice_bank":
                init_slots, slot_changes = schedule_voice_bank_events(
                    cart,
                    score_notes,
                    knobs=knob_overrides,
                    knob_curves=knob_block_curves or None,
                    block_frames=block_frames,
                )
                job["init_slots"] = init_slots
                job["slot_changes"] = slot_changes
            else:
                intensity = float(p.get("intensity", 0.72))
                expr_str = float(p.get("expression_strength", 1.0))
                use_phys = bool(p.get("use_physics_fallback", False) or p.get("skip_eval", False))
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
                stream = apply_shells_to_gesture_stream(stream, shell_notes if use_tm else guide_notes, bpm=float(request.bpm))
                gesture_model = stream.source_model
                extra_ch = p.get("extra_gesture_channels") if isinstance(p.get("extra_gesture_channels"), Mapping) else None
                slot_frames, missing_optional = bind_gesture_slots(
                    cart,
                    stream,
                    knobs=knob_overrides,
                    knob_curves=knob_block_curves or None,
                    bpm=float(request.bpm),
                    duration_sec=total_dur,
                    block_frames=block_frames,
                    extra_channels=extra_ch,
                )
                slots_bin = tmp_dir / "slots.f64"
                np.ascontiguousarray(slot_frames, dtype="<f8").tofile(slots_bin)
                job["slot_frames_path"] = str(slots_bin)

            if self._executor is not None:
                with _WASM_RENDER_LOCK:
                    worker_res = self._executor(job)
            elif self._persistent:
                worker_res = self._run_persistent_job(job)
            else:
                worker_res = self._run_single_shot_job(job, tmp_dir)

            if use_raw_pcm and out_pcm.is_file():
                raw_f32 = np.fromfile(out_pcm, dtype=np.float32)
                n_fr = len(raw_f32) // 2
                audio = raw_f32[: n_fr * 2].reshape(n_fr, 2).copy()
                native_sr = int(cart.sample_rate)
            else:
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
        if not bool(p.get("skip_eval", False)) and not cart.drum_map and guide_notes:
            try:
                guide_audio = render_notes_to_guide(
                    guide_notes,
                    float(core_dur),
                    sample_rate=int(request.sample_rate),
                    sec_per_beat=60.0 / max(1.0, float(request.bpm)),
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
