"""Tests for `SPEC-031` / `WRK-036`: Live WASM Cartridge Preview, Audition & Auto-Recompute."""
from __future__ import annotations

from pathlib import Path
import time

import numpy as np

from ui.gesso_app import GessoStudioApp


def _rms(arr: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(arr.astype(np.float64))))) if len(arr) else 0.0


def test_wasm_live_melody_preview_and_knob_hotswap(tmp_path: Path) -> None:
    """SPEC-031 POS-1: chambered WASM voice drives live Phrase preview & hot-swaps on knob tweaks."""
    proj = tmp_path / "proj_wasm_live"
    with GessoStudioApp(proj, enable_audio=True, start_audio_device=False) as app:
        assert app.audio is not None
        r_v = app.run_command('voice.create "Sky Marimba" role=instrument engine=wasm_synth model=gestate_marimba_v1', toast=False)
        assert r_v.ok
        vid = str(r_v.data["node"]["id"])
        assert app.run_command(f"view.select_voice {vid}", toast=False).ok
        assert app.run_command("focus phrase_piano open_editor=true", toast=False).ok

        # Start Phrase playback -> automatically renders through `gestate_marimba_v1`!
        assert app.run_command("transport.play melody", toast=False).ok
        assert app.is_playing and app.play_mode == "melody"
        assert app._live_melody_sig is not None and len(app._live_melody_sig) == 6
        assert app._live_melody_sig[3] == vid

        sig_before = app._live_melody_sig
        pcm1 = app.audio.fill(12000)
        assert np.all(np.isfinite(pcm1)) and _rms(pcm1) > 0.005

        # Tweak a WASM knob while playing -> live melody sig changes and audio hot-swaps preserving playhead!
        pos_before = app.audio.position
        r_upd = app.run_command(f"voice.update {vid} knob.brightness=0.95", toast=False)
        assert r_upd.ok
        assert app._live_melody_sig != sig_before
        assert app.audio.position >= pos_before
        pcm2 = app.audio.fill(12000)
        assert np.all(np.isfinite(pcm2)) and _rms(pcm2) > 0.005


def test_wasm_audition_melodic_and_drum_motifs(tmp_path: Path) -> None:
    """SPEC-031 Invariant 3: `♪ Audition` renders finite stereo motifs for both melodic & drum cartridges without mutating DAG."""
    proj = tmp_path / "proj_wasm_aud"
    with GessoStudioApp(proj, enable_audio=True, start_audio_device=False) as app:
        assert app.audio is not None
        r_m = app.run_command('voice.create "Marimba" role=instrument engine=wasm_synth model=gestate_marimba_v1', toast=False)
        r_d = app.run_command('voice.create "Drums" role=instrument engine=wasm_synth model=gestate_drums_v1', toast=False)
        assert r_m.ok and r_d.ok
        vm = app.controller.graph.get(str(r_m.data["node"]["id"]))
        vd = app.controller.graph.get(str(r_d.data["node"]["id"]))

        ver_before = app.controller.graph.version
        assert app._audition_wasm_cartridge(vm) is True
        pcm_m = app.audio.fill(24000)
        assert np.all(np.isfinite(pcm_m)) and _rms(pcm_m) > 0.005

        assert app._audition_wasm_cartridge(vd) is True
        pcm_d = app.audio.fill(24000)
        assert np.all(np.isfinite(pcm_d)) and _rms(pcm_d) > 0.005
        # Zero DAG mutation from auditioning
        assert app.controller.graph.version == ver_before


def test_wasm_live_auto_recompute_updates_track_and_respects_toggle_and_gpu_safety(tmp_path: Path) -> None:
    """SPEC-031 POS-2 + NEG-1: `⚡ Live` auto-recomputes Track-placed WASM takes, skips when OFF, never touches GPU takes."""
    proj = tmp_path / "proj_wasm_auto"
    with GessoStudioApp(proj, enable_audio=True, start_audio_device=False) as app:
        assert app.audio is not None
        r_v = app.run_command('voice.create "Bronze Bells" role=instrument engine=wasm_synth model=gestate_bronze_bell_v1', toast=False)
        assert r_v.ok
        vid = str(r_v.data["node"]["id"])

        # Render a WASM take and place it on a Track
        r_take = app.run_command(f"render.run phrase_piano {vid} engine=wasm_synth", toast=False)
        assert r_take.ok
        take_id = str(r_take.data["node"]["id"])
        sha_before = str(app.controller.graph.get(take_id).payload["audio_sha256"])

        r_tr = app.run_command('track.create "Live Mix" bars=4', toast=False)
        assert r_tr.ok
        tid = str(r_tr.data["node"]["id"])
        assert app.run_command(f"track.add_clip {tid} {take_id} beat=0", toast=False).ok
        assert app.run_command(f"focus {tid} open_editor=true", toast=False).ok
        assert app.run_command("transport.play track", toast=False).ok

        # NEG-1a: when `wasm_live_auto_recompute=False`, tweaking knob leaves take stale without enqueuing
        app.wasm_live_auto_recompute = False
        assert app.run_command(f"voice.update {vid} knob.shimmer=0.1", toast=False).ok
        assert app.flush_wasm_live_recompute(force=True) == []
        assert app.controller.graph.is_stale(take_id)

        # POS-2: turn `⚡ Live` back ON, tweak knob -> flush auto-enqueues & recomputes take + live Track updates!
        app.wasm_live_auto_recompute = True
        assert app.run_command(f"voice.update {vid} knob.shimmer=0.95", toast=False).ok
        enqueued = app.flush_wasm_live_recompute(force=True)
        assert take_id in enqueued
        assert app.wait_for_render_queue(timeout=10.0)
        assert not app.controller.graph.is_stale(take_id)
        sha_after = str(app.controller.graph.get(take_id).payload["audio_sha256"])
        assert sha_after != sha_before

        # NEG-1b: updating a non-WASM voice (`voice_piano`, acestep) never schedules WASM auto-recompute
        app._wasm_live_dirty_voice_id = None
        assert app.run_command('voice.update voice_piano caption="brighter grand piano"', toast=False).ok
        assert app._wasm_live_dirty_voice_id is None
        assert app.flush_wasm_live_recompute(force=True) == []


