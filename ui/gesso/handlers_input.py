"""Universal HitRegion pointer, drag, wheel, keyboard, and render callback handlers."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


class GessoInputHandlersMixin:
    def _wire_input_handlers(self, nb: Any) -> None:
        # --- Universal HitRegion Pointer / Wheel / Key Handlers ---

        @nb.on_event("pointer_down")
        def _on_pointer_down(ctx: Any, ev: dict[str, Any]) -> None:
            rid = str(ev.get("region_id") or "")
            btn = str(ev.get("button", "left"))
            scr = ev.get("screen") or [200.0, 120.0]
            sx, sy = float(scr[0]), float(scr[1])
            if self.recorder.is_recording:
                self.recorder.record_cursor(sx, sy, clicked=True)
            clicks = int(ev.get("clicks", 1))
            if not rid.startswith("outliner:") and not rid.startswith("card:"):
                self._dag_delete_armed_id = None

            # Clicking backdrop closes open context menu, compose modal, or help card cleanly
            if rid == "ctx_backdrop":
                self._context_menu = None
                return
            if rid == "compose_backdrop":
                self.show_compose = False
                return
            if rid == "vd_backdrop":
                self.show_voice_designer = False
                return
            if rid == "help_backdrop":
                self.show_help = False
                return
            if rid == "song_info_backdrop":
                self._flush_song_info_drafts(ctx=ctx, toast=False)
                self.show_song_info = False
                return
            if rid == "projects_backdrop":
                self.show_projects_modal = False
                return
            if self._handle_list_vscroll_pointer("down", rid, ev, ctx):
                return
            if self.show_cartridge_browser and self._handle_cartridge_browser_pointer(rid, sx, sy, clicks, ctx):
                return
            if self.show_inst_modal and self._handle_inst_modal_pointer(rid, ctx):
                return
            if rid == "export_backdrop":
                self.show_export_modal = False
                return
            if rid == "zen_scrubber" and btn == "left":
                self._zen_scrub_drag = True
                self._seek_zen_scrubber(sx)
                return
            if (rid == "sampler_wave_canvas" or rid.startswith("sampler_pad:")) and self._handle_sampler_pointer(rid, btn, sx, sy, ev, ctx):
                return
            if rid == "take_wave_canvas" and self._handle_take_wave_pointer_down(btn, sx, sy, ctx):
                return
            if rid.startswith("chd_key:") and btn == "left" and self._handle_harmony_key_hit(rid, ctx):
                return

            # Universal right-click on ANY node surface (`node:<id>`, `crumb:<id>`, `card:<id>`)
            if rid.startswith("node:"):
                target_id = rid[len("node:") :]
                if btn == "right" and target_id in self.controller.graph:
                    self.open_context_menu(target_id, sx, sy)
                return

            # Collapsible DAG Outliner section headers (`outliner_sec:<TITLE>`) (`WRK-049`)
            if rid.startswith("outliner_sec:"):
                sec_t = rid[len("outliner_sec:") :]
                if btn == "left":
                    if sec_t in self._outliner_collapsed:
                        self._outliner_collapsed.discard(sec_t)
                    else:
                        self._outliner_collapsed.add(sec_t)
                    self._render_studio(ctx)
                return

            # 1-click `◈` chamber toggle on VOICES rows in Outliner (switch chambered Voice without leaving Track!)
            if rid.startswith("outliner_chamber:"):
                vid = rid[len("outliner_chamber:") :]
                if btn == "left" and vid in self.controller.graph and self.controller.graph.get(vid).kind == "voice":
                    self._set_voice(vid)
                    ctx.toast(f"Chambered voice: {_display_name(self.controller.graph.get(vid))}")
                return

            # Left DAG Outliner row clicks (`outliner:<node_id>`)
            # `◉`/`✦` button inside Outliner: pick existing Take for (Phrase + chambered Voice) or render & place it!
            if rid.startswith("outliner_render_add:") or rid.startswith("outliner_add:"):
                is_render_add = rid.startswith("outliner_render_add:")
                src_id = rid[len("outliner_render_add:") :] if is_render_add else rid[len("outliner_add:") :]
                if btn != "left" or src_id not in self.controller.graph:
                    return
                tr = self._active_track()
                if tr is None or not tr.is_editable or tr.id == src_id:
                    return
                lanes = list(tr.payload.get("lanes") or [])
                lane_id = self._tr_selected_lane_id if any(ln.get("lane_id") == self._tr_selected_lane_id for ln in lanes) else (lanes[0]["lane_id"] if lanes else "lane_1")
                next_beat = self._resolve_track_insert_beat(tr, lane_id)
                src_n_add = self.controller.graph.get(src_id)
                add_voice = self._active_voice().id if (src_n_add.kind == "phrase" and self._active_voice() is not None) else None
                cmd_kw: dict[str, Any] = {"lane": lane_id, "beat": next_beat, "voice": add_voice}
                if is_render_add and src_n_add.kind == "phrase":
                    cmd_kw["render"] = True
                    cmd_kw["seed"] = self.seed_value
                    cmd_kw["async"] = True
                res = self.run_command(format_command("track.add_clip", tr.id, src_id, **cmd_kw), ctx=ctx)
                if res.ok and res.data.get("clip_id"):
                    self._tr_selected_clip_ids = {str(res.data["clip_id"])}
                    self._tr_selected_auto_ids.clear()
                    self._mark_track_selection_changed()
                    tr_now = self._active_track()
                    cl_new = next((c for c in ((tr_now.payload.get("clips") or ()) if tr_now else ()) if str(c.get("clip_id")) == str(res.data["clip_id"])), None)
                    dur_b = self._clip_duration_beats(cl_new) if cl_new is not None else 4.0
                    self._ensure_track_range_visible(tr_now, next_beat, next_beat + dur_b)
                return

            if rid.startswith("outliner:"):
                target_id = rid[len("outliner:") :]
                if target_id not in self.controller.graph:
                    return
                if btn == "right":
                    self.open_context_menu(target_id, sx, sy)
                elif btn == "left":
                    self._dag_delete_armed_id = target_id
                    self.run_command(format_command("view.focus", target_id, open_editor=True), ctx=ctx, toast=False)
                return

            # Revolver chamber clicks (`revolver:<kind>`) — supports 1-click create when chamber is empty (`BUG-100`)
            if rid.startswith("revolver:"):
                kind = rid[len("revolver:") :]
                self._handle_revolver_chamber_click(kind, btn, sx, sy, ctx)
                return

            if rid.startswith("crumb:"):
                target_id = rid[len("crumb:") :]
                if target_id not in self.controller.graph:
                    return
                if btn == "right":
                    self.open_context_menu(target_id, sx, sy)
                elif btn == "left":
                    self.run_command(
                        format_command("view.focus", target_id, open_editor=True),
                        ctx=ctx,
                        toast=False,
                    )
                return

            if rid.startswith("card:"):
                target_id = rid[len("card:") :]
                if target_id not in self.controller.graph:
                    return
                self._dag_delete_armed_id = target_id
                self._hook_node_selected(target_id)
                if btn == "right":
                    self.open_context_menu(target_id, sx, sy)
                elif btn == "left" and clicks >= 2:
                    self.run_command(format_command("view.focus", target_id, open_editor=True), ctx=ctx, toast=False)
                return

            if rid == "piano_roll_hscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1:
                    self._pr_hscroll_drag = True
                    self._hscroll_from_local_x(float(loc[0]))
                return

            if rid == "track_hscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1:
                    self._tr_hscroll_drag = True
                    self._tr_hscroll_from_local_x(float(loc[0]))
                return

            if rid == "track_vscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 2:
                    self._tr_vscroll_drag = True
                    self._tr_vscroll_from_local_y(float(loc[1]))
                return

            if rid == "curve_hscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1:
                    self._curve_hscroll_drag = True
                    self._curve_hscroll_from_local_x(float(loc[0]))
                return

            if rid == "curve_canvas":
                self._context_menu = None
                loc = ev.get("local")
                if not isinstance(loc, list) or len(loc) < 2:
                    return
                self._handle_curve_pointer_down(ctx, float(loc[0]), float(loc[1]), btn)
                return

            if rid.startswith("tr_roll_staff:"):
                if btn == "left":
                    self._tr_roll_staff_idx = int(rid.split(":", 1)[1])
                return

            if rid.startswith("tr_roll_ghost:"):
                if btn == "left":
                    sid_g = rid.split(":", 1)[1]
                    if sid_g in self._tr_roll_hidden_staves:
                        self._tr_roll_hidden_staves.remove(sid_g)
                    else:
                        self._tr_roll_hidden_staves.add(sid_g)
                return

            if rid == "track_roll_grid":
                self._context_menu = None
                self._handle_track_roll_pointer_down(ctx, sx, sy, btn, ev.get("modifiers") or {})
                return

            if rid == "track_ruler":
                self._context_menu = None
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._handle_track_ruler_pointer_down(ctx, float(loc[0]), float(loc[1]), btn, shift_held=bool((ev.get("modifiers") or {}).get("shift")))
                return

            if rid == "track_chord_lane":
                self._context_menu = None
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._handle_track_chord_pointer_down(ctx, float(loc[0]), float(loc[1]), btn, sx, sy, shift_held=bool((ev.get("modifiers") or {}).get("shift")), clicks=int(ev.get("clicks", 1) or 1))
                return
            if rid == "track_timeline":
                self._context_menu = None
                loc = ev.get("local")
                if not isinstance(loc, list) or len(loc) < 2:
                    return
                shift_h = bool((ev.get("modifiers") or {}).get("shift"))
                self._handle_track_pointer_down(ctx, float(loc[0]), float(loc[1]), btn, sx, sy, shift_held=shift_h, clicks=clicks)
                return

            if rid.startswith("mix_sel:"):
                self._context_menu = None
                target_id = rid[len("mix_sel:") :]
                if btn == "right":
                    actual = (self._active_mix_board().id if self._active_mix_board() else "") if target_id == "__master__" else target_id
                    if actual in self.controller.graph:
                        self.open_context_menu(actual, sx, sy)
                elif btn == "left":
                    self.selected_mixer_channel_id = target_id
                    bd = self._active_mix_board()
                    if target_id != "__master__" and bd is not None and bd.is_editable:
                        ch_ids = [str(x) for x in (bd.payload.get("channel_ids") or [])]
                        if target_id in ch_ids:
                            self._mixer_drag = {
                                "kind": "channel_reorder",
                                "board_id": bd.id,
                                "channel_id": target_id,
                                "start_x": sx,
                                "orig_idx": ch_ids.index(target_id),
                                "last_idx": ch_ids.index(target_id),
                            }
                return

            if rid.startswith("fader:"):
                self._context_menu = None
                target_id = rid[len("fader:") :]
                if target_id not in self.controller.graph:
                    return
                node = self.controller.graph.get(target_id)
                if btn == "right":
                    gnid = str(node.payload.get("gain_node_id") or target_id)
                    if gnid in self.controller.graph:
                        self.open_context_menu(gnid, sx, sy)
                    return
                loc = ev.get("local")
                rect = self._mixer_fader_rects.get(target_id)
                if btn == "left" and isinstance(loc, list) and len(loc) >= 2 and rect is not None:
                    self.selected_mixer_channel_id = "__master__" if node.kind == "mix_board" else target_id
                    if clicks >= 2:
                        self.run_command(format_command("mixer.set_gain", target_id, 0.0), ctx=ctx, toast=False)
                        return
                    db = self._fader_local_y_to_db(float(loc[1]), rect[3])
                    self._mixer_drag = {"kind": "fader", "target_id": target_id, "h": rect[3], "last_val": db}
                    self.run_command(format_command("mixer.set_gain", target_id, db), ctx=ctx, toast=False)
                return

            if rid.startswith("pan:"):
                self._context_menu = None
                target_id = rid[len("pan:") :]
                if target_id not in self.controller.graph:
                    return
                node = self.controller.graph.get(target_id)
                if btn == "right":
                    pnid = str(node.payload.get("pan_node_id") or target_id)
                    if pnid in self.controller.graph:
                        self.open_context_menu(pnid, sx, sy)
                    return
                loc = ev.get("local")
                rect = self._mixer_pan_rects.get(target_id)
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1 and rect is not None:
                    self.selected_mixer_channel_id = target_id
                    if clicks >= 2:
                        self.run_command(format_command("mixer.set_pan", target_id, 0.0), ctx=ctx, toast=False)
                        return
                    pan = self._pan_local_x_to_val(float(loc[0]), rect[2])
                    self._mixer_drag = {"kind": "pan", "target_id": target_id, "w": rect[2], "last_val": pan}
                    self.run_command(format_command("mixer.set_pan", target_id, pan), ctx=ctx, toast=False)
                return

            if rid.startswith("send:"):
                self._context_menu = None
                parts = rid.split(":", 2)
                if len(parts) != 3:
                    return
                ch_id, send_id = parts[1], parts[2]
                if ch_id not in self.controller.graph:
                    return
                ch_n = self.controller.graph.get(ch_id)
                sends = ch_n.payload.get("sends") if isinstance(ch_n.payload.get("sends"), list) else []
                s_obj = next((s for s in sends if s.get("send_id") == send_id), None)
                if btn == "right":
                    lnid = str((s_obj or {}).get("level_node_id") or ch_id)
                    if lnid in self.controller.graph:
                        self.open_context_menu(lnid, sx, sy)
                    return
                loc = ev.get("local")
                rect = self._mixer_send_rects.get((ch_id, send_id))
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1 and rect is not None:
                    self.selected_mixer_channel_id = ch_id
                    lvl = round(max(0.0, min(1.0, float(loc[0]) / max(1.0, rect[2]))), 2)
                    self._mixer_drag = {"kind": "send", "target_id": ch_id, "send_id": send_id, "w": rect[2], "last_val": lvl}
                    self.run_command(format_command("mixer.set_send", ch_id, send_id=send_id, level=lvl), ctx=ctx, toast=False)
                return

            if rid.startswith("lab_pal_play:"):
                self._context_menu = None
                pid = rid.split(":", 1)[1]
                if btn == "left" and pid in self.controller.graph:
                    was_same = self.is_playing and self.play_mode == "melody" and self.selected_phrase_id == pid
                    self.selected_phrase_id = pid
                    if was_same:
                        self.stop_playback()
                    else:
                        self._start_playback(mode="melody")
                    self._render_studio(ctx)
                return

            if rid.startswith("lab_pal_add:"):
                self._context_menu = None
                pid = rid.split(":", 1)[1]
                if btn == "left" and pid in self.controller.graph:
                    bd = self._ensure_editable_lab_board(ctx)
                    if bd is not None and pid != bd.id:
                        res = self.run_command(format_command("lab.add_block", bd.id, phrase=pid), ctx=ctx)
                        if res.ok and res.data.get("block_id"):
                            self._lab_selected_block_id = str(res.data["block_id"])
                            self._render_studio(ctx)
                return

            if rid.startswith("lab_pal_row:"):
                self._context_menu = None
                pid = rid.split(":", 1)[1]
                if pid in self.controller.graph:
                    if btn == "right":
                        self.open_context_menu(pid, sx, sy)
                        self._render_studio(ctx)
                    elif btn == "left":
                        now_ts = time.monotonic()
                        is_dbl = (self._lab_last_click_blk == f"pal:{pid}") and ((now_ts - self._lab_last_click_ts) < 0.38)
                        self._lab_last_click_blk = f"pal:{pid}"
                        self._lab_last_click_ts = now_ts
                        if is_dbl:
                            self.run_command(format_command("view.focus", pid, open_editor=True), ctx=ctx, toast=False)
                return

            if rid == "lab_vscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 2:
                    self._lab_vscroll_drag = True
                    self._lab_vscroll_from_local_y(ctx, float(loc[1]))
                return

            if rid == "lab_hscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1:
                    self._lab_hscroll_drag = True
                    self._lab_hscroll_from_local_x(ctx, float(loc[0]))
                return

            if rid == "lab_board":
                self._context_menu = None
                self._handle_lab_board_pointer_down(ctx, ev, btn, sx, sy)
                return

            if rid.startswith("fx_bar:"):
                self._context_menu = None
                parts = rid.split(":", 2)
                if len(parts) == 3 and btn == "left":
                    mi_i, pi_i = int(parts[1]), int(parts[2])
                    meta = self._fx_bar_meta.get((mi_i, pi_i))
                    loc = ev.get("local")
                    if meta is not None and isinstance(loc, list) and len(loc) >= 1:
                        fid, pkey, lo, hi, step_v, bar_w = meta
                        frac = max(0.0, min(1.0, float(loc[0]) / max(1.0, bar_w)))
                        raw_v = lo + frac * (hi - lo)
                        if step_v > 0.0:
                            raw_v = round(raw_v / step_v) * step_v
                        val = max(lo, min(hi, round(raw_v, 3)))
                        self._mixer_drag = {
                            "kind": "fx_bar",
                            "target_id": fid,
                            "mod_idx": mi_i,
                            "param_key": pkey,
                            "lo": lo,
                            "hi": hi,
                            "step": step_v,
                            "w": bar_w,
                            "last_val": val,
                        }
                        self._stage_fx_slider_change(fid, mi_i, pkey, val, ctx=ctx)
                        self._render_studio(ctx)
                elif len(parts) == 3 and btn == "right":
                    mi_i, pi_i = int(parts[1]), int(parts[2])
                    meta = self._fx_bar_meta.get((mi_i, pi_i))
                    if meta is not None:
                        fid, pkey, lo, hi, step_v, _bar_w = meta
                        fx_prm = f"{mi_i}:{pkey}"
                        if self._is_midi_learn_armed_for("fx_param", fid, fx_prm):
                            self.run_command("midi.learn_cancel", ctx=ctx, toast=False)
                        else:
                            cc_b = self._binding_for_target("fx_param", fid, fx_prm)
                            if cc_b is not None:
                                self.run_command(format_command("midi.unlearn", cc_b.binding_id), ctx=ctx)
                            else:
                                self.run_command(
                                    format_command(
                                        "midi.learn", "fx_param", fid, fx_prm,
                                        min=float(lo), max=float(hi), step=float(step_v),
                                    ),
                                    ctx=ctx,
                                )
                        self._render_studio(ctx)
                return

            if rid == "step_hscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1:
                    self._step_hscroll_drag = True
                    self._step_manual_nav_at = time.monotonic()
                    self._step_hscroll_from_local_x(float(loc[0]), self._active_phrase())
                return

            if rid == "step_vscroll":
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 2:
                    self._step_vscroll_drag = True
                    self._step_vscroll_from_local_y(float(loc[1]))
                return

            if rid == "step_grid":
                self._context_menu = None
                loc = ev.get("local")
                phrase = self._active_phrase()
                voice = self._active_voice()
                if not isinstance(loc, list) or len(loc) < 2 or phrase is None:
                    return
                lanes = self._step_sequencer_lanes(phrase, voice)
                if not lanes:
                    return
                lx, ly = float(loc[0]), float(loc[1])
                col_w = max(8.0, self._step_col_w)
                row_h = max(8.0, self._step_row_h)
                ts = self._phrase_time_sig(phrase)
                bpb = beats_per_bar(ts)
                n_steps = steps_per_bar(ts)
                sub_steps = max(1, int(round(beat_subdivision(ts) / 0.25)))
                step_idx = int(lx // col_w)
                row_idx = int(getattr(self, "_step_scroll_row", 0)) + int(ly // row_h)
                if not (0 <= step_idx < n_steps and 0 <= row_idx < len(lanes)):
                    return
                pitch = int(lanes[row_idx][0])
                beat = round(self.step_bar_idx * bpb + step_idx * 0.25, 4)
                if not phrase.is_editable:
                    self.toast = "Derived phrase is read-only — click Thaw first"
                    return
                self._step_manual_nav_at = time.monotonic()
                if btn == "right":
                    self.run_command(format_command("step.toggle", phrase.id, pitch=pitch, beat=beat, cycle=False), ctx=ctx, toast=False)
                elif btn == "left":
                    mods_st = ev.get("modifiers") or {}
                    if bool(mods_st.get("shift")):
                        self._step_selected_cell = (pitch, beat)
                        return
                    def_vel = 114 if (step_idx % sub_steps == 0) else 104
                    res = self.run_command(
                        format_command("step.toggle", phrase.id, pitch=pitch, beat=beat, dur=0.25, vel=def_vel, cycle=True),
                        ctx=ctx,
                        toast=False,
                    )
                    if res.ok and res.data.get("action") != "off":
                        self._step_selected_cell = (pitch, beat)
                        v_aud = max(0.25, min(1.0, float(res.data.get("velocity", 104)) / 127.0))
                        self._audition_step_pitch(pitch, velocity=v_aud, duration_sec=0.22)
                return

            if rid.startswith("step_len:") and self._handle_step_elektron_pointer(rid, btn, ctx):
                self._step_manual_nav_at = time.monotonic()
                return

            if rid.startswith("step_row:"):
                self._context_menu = None
                phrase = self._active_phrase()
                voice = self._active_voice()
                lanes = self._step_sequencer_lanes(phrase, voice)
                try:
                    ridx = int(rid.split(":", 1)[1])
                except ValueError:
                    return
                if 0 <= ridx < len(lanes) and btn == "left":
                    self._audition_step_pitch(int(lanes[ridx][0]), velocity=0.88, duration_sec=0.28)
                    if hasattr(ctx, "suppress_full_render"):
                        ctx.suppress_full_render()
                return

            if rid.startswith("step_clear:"):
                self._context_menu = None
                phrase = self._active_phrase()
                voice = self._active_voice()
                lanes = self._step_sequencer_lanes(phrase, voice)
                try:
                    ridx = int(rid.split(":", 1)[1])
                except ValueError:
                    return
                if phrase is not None and phrase.is_editable and 0 <= ridx < len(lanes) and btn == "left":
                    self._step_manual_nav_at = time.monotonic()
                    self.run_command(
                        format_command("step.clear_row", phrase.id, pitch=int(lanes[ridx][0]), bar=self.step_bar_idx),
                        ctx=ctx,
                        toast=False,
                    )
                return

            if rid == "phrase_score_canvas":
                self._context_menu = None
                phrase = self._active_phrase()
                sout = self._phrase_score_out
                eng = self._phrase_score_engraved
                if phrase is None or sout is None or eng is None:
                    return
                nh = sout.hit_note(sx, sy)
                if btn == "right":
                    if nh is not None and phrase.is_editable:
                        self.selected_note_indices.clear()
                        self.run_command(format_command("note.delete", phrase.id, idx=nh.source_note_idx), ctx=ctx, toast=False)
                    elif nh is None:
                        self.open_context_menu(phrase.id, sx, sy)
                    return
                if btn != "left":
                    return
                if nh is not None:
                    self.selected_note_indices = {nh.source_note_idx}
                    if self.audio is not None:
                        self.audio.audition_note(nh.pitch, velocity=0.85, duration_sec=0.28)
                    if phrase.is_editable:
                        self._score_drag = {
                            "target": "phrase",
                            "phrase_id": phrase.id,
                            "note_index": nh.source_note_idx,
                            "last_beat": nh.abs_beat,
                            "last_pitch": nh.pitch,
                            "out": sout,
                            "engraved": eng,
                        }
                    return
                if not phrase.is_editable:
                    ctx.toast("Derived phrase is read-only — click Thaw first")
                    return
                mapped = sout.screen_to_beat_and_midi(sx, sy, eng)
                if mapped is None:
                    return
                raw_b, midi_p, _step = mapped
                snapped_b = self._snap(raw_b)
                dur = self._effective_score_note_dur()
                res = self.run_command(
                    format_command("note.add", phrase.id, beat=snapped_b, dur=dur, pitch=midi_p, vel=96),
                    ctx=ctx,
                    toast=False,
                )
                if res.ok:
                    new_idx = int(res.data.get("index", 0))
                    self.selected_note_indices = {new_idx}
                    if self.audio is not None:
                        self.audio.audition_note(midi_p, velocity=0.85, duration_sec=0.28)
                return

            if rid == "score_hscroll":
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1:
                    self._sc_hscroll_drag = True
                    total_b = self._score_total_beats(self._active_score())
                    vis_b = max(1.0, self._sc_shared_measure_w / max(8.0, self.sc_px_per_beat))
                    max_l = max(0.0, total_b - vis_b + 1.0)
                    frac = max(0.0, min(1.0, float(loc[0]) / max(1.0, self._sc_shared_measure_w)))
                    self._set_sc_left_beat(frac * max_l)
                return

            if rid == "score_vscroll":
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 2:
                    self._sc_vscroll_drag = True
                    vis_h = max(80.0, self._sc_rect[3] - SC_HSCROLL_H)
                    frac = max(0.0, min(1.0, float(loc[1]) / max(1.0, vis_h)))
                    self._set_sc_scroll_y(frac * self._sc_max_scroll_y())
                return

            if rid == "score_roll_vscroll":
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 2:
                    self._sc_roll_vscroll_drag = True
                    gh = max(40.0, float(self._sc_roll_grid_rect[3]))
                    frac = max(0.0, min(1.0, float(loc[1]) / gh))
                    lo_top = 21 + 28 - 1
                    self._set_sc_roll_top_pitch(int(round(108 - frac * (108 - lo_top))))
                return

            if rid == "score_roll_ruler":
                self._context_menu = None
                sc_node = self._active_score()
                loc = ev.get("local")
                if sc_node is not None and isinstance(loc, list) and len(loc) >= 1:
                    bpb_r = max(0.25, beats_per_bar(self._score_time_sig(sc_node)))
                    raw_b = max(0.0, self.sc_left_beat + float(loc[0]) / max(10.0, float(self.sc_px_per_beat)))
                    max_bars_r = max(1, int(round(float(Decimal(str(sc_node.payload.get("length_bars", 4)))))))
                    self._sc_mod_bar = max(1, min(max_bars_r, int(raw_b // bpb_r) + 1))
                return

            if rid == "score_roll_canvas":
                self._handle_score_roll_pointer_down(ctx, ev, sx, sy, btn)
                return

            if rid.startswith("sc_staff_ghost:"):
                sid = rid[len("sc_staff_ghost:") :]
                if btn == "left":
                    if sid == self._sc_selected_staff_id:
                        self.run_command(format_command("view.score_mode", self.score_view_mode, ghosts="toggle"), ctx=ctx, toast=False)
                    elif sid in self._sc_hidden_ghost_staff_ids:
                        self._sc_hidden_ghost_staff_ids.discard(sid)
                    else:
                        self._sc_hidden_ghost_staff_ids.add(sid)
                return

            if rid.startswith("sc_staff_row:"):
                sid = rid[len("sc_staff_row:") :]
                sc_node = self._active_score()
                if self._sc_selected_staff_id != sid:
                    self._sc_selected_staff_id = sid
                    self.selected_note_indices.clear()
                    if self.score_view_mode == "roll" and sc_node is not None:
                        self._auto_frame_score_roll_for_staff(sc_node, sid, force=False)
                        self._sc_roll_framed_score_staff = (sc_node.id, sid)
                if btn == "right" and sc_node is not None:
                    st = next((s for s in (sc_node.payload.get("staves") or ()) if str(s.get("staff_id")) == sid), None)
                    pid = str(st.get("phrase_id", "")) if st else ""
                    if pid and pid in self.controller.graph:
                        self.open_context_menu(pid, sx, sy)
                return

            if rid.startswith("sc_staff_mute:"):
                sid = rid[len("sc_staff_mute:") :]
                sc_node = self._active_score()
                if sc_node is not None and sc_node.is_editable and btn == "left":
                    st = next((s for s in (sc_node.payload.get("staves") or ()) if str(s.get("staff_id")) == sid), None)
                    if st is not None:
                        self.run_command(format_command("score.update_staff", sc_node.id, sid, mute=not bool(st.get("mute"))), ctx=ctx, toast=False)
                return

            if rid.startswith("sc_staff_solo:"):
                sid = rid[len("sc_staff_solo:") :]
                sc_node = self._active_score()
                if sc_node is not None and sc_node.is_editable and btn == "left":
                    st = next((s for s in (sc_node.payload.get("staves") or ()) if str(s.get("staff_id")) == sid), None)
                    if st is not None:
                        self.run_command(format_command("score.update_staff", sc_node.id, sid, solo=not bool(st.get("solo"))), ctx=ctx, toast=False)
                return

            if rid.startswith("sc_staff_up:"):
                sid = rid[len("sc_staff_up:") :]
                sc_node = self._active_score()
                if sc_node is not None and sc_node.is_editable and btn == "left":
                    self.run_command(format_command("score.move_staff", sc_node.id, sid, delta=-1), ctx=ctx, toast=False)
                return

            if rid.startswith("sc_staff_down:"):
                sid = rid[len("sc_staff_down:") :]
                sc_node = self._active_score()
                if sc_node is not None and sc_node.is_editable and btn == "left":
                    self.run_command(format_command("score.move_staff", sc_node.id, sid, delta=1), ctx=ctx, toast=False)
                return

            if rid.startswith("sc_staff_open:"):
                sid = rid[len("sc_staff_open:") :]
                sc_node = self._active_score()
                if sc_node is not None and btn == "left":
                    st = next((s for s in (sc_node.payload.get("staves") or ()) if str(s.get("staff_id")) == sid), None)
                    pid = str(st.get("phrase_id", "")) if st else ""
                    if pid and pid in self.controller.graph:
                        self.run_command(format_command("view.focus", pid, open_editor=True), ctx=ctx, toast=False)
                return

            if rid.startswith("sc_staff_del:"):
                sid = rid[len("sc_staff_del:") :]
                sc_node = self._active_score()
                if sc_node is not None and sc_node.is_editable and btn == "left":
                    self.run_command(format_command("score.remove_staff", sc_node.id, sid), ctx=ctx, toast=False)
                    if self._sc_selected_staff_id == sid:
                        self._sc_selected_staff_id = None
                return

            if rid == "score_canvas":
                self._context_menu = None
                sc_node = self._active_score()
                if sc_node is None:
                    return
                # Find which staff row `(sx, sy)` falls into
                row_hit = next(
                    (sr for sr in self._sc_staff_renders if sr["top_y"] <= sy <= sr["top_y"] + sr["height"]),
                    None,
                )
                if row_hit is None:
                    return
                self._sc_selected_staff_id = str(row_hit["staff_id"])
                pid = str(row_hit["phrase_id"])
                if pid not in self.controller.graph:
                    return
                pnode = self.controller.graph.get(pid)
                sout: StaffRenderOutput = row_hit["out"]
                eng: EngravedStaff = row_hit["engraved"]
                nh = sout.hit_note(sx, sy)
                if btn == "right":
                    if nh is not None and pnode.is_editable:
                        self.run_command(format_command("note.delete", pnode.id, idx=nh.source_note_idx), ctx=ctx, toast=False)
                    else:
                        self.open_context_menu(pnode.id, sx, sy)
                    return
                if btn != "left":
                    return
                if nh is not None:
                    self.selected_note_indices = {nh.source_note_idx}
                    if self.audio is not None:
                        self.audio.audition_note(nh.pitch, velocity=0.85, duration_sec=0.28)
                    if pnode.is_editable:
                        self._score_drag = {
                            "target": "score",
                            "phrase_id": pnode.id,
                            "note_index": nh.source_note_idx,
                            "last_beat": nh.abs_beat,
                            "last_pitch": nh.pitch,
                            "out": sout,
                            "engraved": eng,
                        }
                    else:
                        ctx.toast("Derived phrase is read-only — click Thaw to hand-edit")
                    return
                if not pnode.is_editable:
                    ctx.toast("Derived phrase is read-only — click Thaw to hand-edit")
                    return
                mapped = sout.screen_to_beat_and_midi(sx, sy, eng)
                if mapped is None:
                    return
                raw_b, midi_p, _step = mapped
                snapped_b = self._snap(raw_b)
                dur = self._effective_score_note_dur()
                res = self.run_command(
                    format_command("note.add", pnode.id, beat=snapped_b, dur=dur, pitch=midi_p, vel=96),
                    ctx=ctx,
                    toast=False,
                )
                if res.ok:
                    self.selected_note_indices = {int(res.data.get("index", 0))}
                    if self.audio is not None:
                        self.audio.audition_note(midi_p, velocity=0.85, duration_sec=0.28)
                return

            if rid == "pr_grid_badge":
                self._context_menu = None
                self._pr_grid_sel = None
                self._render_studio(ctx)
                return

            if rid == "pr_grid_ruler":
                self._context_menu = None
                if self._try_phrase_cut_click(ctx, ev, is_ruler=True):
                    return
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

            if rid != "piano_roll":
                self._context_menu = None
                return

            self._context_menu = None
            loc = ev.get("local")
            if not isinstance(loc, list) or len(loc) < 2:
                return
            lx, ly = float(loc[0]), float(loc[1])
            mods = ev.get("modifiers") or {}
            shift_held = bool(mods.get("shift"))
            phrase = self._active_phrase()
            if phrase is None:
                return
            if self._try_phrase_cut_click(ctx, ev, is_ruler=False):
                return
            notes = [dict(n) for n in (phrase.payload.get("notes") or [])]

            # Left piano keyboard rail: instant audition
            if lx < KEY_RAIL_W:
                _, pitch = self._local_to_beat_pitch(KEY_RAIL_W + 4.0, ly)
                if self.audio is not None:
                    self.audio.audition_note(pitch, velocity=0.85, duration_sec=0.35)
                return

            if btn == "left" and bool(mods.get("alt")) and self._try_alt_click_phrase_ctx_ghost(sx, sy, ctx):
                return

            hit = self._hit_test_note(notes, lx, ly)
            if btn == "right":
                if hit is not None and phrase.is_editable:
                    self.selected_note_indices.clear()
                    self.run_command(format_command("note.delete", phrase.id, idx=hit[0]), ctx=ctx, toast=False)
                elif hit is None:
                    # Right-click empty piano roll opens Phrase NodeContextMenu!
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
                beat, pitch = self._local_to_beat_pitch(lx, ly)
                if mode in ("slide_in", "slide_out"):
                    sl_sh = find_note_shell(nt.get("shells"), "slide") or {}
                    self._active_shell_type = "slide"
                    self._pr_drag = {
                        "mode": mode,
                        "note_index": idx,
                        "orig_start": float(nt.get("start_beat", 0.0)),
                        "orig_dur": _note_dur(nt),
                        "orig_pitch": int(nt.get("pitch", 60)),
                        "start_lx": lx,
                        "orig_in_st": float(sl_sh.get("in_st", -2.0)),
                        "orig_in_beats": float(sl_sh.get("in_beats", 0.25)),
                        "orig_out_st": float(sl_sh.get("out_st", 0.0)),
                        "orig_out_beats": float(sl_sh.get("out_beats", 0.25)),
                        "last_st": float(sl_sh.get("in_st", -2.0) if mode == "slide_in" else sl_sh.get("out_st", 0.0)),
                        "last_beats": float(sl_sh.get("in_beats", 0.25) if mode == "slide_in" else sl_sh.get("out_beats", 0.25)),
                    }
                    return
                if mode == "move" and len(self.selected_note_indices) > 1:
                    self._pr_drag = {
                        "mode": "move_group",
                        "indices": sorted(self.selected_note_indices),
                        "start_beat": beat,
                        "start_pitch": pitch,
                        "applied_db": 0.0,
                        "applied_dp": 0,
                    }
                else:
                    self._pr_drag = {
                        "mode": mode,
                        "note_index": idx,
                        "orig_start": float(nt.get("start_beat", 0.0)),
                        "orig_dur": _note_dur(nt),
                        "orig_pitch": int(nt.get("pitch", 60)),
                        "start_beat": beat,
                        "last_pitch": int(nt.get("pitch", 60)),
                        "last_start": float(nt.get("start_beat", 0.0)),
                        "last_dur": _note_dur(nt),
                    }
                if self.audio is not None:
                    self.audio.audition_note(int(nt.get("pitch", 60)), velocity=0.8, duration_sec=0.25)
                return

            # Shift + Drag on empty Piano Roll grid starts a marquee multi-selection box!
            if shift_held:
                self._pr_marquee = {"x0": lx, "y0": ly, "x1": lx, "y1": ly}
                self.selected_note_indices.clear()
                return

            # Empty grid click: add note through CommandBus (enforcing Phrase Mask when active — `SPEC-037`)
            if not phrase.is_editable:
                ctx.toast("Phrase is derived/immutable — right-click or click Thaw to edit")
                return
            beat, pitch = self._local_to_beat_pitch(lx, ly)
            snapped_beat = self._snap(beat, phrase)
            dur = self._cell_dur(snapped_beat, phrase)
            mask_node = self._active_mask_phrase(phrase)
            if mask_node is not None and self._active_mask_enforced(phrase):
                if not phrase_mask_is_allowed(mask_node.payload, snapped_beat, pitch):
                    ctx.toast("Blocked by Phrase Mask — click Free to place non-chord tones")
                    return
                max_d = phrase_mask_max_dur(mask_node.payload, snapped_beat, pitch, dur)
                if max_d >= 0.125:
                    dur = min(dur, max_d)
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
            self._pr_drag = {
                "mode": "move",
                "note_index": new_idx,
                "orig_start": snapped_beat,
                "orig_dur": dur,
                "orig_pitch": pitch,
                "start_beat": beat,
                "last_pitch": pitch,
                "last_start": snapped_beat,
                "last_dur": dur,
            }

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
            if self.view_mode == "lab" and self._lab_tool == "cut" and self._lab_drag is None:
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
            if self._handle_list_vscroll_wheel(rid, dy, ctx):
                return
            if rid == "piano_roll_hscroll":
                self._set_pr_left_beat(self.pr_left_beat + (-dx if abs(dx) > 1e-6 else -dy) * 1.5); return
            if rid == "track_hscroll":
                self._set_tr_left_beat(self.tr_left_beat + (-dx if abs(dx) > 1e-6 else -dy) * 2.0); return
            if rid == "track_vscroll":
                self._set_tr_scroll_y(self.tr_scroll_y - dy * 48.0)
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
            if rid in ("track_timeline", "track_chord_lane"):
                mods = ev.get("modifiers") or {}
                if mods.get("ctrl"):
                    self.tr_px_per_beat = max(TR_ZOOM_MIN, min(TR_ZOOM_MAX, round(self.tr_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                    self._set_tr_left_beat(self.tr_left_beat)
                else:
                    scr = ev.get("screen")
                    on_lane_rail = isinstance(scr, list) and len(scr) >= 1 and float(scr[0]) < (self._tr_rect[0] + TR_LANE_W)
                    if on_lane_rail or mods.get("shift"):
                        self._set_tr_scroll_y(self.tr_scroll_y - dy * 48.0)
                    elif abs(dx) > 1e-6:
                        self._set_tr_left_beat(self.tr_left_beat - dx * 2.0)
                        if abs(dy) > 1e-6 and self._tr_max_scroll_y() > 1e-6:
                            self._set_tr_scroll_y(self.tr_scroll_y - dy * 36.0)
                    else:
                        self._set_tr_left_beat(self.tr_left_beat - dy * 2.0)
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
                elif self.view_mode == "lab" and self._lab_tool == "cut":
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
                    or self.show_help
                ):
                    self.run_command("view.zen toggle", ctx=ctx, toast=False)
                    return

            if self.view_mode == "lab" and not ctrl and not bool(mods.get("alt")) and key.lower() == "c":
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

        @nb.render
        def _render(ctx: Any) -> Any:
            return self._render_studio(ctx)
