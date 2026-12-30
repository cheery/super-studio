"""Tests for `WRK-118` (`SPEC-103`): Dynamic WASM Polyphony Pooling & Voice Editor `Poly` Selector."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from engine.audio_io import write_audio_file
from engine.gesture_schema import ScoreNote
from engine.protocol import RenderRequest
from engine.wasm_cartridge import (
    normalize_polyphony_setting,
    partition_notes_for_polyphony_pool,
    resolve_cartridge,
)
from engine.wasm_synth_engine import WasmSynthEngine
from ui.gesso_app import GessoStudioApp


def _render_widgets(studio: GessoStudioApp, ui: Any) -> dict[str, dict[str, Any]]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}


def _assert_no_overlap(wmap: dict[str, dict[str, Any]], ids: list[str]) -> None:
    rects = [(wid, wmap[wid]["rect"]) for wid in ids if wid in wmap]
    for i, (id_a, a) in enumerate(rects):
        for id_b, b in rects[i + 1 :]:
            ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
            oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
            assert not (ox > 0.5 and oy > 0.5), f"Widget overlap `{id_a}` {a} vs `{id_b}` {b}"


def test_pos01_pos02_pos03_partitioner_and_normalize() -> None:
    """Verify `normalize_polyphony_setting` & tail-aware `partition_notes_for_polyphony_pool` (`SPEC-103`)."""
    assert normalize_polyphony_setting(None) is None
    assert normalize_polyphony_setting("native") is None
    assert normalize_polyphony_setting("default") is None
    assert normalize_polyphony_setting("auto") == "auto"
    assert normalize_polyphony_setting(24) == 24
    assert normalize_polyphony_setting("18v") == 18

    for bad in ("abc", 0, -4, 999, "100"):
        with pytest.raises(ValueError):
            normalize_polyphony_setting(bad)

    # Dense 18-note sparkling cloud within 0.6s
    dense_cloud = [
        ScoreNote(start_sec=i * 0.035, end_sec=i * 0.035 + 0.18, pitch=60 + (i % 14), velocity=0.82)
        for i in range(18)
    ]

    # POS-01: Native keeps strictly 1 instance
    b_nat = partition_notes_for_polyphony_pool(dense_cloud, native_voices=6, polyphony=None, ring_tail_sec=1.0)
    assert len(b_nat) == 1 and len(b_nat[0]) == 18

    # POS-02: 24-voice pool splits 18 overlapping ringing notes cleanly across 3 instances (<= 6 each!)
    b_24 = partition_notes_for_polyphony_pool(dense_cloud, native_voices=6, polyphony=24, ring_tail_sec=1.0)
    assert len(b_24) == 3
    assert sum(len(b) for b in b_24) == 18
    assert all(len(b) <= 6 for b in b_24)

    # POS-03: Auto uses ONLY 1 instance on sparse melody (0 extra CPU cost!)
    sparse = [
        ScoreNote(start_sec=0.0, end_sec=0.25, pitch=60, velocity=0.8),
        ScoreNote(start_sec=1.5, end_sec=1.75, pitch=64, velocity=0.8),
        ScoreNote(start_sec=3.0, end_sec=3.25, pitch=67, velocity=0.8),
    ]
    b_sparse = partition_notes_for_polyphony_pool(sparse, native_voices=6, polyphony="auto", ring_tail_sec=0.8)
    assert len(b_sparse) == 1

    # POS-04: Monophonic cartridge (1v) with polyphony=4 splits a 4-note chord across 4 instances
    chord4 = [ScoreNote(start_sec=0.0, end_sec=1.0, pitch=p, velocity=0.8) for p in (60, 64, 67, 71)]
    b_mono4 = partition_notes_for_polyphony_pool(chord4, native_voices=1, polyphony=4, ring_tail_sec=0.4)
    assert len(b_mono4) == 4 and all(len(b) == 1 for b in b_mono4)


def test_pos02_real_marimba_cloud_render_native_vs_24_and_earcheck_wav() -> None:
    """Real WASM render (`gestate_marimba_v1`): 20-note cloud Native vs 24-voice pooled preserves ringing tails with zero clipping."""
    cart = resolve_cartridge("gestate_marimba_v1")
    assert cart is not None
    nat_v = len(next(iter(cart.polyphony_banks.values())))

    # Rapid shimmering 20-note cloud in D dorian over 1.2 seconds (ringing tails overlap heavily!)
    scale = [62, 64, 65, 67, 69, 71, 72, 74, 76, 77, 79, 81, 83, 84, 86]
    notes = [
        {"start_beat": round(i * 0.12, 3), "dur_beats": 0.25, "pitch": scale[i % len(scale)], "velocity": 92}
        for i in range(20)
    ]

    eng = WasmSynthEngine()
    try:
        req_nat = RenderRequest(
            phrase_notes=notes,
            lyrics_text="",
            bpm=120.0,
            key="D dorian",
            length_bars=2.0,
            voice_name="Cloud Marimba",
            voice_role="instrument",
            caption="",
            model_ref="gestate_marimba_v1",
            seed=42,
            sample_rate=48000,
            params={"cartridge_id": "gestate_marimba_v1", "skip_eval": True},
        )
        res_nat = eng.render(req_nat)
        assert res_nat.metrics["pool_instances"] == 1
        assert res_nat.metrics["effective_polyphony"] == nat_v

        req_24 = RenderRequest(
            phrase_notes=notes,
            lyrics_text="",
            bpm=120.0,
            key="D dorian",
            length_bars=2.0,
            voice_name="Cloud Marimba",
            voice_role="instrument",
            caption="",
            model_ref="gestate_marimba_v1",
            seed=42,
            sample_rate=48000,
            params={"cartridge_id": "gestate_marimba_v1", "polyphony": 24, "skip_eval": True},
        )
        res_24 = eng.render(req_24)
        assert res_24.metrics["pool_instances"] >= 2
        assert res_24.metrics["effective_polyphony"] >= 24
        assert float(np.max(np.abs(res_24.audio))) <= 0.965

        # Ringing sustain energy during and just after the cloud (0.6s..2.2s) must be richer without voice stealing!
        sr = res_24.sample_rate
        rms_nat = float(np.sqrt(np.mean(res_nat.audio[int(0.6 * sr) : int(2.2 * sr)] ** 2)))
        rms_24 = float(np.sqrt(np.mean(res_24.audio[int(0.6 * sr) : int(2.2 * sr)] ** 2)))
        assert rms_24 > rms_nat * 1.05, f"Expected richer pooled sustain: 24v RMS={rms_24:.4f} vs native RMS={rms_nat:.4f}"

        # Write side-by-side ear-check WAV (Native -> 0.5s silence -> 24-Voice Pooled)
        gap = np.zeros((int(0.5 * sr), 2), dtype=np.float32)
        demo = np.concatenate([res_nat.audio, gap, res_24.audio], axis=0)
        write_audio_file(Path("/tmp/wrk118_marimba_native_vs_24.wav"), demo, sr)
    finally:
        eng.close()


def test_pos04_neg01_command_bus_and_voice_editor_ui_screenshots(tmp_path: Path) -> None:
    """POS-04 & NEG-01: `voice.update polyphony=...`, Undo, fail-closed validation, and Voice Editor `Poly` UI at 1280 & 1024."""
    with GessoStudioApp(tmp_path / "proj_wrk118", clean_starter=True, enable_audio=False) as studio:
        r_v = studio.run_command('voice.create "Cloud Marimba" engine=wasm_synth model=gestate_marimba_v1')
        assert r_v.ok
        vid = str(r_v.data["node"]["id"])

        # Default omits `polyphony` (zero v1 hash drift)
        assert "polyphony" not in (studio.controller.graph.get(vid).payload.get("default_params") or {})

        # Set polyphony=24 -> persists + Undo reverts cleanly
        r_up = studio.run_command(f"voice.update {vid} polyphony=24")
        assert r_up.ok
        assert studio.controller.graph.get(vid).payload["default_params"]["polyphony"] == 24
        assert studio.run_command("undo").ok
        assert "polyphony" not in studio.controller.graph.get(vid).payload["default_params"]
        assert studio.run_command("redo").ok
        assert studio.controller.graph.get(vid).payload["default_params"]["polyphony"] == 24

        # NEG-01: invalid polyphony fails closed with zero mutation
        h_before = studio.controller.graph.get(vid).content_hash
        assert not studio.run_command(f"voice.update {vid} polyphony=999").ok
        assert not studio.run_command(f"voice.update {vid} polyphony=bogus").ok
        assert studio.controller.graph.get(vid).content_hash == h_before

        # Set back to native removes key cleanly
        assert studio.run_command(f"voice.update {vid} polyphony=native").ok
        assert "polyphony" not in studio.controller.graph.get(vid).payload["default_params"]

        # Focus voice in Gesso Voice Editor and verify `voice_wasm_poly_sel` at 1280x720 & 1024x720
        assert studio.run_command(f"view.focus {vid} open_editor=true").ok
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap = _render_widgets(studio, ui)
            assert "voice_wasm_poly_sel" in wmap
            _assert_no_overlap(
                wmap,
                ["voice_wasm_cart_sel", "btn_voice_wasm_browse", "btn_voice_wasm_rnd", "voice_wasm_poly_sel"],
            )
            # Change dropdown to "24" -> updates voice immediately
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "voice_wasm_poly_sel", "value": "24"})
            wmap2 = _render_widgets(studio, ui)
            assert studio.controller.graph.get(vid).payload["default_params"]["polyphony"] == 24
            Path("/tmp/wrk118_voice_poly_1280.png").write_bytes(ui.render_png())

        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_n:
            wmap_n = _render_widgets(studio, ui_n)
            assert "voice_wasm_poly_sel" in wmap_n
            _assert_no_overlap(
                wmap_n,
                ["voice_wasm_cart_sel", "btn_voice_wasm_browse", "btn_voice_wasm_rnd", "voice_wasm_poly_sel"],
            )
            Path("/tmp/wrk118_voice_poly_1024.png").write_bytes(ui_n.render_png())


def test_bug133_stereopad_dense_cloud_crackle_eliminated_by_auto_and_warns_when_saturated() -> None:
    """BUG-133: Dense long-release `gestate_stereopad_v1` phrase warns on voice-steal clicks at `poly=12` and renders 0-crackle at `poly=auto`."""
    # 40 rapid overlapping notes across 2.0s (~28+ simultaneously ringing with stereopad's 0.95s release tail!)
    scale = [45, 48, 52, 55, 57, 60, 62, 64, 67, 69, 71, 72]
    dense_pad = [
        {"start_beat": round(i * 0.10, 3), "dur_beats": 0.35, "pitch": scale[i % len(scale)], "velocity": 88}
        for i in range(40)
    ]

    eng = WasmSynthEngine()
    try:
        req_12 = RenderRequest(
            phrase_notes=tuple(dense_pad),
            lyrics_text="",
            bpm=120.0,
            key="C major",
            length_bars=2.0,
            voice_name="Pad",
            voice_role="instrument",
            caption="",
            model_ref="gestate_stereopad_v1",
            seed=42,
            sample_rate=48000,
            params={"cartridge_id": "gestate_stereopad_v1", "polyphony": 12, "skip_eval": True},
        )
        res_12 = eng.render(req_12)
        assert res_12.metrics["voice_steals"] > 0
        assert any("Voice bank saturated" in w for w in res_12.warnings)

        req_auto = RenderRequest(
            phrase_notes=tuple(dense_pad),
            lyrics_text="",
            bpm=120.0,
            key="C major",
            length_bars=2.0,
            voice_name="Pad",
            voice_role="instrument",
            caption="",
            model_ref="gestate_stereopad_v1",
            seed=42,
            sample_rate=48000,
            params={"cartridge_id": "gestate_stereopad_v1", "polyphony": "auto", "skip_eval": True},
        )
        res_auto = eng.render(req_auto)
        assert res_auto.metrics["voice_steals"] == 0
        assert not any("Voice bank saturated" in w for w in res_auto.warnings)
        max_jmp_auto = float(np.max(np.abs(np.diff(res_auto.audio, axis=0))))
        assert max_jmp_auto < 0.08, f"Expected click-free Auto render, got max_jmp={max_jmp_auto:.4f}"
    finally:
        eng.close()

