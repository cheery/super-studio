#!/usr/bin/env python3
"""Generate *"Konehuone Herää"* — Chapter 02 of the album *Titaanien Muisti* (~2:50, D minor).

A living, breathing engine-room composition showcasing all three Super Studio automation engines:
  1. **Track Tempo Map (`WRK-063`):** Real continuous analytical `master.bpm` tempo curve:
       - Act I   (Bars 1–8):   82 BPM cold ignition (matching *Rautajättiläinen*'s closing tempo!)
       - Act II  (Bars 9–20):  82 → 126 BPM smooth mechanical turbine spool-up (accelerando!)
       - Act III (Bars 21–40): 126 → 134 BPM full-steam heroic Minimoog theme + B-section lift
       - Act IV  (Bars 41–48): 134 → 88 BPM pressurized steam-release breakdown (ritardando!)
       - Act V   (Bars 49–64): 88 → 138 BPM overdrive catapult + triumphant 138 BPM finale (matching *Paluu Juurille*!)
       - Act VI  (Bars 65–72): 138 → 92 BPM graceful turbine cool-down & iron bell farewell
  2. **Phrase-Local Automations (`WRK-064`):** Breathing Acid 303 & Moog `knob.cutoff` curves attached directly to phrases.
  3. **Track WASM Synth & WASM FX Automations (`WRK-062`):** Live `Leslie Rotary` (`0:knob.speed` accelerating with the
     turbine!), `Chalk Bow` metallic breakdown shimmer (`0:knob.wet`), and dynamic `Minimoog` / `Acid 303` filter sweeps.

Usage:
  python3 tools/songs/generate_konehuone_heraa.py ~/super-studio-projects/konehuone_heraa --render --bounce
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

from core import ProvenanceGraph
from engine.protocol import AudioEngine, GuideSynthEngine
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("82")
KEY = "D minor"


def _nt(sb: float, dur: float, pitch: int, vel: int = 96, shells: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    if shells:
        d["shells"] = shells
    return d


# ── Musical Parts (D Minor / D Dorian) ───────────────────────────────────

# 1) Monolith Bell — Colossal Boiler / Iron Frame Anchors
def _monolith_cold_8bar() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 6.0, 26, 108),   # D1
        _nt(0.03, 5.0, 38, 62),   # D2
        _nt(16.0, 6.0, 33, 104),  # A1
        _nt(24.0, 5.5, 29, 98),   # F1
    ]


def _monolith_turbine_8bar() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 5.0, 26, 112),   # D1
        _nt(8.0, 5.0, 34, 104),   # Bb1
        _nt(16.0, 5.0, 36, 106),  # C2
        _nt(24.0, 5.0, 33, 110),  # A1
    ]


def _monolith_impact_4bar() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 7.0, 26, 120),   # D1
        _nt(0.04, 6.0, 33, 82),   # A1
        _nt(0.08, 4.0, 38, 68),   # D2
    ]


def _monolith_outro_8bar() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 6.0, 26, 104),
        _nt(16.0, 8.0, 26, 92),
        _nt(16.04, 7.0, 38, 52),
    ]


# 2) Titanic Hull Tear — Pressurized Steam & Groaning Iron Plates
def _hull_steam_8bar() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 12.0, 38, 84),   # D2 low groan
        _nt(16.0, 12.0, 45, 78),  # A2 tension swell
    ]


def _hull_breakdown_8bar() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 14.0, 45, 96),   # A2 high-pressure steam hiss
        _nt(14.0, 14.0, 38, 88),  # D2 release
        _nt(24.0, 8.0, 50, 72),   # D3 metallic sheen
    ]


# 3) NEMA-17 Stepper Motor — Gear Train & Mechanical Relay Pulses
def _stepper_wake_8bar() -> list[dict[str, Any]]:
    """Act I: Sparse relay ticks waking up the engine room."""
    notes: list[dict[str, Any]] = []
    pat = [(0.0, 62, 74), (1.5, 69, 66), (3.0, 65, 70), (4.0, 64, 68), (6.0, 62, 78), (7.5, 69, 64)]
    for rep in range(4):
        base = rep * 8.0
        for sb, p, v in pat:
            notes.append(_nt(base + sb, 0.35, p, min(115, v + rep * 6)))
    return notes


def _stepper_gear_8bar() -> list[dict[str, Any]]:
    """Driving 16th/8th mechanical gear-train arpeggio over `Dm | Bb | C | A` (2 bars each)."""
    chords = [
        [62, 65, 69, 74, 69, 65],  # Dm
        [58, 62, 65, 70, 65, 62],  # Bb
        [60, 64, 67, 72, 67, 64],  # C
        [57, 61, 64, 69, 64, 61],  # A
    ]
    notes: list[dict[str, Any]] = []
    for ci, ch in enumerate(chords):
        base = ci * 8.0
        for step in range(16):  # 8th notes across 2 bars
            p = ch[step % len(ch)]
            vel = 96 if step % 4 == 0 else (76 if step % 2 == 0 else 64)
            notes.append(_nt(base + step * 0.5, 0.32, p, vel))
    return notes


def _stepper_bsec_8bar() -> list[dict[str, Any]]:
    """B-section gear-train over `Gm | Dm | Bb | A7`."""
    chords = [
        [67, 70, 74, 79, 74, 70],  # Gm
        [62, 65, 69, 74, 69, 65],  # Dm
        [58, 62, 65, 70, 65, 62],  # Bb
        [57, 61, 64, 67, 69, 64],  # A7
    ]
    notes: list[dict[str, Any]] = []
    for ci, ch in enumerate(chords):
        base = ci * 8.0
        for step in range(16):
            p = ch[step % len(ch)]
            vel = 98 if step % 4 == 0 else 72
            notes.append(_nt(base + step * 0.5, 0.30, p, vel))
    return notes


def _stepper_fragile_8bar() -> list[dict[str, Any]]:
    """Breakdown: fragile high-register clockwork echo of the main theme."""
    mel = [
        (0.0, 1.5, 81, 86), (2.0, 1.5, 79, 78), (4.0, 1.5, 77, 80), (6.0, 1.5, 76, 74),
        (8.0, 3.0, 74, 88), (12.0, 1.5, 77, 74), (14.0, 1.5, 79, 80),
        (16.0, 2.0, 81, 90), (18.0, 1.5, 84, 84), (20.0, 3.0, 81, 86),
        (24.0, 2.0, 79, 80), (26.0, 2.0, 77, 76), (28.0, 3.5, 76, 78),
    ]
    return [_nt(sb, dur, p, v) for sb, dur, p, v in mel]


# 4) Acid 303 — Living Hydraulic Bassline (carries Phrase-Local `knob.cutoff` sweeps!)
def _acid_pulse_4bar() -> list[dict[str, Any]]:
    """Act I bars 5-8: Hypnotic deep D1/D2 hydraulic pulse waking up."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        for step, (off, p, dur, v) in enumerate([
            (0.0, 38, 0.6, 108), (0.75, 38, 0.4, 84), (1.5, 50, 0.45, 96),
            (2.0, 38, 0.6, 104), (2.75, 45, 0.4, 88), (3.5, 41, 0.4, 92),
        ]):
            notes.append(_nt(b + off, dur, p, v))
    return notes


