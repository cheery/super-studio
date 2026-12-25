"""Unit & headless UI tests for Phrase Time Signatures & Mid-Track Time-Signature Changes (`SPEC-025` / `WRK-027`)."""
from __future__ import annotations

from pathlib import Path

import pytest

from core import (
    ProvenanceGraph,
    beat_subdivision,
    beats_per_bar,
    compute_track_bar_grid,
    steps_per_bar,
    track_total_beats_from_grid,
)
from ui.gesso_app import GessoStudioApp


def test_spec025_core_meter_math_and_track_bar_grid() -> None:
    """Verify quarter-note beat math, step counts, and variable-meter bar grid (`4/4` -> `3/4` -> `7/8`)."""
    assert beats_per_bar("4/4") == pytest.approx(4.0)
    assert beats_per_bar("3/4") == pytest.approx(3.0)
    assert beats_per_bar("6/8") == pytest.approx(3.0)
    assert beats_per_bar("7/8") == pytest.approx(3.5)
    assert beats_per_bar("5/4") == pytest.approx(5.0)
    assert beats_per_bar("12/8") == pytest.approx(6.0)

    assert beat_subdivision("4/4") == pytest.approx(1.0)
    assert beat_subdivision("7/8") == pytest.approx(0.5)
    assert steps_per_bar("4/4") == 16
    assert steps_per_bar("3/4") == 12
    assert steps_per_bar("7/8") == 14
    assert steps_per_bar("5/4") == 20

    grid = compute_track_bar_grid(
        12,
        "4/4",
        [{"bar": 5, "time_sig": "3/4"}, {"bar": 9, "time_sig": "7/8"}],
    )
    assert len(grid) == 12
    assert [g["start_beat"] for g in grid[:4]] == [0.0, 4.0, 8.0, 12.0]
    assert [g["start_beat"] for g in grid[4:8]] == [16.0, 19.0, 22.0, 25.0]
    assert [g["start_beat"] for g in grid[8:12]] == [28.0, 31.5, 35.0, 38.5]
    assert grid[0]["is_change"] is True
    assert grid[4]["is_change"] is True and grid[4]["time_sig"] == "3/4"
    assert grid[8]["is_change"] is True and grid[8]["time_sig"] == "7/8"
    assert track_total_beats_from_grid(12, "4/4", [{"bar": 5, "time_sig": "3/4"}, {"bar": 9, "time_sig": "7/8"}]) == pytest.approx(42.0)


def test_spec025_pos01_phrase_meter_piano_steps_and_guide_render(tmp_path: Path) -> None:
    """POS-01: Phrase `3/4` & `7/8` meters update render duration, Piano Roll, Step Sequencer & JSON parity."""
    with GessoStudioApp(tmp_path / "proj_meter_phrase", enable_audio=False) as studio:
        g = studio.controller.graph
        # Default 4/4 omits `time_sig` for 100% hash parity
        assert "time_sig" not in g.get("phrase_piano").payload

        # Set 3/4 on a fresh 4-bar phrase -> 12 beats -> 6.0 s at 120 BPM!
        rp = studio.run_command('phrase.create name="Waltz" bars=4')
        assert rp.ok
        pid = str(rp.data["node"]["id"])
        assert studio.run_command(f"phrase.set_meter {pid} 3/4").ok
        assert g.get(pid).payload["time_sig"] == "3/4"
        assert studio.run_command(f"note.add {pid} pitch=60 beat=0 dur=1 vel=96").ok

        rg = studio.run_command(f"render.run {pid} voice_piano seed=7 engine=guide_synth")
        assert rg.ok
        dur_s = float(rg.data["node"]["payload"]["duration_sec"])
        assert dur_s == pytest.approx(6.0, abs=0.05)

        # Render Piano Roll PNG in 3/4
        assert studio.run_command(f"focus {pid} open_editor=true").ok
        snap_dir = Path("/tmp/super-studio-spec025-golden")
        snap_dir.mkdir(parents=True, exist_ok=True)
        with studio.gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            (snap_dir / "phrase_34_piano.png").write_bytes(ui.render_png())

            # Switch to 7/8 in Step Sequencer -> 14 steps/bar!
            assert studio.run_command(f"phrase.set_meter {pid} 7/8").ok
            studio.phrase_view_mode = "steps"
            studio.step_bar_idx = 1  # Bar 2 starts at beat 3.5!
            ui.apply(studio.notebook.build_update_messages())
            (snap_dir / "phrase_78_steps.png").write_bytes(ui.render_png())

            # Click step 13 (last 16th of 7/8 bar 2) -> beat = 3.5 + 13 * 0.25 = 6.75!
            gx, gy, _gw, _gh = studio._step_grid_rect
            ui.click(gx + 13.5 * studio._step_col_w, gy + 0.5 * studio._step_row_h)
            ui.apply(studio.notebook.build_update_messages())
            beats = [float(n["start_beat"]) for n in g.get(pid).payload["notes"]]
            assert any(abs(b - 6.75) < 1e-4 for b in beats), f"Expected 6.75 in {beats}"

            # Clear row on bar 1 removes only the bar-2 step (respects 3.5 beats/bar!)
            p_row = int(g.get(pid).payload["notes"][-1]["pitch"])
            assert studio.run_command(f"step.clear_row {pid} pitch={p_row} bar=1").ok
            beats_after = [float(n["start_beat"]) for n in g.get(pid).payload["notes"]]
            assert not any(abs(b - 6.75) < 1e-4 for b in beats_after)


