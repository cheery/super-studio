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


def test_bug035_live_phrase_preview_follows_edits_and_phrase_switches(tmp_path: Path) -> None:
    """BUG-035: Live phrase preview must immediately follow edits, undo, bar/BPM changes, and phrase switches without restart."""
    from ui.gesso_app import GessoStudioApp

    def _dominant_hz(pcm: np.ndarray, sr: int = 48000) -> float:
        seg = pcm[:, 0]
        freqs = np.fft.rfftfreq(len(seg), 1.0 / sr)
        mag = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
        return float(freqs[int(np.argmax(mag))])

    sr = 48000
    with GessoStudioApp(tmp_path / "proj", enable_audio=True, start_audio_device=False) as app:
        assert app.audio is not None
        # Create Phrase A (2 bars, sustained A4 = 440 Hz) and Phrase B (2 bars, sustained C5 = 523.25 Hz)
        r_a = app.run_command('phrase.create name="Phrase A" bars=2', toast=False)
        assert r_a.ok
        pid_a = str(r_a.data["node"]["id"])
        assert app.run_command(f"note.add {pid_a} beat=0 dur=8 pitch=69 vel=110", toast=False).ok

        r_b = app.run_command('phrase.create name="Phrase B" bars=2', toast=False)
        assert r_b.ok
        pid_b = str(r_b.data["node"]["id"])
        assert app.run_command(f"note.add {pid_b} beat=0 dur=8 pitch=72 vel=110", toast=False).ok

        # Focus Phrase A and start live phrase preview
        assert app.run_command(f"focus {pid_a} open_editor=true", toast=False).ok
        assert app.run_command("transport.play melody", toast=False).ok
        assert app.is_playing and app.play_mode == "melody"

        pcm_a = app.audio.fill(sr // 2)  # 0.5 s = beat 1.0 at 120 BPM
        hz_a = _dominant_hz(pcm_a[4000:12192], sr)
        assert abs(hz_a - midi_to_hz(69)) < 15.0, f"expected A4 ~440 Hz, got {hz_a:.1f} Hz"

        # 1. Mid-note transpose (+7 st -> E5 = 659.25 Hz) WITHOUT stopping playback!
        pos_before_edit = app.audio.position
        assert app.run_command(f"note.transpose {pid_a} indices=0 semitones=7", toast=False).ok
        assert app.is_playing
        assert app.audio.position >= pos_before_edit, "in-place edit should preserve playhead position"
        _ = app.audio.fill(3200)  # allow 40 ms click-free crossfade to complete
        pcm_e = app.audio.fill(sr // 4)
        hz_e = _dominant_hz(pcm_e[1000:9192], sr)
        assert abs(hz_e - midi_to_hz(76)) < 15.0, f"expected live E5 ~659 Hz after edit, got {hz_e:.1f} Hz"

        # 2. Undo mid-playback -> immediately reverts audio back to A4 (~440 Hz)!
        assert app.run_command("history.undo", toast=False).ok
        _ = app.audio.fill(3200)
        pcm_undo = app.audio.fill(sr // 4)
        hz_undo = _dominant_hz(pcm_undo[1000:9192], sr)
        assert abs(hz_undo - midi_to_hz(69)) < 15.0, f"expected live A4 ~440 Hz after undo, got {hz_undo:.1f} Hz"

        # 3. Advance past 1 bar (2.0 s @ 120 BPM) then shorten Phrase A to 1 bar -> playhead wraps cleanly on next block!
        _ = app.audio.fill(sr * 2)
        assert app.audio.position >= sr * 2
        assert app.run_command(f"phrase.set_bars {pid_a} 1", toast=False).ok
        _ = app.audio.fill(256)  # host.c applies lock-free seek/publish at next block boundary
        assert app.audio.position < sr * 2, "shortening phrase must wrap playhead inside new loop length"

        # 4. Change project BPM mid-playback (120 -> 180) -> playhead scales cleanly to stay on beat!
        pos_120 = app.audio.position
        assert app.run_command("node.set #project.bpm 180", toast=False).ok
        assert app.is_playing
        _ = app.audio.fill(256)
        expected_180 = int(round(pos_120 * (120.0 / 180.0))) % int(round(4.0 * 60.0 / 180.0 * sr)) + 256
        assert abs(app.audio.position - expected_180) <= 4

        # 5. Switch focus to Phrase B on screen WITHOUT stopping playback -> immediately plays C5 (~523 Hz) from beat 0!
        assert app.run_command(f"focus {pid_b} open_editor=true", toast=False).ok
        assert app.is_playing
        _ = app.audio.fill(256)
        assert app.audio.position <= 256, "switching to a different phrase should start from beat 0"
        _ = app.audio.fill(3200)
        pcm_b = app.audio.fill(sr // 4)
        hz_b = _dominant_hz(pcm_b[1000:9192], sr)
        assert abs(hz_b - midi_to_hz(72)) < 15.0, f"expected Phrase B C5 ~523 Hz, got {hz_b:.1f} Hz"


def test_bug036_live_track_preview_follows_clips_curves_recomputes_and_deletes(tmp_path: Path) -> None:
    """BUG-036: Live Track playback must immediately follow clip moves/deletes, curve edits, recomputes, undo, and track switches."""
    from ui.gesso_app import GessoStudioApp

    def _dominant_hz(pcm: np.ndarray, sr: int = 48000) -> float:
        seg = pcm[:, 0]
        freqs = np.fft.rfftfreq(len(seg), 1.0 / sr)
        mag = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
        return float(freqs[int(np.argmax(mag))])

    sr = 48000
    with GessoStudioApp(tmp_path / "proj_tr", enable_audio=True, start_audio_device=False) as app:
        assert app.audio is not None
        # Create Phrase A (A4 = 440 Hz, 2 bars) & Phrase B (E5 = 659.25 Hz, 2 bars) and render guide_synth takes
        r_pa = app.run_command('phrase.create name="Tr Phrase A" bars=2', toast=False)
        pid_a = str(r_pa.data["node"]["id"])
        assert app.run_command(f"note.add {pid_a} beat=0 dur=8 pitch=69 vel=110", toast=False).ok

        r_pb = app.run_command('phrase.create name="Tr Phrase B" bars=2', toast=False)
        pid_b = str(r_pb.data["node"]["id"])
        assert app.run_command(f"note.add {pid_b} beat=0 dur=8 pitch=76 vel=110", toast=False).ok

        r_v = app.run_command('voice.create name="Guide" role=instrument engine=guide_synth model=default', toast=False)
        vid = str(r_v.data["node"]["id"])

        r_ta = app.run_command(f"render.run {pid_a} {vid} seed=1 engine=guide_synth", toast=False)
        assert r_ta.ok
        rid_a = str(r_ta.data["node"]["id"])

        r_tb = app.run_command(f"render.run {pid_b} {vid} seed=2 engine=guide_synth", toast=False)
        assert r_tb.ok
        rid_b = str(r_tb.data["node"]["id"])

        # Create Track 1 with Take A at beat 0 and Track 2 with Take B at beat 0
        r_tr1 = app.run_command('track.create name="Track 1" bars=4', toast=False)
        tid1 = str(r_tr1.data["node"]["id"])
        r_cl1 = app.run_command(f"track.add_clip {tid1} {rid_a} beat=0", toast=False)
        assert r_cl1.ok
        tr1_node = app.controller.graph.get(tid1)
        cid1 = str(tr1_node.payload["clips"][0]["clip_id"])
        lane1 = str(tr1_node.payload["lanes"][0]["lane_id"])

        r_tr2 = app.run_command('track.create name="Track 2" bars=4', toast=False)
        tid2 = str(r_tr2.data["node"]["id"])
        assert app.run_command(f"track.add_clip {tid2} {rid_b} beat=0", toast=False).ok

        # Focus Track 1 and start live Track playback
        assert app.run_command(f"focus {tid1} open_editor=true", toast=False).ok
        assert app.run_command("transport.play track", toast=False).ok
        assert app.is_playing and app.play_mode == "track"

        pcm1 = app.audio.fill(sr // 2)  # 0.5 s = beat 1.0
        rms_base = _rms(pcm1[4000:12192])
        assert rms_base > 0.03
        hz1 = _dominant_hz(pcm1[4000:12192], sr)
        assert abs(hz1 - midi_to_hz(69)) < 18.0, f"expected ~440 Hz, got {hz1:.1f} Hz"

        # 1. Move clip out to beat 8 while playhead is at beat 1 -> immediately silent!
        assert app.run_command(f"track.move_clip {tid1} clip_id={cid1} beat=8", toast=False).ok
        _ = app.audio.fill(3200)  # finish 40 ms crossfade
        pcm_sil = app.audio.fill(sr // 4)
        assert _rms(pcm_sil) < 0.005, f"expected silence after moving clip away, got rms={_rms(pcm_sil):.4f}"

        # 2. Undo clip move -> clip returns to beat 0 and sounds immediately!
        assert app.run_command("history.undo", toast=False).ok
        _ = app.audio.fill(3200)
        pcm_back = app.audio.fill(sr // 4)
        assert _rms(pcm_back) > rms_base * 0.4

        # 3. Add a master automation curve covering beats 0..8 and edit its points down to -24 dB -> RMS drops live!
        r_au = app.run_command(
            f"track.add_auto_preset {tid1} preset=duck lane={lane1} beat=0 dur=8 channel=master",
            toast=False,
        )
        assert r_au.ok
        au_node_id = str(app.controller.graph.get(tid1).payload["automations"][0]["curve_node_id"])
        # Pull all curve points to -24 dB (replacing curve points via curve.move_point)
        pts = list(app.controller.graph.get(au_node_id).payload["points"])
        for i, pt in enumerate(pts):
            assert app.run_command(
                f"curve.move_point {au_node_id} idx={i} beat={pt['beat']} value=-24",
                toast=False,
            ).ok
        _ = app.audio.fill(3200)
        pcm_duck = app.audio.fill(sr // 4)
        assert _rms(pcm_duck) < rms_base * 0.25, f"expected live curve -24 dB drop, got rms={_rms(pcm_duck):.4f} vs {rms_base:.4f}"

        # Remove the duck automation so clip is full level again
        aid = str(app.controller.graph.get(tid1).payload["automations"][0]["auto_id"])
        assert app.run_command(f"track.delete_auto {tid1} auto_id={aid}", toast=False).ok
        _ = app.audio.fill(3200)

        # 4. Transpose source Phrase A (+5 st -> D5 = 587.33 Hz) & recompute Take A while Track is playing!
        assert app.run_command(f"note.transpose {pid_a} indices=0 semitones=5", toast=False).ok
        assert app.run_command(f"node.recompute {rid_a}", toast=False).ok
        _ = app.audio.fill(3200)
        pcm_recomp = app.audio.fill(sr // 4)
        hz_recomp = _dominant_hz(pcm_recomp[1000:9192], sr)
        assert abs(hz_recomp - midi_to_hz(74)) < 18.0, f"expected live recomputed D5 ~587 Hz, got {hz_recomp:.1f} Hz"

        # 5. Delete the final remaining clip from Track 1 -> immediately silences (no ghost clip)!
        assert app.run_command(f"track.delete_clip {tid1} clip_id={cid1}", toast=False).ok
        _ = app.audio.fill(3200)
        pcm_empty = app.audio.fill(sr // 4)
        assert _rms(pcm_empty) < 0.005, f"expected silence after deleting final clip, got rms={_rms(pcm_empty):.4f}"

        # 6. Switch focus to Track 2 WITHOUT stopping playback -> immediately plays Take B (E5 ~659 Hz) from beat 0!
        assert app.run_command(f"focus {tid2} open_editor=true", toast=False).ok
        _ = app.audio.fill(256)
        assert app.audio.position <= 256
        _ = app.audio.fill(3200)
        pcm_tr2 = app.audio.fill(sr // 4)
        hz_tr2 = _dominant_hz(pcm_tr2[1000:9192], sr)
        assert abs(hz_tr2 - midi_to_hz(76)) < 18.0, f"expected Track 2 E5 ~659 Hz, got {hz_tr2:.1f} Hz"


def test_bug038_fast_dsp_warm_track_resume_and_async_loading_play(tmp_path: Path) -> None:
    """BUG-038: native C biquad/comp DSP, instant warm Stop->Play gate resume, and non-blocking Loading state."""
    import time
    from engine.mixer_dsp import process_fx_chain
    from ui.gesso_app import GessoStudioApp

    # 1. Native C biquad + compressor + room DSP produces clean finite output and attenuates DC/sub-bass
    sr = 48000
    t = np.arange(sr * 2, dtype=np.float32) / sr
    sig = np.zeros((sr * 2, 2), dtype=np.float32)
    # 1s of 40 Hz + 1 kHz followed by 1s of pure silence (exercises anti-denormal zero-gap path)
    sig[:sr, 0] = 0.4 * np.sin(2.0 * np.pi * 40.0 * t[:sr]) + 0.4 * np.sin(2.0 * np.pi * 1000.0 * t[:sr])
    sig[:sr, 1] = sig[:sr, 0]
    fx = [
        {"type": "hpf", "enabled": True, "freq_hz": 250.0},
        {"type": "eq3", "enabled": True, "low_db": -3.0, "mid_db": 1.5, "high_db": 1.0},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.0, "attack_ms": 8.0, "release_ms": 100.0},
        {"type": "room", "enabled": True, "wet": 0.25, "decay_sec": 0.6},
    ]
    out, tail_s = process_fx_chain(sig, sr, fx, extend_tail=True)
    assert np.all(np.isfinite(out))
    assert tail_s > 0.0 and len(out) > len(sig)
    assert _rms(out[:sr]) > 0.05

    # 2. Warm Stop -> Play resumes Track in < 50 ms via C transport gates (and Stop truly silences!)
    proj = tmp_path / "proj_bug038"
    with GessoStudioApp(proj, enable_audio=True, start_audio_device=False) as app:
        assert app.audio is not None
        r_ta = app.run_command("render.run phrase_piano voice_piano engine=guide_synth", toast=False)
        assert r_ta.ok
        rid = str(r_ta.data["node"]["id"])
        r_tr = app.run_command('track.create name="Sym" bars=4', toast=False)
        tid = str(r_tr.data["node"]["id"])
        assert app.run_command(f"track.add_clip {tid} {rid} beat=0", toast=False).ok
        assert app.run_command(f"focus {tid} open_editor=true", toast=False).ok

        # Cold play
        assert app.run_command("transport.play track", toast=False).ok
        assert app.is_playing
        pcm_on = app.audio.fill(sr // 4)
        assert _rms(pcm_on[2000:]) > 0.01

        # Stop gates stem playback cleanly to silence while keeping the warm scene intact
        assert app.run_command("transport.stop", toast=False).ok
        assert not app.is_playing
        assert app._warm_track_sig is not None
        pcm_off = app.audio.fill(sr // 4)
        assert _rms(pcm_off) < 1e-5

        # Warm resume (< 50 ms, no scene rebuild!)
        t0 = time.perf_counter()
        assert app.run_command("transport.play track", toast=False).ok
        dt = time.perf_counter() - t0
        assert dt < 0.05, f"expected instant warm resume, took {dt*1000:.1f} ms"
        pcm_again = app.audio.fill(sr // 4)
        assert _rms(pcm_again[2000:]) > 0.01

        # 3. Interactive async Loading path: simulate active desktop meter thread + cold cache
        assert app.run_command("transport.stop", toast=False).ok
        app._warm_track_sig = None
        app._meter_thread = object()  # type: ignore[assignment]
        try:
            app._start_playback(mode="track")
            assert app._play_loading is True
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and not app.is_playing:
                time.sleep(0.02)
            assert app.is_playing and not app._play_loading
        finally:
            app._meter_thread = None


def test_bug055_smooth_soft_limit_zero_cliff_and_live_clip_edge_declick(tmp_path: Path) -> None:
    """BUG-055: C `soft_limit` must be C1-smooth across ±0.85..±2.0 (no 0.98->0.753 cliff!),
    and live Track playback must apply smooth clip edge micro-fades preventing sample-0 pops."""
    from ui.gesso_app import GessoStudioApp

    sr = 48000
    # 1. Verify C `soft_limit()` is strictly monotonic & continuous across 0.0 -> 2.0 (zero step cliff!)
    ramp = np.linspace(0.0, 2.0, 4096, dtype=np.float32)
    stereo_ramp = np.column_stack([ramp, -ramp]).astype(np.float32)
    with LiveAudioEngine(sample_rate=sr, fade_in=False, fade_ms=1) as eng:
        eng.publish_scene(channels=[{"key": "ramp", "audio": stereo_ramp, "gain_db": 0.0}])
        eng.playing = True
        out = eng.fill(4096)
    # Must be monotonically non-decreasing after 1ms fade, ceiling <= 0.985, zero cliff (old cliff was 0.227!)
    left = out[100:, 0]
    diffs = np.diff(left)
    assert float(np.min(diffs)) >= -1e-6, f"soft_limit dropped backwards! min diff={float(np.min(diffs))}"
    assert float(np.max(np.abs(diffs))) < 0.005, f"soft_limit discontinuity detected! max jump={float(np.max(np.abs(diffs)))}"
    assert 0.96 < float(left[-1]) <= 0.985

    # 2. Verify live Track playback smooths a clip starting abruptly at +0.5 on sample 0 (zero pop!)
    proj = tmp_path / "proj_bug055"
    with GessoStudioApp(proj, enable_audio=True, start_audio_device=False) as app:
        assert app.audio is not None
        g = app.controller.graph
        # Inject a realization whose sample 0 jumps straight to +0.50 (like un-faded stem_synth takes)
        abrupt = np.full((sr, 2), 0.50, dtype=np.float32)
        sha, _ = app.controller.runner.blob_store.put_audio(abrupt, sr)
        rn = g.create_node(
            "realization",
            {"audio_sha256": sha, "sample_rate": sr, "duration_sec": "1.0", "lead_in_sec": "0", "core_duration_sec": "1.0", "tail_sec": "0"},
            name="AbruptClip",
        )
        r_tr = app.run_command('track.create name="PopCheck" bars=4', toast=False)
        tid = str(r_tr.data["node"]["id"])
        assert app.run_command(f"track.add_clip {tid} {rn.id} beat=1", toast=False).ok
        assert app.run_command(f"focus {tid} open_editor=true", toast=False).ok
        app._sync_audio_for_track(preserve_position=False)
        app.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
        app.audio.playing = True
        live_out = app.audio.fill(sr)
        max_step = float(np.max(np.abs(np.diff(live_out, axis=0))))
        assert max_step < 0.02, f"Clip start popped on live Track! max_step={max_step:.4f}"
