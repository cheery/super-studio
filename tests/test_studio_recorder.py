"""Tests for `WRK-044` / `SPEC-038`: Built-in YouTube 1080p Video & Bit-Exact 48 kHz Audio Recorder."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import wave

import numpy as np
import pytest

from engine.live_audio import LiveAudioEngine


def _import_gesso():
    for candidate in (Path("/home/henri/gesso/python"), Path.home() / "gesso" / "python"):
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
            break
    import gesso  # type: ignore

    return gesso


def test_spec038_pos01_lockfree_c_audio_ring_buffer_capture(tmp_path: Path) -> None:
    wav_p = tmp_path / "captured.wav"
    with LiveAudioEngine(sample_rate=48000) as eng:
        eng.start_recording(wav_p)
        assert eng.is_recording_audio
        # Trigger an audition note (A4 = 440 Hz) and render exactly 1.0 s deterministically
        eng.audition_note(69, velocity=0.9, duration_sec=0.35)
        for _ in range(12):
            eng.fill(4000)
            eng.drain_recording_ring()
        out_p, dur_sec = eng.stop_recording()
        assert not eng.is_recording_audio
        assert out_p == wav_p
        assert dur_sec == pytest.approx(1.0, abs=0.02)

    assert wav_p.is_file()
    with wave.open(str(wav_p), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getframerate() == 48000
        assert wf.getsampwidth() == 2
        raw = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(pcm * pcm)))
    peak = float(np.max(np.abs(pcm)))
    assert np.all(np.isfinite(pcm))
    assert rms > 0.015  # Real audition synth audio captured cleanly!
    assert peak <= 1.0


def test_spec038_pos02_end_to_end_1080p_youtube_mp4_export_and_frame_check(tmp_path: Path) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg/ffprobe not installed")

    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "rec_proj", enable_audio=True, start_audio_device=False)
    try:
        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_rec_video" in wmap
            assert wmap["btn_rec_video"]["label"] == "● Rec"

            # Start built-in YouTube 1080p + 48kHz audio recorder!
            mp4_p = studio.start_video_recording(width=1920, height=1080, fps=30, stem="youtube_demo")
            assert studio.recorder.is_recording
            assert studio.audio is not None and studio.audio.is_recording_audio

            # Simulate real studio activity: cursor move, click, switch to `ƒ Lab`, audition notes!
            studio.recorder.record_cursor(420.0, 260.0, clicked=False)
            studio.audio.audition_note(60, velocity=0.9, duration_sec=0.3)
            for _ in range(6):
                studio.audio.fill(4000)
                studio.audio.drain_recording_ring()

            studio.recorder.record_cursor(345.0, 25.0, clicked=True)
            assert studio.run_command("view.lab").ok
            ui.apply(studio.notebook.build_update_messages())
            studio.audio.audition_note(67, velocity=0.9, duration_sec=0.3)
            for _ in range(6):
                studio.audio.fill(4000)
                studio.audio.drain_recording_ring()

            # Stop and export synchronously to `1920x1080` YouTube MP4!
            out_mp4 = studio.stop_video_recording(wait=True, software=True)
            assert out_mp4 == mp4_p
            assert out_mp4 is not None and out_mp4.is_file()
            assert out_mp4.stat().st_size > 20_000

            # Verify exact YouTube 1080p H.264 + 48 kHz stereo AAC streams via `ffprobe`!
            probe = json.loads(
                subprocess.check_output(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-show_streams",
                        "-show_format",
                        "-of",
                        "json",
                        str(out_mp4),
                    ],
                    text=True,
                )
            )
            streams = probe["streams"]
            v_st = next(s for s in streams if s["codec_type"] == "video")
            a_st = next(s for s in streams if s["codec_type"] == "audio")
            assert int(v_st["width"]) == 1920
            assert int(v_st["height"]) == 1080
            assert v_st["codec_name"] == "h264"
            assert v_st["pix_fmt"] == "yuv420p"
            assert a_st["codec_name"] == "aac"
            assert int(a_st["sample_rate"]) == 48000
            assert int(a_st["channels"]) == 2
            assert float(probe["format"]["duration"]) >= 0.85

            # Extract a crisp frame from the exported 1080p MP4 for visual inspection!
            frame_png = Path("/tmp/youtube_rec_frame_1080p.png")
            subprocess.check_call(
                [
                    "ffmpeg",
                    "-y",
                    "-loglevel",
                    "error",
                    "-ss",
                    "0.6",
                    "-i",
                    str(out_mp4),
                    "-frames:v",
                    "1",
                    str(frame_png),
                ]
            )
            assert frame_png.is_file() and frame_png.stat().st_size > 20_000
    finally:
        studio.close()


def test_bug047_score_render_queues_async_shows_progress_without_rec_collision(tmp_path: Path) -> None:
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "bug047_proj", enable_audio=False, start_audio_device=False)
    try:
        r_sc = studio.run_command('score.create "Demo Score"')
        assert r_sc.ok
        sc_id = str(r_sc.data["node"]["id"])
        assert studio.run_command(f"score.add_staff {sc_id} phrase_piano voice_piano").ok
        assert studio.run_command(f"score.add_staff {sc_id} phrase_vocal voice_vocal").ok

        # 1) Score right-click context menu uses `async=true` (never freezes synchronously!)
        studio.open_context_menu(sc_id, 200.0, 200.0)
        assert studio._context_menu is not None
        render_item = next(it for it in studio._context_menu["items"] if "Render" in it[0])
        assert "async=true" in render_item[1]
        studio._context_menu = None

        # 2) Triggering `score.to_track ... async=true` queues staff takes and shows live progress UI
        # without colliding with Topbar `btn_rec_video` (`x=812..886`)!
        assert studio.run_command(f"view.focus {sc_id} open_editor=true").ok
        res = studio.run_command(f"score.to_track {sc_id} seed=42 async=true")
        assert res.ok
        assert len(res.data.get("queued_ids") or ()) >= 1
        assert studio.render_busy
        assert studio.render_queue_count() >= 1

        # Topbar `live_render` overlay pill starts at x >= 890 (strictly right of `btn_rec_video` 812..886!)
        ov = studio._build_render_overlay()
        rect_cmds = [c for c in ov.commands if c.get("type") == "rounded_rect"]
        assert rect_cmds and float(rect_cmds[0]["x"]) >= 890.0

        # Both Score Editor (`btn_score_to_track`) and Track Editor (`btn_tr_render`) show queue count!
        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_tr_render" in wmap
            assert "+Q" in wmap["btn_tr_render"]["label"]

            assert studio.run_command(f"view.focus {sc_id} open_editor=true").ok
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_score_to_track" in wmap
            assert "Queue" in wmap["btn_score_to_track"]["label"]
    finally:
        studio.close()


def test_bug048_zero_crossfade_audio_drift_visible_cursor_and_hidpi_logical_viewport(tmp_path: Path) -> None:
    """`BUG-048`: zero dropped WAV frames across 40ms crossfades, visible vector cursor, & HiDPI logical viewport."""
    import base64
    from PIL import Image
    from engine.recorder import (
        _build_cursor_overlay_msg,
        _detect_scene_logical_bounds,
        _find_gesso_watch_binary,
        _spawn_headless_driver,
    )

    # 1. C audio capture ring must record EVERY single frame across 10 rapid 40ms crossfades (zero drift!)
    wav_p = tmp_path / "crossfade_sync.wav"
    eng = LiveAudioEngine(sample_rate=48000, fade_ms=40, fade_in=True)
    try:
        eng.start_recording(wav_p)
        sr = 48000
        t = np.arange(sr, dtype=np.float32) / sr
        tone1 = np.stack([0.25 * np.sin(2.0 * np.pi * 220.0 * t)] * 2, axis=1)
        tone2 = np.stack([0.25 * np.sin(2.0 * np.pi * 330.0 * t)] * 2, axis=1)
        total_req = 0
        for i in range(10):
            eng.publish_scene(channels=[{"key": "ch0", "audio": tone1 if i % 2 == 0 else tone2}])
            eng.fill(9600, block_size=256)
            total_req += 9600
            eng.drain_recording_ring()
        _, dur = eng.stop_recording()
    finally:
        eng.close()

    with wave.open(str(wav_p), "rb") as wf:
        got_frames = wf.getnframes()
    assert got_frames == total_req, f"Crossfade capture dropped {total_req - got_frames} frames!"
    assert abs(dur - 2.0) < 1e-4

    # 2. Vector cursor + cyan click ripple must render actual pixels in `gesso_watch --headless-driver`
    wb = _find_gesso_watch_binary()
    drv = _spawn_headless_driver(wb, 640, 360, software=True)
    try:
        assert drv.stdin is not None and drv.stdout is not None
        cmsg = _build_cursor_overlay_msg(200.0, 150.0, click_age=0.05)
        assert cmsg["type"] == "patch_overlay" and cmsg["layer"] == "rec_cursor"
        assert all(c.get("type") == "vector_path" for c in cmsg["commands"])
        drv.stdin.write(json.dumps({"cmd": "apply", "messages": [cmsg]}) + "\n")
        drv.stdin.flush()
        rep = json.loads(drv.stdout.readline())
        assert rep.get("ok") is True
        drv.stdin.write(json.dumps({"cmd": "render_png", "time": 0.0}) + "\n")
        drv.stdin.flush()
        rep2 = json.loads(drv.stdout.readline())
        png_p = tmp_path / "cursor_check.png"
        png_p.write_bytes(base64.b64decode(rep2["png_b64"]))
    finally:
        if drv.stdin is not None:
            drv.stdin.write('{"cmd":"close"}\n')
            drv.stdin.flush()
        drv.wait(timeout=2.0)

    im = np.array(Image.open(png_p))
    patch = im[135:180, 185:230, :3]
    assert int(np.sum(np.all(patch > 220, axis=-1))) > 40, "White cursor arrow not rendered"
    assert int(np.sum((patch[:, :, 2] > 180) & (patch[:, :, 0] < 120))) > 20, "Cyan click ripple not rendered"

    # 3. HiDPI display (2133x1200 physical @ 1.75x -> 1219x686 logical): recorder captures logical viewport + widget clicks!
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "proj_hidpi", enable_audio=False)
    try:
        studio.notebook.ctx.viewport = (2133, 1200)
        studio.notebook.ctx.ui_scale = 1.75
        studio.notebook.ctx.scale_factor = 1.75
        studio.start_video_recording(width=1920, height=1080, fps=30, stem="hidpi_test")
        # Rebuild scene while recording -> populates widget centers & enables hover cursor tracking
        msgs = studio.notebook.build_update_messages()
        assert all(hr.hover_events for hr in studio.notebook.ctx.screen.hit_regions)
        # Simulate a button click -> recorded as cursor click event!
        studio.notebook.handle_event({"type": "widget_event", "id": "btn_toggle_help", "kind": "button"})
        res = studio.recorder.stop(wait_export=False)
        assert res is not None
        if studio.recorder._export_thread is not None:
            studio.recorder._export_thread.join(timeout=30.0)

        ev_lines = [json.loads(ln) for ln in res.events_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        meta = next(e for e in ev_lines if e.get("type") == "meta")
        assert 1215 <= int(meta["width"]) <= 1225
        assert 680 <= int(meta["height"]) <= 692
        cursor_evs = [e for e in ev_lines if e.get("type") == "cursor" and e.get("clicked")]
        assert len(cursor_evs) >= 1

        # And `_detect_scene_logical_bounds` also rescues legacy physical-vp recordings!
        detected = _detect_scene_logical_bounds([{"type": "msgs", "t": 0.0, "vp": [2133, 1200], "msgs": msgs}])
        assert detected is not None and 1214 <= detected[0] <= 1226 and 680 <= detected[1] <= 692
    finally:
        studio.close()
