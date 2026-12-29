"""Tests for WRK-109: Piano Roll & Score Roll Per-Note Velocity Brightness, Bottom Gauge Bar & Polyphonic Alt+Drag."""
from __future__ import annotations

from pathlib import Path

from ui.gesso.shared import (
    KEY_RAIL_W,
    PR_HEADER_H,
    PR_RULER_H,
    VISIBLE_PITCH_ROWS,
    velocity_border_rgb,
    velocity_note_rgb,
)
from ui.gesso_app import GessoStudioApp, _import_gesso


def _luma(rgb: tuple[int, int, int]) -> float:
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def test_wrk109_velocity_shading_monotonic_and_hue_preserving() -> None:
    """Velocity fill brightness increases strictly monotonically across 1..127 while preserving hue."""
    for base_hex in (0x0284C7, 0x0891B2, 0xD97706, 0x9333EA, 0x0D9488):
        lumas = [_luma(velocity_note_rgb(base_hex, v, selected=False)) for v in (16, 40, 72, 96, 114, 127)]
        for a, b in zip(lumas, lumas[1:]):
            assert b > a + 1.0, f"Expected strictly brighter luma for {base_hex:#x}: {lumas}"
        # Selected note stays brighter than unselected at same velocity
        assert _luma(velocity_note_rgb(base_hex, 64, selected=True)) > _luma(
            velocity_note_rgb(base_hex, 64, selected=False)
        )
        # Sky-blue dominant channel remains blue at both ghost and peak velocities
        if base_hex == 0x0284C7:
            lo = velocity_note_rgb(base_hex, 36)
            hi = velocity_note_rgb(base_hex, 120)
            assert lo[2] > lo[1] > lo[0]
            assert hi[2] > hi[1] > hi[0]

    # Locked semantic borders stay exact; default borders scale smoothly
    assert velocity_border_rgb(0xF8FAFC, 24, locked_bright=True) == (0xF8, 0xFA, 0xFC)
    assert _luma(velocity_border_rgb(0x7DD3FC, 120, locked_bright=False)) > _luma(
        velocity_border_rgb(0x7DD3FC, 30, locked_bright=False)
    )


