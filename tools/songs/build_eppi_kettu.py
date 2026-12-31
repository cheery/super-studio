#!/usr/bin/env python3
"""Build *Eppi Kettu* — warm Finnish forest-storybook children's song (`D major`, `94 BPM`, `4/4`).

Composed for a friend's child and their plush fox toy (*Eppi Kettu*), with a low Finnish
bass-baritone vocal (`finnish_svs_v3` + `fi_bass_folk.flac`) tuned strictly to Henri's
natural effortless singing range (`A2 – A3`, MIDI 45–57, 1 exact octave) so both Henri
(in chest voice) and a 4–8-year-old child (one octave higher, `A3 – A4`) can sing along!

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/songs/build_eppi_kettu.py
"""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import ProvenanceGraph
from core.vocal_clarity import analyze_vocal_clarity
from engine.audio_io import read_audio_file, write_audio_file
from engine.finnish import align_lyrics_to_notes
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.project_io import export_project_outputs
from engine.svs_engine import FinnishSVSEngine
from engine.wasm_synth_engine import WasmSynthEngine
from ui.server import StudioApp

PROJ_DIR = Path.home() / "super-studio-projects" / "eppi_kettu"
BPM = 94.0
KEY = "D major"
SINGER_REF = REPO_ROOT / "models" / "voices" / "fi_bass_folk.flac"

# ── Exact Lyrics & 1:1 Aligned Melody (Strictly A2=45 .. A3=57, 1 Octave!) ──

VERSE_A_LYRICS = "Eppi kettu metsätarinoiden maa seikkailussa sun sydämesi valon saa"
VERSE_A_NOTES: list[dict[str, Any]] = [
    # Line 1 (11 syl): Ep-pi ket-tu met-sä-ta-ri-noi-den maa  [D | G]
    {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 50, "velocity": 94},   # Ep- (D3)
    {"start_beat": 0.5, "dur_beats": 0.5, "pitch": 54, "velocity": 92},   # -pi (F#3)
    {"start_beat": 1.0, "dur_beats": 0.5, "pitch": 57, "velocity": 98},   # ket- (A3)
    {"start_beat": 1.5, "dur_beats": 0.5, "pitch": 54, "velocity": 92},   # -tu (F#3)
    {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 50, "velocity": 92},   # met- (D3)
    {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 52, "velocity": 90},   # -sä- (E3)
    {"start_beat": 3.0, "dur_beats": 0.5, "pitch": 54, "velocity": 92},   # -ta- (F#3)
    {"start_beat": 3.5, "dur_beats": 0.5, "pitch": 55, "velocity": 94},   # -ri- (G3)
    {"start_beat": 4.0, "dur_beats": 0.5, "pitch": 54, "velocity": 94},   # -noi- (F#3)
    {"start_beat": 4.5, "dur_beats": 0.5, "pitch": 52, "velocity": 90},   # -den (E3)
    {"start_beat": 5.0, "dur_beats": 1.5, "pitch": 50, "velocity": 92},   # maa (D3)
    # Breath rest 6.5..8.0 (ocarina fox-peek!)
    # Line 2 (12 syl): seik-kai-lus-sa sun sy-dä-me-si va-lon saa  [Bm7 | A7]
    {"start_beat": 8.0, "dur_beats": 0.5, "pitch": 50, "velocity": 92},   # seik- (D3)
    {"start_beat": 8.5, "dur_beats": 0.5, "pitch": 52, "velocity": 90},   # -kai- (E3)
    {"start_beat": 9.0, "dur_beats": 0.5, "pitch": 54, "velocity": 94},   # -lus- (F#3)
    {"start_beat": 9.5, "dur_beats": 0.5, "pitch": 50, "velocity": 88},   # -sa (D3)
    {"start_beat": 10.0, "dur_beats": 1.0, "pitch": 47, "velocity": 90},  # sun (B2)
    {"start_beat": 11.0, "dur_beats": 0.5, "pitch": 50, "velocity": 92},  # sy- (D3)
    {"start_beat": 11.5, "dur_beats": 0.5, "pitch": 52, "velocity": 90},  # -dä- (E3)
    {"start_beat": 12.0, "dur_beats": 0.5, "pitch": 54, "velocity": 94},  # -me- (F#3)
    {"start_beat": 12.5, "dur_beats": 0.5, "pitch": 55, "velocity": 92},  # -si (G3)
    {"start_beat": 13.0, "dur_beats": 0.5, "pitch": 54, "velocity": 94},  # va- (F#3)
    {"start_beat": 13.5, "dur_beats": 0.5, "pitch": 52, "velocity": 90},  # -lon (E3)
    {"start_beat": 14.0, "dur_beats": 1.5, "pitch": 52, "velocity": 92},  # saa (E3 -> open on A7)
]

VERSE_B_LYRICS = "juokse hyppele tuuli sua vie metsä on koti siellä sielusi on tie"
VERSE_B_NOTES: list[dict[str, Any]] = [
    # Line 3 (10 syl): juok-se hyp-pe-le tuu-li su-a vie  [G | D]
    {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 55, "velocity": 95},   # juok- (G3)
    {"start_beat": 0.5, "dur_beats": 0.5, "pitch": 54, "velocity": 90},   # -se (F#3)
    {"start_beat": 1.0, "dur_beats": 0.5, "pitch": 55, "velocity": 96},   # hyp- (G3)
    {"start_beat": 1.5, "dur_beats": 0.5, "pitch": 57, "velocity": 98},   # -pe- (A3)
    {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 55, "velocity": 92},   # -le (G3)
    # playful hop breath 2.5..3.0
    {"start_beat": 3.0, "dur_beats": 0.5, "pitch": 54, "velocity": 92},   # tuu- (F#3)
    {"start_beat": 3.5, "dur_beats": 0.5, "pitch": 52, "velocity": 90},   # -li (E3)
    {"start_beat": 4.0, "dur_beats": 0.5, "pitch": 50, "velocity": 92},   # su- (D3)
    {"start_beat": 4.5, "dur_beats": 0.5, "pitch": 52, "velocity": 92},   # -a (E3)
    {"start_beat": 5.0, "dur_beats": 1.5, "pitch": 54, "velocity": 95},   # vie (F#3)
    # Breath rest 6.5..8.0 (ocarina + marimba reply!)
    # Line 4 (12 syl): met-sä on ko-ti siel-lä sie-lu-si on tie  [Em7 | A7 -> D]
    {"start_beat": 8.0, "dur_beats": 0.5, "pitch": 52, "velocity": 92},   # met- (E3)
    {"start_beat": 8.5, "dur_beats": 0.5, "pitch": 54, "velocity": 92},   # -sä (F#3)
    {"start_beat": 9.0, "dur_beats": 0.5, "pitch": 55, "velocity": 94},   # on (G3)
    {"start_beat": 9.5, "dur_beats": 0.5, "pitch": 54, "velocity": 92},   # ko- (F#3)
    {"start_beat": 10.0, "dur_beats": 0.5, "pitch": 52, "velocity": 90},  # -ti (E3)
    # cozy comma breath 10.5..11.0
    {"start_beat": 11.0, "dur_beats": 0.5, "pitch": 52, "velocity": 92},  # siel- (E3)
    {"start_beat": 11.5, "dur_beats": 0.5, "pitch": 50, "velocity": 90},  # -lä (D3)
    {"start_beat": 12.0, "dur_beats": 0.5, "pitch": 49, "velocity": 90},  # sie- (C#3)
    {"start_beat": 12.5, "dur_beats": 0.5, "pitch": 47, "velocity": 88},  # -lu- (B2)
    {"start_beat": 13.0, "dur_beats": 0.5, "pitch": 45, "velocity": 90},  # -si (A2 — warm low anchor!)
    {"start_beat": 13.5, "dur_beats": 0.5, "pitch": 49, "velocity": 92},  # on (C#3)
    {"start_beat": 14.0, "dur_beats": 1.5, "pitch": 50, "velocity": 95},  # tie (D3 — warm home!)
]

