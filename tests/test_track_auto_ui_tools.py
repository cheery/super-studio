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


def test_bug085_exact_beat_split_cut_tool_and_mid_song_cursor_insert(tmp_path: Path) -> None:
    """Regression for BUG-085: exact-beat right-click Split Here, `✂ Cut` tool, `_tr_cursor_beat` mid-song Outliner `+`, `+4b @Cur`, and empty-space context menu."""
    with GessoStudioApp(tmp_path / "proj_bug085", enable_audio=False) as app:
        tr = app._active_track()
        ph = app._active_phrase()
        assert tr is not None and ph is not None
        # Make a 16-beat (4-bar) phrase clip at beat 0 so non-midpoint splits (e.g. beat 10.0) are distinct from midpoint (8.0)
        assert app.run_command(f"phrase.set_notes {ph.id} bars=4 notes='[{{\"pitch\":60,\"start_beat\":0,\"duration_beats\":16,\"velocity\":100}}]'").ok
        add_r = app.run_command(f"track.add_clip {tr.id} {ph.id} lane=lane_1 beat=0")
        assert add_r.ok, add_r.error
        cid = str(add_r.data["clip_id"])
        app.run_command(f"view.focus {tr.id}")
        app.notebook.handle_event({"type": "ready", "viewport": [1440, 840]})

        # 1. Right-click context menu on clip at beat 10.0 offers `✂ Split Here (@ 10b)` with `beat=10`, NOT midpoint 8!
        tr = app._active_track()
        app._tr_selected_clip_ids = {cid}
        app._tr_ctx_click_beat = 10.0
        items = app._build_track_clip_context_items(ph)
        split_item = next((it for it in items if "Split Here" in it[0]), None)
        assert split_item is not None, items
        assert "@ 10b" in split_item[0]
        assert "beat=10" in split_item[1]
        sp_r = app.run_command(split_item[1])
        assert sp_r.ok, sp_r.error
        tr = app._active_track()
        clips = sorted(tr.payload["clips"], key=lambda c: float(c["start_beat"]))
        assert [float(c["start_beat"]) for c in clips] == [0.0, 10.0]

        # 2. Enabling `✂ Cut` tool (`btn_tr_cut_mode`) slices left clip immediately at exact clicked beat 3.5!
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_cut_mode"})
        assert app._tr_cut_mode is True
        left_cl = clips[0]
        assert app._try_track_cut_clip_at(app.notebook.ctx, tr, left_cl, 3.5) is True
        tr = app._active_track()
        starts_cut = sorted(float(c["start_beat"]) for c in tr.payload["clips"])
        assert starts_cut == [0.0, 3.5, 10.0]
        # Turn Cut tool back off
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_cut_mode"})
        assert app._tr_cut_mode is False

        # 3. Clicking empty Track space sets `_tr_cursor_beat`; Outliner `+` places phrase at `_tr_cursor_beat` (32.0)!
        app._tr_cursor_beat = 32.0
        app._tr_selected_lane_id = "lane_1"
        app.notebook.handle_event({
            "type": "pointer_down",
            "region_id": f"outliner_add:{ph.id}",
            "button": "left",
            "screen": [100.0, 200.0],
        })
        tr = app._active_track()
        starts_ins = sorted(float(c["start_beat"]) for c in tr.payload["clips"])
        assert 32.0 in starts_ins

        # 4. `+4b @Cur` (`btn_tr_ins_cur`) inserts 4 bars (16 beats) at `_tr_cursor_beat` (Bar 9 = beat 32), pushing clip 32 -> 48!
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_ins_cur"})
        tr = app._active_track()
        starts_shifted = sorted(float(c["start_beat"]) for c in tr.payload["clips"])
        assert 48.0 in starts_shifted
        assert 32.0 not in starts_shifted

        # 5. Right-clicking empty Track space at beat 24.0 offers Place Phrase (@ 24b) and Insert 4 Bars Here (Bar 7)
        app._tr_ctx_click_beat = 24.0
        app._tr_ctx_click_lane_id = "lane_1"
        empty_items = app._build_context_menu_items(tr)
        labels = [it[0] for it in empty_items]
        assert any("+ Place Phrase:" in lbl and "@ 24b" in lbl for lbl in labels), labels
        assert any("+ Insert 4 Bars Here (Bar 7)" in lbl for lbl in labels), labels

        # 6. Track duration in seconds (`_track_duration_sec` / `_format_track_duration`) tracks clip end & BPM cleanly!
        assert app.run_command("bpm 120").ok
        tr = app._active_track()
        # Latest clip starts at beat 48 and is 16 beats long -> ends at beat 64 = 32.0s @ 120 BPM!
        assert abs(app._track_duration_sec(tr) - 32.0) < 0.1
        assert app._format_track_duration(tr) == "0:32 (32s)"


