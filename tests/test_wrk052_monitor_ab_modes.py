"""FFT/RMS DSP, non-destructive bounce parity, and headless Gesso tests for `WRK-052` / `SPEC-045`:
Mixer Master A/B Monitoring Modes (`Mono` & `Laptop Sim`).
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from engine.audio_io import read_audio_file
from engine.live_audio import LiveAudioEngine
from engine.protocol import GuideSynthEngine
from ui.gesso_app import GessoStudioApp, _import_gesso


def _rms_db(arr: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(arr, dtype=np.float64))))
    return 20.0 * math.log10(max(rms, 1e-12))


def _render_tone_through_engine(
    pcm: np.ndarray,
    *,
    mono: bool = False,
    laptop: bool = False,
    sr: int = 48000,
) -> np.ndarray:
    with LiveAudioEngine(sample_rate=sr, fade_in=False) as eng:
        eng.set_monitor_mode(mono=mono, laptop=laptop)
        eng.publish_scene(channels=[{"key": "test", "audio": pcm.astype(np.float32), "gain_db": 0.0, "pan": 0.0}], start_frame=0)
        eng.playing = True
        # Render in realistic 512-frame blocks and drop initial 100 ms settling transient
        chunks = [eng.fill(512) for _ in range(int(len(pcm) // 512))]
        out = np.concatenate(chunks, axis=0)
        return out[int(0.10 * sr) :]


def test_pos01_mono_monitor_sums_lr_and_cancels_out_of_phase() -> None:
    sr = 48000
    n = sr // 2  # 0.5 s
    t = np.arange(n, dtype=np.float64) / sr
    tone = 0.5 * np.sin(2.0 * math.pi * 440.0 * t)

    # 1) Hard-left stereo tone collapses to identical L == R at half amplitude (-6.02 dB)
    hard_left = np.stack([tone, np.zeros_like(tone)], axis=-1)
    out_stereo = _render_tone_through_engine(hard_left, mono=False, laptop=False, sr=sr)
    out_mono = _render_tone_through_engine(hard_left, mono=True, laptop=False, sr=sr)

    assert np.max(np.abs(out_stereo[:, 0])) > 0.45
    assert np.max(np.abs(out_stereo[:, 1])) < 1e-5
    assert float(np.max(np.abs(out_mono[:, 0] - out_mono[:, 1]))) < 1e-5
    assert float(np.max(np.abs(out_mono[:, 0]))) == pytest.approx(0.25, abs=0.015)

    # 2) Pure out-of-phase stereo (L = +s, R = -s) cancels cleanly in Mono!
    anti_phase = np.stack([tone, -tone], axis=-1)
    out_cancel = _render_tone_through_engine(anti_phase, mono=True, laptop=False, sr=sr)
    assert _rms_db(out_cancel) < -60.0


def test_pos02_laptop_sim_hpf_presence_shelf_lpf_and_click_free_toggle() -> None:
    sr = 48000
    n = sr // 2
    t = np.arange(n, dtype=np.float64) / sr

    def _measure_gain_db(freq_hz: float) -> float:
        s = 0.35 * np.sin(2.0 * math.pi * freq_hz * t)
        stereo = np.stack([s, s], axis=-1)
        flat = _render_tone_through_engine(stereo, mono=False, laptop=False, sr=sr)
        lap = _render_tone_through_engine(stereo, mono=False, laptop=True, sr=sr)
        return _rms_db(lap) - _rms_db(flat)

    g_80 = _measure_gain_db(80.0)
    g_1000 = _measure_gain_db(1000.0)
    g_3500 = _measure_gain_db(3500.0)
    g_16000 = _measure_gain_db(16000.0)

    # 220 Hz 2nd-order Butterworth HPF attenuates 80 Hz strongly (>= 12 dB)
    assert g_80 <= -12.0, f"Expected <= -12 dB at 80 Hz, got {g_80:.2f} dB"
    # 2.5 kHz +4.5 dB presence shelf lifts 3.5 kHz noticeably above 1 kHz
    assert 2.5 <= (g_3500 - g_1000) <= 5.5, f"Expected +2.5..+5.5 dB presence lift at 3.5 kHz, got {g_3500 - g_1000:.2f} dB"
    # 11 kHz LPF rolls off 16 kHz relative to 3.5 kHz
    assert g_16000 < g_3500 - 4.0, f"Expected 16 kHz roll-off below 3.5 kHz, got {g_16000:.2f} vs {g_3500:.2f}"

    # Mid-stream live toggle (flat -> laptop -> flat) produces zero NaN/Inf and no hard step click
    s = 0.35 * np.sin(2.0 * math.pi * 440.0 * t)
    stereo = np.stack([s, s], axis=-1).astype(np.float32)
    with LiveAudioEngine(sample_rate=sr, fade_in=False) as eng:
        eng.publish_scene(channels=[{"key": "test", "audio": stereo, "gain_db": 0.0, "pan": 0.0}], start_frame=0)
        eng.playing = True
        b1 = eng.fill(512)
        eng.set_monitor_mode(mono=True, laptop=True)
        b2 = eng.fill(512)
        eng.set_monitor_mode(mono=False, laptop=False)
        b3 = eng.fill(512)
        cat = np.concatenate([b1, b2, b3], axis=0)
        assert np.all(np.isfinite(cat))
        max_step = float(np.max(np.abs(np.diff(cat, axis=0))))
        assert max_step < 0.08, f"Expected click-free transition, got max step {max_step:.4f}"


def test_pos03_pos04_neg01_non_destructive_export_and_gesso_master_strip_ui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = tmp_path / "projects" / "monitor_test"
    gesso = _import_gesso()
    with GessoStudioApp(
        proj_dir,
        engines={"guide_synth": GuideSynthEngine()},
        enable_audio=True,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        # Render & place a take so offline export has real audio
        r = studio.run_command("render.run phrase_piano voice_piano seed=7 engine=guide_synth")
        assert r.ok, r.error
        tid = r.data["node"]["id"]
        assert studio.run_command(f"track.add_clip track_song {tid} lane=lane_piano channel=piano beat=0").ok

        # Baseline flat-stereo offline WAV export
        wav_flat_p = tmp_path / "flat.wav"
        e_flat = studio.run_command(f"project.export mode=wav path={wav_flat_p}")
        assert e_flat.ok, e_flat.error
        pcm_flat, _ = read_audio_file(wav_flat_p)

        ver_before = studio.controller.graph.version
        undo_before = len(studio.bus._undo_labels)

        # NEG-01: Invalid arguments fail closed without mutating monitor state
        assert not studio.run_command("mixer.monitor bogus").ok
        assert not studio.run_command("mixer.monitor mono=maybe").ok
        assert studio.audio is not None
        assert studio.audio.monitor_mono is False and studio.audio.monitor_laptop is False

        # POS-04: Focus Mixer view in headless Gesso and toggle Mono & Laptop via Master strip clicks
        assert studio.run_command("focus.kind mix_board open_editor=true").ok
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_mon_mono" in wmap and "btn_mon_laptop" in wmap
            mr = wmap["btn_mon_mono"]["rect"]
            lr = wmap["btn_mon_laptop"]["rect"]
            assert mr[0] + mr[2] <= lr[0]

            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_mon_mono", "kind": "button"}))
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_mon_laptop", "kind": "button"}))
            assert studio.audio.monitor_mono is True
            assert studio.audio.monitor_laptop is True

            # Verify active amber reminder badge appears in rendered screen commands
            msgs2 = studio.notebook.build_update_messages()
            ui.apply(msgs2)
            scr_cmds = msgs2[-1]["doc"].get("screen_commands", [])
            assert any("MON: MONO+LAPTOP" in str(c.get("text", "")) for c in scr_cmds)
            Path("/tmp/wrk052_mixer_monitor_ab.png").write_bytes(ui.render_png())

        # POS-03: DAG untouched, zero Undo steps added, and offline export is BIT-EXACT identical!
        assert studio.controller.graph.version == ver_before
        assert len(studio.bus._undo_labels) == undo_before
        wav_mon_p = tmp_path / "while_mon.wav"
        e_mon = studio.run_command(f"project.export mode=wav path={wav_mon_p}")
        assert e_mon.ok, e_mon.error
        pcm_mon, _ = read_audio_file(wav_mon_p)
        assert pcm_mon.shape == pcm_flat.shape
        assert float(np.max(np.abs(pcm_mon - pcm_flat))) == 0.0

        # `mixer.monitor off` resets both cleanly
        assert studio.run_command("mixer.monitor off").ok
        assert studio.audio.monitor_mono is False and studio.audio.monitor_laptop is False
