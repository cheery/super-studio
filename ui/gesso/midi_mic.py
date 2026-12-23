"""Live MIDI Controller Input (`SPEC-049` / `WRK-029`) and Live Mic Capture (`WRK-054`) Gesso mixin."""
from __future__ import annotations

from engine.midi_input import LiveMidiController, MidiEvent, MidiPortInfo, MidiRecordingSession

from .shared import *  # noqa: F401,F403


class GessoMidiMicMixin:
    def _init_live_io_state(self) -> None:
        self.midi = LiveMidiController(on_event=self._on_midi_event)
        self.show_midi_modal: bool = False
        self._midi_quantize: str = "snap"  # "off" | "snap" | "0.25" | "0.5" | "1.0"
        self._midi_rec_mode: str = "overdub"  # "overdub" | "replace"
        self._midi_session: MidiRecordingSession | None = None
        self._midi_rec_start_mono: float = 0.0
        self._midi_rec_start_beat: float = 0.0
        self._midi_ports_cache: list[MidiPortInfo] = []
        self._midi_dirty_ui: bool = False
        self._midi_beat_override: float | None = None

    def _close_live_io(self) -> None:
        try:
            self._midi_session = None
            if getattr(self, "midi", None) is not None:
                self.midi.close()
        except Exception:
            pass

    def _live_io_view_hooks(self) -> dict[str, Any]:
        return {
            "midi_ports": self._hook_midi_ports,
            "midi_connect": self._hook_midi_connect,
            "midi_default_phrase_id": self._hook_midi_default_phrase_id,
            "midi_rec_start": self._hook_midi_rec_start,
            "midi_rec_stop": self._hook_midi_rec_stop,
            "midi_inject": self._hook_midi_inject,
        }

    # --- CommandBus Hooks (`SPEC-049`) ---

    def _hook_midi_ports(self) -> list[dict[str, Any]]:
        self._midi_ports_cache = self.midi.list_ports()
        return [
            {"port_id": p.port_id, "client_id": p.client_id, "port_num": p.port_num, "name": p.name}
            for p in self._midi_ports_cache
        ]

    def _hook_midi_connect(self, target: str) -> dict[str, Any]:
        port = self.midi.connect(target)
        self._midi_ports_cache = self.midi.list_ports()
        if port is None:
            return {"connected": False, "port_id": "", "name": ""}
        return {"connected": True, "port_id": port.port_id, "name": port.name}

    def _hook_midi_default_phrase_id(self) -> str:
        phr = self._active_phrase()
        return phr.id if phr is not None else ""

    def _resolve_midi_quant_beats(self, raw_q: str) -> float | None:
        s = (raw_q or "snap").strip().lower()
        if s in ("off", "none", "raw", "0"):
            return None
        if s == "snap":
            return max(0.0625, float(self.snap_beats or 0.25))
        return max(0.0625, float(s))

    def _current_midi_beat(self) -> float:
        if self._midi_beat_override is not None:
            return max(0.0, float(self._midi_beat_override))
        bpm = max(30.0, float(self._get_bpm()))
        if self.is_playing and self.audio is not None and self.audio.backend != "headless":
            return max(0.0, float(self.audio.current_time_sec) * bpm / 60.0)
        elapsed = max(0.0, time.monotonic() - self._midi_rec_start_mono)
        return self._midi_rec_start_beat + elapsed * bpm / 60.0

    def _hook_midi_rec_start(self, phrase_id: str, raw_q: str, mode: str) -> dict[str, Any]:
        phr = self.controller.graph.get(phrase_id)
        q_beats = self._resolve_midi_quant_beats(raw_q)
        ts = self._phrase_time_sig(phr)
        self._midi_quantize = raw_q
        self._midi_rec_mode = mode
        self._midi_rec_start_mono = time.monotonic()
        self._midi_rec_start_beat = 0.0
        self._midi_session = MidiRecordingSession(
            phrase_id=phrase_id,
            quantize_beats=q_beats,
            mode=mode,
            time_sig=ts,
        )
        # Start live playback (if audio device active and stopped) so musician plays in time
        if not self.is_playing and self.audio is not None and self.audio.backend != "headless":
            try:
                self._start_playback(mode="melody")
            except Exception:
                pass
        return {
            "recording": True,
            "phrase_id": phrase_id,
            "quantize": raw_q,
            "quantize_beats": q_beats,
            "mode": mode,
        }

    def _hook_midi_rec_stop(self) -> dict[str, Any]:
        sess = self._midi_session
        self._midi_session = None
        if sess is None:
            return {"recording": False, "phrase_id": "", "recorded_count": 0}
        end_beat = self._current_midi_beat()
        g = self.controller.graph
        if sess.phrase_id not in g:
            return {"recording": False, "phrase_id": sess.phrase_id, "recorded_count": 0}
        phr = g.get(sess.phrase_id)
        existing = list(phr.payload.get("notes") or [])
        cur_bars = float(phr.payload.get("length_bars", 4.0))
        merged, new_bars, rec_n = sess.finish(end_beat, existing, existing_length_bars=cur_bars)
        if rec_n > 0:
            payload = phr.payload_copy()
            payload["notes"] = merged
            payload["length_bars"] = Decimal(f"{new_bars:g}")
            self.controller.update_node(sess.phrase_id, {"payload": payload})
            self._sync_live_audio_if_needed()
        return {
            "recording": False,
            "phrase_id": sess.phrase_id,
            "recorded_count": rec_n,
            "total_notes": len(merged),
            "length_bars": new_bars,
            "mode": sess.mode,
        }

    def _hook_midi_inject(
        self,
        kind: str,
        pitch: int,
        vel: int,
        cc: int,
        value: int,
        beat_override: float | None,
    ) -> dict[str, Any]:
        ev = MidiEvent(
            kind=kind,
            pitch=int(pitch),
            velocity=int(vel),
            cc=int(cc),
            value=int(value),
            timestamp_sec=time.monotonic(),
        )
        prev_ov = self._midi_beat_override
        self._midi_beat_override = beat_override
        try:
            self.midi.inject_event(ev)
        finally:
            self._midi_beat_override = prev_ov
        return {
            "kind": kind,
            "pitch": pitch,
            "velocity": vel,
            "held": list(self.midi.held_pitches),
            "recording": self._midi_session is not None,
        }

    def _on_midi_event(self, ev: MidiEvent) -> None:
        # 1. Instant zero-GIL sustained C auditioning (< 10 ms!)
        if self.audio is not None:
            if ev.kind == "note_on" and ev.velocity > 0:
                self.audio.audition_note_on(ev.pitch, velocity=max(0.08, ev.velocity / 127.0))
            elif ev.kind == "note_off" or (ev.kind == "note_on" and ev.velocity == 0):
                self.audio.audition_note_off(ev.pitch)
        # 2. Capture into active recording session if armed
        sess = self._midi_session
        if sess is not None:
            sess.on_event(ev, self._current_midi_beat())
        self._midi_dirty_ui = True

    def _poll_live_io_ui(self) -> None:
        if self._midi_dirty_ui:
            self._midi_dirty_ui = False
            self._push_notebook_update()

    # --- Widget Handlers ---

    def _wire_live_io_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_midi_modal")
        def _on_midi_modal(ctx: Any) -> None:
            self.show_midi_modal = not self.show_midi_modal
            if self.show_midi_modal:
                self._midi_ports_cache = self.midi.list_ports()
                self.show_help = False
                self.show_compose = False
                self.show_projects_modal = False
                self.show_export_modal = False
                self.show_song_info = False
            self._render_studio(ctx)

        @nb.on_click("btn_close_midi")
        def _on_close_midi(ctx: Any) -> None:
            self.show_midi_modal = False
            self._render_studio(ctx)

        @nb.on_click("btn_midi_rescan")
        def _on_midi_rescan(ctx: Any) -> None:
            self.run_command("midi.ports", ctx=ctx)

        @nb.on_change("midi_port_sel")
        def _on_midi_port_sel(ctx: Any) -> None:
            val = str(ctx.value("midi_port_sel")).strip()
            self.run_command(format_command("midi.connect", val or "off"), ctx=ctx)

        @nb.on_change("midi_quant_sel")
        def _on_midi_quant_sel(ctx: Any) -> None:
            self._midi_quantize = str(ctx.value("midi_quant_sel")).strip() or "snap"
            self._render_studio(ctx)

        @nb.on_change("midi_mode_sel")
        def _on_midi_mode_sel(ctx: Any) -> None:
            self._midi_rec_mode = str(ctx.value("midi_mode_sel")).strip() or "overdub"
            self._render_studio(ctx)

        @nb.on_click("btn_midi_rec_toggle")
        def _on_midi_rec_toggle(ctx: Any) -> None:
            if self._midi_session is not None:
                self.run_command("midi.rec_stop", ctx=ctx)
            else:
                phr = self._active_phrase()
                pid = phr.id if phr is not None else ""
                self.run_command(
                    format_command("midi.rec_start", pid, quantize=self._midi_quantize, mode=self._midi_rec_mode),
                    ctx=ctx,
                )

    # --- Live MIDI Popover Renderer (`z_layer=10`) ---

    def _render_midi_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        C = self.gesso.Color
        mw, mh = 510.0, 212.0
        mx = max(16.0, (vw - mw) * 0.5)
        my = max(92.0, vh - mh - 96.0)

        ov = self.gesso.ScreenCanvas()
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(2, 6, 23, 120))
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=10.0,
            fill=C.from_hex(0x0F172A), border_width=1.6,
            border_color=C.from_hex(0xEF4444 if self._midi_session is not None else 0x38BDF8),
        )
        ov.text(mx + 14.0, my + 12.0, "▦ Live MIDI Controller Input & Recorder", font_size=12.0, bold=True, color=C.from_hex(0xF8FAFC))
        nb.button("btn_close_midi", "×", accent=C.from_hex(0x475569), rect=(mx + mw - 34.0, my + 8.0, 24.0, 22.0), layer=10)
        ov.rounded_rect(mx + 10.0, my + 36.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        # Row 1: ALSA MIDI Port Picker + Rescan
        conn = self.midi.connected_port
        port_opts: list[tuple[str, str]] = [("off", "Off (Disconnected)")]
        for p in self._midi_ports_cache:
            port_opts.append((p.port_id, self._trunc(f"{p.name} ({p.port_id})", 240.0, 10.0)))
        if conn is not None and not any(k == conn.port_id for k, _ in port_opts):
            port_opts.append((conn.port_id, self._trunc(f"{conn.name} ({conn.port_id})", 240.0, 10.0)))
        ov.text(mx + 14.0, my + 52.0, "MIDI Port", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown(
            "midi_port_sel", "",
            port_opts,
            value=conn.port_id if conn is not None else "off",
            rect=(mx + 92.0, my + 45.0, 326.0, 26.0),
            layer=10,
        )
        nb.button("btn_midi_rescan", "↻ Scan", accent=C.from_hex(0x334155), rect=(mx + 424.0, my + 45.0, 72.0, 26.0), layer=10)

        # Row 2: Quantize + Mode
        ov.text(mx + 14.0, my + 89.0, "Quantize", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown(
            "midi_quant_sel", "",
            [
                ("off", "Off (Raw)"),
                ("snap", f"Snap ({self.snap_beats:g}b)"),
                ("0.25", "1/16 Grid"),
                ("0.5", "1/8 Grid"),
                ("1.0", "1/4 Grid"),
            ],
            value=self._midi_quantize,
            rect=(mx + 92.0, my + 82.0, 152.0, 26.0),
            layer=10,
        )
        ov.text(mx + 258.0, my + 89.0, "Mode", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown(
            "midi_mode_sel", "",
            [("overdub", "Overdub"), ("replace", "Replace")],
            value=self._midi_rec_mode,
            rect=(mx + 302.0, my + 82.0, 194.0, 26.0),
            layer=10,
        )

        # Row 3: Live Record Toggle + Status
        is_rec = self._midi_session is not None
        phr = self._active_phrase()
        rec_n = len(self._midi_session.completed_notes) + len(self._midi_session.active_notes) if is_rec else 0
        rec_lbl = f"■ Stop & Commit ({rec_n}n)" if is_rec else "● Record into Phrase"
        nb.button(
            "btn_midi_rec_toggle",
            rec_lbl,
            accent=C.from_hex(0xDC2626 if is_rec else 0x10B981),
            rect=(mx + 14.0, my + 120.0, 224.0, 30.0),
            layer=10,
        )
        target_lbl = f"Target: {_display_name(phr)}" if phr is not None else "Target: (no editable phrase)"
        ov.text(
            mx + 248.0, my + 129.0,
            self._trunc(target_lbl, 248.0, 10.0, mono=True),
            font_size=10.0, mono=True, color=C.from_hex(0xFBBF24 if (phr and not phr.is_editable) else 0xCBD5E1),
        )

        # Row 4: Live Monitor Bar (Held Keys + Sustain Pedal)
        ov.rounded_rect(
            mx + 14.0, my + 162.0, mw - 28.0, 36.0, corner_radius=6.0,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        held = self.midi.held_pitches
        held_s = " ".join(midi_name(p) for p in held[:10]) if held else "—"
        sus_s = " · PEDAL" if (self._midi_session is not None and self._midi_session.sustain_down) else ""
        conn_s = f"● {conn.name}" if conn is not None else "○ Disconnected (connect USB MIDI & Scan)"
        ov.text(
            mx + 22.0, my + 168.0,
            self._trunc(conn_s, mw - 44.0, 9.5, mono=True),
            font_size=9.5, mono=True, color=C.from_hex(0x34D399 if conn is not None else 0x94A3B8),
        )
        ov.text(
            mx + 22.0, my + 183.0,
            self._trunc(f"Held keys: {held_s}{sus_s}  ·  CC64 sustain supported", mw - 44.0, 9.5, mono=True),
            font_size=9.5, mono=True, color=C.from_hex(0x38BDF8 if held else 0x64748B),
        )
        ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)
