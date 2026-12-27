"""Low-latency live WASM & Preview-FX audition cache for MIDI controllers (`engine/wasm_audition.py`).

Renders short single-note stereo float32 buffers via a dedicated warm `WasmSynthEngine`
worker (or warm NumPy built-in synth when routing Built-in Synth through the Mixer's
`preview` channel FX chain) and caches them by `(cartridge_id, knobs_signature, fx_sig, pitch)`
so tapping a MIDI keyboard or pad plays real physical-modeling Gestate WASM instruments AND
your Mixer `preview` channel FX pipeline (`hpf`/`eq3`/`comp`/`drive`/`chorus`/`delay`/`room`/
`limiter` + sends) in `< 1 ms`.
"""
from __future__ import annotations

from collections import OrderedDict
import math
import queue
import threading
from typing import Any, Mapping

import numpy as np

from core.tuning import tuning_from_spec
from .audio_io import ensure_stereo_f32
from .mixer_dsp import process_fx_chain
from .protocol import RenderRequest
from .wasm_cartridge import WasmCartridge, resolve_cartridge
from .wasm_synth_engine import WasmSynthEngine

BUILTIN_SYNTH_CARTRIDGE_ID = "__builtin_synth__"

_PERCUSSIVE_CARTRIDGE_HINTS = (
    "triangle",
    "drum",
    "cymbal",
    "marimba",
    "bell",
    "membrane",
    "perc",
    "sword",
    "anvil",
    "hammer",
    "jingle",
    "shaker",
    "tambourine",
    "waterdrop",
    "gong",
    "chime",
)

# Middle C first (~90 ms warm) so ±2 octaves play immediately via pitch-shift while bass/treble anchors finish.
_ANCHOR_PITCHES: tuple[int, ...] = (60, 48, 72, 36, 54, 66)


def _knobs_signature(params: Mapping[str, Any] | None) -> tuple[tuple[str, Any], ...]:
    if not isinstance(params, Mapping):
        return ()
    items: list[tuple[str, Any]] = []
    raw = params.get("knobs")
    if isinstance(raw, Mapping):
        for k, v in raw.items():
            try:
                items.append((str(k), round(float(v), 4)))
            except (TypeError, ValueError):
                continue
    if params.get("tuning"):
        try:
            t_obj = tuning_from_spec(params.get("tuning"))
            if t_obj is not None and not t_obj.is_12tet:
                items.append(("__tuning__", t_obj.signature()))
        except Exception:
            pass
    items.sort()
    return tuple(items)


def _fx_signature(fx_spec: Mapping[str, Any] | None) -> Any:
    if not isinstance(fx_spec, Mapping):
        return ()
    return fx_spec.get("sig") or ()


def _equal_power_pan(stereo: np.ndarray, pan: float) -> np.ndarray:
    p = max(-1.0, min(1.0, float(pan)))
    if abs(p) < 1e-4:
        return stereo
    ang = (p + 1.0) * (math.pi * 0.25)
    out = stereo.copy()
    # Normalize unity at center (cos(pi/4) == sin(pi/4) == 0.7071 -> scale by sqrt(2))
    out[:, 0] = stereo[:, 0] * float(math.cos(ang) * math.sqrt(2.0))
    out[:, 1] = stereo[:, 1] * float(math.sin(ang) * math.sqrt(2.0))
    return out


