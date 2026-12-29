"""Mixer Console & Generic Node Inspector renderer mixin extracted from `track_mixer.py` (`WRK-107`)."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


class GessoMixerConsoleMixin:
    @staticmethod
    def _fader_local_y_to_db(ly: float, height: float) -> float:
        ratio = 1.0 - max(0.0, min(1.0, ly / max(1.0, height)))
        return round(-48.0 + ratio * 54.0, 1)  # -48 dB .. +6 dB

    @staticmethod
    def _db_to_fader_ratio(db: float) -> float:
        return max(0.0, min(1.0, (float(db) + 48.0) / 54.0))

    @staticmethod
    def _pan_local_x_to_val(lx: float, width: float) -> float:
        ratio = max(0.0, min(1.0, lx / max(1.0, width)))
        return round(-1.0 + ratio * 2.0, 2)

    def _render_mixer_editor(self, ctx: Any, vw: float, vh: float, focal: Node) -> None:
        """GPU Multi-Channel Mixing Console + Bottom Horizontal FX Rack (`SPEC-017`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph

        # Resolve MixBoard + active selected channel / FX chain cleanly from any mixer-family focal node
        board = self._active_mix_board()
        if focal.kind == "mix_board":
            board = focal
        elif focal.kind == "mix_channel":
            self.selected_mixer_channel_id = focal.id
            for bd in self._mix_boards():
                if focal.id in (bd.payload.get("channel_ids") or ()):
                    board = bd
                    break
        elif focal.kind == "fx_chain":
            # Select whichever channel (or master) owns this fx_chain
            for ch in g.nodes(kind="mix_channel"):
                if ch.payload.get("fx_chain_node_id") == focal.id:
                    self.selected_mixer_channel_id = ch.id
                    break
            else:
                if board is not None and board.payload.get("fx_chain_node_id") == focal.id:
                    self.selected_mixer_channel_id = "__master__"

        if board is None:
            self._render_generic_node_editor(ctx, vw, vh, focal)
            return

        ch_ids = [str(cid) for cid in (board.payload.get("channel_ids") or ()) if str(cid) in g]
        if self.selected_mixer_channel_id != "__master__" and self.selected_mixer_channel_id not in ch_ids:
            self.selected_mixer_channel_id = ch_ids[0] if ch_ids else "__master__"

        cx, cw = self._content_bounds(vw)
        # Top Mixer Toolbar
        sc.rounded_rect(cx, 84, cw, 34, corner_radius=7, fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B))
        narrow_tb = (vw - 384.0) < (cx + 518.0)
        bd_opts = [(b.id, _display_name(b)[:17]) for b in self._mix_boards()]
        bd_w = 136.0 if narrow_tb else 168.0
        bd_r = (cx + 6.0, 87.0, bd_w, 28.0)
        nb.dropdown("mix_board_sel", "Mixer", bd_opts, value=board.id, rect=bd_r)
        sc.hit_region(f"node:{board.id}", *bd_r, capture_drag=False)

        q_cnt_mx = self.render_queue_count()
        pv_ch = self._preview_mixer_channel()
        self._ensure_mixer_visual_state()
        b_x = cx + bd_w + 10.0
        var_w = 58.0 if narrow_tb else 78.0
        ch_w = 60.0 if narrow_tb else 82.0
        pv_w = 60.0 if narrow_tb else 82.0
        sc_w = 54.0 if narrow_tb else 72.0
        for wid, lbl, acc, rect in [
            ("btn_mix_add_variant", "+ Var" if narrow_tb else "+ Variant", 0x8B5CF6, (b_x, 87.0, var_w, 28.0)),
            ("btn_mix_add_ch", "+ Ch" if narrow_tb else "+ Channel", 0x38BDF8, (b_x + var_w + 4.0, 87.0, ch_w, 28.0)),
            (
                "btn_mix_add_preview",
                ("♬ Prev" if pv_ch is not None else "+ Prev") if narrow_tb else ("♬ Preview" if pv_ch is not None else "+ Preview"),
                0x0F766E if pv_ch is not None else 0x14B8A6,
                (b_x + var_w + ch_w + 8.0, 87.0, pv_w, 28.0),
            ),
            (
                "btn_mix_scope",
                "∿ Scp" if narrow_tb else "∿ Scope",
                0x0284C7 if self._mix_scope_visible else 0x334155,
                (b_x + var_w + ch_w + pv_w + 12.0, 87.0, sc_w, 28.0),
            ),
            (
                "btn_play_track",
                "⏳ Loading" if self._play_loading else ("■ Stop" if (self.is_playing and self.play_mode == "track") else "▶ Play Mix"),
                0xF59E0B if self._play_loading else (0xEF4444 if (self.is_playing and self.play_mode == "track") else 0x22C55E),
                (vw - 384.0, 87.0, 84.0, 28.0),
            ),
            (
                "btn_tr_render",
                f"✦ +Q ({q_cnt_mx})" if q_cnt_mx > 0 else "✦ Render",
                0x7C3AED if q_cnt_mx > 0 else 0xA855F7,
                (vw - 294.0, 87.0, 84.0, 28.0),
            ),
            ("btn_mix_bounce", "↻ Bounce" if self._export_busy_btn == "btn_mix_bounce" else "Bounce", 0xF59E0B if self._export_busy_btn == "btn_mix_bounce" else 0x64748B, (vw - 204.0, 87.0, 74.0, 28.0)),
            ("btn_export_master", "↻ Export..." if self._export_busy_btn == "btn_export_master" else "⬇ Export WAV", 0xF59E0B if self._export_busy_btn == "btn_export_master" else 0x16A34A, (vw - 124.0, 87.0, 112.0, 28.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        badge_x = cx + 518.0
        if (self._mon_mono or self._mon_laptop) and badge_x + 128.0 < vw - 390.0:
            mon_tag = "MON: " + "+".join(p for p, on in (("MONO", self._mon_mono), ("LAPTOP", self._mon_laptop)) if on)
            sc.rounded_rect(badge_x, 91.0, 126.0, 20.0, corner_radius=4.0, fill=C.from_hex(0x451A03), border_width=1.0, border_color=C.from_hex(0xF59E0B))
            sc.text(badge_x + 6.0, 95.0, mon_tag, font_size=9.5, mono=True, bold=True, color=C.from_hex(0xFCD34D))
        elif self._last_export_summary and badge_x + 180.0 < vw - 390.0:
            sc.text(badge_x + 4.0, 95.0, self._last_export_summary[:30], font_size=9.5, mono=True, color=C.from_hex(0x4ADE80))

        # Layout split: Upper Console + optional Visual Scope Deck (`SPEC-095`) + Lower Horizontal FX Rack
        body_y = 124.0
        body_h = max(340.0, vh - body_y - 46.0)
        scope_h = 104.0 if (self._mix_scope_visible and body_h >= 460.0) else 0.0
        if scope_h > 0.0:
            fx_h = max(172.0, min(194.0, (body_h - scope_h - 14.0) * 0.42))
            deck_h = max(190.0, body_h - scope_h - fx_h - 14.0)
        else:
            fx_h = max(188.0, min(220.0, body_h * 0.42))
            deck_h = max(210.0, body_h - fx_h - 8.0)

        insp_w = 272.0
        console_w = max(420.0, cw - insp_w - 8.0)
        sc.rounded_rect(cx, body_y, console_w, deck_h, corner_radius=8, fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x334155))

        self._mixer_channel_slots = []
        self._mixer_meter_rects = {}
        self._mixer_fader_rects = {}
        self._mixer_pan_rects = {}
        self._mixer_send_rects = {}
        self._mix_insp_sends = []

        master_w = 136.0
        strip_w = 130.0
        gap = 7.0
        avail_ch_w = console_w - master_w - 22.0
        max_ch = min(8, max(1, int(avail_ch_w // (strip_w + gap))))
        max_scroll = max(0, len(ch_ids) - max_ch)
        self._mixer_strip_scroll = max(0, min(self._mixer_strip_scroll, max_scroll))
        vis_ch_ids = ch_ids[self._mixer_strip_scroll : self._mixer_strip_scroll + max_ch]

        if max_scroll > 0:
            for wid, lbl, rect in [
                ("btn_mix_strip_prev", "‹", (cx + console_w - master_w - 56.0, body_y + 4.0, 20.0, 20.0)),
                ("btn_mix_strip_next", "›", (cx + console_w - master_w - 32.0, body_y + 4.0, 20.0, 20.0)),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(0x334155), rect=rect)

        def _draw_strip(node: Node, sx: float, sw: float, *, is_master: bool = False, slot_idx: int = -1) -> None:
            sel_key = "__master__" if is_master else node.id
            is_sel = self.selected_mixer_channel_id == sel_key
            is_preview = (not is_master) and str(node.payload.get("channel_key") or "").strip().lower() == "preview"
            sy = body_y + 8.0
            sh = deck_h - 16.0
            sc.rounded_rect(
                sx, sy, sw, sh, corner_radius=7.0,
                fill=C.from_hex(0x0E242B if (is_preview and is_sel) else (0x0C1D24 if is_preview else (0x132036 if is_sel else (0x161B2E if is_master else 0x0F172A)))),
                border_width=1.5 if (is_sel or is_preview) else 1.0,
                border_color=C.from_hex(0x2DD4BF if (is_preview and is_sel) else (0x14B8A6 if is_preview else (0x38BDF8 if is_sel else (0xA855F7 if is_master else 0x1E293B)))),
            )
            # Strip header (left-click selects FX Rack, right-click opens NodeContextMenu!)
            hdr_h = 34.0
            raw_t = "MASTER BUS" if is_master else _display_name(node).replace("Mix: ", "")
            title = (raw_t[:13] + "…") if len(raw_t) > 14 else raw_t
            sc.text(sx + 8.0, sy + 7.0, title, font_size=11.0, bold=True, color=C.from_hex(0xE9D5FF if is_master else (0x99F6E4 if is_preview else 0xF8FAFC)))
            sub = f"LUFS {self._resolve_decimal_param(node, 'target_lufs_node_id', 'target_lufs', -14.0):.0f}" if is_master else ("preview · LIVE" if is_preview else str(node.payload.get("channel_key", ""))[:14])
            sc.text(sx + 8.0, sy + 21.0, sub, font_size=9.0, mono=True, color=C.from_hex(0x5EEAD4 if is_preview else 0x94A3B8))
            sc.hit_region(f"mix_sel:{sel_key}", sx + 2, sy + 2, sw - 4, hdr_h, capture_drag=(not is_master), cursor="pointer")

            # Vertical GPU Fader + Stereo VU Meter Track
            db = self._channel_gain_db(node)
            sends_list = node.payload.get("sends") if (not is_master and isinstance(node.payload.get("sends"), list)) else []
            has_send = bool(sends_list)
            extra_bottom = (24.0 if has_send else 0.0) + (24.0 if is_preview else 0.0)
            fader_y = sy + 40.0
            fader_h = max(56.0, sh - ((124.0 + extra_bottom) if not is_master else 118.0))
            fader_x = sx + 22.0
            fader_w = 34.0
            sc.rounded_rect(fader_x + 13.0, fader_y, 8.0, fader_h, corner_radius=4.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))
            # 0 dB unity tick
            zero_y = fader_y + (1.0 - self._db_to_fader_ratio(0.0)) * fader_h
            sc.rounded_rect(fader_x + 4.0, zero_y, 26.0, 1.5, fill=C.from_hex(0x475569))
            # Active fill + thumb
            ratio = self._db_to_fader_ratio(db)
            thumb_y = fader_y + (1.0 - ratio) * (fader_h - 12.0)
            sc.rounded_rect(fader_x + 14.0, thumb_y + 6.0, 6.0, max(2.0, fader_y + fader_h - (thumb_y + 6.0)), corner_radius=3.0, fill=C.from_hex(0xA855F7 if is_master else (0x14B8A6 if is_preview else 0x0284C7)))
            sc.rounded_rect(fader_x + 4.0, thumb_y, 26.0, 12.0, corner_radius=3.0, fill=C.from_hex(0xE2E8F0), border_width=1.0, border_color=C.from_hex(0x38BDF8))
            self._mixer_fader_rects[node.id] = (fader_x, fader_y, fader_w, fader_h)
            sc.hit_region(f"fader:{node.id}", fader_x, fader_y, fader_w, fader_h, capture_drag=True, cursor="pointer")

            # Live VU Meter column right beside fader
            meter_x = sx + sw - 38.0
            meter_w = 14.0
            sc.rounded_rect(meter_x, fader_y, meter_w, fader_h, corner_radius=3.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))
            m_key = "__master__" if is_master else str(node.payload.get("channel_key") or node.id)
            self._mixer_meter_rects[m_key] = (meter_x, fader_y, meter_w, fader_h)

            # Right-clickable dB value pill
            db_y = fader_y + fader_h + 6.0
            gnid = str(node.payload.get("gain_node_id") or "")
            g_der = bool(gnid and gnid in g and g.get(gnid).is_derived)
            sc.rounded_rect(sx + 8.0, db_y, sw - 16.0, 20.0, corner_radius=4.0, fill=C.from_hex(0x1E1B12 if g_der else 0x0A101E), border_width=1.0, border_color=C.from_hex(0xF59E0B if g_der else 0x1E293B))
            sc.text(sx + 16.0, db_y + 4.0, f"{'ƒ ' if g_der else ''}{db:+.1f} dB", font_size=10.0, mono=True, bold=True, color=C.from_hex(0xFBBF24 if g_der else 0x38BDF8))
            if gnid and gnid in g:
                sc.hit_region(f"node:{gnid}", sx + 8.0, db_y, sw - 16.0, 20.0, capture_drag=False, cursor="pointer")

            if is_master:
                # Non-destructive live A/B monitor toggles (`SPEC-045` / `WRK-052`, live output only)
                mon_y = db_y + 26.0
                bw_m = (sw - 20.0) * 0.5
                nb.button("btn_mon_mono", "Mono", accent=C.from_hex(0xF59E0B if self._mon_mono else 0x334155), rect=(sx + 8.0, mon_y, bw_m, 22.0))
                nb.button("btn_mon_laptop", "Laptop", accent=C.from_hex(0xF59E0B if self._mon_laptop else 0x334155), rect=(sx + 12.0 + bw_m, mon_y, bw_m, 22.0))
            if not is_master:
                # Draggable Pan slider
                pan = self._channel_pan(node)
                pan_y = db_y + 25.0
                pan_x = sx + 8.0
                pan_w = sw - 16.0
                sc.rounded_rect(pan_x, pan_y, pan_w, 16.0, corner_radius=4.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))
                sc.rounded_rect(pan_x + pan_w * 0.5 - 0.5, pan_y + 2.0, 1.0, 12.0, fill=C.from_hex(0x475569))
                px_k = pan_x + ((pan + 1.0) * 0.5) * (pan_w - 10.0)
                sc.rounded_rect(px_k, pan_y + 2.0, 10.0, 12.0, corner_radius=3.0, fill=C.from_hex(0x38BDF8))
                self._mixer_pan_rects[node.id] = (pan_x, pan_y, pan_w, 16.0)
                sc.hit_region(f"pan:{node.id}", pan_x, pan_y, pan_w, 16.0, capture_drag=True, cursor="pointer")

                # Mute / Solo buttons (`SPEC-076`: honor per-board `muted_channel_ids`!)
                ms_y = pan_y + 21.0
                b_muted_ids = {str(c).strip() for c in (board.payload.get("muted_channel_ids") or ()) if str(c).strip()}
                is_m = bool(node.payload.get("mute", False)) or (node.id in b_muted_ids)
                is_s = bool(node.payload.get("solo", False))
                bw = (sw - 22.0) * 0.5
                mr = (sx + 8.0, ms_y, bw, 22.0)
                sr_r = (sx + 14.0 + bw, ms_y, bw, 22.0)
                if 0 <= slot_idx < 8:
                    nb.button(f"btn_mix_mute_{slot_idx}", "M", accent=C.from_hex(0xEF4444 if is_m else 0x334155), rect=mr)
                    nb.button(f"btn_mix_solo_{slot_idx}", "S", accent=C.from_hex(0xF59E0B if is_s else 0x334155), rect=sr_r)

                next_y = ms_y + 26.0
                if is_preview:
                    nb.button("btn_mix_preview_ring", "∞ Ring ON" if self._midi_preview_ring else "∞ Ring", accent=C.from_hex(0x14B8A6 if self._midi_preview_ring else 0x334155), rect=(sx + 8.0, next_y, sw - 16.0, 20.0))
                    next_y += 24.0

                # Interactive Send level mini-bar (`SPEC-018`)
                if sends_list:
                    s0 = sends_list[0]
                    sid0 = str(s0.get("send_id", "s_room"))
                    lnid0 = str(s0.get("level_node_id") or "")
                    lvl0 = float(g.get(lnid0).as_decimal()) if (lnid0 and lnid0 in g and g.get(lnid0).kind == "decimal") else float(s0.get("level", 0.0))
                    tgt_id = str(s0.get("target_channel_id") or "")
                    tgt_lbl = _display_name(g.get(tgt_id)).replace(" (Send)", "")[:8] if tgt_id in g else "Send"
                    snd_y = next_y
                    snd_x = sx + 8.0
                    snd_w = sw - 16.0
                    sc.rounded_rect(snd_x, snd_y, snd_w, 16.0, corner_radius=4.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x334155))
                    fill_sw = max(2.0, (snd_w - 2.0) * max(0.0, min(1.0, lvl0)))
                    sc.rounded_rect(snd_x + 1.0, snd_y + 1.0, fill_sw, 14.0, corner_radius=3.0, fill=C(124, 58, 237, 175))
                    sc.text(snd_x + 5.0, snd_y + 2.5, f"→{tgt_lbl} {lvl0:.2f}", font_size=8.5, mono=True, color=C.from_hex(0xF8FAFC))
                    self._mixer_send_rects[(node.id, sid0)] = (snd_x, snd_y, snd_w, 16.0)
                    sc.hit_region(f"send:{node.id}:{sid0}", snd_x, snd_y, snd_w, 16.0, capture_drag=True, cursor="pointer")

        sx = cx + 8.0
        for idx, cid in enumerate(vis_ch_ids):
            self._mixer_channel_slots.append(cid)
            _draw_strip(g.get(cid), sx, strip_w, is_master=False, slot_idx=idx)
            sx += strip_w + gap

        # Pinned Master Bus strip on right of Console Deck
        _draw_strip(board, cx + console_w - master_w - 8.0, master_w, is_master=True)

        # --- Right-Side Selected Channel Inspector (`SPEC-019`: edit EVERY channel/master parameter!) ---
        ix = cx + console_w + 8.0
        iy = body_y
        sc.rounded_rect(ix, iy, insp_w, deck_h, corner_radius=8, fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x38BDF8))
        owner_node = board if self.selected_mixer_channel_id == "__master__" else (g.get(self.selected_mixer_channel_id) if self.selected_mixer_channel_id in g else board)
        is_owner_master = owner_node.kind == "mix_board"

        sc.text(
            ix + 10.0, iy + 9.0,
            "Master Bus Inspector" if is_owner_master else "Channel Inspector",
            font_size=11.5, bold=True, color=C.from_hex(0xE9D5FF if is_owner_master else 0x38BDF8),
        )
        if not is_owner_master:
            for wid, lbl, acc, rect in [
                ("btn_mix_ch_left", "<", 0x334155, (ix + insp_w - 110.0, iy + 5.0, 22.0, 22.0)),
                ("btn_mix_ch_right", ">", 0x334155, (ix + insp_w - 84.0, iy + 5.0, 22.0, 22.0)),
                ("btn_mix_del_ch", "× Del", 0xDC2626, (ix + insp_w - 58.0, iy + 5.0, 50.0, 22.0)),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        ry = iy + 34.0
        # 1. Name
        sc.text(ix + 10.0, ry + 5.0, "Name", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
        nr = (ix + 54.0, ry, insp_w - 64.0, 24.0)
        nb.text_input("mix_ch_name", "", value=_display_name(owner_node), rect=nr)
        ry += 29.0

        # 2. Routing Key (channel) or Target LUFS (master)
        if is_owner_master:
            lufs_v = self._resolve_decimal_param(board, "target_lufs_node_id", "target_lufs", -14.0)
            sc.text(ix + 10.0, ry + 5.0, "LUFS", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            lr = (ix + 54.0, ry, 74.0, 24.0)
            nb.text_input("mix_master_lufs_in", "", value=f"{lufs_v:.1f}", rect=lr)
            for wid, lbl, rect in [
                ("btn_mix_lufs_dec", "−1", (ix + 134.0, ry, 34.0, 24.0)),
                ("btn_mix_lufs_inc", "+1", (ix + 172.0, ry, 34.0, 24.0)),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(0x334155), rect=rect)
            ry += 29.0
        else:
            sc.text(ix + 10.0, ry + 5.0, "Key", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            kr = (ix + 54.0, ry, insp_w - 64.0, 24.0)
            nb.text_input("mix_ch_key", "", value=str(owner_node.payload.get("channel_key", "")), rect=kr)
            ry += 29.0

        # 3. Precision Gain (dB) + Unity 0 dB reset
        cur_db = self._channel_gain_db(owner_node)
        sc.text(ix + 10.0, ry + 5.0, "Gain", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
        gr = (ix + 54.0, ry, 74.0, 24.0)
        nb.text_input("mix_ch_gain_in", "", value=f"{cur_db:.1f}", rect=gr)
        sc.text(ix + 132.0, ry + 5.0, "dB", font_size=9.5, mono=True, color=C.from_hex(0x64748B))
        z_r = (ix + 154.0, ry, 44.0, 24.0)
        nb.button("btn_mix_gain_zero", "0 dB", accent=C.from_hex(0x334155), rect=z_r)
        ry += 29.0

        if not is_owner_master:
            # 4. Precision Pan + Center reset
            cur_pan = self._channel_pan(owner_node)
            sc.text(ix + 10.0, ry + 5.0, "Pan", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            pr_in = (ix + 54.0, ry, 74.0, 24.0)
            nb.text_input("mix_ch_pan_in", "", value=f"{cur_pan:.2f}", rect=pr_in)
            c_r = (ix + 154.0, ry, 44.0, 24.0)
            nb.button("btn_mix_pan_center", "Ctr", accent=C.from_hex(0x334155), rect=c_r)
            ry += 30.0

            # 5. Full Sends Routing (PRE/POST, level bar, remove + Add Send target picker)
            sc.rounded_rect(ix + 8.0, ry, insp_w - 16.0, 1.0, fill=C.from_hex(0x1E293B))
            ry += 6.0
            o_sends = owner_node.payload.get("sends") if isinstance(owner_node.payload.get("sends"), list) else []
            sc.text(ix + 10.0, ry, f"Sends ({len(o_sends)})", font_size=9.5, mono=True, bold=True, color=C.from_hex(0xC084FC))
            ry += 16.0
            for si, s_item in enumerate(o_sends[:3]):
                if ry + 22.0 > iy + deck_h - 32.0:
                    break
                sid = str(s_item.get("send_id", f"s_{si}"))
                self._mix_insp_sends.append((owner_node.id, sid))
                tgt_id = str(s_item.get("target_channel_id") or "")
                tgt_lbl = _display_name(g.get(tgt_id)).replace("Mix: ", "").replace(" (Send)", "")[:9] if tgt_id in g else tgt_id[:9]
                lnid = str(s_item.get("level_node_id") or "")
                lvl = float(g.get(lnid).as_decimal()) if (lnid and lnid in g and g.get(lnid).kind == "decimal") else float(s_item.get("level", 0.0))
                is_pre = bool(s_item.get("pre_fader", False))

                # Draggable send bar + 1-click `∿` Send Automation button (`SPEC-089`)
                sb_x, sb_w = ix + 10.0, max(60.0, insp_w - 114.0)
                sc.rounded_rect(sb_x, ry, sb_w, 20.0, corner_radius=4.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x334155))
                sc.rounded_rect(sb_x + 1.0, ry + 1.0, max(2.0, (sb_w - 2.0) * max(0.0, min(1.0, lvl))), 18.0, corner_radius=3.0, fill=C(124, 58, 237, 175))
                sc.text(sb_x + 5.0, ry + 4.0, self._trunc(f"→{tgt_lbl} {lvl:.2f}", sb_w - 8.0, 9.0, mono=True), font_size=9.0, mono=True, color=C.from_hex(0xF8FAFC))
                self._mixer_send_rects[(owner_node.id, sid)] = (sb_x, ry, sb_w, 20.0)
                sc.hit_region(f"send:{owner_node.id}:{sid}", sb_x, ry, sb_w, 20.0, capture_drag=True, cursor="pointer")

                nb.button(f"btn_send_auto_{si}", "∿", accent=C.from_hex(0x0D9488), rect=(sb_x + sb_w + 3.0, ry, 22.0, 20.0))
                nb.button(f"btn_send_pre_{si}", "PRE" if is_pre else "PST", accent=C.from_hex(0x0284C7 if is_pre else 0x334155), rect=(sb_x + sb_w + 28.0, ry, 38.0, 20.0))
                nb.button(f"btn_send_rm_{si}", "×", accent=C.from_hex(0x64748B), rect=(sb_x + sb_w + 69.0, ry, 22.0, 20.0))
                ry += 24.0

            # Add Send row at bottom of Inspector
            existing_tgts = {str(s.get("target_channel_id")) for s in o_sends}
            send_cands = [
                (cid, _display_name(g.get(cid)).replace("Mix: ", "")[:14])
                for cid in ch_ids
                if cid != owner_node.id and cid not in existing_tgts
            ]
            if send_cands:
                if not any(k == self._mix_send_target_id for k, _ in send_cands):
                    self._mix_send_target_id = send_cands[0][0]
                add_y = iy + deck_h - 30.0
                s_dd_r = (ix + 10.0, add_y, insp_w - 86.0, 24.0)
                s_btn_r = (ix + insp_w - 70.0, add_y, 60.0, 24.0)
                nb.dropdown("mix_send_target_sel", "", send_cands, value=self._mix_send_target_id, rect=s_dd_r)
                nb.button("btn_mix_add_send", "+ Send", accent=C.from_hex(0x7C3AED), rect=s_btn_r)
        else:
            sc.text(ix + 10.0, ry + 8.0, "Tip: Double-click any fader\nfor 0.0 dB or pan for Ctr.\nRight-click dB for DAG menu.", font_size=9.5, mono=True, color=C.from_hex(0x64748B))

        # --- Optional Middle Visual Spectrum, EQ Curve & Master LUFS Deck (`SPEC-095`) ---
        fx_id = str(owner_node.payload.get("fx_chain_node_id") or "")
        fx_node = g.get(fx_id) if (fx_id and fx_id in g) else None
        self._fx_active_chain_id = fx_node.id if fx_node is not None else None
        if scope_h > 0.0:
            scope_y = body_y + deck_h + 7.0
            self._render_mixer_scope_deck(sc, nb, C, board, owner_node, fx_node, cx, scope_y, cw, scope_h)
            fx_y = scope_y + scope_h + 7.0
        else:
            self._mix_scope_plot_rect = (0.0, 0.0, 0.0, 0.0)
            self._mix_scope_lufs_rect = (0.0, 0.0, 0.0, 0.0)
            fx_y = body_y + deck_h + 8.0

        # --- Lower Panel: All-Parameter Reorderable Horizontal FX Rack ---
        sc.rounded_rect(cx, fx_y, cw, fx_h, corner_radius=8, fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155))

        self._render_fx_chain_header_bar(sc, nb, C, owner_node, fx_node, cx, cw, fx_y)

        if fx_node is not None:
            # Add FX dropdown (built-ins + Gestate WASM FX cartridges!) + button + Preset dropdown
            wasm_fx_carts = self._get_wasm_fx_cartridges()
            wasm_fx_by_id = {c.id: c for c in wasm_fx_carts}
            add_opts = [(k, k.upper()) for k in sorted(FX_MODULE_DEFAULTS.keys())]
            for wc in wasm_fx_carts:
                add_opts.append((f"wasm_fx:{wc.id}", f"⚡ {wc.name[:13]}"))
            if not any(k == self._fx_add_type for k, _ in add_opts):
                self._fx_add_type = add_opts[0][0]
            nb.button("btn_fx_browse_wasm", "◈ FX", accent=C.from_hex(0x7C3AED), rect=(cx + cw - 486.0, fx_y + 6.0, 54.0, 26.0))
            nb.dropdown("fx_add_sel", "", add_opts, value=self._fx_add_type, rect=(cx + cw - 426.0, fx_y + 6.0, 140.0, 26.0))
            nb.button("btn_fx_add", "+ FX", accent=C.from_hex(0x0284C7), rect=(cx + cw - 280.0, fx_y + 6.0, 56.0, 26.0))

            preset_opts = [(k, k.replace("_", " ").title()) for k in sorted(FX_ROLE_PRESETS.keys())]
            cur_preset = str(fx_node.payload.get("preset", ""))
            if cur_preset and not any(k == cur_preset for k, _ in preset_opts):
                preset_opts.insert(0, (cur_preset, cur_preset))
            pr_r = (cx + cw - 216.0, fx_y + 6.0, 204.0, 26.0)
            nb.dropdown("fx_preset_sel", "Preset", preset_opts, value=cur_preset or preset_opts[0][0], rect=pr_r)

            mods = list(fx_node.payload.get("modules") or [])
            self._fx_bar_meta.clear()
            card_y = fx_y + 38.0
            card_h = max(108.0, fx_h - 46.0)
            if not mods:
                sc.text(cx + 16, card_y + 24, "Empty FX Rack — pick a Preset or click + FX to build a signal chain.", font_size=11.0, mono=True, color=C.from_hex(0x64748B))
            else:
                max_vis = 5 if cw >= 1040.0 else 4
                max_scroll = max(0, len(mods) - max_vis)
                self._fx_rack_scroll = max(0, min(self._fx_rack_scroll, max_scroll))
                vis_start = self._fx_rack_scroll
                vis_end = min(len(mods), vis_start + max_vis)
                n_show = max(1, vis_end - vis_start)
                if len(mods) > max_vis:
                    pg_x = cx + cw - 536.0
                    nb.button("btn_fx_scroll_left", "◀", accent=C.from_hex(0x334155 if vis_start > 0 else 0x1E293B), rect=(pg_x, fx_y + 6.0, 24.0, 26.0))
                    sc.text(pg_x + 28.0, fx_y + 12.0, f"{vis_start + 1}-{vis_end}/{len(mods)}", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
                    nb.button("btn_fx_scroll_right", "▶", accent=C.from_hex(0x334155 if vis_end < len(mods) else 0x1E293B), rect=(pg_x + 76.0, fx_y + 6.0, 24.0, 26.0))
                card_w = max(172.0, min(230.0, (cw - 24.0 - (n_show - 1) * 14.0) / n_show))
                mx_c = cx + 12.0
                for slot_i, mi in enumerate(range(vis_start, vis_end)):
                    m = mods[mi]
                    mtype = str(m.get("type", "?")).lower()
                    enabled = bool(m.get("enabled", True))
                    is_wasm_fx = mtype == "wasm_fx"
                    wc_obj = wasm_fx_by_id.get(str(m.get("cartridge_id") or "")) if is_wasm_fx else None
                    card_fill = (0x1B1433 if is_wasm_fx else 0x132036) if enabled else 0x0B101D
                    card_bdr = (0xA855F7 if is_wasm_fx else 0x38BDF8) if enabled else 0x1E293B
                    sc.rounded_rect(
                        mx_c, card_y, card_w, card_h, corner_radius=6.0,
                        fill=C.from_hex(card_fill),
                        border_width=1.1,
                        border_color=C.from_hex(card_bdr),
                    )
                    hdr_txt = (f"⚡ {wc_obj.name}" if wc_obj is not None else "⚡ WASM FX") if is_wasm_fx else mtype.upper()
                    hdr_max_w = max(44.0, card_w - 130.0)
                    sc.text(
                        mx_c + 8.0, card_y + 7.0,
                        self._trunc(hdr_txt, hdr_max_w, 10.5, bold=True),
                        font_size=10.5, bold=True,
                        color=C.from_hex((0xE9D5FF if is_wasm_fx else 0xF8FAFC) if enabled else 0x64748B),
                    )
                    # Reorder (`<`/`>`), Bypass (`ON`/`BYP`), and Remove (`×`) buttons in card header
                    if mi > 0:
                        l_r = (mx_c + card_w - 122.0, card_y + 4.0, 22.0, 20.0)
                        nb.button(f"btn_fx_left_{mi}", "<", accent=C.from_hex(0x334155), rect=l_r)
                    if mi < len(mods) - 1:
                        r_r = (mx_c + card_w - 98.0, card_y + 4.0, 22.0, 20.0)
                        nb.button(f"btn_fx_right_{mi}", ">", accent=C.from_hex(0x334155), rect=r_r)
                    tog_r = (mx_c + card_w - 72.0, card_y + 4.0, 38.0, 20.0)
                    rm_r = (mx_c + card_w - 30.0, card_y + 4.0, 24.0, 20.0)
                    nb.button(f"btn_fx_tog_{mi}", "ON" if enabled else "BYP", accent=C.from_hex(0x16A34A if enabled else 0x475569), rect=tog_r)
                    nb.button(f"btn_fx_rm_{mi}", "×", accent=C.from_hex(0x64748B), rect=rm_r)

                    # Render ALL DSP parameters (up to 4 rows) with draggable GPU fill-bars + fine −/+ buttons (`SPEC-033`/`BUG-044`)
                    row_y = card_y + 28.0
                    bar_x = mx_c + 8.0
                    bar_w = max(72.0, card_w - 56.0)
                    bar_h = 17.0
                    if is_wasm_fx and wc_obj is not None:
                        w_bar_w = max(56.0, card_w - 76.0)
                        knobs_d = m.get("knobs") if isinstance(m.get("knobs"), Mapping) else {}
                        for pi, k_spec in enumerate(wc_obj.knobs[:4]):
                            staged_k = (fx_node.id, mi, f"knob.{k_spec.id}")
                            val = float(self._fx_pending_edits.get(staged_k, knobs_d.get(k_spec.id, k_spec.default)))
                            lo_v, hi_v = float(k_spec.min_val), float(k_spec.max_val)
                            frac = max(0.0, min(1.0, (val - lo_v) / max(1e-6, hi_v - lo_v)))
                            cc_k = f"{mi}:knob.{k_spec.id}"
                            cc_b = self._binding_for_target("fx_param", fx_node.id, cc_k)
                            cc_arm = self._is_midi_learn_armed_for("fx_param", fx_node.id, cc_k)
                            bdr_hex = 0xF59E0B if cc_arm else (0x38BDF8 if cc_b is not None else (0x4C1D95 if enabled else 0x1E293B))
                            sc.rounded_rect(
                                bar_x, row_y, w_bar_w, bar_h, corner_radius=4.0,
                                fill=C.from_hex(0x0B1020), border_width=1.2 if (cc_arm or cc_b is not None) else 1.0,
                                border_color=C.from_hex(bdr_hex),
                            )
                            if frac > 0.01:
                                sc.rounded_rect(
                                    bar_x + 1.0, row_y + 1.0, max(3.0, (w_bar_w - 2.0) * frac), bar_h - 2.0,
                                    corner_radius=3.0, fill=C(147, 51, 234, 150 if enabled else 50),
                                )
                            cc_tag = "◎…" if cc_arm else (cc_b.source_label(short=True) if cc_b is not None else "")
                            tag_w = (len(cc_tag) * 5.6 + 8.0) if cc_tag else 0.0
                            sc.text(
                                bar_x + 5.0, row_y + 3.0,
                                self._trunc(f"{k_spec.label} {val:g}", max(24.0, w_bar_w - 10.0 - tag_w), 9.5, mono=True),
                                font_size=9.5, mono=True, color=C.from_hex(0xF5F3FF if enabled else 0x64748B),
                            )
                            if cc_tag:
                                sc.rounded_rect(bar_x + w_bar_w - tag_w - 2.0, row_y + 2.0, tag_w, bar_h - 4.0, corner_radius=3.0, fill=C.from_hex(0xB45309 if cc_arm else 0x0284C7))
                                sc.text(bar_x + w_bar_w - tag_w + 2.0, row_y + 3.0, cc_tag, font_size=8.3, mono=True, bold=True, color=C.from_hex(0xF8FAFC))
                            self._fx_bar_meta[(mi, pi)] = (fx_node.id, f"knob.{k_spec.id}", lo_v, hi_v, float(k_spec.step), w_bar_w)
                            sc.hit_region(f"fx_bar:{mi}:{pi}", bar_x, row_y, w_bar_w, bar_h, capture_drag=True, cursor="ew-resize")
                            nb.button(f"btn_fx_dec_{mi}_{pi}", "−", accent=C.from_hex(0x3B2A54), rect=(mx_c + card_w - 62.0, row_y, 17.0, bar_h))
                            nb.button(f"btn_fx_inc_{mi}_{pi}", "+", accent=C.from_hex(0x3B2A54), rect=(mx_c + card_w - 43.0, row_y, 17.0, bar_h))
                            nb.button(f"btn_fx_auto_{mi}_{pi}", "∿", accent=C.from_hex(0x7C3AED), rect=(mx_c + card_w - 24.0, row_y, 18.0, bar_h))
                            row_y += 20.0
                        if wasm_fx_carts and row_y + 20.0 <= card_y + card_h - 2.0:
                            sw_opts = [(c.id, c.name[:14]) for c in wasm_fx_carts]
                            if wc_obj.presets:
                                half_l = max(72.0, (card_w - 20.0) * 0.54)
                                half_r = max(62.0, (card_w - 20.0) - half_l)
                                nb.dropdown(
                                    f"fx_wasm_cart_{mi}", "", sw_opts, value=wc_obj.id,
                                    rect=(mx_c + 8.0, card_y + card_h - 23.0, half_l, 19.0),
                                )
                                matched_fxp = ""
                                for fxp in wc_obj.presets:
                                    if fxp.knobs and all(abs(float(knobs_d.get(k, 0.0)) - float(v)) <= 0.02 for k, v in fxp.knobs.items()):
                                        matched_fxp = fxp.id
                                        break
                                fxp_opts = [("", "Preset")] + [(fxp.id, fxp.label[:12]) for fxp in wc_obj.presets]
                                nb.dropdown(
                                    f"fx_wasm_preset_{mi}", "", fxp_opts, value=matched_fxp,
                                    rect=(mx_c + 12.0 + half_l, card_y + card_h - 23.0, half_r, 19.0),
                                )
                            else:
                                nb.dropdown(
                                    f"fx_wasm_cart_{mi}", "", sw_opts, value=wc_obj.id,
                                    rect=(mx_c + 8.0, card_y + card_h - 23.0, card_w - 16.0, 19.0),
                                )
                    else:
                        specs = FX_MODULE_PARAMS.get(mtype) or []
                        for pi, (pkey, slbl, unit, step, lo, hi) in enumerate(specs[:4]):
                            staged_k = (fx_node.id, mi, pkey)
                            val = float(self._fx_pending_edits.get(staged_k, m.get(pkey, 0.0)))
                            lo_v, hi_v = float(lo), float(hi)
                            frac = max(0.0, min(1.0, (val - lo_v) / max(1e-6, hi_v - lo_v)))
                            cc_k = f"{mi}:{pkey}"
                            cc_b = self._binding_for_target("fx_param", fx_node.id, cc_k)
                            cc_arm = self._is_midi_learn_armed_for("fx_param", fx_node.id, cc_k)
                            bdr_hex = 0xF59E0B if cc_arm else (0x38BDF8 if cc_b is not None else (0x1E3A5F if enabled else 0x1E293B))
                            sc.rounded_rect(
                                bar_x, row_y, bar_w, bar_h, corner_radius=4.0,
                                fill=C.from_hex(0x0B1220), border_width=1.2 if (cc_arm or cc_b is not None) else 1.0,
                                border_color=C.from_hex(bdr_hex),
                            )
                            if frac > 0.01:
                                sc.rounded_rect(
                                    bar_x + 1.0, row_y + 1.0, max(3.0, (bar_w - 2.0) * frac), bar_h - 2.0,
                                    corner_radius=3.0, fill=C(14, 165, 233, 130 if enabled else 45),
                                )
                            cc_tag = "◎…" if cc_arm else (cc_b.source_label(short=True) if cc_b is not None else "")
                            tag_w = (len(cc_tag) * 5.6 + 8.0) if cc_tag else 0.0
                            sc.text(
                                bar_x + 5.0, row_y + 3.0,
                                self._trunc(f"{slbl} {val:g}{unit}", max(24.0, bar_w - 10.0 - tag_w), 9.5, mono=True),
                                font_size=9.5, mono=True, color=C.from_hex(0xF1F5F9 if enabled else 0x64748B),
                            )
                            if cc_tag:
                                sc.rounded_rect(bar_x + bar_w - tag_w - 2.0, row_y + 2.0, tag_w, bar_h - 4.0, corner_radius=3.0, fill=C.from_hex(0xB45309 if cc_arm else 0x0284C7))
                                sc.text(bar_x + bar_w - tag_w + 2.0, row_y + 3.0, cc_tag, font_size=8.3, mono=True, bold=True, color=C.from_hex(0xF8FAFC))
                            self._fx_bar_meta[(mi, pi)] = (fx_node.id, pkey, lo_v, hi_v, float(step), bar_w)
                            sc.hit_region(f"fx_bar:{mi}:{pi}", bar_x, row_y, bar_w, bar_h, capture_drag=True, cursor="ew-resize")
                            dec_r = (mx_c + card_w - 42.0, row_y, 17.0, bar_h)
                            inc_r = (mx_c + card_w - 23.0, row_y, 17.0, bar_h)
                            nb.button(f"btn_fx_dec_{mi}_{pi}", "−", accent=C.from_hex(0x334155), rect=dec_r)
                            nb.button(f"btn_fx_inc_{mi}_{pi}", "+", accent=C.from_hex(0x334155), rect=inc_r)
                            row_y += 21.0

                        if mtype == "comp" and row_y + 20.0 <= card_y + card_h - 2.0:
                            sc_key = str(m.get("sidechain_channel_key") or "").strip()
                            sc_id = str(m.get("sidechain_node_id") or "").strip()
                            sc_lbl = f"#{sc_key[:10]}" if sc_key else (_display_name(g.get(sc_id)).replace("Mix: ", "")[:10] if (sc_id and sc_id in g) else "None")
                            sc_acc = 0x0284C7 if sc_key else (0x7C3AED if sc_id else 0x1E293B)
                            sc_r = (mx_c + 8.0, card_y + card_h - 23.0, card_w - 16.0, 19.0)
                            nb.button(f"btn_fx_sc_{mi}", f"SC: {sc_lbl}", accent=C.from_hex(sc_acc), rect=sc_r)

                    if slot_i < n_show - 1:
                        sc.text(mx_c + card_w + 3.0, card_y + card_h * 0.45, "→", font_size=11.5, color=C.from_hex(0x475569))
                    mx_c += card_w + 16.0

    def _render_generic_node_editor(self, ctx: Any, vw: float, vh: float, node: Node) -> None:
        """Clean Revolver summary editor for `track` / `mix_board` / `mix_channel` / `fx_chain` / `curve`."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cx, cw = self._content_bounds(vw)
        px, py, pw, ph = cx, 84.0, cw, vh - 128.0
        sc.rounded_rect(
            px, py, pw, ph, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        sc.text(px + 18, py + 16, f"{node.kind.replace('_', ' ').title()} · {_display_name(node)}", font_size=15.0, bold=True, color=C.from_hex(0xF8FAFC))
        sc.text(
            px + 18, py + 44,
            f"ID: {node.id} · Hash: {node.content_hash[:12]} · {'mutable' if node.is_editable else 'derived'}",
            font_size=11.0, mono=True, color=C.from_hex(0x94A3B8),
        )
        menu_r = (px + 18.0, py + 76.0, 160.0, 28.0)
        nb.button("btn_insp_ctx_menu", "⋮ Node Actions Menu", accent=C.from_hex(0x818CF8), rect=menu_r)

        y = py + 122.0
        deps = list(g.upstream(node.id, recursive=False, include_structural=True))
        if deps:
            sc.text(px + 18, y, "Referenced Child / Upstream Nodes (click to focus):", font_size=11.5, bold=True, color=C.from_hex(0xCBD5E1))
            y += 24.0
            for uid in deps[:8]:
                if uid not in g:
                    continue
                un = g.get(uid)
                rr = (px + 18.0, y, min(520.0, pw - 36.0), 28.0)
                sc.rounded_rect(*rr, corner_radius=5, fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x334155))
                sc.text(px + 28, y + 7, f"{_display_name(un)} ({un.kind} · {un.id})", font_size=10.5, mono=True, color=C.from_hex(0xE2E8F0))
                sc.hit_region(f"crumb:{un.id}", *rr, capture_drag=False, cursor="pointer")
                y += 34.0
