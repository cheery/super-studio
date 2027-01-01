"""Pointer-move, pointer-up, wheel & keyboard handlers extracted from `handlers_input.py` (`WRK-107`)."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


class GessoPointerHandlersMixin:
    def _finish_phrase_velocity_drag(self, ctx: Any) -> None:
        """Commit an `Alt + vertical drag` velocity gesture as one atomic Undoable `phrase.velocity` step."""
        drag = self._pr_drag
        if not drag or drag.get("mode") != "velocity":
            return
        phrase = self._active_phrase()
        if phrase is None or not phrase.is_editable:
            return
        indices = list(drag.get("indices") or [])
        orig_vels = dict(drag.get("orig_vels") or {})
        preview_vels = dict(drag.get("preview_vels") or {})
        delta = int(drag.get("cur_delta", 0))
        if not indices:
            return
        changed = any(preview_vels.get(i) != orig_vels.get(i) for i in indices)
        if changed and delta != 0:
            idx_s = ",".join(str(i) for i in indices)
            self.run_command(
                format_command("phrase.velocity", phrase.id, delta=delta, indices=idx_s),
                ctx=ctx,
                toast=False,
            )
        if self.audio is not None:
            anchor_idx = int(drag.get("note_index", indices[0]))
            final_v = int(preview_vels.get(anchor_idx, orig_vels.get(anchor_idx, 96)))
            pitch = int(drag.get("pitch", 60))
            self.audio.audition_note(pitch, velocity=max(0.12, min(1.0, final_v / 127.0)), duration_sec=0.26)

    def _wire_pointer_move_wheel_key_handlers(self, nb: Any) -> None:
        @nb.on_event("pointer_move")
        def _on_pointer_move(ctx: Any, ev: dict[str, Any]) -> None:
            if self.recorder.is_recording:
                scr_m = ev.get("screen")
                if isinstance(scr_m, list) and len(scr_m) >= 2:
                    self.recorder.record_cursor(float(scr_m[0]), float(scr_m[1]), clicked=False)
            if self._zen_scrub_drag:
                scr_z = ev.get("screen")
                if isinstance(scr_z, list) and len(scr_z) >= 2:
                    self._seek_zen_scrubber(float(scr_z[0]))
                return
            if self._handle_list_vscroll_pointer("move", "", ev, ctx):
                return
            if self._handle_gd_pointer_move(ev):
                return
            if self._sc_hscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    total_b = self._score_total_beats(self._active_score())
                    vis_b = max(1.0, self._sc_shared_measure_w / max(8.0, self.sc_px_per_beat))
                    max_l = max(0.0, total_b - vis_b + 1.0)
                    frac = max(0.0, min(1.0, float(loc[0]) / max(1.0, self._sc_shared_measure_w)))
                    self._set_sc_left_beat(frac * max_l)
                return
            if self._sc_vscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    vis_h = max(80.0, self._sc_rect[3] - SC_HSCROLL_H)
                    frac = max(0.0, min(1.0, float(loc[1]) / max(1.0, vis_h)))
                    self._set_sc_scroll_y(frac * self._sc_max_scroll_y())
                return
            if self._handle_score_roll_pointer_move(ctx, ev):
                return
            if self._score_drag and ev.get("dragging"):
                scr = ev.get("screen")
                if isinstance(scr, list) and len(scr) >= 2:
                    sout: StaffRenderOutput = self._score_drag["out"]
                    eng: EngravedStaff = self._score_drag["engraved"]
                    mapped = sout.screen_to_beat_and_midi(float(scr[0]), float(scr[1]), eng)
                    if mapped is not None:
                        raw_b, midi_p, _step = mapped
                        new_b = self._snap(raw_b)
                        if abs(new_b - float(self._score_drag["last_beat"])) > 1e-6 or midi_p != int(self._score_drag["last_pitch"]):
                            prev_p = int(self._score_drag["last_pitch"])
                            self._score_drag["last_beat"] = new_b
                            self._score_drag["last_pitch"] = midi_p
                            self.run_command(
                                format_command(
                                    "note.move",
                                    str(self._score_drag["phrase_id"]),
                                    idx=int(self._score_drag["note_index"]),
                                    beat=new_b,
                                    pitch=midi_p,
                                ),
                                ctx=ctx,
                                toast=False,
                            )
                            if midi_p != prev_p and self.audio is not None:
                                self.audio.audition_note(midi_p, velocity=0.82, duration_sec=0.22)
                return
            if self._pr_grid_drag and ev.get("dragging"):
                loc = ev.get("local")
                phrase = self._active_phrase()
                if phrase is not None and isinstance(loc, list) and len(loc) >= 1:
                    lx_r = float(loc[0])
                    min_b = self._pr_min_beat()
                    total_b = self._pr_total_beats()
                    raw_b = max(min_b, min(total_b, self.pr_left_beat + lx_r / max(12.0, self.pr_px_per_beat)))
                    if self._pr_grid_drag["kind"] == "swing_div":
                        s0 = float(self._pr_grid_drag["start"])
                        s1 = float(self._pr_grid_drag["end"])
                        frac = max(0.50, min(0.75, (raw_b - s0) / max(0.1, s1 - s0)))
                        pct = int(round(frac * 100.0))
                        if pct != int(self._pr_grid_drag["last_pct"]):
                            self._pr_grid_drag["last_pct"] = pct
                            self.run_command(
                                format_command("phrase.set_grid", phrase.id, span=f"{s0:g}:{s1:g}", div=2, ratios=f"{pct},{100 - pct}"),
                                ctx=ctx,
                                toast=False,
                            )
                    else:
                        anc = float(self._pr_grid_drag["anchor"])
                        cur_bi = min(max(min_b, math.floor(raw_b)), max(min_b, total_b - 1.0))
                        self._pr_grid_sel = (min(anc, cur_bi), min(total_b, max(anc, cur_bi) + 1.0))
                        self._render_studio(ctx)
                return
            if self._pr_hscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._hscroll_from_local_x(float(loc[0]))
                return
            if self._tr_hscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._tr_hscroll_from_local_x(float(loc[0]))
                return
            if self._tr_vscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._tr_vscroll_from_local_y(float(loc[1]))
                return
            if self._mixer_drag and ev.get("dragging"):
                if self._mixer_drag["kind"] == "channel_reorder":
                    scr = ev.get("screen")
                    if isinstance(scr, list) and len(scr) >= 1:
                        delta_slots = int(round((float(scr[0]) - float(self._mixer_drag["start_x"])) / 137.0))
                        bd = self.controller.graph.get(str(self._mixer_drag["board_id"])) if str(self._mixer_drag["board_id"]) in self.controller.graph else None
                        if bd is not None and bd.is_editable:
                            ch_ids = list(bd.payload.get("channel_ids") or [])
                            new_idx = max(0, min(len(ch_ids) - 1, int(self._mixer_drag["orig_idx"]) + delta_slots))
                            if new_idx != int(self._mixer_drag["last_idx"]):
                                self._mixer_drag["last_idx"] = new_idx
                                self.run_command(
                                    format_command("mixer.move_channel", bd.id, str(self._mixer_drag["channel_id"]), index=new_idx),
                                    ctx=ctx,
                                    toast=False,
                                )
                    return
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    tid = str(self._mixer_drag["target_id"])
                    if self._mixer_drag["kind"] == "fader":
                        db = self._fader_local_y_to_db(float(loc[1]), float(self._mixer_drag["h"]))
                        if abs(db - float(self._mixer_drag["last_val"])) >= 0.4:
                            self._mixer_drag["last_val"] = db
                            self.run_command(format_command("mixer.set_gain", tid, db), ctx=ctx, toast=False)
                    elif self._mixer_drag["kind"] == "fx_bar":
                        lo_v = float(self._mixer_drag["lo"])
                        hi_v = float(self._mixer_drag["hi"])
                        step_v = float(self._mixer_drag["step"])
                        frac = max(0.0, min(1.0, float(loc[0]) / max(1.0, float(self._mixer_drag["w"]))))
                        raw_v = lo_v + frac * (hi_v - lo_v)
                        if step_v > 0.0:
                            raw_v = round(raw_v / step_v) * step_v
                        val = max(lo_v, min(hi_v, round(raw_v, 3)))
                        if abs(val - float(self._mixer_drag["last_val"])) >= max(1e-4, step_v * 0.25):
                            self._mixer_drag["last_val"] = val
                            self._stage_fx_slider_change(
                                str(self._mixer_drag["target_id"]),
                                int(self._mixer_drag["mod_idx"]),
                                str(self._mixer_drag["param_key"]),
                                val,
                                ctx=ctx,
                            )
                            self._render_studio(ctx)
                    elif self._mixer_drag["kind"] == "send":
                        lvl = round(max(0.0, min(1.0, float(loc[0]) / max(1.0, float(self._mixer_drag["w"])))), 2)
                        if abs(lvl - float(self._mixer_drag["last_val"])) >= 0.03:
                            self._mixer_drag["last_val"] = lvl
                            self.run_command(
                                format_command("mixer.set_send", tid, send_id=str(self._mixer_drag["send_id"]), level=lvl),
                                ctx=ctx,
                                toast=False,
                            )
                    else:
                        pan = self._pan_local_x_to_val(float(loc[0]), float(self._mixer_drag["w"]))
                        if abs(pan - float(self._mixer_drag["last_val"])) >= 0.04:
                            self._mixer_drag["last_val"] = pan
                            self.run_command(format_command("mixer.set_pan", tid, pan), ctx=ctx, toast=False)
                return
            if self._lab_vscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._lab_vscroll_from_local_y(ctx, float(loc[1]))
                return
            if self._lab_hscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._lab_hscroll_from_local_x(ctx, float(loc[0]))
                return
            if self._lab_drag is not None and ev.get("dragging"):
                self._handle_lab_board_pointer_move(ctx, ev)
                return
            if self._is_board_view_active() and self._lab_tool == "cut" and self._lab_drag is None:
                if ev.get("region_id") == "lab_board" and self._lab_board_out is not None:
                    self._update_lab_cut_hover(ctx, ev)
                elif self._lab_cut_hover_beat is not None:
                    self._lab_cut_hover_beat = None
                    self._lab_cut_hover_block_id = None
                    self._render_studio(ctx)
                return
            if getattr(self, "_step_vscroll_drag", False) and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    if not self._step_vscroll_from_local_y(float(loc[1])) and hasattr(ctx, "suppress_full_render"):
                        ctx.suppress_full_render()
                elif hasattr(ctx, "suppress_full_render"):
                    ctx.suppress_full_render()
                return
            if getattr(self, "_step_hscroll_drag", False) and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._step_manual_nav_at = time.monotonic()
                    if not self._step_hscroll_from_local_x(float(loc[0]), self._active_phrase()):
                        if hasattr(ctx, "suppress_full_render"):
                            ctx.suppress_full_render()
                elif hasattr(ctx, "suppress_full_render"):
                    ctx.suppress_full_render()
                return
            if getattr(self, "_curve_hscroll_drag", False) and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._curve_hscroll_from_local_x(float(loc[0]))
                return
            if getattr(self, "_take_ed_drag", None) and ev.get("dragging") and ev.get("region_id") == "take_wave_canvas":
                scr_t = ev.get("screen")
                if isinstance(scr_t, list) and len(scr_t) >= 1 and self._handle_take_wave_pointer_move(float(scr_t[0]), ctx):
                    return
            if self._curve_drag and ev.get("dragging") and ev.get("region_id") == "curve_canvas":
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._handle_curve_pointer_move(ctx, float(loc[0]), float(loc[1]))
                return
            if self._tr_ruler_drag and ev.get("dragging") and ev.get("region_id") == "track_ruler":
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._handle_track_ruler_pointer_move(ctx, float(loc[0]))
                return
            if self._tr_marquee and ev.get("dragging") and ev.get("region_id") == "track_timeline":
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._tr_marquee["x1"] = float(loc[0])
                    self._tr_marquee["y1"] = float(loc[1])
                    self._update_track_marquee_selection()
                return
            if self._tr_drag and ev.get("dragging") and ev.get("region_id") == "track_chord_lane":
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._handle_track_chord_pointer_move(ctx, float(loc[0]))
                return
            if self._tr_drag and ev.get("dragging") and ev.get("region_id") == "track_timeline":
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._handle_track_pointer_move(ctx, float(loc[0]), float(loc[1]))
                return
            if self._pr_marquee and ev.get("dragging") and ev.get("region_id") == "piano_roll":
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._pr_marquee["x1"] = float(loc[0])
                    self._pr_marquee["y1"] = float(loc[1])
                    self._update_marquee_selection()
                return
            if not ev.get("dragging") or ev.get("region_id") != "piano_roll" or not self._pr_drag:
                if self._update_phrase_cut_hover(ctx, ev):
                    return
                # Track live Track-timeline mouse hover beat for `Ctrl+V` without triggering scene rebuilds (`BUG-084`/`BUG-089`)!
                if ev.get("region_id") == "track_timeline" and not ev.get("dragging"):
                    loc_h = ev.get("local")
                    if isinstance(loc_h, list) and len(loc_h) >= 1 and float(loc_h[0]) >= TR_LANE_W:
                        self._tr_hover_beat = round(
                            max(0.0, self.tr_left_beat + (float(loc_h[0]) - TR_LANE_W) / max(10.0, self.tr_px_per_beat)) * 2.0
                        ) / 2.0
                    else:
                        self._tr_hover_beat = None
                else:
                    self._tr_hover_beat = None
                # Idle mouse hover never mutates scene state: suppress full scene rebuild (`BUG-084`)!
                if hasattr(ctx, "suppress_full_render"):
                    ctx.suppress_full_render()
                return
            loc = ev.get("local")
            if not isinstance(loc, list) or len(loc) < 2:
                return
            phrase = self._active_phrase()
            if phrase is None or not phrase.is_editable:
                return
            lx, ly = float(loc[0]), float(loc[1])
            beat, pitch = self._local_to_beat_pitch(lx, ly)
            mode = str(self._pr_drag["mode"])
            if mode == "velocity":
                dy_px = float(self._pr_drag["start_ly"]) - ly
                mods_m = ev.get("modifiers") or {}
                sens = 0.25 if bool(mods_m.get("shift")) else 0.65
                delta = int(round(dy_px * sens))
                orig_vels = dict(self._pr_drag.get("orig_vels") or {})
                new_preview = {i: max(1, min(127, ov + delta)) for i, ov in orig_vels.items()}
                if new_preview != self._pr_drag.get("preview_vels") or delta != int(self._pr_drag.get("cur_delta", 0)):
                    self._pr_drag["cur_delta"] = delta
                    self._pr_drag["preview_vels"] = new_preview
                elif hasattr(ctx, "suppress_full_render"):
                    ctx.suppress_full_render()
                return
            if mode == "paint":
                self._handle_phrase_paint_move(ctx, phrase, beat, pitch)
                return
            if mode == "move_group":
                raw_db = self._snap(beat - float(self._pr_drag["start_beat"])) if beat >= float(self._pr_drag["start_beat"]) else -self._snap(float(self._pr_drag["start_beat"]) - beat)
                raw_dp = pitch - int(self._pr_drag["start_pitch"])
                step_db = raw_db - float(self._pr_drag["applied_db"])
                step_dp = raw_dp - int(self._pr_drag["applied_dp"])
                if abs(step_db) > 1e-6 or step_dp != 0:
                    mask_node = self._active_mask_phrase(phrase)
                    if mask_node is not None and self.pr_mask_enforce:
                        cur_notes = list(phrase.payload.get("notes") or [])
                        all_ok = True
                        for ni in self._pr_drag["indices"]:
                            if 0 <= ni < len(cur_notes):
                                nb_t = max(self._pr_min_beat(), float(cur_notes[ni].get("start_beat", 0.0)) + step_db)
                                np_t = max(0, min(127, int(cur_notes[ni].get("pitch", 60)) + step_dp))
                                if not phrase_mask_is_allowed(mask_node.payload, nb_t, np_t):
                                    all_ok = False
                                    break
                        if not all_ok:
                            return
                    self._pr_drag["applied_db"] = raw_db
                    self._pr_drag["applied_dp"] = raw_dp
                    idx_s = ",".join(str(i) for i in self._pr_drag["indices"])
                    self.run_command(
                        format_command("note.move_many", phrase.id, indices=idx_s, dbeat=step_db, dpitch=step_dp),
                        ctx=ctx,
                        toast=False,
                    )
                return
            idx = int(self._pr_drag["note_index"])
            if mode in ("slide_in", "slide_out"):
                grid_h = self._pr_grid_h()
                row_h = max(12.0, grid_h / VISIBLE_PITCH_ROWS)
                cursor_pitch = float(self.pr_top_pitch) - (ly / row_h - 0.5)
                orig_pitch = int(self._pr_drag["orig_pitch"])
                new_st = round(max(-12.0, min(12.0, cursor_pitch - orig_pitch)) * 2.0) / 2.0
                orig_dur = float(self._pr_drag["orig_dur"])
                orig_start = float(self._pr_drag["orig_start"])
                dx_px = lx - float(self._pr_drag["start_lx"])
                if mode == "slide_in":
                    if abs(dx_px) >= 6.0:
                        new_beats = round(max(0.05, min(orig_dur * 0.85, beat - orig_start)) * 20.0) / 20.0
                    else:
                        new_beats = float(self._pr_drag["orig_in_beats"])
                    if abs(new_st - float(self._pr_drag["last_st"])) > 1e-4 or abs(new_beats - float(self._pr_drag["last_beats"])) > 1e-4:
                        self._pr_drag["last_st"] = new_st
                        self._pr_drag["last_beats"] = new_beats
                        self.run_command(
                            format_command("note.set_slide", phrase.id, idx=idx, in_st=new_st, in_beats=new_beats),
                            ctx=ctx,
                            toast=False,
                        )
                else:
                    orig_end = orig_start + orig_dur
                    if abs(dx_px) >= 6.0:
                        new_beats = round(max(0.05, min(orig_dur * 0.85, orig_end - beat)) * 20.0) / 20.0
                    else:
                        new_beats = float(self._pr_drag["orig_out_beats"])
                    if abs(new_st - float(self._pr_drag["last_st"])) > 1e-4 or abs(new_beats - float(self._pr_drag["last_beats"])) > 1e-4:
                        self._pr_drag["last_st"] = new_st
                        self._pr_drag["last_beats"] = new_beats
                        self.run_command(
                            format_command("note.set_slide", phrase.id, idx=idx, out_st=new_st, out_beats=new_beats),
                            ctx=ctx,
                            toast=False,
                        )
                return
            if mode == "resize":
                orig_s = float(self._pr_drag["orig_start"])
                min_d = min(self.snap_beats, self._cell_dur(orig_s, phrase))
                snapped_end = self._snap(max(orig_s + min_d * 0.5, beat), phrase)
                if snapped_end <= orig_s + 1e-4:
                    snapped_end = orig_s + self._cell_dur(orig_s, phrase)
                new_dur = max(0.0625, round(snapped_end - orig_s, 4))
                mask_node = self._active_mask_phrase(phrase)
                if mask_node is not None and self.pr_mask_enforce:
                    max_d = phrase_mask_max_dur(
                        mask_node.payload,
                        orig_s,
                        int(self._pr_drag["orig_pitch"]),
                        new_dur,
                    )
                    if max_d >= 0.125:
                        new_dur = min(new_dur, max_d)
                if abs(new_dur - float(self._pr_drag["last_dur"])) > 1e-6:
                    self._pr_drag["last_dur"] = new_dur
                    self.run_command(format_command("note.resize", phrase.id, idx=idx, dur=new_dur), ctx=ctx, toast=False)
            else:
                delta_b = beat - float(self._pr_drag["start_beat"])
                new_start = self._snap(max(self._pr_min_beat(), float(self._pr_drag["orig_start"]) + delta_b), phrase)
                eff_pitch = pitch
                mask_node = self._active_mask_phrase(phrase)
                if mask_node is not None and self.pr_mask_enforce:
                    if not phrase_mask_is_allowed(mask_node.payload, new_start, eff_pitch):
                        snapped_p = phrase_mask_nearest_pitch(mask_node.payload, new_start, eff_pitch)
                        if snapped_p is None:
                            return
                        if eff_pitch == int(self._pr_drag["last_pitch"]) and abs(new_start - float(self._pr_drag["last_start"])) > 1e-6:
                            return
                        eff_pitch = snapped_p
                if abs(new_start - float(self._pr_drag["last_start"])) > 1e-6 or eff_pitch != int(self._pr_drag["last_pitch"]):
                    self._pr_drag["last_start"] = new_start
                    prev_pitch = int(self._pr_drag["last_pitch"])
                    self._pr_drag["last_pitch"] = eff_pitch
                    self.run_command(
                        format_command("note.move", phrase.id, idx=idx, beat=new_start, pitch=eff_pitch),
                        ctx=ctx,
                        toast=False,
                    )
                    if eff_pitch != prev_pitch and self.audio is not None:
                        self.audio.audition_note(eff_pitch, velocity=0.8, duration_sec=0.22)

        @nb.on_event("pointer_up")
        def _on_pointer_up(_ctx: Any, _ev: dict[str, Any]) -> None:
            if self._zen_scrub_drag:
                self._zen_scrub_drag = False
                return
            was_drag = bool(self._tr_drag or self._mixer_drag or self._pr_drag or self._score_drag or self._sc_roll_drag)
            was_any_drag = bool(
                was_drag
                or getattr(self, "_pr_hscroll_drag", False)
                or getattr(self, "_pr_marquee", None)
                or getattr(self, "_pr_grid_drag", None)
                or getattr(self, "_sc_roll_marquee", None)
                or getattr(self, "_sc_roll_vscroll_drag", False)
                or getattr(self, "_sc_hscroll_drag", False)
                or getattr(self, "_sc_vscroll_drag", False)
                or getattr(self, "_tr_marquee", None)
                or getattr(self, "_tr_hscroll_drag", False)
                or getattr(self, "_tr_vscroll_drag", False)
                or getattr(self, "_curve_drag", None)
                or getattr(self, "_curve_hscroll_drag", False)
                or getattr(self, "_step_hscroll_drag", False)
                or getattr(self, "_step_vscroll_drag", False)
                or getattr(self, "_lab_drag", None)
                or getattr(self, "_lab_vscroll_drag", False)
                or getattr(self, "_lab_hscroll_drag", False) or getattr(self, "_take_ed_drag", None)
                or getattr(self, "_gd_stroke", None)
                or bool(getattr(self, "_list_vscroll_drag", ""))
            )
            was_fx_drag = bool(self._mixer_drag and self._mixer_drag.get("kind") == "fx_bar")
            ruler_drag = self._tr_ruler_drag
            self._tr_ruler_drag = None
            if ruler_drag is not None:
                if ruler_drag.get("moved"):
                    self._apply_track_loop_to_audio(seek_if_outside=True)
                else:
                    self._tr_selected_marker_beat = None
                    self._set_track_cursor_beat(float(ruler_drag.get("anchor_beat", 0.0)))
                    if self.audio is not None:
                        bpm_s = max(20.0, float(self._get_bpm()))
                        target_f = max(0, int(round(float(ruler_drag.get("anchor_beat", 0.0)) * (60.0 / bpm_s) * self.audio.sample_rate)))
                        self.audio.seek(target_f)
                self._render_studio(_ctx)
            if self._pr_drag and self._pr_drag.get("mode") == "paint":
                self._finish_phrase_paint_stroke(_ctx)
            elif self._pr_drag and self._pr_drag.get("mode") == "velocity":
                self._finish_phrase_velocity_drag(_ctx)
            self._pr_drag = None
            self._pr_hscroll_drag = False
            self._pr_marquee = None
            self._pr_grid_drag = None
            self._score_drag = None
            self._sc_roll_drag = None
            self._sc_roll_marquee = None
            self._sc_roll_vscroll_drag = False
            self._sc_hscroll_drag = False
            self._sc_vscroll_drag = False
            self._tr_drag = None
            self._tr_marquee = None
            self._tr_hscroll_drag = False
            self._tr_vscroll_drag = False
            self._mixer_drag = None
            self._curve_drag = None
            self._curve_hscroll_drag = False
            self._step_hscroll_drag = False
            self._step_vscroll_drag = False
            self._lab_drag = None; self._lab_vscroll_drag = False; self._lab_hscroll_drag = False
            self._handle_take_wave_pointer_up(_ctx)
            self._handle_gd_pointer_up(_ctx)
            self._handle_list_vscroll_pointer("up", "", _ev)
            if was_fx_drag and self._fx_pending_edits:
                self._fx_dirty_at = 0.0
                if self._meter_thread is None:
                    self.flush_fx_slider_edits(force=True)
            if was_drag and self._live_audio_sync_dirty:
                self._live_audio_sync_at = 0.0
                if self._meter_thread is None:
                    self.flush_live_audio_sync(force=True)
            if not was_any_drag and ruler_drag is None and hasattr(_ctx, "suppress_full_render"):
                _ctx.suppress_full_render()

        @nb.on_event("wheel")
        def _on_wheel(ctx: Any, ev: dict[str, Any]) -> None:
            rid = str(ev.get("region_id") or "")
            dx = float(ev.get("dx", 0.0))
            dy = float(ev.get("dy", 0.0))
            if rid == "take_wave_canvas" and self._handle_take_wave_wheel(dx, dy, ev, ctx):
                return
            if rid == "gesture_draw_canvas" and self._handle_gd_wheel(dx, dy, ev):
                return
            if self._handle_list_vscroll_wheel(rid, dy, ctx):
                return
            if rid == "piano_roll_hscroll":
                self._set_pr_left_beat(self.pr_left_beat + (-dx if abs(dx) > 1e-6 else -dy) * 1.5); return
            if rid == "track_vscroll":
                self._set_tr_scroll_y(self.tr_scroll_y - dy * 48.0)
                return
            if self._handle_track_wheel(ctx, rid, dx, dy, ev):
                return
            if rid in ("curve_canvas", "curve_hscroll"):
                focal = self._focal_node()
                if focal is not None and focal.kind == "curve":
                    mods = ev.get("modifiers") or {}
                    _cx, _cy, cw, _ch = self._curve_rect
                    plot_w = max(40.0, cw - 54.0 - 20.0)
                    _pp, p_au = self._curve_parent_phrase(focal)
                    _mb, _vn, _vx, left_b, _ppb, vis_b, _ml = self._curve_view_params(focal, plot_w, parent_au=p_au)
                    if mods.get("ctrl") and rid == "curve_canvas":
                        loc = ev.get("local")
                        a_frac = max(0.0, min(1.0, (float(loc[0]) - 54.0) / plot_w)) if isinstance(loc, list) and len(loc) >= 1 else 0.5
                        self._curve_zoom(focal, 1.15 if dy > 0 else 0.87, anchor_frac=a_frac)
                    else:
                        delta_h = -dx if abs(dx) > 1e-6 else -dy
                        step_b = max(0.5, vis_b * 0.14)
                        self._set_curve_left_beat(focal, left_b + delta_h * step_b)
                return

            if rid == "track_roll_grid":
                mods = ev.get("modifiers") or {}
                if mods.get("ctrl"):
                    self.tr_px_per_beat = max(TR_ZOOM_MIN, min(TR_ZOOM_MAX, round(self.tr_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                    self._set_tr_left_beat(self.tr_left_beat)
                elif mods.get("shift") or abs(dx) > 1e-6:
                    delta_h = -dx if abs(dx) > 1e-6 else -dy
                    self._set_tr_left_beat(self.tr_left_beat + delta_h * 2.0)
                else:
                    self._tr_roll_top_pitch = max(48, min(108, self._tr_roll_top_pitch + (2 if dy > 0 else -2)))
                return
            if rid == "phrase_score_canvas":
                mods = ev.get("modifiers") or {}
                if mods.get("ctrl"):
                    new_z = max(PR_ZOOM_MIN, min(PR_ZOOM_MAX, round(self.pr_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                    self.run_command(format_command("view.zoom", new_z), ctx=ctx, toast=False)
                else:
                    delta_h = -dx if abs(dx) > 1e-6 else -dy
                    self._set_pr_left_beat(self.pr_left_beat + delta_h * 1.5)
                return
            if rid == "score_hscroll":
                delta_h = -dx if abs(dx) > 1e-6 else -dy
                self._set_sc_left_beat(self.sc_left_beat + delta_h * 1.5)
                return
            if rid == "score_vscroll":
                self._set_sc_scroll_y(self.sc_scroll_y - dy * 48.0)
                return
            if self._handle_score_roll_wheel(rid, dx, dy, ev.get("modifiers") or {}):
                return
            if rid == "score_canvas":
                mods = ev.get("modifiers") or {}
                if mods.get("ctrl"):
                    self.sc_px_per_beat = max(SC_ZOOM_MIN, min(SC_ZOOM_MAX, round(self.sc_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                    self._set_sc_left_beat(self.sc_left_beat)
                elif mods.get("shift") or abs(dx) > 1e-6:
                    delta_h = -dx if abs(dx) > 1e-6 else -dy
                    self._set_sc_left_beat(self.sc_left_beat + delta_h * 1.5)
                elif self._sc_max_scroll_y() > 1e-4:
                    self._set_sc_scroll_y(self.sc_scroll_y - dy * 48.0)
                else:
                    self._set_sc_left_beat(self.sc_left_beat - dy * 1.5)
                return
            if rid in ("step_grid", "step_hscroll", "step_vscroll") or rid.startswith(("step_row:", "step_len:", "step_clear:")):
                mods = ev.get("modifiers") or {}
                phrase = self._active_phrase()
                w_delta = dx if abs(dx) > 1e-6 else dy
                self._step_wheel_accum += w_delta
                steps = 0
                while self._step_wheel_accum >= 0.55:
                    steps -= 1
                    self._step_wheel_accum -= 0.55
                while self._step_wheel_accum <= -0.55:
                    steps += 1
                    self._step_wheel_accum += 0.55
                if steps != 0:
                    max_row_sc = int(getattr(self, "_step_max_scroll_row", 0))
                    want_vscroll = (
                        rid == "step_vscroll"
                        or (rid != "step_hscroll" and max_row_sc > 0 and not mods.get("shift") and abs(dx) <= 1e-6)
                    )
                    if want_vscroll:
                        if not self._step_scroll_rows_by(steps) and hasattr(ctx, "suppress_full_render"):
                            ctx.suppress_full_render()
                    else:
                        max_bars = max(1, int(math.ceil(float(phrase.payload.get("length_bars", 4.0))))) if phrase else 4
                        self.step_bar_idx = max(0, min(max_bars - 1, self.step_bar_idx + steps))
                        self._step_manual_nav_at = time.monotonic()
                elif hasattr(ctx, "suppress_full_render"):
                    ctx.suppress_full_render()
                return

            if rid == "lab_hscroll":
                delta_h = -dx if abs(dx) > 1e-6 else -dy
                bout = self._lab_board_out
                max_l = max(0.0, (bout.total_beats - bout.grid_w / max(10.0, bout.px_per_beat))) if bout else 64.0
                self._lab_left_beat = max(0.0, min(max_l, round(self._lab_left_beat + delta_h * 2.0, 2)))
                self._render_studio(ctx)
                return

            if rid in ("lab_board", "lab_key_rail", "lab_vscroll"):
                mods = ev.get("modifiers") or {}
                if rid == "lab_board" and mods.get("ctrl"):
                    self._lab_px_per_beat = max(14.0, min(96.0, round(self._lab_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                elif rid == "lab_board" and (abs(dx) > 1e-6 or mods.get("shift") or mods.get("alt")):
                    delta_h = -dx if abs(dx) > 1e-6 else -dy
                    bout = self._lab_board_out
                    max_l = max(0.0, (bout.total_beats - bout.grid_w / max(10.0, bout.px_per_beat)) + 4.0) if bout else 64.0
                    self._lab_left_beat = max(0.0, min(max_l, round(self._lab_left_beat + delta_h * 2.0, 2)))
                else:
                    self._lab_wheel_accum += dy
                    steps = 0
                    while self._lab_wheel_accum >= 0.45:
                        steps += 1
                        self._lab_wheel_accum -= 0.45
                    while self._lab_wheel_accum <= -0.45:
                        steps -= 1
                        self._lab_wheel_accum += 0.45
                    if steps != 0:
                        min_top = LAB_MIN_PITCH + LAB_VISIBLE_PITCH_ROWS - 1
                        self._lab_top_pitch = max(min_top, min(LAB_MAX_PITCH, self._lab_top_pitch + steps))
                self._render_studio(ctx)
                return

            if rid == "pr_grid_badge":
                self._context_menu = None
                self._pr_grid_sel = None
                self._render_studio(ctx)
                return

            if rid == "pr_grid_ruler":
                self._context_menu = None
                phrase = self._active_phrase()
                loc = ev.get("local")
                if phrase is None or not isinstance(loc, list) or len(loc) < 1:
                    return
                lx_r = float(loc[0])
                min_b = self._pr_min_beat()
                total_b = self._pr_total_beats()
                raw_b = max(min_b, min(total_b, self.pr_left_beat + lx_r / max(12.0, self.pr_px_per_beat)))
                beat_i = min(max(min_b, math.floor(raw_b)), max(min_b, total_b - 1.0))
                rg = normalize_rhythm_grid(phrase.metadata.get("rhythm_grid"))

                # Right-click a beat on the Grid Ruler cycles `÷3 -> ÷5 -> Sw66 -> Clear` in 1 click!
                if btn == "right":
                    cur_sp = next((sp for sp in rg["spans"] if sp["start"] <= raw_b + 1e-3 and raw_b < sp["end"] + 1e-3), None)
                    if cur_sp is None:
                        self.run_command(format_command("phrase.set_grid", phrase.id, span=f"{beat_i:g}:{beat_i + 1.0:g}", div=3), ctx=ctx, toast=False)
                    elif int(cur_sp["div"]) == 3 and not cur_sp.get("ratios"):
                        self.run_command(format_command("phrase.set_grid", phrase.id, span=f"{cur_sp['start']:g}:{cur_sp['end']:g}", div=5), ctx=ctx, toast=False)
                    elif int(cur_sp["div"]) == 5 and not cur_sp.get("ratios"):
                        self.run_command(format_command("phrase.set_grid", phrase.id, span=f"{cur_sp['start']:g}:{cur_sp['end']:g}", div=2, ratios="2,1"), ctx=ctx, toast=False)
                    else:
                        self.run_command(format_command("phrase.set_grid", phrase.id, clear_span=f"{cur_sp['start']:g}:{cur_sp['end']:g}"), ctx=ctx, toast=False)
                    return

                if btn != "left":
                    return

                # Check if user grabbed the internal divider handle of an existing 2-way weighted/swing span
                for sp in rg["spans"]:
                    if int(sp["div"]) == 2 and sp.get("ratios") and len(sp["ratios"]) == 2:
                        r0, r1 = float(sp["ratios"][0]), float(sp["ratios"][1])
                        split_b = float(sp["start"]) + (float(sp["end"]) - float(sp["start"])) * (r0 / max(1e-6, r0 + r1))
                        div_lx = (split_b - self.pr_left_beat) * self.pr_px_per_beat
                        if abs(lx_r - div_lx) <= 8.0:
                            self._pr_grid_sel = (float(sp["start"]), float(sp["end"]))
                            self._pr_grid_drag = {
                                "kind": "swing_div",
                                "start": float(sp["start"]),
                                "end": float(sp["end"]),
                                "last_pct": int(round(100.0 * r0 / max(1e-6, r0 + r1))),
                            }
                            return

                # Otherwise start selecting a beat/span range `[s0, s1)` on the Grid Ruler!
                self._pr_grid_sel = (beat_i, min(total_b, beat_i + 1.0))
                self._pr_grid_drag = {"kind": "span_sel", "anchor": beat_i}
                self._render_studio(ctx)
                return

            if rid not in ("piano_roll", "piano_roll_vscroll"):
                return
            mods = ev.get("modifiers") or {}
            if mods.get("ctrl"):
                new_z = max(PR_ZOOM_MIN, min(PR_ZOOM_MAX, round(self.pr_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                self.run_command(format_command("view.zoom", new_z), ctx=ctx, toast=False)
                return
            if abs(dx) > 1e-6 or mods.get("shift") or mods.get("alt"):
                delta_h = -dx if abs(dx) > 1e-6 else -dy
                self._set_pr_left_beat(self.pr_left_beat + delta_h * 1.5)
                return
            # Fractional wheel accumulator (`SPEC-015` §4.4 — smooth 1-row steps!)
            self._pr_scroll_accum += dy
            steps = 0
            while self._pr_scroll_accum >= PR_WHEEL_THRESHOLD:
                steps += 1
                self._pr_scroll_accum -= PR_WHEEL_THRESHOLD
            while self._pr_scroll_accum <= -PR_WHEEL_THRESHOLD:
                steps -= 1
                self._pr_scroll_accum += PR_WHEEL_THRESHOLD
            if steps != 0:
                min_top = MIN_PITCH + VISIBLE_PITCH_ROWS - 1
                self.pr_top_pitch = max(min_top, min(MAX_PITCH, self.pr_top_pitch + steps))

        @nb.on_event("key")
        def _on_key(ctx: Any, ev: dict[str, Any]) -> None:
            key = str(ev.get("key", ""))
            mods = ev.get("modifiers") or {}
            ctrl = bool(mods.get("ctrl") or mods.get("meta"))
            shift = bool(mods.get("shift"))

            if self.show_cartridge_browser and self._handle_cartridge_browser_key(key, mods, ctx):
                return

            if key == "Escape":
                if self._context_menu is not None:
                    self._context_menu = None
                elif self._is_board_view_active() and self._lab_tool == "cut":
                    self._lab_tool = "select"
                    self._lab_cut_hover_beat = None
                    self._lab_cut_hover_block_id = None
                    self._render_studio(ctx)
                elif self.show_compose:
                    self.show_compose = False
                elif self.show_voice_designer:
                    self.show_voice_designer = False
                elif self.show_projects_modal:
                    self.show_projects_modal = False
                elif self.show_inst_modal:
                    self.close_inst_modal()
                elif self.show_export_modal:
                    self.show_export_modal = False
                elif self.show_midi_modal:
                    self.show_midi_modal = False
                elif self.show_mic_modal:
                    self.show_mic_modal = False
                elif self.show_song_info:
                    self._flush_song_info_drafts(ctx=ctx, toast=False)
                    self.show_song_info = False
                elif self.show_song_form:
                    self.show_song_form = False
                elif getattr(self, "show_rekey_modal", False):
                    self.show_rekey_modal = False
                elif getattr(self, "show_compass_modal", False):
                    self.show_compass_modal = False
                elif getattr(self, "show_cp_modal", False):
                    self.show_cp_modal = False
                elif self.show_help:
                    self.show_help = False
                elif self.show_transcript:
                    self.show_transcript = False
                elif self.zen_mode:
                    self.run_command("view.zen off", ctx=ctx, toast=False)
                elif self._exit_phrase_tools(ctx):
                    pass
                elif self.view_mode == "editor":
                    self.run_command("view.canvas", ctx=ctx, toast=False)
                return

            if key == "Tab" and not ctrl and not shift and not bool(mods.get("alt")):
                if not (
                    self._context_menu
                    or self.show_compose
                    or self.show_voice_designer
                    or self.show_projects_modal
                    or self.show_inst_modal
                    or self.show_export_modal
                    or self.show_midi_modal
                    or self.show_mic_modal
                    or self.show_song_info
                    or self.show_song_form
                    or getattr(self, "show_rekey_modal", False)
                    or getattr(self, "show_compass_modal", False)
                    or getattr(self, "show_cp_modal", False)
                    or self.show_help
                ):
                    self.run_command("view.zen toggle", ctx=ctx, toast=False)
                    return

            if self._is_board_view_active() and not ctrl and not bool(mods.get("alt")) and key.lower() == "c":
                self._lab_tool = "select" if self._lab_tool == "cut" else "cut"
                self._lab_cut_hover_beat = None
                self._lab_cut_hover_block_id = None
                self._render_studio(ctx)
                return
            if self._handle_phrase_tool_key(ctx, key, ctrl, mods):
                return

            if key == "F9":
                self.toggle_video_recording(ctx=ctx)
                return

            if key in ("F1", "?"):
                self._context_menu = None
                self.show_compose = False
                self.show_help = not self.show_help
                return

            if ctrl and key.lower() == "b":
                self.run_command("view.toggle_outliner", ctx=ctx, toast=False)
                return
            if ctrl and key.lower() == "z":
                self.run_command("history.redo" if shift else "history.undo", ctx=ctx)
                return
            if ctrl and key.lower() == "y":
                self.run_command("history.redo", ctx=ctx)
                return

            if key == "Enter" and self.view_mode == "canvas" and self.focal_node_id:
                self.run_command(format_command("view.focus", self.focal_node_id, open_editor=True), ctx=ctx, toast=False)
                return

            if key == "Home":
                focal = self._focal_node()
                if focal is not None and focal.kind in ("track", "mix_board", "mix_channel", "fx_chain"):
                    self._set_track_cursor_beat(0.0)
                    self.tr_left_beat = 0.0
                    if self.is_playing and self.play_mode == "track" and self.audio is not None:
                        self.audio.seek(0)
                    return
                if focal is not None and focal.kind == "phrase":
                    self._set_pr_left_beat(self._pr_min_beat())
                    self.step_bar_idx = 0
                    if self.is_playing and self.play_mode == "melody" and self.audio is not None:
                        self.audio.seek(0)
                    return

            if key in ("ArrowLeft", "ArrowRight", "Left", "Right") and not ctrl and not bool(mods.get("alt")):
                if not (
                    self._context_menu
                    or self.show_compose
                    or self.show_voice_designer
                    or self.show_projects_modal
                    or self.show_inst_modal
                    or self.show_export_modal
                    or self.show_midi_modal
                    or self.show_song_info
                    or self.show_song_form
                    or getattr(self, "show_rekey_modal", False)
                    or getattr(self, "show_compass_modal", False)
                    or getattr(self, "show_cp_modal", False)
                    or self.show_help
                    or self.show_cartridge_browser
                ):
                    focal = self._focal_node()
                    if focal is not None and focal.kind in ("track", "mix_board", "mix_channel", "fx_chain"):
                        tr = focal if focal.kind == "track" else self._active_track()
                        cur_b = float(getattr(self, "_tr_cursor_beat", None) or 0.0)
                        direction = 1.0 if key in ("ArrowRight", "Right") else -1.0
                        if shift and tr is not None:
                            tr_p = tr.payload or {}
                            base_ts = str(tr_p.get("time_sig") or "4/4")
                            mcs = list(tr_p.get("meter_changes") or ())
                            from core.kinds import bar_to_start_beat, beat_to_bar_and_offset

                            bar_no, off_b = beat_to_bar_and_offset(cur_b, base_ts, mcs)
                            if direction < 0 and off_b > 1e-3:
                                tgt_bar = bar_no
                            else:
                                tgt_bar = max(1, bar_no + int(direction))
                            new_b = float(bar_to_start_beat(tgt_bar, base_ts, mcs))
                        else:
                            new_b = cur_b + direction
                        max_b = float(self._tr_total_beats(tr)) if tr is not None else max(32.0, cur_b + 4.0)
                        new_b = max(0.0, min(max_b, new_b))
                        self._set_track_cursor_beat(new_b)
                        if tr is not None:
                            vis_b = self._tr_visible_beats(tr)
                            if vis_b > 1.0:
                                if new_b < self.tr_left_beat:
                                    self._set_tr_left_beat(max(0.0, new_b - vis_b * 0.15), tr)
                                elif new_b > self.tr_left_beat + vis_b * 0.92:
                                    self._set_tr_left_beat(new_b - vis_b * 0.85, tr)
                        if self.is_playing and self.play_mode == "track" and self.audio is not None:
                            self.audio.seek(self._track_beat_to_frame(new_b))
                        self._render_studio(ctx)
                        return

            if key == "Space":
                focal = self._focal_node()
                if focal is not None and focal.kind in ("track", "mix_board", "mix_channel", "fx_chain"):
                    mode = "track"
                elif focal is not None and focal.kind == "score":
                    mode = "score"
                elif focal is not None and focal.kind == "realization":
                    mode = "realization"
                else:
                    mode = "melody"
                self.toggle_playback(mode=mode, force_stop_any=True)
                return

            if ctrl and key.lower() == "a" and self.view_mode == "editor":
                focal = self._focal_node()
                if focal is not None and focal.kind == "phrase":
                    self.selected_note_indices = set(range(len(focal.payload.get("notes") or [])))
                elif focal is not None and focal.kind == "score" and self.score_view_mode == "roll":
                    _st, p_sc, _vn, _c = self._score_selected_staff_bundle(focal)
                    if p_sc is not None:
                        self.selected_note_indices = set(range(len(p_sc.payload.get("notes") or [])))
                elif focal is not None and focal.kind == "track":
                    self._tr_selected_clip_ids = {str(cl["clip_id"]) for cl in (focal.payload.get("clips") or ())}
                    self._tr_selected_auto_ids = {str(au["auto_id"]) for au in (focal.payload.get("automations") or ())}
                return

            if ctrl and key.lower() == "c" and self.view_mode == "editor":
                focal = self._focal_node()
                p_tgt = focal if (focal is not None and focal.kind == "phrase") else (
                    self._score_selected_staff_bundle(focal)[1]
                    if (focal is not None and focal.kind == "score" and self.score_view_mode == "roll")
                    else None
                )
                if p_tgt is not None and self.selected_note_indices:
                    notes = p_tgt.payload.get("notes") or []
                    sel = [dict(notes[i]) for i in sorted(self.selected_note_indices) if 0 <= i < len(notes)]
                    if sel:
                        min_b = min(float(n.get("start_beat", 0.0)) for n in sel)
                        self._note_clipboard = [
                            {
                                "start_beat": float(n.get("start_beat", 0.0)) - min_b,
                                "dur_beats": _note_dur(n),
                                "pitch": int(n.get("pitch", 60)),
                                "velocity": int(n.get("velocity", 96)),
                            }
                            for n in sel
                        ]
                        ctx.toast(f"Copied {len(sel)} note(s)")
                elif focal is not None and focal.kind == "track":
                    self._track_copy_selected(ctx)
                return

            if ctrl and key.lower() == "v" and self.view_mode == "editor":
                focal = self._focal_node()
                p_tgt = focal if (focal is not None and focal.kind == "phrase") else (
                    self._score_selected_staff_bundle(focal)[1]
                    if (focal is not None and focal.kind == "score" and self.score_view_mode == "roll")
                    else None
                )
                if p_tgt is not None and p_tgt.is_editable and self._note_clipboard:
                    notes = p_tgt.payload.get("notes") or []
                    if self.selected_note_indices:
                        sel_notes = [notes[i] for i in self.selected_note_indices if 0 <= i < len(notes)]
                        offset_b = max((float(n.get("start_beat", 0.0)) + _note_dur(n) for n in sel_notes), default=0.0)
                    else:
                        offset_b = max((float(n.get("start_beat", 0.0)) + _note_dur(n) for n in notes), default=0.0)
                    res = self.run_command(
                        format_command("note.paste", p_tgt.id, notes_json=json.dumps(self._note_clipboard), offset_beat=offset_b),
                        ctx=ctx,
                    )
                    if res.ok and res.data.get("indices"):
                        self.selected_note_indices = set(int(i) for i in res.data["indices"])
                elif focal is not None and focal.kind == "track" and focal.is_editable:
                    self._track_paste_clipboard(ctx, from_keyboard=True)
                return

            if ctrl and key.lower() == "d" and self.view_mode == "editor":
                focal = self._focal_node()
                p_tgt = focal if (focal is not None and focal.kind == "phrase") else (
                    self._score_selected_staff_bundle(focal)[1]
                    if (focal is not None and focal.kind == "score" and self.score_view_mode == "roll")
                    else None
                )
                if p_tgt is not None and p_tgt.is_editable and self.selected_note_indices:
                    notes = p_tgt.payload.get("notes") or []
                    sel = [dict(notes[i]) for i in sorted(self.selected_note_indices) if 0 <= i < len(notes)]
                    if sel:
                        min_b = min(float(n.get("start_beat", 0.0)) for n in sel)
                        max_e = max(float(n.get("start_beat", 0.0)) + _note_dur(n) for n in sel)
                        rel = [
                            {
                                "start_beat": float(n.get("start_beat", 0.0)) - min_b,
                                "dur_beats": _note_dur(n),
                                "pitch": int(n.get("pitch", 60)),
                                "velocity": int(n.get("velocity", 96)),
                            }
                            for n in sel
                        ]
                        res = self.run_command(
                            format_command("note.paste", p_tgt.id, notes_json=json.dumps(rel), offset_beat=max_e),
                            ctx=ctx,
                        )
                        if res.ok and res.data.get("indices"):
                            self.selected_note_indices = set(int(i) for i in res.data["indices"])
                elif focal is not None and focal.kind == "track" and focal.is_editable:
                    if shift:
                        self._track_fork_selected(ctx, place="after")
                    else:
                        self._track_duplicate_selected(ctx, from_keyboard=True)
                return

            if not ctrl and not mods.get("alt") and key.lower() == "s" and self.view_mode == "editor":
                focal = self._focal_node()
                if focal is not None and focal.kind == "track" and focal.is_editable and self._tr_selected_clip_id:
                    self._track_split_selected(ctx)
                    return

            if key in ("ArrowUp", "ArrowDown") and self.view_mode == "editor":
                focal = self._focal_node()
                alt = bool(mods.get("alt"))
                if shift or alt:
                    semi = (12 if shift else 1) * (1 if key == "ArrowUp" else -1)
                    if focal is not None and focal.kind == "phrase" and focal.is_editable:
                        self._transpose_active_phrase_notes(ctx, semi)
                        return
                    if focal is not None and focal.kind == "score" and self.score_view_mode == "roll":
                        _st, p_sc, _vn, _c = self._score_selected_staff_bundle(focal)
                        if p_sc is not None and p_sc.is_editable and self.selected_note_indices:
                            idx_s = ",".join(str(i) for i in sorted(self.selected_note_indices))
                            self.run_command(format_command("note.move_many", p_sc.id, indices=idx_s, dbeat=0.0, dpitch=semi), ctx=ctx, toast=False)
                            return

            if key.lower() in ("delete", "backspace", "del"):
                if (
                    self._context_menu
                    or self.show_compose
                    or self.show_voice_designer
                    or self.show_projects_modal
                    or self.show_inst_modal
                    or self.show_export_modal
                    or self.show_midi_modal
                    or self.show_mic_modal
                    or self.show_song_info
                    or self.show_song_form
                    or getattr(self, "show_rekey_modal", False)
                    or getattr(self, "show_compass_modal", False)
                    or getattr(self, "show_cp_modal", False)
                    or self.show_help
                    or self.show_cartridge_browser
                ):
                    return
                if self.view_mode == "editor":
                    focal = self._focal_node()
                    p_tgt = focal if (focal is not None and focal.kind == "phrase") else (
                        self._score_selected_staff_bundle(focal)[1]
                        if (focal is not None and focal.kind == "score" and self.score_view_mode == "roll")
                        else None
                    )
                    if p_tgt is not None and self.selected_note_indices:
                        if not p_tgt.is_editable:
                            ctx.toast("Derived phrase is read-only — click Thaw ƒ to hand-edit")
                            return
                        notes = p_tgt.payload.get("notes") or []
                        valid = sorted(i for i in self.selected_note_indices if 0 <= i < len(notes))
                        self.selected_note_indices.clear()
                        if len(valid) == 1:
                            self.run_command(format_command("note.delete", p_tgt.id, idx=valid[0]), ctx=ctx)
                        elif len(valid) > 1:
                            self.run_command(
                                format_command("note.delete_many", p_tgt.id, indices=",".join(str(i) for i in valid)),
                                ctx=ctx,
                            )
                        return
                    if focal is not None and focal.kind == "track" and focal.is_editable and (self._tr_selected_clip_ids or self._tr_selected_auto_ids):
                        cids = sorted(self._tr_selected_clip_ids)
                        aids = sorted(self._tr_selected_auto_ids)
                        self._tr_selected_clip_ids.clear()
                        self._tr_selected_auto_ids.clear()
                        if len(cids) + len(aids) > 1:
                            self.run_command(
                                format_command(
                                    "track.delete_many",
                                    focal.id,
                                    clips=",".join(cids) if cids else None,
                                    autos=",".join(aids) if aids else None,
                                ),
                                ctx=ctx,
                            )
                        elif len(cids) == 1:
                            self.run_command(format_command("track.delete_clip", focal.id, clip_id=cids[0]), ctx=ctx)
                        elif len(aids) == 1:
                            self.run_command(format_command("track.delete_auto", focal.id, auto_id=aids[0]), ctx=ctx)
                        return
                    armed_id = getattr(self, "_dag_delete_armed_id", None)
                    if armed_id and armed_id in self.controller.graph:
                        self._dag_delete_armed_id = None
                        res = self.run_command(
                            format_command("node.delete", armed_id, cascade=True if shift else None),
                            ctx=ctx,
                            toast=False,
                        )
                        if res.ok:
                            ctx.toast(f"Deleted {armed_id} (Ctrl+Z to undo)")
                        elif not shift and ("depend" in (res.error or "").lower() or "downstream" in (res.error or "").lower()):
                            ctx.toast(f"{res.error} · Shift+Delete to cascade")
                        else:
                            ctx.toast(res.error or f"Could not delete {armed_id}")
                        return
                elif self.view_mode == "canvas":
                    nid = self.selected_entity_id
                    if nid and nid in self.controller.graph:
                        self._dag_delete_armed_id = None
                        res = self.run_command(
                            format_command("node.delete", nid, cascade=True if shift else None),
                            ctx=ctx,
                            toast=False,
                        )
                        if res.ok:
                            ctx.toast(f"Deleted {nid} (Ctrl+Z to undo)")
                        elif not shift and ("depend" in (res.error or "").lower() or "downstream" in (res.error or "").lower()):
                            ctx.toast(f"{res.error} · Shift+Delete to cascade")
                        else:
                            ctx.toast(res.error or f"Could not delete {nid}")
                        return