def _acid_drive_8bar() -> list[dict[str, Any]]:
    """Rolling 16th-syncopated Acid 303 riff over `Dm | Bb | C | A`."""
    roots = [38, 34, 36, 33]  # D2, Bb1, C2, A1
    notes: list[dict[str, Any]] = []
    for ci, r in enumerate(roots):
        base = ci * 8.0
        for bar in range(2):
            b = base + bar * 4.0
            seq = [
                (0.0, r, 0.45, 114), (0.5, r, 0.3, 86), (1.0, r + 12, 0.35, 104), (1.5, r + 7, 0.35, 94),
                (2.0, r, 0.45, 112), (2.5, r + 3 if ci in (0,) else r + 4, 0.3, 92),
                (3.0, r + 12, 0.35, 108), (3.5, r + 10 if bar == 1 else r + 7, 0.4, 98),
            ]
            for off, p, d, v in seq:
                notes.append(_nt(b + off, d, p, v))
    return notes


def _acid_bsec_8bar() -> list[dict[str, Any]]:
    """B-section Acid 303 over `Gm | Dm | Bb | A7`."""
    roots = [43, 38, 34, 33]
    notes: list[dict[str, Any]] = []
    for ci, r in enumerate(roots):
        base = ci * 8.0
        for bar in range(2):
            b = base + bar * 4.0
            seq = [
                (0.0, r, 0.45, 114), (0.75, r + 12, 0.35, 100), (1.5, r + 7, 0.35, 96),
                (2.0, r, 0.45, 112), (2.75, r + 12, 0.35, 106), (3.5, r + 7, 0.4, 98),
            ]
            for off, p, d, v in seq:
                notes.append(_nt(b + off, d, p, v))
    return notes


def _acid_riser_4bar() -> list[dict[str, Any]]:
    """Act V catapult: relentless 16th-note D2/D3 resonant acid scream into the 138 BPM drop!"""
    notes: list[dict[str, Any]] = []
    for step in range(32):  # 8th notes across 4 bars, tightening velocity
        b = step * 0.5
        p = 38 if step % 4 != 2 else 50
        if step >= 24 and step % 2 == 1:
            p = 53  # F3 lift into the climax!
        v = min(124, 88 + step)
        notes.append(_nt(b, 0.35, p, v))
    return notes


# 5) Minimoog Fat Sub — Warm Anchor Bass under the Climax
def _moog_sub_8bar(roots: list[int]) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for ci, r in enumerate(roots):
        base = ci * 8.0
        notes.append(_nt(base + 0.0, 3.6, r, 110))
        notes.append(_nt(base + 4.0, 3.2, r, 104))
        notes.append(_nt(base + 7.5, 0.45, r + 7 if ci < 3 else r + 12, 92))
    return notes


# 6) Minimoog Singing Lead — Unforgettable Heroic Nordic Engine-Room Theme!
def _moog_lead_a_8bar(oct_shift: int = 0) -> list[dict[str, Any]]:
    """Heroic A-theme in D minor (`Dm | Bb | C | A`)."""
    o = oct_shift
    vib = [{"type": "vibrato", "depth_cents": 26.0, "rate_hz": 5.4}]
    mel = [
        # Bars 1-2 (Dm)
        (0.0, 1.5, 69 + o, 110, None),   # A4
        (1.5, 0.5, 67 + o, 96, None),    # G4
        (2.0, 1.0, 65 + o, 104, None),   # F4
        (3.0, 1.0, 64 + o, 100, None),   # E4
        (4.0, 2.5, 62 + o, 112, vib),    # D4
        (7.0, 1.0, 65 + o, 98, None),    # F4 pickup
        # Bars 3-4 (Bb)
        (8.0, 1.5, 67 + o, 108, None),   # G4
        (9.5, 0.5, 69 + o, 102, None),   # A4
        (10.0, 1.5, 70 + o, 114, vib),   # Bb4
        (11.5, 0.5, 69 + o, 98, None),   # A4
        (12.0, 3.0, 65 + o, 108, vib),   # F4
        (15.0, 1.0, 67 + o, 98, None),   # G4
        # Bars 5-6 (C)
        (16.0, 1.5, 72 + o, 116, vib),   # C5
        (17.5, 0.5, 70 + o, 100, None),  # Bb4
        (18.0, 1.0, 69 + o, 108, None),  # A4
        (19.0, 1.0, 67 + o, 104, None),  # G4
        (20.0, 2.5, 64 + o, 106, vib),   # E4
        (23.0, 1.0, 67 + o, 100, None),  # G4
        # Bars 7-8 (A -> turnaround)
        (24.0, 1.5, 69 + o, 114, vib),   # A4
        (25.5, 0.5, 67 + o, 98, None),   # G4
        (26.0, 1.0, 65 + o, 104, None),  # F4
        (27.0, 1.0, 64 + o, 106, None),  # E4
        (28.0, 3.5, 61 + o, 112, vib),   # C#4 (harmonic minor tension resolving to D!)
    ]
    return [_nt(sb, dur, p, v, sh) for sb, dur, p, v, sh in mel]


