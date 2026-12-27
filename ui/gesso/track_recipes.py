"""Uncluttered Track Instrument Recipe Popover & Revolver Mixer Routing UI (`SPEC-075` / `WRK-077`).

Keeps the main Track & Voice surfaces clean:
  - `+ Inst` (replaces hardcoded `+ Lane` slot in Track toolbar) opens a compact `z_layer=10` popover
    wired directly to the Revolver's active Voice (`◈`) and Mixer (`⊞`).
  - Editable `Name` and `Ch key` inputs preserve 100% custom naming freedom.
  - Bottom selected-lane bar upgrades raw `Ch` text entry to a Revolver Mixer channel dropdown +
    one contextual `+ Ch` (create missing channel) or `⊞` (jump to channel in Mixer) button.
  - Voice Editor exposes one subtle `→ Track` button tucked in the Voice profile header.
"""
from __future__ import annotations

from typing import Any

from core.instrument_recipes import (
    ROUTING_RECIPE_BY_ID,
    ROUTING_RECIPES,
    allocate_unique_channel_key,
    find_board_send_targets,
    infer_routing_recipe_for_voice,
    list_all_instrument_recipes,
    slugify_channel_key,
)

from core.track_harmony import is_chord_lane
from .shared import *  # noqa: F401,F403

_INST_MODAL_ROW_H = 38.0
_INST_MODAL_VISIBLE_ROWS = 5


