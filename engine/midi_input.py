"""Zero-dependency Linux ALSA Sequencer MIDI controller input & recorder (`SPEC-049` / `WRK-029`).

Uses pure Python stdlib `ctypes` against `libasound.so.2` (zero external pip dependencies)
with an injectable mock backend so live MIDI recording, CC 64 sustain pedal, and beat
quantization are 100% offline-testable without physical MIDI hardware.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
from decimal import Decimal
import math
import select
import sys
import threading
import time
from typing import Any, Callable, Sequence

from core.kinds import beats_per_bar
from core.midi_cc import simplify_cc_points

# Verified x86_64/arm64 Linux ALSA Sequencer constants (`/usr/include/alsa/seq*.h`)
_SND_SEQ_OPEN_INPUT = 2
_SND_SEQ_NONBLOCK = 1
_SND_SEQ_PORT_CAP_READ = 1 << 0
_SND_SEQ_PORT_CAP_WRITE = 1 << 1
_SND_SEQ_PORT_CAP_SUBS_READ = 1 << 5
_SND_SEQ_PORT_CAP_SUBS_WRITE = 1 << 6
_SND_SEQ_PORT_TYPE_APPLICATION = 1 << 20
_SND_SEQ_EVENT_NOTEON = 6
_SND_SEQ_EVENT_NOTEOFF = 7
_SND_SEQ_EVENT_CONTROLLER = 10
_SND_SEQ_EVENT_CHANPRESS = 12
_SND_SEQ_EVENT_PITCHBEND = 13
_POLLIN = 0x0001


class _PollFD(ctypes.Structure):
    _fields_ = [("fd", ctypes.c_int), ("events", ctypes.c_short), ("revents", ctypes.c_short)]


@dataclass(frozen=True)
class MidiPortInfo:
    """One discovered ALSA or virtual MIDI input source port."""

    port_id: str  # e.g. "20:0" or "mock:0"
    client_id: int
    port_num: int
    name: str


@dataclass(frozen=True)
class MidiEvent:
    """Normalized live MIDI input event."""

    kind: str  # "note_on" | "note_off" | "cc" | "pitch_bend" | "aftertouch"
    pitch: int = 0
    velocity: int = 0
    channel: int = 0
    cc: int = 0
    value: int = 0
    timestamp_sec: float = 0.0


def _load_libasound() -> ctypes.CDLL | None:
    try:
        lib = ctypes.CDLL("libasound.so.2")
    except OSError:
        return None
    if not hasattr(lib, "snd_seq_open"):
        return None
    # Configure return/arg types for safe 64-bit pointer marshaling
    c_vp = ctypes.c_void_p
    c_i = ctypes.c_int
    c_cp = ctypes.c_char_p
    c_sz = ctypes.c_size_t
    lib.snd_seq_open.argtypes = [ctypes.POINTER(c_vp), c_cp, c_i, c_i]
    lib.snd_seq_open.restype = c_i
    lib.snd_seq_close.argtypes = [c_vp]
    lib.snd_seq_close.restype = c_i
    lib.snd_seq_set_client_name.argtypes = [c_vp, c_cp]
    lib.snd_seq_set_client_name.restype = c_i
    lib.snd_seq_client_id.argtypes = [c_vp]
    lib.snd_seq_client_id.restype = c_i
    lib.snd_seq_create_simple_port.argtypes = [c_vp, c_cp, ctypes.c_uint, ctypes.c_uint]
    lib.snd_seq_create_simple_port.restype = c_i
    lib.snd_seq_connect_from.argtypes = [c_vp, c_i, c_i, c_i]
    lib.snd_seq_connect_from.restype = c_i
    lib.snd_seq_disconnect_from.argtypes = [c_vp, c_i, c_i, c_i]
    lib.snd_seq_disconnect_from.restype = c_i
    lib.snd_seq_client_info_sizeof.argtypes = []
    lib.snd_seq_client_info_sizeof.restype = c_sz
    lib.snd_seq_client_info_set_client.argtypes = [c_vp, c_i]
    lib.snd_seq_client_info_get_client.argtypes = [c_vp]
    lib.snd_seq_client_info_get_client.restype = c_i
    lib.snd_seq_client_info_get_name.argtypes = [c_vp]
    lib.snd_seq_client_info_get_name.restype = c_cp
    lib.snd_seq_query_next_client.argtypes = [c_vp, c_vp]
    lib.snd_seq_query_next_client.restype = c_i
    lib.snd_seq_port_info_sizeof.argtypes = []
    lib.snd_seq_port_info_sizeof.restype = c_sz
    lib.snd_seq_port_info_set_client.argtypes = [c_vp, c_i]
    lib.snd_seq_port_info_set_port.argtypes = [c_vp, c_i]
    lib.snd_seq_port_info_get_port.argtypes = [c_vp]
    lib.snd_seq_port_info_get_port.restype = c_i
    lib.snd_seq_port_info_get_name.argtypes = [c_vp]
    lib.snd_seq_port_info_get_name.restype = c_cp
    lib.snd_seq_port_info_get_capability.argtypes = [c_vp]
    lib.snd_seq_port_info_get_capability.restype = ctypes.c_uint
    lib.snd_seq_query_next_port.argtypes = [c_vp, c_vp]
    lib.snd_seq_query_next_port.restype = c_i
    lib.snd_seq_poll_descriptors_count.argtypes = [c_vp, ctypes.c_short]
    lib.snd_seq_poll_descriptors_count.restype = c_i
    lib.snd_seq_poll_descriptors.argtypes = [c_vp, ctypes.POINTER(_PollFD), ctypes.c_uint, ctypes.c_short]
    lib.snd_seq_poll_descriptors.restype = c_i
    lib.snd_seq_event_input.argtypes = [c_vp, ctypes.POINTER(c_vp)]
    lib.snd_seq_event_input.restype = c_i
    lib.snd_seq_event_input_pending.argtypes = [c_vp, c_i]
    lib.snd_seq_event_input_pending.restype = c_i
    return lib


class AlsaSeqMidiBackend:
    """Zero-dependency Linux ALSA Sequencer MIDI input backend via `libasound.so.2`."""

    def __init__(self, client_name: str = "Super Studio") -> None:
        self.client_name = client_name
        self._lib = _load_libasound()
        self._seq: ctypes.c_void_p | None = None
        self._my_client: int = -1
        self._my_port: int = -1
        self._connected_ports: set[tuple[int, int]] = set()

    @property
    def available(self) -> bool:
        return self._lib is not None

    def _ensure_open(self) -> bool:
        if self._lib is None:
            return False
        if self._seq is not None:
            return True
        handle = ctypes.c_void_p()
        rc = self._lib.snd_seq_open(
            ctypes.byref(handle),
            b"default",
            _SND_SEQ_OPEN_INPUT,
            _SND_SEQ_NONBLOCK,
        )
        if rc < 0 or not handle.value:
            return False
        self._seq = handle
        self._lib.snd_seq_set_client_name(self._seq, self.client_name.encode("utf-8", errors="ignore"))
        self._my_client = int(self._lib.snd_seq_client_id(self._seq))
        port = int(
            self._lib.snd_seq_create_simple_port(
                self._seq,
                b"MIDI In",
                _SND_SEQ_PORT_CAP_WRITE | _SND_SEQ_PORT_CAP_SUBS_WRITE,
                _SND_SEQ_PORT_TYPE_APPLICATION,
            )
        )
        if port < 0:
            self.close()
            return False
        self._my_port = port
        return True

    def list_ports(self) -> list[MidiPortInfo]:
        if not self._ensure_open() or self._lib is None or self._seq is None:
            return []
        lib = self._lib
        cinfo = ctypes.create_string_buffer(lib.snd_seq_client_info_sizeof())
        pinfo = ctypes.create_string_buffer(lib.snd_seq_port_info_sizeof())
        lib.snd_seq_client_info_set_client(cinfo, -1)
        want_caps = _SND_SEQ_PORT_CAP_READ | _SND_SEQ_PORT_CAP_SUBS_READ
        out: list[MidiPortInfo] = []
        while lib.snd_seq_query_next_client(self._seq, cinfo) >= 0:
            cid = int(lib.snd_seq_client_info_get_client(cinfo))
            if cid == self._my_client or cid == 0:
                continue  # Skip self and ALSA System Timer/Announce client 0
            raw_cname = lib.snd_seq_client_info_get_name(cinfo)
            cname = raw_cname.decode("utf-8", errors="replace") if raw_cname else f"Client {cid}"
            lib.snd_seq_port_info_set_client(pinfo, cid)
            lib.snd_seq_port_info_set_port(pinfo, -1)
            while lib.snd_seq_query_next_port(self._seq, pinfo) >= 0:
                caps = int(lib.snd_seq_port_info_get_capability(pinfo))
                if (caps & want_caps) != want_caps:
                    continue
                pid = int(lib.snd_seq_port_info_get_port(pinfo))
                raw_pname = lib.snd_seq_port_info_get_name(pinfo)
                pname = raw_pname.decode("utf-8", errors="replace") if raw_pname else f"Port {pid}"
                label = pname if cname.lower() in pname.lower() else f"{cname}: {pname}"
                out.append(MidiPortInfo(port_id=f"{cid}:{pid}", client_id=cid, port_num=pid, name=label))
        return out

    def connect_port(self, client_id: int, port_num: int) -> None:
        if not self._ensure_open() or self._lib is None or self._seq is None:
            raise RuntimeError("ALSA MIDI sequencer is unavailable on this system")
        key = (int(client_id), int(port_num))
        if key in self._connected_ports:
            return
        rc = int(self._lib.snd_seq_connect_from(self._seq, self._my_port, key[0], key[1]))
        if rc < 0:
            raise RuntimeError(f"Could not connect ALSA MIDI port {key[0]}:{key[1]} (rc={rc})")
        self._connected_ports.add(key)

    def disconnect_port(self, client_id: int, port_num: int) -> None:
        key = (int(client_id), int(port_num))
        if key in self._connected_ports and self._lib is not None and self._seq is not None:
            self._lib.snd_seq_disconnect_from(self._seq, self._my_port, key[0], key[1])
        self._connected_ports.discard(key)

    def connect(self, client_id: int, port_num: int) -> None:
        self.disconnect()
        self.connect_port(client_id, port_num)

    def disconnect(self) -> None:
        if self._lib is not None and self._seq is not None:
            for cid, pid in list(self._connected_ports):
                self._lib.snd_seq_disconnect_from(self._seq, self._my_port, cid, pid)
        self._connected_ports.clear()

    def poll_events(self, timeout_sec: float = 0.05) -> list[MidiEvent]:
        if self._lib is None or self._seq is None or not self._connected_ports:
            time.sleep(min(0.05, max(0.005, timeout_sec)))
            return []
        lib = self._lib
        # Check ALSA user-space queue BEFORE select(): already-buffered events must drain
        # immediately without waiting for another kernel wakeup (`BUG-101`).
        has_buffered = int(lib.snd_seq_event_input_pending(self._seq, 0)) > 0
        if not has_buffered:
            n_fds = int(lib.snd_seq_poll_descriptors_count(self._seq, _POLLIN))
            if n_fds <= 0:
                time.sleep(min(0.05, max(0.005, timeout_sec)))
                return []
            arr = (_PollFD * n_fds)()
            lib.snd_seq_poll_descriptors(self._seq, arr, n_fds, _POLLIN)
            fds = [int(arr[i].fd) for i in range(n_fds) if int(arr[i].fd) >= 0]
            if fds:
                try:
                    ready, _, _ = select.select(fds, [], [], max(0.005, float(timeout_sec)))
                except (OSError, ValueError):
                    return []
                if not ready:
                    return []

        events: list[MidiEvent] = []
        ev_ptr = ctypes.c_void_p()
        # Drain ALL available non-blocking events until `-EAGAIN` (`rc < 0`); do NOT stop early on
        # `snd_seq_event_input_pending(seq, 0) <= 0`, which misses still-ready kernel events (`BUG-101`).
        for _ in range(512):
            ev_ptr.value = None
            rc = int(lib.snd_seq_event_input(self._seq, ctypes.byref(ev_ptr)))
            if rc < 0 or not ev_ptr.value:
                break
            now = time.monotonic()
            raw = ctypes.string_at(ev_ptr.value, 28)
            ev_type = raw[0]
            if ev_type == _SND_SEQ_EVENT_NOTEON:
                ch, pitch, vel = int(raw[16]), int(raw[17]), int(raw[18])
                if vel == 0:
                    events.append(MidiEvent(kind="note_off", pitch=pitch, velocity=0, channel=ch, timestamp_sec=now))
                else:
                    events.append(MidiEvent(kind="note_on", pitch=pitch, velocity=vel, channel=ch, timestamp_sec=now))
            elif ev_type == _SND_SEQ_EVENT_NOTEOFF:
                ch, pitch, vel = int(raw[16]), int(raw[17]), int(raw[18])
                events.append(MidiEvent(kind="note_off", pitch=pitch, velocity=vel, channel=ch, timestamp_sec=now))
            elif ev_type == _SND_SEQ_EVENT_CONTROLLER:
                ch = int(raw[16])
                param = int.from_bytes(raw[20:24], "little", signed=False)
                val = int.from_bytes(raw[24:28], "little", signed=True)
                events.append(MidiEvent(kind="cc", channel=ch, cc=param, value=max(0, min(127, val)), timestamp_sec=now))
            elif ev_type == _SND_SEQ_EVENT_PITCHBEND:
                ch = int(raw[16])
                val = int.from_bytes(raw[24:28], "little", signed=True)
                events.append(
                    MidiEvent(kind="pitch_bend", channel=ch, cc=-1, value=max(-8192, min(8191, val)), timestamp_sec=now)
                )
            elif ev_type == _SND_SEQ_EVENT_CHANPRESS:
                ch = int(raw[16])
                val = int.from_bytes(raw[24:28], "little", signed=True)
                events.append(
                    MidiEvent(kind="aftertouch", channel=ch, cc=-2, value=max(0, min(127, val)), timestamp_sec=now)
                )
        return events

    def close(self) -> None:
        self.disconnect()
        if self._lib is not None and self._seq is not None:
            self._lib.snd_seq_close(self._seq)
        self._seq = None
        self._my_port = -1
        self._my_client = -1


class MockMidiBackend:
    """Deterministic in-memory MIDI backend for offline testing and virtual keyboard demos."""

    def __init__(self, ports: Sequence[MidiPortInfo] | None = None) -> None:
        self._ports = list(
            ports
            if ports is not None
            else [MidiPortInfo(port_id="mock:0", client_id=99, port_num=0, name="Virtual MIDI Keyboard")]
        )
        self._connected_ports: set[tuple[int, int]] = set()
        self._queue: list[MidiEvent] = []
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return True

    def list_ports(self) -> list[MidiPortInfo]:
        return list(self._ports)

    def connect_port(self, client_id: int, port_num: int) -> None:
        if not any(p.client_id == client_id and p.port_num == port_num for p in self._ports):
            raise RuntimeError(f"Unknown mock MIDI port {client_id}:{port_num}")
        self._connected_ports.add((int(client_id), int(port_num)))

    def disconnect_port(self, client_id: int, port_num: int) -> None:
        self._connected_ports.discard((int(client_id), int(port_num)))

    def connect(self, client_id: int, port_num: int) -> None:
        self.disconnect()
        self.connect_port(client_id, port_num)

    def disconnect(self) -> None:
        self._connected_ports.clear()

    def push_event(self, ev: MidiEvent) -> None:
        with self._lock:
            self._queue.append(ev)

    def poll_events(self, timeout_sec: float = 0.02) -> list[MidiEvent]:
        with self._lock:
            if self._queue:
                out = list(self._queue)
                self._queue.clear()
                return out
        time.sleep(min(0.02, max(0.002, timeout_sec)))
        return []

    def close(self) -> None:
        self.disconnect()


def _quantize_beat(beat: float, step: float | None) -> float:
    b = max(0.0, float(beat))
    if step is None or step <= 0.0:
        return round(b * 64.0) / 64.0
    return max(0.0, round(b / step) * step)


def _quantize_dur(dur: float, step: float | None) -> float:
    d = max(0.0625, float(dur))
    if step is None or step <= 0.0:
        return max(0.0625, round(d * 64.0) / 64.0)
    return max(step, round(d / step) * step)


@dataclass
class MidiRecordingSession:
    """Captures polyphonic live MIDI events (including CC 64 sustain pedal) into canonical `phrase` notes."""

    phrase_id: str
    quantize_beats: float | None = None
    mode: str = "overdub"  # "overdub" | "replace"
    time_sig: str = "4/4"
    active_notes: dict[int, tuple[float, int]] = field(default_factory=dict)  # pitch -> (start_beat, vel)
    sustained_notes: dict[int, tuple[float, int]] = field(default_factory=dict)  # released while CC64 >= 64
    sustain_down: bool = False
    completed_notes: list[dict[str, Any]] = field(default_factory=list)

    def _finalize_note(self, pitch: int, start_beat: float, vel: int, end_beat: float) -> None:
        q = self.quantize_beats
        st = _quantize_beat(start_beat, q)
        raw_dur = max(0.0625, float(end_beat) - float(start_beat))
        if q is not None and q > 0.0:
            q_end = _quantize_beat(end_beat, q)
            dur = max(q, q_end - st) if q_end > st else _quantize_dur(raw_dur, q)
        else:
            dur = _quantize_dur(raw_dur, None)
        self.completed_notes.append(
            {
                "start_beat": Decimal(f"{st:.4f}".rstrip("0").rstrip(".") or "0"),
                "dur_beats": Decimal(f"{dur:.4f}".rstrip("0").rstrip(".") or "0.25"),
                "pitch": max(0, min(127, int(pitch))),
                "velocity": max(1, min(127, int(vel))),
            }
        )

    def on_event(self, ev: MidiEvent, beat: float) -> None:
        cur_b = max(0.0, float(beat))
        if ev.kind == "note_on" and ev.velocity > 0:
            p = max(0, min(127, int(ev.pitch)))
            # Retrigger cleanly if already active or sustained
            if p in self.active_notes:
                old_st, old_v = self.active_notes.pop(p)
                self._finalize_note(p, old_st, old_v, cur_b)
            if p in self.sustained_notes:
                old_st, old_v = self.sustained_notes.pop(p)
                self._finalize_note(p, old_st, old_v, cur_b)
            self.active_notes[p] = (cur_b, max(1, min(127, int(ev.velocity))))
        elif ev.kind == "note_off" or (ev.kind == "note_on" and ev.velocity == 0):
            p = max(0, min(127, int(ev.pitch)))
            if p in self.active_notes:
                st_b, vel = self.active_notes.pop(p)
                if self.sustain_down:
                    self.sustained_notes[p] = (st_b, vel)
                else:
                    self._finalize_note(p, st_b, vel, cur_b)
        elif ev.kind == "cc" and int(ev.cc) == 64:
            down = int(ev.value) >= 64
            if self.sustain_down and not down:
                # Sustain pedal lifted -> close all held sustained notes at cur_b
                for p, (st_b, vel) in list(self.sustained_notes.items()):
                    self._finalize_note(p, st_b, vel, cur_b)
                self.sustained_notes.clear()
            self.sustain_down = down

    def preview_notes(self, cur_beat: float) -> list[dict[str, Any]]:
        """Return live preview notes (completed + currently held) for Piano Roll rendering."""
        out = [
            {
                "start_beat": float(n["start_beat"]),
                "dur_beats": float(n["dur_beats"]),
                "pitch": int(n["pitch"]),
                "velocity": int(n["velocity"]),
            }
            for n in self.completed_notes
        ]
        cb = max(0.0, float(cur_beat))
        for p, (st_b, vel) in list(self.active_notes.items()) + list(self.sustained_notes.items()):
            out.append(
                {
                    "start_beat": float(st_b),
                    "dur_beats": max(0.125, cb - float(st_b)),
                    "pitch": int(p),
                    "velocity": int(vel),
                }
            )
        return out

    def finish(
        self,
        end_beat: float,
        existing_notes: Sequence[dict[str, Any]],
        *,
        existing_length_bars: float = 4.0,
    ) -> tuple[list[dict[str, Any]], float, int]:
        """Close open notes, merge (`overdub` or `replace`), and compute updated `(notes, length_bars, recorded_count)`."""
        eb = max(0.0, float(end_beat))
        for p, (st_b, vel) in list(self.active_notes.items()):
            self._finalize_note(p, st_b, vel, max(eb, st_b + 0.125))
        self.active_notes.clear()
        for p, (st_b, vel) in list(self.sustained_notes.items()):
            self._finalize_note(p, st_b, vel, max(eb, st_b + 0.125))
        self.sustained_notes.clear()
        self.sustain_down = False

        recorded = list(self.completed_notes)
        n_rec = len(recorded)
        if n_rec == 0:
            return list(existing_notes), float(existing_length_bars), 0

        merged = list(recorded) if self.mode == "replace" else list(existing_notes) + recorded
        merged.sort(key=lambda n: (float(n.get("start_beat", 0.0)), int(n.get("pitch", 60))))

        bpb = max(1.0, beats_per_bar(self.time_sig))
        max_end = max(float(n.get("start_beat", 0.0)) + float(n.get("dur_beats", 0.25)) for n in merged)
        needed_bars = float(max(1, int(math.ceil((max_end - 1e-6) / bpb))))
        new_bars = max(float(existing_length_bars), needed_bars)
        return merged, new_bars, n_rec


@dataclass
class MidiCCRecordingSession:
    """Captures hardware MIDI CC / Pitch Bend sweeps for simplified canonical `curve` automation (`SPEC-054`)."""

    track_id: str
    # key = (channel_key, target_param) -> dict with metadata + raw `(beat, value)` list
    streams: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)

    def record_sample(
        self,
        *,
        channel_key: str,
        target_param: str,
        unit: str,
        beat: float,
        value: float,
        min_val: float,
        max_val: float,
        label: str = "",
    ) -> None:
        key = (str(channel_key).strip().lower() or "master", str(target_param).strip())
        entry = self.streams.get(key)
        if entry is None:
            entry = {
                "channel": key[0],
                "param": key[1],
                "unit": str(unit or ""),
                "min_val": float(min_val),
                "max_val": float(max_val),
                "label": str(label or f"{key[0]} {key[1]}"),
                "samples": [],
            }
            self.streams[key] = entry
        entry["samples"].append((max(0.0, float(beat)), float(value)))

    @property
    def sample_count(self) -> int:
        return sum(len(v["samples"]) for v in self.streams.values())

    def finish(self) -> list[dict[str, Any]]:
        """Simplify each recorded CC stream into canonical `{channel, param, unit, start_beat, duration_beats, points, label}`."""
        results: list[dict[str, Any]] = []
        for entry in self.streams.values():
            samples = entry["samples"]
            if not samples:
                continue
            sb, dur, pts = simplify_cc_points(
                samples,
                min_val=float(entry["min_val"]),
                max_val=float(entry["max_val"]),
            )
            if not pts:
                continue
            results.append(
                {
                    "channel": entry["channel"],
                    "param": entry["param"],
                    "unit": entry["unit"],
                    "label": entry["label"],
                    "start_beat": sb,
                    "duration_beats": dur,
                    "points": pts,
                    "raw_count": len(samples),
                }
            )
        return results


class LiveMidiController:
    """Thread-safe MIDI port manager & event dispatcher for Super Studio (`SPEC-049` / `SPEC-054`)."""

    def __init__(
        self,
        *,
        backend: AlsaSeqMidiBackend | MockMidiBackend | None = None,
        on_event: Callable[[MidiEvent], None] | None = None,
    ) -> None:
        self._backend: AlsaSeqMidiBackend | MockMidiBackend = (
            backend if backend is not None else AlsaSeqMidiBackend()
        )
        self._on_event = on_event
        self._lock = threading.Lock()
        self._connected_ports: dict[str, MidiPortInfo] = {}
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._held_pitches: set[int] = set()
        self._last_cc_event: MidiEvent | None = None
        self._pitch_bend_raw: int = 0
        self._closed = False

    @property
    def connected_ports(self) -> tuple[MidiPortInfo, ...]:
        with self._lock:
            return tuple(self._connected_ports.values())

    @property
    def connected_port(self) -> MidiPortInfo | None:
        with self._lock:
            return next(iter(self._connected_ports.values()), None)

    def is_port_connected(self, port_id: str) -> bool:
        with self._lock:
            return str(port_id) in self._connected_ports

    @property
    def held_pitches(self) -> tuple[int, ...]:
        with self._lock:
            return tuple(sorted(self._held_pitches))

    @property
    def last_cc_event(self) -> MidiEvent | None:
        with self._lock:
            return self._last_cc_event

    @property
    def pitch_bend_raw(self) -> int:
        with self._lock:
            return int(self._pitch_bend_raw)

    def set_callback(self, cb: Callable[[MidiEvent], None] | None) -> None:
        with self._lock:
            self._on_event = cb

    def list_ports(self) -> list[MidiPortInfo]:
        if self._closed:
            return []
        try:
            return self._backend.list_ports()
        except Exception:
            return []

    def _ensure_poll_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._poll_loop, name="super-studio-midi-in", daemon=True)
        self._thread.start()

    def _stop_poll_thread(self) -> None:
        self._stop_ev.set()
        th = self._thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=0.3)
        self._thread = None

    def _resolve_port_token(self, token: str, ports: Sequence[MidiPortInfo]) -> MidiPortInfo:
        t = token.strip()
        if t.lower() == "auto":
            return next((p for p in ports if "midi through" not in p.name.lower()), ports[0])
        for p in ports:
            if p.port_id == t or p.name.lower() == t.lower() or t.lower() in p.name.lower():
                return p
        avail = ", ".join(f"{p.port_id} ({p.name})" for p in ports)
        raise RuntimeError(f"Unknown MIDI port `{t}` (available: {avail})")

    def connect(self, port_spec: str = "auto", *, mode: str = "replace") -> MidiPortInfo | None:
        spec = (port_spec or "auto").strip()
        m = (mode or "replace").strip().lower()
        if m not in ("replace", "add", "remove", "toggle"):
            raise ValueError(f"Unsupported MIDI connect mode `{mode}` (expected replace|add|remove|toggle)")
        if spec.lower() in ("off", "none", "disconnect", ""):
            self.disconnect()
            return None
        ports = self.list_ports()
        if not ports:
            raise RuntimeError("No MIDI input ports detected (connect a USB MIDI keyboard or virtual port)")

        if spec.lower() == "all":
            real_ports = [p for p in ports if "midi through" not in p.name.lower()]
            targets = real_ports if real_ports else list(ports)
            self.disconnect()
            for p in targets:
                self._backend.connect_port(p.client_id, p.port_num)
            with self._lock:
                self._connected_ports = {p.port_id: p for p in targets}
                self._held_pitches.clear()
            self._ensure_poll_thread()
            return targets[0] if targets else None

        tokens = [tok.strip() for tok in spec.split(",") if tok.strip()]
        resolved = [self._resolve_port_token(tok, ports) for tok in tokens]
        # Deduplicate preserving order
        uniq_targets: list[MidiPortInfo] = []
        seen_ids: set[str] = set()
        for p in resolved:
            if p.port_id not in seen_ids:
                seen_ids.add(p.port_id)
                uniq_targets.append(p)

        if m == "replace":
            self.disconnect()
            for p in uniq_targets:
                self._backend.connect_port(p.client_id, p.port_num)
            with self._lock:
                self._connected_ports = {p.port_id: p for p in uniq_targets}
                self._held_pitches.clear()
            self._ensure_poll_thread()
            return uniq_targets[0] if uniq_targets else None

        for p in uniq_targets:
            currently_on = self.is_port_connected(p.port_id)
            want_on = (not currently_on) if m == "toggle" else (m == "add")
            if want_on and not currently_on:
                self._backend.connect_port(p.client_id, p.port_num)
                with self._lock:
                    self._connected_ports[p.port_id] = p
            elif not want_on and currently_on:
                self._backend.disconnect_port(p.client_id, p.port_num)
                with self._lock:
                    self._connected_ports.pop(p.port_id, None)
        if self.connected_ports:
            self._ensure_poll_thread()
        else:
            self._stop_poll_thread()
            with self._lock:
                self._held_pitches.clear()
        return self.connected_port

    def disconnect(self) -> None:
        self._stop_poll_thread()
        try:
            self._backend.disconnect()
        except Exception:
            pass
        with self._lock:
            self._connected_ports.clear()
            self._held_pitches.clear()

    def inject_event(self, ev: MidiEvent) -> None:
        """Deliver a MIDI event directly (used by CLI `midi.note_on/off`, virtual keyboard, and tests)."""
        self._dispatch(ev)

    def _dispatch(self, ev: MidiEvent) -> None:
        with self._lock:
            if ev.kind == "note_on" and ev.velocity > 0:
                self._held_pitches.add(int(ev.pitch))
            elif ev.kind == "note_off" or (ev.kind == "note_on" and ev.velocity == 0):
                self._held_pitches.discard(int(ev.pitch))
            elif ev.kind in ("cc", "pitch_bend", "aftertouch"):
                self._last_cc_event = ev
                if ev.kind == "pitch_bend":
                    self._pitch_bend_raw = max(-8192, min(8191, int(ev.value)))
            cb = self._on_event
        if cb is not None:
            try:
                cb(ev)
            except Exception as exc:
                sys.stderr.write(f"[super-studio:midi] callback error: {exc!r}\n")

    def _poll_loop(self) -> None:
        while not self._stop_ev.is_set():
            try:
                evs = self._backend.poll_events(timeout_sec=0.04)
            except Exception:
                time.sleep(0.05)
                continue
            for ev in evs:
                if self._stop_ev.is_set():
                    break
                self._dispatch(ev)

    def close(self) -> None:
        self._closed = True
        self.disconnect()
        try:
            self._backend.close()
        except Exception:
            pass


def commit_single_midi_phrase(
    controller: Any,
    session: MidiRecordingSession,
    *,
    end_beat: float,
    bpm: float,
    raw_quantize: str,
    vel_to_vol: bool = False,
    cc_session: MidiCCRecordingSession | None = None,
) -> dict[str, Any]:
    """Commit a single-phrase MIDI recording (plus optional Smart Rubato, Vel->Vol, and phrase CC curves) atomically."""
    from core.midi_cc import splice_phrase_automation

    g = controller.graph
    if session.phrase_id not in g:
        return {"recording": False, "phrase_id": session.phrase_id, "recorded_count": 0, "curves_created": 0, "curve_ids": []}
    phr = g.get(session.phrase_id)
    existing = list(phr.payload.get("notes") or [])
    cur_bars = float(phr.payload.get("length_bars", 4.0))
    ts = str(phr.payload.get("time_sig") or session.time_sig or "4/4")
    merged, new_bars, rec_n = session.finish(end_beat, existing, existing_length_bars=cur_bars)
    smart_meta: dict[str, Any] | None = None
    if rec_n > 0 and str(raw_quantize or "").strip().lower() == "smart":
        try:
            from engine.midi_to_score import transcribe_phrase_notes

            tr_s = transcribe_phrase_notes(
                merged,
                source_bpm=max(30.0, float(bpm)),
                time_sig=ts,
                split_voices=False,
            )
            if tr_s.all_notes:
                merged = tr_s.all_notes
                new_bars = max(int(cur_bars), int(tr_s.length_bars))
                smart_meta = {
                    "estimated_bpm": tr_s.estimated_bpm,
                    "used_neural": tr_s.used_neural,
                    "expressive_offsets_sec": tr_s.expressive_offsets_sec[:256],
                }
        except Exception:
            pass
    cc_streams = cc_session.finish() if cc_session is not None else []
    created_curve_ids: list[str] = []
    if rec_n > 0 or cc_streams:
        undo_before = len(g._undo_stack)
        payload = phr.payload_copy()
        if rec_n > 0 and vel_to_vol:
            from core.shells import apply_note_shell

            for nt_m in merged:
                vel_i = max(1, min(127, int(nt_m.get("velocity", 96))))
                gdb = round(max(-18.0, min(6.0, 20.0 * math.log10(vel_i / 96.0))), 1)
                if abs(gdb) >= 0.8:
                    nt_m["shells"] = apply_note_shell(nt_m.get("shells"), "volume", gain_db=gdb)
        if rec_n > 0:
            payload["notes"] = merged
            payload["length_bars"] = Decimal(f"{new_bars:g}")
        if smart_meta is not None:
            phr.metadata["midi_to_score"] = smart_meta
        if cc_streams:
            autos = list(payload.get("automations") or ())
            bpb = max(1.0, float(beats_per_bar(ts)))
            max_cc_beat = 0.0
            for idx, st in enumerate(cc_streams):
                c_name = f"Phrase CC: {st['label']}"
                c_node = g.create_node(
                    "curve",
                    {"target_param": st["param"], "unit": st["unit"], "points": st["points"]},
                    name=c_name,
                    label=c_name,
                )
                created_curve_ids.append(c_node.id)
                sb_f = max(0.0, float(st["start_beat"]))
                dur_f = max(0.25, float(st["duration_beats"]))
                max_cc_beat = max(max_cc_beat, sb_f + dur_f)
                autos = splice_phrase_automation(
                    autos,
                    {
                        "auto_id": f"pauto_cc_{c_node.id}_{idx}",
                        "curve_node_id": c_node.id,
                        "param": st["param"],
                        "start_beat": Decimal(f"{sb_f:.4f}".rstrip("0").rstrip(".") or "0"),
                        "duration_beats": Decimal(f"{dur_f:.4f}".rstrip("0").rstrip(".") or "0.25"),
                        "label": str(st["label"]),
                    },
                )
            payload["automations"] = autos
            eff_bars = max(float(payload.get("length_bars", cur_bars)), math.ceil(max_cc_beat / max(1.0, bpb)))
            payload["length_bars"] = Decimal(f"{eff_bars:g}")
            new_bars = eff_bars
        g.update_node(session.phrase_id, payload=payload)
        while len(g._undo_stack) > undo_before + 1:
            g._undo_stack.pop()
        controller._save()
    return {
        "recording": False,
        "phrase_id": session.phrase_id,
        "recorded_count": rec_n,
        "total_notes": len(merged),
        "length_bars": new_bars,
        "mode": session.mode,
        "curves_created": len(created_curve_ids),
        "curve_ids": created_curve_ids,
    }


def commit_split_midi_jam(
    controller: Any,
    session: MidiRecordingSession,
    *,
    end_beat: float,
    bpm: float,
    split_name: str,
    pause_sec: float,
    raw_quantize: str,
    quantize_beats: float | None,
    vel_to_vol: bool = False,
    cc_session: MidiCCRecordingSession | None = None,
) -> dict[str, Any]:
    """Split a recorded MIDI Jam session at pauses and commit all numbered phrases in 1 atomic Undo step."""
    from core.midi_cc import splice_phrase_automation
    from core.midi_jam import allocate_numbered_phrase_names, split_notes_on_pauses

    merged, _bars, rec_n = session.finish(end_beat, [], existing_length_bars=1.0)
    if rec_n <= 0:
        return {
            "recording": False,
            "split_mode": True,
            "phrase_id": "",
            "created_phrase_ids": [],
            "created_names": [],
            "recorded_count": 0,
            "total_notes": 0,
            "curves_created": 0,
            "curve_ids": [],
        }

    eff_bpm = max(30.0, float(bpm))
    pause_beats = max(0.25, float(pause_sec) * eff_bpm / 60.0)
    is_smart = str(raw_quantize or "").strip().lower() == "smart"
    raw_cc = list(cc_session.streams.values()) if cc_session is not None else []
    segments = split_notes_on_pauses(
        merged,
        pause_beats=pause_beats,
        time_sig=session.time_sig,
        quantize_beats=None if is_smart else quantize_beats,
        cc_streams=raw_cc,
    )
    if not segments:
        return {
            "recording": False,
            "split_mode": True,
            "phrase_id": "",
            "created_phrase_ids": [],
            "created_names": [],
            "recorded_count": 0,
            "total_notes": 0,
            "curves_created": 0,
            "curve_ids": [],
        }

    g = controller.graph
    existing_names = [n.name for n in g.nodes(kind="phrase") if n.name]
    names = allocate_numbered_phrase_names(split_name, len(segments), existing_names)

    undo_before = len(g._undo_stack)
    created_ids: list[str] = []
    created_names: list[str] = []
    created_curve_ids: list[str] = []
    total_notes = 0
    try:
        for seg, pname in zip(segments, names):
            seg_notes = [dict(nt) for nt in seg.notes]
            seg_bars = float(seg.length_bars)
            meta: dict[str, Any] = {}
            if is_smart and seg_notes:
                try:
                    from engine.midi_to_score import transcribe_phrase_notes

                    tr_s = transcribe_phrase_notes(
                        seg_notes,
                        source_bpm=eff_bpm,
                        time_sig=session.time_sig,
                        split_voices=False,
                    )
                    if tr_s.all_notes:
                        seg_notes = tr_s.all_notes
                        seg_bars = float(max(1, int(tr_s.length_bars)))
                        meta["midi_to_score"] = {
                            "estimated_bpm": tr_s.estimated_bpm,
                            "used_neural": tr_s.used_neural,
                            "expressive_offsets_sec": tr_s.expressive_offsets_sec[:256],
                        }
                except Exception:
                    pass
            if vel_to_vol:
                from core.shells import apply_note_shell

                for nt_m in seg_notes:
                    vel_i = max(1, min(127, int(nt_m.get("velocity", 96))))
                    gdb = round(max(-18.0, min(6.0, 20.0 * math.log10(vel_i / 96.0))), 1)
                    if abs(gdb) >= 0.8:
                        nt_m["shells"] = apply_note_shell(nt_m.get("shells"), "volume", gain_db=gdb)

            autos: list[dict[str, Any]] = []
            for idx_c, st in enumerate(seg.cc_curves):
                c_name = f"Phrase CC: {st['label']}"
                c_node = g.create_node(
                    "curve",
                    {"target_param": st["param"], "unit": st["unit"], "points": st["points"]},
                    name=c_name,
                    label=c_name,
                )
                created_curve_ids.append(c_node.id)
                sb_f = max(0.0, float(st["start_beat"]))
                dur_f = max(0.25, float(st["duration_beats"]))
                autos = splice_phrase_automation(
                    autos,
                    {
                        "auto_id": f"pauto_cc_{c_node.id}_{idx_c}",
                        "curve_node_id": c_node.id,
                        "param": st["param"],
                        "start_beat": Decimal(f"{sb_f:.4f}".rstrip("0").rstrip(".") or "0"),
                        "duration_beats": Decimal(f"{dur_f:.4f}".rstrip("0").rstrip(".") or "0.25"),
                        "label": str(st["label"]),
                    },
                )

            payload: dict[str, Any] = {
                "name": pname,
                "length_bars": Decimal(f"{seg_bars:g}"),
                "time_sig": session.time_sig,
                "notes": seg_notes,
                "lyrics_text": "",
                "language": "fi",
            }
            if autos:
                payload["automations"] = autos
            p_node = g.create_node("phrase", payload, name=pname, label=pname, metadata=meta)
            created_ids.append(p_node.id)
            created_names.append(pname)
            total_notes += len(seg_notes)
    except Exception:
        while len(g._undo_stack) > undo_before:
            g.undo()
        raise

    # Collapse all created phrases & curves into ONE atomic Undo step!
    if len(g._undo_stack) > undo_before + 1:
        first_snap = g._undo_stack[undo_before]
        del g._undo_stack[undo_before + 1 :]
        g._undo_stack[undo_before] = first_snap
    controller._save()
    return {
        "recording": False,
        "split_mode": True,
        "phrase_id": created_ids[0] if created_ids else "",
        "created_phrase_ids": created_ids,
        "created_names": created_names,
        "recorded_count": total_notes,
        "total_notes": total_notes,
        "curves_created": len(created_curve_ids),
        "curve_ids": created_curve_ids,
    }
