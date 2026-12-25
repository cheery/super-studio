#!/usr/bin/env python3
"""Generate *"Toimintarytmit"* (`~/super-studio-projects/toimintarytmit`) — an Action Music Rhythm Seed Vault.

Ten wildly varied, unusual action percussion grooves in one ready-to-play Super Studio project:
  01. 7/8 Takaa-ajo (2+2+3 Chase)            — Konepaja-Kit (WASM)
  02. 5/4 Hiipivä Hyökkäys (3+2 Stealth)     — Sotatimpani & Taiko + Konepaja-Kit
  03. 9/8 Balkani-Raivo (2+2+2+3 Aksak)      — Taistelurummut (Neural Stem Synth v2)
  04. 11/8 Labyrintti-Juoksu (3+3+3+2)       — Konepaja-Kit + Peltilautaset (B20)
  05. Polymetri 5 vs 7 vs 11 vs 13 (Elektron)— Konepaja-Kit (lane_lengths + P-Locks + prob!)
  06. 13/8 Titaanien Marssi (3+3+2+3+2)      — Sotatimpani & Taiko + Alasin (Rauta)
  07. 5- & 7-Tupletit (Cyber-Break)          — Konepaja-Kit (Moldable Rhythm Grid ÷5, ÷7, Sw67!)
  08. 7/8 Teräskaksintaistelu (Sword Duel)   — Teräs & Miekka + Peltilautaset + Kulkus-Shaker
  09. 15/16 Paniikki-Kone (4+4+4+3)          — Konepaja-Kit (missing-16th industrial panic + P-Locks)
  10. 6/8 vs 4/4 Hemiola Boss                — Taistelurummut (Neural) + Sotatimpani & Taiko

Usage:
  python3 tools/songs/generate_toimintarytmit.py ~/super-studio-projects/toimintarytmit --render --bounce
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
from core.kinds import beats_per_bar
from core.rhythm_grid import default_rhythm_grid, set_grid_span
from engine.audio_io import read_audio_file, write_audio_file
from engine.project_io import record_recent_project
from engine.protocol import GuideSynthEngine
from engine.runner import StudioRunner
from engine.stem_engine import StemSynthEngine
from engine.store import AudioBlobStore
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("134")
KEY = "D minor"


def _nt(
    sb: float,
    dur: float,
    pitch: int,
    vel: int = 108,
    *,
    prob: float | None = None,
    p_locks: dict[str, float] | None = None,
) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    if prob is not None and prob < 0.999:
        d["prob"] = Decimal(f"{prob:.2f}")
    if p_locks:
        d["p_locks"] = {k: Decimal(f"{v:.2f}") for k, v in p_locks.items()}
    return d


# ── 10 Unusual Action Rhythm Generators ──────────────────────────────────

def _01_7_8_chase() -> list[dict[str, Any]]:
    """7/8 (3.5 beats/bar, 2+2+3 grouping): relentless asymmetric thriller chase (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 3.5
    for bar in range(4):
        o = bar * bpb
        # 2+2+3 eighth-note accents: 0.0, 1.0, 2.0 (+ 3.0 push!)
        out += [
            _nt(o + 0.0,  0.25, 36, 124),  # Kick on 1
            _nt(o + 0.75, 0.25, 36, 98),   # Syncopated kick pickup
            _nt(o + 1.0,  0.25, 38, 120),  # Snare on 3rd eighth
            _nt(o + 1.75, 0.25, 38, 56),   # Ghost snare
            _nt(o + 2.0,  0.25, 36, 118),  # Kick on 5th eighth (start of 3-group)
            _nt(o + 2.5,  0.25, 38, 116),  # Snare on 6th eighth
            _nt(o + 3.0,  0.25, 45, 110 if bar < 3 else 124),  # Tom push on 7th eighth
        ]
        # Relentless 16th/8th hi-hat engine
        for i in range(7):
            p_h = 46 if i == 6 else 42
            v_h = 104 if i in (0, 2, 4) else 72
            out.append(_nt(o + i * 0.5, 0.25, p_h, v_h))
        if bar == 0:
            out.append(_nt(o + 0.0, 0.5, 49, 114))
        if bar == 3:
            # Frantic 7/8 turnaround fill
            out += [_nt(o + 2.75, 0.25, 38, 108), _nt(o + 3.25, 0.25, 45, 120)]
    return out


def _02_5_4_stealth_toms() -> list[dict[str, Any]]:
    """5/4 (5.0 beats/bar, 3+2 stealth): tense Sicario/thriller war-tom & taiko pulse (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 5.0
    for bar in range(4):
        o = bar * bpb
        # Deep war-tom & taiko (MIDI 36..52) in hypnotic 3 + 2 pattern
        out += [
            _nt(o + 0.0,  0.75, 36, 122),
            _nt(o + 0.75, 0.5,  41, 88),
            _nt(o + 1.5,  0.75, 38, 114),
            _nt(o + 2.25, 0.5,  43, 94),
            _nt(o + 3.0,  0.75, 36, 120),  # +2 group hits hard!
            _nt(o + 3.5,  0.5,  48, 106),
            _nt(o + 4.0,  0.5,  43, 112),
            _nt(o + 4.5,  0.5,  41, 100 if bar < 3 else 122),
        ]
        if bar in (1, 3):
            out.append(_nt(o + 4.75, 0.25, 50, 112))
    return out


def _02_5_4_stealth_ticks() -> list[dict[str, Any]]:
    """5/4 companion rimshot & tight hat clockwork layer (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 5.0
    for bar in range(4):
        o = bar * bpb
        for s in range(10):
            out.append(_nt(o + s * 0.5, 0.25, 42, 92 if s in (0, 3, 6, 8) else 56))
        out += [_nt(o + 1.5, 0.25, 37, 108), _nt(o + 3.0, 0.25, 37, 116), _nt(o + 4.5, 0.25, 39, 98)]
    return out


def _03_9_8_balkan_fury() -> list[dict[str, Any]]:
    """9/8 (4.5 beats/bar, 2+2+2+3 Aksak): explosive acoustic neural drum melee (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 4.5
    for bar in range(4):
        o = bar * bpb
        # 2+2+2+3 eighth-note accents at 0.0, 1.0, 2.0, 3.0 (3-group = 3.0, 3.5, 4.0)
        out += [
            _nt(o + 0.0,  0.25, 36, 124),  # Kick 1
            _nt(o + 0.5,  0.25, 42, 80),
            _nt(o + 1.0,  0.25, 38, 118),  # Snare 2
            _nt(o + 1.5,  0.25, 36, 102),
            _nt(o + 2.0,  0.25, 36, 120),  # Kick 3
            _nt(o + 2.5,  0.25, 38, 72),   # Ghost snare
            _nt(o + 3.0,  0.25, 38, 124),  # Aksak 3-group accent!
            _nt(o + 3.5,  0.25, 36, 116),
            _nt(o + 4.0,  0.25, 45, 118),  # Tom gallop into Bar 1!
        ]
        for i in range(9):
            out.append(_nt(o + i * 0.5, 0.25, 51 if bar >= 2 else 42, 102 if i in (0, 2, 4, 6) else 68))
        if bar == 0:
            out.append(_nt(o + 0.0, 0.5, 49, 118))
    return out


def _04_11_8_labyrinth_drums() -> list[dict[str, Any]]:
    """11/8 (5.5 beats/bar, 3+3+3+2): disorienting sci-fi escape rhythm (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 5.5
    for bar in range(4):
        o = bar * bpb
        # Accents at eighths 0, 3, 6, 9 -> beats 0.0, 1.5, 3.0, 4.5
        out += [
            _nt(o + 0.0,  0.25, 36, 125),
            _nt(o + 0.5,  0.25, 42, 74),
            _nt(o + 1.0,  0.25, 36, 96),
            _nt(o + 1.5,  0.25, 38, 122),
            _nt(o + 2.0,  0.25, 38, 60),
            _nt(o + 2.5,  0.25, 36, 108),
            _nt(o + 3.0,  0.25, 36, 120),
            _nt(o + 3.5,  0.25, 39, 112),
            _nt(o + 4.0,  0.25, 36, 100),
            _nt(o + 4.5,  0.25, 38, 125),  # Sharp 2-eighth snap at bar end!
            _nt(o + 5.0,  0.25, 45, 114),
        ]
        for i in range(11):
            out.append(_nt(o + i * 0.5, 0.25, 46 if i == 10 else 42, 100 if i in (0, 3, 6, 9) else 66))
    return out


def _04_11_8_cymbals() -> list[dict[str, Any]]:
    """11/8 companion B20 Cymbal Plate dark china & splash accents (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 5.5
    for bar in range(4):
        o = bar * bpb
        if bar in (0, 2):
            out.append(_nt(o + 0.0, 0.75, 52, 104))  # Dark China
        out.append(_nt(o + 3.0, 0.5, 55, 88))        # Splash on 3rd 3-group
        if bar == 3:
            out.append(_nt(o + 4.5, 0.75, 57, 116))  # Heavy Crash
    return out


def _05_polymeter_elektron() -> tuple[list[dict[str, Any]], dict[str, int]]:
    """4/4 Elektron polymetric machine: Kick=5s, Snare=7s, Hat=11s, Clap=13s + P-Locks & hit prob!"""
    lane_lengths = {"36": 5, "38": 7, "42": 11, "39": 13}
    notes = [
        # Kick (5-step cycle: 1.25 beats)
        _nt(0.0,  0.25, 36, 125, p_locks={"punch": 0.94, "tone": 0.42}),
        _nt(0.75, 0.25, 36, 98,  p_locks={"punch": 0.60, "tone": 0.78}),
        # Snare (7-step cycle: 1.75 beats)
        _nt(0.5,  0.25, 38, 120, p_locks={"punch": 0.88, "tone": 0.82}),
        _nt(1.25, 0.25, 38, 66,  prob=0.65, p_locks={"tone": 0.30}),
        # Closed Hat (11-step cycle: 2.75 beats)
        _nt(0.0,  0.25, 42, 104),
        _nt(0.25, 0.25, 42, 62, prob=0.75),
        _nt(0.75, 0.25, 42, 98, p_locks={"tone": 0.92}),
        _nt(1.5,  0.25, 42, 86),
        _nt(2.0,  0.25, 42, 110, p_locks={"tone": 0.96}),
        _nt(2.5,  0.25, 42, 64, prob=0.55),
        # Clap (13-step cycle: 3.25 beats)
        _nt(1.0,  0.25, 39, 116, p_locks={"room_mix": 0.62}),
        _nt(2.75, 0.25, 39, 84,  prob=0.70, p_locks={"tone": 0.25}),
    ]
    return notes, lane_lengths


def _06_13_8_titan_march_taiko() -> list[dict[str, Any]]:
    """13/8 (6.5 beats/bar, 3+3+2+3+2): colossal staggering boss-fight war drums (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 6.5
    for bar in range(4):
        o = bar * bpb
        # 3+3+2+3+2 eighths -> beats 0.0, 1.5, 3.0, 4.0, 5.5
        out += [
            _nt(o + 0.0, 0.75, 36, 126),  # Colossal low boom
            _nt(o + 1.0, 0.25, 43, 82),
            _nt(o + 1.5, 0.75, 38, 120),  # 2nd heavy stride
            _nt(o + 2.5, 0.25, 45, 88),
            _nt(o + 3.0, 0.5,  48, 114),  # Short 2-eighth stagger!
            _nt(o + 3.5, 0.5,  41, 96),
            _nt(o + 4.0, 0.75, 36, 124),  # 3-eighth rumble
            _nt(o + 4.75, 0.25, 45, 92),
            _nt(o + 5.0, 0.5,  43, 108),
            _nt(o + 5.5, 0.5,  48, 122),  # Final 2-eighth slam!
            _nt(o + 6.0, 0.5,  38, 116),
        ]
    return out


def _06_13_8_titan_anvil() -> list[dict[str, Any]]:
    """13/8 companion iron anvil tolls locking onto the 3+3+2+3+2 boss stride (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 6.5
    for bar in range(4):
        o = bar * bpb
        out.append(_nt(o + 0.0, 2.0, 26, 114))
        out.append(_nt(o + 3.0, 1.5, 33, 102))
        if bar in (1, 3):
            out.append(_nt(o + 5.5, 1.0, 38, 108))
    return out


def _07_tuplet_cyber_break() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """4/4 Moldable Rhythm Grid: Bar 1 quintuplets (÷5), Bar 2 septuplets (÷7), Bar 3 heavy Sw67, Bar 4 ÷5!"""
    rg = default_rhythm_grid()
    rg = set_grid_span(rg, 0.0, 4.0, div=5)
    rg = set_grid_span(rg, 4.0, 8.0, div=7)
    rg = set_grid_span(rg, 8.0, 12.0, div=6, ratios=[2, 1, 2, 1, 2, 1])
    rg = set_grid_span(rg, 12.0, 16.0, div=5)

    notes: list[dict[str, Any]] = []
    # Bar 1 (0..4): 5-tuplet drunken cyber-groove (each slot = 0.8 beats!)
    for k, (p, v) in enumerate([(36, 124), (42, 86), (38, 120), (36, 106), (45, 112)]):
        notes.append(_nt(k * 0.8, 0.25, p, v))
        notes.append(_nt(k * 0.8 + 0.4, 0.2, 42, 70))
    # Bar 2 (4..8): 7-tuplet rushing break (each slot = 4/7 = 0.5714 beats!)
    step7 = 4.0 / 7.0
    for k, (p, v) in enumerate([(36, 125), (42, 84), (37, 96), (38, 122), (36, 108), (42, 92), (39, 118)]):
        notes.append(_nt(4.0 + k * step7, 0.22, p, v))
    # Bar 3 (8..12): Heavy drunken 67% swing (2:1 lopsided triplet feel)
    sw_beats = [8.0, 8.8889, 9.3333, 10.2222, 10.6667, 11.5556]
    for b, p, v in zip(sw_beats, [36, 42, 38, 36, 36, 38], [124, 90, 120, 100, 114, 122]):
        notes.append(_nt(b, 0.25, p, v))
        notes.append(_nt(b, 0.25, 42, 84))
    # Bar 4 (12..16): 5-tuplet crescendo slam back to 1!
    for k, (p, v) in enumerate([(36, 124), (38, 108), (45, 112), (38, 122), (49, 120)]):
        notes.append(_nt(12.0 + k * 0.8, 0.25, p, v))
        if k == 4:
            notes.append(_nt(12.0 + k * 0.8, 0.25, 36, 125))
    return notes, rg


def _08_7_8_sword_duel_steel() -> list[dict[str, Any]]:
    """7/8 Sword Duel: razor-sharp Sword Steel clashes (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 3.5
    for bar in range(4):
        o = bar * bpb
        out += [
            _nt(o + 0.0, 0.5, 67, 116),   # Clash 1
            _nt(o + 1.5, 0.5, 72, 108),   # Parry high
            _nt(o + 2.5, 0.5, 64, 120 if bar % 2 == 1 else 102),  # Heavy blade lock
        ]
    return out


def _08_7_8_sword_duel_shaker() -> list[dict[str, Any]]:
    """7/8 Sword Duel: frantic Sleigh Bells / Maracas / Tambourine chase pulse (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 3.5
    for bar in range(4):
        o = bar * bpb
        # 14 sixteenth-note slots per 7/8 bar!
        for s in range(14):
            p = 54 if s in (0, 4, 8) else (70 if s % 2 == 0 else 71)
            v = 114 if s in (0, 4, 8) else (88 if s == 12 else 68)
            out.append(_nt(o + s * 0.25, 0.2, p, v))
        if bar in (1, 3):
            out.append(_nt(o + 3.0, 0.25, 84, 112))  # Sleigh Bells Accent flash!
    return out


def _08_7_8_sword_duel_cymbals() -> list[dict[str, Any]]:
    """7/8 Sword Duel: B20 Dark China & Ride metallic duel slashes (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 3.5
    for bar in range(4):
        o = bar * bpb
        out += [
            _nt(o + 0.0, 0.5, 52 if bar % 2 == 0 else 49, 108),
            _nt(o + 1.0, 0.25, 51, 92),
            _nt(o + 2.0, 0.5, 55, 98),
            _nt(o + 3.0, 0.25, 46, 104),
        ]
    return out


def _09_15_16_panic_machine() -> list[dict[str, Any]]:
    """15/16 (3.75 beats/bar, 4+4+4+3): missing-16th industrial panic that trips forward every bar!"""
    out: list[dict[str, Any]] = []
    bpb = 3.75
    for bar in range(4):
        o = bar * bpb
        # 15 sixteenth steps: groups [0..3], [4..7], [8..11], [12..14] (missing 16th!)
        out += [
            _nt(o + 0.0,  0.25, 36, 126, p_locks={"punch": 0.96, "tone": 0.55}),
            _nt(o + 0.5,  0.25, 36, 96),
            _nt(o + 1.0,  0.25, 38, 122, p_locks={"tone": 0.88}),
            _nt(o + 1.75, 0.25, 36, 112),
            _nt(o + 2.0,  0.25, 36, 120),
            _nt(o + 2.5,  0.25, 39, 114, p_locks={"tone": 0.92}),
            _nt(o + 3.0,  0.25, 38, 125, p_locks={"punch": 0.98, "tone": 0.95}),  # 3-step snap!
            _nt(o + 3.25, 0.25, 36, 114),
            _nt(o + 3.5,  0.25, 37, 118),
        ]
        for s in range(15):
            out.append(_nt(o + s * 0.25, 0.2, 42, 102 if s in (0, 4, 8, 12) else 64))
    return out


def _10_6_8_hemiola_neural() -> list[dict[str, Any]]:
    """6/8 (3.0 beats/bar): pounding 3-against-2 tribal battle hemiola on Neural Drums (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 3.0
    for bar in range(4):
        o = bar * bpb
        # 6/8 feel (beats 0.0 & 1.5) clashing with 3/4 hemiola kicks (0.0, 1.0, 2.0)!
        out += [
            _nt(o + 0.0, 0.25, 36, 125),
            _nt(o + 0.5, 0.25, 45, 96),
            _nt(o + 1.0, 0.25, 36, 116),  # Hemiola 2-against-3 cross-kick!
            _nt(o + 1.5, 0.25, 38, 125),  # Backbeat snare on dot-quarter 2!
            _nt(o + 2.0, 0.25, 36, 118),  # Hemiola 3rd cross-kick!
            _nt(o + 2.5, 0.25, 45, 112),
        ]
        for i in range(6):
            out.append(_nt(o + i * 0.5, 0.25, 51 if bar >= 2 else 42, 104 if i in (0, 3) else 72))
        if bar in (0, 2):
            out.append(_nt(o + 0.0, 0.5, 49, 118))
    return out


def _10_6_8_hemiola_taiko() -> list[dict[str, Any]]:
    """6/8 companion War Taiko playing strict 3/4 cross-rhythm against the 6/8 drums (4 bars)."""
    out: list[dict[str, Any]] = []
    bpb = 3.0
    for bar in range(4):
        o = bar * bpb
        out += [
            _nt(o + 0.0, 0.5, 36, 122),
            _nt(o + 1.0, 0.5, 41, 114),
            _nt(o + 2.0, 0.5, 43, 118),
            _nt(o + 2.5, 0.5, 48, 108),
        ]
    return out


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
    title_n = g.create_node("text", {"value": "Toimintarytmit", "language": "fi", "role": "title"}, name="Song Title", label="Toimintarytmit", node_id="title")
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)
    g.bind_tag("project.title", title_n.id)

    # ── 7 Action Percussion Voices ────────────────────────────────────────
    def _wasm_v(nid: str, name: str, cart_id: str, knobs: dict[str, float]) -> Any:
        cap = g.create_node("text", {"value": f"{name} ({cart_id})", "language": "fi", "role": "caption"}, label=f"{name} Caption")
        return g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": "",
                "caption_node_id": cap.id,
                "engine_id": "wasm_synth",
                "model_ref": cart_id,
                "default_params": {"knobs": knobs},
            },
            name=name,
            label=name,
            node_id=nid,
        )

    v_kit = _wasm_v("voice_kit", "Konepaja-Kit (WASM)", "gestate_drums_v1", {"punch": 0.78, "tone": 0.62, "room_mix": 0.22})
    cap_nd = g.create_node("text", {"value": "acoustic action drum kit", "language": "en", "role": "caption"}, label="Taistelurummut Caption")
    v_neural_drums = g.create_node(
        "voice",
        {
            "name": "Taistelurummut (Neural)",
            "role": "instrument",
            "caption": "",
            "caption_node_id": cap_nd.id,
            "engine_id": "stem_synth",
            "model_ref": "stem_synth_v2",
            "default_params": {"instrument": "drums"},
        },
        name="Taistelurummut (Neural)",
        label="Taistelurummut (Neural)",
        node_id="voice_neural_drums",
    )
    v_taiko = _wasm_v("voice_taiko", "Sotatimpani & Taiko", "gestate_membrane_v1", {"kettle_tune": 0.36, "skin_decay": 0.56, "stick_snap": 0.74, "room_mix": 0.28})
    v_steel = _wasm_v("voice_steel", "Teräs & Miekka", "gestate_sword_steel_v1", {"clash": 0.88, "scrape": 0.36, "alloy": 0.52, "ring": 0.44, "hall": 0.24})
    v_cym = _wasm_v("voice_cymbals", "Peltilautaset (B20)", "gestate_cymbal_plate_v1", {"plate_bright": 0.64, "turbulence": 0.72, "decay_knob": 0.58})
    v_shaker = _wasm_v("voice_shaker", "Kulkus-Shaker", "gestate_shaker_bells_v1", {"shimmer": 0.76, "shake": 0.62, "body": 0.66, "room": 0.16})
    v_anvil = _wasm_v("voice_anvil", "Alasin (Rauta)", "gestate_monolith_bell_v1", {"alloy": 0.52, "clang": 0.84, "grit": 0.56, "decay_knob": 0.70, "abyss": 0.42})

    # ── 4 Bespoke Action Instruments (built specifically for the 10-track action album!) ──
    _wasm_v("voice_war_brass", "Sotatorvi · Braaam", "gestate_war_brass_v1", {"blare": 0.78, "sub_amt": 0.72, "growl": 0.46, "swell": 0.48, "hall": 0.48})
    _wasm_v("voice_reese_bass", "Cyber-Reese Basso", "gestate_reese_bass_v1", {"detune": 0.58, "snarl": 0.72, "grit": 0.76, "sub_amt": 0.64, "glide": 0.28})
    _wasm_v("voice_djent_guitar", "Djent-Kitara", "gestate_djent_guitar_v1", {"palm_mute": 0.56, "amp_gain": 0.80, "pick_amt": 0.68, "cab_tone": 0.62, "room_amt": 0.24})
    _wasm_v("voice_spiccato_strings", "Spiccato-Jouset", "gestate_string_spiccato_v1", {"bite": 0.72, "tight": 0.76, "section_amt": 0.64, "tone": 0.56, "hall": 0.38})

    # ── 4 Murtunut Sekunti Album-Signature Voices (Kello, Acid 303, Vartija, Sooloviulu) ──
    _wasm_v("voice_kello", "Kello (Marimba)", "gestate_marimba_v1", {"decay_knob": 0.05, "mallet_hard": 0.08, "material": 0.07, "room_mix": 0.0})
    _wasm_v("voice_acid303", "Acid 303", "gestate_acid_303_v1", {})
    cap_var = g.create_node("text", {"value": "aggressive finnish action vocal shout", "language": "en", "role": "caption"}, label="Vartija Caption")
    g.create_node(
        "voice",
        {
            "name": "Vartija (Laulu)",
            "role": "vocal",
            "caption": "",
            "caption_node_id": cap_var.id,
            "engine_id": "finnish_svs",
            "model_ref": "finnish_svs_v2",
            "default_params": {
                "choir_section": "mixed",
                "choir_spread": 0.65,
                "choir_voices": 2,
                "vocal_effort": 1.0,
                "vocal_loudness": 1.0,
            },
        },
        name="Vartija (Laulu)",
        label="Vartija (Laulu)",
        node_id="voice_vartija",
    )
    cap_vln = g.create_node("text", {"value": "solo thriller violin", "language": "en", "role": "caption"}, label="Sooloviulu Caption")
    g.create_node(
        "voice",
        {
            "name": "Sooloviulu (Neural)",
            "role": "instrument",
            "caption": "",
            "caption_node_id": cap_vln.id,
            "engine_id": "stem_synth",
            "model_ref": "stem_synth_v2",
            "default_params": {"instrument": "violin"},
        },
        name="Sooloviulu (Neural)",
        label="Sooloviulu (Neural)",
        node_id="voice_viulu",
    )

    # ── 10 Unusual Rhythm Seed Phrases ────────────────────────────────────
    def _phr(
        nid: str,
        name: str,
        bars: int,
        notes: list[dict[str, Any]],
        *,
        time_sig: str = "4/4",
        lane_lengths: dict[str, int] | None = None,
        rhythm_grid: dict[str, Any] | None = None,
        view_mode: str = "steps",
    ) -> Any:
        pl: dict[str, Any] = {
            "name": name,
            "length_bars": Decimal(str(bars)),
            "notes": notes,
            "lyrics_text": "",
            "language": "fi",
        }
        if time_sig != "4/4":
            pl["time_sig"] = time_sig
        if lane_lengths:
            pl["lane_lengths"] = lane_lengths
        if rhythm_grid:
            pl["rhythm_grid"] = rhythm_grid
        return g.create_node("phrase", pl, name=name, label=name, node_id=nid, metadata={"view_mode": view_mode})

    p01 = _phr("phrase_01_7_8", "01 · 7/8 Takaa-ajo (2+2+3)", 4, _01_7_8_chase(), time_sig="7/8")
    p02_t = _phr("phrase_02_5_4_taiko", "02 · 5/4 Hiipivä Taiko (3+2)", 4, _02_5_4_stealth_toms(), time_sig="5/4", view_mode="piano")
    p02_k = _phr("phrase_02_5_4_ticks", "02 · 5/4 Hiipivä Kello (3+2)", 4, _02_5_4_stealth_ticks(), time_sig="5/4")
    p03 = _phr("phrase_03_9_8", "03 · 9/8 Balkani-Raivo (2+2+2+3)", 4, _03_9_8_balkan_fury(), time_sig="9/8")
    p04_d = _phr("phrase_04_11_8_kit", "04 · 11/8 Labyrintti (3+3+3+2)", 4, _04_11_8_labyrinth_drums(), time_sig="11/8")
    p04_c = _phr("phrase_04_11_8_cym", "04 · 11/8 Labyrintti Pelti", 4, _04_11_8_cymbals(), time_sig="11/8")
    p05_notes, p05_ll = _05_polymeter_elektron()
    p05 = _phr("phrase_05_poly", "05 · Polymetri 5-7-11-13 (Elektron)", 4, p05_notes, lane_lengths=p05_ll)
    p06_t = _phr("phrase_06_13_8_taiko", "06 · 13/8 Titaanien Marssi (Taiko)", 4, _06_13_8_titan_march_taiko(), time_sig="13/8", view_mode="piano")
    p06_a = _phr("phrase_06_13_8_anvil", "06 · 13/8 Titaanien Alasin", 4, _06_13_8_titan_anvil(), time_sig="13/8", view_mode="piano")
    p07_notes, p07_rg = _07_tuplet_cyber_break()
    p07 = _phr("phrase_07_tuplets", "07 · 5- & 7-Tupletit (Cyber-Break)", 4, p07_notes, rhythm_grid=p07_rg, view_mode="piano")
    p08_s = _phr("phrase_08_duel_steel", "08 · 7/8 Miekka-Iskut", 4, _08_7_8_sword_duel_steel(), time_sig="7/8", view_mode="piano")
    p08_h = _phr("phrase_08_duel_shaker", "08 · 7/8 Kulkus-Marakassi", 4, _08_7_8_sword_duel_shaker(), time_sig="7/8")
    p08_c = _phr("phrase_08_duel_cym", "08 · 7/8 Peltilautaset", 4, _08_7_8_sword_duel_cymbals(), time_sig="7/8")
    p09 = _phr("phrase_09_15_16", "09 · 15/16 Paniikki-Kone (4+4+4+3)", 4, _09_15_16_panic_machine(), time_sig="15/16")
    p10_n = _phr("phrase_10_6_8_neural", "10 · 6/8 vs 4/4 Hemiola Boss", 4, _10_6_8_hemiola_neural(), time_sig="6/8")
    p10_t = _phr("phrase_10_6_8_taiko", "10 · 6/8 Hemiola Taiko", 4, _10_6_8_hemiola_taiko(), time_sig="6/8", view_mode="piano")

    # ── Punchy Action Drum Mixer ──────────────────────────────────────────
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

    ch_room = _ch(
        "ch_action_room",
        "Action Hall (Send)",
        "action_room",
        "-5.5",
        "0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 140},
            {"type": "room", "enabled": True, "decay_sec": 1.35, "wet": 1.0},
        ],
        [],
    )
    ch_kello = _ch(
        "ch_kello",
        "Kello",
        "kello",
        "0.0",
        "0.0",
        [
            {"type": "delay", "enabled": True, "time_ms": 375.0, "feedback": 0.35, "wet": 0.35},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_bitcrush_8bit_v1", "knobs": {"bits": 0.58, "crush": 0.58, "tone": 0.64, "wet": 0.15}},
        ],
        [("s_room", ch_room.id, "0.14")],
    )
    ch_kit = _ch(
        "ch_kit",
        "Konepaja-Kit",
        "kit",
        "0.0",
        "0.0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 34},
            {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": 0.5, "high_db": 1.8},
            {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 3.0, "attack_ms": 8.0, "release_ms": 95.0},
            {"type": "drive", "enabled": True, "amount": 0.16},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_beat_repeat_v1", "knobs": {"grid": 56.0, "interval": 0.896, "pitch_drop": 0.42, "stutter": 0.52, "wet": 0.0}},
        ],
        [("s_room", ch_room.id, "0.18")],
    )
    ch_acid = _ch(
        "ch_acid303",
        "Acid 303",
        "acid303",
        "-2.0",
        "-0.08",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 85},
            {"type": "eq3", "enabled": True, "low_db": 0.0, "mid_db": 1.5, "high_db": 1.2},
            {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 3.2, "attack_ms": 6.0, "release_ms": 90.0, "sidechain_node_id": "ch_kit"},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_jet_flanger_v1", "knobs": {"depth": 0.84, "feedback": 0.74, "mode": 0.14, "rate": 0.42, "wet": 0.0}},
        ],
        [("s_room", ch_room.id, "0.16")],
    )
    ch_vartija = _ch(
        "ch_vartija",
        "Vartija (Laulu)",
        "vartija",
        "1.5",
        "0.0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 120},
            {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 2.8, "high_db": 2.5},
            {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.6, "attack_ms": 6.0, "release_ms": 95.0},
            {"type": "drive", "enabled": True, "amount": 0.18},
            {"type": "delay", "enabled": True, "time_ms": 112.0, "feedback": 0.26, "wet": 0.18},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_jet_flanger_v1", "knobs": {"depth": 0.55, "feedback": -0.48, "mode": 0.45, "rate": 0.65, "wet": 0.20}},
        ],
        [("s_room", ch_room.id, "0.22")],
    )
    ch_neural = _ch(
        "ch_neural_drums",
        "Taistelurummut",
        "neural_drums",
        "0.5",
        "0.0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 32},
            {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": 0.5, "high_db": 1.0},
            {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 2.8, "attack_ms": 10.0, "release_ms": 110.0},
        ],
        [("s_room", ch_room.id, "0.22")],
    )
    ch_taiko = _ch(
        "ch_taiko",
        "Sotatimpani & Taiko",
        "taiko",
        "-1.0",
        "-0.08",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 30},
            {"type": "eq3", "enabled": True, "low_db": 2.0, "mid_db": 0.0, "high_db": 1.0},
            {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.6, "attack_ms": 12.0, "release_ms": 140.0},
        ],
        [("s_room", ch_room.id, "0.28")],
    )
    ch_metal = _ch(
        "ch_metal",
        "Teräs & Pellit",
        "metal",
        "-4.5",
        "0.16",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 120},
            {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 0.5, "high_db": -1.5},
        ],
        [("s_room", ch_room.id, "0.30")],
    )
    ch_shaker = _ch(
        "ch_shaker",
        "Kulkus-Shaker",
        "shaker",
        "-4.0",
        "-0.22",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 220},
        ],
        [("s_room", ch_room.id, "0.16")],
    )
    ch_brass = _ch(
        "ch_war_brass",
        "Sotatorvi · Braaam",
        "war_brass",
        "-4.0",
        "0.0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 32},
            {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": 0.5, "high_db": 1.2},
            {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 2.4, "attack_ms": 14.0, "release_ms": 160.0},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_jet_flanger_v1", "knobs": {"depth": 0.60, "feedback": 0.44, "mode": 0.30, "rate": 0.20, "wet": 0.22}},
        ],
        [("s_room", ch_room.id, "0.22")],
    )
    ch_reese = _ch(
        "ch_reese_bass",
        "Cyber-Reese Basso",
        "reese_bass",
        "-3.5",
        "0.0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 30},
            {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": 0.5, "high_db": 0.5},
            {"type": "comp", "enabled": True, "threshold_db": -17.0, "ratio": 3.5, "attack_ms": 5.0, "release_ms": 95.0, "sidechain_node_id": "ch_kit"},
        ],
        [("s_room", ch_room.id, "0.08")],
    )
    ch_djent = _ch(
        "ch_djent_guitar",
        "Djent-Kitara",
        "djent_guitar",
        "-3.5",
        "0.0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 90},
            {"type": "eq3", "enabled": True, "low_db": 0.0, "mid_db": 1.5, "high_db": 1.0},
            {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.8, "attack_ms": 6.0, "release_ms": 95.0},
            {"type": "drive", "enabled": True, "amount": 0.14},
        ],
        [("s_room", ch_room.id, "0.14")],
    )
    ch_strings = _ch(
        "ch_spiccato_strings",
        "Spiccato-Jouset",
        "spiccato_strings",
        "-4.5",
        "0.0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 105},
            {"type": "eq3", "enabled": True, "low_db": -0.5, "mid_db": 1.0, "high_db": 1.8},
            {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 2.2, "attack_ms": 10.0, "release_ms": 120.0},
            {"type": "chorus", "enabled": True, "rate_hz": 0.6, "depth_ms": 2.5, "wet": 0.16},
        ],
        [("s_room", ch_room.id, "0.24")],
    )
    ch_viulu = _ch(
        "ch_viulu",
        "Sooloviulu",
        "viulu",
        "-6.0",
        "0.20",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 220},
            {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -1.5, "high_db": -1.0},
            {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 2.8, "attack_ms": 12.0, "release_ms": 120.0},
            {"type": "delay", "enabled": True, "time_ms": 224.0, "feedback": 0.30, "wet": 0.22},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_bitcrush_8bit_v1", "knobs": {"bits": 0.64, "crush": 0.42, "tone": 0.58, "wet": 0.10}},
        ],
        [("s_room", ch_room.id, "0.38")],
    )

    m_gn = _dec("0", "dB")
    m_lufs = _dec("-13.5", "LUFS")
    m_fx = _fx(
        [
            {"type": "hpf", "enabled": True, "freq_hz": 28},
            {"type": "comp", "enabled": True, "threshold_db": -12.0, "ratio": 2.4, "attack_ms": 14.0, "release_ms": 140.0},
            {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
        ],
        "Master Bus FX",
        "master",
    )
    board = g.create_node(
        "mix_board",
        {
            "name": "Master Mix",
            "channel_ids": [
                ch_kello.id, ch_kit.id, ch_neural.id, ch_acid.id, ch_vartija.id,
                ch_brass.id, ch_reese.id, ch_djent.id, ch_strings.id, ch_viulu.id,
                ch_taiko.id, ch_metal.id, ch_shaker.id, ch_room.id,
            ],
            "gain_db": Decimal("0"),
            "pan": Decimal("0"),
            "mute": False,
            "solo": False,
            "target_lufs": Decimal("-13.5"),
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

    # ── Showcase Track with Timeline Markers (all 10 grooves back-to-back!) ──
    lanes = [
        {"lane_id": "lane_kello",   "label": "Kello (Murtunut Sekunti)", "default_channel": "kello"},
        {"lane_id": "lane_kit",     "label": "Konepaja-Kit (WASM)",      "default_channel": "kit"},
        {"lane_id": "lane_neural",  "label": "Taistelurummut (Neural)",  "default_channel": "neural_drums"},
        {"lane_id": "lane_acid",    "label": "Acid 303",                 "default_channel": "acid303"},
        {"lane_id": "lane_vartija", "label": "Vartija (Laulu)",          "default_channel": "vartija"},
        {"lane_id": "lane_brass",   "label": "Sotatorvi · Braaam",       "default_channel": "war_brass"},
        {"lane_id": "lane_reese",   "label": "Cyber-Reese Basso",        "default_channel": "reese_bass"},
        {"lane_id": "lane_djent",   "label": "Djent-Kitara",             "default_channel": "djent_guitar"},
        {"lane_id": "lane_strings", "label": "Spiccato-Jouset",          "default_channel": "spiccato_strings"},
        {"lane_id": "lane_viulu",   "label": "Sooloviulu (Neural)",      "default_channel": "viulu"},
        {"lane_id": "lane_taiko",   "label": "Sotatimpani & Taiko",      "default_channel": "taiko"},
        {"lane_id": "lane_metal",   "label": "Teräs, Alasin & Pellit",   "default_channel": "metal"},
        {"lane_id": "lane_shaker",  "label": "Kulkus-Shaker",            "default_channel": "shaker"},
    ]

    # Each groove gets a clean slot on the showcase Track (spaced by its exact beat length + 2-beat breath!)
    groove_slots: list[tuple[str, str, list[tuple[Any, Any, str, str, int, str]]]] = [
        ("01 · 7/8 Takaa-ajo",        "#38BDF8", [(p01,   v_kit,          "lane_kit",    "kit",          11, "01 · 7/8 Takaa-ajo")]),
        ("02 · 5/4 Hiipivä",          "#A855F7", [(p02_t, v_taiko,        "lane_taiko",  "taiko",        12, "02 · 5/4 Taiko"), (p02_k, v_kit, "lane_kit", "kit", 13, "02 · 5/4 Ticks")]),
        ("03 · 9/8 Balkani-Raivo",    "#F97316", [(p03,   v_neural_drums, "lane_neural", "neural_drums", 14, "03 · 9/8 Neural")]),
        ("04 · 11/8 Labyrintti",      "#22C55E", [(p04_d, v_kit,          "lane_kit",    "kit",          15, "04 · 11/8 Kit"), (p04_c, v_cym, "lane_metal", "metal", 16, "04 · 11/8 Pellit")]),
        ("05 · Polymetri 5-7-11-13",  "#EC4899", [(p05,   v_kit,          "lane_kit",    "kit",          17, "05 · Polymetri")]),
        ("06 · 13/8 Titaanien Marssi","#EF4444", [(p06_t, v_taiko,        "lane_taiko",  "taiko",        18, "06 · 13/8 Taiko"), (p06_a, v_anvil, "lane_metal", "metal", 19, "06 · 13/8 Alasin")]),
        ("07 · 5- & 7-Tupletit",      "#F59E0B", [(p07,   v_kit,          "lane_kit",    "kit",          20, "07 · Cyber-Tupletit")]),
        ("08 · 7/8 Teräskaksintaistelu","#22D3EE",[(p08_s, v_steel,       "lane_metal",  "metal",        21, "08 · Miekka"), (p08_h, v_shaker, "lane_shaker", "shaker", 22, "08 · Shaker"), (p08_c, v_cym, "lane_metal", "metal", 23, "08 · Pellit")]),
        ("09 · 15/16 Paniikki-Kone",  "#E11D48", [(p09,   v_kit,          "lane_kit",    "kit",          24, "09 · 15/16 Paniikki")]),
        ("10 · 6/8 Hemiola Boss",     "#8B5CF6", [(p10_n, v_neural_drums, "lane_neural", "neural_drums", 25, "10 · 6/8 Neural"), (p10_t, v_taiko, "lane_taiko", "taiko", 26, "10 · 6/8 Taiko")]),
    ]

    blob_store = AudioBlobStore(audio_dir)
    wasm_eng = WasmSynthEngine(persistent=True)
    stem_eng = StemSynthEngine()
    runner = StudioRunner(blob_store, engines={"wasm_synth": wasm_eng, "stem_synth": stem_eng, "guide_synth": GuideSynthEngine()})

    clips: list[dict[str, Any]] = []
    markers: list[dict[str, Any]] = []
    cursor_b = 0.0
    clip_idx = 0
    try:
        for slot_label, m_col, items in groove_slots:
            markers.append({"beat": Decimal(f"{cursor_b:g}"), "label": slot_label, "color": m_col})
            slot_beats = 0.0
            for phr, voc, lane_id, chan, seed, clbl in items:
                clip_idx += 1
                ts = str(phr.payload.get("time_sig") or "4/4")
                p_beats = float(phr.payload.get("length_bars", 4)) * beats_per_bar(ts)
                slot_beats = max(slot_beats, p_beats)
                if render:
                    print(f"[{clip_idx}] Rendering {clbl} ({voc.name})...", flush=True)
                    ex = runner.render_realization(
                        g,
                        phrase_id=phr.id,
                        voice_id=voc.id,
                        seed=seed,
                        params={"skip_eval": True, "use_physics_fallback": True},
                        label=clbl,
                    )
                    clips.append(
                        {
                            "clip_id": f"clip_{clip_idx:02d}",
                            "source_node_id": ex.node.id,
                            "realization_id": ex.node.id,
                            "lane_id": lane_id,
                            "channel": chan,
                            "start_beat": Decimal(f"{cursor_b:g}"),
                            "gain_db": Decimal("0"),
                            "trim_start_sec": Decimal("0"),
                            "label": clbl,
                        }
                    )
                else:
                    clips.append(
                        {
                            "clip_id": f"clip_{clip_idx:02d}",
                            "source_node_id": phr.id,
                            "voice_node_id": voc.id,
                            "lane_id": lane_id,
                            "channel": chan,
                            "start_beat": Decimal(f"{cursor_b:g}"),
                            "gain_db": Decimal("0"),
                            "trim_start_sec": Decimal("0"),
                            "label": clbl,
                        }
                    )
            # Clean 2-beat breath between rhythm seeds on the showcase reel
            cursor_b += slot_beats + 2.0

        total_bars = int(np.ceil(cursor_b / 4.0)) + 1
        track = g.create_node(
            "track",
            {
                "name": "Toimintarytmit · Katalogi (10 rytmiä)",
                "length_bars": Decimal(str(total_bars)),
                "clips": clips,
                "lanes": lanes,
                "markers": markers,
            },
            name="Toimintarytmit · Katalogi",
            label="Track: Toimintarytmit · Katalogi",
            node_id="track_song",
            metadata={"active": True},
        )

        g.save_json(project_dir / "studio.json")
        record_recent_project(project_dir)

        if render and bounce:
            print("Rendering Action Rhythm Showcase Reel...", flush=True)
            ex_m = runner.render_track_against_mixer(
                g, track.id, board.id, name="Toimintarytmit (Showcase)", label="Toimintarytmit (Showcase)"
            )
            g.save_json(project_dir / "studio.json")
            src_wav = blob_store.path_for(str(ex_m.node.payload["audio_sha256"]))
            out_wav = project_dir / "toimintarytmit_showcase.wav"
            pcm, sr = read_audio_file(src_wav)
            nz = np.where(np.max(np.abs(pcm), axis=1) > 3e-4)[0]
            if nz.size:
                end_f = min(len(pcm), int(nz[-1]) + int(1.0 * sr))
                pcm = pcm[:end_f]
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
    ap.add_argument("project_dir", type=Path, default=Path("~/super-studio-projects/toimintarytmit"), nargs="?")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()
    build_project(args.project_dir, render=args.render, bounce=args.bounce)


if __name__ == "__main__":
    main()