CHORUS_A_LYRICS = "hei Eppi katso taivaanrantaa siellä kiitoksesi kukoistaa"
CHORUS_A_NOTES: list[dict[str, Any]] = [
    # Line 5 (9 syl): hei Ep-pi kat-so tai-vaan-ran-taa  [G | A]
    {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 50, "velocity": 94},   # hei (D3)
    {"start_beat": 0.5, "dur_beats": 0.5, "pitch": 55, "velocity": 98},   # Ep- (G3)
    {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 57, "velocity": 100},  # -pi (A3 — sunny smile!)
    {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 55, "velocity": 94},   # kat- (G3)
    {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 54, "velocity": 92},   # -so (F#3)
    {"start_beat": 3.0, "dur_beats": 0.5, "pitch": 55, "velocity": 94},   # tai- (G3)
    {"start_beat": 3.5, "dur_beats": 0.5, "pitch": 57, "velocity": 96},   # -vaan- (A3)
    {"start_beat": 4.0, "dur_beats": 1.0, "pitch": 54, "velocity": 94},   # -ran- (F#3)
    {"start_beat": 5.0, "dur_beats": 1.5, "pitch": 52, "velocity": 94},   # -taa (E3)
    # Breath rest 6.5..8.0 (glockenspiel shimmer!)
    # Line 6 (9 syl): siel-lä kii-tok-se-si ku-kois-taa  [D | Bm7]
    {"start_beat": 8.0, "dur_beats": 0.5, "pitch": 54, "velocity": 94},   # siel- (F#3)
    {"start_beat": 8.5, "dur_beats": 0.5, "pitch": 55, "velocity": 94},   # -lä (G3)
    {"start_beat": 9.0, "dur_beats": 0.5, "pitch": 57, "velocity": 98},   # kii- (A3)
    {"start_beat": 9.5, "dur_beats": 0.5, "pitch": 55, "velocity": 92},   # -tok- (G3)
    {"start_beat": 10.0, "dur_beats": 0.5, "pitch": 54, "velocity": 92},  # -se- (F#3)
    {"start_beat": 10.5, "dur_beats": 0.5, "pitch": 52, "velocity": 90},  # -si (E3)
    {"start_beat": 11.0, "dur_beats": 0.5, "pitch": 50, "velocity": 92},  # ku- (D3)
    {"start_beat": 11.5, "dur_beats": 0.5, "pitch": 52, "velocity": 92},  # -kois- (E3)
    {"start_beat": 12.0, "dur_beats": 2.0, "pitch": 54, "velocity": 96},  # -taa (F#3 — glowing hold!)
]

CHORUS_B1_LYRICS = "maailma on koti äitis ja isäs maa"
CHORUS_B1_NOTES: list[dict[str, Any]] = [
    # Line 7 (6 syl): maa-il-ma on ko-ti  [G | D/F#]
    {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 55, "velocity": 95},   # maa- (G3)
    {"start_beat": 1.0, "dur_beats": 0.5, "pitch": 54, "velocity": 92},   # -il- (F#3)
    {"start_beat": 1.5, "dur_beats": 0.5, "pitch": 52, "velocity": 90},   # -ma (E3)
    {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 50, "velocity": 92},   # on (D3)
    {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 52, "velocity": 92},   # ko- (E3)
    {"start_beat": 3.0, "dur_beats": 2.0, "pitch": 54, "velocity": 94},   # -ti (F#3)
    # Warm tender breath 5.0..8.0
    # Line 8 (6 syl): äi-tis ja i-säs maa  [Em7 | A7]
    {"start_beat": 8.0, "dur_beats": 1.0, "pitch": 52, "velocity": 94},   # äi- (E3)
    {"start_beat": 9.0, "dur_beats": 0.5, "pitch": 54, "velocity": 92},   # -tis (F#3)
    {"start_beat": 9.5, "dur_beats": 0.5, "pitch": 55, "velocity": 92},   # ja (G3)
    {"start_beat": 10.0, "dur_beats": 0.5, "pitch": 54, "velocity": 92},  # i- (F#3)
    {"start_beat": 10.5, "dur_beats": 0.5, "pitch": 52, "velocity": 90},  # -säs (E3)
    {"start_beat": 11.0, "dur_beats": 2.5, "pitch": 52, "velocity": 94},  # maa (E3 — warm open hold!)
]

CHORUS_B2_LYRICS = "siellä kaikki vapaana elää saa"
CHORUS_B2_NOTES: list[dict[str, Any]] = [
    # Line 9 (10 syl): siel-lä kaik-ki va-paa-na e-lää saa  [G | A7 | D | D]
    {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 55, "velocity": 95},   # siel- (G3)
    {"start_beat": 0.5, "dur_beats": 0.5, "pitch": 55, "velocity": 92},   # -lä (G3)
    {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 57, "velocity": 100},  # kaik- (A3)
    {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 55, "velocity": 94},   # -ki (G3)
    {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 54, "velocity": 92},   # va- (F#3)
    {"start_beat": 3.0, "dur_beats": 1.0, "pitch": 54, "velocity": 96},   # -paa- (F#3)
    {"start_beat": 4.0, "dur_beats": 1.0, "pitch": 52, "velocity": 92},   # -na (E3)
    {"start_beat": 5.0, "dur_beats": 1.0, "pitch": 52, "velocity": 92},   # e- (E3)
    {"start_beat": 6.0, "dur_beats": 1.5, "pitch": 49, "velocity": 92},   # -lää (C#3)
    {"start_beat": 8.0, "dur_beats": 3.0, "pitch": 50, "velocity": 98},   # saa (D3 — warm sunlit home!)
]

# ── Chord Voicings (D Major, Warm Storybook Voicings Above/Around Vocal) ────

CHORDS: dict[str, list[int]] = {
    "D":     [62, 66, 69],          # D4 F#4 A4
    "Dadd9": [62, 64, 66, 69],      # D4 E4 F#4 A4
    "D/F#":  [62, 66, 69],          # D4 F#4 A4 (bass plays F#2)
    "G":     [62, 67, 71],          # D4 G4 B4
    "Gmaj7": [62, 66, 67, 71],      # D4 F#4 G4 B4
    "Bm7":   [62, 66, 69, 71],      # D4 F#4 A4 B4
    "Em7":   [62, 64, 67, 71],      # D4 E4 G4 B4
    "A":     [61, 64, 69],          # C#4 E4 A4
    "A7":    [61, 64, 67, 69],      # C#4 E4 G4 A4
}

BASS_ROOT: dict[str, int] = {
    "D": 38, "Dadd9": 38, "D/F#": 42, "G": 43, "Gmaj7": 43,
    "Bm7": 35, "Em7": 40, "A": 45, "A7": 45,
}
BASS_FIFTH: dict[str, int] = {
    "D": 45, "Dadd9": 45, "D/F#": 45, "G": 38, "Gmaj7": 38,
    "Bm7": 42, "Em7": 47, "A": 40, "A7": 40,
}


