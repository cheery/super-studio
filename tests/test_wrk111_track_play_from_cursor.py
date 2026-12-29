"""Tests for WRK-111: Track Playback from Cursor (`_tr_cursor_beat`) & `Home` Return-to-Start."""
from __future__ import annotations

from pathlib import Path

from ui.gesso_app import GessoStudioApp, _import_gesso


def test_wrk111_track_play_starts_from_cursor_respects_loop_and_home(tmp_path: Path) -> None:
    """Track Play/Space starts at `_tr_cursor_beat`, honors Loop bounds, preserves cursor on Stop, and `Home` returns to Bar 1."""
    gesso = _import_gesso()
    with GessoStudioApp(
        tmp_path / "proj_cursor",
        clean_starter=False,
        enable_audio=True,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        # Render a 4-bar guide clip (16 beats @ 120 BPM = 8.0 s) and place it twice so track spans 32 beats (16 s)
        phr = studio._active_phrase()
        assert phr is not None
        voices = studio._voices()
        assert voices
        r = studio.controller.command_render({"phrase_id": phr.id, "voice_id": voices[0].id, "engine_id": "guide_synth", "seed": 1})
        rid = str((r.get("realization") or r.get("node") or {}).get("id") or "")
        assert rid

        tr = studio.controller.graph.get("track_song")
        pl = tr.payload_copy()
        lane_id = pl["lanes"][0]["lane_id"]
        pl["length_bars"] = "8"
        pl["clips"] = [
            {"clip_id": "c1", "source_node_id": rid, "realization_id": rid, "lane_id": lane_id, "channel": "piano", "start_beat": "0", "gain_db": "0", "trim_start_sec": "0", "label": "A"},
            {"clip_id": "c2", "source_node_id": rid, "realization_id": rid, "lane_id": lane_id, "channel": "piano", "start_beat": "16", "gain_db": "0", "trim_start_sec": "0", "label": "B"},
        ]
        studio.controller.update_node(tr.id, {"payload": pl})
        studio.run_command(f"view.focus {tr.id} open_editor=true", toast=False)

        sr = studio.audio.sample_rate
        # 1. Place cursor at beat 16.0 (Bar 5 = 8.0 s @ 120 BPM) and press Play -> starts at ~8.0 s!
        studio._set_track_cursor_beat(16.0)
        studio.toggle_playback(mode="track")
        assert studio.is_playing
        m1 = studio.step_playback_headless(frames=2400)  # +0.05 s
        assert 7.95 <= m1["position_sec"] <= 8.20, f"Expected start near 8.0s (beat 16), got {m1}"

        # 2. Stop preserves `_tr_cursor_beat` at 16.0 -> warm fast-path replay starts at ~8.0 s again!
        studio.toggle_playback(mode="track", force_stop_any=True)
        assert not studio.is_playing
        assert studio._tr_cursor_beat == 16.0

        studio.toggle_playback(mode="track")
        m2 = studio.step_playback_headless(frames=2400)
        assert 7.95 <= m2["position_sec"] <= 8.20, f"Expected warm replay near 8.0s, got {m2}"
        studio.stop_playback()

        # 3. With Track Loop ON [8..20] (4.0s..10.0s):
        #    - cursor INSIDE loop (16.0 -> 8.0s) plays from cursor!
        studio._tr_loop_range = (8.0, 20.0)
        studio._tr_loop_enabled = True
        studio._set_track_cursor_beat(16.0)
        studio.toggle_playback(mode="track")
        m3 = studio.step_playback_headless(frames=2400)
        assert 7.95 <= m3["position_sec"] <= 8.20, f"Expected loop-interior cursor start near 8.0s, got {m3}"
        studio.stop_playback()

        #    - cursor OUTSIDE loop (24.0 -> 12.0s) starts cleanly at loop start (beat 8 -> 4.0s)!
        studio._set_track_cursor_beat(24.0)
        studio.toggle_playback(mode="track")
        m4 = studio.step_playback_headless(frames=2400)
        assert 3.95 <= m4["position_sec"] <= 4.20, f"Expected loop start near 4.0s, got {m4}"
        studio.stop_playback()
        studio._tr_loop_enabled = False

        # 4. Cursor PAST end of audio (e.g. beat 100) wraps safely back to 0.0 s!
        studio._set_track_cursor_beat(100.0)
        studio.toggle_playback(mode="track")
        m5 = studio.step_playback_headless(frames=2400)
        assert 0.0 <= m5["position_sec"] <= 0.20, f"Expected wrap to 0.0s when cursor past end, got {m5}"
        studio.stop_playback()

        # 5. `Home` key resets cursor to 0.0 and seeks to 0 while playing
        studio._set_track_cursor_beat(16.0)
        studio.tr_left_beat = 12.0
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            studio._render_studio(studio.notebook.ctx)
            ui.apply(studio.notebook.build_update_messages())
            studio.toggle_playback(mode="track")
            studio.step_playback_headless(frames=2400)
            ui.key("Home")
            ui.apply(studio.notebook.build_update_messages())
            assert studio._tr_cursor_beat == 0.0
            assert studio.tr_left_beat == 0.0
            m6 = studio.step_playback_headless(frames=2400)
            assert 0.0 <= m6["position_sec"] <= 0.20, f"Expected Home seek to 0.0s, got {m6}"
            studio.stop_playback()
        assert sr > 0