def apply_preview_fx_pipeline(
    stereo: np.ndarray,
    sample_rate: int,
    fx_spec: Mapping[str, Any] | None,
    *,
    apply_pan: bool = False,
    apply_gain: bool = False,
    extend_tail: bool = True,
) -> np.ndarray:
    """Process a stereo preview buffer through the Mixer's `preview` channel FX, sends & master FX."""
    arr = ensure_stereo_f32(stereo)
    if arr.shape[0] == 0 or not isinstance(fx_spec, Mapping):
        return arr

    # 1. Channel insert FX chain (`hpf`, `eq3`, `comp`, `drive`, `chorus`, `delay`, `room`, `limiter`)
    fx_mods = list(fx_spec.get("fx_modules") or ())
    if fx_mods:
        ch_out, _ = process_fx_chain(arr, int(sample_rate), fx_mods, extend_tail=extend_tail)
    else:
        ch_out = arr

    # 2. Optional channel sends (`preview` -> reverb/delay/etc. return buses)
    sends = list(fx_spec.get("sends") or ())
    mix_out = ch_out
    if sends:
        ch_gain_lin = 10.0 ** (float(fx_spec.get("gain_db", 0.0)) / 20.0)
        ch_pan = float(fx_spec.get("pan", 0.0))
        send_returns: list[np.ndarray] = []
        for s in sends:
            if bool(s.get("mute", False)):
                continue
            lvl = max(0.0, min(2.0, float(s.get("level", 0.0))))
            if lvl <= 1e-4:
                continue
            pre = bool(s.get("pre_fader", False))
            src = ch_out if pre else _equal_power_pan(ch_out * ch_gain_lin, ch_pan)
            raw_send = np.ascontiguousarray(src * lvl, dtype=np.float32)
            tgt_mods = list(s.get("modules") or ())
            if tgt_mods:
                s_proc, _ = process_fx_chain(raw_send, int(sample_rate), tgt_mods, extend_tail=extend_tail)
            else:
                s_proc = raw_send
            tgt_gain = 10.0 ** (float(s.get("gain_db", 0.0)) / 20.0)
            s_proc = _equal_power_pan(s_proc * tgt_gain, float(s.get("pan", 0.0)))
            send_returns.append(s_proc)

        if send_returns:
            max_len = max([ch_out.shape[0]] + [r.shape[0] for r in send_returns])
            dry_bus = ch_out
            if apply_gain:
                dry_bus = dry_bus * ch_gain_lin
            if apply_pan:
                dry_bus = _equal_power_pan(dry_bus, ch_pan)
            acc = np.zeros((max_len, 2), dtype=np.float32)
            acc[: dry_bus.shape[0]] += dry_bus
            for r in send_returns:
                acc[: r.shape[0]] += r
            mix_out = acc
            apply_gain = False
            apply_pan = False

    if apply_gain:
        mix_out = mix_out * float(10.0 ** (float(fx_spec.get("gain_db", 0.0)) / 20.0))
    if apply_pan:
        mix_out = _equal_power_pan(mix_out, float(fx_spec.get("pan", 0.0)))

    # 3. Master bus FX chain (e.g. mastering EQ / glue comp / limiter)
    master_mods = list(fx_spec.get("master_modules") or ())
    if master_mods:
        mix_out, _ = process_fx_chain(mix_out, int(sample_rate), master_mods, extend_tail=extend_tail)

    return np.ascontiguousarray(mix_out, dtype=np.float32)


def _apply_loop_edge_taper(buf: np.ndarray, loop_frames: int) -> np.ndarray:
    """Apply click-free cosine fade-in/out around `loop_frames` on a stereo buffer."""
    out_buf = np.array(buf[: max(len(buf), loop_frames)], dtype=np.float32, copy=True)
    if len(out_buf) >= loop_frames and loop_frames > 512:
        fade_n = min(384, loop_frames // 8)
        ramp_out = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fade_n, dtype=np.float32)))
        out_buf[loop_frames - fade_n : loop_frames] *= ramp_out[:, None]
        fade_in = min(96, loop_frames // 16)
        ramp_in = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade_in, dtype=np.float32)))
        out_buf[:fade_in] *= ramp_in[:, None]
    return out_buf


