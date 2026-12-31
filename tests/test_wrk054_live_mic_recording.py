"""Tests for `WRK-054` / `SPEC-050`: Live Audio / Microphone Recording into Canonical `realization` Nodes."""
from __future__ import annotations

from pathlib import Path
import sys
import time

import numpy as np

from engine.audio_io import read_audio_file
from engine.mic_capture import (
    LiveMicRecorder,
    MockAudioInputBackend,
    apply_latency_trim_and_fades,
    list_audio_inputs,
)


def _import_gesso():
    for candidate in (Path("/home/henri/gesso/python"), Path.home() / "gesso" / "python"):
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
            break
    import gesso  # type: ignore

    return gesso


def test_spec050_pos01_latency_trim_and_device_discovery() -> None:
    """POS-01 pure DSP: exact latency trim shifts impulse by `latency_ms` and applies click-free micro-fades."""
    devs = list_audio_inputs()
    assert len(devs) >= 1 and devs[0].device_id == "default"

    sr = 48000
    pcm = np.zeros(sr, dtype=np.float32)  # 1.0 s
    pcm[4800] = 0.80  # Impulse at 100 ms
    stereo, trimmed = apply_latency_trim_and_fades(pcm, sr, latency_ms=50.0)
    assert trimmed == 2400
    assert stereo.shape == (sr - 2400, 2)
    peak_idx = int(np.argmax(np.abs(stereo[:, 0])))
    assert peak_idx == 2400, f"Expected impulse shifted to sample 2400 (50 ms), got {peak_idx}"
    assert abs(float(stereo[0, 0])) == 0.0 and abs(float(stereo[-1, 0])) == 0.0


def test_spec050_pos02_live_input_level_meter_and_clipping() -> None:
    """POS-02: Live monitor thread tracks peak/RMS/dBFS and flags clipping >= 0.98."""
    sr = 48000
    mock = MockAudioInputBackend(sample_rate=sr)
    rec = LiveMicRecorder(backend=mock, sample_rate=sr)
    try:
        rec.start_monitor("default")
        t = np.arange(2048, dtype=np.float32) / float(sr)
        mock.push_pcm(0.50 * np.sin(2.0 * np.pi * 440.0 * t))
        deadline = time.monotonic() + 1.0
        snap = rec.meter_snapshot()
        while snap.peak < 0.35 and time.monotonic() < deadline:
            time.sleep(0.01)
            snap = rec.meter_snapshot()
        assert snap.monitoring is True
        assert 0.35 <= snap.peak <= 0.55
        assert snap.clipping is False

        # Feed hot clipping block
        mock.push_pcm(np.full(1024, 0.995, dtype=np.float32))
        deadline = time.monotonic() + 1.0
        snap2 = rec.meter_snapshot()
        while not snap2.clipping and time.monotonic() < deadline:
            time.sleep(0.01)
            snap2 = rec.meter_snapshot()
        assert snap2.clipping is True and snap2.peak >= 0.98
    finally:
        rec.close()


