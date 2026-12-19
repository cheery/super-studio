"""Offline unit tests for `engine/finnish.py` (Spec 002)."""
from __future__ import annotations

import pytest

from engine.finnish import (
    align_lyrics_to_notes,
    detect_key,
    syllabify_text,
    syllabify_with_ipa,
    syllabify_word,
    text_to_ipa,
    word_to_ipa,
)

# Exact 30-note piano melody from ~/daw/projects/piano.daw (ppq=960)
PIANO_DAW_NOTES = [
    {"pitch": 68, "duration_ticks": 960},
    {"pitch": 66, "duration_ticks": 960},
    {"pitch": 65, "duration_ticks": 960},
    {"pitch": 68, "duration_ticks": 960},
    {"pitch": 61, "duration_ticks": 960},
    {"pitch": 63, "duration_ticks": 960},
    {"pitch": 65, "duration_ticks": 1920},
    {"pitch": 66, "duration_ticks": 960},
    {"pitch": 65, "duration_ticks": 960},
    {"pitch": 63, "duration_ticks": 960},
    {"pitch": 66, "duration_ticks": 960},
    {"pitch": 60, "duration_ticks": 960},
    {"pitch": 61, "duration_ticks": 960},
    {"pitch": 63, "duration_ticks": 1920},
    {"pitch": 61, "duration_ticks": 960},
    {"pitch": 65, "duration_ticks": 480},
    {"pitch": 63, "duration_ticks": 480},
    {"pitch": 65, "duration_ticks": 960},
    {"pitch": 61, "duration_ticks": 960},
    {"pitch": 68, "duration_ticks": 960},
    {"pitch": 66, "duration_ticks": 960},
    {"pitch": 65, "duration_ticks": 1920},
    {"pitch": 63, "duration_ticks": 960},
    {"pitch": 66, "duration_ticks": 480},
    {"pitch": 65, "duration_ticks": 480},
    {"pitch": 66, "duration_ticks": 960},
    {"pitch": 63, "duration_ticks": 960},
    {"pitch": 70, "duration_ticks": 960},
    {"pitch": 68, "duration_ticks": 960},
    {"pitch": 66, "duration_ticks": 1920},
]


# ---------------------------------------------------------------------------
# POS-01: Finnish Syllabification (Core Words & Tongue-Twisters)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("auto", ("au", "to")),
        ("kaaos", ("kaa", "os")),
        ("katkarapukonsertto", ("kat", "ka", "ra", "pu", "kon", "sert", "to")),
        ("kuoriäyriäinen", ("kuo", "ri", "äy", "ri", "äi", "nen")),
        ("haluaisin", ("ha", "lu", "ai", "sin")),
        ("piano", ("pi", "a", "no")),
        ("pilvien", ("pil", "vi", "en")),
        ("yöhön", ("yö", "hön")),
        ("vaa'an", ("vaa", "an")),
        ("Hiljainen", ("Hil", "jai", "nen")),
        ("huone", ("huo", "ne")),
        ("myrsky", ("myrs", "ky")),
        ("ilta-indie", ("il", "ta", "in", "di", "e")),
    ],
)
def test_pos01_finnish_syllabification(word: str, expected: tuple[str, ...]) -> None:
    assert syllabify_word(word) == expected


# ---------------------------------------------------------------------------
# POS-02: Finnish IPA G2P
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("word", "expected_ipa"),
    [
        ("yöhön", "yøhøn"),
        ("kissa", "kisːɑ"),
        ("kangas", "kɑŋːɑs"),
        ("pankki", "pɑŋkːi"),
        ("äiti", "æiti"),
        ("vaalea", "ʋɑːleɑ"),
        ("auto", "ɑuto"),
    ],
)
def test_pos02_finnish_ipa_g2p(word: str, expected_ipa: str) -> None:
    assert word_to_ipa(word) == expected_ipa


