"""Pure-stdlib Tempo-Synced LFO Automation Curve Generator (`SPEC-108` / `WRK-125`).

Compiles rhythmic LFO shapes (`pulse`, `tri`, `sine`, `saw_up`, `saw_down`) directly
into canonical `curve` breakpoint dicts (`{"beat", "value", "interp"}`) so LFOs work
identically across every automatable parameter (`gain_db`, `pan`, `send.*`, `bpm`,
WASM FX `<idx>:knob.*`, Voice synth `knob.*`, Phrase `vocal.*`) in both live C audio
and offline bounces — with zero schema changes and automatic anti-click edge smoothing.
"""
from __future__ import annotations

import math
from typing import Any

LFO_SHAPES: tuple[str, ...] = ("pulse", "tri", "sine", "saw_up", "saw_down")
LFO_RATES: tuple[tuple[str, float], ...] = (
    ("1/1", 4.0),
    ("1/2", 2.0),
    ("1/4", 1.0),
    ("1/8", 0.5),
    ("1/16", 0.25),
    ("1/32", 0.125),
)
LFO_RATE_MAP: dict[str, float] = dict(LFO_RATES)
LFO_ENVELOPES: tuple[str, ...] = ("flat", "fade_in", "fade_out", "swell")


def parse_lfo_rate_beats(
    *,
    rate: str | None = None,
    hz: float | None = None,
    bpm: float = 120.0,
) -> float:
    """Resolve tempo-synced rate (`1/1..1/32`) or free frequency (`hz`) into beats per cycle."""
    eff_bpm = max(20.0, min(320.0, float(bpm or 120.0)))
    if hz is not None:
        fv = float(hz)
        if not math.isfinite(fv) or fv <= 0.0 or fv > 40.0:
            raise ValueError(f"LFO `hz` must be in (0, 40], got {hz!r}")
        return max(0.02, (eff_bpm / 60.0) / fv)
    rk = str(rate or "1/8").strip().lower()
    if rk not in LFO_RATE_MAP:
        raise ValueError(f"Unknown LFO rate `{rk}` (valid: {', '.join(LFO_RATE_MAP)})")
    return float(LFO_RATE_MAP[rk])


def lfo_rate_hz(rate: str, bpm: float = 120.0) -> float:
    """Return human-readable frequency in Hz for a tempo-synced rate label at `bpm`."""
    period = parse_lfo_rate_beats(rate=rate, bpm=bpm)
    eff_bpm = max(20.0, min(320.0, float(bpm or 120.0)))
    return (eff_bpm / 60.0) / max(1e-6, period)


def default_lfo_range_for_param(
    target_param: str,
    unit: str = "",
    *,
    base_bpm: float = 120.0,
) -> tuple[float, float]:
    """Return sensible `(low, high)` defaults for any Super Studio automation parameter."""
    tp = str(target_param or "").strip().lower()
    u = str(unit or "").strip().lower()
    if tp == "bpm" or (not tp and u == "bpm"):
        b = max(20.0, min(320.0, float(base_bpm or 120.0)))
        return round(max(20.0, b - 12.0), 1), round(min(320.0, b + 12.0), 1)
    if tp == "pan" or (not tp and u == "pan"):
        return -0.8, 0.8
    if tp.startswith("send.") or (not tp and u == "send"):
        return 0.0, 0.85
    if tp.startswith("knob.") or ":knob." in tp or tp.startswith("vocal.") or (not tp and u in ("norm", "prob", "ratio")):
        return 0.15, 0.90
    if tp == "gain_db" or u in ("db", "gain_db"):
        return -18.0, 0.0
    return 0.15, 0.90


def _envelope_pair(
    frac: float,
    low: float,
    high: float,
    envelope: str,
) -> tuple[float, float]:
    """Compute effective `(lo, hi)` at normalized position `frac` in `[0, 1]` for `envelope`."""
    t = max(0.0, min(1.0, float(frac)))
    if envelope == "flat":
        return low, high
    is_db_chop = (low < -6.0 and high > low)
    if envelope == "fade_in":
        amt = t
        if is_db_chop:
            return high - (high - low) * amt, high
        mid = 0.5 * (low + high)
        half = 0.5 * (high - low) * amt
        return mid - half, mid + half
    if envelope == "fade_out":
        amt = 1.0 - t
        if is_db_chop:
            # Smoothly lower both high and low toward `low` (machine-shutdown decay!)
            drop = (high - low) * (t ** 1.25)
            return low - 0.35 * drop, max(low, high - drop)
        mid = 0.5 * (low + high)
        half = 0.5 * (high - low) * amt
        return mid - half, mid + half
    if envelope == "swell":
        amt = 2.0 * t if t <= 0.5 else 2.0 * (1.0 - t)
        if is_db_chop:
            return high - (high - low) * amt, high
        mid = 0.5 * (low + high)
        half = 0.5 * (high - low) * amt
        return mid - half, mid + half
    return low, high


