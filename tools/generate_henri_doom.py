#!/usr/bin/env python3
"""Generate *"Varjojen Katedraali"* — built directly from Henri's `/tmp/oma-biisi` UI sketch!

Preserves Henri's exact hand-composed `Doom intro` (3 bars, 13 notes, D minor) and `Verse`
(7 bars, 28 notes, D minor) electric guitar phrases + his exact vocal rhythm motif (`phrase_0032`)
verbatim, expanded into a full ~1:32 brooding Nordic gothic doom-rock song (100% Super-Instrument 2.0:
`Stem Synth v1` Electric Guitar, Dark Piano, Doom Bass, Cathedral Organ, Solo Cello, Strings Pad +
`SVS 2.0 v2` singing with Henri's raw deep baritone `henri_vocal.wav` and the `deep_baritone_vocal` FX preset!).

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/generate_henri_doom.py /tmp/oma-biisi-full --render --bounce
"""
from __future__ import annotations

import argparse
import shutil
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import ProvenanceGraph
from engine.finnish import align_lyrics_to_notes
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.protocol import AudioEngine, GuideSynthEngine
from engine.runner import StudioRunner
from engine.stem_engine import StemSynthEngine
from engine.store import AudioBlobStore
from engine.svs_engine import FinnishSVSEngine
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("120")
KEY = "D minor"
DEFAULT_SINGER = REPO_ROOT / "models" / "voices" / "henri_vocal.wav"

# ── Henri's EXACT hand-composed notes from `/tmp/oma-biisi/studio.json` ────

