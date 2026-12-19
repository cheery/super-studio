"""Fast offline unit tests verifying proven modules ported from ~/daw v1."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from engine import (
    LYRIC_ENCODER_LORA_SUBDIR,
    GuideNote,
    compute_finnish_cer,
    extract_f0_rms,
    has_lyric_encoder_lora,
    measure_chroma_fidelity,
    measure_pitch_fidelity,
    normalize_finnish_text,
    render_notes_to_guide,
    set_lyric_encoder_lora_scale,
    unload_lyric_encoder_lora,
)


def test_guide_synth_and_pitch_chroma_fidelity() -> None:
    notes = [
        GuideNote(0.0, 0.5, 69, 0.85),  # A4
        GuideNote(0.5, 1.0, 73, 0.85),  # C#5
        GuideNote(1.0, 1.5, 76, 0.90),  # E5
    ]
    guide = render_notes_to_guide(notes, 1.6, sample_rate=48000)
    assert guide.shape == (int(1.6 * 48000), 2)
    assert guide.dtype == np.float32

    pf = measure_pitch_fidelity(guide, guide, 48000)
    assert pf["within_1_semitone"] > 0.95
    assert pf["within_1_semitone_octave_folded"] > 0.95

    cf = measure_chroma_fidelity(guide, guide, 48000)
    assert cf["chroma_cosine"] > 0.99

    f0, rms = extract_f0_rms(guide, 48000)
    assert np.max(rms) > 0.05
    assert np.any((f0 > 420.0) & (f0 < 460.0))


def test_finnish_cer_preserves_umlauts() -> None:
    assert normalize_finnish_text("[Chorus]\nYöhön lentää pieni lintu!") == "yöhön lentää pieni lintu"
    exact = compute_finnish_cer("[Chorus]\nPelkkää räntää!", "Pelkkää räntää!")
    assert exact["cer"] == 0.0

    # Dropping Finnish umlauts (ä -> a) must count as real character errors
    drift = compute_finnish_cer("pelkkää räntää", "pelkkaa rantaa")
    assert drift["edits"] == 5
    assert drift["cer"] > 0.30


def test_dual_lora_detection_and_non_compounding_scale(tmp_path: Path) -> None:
    lora_dir = tmp_path / "stage5_fi_vocal_xl"
    lora_dir.mkdir()
    assert not has_lyric_encoder_lora(lora_dir)

    sub = lora_dir / LYRIC_ENCODER_LORA_SUBDIR
    sub.mkdir()
    (sub / "adapter_config.json").write_text(json.dumps({"peft_type": "LORA"}), encoding="utf-8")
    assert has_lyric_encoder_lora(lora_dir)

    class FakeLayer:
        def __init__(self) -> None:
            self.scaling = {"default": 2.0}

    class FakeBase:
        def to(self, **_kw: object) -> "FakeBase":
            return self

        def eval(self) -> "FakeBase":
            return self

    class FakePeft:
        def __init__(self) -> None:
            self.peft_config = {"default": {}}
            self.layer = FakeLayer()
            self._base = FakeBase()

        def modules(self) -> list[object]:
            return [self, self.layer]

        def unload(self) -> FakeBase:
            return self._base

    fake_peft = FakePeft()
    dit = SimpleNamespace(
        device="cpu",
        dtype="float32",
        model=SimpleNamespace(encoder=SimpleNamespace(lyric_encoder=fake_peft)),
    )
    assert set_lyric_encoder_lora_scale(dit, 0.5) == 1
    assert np.isclose(fake_peft.layer.scaling["default"], 1.0)
    # Scaling a second time scales relative to original base (2.0), never compounded!
    set_lyric_encoder_lora_scale(dit, 0.75)
    assert np.isclose(fake_peft.layer.scaling["default"], 1.5)

    assert unload_lyric_encoder_lora(dit) is True
    assert isinstance(dit.model.encoder.lyric_encoder, FakeBase)
    assert unload_lyric_encoder_lora(dit) is False


def test_training_dataset_finnish_discovery_and_epoch_ratio(tmp_path: Path) -> None:
    from engine.training.dataset import (
        build_stage5_vocal_epoch_indices,
        classify_slakh_program,
        discover_stage5_finnish_vocal_pairs,
        instrument_family,
    )

    fi_root = tmp_path / "finnish_vocal_hq"
    fi_root.mkdir()
    lines = []
    idx = 0
    for src, sr, n_spks in (("common_voice", 48000, 5), ("eurospeech", 24000, 5), ("css10", 22050, 1)):
        for spk_i in range(n_spks):
            for u_i in range(8 if n_spks == 1 else 6):
                idx += 1
                wav_p = fi_root / f"{src}_{spk_i}_{u_i}.wav"
                wav_p.write_bytes(b"RIFF")
                lines.append(
                    json.dumps(
                        {
                            "id": f"{src}_{idx}",
                            "wav_path": str(wav_p),
                            "text": f"Yöhön lentää pieni lintu testi {idx}",
                            "duration_sec": 5.5,
                            "sample_rate": sr,
                            "rolloff95_hz": 7200.0,
                            "speaker_id": f"{src}_spk_{spk_i}",
                            "gender": "male" if (spk_i % 2 == 0) else "female",
                            "source": src,
                        },
                        ensure_ascii=False,
                    )
                )
    (fi_root / "manifest.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    tr, va = discover_stage5_finnish_vocal_pairs(fi_root, max_train_pairs=40, seed=42)
    assert len(tr) > 25 and len(va) >= 1
    assert all(instrument_family(p.instrument_code) == "finnish_vocal" for p in tr + va)

    codes = [p.instrument_code for p in tr] + ["voc_en"] * 12 + ["voc_de"] * 12
    ep = build_stage5_vocal_epoch_indices(codes, epoch_size=100, fi_ratio=0.68, seed=7)
    assert len(ep) == 100
    assert sum(1 for i in ep if instrument_family(codes[i]) == "finnish_vocal") == 68
    assert classify_slakh_program(0, is_drum=False) is not None
    assert classify_slakh_program(0, is_drum=True) is None
