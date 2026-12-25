#!/usr/bin/env python3
"""Generate *"Kirjokannen Kaiku"* — the 36-bar (~3:00) title track in 5/4 Kalevala runo-meter (`60 BPM`).

Unites the sound-worlds of *Pajan Kaiku* (Leslie+Shimmer Violin, Bowed Cello, Iron Anvil, Sleigh Bells,
Hammer Steel, Chalk Bow + Tape Memory) and *Vinoa Valoa* (microtonal `7-Limit Harmonic` + `Pelog 7` star-chimes,
sparse unique glowing chords, `-10c` detuned cathedral choir, Tape Chorus & Shimmer Abyss) into a single
4-Act mythic Kalevala piece resolving from D minor into a luminous Picardy D-major star-chord.

Usage:
  python3 tools/songs/generate_kirjokannen_kaiku.py ~/super-studio-projects/kirjokannen_kaiku --render --bounce
"""
from __future__ import annotations

import argparse
from decimal import Decimal
from pathlib import Path
import shutil
import sys
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import ProvenanceGraph
from core.tuning import tuning_from_spec
from engine.audio_io import read_audio_file, write_audio_file
from engine.project_io import record_recent_project
from engine.protocol import GuideSynthEngine
from engine.runner import StudioRunner
from engine.stem_engine import StemSynthEngine
from engine.store import AudioBlobStore
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("60")
TIME_SIG = "5/4"
KEY = "D minor"
TOTAL_BARS = 36  # 36 * 5 beats = 180 beats = 3:00 @ 60 BPM