def test_pos02_syllable_aligned_ipa_preserves_velar_assimilation() -> None:
    assert syllabify_with_ipa("yöhön") == (("yö", "yø"), ("hön", "høn"))
    assert syllabify_with_ipa("kangas") == (("kan", "kɑŋ"), ("gas", "ŋɑs"))
    assert syllabify_with_ipa("pankki") == (("pank", "pɑŋk"), ("ki", "ki"))
    assert text_to_ipa("[Chorus]\nAuto on punainen!") == "ɑuto on punɑinen"


# ---------------------------------------------------------------------------
# POS-03: Key Detection (Real `piano.daw` Melody + Minor/Major Benchmarks)
# ---------------------------------------------------------------------------


def test_pos03_piano_daw_key_detection_and_standard_keys() -> None:
    est = detect_key(PIANO_DAW_NOTES)
    assert est.key == "C# major"
    assert est.mode == "major"
    assert est.tonic_pc == 1
    assert est.in_scale_ratio == 1.0
    assert est.correlation > 0.6

    a_minor = [
        {"pitch": 57, "dur_beats": 2},
        {"pitch": 60, "dur_beats": 1},
        {"pitch": 64, "dur_beats": 2},
        {"pitch": 69, "dur_beats": 2},
        {"pitch": 67, "dur_beats": 1},
        {"pitch": 65, "dur_beats": 1},
        {"pitch": 64, "dur_beats": 1},
        {"pitch": 60, "dur_beats": 1},
        {"pitch": 57, "dur_beats": 2},
    ]
    assert detect_key(a_minor).key == "A minor"

    d_minor = [62, 65, 69, 70, 69, 65, 62, 69, 62]
    assert detect_key(d_minor).key == "D minor"


# ---------------------------------------------------------------------------
# POS-04: Syllable-to-Note Alignment Guard
# ---------------------------------------------------------------------------


def test_pos04_alignment_exact_melisma_and_overflow() -> None:
    # Exact 5 syllables on 5 notes
    exact = align_lyrics_to_notes("[Chorus]\nHiljainen huone", [61, 63, 65, 66, 68])
    assert exact.status == "exact"
    assert exact.syllable_count == 5
    assert exact.note_count == 5
    assert exact.warnings == ()

    # Melisma: 5 syllables on 7 notes -> OK, final syllable sustained
    melisma = align_lyrics_to_notes("Hiljainen huone", [61, 63, 65, 66, 68, 66, 65])
    assert melisma.status == "melisma_ok"
    assert melisma.pairs[-1].is_melisma_extension is True
    assert melisma.warnings == ()

    # Overflow (piano.daw failure case: 28 syllables crammed onto 16 notes)
    crammed = "Katkarapukonsertto kuoriäyriäinen autonominen kaaos hiljainen huone"
    assert len(syllabify_text(crammed)) == 25
    overflow = align_lyrics_to_notes(crammed + " yöhön yö", [61] * 16)
    assert overflow.status == "overflow_warning"
    assert overflow.syllable_count == 28
    assert overflow.note_count == 16
    assert len(overflow.overflow_syllables) == 12
    assert overflow.warnings and "Syllable overflow" in overflow.warnings[0]


# ---------------------------------------------------------------------------
# NEG-01 & NEG-02: Invalid Key Inputs & Empty/Tag-Only Lyrics
# ---------------------------------------------------------------------------


def test_neg01_invalid_key_detection_inputs() -> None:
    with pytest.raises(ValueError):
        detect_key([])
    with pytest.raises(ValueError):
        detect_key([-1])
    with pytest.raises(ValueError):
        detect_key([128])


def test_neg02_empty_or_tag_only_lyrics() -> None:
    assert syllabify_text("[Chorus]\n   !!! ") == []
    rep = align_lyrics_to_notes("[Chorus]\n   ", [61, 63, 65])
    assert rep.status == "empty"
    assert rep.syllable_count == 0
    assert rep.warnings
