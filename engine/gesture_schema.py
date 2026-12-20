"""Universal 6-channel 100 Hz Continuous Performance Control Schema (`super-studio-gesture/v1`).

Synth-agnostic format for neural expressive performance gestures (`specs/012-neural-gesture-controller.md`):
- Channels at uniform 100 Hz (`10 ms` frame hop):
    0: `pitch_dev_cents`  (cents, [-200, +200]) — vibrato, portamento, scoops, blues bends
    1: `amplitude`        (norm,  [0, 1])       — bow/breath pressure envelope & phrase swells
    2: `brightness`       (norm,  [0, 1])       — spectral centroid / filter cutoff openness
    3: `noisiness`        (norm,  [0, 1])       — aperiodicity / breath / bow-rosin scratch
    4: `onset_impulse`    (norm,  [0, 1])       — articulation & attack transient energy
    5: `voicing`          (prob,  [0, 1])       — continuous sounding gate / breath pauses

Pure Python + NumPy (no torch dependency), usable both inside offline unit tests,
Modal feature extraction, local inference, and external synth/DAW adapters.
"""
from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import numpy as np

GESTURE_FORMAT_VERSION = "super-studio-gesture/v1"
GESTURE_RATE_HZ = 100.0
GESTURE_HOP_SEC = 1.0 / GESTURE_RATE_HZ
GESTURE_N_CHANNELS = 6
GESTURE_SCORE_DIM = 12
PITCH_DEV_MAX_CENTS = 200.0

GESTURE_CHANNELS: tuple[dict[str, Any], ...] = (
    {"name": "pitch_dev_cents", "unit": "cents", "range": [-PITCH_DEV_MAX_CENTS, PITCH_DEV_MAX_CENTS]},
    {"name": "amplitude", "unit": "norm", "range": [0.0, 1.0]},
    {"name": "brightness", "unit": "norm", "range": [0.0, 1.0]},
    {"name": "noisiness", "unit": "norm", "range": [0.0, 1.0]},
    {"name": "onset_impulse", "unit": "norm", "range": [0.0, 1.0]},
    {"name": "voicing", "unit": "prob", "range": [0.0, 1.0]},
)
GESTURE_CHANNEL_NAMES: tuple[str, ...] = tuple(c["name"] for c in GESTURE_CHANNELS)

GESTURE_STYLES: tuple[str, ...] = (
    "vocal",
    "bowed_strings",
    "woodwind",
    "brass",
    "plucked_guitar",
    "keyboard_synth",
)
GESTURE_STYLE_TO_ID: dict[str, int] = {name: i for i, name in enumerate(GESTURE_STYLES)}
GESTURE_ID_TO_STYLE: dict[int, str] = {i: name for i, name in enumerate(GESTURE_STYLES)}

# URMP instrument code -> gesture style
URMP_CODE_TO_STYLE: dict[str, str] = {
    "vn": "bowed_strings",
    "va": "bowed_strings",
    "vc": "bowed_strings",
    "db": "bowed_strings",
    "fl": "woodwind",
    "ob": "woodwind",
    "cl": "woodwind",
    "bn": "woodwind",
    "sax": "woodwind",
    "tpt": "brass",
    "hn": "brass",
    "tbn": "brass",
    "tba": "brass",
}


def resolve_gesture_style(style: str) -> tuple[int, str]:
    key = str(style or "").strip().lower()
    if key in GESTURE_STYLE_TO_ID:
        return GESTURE_STYLE_TO_ID[key], key
    raise ValueError(
        f"Unknown gesture style {style!r}. Valid styles: {', '.join(GESTURE_STYLES)}"
    )


def midi_to_hz(midi: np.ndarray | float) -> np.ndarray | float:
    return 440.0 * (2.0 ** ((np.asarray(midi, dtype=np.float64) - 69.0) / 12.0))


def hz_to_midi(hz: np.ndarray) -> np.ndarray:
    safe = np.maximum(np.asarray(hz, dtype=np.float64), 1e-3)
    return 69.0 + 12.0 * np.log2(safe / 440.0)


