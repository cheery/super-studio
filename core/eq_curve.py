"""Pure-stdlib analytical EQ / HPF frequency response curves & LUFS helpers (`SPEC-095` / `WRK-105`).

100% pure Python stdlib (`G06` boundary clean — no `ui/`, `numpy`, `torch`, `acestep`, or `peft`).
Matches `engine/mixer_dsp.py`'s exact 2nd-order Butterworth `hpf` and 3-band `eq3` biquad coefficients
(`180 Hz` low-shelf, `1200 Hz` Q=1.0 peaking mid, `5500 Hz` high-shelf) to `< 0.05 dB`.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

EQ_MIN_HZ: float = 20.0
EQ_MAX_HZ: float = 20000.0
EQ_FREQ_TICKS: tuple[int, ...] = (30, 60, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)

EQ3_LOW_HZ: float = 180.0
EQ3_MID_HZ: float = 1200.0
EQ3_MID_Q: float = 1.0
EQ3_HIGH_HZ: float = 5500.0


@dataclass(frozen=True)
class EqCurveResult:
    freqs_hz: tuple[float, ...]
    gains_db: tuple[float, ...]
    anchors: tuple[dict[str, Any], ...]
    has_active_eq: bool


def freq_to_log_x(freq_hz: float, *, f_min: float = EQ_MIN_HZ, f_max: float = EQ_MAX_HZ) -> float:
    """Map frequency in Hz onto normalized logarithmic coordinate `[0.0, 1.0]`."""
    lo = max(1.0, float(f_min))
    hi = max(lo * 1.01, float(f_max))
    f = max(lo, min(hi, float(freq_hz)))
    return math.log(f / lo) / math.log(hi / lo)


def log_x_to_freq(u: float, *, f_min: float = EQ_MIN_HZ, f_max: float = EQ_MAX_HZ) -> float:
    """Inverse of `freq_to_log_x`: map `[0.0, 1.0]` to Hz."""
    lo = max(1.0, float(f_min))
    hi = max(lo * 1.01, float(f_max))
    t = max(0.0, min(1.0, float(u)))
    return lo * ((hi / lo) ** t)


def _biquad_highpass(sr: int, freq_hz: float, q: float = 0.7071) -> tuple[float, float, float, float, float]:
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


def _biquad_shelf(sr: int, freq_hz: float, gain_db: float, *, high: bool) -> tuple[float, float, float, float, float] | None:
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


def _biquad_peaking(sr: int, freq_hz: float, gain_db: float, q: float = EQ3_MID_Q) -> tuple[float, float, float, float, float] | None:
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


def biquad_mag_db(
    b0: float,
    b1: float,
    b2: float,
    a1: float,
    a2: float,
    freq_hz: float,
    *,
    sr: int = 48000,
) -> float:
    """Exact magnitude response in dB of a normalized biquad section at `freq_hz`."""
    w = 2.0 * math.pi * max(0.1, float(freq_hz)) / float(max(8000, sr))
    c1, s1 = math.cos(w), math.sin(w)
    c2, s2 = math.cos(2.0 * w), math.sin(2.0 * w)
    nr = b0 + b1 * c1 + b2 * c2
    ni = -(b1 * s1 + b2 * s2)
    dr = 1.0 + a1 * c1 + a2 * c2
    di = -(a1 * s1 + a2 * s2)
    num2 = nr * nr + ni * ni
    den2 = max(1e-24, dr * dr + di * di)
    mag = math.sqrt(max(1e-24, num2 / den2))
    return 20.0 * math.log10(max(1e-6, mag))


def compute_fx_chain_eq_curve(
    modules: Sequence[Mapping[str, Any]],
    *,
    num_points: int = 72,
    sr: int = 48000,
    f_min: float = EQ_MIN_HZ,
    f_max: float = EQ_MAX_HZ,
) -> EqCurveResult:
    """Evaluate cascaded magnitude response (dB) of all enabled `hpf` & `eq3` modules in an FX chain."""
    n_pts = max(8, int(num_points))
    freqs = tuple(log_x_to_freq(i / float(n_pts - 1), f_min=f_min, f_max=f_max) for i in range(n_pts))

    sections: list[tuple[float, float, float, float, float]] = []
    anchors: list[dict[str, Any]] = []
    has_active = False

    for mod in (modules or ()):
        if not isinstance(mod, Mapping) or not bool(mod.get("enabled", True)):
            continue
        mtype = str(mod.get("type") or "").strip().lower()
        if mtype == "hpf":
            fc = float(mod.get("freq_hz", 80.0))
            if fc > 12.0:
                sections.append(_biquad_highpass(sr, fc))
                anchors.append({"kind": "hpf", "freq_hz": fc, "label": f"HPF {int(round(fc))}Hz"})
                has_active = True
        elif mtype == "eq3":
            lo_db = float(mod.get("low_db", 0.0))
            mid_db = float(mod.get("mid_db", 0.0))
            hi_db = float(mod.get("high_db", 0.0))
            c_lo = _biquad_shelf(sr, EQ3_LOW_HZ, lo_db, high=False)
            c_mid = _biquad_peaking(sr, EQ3_MID_HZ, mid_db, q=EQ3_MID_Q)
            c_hi = _biquad_shelf(sr, EQ3_HIGH_HZ, hi_db, high=True)
            if c_lo is not None:
                sections.append(c_lo)
                anchors.append({"kind": "low", "freq_hz": 90.0, "gain_db": lo_db, "label": f"L {lo_db:+.1f}"})
                has_active = True
            if c_mid is not None:
                sections.append(c_mid)
                anchors.append({"kind": "mid", "freq_hz": EQ3_MID_HZ, "gain_db": mid_db, "label": f"M {mid_db:+.1f}"})
                has_active = True
            if c_hi is not None:
                sections.append(c_hi)
                anchors.append({"kind": "high", "freq_hz": 9000.0, "gain_db": hi_db, "label": f"H {hi_db:+.1f}"})
                has_active = True

    if not sections:
        return EqCurveResult(freqs_hz=freqs, gains_db=tuple(0.0 for _ in freqs), anchors=(), has_active_eq=False)

    gains: list[float] = []
    for f in freqs:
        db = 0.0
        for s in sections:
            db += biquad_mag_db(*s, f, sr=sr)
        gains.append(max(-36.0, min(24.0, db)))

    # Attach exact cascaded gain_db at each anchor frequency
    enriched_anchors: list[dict[str, Any]] = []
    for a in anchors:
        af = float(a["freq_hz"])
        adb = sum(biquad_mag_db(*s, af, sr=sr) for s in sections)
        enriched_anchors.append({**a, "curve_db": max(-36.0, min(24.0, adb))})

    return EqCurveResult(
        freqs_hz=freqs,
        gains_db=tuple(gains),
        anchors=tuple(enriched_anchors),
        has_active_eq=has_active,
    )


def lufs_zone_color(lufs: float, *, target_lufs: float = -14.0) -> int:
    """Return semantic RGB hex color for a live LUFS reading relative to `target_lufs`."""
    if not math.isfinite(lufs) or lufs <= -60.0:
        return 0x64748B  # Silent / idle slate
    if lufs > -8.5 or lufs > target_lufs + 4.5:
        return 0xEF4444  # Hot / over-compressed crimson
    if lufs > target_lufs + 1.8:
        return 0xF59E0B  # Warm / slightly above target amber
    if lufs >= target_lufs - 3.5:
        return 0x22C55E  # Sweet spot emerald
    return 0x38BDF8      # Dynamic / quiet headroom sky blue
