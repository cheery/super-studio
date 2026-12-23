"""Low-latency live WASM Revolver Voice audition cache for MIDI controllers (`engine/wasm_audition.py`).

Renders short single-note stereo float32 buffers via a dedicated warm `WasmSynthEngine`
worker and caches them by `(cartridge_id, knobs_signature, pitch)` so tapping a MIDI keyboard
or pad plays real physical-modeling Gestate WASM instruments (Triangle, Drums, Marimba,
Bronze Bell, Polysaw, Violin, Windpipe, Bottleneck, Cymbal Plate, Membrane) in `< 1 ms`.
"""
from __future__ import annotations

from collections import OrderedDict
import math
import queue
import threading
from typing import Any, Mapping

import numpy as np

from .audio_io import ensure_stereo_f32
from .protocol import RenderRequest
from .wasm_cartridge import WasmCartridge, resolve_cartridge
from .wasm_synth_engine import WasmSynthEngine

_PERCUSSIVE_CARTRIDGE_HINTS = (
    "triangle",
    "drum",
    "cymbal",
    "marimba",
    "bell",
    "membrane",
    "perc",
)

_ANCHOR_PITCHES: tuple[int, ...] = (48, 54, 60, 66, 72)


def _knobs_signature(params: Mapping[str, Any] | None) -> tuple[tuple[str, float], ...]:
    if not isinstance(params, Mapping):
        return ()
    raw = params.get("knobs")
    if not isinstance(raw, Mapping):
        return ()
    items: list[tuple[str, float]] = []
    for k, v in raw.items():
        try:
            items.append((str(k), round(float(v), 4)))
        except (TypeError, ValueError):
            continue
    items.sort()
    return tuple(items)


def _is_percussive_cartridge(cart: WasmCartridge) -> bool:
    if cart.drum_map:
        return True
    low = f"{cart.id} {cart.name}".lower()
    return any(tok in low for tok in _PERCUSSIVE_CARTRIDGE_HINTS)


def _pitch_shift_resample(stereo: np.ndarray, semitones: float) -> np.ndarray:
    """Fast linear pitch-shift resample (< 0.4 ms) for instant cache-miss melodic MIDI preview."""
    if abs(semitones) < 1e-4 or stereo.shape[0] < 16:
        return stereo
    ratio = 2.0 ** (float(semitones) / 12.0)
    n_in = stereo.shape[0]
    n_out = max(16, int(round(n_in / ratio)))
    idx = np.linspace(0.0, float(n_in - 1), n_out, dtype=np.float32)
    i0 = np.floor(idx).astype(np.int64)
    i1 = np.minimum(n_in - 1, i0 + 1)
    frac = (idx - i0).reshape(-1, 1)
    out = stereo[i0] * (1.0 - frac) + stereo[i1] * frac
    return np.ascontiguousarray(out, dtype=np.float32)


def _trim_silence_tail(stereo: np.ndarray, sample_rate: int, *, min_sec: float = 0.25) -> np.ndarray:
    if stereo.shape[0] == 0:
        return stereo
    mag = np.max(np.abs(stereo), axis=1)
    nz = np.where(mag > 1.5e-3)[0]
    if nz.size == 0:
        return stereo[: min(stereo.shape[0], int(min_sec * sample_rate))]
    end = min(stereo.shape[0], max(int(min_sec * sample_rate), int(nz[-1]) + int(0.08 * sample_rate)))
    out = stereo[:end].copy()
    # Gentle 10 ms fade-out at trimmed tail for click-free end
    fo = min(out.shape[0] // 2, int(0.010 * sample_rate))
    if fo > 1:
        ramp = (0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, fo, dtype=np.float32)))).reshape(-1, 1)
        out[out.shape[0] - fo :] *= ramp
    return np.ascontiguousarray(out, dtype=np.float32)


