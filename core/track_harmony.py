"""Pure-Python Full-Track Chord Lane & Harmony Mask Engine (`core/track_harmony.py`, `SPEC-088`).

Zero third-party, UI, engine, or GPU/ML imports (`G06-core-boundary` clean).
Powers:
  1. Dedicated pinned & collapsible top Chord Lane (`role="chords"` / `lane_id="lane_chords"`)
  2. Inline detected chord labels on Track Timeline clips & collapsed Chord Ribbon
  3. Song-wide Track Roll Harmony Strip, 5-color Tone-Role shading, and `Lock`/`Free` enforcement
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
from typing import Any, Mapping, Sequence

from .graph import Derivation, Node, ProvenanceGraph
from .harmony import identify_chord_pitches, infer_chord_root_pc
from .notation import beats_per_bar, resolve_key_at_bar
from .procedural import (
    _prefer_flats_for_key,
    compute_phrase_mask_spans,
)

VALID_TRACK_LANE_ROLES: frozenset[str] = frozenset({"chords"})
TRACK_CONTEXT_MASK_ID: str = "__track_context__"


@dataclass(frozen=True)
class TrackChordSpan:
    """Single contiguous harmonic span on a Track's timeline (`SPEC-088`)."""

    start_beat: float
    end_beat: float
    pitches: frozenset[int]
    pcs: frozenset[int]
    root_pc: int | None
    chord_symbol: str
    key_str: str
    clip_id: str = ""
    phrase_id: str = ""


def is_chord_lane(lane: Mapping[str, Any] | None) -> bool:
    """Return True if a Track lane entry is a dedicated Chord Lane (`SPEC-088`)."""
    if not isinstance(lane, Mapping):
        return False
    role = str(lane.get("role") or "").strip().lower()
    if role == "chords":
        return True
    lid = str(lane.get("lane_id") or "").strip().lower()
    if lid == "lane_chords":
        return True
    dch = str(lane.get("default_channel") or "").strip().lower()
    return dch == "chords"


def find_chord_lane(track: Node | None) -> dict[str, Any] | None:
    """Return the first Chord Lane dict on `track`, or `None` if absent."""
    if track is None or track.kind != "track":
        return None
    for ln in track.payload.get("lanes") or ():
        if is_chord_lane(ln):
            return dict(ln)
    return None


def chord_lane_ids(track: Node | None) -> frozenset[str]:
    """Return the set of `lane_id`s on `track` that are Chord Lanes."""
    if track is None or track.kind != "track":
        return frozenset()
    return frozenset(
        str(ln.get("lane_id") or "")
        for ln in (track.payload.get("lanes") or ())
        if is_chord_lane(ln) and str(ln.get("lane_id") or "")
    )


def _pc_note_name(pc: int, key_str: str) -> str:
    names = (
        ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
        if _prefer_flats_for_key(key_str)
        else ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
    )
    return names[int(pc) % 12]


def _resolve_phrase_base_key(phrase: Node, default_key: str) -> str:
    orig = phrase.origin
    if isinstance(orig, Derivation):
        ko = str(orig.params.get("key_override") or "").strip()
        if ko:
            return ko
    return str(default_key or "C major").strip() or "C major"


def _resolve_phrase_key_at_beat(phrase: Node, local_beat: float, default_key: str) -> str:
    base_key = _resolve_phrase_base_key(phrase, default_key)
    kcs = phrase.payload.get("key_changes") or ()
    if not kcs:
        return base_key
    bpb = max(0.25, beats_per_bar(str(phrase.payload.get("time_sig") or "4/4")))
    bar_idx_0 = max(0, int(math.floor((max(0.0, float(local_beat)) + 1e-4) / bpb)))
    try:
        return resolve_key_at_bar(bar_idx_0, base_key, kcs)
    except Exception:
        return base_key


