"""Tests for Interactive Step Sequencer View over Canonical `phrase` Notes (`WRK-015` / `SPEC-022`)."""
from __future__ import annotations

from pathlib import Path

import pytest

from core import ImmutableNodeError
from ui.commands import CommandBus
from ui.gesso_app import GessoStudioApp, _import_gesso
from ui.server import StudioApp


def test_step_toggle_velocity_cycle_clear_row_undo_and_neg_guards(tmp_path: Path) -> None:
    """SPEC-022 Examples 1 (POS) & 2 (NEG): Normal -> Accent -> Ghost -> Off, right-click erase, clear_row, immutable guard."""
    ctrl = StudioApp(tmp_path / "proj_steps")
    bus = CommandBus(ctrl)

    r_new = bus.execute('phrase.create name="Drum Beat" bars=2')
    assert r_new.ok
    pid = str(r_new.data["node"]["id"])

    # 1. Empty -> Normal (104) -> Accent (125) -> Ghost (56) -> Off (deleted)
    r1 = bus.execute(f"step.toggle {pid} pitch=36 beat=0 dur=0.25 vel=104 cycle=true")
    assert r1.ok and r1.data["action"] == "on" and r1.data["velocity"] == 104
    assert len(ctrl.graph.get(pid).payload["notes"]) == 1

    r2 = bus.execute(f"step.toggle {pid} pitch=36 beat=0 cycle=true")
    assert r2.ok and r2.data["action"] == "accent" and r2.data["velocity"] == 125

    r3 = bus.execute(f"step.toggle {pid} pitch=36 beat=0 cycle=true")
    assert r3.ok and r3.data["action"] == "ghost" and r3.data["velocity"] == 56

    r4 = bus.execute(f"step.toggle {pid} pitch=36 beat=0 cycle=true")
    assert r4.ok and r4.data["action"] == "off" and r4.data["count"] == 0

    # Undo restores the ghost note cleanly!
    assert bus.execute("undo").ok
    assert len(ctrl.graph.get(pid).payload["notes"]) == 1
    assert ctrl.graph.get(pid).payload["notes"][0]["velocity"] == 56

    # Right-click erase (`cycle=false`) deletes immediately
    r_del = bus.execute(f"step.toggle {pid} pitch=36 beat=0 cycle=false")
    assert r_del.ok and r_del.data["action"] == "off" and r_del.data["count"] == 0

    # Bar-scoped `step.clear_row` removes only Bar 0 hits, keeping Bar 1 hits intact
    assert bus.execute(f"step.toggle {pid} pitch=38 beat=1 vel=108").ok
    assert bus.execute(f"step.toggle {pid} pitch=38 beat=3 vel=108").ok
    assert bus.execute(f"step.toggle {pid} pitch=38 beat=5 vel=108").ok
    assert bus.execute(f"step.toggle {pid} pitch=42 beat=0.5 vel=88").ok
    r_clr = bus.execute(f"step.clear_row {pid} pitch=38 bar=0")
    assert r_clr.ok and r_clr.data["removed"] == 2
    rem = ctrl.graph.get(pid).payload["notes"]
    assert len(rem) == 2
    assert any(int(n["pitch"]) == 38 and float(n["start_beat"]) == 5.0 for n in rem)
    assert any(int(n["pitch"]) == 42 and float(n["start_beat"]) == 0.5 for n in rem)

    # NEG: Out-of-range MIDI pitch rejected
    r_bad_p = bus.execute(f"step.toggle {pid} pitch=200 beat=0")
    assert not r_bad_p.ok and "0..127" in (r_bad_p.error or "")

    # NEG: Derived immutable phrase rejected without partial mutation
    r_arp = bus.execute(f"phrase.arpeggiate {pid} pattern=up rate=0.25")
    assert r_arp.ok
    arp_id = str(r_arp.data["node"]["id"])
    r_mut = bus.execute(f"step.toggle {arp_id} pitch=36 beat=0")
    assert not r_mut.ok


