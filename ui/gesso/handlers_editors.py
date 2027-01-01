"""Widget event handlers for Topbar, Revolver, Outliner, Phrase, Score, Voice, and Value editors."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


class GessoEditorHandlersMixin:
    def _wire_editor_handlers(self, nb: Any) -> None:
        @nb.on_change("mode_tabs")
        def _on_mode_tabs(ctx: Any) -> None:
            val = str(ctx.value("mode_tabs"))
            if val in ("canvas", "lineage"):
                self.run_command("view.lineage", ctx=ctx, toast=False)
            elif val == "lab":
                self.run_command("view.lab", ctx=ctx, toast=False)
            elif val == "editor":
                focal = self._focal_node() or self._active_phrase()
                if focal is not None:
                    self.run_command(format_command("view.focus", focal.id, open_editor=True), ctx=ctx, toast=False)

        self._wire_phrase_lab_handlers(nb)
        self._wire_proc_fx_handlers(nb)
        self._gd_wire_handlers(nb)
        self._wire_song_form_handlers(nb)
        self._wire_rekey_handlers(nb)

        @nb.on_click("btn_toggle_outliner")
        def _on_toggle_outliner(ctx: Any) -> None:
            self.run_command("view.toggle_outliner", ctx=ctx, toast=False)

        @nb.on_click("btn_outliner_hidden")
        def _on_outliner_hidden(ctx: Any) -> None:
            self.run_command("view.toggle_hidden", ctx=ctx, toast=False)

        @nb.on_change("outliner_search_in")
        def _on_outliner_search(ctx: Any, ev: dict[str, Any]) -> None:
            self._outliner_search = str(ev.get("value", ""))
            self._outliner_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_outliner_search_clr")
        def _on_outliner_search_clr(ctx: Any) -> None:
            self._outliner_search = ""
            self._outliner_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_outliner_takes_only")
        def _on_outliner_takes_only(ctx: Any) -> None:
            self._outliner_only_takes = not self._outliner_only_takes
            self._outliner_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_outliner_unplaced")
        def _on_outliner_unplaced(ctx: Any) -> None:
            self._outliner_only_unplaced = not self._outliner_only_unplaced
            if self._outliner_only_unplaced:
                self._outliner_only_takes = True
            self._outliner_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_outliner_sort")
        def _on_outliner_sort(ctx: Any) -> None:
            self._outliner_newest_first = not self._outliner_newest_first
            self._save_outliner_sort_pref()
            self._outliner_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_project_bundle")
        def _on_project_bundle(ctx: Any) -> None:
            self.run_command("project.bundle", ctx=ctx)

        @nb.on_change("chk_lineage_all")
        def _on_toggle_lineage_all(ctx: Any) -> None:
            self.lineage_show_all = bool(ctx.value("chk_lineage_all"))
            self._lineage_relayout_pending = True

        @nb.on_click("btn_lineage_sort")
        def _on_lineage_sort(_ctx: Any) -> None:
            order = ("name", "kind_name", "raw")
            cur = self.lineage_sort_mode if self.lineage_sort_mode in order else "name"
            self.lineage_sort_mode = order[(order.index(cur) + 1) % len(order)]
            self._lineage_relayout_pending = True

        @nb.on_click("btn_back_canvas")
        def _on_back_canvas(ctx: Any) -> None:
            self.run_command("view.lineage", ctx=ctx, toast=False)

        @nb.on_click("btn_back_editor")
        def _on_back_editor(ctx: Any) -> None:
            focal = self._focal_node() or self._active_phrase()
            if focal is not None:
                self.run_command(format_command("view.focus", focal.id, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("bpm_input")
        def _on_bpm_change(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            raw = str(ev.get("value", "")).strip()
            if not raw:
                return
            self.run_command(format_command("node.set", "#project.bpm", raw), ctx=ctx)

        def _apply_top_key_str(ctx: Any, new_key: str) -> None:
            val = (new_key or "").strip()
            if not val or val == self._get_key():
                return
            kn = self._key_node()
            if kn is not None and not kn.is_editable:
                # Rebind `#project.key` + downstream consumers to an editable copy after `key.detect` (`BUG-059`)
                res = self.run_command(format_command("node.thaw", kn.id, bind_tag="project.key"), ctx=ctx, toast=False)
                new_id = str((res.data or {}).get("node", {}).get("id") or "")
                if new_id:
                    self.run_command(format_command("node.replace", kn.id, new_id), ctx=ctx, toast=False)
            self.run_command(format_command("node.set", "#project.key", val), ctx=ctx)

        @nb.on_change("top_key_sel")
        def _on_top_key_sel(ctx: Any) -> None:
            val = str(ctx.value("top_key_sel")).strip()
            if not val:
                return
            if " " in val:
                _apply_top_key_str(ctx, val)
                return
            _r_cur, mode_cur = self._split_key_root_mode(self._get_key())
            _apply_top_key_str(ctx, f"{val} {mode_cur}")

        @nb.on_change("top_mode_sel")
        def _on_top_mode_sel(ctx: Any) -> None:
            mode_v = str(ctx.value("top_mode_sel")).strip().lower()
            if not mode_v:
                return
            root_cur, _m_cur = self._split_key_root_mode(self._get_key())
            _apply_top_key_str(ctx, f"{root_cur} {mode_v}")

        @nb.on_click("btn_play")
        def _on_btn_play(_ctx: Any) -> None:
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

        @nb.on_click("btn_rec_video")
        def _on_btn_rec_video(ctx: Any) -> None:
            self.toggle_video_recording(ctx=ctx)

        @nb.on_click("btn_play_score")
        def _on_btn_play_score(_ctx: Any) -> None:
            self.toggle_playback(mode="score")

        @nb.on_click("btn_play_track")
        def _on_btn_play_track(_ctx: Any) -> None:
            self.toggle_playback(mode="track")

        @nb.on_click("btn_play_take")
        def _on_btn_play_take(_ctx: Any) -> None:
            self.toggle_playback(mode="realization")

        @nb.on_click("btn_undo")
        def _on_undo(ctx: Any) -> None:
            self.run_command("history.undo", ctx=ctx)

        @nb.on_click("btn_redo")
        def _on_redo(ctx: Any) -> None:
            self.run_command("history.redo", ctx=ctx)

        @nb.on_click("btn_toggle_log")
        def _on_toggle_log(_ctx: Any) -> None:
            self.show_transcript = not self.show_transcript

        @nb.on_click("btn_toggle_help")
        def _on_toggle_help(_ctx: Any) -> None:
            self._context_menu = None
            self.show_compose = False
            self.show_voice_designer = False
            self.show_projects_modal = False
            self.show_export_modal = False
            if self.show_song_info:
                self._flush_song_info_drafts()
                self.show_song_info = False
            self.show_help = not self.show_help

        @nb.on_click("btn_close_help")
        def _on_close_help(_ctx: Any) -> None:
            self.show_help = False

        @nb.on_click("btn_toggle_song_info")
        def _on_toggle_song_info(_ctx: Any) -> None:
            self._context_menu = None
            self.show_compose = False
            self.show_voice_designer = False
            self.show_projects_modal = False
            self.show_export_modal = False
            self.show_help = False
            if self.show_song_info:
                self._flush_song_info_drafts()
                self.show_song_info = False
            else:
                self._load_song_info_drafts()
                self.show_song_info = True

        @nb.on_click("btn_close_song_info")
        def _on_close_song_info(_ctx: Any) -> None:
            self._flush_song_info_drafts()
            self.show_song_info = False

        @nb.on_click("btn_song_info_save")
        def _on_song_info_save(ctx: Any) -> None:
            self._flush_song_info_drafts(ctx=ctx, toast=True)
            self.show_song_info = False

        @nb.on_click("btn_song_info_seed")
        def _on_song_info_seed(ctx: Any) -> None:
            self._flush_song_info_drafts(ctx=ctx, toast=False)
            self.run_command("project.set_seed toggle", ctx=ctx, toast=True)

        @nb.on_click("btn_song_notes_open_dag")
        def _on_song_notes_open_dag(ctx: Any) -> None:
            self._flush_song_info_drafts(ctx=ctx, toast=False)
            self.show_song_info = False
            g = self.controller.graph
            n_notes = self._resolve_optional_tag("project.notes") or self._resolve_optional_tag("project.title")
            if n_notes is None:
                self.run_command(format_command("project.set_notes", ""), ctx=ctx, toast=False)
                n_notes = self._resolve_optional_tag("project.notes")
            if n_notes is not None:
                self.run_command(format_command("view.focus", n_notes.id, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("song_title_in")
        def _on_song_title_in(ctx: Any, ev: dict[str, Any]) -> None:
            self._song_title_draft = str(ev.get("value", ""))
            if ev.get("submitted"):
                self._flush_song_info_drafts(ctx=ctx, toast=True)

        @nb.on_change("song_album_in")
        def _on_song_album_in(ctx: Any, ev: dict[str, Any]) -> None:
            self._song_album_draft = str(ev.get("value", ""))
            if ev.get("submitted"):
                self._flush_song_info_drafts(ctx=ctx, toast=True)

        @nb.on_change("song_notes_in")
        def _on_song_notes_in(ctx: Any, ev: dict[str, Any]) -> None:
            self._song_notes_draft = str(ev.get("value", ""))
            if ev.get("submitted"):
                self._flush_song_info_drafts(ctx=ctx, toast=False)

        # Parametric Voice Sample Synthesizer & Timbre Designer (`SPEC-021` / `WRK-024`)
        def _toggle_voice_designer(_ctx: Any) -> None:
            self._context_menu = None
            self.show_help = False
            self.show_compose = False
            self.show_voice_designer = not self.show_voice_designer
            if self.show_voice_designer:
                self._hydrate_voice_designer_from_voice(self._active_voice())

        nb.on_click("btn_open_voice_designer")(_toggle_voice_designer)
        nb.on_click("btn_open_voice_designer_ref")(_toggle_voice_designer)

        def _on_close_vd(_ctx: Any) -> None:
            self.show_voice_designer = False

        nb.on_click("btn_close_voice_designer")(_on_close_vd)
        nb.on_click("btn_close_voice_designer_ok")(_on_close_vd)

        @nb.on_change("vd_mode_tabs")
        def _on_vd_mode(ctx: Any) -> None:
            self._vd_mode = str(ctx.value("vd_mode_tabs"))

        @nb.on_change("vd_source_a")
        def _on_vd_src_a(ctx: Any) -> None:
            self._vd_source_a = str(ctx.value("vd_source_a"))

        @nb.on_change("vd_source_b")
        def _on_vd_src_b(ctx: Any) -> None:
            self._vd_source_b = str(ctx.value("vd_source_b"))

        @nb.on_change("vd_formant")
        def _on_vd_formant(ctx: Any) -> None:
            self._vd_formant = round(float(ctx.value("vd_formant")), 2)

        @nb.on_change("vd_pitch")
        def _on_vd_pitch(ctx: Any) -> None:
            self._vd_pitch = round(float(ctx.value("vd_pitch")), 2)

        @nb.on_change("vd_breath")
        def _on_vd_breath(ctx: Any) -> None:
            self._vd_breath = round(float(ctx.value("vd_breath")), 2)

        @nb.on_change("vd_grit")
        def _on_vd_grit(ctx: Any) -> None:
            self._vd_grit = round(float(ctx.value("vd_grit")), 2)

        @nb.on_change("vd_bright")
        def _on_vd_bright(ctx: Any) -> None:
            self._vd_bright = round(float(ctx.value("vd_bright")), 2)

        @nb.on_change("vd_warmth")
        def _on_vd_warmth(ctx: Any) -> None:
            self._vd_warmth = round(float(ctx.value("vd_warmth")), 2)

        @nb.on_change("vd_nasal")
        def _on_vd_nasal(ctx: Any) -> None:
            self._vd_nasal = round(float(ctx.value("vd_nasal")), 2)

        @nb.on_change("vd_morph")
        def _on_vd_morph(ctx: Any) -> None:
            self._vd_morph = round(float(ctx.value("vd_morph")), 2)

        @nb.on_change("vd_vib")
        def _on_vd_vib(ctx: Any) -> None:
            self._vd_vib = round(float(ctx.value("vd_vib")), 1)

        for _pk in VOICE_DESIGNER_PRESETS:
            def _make_preset_cb(pk: str) -> Any:
                def _cb(_ctx: Any) -> None:
                    pr = VOICE_DESIGNER_PRESETS[pk]
                    self._vd_formant = float(pr["formant_shift"])
                    self._vd_pitch = float(pr["pitch_bias"])
                    self._vd_breath = float(pr["breathiness"])
                    self._vd_grit = float(pr["grit"])
                    self._vd_bright = float(pr["brightness"])
                    self._vd_nasal = float(pr["nasality"])
                    self._vd_warmth = float(pr["warmth"])
                    self._vd_vib = float(pr["vibrato_depth"])
                    self.status_message = f"Preset: {pk}"
                return _cb
            nb.on_click(f"btn_vd_preset_{_pk}")(_make_preset_cb(_pk))

        @nb.on_click("btn_vd_synth")
        def _on_vd_synth(ctx: Any) -> None:
            voice = self._active_voice()
            if voice is None:
                return
            kw: dict[str, Any] = {
                "mode": self._vd_mode,
                "formant": self._vd_formant,
                "pitch": self._vd_pitch,
                "breath": self._vd_breath,
                "grit": self._vd_grit,
                "bright": self._vd_bright,
                "nasal": self._vd_nasal,
                "warmth": self._vd_warmth,
                "vib": self._vd_vib,
                "seed": self.seed_value,
            }
            if self._vd_mode in ("sculpt", "morph"):
                kw["source_a"] = self._vd_source_a
            if self._vd_mode == "morph":
                kw["source_b"] = self._vd_source_b
                kw["morph"] = self._vd_morph
            res = self.run_command(format_command("voice.design", voice.id, **kw), ctx=ctx)
            if res.ok and res.data.get("node"):
                nd = res.data["node"]
                m = (nd.get("payload") or {}).get("metrics") or {}
                c_hz = float(m.get("spectral_centroid_hz", 0.0))
                dur = float((nd.get("payload") or {}).get("duration_sec", 0.0))
                self._vd_last_info = f"Synthesized {nd['id']} ({dur:.1f}s · centroid {c_hz:.0f} Hz)"
                self._voice_ref_node_id = voice.id
                self._voice_ref_buf = str(res.data.get("audio_path", ""))

        def _audition_active_voice_ref(_ctx: Any) -> None:
            voice = self._active_voice()
            if voice is None:
                return
            ref = str(voice.payload.get("reference_audio_path") or "").strip()
            if ref:
                self._audition_audio_path(ref)
            else:
                self.status_message = "No ref audio on voice yet"

        nb.on_click("btn_vd_audition")(_audition_active_voice_ref)
        nb.on_click("btn_audition_voice_ref")(_audition_active_voice_ref)

        # Composable Procedural Phrase Modal (`SPEC-020` / `WRK-016`)
        @nb.on_click("btn_open_compose")
        def _on_open_compose(_ctx: Any) -> None:
            self._context_menu = None
            self.show_help = False
            self.show_compose = not self.show_compose

        @nb.on_change("phrase_view_tabs")
        def _on_phrase_view_tabs(ctx: Any) -> None:
            mode = str(ctx.value("phrase_view_tabs")).strip().lower()
            phr = self._active_phrase()
            proc_mode = self._phrase_procedural_editor_mode(phr)
            if mode == "chords" and proc_mode == "chords":
                self.phrase_view_mode = "chords"
                self._context_menu = None
                if phr is not None:
                    self._sync_harmony_state_from_node(phr)
                    self._direct_proc_synced_sig = (phr.id, phr.content_hash)
            elif mode == "euclid" and proc_mode == "euclid":
                self.phrase_view_mode = "euclid"
                self._context_menu = None
                if phr is not None:
                    self._sync_euclid_state_from_node(phr)
                    self._direct_proc_synced_sig = (phr.id, phr.content_hash)
            elif mode == "board" and proc_mode == "board":
                self.phrase_view_mode = "board"
                self._context_menu = None
                if phr is not None:
                    self._lab_board_id = phr.id
                    self._direct_proc_synced_sig = (phr.id, phr.content_hash)
            elif mode in ("piano", "steps", "score", "draw"):
                self.phrase_view_mode = mode
                self._context_menu = None
                if phr is not None and phr.is_editable:
                    cur_vm = str(phr.payload.get("view_mode") or "piano").strip().lower()
                    if cur_vm != mode:
                        self._pr_synced_view_pid = phr.id
                        self._pr_synced_view_saved = mode
                        self.run_command(format_command("phrase.set_view_mode", phr.id, mode), ctx=ctx, toast=False)

        @nb.on_change("phrase_score_clef_sel")
        def _on_phrase_score_clef(ctx: Any) -> None:
            cl = str(ctx.value("phrase_score_clef_sel")).strip().lower()
            if cl in VALID_CLEFS:
                self.phrase_score_clef = cl

        @nb.on_change("phrase_score_dur_sel")
        def _on_phrase_score_dur(ctx: Any) -> None:
            try:
                self.score_note_dur = max(0.25, min(4.0, float(ctx.value("phrase_score_dur_sel"))))
            except (TypeError, ValueError):
                pass

        @nb.on_click("btn_phrase_score_dot")
        def _on_phrase_score_dot(_ctx: Any) -> None:
            self.score_note_dotted = not self.score_note_dotted

        # --- Multi-Stave Partituuri (`score`) Editor Widget Handlers (`SPEC-032`) ---

        @nb.on_change("score_ed_sel")
        def _on_score_ed_sel(ctx: Any) -> None:
            sid = str(ctx.value("score_ed_sel"))
            if sid and sid in self.controller.graph:
                self._sc_selected_staff_id = None
                self.run_command(format_command("view.focus", sid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("score_rename")
        def _on_score_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            sc_node = self._active_score()
            new_n = str(ev.get("value", "")).strip()
            if sc_node is not None and new_n and new_n != _display_name(sc_node):
                self.run_command(format_command("node.rename", sc_node.id, new_n), ctx=ctx)

        @nb.on_click("btn_new_score")
        def _on_new_score(ctx: Any) -> None:
            ph = self._active_phrase()
            vc = self._active_voice()
            self._sc_selected_staff_id = None
            self.run_command(
                format_command(
                    "score.create",
                    name=f"Score {len(self._scores()) + 1}",
                    phrase=(ph.id if ph else None),
                    voice=(vc.id if vc else None),
                    clef="auto",
                ),
                ctx=ctx,
            )

        @nb.on_change("score_key_sel")
        def _on_score_key_sel(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is not None and sc_node.is_editable:
                self.run_command(format_command("score.set_key", sc_node.id, str(ctx.value("score_key_sel"))), ctx=ctx, toast=False)

        @nb.on_change("score_meter_sel")
        def _on_score_meter_sel(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is not None and sc_node.is_editable:
                self.run_command(format_command("score.set_meter", sc_node.id, str(ctx.value("score_meter_sel"))), ctx=ctx, toast=False)

        @nb.on_click("btn_sc_bars_dec")
        def _on_sc_bars_dec(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is not None and sc_node.is_editable:
                cur = int(round(float(Decimal(str(sc_node.payload.get("length_bars", 4))))))
                self.run_command(format_command("score.set_bars", sc_node.id, max(1, cur - 1)), ctx=ctx, toast=False)

        @nb.on_click("btn_sc_bars_inc")
        def _on_sc_bars_inc(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is not None and sc_node.is_editable:
                cur = int(round(float(Decimal(str(sc_node.payload.get("length_bars", 4))))))
                self.run_command(format_command("score.set_bars", sc_node.id, min(128, cur + 1)), ctx=ctx, toast=False)

        @nb.on_change("score_dur_sel")
        def _on_score_dur_sel(ctx: Any) -> None:
            try:
                self.score_note_dur = max(0.25, min(4.0, float(ctx.value("score_dur_sel"))))
            except (TypeError, ValueError):
                pass

        @nb.on_click("btn_sc_dot")
        def _on_sc_dot(_ctx: Any) -> None:
            self.score_note_dotted = not self.score_note_dotted

        @nb.on_change("score_view_tabs")
        def _on_score_view_tabs(ctx: Any) -> None:
            mode = str(ctx.value("score_view_tabs")).strip().lower()
            if mode in ("sheet", "roll") and mode != self.score_view_mode:
                self.run_command(format_command("view.score_mode", mode), ctx=ctx, toast=False)

        @nb.on_change("score_snap_sel")
        def _on_score_snap_sel(ctx: Any) -> None:
            try:
                val = float(ctx.value("score_snap_sel"))
                self.run_command(format_command("view.snap", val), ctx=ctx, toast=False)
            except (TypeError, ValueError):
                pass

        @nb.on_click("btn_sc_ghosts")
        def _on_btn_sc_ghosts(ctx: Any) -> None:
            self.run_command(format_command("view.score_mode", self.score_view_mode, ghosts="toggle"), ctx=ctx, toast=False)

        @nb.on_click("btn_sc_mod_bar_dec")
        def _on_sc_mod_bar_dec(_ctx: Any) -> None:
            self._sc_mod_bar = max(1, int(getattr(self, "_sc_mod_bar", 1)) - 1)

        @nb.on_click("btn_sc_mod_bar_inc")
        def _on_sc_mod_bar_inc(_ctx: Any) -> None:
            sc_node = self._active_score()
            max_b = max(1, int(round(float(Decimal(str(sc_node.payload.get("length_bars", 4))))))) if sc_node else 64
            self._sc_mod_bar = min(max_b, int(getattr(self, "_sc_mod_bar", 1)) + 1)

        @nb.on_change("sc_mod_key_sel")
        def _on_sc_mod_key_sel(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is None or not sc_node.is_editable:
                return
            bar_n = max(1, int(getattr(self, "_sc_mod_bar", 1)))
            k_val = str(ctx.value("sc_mod_key_sel") or "").strip()
            if k_val:
                self.run_command(format_command("score.set_key_change", sc_node.id, bar=bar_n, key=k_val), ctx=ctx)
            else:
                self.run_command(format_command("score.set_key_change", sc_node.id, bar=bar_n, clear=True), ctx=ctx, toast=False)

        @nb.on_click("btn_sc_zoom_out")
        def _on_sc_zoom_out(_ctx: Any) -> None:
            self.sc_px_per_beat = max(SC_ZOOM_MIN, round(self.sc_px_per_beat * 0.85, 1))
            self._set_sc_left_beat(self.sc_left_beat)

        @nb.on_click("btn_sc_zoom_in")
        def _on_sc_zoom_in(_ctx: Any) -> None:
            self.sc_px_per_beat = min(SC_ZOOM_MAX, round(self.sc_px_per_beat * 1.18, 1))
            self._set_sc_left_beat(self.sc_left_beat)

        @nb.on_click("btn_sc_add_staff")
        def _on_sc_add_staff(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is None or not sc_node.is_editable:
                return
            staves = list(sc_node.payload.get("staves") or [])
            used_p = {str(s.get("phrase_id", "")) for s in staves}
            used_v = {str(s.get("voice_id", "")) for s in staves}
            phrases = self._phrases()
            voices = self._voices()
            if not phrases:
                ctx.toast("Create a Phrase first")
                return
            # Prefer next unused phrase; if all phrases used, reuse active phrase on next voice (multi-instrument doubling!)
            pick_p = next((p for p in phrases if p.id not in used_p), self._active_phrase() or phrases[0])
            pick_v = next((v for v in voices if v.id not in used_v), self._active_voice() or (voices[0] if voices else None))
            res = self.run_command(
                format_command(
                    "score.add_staff",
                    sc_node.id,
                    phrase=pick_p.id,
                    voice=(pick_v.id if pick_v else None),
                    clef="auto",
                ),
                ctx=ctx,
            )
            if res.ok and res.data.get("staff_id"):
                self._sc_selected_staff_id = str(res.data["staff_id"])

        @nb.on_change("sc_staff_phrase_sel")
        def _on_sc_staff_phrase(ctx: Any) -> None:
            sc_node = self._active_score()
            sid = self._sc_selected_staff_id
            pid = str(ctx.value("sc_staff_phrase_sel"))
            if sc_node is not None and sc_node.is_editable and sid and pid:
                self.run_command(format_command("score.update_staff", sc_node.id, sid, phrase=pid), ctx=ctx, toast=False)

        @nb.on_change("sc_staff_voice_sel")
        def _on_sc_staff_voice(ctx: Any) -> None:
            sc_node = self._active_score()
            sid = self._sc_selected_staff_id
            vid = str(ctx.value("sc_staff_voice_sel"))
            if sc_node is not None and sc_node.is_editable and sid:
                self.run_command(format_command("score.update_staff", sc_node.id, sid, voice=vid), ctx=ctx, toast=False)

        @nb.on_change("sc_staff_clef_sel")
        def _on_sc_staff_clef(ctx: Any) -> None:
            sc_node = self._active_score()
            sid = self._sc_selected_staff_id
            cl = str(ctx.value("sc_staff_clef_sel")).strip().lower()
            if sc_node is not None and sc_node.is_editable and sid and cl in VALID_CLEFS:
                self.run_command(format_command("score.update_staff", sc_node.id, sid, clef=cl), ctx=ctx, toast=False)

        @nb.on_change("sc_staff_channel_in")
        def _on_sc_staff_channel(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            sc_node = self._active_score()
            sid = self._sc_selected_staff_id
            ch_val = str(ev.get("value", "")).strip()
            if sc_node is not None and sc_node.is_editable and sid:
                self.run_command(format_command("score.update_staff", sc_node.id, sid, channel=ch_val), ctx=ctx)

        @nb.on_click("btn_sc_thaw_staff")
        def _on_sc_thaw_staff(ctx: Any) -> None:
            sc_node = self._active_score()
            sid = self._sc_selected_staff_id
            if sc_node is None or not sid:
                return
            st = next((s for s in (sc_node.payload.get("staves") or ()) if str(s.get("staff_id")) == sid), None)
            if st is None:
                return
            pid = str(st.get("phrase_id", ""))
            if pid in self.controller.graph and self.controller.graph.get(pid).is_derived:
                res = self.run_command(format_command("node.thaw", pid), ctx=ctx)
                if res.ok and res.data.get("node_id"):
                    self.run_command(
                        format_command("score.update_staff", sc_node.id, sid, phrase=str(res.data["node_id"])),
                        ctx=ctx,
                        toast=False,
                    )

        @nb.on_click("btn_play_score_in_track")
        def _on_play_score_in_track(ctx: Any) -> None:
            if self._play_loading or (self.is_playing and self.play_mode == "track" and self.sc_draft_inject_enabled):
                self.run_command("transport.stop", ctx=ctx, toast=False)
            else:
                self.run_command("transport.play score_ctx", ctx=ctx, toast=False)

        @nb.on_click("btn_score_to_track")
        def _on_score_to_track(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is None:
                return
            if self.is_playing and self.play_mode == "score":
                self.stop_playback()
            self.run_command(
                format_command("score.to_track", sc_node.id, seed=self.seed_value, **{"async": True}),
                ctx=ctx,
            )

        @nb.on_click("btn_tr_open_source_score")
        def _on_tr_open_source_score(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None:
                return
            src_sc = self._track_source_score_id(tr)
            if src_sc and src_sc in self.controller.graph:
                self.run_command(format_command("view.focus", src_sc, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_recompute")
        def _on_tr_recompute(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and tr.is_derived:
                self.run_command(format_command("node.recompute", tr.id, **{"async": True}), ctx=ctx)

        @nb.on_click("btn_tr_thaw")
        def _on_tr_thaw(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and not tr.is_editable:
                self.run_command(format_command("node.thaw", tr.id), ctx=ctx)

        @nb.on_change("step_lane_tabs")
        def _on_step_lane_tabs(ctx: Any) -> None:
            lm = str(ctx.value("step_lane_tabs")).strip().lower()
            if lm in ("kit", "scale"):
                self.step_lane_mode = lm

        @nb.on_click("btn_step_bar_prev")
        def _on_step_bar_prev(_ctx: Any) -> None:
            self.step_bar_idx = max(0, self.step_bar_idx - 1)
            self._step_manual_nav_at = time.monotonic()

        @nb.on_click("btn_step_bar_next")
        def _on_step_bar_next(_ctx: Any) -> None:
            p = self._active_phrase()
            max_bars = max(1, int(math.ceil(float(p.payload.get("length_bars", 4.0))))) if p else 4
            self.step_bar_idx = min(max_bars - 1, self.step_bar_idx + 1)
            self._step_manual_nav_at = time.monotonic()

        @nb.on_click("btn_step_oct_down")
        def _on_step_oct_down(_ctx: Any) -> None:
            self._step_shift_scale_octave(-1)

        @nb.on_click("btn_step_oct_up")
        def _on_step_oct_up(_ctx: Any) -> None:
            self._step_shift_scale_octave(1)

        @nb.on_click("btn_phr_vel_dec")
        def _on_phr_vel_dec(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is None:
                return
            notes = list(phr.payload.get("notes") or [])
            _avg, _lbl, sel_idxs, can_edit = self._phrase_velocity_target_info(phr, notes)
            if not can_edit:
                return
            idx_s = ",".join(str(i) for i in sel_idxs) if sel_idxs else None
            self.run_command(format_command("phrase.velocity", phr.id, delta=-8, indices=idx_s), ctx=ctx, toast=False)

        @nb.on_click("btn_phr_vel_inc")
        def _on_phr_vel_inc(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is None:
                return
            notes = list(phr.payload.get("notes") or [])
            _avg, _lbl, sel_idxs, can_edit = self._phrase_velocity_target_info(phr, notes)
            if not can_edit:
                return
            idx_s = ",".join(str(i) for i in sel_idxs) if sel_idxs else None
            self.run_command(format_command("phrase.velocity", phr.id, delta=8, indices=idx_s), ctx=ctx, toast=False)

        @nb.on_change("phrase_vel_slider")
        def _on_phr_vel_slider(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is None:
                return
            notes = list(phr.payload.get("notes") or [])
            cur_avg, _lbl, sel_idxs, can_edit = self._phrase_velocity_target_info(phr, notes)
            if not can_edit:
                return
            try:
                tgt = max(1, min(127, int(round(float(ctx.value("phrase_vel_slider"))))))
            except Exception:
                return
            if tgt == cur_avg:
                return
            idx_s = ",".join(str(i) for i in sel_idxs) if sel_idxs else None
            self.run_command(format_command("phrase.velocity", phr.id, target=tgt, indices=idx_s), ctx=ctx, toast=False)

        @nb.on_click("btn_close_compose")
        def _on_close_compose(_ctx: Any) -> None:
            self.show_compose = False

        @nb.on_change("compose_chords_in")
        def _on_comp_chords(_ctx: Any, ev: dict[str, Any]) -> None:
            self._comp_chords = str(ev.get("value", ""))

        @nb.on_change("compose_voicing_sel")
        def _on_comp_voicing(ctx: Any) -> None:
            self._comp_voicing = str(ctx.value("compose_voicing_sel"))

        @nb.on_change("compose_euc_k")
        def _on_comp_k(_ctx: Any, ev: dict[str, Any]) -> None:
            self._comp_euc_k = str(ev.get("value", ""))

        @nb.on_change("compose_euc_n")
        def _on_comp_n(_ctx: Any, ev: dict[str, Any]) -> None:
            self._comp_euc_n = str(ev.get("value", ""))

        @nb.on_change("compose_euc_rot")
        def _on_comp_rot(_ctx: Any, ev: dict[str, Any]) -> None:
            self._comp_euc_rot = str(ev.get("value", ""))

        @nb.on_change("compose_euc_step")
        def _on_comp_step(ctx: Any) -> None:
            self._comp_euc_step = str(ctx.value("compose_euc_step"))

        @nb.on_change("compose_arp_pat")
        def _on_comp_arp_pat(ctx: Any) -> None:
            self._comp_arp_pat = str(ctx.value("compose_arp_pat"))

        @nb.on_change("compose_arp_rate")
        def _on_comp_arp_rate(ctx: Any) -> None:
            self._comp_arp_rate = str(ctx.value("compose_arp_rate"))

        @nb.on_change("compose_arp_oct")
        def _on_comp_arp_oct(ctx: Any) -> None:
            self._comp_arp_oct = str(ctx.value("compose_arp_oct"))

        @nb.on_change("compose_harm_deg")
        def _on_comp_harm_deg(ctx: Any) -> None:
            self._comp_harm_deg = str(ctx.value("compose_harm_deg"))

        @nb.on_change("compose_partner_sel")
        def _on_comp_partner(ctx: Any) -> None:
            self._comp_partner_id = str(ctx.value("compose_partner_sel"))

        @nb.on_change("compose_rhythm_mode")
        def _on_comp_rmode(ctx: Any) -> None:
            self._comp_rhythm_mode = str(ctx.value("compose_rhythm_mode"))

        @nb.on_click("btn_gen_chords")
        def _on_gen_chords(ctx: Any) -> None:
            prog = self._comp_chords.strip() or chord_presets_for_key(self._get_key())[0][1]
            res = self.run_command(
                format_command("phrase.chords", prog, bars="auto", voicing=self._comp_voicing),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_gen_euclid")
        def _on_gen_euclid(ctx: Any) -> None:
            try:
                k_val = int(self._comp_euc_k.strip() or "5")
                n_val = int(self._comp_euc_n.strip() or "8")
                rot_val = int(self._comp_euc_rot.strip() or "0")
                step_val = float(self._comp_euc_step or "0.5")
            except ValueError:
                self.status_message = "k, n, rot must be integers"
                return
            ts_euc = self._harmony_inherited_time_sig()
            res = self.run_command(
                format_command(
                    "phrase.euclidean",
                    k_val,
                    n_val,
                    rot=rot_val,
                    step=step_val,
                    bars=1,
                    time_sig=ts_euc if ts_euc != "4/4" else None,
                ),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_gen_board")
        def _on_gen_board(ctx: Any) -> None:
            act = self._active_phrase()
            seed_pid = act.id if (act is not None and bool(act.payload.get("notes")) and getattr(act.origin, "command", "") != "phrase.arrange") else None
            ts_bd = self._harmony_inherited_time_sig()
            res = self.run_command(
                format_command(
                    "phrase.arrange",
                    name=f"Motif Board {len(self._lab_boards()) + 1}",
                    bars=8,
                    time_sig=ts_bd if ts_bd != "4/4" else None,
                    seed_phrase=seed_pid,
                ),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_arp")
        def _on_do_arp(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            res = self.run_command(
                format_command(
                    "phrase.arpeggiate",
                    phrase.id,
                    pattern=self._comp_arp_pat,
                    rate=float(self._comp_arp_rate or "0.25"),
                    octaves=int(self._comp_arp_oct or "1"),
                ),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_harm_layer")
        def _on_do_harm_layer(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            res = self.run_command(
                format_command("phrase.harmonize", phrase.id, degree=int(self._comp_harm_deg or "3"), include_source=True),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_harm_only")
        def _on_do_harm_only(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            res = self.run_command(
                format_command("phrase.harmonize", phrase.id, degree=int(self._comp_harm_deg or "3"), include_source=False),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_humanize")
        def _on_do_humanize(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            res = self.run_command(format_command("phrase.humanize", phrase.id, timing=0.02, vel=10), ctx=ctx)
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_repeat")
        def _on_do_repeat(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            res = self.run_command(format_command("phrase.repeat", phrase.id, times=2), ctx=ctx)
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_merge")
        def _on_do_merge(ctx: Any) -> None:
            phrase = self._active_phrase()
            partner = self._comp_partner_id
            if phrase is None or not partner or partner not in self.controller.graph:
                return
            res = self.run_command(format_command("phrase.merge", phrase.id, partner), ctx=ctx)
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_apply_rhythm")
        def _on_do_apply_rhythm(ctx: Any) -> None:
            phrase = self._active_phrase()
            partner = self._comp_partner_id
            if phrase is None or not partner or partner not in self.controller.graph:
                return
            res = self.run_command(
                format_command("phrase.apply_rhythm", phrase.id, partner, mode=self._comp_rhythm_mode),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_concat")
        def _on_do_concat(ctx: Any) -> None:
            phrase = self._active_phrase()
            partner = self._comp_partner_id
            if phrase is None or not partner or partner not in self.controller.graph:
                return
            res = self.run_command(format_command("phrase.concat", phrase.id, partner), ctx=ctx)
            if res.ok:
                self.show_compose = False

        @nb.on_change("cmd_bar")
        def _on_cmd_bar(ctx: Any, ev: dict[str, Any]) -> None:
            self._cmd_input = str(ev.get("value", ""))
            if ev.get("submitted") and self._cmd_input.strip():
                line = self._cmd_input.strip()
                self._cmd_input = ""
                self.run_command(line, ctx=ctx)

        @nb.on_click("btn_cmd_run")
        def _on_cmd_run(ctx: Any) -> None:
            line = self._cmd_input.strip()
            if line:
                self._cmd_input = ""
                self.run_command(line, ctx=ctx)

        # Piano Roll explicit zoom buttons (`SPEC-015` §4.4)
        @nb.on_click("btn_pr_zoom_out")
        def _on_pr_zoom_out(ctx: Any) -> None:
            new_z = max(PR_ZOOM_MIN, round(self.pr_px_per_beat * 0.8))
            self.run_command(format_command("view.zoom", new_z), ctx=ctx, toast=False)

        @nb.on_click("btn_pr_zoom_in")
        def _on_pr_zoom_in(ctx: Any) -> None:
            new_z = min(PR_ZOOM_MAX, round(self.pr_px_per_beat * 1.25))
            self.run_command(format_command("view.zoom", new_z), ctx=ctx, toast=False)

        @nb.on_change("phrase_sel")
        def _on_phrase_sel(ctx: Any) -> None:
            pid = str(ctx.value("phrase_sel"))
            if pid in self.controller.graph:
                self.run_command(format_command("view.focus", pid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("phrase_rename")
        def _on_phrase_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            phrase = self._active_phrase()
            if phrase is not None:
                self.run_command(format_command("node.rename", phrase.id, str(ev.get("value", "")).strip()), ctx=ctx)

        @nb.on_click("btn_new_phrase")
        def _on_new_phrase(ctx: Any) -> None:
            n = len(self._phrases()) + 1
            tr = self._active_track()
            tr_ts = str(tr.payload.get("time_sig") or "4/4") if tr is not None else "4/4"
            res = self.run_command(
                format_command("phrase.create", name=f"Phrase {n}", bars=4, time_sig=tr_ts if tr_ts != "4/4" else None),
                ctx=ctx,
            )
            if res.ok and res.data.get("node"):
                nid = str(res.data["node"]["id"])
                self.run_command(format_command("view.focus", nid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_detect_key")
        def _on_detect_key(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is not None:
                self.run_command(format_command("key.detect", phrase.id, bind=True), ctx=ctx)

        @nb.on_click("btn_thaw_phrase")
        def _on_thaw_phrase(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is not None and not phrase.is_editable:
                res = self.run_command(format_command("node.thaw", phrase.id), ctx=ctx)
                if res.ok and self.phrase_view_mode in ("chords", "euclid", "board"):
                    self.phrase_view_mode = "piano"

        @nb.on_change("voice_sel")
        def _on_voice_sel(ctx: Any) -> None:
            vid = str(ctx.value("voice_sel"))
            if vid in self.controller.graph:
                self.run_command(format_command("view.select_voice", vid), ctx=ctx, toast=False)

        @nb.on_change("snap_sel")
        def _on_snap_sel(ctx: Any) -> None:
            raw = str(ctx.value("snap_sel") or "").strip()
            phrase = self._active_phrase()
            if raw == "1/8T":
                self.snap_beats = round(1.0 / 3.0, 4)
                if phrase is not None:
                    self.run_command(format_command("phrase.set_grid", phrase.id, default_subdiv=3, default_ratios="none"), ctx=ctx, toast=False)
                return
            if raw == "1/16T":
                self.snap_beats = round(1.0 / 6.0, 4)
                if phrase is not None:
                    self.run_command(format_command("phrase.set_grid", phrase.id, default_subdiv=6, default_ratios="none"), ctx=ctx, toast=False)
                return
            if raw == "swing66":
                self.snap_beats = 0.5
                if phrase is not None:
                    self.run_command(format_command("phrase.set_grid", phrase.id, default_subdiv=2, default_ratios="2,1"), ctx=ctx, toast=False)
                return
            try:
                sb = float(raw)
                self.run_command(format_command("view.snap", sb), ctx=ctx, toast=False)
                if phrase is not None and self._active_rhythm_grid(phrase) is not None:
                    ds = max(1, min(8, int(round(1.0 / max(0.125, sb)))))
                    self.run_command(format_command("phrase.set_grid", phrase.id, default_subdiv=ds, default_ratios="none"), ctx=ctx, toast=False)
            except ValueError:
                pass

        def _apply_grid_split(
            ctx: Any,
            *,
            div: int | None = None,
            ratios: str | None = None,
            per_beat: bool = False,
            clear: bool = False,
        ) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            sel = self._pr_grid_sel
            if clear:
                if sel is not None:
                    self.run_command(format_command("phrase.set_grid", phrase.id, clear_span=f"{sel[0]:g}:{sel[1]:g}"), ctx=ctx, toast=False)
                    self._pr_grid_sel = None
                else:
                    self.run_command(format_command("phrase.set_grid", phrase.id, reset=True), ctx=ctx, toast=False)
                return
            assert div is not None
            if sel is not None:
                kw_g: dict[str, Any] = {"span": f"{sel[0]:g}:{sel[1]:g}", "div": div}
                if ratios is not None:
                    kw_g["ratios"] = ratios
                    if per_beat and (sel[1] - sel[0]) > 1.0 + 1e-4:
                        kw_g["per_beat"] = True
                self.run_command(format_command("phrase.set_grid", phrase.id, **kw_g), ctx=ctx, toast=False)
            else:
                kw_g = {"default_subdiv": div, "default_ratios": ratios or "none"}
                self.run_command(format_command("phrase.set_grid", phrase.id, **kw_g), ctx=ctx, toast=False)

        nb.on_click("btn_grid_div2")(lambda ctx: _apply_grid_split(ctx, div=2))
        nb.on_click("btn_grid_div3")(lambda ctx: _apply_grid_split(ctx, div=3))
        nb.on_click("btn_grid_div4")(lambda ctx: _apply_grid_split(ctx, div=4))
        nb.on_click("btn_grid_div5")(lambda ctx: _apply_grid_split(ctx, div=5))
        nb.on_click("btn_grid_sw")(lambda ctx: _apply_grid_split(ctx, div=2, ratios="2,1", per_beat=True))
        nb.on_click("btn_grid_sw_span")(lambda ctx: _apply_grid_split(ctx, div=2, ratios="2,1", per_beat=False))
        nb.on_click("btn_grid_clr")(lambda ctx: _apply_grid_split(ctx, clear=True))

        @nb.on_change("seed_input")
        def _on_seed_change(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            try:
                val = int(str(ev.get("value", "42")).strip())
                self.run_command(format_command("view.seed", val), ctx=ctx, toast=False)
            except ValueError:
                ctx.toast("Seed must be an integer")

        @nb.on_click("btn_roll_seed")
        def _on_roll_seed(ctx: Any) -> None:
            self.run_command(format_command("view.seed", random.randint(1, 99999)), ctx=ctx)

        @nb.on_click("btn_preview_guide")
        def _on_preview_guide(_ctx: Any) -> None:
            if self._active_wasm_voice() is not None:
                self.enqueue_render(engine_id="wasm_synth", async_mode=False)
            else:
                self.enqueue_render(engine_id="guide_synth", async_mode=False)

        @nb.on_click("btn_render_voice")
        def _on_render_voice(_ctx: Any) -> None:
            self.enqueue_render(engine_id=None, async_mode=True)

        @nb.on_change("lyrics_area")
        def _on_lyrics_change(ctx: Any, ev: dict[str, Any]) -> None:
            phrase = self._active_phrase()
            if phrase is not None:
                new_val = str(ev.get("value", ""))
                if new_val == self._phrase_lyrics(phrase):
                    return
                self.run_command(format_command("lyrics.set", phrase.id, new_val), ctx=ctx, toast=False)

        @nb.on_change("lyrics_source_sel")
        def _on_lyrics_source_sel(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            sel = str(ctx.value("lyrics_source_sel") or "").strip()
            cur_lnid = str(phrase.payload.get("lyrics_node_id") or "").strip()
            if sel == cur_lnid:
                return
            if not sel:
                self.run_command(format_command("lyrics.attach", phrase.id, "none"), ctx=ctx)
            elif sel in self.controller.graph:
                self.run_command(format_command("lyrics.attach", phrase.id, sel), ctx=ctx)

        @nb.on_click("btn_lyrics_source_act")
        def _on_lyrics_source_act(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            cur_lnid = str(phrase.payload.get("lyrics_node_id") or "").strip()
            if cur_lnid and cur_lnid in self.controller.graph:
                self.run_command(format_command("lyrics.attach", phrase.id, "none"), ctx=ctx)
            else:
                self.run_command(format_command("lyrics.attach", phrase.id, "new"), ctx=ctx)

        @nb.on_change("lyr_mel_contour_sel")
        def _on_lyr_mel_contour(ctx: Any) -> None:
            sel = str(ctx.value("lyr_mel_contour_sel") or "arch").strip().lower()
            if sel:
                self._lyr_mel_contour = sel

        @nb.on_click("btn_lyr_to_melody")
        def _on_lyr_to_melody(ctx: Any) -> None:
            self._run_lyrics_to_melody_action(ctx, bump_seed=False)

        @nb.on_click("btn_lyr_reintonate")
        def _on_lyr_reintonate(ctx: Any) -> None:
            self._run_lyrics_reintonate_action(ctx, bump_seed=False)

        @nb.on_click("btn_lyr_mel_rnd")
        def _on_lyr_mel_rnd(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            notes = list(phrase.payload.get("notes") or ())
            if notes:
                self._run_lyrics_reintonate_action(ctx, bump_seed=True)
            else:
                self._run_lyrics_to_melody_action(ctx, bump_seed=True)

        # --- Voice Editor Handlers (`SPEC-016`) ---

        @nb.on_change("voice_ed_sel")
        def _on_voice_ed_sel(ctx: Any) -> None:
            vid = str(ctx.value("voice_ed_sel"))
            if vid in self.controller.graph:
                self.run_command(format_command("view.focus", vid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("voice_ed_rename")
        def _on_voice_ed_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            v = self._active_voice()
            if v is not None:
                self.run_command(format_command("node.rename", v.id, str(ev.get("value", "")).strip()), ctx=ctx)

        @nb.on_click("btn_new_voice")
        def _on_new_voice(ctx: Any) -> None:
            n = len(self._voices()) + 1
            res = self.run_command(format_command("voice.create", name=f"Voice {n}", role="vocal", engine="finnish_svs"), ctx=ctx)
            if res.ok and res.data.get("node"):
                self.run_command(format_command("view.focus", str(res.data["node"]["id"]), open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("voice_role_tabs")
        def _on_voice_role(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                eng = str(v.payload.get("engine_id", ""))
                mref = str(v.payload.get("model_ref", ""))
                if forced_role_for_engine(eng, mref) is None:
                    self.run_command(format_command("voice.update", v.id, role=str(ctx.value("voice_role_tabs"))), ctx=ctx)

        @nb.on_change("voice_engine_sel")
        def _on_voice_engine(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                eng = str(ctx.value("voice_engine_sel"))
                if eng == "finnish_svs":
                    self.run_command(format_command("voice.update", v.id, engine=eng, model="finnish_svs_v2"), ctx=ctx)
                elif eng == "stem_synth":
                    dp = dict(v.payload.get("default_params") or {})
                    inst = resolve_stem_instrument(str(dp.get("instrument") or v.name or "piano"))
                    has_v2 = any(
                        (r / "stem_synth_v2.pt").is_file()
                        for r in (Path(__file__).resolve().parents[2] / "models", Path.home() / "super-studio-models")
                    )
                    pref_mod = "stem_synth_v2" if (has_v2 or inst == "drums" or dp.get("stem_context")) else DEFAULT_STEM_MODEL_REF
                    self.run_command(
                        format_command("voice.update", v.id, engine=eng, model=pref_mod, instrument=inst),
                        ctx=ctx,
                    )
                elif eng == "wasm_synth":
                    carts = self._get_wasm_cartridges()
                    cur_m = str(v.payload.get("model_ref", "")).strip()
                    cart_id = cur_m if any(c.id == cur_m for c in carts) else (carts[0].id if carts else "")
                    self.run_command(format_command("voice.update", v.id, engine=eng, model=cart_id), ctx=ctx)
                elif eng == "sampler":
                    self.run_command(format_command("voice.update", v.id, engine=eng, model="sampler_v1"), ctx=ctx)
                elif eng == "guide_synth":
                    self.run_command(format_command("voice.update", v.id, engine=eng, model="guide_synth"), ctx=ctx)
                else:
                    cur_role = str(v.payload.get("role", "instrument"))
                    default_m = "stage5_fi_vocal_xl" if cur_role == "vocal" else "stage2_xl_super"
                    self.run_command(format_command("voice.update", v.id, engine=eng, model=default_m), ctx=ctx)

        @nb.on_change("voice_model_sel")
        def _on_voice_model(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self.run_command(format_command("voice.update", v.id, model=str(ctx.value("voice_model_sel"))), ctx=ctx)

        @nb.on_change("voice_svs_choir_sel")
        def _on_voice_svs_choir(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cv = str(ctx.value("voice_svs_choir_sel")).strip()
                if cv:
                    self.run_command(format_command("voice.update", v.id, choir_voices=int(cv)), ctx=ctx)

        @nb.on_change("voice_svs_section_sel")
        def _on_voice_svs_section(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                sec = str(ctx.value("voice_svs_section_sel")).strip().lower()
                if sec:
                    self.run_command(format_command("voice.update", v.id, choir_section=sec), ctx=ctx)

        @nb.on_change("voice_svs_spread_sl")
        def _on_voice_svs_spread(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                sp = round(float(ctx.value("voice_svs_spread_sl")), 2)
                self.run_command(format_command("voice.update", v.id, choir_spread=sp), ctx=ctx, toast=False)

        @nb.on_change("voice_svs_loud_sl")
        def _on_voice_svs_loud(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self.run_command(format_command("voice.update", v.id, vocal_loudness=round(float(ctx.value("voice_svs_loud_sl")), 2)), ctx=ctx, toast=False)

        @nb.on_change("voice_svs_eff_sl")
        def _on_voice_svs_eff(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self.run_command(format_command("voice.update", v.id, vocal_effort=round(float(ctx.value("voice_svs_eff_sl")), 2)), ctx=ctx, toast=False)

        @nb.on_change("voice_svs_br_sl")
        def _on_voice_svs_br(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self.run_command(format_command("voice.update", v.id, vocal_breathiness=round(float(ctx.value("voice_svs_br_sl")), 2)), ctx=ctx, toast=False)

        @nb.on_click("btn_svs_v3_gesture")
        def _on_voice_svs_gesture(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cur_g = bool((v.payload.get("default_params") or {}).get("vocal_gesture", False))
                self.run_command(format_command("voice.update", v.id, vocal_gesture=("false" if cur_g else "true")), ctx=ctx, toast=False)

        def _apply_svs_v3_preset(ctx: Any, loud: float, eff: float, br: float, label: str) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                kw_p: dict[str, Any] = {
                    "vocal_loudness": loud,
                    "vocal_effort": eff,
                    "vocal_breathiness": br,
                }
                if any(
                    (r / "finnish_svs_v3.pt").is_file()
                    for r in (Path(__file__).resolve().parents[2] / "models", Path.home() / "super-studio-models")
                ):
                    kw_p["model"] = "finnish_svs_v3"
                self.run_command(format_command("voice.update", v.id, **kw_p), ctx=ctx, toast=False)
                ctx.toast(f"SVS v3 preset: {label} (L={loud:.2f} E={eff:.2f} B={br:.2f})")

        @nb.on_click("btn_svs_v3_whisper")
        def _on_voice_svs_whisper(ctx: Any) -> None:
            _apply_svs_v3_preset(ctx, 0.25, 0.15, 0.85, "Kuiskaus")

        @nb.on_click("btn_svs_v3_intimate")
        def _on_voice_svs_intimate(ctx: Any) -> None:
            _apply_svs_v3_preset(ctx, 0.50, 0.40, 0.45, "Intiimi")

        @nb.on_click("btn_svs_v3_belt")
        def _on_voice_svs_belt(ctx: Any) -> None:
            _apply_svs_v3_preset(ctx, 0.95, 0.95, 0.05, "Lujaa")

        @nb.on_click("btn_svs_v3_reset")
        def _on_voice_svs_v3_reset(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self.run_command(
                    format_command("voice.update", v.id, vocal_loudness="off", vocal_effort="off", vocal_breathiness="off", vocal_gesture="false"),
                    ctx=ctx,
                    toast=False,
                )

        @nb.on_change("voice_stem_inst_sel")
        def _on_voice_stem_inst(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                inst = str(ctx.value("voice_stem_inst_sel"))
                cur_m = str(v.payload.get("model_ref", "")).strip()
                tgt_m = "stem_synth_v2" if inst == "drums" else (cur_m if cur_m in ("stem_synth_v2", "stem_synth_v1") else DEFAULT_STEM_MODEL_REF)
                self.run_command(
                    format_command("voice.update", v.id, model=tgt_m, instrument=inst),
                    ctx=ctx,
                )

        @nb.on_change("voice_stem_model_sel")
        def _on_voice_stem_model(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                mod = str(ctx.value("voice_stem_model_sel")).strip()
                if mod:
                    self.run_command(format_command("voice.update", v.id, model=mod), ctx=ctx)

        @nb.on_click("btn_stem_context_toggle")
        def _on_stem_context_toggle(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cur_c = bool((v.payload.get("default_params") or {}).get("stem_context", False))
                kw_c: dict[str, Any] = {"stem_context": ("false" if cur_c else "true")}
                if not cur_c and any(
                    (r / "stem_synth_v2.pt").is_file()
                    for r in (Path(__file__).resolve().parents[2] / "models", Path.home() / "super-studio-models")
                ):
                    kw_c["model"] = "stem_synth_v2"
                self.run_command(format_command("voice.update", v.id, **kw_c), ctx=ctx, toast=False)

        @nb.on_change("voice_wasm_cart_sel")
        def _on_voice_wasm_cart(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cid = str(ctx.value("voice_wasm_cart_sel"))
                self.run_command(format_command("voice.update", v.id, engine="wasm_synth", model=cid), ctx=ctx)

        @nb.on_change("voice_wasm_style_sel")
        def _on_voice_wasm_style(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                st = str(ctx.value("voice_wasm_style_sel"))
                self.run_command(format_command("voice.update", v.id, gesture_style=st), ctx=ctx)

        @nb.on_change("voice_wasm_poly_sel")
        def _on_voice_wasm_poly(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                pv = str(ctx.value("voice_wasm_poly_sel") or "native").strip().lower()
                self.run_command(format_command("voice.update", v.id, polyphony=pv), ctx=ctx)

        @nb.on_change("voice_wasm_intensity")
        def _on_voice_wasm_intensity(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                val = round(float(ctx.value("voice_wasm_intensity")), 2)
                self._stage_wasm_slider_change(v.id, "intensity", val, ctx=ctx)

        @nb.on_change("voice_wasm_expr")
        def _on_voice_wasm_expr(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                val = round(float(ctx.value("voice_wasm_expr")), 2)
                self._stage_wasm_slider_change(v.id, "expression", val, ctx=ctx)

        @nb.on_click("btn_wasm_rand_knobs")
        def _on_wasm_rand_knobs(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self._wasm_pending_kwargs.pop(v.id, None)
                self.run_command(format_command("voice.update", v.id, randomize_knobs=True), ctx=ctx)
                self._schedule_wasm_live_recompute(v.id)

        @nb.on_click("btn_wasm_reset_knobs")
        def _on_wasm_reset_knobs(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self._wasm_pending_kwargs.pop(v.id, None)
                self.run_command(format_command("voice.update", v.id, reset_knobs=True), ctx=ctx)

        @nb.on_click("btn_wasm_audition")
        def _on_wasm_audition(ctx: Any) -> None:
            ok = self._audition_wasm_cartridge()
            if not ok:
                ctx.toast("No WASM cartridge active")

        @nb.on_click("btn_wasm_live_toggle")
        def _on_wasm_live_toggle(ctx: Any) -> None:
            self.wasm_live_auto_recompute = not self.wasm_live_auto_recompute
            ctx.toast(f"WASM Live Auto-Recompute: {'ON' if self.wasm_live_auto_recompute else 'OFF'}")
            if self.wasm_live_auto_recompute:
                v = self._active_voice()
                if v is not None and str(v.payload.get("engine_id", "")) == "wasm_synth":
                    self._schedule_wasm_live_recompute(v.id)

        @nb.on_change("voice_wasm_preset_sel")
        def _on_voice_wasm_preset_sel(ctx: Any) -> None:
            v = self._active_voice()
            if v is None or not v.is_editable:
                return
            pid = str(ctx.value("voice_wasm_preset_sel")).strip()
            if not pid:
                return
            self._wasm_pending_kwargs.pop(v.id, None)
            self.run_command(format_command("voice.update", v.id, preset=pid), ctx=ctx)
            self._schedule_wasm_live_recompute(v.id)

        @nb.on_change("voice_tuning_preset_sel")
        def _on_voice_tuning_preset(ctx: Any) -> None:
            v = self._active_voice()
            if v is None or not v.is_editable:
                return
            pre = str(ctx.value("voice_tuning_preset_sel") or "12tet").strip()
            self.run_command(format_command("tuning.set", v.id, preset=pre), ctx=ctx)
            if self.audio is not None:
                self.audio.set_tuning(self._active_tuning_table(self._active_voice()))
            self._maybe_prewarm_midi_voice()

        @nb.on_change("voice_tuning_root_sel")
        def _on_voice_tuning_root(ctx: Any) -> None:
            v = self._active_voice()
            if v is None or not v.is_editable:
                return
            root_s = str(ctx.value("voice_tuning_root_sel") or "60").strip()
            self.run_command(format_command("tuning.set", v.id, root=root_s), ctx=ctx)
            if self.audio is not None:
                self.audio.set_tuning(self._active_tuning_table(self._active_voice()))
            self._maybe_prewarm_midi_voice()

        @nb.on_click("btn_voice_tuning_a4")
        def _on_voice_tuning_a4(ctx: Any) -> None:
            v = self._active_voice()
            if v is None or not v.is_editable:
                return
            tbl = self._active_tuning_table(v)
            cur_a4 = tbl.a4_hz if tbl is not None else 440.0
            nxt_a4 = 432.0 if abs(cur_a4 - 440.0) < 1.0 else (415.0 if abs(cur_a4 - 432.0) < 1.0 else 440.0)
            self.run_command(format_command("tuning.set", v.id, a4=nxt_a4), ctx=ctx)
            if self.audio is not None:
                self.audio.set_tuning(self._active_tuning_table(self._active_voice()))
            self._maybe_prewarm_midi_voice()

        @nb.on_click("btn_voice_tuning_clear")
        def _on_voice_tuning_clear(ctx: Any) -> None:
            v = self._active_voice()
            if v is None or not v.is_editable:
                return
            self.run_command(format_command("tuning.clear", v.id), ctx=ctx)
            if self.audio is not None:
                self.audio.set_tuning(self._active_tuning_table(self._active_voice()))
            self._maybe_prewarm_midi_voice()

        for _ki in range(8):
            def _make_wasm_knob_handler(idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    v = self._active_voice()
                    if v is None or not v.is_editable:
                        return
                    cart = self._active_wasm_cartridge(v)
                    if cart is None or idx >= len(cart.knobs):
                        return
                    kdef = cart.knobs[idx]
                    val = round(float(ctx.value(f"voice_wasm_knob_{idx}")), 3)
                    self._stage_wasm_slider_change(v.id, f"knob.{kdef.id}", val, ctx=ctx)
                return _h
            nb.on_change(f"voice_wasm_knob_{_ki}")(_make_wasm_knob_handler(_ki))

            def _make_wasm_learn_handler(idx: int) -> Any:
                def _hl(ctx: Any) -> None:
                    v = self._active_voice()
                    if v is None:
                        return
                    cart = self._active_wasm_cartridge(v)
                    if cart is None or idx >= len(cart.knobs):
                        return
                    kdef = cart.knobs[idx]
                    kp = f"knob.{kdef.id}"
                    if self._is_midi_learn_armed_for("voice_knob", v.id, kp):
                        self.run_command("midi.learn_cancel", ctx=ctx, toast=False)
                    else:
                        cc_b = self._binding_for_target("voice_knob", v.id, kp)
                        if cc_b is not None:
                            self.run_command(format_command("midi.unlearn", cc_b.binding_id), ctx=ctx)
                        elif v.is_editable:
                            self.run_command(
                                format_command(
                                    "midi.learn", "voice_knob", v.id, kp,
                                    min=float(kdef.min_val), max=float(kdef.max_val), step=float(kdef.step or 0.01),
                                ),
                                ctx=ctx,
                            )
                    self._render_studio(ctx)
                return _hl
            nb.on_click(f"btn_wasm_learn_{_ki}")(_make_wasm_learn_handler(_ki))

        @nb.on_change("voice_caption_area")
        def _on_voice_caption(ctx: Any, ev: dict[str, Any]) -> None:
            v = self._active_voice()
            if v is not None:
                self.run_command(format_command("voice.set_caption", v.id, str(ev.get("value", ""))), ctx=ctx, toast=False)

        @nb.on_change("voice_ref_input")
        def _on_voice_ref_input(ctx: Any, ev: dict[str, Any]) -> None:
            self._voice_ref_buf = str(ev.get("value", ""))
            if ev.get("submitted"):
                v = self._active_voice()
                if v is not None and v.is_editable:
                    self.run_command(format_command("voice.update", v.id, ref=self._voice_ref_buf.strip()), ctx=ctx)

        @nb.on_click("btn_voice_ref_apply")
        def _on_voice_ref_apply(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self.run_command(format_command("voice.update", v.id, ref=self._voice_ref_buf.strip()), ctx=ctx)

        @nb.on_click("btn_voice_edit_phrase")
        def _on_voice_edit_phrase(ctx: Any) -> None:
            self.run_command("focus.kind phrase open_editor=true", ctx=ctx, toast=False)

        @nb.on_click("btn_voice_refresh_takes")
        def _on_voice_refresh_takes(ctx: Any) -> None:
            v = self._active_voice()
            if v is None:
                return
            g = self.controller.graph
            targets: list[str] = []
            for nid in g.downstream(v.id, recursive=False):
                if nid not in g or not g.is_stale(nid):
                    continue
                dn = g.get(nid)
                d_cmd = str(getattr(dn.origin, "command", ""))
                if dn.kind == "realization" and dn.is_derived and d_cmd.startswith("audio.render.") and d_cmd != "audio.render.guide_synth":
                    targets.append(nid)
            if targets:
                self._hook_enqueue_nodes(targets)
                self.toast = f"Queued {len(targets)} take(s) for `{_display_name(v)}` in place"
                self._render_studio(ctx)

        # --- Value / Take / Generic Editor Handlers (`SPEC-016` + `SPEC-043` + `SPEC-090`) ---
        self._wire_take_editor_handlers(nb)

        @nb.on_change("take_voice_sel")
        def _on_take_voice_sel(ctx: Any) -> None:
            f = self._focal_node()
            if f is None or f.kind != "realization" or not f.is_derived:
                return
            new_vid = str(ctx.value("take_voice_sel")).strip()
            cur_vid = str((getattr(f.origin, "inputs", {}).get("voice") or ("",))[0])
            if new_vid and new_vid != cur_vid:
                self.run_command(
                    format_command("take.set_voice", f.id, new_vid, **{"async": True}),
                    ctx=ctx,
                )

        @nb.on_change("val_editor_input")
        def _on_val_editor_input(ctx: Any, ev: dict[str, Any]) -> None:
            self._val_edit_buf = str(ev.get("value", ""))
            if ev.get("submitted"):
                f = self._focal_node()
                if f is not None and f.is_editable and f.kind in ("decimal", "text"):
                    self.run_command(format_command("node.set", f.id, self._val_edit_buf.strip()), ctx=ctx)

        @nb.on_click("btn_val_apply")
        def _on_val_apply(ctx: Any) -> None:
            f = self._focal_node()
            if f is not None and f.is_editable and f.kind in ("decimal", "text"):
                self.run_command(format_command("node.set", f.id, self._val_edit_buf.strip()), ctx=ctx)

        @nb.on_click("btn_val_half")
        def _on_val_half(ctx: Any) -> None:
            f = self._focal_node()
            if f is not None and f.kind == "decimal":
                self.run_command(format_command("decimal.derive", f.id, op="scale", factor="0.5", replace_id=f.id), ctx=ctx)

        @nb.on_click("btn_val_double")
        def _on_val_double(ctx: Any) -> None:
            f = self._focal_node()
            if f is not None and f.kind == "decimal":
                self.run_command(format_command("decimal.derive", f.id, op="scale", factor="2", replace_id=f.id), ctx=ctx)

        @nb.on_click("btn_val_plus10")
        def _on_val_plus10(ctx: Any) -> None:
            f = self._focal_node()
            if f is not None and f.kind == "decimal":
                self.run_command(format_command("decimal.derive", f.id, op="offset", delta="10", replace_id=f.id), ctx=ctx)

        @nb.on_click("btn_val_minus10")
        def _on_val_minus10(ctx: Any) -> None:
            f = self._focal_node()
            if f is not None and f.kind == "decimal":
                self.run_command(format_command("decimal.derive", f.id, op="offset", delta="-10", replace_id=f.id), ctx=ctx)

    # --- WRK-076: Finnish Lyrics -> Prosody Melody & Intonation Bar (`SPEC-073`) ---

    def _lyrics_melody_selection_scope(
        self, notes: list[dict[str, Any]]
    ) -> tuple[str, float | None, float | None, list[int] | None, str]:
        """Return `(scope_kind, start_beat, end_beat, note_indices, badge_label)`."""
        gsel = getattr(self, "_pr_grid_sel", None)
        if gsel is not None and len(gsel) == 2 and float(gsel[1]) > float(gsel[0]) + 1e-4:
            b0, b1 = round(float(gsel[0]), 4), round(float(gsel[1]), 4)
            return ("grid", b0, b1, None, f"Grid {b0:g}–{b1:g}b")
        sel_idxs = sorted(i for i in getattr(self, "selected_note_indices", set()) if 0 <= i < len(notes))
        if sel_idxs:
            b0 = min(float(Decimal(str(notes[i].get("start_beat", 0)))) for i in sel_idxs)
            b1 = max(
                float(Decimal(str(notes[i].get("start_beat", 0))))
                + max(0.25, float(Decimal(str(notes[i].get("dur_beats", 0.5)))))
                for i in sel_idxs
            )
            return ("notes", round(b0, 4), round(b1, 4), sel_idxs, f"Sel {len(sel_idxs)}n ({b0:g}–{b1:g}b)")
        return ("full", None, None, None, "Full phrase")

    def _render_lyrics_melody_bar(
        self,
        ctx: Any,
        phrase: Any,
        notes: list[dict[str, Any]],
        rx: float,
        rw: float,
        *,
        info_y: float,
        au_y: float,
        has_syls: bool,
        has_warn: bool,
    ) -> None:
        if phrase is None:
            return
        min_y = info_y + (62.0 if has_warn else 40.0)
        avail_h = au_y - min_y - 4.0
        if avail_h < 28.0:
            return
        sc = ctx.screen
        nb = self.notebook
        Color = self.gesso.Color
        scope_kind, _b0, _b1, _idxs, scope_lbl = self._lyrics_melody_selection_scope(notes)
        is_scoped = scope_kind != "full"
        if avail_h >= 46.0:
            sc.text(
                rx + 12.0, min_y + 1.0,
                "✦ Lyrics → Melody",
                font_size=9.5, bold=True, color=Color.from_hex(0xCBD5E1),
            )
            sc.text(
                rx + rw - 12.0 - min(130.0, len(scope_lbl) * 5.8 + 4.0), min_y + 1.0,
                self._trunc(scope_lbl, 130.0, 9.2, mono=True),
                font_size=9.2, mono=True,
                color=Color.from_hex(0x38BDF8 if is_scoped else 0x64748B),
            )
            bar_y = min_y + 16.0
        else:
            bar_y = min_y

        card_x = rx + 10.0
        card_w = rw - 20.0
        sc.rounded_rect(
            card_x, bar_y, card_w, 28.0, corner_radius=5,
            fill=Color.from_hex(0x0D1526),
            border_width=1.0,
            border_color=Color.from_hex(0x38BDF8 if is_scoped else 0x1E293B),
        )
        contour_val = str(getattr(self, "_lyr_mel_contour", "arch"))
        contour_opts = [
            ("arch", "Arch"),
            ("anthem", "Anthem"),
            ("conversational", "Speech"),
            ("fall", "Fall"),
            ("syncopated", "Syncop"),
        ]
        gap = 4.0
        inner_w = max(200.0, card_w - 8.0)
        dd_w = min(84.0, inner_w * 0.30)
        rnd_w = 36.0
        rem_w = max(90.0, inner_w - dd_w - rnd_w - 3.0 * gap)
        mel_w = round(rem_w * 0.46, 1)
        int_w = round(rem_w - mel_w, 1)

        bx = card_x + 4.0
        by = bar_y + 3.0
        nb.dropdown("lyr_mel_contour_sel", "", contour_opts, value=contour_val, rect=(bx, by, dd_w, 22.0))
        bx += dd_w + gap
        can_mel = phrase.is_editable and has_syls
        nb.button(
            "btn_lyr_to_melody",
            "✦ Mel",
            accent=Color.from_hex(0x7C3AED if can_mel else 0x334155),
            rect=(bx, by, mel_w, 22.0),
        )
        bx += mel_w + gap
        can_int = phrase.is_editable and bool(notes)
        nb.button(
            "btn_lyr_reintonate",
            "♪ Intonoi",
            accent=Color.from_hex(0x0F766E if can_int else 0x334155),
            rect=(bx, by, int_w, 22.0),
        )
        bx += int_w + gap
        nb.button(
            "btn_lyr_mel_rnd",
            "Rnd",
            accent=Color.from_hex(0x4F46E5 if (can_mel or can_int) else 0x334155),
            rect=(bx, by, rnd_w, 22.0),
        )

    def _run_lyrics_to_melody_action(self, ctx: Any, *, bump_seed: bool = False) -> None:
        phrase = self._active_phrase()
        if phrase is None:
            return
        if bump_seed:
            self._lyr_mel_seed = int(getattr(self, "_lyr_mel_seed", 42)) + 1
        seed = int(getattr(self, "_lyr_mel_seed", 42))
        contour = str(getattr(self, "_lyr_mel_contour", "arch"))
        notes = list(phrase.payload.get("notes") or ())
        scope_kind, b0, b1, _idxs, _lbl = self._lyrics_melody_selection_scope(notes)
        kw_cmd: dict[str, Any] = {"contour": contour, "seed": seed}
        if scope_kind in ("grid", "notes") and b0 is not None and b1 is not None:
            kw_cmd["start"] = b0
            kw_cmd["end"] = b1
        v = self._active_voice()
        if v is not None:
            kw_cmd["voice"] = v.id
        self.run_command(format_command("lyrics.to_melody", phrase.id, **kw_cmd), ctx=ctx)

    def _run_lyrics_reintonate_action(self, ctx: Any, *, bump_seed: bool = False) -> None:
        phrase = self._active_phrase()
        if phrase is None:
            return
        if bump_seed:
            self._lyr_mel_seed = int(getattr(self, "_lyr_mel_seed", 42)) + 1
        seed = int(getattr(self, "_lyr_mel_seed", 42))
        contour = str(getattr(self, "_lyr_mel_contour", "arch"))
        notes = list(phrase.payload.get("notes") or ())
        scope_kind, b0, b1, sel_idxs, _lbl = self._lyrics_melody_selection_scope(notes)
        kw_cmd: dict[str, Any] = {"contour": contour, "seed": seed}
        if sel_idxs:
            kw_cmd["indices"] = ",".join(str(i) for i in sel_idxs)
        elif scope_kind == "grid" and b0 is not None and b1 is not None:
            kw_cmd["start"] = b0
            kw_cmd["end"] = b1
        v = self._active_voice()
        if v is not None:
            kw_cmd["voice"] = v.id
        self.run_command(format_command("lyrics.reintonate", phrase.id, **kw_cmd), ctx=ctx)

