"""Tests for `WRK-081` / `SPEC-079` Multi-Device ALSA MIDI Input & Per-Device Toggle List."""
from __future__ import annotations

from pathlib import Path
import ctypes
import pytest

import engine.midi_input as midi_mod
from engine.midi_input import (
    AlsaSeqMidiBackend,
    LiveMidiController,
    MidiEvent,
    MidiPortInfo,
    MidiRecordingSession,
    MockMidiBackend,
)
from ui.gesso_app import GessoStudioApp


def _three_ports() -> list[MidiPortInfo]:
    return [
        MidiPortInfo(port_id="14:0", client_id=14, port_num=0, name="Midi Through: Midi Through Port-0"),
        MidiPortInfo(port_id="20:0", client_id=20, port_num=0, name="Korg microKEY-37"),
        MidiPortInfo(port_id="24:0", client_id=24, port_num=0, name="USB MIDI Knobs 16"),
    ]


def test_pos01_pos02_neg01_multi_device_midi_controller_and_commands(tmp_path: Path) -> None:
    """POS-01, POS-02 & NEG-01: simultaneous multi-port toggle, `all` skips Midi Through, fail-closed errors."""
    backend = MockMidiBackend(ports=_three_ports())
    app = GessoStudioApp(tmp_path / "proj_multi_midi", enable_audio=False)
    try:
        app.midi.close()
        app.midi = LiveMidiController(backend=backend, on_event=app._on_midi_event)
        app._midi_ports_cache = app.midi.list_ports()

        # POS-01: Toggle Korg ON, then MIDI Knobs ON -> BOTH connected simultaneously!
        r1 = app.run_command("midi.connect 20:0 mode=toggle", toast=False)
        assert r1.ok and r1.data["count"] == 1
        assert [p.port_id for p in app.midi.connected_ports] == ["20:0"]

        r2 = app.run_command("midi.connect 24:0 mode=toggle", toast=False)
        assert r2.ok and r2.data["count"] == 2
        assert [p.port_id for p in app.midi.connected_ports] == ["20:0", "24:0"]
        assert app.midi.is_port_connected("20:0") and app.midi.is_port_connected("24:0")
        assert (20, 0) in backend._connected_ports and (24, 0) in backend._connected_ports

        # Toggle Korg OFF -> leaves MIDI Knobs ON!
        r3 = app.run_command("midi.connect 20:0 mode=toggle", toast=False)
        assert r3.ok and r3.data["count"] == 1
        assert [p.port_id for p in app.midi.connected_ports] == ["24:0"]
        assert not app.midi.is_port_connected("20:0")

        # NEG-01: Bad mode or unknown port fails closed without disturbing active connections
        assert not app.run_command("midi.connect 20:0 mode=bogus", toast=False).ok
        assert not app.run_command("midi.connect 20:0,99:9", toast=False).ok
        assert [p.port_id for p in app.midi.connected_ports] == ["24:0"]

        # POS-02: `midi.connect all` connects Korg + MIDI Knobs and skips Midi Through (14:0)!
        r_all = app.run_command("midi.connect all", toast=False)
        assert r_all.ok and r_all.data["count"] == 2
        assert [p.port_id for p in app.midi.connected_ports] == ["20:0", "24:0"]
        assert not app.midi.is_port_connected("14:0")

        # `midi.connect off` disconnects everything cleanly
        r_off = app.run_command("midi.connect off", toast=False)
        assert r_off.ok and r_off.data["count"] == 0
        assert app.midi.connected_port is None
    finally:
        app.close()


