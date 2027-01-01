#!/usr/bin/env python3
"""Build *Kotiin ilta-auringossa* — warm golden-hour 3/4 sunset waltz (`Eb major`, `80 BPM`, `3/4`).

Track #6 of *Eppi Kettu seikkailee* (built directly around Henri's twilight hook:
*"Aurinko taivaanrantaan jää / Ilta jo hämärtää / Aika kotiin on"*):
  - Strictly 1-octave low baritone vocal range (`G2 – G3`, MIDI 43–55) tailored to Henri's voice
    with generous `1.25–1.50` beat (`938–1125 ms`) calm breathing pockets on every line!
  - Refrain-first sunset ballad form (`Intro -> Kertosäe 1 -> Säkeistö 1 -> Kertosäe 2 ->
    Välisoitto -> Säkeistö 2 -> Kertosäe 3 & Hiljainen Loppu`) with `80 -> 64 BPM` outro ritardando.
  - Warm golden-hour acoustic ensemble: Fingerpicked Guitar (`gestate_bottleneck_v1`),
    Velvet Rhodes (`gestate_epiano_v1`), Campfire Harmonica (`gestate_harmonica_v1` v1.0.1),
    Wooden Ocarina (`gestate_ocarina_v1`), Legato Cello Bass (`gestate_string_spiccato_v1`),
    Amber Sunset Pad (`gestate_stereopad_v1`), and Whisper Brushes (`gestate_living_drums_v1`).

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/songs/build_kotiin_ilta_auringossa.py --fresh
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

PROJ_DIR = Path.home() / "super-studio-projects" / "kotiin_ilta_auringossa"
SINGER_REF = REPO_ROOT / "models" / "voices" / "fi_bass_folk.flac"
BPM = 80.0
KEY = "Eb major"
TIME_SIG = "3/4"
BPB = 3.0
ALBUM_TITLE = "Eppi Kettu seikkailee"


def _nt(sb: float, dur: float, pitch: int, vel: int = 86) -> dict[str, Any]:
    return {
        "start_beat": str(Decimal(str(round(sb, 4))).normalize()),
        "dur_beats": str(Decimal(str(round(dur, 4))).normalize()),
        "pitch": int(pitch),
        "velocity": int(vel),
    }


# ── 13 Vocal Phrases (each = 2 bars of 3/4 = 6.0 beats, strictly G2=43 .. G3=55!) ──
# Eb major MIDI: G2=43, Ab2=44, Bb2=46, C3=48, D3=50, Eb3=51, F3=53, G3=55

VOCAL_SPECS: list[dict[str, Any]] = [
    # Kertosäe (Eb | Ab | Fm7 | Bb7 | Cm7 | Ab | Bb7 | Eb)
    {
        "name": "0 Aurinko taivaanrantaan jää",
        "lyrics": "Aurinko taivaanrantaan jää",
        "section": "ch_0",
        "seed": 301,
        "notes": [
            _nt(0.0, 0.5, 46, 94),   # Au  Bb2
            _nt(0.5, 0.5, 51, 90),   # rin Eb3
            _nt(1.0, 0.5, 51, 92),   # ko  Eb3
            _nt(1.5, 0.5, 53, 94),   # tai F3
            _nt(2.0, 0.5, 55, 98),   # vaan G3 (golden horizon peak!)
            _nt(2.5, 0.5, 53, 88),   # ran F3
            _nt(3.0, 0.5, 51, 92),   # taan Eb3
            _nt(3.5, 1.0, 48, 90),   # jää C3 (1.50b = 1125ms breath!)
        ],
    },
    {
        "name": "1 Ilta jo hämärtää",
        "lyrics": "Ilta jo hämärtää",
        "section": "ch_1",
        "seed": 302,
        "notes": [
            _nt(0.0, 1.0, 48, 94),   # Il  C3
            _nt(1.0, 0.5, 51, 88),   # ta  Eb3
            _nt(1.5, 1.0, 53, 94),   # jo  F3
            _nt(3.0, 0.5, 50, 92),   # hä  D3
            _nt(3.5, 0.5, 48, 86),   # mär C3
            _nt(4.0, 0.75, 46, 90),  # tää Bb2 (1.25b = 938ms breath!)
        ],
    },
    {
        "name": "2 Aika kotiin on",
        "lyrics": "Aika kotiin on",
        "section": "ch_2",
        "seed": 303,
        "notes": [
            _nt(0.0, 1.0, 51, 96),   # Ai  Eb3
            _nt(1.0, 0.5, 50, 86),   # ka  D3
            _nt(1.5, 0.5, 48, 90),   # ko  C3
            _nt(2.0, 1.0, 46, 92),   # tiin Bb2
            _nt(3.0, 1.5, 48, 92),   # on  C3 (1.50b = 1125ms breath!)
        ],
    },
    {
        "name": "3 Yhdessä kuljetaan",
        "lyrics": "Yhdessä kuljetaan",
        "section": "ch_3",
        "seed": 304,
        "notes": [
            _nt(0.0, 0.75, 50, 94),  # Yh  D3
            _nt(0.75, 0.75, 51, 90), # des Eb3
            _nt(1.5, 0.5, 53, 94),   # sä  F3
            _nt(2.0, 0.5, 50, 90),   # kul D3
            _nt(2.5, 0.5, 46, 86),   # je  Bb2
            _nt(3.0, 1.5, 51, 94),   # taan Eb3 (warm home! 1.50b = 1125ms breath!)
        ],
    },

    # Säkeistö 1 (Ab | Eb/G | Fm7 | Bb7 | Cm7 | Ab | Fm7 | Bb7)
    {
        "name": "4 Päivä toi kultaa polulle",
        "lyrics": "Päivä toi kultaa polulle",
        "section": "v1_0",
        "seed": 305,
        "notes": [
            _nt(0.0, 0.5, 48, 94),   # Päi C3
            _nt(0.5, 0.5, 51, 88),   # vä  Eb3
            _nt(1.0, 0.5, 53, 94),   # toi F3
            _nt(1.5, 0.5, 51, 90),   # kul Eb3
            _nt(2.0, 0.5, 48, 88),   # taa C3
            _nt(2.5, 0.5, 46, 86),   # po  Bb2
            _nt(3.0, 0.5, 46, 90),   # lul Bb2
            _nt(3.5, 1.0, 43, 88),   # le  G2 (1.50b = 1125ms breath!)
        ],
    },
    {
        "name": "5 Sateenkaaren taivaalle",
        "lyrics": "sateenkaaren taivaalle",
        "section": "v1_1",
        "seed": 306,
        "notes": [
            _nt(0.0, 0.5, 44, 90),   # sa  Ab2
            _nt(0.5, 0.5, 48, 88),   # teen C3
            _nt(1.0, 0.5, 51, 94),   # kaa Eb3
            _nt(1.5, 0.5, 48, 88),   # ren C3
            _nt(2.0, 1.0, 50, 92),   # tai D3
            _nt(3.0, 0.75, 53, 94),  # vaal F3
            _nt(3.75, 0.75, 50, 88), # le  D3 (1.50b = 1125ms breath!)
        ],
    },
    {
        "name": "6 Lepin pienet siivet uupuu",
        "lyrics": "Lepin pienet siivet uupuu",
        "section": "v1_2",
        "seed": 307,
        "notes": [
            _nt(0.0, 0.5, 51, 94),   # Le  Eb3
            _nt(0.5, 0.5, 55, 94),   # pin G3
            _nt(1.0, 0.5, 53, 90),   # pie F3
            _nt(1.5, 0.5, 51, 88),   # net Eb3
            _nt(2.0, 0.5, 50, 90),   # sii D3
            _nt(2.5, 0.5, 48, 86),   # vet C3
            _nt(3.0, 0.75, 48, 90),  # uu  C3
            _nt(3.75, 0.75, 44, 86), # puu Ab2 (1.50b = 1125ms breath!)
        ],
    },
    {
        "name": "7 Epin selkään istahtaa",
        "lyrics": "Epin selkään istahtaa",
        "section": "v1_3",
        "seed": 308,
        "notes": [
            _nt(0.0, 0.5, 48, 94),   # E   C3
            _nt(0.5, 0.5, 51, 88),   # pin Eb3
            _nt(1.0, 0.5, 53, 94),   # sel F3
            _nt(1.5, 1.0, 51, 92),   # kään Eb3
            _nt(2.5, 0.5, 50, 88),   # is  D3
            _nt(3.0, 0.5, 48, 90),   # tah C3
            _nt(3.5, 1.0, 46, 90),   # taa Bb2 (1.50b = 1125ms breath!)
        ],
    },

    # Säkeistö 2 (Ab | Eb/G | Fm7 | Bb7 | Cm7 | Ab | Fm7 | Bb7)
    {
        "name": "8 Metsän varjot pitenevät",
        "lyrics": "Metsän varjot pitenevät",
        "section": "v2_0",
        "seed": 309,
        "notes": [
            _nt(0.0, 0.5, 48, 92),   # Met C3
            _nt(0.5, 0.5, 51, 86),   # sän Eb3
            _nt(1.0, 0.5, 53, 92),   # var F3
            _nt(1.5, 0.5, 51, 88),   # jot Eb3
            _nt(2.0, 0.5, 48, 86),   # pi  C3
            _nt(2.5, 0.5, 46, 84),   # te  Bb2
            _nt(3.0, 0.5, 46, 88),   # ne  Bb2
            _nt(3.5, 1.0, 43, 86),   # vät G2 (1.50b = 1125ms breath!)
        ],
    },
    {
        "name": "9 Tuuli kuiskaa koivuissa",
        "lyrics": "tuuli kuiskaa koivuissa",
        "section": "v2_1",
        "seed": 310,
        "notes": [
            _nt(0.0, 0.5, 44, 88),   # tuu Ab2
            _nt(0.5, 0.5, 48, 86),   # li  C3
            _nt(1.0, 0.5, 51, 92),   # kuis Eb3
            _nt(1.5, 0.5, 48, 86),   # kaa C3
            _nt(2.0, 1.0, 50, 90),   # koi D3
            _nt(3.0, 0.75, 53, 92),  # vuis F3
            _nt(3.75, 0.75, 50, 86), # sa  D3 (1.50b = 1125ms breath!)
        ],
    },
    {
        "name": "10 Tuttu kotipolku kutsuu",
        "lyrics": "Tuttu kotipolku kutsuu",
        "section": "v2_2",
        "seed": 311,
        "notes": [
            _nt(0.0, 0.5, 51, 94),   # Tut Eb3
            _nt(0.5, 0.5, 55, 92),   # tu  G3
            _nt(1.0, 0.5, 53, 88),   # ko  F3
            _nt(1.5, 0.5, 51, 86),   # ti  Eb3
            _nt(2.0, 0.5, 50, 88),   # pol D3
            _nt(2.5, 0.5, 48, 86),   # ku  C3
            _nt(3.0, 0.75, 48, 90),  # kut C3
            _nt(3.75, 0.75, 44, 86), # suu Ab2 (1.50b = 1125ms breath!)
        ],
    },
    {
        "name": "11 Lämmin valo ikkunassa",
        "lyrics": "lämmin valo ikkunassa",
        "section": "v2_3",
        "seed": 312,
        "notes": [
            _nt(0.0, 0.5, 48, 92),   # läm C3
            _nt(0.5, 0.5, 51, 88),   # min Eb3
            _nt(1.0, 0.5, 53, 92),   # va  F3
            _nt(1.5, 0.5, 51, 88),   # lo  Eb3
            _nt(2.0, 0.5, 50, 88),   # ik  D3
            _nt(2.5, 0.5, 48, 84),   # ku  C3
            _nt(3.0, 0.5, 48, 88),   # nas C3
            _nt(3.5, 1.0, 46, 88),   # sa  Bb2 (1.50b = 1125ms breath!)
        ],
    },

    # Final hushed whisper tag (Ab | Ebadd9)
    {
        "name": "12 Aika kotiin on (Loppu)",
        "lyrics": "Aika kotiin on",
        "section": "tag_end",
        "seed": 313,
        "notes": [
            _nt(0.0, 1.0, 51, 88),   # Ai  Eb3
            _nt(1.0, 0.5, 53, 84),   # ka  F3
            _nt(1.5, 0.5, 51, 84),   # ko  Eb3
            _nt(2.0, 1.0, 50, 84),   # tiin D3
            _nt(3.0, 2.25, 51, 86),  # on  Eb3 (warm settling home!)
        ],
    },
]

# ── Eb Major Sunset Voicings (clear of vocal G2..G3) ─────────────────────────
CHORDS: dict[str, list[int]] = {
    "Eb":     [58, 63, 67],      # Bb3 Eb4 G4
    "Ebadd9": [58, 63, 65, 67],  # Bb3 Eb4 F4 G4
    "Eb/G":   [58, 63, 67],      # Bb3 Eb4 G4 (bass G)
    "Ab":     [60, 63, 68],      # C4 Eb4 Ab4
    "Abmaj7": [60, 63, 67, 68],  # C4 Eb4 G4 Ab4
    "Fm7":    [60, 63, 65, 68],  # C4 Eb4 F4 Ab4
    "Bb7":    [58, 62, 65, 68],  # Bb3 D4 F4 Ab4
    "Bb":     [58, 62, 65],      # Bb3 D4 F4
    "Cm7":    [60, 63, 67, 70],  # C4 Eb4 G4 Bb4
}
CELLO_ROOT: dict[str, int] = {
    "Eb": 39, "Ebadd9": 39, "Eb/G": 43, "Ab": 44, "Abmaj7": 44,
    "Fm7": 41, "Bb7": 34, "Bb": 34, "Cm7": 36,
}
CELLO_FIFTH: dict[str, int] = {
    "Eb": 46, "Ebadd9": 46, "Eb/G": 39, "Ab": 39, "Abmaj7": 39,
    "Fm7": 48, "Bb7": 41, "Bb": 41, "Cm7": 43,
}

PROG_INTRO  = ["Eb", "Abmaj7", "Eb/G", "Fm7", "Ab", "Bb7"]                             # 6 bars
PROG_CHORUS = ["Eb", "Ab", "Fm7", "Bb7", "Cm7", "Ab", "Bb7", "Eb"]                     # 8 bars
PROG_VERSE  = ["Ab", "Eb/G", "Fm7", "Bb7", "Cm7", "Ab", "Fm7", "Bb7"]                  # 8 bars
PROG_INTER  = ["Cm7", "Abmaj7", "Eb/G", "Fm7", "Ab", "Bb7"]                            # 6 bars
PROG_OUTRO  = ["Eb", "Ab", "Fm7", "Bb7", "Cm7", "Ab", "Abmaj7", "Ebadd9", "Abmaj7", "Ebadd9"]  # 10 bars (Ch3 6b + Tag 2b + 2b glow)


def attach_syllables(spec: dict[str, Any]) -> list[dict[str, Any]]:
    syls = syllabify_text(spec["lyrics"])
    notes = [dict(n) for n in spec["notes"]]
    if len(syls) != len(notes):
        raise ValueError(f"{spec['name']}: {len(syls)} syls {syls} != {len(notes)} notes")
    for nt, sy in zip(notes, syls):
        nt["syllable"] = sy
    return notes


def make_rhodes_waltz(prog: list[str], *, final_hold: bool = False) -> list[dict[str, Any]]:
    """Warm honeyed 3/4 sunset Velvet Rhodes cushion."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * BPB
        v = CHORDS[ch]
        if final_hold and bar == len(prog) - 1:
            for p in v:
                notes.append(_nt(b0 + 0.0, 2.9, p, 52))
            continue
        for p in v:
            notes.append(_nt(b0 + 0.0, 2.75, p, 54))
    return notes


