"""Tests for SPEC-021 / WRK-024: Parametric Voice Sample Synthesizer & Timbre Designer.

Verifies pure-NumPy vocal-tract synthesis (`synth`, `sculpt`, `morph`), acoustic
spectral-centroid shifts, parameter validation, DAG `voice.synthesize_ref` provenance
& recompute, and end-to-end Gesso headless `🎙 Designer` modal + golden PNGs.
"""
from __future__ import annotations

import os
from pathlib import Path
import numpy as np
import pytest

from engine.audio_io import write_audio_file
from engine.voice_designer import (
    VOICE_DESIGNER_PRESETS,
    VoiceDesignSpec,
    compute_spectral_centroid_hz,
    list_voice_library,
    synthesize_voice_sample,
)
from ui.commands import CommandBus, format_command
from ui.gesso_app import GessoStudioApp, _import_gesso
from ui.server import StudioApp


def _click_widget(ui: object, studio: GessoStudioApp, widget_id: str) -> None:
    rect = None
    for w in studio.notebook._widgets:
        if w.id == widget_id and w.rect is not None:
            rect = w.rect
            break
    assert rect is not None, f"Widget `{widget_id}` not found"
    x, y, rw, rh = rect
    ui.click(x + rw * 0.5, y + rh * 0.5)


# ---------------------------------------------------------------------------
# 1. SPEC-021 Example 1: Pure Synthetic Non-Existing Singers (`mode="synth"`)
# ---------------------------------------------------------------------------


def test_spec021_example_1_pure_synthetic_singers_and_spectral_contrast() -> None:
    deep_bass, sr_a, m_a = synthesize_voice_sample(
        VoiceDesignSpec(
            mode="synth",
            formant_shift=-3.5,
            pitch_bias=-6.0,
            warmth=0.6,
            grit=0.35,
            brightness=-0.3,
            breathiness=0.08,
            duration_sec=2.5,
            seed=42,
        )
    )
    bright_sop, sr_b, m_b = synthesize_voice_sample(
        VoiceDesignSpec(
            mode="synth",
            formant_shift=3.5,
            pitch_bias=7.0,
            warmth=-0.2,
            grit=0.0,
            brightness=0.55,
            breathiness=0.45,
            duration_sec=2.5,
            seed=42,
        )
    )
    assert sr_a == 48000 and sr_b == 48000
    assert deep_bass.ndim == 2 and deep_bass.shape[1] == 2
    assert np.all(np.isfinite(deep_bass)) and np.all(np.isfinite(bright_sop))
    assert float(np.max(np.abs(deep_bass))) == pytest.approx(0.89, abs=0.02)
    assert float(np.max(np.abs(bright_sop))) == pytest.approx(0.89, abs=0.02)
    assert len(deep_bass) == int(round(2.5 * 48000))

    c_a = float(m_a["spectral_centroid_hz"])
    c_b = float(m_b["spectral_centroid_hz"])
    assert c_b > c_a * 1.35, f"Expected bright soprano ({c_b} Hz) >> deep bass ({c_a} Hz)"

    # Determinism check: same seed -> bit-exact match
    repeat_bass, _, _ = synthesize_voice_sample(
        VoiceDesignSpec(
            mode="synth",
            formant_shift=-3.5,
            pitch_bias=-6.0,
            warmth=0.6,
            grit=0.35,
            brightness=-0.3,
            breathiness=0.08,
            duration_sec=2.5,
            seed=42,
        )
    )
    assert np.array_equal(deep_bass, repeat_bass)


# ---------------------------------------------------------------------------
# 2. SPEC-021 Example 2 & 4: Sculpt, Dual-Voice Morph & Validation Guards
# ---------------------------------------------------------------------------


