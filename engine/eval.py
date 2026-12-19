"""Pure-NumPy audio & Finnish lyric evaluation utilities (ported from ~/daw v1)."""
from __future__ import annotations

import re
from typing import Any

import numpy as np

from .guide_synth import extract_f0_rms


def measure_pitch_fidelity(
    guide_audio: np.ndarray,
    generated_audio: np.ndarray,
    sample_rate: int = 48000,
    *,
    fmin: float = 65.0,
    fmax: float = 1400.0,
) -> dict[str, float]:
    """Compare F0 pitch trajectories of the neutral guide and generated stem."""
    f0_g, _ = extract_f0_rms(guide_audio, sample_rate, fmin=fmin, fmax=fmax)
    f0_y, _ = extract_f0_rms(generated_audio, sample_rate, fmin=fmin, fmax=fmax)
    n = min(len(f0_g), len(f0_y))
    if n == 0:
        return {
            "voiced_frames": 0.0,
            "within_1_semitone": 0.0,
            "within_1_semitone_octave_folded": 0.0,
            "median_cents_err": 999.0,
        }

    g = f0_g[:n]
    y = f0_y[:n]
    both = (g > 25.0) & (y > 25.0)
    n_both = int(np.sum(both))
    if n_both < 3:
        return {
            "voiced_frames": float(n_both),
            "within_1_semitone": 0.0,
            "within_1_semitone_octave_folded": 0.0,
            "median_cents_err": 999.0,
        }

    cents_raw = np.abs(1200.0 * np.log2(y[both] / g[both]))
    cents_mod = np.mod(cents_raw, 1200.0)
    cents_folded = np.minimum(cents_mod, 1200.0 - cents_mod)
    return {
        "voiced_frames": float(n_both),
        "within_1_semitone": round(float(np.mean(cents_raw < 100.0)), 4),
        "within_1_semitone_octave_folded": round(float(np.mean(cents_folded < 100.0)), 4),
        "median_cents_err": round(float(np.median(cents_raw)), 2),
    }


def _compute_chroma_frames(
    audio: np.ndarray,
    sample_rate: int = 48000,
    *,
    hop_sec: float = 0.08,
    win_sec: float = 0.16,
    fmin: float = 40.0,
    fmax: float = 4000.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Zero-dependency 12-bin STFT chroma matrix `[n_frames, 12]` + frame RMS `[n_frames]`."""
    arr = np.asarray(audio, dtype=np.float32)
    mono = arr.mean(axis=1) if arr.ndim == 2 else arr
    hop = max(1, int(round(hop_sec * sample_rate)))
    win = max(hop, int(round(win_sec * sample_rate)))
    n_fft = 1 << int(np.ceil(np.log2(win)))
    n_frames = max(1, 1 + max(0, len(mono) - win) // hop)
    hann = np.hanning(win).astype(np.float64)

    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sample_rate))
    valid = (freqs >= fmin) & (freqs <= fmax)
    valid_idx = np.where(valid)[0]
    midi_bins = np.round(69.0 + 12.0 * np.log2(freqs[valid_idx] / 440.0)).astype(np.int32)
    pc_bins = np.mod(midi_bins, 12)

    chroma = np.zeros((n_frames, 12), dtype=np.float32)
    rms = np.zeros(n_frames, dtype=np.float32)
    for i in range(n_frames):
        s0 = i * hop
        seg = mono[s0 : s0 + win]
        if len(seg) < win:
            seg = np.pad(seg, (0, win - len(seg)))
        seg64 = seg.astype(np.float64)
        rms[i] = float(np.sqrt(np.mean(seg64 * seg64)))
        if rms[i] < 1e-4:
            continue
        mag = np.abs(np.fft.rfft(seg64 * hann, n=n_fft))[valid_idx]
        power = np.log1p(10.0 * mag)
        np.add.at(chroma[i], pc_bins, power.astype(np.float32))
        norm = float(np.linalg.norm(chroma[i]))
        if norm > 1e-8:
            chroma[i] /= norm
    return chroma, rms


def measure_chroma_fidelity(
    guide_audio: np.ndarray,
    generated_audio: np.ndarray,
    sample_rate: int = 48000,
    *,
    hop_sec: float = 0.08,
    win_sec: float = 0.16,
) -> dict[str, float]:
    """Polyphonic harmony/chord fidelity via 12-bin chroma cosine similarity against the guide audio."""
    cg, rg = _compute_chroma_frames(guide_audio, sample_rate, hop_sec=hop_sec, win_sec=win_sec)
    cy, ry = _compute_chroma_frames(generated_audio, sample_rate, hop_sec=hop_sec, win_sec=win_sec)
    n = min(len(cg), len(cy))
    if n == 0:
        return {"active_frames": 0.0, "chroma_cosine": 0.0, "top_pc_in_guide_top4": 0.0}

    max_rg = float(np.max(rg[:n])) + 1e-8
    active = (rg[:n] > 0.04 * max_rg) & (ry[:n] > 1e-4)
    n_act = int(np.sum(active))
    if n_act < 3:
        return {"active_frames": float(n_act), "chroma_cosine": 0.0, "top_pc_in_guide_top4": 0.0}

    cg_a = cg[:n][active]
    cy_a = cy[:n][active]
    cos_vals = np.sum(cg_a * cy_a, axis=1)
    top_gen = np.argmax(cy_a, axis=1)
    top4_guide = np.argsort(cg_a, axis=1)[:, -4:]
    top_hit = np.mean([int(top_gen[i] in top4_guide[i]) for i in range(n_act)])
    return {
        "active_frames": float(n_act),
        "chroma_cosine": round(float(np.mean(cos_vals)), 4),
        "top_pc_in_guide_top4": round(float(top_hit), 4),
    }


def normalize_finnish_text(text: str) -> str:
    """Normalize Finnish lyrics / ASR transcript for fair Character Error Rate (CER) comparison."""
    cleaned = re.sub(r"\[[^\]]*\]", " ", str(text or ""))
    cleaned = cleaned.lower()
    cleaned = re.sub(r"[^a-zäöå]+", " ", cleaned).strip()
    return re.sub(r"\s+", " ", cleaned)


def compute_finnish_cer(reference: str, hypothesis: str) -> dict[str, Any]:
    """Compute Levenshtein Character Error Rate (CER) preserving Finnish `ä/ö/å` distinctions."""
    ref = normalize_finnish_text(reference)
    hyp = normalize_finnish_text(hypothesis)
    if not ref:
        return {"cer": 0.0 if not hyp else 1.0, "ref": ref, "hyp": hyp, "edits": len(hyp), "ref_chars": 0}
    n, m = len(ref), len(hyp)
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        rc = ref[i - 1]
        cur = [i] + [0] * m
        for j in range(1, m + 1):
            cost = 0 if rc == hyp[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    edits = int(prev[m])
    return {
        "cer": round(float(edits) / float(n), 4),
        "ref": ref,
        "hyp": hyp,
        "edits": edits,
        "ref_chars": n,
    }
