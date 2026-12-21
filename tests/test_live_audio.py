"""Offline & headless tests for Super Studio's Gestate zero-GIL live audio engine (`SPEC-014` Phase 1)."""
from __future__ import annotations

import os
from pathlib import Path
import sys

import numpy as np
import pytest

from engine.live_audio import LiveAudioEngine, db_to_linear, midi_to_hz


def _sine_stereo(freq_hz: float, dur_sec: float, sr: int = 48000, amp: float = 0.5) -> np.ndarray:
    t = np.arange(int(round(dur_sec * sr)), dtype=np.float64) / sr
    s = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    return np.stack([s, s], axis=-1)


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x.astype(np.float64)))))


def test_stem_mixer_automation_fade_live_fader_mute_solo_and_meters() -> None:
    sr = 48000
    dur = 2.0
    n = int(dur * sr)
    piano = _sine_stereo(220.0, dur, sr=sr, amp=0.6)
    vocal = _sine_stereo(440.0, dur, sr=sr, amp=0.4)

    # Linear Fade Out on piano from 0 dB -> -18 dB across 2 seconds
    auto_db = np.linspace(0.0, -18.0, n, dtype=np.float32)
    auto_gain = np.power(10.0, auto_db / 20.0).astype(np.float32)

    with LiveAudioEngine(sample_rate=sr, fade_in=False) as eng:
        eng.publish_scene(
            channels=[
                {"key": "piano", "audio": piano, "auto_gain": auto_gain},
                {"key": "vocal", "audio": vocal, "muted": True},
            ],
            start_frame=0,
        )
        # Render full 2s in 256-frame blocks
        out = eng.fill(n)
        assert out.shape == (n, 2)
        assert np.all(np.isfinite(out))

        rms_start = _rms(out[4800:14400])
        rms_end = _rms(out[-14400:-4800])
        assert rms_start > rms_end * 4.0, f"expected >4x fade drop: start={rms_start}, end={rms_end}"

        meters = eng.poll_meters()
        assert meters["master_peak"] > 0.05
        assert meters["master_rms"] > 0.01
        assert len(meters["bands"]) == 8
        assert max(meters["bands"]) > 0.01
        assert meters["channel_peaks"]["piano"][0] > 0.05
        assert meters["channel_peaks"]["vocal"][0] == 0.0  # muted!

        # Seek back to 0, remove automation, and verify live -12 dB fader drag (~0.25x RMS, click-free)
        eng.publish_scene(
            channels=[
                {"key": "piano", "audio": piano},
                {"key": "vocal", "audio": vocal},
            ],
            start_frame=0,
        )
        eng.set_channel_mute("vocal", True)
        _ = eng.fill(2400)  # allow 40 ms publish crossfade from previous faded-out slot to finish
        blk_0db = eng.fill(4800)
        eng.set_channel_gain_db("piano", -12.0)
        blk_trans = eng.fill(4800)
        blk_minus12 = eng.fill(4800)

        ratio = _rms(blk_minus12) / max(1e-6, _rms(blk_0db))
        assert 0.22 <= ratio <= 0.29, f"expected ~0.25 (-12 dB), got {ratio:.4f}"
        max_jump = float(np.max(np.abs(np.diff(blk_trans[:, 0]))))
        assert max_jump < 0.08, f"click detected during fader drag: max_jump={max_jump}"

        # Solo vocal (even while piano is unmuted) -> only vocal sounds
        eng.set_channel_mute("vocal", False)
        eng.set_channel_solo("vocal", True)
        _ = eng.fill(2400)  # settle 5 ms smoother
        _ = eng.poll_meters()
        _ = eng.fill(2400)
        m_solo = eng.poll_meters()
        assert m_solo["channel_peaks"]["vocal"][0] > 0.1
        assert m_solo["channel_peaks"]["piano"][0] < 0.01


def test_click_free_publish_crossfade_across_slot_hot_swap() -> None:
    sr = 48000
    a = _sine_stereo(220.0, 1.0, sr=sr, amp=0.5)
    b = _sine_stereo(330.0, 1.0, sr=sr, amp=0.5)

    with LiveAudioEngine(sample_rate=sr, fade_ms=40, fade_in=False) as eng:
        eng.publish_scene(channels=[{"key": "pad", "audio": a}], start_frame=0)
        pre = eng.fill(4800)
        eng.publish_scene(channels=[{"key": "pad", "audio": b}], start_frame=4800)
        xfade = eng.fill(4800)
        joined = np.concatenate([pre[-256:], xfade], axis=0)
        max_delta = float(np.max(np.abs(np.diff(joined[:, 0]))))
        assert max_delta < 0.08, f"crossfade pop detected: max_delta={max_delta}"
        assert _rms(xfade) > 0.1


