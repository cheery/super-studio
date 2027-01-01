"""Pure-stdlib Tonality & Meter Gravity Compass (`SPEC-110` / `WRK-134`).

Headless, zero-external-dependency analyzer (`G06` clean) that inspects a phrase's
notes against its target key/mode and declared time signature to diagnose:
  1. Tonality gravity: `on_key` | `relative_drift` | `key_drift` | `atonal` | `empty`
     - Explains *why* a melody pulls toward another key/mode (downbeats, cadence, out-of-scale tones)
     - Computes 12-pitch-class coverage & entropy for intentional chromatic / atonal writing
     - Produces per-note roles (`tonic`, `dominant`, `in_scale`, `out_of_scale`) and per-bar drift flags
  2. Meter & grouping gravity: `locked` | `syncopated` | `ambiguous` | `drifting` | `empty`
     - Detects felt internal grouping (`3+3` vs `2+2+2`, `3+2` vs `2+3`, `2+2+3`/`3+2+2`/`2+3+2`, `2+2+2+3`)
     - Runs phase-agnostic accent-envelope autocorrelation across competing cycles (`3/8` hemiola, `5/8`, `3/4`, `7/8`, `4/4`, `9/8`, `5/4`)
     - Tracks barline crossings (tied notes swallowing beat 1), missing downbeats, and off-beat accent share
     - Distinguishes `locked` -> `syncopated` (intentional off-beat groove) -> `drifting` (competing meter or free/unmetered grid)
     - Catches flat uniform velocity/duration pulses in compound & odd meters
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

from .kinds import beats_per_bar, canonical_time_sig
from .procedural import SCALE_INTERVALS, parse_key_signature
from .rekey import REKEY_MODES, REKEY_ROOTS, format_key_signature

PITCH_CLASS_NAMES: tuple[str, ...] = (
    "C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B",
)

VALID_COMPASS_LENSES: tuple[str, ...] = ("tonal", "atonal")

# Mode-characteristic interval degrees (in semitones above root) for disambiguating
# relative modes that share the exact same 7-note pitch-class collection.
_MODE_CHAR_INTERVALS: dict[str, tuple[int, ...]] = {
    "major": (4, 11),
    "minor": (3, 10),
    "dorian": (3, 9),
    "phrygian": (1, 3),
    "lydian": (4, 6),
    "mixolydian": (4, 10),
    "locrian": (1, 6),
}

_MODE_BASE_PRIOR: dict[str, float] = {
    "major": 0.032,
    "minor": 0.028,
    "dorian": 0.010,
    "mixolydian": 0.008,
    "phrygian": 0.005,
    "lydian": 0.005,
    "locrian": 0.000,
}

# Canonical grouping anchors (beat offsets within a bar) per meter.
_METER_GROUPINGS: dict[str, tuple[tuple[str, tuple[float, ...]], ...]] = {
    "4/4": (
        ("4/4 (2+2)", (0.0, 2.0)),
    ),
    "2/4": (
        ("2/4 (1+1)", (0.0, 1.0)),
    ),
    "3/4": (
        ("3/4 (1+2)", (0.0, 1.0, 2.0)),
        ("3/4 Sarabande", (0.0, 1.0)),
    ),
    "6/8": (
        ("6/8 (3+3)", (0.0, 1.5)),
    ),
    "5/4": (
        ("5/4 (3+2)", (0.0, 3.0)),
        ("5/4 (2+3)", (0.0, 2.0)),
    ),
    "5/8": (
        ("5/8 (3+2)", (0.0, 1.5)),
        ("5/8 (2+3)", (0.0, 1.0)),
    ),
    "7/8": (
        ("7/8 (2+2+3)", (0.0, 1.0, 2.0)),
        ("7/8 (3+2+2)", (0.0, 1.5, 2.5)),
        ("7/8 (2+3+2)", (0.0, 1.0, 2.5)),
    ),
    "7/4": (
        ("7/4 (4+3)", (0.0, 4.0)),
        ("7/4 (3+4)", (0.0, 3.0)),
        ("7/4 (2+2+3)", (0.0, 2.0, 4.0)),
    ),
    "9/8": (
        ("9/8 (3+3+3)", (0.0, 1.5, 3.0)),
        ("9/8 (2+2+2+3)", (0.0, 1.0, 2.0, 3.0)),
    ),
    "12/8": (
        ("12/8 (3+3+3+3)", (0.0, 1.5, 3.0, 4.5)),
    ),
}


@dataclass(frozen=True)
class KeyCandidate:
    key: str
    root_pc: int
    mode: str
    score: float
    in_scale_pct: float
    tonic_share_pct: float


@dataclass(frozen=True)
class MeterCandidate:
    time_sig: str
    grouping: str
    score: float
    fit_pct: float


@dataclass(frozen=True)
class BarCompass:
    bar_index: int
    note_count: int
    in_scale_pct: float
    out_of_scale_count: int
    bar_key: str
    is_tonal_drift: bool
    is_meter_drift: bool


@dataclass(frozen=True)
class CompassReport:
    target_key: str
    detected_key: str
    tonal_status: str              # "empty" | "on_key" | "relative_drift" | "key_drift" | "atonal"
    tonal_confidence_pct: float
    target_in_scale_pct: float
    out_of_scale_count: int
    tonal_reason: str
    top_candidates: tuple[KeyCandidate, ...]
    pitch_class_counts: tuple[int, ...]
    distinct_pcs: int
    unused_pcs: tuple[int, ...]
    entropy: float
    note_roles: tuple[str, ...]    # aligned 1:1 with input notes: tonic | dominant | in_scale | out_of_scale
    declared_meter: str
    meter_status: str              # "empty" | "locked" | "syncopated" | "ambiguous" | "drifting"
    detected_grouping: str
    felt_meter: str
    meter_confidence_pct: float
    meter_reason: str
    suggested_meter: str           # canonical time_sig (e.g. "7/8") when another meter fits clearly better, else ""
    top_meter_candidates: tuple[MeterCandidate, ...]
    downbeat_pct: float
    offbeat_pct: float
    barline_crossings: int
    bars: tuple[BarCompass, ...]
    tonal_drift_bars: tuple[int, ...]
    meter_drift_bars: tuple[int, ...]
    hud_summary: str


def _note_start(nt: Mapping[str, Any]) -> float:
    return float(nt.get("start_beat", 0.0) or 0.0)


def _note_dur(nt: Mapping[str, Any]) -> float:
    raw = nt.get("dur_beats", nt.get("duration_beats", nt.get("duration", 0.5)))
    return max(0.0625, float(raw if raw is not None else 0.5))


def _note_vel(nt: Mapping[str, Any]) -> float:
    return max(1.0, min(127.0, float(nt.get("velocity", 96) or 96)))


def _note_pitch(nt: Mapping[str, Any]) -> int:
    return int(nt.get("pitch", 60))


def _near_any(val: float, anchors: Sequence[float], tol: float = 0.09) -> bool:
    for a in anchors:
        if abs(val - a) <= tol:
            return True
    return False


def _score_all_keys(
    pc_weights: Sequence[float],
    first_pcs: frozenset[int],
    final_pcs: frozenset[int],
    downbeat_weights: Sequence[float],
) -> list[KeyCandidate]:
    total_w = sum(pc_weights)
    if total_w <= 1e-9:
        return []
    db_total = sum(downbeat_weights)
    candidates: list[KeyCandidate] = []
    for root_name in REKEY_ROOTS:
        root_pc, _ = parse_key_signature(f"{root_name} major")
        for mode in REKEY_MODES:
            ivs = SCALE_INTERVALS[mode]
            scale_pcs = frozenset((root_pc + iv) % 12 for iv in ivs)
            in_w = sum(pc_weights[p] for p in scale_pcs)
            in_ratio = in_w / total_w

            tonic_share = pc_weights[root_pc] / total_w
            fifth_pc = (root_pc + (6 if mode == "locrian" else 7)) % 12
            dom_share = pc_weights[fifth_pc] / total_w
            db_tonic = (downbeat_weights[root_pc] / db_total) if db_total > 1e-9 else 0.0
            db_dom = (downbeat_weights[fifth_pc] / db_total) if db_total > 1e-9 else 0.0

            cadence = 0.0
            if root_pc in final_pcs:
                cadence += 0.165
            elif fifth_pc in final_pcs:
                cadence += 0.055
            if root_pc in first_pcs:
                cadence += 0.075
            elif fifth_pc in first_pcs:
                cadence += 0.030

            # Reward characteristic modal tones only when they actually appear in the phrase
            char_ivs = _MODE_CHAR_INTERVALS.get(mode, ())
            char_w = sum(pc_weights[(root_pc + iv) % 12] for iv in char_ivs) / total_w
            mode_bonus = _MODE_BASE_PRIOR.get(mode, 0.0) + 0.06 * min(1.0, char_w * 2.5)

            gravity = min(1.0, tonic_share * 2.3 + dom_share * 0.85 + db_tonic * 1.15 + db_dom * 0.35)
            score = 0.56 * in_ratio + 0.24 * gravity + cadence + mode_bonus
            candidates.append(
                KeyCandidate(
                    key=format_key_signature(root_name, mode),
                    root_pc=root_pc,
                    mode=mode,
                    score=score,
                    in_scale_pct=round(in_ratio * 100.0, 1),
                    tonic_share_pct=round(tonic_share * 100.0, 1),
                )
            )
    candidates.sort(key=lambda c: c.score, reverse=True)
    return candidates


_CANDIDATE_METERS: tuple[str, ...] = (
    "4/4", "3/4", "6/8", "5/4", "7/8", "5/8", "9/8", "2/4", "12/8",
)

_METER_SIMPLICITY_PRIOR: dict[str, float] = {
    "4/4": 0.042,
    "3/4": 0.030,
    "6/8": 0.026,
    "5/4": 0.010,
    "7/8": 0.010,
    "5/8": 0.008,
    "9/8": 0.008,
    "2/4": 0.004,
    "12/8": 0.000,
}

_AUTOCORR_CANDIDATES: tuple[tuple[float, str, str, tuple[str, ...]], ...] = (
    (1.5, "6/8", "6/8 / 3/8 pulse", ("6/8", "9/8", "12/8")),
    (2.5, "5/8", "5/8 cycle", ("5/8",)),
    (3.0, "3/4", "3/4 cycle", ("3/4", "6/8")),
    (3.5, "7/8", "7/8 cycle", ("7/8",)),
    (4.0, "4/4", "4/4 cycle", ("4/4", "2/4")),
    (4.5, "9/8", "9/8 cycle", ("9/8",)),
    (5.0, "5/4", "5/4 cycle", ("5/4",)),
)


def _accent_autocorr(env: list[float], lag_bins: int) -> float:
    """Normalized cosine autocorrelation of a 16th-note accent envelope at `lag_bins`."""
    n = len(env)
    if lag_bins <= 0 or lag_bins >= n:
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for i in range(n - lag_bins):
        a = env[i]
        b = env[i + lag_bins]
        dot += a * b
        na += a * a
        nb += b * b
    if na <= 1e-12 or nb <= 1e-12:
        return 0.0
    return dot / math.sqrt(na * nb)


def _rank_candidate_meters(
    weights: list[tuple[float, float, float, float]],
    *,
    total_aw: float,
    span: float,
    max_end: float,
    blended_corr_fn: Any,
    step: float,
) -> list[MeterCandidate]:
    """Score every standard Super Studio meter against the phrase's accent structure."""
    out: list[MeterCandidate] = []
    for cts in _CANDIDATE_METERS:
        cbpb = beats_per_bar(cts)
        if max_end < cbpb * 0.85:
            continue
        specs = _METER_GROUPINGS.get(cts, ((cts, (0.0,)),))
        best_gn = specs[0][0]
        best_hit = -1.0
        for gname, anchors in specs:
            hw = sum(aw for st, _, _, aw in weights if _near_any(st % cbpb, anchors, tol=0.09))
            dpen = 0.045 * max(0, len(anchors) - 2)
            r = (hw / total_aw) - dpen
            if r > best_hit:
                best_hit = r
                best_gn = gname
        anch_hit = max(0.0, min(1.0, best_hit))

        # 6/8 vs 3/4 explicit compound-vs-simple tie-breaker (both have bpb = 3.0)
        compound_adj = 0.0
        if cts in ("6/8", "3/4"):
            w15 = sum(aw for st, _, _, aw in weights if _near_any(st % 3.0, (1.5,), tol=0.09)) / total_aw
            w12 = sum(aw for st, _, _, aw in weights if _near_any(st % 3.0, (1.0, 2.0), tol=0.09)) / total_aw
            if cts == "6/8":
                compound_adj = 0.24 * (w15 - 0.55 * w12)
            else:
                compound_adj = 0.24 * (0.65 * w12 - w15)

        # Downbeat gravity normalized by bar length so short bars (2/4, 5/8) don't win trivially
        c_db = sum(aw for st, _, _, aw in weights if (st % cbpb) <= 0.09 or (cbpb - (st % cbpb)) <= 0.09) / total_aw
        c_db_norm = min(1.0, c_db * min(4.5, cbpb) * 0.72)

        # Barline cleanliness: penalize sustained notes that cross candidate barlines without a fresh beat-1 attack
        c_bars = max(1, int(math.ceil(max_end / cbpb)))
        c_cross = 0
        for bi in range(1, c_bars):
            b0 = bi * cbpb
            has_db = any(abs(st - b0) <= 0.09 for st, _, _, _ in weights)
            if not has_db and any(st < b0 - 0.05 and (st + dur) > b0 + 0.09 for st, dur, _, _ in weights):
                c_cross += 1
        c_clean = 1.0 - (c_cross / float(max(1, c_bars - 1))) if c_bars >= 2 else 1.0

        # Phase-agnostic accent autocorrelation at candidate bar period
        c_corr = 0.0
        if blended_corr_fn is not None and span >= cbpb * 1.35:
            c_corr = blended_corr_fn(int(round(cbpb / step)))
            if cts == "6/8" and span >= 2.25:
                c_corr = max(c_corr, 0.88 * blended_corr_fn(int(round(1.5 / step))))

        prior = _METER_SIMPLICITY_PRIOR.get(cts, 0.0)
        score = (
            0.34 * anch_hit
            + 0.22 * c_db_norm
            + 0.20 * c_clean
            + 0.24 * c_corr
            + compound_adj
            + prior
        )
        score = max(0.0, min(1.0, score))
        out.append(MeterCandidate(time_sig=cts, grouping=best_gn, score=score, fit_pct=round(score * 100.0, 1)))
    out.sort(key=lambda m: m.score, reverse=True)
    return out


