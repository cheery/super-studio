#!/usr/bin/env python3
"""Generate *"Keskiyön torni"* (`~/super-studio-projects/keskiyon_torni`) — Track 10 (Grand Finale)
of *Murtunut sekunti*! (Mostly Instrumental — ~90% Orchestral-Metal + 1 Climax Choral Proclamation)

84 bars of `6/8` (`3.0` beats/bar = `252` beats, Tempo Map `124 -> 132 -> 136 -> 116 -> 142 -> 120 BPM`, ~2:02),
resolving from **D minor** into a healed **D Major Picardy Sunrise** when the last second clicks into place!
Scene: *"Lopputaistelu kellotornin huipulla, kun kaksi eri aikaa (6/8 vs 4/4) törmäävät ja viimeinen sekunti asetetaan paikalleen."*

Built directly on `~/super-studio-projects/toimintarytmit`'s verbatim `10 · 6/8 Hemiola Boss` seeds
(`phrase_10_6_8_neural` & `phrase_10_6_8_taiko`):
  - **True 6/8 vs 4/4 Hemiola**:
      * `6/8` compound gallop (`0.0, 1.5, 3.0, 4.5, 6.0, 7.5, 9.0, 10.5`): `Konepaja-Kit`, `Spiccato-Jouset`, `Minimoog`
      * `4/4` & `3:2` hemiola power (`0.0, 1.0, 2.0` Taiko + macro `0.0, 4.0, 8.0` across 4 bars = 12 beats):
        `Taiko`, `Djent-Kitara`, `Cyber-Reese`, `Konserttituuba`, `Sotatorvi · Braaam`
  - **Cathedral & Midnight Clocktower**:
      * **Pronssikello (`gestate_bronze_bell_v1`)**: ominous tower tolls + **12 exact 1-second midnight chimes** (`@120 BPM`!)
      * **Katedraalikuoro (`gestate_choir_v1`)**: wordless vowel-morphing boss choir (`Mmm -> Oh -> Aah`)
      * **Sooloviulu (`stem_synth_v2` MPE Violin)**: soaring boss lead, aching B-section solo & D Major sunrise resolve
      * **Tornikuoro (`finnish_svs_v3` 4-voice SATB choir)**: ONE monumental climax proclamation right before midnight:
        *"Torni soi, viimeinen sekunti / palaa nyt paikalleen!"*

Structure (84 bars of `6/8`, `3.0` beats/bar = `252` beats):
  B01–B08 (b=  0.. 24)  01 · Kellotornin Huippu (124 BPM)     — Bronze Bell + Cathedral Choir + Tuba + War Brass + Anvil
  B09–B20 (b= 24.. 60)  02 · Kaksi Aikaa Herää (132 BPM)      — 6/8 Kit vs 4/4 Taiko/Reese/Tuba Hemiola -> Minimoog Theme @B13
  B21–B36 (b= 60..108)  03 · Hemiola-Törmäys (136 BPM)        — Full Boss Phase I (Djent 4/4 vs Spiccato 6/8 + Moog & Violin!)
  B37–B48 (b=108..144)  04 · Tornin Sydän (116 BPM Suvanto)   — B-Section: Bronze Bell + Clock + Choir + aching MPE Violin solo
  B49–B64 (b=144..192)  05 · Viimeinen Taistelu (138→142 BPM) — Full Boss Phase II -> 4v SVS v3 Climax Proclamation @B57!
  B65–B84 (b=192..252)  06 · Keskiyö Lyö — Ehjä Sekunti (120) — 12 exact 1-sec Midnight Chimes + healed 4/4 Clock + D Major Sunrise!

Usage:
  python3 tools/songs/generate_keskiyon_torni.py ~/super-studio-projects/keskiyon_torni --render --bounce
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

from engine.finnish import align_lyrics_to_notes, syllabify_text
from ui.commands import CommandBus, format_command
from ui.server import StudioApp

BPM = 124
KEY = "D minor"
BPB = 3.0  # 6/8 = 3.0 quarter-note beats per bar (4 bars = 12.0 beats = EXACTLY 3 bars of 4/4!)
SEED_PROJECT = Path.home() / "super-studio-projects" / "toimintarytmit" / "studio.json"
CHOIR_SINGER = REPO_ROOT / "models" / "voices" / "fi_baritone_pop.flac"

CLIMAX_CHANT_LYRICS = (
    "Torni soi, viimeinen sekunti\n"
    "palaa nyt paikalleen"
)


def _nt(sb: float, dur: float, pitch: int, vel: int = 100, **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    d.update(extra)
    return d


def _load_seed_10() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load verbatim `phrase_10_6_8_neural` & `phrase_10_6_8_taiko` from `toimintarytmit`."""
    raw = json.loads(SEED_PROJECT.read_text(encoding="utf-8"))
    by_id = {n["id"]: n for n in raw.get("nodes", [])}

    def _grab(pid: str) -> list[dict[str, Any]]:
        return [
            _nt(float(x["start_beat"]), float(x["dur_beats"]), int(x["pitch"]), int(x.get("velocity", 100)))
            for x in by_id[pid]["payload"]["notes"]
        ]

    return _grab("phrase_10_6_8_neural"), _grab("phrase_10_6_8_taiko")


def _verify_vocal(name: str, notes: list[dict[str, Any]], lyrics: str) -> None:
    syls = syllabify_text(lyrics)
    assert len(syls) == len(notes), f"[{name}] syllable mismatch: {len(syls)} vs {len(notes)}"
    rep = align_lyrics_to_notes(lyrics, notes)
    assert rep.status == "exact" and not rep.overflow_syllables, f"[{name}] alignment: {rep}"


# ── 6/8 vs 4/4 Hemiola Orchestral-Metal Phrases (4 bars = 12 beats = 3x 4/4!) ─
# Macro 4/4 Hemiola Harmony across 12 beats:
#   Beats 0..4 = Dm | Beats 4..8 = Bb | Beats 8..10 = Gm/C | Beats 10..12 = A7 (C# leading tone!)

def _bronze_bell_intro_8bar() -> list[dict[str, Any]]:
    """8-bar (24 beats) ominous clocktower Bronze Bell tolls on D4 / A3."""
    return [
        _nt(0.0, 5.5, 62, 114),    # D4
        _nt(6.0, 5.5, 57, 102),    # A3
        _nt(12.0, 5.5, 62, 118),   # D4
        _nt(18.0, 5.5, 65, 112),   # F4 ominous climb!
    ]


def _bronze_bell_boss_4bar() -> list[dict[str, Any]]:
    """4-bar (12 beats) Bronze Bell tolling on the macro `4/4` hemiola beats (`0, 4, 8`)!"""
    return [
        _nt(0.0, 3.8, 62, 116),    # D4 @ 0
        _nt(4.0, 3.8, 58, 110),    # Bb3 @ 4 (4/4 hemiola!)
        _nt(8.0, 3.8, 61, 114),    # C#4 @ 8 (harmonic minor tension!)
    ]


def _bronze_bell_midnight_12_chimes_8bar() -> list[dict[str, Any]]:
    """8 bars (`24 beats` @ `120 BPM` = `12.0 seconds`!): TWELVE exact 1-second Midnight Chimes (`D4`)!"""
    notes: list[dict[str, Any]] = []
    for k in range(12):
        vel = 118 if k in (0, 11) else (98 + (k % 2) * 8)
        notes.append(_nt(k * 2.0, 1.90 if k < 11 else 5.5, 62, vel))
    return notes


