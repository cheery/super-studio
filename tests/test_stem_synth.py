"""Offline unit tests for `WRK-007-light` Polyphonic MIDI-to-Stem Synth (Spec 011)."""
from __future__ import annotations

import pytest

from engine.stem_planner import (
    STEM_COND_DIM,
    STEM_INSTRUMENTS,
    STEM_N_KEYS,
    fold_midi_to_88_key,
    map_gm_program_to_stem_class,
    map_urmp_code_to_stem_class,
    parse_urmp_notes_txt,
    rasterize_midi_roll,
    resolve_stem_instrument,
)


def test_pos01_polyphonic_chord_and_release_tail() -> None:
    notes = [
        {"pitch": p, "start_sec": 0.0, "end_sec": 2.0, "velocity": 0.8}
        for p in (50, 57, 62, 65)
    ]
    feats = rasterize_midi_roll(notes, duration_sec=3.5, hop_sec=0.01)
    assert feats.roll_cond.shape == (feats.n_frames, STEM_COND_DIM)
    active_vel = feats.roll_cond[:, :STEM_N_KEYS]
    onset_imp = feats.roll_cond[:, STEM_N_KEYS : 2 * STEM_N_KEYS]
    glob = feats.roll_cond[:, 3 * STEM_N_KEYS :]

    keys = [p - 21 for p in (50, 57, 62, 65)]
    # Active chord at frame 50 (0.505s)
    for k in keys:
        assert abs(float(active_vel[50, k]) - 0.8) < 1e-5
    # Crisp onset impulse on frame 0, decayed by frame 5
    for k in keys:
        assert float(onset_imp[0, k]) == 1.0
        assert float(onset_imp[5, k]) == 0.0
    # Polyphony = 4/8 = 0.5 during chord, 0.0 during release tail (frame 250 = 2.505s)
    assert abs(float(glob[50, 0]) - 0.5) < 1e-5
    assert float(glob[250, 0]) == 0.0
    assert float(feats.active_mask[250]) == 0.0


def test_pos02_urmp_parsing_and_instrument_mappers() -> None:
    sample = "4.778\t\t440.000\t\t0.500\n5.500\t\t261.626\t\t1.000\n"
    parsed = parse_urmp_notes_txt(sample)
    assert len(parsed) == 2
    assert int(parsed[0]["pitch"]) == 69
    assert abs(parsed[0]["start_sec"] - 4.778) < 1e-6
    assert abs(parsed[0]["end_sec"] - 5.278) < 1e-6
    assert int(parsed[1]["pitch"]) == 60

    assert map_urmp_code_to_stem_class("vc") == "cello"
    assert map_urmp_code_to_stem_class("vn") == "violin"
    assert map_urmp_code_to_stem_class("db") == "bass"
    assert map_gm_program_to_stem_class(0, is_drum=False) == "piano"
    assert map_gm_program_to_stem_class(48, is_drum=False) == "strings"
    assert resolve_stem_instrument("Warm Strings (Stage 2 XL)") == "strings"
    assert resolve_stem_instrument("Upright Double Bass") == "bass"
    assert resolve_stem_instrument("Acoustic Grand Piano") == "piano"
    assert len(STEM_INSTRUMENTS) >= 12 and "drums" in STEM_INSTRUMENTS


def test_neg01_drums_excluded_and_neg02_extreme_pitch_folding() -> None:
    assert map_gm_program_to_stem_class(128, is_drum=True) is None
    assert map_gm_program_to_stem_class(0, is_drum=True) is None

    # Pitch folding safely maps extreme MIDI values into [0..87]
    k_lo = fold_midi_to_88_key(12)  # C0 -> C1 (24) -> idx 3
    k_hi = fold_midi_to_88_key(120)  # C9 -> C8 (108) -> idx 87
    assert k_lo == 3 and k_hi == 87

    with pytest.raises(ValueError, match="empty MIDI"):
        rasterize_midi_roll([], duration_sec=2.0)


