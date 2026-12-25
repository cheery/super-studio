"""Tests for interactive Track & Mixer FX Automation UI tools (`ui/gesso/auto_tools.py` & `track.update_auto`)."""
from __future__ import annotations

from pathlib import Path

from ui.gesso_app import GessoStudioApp


def test_track_and_mixer_fx_automation_ui_tools(tmp_path: Path) -> None:
    """Verify 1-click Mixer FX `∿` automate, dynamic Track `+ Auto` targets, Auto Inspector edits, flip, resize, and delete."""
    with GessoStudioApp(tmp_path / "proj_auto_ui", enable_audio=False) as app:
        g = app.controller.graph
        tr = app._active_track()
        assert tr is not None
        board = app._active_mix_board()
        assert board is not None

        # Create a channel `kello` with `gestate_bitcrush_8bit_v1` in its FX chain
        fx_res = app.run_command(f"mixer.create_channel {board.id} name=Kello key=kello")
        assert fx_res.ok, fx_res.error
        ch_node = app._find_mixer_channel_by_key("kello")
        assert ch_node is not None
        fx_id = str(ch_node.payload["fx_chain_node_id"])
        assert app.run_command(f"fx.add_module {fx_id} type=delay").ok
        assert app.run_command(f"fx.add_module {fx_id} type=wasm_fx cartridge=gestate_bitcrush_8bit_v1").ok

        # 1. Dynamic Track `+ Auto` target discovery finds `1:knob.wet`, `1:knob.crush`, `1:knob.bits`, `1:knob.tone`, and `bpm`
        targets = app._collect_track_auto_targets(tr, "kello")
        t_keys = {t["key"] for t in targets}
        assert "preset:fade_in" in t_keys
        assert "param:1:knob.wet" in t_keys
        assert "param:1:knob.crush" in t_keys
        assert "bpm:master" in t_keys

        # 2. 1-click `∿` Automate from Mixer FX Rack creates Track automation on `kello` for `1:knob.wet` and focuses Track!
        app.run_command(f"view.focus {ch_node.id}")
        app.notebook.handle_event({"type": "ready", "viewport": [1440, 840]})
        # Module 1 = 8-Bit Crush, param 0 = Wet -> `btn_fx_auto_1_0`
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_fx_auto_1_0"})
        tr = app._active_track()
        autos = list(tr.payload.get("automations") or [])
        assert len(autos) == 1
        au = autos[0]
        aid = str(au["auto_id"])
        assert au["channel"] == "kello"
        assert au["param"] == "1:knob.wet"
        assert app._tr_selected_auto_id == aid
        assert app._focal_node().id == tr.id

        # 3. `track.update_auto` via Inspector: switch param -> `1:knob.crush`, change beat/dur, and `⇄ Flip`!
        app.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "tr_auto_param_sel", "value": "1:knob.crush"})
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_auto_dur_inc"})
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_auto_flip"})

        tr = app._active_track()
        au2 = next(a for a in tr.payload["automations"] if a["auto_id"] == aid)
        assert au2["param"] == "1:knob.crush"
        assert float(au2["duration_beats"]) == 9.0
        cn = g.get(str(au2["curve_node_id"]))
        pts = list(cn.payload["points"])
        # Flipped from 0->1 to 1->0 and scaled proportionally to duration 9.0!
        assert float(pts[0]["value"]) == 1.0
        assert float(pts[-1]["value"]) == 0.0
        assert abs(float(pts[-1]["beat"]) - 9.0) < 1e-3

        # 4. Direct right-edge drag resize (`auto_resize`) updates duration cleanly
        app._tr_drag = {
            "kind": "auto_resize",
            "auto_id": aid,
            "orig_start": 0.0,
            "orig_dur": 9.0,
            "start_beat": 9.0,
            "last_dur": 9.0,
        }
        assert app._handle_auto_resize_drag_move(app.notebook.ctx, tr, 12.0) is True
        tr = app._active_track()
        au3 = next(a for a in tr.payload["automations"] if a["auto_id"] == aid)
        assert float(au3["duration_beats"]) == 12.0

        # 5. Double-click opens Curve Editor directly
        app._start_auto_block_interaction(app.notebook.ctx, tr, au3, beat=4.0, lane_id=str(au3["lane_id"]), clicks=2)
        assert app._focal_node().id == str(au3["curve_node_id"])

        # 6. `× Del` deletes automation block cleanly
        app.run_command(f"view.focus {tr.id}")
        app._tr_selected_auto_ids = {aid}
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_auto_del"})
        tr = app._active_track()
        assert list(tr.payload.get("automations") or []) == []


def test_track_bulk_marquee_range_from_here_nudge_and_delete(tmp_path: Path) -> None:
    """Verify plain-drag marquee, Ruler Range `Sel`, `Sel ->` (to end), `4b->` nudge, and `x Del (N)` across lanes."""
    with GessoStudioApp(tmp_path / "proj_bulk_ui", enable_audio=False) as app:
        tr = app._active_track()
        assert tr is not None
        # Add 3 automation blocks at beats 0, 8, and 16 so we have multi-item bulk targets!
        assert app.run_command(f"track.add_auto {tr.id} channel=master param=gain_db beat=0 dur=4 from=-6 to=0").ok
        assert app.run_command(f"track.add_auto {tr.id} channel=master param=gain_db beat=8 dur=4 from=-6 to=0").ok
        assert app.run_command(f"track.add_auto {tr.id} channel=master param=gain_db beat=16 dur=4 from=-6 to=0").ok
        app.run_command(f"view.focus {tr.id}")
        app.notebook.handle_event({"type": "ready", "viewport": [1440, 840]})

        # 1. Ruler Loop Range `Sel` selects only items overlapping `[6, 14]` (beat 8 item!)
        app._tr_loop_range = (6.0, 14.0)
        app._tr_loop_enabled = True
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_sel_range"})
        assert len(app._tr_selected_auto_ids) == 1

        # 2. `Sel ->` extends selection from beat 8 to end of track (beats 8 & 16 -> 2 items!)
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_sel_from_here"})
        assert len(app._tr_selected_auto_ids) == 2

        # 3. `4b->` bulk nudge shifts BOTH selected items right by +4 beats (8->12, 16->20) in one Undoable step!
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_nudge_p4"})
        tr = app._active_track()
        starts = sorted(float(a["start_beat"]) for a in tr.payload["automations"])
        assert starts == [0.0, 12.0, 20.0]

        # 4. `x Del (2)` deletes BOTH selected items cleanly, leaving only the beat 0 item!
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_bulk_del"})
        tr = app._active_track()
        starts_after = [float(a["start_beat"]) for a in tr.payload["automations"]]
        assert starts_after == [0.0]
        assert len(app._tr_selected_auto_ids) == 0

        # 5. Plain Left-Drag on empty Track background starts marquee without Shift!
        app._handle_track_pointer_down(app.notebook.ctx, 300.0, 30.0, "left", 500.0, 200.0, shift_held=False)
        assert app._tr_marquee is not None
        assert app._tr_marquee["additive"] is False