def test_spec074_track_clip_micro_offset_grid_locked_live_and_offline(tmp_path: Path) -> None:
    """Verify SPEC-074: grid-locked `offset_beats` stays intact across moves/copy/paste, shifts `flatten_track`, and validates [-4, 4]."""
    with GessoStudioApp(tmp_path / "proj_spec074", enable_audio=False) as app:
        tr = app._active_track()
        ph = app._active_phrase()
        assert tr is not None and ph is not None
        add_r = app.run_command(f"track.add_clip {tr.id} {ph.id} lane=lane_1 beat=16")
        assert add_r.ok, add_r.error
        cid = str(add_r.data["clip_id"])
        app.run_command(f"view.focus {tr.id}")
        app.notebook.handle_event({"type": "ready", "viewport": [1440, 840]})
        app._tr_selected_clip_ids = {cid}

        # 1. Clicking `«¼` (`btn_tr_offset_dec`) nudges offset_beats to -0.25 while keeping start_beat locked at 16!
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_offset_dec"})
        tr = app._active_track()
        cl = next(c for c in tr.payload["clips"] if c["clip_id"] == cid)
        assert float(cl["start_beat"]) == 16.0
        assert float(cl["offset_beats"]) == -0.25

        # 2. Both live and offline pipelines read `flatten_track()`, which shifts audio start_beat to 15.75!
        flat_clips, _ = app.controller.runner.flatten_track(app.controller.graph, tr.id)
        assert len(flat_clips) == 1
        assert abs(float(flat_clips[0]["start_beat"]) - 15.75) < 1e-6

        # 3. Moving clip to bar boundary beat 24 keeps `offset_beats == -0.25` intact (never snaps back to 0)!
        assert app.run_command(f"track.move_clip {tr.id} clip_id={cid} beat=24").ok
        tr = app._active_track()
        cl2 = next(c for c in tr.payload["clips"] if c["clip_id"] == cid)
        assert float(cl2["start_beat"]) == 24.0
        assert float(cl2["offset_beats"]) == -0.25

        # 4. NEG-1: Out-of-range offset (> 4.0 beats) fails closed!
        bad_r = app.run_command(f"track.trim_clip {tr.id} {cid} offset=5.0")
        assert not bad_r.ok

        # 5. Clicking `¼»` (`btn_tr_offset_inc`) brings -0.25 back to 0 and omits `offset_beats` (zero v1 hash drift!)
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_offset_inc"})
        tr = app._active_track()
        cl3 = next(c for c in tr.payload["clips"] if c["clip_id"] == cid)
        assert "offset_beats" not in cl3


