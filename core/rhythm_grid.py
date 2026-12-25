"""Pure-Python Moldable Hierarchical Rhythm Grid (`core/rhythm_grid.py`, `SPEC-041`).

Zero third-party, UI, engine, or GPU/ML imports (`G06-core-boundary` clean).
Represents a recursive per-phrase subdivision tree stored persistently in
`phrase.metadata["rhythm_grid"]` so Piano Roll, Score Editor, and `ƒ Lab` share
one canonical rhythmic truth:
  - Arbitrary equal N-divisions (`2..12`: triplets, quintuplets, sextuplets, septuplets)
  - Multi-beat tuplets (e.g. `3` across `2` beats = quarter-note triplet `3:2`)
  - Recursive nested subdivisions (e.g. duplet inside a triplet cell, or triplet inside a beat)
  - Weighted / swing ratios (e.g. `[2, 1]` = 66.7% boogie shuffle, `[3, 3, 2]` = clave/aksak)
  - Exact tuplet-span extraction for Score Editor vector tuplet brackets (`┌─ 3 ─┐`, `┌─ 5 ─┐`, `┌─ 3:2 ─┐`)
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

MIN_DIV = 1
MAX_DIV = 12
_EPS = 1e-4


@dataclass(frozen=True)
class GridLine:
    """One vertical grid line in beat coordinates."""

    beat: float
    level: str  # "bar" | "beat" | "primary" | "nested"
    is_custom: bool = False


@dataclass(frozen=True)
class GridCell:
    """One contiguous leaf snap cell `[start, end)` in beat coordinates."""

    start: float
    end: float
    depth: int = 0
    is_tuplet: bool = False
    is_weighted: bool = False
    label: str = ""

    @property
    def dur(self) -> float:
        return max(1e-4, self.end - self.start)


@dataclass(frozen=True)
class TupletSpan:
    """A rhythmic tuplet span `[start, end)` for Score Editor engraving (`SPEC-041`)."""

    start: float
    end: float
    actual: int
    normal: int
    label: str


@dataclass(frozen=True)
class SpanBadge:
    """Visual badge metadata for the interactive Piano Roll Grid Ruler."""

    start: float
    end: float
    div: int
    ratios: tuple[float, ...] | None
    label: str
    is_default: bool = False


def _is_power_of_two(n: int) -> bool:
    return n > 0 and (n & (n - 1)) == 0


def _normalize_ratios(raw: Any, div: int) -> list[float] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace(":", ",").replace(" ", ",").split(",") if p.strip()]
        vals: list[float] = []
        for p in parts:
            vals.append(float(p))
    elif isinstance(raw, Sequence) and not isinstance(raw, (bytes, bytearray)):
        vals = [float(x) for x in raw]
    else:
        raise ValueError(f"Invalid rhythm grid ratios: {raw!r}")
    if len(vals) != div:
        raise ValueError(f"Expected {div} ratio weights, got {len(vals)}")
    if any((not math.isfinite(v)) or v <= 0.0 for v in vals):
        raise ValueError(f"All rhythm grid ratios must be strictly positive finite numbers: {vals!r}")
    # Treat nearly equal ratios as canonical equal division (`None`)
    mean_v = sum(vals) / float(len(vals))
    if all(abs(v - mean_v) / max(1e-9, mean_v) < 1e-3 for v in vals):
        return None
    return [round(v, 4) for v in vals]


def _normalize_child(raw: Mapping[str, Any], parent_div: int, depth: int = 1) -> dict[str, Any] | None:
    if depth > 4:
        return None
    idx = int(raw.get("idx", -1))
    if not (0 <= idx < parent_div):
        return None
    div = int(raw.get("div", 1))
    if not (MIN_DIV <= div <= MAX_DIV):
        raise ValueError(f"Grid subdivision must be in {MIN_DIV}..{MAX_DIV}, got {div}")
    ratios = _normalize_ratios(raw.get("ratios"), div)
    children_out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for ch in raw.get("children") or ():
        if isinstance(ch, Mapping):
            nc = _normalize_child(ch, div, depth + 1)
            if nc is not None and nc["idx"] not in seen:
                seen.add(nc["idx"])
                children_out.append(nc)
    children_out.sort(key=lambda c: c["idx"])
    if div == 1 and ratios is None and not children_out:
        return None
    out: dict[str, Any] = {"idx": idx, "div": div}
    if ratios is not None:
        out["ratios"] = ratios
    if children_out:
        out["children"] = children_out
    return out


def _normalize_span(raw: Mapping[str, Any]) -> dict[str, Any]:
    start = round(float(raw.get("start", 0.0)), 4)
    end = round(float(raw.get("end", 0.0)), 4)
    if not (math.isfinite(start) and math.isfinite(end)) or start < -16.0 - _EPS or end <= start + _EPS:
        raise ValueError(f"Invalid grid span [{start}, {end}): requires -16 <= start < end")
    start = max(-16.0, start)
    div = int(raw.get("div", 2))
    if not (MIN_DIV <= div <= MAX_DIV):
        raise ValueError(f"Grid subdivision must be in {MIN_DIV}..{MAX_DIV}, got {div}")
    ratios = _normalize_ratios(raw.get("ratios"), div)
    children_out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for ch in raw.get("children") or ():
        if isinstance(ch, Mapping):
            nc = _normalize_child(ch, div, 1)
            if nc is not None and nc["idx"] not in seen:
                seen.add(nc["idx"])
                children_out.append(nc)
    children_out.sort(key=lambda c: c["idx"])
    out: dict[str, Any] = {"start": start, "end": end, "div": div}
    if ratios is not None:
        out["ratios"] = ratios
    if children_out:
        out["children"] = children_out
    return out


def default_rhythm_grid(default_subdiv: int = 2, default_ratios: Sequence[float] | None = None) -> dict[str, Any]:
    div = max(MIN_DIV, min(MAX_DIV, int(default_subdiv)))
    ratios = _normalize_ratios(default_ratios, div) if default_ratios is not None else None
    out: dict[str, Any] = {"default_subdiv": div, "spans": []}
    if ratios is not None:
        out["default_ratios"] = ratios
    return out


def normalize_rhythm_grid(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Normalize a phrase's `metadata['rhythm_grid']` dict into canonical non-overlapping form."""
    if not raw or not isinstance(raw, Mapping):
        return default_rhythm_grid(2)
    div = int(raw.get("default_subdiv", 2))
    if not (MIN_DIV <= div <= MAX_DIV):
        raise ValueError(f"default_subdiv must be in {MIN_DIV}..{MAX_DIV}, got {div}")
    ratios = _normalize_ratios(raw.get("default_ratios"), div)
    spans_in = [ _normalize_span(sp) for sp in (raw.get("spans") or ()) if isinstance(sp, Mapping) ]
    spans_in.sort(key=lambda s: (s["start"], s["end"]))
    # Enforce strictly non-overlapping spans (later span wins if equal start; clip/drop invalid overlap)
    spans_clean: list[dict[str, Any]] = []
    for sp in spans_in:
        if spans_clean and sp["start"] < spans_clean[-1]["end"] - _EPS:
            continue
        spans_clean.append(sp)
    out: dict[str, Any] = {"default_subdiv": div, "spans": spans_clean}
    if ratios is not None:
        out["default_ratios"] = ratios
    return out


