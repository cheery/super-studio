#!/usr/bin/env python3
"""Generate *"Viisarien terät"* (`~/super-studio-projects/viisarien_terat`) — Track 08 of *Murtunut sekunti*!

68 bars of razor-tight `7/8` (`2+2+3`, `3.5` beats/bar = `238` beats @ `144 BPM` ≈ `1:44`, **E minor / E harmonic minor**).
Scene: *"Kaksintaistelu vastustajan kanssa kapealla sillalla — miekkojen ja kellonviisarien kalske."*

Built directly on `~/super-studio-projects/toimintarytmit`'s verbatim `08 · 7/8` duel seeds
(`phrase_08_duel_steel`, `phrase_08_duel_cym`, `phrase_08_duel_shaker`, and `7/8 (2+2+3)` Kit):
  - **Two-Blade Stereo Duel**:
      * **Soolo-Erhu (`gestate_erhu_v1`, pan -0.24)**: agile slicing protagonist blade with *huayin* slides
      * **Sooloviulu (`stem_synth_v2` MPE Violin, pan +0.24)**: relentless aristocratic rival blade
  - **Forged Steel & Clockhands**:
      * **Teräs-Kaksintaistelu (`gestate_sword_steel_v1`, clash=0.90)**: verbatim `7/8` parries + Climax flurries
      * **Miekan Veto (`gestate_sword_steel_v1`, scrape=0.98)**: icy *"Shing!"* unsheathing & sheathing draws
      * **Kellonviisari (`gestate_marimba_v1` + delay)**: crisp `7/8 (2+2+3)` ticking clockhands
      * **Alasin (`gestate_monolith_bell_v1`)**, **Peltilautaset (`gestate_cymbal_plate_v1`)**, **Kulkus-Shaker (`gestate_shaker_bells_v1`)**
  - **100% `2+2+3`-Locked Action Band**:
      * **Konepaja-Kit (`gestate_drums_v1`)**, **Sotatimpani & Taiko (`gestate_membrane_v1`)**,
        **Cyber-Reese Basso**, **Djent-Kitara**, **Spiccato-Jouset**, **Sotatorvi · Braaam**
  - **Finnish SVS v3 Duel Vocals (with sidechain ducking for crystal clarity!)**:
      * **Kuriiri (`fi_alto_pop.flac`, SVS v3)** — agile lead + whisper->intense Breakdown curves
      * **Kaksintaistelu-Kuoro (`fi_baritone_pop.flac`, SVS v3 3-singer dark chorus)**

Structure (68 bars of `7/8`, `3.5` beats/bar):
  B01–B04 (b=  0.. 14)  01 · Sumuinen Silta        — Sword Draw ("Shing!") + 7/8 Clockhand + Shaker + Alasin
  B05–B12 (b= 14.. 42)  02 · Ensimmäinen Iskenvaihto — Steel Clashes + Cymbals + Kit + Reese + Spiccato -> Erhu Theme @B09
  B13–B20 (b= 42.. 70)  03 · Kapea Silta           — Subtractive Verse I (Kuriiri SVS v3 locked to 2+2+3; Djent @B17)
  B21–B28 (b= 70.. 98)  04 · Terät Ristiin         — Full 7/8 Chorus I (Kuriiri + 3v Kuoro + Full Band + Steel!)
  B29–B36 (b= 98..126)  05 · Erhu vs. Viulu        — Instrumental Call-and-Response Sword Duel (Left Erhu vs Right Violin!)
  B37–B44 (b=126..154)  06 · Silta Huojuu          — B-Section Breakdown (Whisper->Intense SVS v3 + Clock + Taiko -> Shing!)
  B45–B60 (b=154..210)  07 · Viimeinen Kaksintaistelu — Climax Chorus II + Erhu & Violin Harmony Duel Peak!
  B61–B68 (b=210..238)  08 · Terä Tuppeen          — Final Iron Strike -> Sheathing Draw -> Slowing Clock & Erhu Breath

Usage:
  python3 tools/songs/generate_viisarien_terat.py ~/super-studio-projects/viisarien_terat --render --bounce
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

BPM = 144
KEY = "E minor"
BPB = 3.5  # 7/8 = 3.5 quarter-note beats per bar (2+2+3 eighths -> 0.0, 1.0, 2.0, 3.0)
SEED_PROJECT = Path.home() / "super-studio-projects" / "toimintarytmit" / "studio.json"
LEAD_SINGER = REPO_ROOT / "models" / "voices" / "fi_alto_pop.flac"
CHOIR_SINGER = REPO_ROOT / "models" / "voices" / "fi_baritone_pop.flac"


def _nt(sb: float, dur: float, pitch: int, vel: int = 100, **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    d.update(extra)
    return d


def _load_seed_08() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Load verbatim `08 · 7/8` steel, cymbals, shaker, and `01 · 7/8` kit seeds from `toimintarytmit`."""
    raw = json.loads(SEED_PROJECT.read_text(encoding="utf-8"))
    by_id = {n["id"]: n for n in raw.get("nodes", [])}

    def _grab(pid: str) -> list[dict[str, Any]]:
        return [
            _nt(float(x["start_beat"]), float(x["dur_beats"]), int(x["pitch"]), int(x.get("velocity", 100)))
            for x in by_id[pid]["payload"]["notes"]
        ]

    return (
        _grab("phrase_08_duel_steel"),
        _grab("phrase_08_duel_cym"),
        _grab("phrase_08_duel_shaker"),
        _grab("phrase_01_7_8"),
    )


def _verify_vocal(name: str, notes: list[dict[str, Any]], lyrics: str) -> None:
    syls = syllabify_text(lyrics)
    assert len(syls) == len(notes), f"[{name}] syllable mismatch: {len(syls)} vs {len(notes)}"
    rep = align_lyrics_to_notes(lyrics, notes)
    assert rep.status == "exact" and not rep.overflow_syllables, f"[{name}] alignment: {rep}"


# ── Finnish Lyrics (100% 1:1 Aligned & Locked to 7/8 `2+2+3`) ────────────────

VERSE_LYRICS = (
    "Kapea silta pimeän yllä\n"
    "terät ja viisarit lyövät yhteen\n"
    "kumpikaan meistä ei väisty täältä\n"
    "vain yksi sekunti ratkaisee"
)

CHORUS_LYRICS = (
    "Viisarien terät lyövät kipinää\n"
    "aika ei anna armoa\n"
    "kapealla sillalla rauta laulaa\n"
    "viimeinen isku ratkaisee"
)

BREAKDOWN_LYRICS = (
    "Yksi harha-askel syvyyteen\n"
    "viisari kaartuu ylle\n"
    "hiljaisuus ennen iskua\n"
    "hänellä on laserveitsi"
)


# ── 7/8 (`2+2+3`) Percussion, Steel & Clockhand Phrases ──────────────────────

def _sword_draw_intro_4bar() -> list[dict[str, Any]]:
    """Two rival blades unsheathing on the misty bridge (`b=0.0` left, `b=7.0` right)."""
    return [
        _nt(0.0, 2.8, 64, 114),
        _nt(7.0, 2.8, 71, 110),
    ]


def _sword_draw_single_2bar(pitch: int = 64, vel: int = 116) -> list[dict[str, Any]]:
    return [_nt(0.0, 3.0, pitch, vel)]


def _steel_flurry_4bar() -> list[dict[str, Any]]:
    """Escalated climax sword-parry flurry locked strictly to `7/8 (2+2+3)`!"""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * BPB
        notes.append(_nt(b + 0.0, 0.45, 67, 118))
        notes.append(_nt(b + 1.0, 0.40, 72, 110))
        notes.append(_nt(b + 1.5, 0.40, 64, 112))
        notes.append(_nt(b + 2.0, 0.45, 67, 116))
        notes.append(_nt(b + 2.5, 0.35, 72, 114))
        notes.append(_nt(b + 3.0, 0.45, 64 if bar < 3 else 76, 124))
    return notes


def _steel_final_strike_4bar() -> list[dict[str, Any]]:
    return [_nt(0.0, 1.5, 64, 126), _nt(0.5, 1.5, 72, 120)]


