"""Tests for `WRK-029` / `SPEC-049`: Live MIDI Controller Input & Recording into Canonical `phrase` Nodes."""
from __future__ import annotations

from pathlib import Path
import sys
import time

import numpy as np

from engine.live_audio import LiveAudioEngine
from engine.midi_input import (
    AlsaSeqMidiBackend,
    LiveMidiController,
    MidiEvent,
    MidiPortInfo,
    MockMidiBackend,
)


def _import_gesso():
    for candidate in (Path("/home/henri/gesso/python"), Path.home() / "gesso" / "python"):
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
            break
    import gesso  # type: ignore

    return gesso


def test_spec049_pos02_sustained_c_audition_note_on_and_note_off() -> None:
    """POS-02: Native C `AuditionSynthSlot` holds sustained MIDI Note-On cleanly until Note-Off releases it."""
    eng = LiveAudioEngine(sample_rate=48000, fade_in=False)
    try:
        eng.publish_scene(channels=[], notes=[])
        # Hold A4 (69) via sustained Note-On (`dur_sec < 0`)
        eng.audition_note_on(69, velocity=0.85)
        buf_hold = eng.fill(int(0.40 * 48000))
        tail_hold = buf_hold[int(0.25 * 48000) :]
        hold_rms = float(np.sqrt(np.mean(tail_hold * tail_hold)))
        assert hold_rms > 0.02, f"Expected sustained note to keep ringing, got RMS={hold_rms}"

        # Send Note-Off -> 80 ms smooth release down to silence
        eng.audition_note_off(69)
        buf_rel = eng.fill(int(0.30 * 48000))
        tail_rel = buf_rel[int(0.18 * 48000) :]
        rel_rms = float(np.sqrt(np.mean(tail_rel * tail_rel)))
        assert rel_rms < 1e-3, f"Expected Note-Off to silence voice, got RMS={rel_rms}"
    finally:
        eng.close()


def test_spec049_alsa_seq_probe_and_mock_controller_thread() -> None:
    """Zero-dependency ALSA sequencer port probe never crashes; background reader thread delivers events."""
    alsa = AlsaSeqMidiBackend()
    try:
        ports = alsa.list_ports()
        assert isinstance(ports, list)
    finally:
        alsa.close()

    mock = MockMidiBackend([MidiPortInfo("mock:0", 99, 0, "Test Controller 49")])
    seen: list[MidiEvent] = []
    ctrl = LiveMidiController(backend=mock, on_event=seen.append)
    try:
        p = ctrl.connect("auto")
        assert p is not None and p.port_id == "mock:0"
        mock.push_event(MidiEvent(kind="note_on", pitch=60, velocity=100))
        mock.push_event(MidiEvent(kind="note_off", pitch=60, velocity=0))
        deadline = time.monotonic() + 1.0
        while len(seen) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(seen) == 2
        assert seen[0].kind == "note_on" and seen[0].pitch == 60
        assert seen[1].kind == "note_off" and seen[1].pitch == 60
        assert ctrl.held_pitches == ()
    finally:
        ctrl.close()


