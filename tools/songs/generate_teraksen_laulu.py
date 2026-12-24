#!/usr/bin/env python3
"""Generate *"Teräksen Laulu"* — Chapter 04 of the album *Titaanien Muisti* (~2:45, D minor).

Built around the brand-new physical-modeling `gestate_sword_steel_v1` cartridge (*Miekankilkutus & Laulava Teräs*):
  - **Steel Clash Duel** (`clash=0.90, scrape=0.58`): razor-sharp stereo sword-on-sword parries & battle rhythms
  - **Sword Draw (`Shing!`)** (`clash=0.18, scrape=0.98`): dramatic scabbard blade draws opening Act I, Act IV & Outro
  - **Singing Steel Melodic** (`clash=0.20, ring=0.88`): crystalline metallic blade chimes carrying harmonies
  - **Solo Erhu** (`gestate_erhu_v1`) + **Minimoog Heroic Lead** (`gestate_moog_sub_v1`) duetting the noble anthem
  - **Monolith Bell** + **Hull Tear** (with automated `Chalk Bow` FX) + **Velvet Rhodes** + **Nordic Twilight Pad**
  - **Track Tempo Map (`WRK-063`):** `94 BPM` (Act I) → `112 BPM` (Act II march) → `118 BPM` (Act III B-lift)
    → `84 BPM` (Act IV silent blade breakdown) → `120 BPM` (Act V final duel climax) → `74 BPM` (Act VI sheathe outro,
    handing directly into *Titaanin Huokaus* in D minor!)

Usage:
  python3 tools/songs/generate_teraksen_laulu.py ~/super-studio-projects/teraksen_laulu --render --bounce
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
from engine.protocol import GuideSynthEngine
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("94")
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


# ── Musical Parts (D Minor — Noble Nordic Steel Anthem) ──────────────────

# 1) Sword Draw ("Shing!") — Unsheathing & Sheathing Blades
def _sword_draw_intro_4bar() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 2.5, 62, 114),   # Heroic blade draw in cold silence!
        _nt(8.0, 2.5, 69, 104),   # Partner blade answers!
    ]


def _sword_draw_single_4bar(pitch: int = 64, vel: int = 108) -> list[dict[str, Any]]:
    return [_nt(0.0, 3.0, pitch, vel)]


# 2) Sword Clash Duel — Rhythmic Forged Steel Parries!
def _sword_clash_march_4bar() -> list[dict[str, Any]]:
    """Syncopated cinematic sword-clash groove locking with war drums."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        notes.append(_nt(b + 1.0, 0.45, 62 if bar % 2 == 0 else 65, 112))   # Beat 2 sharp parry!
        notes.append(_nt(b + 2.5, 0.35, 69, 98))                             # Offbeat cross-blade!
        notes.append(_nt(b + 3.0, 0.45, 57 if bar % 2 == 0 else 60, 116))   # Beat 4 heavy clang!
        if bar in (1, 3):
            notes.append(_nt(b + 3.5, 0.3, 64, 108))
            notes.append(_nt(b + 3.75, 0.25, 71, 118))                       # Rapid double-parry flourish!
    return notes


def _sword_clash_duel_4bar() -> list[dict[str, Any]]:
    """Fierce Act V duel flurry accelerating 84 -> 120 BPM into the final climax!"""
    pitches = [62, 69, 57, 65, 64, 72, 60, 67]
    notes: list[dict[str, Any]] = []
    # Bar 1: heavy spaced clashes
    for i, off in enumerate([0.0, 1.5, 2.5, 3.25]):
        notes.append(_nt(off, 0.4, pitches[i], 104 + i * 4))
    # Bar 2: tighter alternating strikes
    for i in range(6):
        notes.append(_nt(4.0 + i * 0.625, 0.32, pitches[(i + 2) % len(pitches)], 108 + i * 2))
    # Bar 3: relentless 8th-note duel!
    for i in range(8):
        notes.append(_nt(8.0 + i * 0.5, 0.28, pitches[i % len(pitches)], 110 + i))
    # Bar 4: furious 16th-note spark storm -> huge beat-4 silence impact!
    for i in range(12):
        notes.append(_nt(12.0 + i * 0.25, 0.2, pitches[(i * 3) % len(pitches)], min(125, 106 + i * 2)))
    notes.append(_nt(15.5, 0.5, 50, 126))  # Massive Claymore finishing clash!
    return notes


def _sword_clash_anthem_8bar() -> list[dict[str, Any]]:
    """Punctuated dramatic sword parries underscoring the heroic anthem without cluttering the melody."""
    notes: list[dict[str, Any]] = []
    hits = [
        (0.0, 50, 118), (3.5, 67, 104), (4.0, 62, 114),
        (8.0, 58, 116), (11.0, 65, 108), (11.5, 70, 112),
        (16.0, 60, 118), (19.5, 69, 106), (20.0, 64, 112),
        (24.0, 57, 120), (27.0, 64, 110), (27.5, 69, 114), (28.0, 61, 122),
    ]
    for sb, p, v in hits:
        notes.append(_nt(sb, 0.55, p, v))
    return notes


# 3) Singing Steel — Melodic Shimmering Steel Chimes!
def _sing_steel_arp_8bar(chords: list[list[int]]) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for ci, ch in enumerate(chords):
        base = ci * 8.0
        for step in range(8):  # quarter-note noble shimmer
            p = ch[step % len(ch)]
            vel = 96 if step % 4 == 0 else 78
            notes.append(_nt(base + step * 1.0, 0.9, p, vel))
    return notes


def _sing_steel_break_8bar() -> list[dict[str, Any]]:
    """Act IV: Haunting slow singing steel chimes floating in cold air."""
    seq = [
        (0.0, 3.0, 74, 96), (4.0, 3.0, 81, 88),
        (8.0, 3.0, 77, 92), (12.0, 3.0, 76, 86),
        (16.0, 3.0, 74, 94), (20.0, 3.0, 79, 86),
        (24.0, 3.0, 76, 88), (28.0, 3.5, 73, 84),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in seq]


