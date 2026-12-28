"""Elektron-Style Step Sequencer UI & Live Audio Helper Mixin (`ui/gesso/step_elektron.py`, `WRK-072` / `SPEC-068`).

Renders the full Step Sequencer body with:
  - Per-row polymetric loop length pills (`5s`, `7s`, `12s`, `16`) + wrapped repeat ghost dots
  - Per-pad P-Lock (`P`) & hit probability (`50%`) badges + cyan selected step highlight
  - Compact bottom Elektron Step Lock Bar (Prob cycle + WASM Knob P-Lock selector/slider/clear)
"""
from __future__ import annotations

from core.step_seq import evaluate_step_sequencer_phrase, has_elektron_features, merge_knob_curves

from .shared import *  # noqa: F401,F403

_POLY_CYCLE: tuple[int | None, ...] = (None, 5, 7, 12, 16)
_PROB_CYCLE: tuple[float, ...] = (1.0, 0.75, 0.5, 0.25)


class GessoStepElektronMixin:
    def _audition_step_pitch(self, pitch: int, *, velocity: float = 0.88, duration_sec: float = 0.25) -> None:
        """Audition a Step Sequencer pad/lane via the real chambered WASM/Sampler instrument when warm, else instant guide synth (`BUG-083`)."""
        if self.audio is None:
            return
        p_int = max(0, min(127, int(pitch)))
        vel_f = max(0.2, min(1.2, float(velocity)))
        fx_spec = self._build_preview_fx_spec(include_pan_in_sig=True) if hasattr(self, "_build_preview_fx_spec") else None
        if hasattr(self, "_try_play_sampler_midi_note") and self._try_play_sampler_midi_note(p_int, vel_f, 0.0, fx_spec):
            return
        if hasattr(self, "_wasm_audition") and hasattr(self, "_effective_voice_payload_with_tuning"):
            v = self._active_voice()
            vp_eff = self._effective_voice_payload_with_tuning(v)
            if vp_eff is not None:
                hit = self._wasm_audition.get_note_sample(vp_eff, p_int, fx_spec=fx_spec)
                if hit is not None:
                    pcm, _is_perc = hit
                    self.audio.audition_sample(pcm, gain=vel_f, pitch=p_int)
                    return
        self.audio.audition_note(p_int, velocity=vel_f, duration_sec=duration_sec)

    def _eval_melody_elektron(self, phrase: Node, lead_b: float) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Evaluate Elektron polymeter/prob/P-Locks for live Phrase/Melody preview (`SPEC-068`)."""
        if not has_elektron_features(phrase.payload):
            return list(phrase.payload.get("notes") or []), {}
        wv_pair = self._active_wasm_voice()
        bk = self.controller.runner._resolve_wasm_base_knobs(wv_pair[0]) if wv_pair is not None else {}
        return evaluate_step_sequencer_phrase(
            phrase.payload, seed=int(self.seed_value), base_knobs=bk, lead_in_beats=lead_b
        )

    def _selected_step_note(self, phrase: Node | None) -> tuple[int, float, dict[str, Any] | None]:
        sel = getattr(self, "_step_selected_cell", None)
        if phrase is None or sel is None:
            return -1, -1.0, None
        p_sel, b_sel = int(sel[0]), float(sel[1])
        for nt in phrase.payload.get("notes") or ():
            if int(nt.get("pitch", -1)) == p_sel and abs(float(Decimal(str(nt.get("start_beat", 0)))) - b_sel) < 0.04:
                return p_sel, b_sel, dict(nt)
        return p_sel, b_sel, None

    def _wire_step_elektron_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_step_prob")
        def _on_step_prob(ctx: Any) -> None:
            phr = self._active_phrase()
            p_sel, b_sel, nt = self._selected_step_note(phr)
            if phr is None or not phr.is_editable or nt is None:
                return
            cur_p = float(Decimal(str(nt.get("prob", 1.0))))
            nxt_p = next((v for v in _PROB_CYCLE if v < cur_p - 1e-3), 1.0)
            self.run_command(format_command("step.set_prob", phr.id, pitch=p_sel, beat=b_sel, prob=nxt_p), ctx=ctx, toast=False)

        @nb.on_change("step_plock_knob_sel")
        def _on_step_plock_knob(ctx: Any) -> None:
            self._step_plock_knob_id = str(ctx.value("step_plock_knob_sel") or "").strip()
            self._render_studio(ctx)

        @nb.on_change("step_plock_val_sl")
        def _on_step_plock_val(ctx: Any) -> None:
            phr = self._active_phrase()
            p_sel, b_sel, nt = self._selected_step_note(phr)
            kid = str(getattr(self, "_step_plock_knob_id", "") or "").strip()
            if phr is None or not phr.is_editable or nt is None or not kid:
                return
            val = round(float(ctx.value("step_plock_val_sl")), 3)
            self.run_command(format_command("step.set_plock", phr.id, pitch=p_sel, beat=b_sel, knob=kid, value=val), ctx=ctx, toast=False)

        @nb.on_click("btn_step_plock_clear")
        def _on_step_plock_clear(ctx: Any) -> None:
            phr = self._active_phrase()
            p_sel, b_sel, nt = self._selected_step_note(phr)
            kid = str(getattr(self, "_step_plock_knob_id", "") or "").strip()
            if phr is None or not phr.is_editable or nt is None or not kid:
                return
            self.run_command(format_command("step.set_plock", phr.id, pitch=p_sel, beat=b_sel, knob=kid, value="clear"), ctx=ctx, toast=False)

    def _handle_step_elektron_pointer(self, rid: str, btn: str, ctx: Any) -> bool:
        if not rid.startswith("step_len:"):
            return False
        phr = self._active_phrase()
        voice = self._active_voice()
        lanes = self._step_sequencer_lanes(phr, voice)
        try:
            ridx = int(rid.split(":", 1)[1])
        except ValueError:
            return True
        if phr is None or not phr.is_editable or not (0 <= ridx < len(lanes)):
            return True
        pitch = int(lanes[ridx][0])
        if btn == "right":
            self.run_command(format_command("step.set_lane_len", phr.id, pitch=pitch, steps="off"), ctx=ctx, toast=False)
            return True
        ll = phr.payload.get("lane_lengths") or {}
        cur_v = int(ll[str(pitch)]) if str(pitch) in ll else None
        idx_c = _POLY_CYCLE.index(cur_v) if cur_v in _POLY_CYCLE else 0
        nxt_v = _POLY_CYCLE[(idx_c + 1) % len(_POLY_CYCLE)]
        self.run_command(
            format_command("step.set_lane_len", phr.id, pitch=pitch, steps=("off" if nxt_v is None else nxt_v)),
            ctx=ctx,
            toast=False,
        )
        return True

    def _render_step_sequencer_body(
        self,
        ctx: Any,
        px: float,
        py: float,
        pw: float,
        ph: float,
        phrase: Node | None,
        voice: Node | None,
        notes: list[dict[str, Any]],
        length_bars: float,
    ) -> None:
        """Render the Elektron-enhanced 16-step pad matrix over canonical `phrase` notes (`SPEC-022` + `SPEC-068`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color

        max_bars = max(1, int(math.ceil(length_bars)))
        self.step_bar_idx = max(0, min(max_bars - 1, self.step_bar_idx))
        eff_mode = self._resolve_step_lane_mode(phrase, voice)
        lanes = self._step_sequencer_lanes(phrase, voice)

        # Header controls for Steps view
        nb.segmented_tabs(
            "step_lane_tabs",
            [("kit", "Kit"), ("scale", "Scale")],
            value=eff_mode,
            rect=(px + pw - 318.0, py + 3.0, 96.0, 22.0),
        )
        if eff_mode == "scale":
            nb.button("btn_step_oct_down", "-8", accent=C.from_hex(0x475569), rect=(px + pw - 216.0, py + 3.0, 26.0, 22.0))
            nb.button("btn_step_oct_up", "+8", accent=C.from_hex(0x475569), rect=(px + pw - 186.0, py + 3.0, 26.0, 22.0))
        nb.button("btn_step_bar_prev", "<", accent=C.from_hex(0x334155), rect=(px + pw - 152.0, py + 3.0, 22.0, 22.0))
        sc.text(
            px + pw - 126.0, py + 8.0,
            f"B{self.step_bar_idx + 1}/{max_bars}",
            font_size=10.5, mono=True, bold=True, color=C.from_hex(0x38BDF8),
        )
        nb.button("btn_step_bar_next", ">", accent=C.from_hex(0x334155), rect=(px + pw - 86.0, py + 3.0, 22.0, 22.0))
        nb.button("btn_pr_bars_dec", "−b", accent=C.from_hex(0x334155), rect=(px + pw - 58.0, py + 3.0, 25.0, 22.0))
        nb.button("btn_pr_bars_inc", "+b", accent=C.from_hex(0x334155), rect=(px + pw - 30.0, py + 3.0, 25.0, 22.0))

        # Grid geometry (adaptive steps/bar from Phrase `time_sig` + bottom Elektron Step Lock Bar)
        ts = self._phrase_time_sig(phrase)
        bpb = beats_per_bar(ts)
        n_steps = steps_per_bar(ts)
        sub_steps = max(1, int(round(beat_subdivision(ts) / 0.25)))
        max_lbl_len = max((len(lbl) for _, lbl, _ in lanes), default=0)
        rail_w = 188.0 if (eff_mode == "kit" and max_lbl_len > 11) else 146.0
        col_hdr_h = 20.0
        hscroll_h = 16.0
        lock_bar_h = 34.0
        gx = px + rail_w
        gy = py + PR_HEADER_H + col_hdr_h
        gh = max(120.0, ph - PR_HEADER_H - col_hdr_h - hscroll_h - lock_bar_h - 8.0)
        n_rows = max(1, len(lanes))
        min_row_h = 36.0 if eff_mode == "scale" else 34.0
        vis_rows = min(n_rows, max(1, int(gh // min_row_h)))
        max_scroll = max(0, n_rows - vis_rows)
        need_vscroll = max_scroll > 0
        vscroll_w = 12.0 if need_vscroll else 0.0
        gw = max(160.0, pw - rail_w - (vscroll_w + 4.0 if need_vscroll else 0.0) - 8.0)

        # Initialize / clamp vertical row scroll cleanly per mode (`BUG-094` / `BUG-109`)
        prev_mode = getattr(self, "_step_vscroll_mode", None)
        if prev_mode != eff_mode or not hasattr(self, "_step_scroll_row"):
            self._step_vscroll_mode = eff_mode
            if eff_mode == "scale" and max_scroll > 0:
                try:
                    r_pc, _ = parse_key_signature(self._get_key())
                except Exception:
                    r_pc = 0
                target_top = 12 * (int(self.step_scale_octave) + 2) + r_pc
                init_row = min(range(n_rows), key=lambda i: abs(lanes[i][0] - target_top))
                self._step_scroll_row = max(0, min(max_scroll, init_row))
            else:
                # Kit mode: anchor bottom so Kick/Rim/Snare/Hats are immediately visible & scroll UP for High Toms/Cymbals
                self._step_scroll_row = max_scroll
        scroll_row = max(0, min(max_scroll, int(getattr(self, "_step_scroll_row", 0))))
        self._step_scroll_row = scroll_row
        self._step_vis_rows = vis_rows
        self._step_total_rows = n_rows
        self._step_max_scroll_row = max_scroll

        col_w = gw / float(n_steps)
        row_h = gh / float(max(1, vis_rows))
        self._step_grid_rect = (gx, gy, gw, gh)
        self._step_col_w = col_w
        self._step_row_h = row_h
        if eff_mode == "kit" and getattr(self, "_meter_thread", None) is not None and hasattr(self, "_maybe_prewarm_midi_voice"):
            self._maybe_prewarm_midi_voice()

        lane_lengths = dict((phrase.payload.get("lane_lengths") or {}) if phrase is not None else {})
        bar_start = self.step_bar_idx * bpb
        active_notes: dict[tuple[int, int], dict[str, Any]] = {}
        for nt in notes:
            st = float(nt.get("start_beat", 0.0))
            if bar_start - 0.04 <= st < bar_start + bpb - 0.04:
                s_idx = int(round((st - bar_start) / 0.25))
                if 0 <= s_idx < n_steps:
                    p_int = int(nt.get("pitch", 60))
                    prev = active_notes.get((p_int, s_idx))
                    if prev is None or int(nt.get("velocity", 104)) >= int(prev.get("velocity", 0)):
                        active_notes[(p_int, s_idx)] = nt

        # Precompute polymetric wrapped-repeat step locations for subtle ghost feedback
        poly_ghosts: set[tuple[int, int]] = set()
        for pk, lv in lane_lengths.items():
            p_i, l_i = int(pk), int(lv)
            seed_steps = {
                int(round(float(nt.get("start_beat", 0.0)) / 0.25))
                for nt in notes
                if int(nt.get("pitch", -1)) == p_i and 0.0 <= float(nt.get("start_beat", 0.0)) < l_i * 0.25 - 1e-4
            }
            for s_i in range(n_steps):
                abs_step = int(round(bar_start / 0.25)) + s_i
                if abs_step >= l_i and (abs_step % l_i) in seed_steps:
                    poly_ghosts.add((p_i, s_i))

        sel_cell = getattr(self, "_step_selected_cell", None)

        # Column header numbers
        sc.rounded_rect(px + 1, py + PR_HEADER_H, pw - 2, col_hdr_h, fill=C.from_hex(0x0D1526))
        sc.text(px + 10, py + PR_HEADER_H + 4, "KIT · LEN" if eff_mode == "kit" else f"SCALE ({self._get_key()})", font_size=9.5, mono=True, color=C.from_hex(0x64748B))
        for s_i in range(n_steps):
            cx_s = gx + s_i * col_w
            is_beat = (s_i % sub_steps == 0)
            lbl_s = str(s_i // sub_steps + 1) if is_beat else "·"
            sc.text(
                cx_s + col_w * 0.34, py + PR_HEADER_H + 4,
                lbl_s, font_size=10.0, mono=True, bold=is_beat,
                color=C.from_hex(0xE2E8F0 if is_beat else 0x475569),
            )

        # Rows & Elektron Step Pads (windowed by `_step_scroll_row`, `BUG-094`)
        for vis_i, (pitch, label, accent_hex) in enumerate(lanes[scroll_row : scroll_row + vis_rows]):
            r_idx = scroll_row + vis_i
            ry = gy + vis_i * row_h
            sc.rounded_rect(
                px + 4.0, ry + 2.0, rail_w - 8.0, max(12.0, row_h - 4.0), corner_radius=4.0,
                fill=C.from_hex(0x111B2E), border_width=1.0, border_color=C.from_hex(0x1E293B),
            )
            sc.rounded_rect(px + 6.0, ry + 5.0, 4.0, max(6.0, row_h - 10.0), corner_radius=2.0, fill=C.from_hex(accent_hex))
            lbl_fs = 9.5 if (max_lbl_len > 11 or row_h < 28.0) else 10.2
            sc.text(
                px + 14.0, ry + max(4.0, (row_h - (lbl_fs + 1.5)) * 0.5),
                self._trunc(label, rail_w - 66.0, lbl_fs),
                font_size=lbl_fs, bold=True, color=C.from_hex(0xE2E8F0),
            )
            sc.hit_region(f"step_row:{r_idx}", px + 4.0, ry + 2.0, rail_w - 58.0, max(12.0, row_h - 4.0), capture_wheel=True, cursor="pointer")

            # Polymetric length pill (`5s`, `7s`, or subtle `16`)
            poly_len = int(lane_lengths[str(pitch)]) if str(pitch) in lane_lengths else None
            len_x = px + rail_w - 52.0
            len_w = 28.0
            sc.rounded_rect(
                len_x, ry + 4.0, len_w, max(10.0, row_h - 8.0), corner_radius=3.5,
                fill=C(180, 83, 9, 175) if poly_len is not None else C.from_hex(0x0B1220),
                border_width=1.0,
                border_color=C.from_hex(0xF59E0B if poly_len is not None else 0x1E293B),
            )
            sc.text(
                len_x + 4.0, ry + max(4.0, (row_h - 11.0) * 0.5),
                f"{poly_len}s" if poly_len is not None else str(n_steps),
                font_size=8.8, mono=True, bold=(poly_len is not None),
                color=C.from_hex(0xFEF3C7 if poly_len is not None else 0x64748B),
            )
            sc.hit_region(f"step_len:{r_idx}", len_x, ry + 2.0, len_w, max(12.0, row_h - 4.0), capture_wheel=True, cursor="pointer")

            clr_x = px + rail_w - 22.0
            sc.text(clr_x + 4.0, ry + max(4.0, (row_h - 12.0) * 0.5), "×", font_size=10.5, mono=True, color=C.from_hex(0x64748B))
            sc.hit_region(f"step_clear:{r_idx}", clr_x, ry + 2.0, 18.0, max(12.0, row_h - 4.0), capture_wheel=True, cursor="pointer")

            for s_i in range(n_steps):
                sx = gx + s_i * col_w
                grp_alt = ((s_i // sub_steps) % 2 == 0)
                pad_x, pad_y = sx + 2.0, ry + 3.0
                pad_w, pad_h = max(8.0, col_w - 4.0), max(10.0, row_h - 6.0)
                nt_cell = active_notes.get((pitch, s_i))
                vel = int(nt_cell.get("velocity", 0)) if nt_cell is not None else 0
                beat_cell = round(bar_start + s_i * 0.25, 4)
                is_sel = sel_cell is not None and int(sel_cell[0]) == pitch and abs(float(sel_cell[1]) - beat_cell) < 0.04
                abs_step = int(round(bar_start / 0.25)) + s_i
                is_past_poly = poly_len is not None and abs_step >= poly_len
                is_poly_ghost = (pitch, s_i) in poly_ghosts

                if vel > 0 and not is_past_poly:
                    bdr_c = 0x38BDF8 if is_sel else (0xF8FAFC if vel > 115 else (accent_hex if vel < 80 else 0x0F172A))
                    bdr_w = 2.0 if is_sel else (1.6 if vel > 115 else 1.0)
                    if vel >= 80:
                        sc.rounded_rect(pad_x, pad_y, pad_w, pad_h, corner_radius=4.0, fill=C.from_hex(accent_hex), border_width=bdr_w, border_color=C.from_hex(bdr_c))
                        if vel > 115:
                            sc.text(pad_x + 3.0, pad_y + 2.0, "▲", font_size=8.5, color=C.from_hex(0x0B1220))
                    else:
                        sc.rounded_rect(pad_x, pad_y, pad_w, pad_h, corner_radius=4.0, fill=C.from_hex(0x162238 if grp_alt else 0x0F172A), border_width=bdr_w, border_color=C.from_hex(bdr_c))
                        gh_fill = max(4.0, pad_h * 0.45)
                        sc.rounded_rect(pad_x + 2.0, pad_y + pad_h - gh_fill - 1.0, max(4.0, pad_w - 4.0), gh_fill, corner_radius=2.5, fill=C.from_hex(accent_hex))

                    # Amber `P` badge for per-step P-Locks & compact `%` readout for `prob < 1.0`
                    has_pl = bool(nt_cell and nt_cell.get("p_locks"))
                    if has_pl:
                        sc.rounded_rect(pad_x + pad_w - 12.0, pad_y + 2.0, 10.0, 11.0, corner_radius=2.0, fill=C.from_hex(0xF59E0B))
                        sc.text(pad_x + pad_w - 10.0, pad_y + 2.5, "P", font_size=8.0, mono=True, bold=True, color=C.from_hex(0x0B1220))
                    prob_raw = nt_cell.get("prob") if nt_cell else None
                    if prob_raw is not None and float(Decimal(str(prob_raw))) < 0.999:
                        pct = int(round(float(Decimal(str(prob_raw))) * 100))
                        prob_y = (pad_y + max(2.0, pad_h - 12.0)) if vel >= 80 else (pad_y + 3.0)
                        sc.text(pad_x + 3.0, prob_y, f"{pct}%", font_size=8.0, mono=True, bold=True, color=C.from_hex(0x0B1220 if vel >= 80 else 0xFCD34D))
                else:
                    bg_hex = 0x090F1C if is_past_poly else (0x131E33 if grp_alt else 0x0E1627)
                    sc.rounded_rect(
                        pad_x, pad_y, pad_w, pad_h, corner_radius=4.0,
                        fill=C.from_hex(bg_hex),
                        border_width=1.4 if is_sel else 1.0,
                        border_color=C.from_hex(0x38BDF8 if is_sel else (0x0E7490 if is_poly_ghost else 0x1E293B)),
                    )
                    if is_poly_ghost:
                        sc.rounded_rect(
                            pad_x + pad_w * 0.35, pad_y + pad_h * 0.35,
                            max(4.0, pad_w * 0.30), max(4.0, pad_h * 0.30),
                            corner_radius=2.0, fill=C(56, 189, 248, 155),
                        )

        sc.hit_region("step_grid", gx, gy, gw, gh, capture_drag=False, capture_wheel=True, cursor="pointer")

        # Right-edge vertical scrollbar (`step_vscroll`, `BUG-094`) when lanes exceed viewport
        if need_vscroll:
            vs_x = gx + gw + 4.0
            self._step_vscroll_rect = (vs_x, gy, vscroll_w, gh)
            sc.rounded_rect(vs_x, gy, vscroll_w, gh, corner_radius=5.0, fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(0x1E293B))
            th_h = max(26.0, (gh - 4.0) * (float(vis_rows) / float(max(1, n_rows))))
            travel = max(0.0, (gh - 4.0) - th_h)
            th_y = gy + 2.0 + (float(scroll_row) / float(max(1, max_scroll))) * travel
            sc.rounded_rect(vs_x + 1.5, th_y, max(6.0, vscroll_w - 3.0), th_h, corner_radius=4.0, fill=C.from_hex(0x38BDF8))
            sc.hit_region("step_vscroll", vs_x - 2.0, gy, vscroll_w + 4.0, gh, capture_drag=True, capture_wheel=True, cursor="pointer")
        else:
            self._step_vscroll_rect = None

        # Whole-bar horizontal scrollbar strip (`step_hscroll`) — click, drag, or wheel-scroll locked to whole bars!
        hs_y = gy + gh + 3.0
        hs_h = 12.0
        self._step_hscroll_rect = (gx, hs_y, gw, hs_h)
        sc.text(px + 10.0, hs_y + 1.0, f"BAR {self.step_bar_idx + 1}/{max_bars}", font_size=8.6, mono=True, bold=True, color=C.from_hex(0x64748B))
        sc.rounded_rect(gx, hs_y, gw, hs_h, corner_radius=5.0, fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(0x1E293B))
        bar_seg_w = gw / float(max_bars)
        thumb_w = max(24.0, bar_seg_w)
        thumb_x = gx + min(max(0.0, gw - thumb_w), self.step_bar_idx * bar_seg_w)
        sc.rounded_rect(thumb_x + 1.0, hs_y + 1.5, max(8.0, thumb_w - 2.0), hs_h - 3.0, corner_radius=4.0, fill=C.from_hex(0x0284C7))
        if max_bars <= 32:
            for bi in range(1, max_bars):
                sc.rounded_rect(gx + bi * bar_seg_w, hs_y + 1.0, 1.0, hs_h - 2.0, fill=C.from_hex(0x1E293B))
            if bar_seg_w >= 26.0:
                for bi in range(max_bars):
                    is_cur_b = (bi == self.step_bar_idx)
                    sc.text(
                        gx + bi * bar_seg_w + 5.0, hs_y + 1.5, f"B{bi + 1}",
                        font_size=8.2, mono=True, bold=is_cur_b,
                        color=C.from_hex(0xF8FAFC if is_cur_b else 0x64748B),
                    )
        sc.hit_region("step_hscroll", gx, hs_y - 2.0, gw, hs_h + 4.0, capture_drag=True, capture_wheel=True, cursor="pointer")

        # Compact bottom Elektron Step Lock Bar (`34 px`)
        by = hs_y + hs_h + 3.0
        sc.rounded_rect(px + 4.0, by, pw - 8.0, lock_bar_h - 2.0, corner_radius=5.0, fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(0x1E293B))
        p_sel, b_sel, sel_nt = self._selected_step_note(phrase)
        if sel_nt is None:
            sc.rounded_rect(px + 10.0, by + 6.0, 66.0, 20.0, corner_radius=4.0, fill=C(120, 53, 15, 190), border_width=1.0, border_color=C.from_hex(0xF59E0B))
            sc.text(px + 15.0, by + 9.5, "ELEKTRON", font_size=8.6, mono=True, bold=True, color=C.from_hex(0xFDE68A))
            sc.text(
                px + 82.0, by + 9.0,
                self._trunc(
                    "Shift+Click pad -> Prob % & WASM P-Locks · Left pill (16) -> Polymetric lane · Click pad -> Vel",
                    max(120.0, pw - 96.0), 9.4, mono=True,
                ),
                font_size=9.4, mono=True, color=C.from_hex(0xCBD5E1),
            )
            return

        step_num = int(round(b_sel / 0.25)) + 1
        bx = px + 10.0
        sc.text(bx, by + 9.0, f"Step #{step_num} · p{p_sel}", font_size=9.8, mono=True, bold=True, color=C.from_hex(0x38BDF8))
        bx += 96.0
        cur_prob = int(round(float(Decimal(str(sel_nt.get("prob", 1.0)))) * 100))
        nb.button("btn_step_prob", f"Prob {cur_prob}%", accent=C.from_hex(0xD97706 if cur_prob < 100 else 0x334155), rect=(bx, by + 4.0, 82.0, 24.0))
        bx += 88.0

        wv_pair = self._active_wasm_voice()
        if wv_pair is not None and wv_pair[1].knobs:
            _wv, cart = wv_pair
            k_opts = [(k.id, k.label[:14]) for k in cart.knobs]
            cur_kid = str(getattr(self, "_step_plock_knob_id", "") or "")
            if not any(k == cur_kid for k, _ in k_opts):
                cur_kid = k_opts[0][0]
                self._step_plock_knob_id = cur_kid
            kdef = next((k for k in cart.knobs if k.id == cur_kid), cart.knobs[0])
            nb.dropdown("step_plock_knob_sel", "", k_opts, value=cur_kid, rect=(bx, by + 4.0, 114.0, 24.0))
            bx += 120.0
            pl_dict = sel_nt.get("p_locks") or {}
            is_locked = cur_kid in pl_dict
            base_knobs = dict(cart.default_knob_values())
            raw_vk = (_wv.payload.get("default_params") or {}).get("knobs")
            if isinstance(raw_vk, Mapping):
                for _kk, _vv in raw_vk.items():
                    try:
                        base_knobs[str(_kk)] = float(_vv)
                    except (TypeError, ValueError):
                        pass
            k_val = float(Decimal(str(pl_dict[cur_kid]))) if is_locked else float(base_knobs.get(cur_kid, kdef.default))
            sl_w = min(155.0, max(85.0, pw - (bx - px) - 110.0))
            nb.slider("step_plock_val_sl", f"{'★ ' if is_locked else ''}{cur_kid}", float(kdef.min_val), float(kdef.max_val), value=k_val, rect=(bx, by + 1.0, sl_w, 30.0))
            bx += sl_w + 6.0
            if is_locked:
                nb.button("btn_step_plock_clear", "× Lock", accent=C.from_hex(0x991B1B), rect=(bx, by + 4.0, 56.0, 24.0))
                bx += 62.0
        pl_summary = ", ".join(f"{k}={float(Decimal(str(v))):.2g}" for k, v in (sel_nt.get("p_locks") or {}).items())
        if pl_summary and bx + 48.0 < px + pw - 8.0:
            sc.text(bx, by + 9.0, self._trunc(f"Locks: {pl_summary}", px + pw - bx - 10.0, 9.2, mono=True), font_size=9.2, mono=True, color=C.from_hex(0xFCD34D))

    def _step_hscroll_from_local_x(self, lx: float, phrase: Node | None) -> bool:
        """Map local X click/drag on `step_hscroll` to a whole bar index (`0 .. max_bars - 1`)."""
        hs = getattr(self, "_step_hscroll_rect", None)
        if not hs:
            return False
        gw = max(1.0, float(hs[2]))
        max_bars = max(1, int(math.ceil(float(phrase.payload.get("length_bars", 4.0))))) if phrase else 4
        new_idx = max(0, min(max_bars - 1, int((max(0.0, min(gw - 1e-4, lx)) / gw) * max_bars)))
        if new_idx != self.step_bar_idx:
            self.step_bar_idx = new_idx
            return True
        return False

    def _step_vscroll_from_local_y(self, ly: float) -> bool:
        """Map local Y click/drag on `step_vscroll` to `_step_scroll_row` (`BUG-094`)."""
        vs = getattr(self, "_step_vscroll_rect", None)
        max_sc = int(getattr(self, "_step_max_scroll_row", 0))
        if not vs or max_sc <= 0:
            return False
        gh = max(1.0, float(vs[3]))
        vis_r = max(1, int(getattr(self, "_step_vis_rows", 8)))
        tot_r = max(vis_r, int(getattr(self, "_step_total_rows", vis_r)))
        th_h = max(26.0, (gh - 4.0) * (float(vis_r) / float(tot_r)))
        travel = max(1.0, (gh - 4.0) - th_h)
        frac = max(0.0, min(1.0, (ly - 2.0 - th_h * 0.5) / travel))
        new_row = max(0, min(max_sc, int(round(frac * max_sc))))
        if new_row != int(getattr(self, "_step_scroll_row", 0)):
            self._step_scroll_row = new_row
            return True
        return False

    def _step_scroll_rows_by(self, delta_rows: int) -> bool:
        """Scroll Step Sequencer vertically by `delta_rows` (`+` down, `-` up, `BUG-094`)."""
        max_sc = int(getattr(self, "_step_max_scroll_row", 0))
        if max_sc <= 0 or delta_rows == 0:
            return False
        cur = int(getattr(self, "_step_scroll_row", 0))
        nxt = max(0, min(max_sc, cur + int(delta_rows)))
        if nxt != cur:
            self._step_scroll_row = nxt
            return True
        return False

    def _step_shift_scale_octave(self, delta_oct: int) -> None:
        """Shift Scale-mode octave (`-8`/`+8`) and smoothly jump `_step_scroll_row` by 1 octave (`BUG-094`)."""
        self.step_scale_octave = max(2, min(6, int(self.step_scale_octave) + int(delta_oct)))
        # Moving up 1 octave = scrolling UP (decreasing row index by 7 scale degrees)
        self._step_scroll_rows_by(-7 * int(delta_oct))
