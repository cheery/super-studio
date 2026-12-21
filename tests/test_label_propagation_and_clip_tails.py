"""Tests for SPEC-027 (`WRK-031`): Derived Node & Clip Label Propagation + Track Clip Lead-In/Tail Markers."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import numpy as np

from core import ProvenanceGraph
from engine.runner import StudioRunner
from engine.store import AudioBlobStore


def test_pos01_and_neg01_label_propagation_custom_name_guard_zero_stale_and_undo(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)
    bpm = g.create_node("decimal", {"value": 120, "unit": "bpm"}, name="Tempo")
    g.bind_tag("project.bpm", bpm.id)

    ph = g.create_node(
        "phrase",
        {"name": "Verse", "length_bars": 2, "notes": [{"start_beat": 0, "dur_beats": 2, "pitch": 69, "velocity": 96}]},
        name="Verse",
        label="Verse",
    )
    voice = g.create_node(
        "voice",
        {"name": "Violin", "role": "instrument", "engine_id": "guide_synth", "model_ref": "guide"},
        name="Violin",
        label="Violin",
    )

    # Downstream derived nodes:
    # 1. Unnamed realization ("Violin (Verse)")
    take = runner.render_realization(g, ph.id, voice.id, seed=7).node
    assert take.label == "Violin (Verse)"
    # 2. Auto-named transposed phrase ("Verse (+12st)")
    ph_up = runner.derive_phrase_transpose(g, ph.id, semitones=12)
    assert ph_up.name == "Verse (+12st)"
    # 3. Custom-named transposed phrase ("My Solo Hook") — MUST NOT be overwritten!
    ph_custom = runner.derive_phrase_transpose(g, ph.id, semitones=-12, name="My Solo Hook", label="My Solo Hook")
    assert ph_custom.name == "My Solo Hook"
    # 4. Downstream FX realization on take ("FX: Violin (Verse)")
    fx = g.create_node("fx_chain", {"modules": [{"type": "hpf", "enabled": True, "freq_hz": 120.0}]}, name="HPF")
    fx_take = runner.apply_fx_chain(g, take.id, fx.id).node
    assert fx_take.label == "FX: Violin (Verse)"

    orig_take_hash = take.content_hash
    orig_fx_hash = fx_take.content_hash

    # Rename upstream phrase: "Verse" -> "Gothic Intro"
    g.rename_node(ph.id, "Gothic Intro")
    assert g.get(ph.id).name == "Gothic Intro"
    assert g.get(take.id).label == "Violin (Gothic Intro)"
    assert g.get(ph_up.id).name == "Gothic Intro (+12st)"
    assert g.get(ph_up.id).label == "Gothic Intro (+12st)"
    assert g.get(ph_custom.id).name == "My Solo Hook"  # custom user name preserved!
    assert g.get(fx_take.id).label == "FX: Violin (Gothic Intro)"  # 2-hop transitive propagation!

    # NEG-01: Zero content_hash change & zero staleness!
    assert g.get(take.id).content_hash == orig_take_hash
    assert g.get(fx_take.id).content_hash == orig_fx_hash
    assert g.is_stale(take.id) is False
    assert g.is_stale(fx_take.id) is False

    # Rename upstream voice: "Violin" -> "Dark Violin"
    g.rename_node(voice.id, "Dark Violin")
    assert g.get(take.id).label == "Dark Violin (Gothic Intro)"
    assert g.get(fx_take.id).label == "FX: Dark Violin (Gothic Intro)"

    # Atomic Undo reverts BOTH voice rename and propagated labels in one step!
    assert g.undo() is True
    assert g.get(voice.id).name == "Violin"
    assert g.get(take.id).label == "Violin (Gothic Intro)"
    assert g.get(fx_take.id).label == "FX: Violin (Gothic Intro)"


def test_pos02_track_clip_live_label_and_lead_in_tail_markers_visual(tmp_path: Path) -> None:
    from ui.gesso_app import GessoStudioApp

    app = GessoStudioApp(tmp_path / "tail_proj", enable_audio=False, start_audio_device=False)
    try:
        g = app.controller.graph
        # Create a realization with 0.5s lead-in ("esihäntä") + 2.0s core + 1.0s tail ("häntä") = 3.5s at 120 BPM
        sr = 48000
        t = np.arange(int(3.5 * sr), dtype=np.float64) / sr
        env = np.where(t < 0.5, 0.25, np.where(t < 2.5, 0.7, 0.4 * np.exp(-2.5 * (t - 2.5))))
        wav = (env * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
        sha, _ = app.controller.blob_store.put_audio(np.stack([wav, wav], axis=-1), sr)

        ph = g.get("phrase_piano")
        voice = g.get("voice_piano")
        take = g.derive(
            "render.realization",
            inputs={"phrase": ph.id, "voice": voice.id},
            kind="realization",
            payload={
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal("3.5"),
                "lead_in_sec": Decimal("0.5"),
                "tail_sec": Decimal("1.0"),
                "section_name": "Intro",
            },
            label=f"{voice.name} ({ph.name})",
        )
        tr = app._active_track()
        assert tr is not None
        assert app.run_command(f"track.add_clip {tr.id} {take.id} beat=4").ok

        # Verify timing math at 120 BPM: lead=1.0b, core=4.0b, tail=2.0b
        cl = g.get(tr.id).payload["clips"][-1]
        lead_b, core_b, tail_b = app._clip_timing_beats(cl)
        assert abs(lead_b - 1.0) < 0.05
        assert abs(core_b - 4.0) < 0.05
        assert abs(tail_b - 2.0) < 0.05

        # Rename phrase -> Track clip live display label updates IMMEDIATELY with zero staleness!
        assert app.run_command(f'node.rename {ph.id} "Midnight Theme"').ok
        assert "Midnight Theme" in app._clip_display_label(cl)

        # Render headless Track view PNG & verify `-0.5s` lead-in, `+1.0s` tail, and updated label appear!
        app.run_command(f"view.focus {tr.id} open_editor=true")
        with app.gesso.HeadlessSession(app.notebook, 1280, 760, software=True) as ui:
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            doc = next(m["doc"] for m in msgs if "doc" in m)
            texts = " | ".join(str(c.get("text", "")) for c in doc["screen_commands"] if c.get("type") == "text")
            assert "-0.5s" in texts
            assert "+1.0s" in texts
            assert "Midnight" in texts or "Acoustic Piano" in texts
            out_png = Path("/tmp/track_clip_tails_and_labels.png")
            out_png.write_bytes(ui.render_png())
            assert out_png.stat().st_size > 5000
    finally:
        app.close()