def test_track_new_phrase_at_cursor_inherits_meter_and_lane_voice(tmp_path: Path) -> None:
    """Verify clicking `+ Phrase` on Track creates a new phrase at `_tr_cursor_beat` on the clicked lane, inherits Track meter & lane voice, and opens Phrase Editor."""
    with GessoStudioApp(tmp_path / "proj_new_phr_cur", enable_audio=False) as app:
        tr = app._active_track()
        assert tr is not None
        assert app.run_command(f"track.set_meter {tr.id} 11/8").ok
        assert app.run_command("voice.create name='Djent-Kitara' engine=wasm_synth model_ref=gestate_djent_guitar_v1 node_id=voice_djent_guitar").ok
        assert app.run_command(f"track.add_lane {tr.id} label='Djent-Kitara' channel=djent_guitar").ok
        tr = app._active_track()
        dj_lane = next(ln["lane_id"] for ln in tr.payload["lanes"] if ln.get("default_channel") == "djent_guitar")

        app.run_command(f"view.focus {tr.id}")
        app.notebook.handle_event({"type": "ready", "viewport": [1440, 840]})
        # Simulate user clicking empty spot on Djent lane at beat 187.0
        app._tr_selected_lane_id = dj_lane
        app._tr_cursor_beat = 187.0
        app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_new_phrase_at_cur"})

        # New phrase is created in 11/8, opened in Phrase Editor, Djent voice auto-chambered,
        # and placed at beat 187 as a real derived `realization` render take (NOT a draft clip)!
        p_new = app._focal_node()
        assert p_new is not None and p_new.kind == "phrase"
        assert p_new.payload.get("time_sig") == "11/8"
        assert app.selected_voice_id == "voice_djent_guitar"
        g = app.controller.graph
        tr_after = app._active_track()
        take_id = str(app.selected_realization_id or "")
        assert take_id and take_id in g and g.get(take_id).kind == "realization"
        take_n = g.get(take_id)
        assert take_n.is_derived and take_n.origin.inputs["phrase"] == (p_new.id,)
        assert take_n.origin.inputs["voice"] == ("voice_djent_guitar",)
        cl = next((c for c in tr_after.payload["clips"] if c.get("source_node_id") == take_id), None)
        assert cl is not None
        assert cl["lane_id"] == dj_lane
        assert float(cl["start_beat"]) == 187.0
        assert cl.get("realization_id") == take_id
        assert "voice_node_id" not in cl

        # Rendering the newly created phrase via `enqueue_render` fills the EXACT placed take in-place (no duplicate take)!
        assert app.run_command(
            f"phrase.set_notes {p_new.id} bars=1 notes='[{{\"pitch\":40,\"start_beat\":0,\"duration_beats\":1,\"velocity\":110}}]'"
        ).ok
        takes_before = len(list(g.nodes(kind="realization")))
        app.enqueue_render(async_mode=False)
        assert len(list(g.nodes(kind="realization"))) == takes_before
        assert app.selected_realization_id == take_id
        take_done = g.get(take_id)
        assert not take_done.payload.get("pending")
        assert str(take_done.payload.get("audio_sha256") or "") != ""

        # Empty-space right-click context menu also leads with `+ New Phrase Here (@ Xb)` and places a render take
        # (including on a Vocal lane with empty initial lyrics, undoable in 1 step)!
        app.run_command(f"view.focus {tr_after.id}")
        app._tr_ctx_click_beat = 198.0
        app._tr_ctx_click_lane_id = "lane_vocal"
        items = app._build_context_menu_items(tr_after)
        assert items and "+ New Phrase Here (@ 198b)" in items[0][0]
        undo_before_vox = len(g._undo_stack)
        vox_r = app.run_command(items[0][1])
        assert vox_r.ok, vox_r.error
        vox_tid = str(vox_r.data["realization_id"])
        assert vox_tid and g.get(vox_tid).kind == "realization"
        assert len(g._undo_stack) == undo_before_vox + 1
        assert app.run_command("undo").ok
        assert vox_tid not in g

        # Sibling `SPEC-041` `rhythm_grid` (e.g. 5/7/9/5 tuplets) is inherited automatically by `track.new_phrase`!
        g.set_metadata(
            p_new.id,
            {
                **dict(p_new.metadata),
                "rhythm_grid": {
                    "version": 1,
                    "default_div": 4,
                    "spans": [{"start": 0.0, "end": 4.0, "div": 5}, {"start": 4.0, "end": 8.0, "div": 7}],
                },
            },
        )
        inh_r = app.run_command(f"track.new_phrase {tr_after.id} lane=lane_piano beat=187 bars=2 open=false")
        assert inh_r.ok, inh_r.error
        p_inh = g.get(str(inh_r.data["phrase_id"]))
        rg_inh = p_inh.metadata.get("rhythm_grid")
        assert isinstance(rg_inh, dict) and [(s["start"], s["end"], s["div"]) for s in rg_inh["spans"]] == [
            (0.0, 4.0, 5),
            (4.0, 8.0, 7),
        ]