def test_spec050_pos01_pos03_neg01_studio_mic_record_commit_undo_and_modal(tmp_path: Path) -> None:
    """POS-01/03 & NEG-01: End-to-end mic recording -> content-addressed WAV -> canonical `realization` + Track clip + Undo/Redo + GPU PNG."""
    from ui.gesso_app import GessoStudioApp

    gesso = _import_gesso()
    studio = GessoStudioApp(tmp_path / "wrk054_mic", enable_audio=True, start_audio_device=False)
    try:
        studio.mic.close()
        sr = 48000
        mock = MockAudioInputBackend(sample_rate=sr)
        studio.mic = LiveMicRecorder(backend=mock, sample_rate=sr)

        r_devs = studio.run_command("mic.devices")
        assert r_devs.ok and len(r_devs.data["devices"]) == 2

        tr = studio._active_track()
        assert tr is not None and tr.is_editable
        clips_before = len(tr.payload.get("clips") or [])

        # NEG-01a: Empty capture -> clean no-op, zero realizations created
        real_before = len(studio.controller.graph.nodes(kind="realization"))
        assert studio.run_command(f"mic.rec_start {tr.id} beat=4.0 latency_ms=50 backing=false").ok
        r_empty = studio.run_command("mic.rec_stop")
        assert r_empty.ok and r_empty.data["realization_id"] == ""
        assert len(studio.controller.graph.nodes(kind="realization")) == real_before

        # POS-01: Record 1.0 s tone with impulse at sample 4800 & latency_ms=50 -> trimmed to 0.95 s, wired at beat 4.0!
        assert studio.run_command(f'mic.rec_start {tr.id} beat=4.0 latency_ms=50 backing=false name="Vocal Sketch"').ok
        t = np.arange(sr, dtype=np.float32) / float(sr)
        sig = (0.30 * np.sin(2.0 * np.pi * 330.0 * t)).astype(np.float32)
        sig[4800] = 0.85
        mock.push_pcm(sig)
        deadline = time.monotonic() + 2.0
        while True:
            with studio.mic._lock:
                got = sum(c.shape[0] for c in studio.mic._chunks)
            if got >= sr or time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        assert got >= sr

        r_stop = studio.run_command("mic.rec_stop")
        assert r_stop.ok
        rid = str(r_stop.data["realization_id"])
        assert rid and r_stop.data["placed"] is True
        assert r_stop.data["trimmed_frames"] == 2400
        assert abs(float(r_stop.data["duration_sec"]) - 0.95) < 0.01

        rn = studio.controller.graph.get(rid)
        assert rn.kind == "realization"
        assert rn.payload["metrics"]["engine_id"] == "mic_record"
        wav_path = studio.controller.blob_store.path_for(rn.payload["audio_sha256"])
        assert wav_path.is_file()
        wav_arr, wav_sr = read_audio_file(wav_path)
        assert wav_sr == sr and wav_arr.shape == (sr - 2400, 2)

        # Clip placed at beat 4.0 on Track; `project.check` finds 0 missing blobs!
        tr_after = studio.controller.graph.get(tr.id)
        assert len(tr_after.payload["clips"]) == clips_before + 1
        placed_clip = tr_after.payload["clips"][-1]
        assert placed_clip["source_node_id"] == rid
        assert float(placed_clip["start_beat"]) == 4.0

        chk = studio.run_command("project.check")
        assert chk.ok and chk.data["missing_audio_blobs"] == []

        # POS-03: Undo removes placed clip; Redo restores it!
        assert studio.run_command("history.undo").ok
        assert len(studio.controller.graph.get(tr.id).payload["clips"]) == clips_before
        assert studio.run_command("history.redo").ok
        assert len(studio.controller.graph.get(tr.id).payload["clips"]) == clips_before + 1

        # Render headless GPU PNG of Track Editor + Live Mic Recorder Modal (`◉ Mic`) with active level meter
        assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok
        assert studio.run_command("mic.monitor on device=default").ok
        mock.push_pcm((0.45 * np.sin(2.0 * np.pi * 440.0 * t[:2048])).astype(np.float32))
        time.sleep(0.05)

        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_mic_modal", "kind": "button"})
            assert studio.show_mic_modal is True
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            blob = str(msgs)
            assert "Live Microphone / Audio Recorder" in blob
            assert "Mock Studio Condenser Mic" in blob
            Path("/tmp/wrk054_mic_modal.png").write_bytes(ui.render_png())

            # BUG-060 regression: NaN samples never poison meter; real click on `btn_mic_rec_toggle` starts recording & shows `Stop & Place`
            bad_blk = np.array([float("nan"), float("inf"), 0.25, -0.25], dtype=np.float32)
            mock.push_pcm(bad_blk)
            time.sleep(0.04)
            snap_nan = studio.mic.meter_snapshot()
            assert np.isfinite(snap_nan.peak) and np.isfinite(snap_nan.rms) and np.isfinite(snap_nan.peak_dbfs)

            ui.click(480, 433)
            assert studio.mic.is_recording is True
            msgs_rec = studio.notebook.build_update_messages()
            assert "Stop & Place" in str(msgs_rec)
            studio.run_command("mic.rec_stop")
    finally:
        studio.close()


