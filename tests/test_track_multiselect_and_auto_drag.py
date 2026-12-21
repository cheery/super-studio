"""Tests for SPEC-029 (`WRK-033`): Track Multi-Select, Copy/Paste/Duplicate & Cross-Lane Automation Drag."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import numpy as np


def test_spec029_track_multiselect_copy_paste_dup_and_cross_lane_auto_drag(tmp_path: Path) -> None:
    from ui.gesso_app import GessoStudioApp, TR_HEADER_H, TR_LANE_W, TR_RULER_H

    app = GessoStudioApp(tmp_path / "tr_multi_proj", enable_audio=False, start_audio_device=False)
    try:
        g = app.controller.graph
        sr = 48000
        sha, _ = app.controller.blob_store.put_audio(np.zeros((sr * 2, 2), dtype=np.float32), sr)
        r1 = g.create_node("realization", {"audio_sha256": sha, "sample_rate": sr, "duration_sec": Decimal("2.0")}, name="Take 1")
        tr = app._active_track()
        assert tr is not None

        # Place 2 clips on lane_piano (beat 0 & beat 4) + 1 automation block on lane_piano (beat 0..4)
        c1 = str(app.run_command(f"track.add_clip {tr.id} {r1.id} lane=lane_piano beat=0").data["clip_id"])
        c2 = str(app.run_command(f"track.add_clip {tr.id} {r1.id} lane=lane_piano beat=4").data["clip_id"])
        a_res = app.run_command(f"track.add_auto_preset {tr.id} preset=boost lane=lane_piano beat=0 dur=4")
        assert a_res.ok
        a1 = str(a_res.data["auto_id"])
        orig_curve_id = str(a_res.data["curve_id"])

        app.run_command(f"view.focus {tr.id} open_editor=true")
        with app.gesso.HeadlessSession(app.notebook, 1280, 760, software=True) as ui:
            def _sync() -> None:
                ui.apply(app.notebook.build_update_messages())

            _sync()
            tx, ty, _tw, _th = app._tr_rect
            lane_h = app._tr_lane_h(g.get(tr.id))
            lanes_top = ty + TR_HEADER_H + TR_RULER_H

            # POS-01: Drag automation block from lane_piano (row 0) down to lane_vocal (row 1) & right +4 beats!
            # Select auto block directly via command or drag (note clip c1 is at beat 0 on row 0, so put a1 at beat 8 first or drag from row 1)
            assert app.run_command(f"track.move_auto {tr.id} auto_id={a1} beat=8 lane=lane_piano").ok
            _sync()
            sx0 = tx + TR_LANE_W + 9.0 * app.tr_px_per_beat
            sy0 = lanes_top + 0.5 * lane_h
            sx1 = tx + TR_LANE_W + 13.0 * app.tr_px_per_beat
            sy1 = lanes_top + 1.5 * lane_h
            ui.drag((sx0, sy0), (sx1, sy1), steps=6)
            _sync()

            au_after = next(a for a in g.get(tr.id).payload["automations"] if a["auto_id"] == a1)
            assert au_after["lane_id"] == "lane_vocal"
            assert au_after["channel"] == "lead_vocal"
            assert float(au_after["start_beat"]) >= 11.0

            # NEG-01: Overlapping same-param automation on same channel/beat rejected cleanly
            res_a2 = app.run_command(f"track.add_auto_preset {tr.id} preset=duck lane=lane_vocal beat=0 dur=4")
            assert res_a2.ok
            a2 = str(res_a2.data["auto_id"])
            bad_move = app.run_command(f"track.move_auto {tr.id} auto_id={a2} beat={au_after['start_beat']} lane=lane_vocal")
            assert bad_move.ok is False

            # POS-02: Multi-select (2 clips + 1 auto) -> Group Move -> Duplicate -> Copy/Paste -> Multi-Delete -> Undo!
            app._tr_selected_clip_ids = {c1, c2}
            app._tr_selected_auto_ids = {a2}
            assert app.run_command(f"track.move_many {tr.id} clips={c1},{c2} autos={a2} dbeat=2 dlane=0").ok
            clips_now = {c["clip_id"]: float(c["start_beat"]) for c in g.get(tr.id).payload["clips"]}
            assert clips_now[c1] == 2.0 and clips_now[c2] == 6.0

            # Duplicate selected group (via Ctrl+D / Dup button!) -> clones 2 clips + 1 independent curve node!
            _sync()
            doc = next(m["doc"] for m in reversed(app.notebook.build_update_messages()) if "doc" in m)
            wmap = {w["id"]: w["rect"] for w in doc["widgets"]}
            dx, dy, dw, dh = wmap["btn_tr_dup"]
            ui.click(dx + dw * 0.5, dy + dh * 0.5)
            _sync()
            assert len(g.get(tr.id).payload["clips"]) == 4
            assert len(g.get(tr.id).payload["automations"]) == 3
            assert len(app._tr_selected_clip_ids) == 2
            assert len(app._tr_selected_auto_ids) == 1
            # Verify pasted automation owns a distinct cloned `curve` node!
            pasted_aid = next(iter(app._tr_selected_auto_ids))
            pasted_au = next(a for a in g.get(tr.id).payload["automations"] if a["auto_id"] == pasted_aid)
            assert pasted_au["curve_node_id"] != orig_curve_id

            # Copy & Paste via buttons!
            doc2 = next(m["doc"] for m in reversed(app.notebook.build_update_messages()) if "doc" in m)
            wmap2 = {w["id"]: w["rect"] for w in doc2["widgets"]}
            cx, cy, cw, ch = wmap2["btn_tr_copy"]
            ui.click(cx + cw * 0.5, cy + ch * 0.5)
            _sync()
            doc3 = next(m["doc"] for m in reversed(app.notebook.build_update_messages()) if "doc" in m)
            wmap3 = {w["id"]: w["rect"] for w in doc3["widgets"]}
            px, py, pw, ph = wmap3["btn_tr_paste"]
            ui.click(px + pw * 0.5, py + ph * 0.5)
            _sync()
            assert len(g.get(tr.id).payload["clips"]) == 6
            assert len(g.get(tr.id).payload["automations"]) == 4

            # Save visual PNG showing multi-selected clips + multi-point automation curves + presets!
            out_png = Path("/tmp/track_spec029_multiselect.png")
            out_png.write_bytes(ui.render_png())
            assert out_png.stat().st_size > 5000

            # Multi-delete removes all 3 selected pasted items atomically, and Undo restores them!
            assert app.run_command(
                f"track.delete_many {tr.id} clips={','.join(sorted(app._tr_selected_clip_ids))} autos={','.join(sorted(app._tr_selected_auto_ids))}"
            ).ok
            assert len(g.get(tr.id).payload["clips"]) == 4
            assert len(g.get(tr.id).payload["automations"]) == 3
            assert app.run_command("undo").ok
            assert len(g.get(tr.id).payload["clips"]) == 6
            assert len(g.get(tr.id).payload["automations"]) == 4
    finally:
        app.close()
