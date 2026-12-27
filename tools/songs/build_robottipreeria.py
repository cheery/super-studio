#!/usr/bin/env python3
"""Build `Robottipreeria` — Ennio Morricone in Space (`E Phrygian → D Dorian → E Phrygian`).

A ~3-minute cinematic Sci-Fi Spaghetti Western showcasing how ONE memorable 4-note
Phrygian motif (`E - G - F - E`) transforms across shifting harmonies, modal
modulation, and space-robot orchestration (Steel Dobro, Jaw Harp, CNC Stepper Motor,
Ghostly Theremin, Cathedral Choir, Canyon War Brass, Iron Anvil, Moog Sub, War Toms).

Usage:
  python3 tools/songs/build_robottipreeria.py
"""
from __future__ import annotations

import shutil
import sys
import wave
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from engine.wasm_cartridge import resolve_cartridge
from ui.commands import CommandBus
from ui.server import StudioApp

PROJECT_DIR = Path.home() / "super-studio-projects" / "robottipreeria"
EARCHECK_WAV = Path("/tmp/robottipreeria_earcheck.wav")
BPM = 92.0


def _preset_knobs(cartridge_id: str, preset_id: str, overrides: dict[str, float] | None = None) -> dict[str, float]:
    cart = resolve_cartridge(cartridge_id)
    knobs = {k.id: float(k.default) for k in cart.knobs}
    for pr in cart.presets:
        if pr.id == preset_id:
            for k, v in pr.knobs.items():
                knobs[k] = float(v)
            break
    if overrides:
        knobs.update(overrides)
    return knobs


