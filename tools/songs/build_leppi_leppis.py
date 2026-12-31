#!/usr/bin/env python3
"""Build *Leppi Leppis* — sunlit Finnish 3/4 meadow-waltz children's song (`C major`, `92 BPM`, `3/4`).

Track #2 of the plush-toy album *Eppi Kettu ja ystävät*, starring Eppi Kettu's fist-sized
ladybug friend *Leppi leppis leppäkerttu*! Built with:
  - Strictly 1-octave low baritone vocal range (`G2 – G3`, MIDI 43–55) tailored to Henri's
    natural voice (`henri_vocal*.wav`) so Henri can shadow-sing effortlessly on headphones
    and kids can sing along 1 octave higher (`G3 – G4`).
  - Generous human breath pauses (`1.25–1.5 beats = 815–978 ms`) between EVERY line!
  - `finnish_svs_v3` + `fi_bass_folk.flac` guide vocal + 100 % local Gestate WASM meadow waltz
    orchestra (including freshly fixed `gestate_harmonica_v1` v1.0.1 `campfire_tremolo`,
    `gestate_marimba_v1`, `gestate_ocarina_v1`, `gestate_waterdrop_v1`, `gestate_bottleneck_v1`,
    `gestate_tuba_v1`, `gestate_living_drums_v1`, and `gestate_triangle_v1`).

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/songs/build_leppi_leppis.py
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.vocal_clarity import analyze_vocal_clarity
from engine.audio_io import read_audio_file, write_audio_file
from engine.finnish import align_lyrics_to_notes
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.project_io import export_project_outputs
from engine.svs_engine import FinnishSVSEngine
from engine.wasm_synth_engine import WasmSynthEngine
from ui.server import StudioApp

PROJ_DIR = Path.home() / "super-studio-projects" / "leppi_leppis"
BPM = 92.0
KEY = "C major"
ALBUM_TITLE = "Eppi Kettu ja ystävät"
SINGER_REF = REPO_ROOT / "models" / "voices" / "fi_bass_folk.flac"

# ── Exact Lyrics & 1:1 Aligned 3/4 Waltz Melody (Strictly G2=43 .. G3=55, 1 Octave!) ──
# Every line ends with 1.25–1.5 beats (815–978 ms) of calm human breathing room!


def _line_pat_a(b0: float, pitches: list[int], vels: list[int] | None = None) -> list[dict[str, Any]]:
    """8-syllable waltz line (2+2+4 / 4+2+2) across 2 bars of 3/4 (6 beats), ending at b0+4.5 (1.5b breath!)."""
    assert len(pitches) == 8
    durs = [0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 1.0]
    offs = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5]
    vs = vels or [94, 88, 94, 88, 92, 88, 94, 92]
    return [
        {"start_beat": b0 + o, "dur_beats": d, "pitch": p, "velocity": v}
        for o, d, p, v in zip(offs, durs, pitches, vs)
    ]


def _line_pat_b(b0: float, pitches: list[int], vels: list[int] | None = None) -> list[dict[str, Any]]:
    """8-syllable waltz line (2+3+3) across 2 bars of 3/4 (6 beats), ending at b0+4.75 (1.25b breath!)."""
    assert len(pitches) == 8
    durs = [0.5, 0.5, 0.5, 0.5, 0.75, 0.5, 0.5, 0.75]
    offs = [0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 3.5, 4.0]
    vs = vels or [94, 88, 94, 90, 90, 94, 90, 92]
    return [
        {"start_beat": b0 + o, "dur_beats": d, "pitch": p, "velocity": v}
        for o, d, p, v in zip(offs, durs, pitches, vs)
    ]


# Verse 1 Part A (4 bars of 3/4 = 12 beats): C | G/B | Am7 | G7
V1A_LYRICS = "Leppi leppis leppäkerttu hän on nyrkkisi kokonen"
V1A_NOTES = (
    # Lep-pi lep-pis lep-pä-kert-tu: C3 E3 G3 E3 | G3 F3 E3 D3  (playful hopping triad!)
    _line_pat_a(0.0, [48, 52, 55, 52, 55, 53, 52, 50])
    # hän on nyrk-ki-si ko-ko-nen: C3 D3 E3 D3 C3 | B2 C3 D3  (warm open question on G7!)
    + _line_pat_b(6.0, [48, 50, 52, 50, 48, 47, 48, 50])
)

# Verse 1 Part B (4 bars of 3/4 = 12 beats): F | C/E | Dm7 | G7 -> C
V1B_LYRICS = "punatakki mustat pilkut pieni ystävä iloinen"
V1B_NOTES = (
    # pu-na-tak-ki mus-tat pil-kut: F3 E3 F3 G3 | E3 D3 C3 E3
    _line_pat_a(0.0, [53, 52, 53, 55, 52, 50, 48, 52])
    # pie-ni ys-tä-vä i-loi-nen: D3 C3 B2 A2 G2 | B2 D3 C3  (cozy low G2 anchor -> home C3!)
    + _line_pat_b(6.0, [50, 48, 47, 45, 43, 47, 50, 48])
)

# Chorus Part A (4 bars of 3/4 = 12 beats): F | G7 | C | Am7
CA_LYRICS = "lennä Leppi lennä kauas niityn kukkien ylitse"
CA_NOTES = (
    # len-nä Lep-pi len-nä kau-as: F3 E3 F3 G3 | G3 F3 E3 D3  (soaring sunny meadow lift!)
    _line_pat_a(0.0, [53, 52, 53, 55, 55, 53, 52, 50])
    # nii-tyn kuk-ki-en y-lit-se: E3 F3 G3 F3 E3 | D3 C3 E3
    + _line_pat_b(6.0, [52, 53, 55, 53, 52, 50, 48, 52])
)

# Chorus Part B (4 bars of 3/4 = 12 beats): Dm7 | G7 | C | C
CB_LYRICS = "Eppi Kettu odottelee nauraa kanssasi leikkien"
CB_NOTES = (
    # Ep-pi Ket-tu o-dot-te-lee: D3 E3 F3 E3 | D3 C3 B2 D3
    _line_pat_a(0.0, [50, 52, 53, 52, 50, 48, 47, 50])
    # nau-raa kans-sa-si leik-ki-en: E3 F3 G3 E3 D3 | B2 G2 C3  (joyful warm resolution home!)
    + _line_pat_b(6.0, [52, 53, 55, 52, 50, 47, 43, 48])
)

# Verse 2 Part A (4 bars of 3/4 = 12 beats): C | G/B | Am7 | G7
V2A_LYRICS = "seitsemän on selän täplää kaikki laskettiin yhdessä"
V2A_NOTES = (
    _line_pat_a(0.0, [48, 52, 55, 52, 55, 53, 52, 50])
    + _line_pat_b(6.0, [48, 50, 52, 50, 48, 47, 48, 50])
)

# Verse 2 Part B (4 bars of 3/4 = 12 beats): F | C/E | Dm7 | G7 -> C
V2B_LYRICS = "kämmeneltä siivet aukee päivä paistaa nyt metsässä"
V2B_NOTES = (
    _line_pat_a(0.0, [53, 52, 53, 55, 52, 50, 48, 52])
    + _line_pat_b(6.0, [50, 48, 47, 45, 43, 47, 50, 48])
)

# ── Chord Voicings (C Major Sunlit Meadow Waltz) ────────────────────────────

CHORDS: dict[str, list[int]] = {
    "C":     [60, 64, 67],          # C4 E4 G4
    "Cadd9": [60, 62, 64, 67],      # C4 D4 E4 G4
    "C/E":   [60, 64, 67],          # C4 E4 G4 (bass E2)
    "G/B":   [59, 62, 67],          # B3 D4 G4 (bass B1/B2)
    "Am7":   [60, 64, 67, 69],      # C4 E4 G4 A4
    "F":     [60, 65, 69],          # C4 F4 A4
    "Fmaj7": [60, 64, 65, 69],      # C4 E4 F4 A4
    "Dm7":   [60, 62, 65, 69],      # C4 D4 F4 A4
    "G7":    [59, 62, 65, 67],      # B3 D4 F4 G4
    "G":     [59, 62, 67],          # B3 D4 G4
}
BASS_ROOT: dict[str, int] = {
    "C": 36, "Cadd9": 36, "C/E": 40, "G/B": 35, "Am7": 45,
    "F": 41, "Fmaj7": 41, "Dm7": 38, "G7": 43, "G": 43,
}
BASS_FIFTH: dict[str, int] = {
    "C": 43, "Cadd9": 43, "C/E": 43, "G/B": 43, "Am7": 40,
    "F": 36, "Fmaj7": 36, "Dm7": 45, "G7": 38, "G": 38,
}


def make_waltz_pluck(prog: list[str], *, gentle: bool = False) -> list[dict[str, Any]]:
    """Sunny 3/4 acoustic waltz `oom-pah-pah` strums."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * 3.0
        voic = CHORDS[ch]
        v_hi = 54 if gentle else 64
        v_lo = 46 if gentle else 54
        notes.append({"start_beat": b0 + 0.0, "dur_beats": 0.9, "pitch": voic[0] - 12, "velocity": v_hi})
        for p in voic:
            notes.append({"start_beat": b0 + 1.0, "dur_beats": 0.75, "pitch": p, "velocity": v_lo})
            notes.append({"start_beat": b0 + 2.0, "dur_beats": 0.75, "pitch": p, "velocity": v_lo - 4})
    return notes


