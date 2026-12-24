"""Pure stdlib Revolver Track-Context resolver & multi-lane stave projector (`SPEC-063` / `WRK-070`).

Zero imports from `ui/`, `engine/`, `numpy`, or `torch` (`G06-core-boundary` clean).
Resolves every musical phrase occurrence on a `track` (across direct draft `(phrase, voice)` clips,
rendered `realization` clips, and recursively nested sub-tracks) so both the Phrase Editor and
Track `Timeline | Roll | Sheet` views share one canonical source of truth.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
from typing import Any, Mapping

from .graph import Derivation, Node, ProvenanceGraph
from .notation import beats_per_bar


@dataclass(frozen=True)
class TrackPhraseEvent:
    """Single musical clip occurrence resolved onto the root Track's beat grid."""

    clip_id: str
    track_id: str          # immediate owning track node ID
    lane_id: str           # lane ID on the immediate owning track
    channel: str           # normalized mixer channel key
    start_beat: float      # absolute start beat on the root Track
    dur_beats: float       # musical duration in beats on the root Track
    phrase_id: str         # canonical phrase node ID ("" for audio-only mic/WAV clips)
    voice_id: str          # canonical voice node ID ("" if none)
    realization_id: str    # canonical realization node ID ("" for draft clips)
    is_draft: bool         # True when clip source is directly a `phrase` node
    is_stale: bool         # True when rendered realization is currently STALE
    label: str             # human-readable instrument/phrase label
    muted: bool = False    # True if suppressed by lane mute/solo


@dataclass(frozen=True)
class TrackSiblingGhost:
    """A sibling phrase/clip overlapping a focal phrase occurrence on the Revolver Track."""

    event: TrackPhraseEvent
    rel_start_beat: float  # `event.start_beat - occurrence.start_beat`


@dataclass(frozen=True)
class PhraseTrackContext:
    """One occurrence of `phrase_id` on `track_id`, together with all overlapping sibling lanes."""

    track_id: str
    occurrence: TrackPhraseEvent
    bar_1based: int
    track_bpb: float
    siblings: tuple[TrackSiblingGhost, ...]


@dataclass(frozen=True)
class ProjectedTrackStaff:
    """A logical instrument lane projected from a `track` for Track Roll, Sheet, and MusicXML/PDF export."""

    staff_id: str
    label: str
    channel: str
    voice_id: str
    clef: str              # "treble" | "bass"
    events: tuple[TrackPhraseEvent, ...]
    muted: bool = False


def _node_disp(node: Node | None) -> str:
    if node is None:
        return ""
    p = node.payload if isinstance(node.payload, Mapping) else {}
    return str(node.name or p.get("name") or p.get("title") or node.label or node.id).strip()


def _norm_ch(raw: str) -> str:
    s = str(raw or "").strip().lower().replace(" ", "_")
    return s or "main"


def _phrase_dur_beats(phrase: Node) -> float:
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


def _resolve_realization_phrase_voice(graph: ProvenanceGraph, rn: Node) -> tuple[str, str]:
    """Extract upstream `(phrase_id, voice_id)` from a `realization` node's derivation origin."""
    orig = rn.origin
    if not isinstance(orig, Derivation):
        return "", ""
    p_in = orig.inputs.get("phrase", ())
    v_in = orig.inputs.get("voice", ())
    pid = str(p_in[0]) if (p_in and str(p_in[0]) in graph and graph.get(str(p_in[0])).kind == "phrase") else ""
    vid = str(v_in[0]) if (v_in and str(v_in[0]) in graph and graph.get(str(v_in[0])).kind == "voice") else ""
    return pid, vid


