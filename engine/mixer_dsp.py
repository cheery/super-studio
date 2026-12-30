"""Pure-NumPy offline stereo FX DSP & role presets for Super Studio (`engine/mixer_dsp.py`).

Supports all 8 modular `fx_chain` module types:
  - `hpf`     : 1st/2nd-order Butterworth high-pass filter
  - `eq3`     : 3-band low-shelf (180 Hz) / peaking mid (1200 Hz) / high-shelf (5500 Hz)
  - `comp`    : Smooth RMS-envelope feed-forward compressor
  - `drive`   : Soft-clipping analog saturation / warmth
  - `chorus`  : Modulated stereo delay chorus
  - `delay`   : Stereo feedback echo (automatically extends tail!)
  - `room`    : Deterministic stereo Schroeder comb + early-reflection room reverb (automatically extends tail!)
  - `limiter` : Soft brickwall peak limiter (`ceiling_db`, default `-1.0 dBFS`)
"""
from __future__ import annotations

import ctypes
from concurrent.futures import ThreadPoolExecutor
import math
import threading
from typing import Any, Mapping, Sequence

import numpy as np

from .audio_io import ensure_stereo_f32

_NATIVE_DSP_LOCK = threading.Lock()
_NATIVE_DSP_LIB: Any = False  # False = uninitialized, None = unavailable, CDLL = loaded
_ROOM_IR_CACHE: dict[tuple[int, float], np.ndarray] = {}
_ROOM_IR_LOCK = threading.Lock()


def _get_native_dsp_lib() -> Any | None:
    """Lazily load compiled `studio_audio_slots.c` DSP kernels (`BUG-038`); returns `None` if unavailable."""
    global _NATIVE_DSP_LIB
    if _NATIVE_DSP_LIB is not False:
        return _NATIVE_DSP_LIB
    with _NATIVE_DSP_LOCK:
        if _NATIVE_DSP_LIB is not False:
            return _NATIVE_DSP_LIB
        try:
            from .live_audio import load_audio_library

            lib = load_audio_library()
            if hasattr(lib, "studio_biquad_cascade_f64") and hasattr(lib, "studio_compressor_env_f64"):
                _NATIVE_DSP_LIB = lib
            else:
                _NATIVE_DSP_LIB = None
        except Exception:
            _NATIVE_DSP_LIB = None
        return _NATIVE_DSP_LIB

# Curated role presets for non-engineer musicians
FX_ROLE_PRESETS: dict[str, list[dict[str, Any]]] = {
    "finnish_vocal": [
        {"type": "hpf", "enabled": True, "freq_hz": 100},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 1.5, "high_db": 2.0},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.5, "attack_ms": 10.0, "release_ms": 120.0},
    ],
    "deep_baritone_vocal": [
        {"type": "hpf", "enabled": True, "freq_hz": 75},
        {"type": "eq3", "enabled": True, "low_db": 0.5, "mid_db": 1.5, "high_db": 4.5},
        {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 3.2, "attack_ms": 8.0, "release_ms": 120.0},
    ],
    "gritty_baritone_vocal": [
        {"type": "hpf", "enabled": True, "freq_hz": 75},
        {"type": "comp", "enabled": True, "threshold_db": -20.0, "ratio": 4.0, "attack_ms": 6.0, "release_ms": 100.0},
        {"type": "eq3", "enabled": True, "low_db": 0.5, "mid_db": 3.0, "high_db": 5.0},
        {"type": "drive", "enabled": True, "amount": 0.75},
    ],
    "warm_piano": [
        {"type": "hpf", "enabled": True, "freq_hz": 65},
        {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": -0.5, "high_db": 0.5},
        {"type": "drive", "enabled": True, "amount": 0.15},
    ],
    "bass": [
        {"type": "hpf", "enabled": True, "freq_hz": 32},
        {"type": "eq3", "enabled": True, "low_db": 2.0, "mid_db": -1.5, "high_db": -2.0},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 4.0, "attack_ms": 15.0, "release_ms": 150.0},
    ],
    "studio_room_send": [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 1.8},
    ],
    "tape_delay_send": [
        {"type": "hpf", "enabled": True, "freq_hz": 220},
        {"type": "delay", "enabled": True, "time_ms": 375.0, "feedback": 0.38, "wet": 1.0},
    ],
    "master": [
        {"type": "hpf", "enabled": True, "freq_hz": 28},
        {"type": "comp", "enabled": True, "threshold_db": -12.0, "ratio": 2.0, "attack_ms": 20.0, "release_ms": 180.0},
        {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
    ],
}


def _biquad_coeffs_highpass(sr: int, freq_hz: float, q: float = 0.7071) -> tuple[float, float, float, float, float]:
    fc = max(10.0, min(0.45 * sr, float(freq_hz)))
    w0 = 2.0 * math.pi * fc / sr
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * q)
    a0 = 1.0 + alpha
    return (
        ((1.0 + cos_w0) / 2.0) / a0,
        (-(1.0 + cos_w0)) / a0,
        ((1.0 + cos_w0) / 2.0) / a0,
        (-2.0 * cos_w0) / a0,
        (1.0 - alpha) / a0,
    )


def _biquad_coeffs_shelf(sr: int, freq_hz: float, gain_db: float, *, high: bool) -> tuple[float, float, float, float, float] | None:
    if abs(gain_db) < 1e-3:
        return None
    A = 10.0 ** (float(gain_db) / 40.0)
    fc = max(20.0, min(0.45 * sr, float(freq_hz)))
    w0 = 2.0 * math.pi * fc / sr
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / 2.0 * math.sqrt(2.0)
    two_sqrt_a_alpha = 2.0 * math.sqrt(A) * alpha
    if not high:
        a0 = (A + 1.0) + (A - 1.0) * cos_w0 + two_sqrt_a_alpha
        return (
            A * ((A + 1.0) - (A - 1.0) * cos_w0 + two_sqrt_a_alpha) / a0,
            2.0 * A * ((A - 1.0) - (A + 1.0) * cos_w0) / a0,
            A * ((A + 1.0) - (A - 1.0) * cos_w0 - two_sqrt_a_alpha) / a0,
            -2.0 * ((A - 1.0) + (A + 1.0) * cos_w0) / a0,
            ((A + 1.0) + (A - 1.0) * cos_w0 - two_sqrt_a_alpha) / a0,
        )
    a0 = (A + 1.0) - (A - 1.0) * cos_w0 + two_sqrt_a_alpha
    return (
        A * ((A + 1.0) + (A - 1.0) * cos_w0 + two_sqrt_a_alpha) / a0,
        -2.0 * A * ((A - 1.0) + (A + 1.0) * cos_w0) / a0,
        A * ((A + 1.0) + (A - 1.0) * cos_w0 - two_sqrt_a_alpha) / a0,
        2.0 * ((A - 1.0) - (A + 1.0) * cos_w0) / a0,
        ((A + 1.0) - (A - 1.0) * cos_w0 - two_sqrt_a_alpha) / a0,
    )


def _biquad_coeffs_peaking(sr: int, freq_hz: float, gain_db: float, q: float = 1.0) -> tuple[float, float, float, float, float] | None:
    if abs(gain_db) < 1e-3:
        return None
    A = 10.0 ** (float(gain_db) / 40.0)
    w0 = 2.0 * math.pi * max(20.0, min(0.45 * sr, float(freq_hz))) / sr
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * q)
    a0 = 1.0 + alpha / A
    return (
        (1.0 + alpha * A) / a0,
        (-2.0 * cos_w0) / a0,
        (1.0 - alpha * A) / a0,
        (-2.0 * cos_w0) / a0,
        (1.0 - alpha / A) / a0,
    )


