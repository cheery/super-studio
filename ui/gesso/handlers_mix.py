"""Widget event handlers for Track, Curve, Mixer, FX Rack, Inspector, Context Menu, and File Drop."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


class GessoMixHandlersMixin:
    def _hook_mixer_monitor(self, *, mono: str | None = None, laptop: str | None = None) -> dict[str, bool]:
        if mono == "toggle":
            self._mon_mono = not self._mon_mono
        elif mono == "on":
            self._mon_mono = True
        elif mono == "off":
            self._mon_mono = False
        if laptop == "toggle":
            self._mon_laptop = not self._mon_laptop
        elif laptop == "on":
            self._mon_laptop = True
        elif laptop == "off":
            self._mon_laptop = False
        if self.audio is not None:
            self.audio.set_monitor_mode(mono=self._mon_mono, laptop=self._mon_laptop)
        return {"mono": self._mon_mono, "laptop": self._mon_laptop}

    def _fx_chain_usage_counts(self) -> dict[str, int]:
        """Count how many `mix_channel` / `mix_board` nodes reference each `fx_chain` ID (`SPEC-077`)."""
        g = self.controller.graph
        counts: dict[str, int] = {}
        for kind in ("mix_channel", "mix_board"):
            for nd in g.nodes(kind=kind):
                fid = str(nd.payload.get("fx_chain_node_id") or "").strip()
                if fid:
                    counts[fid] = counts.get(fid, 0) + 1
        return counts

    def _render_fx_chain_header_bar(
        self,
        sc: Any,
        nb: Any,
        C: Any,
        owner_node: Node,
        fx_node: Node | None,
        cx: float,
        cw: float,
        fx_y: float,
    ) -> None:
        """Render Mixer FX Rack title + Shared `Chain:` dropdown + amber `×N` badge + `Fork` button (`SPEC-077`)."""
        g = self.controller.graph
        o_disp = _display_name(owner_node).replace("Mix: ", "")
        title_txt = self._trunc(f"FX · {o_disp}", 146.0, 11.5, bold=True)
        sc.text(cx + 10.0, fx_y + 11.0, title_txt, font_size=11.5, bold=True, color=C.from_hex(0x38BDF8))
        if fx_node is not None:
            sc.hit_region(f"node:{fx_node.id}", cx + 8.0, fx_y + 4.0, 148.0, 28.0, capture_drag=False, cursor="pointer")

        usage = self._fx_chain_usage_counts()
        all_fx = g.nodes(kind="fx_chain")
        fx_opts: list[tuple[str, str]] = []
        for fn in all_fx:
            cnt = usage.get(fn.id, 0)
            lbl = _display_name(fn)[:16]
            if cnt >= 2:
                lbl = f"{lbl[:12]} (×{cnt})"
            fx_opts.append((fn.id, lbl))
        if not fx_opts:
            fx_opts = [("", "— None —")]

        cur_fid = fx_node.id if fx_node is not None else fx_opts[0][0]
        sel_x = cx + 162.0
        sel_w = 166.0
        nb.dropdown("fx_chain_sel", "Chain", fx_opts, value=cur_fid, rect=(sel_x, fx_y + 6.0, sel_w, 26.0))

        cur_use = usage.get(fx_node.id, 0) if fx_node is not None else 0
        next_x = sel_x + sel_w + 6.0
        if cur_use >= 2:
            sc.rounded_rect(
                next_x, fx_y + 8.0, 52.0, 22.0, corner_radius=5.0,
                fill=C.from_hex(0x451A03), border_width=1.0, border_color=C.from_hex(0xF59E0B),
            )
            sc.text(next_x + 7.0, fx_y + 13.0, f"⇄ ×{cur_use}", font_size=9.5, mono=True, bold=True, color=C.from_hex(0xFCD34D))
            next_x += 56.0
        fork_lbl = "Fork" if fx_node is not None else "+ New"
        fork_acc = 0x0F766E if cur_use >= 2 else 0x334155
        nb.button("btn_fx_fork", fork_lbl, accent=C.from_hex(fork_acc), rect=(next_x, fx_y + 6.0, 48.0, 26.0))

    def _wire_mix_handlers(self, nb: Any) -> None:
        # --- Track Arrangement Timeline Handlers (`SPEC-017`) ---

        @nb.on_change("track_sel")
        def _on_track_sel(ctx: Any) -> None:
            tid = str(ctx.value("track_sel"))
            if tid in self.controller.graph:
                self._tr_selected_clip_id = None
                self.run_command(format_command("view.focus", tid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("track_rename")
        def _on_track_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            tr = self._active_track()
            if tr is not None:
                self.run_command(format_command("node.rename", tr.id, str(ev.get("value", "")).strip()), ctx=ctx)

        @nb.on_click("btn_new_track")
        def _on_new_track(ctx: Any) -> None:
            n = len(self._tracks()) + 1
            res = self.run_command(format_command("track.create", name=f"Arrangement {n}", bars=8), ctx=ctx)
            if res.ok and res.data.get("node"):
                self.run_command(format_command("view.focus", str(res.data["node"]["id"]), open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_add_lane")
        def _on_tr_add_lane(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and tr.is_editable:
                n = len(tr.payload.get("lanes") or []) + 1
                self.run_command(format_command("track.add_lane", tr.id, label=f"Lane {n}", channel="piano"), ctx=ctx)

        @nb.on_change("tr_lane_label_in")
        def _on_tr_lane_label(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            val = str(ev.get("value", "")).strip()
            if tr is not None and tr.is_editable and lid and val:
                self.run_command(format_command("track.update_lane", tr.id, lane_id=lid, label=val), ctx=ctx)

        @nb.on_change("tr_lane_ch_in")
        def _on_tr_lane_ch(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            val = str(ev.get("value", "")).strip()
            if tr is not None and tr.is_editable and lid and val:
                self.run_command(format_command("track.update_lane", tr.id, lane_id=lid, channel=val), ctx=ctx)

        @nb.on_click("btn_tr_lane_up")
        def _on_tr_lane_up(ctx: Any) -> None:
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            if tr is not None and tr.is_editable and lid:
                self.run_command(format_command("track.move_lane", tr.id, lane_id=lid, dir="up"), ctx=ctx, toast=False)

        @nb.on_change("tr_marker_label_in")
        def _on_tr_marker_label(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            tr = self._active_track()
            mb = self._tr_selected_marker_beat
            val = str(ev.get("value", "")).strip()
            if tr is None or not tr.is_editable or mb is None or not val:
                return
            cur_mk = next((m for m in (tr.payload.get("markers") or ()) if abs(float(m.get("beat", -999)) - mb) <= 0.05), None)
            col = str(cur_mk.get("color") or "").strip() if cur_mk else ""
            self.run_command(
                format_command("track.add_marker", tr.id, beat=round(mb, 4), label=val, color=col or None),
                ctx=ctx,
            )

        @nb.on_change("tr_marker_color_sel")
        def _on_tr_marker_color(ctx: Any) -> None:
            tr = self._active_track()
            mb = self._tr_selected_marker_beat
            col = str(ctx.value("tr_marker_color_sel") or "").strip()
            if tr is None or not tr.is_editable or mb is None or not col:
                return
            cur_mk = next((m for m in (tr.payload.get("markers") or ()) if abs(float(m.get("beat", -999)) - mb) <= 0.05), None)
            if cur_mk is None:
                return
            self.run_command(
                format_command("track.add_marker", tr.id, beat=round(mb, 4), label=str(cur_mk.get("label", "Section")), color=col),
                ctx=ctx,
                toast=False,
            )

        @nb.on_click("btn_tr_marker_del")
        def _on_tr_marker_del(ctx: Any) -> None:
            tr = self._active_track()
            mb = self._tr_selected_marker_beat
            if tr is not None and tr.is_editable and mb is not None:
                self.run_command(format_command("track.remove_marker", tr.id, beat=round(mb, 4)), ctx=ctx)
                self._tr_selected_marker_beat = None

        @nb.on_click("btn_tr_marker_done")
        def _on_tr_marker_done(ctx: Any) -> None:
            self._tr_selected_marker_beat = None
            self._render_studio(ctx)

        @nb.on_click("btn_tr_marker_loop")
        def _on_tr_marker_loop(ctx: Any) -> None:
            tr = self._active_track()
            mb = self._tr_selected_marker_beat
            if tr is None or mb is None:
                return
            markers = sorted(list(tr.payload.get("markers") or ()), key=lambda m: float(m.get("beat", 0.0)))
            next_b = self._tr_total_beats(tr)
            for mk in markers:
                kb = float(mk.get("beat", 0.0))
                if kb > mb + 0.05:
                    next_b = kb
                    break
            if next_b > mb + 0.25:
                self.run_command(format_command("view.loop", round(mb, 4), round(next_b, 4)), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_loop_toggle")
        def _on_tr_loop_toggle(ctx: Any) -> None:
            self.run_command("view.loop toggle", ctx=ctx, toast=False)

        @nb.on_click("btn_tr_loop_clear")
        def _on_tr_loop_clear(ctx: Any) -> None:
            self.run_command("view.loop off", ctx=ctx, toast=False)

        def _resolve_tr_shift_beats(tr: Node) -> float:
            bpb = max(0.25, beats_per_bar(str(tr.payload.get("time_sig") or "4/4")))
            step_k = str(getattr(self, "_tr_shift_step", "4bar") or "4bar").strip().lower()
            if step_k == "1bt":
                return 1.0
            if step_k == "2bt":
                return 2.0
            if step_k == "1bar":
                return bpb
            if step_k == "2bar":
                return 2.0 * bpb
            if step_k == "8bar":
                return 8.0 * bpb
            return 4.0 * bpb

        @nb.on_change("tr_shift_step_sel")
        def _on_tr_shift_step(ctx: Any) -> None:
            v_step = str(ctx.value("tr_shift_step_sel") or "4bar").strip().lower()
            if v_step in ("1bt", "2bt", "1bar", "2bar", "4bar", "8bar"):
                self._tr_shift_step = v_step

        @nb.on_click("btn_tr_ins_intro")
        def _on_tr_ins_intro(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and tr.is_editable:
                db = _resolve_tr_shift_beats(tr)
                self.run_command(format_command("track.shift_time", tr.id, beats=db, at_beat=0), ctx=ctx)

        @nb.on_click("btn_tr_ins_cur")
        def _on_tr_ins_cur(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and tr.is_editable:
                db = _resolve_tr_shift_beats(tr)
                cur_b = float(getattr(self, "_tr_cursor_beat", None) if getattr(self, "_tr_cursor_beat", None) is not None else self.playhead_beat)
                self.run_command(format_command("track.shift_time", tr.id, beats=db, at_beat=max(0.0, cur_b)), ctx=ctx)

        @nb.on_click("btn_tr_pull_cur")
        def _on_tr_pull_cur(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and tr.is_editable:
                db = _resolve_tr_shift_beats(tr)
                cur_b = float(getattr(self, "_tr_cursor_beat", None) if getattr(self, "_tr_cursor_beat", None) is not None else self.playhead_beat)
                at_b = max(0.0, cur_b)
                res = self.run_command(format_command("track.shift_time", tr.id, beats=-db, at_beat=at_b), ctx=ctx)
                if res.ok and at_b >= db - 1e-4:
                    # Keep cursor tracking pulled region smoothly when pulling in Mode B
                    tr_after = self._active_track()
                    if tr_after is not None:
                        moved_to = max(0.0, at_b - db)
                        has_item_at_cur = any(abs(float(Decimal(str(c.get("start_beat", 0)))) - moved_to) < 1e-3 for c in (tr_after.payload.get("clips") or ()))
                        if has_item_at_cur:
                            self._set_track_cursor_beat(moved_to)

        @nb.on_click("btn_tr_lane_down")
        def _on_tr_lane_down(ctx: Any) -> None:
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            if tr is not None and tr.is_editable and lid:
                self.run_command(format_command("track.move_lane", tr.id, lane_id=lid, dir="down"), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_lane_del")
        def _on_tr_lane_del(ctx: Any) -> None:
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            if tr is not None and tr.is_editable and lid:
                res = self.run_command(format_command("track.delete_lane", tr.id, lane_id=lid, reassign=True), ctx=ctx)
                if res.ok and res.data.get("fallback_lane_id"):
                    self._tr_selected_lane_id = str(res.data["fallback_lane_id"])

        @nb.on_change("tr_auto_preset_sel")
        def _on_tr_auto_preset_sel(ctx: Any) -> None:
            val = str(ctx.value("tr_auto_preset_sel") or "").strip()
            if val:
                self._tr_auto_preset = val

        @nb.on_click("btn_tr_add_auto")
        def _on_tr_add_auto(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not tr.is_editable:
                return
            lanes = list(tr.payload.get("lanes") or [])
            lane_obj = next((ln for ln in lanes if ln.get("lane_id") == self._tr_selected_lane_id), None)
            if lane_obj is None and lanes:
                lane_obj = lanes[-1]
            ch = str(lane_obj.get("default_channel", "master")) if lane_obj else "master"
            lid = str(lane_obj.get("lane_id", "lane_auto")) if lane_obj else "lane_auto"
            targets = self._collect_track_auto_targets(tr, ch)
            sel_k = str(self._tr_auto_preset or "preset:fade_in")
            if sel_k in AUTOMATION_PRESETS:
                sel_k = f"preset:{sel_k}"
            tgt = next((t for t in targets if t["key"] == sel_k), targets[0])
            self._add_track_auto_from_target(tr, tgt, lane_id=lid, dur=4.0, ctx=ctx)

        self._wire_auto_tool_handlers(nb)
        self._wire_track_bulk_handlers(nb)

        @nb.on_click("btn_tr_edit_curve")
        def _on_tr_edit_curve(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not self._tr_selected_auto_id:
                return
            au = next((a for a in (tr.payload.get("automations") or ()) if a.get("auto_id") == self._tr_selected_auto_id), None)
            if au and au.get("curve_node_id") and str(au["curve_node_id"]) in self.controller.graph:
                self._curve_selected_pt = 0
                self.run_command(format_command("view.focus", str(au["curve_node_id"]), open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_auto_lfo")
        def _on_tr_auto_lfo(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not self._tr_selected_auto_id:
                return
            au = next((a for a in (tr.payload.get("automations") or ()) if a.get("auto_id") == self._tr_selected_auto_id), None)
            if au and au.get("curve_node_id") and str(au["curve_node_id"]) in self.controller.graph:
                cid = str(au["curve_node_id"])
                self._cv_lfo_sync_cid = ""
                self._curve_selected_pt = 0
                self.run_command(format_command("view.focus", cid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_copy")
        def _on_tr_copy(ctx: Any) -> None:
            self._track_copy_selected(ctx)

        @nb.on_click("btn_tr_paste")
        def _on_tr_paste(ctx: Any) -> None:
            self._track_paste_clipboard(ctx)

        @nb.on_click("btn_tr_dup")
        def _on_tr_dup(ctx: Any) -> None:
            self._track_duplicate_selected(ctx)

        # --- Interactive GPU `curve` Kind Editor Handlers (`SPEC-028`) ---

        @nb.on_change("curve_rename")
        def _on_curve_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            focal = self._focal_node()
            val = str(ev.get("value", "")).strip()
            if focal is not None and focal.kind == "curve" and val:
                self.run_command(format_command("node.rename", focal.id, val), ctx=ctx)

        def _make_cv_preset(pk: str) -> Any:
            def _h(ctx: Any) -> None:
                focal = self._focal_node()
                if focal is not None and focal.kind == "curve" and focal.is_editable:
                    self._curve_selected_pt = 0
                    self.run_command(format_command("curve.apply_preset", focal.id, preset=pk), ctx=ctx)
            return _h

        for _cpk in (*AUTOMATION_PRESETS, "flat"):
            nb.on_click(f"btn_cv_pre_{_cpk}")(_make_cv_preset(_cpk))

        # --- Universal Tempo-Synced `∿ LFO` Strip Handlers (`SPEC-108` / `WRK-125`) ---

        @nb.on_change("cv_lfo_shape")
        def _on_cv_lfo_shape(ctx: Any) -> None:
            val = str(ctx.value("cv_lfo_shape") or "pulse").strip().lower()
            if val:
                self._cv_lfo_shape = val

        @nb.on_change("cv_lfo_rate")
        def _on_cv_lfo_rate(ctx: Any) -> None:
            val = str(ctx.value("cv_lfo_rate") or "1/16").strip().lower()
            if val:
                self._cv_lfo_rate = val

        @nb.on_change("cv_lfo_env")
        def _on_cv_lfo_env(ctx: Any) -> None:
            val = str(ctx.value("cv_lfo_env") or "flat").strip().lower()
            if val:
                self._cv_lfo_env = val

        @nb.on_change("cv_lfo_lo")
        def _on_cv_lfo_lo(_ctx: Any, ev: dict[str, Any]) -> None:
            self._cv_lfo_lo = str(ev.get("value", "")).strip()

        @nb.on_change("cv_lfo_hi")
        def _on_cv_lfo_hi(_ctx: Any, ev: dict[str, Any]) -> None:
            self._cv_lfo_hi = str(ev.get("value", "")).strip()

        @nb.on_click("btn_cv_lfo_smooth")
        def _on_cv_lfo_smooth(_ctx: Any) -> None:
            cur = float(self._cv_lfo_smooth_ms)
            self._cv_lfo_smooth_ms = 12.0 if (0.5 <= cur < 8.0) else (0.0 if cur >= 8.0 else 4.0)

        @nb.on_click("btn_cv_lfo_apply")
        def _on_cv_lfo_apply(ctx: Any) -> None:
            focal = self._focal_node()
            if focal is None or focal.kind != "curve" or not focal.is_editable:
                return
            kw_lfo: dict[str, Any] = {
                "shape": self._cv_lfo_shape,
                "rate": self._cv_lfo_rate,
                "env": self._cv_lfo_env,
                "smooth_ms": self._cv_lfo_smooth_ms,
            }
            try:
                if str(self._cv_lfo_lo).strip():
                    kw_lfo["lo"] = float(self._cv_lfo_lo)
                if str(self._cv_lfo_hi).strip():
                    kw_lfo["hi"] = float(self._cv_lfo_hi)
            except ValueError:
                ctx.toast("LFO Lo / Hi must be numbers")
                return
            self._curve_selected_pt = 0
            self.run_command(format_command("curve.apply_lfo", focal.id, **kw_lfo), ctx=ctx)

        @nb.on_click("btn_cv_tog_interp")
        def _on_cv_tog_interp(ctx: Any) -> None:
            focal = self._focal_node()
            if focal is not None and focal.kind == "curve" and focal.is_editable and self._curve_selected_pt is not None:
                self.run_command(format_command("curve.toggle_interp", focal.id, idx=self._curve_selected_pt), ctx=ctx)

        @nb.on_click("btn_cv_del_pt")
        def _on_cv_del_pt(ctx: Any) -> None:
            focal = self._focal_node()
            if focal is not None and focal.kind == "curve" and focal.is_editable and self._curve_selected_pt is not None:
                idx = self._curve_selected_pt
                res = self.run_command(format_command("curve.delete_point", focal.id, idx=idx), ctx=ctx)
                if res.ok:
                    pts = focal.payload.get("points") or []
                    self._curve_selected_pt = max(0, min(idx - 1, len(pts) - 2)) if len(pts) > 1 else None

        @nb.on_click("btn_cv_back_track")
        def _on_cv_back_track(ctx: Any) -> None:
            focal = self._focal_node()
            if focal is not None and focal.kind == "curve":
                parent_phrase, _ = self._curve_parent_phrase(focal)
                if parent_phrase is not None:
                    self.run_command(format_command("view.focus", parent_phrase.id, open_editor=True), ctx=ctx, toast=False)
                    return
            tr = self._active_track()
            if tr is not None:
                self.run_command(format_command("view.focus", tr.id, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_cv_zoom_out")
        def _on_cv_zoom_out(_ctx: Any) -> None:
            focal = self._focal_node()
            if focal is not None and focal.kind == "curve":
                self._curve_zoom(focal, 0.78)

        @nb.on_click("btn_cv_zoom_fit")
        def _on_cv_zoom_fit(_ctx: Any) -> None:
            focal = self._focal_node()
            if focal is not None and focal.kind == "curve":
                self._curve_zoom(focal, None)

        @nb.on_click("btn_cv_zoom_in")
        def _on_cv_zoom_in(_ctx: Any) -> None:
            focal = self._focal_node()
            if focal is not None and focal.kind == "curve":
                self._curve_zoom(focal, 1.28)

        @nb.on_click("btn_tr_render")
        def _on_tr_render(ctx: Any) -> None:
            tr = self._active_track()
            bd = self._active_mix_board()
            if tr is not None:
                self.run_command(
                    format_command("track.render", tr.id, mixer=bd.id if bd else None, **{"async": True}),
                    ctx=ctx,
                )

        @nb.on_click("btn_tr_zoom_out")
        def _on_tr_zoom_out(_ctx: Any) -> None:
            self.tr_px_per_beat = max(TR_ZOOM_MIN, round(self.tr_px_per_beat * 0.8))
            self._set_tr_left_beat(self.tr_left_beat)

        @nb.on_click("btn_tr_zoom_in")
        def _on_tr_zoom_in(_ctx: Any) -> None:
            self.tr_px_per_beat = min(TR_ZOOM_MAX, round(self.tr_px_per_beat * 1.25))
            self._set_tr_left_beat(self.tr_left_beat)

        @nb.on_click("btn_tr_bars_dec")
        def _on_tr_bars_dec(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and tr.is_editable:
                cur = int(round(float(tr.payload.get("length_bars", 8))))
                self.run_command(format_command("track.set_bars", tr.id, max(1, cur - 4)), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_bars_inc")
        def _on_tr_bars_inc(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and tr.is_editable:
                cur = int(round(float(tr.payload.get("length_bars", 8))))
                self.run_command(format_command("track.set_bars", tr.id, min(128, cur + 4)), ctx=ctx, toast=False)

        @nb.on_click("btn_pr_bars_dec")
        def _on_pr_bars_dec(ctx: Any) -> None:
            p = self._active_phrase()
            if p is not None and p.is_editable:
                cur = int(round(float(p.payload.get("length_bars", 4))))
                self.run_command(format_command("phrase.set_bars", p.id, max(1, cur - 1)), ctx=ctx, toast=False)

        @nb.on_click("btn_pr_bars_inc")
        def _on_pr_bars_inc(ctx: Any) -> None:
            p = self._active_phrase()
            if p is not None and p.is_editable:
                cur = int(round(float(p.payload.get("length_bars", 4))))
                self.run_command(format_command("phrase.set_bars", p.id, min(64, cur + 1)), ctx=ctx, toast=False)

        @nb.on_change("phrase_meter_sel")
        def _on_phrase_meter_sel(ctx: Any) -> None:
            p = self._active_phrase()
            ts = str(ctx.value("phrase_meter_sel")).strip()
            if ts == "__custom__":
                self._pr_meter_custom_mode = True
                self._pr_meter_custom_str = self._phrase_time_sig(p) if p is not None else "11/8"
                if ctx is not None:
                    ctx.toast("Type any meter (e.g. 11/8, 13/8, 17/16) + Enter")
                return
            can_meter = p is not None and (
                p.is_editable or (p.is_derived and getattr(p.origin, "command", "") in ("phrase.chords", "phrase.arrange", "phrase.euclidean"))
            )
            if can_meter and ts and ts != self._phrase_time_sig(p):
                self.run_command(format_command("phrase.set_meter", p.id, ts), ctx=ctx)

        @nb.on_change("phrase_meter_custom_in")
        def _on_phrase_meter_custom_in(ctx: Any, ev: dict[str, Any]) -> None:
            val = str(ev.get("value", "")).strip()
            self._pr_meter_custom_str = val
            if not ev.get("submitted"):
                return
            self._pr_meter_custom_mode = False
            p = self._active_phrase()
            can_meter = p is not None and (
                p.is_editable or (p.is_derived and getattr(p.origin, "command", "") in ("phrase.chords", "phrase.arrange", "phrase.euclidean"))
            )
            if can_meter and val:
                self.run_command(format_command("phrase.set_meter", p.id, val), ctx=ctx)

        @nb.on_change("pr_mask_sel")
        def _on_pr_mask_sel(ctx: Any) -> None:
            p = self._active_phrase()
            raw = str(ctx.value("pr_mask_sel")).strip()
            if p is not None:
                self.run_command(format_command("phrase.set_mask", p.id, raw or "off"), ctx=ctx, toast=False)
            else:
                self.run_command(format_command("view.mask", raw or "off"), ctx=ctx, toast=False)
            if getattr(self, "phrase_view_mode", "") == "draw":
                if raw and raw != "off":
                    self._gd_snap = "mask"
                elif getattr(self, "_gd_snap", "") == "mask":
                    self._gd_snap = "key"

        @nb.on_click("btn_pr_mask_enforce")
        def _on_pr_mask_enforce(ctx: Any) -> None:
            p = self._active_phrase()
            if p is not None:
                cur_enf = self._active_mask_enforced(p)
                self.run_command(format_command("phrase.set_mask", p.id, enforce=not cur_enf), ctx=ctx, toast=False)
            else:
                self.run_command(format_command("view.mask", enforce=not self.pr_mask_enforce), ctx=ctx, toast=False)

        @nb.on_change("track_meter_sel")
        def _on_track_meter_sel(ctx: Any) -> None:
            tr = self._active_track()
            ts = str(ctx.value("track_meter_sel")).strip()
            if ts == "__custom__":
                self._tr_meter_custom_mode = True
                self._tr_meter_custom_str = str(tr.payload.get("time_sig") or "11/8") if tr is not None else "11/8"
                if ctx is not None:
                    ctx.toast("Type any track meter (e.g. 11/8, 13/8, 17/16) + Enter")
                return
            if tr is not None and tr.is_editable and ts and ts != str(tr.payload.get("time_sig") or "4/4"):
                self.run_command(format_command("track.set_meter", tr.id, ts), ctx=ctx)

        @nb.on_change("track_meter_custom_in")
        def _on_track_meter_custom_in(ctx: Any, ev: dict[str, Any]) -> None:
            val = str(ev.get("value", "")).strip()
            self._tr_meter_custom_str = val
            if not ev.get("submitted"):
                return
            self._tr_meter_custom_mode = False
            tr = self._active_track()
            if tr is not None and tr.is_editable and val:
                self.run_command(format_command("track.set_meter", tr.id, val), ctx=ctx)

        @nb.on_change("tr_meter_bar_in")
        def _on_tr_meter_bar_in(_ctx: Any, ev: dict[str, Any]) -> None:
            self._tr_meter_bar_str = str(ev.get("value", "5")).strip()

        @nb.on_change("tr_meter_change_sel")
        def _on_tr_meter_change_sel(ctx: Any) -> None:
            self._tr_meter_change_ts = str(ctx.value("tr_meter_change_sel")).strip() or "3/4"

        @nb.on_click("btn_tr_add_meter")
        def _on_tr_add_meter(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not tr.is_editable:
                return
            try:
                bar_no = int(self._tr_meter_bar_str)
            except ValueError:
                ctx.toast("Bar must be an integer >= 1")
                return
            self.run_command(format_command("track.set_meter", tr.id, self._tr_meter_change_ts, bar=bar_no), ctx=ctx)

        @nb.on_click("btn_tr_rm_meter")
        def _on_tr_rm_meter(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not tr.is_editable:
                return
            try:
                bar_no = int(self._tr_meter_bar_str)
            except ValueError:
                ctx.toast("Bar must be an integer >= 2")
                return
            self.run_command(format_command("track.remove_meter", tr.id, bar=bar_no), ctx=ctx)

        @nb.on_click("btn_pr_oct_down")
        def _on_pr_oct_down(ctx: Any) -> None:
            self._transpose_active_phrase_notes(ctx, -12)

        @nb.on_click("btn_pr_oct_up")
        def _on_pr_oct_up(ctx: Any) -> None:
            self._transpose_active_phrase_notes(ctx, +12)

        # --- Composable Note Shell ("Nuottikuori") Handlers (`SPEC-026`) ---

        def _make_shell_toggle(sh_type: str) -> Any:
            def _h(ctx: Any) -> None:
                phrase = self._active_phrase()
                if phrase is None or not phrase.is_editable or not self.selected_note_indices:
                    return
                idxs = sorted(i for i in self.selected_note_indices if 0 <= i < len(phrase.payload.get("notes") or []))
                if not idxs:
                    return
                self._active_shell_type = sh_type
                idx_s = ",".join(str(i) for i in idxs)
                self.run_command(format_command("note.toggle_shell", phrase.id, idx=idx_s, type=sh_type), ctx=ctx)
            return _h

        for _st in VALID_NOTE_SHELL_TYPES:
            nb.on_click(f"btn_shell_{_st}")(_make_shell_toggle(_st))

        def _make_phr_auto_open(slot_i: int) -> Any:
            def _h(ctx: Any) -> None:
                phr = self._active_phrase()
                if phr is None:
                    return
                autos = list(phr.payload.get("automations") or ())
                if 0 <= slot_i < len(autos):
                    cid = str(autos[slot_i].get("curve_node_id") or "")
                    if cid and cid in self.controller.graph:
                        self.run_command(format_command("view.focus", cid, open_editor=True), ctx=ctx)
            return _h

        for _ai in range(3):
            nb.on_click(f"btn_phr_auto_{_ai}")(_make_phr_auto_open(_ai))

        @nb.on_click("btn_phr_auto_add")
        def _on_phr_auto_add(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is None or not phr.is_editable:
                return
            autos = list(phr.payload.get("automations") or ())
            existing_params = {str(a.get("param") or "").lower() for a in autos}
            items: list[tuple[str, str, int]] = []

            # 1. Available curves to add for the active voice (SVS v3 or WASM cartridge)
            wv_pair = self._active_wasm_voice()
            if wv_pair is not None:
                _wv, cart = wv_pair
                for kd in cart.knobs:
                    pkey = f"knob.{kd.id}"
                    if pkey in existing_params:
                        continue
                    v_lo = round(kd.min_val + 0.15 * (kd.max_val - kd.min_val), 3)
                    v_hi = round(kd.min_val + 0.85 * (kd.max_val - kd.min_val), 3)
                    items.append((
                        f"+ {kd.label} ({kd.id})",
                        format_command("phrase.add_auto", phr.id, param=pkey, **{"from": v_lo, "to": v_hi}),
                        0x0F766E,
                    ))
            else:
                act_v = self._active_voice()
                if act_v is not None and str(act_v.payload.get("engine_id") or "") == "finnish_svs":
                    svs_opts = (
                        ("vocal.loudness", "Loudness (Kuiskaus → Lujaa)", 0.30, 0.95),
                        ("vocal.effort", "Effort / Belt (Pehmeä → Voima)", 0.20, 0.92),
                        ("vocal.breathiness", "Breathiness (Henkäily → Puhdas)", 0.80, 0.10),
                    )
                    for v_param, v_desc, v_from, v_to in svs_opts:
                        if v_param in existing_params:
                            continue
                        items.append((
                            f"+ {v_desc}",
                            format_command("phrase.add_auto", phr.id, param=v_param, **{"from": v_from, "to": v_to}),
                            0x7C3AED,
                        ))

            # 2. Edit or remove already-attached curves in 1 click
            for au in autos:
                aid = str(au.get("auto_id") or "")
                cid = str(au.get("curve_node_id") or "")
                albl = str(au.get("label") or au.get("param") or "auto")
                if cid and cid in self.controller.graph:
                    items.append((f"∿ Edit {albl}", format_command("view.focus", cid, open_editor=True), 0x0284C7))
                if aid:
                    items.append((f"× Remove {albl}", format_command("phrase.remove_auto", phr.id, aid), 0xDC2626))
            if len(autos) >= 2:
                items.append(("× Remove ALL curves", format_command("phrase.remove_auto", phr.id, "all"), 0x991B1B))

            if not items:
                ctx.toast("No automatable curves available for this voice")
                return

            vw, vh = self._logical_viewport()
            mw = 368.0
            vis_items = items[:16]
            actions_y = 86.0
            row_step = 28.0 if len(vis_items) > 11 else 32.0
            mh = actions_y + len(vis_items) * row_step + 8.0
            mx = max(8.0, vw - mw - 18.0)
            my = max(44.0, min(vh - mh - 46.0, vh - 210.0 - mh * 0.5))
            self._ctx_rename_val = phr.name
            self._ctx_replace_target = ""
            self._context_menu = {
                "node_id": phr.id,
                "items": vis_items,
                "replace_opts": [],
                "actions_y": actions_y,
                "row_step": row_step,
                "rect": (mx, my, mw, mh),
            }
            self._render_studio(ctx)

        @nb.on_click("btn_shell_clear")
        def _on_shell_clear(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None or not phrase.is_editable or not self.selected_note_indices:
                return
            idxs = sorted(i for i in self.selected_note_indices if 0 <= i < len(phrase.payload.get("notes") or []))
            if not idxs:
                return
            self.run_command(
                format_command("note.clear_shells", phrase.id, idx=",".join(str(i) for i in idxs)),
                ctx=ctx,
            )

        def _shell_param_step(ctx: Any, slot_idx: int, direction: int) -> None:
            phrase = self._active_phrase()
            if phrase is None or not phrase.is_editable or not self.selected_note_indices:
                return
            notes = list(phrase.payload.get("notes") or [])
            idxs = sorted(i for i in self.selected_note_indices if 0 <= i < len(notes))
            if not idxs:
                return
            nt0 = notes[idxs[0]]
            worn = list(nt0.get("shells") or [])
            if not worn:
                return
            st = self._active_shell_type
            sh = find_note_shell(worn, st)
            if sh is None:
                sh = dict(worn[0])
                st = str(sh["type"])
                self._active_shell_type = st
            param_defs: dict[str, list[tuple[str, float, float, float]]] = {
                "slide": [("in_st", 1.0, -12.0, 12.0), ("out_st", 1.0, -12.0, 12.0)],
                "vibrato": [("depth_cents", 8.0, 5.0, 150.0), ("rate_hz", 0.5, 2.0, 12.0)],
                "grace": [("in_st", 1.0, -7.0, 7.0), ("in_beats", 0.04, 0.04, 0.25)],
                "fall": [("out_st", 1.0, -12.0, -1.0), ("out_beats", 0.1, 0.1, 1.0)],
                "tremolo": [("depth", 0.1, 0.05, 0.95), ("rate_hz", 1.0, 3.0, 20.0)],
                "volume": [("gain_db", 1.5, -18.0, 12.0)],
                "swell": [("peak_pos", 0.1, 0.15, 0.9), ("min_gain", 0.1, 0.05, 0.9)],
                "accent": [("boost", 0.1, 1.05, 1.8), ("decay_frac", 0.1, 0.1, 0.8)],
                "staccato": [("gate", 0.1, 0.15, 0.85)],
                "sustain": [("extra_beats", 0.5, 0.25, 4.0)],
            }
            pdefs = param_defs.get(st) or []
            if slot_idx >= len(pdefs):
                return
            pkey, step, lo, hi = pdefs[slot_idx]
            cur_v = float(sh.get(pkey, NOTE_SHELL_SPECS[st]["defaults"][pkey]))
            nxt_v = round(max(lo, min(hi, cur_v + direction * step)), 3)
            idx_s = ",".join(str(i) for i in idxs)
            if st == "slide":
                self.run_command(format_command("note.set_slide", phrase.id, idx=idx_s, **{pkey: nxt_v}), ctx=ctx, toast=False)
            else:
                self.run_command(format_command("note.set_shell", phrase.id, idx=idx_s, type=st, **{pkey: nxt_v}), ctx=ctx, toast=False)

        def _make_shell_param_handler(slot_idx: int, direction: int) -> Any:
            def _h(ctx: Any) -> None:
                _shell_param_step(ctx, slot_idx, direction)
            return _h

        for _pi in range(2):
            nb.on_click(f"btn_sh_p{_pi}_dec")(_make_shell_param_handler(_pi, -1))
            nb.on_click(f"btn_sh_p{_pi}_inc")(_make_shell_param_handler(_pi, +1))

        # --- Mixer Console & Bottom FX Rack Handlers (`SPEC-017` + `SPEC-018`) ---

        @nb.on_change("mix_board_sel")
        def _on_mix_board_sel(ctx: Any) -> None:
            bid = str(ctx.value("mix_board_sel"))
            if bid in self.controller.graph:
                self.run_command(format_command("view.focus", bid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_mix_add_variant")
        def _on_mix_add_variant(ctx: Any) -> None:
            bd = self._active_mix_board()
            if bd is not None:
                res = self.run_command(format_command("mixer.create_variant", bd.id), ctx=ctx)
                if res.ok and res.data.get("node"):
                    new_bid = str(res.data["node"]["id"])
                    self.run_command(format_command("view.focus", new_bid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_mix_add_ch")
        def _on_mix_add_ch(ctx: Any) -> None:
            bd = self._active_mix_board()
            if bd is not None and bd.is_editable:
                n = len(bd.payload.get("channel_ids") or []) + 1
                res = self.run_command(format_command("mixer.create_channel", bd.id, name=f"Channel {n}"), ctx=ctx)
                if res.ok and res.data.get("node"):
                    self.selected_mixer_channel_id = str(res.data["node"]["id"])

        @nb.on_click("btn_mix_add_preview")
        def _on_mix_add_preview(ctx: Any) -> None:
            pv = self._preview_mixer_channel()
            if pv is not None:
                self.selected_mixer_channel_id = pv.id
                bd = self._active_mix_board()
                if bd is not None:
                    cids = [str(c) for c in (bd.payload.get("channel_ids") or ()) if str(c) in self.controller.graph]
                    if pv.id in cids:
                        idx = cids.index(pv.id)
                        if idx < self._mixer_strip_scroll or idx >= self._mixer_strip_scroll + 4:
                            self._mixer_strip_scroll = max(0, idx)
                self._render_studio(ctx)
                return
            bd = self._active_mix_board()
            if bd is not None and bd.is_editable:
                res = self.run_command(
                    format_command("mixer.create_channel", bd.id, name="Preview", key="preview"),
                    ctx=ctx,
                )
                if res.ok and res.data.get("node"):
                    self.selected_mixer_channel_id = str(res.data["node"]["id"])
                    cids = [str(c) for c in (self.controller.graph.get(bd.id).payload.get("channel_ids") or ())]
                    if self.selected_mixer_channel_id in cids:
                        self._mixer_strip_scroll = max(0, cids.index(self.selected_mixer_channel_id) - 3)
                    self._render_studio(ctx)

        @nb.on_click("btn_mix_preview_ring")
        def _on_mix_preview_ring(ctx: Any) -> None:
            self._toggle_preview_ring(ctx)

        @nb.on_click("btn_mix_scope")
        def _on_mix_scope(ctx: Any) -> None:
            self._ensure_mixer_visual_state()
            self._mix_scope_visible = not self._mix_scope_visible
            self._render_studio(ctx)

        @nb.on_click("btn_mix_lufs_reset")
        def _on_mix_lufs_reset(ctx: Any) -> None:
            if self.audio is not None and hasattr(self.audio, "reset_lufs"):
                self.audio.reset_lufs()
            self._render_studio(ctx)

        @nb.on_click("btn_mix_bounce")
        def _on_mix_bounce(ctx: Any) -> None:
            bd = self._active_mix_board()
            if bd is not None:
                self._run_bounce_or_export_job(
                    format_command("mixer.bounce", bd.id),
                    label="Bounce Mix",
                    btn_id="btn_mix_bounce",
                    ctx=ctx,
                    is_modal=False,
                    tag="BOUNCE",
                )

        @nb.on_click("btn_export_master")
        def _on_export_master(ctx: Any) -> None:
            tr = self._active_track()
            bd = self._active_mix_board()
            self._run_bounce_or_export_job(
                format_command("export.master", track=tr.id if tr else None, mixer=bd.id if bd else None),
                label="Export WAV",
                btn_id="btn_export_master",
                ctx=ctx,
                is_modal=False,
                tag="EXPORT",
            )

        @nb.on_click("btn_mon_mono")
        def _on_mon_mono(ctx: Any) -> None:
            self.run_command("mixer.monitor mono=toggle", ctx=ctx, toast=True)

        @nb.on_click("btn_mon_laptop")
        def _on_mon_laptop(ctx: Any) -> None:
            self.run_command("mixer.monitor laptop=toggle", ctx=ctx, toast=True)

        for _mi in range(8):
            def _make_mute_h(slot_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    if 0 <= slot_idx < len(self._mixer_channel_slots):
                        cid = self._mixer_channel_slots[slot_idx]
                        g_m = self.controller.graph
                        bd_m = self._active_mix_board()
                        from core.export_targets import board_muted_channel_ids, is_channel_shared_across_boards

                        if bd_m is not None and bd_m.is_editable and (
                            is_channel_shared_across_boards(g_m, cid) or cid in board_muted_channel_ids(bd_m)
                        ):
                            self.run_command(format_command("mixer.board_mute", bd_m.id, cid, "toggle"), ctx=ctx, toast=False)
                        else:
                            self.run_command(format_command("mixer.toggle_mute", cid), ctx=ctx, toast=False)
                        cn = g_m.get(cid) if cid in g_m else None
                        is_now_muted = (
                            cn is not None
                            and (bool(cn.payload.get("mute", False)) or (bd_m is not None and cid in board_muted_channel_ids(bd_m)))
                        )
                        if (
                            cn is not None
                            and str(cn.payload.get("channel_key") or "").strip().lower() == "preview"
                            and is_now_muted
                            and self.audio is not None
                        ):
                            self.audio.audition_sample_off(-1)
                return _h

            def _make_solo_h(slot_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    if 0 <= slot_idx < len(self._mixer_channel_slots):
                        self.run_command(format_command("mixer.toggle_solo", self._mixer_channel_slots[slot_idx]), ctx=ctx, toast=False)
                return _h

            nb.on_click(f"btn_mix_mute_{_mi}")(_make_mute_h(_mi))
            nb.on_click(f"btn_mix_solo_{_mi}")(_make_solo_h(_mi))

        @nb.on_change("fx_chain_sel")
        def _on_fx_chain_sel(ctx: Any) -> None:
            owner = _selected_mix_owner()
            fid = str(ctx.value("fx_chain_sel") or "").strip()
            if owner is not None and fid and fid in self.controller.graph:
                if str(owner.payload.get("fx_chain_node_id") or "") != fid:
                    self.run_command(format_command("mixer.set_fx_chain", owner.id, fid), ctx=ctx)

        @nb.on_click("btn_fx_fork")
        def _on_fx_fork(ctx: Any) -> None:
            owner = _selected_mix_owner()
            if owner is not None and owner.is_editable:
                self.run_command(format_command("mixer.fork_fx_chain", owner.id), ctx=ctx)

        @nb.on_change("fx_preset_sel")
        def _on_fx_preset_sel(ctx: Any) -> None:
            fid = self._fx_active_chain_id
            preset = str(ctx.value("fx_preset_sel")).strip()
            if fid and fid in self.controller.graph and preset in FX_ROLE_PRESETS:
                self.run_command(format_command("fx.apply_preset", fid, preset), ctx=ctx)

        @nb.on_change("fx_add_sel")
        def _on_fx_add_sel(ctx: Any) -> None:
            self._fx_add_type = str(ctx.value("fx_add_sel")).strip().lower()

        @nb.on_click("btn_fx_add")
        def _on_fx_add(ctx: Any) -> None:
            fid = self._fx_active_chain_id
            if fid and fid in self.controller.graph:
                self.run_command(format_command("fx.add_module", fid, type=self._fx_add_type or "room"), ctx=ctx)

        # --- Selected Channel Inspector Handlers (`SPEC-019`) ---

        def _selected_mix_owner() -> Node | None:
            bd = self._active_mix_board()
            if self.selected_mixer_channel_id == "__master__":
                return bd
            if self.selected_mixer_channel_id and self.selected_mixer_channel_id in self.controller.graph:
                return self.controller.graph.get(self.selected_mixer_channel_id)
            return bd

        @nb.on_click("btn_mix_strip_prev")
        def _on_mix_strip_prev(_ctx: Any) -> None:
            self._mixer_strip_scroll = max(0, self._mixer_strip_scroll - 1)

        @nb.on_click("btn_mix_strip_next")
        def _on_mix_strip_next(_ctx: Any) -> None:
            self._mixer_strip_scroll += 1

        @nb.on_change("mix_ch_name")
        def _on_mix_ch_name(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            owner = _selected_mix_owner()
            if owner is not None:
                self.run_command(format_command("node.rename", owner.id, str(ev.get("value", "")).strip()), ctx=ctx)

        @nb.on_change("mix_ch_key")
        def _on_mix_ch_key(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            owner = _selected_mix_owner()
            if owner is not None and owner.kind == "mix_channel":
                self.run_command(format_command("mixer.set_channel_key", owner.id, str(ev.get("value", "")).strip()), ctx=ctx)

        @nb.on_click("btn_mix_del_ch")
        def _on_mix_del_ch(ctx: Any) -> None:
            owner = _selected_mix_owner()
            if owner is not None and owner.kind == "mix_channel":
                self.selected_mixer_channel_id = None
                self.run_command(format_command("mixer.delete_channel", owner.id), ctx=ctx)

        @nb.on_click("btn_mix_ch_left")
        def _on_mix_ch_left(ctx: Any) -> None:
            bd = self._active_mix_board()
            owner = _selected_mix_owner()
            if bd is not None and owner is not None and owner.kind == "mix_channel":
                res = self.run_command(format_command("mixer.move_channel", bd.id, owner.id, dir="left"), ctx=ctx, toast=False)
                if res.ok and "index" in res.data:
                    idx = int(res.data["index"])
                    if idx < self._mixer_strip_scroll:
                        self._mixer_strip_scroll = idx

        @nb.on_click("btn_mix_ch_right")
        def _on_mix_ch_right(ctx: Any) -> None:
            bd = self._active_mix_board()
            owner = _selected_mix_owner()
            if bd is not None and owner is not None and owner.kind == "mix_channel":
                res = self.run_command(format_command("mixer.move_channel", bd.id, owner.id, dir="right"), ctx=ctx, toast=False)
                if res.ok and "index" in res.data:
                    idx = int(res.data["index"])
                    if idx >= self._mixer_strip_scroll + max(1, len(self._mixer_channel_slots)):
                        self._mixer_strip_scroll = max(0, idx - max(1, len(self._mixer_channel_slots)) + 1)

        @nb.on_change("mix_ch_gain_in")
        def _on_mix_ch_gain_in(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            owner = _selected_mix_owner()
            if owner is not None:
                try:
                    val = float(str(ev.get("value", "0")).strip())
                    self.run_command(format_command("mixer.set_gain", owner.id, val), ctx=ctx, toast=False)
                except ValueError:
                    ctx.toast("Gain must be a number in dB")

        @nb.on_click("btn_mix_gain_zero")
        def _on_mix_gain_zero(ctx: Any) -> None:
            owner = _selected_mix_owner()
            if owner is not None:
                self.run_command(format_command("mixer.set_gain", owner.id, 0.0), ctx=ctx, toast=False)

        @nb.on_change("mix_ch_pan_in")
        def _on_mix_ch_pan_in(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            owner = _selected_mix_owner()
            if owner is not None and owner.kind == "mix_channel":
                try:
                    val = float(str(ev.get("value", "0")).strip())
                    self.run_command(format_command("mixer.set_pan", owner.id, val), ctx=ctx, toast=False)
                except ValueError:
                    ctx.toast("Pan must be in [-1, 1]")

        @nb.on_click("btn_mix_pan_center")
        def _on_mix_pan_center(ctx: Any) -> None:
            owner = _selected_mix_owner()
            if owner is not None and owner.kind == "mix_channel":
                self.run_command(format_command("mixer.set_pan", owner.id, 0.0), ctx=ctx, toast=False)

        @nb.on_change("mix_master_lufs_in")
        def _on_mix_master_lufs_in(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            bd = self._active_mix_board()
            if bd is not None:
                try:
                    val = float(str(ev.get("value", "-14")).strip())
                    self.run_command(format_command("mixer.set_lufs", bd.id, val), ctx=ctx)
                except ValueError:
                    ctx.toast("LUFS must be in [-24, -6]")

        @nb.on_click("btn_mix_lufs_dec")
        def _on_mix_lufs_dec(ctx: Any) -> None:
            bd = self._active_mix_board()
            if bd is not None:
                cur = self._resolve_decimal_param(bd, "target_lufs_node_id", "target_lufs", -14.0)
                self.run_command(format_command("mixer.set_lufs", bd.id, max(-24.0, round(cur - 1.0, 1))), ctx=ctx, toast=False)

        @nb.on_click("btn_mix_lufs_inc")
        def _on_mix_lufs_inc(ctx: Any) -> None:
            bd = self._active_mix_board()
            if bd is not None:
                cur = self._resolve_decimal_param(bd, "target_lufs_node_id", "target_lufs", -14.0)
                self.run_command(format_command("mixer.set_lufs", bd.id, min(-6.0, round(cur + 1.0, 1))), ctx=ctx, toast=False)

        @nb.on_change("mix_send_target_sel")
        def _on_mix_send_target_sel(ctx: Any) -> None:
            self._mix_send_target_id = str(ctx.value("mix_send_target_sel")).strip()

        @nb.on_click("btn_mix_add_send")
        def _on_mix_add_send(ctx: Any) -> None:
            owner = _selected_mix_owner()
            if owner is not None and owner.kind == "mix_channel" and self._mix_send_target_id:
                self.run_command(format_command("mixer.add_send", owner.id, target=self._mix_send_target_id, level=0.2), ctx=ctx)

        for _si in range(3):
            def _make_send_pre(s_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    if 0 <= s_idx < len(self._mix_insp_sends):
                        ch_id, sid = self._mix_insp_sends[s_idx]
                        self.run_command(format_command("mixer.toggle_send_pre", ch_id, send_id=sid), ctx=ctx, toast=False)
                return _h

            def _make_send_rm(s_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    if 0 <= s_idx < len(self._mix_insp_sends):
                        ch_id, sid = self._mix_insp_sends[s_idx]
                        self.run_command(format_command("mixer.remove_send", ch_id, send_id=sid), ctx=ctx)
                return _h

            def _make_send_auto(s_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    if 0 <= s_idx < len(self._mix_insp_sends):
                        ch_id, sid = self._mix_insp_sends[s_idx]
                        self._automate_send_on_track(ch_id, sid, ctx)
                return _h

            nb.on_click(f"btn_send_auto_{_si}")(_make_send_auto(_si))
            nb.on_click(f"btn_send_pre_{_si}")(_make_send_pre(_si))
            nb.on_click(f"btn_send_rm_{_si}")(_make_send_rm(_si))

        @nb.on_click("btn_fx_scroll_left")
        def _on_fx_scroll_left(ctx: Any) -> None:
            self._fx_rack_scroll = max(0, self._fx_rack_scroll - 1)
            self._render_studio(ctx)

        @nb.on_click("btn_fx_scroll_right")
        def _on_fx_scroll_right(ctx: Any) -> None:
            self._fx_rack_scroll += 1
            self._render_studio(ctx)

        for _fi in range(12):
            def _make_fx_tog(mod_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    fid = self._fx_active_chain_id
                    if fid and fid in self.controller.graph:
                        self.run_command(format_command("fx.toggle_module", fid, idx=mod_idx), ctx=ctx, toast=False)
                return _h

            def _make_fx_rm(mod_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    fid = self._fx_active_chain_id
                    if fid and fid in self.controller.graph:
                        self.run_command(format_command("fx.remove_module", fid, idx=mod_idx), ctx=ctx)
                return _h

            def _make_fx_mv(mod_idx: int, direction: int) -> Any:
                def _h(ctx: Any) -> None:
                    fid = self._fx_active_chain_id
                    if fid and fid in self.controller.graph:
                        self.run_command(format_command("fx.move_module", fid, idx=mod_idx, dir=direction), ctx=ctx, toast=False)
                return _h

            def _make_fx_sc(mod_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    fid = self._fx_active_chain_id
                    if not fid or fid not in self.controller.graph:
                        return
                    g = self.controller.graph
                    fn = g.get(fid)
                    mods = fn.payload.get("modules") or []
                    if not (0 <= mod_idx < len(mods)):
                        return
                    owner = _selected_mix_owner()
                    owner_ck = str(owner.payload.get("channel_key") or "").strip().lower() if (owner is not None and owner.kind == "mix_channel") else ""
                    cur_sc_k = str(mods[mod_idx].get("sidechain_channel_key") or "").strip().lower()
                    cur_sc = f"key:{cur_sc_k}" if cur_sc_k else str(mods[mod_idx].get("sidechain_node_id") or "none")
                    key_cands: list[str] = []
                    for ch in g.nodes(kind="mix_channel"):
                        ck = str(ch.payload.get("channel_key") or "").strip().lower()
                        if ck and ck != owner_ck and f"key:{ck}" not in key_cands:
                            key_cands.append(f"key:{ck}")
                    node_cands = [ch.id for ch in g.nodes(kind="mix_channel") if owner is None or ch.id != owner.id]
                    cands = ["none"] + key_cands + node_cands
                    nxt = cands[(cands.index(cur_sc) + 1) % len(cands)] if cur_sc in cands else (cands[1] if len(cands) > 1 else "none")
                    self.run_command(format_command("fx.set_sidechain", fid, idx=mod_idx, source=nxt), ctx=ctx)
                return _h

            nb.on_click(f"btn_fx_tog_{_fi}")(_make_fx_tog(_fi))
            nb.on_click(f"btn_fx_rm_{_fi}")(_make_fx_rm(_fi))
            nb.on_click(f"btn_fx_left_{_fi}")(_make_fx_mv(_fi, -1))
            nb.on_click(f"btn_fx_right_{_fi}")(_make_fx_mv(_fi, +1))
            nb.on_click(f"btn_fx_sc_{_fi}")(_make_fx_sc(_fi))

            def _make_fx_wasm_swap(mod_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    fid = self._fx_active_chain_id
                    if not fid or fid not in self.controller.graph:
                        return
                    cid = str(ctx.value(f"fx_wasm_cart_{mod_idx}")).strip()
                    if cid:
                        self.run_command(
                            format_command("fx.set_param", fid, idx=mod_idx, key="cartridge_id", value=cid),
                            ctx=ctx,
                        )
                return _h

            nb.on_change(f"fx_wasm_cart_{_fi}")(_make_fx_wasm_swap(_fi))

            def _make_fx_wasm_preset(mod_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    fid = self._fx_active_chain_id
                    if not fid or fid not in self.controller.graph:
                        return
                    pid = str(ctx.value(f"fx_wasm_preset_{mod_idx}")).strip()
                    if pid:
                        self.run_command(
                            format_command("fx.set_param", fid, idx=mod_idx, key="preset", value=pid),
                            ctx=ctx,
                        )
                return _h

            nb.on_change(f"fx_wasm_preset_{_fi}")(_make_fx_wasm_preset(_fi))

            for _pi in range(4):
                def _make_fx_step(mod_idx: int, param_idx: int, direction: int) -> Any:
                    def _h(ctx: Any) -> None:
                        fid = self._fx_active_chain_id
                        if not fid or fid not in self.controller.graph:
                            return
                        fn = self.controller.graph.get(fid)
                        mods = fn.payload.get("modules") or []
                        if not (0 <= mod_idx < len(mods)):
                            return
                        m = mods[mod_idx]
                        mtype = str(m.get("type", "")).lower()
                        if mtype == "wasm_fx":
                            cid = str(m.get("cartridge_id") or "")
                            cart = next((c for c in self._get_wasm_fx_cartridges() if c.id == cid), None)
                            if cart is None or not (0 <= param_idx < len(cart.knobs)):
                                return
                            k = cart.knobs[param_idx]
                            knobs_d = m.get("knobs") if isinstance(m.get("knobs"), Mapping) else {}
                            staged_k = (fid, mod_idx, f"knob.{k.id}")
                            cur = float(self._fx_pending_edits.pop(staged_k, knobs_d.get(k.id, k.default)))
                            nxt = k.clamp_value(round(cur + direction * k.step, 4))
                            self.run_command(
                                format_command("fx.set_param", fid, idx=mod_idx, key=f"knob.{k.id}", value=nxt),
                                ctx=ctx,
                                toast=False,
                            )
                            return
                        specs = FX_MODULE_PARAMS.get(mtype) or []
                        if not (0 <= param_idx < len(specs)):
                            return
                        pkey, _sl, _unit, step, lo, hi = specs[param_idx]
                        cur = float(self._fx_pending_edits.pop((fid, mod_idx, pkey), m.get(pkey, 0.0)))
                        nxt = max(lo, min(hi, round(cur + direction * step, 3)))
                        self.run_command(format_command("fx.set_param", fid, idx=mod_idx, key=pkey, value=nxt), ctx=ctx, toast=False)
                    return _h

                nb.on_click(f"btn_fx_dec_{_fi}_{_pi}")(_make_fx_step(_fi, _pi, -1))
                nb.on_click(f"btn_fx_inc_{_fi}_{_pi}")(_make_fx_step(_fi, _pi, +1))

        @nb.on_event("file_drop")
        def _on_file_drop(ctx: Any, ev: dict[str, Any]) -> None:
            paths = ev.get("paths") or []
            if not paths:
                return
            self._import_local_file(str(paths[0]), ctx=ctx)

        @nb.on_click("btn_import_file")
        def _on_import_file_btn(ctx: Any) -> None:
            self._open_native_import_file_dialog(ctx)

        # --- Canvas Actions & Inspector ---

        @nb.on_change("chk_show_hidden")
        def _on_toggle_hidden(ctx: Any) -> None:
            self._lineage_relayout_pending = True
            self.run_command(format_command("view.toggle_hidden", bool(ctx.value("chk_show_hidden"))), ctx=ctx, toast=False)

        @nb.on_click("btn_refresh_stale")
        def _on_refresh_stale(ctx: Any) -> None:
            self.run_command("graph.refresh_stale active_only=true async=true", ctx=ctx)

        @nb.on_click("btn_prune_unused")
        def _on_prune_unused(ctx: Any) -> None:
            self.run_command("graph.prune_unused", ctx=ctx)

        @nb.on_click("btn_insp_open_editor")
        def _on_insp_open_editor(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                self.run_command(format_command("view.focus", nid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_insp_ctx_menu")
        def _on_insp_ctx_menu(_ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                vw, _vh = self._logical_viewport()
                self.open_context_menu(nid, vw - 630.0, 140.0)

        @nb.on_click("btn_insp_thaw")
        def _on_insp_thaw(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                self.run_command(format_command("node.thaw", nid, rebind_tags=True), ctx=ctx)

        @nb.on_click("btn_insp_detach")
        def _on_insp_detach(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                self.run_command(format_command("node.detach", nid), ctx=ctx)

        @nb.on_click("btn_take_to_phrase")
        def _on_take_to_phrase(ctx: Any) -> None:
            nid = self.focal_node_id or self.selected_realization_id
            if nid and nid in self.controller.graph and self.controller.graph.get(nid).kind == "realization":
                self.run_command(format_command("audio.to_phrase", nid, open=True), ctx=ctx)

        @nb.on_click("btn_insp_recompute")
        def _on_insp_recompute(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                self.run_command(format_command("node.recompute", nid, **{"async": True}), ctx=ctx)

        @nb.on_click("btn_insp_delete")
        def _on_insp_delete(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                self.run_command(format_command("node.delete", nid), ctx=ctx)

        # Context menu inline Name field & Replace-with-Named controls
        @nb.on_change("ctx_rename_input")
        def _on_ctx_rename_change(ctx: Any, ev: dict[str, Any]) -> None:
            self._ctx_rename_val = str(ev.get("value", ""))
            if ev.get("submitted") and self._context_menu:
                nid = str(self._context_menu["node_id"])
                self._context_menu = None
                self.run_command(format_command("node.rename", nid, self._ctx_rename_val.strip()), ctx=ctx)

        @nb.on_click("btn_ctx_rename_save")
        def _on_ctx_rename_save(ctx: Any) -> None:
            if self._context_menu:
                nid = str(self._context_menu["node_id"])
                self._context_menu = None
                self.run_command(format_command("node.rename", nid, self._ctx_rename_val.strip()), ctx=ctx)

        @nb.on_change("ctx_replace_sel")
        def _on_ctx_replace_sel(ctx: Any) -> None:
            self._ctx_replace_target = str(ctx.value("ctx_replace_sel"))

        @nb.on_click("btn_ctx_replace_apply")
        def _on_ctx_replace_apply(ctx: Any) -> None:
            if self._context_menu and self._ctx_replace_target:
                old_id = str(self._context_menu["node_id"])
                new_id = self._ctx_replace_target
                self._context_menu = None
                g = self.controller.graph
                if old_id in g and new_id in g and old_id in g.upstream(new_id, recursive=True, include_structural=True):
                    self.run_command(format_command("node.splice", old_id, new_id), ctx=ctx)
                else:
                    self.run_command(format_command("node.replace", old_id, new_id), ctx=ctx)

        # Register up to 18 universal NodeContextMenu action button handlers (`BUG-027`, `WRK-123`)
        for _i in range(18):
            def _make_ctx_handler(idx: int) -> Any:
                def _handler(ctx: Any) -> None:
                    menu = self._context_menu
                    if not menu:
                        return
                    items = menu.get("items") or []
                    self._context_menu = None
                    if 0 <= idx < len(items):
                        _lbl, cmd_line, _col = items[idx]
                        if cmd_line.startswith("phrase.rekey:modal "):
                            target_pid = cmd_line.split(" ", 1)[1].strip()
                            self._open_rekey_modal_for_phrase(target_pid, ctx=ctx)
                            return
                        self.run_command(cmd_line, ctx=ctx)
                return _handler
            nb.on_click(f"ctx_item_{_i}")(_make_ctx_handler(_i))

        @nb.on_event("card_select")
        def _on_card_select(_ctx: Any, ev: dict[str, Any]) -> None:
            cid = ev.get("card_id")
            if cid and str(cid) in self.controller.graph:
                self._hook_node_selected(str(cid))

    # --- Unified Local File Import (Drag-and-Drop + Native Wayland/X11 File Picker, `BUG-121`) ---

    def _import_local_file(self, raw_path: str, *, ctx: Any = None) -> Any:
        """Import a dropped or picked local file (`.mid`, `.mp3`/`.wav`/`.flac`/`.ogg`, `.scl`, `.sswasm*.zip`)."""
        first_path = str(raw_path or "").strip()
        if not first_path:
            return None
        low = first_path.lower()
        if low.endswith((".mid", ".midi")):
            return self.run_command(format_command("import.midi", first_path), ctx=ctx)
        if low.endswith(".scl"):
            focal_t = self._focal_node()
            tv = focal_t if (focal_t is not None and focal_t.kind == "voice" and focal_t.is_editable) else self._active_voice()
            tgt = tv.id if (tv is not None and tv.is_editable) else "project"
            res = self.run_command(format_command("tuning.load", tgt, path=first_path), ctx=ctx)
            if self.audio is not None:
                self.audio.set_tuning(self._active_tuning_table())
            self._maybe_prewarm_midi_voice()
            return res
        if low.endswith(".sswasmfx.zip"):
            self._wasm_fx_cart_cache = None
            return self.run_command(format_command("wasm_fx.import", first_path), ctx=ctx)
        focal = self._focal_node()
        target_voice = focal if (focal is not None and focal.kind == "voice") else None
        if low.endswith((".sswasm.zip", ".zip")):
            v_cand = target_voice if target_voice is not None else self._active_voice()
            v_arg = v_cand.id if (v_cand is not None and v_cand.is_editable) else None
            self._wasm_cart_cache = None
            return self.run_command(format_command("wasm.import", first_path, voice=v_arg), ctx=ctx)
        # Audio files (`.wav`, `.mp3`, `.flac`, `.ogg`, `.m4a`, `.aac`, `.opus`):
        # When actively editing a Voice/Sampler, bind as its sample/timbre ref; otherwise import as a playable Take!
        if target_voice is not None and target_voice.is_editable:
            if str(target_voice.payload.get("engine_id", "")).strip().lower() == "sampler":
                return self.run_command(format_command("sampler.bind_file", target_voice.id, first_path, reslice=True), ctx=ctx)
            self._voice_ref_buf = first_path
            self._voice_ref_node_id = target_voice.id
            return self.run_command(format_command("voice.update", target_voice.id, ref=first_path), ctx=ctx)
        return self.run_command(format_command("import.audio", first_path, open=True), ctx=ctx)

    def _open_native_import_file_dialog(self, ctx: Any) -> None:
        """Open a non-blocking native desktop file picker (`zenity`/`kdialog`) for Wayland/X11 file import."""
        import shutil
        import subprocess

        if getattr(self, "_file_dialog_open", False):
            ctx.toast("File dialog is already open")
            return
        zenity = shutil.which("zenity")
        kdialog = shutil.which("kdialog")
        if not zenity and not kdialog:
            ctx.toast("Use Command Bar: import.midi <path> or import.audio <path>")
            return
        self._file_dialog_open = True

        def _worker() -> None:
            try:
                if zenity:
                    cmd = [
                        zenity,
                        "--file-selection",
                        "--title=Import MIDI / Audio / Tuning / Cartridge",
                        "--file-filter=Studio files | *.mid *.midi *.wav *.mp3 *.flac *.ogg *.m4a *.aac *.opus *.scl *.zip",
                        "--file-filter=MIDI (*.mid, *.midi) | *.mid *.midi",
                        "--file-filter=Audio (*.wav, *.mp3, *.flac, *.ogg, *.m4a) | *.wav *.mp3 *.flac *.ogg *.m4a *.aac *.opus",
                        "--file-filter=All files | *",
                    ]
                else:
                    cmd = [
                        kdialog,
                        "--getopenfilename",
                        str(Path.home()),
                        "*.mid *.midi *.wav *.mp3 *.flac *.ogg *.m4a *.scl *.zip|Studio files",
                    ]
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
                picked = (proc.stdout or "").strip()
                if proc.returncode == 0 and picked:
                    res = self._import_local_file(picked, ctx=None)
                    if res is not None:
                        self.notebook.push_toast(res.summary if res.ok else f"Import failed: {res.summary}")
                    self._push_notebook_update()
            except Exception as exc:
                self.notebook.push_toast(f"Import dialog error: {exc}")
            finally:
                self._file_dialog_open = False

        threading.Thread(target=_worker, name="super-studio-file-import", daemon=True).start()


