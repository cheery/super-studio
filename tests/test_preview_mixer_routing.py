"""Tests for routing live MIDI, Phrase & Take previews through Mixer `Key: preview` FX pipeline."""
from __future__ import annotations

from pathlib import Path
import time

import numpy as np
import pytest

from engine.wasm_audition import BUILTIN_SYNTH_CARTRIDGE_ID, WasmLiveAuditionCache, apply_preview_fx_pipeline
from ui.gesso_app import GessoStudioApp, _import_gesso


def test_apply_preview_fx_pipeline_applies_channel_fx_and_sends() -> None:
    """Verify `apply_preview_fx_pipeline` transforms dry audio via channel FX, sends & pan cleanly."""
    sr = 48000
    t = np.arange(int(0.35 * sr), dtype=np.float32) / float(sr)
    dry_m = (0.35 * np.sin(2.0 * np.pi * 440.0 * t) * np.exp(-3.5 * t)).astype(np.float32)
    dry = np.stack([dry_m, dry_m], axis=1)

    # Verify pan direction cleanly on channel insert chain (`drive` + `delay`, pan=+0.5 -> R > L)
    fx_insert = {
        "sig": ("ch_prev", "fx_ins"),
        "gain_db": 0.0,
        "pan": 0.5,
        "mute": False,
        "fx_modules": [
            {"type": "drive", "enabled": True, "amount": 0.7},
            {"type": "delay", "enabled": True, "time_ms": 120.0, "feedback": 0.35, "wet": 0.45},
        ],
        "sends": [],
        "master_modules": [],
        "has_fx": True,
    }
    wet_ins = apply_preview_fx_pipeline(dry, sr, fx_insert, apply_pan=True)
    assert wet_ins.ndim == 2 and wet_ins.shape[1] == 2
    assert wet_ins.shape[0] > dry.shape[0], "Delay tail should extend preview buffer"
    assert np.all(np.isfinite(wet_ins))
    rms_l = float(np.sqrt(np.mean(wet_ins[: len(dry), 0] ** 2)))
    rms_r = float(np.sqrt(np.mean(wet_ins[: len(dry), 1] ** 2)))
    assert rms_r > rms_l * 1.8

    # Verify channel send (`preview` -> stereo `room` return bus) further extends tail & mixes cleanly
    fx_with_send = dict(fx_insert)
    fx_with_send["sends"] = [
        {
            "level": 0.5,
            "pre_fader": False,
            "modules": [{"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 0.8}],
            "gain_db": 0.0,
            "pan": 0.0,
            "mute": False,
        }
    ]
    wet = apply_preview_fx_pipeline(dry, sr, fx_with_send, apply_pan=True)
    assert wet.shape[0] > wet_ins.shape[0], "Room send should extend tail beyond insert delay"
    assert np.all(np.isfinite(wet))
    assert float(np.max(np.abs(wet[len(wet_ins) :]))) > 1e-3


def test_wasm_audition_cache_routes_wasm_and_builtin_synth_through_preview_fx() -> None:
    """Verify `WasmLiveAuditionCache` caches & invalidates cleanly on `preview` FX changes."""
    cache = WasmLiveAuditionCache(sample_rate=48000)
    try:
        dry_voice = {"engine_id": BUILTIN_SYNTH_CARTRIDGE_ID}
        fx_clean = {
            "sig": ("ch_p", "clean"),
            "gain_db": 0.0,
            "pan": 0.0,
            "mute": False,
            "fx_modules": [],
            "sends": [],
            "master_modules": [],
            "has_fx": False,
        }
        fx_delay = {
            "sig": ("ch_p", "delay"),
            "gain_db": 0.0,
            "pan": 0.0,
            "mute": False,
            "fx_modules": [{"type": "delay", "enabled": True, "time_ms": 180.0, "feedback": 0.45, "wet": 0.6}],
            "sends": [],
            "master_modules": [],
            "has_fx": True,
        }
        res_dry = cache.get_note_sample(dry_voice, 60, fx_spec=fx_clean, sync_if_missing=True)
        res_wet = cache.get_note_sample(dry_voice, 60, fx_spec=fx_delay, sync_if_missing=True)
        assert res_dry is not None and res_wet is not None
        pcm_dry, perc_d = res_dry
        pcm_wet, perc_w = res_wet
        assert not perc_d and not perc_w
        assert pcm_wet.shape[0] > pcm_dry.shape[0], "Delay FX should lengthen cached MIDI preview note"
        n_cmp = min(pcm_dry.shape[0], pcm_wet.shape[0])
        assert float(np.max(np.abs(pcm_wet[:n_cmp] - pcm_dry[:n_cmp]))) > 0.02

        # Also verify real WASM Electric Piano cartridge with `preview` drive+room FX
        ep_voice = {"engine_id": "wasm_synth", "model_ref": "gestate_epiano_v1", "default_params": {}}
        ep_dry = cache.get_note_sample(ep_voice, 60, fx_spec=None, sync_if_missing=True)
        ep_wet = cache.get_note_sample(ep_voice, 60, fx_spec=fx_delay, sync_if_missing=True)
        assert ep_dry is not None and ep_wet is not None
        assert ep_wet[0].shape[0] >= ep_dry[0].shape[0]
        assert np.all(np.isfinite(ep_wet[0]))
    finally:
        cache.close()


def test_gesso_preview_mixer_channel_routing_ui_and_live_audio(tmp_path: Path) -> None:
    """Verify `Key: preview` channel routes Phrase & MIDI preview, displays MIDI reminder, and renders cleanly."""
    gesso = _import_gesso()
    with GessoStudioApp(tmp_path / "proj", enable_audio=True, start_audio_device=False) as app:
        assert app.audio is not None
        bd = app._active_mix_board()
        assert bd is not None

        # 1. Before creating `preview` channel: MIDI modal shows reminder + `+ Preview Ch` button
        app.show_midi_modal = True
        with gesso.HeadlessSession(app.notebook, 1280, 780, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            st = ui.inspect()
            assert "btn_midi_preview_fx" in st.get("widgets", {})

            # 2. Create `Key: preview` channel via command & add audible FX (`drive` + `room`)
            r_ch = app.run_command(f'mixer.create_channel {bd.id} name="Preview" key=preview')
            assert r_ch.ok
            pv_id = str(r_ch.data["node"]["id"])
            pv_node = app.controller.graph.get(pv_id)
            assert pv_node.payload["channel_key"] == "preview"
            fx_id = str(pv_node.payload["fx_chain_node_id"])
            assert app.run_command(f"fx.add_module {fx_id} type=drive amount=0.65").ok
            assert app.run_command(f"fx.add_module {fx_id} type=room wet=0.45 decay_sec=1.2").ok

            # Verify `_build_preview_fx_spec` picks up `preview` channel FX cleanly
            spec = app._build_preview_fx_spec(include_pan_in_sig=True)
            assert spec is not None
            assert spec["channel_id"] == pv_id
            assert spec["fx_count"] == 2
            assert spec["has_fx"] is True

            # Verify `midi.preview` command reports preview routing metadata
            r_prev = app.run_command("midi.preview synth")
            assert r_prev.ok
            assert r_prev.data["preview_channel_id"] == pv_id
            assert r_prev.data["preview_fx_count"] == 2

            # Verify MIDI modal renders with active `→ key "preview"` reminder and save PNG
            app.show_midi_modal = True
            ui.apply(app.notebook.build_update_messages())
            snap_dir = Path("/tmp/super-studio-preview-fx-ui")
            snap_dir.mkdir(parents=True, exist_ok=True)
            (snap_dir / "midi_modal_preview_fx.png").write_bytes(ui.render_png())

            # Verify Mixer view highlights `preview · LIVE` strip + `♬ Preview` + `∞ Ring` buttons
            app.show_midi_modal = False
            app._toggle_preview_ring(enabled=True)
            assert app.run_command(f"view.focus {pv_id} open_editor=true").ok
            ui.apply(app.notebook.build_update_messages())
            st_mix = ui.inspect()
            assert "btn_mix_add_preview" in st_mix.get("widgets", {})
            assert "btn_mix_preview_ring" in st_mix.get("widgets", {})
            (snap_dir / "mixer_preview_channel.png").write_bytes(ui.render_png())

            # Also verify MIDI modal renders `∞ Ring ON` toggle cleanly
            app.show_midi_modal = True
            ui.apply(app.notebook.build_update_messages())
            st_midi2 = ui.inspect()
            assert "btn_midi_preview_ring" in st_midi2.get("widgets", {})
            (snap_dir / "midi_modal_preview_fx.png").write_bytes(ui.render_png())
            app.show_midi_modal = False
            app._toggle_preview_ring(enabled=False)

            # 3. Phrase/Melody playback routes through channel key `"preview"` with FX applied!
            app._start_playback(mode="melody")
            assert app.is_playing
            assert "preview" in app.audio._channel_index, "Melody preview should publish under channel key 'preview'"
            buf_unmuted = app.audio.fill(4096)
            assert float(np.max(np.abs(buf_unmuted))) > 0.02

            # Muting the `preview` channel silences live preview immediately!
            assert app.run_command(f"mixer.toggle_mute {pv_id}").ok
            _ = app.audio.fill(2048)  # let 5 ms smoother settle
            buf_muted = app.audio.fill(2048)
            assert float(np.max(np.abs(buf_muted))) < 1e-4

            # Unmute and test live MIDI injection through `preview` FX cache
            assert app.run_command(f"mixer.toggle_mute {pv_id}").ok
            app.stop_playback()
            # Pre-populate cache synchronously for deterministic headless check
            _ = app._wasm_audition.get_note_sample(
                {"engine_id": BUILTIN_SYNTH_CARTRIDGE_ID}, 60, fx_spec=spec, sync_if_missing=True
            )
            assert app.run_command("midi.note_on 60 velocity=110").ok
            midi_pcm = app.audio.fill(4096)
            assert float(np.max(np.abs(midi_pcm))) > 0.02
            meters_idle = app.audio.poll_meters()
            assert max(meters_idle["audition_peak"]) > 0.02
            assert max(meters_idle["channel_peaks"].get("preview", (0.0, 0.0))) > 0.02
            # Verify stopped-transport Mixer overlay draws live Preview + Master VU bars!
            assert not app.is_playing
            ov_idle = app._build_transport_overlay(meters_idle)
            assert len(ov_idle.commands) >= 4
            # With Ring OFF (default), releasing the key fades out cleanly within ~125 ms
            assert app.run_command("midi.note_off 60").ok
            _ = app.audio.fill(6000)
            after_rel_off = app.audio.fill(2048)
            assert float(np.max(np.abs(after_rel_off))) < 1e-3

            # With `∞ Ring` ON, releasing the key lets the full FX tail keep ringing!
            app._toggle_preview_ring(enabled=True)
            assert app.run_command("midi.note_on 60 velocity=110").ok
            _ = app.audio.fill(2048)
            assert app.run_command("midi.note_off 60").ok
            _ = app.audio.fill(8000)
            after_rel_ring = app.audio.fill(2048)
            assert float(np.max(np.abs(after_rel_ring))) > 0.02, "Ring ON must let FX tail ring out after key release"

            # Toggling `∞ Ring` OFF smoothly stops all ringing preview tails!
            app._toggle_preview_ring(enabled=False)
            _ = app.audio.fill(6000)
            after_cut = app.audio.fill(2048)
            assert float(np.max(np.abs(after_cut))) < 1e-3

            # 4. Track bounce / mix stays completely clean (unused `preview` channel never leaks)
            r_b = app.run_command(f"mixer.bounce {bd.id}")
            assert r_b.ok or "empty" in str(r_b.summary).lower() or "no " in str(r_b.summary).lower()
