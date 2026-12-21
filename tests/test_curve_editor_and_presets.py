"""Tests for SPEC-028 (`WRK-028`): 1-Click Automation Presets & Interactive GPU `curve` Kind Editor."""
from __future__ import annotations

from pathlib import Path


def test_spec028_automation_presets_and_interactive_curve_editor(tmp_path: Path) -> None:
    from ui.gesso_app import GessoStudioApp

    app = GessoStudioApp(tmp_path / "curve_proj", enable_audio=False, start_audio_device=False)
    try:
        g = app.controller.graph
        tr = app._active_track()
        assert tr is not None
        app.run_command(f"view.focus {tr.id} open_editor=true")

        # POS-01: 1-Click Automation Preset (`duck`: 0 -> -6 -> -6 -> 0 dB)
        res = app.run_command(f"track.add_auto_preset {tr.id} preset=duck lane=lane_piano beat=4 dur=4")
        assert res.ok, res.error
        au_id = str(res.data["auto_id"])
        cv_id = str(res.data["curve_id"])
        cv = g.get(cv_id)
        assert cv.kind == "curve"
        assert cv.payload["unit"] == "dB"
        pts = cv.payload["points"]
        assert len(pts) == 4
        assert float(pts[1]["value"]) == -6.0 and float(pts[2]["value"]) == -6.0

        # Pan sweep preset too!
        res_pan = app.run_command(f"track.add_auto_preset {tr.id} preset=pan_lr lane=lane_piano beat=0 dur=4")
        assert res_pan.ok
        cv_pan = g.get(str(res_pan.data["curve_id"]))
        assert cv_pan.payload["unit"] == "pan"
        assert float(cv_pan.payload["points"][0]["value"]) == -0.8
        assert float(cv_pan.payload["points"][-1]["value"]) == 0.8

        # NEG-01: unknown preset rejected cleanly
        assert app.run_command(f"track.add_auto_preset {tr.id} preset=laser").ok is False

        # POS-02: Focus `curve` node -> Interactive GPU Curve Editor (add, drag-move, toggle step, delete, undo)
        app._tr_selected_auto_id = au_id
        app.run_command(f"view.focus {cv_id} open_editor=true")
        with app.gesso.HeadlessSession(app.notebook, 1280, 760, software=True) as ui:
            def _sync() -> None:
                ui.apply(app.notebook.build_update_messages())

            _sync()
            ccx, ccy, _ccw, _cch = app._curve_rect

            # Click empty area at (beat=2.0, value=+2.0 dB) to add a breakpoint
            lx_new, ly_new = app._curve_bv_to_local(g.get(cv_id), 2.0, 2.0)
            ui.click(ccx + lx_new, ccy + ly_new)
            _sync()
            assert len(g.get(cv_id).payload["points"]) == 5

            # Drag that newly added breakpoint downward to ~-12 dB
            lx_drag_to, ly_drag_to = app._curve_bv_to_local(g.get(cv_id), 2.0, -12.0)
            ui.drag((ccx + lx_new, ccy + ly_new), (ccx + lx_drag_to, ccy + ly_drag_to), steps=5)
            _sync()
            mid_pt = min(g.get(cv_id).payload["points"], key=lambda p: abs(float(p["beat"]) - 2.0))
            assert float(mid_pt["value"]) <= -8.0

            # Toggle Step mode via button
            doc = next(m["doc"] for m in reversed(app.notebook.build_update_messages()) if "doc" in m)
            wmap = {w["id"]: w["rect"] for w in doc["widgets"]}
            rx, ry, rw, rh = wmap["btn_cv_tog_interp"]
            ui.click(rx + rw * 0.5, ry + rh * 0.5)
            _sync()
            assert any(str(p.get("interp")) == "step" for p in g.get(cv_id).payload["points"])

            # Save PNG for visual inspection!
            out_png = Path("/tmp/curve_editor_spec028.png")
            out_png.write_bytes(ui.render_png())
            assert out_png.stat().st_size > 5000

            # Delete selected breakpoint via button -> back to 4 points
            rx2, ry2, rw2, rh2 = wmap["btn_cv_del_pt"]
            ui.click(rx2 + rw2 * 0.5, ry2 + rh2 * 0.5)
            _sync()
            assert len(g.get(cv_id).payload["points"]) == 4

            # NEG-01: Deleting down to 1 point succeeds, then deleting the last point fails cleanly
            while len(g.get(cv_id).payload["points"]) > 1:
                assert app.run_command(f"curve.delete_point {cv_id} idx=0").ok
            assert app.run_command(f"curve.delete_point {cv_id} idx=0").ok is False

            # Undo restores deleted point!
            assert app.run_command("undo").ok
            assert len(g.get(cv_id).payload["points"]) == 2
    finally:
        app.close()