def _symbol_and_root_for_pitches(
    pitches: Sequence[int],
    *,
    key_str: str,
) -> tuple[str, int | None]:
    clean = sorted({int(p) for p in pitches if 0 <= int(p) <= 127})
    if not clean:
        return "", None
    ident = identify_chord_pitches(clean, key=key_str)
    if ident is not None:
        return ident.symbol, ident.root_pc
    rpc = infer_chord_root_pc(clean)
    if rpc is None:
        rpc = clean[0] % 12
    return _pc_note_name(rpc, key_str), rpc


def extract_clip_chord_labels(
    phrase: Node,
    *,
    default_key: str = "C major",
) -> list[tuple[float, float, str]]:
    """Return `[(local_start_beat, local_end_beat, chord_symbol), ...]` for a harmony phrase clip."""
    if phrase.kind != "phrase":
        return []
    m_spans, _m_total = compute_phrase_mask_spans(phrase.payload)
    if not m_spans:
        return []
    out: list[tuple[float, float, str]] = []
    for sp in m_spans:
        sb = float(sp["start_beat"])
        eb = float(sp["end_beat"])
        if eb <= sb + 1e-4:
            continue
        k_str = _resolve_phrase_key_at_beat(phrase, sb, default_key)
        sym, _rpc = _symbol_and_root_for_pitches(sorted(sp.get("pitches") or ()), key_str=k_str)
        if not sym:
            continue
        if out and abs(out[-1][1] - sb) <= 1e-3 and out[-1][2] == sym:
            out[-1] = (out[-1][0], eb, sym)
        else:
            out.append((round(sb, 4), round(eb, 4), sym))
    return out


def _resolve_clip_phrase(graph: ProvenanceGraph, src: Node) -> Node | None:
    if src.kind == "phrase":
        return src
    if src.kind == "realization" and isinstance(src.origin, Derivation):
        p_in = src.origin.inputs.get("phrase", ())
        if p_in:
            pid = str(p_in[0])
            if pid in graph and graph.get(pid).kind == "phrase":
                return graph.get(pid)
    return None


def _clip_musical_span_beats(phrase: Node) -> float:
    bpb = max(0.25, beats_per_bar(str(phrase.payload.get("time_sig") or "4/4")))
    bars = float(Decimal(str(phrase.payload.get("length_bars", "4"))))
    dur = max(bpb * 0.25, bars * bpb)
    for nt in phrase.payload.get("notes") or ():
        if isinstance(nt, Mapping):
            sb = float(Decimal(str(nt.get("start_beat", "0"))))
            db = float(Decimal(str(nt.get("dur_beats", nt.get("duration_beats", "0.5")))))
            if sb + db > dur:
                dur = math.ceil((sb + db) / bpb) * bpb
    return dur


