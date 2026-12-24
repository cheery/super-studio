"""Vector Sheet-Music Engraving Renderer for Gesso `ScreenCanvas` (`ui/notation_draw.py`, `SPEC-032`).

Draws crisp, zero-tofu vector musical notation directly onto a Gesso `ScreenCanvas`:
- Vector Treble, Bass, and Percussion clefs (avoiding missing Unicode clef glyphs in DejaVuSans)
- Exact circle-of-fifths key signatures (`♯` / `♭`, verified in DejaVuSans) and stacked time signatures
- Tilted oval filled/hollow/whole noteheads, percussion `×` heads, ledger lines, accidentals (`♯`/`♭`/`♮`),
  augmentation dots, stems, curved flags, sloped 8th/16th beams, curved ties, musical rests,
  Note Shell articulation marks (`>`, `.`, `~`, `///`, `< >`, glissando), and aligned Finnish lyrics
- Grand Staff (`treble` + `bass`) brace & linked barlines
- Pixel-exact hit targets for interactive click-to-add, select, drag-move, and right-click delete
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Sequence

from core.notation import (
    EngravedChord,
    EngravedMeasure,
    EngravedRest,
    EngravedStaff,
    staff_step_to_midi,
)


@dataclass(frozen=True)
class NoteHitTarget:
    """Clickable/draggable engraved notehead in logical screen coordinates."""

    cx: float
    cy: float
    radius: float
    source_note_idx: int
    pitch: int
    abs_beat: float
    staff_step: int
    sub_staff: int
    phrase_id: str = ""
    staff_id: str = ""


@dataclass(frozen=True)
class SubStaffLayout:
    """Vertical coordinate frame for one 5-line sub-staff (`treble`, `bass`, or `percussion`)."""

    sub_staff: int
    clef: str
    bottom_line_y: float  # Y of staff step 0 (bottom line)
    step_px: float        # vertical pixels per diatonic step (positive step goes UP)
    top_bound_y: float
    bottom_bound_y: float

    def step_to_y(self, step: float) -> float:
        return self.bottom_line_y - float(step) * self.step_px

    def y_to_step(self, y: float) -> int:
        return int(round((self.bottom_line_y - float(y)) / max(1.0, self.step_px)))


@dataclass
class StaffRenderOutput:
    """Geometry and interactive hit targets returned by `draw_engraved_staff(...)`."""

    measure_x0: float
    measure_w: float
    left_beat: float
    px_per_beat: float
    sub_staves: list[SubStaffLayout] = field(default_factory=list)
    note_hits: list[NoteHitTarget] = field(default_factory=list)

    def x_to_beat(self, screen_x: float) -> float:
        return self.left_beat + (float(screen_x) - self.measure_x0) / max(8.0, self.px_per_beat)

    def beat_to_x(self, beat: float) -> float:
        return self.measure_x0 + (float(beat) - self.left_beat) * self.px_per_beat

    def hit_note(self, sx: float, sy: float) -> NoteHitTarget | None:
        best: NoteHitTarget | None = None
        best_d2 = 1e18
        for nh in self.note_hits:
            dx = sx - nh.cx
            dy = sy - nh.cy
            d2 = dx * dx + dy * dy
            r = max(8.0, nh.radius)
            if d2 <= r * r and d2 < best_d2:
                best_d2 = d2
                best = nh
        return best

    def pick_sub_staff(self, sy: float) -> SubStaffLayout | None:
        if not self.sub_staves:
            return None
        if len(self.sub_staves) == 1:
            return self.sub_staves[0]
        # Nearest vertical center (between bottom_line_y and top_line_y)
        best = self.sub_staves[0]
        best_dist = 1e18
        for ss in self.sub_staves:
            mid_y = ss.step_to_y(4.0)
            d = abs(sy - mid_y)
            if d < best_dist:
                best_dist = d
                best = ss
        return best

    def screen_to_beat_and_midi(self, sx: float, sy: float, staff: EngravedStaff) -> tuple[float, int, int] | None:
        """Convert logical `(sx, sy)` inside the measure area to `(beat, midi_pitch, staff_step)`."""
        if sx < self.measure_x0 or sx > self.measure_x0 + self.measure_w:
            return None
        ss = self.pick_sub_staff(sy)
        if ss is None:
            return None
        beat = max(0.0, self.x_to_beat(sx))
        step = max(-6, min(14, ss.y_to_step(sy)))
        bar_i = int(beat // max(0.25, float(staff.beats_per_bar)))
        bar_ki = (
            staff.measures[bar_i].key_info
            if (0 <= bar_i < len(staff.measures) and staff.measures[bar_i].key_info is not None)
            else staff.key_info
        )
        midi = staff_step_to_midi(step, ss.clef, bar_ki)
        return beat, midi, step


# ---------------------------------------------------------------------------
# Vector Engraving Primitives
# ---------------------------------------------------------------------------


def _ellipse_points(
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    *,
    angle_deg: float = -18.0,
    segments: int = 12,
) -> list[tuple[float, float]]:
    ang = math.radians(angle_deg)
    ca, sa = math.cos(ang), math.sin(ang)
    pts: list[tuple[float, float]] = []
    for i in range(segments):
        t = (2.0 * math.pi * i) / segments
        px = rx * math.cos(t)
        py = ry * math.sin(t)
        pts.append((cx + px * ca - py * sa, cy + px * sa + py * ca))
    return pts


def draw_treble_clef(sc: Any, C: Any, x: float, bottom_line_y: float, line_gap: float, color: Any) -> None:
    """Draw a stylized vector Treble (G) clef centered on line 2 (G4)."""
    g = line_gap
    cy = bottom_line_y - g  # Line 2 (G4)
    # Main G-clef loop & top crown
    pts = [
        (x + g * 0.15, bottom_line_y + g * 1.15),
        (x - g * 0.10, bottom_line_y + g * 1.35),
        (x - g * 0.25, bottom_line_y + g * 1.05),
        (x + g * 0.08, bottom_line_y + g * 0.20),
        (x + g * 0.28, bottom_line_y - g * 2.50),
        (x + g * 0.15, bottom_line_y - g * 4.55),
        (x - g * 0.05, bottom_line_y - g * 4.85),
        (x - g * 0.22, bottom_line_y - g * 4.25),
        (x - g * 0.05, bottom_line_y - g * 3.10),
        (x + g * 0.48, bottom_line_y - g * 1.95),
        (x + g * 0.62, bottom_line_y - g * 0.90),
        (x + g * 0.42, bottom_line_y - g * 0.15),
        (x - g * 0.18, bottom_line_y - g * 0.08),
        (x - g * 0.55, bottom_line_y - g * 0.55),
        (x - g * 0.48, bottom_line_y - g * 1.35),
        (x - g * 0.05, bottom_line_y - g * 1.68),
        (x + g * 0.34, bottom_line_y - g * 1.40),
        (x + g * 0.26, cy - g * 0.05),
        (x - g * 0.02, cy + g * 0.10),
    ]
    sc.polyline(pts, stroke_width=max(1.6, g * 0.19), color=color)
    # Small bottom curl dot
    sc.rounded_rect(x - g * 0.30, bottom_line_y + g * 0.92, g * 0.34, g * 0.34, corner_radius=g * 0.17, fill=color)


def draw_bass_clef(sc: Any, C: Any, x: float, bottom_line_y: float, line_gap: float, color: Any) -> None:
    """Draw a crisp vector Bass (F) clef centered on line 4 (F3)."""
    g = line_gap
    fy = bottom_line_y - 3.0 * g  # Line 4 (F3)
    # Starting dot on F3 line
    sc.rounded_rect(x - g * 0.58, fy - g * 0.26, g * 0.52, g * 0.52, corner_radius=g * 0.26, fill=color)
    # Curved F-clef hook
    pts = [
        (x - g * 0.36, fy - g * 0.10),
        (x - g * 0.22, fy - g * 0.72),
        (x + g * 0.22, fy - g * 0.92),
        (x + g * 0.58, fy - g * 0.52),
        (x + g * 0.62, fy + g * 0.28),
        (x + g * 0.32, fy + g * 1.18),
        (x - g * 0.15, fy + g * 1.85),
        (x - g * 0.55, fy + g * 2.28),
    ]
    sc.polyline(pts, stroke_width=max(1.8, g * 0.22), color=color)
    # Two reference dots straddling the F3 line (spaces 3 & 4)
    dr = max(2.2, g * 0.24)
    sc.rounded_rect(x + g * 0.84, fy - g * 0.50 - dr * 0.5, dr, dr, corner_radius=dr * 0.5, fill=color)
    sc.rounded_rect(x + g * 0.84, fy + g * 0.50 - dr * 0.5, dr, dr, corner_radius=dr * 0.5, fill=color)


def draw_percussion_clef(sc: Any, C: Any, x: float, bottom_line_y: float, line_gap: float, color: Any) -> None:
    """Draw the classic twin vertical bar neutral percussion clef across lines 2..4."""
    g = line_gap
    top_y = bottom_line_y - 3.0 * g
    h = 2.0 * g
    bar_w = max(2.8, g * 0.32)
    sc.rounded_rect(x - g * 0.35, top_y, bar_w, h, corner_radius=1.0, fill=color)
    sc.rounded_rect(x + g * 0.18, top_y, bar_w, h, corner_radius=1.0, fill=color)


def draw_grand_brace(sc: Any, x: float, top_y: float, bot_y: float, color: Any) -> None:
    """Draw a vector piano brace `{` linking treble & bass staves."""
    mid_y = 0.5 * (top_y + bot_y)
    pts = [
        (x + 7.0, top_y),
        (x + 2.5, top_y + (mid_y - top_y) * 0.18),
        (x + 3.5, top_y + (mid_y - top_y) * 0.72),
        (x - 1.5, mid_y),
        (x + 3.5, mid_y + (bot_y - mid_y) * 0.28),
        (x + 2.5, mid_y + (bot_y - mid_y) * 0.82),
        (x + 7.0, bot_y),
    ]
    sc.polyline(pts, stroke_width=2.0, color=color)


def _draw_rest(sc: Any, C: Any, rest: EngravedRest, cx: float, ss: SubStaffLayout, line_gap: float, color: Any) -> None:
    g = line_gap
    fig = rest.figure
    if fig == "whole":
        # Hangs from 4th line (step 6)
        y4 = ss.step_to_y(6)
        sc.rounded_rect(cx - g * 0.55, y4, g * 1.10, g * 0.48, corner_radius=1.0, fill=color)
    elif fig == "half":
        # Sits on middle line (step 4)
        y3 = ss.step_to_y(4)
        sc.rounded_rect(cx - g * 0.55, y3 - g * 0.48, g * 1.10, g * 0.48, corner_radius=1.0, fill=color)
    elif fig == "quarter":
        # Classic sharp zigzag quarter rest across steps 7..1
        pts = [
            (cx - g * 0.22, ss.step_to_y(7.2)),
            (cx + g * 0.28, ss.step_to_y(5.5)),
            (cx - g * 0.24, ss.step_to_y(3.8)),
            (cx + g * 0.30, ss.step_to_y(2.1)),
            (cx - g * 0.20, ss.step_to_y(1.4)),
            (cx - g * 0.08, ss.step_to_y(0.4)),
        ]
        sc.polyline(pts, stroke_width=max(1.7, g * 0.19), color=color)
    else:
        # Eighth or sixteenth rest: diagonal stem + flag dot(s)
        stem = [(cx + g * 0.26, ss.step_to_y(5.6)), (cx - g * 0.20, ss.step_to_y(1.6))]
        sc.polyline(stem, stroke_width=max(1.5, g * 0.16), color=color)
        hook_count = 2 if fig == "sixteenth" else 1
        for hi in range(hook_count):
            hy = ss.step_to_y(5.3 - hi * 1.6)
            hx = cx - g * 0.26 - hi * g * 0.08
            sc.rounded_rect(hx - g * 0.14, hy - g * 0.14, g * 0.32, g * 0.32, corner_radius=g * 0.16, fill=color)
            sc.polyline(
                [(hx + g * 0.08, hy + g * 0.04), (hx + g * 0.46, hy - g * 0.08)],
                stroke_width=max(1.4, g * 0.15),
                color=color,
            )
    if rest.dotted:
        dy = ss.step_to_y(5.0)
        sc.rounded_rect(cx + g * 0.65, dy - 1.5, 3.0, 3.0, corner_radius=1.5, fill=color)


def _draw_flag(sc: Any, stem_x: float, tip_y: float, stem_dir: int, line_gap: float, count: int, color: Any) -> None:
    g = line_gap
    for fi in range(count):
        oy = tip_y + (fi * g * 0.68 if stem_dir > 0 else -fi * g * 0.68)
        dy_sign = 1.0 if stem_dir > 0 else -1.0
        pts = [
            (stem_x, oy),
            (stem_x + g * 0.55, oy + dy_sign * g * 0.48),
            (stem_x + g * 0.72, oy + dy_sign * g * 1.12),
            (stem_x + g * 0.42, oy + dy_sign * g * 1.62),
        ]
        sc.polyline(pts, stroke_width=max(1.7, g * 0.19), color=color)


def _draw_tie(sc: Any, x1: float, x2: float, y: float, curve_down: bool, line_gap: float, color: Any) -> None:
    if x2 <= x1 + 4.0:
        return
    sag = (line_gap * 0.52) * (1.0 if curve_down else -1.0)
    y0 = y + (line_gap * 0.38 if curve_down else -line_gap * 0.38)
    pts: list[tuple[float, float]] = []
    for k in range(7):
        t = k / 6.0
        px = x1 + (x2 - x1) * t
        arc = 4.0 * t * (1.0 - t) * sag
        pts.append((px, y0 + arc))
    sc.polyline(pts, stroke_width=1.4, color=color)


def _accidental_glyph(acc: str) -> str:
    if acc == "#":
        return "♯"
    if acc == "b":
        return "♭"
    if acc == "n":
        return "♮"
    return ""


# ---------------------------------------------------------------------------
# Main Staff Renderer
# ---------------------------------------------------------------------------


def compute_staff_header_width(staff: EngravedStaff, line_gap: float) -> float:
    """Compute pinned left header width (Clef + Key Sig + Time Sig) in logical pixels."""
    n_acc = 0 if staff.clef == "percussion" else abs(staff.key_info.fifths)
    clef_w = line_gap * 3.0
    key_w = n_acc * (line_gap * 0.92) + (line_gap * 0.6 if n_acc > 0 else 0.0)
    meter_w = line_gap * 2.4
    return max(58.0, clef_w + key_w + meter_w + 10.0)


def recommended_staff_height(clef: str, line_gap: float = 9.0, *, has_lyrics: bool = False) -> float:
    """Recommended vertical height for one staff band in single or multi-stave views."""
    extra_lyr = line_gap * 2.2 if has_lyrics else 0.0
    if clef == "grand":
        return line_gap * 14.5 + extra_lyr
    return line_gap * 9.5 + extra_lyr


def draw_engraved_staff(
    sc: Any,
    C: Any,
    staff: EngravedStaff,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    left_beat: float = 0.0,
    px_per_beat: float = 56.0,
    line_gap: float = 9.5,
    selected_note_indices: Sequence[int] = (),
    is_derived: bool = False,
    phrase_id: str = "",
    staff_id: str = "",
    show_bar_numbers: bool = True,
    header_w_override: float | None = None,
    connect_barlines_top_y: float | None = None,
    connect_barlines_bot_y: float | None = None,
    accent_hex: int = 0xF8FAFC,
) -> StaffRenderOutput:
    """Draw a complete engraved staff (header + clipped scrollable measures) onto `ScreenCanvas`."""
    sel_set = set(selected_note_indices)
    step_px = line_gap * 0.5
    header_w = header_w_override if header_w_override is not None else compute_staff_header_width(staff, line_gap)
    header_w = min(header_w, max(44.0, w * 0.35))
    measure_x0 = x + header_w
    measure_w = max(40.0, w - header_w)

    # Vertical sub-staff placement
    sub_staves: list[SubStaffLayout] = []
    if staff.clef == "grand":
        staff_span = 4.0 * line_gap
        grand_gap = 4.4 * line_gap
        total_span = 2.0 * staff_span + grand_gap
        top_offset = max(line_gap * 2.0, (h - total_span) * 0.44)
        treble_top_y = y + top_offset
        treble_bot_y = treble_top_y + staff_span
        bass_top_y = treble_bot_y + grand_gap
        bass_bot_y = bass_top_y + staff_span
        mid_split = 0.5 * (treble_bot_y + bass_top_y)
        sub_staves.append(SubStaffLayout(0, "treble", treble_bot_y, step_px, y, mid_split))
        sub_staves.append(SubStaffLayout(1, "bass", bass_bot_y, step_px, mid_split, y + h))
    else:
        staff_span = 4.0 * line_gap
        top_offset = max(line_gap * 2.2, (h - staff_span) * 0.44)
        bot_y = y + top_offset + staff_span
        sub_staves.append(SubStaffLayout(0, staff.clef, bot_y, step_px, y, y + h))

    out = StaffRenderOutput(
        measure_x0=measure_x0,
        measure_w=measure_w,
        left_beat=left_beat,
        px_per_beat=px_per_beat,
        sub_staves=sub_staves,
    )

    line_col = C.from_hex(0x475569)
    bar_col = C.from_hex(0x64748B)
    ink_col = C.from_hex(0xFBBF24 if is_derived else accent_hex)
    sel_col = C.from_hex(0x38BDF8)
    rest_col = C.from_hex(0x94A3B8)
    lyric_col = C.from_hex(0xCBD5E1)
    bg_col = C.from_hex(0x0B1220)
    bg_alt = C.from_hex(0x0E1729)
    hdr_bg = C.from_hex(0x0D1526)

    # 1. Pinned Header Background (Clef + Key Signature + Time Signature)
    sc.rounded_rect(x, y, header_w, h, corner_radius=0.0, fill=hdr_bg)
    top_line_all = sub_staves[0].step_to_y(8)
    bot_line_all = sub_staves[-1].step_to_y(0)

    # Draw staff lines across header + left boundary bar
    for ss in sub_staves:
        for ln in range(5):
            ly = ss.step_to_y(ln * 2)
            sc.rounded_rect(x + 8.0, ly - 0.5, header_w - 8.0, 1.1, fill=line_col)

    sc.rounded_rect(x + 8.0, top_line_all, 1.6, max(1.0, bot_line_all - top_line_all), fill=bar_col)
    if staff.clef == "grand":
        draw_grand_brace(sc, x + 1.0, top_line_all, bot_line_all, C.from_hex(0x94A3B8))

    # Clef + Key Sig + Time Sig on each sub-staff
    ts_parts = staff.time_sig.split("/")
    ts_num = ts_parts[0] if len(ts_parts) == 2 else "4"
    ts_den = ts_parts[1] if len(ts_parts) == 2 else "4"
    acc_glyph = staff.key_info.accidental_glyph
    clef_x = x + 22.0

    for ss in sub_staves:
        if ss.clef == "treble":
            draw_treble_clef(sc, C, clef_x, ss.bottom_line_y, line_gap, C.from_hex(0xE2E8F0))
        elif ss.clef == "bass":
            draw_bass_clef(sc, C, clef_x, ss.bottom_line_y, line_gap, C.from_hex(0xE2E8F0))
        else:
            draw_percussion_clef(sc, C, clef_x, ss.bottom_line_y, line_gap, C.from_hex(0xE2E8F0))

        # Key signature accidentals
        sig_steps = staff.key_info.signature_steps(ss.clef)
        kx = clef_x + line_gap * 1.45
        for stp in sig_steps:
            ay = ss.step_to_y(stp) - line_gap * 0.72
            sc.text(kx, ay, acc_glyph, font_size=max(11.0, line_gap * 1.38), bold=True, color=C.from_hex(0xCBD5E1))
            kx += line_gap * 0.90

        # Stacked Time Signature
        tx = kx + (line_gap * 0.45 if sig_steps else line_gap * 0.15)
        ts_font = max(11.5, line_gap * 1.55)
        sc.text(tx, ss.step_to_y(8) - line_gap * 0.18, ts_num, font_size=ts_font, bold=True, color=C.from_hex(0xE2E8F0))
        sc.text(tx, ss.step_to_y(4) - line_gap * 0.18, ts_den, font_size=ts_font, bold=True, color=C.from_hex(0xE2E8F0))

    # Divider line between pinned header & scrollable measures
    sc.rounded_rect(measure_x0 - 1.0, y, 1.0, h, fill=C.from_hex(0x1E293B))

    # 2. Clipped Scrollable Measures Zone
    sc.push_clip(measure_x0, y, measure_w, h)
    vis_start_beat = left_beat - 1.0
    vis_end_beat = left_beat + (measure_w / max(8.0, px_per_beat)) + 1.0

    # Measure backgrounds & barlines
    for m in staff.measures:
        m_end = m.start_beat + m.dur_beats
        if m_end < vis_start_beat or m.start_beat > vis_end_beat:
            continue
        mx1 = out.beat_to_x(m.start_beat)
        mx2 = out.beat_to_x(m_end)
        if m.bar_idx % 2 == 1:
            sc.rounded_rect(mx1, y, max(1.0, mx2 - mx1), h, fill=bg_alt)

        # Bar number (and modulation key tag if key changes at this bar!) above top staff line
        if show_bar_numbers and mx1 >= measure_x0 - 8.0:
            if m.key_change_from is not None and m.key_info is not None:
                short_k = m.key_info.key.replace(" major", " maj").replace(" minor", " min")
                sc.text(
                    mx1 + 4.0,
                    max(y + 1.0, top_line_all - line_gap * 1.90),
                    f"{m.bar_idx + 1} · {short_k}",
                    font_size=9.5,
                    mono=True,
                    bold=True,
                    color=C.from_hex(0xC084FC),
                )
            else:
                sc.text(
                    mx1 + 4.0,
                    max(y + 1.0, top_line_all - line_gap * 1.85),
                    str(m.bar_idx + 1),
                    font_size=9.5,
                    mono=True,
                    bold=True,
                    color=C.from_hex(0x64748B),
                )

    # Continuous horizontal staff lines across the measure zone
    for ss in sub_staves:
        for ln in range(5):
            ly = ss.step_to_y(ln * 2)
            sc.rounded_rect(measure_x0, ly - 0.5, measure_w, 1.1, fill=line_col)

    # Vertical measure barlines (end double-barline & inline modulation double-barlines + new key signatures)
    bar_y0 = connect_barlines_top_y if connect_barlines_top_y is not None else top_line_all
    bar_y1 = connect_barlines_bot_y if connect_barlines_bot_y is not None else bot_line_all
    bar_h = max(1.0, bar_y1 - bar_y0)
    kc_pad_by_bar: dict[int, float] = {}
    for m in staff.measures:
        m_end = m.start_beat + m.dur_beats
        if m_end < vis_start_beat or m.start_beat > vis_end_beat:
            continue
        # Mid-score Key Change double barline + cautionary naturals + new key signature (`SPEC-060`)
        if m.key_change_from is not None and m.key_info is not None:
            mx_kc = out.beat_to_x(m.start_beat)
            if measure_x0 - 4.0 <= mx_kc <= measure_x0 + measure_w + 4.0:
                sc.rounded_rect(mx_kc - 3.6, bar_y0, 1.2, bar_h, fill=C.from_hex(0xC084FC))
                sc.rounded_rect(mx_kc - 0.6, bar_y0, 1.4, bar_h, fill=C.from_hex(0xC084FC))
            old_ki = m.key_change_from
            new_ki = m.key_info
            need_cancel = (new_ki.fifths == 0 and old_ki.fifths != 0) or (old_ki.fifths * new_ki.fifths < 0)
            max_glyphs = (abs(old_ki.fifths) if need_cancel else 0) + abs(new_ki.fifths)
            for ss in sub_staves:
                if ss.clef == "percussion":
                    continue
                kx_in = mx_kc + 3.5
                if need_cancel:
                    for stp in old_ki.signature_steps(ss.clef):
                        if measure_x0 <= kx_in <= measure_x0 + measure_w:
                            sc.text(kx_in, ss.step_to_y(stp) - line_gap * 0.72, "♮", font_size=max(10.5, line_gap * 1.28), bold=True, color=C.from_hex(0x94A3B8))
                        kx_in += line_gap * 0.78
                n_glyph = new_ki.accidental_glyph
                if n_glyph:
                    for stp in new_ki.signature_steps(ss.clef):
                        if measure_x0 <= kx_in <= measure_x0 + measure_w:
                            sc.text(kx_in, ss.step_to_y(stp) - line_gap * 0.72, n_glyph, font_size=max(10.5, line_gap * 1.32), bold=True, color=C.from_hex(0xE9D5FF))
                        kx_in += line_gap * 0.84
            if max_glyphs > 0:
                kc_pad_by_bar[m.bar_idx] = min(px_per_beat * 0.65, 5.0 + max_glyphs * line_gap * 0.84)
        bx_end = out.beat_to_x(m_end)
        if measure_x0 - 4.0 <= bx_end <= measure_x0 + measure_w + 4.0:
            if m.bar_idx == staff.total_bars - 1:
                sc.rounded_rect(bx_end - 5.0, bar_y0, 1.2, bar_h, fill=bar_col)
                sc.rounded_rect(bx_end - 2.0, bar_y0, 3.0, bar_h, fill=C.from_hex(0x94A3B8))
            else:
                sc.rounded_rect(bx_end - 0.6, bar_y0, 1.2, bar_h, fill=bar_col)

    # 3. Draw Rests, Beams, Stems, Noteheads, Ties, Articulations & Lyrics
    nh_rx = line_gap * 0.56
    nh_ry = line_gap * 0.39
    stem_len = line_gap * 3.15
    # Slight right-inset within a beat slot so beat-0 noteheads don't collide with barlines
    onset_pad_x = min(line_gap * 1.1, px_per_beat * 0.22)

    ss_by_idx = {ss.sub_staff: ss for ss in sub_staves}

    for m in staff.measures:
        m_end = m.start_beat + m.dur_beats
        if m_end < vis_start_beat or m.start_beat > vis_end_beat:
            continue

        # Rests
        bar_kc_pad = kc_pad_by_bar.get(m.bar_idx, 0.0)
        for r in m.rests:
            ss = ss_by_idx.get(r.sub_staff)
            if ss is None:
                continue
            r_extra = bar_kc_pad if (r.beat_in_bar <= 0.01 and r.figure != "whole") else 0.0
            rx_pos = out.beat_to_x(r.abs_beat + (r.dur_beats * 0.5 if r.figure == "whole" else 0.0)) + (
                0.0 if r.figure == "whole" else (onset_pad_x + r_extra)
            )
            if rx_pos < measure_x0 - 20.0 or rx_pos > measure_x0 + measure_w + 20.0:
                continue
            _draw_rest(sc, C, r, rx_pos, ss, line_gap, rest_col)

        # Precompute beam stem-tip overrides
        chord_beam_tip_y: dict[int, float] = {}
        for bm in m.beams:
            if len(bm.chord_indices) < 2:
                continue
            ss = ss_by_idx.get(bm.sub_staff)
            if ss is None:
                continue
            c_first = m.chords[bm.chord_indices[0]]
            c_last = m.chords[bm.chord_indices[-1]]
            x_first = out.beat_to_x(c_first.abs_beat) + onset_pad_x + (nh_rx * 0.88 if bm.stem_dir > 0 else -nh_rx * 0.88)
            x_last = out.beat_to_x(c_last.abs_beat) + onset_pad_x + (nh_rx * 0.88 if bm.stem_dir > 0 else -nh_rx * 0.88)

            # Anchor beam outer height past the most extreme notehead in the group
            if bm.stem_dir > 0:
                y_f = ss.step_to_y(c_first.max_step) - stem_len
                y_l = ss.step_to_y(c_last.max_step) - stem_len
            else:
                y_f = ss.step_to_y(c_first.min_step) + stem_len
                y_l = ss.step_to_y(c_last.min_step) + stem_len

            # Clamp beam tilt for tidy engraving
            dx_span = max(1.0, x_last - x_first)
            max_dy = min(line_gap * 1.4, dx_span * 0.28)
            if abs(y_l - y_f) > max_dy:
                mid = 0.5 * (y_f + y_l)
                half = 0.5 * max_dy * (1.0 if y_l > y_f else -1.0)
                y_f, y_l = mid - half, mid + half

            # Shift entire beam outward if any interior chord gets too close
            for ci in bm.chord_indices:
                ch = m.chords[ci]
                cx = out.beat_to_x(ch.abs_beat) + onset_pad_x + (nh_rx * 0.88 if bm.stem_dir > 0 else -nh_rx * 0.88)
                t = (cx - x_first) / dx_span
                by = y_f + (y_l - y_f) * t
                if bm.stem_dir > 0:
                    need_y = ss.step_to_y(ch.max_step) - line_gap * 2.2
                    if by > need_y:
                        shift = by - need_y
                        y_f -= shift
                        y_l -= shift
                else:
                    need_y = ss.step_to_y(ch.min_step) + line_gap * 2.2
                    if by < need_y:
                        shift = need_y - by
                        y_f += shift
                        y_l += shift

            for ci in bm.chord_indices:
                ch = m.chords[ci]
                cx = out.beat_to_x(ch.abs_beat) + onset_pad_x + (nh_rx * 0.88 if bm.stem_dir > 0 else -nh_rx * 0.88)
                t = (cx - x_first) / dx_span
                chord_beam_tip_y[ci] = y_f + (y_l - y_f) * t

            # Draw primary 8th beam polygon
            b_thick = max(2.8, line_gap * 0.34)
            by_dir = 1.0 if bm.stem_dir > 0 else -1.0
            is_sel_bm = any(n.source_note_idx in sel_set for ci in bm.chord_indices for n in m.chords[ci].notes)
            bm_col = sel_col if is_sel_bm else ink_col
            sc.polygon(
                [
                    (x_first - 0.6, y_f),
                    (x_last + 0.6, y_l),
                    (x_last + 0.6, y_l + by_dir * b_thick),
                    (x_first - 0.6, y_f + by_dir * b_thick),
                ],
                fill=bm_col,
            )
            # Draw secondary 16th beam segments where adjacent/individual chords are 16ths
            if bm.beam_levels >= 2:
                off2 = by_dir * (b_thick + max(2.2, line_gap * 0.24))
                # Connect runs of 16th chords, or draw short stub for isolated 16th
                idx_list = list(bm.chord_indices)
                k = 0
                while k < len(idx_list):
                    ci = idx_list[k]
                    if m.chords[ci].figure != "sixteenth":
                        k += 1
                        continue
                    k_end = k
                    while k_end + 1 < len(idx_list) and m.chords[idx_list[k_end + 1]].figure == "sixteenth":
                        k_end += 1
                    c_a = m.chords[idx_list[k]]
                    c_b = m.chords[idx_list[k_end]]
                    xa = out.beat_to_x(c_a.abs_beat) + onset_pad_x + (nh_rx * 0.88 if bm.stem_dir > 0 else -nh_rx * 0.88)
                    xb = out.beat_to_x(c_b.abs_beat) + onset_pad_x + (nh_rx * 0.88 if bm.stem_dir > 0 else -nh_rx * 0.88)
                    if k == k_end:
                        # Short inward stub
                        stub = min(line_gap * 1.1, dx_span * 0.35)
                        if k == 0:
                            xb = xa + stub
                        else:
                            xa = xb - stub
                    ta = (xa - x_first) / dx_span
                    tb = (xb - x_first) / dx_span
                    ya = y_f + (y_l - y_f) * ta + off2
                    yb = y_f + (y_l - y_f) * tb + off2
                    sc.polygon(
                        [
                            (xa - 0.4, ya),
                            (xb + 0.4, yb),
                            (xb + 0.4, yb + by_dir * b_thick * 0.85),
                            (xa - 0.4, ya + by_dir * b_thick * 0.85),
                        ],
                        fill=bm_col,
                    )
                    k = k_end + 1

        # Draw Tuplet Brackets & Ratio Labels (`┌── 3 ──┐`, `┌── 5 ──┐`, `┌── 3:2 ──┐`) (`SPEC-041`)
        tup_col = C.from_hex(0xFBBF24)
        for tup in m.tuplets:
            ss = ss_by_idx.get(tup.sub_staff)
            if ss is None or len(tup.chord_indices) < 2:
                continue
            c_first = m.chords[tup.chord_indices[0]]
            c_last = m.chords[tup.chord_indices[-1]]
            tx0 = out.beat_to_x(c_first.abs_beat) + onset_pad_x - nh_rx * 0.9
            tx1 = out.beat_to_x(c_last.abs_beat) + onset_pad_x + nh_rx * 0.9
            if tx1 < measure_x0 - 12.0 or tx0 > measure_x0 + measure_w + 12.0:
                continue
            # Position bracket cleanly outside stems / beams
            if tup.above:
                top_ys = [
                    chord_beam_tip_y.get(ci, ss.step_to_y(m.chords[ci].max_step) - (stem_len if m.chords[ci].stem_dir > 0 else line_gap * 0.9))
                    for ci in tup.chord_indices
                ]
                by = min(min(top_ys), ss.step_to_y(8)) - line_gap * 1.15
                hook_dy = 4.5
                txt_y = by - 6.0
            else:
                bot_ys = [
                    chord_beam_tip_y.get(ci, ss.step_to_y(m.chords[ci].min_step) + (stem_len if m.chords[ci].stem_dir < 0 else line_gap * 0.9))
                    for ci in tup.chord_indices
                ]
                by = max(max(bot_ys), ss.step_to_y(0)) + line_gap * 1.15
                hook_dy = -4.5
                txt_y = by - 5.0
            mid_x = 0.5 * (tx0 + tx1)
            gap_half = max(8.0, len(tup.label) * 3.8 + 4.0)
            if (mid_x - gap_half) > tx0 + 2.0:
                sc.polyline([(tx0, by + hook_dy), (tx0, by), (mid_x - gap_half, by)], stroke_width=1.3, color=tup_col)
                sc.polyline([(mid_x + gap_half, by), (tx1, by), (tx1, by + hook_dy)], stroke_width=1.3, color=tup_col)
            else:
                sc.polyline([(tx0, by + hook_dy), (tx0, by), (tx1, by), (tx1, by + hook_dy)], stroke_width=1.3, color=tup_col)
            sc.text(
                mid_x - len(tup.label) * 3.0,
                txt_y,
                tup.label,
                font_size=max(9.0, line_gap * 1.05),
                mono=True,
                bold=True,
                color=tup_col,
            )

        # Draw each Chord (ledgers, stem, flags, noteheads, accidentals, dots, ties, articulations, lyrics)
        for ci, ch in enumerate(m.chords):
            ss = ss_by_idx.get(ch.sub_staff)
            if ss is None or not ch.notes:
                continue
            ch_extra = bar_kc_pad if ch.beat_in_bar <= 0.01 else 0.0
            cx = out.beat_to_x(ch.abs_beat) + onset_pad_x + ch_extra
            if cx < measure_x0 - 24.0 or cx > measure_x0 + measure_w + 24.0:
                continue

            chord_sel = any(n.source_note_idx in sel_set for n in ch.notes)
            ch_col = sel_col if chord_sel else ink_col

            # Ledger lines
            for l_step in ch.ledger_steps:
                ly = ss.step_to_y(l_step)
                sc.rounded_rect(cx - nh_rx * 1.55, ly - 0.6, nh_rx * 3.10, 1.2, fill=C.from_hex(0x94A3B8))

            # Stem (for non-whole figures)
            if ch.stem_dir != 0:
                stem_x = cx + (nh_rx * 0.88 if ch.stem_dir > 0 else -nh_rx * 0.88)
                y_bot_head = ss.step_to_y(ch.min_step)
                y_top_head = ss.step_to_y(ch.max_step)
                if ci in chord_beam_tip_y:
                    tip_y = chord_beam_tip_y[ci]
                else:
                    tip_y = (y_top_head - stem_len) if ch.stem_dir > 0 else (y_bot_head + stem_len)
                y_s0 = min(y_bot_head, y_top_head, tip_y)
                y_s1 = max(y_bot_head, y_top_head, tip_y)
                sc.rounded_rect(stem_x - 0.75, y_s0, 1.5, max(2.0, y_s1 - y_s0), fill=ch_col)
                # Flags for unbeamed 8th / 16th chords
                if ci not in chord_beam_tip_y and ch.figure in ("eighth", "sixteenth"):
                    _draw_flag(sc, stem_x, tip_y, ch.stem_dir, line_gap, 2 if ch.figure == "sixteenth" else 1, ch_col)

            # Individual noteheads inside chord
            for nt in ch.notes:
                nx = cx + nt.head_dx * (nh_rx * 1.78)
                ny = ss.step_to_y(nt.staff_step)
                is_nt_sel = nt.source_note_idx in sel_set
                nt_col = sel_col if is_nt_sel else ink_col

                if nt.head_style == "x":
                    r = nh_rx * 0.85
                    sc.polyline([(nx - r, ny - r * 0.85), (nx + r, ny + r * 0.85)], stroke_width=1.8, color=nt_col)
                    sc.polyline([(nx - r, ny + r * 0.85), (nx + r, ny - r * 0.85)], stroke_width=1.8, color=nt_col)
                elif nt.head_style == "whole":
                    pts = _ellipse_points(nx, ny, nh_rx * 1.22, nh_ry * 1.08, angle_deg=-10.0)
                    sc.polygon(pts, fill=bg_col, stroke_width=2.0, stroke_color=nt_col)
                elif nt.head_style == "hollow":
                    pts = _ellipse_points(nx, ny, nh_rx * 1.05, nh_ry * 1.0, angle_deg=-18.0)
                    sc.polygon(pts, fill=bg_col, stroke_width=1.8, stroke_color=nt_col)
                else:
                    pts = _ellipse_points(nx, ny, nh_rx, nh_ry, angle_deg=-18.0)
                    sc.polygon(pts, fill=nt_col)

                # Accidental glyph
                if nt.accidental:
                    ag = _accidental_glyph(nt.accidental)
                    sc.text(
                        nx - line_gap * 1.42,
                        ny - line_gap * 0.72,
                        ag,
                        font_size=max(11.0, line_gap * 1.38),
                        bold=True,
                        color=sel_col if is_nt_sel else C.from_hex(0xE2E8F0),
                    )

                # Augmentation dot
                if ch.dotted:
                    dot_y = ny - (step_px * 0.65 if (nt.staff_step % 2 == 0) else 0.0)
                    sc.rounded_rect(nx + nh_rx * 1.45, dot_y - 1.7, 3.4, 3.4, corner_radius=1.7, fill=nt_col)

                # Tie arc to continuation segment
                if nt.tie_to_next:
                    x_next = out.beat_to_x(ch.abs_beat + ch.dur_beats) + onset_pad_x
                    _draw_tie(sc, nx + nh_rx * 0.7, x_next - nh_rx * 0.7, ny, ch.stem_dir >= 0, line_gap, nt_col)

                # Slide glissando diagonal line (Note Shell `slide`)
                if abs(nt.slide_in_st) > 0.1:
                    dy_in = nt.slide_in_st * step_px * 0.55
                    sc.polyline(
                        [(nx - line_gap * 1.6, ny + dy_in), (nx - nh_rx * 1.1, ny)],
                        stroke_width=1.5,
                        color=C.from_hex(0x38BDF8),
                    )
                if abs(nt.slide_out_st) > 0.1:
                    dy_out = -nt.slide_out_st * step_px * 0.55
                    sc.polyline(
                        [(nx + nh_rx * 1.1, ny), (nx + line_gap * 1.6, ny + dy_out)],
                        stroke_width=1.5,
                        color=C.from_hex(0x38BDF8),
                    )

                # Register hit target for interactive editing
                out.note_hits.append(
                    NoteHitTarget(
                        cx=nx,
                        cy=ny,
                        radius=max(8.5, line_gap * 0.95),
                        source_note_idx=nt.source_note_idx,
                        pitch=nt.pitch,
                        abs_beat=ch.abs_beat,
                        staff_step=nt.staff_step,
                        sub_staff=ch.sub_staff,
                        phrase_id=phrase_id,
                        staff_id=staff_id,
                    )
                )

            # Chord-level articulations (from Note Shells + percussion open/mute)
            artics: list[str] = []
            for nt in ch.notes:
                for a in nt.articulations:
                    if a not in artics:
                        artics.append(a)
            if artics:
                # Place opposite the stem side (above top note if stem down, below bottom if stem up)
                above = ch.stem_dir <= 0
                ay = (ss.step_to_y(ch.max_step) - line_gap * 1.45) if above else (ss.step_to_y(ch.min_step) + line_gap * 0.65)
                for a_idx, art in enumerate(artics):
                    oy = ay + (-a_idx * line_gap * 0.95 if above else a_idx * line_gap * 0.95)
                    a_col = C.from_hex(0x38BDF8)
                    if art == "staccato":
                        sc.rounded_rect(cx - 1.8, oy + 2.0, 3.6, 3.6, corner_radius=1.8, fill=a_col)
                    elif art == "accent":
                        sc.text(cx - 4.0, oy - 3.0, ">", font_size=11.0, bold=True, color=C.from_hex(0xF59E0B))
                    elif art == "vibrato":
                        sc.text(cx - 4.5, oy - 3.0, "~", font_size=11.0, bold=True, color=C.from_hex(0xC084FC))
                    elif art == "tremolo":
                        sc.text(cx - 5.0, oy - 3.0, "///", font_size=8.5, bold=True, color=C.from_hex(0xF472B6))
                    elif art == "swell":
                        sc.text(cx - 7.0, oy - 3.0, "<>", font_size=9.0, bold=True, color=C.from_hex(0x34D399))
                    elif art == "open":
                        sc.rounded_rect(cx - 3.2, oy, 6.4, 6.4, corner_radius=3.2, fill=bg_col, border_width=1.3, border_color=C.from_hex(0xE2E8F0))

            # Aligned Lyrics syllable beneath the bottom-most staff line
            if ch.syllable and ch.sub_staff == sub_staves[-1].sub_staff:
                lyr_y = min(y + h - 14.0, sub_staves[-1].bottom_line_y + line_gap * 1.75)
                sc.text(
                    cx - min(18.0, len(ch.syllable) * 3.1),
                    lyr_y,
                    ch.syllable[:14],
                    font_size=10.0,
                    color=lyric_col,
                )

    sc.pop_clip()
    return out