def test_spec049_pos01_pos03_neg01_neg02_live_midi_recording_undo_and_ui(tmp_path: Path) -> None:
    """POS-01 (polyphonic + CC 64 sustain + snap + 1-step Undo), POS-03 (replace + auto bar expand), NEG-01/02, and GPU modal PNG."""
    from ui.gesso_app import GessoStudioApp

    gesso = _import_gesso()
    studio = GessoStudioApp(tmp_path / "wrk029_midi", enable_audio=True, start_audio_device=False)
    try:
        # Swap in a mock MIDI backend with 2 virtual ports for deterministic UI/port testing
        studio.midi.close()
        mock_bk = MockMidiBackend(
            [
                MidiPortInfo("mock:0", 99, 0, "Arturia KeyStep 37"),
                MidiPortInfo("mock:1", 99, 1, "Akai MPK Mini Mk3"),
            ]
        )
        studio.midi = LiveMidiController(backend=mock_bk, on_event=studio._on_midi_event)

        r_ports = studio.run_command("midi.ports")
        assert r_ports.ok and len(r_ports.data["ports"]) == 2
        assert studio.run_command("midi.connect mock:0").ok
        assert studio.midi.connected_port is not None and studio.midi.connected_port.name == "Arturia KeyStep 37"

        # NEG-01: Unknown port fails closed; derived phrase rejects recording
        assert not studio.run_command("midi.connect nonexistent:99").ok
        r_ch = studio.run_command('phrase.chords "I | V | vi | IV"')
        assert r_ch.ok
        derived_pid = str(r_ch.data["node"]["id"])
        r_bad_rec = studio.run_command(f"midi.rec_start {derived_pid}")
        assert not r_bad_rec.ok and "immutable" in (r_bad_rec.error or "").lower()

        # Create clean 4-bar editable phrase
        r_p = studio.run_command('phrase.create name="MIDI Sketch" bars=4')
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])
        assert studio.run_command(f"view.focus {pid} open_editor=true").ok

        # NEG-02: Empty record start -> stop is a clean no-op (no Undo step pushed)
        undo_before = len(studio.bus._undo_labels)
        assert studio.run_command(f"midi.rec_start {pid} quantize=0.25 mode=overdub").ok
        r_empty = studio.run_command("midi.rec_stop")
        assert r_empty.ok and r_empty.data["recorded_count"] == 0
        assert len(studio.bus._undo_labels) == undo_before

        # POS-01: Polyphonic C-major triad + CC 64 Sustain Pedal + 1/16 snap quantization
        assert studio.run_command(f"midi.rec_start {pid} quantize=0.25 mode=overdub").ok
        assert studio.run_command("midi.cc 64 127 beat=0.0").ok
        for p in (60, 64, 67):
            assert studio.run_command(f"midi.note_on {p} vel=102 beat=0.03").ok
        # Release keys at beat 0.50 (pedal still held!) -> notes sustain until pedal lifts at beat 1.98
        for p in (60, 64, 67):
            assert studio.run_command(f"midi.note_off {p} beat=0.50").ok
        assert studio.run_command("midi.cc 64 0 beat=1.98").ok
        r_stop = studio.run_command("midi.rec_stop")
        assert r_stop.ok and r_stop.data["recorded_count"] == 3

        phr = studio.controller.graph.get(pid)
        notes = phr.payload["notes"]
        assert len(notes) == 3
        assert [int(n["pitch"]) for n in notes] == [60, 64, 67]
        for n in notes:
            assert float(n["start_beat"]) == 0.0
            assert float(n["dur_beats"]) == 2.0

        # Single atomic Undo removes all 3 recorded notes; Redo restores all 3!
        assert studio.run_command("history.undo").ok
        assert len(studio.controller.graph.get(pid).payload["notes"]) == 0
        assert studio.run_command("history.redo").ok
        assert len(studio.controller.graph.get(pid).payload["notes"]) == 3

        # POS-03: Replace mode + auto bar expansion beyond 4 bars (beat 18.5 -> 5 bars!)
        assert studio.run_command(f"midi.rec_start {pid} quantize=0.5 mode=replace").ok
        assert studio.run_command("midi.note_on 72 vel=110 beat=17.5").ok
        assert studio.run_command("midi.note_off 72 beat=18.5").ok
        r_rep = studio.run_command("midi.rec_stop")
        assert r_rep.ok and r_rep.data["recorded_count"] == 1
        phr2 = studio.controller.graph.get(pid)
        assert len(phr2.payload["notes"]) == 1
        assert int(phr2.payload["notes"][0]["pitch"]) == 72
        assert float(phr2.payload["length_bars"]) >= 5.0

        # Headless GPU render of the Live MIDI Controller Modal (`▦ MIDI`)
        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_midi_modal", "kind": "button"})
            assert studio.show_midi_modal is True
            assert studio.run_command("midi.note_on 60 vel=96").ok
            assert studio.run_command("midi.note_on 64 vel=96").ok
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            blob = str(msgs)
            assert "Arturia KeyStep 37" in blob
            assert "C4 E4" in blob
            Path("/tmp/wrk029_midi_modal.png").write_bytes(ui.render_png())
    finally:
        studio.close()