def _apply_biquad_cascade(
    audio: np.ndarray,
    sections: Sequence[tuple[float, float, float, float, float]],
    *,
    in_place: bool = False,
) -> np.ndarray:
    """Apply one or more 2nd-order IIR biquad sections (native C -> scipy -> fast overlap-add FFT)."""
    if not sections or len(audio) == 0:
        return audio
    # 1. Fast GIL-free C Direct Form II Transposed causal IIR cascade (~25 ms for 140s stereo!)
    lib = _get_native_dsp_lib()
    if lib is not None and audio.ndim == 2 and audio.shape[1] == 2:
        if in_place and audio.dtype == np.float64 and audio.flags["C_CONTIGUOUS"]:
            out = audio
        else:
            out = np.array(audio, dtype=np.float64, copy=True, order="C")
        sec_arr = np.ascontiguousarray(sections, dtype=np.float64)
        lib.studio_biquad_cascade_f64(
            ctypes.c_void_p(out.ctypes.data),
            ctypes.c_int64(out.shape[0]),
            ctypes.c_void_p(sec_arr.ctypes.data),
            ctypes.c_int32(sec_arr.shape[0]),
        )
        return out
    try:
        from scipy.signal import lfilter  # type: ignore

        out = audio
        for b0, b1, b2, a1, a2 in sections:
            out = lfilter([b0, b1, b2], [1.0, a1, a2], out, axis=0)
        return out
    except Exception:
        n = len(audio)
        # Fast L2-cache-friendly overlap-add FFT convolution (avoids 16M-point giant FFTs!)
        ir_pad = 4096
        fft_n = 16384
        hop = fft_n - ir_pad
        w = 2.0 * math.pi * np.fft.rfftfreq(fft_n)
        z1 = np.exp(-1j * w)
        z2 = z1 * z1
        H = np.ones_like(z1, dtype=np.complex128)
        for b0, b1, b2, a1, a2 in sections:
            H *= (b0 + b1 * z1 + b2 * z2) / (1.0 + a1 * z1 + a2 * z2)
        h = np.fft.irfft(H, n=fft_n)[:ir_pad]
        Hf = np.fft.rfft(h, n=fft_n)
        if n <= hop:
            X = np.fft.rfft(audio, n=fft_n, axis=0)
            return np.fft.irfft(X * Hf[:, None], n=fft_n, axis=0)[:n]
        n_blocks = (n + hop - 1) // hop
        pad_len = n_blocks * hop
        buf = np.zeros((pad_len, audio.shape[1]), dtype=np.float64)
        buf[:n] = audio
        frames = buf.reshape(n_blocks, hop, audio.shape[1])
        out = np.zeros((pad_len + ir_pad, audio.shape[1]), dtype=np.float64)
        chunk = 32
        for i in range(0, n_blocks, chunk):
            j = min(n_blocks, i + chunk)
            Y = np.fft.irfft(np.fft.rfft(frames[i:j], n=fft_n, axis=1) * Hf[None, :, None], n=fft_n, axis=1)
            for k in range(j - i):
                p = (i + k) * hop
                out[p : p + fft_n] += Y[k]
        return out[:n]


def _apply_biquad(audio: np.ndarray, b0: float, b1: float, b2: float, a1: float, a2: float) -> np.ndarray:
    """Fast vectorized-per-channel biquad filter using scipy if present, else exact NumPy FFT transfer function."""
    return _apply_biquad_cascade(audio, ((b0, b1, b2, a1, a2),))


def _biquad_highpass(audio: np.ndarray, sr: int, freq_hz: float, q: float = 0.7071) -> np.ndarray:
    return _apply_biquad_cascade(audio, (_biquad_coeffs_highpass(sr, freq_hz, q=q),))


# Instrument-physical sub-register high-pass cutoffs (`BUG-079`): removes subsonic/DC drift and
# URMP room/HVAC rumble (`0–120 Hz`) via maximally-flat 4th-order Butterworth (`24 dB/oct`) without
# attenuating any playable fundamental (e.g. violin G3 = 196 Hz is -0.12 dB at fc=125 Hz).
STEM_RUMBLE_HPF_HZ: dict[str, float] = {
    "violin": 125.0,
    "woodwind": 125.0,
    "acoustic_guitar": 60.0,
    "electric_guitar": 60.0,
    "cello": 48.0,
    "strings": 45.0,
    "brass": 45.0,
    "piano": 24.0,
    "electric_piano": 24.0,
    "organ": 24.0,
    "synth_pad": 24.0,
    "bass": 24.0,
    "drums": 24.0,
}


def apply_stem_rumble_hpf(
    audio: np.ndarray,
    sr: int,
    instrument: str = "piano",
) -> np.ndarray:
    """Apply maximally-flat 4th-order Butterworth HPF tuned to `instrument`'s physical register (`BUG-079`)."""
    arr = np.asarray(audio, dtype=np.float64)
    if arr.size == 0:
        return np.asarray(audio, dtype=np.float32)
    fc = float(STEM_RUMBLE_HPF_HZ.get(str(instrument or "").strip().lower(), 24.0))
    # True 4th-order Butterworth pole Qs: maximally flat passband, zero pre-ringing, 24 dB/oct rolloff
    sections = (
        _biquad_coeffs_highpass(int(sr), fc, q=0.5411961),
        _biquad_coeffs_highpass(int(sr), fc, q=1.3065630),
    )
    if arr.ndim == 1:
        st = np.column_stack([arr, arr])
        out = _apply_biquad_cascade(st, sections, in_place=True)
        return out[:, 0].astype(np.float32)
    out = _apply_biquad_cascade(arr, sections, in_place=False)
    return out.astype(np.float32)


def _biquad_shelf(audio: np.ndarray, sr: int, freq_hz: float, gain_db: float, *, high: bool) -> np.ndarray:
    c = _biquad_coeffs_shelf(sr, freq_hz, gain_db, high=high)
    return audio if c is None else _apply_biquad_cascade(audio, (c,))


def _biquad_peaking(audio: np.ndarray, sr: int, freq_hz: float, gain_db: float, q: float = 1.0) -> np.ndarray:
    c = _biquad_coeffs_peaking(sr, freq_hz, gain_db, q=q)
    return audio if c is None else _apply_biquad_cascade(audio, (c,))


