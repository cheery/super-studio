"""Focused Piano-Roll Motif Board GPU Renderer (`ui/phrase_lab_draw.py`, `SPEC-035` / `WRK-040`).

Replaces the whole-project node-wire phrase graph with a focused Piano-Roll Time × Pitch board
for ONE composition phrase (`phrase.arrange`), where placed Motif Blocks render their real
transformed MIDI notes at true pitches & beats and can be dragged in time, dragged vertically
to transpose (chromatic default + diatonic mode), edge-trimmed/sliced, flipped, and layered.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
from typing import Any, Callable, Mapping, Sequence

from core import Node, ProvenanceGraph, beats_per_bar, evaluate_arrange_block, normalize_arrange_block


LAB_KEY_RAIL_W = 48.0
LAB_RULER_H = 24.0
LAB_VSCROLL_W = 12.0
LAB_HSCROLL_H = 12.0
LAB_VISIBLE_PITCH_ROWS = 30
LAB_MIN_PITCH = 21   # A0 (full 88-key piano floor)
LAB_MAX_PITCH = 108  # C8 (full 88-key piano ceiling)
LAB_TRIM_EDGE_PX = 8.0

_BLACK_PCS = {1, 3, 6, 8, 10}
_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_BLOCK_PALETTE: tuple[int, ...] = (
    0x38BDF8,  # Sky
    0x34D399,  # Emerald
    0xC084FC,  # Violet
    0xFBBF24,  # Amber
    0xFB7185,  # Rose
    0x818CF8,  # Indigo
    0x2DD4BF,  # Teal
    0xF472B6,  # Pink
)


@dataclass(frozen=True)
class MotifBlockHit:
    """Screen-space geometry & metadata for one placed Motif Block on the Piano-Roll Motif Board."""

    block_id: str
    phrase_id: str
    x: float
    y: float
    w: float
    h: float
    start_beat: float
    dur_beats: float
    src_total_beats: float
    trim_start_beats: float
    trim_end_beats: float
    time_scale: float
    transpose: int
    diatonic_shift: int
    min_pitch: int
    max_pitch: int


@dataclass(frozen=True)
class MotifBoardRenderResult:
    """Layout metrics returned by `draw_motif_board` for exact pointer hit-testing & drag math."""

    blocks: list[MotifBlockHit]
    grid_x: float
    grid_y: float
    grid_w: float
    grid_h: float
    row_h: float
    px_per_beat: float
    left_beat: float
    top_pitch: int
    visible_rows: int
    total_beats: float
    bpb: float


def _midi_label(midi: int) -> str:
    pc = midi % 12
    octv = (midi // 12) - 1
    return f"{_NOTE_NAMES[pc]}{octv}"


def _block_badge_text(blk: Mapping[str, Any]) -> str:
    tags: list[str] = []
    tr = int(blk.get("transpose", 0) or 0)
    dia = int(blk.get("diatonic_shift", 0) or 0)
    if tr != 0:
        tags.append(f"{tr:+d}st")
    if dia != 0:
        tags.append(f"{dia:+d}dia")
    if blk.get("invert"):
        tags.append("↕Inv")
    if blk.get("retrograde"):
        tags.append("⇄Ret")
    ts = float(blk.get("time_scale", 1.0) or 1.0)
    if abs(ts - 1.0) > 1e-3:
        tags.append(f"×{ts:g}")
    arp = str(blk.get("arp_pattern") or "").strip()
    if arp:
        tags.append(f"♫{arp}")
    hm = int(blk.get("harm_degree", 0) or 0)
    if hm != 0:
        tags.append(f"♯{hm:+d}")
    if blk.get("mute"):
        tags.append("M")
    for fx_m in blk.get("fx") or ():
        if not isinstance(fx_m, Mapping) or not fx_m.get("enabled", True):
            continue
        fk = str(fx_m.get("kind") or "")
        fp = fx_m.get("params") or {}
        if fk == "voicing":
            sh = str(fp.get("shape") or "keep")
            octs = fp.get("octaves") or [0]
            v_lbl = sh if sh != "keep" else "oct"
            if len(octs) > 1 or (len(octs) == 1 and octs[0] != 0):
                v_lbl += f"({','.join(str(x) for x in octs)})"
            tags.append(f"◈{v_lbl}")
        elif fk == "arp":
            tags.append(f"♫{fp.get('pattern', 'up')}")
        elif fk == "rhythm":
            tags.append(f"⚡{fp.get('mode', 'rhy')}")
        elif fk == "harmonize":
            d = int(fp.get("degree", 3) or 3)
            tags.append(f"♯{d:+d}")
        elif fk == "invert":
            tags.append("↕Inv")
        elif fk == "retrograde":
            tags.append("⇄Ret")
        elif fk == "time_scale":
            tags.append(f"×{float(fp.get('factor', 1.0)):g}t")
        elif fk == "repeat":
            tags.append(f"×{int(fp.get('times', 2))}r")
        elif fk == "humanize":
            tags.append("≈Hum")
        elif fk == "transpose":
            st = int(fp.get("semitones", 0) or 0)
            di = int(fp.get("diatonic", 0) or 0)
            if st:
                tags.append(f"{st:+d}st")
            if di:
                tags.append(f"{di:+d}d")
    return " · ".join(tags)


def draw_motif_board(
    sc: Any,
    C: Any,
    graph: ProvenanceGraph,
    blocks_raw: Sequence[Mapping[str, Any]],
    *,
    rect: tuple[float, float, float, float],
    key_str: str,
    length_bars: float,
    time_sig: str,
    left_beat: float,
    px_per_beat: float,
    top_pitch: int,
    selected_block_id: str | None,
    display_name_fn: Callable[[Node], str],
    trunc_fn: Callable[..., str],
    visible_rows: int = LAB_VISIBLE_PITCH_ROWS,
    tool_mode: str = "select",
    cut_hover_beat: float | None = None,
    cut_hover_block_id: str | None = None,
) -> MotifBoardRenderResult:
    """Render the focused Piano-Roll Motif Board (`SPEC-035`) inside `rect`."""
    bx, by, bw, bh = rect
    bpb = beats_per_bar(time_sig or "4/4")
    total_beats = max(bpb, float(length_bars) * bpb)
    grid_x = bx + LAB_KEY_RAIL_W
    grid_y = by + LAB_RULER_H
    grid_w = max(80.0, bw - LAB_KEY_RAIL_W - LAB_VSCROLL_W - 2.0)
    grid_h = max(80.0, bh - LAB_RULER_H - LAB_HSCROLL_H - 2.0)
    row_h = grid_h / max(1, visible_rows)
    ppb = max(14.0, float(px_per_beat))

    # Outer board frame
    sc.rounded_rect(
        bx, by, bw, bh, corner_radius=8.0,
        fill=C.from_hex(0x090F1C),
        border_width=1.2,
        border_color=C.from_hex(0x1E293B),
    )

    # Top bar/beat ruler background
    sc.rounded_rect(
        grid_x, by + 1.0, grid_w, LAB_RULER_H - 1.0, corner_radius=0.0,
        fill=C.from_hex(0x0F172A),
    )
    sc.rounded_rect(
        bx + 1.0, by + 1.0, LAB_KEY_RAIL_W - 1.0, LAB_RULER_H - 1.0, corner_radius=0.0,
        fill=C.from_hex(0x0D1526),
    )
    compact_key = (
        key_str.replace(" major", " maj")
        .replace(" minor", " min")
        .replace(" dorian", " dor")
        .replace(" mixolydian", " mix")
        .strip()
    )
    sc.text(bx + 5.0, by + 6.0, compact_key[:7], font_size=8.8, mono=True, color=C.from_hex(0x818CF8))

    # 1. Pitch rows + left piano key rail
    for ri in range(visible_rows):
        midi = top_pitch - ri
        ry = grid_y + ri * row_h
        pc = midi % 12
        is_black = pc in _BLACK_PCS
        is_c = pc == 0
        # Row tint on grid
        if is_black:
            sc.rounded_rect(grid_x, ry, grid_w, row_h, fill=C(11, 18, 32, 165))
        if is_c:
            sc.polyline(
                [(grid_x, ry + row_h), (grid_x + grid_w, ry + row_h)],
                stroke_width=1.0,
                color=C(56, 189, 248, 70),
            )
        else:
            sc.polyline(
                [(grid_x, ry + row_h), (grid_x + grid_w, ry + row_h)],
                stroke_width=0.6,
                color=C(30, 41, 59, 90),
            )
        # Piano key on left rail
        key_fill = 0x1E293B if is_black else 0xCBD5E1
        key_w = LAB_KEY_RAIL_W - (14.0 if is_black else 2.0)
        sc.rounded_rect(bx + 1.0, ry + 0.5, key_w, max(2.0, row_h - 1.0), corner_radius=1.5, fill=C.from_hex(key_fill))
        if is_c or (ri % 5 == 0 and row_h >= 12.0):
            sc.text(
                bx + 4.0, ry + max(0.5, (row_h - 9.0) * 0.5),
                _midi_label(midi),
                font_size=8.5, mono=True, bold=is_c,
                color=C.from_hex(0x0F172A if not is_black else 0x94A3B8),
            )

    # 2. Vertical bar & beat gridlines + ruler numbers
    vis_beats = grid_w / ppb
    end_vis_beat = left_beat + vis_beats + bpb
    first_bar = max(0, int(math.floor(left_beat / max(0.25, bpb))))
    last_bar = int(math.ceil(max(total_beats, end_vis_beat) / max(0.25, bpb)))
    for bar_i in range(first_bar, last_bar + 1):
        bar_b = bar_i * bpb
        sx = grid_x + (bar_b - left_beat) * ppb
        if grid_x - 1.0 <= sx <= grid_x + grid_w:
            in_span = bar_b <= total_beats + 1e-4
            sc.polyline(
                [(sx, by + 2.0), (sx, grid_y + grid_h)],
                stroke_width=1.2 if in_span else 0.9,
                color=C(71, 85, 105, 195 if in_span else 80),
            )
            if sx <= grid_x + grid_w - 22.0:
                sc.text(
                    sx + 4.0, by + 6.0,
                    f"B{bar_i + 1}",
                    font_size=9.5, mono=True, bold=True,
                    color=C.from_hex(0xCBD5E1 if in_span else 0x475569),
                )
        # Sub-beat lines inside bar
        if ppb >= 18.0:
            n_sub = max(1, int(round(bpb)))
            for sub_i in range(1, n_sub):
                sbx = sx + sub_i * ppb
                if grid_x <= sbx <= grid_x + grid_w:
                    sc.polyline(
                        [(sbx, grid_y), (sbx, grid_y + grid_h)],
                        stroke_width=0.7,
                        color=C(30, 41, 59, 120),
                    )

    # Board-length end marker
    end_x = grid_x + (total_beats - left_beat) * ppb
    if grid_x <= end_x <= grid_x + grid_w:
        sc.polyline([(end_x, by + 2.0), (end_x, grid_y + grid_h)], stroke_width=2.0, color=C.from_hex(0xF59E0B))

    # 3. Assign stable colors per unique source phrase ID & collect live phrase payloads for `rhythm` FX
    src_color_map: dict[str, int] = {}
    sources_by_id: dict[str, Mapping[str, Any]] = {}
    for pnode in graph.nodes(kind="phrase"):
        sources_by_id[pnode.id] = pnode.payload
    for raw_b in blocks_raw:
        pid = str(raw_b.get("phrase_id") or "")
        if pid and pid not in src_color_map:
            src_color_map[pid] = _BLOCK_PALETTE[len(src_color_map) % len(_BLOCK_PALETTE)]

    # 4. Render each Motif Block + its ACTUAL transformed MIDI notes on the pitch grid!
    hits: list[MotifBlockHit] = []
    min_vis_pitch = top_pitch - visible_rows + 1

    # Draw unselected blocks first, selected block on top so its notes & trim handles are crystal clear!
    ordered_blocks = list(blocks_raw)
    ordered_blocks.sort(key=lambda b: 1 if str(b.get("block_id")) == selected_block_id else 0)

    for idx, raw_b in enumerate(ordered_blocks):
        try:
            blk = normalize_arrange_block(raw_b, fallback_id=f"b{idx + 1}")
        except Exception:
            continue
        pid = blk["phrase_id"]
        if pid not in graph or graph.get(pid).kind != "phrase":
            continue
        src_node = graph.get(pid)
        src_bpb = beats_per_bar(str(src_node.payload.get("time_sig") or "4/4"))
        src_total_b = max(0.25, float(Decimal(str(src_node.payload.get("length_bars", 4)))) * src_bpb)
        ts_b = float(blk["trim_start_beats"])
        te_b = src_total_b if blk["trim_end_beats"] is None else min(src_total_b, float(blk["trim_end_beats"]))

        placed_notes, dur_b = evaluate_arrange_block(
            src_node.payload, blk, key=key_str, sources_by_id=sources_by_id
        )
        sb = float(blk["start_beat"])
        eb = sb + dur_b

        # Screen X bounds (clamped to grid viewport)
        raw_x0 = grid_x + (sb - left_beat) * ppb
        raw_x1 = grid_x + (eb - left_beat) * ppb
        if raw_x1 <= grid_x + 1.0 or raw_x0 >= grid_x + grid_w - 1.0:
            continue
        x0 = max(grid_x + 1.0, raw_x0)
        x1 = min(grid_x + grid_w - 1.0, raw_x1)
        bw_blk = max(14.0, x1 - x0)

        # Pitch vertical span of the block (at least 3 rows high so single-pitch motifs stay easy to grab!)
        if placed_notes:
            pitches = [int(n["pitch"]) for n in placed_notes]
            p_min, p_max = min(pitches), max(pitches)
        else:
            p_min = max(LAB_MIN_PITCH, min(LAB_MAX_PITCH, 60 + int(blk["transpose"])))
            p_max = p_min
        pad_top = p_max + 2
        pad_bot = p_min - 1
        if pad_top - pad_bot < 3:
            pad_top = pad_bot + 3

        raw_y0 = grid_y + (top_pitch - pad_top) * row_h
        raw_y1 = grid_y + (top_pitch - pad_bot + 1) * row_h
        if raw_y1 <= grid_y + 1.0 or raw_y0 >= grid_y + grid_h - 1.0:
            # Clamp partially off-screen vertical blocks gently to edge strip so user still sees they exist
            y0 = max(grid_y + 2.0, min(grid_y + grid_h - 28.0, raw_y0))
            bh_blk = 26.0
        else:
            y0 = max(grid_y + 1.0, raw_y0)
            y1 = min(grid_y + grid_h - 1.0, raw_y1)
            bh_blk = max(24.0, y1 - y0)

        is_sel = blk["block_id"] == selected_block_id
        is_muted = bool(blk["mute"])
        accent_hex = src_color_map.get(pid, 0x38BDF8)
        r = (accent_hex >> 16) & 0xFF
        g_c = (accent_hex >> 8) & 0xFF
        b_c = accent_hex & 0xFF

        # Translucent colored Motif Block body
        sc.rounded_rect(
            x0, y0, bw_blk, bh_blk, corner_radius=6.0,
            fill=C(r, g_c, b_c, 22 if is_muted else (64 if is_sel else 36)),
            border_width=2.0 if is_sel else 1.2,
            border_color=C.from_hex(0xF8FAFC if is_sel else (0x475569 if is_muted else accent_hex)),
        )

        # Left/Right trim handle highlights on selected block
        if is_sel and bw_blk >= 28.0:
            sc.rounded_rect(x0 + 1.0, y0 + 4.0, 3.0, max(8.0, bh_blk - 8.0), corner_radius=1.5, fill=C.from_hex(0xF8FAFC))
            sc.rounded_rect(x0 + bw_blk - 4.0, y0 + 4.0, 3.0, max(8.0, bh_blk - 8.0), corner_radius=1.5, fill=C.from_hex(0xF8FAFC))

        # Header pill inside top of block (source name + active transform badges)
        badges = _block_badge_text(blk)
        hdr_s = f"{display_name_fn(src_node)}" + (f" · {badges}" if badges else "")
        hdr_h = min(16.0, bh_blk - 2.0)
        sc.rounded_rect(
            x0 + 1.0, y0 + 1.0, max(10.0, bw_blk - 2.0), hdr_h, corner_radius=4.0,
            fill=C(10, 16, 30, 195),
        )
        sc.text(
            x0 + 6.0, y0 + 3.0,
            trunc_fn(hdr_s, max(20.0, bw_blk - 12.0), 9.0, bold=True),
            font_size=9.0, bold=True,
            color=C.from_hex(0x94A3B8 if is_muted else (0xF8FAFC if is_sel else accent_hex)),
        )

        # Draw ACTUAL transformed MIDI notes at their true beat & true pitch row!
        note_col = C(r, g_c, b_c, 100 if is_muted else 235)
        note_bdr = C.from_hex(0xF8FAFC if is_sel else 0x0F172A)
        for nt in placed_notes:
            npitch = int(nt["pitch"])
            if npitch < min_vis_pitch or npitch > top_pitch:
                continue
            ns = float(Decimal(str(nt["start_beat"])))
            nd = float(Decimal(str(nt.get("dur_beats", nt.get("duration_beats", 0.5)))))
            nx0 = grid_x + (ns - left_beat) * ppb
            nx1 = grid_x + (ns + nd - left_beat) * ppb
            if nx1 <= x0 + 1.0 or nx0 >= x0 + bw_blk - 1.0:
                continue
            cx0 = max(x0 + 2.0, nx0)
            cx1 = min(x0 + bw_blk - 2.0, nx1)
            ny = grid_y + (top_pitch - npitch) * row_h + 1.0
            nh = max(3.5, row_h - 2.0)
            if ny < y0 + hdr_h:
                continue
            sc.rounded_rect(
                cx0, ny, max(3.0, cx1 - cx0 - 0.8), nh,
                corner_radius=2.0,
                fill=note_col,
                border_width=0.7,
                border_color=note_bdr,
            )

        hits.append(
            MotifBlockHit(
                block_id=blk["block_id"],
                phrase_id=pid,
                x=x0,
                y=y0,
                w=bw_blk,
                h=bh_blk,
                start_beat=sb,
                dur_beats=dur_b,
                src_total_beats=src_total_b,
                trim_start_beats=ts_b,
                trim_end_beats=te_b,
                time_scale=float(blk["time_scale"]),
                transpose=int(blk["transpose"]),
                diatonic_shift=int(blk["diatonic_shift"]),
                min_pitch=p_min,
                max_pitch=p_max,
            )
        )

    # 5. Live interactive `✂ Cut` hover scissor guide (`SPEC-036`)
    if tool_mode == "cut" and cut_hover_beat is not None:
        cut_x = grid_x + (cut_hover_beat - left_beat) * ppb
        if grid_x <= cut_x <= grid_x + grid_w:
            hov_hit = next((h for h in reversed(hits) if h.block_id == cut_hover_block_id), None)
            line_y0 = hov_hit.y if hov_hit is not None else grid_y
            line_y1 = (hov_hit.y + hov_hit.h) if hov_hit is not None else (grid_y + grid_h)
            sc.polyline(
                [(cut_x, grid_y), (cut_x, grid_y + grid_h)],
                stroke_width=1.0,
                color=C(245, 158, 11, 95),
            )
            sc.polyline(
                [(cut_x, line_y0), (cut_x, line_y1)],
                stroke_width=2.4,
                color=C.from_hex(0xFBBF24),
            )
            pill_lbl = f"✂ b{cut_hover_beat:g}"
            pill_w = max(46.0, len(pill_lbl) * 6.5 + 10.0)
            pill_x = max(grid_x + 2.0, min(grid_x + grid_w - pill_w - 2.0, cut_x - pill_w * 0.5))
            sc.rounded_rect(
                pill_x, by + 2.0, pill_w, 19.0, corner_radius=4.0,
                fill=C.from_hex(0xD97706), border_width=1.0, border_color=C.from_hex(0xFDE68A),
            )
            sc.text(pill_x + 5.0, by + 5.0, pill_lbl, font_size=9.5, mono=True, bold=True, color=C.from_hex(0xFFFBEB))

    if not blocks_raw:
        sc.text(
            grid_x + 28.0, grid_y + grid_h * 0.42,
            "Empty Motif Board — click green '+' on any phrase in the left palette to drop a piece onto the Piano Roll!",
            font_size=11.5, mono=True, color=C.from_hex(0x64748B),
        )

    # Right-edge vertical pitch scrollbar (`lab_vscroll`) + bottom horizontal beat scrollbar (`lab_hscroll`)
    vs_x = grid_x + grid_w
    hs_y = grid_y + grid_h
    min_top_p = LAB_MIN_PITCH + visible_rows - 1
    pitch_span = max(1, LAB_MAX_PITCH - min_top_p)
    full_pitch_rows = max(1, LAB_MAX_PITCH - LAB_MIN_PITCH + 1)
    v_frac_h = min(1.0, visible_rows / float(full_pitch_rows))
    v_thumb_h = max(24.0, (grid_h - 4.0) * v_frac_h)
    v_max_travel = max(0.0, (grid_h - 4.0) - v_thumb_h)
    # top_pitch == LAB_MAX_PITCH -> thumb at top (y=0); top_pitch == min_top_p -> thumb at bottom
    v_pos_frac = max(0.0, min(1.0, (LAB_MAX_PITCH - top_pitch) / float(pitch_span)))
    v_thumb_y = grid_y + 2.0 + v_pos_frac * v_max_travel
    sc.rounded_rect(vs_x, by + 1.0, LAB_VSCROLL_W, bh - 2.0, fill=C.from_hex(0x0A101E))
    sc.rounded_rect(
        vs_x + 2.0, v_thumb_y, LAB_VSCROLL_W - 4.0, v_thumb_h,
        corner_radius=3.0, fill=C.from_hex(0x38BDF8),
    )

    # Bottom horizontal beat scrollbar + pitch-window readout on bottom-left corner
    sc.rounded_rect(bx + 1.0, hs_y, bw - 2.0 - LAB_VSCROLL_W, LAB_HSCROLL_H, fill=C.from_hex(0x0A101E))
    lo_lbl = _midi_label(max(0, top_pitch - visible_rows + 1))
    hi_lbl = _midi_label(top_pitch)
    sc.text(
        bx + 3.0, hs_y + 1.0,
        f"{lo_lbl}-{hi_lbl}"[:7],
        font_size=7.6, mono=True, color=C.from_hex(0x64748B),
    )
    max_left_b = max(0.0, total_beats - vis_beats)
    h_frac_w = min(1.0, vis_beats / max(0.01, total_beats))
    h_thumb_w = max(28.0, (grid_w - 4.0) * h_frac_w)
    h_max_travel = max(0.0, (grid_w - 4.0) - h_thumb_w)
    h_thumb_x = grid_x + 2.0 + (0.0 if max_left_b <= 1e-6 else min(1.0, left_beat / max_left_b) * h_max_travel)
    h_thumb_col = 0x38BDF8 if max_left_b > 1e-6 else 0x1E293B
    sc.rounded_rect(
        h_thumb_x, hs_y + 2.0, h_thumb_w, LAB_HSCROLL_H - 4.0,
        corner_radius=3.0, fill=C.from_hex(h_thumb_col),
    )

    # Interactive hit regions (ALL with `capture_wheel=True` so mouse-wheel & scrollbar drag work smoothly!)
    sc.hit_region(
        "lab_board",
        grid_x,
        grid_y,
        grid_w,
        grid_h,
        capture_drag=True,
        capture_wheel=True,
        cursor=("crosshair" if tool_mode == "cut" else "pointer"),
    )
    sc.hit_region(
        "lab_key_rail",
        bx + 1.0,
        grid_y,
        LAB_KEY_RAIL_W - 1.0,
        grid_h,
        capture_drag=False,
        capture_wheel=True,
        cursor="ns-resize",
    )
    sc.hit_region(
        "lab_vscroll",
        vs_x,
        grid_y,
        LAB_VSCROLL_W,
        grid_h,
        capture_drag=True,
        capture_wheel=True,
        cursor="pointer",
    )
    sc.hit_region(
        "lab_hscroll",
        grid_x,
        hs_y,
        grid_w,
        LAB_HSCROLL_H,
        capture_drag=True,
        capture_wheel=True,
        cursor="pointer",
    )

    return MotifBoardRenderResult(
        blocks=hits,
        grid_x=grid_x,
        grid_y=grid_y,
        grid_w=grid_w,
        grid_h=grid_h,
        row_h=row_h,
        px_per_beat=ppb,
        left_beat=left_beat,
        top_pitch=top_pitch,
        visible_rows=visible_rows,
        total_beats=total_beats,
        bpb=bpb,
    )