def extract_track_harmony_spans(
    graph: ProvenanceGraph,
    track_id: str,
    *,
    source_lane_id: str = "",
    default_key: str = "C major",
    bpm: float = 120.0,
) -> list[TrackChordSpan]:
    """Extract sorted, non-overlapping full-track `TrackChordSpan`s from the Chord Lane or a chosen lane (`SPEC-088`)."""
    del bpm  # reserved for future time-trimmed realization spans
    if track_id not in graph:
        return []
    tr = graph.get(track_id)
    if tr.kind != "track":
        return []

    target_lid = str(source_lane_id or "").strip()
    if not target_lid:
        cln = find_chord_lane(tr)
        if cln is None:
            return []
        target_lid = str(cln.get("lane_id") or "")
    if not target_lid:
        return []

    raw_segs: list[tuple[float, float, frozenset[int], str, str, str]] = []

    def _collect_from_track(cur_tr: Node, beat_off: float, filter_lid: str | None, visiting: set[str]) -> None:
        if cur_tr.id in visiting:
            return
        vis = visiting | {cur_tr.id}
        for cl in cur_tr.payload.get("clips") or ():
            if not isinstance(cl, Mapping):
                continue
            if filter_lid is not None and str(cl.get("lane_id") or "") != filter_lid:
                continue
            src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            if not src_id or src_id not in graph:
                continue
            src = graph.get(src_id)
            cl_start = beat_off + float(Decimal(str(cl.get("start_beat", "0")))) + float(
                Decimal(str(cl.get("offset_beats", "0") or "0"))
            )
            if src.kind == "track":
                _collect_from_track(src, cl_start, None, vis)
                continue
            pnode = _resolve_clip_phrase(graph, src)
            if pnode is None:
                continue
            m_spans, _m_tot = compute_phrase_mask_spans(pnode.payload)
            if not m_spans:
                continue
            max_dur = _clip_musical_span_beats(pnode)
            cid = str(cl.get("clip_id") or "")
            for sp in m_spans:
                ls = float(sp["start_beat"])
                le = min(max_dur, float(sp["end_beat"]))
                if le <= ls + 1e-4:
                    continue
                abs_s = max(0.0, round(cl_start + ls, 4))
                abs_e = round(cl_start + le, 4)
                if abs_e <= abs_s + 1e-4:
                    continue
                pitches = frozenset(int(p) for p in (sp.get("pitches") or ()))
                if not pitches:
                    continue
                k_str = _resolve_phrase_key_at_beat(pnode, ls, default_key)
                raw_segs.append((abs_s, abs_e, pitches, k_str, cid, pnode.id))

    _collect_from_track(tr, 0.0, target_lid, set())
    if not raw_segs:
        return []

    bounds = sorted({pt for s, e, *_ in raw_segs for pt in (s, e)})
    out: list[TrackChordSpan] = []
    for i in range(len(bounds) - 1):
        b0, b1 = bounds[i], bounds[i + 1]
        if b1 - b0 <= 1e-4:
            continue
        mid = 0.5 * (b0 + b1)
        pitches_acc: set[int] = set()
        span_key = str(default_key or "C major")
        span_cid = ""
        span_pid = ""
        for rs, re_, rp, rk, rcid, rpid in raw_segs:
            if rs - 1e-4 <= mid < re_ - 1e-4:
                pitches_acc.update(rp)
                span_key = rk
                span_cid = rcid
                span_pid = rpid
        if not pitches_acc:
            continue
        pcs = frozenset(p % 12 for p in pitches_acc)
        sym, rpc = _symbol_and_root_for_pitches(sorted(pitches_acc), key_str=span_key)
        p_frozen = frozenset(pitches_acc)
        if (
            out
            and abs(out[-1].end_beat - b0) <= 1e-3
            and out[-1].pcs == pcs
            and out[-1].key_str == span_key
            and out[-1].chord_symbol == sym
        ):
            prev = out[-1]
            out[-1] = TrackChordSpan(
                start_beat=prev.start_beat,
                end_beat=round(b1, 4),
                pitches=prev.pitches | p_frozen,
                pcs=prev.pcs,
                root_pc=prev.root_pc,
                chord_symbol=prev.chord_symbol,
                key_str=prev.key_str,
                clip_id=prev.clip_id,
                phrase_id=prev.phrase_id,
            )
        else:
            out.append(
                TrackChordSpan(
                    start_beat=round(b0, 4),
                    end_beat=round(b1, 4),
                    pitches=p_frozen,
                    pcs=pcs,
                    root_pc=rpc,
                    chord_symbol=sym,
                    key_str=span_key,
                    clip_id=span_cid,
                    phrase_id=span_pid,
                )
            )
    return out


def resolve_track_harmony_at_beat(
    spans: Sequence[TrackChordSpan],
    beat: float,
) -> TrackChordSpan | None:
    """Return the active `TrackChordSpan` covering `beat`, or `None` in unannotated gaps."""
    t = float(beat)
    for sp in spans:
        if sp.start_beat - 1e-4 <= t < sp.end_beat - 1e-4:
            return sp
    return None


