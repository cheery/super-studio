"""Tests for `WRK-080` / `SPEC-078` MIDI Jam Auto-Split on Pause (`Fraasi 1`, `Fraasi 2`, ...)."""
from __future__ import annotations

from pathlib import Path
import pytest

from core.midi_jam import (
    allocate_numbered_phrase_names,
    count_live_jam_segments,
    split_notes_on_pauses,
    validate_pause_sec,
)
from ui.gesso_app import GessoStudioApp


def test_core_midi_jam_pure_splitting_and_naming() -> None:
    """Pure core tests for polyphonic pause splitting, beat-0 normalization, CC slicing, and collision-free naming."""
    # POS-03: Polyphonic held bass note (0..6) prevents split at beat 5.0; true pause at 6..12 splits cleanly!
    notes = [
        {"start_beat": 0.0, "dur_beats": 6.0, "pitch": 48, "velocity": 80},
        {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 60, "velocity": 90},
        {"start_beat": 5.0, "dur_beats": 0.5, "pitch": 64, "velocity": 90},
        # Pause from 6.0 -> 12.0 (6.0 beats >= 4.0 pause_beats)
        {"start_beat": 12.12, "dur_beats": 0.5, "pitch": 67, "velocity": 85},
        {"start_beat": 12.62, "dur_beats": 0.5, "pitch": 69, "velocity": 88},
    ]
    cc_streams = [
        {
            "param": "knob.cutoff",
            "unit": "",
            "label": "Acid · Cutoff",
            "min_val": 0.0,
            "max_val": 1.0,
            "samples": [(0.0, 0.1), (3.0, 0.8), (12.12, 0.2), (13.12, 0.9)],
        }
    ]
    segs = split_notes_on_pauses(notes, pause_beats=4.0, time_sig="4/4", quantize_beats=0.25, cc_streams=cc_streams)
    assert len(segs) == 2
    assert len(segs[0].notes) == 3
    assert float(segs[0].notes[0]["start_beat"]) == 0.0
    assert segs[0].length_bars == 2.0
    assert len(segs[0].cc_curves) == 1
    assert float(segs[0].cc_curves[0]["start_beat"]) == 0.0

    # Segment 2 shifted cleanly to beat 0 and quantized onto beat-0 grid!
    assert len(segs[1].notes) == 2
    assert float(segs[1].notes[0]["start_beat"]) == 0.0
    assert float(segs[1].notes[1]["start_beat"]) == 0.5
    assert segs[1].length_bars == 1.0
    assert len(segs[1].cc_curves) == 1
    assert float(segs[1].cc_curves[0]["start_beat"]) == 0.0

    # Naming continues past existing numbered entries case-insensitively
    assert allocate_numbered_phrase_names("Fraasi", 3, []) == ["Fraasi 1", "Fraasi 2", "Fraasi 3"]
    assert allocate_numbered_phrase_names("Fraasi", 2, ["fraasi 1", "Fraasi 2", "Other"]) == ["Fraasi 3", "Fraasi 4"]

    # Live counter detects paused sealed clip
    assert count_live_jam_segments(notes[:3], has_held_notes=False, cur_beat=10.5, pause_beats=4.0) == (1, True)
    assert count_live_jam_segments(notes[:3], has_held_notes=True, cur_beat=10.5, pause_beats=4.0) == (2, False)

    # NEG-01: Invalid pause_sec fails closed
    with pytest.raises(ValueError):
        validate_pause_sec(0.05)
    with pytest.raises(ValueError):
        validate_pause_sec(45.0)