def _note(start: float, dur: float, pitch: int, vel: int = 84) -> dict[str, Any]:
    return {
        "start_beat": round(float(start), 4),
        "dur_beats": round(max(0.0625, float(dur)), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }


def _chord_block(start: float, dur: float, pitches: list[int], vel: int = 76, strum: float = 0.0) -> list[dict[str, Any]]:
    out = []
    for i, p in enumerate(pitches):
        st = start + i * strum
        out.append(_note(st, max(0.25, dur - i * strum), p, vel - min(8, i * 2)))
    return out


# ---------------------------------------------------------------------------
# Harmonic Chord Palettes (Smooth Voice-Led, Zero Clashes)
# ---------------------------------------------------------------------------
CHORDS = {
    "Em":  [52, 55, 59],      # E3 G3 B3
    "Em9": [52, 55, 59, 66],  # E3 G3 B3 F#4 (only for lush space shimmer? No — keep pure Phrygian: E3 B3 F#? NO! Use E3 G3 B3 D4 / E3 B3 D4 G4!)
    "Em7": [52, 55, 59, 62],  # E3 G3 B3 D4 (100% pure E Phrygian!)
    "F":   [53, 57, 60],      # F3 A3 C4 (Phrygian bII!)
    "Fmaj7": [53, 57, 60, 64],
    "E":   [52, 56, 59],      # E3 G#3 B3 (Spanish Phrygian Dominant / Picardy I!)
    "C":   [48, 52, 55],      # C3 E3 G3 (VI)
    "Dm":  [50, 53, 57],      # D3 F3 A3 (vii in E Phrygian / i in D Dorian!)
    "Dm9": [50, 53, 57, 64],  # D3 F3 A3 E4 (100% pure D Dorian!)
    "G":   [50, 55, 59],      # D3 G3 B3 (Smooth VL IV in D Dorian!)
    "Am":  [52, 57, 60],      # E3 A3 C4 (Smooth VL v in D Dorian!)
}

ROOTS = {
    "Em": 40, "Em7": 40, "F": 41, "Fmaj7": 41, "E": 40,
    "C": 36, "Dm": 38, "Dm9": 38, "G": 43, "Am": 45,
}


def _motif_a(bar_start: float, pitches: tuple[int, int, int, int], vel: int = 86, legato: float = 0.0) -> list[dict[str, Any]]:
    """Signature 4-note Morricone motif: short-short-accent-resolve (`0, 1.5, 2.0, 3.0`)."""
    p0, p1, p2, p3 = pitches
    return [
        _note(bar_start + 0.0, 1.35 + legato, p0, vel),
        _note(bar_start + 1.5, 0.45 + legato, p1, vel + 4),
        _note(bar_start + 2.0, 0.90 + legato, p2, vel + 8),
        _note(bar_start + 3.0, 1.00 if legato == 0 else 1.20, p3, vel - 4),
    ]


def _gallop_jaw_harp(roots_per_bar: list[int], vel: int = 76) -> list[dict[str, Any]]:
    """Morricone mechanical horse-gallop Jaw Harp (`1 + a 2 + 3 + a 4`)."""
    notes: list[dict[str, Any]] = []
    for bar, r in enumerate(roots_per_bar):
        b = bar * 4.0
        # Classic dotted-Western bounce on root + fifth/octave
        notes.extend([
            _note(b + 0.0, 0.35, r, vel + 6),
            _note(b + 0.75, 0.22, r, vel - 8),
            _note(b + 1.0, 0.35, r + 12, vel),
            _note(b + 2.0, 0.35, r, vel + 4),
            _note(b + 2.75, 0.22, r, vel - 10),
            _note(b + 3.0, 0.35, r + 7, vel - 2),
        ])
    return notes


def _gallop_drums(bars: int, *, intense: bool = False, halftime: bool = False) -> list[dict[str, Any]]:
    """Dusty Western rimshot/snare + kick + ride groove (GM drum pitches)."""
    notes: list[dict[str, Any]] = []
    for bar in range(bars):
        b = bar * 4.0
        if halftime:
            notes.extend([
                _note(b + 0.0, 0.4, 36, 86),   # Kick
                _note(b + 2.0, 0.3, 37, 72),   # Rimshot
                _note(b + 3.5, 0.25, 36, 62),  # Pickup kick
            ])
            continue
        # Gallop kick + rimshot/snare
        notes.extend([
            _note(b + 0.0, 0.35, 36, 94 if intense else 82),
            _note(b + 0.75, 0.20, 36, 70 if intense else 58),
            _note(b + 1.0, 0.30, 38 if intense else 37, 86 if intense else 74),
            _note(b + 2.0, 0.35, 36, 88 if intense else 78),
            _note(b + 2.75, 0.20, 36, 68 if intense else 56),
            _note(b + 3.0, 0.30, 38 if intense else 37, 90 if intense else 76),
        ])
        if intense:
            for s in range(8):
                notes.append(_note(b + s * 0.5, 0.25, 51 if s % 2 == 0 else 42, 62 if s % 2 == 0 else 46))
            if bar == 0:
                notes.append(_note(b + 0.0, 1.5, 49, 84))  # Crash on section impact
            if bar == bars - 1:
                notes.extend([
                    _note(b + 3.25, 0.2, 38, 76),
                    _note(b + 3.5, 0.2, 38, 84),
                    _note(b + 3.75, 0.2, 38, 92),
                ])
        else:
            for s in (0.5, 1.5, 2.5, 3.5):
                notes.append(_note(b + s, 0.2, 42, 44))
    return notes


def _war_tom_pulse(roots_per_bar: list[int], *, intense: bool = False) -> list[dict[str, Any]]:
    """Deep desert canyon War Tom accents anchoring bar downbeats and horse gallop."""
    notes: list[dict[str, Any]] = []
    for bar, r in enumerate(roots_per_bar):
        b = bar * 4.0
        p_lo = r - 12 if r >= 48 else r
        notes.append(_note(b + 0.0, 0.8, p_lo, 92 if intense else 78))
        notes.append(_note(b + 2.5, 0.5, p_lo, 74 if intense else 62))
        if intense:
            notes.append(_note(b + 3.5, 0.4, p_lo + 7, 78))
    return notes


def _bass_line(prog: list[str], *, sustained: bool = False) -> list[dict[str, Any]]:
    """Deep Minimoog analog space-bass anchoring the exact chord root every bar."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b = bar * 4.0
        r = ROOTS[ch] - 12  # E1=28, F1=29, D1=26, C1=24? Keep in sweet 28..45 (E1..A2)!
        if r < 28:
            r += 12
        if sustained:
            notes.append(_note(b + 0.0, 3.85, r, 86))
        else:
            notes.extend([
                _note(b + 0.0, 1.85, r, 90),
                _note(b + 2.0, 0.85, r, 78),
                _note(b + 3.0, 0.85, r + 7 if bar % 2 == 1 else r, 74),
            ])
    return notes


def _choir_pad(prog: list[str], vel: int = 72) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        notes.extend(_chord_block(bar * 4.0, 3.9, CHORDS[ch], vel=vel))
    return notes


def _dobro_chords_and_twang(prog: list[str], vel: int = 78) -> list[dict[str, Any]]:
    """Sparse Spaghetti Western Steel Dobro arpeggio + twangy strum."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b = bar * 4.0
        voic = [p + 0 for p in CHORDS[ch]]
        notes.extend(_chord_block(b + 0.0, 1.8, voic, vel=vel, strum=0.06))
        # Dusty picking echo on beats 2.5 & 3.5
        notes.append(_note(b + 2.5, 0.8, voic[-1] + 12 if voic[-1] < 62 else voic[-1], vel - 8))
        notes.append(_note(b + 3.5, 0.5, voic[1], vel - 12))
    return notes


def _stepper_ticks(prog: list[str], *, lead_response: bool = False) -> list[dict[str, Any]]:
    """CNC Stepper Motor (`NEMA-17` / `Laser Servo`) mechanical counter-rhythms in high space register."""
    notes: list[dict[str, Any]] = []
    for bar, ch in enumerate(prog):
        b = bar * 4.0
        voic = CHORDS[ch]
        hi = [p + 12 for p in voic]
        if not lead_response:
            # Crisp mechanical servo pulse on offbeats (leaves beats 0..2 wide open for Motif A!)
            notes.extend([
                _note(b + 2.5, 0.22, hi[0], 68),
                _note(b + 2.75, 0.22, hi[1], 74),
                _note(b + 3.0, 0.35, hi[2], 78),
                _note(b + 3.5, 0.25, hi[1], 66),
            ])
        else:
            # Echoing robotic arpeggio answer in bars 1, 3, 5, 7 (call-and-response with Theremin!)
            if bar % 2 == 1:
                notes.extend([
                    _note(b + 0.0, 0.22, hi[0], 76),
                    _note(b + 0.25, 0.22, hi[2], 72),
                    _note(b + 0.5, 0.45, hi[1], 80),
                    _note(b + 1.5, 0.22, hi[2], 78),
                    _note(b + 1.75, 0.22, hi[1], 74),
                    _note(b + 2.0, 0.85, hi[0], 82),
                ])
            else:
                notes.extend([
                    _note(b + 3.0, 0.22, hi[1], 66),
                    _note(b + 3.25, 0.22, hi[2], 72),
                    _note(b + 3.5, 0.40, hi[0] + 12, 74),
                ])
    return notes


def build_song() -> None:
    if PROJECT_DIR.exists():
        shutil.rmtree(PROJECT_DIR)
    PROJECT_DIR.mkdir(parents=True, exist_ok=True)

    app = StudioApp(PROJECT_DIR, clean_starter=True)
    bus = CommandBus(app)
    g = app.graph

    # Project metadata: 92 BPM, E phrygian, Title
    bpm_node = g.get_tag_node("project.bpm")
    if bpm_node is not None:
        bp = bpm_node.payload_copy()
        bp["value"] = Decimal(str(BPM))
        g.update_node(bpm_node.id, bp)
    key_node = g.get_tag_node("project.key")
    if key_node is not None:
        kp = key_node.payload_copy()
        kp["value"] = "E phrygian"
        g.update_node(key_node.id, kp)
    tn = g.create_node("text", {"value": "Robottipreeria", "role": "title"}, name="Song Title")
    g.bind_tag("project.title", tn.id)

    # -----------------------------------------------------------------------
    # 1. Voices (Morricone in Space Orchestra)
    # -----------------------------------------------------------------------
    def _voice(name: str, cart_id: str, preset_id: str, overrides: dict[str, float] | None = None) -> str:
        knobs = _preset_knobs(cart_id, preset_id, overrides)
        vn = g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "engine_id": "wasm_synth",
                "model_ref": cart_id,
                "default_params": {
                    "cartridge_id": cart_id,
                    "preset": preset_id,
                    "knobs": knobs,
                },
            },
            name=name,
        )
        return vn.id

    v_bass = _voice("Moog Space Bass", "gestate_moog_sub_v1", "minimoog_bass", {"cutoff": 0.44, "fat": 0.62})
    v_dobro = _voice("Steel Dobro", "gestate_bottleneck_v1", "steel_dobro", {"reverb_mix": 0.28})
    v_harp = _voice("Jaw Harp (Munniharppu)", "gestate_sproing_v1", "jaw_harp", {"twang": 0.72, "room_mix": 0.14})
    v_stepper = _voice("Robot Stepper (NEMA-17)", "gestate_stepper_v1", "laser_servo", {"microstep": 0.64, "room_mix": 0.22})
    v_theremin = _voice("Space Theremin", "gestate_theremin_v1", "ghost_antenna", {"glide": 0.62, "vibrato": 0.56, "space_mix": 0.36})
    v_choir = _voice("Cathedral Choir", "gestate_choir_v1", "dark_cinema_choir", {"vowel": 0.68, "hall": 0.52})
    v_brass = _voice("Canyon War Brass", "gestate_war_brass_v1", "dune_braaam", {"blare": 0.62, "swell": 0.58, "hall": 0.48})
    v_anvil = _voice("Iron Anvil Bell", "gestate_monolith_bell_v1", "iron_anvil", {"decay_knob": 0.86, "abyss": 0.62})
    v_tom = _voice("Canyon War Tom", "gestate_membrane_v1", "war_tom", {"skin_decay": 0.58, "room_mix": 0.28})
    v_drums = _voice("Desert Drums", "gestate_drums_v1", "crisp_studio", {"punch": 0.58, "room_mix": 0.16})

    # -----------------------------------------------------------------------
    # 2. Mixer Channels (Carved Frequency + Stereo + Depth Pockets!)
    # -----------------------------------------------------------------------
    bd = g.nodes(kind="mix_board")[0]
    ch_room = next(n for n in g.nodes(kind="mix_channel") if n.payload.get("channel_key") == "studio_room")

    # Configure rich Desert Canyon Reverb on Studio Room
    room_fx_id = ch_room.payload.get("fx_chain_node_id")
    if room_fx_id and room_fx_id in g:
        g.update_node(room_fx_id, {
            "preset": "studio_room_send",
            "modules": [
                {"type": "hpf", "enabled": True, "freq_hz": 200},
                {"type": "room", "enabled": True, "decay_sec": 2.3, "wet": 1.0},
            ],
        })
    rp = ch_room.payload_copy()
    rp["gain_db"] = Decimal("-2.5")
    if rp.get("gain_node_id") and rp["gain_node_id"] in g:
        gd = g.get(rp["gain_node_id"]).payload_copy()
        gd["value"] = Decimal("-2.5")
        g.update_node(rp["gain_node_id"], gd)
    g.update_node(ch_room.id, rp)

    def _dec(val: float, unit: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}).id

    def _add_channel(name: str, ch_key: str, gain_db: float, pan: float, fx_mods: list[dict[str, Any]], room_send: float) -> str:
        fx = g.create_node("fx_chain", {"preset": "custom", "modules": fx_mods}, name=f"{name} FX")
        sends = []
        if room_send > 0.0:
            sends.append({
                "target_channel_id": ch_room.id,
                "level": Decimal(str(room_send)),
                "level_node_id": _dec(room_send, "ratio"),
                "pre_fader": False,
            })
        ch = g.create_node(
            "mix_channel",
            {
                "name": name,
                "channel_key": ch_key,
                "gain_db": Decimal(str(gain_db)),
                "pan": Decimal(str(pan)),
                "mute": False,
                "solo": False,
                "gain_node_id": _dec(gain_db, "db"),
                "pan_node_id": _dec(pan, "pan"),
                "fx_chain_node_id": fx.id,
                "sends": sends,
            },
            name=name,
        )
        bp = g.get(bd.id).payload_copy()
        bp["channel_ids"] = [*bp.get("channel_ids", []), ch.id]
        g.update_node(bd.id, bp)
        return ch.id

    ch_theremin = _add_channel("Space Theremin", "theremin", -2.0, -0.16, [
        {"type": "hpf", "enabled": True, "freq_hz": 220},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.5, "high_db": 1.5},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 2.4, "attack_ms": 14.0, "release_ms": 150.0},
    ], room_send=0.38)
    _add_channel("Steel Dobro", "dobro", -2.0, -0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 1.5, "high_db": 2.0},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 2.8, "attack_ms": 10.0, "release_ms": 120.0},
    ], room_send=0.30)
    _add_channel("Robot Stepper", "stepper", -6.5, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 260},
        {"type": "eq3", "enabled": True, "low_db": -3.0, "mid_db": -1.0, "high_db": 2.0},
        {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 3.0, "attack_ms": 8.0, "release_ms": 90.0},
    ], room_send=0.22)
    _add_channel("Jaw Harp", "jaw_harp", -6.0, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 160},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 1.0, "high_db": 1.5},
    ], room_send=0.18)
    _add_channel("Cathedral Choir", "choir", -4.5, 0.14, [
        {"type": "hpf", "enabled": True, "freq_hz": 115},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": -2.5, "high_db": 1.2},
        {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 2.5, "attack_ms": 20.0, "release_ms": 180.0},
        {"type": "comp", "enabled": True, "threshold_db": -22.0, "ratio": 2.5, "attack_ms": 16.0, "release_ms": 180.0, "sidechain_node_id": ch_theremin},
    ], room_send=0.46)
    _add_channel("Canyon War Brass", "brass", -8.0, -0.08, [
        {"type": "hpf", "enabled": True, "freq_hz": 55},
        {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": -2.5, "high_db": -1.0},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.0, "attack_ms": 18.0, "release_ms": 180.0},
    ], room_send=0.34)
    _add_channel("Iron Anvil Bell", "anvil", -5.5, -0.46, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.0, "high_db": 1.5},
    ], room_send=0.48)
    _add_channel("Moog Space Bass", "bass", -4.0, 0.0, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": -2.0, "high_db": -3.0},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 3.2, "attack_ms": 12.0, "release_ms": 120.0},
    ], room_send=0.0)
    _add_channel("Western Drums", "drums", -4.0, 0.0, [
        {"type": "hpf", "enabled": True, "freq_hz": 36},
        {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": -0.5, "high_db": 1.2},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.8, "attack_ms": 10.0, "release_ms": 100.0},
    ], room_send=0.22)

    # -----------------------------------------------------------------------
    # 3. Track Lanes
    # -----------------------------------------------------------------------
    tr = g.get("track_song")
    tp = tr.payload_copy()
    tp["lanes"] = [
        {"lane_id": "lane_theremin", "label": "Space Theremin", "default_channel": "theremin", "default_voice_id": v_theremin},
        {"lane_id": "lane_dobro", "label": "Steel Dobro", "default_channel": "dobro", "default_voice_id": v_dobro},
        {"lane_id": "lane_stepper", "label": "Robot Stepper", "default_channel": "stepper", "default_voice_id": v_stepper},
        {"lane_id": "lane_harp", "label": "Jaw Harp", "default_channel": "jaw_harp", "default_voice_id": v_harp},
        {"lane_id": "lane_choir", "label": "Cathedral Choir", "default_channel": "choir", "default_voice_id": v_choir},
        {"lane_id": "lane_brass", "label": "Canyon Brass", "default_channel": "brass", "default_voice_id": v_brass},
        {"lane_id": "lane_anvil", "label": "Iron Anvil", "default_channel": "anvil", "default_voice_id": v_anvil},
        {"lane_id": "lane_bass", "label": "Moog Bass", "default_channel": "bass", "default_voice_id": v_bass},
        {"lane_id": "lane_drums", "label": "Western Drums", "default_channel": "drums", "default_voice_id": v_drums},
        {"lane_id": "lane_tom", "label": "War Tom", "default_channel": "drums", "default_voice_id": v_tom},
        {"lane_id": "lane_auto", "label": "Automation", "default_channel": "master"},
    ]
    g.update_node(tr.id, tp)

    def _mk_phrase(name: str, bars: int, notes: list[dict[str, Any]], key_changes: list[dict[str, Any]] | None = None) -> str:
        pl: dict[str, Any] = {"name": name, "length_bars": bars, "time_sig": "4/4", "notes": notes}
        if key_changes:
            pl["key_changes"] = key_changes
        return g.create_node("phrase", pl, name=name).id

    clips_to_place: list[tuple[str, float, str, str, float, float]] = []

    def _add(lane: str, beat: float, phr_id: str, voice_id: str, fi: float = 0.0, fo: float = 0.0) -> None:
        clips_to_place.append((lane, beat, phr_id, voice_id, fi, fo))

    # -----------------------------------------------------------------------
    # SECTION 1: INTRO — Tyhjä Horisontti (b = 0..32, 8 bars, E Phrygian)
    # -----------------------------------------------------------------------
    prog_intro = ["Em", "Em", "F", "Em", "Em", "F", "Dm", "Em"]
    p_intro_anvil = _mk_phrase("Intro — Anvil Tolls", 8, [
        _note(0.0, 4.0, 52, 76), _note(8.0, 4.0, 53, 74), _note(16.0, 4.0, 52, 78), _note(24.0, 4.0, 50, 72),
    ])
    p_intro_bass = _mk_phrase("Intro — Desert Drone", 8, _bass_line(prog_intro, sustained=True))
    p_intro_dobro = _mk_phrase("Intro — Lone Dobro", 8, [
        *_chord_block(0.0, 3.5, [40, 47, 52, 55], vel=72, strum=0.10),
        *_chord_block(8.0, 3.5, [41, 48, 53, 57], vel=74, strum=0.10),
        *_chord_block(12.0, 3.5, [40, 47, 52, 55], vel=70, strum=0.08),
        *_chord_block(20.0, 3.5, [41, 48, 53, 57], vel=74, strum=0.10),
        *_chord_block(24.0, 3.5, [38, 45, 50, 53], vel=72, strum=0.10),
        *_chord_block(28.0, 3.5, [40, 47, 52, 55], vel=74, strum=0.08),
    ])
    # Theremin enters at Bar 5 (b=16) introducing Motif A (`E4 - G4 - F4 - E4`)!
    p_intro_th = _mk_phrase("Motif A — Intro Theremin", 8, [
        *_motif_a(16.0, (64, 67, 65, 64), vel=72, legato=0.18),
        *_motif_a(20.0, (65, 69, 67, 65), vel=76, legato=0.18),
        *_motif_a(24.0, (62, 65, 64, 62), vel=74, legato=0.18),
        _note(28.0, 3.6, 64, 70),
    ])
    _add("lane_anvil", 0.0, p_intro_anvil, v_anvil)
    _add("lane_bass", 0.0, p_intro_bass, v_bass, fi=0.6)
    _add("lane_dobro", 0.0, p_intro_dobro, v_dobro)
    _add("lane_theremin", 0.0, p_intro_th, v_theremin, fi=0.25)

    # -----------------------------------------------------------------------
    # SECTION 2: A1 — Robottipreeria Herää (b = 32..64, 8 bars, E Phrygian)
    # -----------------------------------------------------------------------
    prog_a1 = ["Em", "F", "Em", "F", "C", "Dm", "F", "Em"]
    p_a1_bass = _mk_phrase("A1 — Bass Gallop", 8, _bass_line(prog_a1))
    p_a1_harp = _mk_phrase("A1 — Jaw Harp Gallop", 8, _gallop_jaw_harp([ROOTS[c] for c in prog_a1], vel=74))
    p_a1_drums = _mk_phrase("A1 — Desert Gallop Drums", 8, _gallop_drums(8, intense=False))
    p_a1_tom = _mk_phrase("A1 — War Tom Pulse", 8, _war_tom_pulse([ROOTS[c] for c in prog_a1], intense=False))
    p_a1_stepper = _mk_phrase("A1 — Robot Stepper Ticks", 8, _stepper_ticks(prog_a1, lead_response=False))
    # Dobro carries Motif A clearly across all 8 bars of changing harmony!
    p_a1_dobro = _mk_phrase("Motif A — A1 Steel Dobro", 8, [
        *_motif_a(0.0,  (64, 67, 65, 64), vel=84),  # Em: E-G-F-E
        *_motif_a(4.0,  (65, 69, 67, 65), vel=86),  # F:  F-A-G-F
        *_motif_a(8.0,  (64, 67, 65, 64), vel=84),  # Em: E-G-F-E
        *_motif_a(12.0, (65, 69, 71, 69), vel=88),  # F:  lift toward B-A!
        *_motif_a(16.0, (60, 64, 62, 60), vel=84),  # C:  C-E-D-C
        *_motif_a(20.0, (62, 65, 64, 62), vel=86),  # Dm: D-F-E-D
        *_motif_a(24.0, (65, 69, 67, 65), vel=90),  # F:  tension peak!
        *_motif_a(28.0, (64, 67, 65, 64), vel=84),  # Em: home!
    ])
    _add("lane_bass", 32.0, p_a1_bass, v_bass)
    _add("lane_harp", 32.0, p_a1_harp, v_harp)
    _add("lane_drums", 32.0, p_a1_drums, v_drums)
    _add("lane_tom", 32.0, p_a1_tom, v_tom)
    _add("lane_stepper", 32.0, p_a1_stepper, v_stepper)
    _add("lane_dobro", 32.0, p_a1_dobro, v_dobro)

    # -----------------------------------------------------------------------
    # SECTION 3: A2 — Kaksintaistelu (b = 64..96, 8 bars, E Phrygian + Picardy I!)
    # -----------------------------------------------------------------------
    prog_a2 = ["Em", "F", "E", "F", "C", "Dm", "F", "E"]
    p_a2_bass = _mk_phrase("A2 — Duel Bass", 8, _bass_line(prog_a2))
    p_a2_choir = _mk_phrase("A2 — Duel Choir", 8, _choir_pad(prog_a2, vel=74))
    p_a2_harp = _mk_phrase("A2 — Duel Jaw Harp", 8, _gallop_jaw_harp([ROOTS[c] for c in prog_a2], vel=76))
    p_a2_drums = _mk_phrase("A2 — Duel Drums", 8, _gallop_drums(8, intense=True))
    p_a2_tom = _mk_phrase("A2 — Duel War Tom", 8, _war_tom_pulse([ROOTS[c] for c in prog_a2], intense=True))
    p_a2_stepper = _mk_phrase("A2 — Stepper Response", 8, _stepper_ticks(prog_a2, lead_response=True))
    p_a2_brass = _mk_phrase("A2 — Canyon Brass Swells", 8, [
        *_chord_block(8.0, 3.6, [40, 47, 56], vel=82),   # Bar 3: blazing Picardy E major!
        *_chord_block(24.0, 3.6, [41, 48, 57], vel=84),  # Bar 7: scorching Phrygian F!
        *_chord_block(28.0, 3.6, [40, 47, 56], vel=86),  # Bar 8: Spanish Picardy E!
    ])
    # Theremin high call-and-response with Picardy G#5 fire!
    p_a2_th = _mk_phrase("Motif A — A2 Theremin Duel", 8, [
        *_motif_a(0.0,  (76, 79, 77, 76), vel=82, legato=0.18),  # Em: E5-G5-F5-E5
        *_motif_a(8.0,  (76, 80, 77, 76), vel=88, legato=0.18),  # Picardy I: E5-G#5-F5-E5!!
        *_motif_a(16.0, (72, 76, 74, 72), vel=82, legato=0.18),  # C: C5-E5-D5-C5
        *_motif_a(24.0, (77, 81, 79, 77), vel=88, legato=0.18),  # F: F5-A5-G5-F5
        _note(28.0, 3.8, 76, 84),                                 # E5 dramatic hold
    ])
    p_a2_anvil = _mk_phrase("A2 — Duel Anvil", 8, [_note(8.0, 3.5, 52, 82), _note(24.0, 3.5, 53, 84)])
    _add("lane_bass", 64.0, p_a2_bass, v_bass)
    _add("lane_choir", 64.0, p_a2_choir, v_choir)
    _add("lane_harp", 64.0, p_a2_harp, v_harp)
    _add("lane_drums", 64.0, p_a2_drums, v_drums)
    _add("lane_tom", 64.0, p_a2_tom, v_tom)
    _add("lane_stepper", 64.0, p_a2_stepper, v_stepper)
    _add("lane_brass", 64.0, p_a2_brass, v_brass)
    _add("lane_theremin", 64.0, p_a2_th, v_theremin)
    _add("lane_anvil", 64.0, p_a2_anvil, v_anvil)

    # -----------------------------------------------------------------------
    # SECTION 4: B — Avaruussilta (b = 96..128, 8 bars, E Phrygian -> D Dorian!)
    # -----------------------------------------------------------------------
    prog_b = ["Em", "C", "Dm", "Dm", "G", "C", "G", "Dm9"]
    kc_b = [{"bar": 1, "key": "E phrygian"}, {"bar": 4, "key": "D dorian"}]
    p_b_bass = _mk_phrase("B — Orbit Bridge Bass", 8, _bass_line(prog_b, sustained=True), kc_b)
    p_b_choir = _mk_phrase("B — Modulation Choir (E Phr -> D Dor)", 8, _choir_pad(prog_b, vel=76), kc_b)
    p_b_dobro = _mk_phrase("B — Orbit Dobro Arps", 8, _dobro_chords_and_twang(prog_b, vel=74), kc_b)
    p_b_drums = _mk_phrase("B — Half-Time Heartbeat", 8, _gallop_drums(8, halftime=True), kc_b)
    # Theremin transforms Motif A into soaring D Dorian Sunset (hitting bright B5!)
    p_b_th = _mk_phrase("Motif A — B Dorian Orbit", 8, [
        *_motif_a(0.0,  (64, 67, 65, 64), vel=76, legato=0.18),  # Em
        _note(4.0, 3.6, 67, 78),                                  # C (G4)
        _note(8.0, 3.8, 69, 80),                                  # Dm pivot (A4)
        *_motif_a(12.0, (74, 77, 79, 81), vel=82, legato=0.20),  # D Dorian lift: D5-F5-G5-A5
        _note(16.0, 3.8, 83, 88),                                 # G (IV): B5 DORIAN SUNBEAM!!
        *_motif_a(20.0, (79, 81, 79, 76), vel=82, legato=0.18),  # C: G5-A5-G5-E5
        _note(24.0, 3.8, 83, 86),                                 # G (IV): B5
        _note(28.0, 3.8, 74, 80),                                 # Dm9 home: D5
    ], kc_b)
    _add("lane_bass", 96.0, p_b_bass, v_bass)
    _add("lane_choir", 96.0, p_b_choir, v_choir)
    _add("lane_dobro", 96.0, p_b_dobro, v_dobro)
    _add("lane_drums", 96.0, p_b_drums, v_drums)
    _add("lane_theremin", 96.0, p_b_th, v_theremin)

    # -----------------------------------------------------------------------
    # SECTION 5A: C1 — Tähtisumun Huipennus Pt 1 (b = 128..160, 8 bars, D Dorian -> E)
    # -----------------------------------------------------------------------
    prog_c1 = ["Dm", "G", "C", "G", "Dm", "G", "Am", "E"]
    kc_c1 = [{"bar": 1, "key": "D dorian"}, {"bar": 8, "key": "E phrygian"}]
    p_c1_bass = _mk_phrase("C1 — Dorian Gallop Bass", 8, _bass_line(prog_c1), kc_c1)
    p_c1_choir = _mk_phrase("C1 — Dorian Choir", 8, _choir_pad(prog_c1, vel=78), kc_c1)
    p_c1_dobro = _mk_phrase("C1 — Dorian Dobro", 8, _dobro_chords_and_twang(prog_c1, vel=80), kc_c1)
    p_c1_harp = _mk_phrase("C1 — Dorian Jaw Harp", 8, _gallop_jaw_harp([ROOTS[c] for c in prog_c1], vel=76), kc_c1)
    p_c1_drums = _mk_phrase("C1 — Dorian Full Drums", 8, _gallop_drums(8, intense=True), kc_c1)
    p_c1_tom = _mk_phrase("C1 — Dorian War Toms", 8, _war_tom_pulse([ROOTS[c] for c in prog_c1], intense=True), kc_c1)
    p_c1_stepper = _mk_phrase("C1 — Dorian Stepper", 8, _stepper_ticks(prog_c1, lead_response=True), kc_c1)
    p_c1_th = _mk_phrase("Motif A — C1 Dorian Soar", 8, [
        *_motif_a(0.0,  (74, 77, 79, 74), vel=84, legato=0.18),  # Dm
        *_motif_a(4.0,  (79, 83, 81, 79), vel=88, legato=0.18),  # G (IV): B5 peak!
        *_motif_a(12.0, (79, 83, 81, 79), vel=88, legato=0.18),  # G (IV)
        *_motif_a(16.0, (74, 77, 79, 81), vel=86, legato=0.18),  # Dm rise
        _note(20.0, 3.8, 83, 90),                                 # G: radiant B5!
        _note(24.0, 3.8, 81, 86),                                 # Am: A5
        _note(28.0, 3.8, 80, 90),                                 # E (Picardy pivot back!): G#5!!
    ], kc_c1)
    _add("lane_bass", 128.0, p_c1_bass, v_bass)
    _add("lane_choir", 128.0, p_c1_choir, v_choir)
    _add("lane_dobro", 128.0, p_c1_dobro, v_dobro)
    _add("lane_harp", 128.0, p_c1_harp, v_harp)
    _add("lane_drums", 128.0, p_c1_drums, v_drums)
    _add("lane_tom", 128.0, p_c1_tom, v_tom)
    _add("lane_stepper", 128.0, p_c1_stepper, v_stepper)
    _add("lane_theremin", 128.0, p_c1_th, v_theremin)

    # -----------------------------------------------------------------------
    # SECTION 5B: C2 — Grand E Phrygian Climax (b = 160..192, 8 bars)
    # -----------------------------------------------------------------------
    prog_c2 = ["Em", "F", "E", "F", "C", "Dm", "F", "Em"]
    p_c2_bass = _mk_phrase("C2 — Climax Bass", 8, _bass_line(prog_c2))
    p_c2_choir = _mk_phrase("C2 — Climax Choir", 8, _choir_pad(prog_c2, vel=82))
    p_c2_dobro = _mk_phrase("C2 — Climax Dobro", 8, _dobro_chords_and_twang(prog_c2, vel=82))
    p_c2_harp = _mk_phrase("C2 — Climax Jaw Harp", 8, _gallop_jaw_harp([ROOTS[c] for c in prog_c2], vel=78))
    p_c2_drums = _mk_phrase("C2 — Climax Drums", 8, _gallop_drums(8, intense=True))
    p_c2_tom = _mk_phrase("C2 — Climax War Toms", 8, _war_tom_pulse([ROOTS[c] for c in prog_c2], intense=True))
    p_c2_stepper = _mk_phrase("C2 — Climax Stepper", 8, _stepper_ticks(prog_c2, lead_response=True))
    p_c2_brass = _mk_phrase("C2 — Climax War Brass", 8, [
        *_chord_block(0.0, 3.6, [40, 47, 55], vel=86),   # Bar 1 Em impact!
        *_chord_block(8.0, 3.6, [40, 47, 56], vel=88),   # Bar 3 Picardy E!
        *_chord_block(24.0, 3.6, [41, 48, 57], vel=90),  # Bar 7 scorching F!
        *_chord_block(28.0, 3.8, [40, 47, 52], vel=84),  # Bar 8 Em resolution!
    ])
    p_c2_anvil = _mk_phrase("C2 — Climax Anvil", 8, [
        _note(0.0, 3.5, 52, 86), _note(8.0, 3.5, 52, 86), _note(16.0, 3.5, 48, 82), _note(24.0, 3.5, 53, 88),
    ])
    p_c2_th = _mk_phrase("Motif A — C2 Final Summit", 8, [
        *_motif_a(0.0,  (76, 79, 77, 76), vel=88, legato=0.18),  # Em
        *_motif_a(4.0,  (77, 81, 79, 77), vel=90, legato=0.18),  # F
        *_motif_a(8.0,  (76, 80, 77, 76), vel=92, legato=0.18),  # Picardy E!
        *_motif_a(12.0, (77, 81, 83, 81), vel=90, legato=0.18),  # F soar!
        *_motif_a(16.0, (72, 76, 74, 72), vel=86, legato=0.18),  # C
        *_motif_a(20.0, (74, 77, 76, 74), vel=88, legato=0.18),  # Dm
        *_motif_a(24.0, (77, 81, 79, 77), vel=92, legato=0.18),  # F peak!
        _note(28.0, 3.9, 76, 86),                                 # E5 grand landing
    ])
    _add("lane_bass", 160.0, p_c2_bass, v_bass)
    _add("lane_choir", 160.0, p_c2_choir, v_choir)
    _add("lane_dobro", 160.0, p_c2_dobro, v_dobro)
    _add("lane_harp", 160.0, p_c2_harp, v_harp)
    _add("lane_drums", 160.0, p_c2_drums, v_drums)
    _add("lane_tom", 160.0, p_c2_tom, v_tom)
    _add("lane_stepper", 160.0, p_c2_stepper, v_stepper)
    _add("lane_brass", 160.0, p_c2_brass, v_brass)
    _add("lane_anvil", 160.0, p_c2_anvil, v_anvil)
    _add("lane_theremin", 160.0, p_c2_th, v_theremin)

    # -----------------------------------------------------------------------
    # SECTION 6: OUTRO — Ruostunut Auringonlasku (b = 192..224, 8 bars + Ritardando!)
    # -----------------------------------------------------------------------
    p_out_choir = _mk_phrase("Outro — Space Choir Sunset", 8, [
        *_chord_block(0.0, 7.8, CHORDS["Fmaj7"], vel=72),
        *_chord_block(8.0, 7.8, CHORDS["Dm"], vel=66),
        *_chord_block(16.0, 14.0, CHORDS["Em7"], vel=62),
    ])
    p_out_bass = _mk_phrase("Outro — Deep Sub Home", 8, [
        _note(0.0, 7.8, 29, 80),   # F1
        _note(8.0, 7.8, 38, 76),   # D2
        _note(16.0, 14.0, 28, 74), # E1
    ])
    p_out_dobro = _mk_phrase("Outro — Final Dobro Echo", 8, [
        *_chord_block(0.0, 3.8, [41, 48, 53, 57], vel=70, strum=0.12),
        *_chord_block(8.0, 3.8, [38, 45, 50, 53], vel=66, strum=0.12),
        _note(16.0, 3.5, 40, 66),
        _note(18.0, 3.5, 47, 60),
        _note(20.0, 6.0, 52, 58),
        _note(22.0, 6.0, 55, 52),
    ])
    p_out_anvil = _mk_phrase("Outro — Lonely Anvil", 8, [
        _note(0.0, 4.0, 53, 72), _note(8.0, 4.0, 50, 66), _note(16.0, 6.0, 52, 64),
    ])
    p_out_harp = _mk_phrase("Outro — Last Jaw Harp", 8, [
        _note(0.0, 0.5, 41, 62), _note(2.0, 0.5, 41, 52), _note(16.0, 0.8, 40, 50),
    ])
    p_out_stepper = _mk_phrase("Outro — Robot Power-Down", 8, [
        _note(4.0, 0.3, 69, 60), _note(4.5, 0.3, 67, 56), _note(5.0, 0.6, 65, 52),
        _note(12.0, 0.4, 65, 52), _note(12.75, 0.4, 64, 48), _note(13.5, 0.8, 62, 44),
        _note(20.0, 0.6, 67, 46), _note(21.0, 0.6, 65, 42), _note(22.0, 2.5, 64, 38),
    ])
    # Final ghost whisper of Motif A (`E - G - F - E`) dissolving into space!
    p_out_th = _mk_phrase("Motif A — Outro Farewell", 8, [
        _note(2.0, 4.5, 69, 68),                              # A4 over Fmaj7
        _note(6.2, 2.5, 67, 64),                              # G4
        _note(8.5, 5.5, 65, 60),                              # F4 over Dm
        *_motif_a(16.0, (64, 67, 65, 64), vel=56, legato=0.25),  # Final E4-G4-F4-E4!!
        _note(20.0, 9.0, 64, 44),                             # Long fading E4 into stars
    ])
    _add("lane_choir", 192.0, p_out_choir, v_choir, fi=0.2, fo=4.0)
    _add("lane_bass", 192.0, p_out_bass, v_bass, fo=3.5)
    _add("lane_dobro", 192.0, p_out_dobro, v_dobro, fo=3.2)
    _add("lane_anvil", 192.0, p_out_anvil, v_anvil, fo=3.0)
    _add("lane_harp", 192.0, p_out_harp, v_harp)
    _add("lane_stepper", 192.0, p_out_stepper, v_stepper, fo=2.5)
    _add("lane_theremin", 192.0, p_out_th, v_theremin, fi=0.2, fo=4.2)

    # -----------------------------------------------------------------------
    # 4. Render all WASM Takes & Place Clips on Main Arrangement
    # -----------------------------------------------------------------------
    clips: list[dict[str, Any]] = []
    for idx, (lane, beat, pid, vid, fi, fo) in enumerate(clips_to_place, 1):
        res = app.command_render({"phrase_id": pid, "voice_id": vid, "seed": 42})
        cl: dict[str, Any] = {
            "clip_id": f"clip_rp_{idx:03d}",
            "lane_id": lane,
            "start_beat": Decimal(str(beat)),
            "source_node_id": res["node"]["id"],
        }
        if fi > 0:
            cl["fade_in_sec"] = fi
        if fo > 0:
            cl["fade_out_sec"] = fo
        clips.append(cl)

    tp2 = g.get(tr.id).payload_copy()
    tp2["clips"] = clips
    tp2["length_bars"] = 58  # 232 beats (8 beats natural reverb tail after Outro)
    g.update_node(tr.id, tp2)

    # Smooth Ritardando Tempo Map at Outro (`b=192..228`: 92 -> 64 BPM!)
    res_rit = bus.execute(
        "track.add_curve track_song channel=master param=bpm beat=192 dur=36 "
        "points='[[0,92],[8,86],[16,78],[24,70],[32,64],[36,62]]' label='Ritardando'"
    )
    assert res_rit.ok, res_rit.summary
    app._save()
    print(f"Built {PROJECT_DIR} ({len(clips)} clips, 58 bars @ {BPM:.0f} BPM)")

    # 5. Bounce full ear-check WAV
    audio, lead, tail, unmapped, warns = app.runner._synthesize_arrangement(
        g, tr.id, bd.id, bpm=BPM, sample_rate=44100
    )
    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(EARCHECK_WAV), "wb") as wf:
        wf.setnchannels(pcm.shape[1] if pcm.ndim == 2 else 1)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(pcm.tobytes())
    peak = 20 * np.log10(max(1e-9, float(np.max(np.abs(audio)))))
    rms = 20 * np.log10(max(1e-9, float(np.sqrt(np.mean(audio ** 2)))))
    print(f"Bounced {EARCHECK_WAV}: dur={audio.shape[0]/44100:.1f}s, peak={peak:+.2f} dBFS, rms={rms:+.2f} dBFS, unmapped={unmapped}, warns={warns}")


if __name__ == "__main__":
    build_song()