def test_pos03_midi_modal_per_device_toggle_ui_layer10_and_png(tmp_path: Path) -> None:
    """POS-03: Clicking per-device ON/OFF toggles in `▦ MIDI` connects multiple devices at `layer=10`."""
    gesso = pytest.importorskip("gesso")
    backend = MockMidiBackend(ports=_three_ports())
    app = GessoStudioApp(tmp_path / "proj_multi_midi_ui", enable_audio=False)
    try:
        app.midi.close()
        app.midi = LiveMidiController(backend=backend, on_event=app._on_midi_event)
        app._midi_ports_cache = app.midi.list_ports()
        app.show_midi_modal = True

        with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            msgs0 = app.notebook.build_update_messages()
            ui.apply(msgs0)
            wmap0 = {w["id"]: w for w in msgs0[-1]["doc"]["widgets"]}
            for wid in ("btn_midi_all", "btn_midi_off", "btn_midi_rescan", "btn_midi_port_0", "btn_midi_port_1", "btn_midi_port_2"):
                assert wid in wmap0
                assert int(wmap0[wid]["layer"]) == 10
            assert wmap0["btn_midi_port_1"]["label"] == "○ OFF"
            assert wmap0["btn_midi_port_2"]["label"] == "○ OFF"

            # Real screen clicks on Korg (`btn_midi_port_1`) and MIDI Knobs (`btn_midi_port_2`) -> both ON!
            for bid in ("btn_midi_port_1", "btn_midi_port_2"):
                r = wmap0[bid]["rect"]
                ui.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
                ui.apply(app.notebook.build_update_messages())

            msgs1 = app.notebook.build_update_messages()
            ui.apply(msgs1)
            wmap1 = {w["id"]: w for w in msgs1[-1]["doc"]["widgets"]}
            assert wmap1["btn_midi_port_0"]["label"] == "○ OFF"  # Midi Through stays OFF
            assert wmap1["btn_midi_port_1"]["label"] == "● ON"   # Korg ON
            assert wmap1["btn_midi_port_2"]["label"] == "● ON"   # MIDI Knobs ON
            assert len(app.midi.connected_ports) == 2
            Path("/tmp/wrk081_multi_device_midi_modal.png").write_bytes(ui.render_png())

            # Click `Off` -> disconnects all devices cleanly
            r_off = wmap1["btn_midi_off"]["rect"]
            ui.click(r_off[0] + r_off[2] * 0.5, r_off[1] + r_off[3] * 0.5)
            ui.apply(app.notebook.build_update_messages())
            assert len(app.midi.connected_ports) == 0
    finally:
        app.close()


def _make_alsa_raw_event(ev_type: int, ch: int, pitch: int, vel: int) -> ctypes.Array:
    buf = ctypes.create_string_buffer(28)
    buf[0] = bytes([ev_type])
    buf[16] = bytes([ch])
    buf[17] = bytes([pitch])
    buf[18] = bytes([vel])
    return buf


