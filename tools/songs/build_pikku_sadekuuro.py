#!/usr/bin/env python3
"""Build *Pikku sadekuuro ja sateenkaari* — alternating 4/4 + 3/4 Finnish storybook song
(`A minor -> C major`, `88 BPM`, `4/4 + 3/4 + 4/4 + 3/4`).

Track #4 of *Eppi Kettu seikkailee*, weaving the album's character-meter motif directly into the story:
  - **4/4 bars (odd bars):** Eppi Kettu's steady protective footsteps sheltering Leppi under a dandelion leaf.
  - **3/4 bars (even bars):** Leppi Leppis's fluttering three-beat ladybug sway & natural breathing pocket!
  - **A minor -> C major bloom:** Gentle raindrop suspense (`gestate_waterdrop_v1`) parting into a radiant
    rainbow chorus (`gestate_stereopad_v1`, `gestate_harmonica_v1` v1.0.1, `gestate_triangle_v1`,
    `gestate_ocarina_v1`, `gestate_epiano_v1`, `gestate_tuba_v1`, `gestate_living_drums_v1`).

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/songs/build_pikku_sadekuuro.py
"""
from __future__ import annotations

import argparse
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

from core.kinds import beats_per_bar
from core.tuning import midi_to_note_name
from core.vocal_clarity import analyze_vocal_clarity
from engine.audio_io import read_audio_file, write_audio_file
from engine.finnish import align_lyrics_to_notes, syllabify_text
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.project_io import export_project_outputs
from ui.server import StudioApp

PROJ_DIR = Path.home() / "super-studio-projects" / "pikku_sadekuuro"
SINGER_REF = REPO_ROOT / "models" / "voices" / "fi_bass_folk.flac"
BPM = 88.0
KEY = "A minor"
ALBUM_TITLE = "Eppi Kettu seikkailee"
PHRASE_TS = "7/4"  # 1 phrase bar = 7.0 beats = exact 1 pair of [4/4 + 3/4] bars in track_song!


def _nt(sb: float, dur: float, pitch: int, vel: int = 88) -> dict[str, Any]:
    return {
        "start_beat": str(Decimal(str(round(sb, 4))).normalize()),
        "dur_beats": str(Decimal(str(round(dur, 4))).normalize()),
        "pitch": int(pitch),
        "velocity": int(vel),
    }


def _line_4_plus_3(pitches: list[int], vels: list[int] | None = None) -> list[dict[str, Any]]:
    """11-syllable line across 4/4 (8 eighths: 0.0..3.5) + 3/4 (3 syllables: 4.0, 4.5, 5.0 [0.75b]) -> 1.25b (852ms) breath!"""
    assert len(pitches) == 11
    offs = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0]
    durs = [0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.75]
    vs = vels or [98, 86, 94, 86, 96, 86, 94, 88, 100, 90, 96]
    return [_nt(o, d, p, v) for o, d, p, v in zip(offs, durs, pitches, vs)]


# ── 12 Vocal Phrases (strictly A2=45 .. G3=55, 10 semitones < 1 octave!) ──────
# MIDI: A2=45, B2=47, C3=48, D3=50, E3=52, F3=53, G3=55

VOCAL_SPECS: list[dict[str, Any]] = [
    # Säkeistö 1 (A minor: Am|Em, Dm|Am, F|C, Dm|E7)
    {
        "name": "0 Pikku pilvi liukuu ylle ropisee",
        "lyrics": "Pikku pilvi liukuu ylle ropisee",
        "section": "v1_0",
        "seed": 201,
        "notes": _line_4_plus_3([52, 52, 50, 48, 50, 48, 45, 48, 47, 52, 47]),
    },
    {
        "name": "1 Lepin pienet siivet kastuu värisee",
        "lyrics": "Lepin pienet siivet kastuu värisee",
        "section": "v1_1",
        "seed": 202,
        "notes": _line_4_plus_3([50, 50, 53, 52, 50, 48, 50, 53, 52, 48, 45]),
    },
    {
        "name": "2 Eppi taittaa suuren lehden voikukan",
        "lyrics": "Eppi taittaa suuren lehden voikukan",
        "section": "v1_2",
        "seed": 203,
        "notes": _line_4_plus_3([48, 48, 53, 53, 52, 50, 48, 53, 52, 50, 48]),
    },
    {
        "name": "3 Alla lehden lämmin suoja ystävän",
        "lyrics": "Alla lehden lämmin suoja ystävän",
        "section": "v1_3",
        "seed": 204,
        "notes": _line_4_plus_3([50, 50, 53, 52, 50, 48, 50, 53, 52, 50, 52]),
    },
    # Kertosäe (C major rainbow bloom: C|G, Am|F, Dm|G, C|C)
    {
        "name": "4 Pilven takaa aurinko nyt pilkistää",
        "lyrics": "Pilven takaa aurinko nyt pilkistää",
        "section": "ch_0",
        "seed": 205,
        "notes": _line_4_plus_3([48, 52, 55, 55, 53, 52, 50, 52, 50, 47, 50]),
    },
    {
        "name": "5 Taivaan kaari väreissänsä kimmeltää",
        "lyrics": "Taivaan kaari väreissänsä kimmeltää",
        "section": "ch_1",
        "seed": 206,
        "notes": _line_4_plus_3([52, 52, 55, 52, 50, 48, 50, 52, 53, 52, 48]),
    },
    {
        "name": "6 Puna kelta vihreä ja sininen",
        "lyrics": "Puna kelta vihreä ja sininen",
        "section": "ch_2",
        "seed": 207,
        "notes": _line_4_plus_3([50, 50, 53, 53, 52, 50, 48, 50, 47, 50, 55]),
    },
    {
        "name": "7 Sateenkaari loistaa yllä metsämaan",
        "lyrics": "Sateenkaari loistaa yllä metsämaan",
        "section": "ch_3",
        "seed": 208,
        "notes": _line_4_plus_3([55, 53, 52, 50, 52, 53, 52, 50, 52, 50, 48]),
    },
    # Säkeistö 2 (A minor -> G7 sunny turnaround: Am|Em, Dm|Am, F|C, Dm|G7)
    {
        "name": "8 Sadekuuro hiipuu hiljaa taukoaa",
        "lyrics": "Sadekuuro hiipuu hiljaa taukoaa",
        "section": "v2_0",
        "seed": 209,
        "notes": _line_4_plus_3([52, 52, 50, 48, 50, 48, 45, 48, 47, 52, 47]),
    },
    {
        "name": "9 Koivun lehdet pisaroissa kimaltaa",
        "lyrics": "Koivun lehdet pisaroissa kimaltaa",
        "section": "v2_1",
        "seed": 230,
        "notes": _line_4_plus_3([50, 50, 53, 52, 50, 48, 50, 53, 52, 48, 45]),
    },
    {
        "name": "10 Leppi puistaa siipiänsä lentoon taas",
        "lyrics": "Leppi puistaa siipiänsä lentoon taas",
        "section": "v2_2",
        "seed": 211,
        "notes": _line_4_plus_3([48, 48, 53, 53, 52, 50, 48, 53, 52, 50, 48]),
    },
    {
        "name": "11 Eppi nauraa ystävälle lähdetään",
        "lyrics": "Eppi nauraa ystävälle lähdetään",
        "section": "v2_3",
        "seed": 212,
        "notes": _line_4_plus_3([50, 50, 53, 52, 50, 48, 50, 53, 50, 52, 55]),
    },
]