def make_waltz_xylo(prog: list[str], *, gentle: bool = False) -> list[dict[str, Any]]:
    """Tiny wooden hopping ladybug footsteps in 3/4!"""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * 3.0
        voic = CHORDS[ch]
        if gentle:
            pat = [(0.0, voic[0] + 12, 54), (1.0, voic[1] + 12, 48), (2.0, voic[2] + 12, 50)]
        else:
            pat = [
                (0.0, voic[0] + 12, 66),
                (0.5, voic[1] + 12, 52),
                (1.0, voic[2] + 12, 62),
                (1.5, voic[1] + 12, 50),
                (2.0, voic[2] + 12, 58),
                (2.5, voic[0] + 12, 48),
            ]
        for off, p, v in pat:
            notes.append({"start_beat": b0 + off, "dur_beats": 0.4, "pitch": p, "velocity": v})
    return notes


def make_waltz_bass(prog: list[str], *, gentle: bool = False) -> list[dict[str, Any]]:
    """Warm mellow euphonium 3/4 waltz downbeat + gentle beat-3 pickup."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * 3.0
        r = BASS_ROOT[ch]
        f = BASS_FIFTH[ch]
        notes.append({"start_beat": b0 + 0.0, "dur_beats": 2.2 if gentle else 1.8, "pitch": r, "velocity": 72 if gentle else 82})
        if not gentle:
            notes.append({"start_beat": b0 + 2.0, "dur_beats": 0.85, "pitch": f, "velocity": 64})
    return notes


def make_waltz_harmonica_chords(prog: list[str]) -> list[dict[str, Any]]:
    """Cozy campfire-tremolo Finnish summer waltz accordion/harmonica swells!"""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * 3.0
        voic = CHORDS[ch]
        for p in voic[:3]:
            notes.append({"start_beat": b0 + 0.0, "dur_beats": 2.75, "pitch": p, "velocity": 58})
    return notes


def make_waltz_brushes(bars: int, *, chorus: bool = False) -> list[dict[str, Any]]:
    """Soft 3/4 brushed waltz sway (1-2-3, zero harsh cymbals)."""
    notes: list[dict[str, Any]] = []
    for bar in range(bars):
        b0 = bar * 3.0
        notes.append({"start_beat": b0 + 0.0, "dur_beats": 0.4, "pitch": 36, "velocity": 64 if chorus else 54})
        notes.append({"start_beat": b0 + 1.0, "dur_beats": 0.3, "pitch": 38 if chorus else 37, "velocity": 50 if chorus else 44})
        notes.append({"start_beat": b0 + 2.0, "dur_beats": 0.3, "pitch": 38, "velocity": 46 if chorus else 40})
        for step in range(6):
            vel = 38 if step % 2 == 0 else 24
            if chorus:
                vel += 6
            notes.append({"start_beat": b0 + step * 0.5, "dur_beats": 0.25, "pitch": 42, "velocity": vel})
    return notes


def make_dewdrop_sparkles(prog: list[str]) -> list[dict[str, Any]]:
    """Magical tiny clover-meadow dewdrop sparkles on beat 1 of alternate bars."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * 3.0
        voic = CHORDS[ch]
        notes.append({"start_beat": b0 + 0.0, "dur_beats": 0.8, "pitch": voic[-1] + 12, "velocity": 58})
        if bar % 2 == 1:
            notes.append({"start_beat": b0 + 2.0, "dur_beats": 0.8, "pitch": voic[1] + 12, "velocity": 50})
    return notes