def track_harmony_is_allowed(
    spans: Sequence[TrackChordSpan],
    beat: float,
    pitch: int,
) -> bool:
    """Return True if `pitch` is allowed at `beat` under full-track harmony `Lock` (`SPEC-088`).

    Empty gaps outside all chord spans remain freely editable so partial chord tracks never deadlock.
    """
    if not spans:
        return True
    sp = resolve_track_harmony_at_beat(spans, beat)
    if sp is None:
        return True
    return (int(pitch) % 12) in sp.pcs


def track_harmony_max_dur(
    spans: Sequence[TrackChordSpan],
    beat: float,
    pitch: int,
    desired_dur: float,
) -> float:
    """Clamp `desired_dur` cleanly before the first subsequent chord span forbidding `pitch % 12`."""
    d_want = max(0.125, float(desired_dur))
    if not spans:
        return d_want
    t0 = float(beat)
    t_end = t0 + d_want
    pc = int(pitch) % 12
    for sp in spans:
        if sp.end_beat <= t0 + 1e-4:
            continue
        if sp.start_beat >= t_end - 1e-4:
            break
        if pc not in sp.pcs:
            if sp.start_beat <= t0 + 1e-4:
                return 0.0
            return max(0.25, round(sp.start_beat - t0, 4))
    return d_want


def track_harmony_nearest_pitch(
    spans: Sequence[TrackChordSpan],
    beat: float,
    pitch: int,
    *,
    lo: int = 24,
    hi: int = 108,
) -> int:
    """Snap `pitch` to the nearest allowed chord pitch at `beat` (or unchanged if in gap)."""
    p_int = max(lo, min(hi, int(pitch)))
    sp = resolve_track_harmony_at_beat(spans, beat)
    if sp is None or (p_int % 12) in sp.pcs:
        return p_int
    best_p = p_int
    best_d = 999
    for cand in range(lo, hi + 1):
        if (cand % 12) in sp.pcs:
            d = abs(cand - p_int)
            if d < best_d:
                best_d = d
                best_p = cand
    return best_p


def build_track_context_mask_payload(
    spans: Sequence[TrackChordSpan],
    *,
    start_beat: float = 0.0,
    length_bars: float = 4.0,
    time_sig: str = "4/4",
    default_key: str = "C major",
) -> dict[str, Any]:
    """Slice Track-wide `TrackChordSpan`s onto `[start_beat, start_beat + dur)` as a Phrase Mask payload (`SPEC-088`)."""
    bpb = max(0.25, beats_per_bar(time_sig))
    bars_f = max(0.25, float(length_bars))
    win_start = max(0.0, float(start_beat))
    win_dur = bars_f * bpb
    win_end = win_start + win_dur

    notes: list[dict[str, Any]] = []
    key_changes: list[dict[str, Any]] = []
    seen_kc_bars: set[int] = set()
    prev_k = ""

    for sp in spans:
        if sp.end_beat <= win_start + 1e-4 or sp.start_beat >= win_end - 1e-4:
            continue
        rel_s = max(0.0, round(sp.start_beat - win_start, 4))
        rel_e = min(win_dur, round(sp.end_beat - win_start, 4))
        dur_b = round(rel_e - rel_s, 4)
        if dur_b <= 1e-4:
            continue
        pitches = sorted(sp.pitches) if sp.pitches else sorted(48 + pc for pc in sp.pcs)
        for p in pitches:
            notes.append({
                "start_beat": str(rel_s),
                "dur_beats": str(dur_b),
                "pitch": int(p),
                "velocity": 80,
            })
        sp_k = str(sp.key_str or default_key or "C major").strip()
        if sp_k and sp_k != prev_k:
            bar_1 = max(1, int(math.floor((rel_s + 1e-4) / bpb)) + 1)
            if bar_1 not in seen_kc_bars:
                key_changes.append({"bar": bar_1, "key": sp_k})
                seen_kc_bars.add(bar_1)
            prev_k = sp_k

    payload: dict[str, Any] = {
        "name": "♫ Context",
        "time_sig": str(time_sig or "4/4"),
        "length_bars": str(bars_f),
        "notes": notes,
    }
    if key_changes:
        payload["key_changes"] = key_changes
    return payload


