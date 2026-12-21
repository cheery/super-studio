"""Parametric Voice Sample Synthesizer & Timbre Designer (`engine/voice_designer.py`).

Pure-NumPy (zero `torch` / `scipy`) vocal-tract synthesizer and spectral sculptor
for inventing brand-new, non-existing zero-shot SVS 2.0 singers (`WRK-024` / `SPEC-021`).

Three synthesis modes (all returning deterministic 48 kHz dry audio peak-normalized to 0.89):
  - `synth`:  From-scratch band-limited glottal source + 5-formant Finnish vowel-sweep
              resonator (`a -> e -> i -> o -> u -> ä -> ö -> a`), sculpted by all timbre params.
  - `sculpt`: Independent cepstral formant-warping, pitch-bias shifting, breathiness, grit,
              brightness, nasality, and chest warmth applied to any existing reference clip.
  - `morph`:  Log-spectral vocal-tract envelope morphing between two reference clips
              (`source_a` <-> `source_b`) followed by the full parametric sculpting chain.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .audio_io import ensure_stereo_f32, read_audio_file, resample_linear

VOICE_DESIGNER_MODES = ("synth", "sculpt", "morph")
DEFAULT_DESIGNER_SR = 48000
TARGET_PEAK = 0.89

# Finnish sung vowel formant table: (F1, F2, F3, F4, F5) in Hz, (B1..B5) bandwidths in Hz
_VOWEL_FORMANTS: list[tuple[str, tuple[float, ...], tuple[float, ...]]] = [
    ("a", (730.0, 1180.0, 2550.0, 3450.0, 4450.0), (85.0, 110.0, 160.0, 220.0, 280.0)),
    ("e", (460.0, 2050.0, 2700.0, 3550.0, 4550.0), (70.0, 120.0, 170.0, 220.0, 280.0)),
    ("i", (300.0, 2320.0, 3050.0, 3700.0, 4650.0), (65.0, 125.0, 180.0, 230.0, 290.0)),
    ("o", (450.0, 820.0, 2450.0, 3350.0, 4350.0), (75.0, 100.0, 160.0, 220.0, 280.0)),
    ("u", (320.0, 680.0, 2380.0, 3300.0, 4300.0), (70.0, 95.0, 160.0, 220.0, 280.0)),
    ("ä", (660.0, 1720.0, 2550.0, 3500.0, 4500.0), (80.0, 120.0, 165.0, 220.0, 280.0)),
    ("ö", (440.0, 1580.0, 2350.0, 3350.0, 4350.0), (75.0, 115.0, 165.0, 220.0, 280.0)),
    ("a", (710.0, 1160.0, 2520.0, 3420.0, 4420.0), (85.0, 110.0, 160.0, 220.0, 280.0)),
]

# Built-in musical voice character presets
VOICE_DESIGNER_PRESETS: dict[str, dict[str, Any]] = {
    "neutral": {
        "formant_shift": 0.0,
        "pitch_bias": 0.0,
        "breathiness": 0.12,
        "grit": 0.05,
        "brightness": 0.0,
        "nasality": 0.0,
        "warmth": 0.1,
        "vibrato_depth": 18.0,
    },
    "ethereal": {
        "formant_shift": 2.6,
        "pitch_bias": 5.0,
        "breathiness": 0.42,
        "grit": 0.0,
        "brightness": 0.45,
        "nasality": -0.15,
        "warmth": -0.15,
        "vibrato_depth": 26.0,
    },
    "smoky": {
        "formant_shift": -1.8,
        "pitch_bias": -3.0,
        "breathiness": 0.36,
        "grit": 0.28,
        "brightness": -0.25,
        "nasality": 0.1,
        "warmth": 0.48,
        "vibrato_depth": 20.0,
    },
    "basso": {
        "formant_shift": -4.2,
        "pitch_bias": -8.0,
        "breathiness": 0.08,
        "grit": 0.18,
        "brightness": -0.2,
        "nasality": -0.1,
        "warmth": 0.65,
        "vibrato_depth": 16.0,
    },
    "crisp_pop": {
        "formant_shift": 1.2,
        "pitch_bias": 2.0,
        "breathiness": 0.16,
        "grit": 0.06,
        "brightness": 0.55,
        "nasality": 0.18,
        "warmth": 0.05,
        "vibrato_depth": 14.0,
    },
    "androgynous": {
        "formant_shift": 0.8,
        "pitch_bias": -1.0,
        "breathiness": 0.26,
        "grit": 0.08,
        "brightness": 0.2,
        "nasality": 0.12,
        "warmth": 0.12,
        "vibrato_depth": 15.0,
    },
    "gritty_rock": {
        "formant_shift": -0.8,
        "pitch_bias": -1.5,
        "breathiness": 0.14,
        "grit": 0.68,
        "brightness": 0.42,
        "nasality": 0.24,
        "warmth": 0.3,
        "vibrato_depth": 22.0,
    },
}


@dataclass(frozen=True)
class VoiceDesignSpec:
    """Validated parametric recipe for synthesizing or sculpting a dry SVS voice reference."""

    mode: str = "synth"  # "synth" | "sculpt" | "morph"
    source_a: str = ""
    source_b: str = ""
    morph: float = 0.5
    formant_shift: float = 0.0  # semitones [-6.0, +6.0]
    pitch_bias: float = 0.0  # semitones [-12.0, +12.0]
    breathiness: float = 0.15  # [0.0, 1.0]
    grit: float = 0.08  # [0.0, 1.0]
    brightness: float = 0.0  # [-1.0, +1.0]
    nasality: float = 0.0  # [-1.0, +1.0]
    warmth: float = 0.1  # [-1.0, +1.0]
    vibrato_depth: float = 18.0  # cents [0.0, 60.0]
    vibrato_rate: float = 5.4  # Hz [3.0, 8.0]
    duration_sec: float = 5.0  # [2.0, 10.0]
    seed: int = 42
    sample_rate: int = DEFAULT_DESIGNER_SR

    def validate(self) -> "VoiceDesignSpec":
        m = self.mode.strip().lower()
        if m not in VOICE_DESIGNER_MODES:
            raise ValueError(f"Unsupported voice designer mode `{self.mode}` (expected one of {VOICE_DESIGNER_MODES})")
        if not (-6.5 <= self.formant_shift <= 6.5):
            raise ValueError(f"formant_shift must be in [-6.5, 6.5] semitones, got {self.formant_shift}")
        if not (-12.5 <= self.pitch_bias <= 12.5):
            raise ValueError(f"pitch_bias must be in [-12.5, 12.5] semitones, got {self.pitch_bias}")
        if not (0.0 <= self.morph <= 1.0):
            raise ValueError(f"morph must be in [0.0, 1.0], got {self.morph}")
        if not (0.0 <= self.breathiness <= 1.0):
            raise ValueError(f"breathiness must be in [0.0, 1.0], got {self.breathiness}")
        if not (0.0 <= self.grit <= 1.0):
            raise ValueError(f"grit must be in [0.0, 1.0], got {self.grit}")
        if not (-1.0 <= self.brightness <= 1.0):
            raise ValueError(f"brightness must be in [-1.0, 1.0], got {self.brightness}")
        if not (-1.0 <= self.nasality <= 1.0):
            raise ValueError(f"nasality must be in [-1.0, 1.0], got {self.nasality}")
        if not (-1.0 <= self.warmth <= 1.0):
            raise ValueError(f"warmth must be in [-1.0, 1.0], got {self.warmth}")
        if not (0.0 <= self.vibrato_depth <= 60.0):
            raise ValueError(f"vibrato_depth must be in [0.0, 60.0] cents, got {self.vibrato_depth}")
        if not (3.0 <= self.vibrato_rate <= 8.0):
            raise ValueError(f"vibrato_rate must be in [3.0, 8.0] Hz, got {self.vibrato_rate}")
        if not (1.5 <= self.duration_sec <= 12.0):
            raise ValueError(f"duration_sec must be in [1.5, 12.0] s, got {self.duration_sec}")
        if m in ("sculpt", "morph") and not self.source_a.strip():
            raise ValueError(f"Mode `{m}` requires a valid `source_a` reference audio file")
        if m == "morph" and not self.source_b.strip():
            raise ValueError("Mode `morph` requires both `source_a` and `source_b` reference audio files")
        return self

    def to_params(self) -> dict[str, Any]:
        return asdict(self)


def list_voice_library(repo_root: Path | None = None) -> list[tuple[str, str]]:
    """Discover dry reference clips in `models/voices/` as `(abs_path, display_name)` pairs."""
    base = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parent.parent
    vdir = base / "models" / "voices"
    if not vdir.is_dir():
        return []
    out: list[tuple[str, str]] = []
    for p in sorted(vdir.iterdir()):
        if p.is_file() and p.suffix.lower() in (".wav", ".flac"):
            label = p.stem.replace("_", " ").title()
            out.append((str(p.resolve()), label))
    return out


def resolve_voice_source_path(ref: str, repo_root: Path | None = None) -> Path:
    """Resolve an explicit path OR a stem name inside `models/voices/` to an existing audio file."""
    cleaned = ref.strip()
    if not cleaned:
        raise FileNotFoundError("Voice reference path is empty")
    direct = Path(cleaned).expanduser()
    if direct.is_file():
        return direct.resolve()
    base = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parent.parent
    vdir = base / "models" / "voices"
    for cand in (vdir / cleaned, vdir / f"{cleaned}.wav", vdir / f"{cleaned}.flac"):
        if cand.is_file():
            return cand.resolve()
    raise FileNotFoundError(f"Voice reference audio `{ref}` not found")


# ---------------------------------------------------------------------------
# Pure-NumPy STFT, Cepstral Vocal-Tract Envelope & Resonator Primitives
# ---------------------------------------------------------------------------


def _stft(x: np.ndarray, n_fft: int = 2048, hop: int = 512) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    win = np.hanning(n_fft).astype(np.float32)
    pad = n_fft // 2
    xp = np.pad(x, (pad, pad), mode="reflect")
    n_frames = max(1, 1 + (len(xp) - n_fft) // hop)
    need = (n_frames - 1) * hop + n_fft
    if len(xp) < need:
        xp = np.pad(xp, (0, need - len(xp)), mode="constant")
    idx = np.arange(n_fft)[None, :] + (np.arange(n_frames) * hop)[:, None]
    frames = xp[idx] * win[None, :]
    return np.fft.rfft(frames, n=n_fft, axis=1)


def _istft(spec: np.ndarray, out_len: int, n_fft: int = 2048, hop: int = 512) -> np.ndarray:
    win = np.hanning(n_fft).astype(np.float32)
    frames = np.fft.irfft(spec, n=n_fft, axis=1).astype(np.float32) * win[None, :]
    n_frames = frames.shape[0]
    total = (n_frames - 1) * hop + n_fft
    y = np.zeros(total, dtype=np.float64)
    wsum = np.zeros(total, dtype=np.float64)
    win2 = (win.astype(np.float64)) ** 2
    for i in range(n_frames):
        st = i * hop
        y[st : st + n_fft] += frames[i]
        wsum[st : st + n_fft] += win2
    y /= np.maximum(wsum, 1e-8)
    pad = n_fft // 2
    return y[pad : pad + out_len].astype(np.float32)


def _cepstral_envelope(log_mag: np.ndarray, lifter_order: int = 34) -> np.ndarray:
    """Extract smooth log-spectral vocal-tract envelope via real cepstral liftering."""
    n_bins = log_mag.shape[1]
    ceps = np.fft.irfft(log_mag, axis=1)
    n_ceps = ceps.shape[1]
    cut = min(lifter_order, n_ceps // 2 - 1)
    mask = np.zeros(n_ceps, dtype=np.float64)
    mask[0] = 1.0
    # Cosine taper on lifter edge to prevent ringing
    taper = 6
    for q in range(1, cut + 1):
        w = 1.0 if q <= cut - taper else 0.5 * (1.0 + math.cos(math.pi * (q - (cut - taper)) / taper))
        mask[q] = w
        mask[-q] = w
    smooth = np.fft.rfft(ceps * mask[None, :], axis=1).real
    return smooth[:, :n_bins]


def _warp_envelope(env: np.ndarray, scale: float) -> np.ndarray:
    """Warp spectral envelope along frequency axis (`scale > 1` shifts formants higher)."""
    if abs(scale - 1.0) < 1e-4:
        return env
    n_frames, n_bins = env.shape
    dst_idx = np.arange(n_bins, dtype=np.float64)
    src_idx = np.clip(dst_idx / max(0.35, float(scale)), 0.0, float(n_bins - 1))
    i0 = np.floor(src_idx).astype(np.int64)
    i1 = np.minimum(n_bins - 1, i0 + 1)
    frac = (src_idx - i0)[None, :]
    return env[:, i0] * (1.0 - frac) + env[:, i1] * frac


def _spectral_eq_log_gain(freqs: np.ndarray, *, brightness: float, nasality: float, warmth: float) -> np.ndarray:
    """Compute smooth log-magnitude EQ curve for chest warmth, nasality, and singer's formant brightness."""
    db = np.zeros_like(freqs, dtype=np.float64)
    if abs(warmth) > 1e-4:
        # Smooth low-shelf below ~260 Hz (+-8 dB)
        low_mask = 1.0 / (1.0 + (freqs / 260.0) ** 2.2)
        db += (8.0 * warmth) * low_mask
    if abs(brightness) > 1e-4:
        # High-shelf above ~2100 Hz (+-9 dB) + singer's formant presence around 2950 Hz (+-4.5 dB)
        high_mask = 1.0 / (1.0 + (2100.0 / np.maximum(freqs, 20.0)) ** 2.0)
        sf_bell = np.exp(-0.5 * ((freqs - 2950.0) / 550.0) ** 2)
        db += (9.0 * brightness) * high_mask + (4.5 * brightness) * sf_bell
    if abs(nasality) > 1e-4:
        # Nasal pole at 1050 Hz, anti-formant notch at 1650 Hz, secondary pole at 2550 Hz
        p1 = np.exp(-0.5 * ((freqs - 1050.0) / 180.0) ** 2)
        notch = np.exp(-0.5 * ((freqs - 1650.0) / 220.0) ** 2)
        p2 = np.exp(-0.5 * ((freqs - 2550.0) / 300.0) ** 2)
        db += (5.5 * nasality) * p1 - (4.0 * nasality) * notch + (3.5 * nasality) * p2
    # Convert dB to natural log magnitude
    return db * (math.log(10.0) / 20.0)