def is_default_grid(raw: Mapping[str, Any] | None) -> bool:
    if not raw or not isinstance(raw, Mapping):
        return True
    g = normalize_rhythm_grid(raw)
    return g["default_subdiv"] == 2 and g.get("default_ratios") is None and not g["spans"]


def format_span_label(start: float, end: float, div: int, ratios: Sequence[float] | None) -> str:
    """Concise human label for the Grid Ruler & Score tuplet bracket (`÷3`, `3:2`, `Sw66`, `3+3+2`)."""
    dur = max(1e-4, end - start)
    if ratios is not None and len(ratios) == 2:
        pct = int(round(100.0 * ratios[0] / (ratios[0] + ratios[1])))
        return f"Sw{pct}"
    if ratios is not None:
        if all(abs(r - round(r)) < 0.05 for r in ratios):
            return "+".join(str(int(round(r))) for r in ratios)
        return f"~{div}"
    if abs(dur - 1.0) < 0.02:
        return str(div)
    # Multi-beat or fractional beat tuplet (e.g. 3 across 2 beats -> "3:2")
    if abs(dur - round(dur)) < 0.02 and int(round(dur)) >= 2:
        return f"{div}:{int(round(dur))}"
    return str(div)


def _split_bounds(start: float, end: float, div: int, ratios: Sequence[float] | None) -> list[tuple[float, float]]:
    if div <= 1:
        return [(start, end)]
    dur = end - start
    if ratios is not None and len(ratios) == div:
        tot = sum(ratios)
        bounds: list[tuple[float, float]] = []
        acc = 0.0
        for r in ratios:
            b0 = start + dur * (acc / tot)
            acc += r
            b1 = start + dur * (acc / tot)
            bounds.append((b0, b1))
        bounds[-1] = (bounds[-1][0], end)
        return bounds
    step = dur / float(div)
    return [(start + i * step, end if i == div - 1 else start + (i + 1) * step) for i in range(div)]


