"""Score Piano-Roll View with Multi-Instrument Ghost Notes (`SPEC-059` / `WRK-066`)."""
from __future__ import annotations

from core.instrument_ranges import resolve_instrument_range
from .shared import *  # noqa: F401,F403

SCORE_STAFF_PALETTE: tuple[int, ...] = (
    0x38BDF8,  # Sky
    0xA855F7,  # Purple
    0x22C55E,  # Emerald
    0xF59E0B,  # Amber
    0xEC4899,  # Pink
    0x14B8A6,  # Teal
)
SCORE_ROLL_MIN_PITCH = 21   # A0
SCORE_ROLL_MAX_PITCH = 108  # C8
SCORE_ROLL_VISIBLE_ROWS = 28


def _hex_rgb(h: int) -> tuple[int, int, int]:
    return ((h >> 16) & 0xFF, (h >> 8) & 0xFF, h & 0xFF)


class GessoScoreRollMixin:
    """Multi-instrument Piano Roll inside the Score Editor showing other staves as color-coded ghosts."""

    def _init_score_roll_state(self) -> None:
        self.score_view_mode: str = "sheet"  # "sheet" | "roll"
        self.sc_show_ghosts: bool = True
        self._sc_hidden_ghost_staff_ids: set[str] = set()
        self.sc_roll_top_pitch: int = DEFAULT_VIEW_TOP_PITCH
        self._sc_roll_scroll_accum: float = 0.0
        self._sc_roll_rail_scroll_y: float = 0.0
        self._sc_roll_rail_content_h: float = 200.0
        self._sc_roll_grid_rect: tuple[float, float, float, float] = (262.0, 180.0, 700.0, 400.0)
        self._sc_roll_row_h: float = 16.0
        self._sc_roll_drag: dict[str, Any] | None = None
        self._sc_roll_marquee: dict[str, float] | None = None
        self._sc_roll_vscroll_drag: bool = False
        self._sc_roll_ghost_boxes: list[tuple[float, float, float, float, str]] = []
        self._sc_roll_framed_score_staff: tuple[str, str] | None = None
        self._sc_mod_bar: int = 1

    def _set_sc_roll_top_pitch(self, top_pitch: int) -> None:
        lo = SCORE_ROLL_MIN_PITCH + SCORE_ROLL_VISIBLE_ROWS - 1
        hi = SCORE_ROLL_MAX_PITCH
        self.sc_roll_top_pitch = max(lo, min(hi, int(top_pitch)))

    def _score_selected_staff_bundle(
        self, score: Node | None = None
    ) -> tuple[dict[str, Any] | None, Node | None, Node | None, int]:
        """Return `(staff_dict, phrase_node, voice_node, color_hex)` for the selected staff."""
        sc = score if score is not None else self._active_score()
        if sc is None:
            return None, None, None, SCORE_STAFF_PALETTE[0]
        staves = list(sc.payload.get("staves") or [])
        if not staves:
            return None, None, None, SCORE_STAFF_PALETTE[0]
        idx = 0
        sel_st = staves[0]
        for i, st in enumerate(staves):
            if str(st.get("staff_id")) == self._sc_selected_staff_id:
                idx = i
                sel_st = st
                break
        g = self.controller.graph
        pid = str(sel_st.get("phrase_id", ""))
        vid = str(sel_st.get("voice_id", ""))
        pnode = g.get(pid) if (pid in g and g.get(pid).kind == "phrase") else None
        vnode = g.get(vid) if (vid in g and g.get(vid).kind == "voice") else None
        return sel_st, pnode, vnode, SCORE_STAFF_PALETTE[idx % len(SCORE_STAFF_PALETTE)]

    def _drum_map_for_voice(self, voice: Node | None) -> dict[int, str]:
        if voice is None:
            return {}
        if str(voice.payload.get("engine_id", "")) != "wasm_synth":
            return {}
        cid = str(voice.payload.get("model_ref", "")).strip()
        for c in self._get_wasm_cartridges():
            if c.id == cid:
                return dict(c.drum_map)
        return {}

    def _auto_frame_score_roll_for_staff(
        self, score: Node | None, staff_id: str | None, *, force: bool = False
    ) -> None:
        """Keep the selected staff's notes visible in the 88-key pitch window."""
        if score is None:
            return
        g = self.controller.graph
        staves = list(score.payload.get("staves") or [])
        st = next((s for s in staves if str(s.get("staff_id")) == staff_id), staves[0] if staves else None)
        if st is None:
            return
        pid = str(st.get("phrase_id", ""))
        vid = str(st.get("voice_id", ""))
        pnode = g.get(pid) if (pid in g and g.get(pid).kind == "phrase") else None
        vnode = g.get(vid) if (vid in g and g.get(vid).kind == "voice") else None
        drum_map = self._drum_map_for_voice(vnode)
        if drum_map:
            self._set_sc_roll_top_pitch(max(drum_map.keys()) + 5)
            return
        pitches = sorted(int(n.get("pitch", 60)) for n in (pnode.payload.get("notes") or ())) if pnode is not None else []
        if not pitches:
            # Fallback to ghost notes so an empty staff still opens in the musical neighborhood
            all_g: list[int] = []
            for ost in staves:
                opid = str(ost.get("phrase_id", ""))
                if opid in g and g.get(opid).kind == "phrase":
                    all_g.extend(int(n.get("pitch", 60)) for n in (g.get(opid).payload.get("notes") or ()))
            if all_g:
                all_g.sort()
                pitches = all_g
            else:
                return
        cur_bot = self.sc_roll_top_pitch - SCORE_ROLL_VISIBLE_ROWS + 1
        cur_top = self.sc_roll_top_pitch
        any_visible = any(cur_bot <= p <= cur_top for p in pitches)
        if not force and any_visible:
            return
        min_p, max_p = pitches[0], pitches[-1]
        med = pitches[len(pitches) // 2]
        # Bias the pitch window toward visible ghost staves while keeping active notes framed cleanly
        ghost_pitches: list[int] = []
        for ost in staves:
            if str(ost.get("staff_id")) == str(st.get("staff_id")):
                continue
            opid = str(ost.get("phrase_id", ""))
            if opid in g and g.get(opid).kind == "phrase":
                ghost_pitches.extend(int(n.get("pitch", 60)) for n in (g.get(opid).payload.get("notes") or ()))
        if ghost_pitches and (max_p - min_p) <= SCORE_ROLL_VISIBLE_ROWS - 6:
            ghost_pitches.sort()
            g_med = ghost_pitches[len(ghost_pitches) // 2]
            if g_med > med + 4:
                # Ghosts sit above active staff (e.g. Melody above Bass): give room above!
                self._set_sc_roll_top_pitch(min_p - 2 + SCORE_ROLL_VISIBLE_ROWS - 1)
                return
            if g_med < med - 4:
                # Ghosts sit below active staff (e.g. Bass below Melody): give room below!
                self._set_sc_roll_top_pitch(max_p + 2)
                return
        self._set_sc_roll_top_pitch(med + SCORE_ROLL_VISIBLE_ROWS // 2)

    def _set_score_view_mode(self, mode: str, ghosts: str | None = None) -> dict[str, Any]:
        """CommandBus hook for `view.score_mode <sheet|roll|toggle> [ghosts=on|off|toggle]`."""
        m = str(mode or "toggle").strip().lower()
        if m == "toggle":
            self.score_view_mode = "roll" if self.score_view_mode == "sheet" else "sheet"
        elif m in ("sheet", "roll"):
            self.score_view_mode = m
        else:
            raise ValueError(f"Expected `sheet`, `roll`, or `toggle`, got `{mode}`")

        if ghosts is not None:
            gs = str(ghosts).strip().lower()
            if gs == "toggle":
                self.sc_show_ghosts = not self.sc_show_ghosts
            elif gs in ("on", "true", "1", "yes"):
                self.sc_show_ghosts = True
            elif gs in ("off", "false", "0", "no"):
                self.sc_show_ghosts = False
            else:
                raise ValueError(f"Expected ghosts `on`, `off`, or `toggle`, got `{ghosts}`")

        if self.score_view_mode == "roll":
            sc = self._active_score()
            if sc is not None:
                staves = list(sc.payload.get("staves") or [])
                if staves and (
                    not self._sc_selected_staff_id
                    or not any(str(s.get("staff_id")) == self._sc_selected_staff_id for s in staves)
                ):
                    self._sc_selected_staff_id = str(staves[0]["staff_id"])
                self._auto_frame_score_roll_for_staff(sc, self._sc_selected_staff_id, force=False)
                self._sc_roll_framed_score_staff = (sc.id, str(self._sc_selected_staff_id or ""))
        return {"score_view_mode": self.score_view_mode, "ghosts": self.sc_show_ghosts}

    def _score_roll_local_to_beat_pitch(self, lx: float, ly: float) -> tuple[float, int]:
        """Convert `(lx, ly)` local to `score_roll_canvas` into `(beat, midi_pitch)`."""
        grid_x_rel = KEY_RAIL_W
        beat = max(0.0, self.sc_left_beat + (lx - grid_x_rel) / max(10.0, float(self.sc_px_per_beat)))
        row = int(ly // max(8.0, float(self._sc_roll_row_h)))
        row = max(0, min(SCORE_ROLL_VISIBLE_ROWS - 1, row))
        pitch = max(0, min(127, self.sc_roll_top_pitch - row))
        return beat, pitch

    def _score_roll_hit_test_note(
        self, notes: list[dict[str, Any]], lx: float, ly: float
    ) -> tuple[int, str] | None:
        """Hit-test notes of the active staff inside `score_roll_canvas` local coordinates."""
        row_h = max(8.0, float(self._sc_roll_row_h))
        px_b = max(10.0, float(self.sc_px_per_beat))
        for idx in range(len(notes) - 1, -1, -1):
            nt = notes[idx]
            pitch = int(nt.get("pitch", 60))
            row = self.sc_roll_top_pitch - pitch
            if not (0 <= row < SCORE_ROLL_VISIBLE_ROWS):
                continue
            nx = KEY_RAIL_W + (float(nt.get("start_beat", 0.0)) - self.sc_left_beat) * px_b
            nw = max(10.0, _note_dur(nt) * px_b)
            ny = row * row_h + 1.0
            nh = max(6.0, row_h - 2.0)
            if nx <= lx <= nx + nw and ny <= ly <= ny + nh:
                if nw >= 14.0 and lx >= nx + nw - 8.0:
                    return idx, "resize"
                return idx, "move"
        return None

    def _score_roll_hit_ghost(self, sx: float, sy: float) -> str | None:
        """Return the ghost `staff_id` under screen point `(sx, sy)`, if any."""
        for gx, gy, gw, gh, sid in reversed(self._sc_roll_ghost_boxes):
            if gx <= sx <= gx + gw and gy <= sy <= gy + gh:
                return sid
        return None

    def _update_score_roll_marquee_selection(self) -> None:
        if self._sc_roll_marquee is None:
            return
        _st, pnode, _vn, _col = self._score_selected_staff_bundle()
        if pnode is None:
            return
        x0 = min(self._sc_roll_marquee["x0"], self._sc_roll_marquee["x1"])
        x1 = max(self._sc_roll_marquee["x0"], self._sc_roll_marquee["x1"])
        y0 = min(self._sc_roll_marquee["y0"], self._sc_roll_marquee["y1"])
        y1 = max(self._sc_roll_marquee["y0"], self._sc_roll_marquee["y1"])
        row_h = max(8.0, float(self._sc_roll_row_h))
        px_b = max(10.0, float(self.sc_px_per_beat))
        sel: set[int] = set()
        for idx, nt in enumerate(pnode.payload.get("notes") or ()):
            pitch = int(nt.get("pitch", 60))
            row = self.sc_roll_top_pitch - pitch
            if not (0 <= row < SCORE_ROLL_VISIBLE_ROWS):
                continue
            nx = KEY_RAIL_W + (float(nt.get("start_beat", 0.0)) - self.sc_left_beat) * px_b
            nw = max(10.0, _note_dur(nt) * px_b)
            ny = row * row_h + 1.0
            nh = max(6.0, row_h - 2.0)
            if nx + nw >= x0 and nx <= x1 and ny + nh >= y0 and ny <= y1:
                sel.add(idx)
        self.selected_note_indices = sel

    def _render_score_piano_roll_body(
        self,
        ctx: Any,
        score: Node,
        staves: list[dict[str, Any]],
        sel_st: dict[str, Any] | None,
        *,
        cx: float,
        cw: float,
        sy: float,
        sh: float,
        eff_key: str,
        sc_ts: str,
        total_beats: float,
        bpb: float,
        total_bars: int,
    ) -> None:
        """Render the Score Piano Roll with multi-instrument color-coded ghost notes (`SPEC-059`)."""
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph

        footer_h = 18.0
        vis_h = max(120.0, sh - SC_HSCROLL_H - footer_h)
        vscroll_w = SC_VSCROLL_W
        staff_area_x = cx + SC_RAIL_W
        staff_area_w = max(160.0, cw - SC_RAIL_W - vscroll_w)
        grid_x = staff_area_x + KEY_RAIL_W
        grid_w = max(60.0, staff_area_w - KEY_RAIL_W)
        ruler_y = sy
        grid_y0 = sy + PR_RULER_H
        grid_h = max(80.0, vis_h - PR_RULER_H)
        row_h = max(10.0, grid_h / float(SCORE_ROLL_VISIBLE_ROWS))

        self._sc_shared_measure_x0 = grid_x
        self._sc_shared_measure_w = grid_w
        self._sc_roll_grid_rect = (grid_x, grid_y0, grid_w, grid_h)
        self._sc_roll_row_h = row_h
        self._set_sc_left_beat(self.sc_left_beat)
        self._sc_staff_renders = []
        self._sc_roll_ghost_boxes = []

        sel_sid = str(sel_st.get("staff_id")) if sel_st is not None else ""
        if sel_sid and self._sc_roll_framed_score_staff != (score.id, sel_sid):
            self._auto_frame_score_roll_for_staff(score, sel_sid, force=False)
            self._sc_roll_framed_score_staff = (score.id, sel_sid)

        # 1. Left Staff Rail (`cx .. cx + SC_RAIL_W`) with color legend & per-staff Ghost toggles
        card_h = 68.0
        card_gap = 4.0
        self._sc_roll_rail_content_h = max(vis_h, len(staves) * (card_h + card_gap) + 8.0)
        max_rail_s = max(0.0, self._sc_roll_rail_content_h - vis_h)
        self._sc_roll_rail_scroll_y = max(0.0, min(max_rail_s, self._sc_roll_rail_scroll_y))

        sc.rounded_rect(cx + 1.0, sy + 1.0, SC_RAIL_W - 2.0, vis_h - 2.0, fill=C.from_hex(0x0A101E))
        sc.push_clip(cx + 1.0, sy + 1.0, SC_RAIL_W - 2.0, vis_h - 2.0)

        staff_infos: list[dict[str, Any]] = []
        cur_ry = sy + 4.0 - self._sc_roll_rail_scroll_y
        for idx, st in enumerate(staves):
            sid = str(st["staff_id"])
            pid = str(st.get("phrase_id", ""))
            vid = str(st.get("voice_id", ""))
            pnode = g.get(pid) if (pid in g and g.get(pid).kind == "phrase") else None
            vnode = g.get(vid) if (vid in g and g.get(vid).kind == "voice") else None
            p_notes = list(pnode.payload.get("notes") or []) if pnode is not None else []
            col_hex = SCORE_STAFF_PALETTE[idx % len(SCORE_STAFF_PALETTE)]
            is_sel = sid == sel_sid
            is_der = pnode is not None and pnode.is_derived
            is_muted = bool(st.get("mute"))
            is_solo = bool(st.get("solo"))
            ghost_on = self.sc_show_ghosts and (sid not in self._sc_hidden_ghost_staff_ids)
            lbl_raw = str(st.get("label") or "").strip() or (
                _display_name(vnode) if vnode else (_display_name(pnode) if pnode else sid)
            )
            staff_infos.append(
                {
                    "idx": idx,
                    "staff": st,
                    "sid": sid,
                    "phrase": pnode,
                    "voice": vnode,
                    "notes": p_notes,
                    "color": col_hex,
                    "label": lbl_raw,
                    "is_sel": is_sel,
                    "is_der": is_der,
                    "is_muted": is_muted,
                    "ghost_on": ghost_on,
                }
            )

            row_top = cur_ry
            row_bot = cur_ry + card_h
            cur_ry = row_bot + card_gap
            if row_bot < sy or row_top > sy + vis_h:
                continue

            rail_fill = 0x132038 if is_sel else 0x0E1627
            rail_bdr = col_hex if is_sel else 0x1E293B
            sc.rounded_rect(
                cx + 3.0, row_top, SC_RAIL_W - 6.0, card_h, corner_radius=6.0,
                fill=C.from_hex(rail_fill), border_width=1.6 if is_sel else 0.8, border_color=C.from_hex(rail_bdr),
            )
            sc.rounded_rect(cx + 5.0, row_top + 5.0, 4.0, card_h - 10.0, corner_radius=2.0, fill=C.from_hex(col_hex))

            pre_lbl = ("ƒ " if is_der else "") + lbl_raw
            sc.text(
                cx + 13.0, row_top + 6.0,
                self._trunc(pre_lbl, SC_RAIL_W - 44.0, 10.5, bold=True),
                font_size=10.5, bold=True, color=C.from_hex(0xFBBF24 if is_der else 0xF8FAFC),
            )
            if is_sel:
                sc.rounded_rect(cx + SC_RAIL_W - 30.0, row_top + 5.0, 22.0, 14.0, corner_radius=3.0, fill=C.from_hex(col_hex))
                sc.text(cx + SC_RAIL_W - 25.0, row_top + 6.5, "ED", font_size=8.5, mono=True, bold=True, color=C.from_hex(0x0B1220))

            if p_notes:
                ps = [int(n.get("pitch", 60)) for n in p_notes]
                rng_txt = f"{len(p_notes)}n · {midi_name(min(ps))}–{midi_name(max(ps))}"
            else:
                rng_txt = "0 notes"
            sub_p = _display_name(pnode) if pnode else "?"
            sc.text(
                cx + 13.0, row_top + 21.0,
                self._trunc(f"{sub_p} · {rng_txt}", SC_RAIL_W - 22.0, 9.0, mono=True),
                font_size=9.0, mono=True, color=C.from_hex(0x94A3B8),
            )

            sc.hit_region(
                f"sc_staff_row:{sid}",
                cx + 3.0, row_top, SC_RAIL_W - 6.0, 38.0,
                capture_drag=False, capture_wheel=(max_rail_s > 1.0), cursor="pointer",
            )

            # Micro buttons: M / S / Ghost (◉/◌) / ✎ / ×
            ctrl_y = row_top + 41.0
            ghost_bg = col_hex if (not is_sel and ghost_on) else 0x1E293B
            ghost_fg = 0x0B1220 if (not is_sel and ghost_on) else (col_hex if is_sel else 0x64748B)
            ghost_lbl = "★" if is_sel else ("◉" if ghost_on else "◌")
            micro_btns = [
                (f"sc_staff_mute:{sid}", "M", 0xDC2626 if is_muted else 0x1E293B, 0xF8FAFC if is_muted else 0x94A3B8, 22.0),
                (f"sc_staff_solo:{sid}", "S", 0xD97706 if is_solo else 0x1E293B, 0xF8FAFC if is_solo else 0x94A3B8, 22.0),
                (f"sc_staff_ghost:{sid}", ghost_lbl, ghost_bg, ghost_fg, 24.0),
                (f"sc_staff_up:{sid}", "↑", 0x1E293B, 0xCBD5E1, 20.0),
                (f"sc_staff_down:{sid}", "↓", 0x1E293B, 0xCBD5E1, 20.0),
                (f"sc_staff_open:{sid}", "✎", 0x1E293B, 0x38BDF8, 22.0),
                (f"sc_staff_del:{sid}", "×", 0x1E293B, 0xF87171, 20.0),
            ]
            mbx = cx + 13.0
            for mrid, mlbl, mbg, mfg, mw_b in micro_btns:
                sc.rounded_rect(
                    mbx, ctrl_y, mw_b, 20.0, corner_radius=4.0,
                    fill=C.from_hex(mbg), border_width=0.6, border_color=C.from_hex(0x334155),
                )
                sc.text(mbx + (6.0 if len(mlbl) == 1 else 4.0), ctrl_y + 4.0, mlbl, font_size=10.0, mono=True, bold=True, color=C.from_hex(mfg))
                sc.hit_region(mrid, mbx, ctrl_y, mw_b, 20.0, capture_drag=False, cursor="pointer")
                mbx += mw_b + 3.0

        sc.pop_clip()
        if max_rail_s > 1.0:
            sc.hit_region(
                "score_roll_rail", cx + 1.0, sy + 1.0, SC_RAIL_W - 2.0, vis_h - 2.0,
                capture_drag=False, capture_wheel=True, cursor="default",
            )

        # Active staff info
        active_info = next((it for it in staff_infos if it["is_sel"]), staff_infos[0] if staff_infos else None)
        active_phrase: Node | None = active_info["phrase"] if active_info else None
        active_voice: Node | None = active_info["voice"] if active_info else None
        active_notes: list[dict[str, Any]] = active_info["notes"] if active_info else []
        active_col: int = int(active_info["color"]) if active_info else SCORE_STAFF_PALETTE[0]
        active_der: bool = bool(active_info["is_der"]) if active_info else False

        # 2. Bar Ruler (`ruler_y .. grid_y0`) with Bar-Scoped Key Modulation badges (`SPEC-060`)
        key_changes = list(score.payload.get("key_changes") or [])
        kc_by_bar: dict[int, str] = {int(e["bar"]): str(e["key"]) for e in key_changes if isinstance(e, Mapping) and e.get("key")}
        key_regions = compute_key_change_regions(total_bars, eff_key, key_changes)

        sc.rounded_rect(staff_area_x, ruler_y, staff_area_w, PR_RULER_H, fill=C.from_hex(0x0D1526))
        sc.rounded_rect(staff_area_x, ruler_y + PR_RULER_H - 1.0, staff_area_w, 1.0, fill=C.from_hex(0x1E293B))
        sc.text(staff_area_x + 8.0, ruler_y + 4.0, "ROLL", font_size=8.8, mono=True, bold=True, color=C.from_hex(0x38BDF8))

        sc.push_clip(grid_x, ruler_y, grid_w, PR_RULER_H)
        # Subtle highlight on the active modulation target bar (`self._sc_mod_bar`)
        mod_b0 = max(0, self._sc_mod_bar - 1) * bpb
        mx_mod0 = max(grid_x, grid_x + (mod_b0 - self.sc_left_beat) * self.sc_px_per_beat)
        mx_mod1 = min(grid_x + grid_w, grid_x + (mod_b0 + bpb - self.sc_left_beat) * self.sc_px_per_beat)
        if mx_mod1 > mx_mod0 + 2.0:
            sc.rounded_rect(
                mx_mod0, ruler_y + 1.0, mx_mod1 - mx_mod0, PR_RULER_H - 3.0, corner_radius=3.0,
                fill=C(192, 132, 252, 34), border_width=0.8, border_color=C(192, 132, 252, 120),
            )
        bar_i = max(0, int(math.floor(self.sc_left_beat / max(0.25, bpb))))
        while True:
            b_start = bar_i * bpb
            if b_start > total_beats + 0.01:
                break
            bx_bar = grid_x + (b_start - self.sc_left_beat) * self.sc_px_per_beat
            if bx_bar > grid_x + grid_w:
                break
            kc_k = kc_by_bar.get(bar_i + 1)
            if bx_bar >= grid_x - 2.0:
                sc.rounded_rect(bx_bar, ruler_y, 1.5, PR_RULER_H, fill=C.from_hex(0xC084FC if kc_k else 0x475569))
                if kc_k:
                    short_k = kc_k.replace(" major", " maj").replace(" minor", " min")
                    b_lbl = f"B{bar_i + 1} · {short_k}"
                    pill_w = min(max(44.0, len(b_lbl) * 5.6 + 8.0), max(36.0, bpb * self.sc_px_per_beat - 4.0))
                    sc.rounded_rect(
                        bx_bar + 2.0, ruler_y + 2.0, pill_w, PR_RULER_H - 4.0, corner_radius=3.0,
                        fill=C(168, 85, 247, 78), border_width=0.9, border_color=C.from_hex(0xC084FC),
                    )
                    sc.text(
                        bx_bar + 5.0, ruler_y + 3.5,
                        self._trunc(b_lbl, pill_w - 6.0, 8.5, mono=True),
                        font_size=8.5, mono=True, bold=True, color=C.from_hex(0xF3E8FF),
                    )
                else:
                    b_lbl = f"B1 {sc_ts}" if bar_i == 0 else f"B{bar_i + 1}"
                    sc.text(bx_bar + 3.0, ruler_y + 4.0, b_lbl, font_size=8.5, mono=True, color=C.from_hex(0x94A3B8))
            bi = 1.0
            while bi < bpb - 1e-4:
                bx_s = grid_x + (b_start + bi - self.sc_left_beat) * self.sc_px_per_beat
                if grid_x <= bx_s <= grid_x + grid_w:
                    sc.rounded_rect(bx_s, ruler_y + PR_RULER_H - 6.0, 1.0, 5.0, fill=C.from_hex(0x334155))
                bi += 1.0
            bar_i += 1
        sc.pop_clip()
        sc.hit_region("score_roll_ruler", grid_x, ruler_y, grid_w, PR_RULER_H, capture_drag=False, cursor="pointer")

        # 3. Piano Key Rail + Per-Bar Scale-Shaded Rows (`grid_y0 .. grid_y0 + grid_h`)
        in_scale = parse_scale_pcs(resolve_key_at_bar(max(0, self._sc_mod_bar - 1), eff_key, key_changes))
        drum_map = self._drum_map_for_voice(active_voice)
        inst_spec = (
            resolve_instrument_range(
                active_voice.payload,
                voice_label=_display_name(active_voice),
                has_drum_map=bool(drum_map),
            )
            if active_voice is not None
            else None
        )

        # Precompute horizontal pixel segments for each key region (`SPEC-060`)
        vis_key_segs: list[tuple[float, float, set[int]]] = []
        if len(key_regions) > 1:
            for r_b0, r_b1, r_ki in key_regions:
                sx0 = max(grid_x, grid_x + (r_b0 * bpb - self.sc_left_beat) * self.sc_px_per_beat)
                sx1 = min(grid_x + grid_w, grid_x + (r_b1 * bpb - self.sc_left_beat) * self.sc_px_per_beat)
                if sx1 > sx0 + 0.5:
                    vis_key_segs.append((sx0, sx1, parse_scale_pcs(r_ki.key)))
            # Cover any trailing scroll area beyond `total_bars` with the final key
            if vis_key_segs and vis_key_segs[-1][1] < grid_x + grid_w - 0.5:
                vis_key_segs.append((vis_key_segs[-1][1], grid_x + grid_w, parse_scale_pcs(key_regions[-1][2].key)))
        if not vis_key_segs:
            vis_key_segs = [(grid_x, grid_x + grid_w, parse_scale_pcs(key_regions[0][2].key))]

        sc.push_clip(staff_area_x, grid_y0, staff_area_w, grid_h)
        for r in range(SCORE_ROLL_VISIBLE_ROWS):
            pitch = self.sc_roll_top_pitch - r
            ry = grid_y0 + r * row_h
            pc = pitch % 12
            is_black = pc in BLACK_PCS
            drum_lbl = drum_map.get(pitch)
            is_oor = (
                inst_spec is not None
                and not drum_lbl
                and (pitch < inst_spec.min_pitch or pitch > inst_spec.max_pitch)
            )
            if drum_lbl:
                key_fill = 0x2D1F4B
            elif is_oor:
                key_fill = 0x2B1019 if is_black else 0x3D1522
            else:
                key_fill = 0x1E293B if is_black else 0x334155
            sc.rounded_rect(staff_area_x + 1.0, ry, KEY_RAIL_W - 2.0, row_h - 1.0, fill=C.from_hex(key_fill))
            if drum_lbl:
                sc.text(
                    staff_area_x + 4.0, ry + max(1.0, (row_h - 9.0) * 0.35),
                    self._trunc(drum_lbl, KEY_RAIL_W - 8.0, 8.8, mono=True),
                    font_size=8.8, mono=True, bold=True, color=C.from_hex(0xFDE047),
                )
            elif pc == 0 or r % 3 == 0:
                sc.text(
                    staff_area_x + 6.0, ry + max(1.0, (row_h - 9.5) * 0.35),
                    midi_name(pitch), font_size=9.5, mono=True,
                    color=C.from_hex(0x38BDF8 if pc == 0 else (0x9F6B7A if is_oor else 0xCBD5E1)),
                )

            if is_oor:
                sc.rounded_rect(grid_x, ry, grid_w, row_h - 1.0, fill=C.from_hex(0x160A10 if is_black else 0x1D0D15))
            elif drum_lbl:
                sc.rounded_rect(grid_x, ry, grid_w, row_h - 1.0, fill=C.from_hex(0x18132B))
            else:
                for sx0, sx1, seg_pcs in vis_key_segs:
                    in_key = pc in seg_pcs
                    row_col = C.from_hex(
                        0x132036 if (in_key and not is_black) else (0x0E1728 if in_key else 0x090F1C)
                    )
                    sc.rounded_rect(sx0, ry, max(1.0, sx1 - sx0), row_h - 1.0, fill=row_col)

        # Clip vertical grid + notes to `grid_x .. grid_x + grid_w`
        sc.push_clip(grid_x, grid_y0, grid_w, grid_h)

        # Bar & subdivision grid lines (violet guide line on modulating barlines!)
        b_step = beat_subdivision(sc_ts)
        bar_i = max(0, int(math.floor(self.sc_left_beat / max(0.25, bpb))))
        while True:
            b_start = bar_i * bpb
            if b_start > total_beats + 0.01:
                break
            bx_bar = grid_x + (b_start - self.sc_left_beat) * self.sc_px_per_beat
            if bx_bar > grid_x + grid_w:
                break
            if bx_bar >= grid_x - 2.0:
                is_mod_b = (bar_i + 1) in kc_by_bar and bar_i > 0
                sc.rounded_rect(
                    bx_bar - (0.5 if is_mod_b else 0.0), grid_y0,
                    2.2 if is_mod_b else 1.5, grid_h,
                    fill=C.from_hex(0xC084FC if is_mod_b else 0x334155),
                )
            sub = b_step
            while sub < bpb - 1e-4:
                bx_s = grid_x + (b_start + sub - self.sc_left_beat) * self.sc_px_per_beat
                if grid_x <= bx_s <= grid_x + grid_w:
                    sc.rounded_rect(bx_s, grid_y0, 1.0, grid_h, fill=C.from_hex(0x1E293B))
                sub += b_step
            bar_i += 1

        # Subtle boundary line if active phrase is shorter than Score length
        if active_phrase is not None:
            ap_bars = float(Decimal(str(active_phrase.payload.get("length_bars", 4))))
            ap_bpb = self._phrase_bpb(active_phrase)
            ap_end_b = ap_bars * ap_bpb
            if ap_end_b < total_beats - 0.1:
                ex = grid_x + (ap_end_b - self.sc_left_beat) * self.sc_px_per_beat
                if grid_x <= ex <= grid_x + grid_w:
                    sc.rounded_rect(ex - 0.5, grid_y0, 1.5, grid_h, fill=C(245, 158, 11, 130))

        # 4. Multi-Instrument Ghost Notes Layer (drawn underneath active staff!)
        ghost_inst_count = 0
        ghost_note_count = 0
        if self.sc_show_ghosts:
            for it in staff_infos:
                if it["is_sel"] or not it["ghost_on"]:
                    continue
                g_notes = it["notes"]
                if not g_notes:
                    continue
                ghost_inst_count += 1
                ghost_note_count += len(g_notes)
                gr, gg, gb = _hex_rgb(int(it["color"]))
                muted_g = bool(it["is_muted"])
                fill_a = 34 if muted_g else 68
                bdr_a = 85 if muted_g else 175
                txt_a = 125 if muted_g else 215
                short_inst = self._trunc(str(it["label"]), 56.0, 8.5, mono=True)
                g_sid = str(it["sid"])
                for nt in g_notes:
                    pitch = int(nt.get("pitch", 60))
                    row = self.sc_roll_top_pitch - pitch
                    if not (0 <= row < SCORE_ROLL_VISIBLE_ROWS):
                        continue
                    nx = grid_x + (float(nt.get("start_beat", 0.0)) - self.sc_left_beat) * self.sc_px_per_beat
                    nw = max(8.0, _note_dur(nt) * self.sc_px_per_beat)
                    if nx + nw < grid_x or nx > grid_x + grid_w:
                        continue
                    ny = grid_y0 + row * row_h + 1.0
                    nh = max(5.0, row_h - 2.5)
                    sc.rounded_rect(
                        nx, ny, nw, nh, corner_radius=3.5,
                        fill=C(gr, gg, gb, fill_a),
                        border_width=1.2,
                        border_color=C(gr, gg, gb, bdr_a),
                    )
                    self._sc_roll_ghost_boxes.append((nx, ny, nw, nh, g_sid))
                    if nw >= 42.0 and nh >= 11.0:
                        g_lbl = f"{short_inst} · {midi_name(pitch)}" if nw >= 84.0 else short_inst
                        max_ch = max(2, int((nw - 6.0) // 5.4))
                        shown = g_lbl if len(g_lbl) <= max_ch else g_lbl[: max(1, max_ch - 1)] + "…"
                        sc.text(
                            nx + 3.5, ny + max(0.0, (nh - 8.5) * 0.35),
                            shown, font_size=8.5, mono=True, color=C(gr, gg, gb, txt_a),
                        )

        # 5. Active Staff Editable Notes Layer (drawn bright & crisp on top!)
        ar, ag, ab = _hex_rgb(0xD97706 if active_der else active_col)
        lyr_txt = self._phrase_lyrics(active_phrase) if active_phrase is not None else ""
        syls = syllabify_text(lyr_txt) if lyr_txt.strip() else []
        sorted_order = sorted(
            range(len(active_notes)),
            key=lambda i: (float(active_notes[i].get("start_beat", 0.0)), int(active_notes[i].get("pitch", 60))),
        )
        syl_by_idx: dict[int, str] = {}
        for rank, oidx in enumerate(sorted_order):
            if rank < len(syls):
                syl_by_idx[oidx] = syls[rank]

        for idx, nt in enumerate(active_notes):
            pitch = int(nt.get("pitch", 60))
            row = self.sc_roll_top_pitch - pitch
            if not (0 <= row < SCORE_ROLL_VISIBLE_ROWS):
                continue
            nx = grid_x + (float(nt.get("start_beat", 0.0)) - self.sc_left_beat) * self.sc_px_per_beat
            nw = max(10.0, _note_dur(nt) * self.sc_px_per_beat)
            if nx + nw < grid_x or nx > grid_x + grid_w:
                continue
            ny = grid_y0 + row * row_h + 1.0
            nh = max(6.0, row_h - 2.5)
            is_sel = idx in self.selected_note_indices
            shells = list(nt.get("shells") or [])
            badges = note_shell_badges(shells)
            fill_col = C(min(255, ar + 26), min(255, ag + 26), min(255, ab + 26), 245) if is_sel else C(ar, ag, ab, 232)
            bdr_col = C.from_hex(0xF8FAFC if is_sel else (0xFDE047 if shells else 0xE2E8F0))
            sc.rounded_rect(
                nx, ny, nw, nh, corner_radius=4.0,
                fill=fill_col, border_width=1.8 if (is_sel or shells) else 1.0, border_color=bdr_col,
            )
            if nw >= 22.0 and nh >= 10.0:
                base_lbl = drum_map.get(pitch) or midi_name(pitch)
                syl_s = syl_by_idx.get(idx, "")
                full_lbl = f"{badges} {syl_s} · {base_lbl}".strip() if (syl_s and nw >= 72.0) else (f"{badges} {syl_s or base_lbl}".strip())
                max_ch = max(2, int((nw - 6.0) // 5.8))
                shown = full_lbl if len(full_lbl) <= max_ch else full_lbl[: max(1, max_ch - 1)] + "…"
                sc.text(
                    nx + 4.0, ny + max(0.0, (nh - 9.5) * 0.35),
                    shown, font_size=9.5, mono=True, bold=True, color=C.from_hex(0x0B1220 if not active_der else 0xFFFBEB),
                )

        # Marquee box
        if self._sc_roll_marquee is not None:
            mx0 = staff_area_x + min(self._sc_roll_marquee["x0"], self._sc_roll_marquee["x1"])
            my0 = grid_y0 + min(self._sc_roll_marquee["y0"], self._sc_roll_marquee["y1"])
            mw0 = abs(self._sc_roll_marquee["x1"] - self._sc_roll_marquee["x0"])
            mh0 = abs(self._sc_roll_marquee["y1"] - self._sc_roll_marquee["y0"])
            sc.rounded_rect(
                mx0, my0, max(2.0, mw0), max(2.0, mh0), corner_radius=3.0,
                fill=C(56, 189, 248, 48), border_width=1.2, border_color=C.from_hex(0x38BDF8),
            )

        sc.pop_clip()
        sc.pop_clip()

        # Interactive Roll Hit Region (wheel scrolls vertically across 88 keys; Shift+Wheel scrolls beats; Ctrl+Wheel zooms)
        sc.hit_region(
            "score_roll_canvas",
            staff_area_x, grid_y0, staff_area_w, grid_h,
            capture_drag=True, capture_wheel=True, cursor="crosshair",
        )

        # 6. Right-Edge 88-Key Vertical Scrollbar (`score_roll_vscroll`) with Colored Instrument Register Radar!
        vs_x = cx + cw - vscroll_w
        sc.rounded_rect(vs_x, grid_y0, vscroll_w, grid_h, fill=C.from_hex(0x0A101E))
        span_p = float(SCORE_ROLL_MAX_PITCH - SCORE_ROLL_MIN_PITCH)
        # Draw tiny colored register ticks for ghosts & active staff so every instrument's octave is visible at a glance
        for it in staff_infos:
            if not it["is_sel"] and (not self.sc_show_ghosts or not it["ghost_on"]):
                continue
            tr_c, tg_c, tb_c = _hex_rgb(int(it["color"]))
            seen_p = {int(n.get("pitch", 60)) for n in it["notes"]}
            for p_val in seen_p:
                if SCORE_ROLL_MIN_PITCH <= p_val <= SCORE_ROLL_MAX_PITCH:
                    frac_p = (SCORE_ROLL_MAX_PITCH - p_val) / max(1.0, span_p)
                    ty_t = grid_y0 + frac_p * max(4.0, grid_h - 3.0)
                    if it["is_sel"]:
                        sc.rounded_rect(vs_x + 1.5, ty_t, vscroll_w - 3.0, 2.2, fill=C(tr_c, tg_c, tb_c, 220))
                    else:
                        sc.rounded_rect(vs_x + vscroll_w * 0.45, ty_t, vscroll_w * 0.50, 1.8, fill=C(tr_c, tg_c, tb_c, 155))

        lo_top = SCORE_ROLL_MIN_PITCH + SCORE_ROLL_VISIBLE_ROWS - 1
        max_top_span = max(1, SCORE_ROLL_MAX_PITCH - lo_top)
        frac_v = float(SCORE_ROLL_VISIBLE_ROWS) / float(SCORE_ROLL_MAX_PITCH - SCORE_ROLL_MIN_PITCH + 1)
        th_v = max(28.0, grid_h * frac_v)
        pos_frac = float(SCORE_ROLL_MAX_PITCH - self.sc_roll_top_pitch) / float(max_top_span)
        ty_v = grid_y0 + max(0.0, min(1.0, pos_frac)) * max(0.0, grid_h - th_v)
        sc.rounded_rect(
            vs_x + 2.0, ty_v, vscroll_w - 4.0, th_v, corner_radius=3.0,
            fill=C(56, 189, 248, 95), border_width=1.0, border_color=C.from_hex(0x38BDF8),
        )
        sc.hit_region(
            "score_roll_vscroll",
            vs_x, grid_y0, vscroll_w, grid_h,
            capture_drag=True, capture_wheel=True, cursor="pointer",
        )

        # 7. Bottom Horizontal Scrollbar (`score_hscroll`)
        hs_y = sy + vis_h
        sc.rounded_rect(grid_x, hs_y, grid_w, SC_HSCROLL_H, fill=C.from_hex(0x0A101E))
        vis_b = max(1.0, grid_w / max(8.0, self.sc_px_per_beat))
        max_l = max(0.0, total_beats - vis_b + 1.0)
        frac_w = min(1.0, vis_b / max(1.0, total_beats + 1.0))
        thumb_w = max(32.0, grid_w * frac_w)
        thumb_x = grid_x + (
            (self.sc_left_beat / max_l) * max(0.0, grid_w - thumb_w) if max_l > 1e-4 else 0.0
        )
        sc.rounded_rect(
            thumb_x, hs_y + 2.0, thumb_w, SC_HSCROLL_H - 4.0, corner_radius=4.0,
            fill=C.from_hex(0x38BDF8 if max_l > 1e-4 else 0x334155),
        )
        sc.hit_region(
            "score_hscroll", grid_x, hs_y, grid_w, SC_HSCROLL_H,
            capture_drag=True, capture_wheel=True, cursor="pointer",
        )

        # 8. Footer Hint (inside canvas bottom strip, cleanly above Command Bar)
        ed_lbl = str(active_info["label"]) if active_info else "None"
        win_bot = self.sc_roll_top_pitch - SCORE_ROLL_VISIBLE_ROWS + 1
        g_txt = f"{ghost_inst_count} ghost inst ({ghost_note_count}n)" if self.sc_show_ghosts else "ghosts OFF"
        sc.text(
            cx + 10.0, hs_y + SC_HSCROLL_H + 3.0,
            self._trunc(
                f"Score Roll ({midi_name(win_bot)}–{midi_name(self.sc_roll_top_pitch)} · {eff_key} · {sc_ts}) · Editing: {ed_lbl} · {g_txt} · Alt+Click ghost: Switch · Space: Play Score",
                cw - 20.0, 9.5, mono=True,
            ),
            font_size=9.5, mono=True, color=C.from_hex(0x64748B),
        )

    # ------------------------------------------------------------------
    # Interactive Pointer / Wheel / Keyboard Handlers for Score Roll
    # ------------------------------------------------------------------

    def _handle_score_roll_pointer_down(
        self, ctx: Any, ev: dict[str, Any], sx: float, sy: float, btn: str
    ) -> None:
        self._context_menu = None
        sc_node = self._active_score()
        if sc_node is None:
            return
        loc = ev.get("local")
        if not isinstance(loc, list) or len(loc) < 2:
            return
        lx, ly = float(loc[0]), float(loc[1])
        mods = ev.get("modifiers") or {}
        shift_held = bool(mods.get("shift"))
        alt_held = bool(mods.get("alt"))

        # Left piano keyboard rail: audition pitch
        if lx < KEY_RAIL_W:
            _, pitch = self._score_roll_local_to_beat_pitch(KEY_RAIL_W + 4.0, ly)
            if self.audio is not None:
                self.audio.audition_note(pitch, velocity=0.85, duration_sec=0.35)
            return

        # Alt+Left-click on any ghost note jumps straight to editing that instrument!
        if btn == "left" and alt_held:
            g_sid = self._score_roll_hit_ghost(sx, sy)
            if g_sid:
                self._sc_selected_staff_id = g_sid
                self.selected_note_indices.clear()
                self._auto_frame_score_roll_for_staff(sc_node, g_sid, force=False)
                self._sc_roll_framed_score_staff = (sc_node.id, g_sid)
                return

        sel_st, phrase, _voice, _col = self._score_selected_staff_bundle(sc_node)
        if sel_st is None or phrase is None:
            return
        notes = [dict(n) for n in (phrase.payload.get("notes") or [])]
        hit = self._score_roll_hit_test_note(notes, lx, ly)

        if btn == "right":
            if hit is not None and phrase.is_editable:
                self.selected_note_indices.clear()
                self.run_command(format_command("note.delete", phrase.id, idx=hit[0]), ctx=ctx, toast=False)
            elif hit is None:
                self.open_context_menu(phrase.id, sx, sy)
            return

        if btn != "left":
            return

        if hit is not None:
            idx, mode = hit
            if shift_held:
                if idx in self.selected_note_indices:
                    self.selected_note_indices.discard(idx)
                else:
                    self.selected_note_indices.add(idx)
                return
            if idx not in self.selected_note_indices:
                self.selected_note_indices = {idx}
            nt = notes[idx]
            if self.audio is not None:
                self.audio.audition_note(int(nt.get("pitch", 60)), velocity=0.82, duration_sec=0.25)
            if not phrase.is_editable:
                ctx.toast("Derived phrase is read-only — click Thaw ƒ to hand-edit")
                return
            beat, pitch = self._score_roll_local_to_beat_pitch(lx, ly)
            if mode == "move" and len(self.selected_note_indices) > 1:
                self._sc_roll_drag = {
                    "mode": "move_group",
                    "phrase_id": phrase.id,
                    "indices": sorted(self.selected_note_indices),
                    "start_beat": beat,
                    "start_pitch": pitch,
                    "applied_db": 0.0,
                    "applied_dp": 0,
                }
            else:
                self._sc_roll_drag = {
                    "mode": mode,
                    "phrase_id": phrase.id,
                    "note_index": idx,
                    "orig_start": float(nt.get("start_beat", 0.0)),
                    "orig_dur": _note_dur(nt),
                    "orig_pitch": int(nt.get("pitch", 60)),
                    "start_beat": beat,
                    "last_pitch": int(nt.get("pitch", 60)),
                    "last_start": float(nt.get("start_beat", 0.0)),
                    "last_dur": _note_dur(nt),
                }
            return

        if shift_held:
            self._sc_roll_marquee = {"x0": lx, "y0": ly, "x1": lx, "y1": ly}
            self.selected_note_indices.clear()
            return

        if not phrase.is_editable:
            ctx.toast("Derived phrase is read-only — click Thaw ƒ to hand-edit")
            return

        beat, pitch = self._score_roll_local_to_beat_pitch(lx, ly)
        snapped_beat = max(0.0, self._snap(beat, phrase))
        dur = max(0.125, float(self.snap_beats))
        res = self.run_command(
            format_command("note.add", phrase.id, beat=snapped_beat, dur=dur, pitch=pitch, vel=96),
            ctx=ctx,
            toast=False,
        )
        if not res.ok:
            return
        new_idx = int(res.data.get("index", len(notes)))
        self.selected_note_indices = {new_idx}
        if self.audio is not None:
            self.audio.audition_note(pitch, velocity=0.85, duration_sec=0.3)
        self._sc_roll_drag = {
            "mode": "move",
            "phrase_id": phrase.id,
            "note_index": new_idx,
            "orig_start": snapped_beat,
            "orig_dur": dur,
            "orig_pitch": pitch,
            "start_beat": beat,
            "last_pitch": pitch,
            "last_start": snapped_beat,
            "last_dur": dur,
        }

    def _handle_score_roll_pointer_move(self, ctx: Any, ev: dict[str, Any]) -> bool:
        if self._sc_roll_vscroll_drag and ev.get("dragging"):
            loc = ev.get("local")
            if isinstance(loc, list) and len(loc) >= 2:
                gh = max(40.0, float(self._sc_roll_grid_rect[3]))
                frac = max(0.0, min(1.0, float(loc[1]) / gh))
                lo_top = SCORE_ROLL_MIN_PITCH + SCORE_ROLL_VISIBLE_ROWS - 1
                new_top = int(round(SCORE_ROLL_MAX_PITCH - frac * (SCORE_ROLL_MAX_PITCH - lo_top)))
                self._set_sc_roll_top_pitch(new_top)
            return True

        if self._sc_roll_marquee is not None and ev.get("dragging") and ev.get("region_id") == "score_roll_canvas":
            loc = ev.get("local")
            if isinstance(loc, list) and len(loc) >= 2:
                self._sc_roll_marquee["x1"] = float(loc[0])
                self._sc_roll_marquee["y1"] = float(loc[1])
                self._update_score_roll_marquee_selection()
            return True

        if not self._sc_roll_drag or not ev.get("dragging") or ev.get("region_id") != "score_roll_canvas":
            return False

        loc = ev.get("local")
        if not isinstance(loc, list) or len(loc) < 2:
            return True
        pid = str(self._sc_roll_drag.get("phrase_id", ""))
        if pid not in self.controller.graph:
            return True
        phrase = self.controller.graph.get(pid)
        if not phrase.is_editable:
            return True

        lx, ly = float(loc[0]), float(loc[1])
        beat, pitch = self._score_roll_local_to_beat_pitch(lx, ly)
        mode = str(self._sc_roll_drag["mode"])

        if mode == "move_group":
            start_b = float(self._sc_roll_drag["start_beat"])
            raw_db = self._snap(beat - start_b, phrase) if beat >= start_b else -self._snap(start_b - beat, phrase)
            raw_dp = pitch - int(self._sc_roll_drag["start_pitch"])
            step_db = raw_db - float(self._sc_roll_drag["applied_db"])
            step_dp = raw_dp - int(self._sc_roll_drag["applied_dp"])
            if abs(step_db) > 1e-6 or step_dp != 0:
                self._sc_roll_drag["applied_db"] = raw_db
                self._sc_roll_drag["applied_dp"] = raw_dp
                idx_s = ",".join(str(i) for i in self._sc_roll_drag["indices"])
                self.run_command(
                    format_command("note.move_many", phrase.id, indices=idx_s, dbeat=step_db, dpitch=step_dp),
                    ctx=ctx,
                    toast=False,
                )
            return True

        idx = int(self._sc_roll_drag["note_index"])
        if mode == "resize":
            orig_s = float(self._sc_roll_drag["orig_start"])
            min_d = max(0.0625, float(self.snap_beats))
            snapped_end = self._snap(max(orig_s + min_d * 0.5, beat), phrase)
            if snapped_end <= orig_s + 1e-4:
                snapped_end = orig_s + min_d
            new_dur = max(0.0625, round(snapped_end - orig_s, 4))
            if abs(new_dur - float(self._sc_roll_drag["last_dur"])) > 1e-6:
                self._sc_roll_drag["last_dur"] = new_dur
                self.run_command(format_command("note.resize", phrase.id, idx=idx, dur=new_dur), ctx=ctx, toast=False)
        else:
            delta_b = beat - float(self._sc_roll_drag["start_beat"])
            new_start = max(0.0, self._snap(float(self._sc_roll_drag["orig_start"]) + delta_b, phrase))
            if abs(new_start - float(self._sc_roll_drag["last_start"])) > 1e-6 or pitch != int(self._sc_roll_drag["last_pitch"]):
                prev_pitch = int(self._sc_roll_drag["last_pitch"])
                self._sc_roll_drag["last_start"] = new_start
                self._sc_roll_drag["last_pitch"] = pitch
                self.run_command(
                    format_command("note.move", phrase.id, idx=idx, beat=new_start, pitch=pitch),
                    ctx=ctx,
                    toast=False,
                )
                if pitch != prev_pitch and self.audio is not None:
                    self.audio.audition_note(pitch, velocity=0.8, duration_sec=0.22)
        return True

    def _handle_score_roll_wheel(self, rid: str, dx: float, dy: float, mods: Mapping[str, Any]) -> bool:
        if rid == "score_roll_rail":
            max_r = max(0.0, self._sc_roll_rail_content_h - max(80.0, self._sc_rect[3] - SC_HSCROLL_H))
            self._sc_roll_rail_scroll_y = max(0.0, min(max_r, self._sc_roll_rail_scroll_y - dy * 42.0))
            return True
        if rid == "score_roll_vscroll":
            self._sc_roll_scroll_accum += dy * 2.0
            step = int(round(self._sc_roll_scroll_accum))
            if step != 0:
                self._sc_roll_scroll_accum -= step
                self._set_sc_roll_top_pitch(self.sc_roll_top_pitch + step)
            return True
        if rid == "score_roll_canvas":
            if mods.get("ctrl"):
                self.sc_px_per_beat = max(SC_ZOOM_MIN, min(SC_ZOOM_MAX, round(self.sc_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                self._set_sc_left_beat(self.sc_left_beat)
            elif mods.get("shift") or abs(dx) > 1e-6:
                delta_h = -dx if abs(dx) > 1e-6 else -dy
                self._set_sc_left_beat(self.sc_left_beat + delta_h * 1.5)
            else:
                self._sc_roll_scroll_accum += dy * 2.0
                step = int(round(self._sc_roll_scroll_accum))
                if step != 0:
                    self._sc_roll_scroll_accum -= step
                    self._set_sc_roll_top_pitch(self.sc_roll_top_pitch + step)
            return True
        return False
