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


# ---------------------------------------------------------------------------
# WRK-095 / SPEC-087: 7-Mode Modal Key Detection & Anti-Hallucination Guards
# ---------------------------------------------------------------------------


def test_wrk095_modal_key_detection_all_seven_modes_and_major_minor_safety(tmp_path) -> None:
    """Detect all 7 modes accurately without falsely flipping major/minor/pentatonic music."""
    from core.procedural import generate_chord_phrase
    from ui.gesso_app import GessoStudioApp

    def _mel(pitches: list[int]) -> list[dict[str, int]]:
        return [{"pitch": p, "start_beat": i, "dur_beats": 1} for i, p in enumerate(pitches)]

    # 1. All 5 non-major/minor modes (melodies + close & smooth voice-led chord progressions)
    assert detect_key(_mel([64, 65, 67, 71, 69, 67, 65, 64])).key == "E phrygian"
    assert detect_key(_mel([64, 67, 71, 69, 67, 65, 64, 65])).key == "E phrygian"
    assert detect_key(_mel([71, 69, 67, 65, 64, 65, 67, 64])).key == "E phrygian"
    assert detect_key(generate_chord_phrase("i | II | vii | i | VI | II | vii | i", key="E phrygian")["notes"]).key == "E phrygian"
    assert detect_key(generate_chord_phrase("i | II | vii | i", key="E phrygian", voicing="smooth")["notes"]).key == "E phrygian"
    assert detect_key(generate_chord_phrase("i | II | I | II | vii | i", key="E phrygian")["notes"]).key == "E phrygian"

    assert detect_key(_mel([62, 65, 69, 71, 69, 67, 65, 62])).key == "D dorian"
    assert detect_key(generate_chord_phrase("i | IV | i | IV | vii | IV | i | i", key="D dorian")["notes"]).key == "D dorian"
    assert detect_key(generate_chord_phrase("i | IV | i | IV", key="D dorian", voicing="smooth")["notes"]).key == "D dorian"
    assert detect_key(_mel([60, 63, 67, 69, 67, 65, 63, 60])).key == "C dorian"

    assert detect_key(_mel([65, 69, 71, 72, 71, 69, 67, 65])).key == "F lydian"
    assert detect_key(generate_chord_phrase("I | II | I | II | vii | II | I | I", key="F lydian")["notes"]).key == "F lydian"
    assert detect_key(_mel([60, 64, 66, 67, 66, 64, 62, 60])).key == "C lydian"

    assert detect_key(_mel([67, 71, 74, 77, 76, 74, 77, 67])).key == "G mixolydian"
    assert detect_key(generate_chord_phrase("I | VII | IV | I | I | VII | IV | I", key="G mixolydian")["notes"]).key == "G mixolydian"
    assert detect_key(_mel([62, 66, 69, 72, 71, 69, 72, 62])).key == "D mixolydian"

    assert detect_key(_mel([59, 60, 62, 65, 64, 62, 60, 59])).key == "B locrian"

    # 2. Anti-hallucination traps: standard major, minor, and pentatonic stay major/minor!
    assert detect_key(_mel([60, 64, 67, 65, 64, 62, 59, 60])).key == "C major"
    assert detect_key(_mel([60, 64, 67, 65, 64, 62, 64, 67])).key == "C major"
    assert detect_key(generate_chord_phrase("I | IV | V | I", key="C major")["notes"]).key == "C major"
    assert detect_key(generate_chord_phrase("i | VI | III | VII", key="A minor")["notes"]).key == "A minor"
    assert detect_key(_mel([64, 66, 67, 71, 69, 67, 66, 64])).key == "E minor"
    assert detect_key(_mel([64, 67, 69, 71, 74, 71, 69, 64])).key == "E minor"

    # 3. `include_modes=False` restricts cleanly to major/minor
    assert detect_key(_mel([64, 65, 67, 71, 69, 67, 65, 64]), include_modes=False).mode in ("major", "minor")

    # 4. End-to-end `key.detect` binds `#project.key` to `"E phrygian"` for Topbar & Harmony Studio
    with GessoStudioApp(tmp_path / "proj_modal_key", enable_audio=False) as app:
        phr = app.controller.graph.create_node(
            "phrase",
            {"name": "Phrygian Line", "length_bars": 2, "time_sig": "4/4", "notes": _mel([64, 65, 67, 71, 69, 67, 65, 64])},
            name="Phrygian Line",
        )
        res = app.run_command(f"key.detect {phr.id} bind=true", toast=False)
        assert res.ok
        assert res.data["key"] == "E phrygian"
        assert app._get_key() == "E phrygian"
