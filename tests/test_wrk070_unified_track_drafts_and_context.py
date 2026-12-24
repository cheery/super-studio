"""Headless tests for `WRK-070` / `SPEC-063`:
Unified Track Composition — Direct Draft `(phrase, voice)` Clips, Revolver Track-Context Ghosts,
Track `Timeline | Roll | Sheet` Views, Track MusicXML/PDF Export & Retiring `♬ Score` from Revolver.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from core.track_context import (
    extract_track_phrase_events,
    find_phrase_contexts_in_track,
    project_track_staves,
)
from engine.protocol import GuideSynthEngine
from ui.gesso_app import GessoStudioApp, _import_gesso


def _make_studio(project_dir: Path) -> GessoStudioApp:
    return GessoStudioApp(
        project_dir,
        engines={"guide_synth": GuideSynthEngine()},
        enable_audio=True,
        start_audio_device=False,
        auto_sync_external=False,
    )


def test_pos01_direct_draft_phrase_clips_live_audio_offline_bounce_and_freeze(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POS-01: Direct `(phrase, voice)` Draft Clips play live through Mixer FX, bounce offline, and freeze cleanly."""
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = tmp_path / "projects" / "wrk070_drafts"
    with _make_studio(proj_dir) as studio:
        # Place `phrase_piano` directly as a Draft Clip (no render yet!)
        res_add = studio.run_command(
            "track.add_clip track_song phrase_piano lane=lane_piano channel=piano beat=0 voice=voice_piano"
        )
        assert res_add.ok, res_add.error
        tr = studio.controller.graph.get("track_song")
        assert tr.payload["clips"][0]["source_node_id"] == "phrase_piano"
        assert tr.payload["clips"][0]["voice_node_id"] == "voice_piano"
        assert studio._track_draft_clip_count(tr) == 1

        # Live Track playback produces audible audio routed through `ch_piano`!
        assert studio.run_command("view.focus track_song open_editor=true").ok
        assert studio.run_command("transport.play track").ok
        assert studio.is_playing and studio.play_mode == "track"
        sr = studio.audio.sample_rate
        pcm1 = studio.audio.fill(sr)
        assert float(np.max(np.abs(pcm1))) > 1e-3

        # Live note edit on `phrase_piano` updates Track live signature & audio immediately!
        sig_before = studio._live_track_sig
        assert studio.run_command("note.add phrase_piano beat=0 dur=1 pitch=84 vel=120").ok
        assert studio._live_track_sig != sig_before
        studio.audio.seek(0)
        _ = studio.audio.fill(2400)
        studio.audio.seek(0)
        pcm2 = studio.audio.fill(sr)
        assert float(np.sqrt(np.mean((pcm2 - pcm1) ** 2))) > 1e-3

        # Offline `track.render` bounces Track cleanly even with unfrozen Draft Clips!
        res_ren = studio.run_command("track.render track_song")
        assert res_ren.ok, res_ren.error
        assert res_ren.data["node"]["payload"]["audio_sha256"]

        # `track.freeze_drafts` converts draft clip into canonical `realization` clip in 1 Undo step!
        res_frz = studio.run_command("track.freeze_drafts track_song seed=42 engine=guide_synth")
        assert res_frz.ok, res_frz.error
        assert len(res_frz.data["frozen_ids"]) == 1
        tr_after = studio.controller.graph.get("track_song")
        assert studio._track_draft_clip_count(tr_after) == 0
        cl0 = tr_after.payload["clips"][0]
        assert studio.controller.graph.get(cl0["source_node_id"]).kind == "realization"
        assert "voice_node_id" not in cl0


