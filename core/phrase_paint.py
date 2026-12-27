"""Pure stdlib Phrase Editor Paint Brush solver (`SPEC-086`, `G06` clean).

Computes left-to-right merged brush strokes, Phrase Mask (`SPEC-037`) gap
splitting when `Lock` is active, existing-note coalescing, and compact
`pitch:start:dur` serialization for atomic 1-step-Undo `phrase.paint`.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Mapping, Sequence

from core.arrange import compute_phrase_mask_spans, phrase_mask_is_allowed

MIN_PAINT_DUR = 0.0625
_EPS = 1e-4


def _note_start(nt: Mapping[str, Any]) -> float:
    return float(nt.get("start_beat", nt.get("beat", 0.0)))


def _note_dur(nt: Mapping[str, Any]) -> float:
    return max(MIN_PAINT_DUR, float(nt.get("dur_beats", nt.get("duration_beats", nt.get("dur", 0.5)))))


def phrase_mask_allowed_intervals(
    mask_payload: Mapping[str, Any],
    pitch: int,
    start_beat: float,
    end_beat: float,
    *,
    min_dur: float = MIN_PAINT_DUR,
) -> list[tuple[float, float]]:
    """Return sorted, merged sub-intervals of `[start_beat, end_beat]` where `pitch % 12` is mask-allowed."""
    s_req = float(start_beat)
    e_req = float(end_beat)
    if e_req <= s_req + 1e-6:
        return []
    spans, total_b = compute_phrase_mask_spans(mask_payload)
    if not spans or total_b <= 0.0:
        return []

    pc = int(pitch) % 12
    k0 = int(math.floor(s_req / total_b))
    k1 = int(math.floor((e_req - 1e-6) / total_b))
    if k1 - k0 > 2048:
        k1 = k0 + 2048

    raw: list[tuple[float, float]] = []
    for k in range(k0, k1 + 1):
        off = k * total_b
        for sp in spans:
            if pc not in sp["pcs"]:
                continue
            a = max(s_req, off + float(sp["start_beat"]))
            b = min(e_req, off + float(sp["end_beat"]))
            if b > a + 1e-6:
                raw.append((a, b))

    if not raw:
        return []
    raw.sort(key=lambda iv: (iv[0], iv[1]))
    merged: list[tuple[float, float]] = []
    for a, b in raw:
        if merged and a <= merged[-1][1] + _EPS:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))

    out: list[tuple[float, float]] = []
    for a, b in merged:
        ra, rb = round(a, 4), round(b, 4)
        if rb - ra >= min_dur - 1e-6:
            out.append((ra, rb))
    return out


def sample_paint_stroke_cells(
    raw_points: Sequence[tuple[float, int]],
    cell_bounds_fn: Callable[[float], tuple[float, float]],
) -> list[tuple[int, float, float]]:
    """Convert raw `(beat, pitch)` pointer samples into ordered `(pitch, cell_start, cell_end)` cells.

    - Sweeping left-to-right interpolates all intermediate grid cells (zero gaps on fast drags).
    - Moving vertically on the same grid cell updates that cell's pitch cleanly.
    - Pulling backward rewinds trailing cells cleanly before release for exact length control.
    """
    if not raw_points:
        return []

    b0, p0 = float(raw_points[0][0]), max(0, min(127, int(raw_points[0][1])))
    s0, e0 = cell_bounds_fn(b0)
    if e0 <= s0 + 1e-6:
        return []
    cells: list[tuple[int, float, float]] = [(p0, round(s0, 4), round(e0, 4))]
    anchor_start = round(s0, 4)

    for raw_b, raw_p in raw_points[1:]:
        b_k = float(raw_b)
        p_k = max(0, min(127, int(raw_p)))
        s_k, e_k = cell_bounds_fn(b_k)
        s_k, e_k = round(s_k, 4), round(e_k, 4)
        if e_k <= s_k + 1e-6:
            continue
        prev_p, prev_s, prev_e = cells[-1]

        if s_k > prev_s + 1e-5:
            # Forward left-to-right sweep: step through every grid cell up to `s_k`
            cur_b = prev_e
            span_b = max(1e-5, s_k - prev_s)
            guard = 0
            while cur_b < s_k + 1e-5 and guard < 1024:
                guard += 1
                cs, ce = cell_bounds_fn(cur_b + 1e-4)
                cs, ce = round(cs, 4), round(ce, 4)
                if ce <= cs + 1e-6:
                    break
                if cs >= s_k - 1e-5:
                    step_p = p_k
                elif p_k == prev_p:
                    step_p = prev_p
                else:
                    t = max(0.0, min(1.0, ((cs + ce) * 0.5 - prev_s) / span_b))
                    step_p = max(0, min(127, int(round(prev_p + t * (p_k - prev_p)))))
                if abs(cs - cells[-1][1]) <= 1e-5:
                    cells[-1] = (step_p, cs, ce)
                else:
                    cells.append((step_p, cs, ce))
                if cs >= s_k - 1e-5:
                    break
                if ce <= cur_b + 1e-6:
                    break
                cur_b = ce
            if abs(cells[-1][1] - s_k) > 1e-5 and s_k > cells[-1][1] + 1e-5:
                cells.append((p_k, s_k, e_k))
        elif abs(s_k - prev_s) <= 1e-5:
            if p_k != prev_p:
                cells[-1] = (p_k, prev_s, prev_e)
        else:
            # Backward drag: rewind cleanly if within current stroke, or re-anchor if dragged past start
            if s_k < anchor_start - 1e-5:
                cells = [(p_k, s_k, e_k)]
                anchor_start = s_k
            else:
                while len(cells) > 1 and cells[-1][1] > s_k + 1e-5:
                    cells.pop()
                if abs(cells[-1][1] - s_k) <= 1e-5:
                    cells[-1] = (p_k, cells[-1][1], cells[-1][2])
    return cells


def build_paint_stroke_spans(
    segments: Sequence[tuple[int, float, float] | Mapping[str, Any]],
    *,
    mask_payload: Mapping[str, Any] | None = None,
    mask_enforced: bool = False,
    min_dur: float = MIN_PAINT_DUR,
) -> list[dict[str, Any]]:
    """Merge contiguous/overlapping left-to-right same-pitch segments, splitting on Mask+Lock gaps."""
    by_pitch: dict[int, list[tuple[float, float]]] = {}
    for item in segments:
        if isinstance(item, Mapping):
            p = int(item.get("pitch", 60))
            s = float(item.get("start_beat", 0.0))
            d = float(item.get("dur_beats", 0.0))
            e = s + d
        else:
            p = int(item[0])
            s = float(item[1])
            e = float(item[2])
        if not (0 <= p <= 127) or e <= s + 1e-6:
            continue
        by_pitch.setdefault(p, []).append((s, e))

    spans_out: list[dict[str, Any]] = []
    for pitch, ivs in sorted(by_pitch.items()):
        ivs.sort(key=lambda iv: (iv[0], iv[1]))
        merged: list[tuple[float, float]] = []
        for s, e in ivs:
            if merged and s <= merged[-1][1] + _EPS:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))

        for s, e in merged:
            if mask_payload is not None and mask_enforced:
                clipped = phrase_mask_allowed_intervals(
                    mask_payload,
                    pitch,
                    s,
                    e,
                    min_dur=min_dur,
                )
            else:
                rs, re_ = round(s, 4), round(e, 4)
                clipped = [(rs, re_)] if (re_ - rs >= min_dur - 1e-6) else []
            for a, b in clipped:
                spans_out.append({
                    "pitch": pitch,
                    "start_beat": round(a, 4),
                    "dur_beats": round(b - a, 4),
                })

    spans_out.sort(key=lambda n: (float(n["start_beat"]), int(n["pitch"])))
    return spans_out


def _mask_allows_boundary_merge(
    mask_payload: Mapping[str, Any] | None,
    mask_enforced: bool,
    pitch: int,
    ex_s: float,
    ex_e: float,
    sp_s: float,
    sp_e: float,
) -> bool:
    """Ensure an existing note touching a painted span is never bridged across a Mask+Lock boundary."""
    if mask_payload is None or not mask_enforced:
        return True
    # Overlapping strictly inside an already-allowed painted span: safe if midpoint of existing side is allowed
    if ex_s < sp_e - _EPS and ex_e > sp_s + _EPS:
        # Check if the overhanging side of the existing note is allowed right adjacent to the painted span
        if ex_s < sp_s - _EPS and not phrase_mask_is_allowed(mask_payload, max(ex_s, sp_s - 0.01), pitch):
            return False
        if ex_e > sp_e + _EPS and not phrase_mask_is_allowed(mask_payload, min(ex_e - 1e-3, sp_e + 0.01), pitch):
            return False
        return True
    # Touching on the left (`ex_e == sp_s`): existing note must be allowed just before `sp_s`
    if abs(ex_e - sp_s) <= _EPS:
        probe = max(ex_s, sp_s - min(0.01, max(1e-3, (ex_e - ex_s) * 0.5)))
        return phrase_mask_is_allowed(mask_payload, probe, pitch)
    # Touching on the right (`ex_s == sp_e`): existing note must be allowed just after `sp_e`
    if abs(ex_s - sp_e) <= _EPS:
        probe = min(ex_e - 1e-4, sp_e + min(0.01, max(1e-3, (ex_e - ex_s) * 0.5)))
        return phrase_mask_is_allowed(mask_payload, probe, pitch)
    return False


def apply_paint_spans_to_notes(
    existing_notes: Sequence[Mapping[str, Any]],
    painted_spans: Sequence[Mapping[str, Any] | tuple[int, float, float]],
    *,
    velocity: int = 96,
    merge_existing: bool = True,
    mask_payload: Mapping[str, Any] | None = None,
    mask_enforced: bool = False,
) -> tuple[list[dict[str, Any]], list[int]]:
    """Apply painted spans onto `existing_notes`, coalescing touched same-pitch notes cleanly.

    Returns `(updated_notes, affected_indices)` sorted canonically by `(start_beat, pitch)`.
    """
    vel = max(1, min(127, int(velocity)))
    clean_spans = build_paint_stroke_spans(
        painted_spans,
        mask_payload=mask_payload,
        mask_enforced=mask_enforced,
    )
    base_notes = [dict(n) for n in existing_notes]
    if not clean_spans:
        return base_notes, []

    spans_by_pitch: dict[int, list[tuple[float, float]]] = {}
    for sp in clean_spans:
        p = int(sp["pitch"])
        s = float(sp["start_beat"])
        e = round(s + float(sp["dur_beats"]), 4)
        spans_by_pitch.setdefault(p, []).append((s, e))

    existing_by_pitch: dict[int, list[dict[str, Any]]] = {}
    untouched: list[tuple[dict[str, Any], bool]] = []
    for nt in base_notes:
        p = int(nt.get("pitch", 60))
        if p in spans_by_pitch:
            existing_by_pitch.setdefault(p, []).append(nt)
        else:
            untouched.append((nt, False))

    result_tagged: list[tuple[dict[str, Any], bool]] = list(untouched)

    for pitch, sp_list in sorted(spans_by_pitch.items()):
        ex_list = existing_by_pitch.get(pitch, [])
        if not merge_existing or not ex_list:
            for nt in ex_list:
                result_tagged.append((nt, False))
            for s, e in sp_list:
                result_tagged.append((
                    {
                        "pitch": pitch,
                        "start_beat": round(s, 4),
                        "dur_beats": round(e - s, 4),
                        "velocity": vel,
                    },
                    True,
                ))
            continue

        # Merge painted spans with any existing notes on `pitch` they touch or overlap
        # (respecting Mask+Lock boundaries so disallowed regions are never bridged).
        clusters: list[dict[str, Any]] = [
            {"s": s, "e": e, "donors": []}
            for s, e in sorted(sp_list, key=lambda iv: (iv[0], iv[1]))
        ]
        remaining_ex: list[dict[str, Any]] = []
        for nt in sorted(ex_list, key=lambda n: (_note_start(n), _note_dur(n))):
            ns = _note_start(nt)
            ne = ns + _note_dur(nt)
            matched_idx: list[int] = []
            for ci, cl in enumerate(clusters):
                overlaps_or_touches = (ns <= cl["e"] + _EPS) and (ne >= cl["s"] - _EPS)
                if overlaps_or_touches and _mask_allows_boundary_merge(
                    mask_payload, mask_enforced, pitch, ns, ne, cl["s"], cl["e"]
                ):
                    matched_idx.append(ci)
            if not matched_idx:
                remaining_ex.append(nt)
                continue
            # Union all clusters bridged by this existing note
            first_i = matched_idx[0]
            s_min = min([ns] + [clusters[ci]["s"] for ci in matched_idx])
            e_max = max([ne] + [clusters[ci]["e"] for ci in matched_idx])
            donors = [nt]
            for ci in matched_idx:
                donors.extend(clusters[ci]["donors"])
            clusters[first_i] = {"s": s_min, "e": e_max, "donors": donors}
            for ci in reversed(matched_idx[1:]):
                clusters.pop(ci)

        for nt in remaining_ex:
            result_tagged.append((nt, False))
        for cl in clusters:
            rs = round(float(cl["s"]), 4)
            re_ = round(float(cl["e"]), 4)
            dur = max(MIN_PAINT_DUR, round(re_ - rs, 4))
            donors = sorted(cl["donors"], key=lambda n: _note_start(n))
            if donors and _note_start(donors[0]) <= rs + _EPS:
                merged_nt = dict(donors[0])
                merged_nt["pitch"] = pitch
                merged_nt["start_beat"] = rs
                merged_nt["dur_beats"] = dur
            else:
                merged_nt = {
                    "pitch": pitch,
                    "start_beat": rs,
                    "dur_beats": dur,
                    "velocity": vel,
                }
            result_tagged.append((merged_nt, True))

    result_tagged.sort(key=lambda pair: (round(_note_start(pair[0]), 4), int(pair[0].get("pitch", 60))))
    final_notes = [pair[0] for pair in result_tagged]
    affected_indices = [idx for idx, pair in enumerate(result_tagged) if pair[1]]
    return final_notes, affected_indices


def format_paint_spans(spans: Sequence[Mapping[str, Any]]) -> str:
    """Serialize painted spans into compact `pitch:start:dur,...` syntax."""
    parts: list[str] = []
    for sp in spans:
        p = int(sp["pitch"])
        s = round(float(sp["start_beat"]), 4)
        d = round(float(sp["dur_beats"]), 4)
        parts.append(f"{p}:{s:g}:{d:g}")
    return ",".join(parts)


def parse_paint_spans(raw: str) -> list[dict[str, Any]]:
    """Parse and fail-closed validate compact `pitch:start:dur,...` paint spans."""
    text = str(raw or "").strip()
    if not text:
        raise ValueError("Missing paint spans (expected pitch:start:dur,...)")
    out: list[dict[str, Any]] = []
    for tok in text.split(","):
        tok = tok.strip()
        if not tok:
            continue
        pieces = tok.split(":")
        if len(pieces) != 3:
            raise ValueError(f"Invalid paint span `{tok}` (expected pitch:start:dur)")
        try:
            p = int(pieces[0])
            s = float(pieces[1])
            d = float(pieces[2])
        except ValueError as exc:
            raise ValueError(f"Invalid numeric values in paint span `{tok}`") from exc
        if not (0 <= p <= 127):
            raise ValueError(f"Paint span pitch `{p}` out of MIDI range 0..127")
        if not (math.isfinite(s) and math.isfinite(d)):
            raise ValueError(f"Paint span `{tok}` must have finite beat values")
        if d < MIN_PAINT_DUR - 1e-6:
            raise ValueError(f"Paint span duration `{d}` must be >= {MIN_PAINT_DUR}")
        out.append({"pitch": p, "start_beat": round(s, 4), "dur_beats": round(d, 4)})
    if not out:
        raise ValueError("Missing paint spans (expected pitch:start:dur,...)")
    return out