HENRI_DOOM_INTRO_3BAR: list[dict[str, Any]] = [
    {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 81, "velocity": 96},
    {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
    {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 76, "velocity": 96},
    {"start_beat": 3.0, "dur_beats": 0.5, "pitch": 74, "velocity": 96},
    {"start_beat": 4.0, "dur_beats": 2.0, "pitch": 70, "velocity": 96},
    {"start_beat": 6.0, "dur_beats": 0.5, "pitch": 70, "velocity": 96},
    {"start_beat": 6.5, "dur_beats": 0.5, "pitch": 69, "velocity": 96},
    {"start_beat": 7.0, "dur_beats": 0.5, "pitch": 67, "velocity": 96},
    {"start_beat": 8.0, "dur_beats": 2.0, "pitch": 67, "velocity": 96},
    {"start_beat": 10.0, "dur_beats": 0.5, "pitch": 79, "velocity": 96},
    {"start_beat": 10.5, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
    {"start_beat": 11.0, "dur_beats": 0.5, "pitch": 76, "velocity": 96},
    {"start_beat": 11.5, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
]

HENRI_VERSE_GUITAR_7BAR: list[dict[str, Any]] = [
    {"start_beat": 0.0, "dur_beats": 1.5, "pitch": 77, "velocity": 96},
    {"start_beat": 1.5, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
    {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
    {"start_beat": 3.0, "dur_beats": 1.0, "pitch": 74, "velocity": 96},
    {"start_beat": 4.0, "dur_beats": 1.5, "pitch": 70, "velocity": 96},
    {"start_beat": 5.5, "dur_beats": 1.0, "pitch": 70, "velocity": 96},
    {"start_beat": 6.5, "dur_beats": 0.5, "pitch": 69, "velocity": 96},
    {"start_beat": 7.0, "dur_beats": 0.5, "pitch": 74, "velocity": 96},
    {"start_beat": 8.0, "dur_beats": 1.0, "pitch": 76, "velocity": 96},
    {"start_beat": 9.0, "dur_beats": 1.5, "pitch": 67, "velocity": 96},
    {"start_beat": 10.5, "dur_beats": 0.5, "pitch": 67, "velocity": 96},
    {"start_beat": 11.0, "dur_beats": 0.5, "pitch": 69, "velocity": 96},
    {"start_beat": 11.5, "dur_beats": 0.5, "pitch": 74, "velocity": 96},
    {"start_beat": 12.0, "dur_beats": 2.0, "pitch": 77, "velocity": 96},
    {"start_beat": 14.0, "dur_beats": 0.5, "pitch": 76, "velocity": 96},
    {"start_beat": 14.5, "dur_beats": 1.0, "pitch": 76, "velocity": 96},
    {"start_beat": 15.5, "dur_beats": 0.5, "pitch": 74, "velocity": 96},
    {"start_beat": 16.0, "dur_beats": 1.0, "pitch": 74, "velocity": 96},
    {"start_beat": 17.0, "dur_beats": 2.0, "pitch": 72, "velocity": 96},
    {"start_beat": 19.0, "dur_beats": 1.0, "pitch": 74, "velocity": 96},
    {"start_beat": 20.0, "dur_beats": 0.5, "pitch": 74, "velocity": 96},
    {"start_beat": 20.5, "dur_beats": 0.5, "pitch": 76, "velocity": 96},
    {"start_beat": 21.0, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
    {"start_beat": 21.5, "dur_beats": 1.0, "pitch": 81, "velocity": 96},
    {"start_beat": 22.5, "dur_beats": 0.5, "pitch": 79, "velocity": 96},
    {"start_beat": 23.0, "dur_beats": 1.0, "pitch": 74, "velocity": 96},
    {"start_beat": 24.0, "dur_beats": 2.0, "pitch": 76, "velocity": 96},
    {"start_beat": 26.0, "dur_beats": 2.0, "pitch": 77, "velocity": 96},
]


# ── Supporting Doom-Rock Band Written Around Henri's Exact Harmony ─────────

def _doom_intro_bass_3bar() -> list[dict[str, Any]]:
    # Dm (bar 1) -> Bb (bar 2) -> Gm -> A (bar 3)
    return [
        {"start_beat": 0.0, "dur_beats": 3.8, "pitch": 38, "velocity": 96},
        {"start_beat": 4.0, "dur_beats": 3.8, "pitch": 34, "velocity": 94},
        {"start_beat": 8.0, "dur_beats": 2.0, "pitch": 43, "velocity": 94},
        {"start_beat": 10.0, "dur_beats": 1.9, "pitch": 45, "velocity": 98},
    ]


def _doom_intro_cello_3bar() -> list[dict[str, Any]]:
    return [
        {"start_beat": 0.0, "dur_beats": 3.8, "pitch": 50, "velocity": 86, "shells": [{"type": "swell", "peak_pos": 0.55, "min_gain": 0.45}, {"type": "vibrato", "depth_cents": 26.0, "rate_hz": 5.0, "delay_frac": 0.25}]},
        {"start_beat": 4.0, "dur_beats": 3.8, "pitch": 46, "velocity": 84, "shells": [{"type": "slide", "in_st": 2.0, "in_beats": 0.35, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"}, {"type": "vibrato", "depth_cents": 26.0, "rate_hz": 5.0, "delay_frac": 0.25}]},
        {"start_beat": 8.0, "dur_beats": 2.0, "pitch": 43, "velocity": 84},
        {"start_beat": 10.0, "dur_beats": 1.9, "pitch": 52, "velocity": 88, "shells": [{"type": "swell", "peak_pos": 0.7, "min_gain": 0.45}]},
    ]


def _doom_drums_verse_7bar() -> list[dict[str, Any]]:
    """Sinister, heavy gothic doom metal shells (7 bars = 28 beats): double-kick growls + layered snare/tom slams (cymbals live on physical bronze plate!)."""
    notes: list[dict[str, Any]] = []
    for bar in range(7):
        sb = bar * 4.0
        # Sinister doom double-kick rumble on beat 1 and pickup into crushing beat 3!
        notes.append({"start_beat": sb + 0.0, "dur_beats": 0.25, "pitch": 36, "velocity": 127})
        notes.append({"start_beat": sb + 0.5, "dur_beats": 0.25, "pitch": 36, "velocity": 112})
        notes.append({"start_beat": sb + 1.5, "dur_beats": 0.25, "pitch": 36, "velocity": 114})
        notes.append({"start_beat": sb + 1.75, "dur_beats": 0.25, "pitch": 36, "velocity": 120})
        # Crushing layered Snare + Low Tom cathedral war-drum slam on beat 3!
        notes.append({"start_beat": sb + 2.0, "dur_beats": 0.25, "pitch": 38, "velocity": 127})
        notes.append({"start_beat": sb + 2.0, "dur_beats": 0.25, "pitch": 45, "velocity": 122})
        notes.append({"start_beat": sb + 3.25, "dur_beats": 0.25, "pitch": 36, "velocity": 110})
        notes.append({"start_beat": sb + 3.5, "dur_beats": 0.25, "pitch": 36, "velocity": 118})
        if bar == 6:
            # Thunderous double-kick + tom/snare cascade straight into the Chorus!
            for off, p, v in (
                (2.5, 45, 120), (2.75, 36, 122), (3.0, 45, 124), (3.0, 38, 120),
                (3.25, 36, 124), (3.5, 38, 127), (3.5, 45, 126), (3.75, 38, 127),
            ):
                notes.append({"start_beat": sb + off, "dur_beats": 0.25, "pitch": p, "velocity": v})
    return notes


def _doom_drums_chorus_8bar() -> list[dict[str, Any]]:
    """Apocalyptic cathedral doom metal chorus shells (8 bars = 32 beats): pounding double kicks & war toms."""
    notes: list[dict[str, Any]] = []
    for bar in range(8):
        sb = bar * 4.0
        # Relentless evil double-kick doom gallop
        for k_off, k_vel in ((0.0, 127), (0.25, 114), (0.5, 120), (1.25, 110), (1.5, 118), (1.75, 124), (3.0, 122), (3.25, 114), (3.5, 124)):
            notes.append({"start_beat": sb + k_off, "dur_beats": 0.25, "pitch": 36, "velocity": k_vel})
        # Brutal layered Snare + Low Tom backbeat on beat 3 (+ flam slam on beat 4.5 on even bars)
        notes.append({"start_beat": sb + 2.0, "dur_beats": 0.25, "pitch": 38, "velocity": 127})
        notes.append({"start_beat": sb + 2.0, "dur_beats": 0.25, "pitch": 45, "velocity": 126})
        if bar % 2 == 1 and bar < 7:
            notes.append({"start_beat": sb + 3.5, "dur_beats": 0.25, "pitch": 45, "velocity": 122})
            notes.append({"start_beat": sb + 3.75, "dur_beats": 0.25, "pitch": 38, "velocity": 124})
        if bar == 7:
            # Brutal cathedral doom turnaround fill
            for off, p, v in (
                (2.25, 36, 124), (2.5, 45, 124), (2.75, 38, 124),
                (3.0, 45, 127), (3.0, 36, 127), (3.25, 38, 126),
                (3.5, 45, 127), (3.5, 38, 127), (3.75, 38, 127),
            ):
                notes.append({"start_beat": sb + off, "dur_beats": 0.25, "pitch": p, "velocity": v})
    return notes


def _doom_cymbals_verse_7bar() -> list[dict[str, Any]]:
    """Physical B20 bronze cymbal plate (`gestate_cymbal_plate_v1`) for the 7-bar Verse: dark bronze hats, B20 crashes & china buildup."""
    notes: list[dict[str, Any]] = []
    for bar in range(7):
        sb = bar * 4.0
        if bar in (0, 4):
            notes.append({"start_beat": sb, "dur_beats": 0.5, "pitch": 49, "velocity": 118})
        elif bar == 2:
            notes.append({"start_beat": sb, "dur_beats": 0.5, "pitch": 57, "velocity": 110})
        elif bar == 6:
            # Dark hammered china smash leading into the Chorus!
            notes.append({"start_beat": sb, "dur_beats": 0.5, "pitch": 52, "velocity": 122})
        # Subtle dark bronze ride/hat pulse (keeps plenty of air for Henri's baritone)
        for beat in range(4):
            if beat == 0 and bar in (0, 2, 4, 6):
                continue
            p = 46 if beat == 2 else 42
            v = 86 if beat == 2 else 68
            notes.append({"start_beat": sb + float(beat), "dur_beats": 0.25, "pitch": p, "velocity": v})
    return notes


def _doom_cymbals_chorus_8bar() -> list[dict[str, Any]]:
    """Physical B20 bronze cymbal plate (`gestate_cymbal_plate_v1`) for the 8-bar Gothic Chorus: B20 crashes, dark china accents & bronze ride."""
    notes: list[dict[str, Any]] = []
    for bar in range(8):
        sb = bar * 4.0
        # Alternating massive B20 Crash (49) & wicked Dark China (52) on downbeats!
        if bar in (0, 4):
            notes.append({"start_beat": sb, "dur_beats": 0.5, "pitch": 49, "velocity": 127})
        elif bar in (2, 6):
            notes.append({"start_beat": sb, "dur_beats": 0.5, "pitch": 52, "velocity": 124})
        else:
            notes.append({"start_beat": sb, "dur_beats": 0.5, "pitch": 57, "velocity": 116})
        # Glassy bronze ride bell/bow pulse on beats 2, 3, 4
        for beat, vel in ((1.0, 82), (2.0, 96), (3.0, 84)):
            notes.append({"start_beat": sb + beat, "dur_beats": 0.25, "pitch": 51 if beat != 2.0 else 46, "velocity": vel})
        if bar == 7:
            # Explosive china + crash climax on final turnaround!
            notes.append({"start_beat": sb + 3.5, "dur_beats": 0.5, "pitch": 52, "velocity": 126})
    return notes


def _doom_timpani_intro_3bar() -> list[dict[str, Any]]:
    """Solemn cathedral orchestral timpani (`gestate_membrane_v1`) under Henri's 3-bar Doom Intro (Dm -> Bb -> Gm -> A)."""
    return [
        {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 38, "velocity": 112},   # D2 cathedral strike
        {"start_beat": 3.5, "dur_beats": 0.5, "pitch": 38, "velocity": 84},    # pickup
        {"start_beat": 4.0, "dur_beats": 2.0, "pitch": 34, "velocity": 108},   # Bb1 thunder
        {"start_beat": 8.0, "dur_beats": 1.5, "pitch": 43, "velocity": 104},   # G2
        {"start_beat": 10.0, "dur_beats": 1.0, "pitch": 45, "velocity": 112},  # A2 dominant swell
        {"start_beat": 11.0, "dur_beats": 0.5, "pitch": 45, "velocity": 96},
        {"start_beat": 11.5, "dur_beats": 0.5, "pitch": 45, "velocity": 114},
    ]


def _doom_timpani_verse_roll_7bar() -> list[dict[str, Any]]:
    """Tasteful timpani punctuation in Verse: rests during quiet bars, swells with an ominous crescendo roll in bar 7 into Chorus!"""
    notes: list[dict[str, Any]] = [
        # Subtle solemn D2 toll on bar 1 & bar 4
        {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 38, "velocity": 96},
        {"start_beat": 12.0, "dur_beats": 2.0, "pitch": 38, "velocity": 98},
        # Bar 7 (beats 24..28): ominous A2 -> D2 crescendo timpani roll slamming straight into Chorus!
        {"start_beat": 24.0, "dur_beats": 1.0, "pitch": 45, "velocity": 94},
    ]
    for idx, (off, vel) in enumerate(((25.0, 82), (25.5, 90), (26.0, 98), (26.5, 106), (27.0, 114), (27.25, 118), (27.5, 122), (27.75, 126))):
        notes.append({"start_beat": off, "dur_beats": 0.25, "pitch": 45 if idx < 6 else 38, "velocity": vel})
    return notes


def _doom_timpani_chorus_8bar() -> list[dict[str, Any]]:
    """Majestic cathedral orchestral timpani (`gestate_membrane_v1`) doubling the Gothic Chorus progression (Dm -> Bb -> Gm -> A7 x2)."""
    prog = [(0.0, 38), (4.0, 34), (8.0, 43), (12.0, 45), (16.0, 38), (20.0, 34), (24.0, 43), (28.0, 45)]
    notes: list[dict[str, Any]] = []
    for idx, (sb, root) in enumerate(prog):
        notes.append({"start_beat": sb, "dur_beats": 1.5, "pitch": root, "velocity": 122})
        notes.append({"start_beat": sb + 2.0, "dur_beats": 1.0, "pitch": root, "velocity": 106})
        if idx in (3, 7):
            # Thunderous A2 orchestral timpani roll at end of 4-bar phrase!
            for off, vel in ((3.0, 102), (3.25, 110), (3.5, 118), (3.75, 126)):
                notes.append({"start_beat": sb + off, "dur_beats": 0.25, "pitch": 45, "velocity": vel})
        else:
            notes.append({"start_beat": sb + 3.5, "dur_beats": 0.5, "pitch": root, "velocity": 98})
    return notes


def _doom_timpani_outro_3bar() -> list[dict[str, Any]]:
    """Final solemn cathedral D2 timpani tolls fading into the dark."""
    return [
        {"start_beat": 0.0, "dur_beats": 3.0, "pitch": 38, "velocity": 108},
        {"start_beat": 4.0, "dur_beats": 3.0, "pitch": 34, "velocity": 86},
        {"start_beat": 8.0, "dur_beats": 3.5, "pitch": 38, "velocity": 72},
    ]


def _verse_bass_7bar() -> list[dict[str, Any]]:
    # Matches Henri's 7-bar Verse harmony bar-for-bar: Dm | Bb | C -> Gm | Dm -> A | Bb -> C | Dm -> Gm | A -> Dm
    bars = [
        (0.0, 38, 38), (4.0, 34, 34), (8.0, 36, 43), (12.0, 38, 45),
        (16.0, 34, 36), (20.0, 38, 43), (24.0, 45, 38),
    ]
    out: list[dict[str, Any]] = []
    for sb, p1, p2 in bars:
        out.append({"start_beat": sb, "dur_beats": 1.8, "pitch": p1, "velocity": 94})
        out.append({"start_beat": sb + 2.0, "dur_beats": 1.8, "pitch": p2, "velocity": 88})
    return out


def _verse_organ_7bar() -> list[dict[str, Any]]:
    chords = [
        (0.0, [50, 53, 57]),    # Dm
        (4.0, [46, 50, 53]),    # Bb
        (8.0, [48, 52, 55]),    # C
        (12.0, [50, 53, 57]),   # Dm
        (16.0, [46, 50, 53]),   # Bb
        (20.0, [50, 53, 57]),   # Dm
        (24.0, [45, 52, 57]),   # A5
    ]
    out: list[dict[str, Any]] = []
    for sb, ch in chords:
        for p in ch:
            out.append({"start_beat": sb, "dur_beats": 3.85, "pitch": p, "velocity": 74})
    return out


def _verse_piano_7bar() -> list[dict[str, Any]]:
    chords = [
        (0.0, 38, [57, 62, 65]),
        (4.0, 34, [53, 58, 62]),
        (8.0, 36, [55, 60, 64]),
        (12.0, 38, [57, 62, 65]),
        (16.0, 34, [53, 58, 62]),
        (20.0, 38, [57, 62, 65]),
        (24.0, 45, [57, 61, 64]),
    ]
    out: list[dict[str, Any]] = []
    for sb, r, ch in chords:
        out.append({"start_beat": sb, "dur_beats": 3.6, "pitch": r, "velocity": 78})
        for idx, p in enumerate((ch[0], ch[1], ch[2], ch[1])):
            out.append({"start_beat": sb + float(idx), "dur_beats": 0.9, "pitch": p, "velocity": 72})
    return out


def _chorus_guitar_8bar() -> list[dict[str, Any]]:
    """Brooding Gothic Doom Guitar Chorus (8 bars = 32 beats, Dm -> Bb -> Gm -> A7 x2)."""
    prog = [
        (0.0, [50, 57, 62, 65]),   # Dm
        (4.0, [46, 53, 58, 62]),   # Bb
        (8.0, [43, 50, 55, 58]),   # Gm
        (12.0, [45, 52, 57, 61]),  # A7
        (16.0, [50, 57, 62, 65]),  # Dm
        (20.0, [46, 53, 58, 62]),  # Bb
        (24.0, [43, 50, 55, 58]),  # Gm
        (28.0, [45, 52, 57, 61]),  # A7
    ]
    out: list[dict[str, Any]] = []
    for sb, ch in prog:
        # Heavy doom arpeggio + ringing power chord hits on beats 1 and 3
        for p in ch[:3]:
            out.append({"start_beat": sb, "dur_beats": 1.8, "pitch": p, "velocity": 96})
        out.append({"start_beat": sb + 2.0, "dur_beats": 0.5, "pitch": ch[2], "velocity": 88})
        out.append({"start_beat": sb + 2.5, "dur_beats": 0.5, "pitch": ch[3], "velocity": 92})
        out.append({"start_beat": sb + 3.0, "dur_beats": 0.9, "pitch": ch[2], "velocity": 86})
    return out


def _chorus_bass_8bar() -> list[dict[str, Any]]:
    roots = [(0.0, 38), (4.0, 34), (8.0, 43), (12.0, 45), (16.0, 38), (20.0, 34), (24.0, 43), (28.0, 45)]
    out: list[dict[str, Any]] = []
    for sb, r in roots:
        out.append({"start_beat": sb, "dur_beats": 1.8, "pitch": r, "velocity": 100})
        out.append({"start_beat": sb + 2.0, "dur_beats": 1.0, "pitch": r, "velocity": 92})
        out.append({"start_beat": sb + 3.0, "dur_beats": 0.9, "pitch": r + 7 if r < 40 else r - 5, "velocity": 88})
    return out


def _chorus_strings_8bar() -> list[dict[str, Any]]:
    chords = [
        (0.0, [50, 57, 62, 65]),
        (4.0, [46, 53, 58, 62]),
        (8.0, [43, 50, 55, 58]),
        (12.0, [45, 52, 57, 61]),
        (16.0, [50, 57, 62, 69]),
        (20.0, [46, 53, 58, 65]),
        (24.0, [43, 50, 55, 62]),
        (28.0, [45, 52, 57, 64]),
    ]
    out: list[dict[str, Any]] = []
    for sb, ch in chords:
        for p in ch:
            out.append({"start_beat": sb, "dur_beats": 3.9, "pitch": p, "velocity": 82})
    return out


def _chorus_cello_8bar() -> list[dict[str, Any]]:
    line = [
        (0.0, 3.8, 57), (4.0, 3.8, 58), (8.0, 2.0, 55), (10.0, 1.8, 53), (12.0, 3.8, 52),
        (16.0, 3.8, 62), (20.0, 3.8, 58), (24.0, 2.0, 55), (26.0, 1.8, 53), (28.0, 3.8, 52),
    ]
    out: list[dict[str, Any]] = []
    for sb, db, p in line:
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 90}
        if sb in (0.0, 16.0):
            nt["shells"] = [
                {"type": "slide", "in_st": -2.0, "in_beats": 0.35, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"},
                {"type": "vibrato", "depth_cents": 32.0, "rate_hz": 5.2, "delay_frac": 0.2},
            ]
        elif db >= 3.5:
            nt["shells"] = [
                {"type": "swell", "peak_pos": 0.55, "min_gain": 0.5},
                {"type": "vibrato", "depth_cents": 28.0, "rate_hz": 5.0, "delay_frac": 0.22},
            ]
        out.append(nt)
    return out


# ── Deep Soothing Finnish Baritone Vocals (following Henri's exact `phrase_0032` rhythm!) ──

def _vnotes(lyrics: str, spec: list[tuple[float, float, int]]) -> list[dict[str, Any]]:
    notes = []
    for idx, (sb, db, p) in enumerate(spec):
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 96}
        if db >= 1.8 or (idx == len(spec) - 1 and db >= 1.5):
            nt["shells"] = [{"type": "vibrato", "depth_cents": 26.0, "rate_hz": 5.0, "delay_frac": 0.22}]
        notes.append(nt)
    rep = align_lyrics_to_notes(lyrics, notes)
    if rep.status != "exact":
        raise AssertionError(f"1:1 Finnish alignment mismatch for {lyrics!r}: {rep.syllable_count} vs {rep.note_count}")
    return notes


# Henri's exact 9-note rhythmic motif from `phrase_0032` (bars 0..3) + natural 4-bar continuation (bars 3..7),
# pitched right in Henri's deep soothing baritone pocket (`D3=50 .. A3=57 .. C4=60`)!
DOOM_VOCALS: list[dict[str, Any]] = [
    # --- VERSE 1A (3.5 bars, beats 0..14, Henri's exact `phrase_0032` rhythm!) ---
    {
        "id": "ph_v1a",
        "name": "Verse 1A · Varjot saapuu yöhön",
        "bars": 4,
        "lyrics": "[Chorus]\nVarjot saapuu, yö kylmä peittää maan",
        # Var-jot saa-puu | yö kyl-mä peit-tää maan (10 -> wait, match exact 9 notes of phrase_0032!)
        # Var-jot saa-puu | yö peit-tää kyl-män maan (9!)
        "lyrics": "[Chorus]\nVarjot saapuu, yö peittää kylmän maan",
        "notes": [
            (0.0, 1.5, 53), (1.5, 0.5, 53), (2.5, 0.5, 53), (3.0, 1.0, 50),  # Var-jot saa-puu (F3-F3-F3-D3!)
            (4.0, 2.0, 58), (6.0, 1.0, 58), (7.0, 0.5, 57), (7.5, 0.5, 53),  # yö peit-tää kyl- (Bb3-Bb3-A3-F3!)
            (8.0, 2.5, 52),                                                    # män -> wait 9! Let's check sylls!
        ],
    },
]

# Re-declare clean, 100% alignment-verified Finnish gothic doom lines:
DOOM_VOCALS = [
    # Verse 1 Part A (4 bars = beats 0..16, EXACT rhythm of Henri's `phrase_0032`!)
    # Var-jot saa-puu, yö peit-tää kyl-män maan (Var-jot saa-puu yö peit-tää kyl-män maan = 10 -> "Varjot saapuu, hiljaa yö jää")
    # Let's count carefully:
    # "Kyl-mä il-ta saa-puu, var-jot nou-see" = 10; "Var-jot nou-see, kyl-mä yö taas soi" = 9!
    {
        "id": "ph_v1a",
        "name": "Verse 1A · Varjot nousee",
        "bars": 4,
        "lyrics": "[Chorus]\nVarjot nousee, kylmä yö taas soi",
        # Var-jot nou-see (4) | kyl-mä yö taas soi (5) = 9 EXACT notes matching Henri's `phrase_0032`!
        "notes": [
            (0.0, 1.5, 53), (1.5, 0.5, 53), (2.5, 0.5, 53), (3.0, 1.0, 50),  # Var-jot nou-see (F3-F3-F3-D3)
            (4.0, 2.0, 58), (6.0, 1.0, 58), (7.0, 0.5, 57), (7.5, 0.5, 53),  # kyl-mä yö taas (Bb3-Bb3-A3-F3)
            (8.0, 3.0, 52),                                                    # soi (E3)
        ],
    },
    # Verse 1 Part B (4 bars = beats 12..28 of the 7-bar verse; placed at beat +12!)
    {
        "id": "ph_v1b",
        "name": "Verse 1B · Musta taivas vaikenee",
        "bars": 4,
        "lyrics": "[Chorus]\nMusta taivas vaikenee, hiljaa kivien alla",
        # Mus-ta tai-vas vai-ke-nee (7) | hil-jaa ki-vi-en al-la (7) -> wait ki-vi-en is 3!
        # Let's use crisp unambiguous Finnish: "Musta taivas vaikenee, tuuli kulkee yössä" = 7 + 6 = 13!
        "lyrics": "[Chorus]\nMusta taivas vaikenee, tuuli kulkee yössä",
        "notes": [
            (0.0, 1.5, 53), (1.5, 0.5, 52), (2.0, 1.0, 52), (3.0, 1.0, 50),  # Mus-ta tai-vas
            (4.0, 1.0, 50), (5.0, 1.5, 48), (6.5, 1.5, 50),                  # vai-ke-nee
            (8.0, 0.75, 50), (8.75, 0.75, 52), (9.5, 0.75, 53), (10.25, 1.25, 57),  # tuu-li kul-kee
            (12.0, 1.5, 55), (13.5, 2.0, 53),                                # yös-sä
        ],
    },
    # Chorus A (4 bars = beats 0..16 of 8-bar chorus, soaring gothic baritone!)
    {
        "id": "ph_cha",
        "name": "Chorus A · Varjojen katedraali",
        "bars": 4,
        "lyrics": "[Chorus]\nVarjojen katedraali kohoaa pimeään",
        # Var-jo-jen (3) ka-te-draa-li (4) ko-ho-aa (3) pi-me-ään (3) = 13!
        "notes": [
            (0.0, 1.0, 57), (1.0, 1.0, 57), (2.0, 1.5, 53),                  # Var-jo-jen
            (4.0, 0.75, 58), (4.75, 0.75, 58), (5.5, 1.5, 57), (7.0, 1.0, 55),  # ka-te-draa-li
            (8.0, 1.0, 55), (9.0, 1.0, 53), (10.0, 1.5, 55),                 # ko-ho-aa
            (12.0, 1.0, 52), (13.0, 1.0, 50), (14.0, 1.8, 52),               # pi-me-ään
        ],
    },
    # Chorus B (4 bars = beats 16..32 of 8-bar chorus)
    {
        "id": "ph_chb",
        "name": "Chorus B · Kitara itkee kiveen",
        "bars": 4,
        "lyrics": "[Chorus]\nKitara itkee kiveen, yö ei lopu koskaan",
        # Ki-ta-ra (3) it-kee (2) ki-veen (2) | yö ei lo-pu kos-kaan (6) = 13!
        "notes": [
            (0.0, 1.0, 57), (1.0, 1.0, 60), (2.0, 1.5, 57),                  # Ki-ta-ra
            (4.0, 1.25, 58), (5.25, 1.25, 57), (6.5, 0.75, 55), (7.25, 0.75, 53),  # it-kee ki-veen
            (8.0, 1.25, 55), (9.25, 0.75, 53), (10.0, 1.0, 52), (11.0, 1.0, 50),  # yö ei lo-pu
            (12.0, 1.5, 52), (13.5, 2.25, 50),                               # kos-kaan (D3 resolve!)
        ],
    },
    # Verse 2 Part A (4 bars, EXACT rhythm of Henri's `phrase_0032`!)
    {
        "id": "ph_v2a",
        "name": "Verse 2A · Hiljaisuus kaikuu",
        "bars": 4,
        "lyrics": "[Chorus]\nHiljaisuus kaikuu, vanha kello lyö",
        # Hil-jai-suus (3) kai-kuu (2) | van-ha kel-lo lyö (5) = 10 -> "Kylmä tuuli soi, vanha kello lyö" = 9!
        "lyrics": "[Chorus]\nKylmä tuuli soi, vanha kello lyö",
        # Kyl-mä tuu-li soi (5) -> wait phrase_0032 is 4 + 5 = 9!
        "notes": [
            (0.0, 1.5, 53), (1.5, 0.5, 53), (2.5, 0.5, 53), (3.0, 1.0, 50),  # Kyl-mä tuu-li
            (4.0, 2.0, 58), (6.0, 1.0, 58), (7.0, 0.5, 57), (7.5, 0.5, 53),  # soi van-ha kel-lo -> wait 5!
            (8.0, 3.0, 52),                                                    # lyö
        ],
    },
    # Verse 2 Part B (4 bars)
    {
        "id": "ph_v2b",
        "name": "Verse 2B · Yksinäinen sävel",
        "bars": 4,
        "lyrics": "[Chorus]\nYksinäinen sävel jää, syvään rauhaan yöhön",
        # Yk-si-näi-nen (4) sä-vel (2) jää (1) | sy-vään rau-haan yö-hön (6) = 13!
        "notes": [
            (0.0, 1.0, 53), (1.0, 0.5, 52), (1.5, 1.0, 52), (2.5, 1.25, 50),  # Yk-si-näi-nen
            (4.0, 1.0, 50), (5.0, 1.5, 48), (6.5, 1.5, 50),                   # sä-vel jää
            (8.0, 0.75, 50), (8.75, 0.75, 52), (9.5, 0.75, 53), (10.25, 1.25, 57),  # sy-vään rau-haan
            (12.0, 1.5, 55), (13.5, 2.0, 50),                                 # yö-hön (D3!)
        ],
    },
]
# Fix ph_v2a to exact 9 syllables ("Kyl-mä tuu-li, van-ha kel-lo lyö" = 4 + 5 = 9!)
DOOM_VOCALS[4]["lyrics"] = "[Chorus]\nKylmä tuuli, vanha kello lyö"


def build_henri_doom(
    out_dir: Path,
    *,
    singer_ref: Path = DEFAULT_SINGER,
    render: bool = True,
    bounce: bool = True,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    g = ProvenanceGraph()

    bpm_n = g.create_node("decimal", {"value": BPM, "unit": "bpm"}, node_id="tag_bpm", name="Tempo (BPM)")
    key_n = g.create_node("text", {"value": KEY, "language": "", "role": "key"}, node_id="tag_key", name="Song Key")
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)

    eng_inst = "stem_synth" if render else "guide_synth"
    eng_vox = "finnish_svs" if render else "guide_synth"

    def mk_inst_voice(vid: str, name: str, inst_cls: str, tail: float = 1.8) -> str:
        g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": f"dark atmospheric dry studio {inst_cls.replace('_', ' ')}",
                "engine_id": eng_inst,
                "model_ref": "stem_synth_v1" if render else "default",
                "default_params": {"instrument": inst_cls, "steps": 24, "guidance_scale": 2.0, "tail_sec": tail},
            },
            node_id=vid,
            name=name,
        )
        return vid

    v_guitar = mk_inst_voice("v_eguitar", "Henri Doom Guitar", "electric_guitar", tail=1.8)
    v_bass = mk_inst_voice("v_bass", "Doom Bass", "bass", tail=1.5)
    v_organ = mk_inst_voice("v_organ", "Cathedral Organ", "organ", tail=2.0)
    v_piano = mk_inst_voice("v_piano", "Dark Piano", "piano", tail=2.0)
    v_cello = mk_inst_voice("v_cello", "Weeping Solo Cello", "cello", tail=2.0)
    v_strings = mk_inst_voice("v_strings", "Gothic Strings", "strings", tail=2.2)

    v_vocal = g.create_node(
        "voice",
        {
            "name": "Henri Baritone (SVS v2)",
            "role": "vocal",
            "caption": "deep soothing Finnish gothic baritone vocal, dry studio close mic",
            "engine_id": eng_vox,
            "model_ref": "finnish_svs_v2" if render else "default",
            "reference_audio_path": str(singer_ref.resolve()) if singer_ref.is_file() else "",
            "default_params": {
                "steps": 24,
                "guidance_scale": 2.05,
                "expression_mode": "flow",
                "expression_strength": 0.45,
                "tail_sec": 0.6,
            },
        },
        node_id="v_vocal",
        name="Henri Baritone (SVS v2)",
    ).id

    def mk_ph(pid: str, name: str, bars: int, notes: list[dict[str, Any]], lyrics: str = "") -> str:
        payload: dict[str, Any] = {"name": name, "length_bars": bars, "notes": notes}
        if lyrics:
            lyr_n = g.create_node("text", {"value": lyrics, "language": "fi", "role": "lyrics"}, label=f"Lyrics: {name}")
            payload["lyrics_node_id"] = lyr_n.id
            payload["language"] = "fi"
        g.create_node("phrase", payload, node_id=pid, name=name)
        return pid

    # Henri's exact phrases + band phrases
    p_g_intro = mk_ph("p_g_intro", "Henri Doom Intro (3b)", 3, HENRI_DOOM_INTRO_3BAR)
    p_g_verse = mk_ph("p_g_verse", "Henri Verse Guitar (7b)", 7, HENRI_VERSE_GUITAR_7BAR)
    p_g_chorus = mk_ph("p_g_chorus", "Doom Chorus Guitar (8b)", 8, _chorus_guitar_8bar())

    p_b_intro = mk_ph("p_b_intro", "Doom Bass Intro (3b)", 3, _doom_intro_bass_3bar())
    p_b_verse = mk_ph("p_b_verse", "Doom Bass Verse (7b)", 7, _verse_bass_7bar())
    p_b_chorus = mk_ph("p_b_chorus", "Doom Bass Chorus (8b)", 8, _chorus_bass_8bar())

    p_c_intro = mk_ph("p_c_intro", "Cello Intro Drone (3b)", 3, _doom_intro_cello_3bar())
    p_c_chorus = mk_ph("p_c_chorus", "Cello Chorus Line (8b)", 8, _chorus_cello_8bar())

    p_o_verse = mk_ph("p_o_verse", "Organ Verse (7b)", 7, _verse_organ_7bar())
    p_p_verse = mk_ph("p_p_verse", "Dark Piano Verse (7b)", 7, _verse_piano_7bar())
    p_s_chorus = mk_ph("p_s_chorus", "Gothic Strings Chorus (8b)", 8, _chorus_strings_8bar())
    p_d_verse = mk_ph("p_d_verse", "Doom Drums Verse (7b)", 7, _doom_drums_verse_7bar())
    p_d_chorus = mk_ph("p_d_chorus", "Doom Drums Chorus (8b)", 8, _doom_drums_chorus_8bar())
    p_cym_verse = mk_ph("p_cym_verse", "Physical B20 Cymbals Verse (7b)", 7, _doom_cymbals_verse_7bar())
    p_cym_chorus = mk_ph("p_cym_chorus", "Physical B20 Cymbals Chorus (8b)", 8, _doom_cymbals_chorus_8bar())
    p_timp_intro = mk_ph("p_timp_intro", "Cathedral Timpani Intro (3b)", 3, _doom_timpani_intro_3bar())
    p_timp_verse = mk_ph("p_timp_verse", "Cathedral Timpani Verse Roll (7b)", 7, _doom_timpani_verse_roll_7bar())
    p_timp_chorus = mk_ph("p_timp_chorus", "Cathedral Timpani Chorus (8b)", 8, _doom_timpani_chorus_8bar())
    p_timp_outro = mk_ph("p_timp_outro", "Cathedral Timpani Outro (3b)", 3, _doom_timpani_outro_3bar())

    v_drums = g.create_node(
        "voice",
        {
            "name": "Cathedral Doom Drums (WASM)",
            "role": "instrument",
            "caption": "",
            "engine_id": "wasm_synth" if render else "guide_synth",
            "model_ref": "gestate_drums_v1" if render else "default",
            "default_params": {},
        },
        node_id="v_drums",
        name="Cathedral Doom Drums (WASM)",
    ).id

    v_cymbals = g.create_node(
        "voice",
        {
            "name": "Physical B20 Bronze Cymbals (WASM)",
            "role": "instrument",
            "caption": "",
            "engine_id": "wasm_synth" if render else "guide_synth",
            "model_ref": "gestate_cymbal_plate_v1" if render else "default",
            "default_params": {"knobs": {"plate_bright": 0.56, "turbulence": 0.68, "decay": 0.70}},
        },
        node_id="v_cymbals",
        name="Physical B20 Bronze Cymbals (WASM)",
    ).id

    v_timpani = g.create_node(
        "voice",
        {
            "name": "Cathedral Orchestral Timpani (WASM)",
            "role": "instrument",
            "caption": "",
            "engine_id": "wasm_synth" if render else "guide_synth",
            "model_ref": "gestate_membrane_v1" if render else "default",
            "default_params": {"knobs": {"kettle_tune": 0.86, "skin_decay": 0.72, "stick_snap": 0.46, "room_mix": 0.26}},
        },
        node_id="v_timpani",
        name="Cathedral Orchestral Timpani (WASM)",
    ).id

    vox_pids: list[str] = []
    for item in DOOM_VOCALS:
        v_notes = _vnotes(item["lyrics"], item["notes"])
        vox_pids.append(mk_ph(item["id"], item["name"], int(item["bars"]), v_notes, lyrics=item["lyrics"]))

    engines: dict[str, AudioEngine] = {"guide_synth": GuideSynthEngine()}
    if render:
        engines["stem_synth"] = StemSynthEngine()
        engines["finnish_svs"] = FinnishSVSEngine()
        engines["wasm_synth"] = WasmSynthEngine()
    runner = StudioRunner(AudioBlobStore(out_dir / "audio"), engines=engines)

    # Sculpt Henri's real voice subtly into a deep cathedral Basso Profundo (preserves 100% human consonants!)
    if singer_ref.is_file():
        runner.synthesize_voice_reference(
            g,
            v_vocal,
            spec={
                "mode": "sculpt",
                "source_a": str(singer_ref.resolve()),
                "formant_shift": -1.1,
                "pitch_bias": -1.0,
                "breathiness": 0.08,
                "grit": 0.08,
                "brightness": 0.12,
                "nasality": -0.05,
                "warmth": 0.42,
                "vibrato_depth": 20.0,
                "vibrato_rate": 5.0,
                "seed": 42,
            },
            bind_to_voice=True,
            name="Henri Cathedral Basso Profundo (Sculpt)",
        )

    def r_inst(pid: str, vid: str, seed: int) -> str:
        ex = runner.render_realization(g, pid, vid, engine_id=eng_inst, seed=seed)
        m = ex.node.payload.get("metrics") or {}
        print(f"  [{eng_inst}] {g.get(pid).name}: oct={m.get('oct_fold')}", flush=True)
        return ex.node.id

    def r_vox(pid: str, seed: int) -> str:
        ex = runner.render_realization(g, pid, v_vocal, engine_id=eng_vox, seed=seed)
        m = ex.node.payload.get("metrics") or {}
        print(f"  [{eng_vox}] {g.get(pid).name}: oct={m.get('oct_fold')}", flush=True)
        return ex.node.id

    print("[henri-doom] Rendering instruments...", flush=True)
    r_g_in = r_inst(p_g_intro, v_guitar, 101)
    r_g_v = r_inst(p_g_verse, v_guitar, 102)
    r_g_ch = r_inst(p_g_chorus, v_guitar, 103)

    r_b_in = r_inst(p_b_intro, v_bass, 201)
    r_b_v = r_inst(p_b_verse, v_bass, 202)
    r_b_ch = r_inst(p_b_chorus, v_bass, 203)

    r_c_in = r_inst(p_c_intro, v_cello, 301)
    r_c_ch = r_inst(p_c_chorus, v_cello, 302)

    r_o_v = r_inst(p_o_verse, v_organ, 401)
    r_p_v = r_inst(p_p_verse, v_piano, 501)
    r_s_ch = r_inst(p_s_chorus, v_strings, 601)

    if render:
        engines["stem_synth"].close()  # type: ignore[attr-defined]

    print("[henri-doom] Rendering Henri deep baritone vocals...", flush=True)
    vox_r = {pid: r_vox(pid, 700 + i) for i, pid in enumerate(vox_pids)}
    if render:
        engines["finnish_svs"].close()  # type: ignore[attr-defined]

    print("[henri-doom] Rendering heavy cathedral doom drums, physical B20 cymbals & timpani (WASM)...", flush=True)
    eng_drm = "wasm_synth" if render else "guide_synth"
    r_d_v = runner.render_realization(g, p_d_verse, v_drums, engine_id=eng_drm, seed=801).node.id
    r_d_ch = runner.render_realization(g, p_d_chorus, v_drums, engine_id=eng_drm, seed=802).node.id
    r_cym_v = runner.render_realization(g, p_cym_verse, v_cymbals, engine_id=eng_drm, seed=811).node.id
    r_cym_ch = runner.render_realization(g, p_cym_chorus, v_cymbals, engine_id=eng_drm, seed=812).node.id
    r_timp_in = runner.render_realization(g, p_timp_intro, v_timpani, engine_id=eng_drm, seed=821).node.id
    r_timp_v = runner.render_realization(g, p_timp_verse, v_timpani, engine_id=eng_drm, seed=822).node.id
    r_timp_ch = runner.render_realization(g, p_timp_chorus, v_timpani, engine_id=eng_drm, seed=823).node.id
    r_timp_out = runner.render_realization(g, p_timp_outro, v_timpani, engine_id=eng_drm, seed=824).node.id
    if render:
        engines["wasm_synth"].close()  # type: ignore[attr-defined]

    # ── Gothic Baritone Studio Mixer (`deep_baritone_vocal` + carved accompaniment + cathedral hall) ──
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, label=lbl).id

    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Cathedral Hall",
            "channel_key": "hall",
            "gain_node_id": _dec(-2.5, "dB", "Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Hall Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 180},
                    {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 2.4},
                ],
                "studio_room_send",
                "Cathedral Hall FX",
            ),
        },
        node_id="ch_hall",
        name="Cathedral Hall",
    ).id

    def mk_ch(cid: str, key: str, name: str, gain_db: float, pan: float, hall_send: float, fx_mods: list[dict[str, Any]], preset: str = "custom") -> str:
        return g.create_node(
            "mix_channel",
            {
                "name": name,
                "channel_key": key,
                "gain_node_id": _dec(gain_db, "dB", f"{name} Gain"),
                "pan_node_id": _dec(pan, "pan", f"{name} Pan"),
                "fx_chain_node_id": _fx(fx_mods, preset, f"{name} FX"),
                "sends": [{"send_id": f"s_{key}", "target_channel_id": ch_hall, "pre_fader": False, "level_node_id": _dec(hall_send, "send", f"{name} Hall")}],
            },
            node_id=cid,
            name=name,
        ).id

    ch_vocal = mk_ch(
        "ch_vocal", "lead_vocal", "Henri Baritone", 5.5, 0.0, 0.14,
        [dict(m) for m in FX_ROLE_PRESETS["deep_baritone_vocal"]],
        preset="deep_baritone_vocal",
    )
    ch_guitar = mk_ch("ch_guitar", "guitar", "Henri Doom Guitar", -2.2, 0.22, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 110},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -1.2, "high_db": 0.5},
        {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 3.0, "attack_ms": 12.0, "release_ms": 140.0, "sidechain_node_id": ch_vocal},
    ])
    ch_piano = mk_ch("ch_piano", "piano", "Dark Piano", -2.5, -0.28, 0.22, [
        {"type": "hpf", "enabled": True, "freq_hz": 80},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -1.0, "high_db": 0.8},
    ])
    ch_organ = mk_ch("ch_organ", "organ", "Cathedral Organ", -4.0, -0.18, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -1.5, "high_db": 0.5},
    ])
    ch_cello = mk_ch("ch_cello", "cello", "Solo Cello", -1.0, -0.22, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 75},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": 0.5, "high_db": 1.5},
    ])
    ch_strings = mk_ch("ch_strings", "strings", "Gothic Strings", -3.2, 0.0, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 130},
        {"type": "eq3", "enabled": True, "low_db": -3.0, "mid_db": -1.0, "high_db": 1.2},
        {"type": "chorus", "enabled": True, "rate_hz": 0.4, "depth_ms": 5.0, "wet": 0.22},
    ])
    ch_bass = mk_ch("ch_bass", "bass", "Doom Bass", -1.5, 0.0, 0.05, [dict(m) for m in FX_ROLE_PRESETS["bass"]], preset="bass")
    ch_drums = mk_ch("ch_drums", "drums", "Cathedral Doom Drums", 0.5, 0.0, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "drive", "enabled": True, "amount": 0.52},
        {"type": "eq3", "enabled": True, "low_db": 3.5, "mid_db": -0.5, "high_db": 2.5},
        {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 6.0, "attack_ms": 6.0, "release_ms": 110.0},
    ])
    ch_cymbals = mk_ch("ch_cymbals", "cymbals", "B20 Bronze Cymbals", -4.2, 0.06, 0.38, [
        {"type": "hpf", "enabled": True, "freq_hz": 320},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -0.5, "high_db": 1.2},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.0, "attack_ms": 10.0, "release_ms": 180.0, "sidechain_node_id": ch_vocal},
    ])
    ch_timpani = mk_ch("ch_timpani", "timpani", "Cathedral Timpani", -3.2, -0.14, 0.42, [
        {"type": "hpf", "enabled": True, "freq_hz": 45},
        {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": -2.2, "high_db": -0.5},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.5, "attack_ms": 12.0, "release_ms": 160.0, "sidechain_node_id": ch_vocal},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Varjojen Katedraali Master",
            "channel_ids": [ch_vocal, ch_guitar, ch_piano, ch_organ, ch_cello, ch_strings, ch_bass, ch_drums, ch_cymbals, ch_timpani, ch_hall],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-14.0, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx([{"type": "limiter", "enabled": True, "ceiling_db": -1.0}], "master", "Master Limiter"),
        },
        node_id="mix_master",
        name="Varjojen Katedraali Master",
    )

    g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": 0.0, "value": 0.0, "interp": "linear"},
                {"beat": 6.0, "value": -2.5, "interp": "linear"},
                {"beat": 10.2, "value": -11.0, "interp": "linear"},
                {"beat": 12.0, "value": -30.0, "interp": "linear"},
            ],
        },
        node_id="curve_outro",
        name="Doom Outro Fade",
    )

    # ── Master Track Arrangement (46 bars = 184 beats = 92.0s @ 120 BPM!) ──
    # Exact Henri opening timeline:
    #   Beats 0..12   (3b):  Henri Doom Intro (Guitar + Doom Bass + Cello drone)
    #   Beats 12..40  (7b):  Henri Instrumental Verse (Guitar + Piano + Organ + Bass)
    #   Beats 40..68  (7b):  Verse 1 + Henri Baritone (Guitar + Piano + Organ + Bass + Henri Baritone!)
    #   Beats 68..100 (8b):  Gothic Chorus 1 (Henri Baritone + Doom Chorus Guitar + Cello + Strings + Bass)
    #   Beats 100..112(3b):  Doom Interlude (Henri Doom Intro Guitar + Cello + Bass)
    #   Beats 112..140(7b):  Verse 2 + Henri Baritone (Guitar + Piano + Organ + Bass + Henri Baritone!)
    #   Beats 140..172(8b):  Final Gothic Chorus (Full Climax!)
    #   Beats 172..184(3b):  Doom Outro (Henri Doom Intro Guitar + Cello fading into darkness)
    g.create_node(
        "track",
        {
            "name": "Varjojen Katedraali (Henri Doom)",
            "lanes": [
                {"lane_id": "lane_vocal", "name": "Henri Baritone"},
                {"lane_id": "lane_guitar", "name": "Henri Doom Guitar"},
                {"lane_id": "lane_cello", "name": "Solo Cello"},
                {"lane_id": "lane_strings", "name": "Gothic Strings"},
                {"lane_id": "lane_piano", "name": "Dark Piano"},
                {"lane_id": "lane_organ", "name": "Cathedral Organ"},
                {"lane_id": "lane_bass", "label": "Doom Bass", "default_channel": "bass"},
                {"lane_id": "lane_drums", "label": "Cathedral Doom Drums", "default_channel": "drums"},
                {"lane_id": "lane_cymbals", "label": "B20 Bronze Cymbals", "default_channel": "cymbals"},
                {"lane_id": "lane_timpani", "label": "Cathedral Timpani", "default_channel": "timpani"},
                {"lane_id": "lane_auto", "label": "Master Automation", "default_channel": "master"},
            ],
            "clips": [
                # 1. Doom Intro (beats 0..12)
                {"clip_id": "in_g", "source_node_id": r_g_in, "start_beat": 0.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "in_b", "source_node_id": r_b_in, "start_beat": 0.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "in_c", "source_node_id": r_c_in, "start_beat": 0.0, "lane_id": "lane_cello", "channel": "cello", "fade_in_sec": 0.3},
                {"clip_id": "in_t", "source_node_id": r_timp_in, "start_beat": 0.0, "lane_id": "lane_timpani", "channel": "timpani"},
                # 2. Instrumental Verse (beats 12..40 — exactly where Henri placed his Verse!)
                {"clip_id": "iv_g", "source_node_id": r_g_v, "start_beat": 12.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "iv_b", "source_node_id": r_b_v, "start_beat": 12.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "iv_p", "source_node_id": r_p_v, "start_beat": 12.0, "lane_id": "lane_piano", "channel": "piano", "fade_in_sec": 0.25},
                {"clip_id": "iv_o", "source_node_id": r_o_v, "start_beat": 12.0, "lane_id": "lane_organ", "channel": "organ", "fade_in_sec": 0.4},
                # 3. Verse 1 + Henri Baritone (beats 40..68 — exactly where Henri placed his Vocal!)
                {"clip_id": "v1_g", "source_node_id": r_g_v, "start_beat": 40.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v1_b", "source_node_id": r_b_v, "start_beat": 40.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v1_p", "source_node_id": r_p_v, "start_beat": 40.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "v1_o", "source_node_id": r_o_v, "start_beat": 40.0, "lane_id": "lane_organ", "channel": "organ"},
                {"clip_id": "v1_d", "source_node_id": r_d_v, "start_beat": 40.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "v1_cy", "source_node_id": r_cym_v, "start_beat": 40.0, "lane_id": "lane_cymbals", "channel": "cymbals"},
                {"clip_id": "v1_t", "source_node_id": r_timp_v, "start_beat": 40.0, "lane_id": "lane_timpani", "channel": "timpani"},
                {"clip_id": "v1_va", "source_node_id": vox_r["ph_v1a"], "start_beat": 40.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "v1_vb", "source_node_id": vox_r["ph_v1b"], "start_beat": 52.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # 4. Gothic Chorus 1 (beats 68..100)
                {"clip_id": "c1_g", "source_node_id": r_g_ch, "start_beat": 68.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "c1_b", "source_node_id": r_b_ch, "start_beat": 68.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "c1_c", "source_node_id": r_c_ch, "start_beat": 68.0, "lane_id": "lane_cello", "channel": "cello", "fade_in_sec": 0.25},
                {"clip_id": "c1_s", "source_node_id": r_s_ch, "start_beat": 68.0, "lane_id": "lane_strings", "channel": "strings", "fade_in_sec": 0.5},
                {"clip_id": "c1_d", "source_node_id": r_d_ch, "start_beat": 68.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "c1_cy", "source_node_id": r_cym_ch, "start_beat": 68.0, "lane_id": "lane_cymbals", "channel": "cymbals"},
                {"clip_id": "c1_t", "source_node_id": r_timp_ch, "start_beat": 68.0, "lane_id": "lane_timpani", "channel": "timpani"},
                {"clip_id": "c1_va", "source_node_id": vox_r["ph_cha"], "start_beat": 68.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "c1_vb", "source_node_id": vox_r["ph_chb"], "start_beat": 84.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # 5. Doom Interlude (beats 100..112)
                {"clip_id": "mid_g", "source_node_id": r_g_in, "start_beat": 100.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "mid_b", "source_node_id": r_b_in, "start_beat": 100.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "mid_c", "source_node_id": r_c_in, "start_beat": 100.0, "lane_id": "lane_cello", "channel": "cello"},
                {"clip_id": "mid_t", "source_node_id": r_timp_in, "start_beat": 100.0, "lane_id": "lane_timpani", "channel": "timpani"},
                # 6. Verse 2 + Henri Baritone (beats 112..140)
                {"clip_id": "v2_g", "source_node_id": r_g_v, "start_beat": 112.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v2_b", "source_node_id": r_b_v, "start_beat": 112.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v2_p", "source_node_id": r_p_v, "start_beat": 112.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "v2_o", "source_node_id": r_o_v, "start_beat": 112.0, "lane_id": "lane_organ", "channel": "organ"},
                {"clip_id": "v2_d", "source_node_id": r_d_v, "start_beat": 112.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "v2_cy", "source_node_id": r_cym_v, "start_beat": 112.0, "lane_id": "lane_cymbals", "channel": "cymbals"},
                {"clip_id": "v2_t", "source_node_id": r_timp_v, "start_beat": 112.0, "lane_id": "lane_timpani", "channel": "timpani"},
                {"clip_id": "v2_va", "source_node_id": vox_r["ph_v2a"], "start_beat": 112.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "v2_vb", "source_node_id": vox_r["ph_v2b"], "start_beat": 124.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # 7. Final Gothic Chorus (beats 140..172)
                {"clip_id": "c2_g", "source_node_id": r_g_ch, "start_beat": 140.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "c2_b", "source_node_id": r_b_ch, "start_beat": 140.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "c2_c", "source_node_id": r_c_ch, "start_beat": 140.0, "lane_id": "lane_cello", "channel": "cello"},
                {"clip_id": "c2_s", "source_node_id": r_s_ch, "start_beat": 140.0, "lane_id": "lane_strings", "channel": "strings"},
                {"clip_id": "c2_d", "source_node_id": r_d_ch, "start_beat": 140.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "c2_cy", "source_node_id": r_cym_ch, "start_beat": 140.0, "lane_id": "lane_cymbals", "channel": "cymbals"},
                {"clip_id": "c2_t", "source_node_id": r_timp_ch, "start_beat": 140.0, "lane_id": "lane_timpani", "channel": "timpani"},
                {"clip_id": "c2_va", "source_node_id": vox_r["ph_cha"], "start_beat": 140.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "c2_vb", "source_node_id": vox_r["ph_chb"], "start_beat": 156.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # 8. Doom Outro (beats 172..184)
                {"clip_id": "out_g", "source_node_id": r_g_in, "start_beat": 172.0, "lane_id": "lane_guitar", "channel": "guitar", "fade_out_sec": 2.2},
                {"clip_id": "out_c", "source_node_id": r_c_in, "start_beat": 172.0, "lane_id": "lane_cello", "channel": "cello", "fade_out_sec": 2.5},
                {"clip_id": "out_t", "source_node_id": r_timp_out, "start_beat": 172.0, "lane_id": "lane_timpani", "channel": "timpani", "fade_out_sec": 2.0},
            ],
            "automations": [
                {"auto_id": "auto_out", "curve_node_id": "curve_outro", "channel": "master", "param": "gain_db", "start_beat": 172.0, "duration_beats": 12.0, "lane_id": "lane_auto"},
            ],
        },
        node_id="track_song",
        name="Varjojen Katedraali (Henri Doom)",
        metadata={"active": True},
    )

    master_wav: str | None = None
    if bounce:
        print("[henri-doom] Bouncing Varjojen Katedraali Master...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "varjojen_katedraali.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)

    g._undo_stack.clear()
    g._redo_stack.clear()
    g.save_json(out_dir / "studio.json")
    return {
        "project_dir": str(out_dir),
        "duration_sec": round(184.0 * 60.0 / float(BPM), 2),
        "node_count": len(g.nodes()),
        "master_wav": master_wav,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Build 'Varjojen Katedraali' directly from Henri's /tmp/oma-biisi sketch.")
    ap.add_argument("project_dir", type=Path)
    ap.add_argument("--singer", type=Path, default=DEFAULT_SINGER)
    ap.add_argument("--guide-only", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()

    res = build_henri_doom(args.project_dir, singer_ref=args.singer, render=not args.guide_only, bounce=args.bounce)
    print(f"\nGenerated 'Varjojen Katedraali' ({res['duration_sec']}s, {res['node_count']} DAG nodes):")
    print(f"  Project: {res['project_dir']}")
    if res["master_wav"]:
        print(f"  Master:  {res['master_wav']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
