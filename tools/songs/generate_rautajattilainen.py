#!/usr/bin/env python3
"""Generate *"Rautajättiläinen"* — a 56-bar (~2:50) cinematic Nordic iron-giant symphony in D minor.

Built around Henri's sound-world in `/home/henri/super-studio-projects/rautajattilainen`:
  - `gestate_monolith_bell_v1` — Deep glacial Iron Anvil / Titanic Ice Hull & Sci-Fi Monolith steps
  - `gestate_hull_tear_v1`     — Native stereo Bowed Sheet Metal & Titanic Hull Tear tension swells
  - `gestate_stepper_v1`       — Fragile high-register NEMA-17 mechanical-heart theme (in D minor!)
  - `gestate_erhu_v1`          — Weeping solo Erhu soul melody (entering cleanly in the B-section)
  - `gestate_epiano_v1`        — Warm velvet Rhodes chords humanizing the cold steel
  - `gestate_stereopad_v1`     — Vast Nordic twilight stereo sky pad
  - `gestate_membrane_v1`      — Seismic Sub Boom & War Tom iron footsteps
  - `gestate_cymbal_plate_v1`  — B20 bronze metallic swells & climax crashes
  - `gestate_bronze_bell_v1`   — High frozen ice-bell shimmer droplets
  - Studio Mixer with dedicated WASM FX (`Shimmer Hall`, `Tape Memory 5s`, `Chalk Bow`) & latched outro fade.

Usage:
  python3 tools/songs/generate_rautajattilainen.py ~/super-studio-projects/rautajattilainen --render --bounce
"""
from __future__ import annotations

import argparse
from decimal import Decimal
from pathlib import Path
import shutil
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import ProvenanceGraph
from engine.protocol import AudioEngine, GuideSynthEngine
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("82")
KEY = "D minor"


# ── Pure Musical Composition Helpers (D Minor / D Harmonic Minor) ────────