def _nt(sb: float, dur: float, pitch: int, vel: int = 86, shells: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    if shells:
        d["shells"] = shells
    return d


def _vib(depth: float = 30.0, rate: float = 5.2, delay: float = 0.22) -> dict[str, Any]:
    return {"type": "vibrato", "depth_cents": depth, "rate_hz": rate, "delay_frac": delay}


def _tuning_spec(preset: str, *, root_midi: int = 62, a4_hz: float = 436.0) -> dict[str, Any]:
    t = tuning_from_spec({"preset": preset, "root_midi": root_midi, "a4_hz": a4_hz})
    assert t is not None
    return t.to_spec()


def _rolled_chords(chord_defs: list[tuple[float, list[int], float, int]]) -> list[dict[str, Any]]:
    """Build gently rolled microtonal EPiano chords with subtle vibrato glow on one inner voice."""
    out: list[dict[str, Any]] = []
    for idx, (b0, pitches, dur, bvel) in enumerate(chord_defs):
        for ni, p in enumerate(pitches):
            roll = ni * 0.10
            vel = max(38, min(92, bvel + ((ni % 2) * 4 - 2)))
            sh = [{"type": "vibrato", "depth_cents": 15.0 + (idx % 3) * 3.0, "rate_hz": 3.4, "delay_frac": 0.28}] if ni == (idx % len(pitches)) else None
            out.append(_nt(b0 + roll, max(3.5, dur - roll), p, vel, sh))
    return out


# ── Composition (5/4 Kalevala Runo-Meter: 5 beats/bar = 5.0 s/bar @ 60 BPM) ──

def _epiano_act1() -> list[dict[str, Any]]:
    """Act I (8 bars = 40 beats): 4 unique sparse 7-Limit Harmonic chords."""
    return _rolled_chords([
        (0.0,  [50, 57, 62, 64, 69], 6.5, 62),  # Dm(add9)
        (10.0, [46, 53, 62, 64, 69], 6.5, 58),  # Bbmaj7#11
        (20.0, [48, 55, 62, 67, 72], 6.5, 60),  # C(add9)
        (30.0, [45, 52, 61, 67, 70], 7.0, 58),  # A7(b9) septimal shimmer!
    ])


def _epiano_act2() -> list[dict[str, Any]]:
    """Act II (8 bars = 40 beats): Supporting unique voicings under Ilmarisen Viulu."""
    return _rolled_chords([
        (0.0,  [50, 57, 65, 69],     6.0, 56),  # Dm
        (10.0, [46, 58, 62, 69],     6.0, 54),  # Bbmaj7
        (20.0, [43, 55, 62, 65, 70], 6.0, 56),  # Gm9
        (30.0, [45, 55, 61, 64, 69], 6.5, 58),  # A7(add13)
    ])


def _epiano_act3_b() -> list[dict[str, Any]]:
    """Act III B-Section (8 bars = 40 beats): Luminous F -> C -> Gm -> A7 sky chords."""
    return _rolled_chords([
        (0.0,  [53, 60, 64, 67, 72], 6.5, 60),  # Fmaj9
        (10.0, [48, 55, 60, 64, 69], 6.5, 58),  # C6
        (20.0, [43, 53, 58, 62, 67], 6.5, 56),  # Gm7
        (30.0, [45, 52, 57, 61, 67], 7.0, 60),  # A7
    ])


def _epiano_act4_outro() -> list[dict[str, Any]]:
    """Act IV + Outro (12 bars = 60 beats): Climax chords dissolving into Picardy D-major star-chord!"""
    return _rolled_chords([
        (0.0,  [50, 57, 62, 65, 72], 6.5, 62),  # Dm7
        (10.0, [46, 53, 60, 65, 70], 6.0, 58),  # Bb(add9)
        (20.0, [45, 52, 61, 64, 73], 6.0, 60),  # A(add9)
        # Beat 30 (Bar 31, global beat 150): Final radiant Picardy D-major9 Kirjokansi beacon!
        (30.0, [38, 50, 57, 62, 66, 69, 76], 9.5, 58),
    ])


def _violin_act2() -> list[dict[str, Any]]:
    """Act II (8 bars = 40 beats): 5/4 Kalevala runo-melody (3+2 sway) in D minor."""
    return [
        # Bar 1 (0..5)
        _nt(0.0,  2.5, 74, 94, [_vib(32.0, 5.2, 0.25)]),  # D5
        _nt(2.5,  0.5, 76, 88),                           # E5
        _nt(3.0,  2.0, 77, 96, [_vib(34.0, 5.4, 0.2)]),   # F5
        # Bar 2 (5..10)
        _nt(5.0,  1.5, 76, 90),                           # E5
        _nt(6.5,  1.5, 74, 88),                           # D5
        _nt(8.0,  2.0, 69, 92, [_vib(34.0, 5.0, 0.2)]),   # A4
        # Bar 3 (10..15)
        _nt(10.0, 2.0, 70, 94, [_vib(36.0, 5.4, 0.2)]),   # Bb4 (echoes Pajan Kaiku!)
        _nt(12.0, 1.0, 69, 88),                           # A4
        _nt(13.0, 2.0, 67, 86, [_vib(30.0, 5.0, 0.25)]),  # G4
        # Bar 4 (15..20)
        _nt(15.0, 2.5, 69, 90, [_vib(32.0, 5.2, 0.25)]),  # A4
        _nt(17.5, 2.5, 73, 96, [_vib(38.0, 5.6, 0.2)]),   # C#5
        # Bar 5 (20..25)
        _nt(20.0, 2.0, 74, 96, [_vib(34.0, 5.4, 0.2)]),   # D5
        _nt(22.0, 1.0, 77, 94),                           # F5
        _nt(23.0, 2.0, 81, 98, [_vib(36.0, 5.6, 0.2)]),   # A5 (soaring!)
        # Bar 6 (25..30)
        _nt(25.0, 1.5, 79, 94),                           # G5
        _nt(26.5, 1.5, 77, 90),                           # F5
        _nt(28.0, 2.0, 76, 90, [_vib(32.0, 5.2, 0.2)]),   # E5
        # Bar 7 (30..35)
        _nt(30.0, 2.0, 74, 92, [_vib(32.0, 5.2, 0.2)]),   # D5
        _nt(32.0, 1.0, 72, 88),                           # C5
        _nt(33.0, 2.0, 70, 88, [_vib(34.0, 5.0, 0.2)]),   # Bb4
        # Bar 8 (35..40)
        _nt(35.0, 1.5, 69, 90),                           # A4
        _nt(36.5, 1.5, 73, 96, [_vib(38.0, 5.6, 0.2)]),   # C#5
        _nt(38.0, 2.0, 74, 94, [_vib(34.0, 5.2, 0.25)]),  # D5
    ]


def _violin_act3_b() -> list[dict[str, Any]]:
    """Act III B-Section (8 bars = 40 beats): Weightless soaring theme over F -> C -> Gm -> A7."""
    return [
        _nt(0.0,  2.5, 81, 90, [_vib(30.0, 5.0, 0.25)]),  # A5
        _nt(2.5,  2.5, 79, 86, [_vib(28.0, 4.8, 0.25)]),  # G5
        _nt(5.0,  3.5, 77, 88, [_vib(30.0, 5.0, 0.25)]),  # F5
        _nt(10.0, 2.5, 79, 88, [_vib(30.0, 5.0, 0.25)]),  # G5
        _nt(12.5, 2.5, 76, 84),                           # E5
        _nt(15.0, 3.5, 72, 86, [_vib(30.0, 4.8, 0.25)]),  # C5
        _nt(20.0, 2.5, 74, 90, [_vib(32.0, 5.2, 0.25)]),  # D5
        _nt(22.5, 2.5, 77, 88),                           # F5
        _nt(25.0, 3.5, 70, 86, [_vib(34.0, 5.0, 0.25)]),  # Bb4
        _nt(30.0, 2.5, 76, 92, [_vib(34.0, 5.4, 0.2)]),   # E5
        _nt(32.5, 2.5, 73, 96, [_vib(38.0, 5.6, 0.2)]),   # C#5
        _nt(35.0, 3.5, 69, 90, [_vib(32.0, 5.0, 0.25)]),  # A4
    ]


def _violin_act4() -> list[dict[str, Any]]:
    """Act IV Climax Reprise (6 bars = 30 beats): Soaring Kalevala climax landing on final luminous D5."""
    return [
        _nt(0.0,  2.0, 74, 96, [_vib(34.0, 5.4, 0.2)]),   # D5
        _nt(2.0,  1.0, 77, 94),                           # F5
        _nt(3.0,  2.0, 81, 100, [_vib(38.0, 5.6, 0.2)]),  # A5
        _nt(5.0,  2.0, 79, 96),                           # G5
        _nt(7.0,  1.0, 77, 92),                           # F5
        _nt(8.0,  2.0, 76, 92, [_vib(34.0, 5.2, 0.2)]),   # E5
        _nt(10.0, 2.5, 70, 96, [_vib(36.0, 5.6, 0.2)]),   # Bb4 (Pajan Kaiku echo!)
        _nt(12.5, 2.5, 69, 92, [_vib(34.0, 5.2, 0.2)]),   # A4
        _nt(15.0, 2.5, 74, 98, [_vib(36.0, 5.6, 0.2)]),   # D5
        _nt(17.5, 2.5, 73, 96, [_vib(38.0, 5.6, 0.2)]),   # C#5
        _nt(20.0, 7.0, 74, 92, [_vib(32.0, 4.8, 0.3)]),   # D5 radiant sustained resolution
    ]


def _cello_act2() -> list[dict[str, Any]]:
    return [
        _nt(0.0,  8.5, 38, 86, [_vib(18.0, 4.4, 0.3)]),   # D2
        _nt(10.0, 8.5, 34, 84, [_vib(18.0, 4.2, 0.3)]),   # Bb1
        _nt(20.0, 8.5, 43, 84, [_vib(20.0, 4.4, 0.3)]),   # G2
        _nt(30.0, 8.5, 45, 88, [_vib(22.0, 4.6, 0.3)]),   # A2
    ]


def _cello_act3_b() -> list[dict[str, Any]]:
    return [
        _nt(0.0,  8.5, 41, 82, [_vib(16.0, 4.2, 0.3)]),   # F2
        _nt(10.0, 8.5, 36, 82, [_vib(16.0, 4.0, 0.3)]),   # C2
        _nt(20.0, 8.5, 43, 82, [_vib(18.0, 4.2, 0.3)]),   # G2
        _nt(30.0, 8.5, 45, 86, [_vib(22.0, 4.6, 0.3)]),   # A2
    ]


def _cello_act4() -> list[dict[str, Any]]:
    return [
        _nt(0.0,  8.5, 38, 90, [_vib(20.0, 4.5, 0.3)]),   # D2
        _nt(10.0, 8.5, 34, 86, [_vib(18.0, 4.2, 0.3)]),   # Bb1
        _nt(20.0, 8.5, 38, 84, [_vib(16.0, 4.0, 0.35)]),  # D2 grounding home
    ]


def _choir_act3_b() -> list[dict[str, Any]]:
    """Tähtikuoro (8 bars = 40 beats): Luminous open cathedral voicings over F -> C -> Gm -> A7."""
    return [
        # F (F3, C4, A4)
        _nt(0.5,  8.5, 53, 58), _nt(0.5,  8.5, 60, 56), _nt(0.5,  8.5, 69, 52),
        # C (E3, C4, G4)
        _nt(10.5, 8.5, 52, 58), _nt(10.5, 8.5, 60, 56), _nt(10.5, 8.5, 67, 52),
        # Gm (G3, D4, Bb4)
        _nt(20.5, 8.5, 55, 58), _nt(20.5, 8.5, 62, 56), _nt(20.5, 8.5, 70, 52),
        # A7 (E3, A3, C#4, G4)
        _nt(30.5, 8.5, 52, 60), _nt(30.5, 8.5, 57, 58), _nt(30.5, 8.5, 61, 56), _nt(30.5, 8.5, 67, 50),
    ]


def _choir_act4_picardy() -> list[dict[str, Any]]:
    """Tähtikuoro Act IV + Picardy Outro (12 bars = 60 beats)."""
    return [
        # Dm halo (D3, A3, F4)
        _nt(0.5,  8.5, 50, 56), _nt(0.5,  8.5, 57, 54), _nt(0.5,  8.5, 65, 50),
        # Bb halo (F3, Bb3, D4)
        _nt(10.5, 8.0, 53, 54), _nt(10.5, 8.0, 58, 52), _nt(10.5, 8.0, 62, 48),
        # Final radiant Picardy D-major hush (D3, A3, F#4) blooming at Beat 30.5 (Bar 31)!
        _nt(30.5, 11.0, 50, 52), _nt(30.5, 11.0, 57, 50), _nt(30.5, 11.0, 66, 46),
    ]


def _alasin_notes() -> list[dict[str, Any]]:
    """Colossal distant iron-and-gold anvil tolls across 36 bars (180 beats)."""
    hits = [
        (0.0,   26, 86),   # Act I lone opening toll (D1)
        (40.0,  26, 94),   # Act II D1
        (50.0,  34, 88),   # Act II Bb1
        (60.0,  31, 88),   # Act II G1
        (70.0,  33, 92),   # Act II A1
        # Act III silent for 4 bars -> B-section breath!
        (120.0, 26, 98),   # Act IV Climax D1
        (130.0, 34, 92),   # Act IV Bb1
        (140.0, 33, 94),   # Act IV A1
        (150.0, 26, 88),   # Final Picardy beacon toll (D1)
    ]
    return [_nt(b, 5.5, p, v) for b, p, v in hits]


def _kulkuset_sparks() -> list[dict[str, Any]]:
    """Subtle winter sleigh-bell sparks feeding the Chalk Bow + Tape Memory channel."""
    bursts = [15.0, 45.0, 65.0, 105.0, 125.0, 145.0]
    out: list[dict[str, Any]] = []
    for b0 in bursts:
        for k in range(5):
            out.append(_nt(b0 + k * 0.2, 0.2, 84 if k in (0, 4) else 83, 74 if k == 0 else 60))
    return out


def _vasara_hits() -> list[dict[str, Any]]:
    """Ceremonial hammer-steel strikes (echoing Pajan Kaiku's signature forge motif)."""
    hits = [55.0, 75.0, 110.0, 135.0, 155.0]
    out: list[dict[str, Any]] = []
    for b0 in hits:
        out.append(_nt(b0, 0.5, 70, 86))
        out.append(_nt(b0 + 0.5, 0.5, 70, 76))
    return out


def _pelog_star_bells() -> list[dict[str, Any]]:
    """Fragile Pelog-7 bronze star-chimes glittering like the colored facets of the Kirjokansi."""
    hits = [
        (6.5,   74, 46),
        (24.5,  77, 44),
        (36.5,  72, 42),
        (86.5,  79, 46),
        (102.5, 76, 44),
        (116.5, 74, 44),
        (157.0, 79, 44),
        (164.0, 74, 40),
    ]
    return [_nt(b, 4.0, p, v) for b, p, v in hits]


def build_project(project_dir: Path, *, render: bool = False, bounce: bool = False) -> Path:
    project_dir = project_dir.expanduser().resolve()
    if project_dir.exists():
        shutil.rmtree(project_dir)
    project_dir.mkdir(parents=True, exist_ok=True)
    audio_dir = project_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    g = ProvenanceGraph()
    bpm_n = g.create_node("decimal", {"value": BPM, "unit": "bpm"}, name="Tempo (BPM)", label="Tempo (BPM)", node_id="bpm")
    key_n = g.create_node("text", {"value": KEY, "language": "", "role": "key"}, name="Song Key", label="Song Key", node_id="key")
    title_n = g.create_node("text", {"value": "Kirjokannen Kaiku", "language": "fi", "role": "title"}, name="Song Title", label="Kirjokannen Kaiku", node_id="title")
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)
    g.bind_tag("project.title", title_n.id)

    # Project-wide tuning: 7-Limit Harmonic (`harmonic7`, root=D4, A4=436 Hz)
    proj_tuning = _tuning_spec("harmonic7", root_midi=62, a4_hz=436.0)
    tune_n = g.create_node(
        "text",
        {"value": "7-Limit Harmonic (Root D4, A4=436 Hz)", "role": "tuning"},
        name="Project Tuning (7-Limit Harmonic)",
        label="Tuning: 7-Limit Harmonic",
        node_id="tuning_h7",
        metadata={"tuning": proj_tuning},
    )
    g.bind_tag("project.tuning", tune_n.id)

    # ── Voices ────────────────────────────────────────────────────────────
    def _wasm_voice(nid: str, name: str, cart_id: str, knobs: dict[str, float], tuning: dict[str, Any] | None = None) -> Any:
        cap = g.create_node("text", {"value": f"{name} ({cart_id})", "language": "fi", "role": "caption"}, label=f"{name} Caption")
        dp: dict[str, Any] = {"knobs": knobs}
        if tuning is not None:
            dp["tuning"] = tuning
        return g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": "",
                "caption_node_id": cap.id,
                "engine_id": "wasm_synth",
                "model_ref": cart_id,
                "default_params": dp,
            },
            name=name,
            label=name,
            node_id=nid,
        )

    def _stem_voice(nid: str, name: str, instrument: str) -> Any:
        cap = g.create_node("text", {"value": f"Nordic {instrument}", "language": "en", "role": "caption"}, label=f"{name} Caption")
        return g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": "",
                "caption_node_id": cap.id,
                "engine_id": "stem_synth",
                "model_ref": "stem_synth_v2",
                "default_params": {"instrument": instrument},
            },
            name=name,
            label=name,
            node_id=nid,
        )

    v_epiano = _wasm_voice(
        "voice_epiano",
        "Kirjokansi EPiano (7-Limit)",
        "gestate_epiano_v1",
        {"tine_amt": 0.48, "warmth": 0.68, "tremolo": 0.34, "reverb_mix": 0.36},
        _tuning_spec("harmonic7", root_midi=62, a4_hz=436.0),
    )
    v_violin = _stem_voice("voice_violin", "Ilmarisen Viulu", "violin")
    v_cello = _stem_voice("voice_cello", "Sello · Pohja", "cello")
    v_choir = _wasm_voice(
        "voice_choir",
        "Tähtikuoro (-10c 7-Limit)",
        "gestate_choir_v1",
        {"vowel": 0.28, "tract": 0.54, "ensemble": 0.84, "breath": 0.36, "vibrato": 0.52, "hall": 0.66},
        _tuning_spec("harmonic7", root_midi=62, a4_hz=433.5),
    )
    v_alasin = _wasm_voice(
        "voice_alasin",
        "Sammon Alasin",
        "gestate_monolith_bell_v1",
        {"alloy": 0.46, "clang": 0.62, "grit": 0.38, "decay_knob": 0.88, "abyss": 0.58},
        _tuning_spec("harmonic7", root_midi=62, a4_hz=436.0),
    )
    v_kulkuset = _wasm_voice(
        "voice_kulkuset",
        "Kulkuset (Kipinät)",
        "gestate_shaker_bells_v1",
        {"shimmer": 0.78, "shake": 0.68, "body": 0.44, "room": 0.34},
    )
    v_vasara = _wasm_voice(
        "voice_vasara",
        "Sammon Vasara",
        "gestate_sword_steel_v1",
        {"alloy": 0.06, "clash": 0.94, "hall": 0.24, "ring": 0.52, "scrape": 0.0},
    )
    v_bell = _wasm_voice(
        "voice_bell",
        "Kipinäkello (Pelog 7)",
        "gestate_bronze_bell_v1",
        {"shimmer": 0.76, "decay_knob": 0.84, "strike_bright": 0.34, "room_mix": 0.46},
        _tuning_spec("pelog7", root_midi=62, a4_hz=436.0),
    )

    # ── Curves & Phrases (all 5/4 Kalevala runo-meter!) ───────────────────
    c_vowel = g.create_node(
        "curve",
        {
            "target_param": "knob.vowel",
            "unit": "",
            "points": [
                {"beat": "0",  "value": "0.18", "interp": "linear"},
                {"beat": "15", "value": "0.52", "interp": "linear"},
                {"beat": "30", "value": "0.34", "interp": "linear"},
                {"beat": "40", "value": "0.20", "interp": "linear"},
            ],
        },
        name="Tähtikuoro Vowel",
        label="Tähtikuoro · vowel",
        node_id="curve_choir_vowel",
    )
    choir_auto = [{"auto_id": "pauto_v", "curve_node_id": c_vowel.id, "param": "knob.vowel", "start_beat": Decimal("0"), "duration_beats": Decimal("40"), "label": "vowel"}]

    def _phr(nid: str, name: str, bars: int, notes: list[dict[str, Any]], autos: list[dict[str, Any]] | None = None) -> Any:
        pl: dict[str, Any] = {
            "name": name,
            "length_bars": Decimal(str(bars)),
            "time_sig": TIME_SIG,
            "notes": notes,
            "lyrics_text": "",
            "language": "fi",
        }
        if autos:
            pl["automations"] = autos
        return g.create_node("phrase", pl, name=name, label=name, node_id=nid)

    p_ep_1 = _phr("phrase_ep_1", "Kirjokansi · Act I", 8, _epiano_act1())
    p_ep_2 = _phr("phrase_ep_2", "Kirjokansi · Act II", 8, _epiano_act2())
    p_ep_3 = _phr("phrase_ep_3", "Kirjokansi · B-Osa", 8, _epiano_act3_b())
    p_ep_4 = _phr("phrase_ep_4", "Kirjokansi · Picardy Outro", 12, _epiano_act4_outro())

    p_vn_2 = _phr("phrase_vn_2", "Viulu · Ilmarisen Laulu", 8, _violin_act2())
    p_vn_3 = _phr("phrase_vn_3", "Viulu · Tähtiholvi (B)", 8, _violin_act3_b())
    p_vn_4 = _phr("phrase_vn_4", "Viulu · Huippu", 6, _violin_act4())

    p_cel_2 = _phr("phrase_cel_2", "Sello · Act II", 8, _cello_act2())
    p_cel_3 = _phr("phrase_cel_3", "Sello · B-Osa", 8, _cello_act3_b())
    p_cel_4 = _phr("phrase_cel_4", "Sello · Loppu", 6, _cello_act4())

    p_ch_3 = _phr("phrase_ch_3", "Tähtikuoro · B-Osa", 8, _choir_act3_b(), choir_auto)
    p_ch_4 = _phr("phrase_ch_4", "Tähtikuoro · Picardy", 12, _choir_act4_picardy())

    p_ala = _phr("phrase_alasin", "Sammon Alasin", 36, _alasin_notes())
    p_klk = _phr("phrase_kulkuset", "Kulkuset · Kipinät", 36, _kulkuset_sparks())
    p_vas = _phr("phrase_vasara", "Sammon Vasara", 36, _vasara_hits())
    p_bel = _phr("phrase_bell", "Kipinäkello (Pelog 7)", 36, _pelog_star_bells())

    # ── Mixer: Bridging Pajan Kaiku + Vinoa Valoa FX Worlds ───────────────
    def _dec(val: str, unit: str) -> Any:
        return g.create_node("decimal", {"value": Decimal(val), "unit": unit})

    def _fx(mods: list[dict[str, Any]], name: str, preset: str = "") -> Any:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, name=name, label=name)

    def _ch(nid: str, name: str, ck: str, gain_db: str, pan: str, fx_mods: list[dict[str, Any]], sends: list[tuple[str, str, str]]) -> Any:
        gn = _dec(gain_db, "dB")
        pn = _dec(pan, "pan")
        fxn = _fx(fx_mods, f"{name} FX")
        s_list = []
        for sid, tid, lvl in sends:
            ln = _dec(lvl, "send")
            s_list.append({"send_id": sid, "target_channel_id": tid, "pre_fader": False, "level_node_id": ln.id})
        return g.create_node(
            "mix_channel",
            {
                "name": name,
                "channel_key": ck,
                "gain_db": Decimal(gain_db),
                "pan": Decimal(pan),
                "mute": False,
                "solo": False,
                "fx": [],
                "sends": s_list,
                "placements": [],
                "gain_node_id": gn.id,
                "pan_node_id": pn.id,
                "fx_chain_node_id": fxn.id,
            },
            name=f"Mix: {name}",
            label=f"Mix: {name}",
            node_id=nid,
        )

    # Send buses
    ch_tape = _ch(
        "ch_tape",
        "Tape Memory 5s",
        "tape_memory",
        "-3.5",
        "0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 150},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_tape_memory_v1", "params": {"wet": 1.0, "loop_sec": 3.75, "warp": 0.72, "hall": 0.56}},
        ],
        [],
    )
    ch_shimmer = _ch(
        "ch_shimmer",
        "Shimmer Abyss",
        "shimmer_abyss",
        "-3.5",
        "0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 180},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_shimmer_reverb_v1", "params": {"wet": 1.0, "decay": 0.85, "shimmer": 0.24, "tone": 0.44}},
        ],
        [],
    )

    # Instrument channels
    ch_epiano = _ch(
        "ch_epiano",
        "Kirjokansi EPiano",
        "epiano",
        "-1.0",
        "-0.14",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 55},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_tape_chorus_v1", "params": {"wet": 0.24, "rate": 0.22, "depth": 0.42, "feedback": 0.14}},
            {"type": "eq3", "enabled": True, "low_db": 0.8, "mid_db": -0.5, "high_db": -1.0},
        ],
        [("s_tape", ch_tape.id, "0.28"), ("s_shim", ch_shimmer.id, "0.28")],
    )
    ch_violin = _ch(
        "ch_violin",
        "Ilmarisen Viulu",
        "violin",
        "-1.5",
        "-0.08",
        [
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_leslie_rotary_v1", "params": {"drive": 0.24, "speed": 0.68, "spread": 0.70, "wet": 0.88}},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_shimmer_reverb_v1", "params": {"decay": 0.66, "shimmer": 0.12, "tone": 0.36, "wet": 0.34}},
            {"type": "hpf", "enabled": True, "freq_hz": 90},
            {"type": "eq3", "enabled": True, "low_db": 0.5, "mid_db": -0.5, "high_db": -0.5},
        ],
        [],
    )
    ch_cello = _ch(
        "ch_cello",
        "Sello · Pohja",
        "cello",
        "-2.0",
        "0.15",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 40},
            {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": 0.5, "high_db": -1.5},
            {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 2.2, "attack_ms": 20.0, "release_ms": 200.0},
        ],
        [("s_shim", ch_shimmer.id, "0.24")],
    )
    ch_choir = _ch(
        "ch_choir",
        "Tähtikuoro",
        "choir",
        "-13.5",
        "0.0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 160},
            {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 0.0, "high_db": -3.5},
        ],
        [("s_shim", ch_shimmer.id, "0.40")],
    )
    ch_alasin = _ch(
        "ch_alasin",
        "Sammon Alasin",
        "alasin",
        "-7.5",
        "-0.12",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 28},
            {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": -1.0, "high_db": -2.5},
        ],
        [("s_shim", ch_shimmer.id, "0.28")],
    )
    ch_forge = _ch(
        "ch_forge",
        "Paja FX (Kulkuset/Vasara)",
        "forge",
        "-4.5",
        "0.12",
        [
            {"type": "chorus", "enabled": True, "depth_ms": 6.0, "rate_hz": 1.1, "wet": 0.24},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_chalk_bow_v1", "params": {"chalk": 0.64, "ponticello": 0.60, "pressure": 0.52, "wet": 0.68}},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_tape_memory_v1", "params": {"hall": 0.58, "loop_sec": 3.0, "warp": 0.80, "wet": 0.74}},
        ],
        [],
    )
    ch_bell = _ch(
        "ch_bell",
        "Kipinäkello (Pelog 7)",
        "bell",
        "-12.5",
        "0.30",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 240},
            {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": -0.5, "high_db": -2.5},
        ],
        [("s_tape", ch_tape.id, "0.36"), ("s_shim", ch_shimmer.id, "0.42")],
    )
    ch_preview = _ch(
        "ch_preview",
        "Preview",
        "preview",
        "0.0",
        "0.0",
        [{"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_tape_chorus_v1", "params": {"wet": 0.22, "rate": 0.22, "depth": 0.38, "feedback": 0.12}}],
        [("s_tape", ch_tape.id, "0.26"), ("s_shim", ch_shimmer.id, "0.26")],
    )

    m_gn = _dec("0", "dB")
    m_lufs = _dec("-15", "LUFS")
    m_fx = _fx(
        [
            {"type": "hpf", "enabled": True, "freq_hz": 26},
            {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 1.9, "attack_ms": 28.0, "release_ms": 260.0},
            {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
        ],
        "Master Bus FX",
        "master",
    )
    board = g.create_node(
        "mix_board",
        {
            "name": "Master Mix",
            "channel_ids": [ch_epiano.id, ch_violin.id, ch_cello.id, ch_choir.id, ch_alasin.id, ch_forge.id, ch_bell.id, ch_preview.id, ch_tape.id, ch_shimmer.id],
            "gain_db": Decimal("0"),
            "pan": Decimal("0"),
            "mute": False,
            "solo": False,
            "target_lufs": Decimal("-15"),
            "sends": [],
            "gain_node_id": m_gn.id,
            "target_lufs_node_id": m_lufs.id,
            "fx_chain_node_id": m_fx.id,
        },
        name="Master Mix",
        label="Master Mix",
        node_id="mix_master",
    )
    g.bind_tag("project.master", board.id)

    # ── Outro Fade Automation Curves ──────────────────────────────────────
    c_forge_fade = g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": "0",   "value": "0",   "interp": "linear"},
                {"beat": "156", "value": "0",   "interp": "linear"},
                {"beat": "168", "value": "-10", "interp": "linear"},
                {"beat": "178", "value": "-48", "interp": "linear"},
            ],
        },
        name="Paja FX Outro Fade",
        label="Paja FX · Outro",
        node_id="curve_forge_fade",
    )
    c_master_fade = g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": "0",   "value": "0",   "interp": "linear"},
                {"beat": "166", "value": "0",   "interp": "linear"},
                {"beat": "174", "value": "-10", "interp": "linear"},
                {"beat": "178", "value": "-28", "interp": "linear"},
                {"beat": "180", "value": "-60", "interp": "linear"},
            ],
        },
        name="Master Outro Fade",
        label="Master · Outro",
        node_id="curve_master_fade",
    )

    # ── Render Plan (sequential XPU + parallel WASM!) ─────────────────────
    lanes = [
        {"lane_id": "lane_violin",   "label": "Ilmarisen Viulu",      "default_channel": "violin"},
        {"lane_id": "lane_epiano",   "label": "Kirjokansi EPiano",    "default_channel": "epiano"},
        {"lane_id": "lane_cello",    "label": "Sello · Pohja",        "default_channel": "cello"},
        {"lane_id": "lane_choir",    "label": "Tähtikuoro (-10c)",    "default_channel": "choir"},
        {"lane_id": "lane_alasin",   "label": "Sammon Alasin",        "default_channel": "alasin"},
        {"lane_id": "lane_kulkuset", "label": "Kulkuset (Paja FX)",   "default_channel": "forge"},
        {"lane_id": "lane_vasara",   "label": "Vasara (Paja FX)",     "default_channel": "forge"},
        {"lane_id": "lane_bell",     "label": "Kipinäkello (Pelog7)", "default_channel": "bell"},
        {"lane_id": "lane_auto",     "label": "Automation",           "default_channel": "master"},
    ]

    plan = [
        # (phrase, voice, lane_id, channel, start_beat, seed, label)
        (p_vn_2,  v_violin,   "lane_violin",   "violin",  40,  42, "Viulu · Ilmarisen Laulu"),
        (p_vn_3,  v_violin,   "lane_violin",   "violin",  80,  43, "Viulu · Tähtiholvi (B)"),
        (p_vn_4,  v_violin,   "lane_violin",   "violin",  120, 44, "Viulu · Huippu"),
        (p_cel_2, v_cello,    "lane_cello",    "cello",   40,  51, "Sello · Act II"),
        (p_cel_3, v_cello,    "lane_cello",    "cello",   80,  52, "Sello · B-Osa"),
        (p_cel_4, v_cello,    "lane_cello",    "cello",   120, 53, "Sello · Loppu"),
        (p_ep_1,  v_epiano,   "lane_epiano",   "epiano",  0,   61, "EPiano · Act I"),
        (p_ep_2,  v_epiano,   "lane_epiano",   "epiano",  40,  62, "EPiano · Act II"),
        (p_ep_3,  v_epiano,   "lane_epiano",   "epiano",  80,  63, "EPiano · B-Osa"),
        (p_ep_4,  v_epiano,   "lane_epiano",   "epiano",  120, 64, "EPiano · Picardy Outro"),
        (p_ch_3,  v_choir,    "lane_choir",    "choir",   80,  71, "Tähtikuoro · B-Osa"),
        (p_ch_4,  v_choir,    "lane_choir",    "choir",   120, 72, "Tähtikuoro · Picardy"),
        (p_ala,   v_alasin,   "lane_alasin",   "alasin",  0,   81, "Sammon Alasin"),
        (p_klk,   v_kulkuset, "lane_kulkuset", "forge",   0,   82, "Kulkuset · Kipinät"),
        (p_vas,   v_vasara,   "lane_vasara",   "forge",   0,   83, "Sammon Vasara"),
        (p_bel,   v_bell,     "lane_bell",     "bell",    0,   84, "Kipinäkello (Pelog 7)"),
    ]

    blob_store = AudioBlobStore(audio_dir)
    wasm_eng = WasmSynthEngine(persistent=True)
    stem_eng = StemSynthEngine()
    runner = StudioRunner(blob_store, engines={"wasm_synth": wasm_eng, "stem_synth": stem_eng, "guide_synth": GuideSynthEngine()})

    clips: list[dict[str, Any]] = []
    try:
        for idx, (phr, voc, lane_id, chan, sb, seed, lbl) in enumerate(plan, start=1):
            if render:
                print(f"[{idx}/{len(plan)}] Rendering {lbl} ({voc.name})...", flush=True)
                ex = runner.render_realization(
                    g,
                    phrase_id=phr.id,
                    voice_id=voc.id,
                    seed=seed,
                    params={"skip_eval": True},
                    label=lbl,
                )
                clips.append(
                    {
                        "clip_id": f"clip_{idx:02d}",
                        "source_node_id": ex.node.id,
                        "realization_id": ex.node.id,
                        "lane_id": lane_id,
                        "channel": chan,
                        "start_beat": Decimal(str(sb)),
                        "gain_db": Decimal("0"),
                        "trim_start_sec": Decimal("0"),
                        "label": lbl,
                    }
                )
            else:
                clips.append(
                    {
                        "clip_id": f"clip_{idx:02d}",
                        "source_node_id": phr.id,
                        "voice_node_id": voc.id,
                        "lane_id": lane_id,
                        "channel": chan,
                        "start_beat": Decimal(str(sb)),
                        "gain_db": Decimal("0"),
                        "trim_start_sec": Decimal("0"),
                        "label": lbl,
                    }
                )

        automations = [
            {
                "auto_id": "auto_forge_fade",
                "curve_node_id": c_forge_fade.id,
                "lane_id": "lane_auto",
                "channel": "forge",
                "param": "gain_db",
                "start_beat": Decimal("0"),
                "duration_beats": Decimal("180"),
                "label": "Paja FX Outro",
            },
            {
                "auto_id": "auto_master_fade",
                "curve_node_id": c_master_fade.id,
                "lane_id": "lane_auto",
                "channel": "master",
                "param": "gain_db",
                "start_beat": Decimal("0"),
                "duration_beats": Decimal("180"),
                "label": "Master Outro",
            },
        ]

        track = g.create_node(
            "track",
            {
                "name": "Kirjokannen Kaiku",
                "length_bars": Decimal(str(TOTAL_BARS)),
                "time_sig": TIME_SIG,
                "clips": clips,
                "lanes": lanes,
                "automations": automations,
            },
            name="Kirjokannen Kaiku",
            label="Track: Kirjokannen Kaiku",
            node_id="track_song",
            metadata={"active": True},
        )

        g.save_json(project_dir / "studio.json")
        record_recent_project(project_dir)

        if render and bounce:
            print("Rendering FULL Master Mix (Leslie + Shimmer + Chalk Bow + Tape Memory + Pelog + Outro Fade)...", flush=True)
            ex_m = runner.render_track_against_mixer(
                g, track.id, board.id, name="Kirjokannen Kaiku (Master)", label="Kirjokannen Kaiku (Master)"
            )
            g.save_json(project_dir / "studio.json")
            src_wav = blob_store.path_for(str(ex_m.node.payload["audio_sha256"]))
            out_wav = project_dir / "kirjokannen_kaiku_master.wav"
            pcm, sr = read_audio_file(src_wav)
            end_f = min(len(pcm), int(round(180.5 * sr)))
            pcm = pcm[:end_f].copy()
            fade_n = min(len(pcm) // 4, int(round(2.5 * sr)))
            if fade_n > 1:
                ramp = (0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fade_n, dtype=np.float32)))).reshape(-1, 1)
                pcm[end_f - fade_n : end_f] *= ramp
            write_audio_file(out_wav, pcm, sr)
            peak = float(np.max(np.abs(pcm)))
            rms_db = 20.0 * np.log10(max(1e-12, float(np.sqrt(np.mean(pcm * pcm)))))
            print(f"DONE -> {out_wav}: {len(pcm)/sr:.2f}s, peak={peak:.4f}, rms={rms_db:.2f} dBFS, clips={int(np.sum(np.abs(pcm)>=0.999))}", flush=True)
    finally:
        wasm_eng.close()
        stem_eng.close()

    return project_dir


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("project_dir", type=Path, default=Path("~/super-studio-projects/kirjokannen_kaiku"), nargs="?")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()
    build_project(args.project_dir, render=args.render, bounce=args.bounce)


if __name__ == "__main__":
    main()
