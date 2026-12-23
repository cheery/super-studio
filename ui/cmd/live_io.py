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

        return None
