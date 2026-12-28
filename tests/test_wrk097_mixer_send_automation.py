"""Tests for WRK-097 / SPEC-089:
Mixer Send Level Automation (`send.<id>` dub throws, lateral post-fader pan parity, Mixer `∿` button & Curve Editor bounds).
"""
from __future__ import annotations

from pathlib import Path
import wave
import numpy as np
import pytest

from engine.mixer_dsp import render_send_feed, resolve_send_auto_segments
from ui.gesso_app import GessoStudioApp


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        arr = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        arr = arr.reshape(-1, ch) if ch > 1 else np.stack([arr, arr], axis=1)
        return arr, sr


def _make_impulse_phrase(app: GessoStudioApp, name: str, beats: list[float], *, bars: int = 4) -> str:
    r = app.run_command(f'phrase.create name="{name}" bars={bars}')
    assert r.ok
    pid = str(r.data["node"]["id"])
    for b in beats:
        assert app.run_command(f"note.add {pid} pitch=64 beat={b} dur=0.5 vel=115").ok
    return pid


def test_wrk097_pos01_pos03_neg01_neg02_send_feed_dsp_dub_throw_alias_and_clamp() -> None:
    """POS-1, POS-3, NEG-1, NEG-2: `render_send_feed` & `resolve_send_auto_segments` handle dub throws, aliases, clamping & isolation."""
    sr = 48000
    bpm = 120.0  # 0.5 s / beat -> 2.0 s / bar
    n_samples = int(sr * 6.0)  # 12 beats (3 bars)
    t = np.arange(n_samples, dtype=np.float64) / sr
    src = np.stack([np.sin(2.0 * np.pi * 440.0 * t), np.sin(2.0 * np.pi * 440.0 * t)], axis=1).astype(np.float32) * 0.5

    # POS-1: Static base_level=0.0, dub-throw automation opens ONLY on beats 0..4 (0.0s..2.0s)
    autos = {
        ("drums", "send.send_1"): [
            (0.0, 4.0, [{"beat": 0.0, "value": 0.0}, {"beat": 1.0, "value": 1.0}, {"beat": 3.0, "value": 1.0}, {"beat": 4.0, "value": 0.0}])
        ],
        ("piano", "send.send_1"): [
            (0.0, 12.0, [{"beat": 0.0, "value": 1.0}, {"beat": 12.0, "value": 1.0}])
        ],
    }
    segs = resolve_send_auto_segments(autos, "drums", "send_1", "studio_room")
    assert len(segs) == 1
    fed = render_send_feed(src, base_level=0.0, send_segs=segs, sample_rate=sr, bpm=bpm)
    assert fed is not None
    # Active during beats 1..3 (0.5s..1.5s), silent during beats 5..11 (2.5s..5.5s)!
    rms_open = float(np.sqrt(np.mean(fed[int(0.6 * sr) : int(1.4 * sr)] ** 2)))
    rms_closed = float(np.sqrt(np.mean(fed[int(2.5 * sr) : int(5.5 * sr)] ** 2)))
    assert rms_open > 0.30
    assert rms_closed < 1e-6

    # NEG-2: Unrelated channel (`bass`) with no send automation stays silent when base_level=0.0
    assert resolve_send_auto_segments(autos, "bass", "send_1", "studio_room") == []
    assert render_send_feed(src, base_level=0.0, send_segs=[], sample_rate=sr, bpm=bpm) is None

    # POS-3: Target channel key alias (`send.studio_room`) resolves when `send.<send_id>` is absent
    autos_alias = {("drums", "send.studio_room"): autos[("drums", "send.send_1")]}
    segs_alias = resolve_send_auto_segments(autos_alias, "drums", "s_custom_1", "studio_room")
    assert len(segs_alias) == 1

    # NEG-1: Negative curve values clamp strictly to 0.0 (never phase-invert!)
    neg_segs = [(0.0, 4.0, [{"beat": 0.0, "value": -0.9}, {"beat": 4.0, "value": -0.5}])]
    assert render_send_feed(src, base_level=0.0, send_segs=neg_segs, sample_rate=sr, bpm=bpm) is None