def make_guitar_arp_34(prog: list[str], *, gentle: bool = False, final_hold: bool = False) -> list[dict[str, Any]]:
    """Single-note fingerpicked acoustic 3/4 arpeggio (monophonic waveguide safe!)."""
    notes: list[dict[str, Any]] = []
    v0 = 54 if gentle else 62
    v1 = 44 if gentle else 50
    for bar, ch in enumerate(prog):
        b0 = bar * BPB
        tri = CHORDS[ch]
        lo = CELLO_ROOT[ch] + 12  # comfortable guitar bass register Bb2..G3 -> shift up if low
        if lo < 48:
            lo += 12
        if final_hold and bar == len(prog) - 1:
            notes.append(_nt(b0 + 0.0, 0.5, 51, 52))
            notes.append(_nt(b0 + 0.5, 0.5, 58, 48))
            notes.append(_nt(b0 + 1.0, 0.5, 63, 48))
            notes.append(_nt(b0 + 1.5, 1.4, 67, 50))
            continue
        pat = [
            (0.0, lo, v0),
            (0.5, tri[0], v1),
            (1.0, tri[1], v1 + 2),
            (1.5, tri[2], v1 + 4),
            (2.0, tri[1], v1),
            (2.5, tri[0], v1 - 4),
        ]
        for o, p, vel in pat:
            notes.append(_nt(b0 + o, 0.48, p, vel))
    return notes