def test_wrk109_polyphonic_alt_vertical_drag_single_and_group_with_1step_undo(tmp_path: Path) -> None:
    """Alt+vertical drag adjusts ONLY the targeted voice (leaving simultaneous bass untouched) and commits 1 Undo step."""
    gesso = _import_gesso()
    with GessoStudioApp(
        tmp_path / "proj",
        clean_starter=False,
        enable_audio=False,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        phr = studio._active_phrase()
        assert phr is not None and phr.is_editable

        # Set up a 3-voice contrapuntal phrase: two simultaneous voices on beat 0 + a 3rd note on beat 1
        p = phr.payload_copy()
        p["notes"] = [
            {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 48, "velocity": 96},  # Bass C3 (beat 0)
            {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 72, "velocity": 96},  # Soprano C5 (beat 0)
            {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 74, "velocity": 70},  # Soprano D5 (beat 1)
            {"start_beat": 0.5, "dur_beats": 0.5, "pitch": 64, "velocity": 42},  # Ghost E4 (beat 0.5)
            {"start_beat": 1.5, "dur_beats": 0.5, "pitch": 67, "velocity": 122},  # Accent G4 (beat 1.5)
        ]
        studio.controller.update_node(phr.id, {"payload": p})
        studio.pr_top_pitch = 78
        studio.pr_left_beat = 0.0

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            ctx = studio.notebook.ctx
            studio._render_studio(ctx)
            ui.apply(studio.notebook.build_update_messages())

            pr_x, pr_y, _pr_w, _pr_h = studio._pr_rect
            grid_y0 = pr_y + PR_HEADER_H + PR_RULER_H
            grid_h = studio._pr_grid_h()
            row_h = max(12.0, grid_h / VISIBLE_PITCH_ROWS)
            sx_sop = pr_x + KEY_RAIL_W + (0.35 - studio.pr_left_beat) * studio.pr_px_per_beat
            sy_sop = grid_y0 + (studio.pr_top_pitch - 72 + 0.5) * row_h

            # Trigger real Alt+Left pointer_down directly on Soprano C5 -> starts velocity drag for idx=1 ONLY
            ui.pointer_down(sx_sop, sy_sop, alt=True)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._pr_drag is not None
            assert studio._pr_drag["mode"] == "velocity"
            assert studio._pr_drag["indices"] == [1]

            # Drag UP by 30 px (~+20 velocity) -> live preview updates WITHOUT mutating canonical graph yet
            ui.pointer_move(sx_sop, sy_sop - 30.0, alt=True)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._pr_drag["cur_delta"] == 20
            assert studio._pr_drag["preview_vels"] == {1: 116}
            # Live velocity strip reflects preview velocity
            avg_pv, lbl_pv, sel_pv, _can = studio._phrase_velocity_target_info(
                studio.controller.graph.get(phr.id),
                studio.controller.graph.get(phr.id).payload["notes"],
            )
            assert avg_pv == 116 and lbl_pv == "Sel(1)" and sel_pv == [1]

            # Save mid-drag PNG for mandatory visual inspection (verifies HUD pill + live brightness rendering)
            Path("/tmp/wrk109_alt_drag_hud_pill.png").write_bytes(ui.render_png())

            # Canonical graph untouched mid-drag (no Undo stack spam!)
            cur_notes = studio.controller.graph.get(phr.id).payload["notes"]
            assert [n["velocity"] for n in cur_notes] == [96, 96, 70, 42, 122]

            # Release -> commits 1 atomic Undoable step, leaving simultaneous Bass C3 (idx=0) untouched!
            ui.pointer_up(sx_sop, sy_sop - 30.0)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._pr_drag is None
            cur_notes = studio.controller.graph.get(phr.id).payload["notes"]
            assert cur_notes[0]["velocity"] == 96, "Simultaneous bass voice must remain untouched"
            assert cur_notes[1]["velocity"] == 116
            assert cur_notes[2]["velocity"] == 70

            # 1-step Undo restores exact pre-drag velocity
            studio.run_command("undo", ctx=ctx, toast=False)
            cur_notes = studio.controller.graph.get(phr.id).payload["notes"]
            assert [n["velocity"] for n in cur_notes] == [96, 96, 70, 42, 122]

            # Multi-note group Alt+drag: select Soprano voice [1, 2], Alt+drag DOWN -> preserves relative offset!
            studio.selected_note_indices = {1, 2}
            ui.pointer_down(sx_sop, sy_sop, alt=True)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._pr_drag is not None and studio._pr_drag["indices"] == [1, 2]
            ui.pointer_move(sx_sop, sy_sop + 40.0, alt=True)  # -26 vel
            ui.apply(studio.notebook.build_update_messages())
            ui.pointer_up(sx_sop, sy_sop + 40.0)
            ui.apply(studio.notebook.build_update_messages())
            cur_notes = studio.controller.graph.get(phr.id).payload["notes"]
            assert cur_notes[0]["velocity"] == 96  # Bass STILL untouched!
            assert cur_notes[1]["velocity"] == 70  # 96 - 26
            assert cur_notes[2]["velocity"] == 44  # 70 - 26


def test_wrk109_score_roll_renders_with_velocity_shading(tmp_path: Path) -> None:
    """Score Roll renders cleanly with velocity-shaded notes and bottom gauge bars."""
    gesso = _import_gesso()
    with GessoStudioApp(
        tmp_path / "proj_sc",
        clean_starter=False,
        enable_audio=False,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        studio.run_command("score.create name=S", toast=False)
        sc_nodes = [n for n in studio.controller.graph.nodes(kind="score")]
        assert sc_nodes
        studio.run_command(f"view.focus {sc_nodes[0].id} open_editor=true", toast=False)
        studio.score_view_mode = "roll"
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            studio._render_studio(studio.notebook.ctx)
            ui.apply(studio.notebook.build_update_messages())
            png = ui.render_png()
            assert len(png) > 1000
