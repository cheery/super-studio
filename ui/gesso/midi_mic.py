"""Live MIDI Controller Input (`SPEC-049` / `WRK-029`) and Live Mic Capture (`WRK-054`) Gesso mixin."""
from __future__ import annotations

from core.instrument_ranges import pitch_label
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
from core.kinds import bar_to_start_beat, beat_to_bar_and_offset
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


from .midi_mic_modals import GessoMidiMicModalsMixin


class GessoMidiMicMixin(GessoMidiMicModalsMixin):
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
        self._midi_vel_to_vol: bool = False  # True -> convert recorded MIDI velocities into explicit `volume` Note Shells!
        self._midi_split_name: str = ""
        self._midi_split_pause_sec: float = 2.0
        self._midi_split_active: dict[str, Any] | None = None
        self._midi_session: MidiRecordingSession | None = None
        self._midi_started_playback: bool = False
        self._midi_rec_start_mono: float = 0.0
        self._midi_rec_start_beat: float = 0.0
        self._midi_rec_phrase_beats: float = 0.0
        self._midi_rec_count_in_beats: int = 4
        self._midi_in_turnaround: bool = False
        self._midi_ports_cache: list[MidiPortInfo] = []
        self._midi_port_scroll: int = 0
        self._midi_dirty_ui: bool = False
        self._midi_beat_override: float | None = None

        # Live MIDI CC-Learn, Mod Wheel, Pitch Bend & Automation Curves (`SPEC-054` / `WRK-057`)
        self._midi_bindings: list[MidiCCBinding] = []
        self._midi_bind_scroll: int = 0
        self._midi_bindings_dir: Path | None = None
        self._midi_learn_armed: dict[str, Any] | None = None
        self._midi_cc_rec_session: MidiCCRecordingSession | None = None
        self._midi_phrase_cc_session: MidiCCRecordingSession | None = None
        self._midi_cc_started_playback: bool = False
        self._midi_cc_rec_start_mono: float = 0.0
        self._midi_sustain_live_down: bool = False
        self._midi_sustain_live_held: set[int] = set()
        self._midi_pending_mixer_edits: dict[tuple[str, str], float] = {}
        self._midi_mixer_dirty_at: float = 0.0
        self._ensure_midi_bindings_loaded()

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
            "midi_learn": self._hook_midi_learn,
            "midi_learn_cancel": self._hook_midi_learn_cancel,
            "midi_unlearn": self._hook_midi_unlearn,
            "midi_bindings": self._hook_midi_bindings,
            "midi_default_track_id": self._hook_mic_default_track_id,
            "midi_cc_rec_start": self._hook_midi_cc_rec_start,
            "midi_cc_rec_stop": self._hook_midi_cc_rec_stop,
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

    def _hook_midi_connect(self, target: str, mode: str = "replace") -> dict[str, Any]:
        port = self.midi.connect(target, mode=mode)
        self._midi_ports_cache = self.midi.list_ports()
        conns = self.midi.connected_ports
        ports_d = [{"port_id": p.port_id, "name": p.name} for p in conns]
        if not conns:
            return {"connected": False, "port_id": "", "name": "", "ports": [], "count": 0}
        self._maybe_prewarm_midi_voice()
        first = port if port is not None else conns[0]
        return {"connected": True, "port_id": first.port_id, "name": first.name, "ports": ports_d, "count": len(conns)}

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
            if self._prewarm_sampler_midi(fx_spec):
                return
            v = self._active_voice()
            vp_eff = self._effective_voice_payload_with_tuning(v)
            if v is not None and vp_eff is not None:
                is_w, _c, _t = self._wasm_audition.status_for_voice(vp_eff, fx_spec=fx_spec)
                if is_w:
                    t_tbl = self._active_tuning_table(v)
                    sig = ("wasm", v.id, v.content_hash, t_tbl.signature() if t_tbl else "12tet", fx_sig)
                    if sig != self._midi_last_prewarmed_voice_sig:
                        self._midi_last_prewarmed_voice_sig = sig
                        self._wasm_audition.prewarm_voice(vp_eff, fx_spec=fx_spec)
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
        if s in ("off", "none", "raw", "0", "smart"):
            return None
        if s == "snap":
            return max(0.0625, float(self.snap_beats or 0.25))
        return max(0.0625, float(s))

    def _current_midi_beat(self) -> float:
        if self._midi_beat_override is not None:
            return max(0.0, float(self._midi_beat_override))
        if getattr(self, "_midi_waiting_first_note", False):
            return 0.0
        bpm = max(30.0, float(self._get_bpm()))
        if (self._midi_quantize.strip().lower() == "smart" or self._midi_split_active is not None) and self._midi_session is not None:
            elapsed = max(0.0, time.monotonic() - self._midi_rec_start_mono)
            return self._midi_rec_start_beat + elapsed * bpm / 60.0
        if self.is_playing and self.audio is not None and self.audio.backend != "headless":
            return max(0.0, float(self.audio.position_sec) * bpm / 60.0)
        elapsed = max(0.0, time.monotonic() - self._midi_rec_start_mono)
        return self._midi_rec_start_beat + elapsed * bpm / 60.0

    def _midi_rec_turnaround_state(self, raw_beat: float | None = None) -> tuple[bool, int, float]:
        """Return `(in_count_in, click_1_to_N, clamped_phrase_beat)` for the 4-beat metronome loop turnaround."""
        rb = self._current_midi_beat() if raw_beat is None else max(0.0, float(raw_beat))
        if (
            self._midi_session is None
            or self._midi_rec_phrase_beats <= 0.0
            or self._midi_rec_count_in_beats <= 0
            or self._midi_beat_override is not None
        ):
            return False, 0, rb
        if rb >= self._midi_rec_phrase_beats:
            ci_off = rb - self._midi_rec_phrase_beats
            click_num = min(self._midi_rec_count_in_beats, max(1, int(ci_off) + 1))
            return True, click_num, self._midi_rec_phrase_beats
        return False, 0, rb

    def _midi_close_pass_notes_at_end(self, end_beat: float) -> None:
        """Close any MIDI notes still held when crossing into the 4-beat turnaround so they never wrap/corrupt."""
        sess = self._midi_session
        if sess is None:
            return
        eb = max(0.0, float(end_beat))
        for p, (st_b, vel) in list(sess.active_notes.items()):
            sess._finalize_note(p, st_b, vel, max(eb, st_b + 0.125))
        sess.active_notes.clear()
        for p, (st_b, vel) in list(sess.sustained_notes.items()):
            sess._finalize_note(p, st_b, vel, max(eb, st_b + 0.125))
        sess.sustained_notes.clear()

    def _hook_midi_rec_start(
        self, phrase_id: str, raw_q: str, mode: str, split_name: str = "", pause_sec: float = 2.0
    ) -> dict[str, Any]:
        q_beats = self._resolve_midi_quant_beats(raw_q)
        phr = self.controller.graph.get(phrase_id) if (phrase_id and phrase_id in self.controller.graph) else self._active_phrase()
        ts = self._phrase_time_sig(phr) if phr is not None else "4/4"
        is_split = bool(split_name.strip())
        is_smart = raw_q.strip().lower() == "smart"
        self._midi_quantize = raw_q
        self._midi_rec_mode = mode
        self._midi_rec_start_mono = time.monotonic()
        self._midi_rec_start_beat = 0.0
        self._midi_split_active = (
            {"name": split_name.strip(), "pause_sec": float(pause_sec), "raw_q": raw_q, "q_beats": q_beats}
            if is_split
            else None
        )
        if is_split:
            self._midi_split_name = split_name.strip()
            self._midi_split_pause_sec = float(pause_sec)
        self._midi_waiting_first_note = is_smart or is_split
        bpb = self._phrase_bpb(phr) if phr is not None else 4.0
        lead_b = self._phrase_lead_beats(phr) if phr is not None else 0.0
        tail_b = self._phrase_tail_beats(phr) if phr is not None else 0.0
        p_bars = float(phr.payload.get("length_bars", 4.0)) if phr is not None else 4.0
        self._midi_rec_phrase_beats = 0.0 if (is_smart or is_split) else max(bpb, lead_b + p_bars * bpb + tail_b)
        self._midi_rec_count_in_beats = 0 if (is_smart or is_split) else 4
        self._midi_in_turnaround = False
        self._midi_started_playback = False
        self._midi_session = MidiRecordingSession(
            phrase_id="" if is_split else phrase_id,
            quantize_beats=None if is_split else q_beats,
            mode="replace" if is_split else mode,
            time_sig=ts,
        )
        # Companion phrase CC recorder (`SPEC-057` / `WRK-064`): captures Mod Wheel & learned WASM knobs in the same pass!
        self._midi_phrase_cc_session = MidiCCRecordingSession(track_id=phrase_id or "jam_split")
        # Smart Rubato & Split Jam wait silently until the first key is pressed (no click / no premature sweep!).
        if not (is_smart or is_split) and self.audio is not None and self.audio.backend != "headless":
            if not self.is_playing:
                try:
                    bpm = max(30.0, float(self._get_bpm()))
                    ci_start_frame = int(round(self._midi_rec_phrase_beats * 60.0 / bpm * self.audio.sample_rate))
                    self._midi_in_turnaround = True
                    self._set_pr_left_beat(self._pr_min_beat())
                    self._start_playback(mode="melody", start_frame=ci_start_frame)
                    self._midi_started_playback = True
                except Exception:
                    pass
            elif self.play_mode == "melody":
                try:
                    self._live_melody_sig = None
                    self._warm_melody_sig = None
                    self._sync_audio_for_melody(preserve_position=True)
                except Exception:
                    pass
        return {
            "recording": True,
            "phrase_id": "" if is_split else phrase_id,
            "split_mode": is_split,
            "split_name": split_name.strip() if is_split else "",
            "pause_sec": float(pause_sec) if is_split else 0.0,
            "quantize": raw_q,
            "quantize_beats": q_beats,
            "mode": mode,
            "turnaround_beats": self._midi_rec_count_in_beats,
        }

    def _hook_midi_rec_stop(self) -> dict[str, Any]:
        sess = self._midi_session
        cc_sess = self._midi_phrase_cc_session
        split_meta = self._midi_split_active
        started_pb = self._midi_started_playback
        phr_b_limit = self._midi_rec_phrase_beats
        raw_end = self._current_midi_beat()
        end_beat = (
            min(raw_end, phr_b_limit)
            if (self._midi_beat_override is None and phr_b_limit > 0.0 and raw_end > phr_b_limit)
            else raw_end
        )
        self._midi_session = None
        self._midi_phrase_cc_session = None
        self._midi_split_active = None
        self._midi_started_playback = False
        self._midi_waiting_first_note = False
        self._midi_rec_phrase_beats = 0.0
        self._midi_in_turnaround = False
        self._live_melody_sig = None
        self._warm_melody_sig = None
        if sess is None:
            return {"recording": False, "phrase_id": "", "recorded_count": 0, "curves_created": 0, "curve_ids": []}
        if started_pb and self.is_playing:
            try:
                self.stop_playback()
            except Exception:
                pass
        elif self.is_playing and self.play_mode == "melody" and self.audio is not None:
            try:
                self._sync_audio_for_melody(preserve_position=True)
            except Exception:
                pass
        if split_meta is not None:
            from engine.midi_input import commit_split_midi_jam

            out_sp = commit_split_midi_jam(
                self.controller,
                sess,
                end_beat=end_beat,
                bpm=self._get_bpm(),
                split_name=str(split_meta["name"]),
                pause_sec=float(split_meta["pause_sec"]),
                raw_quantize=str(split_meta["raw_q"]),
                quantize_beats=split_meta["q_beats"],
                vel_to_vol=bool(getattr(self, "_midi_vel_to_vol", False)),
                cc_session=cc_sess,
            )
            if out_sp.get("created_phrase_ids"):
                self._sync_live_audio_if_needed()
            return out_sp
        from engine.midi_input import commit_single_midi_phrase

        out_single = commit_single_midi_phrase(
            self.controller,
            sess,
            end_beat=end_beat,
            bpm=self._get_bpm(),
            raw_quantize=self._midi_quantize,
            vel_to_vol=bool(getattr(self, "_midi_vel_to_vol", False)),
            cc_session=cc_sess,
        )
        if out_single.get("recorded_count", 0) > 0 or out_single.get("curves_created", 0) > 0:
            self._sync_live_audio_if_needed()
        return out_single

    def _hook_midi_inject(
        self,
        kind: str,
        pitch: int,
        vel: int,
        cc: int,
        value: int,
        beat_override: float | None,
        channel: int = 0,
    ) -> dict[str, Any]:
        ev = MidiEvent(
            kind=kind,
            pitch=int(pitch),
            velocity=int(vel),
            channel=max(0, min(15, int(channel))),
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
            "cc": cc,
            "value": value,
            "held": list(self.midi.held_pitches),
            "recording": self._midi_session is not None,
            "cc_recording": self._midi_cc_rec_session is not None,
            "armed": dict(self._midi_learn_armed) if self._midi_learn_armed else None,
        }

    # --- MIDI CC-Learn, Persistent Bindings & Curve Automation (`SPEC-054` / `WRK-057`) ---

    def _midi_bindings_path(self) -> Path:
        return Path(self.controller.project_dir) / "midi_bindings.json"

    def _ensure_midi_bindings_loaded(self) -> None:
        cur_dir = Path(self.controller.project_dir).resolve()
        if self._midi_bindings_dir != cur_dir:
            self._midi_bindings_dir = cur_dir
            self._midi_bindings = load_midi_bindings_file(self._midi_bindings_path())
            self._midi_learn_armed = None
            self._midi_cc_rec_session = None

    def _persist_midi_bindings(self) -> None:
        self._midi_bindings_dir = Path(self.controller.project_dir).resolve()
        save_midi_bindings_file(self._midi_bindings_path(), self._midi_bindings)

    def _binding_for_target(self, target_kind: str, node_id: str, param: str) -> MidiCCBinding | None:
        self._ensure_midi_bindings_loaded()
        for b in self._midi_bindings:
            if b.target_kind == target_kind and b.node_id == node_id and b.param == param:
                return b
        return None

    def _is_midi_learn_armed_for(self, target_kind: str, node_id: str, param: str) -> bool:
        a = self._midi_learn_armed
        return bool(a and a.get("target_kind") == target_kind and a.get("node_id") == node_id and a.get("param") == param)

    def _midi_learn_context_items_for_decimal(self, node: Node) -> list[tuple[str, str, int]]:
        """Return `◎ Learn MIDI CC` context-menu actions when right-clicking a Mixer gain/pan decimal node."""
        g = self.controller.graph
        items: list[tuple[str, str, int]] = []
        for ch in g.nodes(kind="mix_channel"):
            if str(ch.payload.get("gain_node_id") or "") == node.id:
                items.append((
                    f"◎ Learn MIDI CC ({_display_name(ch)[:14]} Gain)",
                    format_command("midi.learn", "mixer_gain", ch.id, "gain_db"),
                    0x06B6D4,
                ))
            elif str(ch.payload.get("pan_node_id") or "") == node.id:
                items.append((
                    f"◎ Learn MIDI CC ({_display_name(ch)[:14]} Pan)",
                    format_command("midi.learn", "mixer_pan", ch.id, "pan"),
                    0x06B6D4,
                ))
        for bd in g.nodes(kind="mix_board"):
            if str(bd.payload.get("gain_node_id") or "") == node.id:
                items.append((
                    "◎ Learn MIDI CC (Master Gain)",
                    format_command("midi.learn", "mixer_master_gain", bd.id, "gain_db"),
                    0x06B6D4,
                ))
        return items

    def _resolve_midi_target_spec(
        self,
        target_kind: str,
        node_id: str,
        param: str,
        *,
        min_val: float | None = None,
        max_val: float | None = None,
        step: float | None = None,
        label: str = "",
    ) -> dict[str, Any]:
        g = self.controller.graph
        node = g.get(node_id) if node_id in g else None
        lo, hi, st = 0.0, 1.0, 0.01
        disp = label.strip()
        if target_kind == "voice_knob":
            k_id = param[5:] if param.startswith("knob.") else param
            k_lbl = k_id
            if node is not None and node.kind == "voice":
                cart = self._active_wasm_cartridge(node)
                if cart is not None:
                    for kd in cart.knobs:
                        if kd.id == k_id:
                            lo, hi, st = float(kd.min_val), float(kd.max_val), float(kd.step or 0.01)
                            k_lbl = kd.label
                            break
                if not disp:
                    disp = f"{_display_name(node)} · {k_lbl}"
            param = f"knob.{k_id}"
        elif target_kind == "mixer_gain":
            lo, hi, st = -36.0, 6.0, 0.25
            if not disp and node is not None:
                disp = f"{_display_name(node)} Gain"
            param = "gain_db"
        elif target_kind == "mixer_pan":
            lo, hi, st = -1.0, 1.0, 0.02
            if not disp and node is not None:
                disp = f"{_display_name(node)} Pan"
            param = "pan"
        elif target_kind == "mixer_master_gain":
            lo, hi, st = -36.0, 6.0, 0.25
            if not disp:
                disp = "Master Gain"
            param = "gain_db"
        elif target_kind == "fx_param":
            # param is `<mod_idx>:<param_key>` (e.g. `0:knob.wet` or `1:threshold_db`)
            if ":" in param:
                mi_s, pkey = param.split(":", 1)
                mi = int(mi_s)
            else:
                mi, pkey = 0, param
            if node is not None and node.kind == "fx_chain":
                mods = list(node.payload.get("modules") or ())
                if 0 <= mi < len(mods):
                    mod = mods[mi]
                    if str(mod.get("type", "")).lower() == "wasm_fx" and pkey.startswith("knob."):
                        kid = pkey[5:]
                        cid = str(mod.get("cartridge_id") or "")
                        fx_cart = next((c for c in self._get_wasm_fx_cartridges() if c.id == cid), None)
                        if fx_cart is not None:
                            for kd in fx_cart.knobs:
                                if kd.id == kid:
                                    lo, hi, st = float(kd.min_val), float(kd.max_val), float(kd.step or 0.01)
                                    if not disp:
                                        disp = f"{fx_cart.name} · {kd.label}"
                                    break
                    if not disp:
                        disp = f"{_display_name(node)} #{mi} · {pkey}"
            param = f"{mi}:{pkey}"
        return {
            "target_kind": target_kind,
            "node_id": node_id,
            "param": param,
            "min_val": float(lo if min_val is None else min_val),
            "max_val": float(hi if max_val is None else max_val),
            "step": float(st if step is None else step),
            "label": disp or f"{node_id} · {param}",
        }

    def _hook_midi_learn(
        self,
        target_kind: str,
        node_id: str,
        param: str,
        source_kind: str | None,
        cc: int | None,
        channel: int,
        min_val: float | None,
        max_val: float | None,
        step: float | None,
        invert: bool,
        label: str,
    ) -> dict[str, Any]:
        self._ensure_midi_bindings_loaded()
        spec = self._resolve_midi_target_spec(
            target_kind, node_id, param, min_val=min_val, max_val=max_val, step=step, label=label
        )
        spec["channel"] = int(channel)
        spec["invert"] = bool(invert)
        if source_kind is None:
            self._midi_learn_armed = spec
            self._midi_dirty_ui = True
            return {"armed": True, **spec}
        binding = self._commit_midi_binding(spec, source_kind, int(cc if cc is not None else -1), int(channel))
        return {"armed": False, "binding": binding.to_dict(), "source_label": binding.source_label(), "label": binding.label}

    def _commit_midi_binding(
        self, spec: Mapping[str, Any], source_kind: str, cc: int, channel: int
    ) -> MidiCCBinding:
        tk = str(spec["target_kind"])
        nid = str(spec["node_id"])
        prm = str(spec["param"])
        # Replace any previous binding for the exact same target so re-learning stays clean
        self._midi_bindings = [
            b for b in self._midi_bindings if not (b.target_kind == tk and b.node_id == nid and b.param == prm)
        ]
        safe_prm = "".join(ch if ch.isalnum() else "_" for ch in prm)
        bid = f"cc_{source_kind}_{cc}_{nid}_{safe_prm}"
        binding = MidiCCBinding(
            binding_id=bid,
            source_kind=source_kind,
            cc=int(cc),
            channel=int(channel),
            target_kind=tk,
            node_id=nid,
            param=prm,
            min_val=float(spec["min_val"]),
            max_val=float(spec["max_val"]),
            step=float(spec.get("step", 0.0)),
            invert=bool(spec.get("invert", False)),
            label=str(spec.get("label") or f"{nid} · {prm}"),
        )
        self._midi_bindings.append(binding)
        self._persist_midi_bindings()
        self._midi_learn_armed = None
        self._midi_dirty_ui = True
        return binding

    def _hook_midi_learn_cancel(self) -> dict[str, Any]:
        was = self._midi_learn_armed is not None
        self._midi_learn_armed = None
        self._midi_dirty_ui = True
        return {"cancelled": was}

    def _hook_midi_unlearn(self, target: str) -> dict[str, Any]:
        self._ensure_midi_bindings_loaded()
        before = len(self._midi_bindings)
        t = target.strip().lower()
        if t in ("all", "*"):
            self._midi_bindings = []
        else:
            self._midi_bindings = [
                b for b in self._midi_bindings
                if b.binding_id.lower() != t and b.source_label(short=True).lower() != t
            ]
        removed = before - len(self._midi_bindings)
        if removed > 0:
            self._persist_midi_bindings()
        self._midi_dirty_ui = True
        return {"removed": removed, "remaining": len(self._midi_bindings)}

    def _hook_midi_bindings(self) -> dict[str, Any]:
        self._ensure_midi_bindings_loaded()
        return {
            "bindings": [b.to_dict() for b in self._midi_bindings],
            "armed": dict(self._midi_learn_armed) if self._midi_learn_armed else None,
            "cc_recording": self._midi_cc_rec_session is not None,
        }

    def _current_midi_cc_beat(self) -> float:
        if self._midi_beat_override is not None:
            return max(0.0, float(self._midi_beat_override))
        bpm = max(30.0, float(self._get_bpm()))
        if self.is_playing and self.audio is not None and self.audio.backend != "headless":
            return max(0.0, float(self.audio.position_sec) * bpm / 60.0)
        elapsed = max(0.0, time.monotonic() - self._midi_cc_rec_start_mono)
        return elapsed * bpm / 60.0

    def _hook_midi_cc_rec_start(self, track_id: str) -> dict[str, Any]:
        self._midi_cc_rec_start_mono = time.monotonic()
        self._midi_cc_started_playback = False
        self._midi_cc_rec_session = MidiCCRecordingSession(track_id=track_id)
        if not self.is_playing and self.audio is not None and self.audio.backend != "headless":
            try:
                self._start_playback(mode="track")
                self._midi_cc_started_playback = True
            except Exception:
                pass
        self._midi_dirty_ui = True
        return {"cc_recording": True, "track_id": track_id}

    def _hook_midi_cc_rec_stop(self) -> dict[str, Any]:
        sess = self._midi_cc_rec_session
        started_pb = self._midi_cc_started_playback
        self._midi_cc_rec_session = None
        self._midi_cc_started_playback = False
        if started_pb and self.is_playing:
            try:
                self.stop_playback()
            except Exception:
                pass
        if sess is None:
            return {"cc_recording": False, "track_id": "", "curves_created": 0, "curve_ids": []}
        g = self.controller.graph
        if sess.track_id not in g or g.get(sess.track_id).kind != "track" or not g.get(sess.track_id).is_editable:
            return {"cc_recording": False, "track_id": sess.track_id, "curves_created": 0, "curve_ids": []}
        streams = sess.finish()
        if not streams:
            return {"cc_recording": False, "track_id": sess.track_id, "curves_created": 0, "curve_ids": []}

        # Commit all simplified `curve` nodes + non-overlapping `track.automations` splice in ONE atomic Undo step!
        undo_before = len(g._undo_stack)
        tr = g.get(sess.track_id)
        tr_p = tr.payload_copy()
        autos = list(tr_p.get("automations") or ())
        lanes = list(tr_p.get("lanes") or ())
        auto_lane_id = next((str(ln.get("lane_id")) for ln in lanes if str(ln.get("default_channel") or "") == "master"), "")
        if not auto_lane_id and lanes:
            auto_lane_id = str(lanes[-1].get("lane_id") or "")

        created_ids: list[str] = []
        raw_total = 0
        kept_total = 0
        for idx, st in enumerate(streams):
            raw_total += int(st["raw_count"])
            kept_total += len(st["points"])
            c_name = f"MIDI CC: {st['label']}"
            c_node = g.create_node(
                "curve",
                {
                    "target_param": st["param"],
                    "unit": st["unit"],
                    "points": st["points"],
                },
                name=c_name,
                label=c_name,
            )
            created_ids.append(c_node.id)
            auto_id = f"auto_cc_{c_node.id}_{idx}"
            new_auto: dict[str, Any] = {
                "auto_id": auto_id,
                "curve_node_id": c_node.id,
                "channel": st["channel"],
                "param": st["param"],
                "start_beat": Decimal(f"{st['start_beat']:.4f}".rstrip("0").rstrip(".") or "0"),
                "duration_beats": Decimal(f"{max(0.25, st['duration_beats']):.4f}".rstrip("0").rstrip(".") or "0.25"),
                "label": c_name,
            }
            if auto_lane_id:
                new_auto["lane_id"] = auto_lane_id
            autos = splice_track_automation(autos, new_auto)

        tr_p["automations"] = autos
        g.update_node(sess.track_id, payload=tr_p)
        while len(g._undo_stack) > undo_before + 1:
            g._undo_stack.pop()
        self.controller._save()
        self._sync_live_audio_if_needed()
        self._midi_dirty_ui = True
        return {
            "cc_recording": False,
            "track_id": sess.track_id,
            "curves_created": len(created_ids),
            "curve_ids": created_ids,
            "raw_samples": raw_total,
            "simplified_points": kept_total,
        }

    def _stage_midi_mixer_edit(self, target_kind: str, node_id: str, val: float) -> None:
        """Apply `< 0.1 ms` live C Mixer change and coalesce graph Undo commits cleanly."""
        g = self.controller.graph
        if node_id not in g:
            return
        node = g.get(node_id)
        if self.audio is not None:
            if target_kind == "mixer_master_gain":
                self.audio.set_master_gain_db(val)
            elif target_kind == "mixer_gain":
                ck = str(node.payload.get("channel_key") or node.id)
                self.audio.set_channel_gain_db(ck, val)
            elif target_kind == "mixer_pan":
                ck = str(node.payload.get("channel_key") or node.id)
                self.audio.set_channel_pan(ck, val)
        if self._meter_thread is None:
            if target_kind in ("mixer_gain", "mixer_master_gain"):
                self.run_command(format_command("mixer.set_gain", node_id, round(val, 2)), toast=False)
            elif target_kind == "mixer_pan":
                self.run_command(format_command("mixer.set_pan", node_id, round(val, 3)), toast=False)
            return
        with self.controller._lock:
            self._midi_pending_mixer_edits[(target_kind, node_id)] = val
            self._midi_mixer_dirty_at = time.monotonic()

    def _flush_midi_mixer_edits(self, *, force: bool = False) -> int:
        if not self._midi_pending_mixer_edits:
            return 0
        if not force and (time.monotonic() - self._midi_mixer_dirty_at) < 0.18:
            return 0
        with self.controller._lock:
            items = list(self._midi_pending_mixer_edits.items())
            self._midi_pending_mixer_edits.clear()
        committed = 0
        for (tk, nid), val in items:
            if nid not in self.controller.graph:
                continue
            cmd = (
                format_command("mixer.set_pan", nid, round(val, 3))
                if tk == "mixer_pan"
                else format_command("mixer.set_gain", nid, round(val, 2))
            )
            if self.run_command(cmd, toast=False, from_worker=True).ok:
                committed += 1
        return committed

    def _apply_midi_binding(self, b: MidiCCBinding, val: float, beat: float) -> None:
        g = self.controller.graph
        if b.node_id not in g:
            return
        node = g.get(b.node_id)
        rec_ch = "master"
        rec_param = b.param
        rec_unit = ""
        if b.target_kind == "voice_knob":
            if node.kind == "voice" and node.is_editable:
                self._stage_wasm_slider_change(node.id, b.param, round(val, 3))
                rec_ch = f"voice:{node.id}"
                rec_param = b.param
        elif b.target_kind in ("mixer_gain", "mixer_pan", "mixer_master_gain"):
            self._stage_midi_mixer_edit(b.target_kind, node.id, val)
            rec_ch = "master" if b.target_kind == "mixer_master_gain" else str(node.payload.get("channel_key") or node.id)
            rec_param = "pan" if b.target_kind == "mixer_pan" else "gain_db"
            rec_unit = "pan" if b.target_kind == "mixer_pan" else "dB"
        elif b.target_kind == "fx_param":
            if node.kind == "fx_chain" and node.is_editable and ":" in b.param:
                mi_s, pkey = b.param.split(":", 1)
                self._stage_fx_slider_change(node.id, int(mi_s), pkey, round(val, 3))
                rec_ch = f"fx:{node.id}"
                rec_param = b.param
        cc_sess = self._midi_cc_rec_session
        if cc_sess is not None:
            cc_sess.record_sample(
                channel_key=rec_ch,
                target_param=rec_param,
                unit=rec_unit,
                beat=beat,
                value=val,
                min_val=b.min_val,
                max_val=b.max_val,
                label=b.label,
            )
        p_cc_sess = self._midi_phrase_cc_session
        if p_cc_sess is not None and b.target_kind == "voice_knob":
            p_cc_sess.record_sample(
                channel_key="phrase",
                target_param=rec_param,
                unit=rec_unit,
                beat=self._current_midi_beat(),
                value=val,
                min_val=b.min_val,
                max_val=b.max_val,
                label=b.label,
            )

    def _apply_default_midi_cc(self, ev: MidiEvent, beat: float) -> None:
        """Zero-setup musical CC defaults when no explicit MIDI Learn binding matched."""
        if ev.kind != "cc":
            return
        cc_num = int(ev.cc)
        norm = normalize_midi_value("cc", ev.value)
        if cc_num == 1:
            # CC 1 Mod Wheel -> drive active WASM cartridge's primary expressive timbre knob!
            v = self._active_voice()
            if v is not None and v.is_editable and str(v.payload.get("engine_id", "")) == "wasm_synth":
                cart = self._active_wasm_cartridge(v)
                if cart is not None and cart.knobs:
                    pref = ("cutoff", "shimmer", "tear", "brightness", "drive_knob", "morph", "vibrato", "resonance")
                    chosen = next((kd for p in pref for kd in cart.knobs if kd.id == p), cart.knobs[0])
                    val = map_midi_to_param(norm, chosen.min_val, chosen.max_val, step=chosen.step or 0.01)
                    self._stage_wasm_slider_change(v.id, f"knob.{chosen.id}", round(val, 3))
                    if self._midi_cc_rec_session is not None:
                        self._midi_cc_rec_session.record_sample(
                            channel_key=f"voice:{v.id}",
                            target_param=f"knob.{chosen.id}",
                            unit="",
                            beat=beat,
                            value=val,
                            min_val=chosen.min_val,
                            max_val=chosen.max_val,
                            label=f"{_display_name(v)} · {chosen.label}",
                        )
                    if self._midi_phrase_cc_session is not None:
                        self._midi_phrase_cc_session.record_sample(
                            channel_key="phrase",
                            target_param=f"knob.{chosen.id}",
                            unit="",
                            beat=self._current_midi_beat(),
                            value=val,
                            min_val=chosen.min_val,
                            max_val=chosen.max_val,
                            label=chosen.label,
                        )
        elif cc_num in (7, 11):
            # CC 7 Volume / CC 11 Expression -> preview Mixer channel gain (when present)
            pv = self._preview_mixer_channel()
            if pv is not None:
                db = map_midi_to_param(norm, -24.0, 3.0, step=0.25)
                self._stage_midi_mixer_edit("mixer_gain", pv.id, db)
                if self._midi_cc_rec_session is not None:
                    self._midi_cc_rec_session.record_sample(
                        channel_key="preview",
                        target_param="gain_db",
                        unit="dB",
                        beat=beat,
                        value=db,
                        min_val=-24.0,
                        max_val=3.0,
                        label="Preview Gain",
                    )
        elif cc_num == 10:
            # CC 10 Pan -> preview Mixer channel pan (when present)
            pv = self._preview_mixer_channel()
            if pv is not None:
                pan = map_midi_to_param(norm, -1.0, 1.0, step=0.02)
                self._stage_midi_mixer_edit("mixer_pan", pv.id, pan)
                if self._midi_cc_rec_session is not None:
                    self._midi_cc_rec_session.record_sample(
                        channel_key="preview",
                        target_param="pan",
                        unit="pan",
                        beat=beat,
                        value=pan,
                        min_val=-1.0,
                        max_val=1.0,
                        label="Preview Pan",
                    )

    def _handle_midi_cc_event(self, ev: MidiEvent) -> None:
        self._ensure_midi_bindings_loaded()
        beat = self._current_midi_cc_beat()
        # 1. Interactive MIDI Learn capture!
        if self._midi_learn_armed is not None:
            spec = dict(self._midi_learn_armed)
            ch_cfg = int(spec.get("channel", -1))
            bind = self._commit_midi_binding(spec, ev.kind, int(ev.cc), ch_cfg)
            self._apply_midi_binding(bind, bind.map_raw(ev.value), beat)
            try:
                self.notebook.push_toast(f"◎ Bound {bind.source_label()} → {bind.label}")
            except Exception:
                pass
            return
        # 2. Dispatch all matching learned bindings
        matched = [b for b in self._midi_bindings if b.matches_event(ev.kind, int(ev.cc), int(ev.channel))]
        if matched:
            for b in matched:
                self._apply_midi_binding(b, b.map_raw(ev.value), beat)
            return
        # 3. Musical zero-setup defaults (CC1 Mod Wheel, CC7/11 Vol/Expr, CC10 Pan)
        self._apply_default_midi_cc(ev, beat)

    def _on_midi_event(self, ev: MidiEvent) -> None:
        # 0. Capture into active recording session FIRST (`BUG-101`): never let synchronous WASM/audio
        # auditioning delay, skew timestamps, or drop recorded notes/sustain events.
        sess = self._midi_session
        if sess is not None:
            if getattr(self, "_midi_waiting_first_note", False):
                if ev.kind == "note_on" and ev.velocity > 0:
                    self._midi_waiting_first_note = False
                    self._midi_rec_start_mono = time.monotonic()
                    self._midi_rec_start_beat = 0.0
                    sess.on_event(ev, 0.0)
            else:
                raw_b = self._current_midi_beat()
                in_ci, _clk, phr_b = self._midi_rec_turnaround_state(raw_b)
                if not in_ci:
                    sess.on_event(ev, raw_b)
                else:
                    # During the 4-beat metronome count-in turnaround:
                    # - Note-Off / Sustain release closes any held end-of-bar notes cleanly at `phr_b`
                    # - Early human anticipation right before Beat 1 (last 1/4 beat) snaps cleanly to Beat 0!
                    is_note_on = ev.kind == "note_on" and ev.velocity > 0
                    if not is_note_on:
                        sess.on_event(ev, phr_b)
                    elif raw_b >= phr_b + max(1, int(self._midi_rec_count_in_beats)) - 0.25:
                        sess.on_event(ev, 0.0)
        self._midi_dirty_ui = True
        # 1. CC / Pitch Bend / Aftertouch routing (`SPEC-054`) + CC 64 live preview sustain hold
        if ev.kind in ("cc", "pitch_bend", "aftertouch"):
            if ev.kind == "pitch_bend" and self.show_cartridge_browser and not self.midi.held_pitches:
                if self._cb_handle_midi_pitch_bend(int(ev.value)):
                    return
            if ev.kind == "cc" and int(ev.cc) == 64:
                down = int(ev.value) >= 64
                if self._midi_sustain_live_down and not down and self.audio is not None:
                    for p_int in list(self._midi_sustain_live_held):
                        self.audio.audition_sample_off(p_int)
                        self.audio.audition_note_off(p_int)
                    self._midi_sustain_live_held.clear()
                self._midi_sustain_live_down = down
            self._handle_midi_cc_event(ev)
        # 2. Instant zero-GIL live auditioning routed through Mixer `Key: preview` FX when present (< 10 ms!)
        elif self.audio is not None:
            if ev.kind == "note_on" and ev.velocity > 0:
                self._midi_sustain_live_held.discard(int(ev.pitch))
                bend_semi = pitch_bend_to_semitones(self.midi.pitch_bend_raw, bend_range=2.0)
                aud_pitch = max(0.0, min(127.0, float(ev.pitch) + bend_semi))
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
                    cb_voice = self._cb_midi_voice_payload()
                    if cb_voice is not None:
                        hit = self._wasm_audition.get_note_sample(
                            cb_voice,
                            ev.pitch,
                            fx_spec=fx_spec,
                            sync_if_cold=True,
                        )
                        if hit is not None:
                            pcm, is_perc = hit
                            if abs(bend_semi) >= 0.05:
                                pcm = _pitch_shift_resample(pcm, bend_semi)
                            self.audio.audition_sample(pcm, gain=eff_gain, pitch=ev.pitch)
                            if is_perc:
                                self._midi_perc_pitches.add(int(ev.pitch))
                            else:
                                self._midi_perc_pitches.discard(int(ev.pitch))
                            self._cb_last_midi_note = f"{pitch_label(ev.pitch)} ({ev.pitch})"
                            played_sample = True
                    if not played_sample and self._midi_preview_source == "revolver":
                        if self._try_play_sampler_midi_note(ev.pitch, eff_gain, bend_semi, fx_spec):
                            played_sample = True
                    if not played_sample and self._midi_preview_source == "revolver" and abs(bend_semi) < 0.05:
                        v = self._active_voice()
                        vp_eff = self._effective_voice_payload_with_tuning(v)
                        if vp_eff is not None:
                            hit = self._wasm_audition.get_note_sample(vp_eff, ev.pitch, fx_spec=fx_spec)
                            if hit is not None:
                                pcm, is_perc = hit
                                self.audio.audition_sample(pcm, gain=eff_gain, pitch=ev.pitch)
                                if is_perc:
                                    self._midi_perc_pitches.add(int(ev.pitch))
                                else:
                                    self._midi_perc_pitches.discard(int(ev.pitch))
                                played_sample = True
                    if not played_sample and abs(bend_semi) < 0.05 and ((fx_spec is not None and fx_spec["has_fx"]) or self._midi_preview_ring):
                        t_tbl = self._active_tuning_table()
                        bi_payload: dict[str, Any] = {"engine_id": BUILTIN_SYNTH_CARTRIDGE_ID}
                        if t_tbl is not None:
                            bi_payload["default_params"] = {"tuning": t_tbl.to_spec()}
                        hit = self._wasm_audition.get_note_sample(
                            bi_payload, ev.pitch, fx_spec=fx_spec
                        )
                        if hit is not None:
                            pcm, _is_perc = hit
                            self.audio.audition_sample(pcm, gain=eff_gain, pitch=ev.pitch)
                            self._midi_perc_pitches.discard(int(ev.pitch))
                            played_sample = True
                    if not played_sample:
                        self._midi_perc_pitches.discard(int(ev.pitch))
                        self.audio.set_tuning(self._active_tuning_table())
                        self.audio.audition_note_on(aud_pitch, velocity=min(1.5, eff_gain))
            elif ev.kind == "note_off" or (ev.kind == "note_on" and ev.velocity == 0):
                p_int = int(ev.pitch)
                if self._midi_sustain_live_down:
                    self._midi_sustain_live_held.add(p_int)
                elif self._midi_preview_ring:
                    # Ring mode ON: let cached WASM/FX sample voices ring out their full Tape/Reverb tail!
                    self._midi_perc_pitches.discard(p_int)
                    self.audio.audition_note_off(p_int)
                elif p_int in self._midi_perc_pitches:
                    # Percussive WASM hit (Triangle / Drums / Marimba / Bell): let metallic shimmer ring out!
                    self._midi_perc_pitches.discard(p_int)
                else:
                    self.audio.audition_sample_off(p_int)
                    self.audio.audition_note_off(p_int)

    def _poll_live_io_ui(self) -> None:
        self._ensure_midi_bindings_loaded()
        self._flush_midi_mixer_edits()
        if self._midi_session is not None:
            in_ci, _clk, phr_b = self._midi_rec_turnaround_state()
            if in_ci and not self._midi_in_turnaround:
                self._midi_close_pass_notes_at_end(phr_b)
                self._midi_in_turnaround = True
                self._midi_dirty_ui = True
            elif not in_ci and self._midi_in_turnaround:
                self._midi_in_turnaround = False
                self._midi_dirty_ui = True
        if self.show_cartridge_browser and getattr(self, "_cb_pb_dir", 0) != 0:
            if self._cb_poll_midi_pitch_bend():
                self._midi_dirty_ui = True
        if self.show_cartridge_browser and self._cb_midi_play and self._cb_kind == "synth":
            self._cb_prewarm_selected_for_midi(prioritize=False)
            cb_v = self._cb_midi_voice_payload()
            if cb_v is not None:
                fx_spec = self._build_preview_fx_spec(include_pan_in_sig=True)
                _, w_c, w_t = self._wasm_audition.status_for_voice(cb_v, fx_spec=fx_spec)
                if (w_c, w_t) != self._cb_last_warm_pair:
                    self._cb_last_warm_pair = (w_c, w_t)
                    self._midi_dirty_ui = True
        elif self.midi.connected_port is not None or self.show_midi_modal:
            self._maybe_prewarm_midi_voice()
        if self._midi_dirty_ui:
            self._midi_dirty_ui = False
            self._push_notebook_update()
        elif self._midi_session is not None or self._midi_cc_rec_session is not None:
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

    def _resolve_mic_start_beat(self, explicit_beat: float | None = None) -> float:
        """Resolve where Mic recording starts & lands (`BUG-143`):
        explicit beat > live playback playhead > Track loop/cursor > leftmost visible bar > 0.0.
        """
        if explicit_beat is not None:
            return round(max(0.0, float(explicit_beat)), 4)
        if self.is_playing and self.audio is not None and self.audio.backend != "headless":
            pos_s = max(0.0, float(self.audio.position_sec))
            tm = getattr(self, "_live_track_tempo_map", None)
            if self.play_mode == "track" and tm is not None and not getattr(tm, "is_constant", True):
                return round(max(0.0, float(tm.sec_to_beat(pos_s))), 4)
            return round(max(0.0, pos_s * max(30.0, float(self._get_bpm())) / 60.0), 4)
        cur_b = getattr(self, "_tr_cursor_beat", None)
        if self._tr_loop_enabled and self._tr_loop_range is not None:
            lb0, lb1 = float(self._tr_loop_range[0]), float(self._tr_loop_range[1])
            if cur_b is not None and lb0 <= float(cur_b) < lb1:
                return round(max(0.0, float(cur_b)), 4)
            return round(max(0.0, lb0), 4)
        if cur_b is not None:
            return round(max(0.0, float(cur_b)), 4)
        left_b = float(getattr(self, "tr_left_beat", 0.0) or 0.0)
        if left_b > 1e-4:
            tr = self._active_track()
            tr_p = tr.payload if tr is not None else {}
            base_ts = str(tr_p.get("time_sig") or "4/4")
            mcs = list(tr_p.get("meter_changes") or ())
            bar_no, off_b = beat_to_bar_and_offset(left_b, base_ts, mcs)
            snap_bar = bar_no + 1 if off_b > 1e-3 else bar_no
            return round(max(0.0, float(bar_to_start_beat(snap_bar, base_ts, mcs))), 4)
        return 0.0

    def _track_beat_to_frame(self, beat: float) -> int:
        """Convert a Track beat to sample frame honoring `TempoMap` when available."""
        b = max(0.0, float(beat))
        if b <= 1e-4 or self.audio is None:
            return 0
        sr = self.audio.sample_rate
        tm = getattr(self, "_live_track_tempo_map", None)
        if tm is not None and not getattr(tm, "is_constant", True):
            sec = float(tm.beat_to_sec(b))
        else:
            sec = b * (60.0 / max(30.0, float(self._get_bpm())))
        return max(0, int(round(sec * sr)))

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
        start_b = self._resolve_mic_start_beat(beat)
        started_backing = False
        if backing and not self.is_playing and self.audio is not None and self.audio.backend != "headless":
            try:
                # Warm track synchronously before arming mic capture so backing playback & mic start locked (`BUG-143`)
                tsig = self._active_track_live_sig()
                start_f = self._track_beat_to_frame(start_b)
                if tsig is not None and self._warm_track_sig != tsig:
                    self._sync_audio_for_track(start_frame_override=start_f if start_f > 0 else None)
                    start_f = self._track_beat_to_frame(start_b)
                self._start_playback(mode="track", start_frame=start_f)
                started_backing = True
            except Exception:
                pass
        self._mic_rec_meta = {
            "track_id": track_id,
            "lane_id": lane_id or self._mic_target_lane_id or self._tr_selected_lane_id or "",
            "start_beat": round(max(0.0, start_b), 4),
            "take_name": take_name,
            "backing": bool(backing),
            "started_backing": started_backing,
        }
        self.mic.start_recording(device_id=self._mic_device_id, latency_ms=self._mic_latency_ms)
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
        if (meta.get("started_backing") or meta.get("backing")) and self.is_playing and self.play_mode == "track":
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
            target_lane = next((ln for ln in lanes if str(ln.get("lane_id")) == want_lid), None)
            if target_lane is None:
                if lanes:
                    target_lane = lanes[0]
                    want_lid = str(target_lane["lane_id"])
                else:
                    want_lid = "lane_mic"
                    target_lane = {"lane_id": want_lid, "label": "Mic / Vocal", "default_channel": "vocal"}
                    lanes.append(target_lane)
                    tr_p["lanes"] = lanes
            clips = list(tr_p.get("clips") or [])
            clip_id = f"clip_mic_{len(clips) + 1}_{commit.audio_sha256[:6]}"
            clip_entry: dict[str, Any] = {
                "clip_id": clip_id,
                "lane_id": want_lid,
                "source_node_id": rid,
                "start_beat": Decimal(f"{start_b:.4f}".rstrip("0").rstrip(".") or "0"),
                "gain_db": Decimal("0"),
                "mute": False,
                "label": disp,
            }
            def_ch = str(target_lane.get("default_channel") or target_lane.get("channel") or "").strip()
            if def_ch:
                clip_entry["channel"] = def_ch
            clips.append(clip_entry)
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
            # Keep Track cursor anchored at `start_b` so Space immediately auditions the new take in place (`BUG-143`)
            self._tr_cursor_beat = round(max(0.0, start_b), 4)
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