# Playful fluttering Ocarina & Campfire Harmonica melodies (filling the breath pauses!)
OCARINA_INTRO_6B: list[dict[str, Any]] = [
    # Bars 1–6 (C | F | G7 | C | F | G7) — Leppi flutters over the clover!
    {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 72, "velocity": 74},   # C5
    {"start_beat": 0.5, "dur_beats": 0.5, "pitch": 76, "velocity": 76},   # E5
    {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 79, "velocity": 80},   # G5
    {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 76, "velocity": 74},   # E5
    {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 79, "velocity": 76},   # G5
    {"start_beat": 3.0, "dur_beats": 1.5, "pitch": 81, "velocity": 80},   # A5
    {"start_beat": 4.5, "dur_beats": 0.5, "pitch": 79, "velocity": 74},   # G5
    {"start_beat": 5.0, "dur_beats": 1.0, "pitch": 77, "velocity": 74},   # F5
    {"start_beat": 6.0, "dur_beats": 1.5, "pitch": 74, "velocity": 76},   # D5
    {"start_beat": 7.5, "dur_beats": 0.5, "pitch": 76, "velocity": 74},   # E5
    {"start_beat": 8.0, "dur_beats": 1.0, "pitch": 77, "velocity": 76},   # F5
    {"start_beat": 9.0, "dur_beats": 2.0, "pitch": 76, "velocity": 78},   # E5
    {"start_beat": 12.0, "dur_beats": 0.5, "pitch": 77, "velocity": 76},  # F5
    {"start_beat": 12.5, "dur_beats": 0.5, "pitch": 79, "velocity": 78},  # G5
    {"start_beat": 13.0, "dur_beats": 1.0, "pitch": 81, "velocity": 80},  # A5
    {"start_beat": 14.0, "dur_beats": 1.0, "pitch": 79, "velocity": 76},  # G5
    {"start_beat": 15.0, "dur_beats": 1.5, "pitch": 74, "velocity": 74},  # D5
    {"start_beat": 16.5, "dur_beats": 1.0, "pitch": 72, "velocity": 72},  # C5
]

# Tiny 3-note fluttering ladybug answers strictly inside the 1.25–1.5b breath rests!
OCARINA_VERSE_FLUTTERS_8B: list[dict[str, Any]] = [
    # Breath after Line 1 (b4.5..6.0)
    {"start_beat": 4.75, "dur_beats": 0.35, "pitch": 79, "velocity": 62},
    {"start_beat": 5.10, "dur_beats": 0.35, "pitch": 81, "velocity": 66},
    {"start_beat": 5.45, "dur_beats": 0.45, "pitch": 79, "velocity": 60},
    # Breath after Line 3 (b16.5..18.0)
    {"start_beat": 16.75, "dur_beats": 0.35, "pitch": 76, "velocity": 62},
    {"start_beat": 17.10, "dur_beats": 0.35, "pitch": 79, "velocity": 66},
    {"start_beat": 17.45, "dur_beats": 0.45, "pitch": 76, "velocity": 60},
]

# Smiling 2-bar chorus tail (Bars 9–10 of Chorus = b24..30)
OCARINA_CHORUS_TAG_10B: list[dict[str, Any]] = [
    {"start_beat": 4.75, "dur_beats": 0.5, "pitch": 81, "velocity": 62},
    {"start_beat": 5.25, "dur_beats": 0.6, "pitch": 79, "velocity": 64},
    # Joyful 2-bar flutter after "nauraa kanssasi leikkien" (b24..30)
    {"start_beat": 24.0, "dur_beats": 0.5, "pitch": 72, "velocity": 74},
    {"start_beat": 24.5, "dur_beats": 0.5, "pitch": 76, "velocity": 76},
    {"start_beat": 25.0, "dur_beats": 1.0, "pitch": 79, "velocity": 80},
    {"start_beat": 26.0, "dur_beats": 0.5, "pitch": 81, "velocity": 78},
    {"start_beat": 26.5, "dur_beats": 0.5, "pitch": 79, "velocity": 76},
    {"start_beat": 27.0, "dur_beats": 1.0, "pitch": 76, "velocity": 76},
    {"start_beat": 28.0, "dur_beats": 1.5, "pitch": 72, "velocity": 74},
]

# Joyful 8-bar meadow waltz dance ("Leppiksen lento!"): Harmonica & Ocarina trade phrases!
HARMONICA_DANCE_8B: list[dict[str, Any]] = [
    # Bars 1–4 (C | F | G7 | C): sunny campfire harmonica waltz solo!
    {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 67, "velocity": 78},   # G4
    {"start_beat": 1.0, "dur_beats": 0.5, "pitch": 64, "velocity": 74},   # E4
    {"start_beat": 1.5, "dur_beats": 0.5, "pitch": 67, "velocity": 76},   # G4
    {"start_beat": 2.0, "dur_beats": 1.0, "pitch": 72, "velocity": 82},   # C5
    {"start_beat": 3.0, "dur_beats": 1.5, "pitch": 69, "velocity": 80},   # A4
    {"start_beat": 4.5, "dur_beats": 0.5, "pitch": 67, "velocity": 74},   # G4
    {"start_beat": 5.0, "dur_beats": 1.0, "pitch": 65, "velocity": 76},   # F4
    {"start_beat": 6.0, "dur_beats": 1.0, "pitch": 62, "velocity": 76},   # D4
    {"start_beat": 7.0, "dur_beats": 1.0, "pitch": 65, "velocity": 78},   # F4
    {"start_beat": 8.0, "dur_beats": 1.0, "pitch": 67, "velocity": 80},   # G4
    {"start_beat": 9.0, "dur_beats": 2.5, "pitch": 64, "velocity": 78},   # E4
]

OCARINA_DANCE_8B: list[dict[str, Any]] = [
    # Bars 5–8 (F | C/E | Dm7 | G7): Ocarina flies higher and hands back to Verse 2!
    {"start_beat": 12.0, "dur_beats": 0.5, "pitch": 77, "velocity": 78},
    {"start_beat": 12.5, "dur_beats": 0.5, "pitch": 79, "velocity": 80},
    {"start_beat": 13.0, "dur_beats": 1.0, "pitch": 81, "velocity": 84},
    {"start_beat": 14.0, "dur_beats": 1.0, "pitch": 79, "velocity": 78},
    {"start_beat": 15.0, "dur_beats": 1.5, "pitch": 76, "velocity": 80},
    {"start_beat": 16.5, "dur_beats": 0.5, "pitch": 74, "velocity": 76},
    {"start_beat": 17.0, "dur_beats": 1.0, "pitch": 72, "velocity": 76},
    {"start_beat": 18.0, "dur_beats": 1.0, "pitch": 74, "velocity": 78},
    {"start_beat": 19.0, "dur_beats": 1.0, "pitch": 77, "velocity": 80},
    {"start_beat": 20.0, "dur_beats": 1.0, "pitch": 76, "velocity": 78},
    {"start_beat": 21.0, "dur_beats": 2.0, "pitch": 74, "velocity": 76},
]