def test_audition_synth_scheduled_melody_and_sounding_while_paused() -> None:
    sr = 48000
    notes = [
        {"start_beat": 0.0, "duration_beats": 0.5, "pitch": 69, "velocity": 0.9},  # A4 = 440 Hz
        {"start_beat": 0.5, "duration_beats": 0.5, "pitch": 73, "velocity": 0.85},
    ]

    with LiveAudioEngine(sample_rate=sr, fade_in=False) as eng:
        eng.publish_scene(notes=notes, bpm=120.0, start_frame=0)
        pcm = eng.fill(sr // 2)  # 0.5 s = 1 beat at 120 BPM
        assert _rms(pcm) > 0.05

        # Dominant frequency of first note (A4) must be ~440 Hz
        seg = pcm[2000:10192, 0]
        freqs = np.fft.rfftfreq(len(seg), 1.0 / sr)
        mag = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
        peak_hz = float(freqs[int(np.argmax(mag))])
        assert abs(peak_hz - midi_to_hz(69)) < 15.0, f"expected ~440 Hz, got {peak_hz:.1f} Hz"

        # Now hold transport (`advancing = False`, `playing = True`) & fire instant audition note (E5 = 659.25 Hz)
        eng.publish_scene(notes=[], start_frame=0)
        eng.advancing = False
        pos_before = eng.position
        eng.audition_note(76, velocity=0.9, duration_sec=0.3)
        aud = eng.fill(sr // 4)
        assert eng.position == pos_before, "held transport position must not advance while auditioning"
        assert _rms(aud) > 0.03
        seg2 = aud[2000:10192, 0]
        freqs2 = np.fft.rfftfreq(len(seg2), 1.0 / sr)
        mag2 = np.abs(np.fft.rfft(seg2 * np.hanning(len(seg2))))
        peak_hz2 = float(freqs2[int(np.argmax(mag2))])
        assert abs(peak_hz2 - midi_to_hz(76)) < 15.0, f"expected ~659 Hz, got {peak_hz2:.1f} Hz"


def test_gestate_host_tap_captures_exact_sink_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    sr = 48000
    tap_len = 4096
    monkeypatch.setenv("GESTATE_HOST_TAP", str(tap_len))

    tone = _sine_stereo(330.0, 0.5, sr=sr, amp=0.5)
    with LiveAudioEngine(sample_rate=sr, fade_in=False) as eng:
        eng.publish_scene(channels=[{"key": "lead", "audio": tone}], start_frame=0)
        with open(os.devnull, "wb") as sink:
            written = eng.run_to_fd(sink.fileno(), tap_len)
        assert written == tap_len
        tapped = eng.read_tap()
        assert tapped.shape == (tap_len, 2)
        assert np.all(np.isfinite(tapped))
        assert _rms(tapped) > 0.25


def test_gesso_v3_headless_session_coupled_with_gestate_live_audio() -> None:
    """Cross-repo smoke test: Gesso v3 HeadlessSession + Gestate LiveAudioEngine end-to-end."""
    gesso_py = Path.home() / "gesso" / "python"
    if not gesso_py.is_dir():
        pytest.skip("sibling ~/gesso not present")
    if str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))

    import gesso  # type: ignore[import-not-found]

    sr = 48000
    notes = [{"start_beat": 0.0, "duration_beats": 1.0, "pitch": 69, "velocity": 0.9}]

    with LiveAudioEngine(sample_rate=sr, fade_in=False) as audio:
        audio.publish_scene(notes=notes, bpm=120.0, start_frame=0)

        app = gesso.Notebook(
            title="Super Studio Phase 0+1 Smoke",
            shell_policy=gesso.ShellPolicy(
                show_hud=False,
                show_minimap=False,
                camera_pan=False,
                camera_zoom=False,
                escape_exits=False,
                default_hotkeys=False,
                idle_fps=0,
            ),
        )
        app.ctx.state["playing"] = False

        @app.on_event("key")
        def _on_key(ctx: object, ev: dict[str, object]) -> None:
            if ev.get("key") == "Space":
                ctx.state["playing"] = not bool(ctx.state["playing"])  # type: ignore[attr-defined]
                if ctx.state["playing"]:  # type: ignore[attr-defined]
                    pcm = audio.fill(sr // 4)
                    assert _rms(pcm) > 0.04
                    meters = audio.poll_meters()
                    ov = gesso.ScreenCanvas()
                    ph_x = 40.0 + meters["position_sec"] * 200.0
                    ov.rounded_rect(ph_x, 40, 4, 240, fill=gesso.Color.from_hex(0x22D3EE))
                    ov.rounded_rect(
                        520,
                        280 - meters["master_peak"] * 200.0,
                        24,
                        max(4.0, meters["master_peak"] * 200.0),
                        fill=gesso.Color.from_hex(0x22C55E),
                    )
                    ctx.patch_overlay("live_transport", ov)  # type: ignore[attr-defined]

        @app.render
        def _render(ctx: object) -> None:
            ctx.screen.rounded_rect(  # type: ignore[attr-defined]
                20, 20, 600, 300, corner_radius=8, fill=gesso.Color.from_hex(0x0F172A)
            )

        with gesso.HeadlessSession(app, 640, 360, software=True) as ui:
            ui.key("Space")
            st = ui.inspect()
            assert app.ctx.state["playing"] is True
            assert "live_transport" in st["overlay_layers"]
            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
