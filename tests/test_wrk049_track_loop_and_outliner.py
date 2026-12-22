"""WRK-049 tests: Track Timeline Loop Selection (`view.loop`, ruler drag, marker loop, C audio loop)
and Searchable/Filterable/Collapsible DAG Outliner (`Takes`, `Unpl`, `New↓`/`A-Z`)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from ui.gesso_app import TR_HEADER_H, TR_LANE_W, TR_RULER_H, GessoStudioApp


def _widget_ids(msgs: list[dict]) -> set[str]:
    out: set[str] = set()
    for m in msgs:
        for w in (m.get("doc") or {}).get("widgets", []):
            if "id" in w:
                out.add(str(w["id"]))
    return out


def _hit_region_ids(msgs: list[dict]) -> list[str]:
    out: list[str] = []
    for m in msgs:
        for hr in (m.get("doc") or {}).get("hit_regions", []):
            if "id" in hr:
                out.append(str(hr["id"]))
    return out


def test_track_loop_selection_commands_drag_marker_and_audio(tmp_path: Path) -> None:
    app = GessoStudioApp(tmp_path / "proj_loop", enable_audio=True, start_audio_device=False)
    try:
        r_p = app.run_command("phrase.create name=Melody bars=4", toast=False)
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])
        app.run_command(f"note.add {pid} pitch=60 beat=0 dur=4 vel=100", toast=False)
        app.run_command(f"note.add {pid} pitch=64 beat=4 dur=4 vel=100", toast=False)

        r_v = app.run_command("voice.create name=LeadGuide role=instrument engine=guide_synth", toast=False)
        assert r_v.ok
        vid = str(r_v.data["node"]["id"])
        r_tk = app.run_command(f"render.run {pid} {vid} seed=1", toast=False)
        assert r_tk.ok
        tk_id = str(r_tk.data["node"]["id"])

        r_tr = app.run_command("track.create name=SongLoop bars=16", toast=False)
        assert r_tr.ok
        tid = str(r_tr.data["node"]["id"])
        ln_id = app.controller.graph.get(tid).payload["lanes"][0]["lane_id"]
        assert app.run_command(f"track.add_clip {tid} {tk_id} lane={ln_id} beat=0", toast=False).ok
        assert app.run_command(f"track.add_clip {tid} {tk_id} lane={ln_id} beat=16", toast=False).ok
        assert app.run_command(f"track.add_marker {tid} beat=0 label=Intro color=#F59E0B", toast=False).ok
        assert app.run_command(f"track.add_marker {tid} beat=16 label=Chorus color=#10B981", toast=False).ok
        assert app.run_command(f"track.add_marker {tid} beat=32 label=Bridge color=#38BDF8", toast=False).ok
        assert app.run_command(f"view.focus {tid} open_editor=true", toast=False).ok

        # 1. `view.loop 16 32` sets loop range and propagates exact sample bounds to C audio loop
        assert app.run_command("view.loop 16 32", toast=False).ok
        assert app._tr_loop_range == (16.0, 32.0)
        assert app._tr_loop_enabled is True

        app.play_mode = "track"
        assert app._sync_audio_for_track() is True
        sr = app.audio.sample_rate
        spb = 60.0 / float(app._get_bpm())
        f0, f1 = app._compute_track_loop_frames(app._tr_loop_max_frames)
        assert f0 == pytest.approx(int(round(16.0 * spb * sr)), abs=2)
        assert f1 == pytest.approx(int(round(32.0 * spb * sr)), abs=2)

        # Toggle pauses loop without losing range; clear removes range
        assert app.run_command("view.loop toggle", toast=False).ok
        assert app._tr_loop_enabled is False
        assert app._tr_loop_range == (16.0, 32.0)
        assert app._compute_track_loop_frames(app._tr_loop_max_frames) == (0, app._tr_loop_max_frames)

        assert app.run_command("view.loop off", toast=False).ok
        assert app._tr_loop_range is None

        # 2. Marker 1-click Loop (`btn_tr_marker_loop`) loops [Chorus 16 .. Bridge 32)!
        app._tr_selected_marker_beat = 16.0
        app.notebook.build_update_messages()
        app.notebook.handle_event({"type": "widget_event", "id": "btn_tr_marker_loop", "kind": "button"})
        assert app._tr_loop_range == (16.0, 32.0)
        assert app._tr_loop_enabled is True

        # 3. Direct mouse drag across Track Ruler (`track_ruler`) sets bar-snapped loop range!
        app.run_command("view.loop off", toast=False)
        with app.gesso.HeadlessSession(app.notebook, 1220, 686, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            tx, ty, _tw, _th = app._tr_rect
            gx = tx + TR_LANE_W
            ry = ty + TR_HEADER_H + TR_RULER_H * 0.5
            x0 = gx + (4.5 - app.tr_left_beat) * app.tr_px_per_beat
            x1 = gx + (15.0 - app.tr_left_beat) * app.tr_px_per_beat
            ui.drag((x0, ry), (x1, ry), steps=5)
            assert app._tr_loop_range == (4.0, 16.0)
            assert app._tr_loop_enabled is True

            # Save visual snapshot showing cyan loop bracket + upgraded DAG Outliner!
            app._tr_selected_marker_beat = None
            ui.apply(app.notebook.build_update_messages())
            if os.environ.get("SUPER_STUDIO_DUMP_PNG") == "1":
                Path("/tmp/wrk049_loop_and_outliner.png").write_bytes(ui.render_png())
    finally:
        app.close()


def test_outliner_search_newest_unplaced_and_collapsible_sections(tmp_path: Path) -> None:
    app = GessoStudioApp(tmp_path / "proj_outliner", enable_audio=False)
    try:
        # Create two distinct phrases & voices and render 2 takes
        r_p1 = app.run_command('phrase.create name="Alpha Piano" bars=2', toast=False)
        p1 = str(r_p1.data["node"]["id"])
        app.run_command(f"note.add {p1} pitch=60 beat=0 dur=2 vel=100", toast=False)

        r_p2 = app.run_command('phrase.create name="Violin Sunrise" bars=2', toast=False)
        p2 = str(r_p2.data["node"]["id"])
        app.run_command(f"note.add {p2} pitch=72 beat=0 dur=2 vel=100", toast=False)

        r_v = app.run_command('voice.create name="Solo Violin" role=instrument engine=guide_synth', toast=False)
        vid = str(r_v.data["node"]["id"])

        tk1 = str(app.run_command(f"render.run {p1} {vid} seed=1", toast=False).data["node"]["id"])
        tk2 = str(app.run_command(f"render.run {p2} {vid} seed=2", toast=False).data["node"]["id"])

        # Place ONLY tk1 on the active track, leaving tk2 unplaced
        r_tr = app.run_command("track.create name=Arr bars=8", toast=False)
        tid = str(r_tr.data["node"]["id"])
        ln_id = app.controller.graph.get(tid).payload["lanes"][0]["lane_id"]
        assert app.run_command(f"track.add_clip {tid} {tk1} lane={ln_id} beat=0", toast=False).ok
        assert app.run_command(f"view.focus {tid} open_editor=true", toast=False).ok

        # 1. Default `New↓` puts newest take (`tk2`) BEFORE `tk1` in the DAG Outliner!
        msgs = app.notebook.build_update_messages()
        hrs = _hit_region_ids(msgs)
        assert f"outliner:{tk2}" in hrs and f"outliner:{tk1}" in hrs
        assert hrs.index(f"outliner:{tk2}") < hrs.index(f"outliner:{tk1}")

        # 2. `Unpl` filter shows ONLY unplaced takes (`tk2`), hiding already-placed `tk1`!
        app.notebook.handle_event({"type": "widget_event", "id": "btn_outliner_unplaced", "kind": "button"})
        hrs_unpl = _hit_region_ids(app.notebook.build_update_messages())
        assert f"outliner:{tk2}" in hrs_unpl
        assert f"outliner:{tk1}" not in hrs_unpl
        # Turn `Unpl` & `Takes` back off
        app.notebook.handle_event({"type": "widget_event", "id": "btn_outliner_unplaced", "kind": "button"})
        app.notebook.handle_event({"type": "widget_event", "id": "btn_outliner_takes_only", "kind": "button"})

        # 3. Search box (`outliner_search_in`) filters live by upstream phrase/voice name!
        app.notebook.handle_event({"type": "widget_event", "id": "outliner_search_in", "kind": "text_input", "value": "Sunrise"})
        hrs_q = _hit_region_ids(app.notebook.build_update_messages())
        assert f"outliner:{p2}" in hrs_q
        assert f"outliner:{tk2}" in hrs_q
        assert f"outliner:{p1}" not in hrs_q
        assert f"outliner:{tk1}" not in hrs_q

        # Clear search
        app.notebook.handle_event({"type": "widget_event", "id": "btn_outliner_search_clr", "kind": "button"})
        assert app._outliner_search == ""

        # 4. Collapsible section headers (`outliner_sec:PHRASES`) hide phrase rows cleanly!
        app._outliner_collapsed.add("PHRASES")
        hrs_col = _hit_region_ids(app.notebook.build_update_messages())
        assert "outliner_sec:PHRASES" in hrs_col
        assert f"outliner:{p1}" not in hrs_col
        assert f"outliner:{tk2}" in hrs_col
    finally:
        app.close()
