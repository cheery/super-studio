"""GPU Visual Phrase Algebra Graph Layout & Mini Piano-Roll Renderer (`ui/phrase_lab_draw.py`, `SPEC-034`).

Renders Super Studio's `ƒ Lab` (Fraasilabra) workspace:
- Deterministic left-to-right topological DAG layout over all canonical `phrase` nodes.
- Smooth cubic Bézier derivation edges with op/order pills and arrowheads.
- Rich GPU Phrase Cards with live mini piano-roll note silhouettes, inline `▶` audition buttons,
  ordered multi-select chain badges (`① ② ③ ④`), and `ƒ` derivation tags.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
from typing import Any, Callable, Mapping, Sequence

from core import Derivation, Node, ProvenanceGraph, beats_per_bar


CARD_W = 216.0
CARD_H = 88.0
COL_GAP = 76.0
ROW_GAP = 18.0

_OP_BADGE_MAP: dict[str, tuple[str, int]] = {
    "phrase.concat": ("concat", 0x38BDF8),
    "phrase.merge": ("merge", 0x06B6D4),
    "phrase.slice": ("slice", 0xF59E0B),
    "phrase.invert": ("invert", 0xC084FC),
    "phrase.retrograde": ("retro", 0xE879F9),
    "phrase.scale_time": ("time", 0xFBBF24),
    "phrase.transpose": ("transp", 0x60A5FA),
    "phrase.chords": ("chords", 0x34D399),
    "phrase.euclidean": ("euclid", 0x10B981),
    "phrase.arpeggiate": ("arp", 0xA855F7),
    "phrase.apply_rhythm": ("rhy×h", 0x2DD4BF),
    "phrase.harmonize": ("harm", 0x818CF8),
    "phrase.repeat": ("repeat", 0x38BDF8),
    "phrase.humanize": ("human", 0x94A3B8),
}

_CIRCLED_NUMS = ("①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩")


@dataclass(frozen=True)
class LabCardRect:
    """Screen-space geometry for one rendered `phrase` card inside `ƒ Lab`."""

    node_id: str
    x: float
    y: float
    w: float
    h: float
    play_rect: tuple[float, float, float, float]


@dataclass(frozen=True)
class LabEdge:
    """Directed phrase→phrase derivation edge inside `ƒ Lab`."""

    src_id: str
    dst_id: str
    command: str
    slot_indices: tuple[int, ...] = ()


@dataclass
class PhraseLabLayout:
    """Computed layout of all `phrase` nodes and edges in world coordinates."""

    cards: dict[str, tuple[float, float, float, float]]
    edges: list[LabEdge]
    world_w: float
    world_h: float


def op_short_label(command: str) -> tuple[str, int]:
    """Return `(short_op_name, accent_hex)` for any `phrase.*` derivation command."""
    return _OP_BADGE_MAP.get(command, (command.replace("phrase.", ""), 0x818CF8))


def _circled(idx_1based: int) -> str:
    if 1 <= idx_1based <= len(_CIRCLED_NUMS):
        return _CIRCLED_NUMS[idx_1based - 1]
    return f"({idx_1based})"


def layout_phrase_lab(graph: ProvenanceGraph) -> PhraseLabLayout:
    """Compute a clean left-to-right topological column layout of all `phrase` nodes."""
    phrases = list(graph.nodes(kind="phrase"))
    phrase_ids = {p.id for p in phrases}
    if not phrases:
        return PhraseLabLayout(cards={}, edges=[], world_w=400.0, world_h=240.0)

    # Collect phrase -> phrase upstream inputs & edges (preserving multi-occurrence slot indices for concat!)
    up_map: dict[str, list[str]] = {p.id: [] for p in phrases}
    edges: list[LabEdge] = []
    for p in phrases:
        orig = p.origin
        if not isinstance(orig, Derivation):
            continue
        cmd = str(orig.command)
        if cmd in ("phrase.concat", "phrase.merge"):
            plist = [pid for pid in orig.inputs.get("phrases", ()) if pid in phrase_ids]
            by_src: dict[str, list[int]] = {}
            for pos, pid in enumerate(plist, start=1):
                by_src.setdefault(pid, []).append(pos)
                if pid not in up_map[p.id]:
                    up_map[p.id].append(pid)
            for pid, slots in by_src.items():
                edges.append(LabEdge(src_id=pid, dst_id=p.id, command=cmd, slot_indices=tuple(slots)))
        else:
            seen_u: set[str] = set()
            for ids in orig.inputs.values():
                for uid in ids:
                    if uid in phrase_ids and uid not in seen_u:
                        seen_u.add(uid)
                        up_map[p.id].append(uid)
                        edges.append(LabEdge(src_id=uid, dst_id=p.id, command=cmd))

    # Topological depth (column index): root editable / generator phrases at depth 0, derived phrases to the right
    depth: dict[str, int] = {}

    def _depth(pid: str, visiting: set[str]) -> int:
        if pid in depth:
            return depth[pid]
        if pid in visiting:
            return 0
        visiting.add(pid)
        ups = up_map.get(pid) or []
        d = 0 if not ups else (1 + max(_depth(u, visiting) for u in ups))
        visiting.remove(pid)
        depth[pid] = d
        return d

    for p in phrases:
        _depth(p.id, set())

    cols: dict[int, list[Node]] = {}
    for p in phrases:
        cols.setdefault(depth[p.id], []).append(p)

    # Order nodes within each column by average parent row to reduce edge crossings
    row_index: dict[str, float] = {}
    cards: dict[str, tuple[float, float, float, float]] = {}
    pad_x = 28.0
    pad_y = 24.0
    max_x = pad_x + CARD_W
    max_y = pad_y + CARD_H

    for col_i in sorted(cols.keys()):
        col_nodes = cols[col_i]
        if col_i > 0:
            def _parent_avg(n: Node) -> tuple[float, str]:
                ups = [row_index[u] for u in up_map.get(n.id, ()) if u in row_index]
                return (sum(ups) / len(ups) if ups else 999.0, n.id)
            col_nodes.sort(key=_parent_avg)
        cx = pad_x + col_i * (CARD_W + COL_GAP)
        for ri, p in enumerate(col_nodes):
            row_index[p.id] = float(ri)
            cy = pad_y + ri * (CARD_H + ROW_GAP)
            cards[p.id] = (cx, cy, CARD_W, CARD_H)
            max_x = max(max_x, cx + CARD_W + pad_x)
            max_y = max(max_y, cy + CARD_H + pad_y)

    return PhraseLabLayout(cards=cards, edges=edges, world_w=max_x, world_h=max_y)


def _draw_bezier_edge(
    sc: Any,
    C: Any,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    color_hex: int,
    *,
    highlighted: bool = False,
    label: str = "",
) -> None:
    dx = max(28.0, abs(x1 - x0) * 0.45)
    c0x, c0y = x0 + dx, y0
    c1x, c1y = x1 - dx, y1
    pts: list[tuple[float, float]] = []
    steps = 16
    for i in range(steps + 1):
        t = i / steps
        mt = 1.0 - t
        px = mt * mt * mt * x0 + 3 * mt * mt * t * c0x + 3 * mt * t * t * c1x + t * t * t * x1
        py = mt * mt * mt * y0 + 3 * mt * mt * t * c0y + 3 * mt * t * t * c1y + t * t * t * y1
        pts.append((px, py))

    r = (color_hex >> 16) & 0xFF
    g = (color_hex >> 8) & 0xFF
    b = color_hex & 0xFF
    col = C(r, g, b, 235 if highlighted else 145)
    sc.polyline(pts, stroke_width=2.2 if highlighted else 1.4, color=col)
    # Arrowhead at `(x1, y1)`
    sc.polyline(
        [(x1 - 7.0, y1 - 4.0), (x1, y1), (x1 - 7.0, y1 + 4.0)],
        stroke_width=2.0 if highlighted else 1.4,
        color=col,
    )
    if label:
        mx, my = pts[steps // 2]
        pw = max(24.0, len(label) * 6.0 + 10.0)
        sc.rounded_rect(
            mx - pw * 0.5, my - 8.5, pw, 16.0, corner_radius=4.0,
            fill=C(11, 18, 32, 230),
            border_width=1.0,
            border_color=col,
        )
        sc.text(
            mx - pw * 0.5 + 5.0, my - 5.5,
            label,
            font_size=8.5, mono=True, color=C.from_hex(0xE2E8F0 if highlighted else 0xCBD5E1),
        )


def draw_phrase_lab_canvas(
    sc: Any,
    C: Any,
    graph: ProvenanceGraph,
    layout: PhraseLabLayout,
    *,
    rect: tuple[float, float, float, float],
    pan_x: float,
    pan_y: float,
    zoom: float,
    selected_id: str | None,
    chain_ids: Sequence[str],
    playing_phrase_id: str | None,
    display_name_fn: Callable[[Node], str],
    trunc_fn: Callable[..., str],
) -> list[LabCardRect]:
    """Render the interactive `ƒ Lab` phrase graph onto `sc` inside `rect` and return screen card rects."""
    vx, vy, vw, vh = rect
    z = max(0.55, min(1.8, float(zoom)))

    # Canvas backdrop + subtle dot/line grid
    sc.rounded_rect(
        vx, vy, vw, vh, corner_radius=8.0,
        fill=C.from_hex(0x090F1C),
        border_width=1.2,
        border_color=C.from_hex(0x1E293B),
    )
    # Background pan hit-region (placed BEFORE card hit-regions so cards win clicks!)
    sc.hit_region("lab_canvas", vx, vy, vw, vh, capture_drag=True, cursor="grab")

    grid_step = 36.0 * z
    if grid_step >= 16.0:
        gx0 = vx + (pan_x % grid_step)
        gy0 = vy + (pan_y % grid_step)
        x = gx0
        while x < vx + vw - 4.0:
            if x > vx + 4.0:
                sc.polyline([(x, vy + 2.0), (x, vy + vh - 2.0)], stroke_width=1.0, color=C(30, 41, 59, 65))
            x += grid_step
        y = gy0
        while y < vy + vh - 4.0:
            if y > vy + 4.0:
                sc.polyline([(vx + 2.0, y), (vx + vw - 2.0, y)], stroke_width=1.0, color=C(30, 41, 59, 65))
            y += grid_step

    def _to_scr(wx: float, wy: float) -> tuple[float, float]:
        return vx + pan_x + wx * z, vy + pan_y + wy * z

    # 1. Draw derivation edges behind cards
    for edge in layout.edges:
        sr = layout.cards.get(edge.src_id)
        dr = layout.cards.get(edge.dst_id)
        if sr is None or dr is None:
            continue
        x0, y0 = _to_scr(sr[0] + sr[2], sr[1] + sr[3] * 0.5)
        x1, y1 = _to_scr(dr[0], dr[1] + dr[3] * 0.5)
        if max(x0, x1) < vx - 40.0 or min(x0, x1) > vx + vw + 40.0:
            continue
        if max(y0, y1) < vy - 40.0 or min(y0, y1) > vy + vh + 40.0:
            continue
        op_lbl, op_col = op_short_label(edge.command)
        hl = (edge.src_id == selected_id) or (edge.dst_id == selected_id)
        if edge.slot_indices and edge.command == "phrase.concat":
            e_lbl = ",".join(str(i) for i in edge.slot_indices)
        else:
            e_lbl = op_lbl if hl else ""
        _draw_bezier_edge(sc, C, x0, y0, x1, y1, op_col, highlighted=hl, label=e_lbl)

    # Pre-index ordered multi-selection positions (1-based; a phrase can appear multiple times!)
    chain_positions: dict[str, list[int]] = {}
    for pos, cid in enumerate(chain_ids, start=1):
        chain_positions.setdefault(str(cid), []).append(pos)

    # 2. Draw phrase cards with live mini piano-roll silhouettes
    card_rects: list[LabCardRect] = []
    for pid, (wx, wy, ww, wh) in layout.cards.items():
        if pid not in graph:
            continue
        node = graph.get(pid)
        sx, sy = _to_scr(wx, wy)
        sw, sh = ww * z, wh * z
        if sx + sw < vx + 2.0 or sx > vx + vw - 2.0 or sy + sh < vy + 2.0 or sy > vy + vh - 2.0:
            continue

        # Clamp visual card within canvas viewport cleanly (skip partially clipped cards? Keep full clip guard)
        is_sel = pid == selected_id
        is_der = node.is_derived
        is_stale = graph.is_stale(pid)
        in_chain = pid in chain_positions
        is_playing_this = pid == playing_phrase_id
        cmd = str(getattr(node.origin, "command", "")) if is_der else ""
        op_lbl, op_col = op_short_label(cmd) if is_der else ("source", 0x22C55E)

        fill_hex = 0x161B33 if is_der else 0x0F1C2E
        if is_sel:
            bdr_hex = 0x38BDF8
            bdr_w = 2.2
        elif in_chain:
            bdr_hex = 0xC084FC
            bdr_w = 1.9
        elif is_stale:
            bdr_hex = 0xF59E0B
            bdr_w = 1.6
        else:
            bdr_hex = op_col if is_der else 0x334155
            bdr_w = 1.15

        sc.rounded_rect(
            sx, sy, sw, sh, corner_radius=7.0,
            fill=C.from_hex(fill_hex),
            border_width=bdr_w,
            border_color=C.from_hex(bdr_hex),
        )

        # Header strip: op icon + title + bars/notes + inline Play button
        hdr_h = 22.0 * z
        play_w = 22.0 * z
        play_h = 18.0 * z
        play_x = sx + sw - play_w - 4.0 * z
        play_y = sy + 3.0 * z
        play_r = (play_x, play_y, play_w, play_h)

        # Card body hit region (added BEFORE play button hit region so Play wins clicks!)
        sc.hit_region(f"lab_card:{pid}", sx, sy, sw, sh, capture_drag=False, cursor="pointer")

        # Title text
        title_x = sx + 7.0 * z
        if in_chain:
            badge_s = "".join(_circled(i) for i in chain_positions[pid][:3])
            sc.text(
                title_x, sy + 5.0 * z,
                badge_s,
                font_size=max(8.5, 10.0 * z), bold=True, color=C.from_hex(0xE9D5FF),
            )
            title_x += (len(badge_s) * 10.5 + 4.0) * z
        elif is_der:
            sc.text(
                title_x, sy + 5.0 * z,
                "ƒ",
                font_size=max(8.5, 10.0 * z), bold=True, color=C.from_hex(op_col),
            )
            title_x += 11.0 * z

        bars = max(0.25, float(Decimal(str(node.payload.get("length_bars", 4)))))
        notes = list(node.payload.get("notes") or ())
        meta_s = f"{bars:g}b·{len(notes)}n"
        meta_w = len(meta_s) * 5.6 * z
        max_title_w = max(24.0, play_x - title_x - meta_w - 6.0 * z)
        sc.text(
            title_x, sy + 5.0 * z,
            trunc_fn(display_name_fn(node), max_title_w, max(8.5, 10.0 * z), bold=True),
            font_size=max(8.5, 10.0 * z), bold=True,
            color=C.from_hex(0xF8FAFC if is_sel else 0xE2E8F0),
        )
        if sw >= 140.0:
            sc.text(
                play_x - meta_w - 4.0 * z, sy + 6.0 * z,
                meta_s,
                font_size=max(7.5, 8.5 * z), mono=True, color=C.from_hex(0x94A3B8),
            )

        # Inline ▶ / ■ audition button
        sc.rounded_rect(
            *play_r, corner_radius=4.0,
            fill=C.from_hex(0xEF4444 if is_playing_this else 0x16A34A),
        )
        sc.text(
            play_x + play_w * 0.28, play_y + play_h * 0.14,
            "■" if is_playing_this else "▶",
            font_size=max(8.0, 9.5 * z), bold=True, color=C.from_hex(0xF8FAFC),
        )
        sc.hit_region(f"lab_play:{pid}", *play_r, capture_drag=False, cursor="pointer")

        # Live GPU Mini Piano-Roll Silhouette!
        pr_x = sx + 6.0 * z
        pr_y = sy + hdr_h + 2.0 * z
        pr_w = sw - 12.0 * z
        pr_h = max(16.0, sh - hdr_h - 19.0 * z)
        sc.rounded_rect(
            pr_x, pr_y, pr_w, pr_h, corner_radius=4.0,
            fill=C.from_hex(0x070C17),
            border_width=0.8,
            border_color=C.from_hex(0x1E293B),
        )
        bpb = beats_per_bar(str(node.payload.get("time_sig") or "4/4"))
        total_beats = max(0.25, bars * bpb)
        n_bars_int = max(1, int(math.ceil(bars)))
        if n_bars_int <= 16:
            for bi in range(1, n_bars_int):
                bx = pr_x + (bi * bpb / total_beats) * pr_w
                sc.polyline([(bx, pr_y + 1.0), (bx, pr_y + pr_h - 1.0)], stroke_width=0.8, color=C(51, 65, 85, 110))

        if notes:
            pitches = [int(n.get("pitch", 60)) for n in notes]
            p_lo = min(pitches) - 2
            p_hi = max(pitches) + 2
            p_span = max(8, p_hi - p_lo)
            note_h = max(2.2, min(5.5, (pr_h - 4.0) / max(4.0, p_span * 0.55)))
            nr = (op_col >> 16) & 0xFF
            ng = (op_col >> 8) & 0xFF
            nb_c = op_col & 0xFF
            n_col = C(nr, ng, nb_c, 225)
            for nt in notes[:160]:
                ns = float(Decimal(str(nt.get("start_beat", 0))))
                nd = float(Decimal(str(nt.get("dur_beats", nt.get("duration_beats", 0.5)))))
                npitch = int(nt.get("pitch", 60))
                nx = pr_x + 2.0 + (ns / total_beats) * (pr_w - 4.0)
                nw = max(2.2, (nd / total_beats) * (pr_w - 4.0) - 0.8)
                ny = pr_y + 2.0 + (1.0 - (npitch - p_lo) / float(p_span)) * (pr_h - 4.0 - note_h)
                if nx < pr_x + pr_w - 2.0:
                    sc.rounded_rect(
                        nx, ny, min(nw, pr_x + pr_w - 2.0 - nx), note_h,
                        corner_radius=1.2, fill=n_col,
                    )
        else:
            sc.text(
                pr_x + 6.0, pr_y + pr_h * 0.3,
                "(empty)", font_size=max(7.5, 8.5 * z), mono=True, color=C.from_hex(0x475569),
            )

        # Micro-footer showing derivation op or editable hint
        ft_y = sy + sh - 13.5 * z
        if is_der:
            ft_txt = f"ƒ {op_lbl}"
            if is_stale:
                ft_txt += " · STALE"
            ft_col = 0xFBBF24 if is_stale else op_col
        else:
            ft_txt = "source · dbl-click edit"
            ft_col = 0x64748B
        sc.text(
            sx + 7.0 * z, ft_y,
            trunc_fn(ft_txt, sw - 14.0 * z, max(7.5, 8.5 * z), mono=True),
            font_size=max(7.5, 8.5 * z), mono=True, color=C.from_hex(ft_col),
        )

        card_rects.append(LabCardRect(node_id=pid, x=sx, y=sy, w=sw, h=sh, play_rect=play_r))

    if not card_rects:
        sc.text(
            vx + 24.0, vy + 36.0,
            "No phrases yet — click + Phrase, + Chords, or + Euclid above to start composing!",
            font_size=12.0, mono=True, color=C.from_hex(0x64748B),
        )
    return card_rects