def test_bug143_mic_take_records_and_lands_at_track_cursor_or_viewport(tmp_path: Path) -> None:
    """BUG-143: Mic recording honors `_tr_cursor_beat` (and visible `tr_left_beat` fallback) instead of throwing back to Beat 0."""
    import pytest
    from engine.mic_capture import LiveMicRecorder, MockAudioInputBackend
    from ui.gesso_app import GessoStudioApp

    gesso = _import_gesso()
    sr = 48000
    studio = GessoStudioApp(tmp_path / "bug143_mic_cursor", enable_audio=True, start_audio_device=False)
    try:
        studio.mic.close()
        mock = MockAudioInputBackend(sample_rate=sr)
        studio.mic = LiveMicRecorder(backend=mock, sample_rate=sr)
        assert studio.audio is not None
        # Simulate desktop backend where stopped `position_sec == 0.0`
        studio.audio._backend = "alsa"
        studio.audio.seek(0)
        studio.is_playing = False

        tr = studio._active_track()
        assert tr is not None and tr.is_editable
        tr_p = tr.payload_copy()
        tr_p["length_bars"] = 54
        tr_p["lanes"] = [{"lane_id": "lane_vocal", "label": "Eppi Laulu", "default_channel": "vocal"}]
        studio.controller.update_node(tr.id, {"payload": tr_p})
        assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok

        # 1. Place Track cursor at Bar 21 (`80.0` beats) while stopped -> Mic modal shows `Start: B21 (80b)`
        studio._tr_cursor_beat = 80.0
        studio.tr_left_beat = 72.0
        studio._tr_selected_lane_id = "lane_vocal"

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_mic_modal", "kind": "button"})
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            assert "Start: B21 (80b)" in str(msgs)
            Path("/tmp/bug143_mic_modal_1280.png").write_bytes(ui.render_png())

        # Start recording WITHOUT explicit `beat=` -> must start at 80.0 (NOT 0.0!) and seek backing audio to beat 80.0!
        r_start = studio.run_command(f"mic.rec_start {tr.id} lane=lane_vocal latency_ms=0 backing=true")
        assert r_start.ok
        assert float(r_start.data["start_beat"]) == pytest.approx(80.0)
        expected_sec = 80.0 * 60.0 / float(studio._get_bpm())
        assert abs(float(studio.audio.position_sec) - expected_sec) < 0.05

        t = np.arange(sr // 2, dtype=np.float32) / float(sr)
        mock.push_pcm((0.25 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32))
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with studio.mic._lock:
                if sum(c.shape[0] for c in studio.mic._chunks) >= sr // 2:
                    break
            time.sleep(0.01)

        r_stop = studio.run_command("mic.rec_stop")
        assert r_stop.ok and r_stop.data["placed"] is True
        assert float(r_stop.data["start_beat"]) == pytest.approx(80.0)

        tr_after = studio.controller.graph.get(tr.id)
        clip = tr_after.payload["clips"][-1]
        assert float(clip["start_beat"]) == pytest.approx(80.0)
        assert clip["lane_id"] == "lane_vocal"
        assert clip.get("channel") == "vocal"
        # Cursor stays anchored at 80.0 (does not throw user back to Beat 0!)
        assert float(studio._tr_cursor_beat) == pytest.approx(80.0)

        # 2. If `_tr_cursor_beat` is None but user scrolled to Bar 46 (`tr_left_beat = 180.0`), starts at 180.0!
        studio._tr_cursor_beat = None
        studio.tr_left_beat = 180.0
        r_start2 = studio.run_command(f"mic.rec_start {tr.id} lane=lane_vocal latency_ms=0 backing=false")
        assert r_start2.ok
        assert float(r_start2.data["start_beat"]) == pytest.approx(180.0)
        studio.run_command("mic.rec_stop")
    finally:
        studio.close()
