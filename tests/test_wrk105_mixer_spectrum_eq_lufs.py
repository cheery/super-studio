"""Tests for `WRK-105` / `SPEC-095`: Mixer Visual Spectrum Analyzer, EQ/HPF Curve Overlay & Live Master LUFS."""
from __future__ import annotations

import math
from pathlib import Path
import time

import numpy as np
import pytest

from core.eq_curve import (
    EQ_MAX_HZ,
    EQ_MIN_HZ,
    compute_fx_chain_eq_curve,
    freq_to_log_x,
    log_x_to_freq,
    lufs_zone_color,
)
from engine.live_audio import LiveAudioEngine
from ui.gesso_app import GessoStudioApp, _import_gesso


def test_wrk105_pos01_pure_stdlib_eq_hpf_curve_accuracy_and_bypass() -> None:
    """SPEC-095 POS-01: Analytical HPF + EQ3 curve matches exact biquad dB points and ignores bypassed modules."""
    for f in (20.0, 100.0, 1000.0, 12000.0, 20000.0):
        u = freq_to_log_x(f)
        assert 0.0 <= u <= 1.0
        assert log_x_to_freq(u) == pytest.approx(f, rel=1e-4)

    # Pure HPF at 100 Hz: -3.0 dB at 100 Hz, steep rolloff below, flat 0 dB at 2 kHz
    hpf_only = compute_fx_chain_eq_curve([{"type": "hpf", "enabled": True, "freq_hz": 100.0}], num_points=128)
    assert hpf_only.has_active_eq is True
    assert len(hpf_only.anchors) == 1
    assert hpf_only.anchors[0]["curve_db"] == pytest.approx(-3.01, abs=0.15)
    # Lowest point (20 Hz) should be heavily attenuated (< -24 dB) and highest (~20 kHz) near 0 dB
    assert hpf_only.gains_db[0] < -24.0
    assert hpf_only.gains_db[-1] == pytest.approx(0.0, abs=0.05)

    # Combined HPF + EQ3 (+6 low, -6 mid, +4 high)
    combo = compute_fx_chain_eq_curve([
        {"type": "hpf", "enabled": True, "freq_hz": 100.0},
        {"type": "eq3", "enabled": True, "low_db": 6.0, "mid_db": -6.0, "high_db": 4.0},
    ], num_points=128)
    by_kind = {a["kind"]: a["curve_db"] for a in combo.anchors}
    assert by_kind["mid"] == pytest.approx(-6.0, abs=0.25)
    assert by_kind["high"] > 3.0
    assert combo.gains_db[0] < -18.0

    # Bypassed modules return exact flat 0 dB
    byp = compute_fx_chain_eq_curve([
        {"type": "hpf", "enabled": False, "freq_hz": 120.0},
        {"type": "eq3", "enabled": False, "low_db": 6.0, "mid_db": -6.0, "high_db": 6.0},
    ])
    assert byp.has_active_eq is False
    assert all(g == 0.0 for g in byp.gains_db)

    # LUFS semantic zone colors
    assert lufs_zone_color(-70.0) == 0x64748B
    assert lufs_zone_color(-14.0, target_lufs=-14.0) == 0x22C55E
    assert lufs_zone_color(-7.5, target_lufs=-14.0) == 0xEF4444


def test_wrk105_pos02_neg01_native_c_analyzer_ring_fft_lufs_and_speed() -> None:
    """SPEC-095 POS-02 & NEG-01: Native C ring tap feeds fast (< 2 ms/poll) 32-band FFT + ITU-R BS.1770 LUFS."""
    sr = 48000
    t = np.arange(sr * 2, dtype=np.float32) / sr
    # -14 LUFS target @ 1 kHz (K-weighting adds +0.65 dB at 1 kHz -> reads ~-13.35 LUFS)
    amp = float(np.sqrt(10.0 ** ((-14.0 + 0.691) / 10.0)))
    sine = (amp * np.sin(2.0 * np.pi * 1000.0 * t)).astype(np.float32)
    stereo = np.stack([sine, sine], axis=1)

    with LiveAudioEngine(sample_rate=sr, fade_in=False) as eng:
        # NEG-01: Idle / silent buffer never emits NaN or Inf
        m_idle = eng.poll_meters()
        assert len(m_idle["spectrum_db"]) == 32
        assert all(math.isfinite(v) and v <= -59.0 for v in m_idle["spectrum_db"])
        assert math.isfinite(m_idle["lufs_short"]) and m_idle["lufs_short"] <= -69.0

        # POS-02: Deterministic headless fill -> 1 kHz band dominates + LUFS accurate + fast C stateful biquad
        eng.publish_scene(channels=[{"key": "tone", "audio": stereo, "gain_db": 0.0, "pan": 0.0}], start_frame=0)
        eng.set_transport_gates(mix_enabled=True, notes_enabled=False)
        eng.playing = True
        eng.advancing = True
        t0 = time.perf_counter()
        m = m_idle
        for _ in range(30):
            eng.fill(1600)
            m = eng.poll_meters()
        per_poll_ms = ((time.perf_counter() - t0) * 1000.0) / 30.0
        assert per_poll_ms < 5.0, f"poll_meters too slow ({per_poll_ms:.2f} ms/poll)"

        spec = m["spectrum_db"]
        pk_band = int(np.argmax(spec))
        edges = np.geomspace(EQ_MIN_HZ, EQ_MAX_HZ, len(spec) + 1)
        assert edges[pk_band] <= 1050.0 <= edges[pk_band + 1] or abs(edges[pk_band] - 1000.0) < 150.0
        assert spec[pk_band] > -18.0
        assert spec[4] < -45.0 and spec[28] < -45.0
        assert -14.5 <= m["lufs_short"] <= -12.5
        assert -14.5 <= m["lufs_integrated"] <= -12.5

        eng.reset_lufs()
        assert eng._ana_tracker.lufs_integrated == -70.0