def _kello_6_8_4bar() -> list[dict[str, Any]]:
    """4-bar `6/8` compound clockwork tick (`0.0, 0.5, 1.0 | 1.5, 2.0, 2.5`)."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * BPB
        ps = [74, 69, 77, 74, 69, 76] if bar < 3 else [73, 69, 76, 73, 76, 81]
        for i, p in enumerate(ps):
            notes.append(_nt(b + i * 0.5, 0.22, p, 98 if i in (0, 3) else 66))
    return notes


def _kello_healed_4_4_12bar() -> list[dict[str, Any]]:
    """12 bars (`36 beats` @ `120 BPM`) of HEALED, UNBROKEN `4/4` clock ticks (`1.0` beat = `0.5s`) fading peacefully!"""
    notes: list[dict[str, Any]] = []
    for step in range(32):
        # Clean, serene D Major (D5, F#5, A5) clock ticks every 1.0 beat (0.5 sec) — zero broken time!
        p = [74, 81, 78, 81][step % 4]
        v = max(36, 84 - step * 2)
        notes.append(_nt(float(step), 0.25, p, v))
    return notes


def _reese_hemiola_4bar() -> list[dict[str, Any]]:
    """4-bar (`12 beats`) Cyber-Reese stomping the macro `4/4` hemiola (`0..4 Dm | 4..8 Bb | 8..10 C | 10..12 A`)!"""
    return [
        # Macro 4/4 Bar 1 (0..4): D1
        _nt(0.0, 1.85, 26, 120), _nt(2.0, 1.85, 26, 114),
        # Macro 4/4 Bar 2 (4..8): Bb0/Bb1 (34)
        _nt(4.0, 1.85, 34, 118), _nt(6.0, 1.85, 34, 112),
        # Macro 4/4 Bar 3 (8..12): G1 (31) -> A1 (33)
        _nt(8.0, 1.85, 31, 118), _nt(10.0, 1.85, 33, 124),
    ]


def _tuba_hemiola_4bar() -> list[dict[str, Any]]:
    """4-bar (`12 beats`) Concert Tuba monumental low brass `4/4` hemiola pillars against `6/8`!"""
    return [
        _nt(0.0, 3.8, 38, 114),    # D2
        _nt(4.0, 3.8, 34, 112),    # Bb1
        _nt(8.0, 1.9, 31, 114),    # G1
        _nt(10.0, 1.9, 33, 120),   # A1
    ]


def _tuba_pedal_8bar(*, major: bool = False) -> list[dict[str, Any]]:
    """8-bar deep Concert Tuba foundation for Overture (Dm) or Midnight Sunrise (D Major!)."""
    if major:
        return [
            _nt(0.0, 7.8, 38, 96),     # D2
            _nt(8.0, 7.8, 43, 94),     # G2 (warm IV)
            _nt(16.0, 7.8, 38, 90),    # D2 home!
        ]
    return [
        _nt(0.0, 11.8, 38, 102),
        _nt(12.0, 5.8, 34, 100),
        _nt(18.0, 5.8, 33, 108),
    ]


def _djent_hemiola_4bar() -> list[dict[str, Any]]:
    """4-bar (`12 beats`) Djent power-chugs slamming `4/4` hemiola (`0, 1, 2, 3 | 4, 5, 6, 7 | 8, 9, 10, 11`) across `6/8`!"""
    # Exact quarter-note 4/4 chugs colliding with the 6/8 kit snare at 1.5, 4.5, 7.5, 10.5!
    sections = [(0.0, 26), (4.0, 34), (8.0, 31), (10.0, 33)]
    notes: list[dict[str, Any]] = []
    for sb0, r in sections:
        span = 4.0 if sb0 < 8.0 else 2.0
        t = 0.0
        while t < span - 1e-4:
            for sub, dur, v in [(0.0, 0.38, 122), (0.5, 0.28, 104)]:
                if t + sub < span - 1e-4:
                    notes.append(_nt(sb0 + t + sub, dur, r, v))
                    notes.append(_nt(sb0 + t + sub, dur, r + 7, max(82, v - 10)))
            t += 1.0
    return notes


def _spiccato_6_8_4bar(*, octave_shift: int = 0) -> list[dict[str, Any]]:
    """4-bar (`12 beats`) galloping `6/8` Spiccato Strings ostinato (`0.0, 0.5, 1.0 | 1.5, 2.0, 2.5`)!"""
    sh = int(octave_shift)
    # Follows macro Dm (0..4) | Bb (4..8) | Gm (8..10) | A7 (10..12) while accenting 6/8 dotted-quarters (0, 1.5, 3.0, 4.5...)!
    pitches_24 = [
        # 0..4 (Dm, 8 eighths)
        62, 65, 69, 65, 62, 69, 74, 69,
        # 4..8 (Bb, 8 eighths)
        58, 62, 65, 62, 58, 65, 70, 65,
        # 8..10 (Gm, 4 eighths) + 10..12 (A7 with C#!, 4 eighths)
        67, 70, 74, 70, 69, 73, 76, 73,
    ]
    notes: list[dict[str, Any]] = []
    for i, p in enumerate(pitches_24):
        # Accent EVERY 3rd eighth note (`i % 3 == 0` -> 0.0, 1.5, 3.0, 4.5, 6.0, 7.5, 9.0, 10.5 = pure 6/8 gallop!)
        vel = 114 if (i % 3 == 0) else 80
        notes.append(_nt(i * 0.5, 0.26, p + sh, vel))
    return notes


def _brass_hemiola_4bar() -> list[dict[str, Any]]:
    """4-bar (`12 beats`) monumental War Brass Braaam punches on macro `4/4` beats (`0, 4, 8, 10`)!"""
    return [
        _nt(0.0, 3.2, 26, 122), _nt(0.0, 3.2, 38, 104),
        _nt(4.0, 3.2, 34, 118),
        _nt(8.0, 1.8, 31, 118),
        _nt(10.0, 1.9, 33, 124), _nt(10.0, 1.9, 21, 114),
    ]


def _brass_intro_8bar() -> list[dict[str, Any]]:
    return [_nt(12.0, 11.0, 26, 112), _nt(12.0, 11.0, 38, 94)]


def _brass_midnight_4bar() -> list[dict[str, Any]]:
    return [_nt(0.0, 8.5, 26, 120), _nt(0.0, 8.5, 38, 100)]


def _choir_pad_intro_8bar() -> list[dict[str, Any]]:
    """8-bar ominous wordless Cathedral Choir (`gestate_choir_v1`, Dm -> Bb -> A7)."""
    return [
        _nt(0.0, 11.8, 50, 96), _nt(0.0, 11.8, 57, 92), _nt(0.0, 11.8, 62, 94),
        _nt(12.0, 5.8, 46, 98), _nt(12.0, 5.8, 53, 94), _nt(12.0, 5.8, 62, 96),
        _nt(18.0, 5.8, 45, 104), _nt(18.0, 5.8, 52, 98), _nt(18.0, 5.8, 61, 102),
    ]


def _choir_pad_boss_4bar() -> list[dict[str, Any]]:
    """4-bar (`12 beats`) epic wordless Cathedral Boss Choir riding the `4/4` hemiola chords!"""
    return [
        # Dm (0..4)
        _nt(0.0, 3.9, 50, 108), _nt(0.0, 3.9, 57, 104), _nt(0.0, 3.9, 65, 108),
        # Bb (4..8)
        _nt(4.0, 3.9, 46, 106), _nt(4.0, 3.9, 53, 102), _nt(4.0, 3.9, 62, 106),
        # Gm (8..10)
        _nt(8.0, 1.9, 55, 108), _nt(8.0, 1.9, 58, 104), _nt(8.0, 1.9, 67, 108),
        # A7 (10..12)
        _nt(10.0, 1.9, 52, 112), _nt(10.0, 1.9, 57, 108), _nt(10.0, 1.9, 61, 112),
    ]


def _choir_pad_sunrise_12bar() -> list[dict[str, Any]]:
    """12-bar (`36 beats`) radiant D MAJOR PICARDY SUNRISE Cathedral Choir (`Dm -> Bbmaj7 -> G -> D MAJOR!!`)!"""
    return [
        # 0..12: Dm -> Bbmaj7 (remembering the struggle as midnight chimes!)
        _nt(0.0, 5.8, 50, 88), _nt(0.0, 5.8, 57, 84), _nt(0.0, 5.8, 65, 86),
        _nt(6.0, 5.8, 46, 90), _nt(6.0, 5.8, 57, 86), _nt(6.0, 5.8, 62, 88),
        # 12..24: G major -> A sus4 -> A major (light breaking through clouds!)
        _nt(12.0, 5.8, 47, 94), _nt(12.0, 5.8, 55, 92), _nt(12.0, 5.8, 62, 94),
        _nt(18.0, 5.8, 45, 98), _nt(18.0, 5.8, 57, 96), _nt(18.0, 5.8, 64, 98),
        # 24..36: RADIANT D MAJOR PICARDY RESOLUTION (`D3 - A3 - D4 - F#4`!)
        _nt(24.0, 11.5, 50, 104), _nt(24.0, 11.5, 57, 100), _nt(24.0, 11.5, 62, 102), _nt(24.0, 11.5, 66, 106),
    ]


def _moog_boss_theme_8bar(*, octave_shift: int = 0) -> list[dict[str, Any]]:
    """8-bar (`24 beats`) heroic `6/8` Minimoog Boss Theme soaring across the `4/4` hemiola foundation!"""
    sh = int(octave_shift)
    pts = [
        # Bars 0-3 (0..12, Dm -> Bb -> Gm -> A7): heroic 6/8 dotted-quarter leaps!
        (0.0, 1.4, 62, 116), (1.5, 1.4, 69, 120), (3.0, 0.9, 70, 118),
        (4.0, 1.4, 69, 118), (5.5, 1.4, 65, 114), (7.0, 0.9, 67, 116),
        (8.0, 1.4, 69, 120), (9.5, 0.45, 67, 114), (10.0, 1.8, 64, 122),
        # Bars 4-7 (12..24): higher climax answer peaking on D5 -> C#5 -> D5!
        (12.0, 1.4, 69, 120), (13.5, 1.4, 74, 124), (15.0, 0.9, 76, 122),
        (16.0, 1.4, 74, 122), (17.5, 1.4, 70, 118), (19.0, 0.9, 69, 116),
        (20.0, 1.4, 67, 120), (21.5, 0.45, 69, 116), (22.0, 1.8, 73, 124),  # C#5 harmonic minor!
    ]
    return [_nt(sb, d, p + sh, v) for sb, d, p, v in pts]


def _violin_boss_phase1_8bar() -> list[dict[str, Any]]:
    """8-bar (`24 beats`) fiery `6/8` MPE Solo Violin boss melody answering Minimoog (`D5..Bb5`)."""
    return [
        _nt(0.0, 1.4, 74, 116, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 44, "rate_hz": 5.8}]),
        _nt(1.5, 1.4, 77, 120, shells=[{"type": "vibrato", "depth_cents": 46, "rate_hz": 5.8}]),
        _nt(3.0, 0.9, 81, 122),
        _nt(4.0, 1.9, 82, 124, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 50, "rate_hz": 6.0}]),
        _nt(6.0, 1.8, 81, 118),
        _nt(8.0, 1.8, 79, 120, shells=[{"type": "vibrato", "depth_cents": 48, "rate_hz": 5.9}]),
        _nt(10.0, 1.9, 73, 122, shells=[{"type": "slide", "in_st": 2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 50, "rate_hz": 6.0}]),
        # Bars 4-7
        _nt(12.0, 1.4, 74, 120, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 48, "rate_hz": 5.9}]),
        _nt(13.5, 1.4, 81, 124),
        _nt(15.0, 0.9, 82, 124),
        _nt(16.0, 1.9, 84, 126, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 54, "rate_hz": 6.1}]),
        _nt(18.0, 1.8, 82, 122),
        _nt(20.0, 1.8, 81, 122, shells=[{"type": "vibrato", "depth_cents": 52, "rate_hz": 6.0}]),
        _nt(22.0, 1.9, 76, 124, shells=[{"type": "vibrato", "depth_cents": 50, "rate_hz": 6.0}]),
    ]


def _violin_eye_of_storm_12bar() -> list[dict[str, Any]]:
    """12-bar (`36 beats`) heartbreaking, soaring MPE Solo Violin solo in the B-Section (`Tornin Sydän`)."""
    return [
        _nt(0.0, 2.9, 74, 92, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 36, "rate_hz": 5.2}]),
        _nt(3.0, 2.9, 77, 98, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 40, "rate_hz": 5.4}]),
        _nt(6.0, 2.9, 81, 106, shells=[{"type": "vibrato", "depth_cents": 44, "rate_hz": 5.6}]),
        _nt(9.0, 2.9, 79, 100, shells=[{"type": "slide", "in_st": 2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 40, "rate_hz": 5.4}]),
        _nt(12.0, 2.9, 77, 102, shells=[{"type": "vibrato", "depth_cents": 42, "rate_hz": 5.5}]),
        _nt(15.0, 2.9, 76, 98, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 40, "rate_hz": 5.4}]),
        _nt(18.0, 2.9, 74, 104, shells=[{"type": "vibrato", "depth_cents": 42, "rate_hz": 5.5}]),
        _nt(21.0, 2.9, 73, 108, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 46, "rate_hz": 5.7}]),
        # Climbing back into Final Boss Phase II!
        _nt(24.0, 2.9, 74, 112, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 48, "rate_hz": 5.8}]),
        _nt(27.0, 2.9, 77, 116, shells=[{"type": "vibrato", "depth_cents": 50, "rate_hz": 5.9}]),
        _nt(30.0, 2.9, 81, 122, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 54, "rate_hz": 6.0}]),
        _nt(33.0, 2.9, 85, 126, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 56, "rate_hz": 6.1}]),
    ]


def _violin_sunrise_12bar() -> list[dict[str, Any]]:
    """12-bar (`36 beats`) healed D MAJOR Picardy sunrise MPE Solo Violin resolving to warm `F#5 -> D5`!"""
    return [
        # 0..12: tender reflection as midnight chimes finish
        _nt(0.0, 5.8, 74, 88, shells=[{"type": "vibrato", "depth_cents": 34, "rate_hz": 5.0}]),
        _nt(6.0, 5.8, 77, 92, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 38, "rate_hz": 5.1}]),
        # 12..24: G -> A lift into dawn
        _nt(12.0, 5.8, 79, 98, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 40, "rate_hz": 5.2}]),
        _nt(18.0, 5.8, 81, 102, shells=[{"type": "vibrato", "depth_cents": 42, "rate_hz": 5.3}]),
        # 24..36: RADIANT D MAJOR (`F#5 -> D5` Picardy sunrise peace!)
        _nt(24.0, 5.5, 78, 96, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 38, "rate_hz": 5.0}]),
        _nt(29.5, 6.2, 74, 84, shells=[{"type": "slide", "in_st": 2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 30, "rate_hz": 4.7}]),
    ]


def _cym_6_8_4bar() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 2.6, 49, 118),
        _nt(4.0, 2.0, 52, 108),
        _nt(8.0, 2.0, 55, 112),
        _nt(11.0, 1.0, 49, 116),
    ]


def _anvil_boss_4bar() -> list[dict[str, Any]]:
    return [_nt(0.0, 4.0, 26, 122), _nt(0.0, 3.8, 38, 102), _nt(8.0, 3.8, 33, 114)]


def _anvil_midnight_4bar() -> list[dict[str, Any]]:
    return [_nt(0.0, 8.0, 26, 126), _nt(0.0, 7.5, 38, 108)]


def _choir_climax_chant_8bar() -> list[dict[str, Any]]:
    """15 monumental choral syllables across 8 bars (`24 beats` = `6` macro `4/4` bars!) right before midnight!
    `Tor-ni soi, vii-mei-nen se-kun-ti / pa-laa nyt pai-kal-leen!`
    """
    pts = [
        # 0..12: Tor-ni soi (3) | vii-mei-nen (3) | se-kun-ti (3) -> riding the 4/4 hemiola!
        (0.0, 1.4, 57, 118), (1.5, 1.4, 57, 114), (3.0, 2.8, 62, 124),
        (6.0, 0.9, 62, 118), (7.0, 0.9, 65, 122), (8.0, 1.4, 64, 120),
        (9.5, 0.9, 62, 120), (10.5, 0.9, 64, 122), (11.5, 1.8, 65, 124),
        # 14..24: pa-laa nyt (3) | pai-kal-leen! (3) -> triumphant A4 -> G4 -> A4 -> D4/A4!
        (14.0, 1.4, 65, 122), (15.5, 1.4, 67, 124), (17.0, 1.8, 69, 126),
        (19.0, 1.4, 67, 124), (20.5, 1.4, 64, 124), (22.0, 2.0, 62, 126),
    ]
    notes = [_nt(sb, d, p, v) for sb, d, p, v in pts]
    _verify_vocal("CLIMAX CHANT", notes, CLIMAX_CHANT_LYRICS)
    return notes


# ── Project Builder ──────────────────────────────────────────────────────────

def build_keskiyon_torni(project_dir: Path, *, render: bool = True, bounce: bool = True) -> Path | None:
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

    # ── 1. Grand Finale Voices ───────────────────────────────────────────────
    v_bell = _mk_voice("voice_bell", "Pronssikello (Torni)", "wasm_synth", "gestate_bronze_bell_v1", knobs={"shimmer": 0.58, "decay_knob": 0.72, "strike_bright": 0.60, "room_mix": 0.34})
    v_kello = _mk_voice("voice_kello", "Kellonviisari", "wasm_synth", "gestate_marimba_v1", knobs={"decay_knob": 0.08, "mallet_hard": 0.72, "material": 0.62, "room_mix": 0.14})
    v_choir_pad = _mk_voice("voice_choir_pad", "Katedraalikuoro (WASM)", "wasm_synth", "gestate_choir_v1", knobs={"vowel": 0.62, "tract": 0.34, "ensemble": 0.72, "breath": 0.22, "vibrato": 0.44, "hall": 0.52})
    v_moog = _mk_voice("voice_moog", "Minimoog Boss Lead", "wasm_synth", "gestate_moog_sub_v1", knobs={"wave": 0.66, "fat": 0.60, "cutoff": 0.64, "resonance": 0.34, "env_mod": 0.56, "shape": 0.44})
    v_violin = _mk_voice("voice_violin", "Sooloviulu (Neural MPE)", "stem_synth", "stem_synth_v2", extra_dp={"instrument": "violin"})
    v_tuba = _mk_voice("voice_tuba", "Konserttituuba", "wasm_synth", "gestate_tuba_v1", knobs={"brassiness": 0.58, "bell_warmth": 0.66, "room_mix": 0.26})
    v_brass = _mk_voice("voice_brass", "Sotatorvi · Braaam", "wasm_synth", "gestate_war_brass_v1", knobs={"blare": 0.78, "growl": 0.48, "hall": 0.48, "sub_amt": 0.74, "swell": 0.48})
    v_kit = _mk_voice("voice_kit", "Konepaja-Kit (6/8)", "wasm_synth", "gestate_drums_v1", knobs={"punch": 0.80, "tone": 0.64, "room_mix": 0.22})
    v_taiko = _mk_voice("voice_taiko", "Hemiola-Taiko (4/4)", "wasm_synth", "gestate_membrane_v1", knobs={"kettle_tune": 0.36, "skin_decay": 0.56, "stick_snap": 0.76, "room_mix": 0.28})
    v_anvil = _mk_voice("voice_anvil", "Alasin (Torni)", "wasm_synth", "gestate_monolith_bell_v1", knobs={"alloy": 0.52, "clang": 0.84, "grit": 0.54, "decay_knob": 0.74, "abyss": 0.46})
    v_cym = _mk_voice("voice_cym", "Peltilautaset (B20)", "wasm_synth", "gestate_cymbal_plate_v1", knobs={"plate_bright": 0.64, "turbulence": 0.68, "decay_knob": 0.58})
    v_reese = _mk_voice("voice_reese", "Cyber-Reese (4/4)", "wasm_synth", "gestate_reese_bass_v1", knobs={"detune": 0.56, "glide": 0.22, "grit": 0.72, "snarl": 0.68, "sub_amt": 0.68})
    v_djent = _mk_voice("voice_djent", "Djent-Kitara (4/4)", "wasm_synth", "gestate_djent_guitar_v1", knobs={"amp_gain": 0.82, "cab_tone": 0.62, "palm_mute": 0.62, "pick_amt": 0.70, "room_amt": 0.22})
    v_spicc = _mk_voice("voice_spicc", "Spiccato-Jouset (6/8)", "wasm_synth", "gestate_string_spiccato_v1", knobs={"bite": 0.76, "hall": 0.38, "section_amt": 0.68, "tight": 0.78, "tone": 0.58})

    assert CHOIR_SINGER.is_file()
    r_vch = bus.execute(format_command("voice.create", name="Tornikuoro (SVS 4v)", role="vocal", engine="finnish_svs", model="finnish_svs_v3", ref=str(CHOIR_SINGER), node_id="voice_tornikuoro"))
    assert r_vch.ok, r_vch.error
    bus.execute("voice.update voice_tornikuoro choir_voices=4 choir_section=mixed choir_spread=0.82 vocal_loudness=0.90 vocal_effort=0.86 vocal_breathiness=0.14")
    v_tornikuoro = "voice_tornikuoro"

    # ── 2. MixBoard & Cathedral Channels ─────────────────────────────────────
    ch_hall = g.create_node(
        "mix_channel",
        {
            "channel_key": "tower_hall",
            "name": "Tornihalli (Send)",
            "gain_node_id": _dec(-5.2, "dB", "Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Hall Pan"),
            "fx_chain_node_id": _fx([{"type": "hpf", "enabled": True, "freq_hz": 140}, {"type": "room", "enabled": True, "decay_sec": 1.85, "wet": 1.0}], "hall", "Hall FX"),
            "sends": [],
            "mute": False,
            "solo": False,
        },
        node_id="ch_hall",
        name="Tornihalli (Send)",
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

    ch_tornikuoro = mk_ch("ch_tornikuoro", "tornikuoro", "Tornikuoro (SVS 4v)", 4.2, 0.0, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 2.8, "high_db": 2.4},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 3.4, "attack_ms": 6.0, "release_ms": 95.0},
    ])

    def _choir_duck(thresh: float = -25.0, ratio: float = 4.0) -> list[dict[str, Any]]:
        return [{"type": "comp", "enabled": True, "sidechain_node_id": ch_tornikuoro, "threshold_db": thresh, "ratio": ratio, "attack_ms": 6.0, "release_ms": 140.0}]

    ch_bell = mk_ch("ch_bell", "bell", "Pronssikello (Torni)", -1.6, 0.16, 0.42, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -0.6, "mid_db": 1.0, "high_db": 0.6},
    ])
    ch_choir_pad = mk_ch("ch_choir_pad", "choir_pad", "Katedraalikuoro", -3.2, 0.0, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 130},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 1.2, "high_db": 1.0},
        *_choir_duck(-26.0, 4.5),
    ])
    ch_moog = mk_ch("ch_moog", "moog", "Minimoog Boss Lead", -2.0, -0.18, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -0.8, "mid_db": 1.6, "high_db": 1.2},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 2.6, "attack_ms": 8.0, "release_ms": 100.0},
        {"type": "delay", "enabled": True, "time_ms": 227.0, "feedback": 0.22, "wet": 0.15},
    ])
    ch_violin = mk_ch("ch_violin", "violin", "Sooloviulu (MPE)", -1.4, 0.20, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 200},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 0.8, "high_db": 0.2},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 2.6, "attack_ms": 10.0, "release_ms": 110.0},
        {"type": "delay", "enabled": True, "time_ms": 227.0, "feedback": 0.24, "wet": 0.18},
    ])
    ch_tuba = mk_ch("ch_tuba", "tuba", "Konserttituuba", -3.8, -0.12, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 32},
        {"type": "eq3", "enabled": True, "low_db": 1.4, "mid_db": 0.2, "high_db": -0.8},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 2.4, "attack_ms": 14.0, "release_ms": 140.0},
        *_choir_duck(-26.0, 3.6),
    ])
    ch_kello = mk_ch("ch_kello", "kello", "Kellonviisari", -2.6, -0.20, 0.22, [
        {"type": "hpf", "enabled": True, "freq_hz": 220},
        {"type": "delay", "enabled": True, "time_ms": 250.0, "feedback": 0.22, "wet": 0.18},
    ])
    ch_kit = mk_ch("ch_kit", "kit", "Konepaja-Kit (6/8)", -1.4, 0.0, 0.18, [
        {"type": "hpf", "enabled": True, "freq_hz": 34},
        {"type": "eq3", "enabled": True, "low_db": 1.4, "mid_db": 0.4, "high_db": 1.4},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 3.0, "attack_ms": 8.0, "release_ms": 95.0},
        {"type": "drive", "enabled": True, "amount": 0.12},
        *_choir_duck(-26.0, 3.6),
    ])
    ch_taiko = mk_ch("ch_taiko", "taiko", "Hemiola-Taiko", -1.8, -0.06, 0.26, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.6, "mid_db": 0.0, "high_db": 0.6},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.6, "attack_ms": 12.0, "release_ms": 130.0},
        *_choir_duck(-26.0, 3.6),
    ])
    ch_anvil = mk_ch("ch_anvil", "anvil", "Alasin (Torni)", -3.2, 0.16, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 90},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 0.6, "high_db": -0.6},
    ])
    ch_cym = mk_ch("ch_cym", "cymbals", "Peltilautaset (B20)", -5.6, -0.22, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 240},
        *_choir_duck(-26.0, 3.8),
    ])
    ch_reese = mk_ch("ch_reese", "reese", "Cyber-Reese (4/4)", -4.8, 0.0, 0.08, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.4, "mid_db": -1.2, "high_db": 0.4},
        {"type": "comp", "enabled": True, "sidechain_node_id": ch_kit, "threshold_db": -17.0, "ratio": 3.4, "attack_ms": 5.0, "release_ms": 90.0},
        *_choir_duck(-26.0, 4.0),
    ])
    ch_djent = mk_ch("ch_djent", "djent", "Djent-Kitara (4/4)", -4.8, 0.0, 0.14, [
        {"type": "hpf", "enabled": True, "freq_hz": 95},
        {"type": "eq3", "enabled": True, "low_db": -0.4, "mid_db": 1.0, "high_db": 0.6},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.8, "attack_ms": 6.0, "release_ms": 95.0},
        {"type": "drive", "enabled": True, "amount": 0.10},
        *_choir_duck(-24.0, 4.5),
    ])
    ch_spicc = mk_ch("ch_spicc", "spiccato", "Spiccato-Jouset (6/8)", -4.8, 0.0, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -0.6, "mid_db": 0.6, "high_db": 1.2},
        {"type": "chorus", "enabled": True, "depth_ms": 2.5, "rate_hz": 0.55, "wet": 0.16},
        *_choir_duck(-25.0, 4.2),
    ])
    ch_brass = mk_ch("ch_brass", "war_brass", "Sotatorvi · Braaam", -5.0, 0.0, 0.26, [
        {"type": "hpf", "enabled": True, "freq_hz": 32},
        {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": 0.2, "high_db": 0.8},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 2.4, "attack_ms": 14.0, "release_ms": 160.0},
        *_choir_duck(-25.0, 4.2),
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Keskiyön torni Master",
            "channel_ids": [
                ch_tornikuoro, ch_bell, ch_choir_pad, ch_moog, ch_violin, ch_tuba, ch_kello,
                ch_kit, ch_taiko, ch_anvil, ch_cym,
                ch_reese, ch_djent, ch_spicc, ch_brass, ch_hall,
            ],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-12.5, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 28},
                    {"type": "comp", "enabled": True, "threshold_db": -12.0, "ratio": 2.0, "attack_ms": 16.0, "release_ms": 140.0},
                    {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
                ],
                "master",
                "Master Bus FX",
            ),
        },
        node_id="mix_master",
        name="Keskiyön torni Master",
    )
    g.bind_tag("project.master", "mix_master")

    # ── 3. Phrases (6/8 vs 4/4 Hemiola -> Healed 4/4 Midnight Sunrise!) ──────
    seed_kit, seed_taiko = _load_seed_10()

    def mk_phr(pid: str, name: str, bars: int, notes: list[dict[str, Any]], *, lyrics: str = "", autos: list[dict[str, Any]] | None = None) -> str:
        pl: dict[str, Any] = {"name": name, "length_bars": bars, "time_sig": "6/8", "notes": notes, "lyrics_text": lyrics, "language": "fi"}
        if autos:
            pl["automations"] = autos
        g.create_node("phrase", pl, node_id=pid, name=name, label=name)
        return pid

    def mk_curve(cid: str, label: str, param: str, pts: list[tuple[float, float]]) -> str:
        g.create_node(
            "curve",
            {"points": [{"beat": round(b, 4), "value": round(v, 4), "interp": "linear"} for b, v in pts], "target_param": param, "interpolation": "linear", "unit": "norm"},
            node_id=cid,
            name="",
            label=label,
        )
        return cid

    cv_ch_in = mk_curve("kt_cv_ch_in", "Choir Intro Vowel", "knob.vowel", [(0.0, 0.14), (12.0, 0.44), (24.0, 0.72)])
    cv_ch_sun = mk_curve("kt_cv_ch_sun", "Choir Sunrise Vowel", "knob.vowel", [(0.0, 0.20), (12.0, 0.48), (24.0, 0.84), (36.0, 0.76)])

    p_kit = mk_phr("kt_p_kit", "10 · 6/8 Hemiola Kit", 4, seed_kit)
    p_taiko = mk_phr("kt_p_taiko", "10 · 6/8 Hemiola Taiko", 4, seed_taiko)
    p_bell_in = mk_phr("kt_p_bell_in", "Pronssikello Alkusoitto", 8, _bronze_bell_intro_8bar())
    p_bell_b = mk_phr("kt_p_bell_b", "Pronssikello Hemiola", 4, _bronze_bell_boss_4bar())
    p_bell_12 = mk_phr("kt_p_bell_12", "Keskiyön 12 Lyöntiä!", 8, _bronze_bell_midnight_12_chimes_8bar())
    p_kello_6 = mk_phr("kt_p_kello_6", "6/8 Kellonviisari", 4, _kello_6_8_4bar())
    p_kello_4 = mk_phr("kt_p_kello_4", "Ehjä 4/4 Kellonviisari", 12, _kello_healed_4_4_12bar())
    p_reese = mk_phr("kt_p_reese", "4/4 Hemiola Reese (Dm)", 4, _reese_hemiola_4bar())
    p_tuba = mk_phr("kt_p_tuba", "4/4 Hemiola Tuuba", 4, _tuba_hemiola_4bar())
    p_tuba_in = mk_phr("kt_p_tuba_in", "Tuuba Alkupedaali", 8, _tuba_pedal_8bar(major=False))
    p_tuba_sun = mk_phr("kt_p_tuba_sun", "Tuuba D-Duuri Aamu", 8, _tuba_pedal_8bar(major=True))
    p_djent = mk_phr("kt_p_djent", "4/4 Hemiola Djent", 4, _djent_hemiola_4bar())
    p_spicc = mk_phr("kt_p_spicc", "6/8 Spiccato-Jouset", 4, _spiccato_6_8_4bar(octave_shift=0))
    p_spicc_hi = mk_phr("kt_p_spicc_hi", "6/8 Spiccato Korkea", 4, _spiccato_6_8_4bar(octave_shift=12))
    p_brass = mk_phr("kt_p_brass", "4/4 Hemiola Sotatorvi", 4, _brass_hemiola_4bar())
    p_brass_in = mk_phr("kt_p_brass_in", "Sotatorvi Alkusoitto", 8, _brass_intro_8bar())
    p_brass_mid = mk_phr("kt_p_brass_mid", "Sotatorvi Keskiyö", 4, _brass_midnight_4bar())
    p_choir_in = mk_phr("kt_p_choir_in", "Katedraalikuoro Alku", 8, _choir_pad_intro_8bar(), autos=[{"param": "knob.vowel", "curve_node_id": cv_ch_in, "label": "Vowel"}])
    p_choir_b = mk_phr("kt_p_choir_b", "Katedraalikuoro Boss", 4, _choir_pad_boss_4bar())
    p_choir_sun = mk_phr("kt_p_choir_sun", "Katedraalikuoro Auringonnousu", 12, _choir_pad_sunrise_12bar(), autos=[{"param": "knob.vowel", "curve_node_id": cv_ch_sun, "label": "Vowel"}])
    p_moog = mk_phr("kt_p_moog", "6/8 Minimoog Boss-Teema", 8, _moog_boss_theme_8bar(octave_shift=0))
    p_moog_hi = mk_phr("kt_p_moog_hi", "6/8 Minimoog Korkea", 8, _moog_boss_theme_8bar(octave_shift=12))
    p_cym = mk_phr("kt_p_cym", "6/8 Peltilautaset", 4, _cym_6_8_4bar())
    p_anvil_b = mk_phr("kt_p_anvil_b", "Alasin Hemiola", 4, _anvil_boss_4bar())
    p_anvil_m = mk_phr("kt_p_anvil_m", "Alasin Keskiyö", 4, _anvil_midnight_4bar())

    p_vn_b1 = mk_phr("kt_p_vn_b1", "Viulu Boss-Vaihe I", 8, _violin_boss_phase1_8bar())
    p_vn_eye = mk_phr("kt_p_vn_eye", "Viulu Tornin Sydän", 12, _violin_eye_of_storm_12bar())
    p_vn_sun = mk_phr("kt_p_vn_sun", "Viulu D-Duuri Aamu", 12, _violin_sunrise_12bar())
    p_chant = mk_phr("kt_p_chant", "Tornikuoro Julistus", 8, _choir_climax_chant_8bar(), lyrics=CLIMAX_CHANT_LYRICS)

    # ── 4. Track Arrangement (84 Bars of 6/8 = 252 Beats + Tempo Map!) ───────
    lanes = [
        {"lane_id": "tornikuoro", "label": "Tornikuoro (SVS 4v)", "default_channel": "tornikuoro", "default_voice_id": v_tornikuoro},
        {"lane_id": "bell", "label": "Pronssikello (Torni)", "default_channel": "bell", "default_voice_id": v_bell},
        {"lane_id": "choir_pad", "label": "Katedraalikuoro", "default_channel": "choir_pad", "default_voice_id": v_choir_pad},
        {"lane_id": "moog", "label": "Minimoog Boss Lead", "default_channel": "moog", "default_voice_id": v_moog},
        {"lane_id": "violin", "label": "Sooloviulu (MPE)", "default_channel": "violin", "default_voice_id": v_violin},
        {"lane_id": "tuba", "label": "Konserttituuba (4/4)", "default_channel": "tuba", "default_voice_id": v_tuba},
        {"lane_id": "kello", "label": "Kellonviisari", "default_channel": "kello", "default_voice_id": v_kello},
        {"lane_id": "kit", "label": "Konepaja-Kit (6/8)", "default_channel": "kit", "default_voice_id": v_kit},
        {"lane_id": "taiko", "label": "Hemiola-Taiko (4/4)", "default_channel": "taiko", "default_voice_id": v_taiko},
        {"lane_id": "anvil", "label": "Alasin (Torni)", "default_channel": "anvil", "default_voice_id": v_anvil},
        {"lane_id": "cymbals", "label": "Peltilautaset (B20)", "default_channel": "cymbals", "default_voice_id": v_cym},
        {"lane_id": "reese", "label": "Cyber-Reese (4/4)", "default_channel": "reese", "default_voice_id": v_reese},
        {"lane_id": "djent", "label": "Djent-Kitara (4/4)", "default_channel": "djent", "default_voice_id": v_djent},
        {"lane_id": "spiccato", "label": "Spiccato-Jouset (6/8)", "default_channel": "spiccato", "default_voice_id": v_spicc},
        {"lane_id": "war_brass", "label": "Sotatorvi · Braaam", "default_channel": "war_brass", "default_voice_id": v_brass},
    ]
    markers = [
        {"beat": 0, "label": "01 · Kellotornin Huippu (124)", "color": "#38BDF8"},
        {"beat": 24, "label": "02 · Kaksi Aikaa Herää (6/8 vs 4/4)", "color": "#F59E0B"},
        {"beat": 60, "label": "03 · Hemiola-Törmäys (Boss I)", "color": "#EF4444"},
        {"beat": 108, "label": "04 · Tornin Sydän (116 Suvanto)", "color": "#06B6D4"},
        {"beat": 144, "label": "05 · Viimeinen Taistelu (Boss II)", "color": "#E11D48"},
        {"beat": 168, "label": "Tornikuoro: Viimeinen Sekunti!", "color": "#A855F7"},
        {"beat": 192, "label": "06 · Keskiyö Lyö (12 Lyöntiä, 120 BPM)", "color": "#FBBF24"},
        {"beat": 216, "label": "Ehjä Sekunti (D-Duuri Aamu)", "color": "#10B981"},
    ]
    main_tr = g.create_node(
        "track",
        {"name": "Keskiyön torni", "length_bars": 84, "time_sig": "6/8", "markers": markers, "lanes": lanes, "clips": []},
        node_id="track_song",
        name="Keskiyön torni",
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
            "start_beat": str(int(beat) if float(beat).is_integer() else round(beat, 4)),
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

    # ── 5. Master Tempo Map: 124 -> 132 -> 136 -> 116 -> 142 -> EXACT 120 BPM Midnight (1.000 s/chime!) ──
    add_auto(
        "kello", "master", "bpm", 0.0, 252.0,
        [
            (0.0, 124.0),    # Overture
            (23.5, 124.0),
            (24.0, 132.0),   # 6/8 vs 4/4 Hemiola Battle begins!
            (60.0, 136.0),   # Boss Phase I
            (107.5, 136.0),
            (108.0, 116.0),  # Eye of the Storm (MPE Violin)
            (143.5, 120.0),
            (144.0, 138.0),  # Final Boss Phase II!
            (191.5, 142.0),  # Summit!
            (192.0, 120.0),  # EXACT 120 BPM = 1.000 second per Midnight Chime!
            (252.0, 112.0),  # Peaceful sunrise ritardando
        ],
        "BPM · Keskiyön Torni",
    )

    def ren(pid: str, vid: str, seed: int = 42) -> str:
        ex = app.runner.render_realization(g, pid, vid, seed=seed, label=g.get(pid).name)
        print(f"  [RENDER] {g.get(pid).name:30s} -> {ex.node.id} (dur={ex.node.payload.get('duration_sec')}s)")
        return ex.node.id

    if not render:
        app._save()
        return None

    print("=== Phase 1a: Render 6/8 vs 4/4 Hemiola WASM Orchestra ===")
    r_kit = ren(p_kit, v_kit, 101)
    r_taiko = ren(p_taiko, v_taiko, 102)
    r_bell_in = ren(p_bell_in, v_bell, 103)
    r_bell_b = ren(p_bell_b, v_bell, 104)
    r_bell_12 = ren(p_bell_12, v_bell, 105)
    r_kello_6 = ren(p_kello_6, v_kello, 106)
    r_kello_4 = ren(p_kello_4, v_kello, 107)
    r_reese = ren(p_reese, v_reese, 108)
    r_tuba = ren(p_tuba, v_tuba, 109)
    r_tuba_in = ren(p_tuba_in, v_tuba, 110)
    r_tuba_sun = ren(p_tuba_sun, v_tuba, 111)
    r_djent = ren(p_djent, v_djent, 112)
    r_spicc = ren(p_spicc, v_spicc, 113)
    r_spicc_hi = ren(p_spicc_hi, v_spicc, 114)
    r_brass = ren(p_brass, v_brass, 115)
    r_brass_in = ren(p_brass_in, v_brass, 116)
    r_brass_mid = ren(p_brass_mid, v_brass, 117)
    r_choir_in = ren(p_choir_in, v_choir_pad, 118)
    r_choir_b = ren(p_choir_b, v_choir_pad, 119)
    r_choir_sun = ren(p_choir_sun, v_choir_pad, 120)
    r_moog = ren(p_moog, v_moog, 121)
    r_moog_hi = ren(p_moog_hi, v_moog, 122)
    r_cym = ren(p_cym, v_cym, 123)
    r_anvil_b = ren(p_anvil_b, v_anvil, 124)
    r_anvil_m = ren(p_anvil_m, v_anvil, 125)

    print("=== Phase 1b: Render Neural MPE Solo Violin & Climax 4v Choir (Sequential Single-XPU) ===")
    r_vn_b1 = ren(p_vn_b1, v_violin, 201)
    r_vn_eye = ren(p_vn_eye, v_violin, 202)
    r_vn_sun = ren(p_vn_sun, v_violin, 203)
    r_chant = ren(p_chant, v_tornikuoro, 301)

    # ── 01 · Kellotornin Huippu (B01–B08, b=0..24): Stormy Overture
    add_clip("s1_bell", r_bell_in, "bell", 0.0, gain_db=0.5)
    add_clip("s1_choir", r_choir_in, "choir_pad", 0.0, gain_db=0.0, fade_in=0.6)
    add_clip("s1_tuba", r_tuba_in, "tuba", 0.0, gain_db=-0.5)
    add_clip("s1_anvil", r_anvil_b, "anvil", 0.0, gain_db=-0.5)
    add_clip("s1_brass", r_brass_in, "war_brass", 0.0, gain_db=-1.0)
    add_clip("s1_kello", r_kello_6, "kello", 12.0, gain_db=-1.5)

    # ── 02 · Kaksi Aikaa Herää (B09–B20, b=24..60): 6/8 Kit vs 4/4 Taiko/Reese/Tuba Hemiola -> Minimoog @b36!
    for idx, b in enumerate((24.0, 36.0, 48.0)):
        add_clip(f"s2_kit_{idx}", r_kit, "kit", b, gain_db=0.0)
        add_clip(f"s2_taiko_{idx}", r_taiko, "taiko", b, gain_db=0.0)
        add_clip(f"s2_reese_{idx}", r_reese, "reese", b, gain_db=-0.5)
        add_clip(f"s2_tuba_{idx}", r_tuba, "tuba", b, gain_db=-0.5)
        add_clip(f"s2_spicc_{idx}", r_spicc, "spiccato", b, gain_db=-0.8)
        if idx >= 1:
            add_clip(f"s2_cym_{idx}", r_cym, "cymbals", b, gain_db=-0.5)
            add_clip(f"s2_bell_{idx}", r_bell_b, "bell", b, gain_db=-1.5)
    add_clip("s2_moog", r_moog, "moog", 36.0, gain_db=0.6)

    # ── 03 · Hemiola-Törmäys (B21–B36, b=60..108): Full Boss Phase I!
    for idx, b in enumerate((60.0, 72.0, 84.0, 96.0)):
        add_clip(f"s3_kit_{idx}", r_kit, "kit", b, gain_db=0.3)
        add_clip(f"s3_taiko_{idx}", r_taiko, "taiko", b, gain_db=0.2)
        add_clip(f"s3_cym_{idx}", r_cym, "cymbals", b, gain_db=0.0)
        add_clip(f"s3_reese_{idx}", r_reese, "reese", b, gain_db=0.0)
        add_clip(f"s3_tuba_{idx}", r_tuba, "tuba", b, gain_db=-0.5)
        add_clip(f"s3_djent_{idx}", r_djent, "djent", b, gain_db=-0.5)
        add_clip(f"s3_spicc_{idx}", r_spicc if idx < 2 else r_spicc_hi, "spiccato", b, gain_db=-0.5)
        add_clip(f"s3_brass_{idx}", r_brass, "war_brass", b, gain_db=-0.8)
        add_clip(f"s3_choir_{idx}", r_choir_b, "choir_pad", b, gain_db=-0.5)
        if idx in (0, 2):
            add_clip(f"s3_anvil_{idx}", r_anvil_b, "anvil", b, gain_db=0.0)
            add_clip(f"s3_bell_{idx}", r_bell_b, "bell", b, gain_db=-1.0)
    # Minimoog High leads B21–B28 (`60..84`), then MPE Solo Violin takes Boss Phase I B29–B36 (`84..108`)!
    add_clip("s3_moog_hi", r_moog_hi, "moog", 60.0, gain_db=0.6)
    add_clip("s3_vn_b1", r_vn_b1, "violin", 84.0, gain_db=1.0)

    # ── 04 · Tornin Sydän (B37–B48, b=108..144): Subtractive B-Section (116 BPM Eye of the Storm!)
    add_clip("s4_anvil", r_anvil_m, "anvil", 108.0, gain_db=0.2)
    add_clip("s4_bell", r_bell_in, "bell", 108.0, gain_db=-0.5)
    add_clip("s4_choir", r_choir_in, "choir_pad", 108.0, gain_db=-0.5, fade_in=0.4)
    add_clip("s4_tuba", r_tuba_in, "tuba", 108.0, gain_db=-1.0)
    add_clip("s4_kello_0", r_kello_6, "kello", 108.0, gain_db=-2.0)
    add_clip("s4_kello_1", r_kello_6, "kello", 120.0, gain_db=-2.0)
    add_clip("s4_kello_2", r_kello_6, "kello", 132.0, gain_db=-1.5)
    add_clip("s4_vn_eye", r_vn_eye, "violin", 108.0, gain_db=1.2)
    add_clip("s4_taiko_2", r_taiko, "taiko", 132.0, gain_db=-1.5, fade_in=0.5)
    add_clip("s4_brass_2", r_brass, "war_brass", 132.0, gain_db=-1.5)

    # ── 05 · Viimeinen Taistelu (B49–B64, b=144..192): Final Boss Assault + 4v Choral Spotlight @b168!
    for idx, b in enumerate((144.0, 156.0, 168.0, 180.0)):
        in_choir = idx >= 2
        tail_fo = 0.25 if idx == 3 else 0.0
        add_clip(f"s5_kit_{idx}", r_kit, "kit", b, gain_db=0.4 if not in_choir else -4.2, fade_out=tail_fo)
        add_clip(f"s5_taiko_{idx}", r_taiko, "taiko", b, gain_db=0.3 if not in_choir else -2.8, fade_out=tail_fo)
        add_clip(f"s5_cym_{idx}", r_cym, "cymbals", b, gain_db=0.0 if not in_choir else -5.5, fade_out=0.35 if idx == 3 else 0.0)
        add_clip(f"s5_reese_{idx}", r_reese, "reese", b, gain_db=0.2 if not in_choir else -5.2, fade_out=tail_fo)
        add_clip(f"s5_tuba_{idx}", r_tuba, "tuba", b, gain_db=0.0 if not in_choir else -3.8, fade_out=tail_fo)
        if not in_choir:
            add_clip(f"s5_djent_{idx}", r_djent, "djent", b, gain_db=-0.2)
            add_clip(f"s5_choir_{idx}", r_choir_b, "choir_pad", b, gain_db=-0.2)
        add_clip(f"s5_spicc_{idx}", r_spicc_hi, "spiccato", b, gain_db=-0.4 if not in_choir else -6.8, fade_out=tail_fo)
        add_clip(f"s5_brass_{idx}", r_brass, "war_brass", b, gain_db=-0.2 if not in_choir else -6.0, fade_out=0.30 if idx == 3 else 0.0)
        add_clip(f"s5_bell_{idx}", r_bell_b, "bell", b, gain_db=-0.6 if not in_choir else -3.5)
        if idx in (0, 2):
            add_clip(f"s5_anvil_{idx}", r_anvil_b, "anvil", b, gain_db=0.2 if not in_choir else -3.2)
    # B49–B56 (`144..168`): Minimoog + MPE Violin soaring together!
    add_clip("s5_moog", r_moog_hi, "moog", 144.0, gain_db=0.6)
    add_clip("s5_vn", r_vn_b1, "violin", 144.0, gain_db=1.2)
    # B57–B64 (`168..192`): ONE monumental 4v Finnish SVS v3 Choral Proclamation commanding the cathedral stage!
    add_clip("s5_chant", r_chant, "tornikuoro", 168.0, gain_db=3.2)

    # ── 06 · Keskiyö Lyö — Ehjä Sekunti (B65–B84, b=192..252 @ 120 BPM): 12 Midnight Chimes + Healed 4/4 + D Major Sunrise!
    add_clip("s6_anvil", r_anvil_m, "anvil", 192.0, gain_db=-3.0, fade_out=1.8)
    add_clip("s6_brass_mid", r_brass_mid, "war_brass", 192.0, gain_db=-5.5, fade_out=1.8)
    add_clip("s6_bell_12", r_bell_12, "bell", 192.0, gain_db=2.6)
    # Healed steady 4/4 Clock + Radiant D Major Picardy Sunrise (`b=216..252`, starting on the 12th chime!)
    add_clip("s6_kello_4", r_kello_4, "kello", 216.0, gain_db=-0.5, fade_out=2.5)
    add_clip("s6_choir_sun", r_choir_sun, "choir_pad", 216.0, gain_db=0.6, fade_in=0.6, fade_out=3.2)
    add_clip("s6_tuba_sun", r_tuba_sun, "tuba", 216.0, gain_db=-1.0, fade_in=0.5, fade_out=2.8)
    add_clip("s6_vn_sun", r_vn_sun, "violin", 216.0, gain_db=0.4, fade_in=0.4, fade_out=3.0)

    app._save()
    out_wav: Path | None = None
    if bounce:
        print("\n=== Phase 2: Bounce Grand Finale 6/8 Hemiola -> D Major Master Mix ===")
        ex = app.runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = project_dir / "keskiyon_torni_master.wav"
        shutil.copy2(ex.audio_path, out_wav)
        app._save()
        print(f"✓ Master bounced: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB, dur={ex.node.payload.get('duration_sec')}s)")
    return out_wav


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate Track 10 · Keskiyön torni (6/8 Hemiola Boss Finale).")
    ap.add_argument("project_dir", nargs="?", default=str(Path.home() / "super-studio-projects" / "keskiyon_torni"))
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--no-bounce", action="store_true")
    args = ap.parse_args()
    build_keskiyon_torni(Path(args.project_dir), render=not args.no_render, bounce=not args.no_bounce)


if __name__ == "__main__":
    main()