def test_bug088_automation_over_clip_split_band_hit_test_and_visual(tmp_path: Path) -> None:
    """`BUG-088`: Automation block sitting on top of a clip on the same lane must be 100% clickable in its
    purple lower body while leaving the clip's top title bar visible and clickable for the clip."""
    from ui.gesso.shared import TR_HEADER_H, TR_LANE_W, TR_RULER_H

    with GessoStudioApp(tmp_path / "proj_bug088", enable_audio=False) as app:
        tr = app._active_track()
        assert tr is not None
        ph = app.controller.graph.nodes(kind="phrase")[0]
        v = app.controller.graph.nodes(kind="voice")[0]
        # Place a 4-bar (16b) clip on `lane_piano` at beat 0
        assert app.run_command(f"track.add_clip {tr.id} {ph.id} lane=lane_piano beat=0 voice={v.id}").ok
        # Place an overlapping automation block on the SAME `lane_piano` (beats 2..10)
        r_au1 = app.run_command(
            f"track.add_curve {tr.id} lane=lane_piano channel=piano param=gain_db beat=2 dur=8 points='[[0,-6],[4,0],[8,-3]]' label='Piano Swell'"
        )
        assert r_au1.ok, r_au1.error
        au1_id = str(r_au1.data["auto_id"])
        # Place a standalone automation block on empty `lane_auto` (beats 1..9)
        r_au2 = app.run_command(
            f"track.add_curve {tr.id} lane=lane_auto channel=master param=gain_db beat=1 dur=8 points='[[0,-8],[8,0]]' label='Master Fade'"
        )
        assert r_au2.ok, r_au2.error
        au2_id = str(r_au2.data["auto_id"])

        app.run_command(f"view.focus {tr.id}", toast=False)
        tr_now = app.controller.graph.get(tr.id)
        clip_id = str(tr_now.payload["clips"][-1]["clip_id"])

        with app.gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            ui.render_png()  # prime `_tr_rect` & layout
            tx, ty, _tw, _th = app._tr_rect
            view_top = ty + TR_HEADER_H + TR_RULER_H
            lane_h = app._tr_lane_h(tr_now)
            au1_obj = next(a for a in tr_now.payload["automations"] if a["auto_id"] == au1_id)
            au2_obj = next(a for a in tr_now.payload["automations"] if a["auto_id"] == au2_id)
            y_off1, ah1, _sb1, _ve1, over1 = app._auto_block_visual_rect(tr_now, au1_obj, lane_h)
            y_off2, ah2, _sb2, _ve2, over2 = app._auto_block_visual_rect(tr_now, au2_obj, lane_h)
            assert over1 is True and y_off1 >= 22.0
            assert over2 is False and y_off2 == 8.0 and ah2 >= 24.0

            click_x = tx + TR_LANE_W + (5.0 - app.tr_left_beat) * app.tr_px_per_beat
            # 1) Click purple automation body on `lane_piano` -> MUST select automation, NOT clip!
            ui.click(click_x, view_top + y_off1 + min(14.0, ah1 * 0.5))
            assert app._tr_selected_auto_ids == {au1_id}
            assert app._tr_selected_clip_ids == set()
            Path("/tmp/bug088_auto_over_clip.png").write_bytes(ui.render_png())

            # 2) Click clip's unobstructed top title strip above the automation -> MUST select clip!
            ui.click(click_x, view_top + 12.0)
            assert app._tr_selected_clip_ids == {clip_id}
            assert app._tr_selected_auto_ids == set()

            # 3) Click full-height standalone automation on `lane_auto` (lane index 2) -> selects `au2_id`
            ui.click(click_x, view_top + 2.0 * lane_h + 14.0)
            assert app._tr_selected_auto_ids == {au2_id}
            assert app._tr_selected_clip_ids == set()


