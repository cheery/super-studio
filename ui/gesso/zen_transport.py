"""Focus / Zen Mode with Pinned Background Track/Loop Mini-Transport & `↻ Resync` Bar (`SPEC-046` / `WRK-053`)."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403

_HEAVY_RENDER_CMDS = frozenset({
    "audio.render.stem_synth",
    "audio.render.finnish_svs",
    "audio.render.acestep",
})


class GessoZenTransportMixin:
    def _init_zen_state(self) -> None:
        self.zen_mode: bool = False
        self._zen_saved_outliner: bool = True
        self._pinned_track_id: str | None = None
        self._zen_scrub_rect: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
        self._zen_scrub_drag: bool = False

    def _pinned_track(self) -> Node | None:
        """Return the explicitly pinned backing Track, or best default Track (preferring one with clips)."""
        g = self.controller.graph
        if self._pinned_track_id and self._pinned_track_id in g:
            n = g.get(self._pinned_track_id)
            if n.kind == "track":
                return n
        tracks = self._tracks()
        if not tracks:
            return None
        with_clips = next((t for t in tracks if t.payload.get("clips")), None)
        if with_clips is not None:
            return with_clips
        return self._active_track() or tracks[0]

    def _playback_track(self) -> Node | None:
        """Resolve which Track backs `play_mode == 'track'` (focal Track if editing Track, else pinned/context Track)."""
        focal = self._focal_node()
        if not self.zen_mode and self.view_mode == "editor" and focal is not None and focal.kind == "track":
            return focal
        if self._pinned_track_id:
            pt = self._pinned_track()
            if pt is not None:
                return pt
        if self.zen_mode:
            pt = self._pinned_track()
            if pt is not None:
                return pt
        if self.sc_draft_inject_enabled and self.view_mode == "editor" and focal is not None and focal.kind == "score":
            ct = self._preferred_score_context_track(focal, fallback=self._active_track())
            if ct is not None:
                return ct
        return self._active_track()

    def _pinned_track_stale_take_ids(self, track: Node | None = None) -> list[str]:
        """Return ordered stale `realization` IDs (or stale derived track) needed to resync `track`."""
        tr = track if track is not None else self._pinned_track()
        if tr is None:
            return []
        g = self.controller.graph
        out: list[str] = []
        seen: set[str] = set()
        if tr.is_derived and g.is_stale(tr.id):
            out.append(tr.id)
            seen.add(tr.id)
        try:
            flat_clips, _flat_autos = self.controller.runner.flatten_track(
                g, tr.id, lane_overrides=self._tr_derived_lane_ms
            )
        except Exception:
            flat_clips = []
        for cl in flat_clips:
            rid = str(cl.get("realization_id") or "")
            if rid and rid not in seen and rid in g and g.is_stale(rid):
                seen.add(rid)
                out.append(rid)
        return out

    def _set_zen_mode(self, action: str = "toggle") -> bool:
        act = str(action or "toggle").strip().lower()
        if act in ("on", "true", "1"):
            want = True
        elif act in ("off", "false", "0"):
            want = False
        elif act == "toggle":
            want = not self.zen_mode
        else:
            raise ValueError(f"Invalid zen mode `{action}` (expected on, off, or toggle)")

        if want == self.zen_mode:
            return self.zen_mode
        if want:
            self._zen_saved_outliner = bool(self.show_outliner)
            self.show_outliner = False
            self.zen_mode = True
            if self._pinned_track_id is None:
                pt = self._pinned_track()
                if pt is not None:
                    self._pinned_track_id = pt.id
        else:
            self.zen_mode = False
            self.show_outliner = bool(self._zen_saved_outliner)
        return self.zen_mode

    def _set_pinned_track(self, track_id: str | None) -> str | None:
        if track_id is None:
            self._pinned_track_id = None
            return None
        g = self.controller.graph
        if track_id not in g:
            raise KeyError(f"Track `{track_id}` not found")
        n = g.get(track_id)
        if n.kind != "track":
            raise TypeError(f"Expected `track` node for pin, got `{n.kind}` ({track_id})")
        self._pinned_track_id = n.id
        if self.is_playing and self.play_mode == "track":
            self._live_track_sig = None
            self._sync_audio_for_track(preserve_position=False)
        return n.id

    def _resync_pinned_track(
        self,
        *,
        track_id: str | None = None,
        async_heavy: bool = False,
    ) -> dict[str, Any]:
        """Recompute stale takes referenced by the pinned/target Track and hot-swap live backing audio."""
        g = self.controller.graph
        tr = g.get(track_id) if (track_id and track_id in g) else self._pinned_track()
        if tr is None or tr.kind != "track":
            raise ValueError("No Track available to resync.")

        # 1. Instant CPU refresh of any stale procedural phrases before updating takes
        for pnode in list(g.nodes(kind="phrase")):
            if pnode.is_derived and g.is_stale(pnode.id):
                self.controller.recompute_node(pnode.id)

        stale_ids = self._pinned_track_stale_take_ids(tr)
        refreshed_ids: list[str] = []
        queued_ids: list[str] = []

        for nid in stale_ids:
            if nid not in g:
                continue
            node = g.get(nid)
            cmd = getattr(node.origin, "command", "") if node.origin is not None else ""
            if async_heavy and cmd in _HEAVY_RENDER_CMDS:
                queued_ids.append(nid)
            else:
                self.controller.recompute_node(nid)
                refreshed_ids.append(nid)

        if queued_ids:
            self._hook_enqueue_nodes(queued_ids)

        # 2. Force-refresh live Track audio scene with click-free crossfade (preserving playhead & loop!)
        self._live_track_sig = None
        self._warm_track_sig = None
        self._warm_score_sig = None
        self._warm_melody_sig = None
        self._anchor_cache_key = None
        self._hygiene_cache_ver = -1
        hot_swapped = False
        if self.audio is not None and self.play_mode == "track":
            hot_swapped = bool(self._sync_audio_for_track(preserve_position=True))

        return {
            "track_id": tr.id,
            "refreshed_ids": refreshed_ids,
            "queued_ids": queued_ids,
            "hot_swapped": hot_swapped,
        }

    def _seek_zen_scrubber(self, screen_x: float) -> None:
        sx, _sy, sw, _sh = self._zen_scrub_rect
        if sw <= 4.0 or self.audio is None:
            return
        tr = self._pinned_track()
        if tr is None:
            return
        frac = max(0.0, min(1.0, (float(screen_x) - sx) / sw))
        total_b = max(4.0, self._tr_total_beats(tr))
        beat = frac * total_b
        spb = 60.0 / max(30.0, float(self._get_bpm()))
        frame = max(0, int(round(beat * spb * self.audio.sample_rate)))
        self.audio.seek(frame)

    def _render_zen_header_bar(self, ctx: Any, vw: float, focal: Node | None) -> None:
        """Calm slim Focus/Zen header replacing the Revolver lineage strip (`y = 50..80`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color

        sc.rounded_rect(
            12.0, 50.0, vw - 24.0, 30.0, corner_radius=6.0,
            fill=C.from_hex(0x0B1524), border_width=1.0, border_color=C.from_hex(0x1E3A5F),
        )
        sc.rounded_rect(18.0, 55.0, 86.0, 20.0, corner_radius=4.0, fill=C.from_hex(0x064E3B), border_width=1.0, border_color=C.from_hex(0x10B981))
        sc.text(24.0, 59.0, "✦ ZEN FOCUS", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x6EE7B7))

        focal_s = f"{_display_name(focal)} ({focal.kind})" if focal is not None else "Studio"
        info_s = f"{focal_s}  ·  {self._get_bpm():.0f} BPM  ·  {self._get_key()}"
        info_max_w = (self._render_pill_rect(vw)[0] - 124.0) if self.render_busy else (vw - 260.0)
        sc.text(
            114.0, 59.0,
            self._trunc(info_s, max(120.0, info_max_w), 10.5, mono=True),
            font_size=10.5, mono=True, color=C.from_hex(0xCBD5E1),
        )
        nb.button(
            "btn_toggle_zen",
            "Tab · Exit Zen",
            accent=C.from_hex(0x334155),
            rect=(vw - 122.0, 53.0, 104.0, 24.0),
        )

    def _render_zen_transport_bar(self, ctx: Any, vw: float, vh: float) -> None:
        """Sleek slim bottom Pinned Background Track / Loop Mini-Transport & `↻ Resync` Bar (`SPEC-046`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color

        by = vh - 38.0
        bar_w = max(480.0, vw - 12.0)
        sc.rounded_rect(
            6.0, by - 2.0, bar_w, 34.0, corner_radius=7.0,
            fill=C.from_hex(0x0B1524), border_width=1.2, border_color=C.from_hex(0x1E3A5F),
        )

        tr = self._pinned_track()
        is_tr_play = bool(self.is_playing and self.play_mode == "track")
        is_tr_load = bool(self._play_loading and self.play_mode == "track")

        # 1. Play / Stop pinned Track
        x = 12.0
        nb.button(
            "btn_zen_play",
            "⏳ Load" if is_tr_load else ("■ Stop" if is_tr_play else "▶ Backing"),
            accent=C.from_hex(0xF59E0B if is_tr_load else (0xEF4444 if is_tr_play else 0x16A34A)),
            rect=(x, by + 1.0, 84.0, 28.0),
        )
        x += 90.0

        # 2. Pin Track selector
        tr_opts = [(t.id, f"▤ {_display_name(t)[:15]}") for t in self._tracks()]
        if not tr_opts:
            tr_opts = [("", "No Track")]
        pin_val = tr.id if tr is not None else tr_opts[0][0]
        nb.dropdown("zen_pin_track_sel", "", tr_opts, value=pin_val, rect=(x, by + 1.0, 152.0, 28.0))
        x += 158.0

        # 3. Loop range toggle & readout (`↻ B1–B4` or `↻ Full`)
        loop_lbl = "↻ Full"
        loop_acc = 0x334155
        if self._tr_loop_range is not None:
            b0, b1 = self._tr_loop_range
            bpb = beats_per_bar(str(tr.payload.get("time_sig") or "4/4")) if tr is not None else 4.0
            bar0 = int(round(b0 / max(1.0, bpb))) + 1
            bar1 = max(bar0, int(round(b1 / max(1.0, bpb))))
            loop_lbl = f"↻ B{bar0}–B{bar1}"
            loop_acc = 0x0284C7 if self._tr_loop_enabled else 0x334155
        nb.button("btn_zen_loop", loop_lbl, accent=C.from_hex(loop_acc), rect=(x, by + 1.0, 82.0, 28.0))
        x += 88.0

        # 3b. Live Score Draft Injection toggle when editing a Score in Zen Mode (`SPEC-062` / `WRK-069`)
        focal_z = self._focal_node()
        if focal_z is not None and focal_z.kind == "score":
            dplan = self._resolve_score_draft_plan(track=tr, score=focal_z)
            dbar = f" @B{dplan['primary_bar']}" if dplan is not None else ""
            dlbl = f"⚡ Draft{dbar}" if self.sc_draft_inject_enabled else "○ Draft"
            dw = 96.0 if self.sc_draft_inject_enabled else 72.0
            nb.button(
                "btn_zen_draft",
                dlbl,
                accent=C.from_hex(0x0D9488 if self.sc_draft_inject_enabled else 0x334155),
                rect=(x, by + 1.0, dw, 28.0),
            )
            x += dw + 6.0

        # Right-aligned Resync + Exit Zen buttons
        exit_w = 56.0
        stale_ids = self._pinned_track_stale_take_ids(tr)
        n_stale = len(stale_ids)
        resync_w = 112.0 if n_stale > 0 else 88.0
        right_end = 6.0 + bar_w - 6.0
        exit_x = right_end - exit_w
        resync_x = exit_x - 6.0 - resync_w

        nb.button(
            "btn_zen_resync",
            f"↻ Resync ({n_stale})" if n_stale > 0 else "↻ Resync",
            accent=C.from_hex(0xD97706 if n_stale > 0 else 0x0284C7),
            rect=(resync_x, by + 1.0, resync_w, 28.0),
        )
        nb.button(
            "btn_zen_exit_bar",
            "Exit",
            accent=C.from_hex(0x475569),
            rect=(exit_x, by + 1.0, exit_w, 28.0),
        )

        # 4. Interactive Playhead Scrubber rail filling the middle cleanly
        scrub_w = max(80.0, resync_x - 8.0 - x)
        scrub_r = (x, by + 3.0, scrub_w, 24.0)
        self._zen_scrub_rect = scrub_r
        sc.rounded_rect(
            *scrub_r, corner_radius=5.0,
            fill=C.from_hex(0x090F1E), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        total_b = max(4.0, self._tr_total_beats(tr)) if tr is not None else 16.0
        bpb = beats_per_bar(str(tr.payload.get("time_sig") or "4/4")) if tr is not None else 4.0
        total_bars = max(1, int(round(total_b / max(1.0, bpb))))
        # Subtle bar tick marks
        step_bars = 1 if total_bars <= 16 else (2 if total_bars <= 32 else 4)
        for bi in range(step_bars, total_bars, step_bars):
            tx = x + (bi / float(total_bars)) * scrub_w
            sc.rounded_rect(tx, by + 5.0, 1.0, 20.0, fill=C.from_hex(0x1E293B))
        # Highlight active loop selection on scrubber
        if self._tr_loop_range is not None and self._tr_loop_enabled:
            lb0, lb1 = self._tr_loop_range
            lx0 = x + max(0.0, min(1.0, lb0 / total_b)) * scrub_w
            lx1 = x + max(0.0, min(1.0, lb1 / total_b)) * scrub_w
            sc.rounded_rect(
                lx0, by + 4.0, max(4.0, lx1 - lx0), 22.0, corner_radius=3.0,
                fill=C(14, 165, 233, 48), border_width=1.0, border_color=C.from_hex(0x38BDF8),
            )
        clip_cnt = len(tr.payload.get("clips") or ()) if tr is not None else 0
        clip_lbl = "1 clip" if clip_cnt == 1 else f"{clip_cnt} clips"
        scrub_txt = f"{total_bars} bars · {clip_lbl}" + (" · click/drag to scrub" if scrub_w > 220.0 else "")
        sc.text(x + 8.0, by + 9.0, self._trunc(scrub_txt, scrub_w - 16.0, 9.2, mono=True), font_size=9.2, mono=True, color=C.from_hex(0x94A3B8))
        sc.hit_region("zen_scrubber", *scrub_r, capture_drag=True, cursor="pointer")

    def _wire_zen_handlers(self, nb: Any) -> None:
        def _on_toggle_zen(ctx: Any) -> None:
            self.run_command("view.zen toggle", ctx=ctx, toast=False)

        nb.on_click("btn_toggle_zen")(_on_toggle_zen)
        nb.on_click("btn_zen_exit_bar")(_on_toggle_zen)

        @nb.on_click("btn_zen_play")
        def _on_zen_play(ctx: Any) -> None:
            if self._play_loading or (self.is_playing and self.play_mode == "track"):
                self.run_command("transport.stop", ctx=ctx, toast=False)
            else:
                self.run_command("transport.play track", ctx=ctx, toast=False)

        @nb.on_change("zen_pin_track_sel")
        def _on_zen_pin_sel(ctx: Any) -> None:
            tid = str(ctx.value("zen_pin_track_sel") or "").strip()
            if tid:
                self.run_command(format_command("view.pin_track", tid), ctx=ctx, toast=False)

        @nb.on_click("btn_zen_loop")
        def _on_zen_loop(ctx: Any) -> None:
            self.run_command("view.loop toggle", ctx=ctx, toast=False)

        @nb.on_click("btn_zen_draft")
        def _on_zen_draft(ctx: Any) -> None:
            self.run_command("view.draft_inject toggle", ctx=ctx, toast=True)

        @nb.on_click("btn_zen_resync")
        def _on_zen_resync(ctx: Any) -> None:
            tr = self._pinned_track()
            if tr is not None:
                self.run_command(format_command("track.resync", tr.id, **{"async": True}), ctx=ctx, toast=True)

    # --- Peripheral-Vision End-of-Track / Loop Countdown & Optional Final-Bar Audio Cue (`SPEC-080` / `WRK-082`) ---

    def _get_end_cue_mode(self) -> str:
        from core.transport_cue import normalize_end_cue_mode

        cur = getattr(self, "_end_cue_mode", None)
        if cur is None:
            if os.environ.get("PYTEST_CURRENT_TEST"):
                cur = "visual"
            else:
                from engine.project_io import load_ui_prefs

                cur = normalize_end_cue_mode(load_ui_prefs().get("end_cue_mode", "visual"))
            self._end_cue_mode = cur
        return str(cur)

    def _set_end_cue_mode(self, mode: str = "toggle") -> str:
        from core.transport_cue import next_end_cue_mode, normalize_end_cue_mode

        act = str(mode or "toggle").strip().lower()
        cur = self._get_end_cue_mode()
        new_mode = next_end_cue_mode(cur) if act == "toggle" else normalize_end_cue_mode(act)
        self._end_cue_mode = new_mode
        self._end_cue_last_beat_key = None
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            from engine.project_io import save_ui_prefs

            save_ui_prefs({"end_cue_mode": new_mode})
        return new_mode

    def _compute_active_end_cue(self, beat: float, *, count_in_active: bool = False) -> Any:
        from core.transport_cue import EndCueState, compute_end_cue_state

        mode = self._get_end_cue_mode()
        if not self.is_playing or mode == "off" or count_in_active:
            self._end_cue_last_beat_key = None
            return EndCueState()
        bpm = max(30.0, float(self._get_bpm()))
        if self.play_mode == "track":
            tr = self._playback_track()
            bpb = beats_per_bar(str(tr.payload.get("time_sig") or "4/4")) if tr is not None else 4.0
            if self._tr_loop_enabled and self._tr_loop_range is not None:
                lb0, lb1 = float(self._tr_loop_range[0]), float(self._tr_loop_range[1])
                return compute_end_cue_state(beat, lb1, bpb=bpb, bpm=bpm, start_beat=lb0, is_loop=True)
            end_b = 0.0
            if tr is not None:
                bar_b = max(bpb, float(tr.payload.get("length_bars", 8)) * bpb)
                # Use the musical end (core clip span without silent reverb tail) so countdown locks to real bars!
                core_end = 0.0
                for cl in tr.payload.get("clips") or ():
                    sb = float(cl.get("start_beat", 0.0) or 0.0)
                    _lead_b, core_b, _tail_b = self._clip_timing_beats(cl)
                    core_end = max(core_end, sb + core_b)
                if core_end > 1e-4:
                    end_b = max(bar_b, math.ceil((core_end - 1e-4) / bpb) * bpb)
                else:
                    end_b = bar_b
            return compute_end_cue_state(beat, end_b, bpb=bpb, bpm=bpm, start_beat=0.0, is_loop=False)
        focal = self._focal_node()
        if focal is not None and focal.kind == "phrase" and self.play_mode in ("melody", "realization"):
            bpb = beats_per_bar(self._phrase_time_sig(focal))
            end_b = float(focal.payload.get("length_bars", 4.0)) * bpb
            pr_beat = beat - (self._phrase_lead_beats(focal) if self.play_mode == "melody" else 0.0)
            return compute_end_cue_state(pr_beat, end_b, bpb=bpb, bpm=bpm, start_beat=0.0, is_loop=True)
        if focal is not None and focal.kind == "score" and self.play_mode == "score":
            bpb = beats_per_bar(self._score_time_sig(focal)) if hasattr(self, "_score_time_sig") else 4.0
            end_b = float(self._score_total_beats(focal)) if hasattr(self, "_score_total_beats") else 0.0
            return compute_end_cue_state(beat, end_b, bpb=bpb, bpm=bpm, start_beat=0.0, is_loop=True)
        return EndCueState()

    def _maybe_trigger_end_cue_audio(self, state: Any) -> None:
        if not state.active or not state.is_final_bar or self._get_end_cue_mode() != "audio" or self.audio is None:
            if not getattr(state, "active", False) or not getattr(state, "is_final_bar", False):
                self._end_cue_last_beat_key = None
            return
        bkey = (int(state.bars_left), int(state.beat_in_bar), bool(state.is_loop))
        if getattr(self, "_end_cue_last_beat_key", None) == bkey:
            return
        self._end_cue_last_beat_key = bkey
        # Soft wooden rimstick-like cue on each beat of the final bar (subtle accent on beat 1 & final beat)
        is_accent = state.beat_in_bar in (1, state.total_beats_in_bar)
        pitch = 81.0 if state.beat_in_bar == state.total_beats_in_bar else (79.0 if state.beat_in_bar == 1 else 76.0)
        vel = 0.34 if is_accent else 0.24
        try:
            self.audio.audition_note(pitch, velocity=vel, duration_sec=0.045)
        except Exception:
            pass

    def _build_end_cue_overlay(self, meters: Mapping[str, Any] | None = None) -> Any:
        """Build elevated `z_layer=6` peripheral-vision End-of-Track / Loop countdown overlay (`BUG-092`)."""
        ov = self.gesso.ScreenCanvas()
        if not self.is_playing:
            self._end_cue_last_beat_key = None
            return ov
        m = dict(meters) if meters is not None else (self.audio.poll_meters() if self.audio else {})
        pos_sec = float(m.get("position_sec", 0.0))
        bpm = max(30.0, float(self._get_bpm()))
        tm_live = getattr(self, "_live_track_tempo_map", None) if self.play_mode == "track" else None
        beat = tm_live.sec_to_beat(pos_sec) if (tm_live is not None and not tm_live.is_constant) else (pos_sec * bpm / 60.0)
        focal = self._focal_node()
        in_ci = False
        if focal is not None and focal.kind == "phrase" and self.play_mode in ("melody", "realization"):
            if self._midi_session is not None and self._midi_session.phrase_id == focal.id:
                in_ci, _clk, _pb = self._midi_rec_turnaround_state(beat)
        state = self._compute_active_end_cue(beat, count_in_active=in_ci)
        self._maybe_trigger_end_cue_audio(state)
        if state.active:
            vw, _vh = self._logical_viewport()
            self._draw_end_cue_overlay(ov, vw, state)
        return ov

    def _draw_end_cue_overlay(self, ov: Any, vw: float, state: Any) -> None:
        if not state.active:
            return
        C = self.gesso.Color
        is_final = bool(state.is_final_bar)
        accent_hex = 0xF43F5E if is_final else 0xF59E0B
        accent_rgba = C(244, 63, 94, 232) if is_final else C(245, 158, 11, 205)
        glow_rgba = C(244, 63, 94, 88) if is_final else C(245, 158, 11, 56)

        # Full-width top-edge peripheral-vision warning bar (catches the eye while looking at the keyboard!)
        strip_h = 7.0 if is_final else 5.0
        ov.rounded_rect(0.0, 44.0, vw, strip_h, fill=accent_rgba)
        ov.rounded_rect(0.0, 44.0 + strip_h, vw, 10.0 if is_final else 6.0, fill=glow_rgba)

        # Centered high-contrast countdown HUD pill with meter-accurate beat boxes
        n_boxes = max(1, min(8, int(state.total_beats_in_bar)))
        box_w = 24.0
        box_gap = 5.0
        boxes_w = n_boxes * box_w + max(0, n_boxes - 1) * box_gap
        pw = max(296.0, 184.0 + boxes_w)
        ph = 40.0
        px = max(12.0, (vw - pw) * 0.5)
        py = 56.0
        ov.rounded_rect(
            px, py, pw, ph, corner_radius=9.0,
            fill=C(15, 23, 42, 242),
            border_width=2.0,
            border_color=C.from_hex(accent_hex),
        )
        prefix = "↻" if state.is_loop else ("●" if is_final else "▶")
        ov.text(
            px + 12.0, py + 11.0, f"{prefix} {state.headline}",
            font_size=11.5, bold=True, mono=True,
            color=C.from_hex(0xFECDD3 if is_final else 0xFDE68A),
        )
        bx0 = px + pw - boxes_w - 12.0
        for k in range(1, n_boxes + 1):
            bx = bx0 + (k - 1) * (box_w + box_gap)
            is_cur = k == state.beat_in_bar
            is_past = k < state.beat_in_bar
            if is_cur:
                b_fill = 0xF43F5E if is_final else 0xF59E0B
                t_col = 0x0F172A
            elif is_past:
                b_fill = 0x334155
                t_col = 0x94A3B8
            else:
                b_fill = 0x1E293B
                t_col = 0xE2E8F0
            ov.rounded_rect(bx, py + 7.0, box_w, 22.0, corner_radius=5.0, fill=C.from_hex(b_fill))
            ov.text(bx + 8.0, py + 11.0, str(k), font_size=11.2, bold=True, mono=True, color=C.from_hex(t_col))
        # Bottom depletion rail inside pill
        rail_w = max(4.0, (pw - 24.0) * max(0.0, min(1.0, 1.0 - float(state.progress_frac))))
        ov.rounded_rect(px + 12.0, py + ph - 5.0, pw - 24.0, 3.0, corner_radius=1.5, fill=C.from_hex(0x1E293B))
        ov.rounded_rect(px + 12.0, py + ph - 5.0, rail_w, 3.0, corner_radius=1.5, fill=C.from_hex(accent_hex))

    # --- Live Playhead Auto-Scroll & Transport Overlay ---

    def _follow_playhead_scroll(self, meters: Mapping[str, Any] | None = None) -> bool:
        """Auto-scroll Piano Roll / Step / Track / Score smoothly after the playhead (80% -> 15% page turn).

        During the MIDI Record 4-beat metronome count-in turnaround, proactively scrolls back to Bar 1
        so the musician sees Beat 1 ready before the next sweep starts. Never fights active mouse drags.
        Returns `True` when scroll state changed and a UI frame redraw should be pushed.
        """
        if not self.is_playing or self.view_mode != "editor":
            return False
        focal = self._focal_node()
        if focal is None:
            return False
        m = dict(meters) if meters is not None else (self.audio.poll_meters() if self.audio else {})
        pos_sec = float(m.get("position_sec", 0.0))
        bpm = max(30.0, float(self._get_bpm()))
        tm_live = getattr(self, "_live_track_tempo_map", None) if self.play_mode == "track" else None
        beat = tm_live.sec_to_beat(pos_sec) if (tm_live is not None and not tm_live.is_constant) else (pos_sec * bpm / 60.0)

        if focal.kind == "phrase" and self.play_mode in ("melody", "realization"):
            in_ci, _clk, _phr_b = self._midi_rec_turnaround_state(beat)
            if self.phrase_view_mode == "steps":
                # Do not yank `step_bar_idx` away while the user is actively editing or paging bars (`BUG-084`)
                if getattr(self, "_step_hscroll_drag", False) or (time.monotonic() - float(getattr(self, "_step_manual_nav_at", 0.0))) < 3.0:
                    return False
                ts = self._phrase_time_sig(focal)
                bpb = max(0.25, beats_per_bar(ts))
                max_bars = max(1, int(math.ceil(float(focal.payload.get("length_bars", 4.0)))))
                target_bar = 0 if in_ci else max(0, min(max_bars - 1, int(beat // bpb)))
                if target_bar != self.step_bar_idx:
                    self.step_bar_idx = target_bar
                    return True
                return False
            if self.phrase_view_mode == "piano":
                if self._pr_hscroll_drag or self._pr_drag is not None or self._pr_marquee is not None:
                    return False
                min_b = self._pr_min_beat()
                max_b = self._pr_max_left_beat()
                if max_b <= min_b + 1e-4:
                    return False
                vis_b = self._pr_visible_beats()
                if vis_b <= 1.0:
                    return False
                old_l = self.pr_left_beat
                if in_ci:
                    self._set_pr_left_beat(min_b)
                else:
                    pr_beat = beat - (self._phrase_lead_beats(focal) if self.play_mode == "melody" else 0.0)
                    if pr_beat > self.pr_left_beat + vis_b * 0.80 or pr_beat < self.pr_left_beat:
                        self._set_pr_left_beat(pr_beat - vis_b * 0.15)
                return abs(self.pr_left_beat - old_l) > 1e-3
        elif focal.kind == "track" and self.play_mode == "track":
            if self._tr_hscroll_drag or self._tr_drag is not None:
                return False
            vis_b = self._tr_visible_beats(focal)
            max_l = max(0.0, self._tr_total_beats(focal) - vis_b)
            if max_l <= 1e-4 or vis_b <= 1.0:
                return False
            old_l = self.tr_left_beat
            if beat > self.tr_left_beat + vis_b * 0.80 or beat < self.tr_left_beat:
                self._set_tr_left_beat(beat - vis_b * 0.15, focal)
            return abs(self.tr_left_beat - old_l) > 1e-3
        elif focal.kind == "score" and (
            self.play_mode == "score"
            or (self.play_mode == "track" and self._active_score_draft_plan() is not None)
        ):
            sc_beat = beat
            if self.play_mode == "track":
                dplan = self._active_score_draft_plan()
                if dplan is None:
                    return False
                sc_beat = beat - float(dplan["primary_beat"])
                tot_sc = self._score_total_beats(focal) if hasattr(self, "_score_total_beats") else 16.0
                if sc_beat < 0.0 or sc_beat > tot_sc:
                    return False
            vis_b = max(40.0, float(self._sc_shared_measure_w)) / max(10.0, float(self.sc_px_per_beat))
            max_l = max(0.0, self._score_total_beats(focal) - vis_b) if hasattr(self, "_score_total_beats") else 0.0
            if max_l <= 1e-4 or vis_b <= 1.0:
                return False
            old_l = self.sc_left_beat
            if sc_beat > self.sc_left_beat + vis_b * 0.80 or sc_beat < self.sc_left_beat:
                self._set_sc_left_beat(sc_beat - vis_b * 0.15)
            return abs(self.sc_left_beat - old_l) > 1e-3
        return False

    def _build_transport_overlay(self, meters: Mapping[str, Any] | None = None) -> Any:
        ov = self.gesso.ScreenCanvas()
        m = dict(meters) if meters is not None else (self.audio.poll_meters() if self.audio else {})
        peak = max(0.0, min(1.0, float(m.get("master_peak", 0.0))))
        aud_pair = m.get("audition_peak") or (0.0, 0.0)
        aud_lv = max(float(aud_pair[0]), float(aud_pair[1])) if isinstance(aud_pair, (list, tuple)) and len(aud_pair) >= 2 else 0.0
        if not self.is_playing and peak <= 0.005 and aud_lv <= 0.005:
            return ov
        pos_sec = float(m.get("position_sec", 0.0))
        bpm = self._get_bpm()
        tm_live = getattr(self, "_live_track_tempo_map", None) if self.play_mode == "track" else None
        beat = tm_live.sec_to_beat(pos_sec) if (tm_live is not None and not tm_live.is_constant) else (pos_sec * bpm / 60.0)

        # BUG-026 + BUG-057 fix: scope vertical cyan playhead strictly to the active editor AND matching `play_mode`!
        focal = self._focal_node()
        in_ci_any = False
        if self.is_playing and self._is_board_view_active() and self.play_mode in ("melody", "realization") and self._lab_board_out is not None:
            bout = self._lab_board_out
            hx = bout.grid_x + (beat - bout.left_beat) * bout.px_per_beat
            if bout.grid_x <= hx <= bout.grid_x + bout.grid_w:
                ov.rounded_rect(
                    hx - 1.5,
                    bout.grid_y,
                    3.0,
                    bout.grid_h,
                    fill=self.gesso.Color.from_hex(0x22D3EE),
                )
        elif self.view_mode == "editor" and focal is not None:
            if self.is_playing and focal.kind == "phrase" and self.play_mode in ("melody", "realization"):
                if self.phrase_view_mode == "steps":
                    gx, gy, gw, gh = self._step_grid_rect
                    ts = self._phrase_time_sig(focal)
                    bpb = beats_per_bar(ts)
                    n_steps = steps_per_bar(ts)
                    cur_bar = int(beat // max(0.25, bpb))
                    if cur_bar == self.step_bar_idx and gw > 16.0:
                        step_idx = int((beat - cur_bar * bpb) / 0.25)
                        if 0 <= step_idx < n_steps:
                            cw_step = gw / float(n_steps)
                            ov.rounded_rect(
                                gx + step_idx * cw_step + 1.0,
                                gy,
                                max(4.0, cw_step - 2.0),
                                gh,
                                corner_radius=4.0,
                                fill=self.gesso.Color(34, 211, 238, 42),
                                border_width=1.5,
                                border_color=self.gesso.Color.from_hex(0x22D3EE),
                            )
                elif self.phrase_view_mode == "score" and self._phrase_score_out is not None:
                    px, py, pw, ph = self._pr_rect
                    sout = self._phrase_score_out
                    hx = sout.beat_to_x(beat)
                    if sout.measure_x0 <= hx <= sout.measure_x0 + sout.measure_w:
                        ov.rounded_rect(
                            hx - 1.5,
                            py + PR_HEADER_H,
                            3.0,
                            max(40.0, ph - PR_HEADER_H - PR_HSCROLL_H - 18.0),
                            fill=self.gesso.Color.from_hex(0x22D3EE),
                        )
                elif self.phrase_view_mode == "draw":
                    gx, gy, gw, gh = self._gd_canvas_rect
                    b0, b1 = self._gd_view_beats
                    if b1 > b0 + 1e-6 and gw > 16.0:
                        hx = gx + ((beat - b0) / (b1 - b0)) * gw
                        if gx <= hx <= gx + gw:
                            ov.rounded_rect(
                                hx - 1.5,
                                gy + 2.0,
                                3.0,
                                max(20.0, gh - 4.0),
                                fill=self.gesso.Color.from_hex(0x22D3EE),
                            )
                else:
                    px, py, pw, ph = self._pr_rect
                    grid_x = px + KEY_RAIL_W
                    grid_w = max(40.0, pw - KEY_RAIL_W - PR_VSCROLL_W)
                    is_rec_this = self._midi_session is not None and self._midi_session.phrase_id == focal.id
                    in_ci, ci_click, _phr_b = self._midi_rec_turnaround_state(beat) if is_rec_this else (False, 0, beat)
                    if in_ci:
                        in_ci_any = True
                        # Subtle amber Beat-1 ready line + prominent 1-2-3-4 Metronome Count-In Banner!
                        ready_x = grid_x + (0.0 - self.pr_left_beat) * self.pr_px_per_beat
                        if grid_x <= ready_x <= grid_x + grid_w:
                            ov.rounded_rect(
                                ready_x - 1.5,
                                py + PR_HEADER_H + PR_RULER_H,
                                3.0,
                                self._pr_grid_h(),
                                fill=self.gesso.Color.from_hex(0xF59E0B),
                            )
                        n_ci = max(1, int(getattr(self, "_midi_rec_count_in_beats", 4)))
                        bw = 236.0
                        bh = 34.0
                        bx = grid_x + max(10.0, (grid_w - bw) * 0.5)
                        by = py + PR_HEADER_H + PR_RULER_H + 10.0
                        ov.rounded_rect(
                            bx, by, bw, bh, corner_radius=8.0,
                            fill=self.gesso.Color(15, 23, 42, 238),
                            border_width=1.6,
                            border_color=self.gesso.Color.from_hex(0xF43F5E if ci_click == 1 else 0xF59E0B),
                        )
                        ov.text(
                            bx + 12.0, by + 10.0, "● COUNT-IN",
                            font_size=11.0, bold=True, mono=True,
                            color=self.gesso.Color.from_hex(0xFDE68A),
                        )
                        for k in range(1, n_ci + 1):
                            cx = bx + 104.0 + (k - 1) * 30.0
                            active = k == ci_click
                            pill_col = 0xF43F5E if (active and k == 1) else (0xF59E0B if active else 0x1E293B)
                            txt_col = 0x0F172A if active else 0x64748B
                            ov.rounded_rect(cx, by + 6.0, 24.0, 22.0, corner_radius=5.0, fill=self.gesso.Color.from_hex(pill_col))
                            ov.text(cx + 8.0, by + 10.0, str(k), font_size=11.5, bold=True, mono=True, color=self.gesso.Color.from_hex(txt_col))
                    else:
                        pr_beat = beat - (self._phrase_lead_beats(focal) if self.play_mode == "melody" else 0.0)
                        hx = grid_x + (pr_beat - self.pr_left_beat) * self.pr_px_per_beat
                        if grid_x <= hx <= grid_x + grid_w:
                            ov.rounded_rect(
                                hx - 1.5,
                                py + PR_HEADER_H + PR_RULER_H,
                                3.0,
                                self._pr_grid_h(),
                                fill=self.gesso.Color.from_hex(0xF43F5E if is_rec_this else 0x22D3EE),
                            )
            elif self.is_playing and focal.kind == "score" and (
                self.play_mode == "score"
                or (self.play_mode == "track" and self._active_score_draft_plan() is not None)
            ):
                sx, sy, sw, sh = self._sc_rect
                mx0 = self._sc_shared_measure_x0
                mw = self._sc_shared_measure_w
                sc_beat = beat
                in_preroll = False
                in_span = True
                if self.play_mode == "track":
                    dplan = self._active_score_draft_plan()
                    if dplan is not None:
                        sc_beat = beat - float(dplan["primary_beat"])
                        tot_sc = self._score_total_beats(focal) if hasattr(self, "_score_total_beats") else 16.0
                        if sc_beat < 0.0:
                            in_preroll = True
                            in_span = False
                        elif sc_beat > tot_sc:
                            in_span = False
                if in_preroll:
                    rem_b = max(0.1, -sc_beat)
                    px_pr = max(sx + 10.0, mx0 + 8.0)
                    py_pr = sy + 26.0
                    ov.rounded_rect(
                        px_pr, py_pr, 134.0, 22.0, corner_radius=5.0,
                        fill=self.gesso.Color(15, 23, 42, 238),
                        border_width=1.2,
                        border_color=self.gesso.Color.from_hex(0xF59E0B),
                    )
                    ov.text(
                        px_pr + 8.0, py_pr + 5.0,
                        f"PRE-ROLL -{rem_b:.1f}b",
                        font_size=9.8, mono=True, bold=True,
                        color=self.gesso.Color.from_hex(0xFDE68A),
                    )
                elif in_span:
                    hx = mx0 + (sc_beat - self.sc_left_beat) * self.sc_px_per_beat
                    if mx0 <= hx <= mx0 + mw:
                        ov.rounded_rect(
                            hx - 1.5,
                            sy + 2.0,
                            3.0,
                            max(40.0, sh - SC_HSCROLL_H - 4.0),
                            fill=self.gesso.Color.from_hex(0x22D3EE),
                        )
            elif self.is_playing and focal.kind == "track" and self.play_mode == "track":
                tx, ty, tw, th = self._tr_rect
                if self.track_view_mode == "sheet":
                    grid_x = float(getattr(self, "_tr_sheet_measure_x0", tx + 196.0))
                    grid_w = max(40.0, float(getattr(self, "_tr_sheet_measure_w", tw - 204.0)))
                    top_pad = 38.0
                else:
                    left_pad = 224.0 if self.track_view_mode == "roll" else TR_LANE_W
                    top_pad = 26.0 if self.track_view_mode == "roll" else TR_HEADER_H
                    grid_x = tx + left_pad
                    grid_w = max(40.0, tw - left_pad)
                hx = grid_x + (beat - self.tr_left_beat) * self.tr_px_per_beat
                if grid_x <= hx <= grid_x + grid_w:
                    ov.rounded_rect(
                        hx - 1.5,
                        ty + top_pad,
                        3.0,
                        max(40.0, th - top_pad - TR_HSCROLL_H),
                        fill=self.gesso.Color.from_hex(0x22D3EE),
                    )
            elif focal.kind in ("mix_board", "mix_channel", "fx_chain"):
                ch_peaks = m.get("channel_peaks") or {}
                aud_send_lv: dict[str, float] = {}
                if aud_lv > 0.005:
                    pv_spec = self._build_preview_fx_spec()
                    if pv_spec is not None and pv_spec.get("sends"):
                        pv_muted = bool(pv_spec.get("mute", False))
                        pv_gain = 10.0 ** (float(pv_spec.get("gain_db", 0.0)) / 20.0)
                        for sd in pv_spec["sends"]:
                            if bool(sd.get("mute", False)) or (pv_muted and not bool(sd.get("pre_fader", False))):
                                continue
                            tk = str(sd.get("channel_key") or sd.get("target_id") or "").strip()
                            if not tk or tk.lower() == "preview":
                                continue
                            s_lvl = max(0.0, min(2.0, float(sd.get("level", 0.0))))
                            t_gain = 10.0 ** (float(sd.get("gain_db", 0.0)) / 20.0)
                            est = aud_lv * s_lvl * t_gain * (1.0 if bool(sd.get("pre_fader", False)) else pv_gain)
                            aud_send_lv[tk] = max(aud_send_lv.get(tk, 0.0), est)
                for ch_key, (mx, my, mw, mh) in self._mixer_meter_rects.items():
                    if ch_key == "__master__":
                        lv = max(peak, aud_lv)
                    elif ch_key.strip().lower() == "preview":
                        pair = ch_peaks.get(ch_key) or ch_peaks.get("preview")
                        ch_lv = max(float(pair[0]), float(pair[1])) if isinstance(pair, (list, tuple)) and len(pair) >= 2 else 0.0
                        lv = max(ch_lv, aud_lv)
                    else:
                        pair = ch_peaks.get(ch_key)
                        ch_lv = max(float(pair[0]), float(pair[1])) if isinstance(pair, (list, tuple)) and len(pair) >= 2 else 0.0
                        lv = max(ch_lv, aud_send_lv.get(ch_key, 0.0))
                    lv = max(0.0, min(1.0, lv))
                    if lv > 0.002:
                        # Perceptual dBFS meter curve (-54..0 dBFS) so quiet Send returns (-35..-20 dB) read clearly (`BUG-095`)
                        db_lv = 20.0 * math.log10(lv)
                        disp_lv = max(0.0, min(1.0, (db_lv + 54.0) / 54.0))
                        if disp_lv > 0.01:
                            fh = max(2.0, (mh - 2.0) * disp_lv)
                            bar_col = 0xEF4444 if lv > 0.90 else (0xF59E0B if lv > 0.63 else (0x2DD4BF if ch_key.strip().lower() == "preview" else 0x22C55E))
                            ov.rounded_rect(
                                mx + 1.0, my + mh - 1.0 - fh, max(2.0, mw - 2.0), fh, corner_radius=2.0,
                                fill=self.gesso.Color.from_hex(bar_col),
                            )
                self._draw_mixer_scope_overlay(ov, m)

        # Zen Mode Pinned Track Scrubber playhead (`SPEC-046`)
        if self.is_playing and self.zen_mode and self.play_mode == "track" and self._zen_scrub_rect[2] > 10.0:
            zx, zy, zw, zh = self._zen_scrub_rect
            ptr = self._pinned_track()
            tot_b = max(4.0, self._tr_total_beats(ptr)) if ptr is not None else 16.0
            frac = max(0.0, min(1.0, beat / tot_b))
            hx = zx + frac * zw
            ov.rounded_rect(hx - 1.5, zy + 2.0, 3.0, zh - 4.0, fill=self.gesso.Color.from_hex(0x22D3EE))

        vw, _vh = self._logical_viewport()
        meter_x = min(vw - 296.0, 816.0)
        ov.rounded_rect(
            meter_x, 15.0, 74.0, 14.0, corner_radius=4.0,
            fill=self.gesso.Color.from_hex(0x0F172A),
            border_width=1.0,
            border_color=self.gesso.Color.from_hex(0x334155),
        )
        top_lv = max(peak, aud_lv)
        fill_w = max(2.0, 70.0 * top_lv)
        ov.rounded_rect(
            meter_x + 2.0, 17.0, fill_w, 10.0, corner_radius=3.0,
            fill=self.gesso.Color.from_hex(0xEF4444 if top_lv > 0.92 else 0x22C55E),
        )
        return ov

    def _apply_track_start_loop(self, start_frame: int) -> int:
        """Apply active Track loop bounds to native C audio and return the safe start frame (`BUG-087`, `WRK-111`)."""
        loop_f0, loop_f1 = self._compute_track_loop_frames(self._tr_loop_max_frames)
        if self.audio is not None:
            self.audio.set_loop(loop_f0, loop_f1)
        sf = max(0, int(start_frame))
        if self._tr_loop_enabled and self._tr_loop_range is not None:
            return sf if (sf > 0 and loop_f0 <= sf < loop_f1) else loop_f0
        return sf if (0 < sf < loop_f1) else 0

    def _start_melody_playback_worker(self, req_seq: int, target_sf: int = 0) -> None:
        """Prepare WASM/Sampler/Preview-FX Phrase playback off the UI thread so Play shows `⏳ Loading` and never freezes (`BUG-082`, `WRK-126`)."""
        try:
            if req_seq != self._play_req_seq:
                return
            sf = max(0, int(target_sf))
            self._sync_audio_for_melody(start_frame_override=sf if sf > 0 else None)
            with self.controller._lock:
                if req_seq != self._play_req_seq:
                    return
                if self.audio is not None:
                    self.audio.set_transport_gates(mix_enabled=True, notes_enabled=True)
                    self.audio.advancing = True
                    self.audio.seek(sf)
                    self.audio.playing = True
                self._play_loading = False
                self.is_playing = True
                self.status_message = "Playing"
                self.notebook.shell_policy = self._policy_for_view(self.view_mode)
                self.notebook.push_overlay("live_transport", self._build_transport_overlay().commands)
                self.notebook.push_update()
        except Exception as exc:
            print(f"[super-studio] Melody playback failed: {exc}", file=sys.stderr, flush=True)
            with self.controller._lock:
                if req_seq == self._play_req_seq:
                    self._play_loading = False
                    self.is_playing = False
                    self.status_message = f"Play error: {str(exc)[:32]}"
                    self.notebook.push_toast(f"Playback failed: {exc}")
                    self.notebook.push_update()

    def _begin_melody_playback(self, req_seq: int, sf: int, *, is_count_in: bool = False) -> bool:
        """Fast-path `< 1 ms` warm Phrase replay, async desktop worker (`BUG-082`), or sync headless/count-in fallback (`WRK-126`)."""
        self._warm_track_sig = None
        self._warm_score_sig = None
        if is_count_in or self.audio is None:
            self._warm_melody_sig = None
            return False
        target_sf = max(0, int(sf))
        msig = self._active_melody_live_sig()
        if msig is not None and getattr(self, "_warm_melody_sig", None) == msig:
            pv = self._preview_mixer_channel()
            if pv is not None:
                self.audio.set_channel_gain_db("preview", float(self._channel_gain_db(pv)))
                self.audio.set_channel_pan("preview", float(self._channel_pan(pv)))
                self.audio.set_channel_mute("preview", bool(pv.payload.get("mute", False)))
                bd = self._active_mix_board()
                if bd is not None:
                    self.audio.set_master_gain_db(float(self._channel_gain_db(bd)))
            self.audio.set_transport_gates(mix_enabled=True, notes_enabled=True)
            self.audio.advancing = True
            self.audio.seek(target_sf)
            self.audio.playing = True
            self._live_melody_sig = msig
            self.is_playing = True
            self._sync_shell_policy()
            self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())
            return True
        if self._meter_thread is not None and (
            self._active_wasm_voice() is not None
            or self._active_sampler_voice() is not None
            or self._preview_mixer_channel() is not None
        ):
            self._play_loading = True
            self.is_playing = False
            self.status_message = "Loading..."
            self._sync_shell_policy()
            threading.Thread(
                target=self._start_melody_playback_worker,
                args=(req_seq, target_sf),
                name="super-studio-melody-play-prep",
                daemon=True,
            ).start()
            return True
        return False

    # --- Track Loop Ruler: Wheel Scroll, Edge Auto-Scroll, Resize Handles & Shift-Extend (`BUG-123`) ---

    def _tr_ruler_grid_w(self, track: Node | None = None) -> float:
        _tx, _ty, tw, _th = self._tr_rect
        vscroll_w = TR_VSCROLL_W if self._tr_max_scroll_y(track) > 1e-6 else 0.0
        return max(40.0, tw - TR_LANE_W - vscroll_w)

    def _update_track_ruler_loop_from_drag(self, ctx: Any = None, *, render: bool = True) -> bool:
        tr = self._active_track()
        rd = self._tr_ruler_drag
        if tr is None or rd is None:
            return False
        px_per_b = max(10.0, self.tr_px_per_beat)
        total_b = self._tr_total_beats(tr)
        lx = float(rd.get("last_lx", rd.get("anchor_lx", 0.0)))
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
            if render and ctx is not None:
                self._render_studio(ctx)
            return True
        return False

    def _step_track_ruler_auto_scroll(self, ctx: Any = None, *, force: bool = False) -> bool:
        """Continuously auto-scroll Track timeline horizontally when dragging near/past ruler edges (`BUG-123`)."""
        tr = self._active_track()
        rd = self._tr_ruler_drag
        if tr is None or rd is None:
            return False
        grid_w = self._tr_ruler_grid_w(tr)
        edge_px = min(44.0, max(18.0, grid_w * 0.14))
        lx = float(rd.get("last_lx", rd.get("anchor_lx", 0.0)))
        near_right = lx > (grid_w - edge_px)
        near_left = lx < edge_px
        if not (near_right or near_left):
            return False
        if not rd.get("moved") and 0.0 <= lx <= grid_w and abs(lx - float(rd.get("anchor_lx", lx))) < 6.0:
            return False
        now = time.monotonic()
        if not force and (now - float(rd.get("last_scroll_t", 0.0))) < 0.028:
            return False
        vis_b = max(1.0, self._tr_visible_beats(tr))
        old_l = self.tr_left_beat
        if near_right:
            overshoot = lx - (grid_w - edge_px)
            ratio = max(0.15, min(3.0, overshoot / max(8.0, edge_px)))
            step_b = max(0.35, min(6.0, vis_b * 0.045 * ratio))
            self._set_tr_left_beat(old_l + step_b, tr)
        else:
            overshoot = edge_px - lx
            ratio = max(0.15, min(3.0, overshoot / max(8.0, edge_px)))
            step_b = max(0.35, min(6.0, vis_b * 0.045 * ratio))
            self._set_tr_left_beat(old_l - step_b, tr)
        if abs(self.tr_left_beat - old_l) <= 1e-4:
            return False
        rd["moved"] = True
        rd["last_scroll_t"] = now
        self._update_track_ruler_loop_from_drag(ctx, render=(ctx is not None))
        return True

    def _handle_track_ruler_pointer_down(
        self, ctx: Any, lx: float, _ly: float, btn: str, *, shift_held: bool = False
    ) -> None:
        """Click/drag/right-click on the Track Timeline Ruler (`WRK-047`, `WRK-049`, `BUG-123`):
        - Left-drag on empty ruler: set Loop Selection range `[start_beat, end_beat)` (bar-snapped, Shift = 1-beat)
        - Left-drag on cyan `[` / `]` loop bracket handle (`±10 px`): resize start or end of existing loop
        - Shift+Click on ruler with existing loop: extend/adjust loop boundary straight to clicked position
        - Left-click on Marker pill: open inline Marker Editor
        - Left-click on empty ruler (no drag): seek playhead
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
                from core.kinds import snap_beat_to_track_bar

                base_ts_r = str(tr.payload.get("time_sig") or "4/4")
                mcs_r = list(tr.payload.get("meter_changes") or ())
                snap_b = snap_beat_to_track_bar(beat, base_ts_r, mcs_r)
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
            if self._tr_loop_range is not None:
                lb0, lb1 = float(self._tr_loop_range[0]), float(self._tr_loop_range[1])
                lx0 = (lb0 - self.tr_left_beat) * px_per_b
                lx1 = (lb1 - self.tr_left_beat) * px_per_b
                hit_l = abs(lx - lx0) <= 10.0
                hit_r = abs(lx - lx1) <= 10.0
                if hit_l and (not hit_r or abs(lx - lx0) <= abs(lx - lx1)):
                    self._tr_ruler_drag = {
                        "anchor_lx": lx,
                        "last_lx": lx,
                        "anchor_beat": lb1,
                        "moved": True,
                        "shift": shift_held,
                        "mode": "resize_start",
                        "last_scroll_t": 0.0,
                    }
                    return
                if hit_r:
                    self._tr_ruler_drag = {
                        "anchor_lx": lx,
                        "last_lx": lx,
                        "anchor_beat": lb0,
                        "moved": True,
                        "shift": shift_held,
                        "mode": "resize_end",
                        "last_scroll_t": 0.0,
                    }
                    return
                if shift_held:
                    # Scroll + Shift+Click extends/adjusts existing loop without needing a long drag!
                    anc = lb0 if abs(beat - lb1) <= abs(beat - lb0) else lb1
                    self._tr_ruler_drag = {
                        "anchor_lx": lx,
                        "last_lx": lx,
                        "anchor_beat": anc,
                        "moved": True,
                        "shift": False,
                        "mode": "extend",
                        "last_scroll_t": 0.0,
                    }
                    self._update_track_ruler_loop_from_drag(ctx, render=True)
                    return
            self._tr_ruler_drag = {
                "anchor_lx": lx,
                "last_lx": lx,
                "anchor_beat": beat,
                "moved": False,
                "shift": shift_held,
                "mode": "new",
                "last_scroll_t": 0.0,
            }

    def _handle_track_ruler_pointer_move(self, ctx: Any, lx: float) -> None:
        rd = self._tr_ruler_drag
        if self._active_track() is None or rd is None:
            return
        rd["last_lx"] = lx
        if not rd.get("moved") and abs(lx - float(rd["anchor_lx"])) < 6.0:
            return
        rd["moved"] = True
        self._step_track_ruler_auto_scroll(ctx, force=False)
        self._update_track_ruler_loop_from_drag(ctx, render=True)

    def _handle_track_wheel(self, ctx: Any, rid: str, dx: float, dy: float, ev: dict[str, Any]) -> bool:
        """Unified Track wheel handler supporting `track_ruler`, `track_hscroll`, `track_timeline`, `track_chord_lane` (`BUG-123`)."""
        is_ruler_drag = self._tr_ruler_drag is not None
        if rid not in ("track_ruler", "track_hscroll", "track_timeline", "track_chord_lane"):
            if not is_ruler_drag:
                return False
            rid = "track_ruler"
        mods = ev.get("modifiers") or {}
        if rid in ("track_ruler", "track_hscroll"):
            if mods.get("ctrl") and rid == "track_ruler":
                self.tr_px_per_beat = max(TR_ZOOM_MIN, min(TR_ZOOM_MAX, round(self.tr_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                self._set_tr_left_beat(self.tr_left_beat)
            else:
                delta_h = -dx if abs(dx) > 1e-6 else -dy
                self._set_tr_left_beat(self.tr_left_beat + delta_h * 2.0)
        else:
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
        if self._tr_ruler_drag is not None:
            loc = ev.get("local")
            if rid == "track_ruler" and isinstance(loc, list) and len(loc) >= 1:
                self._tr_ruler_drag["last_lx"] = float(loc[0])
            self._tr_ruler_drag["moved"] = True
            self._update_track_ruler_loop_from_drag(ctx, render=False)
        return True

    # --- 30 Hz Live Meter, Debounce & External-Sync Background Loop ---

    def _meter_push_loop(self) -> None:
        tick = 0
        idle_meter_active = False
        end_cue_visible = False
        while not self._stop_meter_ev.is_set():
            tick += 1
            if self.audio is not None:
                if self.is_playing:
                    meters = self.audio.poll_meters()
                    if self._follow_playhead_scroll(meters):
                        self._push_notebook_update()
                    self.notebook.push_overlay("live_transport", self._build_transport_overlay(meters))
                    ec_ov = self._build_end_cue_overlay(meters)
                    if ec_ov.commands:
                        self.notebook.push_overlay("live_end_cue", ec_ov, z_layer=6)
                        end_cue_visible = True
                    elif end_cue_visible:
                        self.notebook.push_overlay("live_end_cue", [], z_layer=6)
                        end_cue_visible = False
                    idle_meter_active = False
                else:
                    if end_cue_visible:
                        self.notebook.push_overlay("live_end_cue", [], z_layer=6)
                        end_cue_visible = False
                    meters = self.audio.poll_meters()
                    aud_p = meters.get("audition_peak") or (0.0, 0.0)
                    aud_lv = max(float(aud_p[0]), float(aud_p[1])) if isinstance(aud_p, (list, tuple)) and len(aud_p) >= 2 else 0.0
                    m_pk = float(meters.get("master_peak", 0.0))
                    if m_pk > 0.005 or aud_lv > 0.005:
                        self.notebook.push_overlay("live_transport", self._build_transport_overlay(meters))
                        idle_meter_active = True
                    elif idle_meter_active:
                        self.notebook.push_overlay("live_transport", [])
                        idle_meter_active = False
            if self.render_busy and (tick % 3 == 0):
                try:
                    self.notebook.push_overlay("live_render", self._build_render_overlay(), z_layer=5)
                    if self.show_export_modal and self._export_busy_label:
                        self.notebook.push_overlay("live_export_modal", self._build_export_modal_progress_overlay(), z_layer=11)
                except Exception as exc:
                    print(f"[super-studio] Render overlay error: {exc}", file=sys.stderr, flush=True)
            if self._tr_ruler_drag is not None:
                try:
                    with self._ui_lock:
                        scrolled = self._step_track_ruler_auto_scroll(ctx=None, force=False)
                    if scrolled:
                        self._push_notebook_update()
                except Exception:
                    pass
            if self._wasm_live_dirty_voice_id is not None:
                try:
                    self.flush_wasm_live_recompute()
                except Exception:
                    pass
            if self._fx_pending_edits:
                try:
                    self.flush_fx_slider_edits()
                except Exception:
                    pass
            if self._live_audio_sync_dirty:
                try:
                    self.flush_live_audio_sync()
                except Exception:
                    pass
            self._poll_live_io_ui()
            if self._auto_sync_external:
                now = time.monotonic()
                if now - self._last_external_sync_check >= self._external_sync_interval_sec:
                    self._last_external_sync_check = now
                    try:
                        self.sync_external_changes(from_worker=True, push_ui=True)
                    except Exception:
                        pass
                if self.recorder.is_recording:
                    cur_sec = int(self.recorder.elapsed_sec)
                    if cur_sec != self._rec_last_sec_drawn:
                        self._rec_last_sec_drawn = cur_sec
                        self._push_notebook_update()
                elif self.recorder.is_exporting:
                    cur_pct = int(round(self.recorder.export_progress * 20.0))
                    if cur_pct != self._rec_last_sec_drawn:
                        self._rec_last_sec_drawn = cur_pct
                        self._push_notebook_update()
            self._stop_meter_ev.wait(1.0 / 30.0)
