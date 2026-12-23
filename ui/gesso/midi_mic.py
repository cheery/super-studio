"""Live MIDI Controller Input (`SPEC-049` / `WRK-029`) and Live Mic Capture (`WRK-054`) Gesso mixin."""
from __future__ import annotations

from engine.mic_capture import AudioInputDevice, LiveMicRecorder
from engine.midi_input import LiveMidiController, MidiEvent, MidiPortInfo, MidiRecordingSession
from engine.wasm_audition import BUILTIN_SYNTH_CARTRIDGE_ID, WasmLiveAuditionCache

from .shared import *  # noqa: F401,F403


class GessoMidiMicMixin:
    def _init_live_io_state(self) -> None:
        self.midi = LiveMidiController(on_event=self._on_midi_event)
        self._wasm_audition = WasmLiveAuditionCache()
        self.show_midi_modal: bool = False
        self._midi_preview_source: str = "revolver"  # "revolver" | "synth"
        self._midi_preview_ring: bool = False  # True -> let MIDI preview ring out full FX tail after key-up!
        self._midi_last_prewarmed_voice_sig: tuple[Any, ...] | None = None
        self._midi_perc_pitches: set[int] = set()
        self._midi_quantize: str = "snap"  # "off" | "snap" | "0.25" | "0.5" | "1.0"
        self._midi_rec_mode: str = "overdub"  # "overdub" | "replace"
        self._midi_session: MidiRecordingSession | None = None
        self._midi_started_playback: bool = False
        self._midi_rec_start_mono: float = 0.0
        self._midi_rec_start_beat: float = 0.0
        self._midi_ports_cache: list[MidiPortInfo] = []
        self._midi_dirty_ui: bool = False
        self._midi_beat_override: float | None = None

        # Live Audio / Microphone Recording (`SPEC-050` / `WRK-054`)
        self.mic = LiveMicRecorder()
        self.show_mic_modal: bool = False
        self._mic_devices_cache: list[AudioInputDevice] = []
        self._mic_device_id: str = "default"
        self._mic_latency_ms: float = 45.0
        self._mic_play_backing: bool = True
        self._mic_target_lane_id: str = ""
        self._mic_rec_meta: dict[str, Any] | None = None
        self._mic_meter_tick: int = 0

    def _close_live_io(self) -> None:
        try:
            self._midi_session = None
            if getattr(self, "midi", None) is not None:
                self.midi.close()
        except Exception:
            pass
        try:
            if getattr(self, "mic", None) is not None:
                self.mic.close()
        except Exception:
            pass
        try:
            if getattr(self, "_wasm_audition", None) is not None:
                self._wasm_audition.close()
        except Exception:
            pass

    def _live_io_view_hooks(self) -> dict[str, Any]:
        return {
            "midi_ports": self._hook_midi_ports,
            "midi_connect": self._hook_midi_connect,
            "midi_preview": self._hook_midi_preview,
            "midi_default_phrase_id": self._hook_midi_default_phrase_id,
            "midi_rec_start": self._hook_midi_rec_start,
            "midi_rec_stop": self._hook_midi_rec_stop,
            "midi_inject": self._hook_midi_inject,
            "mic_devices": self._hook_mic_devices,
            "mic_monitor": self._hook_mic_monitor,
            "mic_default_track_id": self._hook_mic_default_track_id,
            "mic_rec_start": self._hook_mic_rec_start,
            "mic_rec_stop": self._hook_mic_rec_stop,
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
        self._maybe_prewarm_midi_voice()
        return {"connected": True, "port_id": port.port_id, "name": port.name}

    def _hook_midi_preview(self, mode: str) -> dict[str, Any]:
        self._midi_preview_source = "synth" if mode == "synth" else "revolver"
        self._maybe_prewarm_midi_voice()
        v = self._active_voice()
        fx_spec = self._build_preview_fx_spec(include_pan_in_sig=True)
        is_w, cached_n, tot_n = self._wasm_audition.status_for_voice(
            v.payload if v is not None else None, fx_spec=fx_spec
        )
        return {
            "source": self._midi_preview_source,
            "voice_id": v.id if v is not None else "",
            "voice_name": _display_name(v) if v is not None else "",
            "wasm_live": is_w,
            "cached": cached_n,
            "target": tot_n,
            "preview_channel_key": "preview",
            "preview_channel_id": fx_spec["channel_id"] if fx_spec is not None else "",
            "preview_fx_count": fx_spec["fx_count"] if fx_spec is not None else 0,
            "preview_send_count": fx_spec["send_count"] if fx_spec is not None else 0,
            "preview_muted": bool(fx_spec["mute"]) if fx_spec is not None else False,
        }

    def _maybe_prewarm_midi_voice(self) -> None:
        fx_spec = self._build_preview_fx_spec(include_pan_in_sig=True)
        fx_sig = fx_spec["sig"] if fx_spec is not None else ()
        if self._midi_preview_source == "revolver":
            v = self._active_voice()
            if v is not None:
                is_w, _c, _t = self._wasm_audition.status_for_voice(v.payload, fx_spec=fx_spec)
                if is_w:
                    sig = ("wasm", v.id, v.content_hash, fx_sig)
                    if sig != self._midi_last_prewarmed_voice_sig:
                        self._midi_last_prewarmed_voice_sig = sig
                        self._wasm_audition.prewarm_voice(v.payload, fx_spec=fx_spec)
                    return
        # Built-in synth (or non-WASM voice) routed through `preview` Mixer FX chain (or Ring mode)
        if (fx_spec is not None and fx_spec["has_fx"]) or self._midi_preview_ring:
            sig = (BUILTIN_SYNTH_CARTRIDGE_ID, fx_sig)
            if sig != self._midi_last_prewarmed_voice_sig:
                self._midi_last_prewarmed_voice_sig = sig
                self._wasm_audition.prewarm_voice(
                    {"engine_id": BUILTIN_SYNTH_CARTRIDGE_ID}, fx_spec=fx_spec
                )

    def _toggle_preview_ring(self, ctx: Any | None = None, *, enabled: bool | None = None) -> bool:
        """Toggle `Preview` channel long-ring tail mode; turning OFF smoothly stops ringing tails."""
        new_val = (not self._midi_preview_ring) if enabled is None else bool(enabled)
        self._midi_preview_ring = new_val
        if new_val:
            self._maybe_prewarm_midi_voice()
        elif self.audio is not None:
            # Release all currently ringing sample preview voices cleanly over 80 ms
            self.audio.audition_sample_off(-1)
        if ctx is not None:
            try:
                ctx.toast("Preview Ring ON (full FX tails)" if new_val else "Preview Ring OFF (key release stops)")
            except Exception:
                pass
            self._render_studio(ctx)
        return new_val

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
            return max(0.0, float(self.audio.position_sec) * bpm / 60.0)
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
        self._midi_started_playback = False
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
                self._midi_started_playback = True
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
        started_pb = self._midi_started_playback
        self._midi_session = None
        self._midi_started_playback = False
        if sess is None:
            return {"recording": False, "phrase_id": "", "recorded_count": 0}
        end_beat = self._current_midi_beat()
        if started_pb and self.is_playing:
            try:
                self.stop_playback()
            except Exception:
                pass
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
        # 1. Instant zero-GIL live auditioning routed through Mixer `Key: preview` FX when present (< 10 ms!)
        if self.audio is not None:
            if ev.kind == "note_on" and ev.velocity > 0:
                fx_spec = self._build_preview_fx_spec(include_pan_in_sig=True)
                if fx_spec is not None and fx_spec["mute"]:
                    self._midi_perc_pitches.discard(int(ev.pitch))
                else:
                    vel_f = max(0.08, ev.velocity / 127.0)
                    gain_mult = (
                        10.0 ** ((float(fx_spec["gain_db"]) + float(fx_spec["master_gain_db"])) / 20.0)
                        if fx_spec is not None
                        else 1.0
                    )
                    eff_gain = max(0.01, min(2.5, vel_f * gain_mult))
                    played_sample = False
                    if self._midi_preview_source == "revolver":
                        v = self._active_voice()
                        if v is not None:
                            hit = self._wasm_audition.get_note_sample(v.payload, ev.pitch, fx_spec=fx_spec)
                            if hit is not None:
                                pcm, is_perc = hit
                                self.audio.audition_sample(pcm, gain=eff_gain, pitch=ev.pitch)
                                if is_perc:
                                    self._midi_perc_pitches.add(int(ev.pitch))
                                else:
                                    self._midi_perc_pitches.discard(int(ev.pitch))
                                played_sample = True
                    if not played_sample and ((fx_spec is not None and fx_spec["has_fx"]) or self._midi_preview_ring):
                        hit = self._wasm_audition.get_note_sample(
                            {"engine_id": BUILTIN_SYNTH_CARTRIDGE_ID}, ev.pitch, fx_spec=fx_spec
                        )
                        if hit is not None:
                            pcm, _is_perc = hit
                            self.audio.audition_sample(pcm, gain=eff_gain, pitch=ev.pitch)
                            self._midi_perc_pitches.discard(int(ev.pitch))
                            played_sample = True
                    if not played_sample:
                        self._midi_perc_pitches.discard(int(ev.pitch))
                        self.audio.audition_note_on(ev.pitch, velocity=min(1.5, eff_gain))
            elif ev.kind == "note_off" or (ev.kind == "note_on" and ev.velocity == 0):
                p_int = int(ev.pitch)
                if self._midi_preview_ring:
                    # Ring mode ON: let cached WASM/FX sample voices ring out their full Tape/Reverb tail!
                    self._midi_perc_pitches.discard(p_int)
                    self.audio.audition_note_off(p_int)
                elif p_int in self._midi_perc_pitches:
                    # Percussive WASM hit (Triangle / Drums / Marimba / Bell): let metallic shimmer ring out!
                    self._midi_perc_pitches.discard(p_int)
                else:
                    self.audio.audition_sample_off(p_int)
                    self.audio.audition_note_off(p_int)
        # 2. Capture into active recording session if armed
        sess = self._midi_session
        if sess is not None:
            sess.on_event(ev, self._current_midi_beat())
        self._midi_dirty_ui = True

    def _poll_live_io_ui(self) -> None:
        if self.midi.connected_port is not None or self.show_midi_modal:
            self._maybe_prewarm_midi_voice()
        if self._midi_dirty_ui:
            self._midi_dirty_ui = False
            self._push_notebook_update()
        elif self._midi_session is not None:
            self._mic_meter_tick += 1
            if self._mic_meter_tick % 3 == 0:
                self._push_notebook_update()
        if self.show_mic_modal and (self.mic.is_monitoring or self.mic.is_recording):
            self._mic_meter_tick += 1
            if self._mic_meter_tick % 2 == 0:
                self._push_notebook_update()

    # --- Mic Recording Hooks (`SPEC-050` / `WRK-054`) ---

    def _hook_mic_devices(self) -> list[dict[str, Any]]:
        self._mic_devices_cache = self.mic.list_devices()
        return [
            {"device_id": d.device_id, "name": d.name, "backend": d.backend}
            for d in self._mic_devices_cache
        ]

    def _hook_mic_monitor(self, enabled: bool, device_id: str) -> dict[str, Any]:
        self._mic_device_id = device_id or "default"
        if enabled:
            self.mic.start_monitor(self._mic_device_id)
        else:
            self.mic.stop_monitor()
        snap = self.mic.meter_snapshot()
        return {"monitoring": snap.monitoring, "device_id": snap.device_id, "peak_dbfs": snap.peak_dbfs}

    def _hook_mic_default_track_id(self) -> str:
        tr = self._active_track()
        return tr.id if tr is not None else ""

    def _hook_mic_rec_start(
        self,
        track_id: str,
        lane_id: str,
        beat: float | None,
        device_id: str,
        latency_ms: float,
        backing: bool,
        take_name: str,
    ) -> dict[str, Any]:
        self._mic_device_id = device_id or "default"
        self._mic_latency_ms = max(0.0, min(500.0, float(latency_ms)))
        self._mic_play_backing = bool(backing)
        start_b = float(beat) if beat is not None else 0.0
        if beat is None:
            if self._tr_loop_enabled and self._tr_loop_range is not None:
                start_b = float(self._tr_loop_range[0])
            elif self.audio is not None and self.audio.backend != "headless":
                start_b = max(0.0, float(self.audio.position_sec) * max(30.0, self._get_bpm()) / 60.0)
        self._mic_rec_meta = {
            "track_id": track_id,
            "lane_id": lane_id or self._mic_target_lane_id or self._tr_selected_lane_id or "",
            "start_beat": round(max(0.0, start_b), 4),
            "take_name": take_name,
            "backing": bool(backing),
        }
        self.mic.start_recording(device_id=self._mic_device_id, latency_ms=self._mic_latency_ms)
        if backing and not self.is_playing and self.audio is not None and self.audio.backend != "headless":
            try:
                self._start_playback(mode="track")
            except Exception:
                pass
        return {
            "recording": True,
            "device_id": self._mic_device_id,
            "latency_ms": self._mic_latency_ms,
            "track_id": track_id,
            "start_beat": self._mic_rec_meta["start_beat"],
        }

    def _hook_mic_rec_stop(self) -> dict[str, Any]:
        meta = self._mic_rec_meta or {}
        self._mic_rec_meta = None
        commit = self.mic.stop_recording_and_commit(self.controller.blob_store)
        if meta.get("backing") and self.is_playing and self.play_mode == "track":
            try:
                self.stop_playback()
            except Exception:
                pass
        if commit is None:
            return {"recording": False, "realization_id": "", "placed": False}

        g = self.controller.graph
        n_mic = sum(
            1
            for n in g.nodes(kind="realization")
            if str((n.payload.get("metrics") or {}).get("engine_id", "")) == "mic_record"
        )
        base_name = str(meta.get("take_name") or "Mic Take")
        disp = base_name if n_mic == 0 else f"{base_name} #{n_mic + 1}"
        real_payload = {
            "audio_sha256": commit.audio_sha256,
            "sample_rate": commit.sample_rate,
            "duration_sec": Decimal(f"{commit.duration_sec:.4f}"),
            "lead_in_sec": Decimal("0"),
            "tail_sec": Decimal("0"),
            "section_name": disp,
            "metrics": {
                "engine_id": "mic_record",
                "device": self._mic_device_id,
                "latency_ms": commit.latency_ms,
                "trimmed_frames": commit.trimmed_frames,
                "peak_dbfs": commit.peak_dbfs,
                "rms_dbfs": commit.rms_dbfs,
            },
        }
        created = self.controller.create_node({"kind": "realization", "name": disp, "label": disp, "payload": real_payload})
        rid = str(created["node"]["id"])
        self.selected_realization_id = rid

        # Automatically place on the target editable Track lane if available (NEG-01: never mutate derived Track)
        tid = str(meta.get("track_id") or "")
        start_b = float(meta.get("start_beat", 0.0))
        placed = False
        placed_lane = ""
        if tid and tid in g and g.get(tid).kind == "track" and g.get(tid).is_editable:
            tr = g.get(tid)
            tr_p = tr.payload_copy()
            lanes = list(tr_p.get("lanes") or [])
            want_lid = str(meta.get("lane_id") or "")
            if not any(str(ln.get("lane_id")) == want_lid for ln in lanes):
                want_lid = str(lanes[0]["lane_id"]) if lanes else "lane_mic"
                if not lanes:
                    lanes.append({"lane_id": want_lid, "name": "Mic / Vocal", "channel": "vocal", "mute": False, "solo": False})
                    tr_p["lanes"] = lanes
            clips = list(tr_p.get("clips") or [])
            clip_id = f"clip_mic_{len(clips) + 1}_{commit.audio_sha256[:6]}"
            clips.append(
                {
                    "clip_id": clip_id,
                    "lane_id": want_lid,
                    "source_node_id": rid,
                    "start_beat": Decimal(f"{start_b:.4f}".rstrip("0").rstrip(".") or "0"),
                    "gain_db": Decimal("0"),
                    "mute": False,
                    "label": disp,
                }
            )
            tr_p["clips"] = clips
            bpb = max(1.0, beats_per_bar(str(tr_p.get("time_sig") or "4/4")))
            dur_beats = commit.duration_sec * max(30.0, self._get_bpm()) / 60.0
            need_bars = float(max(1, int(math.ceil((start_b + dur_beats) / bpb))))
            cur_bars = float(tr_p.get("length_bars", 8.0))
            if need_bars > cur_bars:
                tr_p["length_bars"] = Decimal(f"{need_bars:g}")
            self.controller.update_node(tid, {"payload": tr_p})
            placed = True
            placed_lane = want_lid
            self._sync_live_audio_if_needed()

        return {
            "recording": False,
            "realization_id": rid,
            "audio_sha256": commit.audio_sha256,
            "wav_path": commit.wav_path,
            "duration_sec": commit.duration_sec,
            "trimmed_frames": commit.trimmed_frames,
            "latency_ms": commit.latency_ms,
            "track_id": tid,
            "lane_id": placed_lane,
            "start_beat": start_b,
            "placed": placed,
        }

    # --- Widget Handlers ---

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
            self._render_studio(ctx)

    # --- Live MIDI Popover Renderer (`z_layer=10`) ---

    def _render_midi_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        C = self.gesso.Color
        mw, mh = 516.0, 282.0
        mx = max(16.0, (vw - mw) * 0.5)
        my = max(92.0, vh - mh - 96.0)

        ov = self.gesso.ScreenCanvas()
        ctx.screen.hit_region("midi_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)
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
            rect=(mx + 92.0, my + 45.0, 332.0, 26.0),
            layer=10,
        )
        nb.button("btn_midi_rescan", "↻ Scan", accent=C.from_hex(0x334155), rect=(mx + 430.0, my + 45.0, 72.0, 26.0), layer=10)

        # Row 2: Live Preview Sound (Revolver Voice vs Built-in Synth) + Active Voice status
        v_cur = self._active_voice()
        pv_spec = self._build_preview_fx_spec(include_pan_in_sig=True)
        is_w, w_c, w_t = self._wasm_audition.status_for_voice(
            v_cur.payload if v_cur is not None else None, fx_spec=pv_spec
        )
        ov.text(mx + 14.0, my + 89.0, "Preview", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown(
            "midi_preview_sel", "",
            [("revolver", "Revolver Voice"), ("synth", "Built-in Synth")],
            value=self._midi_preview_source,
            rect=(mx + 92.0, my + 82.0, 152.0, 26.0),
            layer=10,
        )
        if self._midi_preview_source == "synth":
            if pv_spec is not None and pv_spec["has_fx"]:
                _, sc_c, sc_t = self._wasm_audition.status_for_voice(
                    {"engine_id": BUILTIN_SYNTH_CARTRIDGE_ID}, fx_spec=pv_spec
                )
                rdy_s = "ready" if sc_c >= sc_t and sc_t > 0 else f"warming {sc_c}/{sc_t}"
                v_stat_s = f"♪ Built-in Synth · FX {rdy_s}"
                v_stat_c = 0x34D399 if (sc_c >= sc_t and sc_t > 0) else 0x38BDF8
            else:
                v_stat_s = "C Audition Synth (< 10 ms)"
                v_stat_c = 0x94A3B8
        elif v_cur is not None and is_w:
            rdy_s = "ready" if w_c >= w_t and w_t > 0 else f"warming {w_c}/{w_t}"
            v_stat_s = f"♬ {_display_name(v_cur)} (WASM · {rdy_s})"
            v_stat_c = 0x34D399 if (w_c >= w_t and w_t > 0) else 0x38BDF8
        elif v_cur is not None:
            v_stat_s = f"♪ {_display_name(v_cur)} (Synth preview)"
            v_stat_c = 0xCBD5E1
        else:
            v_stat_s = "No Revolver voice selected"
            v_stat_c = 0x64748B
        ov.text(
            mx + 252.0, my + 89.0,
            self._trunc(v_stat_s, 250.0, 9.6, mono=True),
            font_size=9.6, mono=True, color=C.from_hex(v_stat_c),
        )

        # Row 2b: Mixer `preview` Routing Key Reminder & Quick FX Access
        ov.text(mx + 14.0, my + 121.0, "Mixer FX", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        if pv_spec is not None:
            pv_muted = bool(pv_spec["mute"])
            fx_n = int(pv_spec["fx_count"])
            sd_n = int(pv_spec["send_count"])
            if pv_muted:
                rt_s = f'→ key "preview" · MUTED'
                rt_border = 0xEF4444
                rt_txt = 0xFCA5A5
            else:
                parts: list[str] = []
                if fx_n > 0:
                    parts.append(f"{fx_n} FX")
                if sd_n > 0:
                    parts.append(f"{sd_n} send" if sd_n == 1 else f"{sd_n} sends")
                fx_desc = ", ".join(parts) if parts else "dry"
                rt_s = f'→ key "preview" · {fx_desc} ({pv_spec["gain_db"]:+.1f} dB)'
                rt_border = 0x14B8A6
                rt_txt = 0x5EEAD4
            pv_btn_lbl = "Open FX →"
            pv_btn_acc = 0x0F766E
        else:
            rt_s = 'Routes via Mixer key "preview" (add channel)'
            rt_border = 0x334155
            rt_txt = 0x94A3B8
            pv_btn_lbl = "+ Preview Ch"
            pv_btn_acc = 0x0284C7
        ov.rounded_rect(
            mx + 92.0, my + 114.0, 224.0, 24.0, corner_radius=5.0,
            fill=C.from_hex(0x0B1220), border_width=1.0, border_color=C.from_hex(rt_border),
        )
        ov.text(
            mx + 100.0, my + 120.0,
            self._trunc(rt_s, 210.0, 9.2, mono=True),
            font_size=9.2, mono=True, color=C.from_hex(rt_txt),
        )
        nb.button(
            "btn_midi_preview_ring",
            "∞ Ring ON" if self._midi_preview_ring else "∞ Ring",
            accent=C.from_hex(0x14B8A6 if self._midi_preview_ring else 0x334155),
            rect=(mx + 322.0, my + 114.0, 74.0, 24.0),
            layer=10,
        )
        nb.button(
            "btn_midi_preview_fx",
            pv_btn_lbl,
            accent=C.from_hex(pv_btn_acc),
            rect=(mx + 402.0, my + 114.0, 100.0, 24.0),
            layer=10,
        )

        # Row 3: Quantize + Mode
        ov.text(mx + 14.0, my + 157.0, "Quantize", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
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
            rect=(mx + 92.0, my + 150.0, 152.0, 26.0),
            layer=10,
        )
        ov.text(mx + 258.0, my + 157.0, "Mode", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown(
            "midi_mode_sel", "",
            [("overdub", "Overdub"), ("replace", "Replace")],
            value=self._midi_rec_mode,
            rect=(mx + 302.0, my + 150.0, 200.0, 26.0),
            layer=10,
        )

        # Row 4: Live Record Toggle + Status
        is_rec = self._midi_session is not None
        phr = self._active_phrase()
        rec_n = len(self._midi_session.completed_notes) + len(self._midi_session.active_notes) if is_rec else 0
        rec_lbl = f"■ Stop & Commit ({rec_n}n)" if is_rec else "● Record into Phrase"
        nb.button(
            "btn_midi_rec_toggle",
            rec_lbl,
            accent=C.from_hex(0xDC2626 if is_rec else 0x10B981),
            rect=(mx + 14.0, my + 188.0, 224.0, 30.0),
            layer=10,
        )
        target_lbl = (
            f"● REC · Beat {self._current_midi_beat():.1f} · {rec_n} note(s)"
            if is_rec
            else (f"Target: {_display_name(phr)}" if phr is not None else "Target: (no editable phrase)")
        )
        ov.text(
            mx + 248.0, my + 197.0,
            self._trunc(target_lbl, 252.0, 10.0, mono=True),
            font_size=10.0, mono=True, color=C.from_hex(0xFCA5A5 if is_rec else (0xFBBF24 if (phr and not phr.is_editable) else 0xCBD5E1)),
        )

        # Row 5: Live Monitor Bar (Held Keys + Sustain Pedal)
        ov.rounded_rect(
            mx + 14.0, my + 230.0, mw - 28.0, 38.0, corner_radius=6.0,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        held = self.midi.held_pitches
        held_s = " ".join(midi_name(p) for p in held[:10]) if held else "—"
        sus_s = " · PEDAL" if (self._midi_session is not None and self._midi_session.sustain_down) else ""
        conn_s = f"● {conn.name}" if conn is not None else "○ Disconnected (connect USB MIDI & Scan)"
        ov.text(
            mx + 22.0, my + 236.0,
            self._trunc(conn_s, mw - 44.0, 9.5, mono=True),
            font_size=9.5, mono=True, color=C.from_hex(0x34D399 if conn is not None else 0x94A3B8),
        )
        ov.text(
            mx + 22.0, my + 252.0,
            self._trunc(f"Held keys: {held_s}{sus_s}  ·  CC64 sustain supported", mw - 44.0, 9.5, mono=True),
            font_size=9.5, mono=True, color=C.from_hex(0x38BDF8 if held else 0x64748B),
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
        lane_opts = [(str(ln["lane_id"]), self._trunc(str(ln.get("name") or ln["lane_id"]), 130.0, 10.0)) for ln in lanes] or [("", "(New Mic Lane)")]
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
        ov.text(
            mx + 266.0, my + 188.0,
            self._trunc(tr_lbl, 250.0, 10.0, mono=True),
            font_size=10.0, mono=True, color=C.from_hex(0xFBBF24 if (tr and not tr.is_editable) else 0xCBD5E1),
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
