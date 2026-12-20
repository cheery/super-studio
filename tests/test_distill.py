"""Offline unit tests for `engine/training/distill.py` (`WRK-005b`)."""
from __future__ import annotations

import pytest

from engine.finnish import align_lyrics_to_notes
from engine.guide_synth import GuideNote
from engine.training.distill import (
    VOCAL_PERSONAS,
    build_distill_job_specs,
    classify_distill_tier,
    compute_finnish_cer_nospace,
    format_finnish_singing_lines,
    measure_fcpe_note_fidelity,
)


def test_format_lines_and_job_planner_enforces_t01_and_t04() -> None:
    """Every planned distillation job starts with `[Chorus]` (T01) and has exact 1:1 syllable-note alignment (T04)."""
    records = [
        {"id": f"rec_{i}", "text": txt, "quality": {"ok": True}}
        for i, txt in enumerate(
            [
                "Rupeatko remmiin vai et, tähti kuusen latvassa loistaa!",
                "Äänestän päätöslauselman puolesta vaikka yö on pitkä.",
                "Diego kaatui maahan muttei hän vaikuttanut kuolleelta.",
                "Kirjaimet olivat mitä erikoisemman näköisiä tänään.",
                "Jokohan siellä laivan aallot liikkuvat yön yli?",
                "Se on epävakaampi kuin koskaan aiemmin nähty.",
                "Kenenkäs lapsia sä veit hoitoon illan tullen?",
                "Heillä ei ollut kaulaa eikä erillistä päätä.",
                "Too short",  # filtered (< 10 syllables)
                "12345 numbers rejected!",  # filtered
            ]
        )
    ]
    jobs = build_distill_job_specs(records, count=8, seed=77)
    assert len(jobs) == 8

    # All 8 personas covered evenly
    assert {j.persona_id for j in jobs} == {p.persona_id for p in VOCAL_PERSONAS}

    for j in jobs:
        assert j.lyrics.startswith("[Chorus]\n")
        assert 6.0 <= j.duration_sec <= 16.0
        assert len(j.notes) == j.syllable_count
        guide_notes = [GuideNote(n["start_sec"], n["end_sec"], n["pitch"], n["velocity"]) for n in j.notes]
        rep = align_lyrics_to_notes(j.lyrics, guide_notes)
        assert rep.status == "exact"
        # Pitches stay within persona tessitura
        p = next(x for x in VOCAL_PERSONAS if x.persona_id == j.persona_id)
        assert all(p.midi_min <= n["pitch"] <= p.midi_max for n in j.notes)


def test_format_rejects_bad_sentences() -> None:
    assert format_finnish_singing_lines("Moi vaan") is None
    assert format_finnish_singing_lines("Testi 2026 numeroilla") is None
    assert format_finnish_singing_lines("Mitä kaupungissa on?, Kiran tivasi --paralta") is None
    assert compute_finnish_cer_nospace("oltiin puolenpäivän tienoissa", "Oltiin puolen päivän tienoissa") == 0.0


def test_fcpe_note_fidelity_and_tier_classification() -> None:
    # 2 notes: A4 (69 -> 440 Hz) and C5 (72 -> 523.25 Hz)
    notes = [
        {"start_sec": 0.10, "end_sec": 0.60, "pitch": 69},
        {"start_sec": 0.60, "end_sec": 1.10, "pitch": 72},
    ]
    f0 = [0.0] * 10 + [440.0] * 50 + [523.25] * 50 + [0.0] * 10
    res = measure_fcpe_note_fidelity(notes, f0, hop_sec=0.010)
    assert res["fcpe_within_1st"] == pytest.approx(1.0)
    assert res["fcpe_oct_fold"] == pytest.approx(1.0)
    assert res["f0_range_semitones"] == pytest.approx(3.0, abs=0.05)

    # Octave-shifted singing still scores 1.0 on oct_fold
    f0_oct = [0.0] * 10 + [220.0] * 50 + [261.63] * 50 + [0.0] * 10
    res_oct = measure_fcpe_note_fidelity(notes, f0_oct, hop_sec=0.010)
    assert res_oct["fcpe_oct_fold"] == pytest.approx(1.0)
    assert res_oct["fcpe_within_1st"] == pytest.approx(0.0)

    tier_sg, reasons_sg = classify_distill_tier(cer=0.01, oct_fold=0.92, align_ok=True, voiced_ratio=0.55, f0_range_semitones=6.0)
    assert tier_sg == "strict_gold" and reasons_sg == ()

    tier_g, _ = classify_distill_tier(cer=0.025, oct_fold=0.82, align_ok=True, voiced_ratio=0.45, f0_range_semitones=4.0)
    assert tier_g == "gold"

    tier_s, _ = classify_distill_tier(cer=0.05, oct_fold=0.60, align_ok=True, voiced_ratio=0.35, f0_range_semitones=3.0)
    assert tier_s == "silver"

    tier_r, reasons_r = classify_distill_tier(cer=0.18, oct_fold=0.35, align_ok=False, voiced_ratio=0.10, f0_range_semitones=0.8)
    assert tier_r == "reject"
    assert set(reasons_r) == {"align_failed", "low_voiced_ratio", "monotone_or_spoken", "high_cer", "low_pitch_fidelity"}