def test_pos02_pos03_pos04_neg01_multi_occurrence_phrase_context_track_views_export_and_revolver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POS-02/03/04 + NEG-01: Multi-occurrence Phrase Track-Context ghosts, Track `Timeline | Roll | Sheet`,
    Track MusicXML/PDF export, 5-chamber Revolver (no `revolver:score`), and fail-closed invalid args."""
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = tmp_path / "projects" / "wrk070_ctx"
    gesso = _import_gesso()

    with _make_studio(proj_dir) as studio:
        g = studio.controller.graph
        # Add two contrasting sibling phrases on different lanes at Bar 1 and Bar 9
        p_bass = g.create_node(
            "phrase",
            {
                "name": "Intro Bass",
                "length_bars": "4",
                "time_sig": "4/4",
                "notes": [{"start_beat": "0", "dur_beats": "4", "pitch": 45, "velocity": 100}],
            },
            name="Intro Bass",
        )
        p_choir = g.create_node(
            "phrase",
            {
                "name": "Chorus Pad",
                "length_bars": "4",
                "time_sig": "4/4",
                "notes": [{"start_beat": "0", "dur_beats": "4", "pitch": 76, "velocity": 95}],
            },
            name="Chorus Pad",
        )
        # Place `phrase_piano` at Bar 1 (beat 0) with `p_bass`, AND again at Bar 9 (beat 32) with `p_choir`!
        assert studio.run_command("track.add_clip track_song phrase_piano lane=lane_piano channel=piano beat=0 voice=voice_piano").ok
        assert studio.run_command(f"track.add_clip track_song {p_bass.id} lane=lane_vocal channel=lead_vocal beat=0 voice=voice_piano").ok
        assert studio.run_command("track.add_clip track_song phrase_piano lane=lane_piano channel=piano beat=32 voice=voice_piano").ok
        assert studio.run_command(f"track.add_clip track_song {p_choir.id} lane=lane_vocal channel=lead_vocal beat=32 voice=voice_piano").ok

        # POS-02: Pure `core.track_context` finds both occurrences with distinct sibling ghosts!
        ctxs = find_phrase_contexts_in_track(g, "track_song", "phrase_piano", bpm=120.0)
        assert len(ctxs) == 2
        assert ctxs[0].bar_1based == 1
        assert [s.event.phrase_id for s in ctxs[0].siblings] == [p_bass.id]
        assert ctxs[1].bar_1based == 9
        assert [s.event.phrase_id for s in ctxs[1].siblings] == [p_choir.id]

        # Focus `phrase_piano` and cycle contexts (`view.phrase_context`)
        assert studio.run_command("view.focus phrase_piano open_editor=true").ok
        cur0, idx0, cnt0 = studio._current_phrase_track_context()
        assert cur0 is not None and idx0 == 0 and cnt0 == 2 and cur0.bar_1based == 1
        assert studio.run_command("view.phrase_context next").ok
        cur1, idx1, _ = studio._current_phrase_track_context()
        assert cur1 is not None and idx1 == 1 and cur1.bar_1based == 9

        # NEG-01: Invalid commands fail closed
        assert not studio.run_command("view.track_mode bogus").ok
        assert not studio.run_command("view.phrase_context -1").ok
        assert not studio.run_command("track.add_clip track_song mix_master").ok

        # POS-03 & POS-04: Render Phrase Editor + Track Timeline / Roll / Sheet in headless Gesso!
        with gesso.HeadlessSession(studio.notebook, 1280, 760, software=True) as ui:
            msgs_pr = studio.notebook.build_update_messages()
            ui.apply(msgs_pr)
            # POS-04: Revolver bar has NO `revolver:score` (5 orthogonal chambers only!)
            hit_ids = {h["id"] for h in msgs_pr[-1]["doc"]["hit_regions"]}
            assert "revolver:score" not in hit_ids
            for k in ("phrase", "voice", "track", "mix_board"):
                assert f"revolver:{k}" in hit_ids
            # Phrase Editor Take Bar shows Revolver Track Context controls (`btn_pr_trk_ctx`, `btn_pr_play_in_trk`)
            wmap_pr = {w["id"]: w for w in msgs_pr[-1]["doc"]["widgets"]}
            assert "btn_pr_trk_ctx" in wmap_pr
            assert "btn_pr_play_in_trk" in wmap_pr
            assert "B9" in wmap_pr["btn_pr_trk_ctx"]["label"]
            # Sibling ghost notes rendered for `p_choir`!
            assert len(studio._pr_track_ctx_ghost_boxes) >= 1

            # Focus Track -> verify `tr_view_tabs` + `btn_tr_freeze_drafts`, then switch to `roll` & `sheet`!
            assert studio.run_command("view.focus track_song open_editor=true").ok
            msgs_tr = studio.notebook.build_update_messages()
            ui.apply(msgs_tr)
            wmap_tr = {w["id"]: w for w in msgs_tr[-1]["doc"]["widgets"]}
            assert "tr_view_tabs" in wmap_tr
            assert "btn_tr_freeze_drafts" in wmap_tr

            assert studio.run_command("view.track_mode roll").ok
            msgs_roll = studio.notebook.build_update_messages()
            ui.apply(msgs_roll)
            assert len(studio._tr_roll_staves_cache) == 2
            assert len(studio._tr_roll_ghost_boxes) >= 1

            # Click in Track Roll grid -> adds note straight onto the underlying phrase at relative beat!
            st0 = studio._tr_roll_staves_cache[0]
            p0_id = st0.events[0].phrase_id
            n_before = len(g.get(p0_id).payload["notes"])
            gx, gy, _gw, _gh = studio._tr_roll_grid_rect
            ui.apply(
                studio.notebook.handle_event(
                    {"type": "pointer_down", "region_id": "track_roll_grid", "button": "left", "screen": [gx + 15.0, gy + 40.0]}
                )
            )
            assert len(g.get(p0_id).payload["notes"]) == n_before + 1

            # Switch to Track Sheet mode + export MusicXML & Sheet PDF directly from `track_song`!
            assert studio.run_command("view.track_mode sheet").ok
            msgs_sh = studio.notebook.build_update_messages()
            ui.apply(msgs_sh)
            wmap_sh = {w["id"]: w for w in msgs_sh[-1]["doc"]["widgets"]}
            assert "btn_tr_export_mxml" in wmap_sh
            assert "btn_tr_export_pdf" in wmap_sh

            mxml_p = tmp_path / "track_song.musicxml"
            pdf_p = tmp_path / "track_song.pdf"
            r_xml = studio.run_command(f'export.musicxml track_song path="{mxml_p}"')
            r_pdf = studio.run_command(f'export.pdf track_song path="{pdf_p}"')
            assert r_xml.ok, r_xml.error
            assert r_pdf.ok, r_pdf.error
            assert mxml_p.is_file() and "<score-partwise" in mxml_p.read_text(encoding="utf-8")
            assert pdf_p.is_file() and pdf_p.read_bytes().startswith(b"%PDF-1.4")


def test_new_projects_and_sketches_never_produce_score_nodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Brand-new starter projects, `project.new`, `project.sketch`, and default multi-track MIDI imports
    must never create legacy `score` nodes in `studio.json`."""
    import json

    from core.interchange import MidiTrackData, write_midi_file

    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    init_dir = tmp_path / "projects" / "fresh_init"
    with _make_studio(init_dir) as studio:
        # 1. Freshly initialized project on disk has zero `score` nodes
        raw_init = json.loads((init_dir / "studio.json").read_text(encoding="utf-8"))
        assert [n for n in raw_init["nodes"] if n.get("kind") == "score"] == []
        assert list(studio.controller.graph.nodes(kind="score")) == []

        # 2. `project.new` produces zero `score` nodes on disk
        r_new = studio.run_command('project.new song_zero_score bpm=118 key="D minor"')
        assert r_new.ok, r_new.error
        raw_new = json.loads((studio.controller.project_dir / "studio.json").read_text(encoding="utf-8"))
        assert [n for n in raw_new["nodes"] if n.get("kind") == "score"] == []
        assert list(studio.controller.graph.nodes(kind="score")) == []

        # 3. `project.sketch` produces zero `score` nodes on disk
        r_sk = studio.run_command('project.sketch bpm=104 key="Eb major"')
        assert r_sk.ok, r_sk.error
        raw_sk = json.loads((studio.controller.project_dir / "studio.json").read_text(encoding="utf-8"))
        assert [n for n in raw_sk["nodes"] if n.get("kind") == "score"] == []
        assert list(studio.controller.graph.nodes(kind="score")) == []

        # 4. Multi-track MIDI import produces a Track with direct Draft clips & zero `score` nodes
        mid_path = tmp_path / "duet.mid"
        write_midi_file(
            mid_path,
            [
                MidiTrackData(name="Melody", notes=({"start_beat": "0", "dur_beats": "2", "pitch": 67, "velocity": 96},)),
                MidiTrackData(name="Bass", notes=({"start_beat": "0", "dur_beats": "4", "pitch": 48, "velocity": 92},)),
            ],
            bpm=104.0,
        )
        r_mid = studio.run_command(f'import.midi "{mid_path}"')
        assert r_mid.ok, r_mid.error
        assert list(studio.controller.graph.nodes(kind="score")) == []
        tr_id = r_mid.data.get("track_id")
        assert tr_id and studio.controller.graph.get(tr_id).kind == "track"
        raw_after_mid = json.loads((studio.controller.project_dir / "studio.json").read_text(encoding="utf-8"))
        assert [n for n in raw_after_mid["nodes"] if n.get("kind") == "score"] == []