def _kello_7_8_4bar() -> list[dict[str, Any]]:
    """Crisp `7/8 (2+2+3)` clockhand pulse in E minor (`E5/B5/F#5/G5/D#5`)."""
    notes: list[dict[str, Any]] = []
    bars_p = [
        [76, 71, 79, 71, 78, 76, 71],  # Em
        [72, 71, 79, 72, 76, 72, 71],  # C
        [74, 69, 78, 74, 76, 74, 69],  # D / Am7
        [75, 71, 78, 75, 79, 78, 75],  # B7 (harmonic minor D#5!)
    ]
    for bar, ps in enumerate(bars_p):
        b = bar * BPB
        for i, p in enumerate(ps):
            vel = 104 if i in (0, 2, 4) else 72
            notes.append(_nt(b + i * 0.5, 0.22, p, vel))
    return notes


def _kello_outro_8bar() -> list[dict[str, Any]]:
    """8-bar slowing clockhand fading into bridge wind (`Em`)."""
    notes: list[dict[str, Any]] = []
    # Bars 0-3: crisp 2+2+3 fading
    for bar in range(4):
        b = bar * BPB
        v_base = 88 - bar * 12
        for i, p in [(0, 76), (2, 79), (4, 78), (6, 71)]:
            notes.append(_nt(b + i * 0.5, 0.24, p, max(44, v_base - (0 if i == 0 else 10))))
    # Bars 4-7: sparse lone ticks on barlines
    for bar, p, v in [(4, 76, 62), (5, 71, 54), (6, 76, 48), (7, 76, 40)]:
        notes.append(_nt(bar * BPB, 0.35, p, v))
    return notes


def _taiko_7_8_4bar() -> list[dict[str, Any]]:
    """Deep `7/8 (2+2+3)` war-bridge Taiko pulse (`0.0, 1.0, 2.0, 3.0`)."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * BPB
        notes.append(_nt(b + 0.0, 0.45, 36, 122))
        notes.append(_nt(b + 1.0, 0.40, 41, 108))
        notes.append(_nt(b + 2.0, 0.45, 36, 118))
        notes.append(_nt(b + 2.5, 0.35, 43, 104))
        notes.append(_nt(b + 3.0, 0.45, 45 if bar < 3 else 48, 120))
    return notes


def _taiko_soft_4bar() -> list[dict[str, Any]]:
    """Spacious soft Taiko heartbeat (`0.0, 2.0`) for the Breakdown."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * BPB
        notes.append(_nt(b + 0.0, 0.50, 36, 86))
        notes.append(_nt(b + 2.0, 0.50, 41, 74))
    return notes


def _anvil_round_4bar() -> list[dict[str, Any]]:
    """Resonant iron bridge-bell `E1/E2` strike on Bar 0 & Bar 2 (`B1`)."""
    return [
        _nt(0.0, 3.2, 28, 118), _nt(0.0, 3.0, 40, 98),
        _nt(2 * BPB, 3.2, 35, 112),
    ]


def _anvil_single_4bar() -> list[dict[str, Any]]:
    return [_nt(0.0, 6.0, 28, 124), _nt(0.0, 5.5, 40, 104)]


# ── E Minor / Harmonic Minor (`Em | C | Am/D | B7`) Bass, Djent, Strings, Brass

def _reese_7_8_4bar() -> list[dict[str, Any]]:
    """4-bar `7/8 (2+2+3)` subterranean Cyber-Reese bass (`E1 | C1 | A1/D1 | B1`)."""
    roots = [28, 24, 33, 35]  # E1, C1, A1, B1
    notes: list[dict[str, Any]] = []
    for bar, r in enumerate(roots):
        b = bar * BPB
        notes.append(_nt(b + 0.0, 0.90, r, 118))
        notes.append(_nt(b + 1.0, 0.90, r, 110))
        notes.append(_nt(b + 2.0, 0.90, r, 116))
        notes.append(_nt(b + 3.0, 0.45, (31 if bar == 0 else (26 if bar == 1 else (30 if bar == 2 else 35))), 114))
    return notes


def _djent_7_8_4bar() -> list[dict[str, Any]]:
    """4-bar razor-tight `7/8 (2+2+3)` palm-muted Djent power-chugs (`Em | C | Am | B5`)."""
    roots = [28, 24, 33, 35]
    notes: list[dict[str, Any]] = []
    for bar, r in enumerate(roots):
        b = bar * BPB
        hits = [
            (0.0, 0.35, r, 122), (0.5, 0.25, r, 100),
            (1.0, 0.35, r, 116), (1.5, 0.25, r, 102),
            (2.0, 0.35, r, 120), (2.5, 0.30, r, 110), (3.0, 0.40, (31 if bar == 0 else (26 if bar == 1 else (30 if bar == 2 else 35))), 122),
        ]
        for off, dur, p, v in hits:
            notes.append(_nt(b + off, dur, p, v))
            notes.append(_nt(b + off, dur, p + 7, max(82, v - 10)))
    return notes


def _spiccato_7_8_4bar(*, octave_shift: int = 0) -> list[dict[str, Any]]:
    """4-bar fierce `7/8 (2+2+3)` fencing Spiccato Strings ostinato (`Em | C | Am | B7`)."""
    sh = int(octave_shift)
    bars_p = [
        [64, 67, 71, 67, 64, 71, 72],  # Em
        [60, 64, 67, 64, 60, 67, 71],  # Cmaj7
        [57, 60, 64, 60, 62, 66, 69],  # Am -> D
        [59, 63, 66, 63, 71, 69, 66],  # B7 (harmonic minor D#!)
    ]
    notes: list[dict[str, Any]] = []
    for bar, ps in enumerate(bars_p):
        b = bar * BPB
        for i, p in enumerate(ps):
            vel = 112 if i in (0, 2, 4) else 84
            notes.append(_nt(b + i * 0.5, 0.28, p + sh, vel))
    return notes


def _brass_7_8_4bar() -> list[dict[str, Any]]:
    """4-bar War Brass `E1 | C1 | A1 | B1` Braaam hits on strong downbeats."""
    return [
        _nt(0.0, 2.2, 28, 120), _nt(0.0, 2.2, 40, 100),
        _nt(BPB, 2.2, 24, 114),
        _nt(2 * BPB, 2.2, 33, 116),
        _nt(3 * BPB, 3.0, 35, 124), _nt(3 * BPB, 3.0, 23, 112),
    ]


def _brass_swell_1bar() -> list[dict[str, Any]]:
    return [_nt(0.5, 2.9, 23, 118), _nt(0.5, 2.9, 35, 104)]


def _brass_outro_4bar() -> list[dict[str, Any]]:
    return [_nt(0.0, 8.5, 28, 114), _nt(0.0, 8.5, 40, 92)]


# ── Two-Blade Duel Melodies: Erhu (Left) vs. MPE Solo Violin (Right)! ────────

def _erhu_theme_4bar() -> list[dict[str, Any]]:
    """Iconic 4-bar `7/8` E minor Erhu theme with expressive *huayin* slides (`0.5–1.0b`!)."""
    return [
        # Bar 0 (Em): E4 -> G4 -> B4 -> C5
        _nt(0.0, 1.0, 64, 104, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}]),
        _nt(1.0, 1.0, 67, 108),
        _nt(2.0, 1.0, 71, 114, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}]),
        _nt(3.0, 0.5, 72, 110),
        # Bar 1 (C): B4 -> G4 -> E4 -> G4
        _nt(3.5, 1.0, 71, 112, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}]),
        _nt(4.5, 1.0, 67, 106),
        _nt(5.5, 1.0, 64, 104),
        _nt(6.5, 0.5, 67, 108),
        # Bar 2 (Am/D): A4 -> C5 -> B4 -> A4 -> F#4
        _nt(7.0, 1.0, 69, 114, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}]),
        _nt(8.0, 1.0, 72, 118),
        _nt(9.0, 0.5, 71, 112),
        _nt(9.5, 0.5, 69, 108),
        _nt(10.0, 0.5, 66, 110),
        # Bar 3 (B7): G4 -> F#4 -> D#4 -> E4!
        _nt(10.5, 1.0, 67, 112),
        _nt(11.5, 1.0, 66, 116, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}]),
        _nt(12.5, 1.0, 63, 120),
        _nt(13.5, 0.5, 64, 114),
    ]