def build_preview_mixer_channels(
    stereo: np.ndarray,
    sample_rate: int,
    fx_spec: Mapping[str, Any],
    *,
    loop_frames: int | None = None,
    apply_loop_taper: bool = False,
    extend_tail: bool = True,
) -> list[dict[str, Any]]:
    """Build separate live C mixer channels for `preview` and each active Send return bus (`BUG-095`).

    Exposing each send target (e.g. `studio_room`) as its own `LiveAudioEngine` channel gives
    real per-channel VU metering on send return strips AND zero-latency live gain/pan/mute/solo
    control on return buses during Preview playback — matching `_sync_audio_for_track()` 1:1.
    """
    arr = ensure_stereo_f32(stereo)
    sr = int(sample_rate)
    if arr.shape[0] == 0:
        return [{
            "key": "preview",
            "audio": arr,
            "gain_db": float(fx_spec.get("gain_db", 0.0)),
            "pan": float(fx_spec.get("pan", 0.0)),
            "mute": bool(fx_spec.get("mute", False)),
            "solo": bool(fx_spec.get("solo", False)),
        }]

    # 1. `preview` channel insert FX
    fx_mods = list(fx_spec.get("fx_modules") or ())
    ch_out = process_fx_chain(arr, sr, fx_mods, extend_tail=extend_tail)[0] if fx_mods else arr

    # 2. Separate Send return buses aggregated by target `channel_key`
    sends = list(fx_spec.get("sends") or ())
    ch_gain_lin = 10.0 ** (float(fx_spec.get("gain_db", 0.0)) / 20.0)
    ch_pan = float(fx_spec.get("pan", 0.0))
    ch_muted = bool(fx_spec.get("mute", False))
    ret_accum: dict[str, np.ndarray] = {}
    ret_meta: dict[str, Mapping[str, Any]] = {}
    for s in sends:
        tgt_key = str(s.get("channel_key") or s.get("target_id") or "").strip()
        if not tgt_key or tgt_key.lower() == "preview":
            continue
        lvl = max(0.0, min(2.0, float(s.get("level", 0.0))))
        if lvl <= 1e-4:
            continue
        pre = bool(s.get("pre_fader", False))
        if ch_muted and not pre:
            continue
        src = ch_out if pre else _equal_power_pan(ch_out * ch_gain_lin, ch_pan)
        raw_send = np.ascontiguousarray(src * np.float32(lvl), dtype=np.float32)
        if tgt_key in ret_accum:
            prev_b = ret_accum[tgt_key]
            m_len = max(len(prev_b), len(raw_send))
            if len(prev_b) < m_len:
                padded = np.zeros((m_len, 2), dtype=np.float32)
                padded[: len(prev_b)] = prev_b
                prev_b = padded
            prev_b[: len(raw_send)] += raw_send
            ret_accum[tgt_key] = prev_b
        else:
            ret_accum[tgt_key] = raw_send
            ret_meta[tgt_key] = s

    master_mods = list(fx_spec.get("master_modules") or ())
    dry_out = process_fx_chain(ch_out, sr, master_mods, extend_tail=extend_tail)[0] if master_mods else ch_out
    if apply_loop_taper and loop_frames is not None and loop_frames > 512:
        dry_out = _apply_loop_edge_taper(dry_out, loop_frames)

    channels: list[dict[str, Any]] = [{
        "key": "preview",
        "audio": np.ascontiguousarray(dry_out, dtype=np.float32),
        "gain_db": float(fx_spec.get("gain_db", 0.0)),
        "pan": float(fx_spec.get("pan", 0.0)),
        "mute": ch_muted,
        "solo": bool(fx_spec.get("solo", False)),
    }]

    for tgt_key, raw_send in ret_accum.items():
        s = ret_meta[tgt_key]
        tgt_mods = list(s.get("modules") or ())
        s_proc = process_fx_chain(raw_send, sr, tgt_mods, extend_tail=extend_tail)[0] if tgt_mods else raw_send
        if master_mods:
            s_proc = process_fx_chain(s_proc, sr, master_mods, extend_tail=extend_tail)[0]
        if apply_loop_taper and loop_frames is not None and loop_frames > 512:
            s_proc = _apply_loop_edge_taper(s_proc, loop_frames)
        channels.append({
            "key": tgt_key,
            "audio": np.ascontiguousarray(s_proc, dtype=np.float32),
            "gain_db": float(s.get("gain_db", 0.0)),
            "pan": float(s.get("pan", 0.0)),
            "mute": bool(s.get("mute", False)),
            "solo": bool(s.get("solo", False)),
        })

    return channels


