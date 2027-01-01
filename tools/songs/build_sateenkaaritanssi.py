#!/usr/bin/env python3
"""Build *Sateenkaaritanssi (Metsän juhla)* — instrumental 9/8 Nordic fairytale dance
(`F major`, `9/8`, `102 BPM`, `~2:00`).

Track #5 of *Eppi Kettu seikkailee* — an acoustic instrumental centerpiece with:
  - **No tuba:** Low end carried by warm wooden **Sellobasso** (`gestate_string_spiccato_v1` cello)
    + velvety **Bassomarimba** (`gestate_marimba_v1`).
  - **Ultra-light percussion:** Feathery hand-drum (`gestate_membrane_v1`), whisper-soft brushes/wood
    (`gestate_living_drums_v1` without heavy kick/snare), and organic gourd taps (`gestate_guiro_v1`).
  - **Dual 9/8 feel:** Airy `3+3+3` slip-jig in A & C sections, playful `2+2+2+3` aksak bounce in B!
  - **Fresh storybook colors:** `gestate_windpipe_v1` breathy wooden flute, `gestate_ocarina_v1` duet,
    `gestate_pipe_organ_v1` (`v1.0.1` zero-hiss `chamber_portativ`), and `gestate_bronze_bell_v1`.

Usage:
  python3 tools/songs/build_sateenkaaritanssi.py --fresh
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

from engine.audio_io import read_audio_file, write_audio_file
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.project_io import export_project_outputs
from engine.wasm_synth_engine import WasmSynthEngine
from ui.server import StudioApp

PROJ_DIR = Path.home() / "super-studio-projects" / "sateenkaaritanssi"
BPM = 102.0
KEY = "F major"
TIME_SIG = "9/8"  # 4.5 quarter-beats = 9 eighth notes per bar (0.0, 0.5, ..., 4.0)
ALBUM_TITLE = "Eppi Kettu seikkailee"
BPB = 4.5


def _nt(sb: float, dur: float, pitch: int, vel: int = 72) -> dict[str, Any]:
    return {
        "start_beat": str(Decimal(str(round(sb, 4))).normalize()),
        "dur_beats": str(Decimal(str(round(dur, 4))).normalize()),
        "pitch": int(pitch),
        "velocity": int(vel),
    }


# ── Chord Voicings (F Major / D Minor / Bb Lydian) ───────────────────────────
CHORDS: dict[str, list[int]] = {
    "F":      [60, 65, 69],      # C4 F4 A4
    "Fadd9":  [60, 65, 67, 69],  # C4 F4 G4 A4
    "C":      [60, 64, 67],      # C4 E4 G4
    "C/E":    [60, 64, 67],      # C4 E4 G4 (bass E)
    "C7":     [58, 60, 64, 67],  # Bb3 C4 E4 G4
    "Dm":     [62, 65, 69],      # D4 F4 A4
    "Dm7":    [60, 62, 65, 69],  # C4 D4 F4 A4
    "Bb":     [58, 62, 65],      # Bb3 D4 F4
    "Bbmaj7": [58, 62, 65, 69],  # Bb3 D4 F4 A4
    "C/Bb":   [58, 64, 67],      # Bb3 E4 G4 (Bb Lydian shimmer!)
    "Gm":     [58, 62, 67],      # Bb3 D4 G4
    "Gm7":    [58, 62, 65, 67],  # Bb3 D4 F4 G4
    "Am":     [60, 64, 69],      # C4 E4 A4
    "Am7":    [60, 64, 67, 69],  # C4 E4 G4 A4
}

# Cello register (C2=36 .. A2=45) & Fifth (G2=43 .. E3=52)
CELLO_ROOT: dict[str, int] = {
    "F": 41, "Fadd9": 41, "C": 36, "C/E": 40, "C7": 36,
    "Dm": 38, "Dm7": 38, "Bb": 46, "Bbmaj7": 46, "C/Bb": 46,
    "Gm": 43, "Gm7": 43, "Am": 45, "Am7": 45,
}
CELLO_FIFTH: dict[str, int] = {
    "F": 48, "Fadd9": 48, "C": 43, "C/E": 43, "C7": 43,
    "Dm": 45, "Dm7": 45, "Bb": 41, "Bbmaj7": 41, "C/Bb": 48,
    "Gm": 50, "Gm7": 50, "Am": 52, "Am7": 52,
}

# Progressions (1 chord per 9/8 bar!)
PROG_INTRO = ["F", "Bb", "F", "C"]                                                  # 4 bars
PROG_A     = ["F", "C/E", "Dm", "Bb", "F", "Gm7", "C", "F"]                         # 8 bars (3+3+3)
PROG_B     = ["Dm", "Bb", "C", "Am", "Dm", "Bb", "Gm7", "C7"]                       # 8 bars (2+2+2+3 aksak!)
PROG_C     = ["Bbmaj7", "C/Bb", "Am7", "Dm7", "Bbmaj7", "Am7", "Gm7", "C"]          # 8 bars (Bb Lydian dream!)
PROG_AFIN  = ["F", "C/E", "Dm", "Bb", "F", "Gm7", "C", "Dm", "Bb", "C"]             # 10 bars (Grand dance!)
PROG_OUTRO = ["F", "Bbmaj7", "F", "Bbmaj7", "Fadd9", "F"]                           # 6 bars (Smiling home!)


# ── Low-End Pair (No Tuba!): Warm Chamber Cello + Deep Bass Marimba ──────────

def make_cello_98(prog: list[str], *, feel: str = "slip", outro: bool = False) -> list[dict[str, Any]]:
    """Warm acoustic chamber cello (`gestate_string_spiccato_v1`) replacing tuba cleanly."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * BPB
        r = CELLO_ROOT[ch]
        f = CELLO_FIFTH[ch]
        if outro and bar >= len(prog) - 2:
            if bar == len(prog) - 2:
                notes.append(_nt(b0 + 0.0, 2.8, r, 64))
                notes.append(_nt(b0 + 3.0, 1.4, f, 54))
            else:
                notes.append(_nt(b0 + 0.0, 4.3, r, 62))
            continue

        if feel == "slip":
            # 3 + 3 + 3 airy skipping cello bow strokes (beats 0.0, 1.5, 3.0)
            notes.append(_nt(b0 + 0.0, 1.25, r, 78))
            notes.append(_nt(b0 + 1.5, 1.20, f, 64))
            notes.append(_nt(b0 + 3.0, 0.85, r + 12 if r <= 41 else r, 66))
            notes.append(_nt(b0 + 4.0, 0.45, f, 54))
        elif feel == "aksak":
            # 2 + 2 + 2 + 3 lively bouncy forest dance! (0.0, 1.0, 2.0, 3.0)
            notes.append(_nt(b0 + 0.0, 0.85, r, 80))
            notes.append(_nt(b0 + 1.0, 0.80, f, 64))
            notes.append(_nt(b0 + 2.0, 0.85, r, 72))
            notes.append(_nt(b0 + 3.0, 1.25, f, 74))
        elif feel == "pastoral":
            # Wide singing legato cello floor for Bb Lydian C-section
            notes.append(_nt(b0 + 0.0, 2.85, r, 68))
            notes.append(_nt(b0 + 3.0, 1.40, f, 58))
    return notes