OCARINA_OUTRO_6B: list[dict[str, Any]] = [
    # Bars 1–6 (C | Fmaj7 | C | Fmaj7 | C | Cadd9): Leppi gently lands on the child's hand!
    {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 72, "velocity": 70},
    {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 76, "velocity": 72},
    {"start_beat": 2.0, "dur_beats": 1.0, "pitch": 79, "velocity": 74},
    {"start_beat": 3.0, "dur_beats": 2.0, "pitch": 81, "velocity": 72},
    {"start_beat": 5.0, "dur_beats": 1.0, "pitch": 79, "velocity": 68},
    {"start_beat": 6.0, "dur_beats": 2.0, "pitch": 76, "velocity": 70},
    {"start_beat": 9.0, "dur_beats": 1.5, "pitch": 77, "velocity": 68},
    {"start_beat": 10.5, "dur_beats": 1.5, "pitch": 76, "velocity": 66},
    {"start_beat": 12.0, "dur_beats": 1.5, "pitch": 74, "velocity": 66},
    {"start_beat": 13.5, "dur_beats": 1.5, "pitch": 76, "velocity": 64},
    {"start_beat": 15.0, "dur_beats": 2.8, "pitch": 72, "velocity": 62},
]

TRIANGLE_CHORUS_10B: list[dict[str, Any]] = [
    {"start_beat": 0.0, "dur_beats": 1.5, "pitch": 84, "velocity": 62},
    {"start_beat": 12.0, "dur_beats": 1.5, "pitch": 84, "velocity": 58},
    {"start_beat": 24.0, "dur_beats": 2.0, "pitch": 88, "velocity": 64},
]

TRIANGLE_OUTRO_6B: list[dict[str, Any]] = [
    {"start_beat": 15.0, "dur_beats": 2.8, "pitch": 84, "velocity": 56},
]


def _verify_all_vocals() -> None:
    """Fail-closed check: 1:1 syllable match, G2..G3 1-octave range, >= 1.25b breaths, green SVS clarity."""
    all_pitches: list[int] = []
    for name, lyrics, notes in (
        ("Verse 1A", V1A_LYRICS, V1A_NOTES),
        ("Verse 1B", V1B_LYRICS, V1B_NOTES),
        ("Chorus A", CA_LYRICS, CA_NOTES),
        ("Chorus B", CB_LYRICS, CB_NOTES),
        ("Verse 2A", V2A_LYRICS, V2A_NOTES),
        ("Verse 2B", V2B_LYRICS, V2B_NOTES),
    ):
        rep = align_lyrics_to_notes(lyrics, notes)
        assert rep.overflow_syllables == (), f"{name}: overflow {rep.overflow_syllables}"
        assert rep.syllable_count == len(notes), f"{name}: {rep.syllable_count} syl != {len(notes)} notes"
        # Verify generous human breath between line 1 (idx 7) and line 2 (idx 8)
        end_l1 = float(notes[7]["start_beat"]) + float(notes[7]["dur_beats"])
        start_l2 = float(notes[8]["start_beat"])
        gap_b = start_l2 - end_l1
        assert gap_b >= 1.2, f"{name}: breath gap {gap_b}b too tight!"
        cl = analyze_vocal_clarity(
            notes,
            syllable_count=rep.syllable_count,
            bpm=BPM,
            length_bars=4,
            beats_per_bar=3.0,
            timbre_ref_path=str(SINGER_REF),
        )
        print(f"  [SVS guard] {name:<9}: {cl.status:<6} | breath={gap_b:.2f}b ({gap_b*60/BPM:.2f}s) | {cl.summary}")
        assert cl.status == "crisp", f"{name} not crisp: {cl}"
        all_pitches.extend(int(n["pitch"]) for n in notes)
    assert min(all_pitches) == 43 and max(all_pitches) == 55, (
        f"Expected G2..G3 (43..55), got {min(all_pitches)}..{max(all_pitches)}"
    )
    print("  [Range OK ] Exact vocal range verified: G2 (MIDI 43) .. G3 (MIDI 55) — 1 pure octave!")


def _normalize_lufs_gentle(audio: np.ndarray, sr: int, target_lufs: float = -14.0) -> np.ndarray:
    x = audio.astype(np.float64, copy=True)
    mono = x.mean(axis=1) if x.ndim > 1 else x
    active = mono[np.abs(mono) > 0.006]
    rms = float(np.sqrt(np.mean(active ** 2))) if len(active) else 0.05
    cur_db = 20.0 * np.log10(max(rms, 1e-9))
    gain_db = np.clip((target_lufs - (cur_db - 0.6)), -6.0, 9.0)
    x *= float(10.0 ** (gain_db / 20.0))
    ceil, knee = 0.87, 0.72
    mag = np.abs(x)
    over = mag > knee
    if np.any(over):
        excess = (mag[over] - knee) / (ceil - knee)
        x[over] = np.sign(x[over]) * (knee + (ceil - knee) * np.tanh(excess))
    return x.astype(np.float32)


def _export_mp3(wav_path: Path, mp3_path: Path, title: str, album: str) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(wav_path),
            "-codec:a", "libmp3lame", "-b:a", "320k",
            "-metadata", f"title={title}",
            "-metadata", "artist=Kaikukone (Henri)",
            "-metadata", f"album={album}",
            "-metadata", "date=2026",
            str(mp3_path),
        ],
        check=True,
    )


