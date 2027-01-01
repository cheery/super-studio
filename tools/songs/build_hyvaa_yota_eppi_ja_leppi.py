#!/usr/bin/env python3
"""Build *Hyvää yötä, Eppi ja Leppi* — drumless 6/8 bedtime lullaby (`D major`, `70 BPM`, `6/8`).

Track #7 (Album Finale) of *Eppi Kettu seikkailee*, closing the 7-song circle warmly back into
Track #1's `D major`:
  - Ultra-narrow, deeply soothing low baritone vocal range (`A2 – F#3`, 9 semitones!) tailored
    for Henri's warm bedtime storytelling voice with `0.90–1.29 s` calm breathing space per line.
  - Pure drumless cradle-song ensemble: Velvet Rhodes (`gestate_epiano_v1`), Music-Box Glockenspiel
    (`gestate_marimba_v1`), Wooden Ocarina (`gestate_ocarina_v1`), Legato Cello (`gestate_string_spiccato_v1`),
    and Whisper Starlight Pad (`gestate_stereopad_v1`).
  - Subtractive sleep-tuck Outro (`70 -> 52 BPM` ritardando): instruments fall asleep one by one
    until only 3 delicate music-box notes ring into peaceful night stillness.

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/songs/build_hyvaa_yota_eppi_ja_leppi.py --fresh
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

PROJ_DIR = Path.home() / "super-studio-projects" / "hyvaa_yota_eppi_ja_leppi"
SINGER_REF = REPO_ROOT / "models" / "voices" / "fi_bass_folk.flac"
BPM = 70.0
KEY = "D major"
TIME_SIG = "6/8"
BPB = 3.0
ALBUM_TITLE = "Eppi Kettu seikkailee"


def _nt(sb: float, dur: float, pitch: int, vel: int = 82) -> dict[str, Any]:
    return {
        "start_beat": str(Decimal(str(round(sb, 4))).normalize()),
        "dur_beats": str(Decimal(str(round(dur, 4))).normalize()),
        "pitch": int(pitch),
        "velocity": int(vel),
    }


# ── 13 Lullaby Vocal Phrases (2 bars of 6/8 = 6.0 beats, strictly A2=45 .. F#3=54!) ──
# D major MIDI: A2=45, B2=47, C#3=49, D3=50, E3=52, F#3=54

VOCAL_SPECS: list[dict[str, Any]] = [
    # Säkeistö 1 (D | G | Em7 | A7 | Bm7 | G | Em7 | A7)
    {
        "name": "0 Kuunsilta metsän ylle käy",
        "lyrics": "Kuunsilta metsän ylle käy",
        "section": "v1_0",
        "seed": 401,
        "notes": [
            _nt(0.0, 0.5, 50, 88),   # Kuun D3
            _nt(0.5, 0.5, 52, 84),   # sil  E3
            _nt(1.0, 0.5, 54, 88),   # ta   F#3
            _nt(1.5, 0.5, 52, 84),   # met  E3
            _nt(2.0, 0.5, 50, 82),   # sän  D3
            _nt(2.5, 0.5, 47, 80),   # yl   B2
            _nt(3.0, 0.5, 50, 84),   # le   D3
            _nt(3.5, 1.0, 47, 84),   # käy  B2 (1.50b = 1286ms breath!)
        ],
    },
    {
        "name": "1 Tähdet jo syttyvät",
        "lyrics": "tähdet jo syttyvät",
        "section": "v1_1",
        "seed": 402,
        "notes": [
            _nt(0.0, 0.75, 47, 86),  # täh  B2
            _nt(0.75, 0.75, 50, 84), # det  D3
            _nt(1.5, 1.0, 52, 86),   # jo   E3
            _nt(3.0, 0.5, 50, 86),   # syt  D3
            _nt(3.5, 0.5, 49, 82),   # ty   C#3
            _nt(4.0, 0.75, 45, 84),  # vät  A2 (1.25b = 1071ms breath!)
        ],
    },
    {
        "name": "2 Eppi ja Leppi vilkuttaa",
        "lyrics": "Eppi ja Leppi vilkuttaa",
        "section": "v1_2",
        "seed": 403,
        "notes": [
            _nt(0.0, 0.5, 50, 88),   # Ep   D3
            _nt(0.5, 0.5, 50, 82),   # pi   D3
            _nt(1.0, 0.5, 47, 84),   # ja   B2
            _nt(1.5, 0.5, 54, 88),   # Lep  F#3
            _nt(2.0, 0.5, 52, 82),   # pi   E3 (+ 0.5b tender wave!)
            _nt(3.0, 0.5, 50, 86),   # vil  D3
            _nt(3.5, 0.5, 47, 82),   # kut  B2
            _nt(4.0, 0.75, 50, 84),  # taa  D3 (1.25b = 1071ms breath!)
        ],
    },
    {
        "name": "3 Huomenna nähdään taas",
        "lyrics": "huomenna nähdään taas",
        "section": "v1_3",
        "seed": 404,
        "notes": [
            _nt(0.0, 1.0, 52, 88),   # huo  E3
            _nt(1.0, 0.5, 50, 82),   # men  D3
            _nt(1.5, 1.0, 47, 84),   # na   B2
            _nt(3.0, 0.5, 49, 86),   # näh  C#3
            _nt(3.5, 0.5, 50, 84),   # dään D3
            _nt(4.0, 0.75, 52, 86),  # taas E3 (1.25b = 1071ms breath!)
        ],
    },

    # Kertosäe (G | D/F# | Em7 | A7 | Bm7 | G | A7 | D)
    {
        "name": "4 Hyvää yötä Eppi Kettu",
        "lyrics": "Hyvää yötä Eppi Kettu",
        "section": "ch_0",
        "seed": 405,
        "notes": [
            _nt(0.0, 0.5, 47, 86),   # Hy   B2
            _nt(0.5, 1.0, 50, 88),   # vää  D3
            _nt(1.5, 0.5, 52, 86),   # yö   E3
            _nt(2.0, 0.5, 50, 82),   # tä   D3
            _nt(3.0, 0.5, 54, 88),   # Ep   F#3
            _nt(3.5, 0.5, 52, 82),   # pi   E3
            _nt(4.0, 0.5, 50, 84),   # Ket  D3
            _nt(4.5, 0.45, 50, 80),  # tu   D3 (1.05b = 900ms breath!)
        ],
    },
    {
        "name": "5 Hyvää yötä Leppi pieni",
        "lyrics": "hyvää yötä Leppi pieni",
        "section": "ch_1",
        "seed": 406,
        "notes": [
            _nt(0.0, 0.5, 47, 86),   # hy   B2
            _nt(0.5, 1.0, 50, 88),   # vää  D3
            _nt(1.5, 0.5, 52, 86),   # yö   E3
            _nt(2.0, 0.5, 50, 82),   # tä   D3
            _nt(3.0, 0.5, 52, 86),   # Lep  E3
            _nt(3.5, 0.5, 50, 82),   # pi   D3
            _nt(4.0, 0.5, 49, 82),   # pie  C#3
            _nt(4.5, 0.45, 45, 80),  # ni   A2 (1.05b = 900ms breath!)
        ],
    },
    {
        "name": "6 Uni saapuu hiljaa luokse",
        "lyrics": "Uni saapuu hiljaa luokse",
        "section": "ch_2",
        "seed": 407,
        "notes": [
            _nt(0.0, 0.5, 47, 86),   # U    B2
            _nt(0.5, 0.5, 50, 84),   # ni   D3
            _nt(1.0, 0.5, 54, 88),   # saa  F#3
            _nt(1.5, 1.0, 52, 86),   # puu  E3
            _nt(3.0, 0.5, 50, 86),   # hil  D3
            _nt(3.5, 0.5, 52, 84),   # jaa  E3
            _nt(4.0, 0.5, 50, 84),   # luok D3
            _nt(4.5, 0.45, 47, 80),  # se   B2 (1.05b = 900ms breath!)
        ],
    },
    {
        "name": "7 Kauniita unia näe",
        "lyrics": "kauniita unia näe",
        "section": "ch_3",
        "seed": 408,
        "notes": [
            _nt(0.0, 0.5, 49, 86),   # kau  C#3
            _nt(0.5, 0.5, 52, 86),   # nii  E3
            _nt(1.0, 0.5, 50, 82),   # ta   D3
            _nt(1.5, 0.5, 49, 84),   # u    C#3
            _nt(2.0, 0.5, 47, 82),   # ni   B2
            _nt(2.5, 0.5, 45, 80),   # a    A2
            _nt(3.0, 0.5, 49, 84),   # nä   C#3
            _nt(3.5, 1.25, 50, 86),  # e    D3 (warm home! 1.25b = 1071ms breath!)
        ],
    },

    # Säkeistö 2 (D | G | Em7 | A7 | Bm7 | G | Em7 | A7)
    {
        "name": "8 Leppi käy koivun kolohon",
        "lyrics": "Leppi käy koivun kolohon",
        "section": "v2_0",
        "seed": 409,
        "notes": [
            _nt(0.0, 0.5, 50, 86),   # Lep  D3
            _nt(0.5, 0.5, 52, 82),   # pi   E3
            _nt(1.0, 0.5, 54, 86),   # käy  F#3
            _nt(1.5, 0.5, 52, 84),   # koi  E3
            _nt(2.0, 0.5, 50, 82),   # vun  D3 (+ 0.5b soft pause)
            _nt(3.0, 0.5, 50, 84),   # ko   D3
            _nt(3.5, 0.5, 47, 80),   # lo   B2
            _nt(4.0, 0.75, 47, 82),  # hon  B2 (1.25b = 1071ms breath!)
        ],
    },
    {
        "name": "9 Sammalpeiton alle pehmeän",
        "lyrics": "sammalpeiton alle pehmeän",
        "section": "v2_1",
        "seed": 410,
        "notes": [
            _nt(0.0, 0.5, 47, 84),   # sam  B2
            _nt(0.5, 0.5, 50, 82),   # mal  D3
            _nt(1.0, 0.5, 52, 86),   # pei  E3
            _nt(1.5, 0.5, 50, 84),   # ton  D3
            _nt(2.0, 0.5, 49, 82),   # al   C#3
            _nt(2.5, 0.5, 47, 80),   # le   B2
            _nt(3.0, 0.5, 49, 84),   # peh  C#3
            _nt(3.5, 0.5, 47, 80),   # me   B2
            _nt(4.0, 0.75, 45, 82),  # än   A2 (1.25b = 1071ms breath!)
        ],
    },
    {
        "name": "10 Eppi kiertää häntänsä nyt",
        "lyrics": "Eppi kiertää häntänsä nyt",
        "section": "v2_2",
        "seed": 411,
        "notes": [
            _nt(0.0, 0.5, 50, 86),   # Ep   D3
            _nt(0.5, 0.5, 50, 80),   # pi   D3
            _nt(1.0, 0.5, 54, 86),   # kier F#3
            _nt(1.5, 0.75, 52, 84),  # tää  E3 (+ 0.75b cozy curl!)
            _nt(3.0, 0.5, 50, 84),   # hän  D3
            _nt(3.5, 0.5, 47, 80),   # tän  B2
            _nt(4.0, 0.5, 47, 80),   # sä   B2
            _nt(4.5, 0.45, 50, 82),  # nyt  D3 (1.05b = 900ms breath!)
        ],
    },
    {
        "name": "11 Lämpimään omaan pesään",
        "lyrics": "lämpimään omaan pesään",
        "section": "v2_3",
        "seed": 412,
        "notes": [
            _nt(0.0, 0.5, 52, 86),   # läm  E3
            _nt(0.5, 0.5, 50, 82),   # pi   D3
            _nt(1.0, 0.5, 47, 82),   # mään B2
            _nt(1.5, 0.5, 47, 82),   # o    B2
            _nt(2.0, 0.75, 49, 84),  # maan C#3
            _nt(3.0, 0.5, 50, 84),   # pe   D3
            _nt(3.5, 1.0, 52, 84),   # sään E3 (1.50b = 1286ms breath!)
        ],
    },

    # Final sleepy closing line (A7 | D)
    {
        "name": "12 Metsä jo nukahtaa",
        "lyrics": "metsä jo nukahtaa",
        "section": "ch_end",
        "seed": 413,
        "notes": [
            _nt(0.0, 0.75, 49, 82),  # met  C#3
            _nt(0.75, 0.75, 47, 78), # sä   B2
            _nt(1.5, 1.0, 45, 80),   # jo   A2
            _nt(3.0, 0.5, 49, 80),   # nu   C#3
            _nt(3.5, 0.5, 52, 80),   # kah  E3
            _nt(4.0, 1.5, 50, 80),   # taa  D3 (peaceful sleep home!)
        ],
    },
]

# ── D Major Bedtime Voicings (clear of vocal A2..F#3) ────────────────────────
CHORDS: dict[str, list[int]] = {
    "D":     [62, 66, 69],      # D4 F#4 A4
    "Dadd9": [62, 64, 66, 69],  # D4 E4 F#4 A4
    "D/F#":  [62, 66, 69],      # D4 F#4 A4 (bass F#)
    "G":     [59, 62, 67],      # B3 D4 G4
    "Gmaj7": [59, 62, 66, 67],  # B3 D4 F#4 G4
    "Em7":   [59, 62, 64, 67],  # B3 D4 E4 G4
    "A7":    [61, 64, 67, 69],  # C#4 E4 G4 A4
    "Bm7":   [59, 62, 66, 69],  # B3 D4 F#4 A4
}
CELLO_ROOT: dict[str, int] = {
    "D": 38, "Dadd9": 38, "D/F#": 42, "G": 43, "Gmaj7": 43,
    "Em7": 40, "A7": 33, "Bm7": 35,
}

PROG_INTRO  = ["D", "Gmaj7", "D", "A7"]                                      # 4 bars
PROG_VERSE  = ["D", "G", "Em7", "A7", "Bm7", "G", "Em7", "A7"]               # 8 bars
PROG_CHORUS = ["G", "D/F#", "Em7", "A7", "Bm7", "G", "A7", "D"]              # 8 bars
PROG_INTER  = ["Gmaj7", "D/F#", "Em7", "A7"]                                 # 4 bars
PROG_OUTRO  = ["Gmaj7", "D", "Gmaj7", "D", "Dadd9", "D"]                     # 6 bars (subtractive sleep tuck-in!)


def attach_syllables(spec: dict[str, Any]) -> list[dict[str, Any]]:
    syls = syllabify_text(spec["lyrics"])
    notes = [dict(n) for n in spec["notes"]]
    if len(syls) != len(notes):
        raise ValueError(f"{spec['name']}: {len(syls)} syls {syls} != {len(notes)} notes")
    for nt, sy in zip(notes, syls):
        nt["syllable"] = sy
    return notes


def make_rhodes_cradle_68(prog: list[str], *, outro: bool = False) -> list[dict[str, Any]]:
    """Ultra-warm rocking 6/8 lullaby Rhodes cushion (1.5b compound cradle sway)."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * BPB
        v = CHORDS[ch]
        if outro and bar == len(prog) - 1:
            # Final peaceful held D chord fading softly into night
            for p in v:
                notes.append(_nt(b0 + 0.0, 2.9, p, 42))
            continue
        vel1 = 48 - (bar * 2 if outro else 0)
        vel2 = 40 - (bar * 2 if outro else 0)
        for p in v:
            notes.append(_nt(b0 + 0.0, 1.4, p, max(34, vel1)))
            notes.append(_nt(b0 + 1.5, 1.4, p, max(30, vel2)))
    return notes


