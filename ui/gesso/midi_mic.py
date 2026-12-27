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