# ── Chord Voicings (Upper C4..A4 clear of vocal A2..G3 + Deep Bass Roots) ────
CHORD_UPPER: dict[str, list[int]] = {
    "Am":    [60, 64, 69],        # C4 E4 A4
    "Em":    [59, 64, 67],        # B3 E4 G4
    "Dm":    [62, 65, 69],        # D4 F4 A4
    "F":     [60, 65, 69],        # C4 F4 A4
    "C":     [60, 64, 67],        # C4 E4 G4
    "Cadd9": [60, 62, 64, 67],    # C4 D4 E4 G4
    "G":     [59, 62, 67],        # B3 D4 G4
    "G7":    [59, 62, 65, 67],    # B3 D4 F4 G4
    "E7":    [59, 62, 64, 68],    # B3 D4 E4 G#4
}
BASS_ROOT: dict[str, int] = {
    "Am": 33, "Em": 40, "Dm": 38, "F": 41, "C": 36, "Cadd9": 36, "G": 43, "G7": 43, "E7": 40,
}
BASS_FIFTH: dict[str, int] = {
    "Am": 40, "Em": 35, "Dm": 45, "F": 36, "C": 43, "Cadd9": 43, "G": 38, "G7": 38, "E7": 35,
}

# Section chord pairs: list of (4/4_chord, 3/4_chord) — each pair = 7.0 beats!
PROG_INTRO: list[tuple[str, str]] = [("Am", "Am"), ("Dm", "Am"), ("F", "E7")]
PROG_V1:    list[tuple[str, str]] = [("Am", "Em"), ("Dm", "Am"), ("F", "C"), ("Dm", "E7")]
PROG_CH:    list[tuple[str, str]] = [("C", "G"), ("Am", "F"), ("Dm", "G"), ("C", "C")]
PROG_INT:   list[tuple[str, str]] = [("F", "C"), ("G", "Am"), ("Dm", "E7")]
PROG_V2:    list[tuple[str, str]] = [("Am", "Em"), ("Dm", "Am"), ("F", "C"), ("Dm", "G7")]
PROG_OUTRO: list[tuple[str, str]] = [("F", "C"), ("G", "C"), ("F", "Cadd9")]


def attach_syllables(spec: dict[str, Any]) -> list[dict[str, Any]]:
    syls = syllabify_text(spec["lyrics"])
    notes = [dict(n) for n in spec["notes"]]
    if len(syls) != len(notes):
        raise ValueError(f"{spec['name']}: {len(syls)} syls {syls} != {len(notes)} notes")
    for nt, sy in zip(notes, syls):
        nt["syllable"] = sy
    return notes


def make_rhodes_4_3(pairs: list[tuple[str, str]], *, warm_outro: bool = False) -> list[dict[str, Any]]:
    """Cozy 4/4 + 3/4 Velvet Rhodes accompaniment clearly feeling 4 beats + 3 beats."""
    notes: list[dict[str, Any]] = []
    for idx, (c4, c3) in enumerate(pairs):
        b0 = idx * 7.0
        # 4/4 bar (beats 0..4): warm chord on 1, gentle answer on 3
        v4 = CHORD_UPPER[c4]
        for p in v4:
            notes.append(_nt(b0 + 0.0, 1.85, p, 58))
            notes.append(_nt(b0 + 2.0, 1.85, p, 50))
        # 3/4 bar (beats 4..7): swaying waltz cushion on 1, light echo on 2 & 3
        v3 = CHORD_UPPER[c3]
        if warm_outro and idx == len(pairs) - 1:
            for p in v3:
                notes.append(_nt(b0 + 4.0, 2.85, p, 54))
        else:
            for p in v3:
                notes.append(_nt(b0 + 4.0, 1.45, p, 56))
            notes.append(_nt(b0 + 5.5, 1.25, v3[1], 44))
            notes.append(_nt(b0 + 5.5, 1.25, v3[-1], 46))
    return notes


def make_bass_4_3(pairs: list[tuple[str, str]], *, outro: bool = False) -> list[dict[str, Any]]:
    """Warm Euphonium Bass outlining Eppi's 4/4 step (0, 2) + Leppi's 3/4 sway (4, 5.5)."""
    notes: list[dict[str, Any]] = []
    for idx, (c4, c3) in enumerate(pairs):
        b0 = idx * 7.0
        # 4/4 bar: steady fox footsteps (root on 1, fifth on 3)
        notes.append(_nt(b0 + 0.0, 1.75, BASS_ROOT[c4], 84))
        notes.append(_nt(b0 + 2.0, 1.75, BASS_FIFTH[c4], 72))
        # 3/4 bar: gentle ladybug sway (root on 1, light pickup on 2.5)
        if outro and idx == len(pairs) - 1:
            notes.append(_nt(b0 + 4.0, 2.80, BASS_ROOT[c3], 76))
        else:
            notes.append(_nt(b0 + 4.0, 1.40, BASS_ROOT[c3], 82))
            notes.append(_nt(b0 + 5.5, 1.20, BASS_FIFTH[c3], 66))
    return notes


def make_raindrops_4_3(pairs: list[tuple[str, str]], *, density: str = "shower") -> list[dict[str, Any]]:
    """Musical gestate_waterdrop_v1 raindrops — busy pattering in shower, sparse dewdrops in rainbow!"""
    notes: list[dict[str, Any]] = []
    for idx, (c4, c3) in enumerate(pairs):
        b0 = idx * 7.0
        u4 = [p + 12 for p in CHORD_UPPER[c4]]  # C5..A5 sparkling drops
        u3 = [p + 12 for p in CHORD_UPPER[c3]]
        if density == "intro":
            # Drops start sparse and gently pick up as the cloud drifts overhead!
            pat4 = [(0.5, u4[2], 54), (2.0, u4[0], 50), (3.5, u4[1], 56)]
            pat3 = [(4.5, u3[2], 52), (5.5, u3[1], 60), (6.25, u3[0] + 12, 56)]
            if idx >= 1:
                pat4.append((1.5, u4[1], 48))
                pat4.append((2.75, u4[2], 52))
            for o, p, v in pat4 + pat3:
                notes.append(_nt(b0 + o, 0.35, p, v))
        elif density == "shower":
            # Cozy rhythmic pattering on offbeats + cute drop-echoes in the 3/4 breath pocket (5.75..6.75)!
            pat4 = [
                (0.5, u4[2], 50), (1.5, u4[0], 46), (2.5, u4[1], 52), (3.5, u4[2], 48),
            ]
            pat3 = [
                (4.5, u3[1], 48),
                (5.75, u3[2], 62), (6.25, u3[0] + 12, 58),  # sparkling raindrop answer in breath pocket!
            ]
            for o, p, v in pat4 + pat3:
                notes.append(_nt(b0 + o, 0.32, p, v))
        elif density == "fading":
            # Shower tapering off in Verse 2 — gentler drops, sparkling on birch leaves!
            pat4 = [(0.5, u4[2], 44), (2.5, u4[1], 46)]
            pat3 = [(5.75, u3[2], 56), (6.35, u3[0] + 12, 52)]
            if idx < 2:
                pat4.append((1.5, u4[0], 42))
            for o, p, v in pat4 + pat3:
                notes.append(_nt(b0 + o, 0.32, p, v))
        elif density == "dew":
            # Just 1-2 shimmering dewdrops in the 3/4 rainbow breath pocket!
            notes.append(_nt(b0 + 5.75, 0.40, u3[-1] + (0 if u3[-1] >= 79 else 12), 54))
            if idx % 2 == 0:
                notes.append(_nt(b0 + 6.35, 0.40, u3[0] + 12, 46))
    return notes