def _append_monotonic(pts: list[dict[str, Any]], beat: float, value: float, interp: str = "linear") -> None:
    b = round(max(0.0, float(beat)), 4)
    v = round(float(value), 4)
    if pts and b <= float(pts[-1]["beat"]) + 1e-5:
        return
    pts.append({"beat": b, "value": v, "interp": interp})


def generate_lfo_points(
    duration_beats: float,
    *,
    shape: str = "pulse",
    period_beats: float = 0.5,
    low: float = -18.0,
    high: float = 0.0,
    duty: float = 0.5,
    smooth_ms: float = 4.0,
    bpm: float = 120.0,
    phase: float = 0.0,
    envelope: str = "flat",
    max_points: int = 4096,
) -> list[dict[str, Any]]:
    """Generate canonical monotonic `curve` breakpoints for an LFO over `[0, duration_beats]`."""
    dur = float(duration_beats)
    if not math.isfinite(dur) or dur <= 0.0:
        raise ValueError(f"LFO `duration_beats` must be > 0, got {duration_beats!r}")
    sh = str(shape or "pulse").strip().lower()
    if sh not in LFO_SHAPES:
        raise ValueError(f"Unknown LFO shape `{sh}` (valid: {', '.join(LFO_SHAPES)})")
    env = str(envelope or "flat").strip().lower()
    if env not in LFO_ENVELOPES:
        raise ValueError(f"Unknown LFO envelope `{env}` (valid: {', '.join(LFO_ENVELOPES)})")
    period = float(period_beats)
    if not math.isfinite(period) or period <= 0.0:
        raise ValueError(f"LFO `period_beats` must be > 0, got {period_beats!r}")
    lo_v = float(low)
    hi_v = float(high)
    if not (math.isfinite(lo_v) and math.isfinite(hi_v)):
        raise ValueError("LFO `low` and `high` must be finite numbers")
    dt = max(0.1, min(0.9, float(duty)))
    sm_ms = max(0.0, min(50.0, float(smooth_ms)))
    eff_bpm = max(20.0, min(320.0, float(bpm or 120.0)))
    cap = max(32, int(max_points))

    # Convert anti-click edge duration (ms) -> beats, safely clamped to <= 18% of shortest phase segment
    raw_edge_b = (sm_ms / 1000.0) * (eff_bpm / 60.0)
    hi_seg = period * dt
    lo_seg = period * (1.0 - dt)
    edge_b = min(raw_edge_b, 0.18 * min(hi_seg, lo_seg)) if sm_ms > 0.0 else 0.0

    # Ensure total cycles respect `max_points` cleanly
    pts_per_cycle = 8 if sh == "sine" else (4 if (sh == "pulse" and edge_b > 0.0) else (3 if sh in ("saw_up", "saw_down") and edge_b > 0.0 else 2))
    n_cycles = max(1, int(math.ceil(dur / period)))
    if sh == "sine" and n_cycles * pts_per_cycle > cap:
        pts_per_cycle = max(4, cap // max(1, n_cycles))
    if n_cycles * pts_per_cycle > cap:
        # Gracefully coarsen period to stay within `max_points` without crashing
        period = max(period, (dur * pts_per_cycle) / float(cap - 4))
        hi_seg = period * dt
        lo_seg = period * (1.0 - dt)
        edge_b = min(raw_edge_b, 0.18 * min(hi_seg, lo_seg)) if sm_ms > 0.0 else 0.0
        n_cycles = max(1, int(math.ceil(dur / period)))

    pts: list[dict[str, Any]] = []
    ph = float(phase) % 1.0

    if sh == "pulse":
        for c in range(n_cycles + 1):
            t_start = (c - ph) * period
            t_mid = t_start + hi_seg
            t_end = t_start + period
            if t_end <= 0.0:
                continue
            if t_start >= dur:
                break
            lo_c, hi_c = _envelope_pair(max(0.0, t_start) / dur, lo_v, hi_v, env)
            if edge_b <= 0.0:
                # Exact step pulse (when smooth_ms == 0)
                if 0.0 <= t_start < dur:
                    _append_monotonic(pts, t_start, hi_c, "step")
                elif not pts:
                    _append_monotonic(pts, 0.0, hi_c if t_mid > 0.0 else lo_c, "step")
                if 0.0 < t_mid < dur:
                    _append_monotonic(pts, t_mid, lo_c, "step")
            else:
                # Anti-click soft-edged trapezoid pulse (linear edges!)
                s0 = max(0.0, t_start)
                if not pts:
                    _append_monotonic(pts, 0.0, hi_c if t_mid > 0.0 else lo_c, "linear")
                elif s0 > 0.0:
                    _append_monotonic(pts, s0 + edge_b, hi_c, "linear")
                if 0.0 < t_mid - edge_b < dur:
                    _append_monotonic(pts, t_mid - edge_b, hi_c, "linear")
                if 0.0 < t_mid + edge_b < dur:
                    _append_monotonic(pts, t_mid + edge_b, lo_c, "linear")
                if 0.0 < t_end - edge_b < dur:
                    _append_monotonic(pts, t_end - edge_b, lo_c, "linear")
        lo_end, hi_end = _envelope_pair(1.0, lo_v, hi_v, env)
        end_v = lo_end if (pts and abs(float(pts[-1]["value"]) - lo_end) < abs(float(pts[-1]["value"]) - hi_end)) else hi_end
        _append_monotonic(pts, dur, end_v, "step" if edge_b <= 0.0 else "linear")

    elif sh == "tri":
        for c in range(n_cycles + 1):
            t0 = (c - ph) * period
            t_pk = t0 + period * 0.5
            if t0 + period <= 0.0:
                continue
            if t0 >= dur:
                break
            lo_c, hi_c = _envelope_pair(max(0.0, t0) / dur, lo_v, hi_v, env)
            if 0.0 <= t0 <= dur:
                _append_monotonic(pts, t0, lo_c, "linear")
            if 0.0 <= t_pk <= dur:
                lo_p, hi_p = _envelope_pair(t_pk / dur, lo_v, hi_v, env)
                _append_monotonic(pts, t_pk, hi_p, "linear")
        lo_end, _ = _envelope_pair(1.0, lo_v, hi_v, env)
        _append_monotonic(pts, dur, lo_end, "linear")

    elif sh == "sine":
        sub = max(4, min(12, pts_per_cycle))
        step_b = period / float(sub)
        n_tot = max(2, int(math.ceil(dur / step_b)))
        for i in range(n_tot + 1):
            bt = min(dur, i * step_b)
            lo_c, hi_c = _envelope_pair(bt / dur, lo_v, hi_v, env)
            ang = 2.0 * math.pi * ((bt / period) + ph)
            norm = 0.5 - 0.5 * math.cos(ang)  # starts smoothly at lo_c -> hi_c -> lo_c
            val = lo_c + (hi_c - lo_c) * norm
            _append_monotonic(pts, bt, val, "linear")

    else:  # saw_up | saw_down
        rising = (sh == "saw_up")
        for c in range(n_cycles + 1):
            t0 = (c - ph) * period
            t1 = t0 + period
            if t1 <= 0.0:
                continue
            if t0 >= dur:
                break
            lo_c, hi_c = _envelope_pair(max(0.0, t0) / dur, lo_v, hi_v, env)
            v_start, v_end = (lo_c, hi_c) if rising else (hi_c, lo_c)
            if 0.0 <= t0 < dur:
                _append_monotonic(pts, t0, v_start, "linear")
            elif not pts:
                _append_monotonic(pts, 0.0, v_start, "linear")
            reset_t = t1 - (edge_b if edge_b > 0.0 else min(0.002, period * 0.02))
            if 0.0 < reset_t < dur:
                _append_monotonic(pts, reset_t, v_end, "linear")
        lo_end, hi_end = _envelope_pair(1.0, lo_v, hi_v, env)
        _append_monotonic(pts, dur, hi_end if rising else lo_end, "linear")

    if len(pts) < 2:
        pts = [
            {"beat": 0.0, "value": round(lo_v, 4), "interp": "linear"},
            {"beat": round(dur, 4), "value": round(hi_v, 4), "interp": "linear"},
        ]
    return pts