# 4) Solo Erhu — Noble Nordic Song of Steel with Authentic Long Huayin Slides!
def _erhu_sh(
    in_st: float = 0.0,
    in_b: float = 0.65,
    out_st: float = 0.0,
    out_b: float = 0.55,
    vib_cents: float = 34.0,
    vib_hz: float = 5.3,
) -> list[dict[str, Any]]:
    sh: list[dict[str, Any]] = []
    if abs(in_st) > 1e-4 or abs(out_st) > 1e-4:
        sh.append({
            "type": "slide",
            "in_st": float(in_st),
            "in_beats": float(in_b),
            "out_st": float(out_st),
            "out_beats": float(out_b),
            "curve": "smooth",
        })
    if vib_cents > 0.0:
        sh.append({"type": "vibrato", "depth_cents": float(vib_cents), "rate_hz": float(vib_hz)})
    return sh


def _erhu_intro_8bar() -> list[dict[str, Any]]:
    """Act I: Lonely weeping Erhu with long, singing portamento slides over cold iron bell & sword draw."""
    mel = [
        (4.0, 2.5, 62, 92, _erhu_sh(in_st=-3.0, in_b=0.85, vib_cents=34.0)),          # B3 -> D4 long weeping entry!
        (6.5, 1.5, 65, 86, _erhu_sh(in_st=-3.0, in_b=0.55, vib_cents=24.0)),          # D4 -> F4 glide
        (8.0, 3.0, 69, 98, _erhu_sh(in_st=-4.0, in_b=0.95, out_st=-1.0, out_b=0.5, vib_cents=38.0)),  # F4 -> A4 huge sob!
        (11.0, 1.0, 67, 84, _erhu_sh(in_st=2.0, in_b=0.45, vib_cents=20.0)),          # A4 -> G4 slide down
        (12.0, 3.5, 65, 92, _erhu_sh(in_st=2.0, in_b=0.70, out_st=-2.0, out_b=0.85, vib_cents=34.0)), # G4 -> F4 sighing fall
        (16.0, 2.0, 64, 88, _erhu_sh(in_st=-2.0, in_b=0.65, vib_cents=30.0)),         # D4 -> E4
        (18.0, 2.0, 62, 90, _erhu_sh(in_st=2.0, in_b=0.65, vib_cents=32.0)),          # E4 -> D4
        (20.0, 3.5, 57, 94, _erhu_sh(in_st=5.0, in_b=1.10, out_st=-2.0, out_b=0.80, vib_cents=36.0)), # D4 -> A3 long mournful drop!
        (24.0, 3.0, 64, 92, _erhu_sh(in_st=-5.0, in_b=1.05, vib_cents=36.0)),         # B3 -> E4 sweeping climb!
        (27.0, 1.0, 61, 86, _erhu_sh(in_st=3.0, in_b=0.45, vib_cents=22.0)),          # E4 -> C#4
        (28.0, 3.5, 62, 98, _erhu_sh(in_st=-1.5, in_b=0.75, out_st=-2.5, out_b=1.0, vib_cents=38.0)), # C#4 -> D4 lingering sigh
    ]
    return [_nt(sb, d, p, v, sh) for sb, d, p, v, sh in mel]


def _erhu_anthem_a_8bar() -> list[dict[str, Any]]:
    """Main heroic A-theme (`Dm | Bb | C | A`) sung with unmistakable long Erhu portamento glides."""
    mel = [
        # Bars 1-2 (Dm)
        (0.0, 2.0, 74, 116, _erhu_sh(in_st=-5.0, in_b=0.75, vib_cents=36.0)),         # A4 -> D5 soaring Erhu scoop!
        (2.0, 1.0, 77, 116, _erhu_sh(in_st=-3.0, in_b=0.45, vib_cents=24.0)),         # D5 -> F5 glide
        (3.0, 1.0, 76, 108, _erhu_sh(in_st=1.0, in_b=0.40, vib_cents=22.0)),          # F5 -> E5
        (4.0, 2.0, 74, 114, _erhu_sh(in_st=2.0, in_b=0.60, vib_cents=36.0)),          # E5 -> D5
        (6.0, 2.0, 69, 108, _erhu_sh(in_st=5.0, in_b=0.80, vib_cents=34.0)),          # D5 -> A4 long downward glide!
        # Bars 3-4 (Bb)
        (8.0, 1.5, 70, 112, _erhu_sh(in_st=-2.0, in_b=0.55, vib_cents=28.0)),         # A4 -> Bb4
        (9.5, 0.5, 72, 102, _erhu_sh(in_st=-2.0, in_b=0.25, vib_cents=0.0)),          # Bb4 -> C5
        (10.0, 2.0, 74, 118, _erhu_sh(in_st=-2.5, in_b=0.65, vib_cents=38.0)),        # C5 -> D5
        (12.0, 3.0, 69, 110, _erhu_sh(in_st=5.0, in_b=0.95, out_st=-1.5, out_b=0.55, vib_cents=36.0)), # D5 -> A4 weeping slide!
        (15.0, 1.0, 70, 102, _erhu_sh(in_st=-1.0, in_b=0.40, vib_cents=22.0)),        # A4 -> Bb4
        # Bars 5-6 (C)
        (16.0, 2.0, 72, 118, _erhu_sh(in_st=-3.0, in_b=0.70, vib_cents=38.0)),        # A4 -> C5 climb!
        (18.0, 1.0, 74, 112, _erhu_sh(in_st=-2.0, in_b=0.45, vib_cents=24.0)),        # C5 -> D5
        (19.0, 1.0, 72, 106, _erhu_sh(in_st=2.0, in_b=0.45, vib_cents=22.0)),         # D5 -> C5
        (20.0, 3.0, 67, 112, _erhu_sh(in_st=5.0, in_b=0.95, out_st=-1.5, out_b=0.60, vib_cents=36.0)), # C5 -> G4 long glide!
        (23.0, 1.0, 69, 104, _erhu_sh(in_st=-2.0, in_b=0.45, vib_cents=24.0)),        # G4 -> A4
        # Bars 7-8 (A -> turnaround)
        (24.0, 1.5, 69, 114, _erhu_sh(in_st=-2.0, in_b=0.50, vib_cents=32.0)),        # A4
        (25.5, 0.5, 67, 100, _erhu_sh(in_st=2.0, in_b=0.25, vib_cents=0.0)),          # G4
        (26.0, 1.5, 65, 108, _erhu_sh(in_st=2.0, in_b=0.50, vib_cents=26.0)),         # F4
        (27.5, 0.5, 64, 104, _erhu_sh(in_st=1.0, in_b=0.25, vib_cents=0.0)),          # E4
        (28.0, 3.5, 61, 116, _erhu_sh(in_st=3.0, in_b=0.90, out_st=1.0, out_b=0.75, vib_cents=38.0)), # E4 -> C#4 -> lean up to D!
    ]
    return [_nt(sb, d, p, v, sh) for sb, d, p, v, sh in mel]