def make_bass_marimba_98(prog: list[str], *, feel: str = "slip", gentle: bool = False, outro: bool = False) -> list[dict[str, Any]]:
    """Deep velvety wooden bass marimba + warm mid-wood 9/8 ostinato."""
    notes: list[dict[str, Any]] = []
    v_lo = 66 if gentle else 76
    v_mid = 48 if gentle else 58
    for bar, ch in enumerate(prog):
        b0 = bar * BPB
        r = CELLO_ROOT[ch]
        r_hi = r + 12 if r < 48 else r
        tri = CHORDS[ch]
        if outro and bar == len(prog) - 1:
            notes.append(_nt(b0 + 0.0, 1.5, r, 64))
            notes.append(_nt(b0 + 0.5, 1.0, tri[0], 50))
            notes.append(_nt(b0 + 1.0, 1.2, tri[1], 52))
            notes.append(_nt(b0 + 1.5, 2.5, tri[2], 54))
            continue

        if feel == "slip":
            # 3+3+3 wooden pulse: deep root on 0.0, woody steps weaving on 0.5..4.0
            pat = [
                (0.0, r, v_lo), (0.5, tri[0], v_mid - 6), (1.0, tri[1], v_mid),
                (1.5, r_hi, v_mid + 6), (2.0, tri[2], v_mid - 4), (2.5, tri[1], v_mid - 6),
                (3.0, r, v_lo - 8), (3.5, tri[0], v_mid - 4), (4.0, tri[2], v_mid),
            ]
            for o, p, v in pat:
                notes.append(_nt(b0 + o, 0.48, p, v))
        elif feel == "aksak":
            # 2+2+2+3 wooden hopping steps!
            pat = [
                (0.0, r, v_lo), (0.5, tri[1], v_mid - 4),
                (1.0, r_hi, v_mid + 4), (1.5, tri[2], v_mid - 6),
                (2.0, r, v_lo - 6), (2.5, tri[0], v_mid - 4),
                (3.0, r_hi, v_mid + 6), (3.5, tri[1], v_mid - 4), (4.0, tri[2], v_mid),
            ]
            for o, p, v in pat:
                notes.append(_nt(b0 + o, 0.45, p, v))
        elif feel == "pastoral":
            # Sparse deep wooden hearth notes on 1, 4, 7
            notes.append(_nt(b0 + 0.0, 1.4, r, 62))
            notes.append(_nt(b0 + 1.5, 1.3, tri[1], 48))
            notes.append(_nt(b0 + 3.0, 1.3, tri[2], 50))
    return notes