def test_spec021_example_2_sculpt_morph_and_validation_guards(tmp_path: Path) -> None:
    # Create two distinct synthetic dry reference WAVs
    low_wav, sr, _ = synthesize_voice_sample(
        VoiceDesignSpec(mode="synth", formant_shift=-3.0, pitch_bias=-5.0, warmth=0.5, brightness=-0.3, duration_sec=2.0, seed=1)
    )
    high_wav, _, _ = synthesize_voice_sample(
        VoiceDesignSpec(mode="synth", formant_shift=3.0, pitch_bias=5.0, warmth=-0.2, brightness=0.5, duration_sec=2.0, seed=2)
    )
    ref_a = tmp_path / "ref_low.wav"
    ref_b = tmp_path / "ref_high.wav"
    write_audio_file(ref_a, low_wav, sr)
    write_audio_file(ref_b, high_wav, sr)

    c_low = compute_spectral_centroid_hz(low_wav, sr)
    c_high = compute_spectral_centroid_hz(high_wav, sr)
    assert c_high > c_low * 1.3

    # Sculpt: shifting formants + brightness upward raises centroid monotonically
    sculpted, _, m_sc = synthesize_voice_sample(
        VoiceDesignSpec(
            mode="sculpt",
            source_a=str(ref_a),
            formant_shift=3.5,
            brightness=0.6,
            breathiness=0.25,
            grit=0.15,
            duration_sec=2.0,
            seed=7,
        )
    )
    assert np.all(np.isfinite(sculpted))
    assert float(m_sc["spectral_centroid_hz"]) > c_low * 1.15

    # Morph: 50/50 blend lands spectrally above pure low reference
    morphed, _, m_mo = synthesize_voice_sample(
        VoiceDesignSpec(
            mode="morph",
            source_a=str(ref_a),
            source_b=str(ref_b),
            morph=0.55,
            duration_sec=2.0,
            seed=9,
        )
    )
    assert np.all(np.isfinite(morphed))
    assert float(m_mo["spectral_centroid_hz"]) > c_low * 1.08

    # NEG Example 4: Validation guards
    with pytest.raises(ValueError):
        synthesize_voice_sample(VoiceDesignSpec(mode="bogus"))
    with pytest.raises(ValueError):
        synthesize_voice_sample(VoiceDesignSpec(mode="synth", formant_shift=25.0))
    with pytest.raises(ValueError):
        synthesize_voice_sample(VoiceDesignSpec(mode="sculpt", source_a=""))
    with pytest.raises(FileNotFoundError):
        synthesize_voice_sample(VoiceDesignSpec(mode="sculpt", source_a="/nonexistent/voice_clip.wav"))


# ---------------------------------------------------------------------------
# 3. SPEC-021 Example 3: DAG Provenance, CommandBus & Gesso `🎙 Designer` UI
# ---------------------------------------------------------------------------