def _vocal_envelope(x: np.ndarray, sr: int) -> np.ndarray:
    """Smooth ~25 ms RMS amplitude envelope of mono audio."""
    win = max(16, int(round(sr * 0.025)))
    sq = (x.astype(np.float64)) ** 2
    kernel = np.ones(win, dtype=np.float64) / float(win)
    rms = np.sqrt(np.maximum(np.convolve(sq, kernel, mode="same"), 0.0))
    pk = float(np.max(rms)) if len(rms) else 0.0
    if pk > 1e-6:
        rms = rms / pk
    return rms.astype(np.float32)


def _apply_grit_and_breath(
    x: np.ndarray,
    sr: int,
    *,
    grit: float,
    breathiness: float,
    env_log_frames: np.ndarray,
    rng: np.random.Generator,
) -> np.ndarray:
    """Add envelope-tracked vocal-fold grit/rasp and formant-shaped aspirated breathiness."""
    y = x.astype(np.float64).copy()
    env = _vocal_envelope(x, sr).astype(np.float64)

    if grit > 1e-3:
        # Asymmetric warm ventricular vocal-fold saturation + subtle subharmonic flutter (~68 Hz)
        t = np.arange(len(y), dtype=np.float64) / float(sr)
        sub_mod = 1.0 + 0.16 * grit * np.sin(2.0 * math.pi * 68.0 * t)
        drive = 1.0 + 5.5 * grit
        sat = np.tanh(drive * (y * sub_mod) + 0.28 * grit * (y ** 2)) / math.tanh(drive)
        # Keep silent rests untouched via env gate
        mix = np.clip(0.55 * grit * env, 0.0, 0.72)
        y = y * (1.0 - mix) + sat * mix

    if breathiness > 1e-3:
        # Formant-shaped high-band aspiration noise gated cleanly by vocal energy
        noise = rng.standard_normal(len(y)).astype(np.float32)
        n_fft, hop = 2048, 512
        nspec = _stft(noise, n_fft=n_fft, hop=hop)
        freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
        hp = 1.0 / (1.0 + (1450.0 / np.maximum(freqs, 20.0)) ** 2.4)
        lp = 1.0 / (1.0 + (freqs / 8200.0) ** 3.0)
        # Match vocal tract formant coloration
        f_count = min(nspec.shape[0], env_log_frames.shape[0])
        shape_env = np.exp(np.clip(env_log_frames[:f_count] - np.max(env_log_frames[:f_count], axis=1, keepdims=True), -6.0, 0.0))
        if f_count < nspec.shape[0]:
            pad_rows = np.repeat(shape_env[-1:, :], nspec.shape[0] - f_count, axis=0)
            shape_env = np.vstack([shape_env, pad_rows])
        nspec = nspec * (shape_env * (hp * lp)[None, :])
        breath = _istft(nspec, len(y), n_fft=n_fft, hop=hop).astype(np.float64)
        b_rms = float(np.sqrt(np.mean(breath ** 2))) + 1e-8
        y_rms = float(np.sqrt(np.mean(y ** 2))) + 1e-8
        breath = breath * (y_rms / b_rms)
        y = y + (0.38 * breathiness) * breath * env

    return y.astype(np.float32)