def make_portativ_98(prog: list[str], *, feel: str = "slip", outro: bool = False) -> list[dict[str, Any]]:
    """Warm medieval/Nordic wooden chamber portativ organ (`gestate_pipe_organ_v1` v1.0.1 zero-hiss)."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * BPB
        tri = CHORDS[ch]
        if outro and bar == len(prog) - 1:
            for p in tri:
                notes.append(_nt(b0 + 0.0, 4.3, p, 56))
            continue

        if feel == "slip":
            for p in tri:
                notes.append(_nt(b0 + 0.0, 1.35, p, 58))
                notes.append(_nt(b0 + 1.5, 1.35, p, 50))
                notes.append(_nt(b0 + 3.0, 1.35, p, 54))
        elif feel == "aksak":
            for p in tri:
                notes.append(_nt(b0 + 0.0, 0.85, p, 58))
                notes.append(_nt(b0 + 2.0, 0.85, p, 52))
                notes.append(_nt(b0 + 3.0, 1.35, p, 56))
        elif feel == "pastoral":
            for p in tri:
                notes.append(_nt(b0 + 0.0, 4.35, p, 58))
    return notes


# ── Melodic Leads: Wooden Flute & Ceramic Ocarina Duet ───────────────────────

def make_flute_a_8b() -> list[dict[str, Any]]:
    """Joyful 8-bar 9/8 (3+3+3) wooden flute theme in F major — swirling sunlit clearing!"""
    # Chords: F | C/E | Dm | Bb | F | Gm7 | C | F
    seq = [
        # B1 (F): F5 A5 G5 | F5 C5 D5 | F5 - -
        (0.0, 0.5, 77, 78), (0.5, 0.5, 81, 82), (1.0, 0.5, 79, 76),
        (1.5, 0.5, 77, 78), (2.0, 0.5, 72, 72), (2.5, 0.5, 74, 74),
        (3.0, 1.25, 77, 80),
        # B2 (C/E): G5 A5 G5 | E5 C5 D5 | E5 - -
        (4.5, 0.5, 79, 78), (5.0, 0.5, 81, 82), (5.5, 0.5, 79, 76),
        (6.0, 0.5, 76, 78), (6.5, 0.5, 72, 72), (7.0, 0.5, 74, 74),
        (7.5, 1.25, 76, 78),
        # B3 (Dm): F5 E5 D5 | A5 G5 F5 | D5 - -
        (9.0, 0.5, 77, 78), (9.5, 0.5, 76, 74), (10.0, 0.5, 74, 74),
        (10.5, 0.5, 81, 82), (11.0, 0.5, 79, 76), (11.5, 0.5, 77, 76),
        (12.0, 1.25, 74, 76),
        # B4 (Bb): D5 F5 Bb5 | A5 G5 F5 | G5 - - (wait: Bb has Bb, D, F -> land on F5 or D5!)
        (13.5, 0.5, 74, 76), (14.0, 0.5, 77, 78), (14.5, 0.5, 82, 84),
        (15.0, 0.5, 81, 78), (15.5, 0.5, 79, 76), (16.0, 0.5, 77, 76),
        (16.5, 1.25, 74, 74),
        # B5 (F): C5 F5 A5 | C6 Bb5 A5 | F5 - -
        (18.0, 0.5, 72, 74), (18.5, 0.5, 77, 78), (19.0, 0.5, 81, 82),
        (19.5, 0.5, 84, 84), (20.0, 0.5, 82, 78), (20.5, 0.5, 81, 78),
        (21.0, 1.25, 77, 80),
        # B6 (Gm7): G5 A5 Bb5 | A5 G5 F5 | G5 - -
        (22.5, 0.5, 79, 78), (23.0, 0.5, 81, 80), (23.5, 0.5, 82, 82),
        (24.0, 0.5, 81, 78), (24.5, 0.5, 79, 76), (25.0, 0.5, 77, 74),
        (25.5, 1.25, 79, 78),
        # B7 (C): E5 G5 C6 | Bb5 A5 G5 | E5 F5 G5
        (27.0, 0.5, 76, 78), (27.5, 0.5, 79, 80), (28.0, 0.5, 84, 84),
        (28.5, 0.5, 82, 78), (29.0, 0.5, 81, 76), (29.5, 0.5, 79, 76),
        (30.0, 0.5, 76, 74), (30.5, 0.5, 77, 76), (31.0, 0.5, 79, 78),
        # B8 (F): A5 G5 F5 | C5 - - | (breath!)
        (31.5, 0.5, 81, 82), (32.0, 0.5, 79, 76), (32.5, 0.5, 77, 78),
        (33.0, 1.75, 77, 76),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_ocarina_a_answers_8b() -> list[dict[str, Any]]:
    """Playful ocarina replies & sweet 3rd/6th harmonies answering the flute in A."""
    seq = [
        # Echoes on bar ends (beats 3.5..4.4) + warm harmony on B5-B8!
        (3.5, 0.5, 81, 62), (4.0, 0.45, 84, 64),          # B1 tail sparkle
        (8.0, 0.5, 79, 62), (8.5, 0.45, 81, 64),          # B2 tail sparkle
        (16.5, 0.5, 77, 64), (17.0, 0.5, 81, 66), (17.5, 0.45, 82, 62),  # B4 bridge lift
        # Warm harmony duet on B7-B8
        (27.0, 0.5, 72, 64), (27.5, 0.5, 76, 66), (28.0, 0.5, 79, 68),
        (28.5, 1.25, 76, 64), (30.0, 1.25, 72, 64),
        (31.5, 0.5, 77, 68), (32.0, 0.5, 76, 64), (32.5, 0.5, 74, 64),
        (33.0, 1.75, 72, 66),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_flute_b_aksak_8b() -> list[dict[str, Any]]:
    """Cheeky 2+2+2+3 aksak forest hopping dance (squirrel & hedgehog!) over PROG_B."""
    # Chords: Dm | Bb | C | Am | Dm | Bb | Gm7 | C7
    # Aksak beats: 0.0 (2), 1.0 (2), 2.0 (2), 3.0 (3: 3.0, 3.5, 4.0)
    seq = [
        # B1 (Dm) — Flute call
        (0.0, 0.5, 74, 80), (0.5, 0.5, 77, 76),
        (1.0, 0.5, 81, 82), (1.5, 0.5, 79, 74),
        (2.0, 0.5, 77, 78), (2.5, 0.5, 76, 74),
        (3.0, 0.5, 74, 80), (3.5, 0.5, 77, 76), (4.0, 0.5, 74, 72),
        # B2 (Bb) — Flute rests while Ocarina answers! (just tiny pickup at 8.5)
        (8.5, 0.45, 77, 68),
        # B3 (C) — Flute call
        (9.0, 0.5, 79, 80), (9.5, 0.5, 84, 84),
        (10.0, 0.5, 81, 80), (10.5, 0.5, 79, 74),
        (11.0, 0.5, 76, 78), (11.5, 0.5, 77, 74),
        (12.0, 0.5, 79, 80), (12.5, 0.5, 76, 74), (13.0, 0.5, 72, 72),
        # B4 (Am) — Ocarina answers!
        # B5 (Dm) — Both dance!
        (18.0, 0.5, 74, 80), (18.5, 0.5, 77, 76),
        (19.0, 0.5, 81, 84), (19.5, 0.5, 82, 80),
        (20.0, 0.5, 81, 80), (20.5, 0.5, 79, 76),
        (21.0, 0.5, 77, 80), (21.5, 0.5, 76, 76), (22.0, 0.5, 74, 74),
        # B6 (Bb)
        (22.5, 0.5, 74, 78), (23.0, 0.5, 77, 78),
        (23.5, 0.5, 82, 84), (24.0, 0.5, 81, 78),
        (24.5, 0.5, 79, 78), (25.0, 0.5, 77, 74),
        (25.5, 0.5, 74, 78), (26.0, 0.5, 77, 76), (26.5, 0.5, 79, 74),
        # B7 (Gm7)
        (27.0, 0.5, 79, 80), (27.5, 0.5, 82, 82),
        (28.0, 0.5, 81, 80), (28.5, 0.5, 79, 76),
        (29.0, 0.5, 77, 78), (29.5, 0.5, 74, 74),
        (30.0, 0.5, 77, 80), (30.5, 0.5, 79, 78), (31.0, 0.5, 81, 76),
        # B8 (C7) — floating setup into Bb Lydian C!
        (31.5, 1.0, 79, 80), (32.5, 1.0, 76, 74), (33.5, 1.0, 79, 74),
        (34.5, 1.25, 81, 76),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_ocarina_b_aksak_8b() -> list[dict[str, Any]]:
    """Ocarina answering bars 2 & 4 in playful 2+2+2+3 aksak + harmonizing bars 5-8!"""
    seq = [
        # B2 (Bb): joyful answer!
        (4.5, 0.5, 77, 78), (5.0, 0.5, 82, 82),
        (5.5, 0.5, 81, 78), (6.0, 0.5, 77, 74),
        (6.5, 0.5, 74, 76), (7.0, 0.5, 77, 74),
        (7.5, 0.5, 82, 80), (8.0, 0.5, 81, 76), (8.5, 0.5, 77, 72),
        # B4 (Am): cheeky answer!
        (13.5, 0.5, 76, 78), (14.0, 0.5, 81, 82),
        (14.5, 0.5, 79, 78), (15.0, 0.5, 76, 74),
        (15.5, 0.5, 72, 76), (16.0, 0.5, 74, 74),
        (16.5, 0.5, 76, 80), (17.0, 0.5, 79, 76), (17.5, 0.5, 76, 72),
        # B6-B8 warm harmony replies
        (22.5, 1.0, 70, 64), (23.5, 1.0, 74, 66), (24.5, 1.0, 77, 68), (25.5, 1.3, 74, 64),
        (27.0, 1.0, 74, 66), (28.0, 1.0, 77, 68), (29.0, 1.0, 74, 64), (30.0, 1.3, 70, 64),
        (31.5, 1.0, 76, 68), (32.5, 1.0, 72, 64), (33.5, 1.0, 76, 66), (34.5, 1.25, 79, 68),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_ocarina_c_lydian_8b() -> list[dict[str, Any]]:
    """Dreamy, sunlit Bb-Lydian owl-sway solo (`Bbmaj7 | C/Bb | Am7 | Dm7 | Bbmaj7 | Am7 | Gm7 | C`)!"""
    # Notice E5 (76) over Bbmaj7 & C/Bb = magical bright Lydian #4!!
    seq = [
        # B1 (Bbmaj7): A5 - - | F5 G5 A5 | D5 - -
        (0.0, 1.4, 81, 74), (1.5, 0.5, 77, 68), (2.0, 0.5, 79, 70), (2.5, 0.5, 81, 74),
        (3.0, 1.4, 74, 70),
        # B2 (C/Bb — Bb Lydian sunbeam!): E5 - - | G5 A5 G5 | E5 - -
        (4.5, 1.4, 76, 76), (6.0, 0.5, 79, 72), (6.5, 0.5, 81, 76), (7.0, 0.5, 79, 72),
        (7.5, 1.4, 76, 72),
        # B3 (Am7): G5 - - | E5 G5 A5 | C6 - -
        (9.0, 1.4, 79, 74), (10.5, 0.5, 76, 70), (11.0, 0.5, 79, 72), (11.5, 0.5, 81, 76),
        (12.0, 1.4, 84, 78),
        # B4 (Dm7): A5 G5 F5 | D5 - - | (calm breath)
        (13.5, 0.5, 81, 74), (14.0, 0.5, 79, 70), (14.5, 0.5, 77, 72),
        (15.0, 2.2, 74, 68),
        # B5 (Bbmaj7): F5 G5 A5 | D6 C6 A5 | F5 - -
        (18.0, 0.5, 77, 72), (18.5, 0.5, 79, 74), (19.0, 0.5, 81, 76),
        (19.5, 0.5, 86, 78), (20.0, 0.5, 84, 74), (20.5, 0.5, 81, 74),
        (21.0, 1.4, 77, 72),
        # B6 (Am7): E5 G5 A5 | C6 A5 G5 | E5 - -
        (22.5, 0.5, 76, 72), (23.0, 0.5, 79, 74), (23.5, 0.5, 81, 76),
        (24.0, 0.5, 84, 78), (24.5, 0.5, 81, 74), (25.0, 0.5, 79, 72),
        (25.5, 1.4, 76, 70),
        # B7 (Gm7): D5 F5 G5 | Bb5 A5 G5 | F5 - -
        (27.0, 0.5, 74, 72), (27.5, 0.5, 77, 74), (28.0, 0.5, 79, 76),
        (28.5, 0.5, 82, 78), (29.0, 0.5, 81, 74), (29.5, 0.5, 79, 72),
        (30.0, 1.4, 77, 72),
        # B8 (C): G5 - - | A5 G5 E5 | C5 - - (inviting grand dance back!)
        (31.5, 1.4, 79, 74), (33.0, 0.5, 81, 74), (33.5, 0.5, 79, 72), (34.0, 0.5, 76, 72),
        (34.5, 1.25, 72, 70),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_flute_afin_10b() -> list[dict[str, Any]]:
    """Grand 10-bar joyful finale dance extending Theme A with a celebratory 2-bar tag!"""
    base = make_flute_a_8b()
    # Replace bar 8 cadence (sb >= 31.5) to pivot warmly to Dm (B8) -> Bb (B9) -> C (B10)!
    trimmed = [n for n in base if float(n["start_beat"]) < 31.5]
    tag = [
        # B8 (Dm): A5 G5 F5 | D5 F5 A5 | F5 - -
        (31.5, 0.5, 81, 82), (32.0, 0.5, 79, 76), (32.5, 0.5, 77, 78),
        (33.0, 0.5, 74, 76), (33.5, 0.5, 77, 78), (34.0, 0.5, 81, 82),
        (34.5, 1.25, 77, 78),
        # B9 (Bb): Bb5 A5 G5 | F5 D5 F5 | Bb5 - -
        (36.0, 0.5, 82, 84), (36.5, 0.5, 81, 78), (37.0, 0.5, 79, 76),
        (37.5, 0.5, 77, 78), (38.0, 0.5, 74, 74), (38.5, 0.5, 77, 78),
        (39.0, 1.25, 82, 82),
        # B10 (C): C6 Bb5 A5 | G5 A5 G5 | E5 F5 G5 (sweeping right into Outro F!)
        (40.5, 0.5, 84, 84), (41.0, 0.5, 82, 78), (41.5, 0.5, 81, 78),
        (42.0, 0.5, 79, 78), (42.5, 0.5, 81, 80), (43.0, 0.5, 79, 76),
        (43.5, 0.5, 76, 74), (44.0, 0.5, 77, 76), (44.5, 0.45, 79, 78),
    ]
    return trimmed + [_nt(sb, d, p, v) for sb, d, p, v in tag]


def make_ocarina_afin_10b() -> list[dict[str, Any]]:
    """Sweet 3rd/6th ocarina duet counter-melody lifting the 10-bar Finale!"""
    seq = [
        # B1-B4 gentle harmonic sparkles
        (0.0, 1.4, 72, 62), (1.5, 1.4, 77, 64), (3.0, 1.3, 81, 66),
        (4.5, 1.4, 76, 62), (6.0, 1.4, 79, 64), (7.5, 1.3, 72, 62),
        (9.0, 1.4, 74, 62), (10.5, 1.4, 77, 66), (12.0, 1.3, 81, 64),
        (13.5, 1.4, 77, 64), (15.0, 1.4, 74, 62), (16.5, 1.3, 77, 64),
        # B5-B10 lively singing harmony!
        (18.0, 0.5, 77, 68), (18.5, 0.5, 81, 70), (19.0, 0.5, 77, 66),
        (19.5, 1.4, 81, 70), (21.0, 1.3, 72, 66),
        (22.5, 1.4, 74, 66), (24.0, 1.4, 77, 68), (25.5, 1.3, 74, 66),
        (27.0, 1.4, 79, 68), (28.5, 1.4, 76, 66), (30.0, 1.3, 72, 66),
        (31.5, 1.4, 77, 70), (33.0, 1.4, 81, 72), (34.5, 1.3, 74, 68),
        (36.0, 1.4, 77, 72), (37.5, 1.4, 82, 74), (39.0, 1.3, 77, 70),
        (40.5, 1.4, 79, 72), (42.0, 1.4, 76, 68), (43.5, 1.3, 79, 70),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_flute_outro_6b() -> list[dict[str, Any]]:
    """Smiling 6-bar 9/8 farewell settling peacefully home on F5."""
    # PROG_OUTRO: F | Bbmaj7 | F | Bbmaj7 | Fadd9 | F
    seq = [
        (0.0, 1.4, 81, 74), (1.5, 0.5, 79, 68), (2.0, 0.5, 77, 70), (2.5, 0.5, 74, 68), (3.0, 1.4, 77, 70),
        (4.5, 1.4, 74, 70), (6.0, 0.5, 77, 68), (6.5, 0.5, 81, 72), (7.0, 0.5, 79, 68), (7.5, 1.4, 77, 68),
        (9.0, 1.4, 77, 70), (10.5, 1.4, 72, 66), (12.0, 1.4, 77, 68),
        (13.5, 1.4, 81, 70), (15.0, 1.4, 79, 66), (16.5, 1.4, 77, 66),
        (18.0, 1.4, 79, 68), (19.5, 1.4, 77, 66), (21.0, 1.4, 74, 64),
        (22.5, 4.2, 77, 68),  # warm smiling F5!
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


def make_bronze_bells_98(prog: list[str], *, sparse: bool = True, outro: bool = False) -> list[dict[str, Any]]:
    """Delicate sunlit bronze tubular chimes marking section turns & Bb Lydian sparkles."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b0 = bar * BPB
        tri = CHORDS[ch]
        hi = tri[-1] + 12
        if outro and bar == len(prog) - 1:
            notes.append(_nt(b0 + 0.0, 3.8, 89, 54))  # final F6 chime!
            continue
        if not sparse or bar % 2 == 0:
            notes.append(_nt(b0 + 0.0, 2.2, hi, 48 if sparse else 54))
        if not sparse and bar % 2 == 1:
            notes.append(_nt(b0 + 3.0, 1.4, tri[1] + 12, 42))
    return notes


