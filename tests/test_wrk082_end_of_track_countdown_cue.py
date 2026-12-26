"""Tests for `WRK-082` (`SPEC-080` Peripheral-Vision End-of-Track / Loop Countdown & Cue) and `BUG-091` (Rapid Mute Race)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from core.transport_cue import (
    compute_end_cue_state,
    next_end_cue_mode,
    normalize_end_cue_mode,
)
from ui.gesso_app import GessoStudioApp


def test_transport_cue_pure_math_pos_and_neg() -> None:
    """SPEC-080 POS-1, POS-2, NEG-1: pure-stdlib countdown window, meters, loops, and short-loop suppression."""
    assert normalize_end_cue_mode("AUDIO") == "audio"
    assert normalize_end_cue_mode("unknown") == "visual"
    assert next_end_cue_mode("visual") == "audio"
    assert next_end_cue_mode("audio") == "off"
    assert next_end_cue_mode("off") == "visual"

    # POS-1: 32-bar 4/4 Noir-Bossa (`end_beat = 128.0 @ 102 BPM`)
    st_early = compute_end_cue_state(119.5, 128.0, bpb=4.0, bpm=102.0, is_loop=False)
    assert not st_early.active

    st_2b = compute_end_cue_state(120.1, 128.0, bpb=4.0, bpm=102.0, is_loop=False)
    assert st_2b.active
    assert st_2b.bars_left == 2
    assert not st_2b.is_final_bar
    assert st_2b.beat_in_bar == 1
    assert st_2b.headline == "END IN 2 BARS"

    st_final_b1 = compute_end_cue_state(124.2, 128.0, bpb=4.0, bpm=102.0, is_loop=False)
    assert st_final_b1.active
    assert st_final_b1.bars_left == 1
    assert st_final_b1.is_final_bar
    assert st_final_b1.beat_in_bar == 1
    assert st_final_b1.beats_left_in_bar == 4
    assert st_final_b1.headline == "FINAL BAR"

    st_final_b4 = compute_end_cue_state(127.1, 128.0, bpb=4.0, bpm=102.0, is_loop=False)
    assert st_final_b4.active
    assert st_final_b4.is_final_bar
    assert st_final_b4.beat_in_bar == 4
    assert st_final_b4.beats_left_in_bar == 1

    assert not compute_end_cue_state(128.0, 128.0, bpb=4.0, bpm=102.0).active

    # POS-2: 3/4 Waltz & long 8-bar loop region (`beats 32..64`)
    st_waltz = compute_end_cue_state(18.1, 24.0, bpb=3.0, bpm=120.0, is_loop=False)
    assert st_waltz.active
    assert st_waltz.total_beats_in_bar == 3
    assert st_waltz.bars_left == 2
    assert st_waltz.beat_in_bar == 1

    st_loop = compute_end_cue_state(56.2, 64.0, bpb=4.0, bpm=120.0, start_beat=32.0, is_loop=True)
    assert st_loop.active
    assert st_loop.is_loop
    assert st_loop.headline == "LOOP IN 2 BARS"

    st_loop_fin = compute_end_cue_state(61.2, 64.0, bpb=4.0, bpm=120.0, start_beat=32.0, is_loop=True)
    assert st_loop_fin.active
    assert st_loop_fin.is_final_bar
    assert st_loop_fin.headline == "LOOP FINAL"
    assert st_loop_fin.beat_in_bar == 2

    # NEG-1: Short 2-bar loop suppressed (`min_span_bars=4`)
    assert not compute_end_cue_state(5.0, 8.0, bpb=4.0, bpm=120.0, min_span_bars=4, is_loop=True).active


def test_wrk082_gesso_overlay_midi_toggle_and_audio_cue(tmp_path: Path) -> None:
    """SPEC-080 UI + CommandBus + 30 Hz overlay + deduplicated final-bar audio cue."""
    studio = GessoStudioApp(tmp_path / "proj", enable_audio=True, start_audio_device=False)
    try:
        g = studio.controller.graph
        # Extend track to 8 bars (32 beats @ 120 BPM)
        tr = g.get("track_song")
        tp = tr.payload_copy()
        tp["length_bars"] = 8
        g.update_node("track_song", payload=tp)

        # CommandBus `view.end_cue` positive + fail-closed negative
        assert studio._get_end_cue_mode() == "visual"
        r_bad = studio.run_command("view.end_cue banana")
        assert not r_bad.ok
        assert studio._get_end_cue_mode() == "visual"

        assert studio.run_command("view.end_cue audio").ok
        assert studio._get_end_cue_mode() == "audio"
        assert studio.run_command("view.end_cue off").ok
        assert studio._get_end_cue_mode() == "off"
        assert studio.run_command("view.end_cue toggle").ok
        assert studio._get_end_cue_mode() == "visual"

        # MIDI modal button cycles Visual -> +Click -> Off
        studio.show_midi_modal = True
        with studio.gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_midi_end_cue" in wmap
            assert "Visual" in str(wmap["btn_midi_end_cue"].get("label", ""))

            r_btn = wmap["btn_midi_end_cue"]["rect"]
            ui.click(r_btn[0] + r_btn[2] * 0.5, r_btn[1] + r_btn[3] * 0.5)
            assert studio._get_end_cue_mode() == "audio"
            msgs2 = studio.notebook.build_update_messages()
            ui.apply(msgs2)
            wmap2 = {w["id"]: w for w in msgs2[-1]["doc"]["widgets"]}
            assert "+Click" in str(wmap2["btn_midi_end_cue"].get("label", ""))

        studio.show_midi_modal = False
        studio.run_command("view.focus track_song open_editor=true")
        studio.play_mode = "track"
        studio.is_playing = True

        # Intercept `audition_note` to verify final-bar beat cue deduplication
        clicks: list[tuple[float, float, float]] = []
        orig_aud = studio.audio.audition_note

        def _spy_aud(pitch: float, *, velocity: float = 0.8, duration_sec: float = 0.35) -> None:
            clicks.append((pitch, velocity, duration_sec))
            orig_aud(pitch, velocity=velocity, duration_sec=duration_sec)

        studio.audio.audition_note = _spy_aud  # type: ignore[method-assign]

        # At beat 24.2 (12.1s @ 120 BPM -> 2 bars left, penultimate bar): amber overlay on elevated `live_end_cue`, ZERO audio click!
        ov_2b = studio._build_end_cue_overlay({"position_sec": 12.1, "master_peak": 0.2})
        texts_2b = [str(c.get("text", "")) for c in ov_2b.commands if c.get("type") == "text"]
        assert any("END IN 2 BARS" in t for t in texts_2b), texts_2b
        assert len(clicks) == 0

        # At beat 28.1 (14.05s -> final bar beat 1): crimson overlay + EXACTLY 1 audio click even across 2 frames!
        ov_fb1 = studio._build_end_cue_overlay({"position_sec": 14.05, "master_peak": 0.2})
        texts_fb1 = [str(c.get("text", "")) for c in ov_fb1.commands if c.get("type") == "text"]
        assert any("FINAL BAR" in t for t in texts_fb1), texts_fb1
        assert len(clicks) == 1
        studio._build_end_cue_overlay({"position_sec": 14.15, "master_peak": 0.2})
        assert len(clicks) == 1  # deduplicated within beat 1!

        # Beat 2 (14.55s) and Beat 4 (15.55s) fire new clicks
        studio._build_end_cue_overlay({"position_sec": 14.55, "master_peak": 0.2})
        studio._build_end_cue_overlay({"position_sec": 15.55, "master_peak": 0.2})
        assert len(clicks) == 3

        # Switching to `off` hides overlay completely (and `live_transport` stays free of HUD pills -> `BUG-092`)
        studio.run_command("view.end_cue off")
        ov_off = studio._build_end_cue_overlay({"position_sec": 15.6, "master_peak": 0.2})
        assert ov_off.commands == []
        ov_tr = studio._build_transport_overlay({"position_sec": 15.6, "master_peak": 0.2})
        texts_tr = [str(c.get("text", "")) for c in ov_tr.commands if c.get("type") == "text"]
        assert not any("FINAL BAR" in t or "END IN" in t for t in texts_tr)
    finally:
        if studio.audio is not None:
            studio.audio.close()


def test_bug091_rapid_mute_unmute_mid_flight_never_leaves_channel_silent(tmp_path: Path) -> None:
    """BUG-091: Rapidly toggling Track Lane M or Mixer M while a background Track sync is in flight
    must NEVER stamp the newer graph signature onto a stale muted audio scene or leave `ch_mute` stuck."""
    studio = GessoStudioApp(tmp_path / "proj_mute", enable_audio=True, start_audio_device=False)
    try:
        g = studio.controller.graph
        # Render two distinct takes on two separate lanes / channels
        r1 = studio.run_command("render.run phrase_piano voice_piano engine=guide_synth")
        assert r1.ok
        rid1 = str(r1.data["node"]["id"])

        assert studio.run_command("track.add_lane track_song label='Lane B' channel=lead_vocal").ok
        tr = g.get("track_song")
        lane_a = str(tr.payload["lanes"][0]["lane_id"])
        lane_b = str(tr.payload["lanes"][-1]["lane_id"])
        assert studio.run_command(f"track.add_clip track_song {rid1} beat=0 lane={lane_a}").ok
        assert studio.run_command(f"track.add_clip track_song {rid1} beat=0 lane={lane_b}").ok

        studio.run_command("view.focus track_song open_editor=true")
        studio.play_mode = "track"
        studio.is_playing = True
        assert studio._sync_audio_for_track()
        assert "piano" in studio.audio._channel_index
        assert "lead_vocal" in studio.audio._channel_index

        # 1. Rapid Track Lane Mute -> mid-flight Unmute race!
        assert studio.run_command(f"track.update_lane track_song lane_id={lane_a} mute=true").ok
        orig_flatten = studio.controller.runner.flatten_track
        injected = {"done": False}

        def _racy_flatten(*args, **kwargs):
            res = orig_flatten(*args, **kwargs)
            # Simulate a rapid user UNMUTE click arriving right after flatten_track read the old muted lane!
            if not injected["done"]:
                injected["done"] = True
                assert studio.run_command(f"track.update_lane track_song lane_id={lane_a} mute=false").ok
            return res

        studio.controller.runner.flatten_track = _racy_flatten  # type: ignore[method-assign]
        try:
            assert studio._sync_audio_for_track(preserve_position=True)
        finally:
            studio.controller.runner.flatten_track = orig_flatten  # type: ignore[method-assign]

        # The stale build MUST have recorded `built_tsig` (NOT the post-unmute sig) and flagged immediate re-sync!
        assert studio._live_track_sig != studio._active_track_live_sig()
        assert studio._live_audio_sync_dirty is True

        # Follow-up sync restores the unmuted `piano` lane cleanly!
        assert studio.flush_live_audio_sync(force=True)
        assert "piano" in studio.audio._channel_index
        assert "lead_vocal" in studio.audio._channel_index
        assert studio.audio.control.ch_mute[studio.audio._channel_index["piano"]] == 0

        # 2. Rapid Mixer Mute -> mid-flight Mixer Unmute race!
        assert studio.run_command("mixer.toggle_mute ch_piano").ok
        assert studio.audio.control.ch_mute[studio.audio._channel_index["piano"]] == 1
        orig_pub = studio.audio.publish_scene
        mix_injected = {"done": False}

        def _racy_pub(*args, **kwargs):
            # Simulate Mixer UNMUTE arriving right before `publish_scene` overwrites `ch_mute` with stale spec!
            if not mix_injected["done"]:
                mix_injected["done"] = True
                assert studio.run_command("mixer.toggle_mute ch_piano").ok
            return orig_pub(*args, **kwargs)

        studio.audio.publish_scene = _racy_pub  # type: ignore[method-assign]
        try:
            assert studio._sync_audio_for_track(preserve_position=True)
        finally:
            studio.audio.publish_scene = orig_pub  # type: ignore[method-assign]

        # Post-publish `_push_mixer_controls_to_live_audio()` MUST keep `piano` unmuted (`0`) in C control block!
        assert studio.audio.control.ch_mute[studio.audio._channel_index["piano"]] == 0
    finally:
        if studio.audio is not None:
            studio.audio.close()


def test_bug093_end_cue_uses_core_beats_not_lead_beats_past_length_bars(tmp_path: Path) -> None:
    """BUG-093: `_clip_timing_beats()` returns `(lead_in_beats, core_beats, tail_beats)` — clips extending
    past `track.length_bars` (e.g. `length_bars=8` with a 4-bar clip at beat 32 -> ends at beat 48) must
    trigger the 2-bar countdown at beat 40, NOT early at beat 24."""
    studio = GessoStudioApp(tmp_path / "proj_bug093", enable_audio=True, start_audio_device=False)
    try:
        r1 = studio.run_command("render.run phrase_piano voice_piano engine=guide_synth")
        assert r1.ok
        rid = str(r1.data["node"]["id"])
        # Default track has `length_bars=8` (32 beats). Place a 4-bar (16-beat) clip at beat 32 -> musical end is beat 48!
        assert studio.run_command(f"track.add_clip track_song {rid} beat=32 lane=lane_piano").ok
        studio.run_command("view.focus track_song open_editor=true")
        studio.play_mode = "track"
        studio.is_playing = True

        # At beat 30.0 (2 beats before length_bars=32, but 18 beats before true end=48): MUST NOT trigger early!
        assert not studio._compute_active_end_cue(30.0).active
        # At beat 39.5 (8.5 beats before end=48): still inactive
        assert not studio._compute_active_end_cue(39.5).active
        # At beat 40.5 (7.5 beats before end=48): active, `END IN 2 BARS`!
        st_2b = studio._compute_active_end_cue(40.5)
        assert st_2b.active and st_2b.bars_left == 2 and st_2b.headline == "END IN 2 BARS"
        # At beat 44.5 (3.5 beats before end=48): active, `FINAL BAR`!
        st_fb = studio._compute_active_end_cue(44.5)
        assert st_fb.active and st_fb.is_final_bar and st_fb.headline == "FINAL BAR"
    finally:
        if studio.audio is not None:
            studio.audio.close()