def _normalize_reference(x: np.ndarray, sr: int) -> np.ndarray:
    """Remove DC offset, apply gentle 15 ms edge fades, and peak-normalize to 0.89 (-1 dBFS)."""
    y = x.astype(np.float64)
    if len(y) == 0:
        return np.zeros((1, 2), dtype=np.float32)
    y = y - float(np.mean(y))
    fade = min(len(y) // 10, int(round(sr * 0.015)))
    if fade > 1:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fade)))
        y[:fade] *= ramp
        y[-fade:] *= ramp[::-1]
    pk = float(np.max(np.abs(y)))
    if pk > 1e-6:
        y = y * (TARGET_PEAK / pk)
    return ensure_stereo_f32(y.astype(np.float32))


# ---------------------------------------------------------------------------
# Mode A: From-Scratch Parametric Glottal + 5-Formant Vocal Tract Synth
# ---------------------------------------------------------------------------


def _synthesize_glottal_vowel_sweep(spec: VoiceDesignSpec, rng: np.random.Generator) -> np.ndarray:
    """Generate a dry singing Finnish vowel sweep with LF-like glottal harmonics + 5-formant resonators."""
    sr = spec.sample_rate
    n_samples = int(round(spec.duration_sec * sr))
    t = np.arange(n_samples, dtype=np.float64) / float(sr)

    # Musical melody contour around A3 (220 Hz) shifted by pitch_bias semitones
    base_midi = 57.0 + spec.pitch_bias
    melody_semi = np.array([0.0, 2.0, 3.0, 5.0, 7.0, 5.0, 3.0, 0.0], dtype=np.float64)
    n_segs = len(_VOWEL_FORMANTS)
    seg_centers = np.linspace(0.0, spec.duration_sec, n_segs, endpoint=False) + (spec.duration_sec / (2.0 * n_segs))
    midi_curve = np.interp(t, seg_centers, base_midi + melody_semi)
    f0 = 440.0 * (2.0 ** ((midi_curve - 69.0) / 12.0))

    # Expressive vibrato + tiny organic jitter (0.15%)
    vib_env = np.clip((t - 0.15) / 0.35, 0.0, 1.0)
    vib_cents = spec.vibrato_depth * vib_env * np.sin(2.0 * math.pi * spec.vibrato_rate * t)
    jitter = rng.normal(0.0, 0.0012, size=n_samples)
    # Smooth jitter gently
    k_j = np.ones(64, dtype=np.float64) / 64.0
    jitter = np.convolve(jitter, k_j, mode="same")
    f0 = f0 * (2.0 ** (vib_cents / 1200.0)) * (1.0 + jitter)
    f0 = np.clip(f0, 55.0, 1100.0)

    # Band-limited Rosenberg/LF glottal harmonic pulse train
    phase = 2.0 * math.pi * np.cumsum(f0 / float(sr))
    glottal = np.zeros(n_samples, dtype=np.float64)
    # Natural glottal spectral tilt (-10 to -12 dB/oct, slightly brighter when grit/brightness > 0)
    tilt_exp = max(1.15, 1.65 - 0.25 * spec.brightness - 0.25 * spec.grit)
    max_harm = 44
    nyq_guard = 0.44 * sr
    for h in range(1, max_harm + 1):
        amp = 1.0 / (float(h) ** tilt_exp)
        # Anti-alias mask per sample
        mask = (f0 * h < nyq_guard).astype(np.float64)
        if not np.any(mask):
            break
        # Slight phase dispersion creates natural vocal-fold pulse asymmetry
        glottal += amp * mask * np.sin(h * phase + 0.12 * (h - 1))

    # Gentle syllable/phrase amplitude contour (subtle dips between vowels for realistic phrasing)
    seg_phase = (t / spec.duration_sec) * n_segs
    seg_frac = seg_phase - np.floor(seg_phase)
    syl_env = np.sin(np.clip(seg_frac / 0.12, 0.0, 1.0) * (math.pi * 0.5)) * np.sin(
        np.clip((1.0 - seg_frac) / 0.12, 0.0, 1.0) * (math.pi * 0.5)
    )
    syl_env = 0.35 + 0.65 * syl_env
    glottal *= syl_env

    # Pass through time-varying 5-formant vocal tract transfer function in STFT domain!
    n_fft, hop = 2048, 512
    g_spec = _stft(glottal.astype(np.float32), n_fft=n_fft, hop=hop)
    n_frames = g_spec.shape[0]
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
    formant_scale = 2.0 ** (spec.formant_shift / 12.0)

    # Interpolate formant frequencies & bandwidths smoothly across the 8 Finnish vowels
    frame_pos = np.linspace(0.0, float(n_segs - 1), n_frames)
    f_table = np.array([v[1] for v in _VOWEL_FORMANTS], dtype=np.float64)  # (8, 5)
    b_table = np.array([v[2] for v in _VOWEL_FORMANTS], dtype=np.float64)  # (8, 5)
    vowel_idx = np.arange(n_segs, dtype=np.float64)

    vt_gain = np.ones((n_frames, len(freqs)), dtype=np.float64)
    for fi in range(5):
        f_center = np.interp(frame_pos, vowel_idx, f_table[:, fi]) * formant_scale
        bw = np.interp(frame_pos, vowel_idx, b_table[:, fi]) * math.sqrt(formant_scale)
        # Second-order resonator magnitude response |H(f)|
        fc = f_center[:, None]
        b = np.maximum(bw[:, None], 40.0)
        f = freqs[None, :]
        # Normalized Lorentzian resonator peak
        denom = np.sqrt((f * f - fc * fc) ** 2 + (f * b) ** 2) + 1e-6
        mag_r = (fc * fc) / denom
        # Soft-cap extreme resonance Q so voice stays lush and non-whistling
        vt_gain *= np.minimum(mag_r, 14.0) ** 0.72

    # Lip radiation (+6 dB/oct gentle lift) + high-frequency rolloff above 10 kHz
    lip = np.sqrt(np.maximum(freqs, 60.0) / 600.0)
    hf_roll = 1.0 / (1.0 + (freqs / 9500.0) ** 4.0)
    vt_gain *= (lip * hf_roll)[None, :]

    # Apply warmth / brightness / nasality spectral EQ directly
    eq_log = _spectral_eq_log_gain(freqs, brightness=spec.brightness, nasality=spec.nasality, warmth=spec.warmth)
    shaped = g_spec * vt_gain * np.exp(eq_log)[None, :]
    env_log = np.log(np.maximum(vt_gain, 1e-5)) + eq_log[None, :]

    raw_mono = _istft(shaped, n_samples, n_fft=n_fft, hop=hop)
    final_mono = _apply_grit_and_breath(
        raw_mono, sr, grit=spec.grit, breathiness=spec.breathiness, env_log_frames=env_log, rng=rng
    )
    return _normalize_reference(final_mono, sr)


