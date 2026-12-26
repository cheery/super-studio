#!/usr/bin/env python3
"""Generate *"Puuttuva kuudestoistaosa"* (`~/super-studio-projects/puuttuva_kuudestoistaosa`) —
Track 09 of *Murtunut sekunti*! (100% Instrumental)

64 bars of relentless, forward-falling `15/16` (`4+4+4+3`, `3.75` beats/bar = `240` beats, **F minor**),
driven by an authentic `WRK-063` **Track Tempo Map** (`126 -> 136 -> 144 -> 118 -> 156 -> 108 BPM`, ~1:50).
Scene: *"Kello kiihdyttää kohti nollaa — yksi kuudestoistaosa puuttuu joka tahdista, kaikki kaatuu eteenpäin!"*

Built directly on `~/super-studio-projects/toimintarytmit`'s verbatim `phrase_09_15_16`
(`09 · 15/16 Paniikki-Kone (4+4+4+3)`), with every single layer locked `0.0000`-beat to `4+4+4+3`:
  - **Konepaja-Kit (`gestate_drums_v1`)**: verbatim `15/16` panic beat + `gestate_beat_repeat_v1` zero-point stutter
  - **Stepper-Moottori (`gestate_stepper_v1`)**: singing NEMA-17 clockwork gear motor arpeggiating 15 sixteenths/bar
  - **Acid 303 (`gestate_acid_303_v1` + `Jet Flanger`)**: phrase-automated `cutoff` & `resonance` panic squelch
  - **Minimoog Lead (`gestate_moog_sub_v1`)**: blazing F minor melodic lead driving the instrumental hooks
  - **Sooloviulu (`stem_synth_v2` MPE Violin)**: human tension & weeping Phrygian (`Gb`) lament in the Breakdown & Climax
  - **Spiccato-Jouset**, **Djent-Kitara**, **Cyber-Reese Basso**, **Sotatorvi · Braaam**,
    **Kellonviisari (`gestate_marimba_v1`)**, **Sotatimpani & Taiko**, **Alasin**, and **Peltilautaset (B20)**

Structure (64 bars of `15/16`, `3.75` beats/bar):
  B01–B08 (b=  0.. 30)  01 · Lähtölaskenta (126 BPM)        — 15/16 Clock & Stepper -> dark Acid & Reese @B05
  B09–B16 (b= 30.. 60)  02 · Paniikki-Kone (126→136 BPM)    — 15/16 Kit + Spiccato + Acid -> Minimoog Theme @B13
  B17–B24 (b= 60.. 90)  03 · Kaatuva Kello (136→144 BPM)    — Djent + Taiko + Brass + High Minimoog + Acid Flanger
  B25–B36 (b= 90..135)  04 · Viimeinen Hengenveto (118 BPM) — B-Section Breakdown: Stepper + Clock + weeping MPE Violin -> surge @B33
  B37–B48 (b=135..180)  05 · Ylikellotus (118→148 BPM)      — Relentless accelerando! Minimoog & MPE Violin trade phrases
  B49–B56 (b=180..210)  06 · Nollapiste (148→156 BPM)       — Maximum panic overdrive + Beat Repeat glitch @b206.25
  B57–B64 (b=210..240)  07 · Nolla (156→108 BPM Outro)      — Zero-point Alasin + Brass -> winding-down Stepper/Clock & lone Violin

Usage:
  python3 tools/songs/generate_puuttuva_kuudestoistaosa.py ~/super-studio-projects/puuttuva_kuudestoistaosa --render --bounce
"""
from __future__ import annotations

import argparse
from decimal import Decimal
import json
from pathlib import Path
import shutil
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ui.commands import CommandBus, format_command
from ui.server import StudioApp

BPM = 126
KEY = "F minor"
BPB = 3.75  # 15/16 = 3.75 quarter-note beats per bar (4+4+4+3 sixteenths -> 0.0, 1.0, 2.0, 3.0)
SEED_PROJECT = Path.home() / "super-studio-projects" / "toimintarytmit" / "studio.json"


