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


def test_bug087_track_loop_cold_warm_and_worker_play_never_jump_to_start(tmp_path: Path) -> None:
    """`BUG-087`: Track loop must start at `loop_f0` and wrap cleanly across Cold, Warm Stop->Play, and Desktop Worker Play."""
    app = GessoStudioApp(tmp_path / "proj_bug087", enable_audio=True, start_audio_device=False)
    try:
        r_p = app.run_command("phrase.create name=Melody bars=4", toast=False)
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])
        app.run_command(f"note.add {pid} pitch=60 beat=0 dur=4 vel=100", toast=False)
        app.run_command(f"note.add {pid} pitch=67 beat=4 dur=4 vel=100", toast=False)

        r_v = app.run_command("voice.create name=LeadGuide role=instrument engine=guide_synth", toast=False)
        assert r_v.ok
        vid = str(r_v.data["node"]["id"])
        r_tk = app.run_command(f"render.run {pid} {vid} seed=7", toast=False)
        assert r_tk.ok
        tk_id = str(r_tk.data["node"]["id"])

        r_tr = app.run_command("track.create name=SongLoop87 bars=16", toast=False)
        assert r_tr.ok
        tid = str(r_tr.data["node"]["id"])
        ln_id = app.controller.graph.get(tid).payload["lanes"][0]["lane_id"]
        for beat_pos in (0, 16, 32):
            assert app.run_command(f"track.add_clip {tid} {tk_id} lane={ln_id} beat={beat_pos}", toast=False).ok
        assert app.run_command(f"view.focus {tid} open_editor=true", toast=False).ok

        # Set loop to Bars 5–7 (beats 16..24 -> 4.0s..6.0s @ 120 BPM) BEFORE pressing Play!
        assert app.run_command("view.loop 16 24", toast=False).ok
        sr = app.audio.sample_rate
        spb = 60.0 / float(app._get_bpm())
        exp_f0 = int(round(16.0 * spb * sr))
        exp_f1 = int(round(24.0 * spb * sr))

        # 1) Cold Sync Play (`transport.play track`): must start at loop_f0 (NOT 0!) and wrap at loop_f1 -> loop_f0
        assert app.run_command("transport.play track", toast=False).ok
        m1 = app.step_playback_headless(frames=2048)
        assert exp_f0 <= int(m1["position_frames"]) < exp_f1, f"Cold play jumped outside loop: {m1}"
        # Advance past the 2-second loop end -> must wrap back into [exp_f0, exp_f1), NEVER to 0!
        for _ in range(55):
            m_step = app.step_playback_headless(frames=2048)
            assert exp_f0 <= int(m_step["position_frames"]) < exp_f1 + 4096, f"Loop escaped bounds: {m_step}"

        # 2) Stop -> change loop while STOPPED to [32..40] -> Warm Fast-Path Play!
        #    Note: `stop_playback()` sets `advancing=False` + `seek(0)` -> `fill()` sets `h->held=0`!
        app.stop_playback()
        app.step_playback_headless(frames=2048)  # flush stop seek(0) so C `h->held == 0`!
        assert app.run_command("view.loop 32 40", toast=False).ok
        exp2_f0 = int(round(32.0 * spb * sr))
        exp2_f1 = int(round(40.0 * spb * sr))
        assert app._warm_track_sig == app._active_track_live_sig()
        assert app.run_command("transport.play track", toast=False).ok
        m2 = app.step_playback_headless(frames=2048)
        assert exp2_f0 <= int(m2["position_frames"]) < exp2_f1, f"Warm Stop->Play jumped to start instead of loop: {m2}"

        # 3) Desktop Cold Worker Play (`_start_track_playback_worker`) after Stop (`h->held == 0`):
        app.stop_playback()
        app.step_playback_headless(frames=2048)
        app._warm_track_sig = None
        app._play_req_seq += 1
        app._start_track_playback_worker(app._play_req_seq, start_frame=0)
        m3 = app.step_playback_headless(frames=2048)
        assert exp2_f0 <= int(m3["position_frames"]) < exp2_f1, f"Worker cold play jumped to start: {m3}"
        # Advance past loop end -> must stay wrapped inside [exp2_f0, exp2_f1)
        for _ in range(55):
            m_w = app.step_playback_headless(frames=2048)
            assert exp2_f0 <= int(m_w["position_frames"]) < exp2_f1 + 4096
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

        # 1. Default `A–Z` sorts takes naturally; clicking `btn_outliner_sort` switches to `New↓` (`tk2` before `tk1`)!
        assert app._outliner_newest_first is False
        app.notebook.handle_event({"type": "widget_event", "id": "btn_outliner_sort", "kind": "button"})
        assert app._outliner_newest_first is True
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