# ---------------------------------------------------------------------------
# Mode B & C: Single-Reference Sculpt & Dual-Reference Spectral Morph
# ---------------------------------------------------------------------------


def _load_mono_at_sr(path: Path, target_sr: int, max_sec: float) -> np.ndarray:
    arr, sr = read_audio_file(path)
    mono = (arr.mean(axis=1) if arr.ndim == 2 else arr).astype(np.float32)
    if sr != target_sr:
        resampled = resample_linear(mono, sr, target_sr)
        mono = (resampled.mean(axis=1) if resampled.ndim == 2 else resampled).astype(np.float32)
    mono = mono.reshape(-1)
    max_n = int(round(max_sec * target_sr))
    if len(mono) > max_n:
        mono = mono[:max_n]
    pk = float(np.max(np.abs(mono))) if len(mono) else 0.0
    if pk > 1e-6:
        mono = (mono.astype(np.float64) * (TARGET_PEAK / pk)).astype(np.float32)
    return mono


def _sculpt_or_morph_reference(
    spec: VoiceDesignSpec,
    rng: np.random.Generator,
    *,
    repo_root: Path | None = None,
) -> np.ndarray:
    sr = spec.sample_rate
    path_a = resolve_voice_source_path(spec.source_a, repo_root=repo_root)
    mono_a = _load_mono_at_sr(path_a, sr, max_sec=max(spec.duration_sec, 6.0))

    # 1. Pitch bias via clean resampling + exact formant compensation
    eff_formant_semi = spec.formant_shift
    if abs(spec.pitch_bias) > 1e-3:
        pitch_ratio = 2.0 ** (spec.pitch_bias / 12.0)
        new_len = max(256, int(round(len(mono_a) / pitch_ratio)))
        src_x = np.linspace(0.0, len(mono_a) - 1, new_len, dtype=np.float64)
        mono_a = np.interp(src_x, np.arange(len(mono_a), dtype=np.float64), mono_a.astype(np.float64)).astype(np.float32)
        eff_formant_semi = spec.formant_shift - spec.pitch_bias

    # 2. STFT cepstral decomposition of Source A
    n_fft, hop = 2048, 512
    spec_a = _stft(mono_a, n_fft=n_fft, hop=hop)
    mag_a = np.abs(spec_a)
    phase_a = np.angle(spec_a)
    log_a = np.log(np.maximum(mag_a, 1e-6))
    env_a = _cepstral_envelope(log_a, lifter_order=34)
    exc_a = log_a - env_a

    # 3. Optional Dual-Voice Morph in log-spectral vocal-tract envelope space!
    target_env = env_a
    if spec.mode == "morph":
        path_b = resolve_voice_source_path(spec.source_b, repo_root=repo_root)
        mono_b = _load_mono_at_sr(path_b, sr, max_sec=max(spec.duration_sec, 6.0))
        spec_b = _stft(mono_b, n_fft=n_fft, hop=hop)
        env_b = _cepstral_envelope(np.log(np.maximum(np.abs(spec_b), 1e-6)), lifter_order=34)
        # Align frame count of env_b to env_a cleanly via interpolation
        if env_b.shape[0] != env_a.shape[0]:
            src_f = np.linspace(0.0, env_b.shape[0] - 1, env_a.shape[0])
            i0 = np.floor(src_f).astype(np.int64)
            i1 = np.minimum(env_b.shape[0] - 1, i0 + 1)
            fr = (src_f - i0)[:, None]
            env_b_aligned = env_b[i0] * (1.0 - fr) + env_b[i1] * fr
        else:
            env_b_aligned = env_b
        # Blend both global average vocal-tract shape (65%) and local contour (35%) -> zero muddy double-echo!
        mean_delta = np.mean(env_b_aligned, axis=0, keepdims=True) - np.mean(env_a, axis=0, keepdims=True)
        local_delta = env_b_aligned - env_a
        target_env = env_a + spec.morph * (0.65 * mean_delta + 0.35 * local_delta)

    # 4. Independent vocal-tract formant warping + spectral EQ
    formant_scale = 2.0 ** (eff_formant_semi / 12.0)
    warped_env = _warp_envelope(target_env, formant_scale)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
    eq_log = _spectral_eq_log_gain(freqs, brightness=spec.brightness, nasality=spec.nasality, warmth=spec.warmth)
    final_env = warped_env + eq_log[None, :]
    new_mag = np.exp(np.clip(exc_a + final_env, -14.0, 12.0))
    out_spec = new_mag * np.exp(1j * phase_a)
    mono_out = _istft(out_spec, len(mono_a), n_fft=n_fft, hop=hop)

    # 5. Apply grit & formant-tracked breathiness
    mono_out = _apply_grit_and_breath(
        mono_out, sr, grit=spec.grit, breathiness=spec.breathiness, env_log_frames=final_env, rng=rng
    )
    return _normalize_reference(mono_out, sr)