def make_musicbox_68(prog: list[str], *, outro: bool = False) -> list[dict[str, Any]]:
    """Delicate twinkling bedtime music-box stars (`gestate_marimba_v1` soft glock)."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * BPB
        tri = CHORDS[ch]
        hi = [p + 12 for p in tri[:3]]  # B4..A5 gentle music-box range
        if outro and bar >= len(prog) - 2:
            if bar == len(prog) - 2:
                notes.append(_nt(b0 + 0.0, 1.4, 78, 44))   # F#5
                notes.append(_nt(b0 + 1.5, 1.4, 76, 40))   # E5
            else:
                notes.append(_nt(b0 + 0.0, 2.8, 74, 38))   # D5 final sleep star!
            continue
        # Soft rocking 6/8 starlight pattern (0.0, 1.0, 1.5, 2.5)
        vel = 48 - (bar * 2 if outro else 0)
        notes.append(_nt(b0 + 0.0, 0.85, hi[0], max(34, vel)))
        notes.append(_nt(b0 + 1.0, 0.45, hi[1], max(30, vel - 6)))
        notes.append(_nt(b0 + 1.5, 0.85, hi[2], max(34, vel - 2)))
        notes.append(_nt(b0 + 2.5, 0.45, hi[1], max(28, vel - 8)))
    return notes


def make_cello_cradle_68(prog: list[str], *, stop_at: int | None = None) -> list[dict[str, Any]]:
    """Long, humming bedtime cello cradle (silently tucks in early during Outro!)."""
    notes: list[dict[str, Any]] = []
    limit = stop_at if stop_at is not None else len(prog)
    for bar, ch in enumerate(prog[:limit]):
        b0 = bar * BPB
        r = CELLO_ROOT[ch]
        vel = 62 - (bar * 4 if stop_at is not None else 0)
        notes.append(_nt(b0 + 0.0, 2.85, r, max(44, vel)))
    return notes


def make_starlight_pad_68(prog: list[str], *, stop_at: int | None = None) -> list[dict[str, Any]]:
    """Whisper-soft starry night pad blooming in Chorus and tucking in before Outro end."""
    notes: list[dict[str, Any]] = []
    limit = stop_at if stop_at is not None else len(prog)
    for bar, ch in enumerate(prog[:limit]):
        b0 = bar * BPB
        vel = 44 - (bar * 4 if stop_at is not None else 0)
        for p in CHORDS[ch]:
            notes.append(_nt(b0 + 0.0, 2.85, p, max(30, vel)))
    return notes


def make_ocarina_intro_4b() -> list[dict[str, Any]]:
    """Hushed 4-bar 6/8 lullaby wooden ocarina opening (D | Gmaj7 | D | A7)."""
    seq = [
        (0.0, 1.0, 74, 58), (1.0, 0.5, 76, 54), (1.5, 1.25, 78, 60),
        (3.0, 1.0, 76, 56), (4.0, 0.5, 74, 54), (4.5, 1.25, 71, 56),
        (6.0, 1.0, 74, 58), (7.0, 0.5, 76, 54), (7.5, 1.25, 74, 56),
        (9.0, 2.4, 73, 52),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_ocarina_interlude_4b() -> list[dict[str, Any]]:
    """Sleepy 4-bar 6/8 rocking ocarina interlude (Gmaj7 | D/F# | Em7 | A7)."""
    seq = [
        (0.0, 1.0, 71, 56), (1.0, 0.5, 74, 54), (1.5, 1.25, 78, 58),
        (3.0, 1.0, 76, 56), (4.0, 0.5, 74, 52), (4.5, 1.25, 74, 54),
        (6.0, 1.0, 76, 56), (7.0, 0.5, 74, 52), (7.5, 1.25, 71, 54),
        (9.0, 2.4, 73, 50),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_ocarina_breath_sighs(mode: str) -> list[dict[str, Any]]:
    """Tiny gentle wooden ocarina lullaby sighs ONLY inside 1.0-1.5b breath pockets."""
    if mode == "verse":
        seq = [
            (4.75, 0.5, 74, 46), (5.25, 0.6, 71, 44),       # after B2
            (16.75, 0.5, 74, 46), (17.25, 0.6, 78, 48),     # after B6
        ]
    elif mode == "chorus":
        seq = [
            (10.8, 0.5, 76, 46), (11.3, 0.6, 73, 44),       # after "Leppi pieni"
            (22.75, 0.5, 78, 46), (23.25, 0.6, 74, 44),     # after "unia näe"
        ]
    else:  # outro bars 1-2 only (B41-B42, then ocarina goes to sleep!)
        seq = [
            (0.0, 1.25, 76, 52), (1.5, 1.25, 74, 48),
            (3.0, 2.4, 74, 44),
        ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def validate_all() -> None:
    bpb = beats_per_bar(TIME_SIG)
    spb = 60.0 / BPM
    all_p: list[int] = []
    print(f"=== Validating Hyvää yötä, Eppi ja Leppi ({KEY}, {TIME_SIG}, BPM={BPM}, eighth={0.5*spb*1000:.0f}ms) ===")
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
            voice_name="Tuutulaulu Kertoja (Matala Baritoni)",
            params={"expression_mode": "humanize", "humanize": 0.25, "guidance_scale": 2.2},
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


def _normalize_lufs_lullaby(audio: np.ndarray, sr: int, target_lufs: float = -15.0) -> np.ndarray:
    """Extra-gentle bedtime mastering (~-15.0 LUFS, soft peaks <= -3.5 dBFS)."""
    arr = np.asarray(audio, dtype=np.float64)
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=1)
    rms = float(np.sqrt(np.mean(arr ** 2)))
    if rms < 1e-9:
        return arr.astype(np.float32)
    cur_db = 20.0 * np.log10(rms)
    gain = 10.0 ** ((target_lufs - 2.6 - cur_db) / 20.0)
    out = arr * gain
    ceil = 0.78
    knee = 0.66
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

    _set_tag_text("project.title", "Song Title", "Hyvää yötä, Eppi ja Leppi", "project_title")
    _set_tag_text("project.album", "Published Album", ALBUM_TITLE, "project_album")
    _set_tag_text(
        "project.notes",
        "Song Notes",
        "Rummuton 6/8 tuutulaulu (D-duuri, 70 BPM, A2-F#3): sulkee albumin ympyrän takaisin 1. raidan D-duuriin. Leppi koivun sammalpesään ja Eppi lämpimään omaan pesään.",
        "project_notes",
    )

    def _find_or_create(kind: str, name: str, payload: dict[str, Any]) -> Any:
        for n in g.nodes(kind=kind):
            if (n.name or "").strip() == name:
                g.update_node(n.id, payload, name=name, label=name)
                return g.get(n.id)
        return g.create_node(kind, payload, name=name, label=name)

    # ── 1. Drumless Bedtime Voices ───────────────────────────────────────────
    v_vocal = _find_or_create("voice", "Tuutulaulu Kertoja (Matala Baritoni)", {
        "name": "Tuutulaulu Kertoja (Matala Baritoni)",
        "role": "vocal",
        "caption": "Soft tender low Finnish bass-baritone bedtime lullaby singer",
        "engine_id": "finnish_svs",
        "model_ref": "finnish_svs_v3",
        "reference_audio_path": f"assets/{SINGER_REF.name}",
        "default_params": {
            "expression_mode": "humanize",
            "humanize": 0.25,
            "vibrato_depth_cents": 10.0,
            "portamento_sec": 0.032,
            "steps": 24,
            "guidance_scale": 2.2,
            "vocal_effort": 0.50,
            "vocal_breathiness": 0.18,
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

    v_rhodes = mk_wasm("Unen Rhodes", "keys", "gestate_epiano_v1", "velvet_ballad",
                       {"tine_amt": 0.18, "warmth": 0.56, "tremolo": 0.14, "reverb_mix": 0.46})
    v_mbox   = mk_wasm("Soittorasia", "bells", "gestate_marimba_v1", "crystal_glock",
                       {"material": 0.86, "mallet_hard": 0.42, "decay_knob": 0.78, "room_mix": 0.42})
    v_oca    = mk_wasm("Ilta-Okariina", "lead", "gestate_ocarina_v1", "wooden_pendant",
                       {"tone": 0.26, "breath": 0.34, "vibrato": 0.32, "scoop": 0.28, "space": 0.46})
    v_cello  = mk_wasm("Unen Sellobasso", "bass", "gestate_string_spiccato_v1", "epic_action_sustain",
                       {"bite": 0.18, "tight": 0.10, "section_amt": 0.62, "tone": 0.18, "hall": 0.46})
    v_pad    = mk_wasm("Tähtipatja", "pads", "gestate_stereopad_v1", "velvet_choir",
                       {"brightness": 0.22, "detune_amt": 0.50, "spread_amt": 0.78, "reverb_mix": 0.58})

    # ── 2. Render 13 Lullaby Vocal Guide Lines ───────────────────────────────
    def ren(pid: str, vid: str, seed: int, sec: str) -> str:
        res = app.command_render({"phrase_id": pid, "voice_id": vid, "seed": seed, "section_name": sec})
        return str(res["node"]["id"])

    print("=== 1. Rendering 13 Finnish SVS v3 bedtime lullaby lines (D major, 6/8) ===")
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

    # ── 3. Render Drumless Bedtime Ensemble ──────────────────────────────────
    def mk_ph(name: str, bars: int, notes: list[dict[str, Any]]) -> str:
        return _find_or_create("phrase", name, {
            "name": name,
            "length_bars": str(bars),
            "time_sig": TIME_SIG,
            "notes": notes,
            "lyrics_text": "",
            "language": "",
        }).id

    print("=== 2. Rendering drumless 6/8 bedtime lullaby ensemble ===")
    r_rho_in  = ren(mk_ph("Unen Rhodes · Intro", 4, make_rhodes_cradle_68(PROG_INTRO)), v_rhodes, 501, "rho_in")
    r_rho_v   = ren(mk_ph("Unen Rhodes · Säkeistö", 8, make_rhodes_cradle_68(PROG_VERSE)), v_rhodes, 502, "rho_v")
    r_rho_ch  = ren(mk_ph("Unen Rhodes · Kertosäe", 8, make_rhodes_cradle_68(PROG_CHORUS)), v_rhodes, 503, "rho_ch")
    r_rho_int = ren(mk_ph("Unen Rhodes · Välisoitto", 4, make_rhodes_cradle_68(PROG_INTER)), v_rhodes, 504, "rho_int")
    r_rho_out = ren(mk_ph("Unen Rhodes · Nukahtaminen", 6, make_rhodes_cradle_68(PROG_OUTRO, outro=True)), v_rhodes, 505, "rho_out")

    r_mb_in   = ren(mk_ph("Soittorasia · Intro", 4, make_musicbox_68(PROG_INTRO)), v_mbox, 511, "mb_in")
    r_mb_v    = ren(mk_ph("Soittorasia · Säkeistö", 8, make_musicbox_68(PROG_VERSE)), v_mbox, 512, "mb_v")
    r_mb_ch   = ren(mk_ph("Soittorasia · Kertosäe", 8, make_musicbox_68(PROG_CHORUS)), v_mbox, 513, "mb_ch")
    r_mb_int  = ren(mk_ph("Soittorasia · Välisoitto", 4, make_musicbox_68(PROG_INTER)), v_mbox, 514, "mb_int")
    r_mb_out  = ren(mk_ph("Soittorasia · Nukahtaminen", 6, make_musicbox_68(PROG_OUTRO, outro=True)), v_mbox, 515, "mb_out")

    r_cel_in  = ren(mk_ph("Unen Sellobasso · Intro", 4, make_cello_cradle_68(PROG_INTRO)), v_cello, 521, "cel_in")
    r_cel_v   = ren(mk_ph("Unen Sellobasso · Säkeistö", 8, make_cello_cradle_68(PROG_VERSE)), v_cello, 522, "cel_v")
    r_cel_ch  = ren(mk_ph("Unen Sellobasso · Kertosäe", 8, make_cello_cradle_68(PROG_CHORUS)), v_cello, 523, "cel_ch")
    r_cel_int = ren(mk_ph("Unen Sellobasso · Välisoitto", 4, make_cello_cradle_68(PROG_INTER)), v_cello, 524, "cel_int")
    r_cel_out = ren(mk_ph("Unen Sellobasso · Nukahtaminen", 6, make_cello_cradle_68(PROG_OUTRO, stop_at=4)), v_cello, 525, "cel_out")

    r_oca_in  = ren(mk_ph("Ilta-Okariina · Intro", 4, make_ocarina_intro_4b()), v_oca, 531, "oca_in")
    r_oca_v   = ren(mk_ph("Ilta-Okariina · Säkeistö", 8, make_ocarina_breath_sighs("verse")), v_oca, 532, "oca_v")
    r_oca_ch  = ren(mk_ph("Ilta-Okariina · Kertosäe", 8, make_ocarina_breath_sighs("chorus")), v_oca, 533, "oca_ch")
    r_oca_int = ren(mk_ph("Ilta-Okariina · Välisoitto", 4, make_ocarina_interlude_4b()), v_oca, 534, "oca_int")
    r_oca_out = ren(mk_ph("Ilta-Okariina · Nukahtaminen", 6, make_ocarina_breath_sighs("outro")), v_oca, 535, "oca_out")

    r_pad_ch  = ren(mk_ph("Tähtipatja · Kertosäe", 8, make_starlight_pad_68(PROG_CHORUS)), v_pad, 541, "pad_ch")
    r_pad_int = ren(mk_ph("Tähtipatja · Välisoitto", 4, make_starlight_pad_68(PROG_INTER)), v_pad, 542, "pad_int")
    r_pad_out = ren(mk_ph("Tähtipatja · Nukahtaminen", 6, make_starlight_pad_68(PROG_OUTRO, stop_at=4)), v_pad, 543, "pad_out")

    # ── 4. Mixer Setup (Extra-Warm, No Harsh Highs) ──────────────────────────
    fx_vocal = _find_or_create("fx_chain", "Lullaby Vocal FX", {
        "preset": "finnish_vocal", "modules": list(FX_ROLE_PRESETS["finnish_vocal"]),
    }).id
    fx_soft = _find_or_create("fx_chain", "Lullaby Soft FX", {
        "preset": "acoustic_clean",
        "modules": [
            {"type": "hpf", "freq_hz": 140, "enabled": True},
            {"type": "eq3", "low_db": -1.0, "mid_db": 0.0, "high_db": -2.0, "enabled": True},
        ],
    }).id
    fx_cello = _find_or_create("fx_chain", "Lullaby Cello FX", {
        "preset": "bass_warm",
        "modules": [
            {"type": "hpf", "freq_hz": 38, "enabled": True},
            {"type": "eq3", "low_db": 0.5, "mid_db": 0.5, "high_db": -3.5, "enabled": True},
        ],
    }).id
    fx_room = _find_or_create("fx_chain", "Lullaby Room FX", {
        "preset": "studio_room_send", "modules": list(FX_ROLE_PRESETS["studio_room_send"]),
    }).id
    fx_master = _find_or_create("fx_chain", "Lullaby Master FX", {
        "preset": "master", "modules": list(FX_ROLE_PRESETS["master"]),
    }).id

    ch_room = _find_or_create("mix_channel", "Night Room", {
        "name": "Night Room", "channel_key": "room",
        "gain_db": Decimal("-2.0"), "pan": Decimal("0"),
        "mute": False, "solo": False, "fx": [], "sends": [], "placements": [],
        "fx_chain_node_id": fx_room,
    })

    ch_specs: list[tuple[str, str, float, float, str | None, float | None]] = [
        ("vocal",   "Tuutulaulu Laulu",   2.6,   0.0,  fx_vocal, -12.5),
        ("ocarina", "Ilta-Okariina",     -7.0,  -0.22, fx_soft,  -10.5),
        ("mbox",    "Soittorasia",      -10.5,   0.28, fx_soft,   -9.5),
        ("rhodes",  "Unen Rhodes",       -6.5,  -0.18, fx_soft,  -13.0),
        ("pad",     "Tähtipatja",       -15.0,   0.0,  fx_soft,  -12.0),
        ("cello",   "Unen Sellobasso",   -3.0,   0.0,  fx_cello, -16.0),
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
    mb_pl["target_lufs"] = Decimal("-15")
    mb_pl["fx_chain_node_id"] = fx_master
    g.update_node("mix_master", mb_pl, name=mb.name, label=mb.label)

    # ── 5. 46-Bar Drumless 6/8 Lullaby Arrangement (138 beats = ~2:04) ───────
    clips: list[dict[str, Any]] = []
    cid_i = 0

    def add_clip(rid: str, ch: str, sb: float, gain_db: float = 0.0, fi: float = 0.02, fo: float = 0.08) -> None:
        nonlocal cid_i
        cid_i += 1
        clips.append({
            "clip_id": f"clip_hy_{cid_i:03d}",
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

    # 1. Intro (B1–B4, b0..12)
    add_clip(r_oca_in, "ocarina", 0.0)
    add_clip(r_mb_in,  "mbox", 0.0)
    add_clip(r_rho_in, "rhodes", 0.0)
    add_clip(r_cel_in, "cello", 0.0, gain_db=-1.0)

    # 2. Säkeistö 1 (B5–B12, b12..36)
    for i, sec in enumerate(["v1_0", "v1_1", "v1_2", "v1_3"]):
        add_clip(vocal_reals[sec], "vocal", 12.0 + i * 6.0, fo=0.06)
    add_clip(r_mb_v,  "mbox", 12.0)
    add_clip(r_rho_v, "rhodes", 12.0)
    add_clip(r_cel_v, "cello", 12.0)
    add_clip(r_oca_v, "ocarina", 12.0)

    # 3. Kertosäe 1 (B13–B20, b36..60)
    for i, sec in enumerate(["ch_0", "ch_1", "ch_2", "ch_3"]):
        add_clip(vocal_reals[sec], "vocal", 36.0 + i * 6.0, fo=0.06)
    add_clip(r_mb_ch,  "mbox", 36.0)
    add_clip(r_rho_ch, "rhodes", 36.0)
    add_clip(r_cel_ch, "cello", 36.0)
    add_clip(r_pad_ch, "pad", 36.0, fi=0.35, fo=0.35)
    add_clip(r_oca_ch, "ocarina", 36.0)

    # 4. Välisoitto · Unikehto (B21–B24, b60..72)
    add_clip(r_oca_int, "ocarina", 60.0)
    add_clip(r_mb_int,  "mbox", 60.0)
    add_clip(r_rho_int, "rhodes", 60.0)
    add_clip(r_cel_int, "cello", 60.0)
    add_clip(r_pad_int, "pad", 60.0, fi=0.20, fo=0.30)

    # 5. Säkeistö 2 (B25–B32, b72..96): Birch hollow moss nest & warm fox tail!
    for i, sec in enumerate(["v2_0", "v2_1", "v2_2", "v2_3"]):
        add_clip(vocal_reals[sec], "vocal", 72.0 + i * 6.0, fo=0.06)
    add_clip(r_mb_v,  "mbox", 72.0)
    add_clip(r_rho_v, "rhodes", 72.0)
    add_clip(r_cel_v, "cello", 72.0)
    add_clip(r_oca_v, "ocarina", 72.0)

    # 6. Kertosäe 2 (B33–B40, b96..120): Ends softly with "metsä jo nukahtaa..."
    for i, sec in enumerate(["ch_0", "ch_1", "ch_2", "ch_end"]):
        add_clip(vocal_reals[sec], "vocal", 96.0 + i * 6.0, gain_db=(-1.0 if i == 3 else 0.0), fo=0.10)
    add_clip(r_mb_ch,  "mbox", 96.0)
    add_clip(r_rho_ch, "rhodes", 96.0)
    add_clip(r_cel_ch, "cello", 96.0)
    add_clip(r_pad_ch, "pad", 96.0, fi=0.30, fo=0.40)
    add_clip(r_oca_ch, "ocarina", 96.0)

    # 7. Outro · Nukahtaminen (B41–B46, b120..138): Subtractive tuck-in + 70 -> 52 BPM ritardando!
    add_clip(r_oca_out, "ocarina", 120.0, gain_db=-1.0, fo=1.0)
    add_clip(r_cel_out, "cello", 120.0, gain_db=-2.0, fo=1.2)
    add_clip(r_pad_out, "pad", 120.0, gain_db=-1.5, fi=0.20, fo=1.4)
    add_clip(r_rho_out, "rhodes", 120.0, gain_db=-1.5, fo=1.5)
    add_clip(r_mb_out,  "mbox", 120.0, fo=1.2)

    c_rit = _find_or_create("curve", "Outro Sleep Ritardando", {
        "points": [
            {"beat": Decimal("0"), "value": Decimal("70")},
            {"beat": Decimal("4"), "value": Decimal("66")},
            {"beat": Decimal("8"), "value": Decimal("60")},
            {"beat": Decimal("12"), "value": Decimal("52")},
        ],
        "length_beats": Decimal("12"),
        "min_val": Decimal("40"),
        "max_val": Decimal("90"),
        "unit": "BPM",
    })

    lanes = [
        {"lane_id": "lane_vocal", "label": "Tuutulaulu Laulu (Guide)", "default_channel": "vocal", "default_voice_id": v_vocal.id},
        {"lane_id": "lane_vocal_henri", "label": "Tuutulaulu Laulu (Henri)", "default_channel": "vocal"},
        {"lane_id": "lane_ocarina", "label": "Ilta-Okariina", "default_channel": "ocarina", "default_voice_id": v_oca},
        {"lane_id": "lane_mbox", "label": "Soittorasia", "default_channel": "mbox", "default_voice_id": v_mbox},
        {"lane_id": "lane_rhodes", "label": "Unen Rhodes", "default_channel": "rhodes", "default_voice_id": v_rhodes},
        {"lane_id": "lane_pad", "label": "Tähtipatja", "default_channel": "pad", "default_voice_id": v_pad},
        {"lane_id": "lane_cello", "label": "Unen Sellobasso", "default_channel": "cello", "default_voice_id": v_cello},
        {"lane_id": "lane_auto", "label": "Automation", "default_channel": "master"},
    ]

    markers = [
        {"beat": Decimal("0"),   "label": "Intro · Tähtitaivas"},
        {"beat": Decimal("12"),  "label": "Säkeistö 1 · Kuunsilta"},
        {"beat": Decimal("36"),  "label": "Kertosäe 1 · Hyvää yötä"},
        {"beat": Decimal("60"),  "label": "Välisoitto · Unikehto"},
        {"beat": Decimal("72"),  "label": "Säkeistö 2 · Koivun sammalpesä"},
        {"beat": Decimal("96"),  "label": "Kertosäe 2 · Metsä jo nukahtaa"},
        {"beat": Decimal("120"), "label": "Outro · Hiljaisuuteen"},
    ]

    track_payload = {
        "name": "Hyvää yötä, Eppi ja Leppi — Main Arrangement",
        "length_bars": 46,
        "time_sig": TIME_SIG,
        "lanes": lanes,
        "clips": clips,
        "markers": markers,
        "automations": [
            {
                "auto_id": "auto_hy_rit",
                "curve_node_id": c_rit.id,
                "channel": "master",
                "param": "bpm",
                "start_beat": Decimal("126"),
                "duration_beats": Decimal("12"),
            }
        ],
    }
    if g.get("track_song") is not None:
        g.update_node("track_song", track_payload, name="Hyvää yötä, Eppi ja Leppi — Main Arrangement")
    else:
        g.create_node("track", track_payload, name="Hyvää yötä, Eppi ja Leppi — Main Arrangement", node_id="track_song")
        g.bind_tag("project.track", "track_song")

    used_r = {c.get("realization_id") for c in clips} | {c.get("source_node_id") for c in clips}
    for rn in list(g.nodes(kind="realization")):
        if rn.id not in used_r:
            g.delete_node(rn.id)
    app._save()

    # ── 6. Bounce Guide Song & Karaoke WAV + 320k MP3 ────────────────────────
    print("=== 3. Bouncing Lullaby & Karaoke WAV + 320k MP3 ===")
    wav_full = PROJ_DIR / "hyvaa_yota_eppi_ja_leppi.wav"
    mp3_full = PROJ_DIR / "hyvaa_yota_eppi_ja_leppi.mp3"
    export_project_outputs(PROJ_DIR, g, app.runner, mode="wav", track_id="track_song", mixer_id="mix_master", out_path=wav_full)
    full_audio, sr = read_audio_file(wav_full)
    full_master = _normalize_lufs_lullaby(full_audio, sr, target_lufs=-15.0)
    write_audio_file(wav_full, full_master, sr)
    _export_mp3(wav_full, mp3_full, "Hyvää yötä, Eppi ja Leppi", ALBUM_TITLE)
    print(f"  Full Song : {mp3_full} ({len(full_master)/sr:.1f}s)")

    vch_pl = g.get(vocal_ch_id).payload_copy()
    vch_pl["mute"] = True
    g.update_node(vocal_ch_id, vch_pl)
    wav_kar = PROJ_DIR / "hyvaa_yota_eppi_ja_leppi_karaoke.wav"
    mp3_kar = PROJ_DIR / "hyvaa_yota_eppi_ja_leppi_karaoke.mp3"
    export_project_outputs(PROJ_DIR, g, app.runner, mode="wav", track_id="track_song", mixer_id="mix_master", out_path=wav_kar)
    kar_audio, sr = read_audio_file(wav_kar)
    kar_master = _normalize_lufs_lullaby(kar_audio, sr, target_lufs=-15.5)
    write_audio_file(wav_kar, kar_master, sr)
    _export_mp3(wav_kar, mp3_kar, "Hyvää yötä, Eppi ja Leppi (Karaoke)", ALBUM_TITLE)
    print(f"  Karaoke   : {mp3_kar} ({len(kar_master)/sr:.1f}s)")

    vch_pl["mute"] = False
    g.update_node(vocal_ch_id, vch_pl)
    # Clean any stale leftover realization nodes
    for rn in list(g.nodes(kind="realization")):
        if g.is_stale(rn.id) or rn.id not in used_r:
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