def test_pos01_pos02_midi_jam_auto_split_and_atomic_undo(tmp_path: Path) -> None:
    """POS-01 & POS-02: Calm 3-idea jam -> Fraasi 1/2/3 in 1 atomic Undo step, plus continuation numbering."""
    app = GessoStudioApp(tmp_path / "proj_jam_split", enable_audio=False)
    try:
        assert app.run_command("bpm 120", toast=False).ok  # 2.0s pause == 4.0 beats
        # NEG-01 via CommandBus: out-of-range pause_sec fails closed without arming
        bad = app.run_command("midi.rec_start split_name=Fraasi pause_sec=0.05", toast=False)
        assert not bad.ok
        assert app._midi_session is None

        # NEG-02: Empty split jam creates 0 phrases & pushes 0 undo snapshots
        undo_0 = len(app.controller.graph._undo_stack)
        assert app.run_command("midi.rec_start split_name=Fraasi pause_sec=2.0 quantize=0.25", toast=False).ok
        stop_empty = app.run_command("midi.rec_stop", toast=False)
        assert stop_empty.ok
        assert stop_empty.data["created_phrase_ids"] == []
        assert len(app.controller.graph._undo_stack) == undo_0

        # POS-01: Play 3 distinct ideas separated by >= 4.0-beat pauses
        assert app.run_command("midi.rec_start split_name=Fraasi pause_sec=2.0 quantize=0.25", toast=False).ok
        # Idea 1: beats 0..2
        for b, p in [(0.0, 60), (0.5, 64), (1.0, 67)]:
            assert app.run_command(f"midi.note_on {p} vel=95 beat={b}", toast=False).ok
            assert app.run_command(f"midi.note_off {p} beat={b + 0.5}", toast=False).ok
        # Idea 2: after 6.5-beat pause -> beats 8..10.5
        for b, p in [(8.0, 57), (8.0, 60), (9.0, 64), (10.0, 69)]:
            assert app.run_command(f"midi.note_on {p} vel=88 beat={b}", toast=False).ok
            assert app.run_command(f"midi.note_off {p} beat={b + 0.5}", toast=False).ok
        # Idea 3: after 6.5-beat pause -> beats 17..22 (2 bars!)
        for b, p in [(17.0, 62), (18.5, 65), (21.0, 69)]:
            assert app.run_command(f"midi.note_on {p} vel=92 beat={b}", toast=False).ok
            assert app.run_command(f"midi.note_off {p} beat={b + 1.0}", toast=False).ok

        res = app.run_command("midi.rec_stop", toast=False)
        assert res.ok
        assert res.data["created_names"] == ["Fraasi 1", "Fraasi 2", "Fraasi 3"]
        pids = res.data["created_phrase_ids"]
        assert len(pids) == 3

        g = app.controller.graph
        p1, p2, p3 = [g.get(pid) for pid in pids]
        assert float(p1.payload["notes"][0]["start_beat"]) == 0.0
        assert float(p1.payload["length_bars"]) == 1.0
        assert len(p1.payload["notes"]) == 3
        assert float(p2.payload["notes"][0]["start_beat"]) == 0.0
        assert len(p2.payload["notes"]) == 4
        assert float(p3.payload["notes"][0]["start_beat"]) == 0.0
        assert float(p3.payload["length_bars"]) == 2.0
        assert len(p3.payload["notes"]) == 3

        # POS-02: Second jam with same base name continues at Fraasi 4, Fraasi 5!
        assert app.run_command("midi.rec_start split_name=Fraasi pause_sec=2.0 quantize=0.25", toast=False).ok
        assert app.run_command("midi.note_on 60 vel=90 beat=0", toast=False).ok
        assert app.run_command("midi.note_off 60 beat=1", toast=False).ok
        assert app.run_command("midi.note_on 67 vel=90 beat=7", toast=False).ok
        assert app.run_command("midi.note_off 67 beat=8", toast=False).ok
        res2 = app.run_command("midi.rec_stop", toast=False)
        assert res2.ok
        assert res2.data["created_names"] == ["Fraasi 4", "Fraasi 5"]
        p4_id, p5_id = res2.data["created_phrase_ids"]

        # 1 atomic Undo removes Fraasi 4 & Fraasi 5 together while preserving Fraasi 1..3!
        assert app.run_command("undo", toast=False).ok
        assert p4_id not in app.controller.graph and p5_id not in app.controller.graph
        assert all(pid in app.controller.graph for pid in pids)

        # One more Undo removes Fraasi 1..3 together in 1 atomic step!
        assert app.run_command("undo", toast=False).ok
        assert all(pid not in app.controller.graph for pid in pids)
    finally:
        app.close()


def test_neg03_midi_modal_auto_split_ui_layer10_and_png(tmp_path: Path) -> None:
    """NEG-03 & visual check: Auto-Split row widgets stay at `layer=10` and flip Record -> Jam Split."""
    gesso = pytest.importorskip("gesso")
    app = GessoStudioApp(tmp_path / "proj_jam_ui", enable_audio=False)
    try:
        app.show_midi_modal = True
        with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            msgs0 = app.notebook.build_update_messages()
            ui.apply(msgs0)
            wmap0 = {w["id"]: w for w in msgs0[-1]["doc"]["widgets"]}
            assert wmap0["btn_midi_rec_toggle"]["label"] == "● Record Notes"
            assert int(wmap0["midi_split_name_in"]["layer"]) == 10
            assert int(wmap0["midi_split_gap_sel"]["layer"]) == 10

            # Type base name `"Fraasi"` into Auto-Split input -> button switches to `● Jam Split` + `×` clear appears
            app.notebook.handle_event({"type": "widget_event", "id": "midi_split_name_in", "kind": "text_input", "value": "Fraasi"})
            msgs1 = app.notebook.build_update_messages()
            ui.apply(msgs1)
            wmap1 = {w["id"]: w for w in msgs1[-1]["doc"]["widgets"]}
            assert wmap1["btn_midi_rec_toggle"]["label"] == "● Jam Split"
            assert "btn_midi_split_clear" in wmap1
            assert int(wmap1["btn_midi_split_clear"]["layer"]) == 10
            Path("/tmp/wrk080_midi_jam_split_modal.png").write_bytes(ui.render_png())

            # Click `● Jam Split` -> arms split jam; play 2 paused ideas; click Stop -> creates Fraasi 1 & Fraasi 2!
            r_rec = wmap1["btn_midi_rec_toggle"]["rect"]
            ui.click(r_rec[0] + r_rec[2] * 0.5, r_rec[1] + r_rec[3] * 0.5)
            ui.apply(app.notebook.build_update_messages())
            assert app._midi_split_active is not None
            assert app.run_command("midi.note_on 60 vel=90 beat=0", toast=False).ok
            assert app.run_command("midi.note_off 60 beat=1", toast=False).ok
            assert app.run_command("midi.note_on 64 vel=90 beat=8", toast=False).ok
            assert app.run_command("midi.note_off 64 beat=9", toast=False).ok
            msgs_rec = app.notebook.build_update_messages()
            ui.apply(msgs_rec)
            Path("/tmp/wrk080_midi_jam_split_recording.png").write_bytes(ui.render_png())

            wmap_r = {w["id"]: w for w in msgs_rec[-1]["doc"]["widgets"]}
            assert wmap_r["btn_midi_rec_toggle"]["label"] == "■ Stop (2·2n)"
            r_stop = wmap_r["btn_midi_rec_toggle"]["rect"]
            ui.click(r_stop[0] + r_stop[2] * 0.5, r_stop[1] + r_stop[3] * 0.5)
            ui.apply(app.notebook.build_update_messages())
            pnames = sorted(n.name for n in app.controller.graph.nodes(kind="phrase"))
            assert "Fraasi 1" in pnames and "Fraasi 2" in pnames
    finally:
        app.close()
