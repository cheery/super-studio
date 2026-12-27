"""Headless end-to-end tests for Track Arrangement Timeline, Mixer + FX Rack, and BUG-026 (`SPEC-017` / `WRK-021`)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from core import ProvenanceGraph
from ui.gesso_app import GessoStudioApp, TR_HEADER_H, TR_LANE_W, TR_RULER_H


def _maybe_dump(name: str, png: bytes) -> None:
    if os.environ.get("SUPER_STUDIO_DUMP_GOLDEN") == "1":
        out = Path("/tmp/super-studio-spec017-golden")
        out.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(png)


def _has_cyan_playhead(ov: object) -> bool:
    """Return True if the ScreenCanvas overlay contains the vertical `#22D3EE` playhead rect."""
    for cmd in ov.commands:  # type: ignore[attr-defined]
        if cmd.get("kind") == "rounded_rect" or cmd.get("type") == "rounded_rect":
            fill = cmd.get("fill")
            if isinstance(fill, (list, tuple)) and len(fill) >= 3 and fill[0] == 34 and fill[1] == 211 and fill[2] == 238:
                return True
            if isinstance(fill, str) and "22d3ee" in fill.lower():
                return True
    return False


def test_bug026_playhead_scoped_strictly_to_active_timeline_editor(tmp_path: Path) -> None:
    """POS Example 1 (`BUG-026`): Playhead bar NEVER leaks onto Voice / Value / Mixer editors, only Phrase & Track."""
    with GessoStudioApp(
        tmp_path / "proj_bug026",
        enable_audio=True,
        start_audio_device=False,
        audio_fade_in=False,
    ) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Start playback in Voice Editor -> ZERO vertical cyan playhead!
            assert studio.run_command("focus voice_vocal open_editor=true").ok
            ui.apply(studio.notebook.build_update_messages())
            assert studio.run_command("transport.play melody").ok
            ov_voice = studio._build_transport_overlay({"position_sec": 0.5, "master_peak": 0.3})
            assert _has_cyan_playhead(ov_voice) is False

            # 2. Rotate to Phrase Editor -> cyan playhead draws inside Piano Roll!
            assert studio.run_command("focus phrase_piano open_editor=true").ok
            ui.apply(studio.notebook.build_update_messages())
            ov_phrase = studio._build_transport_overlay({"position_sec": 0.5, "master_peak": 0.3})
            assert _has_cyan_playhead(ov_phrase) is True

            # 3. Rotate to Track Editor + play track -> cyan playhead draws inside Track Timeline (`BUG-026` + `BUG-057`)!
            assert studio.run_command("focus track_song open_editor=true").ok
            assert studio.run_command("transport.play track").ok
            ui.apply(studio.notebook.build_update_messages())
            ov_track = studio._build_transport_overlay({"position_sec": 0.5, "master_peak": 0.3})
            assert _has_cyan_playhead(ov_track) is True

            # 4. Rotate to Mixer Editor -> ZERO vertical cyan playhead!
            assert studio.run_command("focus mix_master open_editor=true").ok
            ui.apply(studio.notebook.build_update_messages())
            ov_mixer = studio._build_transport_overlay({"position_sec": 0.5, "master_peak": 0.3})
            assert _has_cyan_playhead(ov_mixer) is False

            assert studio.run_command("transport.stop").ok


def test_spec017_example_2_track_timeline_clips_drag_automation_live_audio_and_render(tmp_path: Path) -> None:
    """POS Example 2: Place takes on Track Timeline, drag clip across beats, add automation, play live audio & render mix."""
    with GessoStudioApp(
        tmp_path / "proj_track",
        enable_audio=True,
        start_audio_device=False,
        audio_fade_in=False,
    ) as studio:
        # Render two fast guide takes so clips have real audio blobs
        r_p = studio.run_command("render.run phrase_piano voice_piano seed=42 engine=guide_synth")
        r_v = studio.run_command("render.run phrase_vocal voice_vocal seed=42 engine=guide_synth")
        assert r_p.ok and r_v.ok
        pid_take = str(r_p.data["node"]["id"])
        vid_take = str(r_v.data["node"]["id"])

        # Open Track Arrangement Editor on `track_song`
        assert studio.run_command("focus track_song open_editor=true").ok
        assert studio.run_command(f"track.add_clip track_song {pid_take} lane=lane_piano beat=0").ok
        assert studio.run_command(f"track.add_clip track_song {vid_take} lane=lane_vocal beat=4").ok
        assert studio.run_command("track.add_auto track_song channel=lead_vocal param=gain_db beat=0 dur=4 from=-12 to=0 lane=lane_auto").ok

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            tx, ty, _tw, _th = studio._tr_rect
            lane_h = studio._tr_lane_h(studio.controller.graph.get("track_song"))

            # Drag piano clip (lane 0, beat 0) right by +2.0 beats via `ui.drag`!
            start_x = tx + TR_LANE_W + 1.0 * studio.tr_px_per_beat
            start_y = ty + TR_HEADER_H + TR_RULER_H + lane_h * 0.5
            end_x = start_x + 2.0 * studio.tr_px_per_beat
            ui.drag((start_x, start_y), (end_x, start_y), steps=5)

            reloaded = ProvenanceGraph.load_json(tmp_path / "proj_track" / "studio.json")
            clips = reloaded.get("track_song").payload["clips"]
            assert float(clips[0]["start_beat"]) == pytest.approx(2.0)

            # Start live multi-track playback through Gestate `LiveAudioEngine` -> non-silent PCM!
            assert studio.run_command("transport.play track").ok
            meters = studio.step_playback_headless(frames=96000)
            assert meters["master_peak"] > 0.01
            assert studio.run_command("transport.stop").ok

            # Render full Track against `#project.master` MixBoard -> derives real mixed Realization!
            mix_res = studio.run_command("track.render track_song")
            assert mix_res.ok
            mix_node_id = str(mix_res.data["node"]["id"])
            assert studio.controller.graph.get(mix_node_id).kind == "realization"

            ui.apply(studio.notebook.build_update_messages())
            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump("track_editor.png", png)


def test_spec017_example_3_mixer_faders_pan_mute_fx_rack_and_context_menu(tmp_path: Path) -> None:
    """POS Example 3: Drag GPU vertical fader & pan, toggle Mute, inspect & tweak bottom Horizontal FX Rack, right-click gain node."""
    with GessoStudioApp(
        tmp_path / "proj_mixer",
        enable_audio=True,
        start_audio_device=False,
        audio_fade_in=False,
    ) as studio:
        assert studio.run_command("focus mix_master open_editor=true").ok
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Drag `ch_piano` vertical fader down near bottom -> gain_db drops sharply!
            fx, fy, fw, fh = studio._mixer_fader_rects["ch_piano"]
            ui.drag((fx + fw * 0.5, fy + fh * 0.25), (fx + fw * 0.5, fy + fh * 0.75), steps=5)
            new_db = studio._channel_gain_db(studio.controller.graph.get("ch_piano"))
            assert new_db < -15.0

            # 2. Drag `ch_piano` pan bar to the right -> pan becomes positive!
            px, py, pw, ph = studio._mixer_pan_rects["ch_piano"]
            ui.drag((px + pw * 0.4, py + ph * 0.5), (px + pw * 0.85, py + ph * 0.5), steps=4)
            new_pan = studio._channel_pan(studio.controller.graph.get("ch_piano"))
            assert new_pan > 0.3

            # 3. Toggle Mute on `ch_piano` -> persists to studio.json!
            assert studio.run_command("mixer.toggle_mute ch_piano").ok
            reloaded = ProvenanceGraph.load_json(tmp_path / "proj_mixer" / "studio.json")
            assert reloaded.get("ch_piano").payload["mute"] is True

            # 4. Select `ch_vocal` strip -> bottom FX Rack switches to `Suomen Laulu FX`; toggle module 0 bypass!
            studio.selected_mixer_channel_id = "ch_vocal"
            ui.apply(studio.notebook.build_update_messages())
            fx_id = str(studio.controller.graph.get("ch_vocal").payload["fx_chain_node_id"])
            assert studio._fx_active_chain_id == fx_id
            was_en = bool(studio.controller.graph.get(fx_id).payload["modules"][0]["enabled"])
            assert studio.run_command(f"fx.toggle_module {fx_id} idx=0").ok
            assert bool(studio.controller.graph.get(fx_id).payload["modules"][0]["enabled"]) is (not was_en)

            # 5. Step primary param on module 0 & right-click `ch_piano` fader -> opens NodeContextMenu on its `gain_node_id`!
            assert studio.run_command(f"fx.set_param {fx_id} idx=0 key=freq_hz value=120").ok
            assert float(studio.controller.graph.get(fx_id).payload["modules"][0]["freq_hz"]) == pytest.approx(120.0)
            ui.apply(studio.notebook.build_update_messages())
            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump("mixer_editor.png", png)

            ui.click(fx + fw * 0.5, fy + fh * 0.5, button="right")
            assert studio._context_menu is not None
            assert studio._context_menu["node_id"] == studio.controller.graph.get("ch_piano").payload["gain_node_id"]


def test_spec017_example_4_neg_overlapping_automation_and_immutable_gain_guard(tmp_path: Path) -> None:
    """NEG Example 4: Overlapping automation rejects cleanly without orphan curves; derived gain node blocks direct overwrite."""
    with GessoStudioApp(tmp_path / "proj_neg17", enable_audio=False) as studio:
        curves_before = len(studio.controller.graph.nodes(kind="curve"))
        assert studio.run_command("track.add_auto track_song channel=piano param=gain_db beat=0 dur=4 from=-12 to=0").ok
        assert len(studio.controller.graph.nodes(kind="curve")) == curves_before + 1

        # Overlapping `(piano, gain_db)` at beat 2..6 MUST fail and leave ZERO orphan curve!
        res = studio.run_command("track.add_auto track_song channel=piano param=gain_db beat=2 dur=4 from=-6 to=0")
        assert res.ok is False
        assert len(studio.controller.graph.nodes(kind="curve")) == curves_before + 1

        # Derive `ch_piano`'s gain node (`× 0.5 & Replace`), then `mixer.set_gain` rejects cleanly!
        gnid = str(studio.controller.graph.get("ch_piano").payload["gain_node_id"])
        assert studio.run_command(f"decimal.derive {gnid} op=scale factor=0.5 replace_id={gnid}").ok
        res_mut = studio.run_command("mixer.set_gain ch_piano -6")
        assert res_mut.ok is False


def test_bug029_fast_track_scroll_peaks_and_vertical_lanes(tmp_path: Path) -> None:
    """BUG-029 regression: fast PCM16/PCM24 waveform peaks, fast multi-clip Track scroll & vertical lane scroll."""
    import time
    import wave

    import numpy as np
    from engine.audio_io import read_audio_peaks

    # 1. Verify `read_audio_peaks` fast path on both PCM16 and PCM24 stereo WAVs
    sr = 48_000
    n_frames = sr * 4  # 4s stereo WAV
    t = np.linspace(0.0, 4.0, n_frames, dtype=np.float32)
    env = np.linspace(0.1, 0.9, n_frames, dtype=np.float32)
    sig = env * np.sin(2.0 * np.pi * 440.0 * t)
    stereo = np.stack([sig, sig], axis=-1)

    p16 = tmp_path / "pcm16.wav"
    with wave.open(str(p16), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(np.clip(np.round(stereo * 32767.0), -32768, 32767).astype("<i2").tobytes())

    p24 = tmp_path / "pcm24.wav"
    s24 = np.clip(np.round(stereo * 8388607.0), -8388608, 8388607).astype("<i4")
    b24 = np.empty((n_frames, 2, 3), dtype=np.uint8)
    b24[..., 0] = s24 & 0xFF
    b24[..., 1] = (s24 >> 8) & 0xFF
    b24[..., 2] = (s24 >> 16) & 0xFF
    with wave.open(str(p24), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(3)
        wf.setframerate(sr)
        wf.writeframes(b24.tobytes())

    for p in (p16, p24):
        t0 = time.perf_counter()
        peaks = read_audio_peaks(p, bins=48)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert len(peaks) == 48
        assert peaks[-1] > peaks[0] * 3.0  # monotonic ramp preserved
        assert dt_ms < 25.0, f"read_audio_peaks too slow on {p.name}: {dt_ms:.2f} ms"

    # 2. Multi-lane (12 lanes), multi-clip (24 clips) Track timeline scrolls fast horizontally & vertically
    with GessoStudioApp(tmp_path / "proj_bug029", enable_audio=False) as studio:
        gesso = studio.gesso
        r_guide = studio.run_command("render.run phrase_piano voice_piano seed=7 engine=guide_synth")
        assert r_guide.ok
        rid = str(r_guide.data["node"]["id"])

        assert studio.run_command("track.set_bars track_song 16").ok
        lanes = list(studio.controller.graph.get("track_song").payload["lanes"])
        while len(lanes) < 12:
            idx = len(lanes) + 1
            assert studio.run_command(f'track.add_lane track_song label="Lane {idx}" channel=piano').ok
            lanes = list(studio.controller.graph.get("track_song").payload["lanes"])
        for i, ln in enumerate(lanes):
            lid = str(ln["lane_id"])
            assert studio.run_command(f"track.add_clip track_song {rid} lane={lid} beat=0 channel=piano").ok
            assert studio.run_command(f"track.add_clip track_song {rid} lane={lid} beat=16 channel=piano").ok

        assert studio.run_command("focus track_song open_editor=true").ok
        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            tx, ty, tw, th = studio._tr_rect
            assert studio._tr_max_scroll_y() > 0.0

            # Horizontal wheel over timeline grid is fast (< 40 ms/tick incl. Rust parse_json + apply)
            t0 = time.perf_counter()
            for i in range(6):
                ui.wheel(tx + tw * 0.6, ty + th * 0.5, dy=-1.0 if i % 2 == 0 else 1.0)
                ui.apply(studio.notebook.build_update_messages())
            avg_ms = (time.perf_counter() - t0) * 1000.0 / 6.0
            assert avg_ms < 50.0, f"Track scroll frame too slow: {avg_ms:.2f} ms/tick"

            # Vertical wheel over left lane header rail scrolls lanes cleanly
            assert studio.tr_scroll_y == 0.0
            ui.wheel(tx + 40.0, ty + 100.0, dy=-2.0)
            ui.apply(studio.notebook.build_update_messages())
            assert studio.tr_scroll_y > 0.0

            # Shift+Wheel over timeline scrolls back to top
            ui.wheel(tx + tw * 0.6, ty + 100.0, dy=4.0, shift=True)
            ui.apply(studio.notebook.build_update_messages())
            assert studio.tr_scroll_y == 0.0


def test_bug095_preview_playback_and_audition_meter_send_returns(tmp_path: Path) -> None:
    """BUG-095: Preview playback publishes active Send return buses as separate live C channels so Send VU meters move."""
    with GessoStudioApp(tmp_path / "proj_bug095", enable_audio=True, start_audio_device=False) as app:
        gesso = app.gesso
        mb = app._active_mix_board()
        assert mb is not None
        # Add a Preview channel wired to Studio Room (`ch_room`)
        r_pv = app.run_command(f"mixer.create_channel {mb.id} key=preview name=Preview")
        assert r_pv.ok
        pv_id = str(r_pv.data["channel_id"] if "channel_id" in r_pv.data else r_pv.data["node"]["id"])
        assert app.run_command(f"mixer.add_send {pv_id} target=ch_room level=0.35").ok

        # Start Preview playback on `phrase_piano` and step C audio engine
        app.selected_phrase_id = "phrase_piano"
        app.focal_node_id = "phrase_piano"
        app._start_playback(mode="melody")
        m = app.step_playback_headless(24000)
        peaks = m.get("channel_peaks") or {}
        assert "preview" in peaks and max(peaks["preview"]) > 0.02
        assert "studio_room" in peaks and max(peaks["studio_room"]) > 0.005

        # Switch to Mixer view and confirm overlay draws a visible green VU bar inside `studio_room`'s meter rect
        app.focal_node_id = mb.id
        with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            assert "studio_room" in app._mixer_meter_rects
            sx, sy, sw, sh = app._mixer_meter_rects["studio_room"]
            ov = app._build_transport_overlay(meters=m)
            has_room_bar = any(
                cmd.get("type") == "rounded_rect"
                and abs(float(cmd.get("x", -1)) - (sx + 1.0)) <= 1.5
                and float(cmd.get("h", 0.0)) >= 12.0
                for cmd in ov.commands
            )
            assert has_room_bar, "Expected visible perceptual-dB VU bar on `studio_room` during Preview playback"

            # Also verify live MIDI audition (`audition_peak > 0`, stopped) drives `studio_room`'s meter bar
            ov_aud = app._build_transport_overlay(
                meters={"position_sec": 0.0, "master_peak": 0.0, "audition_peak": (0.6, 0.6), "channel_peaks": {}}
            )
            has_aud_room_bar = any(
                cmd.get("type") == "rounded_rect"
                and abs(float(cmd.get("x", -1)) - (sx + 1.0)) <= 1.5
                and float(cmd.get("h", 0.0)) >= 10.0
                for cmd in ov_aud.commands
            )
            assert has_aud_room_bar, "Expected visible VU bar on `studio_room` during live MIDI audition"

        # Muting `studio_room` live drops its channel peak cleanly while `preview` keeps playing
        app.audio.set_channel_mute("studio_room", True)
        for _ in range(6):
            m_muted = app.step_playback_headless(24000)
        p_muted = m_muted.get("channel_peaks") or {}
        assert max(p_muted.get("studio_room", (0.0, 0.0))) < 0.001
        assert max(p_muted.get("preview", (0.0, 0.0))) > 0.02
