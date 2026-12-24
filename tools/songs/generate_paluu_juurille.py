#!/usr/bin/env python3
"""Generate *"Paluu Juurille"* — a 96-bar (~2:52 @ 138 BPM) retro acid-rave & Moog subtractive journey.

Built directly around Henri's EXACT 16-bar seed in `/home/henri/super-studio-projects/paluu_juurille`:
  - Preserves Henri's exact `phrase_0026` (16-bar `Bm -> Dm -> F -> G` Acid 303 bassline),
    `phrase_0033` (4-on-the-floor kick + syncopated beat-3.5 clap), and `phrase_0039`
    (iconic Moog Lead radar pings, siren `F5->E5`, swinging triplet riff, and high rave climax) VERBATIM!
  - Expands his seed into a 6-act 138 BPM acid-rave / demo-scene anthem using 100% Gestate WASM synths & FX:
      * `gestate_acid_303_v1`  — Classic 303 Squelch, Deep Sub Acid, Hollow Square Acid & Overdriven Acid Rave
      * `gestate_moog_sub_v1`  — Classic Moog Lead, Minimoog Fat Bass, Pure Roots Sine, Raw Roots Saw & Warm Swell
      * `gestate_polysaw_v1`   — Classic 90s analog detuned polysaw stabs & trance arpeggios
      * `gestate_stereopad_v1` — Euphoric breakdown pad
      * `gestate_drums_v1`     — Henri's exact groove + pumping 16th rave hats, snare backbeats & buildup rolls
      * `gestate_cymbal_plate_v1` — Crisp B20 crash accents on section drops
      * `gestate_monolith_bell_v1` — Freezing Titanic Ice Hull bulkhead strikes anchoring the Intro, Drops, Breakdown & Outro
      * `gestate_hull_tear_v1` — Stereo Titanic Hull Tear & submerged pressure-hull groans underneath the retro synths
      * WASM FX: `gestate_tape_chorus_v1`, `gestate_tapeloop_v1`, `gestate_resonator_sat_v1`, `gestate_shimmer_reverb_v1`

Usage:
  python3 tools/songs/generate_paluu_juurille.py ~/super-studio-projects/paluu_juurille --render --bounce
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

BPM = Decimal("138")
KEY = "G major"


def _nt(sb: float, dur: float, pitch: int, vel: int = 96) -> dict[str, Any]:
    return {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }


def _load_henri_seed(seed_json: Path) -> dict[str, list[dict[str, Any]]]:
    g0 = ProvenanceGraph.load_json(seed_json)
    out: dict[str, list[dict[str, Any]]] = {}
    for pid, key in (
        ("phrase_0025", "acid_1bar"),
        ("phrase_0026", "acid_16bar"),
        ("phrase_0032", "drums_1bar"),
        ("phrase_0033", "drums_16bar"),
        ("phrase_0039", "moog_lead_16bar"),
    ):
        notes: list[dict[str, Any]] = []
        for nt in g0.get(pid).payload.get("notes") or ():
            notes.append(
                _nt(
                    float(Decimal(str(nt["start_beat"]))),
                    float(Decimal(str(nt["dur_beats"]))),
                    int(nt["pitch"]),
                    int(nt.get("velocity", 96)),
                )
            )
        out[key] = notes
    return out


def _accent_henri_acid(notes: list[dict[str, Any]], *, hot: bool = False) -> list[dict[str, Any]]:
    """Keep Henri's EXACT acid pitches & timing while adding authentic TB-303 velocity accents for squelch!"""
    out: list[dict[str, Any]] = []
    for nt in notes:
        sb = float(nt["start_beat"])
        step = int(round((sb % 4.0) * 2.0))  # 0..7 eighth-note steps
        # Accent downbeat, high fifth (step 6), and octave push (step 4)
        if step in (0, 6):
            vel = 122 if hot else 116
        elif step in (2, 4):
            vel = 108 if hot else 100
        else:
            vel = 78 if hot else 74
        out.append(_nt(sb, float(nt["dur_beats"]) * 0.85, int(nt["pitch"]), vel))
    return out


# ── Complementary Parts Locked 100% to Henri's `Bm (4b) -> Dm (4b) -> F (4b) -> G (4b)` ──

def _acid_square_counter_16bar() -> list[dict[str, Any]]:
    """Syncopated 16th-note Hollow Square 303 counter-line weaving an octave above Henri's acid bass."""
    # Chord roots/fifths/octaves matching Henri's exact 4-bar blocks: Bm, Dm, F, G
    blocks = [
        (0, [35, 47, 42, 47, 38, 47, 42, 50]),   # Bm
        (4, [38, 50, 45, 50, 41, 50, 45, 53]),   # Dm
        (8, [41, 53, 48, 53, 45, 53, 48, 57]),   # F
        (12, [43, 55, 50, 55, 47, 55, 50, 59]),  # G
    ]
    out: list[dict[str, Any]] = []
    for start_bar, seq in blocks:
        for b_off in range(4):
            base = (start_bar + b_off) * 4.0
            for idx, p in enumerate(seq):
                # Syncopated 16th acid bounce leaving beat 0 clean for kick
                t = base + idx * 0.5 + (0.25 if idx % 2 == 1 else 0.0)
                vel = 118 if idx in (1, 5, 7) else 76
                out.append(_nt(t, 0.22, p, vel))
    return out


def _acid_buildup_8bar() -> list[dict[str, Any]]:
    """Act IV Bars 57–64: Rising TB-303 acid teaser climbing into the Final Drop!"""
    # Over Em (2b) -> C (2b) -> Bm (2b) -> F#7 (2b)
    chords = [
        (0, [40, 40, 47, 40, 52, 40, 47, 43]),   # Em
        (2, [36, 36, 43, 36, 48, 36, 43, 40]),   # C
        (4, [35, 35, 42, 35, 47, 35, 42, 38]),   # Bm
        (6, [42, 42, 49, 42, 54, 42, 49, 54]),   # F# (pulling cleanly back to Bm!)
    ]
    out: list[dict[str, Any]] = []
    for sb_bar, seq in chords:
        for rep in range(2):
            base = (sb_bar + rep) * 4.0
            ramp = (sb_bar + rep) / 7.0
            for i, p in enumerate(seq):
                vel = int(68 + 56 * ramp) if i in (0, 4, 6) else int(54 + 38 * ramp)
                out.append(_nt(base + i * 0.5, 0.32, p, vel))
    return out