def _nt(sb: float, dur: float, pitch: int, vel: int = 100, **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    d.update(extra)
    return d


def _load_seed_15_16() -> list[dict[str, Any]]:
    """Load verbatim `phrase_09_15_16` (`09 · 15/16 Paniikki-Kone (4+4+4+3)`) from `toimintarytmit`."""
    raw = json.loads(SEED_PROJECT.read_text(encoding="utf-8"))
    by_id = {n["id"]: n for n in raw.get("nodes", [])}
    return [
        _nt(float(x["start_beat"]), float(x["dur_beats"]), int(x["pitch"]), int(x.get("velocity", 100)))
        for x in by_id["phrase_09_15_16"]["payload"]["notes"]
    ]


# ── 15/16 (`4+4+4+3`) F Minor Instrumental Phrases ───────────────────────────
# Progression (4 bars): Fm (F) | Db (Db) | Bbm (Bb) | C7 (C / E natural tension!)

def _kello_15_16_4bar() -> list[dict[str, Any]]:
    """4-bar razor-crisp 15/16 countdown clock (`4+4+4+3` sixteenths = 15 ticks/bar!)."""
    notes: list[dict[str, Any]] = []
    # Highlight the 4 groups: 0, 4, 8, 12 (the last group has ONLY 3 sixteenths: 12, 13, 14!)
    bar_roots = [77, 73, 70, 72]  # F5, Db5, Bb4, C5
    for bar, r in enumerate(bar_roots):
        b = bar * BPB
        for step in range(15):
            sb = b + step * 0.25
            if step in (0, 4, 8):
                p, v = r + 12 if step == 0 else r + 7, 108 if step == 0 else 92
            elif step == 12:
                p, v = r + 12, 104  # Urgent start of the 3-sixteenth stolen group!
            elif step == 14:
                p, v = r + 7, 88    # Falling-forward pickup into next bar!
            else:
                p, v = r, 62
            notes.append(_nt(sb, 0.16, p, v))
    return notes


def _kello_outro_8bar() -> list[dict[str, Any]]:
    """8-bar decelerating countdown ticks dying on the 15th sixteenth."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * BPB
        v_base = 88 - bar * 12
        for step, p in [(0, 89), (4, 84), (8, 80), (12, 84), (14, 77)]:
            notes.append(_nt(b + step * 0.25, 0.18, p, max(44, v_base - (0 if step == 0 else 10))))
    for bar, p, v in [(4, 77, 64), (5, 72, 54), (6, 77, 46)]:
        notes.append(_nt(bar * BPB, 0.25, p, v))
    # Final abrupt click on step 14 (missing the 16th!)
    notes.append(_nt(6 * BPB + 3.5, 0.22, 77, 42))
    return notes


def _stepper_15_16_4bar(*, octave_shift: int = 0) -> list[dict[str, Any]]:
    """4-bar singing NEMA-17 Stepper Motor mechanical `15/16` (`4+4+4+3`) arpeggio!"""
    sh = int(octave_shift)
    patterns = [
        # Bar 0 (Fm): F4 Ab4 C5 Ab4 | F4 G4 Ab4 C5 | Db5 C5 Ab4 G4 | F4 Ab4 C5!
        [65, 68, 72, 68, 65, 67, 68, 72, 73, 72, 68, 67, 65, 68, 72],
        # Bar 1 (Db): Db4 F4 Ab4 F4 | Db4 Eb4 F4 Ab4 | C5 Bb4 Ab4 F4 | Db4 F4 Ab4!
        [61, 65, 68, 65, 61, 63, 65, 68, 72, 70, 68, 65, 61, 65, 68],
        # Bar 2 (Bbm): Bb3 Db4 F4 Db4 | Bb3 C4 Db4 F4 | Ab4 G4 F4 Db4 | Bb3 Db4 F4!
        [58, 61, 65, 61, 58, 60, 61, 65, 68, 67, 65, 61, 58, 61, 65],
        # Bar 3 (C7): C4 E4 G4 E4 | C4 E4 G4 Bb4 | C5 Bb4 G4 E4 | G4 Bb4 C5!
        [60, 64, 67, 64, 60, 64, 67, 70, 72, 70, 67, 64, 67, 70, 72],
    ]
    notes: list[dict[str, Any]] = []
    for bar, seq in enumerate(patterns):
        b = bar * BPB
        for i, p in enumerate(seq):
            vel = 104 if i in (0, 4, 8, 12) else 74
            notes.append(_nt(b + i * 0.25, 0.20, p + sh, vel))
    return notes


def _stepper_outro_4bar() -> list[dict[str, Any]]:
    """4-bar winding-down Stepper Motor losing power across Bars 57–60."""
    notes: list[dict[str, Any]] = []
    seq = [65, 68, 72, 68, 65, 67, 68, 72, 73, 72, 68, 67, 65, 68, 72]
    for bar in range(2):
        b = bar * BPB
        for i, p in enumerate(seq):
            if bar == 1 and i >= 12:
                break
            vel = max(46, 86 - bar * 20 - i * 2)
            notes.append(_nt(b + i * 0.25, 0.20, p, vel))
    # Final slow sputter
    notes.append(_nt(2 * BPB + 0.0, 0.30, 65, 58))
    notes.append(_nt(2 * BPB + 1.0, 0.30, 68, 52))
    notes.append(_nt(2 * BPB + 2.0, 0.35, 65, 46))
    return notes


def _acid_15_16_4bar() -> list[dict[str, Any]]:
    """4-bar squelching `15/16 (4+4+4+3)` Acid 303 panic bassline (`F2 | Db2 | Bb1 | C2`)."""
    roots = [41, 37, 34, 36]  # F2, Db2, Bb1, C2
    notes: list[dict[str, Any]] = []
    for bar, r in enumerate(roots):
        b = bar * BPB
        # Exact 4+4+4+3 syncopation locking with Kit kicks (`0.0, 0.5, 1.0, 1.75, 2.0, 2.5, 3.0, 3.25, 3.5`)!
        seq = [
            (0.00, 0.22, r, 118),
            (0.50, 0.22, r, 100),
            (0.75, 0.22, r + 12, 112),
            (1.00, 0.22, r, 110),
            (1.50, 0.22, r + 7, 108),
            (1.75, 0.22, r, 104),
            (2.00, 0.22, r + 12, 120),
            (2.50, 0.22, r + 10 if bar != 3 else r + 4, 112),
            (3.00, 0.22, r, 118),
            (3.25, 0.22, r + 7, 114),
            (3.50, 0.22, r + 12 if bar == 3 else r + 3, 124),  # Falling-forward 15th-16th accent!
        ]
        for off, dur, p, v in seq:
            notes.append(_nt(b + off, dur, p, v))
    return notes


def _reese_15_16_4bar() -> list[dict[str, Any]]:
    """4-bar subterranean `15/16` Cyber-Reese bass (`F1 | Db1 | Bb1 | C1`)."""
    roots = [29, 25, 34, 24]  # F1, Db1, Bb1, C1
    notes: list[dict[str, Any]] = []
    for bar, r in enumerate(roots):
        b = bar * BPB
        notes.append(_nt(b + 0.00, 0.90, r, 118))
        notes.append(_nt(b + 1.00, 0.90, r, 110))
        notes.append(_nt(b + 2.00, 0.90, r, 116))
        notes.append(_nt(b + 3.00, 0.70, r + (1 if bar == 0 else (2 if bar == 3 else 0)), 120))
    return notes


def _djent_15_16_4bar() -> list[dict[str, Any]]:
    """4-bar razor-tight `15/16 (4+4+4+3)` palm-muted Djent power-chugs slamming the 3-sixteenth turnaround!"""
    roots = [29, 25, 34, 24]
    notes: list[dict[str, Any]] = []
    for bar, r in enumerate(roots):
        b = bar * BPB
        hits = [
            (0.00, 0.30, r, 122), (0.50, 0.22, r, 102),
            (1.00, 0.30, r, 116), (1.75, 0.22, r, 108),
            (2.00, 0.30, r, 120), (2.50, 0.22, r, 108),
            # Stolen 3-sixteenth machine-gun slam: 3.00, 3.25, 3.50!
            (3.00, 0.22, r, 122), (3.25, 0.22, r, 118), (3.50, 0.24, r + (1 if bar == 3 else 0), 126),
        ]
        for off, dur, p, v in hits:
            notes.append(_nt(b + off, dur, p, v))
            notes.append(_nt(b + off, dur, p + 7, max(82, v - 10)))
    return notes


def _spiccato_15_16_4bar(*, octave_shift: int = 0) -> list[dict[str, Any]]:
    """4-bar breathless `15/16 (4+4+4+3)` cinematic action Spiccato ostinato (`Fm | Db | Bbm | C7`)."""
    sh = int(octave_shift)
    chords = [
        [65, 68, 72, 68, 65, 68, 72, 73, 72, 68, 65, 68, 72, 75, 72],  # Fm
        [61, 65, 68, 65, 61, 65, 68, 72, 70, 68, 65, 61, 68, 72, 68],  # Db
        [58, 61, 65, 61, 58, 61, 65, 68, 67, 65, 61, 58, 65, 68, 65],  # Bbm
        [60, 64, 67, 64, 60, 64, 67, 70, 72, 70, 67, 64, 70, 72, 76],  # C7 climb!
    ]
    notes: list[dict[str, Any]] = []
    for bar, seq in enumerate(chords):
        b = bar * BPB
        for i, p in enumerate(seq):
            vel = 112 if i in (0, 4, 8, 12) else 80
            notes.append(_nt(b + i * 0.25, 0.20, p + sh, vel))
    return notes


def _moog_theme_4bar(*, octave_shift: int = 0) -> list[dict[str, Any]]:
    """4-bar iconic F minor `15/16 (4+4+4+3)` Minimoog heroic panic lead!"""
    sh = int(octave_shift)
    pts = [
        # Bar 0 (Fm): F4 -> G4 -> Ab4 -> C5 -> Db5 -> C5
        (0.00, 0.45, 65, 114), (0.50, 0.45, 67, 108), (1.00, 0.90, 68, 118),
        (2.00, 0.90, 72, 122), (3.00, 0.45, 73, 120), (3.50, 0.24, 72, 116),
        # Bar 1 (Db): Bb4 -> Ab4 -> F4 -> Ab4 -> C5 -> Bb4
        (3.75, 0.90, 70, 116), (4.75, 0.90, 68, 112), (5.75, 0.90, 65, 114),
        (6.75, 0.45, 68, 116), (7.25, 0.24, 72, 120),
        # Bar 2 (Bbm): Db5 -> C5 -> Bb4 -> Ab4 -> G4 -> F4
        (7.50, 0.90, 73, 122), (8.50, 0.45, 72, 116), (9.00, 0.45, 70, 116),
        (9.50, 0.90, 68, 118), (10.50, 0.45, 67, 114), (11.00, 0.24, 65, 114),
        # Bar 3 (C7): G4 -> Bb4 -> C5 -> E5! (harmonic tension launch!)
        (11.25, 0.90, 67, 118), (12.25, 0.90, 70, 120), (13.25, 0.90, 72, 124),
        (14.25, 0.45, 76, 126), (14.75, 0.24, 77, 126),
    ]
    return [_nt(sb, d, p + sh, v) for sb, d, p, v in pts]


def _moog_call_response_4bar() -> list[dict[str, Any]]:
    """4-bar urgent Minimoog half of the Climax duel with Violin (Bars 0 & 2 blazing, Bars 1 & 3 space for Violin!)."""
    pts = [
        # Bar 0 (Fm): slicing 15/16 lead run
        (0.00, 0.45, 77, 120), (0.50, 0.45, 75, 114), (1.00, 0.45, 73, 118), (1.50, 0.45, 72, 116),
        (2.00, 0.90, 77, 124), (3.00, 0.45, 80, 124), (3.50, 0.24, 77, 118),
        # Bar 1: silent — MPE Violin answers!
        # Bar 2 (Bbm -> C): soaring turnaround
        (7.50, 0.45, 73, 122), (8.00, 0.45, 75, 118), (8.50, 0.90, 77, 124),
        (9.50, 0.90, 80, 126), (10.50, 0.45, 79, 122), (11.00, 0.24, 77, 120),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in pts]


def _violin_breakdown_8bar() -> list[dict[str, Any]]:
    """8-bar (`b=90..120`, 30 beats) haunting human MPE Solo Violin over the cold 118 BPM Stepper & Clock!"""
    return [
        # Bars 0–3 (`0..15.0`): intimate aching F minor / F Phrygian (`Gb`!) lament
        _nt(0.00, 2.90, 72, 88, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 36, "rate_hz": 5.2}]),
        _nt(3.00, 0.70, 73, 94),
        _nt(3.75, 2.90, 72, 92, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 38, "rate_hz": 5.3}]),
        _nt(6.75, 0.70, 68, 86),
        _nt(7.50, 2.90, 70, 96, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 40, "rate_hz": 5.4}]),
        _nt(10.50, 0.70, 68, 90),
        _nt(11.25, 3.60, 67, 94, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 42, "rate_hz": 5.4}]),
        # Bars 4–7 (`15.0..30.0`): rising desperation (`Ab4 -> C5 -> Db5 -> Gb5/F5 -> E5 -> F5`)
        _nt(15.00, 2.90, 77, 104, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 44, "rate_hz": 5.6}]),
        _nt(18.00, 0.70, 79, 108),
        _nt(18.75, 2.90, 80, 114, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 48, "rate_hz": 5.8}]),
        _nt(21.75, 0.70, 77, 106),
        _nt(22.50, 2.90, 78, 114, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 50, "rate_hz": 5.8}]),  # Phrygian Gb5!
        _nt(25.50, 0.70, 77, 110),
        _nt(26.25, 3.60, 76, 118, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 52, "rate_hz": 5.9}]),  # E5 dominant tension!
    ]


def _violin_climax_answer_4bar() -> list[dict[str, Any]]:
    """4-bar fiery MPE Solo Violin answering Minimoog on Bars 1 & 3 (`3.75..7.5` & `11.25..15.0`)."""
    return [
        # Bar 1 (Db): soaring riposte
        _nt(3.75, 1.90, 80, 118, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 48, "rate_hz": 5.9}]),
        _nt(5.75, 0.95, 79, 116),
        _nt(6.75, 0.70, 77, 120),
        # Bar 3 (C7): burning climb into next bar!
        _nt(11.25, 0.95, 76, 120, shells=[{"type": "vibrato", "depth_cents": 46, "rate_hz": 5.8}]),
        _nt(12.25, 0.95, 79, 122),
        _nt(13.25, 0.95, 82, 126, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 54, "rate_hz": 6.1}]),
        _nt(14.25, 0.70, 84, 126),
    ]


def _violin_peak_4bar() -> list[dict[str, Any]]:
    """4-bar blazing Climax II MPE Solo Violin soaring in harmony over the 156 BPM full-band overdrive!"""
    return [
        _nt(0.00, 1.95, 77, 122, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 48, "rate_hz": 5.9}]),
        _nt(2.00, 1.70, 80, 124, shells=[{"type": "vibrato", "depth_cents": 52, "rate_hz": 6.0}]),
        _nt(3.75, 1.95, 82, 126, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 54, "rate_hz": 6.1}]),
        _nt(5.75, 1.70, 80, 122),
        _nt(7.50, 1.95, 77, 124, shells=[{"type": "vibrato", "depth_cents": 50, "rate_hz": 6.0}]),
        _nt(9.50, 1.70, 79, 124),
        _nt(11.25, 1.95, 82, 126, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 56, "rate_hz": 6.1}]),
        _nt(13.25, 1.70, 84, 126, shells=[{"type": "vibrato", "depth_cents": 58, "rate_hz": 6.2}]),
    ]


def _violin_outro_4bar() -> list[dict[str, Any]]:
    """4-bar lone ghost note (`Gb4 -> F4`) hanging in the zero-point silence."""
    return [
        _nt(0.00, 3.60, 66, 82, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 34, "rate_hz": 4.9}]),
        _nt(3.75, 9.50, 65, 74, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 28, "rate_hz": 4.5}]),
    ]


def _taiko_15_16_4bar() -> list[dict[str, Any]]:
    """4-bar deep Taiko locking to `15/16 (4+4+4+3)` kicks & turnaround (`0.0, 1.0, 2.0, 3.0, 3.5`)."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * BPB
        notes.append(_nt(b + 0.00, 0.45, 36, 124))
        notes.append(_nt(b + 1.00, 0.40, 41, 108))
        notes.append(_nt(b + 2.00, 0.45, 36, 118))
        notes.append(_nt(b + 3.00, 0.35, 45, 116))
        notes.append(_nt(b + 3.50, 0.24, 48 if bar == 3 else 43, 122))
    return notes


def _taiko_heartbeat_4bar() -> list[dict[str, Any]]:
    """4-bar tense Breakdown buildup Taiko (`0.0, 2.0, 3.0`) escalating into the Accelerando."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * BPB
        v = 84 + bar * 10
        notes.append(_nt(b + 0.00, 0.45, 36, v))
        notes.append(_nt(b + 2.00, 0.45, 36, v - 6))
        notes.append(_nt(b + 3.00, 0.35, 41, v))
        if bar >= 2:
            notes.append(_nt(b + 3.50, 0.24, 45, v + 8))
    return notes


def _cym_15_16_4bar() -> list[dict[str, Any]]:
    """4-bar B20 Cymbal crashes marking Bar 0, Bar 2, and the falling-forward `14.75` pickup!"""
    return [
        _nt(0.00, 2.40, 49, 116),
        _nt(2 * BPB, 1.80, 52, 108),
        _nt(3 * BPB + 3.00, 0.70, 55, 118),
    ]


def _brass_15_16_4bar() -> list[dict[str, Any]]:
    """4-bar massive War Brass `F1 | Db1 | Bb1 | C1` Braaam hits on downbeats."""
    return [
        _nt(0.00, 2.40, 29, 122), _nt(0.00, 2.40, 41, 100),
        _nt(BPB, 2.40, 25, 116),
        _nt(2 * BPB, 2.40, 34, 118),
        _nt(3 * BPB, 3.20, 24, 124), _nt(3 * BPB, 3.20, 36, 108),
    ]


def _brass_swell_4bar() -> list[dict[str, Any]]:
    return [_nt(2 * BPB, 7.0, 24, 118), _nt(2 * BPB, 7.0, 36, 102)]


def _brass_outro_4bar() -> list[dict[str, Any]]:
    return [_nt(0.0, 8.5, 29, 118), _nt(0.0, 8.5, 41, 96)]


def _anvil_zero_4bar() -> list[dict[str, Any]]:
    return [_nt(0.0, 6.0, 29, 126), _nt(0.0, 5.5, 41, 106)]


# ── Project Builder ──────────────────────────────────────────────────────────

def build_puuttuva_kuudestoistaosa(project_dir: Path, *, render: bool = True, bounce: bool = True) -> Path | None:
    if project_dir.exists():
        shutil.rmtree(project_dir)
    project_dir.mkdir(parents=True, exist_ok=True)

    app = StudioApp(project_dir)
    bus = CommandBus(app)
    g = app.graph

    for nid in list(g.nodes()):
        if nid.id in g:
            try:
                g.delete_node(nid.id)
            except Exception:
                pass
    for nid in list(g.nodes()):
        if nid.id in g:
            g.delete_node(nid.id, cascade=True)

    bpm_node = g.create_node("decimal", {"value": Decimal(str(BPM)), "unit": "BPM"}, node_id="bpm_main", name="BPM")
    g.bind_tag("project.bpm", bpm_node.id)
    key_node = g.create_node("text", {"value": KEY, "language": "", "role": "key"}, node_id="key_main", name="Key")
    g.bind_tag("project.key", key_node.id)
    g.create_node("decimal", {"value": Decimal("42"), "unit": "seed"}, node_id="seed_main", name="", label="Render Seed")

    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, name="", label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"preset": preset, "modules": mods}, name="", label=lbl).id

    def _mk_voice(nid: str, name: str, engine: str, model_ref: str, *, knobs: dict[str, float] | None = None, extra_dp: dict[str, Any] | None = None) -> str:
        dp: dict[str, Any] = {}
        if knobs:
            dp["knobs"] = dict(knobs)
        if extra_dp:
            dp.update(extra_dp)
        cap = g.create_node("text", {"value": name, "language": "fi", "role": "caption"}, name="", label=f"{name} Caption")
        g.create_node(
            "voice",
            {"name": name, "role": "instrument", "caption": name, "engine_id": engine, "model_ref": model_ref, "default_params": dp, "caption_node_id": cap.id},
            node_id=nid,
            name=name,
            label=name,
        )
        return nid

    # ── 1. Pure Instrumental Voices ──────────────────────────────────────────
    v_moog = _mk_voice("voice_moog", "Minimoog Lead", "wasm_synth", "gestate_moog_sub_v1", knobs={"wave": 0.68, "fat": 0.58, "cutoff": 0.66, "resonance": 0.34, "env_mod": 0.56, "shape": 0.44})
    v_violin = _mk_voice("voice_violin", "Sooloviulu (Neural MPE)", "stem_synth", "stem_synth_v2", extra_dp={"instrument": "violin"})
    v_stepper = _mk_voice("voice_stepper", "Stepper-Moottori (15/16)", "wasm_synth", "gestate_stepper_v1", knobs={"microstep": 0.62, "chassis": 0.66, "torque": 0.72, "room_mix": 0.16})
    v_acid = _mk_voice("voice_acid", "Acid 303 (Paniikki)", "wasm_synth", "gestate_acid_303_v1", knobs={"wave": 0.08, "cutoff": 0.46, "resonance": 0.76, "env_mod": 0.78, "decay_knob": 0.38, "drive_knob": 0.52})
    v_kello = _mk_voice("voice_kello", "Kellonviisari (15/16)", "wasm_synth", "gestate_marimba_v1", knobs={"decay_knob": 0.06, "mallet_hard": 0.78, "material": 0.72, "room_mix": 0.10})
    v_kit = _mk_voice("voice_kit", "Konepaja-Kit (15/16)", "wasm_synth", "gestate_drums_v1", knobs={"punch": 0.82, "tone": 0.66, "room_mix": 0.18})
    v_taiko = _mk_voice("voice_taiko", "Sotatimpani & Taiko", "wasm_synth", "gestate_membrane_v1", knobs={"kettle_tune": 0.36, "skin_decay": 0.52, "stick_snap": 0.76, "room_mix": 0.24})
    v_anvil = _mk_voice("voice_anvil", "Alasin (Nollapiste)", "wasm_synth", "gestate_monolith_bell_v1", knobs={"alloy": 0.52, "clang": 0.86, "grit": 0.56, "decay_knob": 0.74, "abyss": 0.46})
    v_cym = _mk_voice("voice_cym", "Peltilautaset (B20)", "wasm_synth", "gestate_cymbal_plate_v1", knobs={"plate_bright": 0.64, "turbulence": 0.68, "decay_knob": 0.56})
    v_reese = _mk_voice("voice_reese", "Cyber-Reese Basso", "wasm_synth", "gestate_reese_bass_v1", knobs={"detune": 0.56, "glide": 0.22, "grit": 0.74, "snarl": 0.70, "sub_amt": 0.68})
    v_djent = _mk_voice("voice_djent", "Djent-Kitara", "wasm_synth", "gestate_djent_guitar_v1", knobs={"amp_gain": 0.82, "cab_tone": 0.64, "palm_mute": 0.64, "pick_amt": 0.72, "room_amt": 0.20})
    v_spicc = _mk_voice("voice_spicc", "Spiccato-Jouset", "wasm_synth", "gestate_string_spiccato_v1", knobs={"bite": 0.78, "hall": 0.32, "section_amt": 0.66, "tight": 0.82, "tone": 0.60})
    v_brass = _mk_voice("voice_brass", "Sotatorvi · Braaam", "wasm_synth", "gestate_war_brass_v1", knobs={"blare": 0.78, "growl": 0.48, "hall": 0.44, "sub_amt": 0.72, "swell": 0.46})

    # ── 2. MixBoard & FX Chains ──────────────────────────────────────────────
    ch_hall = g.create_node(
        "mix_channel",
        {
            "channel_key": "clock_hall",
            "name": "Konehalli (Send)",
            "gain_node_id": _dec(-5.8, "dB", "Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Hall Pan"),
            "fx_chain_node_id": _fx([{"type": "hpf", "enabled": True, "freq_hz": 160}, {"type": "room", "enabled": True, "decay_sec": 1.35, "wet": 1.0}], "hall", "Hall FX"),
            "sends": [],
            "mute": False,
            "solo": False,
        },
        node_id="ch_hall",
        name="Konehalli (Send)",
    ).id

    def mk_ch(cid: str, key: str, name: str, gain: float, pan: float, hall_send: float, mods: list[dict[str, Any]]) -> str:
        sends = [{"target_channel_id": ch_hall, "level": Decimal(str(hall_send))}] if hall_send > 0 else []
        g.create_node(
            "mix_channel",
            {
                "channel_key": key,
                "name": name,
                "gain_node_id": _dec(gain, "dB", f"{name} Gain"),
                "pan_node_id": _dec(pan, "pan", f"{name} Pan"),
                "fx_chain_node_id": _fx(mods, "custom", f"{name} FX"),
                "sends": sends,
                "mute": False,
                "solo": False,
            },
            node_id=cid,
            name=name,
        )
        return cid

    ch_kit = mk_ch("ch_kit", "kit", "Konepaja-Kit (15/16)", -0.4, 0.0, 0.16, [
        {"type": "hpf", "enabled": True, "freq_hz": 34},
        {"type": "eq3", "enabled": True, "low_db": 1.6, "mid_db": 0.6, "high_db": 1.6},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 3.0, "attack_ms": 8.0, "release_ms": 95.0},
        {"type": "drive", "enabled": True, "amount": 0.14},
        {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_beat_repeat_v1", "knobs": {"grid": 56.0, "interval": 0.896, "pitch_drop": 0.40, "stutter": 0.54, "wet": 0.0}},
    ])
    ch_moog = mk_ch("ch_moog", "moog", "Minimoog Lead", -1.0, -0.14, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -0.8, "mid_db": 2.0, "high_db": 1.4},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 2.6, "attack_ms": 8.0, "release_ms": 100.0},
        {"type": "delay", "enabled": True, "time_ms": 195.0, "feedback": 0.22, "wet": 0.16},
    ])
    ch_violin = mk_ch("ch_violin", "violin", "Sooloviulu (MPE)", -1.2, 0.20, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 200},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 1.0, "high_db": 0.6},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 2.6, "attack_ms": 10.0, "release_ms": 110.0},
        {"type": "delay", "enabled": True, "time_ms": 220.0, "feedback": 0.24, "wet": 0.18},
    ])
    ch_stepper = mk_ch("ch_stepper", "stepper", "Stepper-Moottori", -3.4, 0.24, 0.20, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 1.2, "high_db": 1.0},
        {"type": "delay", "enabled": True, "time_ms": 160.0, "feedback": 0.20, "wet": 0.14},
    ])
    ch_acid = mk_ch("ch_acid", "acid", "Acid 303", -2.2, -0.18, 0.14, [
        {"type": "hpf", "enabled": True, "freq_hz": 80},
        {"type": "eq3", "enabled": True, "low_db": 0.4, "mid_db": 1.4, "high_db": 1.2},
        {"type": "comp", "enabled": True, "sidechain_node_id": ch_kit, "threshold_db": -17.0, "ratio": 3.2, "attack_ms": 6.0, "release_ms": 85.0},
        {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_jet_flanger_v1", "knobs": {"depth": 0.80, "feedback": 0.72, "mode": 0.18, "rate": 0.44, "wet": 0.0}},
    ])
    ch_kello = mk_ch("ch_kello", "kello", "Kellonviisari", -2.4, -0.22, 0.18, [
        {"type": "hpf", "enabled": True, "freq_hz": 240},
        {"type": "delay", "enabled": True, "time_ms": 180.0, "feedback": 0.24, "wet": 0.18},
        {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_bitcrush_8bit_v1", "knobs": {"bits": 0.60, "crush": 0.56, "tone": 0.64, "wet": 0.08}},
    ])
    ch_taiko = mk_ch("ch_taiko", "taiko", "Sotatimpani & Taiko", -1.4, -0.06, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.6, "mid_db": 0.0, "high_db": 0.8},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.6, "attack_ms": 12.0, "release_ms": 130.0},
    ])
    ch_anvil = mk_ch("ch_anvil", "anvil", "Alasin (Nollapiste)", -2.8, 0.14, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 90},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 0.6, "high_db": -0.6},
    ])
    ch_cym = mk_ch("ch_cym", "cymbals", "Peltilautaset (B20)", -5.2, -0.20, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 240},
    ])
    ch_reese = mk_ch("ch_reese", "reese", "Cyber-Reese Basso", -4.0, 0.0, 0.06, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.4, "mid_db": -1.0, "high_db": 0.4},
        {"type": "comp", "enabled": True, "sidechain_node_id": ch_kit, "threshold_db": -17.0, "ratio": 3.4, "attack_ms": 5.0, "release_ms": 90.0},
    ])
    ch_djent = mk_ch("ch_djent", "djent", "Djent-Kitara", -3.8, 0.0, 0.12, [
        {"type": "hpf", "enabled": True, "freq_hz": 95},
        {"type": "eq3", "enabled": True, "low_db": -0.4, "mid_db": 1.2, "high_db": 0.8},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.8, "attack_ms": 6.0, "release_ms": 95.0},
        {"type": "drive", "enabled": True, "amount": 0.12},
    ])
    ch_spicc = mk_ch("ch_spicc", "spiccato", "Spiccato-Jouset", -4.4, 0.0, 0.22, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -0.6, "mid_db": 0.8, "high_db": 1.4},
        {"type": "chorus", "enabled": True, "depth_ms": 2.4, "rate_hz": 0.55, "wet": 0.14},
    ])
    ch_brass = mk_ch("ch_brass", "war_brass", "Sotatorvi · Braaam", -4.4, 0.0, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 32},
        {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": 0.4, "high_db": 1.0},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 2.4, "attack_ms": 14.0, "release_ms": 160.0},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Puuttuva kuudestoistaosa Master",
            "channel_ids": [
                ch_moog, ch_violin, ch_stepper, ch_acid, ch_kello,
                ch_kit, ch_taiko, ch_anvil, ch_cym,
                ch_reese, ch_djent, ch_spicc, ch_brass, ch_hall,
            ],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-12.5, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 28},
                    {"type": "comp", "enabled": True, "threshold_db": -12.0, "ratio": 2.0, "attack_ms": 16.0, "release_ms": 135.0},
                    {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
                ],
                "master",
                "Master Bus FX",
            ),
        },
        node_id="mix_master",
        name="Puuttuva kuudestoistaosa Master",
    )
    g.bind_tag("project.master", "mix_master")

    # ── 3. Phrases (100% 15/16 `4+4+4+3` Locked!) ────────────────────────────
    seed_kit = _load_seed_15_16()

    def mk_phr(pid: str, name: str, bars: int, notes: list[dict[str, Any]], *, autos: list[dict[str, Any]] | None = None) -> str:
        pl: dict[str, Any] = {"name": name, "length_bars": bars, "time_sig": "15/16", "notes": notes, "lyrics_text": "", "language": "fi"}
        if autos:
            pl["automations"] = autos
        g.create_node("phrase", pl, node_id=pid, name=name, label=name)
        return pid

    def mk_curve(cid: str, label: str, param: str, pts: list[tuple[float, float]], unit: str = "norm") -> str:
        g.create_node(
            "curve",
            {"points": [{"beat": round(b, 4), "value": round(v, 4), "interp": "linear"} for b, v in pts], "target_param": param, "interpolation": "linear", "unit": unit},
            node_id=cid,
            name="",
            label=label,
        )
        return cid

    # Phrase-local Acid 303 cutoff sweeps (`WRK-064`): intro dark->bright & climax screaming!
    cv_ac_in = mk_curve("pk_cv_ac_in", "Acid Intro Cutoff", "knob.cutoff", [(0.0, 0.22), (7.5, 0.36), (15.0, 0.56)])
    cv_ac_cli = mk_curve("pk_cv_ac_cli", "Acid Climax Cutoff", "knob.cutoff", [(0.0, 0.44), (7.5, 0.68), (15.0, 0.88)])

    p_kit = mk_phr("pk_p_kit", "09 · 15/16 Paniikki-Kone", 4, seed_kit)
    p_kello = mk_phr("pk_p_kello", "15/16 Kellonviisari", 4, _kello_15_16_4bar())
    p_kello_o = mk_phr("pk_p_kello_o", "Kellonviisari Nolla", 8, _kello_outro_8bar())
    p_step = mk_phr("pk_p_step", "15/16 Stepper-Moottori", 4, _stepper_15_16_4bar(octave_shift=0))
    p_step_hi = mk_phr("pk_p_step_hi", "15/16 Stepper Korkea", 4, _stepper_15_16_4bar(octave_shift=12))
    p_step_o = mk_phr("pk_p_step_o", "Stepper Sammutus", 4, _stepper_outro_4bar())
    p_acid_in = mk_phr("pk_p_acid_in", "Acid 303 Intro Sweep", 4, _acid_15_16_4bar(), autos=[{"param": "knob.cutoff", "curve_node_id": cv_ac_in, "label": "Cutoff"}])
    p_acid = mk_phr("pk_p_acid", "15/16 Acid 303 Drive", 4, _acid_15_16_4bar())
    p_acid_cli = mk_phr("pk_p_acid_cli", "Acid 303 Ylikellotus", 4, _acid_15_16_4bar(), autos=[{"param": "knob.cutoff", "curve_node_id": cv_ac_cli, "label": "Cutoff"}])
    p_reese = mk_phr("pk_p_reese", "15/16 Cyber-Reese (Fm)", 4, _reese_15_16_4bar())
    p_djent = mk_phr("pk_p_djent", "15/16 Djent-Kitara (Fm)", 4, _djent_15_16_4bar())
    p_spicc = mk_phr("pk_p_spicc", "15/16 Spiccato-Jouset", 4, _spiccato_15_16_4bar(octave_shift=0))
    p_spicc_hi = mk_phr("pk_p_spicc_hi", "15/16 Spiccato Korkea", 4, _spiccato_15_16_4bar(octave_shift=12))
    p_moog = mk_phr("pk_p_moog", "15/16 Minimoog Pääteema", 4, _moog_theme_4bar(octave_shift=0))
    p_moog_hi = mk_phr("pk_p_moog_hi", "15/16 Minimoog Korkea", 4, _moog_theme_4bar(octave_shift=12))
    p_moog_du = mk_phr("pk_p_moog_du", "Minimoog Vuoropuhelu", 4, _moog_call_response_4bar())
    p_taiko = mk_phr("pk_p_taiko", "15/16 Taiko Iskut", 4, _taiko_15_16_4bar())
    p_taiko_hb = mk_phr("pk_p_taiko_hb", "Taiko Sydänlyönti", 4, _taiko_heartbeat_4bar())
    p_cym = mk_phr("pk_p_cym", "15/16 Peltilautaset", 4, _cym_15_16_4bar())
    p_brass = mk_phr("pk_p_brass", "15/16 Sotatorvi (Fm)", 4, _brass_15_16_4bar())
    p_brass_sw = mk_phr("pk_p_brass_sw", "Sotatorvi Nousu", 4, _brass_swell_4bar())
    p_brass_o = mk_phr("pk_p_brass_o", "Sotatorvi Nolla", 4, _brass_outro_4bar())
    p_anvil = mk_phr("pk_p_anvil", "Alasin (Nollapiste)", 4, _anvil_zero_4bar())

    p_vn_bd = mk_phr("pk_p_vn_bd", "Viulu Suvanto (15/16)", 8, _violin_breakdown_8bar())
    p_vn_du = mk_phr("pk_p_vn_du", "Viulu Vastaus", 4, _violin_climax_answer_4bar())
    p_vn_pk = mk_phr("pk_p_vn_pk", "Viulu Nollapiste Huippu", 4, _violin_peak_4bar())
    p_vn_o = mk_phr("pk_p_vn_o", "Viulu Hiljaisuus", 4, _violin_outro_4bar())

    # ── 4. Track Arrangement (64 Bars of 15/16 = 240 Beats + Tempo Map!) ─────
    lanes = [
        {"lane_id": "moog", "label": "Minimoog Lead", "default_channel": "moog", "default_voice_id": v_moog},
        {"lane_id": "violin", "label": "Sooloviulu (MPE)", "default_channel": "violin", "default_voice_id": v_violin},
        {"lane_id": "stepper", "label": "Stepper-Moottori", "default_channel": "stepper", "default_voice_id": v_stepper},
        {"lane_id": "acid", "label": "Acid 303", "default_channel": "acid", "default_voice_id": v_acid},
        {"lane_id": "kello", "label": "Kellonviisari (15/16)", "default_channel": "kello", "default_voice_id": v_kello},
        {"lane_id": "kit", "label": "Konepaja-Kit (15/16)", "default_channel": "kit", "default_voice_id": v_kit},
        {"lane_id": "taiko", "label": "Sotatimpani & Taiko", "default_channel": "taiko", "default_voice_id": v_taiko},
        {"lane_id": "anvil", "label": "Alasin (Nollapiste)", "default_channel": "anvil", "default_voice_id": v_anvil},
        {"lane_id": "cymbals", "label": "Peltilautaset (B20)", "default_channel": "cymbals", "default_voice_id": v_cym},
        {"lane_id": "reese", "label": "Cyber-Reese Basso", "default_channel": "reese", "default_voice_id": v_reese},
        {"lane_id": "djent", "label": "Djent-Kitara", "default_channel": "djent", "default_voice_id": v_djent},
        {"lane_id": "spiccato", "label": "Spiccato-Jouset", "default_channel": "spiccato", "default_voice_id": v_spicc},
        {"lane_id": "war_brass", "label": "Sotatorvi · Braaam", "default_channel": "war_brass", "default_voice_id": v_brass},
    ]
    markers = [
        {"beat": 0, "label": "01 · Lähtölaskenta (126 BPM)", "color": "#38BDF8"},
        {"beat": 30, "label": "02 · Paniikki-Kone (126→136)", "color": "#F59E0B"},
        {"beat": 60, "label": "03 · Kaatuva Kello (136→144)", "color": "#F97316"},
        {"beat": 90, "label": "04 · Viimeinen Hengenveto (118)", "color": "#06B6D4"},
        {"beat": 120, "label": "Nousu Nollaan", "color": "#A855F7"},
        {"beat": 135, "label": "05 · Ylikellotus (118→148!)", "color": "#EF4444"},
        {"beat": 180, "label": "06 · Nollapiste (148→156!)", "color": "#E11D48"},
        {"beat": 210, "label": "07 · Nolla (Hiljaisuus)", "color": "#94A3B8"},
    ]
    main_tr = g.create_node(
        "track",
        {"name": "Puuttuva kuudestoistaosa", "length_bars": 64, "time_sig": "15/16", "markers": markers, "lanes": lanes, "clips": []},
        node_id="track_song",
        name="Puuttuva kuudestoistaosa",
        metadata={"active": True},
    )
    g.bind_tag("project.active_track", main_tr.id)
    g.bind_tag("project.arrangement", main_tr.id)
    app._save()

    def add_clip(cid: str, src_id: str, lane: str, beat: float, *, gain_db: float = 0.0, fade_in: float = 0.0, fade_out: float = 0.0) -> None:
        tp = g.get(main_tr.id).payload_copy()
        cl: dict[str, Any] = {
            "clip_id": cid,
            "source_node_id": src_id,
            "realization_id": src_id,
            "lane_id": lane,
            "channel": lane,
            "start_beat": str(round(beat, 4)),
            "gain_db": str(gain_db),
            "label": str(g.get(src_id).label or g.get(src_id).name or cid),
        }
        if fade_in > 0:
            cl["fade_in_sec"] = str(fade_in)
        if fade_out > 0:
            cl["fade_out_sec"] = str(fade_out)
        tp["clips"] = list(tp.get("clips") or []) + [cl]
        g.update_node(main_tr.id, payload=tp)

    def add_auto(lane_id: str, ch_key: str, param: str, start_b: float, dur_b: float, pts: list[tuple[float, float]], label: str) -> None:
        r = bus.execute(format_command(
            "track.add_curve", main_tr.id, lane=lane_id, channel=ch_key, param=param,
            beat=start_b, dur=dur_b, label=label,
        ))
        assert r.ok, f"track.add_curve failed ({label}): {r.error}"
        cid = str((r.data.get("curve") or r.data.get("node") or {}).get("id") or r.data.get("curve_node_id") or "")
        if not cid:
            cid = str(g.get(main_tr.id).payload["automations"][-1]["curve_node_id"])
        pt_json = json.dumps([{"beat": round(b, 4), "value": round(v, 4)} for b, v in pts], separators=(",", ":"))
        r2 = bus.execute(f"curve.set_points {cid} points='{pt_json}'")
        assert r2.ok, f"curve.set_points failed ({label}): {r2.error}"

    # ── 5. Master Tempo Map (`WRK-063`: "Kello kiihdyttää kohti nollaa!") ────
    add_auto(
        "kello", "master", "bpm", 0.0, 240.0,
        [
            (0.0, 126.0),    # Intro countdown
            (30.0, 126.0),   # Panic engine starts
            (60.0, 136.0),   # Escalation A2
            (89.5, 144.0),   # Peak before breakdown
            (90.0, 118.0),   # Breathless B-Section clock-chamber drop!
            (120.0, 118.0),  # Tension hold
            (135.0, 126.0),  # Launch into Accelerando
            (180.0, 148.0),  # Relentless Ylikellotus!
            (209.5, 156.0),  # Maximum panic @ Zero Point!
            (210.0, 142.0),  # Power cut wind-down
            (240.0, 108.0),  # Dying clock
        ],
        "BPM · Kiihdytys Nollaan",
    )
    # Kit Beat Repeat (`ch_kit` slot 4) stutter right before Zero Point (`b=206.25..210`) & mid-surge (`b=86.25..90`)
    add_auto("kit", "kit", "4:knob.wet", 86.25, 3.75, [(0.0, 0.0), (0.75, 0.84), (3.25, 0.92), (3.75, 0.0)], "Beat Repeat · Pudotus")
    add_auto("kit", "kit", "4:knob.wet", 206.25, 3.75, [(0.0, 0.0), (0.5, 0.88), (3.25, 0.96), (3.75, 0.0)], "Beat Repeat · Nollapiste")
    # Acid 303 Jet Flanger (`ch_acid` slot 3) sweeps
    add_auto("acid", "acid", "3:knob.wet", 60.0, 30.0, [(0.0, 0.0), (10.0, 0.56), (26.0, 0.72), (30.0, 0.0)], "Acid Flanger · Nousu")
    add_auto("acid", "acid", "3:knob.wet", 165.0, 45.0, [(0.0, 0.0), (15.0, 0.65), (40.0, 0.82), (45.0, 0.0)], "Acid Flanger · Ylikellotus")

    def ren(pid: str, vid: str, seed: int = 42) -> str:
        ex = app.runner.render_realization(g, pid, vid, seed=seed, label=g.get(pid).name)
        print(f"  [RENDER] {g.get(pid).name:30s} -> {ex.node.id} (dur={ex.node.payload.get('duration_sec')}s)")
        return ex.node.id

    if not render:
        app._save()
        return None

    print("=== Phase 1a: Render 15/16 WASM Panic-Engine Arsenal ===")
    r_kit = ren(p_kit, v_kit, 101)
    r_kello = ren(p_kello, v_kello, 102)
    r_kello_o = ren(p_kello_o, v_kello, 103)
    r_step = ren(p_step, v_stepper, 104)
    r_step_hi = ren(p_step_hi, v_stepper, 105)
    r_step_o = ren(p_step_o, v_stepper, 106)
    r_acid_in = ren(p_acid_in, v_acid, 107)
    r_acid = ren(p_acid, v_acid, 108)
    r_acid_cli = ren(p_acid_cli, v_acid, 109)
    r_reese = ren(p_reese, v_reese, 110)
    r_djent = ren(p_djent, v_djent, 111)
    r_spicc = ren(p_spicc, v_spicc, 112)
    r_spicc_hi = ren(p_spicc_hi, v_spicc, 113)
    r_moog = ren(p_moog, v_moog, 114)
    r_moog_hi = ren(p_moog_hi, v_moog, 115)
    r_moog_du = ren(p_moog_du, v_moog, 116)
    r_taiko = ren(p_taiko, v_taiko, 117)
    r_taiko_hb = ren(p_taiko_hb, v_taiko, 118)
    r_cym = ren(p_cym, v_cym, 119)
    r_brass = ren(p_brass, v_brass, 120)
    r_brass_sw = ren(p_brass_sw, v_brass, 121)
    r_brass_o = ren(p_brass_o, v_brass, 122)
    r_anvil = ren(p_anvil, v_anvil, 123)

    print("=== Phase 1b: Render Neural MPE Solo Violin (Sequential Single-XPU) ===")
    r_vn_bd = ren(p_vn_bd, v_violin, 201)
    r_vn_du = ren(p_vn_du, v_violin, 202)
    r_vn_pk = ren(p_vn_pk, v_violin, 203)
    r_vn_o = ren(p_vn_o, v_violin, 204)

    # ── 01 · Lähtölaskenta (B01–B08, b=0..30): Clock + Stepper -> Acid Sweep + Reese @b15
    add_clip("s1_kello_0", r_kello, "kello", 0.0, gain_db=-0.5)
    add_clip("s1_step_0", r_step, "stepper", 0.0, gain_db=-1.0)
    add_clip("s1_kello_1", r_kello, "kello", 15.0, gain_db=-1.0)
    add_clip("s1_step_1", r_step, "stepper", 15.0, gain_db=-1.0)
    add_clip("s1_acid_1", r_acid_in, "acid", 15.0, gain_db=-0.5)
    add_clip("s1_reese_1", r_reese, "reese", 15.0, gain_db=-1.0)

    # ── 02 · Paniikki-Kone (B09–B16, b=30..60): 15/16 Kit + Spiccato + Acid -> Minimoog Theme @b45
    for idx, b in enumerate((30.0, 45.0)):
        add_clip(f"s2_kit_{idx}", r_kit, "kit", b, gain_db=0.0)
        add_clip(f"s2_acid_{idx}", r_acid, "acid", b, gain_db=0.0)
        add_clip(f"s2_reese_{idx}", r_reese, "reese", b, gain_db=-0.5)
        add_clip(f"s2_spicc_{idx}", r_spicc, "spiccato", b, gain_db=-1.0)
        add_clip(f"s2_step_{idx}", r_step, "stepper", b, gain_db=-1.5)
        add_clip(f"s2_kello_{idx}", r_kello, "kello", b, gain_db=-2.5)
    add_clip("s2_moog", r_moog, "moog", 45.0, gain_db=0.5)
    add_clip("s2_cym", r_cym, "cymbals", 45.0, gain_db=-0.5)

    # ── 03 · Kaatuva Kello (B17–B24, b=60..90): Djent + Taiko + Brass + High Minimoog!
    for idx, b in enumerate((60.0, 75.0)):
        add_clip(f"s3_kit_{idx}", r_kit, "kit", b, gain_db=0.2)
        add_clip(f"s3_taiko_{idx}", r_taiko, "taiko", b, gain_db=-0.5)
        add_clip(f"s3_cym_{idx}", r_cym, "cymbals", b, gain_db=0.0)
        add_clip(f"s3_acid_{idx}", r_acid, "acid", b, gain_db=0.0)
        add_clip(f"s3_reese_{idx}", r_reese, "reese", b, gain_db=0.0)
        add_clip(f"s3_djent_{idx}", r_djent, "djent", b, gain_db=-0.5)
        add_clip(f"s3_spicc_{idx}", r_spicc, "spiccato", b, gain_db=-0.5)
        add_clip(f"s3_brass_{idx}", r_brass, "war_brass", b, gain_db=-1.0)
        add_clip(f"s3_moog_{idx}", r_moog if idx == 0 else r_moog_hi, "moog", b, gain_db=0.5)
    add_clip("s3_step_1", r_step_hi, "stepper", 75.0, gain_db=-2.0)

    # ── 04 · Viimeinen Hengenveto (B25–B36, b=90..135): 118 BPM Breakdown -> Weeping MPE Violin + Surge @b120!
    add_clip("s4_anvil", r_anvil, "anvil", 90.0, gain_db=0.0)
    add_clip("s4_vn", r_vn_bd, "violin", 90.0, gain_db=1.5)
    for idx, b in enumerate((90.0, 105.0, 120.0)):
        add_clip(f"s4_kello_{idx}", r_kello, "kello", b, gain_db=-2.0 if idx < 2 else -1.5)
        add_clip(f"s4_step_{idx}", r_step, "stepper", b, gain_db=-2.0 if idx < 2 else -1.0)
    add_clip("s4_acid_1", r_acid_in, "acid", 105.0, gain_db=-2.5)
    # B33–B36 (b=120..135): Tension Surge into Accelerando!
    add_clip("s4_taiko_2", r_taiko_hb, "taiko", 120.0, gain_db=0.0)
    add_clip("s4_spicc_2", r_spicc, "spiccato", 120.0, gain_db=-1.5, fade_in=0.4)
    add_clip("s4_acid_2", r_acid_in, "acid", 120.0, gain_db=-0.5)
    add_clip("s4_brass_sw", r_brass_sw, "war_brass", 120.0, gain_db=0.5)

    # ── 05 · Ylikellotus (B37–B48, b=135..180): Relentless 118->148 BPM Accelerando!
    for idx, b in enumerate((135.0, 150.0, 165.0)):
        add_clip(f"s5_kit_{idx}", r_kit, "kit", b, gain_db=0.3)
        add_clip(f"s5_taiko_{idx}", r_taiko, "taiko", b, gain_db=0.0)
        add_clip(f"s5_cym_{idx}", r_cym, "cymbals", b, gain_db=0.0)
        add_clip(f"s5_acid_{idx}", r_acid if idx == 0 else r_acid_cli, "acid", b, gain_db=0.2)
        add_clip(f"s5_reese_{idx}", r_reese, "reese", b, gain_db=0.2)
        add_clip(f"s5_djent_{idx}", r_djent, "djent", b, gain_db=-0.5 if idx == 0 else 0.0)
        add_clip(f"s5_spicc_{idx}", r_spicc if idx == 0 else r_spicc_hi, "spiccato", b, gain_db=-0.5)
        add_clip(f"s5_step_{idx}", r_step_hi, "stepper", b, gain_db=-1.8)
        # Trade Minimoog & MPE Violin on B41–B48 (`b=150..180`)!
        if idx == 0:
            add_clip("s5_moog_0", r_moog, "moog", b, gain_db=0.6)
        else:
            add_clip(f"s5_moog_du_{idx}", r_moog_du, "moog", b, gain_db=1.0)
            add_clip(f"s5_vn_du_{idx}", r_vn_du, "violin", b, gain_db=1.5)
        if idx >= 1:
            add_clip(f"s5_brass_{idx}", r_brass, "war_brass", b, gain_db=-1.0)

    # ── 06 · Nollapiste (B49–B56, b=180..210): 148->156 BPM Maximum Panic Overdrive!
    for idx, b in enumerate((180.0, 195.0)):
        add_clip(f"s6_kit_{idx}", r_kit, "kit", b, gain_db=0.5)
        add_clip(f"s6_taiko_{idx}", r_taiko, "taiko", b, gain_db=0.5)
        add_clip(f"s6_cym_{idx}", r_cym, "cymbals", b, gain_db=0.3)
        add_clip(f"s6_acid_{idx}", r_acid_cli, "acid", b, gain_db=0.4)
        add_clip(f"s6_reese_{idx}", r_reese, "reese", b, gain_db=0.4)
        add_clip(f"s6_djent_{idx}", r_djent, "djent", b, gain_db=0.2)
        add_clip(f"s6_spicc_{idx}", r_spicc_hi, "spiccato", b, gain_db=-0.3)
        add_clip(f"s6_brass_{idx}", r_brass, "war_brass", b, gain_db=-0.2)
        add_clip(f"s6_step_{idx}", r_step_hi, "stepper", b, gain_db=-1.5)
        add_clip(f"s6_kello_{idx}", r_kello, "kello", b, gain_db=-2.0)
        add_clip(f"s6_moog_{idx}", r_moog_hi, "moog", b, gain_db=0.8)
        add_clip(f"s6_vn_{idx}", r_vn_pk, "violin", b, gain_db=1.8)
    add_clip("s6_anvil", r_anvil, "anvil", 180.0, gain_db=0.5)

    # ── 07 · Nolla (B57–B64, b=210..240): Zero-Point Impact -> Winding-Down Clock, Stepper & Lone Violin!
    add_clip("s7_anvil", r_anvil, "anvil", 210.0, gain_db=1.0)
    add_clip("s7_brass_o", r_brass_o, "war_brass", 210.0, gain_db=-0.5, fade_out=2.0)
    add_clip("s7_kello_o", r_kello_o, "kello", 210.0, gain_db=-0.5, fade_out=1.5)
    add_clip("s7_step_o", r_step_o, "stepper", 210.0, gain_db=-1.0, fade_out=1.5)
    add_clip("s7_vn_o", r_vn_o, "violin", 225.0, gain_db=1.2, fade_in=0.2, fade_out=2.2)

    app._save()
    out_wav: Path | None = None
    if bounce:
        print("\n=== Phase 2: Bounce Full 15/16 Tempo-Mapped Master Mix ===")
        ex = app.runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = project_dir / "puuttuva_kuudestoistaosa_master.wav"
        shutil.copy2(ex.audio_path, out_wav)
        app._save()
        print(f"✓ Master bounced: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB, dur={ex.node.payload.get('duration_sec')}s)")
    return out_wav


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate Track 09 · Puuttuva kuudestoistaosa (15/16 Instrumental).")
    ap.add_argument("project_dir", nargs="?", default=str(Path.home() / "super-studio-projects" / "puuttuva_kuudestoistaosa"))
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--no-bounce", action="store_true")
    args = ap.parse_args()
    build_puuttuva_kuudestoistaosa(Path(args.project_dir), render=not args.no_render, bounce=not args.no_bounce)


if __name__ == "__main__":
    main()
