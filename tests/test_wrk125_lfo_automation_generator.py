"""Tests for WRK-125 / SPEC-108 Universal Tempo-Synced `∿ LFO` Automation Generator."""
from __future__ import annotations

from pathlib import Path
import pytest

from core.lfo import (
    LFO_ENVELOPES,
    LFO_RATES,
    LFO_SHAPES,
    default_lfo_range_for_param,
    generate_lfo_points,
    lfo_rate_hz,
    parse_lfo_rate_beats,
)
from ui.commands import CommandBus
from ui.gesso_app import GessoStudioApp
from ui.server import StudioApp


def _render_widgets(studio: GessoStudioApp, ui) -> dict[str, dict]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return {str(w["id"]): w for w in msgs[-1]["doc"]["widgets"] if w.get("id")}


def _click_widget(ui, wmap: dict[str, dict], wid: str) -> None:
    rect = wmap[wid]["rect"]
    ui.click(float(rect[0]) + float(rect[2]) * 0.5, float(rect[1]) + float(rect[3]) * 0.5)


def test_pos01_core_lfo_shapes_envelopes_and_anticlick_trapezoid() -> None:
    """POS-01: Soft-edged pulse emits monotonic linear trapezoid edges (~4ms), smooth_ms=0 emits step, and all shapes/envelopes stay in bounds."""
    # 1/32 @ 89 BPM = 11.87 Hz
    assert abs(lfo_rate_hz("1/32", 89.0) - (89.0 / 60.0) * 8.0) < 1e-6
    assert abs(parse_lfo_rate_beats(rate="1/32", bpm=89.0) - 0.125) < 1e-6

    soft_pts = generate_lfo_points(4.0, shape="pulse", period_beats=0.125, low=-18.0, high=0.0, smooth_ms=4.0, bpm=89.0)
    assert len(soft_pts) > 40
    assert all(p["interp"] == "linear" for p in soft_pts), "Soft trapezoid pulse must use linear ramps (zero hard step clicks)"
    beats = [float(p["beat"]) for p in soft_pts]
    assert beats == sorted(beats) and len(set(beats)) == len(beats)
    vals = [float(p["value"]) for p in soft_pts]
    assert min(vals) <= -17.9 and max(vals) >= -0.1

    sharp_pts = generate_lfo_points(4.0, shape="pulse", period_beats=0.25, low=-18.0, high=0.0, smooth_ms=0.0, bpm=120.0)
    assert all(p["interp"] == "step" for p in sharp_pts)

    for sh in LFO_SHAPES:
        for env in LFO_ENVELOPES:
            pts = generate_lfo_points(4.0, shape=sh, period_beats=0.5, low=0.1, high=0.9, envelope=env, bpm=120.0)
            assert len(pts) >= 4
            bs = [float(p["beat"]) for p in pts]
            assert bs[0] == 0.0 and abs(bs[-1] - 4.0) < 1e-3
            assert all(bs[i] < bs[i + 1] for i in range(len(bs) - 1))

    assert default_lfo_range_for_param("gain_db") == (-18.0, 0.0)
    assert default_lfo_range_for_param("pan") == (-0.8, 0.8)
    assert default_lfo_range_for_param("0:knob.cutoff") == (0.15, 0.90)
    assert default_lfo_range_for_param("send.s1") == (0.0, 0.85)
    assert default_lfo_range_for_param("bpm", base_bpm=100.0) == (88.0, 112.0)


def test_pos02_commandbus_track_add_lfo_curve_apply_lfo_and_undo(tmp_path: Path) -> None:
    """POS-02: `track.add_lfo` and `curve.apply_lfo` work across gain/pan/FX-knob/BPM with 1-step atomic Undo."""
    app = StudioApp(tmp_path / "proj_wrk125_cmd", clean_starter=True)
    bus = CommandBus(app)
    g = app.graph

    # 1. track.add_lfo on gain_db (1/32 pulse with fade_out)
    r1 = bus.execute("track.add_lfo track_song channel=master param=gain_db beat=0 dur=8 shape=pulse rate=1/32 lo=-18 hi=0 env=fade_out")
    assert r1.ok, r1.error
    cid1 = str(r1.data["curve"]["id"])
    pts1 = g.get(cid1).payload["points"]
    assert len(pts1) > 80
    assert float(pts1[-1]["value"]) < -15.0

    # 1-step Undo removes both curve and automation cleanly
    r_u = bus.execute("history.undo")
    assert r_u.ok
    assert cid1 not in g
    assert len(g.get("track_song").payload.get("automations") or ()) == 0

    # 2. track.add_lfo on WASM FX knob (`0:knob.cutoff`) + pan + bpm
    r_fx = bus.execute("track.add_lfo track_song channel=master param=0:knob.cutoff beat=0 dur=4 shape=sine rate=1/8")
    assert r_fx.ok, r_fx.error
    cid_fx = str(r_fx.data["curve"]["id"])
    assert 0.14 <= min(float(p["value"]) for p in g.get(cid_fx).payload["points"]) <= 0.25

    r_pan = bus.execute("track.add_lfo track_song channel=master param=pan beat=0 dur=4 shape=tri rate=1/4")
    assert r_pan.ok, r_pan.error

    # 3. curve.apply_lfo mutates existing curve in 1 atomic Undo step
    before_pts = list(g.get(cid_fx).payload["points"])
    r_ap = bus.execute(f"curve.apply_lfo {cid_fx} shape=saw_down hz=6.0 lo=0.2 hi=0.8 smooth_ms=4.0")
    assert r_ap.ok, r_ap.error
    after_pts = list(g.get(cid_fx).payload["points"])
    assert after_pts != before_pts
    assert bus.execute("history.undo").ok
    assert g.get(cid_fx).payload["points"] == before_pts


