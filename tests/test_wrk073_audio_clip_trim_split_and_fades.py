"""Tests for WRK-073 / SPEC-066: Non-Destructive Audio Clip Trim, Split & Micro-Crossfades.

Covers:
  - POS-01: Live playback (`ui/gesso/audio.py`) vs. offline bounce (`engine/runner_mix.py`) parity (Trap T03)
    plus `_live_fx_cache` invalidation when editing clip fades/trims
  - POS-02: Click-free `track.split_clip` micro-crossfades on raw audio/mic takes + ear-check WAV
  - POS-03: Track Timeline left/right edge-drag trimming, fade cycling, `reset=true` Undo & headless PNG
  - NEG-01: Fail-closed validation on negative/OOB trim and fade arguments
"""
from __future__ import annotations

from pathlib import Path
import shutil
import sys

import numpy as np
import pytest

from engine.audio_io import read_audio_file
from engine.mixer_dsp import extract_trimmed_faded_clip_segment
from ui.commands import CommandBus
from ui.server import StudioApp


def _make_tone_take(sr: int = 48000, dur_sec: float = 2.0, freq_hz: float = 440.0) -> np.ndarray:
    """Create a 2.0 s stereo 440 Hz tone with a leading 0.35 s quiet breath burst + steady tone."""
    n = int(round(dur_sec * sr))
    t = np.arange(n, dtype=np.float64) / float(sr)
    sig = 0.45 * np.sin(2.0 * np.pi * freq_hz * t)
    # Distinct higher-frequency marker in the first 0.4 s (leading breath / count-in to trim away)
    lead_n = int(round(0.4 * sr))
    sig[:lead_n] = 0.25 * np.sin(2.0 * np.pi * 1200.0 * t[:lead_n])
    return np.ascontiguousarray(np.stack([sig, sig * 0.92], axis=1), dtype=np.float32)


