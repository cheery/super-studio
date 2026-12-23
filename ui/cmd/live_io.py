"""CommandBus handlers for Live MIDI Controller Input (`SPEC-049` / `WRK-029`) and Live Mic Recording (`WRK-054`)."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


class CmdLiveIOMixin:
    def _dispatch_live_io(
        self,
        cmd: ParsedCommand,
        v: str,
        args: tuple[str, ...],
        kw: dict[str, str],
        c: StudioApp,
        g: Any,
    ) -> tuple[str, dict[str, Any], bool, str] | None:
        if v == "midi.ports":
            ports = self._call_hook("midi_ports")
            if ports is None:
                from engine.midi_input import AlsaSeqMidiBackend

                bk = AlsaSeqMidiBackend()
                try:
                    ports = [
                        {"port_id": p.port_id, "client_id": p.client_id, "port_num": p.port_num, "name": p.name}
                        for p in bk.list_ports()
                    ]
                finally:
                    bk.close()
            return f"Found {len(ports)} MIDI input port(s)", {"ports": ports}, False, "midi.ports"

        if v == "midi.connect":
            target = args[0] if args else kw.get("port", "auto")
            res = self._call_hook("midi_connect", target)
            if res is None:
                raise RuntimeError("Live MIDI controller hook is not active in this headless bus")
            canon = format_command("midi.connect", target)
            if res.get("connected"):
                return f"MIDI connected: {res['name']} ({res['port_id']})", res, False, canon
            return "MIDI input disconnected", res, False, canon

        if v == "midi.preview":
            mode = (args[0] if args else kw.get("source", "revolver")).strip().lower()
            if mode not in ("revolver", "synth"):
                raise ValueError(f"`midi.preview` expects `revolver` or `synth`, got `{mode}`")
            res = self._call_hook("midi_preview", mode)
            if res is None:
                raise RuntimeError("Live MIDI preview hook is not active in this headless bus")
            canon = format_command("midi.preview", mode)
            lbl = "Revolver Voice" if mode == "revolver" else "Built-in Synth"
            return f"MIDI preview source: {lbl}", res, False, canon

        if v == "midi.rec_start":
            raw_pid = args[0] if args else kw.get("phrase", "")
            pid = self._resolve_node_ref(raw_pid) if raw_pid else ""
            if not pid:
                pid = str(self._call_hook("midi_default_phrase_id") or "")
            if not pid or pid not in g:
                raise ValueError("Usage: midi.rec_start [phrase=<id>] [quantize=off|snap|<beats>] [mode=overdub|replace]")
            phr = g.get(pid)
            if phr.kind != "phrase":
                raise TypeError(f"`midi.rec_start` requires a `phrase` node, got `{phr.kind}`")
            if not phr.is_editable:
                raise ValueError(
                    f"Phrase `{pid}` is derived (immutable) — Thaw a copy or pick an editable phrase to record MIDI"
                )
            raw_q = kw.get("quantize", "snap").strip().lower()
            mode = kw.get("mode", "overdub").strip().lower()
            if mode not in ("overdub", "replace"):
                raise ValueError(f"`mode` must be `overdub` or `replace`, got `{mode}`")
            res = self._call_hook("midi_rec_start", pid, raw_q, mode)
            if res is None:
                raise RuntimeError("Live MIDI recording hook is not active in this headless bus")
            canon = format_command("midi.rec_start", pid, quantize=raw_q, mode=mode)
            return f"MIDI recording armed on {phr.name or pid} ({mode}, quant={raw_q})", res, False, canon

        if v == "midi.rec_stop":
            res = self._call_hook("midi_rec_stop")
            if res is None:
                raise RuntimeError("Live MIDI recording hook is not active in this headless bus")
            rec_n = int(res.get("recorded_count", 0))
            pid = str(res.get("phrase_id") or "")
            if rec_n <= 0:
                return "MIDI recording stopped (0 notes captured — no changes)", res, False, "midi.rec_stop"
            return (
                f"Recorded {rec_n} MIDI note(s) into {pid} ({res.get('mode', 'overdub')})",
                res,
                True,
                "midi.rec_stop",
            )

        if v in ("midi.note_on", "midi.note_off", "midi.cc"):
            beat_override = float(kw["beat"]) if "beat" in kw else None
            if v == "midi.note_on":
                if len(args) < 1:
                    raise ValueError("Usage: midi.note_on <pitch> [vel=100] [beat=<float>]")
                pitch = max(0, min(127, int(args[0])))
                vel = max(0, min(127, int(kw.get("vel", args[1] if len(args) >= 2 else "100"))))
                res = self._call_hook("midi_inject", "note_on", pitch, vel, 0, 0, beat_override)
                canon = format_command("midi.note_on", pitch, vel=vel)
                return f"MIDI Note-On {pitch} (vel={vel})", dict(res or {}), False, canon
            if v == "midi.note_off":
                if len(args) < 1:
                    raise ValueError("Usage: midi.note_off <pitch> [beat=<float>]")
                pitch = max(0, min(127, int(args[0])))
                res = self._call_hook("midi_inject", "note_off", pitch, 0, 0, 0, beat_override)
                canon = format_command("midi.note_off", pitch)
                return f"MIDI Note-Off {pitch}", dict(res or {}), False, canon
            if len(args) < 2:
                raise ValueError("Usage: midi.cc <cc> <value> [beat=<float>]")
            cc = max(0, min(127, int(args[0])))
            val = max(0, min(127, int(args[1])))
            res = self._call_hook("midi_inject", "cc", 0, 0, cc, val, beat_override)
            canon = format_command("midi.cc", cc, val)
            return f"MIDI CC {cc}={val}", dict(res or {}), False, canon

        # --- Live Audio / Microphone Recording (`SPEC-050` / `WRK-054`) ---

        if v == "mic.devices":
            devs = self._call_hook("mic_devices")
            if devs is None:
                from engine.mic_capture import list_audio_inputs

                devs = [{"device_id": d.device_id, "name": d.name, "backend": d.backend} for d in list_audio_inputs()]
            return f"Found {len(devs)} audio input device(s)", {"devices": devs}, False, "mic.devices"

        if v == "mic.monitor":
            if len(args) < 1:
                raise ValueError("Usage: mic.monitor <on|off> [device=default]")
            enabled = _as_bool(args[0], False)
            dev = kw.get("device", "default").strip() or "default"
            res = self._call_hook("mic_monitor", enabled, dev)
            if res is None:
                raise RuntimeError("Live microphone hook is not active in this headless bus")
            canon = format_command("mic.monitor", "on" if enabled else "off", device=dev)
            return f"Mic input monitor {'ON' if enabled else 'OFF'} ({dev})", res, False, canon

        if v == "mic.rec_start":
            raw_tid = args[0] if args else kw.get("track", "")
            tid = self._resolve_node_ref(raw_tid) if raw_tid else str(self._call_hook("mic_default_track_id") or "")
            lane_id = kw.get("lane", "").strip()
            beat_val = float(kw["beat"]) if "beat" in kw else None
            dev = kw.get("device", "default").strip() or "default"
            lat_ms = float(kw.get("latency_ms", "45.0"))
            backing = _as_bool(kw.get("backing"), True)
            take_name = kw.get("name", "Mic Take").strip() or "Mic Take"
            res = self._call_hook("mic_rec_start", tid, lane_id, beat_val, dev, lat_ms, backing, take_name)
            if res is None:
                raise RuntimeError("Live microphone hook is not active in this headless bus")
            canon = format_command(
                "mic.rec_start",
                tid or None,
                lane=lane_id or None,
                beat=beat_val,
                device=dev,
                latency_ms=lat_ms,
                backing=backing,
                name=take_name,
            )
            return f"Mic recording started ({dev}, latency={lat_ms:g}ms)", res, False, canon

        if v == "mic.rec_stop":
            res = self._call_hook("mic_rec_stop")
            if res is None:
                raise RuntimeError("Live microphone hook is not active in this headless bus")
            rid = str(res.get("realization_id") or "")
            if not rid:
                return "Mic recording stopped (0 frames captured — no changes)", res, False, "mic.rec_stop"
            dur_s = float(res.get("duration_sec", 0.0))
            tr_note = f" -> placed on {res['track_id']} @{res.get('start_beat', 0):g}b" if res.get("placed") else ""
            return f"Recorded mic take {rid} ({dur_s:.2f}s){tr_note}", res, True, "mic.rec_stop"

        return None