def test_wrk097_pos01_pos02_offline_bounce_and_live_parity_dub_throw_and_lateral_pan(tmp_path: Path) -> None:
    """POS-1 & POS-2: Offline bounce & live Track playback both ring out reverb tail after throw closes and pan laterally into stereo send."""
    app = GessoStudioApp(tmp_path / "proj_wrk097_dsp", clean_starter=False, enable_audio=True, start_audio_device=False, auto_sync_external=False)
    try:
        g = app.controller.graph
        # Build a clean 8-bar track with 2 dry hits (bar 1 beat 0.5 and bar 5 beat 16.5) on piano -> ch_room (static send = 0.0!)
        pid = _make_impulse_phrase(app, "Dub Hits", [0.5, 16.5], bars=8)
        r_ren = app.run_command(f"render.run {pid} voice_piano seed=7 engine=guide_synth")
        assert r_ren.ok
        tk_id = str(r_ren.data["node"]["id"])

        tr_id = str(app.run_command("track.create name=DubSong bars=8").data["node"]["id"])
        ln_id = g.get(tr_id).payload["lanes"][0]["lane_id"]
        assert app.run_command(f"track.add_clip {tr_id} {tk_id} lane={ln_id} channel=piano beat=0").ok

        # Ensure ch_piano has a post-fader send to ch_room set to static 0.00!
        ch_p = g.get("ch_piano")
        sends_p = list(ch_p.payload.get("sends") or ())
        assert sends_p
        sid = str(sends_p[0]["send_id"])
        assert app.run_command(f"mixer.set_send ch_piano send_id={sid} level=0.0").ok
        assert app.run_command("mixer.set_gain ch_room 0").ok

        # Add a dub-throw automation on `piano · send.<sid>`: opens 0.0 -> 1.0 -> 1.0 -> 0.0 across beats 0..3!
        r_auto = app.run_command(f"track.add_auto {tr_id} channel=piano param=send.{sid} beat=0 dur=3 from=0.0 to=1.0 shape=throw")
        assert r_auto.ok
        cv_id = str(r_auto.data["curve_id"])
        assert g.get(cv_id).payload["unit"] == "send"
        assert len(g.get(cv_id).payload["points"]) == 4

        # Measure offline bounce: beat-0.5 hit rings out in ch_room AFTER send closes at 1.5s, while beat-16.5 hit stays dry!
        out_off = app.controller.runner.render_track_against_mixer(g, tr_id, "mix_master")
        wav_off, sr = _read_wav(app.controller.project_dir / "audio" / f"{out_off.node.payload['audio_sha256']}.wav")
        # Beat 0.5 hit ends at 0.5s; at 1.55s..2.35s (AFTER send closed at 1.5s!), ONLY the ringing Hall-of-Mirrors reverb tail remains!
        tail_rms_after_close = float(np.sqrt(np.mean(wav_off[int(1.55 * sr) : int(2.35 * sr)] ** 2)))
        # Beat 16.5 hit (8.25s..8.5s) happens while send is CLOSED -> at 9.55s..10.35s (same offset), ZERO reverb tail!
        dry_hit_tail_rms = float(np.sqrt(np.mean(wav_off[int(9.55 * sr) : int(10.35 * sr)] ** 2)))
        assert tail_rms_after_close > 0.0015, f"Expected ringing reverb tail after send closed, got {tail_rms_after_close}"
        assert dry_hit_tail_rms < tail_rms_after_close * 0.05, f"Closed send leaked reverb tail ({dry_hit_tail_rms} vs {tail_rms_after_close})"

        # POS-2: Lateral Pan Sweep (`piano.pan` -0.95 -> +0.95 across beats 0..8) with hits at b=0.5 (left) and b=6.5 (right)!
        pid_pan = _make_impulse_phrase(app, "Pan Hits", [0.5, 6.5], bars=4)
        tk_pan = str(app.run_command(f"render.run {pid_pan} voice_piano seed=8 engine=guide_synth").data["node"]["id"])
        tr_pan = str(app.run_command("track.create name=PanThrow bars=4").data["node"]["id"])
        ln_pan = g.get(tr_pan).payload["lanes"][0]["lane_id"]
        assert app.run_command(f"track.add_clip {tr_pan} {tk_pan} lane={ln_pan} channel=piano beat=0").ok
        assert app.run_command(f"track.add_auto {tr_pan} channel=piano param=pan beat=0 dur=8 from=-0.95 to=0.95").ok
        assert app.run_command(f"track.add_auto {tr_pan} channel=piano param=send.{sid} beat=0 dur=8 from=1.0 to=1.0").ok

        # Replace ch_room FX with clean stereo passthrough (HPF only) to verify exact L->R lateral send flip!
        room_fx_id = str(g.get("ch_room").payload["fx_chain_node_id"])
        app.controller.update_node(room_fx_id, {"payload": {"modules": [{"type": "hpf", "freq_hz": 80, "enabled": True}], "preset": "dry_throw"}})
        out_wet_exec = app.controller.runner.render_track_against_mixer(g, tr_pan, "mix_master")
        out_pan, sr = _read_wav(app.controller.project_dir / "audio" / f"{out_wet_exec.node.payload['audio_sha256']}.wav")
        early_l = float(np.sqrt(np.mean(out_pan[int(0.25 * sr) : int(0.55 * sr), 0] ** 2)))
        early_r = float(np.sqrt(np.mean(out_pan[int(0.25 * sr) : int(0.55 * sr), 1] ** 2)))
        late_l = float(np.sqrt(np.mean(out_pan[int(3.25 * sr) : int(3.55 * sr), 0] ** 2)))
        late_r = float(np.sqrt(np.mean(out_pan[int(3.25 * sr) : int(3.55 * sr), 1] ** 2)))
        assert early_l > early_r * 2.5, f"Offline early send should be LEFT-dominant: L={early_l} R={early_r}"
        assert late_r > late_l * 2.5, f"Offline late send should be RIGHT-dominant: L={late_l} R={late_r}"

        # Verify live playback `_sync_audio_for_track` builds matching `studio_room` stereo sweep!
        assert app.run_command(f"view.focus {tr_pan} open_editor=true").ok
        app._sync_audio_for_track()
        cached_room = [v for k, v in app._live_fx_cache.items() if isinstance(k, tuple) and k[:2] == ("send", "ch_room")]
        assert cached_room, "Live playback did not render automated static-0 send!"
        live_room = cached_room[-1]
        l_early_l = float(np.sqrt(np.mean(live_room[int(0.25 * sr) : int(0.55 * sr), 0] ** 2)))
        l_early_r = float(np.sqrt(np.mean(live_room[int(0.25 * sr) : int(0.55 * sr), 1] ** 2)))
        l_late_l = float(np.sqrt(np.mean(live_room[int(3.25 * sr) : int(3.55 * sr), 0] ** 2)))
        l_late_r = float(np.sqrt(np.mean(live_room[int(3.25 * sr) : int(3.55 * sr), 1] ** 2)))
        assert l_early_l > l_early_r * 2.5, f"Live early send should be LEFT-dominant: L={l_early_l} R={l_early_r}"
        assert l_late_r > l_late_l * 2.5, f"Live late send should be RIGHT-dominant: L={l_late_l} R={l_late_r}"
    finally:
        app.close()


