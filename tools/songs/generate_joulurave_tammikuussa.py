#!/usr/bin/env python3
"""Generate *"Joulurave (Julkaisu Tammikuussa)"* — a 96-bar (~2:42 @ 146 BPM) underground acid-rave
invaded by physically modeled Joulukulkuset (Sleigh Bells), Maracas, and Tambourine!

Instruments (100% Gestate WASM Synths & FX):
  - `gestate_shaker_bells_v1`  — BRAND-NEW 6-Voice Stereo Joulukulkuset, PhISEM Maracas/Cabasa & Tambourine!
  - `gestate_acid_303_v1`      — Screaming warehouse Acid 303 basslines & Hollow Square counter-arp
  - `gestate_moog_sub_v1`      — Classic Moog Rave Lead, Raw Roots Saw Anthem & Minimoog Fat Sub Bass
  - `gestate_polysaw_v1`       — Massive 90s Euro-Rave detuned Polysaw stabs & arpeggios
  - `gestate_bronze_bell_v1`   — Sparkling frosty winter-chime counter-melody
  - `gestate_stereopad_v1`     — Snowy breakdown cathedral pad
  - `gestate_drums_v1`         — Relentless 146 BPM 4-on-the-floor warehouse kick, snare & buildup rolls
  - `gestate_cymbal_plate_v1`  — Crisp B20 crash drops
  - `gestate_monolith_bell_v1` — Sub-iron Titanic Ice Hull impact launching the January Drop!

Usage:
  python3 tools/songs/generate_joulurave_tammikuussa.py ~/super-studio-projects/joulurave_tammikuussa --render --bounce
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
from engine.finnish import align_lyrics_to_notes
from engine.protocol import AudioEngine, GuideSynthEngine
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from engine.svs_engine import FinnishSVSEngine
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("146")
KEY = "E minor"


def _nt(sb: float, dur: float, pitch: int, vel: int = 96) -> dict[str, Any]:
    return {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }


# ── Holiday Percussion Patterns (Joulukulkuset 82/83/84, Maracas 69/70/71, Tambourine 54/55/56) ──

def _sleigh_intro_16bar() -> list[dict[str, Any]]:
    """Act I: Innocent twinkling Joulukulkuset for 4 bars -> galloping rave reindeer when the kick hits!"""
    out: list[dict[str, Any]] = []
    for bar in range(16):
        b = bar * 4.0
        if bar < 4:
            # Innocent snowy Christmas Eve opening!
            out.append(_nt(b + 0.0, 0.45, 84, 108))
            out.append(_nt(b + 1.0, 0.40, 82, 84))
            out.append(_nt(b + 2.0, 0.45, 83, 98))
            out.append(_nt(b + 3.0, 0.40, 82, 82))
            if bar == 3:
                # Frantic 8th-note reindeer acceleration right before the 146 BPM kick smashes in!
                for i in range(4):
                    out.append(_nt(b + 2.0 + i * 0.5, 0.30, 83 if i < 3 else 84, 92 + i * 8))
        else:
            # Galloping warehouse sleigh bells!
            for beat in range(4):
                p = 84 if beat == 0 else (83 if beat == 2 else 82)
                out.append(_nt(b + beat, 0.35, p, 112 if beat == 0 else 92))
                out.append(_nt(b + beat + 0.5, 0.25, 82, 76))
            if bar in (7, 15):
                for s in range(4):
                    out.append(_nt(b + 3.0 + s * 0.25, 0.18, 83 if s < 3 else 84, 96 + s * 6))
    return out


def _sleigh_rave_16bar() -> list[dict[str, Any]]:
    """Full-throttle 146 BPM Joulukulkuset galloping over the rave drops!"""
    out: list[dict[str, Any]] = []
    for bar in range(16):
        b = bar * 4.0
        for beat in range(4):
            out.append(_nt(b + beat, 0.35, 84 if beat in (0, 2) else 83, 114 if beat == 0 else 98))
            out.append(_nt(b + beat + 0.5, 0.25, 82, 82))
        if bar % 4 == 3:
            # Syncopated festive 16th sleigh flourish at end of every 4-bar phrase
            for s in (2.5, 2.75, 3.0, 3.25, 3.5, 3.75):
                out.append(_nt(b + s, 0.20, 84 if s >= 3.5 else 83, 108 if s >= 3.5 else 92))
    return out


def _maracas_rave_16bar() -> list[dict[str, Any]]:
    """Relentless 16th-note PhISEM wooden Maracas (`70` fwd / `71` back) & Cabasa (`69`) rave groove!"""
    out: list[dict[str, Any]] = []
    for bar in range(16):
        b = bar * 4.0
        for step in range(16):
            t = b + step * 0.25
            if step in (12, 13, 14, 15) and bar % 2 == 1:
                p, vel = 69, 96 if step % 2 == 0 else 80  # tight cabasa ratchet fill
            else:
                p = 70 if step % 2 == 0 else 71
                vel = 112 if step % 4 == 2 else (94 if step % 4 == 0 else 74)
            out.append(_nt(t, 0.20, p, vel))
    return out


def _tambourine_rave_16bar() -> list[dict[str, Any]]:
    """Slapping Rave Tambourine (`54` skin slap on 2 & 4, `55` wrist shakes on offbeats, `56` rim clicks)!"""
    out: list[dict[str, Any]] = []
    for bar in range(16):
        b = bar * 4.0
        out.append(_nt(b + 0.5, 0.30, 55, 86))
        out.append(_nt(b + 1.0, 0.40, 54, 116))  # Beat 2 big palm slap + brass zills!
        out.append(_nt(b + 1.5, 0.28, 56, 82))   # Wooden rim click
        out.append(_nt(b + 2.5, 0.30, 55, 90))
        out.append(_nt(b + 3.0, 0.40, 54, 120))  # Beat 4 big palm slap!
        out.append(_nt(b + 3.5, 0.28, 55, 94))
        if bar % 4 == 3:
            out.append(_nt(b + 3.75, 0.20, 54, 112))
    return out


def _holiday_breakdown_16bar() -> list[dict[str, Any]]:
    """Act IV: Dreamy snowy Sleigh Bells & Tambourine shakes -> frantic 8-bar sleigh/tambourine acceleration buildup!"""
    out: list[dict[str, Any]] = []
    # Bars 1..8: Gentle snowy winter chimes/shakes
    for bar in range(8):
        b = bar * 4.0
        out.append(_nt(b + 0.0, 0.50, 82, 78))
        out.append(_nt(b + 2.0, 0.45, 55, 72))
    # Bars 9..16: Insane holiday percussion buildup (`1/2 -> 1/4 -> 1/8 -> 1/16`)!
    for bar in range(8, 10):
        b = bar * 4.0
        for t in (0.0, 2.0):
            out.append(_nt(b + t, 0.4, 83, 92))
            out.append(_nt(b + t + 1.0, 0.35, 54, 88))
    for bar in range(10, 12):
        b = bar * 4.0
        for beat in range(4):
            out.append(_nt(b + beat, 0.3, 83 if beat % 2 == 0 else 54, 98 + beat * 3))
            out.append(_nt(b + beat + 0.5, 0.25, 70, 84))
    for bar in range(12, 14):
        b = bar * 4.0
        for i in range(8):
            out.append(_nt(b + i * 0.5, 0.22, 84 if i % 2 == 0 else 54, 104 + i * 2))
            out.append(_nt(b + i * 0.5 + 0.25, 0.16, 69, 88))
    for bar in range(14, 16):
        b = bar * 4.0
        steps = 16 if bar == 14 else 12
        for i in range(steps):
            p = 84 if i % 3 == 0 else (54 if i % 3 == 1 else 69)
            out.append(_nt(b + i * 0.25, 0.15, p, min(124, 104 + i * 2)))
    out.append(_nt(63.0, 0.5, 84, 127))  # GIANT SLEIGH BELL HIT RIGHT BEFORE JANUARY DROP!
    out.append(_nt(63.0, 0.5, 54, 127))
    return out


# ── Filthy 146 BPM Acid 303 & Sub Bass (`Em | C | D | Bm`, 4 bars each) ────

def _acid_303_main_16bar(*, hot: bool = False) -> list[dict[str, Any]]:
    """Warehouse 16th-note Acid 303 squelch bassline over `Em -> C -> D -> Bm`."""
    blocks = [
        (0,  [40, 40, 52, 40, 43, 40, 47, 52, 40, 40, 52, 43, 47, 40, 50, 47]),  # Em
        (4,  [36, 36, 48, 36, 40, 36, 43, 48, 36, 36, 48, 40, 43, 36, 47, 43]),  # C
        (8,  [38, 38, 50, 38, 42, 38, 45, 50, 38, 38, 50, 42, 45, 38, 48, 45]),  # D
        (12, [35, 35, 47, 35, 38, 35, 42, 47, 35, 35, 47, 38, 42, 35, 45, 42]),  # Bm
    ]
    out: list[dict[str, Any]] = []
    for sb_bar, seq in blocks:
        for rep in range(4):
            b = (sb_bar + rep) * 4.0
            for i, p in enumerate(seq):
                if i in (1, 9):
                    continue  # rhythmic breathing gap for 146 BPM kick punch
                accent = i in (2, 7, 10, 14)
                vel = (124 if hot else 116) if accent else (84 if hot else 76)
                out.append(_nt(b + i * 0.25, 0.21, p, vel))
    return out


def _acid_square_arp_16bar() -> list[dict[str, Any]]:
    """Offbeat Hollow Square 303 counter-arp weaving an octave higher."""
    blocks = [
        (0,  [52, 55, 59, 64]),  # Em
        (4,  [48, 52, 55, 60]),  # C
        (8,  [50, 54, 57, 62]),  # D
        (12, [47, 50, 54, 59]),  # Bm
    ]
    out: list[dict[str, Any]] = []
    for sb_bar, chord in blocks:
        for rep in range(4):
            b = (sb_bar + rep) * 4.0
            for i in range(8):
                t = b + i * 0.5 + 0.25
                p = chord[(i + rep) % 4]
                vel = 114 if i in (1, 5, 7) else 78
                out.append(_nt(t, 0.20, p, vel))
    return out


def _minimoog_sub_16bar() -> list[dict[str, Any]]:
    blocks = [(0, 40, 47), (4, 36, 43), (8, 38, 45), (12, 35, 42)]
    out: list[dict[str, Any]] = []
    for sb_bar, root, fifth in blocks:
        for rep in range(4):
            b = (sb_bar + rep) * 4.0
            out.append(_nt(b + 0.5, 1.0, root, 108))   # classic offbeat pumping rave bass!
            out.append(_nt(b + 2.5, 1.0, root, 104))
            if rep == 3:
                out.append(_nt(b + 3.5, 0.45, fifth, 112))
    return out


# ── Cheeky Festive Winter-Rave Hooks & Chimes! ─────────────────────────────

def _bronze_chime_intro_16bar() -> list[dict[str, Any]]:
    """Frosty innocent winter bell motif (`E5-G5-B5-A5-G5-F#5`) that gets hijacked by the rave!"""
    return [
        # Bars 1..4 (innocent snowy intro!)
        _nt(0.0, 1.0, 76, 86), _nt(1.0, 1.0, 79, 88), _nt(2.0, 1.5, 83, 94), _nt(3.5, 0.5, 81, 82),
        _nt(4.0, 1.0, 79, 88), _nt(5.0, 1.0, 78, 84), _nt(6.0, 2.0, 76, 86),
        _nt(8.0, 1.0, 76, 88), _nt(9.0, 1.0, 79, 90), _nt(10.0, 1.5, 84, 96), _nt(11.5, 0.5, 83, 86),
        _nt(12.0, 1.0, 81, 90), _nt(13.0, 1.0, 79, 86), _nt(14.0, 2.0, 78, 88),
        # Bars 5..16 (glittering chimes above the kicking rave intro!)
        _nt(16.0, 2.0, 76, 92), _nt(20.0, 2.0, 83, 90), _nt(24.0, 2.0, 79, 92), _nt(28.0, 2.0, 81, 90),
        _nt(32.0, 2.0, 84, 96), _nt(36.0, 2.0, 79, 90), _nt(40.0, 2.0, 83, 94), _nt(44.0, 2.0, 78, 92),
        _nt(48.0, 1.0, 83, 96), _nt(49.0, 1.0, 86, 98), _nt(50.0, 2.0, 88, 102),
        _nt(56.0, 1.0, 86, 96), _nt(57.0, 1.0, 83, 94), _nt(58.0, 2.0, 81, 96),
    ]


def _moog_rave_hook_16bar() -> list[dict[str, Any]]:
    """Infectious bouncy 90s Euro-Rave festive Moog lead over `Em | C | D | Bm`!"""
    return [
        # Em (beats 0..16)
        _nt(0.0, 0.75, 76, 108), _nt(0.75, 0.75, 79, 104), _nt(1.5, 0.5, 83, 112), _nt(2.0, 1.0, 83, 106), _nt(3.0, 0.5, 81, 98), _nt(3.5, 0.5, 79, 96),
        _nt(4.0, 0.75, 76, 106), _nt(4.75, 0.75, 79, 102), _nt(5.5, 0.5, 81, 108), _nt(6.0, 1.5, 79, 104),
        _nt(8.0, 0.75, 76, 110), _nt(8.75, 0.75, 79, 106), _nt(9.5, 0.5, 83, 114), _nt(10.0, 1.0, 86, 116), _nt(11.0, 0.5, 83, 104), _nt(11.5, 0.5, 81, 100),
        _nt(12.0, 1.5, 83, 112), _nt(14.0, 1.5, 79, 102),
        # C (beats 16..32)
        _nt(16.0, 0.75, 72, 108), _nt(16.75, 0.75, 76, 104), _nt(17.5, 0.5, 79, 112), _nt(18.0, 1.0, 84, 116), _nt(19.0, 0.5, 83, 104), _nt(19.5, 0.5, 79, 100),
        _nt(20.0, 0.75, 76, 106), _nt(20.75, 0.75, 79, 104), _nt(21.5, 0.5, 84, 114), _nt(22.0, 1.5, 83, 108),
        _nt(24.0, 0.75, 79, 110), _nt(24.75, 0.75, 84, 112), _nt(25.5, 0.5, 86, 116), _nt(26.0, 1.0, 88, 120), _nt(27.0, 0.5, 86, 108), _nt(27.5, 0.5, 84, 104),
        _nt(28.0, 2.0, 84, 112), _nt(30.0, 1.5, 79, 102),
        # D (beats 32..48)
        _nt(32.0, 0.75, 74, 108), _nt(32.75, 0.75, 78, 106), _nt(33.5, 0.5, 81, 114), _nt(34.0, 1.0, 86, 118), _nt(35.0, 0.5, 84, 106), _nt(35.5, 0.5, 81, 102),
        _nt(36.0, 0.75, 78, 108), _nt(36.75, 0.75, 81, 106), _nt(37.5, 0.5, 86, 116), _nt(38.0, 1.5, 84, 110),
        _nt(40.0, 0.75, 81, 112), _nt(40.75, 0.75, 86, 116), _nt(41.5, 0.5, 88, 120), _nt(42.0, 1.0, 90, 122), _nt(43.0, 0.5, 88, 110), _nt(43.5, 0.5, 86, 106),
        _nt(44.0, 2.0, 86, 116), _nt(46.0, 1.5, 81, 104),
        # Bm (beats 48..64 -> climbs right back to Em!)
        _nt(48.0, 0.75, 71, 108), _nt(48.75, 0.75, 74, 104), _nt(49.5, 0.5, 78, 112), _nt(50.0, 1.0, 83, 116), _nt(51.0, 0.5, 81, 106), _nt(51.5, 0.5, 78, 102),
        _nt(52.0, 1.5, 79, 108), _nt(54.0, 1.5, 78, 104),
        _nt(56.0, 0.5, 78, 108), _nt(56.5, 0.5, 79, 110), _nt(57.0, 0.5, 81, 112), _nt(57.5, 0.5, 83, 116),
        _nt(58.0, 1.0, 86, 120), _nt(59.0, 1.0, 88, 122), _nt(60.0, 2.5, 83, 114),
    ]


def _polysaw_rave_stabs_16bar() -> list[dict[str, Any]]:
    """Massive 90s Finnish Euro-Rave offbeat Polysaw chord stabs (`Em | C | D | Bm`)."""
    blocks = [
        (0,  [64, 67, 71]),  # Em
        (4,  [60, 64, 67]),  # C
        (8,  [62, 66, 69]),  # D
        (12, [59, 62, 66]),  # Bm
    ]
    out: list[dict[str, Any]] = []
    for sb_bar, ch in blocks:
        for rep in range(4):
            b = (sb_bar + rep) * 4.0
            for off, dur, vel in ((0.0, 0.6, 94), (0.75, 0.5, 88), (1.5, 0.7, 98), (2.5, 0.5, 86), (3.0, 0.75, 92)):
                for p in ch:
                    out.append(_nt(b + off, dur, p, vel))
    return out


def _breakdown_pad_16bar() -> list[dict[str, Any]]:
    """Snowy winter cathedral pad (`C | G | D | Em | C | G | B7 | B7`)."""
    prog = [
        (0,  [48, 55, 64]),  # C
        (2,  [55, 59, 62]),  # G
        (4,  [50, 57, 66]),  # D
        (6,  [52, 59, 67]),  # Em
        (8,  [48, 55, 64]),  # C
        (10, [55, 59, 67]),  # G
        (12, [47, 54, 63]),  # B
        (14, [47, 57, 63]),  # B7 tension!
    ]
    return [_nt(sb * 4.0, 7.8, p, 82) for sb, ps in prog for p in ps]


def _breakdown_chimes_16bar() -> list[dict[str, Any]]:
    """Sparkling winter Bronze Bell melody floating over the snowy breakdown."""
    return [
        _nt(0.0, 2.0, 84, 88), _nt(2.0, 2.0, 83, 84), _nt(4.0, 3.5, 79, 86),
        _nt(8.0, 2.0, 83, 88), _nt(10.0, 2.0, 81, 84), _nt(12.0, 3.5, 79, 86),
        _nt(16.0, 2.0, 81, 90), _nt(18.0, 2.0, 86, 94), _nt(20.0, 3.5, 83, 90),
        _nt(24.0, 2.0, 79, 86), _nt(26.0, 2.0, 76, 84), _nt(28.0, 3.5, 83, 90),
        _nt(32.0, 1.5, 84, 92), _nt(34.0, 1.5, 88, 96), _nt(36.0, 3.5, 86, 94),
        _nt(40.0, 1.5, 83, 92), _nt(42.0, 1.5, 86, 96), _nt(44.0, 3.5, 91, 100),
        _nt(48.0, 2.0, 90, 102), _nt(50.0, 2.0, 87, 98), _nt(52.0, 3.5, 83, 96),
        _nt(56.0, 1.0, 83, 100), _nt(57.0, 1.0, 87, 104), _nt(58.0, 2.0, 90, 108), _nt(60.0, 3.0, 95, 114),
    ]


def _acid_buildup_8bar() -> list[dict[str, Any]]:
    """Act IV Bars 57..64: Screaming rising Acid 303 over `C -> G -> B7` launching the January Drop!"""
    chords = [
        (0, [36, 36, 48, 36, 43, 36, 48, 40]),
        (2, [43, 43, 55, 43, 50, 43, 55, 47]),
        (4, [35, 35, 47, 35, 42, 35, 47, 39]),
        (6, [47, 47, 59, 47, 54, 47, 59, 63]),
    ]
    out: list[dict[str, Any]] = []
    for sb_bar, seq in chords:
        for rep in range(2):
            b = (sb_bar + rep) * 4.0
            ramp = (sb_bar + rep) / 7.0
            for i, p in enumerate(seq):
                vel = int(72 + 52 * ramp) if i in (0, 2, 6) else int(58 + 38 * ramp)
                out.append(_nt(b + i * 0.5, 0.30, p, vel))
    return out


# ── Warehouse 146 BPM Rave Drums & Drop Impacts ────────────────────────────

def _drums_intro_12bar() -> list[dict[str, Any]]:
    """Enters at Bar 5 (beats 16..64) smashing straight through the innocent sleigh bells!"""
    out: list[dict[str, Any]] = []
    for bar in range(12):
        b = bar * 4.0
        for beat in range(4):
            out.append(_nt(b + beat, 0.38, 36, 120))
            if bar >= 4:
                out.append(_nt(b + beat + 0.5, 0.22, 46, 86))
        if bar >= 8:
            out.append(_nt(b + 1.0, 0.30, 39, 102))
            out.append(_nt(b + 3.0, 0.30, 39, 106))
        if bar == 11:
            for s in range(4):
                out.append(_nt(b + 3.0 + s * 0.25, 0.18, 38, 96 + s * 8))
    return out


def _drums_rave_16bar() -> list[dict[str, Any]]:
    """Relentless 146 BPM warehouse kick, snare+clap backbeat & crisp offbeat hats."""
    out: list[dict[str, Any]] = []
    for bar in range(16):
        b = bar * 4.0
        for beat in range(4):
            out.append(_nt(b + beat, 0.38, 36, 122))
            out.append(_nt(b + beat + 0.5, 0.24, 46, 88))
            out.append(_nt(b + beat + 0.25, 0.14, 42, 58))
        out.append(_nt(b + 1.0, 0.32, 38, 108))
        out.append(_nt(b + 1.0, 0.32, 39, 98))
        out.append(_nt(b + 3.0, 0.32, 38, 112))
        out.append(_nt(b + 3.0, 0.32, 39, 102))
        if bar in (7, 15):
            for s in range(4):
                out.append(_nt(b + 3.0 + s * 0.25, 0.18, 38, 96 + s * 8))
    return out


def _drums_buildup_8bar() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for bar in range(2):
        for t in (0.0, 2.0):
            out.append(_nt(bar * 4.0 + t, 0.28, 38, 78 + bar * 8))
    for bar in range(2, 4):
        for beat in range(4):
            out.append(_nt(bar * 4.0 + beat, 0.24, 38, 88 + (bar - 2) * 8 + beat * 2))
    for bar in range(4, 6):
        for i in range(8):
            out.append(_nt(bar * 4.0 + i * 0.5, 0.18, 38, 96 + (bar - 4) * 8 + i * 2))
    for bar in range(6, 8):
        steps = 16 if bar == 6 else 12
        for i in range(steps):
            out.append(_nt(bar * 4.0 + i * 0.25, 0.14, 38, min(124, 104 + i * 2)))
    out.append(_nt(31.0, 0.35, 39, 124))
    return out


def _drums_outro_12bar() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for bar in range(12):
        b = bar * 4.0
        for beat in range(4):
            out.append(_nt(b + beat, 0.38, 36, 116 if bar < 8 else 102))
        if bar < 8:
            out.append(_nt(b + 1.0, 0.30, 39, 96))
            out.append(_nt(b + 3.0, 0.30, 39, 100))
    return out


def _cymbals_16bar() -> list[dict[str, Any]]:
    return [_nt(0.0, 3.0, 57, 112), _nt(32.0, 3.0, 49, 96), _nt(60.0, 2.0, 55, 86)]


def _hull_drop_4bar() -> list[dict[str, Any]]:
    return [_nt(0.0, 5.5, 40, 114)]  # E2 glacial iron impact launching the Drop!


SANTA_LYRICS = "Joulupukki ilmoittaa: kaikki porot joraamaan!"


def _santa_announcement_4bar() -> list[dict[str, Any]]:
    """Exact 1:1 14-syllable Finnish SVS v2 Santa Claus rave announcement (`4 bars = 16 beats @ 146 BPM`)."""
    spec = [
        (0.50, 0.70, 52), (1.25, 0.65, 52), (2.00, 0.70, 55), (2.75, 0.70, 55),
        (4.00, 0.75, 57), (4.75, 0.90, 59), (5.75, 1.50, 59),
        (8.50, 0.75, 59), (9.25, 0.65, 57), (10.00, 0.70, 55), (10.75, 0.75, 57),
        (11.75, 0.70, 59), (12.50, 1.00, 62), (13.50, 2.00, 64),
    ]
    notes = [_nt(sb, dur, p, 116) for sb, dur, p in spec]
    rep = align_lyrics_to_notes(SANTA_LYRICS, notes)
    if rep.status != "exact":
        raise AssertionError(f"1:1 Finnish alignment mismatch: {rep}")
    for nt, pair in zip(notes, rep.pairs):
        nt["lyric"] = pair.syllable
    return notes


def _outro_holiday_16bar() -> list[dict[str, Any]]:
    """Strips down to galloping Sleigh Bells + Maracas -> one cheeky final Sleigh Bell & Tambourine shake at the very end!"""
    out: list[dict[str, Any]] = []
    for bar in range(12):
        b = bar * 4.0
        for beat in range(4):
            out.append(_nt(b + beat, 0.35, 84 if beat == 0 else 83, 106 if beat == 0 else 88))
            out.append(_nt(b + beat + 0.5, 0.22, 70 if beat % 2 == 0 else 71, 86))
        if bar < 8:
            out.append(_nt(b + 1.0, 0.35, 54, 104))
            out.append(_nt(b + 3.0, 0.35, 54, 108))
    # Bars 13..15: final lonely snowy sleigh bells & cheeky tambourine slap in January!
    out.append(_nt(48.0, 0.5, 83, 94))
    out.append(_nt(50.0, 0.5, 82, 82))
    out.append(_nt(52.0, 0.6, 84, 108))
    out.append(_nt(52.0, 0.5, 54, 106))
    return out


def build_joulurave(out_dir: Path, *, render: bool = True, bounce: bool = True) -> dict[str, Any]:
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    g = ProvenanceGraph()
    store = AudioBlobStore(out_dir / "audio")
    engines: dict[str, AudioEngine] = {
        "guide_synth": GuideSynthEngine(),
        "wasm_synth": WasmSynthEngine(),
    }
    if render:
        engines["finnish_svs"] = FinnishSVSEngine()
    runner = StudioRunner(store, engines=engines)

    # ── Canonical Project Globals ────────────────────────────────────────
    bpm_n = g.create_node("decimal", {"value": BPM, "unit": "bpm"}, node_id="bpm", name="Project BPM")
    key_n = g.create_node("text", {"role": "key", "value": KEY, "language": ""}, node_id="key", name="Project Key")
    title_n = g.create_node("text", {"role": "title", "value": "Joulurave (Julkaisu Tammikuussa)", "language": "fi"}, node_id="title", name="Song Title")
    notes_n = g.create_node(
        "text",
        {
            "role": "notes",
            "language": "fi",
            "value": (
                "Joulurave — Julkaisu Tammikuussa! (146 BPM, E-molli, 96 tahtia).\n"
                "Uusi fyysisesti mallinnettu stereokasetti `gestate_shaker_bells_v1` (Joulukulkuset, Marakassi & Tamburiini)\n"
                "täysin niille sopimattomassa 146 BPM 90-luvun happorave-tykityksessä!"
            ),
        },
        node_id="notes",
        name="Song Notes",
    )
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)
    g.bind_tag("project.title", title_n.id)
    g.bind_tag("project.notes", notes_n.id)

    # ── Voices ───────────────────────────────────────────────────────────
    def mk_voice(vid: str, name: str, cart_id: str, knobs: dict[str, float], caption: str, tail_sec: float = 1.8) -> str:
        return g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": caption,
                "engine_id": "wasm_synth" if render else "guide_synth",
                "model_ref": cart_id,
                "default_params": {"cartridge_id": cart_id, "knobs": knobs, "tail_sec": tail_sec},
            },
            node_id=vid,
            name=name,
        ).id

    v_sleigh = mk_voice(
        "v_sleigh", "Joulukulkuset (Winter Sleigh)", "gestate_shaker_bells_v1",
        {"shimmer": 0.78, "shake": 0.64, "body": 0.44, "room": 0.30},
        "Sparkling stereo sleigh bells galloping at 146 BPM", tail_sec=1.6,
    )
    v_maracas = mk_voice(
        "v_maracas", "Marakassi & Cabasa", "gestate_shaker_bells_v1",
        {"shimmer": 0.52, "shake": 0.46, "body": 0.70, "room": 0.14},
        "PhISEM wooden gourd maracas & cabasa 16th groove", tail_sec=1.2,
    )
    v_tamb = mk_voice(
        "v_tamb", "Rave Tamburiini", "gestate_shaker_bells_v1",
        {"shimmer": 0.84, "shake": 0.44, "body": 0.64, "room": 0.22},
        "Punchy hand-slap tambourine & bright brass zills", tail_sec=1.4,
    )
    v_acid_classic = mk_voice(
        "v_acid_classic", "Acid 303 (Tonttu Squelch)", "gestate_acid_303_v1",
        {"wave": 0.0, "cutoff": 0.36, "resonance": 0.82, "env_mod": 0.80, "decay_knob": 0.40, "drive_knob": 0.56},
        "Classic squelching TB-303 bassline", tail_sec=1.5,
    )
    v_acid_rave = mk_voice(
        "v_acid_rave", "Acid 303 (Poro Overdrive)", "gestate_acid_303_v1",
        {"wave": 0.18, "cutoff": 0.44, "resonance": 0.88, "env_mod": 0.86, "decay_knob": 0.48, "drive_knob": 0.82},
        "Screaming warehouse acid 303 overdrive", tail_sec=1.6,
    )
    v_acid_sq = mk_voice(
        "v_acid_sq", "Acid 303 (Hollow Square)", "gestate_acid_303_v1",
        {"wave": 1.0, "cutoff": 0.36, "resonance": 0.82, "env_mod": 0.78, "decay_knob": 0.32, "drive_knob": 0.52},
        "Rubbery hollow square 303 counter-arp", tail_sec=1.3,
    )
    v_moog_lead = mk_voice(
        "v_moog_lead", "Moog Rave Hook", "gestate_moog_sub_v1",
        {"wave": 0.76, "fat": 0.72, "cutoff": 0.66, "resonance": 0.50, "env_mod": 0.56, "shape": 0.48},
        "Classic fat Minimoog 90s rave lead", tail_sec=1.6,
    )
    v_raw_saw = mk_voice(
        "v_raw_saw", "Raw Saw Holiday Anthem", "gestate_moog_sub_v1",
        {"wave": 0.67, "fat": 0.36, "cutoff": 0.78, "resonance": 0.30, "env_mod": 0.44, "shape": 0.44},
        "Cutting raw sawtooth rave octave counter-lead", tail_sec=1.6,
    )
    v_moog_sub = mk_voice(
        "v_moog_sub", "Minimoog Offbeat Sub", "gestate_moog_sub_v1",
        {"wave": 0.70, "fat": 0.88, "cutoff": 0.30, "resonance": 0.38, "env_mod": 0.66, "shape": 0.22},
        "Pumping 146 BPM offbeat rave sub-bass", tail_sec=1.3,
    )
    v_polysaw = mk_voice(
        "v_polysaw", "Euro-Rave Polysaw", "gestate_polysaw_v1",
        {"cutoff": 0.58, "resonance": 0.46, "detune": 0.44, "drive_amt": 0.22},
        "Classic 90s detuned Euro-Rave polysaw stabs", tail_sec=1.5,
    )
    v_chimes = mk_voice(
        "v_chimes", "Frosty Winter Bells", "gestate_bronze_bell_v1",
        {"bell_bright": 0.76, "strike": 0.70, "decay_knob": 0.62},
        "Crystalline festive winter bronze bells", tail_sec=2.6,
    )
    v_pad = mk_voice(
        "v_pad", "Snowy Cathedral Pad", "gestate_stereopad_v1",
        {"brightness": 0.58, "detune_amt": 0.46, "spread_amt": 0.76, "reverb_mix": 0.50},
        "Lush snowy breakdown stereo pad", tail_sec=2.5,
    )
    v_drums = mk_voice("v_drums", "Warehouse 146 Drums", "gestate_drums_v1", {}, "146 BPM rave drums", tail_sec=1.2)
    v_cymbals = mk_voice(
        "v_cymbals", "B20 Rave Cymbals", "gestate_cymbal_plate_v1",
        {"plate_bright": 0.70, "turbulence": 0.68, "decay_knob": 0.74}, "B20 drop crashes", tail_sec=3.0,
    )
    v_hull = mk_voice(
        "v_hull", "January Drop Hull", "gestate_monolith_bell_v1",
        {"alloy": 0.86, "clang": 0.84, "grit": 0.70, "decay_knob": 0.88, "abyss": 0.64},
        "Colossal freezing iron impact on drops", tail_sec=5.5,
    )
    santa_ref = REPO_ROOT / "models" / "voices" / "fi_bass_folk.flac"
    v_santa = g.create_node(
        "voice",
        {
            "name": "Joulupukki (SVS v2)",
            "role": "vocal",
            "caption": "deep booming Finnish Santa Claus rave MC announcer vocal, crystal clear diction",
            "engine_id": "finnish_svs" if render else "guide_synth",
            "model_ref": "finnish_svs_v2" if render else "default",
            "reference_audio_path": str(santa_ref.resolve()) if santa_ref.is_file() else "",
            "default_params": {
                "steps": 24,
                "guidance_scale": 2.1,
                "expression_mode": "flow",
                "expression_strength": 0.45,
                "tail_sec": 0.8,
            },
        },
        node_id="v_santa",
        name="Joulupukki (SVS v2)",
    ).id

    # ── Phrases ──────────────────────────────────────────────────────────
    def mk_ph(pid: str, name: str, bars: int, notes: list[dict[str, Any]], lyrics: str = "") -> str:
        payload: dict[str, Any] = {"name": name, "length_bars": bars, "notes": notes}
        if lyrics:
            lyr_n = g.create_node("text", {"value": lyrics, "language": "fi", "role": "lyrics"}, name=f"Lyrics: {name}")
            payload["lyrics_node_id"] = lyr_n.id
            payload["language"] = "fi"
        return g.create_node("phrase", payload, node_id=pid, name=name).id

    p_sl_in = mk_ph("p_sleigh_intro", "Joulukulkuset Intro (16b)", 16, _sleigh_intro_16bar())
    p_sl_rv = mk_ph("p_sleigh_rave", "Joulukulkuset Rave (16b)", 16, _sleigh_rave_16bar())
    p_mar_16 = mk_ph("p_maracas_rave", "Marakassi 16ths (16b)", 16, _maracas_rave_16bar())
    p_tmb_16 = mk_ph("p_tamb_rave", "Tamburiini Rave (16b)", 16, _tambourine_rave_16bar())
    p_hol_br = mk_ph("p_holiday_break", "Holiday Breakdown+Roll (16b)", 16, _holiday_breakdown_16bar())
    p_hol_ou = mk_ph("p_holiday_outro", "Kuusi Ulos Perc (16b)", 16, _outro_holiday_16bar())

    p_ac_16 = mk_ph("p_acid_main", "Acid 303 Main (16b)", 16, _acid_303_main_16bar(hot=False))
    p_ac_ht = mk_ph("p_acid_hot", "Acid 303 Overdrive (16b)", 16, _acid_303_main_16bar(hot=True))
    p_ac_sq = mk_ph("p_acid_sq", "Square 303 Arp (16b)", 16, _acid_square_arp_16bar())
    p_ac_bl = mk_ph("p_acid_build", "Acid Buildup (8b)", 8, _acid_buildup_8bar())
    p_ac_in = mk_ph("p_acid_intro", "Acid Intro (12b)", 12, [n for n in _acid_303_main_16bar(hot=False) if n["start_beat"] < 48.0])
    p_ac_ou = mk_ph("p_acid_outro", "Acid Outro (12b)", 12, [n for n in _acid_303_main_16bar(hot=False) if n["start_beat"] < 48.0])

    p_hk_16 = mk_ph("p_moog_hook", "Moog Festive Hook (16b)", 16, _moog_rave_hook_16bar())
    p_sub_16 = mk_ph("p_moog_sub", "Minimoog Sub (16b)", 16, _minimoog_sub_16bar())
    p_ply_16 = mk_ph("p_polysaw_stabs", "Polysaw Stabs (16b)", 16, _polysaw_rave_stabs_16bar())
    p_chm_in = mk_ph("p_chimes_intro", "Winter Chimes Intro (16b)", 16, _bronze_chime_intro_16bar())
    p_chm_br = mk_ph("p_chimes_break", "Winter Chimes Breakdown (16b)", 16, _breakdown_chimes_16bar())
    p_pad_br = mk_ph("p_pad_break", "Snowy Pad Breakdown (16b)", 16, _breakdown_pad_16bar())

    p_drm_in = mk_ph("p_drums_intro", "Rave Drums Intro (12b)", 12, _drums_intro_12bar())
    p_drm_16 = mk_ph("p_drums_rave", "Rave Drums Full (16b)", 16, _drums_rave_16bar())
    p_drm_bl = mk_ph("p_drums_build", "Rave Snare Roll (8b)", 8, _drums_buildup_8bar())
    p_drm_ou = mk_ph("p_drums_outro", "Rave Drums Outro (12b)", 12, _drums_outro_12bar())
    p_cym_16 = mk_ph("p_cymbals_16", "B20 Crashes (16b)", 16, _cymbals_16bar())
    p_hul_dr = mk_ph("p_hull_drop", "January Drop Hull (4b)", 4, _hull_drop_4bar())
    p_santa = mk_ph("p_santa_call", "Joulupukki Ilmoittaa (4b)", 4, _santa_announcement_4bar(), lyrics=SANTA_LYRICS)

    # ── Render All Takes ─────────────────────────────────────────────────
    def r_take(pid: str, vid: str, seed_i: int, *, eng_id: str | None = None) -> str:
        eid = eng_id if eng_id else ("wasm_synth" if render else "guide_synth")
        return runner.render_realization(g, pid, vid, engine_id=eid, seed=seed_i).node.id

    print("[joulurave] Rendering 25 WASM takes + Finnish SVS v2 Santa Claus announcement...", flush=True)
    r_sl_in = r_take(p_sl_in, v_sleigh, 101)
    r_sl_rv = r_take(p_sl_rv, v_sleigh, 102)
    r_mar_16 = r_take(p_mar_16, v_maracas, 103)
    r_tmb_16 = r_take(p_tmb_16, v_tamb, 104)
    r_hol_br = r_take(p_hol_br, v_sleigh, 105)
    r_hol_ou = r_take(p_hol_ou, v_sleigh, 106)

    r_ac_in = r_take(p_ac_in, v_acid_classic, 201)
    r_ac_16 = r_take(p_ac_16, v_acid_classic, 202)
    r_ac_ht = r_take(p_ac_ht, v_acid_rave, 203)
    r_ac_sq = r_take(p_ac_sq, v_acid_sq, 204)
    r_ac_bl = r_take(p_ac_bl, v_acid_rave, 205)
    r_ac_ou = r_take(p_ac_ou, v_acid_classic, 206)

    r_hk_mg = r_take(p_hk_16, v_moog_lead, 301)
    r_hk_sw = r_take(p_hk_16, v_raw_saw, 302)
    r_sub_16 = r_take(p_sub_16, v_moog_sub, 303)
    r_ply_16 = r_take(p_ply_16, v_polysaw, 304)
    r_chm_in = r_take(p_chm_in, v_chimes, 401)
    r_chm_br = r_take(p_chm_br, v_chimes, 402)
    r_pad_br = r_take(p_pad_br, v_pad, 403)

    r_drm_in = r_take(p_drm_in, v_drums, 501)
    r_drm_16 = r_take(p_drm_16, v_drums, 502)
    r_drm_bl = r_take(p_drm_bl, v_drums, 503)
    r_drm_ou = r_take(p_drm_ou, v_drums, 504)
    r_cym_16 = r_take(p_cym_16, v_cymbals, 601)
    r_hul_dr = r_take(p_hul_dr, v_hull, 701)
    r_santa = r_take(p_santa, v_santa, 42, eng_id="finnish_svs" if render else "guide_synth")

    if render:
        engines["wasm_synth"].close()  # type: ignore[attr-defined]
        engines["finnish_svs"].close()  # type: ignore[attr-defined]

    # ── Warehouse Joulurave Mixer ────────────────────────────────────────
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, name=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, name=lbl).id

    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Winter Rave Hall",
            "channel_key": "rave_hall",
            "gain_node_id": _dec(-3.8, "dB", "Winter Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Winter Hall Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 260},
                    {
                        "type": "wasm_fx",
                        "enabled": True,
                        "cartridge_id": "gestate_shimmer_reverb_v1",
                        "knobs": {"wet": 0.90, "decay": 0.72, "shimmer": 0.28, "tone": 0.62},
                    },
                ],
                "custom",
                "Winter Hall FX",
            ),
        },
        node_id="ch_hall",
        name="Winter Rave Hall",
    ).id

    def mk_ch(cid: str, key: str, name: str, gain_db: float, pan: float, hall_send: float, fx_mods: list[dict[str, Any]]) -> str:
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
                        "target_channel_id": ch_hall,
                        "pre_fader": False,
                        "level_node_id": _dec(hall_send, "send", f"{name} Hall"),
                    }
                ],
            },
            node_id=cid,
            name=name,
        ).id

    ch_sleigh = mk_ch("ch_sleigh", "sleigh", "Joulukulkuset", -3.2, -0.10, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 800},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.4, "high_db": 1.2},
    ])
    ch_maracas = mk_ch("ch_maracas", "maracas", "Marakassi & Cabasa", -4.2, 0.24, 0.16, [
        {"type": "hpf", "enabled": True, "freq_hz": 900},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.8, "high_db": 1.0},
    ])
    ch_tamb = mk_ch("ch_tamb", "tamb", "Rave Tamburiini", -3.6, -0.22, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 140},
        {"type": "eq3", "enabled": True, "low_db": 0.5, "mid_db": 0.4, "high_db": 1.0},
    ])
    ch_acid_main = mk_ch("ch_acid_main", "acid_main", "Acid 303 Main", -2.4, -0.06, 0.14, [
        {"type": "hpf", "enabled": True, "freq_hz": 34},
        {"type": "eq3", "enabled": True, "low_db": 1.2, "mid_db": 1.0, "high_db": 0.6},
    ])
    ch_acid_sq = mk_ch("ch_acid_sq", "acid_sq", "Square 303 Arp", -6.5, 0.22, 0.20, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.6, "high_db": 0.8},
    ])
    ch_lead = mk_ch("ch_lead", "lead", "Moog & Saw Hook", -2.4, 0.06, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 1.2, "high_db": 0.8},
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_tapeloop_v1",
            "knobs": {"wet": 0.22, "time": 0.41, "decay": 0.46, "chalk": 0.22},
        },
    ])
    ch_chimes = mk_ch("ch_chimes", "chimes", "Winter Bells", -5.8, -0.16, 0.44, [
        {"type": "hpf", "enabled": True, "freq_hz": 320},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.2, "high_db": 1.2},
    ])
    ch_polysaw = mk_ch("ch_polysaw", "polysaw", "Euro-Rave Polysaw", -6.6, 0.14, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 190},
        {"type": "eq3", "enabled": True, "low_db": -2.2, "mid_db": -1.4, "high_db": 0.8},
    ])
    ch_pad = mk_ch("ch_pad", "pad", "Snowy Pad", -6.4, 0.0, 0.42, [
        {"type": "hpf", "enabled": True, "freq_hz": 160},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -1.4, "high_db": 0.8},
    ])
    ch_sub = mk_ch("ch_sub", "sub", "Minimoog Sub", -4.2, 0.0, 0.04, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.8, "mid_db": -2.6, "high_db": -3.2},
    ])
    ch_drums = mk_ch("ch_drums", "drums", "Warehouse 146 Drums", -1.0, 0.0, 0.10, [
        {"type": "hpf", "enabled": True, "freq_hz": 32},
        {"type": "eq3", "enabled": True, "low_db": 1.6, "mid_db": -1.2, "high_db": 1.0},
        {"type": "comp", "enabled": True, "threshold_db": -13.5, "ratio": 3.0, "attack_ms": 8.0, "release_ms": 100.0},
    ])
    ch_cymbals = mk_ch("ch_cymbals", "cymbals", "B20 Cymbals", -9.2, 0.18, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 440},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -1.0, "high_db": 0.8},
    ])
    ch_hull = mk_ch("ch_hull", "hull", "Drop Iron Impact", -7.2, 0.0, 0.40, [
        {"type": "hpf", "enabled": True, "freq_hz": 48},
        {"type": "eq3", "enabled": True, "low_db": 0.2, "mid_db": -1.8, "high_db": 1.0},
    ])
    ch_santa = mk_ch("ch_santa", "santa", "Joulupukki (SVS)", 1.6, 0.0, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 100},
        {"type": "eq3", "enabled": True, "low_db": -1.2, "mid_db": 2.4, "high_db": 2.0},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.2, "attack_ms": 6.0, "release_ms": 90.0},
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_tapeloop_v1",
            "knobs": {"wet": 0.18, "time": 0.41, "decay": 0.42, "chalk": 0.10},
        },
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Joulurave Master",
            "channel_ids": [
                ch_santa,
                ch_sleigh, ch_maracas, ch_tamb,
                ch_acid_main, ch_acid_sq, ch_lead, ch_chimes, ch_polysaw, ch_pad, ch_sub,
                ch_drums, ch_cymbals, ch_hull, ch_hall,
            ],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-12.5, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx(
                [{"type": "limiter", "enabled": True, "ceiling_db": -1.0}],
                "master",
                "Master Limiter",
            ),
        },
        node_id="mix_master",
        name="Joulurave Master",
    )
    g.bind_tag("project.master", "mix_master")

    # ── 96-Bar 146 BPM Joulurave Arrangement ─────────────────────────────
    g.create_node(
        "track",
        {
            "name": "Joulurave (Julkaisu Tammikuussa)",
            "length_bars": 96,
            "markers": [
                {"beat": 0, "label": "1. Kulkuset Latautuu (Intro)", "color": "#38BDF8"},
                {"beat": 64, "label": "2. Tonttu Acid (A1)", "color": "#F59E0B"},
                {"beat": 128, "label": "3. Poron Yliohjaus (A2)", "color": "#FB7185"},
                {"beat": 192, "label": "4. Jouluyön Tauko (B-osa)", "color": "#A78BFA"},
                {"beat": 256, "label": "5. Tammikuun Drop (Climax)", "color": "#34D399"},
                {"beat": 320, "label": "6. Kuusi Ulos (Outro)", "color": "#94A3B8"},
            ],
            "lanes": [
                {"lane_id": "lane_santa", "label": "Joulupukki (SVS)", "default_channel": "santa"},
                {"lane_id": "lane_sleigh", "label": "Joulukulkuset", "default_channel": "sleigh"},
                {"lane_id": "lane_maracas", "label": "Marakassi & Cabasa", "default_channel": "maracas"},
                {"lane_id": "lane_tamb", "label": "Rave Tamburiini", "default_channel": "tamb"},
                {"lane_id": "lane_lead", "label": "Moog & Saw Hook", "default_channel": "lead"},
                {"lane_id": "lane_chimes", "label": "Winter Bells", "default_channel": "chimes"},
                {"lane_id": "lane_polysaw", "label": "Euro-Rave Polysaw", "default_channel": "polysaw"},
                {"lane_id": "lane_pad", "label": "Snowy Pad", "default_channel": "pad"},
                {"lane_id": "lane_acid_main", "label": "Acid 303 Main", "default_channel": "acid_main"},
                {"lane_id": "lane_acid_sq", "label": "Square 303 Arp", "default_channel": "acid_sq"},
                {"lane_id": "lane_sub", "label": "Minimoog Sub", "default_channel": "sub"},
                {"lane_id": "lane_drums", "label": "Warehouse 146 Drums", "default_channel": "drums"},
                {"lane_id": "lane_cymbals", "label": "B20 Cymbals", "default_channel": "cymbals"},
                {"lane_id": "lane_hull", "label": "Drop Iron Impact", "default_channel": "hull"},
            ],
            "clips": [
                # === ACT I: 1. Kulkuset Latautuu (Bars 1..16, beats 0..64) ===
                # Bars 1..4 innocent snowy sleigh bells & winter chimes -> Bar 5 (beat 16) 146 BPM kick + acid SMASHES IN!
                {"clip_id": "a1_sleigh", "source_node_id": r_sl_in, "start_beat": 0.0, "lane_id": "lane_sleigh", "channel": "sleigh"},
                {"clip_id": "a1_chimes", "source_node_id": r_chm_in, "start_beat": 0.0, "lane_id": "lane_chimes", "channel": "chimes"},
                {"clip_id": "a1_drm", "source_node_id": r_drm_in, "start_beat": 16.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "a1_acid", "source_node_id": r_ac_in, "start_beat": 16.0, "lane_id": "lane_acid_main", "channel": "acid_main", "fade_in_sec": 0.3},
                {"clip_id": "a1_mar", "source_node_id": r_mar_16, "start_beat": 32.0, "trim_end_sec": 13.15, "lane_id": "lane_maracas", "channel": "maracas", "gain_db": -1.5},
                {"clip_id": "a1_santa", "source_node_id": r_santa, "start_beat": 48.0, "lane_id": "lane_santa", "channel": "santa", "gain_db": 1.2},

                # === ACT II: 2. Tonttu Acid (Main A1, Bars 17..32, beats 64..128) ===
                {"clip_id": "a2_hull", "source_node_id": r_hul_dr, "start_beat": 64.0, "lane_id": "lane_hull", "channel": "hull"},
                {"clip_id": "a2_sleigh", "source_node_id": r_sl_rv, "start_beat": 64.0, "lane_id": "lane_sleigh", "channel": "sleigh"},
                {"clip_id": "a2_mar", "source_node_id": r_mar_16, "start_beat": 64.0, "lane_id": "lane_maracas", "channel": "maracas"},
                {"clip_id": "a2_tamb", "source_node_id": r_tmb_16, "start_beat": 64.0, "lane_id": "lane_tamb", "channel": "tamb"},
                {"clip_id": "a2_acid", "source_node_id": r_ac_16, "start_beat": 64.0, "lane_id": "lane_acid_main", "channel": "acid_main"},
                {"clip_id": "a2_lead", "source_node_id": r_hk_mg, "start_beat": 64.0, "lane_id": "lane_lead", "channel": "lead"},
                {"clip_id": "a2_sub", "source_node_id": r_sub_16, "start_beat": 64.0, "lane_id": "lane_sub", "channel": "sub"},
                {"clip_id": "a2_drm", "source_node_id": r_drm_16, "start_beat": 64.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "a2_cym", "source_node_id": r_cym_16, "start_beat": 64.0, "lane_id": "lane_cymbals", "channel": "cymbals"},

                # === ACT III: 3. Poron Yliohjaus (Overdrive A2, Bars 33..48, beats 128..192) ===
                {"clip_id": "a3_sleigh", "source_node_id": r_sl_rv, "start_beat": 128.0, "lane_id": "lane_sleigh", "channel": "sleigh", "gain_db": 0.6},
                {"clip_id": "a3_mar", "source_node_id": r_mar_16, "start_beat": 128.0, "lane_id": "lane_maracas", "channel": "maracas", "gain_db": 0.5},
                {"clip_id": "a3_tamb", "source_node_id": r_tmb_16, "start_beat": 128.0, "lane_id": "lane_tamb", "channel": "tamb", "gain_db": 0.5},
                {"clip_id": "a3_acid", "source_node_id": r_ac_ht, "start_beat": 128.0, "lane_id": "lane_acid_main", "channel": "acid_main"},
                {"clip_id": "a3_acsq", "source_node_id": r_ac_sq, "start_beat": 128.0, "lane_id": "lane_acid_sq", "channel": "acid_sq"},
                {"clip_id": "a3_saw", "source_node_id": r_hk_sw, "start_beat": 128.0, "lane_id": "lane_lead", "channel": "lead", "gain_db": 0.5},
                {"clip_id": "a3_poly", "source_node_id": r_ply_16, "start_beat": 128.0, "lane_id": "lane_polysaw", "channel": "polysaw"},
                {"clip_id": "a3_sub", "source_node_id": r_sub_16, "start_beat": 128.0, "lane_id": "lane_sub", "channel": "sub"},
                {"clip_id": "a3_drm", "source_node_id": r_drm_16, "start_beat": 128.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "a3_cym", "source_node_id": r_cym_16, "start_beat": 128.0, "lane_id": "lane_cymbals", "channel": "cymbals"},

                # === ACT IV: 4. Jouluyön Tauko (Breakdown / B-osa, Bars 49..64, beats 192..256) ===
                {"clip_id": "a4_hol", "source_node_id": r_hol_br, "start_beat": 192.0, "lane_id": "lane_sleigh", "channel": "sleigh", "gain_db": 0.5},
                {"clip_id": "a4_chm", "source_node_id": r_chm_br, "start_beat": 192.0, "lane_id": "lane_chimes", "channel": "chimes", "gain_db": 1.2},
                {"clip_id": "a4_pad", "source_node_id": r_pad_br, "start_beat": 192.0, "lane_id": "lane_pad", "channel": "pad", "fade_in_sec": 0.5},
                {"clip_id": "a4_acbl", "source_node_id": r_ac_bl, "start_beat": 224.0, "lane_id": "lane_acid_main", "channel": "acid_main", "fade_in_sec": 0.6},
                {"clip_id": "a4_roll", "source_node_id": r_drm_bl, "start_beat": 224.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "a4_santa", "source_node_id": r_santa, "start_beat": 240.0, "lane_id": "lane_santa", "channel": "santa", "gain_db": 1.8},

                # === ACT V: 5. Tammikuun Drop (Final Climax, Bars 65..80, beats 256..320) ===
                {"clip_id": "a5_hull", "source_node_id": r_hul_dr, "start_beat": 256.0, "lane_id": "lane_hull", "channel": "hull", "gain_db": 0.8},
                {"clip_id": "a5_sleigh", "source_node_id": r_sl_rv, "start_beat": 256.0, "lane_id": "lane_sleigh", "channel": "sleigh", "gain_db": 0.8},
                {"clip_id": "a5_mar", "source_node_id": r_mar_16, "start_beat": 256.0, "lane_id": "lane_maracas", "channel": "maracas", "gain_db": 0.6},
                {"clip_id": "a5_tamb", "source_node_id": r_tmb_16, "start_beat": 256.0, "lane_id": "lane_tamb", "channel": "tamb", "gain_db": 0.8},
                {"clip_id": "a5_acid", "source_node_id": r_ac_ht, "start_beat": 256.0, "lane_id": "lane_acid_main", "channel": "acid_main", "gain_db": 0.4},
                {"clip_id": "a5_acsq", "source_node_id": r_ac_sq, "start_beat": 256.0, "lane_id": "lane_acid_sq", "channel": "acid_sq"},
                {"clip_id": "a5_lead", "source_node_id": r_hk_mg, "start_beat": 256.0, "lane_id": "lane_lead", "channel": "lead", "gain_db": 0.8},
                {"clip_id": "a5_chm", "source_node_id": r_chm_in, "start_beat": 256.0, "lane_id": "lane_chimes", "channel": "chimes", "gain_db": -1.5},
                {"clip_id": "a5_poly", "source_node_id": r_ply_16, "start_beat": 256.0, "lane_id": "lane_polysaw", "channel": "polysaw"},
                {"clip_id": "a5_sub", "source_node_id": r_sub_16, "start_beat": 256.0, "lane_id": "lane_sub", "channel": "sub"},
                {"clip_id": "a5_drm", "source_node_id": r_drm_16, "start_beat": 256.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "a5_cym", "source_node_id": r_cym_16, "start_beat": 256.0, "lane_id": "lane_cymbals", "channel": "cymbals"},

                # === ACT VI: 6. Kuusi Ulos (Outro, Bars 81..96, beats 320..384) ===
                {"clip_id": "a6_hol", "source_node_id": r_hol_ou, "start_beat": 320.0, "lane_id": "lane_sleigh", "channel": "sleigh"},
                {"clip_id": "a6_acid", "source_node_id": r_ac_ou, "start_beat": 320.0, "lane_id": "lane_acid_main", "channel": "acid_main", "fade_out_sec": 2.2},
                {"clip_id": "a6_drm", "source_node_id": r_drm_ou, "start_beat": 320.0, "lane_id": "lane_drums", "channel": "drums", "fade_out_sec": 1.2},
            ],
        },
        node_id="track_song",
        name="Joulurave (Julkaisu Tammikuussa)",
        metadata={"active": True},
    )
    g.bind_tag("project.arrangement", "track_song")

    master_wav: str | None = None
    if bounce:
        print("[joulurave] Bouncing Joulurave (Julkaisu Tammikuussa) Master WAV...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "joulurave_tammikuussa_master.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)
        print(f"[joulurave] Saved master WAV: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB)", flush=True)

    g.save_json(out_dir / "studio.json")
    print(f"[joulurave] Saved project: {out_dir / 'studio.json'} ({len(g.nodes())} nodes)", flush=True)
    return {"studio_json": str(out_dir / "studio.json"), "master_wav": master_wav}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate Joulurave (Julkaisu Tammikuussa) 146 BPM holiday acid-rave!")
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args(argv)
    build_joulurave(args.out_dir, render=args.render, bounce=args.bounce)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