@dataclass(frozen=True)
class ScoreNote:
    start_sec: float
    end_sec: float
    pitch: int
    velocity: float = 0.8

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_sec": round(float(self.start_sec), 4),
            "end_sec": round(float(self.end_sec), 4),
            "pitch": int(self.pitch),
            "velocity": round(float(self.velocity), 4),
        }


def normalize_score_notes(
    notes: Sequence[ScoreNote | dict[str, Any]],
    *,
    bpm: float = 120.0,
) -> list[ScoreNote]:
    """Accept either seconds (`start_sec`/`end_sec`) or beats (`start_beat`/`dur_beats`)."""
    sec_per_beat = 60.0 / max(1e-3, float(bpm))
    out: list[ScoreNote] = []
    for n in notes:
        if isinstance(n, ScoreNote):
            s0, s1, p, v = n.start_sec, n.end_sec, n.pitch, n.velocity
        else:
            if "start_sec" in n and "end_sec" in n:
                s0 = float(n["start_sec"])
                s1 = float(n["end_sec"])
            elif "start_beat" in n and "dur_beats" in n:
                s0 = float(n["start_beat"]) * sec_per_beat
                s1 = (float(n["start_beat"]) + float(n["dur_beats"])) * sec_per_beat
            else:
                raise ValueError(f"Note missing timing fields: {n!r}")
            p = int(round(float(n["pitch"])))
            raw_v = float(n.get("velocity", 0.8))
            v = raw_v / 127.0 if raw_v > 1.0 else raw_v
        if s1 <= s0 + 1e-4:
            continue
        out.append(ScoreNote(max(0.0, s0), max(0.0, s1), max(12, min(120, p)), max(0.05, min(1.0, v))))
    out.sort(key=lambda x: (x.start_sec, x.pitch))
    return out


@dataclass(frozen=True)
class RasterizedScore:
    """100 Hz monophonic score conditioning (`[T, 12]`) + continuous `nominal_midi[T]`."""
    score_cond: np.ndarray     # float32 [T, 12]
    nominal_midi: np.ndarray   # float32 [T] (continuous held pitch; 69.0 if empty)
    active_mask: np.ndarray    # float32 [T] (0 or 1)
    rate_hz: float = GESTURE_RATE_HZ
    duration_sec: float = 0.0


