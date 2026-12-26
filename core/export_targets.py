"""Pure stdlib Multi-Version Mix Variant & Export Target resolver (`SPEC-076` / `WRK-078`).

Zero imports from `ui/`, `engine/`, `numpy`, or `torch` (`G06-core-boundary` clean).
Provides collision-free variant filename resolution, automatic top-level Track & MixBoard
variant discovery, per-board channel mute helpers, and persistent `project.export_targets`
serialization stored on a canonical `text` node (zero new node kinds, zero `v1` hash drift).
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Mapping

from .graph import Node, ProvenanceGraph

EXPORT_TARGETS_TAG = "project.export_targets"
BATCH_EXPORT_MODES = ("wav", "mp3", "stems")

_NORDIC_FOLD = str.maketrans({
    "ä": "a", "ö": "o", "å": "a",
    "Ä": "a", "Ö": "o", "Å": "a",
    "é": "e", "è": "e", "ê": "e", "ë": "e",
    "ü": "u", "ñ": "n", "ø": "o", "æ": "ae",
})


@dataclass(frozen=True)
class ExportVariant:
    """One concrete exportable `(track, mixer)` output variant in a project."""

    target_id: str
    label: str
    track_id: str | None
    mixer_id: str | None
    stem: str
    mode: str = "wav"
    pinned: bool = False


def slugify_export_name(raw: str) -> str:
    """Fold Finnish/Nordic accents and return a clean lowercase filesystem-safe stem."""
    s = str(raw or "").strip().translate(_NORDIC_FOLD).lower()
    s = re.sub(r"[^a-z0-9_-]+", "_", s)
    s = re.sub(r"_{3,}", "__", s).strip("_-")
    return s or "export"


def _node_title(node: Node | None) -> str:
    if node is None:
        return ""
    pl = node.payload if isinstance(node.payload, Mapping) else {}
    return str(node.name or pl.get("name") or node.label or node.id).strip()


def board_muted_channel_ids(board: Node | None) -> set[str]:
    """Return the set of channel node IDs muted specifically on `board`."""
    if board is None or board.kind != "mix_board":
        return set()
    return {str(c).strip() for c in (board.payload.get("muted_channel_ids") or ()) if str(c).strip()}


def is_channel_muted_on_board(board: Node | None, ch: Node | None) -> bool:
    """Return True if `ch` is muted either globally (`ch.mute`) or on `board.muted_channel_ids`."""
    if ch is None:
        return False
    if bool(ch.payload.get("mute", False)):
        return True
    return ch.id in board_muted_channel_ids(board)


def is_channel_shared_across_boards(graph: ProvenanceGraph, channel_id: str) -> bool:
    """Return True if `channel_id` is referenced by two or more `mix_board` nodes."""
    cnt = 0
    for bd in graph.nodes(kind="mix_board"):
        if channel_id in (bd.payload.get("channel_ids") or ()):
            cnt += 1
            if cnt >= 2:
                return True
    return False


def primary_mix_board_id(graph: ProvenanceGraph) -> str | None:
    """Return the project's primary `mix_board` ID (`project.master` tag or first `mix_board`)."""
    tagged = graph.get_tag_node("project.master")
    if tagged is not None and tagged.kind == "mix_board":
        return tagged.id
    bds = graph.nodes(kind="mix_board")
    return bds[0].id if bds else None


def top_level_tracks(graph: ProvenanceGraph) -> list[Node]:
    """Return clip-bearing `track` nodes that are NOT strictly nested inside another `track`."""
    all_tracks = [t for t in graph.nodes(kind="track") if t.payload.get("clips")]
    if not all_tracks:
        for tag in ("project.active_track", "project.arrangement"):
            tn = graph.get_tag_node(tag)
            if tn is not None and tn.kind == "track":
                return [tn]
        raw = graph.nodes(kind="track")
        return [raw[0]] if raw else []
    nested_ids: set[str] = set()
    for tr in all_tracks:
        for cl in tr.payload.get("clips") or ():
            if isinstance(cl, Mapping):
                src = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                if src and src != tr.id and src in graph and graph.get(src).kind == "track":
                    nested_ids.add(src)
    top = [t for t in all_tracks if t.id not in nested_ids]
    return top if top else all_tracks