def test_spec025_pos02_and_neg01_mid_track_meter_changes_and_validation(tmp_path: Path) -> None:
    """POS-02 + NEG-01: Mid-track meter changes (`4/4` -> `3/4` @ B5 -> `7/8` @ B9), JSON round-trip, Undo & invalid guards."""
    with GessoStudioApp(tmp_path / "proj_meter_track", enable_audio=False) as studio:
        g = studio.controller.graph
        assert studio.run_command("track.set_bars track_song 12").ok
        assert studio.run_command("track.set_meter track_song 3/4 bar=5").ok
        assert studio.run_command("track.set_meter track_song 7/8 bar=9").ok

        tr = g.get("track_song")
        assert tr.payload["meter_changes"] == [{"bar": 5, "time_sig": "3/4"}, {"bar": 9, "time_sig": "7/8"}]
        assert studio._tr_total_beats(tr) == pytest.approx(42.0)

        # JSON save/load round-trip preserves meter_changes identically
        reloaded = ProvenanceGraph.load_json(tmp_path / "proj_meter_track" / "studio.json")
        assert reloaded.get("track_song").payload["meter_changes"] == [
            {"bar": 5, "time_sig": "3/4"},
            {"bar": 9, "time_sig": "7/8"},
        ]

        # Render Track Timeline golden PNG showing `B1 4/4`, `B5 3/4`, `B9 7/8`
        assert studio.run_command("focus track_song open_editor=true").ok
        studio.tr_px_per_beat = 24.0
        snap_dir = Path("/tmp/super-studio-spec025-golden")
        snap_dir.mkdir(parents=True, exist_ok=True)
        with studio.gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            doc = next(m["doc"] for m in msgs if "doc" in m)
            text_cmds = [c for c in doc["screen_commands"] if c.get("type") == "text"]
            texts = " | ".join(str(c.get("text", "")) for c in text_cmds)
            assert "B5 3/4" in texts
            assert "B9 7/8" in texts
            # BUG-031: Bar/meter flag pills must sit strictly inside the dedicated top ruler strip above Lane 0!
            from ui.gesso_app import TR_HEADER_H, TR_RULER_H
            _tx, ty, _tw, _th = studio._tr_rect
            lanes_top = ty + TR_HEADER_H + TR_RULER_H
            for lbl in ("B5 3/4", "B9 7/8"):
                cmd = next(c for c in text_cmds if c.get("text") == lbl)
                assert float(cmd["y"]) + 10.0 <= lanes_top, f"Meter flag {lbl} overlaps Lane 0 ({cmd['y']} vs {lanes_top})"
            (snap_dir / "track_mid_meter_changes.png").write_bytes(ui.render_png())

        # Remove meter change + Undo restores it
        assert studio.run_command("track.remove_meter track_song bar=5").ok
        assert g.get("track_song").payload["meter_changes"] == [{"bar": 9, "time_sig": "7/8"}]
        assert studio.run_command("undo").ok
        assert g.get("track_song").payload["meter_changes"] == [
            {"bar": 5, "time_sig": "3/4"},
            {"bar": 9, "time_sig": "7/8"},
        ]

        # NEG-01: invalid denominators / zero numerators / bar=1 removal reject cleanly
        assert studio.run_command("phrase.set_meter phrase_piano 4/3").ok is False
        assert studio.run_command("track.set_meter track_song 0/4").ok is False
        assert studio.run_command("track.remove_meter track_song bar=1").ok is False


def test_odd_meter_presets_custom_input_and_new_phrase_inherits_track_meter(tmp_path: Path) -> None:
    """Verify `11/8`, `13/8`, `15/16` presets, `Custom…` inline meter entry (`17/16`), and `+ Phrase` inheriting Track meter."""
    from core import TIME_SIG_PRESETS
    from ui.gesso_app import GessoStudioApp

    for odd in ("7/4", "11/8", "13/8", "15/16"):
        assert odd in TIME_SIG_PRESETS

    with GessoStudioApp(tmp_path / "proj_odd_meter", enable_audio=False) as app:
        tr = app._active_track()
        assert tr is not None
        assert app.run_command(f"track.set_meter {tr.id} 11/8").ok
        app.notebook.handle_event({"type": "ready", "viewport": [1440, 840]})

        # Clicking `+ Phrase` while Track is `11/8` inherits `11/8` automatically!
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_new_phrase"})
        p_new = app._active_phrase()
        assert p_new is not None
        assert p_new.payload.get("time_sig") == "11/8"

        # Selecting `Custom…` (`__custom__`) switches to text input and accepts any valid `<num>/<den>` (e.g. `17/16`)!
        app.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "phrase_meter_sel", "value": "__custom__"})
        assert getattr(app, "_pr_meter_custom_mode", False) is True
        app.notebook.handle_event({"type": "widget_event", "kind": "text_input", "id": "phrase_meter_custom_in", "value": "17/16", "submitted": True})
        assert getattr(app, "_pr_meter_custom_mode", False) is False
        p_upd = app._active_phrase()
        assert p_upd is not None and p_upd.payload.get("time_sig") == "17/16"