def rasterize_score_100hz(
    notes: Sequence[ScoreNote | dict[str, Any]],
    duration_sec: float,
    *,
    bpm: float = 120.0,
    rate_hz: float = GESTURE_RATE_HZ,
) -> RasterizedScore:
    """Convert score notes into `[T, 12]` 100 Hz score conditioning features.

    When notes overlap slightly (legato MIDI), the later-onset note takes melodic priority
    from its onset onward so the control trajectory stays strictly single-voice continuous.
    """
    dur = max(0.05, float(duration_sec))
    T = max(1, int(round(dur * rate_hz)))
    t_grid = (np.arange(T, dtype=np.float64) + 0.5) / float(rate_hz)

    norm_notes = normalize_score_notes(notes, bpm=bpm)
    cond = np.zeros((T, GESTURE_SCORE_DIM), dtype=np.float32)
    active = np.zeros(T, dtype=np.float32)
    nom_midi = np.full(T, 69.0, dtype=np.float32)

    # Channel 11: global phrase arc position [0, 1]
    cond[:, 11] = np.clip(t_grid / max(dur, 0.1), 0.0, 1.0).astype(np.float32)

    if not norm_notes:
        return RasterizedScore(cond, nom_midi, active, rate_hz=rate_hz, duration_sec=dur)

    # Resolve overlaps cleanly into a monophonic top-line timeline
    mono: list[ScoreNote] = []
    for nt in norm_notes:
        if mono and nt.start_sec < mono[-1].end_sec:
            prev = mono[-1]
            if abs(nt.start_sec - prev.start_sec) < 0.015:
                # Simultaneous chord -> keep highest melody pitch
                if nt.pitch >= prev.pitch:
                    mono[-1] = nt
                continue
            # Truncate previous note at new onset
            mono[-1] = ScoreNote(prev.start_sec, max(prev.start_sec + 0.01, nt.start_sec), prev.pitch, prev.velocity)
        mono.append(nt)

    # Pre-fill continuous nominal_midi: before first note hold first pitch; in gaps hold nearest/previous
    first_pitch = float(mono[0].pitch)
    nom_midi[:] = first_pitch
    last_pitch = first_pitch

    for idx, nt in enumerate(mono):
        prev_nt = mono[idx - 1] if idx > 0 else None
        next_nt = mono[idx + 1] if idx + 1 < len(mono) else None

        prev_int = float(np.clip((nt.pitch - prev_nt.pitch) / 12.0, -2.0, 2.0)) if prev_nt else 0.0
        next_int = float(np.clip((next_nt.pitch - nt.pitch) / 12.0, -2.0, 2.0)) if next_nt else 0.0
        prev_gap = float(np.clip(max(0.0, nt.start_sec - prev_nt.end_sec), 0.0, 2.0) / 2.0) if prev_nt else 1.0
        next_gap = float(np.clip(max(0.0, next_nt.start_sec - nt.end_sec), 0.0, 2.0) / 2.0) if next_nt else 1.0

        # Hold last pitch through the rest gap preceding this note
        if prev_nt is not None:
            gap_mask = (t_grid >= prev_nt.end_sec) & (t_grid < nt.start_sec)
            if np.any(gap_mask):
                # Hold previous pitch for first half of rest, anticipate next pitch in second half
                mid_t = 0.5 * (prev_nt.end_sec + nt.start_sec)
                nom_midi[gap_mask & (t_grid <= mid_t)] = float(prev_nt.pitch)
                nom_midi[gap_mask & (t_grid > mid_t)] = float(nt.pitch)

        mask = (t_grid >= nt.start_sec) & (t_grid < nt.end_sec)
        if not np.any(mask):
            # Ensure ultra-short note gets at least 1 frame
            k = int(np.clip(round(nt.start_sec * rate_hz), 0, T - 1))
            mask = np.zeros(T, dtype=bool)
            mask[k] = True

        nt_dur = max(0.01, nt.end_sec - nt.start_sec)
        t_local = np.clip(t_grid[mask] - nt.start_sec, 0.0, nt_dur)
        rel_pos = t_local / nt_dur
        dt_onset = t_local
        dt_offset = np.maximum(0.0, nt_dur - t_local)

        active[mask] = 1.0
        nom_midi[mask] = float(nt.pitch)
        last_pitch = float(nt.pitch)

        cond[mask, 0] = 1.0
        cond[mask, 1] = float((nt.pitch - 60.0) / 24.0)
        cond[mask, 2] = float(nt.velocity)
        cond[mask, 3] = rel_pos.astype(np.float32)
        cond[mask, 4] = float(min(3.0, math.log1p(nt_dur)))
        cond[mask, 5] = np.exp(-dt_onset / 0.15).astype(np.float32)
        cond[mask, 6] = np.exp(-dt_offset / 0.15).astype(np.float32)
        cond[mask, 7] = prev_int
        cond[mask, 8] = next_int
        cond[mask, 9] = prev_gap
        cond[mask, 10] = next_gap

    # Fill trailing rest with last note's pitch so midi_norm & f0_hz stay continuous
    tail_mask = t_grid >= mono[-1].end_sec
    if np.any(tail_mask):
        nom_midi[tail_mask] = last_pitch
    # Copy continuous midi_norm into inactive frames as well
    inactive = active < 0.5
    if np.any(inactive):
        cond[inactive, 1] = ((nom_midi[inactive] - 60.0) / 24.0).astype(np.float32)

    return RasterizedScore(cond, nom_midi, active, rate_hz=rate_hz, duration_sec=dur)


def encode_gesture_targets(curves: np.ndarray) -> np.ndarray:
    """Map physical 6-ch curves `[T, 6]` into centered model space (`~[-1, 1]` / `[-2, 2]`)."""
    arr = np.asarray(curves, dtype=np.float32)
    out = np.empty_like(arr, dtype=np.float32)
    out[..., 0] = np.clip(arr[..., 0], -PITCH_DEV_MAX_CENTS, PITCH_DEV_MAX_CENTS) / 100.0
    out[..., 1:] = np.clip(arr[..., 1:], 0.0, 1.0) * 2.0 - 1.0
    return out


