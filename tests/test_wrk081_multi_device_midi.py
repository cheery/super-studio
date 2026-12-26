"""Tests for `WRK-081` / `SPEC-079` Multi-Device ALSA MIDI Input & Per-Device Toggle List."""
from __future__ import annotations

from pathlib import Path
import pytest

from engine.midi_input import LiveMidiController, MidiPortInfo, MockMidiBackend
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