def _apply_compressor(
    audio: np.ndarray,
    sr: int,
    threshold_db: float,
    ratio: float,
    attack_ms: float,
    release_ms: float,
    *,
    makeup_db: float | None = None,
    sidechain_audio: np.ndarray | None = None,
) -> np.ndarray:
    ratio = max(1.0, float(ratio))
    if ratio <= 1.01:
        return audio
    # Block-level smooth RMS envelope (1 ms hops) for musical dynamic control and zero zipper noise.
    # When `sidechain_audio` is provided, compute gain reduction from the sidechain detector (no auto-makeup!).
    hop = max(1, int(round(0.001 * sr)))
    n = len(audio)
    if sidechain_audio is not None and len(sidechain_audio) > 0:
        sc = ensure_stereo_f32(sidechain_audio).astype(np.float64)
        if len(sc) < n:
            sc = np.pad(sc, ((0, n - len(sc)), (0, 0)))
        else:
            sc = sc[:n]
        det_sq = np.mean(sc * sc, axis=1)
    else:
        det_sq = np.mean(audio * audio, axis=1)
    n_blocks = max(1, (n + hop - 1) // hop)
    padded = np.pad(det_sq, (0, n_blocks * hop - n))
    block_rms = np.sqrt(np.maximum(padded.reshape(n_blocks, hop).mean(axis=1), 0.0))

    atk_coeff = math.exp(-1.0 / max(0.5, float(attack_ms)))
    rel_coeff = math.exp(-1.0 / max(1.0, float(release_ms)))
    env = np.empty(n_blocks, dtype=np.float64)
    lib = _get_native_dsp_lib()
    if lib is not None:
        rms_c = np.ascontiguousarray(block_rms, dtype=np.float64)
        lib.studio_compressor_env_f64(
            ctypes.c_void_p(rms_c.ctypes.data),
            ctypes.c_void_p(env.ctypes.data),
            ctypes.c_int64(n_blocks),
            ctypes.c_double(atk_coeff),
            ctypes.c_double(rel_coeff),
        )
    else:
        cur = 0.0
        for i in range(n_blocks):
            v = float(block_rms[i])
            cur = atk_coeff * cur + (1.0 - atk_coeff) * v if v > cur else rel_coeff * cur + (1.0 - rel_coeff) * v
            env[i] = cur

    env_db = 20.0 * np.log10(np.maximum(env, 1e-7))
    over = np.maximum(0.0, env_db - float(threshold_db))
    gr_db = over * (1.0 - 1.0 / ratio)
    gain_blocks = 10.0 ** (-gr_db / 20.0)
    gain_samples = np.repeat(gain_blocks, hop)[:n]
    out = audio * gain_samples[:, None]

    # Apply explicit makeup_db, or energy-weighted auto-makeup for self-compression so turning
    # on a compressor tightens dynamics without dropping bass/drum channel loudness by 3-7 dB.
    if sidechain_audio is None:
        if makeup_db is not None:
            mk = float(makeup_db)
        else:
            in_rms = float(np.sqrt(np.mean(audio * audio)))
            out_rms = float(np.sqrt(np.mean(out * out)))
            if in_rms > 1e-6 and out_rms > 1e-6 and out_rms < in_rms:
                loss_db = 20.0 * math.log10(in_rms / out_rms)
                mk = min(6.0, loss_db * 0.85)
            else:
                mk = 0.0
        if abs(mk) > 1e-4:
            out = out * (10.0 ** (mk / 20.0))
    elif makeup_db is not None and abs(float(makeup_db)) > 1e-4:
        out = out * (10.0 ** (float(makeup_db) / 20.0))
    return out


def _apply_drive(audio: np.ndarray, amount: float) -> np.ndarray:
    amt = max(0.0, min(1.0, float(amount)))
    if amt <= 1e-4:
        return audio
    pre = np.float32(1.0 + amt * 5.0)
    inv_norm = np.float32(1.0 / math.tanh(float(pre)))
    a32 = np.asarray(audio, dtype=np.float32)
    sat = a32 * pre
    np.tanh(sat, out=sat)
    sat *= inv_norm
    # Unity-RMS gain-staging compensation via fast L2 norm (avoids 2 extra 100MB float64 temporaries!)
    in_norm = float(np.linalg.norm(a32))
    out_norm = float(np.linalg.norm(sat))
    if in_norm > 1e-6 and out_norm > 1e-6:
        sat *= np.float32(min(1.0, in_norm / out_norm))
    return sat.astype(np.float64)


def _apply_chorus(audio: np.ndarray, sr: int, depth_ms: float = 6.0, rate_hz: float = 0.8, wet: float = 0.3) -> np.ndarray:
    wet = max(0.0, min(1.0, float(wet)))
    if wet <= 1e-4:
        return audio
    n = len(audio)
    t = np.arange(n, dtype=np.float64) / sr
    base_delay = 0.015 * sr
    mod_amp = max(0.5, float(depth_ms)) * 0.001 * sr
    out = np.empty_like(audio, dtype=np.float64)
    idx = np.arange(n, dtype=np.float64)
    for ch, phase in ((0, 0.0), (1, math.pi * 0.5)):
        delay = base_delay + mod_amp * (0.5 + 0.5 * np.sin(2.0 * math.pi * float(rate_hz) * t + phase))
        read_pos = np.clip(idx - delay, 0.0, max(0.0, n - 1.001))
        wet_sig = np.interp(read_pos, idx, audio[:, ch])
        out[:, ch] = (1.0 - wet * 0.5) * audio[:, ch] + wet * wet_sig
    return out


def _apply_delay(audio: np.ndarray, sr: int, time_ms: float = 350.0, feedback: float = 0.35, wet: float = 0.25) -> np.ndarray:
    wet = max(0.0, min(1.0, float(wet)))
    fb = max(0.0, min(0.85, float(feedback)))
    delay_samp = max(1, int(round(max(20.0, float(time_ms)) * 0.001 * sr)))
    if wet <= 1e-4:
        return audio
    n = len(audio)
    wet_buf = np.zeros_like(audio, dtype=np.float64)
    # Multi-tap geometric echo cascade (exact for finite tap count, super fast in NumPy!)
    gain = 1.0
    tap = 1
    while gain > 0.003 and tap * delay_samp < n:
        shift = tap * delay_samp
        # Subtle ping-pong stereo alternation
        src = audio[: n - shift] if tap % 2 == 1 else audio[: n - shift, ::-1]
        wet_buf[shift:] += src * gain
        gain *= fb
        tap += 1
    dry_gain = 1.0 - wet if wet >= 0.99 else 1.0
    return audio * dry_gain + wet_buf * wet


def _get_room_ir(sr: int, decay: float) -> np.ndarray:
    key = (int(sr), round(float(decay), 4))
    with _ROOM_IR_LOCK:
        cached = _ROOM_IR_CACHE.get(key)
        if cached is not None:
            return cached
    ir_len = max(1024, int(round(sr * decay)))
    rng = np.random.default_rng(1337)
    t = np.linspace(0.0, 1.0, ir_len, dtype=np.float64)
    env = np.exp(-5.5 * t)
    ir = np.empty((ir_len, 2), dtype=np.float64)
    ir[:, 0] = rng.standard_normal(ir_len) * env
    ir[:, 1] = rng.standard_normal(ir_len) * env
    # Subtle early reflections + gentle low-pass warmth
    ir = _biquad_shelf(ir, sr, 4500.0, -4.0, high=True)
    ir /= max(1e-6, float(np.sqrt(np.sum(ir[:, 0] ** 2))))
    ir32 = np.ascontiguousarray(ir, dtype=np.float32)
    with _ROOM_IR_LOCK:
        if len(_ROOM_IR_CACHE) >= 16:
            _ROOM_IR_CACHE.pop(next(iter(_ROOM_IR_CACHE)))
        _ROOM_IR_CACHE[key] = ir32
    return ir32


def _apply_room(audio: np.ndarray, sr: int, wet: float = 0.22, decay_sec: float = 1.5) -> np.ndarray:
    wet = max(0.0, min(1.0, float(wet)))
    if wet <= 1e-4:
        return audio
    decay = max(0.2, min(6.0, float(decay_sec)))
    ir32 = _get_room_ir(sr, decay)
    ir_len = len(ir32)

    # Fast partitioned overlap-add float32 FFT convolution (avoids 16M-point FFT RAM/cache thrash!)
    n = len(audio)
    a32 = np.ascontiguousarray(audio, dtype=np.float32)
    blk = 131072
    if n <= blk:
        fft_n = 1 << (n + ir_len - 1).bit_length()
        H = np.fft.rfft(ir32, n=fft_n, axis=0)
        wet_sig = np.fft.irfft(np.fft.rfft(a32, n=fft_n, axis=0) * H, n=fft_n, axis=0)[:n]
    else:
        fft_n = 1 << (blk + ir_len - 1).bit_length()
        H = np.fft.rfft(ir32, n=fft_n, axis=0).astype(np.complex64)
        out = np.zeros((n + ir_len, 2), dtype=np.float32)
        active_starts = [s for s in range(0, n, blk) if np.any(a32[s : min(n, s + blk)])]
        if len(active_starts) > 2:
            def _conv_blk(s: int) -> tuple[int, np.ndarray]:
                seg = a32[s : min(n, s + blk)]
                Y = np.fft.irfft(np.fft.rfft(seg, n=fft_n, axis=0) * H, n=fft_n, axis=0).astype(np.float32)
                return s, Y

            with ThreadPoolExecutor(max_workers=min(8, len(active_starts))) as pool:
                for s, Y in pool.map(_conv_blk, active_starts):
                    take = min(fft_n, len(out) - s)
                    out[s : s + take] += Y[:take]
        else:
            for s in active_starts:
                seg = a32[s : min(n, s + blk)]
                Y = np.fft.irfft(np.fft.rfft(seg, n=fft_n, axis=0) * H, n=fft_n, axis=0).astype(np.float32)
                take = min(fft_n, len(out) - s)
                out[s : s + take] += Y[:take]
        wet_sig = out[:n]
    dry_gain = 0.0 if wet >= 0.99 else (1.0 - wet * 0.35)
    if dry_gain == 0.0:
        return (wet_sig * wet).astype(np.float64)
    return audio * dry_gain + wet_sig.astype(np.float64) * wet


def _apply_limiter(audio: np.ndarray, ceiling_db: float = -1.0) -> np.ndarray:
    ceil = 10.0 ** (min(0.0, float(ceiling_db)) / 20.0)
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    if peak <= ceil:
        return audio
    return ceil * np.tanh(audio / ceil)


def estimate_fx_added_tail_sec(modules: Sequence[Mapping[str, Any]]) -> float:
    """Calculate how much extra decay tail (seconds) enabled time-based FX (`room`, `delay`) require."""
    extra = 0.0
    for mod in modules:
        if not mod.get("enabled", True):
            continue
        mtype = str(mod.get("type", "")).lower()
        if mtype == "room" and float(mod.get("wet", 0.2)) > 1e-3:
            extra = max(extra, max(0.3, min(5.0, float(mod.get("decay_sec", 1.5)))))
        elif mtype == "delay" and float(mod.get("wet", 0.2)) > 1e-3:
            t_s = max(0.05, float(mod.get("time_ms", 350.0)) * 0.001)
            fb = max(0.0, min(0.85, float(mod.get("feedback", 0.35))))
            # Time until echoes drop below -40 dB (0.01)
            n_taps = 1 if fb <= 0.01 else min(16, int(math.ceil(math.log(0.01) / math.log(fb))))
            extra = max(extra, min(5.0, t_s * n_taps))
        elif mtype == "wasm_fx":
            cid = str(mod.get("cartridge_id") or "").strip()
            knobs = mod.get("knobs") if isinstance(mod.get("knobs"), Mapping) else {}
            wet = float(knobs.get("wet", 1.0)) if knobs else 1.0
            if cid and wet > 1e-3:
                try:
                    from .wasm_fx import resolve_fx_cartridge

                    cart = resolve_fx_cartridge(
                        cid,
                        expected_sha256=str(mod.get("wasm_sha256") or "").strip() or None,
                    )
                    extra = max(extra, min(24.0, float(cart.default_tail_sec)))
                except Exception:
                    pass
    return round(extra, 4)


def has_fx_knob_curves(
    auto_by_target: Mapping[tuple[str, str], Sequence[tuple[float, float, Sequence[Mapping[str, Any]]]]],
    *,
    fx_chain_id: str,
    channel_key: str,
    modules: Sequence[Mapping[str, Any]],
) -> bool:
    """Cheap O(1) check for whether any enabled `wasm_fx` module in `modules` has automated knob curves."""
    if not auto_by_target or not modules:
        return False
    ch_low = str(channel_key or "").strip().lower()
    fx_ch = f"fx:{str(fx_chain_id or '').strip().lower()}" if fx_chain_id else ""
    for mi, mod in enumerate(modules):
        if not mod.get("enabled", True) or str(mod.get("type", "")).lower() != "wasm_fx":
            continue
        prefixes = (f"{mi}:knob.", f"fx.{mi}.knob.")
        for (a_ch, a_pr), segs in auto_by_target.items():
            if segs and a_ch in (ch_low, fx_ch) and any(a_pr.startswith(pfx) for pfx in prefixes):
                return True
    return False


def collect_fx_knob_curves(
    auto_by_target: Mapping[tuple[str, str], Sequence[tuple[float, float, Sequence[Mapping[str, Any]]]]],
    *,
    fx_chain_id: str,
    channel_key: str,
    modules: Sequence[Mapping[str, Any]],
    num_samples: int,
    sample_rate: int,
    bpm: float,
    lead_in_sec: float = 0.0,
    tempo_map: Any | None = None,
) -> dict[int, dict[str, np.ndarray]]:
    """Collect per-sample automated WASM FX knob curves (`SPEC-055` / `WRK-062`) matching `modules`.

    Matches `track.automations` targeting either:
      - `("fx:<fx_chain_id>", "<mod_idx>:knob.<knob_id>")` (written by MIDI CC-Learn recording), or
      - `("<channel_key>", "<mod_idx>:knob.<knob_id>")` / `("<channel_key>", "fx.<mod_idx>.knob.<knob_id>")`.
    """
    if not auto_by_target or not modules or num_samples <= 0:
        return {}
    ch_low = str(channel_key or "").strip().lower()
    fx_ch = f"fx:{str(fx_chain_id or '').strip().lower()}" if fx_chain_id else ""
    out: dict[int, dict[str, np.ndarray]] = {}
    for mi, mod in enumerate(modules):
        if not mod.get("enabled", True) or str(mod.get("type", "")).lower() != "wasm_fx":
            continue
        base_knobs = mod.get("knobs") if isinstance(mod.get("knobs"), Mapping) else {}
        prefixes = (f"{mi}:knob.", f"fx.{mi}.knob.")
        for (a_ch, a_pr), segs in auto_by_target.items():
            if not segs:
                continue
            if a_ch not in (ch_low, fx_ch):
                continue
            kid = ""
            for pfx in prefixes:
                if a_pr.startswith(pfx):
                    kid = a_pr[len(pfx) :].strip()
                    break
            if not kid:
                continue
            default_v = float(base_knobs.get(kid, 0.5))
            curve = evaluate_automation_samples(
                segs,
                num_samples=num_samples,
                sample_rate=sample_rate,
                bpm=bpm,
                lead_in_sec=lead_in_sec,
                default_value=default_v,
                tempo_map=tempo_map,
            )
            out.setdefault(mi, {})[kid] = curve
    return out


def process_fx_chain(
    audio: np.ndarray,
    sample_rate: int,
    modules: Sequence[Mapping[str, Any]],
    *,
    extend_tail: bool = True,
    sidechain_buffers: Mapping[str, np.ndarray] | None = None,
    fx_knob_curves: Mapping[int, Mapping[str, np.ndarray]] | None = None,
) -> tuple[np.ndarray, float]:
    """Process stereo `audio` through an ordered list of FX modules.

    Supports multi-input FX modules (e.g., `comp` with `sidechain_node_id` looked up in
    `sidechain_buffers`). When `extend_tail=True`, automatically zero-pads the input by
    `estimate_fx_added_tail_sec(modules)` before applying time-based effects.
    Returns `(processed_float32_stereo, added_tail_sec)`.
    """
    arr = ensure_stereo_f32(audio).astype(np.float64)
    added_tail_sec = estimate_fx_added_tail_sec(modules) if extend_tail else 0.0
    if added_tail_sec > 0.0:
        pad_n = int(round(added_tail_sec * sample_rate))
        arr = np.concatenate([arr, np.zeros((pad_n, 2), dtype=np.float64)], axis=0)

    sc_map = sidechain_buffers or {}
    # Fuse consecutive linear biquad modules (`hpf`, `eq3`) into one single pass for maximum throughput!
    pending_biquads: list[tuple[float, float, float, float, float]] = []
    pending_wasm: list[tuple[Any, ...]] = []

    def _flush_biquads() -> None:
        nonlocal arr
        if pending_biquads:
            arr = _apply_biquad_cascade(arr, pending_biquads, in_place=True)
            pending_biquads.clear()

    def _flush_wasm() -> None:
        nonlocal arr
        if pending_wasm:
            from .wasm_fx import process_wasm_fx_chain

            out_f32, _fx_tail, _metrics = process_wasm_fx_chain(
                arr.astype(np.float32),
                sample_rate,
                pending_wasm,
                extend_tail=False,
            )
            arr = out_f32.astype(np.float64)
            pending_wasm.clear()

    for mod_idx, mod in enumerate(modules):
        if not mod.get("enabled", True):
            continue
        mtype = str(mod.get("type", "")).lower()
        if mtype == "wasm_fx":
            _flush_biquads()
            cid = str(mod.get("cartridge_id") or "").strip()
            if cid:
                knobs = mod.get("knobs") if isinstance(mod.get("knobs"), Mapping) else {}
                want_sha = str(mod.get("wasm_sha256") or "").strip() or None
                kcurves = fx_knob_curves.get(mod_idx) if fx_knob_curves else None
                pending_wasm.append((cid, knobs, want_sha, kcurves))
            continue
        _flush_wasm()
        if mtype == "hpf":
            pending_biquads.append(_biquad_coeffs_highpass(sample_rate, float(mod.get("freq_hz", 80.0))))
        elif mtype == "eq3":
            for c in (
                _biquad_coeffs_shelf(sample_rate, 180.0, float(mod.get("low_db", 0.0)), high=False),
                _biquad_coeffs_peaking(sample_rate, 1200.0, float(mod.get("mid_db", 0.0)), q=1.0),
                _biquad_coeffs_shelf(sample_rate, 5500.0, float(mod.get("high_db", 0.0)), high=True),
            ):
                if c is not None:
                    pending_biquads.append(c)
        elif mtype == "comp":
            _flush_biquads()
            sc_key = str(mod.get("sidechain_channel_key") or "").strip().lower()
            sc_id = str(mod.get("sidechain_node_id") or "").strip()
            sc_buf = sc_map.get(f"key:{sc_key}") if sc_key else None
            if sc_buf is None and sc_id:
                sc_buf = sc_map.get(sc_id)
            raw_mk = mod.get("makeup_db")
            arr = _apply_compressor(
                arr,
                sample_rate,
                threshold_db=float(mod.get("threshold_db", -18.0)),
                ratio=float(mod.get("ratio", 3.0)),
                attack_ms=float(mod.get("attack_ms", 12.0)),
                release_ms=float(mod.get("release_ms", 140.0)),
                makeup_db=float(raw_mk) if raw_mk is not None else None,
                sidechain_audio=sc_buf,
            )
        elif mtype == "drive":
            _flush_biquads()
            arr = _apply_drive(arr, float(mod.get("amount", 0.25)))
        elif mtype == "chorus":
            _flush_biquads()
            arr = _apply_chorus(
                arr,
                sample_rate,
                depth_ms=float(mod.get("depth_ms", 6.0)),
                rate_hz=float(mod.get("rate_hz", 0.8)),
                wet=float(mod.get("wet", 0.3)),
            )
        elif mtype == "delay":
            _flush_biquads()
            arr = _apply_delay(
                arr,
                sample_rate,
                time_ms=float(mod.get("time_ms", 350.0)),
                feedback=float(mod.get("feedback", 0.35)),
                wet=float(mod.get("wet", 0.25)),
            )
        elif mtype == "room":
            _flush_biquads()
            arr = _apply_room(
                arr,
                sample_rate,
                wet=float(mod.get("wet", 0.22)),
                decay_sec=float(mod.get("decay_sec", 1.5)),
            )
        elif mtype == "limiter":
            _flush_biquads()
            arr = _apply_limiter(arr, ceiling_db=float(mod.get("ceiling_db", -1.0)))

    _flush_biquads()
    _flush_wasm()
    return arr.astype(np.float32), added_tail_sec


def evaluate_automation_samples(
    segments: Sequence[tuple[float, float, Sequence[Mapping[str, Any]]]],
    *,
    num_samples: int,
    sample_rate: int,
    bpm: float,
    lead_in_sec: float,
    default_value: float,
    tempo_map: Any | None = None,
) -> np.ndarray:
    """Evaluate ordered `(start_beat, duration_beats, points)` automation curves per sample.

    Later segments override earlier ones (outer-track precedence over nested inner tracks).
    """
    out = np.full(num_samples, float(default_value), dtype=np.float64)
    if not segments or num_samples <= 0:
        return out
    times = np.arange(num_samples, dtype=np.float64) / float(sample_rate) - float(lead_in_sec)
    if tempo_map is not None and not getattr(tempo_map, "is_constant", True):
        beats = np.empty_like(times)
        sr_f = float(sample_rate)
        lead_f = float(lead_in_sec)
        i_zero = max(0, min(num_samples, int(math.ceil(lead_f * sr_f))))
        if i_zero > 0:
            beats[:i_zero] = times[:i_zero] * (float(tempo_map.segments[0].start_bpm) / 60.0)
        for seg in tempo_map.segments:
            i0 = max(i_zero, int(math.ceil((seg.start_sec + lead_f) * sr_f - 1e-9)))
            if math.isfinite(seg.end_sec):
                i1 = min(num_samples, int(math.ceil((seg.end_sec + lead_f) * sr_f - 1e-9)))
            else:
                i1 = num_samples
            if i1 <= i0:
                continue
            dt = times[i0:i1] - seg.start_sec
            span_b = seg.end_beat - seg.start_beat
            if not math.isfinite(span_b) or span_b <= 1e-9 or abs(seg.end_bpm - seg.start_bpm) <= 1e-6:
                beats[i0:i1] = seg.start_beat + dt * (seg.start_bpm / 60.0)
            else:
                slope = (seg.end_bpm - seg.start_bpm) / span_b
                beats[i0:i1] = seg.start_beat + (seg.start_bpm * np.exp(dt * slope / 60.0) - seg.start_bpm) / slope
    else:
        beats = times * (float(bpm) / 60.0)

    parsed_segs: list[tuple[int, float, float, list[tuple[float, float, str]]]] = []
    for idx, (s_beat, d_beat, points) in enumerate(segments):
        if not points or d_beat <= 0:
            continue
        pts = sorted(
            ((float(p["beat"]), float(p["value"]), str(p.get("interp", "linear")).lower()) for p in points),
            key=lambda x: x[0],
        )
        parsed_segs.append((idx, float(s_beat), float(s_beat) + float(d_beat), pts))

    # Pass 1 (BUG-128 + BUG-034): Latch every block's terminal value across subsequent gaps
    # (and past the final block) in ascending `end_beat` order so fade-in -> hold -> fade-out
    # pairs never snap back to `default_value` between blocks!
    for _idx, _sb, end_beat, pts in sorted(parsed_segs, key=lambda item: (item[2], item[0])):
        tail_mask = beats >= end_beat
        if np.any(tail_mask):
            out[tail_mask] = pts[-1][1]

    # Pass 2: Evaluate each block's active `[s_beat, end_beat)` curve in original order
    # so later / outer-track segments preserve exact overlap precedence over nested tracks.
    for _idx, s_beat, end_beat, pts in parsed_segs:
        mask = (beats >= s_beat) & (beats < end_beat)
        if not np.any(mask):
            continue
        rel = beats[mask] - s_beat
        seg_vals = np.full(len(rel), pts[0][1], dtype=np.float64)
        for i in range(len(pts) - 1):
            b0, v0, interp0 = pts[i]
            b1, v1, _ = pts[i + 1]
            sub = (rel >= b0) & (rel <= b1)
            if not np.any(sub):
                continue
            if interp0 == "step" or b1 <= b0 + 1e-9:
                seg_vals[sub] = v0
            else:
                frac = (rel[sub] - b0) / (b1 - b0)
                seg_vals[sub] = v0 + frac * (v1 - v0)
        after = rel > pts[-1][0]
        if np.any(after):
            seg_vals[after] = pts[-1][1]
        out[mask] = seg_vals
    return out


def apply_gain_and_pan(
    audio: np.ndarray,
    gain_db: float | np.ndarray,
    pan: float | np.ndarray,
) -> np.ndarray:
    """Apply scalar or per-sample automated gain (dB) and equal-power stereo panning (`pan` in [-1, 1])."""
    arr = ensure_stereo_f32(audio).astype(np.float64)
    g = np.power(10.0, np.asarray(gain_db, dtype=np.float64) / 20.0)
    p = np.clip(np.asarray(pan, dtype=np.float64), -1.0, 1.0)
    angle = (p + 1.0) * (math.pi / 4.0)
    left_g = g * np.cos(angle) * math.sqrt(2.0)
    right_g = g * np.sin(angle) * math.sqrt(2.0)
    out = np.empty_like(arr)
    out[:, 0] = arr[:, 0] * left_g
    out[:, 1] = arr[:, 1] * right_g
    return out.astype(np.float32)


def _stft_phase_vocoder_warp(
    mono: np.ndarray,
    u_of_t: np.ndarray,
    *,
    n_fft: int = 2048,
    hop: int = 256,
) -> np.ndarray:
    """Time-varying phase vocoder stretching `mono[t]` onto warped axis `u` (`u_of_t[t]`), then resampling at `u_of_t`.

    Because `du/dt = r(t) = 2^(pitch_st(t) / 12)`, stretching by local factor `r(t)` and resampling
    at `u(t)` produces EXACT instantaneous pitch shift `r(t)` while preserving exact time alignment!
    """
    n = len(mono)
    if n < 64:
        return mono.copy()

    # Adaptive FFT window for short notes
    fft_n = n_fft
    while fft_n > n and fft_n > 256:
        fft_n //= 2
    hop_n = max(64, min(hop, fft_n // 4))
    win = np.hanning(fft_n).astype(np.float64)

    # Pad input by half window on both ends so edge frames stay full-energy
    pad = fft_n // 2
    x_pad = np.pad(mono.astype(np.float64), (pad, pad + fft_n), mode="reflect")
    n_in_frames = 1 + (len(x_pad) - fft_n) // hop_n
    if n_in_frames < 2:
        return mono.copy()

    # Analysis STFT
    frames_in = np.lib.stride_tricks.sliding_window_view(x_pad, fft_n)[::hop_n][:n_in_frames]
    stft_in = np.fft.rfft(frames_in * win[None, :], axis=1)  # [F_in, K]
    mag_in = np.abs(stft_in)
    ang_in = np.angle(stft_in)

    n_bins = stft_in.shape[1]
    omega = (2.0 * math.pi * hop_n / float(fft_n)) * np.arange(n_bins, dtype=np.float64)

    # Target warped buffer length in samples
    u_total = float(u_of_t[-1])
    u_len = max(fft_n + hop_n, int(math.ceil(u_total)) + 2 * pad + fft_n)
    n_out_frames = max(2, 1 + (u_len - fft_n) // hop_n)

    # Map each synthesis frame center `u_m` back to exact input time `t_m` via monotonic inverse of `u_of_t`
    t_axis = np.arange(n, dtype=np.float64)
    u_centers = np.arange(n_out_frames, dtype=np.float64) * float(hop_n) - float(pad)
    t_centers = np.interp(u_centers, u_of_t, t_axis)
    in_pos = np.clip((t_centers + float(pad)) / float(hop_n), 0.0, float(n_in_frames - 1) - 1e-6)

    phase_acc = ang_in[0].copy()
    y_warp = np.zeros(u_len, dtype=np.float64)
    win_sq_sum = np.zeros(u_len, dtype=np.float64)
    win_sq = win * win

    for m in range(n_out_frames):
        pos = float(in_pos[m])
        i0 = int(pos)
        i1 = min(n_in_frames - 1, i0 + 1)
        frac = pos - float(i0)
        mag = (1.0 - frac) * mag_in[i0] + frac * mag_in[i1]

        if m == 0:
            phase_acc = ang_in[i0].copy()
        else:
            # True bin frequency from adjacent analysis frames around `i0`
            j1 = min(n_in_frames - 1, i0 + 1)
            dphi = ang_in[j1] - ang_in[i0] - omega
            dphi = dphi - 2.0 * math.pi * np.round(dphi / (2.0 * math.pi))
            true_freq = omega + dphi
            phase_acc += true_freq

        spec = mag * np.exp(1j * phase_acc)
        frame = np.fft.irfft(spec, n=fft_n) * win
        off = m * hop_n
        y_warp[off : off + fft_n] += frame
        win_sq_sum[off : off + fft_n] += win_sq

    y_warp /= np.maximum(win_sq_sum, 1e-8)

    # Resample warped signal at exact `u_of_t + pad` -> exact length `n` and exact instantaneous pitch `r(t)`!
    read_pos = np.clip(u_of_t + float(pad), 0.0, float(len(y_warp) - 1))
    return np.interp(read_pos, np.arange(len(y_warp), dtype=np.float64), y_warp)


def apply_pitch_contour_dsp(
    audio: np.ndarray,
    sample_rate: int,
    semitone_contour: np.ndarray,
) -> np.ndarray:
    """Apply a time-varying pitch contour (in semitones per sample) while preserving exact timing.

    Regions where `|semitone_contour| < 1e-3` are passed through bit-untouched with smooth
    10 ms cosine crossfades at active window boundaries.
    """
    arr = ensure_stereo_f32(audio).astype(np.float64)
    n = len(arr)
    if n == 0 or len(semitone_contour) == 0:
        return arr.astype(np.float32)

    st = np.asarray(semitone_contour, dtype=np.float64)
    if len(st) < n:
        st = np.pad(st, (0, n - len(st)))
    else:
        st = st[:n]

    active = np.abs(st) > 1e-3
    if not np.any(active):
        return arr.astype(np.float32)

    # Merge contiguous active pitch-bend islands (with 25 ms margin so fade boundaries stay clean)
    margin = int(round(0.025 * sample_rate))
    idx_active = np.where(active)[0]
    spans: list[tuple[int, int]] = []
    s_cur = max(0, int(idx_active[0]) - margin)
    e_cur = min(n, int(idx_active[0]) + margin + 1)
    for k in idx_active[1:]:
        ks = max(0, int(k) - margin)
        ke = min(n, int(k) + margin + 1)
        if ks <= e_cur + margin:
            e_cur = max(e_cur, ke)
        else:
            spans.append((s_cur, e_cur))
            s_cur, e_cur = ks, ke
    spans.append((s_cur, e_cur))

    out = arr.copy()
    xfade_max = max(32, int(round(0.010 * sample_rate)))

    for s0, s1 in spans:
        seg_len = s1 - s0
        if seg_len < 64:
            continue
        seg_st = np.clip(st[s0:s1], -12.0, 12.0)
        ratios = np.power(2.0, seg_st / 12.0)
        u_of_t = np.cumsum(ratios) - ratios[0]
        warped = np.empty((seg_len, 2), dtype=np.float64)
        for ch in range(2):
            warped[:, ch] = _stft_phase_vocoder_warp(arr[s0:s1, ch], u_of_t)

        # Smooth edge crossfade with untouched surrounding audio
        xf = min(xfade_max, seg_len // 4)
        blend = np.ones(seg_len, dtype=np.float64)
        if xf > 1:
            ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, xf, dtype=np.float64)))
            if s0 > 0:
                blend[:xf] = ramp
            if s1 < n:
                blend[-xf:] = ramp[::-1]
        out[s0:s1] = arr[s0:s1] * (1.0 - blend[:, None]) + warped * blend[:, None]

    return out.astype(np.float32)


def apply_note_shells_to_audio(
    audio: np.ndarray,
    sample_rate: int,
    notes: Sequence[Any],
    *,
    bpm: float = 120.0,
    apply_tremolo: bool = True,
    apply_gain: bool = False,
) -> np.ndarray:
    """Apply continuous `slide`, `vibrato`, `tremolo`, and optional `volume`/`swell`/`accent` Note Shells (`SPEC-026`)."""
    from core.shells import effective_note_duration, evaluate_note_shells, find_note_shell

    arr = ensure_stereo_f32(audio)
    n = len(arr)
    if n == 0 or not notes:
        return arr

    sec_per_beat = 60.0 / max(1.0, float(bpm))
    pitch_st = np.zeros(n, dtype=np.float64)
    trem_env = np.ones(n, dtype=np.float64)
    has_pitch_mod = False
    has_trem = False

    # Pre-sort note start times so `volume`/`swell` gain tails extend cleanly into decay without overlapping next hit
    parsed_notes: list[tuple[float, float, tuple[dict[str, Any], ...]]] = []
    for nt in notes:
        shells = tuple(getattr(nt, "shells", ()) or (nt.get("shells") if isinstance(nt, Mapping) else ()) or ())
        if isinstance(nt, Mapping):
            s0_sec = float(nt.get("start_sec", float(nt.get("start_beat", 0.0)) * sec_per_beat))
            s1_sec = float(nt.get("end_sec", (float(nt.get("start_beat", 0.0)) + float(nt.get("dur_beats", 1.0))) * sec_per_beat))
        else:
            s0_sec = float(getattr(nt, "start_sec"))
            s1_sec = float(getattr(nt, "end_sec"))
        parsed_notes.append((s0_sec, s1_sec, shells))
    parsed_notes.sort(key=lambda item: item[0])

    for ni, (s0_sec, s1_sec, shells) in enumerate(parsed_notes):
        if not shells:
            continue
        p_shells = [s for s in shells if str(s.get("type", "")).lower() in ("slide", "vibrato", "grace", "fall")]
        t_sh = find_note_shell(shells, "tremolo") if apply_tremolo else None
        g_shells = (
            [s for s in shells if str(s.get("type", "")).lower() in ("volume", "swell", "accent")]
            if apply_gain
            else []
        )
        if not p_shells and t_sh is None and not g_shells:
            continue

        raw_dur = max(0.02, s1_sec - s0_sec)
        eff_dur = effective_note_duration(shells, raw_dur, sec_per_beat=sec_per_beat)
        i0 = max(0, int(round(s0_sec * sample_rate)))
        i1 = min(n, int(round((s0_sec + eff_dur) * sample_rate)))
        if i1 <= i0 + 8:
            continue

        seg_len = i1 - i0
        n_ctrl = max(2, int(math.ceil(eff_dur * 250.0)) + 1)
        t_ctrl = np.linspace(0.0, eff_dur, n_ctrl, dtype=np.float64)
        t_samp = np.linspace(0.0, eff_dur, seg_len, dtype=np.float64)

        if p_shells:
            p_ctrl = np.empty(n_ctrl, dtype=np.float64)
            for ci in range(n_ctrl):
                pst, _am, _bm, _ob = evaluate_note_shells(p_shells, float(t_ctrl[ci]), raw_dur, sec_per_beat=sec_per_beat)
                p_ctrl[ci] = pst
            pitch_st[i0:i1] = np.interp(t_samp, t_ctrl, p_ctrl)
            has_pitch_mod = True

        if t_sh is not None:
            rate_hz = float(t_sh.get("rate_hz", 10.0))
            depth = float(t_sh.get("depth", 0.55))
            lfo = 0.5 * (1.0 + np.cos(2.0 * math.pi * rate_hz * t_samp))
            trem_env[i0:i1] *= (1.0 - depth) + depth * lfo
            has_trem = True

        if g_shells:
            # Extend gain window gently across release decay up to next note onset (click-free 5 ms ramp!)
            next_s0 = next((ns0 for ns0, _ns1, _nsh in parsed_notes[ni + 1 :] if ns0 > s0_sec + 0.015), s0_sec + eff_dur + 0.18)
            g_end_sec = min(s0_sec + eff_dur + 0.18, max(s0_sec + eff_dur, next_s0 - 0.004))
            gi1 = min(n, int(round(g_end_sec * sample_rate)))
            g_len = max(1, gi1 - i0)
            g_ctrl = np.empty(n_ctrl, dtype=np.float64)
            for ci in range(n_ctrl):
                _pst, am, _bm, _ob = evaluate_note_shells(g_shells, float(t_ctrl[ci]), raw_dur, sec_per_beat=sec_per_beat)
                g_ctrl[ci] = max(0.05, min(3.0, float(am)))
            g_win = np.interp(np.linspace(0.0, eff_dur, g_len, dtype=np.float64), t_ctrl, g_ctrl)
            ramp_n = min(g_len // 3, max(1, int(round(0.005 * sample_rate))))
            if ramp_n > 1:
                w_in = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, ramp_n, dtype=np.float64)))
                g_win[:ramp_n] = 1.0 + (g_win[:ramp_n] - 1.0) * w_in
                w_out = 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, ramp_n, dtype=np.float64)))
                g_win[-ramp_n:] = 1.0 + (g_win[-ramp_n:] - 1.0) * w_out
            trem_env[i0:gi1] *= g_win
            has_trem = True

    out = arr
    if has_pitch_mod:
        out = apply_pitch_contour_dsp(out, sample_rate, pitch_st)
    if has_trem:
        scaled = out.astype(np.float64) * trem_env[:, None]
        pk = float(np.max(np.abs(scaled))) if len(scaled) else 0.0
        if pk > 0.98:
            scaled *= 0.98 / pk
        out = scaled.astype(np.float32)
    return out