def decode_gesture_targets(model_out: np.ndarray) -> np.ndarray:
    """Map model output `[T, 6]` back to physical units (`pitch_dev_cents` + 5 channels in `[0, 1]`)."""
    arr = np.asarray(model_out, dtype=np.float32)
    out = np.empty_like(arr, dtype=np.float32)
    out[..., 0] = np.clip(arr[..., 0] * 100.0, -PITCH_DEV_MAX_CENTS, PITCH_DEV_MAX_CENTS)
    out[..., 1:] = np.clip((arr[..., 1:] + 1.0) * 0.5, 0.0, 1.0)
    return out


def _resample_1d(arr: np.ndarray, target_len: int) -> np.ndarray:
    if len(arr) == target_len:
        return arr.astype(np.float32, copy=False)
    if len(arr) == 0:
        return np.zeros(target_len, dtype=np.float32)
    x_old = np.linspace(0.0, 1.0, len(arr), dtype=np.float64)
    x_new = np.linspace(0.0, 1.0, target_len, dtype=np.float64)
    return np.interp(x_new, x_old, arr.astype(np.float64)).astype(np.float32)


def _moving_avg(x: np.ndarray, win: int) -> np.ndarray:
    if win <= 1 or len(x) < win:
        return x.astype(np.float32, copy=False)
    k = np.ones(win, dtype=np.float64) / float(win)
    return np.convolve(x.astype(np.float64), k, mode="same").astype(np.float32)


