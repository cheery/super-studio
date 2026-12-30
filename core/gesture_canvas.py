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
from typing import Any, Callable, Mapping, Sequence

from core.arrange import compute_phrase_mask_spans

VALID_GESTURE_BRUSHES: tuple[str, ...] = ("arc", "cloud", "ribbon", "wave", "erase")
VALID_SNAP_MODES: tuple[str, ...] = ("free", "key", "mask", "mask_loose")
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


def mask_pcs_at_beat(
    beat: float,
    mask_payload: Mapping[str, Any] | None,
    *,
    fallback_pcs: Sequence[int] | None = None,
    loose: bool = False,
) -> tuple[int, ...] | None:
    """Return sorted sounding pitch classes (`0..11`) of `mask_payload` at `beat` (modulo tiled, `BUG-129`).

    - `loose=False` (**Strict Mask**): exact sounding chord/mask pitch classes at `beat`.
    - `loose=True` (**Loose Color Mask**): exact chord tones PLUS tasteful in-key color tones
      (9th, 11th, 13th, modal colors) while filtering out minor-9th/semitone avoid-notes above chord tones.
    """
    fb = tuple(sorted({int(pc) % 12 for pc in fallback_pcs})) if fallback_pcs else None
    if not mask_payload:
        return fb
    spans, total_b = compute_phrase_mask_spans(mask_payload)
    if not spans or total_b <= 0.0:
        return fb
    b_mod = float(beat) % float(total_b)
    if b_mod < 0.0:
        b_mod += float(total_b)
    chord_pcs: tuple[int, ...] | None = None
    for sp in spans:
        if float(sp["start_beat"]) - 1e-4 <= b_mod < float(sp["end_beat"]) + 1e-4:
            pcs = tuple(sorted(int(pc) % 12 for pc in sp["pcs"]))
            if pcs:
                chord_pcs = pcs
                break
    if chord_pcs is None:
        # In a brief rest gap between mask chords, hold the most recently started mask chord
        prev_sp = None
        for sp in spans:
            if float(sp["start_beat"]) <= b_mod + 1e-4:
                prev_sp = sp
        if prev_sp is None:
            prev_sp = spans[-1]
        pcs_prev = tuple(sorted(int(pc) % 12 for pc in prev_sp["pcs"]))
        chord_pcs = pcs_prev or fb
    if not chord_pcs:
        return fb
    if not loose:
        return chord_pcs
    # Loose Color Mask: keep all chord tones + in-key color extensions avoiding b9/semitone clash above chord tones
    c_set = set(chord_pcs)
    if fb:
        color_set = set(c_set)
        for pc in fb:
            if pc in c_set:
                continue
            # Avoid harsh semitone clash directly above a sounding chord tone (e.g. F over C-E-G)
            if ((pc - 1) % 12) not in c_set:
                color_set.add(pc)
        return tuple(sorted(color_set))
    # Fallback when no key provided: add major 2nd (+2) color extensions above chord tones
    color_set = set(c_set)
    for pc in c_set:
        cand = (pc + 2) % 12
        if ((cand - 1) % 12) not in c_set:
            color_set.add(cand)
    return tuple(sorted(color_set))