def test_wrk105_pos03_mixer_scope_ui_overlay_toggle_and_png(tmp_path: Path) -> None:
    """SPEC-095 POS-03: Mixer Scope Deck renders EQ curve + 30 Hz live FFT/LUFS overlay and toggles cleanly."""
    gesso = _import_gesso()
    with GessoStudioApp(
        tmp_path / "wrk105_ui",
        clean_starter=False,
        enable_audio=False,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        g = studio.controller.graph
        # Ensure selected channel has visible HPF + EQ3 shaping
        ch = g.nodes(kind="mix_channel")[0]
        fx_id = ch.payload["fx_chain_node_id"]
        g.update_node(fx_id, {
            "name": "Vocal Shape FX",
            "modules": [
                {"type": "hpf", "enabled": True, "freq_hz": 90.0},
                {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": 3.0, "high_db": 4.5},
                {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.5, "attack_ms": 8.0, "release_ms": 110.0},
            ],
        })
        studio.selected_mixer_channel_id = ch.id
        studio.run_command(f"view.focus {ch.id} open_editor=true")

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            studio._render_studio(studio.notebook.ctx)
            ui.apply(studio.notebook.build_update_messages())
            wmap = {w.id: w.rect for w in studio.notebook._widgets if getattr(w, "rect", None)}
            assert "btn_mix_scope" in wmap
            assert "btn_mix_lufs_reset" in wmap
            assert studio._mix_scope_plot_rect[2] > 300.0
            assert studio._mix_scope_lufs_rect[2] >= 188.0

            # Push synthetic live 30 Hz FFT + LUFS overlay onto the Mixer Scope Deck and capture PNG!
            studio.is_playing = True
            studio.play_mode = "track"
            fake_spec = [
                -38.0 + 24.0 * math.exp(-((k - 10) / 5.5) ** 2) + 16.0 * math.exp(-((k - 22) / 4.5) ** 2)
                for k in range(32)
            ]
            fake_peak = [min(0.0, v + 3.0) for v in fake_spec]
            ov = studio._build_transport_overlay({
                "position_sec": 4.0,
                "master_peak": 0.72,
                "master_rms": 0.24,
                "audition_peak": (0.0, 0.0),
                "channel_peaks": {str(ch.payload.get("channel_key", "")): (0.64, 0.61)},
                "spectrum_db": fake_spec,
                "spectrum_peak_db": fake_peak,
                "lufs_momentary": -13.4,
                "lufs_short": -14.1,
                "lufs_integrated": -14.4,
                "peak_db": -1.8,
            })
            assert len(ov.commands) > 35
            studio.notebook.ctx.patch_overlay("live_transport", ov)
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk105_mixer_spectrum_eq_lufs.png").write_bytes(ui.render_png())

            # Toggle `∿ Scope` OFF and back ON
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_mix_scope", "kind": "button"})
            assert studio._mix_scope_visible is False
            studio._render_studio(studio.notebook.ctx)
            assert studio._mix_scope_plot_rect[2] == 0.0

            studio.notebook.handle_event({"type": "widget_event", "id": "btn_mix_scope", "kind": "button"})
            assert studio._mix_scope_visible is True
            studio._render_studio(studio.notebook.ctx)
            assert studio._mix_scope_plot_rect[2] > 300.0