class GessoTrackRecipesMixin:
    def _init_track_recipes_state(self) -> None:
        self.show_inst_modal: bool = False
        self._inst_tab: str = "revolver"  # "revolver" | "recipes"
        self._inst_routing_id: str = "auto"
        self._inst_name_buf: str = ""
        self._inst_name_manual: bool = False
        self._inst_ch_buf: str = ""
        self._inst_ch_manual: bool = False
        self._inst_room_send: bool = True
        self._inst_delay_send: bool = False
        self._inst_voice_override_id: str | None = None
        self._inst_scroll_idx: int = 0
        self._inst_scroll_accum: float = 0.0

    # --- Helpers ---

    def _inst_modal_target_track(self) -> Node | None:
        tr = self._revolver_context_track() if hasattr(self, "_revolver_context_track") else self._active_track()
        if tr is not None and tr.kind == "track" and tr.is_editable:
            return tr
        for cand in self._tracks():
            if cand.is_editable:
                return cand
        return None

    def _inst_modal_target_voice(self) -> Node | None:
        g = self.controller.graph
        if self._inst_voice_override_id and self._inst_voice_override_id in g:
            vn = g.get(self._inst_voice_override_id)
            if vn.kind == "voice":
                return vn
        return self._active_voice()

    def _inst_board_existing_keys(self, board: Node | None) -> list[str]:
        if board is None:
            return []
        g = self.controller.graph
        keys: list[str] = []
        for raw_cid in board.payload.get("channel_ids") or ():
            cid = str(raw_cid)
            if cid in g and g.get(cid).kind == "mix_channel":
                ck = str(g.get(cid).payload.get("channel_key") or "").strip()
                if ck:
                    keys.append(ck)
        return keys

    def _inst_suggested_channel_key(self, name: str, board: Node | None) -> str:
        base = slugify_channel_key(name, fallback="inst")
        return allocate_unique_channel_key(base, self._inst_board_existing_keys(board))

    def _inst_effective_routing_recipe(self, voice: Node | None) -> Any:
        if self._inst_routing_id == "auto":
            return infer_routing_recipe_for_voice(voice)
        return ROUTING_RECIPE_BY_ID.get(self._inst_routing_id, ROUTING_RECIPE_BY_ID["auto"])

    def open_inst_modal(self, *, voice_id: str | None = None, tab: str = "revolver") -> None:
        tr = self._inst_modal_target_track()
        if tr is None:
            self._set_status("Create or thaw an editable Track first")
            return
        # Close competing modals cleanly
        self._context_menu = None
        self.show_help = False
        self.show_compose = False
        self.show_voice_designer = False
        self.show_projects_modal = False
        self.show_cartridge_browser = False
        self.show_export_modal = False
        self.show_midi_modal = False
        self.show_mic_modal = False
        self.show_song_info = False

        self._inst_voice_override_id = voice_id
        self._inst_tab = "recipes" if tab == "recipes" else "revolver"
        self._inst_routing_id = "auto"
        self._inst_scroll_idx = 0
        self._inst_scroll_accum = 0.0

        voice = self._inst_modal_target_voice()
        board = self._active_mix_board()
        vname = _display_name(voice) if voice is not None else f"Instrument {len(tr.payload.get('lanes') or []) + 1}"
        self._inst_name_buf = vname
        self._inst_name_manual = False
        self._inst_ch_manual = False
        self._inst_ch_buf = self._inst_suggested_channel_key(vname, board)
        eff = self._inst_effective_routing_recipe(voice)
        targets = find_board_send_targets(self.controller.graph, board.id) if board is not None else {}
        self._inst_room_send = bool(targets.get("room")) and (eff.room_send_db is not None)
        self._inst_delay_send = bool(targets.get("delay")) and (eff.delay_send_db is not None)
        self.show_inst_modal = True

    def close_inst_modal(self) -> None:
        self.show_inst_modal = False
        self._inst_voice_override_id = None

    # --- Compact Track Bottom-Bar Mixer Routing Controls (`SPEC-075`) ---

    def _lane_mixer_channel_options(self, current_ch: str) -> tuple[list[tuple[str, str]], str | None]:
        """Return `(dropdown_options, matched_channel_node_id_or_None)` from the Revolver's active MixBoard."""
        g = self.controller.graph
        board = self._active_mix_board()
        cur = (current_ch or "").strip()
        cur_low = cur.lower()
        opts: list[tuple[str, str]] = []
        seen: set[str] = set()
        matched_cid: str | None = None
        if board is not None:
            for raw_cid in board.payload.get("channel_ids") or ():
                scid = str(raw_cid)
                if scid not in g or g.get(scid).kind != "mix_channel":
                    continue
                cn = g.get(scid)
                ck = str(cn.payload.get("channel_key") or cn.id).strip()
                if not ck or ck.lower() in seen:
                    continue
                seen.add(ck.lower())
                if ck.lower() == cur_low:
                    matched_cid = scid
                lbl = _display_name(cn)
                disp = lbl if lbl.lower() == ck.lower() else f"{lbl[:12]} ({ck})"
                opts.append((ck, disp))
        if "master" not in seen:
            opts.append(("master", "Master"))
            seen.add("master")
        if cur and cur_low not in seen:
            opts.insert(0, (cur, f"! {cur}"))
        return opts, matched_cid

    def _render_lane_mixer_routing_controls(
        self,
        ctx: Any,
        track: Node,
        sel_lane_obj: Mapping[str, Any],
        lx_b: float,
        bar_y: float,
        *,
        compact: bool,
    ) -> float:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        if is_chord_lane(sel_lane_obj):
            aud_on = bool(sel_lane_obj.get("audition", False)) and not bool(sel_lane_obj.get("mute", False))
            sc.text(lx_b, bar_y + 9.0, "♫ Guide (silent bounce)", font_size=9.2, mono=True, color=C.from_hex(0x22D3EE))
            lx_b += 140.0
            nb.button("btn_tr_chord_audition", "♪ Preview" if aud_on else "♪ Off", accent=C.from_hex(0x059669 if aud_on else 0x334155), rect=(lx_b, bar_y + 3.0, 74.0, 26.0))
            return lx_b + 80.0
        cur_ch = str(sel_lane_obj.get("default_channel") or "").strip()
        ch_opts, matched_cid = self._lane_mixer_channel_options(cur_ch)
        is_master = cur_ch.lower() == "master"
        is_missing = bool(cur_ch) and (not is_master) and (matched_cid is None)

        sc.text(lx_b, bar_y + 9.0, "Ch", font_size=9.5, mono=True, color=C.from_hex(0xFBBF24 if is_missing else 0x94A3B8))
        lx_b += 20.0
        ch_dd_w = 128.0 if not compact else 104.0
        nb.dropdown("tr_lane_ch_sel", "", ch_opts, value=cur_ch or "master", rect=(lx_b, bar_y + 3.0, ch_dd_w, 26.0))
        lx_b += ch_dd_w + 4.0

        if is_missing:
            nb.button("btn_tr_lane_create_ch", "+ Ch", accent=C.from_hex(0x10B981), rect=(lx_b, bar_y + 3.0, 42.0, 26.0))
            lx_b += 46.0
        elif matched_cid is not None or is_master:
            nb.button("btn_tr_lane_open_mix", "⊞", accent=C.from_hex(0x334155), rect=(lx_b, bar_y + 3.0, 28.0, 26.0))
            lx_b += 32.0
        return lx_b

    # --- Modal Dispatch Helper (keeps `ui/gesso_app.py` at exact line budget) ---

    def _render_cartridge_or_inst_modal(self, ctx: Any, vw: float, vh: float) -> None:
        if self.show_cartridge_browser:
            self._render_cartridge_browser_modal(ctx, vw, vh)
        elif self.show_inst_modal:
            self._render_inst_modal(ctx, vw, vh)

    # --- Compact `+ Add Instrument` Popover (`z_layer=10`) ---

    def _render_inst_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        ov = self.gesso.ScreenCanvas()

        tr = self._inst_modal_target_track()
        board = self._active_mix_board()
        voice = self._inst_modal_target_voice()

        mw = min(540.0, max(440.0, vw - 48.0))
        mh = min(468.0, max(400.0, vh - 64.0))
        mx = round((vw - mw) * 0.5)
        my = round((vh - mh) * 0.5)

        # Backdrop + body hit regions (ALL `layer=10` per `BUG-064`)
        ov.rect(0.0, 0.0, vw, vh, fill=C(2, 6, 23, 180))
        sc.hit_region("inst_modal_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, cursor="default", layer=10)
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=10,
            fill=C.from_hex(0x0B1220), border_width=1.4, border_color=C.from_hex(0x38BDF8),
        )
        sc.hit_region("inst_modal_body", mx, my, mw, mh, capture_drag=False, cursor="default", layer=10)

        # Header + Revolver target strip
        ov.text(mx + 16.0, my + 13.0, "+ Add Instrument to Track", font_size=13.5, bold=True, color=C.from_hex(0xF8FAFC))
        nb.button("btn_inst_close", "×", accent=C.from_hex(0x475569), rect=(mx + mw - 40.0, my + 10.0, 26.0, 24.0), layer=10)

        v_lbl = _display_name(voice) if voice is not None else "(none)"
        b_lbl = _display_name(board) if board is not None else "(no mixer)"
        t_lbl = _display_name(tr) if tr is not None else "(no track)"
        rev_txt = self._trunc(f"◈ {v_lbl}  ·  ⊞ {b_lbl}  ·  ▤ {t_lbl}", mw - 32.0, 10.0, mono=True)
        ov.text(mx + 16.0, my + 37.0, rev_txt, font_size=10.0, mono=True, color=C.from_hex(0x7DD3FC))

        # Mode Tabs: Revolver Voice | Recipes
        tab_y = my + 58.0
        nb.segmented_tabs(
            "inst_modal_tabs",
            [("revolver", "◈ Revolver Voice"), ("recipes", "★ Recipes")],
            value=self._inst_tab,
            rect=(mx + 16.0, tab_y, mw - 32.0, 28.0),
            layer=10,
        )

        # Editable Name + Channel Key row (always editable so user retains full naming freedom!)
        inp_y = tab_y + 38.0
        half_gap = 10.0
        name_w = round((mw - 32.0 - half_gap) * 0.56)
        ch_w = (mw - 32.0 - half_gap) - name_w
        ov.text(mx + 16.0, inp_y, "Name (Lane & Channel)", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
        ov.text(mx + 16.0 + name_w + half_gap, inp_y, "Channel Key (Mixer)", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
        is_rec_tab = self._inst_tab == "recipes"
        name_val = (self._inst_name_buf if self._inst_name_manual else "") if is_rec_tab else self._inst_name_buf
        ch_val = (self._inst_ch_buf if self._inst_ch_manual else "") if is_rec_tab else self._inst_ch_buf
        nb.text_input(
            "inst_name_in", "",
            value=name_val,
            placeholder="Custom name (blank = recipe)" if is_rec_tab else "Custom instrument name...",
            rect=(mx + 16.0, inp_y + 15.0, name_w, 28.0),
            layer=10,
        )
        nb.text_input(
            "inst_ch_in", "",
            value=ch_val,
            placeholder="auto_channel_key",
            rect=(mx + 16.0 + name_w + half_gap, inp_y + 15.0, ch_w, 28.0),
            layer=10,
        )

        body_y = inp_y + 54.0
        footer_y = my + mh - 42.0

        if self._inst_tab == "revolver":
            ov.text(mx + 16.0, body_y, "Routing & FX Recipe (for Revolver Voice)", font_size=10.0, bold=True, color=C.from_hex(0xCBD5E1))
            chip_y = body_y + 20.0
            cx_c = mx + 16.0
            for rr in ROUTING_RECIPES:
                cw_c = max(56.0, len(rr.short_label) * 7.2 + 18.0)
                if cx_c + cw_c > mx + mw - 16.0:
                    cx_c = mx + 16.0
                    chip_y += 30.0
                active_c = self._inst_routing_id == rr.id
                ov.rounded_rect(
                    cx_c, chip_y, cw_c, 24.0, corner_radius=5,
                    fill=C.from_hex(0x0284C7 if active_c else 0x111827),
                    border_width=1.2 if active_c else 1.0,
                    border_color=C.from_hex(0x38BDF8 if active_c else 0x334155),
                )
                ov.text(
                    cx_c + 9.0, chip_y + 6.0, rr.short_label,
                    font_size=10.0, mono=True, bold=active_c,
                    color=C.from_hex(0xF8FAFC if active_c else 0xCBD5E1),
                )
                sc.hit_region(
                    f"inst_route:{rr.id}", cx_c, chip_y, cw_c, 24.0,
                    capture_drag=False, cursor="pointer", layer=10,
                )
                cx_c += cw_c + 6.0

            # Preview summary card of what will be created
            eff = self._inst_effective_routing_recipe(voice)
            targets = find_board_send_targets(self.controller.graph, board.id) if board is not None else {}
            card_y = chip_y + 38.0
            card_h = max(72.0, footer_y - card_y - 12.0)
            ov.rounded_rect(
                mx + 16.0, card_y, mw - 32.0, card_h, corner_radius=7,
                fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
            )
            ov.text(mx + 26.0, card_y + 10.0, f"Recipe: {eff.label}", font_size=11.0, bold=True, color=C.from_hex(0xE2E8F0))
            fx_s = eff.fx_preset or "flat / dry"
            eff_name = (self._inst_name_buf or v_lbl).strip() or "Instrument"
            eff_ck = slugify_channel_key(self._inst_ch_buf, fallback="") if self._inst_ch_buf.strip() else self._inst_suggested_channel_key(eff_name, board)
            ov.text(
                mx + 26.0, card_y + 30.0,
                self._trunc(f"Mixer ch:{eff_ck} · Gain {eff.gain_db:+.1f} dB · FX: {fx_s}", mw - 52.0, 10.0, mono=True),
                font_size=10.0, mono=True, color=C.from_hex(0x94A3B8),
            )
            # Send toggles (only shown cleanly inside the summary card)
            sy_tog = card_y + 52.0
            if sy_tog + 24.0 <= card_y + card_h - 6.0:
                tx_tog = mx + 26.0
                if targets.get("room"):
                    nb.button(
                        "btn_inst_toggle_room",
                        "✓ Room Send" if self._inst_room_send else "Room Send",
                        accent=C.from_hex(0x0F766E if self._inst_room_send else 0x334155),
                        rect=(tx_tog, sy_tog, 102.0, 24.0),
                        layer=10,
                    )
                    tx_tog += 108.0
                if targets.get("delay"):
                    nb.button(
                        "btn_inst_toggle_delay",
                        "✓ Delay Send" if self._inst_delay_send else "Delay Send",
                        accent=C.from_hex(0x0F766E if self._inst_delay_send else 0x334155),
                        rect=(tx_tog, sy_tog, 102.0, 24.0),
                        layer=10,
                    )
                    tx_tog += 108.0
                if not targets:
                    ov.text(tx_tog, sy_tog + 6.0, "Tip: Add a Room send bus in Mixer for auto-sends.", font_size=9.5, mono=True, color=C.from_hex(0x64748B))

            # Footer actions
            nb.button(
                "btn_inst_lane_only", "+ Lane Only",
                accent=C.from_hex(0x334155),
                rect=(mx + 16.0, footer_y, 96.0, 28.0),
                layer=10,
            )
            nb.button(
                "btn_inst_create_revolver", "+ Add Lane & Channel",
                accent=C.from_hex(0x10B981),
                rect=(mx + mw - 178.0, footer_y, 162.0, 28.0),
                layer=10,
            )
        else:
            # `Recipes` tab: Saved Custom `★` + Built-In Full-Stack Instrument Recipes
            recipes = list_all_instrument_recipes()
            list_y = body_y + 4.0
            list_h = max(120.0, footer_y - list_y - 10.0)
            vis_rows = max(3, int(list_h // _INST_MODAL_ROW_H))
            max_scroll = max(0, len(recipes) - vis_rows)
            self._inst_scroll_idx = max(0, min(max_scroll, self._inst_scroll_idx))

            ov.rounded_rect(
                mx + 16.0, list_y, mw - 32.0, list_h, corner_radius=7,
                fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
            )
            sc.hit_region(
                "inst_recipe_list", mx + 16.0, list_y, mw - 32.0, list_h,
                capture_drag=False, capture_wheel=True, cursor="default", layer=10,
            )

            ry = list_y + 4.0
            row_w = mw - (52.0 if max_scroll > 0 else 42.0)
            for idx in range(self._inst_scroll_idx, min(len(recipes), self._inst_scroll_idx + vis_rows)):
                rec = recipes[idx]
                is_custom = rec.category == "custom"
                tag_hex = 0xF59E0B if is_custom else (0x38BDF8 if rec.category == "calm" else (0x22C55E if rec.category == "band" else 0xF97316))
                ov.rounded_rect(
                    mx + 21.0, ry, row_w, _INST_MODAL_ROW_H - 4.0, corner_radius=5,
                    fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
                )
                prefix = "★ " if is_custom else ""
                ov.text(
                    mx + 30.0, ry + 5.0,
                    self._trunc(f"{prefix}{rec.name}", row_w - 134.0, 11.0, bold=True),
                    font_size=11.0, bold=True, color=C.from_hex(0xFDE68A if is_custom else 0xF8FAFC),
                )
                ov.text(
                    mx + 30.0, ry + 20.0,
                    self._trunc(rec.description or f"ch:{rec.channel_key_base}", row_w - 134.0, 9.0, mono=True),
                    font_size=9.0, mono=True, color=C.from_hex(0x94A3B8),
                )
                badge_lbl = rec.category.upper()
                bx_b = mx + 21.0 + row_w - (88.0 if is_custom else 60.0)
                ov.rounded_rect(
                    bx_b, ry + 7.0, 52.0, 20.0, corner_radius=4,
                    fill=C.from_hex(0x1E293B), border_width=1.0, border_color=C.from_hex(tag_hex),
                )
                ov.text(bx_b + 6.0, ry + 11.0, badge_lbl[:6], font_size=8.5, mono=True, bold=True, color=C.from_hex(tag_hex))
                # Click row body to apply recipe immediately
                apply_w = (bx_b + 54.0) - (mx + 21.0)
                sc.hit_region(
                    f"inst_apply_recipe:{rec.id}", mx + 21.0, ry, apply_w, _INST_MODAL_ROW_H - 4.0,
                    capture_drag=False, cursor="pointer", layer=10,
                )
                if is_custom:
                    dx_b = mx + 21.0 + row_w - 28.0
                    ov.rounded_rect(
                        dx_b, ry + 6.0, 22.0, 22.0, corner_radius=4,
                        fill=C.from_hex(0x450A0A), border_width=1.0, border_color=C.from_hex(0xDC2626),
                    )
                    ov.text(dx_b + 7.0, ry + 10.0, "×", font_size=11.0, bold=True, color=C.from_hex(0xFCA5A5))
                    sc.hit_region(
                        f"inst_del_recipe:{rec.id}", dx_b, ry + 6.0, 22.0, 22.0,
                        capture_drag=False, cursor="pointer", layer=10,
                    )
                ry += _INST_MODAL_ROW_H

            if max_scroll > 0:
                self._draw_list_vscroll(
                    ov, sc, "inst_vscroll",
                    track_x=mx + mw - 24.5, track_y=list_y + 4.0, track_w=5.5, track_h=list_h - 8.0,
                    hit_x=mx + mw - 28.0, hit_w=12.0,
                    scroll_idx=self._inst_scroll_idx, vis_count=vis_rows, total_count=len(recipes),
                    max_scroll=max_scroll, layer=10, track_fill=0x1E293B,
                )

            # Footer: Save currently selected lane as reusable custom recipe
            sel_lane = None
            if tr is not None and self._tr_selected_lane_id:
                sel_lane = next((ln for ln in (tr.payload.get("lanes") or []) if str(ln.get("lane_id")) == self._tr_selected_lane_id), None)
            if sel_lane is not None:
                sl_lbl = str(sel_lane.get("label") or sel_lane.get("lane_id"))[:16]
                nb.button(
                    "btn_inst_save_lane_recipe",
                    f"★ Save '{sl_lbl}'",
                    accent=C.from_hex(0xD97706),
                    rect=(mx + 16.0, footer_y, 178.0, 28.0),
                    layer=10,
                )
            else:
                ov.text(mx + 16.0, footer_y + 8.0, "Click any recipe to create Voice + Channel + Lane", font_size=9.5, mono=True, color=C.from_hex(0x64748B))
            ov.text(
                mx + mw - 126.0, footer_y + 8.0,
                f"{self._inst_scroll_idx + 1}–{min(len(recipes), self._inst_scroll_idx + vis_rows)} / {len(recipes)}",
                font_size=9.5, mono=True, color=C.from_hex(0x64748B),
            )

        ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)

    # --- Pointer / Wheel / Widget Event Wiring ---

    def _handle_inst_modal_pointer(self, rid: str, ctx: Any) -> bool:
        if not self.show_inst_modal:
            return False
        if rid == "inst_modal_backdrop":
            self.close_inst_modal()
            return True
        if rid == "inst_modal_body" or rid == "inst_recipe_list":
            return True
        if rid.startswith("inst_route:"):
            rr_id = rid[len("inst_route:") :]
            if rr_id in ROUTING_RECIPE_BY_ID:
                self._inst_routing_id = rr_id
                voice = self._inst_modal_target_voice()
                board = self._active_mix_board()
                eff = self._inst_effective_routing_recipe(voice)
                targets = find_board_send_targets(self.controller.graph, board.id) if board is not None else {}
                self._inst_room_send = bool(targets.get("room")) and (eff.room_send_db is not None)
                self._inst_delay_send = bool(targets.get("delay")) and (eff.delay_send_db is not None)
            return True
        if rid.startswith("inst_apply_recipe:"):
            rec_id = rid[len("inst_apply_recipe:") :]
            self._apply_inst_modal_recipe(rec_id, ctx=ctx)
            return True
        if rid.startswith("inst_del_recipe:"):
            rec_id = rid[len("inst_del_recipe:") :]
            self.run_command(format_command("recipe.delete", rec_id), ctx=ctx)
            return True
        return False

    def _handle_inst_modal_wheel(self, rid: str, dy: float) -> bool:
        if not self.show_inst_modal or rid != "inst_recipe_list":
            return False
        self._inst_scroll_accum += float(dy)
        step = 0
        while self._inst_scroll_accum >= 0.45:
            step -= 1
            self._inst_scroll_accum -= 0.45
        while self._inst_scroll_accum <= -0.45:
            step += 1
            self._inst_scroll_accum += 0.45
        if step != 0:
            self._inst_scroll_idx = max(0, self._inst_scroll_idx + step)
        return True

    def _apply_inst_modal_recipe(self, rec_id: str, *, ctx: Any) -> None:
        tr = self._inst_modal_target_track()
        if tr is None:
            return
        board = self._active_mix_board()
        voice = self._inst_modal_target_voice()
        # Only pass custom Name / Channel if user explicitly typed them
        custom_nm = self._inst_name_buf.strip() if (self._inst_name_manual and self._inst_name_buf.strip()) else None
        custom_ch = self._inst_ch_buf.strip() if (self._inst_ch_manual and self._inst_ch_buf.strip()) else None
        cmd = format_command(
            "track.add_instrument",
            tr.id,
            board=board.id if board is not None else None,
            recipe=rec_id,
            name=custom_nm,
            channel=custom_ch,
        )
        res = self.run_command(cmd, ctx=ctx)
        if res.ok:
            lid = str(res.data.get("lane_id") or "")
            if lid:
                self._tr_selected_lane_id = lid
            self.close_inst_modal()
            if self._focal_node() is None or self._focal_node().id != tr.id:
                self.run_command(format_command("view.focus", tr.id, open_editor=True), ctx=ctx, toast=False)

    def _wire_track_recipes_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_tr_add_inst")
        def _on_tr_add_inst(ctx: Any) -> None:
            self.open_inst_modal(tab="revolver")

        @nb.on_click("btn_voice_add_to_track")
        def _on_voice_add_to_track(ctx: Any) -> None:
            v = self._active_voice()
            self.open_inst_modal(voice_id=v.id if v is not None else None, tab="revolver")

        @nb.on_click("btn_inst_close")
        def _on_inst_close(ctx: Any) -> None:
            self.close_inst_modal()

        @nb.on_change("inst_modal_tabs")
        def _on_inst_tabs(ctx: Any) -> None:
            val = str(ctx.value("inst_modal_tabs") or "revolver").strip()
            self._inst_tab = "recipes" if val == "recipes" else "revolver"

        @nb.on_change("inst_name_in")
        def _on_inst_name_in(ctx: Any, ev: dict[str, Any]) -> None:
            val = str(ev.get("value", ""))
            self._inst_name_buf = val
            self._inst_name_manual = bool(val.strip())
            if not self._inst_ch_manual:
                self._inst_ch_buf = self._inst_suggested_channel_key(val, self._active_mix_board())
            if ev.get("submitted") and self._inst_tab == "revolver":
                _on_inst_create_revolver(ctx)

        @nb.on_change("inst_ch_in")
        def _on_inst_ch_in(ctx: Any, ev: dict[str, Any]) -> None:
            val = str(ev.get("value", ""))
            self._inst_ch_buf = val
            self._inst_ch_manual = bool(val.strip())
            if ev.get("submitted") and self._inst_tab == "revolver":
                _on_inst_create_revolver(ctx)

        @nb.on_click("btn_inst_toggle_room")
        def _on_inst_toggle_room(ctx: Any) -> None:
            self._inst_room_send = not self._inst_room_send

        @nb.on_click("btn_inst_toggle_delay")
        def _on_inst_toggle_delay(ctx: Any) -> None:
            self._inst_delay_send = not self._inst_delay_send

        @nb.on_click("btn_inst_lane_only")
        def _on_inst_lane_only(ctx: Any) -> None:
            tr = self._inst_modal_target_track()
            if tr is None:
                return
            nm = self._inst_name_buf.strip() or f"Lane {len(tr.payload.get('lanes') or []) + 1}"
            ch = slugify_channel_key(self._inst_ch_buf.strip(), fallback="master") if self._inst_ch_buf.strip() else "master"
            res = self.run_command(format_command("track.add_lane", tr.id, label=nm, channel=ch), ctx=ctx)
            if res.ok:
                lanes_now = tr.payload.get("lanes") or []
                if lanes_now:
                    self._tr_selected_lane_id = str(lanes_now[-1].get("lane_id") or "")
                self.close_inst_modal()

        @nb.on_click("btn_inst_create_revolver")
        def _on_inst_create_revolver(ctx: Any) -> None:
            tr = self._inst_modal_target_track()
            if tr is None:
                return
            board = self._active_mix_board()
            voice = self._inst_modal_target_voice()
            nm = self._inst_name_buf.strip() or (_display_name(voice) if voice is not None else "Instrument")
            ck = self._inst_ch_buf.strip() or None
            cmd = format_command(
                "track.add_instrument",
                tr.id,
                board=board.id if board is not None else None,
                voice=voice.id if voice is not None else None,
                recipe=self._inst_routing_id,
                name=nm,
                channel=ck,
                room_send=self._inst_room_send,
                delay_send=self._inst_delay_send,
            )
            res = self.run_command(cmd, ctx=ctx)
            if res.ok:
                lid = str(res.data.get("lane_id") or "")
                if lid:
                    self._tr_selected_lane_id = lid
                self.close_inst_modal()
                if self._focal_node() is None or self._focal_node().id != tr.id:
                    self.run_command(format_command("view.focus", tr.id, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_inst_save_lane_recipe")
        def _on_inst_save_lane_recipe(ctx: Any) -> None:
            tr = self._inst_modal_target_track()
            lid = self._tr_selected_lane_id
            if tr is None or not lid:
                return
            ln = next((x for x in (tr.payload.get("lanes") or []) if str(x.get("lane_id")) == lid), None)
            if ln is None:
                return
            rec_nm = self._inst_name_buf.strip() or str(ln.get("label") or lid)
            board = self._active_mix_board()
            self.run_command(
                format_command("recipe.save", tr.id, lane_id=lid, name=rec_nm, board=board.id if board else None),
                ctx=ctx,
            )

        # --- Bottom Selected-Lane Mixer Routing Dropdown + Contextual `+ Ch` / `⊞` ---

        @nb.on_change("tr_lane_ch_sel")
        def _on_tr_lane_ch_sel(ctx: Any) -> None:
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            val = str(ctx.value("tr_lane_ch_sel") or "").strip()
            if tr is not None and tr.is_editable and lid and val:
                board = self._active_mix_board()
                self.run_command(
                    format_command(
                        "track.route_lane",
                        tr.id,
                        lane_id=lid,
                        channel=val,
                        board=board.id if board is not None else None,
                    ),
                    ctx=ctx,
                )

        @nb.on_click("btn_tr_lane_create_ch")
        def _on_tr_lane_create_ch(ctx: Any) -> None:
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            if tr is None or not tr.is_editable or not lid:
                return
            ln = next((x for x in (tr.payload.get("lanes") or []) if str(x.get("lane_id")) == lid), None)
            if ln is None:
                return
            ch = str(ln.get("default_channel") or "").strip() or slugify_channel_key(str(ln.get("label") or lid))
            board = self._active_mix_board()
            self.run_command(
                format_command(
                    "track.route_lane",
                    tr.id,
                    lane_id=lid,
                    channel=ch,
                    board=board.id if board is not None else None,
                    create_channel=True,
                ),
                ctx=ctx,
            )

        @nb.on_click("btn_tr_lane_open_mix")
        def _on_tr_lane_open_mix(ctx: Any) -> None:
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            board = self._active_mix_board()
            if tr is None or board is None or not lid:
                return
            ln = next((x for x in (tr.payload.get("lanes") or []) if str(x.get("lane_id")) == lid), None)
            cur_ch = str(ln.get("default_channel") or "").strip() if ln is not None else ""
            _, matched_cid = self._lane_mixer_channel_options(cur_ch)
            target_id = matched_cid or board.id
            self.run_command(format_command("view.focus", target_id, open_editor=True), ctx=ctx, toast=False)