def build_track_context_mask_for_phrase(
    graph: ProvenanceGraph,
    phrase: Node,
    *,
    track_id: str = "",
    occurrence_beat: float | None = None,
    default_key: str = "C major",
    bpm: float = 120.0,
) -> dict[str, Any] | None:
    """Resolve `phrase`'s active Revolver Track `♫ Chords` lane slice as a Phrase Mask payload (`SPEC-088`)."""
    tr: Node | None = None
    if track_id and track_id in graph and graph.get(track_id).kind == "track":
        tr = graph.get(track_id)
    else:
        for cand in graph.nodes(kind="track"):
            if find_chord_lane(cand) is not None:
                tr = cand
                break
    if tr is None:
        return None
    spans = extract_track_harmony_spans(graph, tr.id, default_key=default_key, bpm=bpm)
    if not spans:
        return None
    start_b = float(occurrence_beat) if occurrence_beat is not None else 0.0
    if occurrence_beat is None:
        # Check if `phrase` appears on `tr` directly (draft clip) or via realization
        for cl in tr.payload.get("clips") or ():
            sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            if sid == phrase.id:
                start_b = float(Decimal(str(cl.get("start_beat", "0"))))
                break
            if sid in graph and graph.get(sid).kind == "realization":
                pn = _resolve_clip_phrase(graph, graph.get(sid))
                if pn is not None and pn.id == phrase.id:
                    start_b = float(Decimal(str(cl.get("start_beat", "0"))))
                    break
    ts = str(phrase.payload.get("time_sig") or "4/4")
    bars_f = float(Decimal(str(phrase.payload.get("length_bars", "4"))))
    return build_track_context_mask_payload(
        spans, start_beat=start_b, length_bars=bars_f, time_sig=ts, default_key=default_key
    )


def reorder_track_lanes_preserving_chords(
    lanes: Sequence[Mapping[str, Any]],
    lane_id: str,
    *,
    index: int | None = None,
    direction: str = "",
) -> tuple[list[dict[str, Any]], int, bool, str]:
    """Reorder normal scrollable lanes while keeping pinned Chord Lane(s) at index 0 (`BUG-108`).

    Returns `(new_lanes, target_scroll_idx, changed, moved_label)`.
    - `index` and `direction` (`up`|`down`) operate strictly in scrollable-lane coordinates
      (identical to full-list coordinates whenever no Chord Lane is present).
    - Moving a Chord Lane itself is a clean no-op so it stays pinned at the top.
    """
    all_lanes = [dict(ln) for ln in lanes]
    target = next((ln for ln in all_lanes if str(ln.get("lane_id") or "") == lane_id), None)
    if target is None:
        raise LookupError(f"Lane `{lane_id}` not found")
    if is_chord_lane(target):
        return all_lanes, 0, False, str(target.get("label") or lane_id)
    chord_lanes = [ln for ln in all_lanes if is_chord_lane(ln)]
    normal_lanes = [ln for ln in all_lanes if not is_chord_lane(ln)]
    cur_idx = next(i for i, ln in enumerate(normal_lanes) if str(ln.get("lane_id") or "") == lane_id)
    if index is not None:
        new_idx = max(0, min(len(normal_lanes) - 1, int(index)))
    else:
        d = str(direction or "").strip().lower()
        if d in ("up", "-1", "left"):
            new_idx = max(0, cur_idx - 1)
        elif d in ("down", "1", "+1", "right"):
            new_idx = min(len(normal_lanes) - 1, cur_idx + 1)
        else:
            raise ValueError("Specify dir=up|down or index=<int>")
    reordered = list(normal_lanes)
    item = reordered.pop(cur_idx)
    reordered.insert(new_idx, item)
    new_lanes = chord_lanes + reordered
    changed = [str(ln.get("lane_id") or "") for ln in new_lanes] != [str(ln.get("lane_id") or "") for ln in all_lanes]
    return new_lanes, new_idx, changed, str(item.get("label") or lane_id)
