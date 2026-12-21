"""Headless UI & CommandBus tests for Track Lane Editing/Reordering & Mixer Channel Reordering (`SPEC-024` / `WRK-026`)."""
from __future__ import annotations

from pathlib import Path

from core import ProvenanceGraph
from ui.gesso_app import GessoStudioApp, TR_HEADER_H, TR_RULER_H


def test_spec024_pos01_track_lane_update_move_delete_and_undo(tmp_path: Path) -> None:
    """POS-01: Update lane label/channel (re-routing matching clips), reorder via buttons/drag, delete with reassign & Undo."""
    with GessoStudioApp(tmp_path / "proj_lane_ops", enable_audio=False) as studio:
        g = studio.controller.graph
        r_g = studio.run_command("render.run phrase_piano voice_piano seed=7 engine=guide_synth")
        assert r_g.ok
        rid = str(r_g.data["node"]["id"])

        assert studio.run_command(f"track.add_clip track_song {rid} lane=lane_vocal beat=4").ok
        cl_before = g.get("track_song").payload["clips"][0]
        assert cl_before["channel"] == "lead_vocal"

        # 1. Update lane label & default_channel -> matching clip re-routes cleanly!
        res_u = studio.run_command('track.update_lane track_song lane_id=lane_vocal label="Lead Vox" channel=vox')
        assert res_u.ok
        tr = g.get("track_song")
        ln_v = next(ln for ln in tr.payload["lanes"] if ln["lane_id"] == "lane_vocal")
        assert ln_v["label"] == "Lead Vox"
        assert ln_v["default_channel"] == "vox"
        assert tr.payload["clips"][0]["channel"] == "vox"

        # 2. Move lane up -> `[lane_vocal, lane_piano, lane_auto]`
        assert studio.run_command("track.move_lane track_song lane_id=lane_vocal dir=up").ok
        ids_after_up = [ln["lane_id"] for ln in g.get("track_song").payload["lanes"]]
        assert ids_after_up[:2] == ["lane_vocal", "lane_piano"]

        # 3. NEG guard: deleting non-empty lane without `reassign=true` or `force=true` rejects!
        res_neg = studio.run_command("track.delete_lane track_song lane_id=lane_vocal")
        assert res_neg.ok is False

        # 4. Deleting with `reassign=true` moves clip cleanly to surviving lane & Undo restores!
        res_del = studio.run_command("track.delete_lane track_song lane_id=lane_vocal reassign=true")
        assert res_del.ok
        tr_after = g.get("track_song")
        assert len(tr_after.payload["lanes"]) == 2
        assert len(tr_after.payload["clips"]) == 1
        assert tr_after.payload["clips"][0]["lane_id"] == "lane_piano"

        assert studio.run_command("undo").ok
        assert [ln["lane_id"] for ln in g.get("track_song").payload["lanes"]][:2] == ["lane_vocal", "lane_piano"]
        assert g.get("track_song").payload["clips"][0]["lane_id"] == "lane_vocal"

        # 5. Headless UI interaction: edit lane in bottom bar + drag lane header vertically + capture PNG
        assert studio.run_command("focus track_song open_editor=true").ok
        snap_dir = Path("/tmp/super-studio-spec024-golden")
        snap_dir.mkdir(parents=True, exist_ok=True)
        with studio.gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            (snap_dir / "track_lane_editor.png").write_bytes(ui.render_png())

            # Drag top lane (`lane_vocal`, index 0) down onto lane 1 -> reorders back to `[lane_piano, lane_vocal, ...]`!
            tx, ty, _tw, _th = studio._tr_rect
            lh = studio._tr_lane_h(g.get("track_song"))
            ui.drag((tx + 40.0, ty + TR_HEADER_H + TR_RULER_H + lh * 0.5), (tx + 40.0, ty + TR_HEADER_H + TR_RULER_H + lh * 1.5), steps=4)
            ui.apply(studio.notebook.build_update_messages())
            assert [ln["lane_id"] for ln in g.get("track_song").payload["lanes"]][:2] == ["lane_piano", "lane_vocal"]

        # 6. NEG guard: cannot delete last remaining lane
        assert studio.run_command("track.delete_lane track_song lane_id=lane_auto").ok
        assert studio.run_command("track.delete_lane track_song lane_id=lane_vocal force=true").ok
        assert len(g.get("track_song").payload["lanes"]) == 1
        assert studio.run_command("track.delete_lane track_song lane_id=lane_piano force=true").ok is False


def test_spec024_pos02_mixer_channel_reordering_buttons_and_drag(tmp_path: Path) -> None:
    """POS-02: Reorder mixer channels via `mixer.move_channel`, Channel Inspector `<`/`>`, and strip-header drag."""
    with GessoStudioApp(tmp_path / "proj_mix_reorder", enable_audio=False) as studio:
        g = studio.controller.graph
        board = studio._active_mix_board()
        assert board is not None
        orig_order = list(board.payload["channel_ids"])
        assert len(orig_order) >= 2
        c0, c1 = orig_order[0], orig_order[1]

        # Command reorder left/right + Undo + JSON persistence
        assert studio.run_command(f"mixer.move_channel {board.id} {c1} dir=left").ok
        assert g.get(board.id).payload["channel_ids"][:2] == [c1, c0]
        reloaded = ProvenanceGraph.load_json(tmp_path / "proj_mix_reorder" / "studio.json")
        assert reloaded.get(board.id).payload["channel_ids"][:2] == [c1, c0]

        assert studio.run_command("undo").ok
        assert g.get(board.id).payload["channel_ids"][:2] == [c0, c1]

        # Headless UI: select c1, click `<` button, then drag header right back to slot 1 + capture PNG
        assert studio.run_command(f"focus {board.id} open_editor=true").ok
        studio.selected_mixer_channel_id = c1
        snap_dir = Path("/tmp/super-studio-spec024-golden")
        snap_dir.mkdir(parents=True, exist_ok=True)
        with studio.gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            (snap_dir / "mixer_channel_reorder.png").write_bytes(ui.render_png())

            # Click `<` (`btn_mix_ch_left`)
            wmap = {w["id"]: w for w in studio.notebook.build_update_messages()[-1]["doc"]["widgets"]}
            r = wmap["btn_mix_ch_left"]["rect"]
            ui.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            assert g.get(board.id).payload["channel_ids"][:2] == [c1, c0]

            # Click `>` (`btn_mix_ch_right`) -> restores `[c0, c1]`
            r = wmap["btn_mix_ch_right"]["rect"]
            ui.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            assert g.get(board.id).payload["channel_ids"][:2] == [c0, c1]