def _minimoog_sub_bass_16bar() -> list[dict[str, Any]]:
    """Thick grounded Minimoog sub-bass anchoring `Bm | Dm | F | G` on strong beats."""
    blocks = [(0, 35, 42), (4, 38, 45), (8, 41, 48), (12, 43, 50)]
    out: list[dict[str, Any]] = []
    for sb_bar, root, fifth in blocks:
        for rep in range(4):
            b = (sb_bar + rep) * 4.0
            out.append(_nt(b + 0.0, 1.4, root, 108))
            out.append(_nt(b + 2.0, 1.2, root, 96))
            if rep == 3:
                out.append(_nt(b + 3.5, 0.45, fifth, 104))
    return out


def _roots_sine_intro_16bar() -> list[dict[str, Any]]:
    """Act I: Pure nostalgic single-oscillator sine pings & minimalist demo-scene motif."""
    blocks = [
        (0, [71, 74, 78, 74]),   # Bm: B4 D5 F#5 D5
        (4, [74, 77, 81, 77]),   # Dm: D5 F5 A5 F5
        (8, [77, 81, 84, 81]),   # F:  F5 A5 C6 A5
        (12, [79, 83, 86, 83]),  # G:  G5 B5 D6 B5
    ]
    out: list[dict[str, Any]] = []
    for sb_bar, notes in blocks:
        for rep in range(4):
            b = (sb_bar + rep) * 4.0
            p = notes[rep % len(notes)]
            out.append(_nt(b + 0.0, 0.75, p, 82))
            if rep >= 2:
                out.append(_nt(b + 2.5, 0.5, p + 12 if p < 80 else p, 72))
    return out


def _raw_saw_anthem_16bar() -> list[dict[str, Any]]:
    """Act III: Anthemic back-to-roots Raw Saw counter-melody over `Bm -> Dm -> F -> G`."""
    return [
        # Bm (beats 0..16)
        _nt(0.0, 1.5, 71, 96),   _nt(1.5, 0.5, 74, 88),   _nt(2.0, 1.5, 78, 102),  _nt(3.5, 0.5, 76, 88),
        _nt(4.0, 2.0, 74, 96),   _nt(6.0, 1.5, 71, 90),
        _nt(8.0, 1.5, 71, 98),   _nt(9.5, 0.5, 74, 90),   _nt(10.0, 1.5, 78, 104), _nt(11.5, 0.5, 81, 98),
        _nt(12.0, 2.5, 78, 102), _nt(14.5, 1.0, 74, 88),
        # Dm (beats 16..32)
        _nt(16.0, 1.5, 74, 98),  _nt(17.5, 0.5, 77, 92),  _nt(18.0, 1.5, 81, 104), _nt(19.5, 0.5, 79, 92),
        _nt(20.0, 2.0, 77, 98),  _nt(22.0, 1.5, 74, 90),
        _nt(24.0, 1.5, 74, 100), _nt(25.5, 0.5, 77, 94),  _nt(26.0, 1.5, 81, 106), _nt(27.5, 0.5, 84, 102),
        _nt(28.0, 2.5, 81, 104), _nt(30.5, 1.0, 77, 92),
        # F (beats 32..48)
        _nt(32.0, 1.5, 77, 102), _nt(33.5, 0.5, 81, 96),  _nt(34.0, 1.5, 84, 108), _nt(35.5, 0.5, 83, 96),
        _nt(36.0, 2.0, 81, 102), _nt(38.0, 1.5, 77, 94),
        _nt(40.0, 1.5, 81, 104), _nt(41.5, 0.5, 84, 100), _nt(42.0, 1.5, 86, 110), _nt(43.5, 0.5, 84, 98),
        _nt(44.0, 2.5, 81, 102), _nt(46.5, 1.0, 79, 94),
        # G (beats 48..64)
        _nt(48.0, 1.5, 79, 104), _nt(49.5, 0.5, 83, 100), _nt(50.0, 1.5, 86, 112), _nt(51.5, 0.5, 84, 102),
        _nt(52.0, 2.0, 83, 106), _nt(54.0, 1.5, 79, 96),
        _nt(56.0, 1.0, 83, 106), _nt(57.0, 1.0, 86, 110), _nt(58.0, 2.0, 88, 114), _nt(60.0, 3.0, 86, 110),
    ]


def _roots_sine_breakdown_16bar() -> list[dict[str, Any]]:
    """Act IV (Breakdown, Bars 49–64): Heartfelt pure-sine nostalgia melody over `Em | C | G | D | Em | C | Bm | F#`."""
    return [
        # Em (0..8)
        _nt(0.0, 2.5, 76, 88),   _nt(2.5, 1.5, 79, 86),   _nt(4.0, 3.5, 83, 94),
        # C (8..16)
        _nt(8.0, 2.0, 84, 96),   _nt(10.0, 2.0, 83, 90),  _nt(12.0, 3.5, 79, 88),
        # G (16..24)
        _nt(16.0, 2.0, 79, 90),  _nt(18.0, 2.0, 83, 94),  _nt(20.0, 3.5, 86, 98),
        # D (24..32)
        _nt(24.0, 2.0, 86, 96),  _nt(26.0, 2.0, 81, 90),  _nt(28.0, 3.5, 78, 86),
        # Em (32..40)
        _nt(32.0, 1.5, 76, 90),  _nt(33.5, 0.5, 79, 88),  _nt(34.0, 2.0, 83, 96),  _nt(36.0, 3.5, 88, 102),
        # C (40..48)
        _nt(40.0, 2.0, 86, 98),  _nt(42.0, 2.0, 84, 94),  _nt(44.0, 3.5, 79, 90),
        # Bm (48..56)
        _nt(48.0, 2.0, 78, 92),  _nt(50.0, 2.0, 83, 98),  _nt(52.0, 3.5, 86, 102),
        # F# (56..64 -> climbs into Drop!)
        _nt(56.0, 2.0, 85, 100), _nt(58.0, 2.0, 88, 104), _nt(60.0, 3.5, 90, 110),
    ]


def _roots_sine_outro_16bar() -> list[dict[str, Any]]:
    """Act VI: Minimalist pure-sine farewell dissolving gently back to `B4`."""
    return [
        _nt(0.0, 2.0, 77, 82),   _nt(2.0, 2.0, 76, 78),
        _nt(8.0, 2.0, 77, 76),   _nt(10.0, 2.0, 74, 74),
        _nt(16.0, 3.0, 71, 72),  _nt(20.0, 3.0, 74, 68),
        _nt(24.0, 4.0, 71, 64),
        _nt(32.0, 3.5, 71, 58),  _nt(40.0, 4.0, 78, 52),
        _nt(48.0, 6.0, 71, 46),
    ]