def test_spec021_example_3_dag_binding_recompute_and_gesso_voice_designer_modal(tmp_path: Path) -> None:
    gesso = _import_gesso()
    dump_dir = Path("/tmp/super-studio-spec021-golden") if os.environ.get("SUPER_STUDIO_DUMP_GOLDEN") else None
    if dump_dir is not None:
        dump_dir.mkdir(parents=True, exist_ok=True)

    # Confirm voice library discovery finds local models/voices clips when present
    lib = list_voice_library()
    assert isinstance(lib, list)

    with GessoStudioApp(tmp_path / "proj_vd", enable_audio=False) as studio:
        # Focus vocal voice in Voice Editor
        assert studio.run_command("focus voice_vocal open_editor=true").ok
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Open `🎙 Designer` modal on native z_layer=10
            _click_widget(ui, studio, "btn_open_voice_designer")
            assert studio.show_voice_designer is True
            assert "modal_popover" in ui.inspect()["overlay_layers"]

            # 2. Apply `Smoky` preset -> sliders update deterministically
            _click_widget(ui, studio, "btn_vd_preset_smoky")
            assert studio._vd_formant == pytest.approx(VOICE_DESIGNER_PRESETS["smoky"]["formant_shift"])
            assert studio._vd_grit == pytest.approx(VOICE_DESIGNER_PRESETS["smoky"]["grit"])

            if dump_dir is not None:
                (dump_dir / "voice_designer_modal.png").write_bytes(ui.render_png())

            # 3. Click `✦ Synthesize & Bind to Voice` -> creates DAG realization & binds to `voice_vocal`!
            _click_widget(ui, studio, "btn_vd_synth")
            v_node = studio.controller.graph.get("voice_vocal")
            ref_id = v_node.payload.get("timbre_ref_node_id")
            ref_path = v_node.payload.get("reference_audio_path")
            assert ref_id and ref_id in studio.controller.graph
            assert ref_path and Path(str(ref_path)).is_file()
            ref_node = studio.controller.graph.get(str(ref_id))
            assert ref_node.kind == "realization" and ref_node.is_derived
            assert ref_node.origin.command == "voice.synthesize_ref"
            assert v_node.payload["default_params"]["voice_design"]["formant_shift"] == pytest.approx(-1.8)

            # 4. Audition Ref button works cleanly
            _click_widget(ui, studio, "btn_vd_audition")
            assert studio.is_playing is True

            # 5. Switch to Morph mode and capture golden PNG (with scrollable Source A / Source B dropdowns!)
            studio._vd_mode = "morph"
            ui.apply(studio.notebook.build_update_messages())
            if dump_dir is not None:
                (dump_dir / "voice_designer_morph.png").write_bytes(ui.render_png())

            # 6. Close modal via Done button + verify Undo restores prior voice state cleanly
            _click_widget(ui, studio, "btn_close_voice_designer_ok")
            assert studio.show_voice_designer is False
            assert studio.run_command("history.undo").ok
            # Re-design via CommandBus directly (idempotent cache hit check on identical recipe)
            r1 = studio.run_command("voice.design voice_vocal mode=synth formant=-2.5 pitch=-4 breath=0.2 grit=0.25 duration=2.0 seed=77")
            assert r1.ok, r1.error
            r2 = studio.run_command("voice.design voice_vocal mode=synth formant=-2.5 pitch=-4 breath=0.2 grit=0.25 duration=2.0 seed=77")
            assert r2.ok and r2.data["cache_hit"] is True


def test_bug033_sculpt_with_non_48k_source_and_pitch_bias(tmp_path: Path) -> None:
    from engine.audio_io import write_audio_file

    sr_src = 44100
    t = np.arange(sr_src, dtype=np.float32) / float(sr_src)
    tone = 0.4 * np.sin(2.0 * np.pi * 160.0 * t).astype(np.float32)
    src_wav = tmp_path / "src_44k.wav"
    write_audio_file(src_wav, np.stack([tone, tone], axis=1), sr_src)

    spec = VoiceDesignSpec(
        mode="sculpt",
        source_a=str(src_wav),
        formant_shift=-1.1,
        pitch_bias=-1.5,
        sample_rate=48000,
        duration_sec=2.0,
        seed=42,
    )
    audio, out_sr, metrics = synthesize_voice_sample(spec)
    assert out_sr == 48000
    assert audio.ndim == 2 and audio.shape[1] == 2 and len(audio) > 20000
    assert np.isfinite(audio).all()
    assert metrics["mode"] == "sculpt"


def test_bug138_voice_create_accepts_model_ref_alias(tmp_path: Path) -> None:
    """BUG-138: `voice.create ... model_ref=<id>` honors the requested cartridge/model instead of falling back to `gestate_acid_303_v1`."""
    from ui.commands import CommandBus
    from ui.server import StudioApp

    app = StudioApp(tmp_path / "proj_bug138", clean_starter=True)
    bus = CommandBus(app)
    r_wasm = bus.execute('voice.create name="Rhodes" role=instrument engine=wasm_synth model_ref=gestate_epiano_v1')
    assert r_wasm.ok, r_wasm.error
    vp = r_wasm.data["node"]["payload"]
    assert vp["model_ref"] == "gestate_epiano_v1"
    assert vp["default_params"]["cartridge_id"] == "gestate_epiano_v1"

    r_svs = bus.execute('voice.create name="Laulu" role=vocal engine=finnish_svs model_ref=finnish_svs_v3')
    assert r_svs.ok, r_svs.error
    assert r_svs.data["node"]["payload"]["model_ref"] == "finnish_svs_v3"