# ── Ultra-Light Acoustic Percussion (Feathery Hand Drum + Whisper Brushes + Wood Guiro) ──

def make_hand_drum_98(bars: int, *, feel: str = "slip", fade_outro: bool = False) -> list[dict[str, Any]]:
    """Feather-light hand-drum / frame-drum taps (`gestate_membrane_v1`) in 9/8."""
    notes: list[dict[str, Any]] = []
    for bar in range(bars):
        if fade_outro and bar >= 2:
            break
        b0 = bar * BPB
        if feel == "slip":
            # Soft 3+3+3 frame-drum lilt (low F2=41 thumb, higher C3=48 & F3=53 finger taps)
            notes.append(_nt(b0 + 0.0, 0.35, 41, 52))
            notes.append(_nt(b0 + 1.0, 0.25, 53, 32))
            notes.append(_nt(b0 + 1.5, 0.30, 48, 42))
            notes.append(_nt(b0 + 3.0, 0.30, 48, 44))
            notes.append(_nt(b0 + 4.0, 0.25, 53, 34))
        elif feel == "aksak":
            # Playful 2+2+2+3 hand-drum bounce!
            notes.append(_nt(b0 + 0.0, 0.35, 41, 54))
            notes.append(_nt(b0 + 1.0, 0.25, 48, 42))
            notes.append(_nt(b0 + 2.0, 0.25, 41, 46))
            notes.append(_nt(b0 + 3.0, 0.30, 48, 48))
            notes.append(_nt(b0 + 4.0, 0.25, 53, 36))
    return notes