def test_bug089_copy_dup_and_add_auto_stay_under_cursor_or_on_screen(tmp_path: Path) -> None:
    """`BUG-089`: Copying/pasting, duplicating, or adding takes/automations on a Track must place
    new items under the visible cursor (or mouse hover / visible screen) and never silently off-screen."""
    with GessoStudioApp(tmp_path / "proj_bug089", enable_audio=False) as app:
        tr = app._active_track()
        ph = app.controller.graph.nodes(kind="phrase")[0]
        v = app.controller.graph.nodes(kind="voice")[0]
        assert tr is not None
        assert app.run_command(f"track.set_bars {tr.id} 40").ok  # 160 beats total
        # Add an outro clip + outro automation far off-screen at beat 140..144
        assert app.run_command(f"track.add_clip {tr.id} {ph.id} lane=lane_piano beat=140 voice={v.id}").ok
        assert app.run_command(
            f"track.add_auto {tr.id} lane=lane_piano channel=piano param=gain_db beat=140 dur=4 from=-6 to=0"
        ).ok
        # Add a clip + automation near beat 0..4
        r_cl0 = app.run_command(f"track.add_clip {tr.id} {ph.id} lane=lane_piano beat=0 voice={v.id}")
        r_au0 = app.run_command(
            f"track.add_auto {tr.id} lane=lane_piano channel=piano param=gain_db beat=0 dur=4 from=-12 to=0"
        )
        assert r_cl0.ok and r_au0.ok
        cl0_id = str(r_cl0.data["clip_id"])
        au0_id = str(r_au0.data["auto_id"])

        app.run_command(f"view.focus {tr.id}", toast=False)
        with app.gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            ui.render_png()  # prime `_tr_rect` & visible beat span
            tr_now = app.controller.graph.get(tr.id)
            vis_b = app._tr_visible_beats(tr_now)
            assert vis_b > 12.0

            # 1) Scroll mid-song (`tr_left_beat = 60`), set cursor at beat 68 -> `+ Auto` MUST land at 68.0 (NOT 0 or 144!)
            app._set_tr_left_beat(60.0, tr_now)
            app._set_track_cursor_beat(68.0)
            app._tr_selected_lane_id = "lane_piano"
            app.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_add_auto"})
            tr_now = app.controller.graph.get(tr.id)
            added_aid = next(iter(app._tr_selected_auto_ids))
            added_au = next(a for a in tr_now.payload["automations"] if a["auto_id"] == added_aid)
            assert float(added_au["start_beat"]) == 68.0

            # 2) Copy beat-0 automation, scroll to `tr_left_beat = 60`, click cursor at 76 (selection cleared), Paste -> 76.0 (NOT 144!)
            app._tr_selected_auto_ids = {au0_id}
            app._tr_selected_clip_ids.clear()
            app._mark_track_selection_changed()
            app._track_copy_selected(app.notebook.ctx)
            app._tr_selected_auto_ids.clear()
            app._set_track_cursor_beat(76.0)
            app._track_paste_clipboard(app.notebook.ctx)
            tr_now = app.controller.graph.get(tr.id)
            pasted_aid = next(iter(app._tr_selected_auto_ids))
            pasted_au = next(a for a in tr_now.payload["automations"] if a["auto_id"] == pasted_aid)
            assert float(pasted_au["start_beat"]) == 76.0

            # 3) Copy beat-0 clip, hover mouse at beat 84 on screen (selection cleared & no cursor), Ctrl+V -> 84.0 under mouse!
            app._tr_selected_clip_ids = {cl0_id}
            app._tr_selected_auto_ids.clear()
            app._mark_track_selection_changed()
            app._track_copy_selected(app.notebook.ctx)
            app._tr_selected_clip_ids.clear()
            app._tr_cursor_beat = None
            app._tr_hover_beat = 84.0
            app._track_paste_clipboard(app.notebook.ctx, from_keyboard=True)
            tr_now = app.controller.graph.get(tr.id)
            pasted_cid = next(iter(app._tr_selected_clip_ids))
            pasted_cl = next(c for c in tr_now.payload["clips"] if c["clip_id"] == pasted_cid)
            assert float(pasted_cl["start_beat"]) == 84.0
            assert pasted_cl.get("voice_node_id") == v.id

            # 4) Off-screen selected item (`au0_id` at beat 0..4 while screen is `[60, 60+vis_b]`): Dup places on screen (NOT beat 4)!
            app._tr_selected_auto_ids = {au0_id}
            app._tr_selected_clip_ids.clear()
            app._mark_track_selection_changed()
            app._tr_cursor_beat = None
            app._tr_hover_beat = None
            app._track_duplicate_selected(app.notebook.ctx)
            tr_now = app.controller.graph.get(tr.id)
            dup_aid = next(iter(app._tr_selected_auto_ids))
            dup_au = next(a for a in tr_now.payload["automations"] if a["auto_id"] == dup_aid)
            vis_lo, vis_hi = app._tr_visible_window(tr_now)
            assert vis_lo <= float(dup_au["start_beat"]) < vis_hi

            # 5) Collision that would push Dup off-screen: create giant blocker on `[12, 130]` for `master.pan`,
            #    put target at `[8, 12]` while screen is `[0, vis_b]` -> Dup finds free visible slot `[4, 8]` on screen!
            app._set_tr_left_beat(0.0, tr_now)
            r_t = app.run_command(f"track.add_auto {tr.id} lane=lane_auto channel=master param=pan beat=8 dur=4 from=-0.5 to=0.5")
            r_blk = app.run_command(f"track.add_auto {tr.id} lane=lane_auto channel=master param=pan beat=12 dur=118 from=0 to=0.5")
            assert r_t.ok and r_blk.ok
            app._tr_selected_auto_ids = {str(r_t.data["auto_id"])}
            app._tr_selected_clip_ids.clear()
            app._mark_track_selection_changed()
            app._track_duplicate_selected(app.notebook.ctx)
            tr_now = app.controller.graph.get(tr.id)
            dup_pan_aid = next(iter(app._tr_selected_auto_ids))
            dup_pan_au = next(a for a in tr_now.payload["automations"] if a["auto_id"] == dup_pan_aid)
            assert 0.0 <= float(dup_pan_au["start_beat"]) < app._tr_visible_beats(tr_now)
            assert float(dup_pan_au["start_beat"]) == 4.0

            # 6) Duplicating past end of Track (past `length_bars`) extends `_tr_total_beats` AND auto-scrolls into view!
            assert app.run_command(f"track.set_bars {tr.id} 8").ok
            tr_now = app.controller.graph.get(tr.id)
            app._set_tr_left_beat(0.0, tr_now)
            r_edge = app.run_command(f"track.add_auto {tr.id} lane=lane_auto channel=master param=gain_db beat=156 dur=4 from=-6 to=0")
            assert r_edge.ok
            tr_now = app.controller.graph.get(tr.id)
            assert app._tr_total_beats(tr_now) >= 160.0
            app._set_tr_left_beat(160.0 - vis_b, tr_now)
            app._tr_selected_auto_ids = {str(r_edge.data["auto_id"])}
            app._tr_selected_clip_ids.clear()
            app._mark_track_selection_changed()
            app._track_duplicate_selected(app.notebook.ctx)
            tr_now = app.controller.graph.get(tr.id)
            dup_edge_aid = next(iter(app._tr_selected_auto_ids))
            dup_edge_au = next(a for a in tr_now.payload["automations"] if a["auto_id"] == dup_edge_aid)
            sb_e = float(dup_edge_au["start_beat"])
            eb_e = sb_e + float(dup_edge_au["duration_beats"])
            assert app._tr_total_beats(tr_now) >= eb_e
            vis_lo2, vis_hi2 = app._tr_visible_window(tr_now)
            assert vis_lo2 - 1e-3 <= sb_e and eb_e <= vis_hi2 + 1e-3

            # 7) Empty-space context menu includes `+ Paste ... Here (@ Xb)` when clipboard is populated,
            #    and Automation Inspector renders `Copy` / `Paste` / `Dup` cleanly with zero overlap!
            app._tr_ctx_click_beat = 152.0
            app._tr_ctx_click_lane_id = "lane_piano"
            ctx_labels = [it[0] for it in app._build_context_menu_items(tr_now)]
            assert any("Paste" in lbl and "@ 152b" in lbl for lbl in ctx_labels), ctx_labels

            ui.apply(app.notebook.build_update_messages())
            doc = next(m["doc"] for m in reversed(app.notebook.build_update_messages()) if "doc" in m)
            wids = {w["id"] for w in doc["widgets"]}
            assert {"btn_tr_copy", "btn_tr_paste", "btn_tr_dup", "btn_tr_auto_flip", "btn_tr_edit_curve", "btn_tr_auto_del"} <= wids
            Path("/tmp/bug089_auto_inspector_and_cursor.png").write_bytes(ui.render_png())