class WasmLiveAuditionCache:
    """Background-warmed per-note WASM PCM cache for `< 1 ms` Revolver Voice MIDI auditioning."""

    def __init__(self, *, sample_rate: int = 48000, max_entries: int = 128) -> None:
        self.sample_rate = int(sample_rate)
        self.max_entries = max(16, int(max_entries))
        self._lock = threading.Lock()
        self._cache: OrderedDict[tuple[str, tuple[tuple[str, float], ...], int], np.ndarray] = OrderedDict()
        self._inflight: set[tuple[str, tuple[tuple[str, float], ...], int]] = set()
        self._engine: WasmSynthEngine | None = None
        self._queue: queue.Queue[tuple[str, dict[str, Any], int] | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._closed = False

    def _ensure_worker(self) -> None:
        if self._closed:
            return
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._worker_loop, name="super-studio-wasm-audition", daemon=True
                )
                self._worker.start()

    @staticmethod
    def voice_cartridge_spec(voice_payload: Mapping[str, Any] | None) -> tuple[str, dict[str, Any], WasmCartridge] | None:
        if not isinstance(voice_payload, Mapping):
            return None
        if str(voice_payload.get("engine_id") or "") != "wasm_synth":
            return None
        ref = str(voice_payload.get("model_ref") or "").strip()
        if not ref:
            return None
        try:
            cart = resolve_cartridge(ref)
        except Exception:
            return None
        params = dict(voice_payload.get("params") or {})
        return cart.id, params, cart

    def status_for_voice(self, voice_payload: Mapping[str, Any] | None) -> tuple[bool, int, int]:
        """Return `(is_wasm, cached_count, target_warm_count)` for UI status display."""
        spec = self.voice_cartridge_spec(voice_payload)
        if spec is None:
            return False, 0, 0
        cid, params, cart = spec
        ksig = _knobs_signature(params)
        targets = self._warm_pitches(cart)
        with self._lock:
            cached = sum(1 for p in targets if (cid, ksig, p) in self._cache)
        return True, cached, len(targets)

    @staticmethod
    def _warm_pitches(cart: WasmCartridge) -> list[int]:
        if cart.drum_map:
            pitches = sorted(int(k) for k in cart.drum_map.keys())
            if 60 not in pitches:
                pitches.append(60)
            return pitches[:10]
        return list(_ANCHOR_PITCHES)

    def prewarm_voice(self, voice_payload: Mapping[str, Any] | None) -> None:
        """Schedule asynchronous pre-rendering of key pitches for `voice_payload` (zero UI block)."""
        spec = self.voice_cartridge_spec(voice_payload)
        if spec is None or self._closed:
            return
        cid, params, cart = spec
        ksig = _knobs_signature(params)
        self._ensure_worker()
        for pitch in self._warm_pitches(cart):
            key = (cid, ksig, int(pitch))
            with self._lock:
                if key in self._cache or key in self._inflight:
                    continue
                self._inflight.add(key)
            self._queue.put((cid, dict(params), int(pitch)))

    def get_note_sample(
        self,
        voice_payload: Mapping[str, Any] | None,
        pitch: int,
        *,
        sync_if_missing: bool = False,
    ) -> tuple[np.ndarray, bool] | None:
        """Return `(stereo_f32, is_percussive)` in `< 1 ms` if warm (or pitch-shifted from nearest anchor).

        On cache miss, enqueues an exact background render so the next tap is 100% native.
        """
        spec = self.voice_cartridge_spec(voice_payload)
        if spec is None or self._closed:
            return None
        cid, params, cart = spec
        ksig = _knobs_signature(params)
        p_int = max(0, min(127, int(pitch)))
        perc = _is_percussive_cartridge(cart)
        key = (cid, ksig, p_int)

        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key], perc
            # Look for nearest cached pitch of the exact same `(cartridge, knobs)`
            best_p: int | None = None
            best_dist = 999
            for (c_k, k_k, p_k) in self._cache.keys():
                if c_k == cid and k_k == ksig:
                    d = abs(p_k - p_int)
                    if d < best_dist:
                        best_dist = d
                        best_p = p_k
            nearest_pcm = self._cache[(cid, ksig, best_p)] if best_p is not None else None

        if sync_if_missing:
            pcm = self._render_single_note(cid, params, p_int)
            if pcm is not None:
                self._store(key, pcm)
                return pcm, perc

        # Queue exact pitch render asynchronously so subsequent taps are 100% native
        self._ensure_worker()
        with self._lock:
            if key not in self._cache and key not in self._inflight:
                self._inflight.add(key)
                self._queue.put((cid, dict(params), p_int))

        if nearest_pcm is not None and best_p is not None:
            if cart.drum_map:
                # For drum/triangle cartridges, map uncached keys cleanly to nearest articulation without weird extreme shifts
                return nearest_pcm, perc
            if best_dist <= 12:
                return _pitch_shift_resample(nearest_pcm, float(p_int - best_p)), perc
        return None

    def _store(self, key: tuple[str, tuple[tuple[str, float], ...], int], pcm: np.ndarray) -> None:
        with self._lock:
            self._cache[key] = pcm
            self._cache.move_to_end(key)
            while len(self._cache) > self.max_entries:
                self._cache.popitem(last=False)
            self._inflight.discard(key)

    def _render_single_note(self, cartridge_id: str, params: dict[str, Any], pitch: int) -> np.ndarray | None:
        try:
            if self._engine is None:
                self._engine = WasmSynthEngine(persistent=True)
            cart = resolve_cartridge(cartridge_id)
            perc = _is_percussive_cartridge(cart)
            # Keep single-note renders snappy (~90-180 ms) while preserving natural shimmer/sustain
            tail_s = 0.95 if perc else 0.65
            dur_beats = 0.5 if perc else 3.0
            len_bars = 0.5 if perc else 1.0
            req_params = dict(params)
            req_params["cartridge"] = cartridge_id
            req_params["tail_sec"] = tail_s
            req_params["skip_eval"] = True
            req_params["use_physics_fallback"] = True
            req = RenderRequest(
                phrase_notes=[{"start_beat": 0.0, "dur_beats": dur_beats, "pitch": int(pitch), "velocity": 108}],
                lyrics_text="",
                bpm=240.0 if perc else 120.0,
                key="C major",
                length_bars=len_bars,
                voice_name=cart.name,
                voice_role="instrument",
                caption="",
                model_ref=cartridge_id,
                seed=42,
                sample_rate=self.sample_rate,
                params=req_params,
            )
            res = self._engine.render(req)
            arr = ensure_stereo_f32(res.audio)
            # Gentle makeup gain for polyphonic-headroom synths (up to +6 dB, target 0.38 peak)
            # so single-note MIDI preview feels responsive while keeping chord headroom clean.
            peak = float(np.max(np.abs(arr))) if arr.size else 0.0
            if 1e-4 < peak < 0.35:
                arr = np.ascontiguousarray(arr * min(2.0, 0.38 / peak), dtype=np.float32)
            return _trim_silence_tail(arr, self.sample_rate, min_sec=0.25)
        except Exception:
            return None

    def _worker_loop(self) -> None:
        while not self._closed:
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None or self._closed:
                break
            cid, params, pitch = item
            ksig = _knobs_signature(params)
            key = (cid, ksig, pitch)
            pcm = self._render_single_note(cid, params, pitch)
            if pcm is not None:
                self._store(key, pcm)
            else:
                with self._lock:
                    self._inflight.discard(key)

    def close(self) -> None:
        self._closed = True
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass
        w = self._worker
        if w is not None and w.is_alive() and w is not threading.current_thread():
            w.join(timeout=0.6)
        self._worker = None
        if self._engine is not None:
            try:
                self._engine.close()
            except Exception:
                pass
            self._engine = None