def build_song(*, fresh: bool = False) -> None:
    print("=== 1. Verifying Leppi Leppis lyrics, 3/4 breaths & G2..G3 range ===")
    _verify_all_vocals()

    if fresh and PROJ_DIR.exists():
        shutil.rmtree(PROJ_DIR)
    PROJ_DIR.mkdir(parents=True, exist_ok=True)

    ctrl = StudioApp(PROJ_DIR)
    ctrl.runner.register_engine(FinnishSVSEngine())
    ctrl.runner.register_engine(WasmSynthEngine())
    g = ctrl.graph

    # Project metadata
    bpm_n = g.resolve_tag("project.bpm")
    bp = bpm_n.payload_copy()
    bp["value"] = Decimal(str(BPM))
    g.update_node(bpm_n.id, bp)
    key_n = g.resolve_tag("project.key")
    kp = key_n.payload_copy()
    kp["value"] = KEY
    g.update_node(key_n.id, kp)
    ctrl.command_set_project_text("project.title", "Leppi Leppis", role="project_title", default_name="Song Title")
    ctrl.command_set_project_text("project.album", ALBUM_TITLE, role="project_album", default_name="Published Album")
    ctrl.command_set_project_text(
        "project.notes",
        (
            "Lastenlaulu Eppi Ketun leppäkerttuystävälle (C-duuri, 92 BPM, 3/4-valssi).\n"
            "Ääniala: G2 – G3 (MIDI 43–55, tasan 1 oktaavi, keskus C3–E3 — superrento Henrille; "
            "lapsi voi laulaa mukana oktaavia korkeammalta G3–G4!).\n"
            "Hengitystauot: 1.25–1.5 iskua (0.8–1.0 s) joka säkeen välissä Guide-Vocal Shadowingia varten.\n\n"
            "Säkeistö 1:\n"
            "Leppi leppis leppäkerttu,\n"
            "hän on nyrkkisi kokonen,\n"
            "punatakki, mustat pilkut,\n"
            "pieni ystävä iloinen.\n\n"
            "Kertosäe:\n"
            "Lennä Leppi, lennä kauas,\n"
            "niityn kukkien ylitse!\n"
            "Eppi Kettu odottelee,\n"
            "nauraa kanssasi leikkien!\n\n"
            "Säkeistö 2:\n"
            "Seitsemän on selän täplää,\n"
            "kaikki laskettiin yhdessä,\n"
            "kämmeneltä siivet aukee,\n"
            "päivä paistaa nyt metsässä!"
        ),
        role="project_notes",
        default_name="Song Memories & Notes",
    )

    assets_dir = PROJ_DIR / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    ref_dst = assets_dir / SINGER_REF.name
    if not ref_dst.exists():
        shutil.copy2(SINGER_REF, ref_dst)

    def _find_or_create(kind: str, name: str, payload: dict[str, Any]) -> Any:
        for n in g.nodes(kind=kind):
            if (n.name or "").strip() == name:
                return n
        return g.create_node(kind, payload, name=name)

    # ── Voices ──────────────────────────────────────────────────────────────
    svs_params = {
        "expression_mode": "humanize",
        "humanize": 0.35,
        "vibrato_depth_cents": 12.0,
        "portamento_sec": 0.028,
        "steps": 24,
        "guidance_scale": 2.2,
        "vocal_effort": 0.62,
        "vocal_breathiness": 0.14,
    }
    v_vocal = _find_or_create(
        "voice",
        "Leppi Kertoja (Matala Baritoni)",
        {
            "name": "Leppi Kertoja (Matala Baritoni)",
            "role": "vocal",
            "caption": "Warm gentle low Finnish bass-baritone storybook guide singer",
            "engine_id": "finnish_svs",
            "model_ref": "finnish_svs_v3",
            "reference_audio_path": f"assets/{SINGER_REF.name}",
            "default_params": svs_params,
        },
    )

    def make_wasm_voice(name: str, role: str, cart_id: str, preset: str, knobs: dict[str, float]) -> str:
        return _find_or_create(
            "voice",
            name,
            {
                "name": name,
                "role": "instrument",
                "caption": f"{name} ({role})",
                "engine_id": "wasm_synth",
                "model_ref": cart_id,
                "default_params": {"cartridge_id": cart_id, "preset": preset, "knobs": knobs},
            },
        ).id

    v_xylo = make_wasm_voice(
        "Meadow Xylophone", "keys", "gestate_marimba_v1", "bright_xylo",
        {"material": 0.42, "mallet_hard": 0.42, "decay_knob": 0.46, "room_mix": 0.24},
    )
    v_ocarina = make_wasm_voice(
        "Meadow Ocarina", "lead", "gestate_ocarina_v1", "clay_alto",
        {"tone": 0.48, "breath": 0.24, "vibrato": 0.36, "scoop": 0.24, "space": 0.38},
    )
    v_harp = make_wasm_voice(
        "Campfire Harmonica", "keys", "gestate_harmonica_v1", "campfire_tremolo",
        {"cup": 0.46, "breath": 0.28, "vibrato": 0.32, "tremolo": 0.42, "grit": 0.04, "space": 0.32},
    )
    v_pluck = make_wasm_voice(
        "Waltz Acoustic Pluck", "guitar", "gestate_bottleneck_v1", "muted_pluck",
        {"body_wood": 0.80, "damping": 0.56, "reverb_mix": 0.20},
    )
    v_bass = make_wasm_voice(
        "Meadow Euphonium Bass", "bass", "gestate_tuba_v1", "mellow_euphonium",
        {"brassiness": 0.08, "bell_warmth": 0.90, "room_mix": 0.18},
    )
    v_drums = make_wasm_voice(
        "Waltz Brush Kit", "drums", "gestate_living_drums_v1", "noir_brushes_wood",
        {"morph": 0.10, "snare_buzz": 0.06, "kit_tune": 0.52, "tightness": 0.68, "room_tape": 0.16},
    )
    v_dew = make_wasm_voice(
        "Clover Dewdrops", "perc", "gestate_waterdrop_v1", "liquid_kalimba",
        {"bloop": 0.42, "size": 0.36, "splash": 0.18, "ripples": 0.45, "cave": 0.24},
    )
    v_tri = make_wasm_voice(
        "Silver Triangle", "perc", "gestate_triangle_v1", "tiny_sparkle",
        {"tri_size": 0.24, "shimmer": 0.52, "ring_knob": 0.58, "beater": 0.36},
    )

    def add_phrase(name: str, notes: list[dict[str, Any]], bars: int, lyrics: str = "") -> str:
        for n in g.nodes(kind="phrase"):
            if (n.name or "").strip() == name:
                return n.id
        pl: dict[str, Any] = {
            "name": name,
            "notes": notes,
            "length_bars": bars,
            "time_sig": "3/4",
            "lyrics_text": "",
            "language": "fi",
        }
        if lyrics:
            ln = _find_or_create("text", f"{name} Lyrics", {"value": lyrics, "language": "fi", "role": "lyrics"})
            pl["lyrics_node_id"] = ln.id
        return g.create_node("phrase", pl, name=name).id

    def ren(pid: str, vid: str, seed: int = 42, sec: str = "") -> str:
        res = ctrl.command_render({"phrase_id": pid, "voice_id": vid, "seed": seed, "section_name": sec})
        return str(res["node"]["id"])

    print("=== 2. Rendering Finnish SVS v3 guide vocals (6 crisp 4-bar 3/4 phrases) ===")
    r_v1a = ren(add_phrase("Vocal V1A", V1A_NOTES, 4, V1A_LYRICS), v_vocal.id, 61, "v1a")
    r_v1b = ren(add_phrase("Vocal V1B", V1B_NOTES, 4, V1B_LYRICS), v_vocal.id, 62, "v1b")
    r_ca  = ren(add_phrase("Vocal Chorus A", CA_NOTES, 4, CA_LYRICS), v_vocal.id, 63, "ca")
    r_cb  = ren(add_phrase("Vocal Chorus B", CB_NOTES, 4, CB_LYRICS), v_vocal.id, 64, "cb")
    r_v2a = ren(add_phrase("Vocal V2A", V2A_NOTES, 4, V2A_LYRICS), v_vocal.id, 65, "v2a")
    r_v2b = ren(add_phrase("Vocal V2B", V2B_NOTES, 4, V2B_LYRICS), v_vocal.id, 66, "v2b")
    print("  All 6 vocal phrases rendered cleanly on XPU!")

    print("=== 3. Rendering sunlit 3/4 meadow-waltz WASM ensemble ===")
    prog_intro = ["C", "F", "G7", "C", "F", "G7"]
    prog_verse = ["C", "G/B", "Am7", "G7", "F", "C/E", "Dm7", "G7"]
    prog_chorus = ["F", "G7", "C", "Am7", "Dm7", "G7", "C", "C", "F", "G7"]
    prog_chorus_fin = ["F", "G7", "C", "Am7", "Dm7", "G7", "C", "C", "C", "C"]
    prog_dance = ["C", "F", "G7", "C", "F", "C/E", "Dm7", "G7"]
    prog_outro = ["C", "Fmaj7", "C", "Fmaj7", "C", "Cadd9"]

    # Intro (6 bars)
    r_xyl_in = ren(add_phrase("Xylo Intro", make_waltz_xylo(prog_intro), 6), v_xylo, 10)
    r_plk_in = ren(add_phrase("Pluck Intro", make_waltz_pluck(prog_intro), 6), v_pluck, 11)
    r_bas_in = ren(add_phrase("Bass Intro", make_waltz_bass(prog_intro, gentle=True), 6), v_bass, 12)
    r_oca_in = ren(add_phrase("Ocarina Intro", OCARINA_INTRO_6B, 6), v_ocarina, 13)

    # Verse (8 bars)
    r_xyl_v = ren(add_phrase("Xylo Verse", make_waltz_xylo(prog_verse), 8), v_xylo, 20)
    r_plk_v = ren(add_phrase("Pluck Verse", make_waltz_pluck(prog_verse), 8), v_pluck, 21)
    r_bas_v = ren(add_phrase("Bass Verse", make_waltz_bass(prog_verse), 8), v_bass, 22)
    r_drm_v = ren(add_phrase("Brushes Verse", make_waltz_brushes(8, chorus=False), 8), v_drums, 23)
    r_oca_v = ren(add_phrase("Ocarina Verse Flutters", OCARINA_VERSE_FLUTTERS_8B, 8), v_ocarina, 24)
    r_hrp_v = ren(add_phrase("Harmonica Verse Cushion", make_waltz_harmonica_chords(prog_verse), 8), v_harp, 25)

    # Chorus 1 & 2 (10 bars)
    r_xyl_c1 = ren(add_phrase("Xylo Chorus 1", make_waltz_xylo(prog_chorus), 10), v_xylo, 30)
    r_plk_c1 = ren(add_phrase("Pluck Chorus 1", make_waltz_pluck(prog_chorus), 10), v_pluck, 31)
    r_bas_c1 = ren(add_phrase("Bass Chorus 1", make_waltz_bass(prog_chorus), 10), v_bass, 32)
    r_hrp_c1 = ren(add_phrase("Harmonica Chorus 1", make_waltz_harmonica_chords(prog_chorus), 10), v_harp, 33)
    r_dew_c1 = ren(add_phrase("Dewdrops Chorus 1", make_dewdrop_sparkles(prog_chorus), 10), v_dew, 34)
    r_drm_c  = ren(add_phrase("Brushes Chorus", make_waltz_brushes(10, chorus=True), 10), v_drums, 35)
    r_oca_c  = ren(add_phrase("Ocarina Chorus Tag", OCARINA_CHORUS_TAG_10B, 10), v_ocarina, 36)
    r_tri_c  = ren(add_phrase("Triangle Chorus", TRIANGLE_CHORUS_10B, 10), v_tri, 37)

    r_xyl_c2 = ren(add_phrase("Xylo Chorus 2", make_waltz_xylo(prog_chorus_fin), 10), v_xylo, 40)
    r_plk_c2 = ren(add_phrase("Pluck Chorus 2", make_waltz_pluck(prog_chorus_fin), 10), v_pluck, 41)
    r_bas_c2 = ren(add_phrase("Bass Chorus 2", make_waltz_bass(prog_chorus_fin), 10), v_bass, 42)
    r_hrp_c2 = ren(add_phrase("Harmonica Chorus 2", make_waltz_harmonica_chords(prog_chorus_fin), 10), v_harp, 43)
    r_dew_c2 = ren(add_phrase("Dewdrops Chorus 2", make_dewdrop_sparkles(prog_chorus_fin), 10), v_dew, 44)

    # Dance break (8 bars)
    r_xyl_d = ren(add_phrase("Xylo Dance", make_waltz_xylo(prog_dance), 8), v_xylo, 50)
    r_plk_d = ren(add_phrase("Pluck Dance", make_waltz_pluck(prog_dance), 8), v_pluck, 51)
    r_bas_d = ren(add_phrase("Bass Dance", make_waltz_bass(prog_dance), 8), v_bass, 52)
    r_drm_d = ren(add_phrase("Brushes Dance", make_waltz_brushes(8, chorus=True), 8), v_drums, 53)
    r_hrp_d = ren(add_phrase("Harmonica Dance Solo", HARMONICA_DANCE_8B, 8), v_harp, 54)
    r_oca_d = ren(add_phrase("Ocarina Dance Reply", OCARINA_DANCE_8B, 8), v_ocarina, 55)
    r_dew_d = ren(add_phrase("Dewdrops Dance", make_dewdrop_sparkles(prog_dance), 8), v_dew, 56)

    # Outro (6 bars)
    r_xyl_o = ren(add_phrase("Xylo Outro", make_waltz_xylo(prog_outro, gentle=True), 6), v_xylo, 60)
    r_plk_o = ren(add_phrase("Pluck Outro", make_waltz_pluck(prog_outro, gentle=True), 6), v_pluck, 61)
    r_bas_o = ren(add_phrase("Bass Outro", make_waltz_bass(prog_outro, gentle=True), 6), v_bass, 62)
    r_oca_o = ren(add_phrase("Ocarina Outro", OCARINA_OUTRO_6B, 6), v_ocarina, 63)
    r_dew_o = ren(add_phrase("Dewdrops Outro", make_dewdrop_sparkles(prog_outro), 6), v_dew, 64)
    r_tri_o = ren(add_phrase("Triangle Outro", TRIANGLE_OUTRO_6B, 6), v_tri, 65)

    # ── Mixer & FX Chains ───────────────────────────────────────────────────
    print("=== 4. Configuring Mixer, FX Chains & 56-Bar 3/4 Track Arrangement ===")
    fx_vocal = _find_or_create(
        "fx_chain",
        "Vocal Meadow FX",
        {
            "preset": "deep_baritone_vocal",
            "modules": [
                {"type": "hpf", "enabled": True, "freq_hz": 80},
                {"type": "eq3", "enabled": True, "low_db": 0.8, "mid_db": 1.6, "high_db": 2.2},
                {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 2.6, "attack_ms": 12.0, "release_ms": 130.0},
            ],
        },
    ).id
    fx_acc = _find_or_create(
        "fx_chain",
        "Meadow Pocket FX",
        {
            "preset": "warm_piano",
            "modules": [
                {"type": "hpf", "enabled": True, "freq_hz": 120},
                {"type": "eq3", "enabled": True, "low_db": 0.0, "mid_db": -2.2, "high_db": 0.4},
            ],
        },
    ).id
    fx_bass = _find_or_create("fx_chain", "Meadow Bass FX", {"preset": "bass", "modules": list(FX_ROLE_PRESETS["bass"])}).id
    fx_room = _find_or_create("fx_chain", "Meadow Room FX", {"preset": "studio_room_send", "modules": list(FX_ROLE_PRESETS["studio_room_send"])}).id
    fx_master = _find_or_create("fx_chain", "Meadow Master FX", {"preset": "master", "modules": list(FX_ROLE_PRESETS["master"])}).id

    ch_room_n = _find_or_create(
        "mix_channel",
        "Meadow Room",
        {
            "name": "Meadow Room",
            "channel_key": "room",
            "gain_db": Decimal("-3.0"),
            "pan": Decimal("0"),
            "mute": False,
            "solo": False,
            "fx": [],
            "sends": [],
            "placements": [],
            "fx_chain_node_id": fx_room,
        },
    )

    ch_specs: list[tuple[str, str, float, float, str | None, float | None]] = [
        ("vocal",   "Leppi Laulu",    3.8,   0.0,   fx_vocal, -14.5),
        ("ocarina", "Okariina",      -4.5,  -0.25,  fx_acc,   -12.0),
        ("harp",    "Huuliharppu",   -8.5,   0.28,  fx_acc,   -13.5),
        ("xylo",    "Ksylofoni",     -6.5,  -0.38,  fx_acc,   -15.0),
        ("pluck",   "Valssinäpp.",   -6.2,   0.42,  fx_acc,   -15.0),
        ("dew",     "Kastepisarat",  -9.5,   0.36,  fx_acc,   -11.0),
        ("bass",    "Pehmeä Basso",  -4.2,   0.0,   fx_bass,  None),
        ("drums",   "Harjarummut",   -6.8,   0.05,  None,     -18.0),
        ("tri",     "Triangeli",    -11.5,  -0.34,  None,     -10.0),
    ]
    channel_ids: list[str] = []
    vocal_ch_id = ""
    for ckey, cname, gdb, panv, fxc, send_db in ch_specs:
        sends = []
        if send_db is not None:
            lvl_n = _find_or_create("decimal", f"{cname} Room Send", {"value": Decimal(str(send_db))})
            sends.append({"send_id": f"s_room_{ckey}", "target_channel_id": ch_room_n.id, "pre_fader": False, "level_node_id": lvl_n.id})
        pl_ch: dict[str, Any] = {
            "name": cname, "channel_key": ckey, "gain_db": Decimal(str(gdb)), "pan": Decimal(str(panv)),
            "mute": False, "solo": False, "fx": [], "sends": sends, "placements": [],
        }
        if fxc:
            pl_ch["fx_chain_node_id"] = fxc
        existing_ch = next((n for n in g.nodes(kind="mix_channel") if (n.payload or {}).get("channel_key") == ckey), None)
        if existing_ch is not None:
            g.update_node(existing_ch.id, pl_ch)
            chn = g.get(existing_ch.id)
        else:
            chn = g.create_node("mix_channel", pl_ch, name=cname)
        channel_ids.append(chn.id)
        if ckey == "vocal":
            vocal_ch_id = chn.id
    channel_ids.append(ch_room_n.id)

    mb_pl = g.get("mix_master").payload_copy()
    mb_pl["channel_ids"] = channel_ids
    mb_pl["target_lufs"] = Decimal("-14")
    mb_pl["fx_chain_node_id"] = fx_master
    g.update_node("mix_master", mb_pl)

    # ── Track Arrangement (56 bars in 3/4 = 168 beats) ──────────────────────
    clips: list[dict[str, Any]] = []
    cid_i = 0

    def add_clip(rid: str, ch: str, start_b: float, gain_db: float = 0.0, fi: float = 0.01, fo: float = 0.05) -> None:
        nonlocal cid_i
        cid_i += 1
        clips.append({
            "clip_id": f"clip_ll_{cid_i:03d}",
            "source_node_id": rid,
            "realization_id": rid,
            "lane_id": f"lane_{ch}",
            "channel": ch,
            "start_beat": Decimal(str(start_b)),
            "gain_db": Decimal(str(gain_db)),
            "trim_start_sec": Decimal("0"),
            "fade_in_sec": Decimal(str(fi)),
            "fade_out_sec": Decimal(str(fo)),
        })

    # 1. Intro (Bars 1–6, b0..18)
    add_clip(r_xyl_in, "xylo", 0.0)
    add_clip(r_plk_in, "pluck", 0.0)
    add_clip(r_bas_in, "bass", 0.0, gain_db=-1.5)
    add_clip(r_oca_in, "ocarina", 0.0, gain_db=0.4)

    # 2. Verse 1 (Bars 7–14, b18..42)
    add_clip(r_v1a, "vocal", 18.0)
    add_clip(r_v1b, "vocal", 30.0)
    add_clip(r_xyl_v, "xylo", 18.0)
    add_clip(r_plk_v, "pluck", 18.0)
    add_clip(r_bas_v, "bass", 18.0)
    add_clip(r_drm_v, "drums", 18.0)
    add_clip(r_oca_v, "ocarina", 18.0, gain_db=-1.0)

    # 3. Chorus 1 (Bars 15–24, b42..72)
    add_clip(r_ca, "vocal", 42.0)
    add_clip(r_cb, "vocal", 54.0)
    add_clip(r_xyl_c1, "xylo", 42.0)
    add_clip(r_plk_c1, "pluck", 42.0)
    add_clip(r_bas_c1, "bass", 42.0)
    add_clip(r_hrp_c1, "harp", 42.0, gain_db=-2.0)
    add_clip(r_dew_c1, "dew", 42.0)
    add_clip(r_drm_c, "drums", 42.0)
    add_clip(r_oca_c, "ocarina", 42.0, gain_db=-0.5)
    add_clip(r_tri_c, "tri", 42.0)

    # 4. Dance Break — "Leppiksen lento!" (Bars 25–32, b72..96)
    add_clip(r_xyl_d, "xylo", 72.0, gain_db=0.8)
    add_clip(r_plk_d, "pluck", 72.0, gain_db=0.5)
    add_clip(r_bas_d, "bass", 72.0)
    add_clip(r_drm_d, "drums", 72.0)
    add_clip(r_hrp_d, "harp", 72.0, gain_db=3.5)
    add_clip(r_oca_d, "ocarina", 72.0, gain_db=1.0)
    add_clip(r_dew_d, "dew", 72.0)

    # 5. Verse 2 — "Seitsemän täplää" (Bars 33–40, b96..120)
    add_clip(r_v2a, "vocal", 96.0)
    add_clip(r_v2b, "vocal", 108.0)
    add_clip(r_xyl_v, "xylo", 96.0)
    add_clip(r_plk_v, "pluck", 96.0)
    add_clip(r_bas_v, "bass", 96.0)
    add_clip(r_drm_v, "drums", 96.0)
    add_clip(r_oca_v, "ocarina", 96.0, gain_db=-1.0)
    add_clip(r_hrp_v, "harp", 96.0, gain_db=-4.5)

    # 6. Chorus 2 — "Eppi ja Leppi yhdessä!" (Bars 41–50, b120..150)
    add_clip(r_ca, "vocal", 120.0)
    add_clip(r_cb, "vocal", 132.0)
    add_clip(r_xyl_c2, "xylo", 120.0)
    add_clip(r_plk_c2, "pluck", 120.0)
    add_clip(r_bas_c2, "bass", 120.0)
    add_clip(r_hrp_c2, "harp", 120.0, gain_db=-1.5)
    add_clip(r_dew_c2, "dew", 120.0)
    add_clip(r_drm_c, "drums", 120.0)
    add_clip(r_oca_c, "ocarina", 120.0, gain_db=-0.5)
    add_clip(r_tri_c, "tri", 120.0)

    # 7. Outro — "Leppi laskeutuu kädelle" (Bars 51–56, b150..168)
    add_clip(r_xyl_o, "xylo", 150.0, fo=0.6)
    add_clip(r_plk_o, "pluck", 150.0, fo=0.8)
    add_clip(r_bas_o, "bass", 150.0, gain_db=-2.0, fo=0.8)
    add_clip(r_oca_o, "ocarina", 150.0, fo=0.8)
    add_clip(r_dew_o, "dew", 150.0)
    add_clip(r_tri_o, "tri", 150.0)

    c_rit = _find_or_create(
        "curve",
        "Outro Waltz Ritardando",
        {
            "points": [
                {"beat": Decimal("0"), "value": Decimal("92")},
                {"beat": Decimal("4"), "value": Decimal("88")},
                {"beat": Decimal("8"), "value": Decimal("82")},
                {"beat": Decimal("12"), "value": Decimal("74")},
            ],
            "length_beats": Decimal("12"),
            "min_val": Decimal("60"),
            "max_val": Decimal("120"),
            "unit": "BPM",
        },
    ).id

    # Include an empty ready-to-record lane for Henri's live shadowing vocal right under the guide vocal!
    lanes = [
        {"lane_id": "lane_vocal", "label": "Leppi Laulu (Guide)", "default_channel": "vocal"},
        {"lane_id": "lane_vocal_henri", "label": "Leppi Laulu (Henri)", "default_channel": "vocal"},
    ] + [
        {"lane_id": f"lane_{ckey}", "label": cname, "default_channel": ckey}
        for ckey, cname, *_ in ch_specs
        if ckey != "vocal"
    ]
    markers = [
        {"beat": Decimal("0"),   "label": "Intro · Apilaniitty"},
        {"beat": Decimal("18"),  "label": "Säkeistö 1 · Leppi leppis"},
        {"beat": Decimal("42"),  "label": "Kertosäe 1 · Lennä Leppi!"},
        {"beat": Decimal("72"),  "label": "Välisoitto · Leppiksen lento"},
        {"beat": Decimal("96"),  "label": "Säkeistö 2 · Seitsemän täplää"},
        {"beat": Decimal("120"), "label": "Kertosäe 2 · Eppi & Leppi"},
        {"beat": Decimal("150"), "label": "Outro · Laskeutuminen kädelle"},
    ]
    automations = [
        {
            "auto_id": "auto_ll_rit",
            "curve_node_id": c_rit,
            "channel": "master",
            "param": "bpm",
            "start_beat": Decimal("156"),
            "duration_beats": Decimal("12"),
        },
    ]

    track_payload = {
        "name": "Leppi Leppis — Main Arrangement",
        "length_bars": 56,
        "time_sig": "3/4",
        "lanes": lanes,
        "clips": clips,
        "markers": markers,
        "automations": automations,
    }
    if g.get("track_song") is not None:
        g.update_node("track_song", track_payload)
    else:
        g.create_node("track", track_payload, name="Leppi Leppis — Main Arrangement", node_id="track_song")
        g.bind_tag("project.track", "track_song")

    ctrl._save()

    # ── Bounce Guide Song + Karaoke/Sing-Along WAV & 320k MP3 ───────────────
    print("=== 5. Bouncing Full Song & Karaoke Sing-Along WAV + 320k MP3 ===")
    wav_full = PROJ_DIR / "leppi_leppis.wav"
    mp3_full = PROJ_DIR / "leppi_leppis.mp3"
    export_project_outputs(PROJ_DIR, g, ctrl.runner, mode="wav", track_id="track_song", mixer_id="mix_master", out_path=wav_full)
    full_audio, sr = read_audio_file(wav_full)
    full_master = _normalize_lufs_gentle(full_audio, sr, target_lufs=-14.0)
    write_audio_file(wav_full, full_master, sr)
    _export_mp3(wav_full, mp3_full, "Leppi Leppis", ALBUM_TITLE)
    print(f"  Full Song : {mp3_full} ({len(full_master)/sr:.1f}s, peak={20*np.log10(max(float(np.max(np.abs(full_master))),1e-9)):.2f} dBFS)")

    vch_pl = g.get(vocal_ch_id).payload_copy()
    vch_pl["mute"] = True
    g.update_node(vocal_ch_id, vch_pl)
    wav_kar = PROJ_DIR / "leppi_leppis_karaoke.wav"
    mp3_kar = PROJ_DIR / "leppi_leppis_karaoke.mp3"
    export_project_outputs(PROJ_DIR, g, ctrl.runner, mode="wav", track_id="track_song", mixer_id="mix_master", out_path=wav_kar)
    kar_audio, sr = read_audio_file(wav_kar)
    kar_master = _normalize_lufs_gentle(kar_audio, sr, target_lufs=-14.5)
    write_audio_file(wav_kar, kar_master, sr)
    _export_mp3(wav_kar, mp3_kar, "Leppi Leppis (Yhteislaulu / Karaoke)", ALBUM_TITLE)
    print(f"  Karaoke   : {mp3_kar} ({len(kar_master)/sr:.1f}s)")

    vch_pl["mute"] = False
    g.update_node(vocal_ch_id, vch_pl)
    ctrl._save()
    print("=== DONE! ===")


if __name__ == "__main__":
    build_song(fresh="--fresh" in sys.argv)
