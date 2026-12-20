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

import math
from typing import Any, Mapping, Sequence

import numpy as np

from .audio_io import ensure_stereo_f32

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


def _apply_biquad(audio: np.ndarray, b0: float, b1: float, b2: float, a1: float, a2: float) -> np.ndarray:
    """Fast vectorized-per-channel biquad filter using scipy if present, else pure-NumPy fallback."""
    try:
        from scipy.signal import lfilter  # type: ignore

        return lfilter([b0, b1, b2], [1.0, a1, a2], audio, axis=0)
    except Exception:
        out = np.empty_like(audio, dtype=np.float64)
        for ch in range(audio.shape[1]):
            x = audio[:, ch]
            y = np.empty_like(x, dtype=np.float64)
            z1 = 0.0
            z2 = 0.0
            for i in range(len(x)):
                xi = float(x[i])
                yi = b0 * xi + z1
                z1 = b1 * xi - a1 * yi + z2
                z2 = b2 * xi - a2 * yi
                y[i] = yi
            out[:, ch] = y
        return out


def _biquad_highpass(audio: np.ndarray, sr: int, freq_hz: float, q: float = 0.7071) -> np.ndarray:
    fc = max(10.0, min(0.45 * sr, float(freq_hz)))
    w0 = 2.0 * math.pi * fc / sr
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * q)
    a0 = 1.0 + alpha
    b0 = ((1.0 + cos_w0) / 2.0) / a0
    b1 = (-(1.0 + cos_w0)) / a0
    b2 = ((1.0 + cos_w0) / 2.0) / a0
    a1 = (-2.0 * cos_w0) / a0
    a2 = (1.0 - alpha) / a0
    return _apply_biquad(audio, b0, b1, b2, a1, a2)


def _biquad_shelf(audio: np.ndarray, sr: int, freq_hz: float, gain_db: float, *, high: bool) -> np.ndarray:
    if abs(gain_db) < 1e-3:
        return audio
    A = 10.0 ** (float(gain_db) / 40.0)
    fc = max(20.0, min(0.45 * sr, float(freq_hz)))
    w0 = 2.0 * math.pi * fc / sr
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / 2.0 * math.sqrt(2.0)
    two_sqrt_a_alpha = 2.0 * math.sqrt(A) * alpha
    if not high:
        a0 = (A + 1.0) + (A - 1.0) * cos_w0 + two_sqrt_a_alpha
        b0 = A * ((A + 1.0) - (A - 1.0) * cos_w0 + two_sqrt_a_alpha) / a0
        b1 = 2.0 * A * ((A - 1.0) - (A + 1.0) * cos_w0) / a0
        b2 = A * ((A + 1.0) - (A - 1.0) * cos_w0 - two_sqrt_a_alpha) / a0
        a1 = -2.0 * ((A - 1.0) + (A + 1.0) * cos_w0) / a0
        a2 = ((A + 1.0) + (A - 1.0) * cos_w0 - two_sqrt_a_alpha) / a0
    else:
        a0 = (A + 1.0) - (A - 1.0) * cos_w0 + two_sqrt_a_alpha
        b0 = A * ((A + 1.0) + (A - 1.0) * cos_w0 + two_sqrt_a_alpha) / a0
        b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cos_w0) / a0
        b2 = A * ((A + 1.0) + (A - 1.0) * cos_w0 - two_sqrt_a_alpha) / a0
        a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cos_w0) / a0
        a2 = ((A + 1.0) - (A - 1.0) * cos_w0 - two_sqrt_a_alpha) / a0
    return _apply_biquad(audio, b0, b1, b2, a1, a2)


def _biquad_peaking(audio: np.ndarray, sr: int, freq_hz: float, gain_db: float, q: float = 1.0) -> np.ndarray:
    if abs(gain_db) < 1e-3:
        return audio
    A = 10.0 ** (float(gain_db) / 40.0)
    w0 = 2.0 * math.pi * max(20.0, min(0.45 * sr, float(freq_hz))) / sr
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * q)
    a0 = 1.0 + alpha / A
    b0 = (1.0 + alpha * A) / a0
    b1 = (-2.0 * cos_w0) / a0
    b2 = (1.0 - alpha * A) / a0
    a1 = (-2.0 * cos_w0) / a0
    a2 = (1.0 - alpha / A) / a0
    return _apply_biquad(audio, b0, b1, b2, a1, a2)


