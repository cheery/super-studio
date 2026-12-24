#!/usr/bin/env python3
"""Generate *"Titaanin Huokaus"* — a 48-bar (~3:18 @ 60 BPM) glacial tape-loop ambient journey.

Built around Henri's Titanic Hull & Bowed Iron cartridges fed directly into disintegrating
5-second Tape Memory (`gestate_tape_memory_v1`) and fluttering Tape Loops (`gestate_tapeloop_v1`):
  - `gestate_hull_tear_v1`     — Deep submerged pressure-hull sighs & icy Bowed Iron overtones
  - `gestate_monolith_bell_v1` — Colossal Titanic Ice Hull tolls ringing across the abyss
  - `gestate_moog_sub_v1`      — Fragile Pure Ghost Sine sighs & warm subterranean sub breath
  - WASM FX:
      * `gestate_tape_memory_v1`   — 4.6 s Basinski-style disintegrating warped tape memory
      * `gestate_tapeloop_v1`      — Fluttering endless-ghost & chalkboard stereo tape loops
      * `gestate_chalk_bow_v1`     — Delicate rosin-whisper bridge sheen on Bowed Iron
      * `gestate_shimmer_reverb_v1` — Vast dark North Atlantic hall send

4-Act Breathing Arc (`60 BPM`, `D minor`, `48 bars`):
  1. 0:00  Ensimmäinen Huokaus — Single hull toll & slow pressure-hull sighs breathing into open tape loops
  2. 0:48  Nauha Muistaa       — Bowed Iron & fragile Ghost Sine answer the loops over `Dm -> Bb -> Gm -> A`
  3. 1:36  Syvään Uneen        — Deep subterranean swell & overlapping warped tape-loop climax
  4. 2:24  Hajoava Nauha       — All instruments stop by Bar 40; Tape Memory & Tape Loops sigh alone into silence

Usage:
  python3 tools/songs/generate_titaanin_huokaus.py ~/super-studio-projects/titaanin_huokaus --render --bounce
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

BPM = Decimal("60")
KEY = "D minor"


def _nt(sb: float, dur: float, pitch: int, vel: int = 84) -> dict[str, Any]:
    return {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }


# ── Act I: Ensimmäinen Huokaus (Bars 1..12, 48 beats = 48 s @ 60 BPM) ────────

def _titan_sigh_act1() -> list[dict[str, Any]]:
    """Slow, breathing two-note descending steel sighs with generous empty space for tape loops."""
    return [
        # Sigh 1 (Bars 1-3): D2 -> C2 (leaves Bars 4-6 wide open for Tape Memory 4.6s echoes!)
        _nt(1.0, 5.5, 38, 86),
        _nt(6.5, 5.0, 36, 74),
        # Sigh 2 (Bars 7-9): Bb1 -> A1 (deep exhale, Bars 10-12 breathe through tape loops)
        _nt(24.5, 6.0, 34, 90),
        _nt(30.5, 5.5, 33, 76),
    ]


def _hull_bell_act1() -> list[dict[str, Any]]:
    """Distant glacial bulkhead tolls anchoring the start and middle of Act I."""
    return [
        _nt(0.0, 6.0, 38, 102),    # Bar 1: D2 deep hull toll opening the void
        _nt(24.0, 6.0, 33, 92),    # Bar 7: A1 subterranean answer
    ]


# ── Act II: Nauha Muistaa (Bars 13..24, 48 beats) ────────────────────────────

def _titan_sigh_act2() -> list[dict[str, Any]]:
    """Long slow hull groans tracing `Dm -> Bb -> Gm -> A` underneath the loops."""
    return [
        _nt(0.5, 6.5, 38, 84),     # Dm
        _nt(12.5, 6.5, 34, 88),    # Bb
        _nt(24.5, 6.5, 31, 86),    # Gm
        _nt(36.5, 6.0, 33, 82),    # A -> exhale back to D
    ]


def _bowed_iron_act2() -> list[dict[str, Any]]:
    """Eerie contrabass-bowed steel sighs answering in the middle-upper register."""
    return [
        _nt(4.0, 5.5, 57, 74),     # A3 -> G3 sigh
        _nt(9.5, 4.5, 55, 66),
        _nt(18.0, 5.5, 53, 76),    # F3 -> E3 sigh
        _nt(23.5, 4.5, 52, 68),
        _nt(32.0, 6.0, 50, 78),    # D3 resonant bowed sheet
        _nt(40.0, 5.5, 52, 72),    # E3 hovering suspense
    ]


def _ghost_sine_act2() -> list[dict[str, Any]]:
    """Fragile single-oscillator sine sighs glowing softly inside the rusted iron hull."""
    return [
        _nt(2.0, 3.0, 69, 68),     # A4 -> G4
        _nt(5.5, 3.5, 67, 60),
        _nt(16.0, 3.0, 65, 70),    # F4 -> E4
        _nt(19.5, 3.5, 64, 62),
        _nt(28.0, 3.0, 67, 68),    # G4 -> F4 -> D4
        _nt(31.5, 2.5, 65, 62),
        _nt(34.5, 4.0, 62, 58),
        _nt(42.0, 4.0, 64, 64),    # E4 gentle sigh into Act III
    ]


def _hull_bell_act2() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 6.0, 38, 96),     # D2
        _nt(12.0, 6.0, 34, 90),    # Bb1
        _nt(24.0, 6.0, 31, 92),    # G1
        _nt(36.0, 6.0, 33, 94),    # A1
    ]


# ── Act III: Syvään Uneen (Bars 25..36, 48 beats) ────────────────────────────

def _titan_sigh_act3() -> list[dict[str, Any]]:
    """Full-depth double sighs overlapping in the 4.6 s Tape Memory for rich oceanic harmonies."""
    return [
        _nt(0.5, 7.0, 38, 94),     # D2 + A2 harmonic pressure groan
        _nt(4.5, 6.0, 45, 76),
        _nt(12.5, 7.0, 34, 96),    # Bb1 + F2
        _nt(16.5, 6.0, 41, 78),
        _nt(24.5, 7.0, 31, 92),    # G1 + D2
        _nt(28.5, 6.0, 38, 76),
        _nt(36.5, 7.5, 33, 88),    # A1 long slow descent
    ]


def _bowed_iron_act3() -> list[dict[str, Any]]:
    """Soaring, shivering bowed sheet-metal sighs at the emotional crest of the piece."""
    return [
        _nt(2.0, 6.0, 62, 82),     # D4 -> C4
        _nt(8.0, 5.0, 60, 72),
        _nt(14.0, 6.0, 65, 86),    # F4 -> E4 -> D4
        _nt(20.0, 5.0, 64, 76),
        _nt(26.0, 6.5, 62, 82),    # D4
        _nt(34.0, 6.5, 57, 74),    # A3 exhaling downward
        _nt(41.0, 5.5, 55, 64),    # G3
    ]


def _ghost_sine_act3() -> list[dict[str, Any]]:
    """Luminous high sine sighs reaching `D5 -> C5 -> A4` before dissolving downward."""
    return [
        _nt(1.0, 3.5, 74, 74),     # D5 -> C5 -> A4
        _nt(5.0, 3.0, 72, 68),
        _nt(8.5, 4.0, 69, 64),
        _nt(14.0, 3.5, 70, 74),    # Bb4 -> A4 -> F4
        _nt(18.0, 3.0, 69, 68),
        _nt(21.5, 4.0, 65, 62),
        _nt(27.0, 3.5, 67, 70),    # G4 -> F4 -> E4 -> D4
        _nt(31.0, 3.0, 65, 64),
        _nt(35.0, 3.5, 64, 60),
        _nt(39.0, 5.0, 62, 56),
    ]


def _hull_bell_act3() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 6.5, 38, 108),    # D2 monumental strike launching Act III
        _nt(12.0, 6.0, 34, 98),    # Bb1
        _nt(24.0, 6.0, 31, 96),    # G1
        _nt(36.0, 6.5, 33, 94),    # A1
    ]


def _abyss_sub_act3() -> list[dict[str, Any]]:
    """Warm subterranean Moog sub-breath carrying the harmonic floor through Act III."""
    return [
        _nt(0.0, 11.5, 38, 92),    # D2 (warm sub octave below via `fat`)
        _nt(12.0, 11.5, 34, 90),   # Bb1
        _nt(24.0, 11.5, 31, 88),   # G1
        _nt(36.0, 11.5, 33, 84),   # A1
    ]


# ── Act IV: Hajoava Nauha (Bars 37..48; notes stop by Bar 40 -> pure Tape Loop decay!) ──

def _titan_sigh_act4() -> list[dict[str, Any]]:
    """One final deep sigh on `D2 -> A1`, then silence — letting Tape Memory 5s & Tape Loop breathe alone for 32+ seconds!"""
    return [
        _nt(0.5, 6.5, 38, 84),     # Bar 37: Final D2 exhale
        _nt(7.5, 5.5, 33, 66),     # Bar 39: Soft A1 sigh -> zero input after beat 13!
    ]


def _ghost_sine_act4() -> list[dict[str, Any]]:
    """Two last fragile sine notes drifting into the 5-second warped tape memory."""
    return [
        _nt(2.0, 4.0, 69, 60),     # A4
        _nt(7.0, 5.0, 62, 52),     # D4 -> echoes dissolve alone for 35+ seconds!
    ]


def _hull_bell_act4() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 7.0, 38, 96),     # Bar 37: Final D2 Titanic Ice Hull toll
    ]


def build_titaanin_huokaus(out_dir: Path, *, render: bool = True, bounce: bool = True) -> dict[str, Any]:
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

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
    title_n = g.create_node("text", {"role": "title", "value": "Titaanin Huokaus", "language": "fi"}, node_id="title", name="Song Title")
    notes_n = g.create_node(
        "text",
        {
            "role": "notes",
            "language": "fi",
            "value": (
                "Titaanin Huokaus (60 BPM, D-molli, 48 tahtia).\n"
                "Titanic Ice Hull & Bowed Iron kytkettynä 4.6 s Tape Memory- ja Tape Loop -nauhasilmukoihin.\n"
                "Anna nauhan huokailla, aaltoilla ja hajota rauhassa avaraan tilaan:\n"
                "1. Ensimmäinen Huokaus -> 2. Nauha Muistaa -> 3. Syvään Uneen -> 4. Hajoava Nauha (35 s puhdasta nauhalooppien hiipumista)."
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
    def mk_voice(vid: str, name: str, cart_id: str, knobs: dict[str, float], caption: str, tail_sec: float = 5.5) -> str:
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

    v_titan_sigh = mk_voice(
        "v_titan_sigh",
        "Titan Submerged Sigh",
        "gestate_hull_tear_v1",
        {"tear": 0.56, "stress": 0.80, "shriek": 0.36, "swell": 0.84, "abyss": 0.78},
        "Deep slow North Atlantic steel pressure-hull exhale",
        tail_sec=6.0,
    )
    v_bowed_iron = mk_voice(
        "v_bowed_iron",
        "Bowed Iron Sighs",
        "gestate_hull_tear_v1",
        {"tear": 0.22, "stress": 0.38, "shriek": 0.70, "swell": 0.72, "abyss": 0.64},
        "Contrabass bow dragged across freezing hanging iron sheet",
        tail_sec=5.5,
    )
    v_titanic_hull = mk_voice(
        "v_titanic_hull",
        "Titanic Ice Hull",
        "gestate_monolith_bell_v1",
        {"alloy": 0.84, "clang": 0.78, "grit": 0.66, "decay_knob": 0.94, "abyss": 0.74},
        "Freezing steel bulkhead toll reverberating in deep water",
        tail_sec=7.5,
    )
    v_ghost_sine = mk_voice(
        "v_ghost_sine",
        "Ghost Roots Sine",
        "gestate_moog_sub_v1",
        {"wave": 0.0, "fat": 0.0, "cutoff": 0.86, "resonance": 0.04, "env_mod": 0.05, "shape": 0.64},
        "Fragile pure single-oscillator sine sighs decaying into warped tape",
        tail_sec=3.0,
    )
    v_abyss_sub = mk_voice(
        "v_abyss_sub",
        "Abyssal Sub Breath",
        "gestate_moog_sub_v1",
        {"wave": 0.22, "fat": 0.68, "cutoff": 0.20, "resonance": 0.16, "env_mod": 0.22, "shape": 0.82},
        "Slow breathing low-pass Minimoog sub-swell",
        tail_sec=3.5,
    )

    # ── Phrases ──────────────────────────────────────────────────────────
    def mk_ph(pid: str, name: str, bars: int, notes: list[dict[str, Any]]) -> str:
        return g.create_node("phrase", {"name": name, "length_bars": bars, "notes": notes}, node_id=pid, name=name).id

    p_sigh_1 = mk_ph("p_sigh_1", "Titan Sigh I (12b)", 12, _titan_sigh_act1())
    p_bell_1 = mk_ph("p_bell_1", "Titanic Hull I (12b)", 12, _hull_bell_act1())

    p_sigh_2 = mk_ph("p_sigh_2", "Titan Sigh II (12b)", 12, _titan_sigh_act2())
    p_bow_2 = mk_ph("p_bow_2", "Bowed Iron II (12b)", 12, _bowed_iron_act2())
    p_sin_2 = mk_ph("p_sin_2", "Ghost Sine II (12b)", 12, _ghost_sine_act2())
    p_bell_2 = mk_ph("p_bell_2", "Titanic Hull II (12b)", 12, _hull_bell_act2())

    p_sigh_3 = mk_ph("p_sigh_3", "Titan Sigh III (12b)", 12, _titan_sigh_act3())
    p_bow_3 = mk_ph("p_bow_3", "Bowed Iron III (12b)", 12, _bowed_iron_act3())
    p_sin_3 = mk_ph("p_sin_3", "Ghost Sine III (12b)", 12, _ghost_sine_act3())
    p_bell_3 = mk_ph("p_bell_3", "Titanic Hull III (12b)", 12, _hull_bell_act3())
    p_sub_3 = mk_ph("p_sub_3", "Abyssal Sub III (12b)", 12, _abyss_sub_act3())

    p_sigh_4 = mk_ph("p_sigh_4", "Final Sigh (4b)", 4, _titan_sigh_act4())
    p_sin_4 = mk_ph("p_sin_4", "Final Ghost Sine (4b)", 4, _ghost_sine_act4())
    p_bell_4 = mk_ph("p_bell_4", "Final Hull Toll (4b)", 4, _hull_bell_act4())

    # ── Render All Takes ─────────────────────────────────────────────────
    def r_take(pid: str, vid: str, seed_i: int) -> str:
        eid = "wasm_synth" if render else "guide_synth"
        return runner.render_realization(g, pid, vid, engine_id=eid, seed=seed_i).node.id

    print("[titaanin_huokaus] Rendering 14 glacial Titan & Bowed Iron WASM takes...", flush=True)
    r_sigh_1 = r_take(p_sigh_1, v_titan_sigh, 101)
    r_bell_1 = r_take(p_bell_1, v_titanic_hull, 102)

    r_sigh_2 = r_take(p_sigh_2, v_titan_sigh, 201)
    r_bow_2 = r_take(p_bow_2, v_bowed_iron, 202)
    r_sin_2 = r_take(p_sin_2, v_ghost_sine, 203)
    r_bell_2 = r_take(p_bell_2, v_titanic_hull, 204)

    r_sigh_3 = r_take(p_sigh_3, v_titan_sigh, 301)
    r_bow_3 = r_take(p_bow_3, v_bowed_iron, 302)
    r_sin_3 = r_take(p_sin_3, v_ghost_sine, 303)
    r_bell_3 = r_take(p_bell_3, v_titanic_hull, 304)
    r_sub_3 = r_take(p_sub_3, v_abyss_sub, 305)

    r_sigh_4 = r_take(p_sigh_4, v_titan_sigh, 401)
    r_sin_4 = r_take(p_sin_4, v_ghost_sine, 402)
    r_bell_4 = r_take(p_bell_4, v_titanic_hull, 403)

    if render:
        engines["wasm_synth"].close()  # type: ignore[attr-defined]

    # ── Disintegrating Tape-Loop & Abyss Hall Mixer ──────────────────────
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, name=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, name=lbl).id

    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Abyss Hall Send",
            "channel_key": "abyss_hall",
            "gain_node_id": _dec(-2.5, "dB", "Abyss Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Abyss Hall Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 120},
                    {
                        "type": "wasm_fx",
                        "enabled": True,
                        "cartridge_id": "gestate_shimmer_reverb_v1",
                        "knobs": {"wet": 0.94, "decay": 0.88, "shimmer": 0.24, "tone": 0.44},
                    },
                ],
                "custom",
                "Abyss Hall FX",
            ),
        },
        node_id="ch_hall",
        name="Abyss Hall Send",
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

    # Core channel: Titan Sigh -> Tape Memory 5s (4.6s warped Basinski loop) -> Tape Loop (endless ghost flutter)!
    ch_titan_sigh = mk_ch("ch_titan_sigh", "titan_sigh", "Titan Sigh (Tape Loop)", -3.4, 0.0, 0.42, [
        {"type": "hpf", "enabled": True, "freq_hz": 44},
        {"type": "eq3", "enabled": True, "low_db": 0.4, "mid_db": -1.4, "high_db": 0.8},
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_tape_memory_v1",
            "knobs": {"wet": 0.78, "loop_sec": 4.6, "warp": 0.72, "hall": 0.48},
        },
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_tapeloop_v1",
            "knobs": {"wet": 0.54, "time": 0.92, "decay": 0.90, "chalk": 0.44},
        },
    ])

    # Bowed Iron -> subtle Chalk Bow rosin whisper -> Chalkboard Tape Loop!
    ch_bowed_iron = mk_ch("ch_bowed_iron", "bowed_iron", "Bowed Iron (Tape Loop)", -5.2, 0.16, 0.46, [
        {"type": "hpf", "enabled": True, "freq_hz": 115},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.4, "high_db": 1.2},
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_chalk_bow_v1",
            "knobs": {"wet": 0.30, "ponticello": 0.52, "pressure": 0.22, "chalk": 0.42},
        },
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_tapeloop_v1",
            "knobs": {"wet": 0.62, "time": 0.78, "decay": 0.92, "chalk": 0.52},
        },
    ])

    # Titanic Ice Hull -> Endless Ghost Tape Loop (slow echoing bulkhead tolls)
    ch_hull_bell = mk_ch("ch_hull_bell", "hull_bell", "Titanic Ice Hull", -4.6, -0.14, 0.52, [
        {"type": "hpf", "enabled": True, "freq_hz": 36},
        {"type": "eq3", "enabled": True, "low_db": 0.6, "mid_db": -1.6, "high_db": 1.0},
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_tapeloop_v1",
            "knobs": {"wet": 0.56, "time": 1.04, "decay": 0.90, "chalk": 0.36},
        },
    ])

    # Ghost Roots Sine -> 4.0 s Disintegration Tape Memory!
    ch_ghost_sine = mk_ch("ch_ghost_sine", "ghost_sine", "Ghost Sine (Memory)", -6.4, -0.18, 0.48, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.4, "high_db": 0.8},
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_tape_memory_v1",
            "knobs": {"wet": 0.72, "loop_sec": 4.0, "warp": 0.66, "hall": 0.50},
        },
    ])

    # Subterranean Sub Breath (clean, deep warm foundation in Act III)
    ch_abyss_sub = mk_ch("ch_abyss_sub", "abyss_sub", "Abyssal Sub", -6.8, 0.0, 0.14, [
        {"type": "hpf", "enabled": True, "freq_hz": 28},
        {"type": "eq3", "enabled": True, "low_db": 1.6, "mid_db": -2.5, "high_db": -4.0},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Titaanin Huokaus Master",
            "channel_ids": [
                ch_titan_sigh,
                ch_bowed_iron,
                ch_hull_bell,
                ch_ghost_sine,
                ch_abyss_sub,
                ch_hall,
            ],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-15.5, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx(
                [{"type": "limiter", "enabled": True, "ceiling_db": -1.2}],
                "master",
                "Master Limiter",
            ),
        },
        node_id="mix_master",
        name="Titaanin Huokaus Master",
    )
    g.bind_tag("project.master", "mix_master")

    # Gentle master fade ONLY during the final 5 bars (beats 172..192 = 2:52..3:12),
    # letting Tape Memory 5s & Tape Loop disintegrate naturally for 25+ seconds first!
    g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": 0.0, "value": 0.0, "interp": "linear"},
                {"beat": 8.0, "value": -2.5, "interp": "linear"},
                {"beat": 15.0, "value": -11.0, "interp": "linear"},
                {"beat": 20.0, "value": -34.0, "interp": "linear"},
            ],
        },
        node_id="curve_disintegrate",
        name="Disintegration Fade",
    )

    # ── 48-Bar Glacial Tape-Loop Arrangement (192 beats @ 60 BPM = 3:12) ──
    g.create_node(
        "track",
        {
            "name": "Titaanin Huokaus",
            "length_bars": 48,
            "markers": [
                {"beat": 0, "label": "1. Ensimmäinen Huokaus", "color": "#38BDF8"},
                {"beat": 48, "label": "2. Nauha Muistaa", "color": "#A78BFA"},
                {"beat": 96, "label": "3. Syvään Uneen", "color": "#FB7185"},
                {"beat": 144, "label": "4. Hajoava Nauha (Outro)", "color": "#94A3B8"},
            ],
            "lanes": [
                {"lane_id": "lane_ghost_sine", "label": "Ghost Sine (Memory)", "default_channel": "ghost_sine"},
                {"lane_id": "lane_bowed_iron", "label": "Bowed Iron (Tape Loop)", "default_channel": "bowed_iron"},
                {"lane_id": "lane_titan_sigh", "label": "Titan Sigh (Tape Loop)", "default_channel": "titan_sigh"},
                {"lane_id": "lane_hull_bell", "label": "Titanic Ice Hull", "default_channel": "hull_bell"},
                {"lane_id": "lane_abyss_sub", "label": "Abyssal Sub", "default_channel": "abyss_sub"},
                {"lane_id": "lane_auto", "label": "Master Automation", "default_channel": "master"},
            ],
            "clips": [
                # === ACT I: 1. Ensimmäinen Huokaus (Bars 1..12, beats 0..48) ===
                {"clip_id": "a1_bell", "source_node_id": r_bell_1, "start_beat": 0.0, "lane_id": "lane_hull_bell", "channel": "hull_bell"},
                {"clip_id": "a1_sigh", "source_node_id": r_sigh_1, "start_beat": 0.0, "lane_id": "lane_titan_sigh", "channel": "titan_sigh", "fade_in_sec": 0.5},

                # === ACT II: 2. Nauha Muistaa (Bars 13..24, beats 48..96) ===
                {"clip_id": "a2_bell", "source_node_id": r_bell_2, "start_beat": 48.0, "lane_id": "lane_hull_bell", "channel": "hull_bell", "gain_db": -0.8},
                {"clip_id": "a2_sigh", "source_node_id": r_sigh_2, "start_beat": 48.0, "lane_id": "lane_titan_sigh", "channel": "titan_sigh"},
                {"clip_id": "a2_bow", "source_node_id": r_bow_2, "start_beat": 48.0, "lane_id": "lane_bowed_iron", "channel": "bowed_iron", "fade_in_sec": 0.6},
                {"clip_id": "a2_sine", "source_node_id": r_sin_2, "start_beat": 48.0, "lane_id": "lane_ghost_sine", "channel": "ghost_sine", "fade_in_sec": 0.4},

                # === ACT III: 3. Syvään Uneen (Bars 25..36, beats 96..144) ===
                {"clip_id": "a3_bell", "source_node_id": r_bell_3, "start_beat": 96.0, "lane_id": "lane_hull_bell", "channel": "hull_bell", "gain_db": 0.6},
                {"clip_id": "a3_sigh", "source_node_id": r_sigh_3, "start_beat": 96.0, "lane_id": "lane_titan_sigh", "channel": "titan_sigh", "gain_db": 0.8},
                {"clip_id": "a3_bow", "source_node_id": r_bow_3, "start_beat": 96.0, "lane_id": "lane_bowed_iron", "channel": "bowed_iron", "gain_db": 0.8},
                {"clip_id": "a3_sine", "source_node_id": r_sin_3, "start_beat": 96.0, "lane_id": "lane_ghost_sine", "channel": "ghost_sine", "gain_db": 0.6},
                {"clip_id": "a3_sub", "source_node_id": r_sub_3, "start_beat": 96.0, "lane_id": "lane_abyss_sub", "channel": "abyss_sub", "fade_in_sec": 1.2, "fade_out_sec": 2.5},

                # === ACT IV: 4. Hajoava Nauha (Bars 37..48, beats 144..192) ===
                # Last notes finish at beat 157 (2:37) -> Bars 40..48 are pure Tape Memory 5s & Tape Loop sighs disintegrating alone!
                {"clip_id": "a4_bell", "source_node_id": r_bell_4, "start_beat": 144.0, "lane_id": "lane_hull_bell", "channel": "hull_bell", "gain_db": -1.2},
                {"clip_id": "a4_sigh", "source_node_id": r_sigh_4, "start_beat": 144.0, "lane_id": "lane_titan_sigh", "channel": "titan_sigh", "gain_db": -1.0},
                {"clip_id": "a4_sine", "source_node_id": r_sin_4, "start_beat": 144.0, "lane_id": "lane_ghost_sine", "channel": "ghost_sine", "gain_db": -1.0},
            ],
            "automations": [
                {
                    "auto_id": "auto_disintegrate",
                    "curve_node_id": "curve_disintegrate",
                    "channel": "master",
                    "param": "gain_db",
                    "start_beat": 172.0,
                    "duration_beats": 20.0,
                    "lane_id": "lane_auto",
                },
            ],
        },
        node_id="track_song",
        name="Titaanin Huokaus",
        metadata={"active": True},
    )
    g.bind_tag("project.arrangement", "track_song")

    master_wav: str | None = None
    if bounce:
        print("[titaanin_huokaus] Bouncing Titaanin Huokaus Master WAV (with full 48-bar Tape Memory disintegration)...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "titaanin_huokaus_master.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)
        print(f"[titaanin_huokaus] Saved master WAV: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB)", flush=True)

    g.save_json(out_dir / "studio.json")
    print(f"[titaanin_huokaus] Saved project: {out_dir / 'studio.json'} ({len(g.nodes())} nodes)", flush=True)
    return {"studio_json": str(out_dir / "studio.json"), "master_wav": master_wav}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate Titaanin Huokaus glacial tape-loop ambient piece.")
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args(argv)
    build_titaanin_huokaus(args.out_dir, render=args.render, bounce=args.bounce)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