def _erhu_anthem_b_8bar() -> list[dict[str, Any]]:
    """Glorious B-section lift (`F | C | Gm | A7`) with expressive high Erhu glissandos!"""
    mel = [
        # Bars 1-2 (F)
        (0.0, 2.5, 77, 118, _erhu_sh(in_st=-5.0, in_b=0.85, vib_cents=38.0)),         # C5 -> F5 dramatic climb!
        (2.5, 1.5, 76, 110, _erhu_sh(in_st=1.5, in_b=0.55, vib_cents=28.0)),          # F5 -> E5
        (4.0, 3.0, 72, 114, _erhu_sh(in_st=4.0, in_b=0.90, out_st=-1.5, out_b=0.55, vib_cents=36.0)), # E5 -> C5
        (7.0, 1.0, 74, 104, _erhu_sh(in_st=-2.0, in_b=0.45, vib_cents=24.0)),         # C5 -> D5
        # Bars 3-4 (C)
        (8.0, 2.0, 76, 116, _erhu_sh(in_st=-2.5, in_b=0.65, vib_cents=36.0)),         # D5 -> E5
        (10.0, 2.0, 79, 122, _erhu_sh(in_st=-3.0, in_b=0.75, vib_cents=40.0)),        # E5 -> G5 soaring peak!
        (12.0, 3.0, 76, 114, _erhu_sh(in_st=3.0, in_b=0.90, out_st=-2.0, out_b=0.65, vib_cents=36.0)), # G5 -> E5 sigh
        (15.0, 1.0, 74, 104, _erhu_sh(in_st=2.0, in_b=0.45, vib_cents=24.0)),         # E5 -> D5
        # Bars 5-6 (Gm)
        (16.0, 2.0, 74, 116, _erhu_sh(in_st=-3.0, in_b=0.70, vib_cents=36.0)),        # D5
        (18.0, 1.0, 72, 108, _erhu_sh(in_st=2.0, in_b=0.45, vib_cents=24.0)),         # C5
        (19.0, 1.0, 70, 110, _erhu_sh(in_st=2.0, in_b=0.45, vib_cents=26.0)),         # Bb4
        (20.0, 3.0, 67, 114, _erhu_sh(in_st=3.0, in_b=0.95, out_st=-1.5, out_b=0.60, vib_cents=36.0)), # Bb4 -> G4 weeping slide
        (23.0, 1.0, 70, 104, _erhu_sh(in_st=-3.0, in_b=0.50, vib_cents=24.0)),        # G4 -> Bb4
        # Bars 7-8 (A7)
        (24.0, 2.0, 69, 116, _erhu_sh(in_st=1.5, in_b=0.60, vib_cents=36.0)),         # Bb4 -> A4
        (26.0, 2.0, 73, 120, _erhu_sh(in_st=-4.0, in_b=0.80, vib_cents=38.0)),        # A4 -> C#5 sweeping tension!
        (28.0, 3.5, 76, 116, _erhu_sh(in_st=-3.0, in_b=0.95, out_st=-2.0, out_b=0.80, vib_cents=40.0)), # C#5 -> E5 -> fade
    ]
    return [_nt(sb, d, p, v, sh) for sb, d, p, v, sh in mel]


def _erhu_outro_8bar() -> list[dict[str, Any]]:
    return [
        _nt(0.0, 3.0, 69, 98, _erhu_sh(in_st=-4.0, in_b=1.05, vib_cents=36.0, vib_hz=4.9)),   # F4 -> A4 slow lament
        _nt(4.0, 3.0, 65, 90, _erhu_sh(in_st=4.0, in_b=1.05, vib_cents=34.0, vib_hz=4.8)),    # A4 -> F4 long descent
        _nt(8.0, 3.5, 64, 84, _erhu_sh(in_st=2.0, in_b=0.95, vib_cents=32.0, vib_hz=4.7)),    # F4 -> E4
        _nt(12.0, 7.0, 62, 88, _erhu_sh(in_st=2.0, in_b=1.20, out_st=-3.0, out_b=1.80, vib_cents=34.0, vib_hz=4.6)), # E4 -> D4 -> final fading slide into silence!
    ]


# 5) Supporting Chords, Sub, Bell, Hull & War Drums
def _rhodes_chords_8bar(chords: list[list[int]]) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for ci, ch in enumerate(chords):
        base = ci * 8.0
        for p in ch:
            notes.append(_nt(base + 0.0, 3.8, p, 84))
            notes.append(_nt(base + 4.0, 3.6, p, 76))
    return notes


def _pad_chords_8bar(chords: list[list[int]]) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for ci, ch in enumerate(chords):
        base = ci * 8.0
        for p in ch:
            notes.append(_nt(base + 0.0, 7.8, p, 86))
    return notes


def _sub_8bar(roots: list[int]) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for ci, r in enumerate(roots):
        base = ci * 8.0
        notes.append(_nt(base + 0.0, 3.7, r, 108))
        notes.append(_nt(base + 4.0, 3.5, r, 102))
    return notes


def _monolith_8bar(roots: list[int]) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for ci, r in enumerate(roots):
        notes.append(_nt(ci * 8.0, 6.0, r, 112))
    return notes


def _war_toms_4bar() -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        notes.append(_nt(b + 0.0, 0.7, 38, 114))
        notes.append(_nt(b + 1.5, 0.5, 38, 96))
        notes.append(_nt(b + 2.0, 0.6, 33, 104))
        notes.append(_nt(b + 3.0, 0.5, 38, 108))
        if bar == 3:
            notes.append(_nt(b + 3.5, 0.35, 45, 104))
    return notes