def _nt(sb: float, dur: float, pitch: int, vel: int = 92, shells: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    if shells:
        d["shells"] = shells
    return d


# 1) Monolith Bell — Colossal Iron Steps (`Dm | Bb | F | A`, 2 bars per chord = 8 beats)
def _monolith_intro_8bar() -> list[dict[str, Any]]:
    """Act I: Three lone colossal iron tolls separated by vast cold silence."""
    return [
        _nt(0.0, 6.0, 26, 108),   # D1 (36.7 Hz + 18/26 Hz sub!)
        _nt(0.03, 6.0, 38, 66),   # D2 octave steel shimmer
        _nt(16.0, 6.0, 34, 102),  # Bb1
        _nt(24.0, 6.0, 33, 106),  # A1
    ]


def _monolith_march_8bar() -> list[dict[str, Any]]:
    """Act II/III: Heavy relentless D minor giant march (`Dm | Bb | F | A`)."""
    return [
        _nt(0.0, 6.0, 26, 114),   # D1
        _nt(0.02, 5.5, 38, 68),   # D2
        _nt(6.0, 2.0, 33, 66),    # quiet pickup step A1
        _nt(8.0, 6.0, 34, 110),   # Bb1
        _nt(14.0, 2.0, 33, 62),   # passing step A1
        _nt(16.0, 6.0, 29, 112),  # F1
        _nt(22.0, 2.0, 31, 64),   # G1
        _nt(24.0, 6.0, 33, 116),  # A1
        _nt(24.03, 5.5, 40, 64),  # E2 hollow fifth ring
    ]


def _monolith_storm_8bar() -> list[dict[str, Any]]:
    """Act V: Titanic Ice Hull impact return — colossal staggered steel clusters."""
    return [
        # Bar 1: Titanic collision tritone-tinged impact!
        _nt(0.0, 6.0, 26, 122),   # D1
        _nt(0.03, 5.5, 33, 86),   # A1
        _nt(0.07, 4.5, 32, 62),   # Ab1 brief cold metallic bite!
        _nt(4.0, 3.5, 38, 82),    # D2 heavy follow-step
        # Bar 3: Bb
        _nt(8.0, 6.0, 34, 116),   # Bb1
        _nt(8.03, 5.5, 41, 74),   # F2
        _nt(12.0, 3.5, 34, 84),   # Bb1
        # Bar 5: F
        _nt(16.0, 6.0, 29, 116),  # F1
        _nt(16.03, 5.5, 36, 74),  # C2
        _nt(20.0, 3.5, 33, 82),   # A1
        # Bar 7: A
        _nt(24.0, 6.0, 33, 120),  # A1
        _nt(24.03, 5.5, 40, 78),  # E2
        _nt(28.0, 3.5, 33, 92),   # A1
        _nt(30.0, 2.0, 37, 74),   # C#2 leading tone into Finale!
    ]


def _monolith_finale_8bar() -> list[dict[str, Any]]:
    """Act VI: Heroic-tragic `Bb | C | Dm | A | Bb | Gm | A7sus4 | A7` iron tolls."""
    roots = [
        (0.0, 34, 41),   # Bb
        (4.0, 36, 43),   # C
        (8.0, 26, 38),   # Dm (deep D1!)
        (12.0, 33, 40),  # A
        (16.0, 34, 41),  # Bb
        (20.0, 31, 38),  # Gm
        (24.0, 33, 38),  # A7sus4
        (28.0, 33, 40),  # A7
    ]
    out: list[dict[str, Any]] = []
    for sb, r, hi in roots:
        out.append(_nt(sb, 3.8, r, 114))
        out.append(_nt(sb + 0.03, 3.5, hi, 72))
    return out


def _monolith_outro_8bar() -> list[dict[str, Any]]:
    """Act VII: Two final solemn D1 tolls fading into endless Tape Memory."""
    return [
        _nt(0.0, 7.5, 26, 106),   # D1
        _nt(0.04, 6.5, 38, 62),   # D2
        _nt(16.0, 7.5, 26, 86),   # final fading D1
    ]


# 2) Bowed Sheet Metal & Titanic Hull Tear (`gestate_hull_tear_v1`)
def _hull_intro_8bar() -> list[dict[str, Any]]:
    """Act I: Eerie freezing steel breath awakening in D minor."""
    return [
        _nt(0.0, 15.2, 26, 86),   # D1 long breath
        _nt(2.0, 13.0, 33, 62),   # A1 fifth shimmer
        _nt(16.0, 7.5, 34, 82),   # Bb1
        _nt(24.0, 7.5, 33, 86),   # A1
    ]


def _hull_march_8bar() -> list[dict[str, Any]]:
    """Act II/III: Sustained bowed steel backing `Dm | Bb | F | A`."""
    return [
        _nt(0.0, 7.6, 26, 84),    _nt(0.5, 7.0, 33, 58),  # Dm
        _nt(8.0, 7.6, 34, 82),    _nt(8.5, 7.0, 41, 56),  # Bb
        _nt(16.0, 7.6, 29, 82),   _nt(16.5, 7.0, 36, 56), # F
        _nt(24.0, 7.6, 33, 86),   _nt(24.5, 7.0, 40, 60), # A
    ]


def _hull_storm_8bar() -> list[dict[str, Any]]:
    """Act V: Full Titanic Hull Tear pressure swells under the Iron Storm."""
    return [
        _nt(0.0, 7.6, 26, 98),    _nt(0.4, 6.8, 32, 62),  # D1 + Ab1 tension groan -> resolves!
        _nt(8.0, 7.6, 34, 92),    _nt(8.5, 7.0, 41, 64),  # Bb
        _nt(16.0, 7.6, 29, 92),   _nt(16.5, 7.0, 36, 64), # F
        _nt(24.0, 7.6, 33, 98),   _nt(24.5, 7.0, 37, 68), # A + C#2 dramatic pull
    ]


def _hull_finale_8bar() -> list[dict[str, Any]]:
    """Act VI: Wide bowed sheet-metal swells under `Bb | C | Dm | A | Bb | Gm | A`."""
    return [
        _nt(0.0, 3.8, 34, 88),
        _nt(4.0, 3.8, 36, 88),
        _nt(8.0, 3.8, 26, 94),    _nt(8.2, 3.5, 38, 62),
        _nt(12.0, 3.8, 33, 90),
        _nt(16.0, 3.8, 34, 88),
        _nt(20.0, 3.8, 31, 88),
        _nt(24.0, 7.6, 33, 92),   _nt(24.5, 7.0, 40, 64),
    ]


def _hull_outro_8bar() -> list[dict[str, Any]]:
    """Act VII: One final long fading D1+A1 bowed steel sigh."""
    return [
        _nt(0.0, 18.0, 26, 78),
        _nt(1.5, 16.0, 33, 52),
    ]


# 3) NEMA-17 Stepper Motor — The Iron Giant's Fragile Mechanical Heart!
def _nema_intro_whisper_4bar() -> list[dict[str, Any]]:
    """Act I (Bars 5–8): Tentative, fragile servo-heart motif awakening in upper D minor."""
    return [
        _nt(0.0, 1.4, 81, 68),    # A5
        _nt(1.5, 0.5, 77, 62),    # F5
        _nt(2.0, 1.0, 76, 66),    # E5
        _nt(3.0, 2.5, 74, 70),    # D5
        _nt(8.0, 1.4, 77, 64),    # F5
        _nt(9.5, 0.5, 79, 66),    # G5
        _nt(10.0, 2.0, 81, 72),   # A5
        _nt(12.0, 3.0, 76, 64),   # E5 (open question)
    ]


def _nema_heart_a1_8bar() -> list[dict[str, Any]]:
    """Act II: Iconic 8-bar D-minor mechanical-heart theme (`Dm | Bb | F | A`)."""
    return [
        # Dm (0..8)
        _nt(0.0, 1.4, 81, 84),    # A5
        _nt(1.5, 0.45, 77, 76),   # F5
        _nt(2.0, 0.95, 76, 80),   # E5
        _nt(3.0, 1.0, 74, 82),    # D5
        _nt(4.0, 1.4, 77, 78),    # F5
        _nt(5.5, 0.45, 79, 80),   # G5
        _nt(6.0, 1.8, 81, 86),    # A5
        # Bb (8..16)
        _nt(8.0, 1.4, 82, 86),    # Bb5
        _nt(9.5, 0.45, 81, 78),   # A5
        _nt(10.0, 0.95, 79, 80),  # G5
        _nt(11.0, 1.0, 77, 82),   # F5
        _nt(12.0, 1.4, 79, 78),   # G5
        _nt(13.5, 0.45, 77, 74),  # F5
        _nt(14.0, 1.8, 74, 80),   # D5
        # F (16..24)
        _nt(16.0, 1.4, 84, 88),   # C6
        _nt(17.5, 0.45, 81, 80),  # A5
        _nt(18.0, 0.95, 79, 82),  # G5
        _nt(19.0, 1.0, 77, 84),   # F5
        _nt(20.0, 1.4, 79, 80),   # G5
        _nt(21.5, 0.45, 81, 82),  # A5
        _nt(22.0, 1.4, 84, 88),   # C6
        _nt(23.5, 0.45, 81, 78),  # A5
        # A (24..32)
        _nt(24.0, 1.4, 81, 84),   # A5
        _nt(25.5, 0.45, 79, 78),  # G5
        _nt(26.0, 0.95, 77, 80),  # F5
        _nt(27.0, 1.0, 76, 84),   # E5
        _nt(28.0, 1.4, 76, 78),   # E5
        _nt(29.5, 0.45, 77, 80),  # F5
        _nt(30.0, 1.8, 76, 76),   # E5 (leading back to D!)
    ]


def _nema_heart_a1b_8bar() -> list[dict[str, Any]]:
    """Act III & V: Elevated mechanical-heart variation reaching up to D6 + rhythmic gear echoes."""
    return [
        # Dm (0..8)
        _nt(0.0, 1.4, 81, 88),    # A5
        _nt(1.5, 0.45, 84, 84),   # C6
        _nt(2.0, 1.4, 86, 92),    # D6 (reaching upward!)
        _nt(3.5, 0.45, 84, 82),   # C6
        _nt(4.0, 0.95, 81, 86),   # A5
        _nt(5.0, 0.95, 77, 80),   # F5
        _nt(6.0, 1.8, 81, 86),    # A5
        # Bb (8..16)
        _nt(8.0, 1.4, 82, 90),    # Bb5
        _nt(9.5, 0.45, 84, 84),   # C6
        _nt(10.0, 0.95, 82, 86),  # Bb5
        _nt(11.0, 0.95, 81, 84),  # A5
        _nt(12.0, 1.4, 77, 82),   # F5
        _nt(13.5, 0.45, 79, 80),  # G5
        _nt(14.0, 1.8, 74, 82),   # D5
        # F (16..24)
        _nt(16.0, 1.4, 84, 92),   # C6
        _nt(17.5, 0.45, 86, 88),  # D6
        _nt(18.0, 0.95, 84, 86),  # C6
        _nt(19.0, 0.95, 81, 84),  # A5
        _nt(20.0, 0.95, 79, 82),  # G5
        _nt(21.0, 0.95, 77, 80),  # F5
        _nt(22.0, 1.8, 81, 88),   # A5
        # A (24..32)
        _nt(24.0, 1.4, 81, 88),   # A5
        _nt(25.5, 0.45, 79, 80),  # G5
        _nt(26.0, 0.95, 77, 82),  # F5
        _nt(27.0, 0.95, 76, 86),  # E5
        _nt(28.0, 0.95, 73, 82),  # C#5 (harmonic minor lift!)
        _nt(29.0, 0.95, 76, 86),  # E5
        _nt(30.0, 1.8, 81, 88),   # A5
    ]


def _nema_outro_8bar() -> list[dict[str, Any]]:
    """Act VII: The mechanical heart winds down gently to its final resting D5."""
    return [
        _nt(0.0, 1.8, 81, 76),    # A5
        _nt(2.0, 1.8, 77, 70),    # F5
        _nt(4.0, 1.8, 76, 68),    # E5
        _nt(6.0, 3.2, 74, 72),    # D5
        _nt(12.0, 2.2, 77, 60),   # F5 (slower!)
        _nt(15.0, 2.5, 76, 56),   # E5
        _nt(18.5, 4.5, 74, 52),   # D5 final quiet tone
    ]


# 4) Solo Weeping Erhu (`gestate_erhu_v1`) — The Giant's Soul!
def _erhu_b_section_8bar() -> list[dict[str, Any]]:
    """Act IV (B-section): Soaring, heartbreaking solo Erhu over `Bb | C | Dm | F | Gm | Dm | Bb | A`."""
    vib = [{"type": "vibrato", "depth_cents": 24.0, "rate_hz": 5.2, "delay_frac": 0.25}]
    sw_vib = [
        {"type": "swell", "peak_pos": 0.45, "min_gain": 0.60},
        {"type": "vibrato", "depth_cents": 28.0, "rate_hz": 5.4, "delay_frac": 0.22},
    ]
    return [
        # Bar 1: Bb
        _nt(0.0, 1.5, 77, 86),             # F5
        _nt(1.5, 0.5, 79, 82),             # G5
        _nt(2.0, 2.0, 81, 94, vib),        # A5
        # Bar 2: C
        _nt(4.0, 1.5, 79, 88),             # G5
        _nt(5.5, 0.5, 81, 86),             # A5
        _nt(6.0, 2.0, 84, 98, vib),        # C6
        # Bar 3: Dm
        _nt(8.0, 2.0, 86, 104, sw_vib),    # D6 (soaring peak!)
        _nt(10.0, 1.0, 84, 92),            # C6
        _nt(11.0, 1.0, 81, 88),            # A5
        # Bar 4: F
        _nt(12.0, 1.5, 81, 90),            # A5
        _nt(13.5, 0.5, 79, 84),            # G5
        _nt(14.0, 1.8, 77, 86, vib),       # F5 (breath!)
        # Bar 5: Gm
        _nt(16.0, 1.5, 79, 90),            # G5
        _nt(17.5, 0.5, 81, 88),            # A5
        _nt(18.0, 1.5, 82, 98, vib),       # Bb5
        _nt(19.5, 0.5, 81, 86),            # A5
        # Bar 6: Dm
        _nt(20.0, 1.5, 81, 92),            # A5
        _nt(21.5, 0.5, 77, 84),            # F5
        _nt(22.0, 1.8, 74, 86, vib),       # D5
        # Bar 7: Bb
        _nt(24.0, 1.5, 77, 92),            # F5
        _nt(25.5, 0.5, 79, 90),            # G5
        _nt(26.0, 1.5, 81, 98, vib),       # A5
        _nt(27.5, 0.5, 82, 94),            # Bb5
        # Bar 8: A (yearning cliffhanger right before the Iron Storm!)
        _nt(28.0, 2.4, 81, 102, sw_vib),   # A5
        _nt(30.4, 1.4, 76, 86),            # E5
    ]


def _erhu_storm_counter_8bar() -> list[dict[str, Any]]:
    """Act V: Long sweeping Erhu counter-lines singing above the Iron Storm (`Dm | Bb | F | A`)."""
    sw = [{"type": "swell", "peak_pos": 0.42, "min_gain": 0.62}]
    return [
        _nt(0.0, 3.8, 74, 96, sw),   # D5
        _nt(4.0, 3.6, 77, 92, sw),   # F5
        _nt(8.0, 3.8, 74, 94, sw),   # D5 (3rd of Bb)
        _nt(12.0, 3.6, 77, 90, sw),  # F5
        _nt(16.0, 3.8, 81, 98, sw),  # A5 (3rd of F)
        _nt(20.0, 3.6, 79, 92, sw),  # G5
        _nt(24.0, 3.8, 76, 98, sw),  # E5
        _nt(28.0, 3.6, 73, 94, sw),  # C#5 (harmonic minor tension!)
    ]


def _erhu_finale_8bar() -> list[dict[str, Any]]:
    """Act VI: Crowning emotional climax melody over `Bb | C | Dm | A | Bb | Gm | A7sus4 | A7`."""
    sw_vib = [
        {"type": "swell", "peak_pos": 0.45, "min_gain": 0.65},
        {"type": "vibrato", "depth_cents": 28.0, "rate_hz": 5.5, "delay_frac": 0.20},
    ]
    return [
        # Bb -> C -> Dm -> A
        _nt(0.0, 2.0, 82, 100, sw_vib),    # Bb5
        _nt(2.0, 2.0, 81, 96),             # A5
        _nt(4.0, 2.0, 79, 96),             # G5
        _nt(6.0, 2.0, 84, 102, sw_vib),    # C6
        _nt(8.0, 2.5, 86, 110, sw_vib),    # D6 (apex!)
        _nt(10.5, 1.5, 84, 98),            # C6
        _nt(12.0, 2.0, 81, 102, sw_vib),   # A5
        _nt(14.0, 2.0, 76, 94),            # E5
        # Bb -> Gm -> A7sus4 -> A7 -> resolving to D!
        _nt(16.0, 2.0, 77, 96),            # F5
        _nt(18.0, 2.0, 79, 98),            # G5
        _nt(20.0, 2.0, 82, 104, sw_vib),   # Bb5
        _nt(22.0, 2.0, 79, 96),            # G5
        _nt(24.0, 3.5, 81, 106, sw_vib),   # A5 (suspension!)
        _nt(28.0, 2.0, 76, 98),            # E5
        _nt(30.0, 1.8, 73, 94),            # C#5 -> resolves to D at Bar 49!
    ]


# 5) Velvet Rhodes (`gestate_epiano_v1`) — Warm Human Heart Chords
def _rhodes_march_8bar() -> list[dict[str, Any]]:
    """Open velvety voicings for `Dm9 | Bbmaj7 | Fmaj7 | A7sus4->A7`."""
    chords = [
        (0.0, 7.6, [50, 57, 60, 64, 65]),    # Dm9 (D3 A3 C4 E4 F4)
        (8.0, 7.6, [46, 53, 57, 60, 62]),    # Bbmaj9 (Bb2 F3 A3 C4 D4)
        (16.0, 7.6, [53, 57, 60, 64]),       # Fmaj7 (F3 A3 C4 E4)
        (24.0, 3.8, [45, 52, 57, 62]),       # A7sus4 (A2 E3 A3 D4)
        (28.0, 3.8, [45, 52, 55, 61]),       # A7 (A2 E3 G3 C#4)
    ]
    out: list[dict[str, Any]] = []
    for sb, dur, pitches in chords:
        for i, p in enumerate(pitches):
            out.append(_nt(sb + i * 0.06, dur - i * 0.06, p, 74 - i * 3))
    return out


def _rhodes_b_section_8bar() -> list[dict[str, Any]]:
    """Tender B-section & Finale chords: `Bb | C | Dm | F | Gm | Dm | Bb | A`."""
    chords = [
        (0.0, 3.8, [46, 53, 58, 62]),    # Bb
        (4.0, 3.8, [48, 55, 60, 64]),    # C
        (8.0, 3.8, [50, 57, 60, 65]),    # Dm7
        (12.0, 3.8, [53, 57, 60, 64]),   # Fmaj7
        (16.0, 3.8, [43, 50, 55, 58]),   # Gm
        (20.0, 3.8, [50, 57, 62, 65]),   # Dm
        (24.0, 3.8, [46, 53, 57, 62]),   # Bbmaj7
        (28.0, 3.8, [45, 52, 57, 61]),   # A
    ]
    out: list[dict[str, Any]] = []
    for sb, dur, pitches in chords:
        for i, p in enumerate(pitches):
            out.append(_nt(sb + i * 0.05, dur - i * 0.05, p, 78 - i * 3))
    return out


# 6) Vast Northern Stereo Pad (`gestate_stereopad_v1`)
def _pad_march_8bar() -> list[dict[str, Any]]:
    chords = [
        (0.0, 7.8, [50, 57, 65]),     # Dm
        (8.0, 7.8, [46, 53, 62]),     # Bb
        (16.0, 7.8, [53, 60, 65]),    # F
        (24.0, 7.8, [45, 52, 64]),    # A5
    ]
    return [_nt(sb, dur, p, 76) for sb, dur, ps in chords for p in ps]


def _pad_b_section_8bar() -> list[dict[str, Any]]:
    chords = [
        (0.0, 3.8, [46, 53, 62]),     # Bb
        (4.0, 3.8, [48, 55, 64]),     # C
        (8.0, 3.8, [50, 57, 65]),     # Dm
        (12.0, 3.8, [53, 60, 65]),    # F
        (16.0, 3.8, [43, 50, 58]),    # Gm
        (20.0, 3.8, [50, 57, 65]),    # Dm
        (24.0, 3.8, [46, 53, 62]),    # Bb
        (28.0, 3.8, [45, 52, 61]),    # A
    ]
    return [_nt(sb, dur, p, 82) for sb, dur, ps in chords for p in ps]


# 7) Seismic Iron Footsteps (`gestate_membrane_v1` — Sub Boom & War Tom)
def _drums_march_soft_8bar() -> list[dict[str, Any]]:
    """Act II/III: Slow weighty iron footsteps (beats 0 and 4.5, lots of breathing space)."""
    out: list[dict[str, Any]] = []
    roots = [38, 34, 41, 33]  # D2, Bb1, F2, A1
    for i, r in enumerate(roots):
        b = i * 8.0
        out.append(_nt(b + 0.0, 1.5, r, 104))
        out.append(_nt(b + 4.0, 1.2, r, 86))
        out.append(_nt(b + 6.5, 0.8, r - 5 if r >= 38 else r + 7, 72))
    return out


def _drums_storm_8bar() -> list[dict[str, Any]]:
    """Act V/VI: Heavy orchestral-industrial war drums driving the climax."""
    out: list[dict[str, Any]] = []
    for bar in range(8):
        b = bar * 4.0
        out.append(_nt(b + 0.0, 1.2, 38 if bar % 2 == 0 else 33, 118))
        out.append(_nt(b + 1.5, 0.6, 45, 78))
        out.append(_nt(b + 2.0, 1.0, 38, 102))
        out.append(_nt(b + 3.0, 0.6, 43, 88))
        if bar in (3, 7):
            out.append(_nt(b + 3.5, 0.5, 41, 96))
            out.append(_nt(b + 3.75, 0.5, 38, 108))
    return out


# 8) B20 Metallic Cymbals (`gestate_cymbal_plate_v1`)
def _cymbal_swell_8bar() -> list[dict[str, Any]]:
    """Act III: Slow atmospheric bronze ride & crash swell leading into B-section."""
    return [
        _nt(0.0, 2.0, 51, 58),
        _nt(8.0, 2.0, 51, 64),
        _nt(16.0, 2.0, 51, 68),
        _nt(24.0, 3.0, 57, 74),
        _nt(30.0, 2.0, 49, 86),
    ]


def _cymbal_storm_8bar() -> list[dict[str, Any]]:
    """Act V/VI: Dramatic B20 crashes on major downbeats + dark china accents."""
    return [
        _nt(0.0, 4.0, 57, 112),   # Heavy Crash!
        _nt(8.0, 3.0, 51, 78),
        _nt(16.0, 3.5, 49, 98),   # B20 Crash
        _nt(24.0, 3.5, 52, 88),   # Dark China
        _nt(30.0, 2.0, 57, 94),
    ]


# 9) High Frozen Ice Bells (`gestate_bronze_bell_v1`)
def _ice_bells_intro_8bar() -> list[dict[str, Any]]:
    return [
        _nt(4.0, 4.0, 81, 62),    # A5
        _nt(12.0, 4.0, 86, 56),   # D6
        _nt(20.0, 4.0, 82, 58),   # Bb5
        _nt(28.0, 4.0, 88, 60),   # E6
    ]


def _ice_bells_b_8bar() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 4.0, 82, 66),    # Bb5
        _nt(4.0, 4.0, 84, 68),    # C6
        _nt(8.0, 4.0, 86, 74),    # D6
        _nt(12.0, 4.0, 81, 66),   # A5
        _nt(16.0, 4.0, 79, 64),   # G5
        _nt(20.0, 4.0, 86, 70),   # D6
        _nt(24.0, 4.0, 82, 68),   # Bb5
        _nt(28.0, 4.0, 88, 72),   # E6
    ]