def _erhu_duel_part_8bar() -> list[dict[str, Any]]:
    """8-bar `7/8` Erhu half of Section 05 (`Erhu vs. Viulu`): B0–1 lunge, B2–3 rests for Violin, B4 lunge, B5 rest, B6–7 harmony peak!"""
    return [
        # Bars 0–1 (0..7.0): Fierce Erhu opening lunge!
        _nt(0.0, 1.0, 64, 114, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}]),
        _nt(1.0, 0.5, 67, 110),
        _nt(1.5, 0.5, 71, 116),
        _nt(2.0, 1.0, 72, 120, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}]),
        _nt(3.0, 0.5, 71, 114),
        _nt(3.5, 1.0, 69, 116),
        _nt(4.5, 1.0, 67, 112),
        _nt(5.5, 1.5, 66, 118, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}]),
        # Bars 2–3 (7.0..14.0): silent — rival Violin answers!
        # Bar 4 (14.0..17.5): Rapid 1-bar lunge!
        _nt(14.0, 0.5, 64, 118),
        _nt(14.5, 0.5, 67, 114),
        _nt(15.0, 0.5, 71, 120),
        _nt(15.5, 0.5, 72, 122),
        _nt(16.0, 1.0, 76, 124, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}]),
        _nt(17.0, 0.5, 74, 116),
        # Bar 5 (17.5..21.0): silent — rival Violin parries!
        # Bars 6–7 (21.0..28.0): BOTH blades lock in fiery lower-third harmony climbing to B5!
        _nt(21.0, 1.0, 72, 120, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}]),
        _nt(22.0, 1.0, 74, 122),
        _nt(23.0, 1.5, 76, 124),
        _nt(24.5, 1.0, 75, 124, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}]),
        _nt(25.5, 1.0, 78, 126),
        _nt(26.5, 1.5, 76, 126),
    ]


def _violin_duel_part_8bar() -> list[dict[str, Any]]:
    """8-bar `7/8` MPE Solo Violin rival half of Section 05 (`Erhu vs. Viulu`): B2–3 riposte, B5 riposte, B6–7 upper harmony peak!"""
    return [
        # Bars 0–1 (0..7.0): silent — Erhu lunges!
        # Bars 2–3 (7.0..14.0): Rival Violin aristocratic riposte (`B4 -> D#5 -> E5 -> G5 -> F#5 -> D#5 -> E5`)!
        _nt(7.0, 1.0, 71, 114, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 42, "rate_hz": 5.8}]),
        _nt(8.0, 0.5, 75, 116),
        _nt(8.5, 0.5, 76, 120),
        _nt(9.0, 1.0, 79, 122, shells=[{"type": "vibrato", "depth_cents": 46, "rate_hz": 5.9}]),
        _nt(10.0, 0.5, 78, 116),
        _nt(10.5, 1.0, 76, 118, shells=[{"type": "vibrato", "depth_cents": 44, "rate_hz": 5.8}]),
        _nt(11.5, 1.0, 75, 120, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 48, "rate_hz": 6.0}]),
        _nt(12.5, 1.4, 76, 118, shells=[{"type": "vibrato", "depth_cents": 44, "rate_hz": 5.7}]),
        # Bar 4 (14.0..17.5): silent — Erhu lunges!
        # Bar 5 (17.5..21.0): Razor 1-bar Violin counter-slash!
        _nt(17.5, 0.5, 76, 120),
        _nt(18.0, 0.5, 78, 122),
        _nt(18.5, 0.5, 79, 124),
        _nt(19.0, 0.5, 81, 124),
        _nt(19.5, 1.4, 79, 124, shells=[{"type": "vibrato", "depth_cents": 50, "rate_hz": 6.0}]),
        # Bars 6–7 (21.0..28.0): Upper harmony peak over Erhu (`E5 -> F#5 -> G5 -> A5 -> B5 -> E6/B5`)!
        _nt(21.0, 1.0, 76, 122, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 46, "rate_hz": 5.9}]),
        _nt(22.0, 1.0, 78, 124, shells=[{"type": "vibrato", "depth_cents": 48, "rate_hz": 6.0}]),
        _nt(23.0, 1.5, 79, 126, shells=[{"type": "vibrato", "depth_cents": 52, "rate_hz": 6.0}]),
        _nt(24.5, 1.0, 81, 126, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 54, "rate_hz": 6.1}]),
        _nt(25.5, 1.0, 83, 126, shells=[{"type": "vibrato", "depth_cents": 56, "rate_hz": 6.2}]),
        _nt(26.5, 1.4, 79, 122, shells=[{"type": "vibrato", "depth_cents": 48, "rate_hz": 5.9}]),
    ]


def _erhu_breakdown_4bar() -> list[dict[str, Any]]:
    """4-bar aching Erhu sigh for the second half of the Breakdown (`b=140..154`)."""
    return [
        _nt(0.0, 3.3, 67, 88, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}]),
        _nt(3.5, 3.3, 66, 94, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}]),
        _nt(7.0, 3.3, 69, 102, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}]),
        _nt(10.5, 3.3, 71, 114, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}]),
    ]


def _violin_climax_peak_8bar() -> list[dict[str, Any]]:
    """8-bar soaring MPE Solo Violin melody for the Climax Peak (`b=182..210`, singing register `B4..B5`)."""
    return [
        # Bars 0–3 (Em | C | Am | B7)
        _nt(0.0, 2.0, 76, 118, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 46, "rate_hz": 5.8}]),
        _nt(2.0, 1.4, 79, 122, shells=[{"type": "vibrato", "depth_cents": 48, "rate_hz": 5.9}]),
        _nt(3.5, 2.0, 76, 118, shells=[{"type": "vibrato", "depth_cents": 46, "rate_hz": 5.8}]),
        _nt(5.5, 1.4, 72, 114),
        _nt(7.0, 2.0, 76, 120, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 48, "rate_hz": 5.9}]),
        _nt(9.0, 1.4, 78, 122),
        _nt(10.5, 2.0, 79, 124, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 52, "rate_hz": 6.0}]),
        _nt(12.5, 1.4, 78, 120),
        # Bars 4–7 (higher lift -> final B5 -> E5 resolve!)
        _nt(14.0, 2.0, 79, 124, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 50, "rate_hz": 6.0}]),
        _nt(16.0, 1.4, 83, 126, shells=[{"type": "vibrato", "depth_cents": 54, "rate_hz": 6.1}]),
        _nt(17.5, 2.0, 81, 124, shells=[{"type": "vibrato", "depth_cents": 52, "rate_hz": 6.0}]),
        _nt(19.5, 1.4, 79, 120),
        _nt(21.0, 2.0, 78, 124, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 52, "rate_hz": 6.0}]),
        _nt(23.0, 1.4, 81, 126),
        _nt(24.5, 1.5, 83, 126, shells=[{"type": "vibrato", "depth_cents": 56, "rate_hz": 6.1}]),
        _nt(26.0, 1.9, 76, 122, shells=[{"type": "slide", "in_st": 2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 48, "rate_hz": 5.8}]),
    ]


def _erhu_outro_4bar() -> list[dict[str, Any]]:
    """4-bar haunting solo Erhu farewell breath (`G4 -> F#4 -> E4`) on the empty bridge."""
    return [
        _nt(0.0, 3.2, 67, 86, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}]),
        _nt(3.5, 3.2, 66, 80, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}]),
        _nt(7.0, 6.5, 64, 72, shells=[{"type": "slide", "in_st": 2.0, "out_st": 0.0}]),
    ]


# ── Finnish SVS v3 Vocals (100% Locked to 7/8 `2+2+3`) ───────────────────────