def primary_track_id(graph: ProvenanceGraph) -> str | None:
    """Return the project's primary top-level track ID (`project.active_track` / `project.arrangement` / first top-level)."""
    for tag in ("project.active_track", "project.arrangement"):
        tn = graph.get_tag_node(tag)
        if tn is not None and tn.kind == "track" and tn.payload.get("clips"):
            return tn.id
    tops = top_level_tracks(graph)
    return tops[0].id if tops else None


def resolve_default_export_stem(
    graph: ProvenanceGraph,
    project_slug: str,
    *,
    track_id: str | None = None,
    mixer_id: str | None = None,
    custom_name: str | None = None,
) -> str:
    """Compute a clean, collision-free default export filename stem (`SPEC-076`).

    - Explicit `custom_name` always wins (slugified).
    - Single top-level track + single mix_board preserves 100% backward-compatible `{project_slug}_master`.
    - Multiple mix_boards on one track: primary board -> `{project_slug}_master`, variant -> `{project_slug}__{board_slug}`.
    - Multiple top-level tracks (album/multi-song project): `{track_slug}` (or `{track_slug}__{board_slug}` on a variant board).
    """
    if custom_name and str(custom_name).strip():
        return slugify_export_name(str(custom_name))

    p_slug = slugify_export_name(project_slug)
    tops = top_level_tracks(graph)
    boards = graph.nodes(kind="mix_board")
    prim_bd = primary_mix_board_id(graph)
    eff_tid = track_id if (track_id and track_id in graph) else primary_track_id(graph)
    eff_mid = mixer_id if (mixer_id and mixer_id in graph) else prim_bd

    multi_tracks = len(tops) > 1
    multi_boards = len(boards) > 1

    if not multi_tracks and not multi_boards:
        return f"{p_slug}_master"

    tr_node = graph.get(eff_tid) if (eff_tid and eff_tid in graph) else None
    bd_node = graph.get(eff_mid) if (eff_mid and eff_mid in graph) else None
    is_primary_bd = (eff_mid is None) or (eff_mid == prim_bd)

    if multi_tracks:
        tr_slug = slugify_export_name(_node_title(tr_node) or p_slug)
        if multi_boards and not is_primary_bd and bd_node is not None:
            bd_slug = slugify_export_name(_node_title(bd_node))
            if bd_slug and bd_slug != tr_slug:
                return f"{tr_slug}__{bd_slug}"
        return tr_slug

    # Single top-level track, multiple mix_boards
    if is_primary_bd or bd_node is None:
        return f"{p_slug}_master"
    bd_slug = slugify_export_name(_node_title(bd_node))
    if not bd_slug or bd_slug == p_slug:
        bd_slug = slugify_export_name(bd_node.id)
    return f"{p_slug}__{bd_slug}"