def build_rautajattilainen(out_dir: Path, *, render: bool = True, bounce: bool = True) -> dict[str, Any]:
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Preserve Henri's original sketch safely if present and not yet backed up
    existing_json = out_dir / "studio.json"
    sketch_bak = out_dir / "studio.json.sketch_bak"
    if existing_json.exists() and not sketch_bak.exists():
        shutil.copy2(existing_json, sketch_bak)
        print(f"[rautajattilainen] Backed up original sketch -> {sketch_bak}", flush=True)

    g = ProvenanceGraph()
    store = AudioBlobStore(out_dir / "audio")
    engines: dict[str, AudioEngine] = {
        "guide_synth": GuideSynthEngine(),
        "wasm_synth": WasmSynthEngine(),
    }
    runner = StudioRunner(store, engines=engines)

    # ── Canonical Project Globals ────────────────────────────────────────
    bpm_n = g.create_node("decimal", {"value": BPM, "unit": "bpm"}, node_id="bpm", name="Project BPM")
    key_n = g.create_node("text", {"role": "key", "value": KEY, "language": ""}, node_id="key", name="Project Key")
    title_n = g.create_node("text", {"role": "title", "value": "Rautajättiläinen", "language": "fi"}, node_id="title", name="Song Title")
    notes_n = g.create_node(
        "text",
        {
            "role": "notes",
            "language": "fi",
            "value": (
                "Rautajättiläinen (82 BPM, D minor, 56 bars).\n"
                "Kontrasti: alhaalla 100-tonninen jääkylmä rautakolossi (Monolith Bell + Bowed Sheet Metal / Titanic Hull Tear + War Tom), "
                "ylhäällä sen pieni hauras NEMA-17-askelmoottorisydän ja B-osassa (Katse Taivaalle) ihmisäänen lailla laulava soolo-Erhu.\n"
                "Kaari: Intro -> Kävely -> Koneen Sydän -> Katse Taivaalle (B-osa) -> Rautamyrsky -> Jättiläisen Sielu -> Viimeinen Askel."
            ),
        },
        node_id="notes",
        name="Song Notes",
    )
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)
    g.bind_tag("project.title", title_n.id)
    g.bind_tag("project.notes", notes_n.id)

    # ── Voices (100% Physical-Modeling Gestate WASM Cartridges!) ─────────
    def mk_wasm_voice(vid: str, name: str, cart_id: str, knobs: dict[str, float], caption: str, tail_sec: float | None = None) -> str:
        params: dict[str, Any] = {"cartridge_id": cart_id, "knobs": knobs}
        if tail_sec is not None:
            params["tail_sec"] = tail_sec
        return g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": caption,
                "engine_id": "wasm_synth" if render else "guide_synth",
                "model_ref": cart_id,
                "default_params": params,
            },
            node_id=vid,
            name=name,
        ).id

    v_monolith_deep = mk_wasm_voice(
        "v_monolith_deep",
        "Rautajättiläinen (Monolith Bell)",
        "gestate_monolith_bell_v1",
        {"alloy": 0.42, "clang": 0.78, "grit": 0.54, "decay_knob": 0.92, "abyss": 0.66},
        "Colossal freezing iron monolith footsteps",
        tail_sec=7.0,
    )
    v_monolith_titanic = mk_wasm_voice(
        "v_monolith_titanic",
        "Titanic Ice Hull (Climax Bell)",
        "gestate_monolith_bell_v1",
        {"alloy": 0.86, "clang": 0.86, "grit": 0.70, "decay_knob": 0.92, "abyss": 0.68},
        "Freezing North Atlantic steel bulkhead impact",
        tail_sec=7.5,
    )
    v_hull_bowed = mk_wasm_voice(
        "v_hull_bowed",
        "Bowed Sheet Metal (Hull Tear)",
        "gestate_hull_tear_v1",
        {"tear": 0.24, "stress": 0.36, "shriek": 0.74, "swell": 0.62, "abyss": 0.58},
        "Eerie contrabass bow dragged across cold hanging steel sheet",
        tail_sec=5.5,
    )
    v_hull_storm = mk_wasm_voice(
        "v_hull_storm",
        "Titanic Hull Tear (Storm)",
        "gestate_hull_tear_v1",
        {"tear": 0.74, "stress": 0.80, "shriek": 0.64, "swell": 0.52, "abyss": 0.68},
        "Freezing ship hull groaning and tearing under ocean pressure",
        tail_sec=5.5,
    )
    v_nema = mk_wasm_voice(
        "v_nema",
        "Koneen Sydän (NEMA-17 Stepper)",
        "gestate_stepper_v1",
        {"microstep": 0.42, "chassis": 0.54, "torque": 0.44, "room_mix": 0.34},
        "Fragile singing NEMA-17 mechanical heart melody",
        tail_sec=1.6,
    )
    v_erhu = mk_wasm_voice(
        "v_erhu",
        "Soolo Erhu (Jättiläisen Sielu)",
        "gestate_erhu_v1",
        {"skin_tone": 0.52, "vibrato": 0.68, "silk_bite": 0.50, "hall_mix": 0.42},
        "Weeping Nordic-Chinese solo Erhu",
        tail_sec=2.4,
    )
    v_rhodes = mk_wasm_voice(
        "v_rhodes",
        "Velvet Rhodes (Warmth)",
        "gestate_epiano_v1",
        {"tine_amt": 0.38, "warmth": 0.74, "tremolo": 0.22, "reverb_mix": 0.34},
        "Warm intimate velvet electric piano",
        tail_sec=3.0,
    )
    v_pad = mk_wasm_voice(
        "v_pad",
        "Northern Twilight Pad",
        "gestate_stereopad_v1",
        {"brightness": 0.44, "detune_amt": 0.48, "spread_amt": 0.72, "reverb_mix": 0.46},
        "Wide Nordic twilight stereo pad",
        tail_sec=3.0,
    )
    v_drums = mk_wasm_voice(
        "v_drums",
        "Iron Footsteps (War Tom / Sub)",
        "gestate_membrane_v1",
        {"kettle_tune": 0.24, "skin_decay": 0.82, "stick_snap": 0.42, "room_mix": 0.38},
        "Heavy seismic iron giant footsteps",
        tail_sec=2.8,
    )
    v_cymbals = mk_wasm_voice(
        "v_cymbals",
        "Cold B20 Cymbal Plate",
        "gestate_cymbal_plate_v1",
        {"plate_bright": 0.54, "turbulence": 0.66, "decay_knob": 0.78},
        "Physical B20 bronze cymbal swells and crashes",
        tail_sec=4.0,
    )
    v_ice_bells = mk_wasm_voice(
        "v_ice_bells",
        "Frozen Ice Bells",
        "gestate_bronze_bell_v1",
        {"shimmer": 0.42, "decay_knob": 0.72, "strike_bright": 0.68, "room_mix": 0.48},
        "High delicate frozen bronze chime droplets",
        tail_sec=4.5,
    )

    # ── Canonical Phrases ────────────────────────────────────────────────
    def mk_phrase(pid: str, name: str, bars: int, notes: list[dict[str, Any]]) -> str:
        return g.create_node("phrase", {"name": name, "length_bars": bars, "notes": notes}, node_id=pid, name=name).id

    p_mono_in = mk_phrase("p_mono_intro", "Monolith Intro", 8, _monolith_intro_8bar())
    p_mono_ma = mk_phrase("p_mono_march", "Monolith March", 8, _monolith_march_8bar())
    p_mono_st = mk_phrase("p_mono_storm", "Monolith Storm", 8, _monolith_storm_8bar())
    p_mono_fn = mk_phrase("p_mono_finale", "Monolith Finale", 8, _monolith_finale_8bar())
    p_mono_ou = mk_phrase("p_mono_outro", "Monolith Outro", 8, _monolith_outro_8bar())

    p_hull_in = mk_phrase("p_hull_intro", "Bowed Steel Intro", 8, _hull_intro_8bar())
    p_hull_ma = mk_phrase("p_hull_march", "Bowed Steel March", 8, _hull_march_8bar())
    p_hull_st = mk_phrase("p_hull_storm", "Titanic Tear Storm", 8, _hull_storm_8bar())
    p_hull_fn = mk_phrase("p_hull_finale", "Bowed Steel Finale", 8, _hull_finale_8bar())
    p_hull_ou = mk_phrase("p_hull_outro", "Bowed Steel Outro", 8, _hull_outro_8bar())

    p_nema_in = mk_phrase("p_nema_intro", "NEMA-17 Whisper", 4, _nema_intro_whisper_4bar())
    p_nema_a1 = mk_phrase("p_nema_a1", "NEMA-17 Heart Theme", 8, _nema_heart_a1_8bar())
    p_nema_a2 = mk_phrase("p_nema_a2", "NEMA-17 Heart Apex", 8, _nema_heart_a1b_8bar())
    p_nema_ou = mk_phrase("p_nema_outro", "NEMA-17 Shutdown", 8, _nema_outro_8bar())

    p_erhu_b = mk_phrase("p_erhu_b", "Erhu Katse Taivaalle", 8, _erhu_b_section_8bar())
    p_erhu_st = mk_phrase("p_erhu_storm", "Erhu Storm Counter", 8, _erhu_storm_counter_8bar())
    p_erhu_fn = mk_phrase("p_erhu_finale", "Erhu Jättiläisen Sielu", 8, _erhu_finale_8bar())

    p_rho_ma = mk_phrase("p_rhodes_march", "Rhodes March Chords", 8, _rhodes_march_8bar())
    p_rho_b = mk_phrase("p_rhodes_b", "Rhodes Sky Chords", 8, _rhodes_b_section_8bar())

    p_pad_ma = mk_phrase("p_pad_march", "Twilight Pad March", 8, _pad_march_8bar())
    p_pad_b = mk_phrase("p_pad_b", "Twilight Pad Sky", 8, _pad_b_section_8bar())

    p_drm_sf = mk_phrase("p_drums_soft", "Footsteps March", 8, _drums_march_soft_8bar())
    p_drm_st = mk_phrase("p_drums_storm", "Footsteps Storm", 8, _drums_storm_8bar())

    p_cym_sw = mk_phrase("p_cym_swell", "Cymbal Swell", 8, _cymbal_swell_8bar())
    p_cym_st = mk_phrase("p_cym_storm", "Cymbal Storm", 8, _cymbal_storm_8bar())

    p_ice_in = mk_phrase("p_ice_intro", "Ice Bells Intro", 8, _ice_bells_intro_8bar())
    p_ice_b = mk_phrase("p_ice_b", "Ice Bells Sky", 8, _ice_bells_b_8bar())

    # ── Render All Takes via Provenance DAG ──────────────────────────────
    def r_take(pid: str, vid: str, seed: int) -> str:
        eid = "wasm_synth" if render else "guide_synth"
        ex = runner.render_realization(g, pid, vid, engine_id=eid, seed=seed)
        return ex.node.id

    print("[rautajattilainen] Rendering 27 physical-modeling WASM takes...", flush=True)
    r_mono_in = r_take(p_mono_in, v_monolith_deep, 101)
    r_mono_ma = r_take(p_mono_ma, v_monolith_deep, 102)
    r_mono_st = r_take(p_mono_st, v_monolith_titanic, 103)
    r_mono_fn = r_take(p_mono_fn, v_monolith_titanic, 104)
    r_mono_ou = r_take(p_mono_ou, v_monolith_deep, 105)

    r_hull_in = r_take(p_hull_in, v_hull_bowed, 201)
    r_hull_ma = r_take(p_hull_ma, v_hull_bowed, 202)
    r_hull_st = r_take(p_hull_st, v_hull_storm, 203)
    r_hull_fn = r_take(p_hull_fn, v_hull_bowed, 204)
    r_hull_ou = r_take(p_hull_ou, v_hull_bowed, 205)

    r_nema_in = r_take(p_nema_in, v_nema, 301)
    r_nema_a1 = r_take(p_nema_a1, v_nema, 302)
    r_nema_a2 = r_take(p_nema_a2, v_nema, 303)
    r_nema_ou = r_take(p_nema_ou, v_nema, 304)

    r_erhu_b = r_take(p_erhu_b, v_erhu, 401)
    r_erhu_st = r_take(p_erhu_st, v_erhu, 402)
    r_erhu_fn = r_take(p_erhu_fn, v_erhu, 403)

    r_rho_ma = r_take(p_rho_ma, v_rhodes, 501)
    r_rho_b = r_take(p_rho_b, v_rhodes, 502)

    r_pad_ma = r_take(p_pad_ma, v_pad, 601)
    r_pad_b = r_take(p_pad_b, v_pad, 602)

    r_drm_sf = r_take(p_drm_sf, v_drums, 701)
    r_drm_st = r_take(p_drm_st, v_drums, 702)

    r_cym_sw = r_take(p_cym_sw, v_cymbals, 801)
    r_cym_st = r_take(p_cym_st, v_cymbals, 802)

    r_ice_in = r_take(p_ice_in, v_ice_bells, 901)
    r_ice_b = r_take(p_ice_b, v_ice_bells, 902)

    if render:
        engines["wasm_synth"].close()  # type: ignore[attr-defined]

    # ── Widescreen Studio Mixer with WASM FX (`Shimmer Hall`, `Tape Memory 5s`) ──
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, name=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, name=lbl).id

    # Shared Glacial Cavern Reverb Send (`Shimmer Hall` Dark Plate)
    ch_abyss = g.create_node(
        "mix_channel",
        {
            "name": "Glacial Abyss Send",
            "channel_key": "abyss_send",
            "gain_node_id": _dec(-2.5, "dB", "Abyss Send Gain"),
            "pan_node_id": _dec(0.0, "pan", "Abyss Send Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 160},
                    {
                        "type": "wasm_fx",
                        "enabled": True,
                        "cartridge_id": "gestate_shimmer_reverb_v1",
                        "knobs": {"wet": 0.92, "decay": 0.80, "shimmer": 0.14, "tone": 0.38},
                    },
                ],
                "custom",
                "Abyss Send FX",
            ),
        },
        node_id="ch_abyss",
        name="Glacial Abyss Send",
    ).id

    def mk_ch(cid: str, key: str, name: str, gain_db: float, pan: float, send_lvl: float, fx_mods: list[dict[str, Any]]) -> str:
        return g.create_node(
            "mix_channel",
            {
                "name": name,
                "channel_key": key,
                "gain_node_id": _dec(gain_db, "dB", f"{name} Gain"),
                "pan_node_id": _dec(pan, "pan", f"{name} Pan"),
                "fx_chain_node_id": _fx(fx_mods, "custom", f"{name} FX"),
                "sends": [
                    {
                        "send_id": f"s_{key}",
                        "target_channel_id": ch_abyss,
                        "pre_fader": False,
                        "level_node_id": _dec(send_lvl, "send", f"{name} Abyss"),
                    }
                ],
            },
            node_id=cid,
            name=name,
        ).id

    ch_monolith = mk_ch("ch_monolith", "monolith", "Monolith Bell", -1.2, 0.0, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 28},
        {"type": "eq3", "enabled": True, "low_db": 1.6, "mid_db": -1.6, "high_db": 0.8},
    ])
    ch_hull = mk_ch("ch_hull", "hull", "Bowed Steel Hull", -7.8, 0.0, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 68},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": -2.6, "high_db": 0.4},
    ])
    ch_nema = mk_ch("ch_nema", "nema", "NEMA-17 Heart", -6.5, -0.22, 0.44, [
        {"type": "hpf", "enabled": True, "freq_hz": 260},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -0.6, "high_db": -2.4},
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_shimmer_reverb_v1",
            "knobs": {"wet": 0.36, "decay": 0.68, "shimmer": 0.26, "tone": 0.46},
        },
    ])
    ch_erhu = mk_ch("ch_erhu", "erhu", "Solo Erhu", -2.8, 0.16, 0.42, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -1.8, "mid_db": 0.4, "high_db": 0.6},
        {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 2.4, "attack_ms": 14.0, "release_ms": 160.0},
    ])
    ch_rhodes = mk_ch("ch_rhodes", "rhodes", "Velvet Rhodes", -6.0, -0.18, 0.26, [
        {"type": "hpf", "enabled": True, "freq_hz": 125},
        {"type": "eq3", "enabled": True, "low_db": -2.2, "mid_db": -1.0, "high_db": 0.6},
    ])
    ch_pad = mk_ch("ch_pad", "pad", "Twilight Pad", -8.0, 0.0, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 150},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -2.0, "high_db": 0.4},
    ])
    ch_drums = mk_ch("ch_drums", "drums", "Iron Footsteps", -3.4, -0.06, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 34},
        {"type": "eq3", "enabled": True, "low_db": 1.4, "mid_db": -2.4, "high_db": -0.8},
    ])
    ch_cymbals = mk_ch("ch_cymbals", "cymbals", "B20 Cymbals", -9.5, 0.22, 0.42, [
        {"type": "hpf", "enabled": True, "freq_hz": 380},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -1.2, "high_db": 0.6},
    ])
    ch_ice = mk_ch("ch_ice", "ice", "Frozen Ice Bells", -9.0, 0.32, 0.52, [
        {"type": "hpf", "enabled": True, "freq_hz": 260},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -0.8, "high_db": 1.0},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Rautajättiläinen Master",
            "channel_ids": [
                ch_monolith,
                ch_hull,
                ch_nema,
                ch_erhu,
                ch_rhodes,
                ch_pad,
                ch_drums,
                ch_cymbals,
                ch_ice,
                ch_abyss,
            ],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-14.0, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx(
                [{"type": "limiter", "enabled": True, "ceiling_db": -1.0}],
                "master",
                "Master Limiter",
            ),
        },
        node_id="mix_master",
        name="Rautajättiläinen Master",
    )
    g.bind_tag("project.master", "mix_master")

    # Smooth latched outro master fade (Bars 53..56 -> beats 208..224 + tail!)
    g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": 0.0, "value": 0.0, "interp": "linear"},
                {"beat": 18.0, "value": -0.5, "interp": "linear"},
                {"beat": 26.0, "value": -8.0, "interp": "linear"},
                {"beat": 32.0, "value": -32.0, "interp": "linear"},
            ],
        },
        node_id="curve_outro",
        name="Outro Void Fade",
    )

    # ── 56-Bar Cinematic Track Timeline with Section Markers ─────────────
    g.create_node(
        "track",
        {
            "name": "Rautajättiläinen",
            "length_bars": 56,
            "markers": [
                {"beat": 0, "label": "1. Jäinen Runko (Intro)", "color": "#5CC8FF"},
                {"beat": 32, "label": "2. Rautajättiläinen Kävelee", "color": "#F59E0B"},
                {"beat": 64, "label": "3. Koneen Sydän", "color": "#A78BFA"},
                {"beat": 96, "label": "4. Katse Taivaalle (B-osa)", "color": "#34D399"},
                {"beat": 128, "label": "5. Rautamyrsky (Climax)", "color": "#FB7185"},
                {"beat": 160, "label": "6. Jättiläisen Sielu", "color": "#FBBF24"},
                {"beat": 192, "label": "7. Viimeinen Askel (Outro)", "color": "#94A3B8"},
            ],
            "lanes": [
                {"lane_id": "lane_erhu", "label": "Solo Erhu", "default_channel": "erhu"},
                {"lane_id": "lane_nema", "label": "NEMA-17 Heart", "default_channel": "nema"},
                {"lane_id": "lane_rhodes", "label": "Velvet Rhodes", "default_channel": "rhodes"},
                {"lane_id": "lane_pad", "label": "Twilight Pad", "default_channel": "pad"},
                {"lane_id": "lane_ice", "label": "Frozen Ice Bells", "default_channel": "ice"},
                {"lane_id": "lane_monolith", "label": "Monolith Bell", "default_channel": "monolith"},
                {"lane_id": "lane_hull", "label": "Bowed Steel Hull", "default_channel": "hull"},
                {"lane_id": "lane_drums", "label": "Iron Footsteps", "default_channel": "drums"},
                {"lane_id": "lane_cymbals", "label": "B20 Cymbals", "default_channel": "cymbals"},
                {"lane_id": "lane_auto", "label": "Master Automation", "default_channel": "master"},
            ],
            "clips": [
                # === ACT I: 1. Jäinen Runko (Bars 1..8, beats 0..32) ===
                {"clip_id": "c1_mono", "source_node_id": r_mono_in, "start_beat": 0.0, "lane_id": "lane_monolith", "channel": "monolith"},
                {"clip_id": "c1_hull", "source_node_id": r_hull_in, "start_beat": 0.0, "lane_id": "lane_hull", "channel": "hull", "fade_in_sec": 0.8},
                {"clip_id": "c1_ice", "source_node_id": r_ice_in, "start_beat": 0.0, "lane_id": "lane_ice", "channel": "ice"},
                {"clip_id": "c1_nema", "source_node_id": r_nema_in, "start_beat": 16.0, "lane_id": "lane_nema", "channel": "nema", "gain_db": -2.5},

                # === ACT II: 2. Rautajättiläinen Kävelee (Bars 9..16, beats 32..64) ===
                {"clip_id": "c2_mono", "source_node_id": r_mono_ma, "start_beat": 32.0, "lane_id": "lane_monolith", "channel": "monolith"},
                {"clip_id": "c2_hull", "source_node_id": r_hull_ma, "start_beat": 32.0, "lane_id": "lane_hull", "channel": "hull"},
                {"clip_id": "c2_nema", "source_node_id": r_nema_a1, "start_beat": 32.0, "lane_id": "lane_nema", "channel": "nema"},
                {"clip_id": "c2_rho", "source_node_id": r_rho_ma, "start_beat": 32.0, "lane_id": "lane_rhodes", "channel": "rhodes", "fade_in_sec": 0.4},
                {"clip_id": "c2_drm", "source_node_id": r_drm_sf, "start_beat": 32.0, "lane_id": "lane_drums", "channel": "drums"},

                # === ACT III: 3. Koneen Sydän (Bars 17..24, beats 64..96) ===
                {"clip_id": "c3_mono", "source_node_id": r_mono_ma, "start_beat": 64.0, "lane_id": "lane_monolith", "channel": "monolith"},
                {"clip_id": "c3_hull", "source_node_id": r_hull_ma, "start_beat": 64.0, "lane_id": "lane_hull", "channel": "hull"},
                {"clip_id": "c3_nema", "source_node_id": r_nema_a2, "start_beat": 64.0, "lane_id": "lane_nema", "channel": "nema"},
                {"clip_id": "c3_rho", "source_node_id": r_rho_ma, "start_beat": 64.0, "lane_id": "lane_rhodes", "channel": "rhodes"},
                {"clip_id": "c3_pad", "source_node_id": r_pad_ma, "start_beat": 64.0, "lane_id": "lane_pad", "channel": "pad", "fade_in_sec": 0.8},
                {"clip_id": "c3_drm", "source_node_id": r_drm_sf, "start_beat": 64.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "c3_cym", "source_node_id": r_cym_sw, "start_beat": 64.0, "lane_id": "lane_cymbals", "channel": "cymbals"},

                # === ACT IV: 4. Katse Taivaalle (B-osa, Bars 25..32, beats 96..128) — SUBTRACTIVE! ===
                # Monolith Bell, Hull Tear, NEMA-17 & Heavy Drums ALL drop out for luminous contrast!
                {"clip_id": "c4_erhu", "source_node_id": r_erhu_b, "start_beat": 96.0, "lane_id": "lane_erhu", "channel": "erhu"},
                {"clip_id": "c4_rho", "source_node_id": r_rho_b, "start_beat": 96.0, "lane_id": "lane_rhodes", "channel": "rhodes", "gain_db": 1.2},
                {"clip_id": "c4_pad", "source_node_id": r_pad_b, "start_beat": 96.0, "lane_id": "lane_pad", "channel": "pad", "gain_db": 1.0},
                {"clip_id": "c4_ice", "source_node_id": r_ice_b, "start_beat": 96.0, "lane_id": "lane_ice", "channel": "ice"},

                # === ACT V: 5. Rautamyrsky (Climax 1, Bars 33..40, beats 128..160) ===
                {"clip_id": "c5_mono", "source_node_id": r_mono_st, "start_beat": 128.0, "lane_id": "lane_monolith", "channel": "monolith", "gain_db": 0.6},
                {"clip_id": "c5_hull", "source_node_id": r_hull_st, "start_beat": 128.0, "lane_id": "lane_hull", "channel": "hull", "gain_db": -0.5},
                {"clip_id": "c5_nema", "source_node_id": r_nema_a2, "start_beat": 128.0, "lane_id": "lane_nema", "channel": "nema", "gain_db": 1.2},
                {"clip_id": "c5_erhu", "source_node_id": r_erhu_st, "start_beat": 128.0, "lane_id": "lane_erhu", "channel": "erhu", "gain_db": -2.0},
                {"clip_id": "c5_rho", "source_node_id": r_rho_ma, "start_beat": 128.0, "lane_id": "lane_rhodes", "channel": "rhodes"},
                {"clip_id": "c5_pad", "source_node_id": r_pad_ma, "start_beat": 128.0, "lane_id": "lane_pad", "channel": "pad"},
                {"clip_id": "c5_drm", "source_node_id": r_drm_st, "start_beat": 128.0, "lane_id": "lane_drums", "channel": "drums", "gain_db": 0.0},
                {"clip_id": "c5_cym", "source_node_id": r_cym_st, "start_beat": 128.0, "lane_id": "lane_cymbals", "channel": "cymbals"},

                # === ACT VI: 6. Jättiläisen Sielu (Climax 2, Bars 41..48, beats 160..192) ===
                {"clip_id": "c6_erhu", "source_node_id": r_erhu_fn, "start_beat": 160.0, "lane_id": "lane_erhu", "channel": "erhu", "gain_db": 0.2},
                {"clip_id": "c6_mono", "source_node_id": r_mono_fn, "start_beat": 160.0, "lane_id": "lane_monolith", "channel": "monolith"},
                {"clip_id": "c6_hull", "source_node_id": r_hull_fn, "start_beat": 160.0, "lane_id": "lane_hull", "channel": "hull", "gain_db": -0.5},
                {"clip_id": "c6_rho", "source_node_id": r_rho_b, "start_beat": 160.0, "lane_id": "lane_rhodes", "channel": "rhodes"},
                {"clip_id": "c6_pad", "source_node_id": r_pad_b, "start_beat": 160.0, "lane_id": "lane_pad", "channel": "pad", "gain_db": 0.0},
                {"clip_id": "c6_ice", "source_node_id": r_ice_b, "start_beat": 160.0, "lane_id": "lane_ice", "channel": "ice"},
                {"clip_id": "c6_drm", "source_node_id": r_drm_st, "start_beat": 160.0, "lane_id": "lane_drums", "channel": "drums", "gain_db": -0.5},
                {"clip_id": "c6_cym", "source_node_id": r_cym_st, "start_beat": 160.0, "lane_id": "lane_cymbals", "channel": "cymbals"},

                # === ACT VII: 7. Viimeinen Askel (Outro, Bars 49..56, beats 192..224) ===
                {"clip_id": "c7_mono", "source_node_id": r_mono_ou, "start_beat": 192.0, "lane_id": "lane_monolith", "channel": "monolith"},
                {"clip_id": "c7_hull", "source_node_id": r_hull_ou, "start_beat": 192.0, "lane_id": "lane_hull", "channel": "hull", "fade_out_sec": 4.0},
                {"clip_id": "c7_nema", "source_node_id": r_nema_ou, "start_beat": 192.0, "lane_id": "lane_nema", "channel": "nema", "gain_db": -1.0},
                {"clip_id": "c7_ice", "source_node_id": r_ice_in, "start_beat": 192.0, "lane_id": "lane_ice", "channel": "ice", "fade_out_sec": 3.0},
            ],
            "automations": [
                {
                    "auto_id": "auto_outro",
                    "curve_node_id": "curve_outro",
                    "channel": "master",
                    "param": "gain_db",
                    "start_beat": 192.0,
                    "duration_beats": 32.0,
                    "lane_id": "lane_auto",
                },
            ],
        },
        node_id="track_song",
        name="Rautajättiläinen",
        metadata={"active": True},
    )
    g.bind_tag("project.arrangement", "track_song")

    master_wav: str | None = None
    if bounce:
        print("[rautajattilainen] Bouncing Rautajättiläinen Master WAV...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "rautajattilainen_master.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)
        print(f"[rautajattilainen] Saved master WAV: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB)", flush=True)

    g.save_json(out_dir / "studio.json")
    print(f"[rautajattilainen] Saved project: {out_dir / 'studio.json'} ({len(g.nodes())} nodes)", flush=True)
    return {"studio_json": str(out_dir / "studio.json"), "master_wav": master_wav}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate Rautajättiläinen cinematic iron-giant symphony.")
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args(argv)
    build_rautajattilainen(args.out_dir, render=args.render, bounce=args.bounce)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