def extract_track_phrase_events(
    graph: ProvenanceGraph,
    track_id: str,
    *,
    bpm: float = 120.0,
    include_muted: bool = False,
    lane_overrides: Mapping[str, Mapping[str, tuple[bool, bool]]] | None = None,
) -> list[TrackPhraseEvent]:
    """Recursively flatten `track_id` into ordered `TrackPhraseEvent`s (drafts, rendered takes, nested tracks)."""
    if track_id not in graph:
        return []
    root = graph.get(track_id)
    if root.kind != "track":
        return []

    eff_bpm = max(30.0, float(bpm))
    events: list[TrackPhraseEvent] = []

    def _walk(tr: Node, beat_off: float, ch_override: str, visiting: set[str]) -> None:
        if tr.id in visiting:
            return
        vis = visiting | {tr.id}
        ov_for_tr = (lane_overrides or {}).get(tr.id) or {}
        lane_ms: dict[str, tuple[bool, bool]] = {}
        lane_def_ch: dict[str, str] = {}
        for ln in tr.payload.get("lanes") or ():
            lid = str(ln.get("lane_id") or "")
            lane_def_ch[lid] = str(ln.get("default_channel") or "").strip()
            if lid in ov_for_tr:
                m_f, s_f = ov_for_tr[lid]
                lane_ms[lid] = (bool(m_f), bool(s_f))
            else:
                lane_ms[lid] = (bool(ln.get("mute", False)), bool(ln.get("solo", False)))
        any_solo = any(s for _m, s in lane_ms.values())

        for cl in tr.payload.get("clips") or ():
            clid = str(cl.get("lane_id") or "")
            is_muted = False
            if clid in lane_ms:
                l_mut, l_sol = lane_ms[clid]
                if l_mut or (any_solo and not l_sol):
                    is_muted = True
            if is_muted and not include_muted:
                continue

            src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            if not src_id or src_id not in graph:
                continue
            src = graph.get(src_id)
            abs_b = beat_off + float(Decimal(str(cl.get("start_beat", "0"))))
            raw_ch = ch_override or str(cl.get("channel") or "").strip() or lane_def_ch.get(clid, "")
            ch_key = _norm_ch(raw_ch or str(tr.payload.get("name") or "main"))

            if src.kind == "track":
                _walk(src, abs_b, ch_override or str(cl.get("channel") or "").strip(), vis)
            elif src.kind == "phrase":
                vid = str(cl.get("voice_node_id") or "").strip()
                vnode = graph.get(vid) if (vid and vid in graph and graph.get(vid).kind == "voice") else None
                dur_b = _phrase_dur_beats(src)
                lbl = str(cl.get("label") or "").strip() or (
                    f"{_node_disp(vnode)} ({_node_disp(src)})" if vnode is not None else _node_disp(src)
                )
                events.append(
                    TrackPhraseEvent(
                        clip_id=str(cl.get("clip_id") or ""),
                        track_id=tr.id,
                        lane_id=clid,
                        channel=ch_key,
                        start_beat=round(abs_b, 4),
                        dur_beats=round(dur_b, 4),
                        phrase_id=src.id,
                        voice_id=vnode.id if vnode is not None else "",
                        realization_id="",
                        is_draft=True,
                        is_stale=False,
                        label=lbl,
                        muted=is_muted,
                    )
                )
            elif src.kind == "realization":
                pid, vid = _resolve_realization_phrase_voice(graph, src)
                if pid and pid in graph:
                    dur_b = _phrase_dur_beats(graph.get(pid))
                else:
                    dur_s = float(
                        Decimal(str(src.payload.get("core_duration_sec") or src.payload.get("duration_sec") or "0"))
                    )
                    dur_b = max(1.0, dur_s * eff_bpm / 60.0) if dur_s > 0.0 else 4.0
                vnode = graph.get(vid) if (vid and vid in graph) else None
                pnode = graph.get(pid) if (pid and pid in graph) else None
                lbl = (
                    str(cl.get("label") or "").strip()
                    or (_node_disp(vnode) if vnode is not None else "")
                    or _node_disp(pnode)
                    or _node_disp(src)
                )
                events.append(
                    TrackPhraseEvent(
                        clip_id=str(cl.get("clip_id") or ""),
                        track_id=tr.id,
                        lane_id=clid,
                        channel=ch_key,
                        start_beat=round(abs_b, 4),
                        dur_beats=round(dur_b, 4),
                        phrase_id=pid,
                        voice_id=vid,
                        realization_id=src.id,
                        is_draft=False,
                        is_stale=graph.is_stale(src.id),
                        label=lbl,
                        muted=is_muted,
                    )
                )

    _walk(root, 0.0, "", set())
    events.sort(key=lambda e: (e.start_beat, e.channel, e.clip_id))
    return events