def load_pinned_export_targets(graph: ProvenanceGraph) -> list[dict[str, Any]]:
    """Read pinned export target dicts from the `project.export_targets` text node (empty if absent)."""
    tn = graph.get_tag_node(EXPORT_TARGETS_TAG)
    if tn is None or tn.kind != "text":
        return []
    raw = str(tn.payload.get("value") or "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except Exception:
        return []
    if not isinstance(parsed, list):
        return []
    out: list[dict[str, Any]] = []
    for item in parsed:
        if isinstance(item, Mapping):
            tid = str(item.get("track_id") or "").strip() or None
            mid = str(item.get("mixer_id") or "").strip() or None
            # Keep only targets whose referenced nodes still exist (or None)
            if tid is not None and tid not in graph:
                continue
            if mid is not None and mid not in graph:
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            mode = str(item.get("mode") or "wav").strip().lower()
            if mode not in BATCH_EXPORT_MODES:
                mode = "wav"
            out.append({
                "target_id": str(item.get("target_id") or slugify_export_name(name)),
                "name": name,
                "track_id": tid,
                "mixer_id": mid,
                "mode": mode,
            })
    return out


def save_pinned_export_targets(graph: ProvenanceGraph, targets: list[Mapping[str, Any]]) -> str:
    """Persist `targets` JSON onto the canonical `project.export_targets` text node (returns node ID)."""
    clean: list[dict[str, Any]] = []
    for item in targets:
        clean.append({
            "target_id": str(item.get("target_id") or slugify_export_name(str(item.get("name") or "target"))),
            "name": str(item.get("name") or "").strip(),
            "track_id": str(item.get("track_id") or "").strip() or None,
            "mixer_id": str(item.get("mixer_id") or "").strip() or None,
            "mode": str(item.get("mode") or "wav").strip().lower(),
        })
    val = json.dumps(clean, ensure_ascii=False, separators=(",", ":"))
    existing = graph.get_tag_node(EXPORT_TARGETS_TAG)
    if existing is not None and existing.kind == "text":
        pl = existing.payload_copy()
        pl["value"] = val
        graph.update_node(existing.id, payload=pl)
        return existing.id
    tn = graph.create_node(
        "text",
        {"value": val, "language": "", "role": "notes"},
        name="Export Targets",
        label="Export Targets",
    )
    graph.bind_tag(EXPORT_TARGETS_TAG, tn.id)
    return tn.id


def _dedupe_stems(variants: list[ExportVariant]) -> list[ExportVariant]:
    used: dict[str, int] = {}
    out: list[ExportVariant] = []
    for v in variants:
        base = slugify_export_name(v.stem)
        cnt = used.get(base, 0) + 1
        used[base] = cnt
        stem = base if cnt == 1 else f"{base}_{cnt}"
        out.append(ExportVariant(
            target_id=v.target_id,
            label=v.label,
            track_id=v.track_id,
            mixer_id=v.mixer_id,
            stem=stem,
            mode=v.mode,
            pinned=v.pinned,
        ))
    return out


def discover_project_export_variants(
    graph: ProvenanceGraph,
    project_slug: str,
    *,
    default_mode: str = "wav",
) -> list[ExportVariant]:
    """Return ordered list of exportable variants (pinned targets if configured, else auto-discovered)."""
    pinned = load_pinned_export_targets(graph)
    if pinned:
        out = [
            ExportVariant(
                target_id=t["target_id"],
                label=t["name"],
                track_id=t["track_id"],
                mixer_id=t["mixer_id"],
                stem=slugify_export_name(t["name"]),
                mode=t["mode"],
                pinned=True,
            )
            for t in pinned
        ]
        return _dedupe_stems(out)

    tops = top_level_tracks(graph)
    boards = graph.nodes(kind="mix_board")
    prim_bd = primary_mix_board_id(graph)
    prim_tr = primary_track_id(graph)

    variants: list[ExportVariant] = []
    if len(tops) <= 1 and len(boards) >= 1:
        tid = tops[0].id if tops else None
        # Order primary board first, then variants in creation order
        ordered_bds = sorted(boards, key=lambda b: (0 if b.id == prim_bd else 1, b.id))
        for bd in ordered_bds:
            stem = resolve_default_export_stem(graph, project_slug, track_id=tid, mixer_id=bd.id)
            variants.append(ExportVariant(
                target_id=f"auto_{bd.id}",
                label=_node_title(bd),
                track_id=tid,
                mixer_id=bd.id,
                stem=stem,
                mode=default_mode,
                pinned=False,
            ))
    elif len(tops) > 1:
        # Multi-song project: all top-level tracks on primary mixer, plus any variant mixers on primary track
        for tr in tops:
            stem = resolve_default_export_stem(graph, project_slug, track_id=tr.id, mixer_id=prim_bd)
            variants.append(ExportVariant(
                target_id=f"auto_{tr.id}",
                label=_node_title(tr),
                track_id=tr.id,
                mixer_id=prim_bd,
                stem=stem,
                mode=default_mode,
                pinned=False,
            ))
        for bd in boards:
            if bd.id == prim_bd:
                continue
            stem = resolve_default_export_stem(graph, project_slug, track_id=prim_tr, mixer_id=bd.id)
            tr_lbl = _node_title(graph.get(prim_tr)) if (prim_tr and prim_tr in graph) else ""
            lbl = f"{tr_lbl} · {_node_title(bd)}" if tr_lbl else _node_title(bd)
            variants.append(ExportVariant(
                target_id=f"auto_{prim_tr}_{bd.id}",
                label=lbl,
                track_id=prim_tr,
                mixer_id=bd.id,
                stem=stem,
                mode=default_mode,
                pinned=False,
            ))
    else:
        variants.append(ExportVariant(
            target_id="auto_default",
            label=project_slug,
            track_id=prim_tr,
            mixer_id=prim_bd,
            stem=resolve_default_export_stem(graph, project_slug, track_id=prim_tr, mixer_id=prim_bd),
            mode=default_mode,
            pinned=False,
        ))
    return _dedupe_stems(variants)