def _vocal_verse_8bar() -> list[dict[str, Any]]:
    """39 syllables across 8 bars of `7/8` (`28.0` beats), agile alto (`E4..C5`) locked to `2+2+3`."""
    # Line 1 (Bars 0-1, 0..7.0, 10 syls): Ka-pe-a sil-ta | pi-me-än yl-lä
    l1 = [
        (0.0, 0.45, 64, 106), (0.5, 0.45, 64, 100), (1.0, 0.45, 67, 108), (1.5, 0.45, 71, 112), (2.0, 1.10, 67, 108),
        (3.5, 0.45, 67, 108), (4.0, 0.45, 66, 104), (4.5, 0.45, 64, 104), (5.0, 0.45, 67, 110), (5.5, 1.10, 64, 106),
    ]
    # Line 2 (Bars 2-3, 7.0..14.0, 10 syls): te-rät ja vii-sa-rit | lyö-vät yh-teen
    l2 = [
        (7.0, 0.45, 69, 110), (7.5, 0.45, 69, 106), (8.0, 0.45, 67, 106), (8.5, 0.45, 71, 112), (9.0, 0.45, 72, 114), (9.5, 0.70, 71, 110),
        (10.5, 0.45, 71, 114), (11.0, 0.45, 69, 110), (11.5, 0.45, 67, 112), (12.0, 1.30, 66, 114),
    ]
    # Line 3 (Bars 4-5, 14.0..21.0, 10 syls): kum-pi-kaan meis-tä ei | väis-ty tääl-tä
    l3 = [
        (14.0, 0.45, 64, 110), (14.5, 0.45, 67, 112), (15.0, 0.45, 71, 116), (15.5, 0.45, 72, 118), (16.0, 0.45, 71, 114), (16.5, 0.70, 67, 110),
        (17.5, 0.45, 69, 114), (18.0, 0.45, 67, 110), (18.5, 0.45, 66, 112), (19.0, 1.30, 64, 112),
    ]
    # Line 4 (Bars 6-7, 21.0..28.0, 9 syls): vain yk-si se-kun-ti | rat-kai-see
    l4 = [
        (21.0, 0.45, 69, 114), (21.5, 0.45, 71, 116), (22.0, 0.45, 72, 118), (22.5, 0.45, 71, 114), (23.0, 0.45, 69, 114), (23.5, 0.70, 66, 112),
        (24.5, 0.90, 67, 118), (25.5, 0.90, 66, 120), (26.5, 1.30, 63, 122),  # Harmonic minor D#4 tension into Chorus!
    ]
    notes = [_nt(sb, d, p, v) for sb, d, p, v in (l1 + l2 + l3 + l4)]
    _verify_vocal("VERSE", notes, VERSE_LYRICS)
    return notes


def _vocal_chorus_8bar(*, octave_shift: int = 0) -> list[dict[str, Any]]:
    """38 anthem syllables across 8 bars of `7/8` (`Em | C | Am | B7 | Em | C | D | B7`)."""
    sh = int(octave_shift)
    # Line 1 (Bars 0-1, 0..7.0, 11 syls): Vii-sa-ri-en te-rät | lyö-vät ki-pi-nää
    l1 = [
        (0.0, 0.45, 71, 118), (0.5, 0.45, 71, 114), (1.0, 0.45, 72, 120), (1.5, 0.45, 71, 116), (2.0, 0.45, 67, 114), (2.5, 0.80, 71, 118),
        (3.5, 0.45, 72, 120), (4.0, 0.45, 72, 116), (4.5, 0.45, 71, 118), (5.0, 0.45, 67, 114), (5.5, 1.30, 71, 122),
    ]
    # Line 2 (Bars 2-3, 7.0..14.0, 8 syls): ai-ka ei an-na | ar-mo-a
    l2 = [
        (7.0, 0.45, 69, 116), (7.5, 0.45, 69, 112), (8.0, 0.45, 71, 118), (8.5, 0.45, 72, 120), (9.0, 1.20, 69, 116),
        (10.5, 0.90, 71, 122), (11.5, 0.90, 69, 120), (12.5, 1.30, 66, 122),
    ]
    # Line 3 (Bars 4-5, 14.0..21.0, 11 syls): ka-pe-al-la sil-lal-la | rau-ta lau-laa
    l3 = [
        (14.0, 0.45, 71, 120), (14.5, 0.45, 71, 116), (15.0, 0.45, 72, 122), (15.5, 0.45, 74, 124), (16.0, 0.45, 72, 120), (16.5, 0.45, 71, 118), (17.0, 0.45, 67, 116),
        (17.5, 0.90, 72, 122), (18.5, 0.45, 71, 118), (19.0, 0.45, 69, 118), (19.5, 1.30, 67, 120),
    ]
    # Line 4 (Bars 6-7, 21.0..28.0, 8 syls): vii-mei-nen is-ku | rat-kai-see!
    l4 = [
        (21.0, 0.45, 69, 120), (21.5, 0.45, 71, 122), (22.0, 0.45, 74, 124), (22.5, 0.45, 72, 120), (23.0, 1.20, 71, 122),
        (24.5, 0.90, 69, 122), (25.5, 0.90, 66, 124), (26.5, 1.35, 64, 126),
    ]
    notes = [_nt(sb, d, p + sh, v) for sb, d, p, v in (l1 + l2 + l3 + l4)]
    _verify_vocal("CHORUS", notes, CHORUS_LYRICS)
    return notes


def _vocal_breakdown_8bar() -> list[dict[str, Any]]:
    """32 syllables across 8 bars of `7/8` morphing whisper -> dramatic reveal: 'hänellä on laserveitsi!' (`b=126..154`)."""
    # Line 1 (Bars 0-1, 0..7.0, 9 syls): Yk-si har-ha-as-kel | sy-vyy-teen
    l1 = [
        (0.0, 0.45, 64, 78), (0.5, 0.45, 64, 76), (1.0, 0.45, 67, 82), (1.5, 0.45, 66, 80), (2.0, 0.45, 64, 80), (2.5, 0.80, 62, 78),
        (3.5, 0.90, 64, 84), (4.5, 0.90, 66, 86), (5.5, 1.30, 64, 82),
    ]
    # Line 2 (Bars 2-3, 7.0..14.0, 7 syls): vii-sa-ri kaar-tuu | yl-le
    l2 = [
        (7.0, 0.45, 67, 88), (7.5, 0.45, 67, 86), (8.0, 0.45, 69, 92), (8.5, 0.90, 71, 96), (9.5, 0.90, 69, 92),
        (10.5, 0.90, 67, 92), (11.5, 1.80, 66, 90),
    ]
    # Line 3 (Bars 4-5, 14.0..21.0, 8 syls): hil-jai-suus en-nen | is-ku-a
    l3 = [
        (14.0, 0.45, 67, 98), (14.5, 0.45, 69, 102), (15.0, 0.90, 71, 106), (16.0, 0.45, 69, 102), (16.5, 0.80, 67, 100),
        (17.5, 0.90, 69, 108), (18.5, 0.90, 71, 112), (19.5, 1.30, 72, 116),
    ]
    # Line 4 (Bars 6-7, 21.0..28.0, 8 syls): hä-nel-lä on | la-ser-veit-si!
    l4 = [
        (21.0, 0.45, 71, 118), (21.5, 0.45, 72, 120), (22.0, 0.45, 71, 118), (22.5, 0.85, 69, 118),
        (24.5, 0.55, 71, 124), (25.1, 0.55, 72, 124), (25.7, 0.65, 74, 126), (26.4, 1.35, 76, 126),
    ]
    notes = [_nt(sb, d, p, v) for sb, d, p, v in (l1 + l2 + l3 + l4)]
    _verify_vocal("BREAKDOWN", notes, BREAKDOWN_LYRICS)
    return notes


# ── Project Builder ──────────────────────────────────────────────────────────