def _moog_lead_b_8bar() -> list[dict[str, Any]]:
    """Soaring B-theme (`Gm | Dm | Bb | A7`) lifting into high D5/F5!"""
    vib = [{"type": "vibrato", "depth_cents": 28.0, "rate_hz": 5.6}]
    mel = [
        # Bars 1-2 (Gm)
        (0.0, 2.0, 74, 116, vib),   # D5
        (2.0, 1.0, 72, 104, None),  # C5
        (3.0, 1.0, 70, 108, None),  # Bb4
        (4.0, 3.0, 67, 112, vib),   # G4
        (7.0, 1.0, 70, 102, None),  # Bb4
        # Bars 3-4 (Dm)
        (8.0, 2.0, 74, 118, vib),   # D5
        (10.0, 1.0, 77, 120, vib),  # F5 peak!
        (11.0, 1.0, 76, 110, None), # E5
        (12.0, 3.0, 74, 114, vib),  # D5
        (15.0, 1.0, 72, 102, None), # C5
        # Bars 5-6 (Bb)
        (16.0, 1.5, 70, 114, None), # Bb4
        (17.5, 0.5, 69, 100, None), # A4
        (18.0, 1.0, 67, 106, None), # G4
        (19.0, 1.0, 65, 104, None), # F4
        (20.0, 3.0, 70, 112, vib),  # Bb4
        # Bars 7-8 (A7)
        (24.0, 1.5, 69, 116, vib),  # A4
        (25.5, 0.5, 70, 104, None), # Bb4
        (26.0, 2.0, 73, 118, vib),  # C#5 leading tone!
        (28.0, 3.5, 69, 112, vib),  # A4
    ]
    return [_nt(sb, dur, p, v, sh) for sb, dur, p, v, sh in mel]


# 7) Drums & Membrane Pistons — Heavy Industrial Engine Groove
def _drums_spool_4bar() -> list[dict[str, Any]]:
    """Act II spool-up: tight kick + rim + closed hat building mechanical momentum."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        for q in range(4):
            notes.append(_nt(b + q, 0.25, 36, 108 if q % 2 == 0 else 96))  # Kick 4-on-the-floor
            notes.append(_nt(b + q + 0.5, 0.18, 42, 78 + bar * 4))          # Offbeat closed hat
        notes.append(_nt(b + 1.0, 0.2, 37, 88))                             # Mechanical rim on 2
        notes.append(_nt(b + 3.0, 0.2, 37, 94))                             # Mechanical rim on 4
        if bar == 3:
            for s in range(4):
                notes.append(_nt(b + 3.0 + s * 0.25, 0.15, 38, 86 + s * 9)) # Snare roll into next section!
    return notes


def _drums_full_4bar(crash_bar1: bool = False) -> list[dict[str, Any]]:
    """Full-steam industrial techno/synthwave kit."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        if crash_bar1 and bar == 0:
            notes.append(_nt(b, 1.5, 49, 108))  # Crash!
        for q in range(4):
            notes.append(_nt(b + q, 0.28, 36, 116 if q == 0 else 108))
            notes.append(_nt(b + q + 0.5, 0.22, 46 if q % 2 == 1 else 42, 86))
            notes.append(_nt(b + q + 0.25, 0.12, 42, 62))
            notes.append(_nt(b + q + 0.75, 0.12, 42, 66))
        notes.append(_nt(b + 1.0, 0.25, 38, 106))
        notes.append(_nt(b + 3.0, 0.25, 38, 110))
        if bar == 3:
            notes.append(_nt(b + 3.5, 0.2, 45, 102))
            notes.append(_nt(b + 3.75, 0.2, 38, 112))
    return notes


def _drums_catapult_4bar() -> list[dict[str, Any]]:
    """Act V 88 -> 138 BPM piston snare/kick catapult buildup!"""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        step = 1.0 if bar == 0 else (0.5 if bar < 3 else 0.25)
        t = 0.0
        while t < 4.0 - 1e-6:
            vel = min(124, int(76 + (b + t) * 3.0))
            notes.append(_nt(b + t, min(0.25, step * 0.8), 38 if (bar >= 2 or int(t) % 2 == 1) else 36, vel))
            if int(t * 4) % 4 == 0:
                notes.append(_nt(b + t, 0.25, 36, min(122, vel + 6)))
            t += step
    return notes