def _drums_battle_4bar(crash_bar1: bool = False) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        if crash_bar1 and bar == 0:
            notes.append(_nt(b, 1.5, 49, 106))
        notes.append(_nt(b + 0.0, 0.3, 36, 116))
        notes.append(_nt(b + 1.0, 0.25, 38, 104))
        notes.append(_nt(b + 1.5, 0.25, 36, 98))
        notes.append(_nt(b + 2.0, 0.3, 36, 112))
        notes.append(_nt(b + 3.0, 0.25, 38, 110))
        for e in range(8):
            notes.append(_nt(b + e * 0.5, 0.16, 42 if e % 2 == 0 else 46, 76 if e % 2 == 0 else 66))
    return notes


# ── Project Builder ──────────────────────────────────────────────────────

def build_project(project_dir: Path, *, render: bool = True, bounce: bool = True) -> Path:
    project_dir.mkdir(parents=True, exist_ok=True)
    g = ProvenanceGraph()
    blob_store = AudioBlobStore(project_dir / "audio")

    n_bpm = g.create_node("decimal", {"value": BPM, "unit": "bpm"}, node_id="bpm", name="Tempo (BPM)")
    n_key = g.create_node("text", {"value": KEY, "language": "en", "role": "key"}, node_id="key", name="Song Key")
    n_seed = g.create_node("decimal", {"value": Decimal("77"), "unit": ""}, node_id="seed", name="Master Seed")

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
            "auto_id": f"pauto_{cn.id}", "curve_node_id": cn.id, "param": param,
            "start_beat": Decimal("0"), "duration_beats": Decimal(f"{dur_beats:g}"), "label": label,
        })
        p["automations"] = autos
        g.update_node(phr_id, payload=p)
        return cn.id

    # ── Voices (Featuring 3 Roles of our Brand-New `gestate_sword_steel_v1`!) ──
    v_clash = g.create_node("voice", {
        "name": "Steel Clash Duel (Miekankilkutus)", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_sword_steel_v1",
        "default_params": {"knobs": {"clash": 0.90, "scrape": 0.58, "alloy": 0.62, "ring": 0.44, "hall": 0.24}},
    }, node_id="v_sword_clash", name="Steel Clash Duel")

    v_draw = g.create_node("voice", {
        "name": "Sword Draw (Shing!)", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_sword_steel_v1",
        "default_params": {"knobs": {"clash": 0.18, "scrape": 0.98, "alloy": 0.76, "ring": 0.66, "hall": 0.34}},
    }, node_id="v_sword_draw", name="Sword Draw (Shing!)")

    v_sing = g.create_node("voice", {
        "name": "Singing Steel Chimes", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_sword_steel_v1",
        "default_params": {"knobs": {"clash": 0.20, "scrape": 0.30, "alloy": 0.62, "ring": 0.88, "hall": 0.38}},
    }, node_id="v_sing_steel", name="Singing Steel Chimes")

    v_erhu = g.create_node("voice", {
        "name": "Solo Erhu (Teräksen Sielu)", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_erhu_v1",
        "default_params": {"knobs": {"skin_tone": 0.56, "vibrato": 0.66, "silk_bite": 0.60, "hall_mix": 0.34}},
    }, node_id="v_erhu", name="Solo Erhu")

    v_lead = g.create_node("voice", {
        "name": "Minimoog Steel Anthem", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_moog_sub_v1",
        "default_params": {"knobs": {"wave": 0.72, "fat": 0.58, "cutoff": 0.56, "resonance": 0.38, "env_mod": 0.50, "shape": 0.46}},
    }, node_id="v_lead", name="Minimoog Steel Anthem")

    v_sub = g.create_node("voice", {
        "name": "Minimoog Anvil Sub", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_moog_sub_v1",
        "default_params": {"knobs": {"wave": 0.32, "fat": 0.60, "cutoff": 0.30, "resonance": 0.22, "env_mod": 0.28, "shape": 0.44}},
    }, node_id="v_sub", name="Minimoog Anvil Sub")

    v_bell = g.create_node("voice", {
        "name": "Cold Iron Monolith", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_monolith_bell_v1",
        "default_params": {"knobs": {"alloy": 0.48, "clang": 0.74, "grit": 0.44, "decay_knob": 0.82, "abyss": 0.54}},
    }, node_id="v_bell", name="Cold Iron Monolith")

    v_hull = g.create_node("voice", {
        "name": "Frozen Steel Wind", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_hull_tear_v1",
        "default_params": {"knobs": {"tear": 0.52, "stress": 0.62, "shriek": 0.44, "swell": 0.68, "abyss": 0.56}},
    }, node_id="v_hull", name="Frozen Steel Wind")

    v_ep = g.create_node("voice", {
        "name": "Velvet Rhodes", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_epiano_v1",
        "default_params": {"knobs": {"tine_amt": 0.58, "warmth": 0.54, "tremolo": 0.24, "reverb_mix": 0.28}},
    }, node_id="v_epiano", name="Velvet Rhodes")

    v_pad = g.create_node("voice", {
        "name": "Northern Twilight Pad", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_stereopad_v1",
        "default_params": {"knobs": {"brightness": 0.46, "detune_amt": 0.48, "spread_amt": 0.72, "reverb_mix": 0.40}},
    }, node_id="v_pad", name="Northern Twilight Pad")

    v_drums = g.create_node("voice", {
        "name": "Battle Kit", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_drums_v1",
        "default_params": {"knobs": {"punch": 0.68, "tone": 0.54, "room_mix": 0.22}},
    }, node_id="v_drums", name="Battle Kit")

    v_toms = g.create_node("voice", {
        "name": "War Toms", "role": "instrument", "engine_id": "wasm_synth",
        "model_ref": "gestate_membrane_v1",
        "default_params": {"knobs": {"kettle_tune": 0.38, "skin_decay": 0.54, "stick_snap": 0.64, "room_mix": 0.28}},
    }, node_id="v_toms", name="War Toms")

    # ── Phrases (with Phrase-Local Automations on Minimoog & Pad!) ──
    def _mk_phr(pid: str, name: str, bars: int, notes: list[dict[str, Any]]) -> str:
        g.create_node("phrase", {"name": name, "length_bars": Decimal(str(bars)), "notes": notes}, node_id=pid, name=name)
        return pid

    ch_a = [[50, 53, 57], [46, 50, 53], [48, 52, 55], [45, 49, 52]]         # Dm | Bb | C | A
    ch_b = [[53, 57, 60], [48, 52, 55], [43, 46, 50], [45, 49, 52, 55]]     # F | C | Gm | A7
    ss_a = [[62, 65, 69, 74], [58, 62, 65, 70], [60, 64, 67, 72], [57, 61, 64, 69]]
    ss_b = [[65, 69, 72, 77], [60, 64, 67, 72], [55, 58, 62, 67], [57, 61, 64, 69]]

    p_draw_in = _mk_phr("p_draw_in", "Sword Draw Opening", 4, _sword_draw_intro_4bar())
    p_draw_1 = _mk_phr("p_draw_1", "Sword Draw Solo", 4, _sword_draw_single_4bar(66, 112))
    p_draw_out = _mk_phr("p_draw_out", "Sword Sheathe Outro", 4, _sword_draw_single_4bar(59, 98))

    p_cl_mar = _mk_phr("p_clash_march", "Sword Clash March", 4, _sword_clash_march_4bar())
    p_cl_ant = _mk_phr("p_clash_anthem", "Sword Clash Anthem Accents", 8, _sword_clash_anthem_8bar())
    p_cl_duel = _mk_phr("p_clash_duel", "Sword Duel Flurry!", 4, _sword_clash_duel_4bar())

    p_ss_a = _mk_phr("p_sing_a", "Singing Steel A", 8, _sing_steel_arp_8bar(ss_a))
    p_ss_b = _mk_phr("p_sing_b", "Singing Steel B", 8, _sing_steel_arp_8bar(ss_b))
    p_ss_brk = _mk_phr("p_sing_brk", "Singing Steel Breakdown", 8, _sing_steel_break_8bar())

    p_er_in = _mk_phr("p_erhu_intro", "Erhu Lonely Theme", 8, _erhu_intro_8bar())
    p_er_a = _mk_phr("p_erhu_a", "Erhu Anthem A", 8, _erhu_anthem_a_8bar())
    p_er_b = _mk_phr("p_erhu_b", "Erhu Anthem B (Lift)", 8, _erhu_anthem_b_8bar())
    p_er_out = _mk_phr("p_erhu_out", "Erhu Farewell", 8, _erhu_outro_8bar())

    # Minimoog harmonizes/doubles the Anthem A & B with breathing Phrase-Local cutoff curves (`WRK-064`)!
    p_ld_a = _mk_phr("p_lead_a", "Minimoog Anthem A", 8, _erhu_anthem_a_8bar())
    _add_phrase_curve(p_ld_a, "knob.cutoff", 32.0, [(0.0, 0.44), (16.0, 0.72), (28.0, 0.80), (32.0, 0.56)], "cutoff")

    p_ld_b = _mk_phr("p_lead_b", "Minimoog Anthem B", 8, _erhu_anthem_b_8bar())
    _add_phrase_curve(p_ld_b, "knob.cutoff", 32.0, [(0.0, 0.58), (12.0, 0.88), (24.0, 0.76), (32.0, 0.86)], "cutoff")

    p_sub_a = _mk_phr("p_sub_a", "Sub A", 8, _sub_8bar([38, 34, 36, 33]))
    p_sub_b = _mk_phr("p_sub_b", "Sub B", 8, _sub_8bar([29, 36, 31, 33]))

    p_bell_a = _mk_phr("p_bell_a", "Iron Bell A", 8, _monolith_8bar([26, 34, 36, 33]))
    p_bell_b = _mk_phr("p_bell_b", "Iron Bell B", 8, _monolith_8bar([29, 36, 31, 33]))
    p_bell_in = _mk_phr("p_bell_in", "Iron Bell Intro", 8, [_nt(0.0, 7.0, 26, 112), _nt(16.0, 7.0, 33, 102)])
    p_bell_out = _mk_phr("p_bell_out", "Iron Bell Outro", 8, [_nt(0.0, 7.0, 26, 104), _nt(16.0, 8.0, 26, 94)])

    p_hull_w = _mk_phr("p_hull_wind", "Cold Steel Wind", 8, [_nt(0.0, 14.0, 45, 86), _nt(16.0, 14.0, 38, 82)])

    p_ep_a = _mk_phr("p_ep_a", "Rhodes A", 8, _rhodes_chords_8bar(ch_a))
    p_ep_b = _mk_phr("p_ep_b", "Rhodes B", 8, _rhodes_chords_8bar(ch_b))

    p_pad_a = _mk_phr("p_pad_a", "Twilight Pad A", 8, _pad_chords_8bar(ch_a))
    _add_phrase_curve(p_pad_a, "knob.brightness", 32.0, [(0.0, 0.34), (16.0, 0.62), (32.0, 0.48)], "brightness")

    p_pad_b = _mk_phr("p_pad_b", "Twilight Pad B", 8, _pad_chords_8bar(ch_b))
    _add_phrase_curve(p_pad_b, "knob.brightness", 32.0, [(0.0, 0.52), (16.0, 0.78), (32.0, 0.66)], "brightness")

    p_toms = _mk_phr("p_toms", "War Toms", 4, _war_toms_4bar())
    p_dr_b = _mk_phr("p_dr_b", "Battle Kit", 4, _drums_battle_4bar(False))
    p_dr_cr = _mk_phr("p_dr_cr", "Battle Kit Crash", 4, _drums_battle_4bar(True))

    # ── Studio Mixer ──
    fx_room = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_shimmer_reverb_v1", "knobs": {"wet": 0.92, "decay": 0.72, "shimmer": 0.38, "tone": 0.58}},
            {"type": "eq3", "enabled": True, "low_db": -6.0, "mid_db": -1.5, "high_db": -2.0},
        ],
    }, node_id="fx_room", name="Steel Hall Send FX")

    ch_room = g.create_node("mix_channel", {
        "name": "Steel Hall (Send)", "channel_key": "room", "gain_db": Decimal("-5.0"), "pan": Decimal("0"),
        "fx_chain_node_id": fx_room.id,
    }, node_id="ch_room", name="Steel Hall (Send)")

    fx_hull = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_chalk_bow_v1", "knobs": {"wet": 0.12, "ponticello": 0.72, "pressure": 0.60, "chalk": 0.76}},
            {"type": "eq3", "enabled": True, "low_db": -3.0, "mid_db": 0.0, "high_db": -1.5},
        ],
    }, node_id="fx_hull", name="Hull Chalk Bow FX")

    fx_swords = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            {"type": "eq3", "enabled": True, "low_db": -3.0, "mid_db": 0.5, "high_db": 1.2},
        ],
    }, node_id="fx_swords", name="Sword Steel FX")

    fx_erhu = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            {"type": "delay", "enabled": True, "time_ms": 360.0, "feedback": 0.24, "mix": 0.16},
            {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": 1.8, "high_db": 0.8},
        ],
    }, node_id="fx_erhu", name="Erhu FX")

    fx_master = g.create_node("fx_chain", {
        "preset": "custom",
        "modules": [
            {"type": "eq3", "enabled": True, "low_db": 0.5, "mid_db": 0.2, "high_db": 0.8},
            {"type": "comp", "enabled": True, "threshold_db": -10.5, "ratio": 2.2, "attack_ms": 18.0, "release_ms": 145.0, "makeup_db": 1.0},
            {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
        ],
    }, node_id="fx_master", name="Master Bus FX")

    def _mk_ch(cid: str, name: str, key: str, gain: str, pan: str = "0", fx_id: str | None = None, send_lvl: str = "0.24") -> str:
        pl: dict[str, Any] = {
            "name": name, "channel_key": key, "gain_db": Decimal(gain), "pan": Decimal(pan),
            "sends": [{"target_channel_id": ch_room.id, "level": Decimal(send_lvl), "pre_fader": False}] if Decimal(send_lvl) > 0 else [],
        }
        if fx_id:
            pl["fx_chain_node_id"] = fx_id
        g.create_node("mix_channel", pl, node_id=cid, name=name)
        return cid

    ch_ids = [
        _mk_ch("ch_swords", "Sword Clashes", "swords", "-4.2", "0", fx_swords.id, "0.28"),
        _mk_ch("ch_sing", "Singing Steel", "sing", "-5.8", "0.22", fx_swords.id, "0.34"),
        _mk_ch("ch_erhu", "Solo Erhu", "erhu", "-1.2", "-0.08", fx_erhu.id, "0.34"),
        _mk_ch("ch_lead", "Moog Anthem", "lead", "-5.8", "0.16", None, "0.24"),
        _mk_ch("ch_sub", "Anvil Sub", "sub", "-4.5", "0", None, "0.0"),
        _mk_ch("ch_bell", "Monolith Bell", "bell", "-4.5", "-0.15", None, "0.36"),
        _mk_ch("ch_hull", "Steel Wind", "hull", "-6.5", "0.18", fx_hull.id, "0.38"),
        _mk_ch("ch_ep", "Velvet Rhodes", "ep", "-5.0", "-0.24", None, "0.24"),
        _mk_ch("ch_pad", "Twilight Pad", "pad", "-6.0", "0", None, "0.32"),
        _mk_ch("ch_drums", "Battle Kit", "drums", "-3.2", "0", None, "0.14"),
        _mk_ch("ch_toms", "War Toms", "toms", "-4.2", "-0.06", None, "0.22"),
        ch_room.id,
    ]
    board = g.create_node("mix_board", {
        "name": "Teräksen Laulu Master", "channel_ids": ch_ids, "gain_db": Decimal("0"),
        "target_lufs": Decimal("-13.5"), "fx_chain_node_id": fx_master.id,
    }, node_id="mix_master", name="Teräksen Laulu Master")

    # ── Render Takes ──
    runner = StudioRunner(blob_store)
    runner.register_engine(GuideSynthEngine())
    runner.register_engine(WasmSynthEngine())

    take_specs = [
        ("tk_draw_in", p_draw_in, v_draw.id, 101),
        ("tk_draw_1", p_draw_1, v_draw.id, 102),
        ("tk_draw_out", p_draw_out, v_draw.id, 103),
        ("tk_cl_mar", p_cl_mar, v_clash.id, 111),
        ("tk_cl_ant", p_cl_ant, v_clash.id, 112),
        ("tk_cl_duel", p_cl_duel, v_clash.id, 113),
        ("tk_ss_a", p_ss_a, v_sing.id, 121),
        ("tk_ss_b", p_ss_b, v_sing.id, 122),
        ("tk_ss_brk", p_ss_brk, v_sing.id, 123),
        ("tk_er_in", p_er_in, v_erhu.id, 131),
        ("tk_er_a", p_er_a, v_erhu.id, 132),
        ("tk_er_b", p_er_b, v_erhu.id, 133),
        ("tk_er_out", p_er_out, v_erhu.id, 134),
        ("tk_ld_a", p_ld_a, v_lead.id, 141),
        ("tk_ld_b", p_ld_b, v_lead.id, 142),
        ("tk_sub_a", p_sub_a, v_sub.id, 151),
        ("tk_sub_b", p_sub_b, v_sub.id, 152),
        ("tk_bell_in", p_bell_in, v_bell.id, 161),
        ("tk_bell_a", p_bell_a, v_bell.id, 162),
        ("tk_bell_b", p_bell_b, v_bell.id, 163),
        ("tk_bell_out", p_bell_out, v_bell.id, 164),
        ("tk_hull_w", p_hull_w, v_hull.id, 171),
        ("tk_ep_a", p_ep_a, v_ep.id, 181),
        ("tk_ep_b", p_ep_b, v_ep.id, 182),
        ("tk_pad_a", p_pad_a, v_pad.id, 191),
        ("tk_pad_b", p_pad_b, v_pad.id, 192),
        ("tk_toms", p_toms, v_toms.id, 201),
        ("tk_dr_b", p_dr_b, v_drums.id, 202),
        ("tk_dr_cr", p_dr_cr, v_drums.id, 203),
    ]
    takes: dict[str, str] = {}
    if render:
        for tid, pid, vid, sd in take_specs:
            ex = runner.render_realization(
                g, pid, vid, bpm_node_id=n_bpm.id, key_node_id=n_key.id, seed=sd, node_id=tid,
                params={"skip_eval": True},
            )
            takes[tid] = ex.node.id

    # ── 64-Bar Arrangement (256 Beats) ──
    lanes = [
        {"lane_id": "l_swords", "name": "Sword Clashes & Draw", "default_channel": "swords"},
        {"lane_id": "l_sing", "name": "Singing Steel", "default_channel": "sing"},
        {"lane_id": "l_erhu", "name": "Solo Erhu", "default_channel": "erhu"},
        {"lane_id": "l_lead", "name": "Moog Anthem", "default_channel": "lead"},
        {"lane_id": "l_sub", "name": "Anvil Sub", "default_channel": "sub"},
        {"lane_id": "l_bell", "name": "Monolith Bell", "default_channel": "bell"},
        {"lane_id": "l_hull", "name": "Steel Wind", "default_channel": "hull"},
        {"lane_id": "l_ep", "name": "Velvet Rhodes", "default_channel": "ep"},
        {"lane_id": "l_pad", "name": "Twilight Pad", "default_channel": "pad"},
        {"lane_id": "l_drums", "name": "Battle Kit", "default_channel": "drums"},
        {"lane_id": "l_toms", "name": "War Toms", "default_channel": "toms"},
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
            "clip_id": f"cl_{c_idx:03d}", "lane_id": lane, "source_node_id": takes[tk_key],
            "channel": ch, "start_beat": Decimal(str((bar1 - 1) * 4)), "gain_db": Decimal(str(gain_db)),
        })

    # Act I: Miekan Veto (Bars 1–8, 94 BPM)
    _place("l_swords", "swords", "tk_draw_in", 1, 0.5)
    _place("l_bell", "bell", "tk_bell_in", 1, -1.0)
    _place("l_erhu", "erhu", "tk_er_in", 1, 0.0)
    _place("l_pad", "pad", "tk_pad_a", 1, -2.5)

    # Act II: Ensimmäinen Yhteenotto (Bars 9–20, ACCELERANDO 94 -> 112 BPM)
    _place("l_swords", "swords", "tk_cl_mar", 9, -0.5)
    _place("l_swords", "swords", "tk_cl_mar", 13, 0.0)
    _place("l_swords", "swords", "tk_cl_mar", 17, 0.5)
    _place("l_sing", "sing", "tk_ss_a", 9, -1.0)
    _place("l_ep", "ep", "tk_ep_a", 9, 0.0)
    _place("l_sub", "sub", "tk_sub_a", 9, -0.5)
    _place("l_toms", "toms", "tk_toms", 9, -1.0)
    _place("l_toms", "toms", "tk_toms", 13, 0.0)
    _place("l_toms", "toms", "tk_toms", 17, 0.5)
    _place("l_drums", "drums", "tk_dr_b", 13, -1.5)
    _place("l_drums", "drums", "tk_dr_cr", 17, 0.0)
    _place("l_bell", "bell", "tk_bell_a", 13, -1.0)

    # Act III: Teräksen Laulu — Heroic Anthem A + B-Lift (Bars 21–36, 112 -> 118 BPM)
    _place("l_erhu", "erhu", "tk_er_a", 21, 0.8)
    _place("l_lead", "lead", "tk_ld_a", 21, -0.5)
    _place("l_swords", "swords", "tk_cl_ant", 21, 0.0)
    _place("l_sing", "sing", "tk_ss_a", 21, -0.5)
    _place("l_sub", "sub", "tk_sub_a", 21, 0.5)
    _place("l_ep", "ep", "tk_ep_a", 21, -0.5)
    _place("l_pad", "pad", "tk_pad_a", 21, 0.0)
    _place("l_drums", "drums", "tk_dr_cr", 21, 0.5)
    _place("l_drums", "drums", "tk_dr_b", 25, 0.5)
    _place("l_toms", "toms", "tk_toms", 21, 0.0)
    _place("l_toms", "toms", "tk_toms", 25, 0.0)
    _place("l_bell", "bell", "tk_bell_a", 21, -0.5)

    # Bars 29–36: B-Section Lift (`F | C | Gm | A7`, 112 -> 118 BPM)
    _place("l_erhu", "erhu", "tk_er_b", 29, 1.0)
    _place("l_lead", "lead", "tk_ld_b", 29, 0.0)
    _place("l_swords", "swords", "tk_cl_ant", 29, 0.5)
    _place("l_sing", "sing", "tk_ss_b", 29, 0.0)
    _place("l_sub", "sub", "tk_sub_b", 29, 0.5)
    _place("l_ep", "ep", "tk_ep_b", 29, 0.0)
    _place("l_pad", "pad", "tk_pad_b", 29, 0.5)
    _place("l_drums", "drums", "tk_dr_cr", 29, 0.8)
    _place("l_drums", "drums", "tk_dr_b", 33, 0.8)
    _place("l_toms", "toms", "tk_toms", 29, 0.5)
    _place("l_toms", "toms", "tk_toms", 33, 0.5)
    _place("l_bell", "bell", "tk_bell_b", 29, 0.0)

    # Act IV: Hiljainen Terä — Silent Blade Breakdown (Bars 37–44, RITARDANDO 118 -> 84 BPM!)
    _place("l_swords", "swords", "tk_draw_1", 37, 0.5)
    _place("l_sing", "sing", "tk_ss_brk", 37, 0.0)
    _place("l_hull", "hull", "tk_hull_w", 37, -1.0)
    _place("l_erhu", "erhu", "tk_er_in", 37, -0.5)

    # Act V: Viimeinen Taistelu — Duel Flurry & Finale (Bars 45–56, ACCELERANDO 84 -> 120 BPM!)
    _place("l_swords", "swords", "tk_cl_duel", 45, 1.0)  # Bars 45–48: fierce sword-duel spark storm!
    _place("l_toms", "toms", "tk_toms", 45, 0.8)

    # Bars 49–56: Full-Throttle 120 BPM Triumphant Finale!
    _place("l_erhu", "erhu", "tk_er_a", 49, 1.2)
    _place("l_lead", "lead", "tk_ld_a", 49, 0.5)
    _place("l_swords", "swords", "tk_cl_mar", 49, 0.5)
    _place("l_swords", "swords", "tk_cl_mar", 53, 0.8)
    _place("l_sing", "sing", "tk_ss_a", 49, 0.5)
    _place("l_sub", "sub", "tk_sub_a", 49, 0.8)
    _place("l_pad", "pad", "tk_pad_a", 49, 0.8)
    _place("l_drums", "drums", "tk_dr_cr", 49, 1.0)
    _place("l_drums", "drums", "tk_dr_b", 53, 1.0)
    _place("l_toms", "toms", "tk_toms", 49, 0.8)
    _place("l_toms", "toms", "tk_toms", 53, 0.8)
    _place("l_bell", "bell", "tk_bell_a", 49, 0.0)

    # Act VI: Miekka Tuppeen — Noble Cool-Down Outro (Bars 57–64, RITARDANDO 120 -> 74 BPM!)
    _place("l_swords", "swords", "tk_draw_out", 59, 0.0)  # Final sword sheathe!
    _place("l_sing", "sing", "tk_ss_brk", 57, -1.5)
    _place("l_bell", "bell", "tk_bell_out", 57, -0.5)
    _place("l_erhu", "erhu", "tk_er_out", 57, -0.5)

    # ── Track Automations (`WRK-063` Tempo Map + `WRK-062` Chalk Bow FX + Latched Fade) ──
    automations: list[dict[str, Any]] = []

    def _add_tr_auto(aid: str, name: str, ch: str, param: str, unit: str, sb: float, dur: float, pts: list[tuple[float, float]], lane: str = "l_auto") -> None:
        c_pts = [
            {"beat": Decimal(f"{b:g}"), "value": Decimal(f"{v:.4f}".rstrip("0").rstrip(".") or "0"), "interp": "linear"}
            for b, v in pts
        ]
        cn = g.create_node("curve", {"target_param": param, "unit": unit, "points": c_pts}, name=name)
        automations.append({
            "auto_id": aid, "lane_id": lane, "curve_node_id": cn.id,
            "channel": ch, "param": param, "start_beat": Decimal(f"{sb:g}"), "duration_beats": Decimal(f"{dur:g}"), "label": name,
        })

    _add_tr_auto(
        "auto_tempo_map", "Teräksen Laulu Tempo Map (94→118→84→120→74 BPM)", "master", "bpm", "bpm",
        0.0, 256.0, [
            (0.0, 94.0),
            (32.0, 94.0),    # Bar 9: march accelerando begins
            (80.0, 112.0),   # Bar 21: Anthem A
            (112.0, 112.0),  # Bar 29: B-Section lift
            (144.0, 118.0),  # Bar 37: Silent Blade Breakdown ritardando begins!
            (176.0, 84.0),   # Bar 45: Sword Duel Flurry accelerando!
            (192.0, 120.0),  # Bar 49: Triumphant Finale!
            (224.0, 120.0),  # Bar 57: Miekka Tuppeen ritardando!
            (256.0, 74.0),
        ],
    )

    _add_tr_auto(
        "auto_chalk_wet", "Steel Wind Chalk Bow Swell", f"fx:{fx_hull.id}", "0:knob.wet", "",
        0.0, 256.0, [(0.0, 0.12), (140.0, 0.15), (156.0, 0.82), (176.0, 0.78), (184.0, 0.14), (256.0, 0.20)],
        lane="l_hull",
    )

    _add_tr_auto(
        "auto_master_fade", "Master Outro Fade", "master", "gain_db", "dB",
        0.0, 256.0, [(0.0, 0.0), (242.0, 0.0), (256.0, -28.0)],
    )

    markers = [
        {"marker_id": "m1", "beat": Decimal("0"), "label": "I. Miekan Veto (94)", "color": "#38BDF8"},
        {"marker_id": "m2", "beat": Decimal("32"), "label": "II. Yhteenotto (→112)", "color": "#F59E0B"},
        {"marker_id": "m3", "beat": Decimal("80"), "label": "III. Teräksen Laulu", "color": "#10B981"},
        {"marker_id": "m4", "beat": Decimal("112"), "label": "B-Lift (→118)", "color": "#A855F7"},
        {"marker_id": "m5", "beat": Decimal("144"), "label": "IV. Hiljainen Terä (→84)", "color": "#06B6D4"},
        {"marker_id": "m6", "beat": Decimal("176"), "label": "V. Taistelu (→120!)", "color": "#EF4444"},
        {"marker_id": "m7", "beat": Decimal("224"), "label": "VI. Miekka Tuppeen (→74)", "color": "#64748B"},
    ]

    track = g.create_node("track", {
        "name": "Teräksen Laulu", "length_bars": Decimal("64"),
        "lanes": lanes, "clips": clips, "automations": automations, "markers": markers,
    }, node_id="tr_main", name="Teräksen Laulu")

    g.bind_tag("project.bpm", n_bpm.id)
    g.bind_tag("project.key", n_key.id)
    g.bind_tag("project.seed", n_seed.id)
    g.bind_tag("project.master", board.id)
    g.bind_tag("project.arrangement", track.id)

    master_out = project_dir / "teraksen_laulu_master.wav"
    if render and bounce:
        print("[Teräksen Laulu] Bouncing full 64-bar Tempo-Mapped Master...", flush=True)
        res_mix = runner.render_track_against_mixer(
            g, track.id, board.id, bpm_node_id=n_bpm.id, node_id="mix_teraksen_master",
        )
        shutil.copy2(res_mix.audio_path, master_out)
        print(f"[Teräksen Laulu] Master ready: {master_out} ({res_mix.node.payload['duration_sec']}s)", flush=True)

    g.save_json(project_dir / "studio.json")
    print(f"[Teräksen Laulu] Saved project: {project_dir / 'studio.json'} ({len(g.nodes())} nodes)", flush=True)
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
