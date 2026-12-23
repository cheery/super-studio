"""Headless Gesso + Live Audio tests for `WRK-053` / `SPEC-046`:
Focus / Zen Mode with Pinned Background Track/Loop Transport & `↻ Resync` Bar.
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


def test_pos01_pos02_pos03_neg01_zen_mode_pinned_transport_scrub_and_resync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = tmp_path / "projects" / "zen_test"
    gesso = _import_gesso()

    with _make_studio(proj_dir) as studio:
        # Render phrase_piano via guide_synth and place it on track_song
        r1 = studio.run_command("render.run phrase_piano voice_piano seed=42 engine=guide_synth")
        assert r1.ok, r1.error
        take_id = r1.data["node"]["id"]
        assert studio.run_command(f"track.add_clip track_song {take_id} lane=lane_piano channel=piano beat=0").ok
        assert studio.run_command("view.loop 0 8").ok
        assert studio.run_command("view.focus phrase_piano open_editor=true").ok

        # NEG-01: Invalid `view.zen` & non-track `view.pin_track` fail closed
        assert not studio.run_command("view.zen bogus").ok
        assert not studio.run_command("view.pin_track phrase_piano").ok
        assert studio.zen_mode is False

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            assert studio.show_outliner is True
            msgs_normal = studio.notebook.build_update_messages()
            ui.apply(msgs_normal)
            normal_pr_w = studio._pr_rect[2]
            wmap_n = {w["id"]: w for w in msgs_normal[-1]["doc"]["widgets"]}
            assert "btn_toggle_zen" in wmap_n

            # POS-01: Press `Tab` -> enters Zen mode, hides Outliner, expands Piano Roll width, shows Zen mini-transport
            ui.apply(studio.notebook.handle_event({"type": "key", "key": "Tab", "modifiers": {}}))
            assert studio.zen_mode is True
            assert studio.show_outliner is False
            msgs_zen = studio.notebook.build_update_messages()
            ui.apply(msgs_zen)
            assert studio._pr_rect[2] > normal_pr_w + 100.0
            wmap_z = {w["id"]: w for w in msgs_zen[-1]["doc"]["widgets"]}
            for expected_id in ("btn_zen_play", "zen_pin_track_sel", "btn_zen_loop", "btn_zen_resync", "btn_zen_exit_bar"):
                assert expected_id in wmap_z, f"Missing Zen transport widget: {expected_id}"
            assert "cmd_bar" not in wmap_z

            # POS-02: Start pinned Track playback while staying on Phrase Editor!
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_zen_play", "kind": "button"}))
            assert studio.is_playing is True
            assert studio.play_mode == "track"
            assert studio.focal_node_id == "phrase_piano"
            assert studio.audio is not None
            audio_chunk = studio.audio.fill(2048)
            assert float(np.max(np.abs(audio_chunk))) > 1e-3

            # BUG-057: While `play_mode == "track"` in Zen Mode on a Phrase, NO ghost playhead
            # may sweep across the Piano Roll — only the bottom Zen scrubber shows the playhead!
            ov_tr = studio._build_transport_overlay({"position_sec": 1.0, "master_peak": 0.4})
            pr_y0, pr_y1 = studio._pr_rect[1], studio._pr_rect[1] + studio._pr_rect[3]
            ghost_pr_heads = [
                c for c in ov_tr.commands
                if c.get("type") == "rounded_rect"
                and float(c.get("w", 0.0)) == pytest.approx(3.0, abs=0.5)
                and pr_y0 <= float(c.get("y", 0.0)) <= pr_y1
            ]
            assert ghost_pr_heads == [], f"Unexpected ghost playhead on Phrase editor during track playback: {ghost_pr_heads}"
            zen_heads = [
                c for c in ov_tr.commands
                if c.get("type") == "rounded_rect"
                and float(c.get("w", 0.0)) == pytest.approx(3.0, abs=0.5)
                and float(c.get("y", 0.0)) >= studio._zen_scrub_rect[1]
            ]
            assert len(zen_heads) == 1

            # Scrub playhead by clicking at 15% along `zen_scrubber` (beat 4.8, inside the [0..8] loop)
            zx, zy, zw, zh = studio._zen_scrub_rect
            assert zw > 100.0
            seek_x = zx + zw * 0.15
            ui.apply(
                studio.notebook.handle_event(
                    {"type": "pointer_down", "region_id": "zen_scrubber", "button": "left", "screen": [seek_x, zy + zh * 0.5]}
                )
            )
            ui.apply(studio.notebook.handle_event({"type": "pointer_up", "button": "left", "screen": [seek_x, zy + zh * 0.5]}))
            studio.audio.fill(512)
            assert studio.audio.position > studio.audio.sample_rate * 1.5

            # POS-03: Edit phrase_piano while backing Track plays -> take becomes STALE -> `↻ Resync (1)` badge appears!
            p_node = studio.controller.graph.get("phrase_piano")
            notes = list(p_node.payload["notes"])
            notes.append({"start_beat": "15", "dur_beats": "1", "pitch": 72, "velocity": 100})
            studio.controller.update_node("phrase_piano", {"payload": {**p_node.payload, "notes": notes}})
            assert studio.controller.graph.is_stale(take_id)
            assert take_id in studio._pinned_track_stale_take_ids()

            msgs_stale = studio.notebook.build_update_messages()
            ui.apply(msgs_stale)
            wmap_s = {w["id"]: w for w in msgs_stale[-1]["doc"]["widgets"]}
            assert "(1)" in wmap_s["btn_zen_resync"]["label"]

            # Render crisp GPU PNG of Zen Mode with amber `↻ Resync (1)` + Loop bracket for visual verification!
            Path("/tmp/wrk053_zen_mode_phrase.png").write_bytes(ui.render_png())

            # Click `↻ Resync (1)` -> recomputes stale take in place & hot-swaps backing audio while staying playing!
            pos_before_resync = studio.audio.position
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_zen_resync", "kind": "button"}))
            assert not studio.controller.graph.is_stale(take_id)
            assert studio._pinned_track_stale_take_ids() == []
            assert studio.is_playing is True
            assert studio.play_mode == "track"
            # Playback stays active & position preserved cleanly across hot-swap
            assert abs(studio.audio.position - pos_before_resync) < studio.audio.sample_rate * 0.5

            # Exit Zen mode via `Tab` -> restores Outliner cleanly without stopping playback!
            ui.apply(studio.notebook.handle_event({"type": "key", "key": "Tab", "modifiers": {}}))
            assert studio.zen_mode is False
            assert studio.show_outliner is True
            assert studio.is_playing is True