def build_viisarien_terat(project_dir: Path, *, render: bool = True, bounce: bool = True) -> Path | None:
    if project_dir.exists():
        shutil.rmtree(project_dir)
    project_dir.mkdir(parents=True, exist_ok=True)

    app = StudioApp(project_dir)
    bus = CommandBus(app)
    g = app.graph

    # Clear starter template nodes for a crisp bespoke graph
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

    def _mk_voice(nid: str, name: str, engine: str, model_ref: str, *, role: str = "instrument", knobs: dict[str, float] | None = None, extra_dp: dict[str, Any] | None = None) -> str:
        dp: dict[str, Any] = {}
        if knobs:
            dp["knobs"] = dict(knobs)
        if extra_dp:
            dp.update(extra_dp)
        cap = g.create_node("text", {"value": name, "language": "fi", "role": "caption"}, name="", label=f"{name} Caption")
        g.create_node(
            "voice",
            {"name": name, "role": role, "caption": name, "engine_id": engine, "model_ref": model_ref, "default_params": dp, "caption_node_id": cap.id},
            node_id=nid,
            name=name,
            label=name,
        )
        return nid

    # ── 1. Voices ────────────────────────────────────────────────────────────
    v_steel = _mk_voice("voice_steel", "Teräs-Kaksintaistelu", "wasm_synth", "gestate_sword_steel_v1", knobs={"clash": 0.90, "scrape": 0.52, "alloy": 0.56, "ring": 0.44, "hall": 0.22})
    v_draw = _mk_voice("voice_draw", "Miekan Veto (Shing)", "wasm_synth", "gestate_sword_steel_v1", knobs={"clash": 0.16, "scrape": 0.98, "alloy": 0.62, "ring": 0.58, "hall": 0.32})
    v_kello = _mk_voice("voice_kello", "Kellonviisari", "wasm_synth", "gestate_marimba_v1", knobs={"decay_knob": 0.08, "mallet_hard": 0.72, "material": 0.65, "room_mix": 0.12})
    v_erhu = _mk_voice("voice_erhu", "Soolo-Erhu (Sankari)", "wasm_synth", "gestate_erhu_v1", knobs={"skin_tone": 0.60, "vibrato": 0.62, "silk_bite": 0.72, "hall_mix": 0.28})
    v_violin = _mk_voice("voice_violin", "Sooloviulu (Vastustaja)", "stem_synth", "stem_synth_v2", extra_dp={"instrument": "violin"})
    v_kit = _mk_voice("voice_kit", "Konepaja-Kit (7/8)", "wasm_synth", "gestate_drums_v1", knobs={"punch": 0.80, "tone": 0.64, "room_mix": 0.20})
    v_taiko = _mk_voice("voice_taiko", "Sotatimpani & Taiko", "wasm_synth", "gestate_membrane_v1", knobs={"kettle_tune": 0.38, "skin_decay": 0.54, "stick_snap": 0.76, "room_mix": 0.26})
    v_anvil = _mk_voice("voice_anvil", "Alasin (Silta)", "wasm_synth", "gestate_monolith_bell_v1", knobs={"alloy": 0.52, "clang": 0.84, "grit": 0.54, "decay_knob": 0.72, "abyss": 0.44})
    v_cym = _mk_voice("voice_cym", "Peltilautaset (B20)", "wasm_synth", "gestate_cymbal_plate_v1", knobs={"plate_bright": 0.64, "turbulence": 0.68, "decay_knob": 0.58})
    v_shaker = _mk_voice("voice_shaker", "Kulkus-Shaker", "wasm_synth", "gestate_shaker_bells_v1", knobs={"shimmer": 0.72, "shake": 0.62, "body": 0.60, "room": 0.18})
    v_reese = _mk_voice("voice_reese", "Cyber-Reese Basso", "wasm_synth", "gestate_reese_bass_v1", knobs={"detune": 0.56, "glide": 0.22, "grit": 0.72, "snarl": 0.68, "sub_amt": 0.66})
    v_djent = _mk_voice("voice_djent", "Djent-Kitara", "wasm_synth", "gestate_djent_guitar_v1", knobs={"amp_gain": 0.82, "cab_tone": 0.64, "palm_mute": 0.62, "pick_amt": 0.72, "room_amt": 0.22})
    v_spicc = _mk_voice("voice_spicc", "Spiccato-Jouset", "wasm_synth", "gestate_string_spiccato_v1", knobs={"bite": 0.76, "hall": 0.34, "section_amt": 0.66, "tight": 0.80, "tone": 0.58})
    v_brass = _mk_voice("voice_brass", "Sotatorvi · Braaam", "wasm_synth", "gestate_war_brass_v1", knobs={"blare": 0.76, "growl": 0.48, "hall": 0.44, "sub_amt": 0.70, "swell": 0.46})

    assert LEAD_SINGER.is_file() and CHOIR_SINGER.is_file()
    r_vlead = bus.execute(format_command("voice.create", name="Kuriiri (SVS v3)", role="vocal", engine="finnish_svs", model="finnish_svs_v3", ref=str(LEAD_SINGER), node_id="voice_kuriiri"))
    assert r_vlead.ok, r_vlead.error
    bus.execute("voice.update voice_kuriiri vocal_loudness=0.88 vocal_effort=0.80 vocal_breathiness=0.16")
    v_kuriiri = "voice_kuriiri"

    r_vchoir = bus.execute(format_command("voice.create", name="Kaksintaistelu-Kuoro (3v)", role="vocal", engine="finnish_svs", model="finnish_svs_v3", ref=str(CHOIR_SINGER), node_id="voice_kuoro"))
    assert r_vchoir.ok, r_vchoir.error
    bus.execute("voice.update voice_kuoro choir_voices=3 choir_section=male choir_spread=0.72 vocal_loudness=0.86 vocal_effort=0.84 vocal_breathiness=0.14")
    v_kuoro = "voice_kuoro"

    # ── 2. MixBoard & Sidechain-Ducked Channels ──────────────────────────────
    ch_hall = g.create_node(
        "mix_channel",
        {
            "channel_key": "bridge_hall",
            "name": "Silta-Kaiku (Send)",
            "gain_node_id": _dec(-5.8, "dB", "Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Hall Pan"),
            "fx_chain_node_id": _fx([{"type": "hpf", "enabled": True, "freq_hz": 160}, {"type": "room", "enabled": True, "decay_sec": 1.45, "wet": 1.0}], "hall", "Hall FX"),
            "sends": [],
            "mute": False,
            "solo": False,
        },
        node_id="ch_hall",
        name="Silta-Kaiku (Send)",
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

    ch_kuriiri = mk_ch("ch_kuriiri", "kuriiri", "Kuriiri (Laulu)", 2.2, 0.0, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 2.4, "high_db": 2.2},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 3.2, "attack_ms": 6.0, "release_ms": 85.0},
        {"type": "delay", "enabled": True, "time_ms": 208.0, "feedback": 0.22, "wet": 0.14},
    ])
    ch_kuoro = mk_ch("ch_kuoro", "kuoro", "Kuoro (3v)", 0.5, 0.0, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 110},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 1.6, "high_db": 1.4},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.0, "attack_ms": 8.0, "release_ms": 100.0},
    ])

    def _vox_duck(thresh: float = -24.0, ratio: float = 3.8) -> list[dict[str, Any]]:
        return [
            {"type": "comp", "enabled": True, "sidechain_node_id": ch_kuriiri, "threshold_db": thresh, "ratio": ratio, "attack_ms": 6.0, "release_ms": 120.0},
            {"type": "comp", "enabled": True, "sidechain_node_id": ch_kuoro, "threshold_db": thresh + 1.0, "ratio": ratio - 0.5, "attack_ms": 8.0, "release_ms": 130.0},
        ]

    ch_erhu = mk_ch("ch_erhu", "erhu", "Soolo-Erhu (Vasen)", -1.2, -0.24, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 1.8, "high_db": 1.2},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 2.6, "attack_ms": 10.0, "release_ms": 110.0},
        {"type": "delay", "enabled": True, "time_ms": 208.0, "feedback": 0.20, "wet": 0.14},
    ])
    ch_violin = mk_ch("ch_violin", "violin", "Sooloviulu (Oikea)", -1.4, 0.24, 0.32, [
        {"type": "hpf", "enabled": True, "freq_hz": 200},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 1.0, "high_db": 0.6},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 2.6, "attack_ms": 10.0, "release_ms": 110.0},
        {"type": "delay", "enabled": True, "time_ms": 208.0, "feedback": 0.22, "wet": 0.16},
    ])
    ch_steel = mk_ch("ch_steel", "steel", "Teräs & Miekat", -2.2, 0.08, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 160},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 1.2, "high_db": 1.0},
    ])
    ch_kello = mk_ch("ch_kello", "kello", "Kellonviisari", -2.6, -0.14, 0.18, [
        {"type": "hpf", "enabled": True, "freq_hz": 220},
        {"type": "delay", "enabled": True, "time_ms": 208.0, "feedback": 0.26, "wet": 0.20},
    ])
    ch_kit = mk_ch("ch_kit", "kit", "Konepaja-Kit (7/8)", -0.8, 0.0, 0.16, [
        {"type": "hpf", "enabled": True, "freq_hz": 34},
        {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": 0.6, "high_db": 1.6},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 3.0, "attack_ms": 8.0, "release_ms": 95.0},
        {"type": "drive", "enabled": True, "amount": 0.14},
    ])
    ch_taiko = mk_ch("ch_taiko", "taiko", "Sotatimpani & Taiko", -1.6, -0.06, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 32},
        {"type": "eq3", "enabled": True, "low_db": 1.6, "mid_db": 0.0, "high_db": 0.8},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.6, "attack_ms": 12.0, "release_ms": 130.0},
    ])
    ch_anvil = mk_ch("ch_anvil", "anvil", "Alasin (Silta)", -3.2, 0.16, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 90},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 0.6, "high_db": -0.6},
    ])
    ch_cym = mk_ch("ch_cym", "cymbals", "Peltilautaset (B20)", -5.2, -0.22, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 240},
    ])
    ch_shaker = mk_ch("ch_shaker", "shaker", "Kulkus-Shaker", -5.0, 0.20, 0.14, [
        {"type": "hpf", "enabled": True, "freq_hz": 280},
    ])
    ch_reese = mk_ch("ch_reese", "reese", "Cyber-Reese Basso", -4.2, 0.0, 0.06, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.4, "mid_db": -1.2, "high_db": 0.4},
        {"type": "comp", "enabled": True, "sidechain_node_id": ch_kit, "threshold_db": -17.0, "ratio": 3.4, "attack_ms": 5.0, "release_ms": 90.0},
        *_vox_duck(-26.0, 3.2),
    ])
    ch_djent = mk_ch("ch_djent", "djent", "Djent-Kitara", -4.0, 0.0, 0.12, [
        {"type": "hpf", "enabled": True, "freq_hz": 95},
        {"type": "eq3", "enabled": True, "low_db": -0.5, "mid_db": 1.2, "high_db": 0.8},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.8, "attack_ms": 6.0, "release_ms": 95.0},
        {"type": "drive", "enabled": True, "amount": 0.12},
        *_vox_duck(-23.0, 4.2),
    ])
    ch_spicc = mk_ch("ch_spicc", "spiccato", "Spiccato-Jouset", -4.6, 0.0, 0.22, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -0.8, "mid_db": 0.8, "high_db": 1.4},
        {"type": "chorus", "enabled": True, "depth_ms": 2.4, "rate_hz": 0.55, "wet": 0.14},
        *_vox_duck(-23.0, 3.6),
    ])
    ch_brass = mk_ch("ch_brass", "war_brass", "Sotatorvi · Braaam", -4.8, 0.0, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 34},
        {"type": "eq3", "enabled": True, "low_db": 0.8, "mid_db": 0.4, "high_db": 1.0},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 2.4, "attack_ms": 14.0, "release_ms": 160.0},
        *_vox_duck(-24.0, 3.4),
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Viisarien terät Master",
            "channel_ids": [
                ch_kuriiri, ch_kuoro, ch_erhu, ch_violin, ch_steel, ch_kello,
                ch_kit, ch_taiko, ch_anvil, ch_cym, ch_shaker,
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
        name="Viisarien terät Master",
    )
    g.bind_tag("project.master", "mix_master")

    # ── 3. Phrases (100% 7/8 `2+2+3` Locked!) ────────────────────────────────
    seed_steel, seed_cym, seed_shaker, seed_kit = _load_seed_08()

    def mk_phr(pid: str, name: str, bars: int, notes: list[dict[str, Any]], *, lyrics: str = "", autos: list[dict[str, Any]] | None = None) -> str:
        pl: dict[str, Any] = {"name": name, "length_bars": bars, "time_sig": "7/8", "notes": notes, "lyrics_text": lyrics, "language": "fi"}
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

    cv_bd_l = mk_curve("vt_cv_bd_l", "Breakdown Loudness", "vocal.loudness", [(0.0, 0.36), (7.0, 0.52), (14.0, 0.74), (24.5, 0.96)])
    cv_bd_e = mk_curve("vt_cv_bd_e", "Breakdown Effort", "vocal.effort", [(0.0, 0.22), (7.0, 0.44), (14.0, 0.72), (24.5, 0.96)])
    cv_bd_b = mk_curve("vt_cv_bd_b", "Breakdown Breath", "vocal.breathiness", [(0.0, 0.80), (7.0, 0.54), (14.0, 0.26), (24.5, 0.10)])
    bd_autos = [
        {"param": "vocal.loudness", "curve_node_id": cv_bd_l, "label": "Loudness"},
        {"param": "vocal.effort", "curve_node_id": cv_bd_e, "label": "Effort"},
        {"param": "vocal.breathiness", "curve_node_id": cv_bd_b, "label": "Breathiness"},
    ]

    p_draw_in = mk_phr("vt_p_draw_in", "Miekan Veto (Intro)", 4, _sword_draw_intro_4bar())
    p_draw_1 = mk_phr("vt_p_draw_1", "Miekan Veto (Shing)", 2, _sword_draw_single_2bar())
    p_steel_4 = mk_phr("vt_p_steel_4", "08 · 7/8 Miekka-Iskut", 4, seed_steel)
    p_steel_f = mk_phr("vt_p_steel_f", "Teräs-Flurry (Kliimaksi)", 4, _steel_flurry_4bar())
    p_steel_end = mk_phr("vt_p_steel_end", "Viimeinen Isku (Teräs)", 4, _steel_final_strike_4bar())
    p_cym_4 = mk_phr("vt_p_cym_4", "08 · 7/8 Peltilautaset", 4, seed_cym)
    p_shaker_4 = mk_phr("vt_p_shaker_4", "08 · 7/8 Kulkus-Shaker", 4, seed_shaker)
    p_kit_4 = mk_phr("vt_p_kit_4", "7/8 Konepaja-Kit (2+2+3)", 4, seed_kit)
    p_kello_4 = mk_phr("vt_p_kello_4", "7/8 Kellonviisari", 4, _kello_7_8_4bar())
    p_kello_out = mk_phr("vt_p_kello_out", "Kellonviisari Outro", 8, _kello_outro_8bar())
    p_taiko_4 = mk_phr("vt_p_taiko_4", "7/8 Taiko (2+2+3)", 4, _taiko_7_8_4bar())
    p_taiko_s = mk_phr("vt_p_taiko_s", "Taiko Sydänlyönti", 4, _taiko_soft_4bar())
    p_anvil_4 = mk_phr("vt_p_anvil_4", "Alasin (Kierros)", 4, _anvil_round_4bar())
    p_anvil_1 = mk_phr("vt_p_anvil_1", "Alasin (Pääisku)", 4, _anvil_single_4bar())
    p_reese_4 = mk_phr("vt_p_reese_4", "7/8 Cyber-Reese (Em)", 4, _reese_7_8_4bar())
    p_djent_4 = mk_phr("vt_p_djent_4", "7/8 Djent-Kitara (Em)", 4, _djent_7_8_4bar())
    p_spicc_4 = mk_phr("vt_p_spicc_4", "7/8 Spiccato-Jouset", 4, _spiccato_7_8_4bar(octave_shift=0))
    p_spicc_hi = mk_phr("vt_p_spicc_hi", "7/8 Spiccato Korkea", 4, _spiccato_7_8_4bar(octave_shift=12))
    p_brass_4 = mk_phr("vt_p_brass_4", "7/8 Sotatorvi (Em)", 4, _brass_7_8_4bar())
    p_brass_sw = mk_phr("vt_p_brass_sw", "Sotatorvi Nousu", 1, _brass_swell_1bar())
    p_brass_out = mk_phr("vt_p_brass_out", "Sotatorvi Outro", 4, _brass_outro_4bar())

    p_erhu_th = mk_phr("vt_p_erhu_th", "Erhu Pääteema (7/8)", 4, _erhu_theme_4bar())
    p_erhu_du = mk_phr("vt_p_erhu_du", "Erhu Kaksintaistelu", 8, _erhu_duel_part_8bar())
    p_erhu_bd = mk_phr("vt_p_erhu_bd", "Erhu Suvanto", 4, _erhu_breakdown_4bar())
    p_erhu_out = mk_phr("vt_p_erhu_out", "Erhu Loppuhenkäys", 4, _erhu_outro_4bar())

    p_vn_du = mk_phr("vt_p_vn_du", "Viulu Kaksintaistelu", 8, _violin_duel_part_8bar())
    p_vn_cli = mk_phr("vt_p_vn_cli", "Viulu Kliimaksi Huippu", 8, _violin_climax_peak_8bar())

    p_vox_v = mk_phr("vt_p_vox_v", "Kuriiri Säkeistö (7/8)", 8, _vocal_verse_8bar(), lyrics=VERSE_LYRICS)
    p_vox_c = mk_phr("vt_p_vox_c", "Kuriiri Kertosäe (7/8)", 8, _vocal_chorus_8bar(octave_shift=0), lyrics=CHORUS_LYRICS)
    p_choir_c = mk_phr("vt_p_choir_c", "Kuoro Kertosäe (7/8)", 8, _vocal_chorus_8bar(octave_shift=-12), lyrics=CHORUS_LYRICS)
    p_vox_bd = mk_phr("vt_p_vox_bd", "Kuriiri Silta Huojuu", 8, _vocal_breakdown_8bar(), lyrics=BREAKDOWN_LYRICS, autos=bd_autos)

    # ── 4. Track Arrangement (68 Bars of 7/8 = 238 Beats @ 144 BPM ≈ 1:44) ───
    lanes = [
        {"lane_id": "kuriiri", "label": "Kuriiri (Laulu)", "default_channel": "kuriiri", "default_voice_id": v_kuriiri},
        {"lane_id": "kuoro", "label": "Kuoro (3v Mieskuoro)", "default_channel": "kuoro", "default_voice_id": v_kuoro},
        {"lane_id": "erhu", "label": "Soolo-Erhu (Vasen)", "default_channel": "erhu", "default_voice_id": v_erhu},
        {"lane_id": "violin", "label": "Sooloviulu (Oikea)", "default_channel": "violin", "default_voice_id": v_violin},
        {"lane_id": "steel", "label": "Teräs & Miekat", "default_channel": "steel", "default_voice_id": v_steel},
        {"lane_id": "kello", "label": "Kellonviisari", "default_channel": "kello", "default_voice_id": v_kello},
        {"lane_id": "kit", "label": "Konepaja-Kit (7/8)", "default_channel": "kit", "default_voice_id": v_kit},
        {"lane_id": "taiko", "label": "Sotatimpani & Taiko", "default_channel": "taiko", "default_voice_id": v_taiko},
        {"lane_id": "anvil", "label": "Alasin (Silta)", "default_channel": "anvil", "default_voice_id": v_anvil},
        {"lane_id": "cymbals", "label": "Peltilautaset (B20)", "default_channel": "cymbals", "default_voice_id": v_cym},
        {"lane_id": "shaker", "label": "Kulkus-Shaker", "default_channel": "shaker", "default_voice_id": v_shaker},
        {"lane_id": "reese", "label": "Cyber-Reese Basso", "default_channel": "reese", "default_voice_id": v_reese},
        {"lane_id": "djent", "label": "Djent-Kitara", "default_channel": "djent", "default_voice_id": v_djent},
        {"lane_id": "spiccato", "label": "Spiccato-Jouset", "default_channel": "spiccato", "default_voice_id": v_spicc},
        {"lane_id": "war_brass", "label": "Sotatorvi · Braaam", "default_channel": "war_brass", "default_voice_id": v_brass},
    ]
    markers = [
        {"beat": 0, "label": "01 · Sumuinen Silta (7/8)", "color": "#38BDF8"},
        {"beat": 14, "label": "02 · Ensimmäinen Iskenvaihto", "color": "#F59E0B"},
        {"beat": 28, "label": "Erhu-Teema", "color": "#F97316"},
        {"beat": 42, "label": "03 · Kapea Silta (Säkeistö)", "color": "#10B981"},
        {"beat": 70, "label": "04 · Terät Ristiin (Kertosäe I)", "color": "#EF4444"},
        {"beat": 98, "label": "05 · Erhu vs. Viulu (Kaksintaistelu!)", "color": "#A855F7"},
        {"beat": 126, "label": "06 · Silta Huojuu (Suvanto)", "color": "#06B6D4"},
        {"beat": 154, "label": "07 · Viimeinen Kaksintaistelu (Kertosäe II)", "color": "#E11D48"},
        {"beat": 182, "label": "Huippu: Erhu & Viulu Yhteen!", "color": "#EC4899"},
        {"beat": 210, "label": "08 · Terä Tuppeen (Outro)", "color": "#94A3B8"},
    ]
    main_tr = g.create_node(
        "track",
        {"name": "Viisarien terät", "length_bars": 68, "time_sig": "7/8", "markers": markers, "lanes": lanes, "clips": []},
        node_id="track_song",
        name="Viisarien terät",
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
            "start_beat": str(int(beat) if float(beat).is_integer() else beat),
            "gain_db": str(gain_db),
            "label": str(g.get(src_id).label or g.get(src_id).name or cid),
        }
        if fade_in > 0:
            cl["fade_in_sec"] = str(fade_in)
        if fade_out > 0:
            cl["fade_out_sec"] = str(fade_out)
        tp["clips"] = list(tp.get("clips") or []) + [cl]
        g.update_node(main_tr.id, payload=tp)

    def ren(pid: str, vid: str, seed: int = 42, *, label: str = "") -> str:
        ex = app.runner.render_realization(g, pid, vid, seed=seed, name=label or "", label=label or g.get(pid).name)
        print(f"  [RENDER] {g.get(pid).name:30s} -> {ex.node.id} (dur={ex.node.payload.get('duration_sec')}s)")
        return ex.node.id

    if not render:
        app._save()
        return None

    print("=== Phase 1a: Render 7/8 WASM Duel Arsenal ===")
    r_draw_in = ren(p_draw_in, v_draw, 101)
    r_draw_1 = ren(p_draw_1, v_draw, 102)
    r_steel_4 = ren(p_steel_4, v_steel, 103)
    r_steel_f = ren(p_steel_f, v_steel, 104)
    r_steel_end = ren(p_steel_end, v_steel, 105)
    r_cym_4 = ren(p_cym_4, v_cym, 106)
    r_shaker_4 = ren(p_shaker_4, v_shaker, 107)
    r_kit_4 = ren(p_kit_4, v_kit, 108)
    r_kello_4 = ren(p_kello_4, v_kello, 109)
    r_kello_out = ren(p_kello_out, v_kello, 110)
    r_taiko_4 = ren(p_taiko_4, v_taiko, 111)
    r_taiko_s = ren(p_taiko_s, v_taiko, 112)
    r_anvil_4 = ren(p_anvil_4, v_anvil, 113)
    r_anvil_1 = ren(p_anvil_1, v_anvil, 114)
    r_reese_4 = ren(p_reese_4, v_reese, 115)
    r_djent_4 = ren(p_djent_4, v_djent, 116)
    r_spicc_4 = ren(p_spicc_4, v_spicc, 117)
    r_spicc_hi = ren(p_spicc_hi, v_spicc, 118)
    r_brass_4 = ren(p_brass_4, v_brass, 119)
    r_brass_sw = ren(p_brass_sw, v_brass, 120)
    r_brass_out = ren(p_brass_out, v_brass, 121)
    r_erhu_th = ren(p_erhu_th, v_erhu, 122)
    r_erhu_du = ren(p_erhu_du, v_erhu, 123)
    r_erhu_bd = ren(p_erhu_bd, v_erhu, 124)
    r_erhu_out = ren(p_erhu_out, v_erhu, 125)

    print("=== Phase 1b: Render Neural MPE Solo Violin & Finnish SVS v3 Vocals (Sequential XPU) ===")
    r_vn_du = ren(p_vn_du, v_violin, 201)
    r_vn_cli = ren(p_vn_cli, v_violin, 202)
    r_vox_v = ren(p_vox_v, v_kuriiri, 301)
    r_vox_c = ren(p_vox_c, v_kuriiri, 302)
    r_choir_c = ren(p_choir_c, v_kuoro, 303)
    r_vox_bd = ren(p_vox_bd, v_kuriiri, 304)

    # ── 01 · Sumuinen Silta (B01–B04, b=0..14): Unsheathing blades + 7/8 Clock + Shaker + Alasin
    add_clip("s1_draw", r_draw_in, "steel", 0.0, gain_db=1.0)
    add_clip("s1_kello", r_kello_4, "kello", 0.0, gain_db=-1.0)
    add_clip("s1_shaker", r_shaker_4, "shaker", 0.0, gain_db=-2.0)
    add_clip("s1_anvil", r_anvil_1, "anvil", 0.0, gain_db=-1.0)

    # ── 02 · Ensimmäinen Iskenvaihto (B05–B12, b=14..42): Steel Clashes + Band -> Erhu Theme @B09
    for idx, b in enumerate((14.0, 28.0)):
        add_clip(f"s2_steel_{idx}", r_steel_4, "steel", b, gain_db=0.0)
        add_clip(f"s2_cym_{idx}", r_cym_4, "cymbals", b, gain_db=0.0)
        add_clip(f"s2_shaker_{idx}", r_shaker_4, "shaker", b, gain_db=-1.5)
        add_clip(f"s2_kit_{idx}", r_kit_4, "kit", b, gain_db=0.0)
        add_clip(f"s2_reese_{idx}", r_reese_4, "reese", b, gain_db=-0.5)
        add_clip(f"s2_spicc_{idx}", r_spicc_4, "spiccato", b, gain_db=-1.0)
    add_clip("s2_taiko_1", r_taiko_4, "taiko", 28.0, gain_db=-1.0)
    add_clip("s2_erhu", r_erhu_th, "erhu", 28.0, gain_db=0.5)

    # ── 03 · Kapea Silta (B13–B20, b=42..70): Subtractive Verse I (Kuriiri SVS v3; Djent enters B17!)
    add_clip("s3_vox", r_vox_v, "kuriiri", 42.0, gain_db=0.5)
    for idx, b in enumerate((42.0, 56.0)):
        add_clip(f"s3_kit_{idx}", r_kit_4, "kit", b, gain_db=-0.5)
        add_clip(f"s3_reese_{idx}", r_reese_4, "reese", b, gain_db=-1.0)
        add_clip(f"s3_kello_{idx}", r_kello_4, "kello", b, gain_db=-2.5)
        add_clip(f"s3_steel_{idx}", r_steel_4, "steel", b, gain_db=-2.5)
    add_clip("s3_djent_1", r_djent_4, "djent", 56.0, gain_db=-1.5)
    add_clip("s3_shaker_1", r_shaker_4, "shaker", 56.0, gain_db=-2.0)

    # ── 04 · Terät Ristiin (B21–B28, b=70..98): Chorus I (Kuriiri + 3v Kuoro + Full 7/8 Duel Band!)
    add_clip("s4_vox", r_vox_c, "kuriiri", 70.0, gain_db=1.0)
    add_clip("s4_choir", r_choir_c, "kuoro", 70.0, gain_db=0.5)
    for idx, b in enumerate((70.0, 84.0)):
        add_clip(f"s4_kit_{idx}", r_kit_4, "kit", b, gain_db=0.0)
        add_clip(f"s4_taiko_{idx}", r_taiko_4, "taiko", b, gain_db=-0.5)
        add_clip(f"s4_steel_{idx}", r_steel_4, "steel", b, gain_db=-0.5)
        add_clip(f"s4_cym_{idx}", r_cym_4, "cymbals", b, gain_db=0.0)
        add_clip(f"s4_reese_{idx}", r_reese_4, "reese", b, gain_db=0.0)
        add_clip(f"s4_djent_{idx}", r_djent_4, "djent", b, gain_db=-0.5)
        add_clip(f"s4_spicc_{idx}", r_spicc_4, "spiccato", b, gain_db=-0.5)
        add_clip(f"s4_brass_{idx}", r_brass_4, "war_brass", b, gain_db=-1.0)
    add_clip("s4_anvil_0", r_anvil_4, "anvil", 70.0, gain_db=-0.5)

    # ── 05 · Erhu vs. Viulu (B29–B36, b=98..126): Centerpiece Two-Blade Stereo Duel!
    add_clip("s5_erhu_duel", r_erhu_du, "erhu", 98.0, gain_db=1.2)
    add_clip("s5_vn_duel", r_vn_du, "violin", 98.0, gain_db=1.2)
    for idx, b in enumerate((98.0, 112.0)):
        add_clip(f"s5_kit_{idx}", r_kit_4, "kit", b, gain_db=0.0)
        add_clip(f"s5_taiko_{idx}", r_taiko_4, "taiko", b, gain_db=-0.5)
        add_clip(f"s5_steel_{idx}", r_steel_4 if idx == 0 else r_steel_f, "steel", b, gain_db=0.5)
        add_clip(f"s5_cym_{idx}", r_cym_4, "cymbals", b, gain_db=-0.5)
        add_clip(f"s5_shaker_{idx}", r_shaker_4, "shaker", b, gain_db=-1.5)
        add_clip(f"s5_reese_{idx}", r_reese_4, "reese", b, gain_db=-0.5)
        add_clip(f"s5_djent_{idx}", r_djent_4, "djent", b, gain_db=-1.5)
        add_clip(f"s5_kello_{idx}", r_kello_4, "kello", b, gain_db=-2.0)

    # ── 06 · Silta Huojuu (B37–B44, b=126..154): Subtractive Breakdown -> "Hänellä on laserveitsi!" reveal!
    add_clip("s6_anvil", r_anvil_1, "anvil", 126.0, gain_db=0.0)
    add_clip("s6_vox", r_vox_bd, "kuriiri", 126.0, gain_db=2.0)
    add_clip("s6_kello_0", r_kello_4, "kello", 126.0, gain_db=-2.0)
    add_clip("s6_kello_1", r_kello_4, "kello", 140.0, gain_db=-2.5)
    add_clip("s6_taiko_0", r_taiko_s, "taiko", 126.0, gain_db=-2.0)
    add_clip("s6_taiko_1", r_taiko_s, "taiko", 140.0, gain_db=-1.5)
    add_clip("s6_erhu_bd", r_erhu_bd, "erhu", 133.0, gain_db=-2.0, fade_in=0.3, fade_out=0.8)
    add_clip("s6_draw", r_draw_1, "steel", 146.5, gain_db=0.8)
    add_clip("s6_brass_sw", r_brass_sw, "war_brass", 150.5, gain_db=0.0)

    # ── 07 · Viimeinen Kaksintaistelu (B45–B60, b=154..210): Climax Chorus II + Erhu & Violin Peak!
    add_clip("s7_vox", r_vox_c, "kuriiri", 154.0, gain_db=1.4)
    add_clip("s7_choir", r_choir_c, "kuoro", 154.0, gain_db=1.0)
    for idx, b in enumerate((154.0, 168.0, 182.0, 196.0)):
        add_clip(f"s7_kit_{idx}", r_kit_4, "kit", b, gain_db=0.4)
        add_clip(f"s7_taiko_{idx}", r_taiko_4, "taiko", b, gain_db=0.2)
        add_clip(f"s7_steel_{idx}", r_steel_f, "steel", b, gain_db=0.4)
        add_clip(f"s7_cym_{idx}", r_cym_4, "cymbals", b, gain_db=0.2)
        add_clip(f"s7_shaker_{idx}", r_shaker_4, "shaker", b, gain_db=-1.5)
        add_clip(f"s7_reese_{idx}", r_reese_4, "reese", b, gain_db=0.4)
        add_clip(f"s7_djent_{idx}", r_djent_4, "djent", b, gain_db=0.0)
        add_clip(f"s7_spicc_{idx}", r_spicc_hi, "spiccato", b, gain_db=-0.5)
        add_clip(f"s7_brass_{idx}", r_brass_4, "war_brass", b, gain_db=-0.5)
        if idx in (0, 2):
            add_clip(f"s7_anvil_{idx}", r_anvil_4, "anvil", b, gain_db=0.0)
    # B53–B60 (b=182..210): Erhu + MPE Violin Climax Finale Peak!
    add_clip("s7_erhu_pk0", r_erhu_th, "erhu", 182.0, gain_db=1.0)
    add_clip("s7_erhu_pk1", r_erhu_th, "erhu", 196.0, gain_db=1.2)
    add_clip("s7_vn_pk", r_vn_cli, "violin", 182.0, gain_db=1.6)

    # ── 08 · Terä Tuppeen (B61–B68, b=210..238): Final Strike -> Sheathing Draw -> Slowing Clock & Erhu Breath
    add_clip("s8_anvil", r_anvil_1, "anvil", 210.0, gain_db=0.8)
    add_clip("s8_steel_end", r_steel_end, "steel", 210.0, gain_db=1.0)
    add_clip("s8_brass_out", r_brass_out, "war_brass", 210.0, gain_db=-1.0, fade_out=1.8)
    add_clip("s8_kello_out", r_kello_out, "kello", 210.0, gain_db=-1.0, fade_out=1.5)
    add_clip("s8_draw_sheathe", r_draw_1, "steel", 217.0, gain_db=0.5)
    add_clip("s8_erhu_out", r_erhu_out, "erhu", 224.0, gain_db=0.5, fade_in=0.2, fade_out=2.0)

    app._save()
    out_wav: Path | None = None
    if bounce:
        print("\n=== Phase 2: Bounce Full 7/8 Master Mix ===")
        ex = app.runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = project_dir / "viisarien_terat_master.wav"
        shutil.copy2(ex.audio_path, out_wav)
        app._save()
        print(f"✓ Master bounced: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB, dur={ex.node.payload.get('duration_sec')}s)")
    return out_wav


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate Track 08 · Viisarien terät (7/8 Teräskaksintaistelu).")
    ap.add_argument("project_dir", nargs="?", default=str(Path.home() / "super-studio-projects" / "viisarien_terat"))
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--no-bounce", action="store_true")
    args = ap.parse_args()
    build_viisarien_terat(Path(args.project_dir), render=not args.no_render, bounce=not args.no_bounce)


if __name__ == "__main__":
    main()
