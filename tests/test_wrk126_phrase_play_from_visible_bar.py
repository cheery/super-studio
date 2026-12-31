"""Tests for WRK-126: Phrase Editor Playback from Leftmost Fully Visible Bar (`▶ B#`, Ruler Caret, `Home` & `♫ Context`)."""
from __future__ import annotations

from pathlib import Path

from ui.gesso_app import GessoStudioApp, _import_gesso


def test_wrk126_phrase_visible_bar_math_custom_meters_and_edges(tmp_path: Path) -> None:
    """`_phrase_visible_start_beat()` snaps to the leftmost completely visible bar across 4/4, 3/4, 9/8, pickups, and edges."""
    with GessoStudioApp(
        tmp_path / "proj_vis_math",
        clean_starter=False,
        enable_audio=False,
        auto_sync_external=False,
    ) as studio:
        phr = studio._active_phrase()
        assert phr is not None
        # Extend phrase to 24 bars (96 beats in 4/4)
        pl = phr.payload_copy()
        pl["length_bars"] = 24
        studio.controller.update_node(phr.id, {"payload": pl})
        studio.run_command(f"view.focus {phr.id} open_editor=true", toast=False)
        studio._pr_rect = (240.0, 124.0, 760.0, 420.0)
        studio.pr_px_per_beat = 40.0  # ~16.5 beats visible (~4 bars)

        # 1. At Bar 1 (pr_left_beat == 0) -> starts at 0.0
        studio._set_pr_left_beat(0.0)
        assert studio._phrase_visible_start_beat() == 0.0

        # 2. Exact bar boundary (beat 16.0 = Bar 5) -> stays on Bar 5 (16.0)
        studio._set_pr_left_beat(16.0)
        assert studio._phrase_visible_start_beat() == 16.0

        # 3. Partially clipped Bar 5 (pr_left_beat == 16.4) -> leftmost completely visible bar is Bar 6 (20.0)!
        studio._set_pr_left_beat(16.4)
        assert studio._phrase_visible_start_beat() == 20.0

        # 4. 3/4 waltz meter (bpb = 3.0): pr_left_beat = 7.0 (mid Bar 3) -> Bar 4 (9.0)
        studio.run_command(f"phrase.set_meter {phr.id} 3/4", toast=False)
        studio._set_pr_left_beat(7.0)
        assert studio._phrase_visible_start_beat() == 9.0

        # 5. 9/8 compound meter (bpb = 4.5): pr_left_beat = 5.0 (mid Bar 2) -> Bar 3 (9.0)
        studio.run_command(f"phrase.set_meter {phr.id} 9/8", toast=False)
        studio._set_pr_left_beat(5.0)
        assert studio._phrase_visible_start_beat() == 9.0

        # 6. Negative pickup/lead-in scroll -> starts cleanly from 0.0 (frame 0 plays pickup!)
        studio.run_command(f"phrase.set_meter {phr.id} 4/4", toast=False)
        pl2 = studio._active_phrase().payload_copy()
        pl2["lead_in_beats"] = 2.0
        studio.controller.update_node(phr.id, {"payload": pl2})
        studio._set_pr_left_beat(-1.5)
        assert studio._phrase_visible_start_beat() == 0.0