def test_spec066_pos01_live_vs_offline_trim_and_fade_parity(tmp_path: Path) -> None:
    """POS-01: Trimmed & faded audio clip produces identical audio in live playback & offline bounce (Trap T03)."""
    sr = 48000
    tone = _make_tone_take(sr, dur_sec=2.0, freq_hz=440.0)

    # 1. Verify canonical DSP ramp boundaries directly
    seg, fi_s, fo_s = extract_trimmed_faded_clip_segment(
        tone, sr, trim_start_sec=0.40, trim_end_sec=1.40, fade_in_sec=0.12, fade_out_sec=0.18
    )
    assert len(seg) == sr  # exact 1.00 s
    assert abs(fi_s - 0.12) < 1e-6 and abs(fo_s - 0.18) < 1e-6
    assert abs(float(seg[0, 0])) < 1e-5  # fade-in starts cleanly at 0
    assert abs(float(seg[-1, 0])) < 1e-5  # fade-out ends cleanly at 0
    # Midpoint stays untouched at full amplitude (~0.45)
    assert float(np.max(np.abs(seg[int(0.4 * sr) : int(0.6 * sr)]))) > 0.43

    # 2. Verify live Gesso Track playback vs offline `render_track()` bit-exact parity!
    gesso_py = Path.home() / "gesso" / "python"
    if not gesso_py.is_dir():
        pytest.skip("gesso python bindings not installed")
    if str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "parity_proj", enable_audio=True, start_audio_device=False, audio_fade_in=False)
    try:
        app = studio.controller
        sha, _ = app.blob_store.put_audio(tone, sr)
        app.graph.create_node(
            "realization",
            {"audio_sha256": sha, "sample_rate": sr, "duration_sec": "2.0", "metrics": {"engine_id": "mic_record"}},
            node_id="take_mic",
            name="Mic Vocal Take",
        )
        # Clear mixer FX on `piano` channel and set unity gain/pan so direct track vs live track match 1:1
        ch_p = app.graph.get("ch_piano")
        fx_id = str(ch_p.payload["fx_chain_node_id"])
        app.update_node(fx_id, {"payload": {"modules": [], "preset": ""}})
        app.update_node(str(ch_p.payload["gain_node_id"]), {"payload": {"value": "0", "unit": "dB"}})
        app.update_node(str(ch_p.payload["pan_node_id"]), {"payload": {"value": "0", "unit": "pan"}})
        ch_pl = ch_p.payload_copy()
        ch_pl["sends"] = []
        app.update_node("ch_piano", {"payload": ch_pl})
        master = app.graph.get("mix_master")
        app.update_node(str(master.payload["fx_chain_node_id"]), {"payload": {"modules": [], "preset": ""}})

        assert studio.run_command("track.add_clip track_song take_mic beat=0 channel=piano clip_id=c_mic").ok
        assert studio.run_command(
            "track.trim_clip track_song c_mic trim_start=0.40 trim_end=1.40 fade_in=0.12 fade_out=0.18"
        ).ok

        # Offline direct track render (`bounce_track`) AND mixer arrangement render (`render_track_against_mixer`)
        off_ex = app.runner.bounce_track(app.graph, "track_song", sample_rate=sr)
        off_pcm, _ = read_audio_file(off_ex.audio_path)
        mix_ex = app.runner.render_track_against_mixer(app.graph, "track_song", "mix_master", sample_rate=sr)
        mix_pcm, _ = read_audio_file(mix_ex.audio_path)

        # Live Gesso Track playback (`_sync_audio_for_track` + settle 40 ms host publish crossfade + headless `fill`)
        studio.run_command("view.focus track_song open_editor=true")
        assert studio._sync_audio_for_track(preserve_position=False)
        studio.audio.advancing = True
        studio.audio.playing = True
        studio.audio.fill(2400)  # settle 40 ms Gestate host publish crossfade
        studio.audio.seek(0)
        live_pcm = studio.audio.fill(len(off_pcm))

        n_cmp = min(len(off_pcm), len(mix_pcm), len(live_pcm), sr)
        max_diff_direct = float(np.max(np.abs(off_pcm[:n_cmp] - live_pcm[:n_cmp])))
        max_diff_mixer = float(np.max(np.abs(mix_pcm[:n_cmp] - live_pcm[:n_cmp])))
        assert max_diff_direct < 1e-4, f"Live vs Offline bounce_track mismatch (Trap T03): {max_diff_direct:.6f}"
        assert max_diff_mixer < 1e-4, f"Live vs Offline mixer bounce mismatch (Trap T03): {max_diff_mixer:.6f}"

        # Updating `fade_in` alone must invalidate live cache and audibly change onset ramp!
        assert studio.run_command("track.trim_clip track_song c_mic fade_in=0.45").ok
        assert studio._sync_audio_for_track(preserve_position=False)
        studio.audio.fill(2400)
        studio.audio.seek(0)
        live_slow = studio.audio.fill(int(0.25 * sr))
        rms_fast = float(np.sqrt(np.mean(live_pcm[: int(0.15 * sr)] ** 2)))
        rms_slow = float(np.sqrt(np.mean(live_slow[: int(0.15 * sr)] ** 2)))
        assert rms_slow < rms_fast * 0.55, f"Expected slower fade_in to soften onset ({rms_slow:.4f} vs {rms_fast:.4f})"
    finally:
        studio.close()


def test_spec066_pos02_split_audio_clip_with_micro_crossfade_and_earcheck(tmp_path: Path) -> None:
    """POS-02: Splitting a continuous audio clip applies smooth 10 ms micro-crossfades with zero click."""
    sr = 48000
    tone = _make_tone_take(sr, dur_sec=2.0, freq_hz=440.0)
    app = StudioApp(tmp_path / "split_proj")
    bus = CommandBus(app)
    sha, _ = app.blob_store.put_audio(tone, sr)
    app.graph.create_node(
        "realization",
        {"audio_sha256": sha, "sample_rate": sr, "duration_sec": "2.0", "metrics": {"engine_id": "mic_record"}},
        node_id="take_tone",
        name="Continuous Tone",
    )
    assert bus.execute("track.add_clip track_song take_tone beat=0 channel=piano clip_id=c_tone").ok

    # Trim leading 0.40s count-in + fade-in, then split cleanly at beat=1.5 with 15 ms crossfade
    assert bus.execute("track.trim_clip track_song c_tone trim_start=0.40 fade_in=0.05 fade_out=0.08").ok
    r_sp = bus.execute("track.split_clip track_song c_tone beat=1.5 crossfade=0.015")
    assert r_sp.ok, r_sp.error
    clips = app.graph.get("track_song").payload["clips"]
    assert len(clips) == 2
    left_cl, right_cl = clips[0], clips[1]
    assert abs(float(left_cl["trim_end_sec"]) - 1.15) < 1e-4
    assert abs(float(left_cl["fade_out_sec"]) - 0.015) < 1e-4
    assert abs(float(right_cl["trim_start_sec"]) - 1.15) < 1e-4
    assert abs(float(right_cl["fade_in_sec"]) - 0.015) < 1e-4
    assert abs(float(right_cl["fade_out_sec"]) - 0.08) < 1e-4

    # Render offline and verify zero sample-to-sample click spike at the 0.75 s split seam!
    ex = app.runner.bounce_track(app.graph, "track_song", sample_rate=sr)
    pcm, _ = read_audio_file(ex.audio_path)
    seam = int(round(0.75 * sr))
    window = pcm[max(0, seam - 1024) : min(len(pcm), seam + 1024), 0]
    max_step = float(np.max(np.abs(np.diff(window))))
    # Smooth 440 Hz @ 48 kHz max sample delta is ~0.026; a hard cut click would jump > 0.35!
    assert max_step < 0.06, f"Detected click discontinuity at split seam: max_step={max_step:.4f}"
    shutil.copy2(ex.audio_path, Path("/tmp/wrk073_trim_split_earcheck.wav"))