def make_cello_legato_34(prog: list[str], *, final_hold: bool = False) -> list[dict[str, Any]]:
    """Warm singing legato cello bass (no tuba!) cradling the 3/4 sunset waltz."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * BPB
        r = CELLO_ROOT[ch]
        f = CELLO_FIFTH[ch]
        if final_hold and bar >= len(prog) - 2:
            notes.append(_nt(b0 + 0.0, 2.85, r, 62))
            continue
        notes.append(_nt(b0 + 0.0, 1.85, r, 72))
        notes.append(_nt(b0 + 2.0, 0.90, f, 58))
    return notes


def make_sunset_pad_34(prog: list[str], *, final_hold: bool = False) -> list[dict[str, Any]]:
    """Ultra-soft amber twilight horizon pad entering in Chorus & Outro."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * BPB
        dur = 2.95 if (final_hold and bar == len(prog) - 1) else 2.85
        for p in CHORDS[ch]:
            notes.append(_nt(b0 + 0.0, dur, p, 48))
    return notes


def make_harmonica_intro_6b() -> list[dict[str, Any]]:
    """Warm nostalgic 6-bar 3/4 golden-hour harmonica solo (Eb | Abmaj7 | Eb/G | Fm7 | Ab | Bb7)."""
    seq = [
        (0.0, 1.5, 67, 68), (1.5, 0.5, 65, 62), (2.0, 1.0, 63, 64),
        (3.0, 1.5, 68, 70), (4.5, 0.5, 67, 64), (5.0, 1.0, 63, 64),
        (6.0, 1.5, 67, 68), (7.5, 0.5, 65, 62), (8.0, 1.0, 63, 62),
        (9.0, 2.0, 65, 66), (11.0, 1.0, 63, 60),
        (12.0, 1.5, 68, 68), (13.5, 0.5, 67, 64), (14.0, 1.0, 65, 64),
        (15.0, 2.2, 62, 64),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_harmonica_interlude_6b() -> list[dict[str, Any]]:
    """Tender 6-bar 3/4 twilight harmonica melody (Cm7 | Abmaj7 | Eb/G | Fm7 | Ab | Bb7)."""
    seq = [
        (0.0, 1.5, 70, 70), (1.5, 0.5, 68, 64), (2.0, 1.0, 67, 66),
        (3.0, 1.5, 68, 70), (4.5, 0.5, 67, 64), (5.0, 1.0, 63, 64),
        (6.0, 1.5, 67, 68), (7.5, 0.5, 65, 62), (8.0, 1.0, 63, 64),
        (9.0, 1.5, 65, 68), (10.5, 0.5, 63, 62), (11.0, 1.0, 60, 62),
        (12.0, 1.5, 63, 66), (13.5, 0.5, 65, 66), (14.0, 1.0, 68, 68),
        (15.0, 2.4, 65, 66),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_harmonica_outro_tail_10b() -> list[dict[str, Any]]:
    """Warm smiling harmonica farewell in the last 4 bars (B51-B54, b18..30) of Outro!"""
    # Over Abmaj7 (18..21) | Ebadd9 (21..24) | Abmaj7 (24..27) | Ebadd9 (27..30)
    seq = [
        (24.0, 1.5, 68, 64), (25.5, 0.5, 67, 60), (26.0, 1.0, 65, 60),
        (27.0, 2.8, 63, 62),  # warm Eb4 resting home!
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_ocarina_echoes_8b(mode: str) -> list[dict[str, Any]]:
    """Soft dusky wooden-ocarina evening birdcalls ONLY in the 1.25-1.5b breath pockets!"""
    if mode == "chorus":
        # Breath pockets at b4.5..6.0 (Ab), b10.5..12.0 (Bb7), b16.5..18.0 (Ab), b22.5..24.0 (Eb)
        seq = [
            (4.75, 0.5, 75, 52), (5.25, 0.65, 80, 54),      # after "taivaanrantaan jää"
            (16.75, 0.5, 75, 52), (17.25, 0.65, 79, 54),    # after "Aika kotiin on"
            (22.75, 0.5, 79, 54), (23.25, 0.65, 75, 50),    # after "Yhdessä kuljetaan"
        ]
    elif mode == "verse":
        # Breath pockets at b4.5..6.0 (Eb/G), b10.5..12.0 (Bb7), b16.5..18.0 (Ab), b22.5..24.0 (Bb7)
        seq = [
            (4.75, 0.5, 75, 50), (5.25, 0.65, 79, 52),      # warm sunset sparkle
            (16.75, 0.5, 80, 50), (17.25, 0.65, 75, 48),    # gentle tired wing sigh
            (22.75, 0.5, 74, 52), (23.25, 0.65, 77, 54),    # warm lift back to Chorus
        ]
    else:  # interlude counter-birdcalls (6 bars)
        seq = [
            (2.0, 0.9, 79, 56), (5.0, 0.9, 80, 56),
            (8.0, 0.9, 79, 54), (11.0, 0.9, 77, 54),
            (14.0, 0.9, 80, 56), (16.5, 1.2, 77, 52),
        ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_whisper_brushes_34(bars: int, *, stop_at: int | None = None) -> list[dict[str, Any]]:
    """Ultra-gentle twilight 3/4 brush waltz (40=Brush Sweep, 44=Pedal Chick, 36=softest Kick)."""
    notes: list[dict[str, Any]] = []
    limit = stop_at if stop_at is not None else bars
    for bar in range(min(bars, limit)):
        b0 = bar * BPB
        notes.append(_nt(b0 + 0.0, 0.40, 36, 38))
        notes.append(_nt(b0 + 1.0, 0.80, 40, 38))
        notes.append(_nt(b0 + 2.0, 0.70, 40, 30))
        notes.append(_nt(b0 + 2.0, 0.25, 44, 22))
    return notes


def validate_all() -> None:
    bpb = beats_per_bar(TIME_SIG)
    spb = 60.0 / BPM
    all_p: list[int] = []
    print(f"=== Validating Kotiin ilta-auringossa ({KEY}, {TIME_SIG}, BPM={BPM}, eighth={0.5*spb*1000:.0f}ms) ===")
    ok = True
    for sp in VOCAL_SPECS:
        notes = attach_syllables(sp)
        rep = align_lyrics_to_notes(sp["lyrics"], notes)
        cl = analyze_vocal_clarity(
            notes,
            syllable_count=len(rep.pairs),
            bpm=BPM,
            length_bars=2.0,
            beats_per_bar=bpb,
            timbre_ref_path=str(SINGER_REF),
            voice_name="Ilta Kertoja (Matala Baritoni)",
            params={"expression_mode": "humanize", "humanize": 0.28, "guidance_scale": 2.2},
        )
        pitches = [n["pitch"] for n in notes]
        all_p.extend(pitches)
        last_end = max(float(n["start_beat"]) + float(n["dur_beats"]) for n in notes)
        breath_b = 6.0 - last_end
        breath_ms = breath_b * spb * 1000.0
        mark = "OK" if cl.status == "crisp" and len(rep.pairs) == len(notes) and not getattr(rep, "overflow_syllables", 0) else "WARN"
        if mark != "OK":
            ok = False
        print(
            f"  [{mark}] {sp['name']:32s} | {len(notes):2d} syl | "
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


def _normalize_lufs_gentle(audio: np.ndarray, sr: int, target_lufs: float = -14.2) -> np.ndarray:
    arr = np.asarray(audio, dtype=np.float64)
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=1)
    rms = float(np.sqrt(np.mean(arr ** 2)))
    if rms < 1e-9:
        return arr.astype(np.float32)
    cur_db = 20.0 * np.log10(rms)
    gain = 10.0 ** ((target_lufs - 2.6 - cur_db) / 20.0)
    out = arr * gain
    ceil = 0.82
    knee = 0.70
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

    g.update_node("bpm", {"value": Decimal(str(int(BPM))), "unit": "BPM"}, name="Tempo (BPM)", label="Tempo (BPM)")
    g.update_node("key", {"value": KEY, "language": "en", "role": "key"}, name="Song Key", label="Song Key")

    def _set_tag_text(tag: str, name: str, val: str, role: str) -> None:
        n = g.get_tag_node(tag)
        if n is not None:
            g.update_node(n.id, {"value": val, "language": "fi", "role": role}, name=name, label=name)
        else:
            nn = g.create_node("text", {"value": val, "language": "fi", "role": role}, name=name, label=name)
            g.bind_tag(tag, nn.id)

    _set_tag_text("project.title", "Song Title", "Kotiin ilta-auringossa", "project_title")
    _set_tag_text("project.album", "Published Album", ALBUM_TITLE, "project_album")
    _set_tag_text(
        "project.notes",
        "Song Notes",
        "Lämmin ilta-auringon 3/4-valssi (Eb-duuri, 80 BPM, G2-G3): Eppi ja väsynyt Leppi palaavat kotiin muistellen päivän seikkailuja.",
        "project_notes",
    )

    def _find_or_create(kind: str, name: str, payload: dict[str, Any]) -> Any:
        for n in g.nodes(kind=kind):
            if (n.name or "").strip() == name:
                g.update_node(n.id, payload, name=name, label=name)
                return g.get(n.id)
        return g.create_node(kind, payload, name=name, label=name)

    # ── 1. Voices ────────────────────────────────────────────────────────────
    v_vocal = _find_or_create("voice", "Ilta Kertoja (Matala Baritoni)", {
        "name": "Ilta Kertoja (Matala Baritoni)",
        "role": "vocal",
        "caption": "Warm gentle low Finnish bass-baritone evening storyteller",
        "engine_id": "finnish_svs",
        "model_ref": "finnish_svs_v3",
        "reference_audio_path": f"assets/{SINGER_REF.name}",
        "default_params": {
            "expression_mode": "humanize",
            "humanize": 0.28,
            "vibrato_depth_cents": 12.0,
            "portamento_sec": 0.030,
            "steps": 24,
            "guidance_scale": 2.2,
            "vocal_effort": 0.56,
            "vocal_breathiness": 0.16,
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

    v_rhodes  = mk_wasm("Ilta-Rhodes", "keys", "gestate_epiano_v1", "velvet_ballad",
                        {"tine_amt": 0.22, "warmth": 0.52, "tremolo": 0.18, "reverb_mix": 0.42})
    v_guitar  = mk_wasm("Ilta-Kitara", "guitar", "gestate_bottleneck_v1", "muted_pluck",
                        {"body_wood": 0.84, "damping": 0.52, "reverb_mix": 0.24})
    v_harp    = mk_wasm("Ilta-Huuliharppu", "lead", "gestate_harmonica_v1", "campfire_tremolo",
                        {"cup": 0.62, "breath": 0.26, "vibrato": 0.34, "tremolo": 0.38, "grit": 0.03, "space": 0.42})
    v_oca     = mk_wasm("Ilta-Okariina", "lead", "gestate_ocarina_v1", "wooden_pendant",
                        {"tone": 0.30, "breath": 0.32, "vibrato": 0.34, "scoop": 0.26, "space": 0.40})
    v_cello   = mk_wasm("Ilta-Sellobasso", "bass", "gestate_string_spiccato_v1", "epic_action_sustain",
                        {"bite": 0.22, "tight": 0.14, "section_amt": 0.58, "tone": 0.22, "hall": 0.42})
    v_pad     = mk_wasm("Ilta-Sädepatja", "pads", "gestate_stereopad_v1", "velvet_choir",
                        {"brightness": 0.28, "detune_amt": 0.52, "spread_amt": 0.76, "reverb_mix": 0.54})
    v_brushes = mk_wasm("Ilta-Harjat", "drums", "gestate_living_drums_v1", "noir_brushes_wood",
                        {"morph": 0.08, "snare_buzz": 0.06, "kit_tune": 0.52, "tightness": 0.56, "room_tape": 0.22})

    # ── 2. Render 13 Vocal Guide Lines ───────────────────────────────────────
    def ren(pid: str, vid: str, seed: int, sec: str) -> str:
        res = app.command_render({"phrase_id": pid, "voice_id": vid, "seed": seed, "section_name": sec})
        return str(res["node"]["id"])

    print("=== 1. Rendering 13 Finnish SVS v3 evening vocal lines (Eb major, 3/4) ===")
    vocal_reals: dict[str, str] = {}
    for sp in VOCAL_SPECS:
        notes = attach_syllables(sp)
        pn = _find_or_create("phrase", sp["name"], {
            "name": sp["name"],
            "length_bars": "2",
            "time_sig": TIME_SIG,
            "notes": notes,
            "lyrics_text": sp["lyrics"],
            "language": "fi",
        })
        rid = ren(pn.id, v_vocal.id, sp["seed"], sp["section"])
        vocal_reals[sp["section"]] = rid
        print(f"  Rendered {sp['name']} -> {rid}")

    # ── 3. Render Golden-Hour Acoustic Ensemble ──────────────────────────────
    def mk_ph(name: str, bars: int, notes: list[dict[str, Any]]) -> str:
        return _find_or_create("phrase", name, {
            "name": name,
            "length_bars": str(bars),
            "time_sig": TIME_SIG,
            "notes": notes,
            "lyrics_text": "",
            "language": "",
        }).id

    print("=== 2. Rendering golden-hour 3/4 sunset waltz ensemble ===")
    r_rho_in  = ren(mk_ph("Ilta-Rhodes · Intro", 6, make_rhodes_waltz(PROG_INTRO)), v_rhodes, 401, "rho_in")
    r_rho_ch  = ren(mk_ph("Ilta-Rhodes · Kertosäe", 8, make_rhodes_waltz(PROG_CHORUS)), v_rhodes, 402, "rho_ch")
    r_rho_v   = ren(mk_ph("Ilta-Rhodes · Säkeistö", 8, make_rhodes_waltz(PROG_VERSE)), v_rhodes, 403, "rho_v")
    r_rho_int = ren(mk_ph("Ilta-Rhodes · Välisoitto", 6, make_rhodes_waltz(PROG_INTER)), v_rhodes, 404, "rho_int")
    r_rho_out = ren(mk_ph("Ilta-Rhodes · Loppu", 10, make_rhodes_waltz(PROG_OUTRO, final_hold=True)), v_rhodes, 405, "rho_out")

    r_gtr_in  = ren(mk_ph("Ilta-Kitara · Intro", 6, make_guitar_arp_34(PROG_INTRO, gentle=True)), v_guitar, 411, "gtr_in")
    r_gtr_ch  = ren(mk_ph("Ilta-Kitara · Kertosäe", 8, make_guitar_arp_34(PROG_CHORUS)), v_guitar, 412, "gtr_ch")
    r_gtr_v   = ren(mk_ph("Ilta-Kitara · Säkeistö", 8, make_guitar_arp_34(PROG_VERSE)), v_guitar, 413, "gtr_v")
    r_gtr_int = ren(mk_ph("Ilta-Kitara · Välisoitto", 6, make_guitar_arp_34(PROG_INTER, gentle=True)), v_guitar, 414, "gtr_int")
    r_gtr_out = ren(mk_ph("Ilta-Kitara · Loppu", 10, make_guitar_arp_34(PROG_OUTRO, gentle=True, final_hold=True)), v_guitar, 415, "gtr_out")

    r_cel_in  = ren(mk_ph("Ilta-Sellobasso · Intro", 6, make_cello_legato_34(PROG_INTRO)), v_cello, 421, "cel_in")
    r_cel_ch  = ren(mk_ph("Ilta-Sellobasso · Kertosäe", 8, make_cello_legato_34(PROG_CHORUS)), v_cello, 422, "cel_ch")
    r_cel_v   = ren(mk_ph("Ilta-Sellobasso · Säkeistö", 8, make_cello_legato_34(PROG_VERSE)), v_cello, 423, "cel_v")
    r_cel_int = ren(mk_ph("Ilta-Sellobasso · Välisoitto", 6, make_cello_legato_34(PROG_INTER)), v_cello, 424, "cel_int")
    r_cel_out = ren(mk_ph("Ilta-Sellobasso · Loppu", 10, make_cello_legato_34(PROG_OUTRO, final_hold=True)), v_cello, 425, "cel_out")

    r_hrp_in  = ren(mk_ph("Ilta-Huuliharppu · Intro", 6, make_harmonica_intro_6b()), v_harp, 431, "hrp_in")
    r_hrp_int = ren(mk_ph("Ilta-Huuliharppu · Välisoitto", 6, make_harmonica_interlude_6b()), v_harp, 432, "hrp_int")
    r_hrp_out = ren(mk_ph("Ilta-Huuliharppu · Loppu", 10, make_harmonica_outro_tail_10b()), v_harp, 433, "hrp_out")

    r_oca_ch  = ren(mk_ph("Ilta-Okariina · Kertosäe", 8, make_ocarina_echoes_8b("chorus")), v_oca, 441, "oca_ch")
    r_oca_v   = ren(mk_ph("Ilta-Okariina · Säkeistö", 8, make_ocarina_echoes_8b("verse")), v_oca, 442, "oca_v")
    r_oca_int = ren(mk_ph("Ilta-Okariina · Välisoitto", 6, make_ocarina_echoes_8b("inter")), v_oca, 443, "oca_int")

    r_pad_ch  = ren(mk_ph("Ilta-Sädepatja · Kertosäe", 8, make_sunset_pad_34(PROG_CHORUS)), v_pad, 451, "pad_ch")
    r_pad_int = ren(mk_ph("Ilta-Sädepatja · Välisoitto", 6, make_sunset_pad_34(PROG_INTER)), v_pad, 452, "pad_int")
    r_pad_out = ren(mk_ph("Ilta-Sädepatja · Loppu", 10, make_sunset_pad_34(PROG_OUTRO, final_hold=True)), v_pad, 453, "pad_out")

    r_br_8    = ren(mk_ph("Ilta-Harjat · Valssi 8t", 8, make_whisper_brushes_34(8)), v_brushes, 461, "br_8")
    r_br_out  = ren(mk_ph("Ilta-Harjat · Loppu", 10, make_whisper_brushes_34(10, stop_at=4)), v_brushes, 462, "br_out")

    # ── 4. Mixer Setup ───────────────────────────────────────────────────────
    fx_vocal = _find_or_create("fx_chain", "Vocal FX", {
        "preset": "finnish_vocal", "modules": list(FX_ROLE_PRESETS["finnish_vocal"]),
    }).id
    fx_acc = _find_or_create("fx_chain", "Sunset Acoustic FX", {
        "preset": "acoustic_clean",
        "modules": [
            {"type": "hpf", "freq_hz": 140, "enabled": True},
            {"type": "eq3", "low_db": -1.0, "mid_db": 0.0, "high_db": -0.5, "enabled": True},
        ],
    }).id
    fx_cello = _find_or_create("fx_chain", "Cello Sunset FX", {
        "preset": "bass_warm",
        "modules": [
            {"type": "hpf", "freq_hz": 38, "enabled": True},
            {"type": "eq3", "low_db": 1.0, "mid_db": 0.5, "high_db": -3.0, "enabled": True},
            {"type": "comp", "threshold_db": -18.0, "ratio": 2.5, "attack_ms": 16.0, "release_ms": 180.0, "enabled": True},
        ],
    }).id
    fx_room = _find_or_create("fx_chain", "Sunset Hall FX", {
        "preset": "studio_room_send", "modules": list(FX_ROLE_PRESETS["studio_room_send"]),
    }).id
    fx_master = _find_or_create("fx_chain", "Sunset Master FX", {
        "preset": "master", "modules": list(FX_ROLE_PRESETS["master"]),
    }).id

    ch_room = _find_or_create("mix_channel", "Sunset Room", {
        "name": "Sunset Room", "channel_key": "room",
        "gain_db": Decimal("-2.0"), "pan": Decimal("0"),
        "mute": False, "solo": False, "fx": [], "sends": [], "placements": [],
        "fx_chain_node_id": fx_room,
    })

    ch_specs: list[tuple[str, str, float, float, str | None, float | None]] = [
        ("vocal",   "Ilta Laulu",       3.0,   0.0,  fx_vocal, -13.0),
        ("harp",    "Ilta-Huuliharppu", -6.5, -0.22, fx_acc,   -11.0),
        ("ocarina", "Ilta-Okariina",    -8.5,  0.28, fx_acc,   -11.0),
        ("guitar",  "Ilta-Kitara",      -6.5,  0.34, fx_acc,   -14.0),
        ("rhodes",  "Ilta-Rhodes",      -8.0, -0.26, fx_acc,   -14.0),
        ("pad",     "Ilta-Sädepatja",  -14.0,  0.0,  fx_acc,   -13.0),
        ("cello",   "Ilta-Sellobasso",  -2.5,  0.0,  fx_cello, -17.0),
        ("brushes", "Ilta-Harjat",      -8.0,  0.06, None,     -17.0),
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

    # ── 5. 54-Bar 3/4 Sunset Ballad Arrangement (162 beats = ~2:05) ──────────
    clips: list[dict[str, Any]] = []
    cid_i = 0

    def add_clip(rid: str, ch: str, sb: float, gain_db: float = 0.0, fi: float = 0.01, fo: float = 0.06) -> None:
        nonlocal cid_i
        cid_i += 1
        clips.append({
            "clip_id": f"clip_ia_{cid_i:03d}",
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

    # 1. Intro (B1–B6, b0..18): Sunset Harmonica + Guitar + Rhodes + Cello (no drums)
    add_clip(r_hrp_in, "harp", 0.0)
    add_clip(r_gtr_in, "guitar", 0.0)
    add_clip(r_rho_in, "rhodes", 0.0)
    add_clip(r_cel_in, "cello", 0.0, gain_db=-1.0)

    # 2. Kertosäe 1 (B7–B14, b18..42): Refrain-first opening! ("Aurinko taivaanrantaan jää...")
    for i, sec in enumerate(["ch_0", "ch_1", "ch_2", "ch_3"]):
        add_clip(vocal_reals[sec], "vocal", 18.0 + i * 6.0, fo=0.05)
    add_clip(r_gtr_ch, "guitar", 18.0)
    add_clip(r_rho_ch, "rhodes", 18.0)
    add_clip(r_cel_ch, "cello", 18.0)
    add_clip(r_oca_ch, "ocarina", 18.0)

    # 3. Säkeistö 1 (B15–B22, b42..66): Gentle brushes enter; memories of gold, rainbow & Leppi on Eppi's back
    for i, sec in enumerate(["v1_0", "v1_1", "v1_2", "v1_3"]):
        add_clip(vocal_reals[sec], "vocal", 42.0 + i * 6.0, fo=0.05)
    add_clip(r_gtr_v,  "guitar", 42.0)
    add_clip(r_rho_v,  "rhodes", 42.0)
    add_clip(r_cel_v,  "cello", 42.0)
    add_clip(r_oca_v,  "ocarina", 42.0)
    add_clip(r_br_8,   "brushes", 42.0)

    # 4. Kertosäe 2 (B23–B30, b66..90): Amber Sunset Pad blooms warmly!
    for i, sec in enumerate(["ch_0", "ch_1", "ch_2", "ch_3"]):
        add_clip(vocal_reals[sec], "vocal", 66.0 + i * 6.0, fo=0.05)
    add_clip(r_gtr_ch, "guitar", 66.0)
    add_clip(r_rho_ch, "rhodes", 66.0)
    add_clip(r_cel_ch, "cello", 66.0)
    add_clip(r_pad_ch, "pad", 66.0, fi=0.30, fo=0.30)
    add_clip(r_oca_ch, "ocarina", 66.0)
    add_clip(r_br_8,   "brushes", 66.0)

    # 5. Välisoitto (B31–B36, b90..108): Tender twilight harmonica + wooden ocarina duet
    add_clip(r_hrp_int, "harp", 90.0)
    add_clip(r_oca_int, "ocarina", 90.0)
    add_clip(r_gtr_int, "guitar", 90.0)
    add_clip(r_rho_int, "rhodes", 90.0)
    add_clip(r_cel_int, "cello", 90.0)
    add_clip(r_pad_int, "pad", 90.0, fi=0.20, fo=0.30)

    # 6. Säkeistö 2 (B37–B44, b108..132): Shadows lengthen, warm window light ahead!
    for i, sec in enumerate(["v2_0", "v2_1", "v2_2", "v2_3"]):
        add_clip(vocal_reals[sec], "vocal", 108.0 + i * 6.0, fo=0.05)
    add_clip(r_gtr_v, "guitar", 108.0)
    add_clip(r_rho_v, "rhodes", 108.0)
    add_clip(r_cel_v, "cello", 108.0)
    add_clip(r_oca_v, "ocarina", 108.0)
    add_clip(r_br_8,  "brushes", 108.0)

    # 7. Kertosäe 3 & Hiljainen Loppu (B45–B54, b132..162):
    #    B45-B50 (b132..150): Aurinko taivaanrantaan jää / Ilta jo hämärtää / Aika kotiin on
    #    B51-B52 (b150..156): Final hushed "Aika kotiin on..." settling onto Eb3!
    #    B53-B54 (b156..162): Warm twilight harmonica & Ebadd9 glow fading with 80->64 BPM ritardando!
    add_clip(vocal_reals["ch_0"],    "vocal", 132.0, fo=0.05)
    add_clip(vocal_reals["ch_1"],    "vocal", 138.0, fo=0.05)
    add_clip(vocal_reals["ch_2"],    "vocal", 144.0, fo=0.05)
    add_clip(vocal_reals["tag_end"], "vocal", 150.0, gain_db=-1.0, fo=0.15)
    add_clip(r_gtr_out, "guitar", 132.0, fo=0.9)
    add_clip(r_rho_out, "rhodes", 132.0, fo=1.0)
    add_clip(r_cel_out, "cello", 132.0, gain_db=-1.0, fo=1.0)
    add_clip(r_pad_out, "pad", 132.0, fi=0.25, fo=1.2)
    add_clip(r_hrp_out, "harp", 132.0, fo=1.0)
    add_clip(r_br_out,  "brushes", 132.0, fo=0.6)

    c_rit = _find_or_create("curve", "Outro Sunset Ritardando", {
        "points": [
            {"beat": Decimal("0"), "value": Decimal("80")},
            {"beat": Decimal("4"), "value": Decimal("76")},
            {"beat": Decimal("8"), "value": Decimal("70")},
            {"beat": Decimal("12"), "value": Decimal("64")},
        ],
        "length_beats": Decimal("12"),
        "min_val": Decimal("50"),
        "max_val": Decimal("110"),
        "unit": "BPM",
    })

    lanes = [
        {"lane_id": "lane_vocal", "label": "Ilta Laulu (Guide)", "default_channel": "vocal", "default_voice_id": v_vocal.id},
        {"lane_id": "lane_vocal_henri", "label": "Ilta Laulu (Henri)", "default_channel": "vocal"},
        {"lane_id": "lane_harp", "label": "Ilta-Huuliharppu", "default_channel": "harp", "default_voice_id": v_harp},
        {"lane_id": "lane_ocarina", "label": "Ilta-Okariina", "default_channel": "ocarina", "default_voice_id": v_oca},
        {"lane_id": "lane_guitar", "label": "Ilta-Kitara", "default_channel": "guitar", "default_voice_id": v_guitar},
        {"lane_id": "lane_rhodes", "label": "Ilta-Rhodes", "default_channel": "rhodes", "default_voice_id": v_rhodes},
        {"lane_id": "lane_pad", "label": "Ilta-Sädepatja", "default_channel": "pad", "default_voice_id": v_pad},
        {"lane_id": "lane_cello", "label": "Ilta-Sellobasso", "default_channel": "cello", "default_voice_id": v_cello},
        {"lane_id": "lane_brushes", "label": "Ilta-Harjat", "default_channel": "brushes", "default_voice_id": v_brushes},
        {"lane_id": "lane_auto", "label": "Automation", "default_channel": "master"},
    ]

    markers = [
        {"beat": Decimal("0"),   "label": "Intro · Kultainen taivaanranta"},
        {"beat": Decimal("18"),  "label": "Kertosäe 1 · Aurinko taivaanrantaan jää"},
        {"beat": Decimal("42"),  "label": "Säkeistö 1 · Päivä toi kultaa"},
        {"beat": Decimal("66"),  "label": "Kertosäe 2 · Ilta jo hämärtää"},
        {"beat": Decimal("90"),  "label": "Välisoitto · Kotipolku hämärässä"},
        {"beat": Decimal("108"), "label": "Säkeistö 2 · Lämmin valo ikkunassa"},
        {"beat": Decimal("132"), "label": "Kertosäe 3 & Hiljainen loppu"},
    ]

    track_payload = {
        "name": "Kotiin ilta-auringossa — Main Arrangement",
        "length_bars": 54,
        "time_sig": TIME_SIG,
        "lanes": lanes,
        "clips": clips,
        "markers": markers,
        "automations": [
            {
                "auto_id": "auto_ia_rit",
                "curve_node_id": c_rit.id,
                "channel": "master",
                "param": "bpm",
                "start_beat": Decimal("150"),
                "duration_beats": Decimal("12"),
            }
        ],
    }
    if g.get("track_song") is not None:
        g.update_node("track_song", track_payload, name="Kotiin ilta-auringossa — Main Arrangement")
    else:
        g.create_node("track", track_payload, name="Kotiin ilta-auringossa — Main Arrangement", node_id="track_song")
        g.bind_tag("project.track", "track_song")

    used_r = {c.get("realization_id") for c in clips} | {c.get("source_node_id") for c in clips}
    for rn in list(g.nodes(kind="realization")):
        if rn.id not in used_r:
            g.delete_node(rn.id)
    app._save()

    # ── 6. Bounce Guide Song & Karaoke WAV + 320k MP3 ────────────────────────
    print("=== 3. Bouncing Full Song & Karaoke WAV + 320k MP3 ===")
    wav_full = PROJ_DIR / "kotiin_ilta_auringossa.wav"
    mp3_full = PROJ_DIR / "kotiin_ilta_auringossa.mp3"
    export_project_outputs(PROJ_DIR, g, app.runner, mode="wav", track_id="track_song", mixer_id="mix_master", out_path=wav_full)
    full_audio, sr = read_audio_file(wav_full)
    full_master = _normalize_lufs_gentle(full_audio, sr, target_lufs=-14.2)
    write_audio_file(wav_full, full_master, sr)
    _export_mp3(wav_full, mp3_full, "Kotiin ilta-auringossa", ALBUM_TITLE)
    print(f"  Full Song : {mp3_full} ({len(full_master)/sr:.1f}s)")

    vch_pl = g.get(vocal_ch_id).payload_copy()
    vch_pl["mute"] = True
    g.update_node(vocal_ch_id, vch_pl)
    wav_kar = PROJ_DIR / "kotiin_ilta_auringossa_karaoke.wav"
    mp3_kar = PROJ_DIR / "kotiin_ilta_auringossa_karaoke.mp3"
    export_project_outputs(PROJ_DIR, g, app.runner, mode="wav", track_id="track_song", mixer_id="mix_master", out_path=wav_kar)
    kar_audio, sr = read_audio_file(wav_kar)
    kar_master = _normalize_lufs_gentle(kar_audio, sr, target_lufs=-14.6)
    write_audio_file(wav_kar, kar_master, sr)
    _export_mp3(wav_kar, mp3_kar, "Kotiin ilta-auringossa (Karaoke)", ALBUM_TITLE)
    print(f"  Karaoke   : {mp3_kar} ({len(kar_master)/sr:.1f}s)")

    vch_pl["mute"] = False
    g.update_node(vocal_ch_id, vch_pl)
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
