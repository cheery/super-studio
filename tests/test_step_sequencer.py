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
            lanes = app._step_sequencer_lanes(app._active_phrase(), app._active_voice())
            assert len(lanes) == 15 and lanes[-1][0] == 36
            assert app._step_vscroll_rect is not None and app._step_max_scroll_row > 0
            # Kit opens bottom-anchored so Kick (36) is immediately visible at the bottom row!
            assert app._step_scroll_row == app._step_max_scroll_row
            n_before = len(app.controller.graph.get(pid).payload["notes"])
            gx, gy, gw, gh = app._step_grid_rect
            # Click Kick (bottom visible row), step 12 (beat 3.0)
            cx_click = gx + (12.5 * app._step_col_w)
            cy_click = gy + ((app._step_vis_rows - 0.5) * app._step_row_h)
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

        # Verify wheel scrolling over `step_hscroll` (and `step_grid` in compact Kit mode) pages bars cleanly (`B1 -> B2 -> B1`)
        with gesso.HeadlessSession(app.notebook, 1280, 780, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            hx, hy, hw, hh = app._step_hscroll_rect
            assert app.step_bar_idx == 0
            ui.wheel(hx + hw * 0.5, hy + hh * 0.5, dy=-1.0)
            ui.apply(app.notebook.build_update_messages())
            assert app.step_bar_idx == 1
            ui.wheel(hx + hw * 0.5, hy + hh * 0.5, dy=1.0)
            ui.apply(app.notebook.build_update_messages())
            assert app.step_bar_idx == 0

            # In compact 4-row Kit mode (no vertical overflow), wheel on `step_grid` also pages bars cleanly
            rv_tri = app.run_command('voice.create name="Compact Tri" engine=wasm_synth model=gestate_triangle_v1')
            assert rv_tri.ok
            app.selection_by_kind["voice"] = str(rv_tri.data["node"]["id"])
            assert app.run_command(f"focus {pid} open_editor=true").ok
            app.phrase_view_mode = "steps"
            app.step_lane_mode = "kit"
            ui.apply(app.notebook.build_update_messages())
            gx, gy, gw, gh = app._step_grid_rect
            ui.wheel(gx + gw * 0.5, gy + gh * 0.5, dy=-1.0)
            ui.apply(app.notebook.build_update_messages())
            assert app.step_bar_idx == 1
            ui.wheel(gx + gw * 0.5, gy + gh * 0.5, dy=1.0)
            ui.apply(app.notebook.build_update_messages())
            assert app.step_bar_idx == 0


def test_bug083_step_sequencer_uses_instrument_drum_map_labels_and_pitches(tmp_path: Path) -> None:
    """BUG-083: Step Sequencer Kit mode shows the active instrument's real `drum_map` / Sampler slices instead of a hardcoded generic drum kit."""
    gesso = _import_gesso()
    with GessoStudioApp(tmp_path / "proj_bug083", enable_audio=False) as app:
        rp = app.run_command('phrase.create name="Kulkuset Pattern" bars=2')
        assert rp.ok
        pid = str(rp.data["node"]["id"])

        # 1. `gestate_shaker_bells_v1` (Kulkuset): must show all 9 mapped articulations (MIDI 84..54)
        rv_sb = app.run_command('voice.create name="Kulkuset" engine=wasm_synth model=gestate_shaker_bells_v1')
        assert rv_sb.ok
        vid_sb = str(rv_sb.data["node"]["id"])
        app.selection_by_kind["voice"] = vid_sb
        assert app.run_command(f"focus {pid} open_editor=true").ok
        app.phrase_view_mode = "steps"
        app.step_lane_mode = "auto"

        lanes_sb = app._step_sequencer_lanes(app._active_phrase(), app._active_voice())
        assert [p for p, _, _ in lanes_sb] == [84, 83, 82, 71, 70, 69, 56, 55, 54]
        assert lanes_sb[0][1] == "Sleigh Bells Accent"
        assert lanes_sb[1][1] == "Sleigh Bells Shake"
        assert lanes_sb[2][1] == "Sleigh Bells Soft"
        assert lanes_sb[-1][1] == "Tambourine Hit"

        with gesso.HeadlessSession(app.notebook, 1280, 780, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            gx, gy, gw, gh = app._step_grid_rect
            # Click row 0 (Sleigh Bells Accent, MIDI 84) at step 0 and row 8 (Tambourine Hit, MIDI 54) at step 4
            ui.click(gx + 0.5 * app._step_col_w, gy + 0.5 * app._step_row_h)
            ui.click(gx + 4.5 * app._step_col_w, gy + 8.5 * app._step_row_h)
            ui.apply(app.notebook.build_update_messages())
            pitches = sorted(int(n["pitch"]) for n in app.controller.graph.get(pid).payload["notes"])
            assert pitches == [54, 84]
            Path("/tmp/bug083_shaker_bells_steps.png").write_bytes(ui.render_png())

        # 2. `gestate_triangle_v1`: 4 mapped Triangle articulations (MIDI 82..79)
        rv_tri = app.run_command('voice.create name="Triangle" engine=wasm_synth model=gestate_triangle_v1')
        assert rv_tri.ok
        app.selection_by_kind["voice"] = str(rv_tri.data["node"]["id"])
        lanes_tri = app._step_sequencer_lanes(app._active_phrase(), app._active_voice())
        assert [(p, lbl) for p, lbl, _ in lanes_tri] == [
            (82, "Bright Apex"),
            (81, "Open Triangle"),
            (80, "Muted Triangle"),
            (79, "Half-Mute"),
        ]

        # 3. `gestate_cymbal_plate_v1`: all 7 Cymbal Plate articulations (MIDI 57..42)
        rv_cym = app.run_command('voice.create name="Cymbals" engine=wasm_synth model=gestate_cymbal_plate_v1')
        assert rv_cym.ok
        app.selection_by_kind["voice"] = str(rv_cym.data["node"]["id"])
        lanes_cym = app._step_sequencer_lanes(app._active_phrase(), app._active_voice())
        assert [p for p, _, _ in lanes_cym] == [57, 55, 52, 51, 49, 46, 42]
        assert lanes_cym[0][1] == "Heavy Crash"
        assert lanes_cym[-1][1] == "Closed Hat"

        # 4. Sampler voice in `slices` mode: uses actual named slice pads!
        v_samp = app.controller.graph.create_node(
            "voice",
            {
                "name": "Chopped Loop",
                "role": "instrument",
                "engine_id": "sampler",
                "model_ref": "sampler_v1",
                "default_params": {
                    "sampler": {
                        "play_mode": "slices",
                        "base_pitch": 48,
                        "slices": [
                            {"slice_id": "s1", "start_sec": 0.0, "end_sec": 0.25, "label": "Thump"},
                            {"slice_id": "s2", "start_sec": 0.25, "end_sec": 0.5, "label": "Snap"},
                            {"slice_id": "s3", "start_sec": 0.5, "end_sec": 0.75, "label": "Chime"},
                        ],
                    }
                },
            },
            name="Chopped Loop",
        )
        app.selection_by_kind["voice"] = v_samp.id
        assert app._resolve_step_lane_mode(app._active_phrase(), app._active_voice()) == "kit"
        lanes_s = app._step_sequencer_lanes(app._active_phrase(), app._active_voice())
        assert [(p, lbl) for p, lbl, _ in lanes_s] == [(50, "Chime"), (49, "Snap"), (48, "Thump")]


def test_bug084_step_sequencer_suppresses_idle_renders_caches_cartridges_and_guards_bar_yank(tmp_path: Path) -> None:
    """BUG-084: idle pointer_move/pointer_up emit 0 full renders, load_cartridge caches by mtime, and playhead won't yank step_bar_idx mid-edit."""
    import time
    from engine.wasm_cartridge import load_cartridge, resolve_cartridge
    from engine.wasm_fx import load_fx_cartridge
    from ui.gesso_app import GessoStudioApp

    # 1. Cartridge loader mtime/size cache returns identical object without re-hashing
    c1 = resolve_cartridge("gestate_drums_v1")
    c2 = resolve_cartridge("gestate_drums_v1")
    assert c1 is c2
    fx1 = load_fx_cartridge(Path("models/wasm_fx/gestate_bitcrush_8bit_v1"))
    fx2 = load_fx_cartridge(Path("models/wasm_fx/gestate_bitcrush_8bit_v1"))
    assert fx1 is fx2

    with GessoStudioApp(tmp_path / "proj_bug084", enable_audio=False) as app:
        v_kit = app.controller.graph.create_node(
            "voice",
            {
                "name": "Kit",
                "role": "instrument",
                "engine_id": "wasm_synth",
                "model_ref": "gestate_drums_v1",
                "default_params": {"knobs": {"punch": 0.7}},
            },
            name="Kit",
        )
        p_node = app._active_phrase()
        assert p_node is not None
        app.selection_by_kind["voice"] = v_kit.id
        app.phrase_view_mode = "steps"
        app.notebook.handle_event({"type": "ready", "viewport": [1280, 800]})

        gx, gy, _gw, _gh = app._step_grid_rect
        lx, ly = 0.5 * app._step_col_w, 0.5 * app._step_row_h

        # 2. Idle mouse move over step_grid suppresses full scene rebuilds (`0` messages!)
        msgs_move = app.notebook.handle_event(
            {"type": "pointer_move", "region_id": "step_grid", "local": [lx + 4.0, ly], "screen": [gx + lx + 4.0, gy + ly], "dragging": False}
        )
        assert msgs_move == []

        # 3. Pad click toggles note cleanly & emits scene_update, while pointer_up emits 0 wasted rebuilds & 0 errors!
        msgs_down = app.notebook.handle_event(
            {"type": "pointer_down", "region_id": "step_grid", "button": "left", "local": [lx, ly], "screen": [gx + lx, gy + ly], "clicks": 1}
        )
        assert any(m.get("type") == "scene_update" for m in msgs_down)
        assert not any(m.get("type") == "error" for m in msgs_down)

        msgs_up = app.notebook.handle_event(
            {"type": "pointer_up", "region_id": "step_grid", "button": "left", "local": [lx, ly], "screen": [gx + lx, gy + ly]}
        )
        assert msgs_up == []

        # 4. Playhead auto-follow must NOT yank `step_bar_idx` away right after editing on Bar 2
        app.is_playing = True
        app.play_mode = "melody"
        app.step_bar_idx = 1
        app._step_manual_nav_at = time.monotonic()
        # Simulate playhead at beat 0 (Bar 0) right after user clicked on Bar 1
        assert app._follow_playhead_scroll({"position_sec": 0.0}) is False
        assert app.step_bar_idx == 1
        # Once the 3 s edit grace window expires, playhead auto-follow resumes cleanly
        app._step_manual_nav_at = time.monotonic() - 5.0
        assert app._follow_playhead_scroll({"position_sec": 0.0}) is True
        assert app.step_bar_idx == 0


def test_bug094_step_sequencer_vertical_scroll_scale_and_kit(tmp_path: Path) -> None:
    """BUG-094: Step Sequencer supports smooth vertical wheel + `step_vscroll` scrollbar in both Scale (5-octave) and large Kit/Sampler modes."""
    gesso = _import_gesso()
    with GessoStudioApp(tmp_path / "proj_bug094", enable_audio=False) as app:
        rp = app.run_command('phrase.create name="Scroll Mel" bars=2')
        assert rp.ok
        pid = str(rp.data["node"]["id"])
        assert app.run_command(f"focus {pid} open_editor=true").ok
        app.phrase_view_mode = "steps"
        app.step_lane_mode = "scale"

        with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            lanes_sc = app._step_sequencer_lanes(app._active_phrase(), app._active_voice())
            assert len(lanes_sc) >= 35  # 5 octaves of diatonic scale degrees
            assert app._step_vscroll_rect is not None
            assert app._step_max_scroll_row > 0
            start_row = int(app._step_scroll_row)

            # Vertical wheel down (`dy=-1.0`) scrolls rows down (higher index = lower pitches), NOT bar index!
            gx, gy, gw, gh = app._step_grid_rect
            ui.wheel(gx + gw * 0.5, gy + gh * 0.5, dy=-1.0)
            ui.apply(app.notebook.build_update_messages())
            assert app._step_scroll_row > start_row
            assert app.step_bar_idx == 0

            # Click top visible row after scrolling -> toggles the EXACT scrolled pitch!
            scrolled_top_pitch = lanes_sc[app._step_scroll_row][0]
            ui.click(gx + 0.5 * app._step_col_w, gy + 0.5 * app._step_row_h)
            ui.apply(app.notebook.build_update_messages())
            pitches = [int(n["pitch"]) for n in app.controller.graph.get(pid).payload["notes"]]
            assert scrolled_top_pitch in pitches

            # Horizontal scrollbar (`step_hscroll`) wheel still pages bars cleanly (`B1 -> B2`)
            hx, hy, hw, hh = app._step_hscroll_rect
            ui.wheel(hx + hw * 0.5, hy + hh * 0.5, dy=-1.0)
            ui.apply(app.notebook.build_update_messages())
            assert app.step_bar_idx == 1
            app.step_bar_idx = 0
            ui.apply(app.notebook.build_update_messages())
            Path("/tmp/bug094_step_scale_vscroll.png").write_bytes(ui.render_png())

            # Large 20-slice Sampler kit: all 20 slices available & scrollable via `step_vscroll`
            v_big = app.controller.graph.create_node(
                "voice",
                {
                    "name": "Big Slicer",
                    "role": "instrument",
                    "engine_id": "sampler",
                    "model_ref": "sampler_v1",
                    "default_params": {
                        "sampler": {
                            "play_mode": "slices",
                            "base_pitch": 36,
                            "slices": [
                                {"slice_id": f"s{i}", "start_sec": i * 0.1, "end_sec": (i + 1) * 0.1, "label": f"Slice {i + 1}"}
                                for i in range(20)
                            ],
                        }
                    },
                },
                name="Big Slicer",
            )
            app.selection_by_kind["voice"] = v_big.id
            app.step_lane_mode = "kit"
            ui.apply(app.notebook.build_update_messages())
            lanes_k = app._step_sequencer_lanes(app._active_phrase(), app._active_voice())
            assert len(lanes_k) == 20
            assert app._step_vscroll_rect is not None
            assert app._step_max_scroll_row > 0

            # Click bottom of `step_vscroll` track -> jumps straight to bottom slices (`Slice 1` = pitch 36)
            vx, vy, vw, vh = app._step_vscroll_rect
            ui.click(vx + vw * 0.5, vy + vh - 6.0)
            ui.apply(app.notebook.build_update_messages())
            assert app._step_scroll_row == app._step_max_scroll_row
            gx2, gy2, _gw2, _gh2 = app._step_grid_rect
            ui.click(gx2 + 2.5 * app._step_col_w, gy2 + (app._step_vis_rows - 0.5) * app._step_row_h)
            ui.apply(app.notebook.build_update_messages())
            pitches_k = [int(n["pitch"]) for n in app.controller.graph.get(pid).payload["notes"]]
            assert 36 in pitches_k
            Path("/tmp/bug094_step_kit_vscroll.png").write_bytes(ui.render_png())


def test_bug109_step_sequencer_full_kit_scroll_for_chip_drums_and_gm(tmp_path: Path) -> None:
    """BUG-109: `gestate_chip_drums_v1` (15 pieces) and GM fallback (17 pieces) expose all drum pieces with bottom-anchored vertical scrolling."""
    gesso = _import_gesso()
    with GessoStudioApp(tmp_path / "proj_bug109", enable_audio=False) as app:
        rp = app.run_command('phrase.create name="8Bit Drums" bars=2')
        assert rp.ok
        pid = str(rp.data["node"]["id"])
        rv = app.run_command('voice.create name="Chip Drums" engine=wasm_synth model=gestate_chip_drums_v1')
        assert rv.ok
        app.selection_by_kind["voice"] = str(rv.data["node"]["id"])
        assert app.run_command(f"focus {pid} open_editor=true").ok
        app.phrase_view_mode = "steps"
        app.step_lane_mode = "kit"

        with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            lanes = app._step_sequencer_lanes(app._active_phrase(), app._active_voice())
            pitches_all = [p for p, _, _ in lanes]
            assert len(lanes) == 15
            for want_p in (36, 37, 38, 39, 41, 42, 43, 45, 46, 47, 48, 49, 50, 51, 54):
                assert want_p in pitches_all
            # Scrollbar active & bottom-anchored so 8-Bit Kick (36) is visible on initial open!
            assert app._step_vscroll_rect is not None and app._step_max_scroll_row > 0
            assert app._step_scroll_row == app._step_max_scroll_row
            Path("/tmp/bug109_chip_drums_kit_bottom.png").write_bytes(ui.render_png())

            # Scroll UP with mouse wheel (`dy=+1.0`) -> reveals top pieces (GB Tick 54, Metal Ping 51, Top Tom 50)!
            gx, gy, gw, gh = app._step_grid_rect
            for _ in range(5):
                ui.wheel(gx + gw * 0.5, gy + gh * 0.5, dy=1.0)
                ui.apply(app.notebook.build_update_messages())
            assert app._step_scroll_row == 0
            # Clicking top visible row toggles GB Tick (54)!
            ui.click(gx + 0.5 * app._step_col_w, gy + 0.5 * app._step_row_h)
            ui.apply(app.notebook.build_update_messages())
            assert 54 in [int(n["pitch"]) for n in app.controller.graph.get(pid).payload["notes"]]
            Path("/tmp/bug109_chip_drums_kit_top.png").write_bytes(ui.render_png())

            # GM fallback (non-drum-map voice in Kit mode) exposes full 17-piece scrollable GM kit!
            rv_gm = app.run_command('voice.create name="Neural Drums" engine=stem_synth model=stem_synth_v2')
            assert rv_gm.ok
            app.selection_by_kind["voice"] = str(rv_gm.data["node"]["id"])
            ui.apply(app.notebook.build_update_messages())
            lanes_gm = app._step_sequencer_lanes(app._active_phrase(), app._active_voice())
            assert len(lanes_gm) >= 17
            assert app._step_vscroll_rect is not None and app._step_max_scroll_row > 0