def dedupe_same_pitch_overlaps(
    notes: Sequence[Mapping[str, Any]],
    *,
    min_gap: float = 0.05,
    min_dur: float = 0.14,
    min_spacing: float = 0.22,
) -> list[dict[str, Any]]:
    """Eliminate same-pitch overlapping, duplicate & machine-gun sliver notes (`BUG-131` / `BUG-134`).

    Preserves multi-pitch polyphony/chords 100% intact while guaranteeing that on every
    individual MIDI pitch lane:
      1. Same-pitch onsets arriving within `min_spacing` (`0.22` beats) collapse cleanly into a
         single note (keeping stronger velocity & combined reach) instead of chopping into tiny
         `0.06 b` machine-gun slivers that visually overlap in Piano Roll and waste synth voices.
      2. Genuine later re-triggers (`sb - p_sb >= min_spacing`) that overlap an earlier tail trim
         the earlier note cleanly with a `min_gap` (`0.05 b`) release gap (`dur >= min_dur`).
    """
    if not notes:
        return []
    gap = max(0.0, float(min_gap))
    mdur = max(0.04, float(min_dur))
    mstep = max(mdur + gap, float(min_spacing))

    by_pitch: dict[int, list[dict[str, Any]]] = {}
    for nt in notes:
        d = dict(nt)
        p = int(d.get("pitch", 60))
        by_pitch.setdefault(p, []).append(d)

    cleaned: list[dict[str, Any]] = []
    for _p, lane in by_pitch.items():
        lane.sort(
            key=lambda n: (
                float(Decimal(str(n.get("start_beat", 0)))),
                -int(n.get("velocity", 84)),
            )
        )
        kept: list[dict[str, Any]] = []
        for nt in lane:
            sb = float(Decimal(str(nt.get("start_beat", 0))))
            dur_key = "dur_beats" if "dur_beats" in nt else ("duration_beats" if "duration_beats" in nt else "dur_beats")
            dur = max(0.06, float(Decimal(str(nt.get(dur_key, 0.25)))))
            vel = int(nt.get("velocity", 84))
            if not kept:
                kept.append(nt)
                continue
            prev = kept[-1]
            p_sb = float(Decimal(str(prev.get("start_beat", 0))))
            p_dkey = "dur_beats" if "dur_beats" in prev else ("duration_beats" if "duration_beats" in prev else "dur_beats")
            p_dur = max(0.06, float(Decimal(str(prev.get(p_dkey, 0.25)))))
            p_vel = int(prev.get("velocity", 84))

            if (sb - p_sb) < mstep:
                # Too close on the same pitch: merge into single clean note instead of machine-gun slivers!
                new_end = max(p_sb + p_dur, sb + dur)
                prev[p_dkey] = Decimal(_fmt_dec(max(p_dur, new_end - p_sb)))
                if vel > p_vel:
                    prev["velocity"] = vel
                continue

            if p_sb + p_dur > sb - gap + 1e-6:
                # Earlier note overlaps new onset on the exact same pitch: trim earlier tail cleanly!
                trimmed = (sb - p_sb) - gap
                if trimmed < mdur:
                    # Would chop earlier note below `min_dur` -> merge cleanly instead
                    new_end = max(p_sb + p_dur, sb + dur)
                    prev[p_dkey] = Decimal(_fmt_dec(max(p_dur, new_end - p_sb)))
                    if vel > p_vel:
                        prev["velocity"] = vel
                    continue
                prev[p_dkey] = Decimal(_fmt_dec(trimmed))
            kept.append(nt)
        cleaned.extend(kept)

    cleaned.sort(key=lambda n: (float(Decimal(str(n.get("start_beat", 0)))), int(n.get("pitch", 60))))
    return cleaned


def _sample_polyline_2d(
    points: Sequence[StrokePoint],
    *,
    step_beat: float,
    step_st: float,
) -> list[tuple[float, float, float, float]]:
    """Sample stroke chronologically along 2D `(beat, pitch)` arc-length (`BUG-130`).

    Returns `(beat, pitch_f, t_sec, slope_st_per_beat)` samples so vertical bottom-to-top
    sweeps, steep diagonals, and right-to-left strokes never collapse or leave dead gaps.
    """
    if not points:
        return []
    if len(points) == 1:
        p0 = points[0]
        return [(p0.beat, p0.pitch_f, p0.t_sec, 0.0)]

    sb = max(0.04, float(step_beat))
    ss = max(0.6, float(step_st))
    samples: list[tuple[float, float, float, float]] = [
        (points[0].beat, points[0].pitch_f, points[0].t_sec, 0.0)
    ]
    for i in range(len(points) - 1):
        p0 = points[i]
        p1 = points[i + 1]
        db = p1.beat - p0.beat
        dp = p1.pitch_f - p0.pitch_f
        dt = p1.t_sec - p0.t_sec
        dist = math.hypot(db / sb, dp / ss)
        if dist < 1e-5:
            continue
        n_sub = max(1, int(math.ceil(dist)))
        slope = abs(dp) / max(0.05, abs(db))
        for k in range(1, n_sub + 1):
            t = k / float(n_sub)
            samples.append((
                p0.beat + db * t,
                p0.pitch_f + dp * t,
                p0.t_sec + dt * t,
                slope,
            ))
    return samples


