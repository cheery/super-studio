"""Functional Harmony `♫ Chd` Studio (Compact + Wide 16-Bar Mode), Split Topbar Root/Mode Selector & Piano Roll Tone-Role Renderer (`SPEC-081` / `WRK-083` / `WRK-085` / `WRK-086`).

Extracted into a dedicated mixin (`GessoHarmonyLabMixin`, inherited by `GessoLabMixin`)
to keep `lab.py`, `phrase_score.py`, and `gesso_app.py` cleanly below the 2,000-line `L02` budget.
"""
from __future__ import annotations

from core.harmony import (
    FUNCTION_COLORS,
    FUNCTION_SHORT,
    ChordSlotAnalysis,
    ChordSubstitute,
    IdentifiedChord,
    analyze_progression,
    append_progression_chord,
    classify_pitch_tone_role,
    identify_chord_pitches,
    infer_chord_root_pc,
    join_progression_bars,
    modal_characteristic_pcs,
    mode_characteristic_summary,
    move_progression_slot,
    replace_progression_slot,
    set_progression_slot_duration,
    split_progression_bars,
    suggest_substitutes,
)
from core.modulation import (
    find_pivot_chords,
    set_slot_modulation_key,
)
from core.procedural import (
    chord_presets_for_key,
    count_progression_bars,
    count_progression_beats,
    generate_chord_phrase,
    parse_chord_symbol,
    parse_key_signature,
)
from .shared import *  # noqa: F401,F403

_HARMONY_SECTION_OPTS: list[tuple[str, str]] = [
    ("verse", "Verse"),
    ("pre_chorus", "Pre-Ch"),
    ("chorus", "Chorus"),
    ("bridge", "Bridge"),
    ("floating", "No-I Float"),
    ("drone", "Drone"),
]

_HARMONY_SPICE_OPTS: list[tuple[str, str]] = [
    ("0.15", "Mild"),
    ("0.40", "Rich"),
    ("0.78", "Wild"),
]

_SUB_CAT_COLORS: dict[str, int] = {
    "functional": 0x0369A1,
    "modal_color": 0x0E7490,
    "borrowed": 0x7E22CE,
    "extension": 0xB45309,
}

_SUB_CAT_BRIGHT: dict[str, int] = {
    "functional": 0x38BDF8,
    "modal_color": 0x22D3EE,
    "borrowed": 0xC084FC,
    "extension": 0xFBBF24,
}

_SUB_CAT_LABELS: dict[str, str] = {
    "functional": "Func",
    "modal_color": "Modal",
    "borrowed": "Borrow",
    "extension": "Ext",
}

_CANON_ROOT_BY_PC: tuple[str, ...] = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")

_MAX_CHORD_CARDS_COMPACT = 8
_MAX_CHORD_CARDS_WIDE = 16
_MAX_SUB_BUTTONS = 6
_MINI_KB_LO = 48  # C3
_MINI_KB_HI = 71  # B4 (2 full octaves: 14 white keys)


def _fit_pitches_to_mini_keyboard(pitches: Sequence[int]) -> set[int]:
    """Map chord pitches into `[48, 71]` (`C3..B4`) by octave shifts, preserving inversion & bass."""
    pts = sorted({int(p) for p in pitches})
    if not pts:
        return set()
    shift = 0
    while pts[0] + shift < _MINI_KB_LO:
        shift += 12
    while pts[0] + shift >= _MINI_KB_LO + 12 and pts[-1] + shift > _MINI_KB_HI:
        shift -= 12
    fitted: set[int] = set()
    for p in pts:
        q = p + shift
        while q < _MINI_KB_LO:
            q += 12
        while q > _MINI_KB_HI:
            q -= 12
        fitted.add(q)
    return fitted

_MOD_STYLE_OPTS: list[tuple[str, str]] = [
    ("pivot", "Pivot"),
    ("dominant", "Dom V7"),
    ("parallel", "Parallel"),
    ("direct", "Direct"),
]

_CHORD_DUR_OPTS: tuple[tuple[str, float, str], ...] = (
    ("btn_lab_chd_dur_1", 1.0, "1b"),
    ("btn_lab_chd_dur_2", 2.0, "2b"),
    ("btn_lab_chd_dur_3", 3.0, "3b"),
    ("btn_lab_chd_dur_4", 4.0, "4b"),
    ("btn_lab_chd_dur_6", 6.0, "6b"),
    ("btn_lab_chd_dur_8", 8.0, "8b"),
)


def _fmt_beats_short(val: float) -> str:
    fv = float(val)
    if abs(fv - round(fv)) < 1e-6:
        return f"{int(round(fv))}b"
    return f"{fv:.2f}".rstrip("0").rstrip(".") + "b"


def _wrap_lines(text: str, max_chars: int, max_lines: int = 3) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        if len(cur) + 1 + len(w) <= max_chars:
            cur = f"{cur} {w}"
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines - 1:
                break
    rest_idx = sum(len(ln.split()) for ln in lines)
    if rest_idx < len(words):
        tail = " ".join(words[rest_idx:])
        lines.append(tail)
    return lines[:max_lines]