def extract_physical_gestures(
    audio_mono: np.ndarray,
    sample_rate: int,
    nominal_midi: np.ndarray,
    active_mask: np.ndarray,
    *,
    f0_hz: np.ndarray | None = None,
    periodicity: np.ndarray | None = None,
    rate_hz: float = GESTURE_RATE_HZ,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Extract ground-truth 6-channel 100 Hz performance curves from real audio + F0 + score.

    Returns:
        curves: `float32 [T, 6]` in physical units (`pitch_dev_cents, amplitude, brightness,
                noisiness, onset_impulse, voicing`).
        pitch_valid_mask: `float32 [T]` (`1.0` where F0 is confidently tracked within +/-200c
                          of an active note — used to mask pitch velocity loss cleanly).
        intensity: scalar phrase dynamic intensity in `[0, 1]`.
    """
    wav = np.asarray(audio_mono, dtype=np.float32)
    if wav.ndim == 2:
        wav = wav.mean(axis=1)
    T = len(nominal_midi)
    sr = int(sample_rate)
    hop = max(1, int(round(sr / float(rate_hz))))
    win = max(512, min(2048, int(2 ** round(math.log2(sr * 0.046)))))  # ~46ms window (~2048 @ 44.1k)
    hann = np.hanning(win).astype(np.float32)
    freqs = np.fft.rfftfreq(win, d=1.0 / sr).astype(np.float64)

    # Pad audio centered on each 100 Hz frame and run a single vectorized batched rFFT (~15x faster than Python loop!)
    pad = win // 2
    padded = np.pad(wav, (pad, pad + win), mode="constant")
    starts = np.round((np.arange(T, dtype=np.float64) + 0.5) * sr / float(rate_hz)).astype(np.int64)
    idx_mat = starts[:, None] + np.arange(win, dtype=np.int64)[None, :]
    frames = padded[idx_mat] * hann[None, :]  # [T, win]

    rms = np.sqrt(np.mean(frames * frames, axis=-1) + 1e-12).astype(np.float32)

    mag = np.abs(np.fft.rfft(frames, axis=-1)).astype(np.float64) + 1e-8  # [T, F]
    pwr = mag * mag

    f_lo_mask = freqs >= 60.0
    f_hi_mask = (freqs >= 2500.0) & (freqs <= min(10000.0, sr * 0.45))

    p_lo = pwr[:, f_lo_mask]
    p_sum = np.sum(p_lo, axis=-1) + 1e-12
    centroid_hz = (np.sum(p_lo * freqs[f_lo_mask][None, :], axis=-1) / p_sum).astype(np.float32)

    # Spectral flatness (geometric / arithmetic mean) -> aperiodicity / breath / noise
    m_sub = mag[:, f_lo_mask]
    geo = np.exp(np.mean(np.log(m_sub), axis=-1))
    arith = np.mean(m_sub, axis=-1) + 1e-12
    flatness = np.clip(geo / arith, 0.0, 1.0).astype(np.float32)
    hf_ratio = np.clip(np.sum(pwr[:, f_hi_mask], axis=-1) / p_sum, 0.0, 1.0).astype(np.float32)

    # Positive log-spectral flux for onset/re-articulation impulse
    log_mag = np.log1p(mag * 10.0)
    flux = np.zeros(T, dtype=np.float32)
    if T > 1:
        flux[1:] = np.mean(np.maximum(0.0, log_mag[1:] - log_mag[:-1]), axis=-1).astype(np.float32)

    # 1. Amplitude: perceptual sqrt-compressed RMS normalized by phrase 98th percentile
    rms_smooth = _moving_avg(rms, 3)
    ref_rms = max(1e-4, float(np.percentile(rms_smooth, 98)))
    amp = np.clip(rms_smooth / ref_rms, 0.0, 1.0)
    # Gate ultra-quiet noise floor (< -38 dB below phrase peak)
    amp = np.where(amp < 0.015, 0.0, amp)
    amp = np.power(amp, 0.65).astype(np.float32)  # perceptual loudness curve

    # 2. Voicing: smooth gate from RMS + optional periodicity
    voiced_energy = np.clip((rms_smooth / max(1e-4, ref_rms * 0.08)) - 0.15, 0.0, 1.0)
    if f0_hz is not None:
        f0_arr = _resample_1d(np.asarray(f0_hz, dtype=np.float32), T)
    else:
        # Lightweight autocorrelation fallback when no external FCPE F0 is provided (e.g. unit tests)
        f0_arr = _estimate_f0_autocorr(wav, sr, T, rate_hz=rate_hz)

    if periodicity is not None:
        per_arr = np.clip(_resample_1d(np.asarray(periodicity, dtype=np.float32), T), 0.0, 1.0)
        voicing = np.clip(voiced_energy * np.clip(per_arr * 1.4, 0.0, 1.0), 0.0, 1.0)
    else:
        per_arr = np.clip(1.0 - flatness * 1.5, 0.0, 1.0)
        voicing = np.clip(voiced_energy * (f0_arr > 30.0).astype(np.float32), 0.0, 1.0)
    voicing = _moving_avg(voicing, 3)

    # 3. Pitch deviation in cents relative to nominal score MIDI
    nom_hz = np.asarray(midi_to_hz(nominal_midi), dtype=np.float64)
    raw_cents = np.where(f0_arr > 30.0, 1200.0 * np.log2(np.maximum(f0_arr, 1.0) / np.maximum(nom_hz, 1.0)), 0.0)
    # Remove global half-octave/octave tracking glitches outside +/-220 cents from loss mask
    pitch_valid = (
        (active_mask > 0.5)
        & (voicing > 0.25)
        & (f0_arr > 30.0)
        & (np.abs(raw_cents) <= 220.0)
    ).astype(np.float32)
    pitch_dev = np.where(pitch_valid > 0.5, np.clip(raw_cents, -PITCH_DEV_MAX_CENTS, PITCH_DEV_MAX_CENTS), 0.0).astype(np.float32)

    # 4. Brightness: log-ratio of spectral centroid relative to F0 (harmonic richness independent of pitch!)
    # Pure sine -> centroid/f0 = 1.0 (log2=0) -> brightness ~0.0; rich saw/horn -> centroid/f0 = 6..12 (log2=2.6..3.6) -> ~0.8-1.0
    ref_f0 = np.where(f0_arr > 40.0, f0_arr, nom_hz)
    ratio = np.maximum(1.0, centroid_hz / np.maximum(ref_f0, 40.0))
    bright = np.clip(np.log2(ratio) / 3.5, 0.0, 1.0) * np.clip(amp * 2.5, 0.0, 1.0)
    bright = _moving_avg(bright, 3)

    # 5. Noisiness: blend of spectral flatness & high-freq aperiodicity
    if periodicity is not None:
        aper = np.clip(1.0 - per_arr, 0.0, 1.0)
        noisy = np.clip(0.55 * aper + 0.45 * np.clip(flatness * 1.8, 0.0, 1.0), 0.0, 1.0)
    else:
        noisy = np.clip(0.75 * np.clip(flatness * 2.0, 0.0, 1.0) + 0.25 * hf_ratio, 0.0, 1.0)
    noisy = (noisy * np.clip(amp * 3.0, 0.0, 1.0)).astype(np.float32)
    noisy = _moving_avg(noisy, 3)

    # 6. Onset impulse: normalized positive spectral flux weighted by energy rise
    flux_p98 = max(1e-4, float(np.percentile(flux, 98)))
    onset = np.clip(flux / (flux_p98 * 1.15), 0.0, 1.0).astype(np.float32)
    # Suppress tiny background ripples in silence
    onset = np.where(amp < 0.04, 0.0, onset).astype(np.float32)

    curves = np.stack([pitch_dev, amp, bright, noisy, onset, voicing], axis=-1).astype(np.float32)
    # Phrase macro dynamic intensity in [0, 1]
    active_amps = amp[active_mask > 0.5]
    intensity = float(np.clip(np.mean(active_amps) if len(active_amps) > 0 else 0.5, 0.0, 1.0))
    return curves, pitch_valid, intensity


def _estimate_f0_autocorr(wav: np.ndarray, sr: int, T: int, *, rate_hz: float = GESTURE_RATE_HZ) -> np.ndarray:
    """Pure-NumPy YIN/autocorrelation F0 estimator (offline fallback when torchfcpe is absent)."""
    win = max(512, int(round(sr * 0.04)))
    pad = win // 2
    padded = np.pad(wav.astype(np.float64), (pad, pad + win), mode="constant")
    min_lag = max(2, int(sr / 1400.0))
    max_lag = min(win // 2 - 1, int(sr / 55.0))
    f0 = np.zeros(T, dtype=np.float32)
    for t in range(T):
        c = int(round((t + 0.5) * sr / float(rate_hz)))
        seg = padded[c : c + win]
        seg = seg - np.mean(seg)
        energy = float(np.dot(seg, seg))
        if energy < 1e-7:
            continue
        ac = np.correlate(seg, seg, mode="full")[win - 1 :]
        ac = ac / (ac[0] + 1e-12)
        sub = ac[min_lag:max_lag]
        if len(sub) == 0:
            continue
        k = int(np.argmax(sub))
        if sub[k] > 0.45:
            lag = float(min_lag + k)
            # Parabolic interpolation around peak
            if 0 < k < len(sub) - 1:
                y0, y1, y2 = sub[k - 1], sub[k], sub[k + 1]
                denom = (y0 - 2.0 * y1 + y2)
                if abs(denom) > 1e-9:
                    lag += 0.5 * (y0 - y2) / denom
            f0[t] = float(sr / max(1.0, lag))
    return f0


@dataclass(frozen=True)
class GestureStream:
    """Universal 100 Hz continuous expressive performance stream (`super-studio-gesture/v1`)."""
    curves: np.ndarray         # float32 [T, 6]
    nominal_midi: np.ndarray   # float32 [T]
    notes: tuple[ScoreNote, ...]
    style: str
    bpm: float = 120.0
    rate_hz: float = GESTURE_RATE_HZ
    seed: int = 42
    intensity: float = 0.65
    expression_strength: float = 1.0
    source_model: str = "gesture_controller_v1"

    @property
    def num_frames(self) -> int:
        return int(self.curves.shape[0])

    @property
    def duration_sec(self) -> float:
        return float(self.num_frames) / float(self.rate_hz)

    @property
    def pitch_dev_cents(self) -> np.ndarray:
        return self.curves[:, 0]

    @property
    def amplitude(self) -> np.ndarray:
        return self.curves[:, 1]

    @property
    def brightness(self) -> np.ndarray:
        return self.curves[:, 2]

    @property
    def noisiness(self) -> np.ndarray:
        return self.curves[:, 3]

    @property
    def onset_impulse(self) -> np.ndarray:
        return self.curves[:, 4]

    @property
    def voicing(self) -> np.ndarray:
        return self.curves[:, 5]

    @property
    def f0_hz(self) -> np.ndarray:
        """Continuous expressive F0 in Hz (never drops to 0 Hz so oscillators stay phase-clean)."""
        midi_eff = self.nominal_midi.astype(np.float64) + self.pitch_dev_cents.astype(np.float64) / 100.0
        return np.asarray(midi_to_hz(midi_eff), dtype=np.float32)

    def to_dict(self, *, decimals: int = 4) -> dict[str, Any]:
        r = lambda a: [round(float(v), decimals) for v in a]
        return {
            "format": GESTURE_FORMAT_VERSION,
            "rate_hz": float(self.rate_hz),
            "num_frames": self.num_frames,
            "duration_sec": round(self.duration_sec, 4),
            "bpm": float(self.bpm),
            "style": self.style,
            "seed": int(self.seed),
            "intensity": round(float(self.intensity), 4),
            "expression_strength": round(float(self.expression_strength), 4),
            "source_model": self.source_model,
            "channels": list(GESTURE_CHANNELS),
            "derived": {
                "nominal_midi": r(self.nominal_midi),
                "f0_hz": r(self.f0_hz),
            },
            "frames": {
                name: r(self.curves[:, idx])
                for idx, name in enumerate(GESTURE_CHANNEL_NAMES)
            },
            "notes": [n.to_dict() for n in self.notes],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GestureStream:
        if data.get("format") != GESTURE_FORMAT_VERSION:
            raise ValueError(f"Unsupported gesture format: {data.get('format')!r}")
        frames = data["frames"]
        cols = [np.asarray(frames[name], dtype=np.float32) for name in GESTURE_CHANNEL_NAMES]
        curves = np.stack(cols, axis=-1).astype(np.float32)
        nom = np.asarray(data["derived"]["nominal_midi"], dtype=np.float32)
        notes = tuple(
            ScoreNote(float(n["start_sec"]), float(n["end_sec"]), int(n["pitch"]), float(n.get("velocity", 0.8)))
            for n in data.get("notes", [])
        )
        return cls(
            curves=curves,
            nominal_midi=nom,
            notes=notes,
            style=str(data.get("style", "bowed_strings")),
            bpm=float(data.get("bpm", 120.0)),
            rate_hz=float(data.get("rate_hz", GESTURE_RATE_HZ)),
            seed=int(data.get("seed", 42)),
            intensity=float(data.get("intensity", 0.65)),
            expression_strength=float(data.get("expression_strength", 1.0)),
            source_model=str(data.get("source_model", "gesture_controller_v1")),
        )

    def save_json(self, path: Path | str, *, decimals: int = 4) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(decimals=decimals), indent=2), encoding="utf-8")
        return p

    @classmethod
    def load_json(cls, path: Path | str) -> GestureStream:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def save_csv(self, path: Path | str) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        f0 = self.f0_hz
        with p.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["t_sec", "nominal_midi", "f0_hz", *GESTURE_CHANNEL_NAMES])
            for k in range(self.num_frames):
                t = k / float(self.rate_hz)
                row = [f"{t:.4f}", f"{float(self.nominal_midi[k]):.3f}", f"{float(f0[k]):.4f}"]
                row.extend(f"{float(self.curves[k, c]):.5f}" for c in range(GESTURE_N_CHANNELS))
                w.writerow(row)
        return p

    def save_npz(self, path: Path | str) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            str(p),
            curves=self.curves.astype(np.float32),
            nominal_midi=self.nominal_midi.astype(np.float32),
            f0_hz=self.f0_hz.astype(np.float32),
            rate_hz=np.array([self.rate_hz], dtype=np.float32),
            style=np.array([self.style]),
            seed=np.array([self.seed], dtype=np.int32),
        )
        return p

    def save_cv_wav(self, path: Path | str, *, sample_rate: int | None = None) -> Path:
        """Export 6-channel IEEE FLOAT DC-coupled CV WAV (`pitch_dev_cents/200` in [-1,1], others in [0,1])."""
        import soundfile as sf

        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        cv = self.curves.copy().astype(np.float32)
        cv[:, 0] = np.clip(cv[:, 0] / PITCH_DEV_MAX_CENTS, -1.0, 1.0)
        out_sr = int(round(self.rate_hz)) if sample_rate is None else int(sample_rate)
        if out_sr != int(round(self.rate_hz)):
            n_out = max(1, int(round(self.duration_sec * out_sr)))
            x_old = np.linspace(0.0, 1.0, len(cv), dtype=np.float64)
            x_new = np.linspace(0.0, 1.0, n_out, dtype=np.float64)
            up = np.empty((n_out, GESTURE_N_CHANNELS), dtype=np.float32)
            for c in range(GESTURE_N_CHANNELS):
                up[:, c] = np.interp(x_new, x_old, cv[:, c]).astype(np.float32)
            cv = up
        sf.write(str(p), cv, out_sr, subtype="FLOAT")
        return p

    def to_gestate_envelopes(
        self,
        *,
        prefix: str = "g",
        tol_hz: float = 0.8,
        tol_norm: float = 0.015,
    ) -> str:
        """Render a thin Gestate `List Envelope` module (`[Step t0 v0, Ramp t1 v1, ...]`)
        using Douglas-Peucker curve simplification so `.ges` instruments can read
        `f0_hz`, `amplitude`, `brightness`, `noisiness`, `onset_impulse`, and `voicing`
        directly via `on <name> elapsed`."""
        t = np.arange(self.num_frames, dtype=np.float64) / float(self.rate_hz)

        def fmt_env(name: str, vals: np.ndarray, tol: float, dec: int = 3) -> str:
            pts = simplify_curve_dp(t, vals.astype(np.float64), tol=tol)
            items = [f"Step {pts[0][0]:.3f} {pts[0][1]:.{dec}f}"]
            for ti, vi in pts[1:]:
                items.append(f"Ramp {ti:.3f} {vi:.{dec}f}")
            body = "\n    , ".join(items)
            return f"{name} : List Envelope\n{name} =\n    [ {body}\n    ]"

        blocks = [
            f"# Generated by Super Studio Neural Gesture Controller ({GESTURE_FORMAT_VERSION})",
            f"# style={self.style} bpm={self.bpm} duration={self.duration_sec:.2f}s seed={self.seed} intensity={self.intensity:.2f}",
            fmt_env(f"{prefix}Hz", self.f0_hz, tol=tol_hz, dec=2),
            fmt_env(f"{prefix}Amp", self.amplitude, tol=tol_norm, dec=4),
            fmt_env(f"{prefix}Bright", self.brightness, tol=tol_norm, dec=4),
            fmt_env(f"{prefix}Noise", self.noisiness, tol=tol_norm, dec=4),
            fmt_env(f"{prefix}Onset", self.onset_impulse, tol=tol_norm, dec=4),
            fmt_env(f"{prefix}Voicing", self.voicing, tol=tol_norm, dec=4),
        ]
        return "\n\n".join(blocks) + "\n"

    def save_gestate_envelopes(self, path: Path | str, **kwargs: Any) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.to_gestate_envelopes(**kwargs), encoding="utf-8")
        return p


def simplify_curve_dp(
    t: np.ndarray,
    y: np.ndarray,
    *,
    tol: float = 0.015,
    max_points: int = 400,
) -> list[tuple[float, float]]:
    """Iterative Ramer-Douglas-Peucker simplification preserving vertical value fidelity `<= tol`."""
    n = len(t)
    if n == 0:
        return [(0.0, 0.0)]
    if n <= 2:
        return [(float(t[i]), float(y[i])) for i in range(n)]

    keep = np.zeros(n, dtype=bool)
    keep[0] = True
    keep[-1] = True
    stack: list[tuple[int, int]] = [(0, n - 1)]

    while stack:
        i0, i1 = stack.pop()
        if i1 <= i0 + 1:
            continue
        t0, t1 = t[i0], t[i1]
        y0, y1 = y[i0], y[i1]
        dt = max(1e-9, t1 - t0)
        frac = (t[i0 + 1 : i1] - t0) / dt
        y_lin = y0 + frac * (y1 - y0)
        errs = np.abs(y[i0 + 1 : i1] - y_lin)
        rel_idx = int(np.argmax(errs))
        if float(errs[rel_idx]) > tol:
            split = i0 + 1 + rel_idx
            keep[split] = True
            stack.append((i0, split))
            stack.append((split, i1))

    idxs = np.flatnonzero(keep)
    if len(idxs) > max_points:
        sel = np.linspace(0, len(idxs) - 1, max_points).round().astype(int)
        idxs = idxs[sel]
    return [(float(t[i]), float(y[i])) for i in idxs]