def extract_trimmed_faded_clip_segment(
    audio: np.ndarray,
    sample_rate: int,
    *,
    trim_start_sec: float = 0.0,
    trim_end_sec: float | None = None,
    fade_in_sec: float | None = None,
    fade_out_sec: float | None = None,
    gain_db: float = 0.0,
    clip_tail_sec: float = 0.0,
) -> tuple[np.ndarray, float, float]:
    """Single-source-of-truth non-destructive clip trim, gain & half-cosine fade DSP (`SPEC-066`, Trap `T03`).

    Shared identically across live Track playback (`ui/gesso/audio.py`) and offline bounce
    (`engine/runner_mix.py::_sum_clip_events` & `render_track`). Returns `(stereo_f32, fade_in_s, fade_out_s)`.
    """
    arr = ensure_stereo_f32(audio)
    n_tot = int(arr.shape[0])
    sr = max(8000, int(sample_rate))
    ts = max(0.0, float(trim_start_sec or 0.0))
    trim_start = max(0, min(n_tot, int(round(ts * sr))))
    trim_end = (
        max(trim_start, min(n_tot, int(round(float(trim_end_sec) * sr))))
        if trim_end_sec is not None
        else n_tot
    )
    if trim_end <= trim_start:
        return np.zeros((0, 2), dtype=np.float32), 0.0, 0.0

    seg = arr[trim_start:trim_end].astype(np.float64, copy=True)
    gdb = float(gain_db or 0.0)
    if abs(gdb) > 1e-6:
        seg *= 10.0 ** (gdb / 20.0)

    if fade_in_sec is not None:
        fi_s = max(0.0, float(fade_in_sec))
    else:
        fi_s = 0.010

    if fade_out_sec is not None:
        fo_s = max(0.0, float(fade_out_sec))
    elif float(clip_tail_sec) > 0.05 and trim_end_sec is None:
        fo_s = min(0.25, float(clip_tail_sec) * 0.45)
    elif trim_end_sec is not None:
        fo_s = 0.020
    else:
        fo_s = 0.015

    n_seg = int(seg.shape[0])
    fi_n = int(round(fi_s * sr))
    fo_n = int(round(fo_s * sr))
    if fi_n + fo_n > n_seg and (fi_n + fo_n) > 0:
        scale = float(n_seg) / float(fi_n + fo_n)
        fi_n = int(fi_n * scale)
        fo_n = int(fo_n * scale)
    if fi_n > 1:
        t_in = np.linspace(0.0, np.pi, fi_n, dtype=np.float64)
        seg[:fi_n] *= (0.5 * (1.0 - np.cos(t_in)))[:, None]
    if fo_n > 1:
        t_out = np.linspace(0.0, np.pi, fo_n, dtype=np.float64)
        seg[-fo_n:] *= (0.5 * (1.0 + np.cos(t_out)))[:, None]
    return np.ascontiguousarray(seg, dtype=np.float32), fi_s, fo_s


