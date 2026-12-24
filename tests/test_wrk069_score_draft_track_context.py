"""Headless Gesso + Live Audio tests for `WRK-069` / `SPEC-062`:
Live Multi-Lane Score Draft Injection Into Track Playback (`transport.play score_ctx` & `view.draft_inject`).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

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


def test_pos01_pos03_neg01_neg02_score_draft_substitute_preroll_live_edit_and_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = tmp_path / "projects" / "wrk069_ctx"
    gesso = _import_gesso()

    with _make_studio(proj_dir) as studio:
        # 1. Place an initial rendered take on track_song at Bar 1..4 (beats 0..16)
        r_intro = studio.run_command("render.run phrase_piano voice_piano seed=42 engine=guide_synth")
        assert r_intro.ok, r_intro.error
        intro_take = r_intro.data["node"]["id"]
        assert studio.run_command(f"track.add_clip track_song {intro_take} lane=lane_piano channel=piano beat=0").ok

        # 2. Create a 2-stave Score (`phrase_b` + `voice_piano`), derive Score Track, and place it at Bar 5 (beat 16)
        p_b = studio.controller.graph.create_node(
            "phrase",
            {
                "name": "B Section Melody",
                "length_bars": "4",
                "time_sig": "4/4",
                "notes": [
                    {"start_beat": "0", "dur_beats": "2", "pitch": 64, "velocity": 100},
                    {"start_beat": "2", "dur_beats": "2", "pitch": 67, "velocity": 100},
                ],
            },
            name="B Section Melody",
        )
        sc = studio.controller.graph.create_node(
            "score",
            {
                "name": "B Section Score",
                "time_sig": "4/4",
                "length_bars": "4",
                "staves": [
                    {"staff_id": "s1", "phrase_id": p_b.id, "voice_id": "voice_piano", "channel": "piano"},
                ],
            },
            name="B Section Score",
        )
        res_st = studio.run_command(f"score.to_track {sc.id} seed=42 engine=guide_synth")
        assert res_st.ok, res_st.error
        st_tid = res_st.data["track"]["id"]
        assert studio.run_command(f"track.add_clip track_song {st_tid} lane=lane_piano beat=16").ok

        # Focus the Score
        assert studio.run_command(f"view.focus {sc.id} open_editor=true").ok

        # NEG-01: Invalid `view.draft_inject` arguments fail closed without mutating state
        assert not studio.run_command("view.draft_inject bogus").ok
        assert not studio.run_command("view.draft_inject bar=0").ok
        assert not studio.run_command("view.draft_inject bar=-3").ok
        assert not studio.run_command("view.draft_inject preroll=99").ok
        assert studio.sc_draft_inject_enabled is False
        assert studio._sc_draft_bar_override is None
        assert studio._sc_draft_preroll_bars == 2

        # POS-01: Resolve auto-anchor plan -> substitute `st_tid` at beat 16 (Bar 5)
        plan = studio._resolve_score_draft_plan()
        assert plan is not None
        assert plan["mode"] == "substitute"
        assert plan["primary_beat"] == pytest.approx(16.0)
        assert plan["primary_bar"] == 5
        assert st_tid in plan["exclude_track_ids"]

        # Play Score in Track Context (`transport.play score_ctx`) -> seeks to 2-bar pre-roll (beat 8 = Bar 3)!
        assert studio.run_command("transport.play score_ctx").ok
        assert studio.is_playing and studio.play_mode == "track"
        assert studio.sc_draft_inject_enabled is True
        sr = studio.audio.sample_rate
        bpm = float(studio._get_bpm())
        sec_per_beat = 60.0 / bpm

        pcm_pre = studio.audio.fill(sr)
        start_beat_actual = ((studio.audio.position - sr) / float(sr)) / sec_per_beat
        assert start_beat_actual == pytest.approx(8.0, abs=0.15)
        assert float(np.max(np.abs(pcm_pre))) > 1e-3  # real intro audio plays during pre-roll!

        # Sample beat 16 (Bar 5) -> live draft audio plays!
        f16 = int(round(16.0 * sec_per_beat * sr))
        studio.audio.seek(f16)
        pcm_before = studio.audio.fill(sr)
        assert float(np.max(np.abs(pcm_before))) > 1e-3

        # Edit note in `p_b` WITHOUT re-running `score.to_track` -> live track audio updates immediately!
        sig_before = studio._live_track_sig
        assert studio.run_command(f"note.add {p_b.id} beat=0 dur=1 pitch=84 vel=120").ok
        assert studio._live_track_sig != sig_before
        studio.audio.seek(f16)
        _ = studio.audio.fill(2400)
        studio.audio.seek(f16)
        pcm_after = studio.audio.fill(sr)
        assert float(np.sqrt(np.mean((pcm_after - pcm_before) ** 2))) > 1e-3

        # POS-03: Synced Score playhead + PRE-ROLL badge + compact 1219x686 UI widgets (zero overlap!)
        with gesso.HeadlessSession(studio.notebook, 1219, 686, software=True) as ui:
            assert studio.run_command("view.score_mode roll").ok
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            for wid in ("btn_sc_ghosts", "btn_play_score_in_track", "btn_play_score", "btn_score_to_track"):
                assert wid in wmap
            row_rects = [wmap[k]["rect"] for k in ("btn_sc_ghosts", "btn_play_score_in_track", "btn_play_score", "btn_score_to_track")]
            for i in range(len(row_rects) - 1):
                assert row_rects[i][0] + row_rects[i][2] <= row_rects[i + 1][0]

            # During pre-roll (beat 12 < 16): PRE-ROLL badge renders and NO out-of-bounds playhead sweeps Score!
            ov_pre = studio._build_transport_overlay({"position_sec": 12.0 * sec_per_beat, "master_peak": 0.3})
            texts_pre = [c.get("text", "") for c in ov_pre.commands if c.get("type") == "text"]
            assert any("PRE-ROLL" in t for t in texts_pre)

            # During active score (beat 18 -> local beat 2): cyan playhead sweeps Score canvas!
            ov_in = studio._build_transport_overlay({"position_sec": 18.0 * sec_per_beat, "master_peak": 0.3})
            sc_y0, sc_y1 = studio._sc_rect[1], studio._sc_rect[1] + studio._sc_rect[3]
            sc_heads = [
                c for c in ov_in.commands
                if c.get("type") == "rounded_rect"
                and float(c.get("w", 0.0)) == pytest.approx(3.0, abs=0.5)
                and sc_y0 <= float(c.get("y", 0.0)) <= sc_y1
            ]
            assert len(sc_heads) == 1

            # Zen Mode exposes `btn_zen_draft` toggle!
            assert studio.run_command("view.zen on").ok
            msgs_z = studio.notebook.build_update_messages()
            ui.apply(msgs_z)
            wmap_z = {w["id"]: w for w in msgs_z[-1]["doc"]["widgets"]}
            assert "btn_zen_draft" in wmap_z
            assert "Draft" in wmap_z["btn_zen_draft"]["label"]

            # NEG-02: Toggling draft_inject OFF restores standard Track playback with ZERO Score playhead (`BUG-057`)
            assert studio.run_command("view.draft_inject off").ok
            assert studio.sc_draft_inject_enabled is False
            assert studio._active_score_draft_plan() is None
            ov_off = studio._build_transport_overlay({"position_sec": 18.0 * sec_per_beat, "master_peak": 0.3})
            sc_heads_off = [
                c for c in ov_off.commands
                if c.get("type") == "rounded_rect"
                and float(c.get("w", 0.0)) == pytest.approx(3.0, abs=0.5)
                and sc_y0 <= float(c.get("y", 0.0)) <= sc_y1
            ]
            assert sc_heads_off == []


def test_pos02_unplaced_score_additive_injection_over_existing_track(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POS-02: An unplaced Score (no `score.to_track`) injects additively at a chosen bar without muting existing clips."""
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = tmp_path / "projects" / "wrk069_add"
    with _make_studio(proj_dir) as studio:
        # Existing Track clip at beat 0 on ch_piano
        r1 = studio.run_command("render.run phrase_piano voice_piano seed=1 engine=guide_synth")
        assert r1.ok, r1.error
        assert studio.run_command(f"track.add_clip track_song {r1.data['node']['id']} lane=lane_piano channel=piano beat=0").ok

        # Brand-new unplaced Score with a high counter-melody on `lead_vocal` channel
        p_hi = studio.controller.graph.create_node(
            "phrase",
            {
                "name": "Counter Melody",
                "length_bars": "2",
                "time_sig": "4/4",
                "notes": [{"start_beat": "0", "dur_beats": "2", "pitch": 88, "velocity": 115}],
            },
            name="Counter Melody",
        )
        sc = studio.controller.graph.create_node(
            "score",
            {
                "name": "Unplaced Counter Score",
                "time_sig": "4/4",
                "length_bars": "2",
                "staves": [{"staff_id": "s1", "phrase_id": p_hi.id, "voice_id": "voice_piano", "channel": "lead_vocal"}],
            },
            name="Unplaced Counter Score",
        )
        assert studio.run_command(f"view.focus {sc.id} open_editor=true").ok

        # Play without draft inject -> baseline Track audio
        assert studio.run_command("view.draft_inject off").ok
        assert studio.run_command("transport.play track").ok
        sr = studio.audio.sample_rate
        studio.audio.seek(0)
        base_pcm = studio.audio.fill(sr)
        assert float(np.max(np.abs(base_pcm))) > 1e-3

        # Enable additive injection at Bar 1 -> mode="inject", exclude_track_ids empty, combined audio differs from base!
        res_on = studio.run_command("view.draft_inject on bar=1 preroll=0")
        assert res_on.ok, res_on.error
        plan = studio._active_score_draft_plan()
        assert plan is not None
        assert plan["mode"] == "inject"
        assert plan["primary_bar"] == 1
        assert plan["exclude_track_ids"] == frozenset()

        studio.audio.seek(0)
        _ = studio.audio.fill(2400)
        studio.audio.seek(0)
        mixed_pcm = studio.audio.fill(sr)
        assert float(np.sqrt(np.mean((mixed_pcm - base_pcm) ** 2))) > 1e-3
