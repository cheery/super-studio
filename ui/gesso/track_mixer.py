"""Track Arrangement Timeline editor, Mixer Console + FX Rack editor, and multi-select/paste helpers."""
from __future__ import annotations

from .auto_tools import GessoAutomationToolsMixin
from .shared import *  # noqa: F401,F403


class GessoTrackMixerMixin(GessoAutomationToolsMixin):
    # --- Phrase Multi-Select & Track Arrangement Helpers (`SPEC-017` + `SPEC-018`) ---

    def _transpose_active_phrase_notes(self, ctx: Any, semitones: int) -> None:
        p = self._active_phrase()
        if p is None or not p.is_editable:
            return
        notes = p.payload.get("notes") or []
        valid = sorted(i for i in self.selected_note_indices if 0 <= i < len(notes))
        idx_s = ",".join(str(i) for i in valid) if valid else None
        self.run_command(format_command("note.transpose", p.id, semitones=semitones, indices=idx_s), ctx=ctx)

    def _update_marquee_selection(self) -> None:
        m = self._pr_marquee
        phrase = self._active_phrase()
        if m is None or phrase is None:
            return
        x0, x1 = min(m["x0"], m["x1"]), max(m["x0"], m["x1"])
        y0, y1 = min(m["y0"], m["y1"]), max(m["y0"], m["y1"])
        row_h = max(12.0, self._pr_grid_h() / VISIBLE_PITCH_ROWS)
        sel: set[int] = set()
        for idx, nt in enumerate(phrase.payload.get("notes") or ()):
            pitch = int(nt.get("pitch", 60))
            row = self.pr_top_pitch - pitch
            if not (0 <= row < VISIBLE_PITCH_ROWS):
                continue
            ny0 = row * row_h
            ny1 = ny0 + row_h
            nx0 = KEY_RAIL_W + (float(nt.get("start_beat", 0.0)) - self.pr_left_beat) * self.pr_px_per_beat
            nx1 = nx0 + max(10.0, _note_dur(nt) * self.pr_px_per_beat)
            if nx0 <= x1 and nx1 >= x0 and ny0 <= y1 and ny1 >= y0:
                sel.add(idx)
        self.selected_note_indices = sel

    def _clip_duration_beats(self, clip: Mapping[str, Any]) -> float:
        _lead_b, core_b, tail_b = self._clip_timing_beats(clip)
        return max(0.5, core_b + tail_b)

    def _clip_display_label(self, clip: Mapping[str, Any]) -> str:
        """Resolve live display label for a Track clip (auto-tracks upstream renames with zero staleness)."""
        g = self.controller.graph
        src_id = str(clip.get("source_node_id") or clip.get("realization_id") or "")
        raw_lbl = str(clip.get("label") or "").strip()
        if src_id in g:
            src = g.get(src_id)
            if not raw_lbl or src.is_derived:
                return _display_name(src)
        return raw_lbl or src_id

    def _tr_total_beats(self, track: Node | None = None) -> float:
        tr = track if track is not None else self._active_track()
        bars = float(tr.payload.get("length_bars", 8.0)) if tr is not None else 8.0
        base_ts = str(tr.payload.get("time_sig") or "4/4") if tr is not None else "4/4"
        mcs = (tr.payload.get("meter_changes") or ()) if tr is not None else ()
        total = max(12.0, track_total_beats_from_grid(bars, base_ts, mcs))
        if tr is not None:
            last_bpb = beats_per_bar(mcs[-1]["time_sig"]) if mcs else beats_per_bar(base_ts)
            for cl in tr.payload.get("clips") or ():
                end_b = float(cl.get("start_beat", 0.0)) + self._clip_duration_beats(cl)
                if end_b > total:
                    extra_bars = math.ceil((end_b - total) / max(0.5, last_bpb))
                    total += extra_bars * last_bpb
            for au in tr.payload.get("automations") or ():
                end_b = float(au.get("start_beat", 0.0)) + float(au.get("duration_beats", 4.0))
                if end_b > total:
                    extra_bars = math.ceil((end_b - total) / max(0.5, last_bpb))
                    total += extra_bars * last_bpb
        return total

    def _tr_grid_h(self, track: Node | None = None) -> float:
        _tx, _ty, _tw, th = self._tr_rect
        tr = track if track is not None else self._active_track()
        return max(60.0, th - TR_HEADER_H - TR_RULER_H - self._tr_chord_lane_h(tr) - TR_HSCROLL_H)

    def _tr_lane_h(self, track: Node) -> float:
        grid_h = self._tr_grid_h(track)
        n_lanes = max(1, len(self._tr_scroll_lanes(track)))
        return max(54.0, min(96.0, grid_h / n_lanes))

    def _tr_lane_mute_solo(self, track: Node, lane_obj: Mapping[str, Any]) -> tuple[bool, bool]:
        """Return effective `(mute, solo)` for a Track lane (honoring derived-Track UI audition overrides)."""
        lid = str(lane_obj.get("lane_id") or "")
        if not track.is_editable:
            ov = self._tr_derived_lane_ms.get(track.id) or {}
            if lid in ov:
                return bool(ov[lid][0]), bool(ov[lid][1])
        return bool(lane_obj.get("mute", False)), bool(lane_obj.get("solo", False))

    def _tr_max_scroll_y(self, track: Node | None = None) -> float:
        tr = track if track is not None else self._active_track()
        if tr is None:
            return 0.0
        n_lanes = max(1, len(self._tr_scroll_lanes(tr)))
        return max(0.0, n_lanes * self._tr_lane_h(tr) - self._tr_grid_h(tr))

    def _set_tr_scroll_y(self, val: float, track: Node | None = None) -> None:
        max_y = self._tr_max_scroll_y(track)
        self.tr_scroll_y = max(0.0, min(max_y, float(val)))

    def _tr_vscroll_from_local_y(self, ly: float) -> None:
        tr = self._active_track()
        grid_h = self._tr_grid_h(tr)
        max_y = self._tr_max_scroll_y(tr)
        if max_y <= 1e-6 or tr is None:
            self.tr_scroll_y = 0.0
            return
        total_h = max(grid_h, max(1, len(self._tr_scroll_lanes(tr))) * self._tr_lane_h(tr))
        thumb_h = max(24.0, (grid_h - 4.0) * min(1.0, grid_h / max(1.0, total_h)))
        max_travel = max(1.0, (grid_h - 4.0) - thumb_h)
        ratio = max(0.0, min(1.0, (ly - 2.0 - thumb_h * 0.5) / max_travel))
        self.tr_scroll_y = ratio * max_y

    def _tr_visible_beats(self, track: Node | None = None) -> float:
        _tx, _ty, tw, _th = self._tr_rect
        vscroll_w = TR_VSCROLL_W if self._tr_max_scroll_y(track) > 1e-6 else 0.0
        return max(40.0, tw - TR_LANE_W - vscroll_w) / max(10.0, self.tr_px_per_beat)

    def _set_tr_left_beat(self, val: float, track: Node | None = None) -> None:
        max_left = max(0.0, self._tr_total_beats(track) - self._tr_visible_beats(track))
        self.tr_left_beat = max(0.0, min(max_left, float(val)))

    def _tr_hscroll_from_local_x(self, lx: float) -> None:
        _tx, _ty, tw, _th = self._tr_rect
        tr = self._active_track()
        vscroll_w = TR_VSCROLL_W if self._tr_max_scroll_y(tr) > 1e-6 else 0.0
        grid_w = max(40.0, tw - TR_LANE_W - vscroll_w)
        total_b = self._tr_total_beats(tr)
        vis_b = self._tr_visible_beats(tr)
        max_left = max(0.0, total_b - vis_b)
        if max_left <= 1e-6:
            self.tr_left_beat = 0.0
            return
        thumb_w = max(28.0, (grid_w - 4.0) * min(1.0, vis_b / max(0.01, total_b)))
        max_travel = max(1.0, (grid_w - 4.0) - thumb_w)
        ratio = max(0.0, min(1.0, (lx - 2.0 - thumb_w * 0.5) / max_travel))
        self.tr_left_beat = ratio * max_left

    def _track_collect_selected_payload(self, tr: Node) -> tuple[dict[str, Any] | None, float]:
        """Serialize currently selected clips & automations relative to earliest `start_beat`; return `(payload, max_end_beat)`."""
        g = self.controller.graph
        sel_clips = [dict(cl) for cl in (tr.payload.get("clips") or ()) if str(cl.get("clip_id")) in self._tr_selected_clip_ids]
        sel_autos = [dict(au) for au in (tr.payload.get("automations") or ()) if str(au.get("auto_id")) in self._tr_selected_auto_ids]
        if not sel_clips and not sel_autos:
            return None, 0.0
        min_b = min(
            [float(cl.get("start_beat", 0.0)) for cl in sel_clips]
            + [float(au.get("start_beat", 0.0)) for au in sel_autos]
        )
        max_e = max(
            [float(cl.get("start_beat", 0.0)) + self._clip_core_beats(cl) for cl in sel_clips]
            + [float(au.get("start_beat", 0.0)) + float(au.get("duration_beats", 4.0)) for au in sel_autos]
        )
        clip_entries = [
            {
                "source_node_id": str(cl.get("source_node_id") or cl.get("realization_id") or ""),
                "lane_id": str(cl.get("lane_id") or ""),
                "rel_beat": round(float(cl.get("start_beat", 0.0)) - min_b, 4),
                "channel": str(cl.get("channel") or ""),
                "gain_db": float(cl.get("gain_db", 0.0)),
                "trim_start_sec": float(cl.get("trim_start_sec", 0.0)),
                **({"trim_end_sec": float(cl["trim_end_sec"])} if cl.get("trim_end_sec") is not None else {}),
                **({"fade_in_sec": float(cl["fade_in_sec"])} if cl.get("fade_in_sec") is not None else {}),
                **({"fade_out_sec": float(cl["fade_out_sec"])} if cl.get("fade_out_sec") is not None else {}),
                **({"offset_beats": float(cl["offset_beats"])} if cl.get("offset_beats") is not None else {}),
                **({"voice_node_id": str(cl["voice_node_id"])} if str(cl.get("voice_node_id") or "").strip() else {}),
                "label": str(cl.get("label") or ""),
            }
            for cl in sel_clips
        ]
        auto_entries: list[dict[str, Any]] = []
        for au in sel_autos:
            cnid = str(au.get("curve_node_id") or "")
            pts = list(g.get(cnid).payload.get("points") or ()) if (cnid in g and g.get(cnid).kind == "curve") else []
            unit = str(g.get(cnid).payload.get("unit") or "") if (cnid in g and g.get(cnid).kind == "curve") else ""
            auto_entries.append(
                {
                    "lane_id": str(au.get("lane_id") or ""),
                    "rel_beat": round(float(au.get("start_beat", 0.0)) - min_b, 4),
                    "channel": str(au.get("channel") or "master"),
                    "param": str(au.get("param") or "gain_db"),
                    "duration_beats": float(au.get("duration_beats", 4.0)),
                    "label": str(au.get("label") or ""),
                    "points": [{"beat": float(pt.get("beat", 0.0)), "value": float(pt.get("value", 0.0)), "interp": str(pt.get("interp", "linear"))} for pt in pts],
                    "unit": unit,
                }
            )
        return {"clips": clip_entries, "autos": auto_entries}, max_e

    def _track_copy_selected(self, ctx: Any) -> None:
        tr = self._active_track()
        if tr is None:
            return
        payload, _ = self._track_collect_selected_payload(tr)
        if not payload:
            return
        self._tr_clipboard = payload
        cnt = len(payload["clips"]) + len(payload["autos"])
        try:
            ctx.toast(f"Copied {cnt} track item(s)")
        except Exception:
            pass

    def _track_paste_clipboard(self, ctx: Any, *, offset_beat: float | None = None, from_keyboard: bool = False) -> None:
        tr = self._active_track()
        if tr is None or not tr.is_editable or not self._tr_clipboard:
            return
        tgt_b = self._resolve_track_paste_beat(tr, from_keyboard=from_keyboard) if offset_beat is None else float(offset_beat)
        safe_off = self._resolve_non_overlapping_track_offset(tr, self._tr_clipboard, tgt_b)
        res = self.run_command(
            format_command("track.paste_items", tr.id, items_json=json.dumps(self._tr_clipboard), offset_beat=safe_off),
            ctx=ctx,
        )
        if res.ok:
            self._tr_selected_clip_ids = set(str(x) for x in (res.data.get("clip_ids") or ()))
            self._tr_selected_auto_ids = set(str(x) for x in (res.data.get("auto_ids") or ()))
            self._mark_track_selection_changed()
            self._ensure_track_range_visible(self._active_track(), safe_off, safe_off + self._payload_span_beats(self._tr_clipboard))

    def _track_duplicate_selected(self, ctx: Any, *, from_keyboard: bool = False) -> None:
        tr = self._active_track()
        if tr is None or not tr.is_editable:
            return
        payload, max_e = self._track_collect_selected_payload(tr)
        if not payload:
            return
        sel_min = max(0.0, max_e - self._payload_span_beats(payload))
        tgt_b = self._resolve_track_duplicate_beat(tr, sel_min, max_e)
        safe_off = self._resolve_non_overlapping_track_offset(tr, payload, tgt_b)
        res = self.run_command(
            format_command("track.paste_items", tr.id, items_json=json.dumps(payload), offset_beat=safe_off),
            ctx=ctx,
        )
        if res.ok:
            self._tr_selected_clip_ids = set(str(x) for x in (res.data.get("clip_ids") or ()))
            self._tr_selected_auto_ids = set(str(x) for x in (res.data.get("auto_ids") or ()))
            self._mark_track_selection_changed()
            self._ensure_track_range_visible(self._active_track(), safe_off, safe_off + self._payload_span_beats(payload))

    def _update_track_marquee_selection(self) -> None:
        m = self._tr_marquee
        tr = self._active_track()
        if m is None or tr is None:
            return
        lanes = self._tr_scroll_lanes(tr)
        if not lanes:
            return
        lane_h = self._tr_lane_h(tr)
        x0, x1 = min(m["x0"], m["x1"]), max(m["x0"], m["x1"])
        y0, y1 = min(m["y0"], m["y1"]), max(m["y0"], m["y1"])
        b0 = self.tr_left_beat + (x0 - TR_LANE_W) / max(10.0, self.tr_px_per_beat)
        b1 = self.tr_left_beat + (x1 - TR_LANE_W) / max(10.0, self.tr_px_per_beat)
        lane_idx_map = {str(ln["lane_id"]): i for i, ln in enumerate(lanes)}
        sel_c: set[str] = set(m.get("base_clips") or ()) if m.get("additive") else set()
        sel_a: set[str] = set(m.get("base_autos") or ()) if m.get("additive") else set()
        for cl in tr.payload.get("clips") or ():
            li = lane_idx_map.get(str(cl.get("lane_id")), -1)
            if li < 0:
                continue
            ly0 = li * lane_h - self.tr_scroll_y
            ly1 = ly0 + lane_h
            sb = float(cl.get("start_beat", 0.0))
            lead_b, core_b, tail_b = self._clip_timing_beats(cl)
            if (sb + core_b + tail_b) >= b0 and (sb - lead_b) <= b1 and ly1 >= y0 and ly0 <= y1:
                sel_c.add(str(cl["clip_id"]))
        for au in tr.payload.get("automations") or ():
            li = lane_idx_map.get(str(au.get("lane_id")), -1)
            if li < 0:
                continue
            ly0 = li * lane_h - self.tr_scroll_y
            ly1 = ly0 + lane_h
            sb = float(au.get("start_beat", 0.0))
            db = float(au.get("duration_beats", 4.0))
            if (sb + db) >= b0 and sb <= b1 and ly1 >= y0 and ly0 <= y1:
                sel_a.add(str(au["auto_id"]))
        self._tr_selected_clip_ids = sel_c
        self._tr_selected_auto_ids = sel_a

    def _handle_track_ruler_pointer_down(
        self, ctx: Any, lx: float, _ly: float, btn: str, *, shift_held: bool = False
    ) -> None:
        """Click/drag/right-click on the Track Timeline Ruler (`WRK-047` + `WRK-049`):
        - Left-drag: set Loop Selection range `[start_beat, end_beat)` (bar-snapped, Shift = 1-beat snap)
        - Left-click on Marker pill: open inline Marker Editor
        - Left-click on empty ruler: seek playhead
        - Right-click: add/remove Section Marker
        """
        tr = self._active_track()
        if tr is None:
            return
        px_per_b = max(10.0, self.tr_px_per_beat)
        beat = max(0.0, min(self._tr_total_beats(tr), self.tr_left_beat + lx / px_per_b))
        markers = list(tr.payload.get("markers") or [])

        def _hit_marker() -> dict[str, Any] | None:
            for mk in reversed(markers):
                mb = float(mk.get("beat", 0.0))
                mx = (mb - self.tr_left_beat) * px_per_b
                mlbl = f"▶ {str(mk.get('label', 'Sec'))}"
                pill_w = max(34.0, min(110.0, len(mlbl) * 5.8 + 8.0))
                if mx - 4.0 <= lx <= mx + pill_w + 4.0:
                    return mk
            return None

        hit_mk = _hit_marker()
        if btn == "right":
            if not tr.is_editable:
                ctx.toast("Thaw derived track to edit markers")
                return
            if hit_mk is not None:
                hb = round(float(hit_mk.get("beat", 0.0)), 4)
                self.run_command(format_command("track.remove_marker", tr.id, beat=hb), ctx=ctx)
                if self._tr_selected_marker_beat is not None and abs(self._tr_selected_marker_beat - hb) <= 0.05:
                    self._tr_selected_marker_beat = None
            else:
                bpb = beats_per_bar(str(tr.payload.get("time_sig") or "4/4"))
                snap_b = round(round(beat / max(1.0, bpb)) * max(1.0, bpb), 4)
                used_lbls = {str(m.get("label", "")) for m in markers}
                presets = ("Intro", "Verse", "Chorus", "Solo", "Bridge", "Outro")
                lbl = next((p for p in presets if p not in used_lbls), f"Section {len(markers) + 1}")
                res = self.run_command(format_command("track.add_marker", tr.id, beat=snap_b, label=lbl), ctx=ctx)
                if res.ok:
                    self._tr_selected_marker_beat = snap_b
                    self._render_studio(ctx)
            return
        if btn == "left":
            if hit_mk is not None and tr.is_editable and not shift_held:
                self._tr_selected_marker_beat = round(float(hit_mk.get("beat", 0.0)), 4)
                self._render_studio(ctx)
                return
            self._tr_ruler_drag = {
                "anchor_lx": lx,
                "anchor_beat": beat,
                "moved": False,
                "shift": shift_held,
            }

    def _handle_track_ruler_pointer_move(self, ctx: Any, lx: float) -> None:
        tr = self._active_track()
        rd = self._tr_ruler_drag
        if tr is None or rd is None:
            return
        if not rd.get("moved") and abs(lx - float(rd["anchor_lx"])) < 6.0:
            return
        rd["moved"] = True
        px_per_b = max(10.0, self.tr_px_per_beat)
        total_b = self._tr_total_beats(tr)
        cur_b = max(0.0, min(total_b, self.tr_left_beat + lx / px_per_b))
        anc_b = float(rd["anchor_beat"])
        bpb = beats_per_bar(str(tr.payload.get("time_sig") or "4/4"))
        step = 1.0 if rd.get("shift") else max(1.0, bpb)
        lo_raw, hi_raw = min(anc_b, cur_b), max(anc_b, cur_b)
        s0 = max(0.0, math.floor(lo_raw / step) * step)
        e0 = min(total_b, math.ceil(max(hi_raw, s0 + step * 0.5) / step) * step)
        if e0 <= s0 + 0.25:
            e0 = min(total_b, s0 + step)
        if e0 > s0 + 0.25:
            self._tr_loop_range = (round(s0, 4), round(e0, 4))
            self._tr_loop_enabled = True
            self._apply_track_loop_to_audio(seek_if_outside=False)
            self._render_studio(ctx)

    def _handle_track_pointer_down(
        self, ctx: Any, lx: float, ly: float, btn: str, sx: float, sy: float, *, shift_held: bool = False, clicks: int = 1
    ) -> None:
        self._tr_selected_marker_beat = None
        tr = self._active_track()
        if tr is None:
            return
        lanes = self._tr_scroll_lanes(tr)
        if not lanes:
            return
        lane_h = self._tr_lane_h(tr)
        lane_idx = max(0, min(len(lanes) - 1, int((max(0.0, ly) + self.tr_scroll_y) // lane_h)))
        lane_id = str(lanes[lane_idx]["lane_id"])

        # Left lane header click: check M / S pills first (`WRK-041`), otherwise select & drag-reorder lane (`WRK-026`)
        if lx < TR_LANE_W:
            self._tr_selected_lane_id = lane_id
            lane_obj = lanes[lane_idx]
            ly_in_lane = (max(0.0, ly) + self.tr_scroll_y) - lane_idx * lane_h
            if btn == "left" and 22.0 <= ly_in_lane <= 44.0:
                hit_mute = (TR_LANE_W - 49.0) <= lx <= (TR_LANE_W - 27.0)
                hit_solo = (TR_LANE_W - 26.0) <= lx <= (TR_LANE_W - 4.0)
                if hit_mute or hit_solo:
                    cur_m, cur_s = self._tr_lane_mute_solo(tr, lane_obj)
                    new_m = (not cur_m) if hit_mute else cur_m
                    new_s = (not cur_s) if hit_solo else cur_s
                    if tr.is_editable:
                        if hit_mute:
                            self.run_command(
                                format_command("track.update_lane", tr.id, lane_id=lane_id, mute=new_m),
                                ctx=ctx,
                                toast=False,
                            )
                        else:
                            self.run_command(
                                format_command("track.update_lane", tr.id, lane_id=lane_id, solo=new_s),
                                ctx=ctx,
                                toast=False,
                            )
                    else:
                        ov = self._tr_derived_lane_ms.setdefault(tr.id, {})
                        if new_m or new_s:
                            ov[lane_id] = (new_m, new_s)
                        else:
                            ov.pop(lane_id, None)
                        self._sync_live_audio_if_needed()
                        self._render_studio(ctx)
                    return
            if btn == "right":
                self.open_context_menu(tr.id, sx, sy)
            elif btn == "left":
                self._tr_selected_clip_ids.clear()
                self._tr_selected_auto_ids.clear()
                if tr.is_editable and len(lanes) > 1:
                    self._tr_drag = {
                        "kind": "lane",
                        "lane_id": lane_id,
                    "last_idx": lane_idx,
                }
            return

        beat = max(0.0, self.tr_left_beat + (lx - TR_LANE_W) / max(10.0, self.tr_px_per_beat))
        ly_in_lane = (max(0.0, ly) + self.tr_scroll_y) - lane_idx * lane_h

        # Hit-test automation blocks FIRST using their exact drawn WYSIWYG rect (`BUG-088`)!
        # Over clips, automations sit below the clip's top title bar (`y_off = 22..25`), so top bar -> Clip & purple box -> Auto.
        for au in reversed(list(tr.payload.get("automations") or ())):
            if str(au.get("lane_id")) != lane_id:
                continue
            y_off, ah0, sb, vis_end_b, _over_cl = self._auto_block_visual_rect(tr, au, lane_h)
            if sb <= beat <= vis_end_b and y_off <= ly_in_lane <= y_off + ah0:
                aid = str(au.get("auto_id"))
                self._tr_selected_lane_id = lane_id
                if shift_held and btn == "left":
                    if aid in self._tr_selected_auto_ids:
                        self._tr_selected_auto_ids.discard(aid)
                    else:
                        self._tr_selected_auto_ids.add(aid)
                    return
                if aid not in self._tr_selected_auto_ids:
                    self._tr_selected_auto_ids = {aid}
                    self._tr_selected_clip_ids.clear()
                self._mark_track_selection_changed()
                if btn == "right":
                    cnid = str(au.get("curve_node_id", ""))
                    self.open_context_menu(cnid if cnid in self.controller.graph else tr.id, sx, sy)
                elif btn == "left" and tr.is_editable:
                    total_sel = len(self._tr_selected_clip_ids) + len(self._tr_selected_auto_ids)
                    if total_sel > 1:
                        self._tr_drag = {
                            "kind": "move_group",
                            "clips": sorted(self._tr_selected_clip_ids),
                            "autos": sorted(self._tr_selected_auto_ids),
                            "start_beat": beat,
                            "start_lane_idx": lane_idx,
                            "applied_db": 0.0,
                            "applied_dl": 0,
                        }
                    else:
                        self._start_auto_block_interaction(ctx, tr, au, beat=beat, lane_id=lane_id, clicks=clicks)
                return

        # Hit-test clips on this lane
        for cl in reversed(list(tr.payload.get("clips") or ())):
            if str(cl.get("lane_id")) != lane_id:
                continue
            sb = float(cl.get("start_beat", 0.0))
            lead_b, core_b, tail_b = self._clip_timing_beats(cl)
            if sb - lead_b <= beat <= sb + core_b + tail_b:
                cid = str(cl.get("clip_id"))
                self._tr_selected_lane_id = lane_id
                if shift_held and btn == "left":
                    if cid in self._tr_selected_clip_ids:
                        self._tr_selected_clip_ids.discard(cid)
                    else:
                        self._tr_selected_clip_ids.add(cid)
                    return
                if cid not in self._tr_selected_clip_ids:
                    self._tr_selected_clip_ids = {cid}
                    self._tr_selected_auto_ids.clear()
                self._mark_track_selection_changed()
                if btn == "right":
                    self._tr_ctx_click_beat = round(beat * 4.0) / 4.0
                    self._tr_ctx_click_lane_id = lane_id
                    src_id = str(cl.get("source_node_id", ""))
                    self.open_context_menu(src_id if src_id in self.controller.graph else tr.id, sx, sy)
                elif btn == "left" and tr.is_editable:
                    src_click = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                    if clicks >= 2 and not shift_held and src_click in self.controller.graph and self.controller.graph.get(src_click).kind == "track":
                        self.run_command(format_command("view.focus", src_click, open_editor=True), ctx=ctx, toast=False)
                        return
                    if self._try_track_cut_clip_at(ctx, tr, cl, beat, fine=shift_held):
                        return
                    total_sel = len(self._tr_selected_clip_ids) + len(self._tr_selected_auto_ids)
                    if total_sel > 1:
                        self._tr_drag = {
                            "kind": "move_group",
                            "clips": sorted(self._tr_selected_clip_ids),
                            "autos": sorted(self._tr_selected_auto_ids),
                            "start_beat": beat,
                            "start_lane_idx": lane_idx,
                            "applied_db": 0.0,
                            "applied_dl": 0,
                        }
                    else:
                        trim_drag = self._try_start_track_clip_trim_drag(tr, cl, lx, beat, lead_b, core_b, tail_b)
                        if trim_drag is not None:
                            self._tr_drag = trim_drag
                        else:
                            self._tr_drag = {
                                "kind": "clip",
                                "clip_id": cid,
                                "orig_beat": sb,
                                "start_beat": beat,
                                "last_beat": sb,
                                "last_lane": lane_id,
                            }
                return

        # Left-Drag on empty Track grid draws a marquee multi-selection box & sets insert cursor (`BUG-085`)!
        if btn == "left":
            self._tr_selected_lane_id = lane_id
            self._set_track_cursor_beat(beat)
            base_c = set(self._tr_selected_clip_ids) if shift_held else set()
            base_a = set(self._tr_selected_auto_ids) if shift_held else set()
            self._tr_marquee = {"x0": lx, "y0": ly, "x1": lx, "y1": ly, "additive": bool(shift_held), "base_clips": base_c, "base_autos": base_a}
            if not shift_held:
                self._tr_selected_clip_ids.clear()
                self._tr_selected_auto_ids.clear()
            return

        self._tr_selected_lane_id = lane_id
        self._tr_selected_clip_ids.clear()
        self._tr_selected_auto_ids.clear()
        if btn == "right":
            self._tr_ctx_click_beat = round(beat * 2.0) / 2.0
            self._tr_ctx_click_lane_id = lane_id
            self._set_track_cursor_beat(beat)
            self.open_context_menu(tr.id, sx, sy)

    def _handle_track_pointer_move(self, ctx: Any, lx: float, ly: float) -> None:
        tr = self._active_track()
        if tr is None or not tr.is_editable or not self._tr_drag:
            return
        lanes = self._tr_scroll_lanes(tr)
        if not lanes:
            return
        lane_h = self._tr_lane_h(tr)
        lane_idx = max(0, min(len(lanes) - 1, int((max(0.0, ly) + self.tr_scroll_y) // lane_h)))
        kind = str(self._tr_drag.get("kind") or "clip")
        if kind == "lane":
            if lane_idx != int(self._tr_drag["last_idx"]):
                self._tr_drag["last_idx"] = lane_idx
                self.run_command(
                    format_command("track.move_lane", tr.id, lane_id=str(self._tr_drag["lane_id"]), index=lane_idx),
                    ctx=ctx,
                    toast=False,
                )
            return
        beat = max(0.0, self.tr_left_beat + (lx - TR_LANE_W) / max(10.0, self.tr_px_per_beat))
        if self._handle_track_clip_trim_drag_move(ctx, tr, beat) or self._handle_auto_resize_drag_move(ctx, tr, beat):
            return
        if kind == "move_group":
            raw_db = round((beat - float(self._tr_drag["start_beat"])) * 2.0) / 2.0
            raw_dl = lane_idx - int(self._tr_drag["start_lane_idx"])
            step_db = raw_db - float(self._tr_drag["applied_db"])
            step_dl = raw_dl - int(self._tr_drag["applied_dl"])
            if abs(step_db) > 1e-6 or step_dl != 0:
                res = self.run_command(
                    format_command(
                        "track.move_many",
                        tr.id,
                        clips=",".join(self._tr_drag["clips"]) if self._tr_drag["clips"] else None,
                        autos=",".join(self._tr_drag["autos"]) if self._tr_drag["autos"] else None,
                        dbeat=step_db,
                        dlane=step_dl,
                    ),
                    ctx=ctx,
                    toast=False,
                )
                if res.ok:
                    self._tr_drag["applied_db"] = raw_db
                    self._tr_drag["applied_dl"] = raw_dl
            return
        new_lane = str(lanes[lane_idx]["lane_id"])
        delta_b = beat - float(self._tr_drag["start_beat"])
        new_beat = max(0.0, round((float(self._tr_drag["orig_beat"]) + delta_b) * 2.0) / 2.0)
        if abs(new_beat - float(self._tr_drag["last_beat"])) > 1e-6 or new_lane != str(self._tr_drag["last_lane"]):
            if kind == "auto":
                res = self.run_command(
                    format_command("track.move_auto", tr.id, auto_id=self._tr_drag["auto_id"], beat=new_beat, lane=new_lane),
                    ctx=ctx,
                    toast=False,
                )
                if res.ok:
                    self._tr_drag["last_beat"] = new_beat
                    self._tr_drag["last_lane"] = new_lane
            else:
                self._tr_drag["last_beat"] = new_beat
                self._tr_drag["last_lane"] = new_lane
                self.run_command(
                    format_command("track.move_clip", tr.id, clip_id=self._tr_drag["clip_id"], beat=new_beat, lane=new_lane),
                    ctx=ctx,
                    toast=False,
                )

    def _track_source_score_id(self, track: Node) -> str | None:
        """Return upstream `score` node ID if `track` was derived via `score.to_track` (`SPEC-032`)."""
        orig = track.origin
        if orig is not None and hasattr(orig, "command") and orig.command == "score.to_track":
            sids = orig.inputs.get("score", ())
            if sids:
                return str(sids[0])
        meta_sid = str(track.metadata.get("source_score_id") or "").strip()
        return meta_sid or None

    def _score_mixer_channel_options(self, current_ch: str = "") -> list[tuple[str, str]]:
        """Build `(channel_key, label)` choices from `#project.master` MixBoard for Score staff routing."""
        opts: list[tuple[str, str]] = [("", "Auto")]
        seen: set[str] = {""}
        g = self.controller.graph
        board = self._active_mix_board()
        if board is not None:
            for cid in board.payload.get("channel_ids") or ():
                scid = str(cid)
                if scid in g and g.get(scid).kind == "mix_channel":
                    cn = g.get(scid)
                    ck = str(cn.payload.get("channel_key") or cn.id).strip()
                    if ck and ck not in seen:
                        seen.add(ck)
                        lbl = _display_name(cn)
                        short = lbl if lbl.lower() == ck.lower() else f"{lbl[:10]} ({ck})"
                        opts.append((ck, short))
        cur = (current_ch or "").strip()
        if cur and cur not in seen:
            opts.append((cur, f"{cur} (new)"))
        return opts

    def _render_track_editor(self, ctx: Any, vw: float, vh: float, track: Node) -> None:
        """GPU Multi-Lane Track Arrangement Timeline (`SPEC-017`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph

        cx, cw = self._content_bounds(vw)
        compact = cw < 1100.0
        src_score_id = self._track_source_score_id(track)
        src_score = g.get(src_score_id) if (src_score_id and src_score_id in g and g.get(src_score_id).kind == "score") else None
        is_tr_derived = track.is_derived
        is_tr_stale = g.is_stale(track.id)

        sc.rounded_rect(
            cx, 84, cw, 34, corner_radius=7,
            fill=C.from_hex(0x16140E if is_tr_derived else 0x0F172A),
            border_width=1.0,
            border_color=C.from_hex(0xB45309 if is_tr_derived else 0x1E293B),
        )
        tr_opts = [
            (t.id, (_display_name(t)[:15] + "…") if len(_display_name(t)) > 16 else _display_name(t))
            for t in self._tracks()
        ]
        t_sel_w = 156.0 if compact else 188.0
        t_ren_w = 104.0 if compact else 126.0
        t_sel_r = (cx + 6.0, 87.0, t_sel_w, 28.0)
        nb.dropdown("track_sel", "Track", tr_opts, value=track.id, rect=t_sel_r)
        sc.hit_region(f"node:{track.id}", *t_sel_r, capture_drag=False)

        t_ren_r = (t_sel_r[0] + t_sel_w + 5.0, 87.0, t_ren_w, 28.0)
        nb.text_input("track_rename", "", value=_display_name(track), placeholder="Track name...", rect=t_ren_r)

        bx = t_ren_r[0] + t_ren_w + 5.0
        render_r = (vw - 96.0, 87.0, 84.0, 28.0)
        play_tr_r = (render_r[0] - 80.0, 87.0, 74.0, 28.0)

        if is_tr_derived:
            # Derived Track provenance controls (`BUG-043` / `SPEC-032`): jump back to Score, Sync if stale, or Thaw!
            nb.button("btn_new_track", "+ Track", accent=C.from_hex(0x38BDF8), rect=(bx, 87.0, 62.0, 28.0))
            bx += 67.0
            if src_score is not None:
                sc_lbl = f"♬ {_display_name(src_score)[:14]}"
                sc_w = min(148.0, max(90.0, len(sc_lbl) * 6.8 + 18.0))
                nb.button("btn_tr_open_source_score", sc_lbl, accent=C.from_hex(0xD97706), rect=(bx, 87.0, sc_w, 28.0))
                bx += sc_w + 5.0
            nb.button(
                "btn_tr_recompute",
                "↻ Sync!" if is_tr_stale else "↻ Sync",
                accent=C.from_hex(0xEF4444 if is_tr_stale else 0x0EA5E9),
                rect=(bx, 87.0, 66.0, 28.0),
            )
            bx += 71.0
            nb.button("btn_tr_thaw", "Thaw", accent=C.from_hex(0xF59E0B), rect=(bx, 87.0, 54.0, 28.0))
            q_cnt_tr = self.render_queue_count()
            for wid, lbl, acc, rect in [
                (
                    "btn_play_track",
                    "⏳ Load" if self._play_loading else ("■ Stop" if (self.is_playing and self.play_mode == "track") else "▶ Track"),
                    0xF59E0B if self._play_loading else (0xEF4444 if (self.is_playing and self.play_mode == "track") else 0x22C55E),
                    play_tr_r,
                ),
                (
                    "btn_tr_render",
                    f"✦ +Q ({q_cnt_tr})" if q_cnt_tr > 0 else "✦ Render",
                    0x7C3AED if q_cnt_tr > 0 else 0xA855F7,
                    render_r,
                ),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)
        else:
            for wid, lbl, acc, w in [
                ("btn_new_track", "+ Track", 0x38BDF8, 66.0),
                ("btn_tr_add_inst", "+ Inst", 0x0EA5E9, 60.0),
            ]:
                r = (bx, 87.0, w, 28.0)
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
                bx += w + 5.0
            bx = self._render_track_add_chords_btn(nb, C, track, bx, compact)

            # Track Loop Selection toggle + clear (`WRK-049`)
            bpb_tb = max(1.0, beats_per_bar(str(track.payload.get("time_sig") or "4/4")))
            if self._tr_loop_range is not None:
                lb0, lb1 = self._tr_loop_range
                b_s = int(round(lb0 / bpb_tb)) + 1
                b_e = max(b_s, int(round(lb1 / bpb_tb)))
                lp_lbl = f"↻ B{b_s}–B{b_e}"
                lp_w = max(76.0, len(lp_lbl) * 6.5 + 16.0)
                lp_acc = 0x0891B2 if self._tr_loop_enabled else 0x475569
                nb.button("btn_tr_loop_toggle", lp_lbl, accent=C.from_hex(lp_acc), rect=(bx, 87.0, lp_w, 28.0))
                bx += lp_w + 3.0
                nb.button("btn_tr_sel_range", "Sel", accent=C.from_hex(0x0369A1), rect=(bx, 87.0, 36.0, 28.0))
                bx += 39.0
                nb.button("btn_tr_loop_clear", "×", accent=C.from_hex(0x334155), rect=(bx, 87.0, 24.0, 28.0))
                bx += 29.0
            else:
                nb.button("btn_tr_loop_toggle", "↻ Loop", accent=C.from_hex(0x334155), rect=(bx, 87.0, 66.0, 28.0))
                bx += 71.0

            # Right side: Automation Preset + Auto + Play Track + Render Mix (Clips & nested Tracks added via green `+` in DAG!)
            auto_r = (play_tr_r[0] - 60.0, 87.0, 54.0, 28.0)
            pre_w = 112.0 if compact else 142.0
            pre_r = (auto_r[0] - pre_w - 4.0, 87.0, pre_w, 28.0)
            # Track View Switcher (`Timeline | Roll | Sheet`) + `✦ Freeze (N)` (`SPEC-063`)
            bx = self._render_track_view_controls(ctx, track, bx=bx, limit_x=pre_r[0] - 4.0, compact=compact)
            # Track Bar Shift / Insert buttons (`SPEC-043` / `BUG-085`): promote `+4b @B<N>` when mid-song cursor is set!
            cur_ins_b = getattr(self, "_tr_cursor_beat", None)
            ins_btns = [("btn_tr_ins_intro", "+4b Intro", 0x0F766E), ("btn_tr_ins_cur", "+4b @Cur", 0x0369A1)]
            if cur_ins_b is not None and float(cur_ins_b) > 0.25:
                ins_btns = [("btn_tr_ins_cur", f"+4b @B{int(float(cur_ins_b) // bpb_tb) + 1}", 0xD97706), ins_btns[0]]
            for wid, lbl, acc in ins_btns:
                if bx + 78.0 <= pre_r[0] - 4.0:
                    nb.button(wid, lbl, accent=C.from_hex(acc), rect=(bx, 87.0, 74.0, 28.0))
                    bx += 78.0
            pre_opts, cur_auto_k = self._tr_auto_dropdown_options(track)
            nb.dropdown("tr_auto_preset_sel", "", pre_opts, value=cur_auto_k, rect=pre_r)
            q_cnt_tr2 = self.render_queue_count()
            for wid, lbl, acc, rect in [
                ("btn_tr_add_auto", "+ Auto", 0x818CF8, auto_r),
                (
                    "btn_play_track",
                    "⏳ Load" if self._play_loading else ("■ Stop" if (self.is_playing and self.play_mode == "track") else "▶ Track"),
                    0xF59E0B if self._play_loading else (0xEF4444 if (self.is_playing and self.play_mode == "track") else 0x22C55E),
                    play_tr_r,
                ),
                (
                    "btn_tr_render",
                    f"✦ +Q ({q_cnt_tr2})" if q_cnt_tr2 > 0 else "✦ Render",
                    0x7C3AED if q_cnt_tr2 > 0 else 0xA855F7,
                    render_r,
                ),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        # --- Multi-Lane Timeline Card ---
        tx, ty, tw = cx, 124.0, cw
        th = max(230.0, vh - ty - 84.0)
        self._tr_rect = (tx, ty, tw, th)
        sc.rounded_rect(
            tx, ty, tw, th, corner_radius=8,
            fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        if self.track_view_mode == "roll":
            self._render_track_roll_body(ctx, track, tx=tx, ty=ty, tw=tw, th=th)
            return
        if self.track_view_mode == "sheet":
            self._render_track_sheet_body(ctx, track, tx=tx, ty=ty, tw=tw, th=th)
            return
        sc.rounded_rect(tx, ty, tw, TR_HEADER_H, fill=C.from_hex(0x111827))

        lanes = list(track.payload.get("lanes") or [])
        clips = list(track.payload.get("clips") or [])
        autos = list(track.payload.get("automations") or [])
        if lanes and (not self._tr_selected_lane_id or not any(ln.get("lane_id") == self._tr_selected_lane_id for ln in lanes)):
            self._tr_selected_lane_id = str(lanes[0]["lane_id"])

        total_beats = self._tr_total_beats(track)
        base_ts = str(track.payload.get("time_sig") or "4/4")
        meter_changes = list(track.payload.get("meter_changes") or ())
        length_bars_tr = max(1, int(round(float(track.payload.get("length_bars", 8.0)))))
        self._set_tr_scroll_y(self.tr_scroll_y, track)
        self._set_tr_left_beat(self.tr_left_beat, track)

        # Header left summary + Time Signature & Mid-Track Meter Change controls (`WRK-027`)
        meter_opts = [(ts, ts) for ts in TIME_SIG_PRESETS]
        if base_ts not in TIME_SIG_PRESETS:
            meter_opts.insert(0, (base_ts, base_ts))
        mc_note = f" +{len(meter_changes)}Δ" if meter_changes else ""
        der_note = (" · ƒ SCORE (STALE!)" if is_tr_stale else " · ƒ DERIVED (Score)") if is_tr_derived else ""
        hdr_title = self._trunc(
            f"Arrangement · {len(lanes)}L · {len(clips)}c · {length_bars_tr}b · {self._format_track_duration(track)}{mc_note}{der_note}",
            max(80.0, tw - 694.0), 11.0, bold=True,
        )
        sc.text(tx + 10, ty + 7, hdr_title, font_size=11.0, bold=True, color=C.from_hex(0xEF4444 if (is_tr_derived and is_tr_stale) else (0xFBBF24 if is_tr_derived else 0xE2E8F0)))

        # Track `+ Phrase` (at cursor/lane) + `✂ Cut` tool toggle + Live Mic button + Meter controls
        mx_ctrl = tx + tw - 468.0
        self._render_track_header_tools(nb, C, mx_ctrl, ty)
        mic_rec_now = self.mic.is_recording
        nb.button("btn_mic_modal", "● Mic" if mic_rec_now else "◉ Mic", accent=C.from_hex(0xDC2626 if mic_rec_now else (0x0F766E if self.mic.is_monitoring else 0x334155)), rect=(mx_ctrl - 68.0, ty + 3.0, 62.0, 22.0))
        if tw >= 720.0:
            self._render_track_meter_widget(nb, base_ts, meter_opts, (mx_ctrl, ty + 3.0, 56.0, 22.0))
            sc.text(mx_ctrl + 62.0, ty + 8.0, "@B", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            nb.text_input("tr_meter_bar_in", "", value=self._tr_meter_bar_str, rect=(mx_ctrl + 78.0, ty + 3.0, 34.0, 22.0))
            mc_opts = [(ts, ts) for ts in TIME_SIG_PRESETS]
            if self._tr_meter_change_ts not in TIME_SIG_PRESETS:
                mc_opts.insert(0, (self._tr_meter_change_ts, self._tr_meter_change_ts))
            nb.dropdown("tr_meter_change_sel", "", mc_opts, value=self._tr_meter_change_ts, rect=(mx_ctrl + 115.0, ty + 3.0, 56.0, 22.0))
            nb.button("btn_tr_add_meter", "+M", accent=C.from_hex(0x7C3AED), rect=(mx_ctrl + 174.0, ty + 3.0, 28.0, 22.0))
            nb.button("btn_tr_rm_meter", "×M", accent=C.from_hex(0x475569), rect=(mx_ctrl + 205.0, ty + 3.0, 28.0, 22.0))

        sc.text(tx + tw - 224, ty + 8, f"{length_bars_tr}b", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
        for wid, lbl, rect in [
            ("btn_tr_bars_dec", "−b", (tx + tw - 196.0, ty + 3.0, 28.0, 22.0)),
            ("btn_tr_bars_inc", "+b", (tx + tw - 164.0, ty + 3.0, 28.0, 22.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(0x334155), rect=rect)
        sc.text(tx + tw - 130, ty + 8, f"{self.tr_px_per_beat:.0f}px", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
        for wid, lbl, rect in [
            ("btn_tr_zoom_out", "−", (tx + tw - 92.0, ty + 3.0, 40.0, 22.0)),
            ("btn_tr_zoom_in", "+", (tx + tw - 48.0, ty + 3.0, 40.0, 22.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(0x475569), rect=rect)

        grid_h = self._tr_grid_h(track)
        scroll_lanes = self._tr_scroll_lanes(track)
        lane_h = self._tr_lane_h(track)
        max_scroll_y = self._tr_max_scroll_y(track)
        has_vscroll = max_scroll_y > 1e-6
        vscroll_w = TR_VSCROLL_W if has_vscroll else 0.0
        grid_x = tx + TR_LANE_W
        grid_w = max(40.0, tw - TR_LANE_W - vscroll_w)
        grid_right = grid_x + grid_w
        ruler_top = ty + TR_HEADER_H
        chord_top = ruler_top + TR_RULER_H

        # Compute variable-meter bar grid once for BOTH the dedicated top Bar/Meter Ruler (`BUG-031`) and lanes
        min_bpb = min(
            [beats_per_bar(base_ts)] + [beats_per_bar(m.get("time_sig", "4/4")) for m in meter_changes]
        )
        grid_bars_n = max(length_bars_tr, int(math.ceil(total_beats / max(0.5, min_bpb))) + 1)
        bar_grid = compute_track_bar_grid(grid_bars_n, base_ts, meter_changes)

        # Dedicated top Bar & Meter Ruler strip (`TR_RULER_H = 18 px`) — ALWAYS above lanes & clips (`BUG-031`)!
        sc.rounded_rect(tx + 1, ruler_top, tw - 2, TR_RULER_H, corner_radius=0, fill=C.from_hex(0x0D1526))
        sc.rounded_rect(tx + 1, chord_top - 1.0, tw - 2, 1.0, fill=C.from_hex(0x334155))
        sc.text(tx + 9, ruler_top + 4.0, f"Lanes · {base_ts}", font_size=9.0, mono=True, color=C.from_hex(0x64748B))
        sc.push_clip(grid_x, ruler_top, grid_w - 1, TR_RULER_H)
        for bg in bar_grid:
            b_start = float(bg["start_beat"])
            if b_start > total_beats + 0.01:
                break
            bx_bar = grid_x + (b_start - self.tr_left_beat) * self.tr_px_per_beat
            if bx_bar > grid_right:
                break
            if bx_bar < grid_x - 60.0:
                continue
            is_mid_change = bool(bg["is_change"]) and int(bg["bar"]) > 1
            if bx_bar >= grid_x - 2.0:
                sc.rounded_rect(
                    bx_bar, ruler_top, 2.0 if is_mid_change else 1.5, TR_RULER_H,
                    fill=C.from_hex(0xA855F7 if is_mid_change else 0x334155),
                )
            bar_lbl = f"B{bg['bar']} {bg['time_sig']}" if bg["is_change"] else f"B{bg['bar']}"
            if is_mid_change:
                pill_w = max(44.0, len(bar_lbl) * 6.2 + 8.0)
                sc.rounded_rect(bx_bar + 2.0, ruler_top + 2.0, pill_w, 14.0, corner_radius=3.0, fill=C.from_hex(0x6B21A8))
                sc.text(bx_bar + 5.0, ruler_top + 3.5, bar_lbl, font_size=9.0, mono=True, bold=True, color=C.from_hex(0xF3E8FF))
            else:
                sc.text(bx_bar + 4.0, ruler_top + 3.5, bar_lbl, font_size=9.0, mono=True, color=C.from_hex(0x94A3B8 if bg["is_change"] else 0x64748B))
        # Loop Selection Bracket on Track Ruler (`WRK-049`)
        if self._tr_loop_range is not None:
            lb0, lb1 = self._tr_loop_range
            lx0 = grid_x + (lb0 - self.tr_left_beat) * self.tr_px_per_beat
            lx1 = grid_x + (lb1 - self.tr_left_beat) * self.tr_px_per_beat
            if lx1 >= grid_x and lx0 <= grid_right:
                cx0 = max(grid_x, lx0)
                cx1 = min(grid_right, lx1)
                if cx1 > cx0 + 1.0:
                    fill_lp = C(34, 211, 238, 72) if self._tr_loop_enabled else C(100, 116, 139, 55)
                    cap_lp = C.from_hex(0x22D3EE if self._tr_loop_enabled else 0x64748B)
                    sc.rounded_rect(cx0, ruler_top, cx1 - cx0, TR_RULER_H, fill=fill_lp)
                    sc.rounded_rect(cx0, ruler_top, cx1 - cx0, 2.5, fill=cap_lp)
                    if grid_x <= lx0 <= grid_right:
                        sc.rounded_rect(lx0, ruler_top, 2.5, TR_RULER_H, fill=cap_lp)
                    if grid_x <= lx1 <= grid_right:
                        sc.rounded_rect(lx1 - 2.5, ruler_top, 2.5, TR_RULER_H, fill=cap_lp)
        # Section Marker flags on Track Ruler (`WRK-047`)
        tr_markers = list(track.payload.get("markers") or ())
        mk_palette = (0xF59E0B, 0x10B981, 0x38BDF8, 0xEC4899, 0xA855F7, 0xF97316)
        for m_idx, mk in enumerate(tr_markers):
            mb = float(mk.get("beat", 0.0))
            mx = grid_x + (mb - self.tr_left_beat) * self.tr_px_per_beat
            if mx < grid_x - 80.0 or mx > grid_right:
                continue
            col_hex = mk_palette[m_idx % len(mk_palette)]
            raw_c = str(mk.get("color") or "").strip().lstrip("#")
            if len(raw_c) == 6:
                try:
                    col_hex = int(raw_c, 16)
                except ValueError:
                    pass
            mlbl = f"▶ {str(mk.get('label', 'Sec'))}"
            pill_w = max(34.0, min(110.0, len(mlbl) * 5.8 + 8.0))
            is_sel_mk = self._tr_selected_marker_beat is not None and abs(self._tr_selected_marker_beat - mb) <= 0.05
            sc.rounded_rect(
                mx, ruler_top + 1.5, pill_w, 15.0, corner_radius=3.0,
                fill=C.from_hex(col_hex),
                border_width=1.6 if is_sel_mk else 0.0,
                border_color=C.from_hex(0xF8FAFC) if is_sel_mk else C(0, 0, 0, 0),
            )
            sc.text(
                mx + 4.0, ruler_top + 3.0,
                self._trunc(mlbl, pill_w - 6.0, 8.8, bold=True),
                font_size=8.8, bold=True, color=C.from_hex(0x0B1120),
            )
        sc.pop_clip()
        sc.hit_region("track_ruler", grid_x, ruler_top, grid_w, TR_RULER_H, capture_drag=True, cursor="ew-resize")
        chord_h = self._render_pinned_chord_lane(ctx, track, tx=tx, chord_top=chord_top, tw=tw, vscroll_w=vscroll_w, grid_x=grid_x, grid_w=grid_w, grid_right=grid_right, bar_grid=bar_grid, total_beats=total_beats)
        view_top, view_bot = chord_top + chord_h, chord_top + chord_h + grid_h
        sc.push_clip(tx + 1, view_top, tw - 2 - vscroll_w, grid_h)
        lane_ms_map: dict[str, tuple[bool, bool]] = {str(ln["lane_id"]): self._tr_lane_mute_solo(track, ln) for ln in scroll_lanes}
        any_lane_solo = any(s for _m, s in lane_ms_map.values())
        silenced_lanes: set[str] = {lid for lid, (m_f, s_f) in lane_ms_map.items() if m_f or (any_lane_solo and not s_f)}
        lane_y_map: dict[str, float] = {}
        for idx, ln in enumerate(scroll_lanes):
            lid = str(ln["lane_id"])
            ly = view_top + idx * lane_h - self.tr_scroll_y
            if ly + lane_h < view_top or ly > view_bot:
                continue
            lane_y_map[lid] = ly
            is_sel_lane = lid == self._tr_selected_lane_id
            is_l_mut, is_l_sol = lane_ms_map[lid]
            is_l_silenced = lid in silenced_lanes
            sc.rounded_rect(
                tx + 1, ly, TR_LANE_W - 2, lane_h - 2,
                fill=C.from_hex(0x0C1322 if is_l_silenced else (0x16243D if is_sel_lane else 0x111827)),
                border_width=1.0 if is_sel_lane else 0.5,
                border_color=C.from_hex(0x38BDF8 if is_sel_lane else 0x1E293B),
            )
            lbl_l = self._trunc(str(ln.get("label", lid)), TR_LANE_W - 16.0, 10.5, bold=True)
            sc.text(
                tx + 8, ly + 6, lbl_l, font_size=10.5, bold=True,
                color=C.from_hex(0x64748B if is_l_silenced else (0xF8FAFC if is_sel_lane else 0xCBD5E1)),
            )
            ch_l = self._trunc(f"ch:{ln.get('default_channel', 'main')}", TR_LANE_W - 60.0, 9.0, mono=True)
            sc.text(
                tx + 8, ly + 27, ch_l, font_size=9.0, mono=True,
                color=C.from_hex(0x475569 if is_l_silenced else (0x38BDF8 if is_sel_lane else 0x64748B)),
            )
            # Lane Mute (`M`) & Solo (`S`) toggle pills (`WRK-041`)
            m_x = tx + TR_LANE_W - 48.0
            s_x = tx + TR_LANE_W - 25.0
            ms_y = ly + 23.0
            sc.rounded_rect(
                m_x, ms_y, 20.0, 20.0, corner_radius=4.0,
                fill=C.from_hex(0xDC2626 if is_l_mut else 0x1E293B),
                border_width=0.6, border_color=C.from_hex(0xF87171 if is_l_mut else 0x334155),
            )
            sc.text(m_x + 5.5, ms_y + 4.0, "M", font_size=9.5, mono=True, bold=True, color=C.from_hex(0xF8FAFC if is_l_mut else 0x94A3B8))
            sc.rounded_rect(
                s_x, ms_y, 20.0, 20.0, corner_radius=4.0,
                fill=C.from_hex(0xD97706 if is_l_sol else 0x1E293B),
                border_width=0.6, border_color=C.from_hex(0xFBBF24 if is_l_sol else 0x334155),
            )
            sc.text(s_x + 6.0, ms_y + 4.0, "S", font_size=9.5, mono=True, bold=True, color=C.from_hex(0xF8FAFC if is_l_sol else 0x94A3B8))

            sc.rounded_rect(
                grid_x, ly, grid_w, lane_h - 2,
                fill=C.from_hex(0x070B14 if is_l_silenced else (0x0E1729 if idx % 2 == 0 else 0x0A111F)),
            )

        # Clipped variable-meter beat grid, clips & automation ramps (`WRK-027`)
        sc.push_clip(grid_x, view_top, grid_w - 1, grid_h)
        for bg in bar_grid:
            b_start = float(bg["start_beat"])
            b_dur = float(bg["dur_beats"])
            b_step = float(bg["beat_step"])
            if b_start > total_beats + 0.01:
                break
            bx_bar = grid_x + (b_start - self.tr_left_beat) * self.tr_px_per_beat
            if bx_bar > grid_right:
                break
            b_end_x = grid_x + (b_start + b_dur - self.tr_left_beat) * self.tr_px_per_beat
            if b_end_x < grid_x - 2.0:
                continue
            is_mid_change = bool(bg["is_change"]) and int(bg["bar"]) > 1
            sub_b = b_step
            while sub_b < b_dur - 1e-4:
                bx_s = grid_x + (b_start + sub_b - self.tr_left_beat) * self.tr_px_per_beat
                if grid_x <= bx_s <= grid_right:
                    sc.rounded_rect(bx_s, view_top, 1.0, grid_h, fill=C.from_hex(0x172033))
                sub_b += b_step
            if bx_bar >= grid_x - 2.0:
                sc.rounded_rect(
                    bx_bar, view_top, 2.0 if is_mid_change else 1.5, grid_h,
                    fill=C.from_hex(0xA855F7 if is_mid_change else 0x334155),
                )

        # Draw clips (with distinct translucent Lead-In `esihäntä` and Tail `häntä` regions + boundary markers!)
        palette = [0x0284C7, 0x059669, 0x7C3AED, 0xD97706, 0x0EA5E9]
        wf_col = C(240, 249, 255, 115)
        wf_tail_col = C(226, 232, 240, 62)
        repeat_counts = compute_clip_repeat_counts(clips)
        for idx, cl in enumerate(clips):
            lid = str(cl.get("lane_id", ""))
            if lid not in lane_y_map:
                continue
            ly = lane_y_map[lid]
            sb = float(cl.get("start_beat", 0.0))
            lead_b, core_b, tail_b = self._clip_timing_beats(cl)
            db = core_b + tail_b
            cx_core = grid_x + (sb - self.tr_left_beat) * self.tr_px_per_beat
            cw_lead = lead_b * self.tr_px_per_beat
            cw_core = max(18.0, core_b * self.tr_px_per_beat)
            cw_tail = tail_b * self.tr_px_per_beat
            cx_lead = cx_core - cw_lead
            cx_core_end = cx_core + cw_core
            cx_tail_end = cx_core_end + cw_tail
            if cx_tail_end < grid_x or cx_lead > grid_right:
                continue
            src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            src_node = g.get(src_id) if (src_id and src_id in g) else None
            is_nested_tr = src_node is not None and src_node.kind == "track"
            q_st = self.render_node_status(src_id) if src_id else None
            q_pos = self.render_queue_position(src_id) if q_st == "queued" else -1
            is_pending = src_node is not None and src_node.kind == "realization" and bool(src_node.payload.get("pending"))
            stale = src_id in g and g.is_stale(src_id)
            is_sel = str(cl.get("clip_id")) in self._tr_selected_clip_ids
            is_missing = src_node is None
            is_clip_silenced = lid in silenced_lanes
            if is_missing:
                col, bdr_col = 0x7F1D1D, 0xF87171
            elif is_clip_silenced:
                col, bdr_col = 0x1E293B, 0x475569
            elif q_st == "rendering":
                col, bdr_col = 0x6D28D9, 0xE9D5FF
            elif q_st == "queued":
                col, bdr_col = 0x1D4ED8, 0x7DD3FC
            elif is_pending:
                col, bdr_col = 0x334155, 0x94A3B8
            elif stale:
                col, bdr_col = 0xB45309, 0xFCD34D
            elif is_nested_tr:
                col, bdr_col = 0x0F766E, 0x2DD4BF
            else:
                col, bdr_col = palette[idx % len(palette)], 0x7DD3FC
            ch0 = max(24.0, lane_h - 18.0)

            # 1) Translucent Lead-In ("esihäntä") before musical downbeat `sb`
            if cw_lead >= 2.0:
                sc.rounded_rect(
                    cx_lead, ly + 11.0, cw_lead + 3.0, max(16.0, ch0 - 6.0), corner_radius=4.0,
                    fill=C(13, 148, 136, 78),
                    border_width=1.0,
                    border_color=C.from_hex(0x2DD4BF),
                )

            # 2) Translucent Tail ("häntä") after musical core end
            if cw_tail >= 2.0:
                sc.rounded_rect(
                    cx_core_end - 3.0, ly + 11.0, cw_tail + 3.0, max(16.0, ch0 - 6.0), corner_radius=4.0,
                    fill=C(100, 116, 139, 76),
                    border_width=1.0,
                    border_color=C.from_hex(0xF59E0B),
                )

            # 3) Solid Musical Core Body `[cx_core, cx_core_end]`
            sc.rounded_rect(
                cx_core, ly + 8.0, cw_core, ch0, corner_radius=6.0,
                fill=C.from_hex(col),
                border_width=2.0 if (is_sel or q_st) else 1.0,
                border_color=C.from_hex(0xF8FAFC if is_sel else bdr_col),
            )

            # Peak waveform silhouette across full audio span (`[cx_lead, cx_tail_end]`), dimmed in lead-in & tail!
            full_w = max(1.0, cx_tail_end - cx_lead)
            if src_id in g and g.get(src_id).kind == "realization" and full_w >= 48.0:
                sha = str(g.get(src_id).payload.get("audio_sha256", ""))
                peaks = self._get_clip_peaks(sha)
                if peaks:
                    src_dur_w = float(Decimal(str(g.get(src_id).payload.get("duration_sec", "0"))))
                    ts_w = float(cl.get("trim_start_sec", 0.0) or 0.0)
                    te_w = float(cl["trim_end_sec"]) if cl.get("trim_end_sec") is not None else src_dur_w
                    if src_dur_w > 0.01 and (ts_w > 1e-4 or te_w < src_dur_w - 1e-4):
                        p_i0 = max(0, min(len(peaks) - 1, int(round((ts_w / src_dur_w) * len(peaks)))))
                        p_i1 = max(p_i0 + 1, min(len(peaks), int(round((te_w / src_dur_w) * len(peaks)))))
                        peaks = peaks[p_i0:p_i1]
                    n_bars = min(len(peaks), max(8, int((full_w - 8.0) // 6.0)))
                    bar_step = (full_w - 8.0) / max(1, n_bars)
                    bar_w = max(1.5, bar_step - 1.5)
                    wf_top = ly + 32.0
                    wf_h = max(10.0, ch0 - 30.0)
                    wf_mid = wf_top + wf_h * 0.5
                    base_x = cx_lead + 4.0
                    bi_start = max(0, int(math.floor((grid_x - base_x) / max(1e-6, bar_step))))
                    bi_end = min(n_bars, int(math.ceil((grid_right - base_x) / max(1e-6, bar_step))) + 1)
                    n_peaks = len(peaks)
                    for bi in range(bi_start, bi_end):
                        bx_p = base_x + bi * bar_step
                        in_core = cx_core <= bx_p <= cx_core_end
                        pk = peaks[(bi * n_peaks) // n_bars]
                        bh = max(2.0, wf_h * 0.85 * pk)
                        sc.rounded_rect(
                            bx_p,
                            wf_mid - bh * 0.5,
                            bar_w,
                            bh,
                            fill=wf_col if in_core else wf_tail_col,
                        )

            self._draw_clip_trim_and_fades(sc, C, cl, cx_lead, cx_core, cx_core_end, cx_tail_end, ly, ch0, is_sel)
            # 4) Crisp vertical boundary markers for Lead-In downbeat & Tail start!
            if cw_lead >= 2.0 and grid_x <= cx_core <= grid_right:
                sc.rounded_rect(cx_core - 1.0, ly + 6.0, 2.0, ch0 + 4.0, fill=C.from_hex(0x2DD4BF))
                if cw_lead >= 26.0:
                    lead_s_disp = lead_b * 60.0 / max(30.0, self._get_bpm())
                    sc.text(cx_lead + 4.0, ly + 14.0, f"-{lead_s_disp:.1f}s", font_size=8.5, mono=True, color=C.from_hex(0x99F6E4))
            if cw_tail >= 2.0 and grid_x <= cx_core_end <= grid_right:
                sc.rounded_rect(cx_core_end - 1.0, ly + 6.0, 2.0, ch0 + 4.0, fill=C.from_hex(0xFBBF24))
                if cw_tail >= 30.0:
                    tail_s_disp = tail_b * 60.0 / max(30.0, self._get_bpm())
                    sc.text(cx_core_end + 4.0, ly + 14.0, f"+{tail_s_disp:.1f}s", font_size=8.5, mono=True, color=C.from_hex(0xFDE68A))

            is_draft_cl = src_node is not None and src_node.kind == "phrase"
            cl_lbl = ("✎ " if is_draft_cl else ("▤ " if is_nested_tr else "")) + self._clip_display_label(cl)
            if len(cl_lbl) > max(6, int(cw_core // 7)):
                cl_lbl = cl_lbl[: max(5, int(cw_core // 7) - 1)] + "…"
            sc.text(cx_core + 7.0, ly + 12.0, cl_lbl, font_size=10.5, bold=True, color=C.from_hex(0x94A3B8 if is_clip_silenced else 0xF8FAFC))
            self._draw_clip_repeat_badge(sc, C, cx_core, ly, cw_core, repeat_counts.get(str(cl.get("clip_id")), 1))
            if cw_core >= 58.0:
                if is_missing:
                    sub_t = "⚠ Missing Take (Sync!)"
                elif is_draft_cl:
                    sub_t = f"{core_b:.1f}b · Draft ({cl.get('channel') or 'piano'})"
                elif is_nested_tr and src_node is not None:
                    n_sub = len(src_node.payload.get("clips") or ())
                    ch_ov = str(cl.get("channel") or "").strip()
                    ch_txt = f"ch: {ch_ov}" if ch_ov else f"nested · {n_sub}c"
                    sub_t = f"{core_b:.1f}b · {ch_txt}"
                else:
                    sub_t = (
                        "◌ RENDERING..."
                        if q_st == "rendering"
                        else (
                            f"↻ QUEUED #{q_pos}"
                            if q_st == "queued"
                            else ("○ EMPTY" if is_pending else f"{core_b:.1f}b · {cl.get('channel', '')}")
                        )
                    )
                sc.text(
                    cx_core + 7.0, ly + 26.0, sub_t, font_size=9.0, mono=True,
                    color=C.from_hex(0xFECACA if is_missing else (0x99F6E4 if is_nested_tr else 0xE0F2FE)),
                )

        # Draw automation blocks with sloped ramp preview & selection state (`SPEC-018` + `BUG-088` split-band WYSIWYG)
        for au in autos:
            lid = str(au.get("lane_id", ""))
            if lid not in lane_y_map:
                continue
            ly = lane_y_map[lid]
            y_off, ah0, sb, _vis_end_b, _over_cl = self._auto_block_visual_rect(track, au, lane_h)
            db = float(au.get("duration_beats", 4.0))
            ax0 = grid_x + (sb - self.tr_left_beat) * self.tr_px_per_beat
            aw0 = max(28.0, db * self.tr_px_per_beat)
            if ax0 + aw0 < grid_x or ax0 > grid_right:
                continue
            ay0 = ly + y_off
            is_sel_au = str(au.get("auto_id")) in self._tr_selected_auto_ids
            sc.rounded_rect(
                ax0, ay0, aw0, ah0, corner_radius=5.0,
                fill=C(49, 24, 89, 224),
                border_width=2.0 if is_sel_au else 1.2,
                border_color=C.from_hex(0xF8FAFC if is_sel_au else 0xA855F7),
            )
            sc.text(ax0 + 6.0, ay0 + 3.0, str(au.get("label") or f"{au.get('channel')}.{au.get('param')}")[:20], font_size=9.0, mono=True, bold=True, color=C.from_hex(0xE9D5FF))
            # Render real multi-breakpoint automation curve polyline inside block (`SPEC-028`)
            cnid = str(au.get("curve_node_id") or "")
            pts = sorted(
                list(g.get(cnid).payload.get("points") or ()) if (cnid in g and g.get(cnid).kind == "curve") else [],
                key=lambda pt: float(pt.get("beat", 0.0)),
            )
            ramp_top = ay0 + 16.0
            ramp_h = max(8.0, ah0 - 20.0)
            if pts:
                vals = [float(pt.get("value", 0.0)) for pt in pts]
                lo_v, hi_v = min(vals), max(vals)
                if abs(hi_v - lo_v) < 1e-4:
                    lo_v, hi_v = lo_v - 1.0, hi_v + 1.0
                span_v = hi_v - lo_v
                c_dur = max(0.01, float(db))
                poly_pts: list[tuple[float, float]] = []
                for pi, pt in enumerate(pts):
                    pb = max(0.0, min(c_dur, float(pt.get("beat", 0.0))))
                    pv = float(pt.get("value", 0.0))
                    px_p = ax0 + 6.0 + (pb / c_dur) * max(4.0, aw0 - 12.0)
                    py_p = ramp_top + ramp_h * (1.0 - (pv - lo_v) / span_v)
                    if pi > 0 and str(pts[pi - 1].get("interp", "linear")).lower() == "step":
                        poly_pts.append((px_p, poly_pts[-1][1]))
                    poly_pts.append((px_p, py_p))
                if len(poly_pts) >= 2:
                    sc.polyline(poly_pts, stroke_width=2.0, color=C.from_hex(0xD8B4FE))
                for px_p, py_p in poly_pts:
                    sc.rounded_rect(px_p - 2.0, py_p - 2.0, 4.0, 4.0, corner_radius=2.0, fill=C.from_hex(0xF5D0FE))
        if self._tr_marquee is not None:
            mx0 = tx + min(self._tr_marquee["x0"], self._tr_marquee["x1"])
            my0 = view_top + min(self._tr_marquee["y0"], self._tr_marquee["y1"])
            mw0 = abs(self._tr_marquee["x1"] - self._tr_marquee["x0"])
            mh0 = abs(self._tr_marquee["y1"] - self._tr_marquee["y0"])
            sc.rounded_rect(
                mx0, my0, max(2.0, mw0), max(2.0, mh0), corner_radius=3.0,
                fill=C(56, 189, 248, 48), border_width=1.2, border_color=C.from_hex(0x38BDF8),
            )
        sc.pop_clip()
        sc.pop_clip()

        # Optional right-edge vertical scrollbar (`track_vscroll`) when lanes overflow viewport
        if has_vscroll:
            vs_x = tx + tw - TR_VSCROLL_W - 1.0
            sc.rounded_rect(vs_x, view_top, TR_VSCROLL_W, grid_h, fill=C.from_hex(0x0A101E))
            total_h = max(grid_h, len(scroll_lanes) * lane_h)
            thumb_h = max(24.0, (grid_h - 4.0) * min(1.0, grid_h / max(1.0, total_h)))
            max_v_travel = max(0.0, (grid_h - 4.0) - thumb_h)
            thumb_y = view_top + 2.0 + (self.tr_scroll_y / max_scroll_y) * max_v_travel
            sc.rounded_rect(
                vs_x + 2.0, thumb_y, TR_VSCROLL_W - 4.0, thumb_h, corner_radius=3.0,
                fill=C.from_hex(0x38BDF8 if self._tr_vscroll_drag else 0x64748B),
            )
            sc.hit_region("track_vscroll", vs_x, view_top, TR_VSCROLL_W, grid_h, capture_drag=True, capture_wheel=True, cursor="pointer")

        # Bottom horizontal scrollbar (`track_hscroll`)
        hs_y = view_top + grid_h
        sc.rounded_rect(tx + 1, hs_y, tw - 2, TR_HSCROLL_H, fill=C.from_hex(0x0A101E))
        sc.text(tx + 8, hs_y + 1, f"b{self.tr_left_beat:.1f}", font_size=8.5, mono=True, color=C.from_hex(0x64748B))
        vis_b = self._tr_visible_beats(track)
        max_left = max(0.0, total_beats - vis_b)
        thumb_w = max(28.0, (grid_w - 4.0) * min(1.0, vis_b / max(0.01, total_beats)))
        max_travel = max(0.0, (grid_w - 4.0) - thumb_w)
        thumb_x = grid_x + 2.0 + (0.0 if max_left <= 1e-6 else (self.tr_left_beat / max_left) * max_travel)
        sc.rounded_rect(thumb_x, hs_y + 2.0, thumb_w, TR_HSCROLL_H - 4.0, corner_radius=3.0, fill=C.from_hex(0x38BDF8 if (self._tr_hscroll_drag or max_left > 1e-6) else 0x1E293B))

        sc.hit_region("track_timeline", tx, view_top, tw - vscroll_w, grid_h, capture_drag=True, capture_wheel=True, cursor="pointer")
        # Loop Selection shaded region & boundary lines down Track lanes (`WRK-049`)
        if self._tr_loop_range is not None and self._tr_loop_enabled:
            lb0, lb1 = self._tr_loop_range
            lx0 = grid_x + (lb0 - self.tr_left_beat) * self.tr_px_per_beat
            lx1 = grid_x + (lb1 - self.tr_left_beat) * self.tr_px_per_beat
            if lx1 >= grid_x and lx0 <= grid_right:
                sc.push_clip(grid_x, view_top, grid_w - 1, grid_h)
                cx0 = max(grid_x, lx0)
                cx1 = min(grid_right, lx1)
                if cx1 > cx0 + 1.0:
                    sc.rounded_rect(cx0, view_top, cx1 - cx0, grid_h, fill=C(34, 211, 238, 16))
                if grid_x <= lx0 <= grid_right:
                    sc.rounded_rect(lx0, view_top, 1.5, grid_h, fill=C(34, 211, 238, 170))
                if grid_x <= lx1 <= grid_right:
                    sc.rounded_rect(lx1 - 1.5, view_top, 1.5, grid_h, fill=C(34, 211, 238, 170))
                sc.pop_clip()
        self._draw_track_insert_cursor(sc, C, grid_x, grid_right, view_top, grid_h)
        # Subtle vertical section marker guide lines down the Track lanes (`WRK-047`)
        if tr_markers:
            sc.push_clip(grid_x, view_top, grid_w - 1, grid_h)
            for m_idx, mk in enumerate(tr_markers):
                mb = float(mk.get("beat", 0.0))
                mx = grid_x + (mb - self.tr_left_beat) * self.tr_px_per_beat
                if grid_x <= mx <= grid_right:
                    col_hex = mk_palette[m_idx % len(mk_palette)]
                    raw_c = str(mk.get("color") or "").strip().lstrip("#")
                    if len(raw_c) == 6:
                        try:
                            col_hex = int(raw_c, 16)
                        except ValueError:
                            pass
                    r_c = (col_hex >> 16) & 0xFF
                    g_c = (col_hex >> 8) & 0xFF
                    b_c = col_hex & 0xFF
                    sc.rounded_rect(mx, view_top, 1.4, grid_h, fill=C(r_c, g_c, b_c, 115))
            sc.pop_clip()
        sc.hit_region("track_hscroll", grid_x, hs_y, grid_w, TR_HSCROLL_H, capture_drag=True, capture_wheel=True, cursor="pointer")

        # Bottom Selected Marker or Lane Editor + Active Take Bar (`WRK-026` + `WRK-047`)
        bar_y = ty + th + 6.0
        sc.rounded_rect(tx, bar_y, tw, 32.0, corner_radius=6, fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B))
        sel_lane_obj = next((ln for ln in lanes if str(ln.get("lane_id")) == self._tr_selected_lane_id), None)
        sel_marker_obj = (
            next((m for m in tr_markers if abs(float(m.get("beat", -999)) - self._tr_selected_marker_beat) <= 0.05), None)
            if (self._tr_selected_marker_beat is not None and track.is_editable)
            else None
        )
        lx_b = tx + 8.0
        if sel_marker_obj is not None:
            mk_b = float(sel_marker_obj.get("beat", 0.0))
            mk_bar = int(round(mk_b / max(1.0, beats_per_bar(base_ts)))) + 1
            sc.text(lx_b, bar_y + 9.0, f"▶ Marker B{mk_bar}", font_size=9.5, mono=True, bold=True, color=C.from_hex(0xFBBF24))
            lx_b += 78.0
            mk_in_w = 160.0 if not compact else 128.0
            nb.text_input("tr_marker_label_in", "", value=str(sel_marker_obj.get("label", "")), placeholder="Section name + Enter", rect=(lx_b, bar_y + 3.0, mk_in_w, 26.0))
            lx_b += mk_in_w + 8.0
            cur_mk_c = str(sel_marker_obj.get("color") or "#F59E0B").upper()
            mk_col_opts = [
                ("#F59E0B", "Amber"),
                ("#10B981", "Emerald"),
                ("#38BDF8", "Sky"),
                ("#EC4899", "Pink"),
                ("#A855F7", "Violet"),
                ("#F97316", "Orange"),
            ]
            if not any(k == cur_mk_c for k, _ in mk_col_opts):
                cur_mk_c = "#F59E0B"
            nb.dropdown("tr_marker_color_sel", "", mk_col_opts, value=cur_mk_c, rect=(lx_b, bar_y + 3.0, 88.0, 26.0))
            lx_b += 94.0
            nb.button("btn_tr_marker_loop", "↻ Loop", accent=C.from_hex(0x0891B2), rect=(lx_b, bar_y + 3.0, 62.0, 26.0))
            lx_b += 66.0
            nb.button("btn_tr_marker_del", "× Del", accent=C.from_hex(0xDC2626), rect=(lx_b, bar_y + 3.0, 50.0, 26.0))
            lx_b += 54.0
            nb.button("btn_tr_marker_done", "✓ Done", accent=C.from_hex(0x334155), rect=(lx_b, bar_y + 3.0, 58.0, 26.0))
            lx_b += 64.0
            sc.text(lx_b, bar_y + 9.0, "Enter = save · Drag ruler to loop", font_size=9.5, mono=True, color=C.from_hex(0x64748B))
            return
        if self._render_track_bulk_selection_bar(ctx, track, tx=tx, tw=tw, bar_y=bar_y, compact=compact):
            return
        if self._render_selected_auto_inspector_bar(ctx, track, tx=tx, tw=tw, bar_y=bar_y, compact=compact):
            return
        sel_count = len(self._tr_selected_clip_ids) + len(self._tr_selected_auto_ids)
        if sel_lane_obj is not None and track.is_editable and sel_count == 0:
            sc.text(lx_b, bar_y + 9.0, "Lane", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            lx_b += 34.0
            ln_in_w = 132.0 if not compact else 108.0
            nb.text_input("tr_lane_label_in", "", value=str(sel_lane_obj.get("label", "")), rect=(lx_b, bar_y + 3.0, ln_in_w, 26.0))
            lx_b += ln_in_w + 8.0
            lx_b = self._render_lane_mixer_routing_controls(ctx, track, sel_lane_obj, lx_b, bar_y, compact=compact)
            for wid, lbl, acc, bw_b in [
                ("btn_tr_lane_up", "↑", 0x334155, 26.0),
                ("btn_tr_lane_down", "↓", 0x334155, 26.0),
                ("btn_tr_lane_del", "× Del", 0xDC2626 if len(lanes) > 1 else 0x334155, 50.0),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=(lx_b, bar_y + 3.0, bw_b, 26.0))
                lx_b += bw_b + 4.0
            sc.rounded_rect(lx_b + 2.0, bar_y + 5.0, 1.0, 22.0, fill=C.from_hex(0x334155))
            lx_b += 10.0

        if track.is_editable and (sel_count > 0 or self._tr_clipboard):
            for wid, lbl, acc, bw_c, enabled_c in [
                ("btn_tr_sel_from_here", "Sel→", 0x0369A1, 42.0, sel_count > 0),
                ("btn_tr_copy", "Copy", 0x334155, 40.0, sel_count > 0),
                ("btn_tr_paste", "Paste", 0x0284C7, 44.0, self._tr_clipboard is not None),
                ("btn_tr_dup", "Dup", 0x4F46E5, 36.0, sel_count > 0),
                ("btn_tr_bulk_del", "× Del", 0xDC2626, 44.0, sel_count > 0),
            ]:
                if enabled_c and lx_b + bw_c < tx + tw - 110.0:
                    nb.button(wid, lbl, accent=C.from_hex(acc), rect=(lx_b, bar_y + 3.0, bw_c, 26.0))
                    lx_b += bw_c + 3.0
            lx_b = self._render_track_variation_buttons(nb, C, track, bar_y, lx_b, tx + tw - 110.0)
        if self._tr_selected_auto_id and lx_b + 86.0 < tx + tw - 110.0:
            nb.button("btn_tr_edit_curve", "✎ Curve", accent=C.from_hex(0x7C3AED), rect=(lx_b, bar_y + 3.0, 74.0, 26.0))
            lx_b += 78.0

        take_rem_w = (tx + tw - 110.0) - lx_b
        if self.selected_realization_id and self.selected_realization_id in g:
            rn = g.get(self.selected_realization_id)
            if take_rem_w >= 64.0:
                dur_s = float(rn.payload.get("duration_sec", 0.0))
                take_txt = self._trunc(f"Take: {_display_name(rn)} ({dur_s:.1f}s)", take_rem_w - 6.0, 10.0, mono=True)
                sc.text(lx_b, bar_y + 9.0, take_txt, font_size=10.0, mono=True, color=C.from_hex(0xE2E8F0))
                sc.hit_region(f"node:{rn.id}", lx_b, bar_y, take_rem_w, 32.0, capture_drag=False)
            pt_r = (tx + tw - 102.0, bar_y + 3.0, 94.0, 26.0)
            nb.button("btn_play_take", "▶ Play Take", accent=C.from_hex(0x38BDF8), rect=pt_r)
        elif take_rem_w > 80.0:
            tip_txt = self._trunc("Drag ruler: Loop selection · Right-click ruler: Marker · Click Marker: Rename/Loop", take_rem_w + 90.0, 10.0, mono=True)
            sc.text(lx_b, bar_y + 9.0, tip_txt, font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))

    # --- Mixer Console + Bottom Horizontal FX Rack Helpers & Renderer (`SPEC-017`) ---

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
        bd_opts = [(b.id, _display_name(b)[:17]) for b in self._mix_boards()]
        bd_r = (cx + 6.0, 87.0, 168.0, 28.0)
        nb.dropdown("mix_board_sel", "Mixer", bd_opts, value=board.id, rect=bd_r)
        sc.hit_region(f"node:{board.id}", *bd_r, capture_drag=False)

        q_cnt_mx = self.render_queue_count()
        pv_ch = self._preview_mixer_channel()
        for wid, lbl, acc, rect in [
            ("btn_mix_add_variant", "+ Variant", 0x8B5CF6, (cx + 180.0, 87.0, 78.0, 28.0)),
            ("btn_mix_add_ch", "+ Channel", 0x38BDF8, (cx + 264.0, 87.0, 82.0, 28.0)),
            (
                "btn_mix_add_preview",
                "♬ Preview" if pv_ch is not None else "+ Preview",
                0x0F766E if pv_ch is not None else 0x14B8A6,
                (cx + 352.0, 87.0, 82.0, 28.0),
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

        badge_x = cx + 442.0
        if (self._mon_mono or self._mon_laptop) and badge_x + 128.0 < vw - 390.0:
            mon_tag = "MON: " + "+".join(p for p, on in (("MONO", self._mon_mono), ("LAPTOP", self._mon_laptop)) if on)
            sc.rounded_rect(badge_x, 91.0, 126.0, 20.0, corner_radius=4.0, fill=C.from_hex(0x451A03), border_width=1.0, border_color=C.from_hex(0xF59E0B))
            sc.text(badge_x + 6.0, 95.0, mon_tag, font_size=9.5, mono=True, bold=True, color=C.from_hex(0xFCD34D))
        elif self._last_export_summary and badge_x + 180.0 < vw - 390.0:
            sc.text(badge_x + 4.0, 95.0, self._last_export_summary[:30], font_size=9.5, mono=True, color=C.from_hex(0x4ADE80))

        # Layout split: Upper Console + Channel Inspector (~56%) + Lower Horizontal All-Param FX Rack (~42%)
        body_y = 124.0
        body_h = max(340.0, vh - body_y - 46.0)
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

        # --- Lower Panel: All-Parameter Reorderable Horizontal FX Rack ---
        fx_y = body_y + deck_h + 8.0
        sc.rounded_rect(cx, fx_y, cw, fx_h, corner_radius=8, fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155))
        fx_id = str(owner_node.payload.get("fx_chain_node_id") or "")
        fx_node = g.get(fx_id) if (fx_id and fx_id in g) else None
        self._fx_active_chain_id = fx_node.id if fx_node is not None else None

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