def test_torch_stem_flow_model_forward_loss_and_sample() -> None:
    torch = pytest.importorskip("torch")
    from engine.stem_model import StemFlowConfig, StemFlowModel

    m = StemFlowModel(StemFlowConfig.tiny_test())
    B, T = 2, 32
    roll = torch.rand((B, T, STEM_COND_DIM)) * 0.2
    act = torch.ones((B, T))
    inst = torch.tensor([0, 7], dtype=torch.long)
    fmask = torch.ones((B, T))
    mel = torch.randn((B, T, 128))
    ref = torch.randn((B, 16, 128))
    rmask = torch.ones((B, 16))

    out = m.compute_cfm_loss(
        target_mel=mel,
        roll_cond=roll,
        active_mask=act,
        inst_id=inst,
        frame_mask=fmask,
        ref_mel=ref,
        ref_mask=rmask,
    )
    assert torch.isfinite(out["loss"])

    s1 = m.sample_mel(roll_cond=roll, inst_id=inst, ref_mel=ref, ref_mask=rmask, steps=4, seed=11)
    s2 = m.sample_mel(roll_cond=roll, inst_id=inst, ref_mel=ref, ref_mask=rmask, steps=4, seed=11)
    assert s1.shape == (B, T, 128)
    assert torch.allclose(s1, s2, atol=1e-5)


def test_stem_synth_engine_runner_integration_and_tail_sec(tmp_path) -> None:
    pytest.importorskip("soundfile")
    from decimal import Decimal
    from pathlib import Path

    from core import ProvenanceGraph
    from engine.audio_io import write_audio_file
    from engine.guide_synth import GuideNote, render_notes_to_guide
    from engine.runner import StudioRunner
    from engine.stem_engine import StemSynthEngine
    from engine.store import AudioBlobStore

    # Fake checkpoint file
    ckpt = tmp_path / "stem_synth_v1.pt"
    ckpt.write_bytes(b"stub")

    def fake_exec(job: dict) -> dict:
        sr = int(job["sample_rate"])
        total = float(job["core_duration_sec"]) + float(job["tail_sec"])
        g_notes = [GuideNote(n["start_sec"], n["end_sec"], int(n["pitch"]), float(n["velocity"])) for n in job["notes"]]
        audio = render_notes_to_guide(g_notes, total, sample_rate=sr)
        write_audio_file(job["output_path"], audio, sr)
        return {"ok": True, "output_path": job["output_path"], "warm_hit": True, "gen_sec": 0.25, "device": "xpu"}

    eng = StemSynthEngine(search_roots=[tmp_path], executor=fake_exec)
    g = ProvenanceGraph()
    bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="bpm")
    key = g.create_node("text", {"value": "D minor", "role": "key"}, node_id="key")
    g.bind_tag("project.bpm", bpm.id)
    g.bind_tag("project.key", key.id)
    ph = g.create_node(
        "phrase",
        {
            "name": "Dm Piano",
            "length_bars": 2,
            "notes": [
                {"start_beat": 0, "dur_beats": 4, "pitch": 50, "velocity": 96},
                {"start_beat": 0, "dur_beats": 4, "pitch": 57, "velocity": 96},
                {"start_beat": 4, "dur_beats": 4, "pitch": 62, "velocity": 96},
            ],
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="p_dm",
    )
    vc = g.create_node(
        "voice",
        {
            "name": "Grand Piano (Stem)",
            "role": "instrument",
            "caption": "warm acoustic grand piano",
            "engine_id": "stem_synth",
            "model_ref": "stem_synth_v1",
            "default_params": {"tail_sec": 1.5},
        },
        node_id="v_piano",
    )
    runner = StudioRunner(AudioBlobStore(tmp_path / "audio"), engines={"stem_synth": eng})
    ex = runner.render_realization(g, ph.id, vc.id, seed=7)
    assert ex.node.payload["metrics"]["engine_id"] == "stem_synth"
    assert ex.node.payload["metrics"]["instrument"] == "piano"
    assert float(ex.node.payload["tail_sec"]) >= 1.4
    assert float(ex.node.payload["metrics"]["chroma_cosine"]) > 0.95