def _membrane_pistons_4bar() -> list[dict[str, Any]]:
    """Heavy low hydraulic piston thumps (D2 / A1)."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        notes.append(_nt(b + 0.0, 0.8, 38, 112))
        notes.append(_nt(b + 2.5, 0.6, 33, 98))
        notes.append(_nt(b + 3.5, 0.4, 38, 92))
    return notes


# ── Project Builder ──────────────────────────────────────────────────────

def build_project(project_dir: Path, *, render: bool = True, bounce: bool = True) -> Path:
    project_dir.mkdir(parents=True, exist_ok=True)

    g = ProvenanceGraph()
    blob_store = AudioBlobStore(project_dir / "audio")

    # Root Song Parameters
    n_bpm = g.create_node("decimal", {"value": BPM, "unit": "bpm"}, node_id="bpm", name="Tempo (BPM)")
    n_key = g.create_node("text", {"value": KEY, "language": "en", "role": "key"}, node_id="key", name="Song Key")
    n_seed = g.create_node("decimal", {"value": Decimal("42"), "unit": ""}, node_id="seed", name="Master Seed")

    # Helper to create a curve + attach to a phrase (`WRK-064`)
    def _add_phrase_curve(phr_id: str, param: str, dur_beats: float, pts: list[tuple[float, float]], label: str) -> str:
        c_pts = [
            {"beat": Decimal(f"{b:g}"), "value": Decimal(f"{v:.4f}".rstrip("0").rstrip(".") or "0"), "interp": "linear"}
            for b, v in pts
        ]
        cn = g.create_node("curve", {"target_param": param, "unit": "", "points": c_pts}, name=f"Phrase: {label}")
        phr = g.get(phr_id)
        p = phr.payload_copy()
        autos = list(p.get("automations") or ())
        autos.append({
            "auto_id": f"pauto_{cn.id}",
            "curve_node_id": cn.id,
            "param": param,
            "start_beat": Decimal("0"),
            "duration_beats": Decimal(f"{dur_beats:g}"),
            "label": label,
        })
        p["automations"] = autos
        g.update_node(phr_id, payload=p)
        return cn.id

    # ── Voices (100% Gestate WASM Synth Cartridges → Native Zero-Stretch Tempo Map!) ──
    v_bell = g.create_node("voice", {
        "name": "Boiler Monolith Bell", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_monolith_bell_v1",
        "default_params": {"knobs": {"alloy": 0.45, "clang": 0.78, "grit": 0.52, "decay_knob": 0.80, "abyss": 0.58}},
    }, node_id="v_bell", name="Boiler Monolith Bell")

    v_hull = g.create_node("voice", {
        "name": "Pressurized Hull Steam", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_hull_tear_v1",
        "default_params": {"knobs": {"tear": 0.58, "stress": 0.66, "shriek": 0.42, "swell": 0.64, "abyss": 0.55}},
    }, node_id="v_hull", name="Pressurized Hull Steam")

    v_step = g.create_node("voice", {
        "name": "NEMA-17 Gear Train", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_stepper_v1",
        "default_params": {"knobs": {"microstep": 0.56, "chassis": 0.68, "torque": 0.72, "room_mix": 0.16}},
    }, node_id="v_stepper", name="NEMA-17 Gear Train")

    v_acid = g.create_node("voice", {
        "name": "Hydraulic Acid 303", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_acid_303_v1",
        "default_params": {"knobs": {"wave": 0.08, "cutoff": 0.26, "resonance": 0.76, "env_mod": 0.64, "decay_knob": 0.42, "drive_knob": 0.52}},
    }, node_id="v_acid", name="Hydraulic Acid 303")

    v_sub = g.create_node("voice", {
        "name": "Minimoog Boiler Sub", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_moog_sub_v1",
        "default_params": {"knobs": {"wave": 0.35, "fat": 0.62, "cutoff": 0.32, "resonance": 0.24, "env_mod": 0.30, "shape": 0.44}},
    }, node_id="v_moog_sub", name="Minimoog Boiler Sub")

    v_lead = g.create_node("voice", {
        "name": "Minimoog Turbine Lead", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_moog_sub_v1",
        "default_params": {"knobs": {"wave": 0.78, "fat": 0.60, "cutoff": 0.62, "resonance": 0.44, "env_mod": 0.58, "shape": 0.48}},
    }, node_id="v_moog_lead", name="Minimoog Turbine Lead")

    v_drums = g.create_node("voice", {
        "name": "Engine Room Kit", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_drums_v1",
        "default_params": {"knobs": {"punch": 0.72, "tone": 0.56, "room_mix": 0.18}},
    }, node_id="v_drums", name="Engine Room Kit")

    v_mem = g.create_node("voice", {
        "name": "Hydraulic Pistons", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_membrane_v1",
        "default_params": {"knobs": {"kettle_tune": 0.34, "skin_decay": 0.48, "stick_snap": 0.62, "room_mix": 0.22}},
    }, node_id="v_membrane", name="Hydraulic Pistons")

    # ── Phrases (with Phrase-Local Automation Curves on Acid 303 & Lead!) ──
    def _mk_phr(pid: str, name: str, bars: int, notes: list[dict[str, Any]]) -> str:
        g.create_node("phrase", {"name": name, "length_bars": Decimal(str(bars)), "notes": notes}, node_id=pid, name=name)
        return pid

    p_bell_cold = _mk_phr("p_bell_cold", "Boiler Cold Tolls", 8, _monolith_cold_8bar())
    p_bell_turb = _mk_phr("p_bell_turb", "Boiler Turbine Anchors", 8, _monolith_turbine_8bar())
    p_bell_imp = _mk_phr("p_bell_imp", "Boiler Steam Impact", 4, _monolith_impact_4bar())
    p_bell_out = _mk_phr("p_bell_out", "Boiler Cool-Down", 8, _monolith_outro_8bar())

    p_hull_st = _mk_phr("p_hull_steam", "Pressurized Steam Swell", 8, _hull_steam_8bar())
    p_hull_brk = _mk_phr("p_hull_brk", "Steam Release Hiss", 8, _hull_breakdown_8bar())

    p_st_wake = _mk_phr("p_step_wake", "Stepper Relays Wake", 8, _stepper_wake_8bar())
    p_st_gear = _mk_phr("p_step_gear", "Stepper Gear Train A", 8, _stepper_gear_8bar())
    p_st_bsec = _mk_phr("p_step_bsec", "Stepper Gear Train B", 8, _stepper_bsec_8bar())
    p_st_frag = _mk_phr("p_step_frag", "Stepper Fragile Echo", 8, _stepper_fragile_8bar())

    p_ac_pulse = _mk_phr("p_acid_pulse", "Acid Ignition Pulse", 4, _acid_pulse_4bar())
    # WRK-064 Phrase-local cutoff opening on Ignition Pulse!
    _add_phrase_curve(p_ac_pulse, "knob.cutoff", 16.0, [(0.0, 0.14), (16.0, 0.42)], "cutoff")

    p_ac_drv = _mk_phr("p_acid_drive", "Acid Hydraulic Drive A", 8, _acid_drive_8bar())
    # WRK-064 Phrase-local breathing cutoff wave that travels with every Drive placement!
    _add_phrase_curve(p_ac_drv, "knob.cutoff", 32.0, [(0.0, 0.28), (12.0, 0.62), (24.0, 0.44), (32.0, 0.78)], "cutoff")

    p_ac_bsec = _mk_phr("p_acid_bsec", "Acid Hydraulic B", 8, _acid_bsec_8bar())
    _add_phrase_curve(p_ac_bsec, "knob.cutoff", 32.0, [(0.0, 0.48), (16.0, 0.78), (32.0, 0.86)], "cutoff")

    p_ac_rise = _mk_phr("p_acid_riser", "Acid Overdrive Catapult", 4, _acid_riser_4bar())
    _add_phrase_curve(p_ac_rise, "knob.cutoff", 16.0, [(0.0, 0.18), (16.0, 0.94)], "cutoff")
    _add_phrase_curve(p_ac_rise, "knob.resonance", 16.0, [(0.0, 0.70), (16.0, 0.90)], "resonance")

    p_sub_a = _mk_phr("p_sub_a", "Moog Sub A", 8, _moog_sub_8bar([38, 34, 36, 33]))
    p_sub_b = _mk_phr("p_sub_b", "Moog Sub B", 8, _moog_sub_8bar([43, 38, 34, 33]))

    p_ld_a = _mk_phr("p_lead_a", "Turbine Theme A", 8, _moog_lead_a_8bar(0))
    _add_phrase_curve(p_ld_a, "knob.cutoff", 32.0, [(0.0, 0.56), (16.0, 0.74), (28.0, 0.82), (32.0, 0.64)], "cutoff")

    p_ld_b = _mk_phr("p_lead_b", "Turbine Theme B (Lift)", 8, _moog_lead_b_8bar())
    _add_phrase_curve(p_ld_b, "knob.cutoff", 32.0, [(0.0, 0.66), (12.0, 0.88), (24.0, 0.78), (32.0, 0.90)], "cutoff")

    p_ld_hi = _mk_phr("p_lead_hi", "Turbine Theme Finale (+8va)", 8, _moog_lead_a_8bar(12))
    _add_phrase_curve(p_ld_hi, "knob.cutoff", 32.0, [(0.0, 0.76), (16.0, 0.92), (32.0, 0.84)], "cutoff")

    p_dr_sp = _mk_phr("p_drums_spool", "Kit Spool-Up", 4, _drums_spool_4bar())
    p_dr_fu = _mk_phr("p_drums_full", "Kit Full Steam", 4, _drums_full_4bar(crash_bar1=False))
    p_dr_cr = _mk_phr("p_drums_crash", "Kit Impact Drop", 4, _drums_full_4bar(crash_bar1=True))
    p_dr_cat = _mk_phr("p_drums_cat", "Kit Overdrive Catapult", 4, _drums_catapult_4bar())
    p_mem_p = _mk_phr("p_mem_pistons", "Piston Thumps", 4, _membrane_pistons_4bar())

    # ── Studio Mixer (with Automated WASM FX: Leslie Rotary, Chalk Bow, Shimmer Hall!) ──
    fx_room = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_shimmer_reverb_v1", "knobs": {"wet": 0.92, "decay": 0.68, "shimmer": 0.34, "tone": 0.56}},
            {"type": "eq3", "enabled": True, "low_db": -6.0, "mid_db": -1.5, "high_db": -2.5},
        ],
    }, node_id="fx_room", name="Engine Cathedral Send FX")

    ch_room = g.create_node("mix_channel", {
        "name": "Engine Hall (Send)", "channel_key": "room", "gain_db": Decimal("-5.5"), "pan": Decimal("0"),
        "fx_chain_node_id": fx_room.id,
    }, node_id="ch_room", name="Engine Hall (Send)")

    fx_stepper = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            # Slot 0: Leslie Rotary — its `speed` will be automated live with the turbine RPM (`WRK-062`)!
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_leslie_rotary_v1", "knobs": {"speed": 0.20, "drive": 0.28, "spread": 0.78, "wet": 0.65}},
            {"type": "eq3", "enabled": True, "low_db": -4.0, "mid_db": 1.5, "high_db": 1.0},
        ],
    }, node_id="fx_stepper", name="Stepper Rotary Turbine FX")

    fx_hull = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            # Slot 0: Chalk Bow — its `wet` sweeps up dramatically during the Act IV Steam Breakdown (`WRK-062`)!
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_chalk_bow_v1", "knobs": {"wet": 0.08, "ponticello": 0.74, "pressure": 0.62, "chalk": 0.76}},
            {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": 0.0, "high_db": -1.0},
        ],
    }, node_id="fx_hull", name="Hull Steam Bow FX")

    fx_acid = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            {"type": "drive", "enabled": True, "amount": 0.18, "mix": 0.35},
            {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": 1.5, "high_db": 0.5},
        ],
    }, node_id="fx_acid", name="Acid 303 FX")

    fx_lead = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            {"type": "delay", "enabled": True, "time_ms": 340.0, "feedback": 0.28, "mix": 0.18},
            {"type": "eq3", "enabled": True, "low_db": -3.0, "mid_db": 1.5, "high_db": 1.5},
        ],
    }, node_id="fx_lead", name="Minimoog Lead FX")

    fx_drums = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 3.2, "attack_ms": 8.0, "release_ms": 95.0, "makeup_db": 1.5},
            {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": -0.5, "high_db": 1.5},
        ],
    }, node_id="fx_drums", name="Engine Kit FX")

    fx_master = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            {"type": "eq3", "enabled": True, "low_db": 0.5, "mid_db": 0.0, "high_db": 0.8},
            {"type": "comp", "enabled": True, "threshold_db": -10.0, "ratio": 2.2, "attack_ms": 18.0, "release_ms": 140.0, "makeup_db": 1.0},
            {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
        ],
    }, node_id="fx_master", name="Master Bus FX")

    def _mk_ch(cid: str, name: str, key: str, gain: str, pan: str = "0", fx_id: str | None = None, send_lvl: str = "0.20") -> str:
        pl: dict[str, Any] = {
            "name": name, "channel_key": key, "gain_db": Decimal(gain), "pan": Decimal(pan),
            "sends": [{"target_channel_id": ch_room.id, "level": Decimal(send_lvl), "pre_fader": False}] if Decimal(send_lvl) > 0 else [],
        }
        if fx_id:
            pl["fx_chain_node_id"] = fx_id
        g.create_node("mix_channel", pl, node_id=cid, name=name)
        return cid

    ch_ids = [
        _mk_ch("ch_bell", "Boiler Bell", "bell", "-4.5", "-0.12", None, "0.34"),
        _mk_ch("ch_hull", "Hull Steam", "hull", "-6.0", "0.14", fx_hull.id, "0.38"),
        _mk_ch("ch_stepper", "Stepper Turbine", "stepper", "-4.0", "-0.26", fx_stepper.id, "0.28"),
        _mk_ch("ch_acid", "Acid 303", "acid", "-4.0", "0.18", fx_acid.id, "0.16"),
        _mk_ch("ch_sub", "Moog Sub", "sub", "-5.0", "0", None, "0.0"),
        _mk_ch("ch_lead", "Moog Lead", "lead", "-2.5", "0.06", fx_lead.id, "0.26"),
        _mk_ch("ch_drums", "Engine Kit", "drums", "-2.8", "0", fx_drums.id, "0.12"),
        _mk_ch("ch_pistons", "Pistons", "pistons", "-5.0", "-0.08", None, "0.20"),
        ch_room.id,
    ]
    board = g.create_node("mix_board", {
        "name": "Konehuone Master", "channel_ids": ch_ids, "gain_db": Decimal("0"),
        "target_lufs": Decimal("-13.5"), "fx_chain_node_id": fx_master.id,
    }, node_id="mix_master", name="Konehuone Master")

    # ── Render Initial Takes (all fast WASM Synth!) ──
    runner = StudioRunner(blob_store)
    runner.register_engine(GuideSynthEngine())
    runner.register_engine(WasmSynthEngine())

    take_specs = [
        ("tk_bell_cold", p_bell_cold, v_bell.id, 11),
        ("tk_bell_turb", p_bell_turb, v_bell.id, 12),
        ("tk_bell_imp", p_bell_imp, v_bell.id, 13),
        ("tk_bell_out", p_bell_out, v_bell.id, 14),
        ("tk_hull_st", p_hull_st, v_hull.id, 21),
        ("tk_hull_brk", p_hull_brk, v_hull.id, 22),
        ("tk_st_wake", p_st_wake, v_step.id, 31),
        ("tk_st_gear", p_st_gear, v_step.id, 32),
        ("tk_st_bsec", p_st_bsec, v_step.id, 33),
        ("tk_st_frag", p_st_frag, v_step.id, 34),
        ("tk_ac_pulse", p_ac_pulse, v_acid.id, 41),
        ("tk_ac_drv", p_ac_drv, v_acid.id, 42),
        ("tk_ac_bsec", p_ac_bsec, v_acid.id, 43),
        ("tk_ac_rise", p_ac_rise, v_acid.id, 44),
        ("tk_sub_a", p_sub_a, v_sub.id, 51),
        ("tk_sub_b", p_sub_b, v_sub.id, 52),
        ("tk_ld_a", p_ld_a, v_lead.id, 61),
        ("tk_ld_b", p_ld_b, v_lead.id, 62),
        ("tk_ld_hi", p_ld_hi, v_lead.id, 63),
        ("tk_dr_sp", p_dr_sp, v_drums.id, 71),
        ("tk_dr_fu", p_dr_fu, v_drums.id, 72),
        ("tk_dr_cr", p_dr_cr, v_drums.id, 73),
        ("tk_dr_cat", p_dr_cat, v_drums.id, 74),
        ("tk_mem_p", p_mem_p, v_mem.id, 81),
    ]
    takes: dict[str, str] = {}
    if render:
        for tid, pid, vid, sd in take_specs:
            ex = runner.render_realization(
                g, pid, vid, bpm_node_id=n_bpm.id, key_node_id=n_key.id, seed=sd, node_id=tid,
                params={"skip_eval": True},
            )
            takes[tid] = ex.node.id

    # ── 72-Bar Arrangement Track (288 Beats) with Tempo Map + Live WASM FX & Synth Automation! ──
    lanes = [
        {"lane_id": "l_bell", "name": "Boiler Bell", "default_channel": "bell"},
        {"lane_id": "l_hull", "name": "Hull Steam", "default_channel": "hull"},
        {"lane_id": "l_step", "name": "Stepper Turbine", "default_channel": "stepper"},
        {"lane_id": "l_acid", "name": "Acid 303", "default_channel": "acid"},
        {"lane_id": "l_sub", "name": "Moog Sub", "default_channel": "sub"},
        {"lane_id": "l_lead", "name": "Moog Lead", "default_channel": "lead"},
        {"lane_id": "l_drums", "name": "Engine Kit", "default_channel": "drums"},
        {"lane_id": "l_pist", "name": "Pistons", "default_channel": "pistons"},
        {"lane_id": "l_auto", "name": "Tempo & Master Auto", "default_channel": "master"},
    ]

    clips: list[dict[str, Any]] = []
    c_idx = 0

    def _place(lane: str, ch: str, tk_key: str, bar1: int, gain_db: float = 0.0) -> None:
        nonlocal c_idx
        if tk_key not in takes:
            return
        c_idx += 1
        clips.append({
            "clip_id": f"cl_{c_idx:03d}",
            "lane_id": lane,
            "source_node_id": takes[tk_key],
            "channel": ch,
            "start_beat": Decimal(str((bar1 - 1) * 4)),
            "gain_db": Decimal(str(gain_db)),
        })

    # Act I: Cold Ignition (Bars 1–8, 82 BPM)
    _place("l_bell", "bell", "tk_bell_cold", 1, -1.0)
    _place("l_hull", "hull", "tk_hull_st", 1, -3.5)
    _place("l_step", "stepper", "tk_st_wake", 1, -1.5)
    _place("l_acid", "acid", "tk_ac_pulse", 5, -2.0)

    # Act II: Turbine Spool-Up (Bars 9–20, ACCELERANDO 82 -> 126 BPM!)
    _place("l_bell", "bell", "tk_bell_turb", 9, -1.0)
    _place("l_step", "stepper", "tk_st_gear", 9, 0.0)
    _place("l_step", "stepper", "tk_st_gear", 17, 0.5)  # overlaps cleanly into bar 24!
    _place("l_acid", "acid", "tk_ac_drv", 9, 0.0)
    _place("l_acid", "acid", "tk_ac_drv", 17, 0.5)
    _place("l_drums", "drums", "tk_dr_sp", 9, -2.5)
    _place("l_drums", "drums", "tk_dr_sp", 13, -1.0)
    _place("l_drums", "drums", "tk_dr_sp", 17, 0.0)
    _place("l_pist", "pistons", "tk_mem_p", 13, -1.5)
    _place("l_pist", "pistons", "tk_mem_p", 17, 0.0)

    # Act III: Full Steam — Heroic Theme A + B-Section Lift (Bars 21–40, 126 -> 134 BPM!)
    _place("l_lead", "lead", "tk_ld_a", 21, 0.0)       # Bars 21–28 (A-theme)
    _place("l_sub", "sub", "tk_sub_a", 21, 0.0)
    _place("l_drums", "drums", "tk_dr_cr", 21, 0.5)
    _place("l_drums", "drums", "tk_dr_fu", 25, 0.5)
    _place("l_bell", "bell", "tk_bell_turb", 21, -0.5)
    _place("l_step", "stepper", "tk_st_gear", 25, 0.0)
    _place("l_acid", "acid", "tk_ac_drv", 25, 0.5)
    _place("l_pist", "pistons", "tk_mem_p", 21, 0.0)
    _place("l_pist", "pistons", "tk_mem_p", 25, 0.0)

    # Bars 29–36: B-Section Lift (`Gm | Dm | Bb | A7`) + 126 -> 134 BPM surge
    _place("l_lead", "lead", "tk_ld_b", 29, 0.8)
    _place("l_sub", "sub", "tk_sub_b", 29, 0.5)
    _place("l_step", "stepper", "tk_st_bsec", 29, 0.5)
    _place("l_acid", "acid", "tk_ac_bsec", 29, 0.8)
    _place("l_drums", "drums", "tk_dr_cr", 29, 1.0)
    _place("l_drums", "drums", "tk_dr_fu", 33, 1.0)
    _place("l_hull", "hull", "tk_hull_st", 29, -4.5)
    _place("l_pist", "pistons", "tk_mem_p", 29, 0.5)
    _place("l_pist", "pistons", "tk_mem_p", 33, 0.5)

    # Bars 37–40: Extra high-energy A-theme half-tag into the cliff!
    _place("l_bell", "bell", "tk_bell_imp", 37, 0.5)
    _place("l_drums", "drums", "tk_dr_fu", 37, 1.0)
    _place("l_acid", "acid", "tk_ac_rise", 37, 0.5)
    _place("l_pist", "pistons", "tk_mem_p", 37, 0.5)

    # Act IV: Steam Release Breakdown (Bars 41–48, RITARDANDO 134 -> 88 BPM! Drums drop out!)
    _place("l_bell", "bell", "tk_bell_imp", 41, 0.0)
    _place("l_hull", "hull", "tk_hull_brk", 41, -1.0)
    _place("l_step", "stepper", "tk_st_frag", 41, -0.5)
    _place("l_acid", "acid", "tk_ac_pulse", 45, -3.5)

    # Act V: Overdrive Catapult & 138 BPM Finale (Bars 49–64, ACCELERANDO 88 -> 138 -> locked 138!)
    _place("l_drums", "drums", "tk_dr_cat", 49, 0.5)
    _place("l_acid", "acid", "tk_ac_rise", 49, 1.0)
    _place("l_pist", "pistons", "tk_mem_p", 49, 0.5)

    # Bars 53–60: Triumphant Finale at 138 BPM (+8va Minimoog Lead + Full Engine!)
    _place("l_lead", "lead", "tk_ld_hi", 53, 1.0)
    _place("l_sub", "sub", "tk_sub_a", 53, 1.0)
    _place("l_step", "stepper", "tk_st_gear", 53, 0.5)
    _place("l_acid", "acid", "tk_ac_drv", 53, 1.0)
    _place("l_drums", "drums", "tk_dr_cr", 53, 1.2)
    _place("l_drums", "drums", "tk_dr_fu", 57, 1.2)
    _place("l_bell", "bell", "tk_bell_turb", 53, 0.0)
    _place("l_pist", "pistons", "tk_mem_p", 53, 0.8)
    _place("l_pist", "pistons", "tk_mem_p", 57, 0.8)

    # Bars 61–64: Final 4-bar B-lift surge before cool-down
    _place("l_drums", "drums", "tk_dr_cr", 61, 1.0)
    _place("l_acid", "acid", "tk_ac_pulse", 61, 0.5)
    _place("l_bell", "bell", "tk_bell_imp", 61, 0.0)
    _place("l_hull", "hull", "tk_hull_st", 61, -3.0)

    # Act VI: Turbine Cool-Down (Bars 65–72, RITARDANDO 138 -> 92 BPM!)
    _place("l_bell", "bell", "tk_bell_out", 65, -0.5)
    _place("l_step", "stepper", "tk_st_wake", 65, -2.0)

    # ── Track Automation Curves (`WRK-063` Tempo Map + `WRK-062` WASM FX/Synth + Master Fade) ──
    automations: list[dict[str, Any]] = []

    def _add_tr_auto(
        aid: str, name: str, channel: str, param: str, unit: str,
        start_b: float, dur_b: float, pts: list[tuple[float, float]], lane_id: str = "l_auto"
    ) -> None:
        c_pts = [
            {"beat": Decimal(f"{b:g}"), "value": Decimal(f"{v:.4f}".rstrip("0").rstrip(".") or "0"), "interp": "linear"}
            for b, v in pts
        ]
        cn = g.create_node("curve", {"target_param": param, "unit": unit, "points": c_pts}, name=name)
        automations.append({
            "auto_id": aid,
            "lane_id": lane_id,
            "curve_node_id": cn.id,
            "channel": channel,
            "param": param,
            "start_beat": Decimal(f"{start_b:g}"),
            "duration_beats": Decimal(f"{dur_b:g}"),
            "label": name,
        })

    # 1) WRK-063 MASTER TEMPO MAP (`master.bpm`, 288 beats = 72 bars!)
    _add_tr_auto(
        "auto_tempo_map", "Engine Room Tempo Map (82→138→92 BPM)", "master", "bpm", "bpm",
        0.0, 288.0, [
            (0.0, 82.0),     # Bar 1: Cold Ignition (from Rautajättiläinen!)
            (32.0, 82.0),    # Bar 9: Turbine spool-up begins
            (80.0, 126.0),   # Bar 21: Full Steam Theme A cruise!
            (112.0, 126.0),  # Bar 29: B-Section surge begins
            (144.0, 134.0),  # Bar 37: Peak overdrive tag
            (160.0, 134.0),  # Bar 41: Steam Release Breakdown ritardando begins!
            (192.0, 88.0),   # Bar 49: Overdrive Catapult accelerando begins!
            (208.0, 138.0),  # Bar 53: 138 BPM Triumphant Finale!
            (256.0, 138.0),  # Bar 65: Turbine Cool-Down ritardando begins!
            (288.0, 92.0),   # Bar 73: Settled rest
        ],
    )

    # 2) WRK-062 WASM FX Automation: Stepper `Leslie Rotary` `0:knob.speed` accelerates with the engine!
    _add_tr_auto(
        "auto_leslie_speed", "Leslie Turbine Speed", f"fx:{fx_stepper.id}", "0:knob.speed", "",
        0.0, 288.0, [
            (0.0, 0.14),     # Slow cold idle
            (32.0, 0.18),
            (80.0, 0.78),    # Fast rotary spin at full steam!
            (160.0, 0.86),
            (192.0, 0.16),   # Slow eerie spin in breakdown!
            (208.0, 0.92),   # Screaming turbine in finale!
            (256.0, 0.85),
            (288.0, 0.12),   # Spindown
        ],
        lane_id="l_step",
    )

    # 3) WRK-062 WASM FX Automation: Hull Steam `Chalk Bow` `0:knob.wet` swells into icy overtones in Breakdown!
    _add_tr_auto(
        "auto_chalk_wet", "Hull Chalk Bow Swell", f"fx:{fx_hull.id}", "0:knob.wet", "",
        0.0, 288.0, [
            (0.0, 0.08),
            (152.0, 0.12),
            (164.0, 0.82),   # Icy metallic bowed steam in Act IV breakdown!
            (188.0, 0.88),
            (196.0, 0.14),
            (288.0, 0.25),
        ],
        lane_id="l_hull",
    )

    # 4) WRK-062 Track-level Voice Override: darken Acid 303 in Act IV Breakdown while keeping Phrase sweeps elsewhere!
    _add_tr_auto(
        "auto_acid_brk_dark", "Acid Breakdown Dark Clamp", f"voice:{v_acid.id}", "knob.cutoff", "",
        176.0, 16.0, [(0.0, 0.14), (16.0, 0.22)],
        lane_id="l_acid",
    )

    # 5) Master Out Latched Fade (`BUG-034` convention)
    _add_tr_auto(
        "auto_master_fade", "Master Cool-Down Fade", "master", "gain_db", "dB",
        0.0, 288.0, [(0.0, 0.0), (268.0, 0.0), (288.0, -28.0)],
    )

    markers = [
        {"marker_id": "m1", "beat": Decimal("0"), "label": "I. Cold Ignition (82)", "color": "#38BDF8"},
        {"marker_id": "m2", "beat": Decimal("32"), "label": "II. Spool-Up (82→126)", "color": "#F59E0B"},
        {"marker_id": "m3", "beat": Decimal("80"), "label": "III. Full Steam (126)", "color": "#10B981"},
        {"marker_id": "m4", "beat": Decimal("112"), "label": "B-Lift (→134)", "color": "#A855F7"},
        {"marker_id": "m5", "beat": Decimal("160"), "label": "IV. Steam Break (→88)", "color": "#06B6D4"},
        {"marker_id": "m6", "beat": Decimal("192"), "label": "V. Catapult (→138!)", "color": "#EF4444"},
        {"marker_id": "m7", "beat": Decimal("256"), "label": "VI. Cool-Down (→92)", "color": "#64748B"},
    ]

    track = g.create_node("track", {
        "name": "Konehuone Herää",
        "length_bars": Decimal("72"),
        "lanes": lanes,
        "clips": clips,
        "automations": automations,
        "markers": markers,
    }, node_id="tr_main", name="Konehuone Herää")

    # Project anchor tags
    g.bind_tag("project.bpm", n_bpm.id)
    g.bind_tag("project.key", n_key.id)
    g.bind_tag("project.seed", n_seed.id)
    g.bind_tag("project.master", board.id)
    g.bind_tag("project.arrangement", track.id)

    master_out = project_dir / "konehuone_heraa_master.wav"
    if render and bounce:
        print("[Konehuone Herää] Bouncing full 72-bar Tempo-Mapped + Automated WASM Master...", flush=True)
        res_mix = runner.render_track_against_mixer(
            g, track.id, board.id, bpm_node_id=n_bpm.id, node_id="mix_konehuone_master",
        )
        shutil.copy2(res_mix.audio_path, master_out)
        print(f"[Konehuone Herää] Master ready: {master_out} ({res_mix.node.payload['duration_sec']}s)", flush=True)

    g.save_json(project_dir / "studio.json")
    print(f"[Konehuone Herää] Saved project: {project_dir / 'studio.json'} ({len(g.nodes())} nodes)", flush=True)
    return master_out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("project_dir", type=Path)
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()
    build_project(args.project_dir.expanduser().resolve(), render=args.render, bounce=args.bounce)


if __name__ == "__main__":
    main()
