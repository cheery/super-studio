"""Offline & audio-DSP tests for `WRK-062` / `SPEC-055`:
Continuous per-block WASM Synth & WASM FX knob automation curves in both live playback and offline bounce.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import wave

import numpy as np

from engine.audio_io import read_audio_file
from engine.mixer_dsp import process_fx_chain
from engine.protocol import RenderRequest
from engine.wasm_synth_engine import WasmSynthEngine
from ui.gesso_app import GessoStudioApp


def _high_freq_ratio(stereo: np.ndarray, sr: int, cutoff_hz: float = 1800.0) -> float:
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1]) if stereo.ndim == 2 else stereo
    if len(mono) < 256:
        return 0.0
    spec = np.abs(np.fft.rfft(mono * np.hanning(len(mono)))) ** 2
    freqs = np.fft.rfftfreq(len(mono), d=1.0 / float(sr))
    tot = float(np.sum(spec)) + 1e-12
    hi = float(np.sum(spec[freqs >= cutoff_hz]))
    return hi / tot


def test_pos01_wasm_fx_continuous_wet_curve_sweeps_smoothly() -> None:
    """POS-01: Per-block `slot_changes` inside `wasm_worker.mjs` smoothly automates `gestate_chalk_bow_v1` `wet` 0.0 -> 1.0."""
    sr = 48000
    dur = 4.0
    n = int(sr * dur)
    t = np.arange(n, dtype=np.float32) / float(sr)
    tone = (0.35 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    stereo = np.stack([tone, tone], axis=1)

    # First half wet=0.0 (pure sine!), second half sweeps up to wet=0.95 (bright metallic chalk overtones!)
    wet_curve = np.concatenate([np.zeros(n // 2, dtype=np.float64), np.linspace(0.0, 0.95, n - n // 2, dtype=np.float64)])
    out, _tail = process_fx_chain(
        stereo,
        sr,
        [{"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_chalk_bow_v1", "knobs": {"wet": 0.0, "ponticello": 0.8, "pressure": 0.7, "chalk": 0.85}}],
        extend_tail=False,
        fx_knob_curves={0: {"wet": wet_curve, "nonexistent_knob": wet_curve}},
    )
    hf_dry = _high_freq_ratio(out[: sr], sr, cutoff_hz=1500.0)
    hf_wet = _high_freq_ratio(out[-sr:], sr, cutoff_hz=1500.0)
    assert hf_dry < 1e-5, f"Expected pure dry sine in first second, got hf_dry={hf_dry:.6f}"
    assert hf_wet > hf_dry * 1000.0 and float(np.max(np.abs(out[-sr:] - stereo[-sr:]))) > 0.08, (
        f"Expected strong chalk modulation in final second, got hf_wet={hf_wet:.6f}"
    )
    assert np.isfinite(out).all()


def test_pos02_pos03_neg01_acid_303_cutoff_sweep_live_offline_and_midi_cc(tmp_path: Path) -> None:
    """POS-02, POS-03 & NEG-01: Acid 303 `cutoff` curve recorded via MIDI CC sweeps identically in live & offline bounce."""
    app = GessoStudioApp(tmp_path / "proj_wrk062", enable_audio=True, start_audio_device=False)
    try:
        # 1. Create a 4-bar Acid 303 bassline phrase + voice + static take
        p_id = str(app.run_command('phrase.create name="AcidLine" bars=4', toast=False).data["node"]["id"])
        for i in range(16):
            pitch = 36 if i % 4 != 2 else 48
            assert app.run_command(f"note.add {p_id} pitch={pitch} beat={i} dur=0.75 vel=112", toast=False).ok
        v_id = str(
            app.run_command(
                'voice.create name="Acid303" role=instrument engine=wasm_synth cartridge=gestate_acid_303_v1',
                toast=False,
            ).data["node"]["id"]
        )
        # Start with dark closed cutoff
        assert app.run_command(f"voice.update {v_id} knob.cutoff=0.08 knob.resonance=0.82 knob.env_mod=0.55", toast=False).ok
        tk_id = str(app.run_command(f"render.run {p_id} {v_id} seed=7", toast=False).data["node"]["id"])

        tr_id = str(app.run_command("track.create name=AcidSweep bars=4", toast=False).data["node"]["id"])
        ln_id = app.controller.graph.get(tr_id).payload["lanes"][0]["lane_id"]
        assert app.run_command(f"track.add_clip {tr_id} {tk_id} lane={ln_id} beat=0 channel=piano", toast=False).ok
        assert app.run_command(f"view.focus {tr_id} open_editor=true", toast=False).ok

        # 2. POS-03: Bind CC 74 -> Acid303 `knob.cutoff` and record a 4-bar sweep (0.05 -> 0.95) via `midi.cc_rec_*`!
        assert app.run_command(f"midi.learn voice_knob {v_id} knob.cutoff cc=74", toast=False).ok
        assert app.run_command(f"midi.cc_rec_start {tr_id}", toast=False).ok
        for step in range(9):
            beat = step * 2.0
            cc_v = int(round(6 + 118 * (step / 8.0)))
            assert app.run_command(f"midi.cc 74 {cc_v} beat={beat:.2f}", toast=False).ok
        stop_r = app.run_command("midi.cc_rec_stop", toast=False)
        assert stop_r.ok and stop_r.data["curves_created"] == 1

        # 3. Also attach `gestate_chalk_bow_v1` FX to `ch_piano` + sweep its `wet` from 0.0 -> 0.85 via CC 11!
        fx_id = str(app.controller.graph.get("ch_piano").payload.get("fx_chain_node_id") or "")
        if not fx_id or fx_id not in app.controller.graph:
            fx_n = app.controller.graph.create_node("fx_chain", {"modules": [], "preset": "custom"}, name="PianoFX")
            fx_id = fx_n.id
            ch_p = app.controller.graph.get("ch_piano").payload_copy()
            ch_p["fx_chain_node_id"] = fx_id
            app.controller.update_node("ch_piano", {"payload": ch_p})
        assert app.run_command(f"fx.add_module {fx_id} type=wasm_fx cartridge=gestate_chalk_bow_v1", toast=False).ok
        mi = len(app.controller.graph.get(fx_id).payload["modules"]) - 1
        assert app.run_command(f"midi.learn fx_param {fx_id} {mi}:knob.wet cc=11", toast=False).ok
        assert app.run_command(f"midi.cc_rec_start {tr_id}", toast=False).ok
        assert app.run_command("midi.cc 11 0 beat=0.0", toast=False).ok
        assert app.run_command("midi.cc 11 0 beat=8.0", toast=False).ok
        assert app.run_command("midi.cc 11 112 beat=16.0", toast=False).ok
        stop_fx = app.run_command("midi.cc_rec_stop", toast=False)
        assert stop_fx.ok and stop_fx.data["curves_created"] == 1

        # 4. Offline bounce (`track.render`) must show dramatic high-frequency filter opening Bar 1 -> Bar 4!
        b_res = app.run_command(f"track.render {tr_id} mixer=mix_master seed=7", toast=False)
        assert b_res.ok, b_res.error
        mix_n = app.controller.graph.get(str(b_res.data["node"]["id"]))
        off_pcm, sr = read_audio_file(app.controller.blob_store.path_for(str(mix_n.payload["audio_sha256"])))
        hf_bar1 = _high_freq_ratio(off_pcm[0 : 2 * sr], sr, cutoff_hz=1800.0)
        hf_bar4 = _high_freq_ratio(off_pcm[6 * sr : 8 * sr], sr, cutoff_hz=1800.0)
        assert hf_bar4 > hf_bar1 * 6.0 and hf_bar4 > 0.05, f"Expected Acid 303 cutoff+FX sweep: bar1={hf_bar1:.4f}, bar4={hf_bar4:.4f}"

        # Save audition WAV for ear-check!
        aud_p = Path("/home/henri/.gemini/antigravity-cli/brain/12da3a7e-74cd-4a1a-b1cf-f2c240f7a655/scratch/wrk062_acid_cutoff_sweep.wav")
        aud_p.parent.mkdir(parents=True, exist_ok=True)
        i16 = np.clip(off_pcm * 32767.0, -32768, 32767).astype(np.int16)
        with wave.open(str(aud_p), "wb") as wf:
            wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(sr)
            wf.writeframes(i16.tobytes())

        # 5. Live Track playback (`_sync_audio_for_track`) must match offline Bar 1 -> Bar 4 brightening!
        assert app._sync_audio_for_track()
        app.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
        app.audio.playing = True
        app.audio.advancing = True
        app.audio.seek(0)
        live_b1 = np.concatenate([app.audio.fill(4096) for _ in range(int((2 * sr) // 4096))], axis=0)
        app.audio.seek(6 * sr)
        live_b4 = np.concatenate([app.audio.fill(4096) for _ in range(int((2 * sr) // 4096))], axis=0)
        l_hf1 = _high_freq_ratio(live_b1, sr, cutoff_hz=1800.0)
        l_hf4 = _high_freq_ratio(live_b4, sr, cutoff_hz=1800.0)
        assert l_hf4 > l_hf1 * 6.0 and l_hf4 > 0.05, f"Live playback missed cutoff sweep: b1={l_hf1:.4f}, b4={l_hf4:.4f}"
    finally:
        app.close()
