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


def test_midi_record_4beat_metronome_turnaround_and_playhead_autoscroll(tmp_path: Path) -> None:
    """When MIDI record sweeps to the end of a phrase, it plays 4 crisp metronome click beats before
    wrapping back to Beat 1, and auto-scrolls the Piano Roll smoothly after the playhead (snapping
    back to Bar 1 during count-in).
    """
    from ui.gesso_app import GessoStudioApp

    gesso = _import_gesso()
    studio = GessoStudioApp(tmp_path / "midi_turnaround_scroll", enable_audio=True, start_audio_device=False)
    try:
        assert studio.audio is not None
        # Create an 8-bar (32-beat) phrase at 120 BPM so it exceeds one Piano Roll screen width
        r_p = studio.run_command('phrase.create name="Long MIDI Loop" bars=8')
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])
        studio._focus_node(pid, open_editor=True)
        studio.pr_px_per_beat = 56.0  # ~12-14 beats visible on 1280px screen -> 32-beat phrase scrolls!

        # Simulate active desktop audio device (`backend != "headless"`) so midi.rec_start launches melody loop
        studio.audio._backend = "alsa"
        with gesso.HeadlessSession(studio.notebook, 1280, 760, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            assert studio.pr_left_beat == 0.0

            r_rec = studio.run_command(f"midi.rec_start {pid} quantize=0.25 mode=overdub")
            assert r_rec.ok and int(r_rec.data.get("turnaround_beats", 0)) == 4
            assert studio.is_playing is True
            assert studio.play_mode == "melody"

            sr = studio.audio.sample_rate
            spb = 0.5  # 120 BPM -> 0.5 s / beat = 24000 frames / beat

            # 0) Pressing Record from stopped IMMEDIATELY starts on the 4-beat metronome count-in (`1-2-3-4`)!
            studio.audio.fill(64)
            in_ci0, clk0, phr_b0 = studio._midi_rec_turnaround_state()
            assert in_ci0 is True and clk0 == 1 and phr_b0 == 32.0
            # Complete the initial 4-beat count-in -> wraps directly into Beat 0.0 to start sweeping!
            init_clicks: list[float] = []
            for k in range(4):
                # First beat already advanced 64 frames above; fill remaining frames of each beat
                n_f = int(round(spb * sr)) - (64 if k == 0 else 0)
                b_ci = studio.audio.fill(n_f)
                init_clicks.append(float(np.max(np.abs(b_ci[: int(0.08 * sr)]))))
            assert init_clicks[1] > 0.25 and init_clicks[2] > 0.25 and init_clicks[3] > 0.25
            studio.audio.fill(64)
            assert studio.audio.position_sec < 0.05  # wrapped cleanly to Beat 1 (0.0) right after Click 4!
            assert studio._midi_rec_turnaround_state()[0] is False

            # 1) Playhead auto-scrolls smoothly as cursor sweeps across the 8-bar phrase!

            # Advance to Beat 14.0 (> 80% of visible ~12-beat viewport) -> auto-scrolls forward!
            studio.audio.seek(int(round(14.0 * spb * sr)))
            studio.audio.fill(64)
            scrolled_mid = studio._follow_playhead_scroll()
            assert scrolled_mid is True
            assert studio.pr_left_beat > 8.0

            # Advance to Beat 28.0 -> scrolls further right!
            left_after_14 = studio.pr_left_beat
            studio.audio.seek(int(round(28.0 * spb * sr)))
            studio.audio.fill(64)
            scrolled_far = studio._follow_playhead_scroll()
            assert scrolled_far is True
            assert studio.pr_left_beat > left_after_14

            # 2) Sweep into the 4-beat metronome turnaround (beats 32, 33, 34, 35)!
            studio.audio.fill(int(0.25 * sr))  # let C host startup fade-in complete
            studio.audio.seek(int(round(32.0 * spb * sr)))
            # Verify all 4 dry woodblock metronome clicks exist with Beat 1 accented!
            click_peaks: list[float] = []
            for k in range(4):
                beat_buf = studio.audio.fill(int(round(spb * sr)))
                # First 80 ms of each turnaround beat contains the crisp click; tail is clean silence
                head_pk = float(np.max(np.abs(beat_buf[: int(0.08 * sr)])))
                tail_pk = float(np.max(np.abs(beat_buf[int(0.15 * sr) :])))
                click_peaks.append(head_pk)
                assert head_pk > 0.25, f"Missing metronome click #{k + 1}: peak={head_pk}"
                assert tail_pk < 0.01, f"Metronome click #{k + 1} did not decay cleanly: tail={tail_pk}"
            assert click_peaks[0] > click_peaks[1] * 1.15, f"Expected Beat 1 accent, got {click_peaks}"

            # Right after 4 beats (at 36.0 beats), next block wraps cleanly back to Beat 0!
            studio.audio.fill(64)
            assert studio.audio.position_sec < 0.05

            # 3) During Count-In (Beat 33.2 = Click 2):
            #    - Auto-scroll snaps proactively back to Bar 1 (`pr_left_beat == 0.0`)
            #    - Stray warm-up note during Click 2 is ignored (does NOT expand phrase to Bar 9!)
            #    - Early downbeat anticipation at Beat 35.85 snaps cleanly to Beat 0.0!
            #    - Live transport overlay renders the `● COUNT-IN` banner cleanly for visual check!
            studio.pr_left_beat = 16.0
            studio.audio.seek(int(round(33.2 * spb * sr)))
            studio.audio.fill(64)
            in_ci, clk, phr_b = studio._midi_rec_turnaround_state()
            assert in_ci is True and clk == 2 and phr_b == 32.0
            assert studio._follow_playhead_scroll() is True
            assert studio.pr_left_beat == 0.0

            # Render visual PNG with Count-In overlay active!
            ui.apply(studio.notebook.build_update_messages())
            ov = studio._build_transport_overlay()
            assert "COUNT-IN" in str(ov.commands)
            studio.notebook.ctx.patch_overlay("live_transport", ov)
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/midi_rec_count_in_overlay.png").write_bytes(ui.render_png())

            # Stray click-2 warm-up note ignored for recording
            assert studio.run_command("midi.note_on 62 vel=90").ok
            assert studio.run_command("midi.note_off 62").ok
            assert len(studio._midi_session.completed_notes) == 0

            # Early anticipation right before Beat 1 (Beat 35.85) -> starts at Beat 0.0!
            studio.audio.seek(int(round(35.85 * spb * sr)))
            studio.audio.fill(64)
            assert studio.run_command("midi.note_on 60 vel=105").ok
            studio.audio.seek(int(round(1.0 * spb * sr)))
            studio.audio.fill(64)
            assert studio.run_command("midi.note_off 60").ok

            r_stop = studio.run_command("midi.rec_stop")
            assert r_stop.ok and r_stop.data["recorded_count"] == 1
            phr_after = studio.controller.graph.get(pid)
            assert float(phr_after.payload["length_bars"]) == 8.0
            assert len(phr_after.payload["notes"]) == 1
            assert float(phr_after.payload["notes"][0]["start_beat"]) == 0.0
            assert float(phr_after.payload["notes"][0]["dur_beats"]) == 1.0
    finally:
        studio.close()