def synthesize_arc_stroke(
    points: Sequence[StrokePoint],
    *,
    snap_pcs: Sequence[int] | None = None,
    snap_pcs_fn: Callable[[float], Sequence[int] | None] | None = None,
    vel_base: int = 84,
    density: float = 0.5,
    min_beat: float = 0.0,
    max_beat: float = 16.0,
) -> list[dict[str, Any]]:
    """Convert a freehand stroke into an unquantized singing legato melody or vertical sweep (`BUG-129`/`BUG-130`)."""
    pts = _clamp_stroke(points, min_beat, max_beat)
    if not pts:
        return []
    dens = max(0.05, min(1.0, float(density)))
    vb = max(12, min(120, int(vel_base)))

    def _pcs_at(b: float) -> Sequence[int] | None:
        return snap_pcs_fn(b) if snap_pcs_fn is not None else snap_pcs

    b_span = abs(max(p.beat for p in pts) - min(p.beat for p in pts))
    p_span_raw = abs(max(p.pitch_f for p in pts) - min(p.pitch_f for p in pts))

    # Single tap dot (neither horizontal nor vertical motion)
    if len(pts) == 1 or (b_span < 0.06 and p_span_raw < 1.2):
        p = snap_pitch(pts[0].pitch_f, _pcs_at(pts[0].beat))
        dur = min(max_beat - pts[0].beat, max(0.15, 0.75 - 0.35 * dens))
        return [{
            "start_beat": Decimal(_fmt_dec(pts[0].beat)),
            "dur_beats": Decimal(_fmt_dec(max(0.08, dur))),
            "pitch": p,
            "velocity": vb,
        }]

    # 2D arc-length sampling handles horizontal lines, steep diagonals, AND vertical bottom-to-top sweeps!
    step_b = 0.34 - 0.24 * dens  # 0.33b (sparse) .. 0.10b (dense)
    step_st = 3.2 - 1.9 * dens   # 2.7st (sparse) .. 1.3st (dense)
    samples = _sample_polyline_2d(pts, step_beat=step_b, step_st=step_st)
    pitches_f = [s[1] for s in samples]
    p_lo, p_hi = min(pitches_f), max(pitches_f)
    p_span = max(1.0, p_hi - p_lo)

    # Detect vertical / steep sweep (or reverse-drawn sweep) so consecutive pitch steps fan into a crisp glissando
    is_steep_or_reverse = (b_span < max(0.25, p_span_raw * 0.045)) or any(
        samples[i + 1][0] < samples[i][0] - 0.08 for i in range(len(samples) - 1)
    )

    raw_notes: list[dict[str, Any]] = []
    cur_p: int | None = None
    cur_sb = samples[0][0]
    cur_t0 = samples[0][2]
    cur_slope_sum = 0.0
    cur_count = 0
    cur_pf_sum = 0.0
    last_emitted_sb: float | None = None

    def _flush(end_b: float, end_t: float) -> None:
        nonlocal last_emitted_sb
        if cur_p is None:
            return
        sb_eff = cur_sb
        if last_emitted_sb is not None and abs(sb_eff - last_emitted_sb) < 0.035:
            # Steep/vertical sweep: fan out gently like a harp/xylophone strum so every pitch rings cleanly!
            strum_step = max(0.045, min(0.11, (0.095 - 0.045 * dens)))
            sb_eff = min(max_beat - 0.07, last_emitted_sb + strum_step)
        sb_eff = max(min_beat, min(max_beat - 0.07, sb_eff))
        if is_steep_or_reverse or end_b <= sb_eff + 0.04:
            dur = min(max_beat - sb_eff, max(0.12, 0.42 - 0.20 * dens))
        else:
            dur = max(0.07, min(max_beat - sb_eff, end_b - sb_eff))
        avg_slope = cur_slope_sum / max(1, cur_count)
        avg_pf = cur_pf_sum / max(1, cur_count)
        height_norm = (avg_pf - p_lo) / p_span
        speed_boost = min(14.0, avg_slope * 1.4)
        vel = int(round(vb - 10.0 + 18.0 * height_norm + speed_boost))
        vel = max(18, min(124, vel))
        raw_notes.append({
            "start_beat": Decimal(_fmt_dec(sb_eff)),
            "dur_beats": Decimal(_fmt_dec(max(0.07, dur))),
            "pitch": int(cur_p),
            "velocity": vel,
        })
        last_emitted_sb = sb_eff

    for b, pf, t_s, slope in samples:
        sp = snap_pitch(pf, _pcs_at(b))
        if cur_p is None:
            cur_p = sp
            cur_sb = b
            cur_t0 = t_s
            cur_slope_sum = slope
            cur_pf_sum = pf
            cur_count = 1
        elif sp != cur_p and (is_steep_or_reverse or abs(b - cur_sb) >= max(0.06, step_b * 0.55)):
            _flush(b, t_s)
            cur_p = sp
            cur_sb = b
            cur_t0 = t_s
            cur_slope_sum = slope
            cur_pf_sum = pf
            cur_count = 1
        else:
            cur_slope_sum += slope
            cur_pf_sum += pf
            cur_count += 1

    end_b = samples[-1][0]
    end_t = samples[-1][2]
    if not is_steep_or_reverse and end_b <= cur_sb + 0.05:
        end_b = min(max_beat, cur_sb + max(0.18, step_b * 1.4))
    _flush(end_b, end_t)
    return dedupe_same_pitch_overlaps(raw_notes)