def _polysaw_stabs_16bar() -> list[dict[str, Any]]:
    """Classic 90s Analog Polysaw chords (`Bm | Dm | F | G`) with rhythmic rave pulse."""
    blocks = [
        (0, [59, 62, 66]),   # Bm
        (4, [62, 65, 69]),   # Dm
        (8, [65, 69, 72]),   # F
        (12, [67, 71, 74]),  # G
    ]
    out: list[dict[str, Any]] = []
    for sb_bar, chord in blocks:
        for rep in range(4):
            b = (sb_bar + rep) * 4.0
            for t_off, dur, vel in ((0.0, 1.5, 86), (1.5, 0.75, 76), (2.5, 1.25, 82)):
                for p in chord:
                    out.append(_nt(b + t_off, dur, p, vel))
    return out


def _polysaw_breakdown_arp_16bar() -> list[dict[str, Any]]:
    """Act IV: Hypnotic 8th-note retro synthwave arpeggio over `Em | C | G | D | Em | C | Bm | F#`."""
    prog = [
        (0, [52, 59, 64, 67]),   # Em
        (2, [48, 55, 60, 64]),   # C
        (4, [55, 59, 62, 67]),   # G
        (6, [50, 57, 62, 66]),   # D
        (8, [52, 59, 64, 67]),   # Em
        (10, [48, 55, 60, 64]),  # C
        (12, [47, 54, 59, 62]),  # Bm
        (14, [54, 58, 61, 66]),  # F#
    ]
    out: list[dict[str, Any]] = []
    for sb_bar, notes in prog:
        for rep in range(2):
            b = (sb_bar + rep) * 4.0
            for i in range(8):
                p = notes[i % 4] + (12 if i >= 4 and (i % 2 == 1) else 0)
                vel = 86 if i % 2 == 0 else 70
                out.append(_nt(b + i * 0.5, 0.42, p, vel))
    return out


def _pad_breakdown_16bar() -> list[dict[str, Any]]:
    """Lush wide stereo pad floating behind the Breakdown (`Em | C | G | D | Em | C | Bm | F#`)."""
    prog = [
        (0, [52, 59, 67]),
        (2, [48, 55, 64]),
        (4, [55, 62, 67]),
        (6, [50, 57, 66]),
        (8, [52, 59, 67]),
        (10, [48, 55, 64]),
        (12, [47, 54, 62]),
        (14, [54, 61, 66]),
    ]
    return [_nt(sb * 4.0, 7.8, p, 78) for sb, ps in prog for p in ps]


def _drums_rave_full_16bar() -> list[dict[str, Any]]:
    """Pumping 138 BPM rave drums honoring Henri's kick + beat-3.5 clap + crisp 16th hats, snare & end fill!"""
    out: list[dict[str, Any]] = []
    for bar in range(16):
        b = bar * 4.0
        # Henri's exact 4-on-the-floor Kick + beat-3.5 syncopated Clap!
        for beat in range(4):
            out.append(_nt(b + beat, 0.4, 36, 118))
            # Offbeat open hi-hat on the '&' of every beat (classic 90s acid rave!)
            out.append(_nt(b + beat + 0.5, 0.25, 46, 86))
            # Crisp 16th closed hi-hat groove
            out.append(_nt(b + beat + 0.25, 0.15, 42, 62))
            out.append(_nt(b + beat + 0.75, 0.15, 42, 68))
        # Snare/Clap punch on 2 & 4 PLUS Henri's signature 3.5 clap!
        out.append(_nt(b + 1.0, 0.35, 38, 102))
        out.append(_nt(b + 3.0, 0.35, 38, 106))
        out.append(_nt(b + 3.5, 0.35, 39, 98))
        # Driving 16th snare fill on Bar 8 and Bar 16
        if bar in (7, 15):
            for s in range(4):
                out.append(_nt(b + 3.0 + s * 0.25, 0.20, 38, 92 + s * 8))
    return out


def _drums_intro_hats_8bar() -> list[dict[str, Any]]:
    """Act I Bars 9–16: Crisp offbeat rave hats entering softly over Henri's bare kick."""
    out: list[dict[str, Any]] = []
    for bar in range(8):
        b = bar * 4.0
        ramp = 0.72 + 0.28 * (bar / 7.0)
        for beat in range(4):
            out.append(_nt(b + beat + 0.5, 0.22, 46, int(76 * ramp)))
            out.append(_nt(b + beat + 0.25, 0.15, 42, int(52 * ramp)))
    return out


def _drums_buildup_roll_8bar() -> list[dict[str, Any]]:
    """Act IV Bars 57–64: Classic 90s rave snare-roll acceleration (`1/2 -> 1/4 -> 1/8 -> 1/16`) into the Drop!"""
    out: list[dict[str, Any]] = []
    # Bars 1-2: half-note kicks + snares
    for bar in range(2):
        b = bar * 4.0
        for t in (0.0, 2.0):
            out.append(_nt(b + t, 0.3, 38, 74 + bar * 8))
    # Bars 3-4: quarter-note snare pulse
    for bar in range(2, 4):
        b = bar * 4.0
        for beat in range(4):
            out.append(_nt(b + beat, 0.25, 38, 84 + (bar - 2) * 8 + beat * 2))
    # Bars 5-6: eighth-note snare roll
    for bar in range(4, 6):
        b = bar * 4.0
        for i in range(8):
            out.append(_nt(b + i * 0.5, 0.20, 38, 92 + (bar - 4) * 10 + i * 2))
    # Bars 7-8: 16th-note frantic rave roll -> crisp 1-beat breath before Bar 65 Drop!
    for bar in range(6, 8):
        b = bar * 4.0
        steps = 16 if bar == 6 else 12
        for i in range(steps):
            out.append(_nt(b + i * 0.25, 0.14, 38, min(124, 100 + i * 2)))
    out.append(_nt(31.0, 0.35, 39, 122))  # final dramatic clap right before drop!
    return out


def _cymbal_hits_16bar() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 3.0, 57, 108),   # Bar 1 Drop Crash
        _nt(32.0, 3.0, 49, 94),   # Bar 9 Mid Lift Crash
        _nt(60.0, 2.5, 52, 82),   # Bar 16 China accent
    ]


def _titanic_hull_intro_16bar() -> list[dict[str, Any]]:
    """Act I: Colossal Titanic Ice Hull bulkhead strikes tolling beneath the Intro (`Bm -> Dm -> F -> G`)."""
    return [
        _nt(0.0, 6.0, 35, 114),    # Bar 1: B1 deep hull toll right at opening
        _nt(16.0, 6.0, 38, 106),   # Bar 5: D2 cold bulkhead strike
        _nt(32.0, 6.0, 41, 108),   # Bar 9: F2 structural impact as hats enter
        _nt(48.0, 5.5, 43, 112),   # Bar 13: G2 heavy toll building tension
        _nt(58.0, 4.0, 42, 92),    # Bar 15.5: F#2 leading dramatically into Henri's Seed!
    ]