def test_midi_preview_revolver_wasm_triangle_and_c_sample_audition(tmp_path: Path) -> None:
    """MIDI preview plays the active Revolver WASM Voice (e.g. Steel Triangle!) via zero-GIL C sample voices."""
    from ui.gesso_app import GessoStudioApp

    # 1) Native C `audition_sample` + `audition_sample_off` verification
    eng = LiveAudioEngine(sample_rate=48000, fade_in=False)
    try:
        eng.publish_scene(channels=[], notes=[])
        t = np.arange(48000, dtype=np.float32) / 48000.0
        tone = (0.5 * np.sin(2.0 * np.pi * 880.0 * t)).astype(np.float32)
        eng.audition_sample(tone, gain=0.9, pitch=81)
        buf_on = eng.fill(int(0.20 * 48000))
        assert float(np.sqrt(np.mean(buf_on * buf_on))) > 0.10

        eng.audition_sample_off(81)
        buf_off = eng.fill(int(0.25 * 48000))
        tail = buf_off[int(0.15 * 48000) :]
        assert float(np.sqrt(np.mean(tail * tail))) < 1e-3
    finally:
        eng.close()

    # 2) Real `gestate_triangle_v1` Revolver Voice MIDI preview + percussive ring-out + PNG check
    gesso = _import_gesso()
    studio = GessoStudioApp(tmp_path / "wrk029_triangle", enable_audio=True, start_audio_device=False)
    try:
        r_v = studio.run_command('voice.create "Steel Triangle" role=instrument engine=wasm_synth cartridge=gestate_triangle_v1')
        assert r_v.ok
        vid = str(r_v.data["node"]["id"])
        studio.selected_voice_id = vid
        assert studio.audio is not None
        studio.audio.publish_scene(channels=[], notes=[])

        r_prev = studio.run_command("midi.preview revolver")
        assert r_prev.ok and r_prev.data["source"] == "revolver" and r_prev.data["wasm_live"] is True

        # Wait up to 4s for background prewarm of `gestate_triangle_v1` hits (`79..82, 60`)
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            _is_w, c_n, t_n = studio._wasm_audition.status_for_voice(studio.controller.graph.get(vid).payload)
            if c_n >= t_n and t_n > 0:
                break
            time.sleep(0.05)
        is_w, c_n, t_n = studio._wasm_audition.status_for_voice(studio.controller.graph.get(vid).payload)
        assert is_w and c_n == t_n and t_n >= 4

        # Tap Open Triangle (MIDI 81) and release immediately -> percussive metallic shimmer rings out!
        assert studio.run_command("midi.note_on 81 vel=115").ok
        assert 81 in studio._midi_perc_pitches
        assert studio.run_command("midi.note_off 81").ok
        buf_tri = studio.audio.fill(int(0.45 * 48000))
        assert float(np.max(np.abs(buf_tri))) > 0.15
        # Still ringing softly at 0.25..0.40s even after note_off!
        ring_rms = float(np.sqrt(np.mean(buf_tri[int(0.25 * 48000) : int(0.40 * 48000)] ** 2)))
        assert ring_rms > 0.005, f"Expected triangle shimmer to ring out after note_off, got RMS={ring_rms}"

        # Switching to Built-in Synth works cleanly too
        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            studio.show_midi_modal = True
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            blob = str(msgs)
            assert "Revolver Voice" in blob
            assert "Steel Triangle (WASM · ready)" in blob
            Path("/tmp/wrk029_midi_revolver_triangle.png").write_bytes(ui.render_png())

        r_syn = studio.run_command("midi.preview synth")
        assert r_syn.ok and r_syn.data["source"] == "synth"
    finally:
        studio.close()


def test_bug061_desktop_mode_midi_and_mic_use_audio_position_sec(tmp_path: Path) -> None:
    """BUG-061 regression: when desktop audio output is active (`backend != 'headless'`), live MIDI recording & mic start beat read `audio.position_sec` without AttributeError."""
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "bug061_desktop_midi", enable_audio=True, start_audio_device=False)
    try:
        assert studio.audio is not None
        studio.audio.publish_scene(channels=[], notes=[])
        # Simulate live desktop PipeWire/ALSA backend advancing playback (`position_sec`)
        studio.audio._backend = "alsa"
        studio.audio.advancing = True
        studio.audio.playing = True
        studio.is_playing = True

        r_p = studio.run_command('phrase.create name="Live Desktop MIDI" bars=4')
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])
        studio._focus_node(pid, open_editor=True)
        assert studio.run_command(f"midi.rec_start {pid} quantize=0.25 mode=overdub").ok

        # Advance audio engine 0.5 s (= 1.0 beat at 120 BPM) -> press C4 -> render Piano Roll frame (`BUG-063`) -> advance 0.5 s -> release C4 -> render frame
        studio.audio.fill(24000)
        assert abs(studio._current_midi_beat() - 1.0) < 0.05
        assert studio.run_command("midi.note_on 60 vel=100").ok
        msgs_held = studio.notebook.build_update_messages()
        assert len(msgs_held) > 0
        studio.audio.fill(24000)
        assert abs(studio._current_midi_beat() - 2.0) < 0.05
        assert studio.run_command("midi.note_off 60").ok
        msgs_done = studio.notebook.build_update_messages()
        assert len(msgs_done) > 0

        r_stop = studio.run_command("midi.rec_stop")
        assert r_stop.ok and r_stop.data["recorded_count"] == 1
        notes = studio.controller.graph.get(pid).payload["notes"]
        assert len(notes) == 1
        assert int(notes[0]["pitch"]) == 60
        assert float(notes[0]["start_beat"]) == 1.0
        assert float(notes[0]["dur_beats"]) == 1.0

        # Also verify `_hook_mic_rec_start` reads `position_sec` cleanly when `beat=None` on desktop!
        studio.mic.close()
        from engine.mic_capture import LiveMicRecorder, MockAudioInputBackend

        studio.mic = LiveMicRecorder(backend=MockAudioInputBackend())
        r_mic = studio.run_command("mic.rec_start backing=false")
        assert r_mic.ok and abs(float(r_mic.data["start_beat"]) - 2.0) < 0.1
        studio.run_command("mic.rec_stop")
    finally:
        studio.close()
