"""Live MIDI Controller Input (`SPEC-049` / `WRK-029`) and Live Mic Capture (`WRK-054`) Gesso mixin."""
from __future__ import annotations

from core.instrument_ranges import pitch_label
from core.kinds import beat_to_bar_and_offset
from core.midi_cc import (
    MidiCCBinding,
    format_midi_source,
    load_midi_bindings_file,
    map_midi_to_param,
    normalize_midi_value,
    pitch_bend_to_semitones,
    save_midi_bindings_file,
    splice_phrase_automation,
    splice_track_automation,
)
from engine.mic_capture import AudioInputDevice, LiveMicRecorder
from engine.midi_input import (
    LiveMidiController,
    MidiCCRecordingSession,
    MidiEvent,
    MidiPortInfo,
    MidiRecordingSession,
)
from engine.wasm_audition import (
    BUILTIN_SYNTH_CARTRIDGE_ID,
    WasmLiveAuditionCache,
    _pitch_shift_resample,
)

from .shared import *  # noqa: F401,F403



class GessoMidiMicModalsMixin:
    def _wire_live_io_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_midi_modal")
        def _on_midi_modal(ctx: Any) -> None:
            self.show_midi_modal = not self.show_midi_modal
            if self.show_midi_modal:
                self._midi_ports_cache = self.midi.list_ports()
                self._maybe_prewarm_midi_voice()
                self.show_mic_modal = False
                self.show_help = False
                self.show_compose = False
                self.show_projects_modal = False
                self.show_export_modal = False
                self.show_song_info = False
            self._render_studio(ctx)

        @nb.on_click("btn_mic_modal")
        def _on_mic_modal(ctx: Any) -> None:
            self.show_mic_modal = not self.show_mic_modal
            if self.show_mic_modal:
                self._mic_devices_cache = self.mic.list_devices()
                self.show_midi_modal = False
                self.show_help = False
                self.show_compose = False
                self.show_projects_modal = False
                self.show_export_modal = False
                self.show_song_info = False
            self._render_studio(ctx)

        @nb.on_click("btn_close_mic")
        def _on_close_mic(ctx: Any) -> None:
            self.show_mic_modal = False
            self._render_studio(ctx)

        @nb.on_click("btn_mic_rescan")
        def _on_mic_rescan(ctx: Any) -> None:
            self.run_command("mic.devices", ctx=ctx)
            self._render_studio(ctx)

        @nb.on_change("mic_dev_sel")
        def _on_mic_dev_sel(ctx: Any) -> None:
            val = str(ctx.value("mic_dev_sel")).strip() or "default"
            self._mic_device_id = val
            if self.mic.is_monitoring:
                self.run_command(format_command("mic.monitor", "on", device=val), ctx=ctx, toast=False)
            self._render_studio(ctx)

        @nb.on_change("mic_lane_sel")
        def _on_mic_lane_sel(ctx: Any) -> None:
            self._mic_target_lane_id = str(ctx.value("mic_lane_sel")).strip()
            self._render_studio(ctx)

        @nb.on_change("mic_lat_sel")
        def _on_mic_lat_sel(ctx: Any) -> None:
            try:
                self._mic_latency_ms = float(ctx.value("mic_lat_sel"))
            except ValueError:
                self._mic_latency_ms = 45.0
            self._render_studio(ctx)

        @nb.on_click("btn_mic_backing_tog")
        def _on_mic_backing_tog(ctx: Any) -> None:
            self._mic_play_backing = not self._mic_play_backing
            self._render_studio(ctx)

        @nb.on_click("btn_mic_monitor_tog")
        def _on_mic_monitor_tog(ctx: Any) -> None:
            want = "off" if self.mic.is_monitoring else "on"
            self.run_command(format_command("mic.monitor", want, device=self._mic_device_id), ctx=ctx)
            self._render_studio(ctx)

        @nb.on_click("btn_mic_rec_toggle")
        def _on_mic_rec_toggle(ctx: Any) -> None:
            if self.mic.is_recording:
                self.run_command("mic.rec_stop", ctx=ctx)
            else:
                tr = self._active_track()
                tid = tr.id if tr is not None else ""
                lid = self._mic_target_lane_id or self._tr_selected_lane_id or ""
                self.run_command(
                    format_command(
                        "mic.rec_start",
                        tid or None,
                        lane=lid or None,
                        device=self._mic_device_id,
                        latency_ms=self._mic_latency_ms,
                        backing=self._mic_play_backing,
                    ),
                    ctx=ctx,
                )
            self._render_studio(ctx)

        @nb.on_click("btn_close_midi")
        def _on_close_midi(ctx: Any) -> None:
            self.show_midi_modal = False
            self._render_studio(ctx)

        @nb.on_click("btn_midi_end_cue")
        def _on_midi_end_cue(ctx: Any) -> None:
            self.run_command("view.end_cue toggle", ctx=ctx, toast=True)

        @nb.on_click("btn_midi_rescan")
        def _on_midi_rescan(ctx: Any) -> None:
            self.run_command("midi.ports", ctx=ctx)
            self._render_studio(ctx)

        @nb.on_click("btn_midi_all")
        def _on_midi_all(ctx: Any) -> None:
            self.run_command("midi.connect all", ctx=ctx)
            self._render_studio(ctx)

        @nb.on_click("btn_midi_off")
        def _on_midi_off(ctx: Any) -> None:
            self.run_command("midi.connect off", ctx=ctx)
            self._render_studio(ctx)

        @nb.on_click("btn_midi_port_prev")
        def _on_midi_port_prev(ctx: Any) -> None:
            self._midi_port_scroll = max(0, self._midi_port_scroll - 3)
            self._render_studio(ctx)

        @nb.on_click("btn_midi_port_next")
        def _on_midi_port_next(ctx: Any) -> None:
            self._midi_port_scroll = min(max(0, len(self._midi_ports_cache) - 3), self._midi_port_scroll + 3)
            self._render_studio(ctx)

        for _pi in range(3):
            def _make_port_toggle_handler(slot_idx: int) -> Any:
                def _hp(ctx: Any) -> None:
                    real_idx = self._midi_port_scroll + slot_idx
                    if 0 <= real_idx < len(self._midi_ports_cache):
                        pid = self._midi_ports_cache[real_idx].port_id
                        self.run_command(format_command("midi.connect", pid, mode="toggle"), ctx=ctx)
                        self._render_studio(ctx)
                return _hp
            nb.on_click(f"btn_midi_port_{_pi}")(_make_port_toggle_handler(_pi))

        @nb.on_change("midi_quant_sel")
        def _on_midi_quant_sel(ctx: Any) -> None:
            self._midi_quantize = str(ctx.value("midi_quant_sel")).strip() or "snap"
            self._render_studio(ctx)

        @nb.on_change("midi_mode_sel")
        def _on_midi_mode_sel(ctx: Any) -> None:
            self._midi_rec_mode = str(ctx.value("midi_mode_sel")).strip() or "overdub"
            self._render_studio(ctx)

        @nb.on_click("btn_midi_vel_to_vol")
        def _on_midi_vel_to_vol(ctx: Any) -> None:
            self._midi_vel_to_vol = not getattr(self, "_midi_vel_to_vol", False)
            ctx.toast("MIDI Vel → Volume Shells ON" if self._midi_vel_to_vol else "MIDI Vel → Volume Shells OFF")
            self._render_studio(ctx)

        @nb.on_change("midi_preview_sel")
        def _on_midi_preview_sel(ctx: Any) -> None:
            val = str(ctx.value("midi_preview_sel")).strip() or "revolver"
            self.run_command(format_command("midi.preview", val), ctx=ctx, toast=False)
            self._render_studio(ctx)

        @nb.on_click("btn_midi_preview_ring")
        def _on_midi_preview_ring(ctx: Any) -> None:
            self._toggle_preview_ring(ctx)

        @nb.on_click("btn_midi_preview_fx")
        def _on_midi_preview_fx(ctx: Any) -> None:
            pv = self._preview_mixer_channel()
            if pv is None:
                bd = self._active_mix_board()
                if bd is not None and bd.is_editable:
                    res = self.run_command(
                        format_command("mixer.create_channel", bd.id, name="Preview", key="preview"),
                        ctx=ctx,
                    )
                    if res.ok and res.data.get("node"):
                        cid = str(res.data["node"]["id"])
                        self.selected_mixer_channel_id = cid
                        self.show_midi_modal = False
                        self.run_command(format_command("view.focus", cid, open_editor=True), ctx=ctx, toast=False)
                        return
            else:
                self.selected_mixer_channel_id = pv.id
                self.show_midi_modal = False
                self.run_command(format_command("view.focus", pv.id, open_editor=True), ctx=ctx, toast=False)
                return
            self._render_studio(ctx)

        @nb.on_click("btn_midi_smart_score")
        def _on_midi_smart_score(ctx) -> None:
            phr = self._active_phrase()
            if phr is None:
                ctx.toast("Select a phrase to Smart-Score transcribe")
                return
            r = self.run_command(format_command("midi.to_score", phr.id, split_voices=True), toast=False)
            ctx.toast(r.summary if r.ok else f"Smart Score failed: {r.summary}")
            self._render_studio(ctx)

        @nb.on_click("btn_pr_smart_score")
        def _on_pr_smart_score(ctx) -> None:
            _on_midi_smart_score(ctx)

        @nb.on_change("midi_split_name_in")
        def _on_midi_split_name(ctx: Any, ev: dict[str, Any]) -> None:
            self._midi_split_name = str(ev.get("value", ""))
            self._render_studio(ctx)

        @nb.on_click("btn_midi_split_clear")
        def _on_midi_split_clear(ctx: Any) -> None:
            self._midi_split_name = ""
            self._render_studio(ctx)

        @nb.on_change("midi_split_gap_sel")
        def _on_midi_split_gap(ctx: Any) -> None:
            try:
                self._midi_split_pause_sec = float(ctx.value("midi_split_gap_sel"))
            except ValueError:
                self._midi_split_pause_sec = 2.0
            self._render_studio(ctx)

        @nb.on_click("btn_midi_rec_toggle")
        def _on_midi_rec_toggle(ctx: Any) -> None:
            if self._midi_session is not None:
                self.run_command("midi.rec_stop", ctx=ctx)
            elif self._midi_split_name.strip():
                self.run_command(
                    format_command(
                        "midi.rec_start",
                        quantize=self._midi_quantize,
                        mode=self._midi_rec_mode,
                        split_name=self._midi_split_name.strip(),
                        pause_sec=self._midi_split_pause_sec,
                    ),
                    ctx=ctx,
                )
            else:
                phr = self._active_phrase()
                pid = phr.id if phr is not None else ""
                self.run_command(
                    format_command("midi.rec_start", pid, quantize=self._midi_quantize, mode=self._midi_rec_mode),
                    ctx=ctx,
                )
            self._render_studio(ctx)

        @nb.on_click("btn_midi_cc_rec_toggle")
        def _on_midi_cc_rec_toggle(ctx: Any) -> None:
            if self._midi_cc_rec_session is not None:
                self.run_command("midi.cc_rec_stop", ctx=ctx)
            else:
                tr = self._active_track()
                tid = tr.id if tr is not None else ""
                self.run_command(format_command("midi.cc_rec_start", tid or None), ctx=ctx)
            self._render_studio(ctx)

        @nb.on_click("btn_midi_learn_cancel")
        def _on_midi_learn_cancel(ctx: Any) -> None:
            self.run_command("midi.learn_cancel", ctx=ctx, toast=False)
            self._render_studio(ctx)

        @nb.on_click("btn_midi_learn_master")
        def _on_midi_learn_master(ctx: Any) -> None:
            bd = self._active_mix_board()
            if bd is not None:
                self.run_command(format_command("midi.learn", "mixer_master_gain", bd.id, "gain_db"), ctx=ctx)
                self._render_studio(ctx)

        @nb.on_click("btn_midi_learn_ch_gain")
        def _on_midi_learn_ch_gain(ctx: Any) -> None:
            g = self.controller.graph
            cid = self.selected_mixer_channel_id
            if not cid or cid not in g:
                bd = self._active_mix_board()
                cids = list(bd.payload.get("channel_ids") or ()) if bd is not None else []
                cid = str(cids[0]) if cids else ""
            if cid and cid in g:
                self.run_command(format_command("midi.learn", "mixer_gain", cid, "gain_db"), ctx=ctx)
                self._render_studio(ctx)

        @nb.on_click("btn_midi_learn_ch_pan")
        def _on_midi_learn_ch_pan(ctx: Any) -> None:
            g = self.controller.graph
            cid = self.selected_mixer_channel_id
            if not cid or cid not in g:
                bd = self._active_mix_board()
                cids = list(bd.payload.get("channel_ids") or ()) if bd is not None else []
                cid = str(cids[0]) if cids else ""
            if cid and cid in g:
                self.run_command(format_command("midi.learn", "mixer_pan", cid, "pan"), ctx=ctx)
                self._render_studio(ctx)

        @nb.on_click("btn_midi_unlearn_all")
        def _on_midi_unlearn_all(ctx: Any) -> None:
            self._midi_bind_scroll = 0
            self.run_command("midi.unlearn all", ctx=ctx)
            self._render_studio(ctx)

        @nb.on_click("btn_midi_bind_prev")
        def _on_midi_bind_prev(ctx: Any) -> None:
            self._midi_bind_scroll = max(0, self._midi_bind_scroll - 4)
            self._render_studio(ctx)

        @nb.on_click("btn_midi_bind_next")
        def _on_midi_bind_next(ctx: Any) -> None:
            max_sc = max(0, len(self._midi_bindings) - 4)
            self._midi_bind_scroll = min(max_sc, self._midi_bind_scroll + 4)
            self._render_studio(ctx)

        for _bi in range(4):
            def _make_unlearn_row_handler(idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    self._ensure_midi_bindings_loaded()
                    real_idx = self._midi_bind_scroll + idx
                    if 0 <= real_idx < len(self._midi_bindings):
                        bid = self._midi_bindings[real_idx].binding_id
                        self.run_command(format_command("midi.unlearn", bid), ctx=ctx)
                        self._render_studio(ctx)
                return _h
            nb.on_click(f"btn_midi_unlearn_{_bi}")(_make_unlearn_row_handler(_bi))

    # --- Live MIDI Popover Renderer (`z_layer=10`) ---

    def _render_midi_modal(self, ctx: Any, vw: float, vh: float) -> None:
        self._ensure_midi_bindings_loaded()
        nb = self.notebook
        C = self.gesso.Color
        conns = self.midi.connected_ports
        all_ports = list(self._midi_ports_cache)
        for cp in conns:
            if not any(p.port_id == cp.port_id for p in all_ports):
                all_ports.append(cp)
        max_ps = max(0, len(all_ports) - 3)
        self._midi_port_scroll = max(0, min(self._midi_port_scroll, max_ps))
        vis_ports = all_ports[self._midi_port_scroll : self._midi_port_scroll + 3]
        n_dev_rows = max(1, len(vis_ports))
        dev_h = 26.0 + n_dev_rows * 22.0
        max_bs = max(0, len(self._midi_bindings) - 4)
        self._midi_bind_scroll = max(0, min(self._midi_bind_scroll, max_bs))
        vis_binds = self._midi_bindings[self._midi_bind_scroll : self._midi_bind_scroll + 4]
        mw = 548.0
        mh = (420.0 if (vis_binds or self._midi_learn_armed) else 376.0) + dev_h
        mx = max(16.0, (vw - mw) * 0.5)
        my = max(44.0, (vh - mh) * 0.46)

        ov = self.gesso.ScreenCanvas()
        ctx.screen.hit_region("midi_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(2, 6, 23, 120))
        border_col = (
            0xEF4444
            if (self._midi_session is not None or self._midi_cc_rec_session is not None)
            else (0xF59E0B if self._midi_learn_armed else 0x38BDF8)
        )
        ov.rounded_rect(mx, my, mw, mh, corner_radius=10.0, fill=C.from_hex(0x0F172A), border_width=1.6, border_color=C.from_hex(border_col))
        ov.text(mx + 14.0, my + 12.0, "▦ Live MIDI Controller, CC-Learn & Automation", font_size=12.0, bold=True, color=C.from_hex(0xF8FAFC))
        ec_mode = self._get_end_cue_mode()
        ec_lbl = {"visual": "◔ Cue: Visual", "audio": "◔ Cue: +Click", "off": "○ Cue: Off"}.get(ec_mode, "◔ Cue: Visual")
        ec_acc = 0xB45309 if ec_mode == "visual" else (0xBE123C if ec_mode == "audio" else 0x334155)
        nb.button("btn_midi_end_cue", ec_lbl, accent=C.from_hex(ec_acc), rect=(mx + mw - 150.0, my + 8.0, 110.0, 22.0), layer=10)
        nb.button("btn_close_midi", "×", accent=C.from_hex(0x475569), rect=(mx + mw - 34.0, my + 8.0, 24.0, 22.0), layer=10)
        ov.rounded_rect(mx + 10.0, my + 36.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        # Row 1: Multi-Device MIDI Input Toggle List (`SPEC-079` / `WRK-081`, layer=10)
        y = my + 42.0
        ov.text(mx + 14.0, y + 4.0, f"MIDI Devices ({len(conns)} active)", font_size=10.0, bold=True, mono=True, color=C.from_hex(0x34D399 if conns else 0x94A3B8))
        if len(all_ports) > 3:
            nb.button("btn_midi_port_prev", "▲", accent=C.from_hex(0x334155 if self._midi_port_scroll > 0 else 0x1E293B), rect=(mx + mw - 234.0, y, 22.0, 20.0), layer=10)
            nb.button("btn_midi_port_next", "▼", accent=C.from_hex(0x334155 if self._midi_port_scroll < max_ps else 0x1E293B), rect=(mx + mw - 208.0, y, 22.0, 20.0), layer=10)
        nb.button("btn_midi_all", "All", accent=C.from_hex(0x0D9488 if all_ports else 0x1E293B), rect=(mx + mw - 180.0, y, 42.0, 20.0), layer=10)
        nb.button("btn_midi_off", "Off", accent=C.from_hex(0x475569 if conns else 0x1E293B), rect=(mx + mw - 134.0, y, 42.0, 20.0), layer=10)
        nb.button("btn_midi_rescan", "↻ Scan", accent=C.from_hex(0x334155), rect=(mx + mw - 86.0, y, 72.0, 20.0), layer=10)
        y += 24.0
        if vis_ports:
            for pi, p in enumerate(vis_ports):
                p_on = self.midi.is_port_connected(p.port_id)
                ry = y + pi * 22.0
                ov.rounded_rect(mx + 14.0, ry, mw - 28.0, 20.0, corner_radius=4.0, fill=C.from_hex(0x0D2420 if p_on else 0x111827), border_width=1.0, border_color=C.from_hex(0x10B981 if p_on else 0x1E293B))
                nb.button(f"btn_midi_port_{pi}", "● ON" if p_on else "○ OFF", accent=C.from_hex(0x059669 if p_on else 0x334155), rect=(mx + 18.0, ry + 1.0, 56.0, 18.0), layer=10)
                is_thru = "midi through" in p.name.lower()
                ov.text(mx + 82.0, ry + 4.0, self._trunc(f"{p.name} ({p.port_id})", mw - 104.0, 9.4, mono=True), font_size=9.4, mono=True, color=C.from_hex(0xECFDF5 if p_on else (0x64748B if is_thru else 0xCBD5E1)))
            y += len(vis_ports) * 22.0 + 6.0
        else:
            ov.rounded_rect(mx + 14.0, y, mw - 28.0, 20.0, corner_radius=4.0, fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B))
            ov.text(mx + 22.0, y + 4.0, "No MIDI input ports found — plug in USB MIDI keyboard / knobs & click ↻ Scan.", font_size=9.2, mono=True, color=C.from_hex(0x64748B))
            y += 28.0

        # Row 2: Live Preview Sound (Revolver Voice vs Built-in Synth) + Active Voice status
        v_cur = self._active_voice()
        pv_spec = self._build_preview_fx_spec(include_pan_in_sig=True)
        is_w, w_c, w_t = self._wasm_audition.status_for_voice(
            v_cur.payload if v_cur is not None else None, fx_spec=pv_spec
        )
        ov.text(mx + 14.0, y + 7.0, "Preview", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown("midi_preview_sel", "", [("revolver", "Revolver Voice"), ("synth", "Built-in Synth")], value=self._midi_preview_source, rect=(mx + 92.0, y, 152.0, 26.0), layer=10)
        if self._midi_preview_source == "synth":
            if pv_spec is not None and pv_spec["has_fx"]:
                _, sc_c, sc_t = self._wasm_audition.status_for_voice({"engine_id": BUILTIN_SYNTH_CARTRIDGE_ID}, fx_spec=pv_spec)
                rdy_s = "ready" if sc_c >= sc_t and sc_t > 0 else f"warming {sc_c}/{sc_t}"
                v_stat_s, v_stat_c = f"♪ Built-in Synth · FX {rdy_s}", (0x34D399 if (sc_c >= sc_t and sc_t > 0) else 0x38BDF8)
            else:
                v_stat_s, v_stat_c = "C Audition Synth (< 10 ms)", 0x94A3B8
        elif v_cur is not None and is_w:
            rdy_s = "ready" if w_c >= w_t and w_t > 0 else f"warming {w_c}/{w_t}"
            v_stat_s, v_stat_c = f"♬ {_display_name(v_cur)} (WASM · {rdy_s})", (0x34D399 if (w_c >= w_t and w_t > 0) else 0x38BDF8)
        elif v_cur is not None:
            v_stat_s, v_stat_c = f"♪ {_display_name(v_cur)} (Synth preview)", 0xCBD5E1
        else:
            v_stat_s, v_stat_c = "No Revolver voice selected", 0x64748B
        ov.text(mx + 252.0, y + 7.0, self._trunc(v_stat_s, mw - 266.0, 9.6, mono=True), font_size=9.6, mono=True, color=C.from_hex(v_stat_c))
        y += 32.0

        # Row 2b: Mixer `preview` Routing Key Reminder & Quick FX Access
        ov.text(mx + 14.0, y + 7.0, "Mixer FX", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        if pv_spec is not None:
            pv_muted = bool(pv_spec["mute"])
            fx_n, sd_n = int(pv_spec["fx_count"]), int(pv_spec["send_count"])
            if pv_muted:
                rt_s, rt_border, rt_txt = '→ key "preview" · MUTED', 0xEF4444, 0xFCA5A5
            else:
                parts = ([f"{fx_n} FX"] if fx_n > 0 else []) + ([f"{sd_n} send" if sd_n == 1 else f"{sd_n} sends"] if sd_n > 0 else [])
                rt_s, rt_border, rt_txt = f'→ key "preview" · {", ".join(parts) if parts else "dry"} ({pv_spec["gain_db"]:+.1f} dB)', 0x14B8A6, 0x5EEAD4
            pv_btn_lbl, pv_btn_acc = "Open FX →", 0x0F766E
        else:
            rt_s, rt_border, rt_txt, pv_btn_lbl, pv_btn_acc = 'Routes via Mixer key "preview" (add channel)', 0x334155, 0x94A3B8, "+ Preview Ch", 0x0284C7
        ov.rounded_rect(mx + 92.0, y, mw - 284.0, 24.0, corner_radius=5.0, fill=C.from_hex(0x0B1220), border_width=1.0, border_color=C.from_hex(rt_border))
        ov.text(mx + 100.0, y + 6.0, self._trunc(rt_s, mw - 298.0, 9.2, mono=True), font_size=9.2, mono=True, color=C.from_hex(rt_txt))
        nb.button("btn_midi_preview_ring", "∞ Ring ON" if self._midi_preview_ring else "∞ Ring", accent=C.from_hex(0x14B8A6 if self._midi_preview_ring else 0x334155), rect=(mx + mw - 186.0, y, 74.0, 24.0), layer=10)
        nb.button("btn_midi_preview_fx", pv_btn_lbl, accent=C.from_hex(pv_btn_acc), rect=(mx + mw - 106.0, y, 92.0, 24.0), layer=10)
        y += 32.0

        # Row 3: Quantize + Mode + Vel→Vol
        ov.text(mx + 14.0, y + 7.0, "Quantize", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown("midi_quant_sel", "", [("smart", "✦ Smart Rubato"), ("off", "Off (Raw)"), ("snap", f"Snap ({self.snap_beats:g}b)"), ("0.25", "1/16 Grid"), ("0.5", "1/8 Grid"), ("1.0", "1/4 Grid")], value=self._midi_quantize, rect=(mx + 92.0, y, 152.0, 26.0), layer=10)
        ov.text(mx + 258.0, y + 7.0, "Mode", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown("midi_mode_sel", "", [("overdub", "Overdub"), ("replace", "Replace")], value=self._midi_rec_mode, rect=(mx + 298.0, y, max(92.0, mw - 418.0), 26.0), layer=10)
        v2v_on = bool(getattr(self, "_midi_vel_to_vol", False))
        nb.button("btn_midi_vel_to_vol", "✦ Vel→Vol" if v2v_on else "○ Vel→Vol", accent=C.from_hex(0x7C3AED if v2v_on else 0x334155), rect=(mx + mw - 112.0, y, 98.0, 26.0), layer=10)
        y += 32.0

        # Row 3b: Auto-Split Jam on Pause (`SPEC-078` / `WRK-080`, layer=10)
        sp_name = self._midi_split_name.strip()
        ov.text(mx + 14.0, y + 7.0, "Auto-Split", font_size=9.8, mono=True, color=C.from_hex(0x5EEAD4 if sp_name else 0x94A3B8))
        nb.text_input("midi_split_name_in", "", value=self._midi_split_name, placeholder="Phrase base name (e.g. Fraasi) · empty = single", rect=(mx + 92.0, y, (mw - 222.0) if sp_name else (mw - 196.0), 26.0), layer=10)
        if sp_name:
            nb.button("btn_midi_split_clear", "×", accent=C.from_hex(0x475569), rect=(mx + mw - 126.0, y, 24.0, 26.0), layer=10)
        nb.dropdown("midi_split_gap_sel", "", [("1.5", "1.5s gap"), ("2.0", "2.0s gap"), ("3.0", "3.0s gap"), ("4.0", "4.0s gap"), ("6.0", "6.0s gap")], value=f"{self._midi_split_pause_sec:.1f}", rect=(mx + mw - 98.0, y, 84.0, 26.0), layer=10)
        y += 34.0

        # Row 4: Live Record Notes / Jam Split + Record CC → Track Curve
        is_rec = self._midi_session is not None
        rec_n = len(self._midi_session.completed_notes) + len(self._midi_session.active_notes) if is_rec else 0
        sp_act = self._midi_split_active
        seg_n, seg_sealed = (0, False)
        if is_rec and sp_act is not None:
            from core.midi_jam import count_live_jam_segments

            pb = max(0.25, float(sp_act["pause_sec"]) * max(30.0, float(self._get_bpm())) / 60.0)
            seg_n, seg_sealed = count_live_jam_segments(
                self._midi_session.completed_notes,
                has_held_notes=bool(self._midi_session.active_notes or self._midi_session.sustained_notes),
                cur_beat=self._current_midi_beat(), pause_beats=pb,
            )
            rec_lbl = f"■ Stop ({seg_n}·{rec_n}n)"
        elif is_rec:
            rec_lbl = f"■ Stop Notes ({rec_n}n)"
        else:
            rec_lbl = "● Jam Split" if sp_name else "● Record Notes"
        nb.button("btn_midi_rec_toggle", rec_lbl, accent=C.from_hex(0xDC2626 if is_rec else (0x0D9488 if sp_name else 0x10B981)), rect=(mx + 14.0, y, 146.0, 28.0), layer=10)
        cc_rec = self._midi_cc_rec_session is not None
        cc_n = self._midi_cc_rec_session.sample_count if cc_rec else 0
        nb.button("btn_midi_cc_rec_toggle", f"■ Stop CC ({cc_n}pt)" if cc_rec else "● Rec CC", accent=C.from_hex(0xDC2626 if cc_rec else 0x0EA5E9), rect=(mx + 166.0, y, 114.0, 28.0), layer=10)
        nb.button("btn_midi_smart_score", "✦ Smart Score", accent=C.from_hex(0x7C3AED), rect=(mx + 286.0, y, 108.0, 28.0), layer=10)
        phr = self._active_phrase()
        if is_rec and getattr(self, "_midi_waiting_first_note", False):
            target_lbl = "◌ Play first note…"
        elif is_rec and sp_act is not None:
            target_lbl = f"✂ {seg_n} clip(s)" + (" · next" if seg_sealed else "")
        elif is_rec:
            target_lbl = f"REC b{self._current_midi_beat():.1f}"
        elif cc_rec:
            target_lbl = f"CC b{self._current_midi_cc_beat():.1f}"
        elif sp_name:
            target_lbl = f"→ {sp_name} 1, 2…"
        else:
            target_lbl = _display_name(phr) if phr else "No phrase"
        ov.text(mx + 400.0, y + 8.0, self._trunc(target_lbl, mw - 414.0, 9.5, mono=True), font_size=9.5, mono=True, color=C.from_hex(0xFCA5A5 if (is_rec or cc_rec) else (0x5EEAD4 if sp_name else 0xCBD5E1)))

        # Row 5: MIDI CC-Learn Quick Actions & Bindings (`SPEC-054`)
        cy = y + 36.0
        ov.rounded_rect(mx + 10.0, cy - 4.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))
        n_b = len(self._midi_bindings)
        b_rng = f" {self._midi_bind_scroll + 1}–{self._midi_bind_scroll + len(vis_binds)}/{n_b}" if n_b > 4 else f" ({n_b})"
        ov.text(mx + 14.0, cy + 4.0, f"◎ CC-Learn{b_rng}", font_size=10.2, bold=True, color=C.from_hex(0xF8FAFC))
        if n_b > 4:
            nb.button("btn_midi_bind_prev", "▲", accent=C.from_hex(0x334155 if self._midi_bind_scroll > 0 else 0x1E293B), rect=(mx + 162.0, cy, 22.0, 22.0), layer=10)
            nb.button("btn_midi_bind_next", "▼", accent=C.from_hex(0x334155 if self._midi_bind_scroll < max_bs else 0x1E293B), rect=(mx + 188.0, cy, 22.0, 22.0), layer=10)
        nb.button("btn_midi_learn_ch_gain", "+ Ch Gain", accent=C.from_hex(0x1E293B), rect=(mx + 216.0, cy, 80.0, 22.0), layer=10)
        nb.button("btn_midi_learn_ch_pan", "+ Ch Pan", accent=C.from_hex(0x1E293B), rect=(mx + 302.0, cy, 76.0, 22.0), layer=10)
        nb.button("btn_midi_learn_master", "+ Master", accent=C.from_hex(0x1E293B), rect=(mx + 384.0, cy, 76.0, 22.0), layer=10)
        if self._midi_bindings:
            nb.button("btn_midi_unlearn_all", "Clear", accent=C.from_hex(0x7F1D1D), rect=(mx + 466.0, cy, 68.0, 22.0), layer=10)

        cy += 28.0
        if self._midi_learn_armed is not None:
            ov.rounded_rect(
                mx + 14.0, cy, mw - 28.0, 24.0, corner_radius=5.0,
                fill=C.from_hex(0x2E1A05), border_width=1.2, border_color=C.from_hex(0xF59E0B),
            )
            ov.text(
                mx + 22.0, cy + 6.0,
                self._trunc(f"◎ Listening for MIDI CC / Pitch Bend → {self._midi_learn_armed.get('label', '')}", mw - 110.0, 9.5, mono=True),
                font_size=9.5, mono=True, bold=True, color=C.from_hex(0xFCD34D),
            )
            nb.button("btn_midi_learn_cancel", "Cancel", accent=C.from_hex(0x92400E), rect=(mx + mw - 78.0, cy + 2.0, 58.0, 20.0), layer=10)
            cy += 28.0

        if vis_binds:
            for bi, b in enumerate(vis_binds):
                ry = cy + bi * 22.0
                ov.rounded_rect(
                    mx + 14.0, ry, mw - 28.0, 20.0, corner_radius=4.0,
                    fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
                )
                ov.text(
                    mx + 22.0, ry + 4.0,
                    self._trunc(f"{b.source_label()}  →  {b.label}  [{b.min_val:g}..{b.max_val:g}]", mw - 72.0, 9.2, mono=True),
                    font_size=9.2, mono=True, color=C.from_hex(0x7DD3FC),
                )
                nb.button(f"btn_midi_unlearn_{bi}", "×", accent=C.from_hex(0x334155), rect=(mx + mw - 38.0, ry + 1.0, 22.0, 18.0), layer=10)
        elif not self._midi_learn_armed:
            ov.text(
                mx + 16.0, cy + 4.0,
                "Click `CC` next to any WASM knob, right-click Mixer faders/FX bars, or use + buttons above.",
                font_size=9.2, color=C.from_hex(0x64748B),
            )
            ov.text(
                mx + 16.0, cy + 20.0,
                "Auto defaults: CC1 Mod → active WASM knob · CC7/11 Vol · CC10 Pan · Pitch Bend ±2 st.",
                font_size=9.2, color=C.from_hex(0x64748B),
            )

        # Bottom Live Monitor Bar (Held Keys + Last CC + Pitch Bend)
        mon_y = my + mh - 48.0
        ov.rounded_rect(
            mx + 14.0, mon_y, mw - 28.0, 38.0, corner_radius=6.0,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        held = self.midi.held_pitches
        held_s = " ".join(midi_name(p) for p in held[:8]) if held else "—"
        sus_s = " · PEDAL" if (self._midi_sustain_live_down or (self._midi_session is not None and self._midi_session.sustain_down)) else ""
        last_cc = self.midi.last_cc_event
        if last_cc is not None:
            cc_lbl = format_midi_source(last_cc.kind, last_cc.cc, last_cc.channel)
            cc_s = f"{cc_lbl}={last_cc.value}"
        else:
            cc_s = "—"
        pb_semi = pitch_bend_to_semitones(self.midi.pitch_bend_raw, bend_range=2.0)
        conn_s = (
            f"● {len(conns)} MIDI: " + " + ".join(p.name for p in conns[:2]) + ("…" if len(conns) > 2 else "")
            if len(conns) >= 2
            else (f"● {conns[0].name}" if conns else "○ Disconnected (toggle a device ON above)")
        )
        ov.text(
            mx + 22.0, mon_y + 6.0,
            self._trunc(f"{conn_s}  ·  Last CC: {cc_s}  ·  PB: {pb_semi:+.2f}st", mw - 44.0, 9.3, mono=True),
            font_size=9.3, mono=True, color=C.from_hex(0x34D399 if conns else 0x94A3B8),
        )
        ov.text(
            mx + 22.0, mon_y + 22.0,
            self._trunc(f"Held: {held_s}{sus_s}  ·  CC64 sustain + CC1/7/10/11 + Pitch Bend active", mw - 44.0, 9.3, mono=True),
            font_size=9.3, mono=True, color=C.from_hex(0x38BDF8 if held else 0x64748B),
        )
        ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)

    def _render_mic_modal(self, ctx: Any, vw: float, vh: float) -> None:
        """Render the floating Live Audio / Microphone Recorder modal (`SPEC-050` / `WRK-054`)."""
        nb = self.notebook
        C = self.gesso.Color
        mw, mh = 532.0, 248.0
        mx = max(16.0, (vw - mw) * 0.5)
        my = max(92.0, (vh - mh) * 0.45)

        snap = self.mic.meter_snapshot()
        ov = self.gesso.ScreenCanvas()
        ctx.screen.hit_region("mic_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(2, 6, 23, 125))
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=10.0,
            fill=C.from_hex(0x0F172A), border_width=1.6,
            border_color=C.from_hex(0xEF4444 if snap.recording else 0x14B8A6),
        )
        ov.text(mx + 14.0, my + 12.0, "◉ Live Microphone / Audio Recorder", font_size=12.0, bold=True, color=C.from_hex(0xF8FAFC))
        nb.button("btn_close_mic", "×", accent=C.from_hex(0x475569), rect=(mx + mw - 34.0, my + 8.0, 24.0, 22.0), layer=10)
        ov.rounded_rect(mx + 10.0, my + 36.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        # Row 1: Audio Input Device + Scan
        devs = self._mic_devices_cache or self.mic.list_devices()
        dev_opts = [(d.device_id, self._trunc(d.name, 250.0, 10.0)) for d in devs]
        if not any(k == self._mic_device_id for k, _ in dev_opts):
            dev_opts.insert(0, (self._mic_device_id, self._mic_device_id))
        ov.text(mx + 14.0, my + 52.0, "Input Mic", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown("mic_dev_sel", "", dev_opts, value=self._mic_device_id, rect=(mx + 92.0, my + 45.0, 348.0, 26.0), layer=10)
        nb.button("btn_mic_rescan", "↻ Scan", accent=C.from_hex(0x334155), rect=(mx + 446.0, my + 45.0, 72.0, 26.0), layer=10)

        # Row 2: Target Track Lane + Latency Offset
        tr = self._active_track()
        lanes = list(tr.payload.get("lanes") or []) if tr is not None else []
        lane_opts = [(str(ln["lane_id"]), self._trunc(str(ln.get("label") or ln.get("name") or ln["lane_id"]), 130.0, 10.0)) for ln in lanes] or [("", "(New Mic Lane)")]
        cur_lid = self._mic_target_lane_id or self._tr_selected_lane_id or lane_opts[0][0]
        if not any(k == cur_lid for k, _ in lane_opts):
            cur_lid = lane_opts[0][0]
        ov.text(mx + 14.0, my + 88.0, "Lane", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown("mic_lane_sel", "", lane_opts, value=cur_lid, rect=(mx + 92.0, my + 81.0, 160.0, 26.0), layer=10)

        ov.text(mx + 264.0, my + 88.0, "Latency", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        lat_s = f"{int(round(self._mic_latency_ms))}"
        lat_opts = [("0", "0 ms"), ("25", "25 ms"), ("45", "45 ms"), ("65", "65 ms"), ("90", "90 ms"), ("120", "120 ms")]
        if not any(k == lat_s for k, _ in lat_opts):
            lat_opts.append((lat_s, f"{lat_s} ms"))
        nb.dropdown("mic_lat_sel", "", lat_opts, value=lat_s, rect=(mx + 320.0, my + 81.0, 88.0, 26.0), layer=10)
        nb.button(
            "btn_mic_backing_tog",
            "▶ Backing" if self._mic_play_backing else "○ Solo Mic",
            accent=C.from_hex(0x0284C7 if self._mic_play_backing else 0x334155),
            rect=(mx + 414.0, my + 81.0, 104.0, 26.0),
            layer=10,
        )

        # Row 3: Live Input VU Meter Bar + Monitor Toggle
        ov.rounded_rect(
            mx + 14.0, my + 118.0, mw - 28.0, 46.0, corner_radius=6.0,
            fill=C.from_hex(0x111827), border_width=1.0,
            border_color=C.from_hex(0xEF4444 if snap.clipping else 0x1E293B),
        )
        ov.text(
            mx + 22.0, my + 124.0,
            f"Input Level  {snap.peak_dbfs:5.1f} dBFS" + ("  · CLIP!" if snap.clipping else ""),
            font_size=9.8, mono=True, bold=snap.clipping,
            color=C.from_hex(0xF87171 if snap.clipping else 0xCBD5E1),
        )
        nb.button(
            "btn_mic_monitor_tog",
            "● Monitor ON" if snap.monitoring else "○ Monitor",
            accent=C.from_hex(0x0F766E if snap.monitoring else 0x334155),
            rect=(mx + mw - 122.0, my + 122.0, 102.0, 22.0),
            layer=10,
        )
        bar_x, bar_y, bar_w, bar_h = mx + 22.0, my + 147.0, mw - 44.0, 10.0
        ov.rounded_rect(bar_x, bar_y, bar_w, bar_h, corner_radius=4.0, fill=C.from_hex(0x1E293B))
        norm_lvl = max(0.0, min(1.0, (snap.peak_dbfs + 60.0) / 60.0))
        fill_w = bar_w * norm_lvl
        if fill_w > 1.5:
            lvl_col = 0xEF4444 if snap.clipping else (0xF59E0B if snap.peak_dbfs > -9.0 else 0x10B981)
            ov.rounded_rect(bar_x, bar_y, fill_w, bar_h, corner_radius=4.0, fill=C.from_hex(lvl_col))

        # Row 4: Record Take / Stop & Place + Elapsed Time
        mins = int(snap.elapsed_sec // 60)
        secs = snap.elapsed_sec % 60.0
        rec_lbl = f"■ Stop & Place ({mins:02d}:{secs:04.1f})" if snap.recording else "● Record Mic Take"
        nb.button(
            "btn_mic_rec_toggle",
            rec_lbl,
            accent=C.from_hex(0xDC2626 if snap.recording else 0x10B981),
            rect=(mx + 14.0, my + 178.0, 240.0, 32.0),
            layer=10,
        )
        tr_lbl = f"Track: {_display_name(tr)}" if tr is not None else "Saves to DAG (realization)"
        rec_b = (
            float((self._mic_rec_meta or {}).get("start_beat", 0.0))
            if snap.recording and self._mic_rec_meta is not None
            else self._resolve_mic_start_beat()
        )
        tr_p_for_b = tr.payload if tr is not None else {}
        rec_bar, _rec_off = beat_to_bar_and_offset(
            rec_b,
            str(tr_p_for_b.get("time_sig") or "4/4"),
            list(tr_p_for_b.get("meter_changes") or ()),
        )
        start_lbl = f"{'Rec' if snap.recording else 'Start'}: B{rec_bar} ({rec_b:g}b)"
        ov.text(
            mx + 266.0, my + 178.0,
            self._trunc(tr_lbl, 250.0, 9.8, mono=True),
            font_size=9.8, mono=True, color=C.from_hex(0xFBBF24 if (tr and not tr.is_editable) else 0xCBD5E1),
        )
        ov.text(
            mx + 266.0, my + 195.0,
            self._trunc(start_lbl, 250.0, 9.8, mono=True),
            font_size=9.8, mono=True, bold=True,
            color=C.from_hex(0xFCA5A5 if snap.recording else 0x38BDF8),
        )
        if snap.last_error:
            foot_txt = f"⚠ Capture error: {snap.last_error}"
            foot_col = 0xF87171
        elif snap.recording:
            foot_txt = f"● RECORDING · {snap.captured_frames / 48000.0:.1f}s captured ({snap.captured_frames} smp)"
            foot_col = 0xFCA5A5
        else:
            foot_txt = "Saves portable 48 kHz WAV into audio/<sha256>.wav · Full Mixer FX & Undo support"
            foot_col = 0x64748B
        ov.text(
            mx + 14.0, my + 220.0,
            self._trunc(foot_txt, mw - 28.0, 9.2, mono=True),
            font_size=9.2, mono=True, color=C.from_hex(foot_col),
        )
        ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)
