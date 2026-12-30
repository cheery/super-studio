"""Pure-stdlib Freehand Gesture & UPIC Canvas synthesizers (`SPEC-102` / `WRK-117`).

Zero `ui/`, `torch`, `numpy`, `acestep`, or `peft` imports (`G06-core-boundary` clean).
Converts unquantized freehand gesture strokes `(beat, pitch_f, t_sec)` into canonical
Super Studio phrase notes and continuous `[0.0, 1.0]` automation curves across 5 brush modes:
  - `arc`: unquantized singing melodic legato contours with organic velocity breathing
  - `cloud`: deterministic Xenakis/Eno stochastic droplet/particle swarms
  - `ribbon`: sustained overlapping drone / chordal strata
  - `wave`: sculpted continuous `[0.0, 1.0]` automation curve (`phrase.automations`)
  - `erase`: spatial radius note eraser
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
from typing import Any, Mapping, Sequence

VALID_GESTURE_BRUSHES: tuple[str, ...] = ("arc", "cloud", "ribbon", "wave", "erase")
VALID_SNAP_MODES: tuple[str, ...] = ("free", "key", "mask")
VALID_RIBBON_HARMONIES: tuple[str, ...] = ("unison", "fifth", "triad", "cluster")

_HARMONY_OFFSETS: dict[str, tuple[int, ...]] = {
    "unison": (0,),
    "fifth": (0, 7),
    "triad": (0, 3, 7),
    "cluster": (0, 2, 5),
}


@dataclass(frozen=True)
class StrokePoint:
    beat: float
    pitch_f: float
    t_sec: float = 0.0


def _fmt_dec(val: float, places: int = 4) -> str:
    q = round(float(val), places)
    if abs(q) < 1e-9:
        return "0"
    s = f"{q:.{places}f}".rstrip("0").rstrip(".")
    return s or "0"


def _lcg_next(state: int) -> tuple[int, float]:
    nxt = (1664525 * int(state) + 1013904223) & 0xFFFFFFFF
    return nxt, nxt / 4294967296.0


def parse_stroke_points(raw: str) -> list[StrokePoint]:
    """Parse compact `b:p[:t],b:p[:t],...` stroke specification (fail-closed)."""
    s = str(raw or "").strip()
    if not s:
        raise ValueError("Stroke `pts` must not be empty")
    pts: list[StrokePoint] = []
    for tok in s.split(","):
        tok = tok.strip()
        if not tok:
            continue
        parts = tok.split(":")
        if len(parts) not in (2, 3):
            raise ValueError(f"Malformed stroke point `{tok}` (expected `beat:pitch[:t_sec]`)")
        try:
            b = float(parts[0])
            p = float(parts[1])
            t = float(parts[2]) if len(parts) == 3 else 0.0
        except ValueError as exc:
            raise ValueError(f"Non-numeric stroke point `{tok}`") from exc
        if not (math.isfinite(b) and math.isfinite(p) and math.isfinite(t)):
            raise ValueError(f"Non-finite stroke point `{tok}`")
        pts.append(StrokePoint(beat=b, pitch_f=p, t_sec=t))
    if not pts:
        raise ValueError("Stroke `pts` contains no valid points")
    return pts


def format_stroke_points(points: Sequence[StrokePoint]) -> str:
    """Serialize StrokePoints to compact canonical `b:p:t,...` CommandBus format."""
    out: list[str] = []
    for pt in points:
        if pt.t_sec > 0.0:
            out.append(f"{_fmt_dec(pt.beat, 4)}:{_fmt_dec(pt.pitch_f, 3)}:{_fmt_dec(pt.t_sec, 3)}")
        else:
            out.append(f"{_fmt_dec(pt.beat, 4)}:{_fmt_dec(pt.pitch_f, 3)}")
    return ",".join(out)


def snap_pitch(pitch_f: float, snap_pcs: Sequence[int] | None = None, *, min_midi: int = 21, max_midi: int = 108) -> int:
    """Snap continuous MIDI pitch to nearest semitone or nearest allowed pitch class."""
    clamped = max(float(min_midi), min(float(max_midi), float(pitch_f)))
    base = int(round(clamped))
    if not snap_pcs:
        return max(min_midi, min(max_midi, base))
    allowed = {int(pc) % 12 for pc in snap_pcs}
    if not allowed:
        return max(min_midi, min(max_midi, base))
    best_p = base
    best_dist = 999.0
    for delta in range(-12, 13):
        cand = base + delta
        if min_midi <= cand <= max_midi and (cand % 12) in allowed:
            dist = abs(float(cand) - clamped)
            if dist < best_dist - 1e-9 or (abs(dist - best_dist) <= 1e-9 and abs(delta) < abs(best_p - base)):
                best_dist = dist
                best_p = cand
    return max(min_midi, min(max_midi, best_p))


def _clamp_stroke(points: Sequence[StrokePoint], min_beat: float, max_beat: float) -> list[StrokePoint]:
    out = [
        StrokePoint(
            beat=max(min_beat, min(max_beat - 0.02, float(pt.beat))),
            pitch_f=max(21.0, min(108.0, float(pt.pitch_f))),
            t_sec=max(0.0, float(pt.t_sec)),
        )
        for pt in points
    ]
    return out


def _sample_polyline_by_beat(points: Sequence[StrokePoint], step_beat: float) -> list[tuple[float, float, float]]:
    """Sort monotonic in beat & interpolate `(beat, pitch_f, slope_st_per_beat)` along the stroke."""
    ordered = sorted(points, key=lambda p: p.beat)
    # Deduplicate identical beat samples by averaging
    merged: list[StrokePoint] = []
    for pt in ordered:
        if merged and abs(pt.beat - merged[-1].beat) < 1e-4:
            prev = merged[-1]
            merged[-1] = StrokePoint(beat=prev.beat, pitch_f=0.5 * (prev.pitch_f + pt.pitch_f), t_sec=max(prev.t_sec, pt.t_sec))
        else:
            merged.append(pt)
    if len(merged) == 1:
        return [(merged[0].beat, merged[0].pitch_f, 0.0)]

    b_start = merged[0].beat
    b_end = merged[-1].beat
    span = b_end - b_start
    if span < 0.03:
        return [(b_start, merged[0].pitch_f, 0.0)]

    n_steps = max(1, int(math.ceil(span / max(0.04, step_beat))))
    samples: list[tuple[float, float, float]] = []
    seg_idx = 0
    for i in range(n_steps + 1):
        b = b_start + (span * i / n_steps)
        while seg_idx + 1 < len(merged) - 1 and merged[seg_idx + 1].beat < b:
            seg_idx += 1
        p0 = merged[seg_idx]
        p1 = merged[min(seg_idx + 1, len(merged) - 1)]
        db = max(1e-6, p1.beat - p0.beat)
        t = max(0.0, min(1.0, (b - p0.beat) / db))
        pf = p0.pitch_f + (p1.pitch_f - p0.pitch_f) * t
        slope = abs(p1.pitch_f - p0.pitch_f) / db
        samples.append((b, pf, slope))
    return samples


def synthesize_arc_stroke(
    points: Sequence[StrokePoint],
    *,
    snap_pcs: Sequence[int] | None = None,
    vel_base: int = 84,
    density: float = 0.5,
    min_beat: float = 0.0,
    max_beat: float = 16.0,
) -> list[dict[str, Any]]:
    """Convert a freehand stroke into an unquantized singing legato melody with velocity breathing."""
    pts = _clamp_stroke(points, min_beat, max_beat)
    if not pts:
        return []
    dens = max(0.05, min(1.0, float(density)))
    vb = max(12, min(120, int(vel_base)))

    if len(pts) == 1 or abs(max(p.beat for p in pts) - min(p.beat for p in pts)) < 0.06:
        p = snap_pitch(pts[0].pitch_f, snap_pcs)
        dur = min(max_beat - pts[0].beat, max(0.15, 0.75 - 0.35 * dens))
        return [{
            "start_beat": Decimal(_fmt_dec(pts[0].beat)),
            "dur_beats": Decimal(_fmt_dec(max(0.08, dur))),
            "pitch": p,
            "velocity": vb,
        }]

    # Step size shrinks with density; notes merge whenever consecutive samples snap to the same pitch!
    # This naturally turns slow flat sections into long singing held notes & steep sweeps into fluid runs.
    step_b = 0.34 - 0.24 * dens  # 0.33b (sparse) .. 0.10b (dense)
    samples = _sample_polyline_by_beat(pts, step_b)
    pitches_f = [s[1] for s in samples]
    p_lo, p_hi = min(pitches_f), max(pitches_f)
    p_span = max(1.0, p_hi - p_lo)

    raw_notes: list[dict[str, Any]] = []
    cur_p: int | None = None
    cur_sb = samples[0][0]
    cur_slope_sum = 0.0
    cur_count = 0
    cur_pf_sum = 0.0

    def _flush(end_b: float) -> None:
        if cur_p is None:
            return
        dur = max(0.07, min(max_beat - cur_sb, end_b - cur_sb))
        avg_slope = cur_slope_sum / max(1, cur_count)
        avg_pf = cur_pf_sum / max(1, cur_count)
        height_norm = (avg_pf - p_lo) / p_span  # 0..1 contour peak swell
        speed_boost = min(14.0, avg_slope * 2.2)
        vel = int(round(vb - 10.0 + 18.0 * height_norm + speed_boost))
        vel = max(18, min(124, vel))
        raw_notes.append({
            "start_beat": Decimal(_fmt_dec(cur_sb)),
            "dur_beats": Decimal(_fmt_dec(dur)),
            "pitch": int(cur_p),
            "velocity": vel,
        })

    for idx, (b, pf, slope) in enumerate(samples):
        sp = snap_pitch(pf, snap_pcs)
        if cur_p is None:
            cur_p = sp
            cur_sb = b
            cur_slope_sum = slope
            cur_pf_sum = pf
            cur_count = 1
        elif sp != cur_p and (b - cur_sb) >= max(0.06, step_b * 0.6):
            _flush(b)
            cur_p = sp
            cur_sb = b
            cur_slope_sum = slope
            cur_pf_sum = pf
            cur_count = 1
        else:
            cur_slope_sum += slope
            cur_pf_sum += pf
            cur_count += 1

    end_b = samples[-1][0]
    if end_b <= cur_sb + 0.05:
        end_b = min(max_beat, cur_sb + max(0.18, step_b * 1.4))
    _flush(end_b)
    return raw_notes


def synthesize_cloud_stroke(
    points: Sequence[StrokePoint],
    *,
    snap_pcs: Sequence[int] | None = None,
    vel_base: int = 76,
    spread_st: float = 5.0,
    density: float = 0.5,
    seed: int = 1,
    min_beat: float = 0.0,
    max_beat: float = 16.0,
) -> list[dict[str, Any]]:
    """Convert a freehand stroke into a deterministic Xenakis/Eno stochastic droplet cloud."""
    pts = _clamp_stroke(points, min_beat, max_beat)
    if not pts:
        return []
    dens = max(0.05, min(1.0, float(density)))
    spr = max(0.5, min(24.0, float(spread_st)))
    vb = max(16, min(120, int(vel_base)))

    ordered = sorted(pts, key=lambda p: p.beat)
    b0, b1 = ordered[0].beat, ordered[-1].beat
    span = max(0.25, b1 - b0)
    # Particle count scales smoothly with stroke length & density
    target_n = max(3, min(72, int(round(span * (1.8 + 7.5 * dens)))))

    state = (int(seed) * 2654435761 + len(pts) * 97 + int(round(b0 * 100))) & 0xFFFFFFFF
    samples = _sample_polyline_by_beat(ordered, max(0.08, span / max(2, target_n)))

    notes: list[dict[str, Any]] = []
    for i in range(target_n):
        state, r_pos = _lcg_next(state)
        state, r_p1 = _lcg_next(state)
        state, r_p2 = _lcg_next(state)
        state, r_dur = _lcg_next(state)
        state, r_vel = _lcg_next(state)
        state, r_jit = _lcg_next(state)

        # Anchor along polyline + unquantized micro-jitter
        s_idx = min(len(samples) - 1, int(r_pos * len(samples)))
        base_b, base_pf, _ = samples[s_idx]
        b = max(min_beat, min(max_beat - 0.08, base_b + (r_jit - 0.5) * min(0.45, span * 0.25)))
        # Triangular pitch distribution centered on the drawn curve
        tri = (r_p1 + r_p2) - 1.0  # [-1, +1] peaking at 0
        pf = base_pf + tri * spr
        pitch = snap_pitch(pf, snap_pcs)
        # Organic varied droplet durations (short sparkles + occasional floating sustain)
        dur_raw = 0.12 + (r_dur ** 1.6) * (1.25 - 0.55 * dens)
        dur = max(0.08, min(max_beat - b, dur_raw))
        vel = max(18, min(122, int(round(vb + (r_vel - 0.5) * 44.0))))
        notes.append({
            "start_beat": Decimal(_fmt_dec(b)),
            "dur_beats": Decimal(_fmt_dec(dur)),
            "pitch": pitch,
            "velocity": vel,
        })

    notes.sort(key=lambda n: (float(n["start_beat"]), int(n["pitch"])))
    return notes


def synthesize_ribbon_stroke(
    points: Sequence[StrokePoint],
    *,
    snap_pcs: Sequence[int] | None = None,
    vel_base: int = 72,
    harmony_mode: str = "fifth",
    min_beat: float = 0.0,
    max_beat: float = 16.0,
) -> list[dict[str, Any]]:
    """Convert a freehand stroke into sustained overlapping drone / chordal strata."""
    pts = _clamp_stroke(points, min_beat, max_beat)
    if not pts:
        return []
    hm = str(harmony_mode or "fifth").strip().lower()
    if hm not in _HARMONY_OFFSETS:
        hm = "fifth"
    vb = max(16, min(118, int(vel_base)))

    ordered = sorted(pts, key=lambda p: p.beat)
    b0 = ordered[0].beat
    b1 = ordered[-1].beat
    if b1 - b0 < 0.25:
        b1 = min(max_beat, b0 + 2.0)

    # Split into 1..4 long overlapping strata only when the drawn pitch drifts significantly (>= 3.5 st)
    # and enough tail remains so we never emit a tiny stub at the end of a drone!
    segments: list[tuple[float, float, float]] = []
    seg_b0 = ordered[0].beat
    seg_pf0 = ordered[0].pitch_f
    for pt in ordered[1:]:
        if abs(pt.pitch_f - seg_pf0) >= 3.5 and (pt.beat - seg_b0) >= 0.65 and (b1 - pt.beat) >= 0.75:
            segments.append((seg_b0, min(max_beat, pt.beat + 0.35), seg_pf0))
            seg_b0 = pt.beat
            seg_pf0 = pt.pitch_f
    segments.append((seg_b0, max(seg_b0 + 0.75, min(max_beat, b1)), seg_pf0))

    offsets = _HARMONY_OFFSETS[hm]
    notes: list[dict[str, Any]] = []
    for sb, eb, pf in segments:
        dur = max(0.25, min(max_beat - sb, eb - sb))
        root_p = snap_pitch(pf, snap_pcs)
        for oi, off in enumerate(offsets):
            p = snap_pitch(float(root_p + off), snap_pcs if off != 0 else None)
            if oi > 0 and p == root_p:
                p = snap_pitch(float(root_p + off + 1), snap_pcs)
            # Subtle micro-roll staggered onset (0, 0.03, 0.06b) for warm organic swell!
            st_b = min(max_beat - 0.15, sb + oi * 0.03)
            st_dur = max(0.15, min(max_beat - st_b, dur - oi * 0.03))
            v = max(18, min(120, vb - oi * 5))
            notes.append({
                "start_beat": Decimal(_fmt_dec(st_b)),
                "dur_beats": Decimal(_fmt_dec(st_dur)),
                "pitch": int(p),
                "velocity": v,
            })
    notes.sort(key=lambda n: (float(n["start_beat"]), int(n["pitch"])))
    return notes


def simplify_wave_stroke(
    points: Sequence[StrokePoint],
    *,
    y_min: float = 36.0,
    y_max: float = 84.0,
    max_points: int = 32,
    min_beat: float = 0.0,
    max_beat: float = 16.0,
) -> list[dict[str, Any]]:
    """Convert a freehand stroke into a clean monotonic `[0.0, 1.0]` automation curve."""
    pts = _clamp_stroke(points, min_beat, max_beat)
    if not pts:
        return []
    lo = float(y_min)
    hi = max(lo + 1.0, float(y_max))
    ordered = sorted(pts, key=lambda p: p.beat)
    b0, b1 = ordered[0].beat, ordered[-1].beat
    if b1 - b0 < 0.05:
        v = max(0.0, min(1.0, (ordered[0].pitch_f - lo) / (hi - lo)))
        return [
            {"beat": Decimal(_fmt_dec(b0)), "value": Decimal(_fmt_dec(v, 3)), "interp": "linear"},
            {"beat": Decimal(_fmt_dec(min(max_beat, b0 + 0.5))), "value": Decimal(_fmt_dec(v, 3)), "interp": "linear"},
        ]

    n_out = max(2, min(int(max_points), max(4, int(round((b1 - b0) * 3.0)) + 1)))
    step_b = (b1 - b0) / max(1, n_out - 1)
    samples = _sample_polyline_by_beat(ordered, step_b)
    # Cap exact count to max_points cleanly
    if len(samples) > max_points:
        idxs = [int(round(i * (len(samples) - 1) / (max_points - 1))) for i in range(max_points)]
        samples = [samples[i] for i in idxs]

    curve_pts: list[dict[str, Any]] = []
    for b, pf, _ in samples:
        v = max(0.0, min(1.0, (pf - lo) / (hi - lo)))
        rel_b = max(0.0, b - b0)
        if curve_pts and abs(rel_b - float(curve_pts[-1]["beat"])) < 1e-4:
            curve_pts[-1]["value"] = Decimal(_fmt_dec(v, 3))
        else:
            curve_pts.append({
                "beat": Decimal(_fmt_dec(rel_b, 3)),
                "value": Decimal(_fmt_dec(v, 3)),
                "interp": "linear",
            })
    return curve_pts


def erase_notes_by_stroke(
    existing_notes: Sequence[Mapping[str, Any]],
    points: Sequence[StrokePoint],
    *,
    beat_radius: float = 0.42,
    pitch_radius: float = 2.0,
) -> tuple[list[dict[str, Any]], int]:
    """Return `(remaining_notes, removed_count)` removing any note touched by the eraser stroke."""
    if not existing_notes or not points:
        return [dict(n) for n in existing_notes], 0
    br = max(0.05, float(beat_radius))
    pr = max(0.5, float(pitch_radius))

    kept: list[dict[str, Any]] = []
    removed = 0
    for n in existing_notes:
        sb = float(Decimal(str(n.get("start_beat", 0))))
        dur = float(Decimal(str(n.get("dur_beats", n.get("duration_beats", 0.5)))))
        eb = sb + max(0.05, dur)
        npitch = float(int(n.get("pitch", 60)))
        hit = False
        for pt in points:
            if (sb - br) <= pt.beat <= (eb + br) and abs(npitch - pt.pitch_f) <= pr:
                hit = True
                break
        if hit:
            removed += 1
        else:
            kept.append(dict(n))
    return kept, removed