def _apply_compressor(
    audio: np.ndarray,
    sr: int,
    threshold_db: float,
    ratio: float,
    attack_ms: float,
    release_ms: float,
    *,
    sidechain_audio: np.ndarray | None = None,
) -> np.ndarray:
    ratio = max(1.0, float(ratio))
    if ratio <= 1.01:
        return audio
    # Block-level smooth envelope (1 ms hops) for speed and zero zipper noise.
    # When `sidechain_audio` is provided, compute gain reduction from the sidechain detector!
    hop = max(1, int(round(0.001 * sr)))
    n = len(audio)
    if sidechain_audio is not None and len(sidechain_audio) > 0:
        sc = ensure_stereo_f32(sidechain_audio).astype(np.float64)
        if len(sc) < n:
            sc = np.pad(sc, ((0, n - len(sc)), (0, 0)))
        else:
            sc = sc[:n]
        detector = np.max(np.abs(sc), axis=1)
    else:
        detector = np.max(np.abs(audio), axis=1)
    n_blocks = max(1, (n + hop - 1) // hop)
    padded = np.pad(detector, (0, n_blocks * hop - n))
    block_peak = padded.reshape(n_blocks, hop).max(axis=1)

    atk_coeff = math.exp(-1.0 / max(0.5, float(attack_ms)))
    rel_coeff = math.exp(-1.0 / max(1.0, float(release_ms)))
    env = np.empty(n_blocks, dtype=np.float64)
    cur = 0.0
    for i in range(n_blocks):
        v = float(block_peak[i])
        cur = atk_coeff * cur + (1.0 - atk_coeff) * v if v > cur else rel_coeff * cur + (1.0 - rel_coeff) * v
        env[i] = cur

    env_db = 20.0 * np.log10(np.maximum(env, 1e-7))
    over = np.maximum(0.0, env_db - float(threshold_db))
    gr_db = over * (1.0 - 1.0 / ratio)
    gain_blocks = 10.0 ** (-gr_db / 20.0)
    gain_samples = np.repeat(gain_blocks, hop)[:n]
    return audio * gain_samples[:, None]


def _apply_drive(audio: np.ndarray, amount: float) -> np.ndarray:
    amt = max(0.0, min(1.0, float(amount)))
    if amt <= 1e-4:
        return audio
    pre = 1.0 + amt * 5.0
    return np.tanh(audio * pre) / math.tanh(pre)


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


def _apply_room(audio: np.ndarray, sr: int, wet: float = 0.22, decay_sec: float = 1.5) -> np.ndarray:
    wet = max(0.0, min(1.0, float(wet)))
    if wet <= 1e-4:
        return audio
    decay = max(0.2, min(6.0, float(decay_sec)))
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

    # Fast FFT convolution per stereo channel
    n = len(audio)
    fft_n = 1 << (n + ir_len - 1).bit_length()
    wet_sig = np.empty((n, 2), dtype=np.float64)
    for ch in range(2):
        conv = np.fft.irfft(np.fft.rfft(audio[:, ch], n=fft_n) * np.fft.rfft(ir[:, ch], n=fft_n), n=fft_n)
        wet_sig[:, ch] = conv[:n]
    dry_gain = 0.0 if wet >= 0.99 else (1.0 - wet * 0.35)
    return audio * dry_gain + wet_sig * wet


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
    return round(extra, 4)


def process_fx_chain(
    audio: np.ndarray,
    sample_rate: int,
    modules: Sequence[Mapping[str, Any]],
    *,
    extend_tail: bool = True,
    sidechain_buffers: Mapping[str, np.ndarray] | None = None,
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
    for mod in modules:
        if not mod.get("enabled", True):
            continue
        mtype = str(mod.get("type", "")).lower()
        if mtype == "hpf":
            arr = _biquad_highpass(arr, sample_rate, float(mod.get("freq_hz", 80.0)))
        elif mtype == "eq3":
            arr = _biquad_shelf(arr, sample_rate, 180.0, float(mod.get("low_db", 0.0)), high=False)
            arr = _biquad_peaking(arr, sample_rate, 1200.0, float(mod.get("mid_db", 0.0)), q=1.0)
            arr = _biquad_shelf(arr, sample_rate, 5500.0, float(mod.get("high_db", 0.0)), high=True)
        elif mtype == "comp":
            sc_id = str(mod.get("sidechain_node_id") or "")
            sc_buf = sc_map.get(sc_id) if sc_id else None
            arr = _apply_compressor(
                arr,
                sample_rate,
                threshold_db=float(mod.get("threshold_db", -18.0)),
                ratio=float(mod.get("ratio", 3.0)),
                attack_ms=float(mod.get("attack_ms", 12.0)),
                release_ms=float(mod.get("release_ms", 140.0)),
                sidechain_audio=sc_buf,
            )
        elif mtype == "drive":
            arr = _apply_drive(arr, float(mod.get("amount", 0.25)))
        elif mtype == "chorus":
            arr = _apply_chorus(
                arr,
                sample_rate,
                depth_ms=float(mod.get("depth_ms", 6.0)),
                rate_hz=float(mod.get("rate_hz", 0.8)),
                wet=float(mod.get("wet", 0.3)),
            )
        elif mtype == "delay":
            arr = _apply_delay(
                arr,
                sample_rate,
                time_ms=float(mod.get("time_ms", 350.0)),
                feedback=float(mod.get("feedback", 0.35)),
                wet=float(mod.get("wet", 0.25)),
            )
        elif mtype == "room":
            arr = _apply_room(
                arr,
                sample_rate,
                wet=float(mod.get("wet", 0.22)),
                decay_sec=float(mod.get("decay_sec", 1.5)),
            )
        elif mtype == "limiter":
            arr = _apply_limiter(arr, ceiling_db=float(mod.get("ceiling_db", -1.0)))

    return arr.astype(np.float32), added_tail_sec


def evaluate_automation_samples(
    segments: Sequence[tuple[float, float, Sequence[Mapping[str, Any]]]],
    *,
    num_samples: int,
    sample_rate: int,
    bpm: float,
    lead_in_sec: float,
    default_value: float,
) -> np.ndarray:
    """Evaluate ordered `(start_beat, duration_beats, points)` automation curves per sample.

    Later segments override earlier ones (outer-track precedence over nested inner tracks).
    """
    out = np.full(num_samples, float(default_value), dtype=np.float64)
    if not segments or num_samples <= 0:
        return out
    beats_per_sec = float(bpm) / 60.0
    beats = (np.arange(num_samples, dtype=np.float64) / float(sample_rate) - float(lead_in_sec)) * beats_per_sec

    for s_beat, d_beat, points in segments:
        if not points or d_beat <= 0:
            continue
        mask = (beats >= s_beat) & (beats < s_beat + d_beat)
        if not np.any(mask):
            continue
        rel = beats[mask] - s_beat
        pts = sorted(
            ((float(p["beat"]), float(p["value"]), str(p.get("interp", "linear")).lower()) for p in points),
            key=lambda x: x[0],
        )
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