def make_marimba_pattern(prog: list[str], *, gentle: bool = False) -> list[dict[str, Any]]:
    """Warm playful wooden rosewood marimba ostinato (off-beat forest skip)."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * 4.0
        voic = CHORDS[ch]
        n0, n1, n2 = voic[0], voic[1], voic[2]
        if gentle:
            pat = [(0.0, n0, 62), (1.0, n1, 56), (2.0, n2, 60), (3.0, n1, 54)]
        else:
            pat = [
                (0.0, n0, 74), (0.5, n1, 60),
                (1.0, n2, 70), (1.5, n1, 56),
                (2.0, n0, 72), (2.5, n2, 62),
                (3.0, n1, 68), (3.5, n2, 58),
            ]
        for off, p, v in pat:
            notes.append({"start_beat": b0 + off, "dur_beats": 0.45, "pitch": p, "velocity": v})
    return notes


def make_epiano_chords(prog: list[str], *, velvet: bool = True) -> list[dict[str, Any]]:
    """Soft, uncluttered Rhodes chord cushions sitting gently above the bass-baritone vocal."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * 4.0
        voic = CHORDS[ch]
        vel = 56 if velvet else 64
        for p in voic:
            notes.append({"start_beat": b0, "dur_beats": 3.75, "pitch": p, "velocity": vel})
    return notes


def make_acoustic_pluck(prog: list[str]) -> list[dict[str, Any]]:
    """Cozy campfire acoustic folk guitar/harp pluck pattern."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * 4.0
        voic = CHORDS[ch]
        lo = voic[0] - 12
        pat = [
            (0.0, lo, 66, 0.9),
            (1.0, voic[1], 58, 0.8),
            (1.5, voic[2], 54, 0.7),
            (2.0, voic[0], 62, 0.9),
            (3.0, voic[2], 58, 0.8),
            (3.5, voic[1], 52, 0.6),
        ]
        for off, p, v, d in pat:
            notes.append({"start_beat": b0 + off, "dur_beats": d, "pitch": p, "velocity": v})
    return notes


def make_bass_line(prog: list[str], *, bouncy: bool = True) -> list[dict[str, Any]]:
    """Warm mellow euphonium/upright bass walking root-fifth bounce (D2–B2)."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * 4.0
        r = BASS_ROOT[ch]
        f = BASS_FIFTH[ch]
        if bouncy:
            notes.append({"start_beat": b0 + 0.0, "dur_beats": 1.6, "pitch": r, "velocity": 82})
            notes.append({"start_beat": b0 + 2.0, "dur_beats": 1.4, "pitch": f, "velocity": 72})
            notes.append({"start_beat": b0 + 3.5, "dur_beats": 0.45, "pitch": r, "velocity": 64})
        else:
            notes.append({"start_beat": b0 + 0.0, "dur_beats": 3.5, "pitch": r, "velocity": 76})
    return notes


def make_brush_drums(bars: int, *, chorus: bool = False) -> list[dict[str, Any]]:
    """Gentle noir-brush & woodblock storybook groove (zero harsh cymbals)."""
    notes: list[dict[str, Any]] = []
    # GM drum pitches: 36 soft kick, 37 rim/woodstick, 38 brush snare, 42 closed brush hat
    for bar in range(bars):
        b0 = bar * 4.0
        notes.append({"start_beat": b0 + 0.0, "dur_beats": 0.4, "pitch": 36, "velocity": 68 if chorus else 58})
        notes.append({"start_beat": b0 + 1.0, "dur_beats": 0.3, "pitch": 37 if not chorus else 38, "velocity": 56 if chorus else 48})
        notes.append({"start_beat": b0 + 2.0, "dur_beats": 0.4, "pitch": 36, "velocity": 54 if chorus else 46})
        notes.append({"start_beat": b0 + 3.0, "dur_beats": 0.3, "pitch": 38, "velocity": 62 if chorus else 50})
        for step in range(8):
            vel = 42 if step % 2 == 0 else 28
            if chorus:
                vel += 8
            notes.append({"start_beat": b0 + step * 0.5, "dur_beats": 0.25, "pitch": 42, "velocity": vel})
    return notes


def make_glock_sparkle(prog: list[str]) -> list[dict[str, Any]]:
    """Magical storybook glockenspiel bell sparkles for the chorus."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * 4.0
        voic = CHORDS[ch]
        top = voic[-1] + 12
        mid = voic[1] + 12
        notes.append({"start_beat": b0 + 0.0, "dur_beats": 0.9, "pitch": top, "velocity": 66})
        notes.append({"start_beat": b0 + 2.0, "dur_beats": 0.9, "pitch": mid, "velocity": 56})
        if bar % 2 == 1:
            notes.append({"start_beat": b0 + 3.0, "dur_beats": 0.8, "pitch": top, "velocity": 58})
    return notes


def make_warm_pad(prog: list[str]) -> list[dict[str, Any]]:
    """Very quiet, huggable sunlit horizon pad underneath the chorus."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * 4.0
        for p in CHORDS[ch]:
            notes.append({"start_beat": b0, "dur_beats": 3.9, "pitch": p, "velocity": 52})
    return notes


# Playful Ocarina & Fiddle storybook motifs (answering Eppi Kettu!)
OCARINA_INTRO_4B: list[dict[str, Any]] = [
    {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 74, "velocity": 76},   # D5
    {"start_beat": 0.5, "dur_beats": 0.5, "pitch": 78, "velocity": 78},   # F#5
    {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 81, "velocity": 82},   # A5
    {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 78, "velocity": 74},   # F#5
    {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 76, "velocity": 72},   # E5
    {"start_beat": 3.0, "dur_beats": 1.0, "pitch": 74, "velocity": 74},   # D5
    {"start_beat": 4.0, "dur_beats": 0.5, "pitch": 79, "velocity": 78},   # G5
    {"start_beat": 4.5, "dur_beats": 0.5, "pitch": 78, "velocity": 74},   # F#5
    {"start_beat": 5.0, "dur_beats": 1.0, "pitch": 76, "velocity": 74},   # E5
    {"start_beat": 6.0, "dur_beats": 1.5, "pitch": 74, "velocity": 76},   # D5
    {"start_beat": 8.0, "dur_beats": 0.5, "pitch": 71, "velocity": 72},   # B4
    {"start_beat": 8.5, "dur_beats": 0.5, "pitch": 74, "velocity": 74},   # D5
    {"start_beat": 9.0, "dur_beats": 1.0, "pitch": 78, "velocity": 78},   # F#5
    {"start_beat": 10.0, "dur_beats": 1.0, "pitch": 76, "velocity": 74},  # E5
    {"start_beat": 12.0, "dur_beats": 0.5, "pitch": 73, "velocity": 72},  # C#5
    {"start_beat": 12.5, "dur_beats": 0.5, "pitch": 76, "velocity": 74},  # E5
    {"start_beat": 13.0, "dur_beats": 2.0, "pitch": 74, "velocity": 76},  # D5
]

# Short smiling ocarina answers strictly in the breath rests of the verse!
OCARINA_VERSE_PEEKS_8B: list[dict[str, Any]] = [
    # Peek 1 in Verse A breath (b6.5..8.0)
    {"start_beat": 6.5, "dur_beats": 0.5, "pitch": 81, "velocity": 68},   # A5
    {"start_beat": 7.0, "dur_beats": 0.5, "pitch": 83, "velocity": 70},   # B5
    {"start_beat": 7.5, "dur_beats": 0.5, "pitch": 81, "velocity": 64},   # A5
    # Peek 2 in Verse B breath (b22.5..24.0)
    {"start_beat": 22.5, "dur_beats": 0.5, "pitch": 78, "velocity": 68},  # F#5
    {"start_beat": 23.0, "dur_beats": 0.5, "pitch": 81, "velocity": 72},  # A5
    {"start_beat": 23.5, "dur_beats": 0.5, "pitch": 78, "velocity": 64},  # F#5
]