def compute_spectral_centroid_hz(audio: np.ndarray, sr: int = DEFAULT_DESIGNER_SR) -> float:
    """Compute magnitude-weighted spectral centroid in Hz (useful for timbre verification & UI meters)."""
    mono = audio.mean(axis=1) if audio.ndim == 2 else audio
    if len(mono) < 64:
        return 0.0
    mag = np.abs(np.fft.rfft(mono.astype(np.float64)))
    freqs = np.fft.rfftfreq(len(mono), d=1.0 / sr)
    total = float(np.sum(mag))
    if total <= 1e-12:
        return 0.0
    return round(float(np.sum(freqs * mag) / total), 2)


def synthesize_voice_sample(
    spec: VoiceDesignSpec | Mapping[str, Any],
    *,
    repo_root: Path | None = None,
) -> tuple[np.ndarray, int, dict[str, Any]]:
    """Synthesize/sculpt/morph a dry 48 kHz voice reference clip and return `(stereo_f32, sr, metrics)`."""
    if isinstance(spec, Mapping):
        valid_fields = {k for k in VoiceDesignSpec.__dataclass_fields__}
        filtered = {k: v for k, v in spec.items() if k in valid_fields}
        s = VoiceDesignSpec(**filtered).validate()
    else:
        s = spec.validate()

    rng = np.random.default_rng(int(s.seed))
    if s.mode == "synth":
        audio = _synthesize_glottal_vowel_sweep(s, rng)
    else:
        audio = _sculpt_or_morph_reference(s, rng, repo_root=repo_root)

    dur_sec = round(float(len(audio)) / float(s.sample_rate), 4)
    centroid_hz = compute_spectral_centroid_hz(audio, s.sample_rate)
    peak = round(float(np.max(np.abs(audio))) if len(audio) else 0.0, 4)
    metrics = {
        "engine_id": "voice_designer",
        "mode": s.mode,
        "spectral_centroid_hz": centroid_hz,
        "peak": peak,
        "formant_shift": s.formant_shift,
        "pitch_bias": s.pitch_bias,
        "breathiness": s.breathiness,
        "grit": s.grit,
        "brightness": s.brightness,
        "nasality": s.nasality,
        "warmth": s.warmth,
        "morph": s.morph if s.mode == "morph" else 0.0,
    }
    return audio, s.sample_rate, metrics