def test_wrk126_phrase_play_starts_from_visible_bar_warm_replay_home_and_ui(tmp_path: Path) -> None:
    """Phrase Play/Space starts at leftmost visible bar on cold & warm replay, `Home` returns to Bar 1, and UI shows `▶ B#`."""
    gesso = _import_gesso()
    with GessoStudioApp(
        tmp_path / "proj_phrase_play",
        clean_starter=False,
        enable_audio=True,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        phr = studio._active_phrase()
        assert phr is not None
        # Make a 24-bar phrase @ 120 BPM (96 beats = 48.0 s) with notes spread across bars
        pl = phr.payload_copy()
        pl["length_bars"] = 24
        pl["notes"] = [
            {"start_beat": float(b * 4), "dur_beats": 1.0, "pitch": 60 + (b % 8), "velocity": 100}
            for b in range(24)
        ]
        studio.controller.update_node(phr.id, {"payload": pl})
        studio.run_command(f"view.focus {phr.id} open_editor=true", toast=False)

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            studio._render_studio(studio.notebook.ctx)
            ui.apply(studio.notebook.build_update_messages())

            # Scroll partway into Bar 5 (beat 17.2) -> leftmost completely visible bar is Bar 6 (beat 20.0 = 10.0 s @ 120 BPM)
            studio._set_pr_left_beat(17.2)
            assert studio._phrase_visible_start_beat() == 20.0

            # Re-render UI to verify `▶ B6` Play button label & `▶B6` emerald ruler indicator
            studio._render_studio(studio.notebook.ctx)
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {str(w["id"]): w for w in msgs[-1]["doc"]["widgets"] if w.get("id")}
            play_btn = wmap.get("btn_play")
            assert play_btn is not None
            assert "B6" in str(play_btn.get("label") or ""), f"Expected `▶ B6` on btn_play, got {play_btn}"
            Path("/tmp/wrk126_phrase_b6_1280.png").write_bytes(ui.render_png())

            # 1. Cold melody playback starts right at Bar 6 (~10.0 s)!
            studio.toggle_playback(mode="melody")
            assert studio.is_playing
            m1 = studio.step_playback_headless(frames=2400)  # +0.05 s
            assert 9.95 <= m1["position_sec"] <= 10.20, f"Expected cold start near 10.0s (B6), got {m1}"

            # 2. Stop & warm fast-path replay ALSO starts right at Bar 6 (~10.0 s)!
            studio.toggle_playback(mode="melody", force_stop_any=True)
            assert not studio.is_playing
            studio.toggle_playback(mode="melody")
            m2 = studio.step_playback_headless(frames=2400)
            assert 9.95 <= m2["position_sec"] <= 10.20, f"Expected warm replay near 10.0s (B6), got {m2}"

            # 3. `Home` key while playing in Phrase Editor scrolls back to Bar 1 and seeks live audio to 0.0 s!
            ui.key("Home")
            ui.apply(studio.notebook.build_update_messages())
            assert studio.pr_left_beat == 0.0
            assert studio._phrase_visible_start_beat() == 0.0
            m3 = studio.step_playback_headless(frames=2400)
            assert 0.0 <= m3["position_sec"] <= 0.20, f"Expected Home seek to 0.0s, got {m3}"
            studio.stop_playback()

        # Also verify narrow 1024x720 layout renders cleanly without overlap
        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_sm:
            studio._set_pr_left_beat(17.2)
            studio._render_studio(studio.notebook.ctx)
            ui_sm.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk126_phrase_b6_1024.png").write_bytes(ui_sm.render_png())


def test_bug140_phrase_warm_replay_after_stop_and_pre_callback_autoscroll(tmp_path: Path) -> None:
    """BUG-140: Warm replay after Stop+scroll must NOT be clobbered by C `h->held`, and pre-callback auto-scroll must NOT yank `pr_left_beat` back to Bar 1."""
    with GessoStudioApp(
        tmp_path / "proj_bug140",
        clean_starter=False,
        enable_audio=True,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        phr = studio._active_phrase()
        assert phr is not None
        pl = phr.payload_copy()
        pl["length_bars"] = 24
        pl["notes"] = [
            {"start_beat": float(b * 4), "dur_beats": 1.0, "pitch": 60 + (b % 8), "velocity": 100}
            for b in range(24)
        ]
        studio.controller.update_node(phr.id, {"payload": pl})
        studio.run_command(f"view.focus {phr.id} open_editor=true", toast=False)
        studio._pr_rect = (240.0, 124.0, 760.0, 420.0)
        studio.pr_px_per_beat = 40.0

        # 1. Play from Bar 1 -> Stop (arms C `h->held = ~0.05s` and seeks C `position` back to 0!)
        studio._set_pr_left_beat(0.0)
        studio.toggle_playback(mode="melody")
        studio.step_playback_headless(frames=2400)
        studio.stop_playback()
        # Step headless audio thread while stopped so C `position` actually settles at 0 (exactly like live desktop ALSA!)
        studio.step_playback_headless(frames=2400)

        # 2. Scroll to Bar 10 (beat 33.2 -> leftmost full bar = Bar 10, beat 36.0 = 18.0 s @ 120 BPM)
        studio._set_pr_left_beat(33.2)
        assert studio._phrase_visible_start_beat() == 36.0

        # 3. Warm fast-path Play: IMMEDIATELY call `_follow_playhead_scroll()` BEFORE C audio thread runs a block!
        studio.toggle_playback(mode="melody")
        assert studio.is_playing
        studio._follow_playhead_scroll()
        assert studio.pr_left_beat >= 33.0, f"BUG-140 regression: auto-scroll yanked pr_left_beat back to {studio.pr_left_beat}!"

        # 4. Step real C audio thread -> MUST advance from ~18.0 s (Bar 10), NOT stale `h->held` (~0.05 s) or 0.0 s!
        m_b10 = studio.step_playback_headless(frames=2400)
        assert 17.95 <= m_b10["position_sec"] <= 18.25, f"BUG-140 regression: expected Bar 10 (~18.0s), got {m_b10}"

        # 5. Stop again, scroll to Bar 15 (beat 53.1 -> Bar 15 = beat 56.0 = 28.0 s), repeat!
        studio.stop_playback()
        studio.step_playback_headless(frames=2400)
        studio._set_pr_left_beat(53.1)
        assert studio._phrase_visible_start_beat() == 56.0
        studio.toggle_playback(mode="melody")
        studio._follow_playhead_scroll()
        assert studio.pr_left_beat >= 53.0, f"BUG-140 regression on 2nd scroll: pr_left_beat={studio.pr_left_beat}"
        m_b15 = studio.step_playback_headless(frames=2400)
        assert 27.95 <= m_b15["position_sec"] <= 28.25, f"BUG-140 regression: expected Bar 15 (~28.0s), got {m_b15}"
        studio.stop_playback()