# Smiling ocarina tag at end of Chorus (Bars 11–12 of chorus = b40..48)
OCARINA_CHORUS_TAG_12B: list[dict[str, Any]] = [
    # Tiny sparkle peek at b6.5..8.0
    {"start_beat": 6.5, "dur_beats": 0.5, "pitch": 79, "velocity": 64},
    {"start_beat": 7.0, "dur_beats": 0.8, "pitch": 81, "velocity": 68},
    # Joyful 2-bar tail after "elää saa" (b42..48)
    {"start_beat": 42.0, "dur_beats": 0.5, "pitch": 74, "velocity": 74},
    {"start_beat": 42.5, "dur_beats": 0.5, "pitch": 78, "velocity": 76},
    {"start_beat": 43.0, "dur_beats": 0.5, "pitch": 81, "velocity": 80},
    {"start_beat": 43.5, "dur_beats": 0.5, "pitch": 83, "velocity": 78},
    {"start_beat": 44.0, "dur_beats": 1.0, "pitch": 81, "velocity": 78},
    {"start_beat": 45.0, "dur_beats": 0.5, "pitch": 78, "velocity": 74},
    {"start_beat": 45.5, "dur_beats": 0.5, "pitch": 76, "velocity": 72},
    {"start_beat": 46.0, "dur_beats": 1.5, "pitch": 74, "velocity": 74},
]

# Playful 6-bar dance break ("Eppi hyppii metsässä!")
OCARINA_DANCE_6B: list[dict[str, Any]] = [
    # Bars 1–2 (D | G): fox hops!
    {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 74, "velocity": 80},
    {"start_beat": 0.5, "dur_beats": 0.5, "pitch": 78, "velocity": 82},
    {"start_beat": 1.0, "dur_beats": 0.5, "pitch": 81, "velocity": 86},
    {"start_beat": 1.5, "dur_beats": 0.5, "pitch": 78, "velocity": 80},
    {"start_beat": 2.0, "dur_beats": 1.0, "pitch": 83, "velocity": 84},
    {"start_beat": 3.0, "dur_beats": 0.5, "pitch": 81, "velocity": 80},
    {"start_beat": 3.5, "dur_beats": 0.5, "pitch": 78, "velocity": 76},
    {"start_beat": 4.0, "dur_beats": 1.0, "pitch": 79, "velocity": 82},
    {"start_beat": 5.0, "dur_beats": 0.5, "pitch": 78, "velocity": 78},
    {"start_beat": 5.5, "dur_beats": 0.5, "pitch": 76, "velocity": 76},
    {"start_beat": 6.0, "dur_beats": 1.5, "pitch": 74, "velocity": 80},
    # Bars 5–6 (G | A7): joyous lift back to Verse 2!
    {"start_beat": 16.0, "dur_beats": 0.5, "pitch": 79, "velocity": 82},
    {"start_beat": 16.5, "dur_beats": 0.5, "pitch": 81, "velocity": 84},
    {"start_beat": 17.0, "dur_beats": 1.0, "pitch": 83, "velocity": 86},
    {"start_beat": 18.0, "dur_beats": 0.5, "pitch": 81, "velocity": 82},
    {"start_beat": 18.5, "dur_beats": 0.5, "pitch": 79, "velocity": 80},
    {"start_beat": 19.0, "dur_beats": 1.0, "pitch": 78, "velocity": 80},
    {"start_beat": 20.0, "dur_beats": 1.0, "pitch": 76, "velocity": 80},
    {"start_beat": 21.0, "dur_beats": 1.0, "pitch": 73, "velocity": 76},
    {"start_beat": 22.0, "dur_beats": 1.5, "pitch": 76, "velocity": 78},
]

VIOLIN_DANCE_REPLY_6B: list[dict[str, Any]] = [
    # Bars 3–4 (Bm7 | A7): warm fiddle replies to Ocarina!
    {"start_beat": 8.0, "dur_beats": 0.5, "pitch": 71, "velocity": 76},
    {"start_beat": 8.5, "dur_beats": 0.5, "pitch": 74, "velocity": 78},
    {"start_beat": 9.0, "dur_beats": 1.0, "pitch": 78, "velocity": 82},
    {"start_beat": 10.0, "dur_beats": 0.5, "pitch": 76, "velocity": 76},
    {"start_beat": 10.5, "dur_beats": 0.5, "pitch": 74, "velocity": 74},
    {"start_beat": 11.0, "dur_beats": 1.0, "pitch": 71, "velocity": 76},
    {"start_beat": 12.0, "dur_beats": 0.5, "pitch": 73, "velocity": 76},
    {"start_beat": 12.5, "dur_beats": 0.5, "pitch": 76, "velocity": 80},
    {"start_beat": 13.0, "dur_beats": 1.5, "pitch": 81, "velocity": 82},
    {"start_beat": 14.5, "dur_beats": 1.0, "pitch": 79, "velocity": 76},
    # Bars 5–6 warm 3rd harmony under Ocarina
    {"start_beat": 16.0, "dur_beats": 2.0, "pitch": 71, "velocity": 68},
    {"start_beat": 18.0, "dur_beats": 2.0, "pitch": 74, "velocity": 70},
    {"start_beat": 20.0, "dur_beats": 2.0, "pitch": 73, "velocity": 70},
    {"start_beat": 22.0, "dur_beats": 1.5, "pitch": 69, "velocity": 68},
]

VIOLIN_VERSE2_HALO_8B: list[dict[str, Any]] = [
    # Tender long-bow woodland halo (high register, never competing with low baritone!)
    {"start_beat": 0.0, "dur_beats": 3.8, "pitch": 78, "velocity": 56},
    {"start_beat": 4.0, "dur_beats": 3.8, "pitch": 79, "velocity": 56},
    {"start_beat": 8.0, "dur_beats": 3.8, "pitch": 78, "velocity": 54},
    {"start_beat": 12.0, "dur_beats": 3.8, "pitch": 76, "velocity": 56},
    {"start_beat": 16.0, "dur_beats": 3.8, "pitch": 79, "velocity": 58},
    {"start_beat": 20.0, "dur_beats": 3.8, "pitch": 78, "velocity": 56},
    {"start_beat": 24.0, "dur_beats": 3.8, "pitch": 76, "velocity": 56},
    {"start_beat": 28.0, "dur_beats": 3.8, "pitch": 74, "velocity": 58},
]

OCARINA_OUTRO_4B: list[dict[str, Any]] = [
    # Tender lullaby wave goodbye: D | Gmaj7 | D | Dadd9
    {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 74, "velocity": 70},
    {"start_beat": 0.5, "dur_beats": 0.5, "pitch": 78, "velocity": 72},
    {"start_beat": 1.0, "dur_beats": 1.5, "pitch": 81, "velocity": 74},
    {"start_beat": 2.5, "dur_beats": 1.0, "pitch": 78, "velocity": 68},
    {"start_beat": 4.0, "dur_beats": 1.5, "pitch": 79, "velocity": 70},
    {"start_beat": 5.5, "dur_beats": 1.0, "pitch": 78, "velocity": 66},
    {"start_beat": 6.5, "dur_beats": 1.5, "pitch": 76, "velocity": 66},
    {"start_beat": 8.0, "dur_beats": 1.5, "pitch": 74, "velocity": 68},
    {"start_beat": 9.5, "dur_beats": 1.0, "pitch": 76, "velocity": 64},
    {"start_beat": 10.5, "dur_beats": 1.5, "pitch": 78, "velocity": 66},
    {"start_beat": 12.0, "dur_beats": 3.5, "pitch": 74, "velocity": 64},
]