def _expand_node_cells(
    start: float,
    end: float,
    div: int,
    ratios: Sequence[float] | None,
    children: Sequence[Mapping[str, Any]],
    *,
    depth: int,
    parent_tuplet: bool,
    out_cells: list[GridCell],
    out_lines: list[GridLine],
    is_custom: bool,
) -> None:
    dur = end - start
    is_tup = parent_tuplet or (not _is_power_of_two(div)) or (div > 1 and abs(dur - round(dur)) < 0.02 and int(round(dur)) >= 2 and not _is_power_of_two(int(round(dur))) or (div == 3 and abs(dur - 2.0) < 0.02))
    is_wt = ratios is not None
    lbl = format_span_label(start, end, div, ratios)
    child_by_idx = {int(c["idx"]): c for c in children}
    segs = _split_bounds(start, end, div, ratios)
    for i, (s0, s1) in enumerate(segs):
        if i > 0:
            lvl = "primary" if depth == 0 else "nested"
            out_lines.append(GridLine(beat=round(s0, 4), level=lvl, is_custom=is_custom))
        ch = child_by_idx.get(i)
        if ch is not None:
            _expand_node_cells(
                s0,
                s1,
                int(ch["div"]),
                ch.get("ratios"),
                ch.get("children") or (),
                depth=depth + 1,
                parent_tuplet=is_tup,
                out_cells=out_cells,
                out_lines=out_lines,
                is_custom=True,
            )
        else:
            out_cells.append(
                GridCell(
                    start=round(s0, 4),
                    end=round(s1, 4),
                    depth=depth,
                    is_tuplet=is_tup,
                    is_weighted=is_wt,
                    label=lbl if (is_tup or is_wt or is_custom) else "",
                )
            )