def test_bug101_alsa_poll_events_drains_buffered_without_select_or_early_break(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BUG-101: ALSA poller skips select() when user-space events are pending and drains until -EAGAIN."""
    b0 = _make_alsa_raw_event(midi_mod._SND_SEQ_EVENT_NOTEON, 0, 60, 96)
    b1 = _make_alsa_raw_event(midi_mod._SND_SEQ_EVENT_NOTEON, 0, 64, 88)
    b2 = _make_alsa_raw_event(midi_mod._SND_SEQ_EVENT_NOTEOFF, 0, 60, 0)

    class _FakeAlsaLib:
        def __init__(self, queue: list[ctypes.Array], initial_pending: int) -> None:
            self.queue = list(queue)
            self.pending_calls = 0
            self.initial_pending = initial_pending

        def snd_seq_event_input_pending(self, _seq, _fetch: int) -> int:
            self.pending_calls += 1
            # Return initial_pending on pre-select check, then 0 afterwards even if kernel still has events!
            return self.initial_pending if self.pending_calls == 1 else 0

        def snd_seq_poll_descriptors_count(self, _seq, _events: int) -> int:
            return 1

        def snd_seq_poll_descriptors(self, _seq, arr, _n: int, _events: int) -> int:
            arr[0].fd = 42
            arr[0].events = 1
            return 1

        def snd_seq_event_input(self, _seq, ev_ptr_ref) -> int:
            if not self.queue:
                return -11  # -EAGAIN
            buf = self.queue.pop(0)
            ev_ptr_ref._obj.value = ctypes.addressof(buf)
            return 1

    # Case A: events already pending in ALSA user-space -> MUST NOT call select.select() and MUST drain all 3!
    select_calls: list[list[int]] = []

    def _fake_select(fds, _w, _x, _timeout):
        select_calls.append(list(fds))
        return (list(fds), [], [])

    monkeypatch.setattr(midi_mod.select, "select", _fake_select)
    backend = object.__new__(AlsaSeqMidiBackend)
    backend._lib = _FakeAlsaLib([b0, b1, b2], initial_pending=1)
    backend._seq = ctypes.c_void_p(1234)
    backend._connected_ports = {(20, 0)}

    evs_a = backend.poll_events(timeout_sec=0.04)
    assert select_calls == [], "select() should be skipped when ALSA already has buffered events"
    assert [(e.kind, e.pitch, e.velocity) for e in evs_a] == [
        ("note_on", 60, 96),
        ("note_on", 64, 88),
        ("note_off", 60, 0),
    ]

    # Case B: pending == 0 -> calls select.select() once and still drains BOTH events until -EAGAIN!
    backend._lib = _FakeAlsaLib([b0, b1], initial_pending=0)
    evs_b = backend.poll_events(timeout_sec=0.04)
    assert select_calls == [[42]]
    assert [(e.kind, e.pitch, e.velocity) for e in evs_b] == [
        ("note_on", 60, 96),
        ("note_on", 64, 88),
    ]


def test_bug101_midi_recording_captures_before_live_audition_and_survives_audition_error(
    tmp_path: Path,
) -> None:
    """BUG-101: Recording capture runs strictly before live auditioning so lag/errors never skew or drop notes."""
    app = GessoStudioApp(tmp_path / "proj_bug101_rec_order", enable_audio=False)
    try:
        sess = MidiRecordingSession(
            phrase_id="phrase_0001",
            quantize_beats=None,
            mode="replace",
            time_sig="4/4",
        )
        call_order: list[str] = []
        fake_beat = [1.0]

        orig_on_event = sess.on_event

        def _tracked_on_event(ev: MidiEvent, beat: float) -> None:
            call_order.append(f"record:{ev.kind}:{ev.pitch}@{beat:.2f}")
            orig_on_event(ev, beat)

        sess.on_event = _tracked_on_event  # type: ignore[method-assign]
        app._midi_session = sess
        app._midi_waiting_first_note = False
        app._current_midi_beat = lambda: fake_beat[0]  # type: ignore[method-assign]
        app._midi_preview_source = "builtin"

        class _SlowFlakyAudio:
            def set_tuning(self, _tbl) -> None:
                pass

            def audition_note_on(self, pitch: float, velocity: float = 1.0) -> None:
                p = int(round(pitch))
                call_order.append(f"audition:note_on:{p}")
                # Simulate a cold audition stall advancing the clock by +0.50 beat!
                fake_beat[0] += 0.50
                if p == 64:
                    raise RuntimeError("simulated audition hiccup")

            def audition_sample(self, _pcm, gain: float = 1.0, pitch: int = 60) -> None:
                call_order.append(f"audition:sample:{pitch}")

            def audition_sample_off(self, _pitch: int) -> None:
                pass

            def audition_note_off(self, pitch: int) -> None:
                call_order.append(f"audition:note_off:{pitch}")

            def close(self) -> None:
                pass

        app.audio = _SlowFlakyAudio()  # type: ignore[assignment]

        # Note 1 (C4 at beat 1.0 -> audition advances fake_beat to 1.5 AFTER capture!)
        app._on_midi_event(MidiEvent(kind="note_on", pitch=60, velocity=100))
        app._on_midi_event(MidiEvent(kind="note_off", pitch=60, velocity=0))

        # Note 2 (E4 at beat 1.5 -> audition raises RuntimeError, yet note_on is ALREADY captured!)
        with pytest.raises(RuntimeError, match="simulated audition hiccup"):
            app._on_midi_event(MidiEvent(kind="note_on", pitch=64, velocity=92))
        fake_beat[0] = 2.5
        app._on_midi_event(MidiEvent(kind="note_off", pitch=64, velocity=0))

        # Verify strict capture-before-audition ordering AND pre-stall beat stamp (1.00, not 1.50)!
        assert call_order[:4] == [
            "record:note_on:60@1.00",
            "audition:note_on:60",
            "record:note_off:60@1.50",
            "audition:note_off:60",
        ]
        assert "record:note_on:64@1.50" in call_order
        assert app._midi_dirty_ui is True

        notes, _bars, n_rec = sess.finish(3.0, [])
        assert n_rec == 2
        assert [(n["pitch"], round(float(n["start_beat"]), 2)) for n in notes] == [
            (60, 1.0),
            (64, 1.5),
        ]
    finally:
        app.close()