def _titanic_tear_intro_16bar() -> list[dict[str, Any]]:
    """Act I: Wide stereo Titanic hull groans swelling underneath the pure sine & acid intro."""
    return [
        _nt(0.5, 13.5, 35, 92),    # Bm pressure-hull groan
        _nt(16.5, 13.5, 38, 88),   # Dm shifting iron groan
        _nt(32.5, 13.5, 41, 94),   # F2 rising cold steel stress
        _nt(48.5, 13.0, 43, 102),  # G2 + faint glacial overtone before Drop!
        _nt(52.0, 9.5, 47, 74),
    ]


def _titanic_drop_toll_4bar() -> list[dict[str, Any]]:
    """Single seismic Titanic Ice Hull strike launching Act II (Henri's Seed) and Act V (Final Drop)."""
    return [_nt(0.0, 6.5, 35, 114)]


def _titanic_breakdown_bell_16bar() -> list[dict[str, Any]]:
    """Act IV: Distant glacial Titanic hull tolls anchoring the drumless cosmic breakdown."""
    return [
        _nt(0.0, 7.0, 40, 98),     # Bar 49: E2 abyssal toll as drums vanish
        _nt(16.0, 6.0, 43, 86),    # Bar 53: G2 distant echo
        _nt(32.0, 7.0, 40, 96),    # Bar 57: E2 toll as buildup begins
        _nt(48.0, 6.0, 35, 104),   # Bar 61: B1 deep ominous strike before final snare roll
    ]


def _titanic_breakdown_tear_16bar() -> list[dict[str, Any]]:
    """Act IV: Eerie stereo ocean-pressure hull groans breathing beneath the breakdown pad & sine."""
    return [
        _nt(1.0, 14.0, 40, 82),    # Em -> C
        _nt(17.0, 14.0, 43, 76),   # G -> D
        _nt(33.0, 14.0, 40, 86),   # Em -> C rising
        _nt(49.0, 13.0, 42, 96),   # Bm -> F# straining into the Drop!
    ]


def _titanic_outro_bell_16bar() -> list[dict[str, Any]]:
    """Act VI: Final bookend Titanic Ice Hull strikes fading back into the cold abyss."""
    return [
        _nt(0.0, 7.0, 35, 106),    # Bar 81: B1 return to the intro's abyss
        _nt(32.0, 8.0, 35, 84),    # Bar 89: softer distant farewell bell
    ]


def _titanic_outro_tear_16bar() -> list[dict[str, Any]]:
    """Act VI: Receding submerged hull groan dissolving into silence alongside the Pure Roots Sine."""
    return [
        _nt(1.0, 15.0, 35, 82),
        _nt(32.0, 18.0, 35, 64),
    ]


