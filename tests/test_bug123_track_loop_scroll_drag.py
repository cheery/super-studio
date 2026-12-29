"""Tests for `BUG-123`: Track Loop Ruler wheel-scrolling, edge auto-scroll, resize handles & Shift-click extend."""
from __future__ import annotations

from pathlib import Path
import pytest

from ui.gesso_app import GessoStudioApp


def _setup_long_track_app(tmp_path: Path, *, bars: int = 36, px_per_beat: float = 36.0) -> GessoStudioApp:
    app = GessoStudioApp(tmp_path / "proj_bug123", clean_starter=True, enable_audio=False)
    app.run_command("track.create name='Long Song'")
    tr = app._active_track()
    assert tr is not None
    tp = tr.payload_copy()
    tp["length_bars"] = bars
    app.controller.graph.update_node(tr.id, tp)
    app.view_mode = "editor"
    app.selected_node_id = tr.id
    app.tr_px_per_beat = px_per_beat
    app.tr_left_beat = 0.0
    app._render_studio(app.notebook.ctx)
    return app


def test_bug123_track_ruler_has_capture_wheel_and_wheel_scrolls_mid_drag(tmp_path: Path) -> None:
    app = _setup_long_track_app(tmp_path, bars=36, px_per_beat=40.0)
    try:
        ctx = app.notebook.ctx
        app._render_studio(ctx)
        ruler_hr = next((hr for hr in ctx.screen.hit_regions if hr.id == "track_ruler"), None)
        assert ruler_hr is not None, "track_ruler hit region missing"
        assert ruler_hr.capture_drag is True
        assert ruler_hr.capture_wheel is True, "track_ruler must set capture_wheel=True (BUG-052/BUG-123)"

        vis_b = app._tr_visible_beats(app._active_track())
        assert vis_b < 40.0, f"expected zoomed-in viewport (< 40 beats), got {vis_b}"

        # Start loop drag at Bar 2 (beat 4.0)
        lx_start = 4.0 * app.tr_px_per_beat
        app._handle_track_ruler_pointer_down(ctx, lx_start, 8.0, "left")
        assert app._tr_ruler_drag is not None

        # Scroll mouse wheel right while still holding left mouse button!
        for _ in range(20):
            handled = app._handle_track_wheel(ctx, "track_ruler", 0.0, -2.0, {"local": [lx_start + 200.0, 8.0]})
            assert handled is True

        assert app.tr_left_beat > 40.0, f"wheel mid-drag failed to scroll timeline: left={app.tr_left_beat}"
        assert app._tr_loop_enabled is True
        assert app._tr_loop_range is not None
        lb0, lb1 = app._tr_loop_range
        assert lb0 == pytest.approx(4.0, abs=0.01)
        assert lb1 > vis_b + 20.0, f"loop end ({lb1}) should extend well past initial viewport ({vis_b})"

        # Also verify wheel works mid-drag even if pointer drifted outside track_ruler (rid == "")
        prev_left = app.tr_left_beat
        assert app._handle_track_wheel(ctx, "", 0.0, -2.0, {}) is True
        assert app.tr_left_beat > prev_left
    finally:
        app.close()


def test_bug123_track_ruler_edge_auto_scroll_both_directions(tmp_path: Path) -> None:
    app = _setup_long_track_app(tmp_path, bars=36, px_per_beat=40.0)
    try:
        ctx = app.notebook.ctx
        grid_w = app._tr_ruler_grid_w(app._active_track())

        # Start dragging at beat 8.0, then hold pointer past the right edge
        app._handle_track_ruler_pointer_down(ctx, 8.0 * app.tr_px_per_beat, 8.0, "left")
        app._handle_track_ruler_pointer_move(ctx, grid_w + 24.0)
        # Simulate 30 Hz auto-scroll ticks holding pointer past right edge
        ticks_scrolled = 0
        for _ in range(25):
            if app._step_track_ruler_auto_scroll(ctx, force=True):
                ticks_scrolled += 1
        assert ticks_scrolled >= 15
        assert app.tr_left_beat > 20.0
        assert app._tr_loop_range is not None
        assert app._tr_loop_range[0] == pytest.approx(8.0, abs=0.01)
        assert app._tr_loop_range[1] > 40.0

        # Now pull pointer past the left edge -> auto-scrolls back left!
        right_left_beat = app.tr_left_beat
        app._handle_track_ruler_pointer_move(ctx, -20.0)
        left_ticks = 0
        for _ in range(15):
            if app._step_track_ruler_auto_scroll(ctx, force=True):
                left_ticks += 1
        assert left_ticks >= 5
        assert app.tr_left_beat < right_left_beat - 5.0
    finally:
        app.close()


def test_bug123_draggable_loop_handles_and_shift_click_extend(tmp_path: Path) -> None:
    app = _setup_long_track_app(tmp_path, bars=36, px_per_beat=36.0)
    try:
        ctx = app.notebook.ctx
        # Existing loop: Bars 2..4 (beats 4..16)
        app._tr_loop_range = (4.0, 16.0)
        app._tr_loop_enabled = True

        # 1. Grab RIGHT cyan bracket handle (beat 16) and drag it to beat 24 -> start stays pinned at 4!
        lx_right = (16.0 - app.tr_left_beat) * app.tr_px_per_beat
        app._handle_track_ruler_pointer_down(ctx, lx_right - 2.0, 8.0, "left")
        assert app._tr_ruler_drag is not None and app._tr_ruler_drag["mode"] == "resize_end"
        app._handle_track_ruler_pointer_move(ctx, (24.0 - app.tr_left_beat) * app.tr_px_per_beat)
        assert app._tr_loop_range == pytest.approx((4.0, 24.0), abs=0.01)
        app._tr_ruler_drag = None

        # 2. Grab LEFT cyan bracket handle (beat 4) and drag it to beat 8 -> end stays pinned at 24!
        lx_left = (4.0 - app.tr_left_beat) * app.tr_px_per_beat
        app._handle_track_ruler_pointer_down(ctx, lx_left + 2.0, 8.0, "left")
        assert app._tr_ruler_drag is not None and app._tr_ruler_drag["mode"] == "resize_start"
        app._handle_track_ruler_pointer_move(ctx, (8.0 - app.tr_left_beat) * app.tr_px_per_beat)
        assert app._tr_loop_range == pytest.approx((8.0, 24.0), abs=0.01)
        app._tr_ruler_drag = None

        # 3. Scroll way right to beat 80, then Shift+Click at beat 96 (Bar 25) -> extends loop to (8, 96+)!
        app._set_tr_left_beat(80.0)
        lx_bar25 = (96.0 - app.tr_left_beat) * app.tr_px_per_beat
        app._handle_track_ruler_pointer_down(ctx, lx_bar25, 8.0, "left", shift_held=True)
        assert app._tr_loop_range is not None
        assert app._tr_loop_range[0] == pytest.approx(8.0, abs=0.01)
        assert app._tr_loop_range[1] >= 96.0
        app._tr_ruler_drag = None

        # 4. Ctrl+Wheel on track_ruler zooms cleanly
        old_zoom = app.tr_px_per_beat
        app._handle_track_wheel(ctx, "track_ruler", 0.0, 1.0, {"modifiers": {"ctrl": True}})
        assert app.tr_px_per_beat > old_zoom
    finally:
        app.close()