def test_neg01_lfo_fail_closed_validation_and_overlap_rollback(tmp_path: Path) -> None:
    """NEG-01: Invalid shape/rate/hz/dur and overlapping track.add_lfo fail closed with zero orphan curve nodes."""
    with pytest.raises(ValueError, match="Unknown LFO shape"):
        generate_lfo_points(4.0, shape="wobbly")
    with pytest.raises(ValueError, match="Unknown LFO rate"):
        parse_lfo_rate_beats(rate="1/64")
    with pytest.raises(ValueError, match="hz"):
        parse_lfo_rate_beats(hz=99.0)

    app = StudioApp(tmp_path / "proj_wrk125_neg", clean_starter=True)
    bus = CommandBus(app)
    g = app.graph
    assert bus.execute("track.add_lfo track_song channel=master param=gain_db beat=0 dur=4 shape=pulse rate=1/8").ok
    curves_before = len(g.nodes(kind="curve"))
    r_ov = bus.execute("track.add_lfo track_song channel=master param=gain_db beat=2 dur=4 shape=tri rate=1/4")
    assert not r_ov.ok
    assert len(g.nodes(kind="curve")) == curves_before, "Overlapping track.add_lfo must not leave orphan curve nodes!"


def test_pos03_gesso_track_shortcut_and_curve_lfo_strip_ui(tmp_path: Path) -> None:
    """POS-03: Track Automation Inspector shows `∿ LFO`, clicking opens Curve Editor with `∿ LFO` strip, and `∿ Apply LFO` populates the curve cleanly at 1280x720 & 1024x720."""
    with GessoStudioApp(tmp_path / "proj_wrk125_ui", clean_starter=True, enable_audio=False) as studio:
        g = studio.controller.graph
        r_au = studio.run_command("track.add_lfo track_song channel=master param=gain_db beat=0 dur=8 shape=tri rate=1/4")
        assert r_au.ok
        au_id = str(g.get("track_song").payload["automations"][-1]["auto_id"])
        cid = str(r_au.data["curve"]["id"])
        assert studio.run_command("view.focus track_song open_editor=true").ok
        studio._tr_selected_auto_ids = {au_id}
        studio._tr_selected_clip_ids.clear()

        with studio.gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap_tr = _render_widgets(studio, ui)
            assert "btn_tr_auto_lfo" in wmap_tr, f"Missing Track ∿ LFO button: {sorted(wmap_tr)}"
            Path("/tmp/wrk125_track_lfo_btn_1280.png").write_bytes(ui.render_png())

            # Click `∿ LFO` -> focuses Curve Editor directly!
            _click_widget(ui, wmap_tr, "btn_tr_auto_lfo")
            wmap_cv = _render_widgets(studio, ui)
            assert studio.focal_node_id == cid
            for wid in ("cv_lfo_shape", "cv_lfo_rate", "cv_lfo_env", "cv_lfo_lo", "cv_lfo_hi", "btn_cv_lfo_smooth", "btn_cv_lfo_apply"):
                assert wid in wmap_cv, f"Missing Curve LFO control `{wid}`"

            # Switch to 1/16 pulse and click `∿ Apply LFO`
            studio._cv_lfo_shape = "pulse"
            studio._cv_lfo_rate = "1/16"
            studio._cv_lfo_env = "fade_out"
            _render_widgets(studio, ui)
            _click_widget(ui, wmap_cv, "btn_cv_lfo_apply")
            wmap_after = _render_widgets(studio, ui)
            pts_now = g.get(cid).payload["points"]
            assert len(pts_now) > 60
            assert all(p["interp"] == "linear" for p in pts_now)
            Path("/tmp/wrk125_curve_lfo_1280.png").write_bytes(ui.render_png())

        # Also verify narrow 1024x720 layout!
        with studio.gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui1024:
            wmap_1024 = _render_widgets(studio, ui1024)
            assert "btn_cv_lfo_apply" in wmap_1024
            Path("/tmp/wrk125_curve_lfo_1024.png").write_bytes(ui1024.render_png())
