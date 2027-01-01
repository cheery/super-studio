"""Track Arrangement Timeline editor, Mixer Console + FX Rack editor, and multi-select/paste helpers."""
from __future__ import annotations

from .auto_tools import GessoAutomationToolsMixin
from .mixer_console import GessoMixerConsoleMixin
from .mixer_visuals import GessoMixerVisualsMixin
from .shared import *  # noqa: F401,F403


class GessoTrackMixerMixin(GessoAutomationToolsMixin, GessoMixerConsoleMixin, GessoMixerVisualsMixin):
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

    def _resolve_track_clip_open_target(
        self, tr: Node, cl: Mapping[str, Any]
    ) -> tuple[str | None, str | None]:
        """Resolve `(target_node_id, voice_id_or_none)` when double-clicking a Track clip (`WRK-131`).

        - Nested `track` clip -> opens that nested `track`.
        - Draft `phrase` clip -> opens that `phrase` and chambers the clip/lane voice.
        - Rendered `realization` (including chained `take.*` transforms) -> walks upstream to the
          source `phrase` (and chambers its render `voice`), or falls back to the `realization`
          itself (Take Editor) for pure audio / mic recordings.
        """
        g = self.controller.graph
        src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "").strip()
        if not src_id or src_id not in g:
            return None, None

        def _valid_voice(cand: str) -> str | None:
            return cand if (cand and cand in g and g.get(cand).kind == "voice") else None

        lane_id = str(cl.get("lane_id") or "")
        fallback_voice = _valid_voice(str(cl.get("voice_node_id") or "").strip())
        if fallback_voice is None:
            for ln in tr.payload.get("lanes") or ():
                if str(ln.get("lane_id") or "") == lane_id:
                    fallback_voice = _valid_voice(str(ln.get("default_voice_id") or "").strip())
                    break

        src = g.get(src_id)
        if src.kind == "track":
            return src.id, None
        if src.kind == "phrase":
            return src.id, fallback_voice
        if src.kind == "realization":
            cur = src
            seen: set[str] = set()
            for _ in range(8):
                if cur.id in seen:
                    break
                seen.add(cur.id)
                inputs = getattr(cur.origin, "inputs", None)
                if not isinstance(inputs, Mapping):
                    break

                def _first_id(key: str) -> str:
                    v = inputs.get(key)
                    if isinstance(v, (tuple, list)):
                        return str(v[0]) if v else ""
                    return str(v or "")

                pid = _first_id("phrase")
                if pid and pid in g and g.get(pid).kind == "phrase":
                    vid = _valid_voice(_first_id("voice")) or fallback_voice
                    return pid, vid

                nxt_id = ""
                for key in ("take", "realization", "source"):
                    cand = _first_id(key)
                    if cand and cand in g and g.get(cand).kind == "realization" and cand not in seen:
                        nxt_id = cand
                        break
                if not nxt_id:
                    break
                cur = g.get(nxt_id)
            return src.id, None
        return src.id, None

    def _open_track_clip_target(self, ctx: Any, tr: Node, cl: Mapping[str, Any]) -> bool:
        """Open a Track clip's resolved Phrase / Take / Sub-Track in its editor (`WRK-131`)."""
        target_id, voice_id = self._resolve_track_clip_open_target(tr, cl)
        if not target_id or target_id not in self.controller.graph:
            return False
        voice_changed = False
        if voice_id and voice_id in self.controller.graph and self.controller.graph.get(voice_id).kind == "voice":
            if self.selection_by_kind.get("voice") != voice_id:
                self.selection_by_kind["voice"] = voice_id
                voice_changed = True
        self._tr_last_clip_click_id = None
        self._tr_last_clip_click_ts = 0.0
        self.run_command(format_command("view.focus", target_id, open_editor=True), ctx=ctx, toast=False)
        if voice_changed and self.controller.graph.get(target_id).kind == "phrase":
            self._sync_render_anchor()
            self._sync_live_audio_if_needed()
        return True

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
            self._tr_last_clip_click_id = None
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
                self._tr_last_clip_click_id = None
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
        ch0_hit = max(24.0, lane_h - 18.0)
        tail_y_off_hit = 9.0
        tail_h_hit = max(14.0, min(20.0, ch0_hit * 0.34))
        for cl in reversed(list(tr.payload.get("clips") or ())):
            if str(cl.get("lane_id")) != lane_id:
                continue
            sb = float(cl.get("start_beat", 0.0))
            lead_b, core_b, tail_b = self._clip_timing_beats(cl)
            in_core_or_lead = (sb - lead_b <= beat <= sb + core_b)
            in_tail_ribbon = (
                tail_b > 1e-4
                and (sb + core_b < beat <= sb + core_b + tail_b)
                and (tail_y_off_hit - 2.0 <= ly_in_lane <= tail_y_off_hit + tail_h_hit + 2.0)
            )
            if in_core_or_lead or in_tail_ribbon:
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
                    self._tr_last_clip_click_id = None
                    self._tr_ctx_click_beat = round(beat * 4.0) / 4.0
                    self._tr_ctx_click_lane_id = lane_id
                    src_id = str(cl.get("source_node_id", ""))
                    self.open_context_menu(src_id if src_id in self.controller.graph else tr.id, sx, sy)
                elif btn == "left":
                    if tr.is_editable and bool(getattr(self, "_tr_cut_mode", False)):
                        self._tr_last_clip_click_id = None
                        if self._try_track_cut_clip_at(ctx, tr, cl, beat, fine=shift_held):
                            return
                    else:
                        now_ts = time.monotonic()
                        prev_cid = getattr(self, "_tr_last_clip_click_id", None)
                        prev_ts = float(getattr(self, "_tr_last_clip_click_ts", 0.0) or 0.0)
                        is_dbl = (clicks >= 2) or (prev_cid == cid and (now_ts - prev_ts) < 0.38)
                        if is_dbl and not shift_held:
                            if self._open_track_clip_target(ctx, tr, cl):
                                return
                        self._tr_last_clip_click_id = cid
                        self._tr_last_clip_click_ts = now_ts
                    if not tr.is_editable:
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
        self._tr_last_clip_click_id = None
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
                self._tr_last_clip_click_id = None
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
        t_sel_w = 132.0 if compact else 152.0
        t_ren_w = 82.0 if compact else 96.0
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
                ("btn_new_track", "+ Trk" if compact else "+ Track", 0x38BDF8, 48.0 if compact else 58.0),
                ("btn_tr_add_inst", "+ Inst", 0x0EA5E9, 52.0),
            ]:
                r = (bx, 87.0, w, 28.0)
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
                bx += w + 4.0
            bx = self._render_track_add_chords_btn(nb, C, track, bx, compact)

            # Track Loop Selection toggle + clear (`WRK-049`)
            bpb_tb = max(1.0, beats_per_bar(str(track.payload.get("time_sig") or "4/4")))
            if self._tr_loop_range is not None:
                lb0, lb1 = self._tr_loop_range
                b_s = int(round(lb0 / bpb_tb)) + 1
                b_e = max(b_s, int(round(lb1 / bpb_tb)))
                lp_lbl = f"↻ B{b_s}–B{b_e}"
                lp_w = max(72.0, len(lp_lbl) * 6.5 + 14.0)
                lp_acc = 0x0891B2 if self._tr_loop_enabled else 0x475569
                nb.button("btn_tr_loop_toggle", lp_lbl, accent=C.from_hex(lp_acc), rect=(bx, 87.0, lp_w, 28.0))
                bx += lp_w + 3.0
                nb.button("btn_tr_sel_range", "Sel", accent=C.from_hex(0x0369A1), rect=(bx, 87.0, 34.0, 28.0))
                bx += 37.0
                nb.button("btn_tr_loop_clear", "×", accent=C.from_hex(0x334155), rect=(bx, 87.0, 22.0, 28.0))
                bx += 26.0
            else:
                nb.button("btn_tr_loop_toggle", "↻ Loop", accent=C.from_hex(0x334155), rect=(bx, 87.0, 58.0, 28.0))
                bx += 62.0

            # Right side: Automation Preset + Auto + Play Track + Render Mix (Clips & nested Tracks added via green `+` in DAG!)
            auto_r = (play_tr_r[0] - 58.0, 87.0, 52.0, 28.0)
            pre_w = 94.0 if compact else 112.0
            pre_r = (auto_r[0] - pre_w - 4.0, 87.0, pre_w, 28.0)
            # Track View Switcher (`Timeline | Roll | Sheet`) + `✦ Freeze (N)` (`SPEC-063`)
            bx = self._render_track_view_controls(ctx, track, bx=bx, limit_x=pre_r[0] - 4.0, compact=compact)
            # Track Ripple Time Shift trio (`SPEC-104` / `WRK-119`): `[Step ▼] [← −] [+ →]` at cursor!
            cur_ins_b = getattr(self, "_tr_cursor_beat", None)
            cur_bar_n = int(float(cur_ins_b) // bpb_tb) + 1 if (cur_ins_b is not None and float(cur_ins_b) > 0.25) else 1
            step_val = str(getattr(self, "_tr_shift_step", "4bar") or "4bar")
            step_opts = [
                ("1bt", "1 bt"),
                ("2bt", "2 bt"),
                ("1bar", "1 Bar"),
                ("2bar", "2 Bar"),
                ("4bar", "4 Bar"),
                ("8bar", "8 Bar"),
            ]
            rem_shift_w = (pre_r[0] - 4.0) - bx
            ripple_rendered_top = False
            if rem_shift_w >= 114.0:
                sw_sel = 58.0 if rem_shift_w >= 152.0 else 48.0
                bw_pull = 36.0 if rem_shift_w >= 152.0 else 28.0
                bw_push = (56.0 if (cur_bar_n > 1 and rem_shift_w >= 160.0) else (42.0 if rem_shift_w >= 152.0 else 32.0))
                push_lbl = f"+@B{cur_bar_n}" if (cur_bar_n > 1 and bw_push >= 52.0) else "+ →"
                pull_lbl = "← −" if bw_pull >= 34.0 else "←"
                nb.dropdown("tr_shift_step_sel", "", step_opts, value=step_val, rect=(bx, 87.0, sw_sel, 28.0))
                bx += sw_sel + 3.0
                nb.button("btn_tr_pull_cur", pull_lbl, accent=C.from_hex(0xB45309), rect=(bx, 87.0, bw_pull, 28.0))
                bx += bw_pull + 3.0
                nb.button("btn_tr_ins_cur", push_lbl, accent=C.from_hex(0x0F766E if cur_bar_n == 1 else 0x0369A1), rect=(bx, 87.0, bw_push, 28.0))
                bx += bw_push + 4.0
                ripple_rendered_top = True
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
        mx_ctrl = tx + tw - 468.0
        compact_hdr = (mx_ctrl - tx) < 380.0
        hdr_title_max = max(56.0, (mx_ctrl - (242.0 if compact_hdr else 284.0)) - (tx + 12.0))
        hdr_title = self._trunc(
            f"Arrangement · {len(lanes)}L · {len(clips)}c · {length_bars_tr}b · {self._format_track_duration(track)}{mc_note}{der_note}",
            hdr_title_max, 11.0, bold=True,
        )
        sc.text(tx + 10, ty + 7, hdr_title, font_size=11.0, bold=True, color=C.from_hex(0xEF4444 if (is_tr_derived and is_tr_stale) else (0xFBBF24 if is_tr_derived else 0xE2E8F0)))

        # Track `⊞ Form` + `+ Phrase` (at cursor/lane) + `✂ Cut` tool toggle + Live Mic button + Meter controls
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
                    grip_c = C.from_hex(0xE0F2FE if self._tr_loop_enabled else 0xCBD5E1)
                    if grid_x <= lx0 <= grid_right:
                        sc.rounded_rect(lx0, ruler_top, 5.0, TR_RULER_H, corner_radius=1.5, fill=cap_lp)
                        sc.rounded_rect(lx0 + 1.8, ruler_top + 4.0, 1.4, TR_RULER_H - 8.0, fill=grip_c)
                    if grid_x <= lx1 <= grid_right:
                        sc.rounded_rect(lx1 - 5.0, ruler_top, 5.0, TR_RULER_H, corner_radius=1.5, fill=cap_lp)
                        sc.rounded_rect(lx1 - 3.2, ruler_top + 4.0, 1.4, TR_RULER_H - 8.0, fill=grip_c)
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
        sc.hit_region("track_ruler", grid_x, ruler_top, grid_w, TR_RULER_H, capture_drag=True, capture_wheel=True, cursor="ew-resize")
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

            # 2) Slim Upper-Ribbon Translucent Tail ("häntä") after musical core end (`WRK-122`):
            #    leaves the lower ~65% of the lane open & clickable to place the Track cursor underneath!
            tail_y_off = 9.0
            tail_h = max(14.0, min(20.0, ch0 * 0.34))
            if cw_tail >= 2.0:
                sc.rounded_rect(
                    cx_core_end - 3.0, ly + tail_y_off, cw_tail + 3.0, tail_h, corner_radius=4.0,
                    fill=C(100, 116, 139, 64),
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
                        in_tail = bx_p > cx_core_end
                        pk = peaks[(bi * n_peaks) // n_bars]
                        if in_tail:
                            t_wf_h = max(5.0, tail_h - 4.0)
                            t_wf_mid = ly + tail_y_off + tail_h * 0.5
                            bh = max(1.5, t_wf_h * 0.85 * pk)
                            sc.rounded_rect(bx_p, t_wf_mid - bh * 0.5, bar_w, bh, fill=wf_tail_col)
                        else:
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
                sc.rounded_rect(cx_core_end - 1.0, ly + 7.0, 2.0, tail_h + 4.0, fill=C.from_hex(0xFBBF24))
                if cw_tail >= 30.0:
                    tail_s_disp = tail_b * 60.0 / max(30.0, self._get_bpm())
                    sc.text(cx_core_end + 4.0, ly + tail_y_off + 3.0, f"+{tail_s_disp:.1f}s", font_size=8.5, mono=True, color=C.from_hex(0xFDE68A))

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
            from core.kinds import beat_to_bar_and_offset

            mk_b = float(sel_marker_obj.get("beat", 0.0))
            mk_bar, _mk_off = beat_to_bar_and_offset(mk_b, base_ts, meter_changes)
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

        # Fallback: on screens where top toolbar is full, place Ripple Shift trio cleanly on bottom bar!
        ripple_bottom = False
        if not is_tr_derived and not locals().get("ripple_rendered_top", False) and track.is_editable:
            rx_rip = (tx + tw - 102.0 - 138.0) if (self.selected_realization_id and self.selected_realization_id in g) else (tx + tw - 140.0)
            if rx_rip >= lx_b + 6.0:
                step_val_f = str(getattr(self, "_tr_shift_step", "4bar") or "4bar")
                step_opts_f = [("1bt", "1 bt"), ("2bt", "2 bt"), ("1bar", "1 Bar"), ("2bar", "2 Bar"), ("4bar", "4 Bar"), ("8bar", "8 Bar")]
                nb.dropdown("tr_shift_step_sel", "", step_opts_f, value=step_val_f, rect=(rx_rip, bar_y + 3.0, 58.0, 26.0))
                nb.button("btn_tr_pull_cur", "←", accent=C.from_hex(0xB45309), rect=(rx_rip + 61.0, bar_y + 3.0, 32.0, 26.0))
                nb.button("btn_tr_ins_cur", "+→", accent=C.from_hex(0x0F766E), rect=(rx_rip + 96.0, bar_y + 3.0, 36.0, 26.0))
                take_rem_w = max(0.0, rx_rip - lx_b - 8.0)
                ripple_bottom = True
        take_rem_w = locals().get("take_rem_w", (tx + tw - 110.0) - lx_b)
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
            tip_max_w = (take_rem_w - 6.0) if ripple_bottom else (take_rem_w + 90.0)
            tip_txt = self._trunc("Drag ruler: Loop selection · Right-click ruler: Marker · Click Marker: Rename/Loop", tip_max_w, 10.0, mono=True)
            sc.text(lx_b, bar_y + 9.0, tip_txt, font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))

    # --- Mixer Console + Bottom Horizontal FX Rack Helpers & Renderer (`SPEC-017`) ---