def _walk_grid(
    grid: Mapping[str, Any] | None,
    total_beats: float,
    *,
    beats_per_bar: float = 4.0,
    min_beat: float = 0.0,
) -> tuple[list[GridCell], list[GridLine]]:
    g = normalize_rhythm_grid(grid)
    min_b = min(0.0, round(float(min_beat), 4))
    tb = max(0.25, float(total_beats))
    bpb = max(0.25, float(beats_per_bar))
    def_div = int(g["default_subdiv"])
    def_rat = g.get("default_ratios")
    spans = list(g["spans"])

    cells: list[GridCell] = []
    lines: list[GridLine] = []

    # Add structural bar & beat lines first (including negative front-tail bar boundary when min_b < 0)
    if min_b < -_EPS:
        cur_neg = -bpb
        while cur_neg >= min_b - _EPS:
            lines.append(GridLine(beat=round(cur_neg, 4), level="bar", is_custom=False))
            cur_neg -= bpb
    cur_bar = 0.0
    while cur_bar <= tb + _EPS:
        lines.append(GridLine(beat=round(cur_bar, 4), level="bar", is_custom=False))
        cur_bar += bpb

    sp_idx = 0
    pos = min_b
    while pos < tb - _EPS:
        # Advance past any span ending at or before `pos`
        while sp_idx < len(spans) and spans[sp_idx]["end"] <= pos + _EPS:
            sp_idx += 1

        if sp_idx < len(spans) and spans[sp_idx]["start"] <= pos + _EPS:
            sp = spans[sp_idx]
            s_end = min(tb, float(sp["end"]))
            if abs(pos) > _EPS and abs((pos % bpb)) > _EPS:
                lines.append(GridLine(beat=round(pos, 4), level="beat", is_custom=True))
            _expand_node_cells(
                pos,
                s_end,
                int(sp["div"]),
                sp.get("ratios"),
                sp.get("children") or (),
                depth=0,
                parent_tuplet=False,
                out_cells=cells,
                out_lines=lines,
                is_custom=True,
            )
            pos = s_end
            continue

        # Default beat unit up to next integer beat (or next custom span start, or `tb`)
        next_beat = math.floor(pos + _EPS) + 1.0
        next_sp = float(spans[sp_idx]["start"]) if sp_idx < len(spans) else tb
        seg_end = min(tb, next_beat, next_sp)
        if abs(pos) > _EPS and abs((pos % bpb)) > _EPS and abs(pos - round(pos)) < _EPS:
            lines.append(GridLine(beat=round(pos, 4), level="beat", is_custom=False))

        is_full_beat = abs((seg_end - pos) - 1.0) < 0.02
        use_div = def_div if is_full_beat else max(1, int(round(def_div * (seg_end - pos))))
        use_rat = def_rat if (is_full_beat and def_rat is not None and len(def_rat) == use_div) else None
        _expand_node_cells(
            pos,
            seg_end,
            use_div,
            use_rat,
            (),
            depth=0,
            parent_tuplet=False,
            out_cells=cells,
            out_lines=lines,
            is_custom=(def_rat is not None or not _is_power_of_two(def_div)),
        )
        pos = seg_end

    # Deduplicate lines by rounded beat, keeping strongest structural level
    prio = {"bar": 4, "beat": 3, "primary": 2, "nested": 1}
    by_beat: dict[float, GridLine] = {}
    for ln in lines:
        key = round(ln.beat, 4)
        prev = by_beat.get(key)
        if prev is None or prio[ln.level] > prio[prev.level]:
            by_beat[key] = GridLine(beat=key, level=ln.level, is_custom=ln.is_custom or (prev.is_custom if prev else False))
    ordered_lines = [by_beat[k] for k in sorted(by_beat)]
    return cells, ordered_lines


def resolve_grid_cells(
    grid: Mapping[str, Any] | None,
    total_beats: float,
    *,
    beats_per_bar: float = 4.0,
    min_beat: float = 0.0,
) -> list[GridCell]:
    """Return contiguous leaf snap cells covering `[min_beat, total_beats)`."""
    cells, _ = _walk_grid(grid, total_beats, beats_per_bar=beats_per_bar, min_beat=min_beat)
    return cells


def resolve_grid_lines(
    grid: Mapping[str, Any] | None,
    total_beats: float,
    *,
    beats_per_bar: float = 4.0,
    min_beat: float = 0.0,
) -> list[GridLine]:
    """Return ordered vertical grid lines covering `[min_beat, total_beats]`."""
    _, lines = _walk_grid(grid, total_beats, beats_per_bar=beats_per_bar, min_beat=min_beat)
    return lines


def cell_at_beat(
    grid: Mapping[str, Any] | None,
    beat: float,
    *,
    total_beats: float,
    beats_per_bar: float = 4.0,
    min_beat: float = 0.0,
) -> GridCell:
    """Return the leaf `GridCell` containing `beat` (clamped cleanly to `[min_beat, total_beats)`)."""
    min_b = min(0.0, float(min_beat))
    cells = resolve_grid_cells(grid, total_beats, beats_per_bar=beats_per_bar, min_beat=min_b)
    if not cells:
        return GridCell(start=0.0, end=0.5)
    b = max(min_b, float(beat))
    for c in cells:
        if b < c.end - _EPS:
            return c
    return cells[-1]


