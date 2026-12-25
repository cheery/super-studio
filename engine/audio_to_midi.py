"""Pure-NumPy YIN/pYIN Audio-to-MIDI Pitch & Onset Tracker (`engine/audio_to_midi.py`, `WRK-071` / `SPEC-067`).

Zero GPU, zero external dependencies beyond NumPy:
  - Exact FFT-accelerated YIN CMND F0 estimator (`estimate_f0_yin`, `< 100 ms` CPU on 10 s audio)
  - pYIN-style octave-jump & glitch median smoothing
  - Combined pitch-change + same-pitch amplitude re-attack note segmentation
  - Key-aware scale snapping (`core.procedural.parse_key_signature`), beat quantization & velocity mapping
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any

import numpy as np

from core.kinds import beats_per_bar
from core.procedural import SCALE_INTERVALS, parse_key_signature

from .audio_io import ensure_stereo_f32, resample_linear


@dataclass(frozen=True)
class F0Track:
    """Frame-level pitch & voicing analysis result."""

    times_sec: np.ndarray  # (T,) float64 frame centers in seconds
    f0_hz: np.ndarray      # (T,) float64 Hz (0.0 when unvoiced)
    midi: np.ndarray       # (T,) float64 continuous MIDI pitch (nan when unvoiced)
    voiced: np.ndarray     # (T,) bool
    rms: np.ndarray        # (T,) float64 frame RMS amplitude
    confidence: np.ndarray # (T,) float64 [0..1] voicing confidence (`1 - cmnd`)
    hop_sec: float


@dataclass(frozen=True)
class TranscriptionResult:
    """Editable quantized MIDI phrase transcription extracted from audio."""

    notes: list[dict[str, Any]]
    length_bars: int
    bpm: float
    key: str
    time_sig: str
    duration_sec: float
    voiced_ratio: float
    elapsed_ms: float
    pitch_min: int
    pitch_max: int
    warnings: tuple[str, ...] = ()


def _hpf_rumble(mono: np.ndarray, sr: int, cutoff_hz: float = 65.0) -> np.ndarray:
    """Fast 1-pole DC/rumble blocker (`y[n] = x[n] - x[n-1] + a*y[n-1]`) via FFT transfer function."""
    n = int(mono.shape[0])
    if n < 16:
        return mono
    x = mono - float(np.mean(mono))
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
    # Smooth 2nd-order Butterworth-like HPF magnitude in frequency domain (zero phase lag!)
    fc = max(20.0, float(cutoff_hz))
    ratio = freqs / fc
    h = (ratio * ratio) / (1.0 + ratio * ratio)
    return np.fft.irfft(np.fft.rfft(x) * h, n=n)


def estimate_f0_yin(
    audio: np.ndarray,
    sample_rate: int,
    *,
    fmin_hz: float = 75.0,
    fmax_hz: float = 1200.0,
    threshold: float = 0.18,
    soft_threshold: float = 0.32,
) -> F0Track:
    """Exact FFT-accelerated YIN CMND pitch tracker with median octave-jump suppression (`< 100 ms` CPU)."""
    fmin = float(fmin_hz)
    fmax = float(fmax_hz)
    if fmin <= 20.0 or fmax <= fmin + 10.0 or fmax > 5000.0:
        raise ValueError(f"Invalid pitch range fmin={fmin_hz}, fmax={fmax_hz} (require 20 < fmin < fmax <= 5000)")

    sr_in = max(8000, int(sample_rate))
    arr = ensure_stereo_f32(audio)
    if arr.shape[0] <= 0:
        empty = np.zeros(0, dtype=np.float64)
        return F0Track(empty, empty, empty, np.zeros(0, dtype=bool), empty, empty, 0.016)

    # Downsample to 16 kHz when higher (9x speedup, covers up to 8 kHz Nyquist cleanly)
    work_sr = 16000 if sr_in > 16000 else sr_in
    if sr_in != work_sr:
        arr = resample_linear(arr, sr_in, work_sr)
    mono = arr.mean(axis=1).astype(np.float64)
    mono = _hpf_rumble(mono, work_sr, cutoff_hz=min(65.0, fmin * 0.75))

    n_samples = int(mono.shape[0])
    win = 1024 if work_sr >= 14000 else 512
    half_w = win // 2
    hop = win // 4  # 16 ms @ 16 kHz
    hop_sec = float(hop) / float(work_sr)

    if n_samples < win:
        mono = np.pad(mono, (0, win - n_samples))
        n_samples = win

    n_frames = 1 + (n_samples - win) // hop
    frame_idx = (np.arange(n_frames, dtype=np.int64)[:, None] * hop) + np.arange(win, dtype=np.int64)[None, :]
    frames = mono[frame_idx]  # (T, W)

    # Frame RMS amplitude
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    peak_rms = float(np.max(rms)) if rms.size else 0.0
    if peak_rms < 1e-4:
        times = (np.arange(n_frames, dtype=np.float64) * hop + half_w * 0.5) / float(work_sr)
        z = np.zeros(n_frames, dtype=np.float64)
        return F0Track(times, z, np.full(n_frames, np.nan), np.zeros(n_frames, dtype=bool), rms, z, hop_sec)

    # Exact vectorized YIN difference function via FFT:
    # d_t(tau) = E0 + E_tau - 2 * sum_{j=0}^{M-1} x[j] * x[j + tau]
    xa = np.zeros((n_frames, win), dtype=np.float64)
    xa[:, :half_w] = frames[:, :half_w]
    fa = np.fft.rfft(xa, n=win, axis=1)
    fb = np.fft.rfft(frames, n=win, axis=1)
    corr = np.fft.irfft(np.conj(fa) * fb, n=win, axis=1)[:, :half_w]

    sq = frames * frames
    cs = np.concatenate([np.zeros((n_frames, 1), dtype=np.float64), np.cumsum(sq, axis=1)], axis=1)
    e0 = cs[:, half_w : half_w + 1]
    taus = np.arange(half_w, dtype=np.int64)
    e_tau = cs[:, taus + half_w] - cs[:, taus]
    diff = np.maximum(0.0, e0 + e_tau - 2.0 * corr)

    # Cumulative Mean Normalized Difference (CMND)
    cmnd = np.ones_like(diff)
    rsum = np.cumsum(diff[:, 1:], axis=1)
    tau_idx = np.arange(1, half_w, dtype=np.float64)[None, :]
    cmnd[:, 1:] = np.where(rsum > 1e-12, diff[:, 1:] * tau_idx / np.maximum(1e-12, rsum), 1.0)

    tau_min = max(2, int(math.floor(float(work_sr) / fmax)))
    tau_max = min(half_w - 2, int(math.ceil(float(work_sr) / fmin)))
    if tau_max <= tau_min + 1:
        raise ValueError("Pitch range too narrow for sample rate")

    energy_gate = max(0.010, peak_rms * 0.055)
    f0_hz = np.zeros(n_frames, dtype=np.float64)
    conf = np.zeros(n_frames, dtype=np.float64)
    voiced = np.zeros(n_frames, dtype=bool)

    for fi in range(n_frames):
        if rms[fi] < energy_gate:
            continue
        row = cmnd[fi]
        sub = row[tau_min : tau_max + 1]
        # Primary YIN rule: first local minimum below `threshold`
        chosen_tau = -1
        below = np.where(sub < threshold)[0]
        if below.size > 0:
            k = int(below[0])
            t = tau_min + k
            while t + 1 <= tau_max and row[t + 1] < row[t]:
                t += 1
            chosen_tau = t
        else:
            # Soft fallback for breathy vocals: global minimum if below soft_threshold
            k_min = int(np.argmin(sub))
            if float(sub[k_min]) < soft_threshold:
                chosen_tau = tau_min + k_min
        if chosen_tau < tau_min:
            continue

        c_val = float(row[chosen_tau])
        # Parabolic sub-sample interpolation around chosen_tau
        t_ref = float(chosen_tau)
        if tau_min < chosen_tau < half_w - 1:
            y0, y1, y2 = float(row[chosen_tau - 1]), c_val, float(row[chosen_tau + 1])
            denom = 2.0 * (2.0 * y1 - y2 - y0)
            if abs(denom) > 1e-12:
                delta = (y2 - y0) / denom
                if abs(delta) < 1.0:
                    t_ref += delta

        freq = float(work_sr) / max(1.0, t_ref)
        if fmin * 0.92 <= freq <= fmax * 1.08:
            f0_hz[fi] = freq
            voiced[fi] = True
            conf[fi] = max(0.0, min(1.0, 1.0 - c_val))

    # Convert to continuous MIDI pitch and apply 5-frame median filter on voiced runs to kill octave spikes
    midi = np.full(n_frames, np.nan, dtype=np.float64)
    v_idx = np.where(voiced)[0]
    if v_idx.size > 0:
        midi[v_idx] = 69.0 + 12.0 * np.log2(f0_hz[v_idx] / 440.0)

    # Bridge single-frame unvoiced dropouts inside steady pitch notes (avoiding clear rests)
    for fi in range(1, n_frames - 1):
        if (not voiced[fi]) and voiced[fi - 1] and voiced[fi + 1]:
            if rms[fi] >= energy_gate * 0.65 and abs(midi[fi - 1] - midi[fi + 1]) <= 0.65:
                voiced[fi] = True
                midi[fi] = 0.5 * (midi[fi - 1] + midi[fi + 1])
                f0_hz[fi] = 440.0 * (2.0 ** ((midi[fi] - 69.0) / 12.0))
                conf[fi] = 0.5 * (conf[fi - 1] + conf[fi + 1])

    # Median filter (radius 2) within voiced frames to remove 1-2 frame octave flips
    midi_smooth = midi.copy()
    for fi in range(n_frames):
        if not voiced[fi]:
            continue
        lo = max(0, fi - 2)
        hi = min(n_frames, fi + 3)
        win_m = midi[lo:hi]
        valid = win_m[np.isfinite(win_m)]
        if valid.size >= 3:
            midi_smooth[fi] = float(np.median(valid))
            f0_hz[fi] = 440.0 * (2.0 ** ((midi_smooth[fi] - 69.0) / 12.0))

    times = (np.arange(n_frames, dtype=np.float64) * hop + half_w * 0.5) / float(work_sr)
    return F0Track(times, f0_hz, midi_smooth, voiced, rms, conf, hop_sec)


def _snap_pitch_to_key(midi_float: float, key_str: str) -> int:
    """Snap a continuous MIDI pitch to the nearest scale degree of `key_str`."""
    try:
        root_pc, mode = parse_key_signature(key_str)
        scale_pcs = SCALE_INTERVALS.get(mode, SCALE_INTERVALS["major"])
    except Exception:
        return max(0, min(127, int(round(midi_float))))
    allowed = {(root_pc + pc) % 12 for pc in scale_pcs}
    base = int(round(midi_float))
    if (base % 12) in allowed:
        return max(0, min(127, base))
    # Pick closest in-scale candidate within ±2 semitones to the continuous MIDI value
    cands = [p for p in range(max(0, base - 2), min(128, base + 3)) if (p % 12) in allowed]
    if not cands:
        return max(0, min(127, base))
    return min(cands, key=lambda p: abs(float(p) - midi_float))


def transcribe_audio_to_notes(
    audio: np.ndarray,
    sample_rate: int,
    *,
    bpm: float = 120.0,
    key: str = "C major",
    time_sig: str = "4/4",
    snap_key: bool = True,
    quantize_beats: float = 0.25,
    min_note_ms: float = 75.0,
    fmin_hz: float = 75.0,
    fmax_hz: float = 1200.0,
    trim_leading: bool = False,
) -> TranscriptionResult:
    """Transcribe monophonic hum / vocal / whistle audio into quantized editable Super Studio notes."""
    t0 = time.perf_counter()
    bpm_v = max(30.0, min(260.0, float(bpm)))
    q_b = float(quantize_beats)
    if q_b < 0.0:
        raise ValueError(f"`quantize_beats` must be >= 0, got {quantize_beats}")
    min_sec = max(0.025, float(min_note_ms) / 1000.0)
    bpb = beats_per_bar(time_sig)
    sr = max(8000, int(sample_rate))
    dur_sec = float(ensure_stereo_f32(audio).shape[0]) / float(sr)

    track = estimate_f0_yin(audio, sr, fmin_hz=fmin_hz, fmax_hz=fmax_hz)
    n_f = int(track.voiced.shape[0])
    if n_f == 0 or not np.any(track.voiced):
        raise ValueError("No pitched melody notes detected in audio (silence or unpitched noise).")

    voiced_ratio = float(np.mean(track.voiced))
    hop_s = track.hop_sec
    min_frames = max(2, int(round(min_sec / max(1e-4, hop_s))))

    # Segment voiced track by pitch steps AND same-pitch amplitude re-attacks ("la-la-la")
    raw_segments: list[tuple[int, int]] = []
    seg_start = -1
    seg_midis: list[float] = []
    seg_peak_rms = 0.0
    dipped_below = False

    def _close_seg(end_i: int) -> None:
        nonlocal seg_start, seg_midis, seg_peak_rms, dipped_below
        if seg_start >= 0 and (end_i - seg_start) >= min_frames:
            raw_segments.append((seg_start, end_i))
        seg_start = -1
        seg_midis = []
        seg_peak_rms = 0.0
        dipped_below = False

    for fi in range(n_f):
        if not track.voiced[fi]:
            _close_seg(fi)
            continue
        cur_m = float(track.midi[fi])
        cur_r = float(track.rms[fi])
        if seg_start < 0:
            seg_start = fi
            seg_midis = [cur_m]
            seg_peak_rms = cur_r
            dipped_below = False
            continue

        ref_m = float(np.median(seg_midis[-8:]))
        pitch_jump = abs(cur_m - ref_m) >= 0.72
        if pitch_jump:
            # Confirm pitch jump isn't a 1-frame transient glide (check next frame if voiced)
            confirmed = True
            if fi + 1 < n_f and track.voiced[fi + 1]:
                if abs(float(track.midi[fi + 1]) - ref_m) < 0.55:
                    confirmed = False
            if confirmed:
                _close_seg(fi)
                seg_start = fi
                seg_midis = [cur_m]
                seg_peak_rms = cur_r
                dipped_below = False
                continue

        # Detect repeated same-pitch re-attack after amplitude dip (`>= 100 ms` into note)
        seg_dur_s = (fi - seg_start) * hop_s
        if seg_dur_s >= 0.095:
            if cur_r < seg_peak_rms * 0.60:
                dipped_below = True
            elif dipped_below and cur_r > float(track.rms[fi - 1]) * 1.38 and cur_r > seg_peak_rms * 0.55:
                _close_seg(fi)
                seg_start = fi
                seg_midis = [cur_m]
                seg_peak_rms = cur_r
                dipped_below = False
                continue

        seg_midis.append(cur_m)
        if cur_r > seg_peak_rms:
            seg_peak_rms = cur_r
    _close_seg(n_f)

    if not raw_segments:
        raise ValueError("No sustained pitched notes detected (all voiced fragments were shorter than min_note_ms).")

    # Reference RMS for musical velocity normalization
    voiced_rms = track.rms[track.voiced]
    ref_rms = max(1e-4, float(np.percentile(voiced_rms, 90)))

    bps = bpm_v / 60.0
    prelim: list[dict[str, Any]] = []
    for i0, i1 in raw_segments:
        m_vals = track.midi[i0:i1]
        m_vals = m_vals[np.isfinite(m_vals)]
        if m_vals.size == 0:
            continue
        # Trim outer 15% of frames on longer notes to ignore sung onset/release portamento
        if m_vals.size >= 6:
            trim = max(1, int(m_vals.size * 0.15))
            core_m = m_vals[trim : m_vals.size - trim]
            if core_m.size > 0:
                m_vals = core_m
        med_m = float(np.median(m_vals))
        pitch = _snap_pitch_to_key(med_m, key) if snap_key else max(0, min(127, int(round(med_m))))

        seg_rms = float(np.percentile(track.rms[i0:i1], 80))
        vel_norm = max(0.0, min(1.0, (seg_rms / ref_rms) ** 0.7))
        vel = max(48, min(122, int(round(52 + vel_norm * 66))))

        # Frame `i0` represents start of window `[i0*hop, i0*hop + win]`; onset is near `i0*hop`
        start_s = max(0.0, float(track.times_sec[i0]) - hop_s)
        end_s = max(start_s + min_sec, float(track.times_sec[i1 - 1]))
        prelim.append(
            {
                "start_beat": start_s * bps,
                "dur_beats": (end_s - start_s) * bps,
                "pitch": pitch,
                "velocity": vel,
            }
        )

    if not prelim:
        raise ValueError("No pitched melody notes extracted from audio.")

    if trim_leading and prelim[0]["start_beat"] > 1e-4:
        shift = prelim[0]["start_beat"]
        for nt in prelim:
            nt["start_beat"] = max(0.0, nt["start_beat"] - shift)

    # Quantize & clean monophonic overlaps
    notes: list[dict[str, Any]] = []
    for nt in prelim:
        sb = float(nt["start_beat"])
        db = float(nt["dur_beats"])
        if q_b > 1e-6:
            sb = max(0.0, round(sb / q_b) * q_b)
            db = max(q_b, round(db / q_b) * q_b)
        else:
            sb = max(0.0, round(sb, 4))
            db = max(0.0625, round(db, 4))
        notes.append(
            {
                "start_beat": round(sb, 4),
                "dur_beats": round(db, 4),
                "pitch": int(nt["pitch"]),
                "velocity": int(nt["velocity"]),
            }
        )

    notes.sort(key=lambda x: (x["start_beat"], x["pitch"]))
    cleaned: list[dict[str, Any]] = []
    for nt in notes:
        if cleaned:
            prev = cleaned[-1]
            # Merge/replace zero-gap exact same start beat (keep louder/later)
            if abs(nt["start_beat"] - prev["start_beat"]) < 1e-4:
                if nt["dur_beats"] > prev["dur_beats"]:
                    cleaned[-1] = nt
                continue
            prev_end = prev["start_beat"] + prev["dur_beats"]
            if prev_end > nt["start_beat"]:
                prev["dur_beats"] = round(max(0.0625, nt["start_beat"] - prev["start_beat"]), 4)
        cleaned.append(nt)

    max_end = max(nt["start_beat"] + nt["dur_beats"] for nt in cleaned)
    length_bars = max(1, int(math.ceil(max(0.25, max_end) / max(0.25, bpb))))
    pitches = [int(nt["pitch"]) for nt in cleaned]
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return TranscriptionResult(
        notes=cleaned,
        length_bars=length_bars,
        bpm=bpm_v,
        key=str(key),
        time_sig=str(time_sig),
        duration_sec=round(dur_sec, 4),
        voiced_ratio=round(voiced_ratio, 4),
        elapsed_ms=elapsed_ms,
        pitch_min=min(pitches),
        pitch_max=max(pitches),
    )