class GessoHarmonyLabDrawMixin:

    def _render_lab_harmony_wide(
        self,
        ctx: Any,
        *,
        ix: float,
        iy: float,
        iw: float,
        max_y: float,
        sel_blk: dict[str, Any] | None,
        direct_node: Node | None = None,
    ) -> None:
        """Render spacious Wide Harmony Studio (up to 16 bars, 11–12 px text, rich substitute cards, `WRK-086`/`WRK-112`)."""
        self._ensure_harmony_ui_state()
        if not self.is_playing:
            self._lab_chd_hearing = False
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cur_key = self._harmony_effective_key()
        mel_opts, chd_bar_opts = self._harmony_common_dropdowns()

        # === STEP 1: Wide Top Generation & Melody Bar ===
        s1_h = 68.0
        sc.rounded_rect(ix, iy, iw, s1_h, corner_radius=6.0, fill=C.from_hex(0x0B1222), border_width=1.0, border_color=C.from_hex(0x1E293B))
        mc_sum = mode_characteristic_summary(cur_key)
        lk_tag = " [Own Key]" if self._lab_chd_use_local_key else ""
        title_p = f"1 · Live Chords ({_display_name(direct_node)})" if direct_node is not None else "1 · Harmony Studio"
        hdr1 = f"{title_p}   ·   Key: {cur_key}{lk_tag}   ·   Meter: {self._harmony_active_time_sig()}" + (f"   ·   ◆ {mc_sum}" if mc_sum else "")
        sc.text(ix + 10.0, iy + 6.0, self._trunc(hdr1, iw - 20.0, 10.5, bold=True), font_size=10.5, bold=True, color=C.from_hex(0x34D399))

        ry = iy + 28.0
        tight_s1 = iw < 880.0
        prog_w = max(160.0, iw * (0.28 if tight_s1 else 0.36))
        sec_w = 78.0 if tight_s1 else 92.0
        spi_w = 56.0 if tight_s1 else 68.0
        gen_w = 52.0 if tight_s1 else 64.0
        fil_w = 50.0 if tight_s1 else 62.0
        nb.text_input(
            "lab_chd_prog", "",
            value=self._lab_chd_prog,
            placeholder="I | V | vi | IV | I | V | vi | IV",
            rect=(ix + 10.0, ry, prog_w, 28.0),
        )
        bx = ix + 15.0 + prog_w
        nb.dropdown("lab_chd_section", "", _HARMONY_SECTION_OPTS, value=self._lab_chd_section, rect=(bx, ry, sec_w, 28.0))
        bx += sec_w + 4.0
        nb.dropdown("lab_chd_spice", "", _HARMONY_SPICE_OPTS, value=self._lab_chd_spice, rect=(bx, ry, spi_w, 28.0))
        bx += spi_w + 4.0
        nb.button("btn_lab_chd_gen", "✦ Gen", accent=C.from_hex(0x059669), rect=(bx, ry, gen_w, 28.0))
        bx += gen_w + 4.0
        nb.button("btn_lab_chd_fill", "✦ Fill", accent=C.from_hex(0x0284C7), rect=(bx, ry, fil_w, 28.0))
        bx += fil_w + 6.0
        rem_m = (ix + iw - 10.0) - bx
        if rem_m >= 230.0:
            fm_w = 66.0 if tight_s1 else 88.0
            rd_w = 68.0 if tight_s1 else 98.0
            nb.dropdown("lab_chd_mel_sel", "", mel_opts, value=self._lab_chd_mel_id, rect=(bx, ry, rem_m - fm_w - rd_w - 8.0, 28.0))
            nb.button("btn_lab_chd_from_mel", "♪ Mel" if tight_s1 else "♪ From Mel", accent=C.from_hex(0x7C3AED), rect=(ix + iw - 10.0 - rd_w - 4.0 - fm_w, ry, fm_w, 28.0))
            nb.button("btn_lab_chd_read", "↓ Read" if tight_s1 else "↓ Read Chords", accent=C.from_hex(0x0D9488), rect=(ix + iw - 10.0 - rd_w, ry, rd_w, 28.0))
        elif rem_m >= 150.0:
            fm_w = 72.0 if tight_s1 else 90.0
            nb.dropdown("lab_chd_mel_sel", "", mel_opts, value=self._lab_chd_mel_id, rect=(bx, ry, rem_m - fm_w - 4.0, 28.0))
            nb.button("btn_lab_chd_from_mel", "♪ Mel" if tight_s1 else "♪ From Mel", accent=C.from_hex(0x7C3AED), rect=(ix + iw - 10.0 - fm_w, ry, fm_w, 28.0))

        cur_y = iy + s1_h + 8.0
        if bool(self._lab_chd_mod_open):
            cur_y = self._render_harmony_mod_bar(ctx, ix=ix, iy=cur_y, iw=iw)
        if bool(self._lab_chd_keys_open):
            cur_y = self._render_harmony_mini_keyboard(ctx, ix=ix, iy=cur_y, iw=iw)

        # === STEP 2: Up to 16 Color-Coded Chord Cards + `◀`/`▶` Reorder + `+ Bar` / `− Bar` ===
        raw_prog = self._lab_chd_prog.strip()
        slots = self._harmony_safe_analyze(raw_prog, cur_key)
        if slots:
            self._lab_chd_sel_slot = max(0, min(self._lab_chd_sel_slot, len(slots) - 1))
            self._lab_chd_pins = {i for i in self._lab_chd_pins if 0 <= i < len(slots)}
        else:
            self._lab_chd_sel_slot = 0
            self._lab_chd_pins.clear()

        ts_v = self._harmony_active_time_sig()
        tot_bt = count_progression_beats(raw_prog, time_sig=ts_v) if raw_prog else 0.0
        tot_bars = count_progression_bars(raw_prog, time_sig=ts_v) if raw_prog else 0
        bars_lbl = str(int(tot_bars)) if isinstance(tot_bars, int) or abs(float(tot_bars) - round(float(tot_bars))) < 1e-6 else f"{float(tot_bars):.2f}".rstrip("0").rstrip(".")
        bt_lbl = str(int(round(tot_bt))) if abs(tot_bt - round(tot_bt)) < 1e-6 else f"{tot_bt:.2f}".rstrip("0").rstrip(".")
        sc.text(
            ix + 2.0, cur_y + 3.0,
            f"2 · Chord Cards ({len(slots)} chords · {bt_lbl} beats / {bars_lbl} bars — click to hear, resize, reorder or swap)",
            font_size=10.5, bold=True, color=C.from_hex(0x38BDF8),
        )
        nb.button("btn_lab_chd_move_left", "◀", accent=C.from_hex(0x334155), rect=(ix + iw - 194.0, cur_y, 28.0, 22.0))
        nb.button("btn_lab_chd_move_right", "▶", accent=C.from_hex(0x334155), rect=(ix + iw - 162.0, cur_y, 28.0, 22.0))
        nb.button("btn_lab_chd_del_bar", "− Bar", accent=C.from_hex(0x334155), rect=(ix + iw - 126.0, cur_y, 58.0, 22.0))
        nb.button("btn_lab_chd_add_bar", "+ Bar", accent=C.from_hex(0x059669), rect=(ix + iw - 64.0, cur_y, 64.0, 22.0))
        cur_y += 26.0

        vis_slots = slots[:_MAX_CHORD_CARDS_WIDE]
        if vis_slots:
            cols = min(8, max(4, len(vis_slots))) if len(vis_slots) > 4 else max(1, len(vis_slots))
            cw = (iw - (cols - 1) * 6.0) / float(cols)
            ch = 44.0
            for si, sl in enumerate(vis_slots):
                row_i = si // cols
                col_i = si % cols
                cx_c = ix + col_i * (cw + 6.0)
                cy_c = cur_y + row_i * (ch + 6.0)
                fcol = FUNCTION_COLORS.get(sl.function, 0x38BDF8)
                is_sel = si == self._lab_chd_sel_slot
                is_pin = si in self._lab_chd_pins
                pin_pfx = "★ " if is_pin else ""
                card_lbl = f"{pin_pfx}{sl.token}" if sl.sounding_name == sl.token else f"{pin_pfx}{sl.token} · {sl.sounding_name}"
                nb.button(
                    f"btn_lab_chd_slot_{si}",
                    self._trunc(card_lbl, cw - 12.0, 10.5),
                    accent=C.from_hex(fcol if is_sel else 0x131D33),
                    rect=(cx_c, cy_c, cw, ch),
                )
                sc.rounded_rect(cx_c + 1.0, cy_c + 1.0, cw - 2.0, 3.5, corner_radius=1.5, fill=C.from_hex(0xA855F7 if sl.is_modulation else fcol))
                if sl.is_modulation:
                    sc.rounded_rect(cx_c, cy_c, cw, ch, corner_radius=5.0, fill=C(0, 0, 0, 0), border_width=1.6, border_color=C.from_hex(0xA855F7))
                if is_sel:
                    sc.rounded_rect(cx_c, cy_c, cw, ch, corner_radius=5.0, fill=C(0, 0, 0, 0), border_width=1.8, border_color=C.from_hex(0xF8FAFC))
                dur_tag = _fmt_beats_short(sl.dur_beats)
                is_custom_dur = abs(float(sl.dur_beats) - beats_per_bar(ts_v)) > 1e-4
                if sl.is_modulation and sl.slot_key:
                    mk_parts = sl.slot_key.split()
                    mk_short = f"→{mk_parts[0]} {mk_parts[1][:3]}" if len(mk_parts) >= 2 else f"→{sl.slot_key}"
                    bot_lbl = mk_short
                    bot_col = 0xF8FAFC if is_sel else 0xC084FC
                else:
                    bot_lbl = f"#{si + 1} · {dur_tag}"
                    bot_col = (0xFDE68A if is_custom_dur else 0xF8FAFC) if is_sel else (0xFBBF24 if is_custom_dur else 0x64748B)
                sc.text(
                    cx_c + 6.0, cy_c + ch - 13.0,
                    self._trunc(bot_lbl, cw - 24.0, 8.2, mono=True),
                    font_size=8.2, mono=True, bold=is_custom_dur or is_sel or sl.is_modulation,
                    color=C.from_hex(bot_col),
                )
                sc.text(
                    cx_c + cw - 14.0, cy_c + ch - 13.0,
                    FUNCTION_SHORT.get(sl.function, "·"),
                    font_size=8.8, mono=True, bold=True, color=C.from_hex(0xF8FAFC if is_sel else fcol),
                )
            rows_used = (len(vis_slots) + cols - 1) // cols
            cur_y += rows_used * (ch + 6.0) + 2.0
        else:
            chd_presets = chord_presets_for_key(cur_key)
            pw_c = (iw - 12.0) / 3.0
            for _pi, (_pbtn, (_plbl, _pprog)) in enumerate(zip(("btn_lab_chd_p1", "btn_lab_chd_p2", "btn_lab_chd_p3"), chd_presets)):
                nb.button(_pbtn, _plbl, accent=C.from_hex(0x1E293B), rect=(ix + (pw_c + 6.0) * _pi, cur_y, pw_c, 28.0))
            cur_y += 34.0

        # Chord function legend strip
        lx = ix + 2.0
        for fkey, flbl in (("tonic", "● Home (T)"), ("subdominant", "● Travel (S)"), ("dominant", "● Tension (D)"), ("modal_color", "● Modal Color (M)"), ("borrowed", "● Borrowed (B)")):
            sc.text(lx, cur_y, flbl, font_size=9.2, mono=True, bold=True, color=C.from_hex(FUNCTION_COLORS[fkey]))
            lx += len(flbl) * 6.0 + 16.0
        cur_y += 17.0

        # === Large, Readable "Why This Chord?" Card ===
        both_drawers = bool(self._lab_chd_mod_open) and bool(self._lab_chd_keys_open)
        if slots and (cur_y + 52.0 <= max_y - 40.0):
            sel_sl = slots[self._lab_chd_sel_slot]
            fcol = FUNCTION_COLORS.get(sel_sl.function, 0x38BDF8)
            why_h = 56.0 if both_drawers else 74.0
            sc.rounded_rect(ix, cur_y, iw, why_h, corner_radius=6.0, fill=C.from_hex(0x090F1C), border_width=1.1, border_color=C.from_hex(0x1E293B))
            sc.rounded_rect(ix, cur_y + 2.0, 4.5, why_h - 4.0, corner_radius=2.0, fill=C.from_hex(fcol))
            fit_tag = f"   ·   Melody fit {int(round(self._lab_chd_last_fit * 100))}%" if self._lab_chd_last_fit is not None else ""
            dur_s = _fmt_beats_short(sel_sl.dur_beats)
            sk_tag = f" · {sel_sl.slot_key}" if (sel_sl.slot_key and sel_sl.slot_key.lower() != cur_key.lower()) else ""
            hdr_s = f"Chord #{self._lab_chd_sel_slot + 1} ({dur_s}{sk_tag}):  {sel_sl.token} → {sel_sl.sounding_name}   ·   {sel_sl.role_label}   (Tension {int(round(sel_sl.tension * 100))}%){fit_tag}"
            # Right side: Beat-length selector (`Len: 1b 2b 3b 4b 6b 8b`) + Pin button
            pin_x = ix + iw - 98.0
            dur_bw = 32.0
            dur_gap = 4.0
            dur_row_w = len(_CHORD_DUR_OPTS) * (dur_bw + dur_gap) - dur_gap
            dur_x0 = pin_x - dur_row_w - 14.0
            sc.text(ix + 12.0, cur_y + 8.0, self._trunc(hdr_s, max(180.0, dur_x0 - ix - 52.0), 12.0, bold=True), font_size=12.0, bold=True, color=C.from_hex(fcol))
            sc.text(dur_x0 - 34.0, cur_y + 12.0, "Len:", font_size=9.6, mono=True, bold=True, color=C.from_hex(0x94A3B8))
            for di, (dbtn_id, dval, dlbl) in enumerate(_CHORD_DUR_OPTS):
                is_cur_d = abs(float(sel_sl.dur_beats) - dval) < 1e-4
                nb.button(
                    dbtn_id,
                    dlbl,
                    accent=C.from_hex(0x0284C7 if is_cur_d else 0x1E293B),
                    rect=(dur_x0 + di * (dur_bw + dur_gap), cur_y + 7.0, dur_bw, 24.0),
                )
            is_pinned = self._lab_chd_sel_slot in self._lab_chd_pins
            nb.button(
                "btn_lab_chd_pin",
                "★ Pinned" if is_pinned else "☆ Pin Bar",
                accent=C.from_hex(0xD97706 if is_pinned else 0x1E293B),
                rect=(pin_x, cur_y + 7.0, 88.0, 24.0),
            )
            w_lines = _wrap_lines(sel_sl.explanation, max(52, int((iw - 30.0) // 7.2)), max_lines=1 if both_drawers else 2)
            for li, ltxt in enumerate(w_lines):
                sc.text(ix + 12.0, cur_y + 31.0 + li * 18.0, ltxt, font_size=12.0, color=C.from_hex(0xF1F5F9 if li == 0 else 0xCBD5E1))
            cur_y += why_h + (6.0 if both_drawers else 10.0)

            # === Rich 2-Column Substitute Cards + Explicit Color Legend ===
            subs = self._harmony_safe_subs(raw_prog, self._lab_chd_sel_slot, cur_key)
            self._lab_chd_last_subs = subs
            sub_h = 36.0
            if subs and (cur_y + 20.0 + sub_h <= max_y - 42.0):
                sc.text(ix + 2.0, cur_y, "Swap & Hear Substitutes:", font_size=10.6, bold=True, color=C.from_hex(0xE2E8F0))
                slx = ix + 174.0
                for ck, clbl in (
                    ("functional", "● Functional (same role)"),
                    ("modal_color", "● Modal Color"),
                    ("borrowed", "● Borrowed (other key)"),
                    ("extension", "● Extension (7/9/sus)"),
                ):
                    if slx + len(clbl) * 6.0 < ix + iw:
                        sc.text(slx, cur_y + 1.0, clbl, font_size=9.4, mono=True, bold=True, color=C.from_hex(_SUB_CAT_BRIGHT[ck]))
                        slx += len(clbl) * 6.0 + 14.0
                cur_y += 20.0
                col_w2 = (iw - 8.0) / 2.0
                drawn_rows = 0
                for sub_i, sub in enumerate(subs[:_MAX_SUB_BUTTONS]):
                    sr = sub_i // 2
                    scol = sub_i % 2
                    sx_b = ix + scol * (col_w2 + 8.0)
                    sy_b = cur_y + sr * (sub_h + 6.0)
                    if sy_b + sub_h > max_y - 42.0:
                        break
                    drawn_rows = max(drawn_rows, sr + 1)
                    cat_tag = _SUB_CAT_LABELS.get(sub.category, sub.category)
                    chd_s = sub.token if sub.sounding_name == sub.token else f"{sub.token} ({sub.sounding_name})"
                    row_lbl = f"{chd_s}  [{cat_tag}]  —  {sub.explanation}"
                    nb.button(
                        f"btn_lab_chd_sub_{sub_i}",
                        self._trunc(row_lbl, col_w2 - 24.0, 11.4),
                        accent=C.from_hex(_SUB_CAT_COLORS.get(sub.category, 0x334155)),
                        rect=(sx_b, sy_b, col_w2, sub_h),
                    )
                cur_y += drawn_rows * (sub_h + 6.0) + 4.0
        else:
            self._lab_chd_last_subs = []

        # === STEP 3: Bottom Meter, Voicing, Hear & Drop Strip ===
        fy = max_y - 34.0
        sc.rounded_rect(ix, fy - 4.0, iw, 38.0, corner_radius=6.0, fill=C.from_hex(0x0B1222), border_width=1.0, border_color=C.from_hex(0x1E293B))
        tight_f = iw < 860.0
        mw_f = 76.0 if tight_f else 82.0
        bw_f = 76.0 if tight_f else 88.0
        ow_f = 60.0 if tight_f else 66.0
        vw_f = 84.0 if tight_f else 94.0
        gw_f = 82.0 if tight_f else 86.0
        fx = ix + 8.0
        nb.dropdown("lab_chd_meter", "", self._harmony_meter_options(), value=self._lab_chd_meter, rect=(fx, fy + 2.0, mw_f, 26.0))
        fx += mw_f + 5.0
        nb.dropdown("lab_chd_bars", "", chd_bar_opts, value=self._lab_chd_bars, rect=(fx, fy + 2.0, bw_f, 26.0))
        fx += bw_f + 5.0
        nb.dropdown("lab_chd_oct", "", [("2", "Oct 2"), ("3", "Oct 3"), ("4", "Oct 4"), ("5", "Oct 5")], value=self._lab_chd_oct, rect=(fx, fy + 2.0, ow_f, 26.0))
        fx += ow_f + 5.0
        nb.dropdown(
            "lab_chd_voicing", "",
            [("smooth", "Smooth VL"), ("close", "Close"), ("open", "Open"), ("drop2", "Drop2"), ("shell", "Shell"), ("power", "Power"), ("spread", "Spread")],
            value=self._lab_chd_voicing,
            rect=(fx, fy + 2.0, vw_f, 26.0),
        )
        fx += vw_f + 5.0
        nb.dropdown(
            "lab_chd_gate", "",
            [("0.5", "Gate 0.50"), ("0.8", "Gate 0.80"), ("0.95", "Gate 0.95"), ("1", "Gate 1.00")],
            value=self._lab_chd_gate,
            rect=(fx, fy + 2.0, gw_f, 26.0),
        )
        is_hr = bool(self.is_playing and self._lab_chd_hearing)
        sel_src = direct_node if direct_node is not None else (
            g.get(str(sel_blk["phrase_id"])) if (sel_blk and str(sel_blk.get("phrase_id")) in g) else None
        )
        can_upd = sel_src is not None and sel_src.is_derived and getattr(sel_src.origin, "command", "") == "phrase.chords"
        upd_w = 104.0 if tight_f else 118.0
        drp_w = 112.0 if tight_f else 128.0
        hr_w = 100.0 if tight_f else 132.0
        hr_lbl = "■ Stop" if is_hr else ("▶ Hear" if tight_f else "▶ Hear Progression")
        rx_f = ix + iw - 8.0
        if direct_node is not None:
            nb.button("btn_lab_chd_update", "↻ Apply Chords", accent=C.from_hex(0x10B981), rect=(rx_f - upd_w, fy + 2.0, upd_w, 26.0))
            rx_f -= upd_w + 5.0
        else:
            if can_upd:
                nb.button("btn_lab_chd_update", "↻ Update Chords", accent=C.from_hex(0x0284C7), rect=(rx_f - upd_w, fy + 2.0, upd_w, 26.0))
                rx_f -= upd_w + 5.0
            nb.button("btn_lab_chd_create", "✦ Drop on Board", accent=C.from_hex(0x10B981), rect=(rx_f - drp_w, fy + 2.0, drp_w, 26.0))
            rx_f -= drp_w + 5.0
        nb.button("btn_lab_chd_hear", hr_lbl, accent=C.from_hex(0xEF4444 if is_hr else 0x0EA5E9), rect=(rx_f - hr_w, fy + 2.0, hr_w, 26.0))

    def _render_lab_harmony_tab(
        self,
        ctx: Any,
        *,
        ix: float,
        iy: float,
        iw: float,
        max_y: float,
        sel_blk: dict[str, Any] | None,
    ) -> None:
        """Render the Compact or Wide 3-step Harmony Studio inside `ƒ Lab` (`WRK-083` / `WRK-085` / `WRK-086`)."""
        self._ensure_harmony_ui_state()
        if not self.is_playing:
            self._lab_chd_hearing = False
        if iw >= 480.0:
            self._render_lab_harmony_wide(ctx, ix=ix, iy=iy, iw=iw, max_y=max_y, sel_blk=sel_blk)
            return

        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cur_key = self._harmony_effective_key()
        mel_opts, chd_bar_opts = self._harmony_common_dropdowns()

        # === STEP 1: Generate or Fit Melody + `→ Mod` + `⇄ Wide` button ===
        s1_h = 88.0
        sc.rounded_rect(ix - 2.0, iy - 1.0, iw + 4.0, s1_h, corner_radius=6.0, fill=C.from_hex(0x0B1222), border_width=0.9, border_color=C.from_hex(0x1E293B))
        sc.text(ix + 3.0, iy + 3.0, "1 · Generate", font_size=9.0, bold=True, color=C.from_hex(0x34D399))
        nb.button("btn_lab_chd_mod_open", "→ Mod", accent=C.from_hex(0x7C3AED), rect=(ix + iw - 108.0, iy + 1.0, 48.0, 17.0))
        nb.button("btn_lab_chd_wide", "⇄ Wide", accent=C.from_hex(0x0284C7), rect=(ix + iw - 56.0, iy + 1.0, 56.0, 17.0))
        nb.text_input(
            "lab_chd_prog", "",
            value=self._lab_chd_prog,
            placeholder="I | V | vi | IV  or  vi | ? | ? | V",
            rect=(ix + 2.0, iy + 20.0, iw - 4.0, 21.0),
        )
        ry1 = iy + 43.0
        nb.dropdown("lab_chd_section", "", _HARMONY_SECTION_OPTS, value=self._lab_chd_section, rect=(ix + 2.0, ry1, 74.0, 20.0))
        nb.dropdown("lab_chd_spice", "", _HARMONY_SPICE_OPTS, value=self._lab_chd_spice, rect=(ix + 79.0, ry1, 52.0, 20.0))
        nb.button("btn_lab_chd_gen", "✦ Gen", accent=C.from_hex(0x059669), rect=(ix + 134.0, ry1, 48.0, 20.0))
        nb.button("btn_lab_chd_fill", "✦ Fill", accent=C.from_hex(0x0284C7), rect=(ix + 185.0, ry1, iw - 187.0, 20.0))

        ry2 = iy + 65.0
        nb.dropdown("lab_chd_mel_sel", "", mel_opts, value=self._lab_chd_mel_id, rect=(ix + 2.0, ry2, iw - 118.0, 20.0))
        nb.button("btn_lab_chd_from_mel", "♪ Mel", accent=C.from_hex(0x7C3AED), rect=(ix + iw - 113.0, ry2, 52.0, 20.0))
        nb.button("btn_lab_chd_read", "↓ Read", accent=C.from_hex(0x0D9488), rect=(ix + iw - 58.0, ry2, 56.0, 20.0))

        # === STEP 2: Click Chords to Hear, Reorder, Pin & Swap + `+` / `−` Bar ===
        cur_y = iy + s1_h + 4.0
        raw_prog = self._lab_chd_prog.strip()
        slots = self._harmony_safe_analyze(raw_prog, cur_key)
        if slots:
            self._lab_chd_sel_slot = max(0, min(self._lab_chd_sel_slot, len(slots) - 1))
            self._lab_chd_pins = {i for i in self._lab_chd_pins if 0 <= i < len(slots)}
        else:
            self._lab_chd_sel_slot = 0
            self._lab_chd_pins.clear()

        ts_v = self._harmony_active_time_sig()
        bpb_v = beats_per_bar(ts_v)
        tot_bars_c = count_progression_bars(raw_prog, time_sig=ts_v) if raw_prog else 0
        bars_c_s = str(int(tot_bars_c)) if isinstance(tot_bars_c, int) or abs(float(tot_bars_c) - round(float(tot_bars_c))) < 1e-6 else f"{float(tot_bars_c):.2f}".rstrip("0").rstrip(".")
        sc.text(ix + 1.0, cur_y + 2.0, f"2 · Chords ({len(slots)} · {bars_c_s}b)", font_size=8.6, bold=True, color=C.from_hex(0x38BDF8))
        nb.button("btn_lab_chd_move_left", "◀", accent=C.from_hex(0x334155), rect=(ix + iw - 86.0, cur_y, 19.0, 17.0))
        nb.button("btn_lab_chd_move_right", "▶", accent=C.from_hex(0x334155), rect=(ix + iw - 65.0, cur_y, 19.0, 17.0))
        nb.button("btn_lab_chd_del_bar", "−", accent=C.from_hex(0x334155), rect=(ix + iw - 43.0, cur_y, 19.0, 17.0))
        nb.button("btn_lab_chd_add_bar", "+", accent=C.from_hex(0x059669), rect=(ix + iw - 21.0, cur_y, 21.0, 17.0))
        cur_y += 20.0

        vis_slots = slots[:_MAX_CHORD_CARDS_COMPACT]
        if vis_slots:
            cols = min(4, max(1, len(vis_slots)))
            cw = (iw - (cols - 1) * 4.0) / float(cols)
            ch = 29.0
            for si, sl in enumerate(vis_slots):
                row_i = si // 4
                col_i = si % 4
                cx_c = ix + col_i * (cw + 4.0)
                cy_c = cur_y + row_i * (ch + 3.0)
                fcol = FUNCTION_COLORS.get(sl.function, 0x38BDF8)
                is_sel = si == self._lab_chd_sel_slot
                is_pin = si in self._lab_chd_pins
                pin_pfx = "★" if is_pin else ""
                f_pip = FUNCTION_SHORT.get(sl.function, "·")
                card_lbl = f"{pin_pfx}{sl.token}" if sl.sounding_name == sl.token else f"{pin_pfx}{sl.token}·{sl.sounding_name}"
                nb.button(
                    f"btn_lab_chd_slot_{si}",
                    self._trunc(card_lbl, cw - 6.0, 8.2),
                    accent=C.from_hex(fcol if is_sel else 0x131D33),
                    rect=(cx_c, cy_c, cw, ch),
                )
                sc.rounded_rect(cx_c + 1.0, cy_c + 1.0, cw - 2.0, 3.0, corner_radius=1.5, fill=C.from_hex(fcol))
                if is_sel:
                    sc.rounded_rect(cx_c, cy_c, cw, ch, corner_radius=4.0, fill=C(0, 0, 0, 0), border_width=1.4, border_color=C.from_hex(0xF8FAFC))
                is_custom_d = abs(float(sl.dur_beats) - bpb_v) > 1e-4
                if is_custom_d:
                    sc.text(cx_c + 4.0, cy_c + ch - 11.0, _fmt_beats_short(sl.dur_beats), font_size=7.4, mono=True, bold=True, color=C.from_hex(0xFDE68A if is_sel else 0xFBBF24))
                sc.text(cx_c + cw - 10.0, cy_c + ch - 11.0, f_pip, font_size=7.4, mono=True, bold=True, color=C.from_hex(0xF8FAFC if is_sel else fcol))
            rows_used = (len(vis_slots) + 3) // 4
            cur_y += rows_used * (ch + 3.0) + 2.0
            if len(slots) > _MAX_CHORD_CARDS_COMPACT:
                sc.text(ix + 2.0, cur_y, f"+{len(slots) - _MAX_CHORD_CARDS_COMPACT} more bars — click ⇄ Wide to edit all!", font_size=8.6, mono=True, bold=True, color=C.from_hex(0xFBBF24))
                cur_y += 13.0
        else:
            chd_presets = chord_presets_for_key(cur_key)
            pw_c = (iw - 8.0) / 3.0
            for _pi, (_pbtn, (_plbl, _pprog)) in enumerate(zip(("btn_lab_chd_p1", "btn_lab_chd_p2", "btn_lab_chd_p3"), chd_presets)):
                nb.button(_pbtn, _plbl, accent=C.from_hex(0x1E293B), rect=(ix + (pw_c + 4.0) * _pi, cur_y, pw_c, 22.0))
            cur_y += 26.0

        # Readable `10.8 px` fixed-height "Why?" Explanation Box (zero layout jump between slots)
        if slots:
            sel_sl = slots[self._lab_chd_sel_slot]
            fcol = FUNCTION_COLORS.get(sel_sl.function, 0x38BDF8)
            w_lines = _wrap_lines(sel_sl.explanation, 28, max_lines=3)
            why_h = 76.0
            sc.rounded_rect(ix, cur_y, iw, why_h, corner_radius=5.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))
            sc.rounded_rect(ix, cur_y + 2.0, 3.5, why_h - 4.0, corner_radius=1.5, fill=C.from_hex(fcol))
            fit_tag = f" · {int(round(self._lab_chd_last_fit * 100))}%" if self._lab_chd_last_fit is not None else ""
            hdr_s = f"#{self._lab_chd_sel_slot + 1} {sel_sl.token}→{sel_sl.sounding_name} · {sel_sl.role_label}{fit_tag}"
            sc.text(ix + 7.0, cur_y + 4.0, self._trunc(hdr_s, iw - 62.0, 10.2, bold=True), font_size=10.2, bold=True, color=C.from_hex(fcol))
            is_pinned = self._lab_chd_sel_slot in self._lab_chd_pins
            nb.button(
                "btn_lab_chd_pin",
                "★ Pin" if is_pinned else "☆ Pin",
                accent=C.from_hex(0xD97706 if is_pinned else 0x1E293B),
                rect=(ix + iw - 54.0, cur_y + 2.0, 51.0, 19.0),
            )
            for li, ltxt in enumerate(w_lines):
                sc.text(ix + 7.0, cur_y + 24.0 + li * 15.5, self._trunc(ltxt, iw - 12.0, 10.8), font_size=10.8, color=C.from_hex(0xF1F5F9 if li == 0 else 0xCBD5E1))
            cur_y += why_h + 4.0

            # 1-Click Beat Duration Row (`Len: 1b 2b 3b 4b 6b 8b`, `WRK-087`)
            sc.text(ix + 1.0, cur_y + 4.0, "Len:", font_size=8.6, mono=True, bold=True, color=C.from_hex(0x94A3B8))
            d_x0 = ix + 28.0
            d_gap = 3.0
            d_bw = (iw - 28.0 - (len(_CHORD_DUR_OPTS) - 1) * d_gap) / float(len(_CHORD_DUR_OPTS))
            for di, (dbtn_id, dval, dlbl) in enumerate(_CHORD_DUR_OPTS):
                is_cur_d = abs(float(sel_sl.dur_beats) - dval) < 1e-4
                nb.button(
                    dbtn_id,
                    dlbl,
                    accent=C.from_hex(0x0284C7 if is_cur_d else 0x1E293B),
                    rect=(d_x0 + di * (d_bw + d_gap), cur_y, d_bw, 18.0),
                )
            cur_y += 22.0

            # Explicit Substitute Color Legend + 1-Click Auditioned Substitutes
            subs = self._harmony_safe_subs(raw_prog, self._lab_chd_sel_slot, cur_key)
            self._lab_chd_last_subs = subs
            if subs and (cur_y + 56.0 <= max_y - 96.0):
                lx = ix + 1.0
                for ck, clbl in (("functional", "●Func"), ("modal_color", "●Mode"), ("borrowed", "●Borr"), ("extension", "●Ext")):
                    sc.text(lx, cur_y, clbl, font_size=9.2, mono=True, bold=True, color=C.from_hex(_SUB_CAT_BRIGHT[ck]))
                    lx += 60.0
                cur_y += 14.0
                sw3 = (iw - 8.0) / 3.0
                for sub_i, sub in enumerate(subs[:_MAX_SUB_BUTTONS]):
                    sr = sub_i // 3
                    scol = sub_i % 3
                    sx_b = ix + scol * (sw3 + 4.0)
                    sy_b = cur_y + sr * 21.0
                    full_sub = sub.token if sub.sounding_name == sub.token else f"{sub.token}·{sub.sounding_name}"
                    lbl_sub = full_sub if len(full_sub) <= 8 else sub.sounding_name
                    nb.button(
                        f"btn_lab_chd_sub_{sub_i}",
                        self._trunc(lbl_sub, sw3 - 8.0, 8.4),
                        accent=C.from_hex(_SUB_CAT_COLORS.get(sub.category, 0x334155)),
                        rect=(sx_b, sy_b, sw3, 18.5),
                    )
                sub_rows = (min(len(subs), _MAX_SUB_BUTTONS) + 2) // 3
                cur_y += sub_rows * 21.0 + 4.0
        else:
            self._lab_chd_last_subs = []

        # === STEP 3: Meter, Voicing, Instant `▶ Hear` & Drop on Board ===
        hw = (iw - 6.0) / 2.0
        mw_c = 76.0
        ow_c = 62.0
        bw_c = max(62.0, iw - mw_c - ow_c - 8.0)
        nb.dropdown("lab_chd_meter", "", self._harmony_meter_options(), value=self._lab_chd_meter, rect=(ix, cur_y, mw_c, 21.0))
        nb.dropdown("lab_chd_bars", "", chd_bar_opts, value=self._lab_chd_bars, rect=(ix + mw_c + 4.0, cur_y, bw_c, 21.0))
        nb.dropdown("lab_chd_oct", "", [("2", "Oct 2"), ("3", "Oct 3"), ("4", "Oct 4"), ("5", "Oct 5")], value=self._lab_chd_oct, rect=(ix + mw_c + bw_c + 8.0, cur_y, ow_c, 21.0))
        cur_y += 24.0
        nb.dropdown(
            "lab_chd_voicing", "",
            [("smooth", "Smooth VL"), ("close", "Close"), ("open", "Open"), ("drop2", "Drop2"), ("shell", "Shell"), ("power", "Power"), ("spread", "Spread")],
            value=self._lab_chd_voicing,
            rect=(ix, cur_y, hw, 21.0),
        )
        nb.dropdown(
            "lab_chd_gate", "",
            [("0.5", "Gate 0.50"), ("0.8", "Gate 0.80"), ("0.95", "Gate 0.95"), ("1", "Gate 1.00")],
            value=self._lab_chd_gate,
            rect=(ix + hw + 6.0, cur_y, hw, 21.0),
        )
        cur_y += 25.0
        hear_w = 72.0
        is_hr = bool(self.is_playing and self._lab_chd_hearing)
        nb.button("btn_lab_chd_hear", "■ Stop" if is_hr else "▶ Hear", accent=C.from_hex(0xEF4444 if is_hr else 0x0EA5E9), rect=(ix, cur_y, hear_w, 24.0))
        nb.button("btn_lab_chd_create", "✦ Drop on Board", accent=C.from_hex(0x10B981), rect=(ix + hear_w + 5.0, cur_y, iw - hear_w - 5.0, 24.0))
        cur_y += 27.0
        sel_src = g.get(str(sel_blk["phrase_id"])) if (sel_blk and str(sel_blk.get("phrase_id")) in g) else None
        can_upd_chd = sel_src is not None and sel_src.is_derived and getattr(sel_src.origin, "command", "") == "phrase.chords"
        if can_upd_chd and (cur_y + 22.0 <= max_y):
            nb.button("btn_lab_chd_update", "↻ Update Selected Chords", accent=C.from_hex(0x0284C7), rect=(ix, cur_y, iw, 22.0))

    # --- Piano Roll Harmonic Tone-Role Distinction (`SPEC-081` / `WRK-083`) ---

    def _draw_pr_key_rail_modal_pip(
        self,
        sc: Any,
        C: Any,
        *,
        px: float,
        ry: float,
        row_h: float,
        pitch: int,
        key_str: str,
        drum_lbl: str | None,
    ) -> None:
        """Draw crisp left-edge Tonic (sky) & Modal Characteristic Color (cyan) pips on Piano Roll key rail."""
        if drum_lbl:
            return
        try:
            k_pc, mode = parse_key_signature(key_str)
        except Exception:
            return
        pc = int(pitch) % 12
        if pc == k_pc:
            sc.rounded_rect(px + 1.0, ry + 1.0, 3.0, max(2.0, row_h - 3.0), corner_radius=1.0, fill=C.from_hex(0x38BDF8))
        elif mode not in ("major", "minor") and pc in modal_characteristic_pcs(key_str):
            sc.rounded_rect(px + 1.0, ry + 1.0, 3.5, max(2.0, row_h - 3.0), corner_radius=1.0, fill=C.from_hex(0x22D3EE))

    def _draw_pr_mask_tone_roles(
        self,
        sc: Any,
        C: Any,
        *,
        mask_node: Node,
        key_str: str,
        grid_x: float,
        grid_y0: float,
        grid_w: float,
        row_h: float,
        px: float,
        pw: float,
        total_beats: float,
        visible_rows: int,
    ) -> tuple[list[dict[str, Any]], float]:
        """Paint Root, Chord Tone, Modal Color, and Tension rows for active Phrase Mask (`SPEC-081` / `BUG-107`)."""
        cache = getattr(self, "_pr_mask_enriched_cache", None)
        if cache is None:
            cache = {}
            self._pr_mask_enriched_cache = cache
        m_ckey = (mask_node.id, mask_node.content_hash, key_str)
        hit = cache.get(m_ckey)
        if hit is not None:
            enriched_spans, m_total = hit
        else:
            m_spans, m_total = compute_phrase_mask_spans(mask_node.payload)
            if not m_spans or m_total <= 0.0:
                return [], 0.0
            enriched_spans = []
            m_kcs = mask_node.payload.get("key_changes") or ()
            m_bpb = max(0.25, beats_per_bar(str(mask_node.payload.get("time_sig") or "4/4")))
            for sp in m_spans:
                ep = dict(sp)
                rpc = infer_chord_root_pc(sorted(sp.get("pitches") or ()))
                ep["root_pc"] = rpc
                if m_kcs:
                    b0 = max(0, int(math.floor((float(sp["start_beat"]) + 1e-4) / m_bpb)))
                    sp_key = resolve_key_at_bar(b0, key_str, m_kcs)
                else:
                    sp_key = key_str
                ep["span_key"] = sp_key
                ep["pc_roles"] = tuple(
                    classify_pitch_tone_role(pc, key=sp_key, chord_pcs=sp["pcs"], chord_root_pc=rpc)
                    for pc in range(12)
                )
                enriched_spans.append(ep)
            if len(cache) >= 32:
                cache.clear()
            cache[m_ckey] = (enriched_spans, m_total)

        if not enriched_spans or m_total <= 0.0:
            return [], 0.0
        vis_start_b = max(0.0, self.pr_left_beat)
        vis_end_b = min(total_beats, self.pr_left_beat + grid_w / max(10.0, self.pr_px_per_beat) + 1.0)
        k_start = max(0, int(math.floor(vis_start_b / m_total)))
        k_end = int(math.ceil(vis_end_b / m_total))

        root_exact = C(16, 185, 129, 118)
        root_oct = C(16, 185, 129, 76)
        root_bdr = C(110, 231, 183, 175)
        chd_exact = C(52, 211, 153, 86)
        chd_oct = C(16, 185, 129, 44)
        chd_bdr = C(110, 231, 183, 120)
        mod_fill = C(6, 182, 212, 54)
        mod_bdr = C(34, 211, 238, 125)
        ten_fill = C(245, 158, 11, 28)

        for k_rep in range(k_start, k_end + 1):
            off_b = k_rep * m_total
            if off_b >= total_beats - 1e-4:
                break
            for sp in enriched_spans:
                s_b = off_b + float(sp["start_beat"])
                e_b = min(total_beats, off_b + float(sp["end_beat"]))
                if e_b <= vis_start_b or s_b >= vis_end_b:
                    continue
                mx0 = max(grid_x, grid_x + (s_b - self.pr_left_beat) * self.pr_px_per_beat)
                mx1 = min(px + pw, grid_x + (e_b - self.pr_left_beat) * self.pr_px_per_beat)
                mw_s = mx1 - mx0
                if mw_s <= 1.0:
                    continue
                exact_ps = sp["pitches"]
                pc_roles = sp["pc_roles"]
                for r in range(visible_rows):
                    pitch = self.pr_top_pitch - r
                    role = pc_roles[pitch % 12]
                    if role == "outside":
                        continue
                    ry = grid_y0 + r * row_h
                    is_exact = pitch in exact_ps
                    if role == "root":
                        fill_c = root_exact if is_exact else root_oct
                        bdr_w, bdr_c = (1.0 if is_exact else 0.6), root_bdr
                    elif role == "chord_tone":
                        fill_c = chd_exact if is_exact else chd_oct
                        bdr_w, bdr_c = (0.8 if is_exact else 0.0), chd_bdr
                    elif role == "modal_color":
                        fill_c = mod_fill
                        bdr_w, bdr_c = 0.7, mod_bdr
                    else:
                        fill_c = ten_fill
                        bdr_w, bdr_c = 0.0, C(0, 0, 0, 0)
                    sc.rounded_rect(
                        mx0 + 0.5, ry + 0.5, max(2.0, mw_s - 1.0), max(2.0, row_h - 2.0),
                        corner_radius=2.0,
                        fill=fill_c,
                        border_width=bdr_w,
                        border_color=bdr_c,
                    )
        return enriched_spans, m_total

    def _pr_note_tone_role(
        self,
        *,
        enriched_spans: Sequence[Mapping[str, Any]],
        mask_total: float,
        start_beat: float,
        pitch: int,
        key_str: str,
    ) -> str | None:
        """Resolve exact tone role (`root|chord_tone|modal_color|tension|outside`) for a placed note."""
        if not enriched_spans or mask_total <= 0.0:
            return None
        t = float(start_beat) % mask_total
        for sp in enriched_spans:
            if float(sp["start_beat"]) - 1e-4 <= t < float(sp["end_beat"]) - 1e-4:
                return classify_pitch_tone_role(
                    pitch,
                    key=key_str,
                    chord_pcs=sp["pcs"],
                    chord_root_pc=sp.get("root_pc"),
                )
        return None

    def _draw_pr_tone_role_legend(
        self,
        sc: Any,
        C: Any,
        *,
        px: float,
        py: float,
        pw: float,
        grid_y0: float,
        mask_active: bool,
        key_str: str,
    ) -> None:
        """Draw a compact unobtrusive harmonic tone-role legend pill on the Piano Roll ruler bar."""
        if mask_active:
            items = [
                ("● Chd", 0x34D399),
                ("◆ Col", 0x22D3EE),
                ("▲ Ten", 0xFBBF24),
                ("○ Out", 0xC084FC),
            ]
            leg_w = 186.0
            lx = px + pw - leg_w - 6.0
            ly = grid_y0 - 17.0
            if lx < px + 140.0:
                return
            sc.rounded_rect(
                lx, ly, leg_w, 15.0, corner_radius=3.5,
                fill=C(10, 16, 30, 215), border_width=0.8, border_color=C.from_hex(0x334155),
            )
            cx_i = lx + 6.0
            for txt, hx in items:
                sc.text(cx_i, ly + 2.5, txt, font_size=8.0, mono=True, bold=True, color=C.from_hex(hx))
                cx_i += 44.5
        else:
            mc_sum = mode_characteristic_summary(key_str)
            if not mc_sum:
                return
            lbl = f"◆ {mc_sum}"
            leg_w = min(220.0, max(110.0, len(lbl) * 5.2 + 12.0))
            lx = px + pw - leg_w - 6.0
            ly = grid_y0 - 17.0
            if lx < px + 160.0:
                return
            sc.rounded_rect(
                lx, ly, leg_w, 15.0, corner_radius=3.5,
                fill=C(8, 22, 34, 210), border_width=0.8, border_color=C.from_hex(0x0E7490),
            )
            sc.text(lx + 6.0, ly + 2.5, self._trunc(lbl, leg_w - 10.0, 8.0, mono=True), font_size=8.0, mono=True, bold=True, color=C.from_hex(0x22D3EE))

    # --- Modulation Bar, Wide Mini-Keyboard & Piano Roll Chord Capture (`WRK-088` / `WRK-089`) ---

    def _render_harmony_mod_bar(self, ctx: Any, *, ix: float, iy: float, iw: float) -> float:
        """Render Local Key Lock + Modulation Target/Style/Pivot Bar inside Wide `♫ Chd` (`WRK-089`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        mb_h = 60.0
        sc.rounded_rect(ix, iy, iw, mb_h, corner_radius=6.0, fill=C.from_hex(0x110E24), border_width=1.0, border_color=C.from_hex(0x5B21B6))

        ry = iy + 6.0
        x = ix + 8.0
        lk_on = bool(self._lab_chd_use_local_key)
        nb.button("btn_lab_chd_local_key", "◆ Own Key" if lk_on else "○ Proj Key", accent=C.from_hex(0x7C3AED if lk_on else 0x1E293B), rect=(x, ry, 80.0, 26.0))
        x += 86.0
        if lk_on:
            nb.dropdown("lab_chd_lkey_root", "", KEY_ROOT_OPTIONS, value=self._lab_chd_local_root, rect=(x, ry, 50.0, 26.0))
            x += 54.0
            nb.dropdown("lab_chd_lkey_mode", "", KEY_MODE_OPTIONS, value=self._lab_chd_local_mode, rect=(x, ry, 78.0, 26.0))
            x += 84.0

        sc.text(x, ry + 7.0, "→ To:", font_size=9.8, mono=True, bold=True, color=C.from_hex(0xC084FC))
        x += 40.0
        nb.dropdown("lab_chd_mod_root", "", KEY_ROOT_OPTIONS, value=self._lab_chd_mod_root, rect=(x, ry, 50.0, 26.0))
        x += 54.0
        nb.dropdown("lab_chd_mod_mode", "", KEY_MODE_OPTIONS, value=self._lab_chd_mod_mode, rect=(x, ry, 80.0, 26.0))
        x += 86.0
        nb.dropdown("lab_chd_mod_style", "", _MOD_STYLE_OPTS, value=self._lab_chd_mod_style, rect=(x, ry, 76.0, 26.0))
        x += 82.0
        nb.button("btn_lab_chd_gen_mod", "✦ Gen Mod", accent=C.from_hex(0x7C3AED), rect=(x, ry, 86.0, 26.0))
        x += 92.0
        nb.button("btn_lab_chd_mod_set", f"→ Set @#{int(self._lab_chd_sel_slot) + 1}", accent=C.from_hex(0x0284C7), rect=(x, ry, 88.0, 26.0))
        x += 94.0
        nb.button("btn_lab_chd_mod_clr", "×", accent=C.from_hex(0x334155), rect=(x, ry, 26.0, 26.0))

        # Row 2: Live shared Pivot Chords / last modulation bridge explanation
        from_k = self._harmony_effective_key()
        to_k = f"{self._lab_chd_mod_root} {self._lab_chd_mod_mode}"
        if self._lab_chd_mod_note:
            info_s = f"✦ {self._lab_chd_mod_note}"
        else:
            pivs = find_pivot_chords(from_k, to_k, limit=4)
            if pivs:
                pv_txt = "  ·  ".join(f"{p.sounding_name} ({p.from_token}→{p.to_token})" for p in pivs)
                info_s = f"Shared Pivots ({from_k} → {to_k}):   {pv_txt}"
            else:
                info_s = f"Distant keys ({from_k} → {to_k}) — try Dom V7 (ii–V7 prep) or Direct lift!"
        sc.text(ix + 10.0, iy + 39.0, self._trunc(info_s, iw - 20.0, 10.0), font_size=10.0, color=C.from_hex(0xDDD6FE))
        return iy + mb_h + 8.0

    def _handle_harmony_key_hit(self, rid: str, ctx: Any) -> bool:
        """Toggle a key on the Wide `♫ Chd` mini-keyboard and audition it live (`WRK-088`)."""
        self._ensure_harmony_ui_state()
        try:
            pitch = int(rid.split(":", 1)[1])
        except Exception:
            return False
        if pitch in self._lab_chd_keys_pitches:
            self._lab_chd_keys_pitches.discard(pitch)
        else:
            self._lab_chd_keys_pitches.add(pitch)
            if self.audio is not None:
                self._audition_step_pitch(pitch, velocity=0.65, duration_sec=0.65)
        self._render_studio(ctx)
        return True

    def _render_harmony_mini_keyboard(self, ctx: Any, *, ix: float, iy: float, iw: float) -> float:
        """Render interactive 2-octave chord-drawing mini-keyboard (`C3..B4`) inside Wide `♫ Chd` (`WRK-088`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        kb_h = 74.0
        sc.rounded_rect(ix, iy, iw, kb_h, corner_radius=6.0, fill=C.from_hex(0x09101F), border_width=1.0, border_color=C.from_hex(0x1E293B))

        white_pcs = (0, 2, 4, 5, 7, 9, 11)
        white_pitches = [p for p in range(_MINI_KB_LO, _MINI_KB_HI + 1) if (p % 12) in white_pcs]  # 14 white keys: C3..B4
        kx0 = ix + 10.0
        ky0 = iy + 6.0
        kw = 23.0
        kh = 62.0
        white_x: dict[int, float] = {}
        for wi, wp in enumerate(white_pitches):
            wx = kx0 + wi * (kw + 1.0)
            white_x[wp] = wx
            is_on = wp in self._lab_chd_keys_pitches
            sc.rounded_rect(
                wx, ky0, kw, kh, corner_radius=3.0,
                fill=C.from_hex(0x38BDF8 if is_on else 0xE2E8F0),
                border_width=1.0, border_color=C.from_hex(0x0284C7 if is_on else 0x475569),
            )
            if wp in (48, 60):
                sc.text(wx + 3.0, ky0 + kh - 13.0, f"C{wp // 12 - 1}", font_size=8.0, mono=True, bold=True, color=C.from_hex(0x0F172A))
            sc.hit_region(f"chd_key:{wp}", wx, ky0, kw, kh, capture_drag=False, cursor="pointer")

        # Black keys drawn & hit-tested on top of white keys so black keys win clicks cleanly
        bw = 15.0
        bh = 38.0
        for bp in range(_MINI_KB_LO, _MINI_KB_HI + 1):
            if (bp % 12) in white_pcs:
                continue
            left_wx = white_x.get(bp - 1)
            if left_wx is None:
                continue
            bx = left_wx + kw - bw * 0.5 + 0.5
            is_on = bp in self._lab_chd_keys_pitches
            sc.rounded_rect(
                bx, ky0, bw, bh, corner_radius=2.5,
                fill=C.from_hex(0x22D3EE if is_on else 0x0F172A),
                border_width=1.0, border_color=C.from_hex(0xF8FAFC if is_on else 0x334155),
            )
            sc.hit_region(f"chd_key:{bp}", bx, ky0, bw, bh, capture_drag=False, cursor="pointer")

        # Right side of mini-keyboard: live chord recognition readout + actions
        rx = kx0 + len(white_pitches) * (kw + 1.0) + 16.0
        rw = max(180.0, (ix + iw - 10.0) - rx)
        sel_pts = sorted(self._lab_chd_keys_pitches)
        ident = identify_chord_pitches(sel_pts, key=self._get_key()) if len(sel_pts) >= 2 else None
        if ident is not None:
            name_lbl = f"♬ Keys Chord:  {ident.symbol}" + (f"  ({ident.roman})" if ident.roman != ident.symbol else "")
            col_h = 0x34D399
        elif len(sel_pts) == 1:
            name_lbl = "Click 1+ more keys to form a chord..."
            col_h = 0x94A3B8
        else:
            name_lbl = "Click a chord card to display it here, or click keys (C3–B4) to draw one"
            col_h = 0x94A3B8
        sc.text(rx, iy + 9.0, self._trunc(name_lbl, rw, 11.0, bold=True), font_size=11.0, bold=True, color=C.from_hex(col_h))

        by = iy + 36.0
        tight_kb = rw < 360.0
        kp_w = 58.0 if tight_kb else 68.0
        ka_w = 84.0 if tight_kb else 98.0
        kr_w = 96.0 if tight_kb else 108.0
        kc_w = 58.0 if tight_kb else 66.0
        nb.button("btn_lab_chd_keys_play", "▶ Hear", accent=C.from_hex(0x0EA5E9), rect=(rx, by, kp_w, 26.0))
        nb.button("btn_lab_chd_keys_add", "+ Add" if tight_kb else "+ Add Chord", accent=C.from_hex(0x10B981), rect=(rx + kp_w + 5.0, by, ka_w, 26.0))
        nb.button("btn_lab_chd_keys_rep", f"↻ Rep #{int(self._lab_chd_sel_slot) + 1}" if tight_kb else f"↻ Replace #{int(self._lab_chd_sel_slot) + 1}", accent=C.from_hex(0x0284C7), rect=(rx + kp_w + ka_w + 10.0, by, kr_w, 26.0))
        nb.button("btn_lab_chd_keys_clear", "× Clear", accent=C.from_hex(0x334155), rect=(rx + kp_w + ka_w + kr_w + 15.0, by, kc_w, 26.0))
        return iy + kb_h + 8.0

    def _draw_pr_selected_chord_pill(
        self,
        sc: Any,
        C: Any,
        *,
        px: float,
        py: float,
        pw: float,
        grid_y0: float,
        notes: Sequence[Mapping[str, Any]],
        mask_active: bool,
        is_drum: bool,
    ) -> None:
        """Show live chord recognition + `+ Chd` / `↻ Slot` buttons when 2+ notes are selected in Piano Roll (`WRK-088`)."""
        sel_idxs = getattr(self, "selected_note_indices", ())
        if is_drum or len(sel_idxs) < 2:
            return
        sel_notes = [notes[i] for i in sorted(sel_idxs) if 0 <= i < len(notes)]
        if len(sel_notes) < 2:
            return
        ident = identify_chord_pitches([int(n["pitch"]) for n in sel_notes], key=self._get_key())
        if ident is None:
            return
        lbl = f"♬ {ident.symbol}" if ident.roman == ident.symbol else f"♬ {ident.symbol} ({ident.roman})"
        txt_w = max(72.0, min(140.0, len(lbl) * 5.8 + 14.0))
        pill_w = txt_w + 96.0
        # Position cleanly to the left of the tone-role legend pill (zero overlap!)
        right_reserved = 198.0 if mask_active else (228.0 if mode_characteristic_summary(self._get_key()) else 6.0)
        lx = px + pw - right_reserved - pill_w - 6.0
        if lx < px + 96.0:
            return
        ly = grid_y0 - 18.0
        sc.rounded_rect(
            lx, ly, pill_w, 17.0, corner_radius=4.0,
            fill=C(10, 26, 36, 232), border_width=0.9, border_color=C.from_hex(0x10B981),
        )
        sc.text(lx + 6.0, ly + 3.0, self._trunc(lbl, txt_w - 8.0, 8.6, bold=True), font_size=8.6, bold=True, color=C.from_hex(0x34D399))
        nb = self.notebook
        nb.button("btn_pr_add_to_chd", "+Chd", accent=C.from_hex(0x059669), rect=(lx + txt_w, ly + 1.0, 44.0, 15.0))
        nb.button("btn_pr_replace_chd_slot", "↻Slot", accent=C.from_hex(0x0284C7), rect=(lx + txt_w + 46.0, ly + 1.0, 46.0, 15.0))