def _analyze_meter(
    parsed: list[tuple[float, float, float, int]],
    *,
    time_sig: str,
    bpb: float,
    num_bars: int,
) -> tuple[str, str, str, float, str, tuple[int, ...], float, float, int, str, tuple[MeterCandidate, ...]]:
    """Return `(status, detected_grouping, felt_meter, conf_pct, reason, meter_drift_bars, downbeat_pct, offbeat_pct, barline_crossings, suggested_meter, top_meter_candidates)`."""
    if len(parsed) < 3:
        return ("empty", time_sig, time_sig, 0.0, "Add at least 3 notes to analyze meter gravity.", (), 0.0, 0.0, 0, "", ())

    ts = canonical_time_sig(time_sig)
    durs_raw = sorted(d for st, d, _, _ in parsed if st >= -1e-4)
    if len(durs_raw) < 3:
        return ("empty", ts, ts, 0.0, "No notes inside main bars.", (), 0.0, 0.0, 0, "", ())
    med_dur = durs_raw[len(durs_raw) // 2]

    # Per-note rhythmic accent weight: emphasizes loud, sustained, and agogically accented onsets
    weights: list[tuple[float, float, float, float]] = []  # (start, dur, vel, aw)
    for st, dur, vel, _pt in parsed:
        if st < -1e-4:
            continue
        agogic = 1.22 if dur >= max(0.75, med_dur * 1.35) else 1.0
        aw = (0.40 + 0.60 * (vel / 127.0)) * (0.50 + 0.50 * min(2.2, dur)) * agogic
        weights.append((st, dur, vel, aw))
    if len(weights) < 3:
        return ("empty", ts, ts, 0.0, "No notes inside main bars.", (), 0.0, 0.0, 0, "", ())

    total_aw = sum(w for _, _, _, w in weights)
    if total_aw <= 1e-9:
        return ("empty", ts, ts, 0.0, "No weighted onsets.", (), 0.0, 0.0, 0, "", ())

    # 1. Check declared meter groupings
    group_specs = _METER_GROUPINGS.get(ts, ((ts, (0.0,)),))
    best_grp_name = group_specs[0][0]
    best_grp_ratio = -1.0
    best_grp_anchors: tuple[float, ...] = group_specs[0][1]

    for gname, anchors in group_specs:
        hit_w = sum(aw for st, _, _, aw in weights if _near_any(st % bpb, anchors, tol=0.09))
        density_pen = 0.04 * max(0, len(anchors) - 2)
        ratio = (hit_w / total_aw) - density_pen
        if ratio > best_grp_ratio:
            best_grp_ratio = ratio
            best_grp_name = gname
            best_grp_anchors = anchors

    downbeat_w = sum(aw for st, _, _, aw in weights if (st % bpb) <= 0.09 or (bpb - (st % bpb)) <= 0.09)
    downbeat_ratio = downbeat_w / total_aw
    raw_grp_hit = sum(aw for st, _, _, aw in weights if _near_any(st % bpb, best_grp_anchors, tol=0.09)) / total_aw

    # Off-beat accent ratio
    is_eighth_meter = ts.endswith("/8")
    if is_eighth_meter:
        anch_aws = [aw for st, _, _, aw in weights if _near_any(st % bpb, best_grp_anchors, tol=0.09)]
        avg_anch_aw = (sum(anch_aws) / len(anch_aws)) if anch_aws else (total_aw / len(weights))
        offbeat_w = sum(
            aw
            for st, _, _, aw in weights
            if not _near_any(st % bpb, best_grp_anchors, tol=0.09)
            and ((abs((st * 2.0) - round(st * 2.0)) > 0.14) or (aw >= avg_anch_aw * 1.12))
        )
    else:
        offbeat_w = sum(
            aw
            for st, _, _, aw in weights
            if abs(st - round(st)) > 0.09
        )
    offbeat_ratio = offbeat_w / total_aw

    # Barline crossings & missing downbeats
    active_bars = 0
    missing_db_bars = 0
    crossed_bars: list[int] = []
    for bi in range(num_bars):
        b0 = bi * bpb
        b1 = (bi + 1) * bpb
        b_items = [(st, dur, vel, aw) for st, dur, vel, aw in weights if b0 - 0.01 <= st < b1 - 0.01]
        has_db = any(abs(st - b0) <= 0.09 for st, _, _, _ in weights)
        crossed = bi >= 1 and (not has_db) and any(
            st < b0 - 0.05 and (st + dur) > b0 + 0.09 for st, dur, _, _ in weights
        )
        if crossed:
            crossed_bars.append(bi + 1)
        if b_items or crossed:
            active_bars += 1
            if not has_db:
                missing_db_bars += 1
    barline_crossings = len(crossed_bars)
    empty_db_ratio = (missing_db_bars / active_bars) if active_bars > 0 else 0.0

    # Prepare accent envelope & phase-agnostic autocorrelation once (used for both drift & meter ranking!)
    step = 0.25
    min_st = min(st for st, _, _, _ in weights)
    max_st = max(st for st, _, _, _ in weights)
    max_end_w = max(st + dur for st, dur, _, _ in weights)
    span = max_st - min_st
    n_bins = int(round(max_st / step)) + 2
    blended_corr_fn: Any = None
    if span >= 2.25 and 8 <= n_bins <= 2048:
        env = [0.0] * n_bins
        for st, _, _, aw in weights:
            idx = int(round(st / step))
            if 0 <= idx < n_bins:
                env[idx] += aw
        nz_vals = [v for v in env if v > 1e-9]
        mean_nz = (sum(nz_vals) / len(nz_vals)) if nz_vals else 0.0
        c_env = [max(0.0, v - 0.62 * mean_nz) if v > 1e-9 else 0.0 for v in env]
        has_contrast = any(v > 1e-6 for v in c_env) and (max(nz_vals) - min(nz_vals) > 0.18 * mean_nz if nz_vals else False)

        def _blended_corr(lag_b: int) -> float:
            rc = _accent_autocorr(env, lag_b)
            if has_contrast:
                cc = _accent_autocorr(c_env, lag_b)
                return 0.45 * rc + 0.55 * cc
            return rc

        blended_corr_fn = _blended_corr

    meter_cands = _rank_candidate_meters(
        weights,
        total_aw=total_aw,
        span=span,
        max_end=max_end_w,
        blended_corr_fn=blended_corr_fn,
        step=step,
    )
    top_cands = tuple(meter_cands[:3])
    decl_cand = next((c for c in meter_cands if c.time_sig == ts), None)
    best_cand = meter_cands[0] if meter_cands else None

    # 2. Competing-meter checks (explicit pairs + phase-agnostic accent-envelope autocorrelation!)
    competing_ts = ""
    competing_felt = ""
    competing_reason = ""
    drift_score = 0.0

    if ts == "6/8":
        w_15 = sum(aw for st, _, _, aw in weights if _near_any(st % 3.0, (1.5,), tol=0.09))
        w_34_inner = sum(aw for st, _, _, aw in weights if _near_any(st % 3.0, (1.0, 2.0), tol=0.09))
        if w_34_inner > (w_15 * 1.45 + total_aw * 0.14) and (w_34_inner / total_aw) >= 0.34:
            competing_ts = "3/4"
            competing_felt = "3/4 (2+2+2)"
            drift_score = min(1.0, (w_34_inner - w_15) / max(1e-6, total_aw))
            competing_reason = (
                "Declared 6/8 (3+3), but accents land on beats 1-2-3 (3/4 feel) instead of the 1.5-beat dotted pulse."
            )
    elif ts == "3/4":
        w_15 = sum(aw for st, _, _, aw in weights if _near_any(st % 3.0, (1.5,), tol=0.09))
        w_12 = sum(aw for st, _, _, aw in weights if _near_any(st % 3.0, (1.0, 2.0), tol=0.09))
        if w_15 > (w_12 * 1.4 + total_aw * 0.12) and (w_15 / total_aw) >= 0.28:
            competing_ts = "6/8"
            competing_felt = "6/8 (3+3)"
            drift_score = min(1.0, (w_15 - w_12) / max(1e-6, total_aw))
            competing_reason = "Declared 3/4, but strong accents sit on 1.5 beats (6/8 compound sway)."

    # Phase-agnostic accent autocorrelation (catches shifted 3/4, 5/4, 7/8, 5/8, 6/8 hemiola, 4/4 cycles!)
    if not competing_felt and blended_corr_fn is not None:
        decl_lag = int(round(bpb / step))
        decl_corr = blended_corr_fn(decl_lag) if span >= bpb * 0.9 else 0.0

        best_alt_ts = ""
        best_alt_label = ""
        best_alt_period = 0.0
        best_alt_corr = 0.0
        best_alt_margin = 0.0
        for cand_bpb, cand_ts, cand_lbl, skip_ts in _AUTOCORR_CANDIDATES:
            if ts in skip_ts or abs(cand_bpb - bpb) < 0.15:
                continue
            if span < cand_bpb * 1.65:
                continue
            if abs(cand_bpb - bpb * 0.5) < 0.1 or abs(cand_bpb - bpb * 2.0) < 0.1:
                continue
            c_lag = int(round(cand_bpb / step))
            c_corr = blended_corr_fn(c_lag)
            margin = c_corr - decl_corr
            if c_corr >= 0.56 and margin > 0.18 and (downbeat_ratio < 0.30 or raw_grp_hit < 0.48):
                if (margin > best_alt_margin + 0.04) or (
                    abs(margin - best_alt_margin) <= 0.04 and c_corr > best_alt_corr
                ):
                    best_alt_ts = cand_ts
                    best_alt_label = cand_lbl
                    best_alt_period = cand_bpb
                    best_alt_corr = c_corr
                    best_alt_margin = margin

        if best_alt_label:
            competing_ts = best_alt_ts
            competing_felt = best_alt_label
            drift_score = min(1.0, max(best_alt_margin, best_alt_corr - 0.35))
            p_str = f"{best_alt_period:g}"
            competing_reason = (
                f"Declared {ts}, but accents repeat every {p_str} beats ({best_alt_label}, "
                f"cycle match {best_alt_corr * 100.0:.0f}% vs {decl_corr * 100.0:.0f}% in {ts})."
            )

    # Fallback direct modulo check for odd-meter -> 4/4 or 4/4 -> 3/4 when phrase has distinct chords on beat 0
    if not competing_felt and num_bars >= 2:
        if ts in ("5/4", "7/8", "5/8", "7/4"):
            w_44_db = sum(aw for st, _, _, aw in weights if (st % 4.0) <= 0.09 or (4.0 - (st % 4.0)) <= 0.09)
            r_44 = w_44_db / total_aw
            if r_44 > downbeat_ratio + 0.13 and downbeat_ratio < 0.24:
                competing_ts = "4/4"
                competing_felt = "4/4"
                drift_score = min(1.0, r_44 - downbeat_ratio)
                competing_reason = f"Declared {ts}, but heaviest notes repeat every 4 beats (drifting into 4/4)."
        elif ts == "3/4" and num_bars >= 3:
            w_44_db = sum(aw for st, _, _, aw in weights if (st % 4.0) <= 0.09 or (4.0 - (st % 4.0)) <= 0.09)
            r_44 = w_44_db / total_aw
            if r_44 > downbeat_ratio + 0.14 and downbeat_ratio < 0.28:
                competing_ts = "4/4"
                competing_felt = "4/4"
                drift_score = min(1.0, r_44 - downbeat_ratio)
                competing_reason = "Declared 3/4, but heavy accents cycle every 4 beats (drifting into 4/4)."
        elif ts == "4/4" and num_bars >= 3:
            w_34_db = sum(aw for st, _, _, aw in weights if (st % 3.0) <= 0.09 or (3.0 - (st % 3.0)) <= 0.09)
            r_34 = w_34_db / total_aw
            if r_34 > downbeat_ratio + 0.15 and downbeat_ratio < 0.24:
                competing_ts = "3/4"
                competing_felt = "3/4"
                drift_score = min(1.0, r_34 - downbeat_ratio)
                competing_reason = "Declared 4/4, but accents cycle every 3 beats (3/4 waltz drift)."

    # 3. Flat / ambiguous pulse check (Guide 12 Trap #1: uniform velocity + uniform duration in non-4/4)
    vels = [v for _, _, v, _ in weights]
    durs = [d for _, d, _, _ in weights]
    vel_spread = max(vels) - min(vels)
    dur_spread = max(durs) - min(durs)
    unique_onsets = sorted(set(round(st, 3) for st, _, _, _ in weights))
    is_flat_pulse = False
    if ts != "4/4" and len(unique_onsets) >= 8 and vel_spread < 10.0 and dur_spread < 0.08:
        counts_per_onset: dict[float, int] = {}
        for st, _, _, _ in weights:
            k = round(st, 3)
            counts_per_onset[k] = counts_per_onset.get(k, 0) + 1
        if max(counts_per_onset.values()) == min(counts_per_onset.values()):
            gaps = [round(unique_onsets[i + 1] - unique_onsets[i], 3) for i in range(len(unique_onsets) - 1)]
            if gaps and (max(gaps) - min(gaps)) <= 0.05:
                is_flat_pulse = True

    # 4. Per-bar meter drift detection
    off_bars: list[int] = []
    crossed_set = set(crossed_bars)
    for bi in range(num_bars):
        b0 = bi * bpb
        b1 = (bi + 1) * bpb
        b_items = [(st - b0, dur, vel, aw) for st, dur, vel, aw in weights if b0 - 0.01 <= st < b1 - 0.01]
        if len(b_items) < 2 and (bi + 1) not in crossed_set:
            continue
        b_tot = sum(aw for _, _, _, aw in b_items)
        b_anch = sum(aw for off, _, _, aw in b_items if _near_any(off, best_grp_anchors, tol=0.09))
        b_anch_ratio = (b_anch / b_tot) if b_tot > 0 else 0.0
        is_b_drift = False
        if b_tot > 0 and b_anch_ratio < 0.30:
            is_b_drift = True
        elif (bi + 1) in crossed_set and b_anch_ratio < 0.48:
            is_b_drift = True
        elif ts == "6/8" and b_tot > 0:
            b15 = sum(aw for off, _, _, aw in b_items if _near_any(off, (1.5,), tol=0.09))
            b12 = sum(aw for off, _, _, aw in b_items if _near_any(off, (1.0, 2.0), tol=0.09))
            if b12 > b15 * 1.4 + b_tot * 0.15:
                is_b_drift = True
        if is_b_drift:
            off_bars.append(bi + 1)

    db_pct = round(downbeat_ratio * 100.0, 1)
    ob_pct = round(offbeat_ratio * 100.0, 1)

    # Helper to compute best suggested alternative meter from ranked candidates
    def _pick_suggested(explicit_ts: str = "", min_margin: float = 0.08) -> str:
        if explicit_ts and explicit_ts != ts:
            return explicit_ts
        if best_cand is not None and best_cand.time_sig != ts:
            decl_sc = decl_cand.score if decl_cand is not None else 0.0
            if (best_cand.score - decl_sc) >= min_margin and best_cand.score >= 0.42:
                return best_cand.time_sig
        return ""

    if competing_felt:
        sugg = _pick_suggested(competing_ts)
        # Ensure suggested meter appears first in `top_cands` for crystal-clear UI alignment
        if sugg and (not top_cands or top_cands[0].time_sig != sugg):
            s_obj = next((c for c in meter_cands if c.time_sig == sugg), None)
            if s_obj is not None:
                top_cands = tuple([s_obj] + [c for c in meter_cands if c.time_sig != sugg][:2])
        conf = round(max(48.0, min(98.0, 56.0 + drift_score * 80.0)), 1)
        return ("drifting", best_grp_name, competing_felt, conf, competing_reason, tuple(off_bars), db_pct, ob_pct, barline_crossings, sugg, top_cands)

    if is_flat_pulse:
        return (
            "ambiguous",
            best_grp_name,
            f"Flat pulse ({ts})",
            42.0,
            f"Uniform velocity & duration in {ts} — add accent contrast on {best_grp_name} group starts.",
            tuple(off_bars),
            db_pct,
            ob_pct,
            barline_crossings,
            "",
            top_cands,
        )

    # Irregular / unmetered drift: avoids barlines AND main beats without locking to a single competing cycle
    if (
        (raw_grp_hit < 0.26 and (downbeat_ratio < 0.14 or empty_db_ratio >= 0.65) and offbeat_ratio >= 0.56)
        or (barline_crossings >= 2 and downbeat_ratio < 0.12 and offbeat_ratio >= 0.50)
    ):
        sugg = _pick_suggested(min_margin=0.07)
        tie_note = (
            f", barlines crossed at {', '.join(f'B{b}' for b in crossed_bars[:4])}"
            if crossed_bars
            else ""
        )
        sugg_hint = f" Closest fit: {sugg}." if sugg else ""
        reason = (
            f"Irregular / unmetered feel in {ts}: {ob_pct:.0f}% off-beat accents, "
            f"only {db_pct:.0f}% on beat 1{tie_note}.{sugg_hint}"
        )
        conf = round(max(55.0, min(94.0, 52.0 + offbeat_ratio * 42.0)), 1)
        return ("drifting", best_grp_name, f"Irregular ({sugg}?)" if sugg else "Irregular / free", conf, reason, tuple(off_bars), db_pct, ob_pct, barline_crossings, sugg, top_cands)

    # Intentional / heavy syncopation (lives in declared meter, but pushes off beats or ties across barlines)
    if (
        offbeat_ratio >= 0.48
        or (barline_crossings >= 1 and downbeat_ratio < 0.26 and (offbeat_ratio >= 0.34 or raw_grp_hit < 0.48))
        or (raw_grp_hit < 0.36 and downbeat_ratio < 0.20 and (offbeat_ratio >= 0.28 or empty_db_ratio >= 0.35))
    ):
        sugg = _pick_suggested(min_margin=0.09)
        tie_note = (
            f"; tied over {', '.join(f'B{b}' for b in crossed_bars[:4])} barline"
            if crossed_bars
            else ""
        )
        sugg_hint = f" Consider {sugg}." if sugg else ""
        reason = (
            f"Strong syncopation in {ts}: {ob_pct:.0f}% off-beat weight, "
            f"{db_pct:.0f}% beat-1 anchor{tie_note}.{sugg_hint}"
        )
        conf = round(max(52.0, min(92.0, 50.0 + offbeat_ratio * 40.0)), 1)
        return ("syncopated", best_grp_name, f"Syncopated {ts}", conf, reason, tuple(off_bars), db_pct, ob_pct, barline_crossings, sugg, top_cands)

    # Even if otherwise on-grid, check if another meter decisively outperforms `ts` (e.g. short 5/4 or 7/8 phrase in 4/4)
    strong_alt = _pick_suggested(min_margin=0.14)
    if strong_alt and best_cand is not None:
        decl_sc = decl_cand.score if decl_cand is not None else 0.0
        reason = (
            f"Fits {best_cand.grouping} better than {ts} "
            f"({best_cand.fit_pct:.0f}% vs {decl_sc * 100.0:.0f}%)."
        )
        return ("drifting", best_grp_name, best_cand.grouping, round(best_cand.fit_pct, 1), reason, tuple(off_bars), db_pct, ob_pct, barline_crossings, strong_alt, top_cands)

    # Strong alignment with declared meter!
    conf = round(max(55.0, min(99.0, 48.0 + raw_grp_hit * 40.0 + downbeat_ratio * 28.0)), 1)
    reason = f"Locked to {best_grp_name} (beat-1 {db_pct:.0f}%, off-beat {ob_pct:.0f}%)."
    return ("locked", best_grp_name, best_grp_name, conf, reason, tuple(off_bars), db_pct, ob_pct, barline_crossings, "", top_cands)


def analyze_tonality_and_meter(
    notes: Sequence[Mapping[str, Any]],
    *,
    target_key: str = "C major",
    time_sig: str = "4/4",
    length_bars: float | None = None,
) -> CompassReport:
    """Analyze a phrase's tonal gravity, 12-tone coverage, and meter/grouping alignment."""
    ts = canonical_time_sig(time_sig)
    bpb = beats_per_bar(ts)
    t_root_pc, t_mode = parse_key_signature(target_key or "C major")
    if t_mode not in SCALE_INTERVALS:
        t_mode = "major"
    t_root_name = PITCH_CLASS_NAMES[t_root_pc]
    norm_target = format_key_signature(t_root_name, t_mode)
    target_scale = frozenset((t_root_pc + iv) % 12 for iv in SCALE_INTERVALS[t_mode])
    target_fifth = (t_root_pc + (6 if t_mode == "locrian" else 7)) % 12

    if not notes:
        return CompassReport(
            target_key=norm_target,
            detected_key=norm_target,
            tonal_status="empty",
            tonal_confidence_pct=0.0,
            target_in_scale_pct=100.0,
            out_of_scale_count=0,
            tonal_reason="Draw notes to inspect tonality & meter gravity.",
            top_candidates=(),
            pitch_class_counts=(0,) * 12,
            distinct_pcs=0,
            unused_pcs=tuple(range(12)),
            entropy=0.0,
            note_roles=(),
            declared_meter=ts,
            meter_status="empty",
            detected_grouping=ts,
            felt_meter=ts,
            meter_confidence_pct=0.0,
            meter_reason="Draw notes to analyze meter gravity.",
            suggested_meter="",
            top_meter_candidates=(),
            downbeat_pct=0.0,
            offbeat_pct=0.0,
            barline_crossings=0,
            bars=(),
            tonal_drift_bars=(),
            meter_drift_bars=(),
            hud_summary=f"◎ {norm_target} · {ts} (empty)",
        )

    parsed: list[tuple[float, float, float, int]] = [
        (_note_start(nt), _note_dur(nt), _note_vel(nt), _note_pitch(nt))
        for nt in notes
    ]

    # Per-note role relative to target_key
    roles: list[str] = []
    pc_counts = [0] * 12
    out_count = 0
    for _st, _dur, _vel, pt in parsed:
        pc = pt % 12
        pc_counts[pc] += 1
        if pc == t_root_pc:
            roles.append("tonic")
        elif pc == target_fifth and pc in target_scale:
            roles.append("dominant")
        elif pc in target_scale:
            roles.append("in_scale")
        else:
            roles.append("out_of_scale")
            out_count += 1

    distinct_pcs = sum(1 for c in pc_counts if c > 0)
    unused_pcs = tuple(p for p in range(12) if pc_counts[p] == 0)

    max_end = max(st + dur for st, dur, _, _ in parsed)
    num_bars = max(1, int(math.ceil(max(float(length_bars or 0.0), max_end / max(0.5, bpb)))))

    if len(parsed) < 2:
        p0 = PITCH_CLASS_NAMES[parsed[0][3] % 12]
        return CompassReport(
            target_key=norm_target,
            detected_key=norm_target,
            tonal_status="empty",
            tonal_confidence_pct=0.0,
            target_in_scale_pct=100.0 if out_count == 0 else 0.0,
            out_of_scale_count=out_count,
            tonal_reason=f"Only 1 note ({p0}) — add a few more notes for tonal gravity.",
            top_candidates=(),
            pitch_class_counts=tuple(pc_counts),
            distinct_pcs=distinct_pcs,
            unused_pcs=unused_pcs,
            entropy=0.0,
            note_roles=tuple(roles),
            declared_meter=ts,
            meter_status="empty",
            detected_grouping=ts,
            felt_meter=ts,
            meter_confidence_pct=0.0,
            meter_reason="Add at least 3 notes to analyze meter gravity.",
            suggested_meter="",
            top_meter_candidates=(),
            downbeat_pct=0.0,
            offbeat_pct=0.0,
            barline_crossings=0,
            bars=(),
            tonal_drift_bars=(),
            meter_drift_bars=(),
            hud_summary=f"◎ {norm_target} · {ts}",
        )

    # Weighted pitch-class gravity
    min_st = min(st for st, _, _, _ in parsed)
    max_st = max(st for st, _, _, _ in parsed)
    first_pcs = frozenset(pt % 12 for st, _, _, pt in parsed if st <= min_st + 0.06)
    final_pcs = frozenset(pt % 12 for st, _, _, pt in parsed if st >= max_st - 0.06)

    pc_weights = [0.0] * 12
    db_weights = [0.0] * 12
    for st, dur, vel, pt in parsed:
        pc = pt % 12
        w = (dur ** 0.65) * (0.55 + 0.45 * (vel / 127.0))
        in_bar = st % bpb if st >= 0.0 else 0.0
        is_db = (in_bar <= 0.09) or ((bpb - in_bar) <= 0.09)
        if is_db:
            w *= 1.45
            db_weights[pc] += w
        if st <= min_st + 0.06:
            w *= 1.30
        if st >= max_st - 0.06:
            w *= 1.80
        pc_weights[pc] += w

    total_w = sum(pc_weights)
    # Normalized Shannon entropy over 12 pitch classes (0.0 = single pitch, 1.0 = uniform 12-tone)
    entropy = 0.0
    for w in pc_weights:
        if w > 1e-12:
            p = w / total_w
            entropy -= p * math.log2(p)
    entropy = round(max(0.0, min(1.0, entropy / math.log2(12.0))), 3)

    candidates = _score_all_keys(pc_weights, first_pcs, final_pcs, db_weights)
    best = candidates[0]
    target_cand = next((c for c in candidates if c.root_pc == t_root_pc and c.mode == t_mode), best)
    target_in_pct = target_cand.in_scale_pct
    max_pc_share = max(pc_weights) / max(1e-9, total_w)

    # Classify tonality status
    is_atonal = (
        distinct_pcs >= 9
        and (best.in_scale_pct < 78.0 or (entropy >= 0.89 and max_pc_share < 0.17))
    )

    if is_atonal:
        tonal_status = "atonal"
        detected_key = "Chromatic / Atonal"
        tonal_conf = round(min(99.0, max(55.0, entropy * 100.0)), 1)
        tonal_reason = (
            f"Free chromatic / atonal field ({distinct_pcs}/12 pitch classes, entropy {entropy:.2f}) — "
            f"no single tonal center dominates."
        )
    elif target_in_pct >= 85.0 and (
        (best.root_pc == t_root_pc and best.mode == t_mode)
        or (best.score - target_cand.score <= 0.048)
    ):
        tonal_status = "on_key"
        detected_key = norm_target
        tonal_conf = round(min(99.0, max(60.0, target_cand.score * 96.0)), 1)
        if out_count == 0:
            tonal_reason = f"Solidly anchored in {norm_target} (100% in scale, tonic gravity {target_cand.tonic_share_pct:.0f}%)."
        else:
            tonal_reason = (
                f"Anchored in {norm_target} ({target_in_pct:.0f}% in scale, {out_count} chromatic color note"
                f"{'s' if out_count != 1 else ''})."
            )
    elif target_in_pct >= 85.0:
        tonal_status = "relative_drift"
        detected_key = best.key
        tonal_conf = round(min(99.0, max(58.0, best.score * 96.0)), 1)
        best_root_name = PITCH_CLASS_NAMES[best.root_pc]
        t_name = PITCH_CLASS_NAMES[t_root_pc]
        if best.root_pc in final_pcs:
            cue = f"cadence & strong beats land on {best_root_name} rather than {t_name}"
        else:
            cue = f"downbeats & durations favor {best_root_name} ({best.tonic_share_pct:.0f}%) over {t_name} ({target_cand.tonic_share_pct:.0f}%)"
        tonal_reason = f"Notes fit {norm_target}, but gravity pulls toward {best.key} ({cue})."
    else:
        tonal_status = "key_drift"
        detected_key = best.key
        tonal_conf = round(min(99.0, max(55.0, best.score * 96.0)), 1)
        tonal_reason = (
            f"{out_count} note{'s' if out_count != 1 else ''} outside {norm_target} "
            f"({target_in_pct:.0f}% in scale) — melody pulls toward {best.key} ({best.in_scale_pct:.0f}% fit)."
        )

    # Meter analysis
    m_status, m_group, m_felt, m_conf, m_reason, m_drift_bars, m_db_pct, m_ob_pct, m_ties, m_sugg, m_top_cands = _analyze_meter(
        parsed, time_sig=ts, bpb=bpb, num_bars=num_bars
    )
    m_drift_set = set(m_drift_bars)

    # Per-bar tonality breakdown
    bar_reports: list[BarCompass] = []
    tonal_drift_bars: list[int] = []
    for bi in range(num_bars):
        b0 = bi * bpb
        b1 = (bi + 1) * bpb
        b_notes = [(st, dur, vel, pt) for st, dur, vel, pt in parsed if b0 - 0.01 <= st < b1 - 0.01]
        if not b_notes:
            continue
        b_out = sum(1 for _, _, _, pt in b_notes if (pt % 12) not in target_scale)
        b_in_pct = round(((len(b_notes) - b_out) / len(b_notes)) * 100.0, 1)
        # Quick bar key guess
        b_pc_w = [0.0] * 12
        for _, dur, vel, pt in b_notes:
            b_pc_w[pt % 12] += dur * (0.6 + 0.4 * (vel / 127.0))
        b_cands = _score_all_keys(
            b_pc_w,
            frozenset((b_notes[0][3] % 12,)),
            frozenset((b_notes[-1][3] % 12,)),
            b_pc_w,
        )
        b_key = b_cands[0].key if b_cands else norm_target
        is_td = (b_out > 0 and b_in_pct < 80.0) and (not is_atonal)
        if is_td:
            tonal_drift_bars.append(bi + 1)
        bar_reports.append(
            BarCompass(
                bar_index=bi + 1,
                note_count=len(b_notes),
                in_scale_pct=b_in_pct,
                out_of_scale_count=b_out,
                bar_key=b_key,
                is_tonal_drift=is_td,
                is_meter_drift=((bi + 1) in m_drift_set),
            )
        )

    # Compact HUD summary (ASCII + verified DejaVuSans symbols only)
    if tonal_status == "atonal":
        t_hud = f"Atonal {distinct_pcs}/12"
    elif tonal_status == "on_key":
        t_hud = f"{norm_target} OK"
    elif tonal_status == "relative_drift":
        t_hud = f"→ {detected_key} (rel)"
    else:
        t_hud = f"→ {detected_key} ({out_count}≠)"

    if m_status == "drifting":
        m_hud = f"{ts} → {m_felt}!"
    elif m_status == "syncopated":
        m_hud = f"{ts} (sync)"
    elif m_status == "ambiguous":
        m_hud = f"{ts} flat"
    else:
        m_hud = m_group

    return CompassReport(
        target_key=norm_target,
        detected_key=detected_key,
        tonal_status=tonal_status,
        tonal_confidence_pct=tonal_conf,
        target_in_scale_pct=target_in_pct,
        out_of_scale_count=out_count,
        tonal_reason=tonal_reason,
        top_candidates=tuple(candidates[:4]),
        pitch_class_counts=tuple(pc_counts),
        distinct_pcs=distinct_pcs,
        unused_pcs=unused_pcs,
        entropy=entropy,
        note_roles=tuple(roles),
        declared_meter=ts,
        meter_status=m_status,
        detected_grouping=m_group,
        felt_meter=m_felt,
        meter_confidence_pct=m_conf,
        meter_reason=m_reason,
        suggested_meter=m_sugg,
        top_meter_candidates=m_top_cands,
        downbeat_pct=m_db_pct,
        offbeat_pct=m_ob_pct,
        barline_crossings=m_ties,
        bars=tuple(bar_reports),
        tonal_drift_bars=tuple(tonal_drift_bars),
        meter_drift_bars=m_drift_bars,
        hud_summary=f"◎ {t_hud}  ·  {m_hud}",
    )