TRIANGLE_ACCENTS_CHORUS_12B: list[dict[str, Any]] = [
    {"start_beat": 0.0, "dur_beats": 1.5, "pitch": 81, "velocity": 66},
    {"start_beat": 16.0, "dur_beats": 1.5, "pitch": 81, "velocity": 60},
    {"start_beat": 32.0, "dur_beats": 1.5, "pitch": 81, "velocity": 64},
    {"start_beat": 40.0, "dur_beats": 2.0, "pitch": 86, "velocity": 68},
]

TRIANGLE_OUTRO_4B: list[dict[str, Any]] = [
    {"start_beat": 12.0, "dur_beats": 3.5, "pitch": 86, "velocity": 58},
]


def _verify_all_vocals() -> None:
    """Fail-closed pre-flight check: 1:1 syllable alignment, vocal range A2..A3, and green SVS clarity."""
    all_pitches: list[int] = []
    for name, lyrics, notes, bars in (
        ("Verse A", VERSE_A_LYRICS, VERSE_A_NOTES, 4),
        ("Verse B", VERSE_B_LYRICS, VERSE_B_NOTES, 4),
        ("Chorus A", CHORUS_A_LYRICS, CHORUS_A_NOTES, 4),
        ("Chorus B1", CHORUS_B1_LYRICS, CHORUS_B1_NOTES, 4),
        ("Chorus B2", CHORUS_B2_LYRICS, CHORUS_B2_NOTES, 3),
    ):
        rep = align_lyrics_to_notes(lyrics, notes)
        assert rep.overflow_syllables == (), f"{name}: syllable overflow {rep.overflow_syllables}"
        assert rep.syllable_count == len(notes), f"{name}: {rep.syllable_count} syl != {len(notes)} notes"
        cl = analyze_vocal_clarity(
            notes,
            syllable_count=rep.syllable_count,
            bpm=BPM,
            length_bars=bars,
            timbre_ref_path=str(SINGER_REF),
        )
        print(f"  [SVS guard] {name:<10}: {cl.status:<6} | {cl.summary}")
        assert cl.status == "crisp", f"{name} clarity not crisp: {cl}"
        all_pitches.extend(int(n["pitch"]) for n in notes)
    assert min(all_pitches) == 45 and max(all_pitches) == 57, (
        f"Expected exact A2..A3 (45..57) vocal range, got {min(all_pitches)}..{max(all_pitches)}"
    )
    print("  [Range OK ] Exact vocal range verified: A2 (MIDI 45) .. A3 (MIDI 57) — 1 pure octave!")


def _normalize_lufs_gentle(audio: np.ndarray, sr: int, target_lufs: float = -14.0) -> np.ndarray:
    """Gentle ear-friendly loudness leveling + C1 soft limiter for children's listening."""
    x = audio.astype(np.float64, copy=True)
    # Measure RMS over active audio (> -45 dBFS)
    mono = x.mean(axis=1) if x.ndim > 1 else x
    active = mono[np.abs(mono) > 0.006]
    rms = float(np.sqrt(np.mean(active ** 2))) if len(active) else 0.05
    cur_db = 20.0 * np.log10(max(rms, 1e-9))
    # Approximate integrated LUFS offset (~ -0.6 dB from stereo RMS for warm acoustic mixes)
    gain_db = np.clip((target_lufs - (cur_db - 0.6)), -6.0, 9.0)
    x *= float(10.0 ** (gain_db / 20.0))
    # Smooth C1 soft-clip ceiling at -1.2 dBFS (0.87)
    ceil = 0.87
    knee = 0.72
    mag = np.abs(x)
    over = mag > knee
    if np.any(over):
        excess = (mag[over] - knee) / (ceil - knee)
        shaped = knee + (ceil - knee) * np.tanh(excess)
        x[over] = np.sign(x[over]) * shaped
    return x.astype(np.float32)


def _export_mp3(wav_path: Path, mp3_path: Path, title: str, album: str) -> None:
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(wav_path),
        "-codec:a", "libmp3lame", "-b:a", "320k",
        "-metadata", f"title={title}",
        "-metadata", "artist=Kaikukone (Henri)",
        "-metadata", f"album={album}",
        "-metadata", "date=2026",
        str(mp3_path),
    ]
    subprocess.run(cmd, check=True)