def synthesize_cloud_stroke(
    points: Sequence[StrokePoint],
    *,
    snap_pcs: Sequence[int] | None = None,
    snap_pcs_fn: Callable[[float], Sequence[int] | None] | None = None,
    vel_base: int = 76,
    spread_st: float = 5.0,
    density: float = 0.5,
    seed: int = 1,
    min_beat: float = 0.0,
    max_beat: float = 16.0,
) -> list[dict[str, Any]]:
    """Convert a freehand stroke into a deterministic Xenakis/Eno stochastic droplet cloud (`BUG-129`/`BUG-130`)."""
    pts = _clamp_stroke(points, min_beat, max_beat)
    if not pts:
        return []
    dens = max(0.05, min(1.0, float(density)))
    spr = max(0.5, min(24.0, float(spread_st)))
    vb = max(16, min(120, int(vel_base)))

    def _pcs_at(b: float) -> Sequence[int] | None:
        return snap_pcs_fn(b) if snap_pcs_fn is not None else snap_pcs

    # Measure 2D stroke extent so vertical bottom-to-top sweeps emit a full lush vertical droplet column!
    arc_len = 0.0
    for i in range(len(pts) - 1):
        arc_len += math.hypot(pts[i + 1].beat - pts[i].beat, (pts[i + 1].pitch_f - pts[i].pitch_f) / 4.5)
    eff_span = max(0.35, arc_len)
    target_n = max(4, min(72, int(round(eff_span * (1.8 + 7.5 * dens)))))

    b0 = min(p.beat for p in pts)
    state = (int(seed) * 2654435761 + len(pts) * 97 + int(round(b0 * 100))) & 0xFFFFFFFF
    samples = _sample_polyline_2d(pts, step_beat=max(0.08, eff_span / max(2, target_n)), step_st=1.4)

    notes: list[dict[str, Any]] = []
    occupied_by_pitch: dict[int, list[tuple[float, float]]] = {}

    def _pitch_is_free(cand_p: int, s_b: float, e_b: float, pad: float = 0.08) -> bool:
        for os0, oe0 in occupied_by_pitch.get(cand_p, ()):
            if not (e_b + pad <= os0 or s_b >= oe0 + pad):
                return False
        return True

    for _i in range(target_n):
        state, r_pos = _lcg_next(state)
        state, r_p1 = _lcg_next(state)
        state, r_p2 = _lcg_next(state)
        state, r_dur = _lcg_next(state)
        state, r_vel = _lcg_next(state)
        state, r_jit = _lcg_next(state)

        s_idx = min(len(samples) - 1, int(r_pos * len(samples)))
        base_b, base_pf, _, _ = samples[s_idx]
        b = max(min_beat, min(max_beat - 0.14, base_b + (r_jit - 0.5) * min(0.45, max(0.22, eff_span * 0.20))))
        tri = (r_p1 + r_p2) - 1.0
        pf = base_pf + tri * spr
        pcs_b = _pcs_at(b)
        dur_raw = 0.18 + (r_dur ** 1.6) * (1.20 - 0.50 * dens)
        dur = max(0.14, min(max_beat - b, dur_raw))
        # Avoid piling multiple droplets onto the exact same pitch: nudge to a nearby free allowed pitch (`BUG-134`)
        pitch = snap_pitch(pf, pcs_b)
        if not _pitch_is_free(pitch, b, b + dur):
            picked_alt: int | None = None
            for delta in (1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 7, -7):
                cand = snap_pitch(pf + delta, pcs_b)
                if cand != pitch and _pitch_is_free(cand, b, b + dur):
                    picked_alt = cand
                    break
            if picked_alt is None:
                continue
            pitch = picked_alt
        occupied_by_pitch.setdefault(pitch, []).append((b, b + dur))
        vel = max(18, min(122, int(round(vb + (r_vel - 0.5) * 44.0))))
        notes.append({
            "start_beat": Decimal(_fmt_dec(b)),
            "dur_beats": Decimal(_fmt_dec(dur)),
            "pitch": pitch,
            "velocity": vel,
        })

    return dedupe_same_pitch_overlaps(notes)