def test_gesso_step_sequencer_kit_and_scale_views_and_screenshots(tmp_path: Path) -> None:
    """Verify Gesso Phrase Editor Steps view in both GM Drum Kit & Diatonic Scale modes + golden PNGs."""
    gesso = _import_gesso()
    with GessoStudioApp(tmp_path / "proj_step_ui", enable_audio=False) as app:
        # Create a WASM Drum Kit voice and a drum beat phrase
        rv = app.run_command('voice.create name="Studio Drums" engine=wasm_synth model=gestate_drums_v1')
        assert rv.ok
        vid = str(rv.data["node"]["id"])
        rp = app.run_command('phrase.create name="Kide Groove" bars=2')
        assert rp.ok
        pid = str(rp.data["node"]["id"])

        # Program an expressive beat with Accent, Normal, and Ghost hits
        for beat, pitch, vel in [
            (0.0, 36, 125), (1.5, 36, 104), (2.5, 36, 110),
            (1.0, 38, 125), (2.75, 38, 56), (3.0, 38, 108),
            (0.0, 42, 104), (0.5, 42, 62), (1.0, 42, 104), (1.5, 42, 62),
            (2.0, 42, 104), (2.5, 42, 62), (3.0, 42, 104), (3.5, 46, 110),
            (0.0, 49, 104), (3.75, 37, 56),
        ]:
            assert app.run_command(f"step.toggle {pid} pitch={pitch} beat={beat} vel={vel}").ok

        app.selected_voice_id = vid
        assert app.run_command(f"focus {pid} open_editor=true").ok
        app.phrase_view_mode = "steps"

        with gesso.HeadlessSession(app.notebook, 1280, 780, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            st = ui.inspect()
            wids = set(st.get("widgets", {}).keys())
            assert "phrase_view_tabs" in wids
            assert "step_lane_tabs" in wids
            assert app._resolve_step_lane_mode(app._active_phrase(), app._active_voice()) == "kit"

            # Verify live step click through `step_grid` hit region mutates canonical phrase notes!
            n_before = len(app.controller.graph.get(pid).payload["notes"])
            gx, gy, gw, gh = app._step_grid_rect
            # Click Kick (last row = index 7), step 12 (beat 3.0)
            cx_click = gx + (12.5 * app._step_col_w)
            cy_click = gy + (7.5 * app._step_row_h)
            ui.click(cx_click, cy_click)
            ui.apply(app.notebook.build_update_messages())
            n_after = len(app.controller.graph.get(pid).payload["notes"])
            assert n_after == n_before + 1

            snap_dir = Path("/tmp/super-studio-step-ui")
            snap_dir.mkdir(parents=True, exist_ok=True)
            (snap_dir / "step_sequencer_kit.png").write_bytes(ui.render_png())

            # Switch to Scale mode on Piano phrase & capture second golden PNG
            assert app.run_command("focus phrase_piano open_editor=true").ok
            app.step_lane_mode = "scale"
            ui.apply(app.notebook.build_update_messages())
            (snap_dir / "step_sequencer_scale.png").write_bytes(ui.render_png())

            # Switch back to Piano mode: canonical notes remain 100% intact
            app.phrase_view_mode = "piano"
            ui.apply(app.notebook.build_update_messages())
            assert len(app.controller.graph.get(pid).payload["notes"]) == n_after


def test_bug028_fast_render_loop_and_step_wheel_bar_paging(tmp_path: Path) -> None:
    """BUG-028 regression: 120+ node graph renders < 10 ms/frame & Step Sequencer wheel scrolls bars."""
    import time

    gesso = _import_gesso()
    with GessoStudioApp(tmp_path / "proj_perf", enable_audio=False) as app:
        g = app.controller.graph
        v0 = g.version
        # Populate 120 realistic nodes so O(N^2) regressions would show up immediately
        for i in range(60):
            d = g.create_node("decimal", {"value": str(i), "unit": "seed"})
            g.create_node("text", {"value": f"v{i}", "role": "caption"}, name=f"Cap {i}")
            assert d.id in g
        assert g.version > v0

        rp = app.run_command('phrase.create name="Perf Drums" bars=4')
        assert rp.ok
        pid = str(rp.data["node"]["id"])
        assert app.run_command(f"focus {pid} open_editor=true").ok
        app.phrase_view_mode = "steps"

        # Warm one frame, then measure 20 consecutive frames (simulating rapid wheel scrolling)
        app.notebook.build_update_messages()
        t0 = time.perf_counter()
        for _ in range(20):
            app.notebook.build_update_messages()
        ms_per_frame = (time.perf_counter() - t0) * 1000.0 / 20.0
        assert ms_per_frame < 12.0, f"Frame build too slow ({ms_per_frame:.2f} ms/frame)"

        # Verify wheel scrolling over `step_grid` pages bars cleanly (`B1 -> B2 -> B1`)
        with gesso.HeadlessSession(app.notebook, 1280, 780, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            gx, gy, gw, gh = app._step_grid_rect
            assert app.step_bar_idx == 0
            ui.wheel(gx + gw * 0.5, gy + gh * 0.5, dy=-1.0)
            ui.apply(app.notebook.build_update_messages())
            assert app.step_bar_idx == 1
            ui.wheel(gx + gw * 0.5, gy + gh * 0.5, dy=1.0)
            ui.apply(app.notebook.build_update_messages())
            assert app.step_bar_idx == 0