def make_whisper_brushes_98(bars: int, *, feel: str = "slip", fade_outro: bool = False) -> list[dict[str, Any]]:
    """Whisper-light acoustic brushes & wood cross-stick ONLY (zero heavy kick/snare!)."""
    notes: list[dict[str, Any]] = []
    for bar in range(bars):
        if fade_outro and bar >= 2:
            break
        b0 = bar * BPB
        # 40=Brush Sweep, 37=Cross-Stick, 44=Pedal Chick, 42=Closed Hat
        if feel == "slip":
            notes.append(_nt(b0 + 0.0, 0.65, 40, 38))
            notes.append(_nt(b0 + 1.5, 0.25, 37, 34))
            notes.append(_nt(b0 + 2.5, 0.25, 42, 24))
            notes.append(_nt(b0 + 3.0, 0.65, 40, 34))
            notes.append(_nt(b0 + 4.0, 0.25, 44, 24))
        elif feel == "aksak":
            notes.append(_nt(b0 + 0.0, 0.55, 40, 38))
            notes.append(_nt(b0 + 1.0, 0.25, 37, 34))
            notes.append(_nt(b0 + 2.0, 0.55, 40, 34))
            notes.append(_nt(b0 + 3.0, 0.25, 37, 38))
            notes.append(_nt(b0 + 4.0, 0.25, 42, 26))
    return notes


def make_gourd_guiro_98(bars: int, *, feel: str = "aksak") -> list[dict[str, Any]]:
    """Whisper-quiet organic wooden gourd taps & light scrapes (`gestate_guiro_v1`)."""
    notes: list[dict[str, Any]] = []
    for bar in range(bars):
        b0 = bar * BPB
        # 76=Wood Tap, 73=Short Guiro
        if feel == "aksak":
            notes.append(_nt(b0 + 1.0, 0.25, 76, 38))
            notes.append(_nt(b0 + 3.0, 0.45, 73, 34))
            notes.append(_nt(b0 + 4.0, 0.25, 76, 32))
        else:
            notes.append(_nt(b0 + 1.5, 0.25, 76, 34))
            notes.append(_nt(b0 + 3.0, 0.45, 73, 30))
    return notes