def find_phrase_contexts_in_track(
    graph: ProvenanceGraph,
    track_id: str,
    phrase_id: str,
    *,
    bpm: float = 120.0,
    lane_overrides: Mapping[str, Mapping[str, tuple[bool, bool]]] | None = None,
) -> list[PhraseTrackContext]:
    """Return all beat occurrences of `phrase_id` inside `track_id`, with overlapping sibling lane ghosts."""
    if track_id not in graph or phrase_id not in graph:
        return []
    tr = graph.get(track_id)
    if tr.kind != "track":
        return []
    tr_bpb = max(0.25, beats_per_bar(str(tr.payload.get("time_sig") or "4/4")))
    events = extract_track_phrase_events(graph, track_id, bpm=bpm, include_muted=False, lane_overrides=lane_overrides)
    matches = [ev for ev in events if ev.phrase_id == phrase_id]
    if not matches:
        return []

    out: list[PhraseTrackContext] = []
    seen_starts: set[float] = set()
    for occ in matches:
        s_key = round(occ.start_beat, 3)
        if s_key in seen_starts:
            continue
        seen_starts.add(s_key)
        o_start = occ.start_beat
        o_end = occ.start_beat + max(0.25, occ.dur_beats)
        sibs: list[TrackSiblingGhost] = []
        for other in events:
            if other is occ:
                continue
            if not other.phrase_id:
                continue
            if other.phrase_id == phrase_id and abs(other.start_beat - o_start) < 1e-3:
                continue
            e_start = other.start_beat
            e_end = other.start_beat + max(0.25, other.dur_beats)
            if e_start < o_end - 1e-4 and e_end > o_start + 1e-4:
                sibs.append(TrackSiblingGhost(event=other, rel_start_beat=round(e_start - o_start, 4)))
        bar_1 = max(1, int(round(o_start / tr_bpb)) + 1)
        out.append(
            PhraseTrackContext(
                track_id=track_id,
                occurrence=occ,
                bar_1based=bar_1,
                track_bpb=tr_bpb,
                siblings=tuple(sibs),
            )
        )
    return out


def _auto_clef_for_events(graph: ProvenanceGraph, events: list[TrackPhraseEvent]) -> str:
    pitches: list[int] = []
    for ev in events:
        if ev.phrase_id and ev.phrase_id in graph:
            pn = graph.get(ev.phrase_id)
            for nt in pn.payload.get("notes") or ():
                if isinstance(nt, Mapping) and "pitch" in nt:
                    try:
                        pitches.append(int(nt["pitch"]))
                    except (TypeError, ValueError):
                        pass
    if not pitches:
        return "treble"
    avg = sum(pitches) / float(len(pitches))
    return "bass" if avg < 57.0 else "treble"


