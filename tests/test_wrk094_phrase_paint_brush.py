"""Tests for WRK-094 / SPEC-086: Phrase Editor Paint Brush (`✎ Paint`) & Mask-Lock gap splitting."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from core.phrase_paint import (
    apply_paint_spans_to_notes,
    build_paint_stroke_spans,
    format_paint_spans,
    parse_paint_spans,
    phrase_mask_allowed_intervals,
    sample_paint_stroke_cells,
)
from ui.gesso_app import GessoStudioApp


def _make_mask_payload(notes: list[dict[str, Any]], length_bars: float = 2.0) -> dict[str, Any]:
    return {
        "name": "Chord Mask",
        "length_bars": length_bars,
        "time_sig": "4/4",
        "notes": notes,
    }


def _em_f_em_mask() -> dict[str, Any]:
    """2-bar 4/4 mask: Em [0..4), F [4..6), Em [6..8). Pitch E (pc=4) has a gap at [4..6)."""
    return _make_mask_payload(
        [
            {"pitch": 52, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 80},
            {"pitch": 55, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 80},
            {"pitch": 59, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 80},
            {"pitch": 53, "start_beat": 4.0, "dur_beats": 2.0, "velocity": 80},
            {"pitch": 57, "start_beat": 4.0, "dur_beats": 2.0, "velocity": 80},
            {"pitch": 60, "start_beat": 4.0, "dur_beats": 2.0, "velocity": 80},
            {"pitch": 52, "start_beat": 6.0, "dur_beats": 2.0, "velocity": 80},
            {"pitch": 55, "start_beat": 6.0, "dur_beats": 2.0, "velocity": 80},
            {"pitch": 59, "start_beat": 6.0, "dur_beats": 2.0, "velocity": 80},
        ],
        length_bars=2.0,
    )


def test_core_paint_left_to_right_merge_and_mask_lock_gap_split() -> None:
    """POS-01 & POS-02: L->R merges into one note, except across Mask+Lock gaps (or real rests)."""
    snap = 0.5
    cells = sample_paint_stroke_cells(
        [(0.05, 64), (7.6, 64)],  # fast single-jump sweep across 8 beats on E4!
        lambda b: (int(b / snap) * snap, (int(b / snap) + 1) * snap),
    )
    assert len(cells) == 16

    # Without mask (or Lock OFF / Free): merges into ONE 8-beat note
    free_spans = build_paint_stroke_spans(cells, mask_payload=_em_f_em_mask(), mask_enforced=False)
    assert free_spans == [{"pitch": 64, "start_beat": 0.0, "dur_beats": 8.0}]

    # With Mask + Lock ON: splits cleanly around F [4..6) into [0..4) and [6..8)!
    locked_spans = build_paint_stroke_spans(cells, mask_payload=_em_f_em_mask(), mask_enforced=True)
    assert locked_spans == [
        {"pitch": 64, "start_beat": 0.0, "dur_beats": 4.0},
        {"pitch": 64, "start_beat": 6.0, "dur_beats": 2.0},
    ]

    # Real mask rest (1-beat silence between identical Em chords): splits cleanly across the rest!
    rest_mask = _make_mask_payload(
        [
            {"pitch": 52, "start_beat": 0.0, "dur_beats": 1.5, "velocity": 80},
            {"pitch": 52, "start_beat": 2.5, "dur_beats": 1.5, "velocity": 80},
        ],
        length_bars=1.0,
    )
    rest_ivs = phrase_mask_allowed_intervals(rest_mask, 64, 0.0, 4.0)
    assert rest_ivs == [(0.0, 1.5), (2.5, 4.0)]

    # Common tone across adjacent chords (Em [0..4) -> C [4..8), both contain E!): stays connected!
    common_mask = _make_mask_payload(
        [
            {"pitch": 52, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 80},
            {"pitch": 55, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 80},
            {"pitch": 59, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 80},
            {"pitch": 48, "start_beat": 4.0, "dur_beats": 4.0, "velocity": 80},
            {"pitch": 52, "start_beat": 4.0, "dur_beats": 4.0, "velocity": 80},
            {"pitch": 55, "start_beat": 4.0, "dur_beats": 4.0, "velocity": 80},
        ],
        length_bars=2.0,
    )
    assert phrase_mask_allowed_intervals(common_mask, 64, 0.0, 8.0) == [(0.0, 8.0)]

    # Looping 2-bar mask over 4-bar sweep: splits cleanly in both cycles
    loop_ivs = phrase_mask_allowed_intervals(_em_f_em_mask(), 64, 0.0, 16.0)
    assert loop_ivs == [(0.0, 4.0), (6.0, 12.0), (14.0, 16.0)]


def test_core_paint_vertical_melody_rewind_and_existing_coalesce() -> None:
    """POS-03: Vertical drag paints melody, pulling left rewinds, existing same-pitch notes coalesce safely."""
    snap = 0.5
    cb = lambda b: (int(b / snap) * snap, (int(b / snap) + 1) * snap)

    # Sweep E4 [0..3), rewind back to [0..2), then move up to G4 [2..4)
    cells = sample_paint_stroke_cells(
        [(0.1, 64), (2.6, 64), (1.6, 64), (2.1, 67), (3.6, 67)],
        cb,
    )
    spans = build_paint_stroke_spans(cells)
    assert spans == [
        {"pitch": 64, "start_beat": 0.0, "dur_beats": 2.0},
        {"pitch": 67, "start_beat": 2.0, "dur_beats": 2.0},
    ]

    # Coalesce with existing E4 [0..1) (preserving custom vel=110) while keeping untouched C4 intact
    existing = [
        {"pitch": 60, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 70},
        {"pitch": 64, "start_beat": 0.0, "dur_beats": 1.0, "velocity": 110},
        {"pitch": 64, "start_beat": 6.0, "dur_beats": 2.0, "velocity": 100},
    ]
    merged, affected = apply_paint_spans_to_notes(
        existing,
        [{"pitch": 64, "start_beat": 0.5, "dur_beats": 7.0}],
        velocity=96,
        merge_existing=True,
        mask_payload=_em_f_em_mask(),
        mask_enforced=True,
    )
    # Mask+Lock keeps gap [4..6) open -> E4 [0..4) (vel 110) and E4 [6..8) (vel 100), C4 untouched!
    assert len(merged) == 3
    e_notes = [n for n in merged if n["pitch"] == 64]
    assert [(n["start_beat"], n["dur_beats"], n["velocity"]) for n in e_notes] == [
        (0.0, 4.0, 110),
        (6.0, 2.0, 100),
    ]
    assert len(affected) == 2

    # Roundtrip compact span parser + fail-closed validation
    txt = format_paint_spans(spans)
    assert txt == "64:0:2,67:2:2"
    assert parse_paint_spans(txt) == spans
    with pytest.raises(ValueError):
        parse_paint_spans("")
    with pytest.raises(ValueError):
        parse_paint_spans("999:0:1")
    with pytest.raises(ValueError):
        parse_paint_spans("64:0:0.01")


def test_commandbus_phrase_paint_atomic_undo_and_fail_closed(tmp_path: Path) -> None:
    """`phrase.paint` enforces Mask+Lock, supports 1-step Undo/Redo, and fails closed on derived/blocked."""
    with GessoStudioApp(tmp_path / "paint_cmd", enable_audio=False) as app:
        g = app.controller.graph
        mask = g.create_node("phrase", _em_f_em_mask(), name="Chords Mask")
        phr = g.create_node(
            "phrase",
            {"name": "Lead", "length_bars": 2.0, "time_sig": "4/4", "notes": []},
            name="Lead",
            metadata={"mask_phrase_id": mask.id, "mask_enforce": True},
        )
        app.controller._save()

        # Blocked-only stroke inside F [4..6) on E4 fails closed with zero undo growth
        undo_before = len(g._undo_stack)
        bad = app.run_command(f"phrase.paint {phr.id} spans=64:4:2", toast=False)
        assert not bad.ok
        assert "Mask" in bad.summary
        assert len(g._undo_stack) == undo_before
        assert g.get(phr.id).payload["notes"] == []

        # Paint E4 across full 8 beats -> Mask+Lock splits cleanly into [0..4) and [6..8) in 1 Undo step
        res = app.run_command(f"phrase.paint {phr.id} spans=64:0:8", toast=False)
        assert res.ok, res.summary
        assert len(g._undo_stack) == undo_before + 1
        notes = g.get(phr.id).payload["notes"]
        assert [(int(n["pitch"]), float(n["start_beat"]), float(n["dur_beats"])) for n in notes] == [
            (64, 0.0, 4.0),
            (64, 6.0, 2.0),
        ]

        # Single-step Undo reverts the entire paint stroke!
        u = app.run_command("history.undo", toast=False)
        assert u.ok
        assert g.get(phr.id).payload["notes"] == []

        # Redo brings both split notes back cleanly
        r = app.run_command("history.redo", toast=False)
        assert r.ok
        assert len(g.get(phr.id).payload["notes"]) == 2

        # Switch Mask to Free -> exact same sweep merges into ONE continuous 8-beat note!
        g.get(phr.id).metadata["mask_enforce"] = False
        res_free = app.run_command(f"phrase.paint {phr.id} spans=64:0:8", toast=False)
        assert res_free.ok, res_free.summary
        notes_free = g.get(phr.id).payload["notes"]
        assert [(int(n["pitch"]), float(n["start_beat"]), float(n["dur_beats"])) for n in notes_free] == [(64, 0.0, 8.0)]

        # Derived/immutable phrase fails closed
        derived = app.run_command('phrase.chords "i | II" name="Derived"', toast=False)
        assert derived.ok
        dpid = derived.data["node"]["id"]
        bad_d = app.run_command(f"phrase.paint {dpid} spans=64:0:2", toast=False)
        assert not bad_d.ok


def test_gesso_paint_brush_ui_drag_mask_lock_and_png_render(tmp_path: Path) -> None:
    """Headless Gesso end-to-end test: toggle Paint (`B`), sweep across Mask+Lock gap, verify PNG & Undo."""
    with GessoStudioApp(tmp_path / "paint_ui", enable_audio=False) as app:
        gesso = app.gesso
        g = app.controller.graph
        mask = g.create_node("phrase", _em_f_em_mask(), name="Chords Em-F-Em")
        phr = g.create_node(
            "phrase",
            {
                "name": "Paint Melody",
                "length_bars": 2.0,
                "time_sig": "4/4",
                "notes": [{"pitch": 64, "start_beat": 0.0, "dur_beats": 1.0, "velocity": 100}],
            },
            name="Paint Melody",
            metadata={"mask_phrase_id": mask.id, "mask_enforce": True},
        )
        app.controller._save()
        app.selection_by_kind["phrase"] = phr.id
        app.focal_node_id = phr.id
        app.view_mode = "editor"
        app.phrase_view_mode = "piano"
        app.pr_top_pitch = 72
        app.pr_left_beat = 0.0
        app.pr_px_per_beat = 72.0
        app.snap_beats = 0.5

        with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_pr_paint_mode" in wmap
            assert "btn_pr_cut_mode" in wmap
            pr_b = wmap["btn_pr_paint_mode"]["rect"]

            # 1. Click `✎ Paint` button to arm Paint Brush mode
            assert not bool(getattr(app, "_pr_paint_mode", False))
            ui.click(pr_b[0] + pr_b[2] * 0.5, pr_b[1] + pr_b[3] * 0.5)
            ui.apply(app.notebook.build_update_messages())
            assert bool(getattr(app, "_pr_paint_mode", False))
            assert not bool(getattr(app, "_pr_cut_mode", False))

            # 2. Compute exact screen coordinates on E4 (64) from beat 0.6 -> beat 7.6 across Mask+Lock gap [4..6)
            pr_x, pr_y, _pr_w, pr_h = app._pr_rect
            grid_y0 = pr_y + 28.0 + 20.0  # PR_HEADER_H + PR_RULER_H
            grid_h = app._pr_grid_h()
            row_h = max(12.0, grid_h / 24.0)
            y_e4 = grid_y0 + (app.pr_top_pitch - 64 + 0.5) * row_h
            x_start = pr_x + 52.0 + (0.6 - app.pr_left_beat) * app.pr_px_per_beat
            x_end = pr_x + 52.0 + (7.6 - app.pr_left_beat) * app.pr_px_per_beat

            # Sweep left-to-right across the Mask+Lock gap [4..6)
            ui.pointer_down(x_start, y_e4)
            ui.apply(app.notebook.build_update_messages())
            ui.pointer_move(x_end, y_e4)
            ui.apply(app.notebook.build_update_messages())

            assert app._pr_drag is not None and app._pr_drag["mode"] == "paint"
            assert app._pr_drag["preview_spans"] == [
                {"pitch": 64, "start_beat": 0.5, "dur_beats": 3.5},
                {"pitch": 64, "start_beat": 6.0, "dur_beats": 2.0},
            ]

            # Save live-preview PNG for mandatory visual inspection
            out_preview = Path("/tmp/wrk094_paint_mode_live_mask_lock_preview.png")
            out_preview.write_bytes(ui.render_png())
            assert out_preview.stat().st_size > 5000

            # Release pointer -> atomic commit coalescing existing E4 [0..1) + [0.5..4) => [0..4), and [6..8)!
            ui.pointer_up(x_end, y_e4)
            ui.apply(app.notebook.build_update_messages())
            assert app._pr_drag is None
            committed = g.get(phr.id).payload["notes"]
            assert [(int(n["pitch"]), float(n["start_beat"]), float(n["dur_beats"])) for n in committed] == [
                (64, 0.0, 4.0),
                (64, 6.0, 2.0),
            ]

            out_committed = Path("/tmp/wrk094_paint_mode_committed.png")
            out_committed.write_bytes(ui.render_png())
            assert out_committed.stat().st_size > 5000

            # 1-step Undo reverts the entire paint stroke back to the original single E4 [0..1)!
            assert app.run_command("history.undo", toast=False).ok
            restored = g.get(phr.id).payload["notes"]
            assert [(int(n["pitch"]), float(n["start_beat"]), float(n["dur_beats"])) for n in restored] == [(64, 0.0, 1.0)]

            # Right-click Piano Roll exits Paint Mode cleanly
            ui.pointer_down(x_start, y_e4, button="right")
            ui.pointer_up(x_start, y_e4, button="right")
            ui.apply(app.notebook.build_update_messages())
            assert not bool(getattr(app, "_pr_paint_mode", False))

            # Hotkey `B` re-enables Paint Mode, `C` switches mutually-exclusively to Cut Mode, `Esc` exits
            ui.key("b")
            ui.apply(app.notebook.build_update_messages())
            assert bool(getattr(app, "_pr_paint_mode", False))
            ui.key("c")
            ui.apply(app.notebook.build_update_messages())
            assert not bool(getattr(app, "_pr_paint_mode", False))
            assert bool(getattr(app, "_pr_cut_mode", False))
            ui.key("Escape")
            ui.apply(app.notebook.build_update_messages())
            assert not bool(getattr(app, "_pr_cut_mode", False))

            # Piano Roll draggable vertical pitch scrollbar (`piano_roll_vscroll`) + note-density radar ticks!
            assert "piano_roll_vscroll" in app._list_vscroll_rects
            vx, vy, vw_s, vh_s = app._list_vscroll_rects["piano_roll_vscroll"]
            top_before = app.pr_top_pitch
            # Click near bottom of scrollbar track -> scrolls down into low bass octaves!
            ui.click(vx + vw_s * 0.5, vy + vh_s * 0.85)
            ui.apply(app.notebook.build_update_messages())
            assert app.pr_top_pitch < top_before - 10
            low_top = app.pr_top_pitch
            # Drag scrollbar thumb upward -> scrolls cleanly up toward high octaves!
            ui.drag((vx + vw_s * 0.5, vy + vh_s * 0.85), (vx + vw_s * 0.5, vy + vh_s * 0.15), steps=5)
            ui.apply(app.notebook.build_update_messages())
            assert app.pr_top_pitch > low_top + 20
            # Wheel directly over `piano_roll_vscroll` also scrolls pitch smoothly!
            before_w = app.pr_top_pitch
            ui.wheel(vx + vw_s * 0.5, vy + vh_s * 0.5, dy=-2.0)
            ui.apply(app.notebook.build_update_messages())
            assert app.pr_top_pitch < before_w
            Path("/tmp/pr_vscroll_check.png").write_bytes(ui.render_png())