def _render_builtin_synth_note(pitch: int, sample_rate: int, tuning: Any | None = None) -> np.ndarray:
    """Fast (< 2 ms) warm 3-harmonic stereo note matching the native C audition synth."""
    sr = max(8000, int(sample_rate))
    hold_s = 1.5
    rel_s = 0.35
    n_hold = int(round(hold_s * sr))
    n_rel = int(round(rel_s * sr))
    n_tot = n_hold + n_rel
    t = np.arange(n_tot, dtype=np.float64) / float(sr)
    if tuning is not None and not getattr(tuning, "is_12tet", True):
        freq = float(tuning.midi_to_hz(float(pitch)))
    else:
        freq = 440.0 * (2.0 ** ((float(pitch) - 69.0) / 12.0))
    ph = 2.0 * math.pi * freq * t
    sig = 0.62 * np.sin(ph) + 0.25 * np.sin(2.0 * ph) + 0.13 * np.sin(3.0 * ph)
    env = np.ones(n_tot, dtype=np.float64)
    atk_n = max(1, int(round(0.008 * sr)))
    env[:atk_n] = np.linspace(0.0, 1.0, atk_n, dtype=np.float64)
    # Gentle natural hold decay + cosine release
    decay_t = np.maximum(0.0, t - 0.008)
    env *= np.exp(-0.55 * decay_t)
    rel_ramp = 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, n_rel, dtype=np.float64)))
    env[n_hold:] *= rel_ramp
    mono = (sig * env * 0.36).astype(np.float32)
    return np.ascontiguousarray(np.stack([mono, mono], axis=1), dtype=np.float32)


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
    """Background-warmed per-note WASM & Preview-FX PCM cache for `< 1 ms` live MIDI auditioning."""

    def __init__(self, *, sample_rate: int = 48000, max_entries: int = 128) -> None:
        self.sample_rate = int(sample_rate)
        self.max_entries = max(16, int(max_entries))
        self._lock = threading.Lock()
        self._engine_lock = threading.Lock()
        self._cache: OrderedDict[tuple[str, tuple[tuple[str, float], ...], Any, int], np.ndarray] = OrderedDict()
        self._inflight: set[tuple[str, tuple[tuple[str, float], ...], Any, int]] = set()
        self._engine: WasmSynthEngine | None = None
        self._queue: queue.Queue[tuple[str, str, dict[str, Any], dict[str, Any] | None, int] | None] = queue.Queue()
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
    def voice_cartridge_spec(
        voice_payload: Mapping[str, Any] | None,
    ) -> tuple[str, dict[str, Any], WasmCartridge | None] | None:
        if not isinstance(voice_payload, Mapping):
            return None
        eng_id = str(voice_payload.get("engine_id") or "")
        if eng_id == BUILTIN_SYNTH_CARTRIDGE_ID:
            params = dict(voice_payload.get("default_params") or voice_payload.get("params") or {})
            return BUILTIN_SYNTH_CARTRIDGE_ID, params, None
        if eng_id != "wasm_synth":
            return None
        ref = str(voice_payload.get("model_ref") or "").strip()
        if not ref:
            return None
        try:
            cart = resolve_cartridge(ref)
        except Exception:
            return None
        params = dict(voice_payload.get("default_params") or voice_payload.get("params") or {})
        return cart.id, params, cart

    def status_for_voice(
        self,
        voice_payload: Mapping[str, Any] | None,
        *,
        fx_spec: Mapping[str, Any] | None = None,
    ) -> tuple[bool, int, int]:
        """Return `(is_cached_source, cached_count, target_warm_count)` for UI status display."""
        spec = self.voice_cartridge_spec(voice_payload)
        if spec is None:
            return False, 0, 0
        cid, params, cart = spec
        ksig = _knobs_signature(params)
        fsig = _fx_signature(fx_spec)
        targets = self._warm_pitches(cart)
        with self._lock:
            cached = sum(1 for p in targets if (cid, ksig, fsig, p) in self._cache)
        return (cid != BUILTIN_SYNTH_CARTRIDGE_ID), cached, len(targets)

    @staticmethod
    def _warm_pitches(cart: WasmCartridge | None) -> list[int]:
        if cart is not None and cart.drum_map:
            pitches = sorted(int(k) for k in cart.drum_map.keys())
            if 60 not in pitches:
                pitches.append(60)
            return pitches[:10]
        return list(_ANCHOR_PITCHES)

    def prewarm_voice(
        self,
        voice_payload: Mapping[str, Any] | None,
        *,
        fx_spec: Mapping[str, Any] | None = None,
        prioritize: bool = False,
    ) -> None:
        """Schedule asynchronous pre-rendering of key pitches for `voice_payload` (zero UI block).

        When `prioritize=True` (e.g. stepping across synths in the Cartridge Browser), drops stale
        unstarted renders for other cartridges so the active synth warms first within ~100 ms.
        """
        spec = self.voice_cartridge_spec(voice_payload)
        if spec is None or self._closed:
            return
        cid, params, cart = spec
        render_ref = str(cart.cartridge_dir) if cart is not None else cid
        ksig = _knobs_signature(params)
        fsig = _fx_signature(fx_spec)
        fx_copy = dict(fx_spec) if isinstance(fx_spec, Mapping) else None
        if prioritize:
            self._drop_pending_other_than(cid, ksig, fsig)
        self._ensure_worker()
        for pitch in self._warm_pitches(cart):
            key = (cid, ksig, fsig, int(pitch))
            with self._lock:
                if key in self._cache or key in self._inflight:
                    continue
                self._inflight.add(key)
            self._queue.put((cid, render_ref, dict(params), fx_copy, int(pitch)))

    def _drop_pending_other_than(
        self,
        keep_cid: str,
        keep_ksig: tuple[tuple[str, float], ...],
        keep_fsig: Any,
    ) -> None:
        kept: list[tuple[str, str, dict[str, Any], dict[str, Any] | None, int]] = []
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is None:
                self._queue.put(None)
                break
            i_cid, i_ref, i_params, i_fx, i_pitch = item
            i_key = (i_cid, _knobs_signature(i_params), _fx_signature(i_fx), int(i_pitch))
            if i_cid == keep_cid and i_key[1] == keep_ksig and i_key[2] == keep_fsig:
                kept.append(item)
            else:
                with self._lock:
                    self._inflight.discard(i_key)
        for item in kept:
            self._queue.put(item)

    def get_note_sample(
        self,
        voice_payload: Mapping[str, Any] | None,
        pitch: int,
        *,
        fx_spec: Mapping[str, Any] | None = None,
        sync_if_missing: bool = False,
        sync_if_cold: bool = False,
    ) -> tuple[np.ndarray, bool] | None:
        """Return `(stereo_f32, is_percussive)` in `< 1 ms` if warm (or pitch-shifted from nearest anchor).

        On cache miss, enqueues an exact background render so the next tap is 100% native.
        When `sync_if_cold=True` and zero pitches are cached yet for this synth, renders the pressed
        pitch synchronously under `_engine_lock` so the very first MIDI tap plays the real WASM synth.
        """
        spec = self.voice_cartridge_spec(voice_payload)
        if spec is None or self._closed:
            return None
        cid, params, cart = spec
        render_ref = str(cart.cartridge_dir) if cart is not None else cid
        ksig = _knobs_signature(params)
        fsig = _fx_signature(fx_spec)
        fx_copy = dict(fx_spec) if isinstance(fx_spec, Mapping) else None
        p_int = max(0, min(127, int(pitch)))
        perc = _is_percussive_cartridge(cart) if cart is not None else False
        key = (cid, ksig, fsig, p_int)

        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key], perc
            # Look for nearest cached pitch of the exact same `(cartridge, knobs, fx_sig)`
            best_p: int | None = None
            best_dist = 999
            for (c_k, k_k, f_k, p_k) in self._cache.keys():
                if c_k == cid and k_k == ksig and f_k == fsig:
                    d = abs(p_k - p_int)
                    if d < best_dist:
                        best_dist = d
                        best_p = p_k
            nearest_pcm = self._cache[(cid, ksig, fsig, best_p)] if best_p is not None else None

        if sync_if_missing or (sync_if_cold and nearest_pcm is None):
            pcm = self._render_single_note(cid, params, p_int, fx_spec=fx_copy, render_ref=render_ref)
            if pcm is not None:
                self._store(key, pcm)
                return pcm, perc

        # Queue exact pitch render asynchronously so subsequent taps are 100% native
        self._ensure_worker()
        with self._lock:
            if key not in self._cache and key not in self._inflight:
                self._inflight.add(key)
                self._queue.put((cid, render_ref, dict(params), fx_copy, p_int))

        if nearest_pcm is not None and best_p is not None:
            if cart is not None and cart.drum_map:
                return nearest_pcm, perc
            if best_dist <= 24:
                shift_st = float(p_int - best_p)
                if params.get("tuning"):
                    try:
                        t_obj = tuning_from_spec(params.get("tuning"))
                        if t_obj is not None and not t_obj.is_12tet:
                            shift_st = 12.0 * math.log2(
                                max(1e-6, t_obj.midi_to_hz(p_int)) / max(1e-6, t_obj.midi_to_hz(best_p))
                            )
                    except Exception:
                        pass
                return _pitch_shift_resample(nearest_pcm, shift_st), perc
        return None

    def _store(self, key: tuple[str, tuple[tuple[str, float], ...], Any, int], pcm: np.ndarray) -> None:
        with self._lock:
            self._cache[key] = pcm
            self._cache.move_to_end(key)
            while len(self._cache) > self.max_entries:
                self._cache.popitem(last=False)
            self._inflight.discard(key)

    def _render_single_note(
        self,
        cartridge_id: str,
        params: dict[str, Any],
        pitch: int,
        *,
        fx_spec: Mapping[str, Any] | None = None,
        render_ref: str = "",
    ) -> np.ndarray | None:
        try:
            if cartridge_id == BUILTIN_SYNTH_CARTRIDGE_ID:
                t_obj = tuning_from_spec(params.get("tuning")) if params.get("tuning") else None
                arr = _render_builtin_synth_note(int(pitch), self.sample_rate, tuning=t_obj)
            else:
                ref = render_ref or cartridge_id
                cart = resolve_cartridge(ref)
                perc = _is_percussive_cartridge(cart)
                # Keep single-note renders snappy (~90-180 ms) while preserving natural shimmer/sustain
                tail_s = 0.95 if perc else 0.65
                dur_beats = 0.5 if perc else 3.0
                len_bars = 0.5 if perc else 1.0
                req_params = dict(params)
                req_params["cartridge"] = ref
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
                    model_ref=ref,
                    seed=42,
                    sample_rate=self.sample_rate,
                    params=req_params,
                )
                with self._engine_lock:
                    if self._closed:
                        return None
                    if self._engine is None:
                        self._engine = WasmSynthEngine(persistent=True)
                    res = self._engine.render(req)
                arr = ensure_stereo_f32(res.audio)
                # Gentle makeup gain for polyphonic-headroom synths (up to +6 dB, target 0.38 peak)
                # so single-note MIDI preview feels responsive while keeping chord headroom clean.
                peak = float(np.max(np.abs(arr))) if arr.size else 0.0
                if 1e-4 < peak < 0.35:
                    arr = np.ascontiguousarray(arr * min(2.0, 0.38 / peak), dtype=np.float32)

            if fx_spec:
                arr = apply_preview_fx_pipeline(
                    arr,
                    self.sample_rate,
                    fx_spec,
                    apply_pan=True,
                    apply_gain=False,
                    extend_tail=True,
                )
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
            cid, render_ref, params, fx_spec, pitch = item
            ksig = _knobs_signature(params)
            fsig = _fx_signature(fx_spec)
            key = (cid, ksig, fsig, pitch)
            pcm = self._render_single_note(cid, params, pitch, fx_spec=fx_spec, render_ref=render_ref)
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
        with self._engine_lock:
            if self._engine is not None:
                try:
                    self._engine.close()
                except Exception:
                    pass
                self._engine = None