def make_rainbow_pad_4_3(pairs: list[tuple[str, str]], *, outro: bool = False) -> list[dict[str, Any]]:
    """Warm sunlit Stereo Pad (velvet_choir) that ONLY blooms when the clouds open into C major!"""
    notes: list[dict[str, Any]] = []
    for idx, (c4, c3) in enumerate(pairs):
        b0 = idx * 7.0
        for p in CHORD_UPPER[c4]:
            notes.append(_nt(b0 + 0.0, 3.85, p, 56))
        dur3 = 2.95 if (outro and idx == len(pairs) - 1) else 2.85
        for p in CHORD_UPPER[c3]:
            notes.append(_nt(b0 + 4.0, dur3, p, 52))
    return notes


def make_harmonica_rainbow_4_3(pairs: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Warm sunbeam harmonica chords (v1.0.1 zero-hiss) lifting the C-major Rainbow Chorus!"""
    notes: list[dict[str, Any]] = []
    for idx, (c4, c3) in enumerate(pairs):
        b0 = idx * 7.0
        v4 = CHORD_UPPER[c4]
        v3 = CHORD_UPPER[c3]
        notes.append(_nt(b0 + 0.0, 2.5, v4[1], 56))
        notes.append(_nt(b0 + 0.0, 2.5, v4[2], 54))
        notes.append(_nt(b0 + 4.0, 1.8, v3[1], 52))
        notes.append(_nt(b0 + 4.0, 1.8, v3[2], 54))
    return notes


def make_ocarina_intro_3p() -> list[dict[str, Any]]:
    """Gentle 3-pair (6-bar, 21b) A-minor ocarina theme introducing the little rain cloud."""
    # Pairs: (Am|Am), (Dm|Am), (F|E7)
    seq = [
        # Pair 0 (0..7): Am | Am
        (0.0, 1.0, 76, 70), (1.0, 0.5, 74, 64), (1.5, 0.5, 72, 64), (2.0, 1.0, 76, 72), (3.0, 0.75, 72, 64),
        (4.0, 1.0, 69, 68), (5.0, 1.25, 72, 66),
        # Pair 1 (7..14): Dm | Am
        (7.0, 1.0, 74, 72), (8.0, 0.5, 77, 74), (8.5, 0.5, 76, 68), (9.0, 1.0, 74, 70), (10.0, 0.75, 72, 66),
        (11.0, 1.0, 76, 72), (12.0, 1.25, 69, 66),
        # Pair 2 (14..21): F | E7
        (14.0, 1.0, 77, 74), (15.0, 0.5, 76, 68), (15.5, 0.5, 74, 66), (16.0, 1.5, 72, 70),
        (18.0, 1.0, 71, 70), (19.0, 1.25, 76, 70),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_ocarina_breath_echoes(mode: str) -> list[dict[str, Any]]:
    """Tiny 2-3 note ocarina smiles STRICTLY inside the 3/4 breath pockets (b5.5..6.8 of each 7b pair)."""
    if mode == "v1":
        # Pairs 0..3 (Am|Em, Dm|Am, F|C, Dm|E7)
        seq = [
            (5.75, 0.5, 76, 56), (6.25, 0.5, 79, 58),        # after "ropisee" (Em)
            (19.75, 0.5, 76, 58), (20.25, 0.5, 79, 60),      # after "voikukan" (C)
            (26.75, 0.5, 76, 60), (27.25, 0.5, 79, 62),      # bright lift into Rainbow Chorus!
        ]
    elif mode == "chorus":
        # Pairs 0..3 (C|G, Am|F, Dm|G, C|C)
        seq = [
            (5.75, 0.5, 79, 62), (6.25, 0.5, 83, 64),        # after "pilkistää" (G)
            (12.75, 0.5, 77, 60), (13.25, 0.5, 81, 62),      # after "kimmeltää" (F)
            (26.75, 0.5, 79, 60), (27.25, 0.5, 84, 64),      # radiant high C6 after "metsämaan"!
        ]
    else:  # v2
        seq = [
            (12.75, 0.5, 76, 58), (13.25, 0.5, 72, 56),      # after "kimaltaa" (Am)
            (19.75, 0.5, 76, 60), (20.25, 0.5, 79, 62),      # after "lentoon taas" (C)
            (26.75, 0.5, 79, 62), (27.25, 0.5, 83, 64),      # sunny launch into Final Chorus!
        ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_ocarina_interlude_3p() -> list[dict[str, Any]]:
    """Joyful 3-pair (6-bar, 21b) C-major rainbow dance in 4/4 + 3/4!"""
    # Pairs: (F|C), (G|Am), (Dm|E7)
    seq = [
        # Pair 0 (0..7): F | C
        (0.0, 0.5, 77, 74), (0.5, 0.5, 79, 74), (1.0, 1.0, 81, 78), (2.0, 0.5, 79, 74), (2.5, 0.5, 77, 72), (3.0, 0.75, 76, 72),
        (4.0, 1.0, 79, 78), (5.0, 0.5, 76, 70), (5.5, 1.0, 72, 72),
        # Pair 1 (7..14): G | Am
        (7.0, 0.5, 74, 74), (7.5, 0.5, 76, 74), (8.0, 1.0, 79, 78), (9.0, 0.5, 81, 78), (9.5, 0.5, 79, 74), (10.0, 0.75, 76, 72),
        (11.0, 1.0, 81, 78), (12.0, 0.5, 79, 72), (12.5, 1.0, 76, 72),
        # Pair 2 (14..21): Dm | E7 (gentle dreamy return to last shower drops)
        (14.0, 1.0, 77, 76), (15.0, 0.5, 76, 70), (15.5, 0.5, 74, 70), (16.0, 1.5, 77, 74),
        (18.0, 1.0, 76, 74), (19.0, 1.5, 71, 68),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_ocarina_outro_3p() -> list[dict[str, Any]]:
    """Warm smiling 3-pair (6-bar, 21b) sunny forest farewell settling on C5."""
    # Pairs: (F|C), (G|C), (F|Cadd9)
    seq = [
        (0.0, 1.0, 77, 72), (1.0, 0.5, 79, 70), (1.5, 0.5, 81, 74), (2.0, 1.5, 79, 72),
        (4.0, 1.0, 76, 70), (5.0, 1.25, 72, 66),
        (7.0, 1.0, 74, 70), (8.0, 0.5, 76, 68), (8.5, 0.5, 79, 72), (9.0, 1.5, 76, 70),
        (11.0, 1.0, 72, 68), (12.0, 1.25, 76, 66),
        (14.0, 1.0, 77, 70), (15.0, 1.0, 76, 68), (16.0, 1.5, 74, 66),
        (18.0, 2.8, 72, 68),  # warm home C5!
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_brushes_4_3(n_pairs: int, *, chorus: bool = False) -> list[dict[str, Any]]:
    """Crystal-clear acoustic 4/4 (Eppi step) + 3/4 (Leppi waltz sway) brush kit groove!"""
    notes: list[dict[str, Any]] = []
    for idx in range(n_pairs):
        b0 = idx * 7.0
        kv = 58 if chorus else 48
        bv = 52 if chorus else 42
        xv = 44 if chorus else 36
        hv = 34 if chorus else 26

        # 4/4 bar (0..4): Eppi's 4 steady steps (1=Kick, 2=Cross-stick, 3=Kick, 4=Brush)
        notes.append(_nt(b0 + 0.0, 0.35, 36, kv))
        notes.append(_nt(b0 + 0.5, 0.25, 42, hv - 4))
        notes.append(_nt(b0 + 1.0, 0.25, 37, xv))
        notes.append(_nt(b0 + 1.5, 0.25, 42, hv))
        notes.append(_nt(b0 + 2.0, 0.35, 36, kv - 6))
        notes.append(_nt(b0 + 2.5, 0.25, 42, hv - 4))
        notes.append(_nt(b0 + 3.0, 0.65, 40, bv))
        notes.append(_nt(b0 + 3.5, 0.25, 42, hv))

        # 3/4 bar (4..7): Leppi's 3-beat waltz sway (1=Kick, 2=Brush, 3=light Hat/Brush)
        notes.append(_nt(b0 + 4.0, 0.35, 36, kv - 2))
        notes.append(_nt(b0 + 5.0, 0.65, 40, bv))
        notes.append(_nt(b0 + 5.0, 0.25, 44, hv))
        notes.append(_nt(b0 + 6.0, 0.55, 40, bv - 10))
        notes.append(_nt(b0 + 6.5, 0.25, 42, hv - 4))
    return notes


def make_triangle_rainbow(n_pairs: int, *, outro: bool = False) -> list[dict[str, Any]]:
    """Delicate silver sunbeam triangle chimes ONLY on Rainbow Chorus & Outro!"""
    notes: list[dict[str, Any]] = []
    for idx in range(n_pairs):
        b0 = idx * 7.0
        if outro and idx == n_pairs - 1:
            notes.append(_nt(b0 + 4.0, 2.5, 84, 54))
            continue
        notes.append(_nt(b0 + 0.0, 1.2, 84, 52 if not outro else 44))
        if idx % 2 == 1:
            notes.append(_nt(b0 + 4.0, 1.0, 88, 44))
    return notes


def validate_all() -> None:
    bpb = beats_per_bar(PHRASE_TS)
    spb = 60.0 / BPM
    all_p: list[int] = []
    print(f"=== Validating Pikku sadekuuro ({KEY} -> C major, 4/4+3/4, BPM={BPM}, eighth={0.5*spb*1000:.0f}ms) ===")
    ok = True
    for sp in VOCAL_SPECS:
        notes = attach_syllables(sp)
        rep = align_lyrics_to_notes(sp["lyrics"], notes)
        cl = analyze_vocal_clarity(
            notes,
            syllable_count=len(rep.pairs),
            bpm=BPM,
            length_bars=1.0,
            beats_per_bar=bpb,
            timbre_ref_path=str(SINGER_REF),
            voice_name="Sadekuuro Kertoja (Matala Baritoni)",
            params={"expression_mode": "humanize", "humanize": 0.30, "guidance_scale": 2.2},
        )
        pitches = [n["pitch"] for n in notes]
        all_p.extend(pitches)
        last_end = max(float(n["start_beat"]) + float(n["dur_beats"]) for n in notes)
        breath_b = 7.0 - last_end
        breath_ms = breath_b * spb * 1000.0
        mark = "OK" if cl.status == "crisp" and len(rep.pairs) == len(notes) and not getattr(rep, "overflow_syllables", 0) else "WARN"
        if mark != "OK":
            ok = False
        print(
            f"  [{mark}] {sp['name']:40s} | {len(notes):2d} syl | "
            f"{midi_to_note_name(min(pitches))}-{midi_to_note_name(max(pitches))} | "
            f"min={cl.min_note_ms:.0f}ms | breath={breath_b:.2f}b ({breath_ms:.0f}ms) | {cl.status}"
        )
        for iss in cl.issues:
            print(f"        ! {iss.severity}: {iss.message}")
    print(
        f"Overall pitch range: {midi_to_note_name(min(all_p))}({min(all_p)}) – "
        f"{midi_to_note_name(max(all_p))}({max(all_p)}) ({max(all_p) - min(all_p)} semitones)"
    )
    if not ok:
        raise SystemExit(1)


def _normalize_lufs_gentle(audio: np.ndarray, sr: int, target_lufs: float = -14.0) -> np.ndarray:
    """Gentle child-friendly mastering to target LUFS with C1 soft-ceiling <= -1.6 dBFS."""
    arr = np.asarray(audio, dtype=np.float64)
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=1)
    rms = float(np.sqrt(np.mean(arr ** 2)))
    if rms < 1e-9:
        return arr.astype(np.float32)
    # Approximate LUFS gain, then measure true peak safely
    cur_db = 20.0 * np.log10(rms)
    gain = 10.0 ** ((target_lufs - 2.6 - cur_db) / 20.0)
    out = arr * gain
    # Smooth C1 tanh soft limiter at -1.6 dBFS (0.831)
    ceil = 0.83
    knee = 0.72
    mag = np.abs(out)
    over = mag > knee
    if np.any(over):
        span = ceil - knee
        out[over] = np.sign(out[over]) * (knee + span * np.tanh((mag[over] - knee) / span))
    return out.astype(np.float32)


def _export_mp3(wav_path: Path, mp3_path: Path, title: str, album: str) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(wav_path),
            "-codec:a", "libmp3lame", "-b:a", "320k",
            "-metadata", f"title={title}",
            "-metadata", f"album={album}",
            "-metadata", "artist=Henri & Super Studio -orkesteri",
            str(mp3_path),
        ],
        check=True,
    )


def build_song(*, fresh: bool = False) -> None:
    from engine.svs_engine import FinnishSVSEngine
    from engine.wasm_synth_engine import WasmSynthEngine

    validate_all()
    if fresh and PROJ_DIR.exists():
        shutil.rmtree(PROJ_DIR)
    PROJ_DIR.mkdir(parents=True, exist_ok=True)
    assets_dir = PROJ_DIR / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    dst_ref = assets_dir / SINGER_REF.name
    if not dst_ref.exists():
        shutil.copy2(SINGER_REF, dst_ref)

    app = StudioApp(PROJ_DIR)
    app.runner.register_engine(FinnishSVSEngine())
    app.runner.register_engine(WasmSynthEngine())
    g = app.graph

    # Project metadata tags
    g.update_node("bpm", {"value": Decimal(str(int(BPM))), "unit": "BPM"}, name="Tempo (BPM)", label="Tempo (BPM)")
    g.update_node("key", {"value": KEY, "language": "en", "role": "key"}, name="Song Key", label="Song Key")

    def _set_tag_text(tag: str, name: str, val: str, role: str) -> None:
        n = g.get_tag_node(tag)
        if n is not None:
            g.update_node(n.id, {"value": val, "language": "fi", "role": role}, name=name, label=name)
        else:
            nn = g.create_node("text", {"value": val, "language": "fi", "role": role}, name=name, label=name)
            g.bind_tag(tag, nn.id)

    _set_tag_text("project.title", "Song Title", "Pikku sadekuuro ja sateenkaari", "project_title")
    _set_tag_text("project.album", "Published Album", ALBUM_TITLE, "project_album")
    _set_tag_text(
        "project.notes",
        "Song Notes",
        "Vaihtelevarytminen 4/4 + 3/4 lastenlaulu (A-molli -> C-duuri, 88 BPM): Epin 4/4-askel ja Lepin 3/4-keinu sadepisaroista sateenkaareen!",
        "project_notes",
    )

    def _find_or_create(kind: str, name: str, payload: dict[str, Any]) -> Any:
        for n in g.nodes(kind=kind):
            if (n.name or "").strip() == name:
                g.update_node(n.id, payload, name=name, label=name)
                return g.get(n.id)
        return g.create_node(kind, payload, name=name, label=name)

    # ── 1. Voices ────────────────────────────────────────────────────────────
    v_vocal = _find_or_create("voice", "Sadekuuro Kertoja (Matala Baritoni)", {
        "name": "Sadekuuro Kertoja (Matala Baritoni)",
        "role": "vocal",
        "caption": "Warm gentle low Finnish bass-baritone storybook guide singer",
        "engine_id": "finnish_svs",
        "model_ref": "finnish_svs_v3",
        "reference_audio_path": f"assets/{SINGER_REF.name}",
        "default_params": {
            "expression_mode": "humanize",
            "humanize": 0.30,
            "vibrato_depth_cents": 10.0,
            "portamento_sec": 0.025,
            "steps": 24,
            "guidance_scale": 2.2,
            "vocal_effort": 0.62,
            "vocal_breathiness": 0.14,
        },
    })

    def mk_wasm(name: str, role: str, cid: str, preset: str, knobs: dict[str, float]) -> str:
        return _find_or_create("voice", name, {
            "name": name,
            "role": "instrument",
            "caption": f"{name} ({role})",
            "engine_id": "wasm_synth",
            "model_ref": cid,
            "default_params": {"cartridge_id": cid, "preset": preset, "knobs": knobs},
        }).id

    v_rain   = mk_wasm("Sadepisarat", "perc", "gestate_waterdrop_v1", "rain_on_pond",
                       {"bloop": 0.62, "size": 0.20, "splash": 0.44, "ripples": 0.34, "cave": 0.26})
    v_rhodes = mk_wasm("Pilvi-Rhodes", "keys", "gestate_epiano_v1", "velvet_ballad",
                       {"tine_amt": 0.26, "warmth": 0.46, "tremolo": 0.16, "reverb_mix": 0.38})
    v_oca    = mk_wasm("Sateenkaari-Okariina", "lead", "gestate_ocarina_v1", "clay_alto",
                       {"tone": 0.46, "breath": 0.26, "vibrato": 0.34, "scoop": 0.22, "space": 0.38})
    v_harp   = mk_wasm("Aurinko-Huuliharppu", "keys", "gestate_harmonica_v1", "campfire_tremolo",
                       {"cup": 0.52, "breath": 0.24, "vibrato": 0.28, "tremolo": 0.44, "grit": 0.04, "space": 0.36})
    v_pad    = mk_wasm("Sateenkaaripatja", "pads", "gestate_stereopad_v1", "velvet_choir",
                       {"brightness": 0.36, "detune_amt": 0.48, "spread_amt": 0.72, "reverb_mix": 0.48})
    v_bass   = mk_wasm("Pehmeä Eufonium-Basso", "bass", "gestate_tuba_v1", "mellow_euphonium",
                       {"brassiness": 0.22, "bell_warmth": 0.86, "room_mix": 0.18})
    v_drums  = mk_wasm("Sadeharjarummut", "drums", "gestate_living_drums_v1", "noir_brushes_wood",
                       {"morph": 0.10, "snare_buzz": 0.10, "kit_tune": 0.54, "tightness": 0.60, "room_tape": 0.20})
    v_tri    = mk_wasm("Sateenkaaritriangeli", "perc", "gestate_triangle_v1", "tiny_sparkle",
                       {"tri_size": 0.20, "shimmer": 0.68, "ring_knob": 0.54, "beater": 0.50})

    # ── 2. Vocal Phrases & SVS v3 Guide Rendering ────────────────────────────
    def ren(pid: str, vid: str, seed: int, sec: str) -> str:
        res = app.command_render({"phrase_id": pid, "voice_id": vid, "seed": seed, "section_name": sec})
        return str(res["node"]["id"])

    print("=== 1. Rendering 12 Finnish SVS v3 guide vocal lines (4/4 + 3/4) ===")
    vocal_reals: dict[str, str] = {}
    for sp in VOCAL_SPECS:
        notes = attach_syllables(sp)
        pn = _find_or_create("phrase", sp["name"], {
            "name": sp["name"],
            "length_bars": "1",
            "time_sig": PHRASE_TS,
            "notes": notes,
            "lyrics_text": sp["lyrics"],
            "language": "fi",
        })
        rid = ren(pn.id, v_vocal.id, sp["seed"], sp["section"])
        vocal_reals[sp["section"]] = rid
        print(f"  Rendered {sp['name']} -> {rid}")

    # ── 3. Instrument Phrases & WASM Rendering ───────────────────────────────
    def mk_ph(name: str, bars_7_4: int, notes: list[dict[str, Any]]) -> str:
        return _find_or_create("phrase", name, {
            "name": name,
            "length_bars": str(bars_7_4),
            "time_sig": PHRASE_TS,
            "notes": notes,
            "lyrics_text": "",
            "language": "",
        }).id

    print("=== 2. Rendering Rain-to-Rainbow 4/4 + 3/4 WASM ensemble ===")
    r_rain_in  = ren(mk_ph("Sadepisarat · Intro", 3, make_raindrops_4_3(PROG_INTRO, density="intro")), v_rain, 301, "rain_in")
    r_rain_v1  = ren(mk_ph("Sadepisarat · Säkeistö 1", 4, make_raindrops_4_3(PROG_V1, density="shower")), v_rain, 302, "rain_v1")
    r_rain_ch  = ren(mk_ph("Kastepisarat · Sateenkaari", 4, make_raindrops_4_3(PROG_CH, density="dew")), v_rain, 303, "rain_ch")
    r_rain_v2  = ren(mk_ph("Sadepisarat · Säkeistö 2", 4, make_raindrops_4_3(PROG_V2, density="fading")), v_rain, 304, "rain_v2")
    r_rain_out = ren(mk_ph("Kastepisarat · Outro", 3, make_raindrops_4_3(PROG_OUTRO, density="dew")), v_rain, 305, "rain_out")

    r_rho_in   = ren(mk_ph("Pilvi-Rhodes · Intro", 3, make_rhodes_4_3(PROG_INTRO)), v_rhodes, 311, "rho_in")
    r_rho_v1   = ren(mk_ph("Pilvi-Rhodes · Säkeistö 1", 4, make_rhodes_4_3(PROG_V1)), v_rhodes, 312, "rho_v1")
    r_rho_ch   = ren(mk_ph("Pilvi-Rhodes · Kertosäe", 4, make_rhodes_4_3(PROG_CH)), v_rhodes, 313, "rho_ch")
    r_rho_int  = ren(mk_ph("Pilvi-Rhodes · Välisoitto", 3, make_rhodes_4_3(PROG_INT)), v_rhodes, 314, "rho_int")
    r_rho_v2   = ren(mk_ph("Pilvi-Rhodes · Säkeistö 2", 4, make_rhodes_4_3(PROG_V2)), v_rhodes, 315, "rho_v2")
    r_rho_out  = ren(mk_ph("Pilvi-Rhodes · Outro", 3, make_rhodes_4_3(PROG_OUTRO, warm_outro=True)), v_rhodes, 316, "rho_out")

    r_bas_v1   = ren(mk_ph("Basso · Säkeistö 1", 4, make_bass_4_3(PROG_V1)), v_bass, 321, "bas_v1")
    r_bas_ch   = ren(mk_ph("Basso · Kertosäe", 4, make_bass_4_3(PROG_CH)), v_bass, 322, "bas_ch")
    r_bas_int  = ren(mk_ph("Basso · Välisoitto", 3, make_bass_4_3(PROG_INT)), v_bass, 323, "bas_int")
    r_bas_v2   = ren(mk_ph("Basso · Säkeistö 2", 4, make_bass_4_3(PROG_V2)), v_bass, 324, "bas_v2")
    r_bas_out  = ren(mk_ph("Basso · Outro", 3, make_bass_4_3(PROG_OUTRO, outro=True)), v_bass, 325, "bas_out")

    r_oca_in   = ren(mk_ph("Okariina · Intro", 3, make_ocarina_intro_3p()), v_oca, 331, "oca_in")
    r_oca_v1   = ren(mk_ph("Okariina · Säkeistö 1 Vastaukset", 4, make_ocarina_breath_echoes("v1")), v_oca, 332, "oca_v1")
    r_oca_ch   = ren(mk_ph("Okariina · Kertosäe Vastaukset", 4, make_ocarina_breath_echoes("chorus")), v_oca, 333, "oca_ch")
    r_oca_int  = ren(mk_ph("Okariina · Sateenkaari-tanssi", 3, make_ocarina_interlude_3p()), v_oca, 334, "oca_int")
    r_oca_v2   = ren(mk_ph("Okariina · Säkeistö 2 Vastaukset", 4, make_ocarina_breath_echoes("v2")), v_oca, 335, "oca_v2")
    r_oca_out  = ren(mk_ph("Okariina · Outro", 3, make_ocarina_outro_3p()), v_oca, 336, "oca_out")

    r_hrp_ch   = ren(mk_ph("Huuliharppu · Kertosäe", 4, make_harmonica_rainbow_4_3(PROG_CH)), v_harp, 341, "hrp_ch")
    r_hrp_int  = ren(mk_ph("Huuliharppu · Välisoitto", 3, make_harmonica_rainbow_4_3(PROG_INT)), v_harp, 342, "hrp_int")

    r_pad_ch   = ren(mk_ph("Sateenkaaripatja · Kertosäe", 4, make_rainbow_pad_4_3(PROG_CH)), v_pad, 351, "pad_ch")
    r_pad_int  = ren(mk_ph("Sateenkaaripatja · Välisoitto", 3, make_rainbow_pad_4_3(PROG_INT)), v_pad, 352, "pad_int")
    r_pad_out  = ren(mk_ph("Sateenkaaripatja · Outro", 3, make_rainbow_pad_4_3(PROG_OUTRO, outro=True)), v_pad, 353, "pad_out")

    r_drm_v    = ren(mk_ph("Harjarummut · Säkeistö (4/4+3/4)", 4, make_brushes_4_3(4, chorus=False)), v_drums, 361, "drm_v")
    r_drm_ch   = ren(mk_ph("Harjarummut · Kertosäe (4/4+3/4)", 4, make_brushes_4_3(4, chorus=True)), v_drums, 362, "drm_ch")
    r_drm_int  = ren(mk_ph("Harjarummut · Välisoitto (4/4+3/4)", 3, make_brushes_4_3(3, chorus=True)), v_drums, 363, "drm_int")

    r_tri_ch   = ren(mk_ph("Triangeli · Sateenkaari", 4, make_triangle_rainbow(4)), v_tri, 371, "tri_ch")
    r_tri_out  = ren(mk_ph("Triangeli · Outro", 3, make_triangle_rainbow(3, outro=True)), v_tri, 372, "tri_out")

    # ── 4. Mixer Setup ───────────────────────────────────────────────────────
    fx_vocal = _find_or_create("fx_chain", "Vocal FX", {
        "preset": "finnish_vocal", "modules": list(FX_ROLE_PRESETS["finnish_vocal"]),
    }).id
    fx_acc = _find_or_create("fx_chain", "Acoustic Clean FX", {
        "preset": "acoustic_clean",
        "modules": [
            {"type": "hpf", "freq_hz": 140, "enabled": True},
            {"type": "eq3", "low_db": -1.5, "mid_db": 0.0, "high_db": 0.5, "enabled": True},
        ],
    }).id
    fx_bass = _find_or_create("fx_chain", "Bass Warm FX", {
        "preset": "bass_warm",
        "modules": [
            {"type": "hpf", "freq_hz": 36, "enabled": True},
            {"type": "eq3", "low_db": 1.0, "mid_db": 1.5, "high_db": -1.5, "enabled": True},
            {"type": "comp", "threshold_db": -18.0, "ratio": 3.0, "attack_ms": 14.0, "release_ms": 160.0, "enabled": True},
        ],
    }).id
    fx_room = _find_or_create("fx_chain", "Rain Room FX", {
        "preset": "studio_room_send", "modules": list(FX_ROLE_PRESETS["studio_room_send"]),
    }).id
    fx_master = _find_or_create("fx_chain", "Rain Master FX", {
        "preset": "master", "modules": list(FX_ROLE_PRESETS["master"]),
    }).id

    ch_room = _find_or_create("mix_channel", "Studio Room", {
        "name": "Studio Room", "channel_key": "room",
        "gain_db": Decimal("-2.5"), "pan": Decimal("0"),
        "mute": False, "solo": False, "fx": [], "sends": [], "placements": [],
        "fx_chain_node_id": fx_room,
    })

    ch_specs: list[tuple[str, str, float, float, str | None, float | None]] = [
        ("vocal",   "Sadekuuro Laulu",    2.8,   0.0,  fx_vocal, -14.0),
        ("ocarina", "Okariina",          -6.5,  -0.25, fx_acc,   -12.0),
        ("rain",    "Sadepisarat",       -9.0,   0.32, fx_acc,   -11.0),
        ("rhodes",  "Pilvi-Rhodes",      -8.5,  -0.18, fx_acc,   -15.0),
        ("harp",    "Huuliharppu",       -9.0,   0.26, fx_acc,   -13.0),
        ("pad",     "Sateenkaaripatja", -13.0,   0.0,  fx_acc,   -14.0),
        ("bass",    "Eufonium-Basso",    -2.0,   0.0,  fx_bass,  None),
        ("drums",   "Sadeharjarummut",   -5.0,   0.05, None,     -18.0),
        ("tri",     "Triangeli",        -11.0,  -0.32, None,     -10.0),
    ]
    cids: list[str] = []
    vocal_ch_id = ""
    for ckey, cname, gdb, panv, fxc, sdb in ch_specs:
        gain_n = g.create_node("decimal", {"value": Decimal(str(gdb)), "unit": "dB"}, name="")
        pan_n = g.create_node("decimal", {"value": Decimal(str(panv)), "unit": "pan"}, name="")
        sends = []
        if sdb is not None:
            sl = g.create_node("decimal", {"value": Decimal(str(sdb)), "unit": "dB"}, name="")
            sends.append({"send_id": f"s_rm_{ckey}", "target_channel_id": ch_room.id, "pre_fader": False, "level_node_id": sl.id})
        pl: dict[str, Any] = {
            "name": cname, "channel_key": ckey,
            "gain_db": Decimal("0"), "pan": Decimal("0"),
            "mute": False, "solo": False, "fx": [], "sends": sends, "placements": [],
            "gain_node_id": gain_n.id, "pan_node_id": pan_n.id,
        }
        if fxc:
            pl["fx_chain_node_id"] = fxc
        ex = next((n for n in g.nodes(kind="mix_channel") if (n.payload or {}).get("channel_key") == ckey), None)
        if ex is not None:
            g.update_node(ex.id, pl, name=cname, label=f"Mix: {cname}")
            chn = g.get(ex.id)
        else:
            chn = g.create_node("mix_channel", pl, name=cname, label=f"Mix: {cname}")
        cids.append(chn.id)
        if ckey == "vocal":
            vocal_ch_id = chn.id
    cids.append(ch_room.id)

    mb = g.get("mix_master")
    mb_pl = mb.payload_copy()
    mb_pl["channel_ids"] = cids
    mb_pl["target_lufs"] = Decimal("-14")
    mb_pl["fx_chain_node_id"] = fx_master
    g.update_node("mix_master", mb_pl, name=mb.name, label=mb.label)

    # ── 5. 50-Bar Alternating 4/4 + 3/4 Track Arrangement (175 beats = ~2:02) ─
    # Bar 1=4/4, Bar 2=3/4, Bar 3=4/4, Bar 4=3/4 ... Bar 50=3/4!
    meter_changes = [
        {"bar": b, "time_sig": "3/4" if b % 2 == 0 else "4/4"}
        for b in range(2, 51)
    ]

    clips: list[dict[str, Any]] = []
    cid_i = 0

    def add_clip(rid: str, ch: str, sb: float, gain_db: float = 0.0, fi: float = 0.01, fo: float = 0.06) -> None:
        nonlocal cid_i
        cid_i += 1
        clips.append({
            "clip_id": f"clip_ps_{cid_i:03d}",
            "source_node_id": rid,
            "realization_id": rid,
            "lane_id": f"lane_{ch}",
            "channel": ch,
            "start_beat": Decimal(str(sb)),
            "gain_db": Decimal(str(gain_db)),
            "trim_start_sec": Decimal("0"),
            "fade_in_sec": Decimal(str(fi)),
            "fade_out_sec": Decimal(str(fo)),
        })

    # 1. Intro (B1–B6, b0..21): Raindrops + Rhodes + Ocarina (A minor)
    add_clip(r_rain_in, "rain", 0.0)
    add_clip(r_rho_in,  "rhodes", 0.0)
    add_clip(r_oca_in,  "ocarina", 0.0)

    # 2. Säkeistö 1 (B7–B14, b21..49): A minor shower + dandelion shelter
    for i, sec in enumerate(["v1_0", "v1_1", "v1_2", "v1_3"]):
        add_clip(vocal_reals[sec], "vocal", 21.0 + i * 7.0, fo=0.05)
    add_clip(r_rain_v1, "rain", 21.0)
    add_clip(r_rho_v1,  "rhodes", 21.0)
    add_clip(r_bas_v1,  "bass", 21.0)
    add_clip(r_drm_v,   "drums", 21.0)
    add_clip(r_oca_v1,  "ocarina", 21.0, gain_db=-1.0)

    # 3. Kertosäe 1 (B15–B22, b49..77): C MAJOR RAINBOW BLOOM!
    for i, sec in enumerate(["ch_0", "ch_1", "ch_2", "ch_3"]):
        add_clip(vocal_reals[sec], "vocal", 49.0 + i * 7.0, fo=0.05)
    add_clip(r_rain_ch, "rain", 49.0)
    add_clip(r_rho_ch,  "rhodes", 49.0)
    add_clip(r_bas_ch,  "bass", 49.0)
    add_clip(r_drm_ch,  "drums", 49.0)
    add_clip(r_hrp_ch,  "harp", 49.0)
    add_clip(r_pad_ch,  "pad", 49.0, fi=0.25, fo=0.30)
    add_clip(r_tri_ch,  "tri", 49.0)
    add_clip(r_oca_ch,  "ocarina", 49.0, gain_db=-1.0)

    # 4. Välisoitto (B23–B28, b77..98): Rainbow 4/4 + 3/4 Fox & Ladybug Dance!
    add_clip(r_rho_int, "rhodes", 77.0)
    add_clip(r_bas_int, "bass", 77.0)
    add_clip(r_drm_int, "drums", 77.0)
    add_clip(r_oca_int, "ocarina", 77.0, gain_db=0.6)
    add_clip(r_hrp_int, "harp", 77.0)
    add_clip(r_pad_int, "pad", 77.0, fi=0.15, fo=0.25)

    # 5. Säkeistö 2 (B29–B36, b98..126): Shower fades, birch leaves sparkle, wings dry!
    for i, sec in enumerate(["v2_0", "v2_1", "v2_2", "v2_3"]):
        add_clip(vocal_reals[sec], "vocal", 98.0 + i * 7.0, fo=0.05)
    add_clip(r_rain_v2, "rain", 98.0)
    add_clip(r_rho_v2,  "rhodes", 98.0)
    add_clip(r_bas_v2,  "bass", 98.0)
    add_clip(r_drm_v,   "drums", 98.0)
    add_clip(r_oca_v2,  "ocarina", 98.0, gain_db=-1.0)

    # 6. Kertosäe 2 (B37–B44, b126..154): Full radiant C major rainbow!
    for i, sec in enumerate(["ch_0", "ch_1", "ch_2", "ch_3"]):
        add_clip(vocal_reals[sec], "vocal", 126.0 + i * 7.0, fo=0.05)
    add_clip(r_rain_ch, "rain", 126.0)
    add_clip(r_rho_ch,  "rhodes", 126.0)
    add_clip(r_bas_ch,  "bass", 126.0)
    add_clip(r_drm_ch,  "drums", 126.0)
    add_clip(r_hrp_ch,  "harp", 126.0)
    add_clip(r_pad_ch,  "pad", 126.0, fi=0.25, fo=0.30)
    add_clip(r_tri_ch,  "tri", 126.0)
    add_clip(r_oca_ch,  "ocarina", 126.0, gain_db=-1.0)

    # 7. Outro (B45–B50, b154..175): Sunny forest calm, drums drop out, gentle ritardando!
    add_clip(r_rain_out, "rain", 154.0, fo=0.6)
    add_clip(r_rho_out,  "rhodes", 154.0, fo=0.8)
    add_clip(r_bas_out,  "bass", 154.0, gain_db=-1.5, fo=0.8)
    add_clip(r_oca_out,  "ocarina", 154.0, fo=0.8)
    add_clip(r_pad_out,  "pad", 154.0, fi=0.15, fo=1.0)
    add_clip(r_tri_out,  "tri", 154.0)

    c_rit = _find_or_create("curve", "Outro Rainbow Ritardando", {
        "points": [
            {"beat": Decimal("0"), "value": Decimal("88")},
            {"beat": Decimal("3"), "value": Decimal("84")},
            {"beat": Decimal("6"), "value": Decimal("78")},
            {"beat": Decimal("9"), "value": Decimal("72")},
        ],
        "length_beats": Decimal("9"),
        "min_val": Decimal("60"),
        "max_val": Decimal("120"),
        "unit": "BPM",
    })

    lanes = [
        {"lane_id": "lane_vocal", "label": "Sadekuuro Laulu (Guide)", "default_channel": "vocal", "default_voice_id": v_vocal.id},
        {"lane_id": "lane_vocal_henri", "label": "Sadekuuro Laulu (Henri)", "default_channel": "vocal"},
        {"lane_id": "lane_ocarina", "label": "Sateenkaari-Okariina", "default_channel": "ocarina", "default_voice_id": v_oca},
        {"lane_id": "lane_rain", "label": "Sadepisarat", "default_channel": "rain", "default_voice_id": v_rain},
        {"lane_id": "lane_rhodes", "label": "Pilvi-Rhodes", "default_channel": "rhodes", "default_voice_id": v_rhodes},
        {"lane_id": "lane_harp", "label": "Aurinko-Huuliharppu", "default_channel": "harp", "default_voice_id": v_harp},
        {"lane_id": "lane_pad", "label": "Sateenkaaripatja", "default_channel": "pad", "default_voice_id": v_pad},
        {"lane_id": "lane_bass", "label": "Pehmeä Eufonium-Basso", "default_channel": "bass", "default_voice_id": v_bass},
        {"lane_id": "lane_drums", "label": "Sadeharjarummut", "default_channel": "drums", "default_voice_id": v_drums},
        {"lane_id": "lane_tri", "label": "Sateenkaaritriangeli", "default_channel": "tri", "default_voice_id": v_tri},
        {"lane_id": "lane_auto", "label": "Automation", "default_channel": "master"},
    ]

    markers = [
        {"beat": Decimal("0"),   "label": "Intro · Ensimmäiset pisarat (Am)"},
        {"beat": Decimal("21"),  "label": "Säkeistö 1 · Voikukanlehti (Am)"},
        {"beat": Decimal("49"),  "label": "Kertosäe 1 · Sateenkaari! (C)"},
        {"beat": Decimal("77"),  "label": "Välisoitto · Sateenkaari-tanssi"},
        {"beat": Decimal("98"),  "label": "Säkeistö 2 · Kuuro hiipuu (Am→G7)"},
        {"beat": Decimal("126"), "label": "Kertosäe 2 · Sateenkaari! (C)"},
        {"beat": Decimal("154"), "label": "Outro · Aurinkoinen metsä (C)"},
    ]

    track_payload = {
        "name": "Pikku sadekuuro — Main Arrangement",
        "length_bars": 50,
        "time_sig": "4/4",
        "meter_changes": meter_changes,
        "lanes": lanes,
        "clips": clips,
        "markers": markers,
        "automations": [
            {
                "auto_id": "auto_ps_rit",
                "curve_node_id": c_rit.id,
                "channel": "master",
                "param": "bpm",
                "start_beat": Decimal("166"),
                "duration_beats": Decimal("9"),
            }
        ],
    }
    if g.get("track_song") is not None:
        g.update_node("track_song", track_payload, name="Pikku sadekuuro — Main Arrangement")
    else:
        g.create_node("track", track_payload, name="Pikku sadekuuro — Main Arrangement", node_id="track_song")
        g.bind_tag("project.track", "track_song")

    app._save()

    # ── 6. Bounce Guide Song & Karaoke Preview WAV + 320k MP3 ────────────────
    print("=== 3. Bouncing Full Song & Karaoke WAV + 320k MP3 ===")
    wav_full = PROJ_DIR / "pikku_sadekuuro.wav"
    mp3_full = PROJ_DIR / "pikku_sadekuuro.mp3"
    export_project_outputs(PROJ_DIR, g, app.runner, mode="wav", track_id="track_song", mixer_id="mix_master", out_path=wav_full)
    full_audio, sr = read_audio_file(wav_full)
    full_master = _normalize_lufs_gentle(full_audio, sr, target_lufs=-14.0)
    write_audio_file(wav_full, full_master, sr)
    _export_mp3(wav_full, mp3_full, "Pikku sadekuuro ja sateenkaari", ALBUM_TITLE)
    print(f"  Full Song : {mp3_full} ({len(full_master)/sr:.1f}s)")

    vch_pl = g.get(vocal_ch_id).payload_copy()
    vch_pl["mute"] = True
    g.update_node(vocal_ch_id, vch_pl)
    wav_kar = PROJ_DIR / "pikku_sadekuuro_karaoke.wav"
    mp3_kar = PROJ_DIR / "pikku_sadekuuro_karaoke.mp3"
    export_project_outputs(PROJ_DIR, g, app.runner, mode="wav", track_id="track_song", mixer_id="mix_master", out_path=wav_kar)
    kar_audio, sr = read_audio_file(wav_kar)
    kar_master = _normalize_lufs_gentle(kar_audio, sr, target_lufs=-14.5)
    write_audio_file(wav_kar, kar_master, sr)
    _export_mp3(wav_kar, mp3_kar, "Pikku sadekuuro ja sateenkaari (Karaoke)", ALBUM_TITLE)
    print(f"  Karaoke   : {mp3_kar} ({len(kar_master)/sr:.1f}s)")

    vch_pl["mute"] = False
    g.update_node(vocal_ch_id, vch_pl)
    # Prune unused starter realizations/phrases so Stale == 0
    used_r = {c.get("realization_id") for c in clips} | {c.get("source_node_id") for c in clips}
    for rn in list(g.nodes(kind="realization")):
        if rn.id not in used_r:
            g.delete_node(rn.id)
    app._save()
    print("=== DONE! ===")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate-only", action="store_true")
    ap.add_argument("--fresh", action="store_true")
    args = ap.parse_args()
    if args.validate_only:
        validate_all()
    else:
        build_song(fresh=args.fresh)


if __name__ == "__main__":
    main()