def synthesize_ribbon_stroke(
    points: Sequence[StrokePoint],
    *,
    snap_pcs: Sequence[int] | None = None,
    snap_pcs_fn: Callable[[float], Sequence[int] | None] | None = None,
    vel_base: int = 72,
    harmony_mode: str = "fifth",
    min_beat: float = 0.0,
    max_beat: float = 16.0,
) -> list[dict[str, Any]]:
    """Convert a freehand stroke into sustained overlapping drone / chordal strata (`BUG-129`/`BUG-130`)."""
    pts = _clamp_stroke(points, min_beat, max_beat)
    if not pts:
        return []
    hm = str(harmony_mode or "fifth").strip().lower()
    if hm not in _HARMONY_OFFSETS:
        hm = "fifth"
    vb = max(16, min(118, int(vel_base)))

    def _pcs_at(b: float) -> Sequence[int] | None:
        return snap_pcs_fn(b) if snap_pcs_fn is not None else snap_pcs

    ordered = sorted(pts, key=lambda p: p.beat)
    b0 = ordered[0].beat
    b1 = ordered[-1].beat
    p_lo = min(p.pitch_f for p in pts)
    p_hi = max(p.pitch_f for p in pts)

    # Vertical bottom-to-top ribbon swipe: paint a sustained chord stack spanning the drawn vertical range!
    if (b1 - b0) < 0.35 and (p_hi - p_lo) >= 3.0:
        dur = max(0.75, min(max_beat - b0, 2.0))
        n_stack = max(2, min(5, int(round((p_hi - p_lo) / 6.0)) + 1))
        active_pcs = _pcs_at(b0)
        notes: list[dict[str, Any]] = []
        seen_p: set[int] = set()
        for si in range(n_stack):
            frac = si / float(max(1, n_stack - 1))
            pf = p_lo + frac * (p_hi - p_lo)
            p = snap_pitch(pf, active_pcs)
            if p in seen_p:
                continue
            seen_p.add(p)
            st_b = min(max_beat - 0.15, b0 + si * 0.03)
            st_dur = max(0.25, min(max_beat - st_b, dur - si * 0.03))
            v = max(18, min(120, vb - si * 3))
            notes.append({
                "start_beat": Decimal(_fmt_dec(st_b)),
                "dur_beats": Decimal(_fmt_dec(st_dur)),
                "pitch": int(p),
                "velocity": v,
            })
        notes.sort(key=lambda n: (float(n["start_beat"]), int(n["pitch"])))
        return notes

    if b1 - b0 < 0.25:
        b1 = min(max_beat, b0 + 2.0)

    # Split into sustained overlapping strata when pitch drifts (>= 3.5 st) OR when time-varying Mask chord changes!
    samples_r = _sample_polyline_by_beat(ordered, 0.25)
    segments: list[tuple[float, float, float]] = []
    seg_b0 = samples_r[0][0]
    seg_pf0 = samples_r[0][1]
    seg_pcs0 = tuple(sorted(_pcs_at(seg_b0) or ())) if snap_pcs_fn is not None else None
    for b_s, pf_s, _ in samples_r[1:]:
        cur_pcs = tuple(sorted(_pcs_at(b_s) or ())) if snap_pcs_fn is not None else None
        chord_changed = (snap_pcs_fn is not None and cur_pcs != seg_pcs0 and (b_s - seg_b0) >= 0.45)
        pitch_drifted = (abs(pf_s - seg_pf0) >= 3.5 and (b_s - seg_b0) >= 0.85 and (b1 - b_s) >= 0.85)
        if chord_changed or pitch_drifted:
            seg_end = min(max_beat, b_s + (0.0 if chord_changed else 0.35))
            segments.append((seg_b0, max(seg_b0 + 0.25, seg_end), seg_pf0))
            seg_b0 = b_s
            seg_pf0 = pf_s
            seg_pcs0 = cur_pcs
    segments.append((seg_b0, max(seg_b0 + 0.75, min(max_beat, b1)), seg_pf0))

    offsets = _HARMONY_OFFSETS[hm]
    notes = []
    for sb, eb, pf in segments:
        dur = max(0.25, min(max_beat - sb, eb - sb))
        active_pcs = _pcs_at(sb)
        root_p = snap_pitch(pf, active_pcs)
        for oi, off in enumerate(offsets):
            p = snap_pitch(float(root_p + off), active_pcs if (off != 0 or active_pcs is not None) else None)
            if oi > 0 and p == root_p:
                p = snap_pitch(float(root_p + off + 1), active_pcs)
            st_b = min(max_beat - 0.15, sb + oi * 0.03)
            st_dur = max(0.15, min(max_beat - st_b, dur - oi * 0.03))
            v = max(18, min(120, vb - oi * 5))
            notes.append({
                "start_beat": Decimal(_fmt_dec(st_b)),
                "dur_beats": Decimal(_fmt_dec(st_dur)),
                "pitch": int(p),
                "velocity": v,
            })
    return dedupe_same_pitch_overlaps(notes)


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
