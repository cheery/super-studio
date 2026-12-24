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


def test_bug070_bug071_zen_mode_track_play_live_recompute_fx_cache_and_render_pill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for `BUG-070` (`NameError: beat` in `_build_render_overlay` + `ValueError` ndarray truthiness
    in `_live_fx_cache` channel/send hits) and `BUG-071` (`live_render` pill overlapping Topbar Proj/Export)."""
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = tmp_path / "projects" / "zen_bug070"
    gesso = _import_gesso()

    def _overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
        return not (a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0] or a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1])

    with _make_studio(proj_dir) as studio:
        # Place a guide_synth take on track_song with active channel FX + send FX so `_live_fx_cache` populates both!
        r1 = studio.run_command("render.run phrase_piano voice_piano seed=42 engine=guide_synth")
        assert r1.ok, r1.error
        take_id = r1.data["node"]["id"]
        assert studio.run_command(f"track.add_clip track_song {take_id} lane=lane_piano channel=piano beat=0").ok
        ch_piano_n = studio.controller.graph.get("ch_piano")
        fx_id = str(ch_piano_n.payload["fx_chain_node_id"])
        assert studio.run_command(f"fx.add_module {fx_id} type=eq3").ok
        sends = list(ch_piano_n.payload.get("sends") or ())
        if sends:
            sid = str(sends[0].get("send_id") or "")
            assert studio.run_command(f"mixer.set_send ch_piano send_id={sid} level=0.35").ok
        else:
            assert studio.run_command("mixer.add_send ch_piano ch_room level=0.35").ok
        assert studio.run_command("view.focus phrase_piano open_editor=true").ok

        with gesso.HeadlessSession(studio.notebook, 1219, 686, software=True) as ui:
            assert studio.run_command("view.zen on").ok
            msgs_z = studio.notebook.build_update_messages()
            ui.apply(msgs_z)

            # Start track playback in Zen Mode (cold FX cache populate)
            assert studio.run_command("transport.play track").ok
            assert studio.is_playing and studio.play_mode == "track"
            assert len(studio._live_fx_cache) >= 2  # both channel FX + send FX cached as np.ndarray!

            # BUG-070 (part 2): Second track sync hitting warm `_live_fx_cache` (channel + send) must NOT raise ValueError!
            studio._live_track_sig = None
            assert studio._sync_audio_for_track(preserve_position=True) is True
            chunk = studio.audio.fill(1024)
            assert float(np.max(np.abs(chunk))) > 1e-4

            # BUG-070 (part 1): Real background render while Zen Mode + `play_mode == "track"` must NOT raise NameError `beat`!
            p_node = studio.controller.graph.get("phrase_piano")
            notes = list(p_node.payload["notes"])
            notes.append({"start_beat": "14", "dur_beats": "1", "pitch": 74, "velocity": 96})
            studio.controller.update_node("phrase_piano", {"payload": {**p_node.payload, "notes": notes}})
            assert studio.controller.graph.is_stale(take_id)

            studio._hook_enqueue_nodes([take_id])
            ov_busy = studio._build_render_overlay()
            assert ov_busy.commands
            ui.apply(studio.notebook.build_update_messages())
            assert studio.wait_for_render_queue(timeout=15.0)
            assert studio._last_render_error is None
            assert not studio.controller.graph.is_stale(take_id)

            # BUG-071: Render pill at `1219x686` must NEVER overlap Topbar `Proj`/`Export`/`Notes`/`?`/`Undo`/`Redo` or bar buttons!
            studio.render_busy = True
            studio._render_job_desc = "Hushed Choir"
            topbar_ids = (
                "btn_rec_video",
                "btn_open_projects",
                "btn_open_export",
                "btn_toggle_song_info",
                "btn_toggle_help",
                "btn_undo",
                "btn_redo",
                "btn_toggle_zen",
                "btn_lab_play_board",
            )
            for view_cmd in ("view.zen on", "view.zen off", "view.lineage", "view.lab"):
                assert studio.run_command(view_cmd).ok
                msgs_v = studio.notebook.build_update_messages()
                ui.apply(msgs_v)
                ov_v = studio._build_render_overlay()
                rects = [c for c in ov_v.commands if c.get("type") == "rounded_rect"]
                assert rects
                pr = (float(rects[0]["x"]), float(rects[0]["y"]), float(rects[0]["w"]), float(rects[0]["h"]))
                assert pr[0] >= 890.0
                assert pr[1] >= 53.0
                wmap_v = {w["id"]: w for w in msgs_v[-1]["doc"]["widgets"]}
                for bid in topbar_ids:
                    if bid in wmap_v:
                        br = tuple(float(v) for v in wmap_v[bid]["rect"])
                        assert not _overlaps(pr, br), f"Render pill {pr} overlaps {bid} {br} in {view_cmd}"
            studio.render_busy = False