def resolve_send_auto_segments(
    auto_by_target: Mapping[tuple[str, str], list[dict[str, Any]]] | None,
    channel_key: str,
    send_id: str,
    target_channel_key: str = "",
) -> list[dict[str, Any]]:
    """Resolve Track automation segments targeting a channel Send (`send.<send_id>` or alias `send.<target_key>`, `SPEC-089`)."""
    if not auto_by_target:
        return []
    ck = str(channel_key or "").strip().lower()
    sid = str(send_id or "").strip().lower()
    if sid:
        segs = auto_by_target.get((ck, f"send.{sid}"))
        if segs:
            return list(segs)
    tck = str(target_channel_key or "").strip().lower()
    if tck:
        segs_t = auto_by_target.get((ck, f"send.{tck}"))
        if segs_t:
            return list(segs_t)
    return []


def send_auto_cache_sig(segs: Sequence[tuple[float, float, Sequence[Mapping[str, Any]]]] | None) -> tuple[Any, ...]:
    """Compact hashable signature for `(start_beat, duration_beats, points)` automation tuples (`SPEC-089`)."""
    if not segs:
        return ()
    return tuple(
        (
            round(float(sb), 4),
            round(float(dur), 4),
            tuple((round(float(pt.get("beat", 0.0)), 4), round(float(pt.get("value", 0.0)), 4), str(pt.get("interp", "linear"))) for pt in (pts or ())),
        )
        for sb, dur, pts in segs
    )


