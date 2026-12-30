"""Tests for `WRK-117` (`SPEC-102`): Freehand Gesture & UPIC Canvas (`∿ Draw` Tab in Phrase Editor)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from core.gesture_canvas import (
    StrokePoint,
    erase_notes_by_stroke,
    format_stroke_points,
    parse_stroke_points,
    simplify_wave_stroke,
    synthesize_arc_stroke,
    synthesize_cloud_stroke,
    synthesize_ribbon_stroke,
)
from core.harmony import scale_pitch_classes
from core.kinds import _normalize_phrase
from ui.gesso_app import GessoStudioApp


def _render_widgets(studio: GessoStudioApp, ui: Any) -> dict[str, dict[str, Any]]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}


def _render_doc(studio: GessoStudioApp, ui: Any) -> dict[str, Any]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return msgs[-1]["doc"]


def _assert_no_overlap(wmap: dict[str, dict[str, Any]], ids: list[str]) -> None:
    rects = [(wid, wmap[wid]["rect"]) for wid in ids if wid in wmap]
    for i, (id_a, a) in enumerate(rects):
        for id_b, b in rects[i + 1 :]:
            ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
            oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
            assert not (ox > 0.5 and oy > 0.5), f"Widget overlap `{id_a}` {a} vs `{id_b}` {b}"


def _simulate_gd_stroke(
    studio: GessoStudioApp,
    ui: Any,
    screen_pts: list[tuple[float, float]],
    *,
    button: str = "left",
) -> None:
    assert len(screen_pts) >= 2
    x0, y0 = screen_pts[0]
    studio.notebook.handle_event(
        {
            "type": "pointer_down",
            "region_id": "gesture_draw_canvas",
            "button": button,
            "screen": [x0, y0],
            "clicks": 1,
        }
    )
    for sx, sy in screen_pts[1:]:
        studio.notebook.handle_event(
            {
                "type": "pointer_move",
                "region_id": "gesture_draw_canvas",
                "dragging": True,
                "screen": [sx, sy],
            }
        )
    studio.notebook.handle_event(
        {
            "type": "pointer_up",
            "region_id": "gesture_draw_canvas",
            "button": button,
            "screen": list(screen_pts[-1]),
        }
    )
    _render_widgets(studio, ui)


def test_core_gesture_canvas_pure_primitives() -> None:
    """Verify pure stdlib stroke codec and all 5 brush synthesizers (`SPEC-102`)."""
    raw_pts = [
        StrokePoint(beat=0.13, pitch_f=60.0, t_sec=0.0),
        StrokePoint(beat=1.47, pitch_f=67.3, t_sec=0.22),
        StrokePoint(beat=3.19, pitch_f=64.1, t_sec=0.58),
        StrokePoint(beat=5.82, pitch_f=72.4, t_sec=0.95),
    ]
    encoded = format_stroke_points(raw_pts)
    decoded = parse_stroke_points(encoded)
    assert len(decoded) == len(raw_pts)
    assert abs(decoded[1].beat - 1.47) < 1e-3

    # POS-01: Arc produces unquantized fractional beats + velocity breathing
    arc_notes = synthesize_arc_stroke(raw_pts, density=0.55, vel_base=86)
    assert len(arc_notes) >= 3
    has_unquantized = any(abs((float(Decimal(str(n["start_beat"]))) * 4.0) - round(float(Decimal(str(n["start_beat"]))) * 4.0)) > 0.03 for n in arc_notes)
    assert has_unquantized, f"Expected non-grid beats in freehand arc: {arc_notes}"

    # POS-02: Cloud is deterministic by seed & honors scale snap
    d_dorian = tuple(sorted(scale_pitch_classes("D dorian")))
    c1 = synthesize_cloud_stroke(raw_pts, density=0.6, spread_st=7.0, snap_pcs=d_dorian, seed=42)
    c2 = synthesize_cloud_stroke(raw_pts, density=0.6, spread_st=7.0, snap_pcs=d_dorian, seed=42)
    c3 = synthesize_cloud_stroke(raw_pts, density=0.6, spread_st=7.0, snap_pcs=d_dorian, seed=43)
    assert c1 == c2 and len(c1) >= 4
    assert c1 != c3
    assert all((int(n["pitch"]) % 12) in d_dorian for n in c1)

    # POS-03: Ribbon creates sustained overlapping strata for all harmony modes
    for mode, min_voices in (("unison", 1), ("fifth", 2), ("triad", 3), ("cluster", 3)):
        rib = synthesize_ribbon_stroke(raw_pts, harmony_mode=mode, snap_pcs=d_dorian)
        assert len(rib) >= min_voices
        assert all(float(Decimal(str(n["dur_beats"]))) >= 0.75 for n in rib)

    # POS-04: Wave simplifies cleanly into bounded [0, 1] automation curve points
    dense_wave = [StrokePoint(beat=i * 0.25, pitch_f=40.0 + 35.0 * (i / 40.0), t_sec=i * 0.02) for i in range(41)]
    w_pts = simplify_wave_stroke(dense_wave, y_min=36.0, y_max=84.0, max_points=20)
    assert 2 <= len(w_pts) <= 20
    assert all(0.0 <= float(Decimal(str(p["value"]))) <= 1.0 for p in w_pts)
    assert float(Decimal(str(w_pts[-1]["value"]))) > float(Decimal(str(w_pts[0]["value"])))

    # POS-05: Erase removes only notes inside spatial stroke radius
    kept, removed = erase_notes_by_stroke(
        [
            {"start_beat": "1.50", "duration_beats": "0.5", "pitch": 67, "velocity": 80},
            {"start_beat": "12.0", "duration_beats": "1.0", "pitch": 42, "velocity": 80},
        ],
        raw_pts,
        beat_radius=0.8,
        pitch_radius=3.0,
    )
    assert removed == 1 and len(kept) == 1 and kept[0]["pitch"] == 42

    # Schema invariant: default view_mode="piano" is omitted (zero v1 golden-fixture drift!)
    p_def = _normalize_phrase({"name": "Default", "notes": [], "view_mode": "piano"})
    assert "view_mode" not in p_def
    p_draw = _normalize_phrase({"name": "Freehand", "notes": [], "view_mode": "draw"})
    assert p_draw["view_mode"] == "draw"


def test_wrk117_command_bus_all_brushes_undo_and_fail_closed(tmp_path: Path) -> None:
    """POS-01..05 & NEG-01 via `CommandBus`: `phrase.gesture_draw` across brushes, 1-step Undo/Redo, and derived immutability."""
    with GessoStudioApp(tmp_path / "proj_wrk117_cmd", clean_starter=True, enable_audio=False) as studio:
        r_p = studio.run_command('phrase.create "UPIC Canvas" bars=4')
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])

        # POS-01: Arc brush + 1-step Undo/Redo
        pts_arc = "0.17:60.0:0.00,1.63:65.4:0.25,3.29:69.1:0.55,5.71:72.0:0.90"
        r_arc = studio.run_command(f"phrase.gesture_draw {pid} brush=arc snap=free density=0.6 vel=88 pts={pts_arc}")
        assert r_arc.ok and int(r_arc.data["added"]) >= 3
        n_after_arc = list(studio.controller.graph.get(pid).payload["notes"])
        assert len(n_after_arc) >= 3

        assert studio.run_command("undo").ok
        assert len(studio.controller.graph.get(pid).payload["notes"]) == 0
        assert studio.run_command("redo").ok
        assert len(studio.controller.graph.get(pid).payload["notes"]) == len(n_after_arc)

        # POS-02: Cloud brush snapped to active key
        r_cl = studio.run_command(f"phrase.gesture_draw {pid} brush=cloud snap=key spread=6 seed=17 pts=6.2:64.0:0.0,10.5:70.0:0.4")
        assert r_cl.ok and int(r_cl.data["added"]) >= 3

        # POS-03: Ribbon brush
        r_rb = studio.run_command(f"phrase.gesture_draw {pid} brush=ribbon snap=key harmony=fifth pts=1.0:48.0:0.0,7.5:50.0:0.6")
        assert r_rb.ok and int(r_rb.data["added"]) >= 2

        # POS-04: Wave brush attaches canonical `curve` node to `phrase.automations` and undoes atomically
        pts_wave = "0.0:40.0:0.0,4.0:60.0:0.3,8.0:78.0:0.6,12.0:52.0:0.9"
        r_wv = studio.run_command(f"phrase.gesture_draw {pid} brush=wave param=knob.cutoff y_min=36 y_max=84 pts={pts_wave}")
        assert r_wv.ok and r_wv.data.get("curve_id")
        cid1 = str(r_wv.data["curve_id"])
        phr_now = studio.controller.graph.get(pid)
        autos = list(phr_now.payload.get("automations") or ())
        assert any(a["param"] == "knob.cutoff" and a["curve_node_id"] == cid1 for a in autos)
        assert cid1 in studio.controller.graph

        # Redrawing same knob param updates/replaces cleanly without duplicating parameter entries
        r_wv2 = studio.run_command(f"phrase.gesture_draw {pid} brush=wave param=knob.cutoff y_min=36 y_max=84 pts=0.0:70.0:0.0,12.0:42.0:0.8")
        assert r_wv2.ok
        autos2 = [a for a in (studio.controller.graph.get(pid).payload.get("automations") or ()) if a["param"] == "knob.cutoff"]
        assert len(autos2) == 1

        # POS-05: Erase brush removes notes near stroke
        before_erase = len(studio.controller.graph.get(pid).payload["notes"])
        r_er = studio.run_command(f"phrase.gesture_draw {pid} brush=erase beat_r=1.2 pitch_r=4.0 pts={pts_arc}")
        assert r_er.ok and int(r_er.data["removed"]) >= 1
        assert len(studio.controller.graph.get(pid).payload["notes"]) < before_erase

        # NEG-01: Derived phrase fails closed with zero mutations
        r_der = studio.run_command(f"phrase.transpose {pid} semitones=5")
        assert r_der.ok
        der_id = str(r_der.data["node"]["id"])
        der_hash_before = studio.controller.graph.get(der_id).content_hash
        r_fail = studio.run_command(f"phrase.gesture_draw {der_id} brush=arc pts={pts_arc}")
        assert not r_fail.ok
        assert studio.controller.graph.get(der_id).content_hash == der_hash_before


def test_wrk117_gesso_draw_tab_interaction_wheel_and_screenshots(tmp_path: Path) -> None:
    """Headless Gesso UI test at 1280x720 & 1024x720: `∿ Draw` tab, pointer drags, right-drag erase, wheel & PNG export."""
    with GessoStudioApp(tmp_path / "proj_wrk117_ui", clean_starter=True, enable_audio=False) as studio:
        r_p = studio.run_command('phrase.create "Freehand Sketch" bars=4')
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])
        assert studio.run_command(f"view.focus {pid} open_editor=true").ok

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap = _render_widgets(studio, ui)
            tabs_opts = wmap["phrase_view_tabs"].get("options") or []
            tab_keys = [o[0] if isinstance(o, (list, tuple)) else o.get("value") for o in tabs_opts]
            assert tab_keys == ["piano", "steps", "score", "draw"], f"Unexpected phrase_view_tabs: {tab_keys}"
            _assert_no_overlap(wmap, ["phrase_view_tabs", "phrase_meter_sel"])

            # Switch to `∿ Draw` tab -> persists `view_mode="draw"` on canonical phrase node
            studio.notebook.handle_event({"type": "widget_event", "kind": "segmented_tabs", "id": "phrase_view_tabs", "value": "draw"})
            doc = _render_doc(studio, ui)
            wmap_d = {w["id"]: w for w in doc["widgets"]}
            assert studio.phrase_view_mode == "draw"
            assert studio.controller.graph.get(pid).payload.get("view_mode") == "draw"
            assert "gd_brush_tabs" in wmap_d
            _assert_no_overlap(
                wmap_d,
                ["gd_brush_tabs", "gd_snap_sel", "gd_density_sel", "btn_gd_vel_dec", "btn_gd_vel_inc"],
            )

            # Verify `gesture_draw_canvas` hit region has `capture_wheel=True` (Trap T01!)
            hits = doc.get("hit_regions") or []
            gd_hit = next((h for h in hits if h.get("id") == "gesture_draw_canvas"), None)
            assert gd_hit is not None and bool(gd_hit.get("capture_wheel")) is True

            gx, gy, gw, gh = studio._gd_canvas_rect
            assert gw > 200.0 and gh > 150.0

            # 1. Paint a sweeping freehand `~ Arc` melody gesture
            _simulate_gd_stroke(
                studio,
                ui,
                [
                    (gx + gw * 0.08, gy + gh * 0.65),
                    (gx + gw * 0.22, gy + gh * 0.42),
                    (gx + gw * 0.40, gy + gh * 0.26),
                    (gx + gw * 0.56, gy + gh * 0.46),
                ],
            )
            n_arc = len(studio.controller.graph.get(pid).payload["notes"])
            assert n_arc >= 3

            # 2. Paint a stochastic `◌ Cloud` sparkle in the upper register
            studio.notebook.handle_event({"type": "widget_event", "kind": "segmented_tabs", "id": "gd_brush_tabs", "value": "cloud"})
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "gd_snap_sel", "value": "key"})
            wmap_cl = _render_widgets(studio, ui)
            _assert_no_overlap(
                wmap_cl,
                ["gd_brush_tabs", "gd_snap_sel", "btn_gd_spread_dec", "btn_gd_spread_inc", "btn_gd_seed_next", "btn_gd_vel_dec", "btn_gd_vel_inc"],
            )
            _simulate_gd_stroke(
                studio,
                ui,
                [
                    (gx + gw * 0.58, gy + gh * 0.28),
                    (gx + gw * 0.74, gy + gh * 0.18),
                    (gx + gw * 0.90, gy + gh * 0.30),
                ],
            )
            n_cloud = len(studio.controller.graph.get(pid).payload["notes"])
            assert n_cloud > n_arc

            # 3. Paint a warm bass `≡ Ribbon` drone stratum
            studio.notebook.handle_event({"type": "widget_event", "kind": "segmented_tabs", "id": "gd_brush_tabs", "value": "ribbon"})
            _render_widgets(studio, ui)
            _simulate_gd_stroke(
                studio,
                ui,
                [
                    (gx + gw * 0.06, gy + gh * 0.80),
                    (gx + gw * 0.48, gy + gh * 0.78),
                    (gx + gw * 0.88, gy + gh * 0.82),
                ],
            )
            n_rib = len(studio.controller.graph.get(pid).payload["notes"])
            assert n_rib > n_cloud

            # 4. Paint a live `∿ Wave` automation sweep on `knob.cutoff` & capture 1280x720 screenshot
            studio.notebook.handle_event({"type": "widget_event", "kind": "segmented_tabs", "id": "gd_brush_tabs", "value": "wave"})
            _render_widgets(studio, ui)
            _simulate_gd_stroke(
                studio,
                ui,
                [
                    (gx + gw * 0.05, gy + gh * 0.78),
                    (gx + gw * 0.32, gy + gh * 0.50),
                    (gx + gw * 0.65, gy + gh * 0.20),
                    (gx + gw * 0.94, gy + gh * 0.42),
                ],
            )
            assert len(studio.controller.graph.get(pid).payload.get("automations") or ()) >= 1
            Path("/tmp/wrk117_draw_wave_1280.png").write_bytes(ui.render_png())

            # Switch back to `~ Arc` so the glowing organic notes + subtle wave overlay shine in 1280x720 PNG
            studio.notebook.handle_event({"type": "widget_event", "kind": "segmented_tabs", "id": "gd_brush_tabs", "value": "arc"})
            _render_widgets(studio, ui)
            Path("/tmp/wrk117_draw_arc_1280.png").write_bytes(ui.render_png())

            # 5. Right-click drag erases notes near the arc stroke
            before_r = len(studio.controller.graph.get(pid).payload["notes"])
            _simulate_gd_stroke(
                studio,
                ui,
                [
                    (gx + gw * 0.10, gy + gh * 0.62),
                    (gx + gw * 0.38, gy + gh * 0.30),
                ],
                button="right",
            )
            assert len(studio.controller.graph.get(pid).payload["notes"]) < before_r
            # Undo brings the erased notes right back in 1 step!
            assert studio.run_command("undo").ok
            assert len(studio.controller.graph.get(pid).payload["notes"]) == before_r

            # 6. Wheel scrolls vertical pitch window cleanly
            lo_before = studio._gd_pitch_lo
            studio.notebook.handle_event(
                {
                    "type": "wheel",
                    "region_id": "gesture_draw_canvas",
                    "dx": 0.0,
                    "dy": 2.0,
                    "modifiers": {},
                }
            )
            assert studio._gd_pitch_lo > lo_before
            # Reset pitch range for narrow 1024 screenshot
            studio._gd_pitch_lo, studio._gd_pitch_hi = 36.0, 84.0

        # Narrow 1024x720 layout verification: zero overlaps & crisp rendering!
        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_n:
            wmap_n = _render_widgets(studio, ui_n)
            _assert_no_overlap(wmap_n, ["phrase_view_tabs", "phrase_meter_sel"])
            _assert_no_overlap(
                wmap_n,
                ["gd_brush_tabs", "gd_snap_sel", "gd_density_sel", "btn_gd_vel_dec", "btn_gd_vel_inc"],
            )
            Path("/tmp/wrk117_draw_1024.png").write_bytes(ui_n.render_png())


def test_bug129_time_varying_strict_and_loose_mask_in_draw_canvas(tmp_path: Path) -> None:
    """BUG-129: `∿ Draw` `Mask` (Strict) and `Mask+` (Loose Color) snap beat-by-beat to changing chords & show `pr_mask_sel` + visual bands."""
    with GessoStudioApp(tmp_path / "proj_bug129", clean_starter=True, enable_audio=False) as studio:
        assert studio.run_command('node.set #project.key "C major"').ok
        r_chd = studio.run_command('phrase.chords "I | V | vi | IV" bars=4 name="Chords IV"')
        assert r_chd.ok
        chd_id = str(r_chd.data["node"]["id"])

        r_p = studio.run_command('phrase.create "Masked Melody" bars=4')
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])
        assert studio.run_command(f"view.focus {pid} open_editor=true").ok

        # Switch to `∿ Draw` and pick Mask via `pr_mask_sel` -> auto-activates `snap="mask"`!
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            studio.notebook.handle_event({"type": "widget_event", "kind": "segmented_tabs", "id": "phrase_view_tabs", "value": "draw"})
            wmap = _render_widgets(studio, ui)
            assert "pr_mask_sel" in wmap
            _assert_no_overlap(wmap, ["phrase_view_tabs", "phrase_meter_sel", "pr_mask_sel"])

            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "pr_mask_sel", "value": chd_id})
            assert studio._gd_snap == "mask"
            _render_widgets(studio, ui)

            # Strict Mask (`snap=mask`): sweeping cloud across all 4 bars locks STRICTLY to each bar's chord tones!
            r_strict = studio.run_command(
                f"phrase.gesture_draw {pid} brush=cloud snap=mask spread=9 density=0.7 seed=7 pts=0.5:64:0,15.2:68:1"
            )
            assert r_strict.ok and int(r_strict.data["added"]) >= 12
            expected_strict = {
                0: {0, 4, 7},   # Bar 1: C major (I)
                1: {7, 11, 2},  # Bar 2: G major (V)
                2: {9, 0, 4},   # Bar 3: A minor (vi)
                3: {5, 9, 0},   # Bar 4: F major (IV)
            }
            for nt in studio.controller.graph.get(pid).payload["notes"]:
                sb = float(Decimal(str(nt["start_beat"])))
                bar_i = min(3, max(0, int(sb // 4.0)))
                assert (int(nt["pitch"]) % 12) in expected_strict[bar_i], f"Strict mask leaked {nt} in bar {bar_i + 1}"

            # Render 1280x720 PNG of Strict Mask with glowing emerald bar-by-bar chord bands!
            _render_widgets(studio, ui)
            Path("/tmp/bug129_draw_strict_mask_1280.png").write_bytes(ui.render_png())

            # Switch to Loose Color Mask (`Mask+` / `mask_loose`) -> adds tasteful 9th/13th colors, NEVER avoid-note F over C or C over G!
            assert studio.run_command("undo").ok
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "gd_snap_sel", "value": "mask_loose"})
            assert studio._gd_snap == "mask_loose"
            r_loose = studio.run_command(
                f"phrase.gesture_draw {pid} brush=arc snap=mask_loose density=0.8 pts=0.2:60:0,3.8:72:0.3,4.2:67:0.4,7.8:79:0.7"
            )
            assert r_loose.ok and int(r_loose.data["added"]) >= 6
            bar1_pcs = {int(nt["pitch"]) % 12 for nt in studio.controller.graph.get(pid).payload["notes"] if float(Decimal(str(nt["start_beat"]))) < 4.0}
            bar2_pcs = {int(nt["pitch"]) % 12 for nt in studio.controller.graph.get(pid).payload["notes"] if 4.0 <= float(Decimal(str(nt["start_beat"]))) < 8.0}
            assert 5 not in bar1_pcs, f"Avoid-note F leaked into C major Mask+: {bar1_pcs}"
            assert 0 not in bar2_pcs, f"Avoid-note C leaked into G major Mask+: {bar2_pcs}"
            assert bool(bar1_pcs - {0, 4, 7}), f"Expected color tones (D/A) in C major Mask+: {bar1_pcs}"

            _render_widgets(studio, ui)
            Path("/tmp/bug129_draw_loose_mask_1280.png").write_bytes(ui.render_png())

        # Narrow 1024x720 check: zero overlap with `pr_mask_sel` in header!
        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_n:
            wmap_n = _render_widgets(studio, ui_n)
            _assert_no_overlap(wmap_n, ["phrase_view_tabs", "phrase_meter_sel", "pr_mask_sel"])
            _assert_no_overlap(wmap_n, ["gd_brush_tabs", "gd_snap_sel", "gd_density_sel", "btn_gd_vel_dec", "btn_gd_vel_inc"])
            Path("/tmp/bug129_draw_mask_1024.png").write_bytes(ui_n.render_png())


def test_bug130_vertical_and_steep_bottom_to_top_strokes() -> None:
    """BUG-130: Pure vertical and steep bottom-to-top strokes paint full pitch coverage across Arc, Cloud, and Ribbon."""
    # 1. Pure vertical bottom-to-top Arc (beat=4.0, pitch 38 -> 82)
    pts_v = [StrokePoint(beat=4.0, pitch_f=38.0 + i * 4.0, t_sec=i * 0.04) for i in range(12)]
    arc_v = synthesize_arc_stroke(pts_v, density=0.6)
    pitches_v = [int(n["pitch"]) for n in arc_v]
    assert len(set(pitches_v)) >= 12, f"Vertical bottom-to-top arc collapsed: {pitches_v}"
    assert min(pitches_v) <= 40 and max(pitches_v) >= 80
    # Verify smooth coverage (no giant >6 semitone vertical dead gaps!)
    sorted_pv = sorted(set(pitches_v))
    assert max(sorted_pv[i + 1] - sorted_pv[i] for i in range(len(sorted_pv) - 1)) <= 6

    # 2. Steep diagonal bottom-to-top Arc (beat 4.0 -> 4.35, pitch 38 -> 82)
    pts_s = [StrokePoint(beat=4.0 + i * 0.03, pitch_f=38.0 + i * 4.0, t_sec=i * 0.04) for i in range(12)]
    arc_s = synthesize_arc_stroke(pts_s, density=0.5)
    pitches_s = sorted({int(n["pitch"]) for n in arc_s})
    assert len(pitches_s) >= 10 and pitches_s[0] <= 40 and pitches_s[-1] >= 80

    # 3. Vertical bottom-to-top Cloud spawns a lush vertical shower (not 3 sparse dots!)
    cl_v = synthesize_cloud_stroke(pts_v, density=0.55, spread_st=3.0, seed=11)
    assert len(cl_v) >= 15
    assert min(int(n["pitch"]) for n in cl_v) <= 45 and max(int(n["pitch"]) for n in cl_v) >= 75

    # 4. Vertical bottom-to-top Ribbon creates a sustained multi-voice vertical chord stack!
    rb_v = synthesize_ribbon_stroke(pts_v, harmony_mode="fifth")
    assert len({int(n["pitch"]) for n in rb_v}) >= 3
    assert min(int(n["pitch"]) for n in rb_v) <= 42 and max(int(n["pitch"]) for n in rb_v) >= 78


def test_bug131_draw_prevents_same_pitch_overlapping_notes(tmp_path: Path) -> None:
    """BUG-131: `∿ Draw` never produces same-pitch overlapping or duplicate notes within a stroke or across overdrawn strokes, while preserving chords."""
    def _assert_no_same_pitch_overlaps(notes: list[dict[str, Any]]) -> None:
        by_p: dict[int, list[tuple[float, float]]] = {}
        for nt in notes:
            sb = float(Decimal(str(nt["start_beat"])))
            dur = float(Decimal(str(nt.get("dur_beats", nt.get("duration_beats", 0.25)))))
            by_p.setdefault(int(nt["pitch"]), []).append((sb, sb + dur))
        for p, spans in by_p.items():
            spans.sort()
            for i in range(len(spans) - 1):
                assert spans[i][1] <= spans[i + 1][0] + 1e-4, f"Same-pitch overlap on MIDI {p}: {spans[i]} vs {spans[i + 1]}"

    # 1. Dense cloud in tight spread (high collision rate) has zero same-pitch overlaps!
    pts_c = [StrokePoint(beat=0.2, pitch_f=60.0, t_sec=0.0), StrokePoint(beat=8.0, pitch_f=62.0, t_sec=0.8)]
    cl = synthesize_cloud_stroke(pts_c, density=0.9, spread_st=2.0, snap_pcs=(0, 4, 7), seed=7)
    assert len(cl) >= 6
    _assert_no_same_pitch_overlaps(cl)

    # 2. Multi-stroke overdrawing via CommandBus cleanly trims/dedupes same-pitch overlaps while keeping polyphonic chords!
    with GessoStudioApp(tmp_path / "proj_bug131", clean_starter=True, enable_audio=False) as studio:
        r_p = studio.run_command('phrase.create "NoOverlap" bars=4')
        pid = str(r_p.data["node"]["id"])
        # Stroke 1: Ribbon triad (3 distinct pitches sounding simultaneously -> polyphony preserved!)
        assert studio.run_command(f"phrase.gesture_draw {pid} brush=ribbon harmony=triad pts=0.5:60:0,6.0:60:0.5").ok
        n1 = studio.controller.graph.get(pid).payload["notes"]
        assert len({int(n["pitch"]) for n in n1}) >= 3
        _assert_no_same_pitch_overlaps(n1)

        # Stroke 2: Paint exact same pitch region again with Cloud + Arc -> still zero same-pitch overlaps!
        assert studio.run_command(f"phrase.gesture_draw {pid} brush=cloud spread=2 density=0.8 seed=3 pts=0.5:60:0,6.0:60:0.5").ok
        assert studio.run_command(f"phrase.gesture_draw {pid} brush=arc density=0.7 pts=1.0:60:0,4.0:64:0.3,2.0:60:0.6").ok
        n_all = studio.controller.graph.get(pid).payload["notes"]
        assert len(n_all) >= 5
        _assert_no_same_pitch_overlaps(n_all)


def test_bug132_draw_canvas_renders_all_pitches_around_c4_valid_hex(tmp_path: Path) -> None:
    """BUG-132: Every MIDI pitch (especially D#3..D#4 around C4=60) produces valid 8-hex-digit `#RRGGBBAA` colors and renders visibly on `∿ Draw`."""
    from ui.gesso.gesture_draw import _gd_pitch_note_rgb

    for mp in range(0, 128):
        r, g, b = _gd_pitch_note_rgb(mp)
        assert 0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255, f"Out-of-range RGB for MIDI {mp}: {(r, g, b)}"

    with GessoStudioApp(tmp_path / "proj_bug132", clean_starter=True, enable_audio=False) as studio:
        r_p = studio.run_command('phrase.create "C4Sweep" bars=4')
        pid = str(r_p.data["node"]["id"])
        # Place chromatic staircase right across C3 (48) -> C4 (60) -> C5 (72) spanning B1..B4
        for idx, mp in enumerate(range(48, 73)):
            assert studio.run_command(f"note.add {pid} beat={idx * 0.5} dur=0.45 pitch={mp} vel=92").ok
        assert studio.run_command(f"view.focus {pid} open_editor=true").ok

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            _render_widgets(studio, ui)
            studio.notebook.handle_event({"type": "widget_event", "kind": "segmented_tabs", "id": "phrase_view_tabs", "value": "draw"})
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            # Every single color serialized in screen canvas commands must be a valid 8-hex-digit `#RRGGBBAA` (never 9-digit overflow!)
            screen_cmds = msgs[-1]["doc"].get("screen_commands") or []
            assert len(screen_cmds) > 20
            bad_hex: list[str] = []
            for cmd in screen_cmds:
                for k in ("fill", "color", "border", "stroke"):
                    v = cmd.get(k)
                    if isinstance(v, str) and v.startswith("#") and len(v) not in (7, 9):
                        bad_hex.append(f"{cmd.get('type')}.{k}={v}")
            assert not bad_hex, f"Malformed hex colors in `∿ Draw` render: {bad_hex[:5]}"
            Path("/tmp/bug132_draw_c4_sweep_1280.png").write_bytes(ui.render_png())


def test_bug134_cloud_and_piano_roll_prevent_machine_gun_slivers_and_visual_overlap(tmp_path: Path) -> None:
    """BUG-134: Dense masked `◌ Cloud` avoids same-pitch machine-gun slivers (`>= 0.22 b` same-pitch spacing, `dur >= 0.14 b`) and Piano Roll never visually overlaps adjacent same-pitch notes."""
    pts = [StrokePoint(beat=0.5, pitch_f=69.0, t_sec=0.0), StrokePoint(beat=3.8, pitch_f=69.0, t_sec=0.6)]
    # 3-tone triad mask `(0, 4, 9)` (A minor) with tight spread around A4 (69): previously produced 20+ tiny 0.07b slivers on A4!
    cl = synthesize_cloud_stroke(pts, density=0.9, spread_st=3.0, snap_pcs=(0, 4, 9), seed=42)
    assert len(cl) >= 4
    by_p: dict[int, list[tuple[float, float]]] = {}
    for nt in cl:
        sb = float(Decimal(str(nt["start_beat"])))
        dur = float(Decimal(str(nt["dur_beats"])))
        assert dur >= 0.139, f"Tiny machine-gun sliver emitted: {nt}"
        by_p.setdefault(int(nt["pitch"]), []).append((sb, sb + dur))
    for p, spans in by_p.items():
        spans.sort()
        for i in range(len(spans) - 1):
            assert spans[i][1] <= spans[i + 1][0] - 0.045, f"Insufficient gap on MIDI {p}: {spans[i]} vs {spans[i + 1]}"
            assert spans[i + 1][0] - spans[i][0] >= 0.219, f"Machine-gun spacing on MIDI {p}: {spans[i]} vs {spans[i + 1]}"

    # Piano Roll visual overlap check even on pre-existing tight 0.10-beat non-overlapping notes
    with GessoStudioApp(tmp_path / "proj_bug134", clean_starter=True, enable_audio=False) as studio:
        r_p = studio.run_command('phrase.create "TightPR" bars=2')
        pid = str(r_p.data["node"]["id"])
        for i in range(8):
            assert studio.run_command(f"note.add {pid} beat={round(0.5 + i * 0.12, 3)} dur=0.09 pitch=69 vel=90").ok
        assert studio.run_command(f"view.focus {pid} open_editor=true").ok
        with studio.gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            # Check rendered note rounded_rects on row A4 do NOT horizontally overlap!
            screen_cmds = msgs[-1]["doc"].get("screen_commands") or []
            # All 8 A4 notes share the exact same `y` row inside the Piano Roll grid (`h` ~ row_h - 3)
            by_y: dict[int, list[tuple[float, float]]] = {}
            for c in screen_cmds:
                if (
                    c.get("type") == "rounded_rect"
                    and abs(float(c.get("r", 0.0)) - 4.0) < 0.01
                    and 8.0 <= float(c.get("h", 0.0)) <= 24.0
                    and float(c.get("x", 0.0)) >= 200.0
                    and float(c.get("w", 0.0)) <= 40.0
                ):
                    by_y.setdefault(int(round(float(c["y"]))), []).append((float(c["x"]), float(c["x"]) + float(c["w"])))
            note_rects = max(by_y.values(), key=len, default=[])
            note_rects.sort()
            assert len(note_rects) == 8, f"Expected 8 Piano Roll note rects on A4 row, got {len(note_rects)}"
            for i in range(len(note_rects) - 1):
                assert note_rects[i][1] <= note_rects[i + 1][0] + 0.1, (
                    f"Visual Piano Roll overlap on A4: {note_rects[i]} vs {note_rects[i + 1]}"
                )