def project_track_staves(
    graph: ProvenanceGraph,
    track_id: str,
    *,
    bpm: float = 120.0,
    include_muted: bool = True,
    lane_overrides: Mapping[str, Mapping[str, tuple[bool, bool]]] | None = None,
) -> list[ProjectedTrackStaff]:
    """Group phrase-bearing Track events into clean instrument staves for Track `Roll`, `Sheet`, and MusicXML/PDF."""
    events = extract_track_phrase_events(
        graph, track_id, bpm=bpm, include_muted=include_muted, lane_overrides=lane_overrides
    )
    phrase_evs = [ev for ev in events if ev.phrase_id and ev.phrase_id in graph]
    if not phrase_evs:
        return []

    # Build canonical lane order maps from the root Track so `Roll` & `Sheet` staves always match
    # the Track Timeline's top-to-bottom lane order (never alphabetical channel order — `BUG-073`)!
    lane_rank_by_id: dict[str, int] = {}
    lane_rank_by_ch: dict[str, int] = {}
    if track_id in graph and graph.get(track_id).kind == "track":
        for l_idx, ln in enumerate(graph.get(track_id).payload.get("lanes") or ()):
            if not isinstance(ln, Mapping):
                continue
            lid = str(ln.get("lane_id") or "")
            lch = str(ln.get("default_channel") or "").strip().lower()
            if lid and lid not in lane_rank_by_id:
                lane_rank_by_id[lid] = l_idx
            if lch and lch not in lane_rank_by_ch:
                lane_rank_by_ch[lch] = l_idx

    grouped: dict[tuple[str, str], list[TrackPhraseEvent]] = {}
    order: list[tuple[str, str]] = []
    for ev in phrase_evs:
        key = (ev.channel, ev.voice_id or ev.lane_id)
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(ev)

    def _staff_sort_key(item: tuple[int, tuple[str, str]]) -> tuple[int, int]:
        disc_idx, key = item
        ch_key, _v_or_l = key
        evs = grouped[key]
        best_rank = 10**6
        for e in evs:
            if e.track_id == track_id and e.lane_id in lane_rank_by_id:
                best_rank = min(best_rank, lane_rank_by_id[e.lane_id])
            elif e.channel.strip().lower() in lane_rank_by_ch:
                best_rank = min(best_rank, lane_rank_by_ch[e.channel.strip().lower()])
        if best_rank == 10**6 and ch_key.strip().lower() in lane_rank_by_ch:
            best_rank = lane_rank_by_ch[ch_key.strip().lower()]
        return (best_rank, disc_idx)

    ordered_keys = [k for _i, k in sorted(enumerate(order), key=_staff_sort_key)]

    staves: list[ProjectedTrackStaff] = []
    for idx, key in enumerate(ordered_keys):
        ch_key, _v_or_l = key
        evs = grouped[key]
        vid = next((e.voice_id for e in evs if e.voice_id), "")
        vnode = graph.get(vid) if (vid and vid in graph) else None
        lbl = _node_disp(vnode) if vnode is not None else ch_key.replace("_", " ").title()
        clef = _auto_clef_for_events(graph, evs)
        all_muted = all(e.muted for e in evs)
        staves.append(
            ProjectedTrackStaff(
                staff_id=f"tr_staff_{idx + 1}",
                label=lbl,
                channel=ch_key,
                voice_id=vid,
                clef=clef,
                events=tuple(evs),
                muted=all_muted,
            )
        )
    return staves


def build_combined_staff_notes(
    graph: ProvenanceGraph,
    staff: ProjectedTrackStaff,
) -> list[dict[str, Any]]:
    """Flatten all phrase clips on `staff` into Track-timeline-shifted canonical note dicts for engraving/export."""
    out: list[dict[str, Any]] = []
    for ev in staff.events:
        if not ev.phrase_id or ev.phrase_id not in graph:
            continue
        pn = graph.get(ev.phrase_id)
        for nt in pn.payload.get("notes") or ():
            if not isinstance(nt, Mapping):
                continue
            sb = ev.start_beat + float(Decimal(str(nt.get("start_beat", "0"))))
            if sb < -1e-4:
                continue
            shifted = dict(nt)
            shifted["start_beat"] = str(round(max(0.0, sb), 4))
            out.append(shifted)
    out.sort(key=lambda n: (float(Decimal(str(n.get("start_beat", "0")))), int(n.get("pitch", 60))))
    return out