def render_send_feed(
    src_buf: np.ndarray,
    *,
    base_level: float,
    send_segs: Sequence[Mapping[str, Any]] | None = None,
    sample_rate: int = 48000,
    bpm: float = 120.0,
    lead_in_sec: float = 0.0,
    tempo_map: Any | None = None,
    apply_post_fader: bool = False,
    base_gain_db: float = 0.0,
    base_pan: float = 0.0,
    gain_segs: Sequence[Mapping[str, Any]] | None = None,
    pan_segs: Sequence[Mapping[str, Any]] | None = None,
) -> np.ndarray | None:
    """Render a stereo send feed buffer with sample-exact send, gain, and pan automation (`SPEC-089` / `WRK-097`).

    Shared identically across offline bounce (`engine/runner_mix.py`) and live Track playback (`ui/gesso/audio.py`).
    Clamps evaluated send levels strictly to `[0.0, 1.5]` (zero negative phase inversion) and returns `None` when silent.
    """
    lvl_base = max(0.0, min(1.5, float(base_level)))
    has_send = bool(send_segs)
    if not has_send and lvl_base <= 1e-4:
        return None
    buf = ensure_stereo_f32(src_buf)
    n = int(buf.shape[0])
    if n <= 0:
        return None
    if apply_post_fader:
        g_param: float | np.ndarray = (
            evaluate_automation_samples(gain_segs, num_samples=n, sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead_in_sec, default_value=base_gain_db, tempo_map=tempo_map)
            if gain_segs
            else float(base_gain_db)
        )
        p_param: float | np.ndarray = (
            evaluate_automation_samples(pan_segs, num_samples=n, sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead_in_sec, default_value=base_pan, tempo_map=tempo_map)
            if pan_segs
            else float(base_pan)
        )
        buf = apply_gain_and_pan(buf, g_param, p_param)
    if has_send:
        lvl_vec = evaluate_automation_samples(
            send_segs,
            num_samples=n,
            sample_rate=sample_rate,
            bpm=bpm,
            lead_in_sec=lead_in_sec,
            default_value=lvl_base,
            tempo_map=tempo_map,
        )
        np.clip(lvl_vec, 0.0, 1.5, out=lvl_vec)
        if float(np.max(lvl_vec)) <= 1e-4:
            return None
        return (buf.astype(np.float64) * lvl_vec[:, None]).astype(np.float32)
    return (buf.astype(np.float64) * lvl_base).astype(np.float32)
