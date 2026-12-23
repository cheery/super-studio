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
        """Resolve which Track backs `play_mode == 'track'` (focal Track if editing Track, else pinned Track)."""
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
        sc.text(
            114.0, 59.0,
            self._trunc(info_s, max(160.0, vw - 260.0), 10.5, mono=True),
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

        # 1. Play / Stop pinned Track
        x = 12.0
        nb.button(
            "btn_zen_play",
            "■ Stop" if is_tr_play else "▶ Backing",
            accent=C.from_hex(0xEF4444 if is_tr_play else 0x16A34A),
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
            if self.is_playing and self.play_mode == "track":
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

        @nb.on_click("btn_zen_resync")
        def _on_zen_resync(ctx: Any) -> None:
            tr = self._pinned_track()
            if tr is not None:
                self.run_command(format_command("track.resync", tr.id, **{"async": True}), ctx=ctx, toast=True)

    # --- 30 Hz Live Meter, Debounce & External-Sync Background Loop ---

    def _meter_push_loop(self) -> None:
        tick = 0
        idle_meter_active = False
        while not self._stop_meter_ev.is_set():
            tick += 1
            if self.audio is not None:
                if self.is_playing:
                    meters = self.audio.poll_meters()
                    self.notebook.push_overlay("live_transport", self._build_transport_overlay(meters))
                    idle_meter_active = False
                else:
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
                self.notebook.push_overlay("live_render", self._build_render_overlay())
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