def build_paluu_juurille(out_dir: Path, *, render: bool = True, bounce: bool = True) -> dict[str, Any]:
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    existing_json = out_dir / "studio.json"
    seed_bak = out_dir / "studio.json.seed_bak"
    if existing_json.exists() and not seed_bak.exists():
        shutil.copy2(existing_json, seed_bak)
        print(f"[paluu_juurille] Backed up Henri's original seed -> {seed_bak}", flush=True)

    seed_src = seed_bak if seed_bak.exists() else existing_json
    seed = _load_henri_seed(seed_src)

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
    title_n = g.create_node("text", {"role": "title", "value": "Paluu Juurille", "language": "fi"}, node_id="title", name="Song Title")
    notes_n = g.create_node(
        "text",
        {
            "role": "notes",
            "language": "fi",
            "value": (
                "Paluu Juurille (138 BPM, Bm->Dm->F->G / Em->C->G->D, 96 tahtia).\n"
                "Laajennettu suoraan Henrin alkuperäisestä 16 tahdin Acid 303 + Drums + Moog Lead -siemenestä!\n"
                "Kaari: 1. Juurille (Intro) -> 2. Henrin Siemen (A1) -> 3. Acid Overdrive (A2) -> "
                "4. Kosminen Tauko (Breakdown) -> 5. Rave Huipennus (Drop) -> 6. Paluu Hiljaisuuteen (Outro)."
            ),
        },
        node_id="notes",
        name="Song Notes",
    )
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)
    g.bind_tag("project.title", title_n.id)
    g.bind_tag("project.notes", notes_n.id)

    # ── Voices (Retro Subtractive & Acid WASM Rack!) ─────────────────────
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

    v_acid_deep = mk_voice(
        "v_acid_deep",
        "Acid 303 (Deep Sub Intro)",
        "gestate_acid_303_v1",
        {"wave": 0.0, "cutoff": 0.22, "resonance": 0.64, "env_mod": 0.56, "decay_knob": 0.36, "drive_knob": 0.30},
        "Deep hypnotic TB-303 intro bass",
        tail_sec=1.6,
    )
    v_acid_classic = mk_voice(
        "v_acid_classic",
        "Acid 303 (Henri's Classic)",
        "gestate_acid_303_v1",
        {"wave": 0.0, "cutoff": 0.34, "resonance": 0.80, "env_mod": 0.78, "decay_knob": 0.42, "drive_knob": 0.48},
        "Henri's classic squelching TB-303 bassline",
        tail_sec=1.6,
    )
    v_acid_rave = mk_voice(
        "v_acid_rave",
        "Acid 303 (Overdriven Rave)",
        "gestate_acid_303_v1",
        {"wave": 0.14, "cutoff": 0.42, "resonance": 0.88, "env_mod": 0.86, "decay_knob": 0.52, "drive_knob": 0.78},
        "Overdriven warehouse acid 303 climax",
        tail_sec=1.8,
    )
    v_acid_square = mk_voice(
        "v_acid_square",
        "Acid 303 (Hollow Square)",
        "gestate_acid_303_v1",
        {"wave": 1.0, "cutoff": 0.34, "resonance": 0.82, "env_mod": 0.80, "decay_knob": 0.34, "drive_knob": 0.48},
        "Rubbery hollow square-wave 303 counter-line",
        tail_sec=1.4,
    )
    v_moog_lead = mk_voice(
        "v_moog_lead",
        "Moog Lead (Henri's Theme)",
        "gestate_moog_sub_v1",
        {"wave": 0.78, "fat": 0.72, "cutoff": 0.62, "resonance": 0.54, "env_mod": 0.58, "shape": 0.52},
        "Henri's Classic Moog Lead",
        tail_sec=1.8,
    )
    v_moog_bass = mk_voice(
        "v_moog_bass",
        "Minimoog Fat Sub Bass",
        "gestate_moog_sub_v1",
        {"wave": 0.70, "fat": 0.88, "cutoff": 0.32, "resonance": 0.42, "env_mod": 0.68, "shape": 0.22},
        "Thick Minimoog sub-octave club bass",
        tail_sec=1.4,
    )
    v_roots_sine = mk_voice(
        "v_roots_sine",
        "Pure Roots Sine",
        "gestate_moog_sub_v1",
        {"wave": 0.0, "fat": 0.0, "cutoff": 0.92, "resonance": 0.04, "env_mod": 0.08, "shape": 0.50},
        "Pure back-to-roots single-oscillator sine synth",
        tail_sec=2.0,
    )
    v_raw_saw = mk_voice(
        "v_raw_saw",
        "Raw Roots Saw Lead",
        "gestate_moog_sub_v1",
        {"wave": 0.67, "fat": 0.28, "cutoff": 0.74, "resonance": 0.28, "env_mod": 0.44, "shape": 0.48},
        "Nostalgic raw analog sawtooth counter-lead",
        tail_sec=1.8,
    )
    v_polysaw = mk_voice(
        "v_polysaw",
        "Analog Polysaw (90s Rave)",
        "gestate_polysaw_v1",
        {"cutoff": 0.54, "resonance": 0.46, "detune": 0.42, "drive_amt": 0.20},
        "Lush 90s detuned analog polysaw chords & arps",
        tail_sec=1.6,
    )
    v_pad = mk_voice(
        "v_pad",
        "Cosmic Breakdown Pad",
        "gestate_stereopad_v1",
        {"brightness": 0.54, "detune_amt": 0.48, "spread_amt": 0.74, "reverb_mix": 0.48},
        "Wide euphoric breakdown pad",
        tail_sec=2.6,
    )
    v_drums = mk_voice(
        "v_drums",
        "Rave Drum Kit",
        "gestate_drums_v1",
        {},
        "Punchy 4-on-the-floor rave drums",
        tail_sec=1.2,
    )
    v_cymbals = mk_voice(
        "v_cymbals",
        "B20 Rave Cymbals",
        "gestate_cymbal_plate_v1",
        {"plate_bright": 0.68, "turbulence": 0.68, "decay_knob": 0.76},
        "Explosive B20 crash plates",
        tail_sec=3.2,
    )
    v_titanic_bell = mk_voice(
        "v_titanic_bell",
        "Titanic Ice Hull",
        "gestate_monolith_bell_v1",
        {"alloy": 0.86, "clang": 0.84, "grit": 0.72, "decay_knob": 0.92, "abyss": 0.68},
        "Freezing North Atlantic steel bulkhead clang & deep hull toll",
        tail_sec=6.5,
    )
    v_titanic_tear = mk_voice(
        "v_titanic_tear",
        "Titanic Hull Tear",
        "gestate_hull_tear_v1",
        {"tear": 0.62, "stress": 0.78, "shriek": 0.46, "swell": 0.68, "abyss": 0.72},
        "Wide stereo groaning & buckling steel ship hull under pressure",
        tail_sec=5.5,
    )

    # ── Phrases (Preserving Henri's Exact Seed Phrases!) ─────────────────
    def mk_ph(pid: str, name: str, bars: int, notes: list[dict[str, Any]]) -> str:
        return g.create_node("phrase", {"name": name, "length_bars": bars, "notes": notes}, node_id=pid, name=name).id

    p_acid_seed = mk_ph("p_acid_seed", "Henri Acid 303 (16b Seed)", 16, _accent_henri_acid(seed["acid_16bar"], hot=False))
    p_acid_hot = mk_ph("p_acid_hot", "Henri Acid 303 (16b Hot)", 16, _accent_henri_acid(seed["acid_16bar"], hot=True))
    p_acid_out = mk_ph("p_acid_outro", "Acid 303 Outro (8b)", 8, _accent_henri_acid([n for n in seed["acid_16bar"] if n["start_beat"] < 32.0], hot=False))
    p_acid_sq = mk_ph("p_acid_square", "Square Acid Counter (16b)", 16, _acid_square_counter_16bar())
    p_acid_bld = mk_ph("p_acid_build", "Acid Rave Buildup (8b)", 8, _acid_buildup_8bar())

    p_lead_seed = mk_ph("p_moog_lead_seed", "Henri Moog Lead (16b Seed)", 16, seed["moog_lead_16bar"])
    p_moog_sub = mk_ph("p_moog_sub", "Minimoog Sub Bass (16b)", 16, _minimoog_sub_bass_16bar())
    p_sine_in = mk_ph("p_sine_intro", "Pure Sine Intro (16b)", 16, _roots_sine_intro_16bar())
    p_sine_br = mk_ph("p_sine_break", "Pure Sine Breakdown (16b)", 16, _roots_sine_breakdown_16bar())
    p_sine_ou = mk_ph("p_sine_outro", "Pure Sine Outro (16b)", 16, _roots_sine_outro_16bar())
    p_saw_ant = mk_ph("p_saw_anthem", "Raw Saw Anthem (16b)", 16, _raw_saw_anthem_16bar())

    p_poly_in = mk_ph("p_polysaw_intro", "Polysaw Intro Swells (8b)", 8, [n for n in _polysaw_stabs_16bar() if n["start_beat"] < 32.0])
    p_poly_st = mk_ph("p_polysaw_stabs", "Polysaw Rave Stabs (16b)", 16, _polysaw_stabs_16bar())
    p_poly_ar = mk_ph("p_polysaw_arp", "Polysaw Breakdown Arp (16b)", 16, _polysaw_breakdown_arp_16bar())
    p_pad_br = mk_ph("p_pad_break", "Cosmic Breakdown Pad (16b)", 16, _pad_breakdown_16bar())

    p_drm_seed = mk_ph("p_drums_seed", "Henri Kick+Clap (16b Seed)", 16, seed["drums_16bar"])
    p_drm_out = mk_ph("p_drums_outro", "Kick+Clap Outro (8b)", 8, [n for n in seed["drums_16bar"] if n["start_beat"] < 32.0])
    p_drm_hats = mk_ph("p_drums_hats", "Intro Offbeat Hats (8b)", 8, _drums_intro_hats_8bar())
    p_drm_full = mk_ph("p_drums_rave", "Full Rave Drums (16b)", 16, _drums_rave_full_16bar())
    p_drm_roll = mk_ph("p_drums_roll", "Rave Snare Buildup (8b)", 8, _drums_buildup_roll_8bar())
    p_cym_16 = mk_ph("p_cymbals_16", "B20 Drop Crashes (16b)", 16, _cymbal_hits_16bar())

    p_tit_b_in = mk_ph("p_titanic_bell_intro", "Titanic Ice Hull Intro (16b)", 16, _titanic_hull_intro_16bar())
    p_tit_t_in = mk_ph("p_titanic_tear_intro", "Titanic Hull Tear Intro (16b)", 16, _titanic_tear_intro_16bar())
    p_tit_drop = mk_ph("p_titanic_drop_toll", "Titanic Drop Toll (4b)", 4, _titanic_drop_toll_4bar())
    p_tit_b_br = mk_ph("p_titanic_bell_break", "Titanic Hull Breakdown (16b)", 16, _titanic_breakdown_bell_16bar())
    p_tit_t_br = mk_ph("p_titanic_tear_break", "Titanic Tear Breakdown (16b)", 16, _titanic_breakdown_tear_16bar())
    p_tit_b_ou = mk_ph("p_titanic_bell_outro", "Titanic Hull Outro (16b)", 16, _titanic_outro_bell_16bar())
    p_tit_t_ou = mk_ph("p_titanic_tear_outro", "Titanic Tear Outro (16b)", 16, _titanic_outro_tear_16bar())

    # ── Render All Takes ─────────────────────────────────────────────────
    def r_take(pid: str, vid: str, seed_i: int) -> str:
        eid = "wasm_synth" if render else "guide_synth"
        return runner.render_realization(g, pid, vid, engine_id=eid, seed=seed_i).node.id

    print("[paluu_juurille] Rendering 29 retro subtractive, acid & Titanic Hull WASM takes...", flush=True)
    r_acid_in = r_take(p_acid_seed, v_acid_deep, 101)
    r_acid_a1 = r_take(p_acid_seed, v_acid_classic, 102)
    r_acid_a2 = r_take(p_acid_hot, v_acid_rave, 103)
    r_acid_sq = r_take(p_acid_sq, v_acid_square, 104)
    r_acid_bl = r_take(p_acid_bld, v_acid_rave, 105)
    r_acid_ou = r_take(p_acid_out, v_acid_deep, 106)

    r_lead_a1 = r_take(p_lead_seed, v_moog_lead, 201)
    r_sub_16 = r_take(p_moog_sub, v_moog_bass, 202)
    r_sine_in = r_take(p_sine_in, v_roots_sine, 301)
    r_sine_br = r_take(p_sine_br, v_roots_sine, 302)
    r_sine_ou = r_take(p_sine_ou, v_roots_sine, 303)
    r_saw_ant = r_take(p_saw_ant, v_raw_saw, 304)

    r_poly_in = r_take(p_poly_in, v_polysaw, 400)
    r_poly_st = r_take(p_poly_st, v_polysaw, 401)
    r_poly_ar = r_take(p_poly_ar, v_polysaw, 402)
    r_pad_br = r_take(p_pad_br, v_pad, 403)

    r_drm_sd = r_take(p_drm_seed, v_drums, 501)
    r_drm_ht = r_take(p_drm_hats, v_drums, 502)
    r_drm_fl = r_take(p_drm_full, v_drums, 503)
    r_drm_rl = r_take(p_drm_roll, v_drums, 504)
    r_drm_ou = r_take(p_drm_out, v_drums, 505)
    r_cym_16 = r_take(p_cym_16, v_cymbals, 601)

    r_tit_b_in = r_take(p_tit_b_in, v_titanic_bell, 701)
    r_tit_t_in = r_take(p_tit_t_in, v_titanic_tear, 702)
    r_tit_drop = r_take(p_tit_drop, v_titanic_bell, 703)
    r_tit_b_br = r_take(p_tit_b_br, v_titanic_bell, 704)
    r_tit_t_br = r_take(p_tit_t_br, v_titanic_tear, 705)
    r_tit_b_ou = r_take(p_tit_b_ou, v_titanic_bell, 706)
    r_tit_t_ou = r_take(p_tit_t_ou, v_titanic_tear, 707)

    if render:
        engines["wasm_synth"].close()  # type: ignore[attr-defined]

    # ── Club-Ready Retro Rave Studio Mixer with WASM FX ──────────────────
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, name=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, name=lbl).id

    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Rave Hall Send",
            "channel_key": "rave_hall",
            "gain_node_id": _dec(-3.5, "dB", "Rave Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Rave Hall Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 220},
                    {
                        "type": "wasm_fx",
                        "enabled": True,
                        "cartridge_id": "gestate_shimmer_reverb_v1",
                        "knobs": {"wet": 0.90, "decay": 0.72, "shimmer": 0.20, "tone": 0.56},
                    },
                ],
                "custom",
                "Rave Hall FX",
            ),
        },
        node_id="ch_hall",
        name="Rave Hall Send",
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

    ch_acid_main = mk_ch("ch_acid_main", "acid_main", "Acid 303 Main", -2.2, -0.08, 0.14, [
        {"type": "hpf", "enabled": True, "freq_hz": 34},
        {"type": "eq3", "enabled": True, "low_db": 1.2, "mid_db": 0.8, "high_db": 0.6},
    ])
    ch_acid_sq = mk_ch("ch_acid_sq", "acid_sq", "Square 303 Arp", -6.2, 0.24, 0.22, [
        {"type": "hpf", "enabled": True, "freq_hz": 170},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.8, "high_db": 0.8},
    ])
    ch_moog_lead = mk_ch("ch_moog_lead", "moog_lead", "Moog Lead", -1.8, 0.06, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 1.2, "high_db": 1.0},
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_tapeloop_v1",
            "knobs": {"wet": 0.24, "time": 0.44, "decay": 0.48, "chalk": 0.28},
        },
    ])
    ch_roots = mk_ch("ch_roots", "roots", "Roots Sine & Saw", -4.4, -0.18, 0.38, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 0.4, "high_db": 0.6},
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_tape_chorus_v1",
            "knobs": {"wet": 0.34, "rate": 0.42, "depth": 0.46, "feedback": 0.18},
        },
    ])
    ch_moog_bass = mk_ch("ch_moog_bass", "moog_bass", "Minimoog Sub", -4.5, 0.0, 0.04, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.8, "mid_db": -2.5, "high_db": -3.0},
    ])
    ch_polysaw = mk_ch("ch_polysaw", "polysaw", "Analog Polysaw", -7.2, 0.14, 0.32, [
        {"type": "hpf", "enabled": True, "freq_hz": 190},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -1.6, "high_db": 0.8},
    ])
    ch_pad = mk_ch("ch_pad", "pad", "Cosmic Pad", -6.5, 0.0, 0.40, [
        {"type": "hpf", "enabled": True, "freq_hz": 160},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -1.5, "high_db": 0.8},
    ])
    ch_drums = mk_ch("ch_drums", "drums", "Rave Drums", -1.2, 0.0, 0.12, [
        {"type": "hpf", "enabled": True, "freq_hz": 32},
        {"type": "eq3", "enabled": True, "low_db": 1.4, "mid_db": -1.2, "high_db": 1.0},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.8, "attack_ms": 8.0, "release_ms": 110.0},
    ])
    ch_cymbals = mk_ch("ch_cymbals", "cymbals", "B20 Cymbals", -9.5, 0.20, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 420},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -1.0, "high_db": 0.8},
    ])
    ch_titanic_bell = mk_ch("ch_titanic_bell", "titanic_bell", "Titanic Ice Hull", -8.2, -0.10, 0.48, [
        {"type": "hpf", "enabled": True, "freq_hz": 48},
        {"type": "eq3", "enabled": True, "low_db": -0.5, "mid_db": -2.0, "high_db": 1.4},
    ])
    ch_titanic_tear = mk_ch("ch_titanic_tear", "titanic_tear", "Titanic Hull Tear", -10.8, 0.0, 0.50, [
        {"type": "hpf", "enabled": True, "freq_hz": 110},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -1.5, "high_db": 1.2},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Paluu Juurille Master",
            "channel_ids": [
                ch_acid_main,
                ch_acid_sq,
                ch_moog_lead,
                ch_roots,
                ch_moog_bass,
                ch_polysaw,
                ch_pad,
                ch_drums,
                ch_cymbals,
                ch_titanic_bell,
                ch_titanic_tear,
                ch_hall,
            ],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-13.0, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx(
                [{"type": "limiter", "enabled": True, "ceiling_db": -1.0}],
                "master",
                "Master Limiter",
            ),
        },
        node_id="mix_master",
        name="Paluu Juurille Master",
    )
    g.bind_tag("project.master", "mix_master")

    # Smooth latched outro fade on Bars 89..96 (beats 352..384)
    g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": 0.0, "value": 0.0, "interp": "linear"},
                {"beat": 14.0, "value": -2.0, "interp": "linear"},
                {"beat": 24.0, "value": -10.0, "interp": "linear"},
                {"beat": 32.0, "value": -32.0, "interp": "linear"},
            ],
        },
        node_id="curve_outro",
        name="Outro Fade",
    )

    # ── 96-Bar Full Rave / Subtractive Arrangement (384 beats @ 138 BPM ≈ 2:47) ──
    g.create_node(
        "track",
        {
            "name": "Paluu Juurille",
            "length_bars": 96,
            "markers": [
                {"beat": 0, "label": "1. Juurille (Intro)", "color": "#38BDF8"},
                {"beat": 64, "label": "2. Henrin Siemen (A1)", "color": "#F59E0B"},
                {"beat": 128, "label": "3. Acid Overdrive (A2)", "color": "#FB7185"},
                {"beat": 192, "label": "4. Kosminen Tauko (B-osa)", "color": "#A78BFA"},
                {"beat": 256, "label": "5. Rave Huipennus (Drop)", "color": "#34D399"},
                {"beat": 320, "label": "6. Paluu Hiljaisuuteen (Outro)", "color": "#94A3B8"},
            ],
            "lanes": [
                {"lane_id": "lane_moog_lead", "label": "Moog Lead (Seed)", "default_channel": "moog_lead"},
                {"lane_id": "lane_roots", "label": "Roots Sine & Saw", "default_channel": "roots"},
                {"lane_id": "lane_polysaw", "label": "Analog Polysaw", "default_channel": "polysaw"},
                {"lane_id": "lane_pad", "label": "Cosmic Pad", "default_channel": "pad"},
                {"lane_id": "lane_acid_main", "label": "Acid 303 Main", "default_channel": "acid_main"},
                {"lane_id": "lane_acid_sq", "label": "Square 303 Arp", "default_channel": "acid_sq"},
                {"lane_id": "lane_moog_bass", "label": "Minimoog Sub", "default_channel": "moog_bass"},
                {"lane_id": "lane_drums", "label": "Rave Drums", "default_channel": "drums"},
                {"lane_id": "lane_cymbals", "label": "B20 Cymbals", "default_channel": "cymbals"},
                {"lane_id": "lane_titanic_bell", "label": "Titanic Ice Hull", "default_channel": "titanic_bell"},
                {"lane_id": "lane_titanic_tear", "label": "Titanic Hull Tear", "default_channel": "titanic_tear"},
                {"lane_id": "lane_auto", "label": "Master Automation", "default_channel": "master"},
            ],
            "clips": [
                # === ACT I: 1. Juurille (Intro, Bars 1..16, beats 0..64) ===
                {"clip_id": "a1_tit_bell", "source_node_id": r_tit_b_in, "start_beat": 0.0, "lane_id": "lane_titanic_bell", "channel": "titanic_bell", "gain_db": 0.4},
                {"clip_id": "a1_tit_tear", "source_node_id": r_tit_t_in, "start_beat": 0.0, "lane_id": "lane_titanic_tear", "channel": "titanic_tear", "gain_db": 0.0, "fade_in_sec": 0.35},
                {"clip_id": "a1_acid", "source_node_id": r_acid_in, "start_beat": 0.0, "lane_id": "lane_acid_main", "channel": "acid_main", "fade_in_sec": 0.4},
                {"clip_id": "a1_drm", "source_node_id": r_drm_sd, "start_beat": 0.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "a1_sine", "source_node_id": r_sine_in, "start_beat": 0.0, "lane_id": "lane_roots", "channel": "roots"},
                {"clip_id": "a1_hats", "source_node_id": r_drm_ht, "start_beat": 32.0, "lane_id": "lane_drums", "channel": "drums", "gain_db": -1.5},
                {"clip_id": "a1_poly", "source_node_id": r_poly_in, "start_beat": 32.0, "lane_id": "lane_polysaw", "channel": "polysaw", "gain_db": -2.5, "fade_in_sec": 0.6},

                # === ACT II: 2. Henrin Siemen (Main A1, Bars 17..32, beats 64..128) ===
                {"clip_id": "a2_tit_drop", "source_node_id": r_tit_drop, "start_beat": 64.0, "lane_id": "lane_titanic_bell", "channel": "titanic_bell", "gain_db": 1.5},
                {"clip_id": "a2_acid", "source_node_id": r_acid_a1, "start_beat": 64.0, "lane_id": "lane_acid_main", "channel": "acid_main"},
                {"clip_id": "a2_lead", "source_node_id": r_lead_a1, "start_beat": 64.0, "lane_id": "lane_moog_lead", "channel": "moog_lead"},
                {"clip_id": "a2_sub", "source_node_id": r_sub_16, "start_beat": 64.0, "lane_id": "lane_moog_bass", "channel": "moog_bass"},
                {"clip_id": "a2_drm", "source_node_id": r_drm_fl, "start_beat": 64.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "a2_cym", "source_node_id": r_cym_16, "start_beat": 64.0, "lane_id": "lane_cymbals", "channel": "cymbals"},

                # === ACT III: 3. Acid Overdrive (Main A2, Bars 33..48, beats 128..192) ===
                {"clip_id": "a3_acid", "source_node_id": r_acid_a2, "start_beat": 128.0, "lane_id": "lane_acid_main", "channel": "acid_main"},
                {"clip_id": "a3_acsq", "source_node_id": r_acid_sq, "start_beat": 128.0, "lane_id": "lane_acid_sq", "channel": "acid_sq"},
                {"clip_id": "a3_saw", "source_node_id": r_saw_ant, "start_beat": 128.0, "lane_id": "lane_roots", "channel": "roots", "gain_db": 1.2},
                {"clip_id": "a3_poly", "source_node_id": r_poly_st, "start_beat": 128.0, "lane_id": "lane_polysaw", "channel": "polysaw"},
                {"clip_id": "a3_sub", "source_node_id": r_sub_16, "start_beat": 128.0, "lane_id": "lane_moog_bass", "channel": "moog_bass"},
                {"clip_id": "a3_drm", "source_node_id": r_drm_fl, "start_beat": 128.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "a3_cym", "source_node_id": r_cym_16, "start_beat": 128.0, "lane_id": "lane_cymbals", "channel": "cymbals"},

                # === ACT IV: 4. Kosminen Tauko (Breakdown / B-osa, Bars 49..64, beats 192..256) ===
                # Drums & main bass drop out completely -> pure floating Pure Sine + Pad + Arp + Titanic Hull abyss -> Buildup Roll!
                {"clip_id": "a4_tit_bell", "source_node_id": r_tit_b_br, "start_beat": 192.0, "lane_id": "lane_titanic_bell", "channel": "titanic_bell", "gain_db": -0.5},
                {"clip_id": "a4_tit_tear", "source_node_id": r_tit_t_br, "start_beat": 192.0, "lane_id": "lane_titanic_tear", "channel": "titanic_tear", "gain_db": -1.0, "fade_in_sec": 0.5},
                {"clip_id": "a4_sine", "source_node_id": r_sine_br, "start_beat": 192.0, "lane_id": "lane_roots", "channel": "roots", "gain_db": 1.8},
                {"clip_id": "a4_arp", "source_node_id": r_poly_ar, "start_beat": 192.0, "lane_id": "lane_polysaw", "channel": "polysaw", "gain_db": 1.0},
                {"clip_id": "a4_pad", "source_node_id": r_pad_br, "start_beat": 192.0, "lane_id": "lane_pad", "channel": "pad", "fade_in_sec": 0.6},
                {"clip_id": "a4_acbl", "source_node_id": r_acid_bl, "start_beat": 224.0, "lane_id": "lane_acid_main", "channel": "acid_main", "fade_in_sec": 0.8},
                {"clip_id": "a4_roll", "source_node_id": r_drm_rl, "start_beat": 224.0, "lane_id": "lane_drums", "channel": "drums"},

                # === ACT V: 5. Rave Huipennus (Final Drop, Bars 65..80, beats 256..320) ===
                {"clip_id": "a5_tit_drop", "source_node_id": r_tit_drop, "start_beat": 256.0, "lane_id": "lane_titanic_bell", "channel": "titanic_bell", "gain_db": 2.0},
                {"clip_id": "a5_acid", "source_node_id": r_acid_a2, "start_beat": 256.0, "lane_id": "lane_acid_main", "channel": "acid_main", "gain_db": 0.5},
                {"clip_id": "a5_acsq", "source_node_id": r_acid_sq, "start_beat": 256.0, "lane_id": "lane_acid_sq", "channel": "acid_sq"},
                {"clip_id": "a5_lead", "source_node_id": r_lead_a1, "start_beat": 256.0, "lane_id": "lane_moog_lead", "channel": "moog_lead", "gain_db": 1.0},
                {"clip_id": "a5_poly", "source_node_id": r_poly_st, "start_beat": 256.0, "lane_id": "lane_polysaw", "channel": "polysaw"},
                {"clip_id": "a5_sub", "source_node_id": r_sub_16, "start_beat": 256.0, "lane_id": "lane_moog_bass", "channel": "moog_bass"},
                {"clip_id": "a5_drm", "source_node_id": r_drm_fl, "start_beat": 256.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "a5_cym", "source_node_id": r_cym_16, "start_beat": 256.0, "lane_id": "lane_cymbals", "channel": "cymbals"},

                # === ACT VI: 6. Paluu Hiljaisuuteen (Outro, Bars 81..96, beats 320..384) ===
                {"clip_id": "a6_tit_bell", "source_node_id": r_tit_b_ou, "start_beat": 320.0, "lane_id": "lane_titanic_bell", "channel": "titanic_bell", "gain_db": 0.0, "fade_out_sec": 3.2},
                {"clip_id": "a6_tit_tear", "source_node_id": r_tit_t_ou, "start_beat": 320.0, "lane_id": "lane_titanic_tear", "channel": "titanic_tear", "gain_db": -0.5, "fade_out_sec": 3.4},
                {"clip_id": "a6_acid1", "source_node_id": r_acid_ou, "start_beat": 320.0, "lane_id": "lane_acid_main", "channel": "acid_main"},
                {"clip_id": "a6_acid2", "source_node_id": r_acid_ou, "start_beat": 352.0, "lane_id": "lane_acid_main", "channel": "acid_main", "gain_db": -2.5, "fade_out_sec": 3.0},
                {"clip_id": "a6_drm", "source_node_id": r_drm_ou, "start_beat": 320.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "a6_sine", "source_node_id": r_sine_ou, "start_beat": 320.0, "lane_id": "lane_roots", "channel": "roots", "fade_out_sec": 3.0},
            ],
            "automations": [
                {
                    "auto_id": "auto_outro",
                    "curve_node_id": "curve_outro",
                    "channel": "master",
                    "param": "gain_db",
                    "start_beat": 352.0,
                    "duration_beats": 32.0,
                    "lane_id": "lane_auto",
                },
            ],
        },
        node_id="track_song",
        name="Paluu Juurille",
        metadata={"active": True},
    )
    g.bind_tag("project.arrangement", "track_song")

    master_wav: str | None = None
    if bounce:
        print("[paluu_juurille] Bouncing Paluu Juurille Master WAV...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "paluu_juurille_master.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)
        print(f"[paluu_juurille] Saved master WAV: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB)", flush=True)

    g.save_json(out_dir / "studio.json")
    print(f"[paluu_juurille] Saved project: {out_dir / 'studio.json'} ({len(g.nodes())} nodes)", flush=True)
    return {"studio_json": str(out_dir / "studio.json"), "master_wav": master_wav}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Expand Henri's paluu_juurille seed into a full 96-bar track.")
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args(argv)
    build_paluu_juurille(args.out_dir, render=args.render, bounce=args.bounce)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