def build_song(*, fresh: bool = False) -> None:
    print("=== 1. Verifying Finnish lyrics, 1:1 syllable alignment & A2..A3 range ===")
    _verify_all_vocals()

    if fresh and PROJ_DIR.exists():
        shutil.rmtree(PROJ_DIR)
    PROJ_DIR.mkdir(parents=True, exist_ok=True)

    ctrl = StudioApp(PROJ_DIR)
    # Register real Finnish SVS v3 + WASM Synth engines directly on the controller's runner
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
    ctrl.command_set_project_text("project.title", "Eppi Kettu", role="project_title", default_name="Song Title")
    ctrl.command_set_project_text(
        "project.notes",
        (
            "Lastenlaulu ystävän lapsen Eppi Kettu -pehmolelulle (D-duuri, 94 BPM, 4/4).\n"
            "Ääniala: A2 – A3 (MIDI 45–57, tasan 1 oktaavi, keskus D3–F#3 — täsmälleen Henrin "
            "luonnollinen matala baritoniääni; lapsi voi laulaa mukana oktaavia korkeammalta A3–A4!).\n\n"
            "Sanat:\n"
            "Eppi kettu, metsätarinoiden maa,\n"
            "seikkailussa sun sydämesi valon saa.\n"
            "Juokse, hyppele, tuuli sua vie,\n"
            "metsä on koti, siellä sielusi on tie.\n\n"
            "Hei Eppi, katso taivaanrantaa,\n"
            "siellä kiitoksesi kukoistaa.\n"
            "Maailma on koti, äitis ja isäs maa,\n"
            "siellä kaikki vapaana elää saa."
        ),
        role="project_notes",
        default_name="Song Memories & Notes",
    )

    # Copy singer reference into project assets for portability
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
        "humanize": 0.30,
        "vibrato_depth_cents": 8.0,
        "portamento_sec": 0.025,
        "steps": 24,
        "guidance_scale": 2.2,
        "vocal_effort": 0.62,
        "vocal_breathiness": 0.14,
    }
    v_vocal = _find_or_create(
        "voice",
        "Eppi Kertoja (Matala Baritoni)",
        {
            "name": "Eppi Kertoja (Matala Baritoni)",
            "role": "vocal",
            "caption": "Warm gentle low Finnish bass-baritone storybook singer",
            "engine_id": "finnish_svs",
            "model_ref": "finnish_svs_v3",
            "reference_audio_path": f"assets/{SINGER_REF.name}",
            "default_params": svs_params,
        },
    )

    def make_wasm_voice(name: str, role: str, cart_id: str, preset: str, knobs: dict[str, float]) -> str:
        n = _find_or_create(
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
        )
        return n.id

    v_marimba = make_wasm_voice(
        "Rosewood Marimba", "keys", "gestate_marimba_v1", "warm_marimba",
        {"material": 0.16, "mallet_hard": 0.32, "decay_knob": 0.52, "room_mix": 0.24},
    )
    v_glock = make_wasm_voice(
        "Storybook Glockenspiel", "keys", "gestate_marimba_v1", "crystal_glock",
        {"material": 0.90, "mallet_hard": 0.58, "decay_knob": 0.68, "room_mix": 0.36},
    )
    v_ocarina = make_wasm_voice(
        "Forest Ocarina", "lead", "gestate_ocarina_v1", "wooden_pendant",
        {"tone": 0.42, "breath": 0.28, "vibrato": 0.36, "scoop": 0.26, "space": 0.38},
    )
    v_epiano = make_wasm_voice(
        "Velvet Rhodes", "keys", "gestate_epiano_v1", "velvet_ballad",
        {"tine_amt": 0.32, "warmth": 0.78, "tremolo": 0.18, "reverb_mix": 0.22},
    )
    v_pluck = make_wasm_voice(
        "Campfire Acoustic Pluck", "guitar", "gestate_bottleneck_v1", "muted_pluck",
        {"body_wood": 0.78, "damping": 0.60, "reverb_mix": 0.20},
    )
    v_bass = make_wasm_voice(
        "Warm Euphonium Bass", "bass", "gestate_tuba_v1", "mellow_euphonium",
        {"brassiness": 0.10, "bell_warmth": 0.90, "room_mix": 0.20},
    )
    v_drums = make_wasm_voice(
        "Woodland Brush Kit", "drums", "gestate_living_drums_v1", "noir_brushes_wood",
        {"morph": 0.10, "snare_buzz": 0.08, "kit_tune": 0.50, "tightness": 0.66, "room_tape": 0.18},
    )
    v_violin = make_wasm_voice(
        "Woodland Fiddle", "strings", "gestate_violin_v1", "chamber_solo",
        {"body_warmth": 0.78, "reverb_mix": 0.30},
    )
    v_pad = make_wasm_voice(
        "Horizon Warm Pad", "pad", "gestate_stereopad_v1", "clean_analog_pad",
        {"brightness": 0.24, "detune_amt": 0.20, "spread_amt": 0.58, "reverb_mix": 0.32},
    )
    v_tri = make_wasm_voice(
        "Silver Triangle", "perc", "gestate_triangle_v1", "tiny_sparkle",
        {"tri_size": 0.24, "shimmer": 0.56, "ring_knob": 0.62, "beater": 0.38},
    )

    # ── Phrases & Realizations ──────────────────────────────────────────────
    def add_phrase(name: str, notes: list[dict[str, Any]], bars: int, lyrics: str = "") -> str:
        for n in g.nodes(kind="phrase"):
            if (n.name or "").strip() == name:
                return n.id
        pl: dict[str, Any] = {
            "name": name,
            "notes": notes,
            "length_bars": bars,
            "lyrics_text": "",
            "language": "fi",
        }
        if lyrics:
            ln = _find_or_create(
                "text",
                f"{name} Lyrics",
                {"value": lyrics, "language": "fi", "role": "lyrics"},
            )
            pl["lyrics_node_id"] = ln.id
        return g.create_node("phrase", pl, name=name).id

    def ren(pid: str, vid: str, seed: int = 42, sec: str = "") -> str:
        res = ctrl.command_render({"phrase_id": pid, "voice_id": vid, "seed": seed, "section_name": sec})
        return str(res["node"]["id"])

    print("=== 2. Rendering Finnish SVS v3 low baritone vocals (5 crisp 4-bar phrases) ===")
    p_va = add_phrase("Vocal Verse A", VERSE_A_NOTES, 4, VERSE_A_LYRICS)
    p_vb = add_phrase("Vocal Verse B", VERSE_B_NOTES, 4, VERSE_B_LYRICS)
    p_ca = add_phrase("Vocal Chorus A", CHORUS_A_NOTES, 4, CHORUS_A_LYRICS)
    p_cb1 = add_phrase("Vocal Chorus B1", CHORUS_B1_NOTES, 4, CHORUS_B1_LYRICS)
    p_cb2 = add_phrase("Vocal Chorus B2", CHORUS_B2_NOTES, 3, CHORUS_B2_LYRICS)

    r_va = ren(p_va, v_vocal.id, seed=42, sec="verse_a")
    r_vb = ren(p_vb, v_vocal.id, seed=43, sec="verse_b")
    r_ca = ren(p_ca, v_vocal.id, seed=44, sec="chorus_a")
    r_cb1 = ren(p_cb1, v_vocal.id, seed=45, sec="chorus_b1")
    r_cb2 = ren(p_cb2, v_vocal.id, seed=46, sec="chorus_b2")
    print("  All 5 vocal phrases rendered cleanly on XPU!")

    print("=== 3. Rendering acoustic storybook WASM ensemble ===")
    prog_intro = ["D", "G", "Bm7", "A7"]
    prog_verse = ["D", "G", "Bm7", "A7", "G", "D", "Em7", "A7"]
    prog_chorus = ["G", "A", "D", "Bm7", "G", "D/F#", "Em7", "A7", "G", "A7", "D", "D"]
    prog_dance = ["D", "G", "Bm7", "A7", "G", "A7"]
    prog_outro = ["D", "Gmaj7", "D", "Dadd9"]

    # Intro (4 bars)
    r_mar_in = ren(add_phrase("Marimba Intro", make_marimba_pattern(prog_intro), 4), v_marimba, 10)
    r_oca_in = ren(add_phrase("Ocarina Intro", OCARINA_INTRO_4B, 4), v_ocarina, 11)
    r_bas_in = ren(add_phrase("Bass Intro", make_bass_line(prog_intro, bouncy=False), 4), v_bass, 12)
    r_epi_in = ren(add_phrase("Rhodes Intro", make_epiano_chords(prog_intro, velvet=True), 4), v_epiano, 13)

    # Verse (8 bars)
    r_mar_v = ren(add_phrase("Marimba Verse", make_marimba_pattern(prog_verse), 8), v_marimba, 20)
    r_epi_v = ren(add_phrase("Rhodes Verse", make_epiano_chords(prog_verse, velvet=True), 8), v_epiano, 21)
    r_plk_v = ren(add_phrase("Pluck Verse", make_acoustic_pluck(prog_verse), 8), v_pluck, 22)
    r_bas_v = ren(add_phrase("Bass Verse", make_bass_line(prog_verse, bouncy=True), 8), v_bass, 23)
    r_drm_v = ren(add_phrase("Brush Drums Verse", make_brush_drums(8, chorus=False), 8), v_drums, 24)
    r_oca_v = ren(add_phrase("Ocarina Verse Peeks", OCARINA_VERSE_PEEKS_8B, 8), v_ocarina, 25)
    r_vln_v2 = ren(add_phrase("Violin Verse 2 Halo", VIOLIN_VERSE2_HALO_8B, 8), v_violin, 26)

    # Chorus (12 bars)
    r_mar_c = ren(add_phrase("Marimba Chorus", make_marimba_pattern(prog_chorus), 12), v_marimba, 30)
    r_glk_c = ren(add_phrase("Glockenspiel Chorus", make_glock_sparkle(prog_chorus), 12), v_glock, 31)
    r_epi_c = ren(add_phrase("Rhodes Chorus", make_epiano_chords(prog_chorus, velvet=False), 12), v_epiano, 32)
    r_plk_c = ren(add_phrase("Pluck Chorus", make_acoustic_pluck(prog_chorus), 12), v_pluck, 33)
    r_bas_c = ren(add_phrase("Bass Chorus", make_bass_line(prog_chorus, bouncy=True), 12), v_bass, 34)
    r_drm_c = ren(add_phrase("Brush Drums Chorus", make_brush_drums(12, chorus=True), 12), v_drums, 35)
    r_pad_c = ren(add_phrase("Pad Chorus", make_warm_pad(prog_chorus), 12), v_pad, 36)
    r_oca_c = ren(add_phrase("Ocarina Chorus Tag", OCARINA_CHORUS_TAG_12B, 12), v_ocarina, 37)
    r_tri_c = ren(add_phrase("Triangle Chorus", TRIANGLE_ACCENTS_CHORUS_12B, 12), v_tri, 38)

    # Dance break (6 bars)
    r_mar_d = ren(add_phrase("Marimba Dance", make_marimba_pattern(prog_dance), 6), v_marimba, 40)
    r_plk_d = ren(add_phrase("Pluck Dance", make_acoustic_pluck(prog_dance), 6), v_pluck, 41)
    r_bas_d = ren(add_phrase("Bass Dance", make_bass_line(prog_dance, bouncy=True), 6), v_bass, 42)
    r_drm_d = ren(add_phrase("Brush Drums Dance", make_brush_drums(6, chorus=True), 6), v_drums, 43)
    r_oca_d = ren(add_phrase("Ocarina Dance", OCARINA_DANCE_6B, 6), v_ocarina, 44)
    r_vln_d = ren(add_phrase("Fiddle Dance Reply", VIOLIN_DANCE_REPLY_6B, 6), v_violin, 45)

    # Outro (4 bars)
    r_mar_o = ren(add_phrase("Marimba Outro", make_marimba_pattern(prog_outro, gentle=True), 4), v_marimba, 50)
    r_epi_o = ren(add_phrase("Rhodes Outro", make_epiano_chords(prog_outro, velvet=True), 4), v_epiano, 51)
    r_bas_o = ren(add_phrase("Bass Outro", make_bass_line(prog_outro, bouncy=False), 4), v_bass, 52)
    r_oca_o = ren(add_phrase("Ocarina Outro", OCARINA_OUTRO_4B, 4), v_ocarina, 53)
    r_tri_o = ren(add_phrase("Triangle Outro", TRIANGLE_OUTRO_4B, 4), v_tri, 54)

    # ── Mixer & FX Chains (Warm, Vocal-Forward Storybook Balance) ───────────
    print("=== 4. Configuring Mixer, FX Chains & Track Arrangement (54 bars) ===")
    fx_vocal = _find_or_create(
        "fx_chain",
        "Vocal Warm Storybook FX",
        {
            "preset": "deep_baritone_vocal",
            "modules": [
                {"type": "hpf", "enabled": True, "freq_hz": 85},
                {"type": "eq3", "enabled": True, "low_db": 0.8, "mid_db": 1.6, "high_db": 2.2},
                {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 2.6, "attack_ms": 12.0, "release_ms": 130.0},
            ],
        },
    ).id
    fx_accompany = _find_or_create(
        "fx_chain",
        "Accompaniment Pocket FX",
        {
            "preset": "warm_piano",
            "modules": [
                {"type": "hpf", "enabled": True, "freq_hz": 120},
                {"type": "eq3", "enabled": True, "low_db": 0.0, "mid_db": -2.2, "high_db": 0.4},
            ],
        },
    ).id
    fx_bass = _find_or_create(
        "fx_chain",
        "Warm Bass FX",
        {
            "preset": "bass",
            "modules": list(FX_ROLE_PRESETS["bass"]),
        },
    ).id
    fx_room = _find_or_create(
        "fx_chain",
        "Storybook Room Send FX",
        {
            "preset": "studio_room_send",
            "modules": list(FX_ROLE_PRESETS["studio_room_send"]),
        },
    ).id
    fx_master = _find_or_create(
        "fx_chain",
        "Gentle Storybook Master FX",
        {
            "preset": "master",
            "modules": list(FX_ROLE_PRESETS["master"]),
        },
    ).id

    ch_room_n = g.create_node(
        "mix_channel",
        {
            "name": "Storybook Room",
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
        name="Storybook Room",
    )

    ch_specs: list[tuple[str, str, float, float, str | None, float | None]] = [
        ("vocal",   "Eppi Laulu",    3.8,   0.0,   fx_vocal,     -14.5),
        ("ocarina", "Okariina",     -4.4,  -0.24,  fx_accompany, -12.0),
        ("marimba", "Marimba",      -5.2,  -0.36,  fx_accompany, -16.0),
        ("glock",   "Kellopeli",   -12.5,   0.42,  fx_accompany, -11.0),
        ("epiano",  "Rhodes",       -8.5,   0.30,  fx_accompany, -16.0),
        ("pluck",   "Akust. Näpp.", -6.8,   0.46,  fx_accompany, -15.0),
        ("violin",  "Metsäviulu",  -11.5,  -0.30,  fx_accompany, -12.0),
        ("pad",     "Taivaanranta", -14.5,  0.0,   fx_accompany, None),
        ("bass",    "Pehmeä Basso", -4.0,   0.0,   fx_bass,      None),
        ("drums",   "Harjarummut",  -6.5,   0.05,  None,         -18.0),
        ("tri",     "Triangeli",    -11.0,  0.34,  None,         -10.0),
    ]
    channel_ids: list[str] = []
    vocal_ch_id = ""
    for ckey, cname, gdb, panv, fxc, send_db in ch_specs:
        sends = []
        if send_db is not None:
            lvl_n = _find_or_create("decimal", f"{cname} Room Send", {"value": Decimal(str(send_db))})
            sends.append({
                "send_id": f"s_room_{ckey}",
                "target_channel_id": ch_room_n.id,
                "pre_fader": False,
                "level_node_id": lvl_n.id,
            })
        pl_ch: dict[str, Any] = {
            "name": cname,
            "channel_key": ckey,
            "gain_db": Decimal(str(gdb)),
            "pan": Decimal(str(panv)),
            "mute": False,
            "solo": False,
            "fx": [],
            "sends": sends,
            "placements": [],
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

    mb = g.get("mix_master")
    mb_pl = mb.payload_copy()
    mb_pl["channel_ids"] = channel_ids
    mb_pl["target_lufs"] = Decimal("-14")
    mb_pl["fx_chain_node_id"] = fx_master
    g.update_node("mix_master", mb_pl)

    # ── Track Arrangement (54 bars = 216 beats) ─────────────────────────────
    clips: list[dict[str, Any]] = []
    cid_i = 0

    def add_clip(rid: str, ch: str, start_b: float, gain_db: float = 0.0, fi: float = 0.01, fo: float = 0.05) -> None:
        nonlocal cid_i
        cid_i += 1
        clips.append({
            "clip_id": f"clip_ek_{cid_i:03d}",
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

    # 1. Intro (Bars 1–4, b0..16)
    add_clip(r_mar_in, "marimba", 0.0)
    add_clip(r_oca_in, "ocarina", 0.0, gain_db=0.5)
    add_clip(r_epi_in, "epiano", 0.0)
    add_clip(r_bas_in, "bass", 0.0, gain_db=-1.5)

    # 2. Verse 1 (Bars 5–12, b16..48)
    add_clip(r_va, "vocal", 16.0)
    add_clip(r_vb, "vocal", 32.0)
    add_clip(r_mar_v, "marimba", 16.0)
    add_clip(r_epi_v, "epiano", 16.0)
    add_clip(r_plk_v, "pluck", 16.0)
    add_clip(r_bas_v, "bass", 16.0)
    add_clip(r_drm_v, "drums", 16.0)
    add_clip(r_oca_v, "ocarina", 16.0, gain_db=-1.0)

    # 3. Chorus 1 (Bars 13–24, b48..96)
    add_clip(r_ca, "vocal", 48.0)
    add_clip(r_cb1, "vocal", 64.0)
    add_clip(r_cb2, "vocal", 80.0)
    add_clip(r_mar_c, "marimba", 48.0)
    add_clip(r_glk_c, "glock", 48.0)
    add_clip(r_epi_c, "epiano", 48.0)
    add_clip(r_plk_c, "pluck", 48.0)
    add_clip(r_bas_c, "bass", 48.0)
    add_clip(r_drm_c, "drums", 48.0)
    add_clip(r_pad_c, "pad", 48.0)
    add_clip(r_oca_c, "ocarina", 48.0, gain_db=-1.0)
    add_clip(r_tri_c, "tri", 48.0)

    # 4. Dance Break — "Eppi hyppii metsässä!" (Bars 25–30, b96..120)
    add_clip(r_mar_d, "marimba", 96.0, gain_db=0.8)
    add_clip(r_plk_d, "pluck", 96.0, gain_db=0.8)
    add_clip(r_bas_d, "bass", 96.0)
    add_clip(r_drm_d, "drums", 96.0)
    add_clip(r_oca_d, "ocarina", 96.0, gain_db=1.2)
    add_clip(r_vln_d, "violin", 96.0, gain_db=0.0)

    # 5. Verse 2 (Bars 31–38, b120..152)
    add_clip(r_va, "vocal", 120.0)
    add_clip(r_vb, "vocal", 136.0)
    add_clip(r_mar_v, "marimba", 120.0)
    add_clip(r_epi_v, "epiano", 120.0)
    add_clip(r_plk_v, "pluck", 120.0)
    add_clip(r_bas_v, "bass", 120.0)
    add_clip(r_drm_v, "drums", 120.0)
    add_clip(r_oca_v, "ocarina", 120.0, gain_db=-1.0)
    add_clip(r_vln_v2, "violin", 120.0, gain_db=-4.5)

    # 6. Chorus 2 (Bars 39–50, b152..200)
    add_clip(r_ca, "vocal", 152.0)
    add_clip(r_cb1, "vocal", 168.0)
    add_clip(r_cb2, "vocal", 184.0)
    add_clip(r_mar_c, "marimba", 152.0)
    add_clip(r_glk_c, "glock", 152.0)
    add_clip(r_epi_c, "epiano", 152.0)
    add_clip(r_plk_c, "pluck", 152.0)
    add_clip(r_bas_c, "bass", 152.0)
    add_clip(r_drm_c, "drums", 152.0)
    add_clip(r_pad_c, "pad", 152.0, gain_db=1.0)
    add_clip(r_oca_c, "ocarina", 152.0, gain_db=-0.5)
    add_clip(r_tri_c, "tri", 152.0)

    # 7. Outro — "Hyvää yötä, Eppi" (Bars 51–54, b200..216)
    add_clip(r_mar_o, "marimba", 200.0, fo=0.6)
    add_clip(r_epi_o, "epiano", 200.0, fo=1.0)
    add_clip(r_bas_o, "bass", 200.0, gain_db=-2.0, fo=0.8)
    add_clip(r_oca_o, "ocarina", 200.0, gain_db=0.0, fo=0.8)
    add_clip(r_tri_o, "tri", 200.0)

    # Gentle Outro ritardando curve (94 -> 76 BPM across bars 52..54)
    c_rit = _find_or_create(
        "curve",
        "Outro Ritardando",
        {
            "points": [
                {"beat": Decimal("0"), "value": Decimal("94")},
                {"beat": Decimal("4"), "value": Decimal("90")},
                {"beat": Decimal("8"), "value": Decimal("84")},
                {"beat": Decimal("12"), "value": Decimal("76")},
            ],
            "length_beats": Decimal("12"),
            "min_val": Decimal("60"),
            "max_val": Decimal("120"),
            "unit": "BPM",
        },
    ).id

    markers = [
        {"beat": Decimal("0"),   "label": "Intro · Metsäpolku"},
        {"beat": Decimal("16"),  "label": "Säkeistö 1 · Eppi Kettu"},
        {"beat": Decimal("48"),  "label": "Kertosäe 1 · Taivaanranta"},
        {"beat": Decimal("96"),  "label": "Välisoitto · Eppi hyppii!"},
        {"beat": Decimal("120"), "label": "Säkeistö 2 · Yhteislaulu"},
        {"beat": Decimal("152"), "label": "Kertosäe 2 · Vapaana elää saa"},
        {"beat": Decimal("200"), "label": "Outro · Hyvää yötä Eppi"},
    ]
    automations = [
        {
            "auto_id": "auto_ek_rit",
            "curve_node_id": c_rit,
            "channel": "master",
            "param": "bpm",
            "start_beat": Decimal("204"),
            "duration_beats": Decimal("12"),
        },
    ]

    lanes = [
        {"lane_id": f"lane_{ckey}", "label": cname, "default_channel": ckey}
        for ckey, cname, *_ in ch_specs
    ]
    track_payload = {
        "name": "Eppi Kettu — Main Arrangement",
        "length_bars": 54,
        "time_sig": "4/4",
        "lanes": lanes,
        "clips": clips,
        "markers": markers,
        "automations": automations,
    }
    if g.get("track_song") is not None:
        g.update_node("track_song", track_payload)
    else:
        g.create_node("track", track_payload, name="Eppi Kettu — Main Arrangement", node_id="track_song")
        g.bind_tag("project.track", "track_song")

    ctrl._save()

    # ── Bounce Full Song + Karaoke / Sing-Along Version ─────────────────────
    print("=== 5. Bouncing Full Song & Karaoke Sing-Along WAV + 320k MP3 ===")
    wav_full = PROJ_DIR / "eppi_kettu.wav"
    mp3_full = PROJ_DIR / "eppi_kettu.mp3"
    export_project_outputs(
        PROJ_DIR, g, ctrl.runner,
        mode="wav", track_id="track_song", mixer_id="mix_master", out_path=wav_full,
    )
    full_audio, sr = read_audio_file(wav_full)
    full_master = _normalize_lufs_gentle(full_audio, sr, target_lufs=-14.0)
    write_audio_file(wav_full, full_master, sr)
    _export_mp3(wav_full, mp3_full, "Eppi Kettu", "Lastenlaulut — Eppi Kettu")
    print(f"  Full Song   : {wav_full} ({len(full_master)/sr:.1f}s, peak={20*np.log10(max(float(np.max(np.abs(full_master))),1e-9)):.2f} dBFS)")

    # Temporarily mute vocal channel to bounce Karaoke / Sing-Along version (then unmute & re-save!)
    vch_pl = g.get(vocal_ch_id).payload_copy()
    vch_pl["mute"] = True
    g.update_node(vocal_ch_id, vch_pl)
    wav_kar = PROJ_DIR / "eppi_kettu_karaoke.wav"
    mp3_kar = PROJ_DIR / "eppi_kettu_karaoke.mp3"
    export_project_outputs(
        PROJ_DIR, g, ctrl.runner,
        mode="wav", track_id="track_song", mixer_id="mix_master", out_path=wav_kar,
    )
    kar_audio, sr = read_audio_file(wav_kar)
    kar_master = _normalize_lufs_gentle(kar_audio, sr, target_lufs=-14.5)
    write_audio_file(wav_kar, kar_master, sr)
    _export_mp3(wav_kar, mp3_kar, "Eppi Kettu (Yhteislaulu / Karaoke)", "Lastenlaulut — Eppi Kettu")
    print(f"  Karaoke     : {wav_kar} ({len(kar_master)/sr:.1f}s)")

    # Restore unmuted vocal channel in saved project!
    vch_pl["mute"] = False
    g.update_node(vocal_ch_id, vch_pl)
    ctrl._save()
    print("=== DONE! ===")


if __name__ == "__main__":
    build_song(fresh="--fresh" in sys.argv)