def test_spec066_pos03_and_neg01_edge_drag_trim_fades_ui_and_fail_closed(tmp_path: Path) -> None:
    """POS-03 & NEG-01: Track edge-drag trimming, fade cycling, reset Undo, fail-closed checks & visual PNG."""
    sr = 48000
    tone = _make_tone_take(sr, dur_sec=4.0, freq_hz=330.0)
    app = StudioApp(tmp_path / "neg_proj")
    bus = CommandBus(app)
    sha, _ = app.blob_store.put_audio(tone, sr)
    app.graph.create_node(
        "realization",
        {"audio_sha256": sha, "sample_rate": sr, "duration_sec": "4.0", "metrics": {"engine_id": "mic_record"}},
        node_id="take_4s",
        name="Acoustic Mic",
    )
    assert bus.execute("track.add_clip track_song take_4s beat=1 channel=piano clip_id=c_mic4").ok

    # NEG-01: Fail-closed invalid trims & fades
    assert not bus.execute("track.trim_clip track_song c_mic4 trim_start=-0.2").ok
    assert not bus.execute("track.trim_clip track_song c_mic4 trim_start=2.0 trim_end=1.5").ok
    assert not bus.execute("track.trim_clip track_song c_mic4 trim_end=99.0").ok
    assert not bus.execute("track.trim_clip track_song c_mic4 fade_in=-0.1").ok
    assert not bus.execute("track.split_clip track_song c_mic4 beat=3.0 crossfade=2.0").ok

    # POS-03: Reset trim/fades restores defaults in 1 Undo step
    assert bus.execute("track.trim_clip track_song c_mic4 trim_start=0.5 trim_end=3.0 fade_in=0.2 fade_out=0.3").ok
    assert bus.execute("track.trim_clip track_song c_mic4 reset=true").ok
    cl_r = app.graph.get("track_song").payload["clips"][0]
    assert float(cl_r["trim_start_sec"]) == 0.0
    assert "trim_end_sec" not in cl_r and "fade_in_sec" not in cl_r and "fade_out_sec" not in cl_r
    assert bus.execute("history.undo").ok
    assert abs(float(app.graph.get("track_song").payload["clips"][0]["trim_start_sec"]) - 0.5) < 1e-4

    # Headless Gesso Track Timeline edge-drag trim + visual PNG inspection
    gesso_py = Path.home() / "gesso" / "python"
    if not gesso_py.is_dir():
        pytest.skip("gesso python bindings not installed")
    if str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))
    import gesso
    from ui.gesso_app import GessoStudioApp
    from ui.gesso.shared import TR_LANE_W

    studio = GessoStudioApp(tmp_path / "ui_trim_proj", enable_audio=False, start_audio_device=False)
    try:
        sha2, _ = studio.controller.blob_store.put_audio(tone, sr)
        studio.controller.graph.create_node(
            "realization",
            {"audio_sha256": sha2, "sample_rate": sr, "duration_sec": "4.0", "metrics": {"engine_id": "mic_record"}},
            node_id="take_ui",
            name="Mic Guitar",
        )
        assert studio.run_command("track.add_clip track_song take_ui beat=1 channel=piano clip_id=c_ui").ok
        studio.run_command("view.focus track_song open_editor=true")
        studio._tr_selected_clip_ids = {"c_ui"}

        with gesso.HeadlessSession(studio.notebook, 1280, 760, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            # Simulate left-edge drag right by +1.0 beat (`start_beat`: 1 -> 2, `trim_start_sec`: 0 -> 0.5 s @ 120 BPM)
            px_b = studio.tr_px_per_beat
            left_edge_lx = TR_LANE_W + (1.0 - studio.tr_left_beat) * px_b + 2.0
            studio._handle_track_pointer_down(studio.notebook.ctx, left_edge_lx, 20.0, "left", 0.0, 0.0)
            assert studio._tr_drag is not None and studio._tr_drag["kind"] == "trim_left"
            studio._handle_track_pointer_move(studio.notebook.ctx, left_edge_lx + 1.0 * px_b, 20.0)
            studio._tr_drag = None
            cl_after_l = studio.controller.graph.get("track_song").payload["clips"][0]
            assert abs(float(cl_after_l["start_beat"]) - 2.0) < 1e-4
            assert abs(float(cl_after_l["trim_start_sec"]) - 0.5) < 1e-4

            # Simulate right-edge drag left by -1.0 beat (`trim_end_sec`: 4.0 -> 3.5 s)
            right_edge_lx = TR_LANE_W + (9.0 - studio.tr_left_beat) * px_b - 2.0
            studio._handle_track_pointer_down(studio.notebook.ctx, right_edge_lx, 20.0, "left", 0.0, 0.0)
            assert studio._tr_drag is not None and studio._tr_drag["kind"] == "trim_right"
            studio._handle_track_pointer_move(studio.notebook.ctx, right_edge_lx - 1.0 * px_b, 20.0)
            studio._tr_drag = None
            cl_after_r = studio.controller.graph.get("track_song").payload["clips"][0]
            assert abs(float(cl_after_r["trim_end_sec"]) - 3.5) < 1e-4

            # Click Fade In & Fade Out cycle buttons and capture visual PNG!
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_tr_fade_in", "kind": "button"})
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_tr_fade_in", "kind": "button"})
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_tr_fade_out", "kind": "button"})
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_tr_fade_out", "kind": "button"})
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_tr_fade_out", "kind": "button"})
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk073_track_trim_fades.png").write_bytes(ui.render_png())
    finally:
        studio.close()


def test_bug122_track_single_clip_bar_keeps_fade_in_fade_out_visible(tmp_path: Path) -> None:
    """BUG-122: Selecting a single audio clip hides the Lane Inspector row and keeps Fade In / Fade Out / Trim visible."""
    from engine.protocol import GuideSynthEngine
    from ui.gesso_app import GessoStudioApp, _import_gesso

    gesso = _import_gesso()
    with GessoStudioApp(
        tmp_path / "bug122_proj",
        engines={"guide_synth": GuideSynthEngine()},
        enable_audio=False,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        r1 = studio.run_command("render.run phrase_piano voice_piano seed=1", toast=False)
        r2 = studio.run_command("render.run phrase_piano voice_piano seed=2", toast=False)
        assert r1.ok and r2.ok
        tid = str(r1.data["node"]["id"])
        assert studio.run_command(f"track.add_clip track_song {tid} lane=lane_piano channel=piano beat=0", toast=False).ok
        cid = studio.controller.graph.get("track_song").payload["clips"][-1]["clip_id"]
        assert studio.run_command(f"track.trim_clip track_song {cid} fade_in=0.25 fade_out=0.5", toast=False).ok
        assert studio.run_command("view.focus track_song open_editor=true", toast=False).ok
        studio._tr_selected_clip_ids = {cid}
        studio._tr_clipboard = {"clips": [], "autos": []}

        for w, h in ((1280, 720), (1024, 720)):
            with gesso.HeadlessSession(studio.notebook, w, h, software=True) as ui:
                msgs = studio.notebook.build_update_messages()
                ui.apply(msgs)
                wmap = {wd["id"]: wd for wd in msgs[-1]["doc"]["widgets"]}
                assert "tr_lane_label_in" not in wmap  # Lane Inspector yields cleanly when clip is selected
                for req_id in ("btn_tr_make_section", "btn_tr_fade_in", "btn_tr_fade_out", "btn_tr_reset_trim", "btn_play_take"):
                    assert req_id in wmap, f"{req_id} missing at {w}x{h}"
                assert wmap["btn_tr_fade_out"]["rect"][0] + wmap["btn_tr_fade_out"]["rect"][2] < wmap["btn_play_take"]["rect"][0]
                if w >= 1280:
                    assert wmap["btn_tr_make_section"]["label"] == "⊞ Section"

        # Clicking empty lane / clearing clip selection restores the Lane Inspector cleanly
        studio._tr_selected_clip_ids.clear()
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            msgs_l = studio.notebook.build_update_messages()
            ui.apply(msgs_l)
            wmap_l = {wd["id"]: wd for wd in msgs_l[-1]["doc"]["widgets"]}
            assert "tr_lane_label_in" in wmap_l

