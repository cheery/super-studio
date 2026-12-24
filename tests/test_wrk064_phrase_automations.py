"""Offline, MIDI, live-playback & audio-DSP tests for `WRK-064` / `SPEC-057`:
Phrase-local automation curves (`phrase.automations`) + unified Phrase MIDI Note & CC recording.
"""
from __future__ import annotations

import os
from pathlib import Path
import wave

import numpy as np

from engine.audio_io import read_audio_file
from ui.gesso_app import GessoStudioApp


def _high_freq_ratio(stereo: np.ndarray, sr: int, cutoff_hz: float = 1800.0) -> float:
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1]) if stereo.ndim == 2 else stereo
    if len(mono) < 256:
        return 0.0
    spec = np.abs(np.fft.rfft(mono * np.hanning(len(mono)))) ** 2
    freqs = np.fft.rfftfreq(len(mono), d=1.0 / float(sr))
    return float(np.sum(spec[freqs >= cutoff_hz])) / (float(np.sum(spec)) + 1e-12)


def test_pos01_unified_midi_note_and_modwheel_recording_into_phrase(tmp_path: Path) -> None:
    """POS-01: Single `midi.rec_start`/`midi.rec_stop` captures notes + Mod Wheel curve onto `phrase` in 1 Undo step,
    driving both `render.run` and live Phrase playback (`_sync_audio_for_melody`) with STALE invalidation on curve edit.
    """
    app = GessoStudioApp(tmp_path / "proj_wrk064_p1", enable_audio=True, start_audio_device=False)
    try:
        # 1. Create empty 4-bar phrase + Acid 303 voice (starting with closed dark cutoff=0.08)
        p_id = str(app.run_command('phrase.create name="AcidRiff" bars=4', toast=False).data["node"]["id"])
        v_id = str(
            app.run_command(
                'voice.create name="Acid303" role=instrument engine=wasm_synth cartridge=gestate_acid_303_v1',
                toast=False,
            ).data["node"]["id"]
        )
        assert app.run_command(f"voice.update {v_id} knob.cutoff=0.08 knob.resonance=0.80 knob.env_mod=0.50", toast=False).ok
        assert app.run_command(f"view.focus {p_id} open_editor=true", toast=False).ok
        app.selected_voice_id = v_id

        # 2. Record 16 quarter notes + simultaneous CC 1 Mod Wheel sweep (8 -> 124) in ONE MIDI pass!
        assert app.run_command(f"midi.rec_start {p_id} quantize=0.25 mode=replace", toast=False).ok
        for i in range(16):
            pitch = 36 if i % 4 != 2 else 48
            cc_v = int(round(8 + 116 * (i / 15.0)))
            assert app.run_command(f"midi.cc 1 {cc_v} beat={i:.2f}", toast=False).ok
            assert app.run_command(f"midi.note_on {pitch} vel=112 beat={i:.2f}", toast=False).ok
            assert app.run_command(f"midi.note_off {pitch} beat={i + 0.65:.2f}", toast=False).ok
        stop_r = app.run_command("midi.rec_stop", toast=False)
        assert stop_r.ok, stop_r.error
        assert stop_r.data["recorded_count"] == 16
        assert stop_r.data["curves_created"] == 1

        phr = app.controller.graph.get(p_id)
        assert len(phr.payload["notes"]) == 16
        autos = phr.payload.get("automations") or []
        assert len(autos) == 1
        assert autos[0]["param"] == "knob.cutoff"
        cid = str(autos[0]["curve_node_id"])
        assert cid in app.controller.graph

        # 3. Verify 1 atomic Undo reverts BOTH notes and phrase automation, and Redo restores both!
        assert app.run_command("history.undo", toast=False).ok
        phr_u = app.controller.graph.get(p_id)
        assert len(phr_u.payload["notes"]) == 0
        assert "automations" not in phr_u.payload
        assert app.run_command("history.redo", toast=False).ok
        phr_r = app.controller.graph.get(p_id)
        assert len(phr_r.payload["notes"]) == 16
        assert len(phr_r.payload.get("automations") or []) == 1

        # 4. Offline `render.run` MUST bake the phrase's cutoff sweep automatically (Bar 1 dark -> Bar 4 bright!)
        tk_r = app.run_command(f"render.run {p_id} {v_id} seed=7", toast=False)
        assert tk_r.ok, tk_r.error
        tk_id = str(tk_r.data["node"]["id"])
        tk_n = app.controller.graph.get(tk_id)
        off_pcm, sr = read_audio_file(app.controller.blob_store.path_for(str(tk_n.payload["audio_sha256"])))
        hf_b1 = _high_freq_ratio(off_pcm[0 : 2 * sr], sr, cutoff_hz=1800.0)
        hf_b4 = _high_freq_ratio(off_pcm[6 * sr : 8 * sr], sr, cutoff_hz=1800.0)
        assert hf_b4 > hf_b1 * 5.0 and hf_b4 > 0.04, f"Phrase automation missed in render.run: b1={hf_b1:.4f}, b4={hf_b4:.4f}"

        dump_p = os.environ.get("WRK064_DUMP_WAV")
        if dump_p:
            out_p = Path(dump_p)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            i16 = np.clip(off_pcm * 32767.0, -32768, 32767).astype(np.int16)
            with wave.open(str(out_p), "wb") as wf:
                wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(sr)
                wf.writeframes(i16.tobytes())

        # 5. Live Phrase/Melody playback (`_sync_audio_for_melody`) MUST play the exact same sweep live!
        app._sync_audio_for_melody()
        app.audio.set_transport_gates(mix_enabled=True, notes_enabled=True)
        app.audio.playing = True
        app.audio.advancing = True
        app.audio.seek(0)
        live_b1 = np.concatenate([app.audio.fill(4096) for _ in range(int((2 * sr) // 4096))], axis=0)
        app.audio.seek(6 * sr)
        live_b4 = np.concatenate([app.audio.fill(4096) for _ in range(int((2 * sr) // 4096))], axis=0)
        l_hf1 = _high_freq_ratio(live_b1, sr, cutoff_hz=1800.0)
        l_hf4 = _high_freq_ratio(live_b4, sr, cutoff_hz=1800.0)
        assert l_hf4 > l_hf1 * 5.0 and l_hf4 > 0.04, f"Live phrase melody missed cutoff sweep: b1={l_hf1:.4f}, b4={l_hf4:.4f}"

        # 6. Editing the attached `curve` node MUST mark the downstream take `STALE`!
        assert not app.controller.graph.is_stale(tk_id)
        assert app.run_command(f"curve.add_point {cid} beat=8 value=0.95 interp=linear", toast=False).ok
        assert app.controller.graph.is_stale(tk_id)
    finally:
        app.close()


def test_pos02_phrase_auto_travels_to_track_and_track_overrides(tmp_path: Path) -> None:
    """POS-02: Phrase automation travels into repeated Track placements, while Track `voice:<id>` curves override where overlapping."""
    app = GessoStudioApp(tmp_path / "proj_wrk064_p2", enable_audio=True, start_audio_device=False)
    try:
        p_id = str(app.run_command('phrase.create name="SweepHook" bars=2', toast=False).data["node"]["id"])
        for i in range(8):
            assert app.run_command(f"note.add {p_id} pitch={36 if i % 2 == 0 else 48} beat={i} dur=0.75 vel=112", toast=False).ok
        v_id = str(
            app.run_command(
                'voice.create name="AcidTrack" role=instrument engine=wasm_synth cartridge=gestate_acid_303_v1',
                toast=False,
            ).data["node"]["id"]
        )
        assert app.run_command(f"voice.update {v_id} knob.cutoff=0.08 knob.resonance=0.80 knob.env_mod=0.25", toast=False).ok

        # Attach bright sweep `0.08 -> 0.92` directly to the phrase via `phrase.add_auto`!
        add_r = app.run_command(f"phrase.add_auto {p_id} param=knob.cutoff beat=0 dur=8 from=0.08 to=0.92", toast=False)
        assert add_r.ok, add_r.error
        tk_id = str(app.run_command(f"render.run {p_id} {v_id} seed=5", toast=False).data["node"]["id"])

        tr_id = str(app.run_command("track.create name=DoublePlace bars=4", toast=False).data["node"]["id"])
        ln_id = app.controller.graph.get(tr_id).payload["lanes"][0]["lane_id"]
        # Place the SAME take at beat 0 (bars 1-2) and beat 8 (bars 3-4)
        assert app.run_command(f"track.add_clip {tr_id} {tk_id} lane={ln_id} beat=0 channel=piano", toast=False).ok
        assert app.run_command(f"track.add_clip {tr_id} {tk_id} lane={ln_id} beat=8 channel=piano", toast=False).ok

        # Add a Track-level override ONLY on bars 3-4 (beats 8..16) clamping cutoff DARK (0.05 -> 0.05)!
        assert app.run_command(
            f"track.add_auto {tr_id} channel=voice:{v_id} param=knob.cutoff beat=8 dur=8 from=0.05 to=0.05",
            toast=False,
        ).ok

        b_res = app.run_command(f"track.render {tr_id} mixer=mix_master seed=5", toast=False)
        assert b_res.ok, b_res.error
        mix_n = app.controller.graph.get(str(b_res.data["node"]["id"]))
        pcm, sr = read_audio_file(app.controller.blob_store.path_for(str(mix_n.payload["audio_sha256"])))
        # Bar 2 (beats 4..8 -> 2..4 s): phrase sweep ends BRIGHT!
        hf_bar2 = _high_freq_ratio(pcm[2 * sr : 4 * sr], sr, cutoff_hz=1800.0)
        # Bar 4 (beats 12..16 -> 6..8 s): Track override forces it DARK!
        hf_bar4 = _high_freq_ratio(pcm[6 * sr : 8 * sr], sr, cutoff_hz=1800.0)
        assert hf_bar2 > hf_bar4 * 10.0 and hf_bar2 > 0.008, (
            f"Expected Bar 2 phrase bright ({hf_bar2:.4f}) >> Bar 4 track-dark override ({hf_bar4:.4f})"
        )
    finally:
        app.close()


def test_neg01_empty_hash_parity_and_remove_auto_validation(tmp_path: Path) -> None:
    """NEG-01: Phrases without automations omit `automations` for v1 hash parity; invalid `phrase.add_auto`/`remove_auto` fail cleanly."""
    app = GessoStudioApp(tmp_path / "proj_wrk064_n1", enable_audio=False, start_audio_device=False)
    try:
        p_id = str(app.run_command('phrase.create name="Plain" bars=2', toast=False).data["node"]["id"])
        phr = app.controller.graph.get(p_id)
        h0 = phr.content_hash
        assert "automations" not in phr.payload

        # Missing param fails cleanly
        bad = app.run_command(f"phrase.add_auto {p_id}", toast=False)
        assert not bad.ok
        assert app.controller.graph.get(p_id).content_hash == h0

        # Add then remove returns exact original hash!
        add_r = app.run_command(f"phrase.add_auto {p_id} param=knob.cutoff from=0.2 to=0.8", toast=False)
        assert add_r.ok
        assert "automations" in app.controller.graph.get(p_id).payload
        rem_r = app.run_command(f"phrase.remove_auto {p_id} knob.cutoff", toast=False)
        assert rem_r.ok
        assert "automations" not in app.controller.graph.get(p_id).payload
        assert app.controller.graph.get(p_id).content_hash == h0

        # Removing nonexistent automation fails cleanly
        bad_rem = app.run_command(f"phrase.remove_auto {p_id} nonexistent", toast=False)
        assert not bad_rem.ok
    finally:
        app.close()
