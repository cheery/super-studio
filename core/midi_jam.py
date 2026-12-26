"""Pure-stdlib MIDI Jam pause-splitting, beat-0 normalization & numbered naming (`SPEC-078` / `WRK-080`).

Zero external dependencies (`G06-core-boundary` clean).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
import re
from typing import Any, Mapping, Sequence

from core.midi_cc import simplify_cc_points
from core.notation import beats_per_bar

MIN_PAUSE_SEC = 0.3
MAX_PAUSE_SEC = 30.0
DEFAULT_PAUSE_SEC = 2.0


def _fmt_dec(val: float) -> Decimal:
    s = f"{max(0.0, float(val)):.4f}".rstrip("0").rstrip(".")
    return Decimal("0" if s in ("", "-0") else s)


def _quant_beat(beat: float, step: float | None) -> float:
    b = max(0.0, float(beat))
    if step is None or step <= 0.0:
        return round(b * 64.0) / 64.0
    return max(0.0, round(b / step) * step)


def _quant_dur(dur: float, step: float | None) -> float:
    d = max(0.0625, float(dur))
    if step is None or step <= 0.0:
        return max(0.0625, round(d * 64.0) / 64.0)
    return max(step, round(d / step) * step)


@dataclass(frozen=True)
class JamPhraseSegment:
    """One beat-0-normalized phrase segment sliced from a continuous MIDI jam recording."""

    origin_beat: float
    end_beat: float
    length_bars: float
    notes: list[dict[str, Any]]
    cc_curves: list[dict[str, Any]]


def validate_pause_sec(raw_pause: float | str) -> float:
    """Parse and validate `pause_sec` within `[MIN_PAUSE_SEC, MAX_PAUSE_SEC]` (fail-closed)."""
    val = float(raw_pause)
    if not math.isfinite(val) or val < MIN_PAUSE_SEC or val > MAX_PAUSE_SEC:
        raise ValueError(
            f"`pause_sec` must be between {MIN_PAUSE_SEC:g} and {MAX_PAUSE_SEC:g} seconds, got {raw_pause!r}"
        )
    return round(val, 3)


def split_notes_on_pauses(
    notes: Sequence[Mapping[str, Any]],
    *,
    pause_beats: float,
    time_sig: str = "4/4",
    quantize_beats: float | None = None,
    cc_streams: Sequence[Mapping[str, Any]] | None = None,
) -> list[JamPhraseSegment]:
    """Slice polyphonic MIDI notes (and optional raw CC sample streams) at silent gaps `>= pause_beats`.

    Tracks polyphonic `running_end = max(running_end, start + dur)` so sustained chords or
    overlapping hands never split prematurely. Each returned segment is shifted cleanly to beat `0`,
    optionally quantized onto the beat-0 grid, and sized tightly to `length_bars`.
    """
    if not notes:
        return []
    gap = max(0.25, float(pause_beats))
    ordered: list[dict[str, Any]] = []
    for raw in notes:
        st = max(0.0, float(raw.get("start_beat", 0.0)))
        dur = max(0.0625, float(raw.get("dur_beats", 0.25)))
        item = dict(raw)
        item["_st"] = st
        item["_dur"] = dur
        item["_end"] = st + dur
        ordered.append(item)
    ordered.sort(key=lambda n: (n["_st"], int(n.get("pitch", 60))))

    groups: list[tuple[float, float, list[dict[str, Any]]]] = []
    cur_group: list[dict[str, Any]] = [ordered[0]]
    cur_start = ordered[0]["_st"]
    running_end = ordered[0]["_end"]
    for nt in ordered[1:]:
        if nt["_st"] - running_end >= gap - 1e-6:
            groups.append((cur_start, running_end, cur_group))
            cur_group = [nt]
            cur_start = nt["_st"]
            running_end = nt["_end"]
        else:
            cur_group.append(nt)
            if nt["_end"] > running_end:
                running_end = nt["_end"]
    groups.append((cur_start, running_end, cur_group))

    bpb = max(1.0, float(beats_per_bar(time_sig or "4/4")))
    q = float(quantize_beats) if (quantize_beats is not None and float(quantize_beats) > 0.0) else None
    raw_cc = list(cc_streams or ())

    segments: list[JamPhraseSegment] = []
    for seg_start, seg_end, grp in groups:
        out_notes: list[dict[str, Any]] = []
        max_local_end = 0.25
        for nt in grp:
            rel_st = max(0.0, nt["_st"] - seg_start)
            rel_end = max(rel_st + 0.0625, nt["_end"] - seg_start)
            if q is not None:
                q_st = _quant_beat(rel_st, q)
                q_end = _quant_beat(rel_end, q)
                q_dur = max(q, q_end - q_st) if q_end > q_st else _quant_dur(rel_end - rel_st, q)
            else:
                q_st = _quant_beat(rel_st, None)
                q_dur = _quant_dur(rel_end - rel_st, None)
            max_local_end = max(max_local_end, q_st + q_dur)
            clean_nt: dict[str, Any] = {
                "start_beat": _fmt_dec(q_st),
                "dur_beats": _fmt_dec(q_dur),
                "pitch": max(0, min(127, int(nt.get("pitch", 60)))),
                "velocity": max(1, min(127, int(nt.get("velocity", 96)))),
            }
            if nt.get("shells"):
                clean_nt["shells"] = list(nt["shells"])
            out_notes.append(clean_nt)
        out_notes.sort(key=lambda n: (float(n["start_beat"]), int(n["pitch"])))

        seg_curves: list[dict[str, Any]] = []
        lo_win = seg_start - 0.5
        hi_win = seg_end + 0.5
        for st_cc in raw_cc:
            samples = st_cc.get("samples") or ()
            local_pts = [
                (max(0.0, float(b) - seg_start), float(v))
                for b, v in samples
                if lo_win <= float(b) <= hi_win
            ]
            if not local_pts:
                continue
            sb, dur_c, pts = simplify_cc_points(
                local_pts,
                min_val=float(st_cc.get("min_val", 0.0)),
                max_val=float(st_cc.get("max_val", 1.0)),
            )
            if not pts:
                continue
            max_local_end = max(max_local_end, sb + dur_c)
            seg_curves.append(
                {
                    "param": str(st_cc.get("param") or ""),
                    "unit": str(st_cc.get("unit") or ""),
                    "label": str(st_cc.get("label") or st_cc.get("param") or "CC"),
                    "start_beat": sb,
                    "duration_beats": dur_c,
                    "points": pts,
                }
            )

        bars = float(max(1, int(math.ceil((max_local_end - 1e-6) / bpb))))
        segments.append(
            JamPhraseSegment(
                origin_beat=seg_start,
                end_beat=seg_end,
                length_bars=bars,
                notes=out_notes,
                cc_curves=seg_curves,
            )
        )
    return segments


def allocate_numbered_phrase_names(
    base_name: str,
    count: int,
    existing_names: Sequence[str] = (),
) -> list[str]:
    """Allocate `count` sequential collision-free names (`"<base> 1"`, `"<base> 2"`, ...).

    Continues cleanly past any existing `"<base> <N>"` entries (case-insensitive) so repeated
    jam sessions with the same base name never duplicate or overwrite earlier takes.
    """
    n = max(0, int(count))
    if n == 0:
        return []
    clean = re.sub(r"\s+", " ", str(base_name or "").strip()) or "Idea"
    # If the user typed a trailing number like "Fraasi 1", still treat the full string cleanly unless space-only
    pat = re.compile(rf"^{re.escape(clean)}\s+(\d+)$", re.IGNORECASE)
    taken_lower = {re.sub(r"\s+", " ", str(x or "").strip()).lower() for x in existing_names if str(x or "").strip()}
    start_idx = 1
    for nm in existing_names:
        m = pat.match(re.sub(r"\s+", " ", str(nm or "").strip()))
        if m:
            start_idx = max(start_idx, int(m.group(1)) + 1)
    out: list[str] = []
    idx = start_idx
    while len(out) < n:
        cand = f"{clean} {idx}"
        if cand.lower() not in taken_lower:
            out.append(cand)
            taken_lower.add(cand.lower())
        idx += 1
    return out


def count_live_jam_segments(
    completed_notes: Sequence[Mapping[str, Any]],
    *,
    has_held_notes: bool,
    cur_beat: float,
    pause_beats: float,
) -> tuple[int, bool]:
    """Return `(segment_count, current_segment_sealed)` for live recording HUD display."""
    if not completed_notes and not has_held_notes:
        return 0, False
    if not completed_notes:
        return 1, False
    gap = max(0.25, float(pause_beats))
    ordered = sorted(
        (
            max(0.0, float(n.get("start_beat", 0.0))),
            max(0.0, float(n.get("start_beat", 0.0))) + max(0.0625, float(n.get("dur_beats", 0.25))),
        )
        for n in completed_notes
    )
    segs = 1
    running_end = ordered[0][1]
    for st, en in ordered[1:]:
        if st - running_end >= gap - 1e-6:
            segs += 1
            running_end = en
        elif en > running_end:
            running_end = en
    if has_held_notes:
        # If the newly pressed note started after a pause, count it as the next active segment
        if float(cur_beat) - running_end >= gap - 1e-6:
            return segs + 1, False
        return segs, False
    sealed = (float(cur_beat) - running_end) >= (gap - 1e-6)
    return segs, sealed