def test_dag_canvas_and_outliner_natural_name_sorting(tmp_path: Path) -> None:
    app = GessoStudioApp(tmp_path / "proj_dag_sort", enable_audio=False)
    try:
        # Create phrases & voices out of alphabetical / numeric order
        p10 = str(app.run_command('phrase.create name="10 Finale" bars=2', toast=False).data["node"]["id"])
        p2 = str(app.run_command('phrase.create name="2 Verse" bars=2', toast=False).data["node"]["id"])
        p1 = str(app.run_command('phrase.create name="1 Intro" bars=2', toast=False).data["node"]["id"])
        vz = str(app.run_command('voice.create name="Zebra Synth" role=instrument engine=guide_synth', toast=False).data["node"]["id"])
        va = str(app.run_command('voice.create name="Alto Flute" role=instrument engine=guide_synth', toast=False).data["node"]["id"])

        # 1. DAG Canvas defaults to natural `name` (`Sort: A–Z`)
        assert app.lineage_sort_mode == "name"
        app.lineage_show_all = True
        assert app.run_command("view.lineage", toast=False).ok
        m_az = app.notebook.build_update_messages()
        su_az = [m for m in m_az if m.get("type") == "scene_update"][-1]
        cards_az = {c["id"]: (float(c["x"]), float(c["y"])) for c in su_az["doc"]["cards"]}
        # Reading order (sub_col x, then row y): 1 Intro < 2 Verse < 10 Finale, and Alto Flute < Zebra Synth
        assert cards_az[p1] < cards_az[p2] < cards_az[p10]
        assert cards_az[va] < cards_az[vz]

        # 2. Clicking `btn_lineage_sort` cycles `name -> kind_name -> raw -> name` and triggers relayout (`preserve_geometry=False`)
        m_kind = app.notebook.handle_event({"type": "widget_event", "id": "btn_lineage_sort", "kind": "button"})
        assert app.lineage_sort_mode == "kind_name"
        su_kind = [m for m in m_kind if m.get("type") == "scene_update"][-1]
        assert su_kind["preserve_geometry"] is False
        cards_kind = {c["id"]: (float(c["x"]), float(c["y"])) for c in su_kind["doc"]["cards"]}
        # In `kind_name`, all phrases appear before all voices, each sorted naturally A–Z
        assert cards_kind[p1] < cards_kind[p2] < cards_kind[p10] < cards_kind[va] < cards_kind[vz]

        # Subsequent normal update restores `preserve_geometry=True`
        su_after = [m for m in app.notebook.build_update_messages() if m.get("type") == "scene_update"][-1]
        assert su_after["preserve_geometry"] is True

        # Cycle through `raw` and back to `name`
        app.notebook.handle_event({"type": "widget_event", "id": "btn_lineage_sort", "kind": "button"})
        assert app.lineage_sort_mode == "raw"
        app.notebook.handle_event({"type": "widget_event", "id": "btn_lineage_sort", "kind": "button"})
        assert app.lineage_sort_mode == "name"

        # 3. Left DAG Outliner defaults to `A–Z`, sorting ALL groups naturally (including VOICES & PHRASES)
        assert app.run_command(f"view.focus {p1} open_editor=true", toast=False).ok
        assert app._outliner_newest_first is False
        hrs = _hit_region_ids(app.notebook.build_update_messages())
        assert hrs.index(f"outliner:{p1}") < hrs.index(f"outliner:{p2}") < hrs.index(f"outliner:{p10}")
        assert hrs.index(f"outliner:{va}") < hrs.index(f"outliner:{vz}")

        # Clicking `btn_outliner_sort` toggles to `New↓` (VOICES revert to creation order: Zebra before Alto)
        app.notebook.handle_event({"type": "widget_event", "id": "btn_outliner_sort", "kind": "button"})
        assert app._outliner_newest_first is True
        hrs_new = _hit_region_ids(app.notebook.build_update_messages())
        assert hrs_new.index(f"outliner:{vz}") < hrs_new.index(f"outliner:{va}")
    finally:
        app.close()


def test_dag_outliner_sort_defaults_az_and_persists_choice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prefs_path = tmp_path / "ui_prefs.json"
    monkeypatch.setenv("SUPER_STUDIO_UI_PREFS_FILE", str(prefs_path))

    app1 = GessoStudioApp(tmp_path / "proj_sort_persist", enable_audio=False)
    try:
        # Fresh launch defaults to `A–Z`
        assert app1._outliner_newest_first is False
        assert app1.run_command('phrase.create name="Motif A" bars=2', toast=False).ok
        assert app1.run_command('phrase.create name="Motif B" bars=2', toast=False).ok
        msgs = app1.notebook.build_update_messages()
        wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
        assert wmap["btn_outliner_sort"]["label"] == "A–Z"
        hrs = _hit_region_ids(msgs)
        pa = next(n.id for n in app1.controller.graph.nodes(kind="phrase") if n.name == "Motif A")
        pb = next(n.id for n in app1.controller.graph.nodes(kind="phrase") if n.name == "Motif B")
        assert hrs.index(f"outliner:{pa}") < hrs.index(f"outliner:{pb}")

        # Toggle to `New↓` -> persisted to `ui_prefs.json`
        app1.notebook.handle_event({"type": "widget_event", "id": "btn_outliner_sort", "kind": "button"})
        assert app1._outliner_newest_first is True
        assert prefs_path.is_file()
    finally:
        app1.close()

    # Reopen -> remembers `New↓`, then toggle back to `A–Z` and verify it persists too
    app2 = GessoStudioApp(tmp_path / "proj_sort_persist", enable_audio=False)
    try:
        assert app2._outliner_newest_first is True
        app2.notebook.handle_event({"type": "widget_event", "id": "btn_outliner_sort", "kind": "button"})
        assert app2._outliner_newest_first is False
    finally:
        app2.close()

    app3 = GessoStudioApp(tmp_path / "proj_sort_persist", enable_audio=False)
    try:
        assert app3._outliner_newest_first is False
    finally:
        app3.close()