def _normalize_lufs_gentle(audio: np.ndarray, sr: int, target_lufs: float = -14.0) -> np.ndarray:
    arr = np.asarray(audio, dtype=np.float64)
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=1)
    rms = float(np.sqrt(np.mean(arr ** 2)))
    if rms < 1e-9:
        return arr.astype(np.float32)
    cur_db = 20.0 * np.log10(rms)
    gain = 10.0 ** ((target_lufs - 2.9 - cur_db) / 20.0)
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
    if fresh and PROJ_DIR.exists():
        shutil.rmtree(PROJ_DIR)
    PROJ_DIR.mkdir(parents=True, exist_ok=True)

    app = StudioApp(PROJ_DIR)
    app.runner.register_engine(WasmSynthEngine())
    g = app.graph

    # Metadata
    g.update_node("bpm", {"value": Decimal(str(int(BPM))), "unit": "BPM"}, name="Tempo (BPM)", label="Tempo (BPM)")
    g.update_node("key", {"value": KEY, "language": "en", "role": "key"}, name="Song Key", label="Song Key")

    def _set_tag_text(tag: str, name: str, val: str, role: str) -> None:
        n = g.get_tag_node(tag)
        if n is not None:
            g.update_node(n.id, {"value": val, "language": "fi", "role": role}, name=name, label=name)
        else:
            nn = g.create_node("text", {"value": val, "language": "fi", "role": role}, name=name, label=name)
            g.bind_tag(tag, nn.id)

    _set_tag_text("project.title", "Song Title", "Sateenkaaritanssi", "project_title")
    _set_tag_text("project.album", "Published Album", ALBUM_TITLE, "project_album")
    _set_tag_text(
        "project.notes",
        "Song Notes",
        "Instrumentaalinen 9/8 metsän juhlatanssi (F-duuri, 102 BPM): ei tuubaa (lämmin Sellobasso + Bassomarimba) ja höyhenenkevyt käsirumpu & harjakomppi. 3+3+3 & 2+2+2+3 aksak + Bb-lyydinen suvanto!",
        "project_notes",
    )

    def _find_or_create(kind: str, name: str, payload: dict[str, Any]) -> Any:
        for n in g.nodes(kind=kind):
            if (n.name or "").strip() == name:
                g.update_node(n.id, payload, name=name, label=name)
                return g.get(n.id)
        return g.create_node(kind, payload, name=name, label=name)

    def mk_wasm(name: str, role: str, cid: str, preset: str, knobs: dict[str, float]) -> str:
        return _find_or_create("voice", name, {
            "name": name,
            "role": "instrument",
            "caption": f"{name} ({role})",
            "engine_id": "wasm_synth",
            "model_ref": cid,
            "default_params": {"cartridge_id": cid, "preset": preset, "knobs": knobs},
        }).id

    # ── 1. Fresh Non-Tuba Acoustic Storybook Voices ──────────────────────────
    v_flute   = mk_wasm("Metsähuilu", "lead", "gestate_windpipe_v1", "breathy_flute",
                        {"reed_buzz": 0.08, "bore_res": 0.64, "room_mix": 0.42})
    v_oca     = mk_wasm("Sateenkaari-Okariina", "lead", "gestate_ocarina_v1", "clay_alto",
                        {"tone": 0.46, "breath": 0.24, "vibrato": 0.34, "scoop": 0.20, "space": 0.38})
    v_organ   = mk_wasm("Kamaripositiivi", "keys", "gestate_pipe_organ_v1", "chamber_portativ",
                        {"sub_16": 0.0, "mixture": 0.24, "reed": 0.0, "chiff": 0.48, "cathedral": 0.24})
    v_cello   = mk_wasm("Sellobasso", "bass", "gestate_string_spiccato_v1", "heavy_cello_marcato",
                        {"bite": 0.30, "tight": 0.56, "section_amt": 0.48, "tone": 0.26, "hall": 0.32})
    v_bmar    = mk_wasm("Bassomarimba", "keys", "gestate_marimba_v1", "warm_marimba",
                        {"material": 0.06, "mallet_hard": 0.28, "decay_knob": 0.62, "room_mix": 0.22})
    v_bell    = mk_wasm("Kultakello", "bells", "gestate_bronze_bell_v1", "tubular_chime",
                        {"shimmer": 0.26, "decay_knob": 0.60, "strike_bright": 0.46, "room_mix": 0.32})
    v_hand    = mk_wasm("Metsän Käsirumpu", "perc", "gestate_membrane_v1", "tight_bongo",
                        {"kettle_tune": 0.42, "skin_decay": 0.38, "stick_snap": 0.46, "room_mix": 0.22})
    v_brushes = mk_wasm("Kevyt Harjakomppi", "drums", "gestate_living_drums_v1", "noir_brushes_wood",
                        {"morph": 0.08, "snare_buzz": 0.06, "kit_tune": 0.56, "tightness": 0.62, "room_tape": 0.20})
    v_guiro   = mk_wasm("Puugüiro", "perc", "gestate_guiro_v1", "cuban_gourd",
                        {"teeth": 0.48, "gourd": 0.66, "metal": 0.06, "length": 0.42, "room": 0.18})

    # ── 2. Phrases & Fast Local WASM Rendering ───────────────────────────────
    def mk_ph(name: str, bars: int, notes: list[dict[str, Any]]) -> str:
        return _find_or_create("phrase", name, {
            "name": name,
            "length_bars": str(bars),
            "time_sig": TIME_SIG,
            "notes": notes,
            "lyrics_text": "",
            "language": "",
        }).id

    def ren(pid: str, vid: str, seed: int, sec: str) -> str:
        res = app.command_render({"phrase_id": pid, "voice_id": vid, "seed": seed, "section_name": sec})
        return str(res["node"]["id"])

    print("=== 1. Rendering Sateenkaaritanssi 9/8 acoustic ensemble ===")
    # Cello Bass
    r_cel_a   = ren(mk_ph("Sellobasso · A", 8, make_cello_98(PROG_A, feel="slip")), v_cello, 101, "cel_a")
    r_cel_b   = ren(mk_ph("Sellobasso · B (Aksak)", 8, make_cello_98(PROG_B, feel="aksak")), v_cello, 102, "cel_b")
    r_cel_c   = ren(mk_ph("Sellobasso · C (Lyydinen)", 8, make_cello_98(PROG_C, feel="pastoral")), v_cello, 103, "cel_c")
    r_cel_af  = ren(mk_ph("Sellobasso · Finaali", 10, make_cello_98(PROG_AFIN, feel="slip")), v_cello, 104, "cel_af")
    r_cel_out = ren(mk_ph("Sellobasso · Outro", 6, make_cello_98(PROG_OUTRO, feel="slip", outro=True)), v_cello, 105, "cel_out")

    # Bass Marimba
    r_bm_in   = ren(mk_ph("Bassomarimba · Intro", 4, make_bass_marimba_98(PROG_INTRO, feel="slip", gentle=True)), v_bmar, 111, "bm_in")
    r_bm_a    = ren(mk_ph("Bassomarimba · A", 8, make_bass_marimba_98(PROG_A, feel="slip")), v_bmar, 112, "bm_a")
    r_bm_b    = ren(mk_ph("Bassomarimba · B (Aksak)", 8, make_bass_marimba_98(PROG_B, feel="aksak")), v_bmar, 113, "bm_b")
    r_bm_c    = ren(mk_ph("Bassomarimba · C", 8, make_bass_marimba_98(PROG_C, feel="pastoral", gentle=True)), v_bmar, 114, "bm_c")
    r_bm_af   = ren(mk_ph("Bassomarimba · Finaali", 10, make_bass_marimba_98(PROG_AFIN, feel="slip")), v_bmar, 115, "bm_af")
    r_bm_out  = ren(mk_ph("Bassomarimba · Outro", 6, make_bass_marimba_98(PROG_OUTRO, feel="slip", gentle=True, outro=True)), v_bmar, 116, "bm_out")

    # Chamber Portativ Organ
    r_org_in  = ren(mk_ph("Kamaripositiivi · Intro", 4, make_portativ_98(PROG_INTRO, feel="slip")), v_organ, 121, "org_in")
    r_org_a   = ren(mk_ph("Kamaripositiivi · A", 8, make_portativ_98(PROG_A, feel="slip")), v_organ, 122, "org_a")
    r_org_b   = ren(mk_ph("Kamaripositiivi · B", 8, make_portativ_98(PROG_B, feel="aksak")), v_organ, 123, "org_b")
    r_org_c   = ren(mk_ph("Kamaripositiivi · C (Lyydinen)", 8, make_portativ_98(PROG_C, feel="pastoral")), v_organ, 124, "org_c")
    r_org_af  = ren(mk_ph("Kamaripositiivi · Finaali", 10, make_portativ_98(PROG_AFIN, feel="slip")), v_organ, 125, "org_af")
    r_org_out = ren(mk_ph("Kamaripositiivi · Outro", 6, make_portativ_98(PROG_OUTRO, feel="pastoral", outro=True)), v_organ, 126, "org_out")

    # Wooden Flute & Ocarina Leads
    r_flu_a   = ren(mk_ph("Metsähuilu · A", 8, make_flute_a_8b()), v_flute, 131, "flu_a")
    r_flu_b   = ren(mk_ph("Metsähuilu · B (Aksak)", 8, make_flute_b_aksak_8b()), v_flute, 132, "flu_b")
    r_flu_af  = ren(mk_ph("Metsähuilu · Finaali", 10, make_flute_afin_10b()), v_flute, 133, "flu_af")
    r_flu_out = ren(mk_ph("Metsähuilu · Outro", 6, make_flute_outro_6b()), v_flute, 134, "flu_out")

    r_oca_a   = ren(mk_ph("Okariina · A Vastaukset", 8, make_ocarina_a_answers_8b()), v_oca, 141, "oca_a")
    r_oca_b   = ren(mk_ph("Okariina · B (Aksak)", 8, make_ocarina_b_aksak_8b()), v_oca, 142, "oca_b")
    r_oca_c   = ren(mk_ph("Okariina · C (Lyydinen)", 8, make_ocarina_c_lydian_8b()), v_oca, 143, "oca_c")
    r_oca_af  = ren(mk_ph("Okariina · Finaali Duetto", 10, make_ocarina_afin_10b()), v_oca, 144, "oca_af")

    # Bronze Bells
    r_bel_in  = ren(mk_ph("Kultakello · Intro", 4, make_bronze_bells_98(PROG_INTRO, sparse=True)), v_bell, 151, "bel_in")
    r_bel_c   = ren(mk_ph("Kultakello · C (Lyydinen)", 8, make_bronze_bells_98(PROG_C, sparse=False)), v_bell, 152, "bel_c")
    r_bel_af  = ren(mk_ph("Kultakello · Finaali", 10, make_bronze_bells_98(PROG_AFIN, sparse=True)), v_bell, 153, "bel_af")
    r_bel_out = ren(mk_ph("Kultakello · Outro", 6, make_bronze_bells_98(PROG_OUTRO, sparse=True, outro=True)), v_bell, 154, "bel_out")

    # Ultra-Light Percussion
    r_hnd_a   = ren(mk_ph("Käsirumpu · A", 8, make_hand_drum_98(8, feel="slip")), v_hand, 161, "hnd_a")
    r_hnd_b   = ren(mk_ph("Käsirumpu · B (Aksak)", 8, make_hand_drum_98(8, feel="aksak")), v_hand, 162, "hnd_b")
    r_hnd_af  = ren(mk_ph("Käsirumpu · Finaali", 10, make_hand_drum_98(10, feel="slip")), v_hand, 163, "hnd_af")
    r_hnd_out = ren(mk_ph("Käsirumpu · Outro", 6, make_hand_drum_98(6, feel="slip", fade_outro=True)), v_hand, 164, "hnd_out")

    r_br_a    = ren(mk_ph("Harjakomppi · A", 8, make_whisper_brushes_98(8, feel="slip")), v_brushes, 171, "br_a")
    r_br_b    = ren(mk_ph("Harjakomppi · B (Aksak)", 8, make_whisper_brushes_98(8, feel="aksak")), v_brushes, 172, "br_b")
    r_br_af   = ren(mk_ph("Harjakomppi · Finaali", 10, make_whisper_brushes_98(10, feel="slip")), v_brushes, 173, "br_af")
    r_br_out  = ren(mk_ph("Harjakomppi · Outro", 6, make_whisper_brushes_98(6, feel="slip", fade_outro=True)), v_brushes, 174, "br_out")

    r_gui_b   = ren(mk_ph("Puugüiro · B (Aksak)", 8, make_gourd_guiro_98(8, feel="aksak")), v_guiro, 181, "gui_b")
    r_gui_af  = ren(mk_ph("Puugüiro · Finaali", 10, make_gourd_guiro_98(10, feel="slip")), v_guiro, 182, "gui_af")

    # ── 3. Mixer Setup ───────────────────────────────────────────────────────
    fx_lead = _find_or_create("fx_chain", "Lead Warm FX", {
        "preset": "acoustic_lead",
        "modules": [
            {"type": "hpf", "freq_hz": 200, "enabled": True},
            {"type": "eq3", "low_db": -1.0, "mid_db": -1.5, "high_db": -3.0, "enabled": True},
        ],
    }).id
    fx_acc = _find_or_create("fx_chain", "Acoustic Clean FX", {
        "preset": "acoustic_clean",
        "modules": [
            {"type": "hpf", "freq_hz": 120, "enabled": True},
            {"type": "eq3", "low_db": -1.0, "mid_db": 0.0, "high_db": 0.5, "enabled": True},
        ],
    }).id
    fx_cello = _find_or_create("fx_chain", "Cello Bass FX", {
        "preset": "bass_warm",
        "modules": [
            {"type": "hpf", "freq_hz": 42, "enabled": True},
            {"type": "eq3", "low_db": 1.5, "mid_db": 1.0, "high_db": -2.5, "enabled": True},
            {"type": "comp", "threshold_db": -18.0, "ratio": 2.5, "attack_ms": 14.0, "release_ms": 160.0, "enabled": True},
        ],
    }).id
    fx_room = _find_or_create("fx_chain", "Forest Hall FX", {
        "preset": "studio_room_send", "modules": list(FX_ROLE_PRESETS["studio_room_send"]),
    }).id
    fx_master = _find_or_create("fx_chain", "Dance Master FX", {
        "preset": "master", "modules": list(FX_ROLE_PRESETS["master"]),
    }).id

    ch_room = _find_or_create("mix_channel", "Forest Room", {
        "name": "Forest Room", "channel_key": "room",
        "gain_db": Decimal("-2.5"), "pan": Decimal("0"),
        "mute": False, "solo": False, "fx": [], "sends": [], "placements": [],
        "fx_chain_node_id": fx_room,
    })

    ch_specs: list[tuple[str, str, float, float, str | None, float | None]] = [
        ("flute",   "Metsähuilu",           -10.5, -0.22, fx_lead,  -11.0),
        ("ocarina", "Sateenkaari-Okariina", -8.0,   0.26, fx_lead,  -11.0),
        ("organ",   "Kamaripositiivi",      -5.0,  -0.14, fx_acc,   -14.0),
        ("bmar",    "Bassomarimba",         -1.5,   0.32, None,     -15.0),
        ("cello",   "Sellobasso",            1.5,  -0.08, fx_cello, -18.0),
        ("bell",    "Kultakello",           -8.5,   0.36, fx_acc,   -10.0),
        ("hand",    "Metsän Käsirumpu",     -4.0,   0.12, None,     -16.0),
        ("brushes", "Kevyt Harjakomppi",    -5.0,  -0.14, None,     -18.0),
        ("guiro",   "Puugüiro",             -8.0,   0.38, fx_acc,   -15.0),
    ]
    cids: list[str] = []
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
    cids.append(ch_room.id)

    mb = g.get("mix_master")
    mb_pl = mb.payload_copy()
    mb_pl["channel_ids"] = cids
    mb_pl["target_lufs"] = Decimal("-14")
    mb_pl["fx_chain_node_id"] = fx_master
    g.update_node("mix_master", mb_pl, name=mb.name, label=mb.label)

    # ── 4. 44-Bar 9/8 Track Arrangement (198 beats = ~1:58) ──────────────────
    clips: list[dict[str, Any]] = []
    cid_i = 0

    def add_clip(rid: str, ch: str, sb: float, gain_db: float = 0.0, fi: float = 0.01, fo: float = 0.06) -> None:
        nonlocal cid_i
        cid_i += 1
        clips.append({
            "clip_id": f"clip_st_{cid_i:03d}",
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

    # 1. Intro (B1–B4, b0..18): Marimba + Portativ + Bells (no drums yet!)
    add_clip(r_bm_in,  "bmar", 0.0)
    add_clip(r_org_in, "organ", 0.0)
    add_clip(r_bel_in, "bell", 0.0)

    # 2. A · Sateenkaaritanssi (B5–B12, b18..54): 3+3+3 slip-jig!
    add_clip(r_flu_a, "flute", 18.0)
    add_clip(r_oca_a, "ocarina", 18.0)
    add_clip(r_org_a, "organ", 18.0)
    add_clip(r_bm_a,  "bmar", 18.0)
    add_clip(r_cel_a, "cello", 18.0)
    add_clip(r_hnd_a, "hand", 18.0)
    add_clip(r_br_a,  "brushes", 18.0)

    # 3. B · Oravan ja siilin hyppely (B13–B20, b54..90): Playful 2+2+2+3 aksak!
    add_clip(r_flu_b, "flute", 54.0)
    add_clip(r_oca_b, "ocarina", 54.0)
    add_clip(r_org_b, "organ", 54.0)
    add_clip(r_bm_b,  "bmar", 54.0)
    add_clip(r_cel_b, "cello", 54.0)
    add_clip(r_hnd_b, "hand", 54.0)
    add_clip(r_br_b,  "brushes", 54.0)
    add_clip(r_gui_b, "guiro", 54.0)

    # 4. C · Pöllön aurinkokeinu (B21–B28, b90..126): Bb Lydian calm — ALL drums drop out!
    add_clip(r_oca_c, "ocarina", 90.0, gain_db=0.8)
    add_clip(r_org_c, "organ", 90.0)
    add_clip(r_bm_c,  "bmar", 90.0)
    add_clip(r_cel_c, "cello", 90.0)
    add_clip(r_bel_c, "bell", 90.0)

    # 5. A' · Koko metsän juhla (B29–B38, b126..171): Full joyful flute + ocarina duet!
    add_clip(r_flu_af, "flute", 126.0)
    add_clip(r_oca_af, "ocarina", 126.0)
    add_clip(r_org_af, "organ", 126.0)
    add_clip(r_bm_af,  "bmar", 126.0)
    add_clip(r_cel_af, "cello", 126.0)
    add_clip(r_bel_af, "bell", 126.0)
    add_clip(r_hnd_af, "hand", 126.0)
    add_clip(r_br_af,  "brushes", 126.0)
    add_clip(r_gui_af, "guiro", 126.0)

    # 6. Outro · Hymyilevä polku (B39–B44, b171..198): Drums fade out B41, gentle ritardando!
    add_clip(r_flu_out, "flute", 171.0, fo=0.8)
    add_clip(r_org_out, "organ", 171.0, fo=0.9)
    add_clip(r_bm_out,  "bmar", 171.0, fo=0.8)
    add_clip(r_cel_out, "cello", 171.0, gain_db=-1.5, fo=0.9)
    add_clip(r_bel_out, "bell", 171.0, fo=0.8)
    add_clip(r_hnd_out, "hand", 171.0, fo=0.5)
    add_clip(r_br_out,  "brushes", 171.0, fo=0.5)

    c_rit = _find_or_create("curve", "Outro 9/8 Ritardando", {
        "points": [
            {"beat": Decimal("0"), "value": Decimal("102")},
            {"beat": Decimal("4.5"), "value": Decimal("96")},
            {"beat": Decimal("9"), "value": Decimal("88")},
            {"beat": Decimal("13.5"), "value": Decimal("80")},
        ],
        "length_beats": Decimal("13.5"),
        "min_val": Decimal("60"),
        "max_val": Decimal("130"),
        "unit": "BPM",
    })

    lanes = [
        {"lane_id": "lane_flute",   "label": "Metsähuilu",           "default_channel": "flute",   "default_voice_id": v_flute},
        {"lane_id": "lane_ocarina", "label": "Sateenkaari-Okariina", "default_channel": "ocarina", "default_voice_id": v_oca},
        {"lane_id": "lane_organ",   "label": "Kamaripositiivi",      "default_channel": "organ",   "default_voice_id": v_organ},
        {"lane_id": "lane_bmar",    "label": "Bassomarimba",         "default_channel": "bmar",    "default_voice_id": v_bmar},
        {"lane_id": "lane_cello",   "label": "Sellobasso",           "default_channel": "cello",   "default_voice_id": v_cello},
        {"lane_id": "lane_bell",    "label": "Kultakello",           "default_channel": "bell",    "default_voice_id": v_bell},
        {"lane_id": "lane_hand",    "label": "Metsän Käsirumpu",     "default_channel": "hand",    "default_voice_id": v_hand},
        {"lane_id": "lane_brushes", "label": "Kevyt Harjakomppi",    "default_channel": "brushes", "default_voice_id": v_brushes},
        {"lane_id": "lane_guiro",   "label": "Puugüiro",             "default_channel": "guiro",   "default_voice_id": v_guiro},
        {"lane_id": "lane_auto",    "label": "Automation",           "default_channel": "master"},
    ]

    markers = [
        {"beat": Decimal("0"),   "label": "Intro · Niitty aukenee"},
        {"beat": Decimal("18"),  "label": "A · Sateenkaaritanssi (3+3+3)"},
        {"beat": Decimal("54"),  "label": "B · Oravan ja siilin hyppely (2+2+2+3)"},
        {"beat": Decimal("90"),  "label": "C · Pöllön aurinkokeinu (Bb-lyydinen)"},
        {"beat": Decimal("126"), "label": "A' · Koko metsän juhla"},
        {"beat": Decimal("171"), "label": "Outro · Hymyilevä polku"},
    ]

    track_payload = {
        "name": "Sateenkaaritanssi — Main Arrangement",
        "length_bars": 44,
        "time_sig": TIME_SIG,
        "lanes": lanes,
        "clips": clips,
        "markers": markers,
        "automations": [
            {
                "auto_id": "auto_st_rit",
                "curve_node_id": c_rit.id,
                "channel": "master",
                "param": "bpm",
                "start_beat": Decimal("184.5"),
                "duration_beats": Decimal("13.5"),
            }
        ],
    }
    if g.get("track_song") is not None:
        g.update_node("track_song", track_payload, name="Sateenkaaritanssi — Main Arrangement")
    else:
        g.create_node("track", track_payload, name="Sateenkaaritanssi — Main Arrangement", node_id="track_song")
        g.bind_tag("project.track", "track_song")

    # Prune unused starter realizations so Stale == 0
    used_r = {c.get("realization_id") for c in clips} | {c.get("source_node_id") for c in clips}
    for rn in list(g.nodes(kind="realization")):
        if rn.id not in used_r:
            g.delete_node(rn.id)
    app._save()

    # ── 5. Bounce & Master WAV + 320k MP3 (-14.0 LUFS) ───────────────────────
    print("=== 2. Bouncing Sateenkaaritanssi WAV + 320k MP3 ===")
    wav_out = PROJ_DIR / "sateenkaaritanssi.wav"
    mp3_out = PROJ_DIR / "sateenkaaritanssi.mp3"
    export_project_outputs(PROJ_DIR, g, app.runner, mode="wav", track_id="track_song", mixer_id="mix_master", out_path=wav_out)
    audio, sr = read_audio_file(wav_out)
    master = _normalize_lufs_gentle(audio, sr, target_lufs=-14.0)
    write_audio_file(wav_out, master, sr)
    _export_mp3(wav_out, mp3_out, "Sateenkaaritanssi (Metsän juhla)", ALBUM_TITLE)
    print(f"  Master: {mp3_out} ({len(master)/sr:.1f}s)")
    print("=== DONE! ===")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true")
    args = ap.parse_args()
    build_song(fresh=args.fresh)


if __name__ == "__main__":
    main()