def test_wrk097_pos04_ui_track_targets_mixer_wave_btn_curve_bounds_and_pngs(tmp_path: Path) -> None:
    """POS-4: Track `+ Auto` lists channel Sends, Mixer `∿` creates send automation & jumps to Track, Curve Editor clamps [0, 1.5]."""
    app = GessoStudioApp(tmp_path / "proj_wrk097_ui", clean_starter=False, enable_audio=False, auto_sync_external=False)
    try:
        g = app.controller.graph
        # 1. Track `+ Auto` targets include `↗ Send · Studio Room` for piano channel
        tgts = app._collect_track_auto_targets(g.get("track_song"), "piano")
        send_tgts = [t for t in tgts if str(t.get("param", "")).startswith("send.")]
        assert send_tgts and "Send" in send_tgts[0]["label"]

        # 2. Headless Mixer UI shows `btn_send_auto_0` (`∿`) on `ch_piano` -> clicking creates Track send automation & focuses Track!
        app.selected_mixer_channel_id = "ch_piano"
        assert app.run_command("view.focus mix_master open_editor=true").ok
        with app.gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_send_auto_0" in wmap
            Path("/tmp/wrk097_mixer_send_auto_btn.png").write_bytes(ui.render_png())

            # Click `btn_send_auto_0` (`∿`)
            bx, by, bw, bh = wmap["btn_send_auto_0"]["rect"]
            ui.click(bx + bw * 0.5, by + bh * 0.5)
            ui.apply(app.notebook.build_update_messages())

            autos = list(g.get("track_song").payload.get("automations") or ())
            assert any(str(a.get("param", "")).startswith("send.") and str(a.get("channel")) == "piano" for a in autos)
            Path("/tmp/wrk097_track_send_auto_block.png").write_bytes(ui.render_png())

            # Curve Editor bounds for `send.*` curve clamp strictly to [0.0, 1.5]
            send_au = next(a for a in autos if str(a.get("param", "")).startswith("send."))
            cv_node = g.get(str(send_au["curve_node_id"]))
            lo, hi, lo_l, hi_l, clamp_b = app._curve_bounds_meta(cv_node)
            assert (lo, hi, clamp_b) == (0.0, 1.5, True)
            assert "Off" in lo_l and "Throw" in hi_l
    finally:
        app.close()