def test_chambered_voice_direct_render_or_pick_existing_take_on_track(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Clicking `◉`/`✦` (`outliner_render_add:` / `track.add_clip ... render=true`) uses the chambered Voice:
    renders a new take when `(phrase, voice)` is not yet in Takes, and picks the existing take when it already is."""
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = tmp_path / "projects" / "wrk070_render_or_pick"
    gesso = _import_gesso()

    with _make_studio(proj_dir) as studio:
        g = studio.controller.graph
        # Use fast guide_synth on two voices so sync render runs offline in milliseconds
        v1 = g.get("voice_piano")
        p1 = v1.payload_copy()
        p1["engine_id"] = "guide_synth"
        g.update_node(v1.id, p1)

        v2 = g.create_node(
            "voice",
            {
                "name": "Warm Strings",
                "role": "instrument",
                "caption": "warm chamber strings",
                "engine_id": "guide_synth",
                "model_ref": "guide_synth",
                "default_params": {},
            },
            name="Warm Strings",
            label="Warm Strings",
        )

        # 1. No take exists yet for (phrase_piano, voice_piano) -> renders a brand-new take and places it!
        assert len(g.nodes(kind="realization")) == 0
        r1 = studio.run_command("track.add_clip track_song phrase_piano lane=lane_piano beat=0 voice=voice_piano render=true")
        assert r1.ok, r1.error
        assert r1.data["reused"] is False
        take_v1_id = r1.data["take_id"]
        assert g.get(take_v1_id).kind == "realization"
        assert len(g.nodes(kind="realization")) == 1
        clips1 = g.get("track_song").payload["clips"]
        assert clips1[-1]["source_node_id"] == take_v1_id
        assert "voice_node_id" not in clips1[-1]

        # 2. Take ALREADY exists for (phrase_piano, voice_piano) -> picks it from Takes with ZERO new render!
        r2 = studio.run_command("track.add_clip track_song phrase_piano lane=lane_piano beat=16 voice=voice_piano render=true")
        assert r2.ok, r2.error
        assert r2.data["reused"] is True
        assert r2.data["take_id"] == take_v1_id
        assert len(g.nodes(kind="realization")) == 1

        # 3. Switch voice to `v2` (no take yet for phrase_piano + v2) -> renders a new take!
        r3 = studio.run_command(f"track.add_clip track_song phrase_piano lane=lane_piano beat=32 voice={v2.id} render=true")
        assert r3.ok, r3.error
        assert r3.data["reused"] is False
        assert r3.data["take_id"] != take_v1_id
        assert len(g.nodes(kind="realization")) == 2

        # 4. Verify UI Outliner exposes both `outliner_render_add:` & `outliner_add:` and context menu reflects existing vs new!
        assert studio.run_command("view.focus track_song open_editor=true").ok
        studio.selection_by_kind["voice"] = v1.id
        with gesso.HeadlessSession(studio.notebook, 1280, 760, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            hits = {h["id"] for h in msgs[-1]["doc"]["hit_regions"]}
            assert "outliner_render_add:phrase_piano" in hits
            assert "outliner_add:phrase_piano" in hits
            assert f"outliner_chamber:{v2.id}" in hits

            # Clicking `◈` on a Voice row switches the chambered Voice right in place WITHOUT leaving Track Editor!
            ui.apply(studio.notebook.handle_event({"type": "pointer_down", "region_id": f"outliner_chamber:{v2.id}", "button": "left", "screen": [180.0, 320.0]}))
            assert studio._active_voice().id == v2.id
            assert studio.focal_node_id == "track_song"
            studio._set_voice(v1.id)

            studio.open_context_menu("phrase_piano", 120.0, 200.0)
            labels_v1 = [it[0] for it in studio._context_menu["items"]]
            assert any("Place Take" in lb for lb in labels_v1)
            studio.close_context_menu()

            # For `phrase_vocal` + `voice_piano` (no take yet), context menu offers `✦ Render (...) → Track`
            studio.open_context_menu("phrase_vocal", 120.0, 220.0)
            labels_new = [it[0] for it in studio._context_menu["items"]]
            assert any("Render (" in lb and "→ Track" in lb for lb in labels_new)
            studio.close_context_menu()


def test_bug073_track_staves_follow_track_lane_order_not_alphabetical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BUG-073: `project_track_staves()` must follow the Track's top-to-bottom lane order
    (`Piano` -> `Cello` -> `Choir`), NOT alphabetical channel order (`cello` -> `choir` -> `piano`)."""
    from core.track_context import project_track_staves

    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = tmp_path / "projects" / "bug073_lane_order"
    with _make_studio(proj_dir) as studio:
        g = studio.controller.graph
        # Track lanes in order: Piano (`piano`), Cello (`cello`), Choir (`choir`) — reverse of alphabetical!
        assert studio.run_command("track.add_lane track_song label=Cello channel=cello").ok
        assert studio.run_command("track.add_lane track_song label=Choir channel=choir").ok
        lanes = g.get("track_song").payload["lanes"]
        l_piano = next(ln["lane_id"] for ln in lanes if ln["default_channel"] == "piano")
        l_cello = next(ln["lane_id"] for ln in lanes if ln["default_channel"] == "cello")
        l_choir = next(ln["lane_id"] for ln in lanes if ln["default_channel"] == "choir")
        # Move Cello & Choir right after Piano (before Lead Vocal/Automation)
        assert studio.run_command(f"track.move_lane track_song lane_id={l_cello} index=1").ok
        assert studio.run_command(f"track.move_lane track_song lane_id={l_choir} index=2").ok

        assert studio.run_command(f"track.add_clip track_song phrase_piano lane={l_piano} channel=piano beat=0 voice=voice_piano").ok
        assert studio.run_command(f"track.add_clip track_song phrase_vocal lane={l_cello} channel=cello beat=0 voice=voice_piano").ok
        assert studio.run_command(f"track.add_clip track_song phrase_piano lane={l_choir} channel=choir beat=0 voice=voice_piano").ok

        staves = project_track_staves(g, "track_song", bpm=120.0)
        assert [s.channel for s in staves] == ["piano", "cello", "choir"]

        # Reordering Track lanes updates stave order immediately!
        assert studio.run_command(f"track.move_lane track_song lane_id={l_choir} index=0").ok
        staves2 = project_track_staves(g, "track_song", bpm=120.0)
        assert [s.channel for s in staves2] == ["choir", "piano", "cello"]


def test_auto_infer_curve_duration_beats_and_studio_info_inspector(tmp_path: Path) -> None:
    """Omitting `duration_beats` on `track.automations[]` infers the full curve span (never silently truncating
    a 144-beat curve to 4 beats), and `tools/studio_info.py` emits both catalog & vertical harmony views."""
    from core import ProvenanceGraph
    from tools.studio_info import format_catalog, format_project_report
    from ui.server import build_starter_graph

    g: ProvenanceGraph = build_starter_graph()
    cv = g.create_node(
        "curve",
        {
            "target_param": "bpm",
            "unit": "bpm",
            "points": [{"beat": "0", "value": "58"}, {"beat": "144", "value": "44"}],
        },
        name="Long Ritardando",
    )
    tr = g.get("track_song")
    tp = tr.payload_copy()
    tp["clips"] = [{"clip_id": "c1", "lane_id": "lane_piano", "source_node_id": "phrase_piano", "start_beat": "0", "channel": "piano", "voice_node_id": "voice_piano"}]
    tp["automations"] = [{"auto_id": "a1", "lane_id": "lane_auto", "curve_node_id": cv.id, "start_beat": "0", "channel": "master", "param": "bpm"}]
    updated = g.update_node("track_song", tp)
    assert updated.payload["automations"][0]["duration_beats"] == "144"

    pdir = tmp_path / "insp_proj"
    pdir.mkdir()
    g.save_json(pdir / "studio.json")

    cat = format_catalog()
    assert "Valid fx_chain module types" in cat
    assert "gestate_choir_v1" in cat
    assert "WASM FX Cartridges" in cat

    rep = format_project_report(pdir)
    assert "VERTICAL HARMONY TABLE" in rep
    assert "auto a1: master.bpm @b0+144b" in rep
    assert "B01" in rep