def snap_beat_to_grid(
    grid: Mapping[str, Any] | None,
    beat: float,
    *,
    total_beats: float,
    beats_per_bar: float = 4.0,
    mode: str = "nearest",
    min_beat: float = 0.0,
) -> float:
    """Snap `beat` to the nearest (or floor) boundary of the phrase's hierarchical grid."""
    min_b = min(0.0, float(min_beat))
    cells = resolve_grid_cells(grid, total_beats, beats_per_bar=beats_per_bar, min_beat=min_b)
    if not cells:
        return max(min_b, round(float(beat), 4))
    b = max(min_b, min(float(total_beats), float(beat)))
    if mode == "floor":
        for c in cells:
            if b < c.end - _EPS:
                return round(c.start, 4)
        return round(cells[-1].start, 4)
    # Nearest boundary among all cell starts + final end
    boundaries = [c.start for c in cells] + [cells[-1].end]
    best = min(boundaries, key=lambda x: abs(x - b))
    return round(best, 4)


def _try_insert_nested_child(
    node: dict[str, Any],
    node_start: float,
    node_end: float,
    target_start: float,
    target_end: float,
    div: int,
    ratios: list[float] | None,
    depth: int = 1,
) -> bool:
    """If `[target_start, target_end)` matches or sits strictly inside one child cell, nest recursively!"""
    if depth > 4:
        return False
    segs = _split_bounds(node_start, node_end, int(node["div"]), node.get("ratios"))
    for i, (s0, s1) in enumerate(segs):
        if target_start >= s0 - _EPS and target_end <= s1 + _EPS:
            # Exact match with this child cell -> replace/set child at `idx = i`
            if abs(target_start - s0) <= 0.015 and abs(target_end - s1) <= 0.015:
                children = [dict(c) for c in (node.get("children") or ()) if int(c.get("idx", -1)) != i]
                new_ch: dict[str, Any] = {"idx": i, "div": div}
                if ratios is not None:
                    new_ch["ratios"] = ratios
                children.append(new_ch)
                children.sort(key=lambda c: c["idx"])
                node["children"] = children
                return True
            # Otherwise recurse into an existing child at `idx = i`
            for ch in node.get("children") or ():
                if int(ch.get("idx", -1)) == i:
                    if _try_insert_nested_child(ch, s0, s1, target_start, target_end, div, ratios, depth + 1):
                        return True
    return False