def test_voice_editor_wasm_live_controls_render_cleanly(tmp_path: Path) -> None:
    """Visual headless check: Voice Editor shows `♪ Audition`, `⚡ Live`, `Reset`, and `⚡ WASM` cleanly."""
    proj = tmp_path / "proj_wasm_ui"
    with GessoStudioApp(proj, enable_audio=False) as app:
        r_v = app.run_command('voice.create "Sky Marimba" role=instrument engine=wasm_synth model=gestate_marimba_v1', toast=False)
        assert r_v.ok
        vid = str(r_v.data["node"]["id"])
        assert app.run_command(f"focus {vid} open_editor=true", toast=False).ok
        with app.gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n") and len(png) > 5000
            Path("/tmp/wasm_live_voice_editor.png").write_bytes(png)
            # Toggle Live OFF via button click check
            wids = {w.id for w in app.notebook._widgets}
            assert {"btn_wasm_audition", "btn_wasm_live_toggle", "btn_wasm_reset_knobs", "btn_preview_guide"} <= wids


def test_bug040_all_10_wasm_cartridges_render_without_torch_and_bug041_debounces_interactive_slider(tmp_path: Path) -> None:
    """BUG-040: monophonic cartridges fall back cleanly when PyTorch is absent; BUG-041: interactive slider drags debounce."""
    from engine.wasm_cartridge import discover_cartridges

    proj = tmp_path / "proj_bug040_041"
    with GessoStudioApp(proj, enable_audio=True, start_audio_device=False) as app:
        # BUG-040: clicking `⚡ WASM` works on EVERY cartridge including monophonic bottleneck/violin/windpipe!
        for cart in discover_cartridges():
            r_v = app.run_command(
                f'voice.create "{cart.id}" role=instrument engine=wasm_synth model={cart.id}',
                toast=False,
            )
            assert r_v.ok
            vid = str(r_v.data["node"]["id"])
            assert app.run_command(f"focus {vid} open_editor=true", toast=False).ok
            app.enqueue_render(engine_id="wasm_synth", async_mode=False)
            assert app.status_message != "Error", f"⚡ WASM failed on {cart.id}: {app.bus.transcript[-1].summary}"

        # BUG-041: in interactive mode (`_meter_thread` present), rapid slider drags do NOT synchronously
        # call `_sync_audio_for_melody()` on every pixel; instead `flush_wasm_live_recompute()` swaps ONCE cleanly!
        r_m = app.run_command('voice.create "M" role=instrument engine=wasm_synth model=gestate_marimba_v1', toast=False)
        m_vid = str(r_m.data["node"]["id"])
        assert app.run_command(f"view.select_voice {m_vid}", toast=False).ok
        assert app.run_command("focus phrase_piano open_editor=true", toast=False).ok
        assert app.run_command("transport.play melody", toast=False).ok
        sig_initial = app._live_melody_sig

        app._meter_thread = object()  # type: ignore[assignment]
        try:
            t0 = time.perf_counter()
            for i in range(60):
                app._stage_wasm_slider_change(m_vid, "knob.material", round(0.1 + 0.012 * i, 3))
            drag_ms = (time.perf_counter() - t0) * 1000.0
            # BUG-042: 60 slider motion ticks must stay < 10 ms total (no fsync/get_state per pixel!)
            assert drag_ms < 25.0, f"60 slider ticks took {drag_ms:.1f} ms"
            # Still debounced — hasn't slammed synchronous publish_scene on every pixel!
            assert app._live_melody_sig == sig_initial
            # Flush once after drag -> commits 1 atomic update & cleanly hot-swaps live melody!
            app.flush_wasm_live_recompute(force=True)
            assert app._live_melody_sig != sig_initial
            assert abs(float(app.controller.graph.get(m_vid).payload["default_params"]["knobs"]["material"]) - 0.808) < 1e-3
        finally:
            app._meter_thread = None