def set_grid_span(
    grid: Mapping[str, Any] | None,
    start: float,
    end: float,
    div: int,
    *,
    ratios: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Return a new grid with `[start, end)` subdivided into `div` parts (nesting cleanly if inside an existing span)."""
    g = normalize_rhythm_grid(grid)
    s0 = round(float(start), 4)
    s1 = round(float(end), 4)
    if s0 < -16.0 - _EPS or s1 <= s0 + _EPS:
        raise ValueError(f"Invalid grid span [{s0}, {s1})")
    s0 = max(-16.0, s0)
    d_int = int(div)
    if not (MIN_DIV <= d_int <= MAX_DIV):
        raise ValueError(f"Grid subdivision must be in {MIN_DIV}..{MAX_DIV}, got {d_int}")
    norm_rat = _normalize_ratios(ratios, d_int) if ratios is not None else None

    # Check if `[s0, s1)` sits strictly inside one existing span's cell -> recursive nested split!
    new_spans = [dict(sp) for sp in g["spans"]]
    for sp in new_spans:
        if s0 >= sp["start"] - _EPS and s1 <= sp["end"] + _EPS:
            if not (abs(s0 - sp["start"]) <= 0.015 and abs(s1 - sp["end"]) <= 0.015):
                # Deep copy children before mutating
                import copy

                sp_copy = copy.deepcopy(sp)
                if _try_insert_nested_child(sp_copy, sp["start"], sp["end"], s0, s1, d_int, norm_rat):
                    idx = new_spans.index(sp)
                    new_spans[idx] = sp_copy
                    return normalize_rhythm_grid({**g, "spans": new_spans})

    # Otherwise replace any overlapping top-level spans cleanly
    kept = [sp for sp in new_spans if sp["end"] <= s0 + _EPS or sp["start"] >= s1 - _EPS]
    entry: dict[str, Any] = {"start": s0, "end": s1, "div": d_int}
    if norm_rat is not None:
        entry["ratios"] = norm_rat
    kept.append(entry)
    return normalize_rhythm_grid({**g, "spans": kept})


def clear_grid_span(
    grid: Mapping[str, Any] | None,
    start: float,
    end: float,
) -> dict[str, Any]:
    """Remove any custom grid spans overlapping `[start, end)`."""
    g = normalize_rhythm_grid(grid)
    s0 = max(-16.0, float(start))
    s1 = float(end)
    kept = [sp for sp in g["spans"] if sp["end"] <= s0 + _EPS or sp["start"] >= s1 - _EPS]
    return normalize_rhythm_grid({**g, "spans": kept})


def list_ruler_badges(
    grid: Mapping[str, Any] | None,
    total_beats: float,
    *,
    min_beat: float = 0.0,
) -> list[SpanBadge]:
    """Return custom span badges for the interactive Piano Roll Grid Ruler across `[min_beat, total_beats)`."""
    g = normalize_rhythm_grid(grid)
    min_b = min(0.0, float(min_beat))
    tb = max(0.25, float(total_beats))
    out: list[SpanBadge] = []
    for sp in g["spans"]:
        if sp["start"] >= tb - _EPS or sp["end"] <= min_b + _EPS:
            continue
        s0 = max(min_b, float(sp["start"]))
        s1 = min(tb, float(sp["end"]))
        rat = tuple(float(r) for r in sp["ratios"]) if sp.get("ratios") else None
        lbl = format_span_label(s0, s1, int(sp["div"]), rat)
        out.append(SpanBadge(start=s0, end=s1, div=int(sp["div"]), ratios=rat, label=lbl, is_default=False))
    return out


def extract_tuplet_spans(
    grid: Mapping[str, Any] | None,
    total_beats: float,
    *,
    beats_per_bar: float = 4.0,
) -> list[TupletSpan]:
    """Extract Score Editor tuplet brackets (`3`, `5`, `6`, `7`, `3:2`, etc.) from a phrase's rhythm grid."""
    g = normalize_rhythm_grid(grid)
    tb = max(0.25, float(total_beats))
    def_div = int(g["default_subdiv"])
    def_rat = g.get("default_ratios")
    spans = list(g["spans"])
    out: list[TupletSpan] = []

    def _maybe_add(s0: float, s1: float, div: int, ratios: Sequence[float] | None) -> None:
        if ratios is not None:
            return  # Swing/weighted ratios are groove feel, not equal-tuplet brackets
        dur = s1 - s0
        if div <= 1:
            return
        # Non-power-of-two equal split (3, 5, 6, 7, 9, 10, 11, 12) OR multi-beat tuplet like 3 across 2 beats
        is_multi_tuplet = abs(dur - round(dur)) < 0.02 and int(round(dur)) >= 2 and (not _is_power_of_two(div) or not _is_power_of_two(int(round(dur))))
        if (not _is_power_of_two(div)) or is_multi_tuplet:
            if abs(dur - 1.0) < 0.02:
                # Standard single-beat tuplet: 3:2, 5:4, 6:4, 7:4
                normal = 1
                while normal * 2 < div:
                    normal *= 2
                lbl = str(div)
            elif abs(dur - round(dur)) < 0.02 and int(round(dur)) >= 2:
                normal = int(round(dur))
                lbl = f"{div}:{normal}"
            else:
                normal = max(1, int(round(dur * 2)))
                lbl = str(div)
            out.append(TupletSpan(start=round(s0, 4), end=round(s1, 4), actual=div, normal=normal, label=lbl))

    # Explicit custom spans
    covered: list[tuple[float, float]] = []
    for sp in spans:
        if sp["start"] >= tb - _EPS:
            continue
        s0, s1 = float(sp["start"]), min(tb, float(sp["end"]))
        covered.append((s0, s1))
        _maybe_add(s0, s1, int(sp["div"]), sp.get("ratios"))

    # Default phrase-wide triplet/quintuplet beats not covered by a custom span
    if def_rat is None and not _is_power_of_two(def_div):
        b = 0.0
        while b < tb - _EPS:
            b1 = min(tb, b + 1.0)
            if not any(c0 <= b + _EPS and c1 >= b1 - _EPS for c0, c1 in covered):
                _maybe_add(b, b1, def_div, None)
            b += 1.0

    out.sort(key=lambda t: (t.start, t.end))
    return out
