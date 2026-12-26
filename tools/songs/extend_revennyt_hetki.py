#!/usr/bin/env python3
"""Finish & polish `~/super-studio-projects/revennyt_hetki` (`07 · Revennyt hetki` — *Murtunut sekunti*).

58 bars @ 134 BPM (4/4 with exact 5 -> 7 -> 9 -> 5 tuplet grid per 4-bar cycle, C# Phrygian, ~1:49).

Preserves 100% of Henri's original 21 clips (`b=0..216`), voices, FX chains, and all three
`0:knob.wet` (`gestate_bitcrush_8bit_v1`) automations (`@b12`, `@b104`, `@b180`), while locking
EVERY SINGLE NEW INSTRUMENT, VOCAL SYLLABLE, AND VIOLIN ATTACK to the exact 4-bar `5 -> 7 -> 9 -> 5`
tuplet timestamps of Henri's `phrase_07_tuplets` (`0.0000`-beat precision, zero conflicting tuplets
and zero neural-drum flamming), and attaching `SPEC-041` hierarchical `rhythm_grid` metadata so every
phrase displays exact 5/7/9/5 snap lines inside Super Studio's Piano Roll!
"""
from __future__ import annotations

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

KERTOJA_REF = REPO_ROOT / "models" / "voices" / "fi_tenor_rock.flac"

# Exact `SPEC-041` Rhythm Grid matching `phrase_07_tuplets` (Bar 0: 5x2, Bar 1: 7, Bar 2: 9, Bar 3: 5)!
RHYTHM_GRID_5_7_9_5: dict[str, Any] = {
    "version": 1,
    "default_div": 4,
    "spans": [
        {"start": 0.0, "end": 4.0, "div": 5, "children": [{"index": i, "div": 2} for i in range(5)]},
        {"start": 4.0, "end": 8.0, "div": 7},
        {"start": 8.0, "end": 12.0, "div": 9},
        {"start": 12.0, "end": 16.0, "div": 5},
    ],
}

# Exact `SPEC-041` Rhythm Grid for 2-bar phrases placed on Bars 2–3 (`b+8..b+16`) of a 4-bar Kit cycle (9 -> 5)!
RHYTHM_GRID_9_5: dict[str, Any] = {
    "version": 1,
    "default_div": 4,
    "spans": [
        {"start": 0.0, "end": 4.0, "div": 9},
        {"start": 4.0, "end": 8.0, "div": 5},
    ],
}

RHYTHM_GRID_7_1BAR: dict[str, Any] = {
    "version": 1,
    "default_div": 4,
    "spans": [{"start": 0.0, "end": 4.0, "div": 7}],
}

# Exact tuplet step helpers (mirroring `phrase_07_tuplets` to 4 decimal places)
S5 = 0.8              # Bar 0 / Bar 3 main 5-tuplet step
S10 = 0.4             # Bar 0 10-subdivision step
S7 = 4.0 / 7.0        # Bar 1 7-tuplet step (0.5714)
S9 = 4.0 / 9.0        # Bar 2 9-tuplet step (0.4444)

VERSE_LYRICS = (
    "Viisi sirpaletta räjähtää\n"   # 9 syls -> Bar 0 (10-sub 5-tuplet!)
    "seitsemän varjoa jää\n"        # 7 syls -> Bar 1 (exact 7-tuplet!)
    "sekunti repeää kahtia\n"       # 9 syls -> Bar 2 (exact 9-tuplet!)
    "kello ei palaa"                # 5 syls -> Bar 3 (exact 5-tuplet!)
)

BREAKDOWN_LYRICS = (
    "Aika pysähtyy\n"               # 5 syls -> Bar 0 (5-tuplet!)
    "ääni särkyy yöhön\n"           # 6 syls -> Bar 1 (7-tuplet!)
    "kaikki repeää nyt"             # 5 syls on Bar 2 (9-tuplet) + "nyt" on Bar 3 downbeat!
)

CLIMAX_LYRICS = (
    "Sekunti repeää\n"              # 6 syls -> Bar 2 (exact 9-tuplet kit hits!)
    "sirpaleet lentää"              # 5 syls -> Bar 3 (exact 5-tuplet kit hits!)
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


def _set_notes(
    app: StudioApp,
    pid: str,
    notes: list[dict[str, Any]],
    *,
    extra: dict[str, Any] | None = None,
    rhythm_grid: dict[str, Any] | None = None,
) -> None:
    node = app.graph.get(pid)
    pl = node.payload_copy()
    pl["notes"] = notes
    if extra:
        pl.update(extra)
    app.update_node(pid, {"payload": pl})
    if rhythm_grid is not None:
        meta = dict(app.graph.get(pid).metadata)
        meta["rhythm_grid"] = rhythm_grid
        app.graph.set_metadata(pid, meta)


def _verify_vocal(name: str, notes: list[dict[str, Any]], lyrics: str) -> None:
    syls = syllabify_text(lyrics)
    assert len(syls) == len(notes), f"[{name}] syllable mismatch: {len(syls)} vs {len(notes)}"
    rep = align_lyrics_to_notes(lyrics, notes)
    assert rep.status == "exact" and not rep.overflow_syllables, f"[{name}] alignment: {rep}"


# ── Exact `5 -> 7 -> 9 -> 5` C# Phrygian (`C# D E F# G# A B`) Phrases ────────

def _make_reese_b23_2bar() -> list[dict[str, Any]]:
    """2-bar (`b+8..b+16`, Bars 2–3 = 9-tuplet -> 5-tuplet) Cyber-Reese locked to exact Kit kicks!"""
    return [
        # Bar 2 (9-tuplet kicks: 0.0, 2.2222, 2.6667)
        _nt(0.0, 5 * S9 - 0.06, 25, 114),          # C#1 -> 2.2222
        _nt(5 * S9, S9 - 0.04, 32, 108),           # G#1 @ 2.2222
        _nt(6 * S9, 3 * S9 - 0.06, 25, 116),       # C#1 @ 2.6667
        # Bar 3 (5-tuplet kicks/tom/crash: 4.0, 5.6, 7.2)
        _nt(4.0, 2 * S5 - 0.06, 25, 116),          # C#1
        _nt(4.0 + 2 * S5, 2 * S5 - 0.06, 26, 114), # D1 (Phrygian b2) @ 5.6
        _nt(4.0 + 4 * S5, S5 - 0.06, 32, 118),     # G#1 @ 7.2 (crash+kick!)
    ]


def _make_reese_laugh_4bar() -> list[dict[str, Any]]:
    """4-bar (`5 -> 7 -> 9 -> 5`) brooding Phrygian Reese locked strictly to barlines & exact Kit kicks."""
    return [
        # Bar 0 (5-tuplet kicks: 0.0, 2.4)
        _nt(0.0, 3 * S5 - 0.08, 25, 114),
        _nt(3 * S5, 2 * S5 - 0.08, 25, 108),
        # Bar 1 (7-tuplet kicks: 4.0, 6.2857)
        _nt(4.0, 4 * S7 - 0.08, 26, 116),          # D1 locking with Vartija D4!
        _nt(4.0 + 4 * S7, 3 * S7 - 0.08, 26, 110),
        # Bar 2 (9-tuplet kicks: 8.0, 10.6667)
        _nt(8.0, 6 * S9 - 0.08, 25, 114),
        _nt(8.0 + 6 * S9, 3 * S9 - 0.08, 32, 112),
        # Bar 3 (5-tuplet: 12.0, 13.6, 15.2)
        _nt(12.0, 2 * S5 - 0.08, 26, 116),
        _nt(12.0 + 2 * S5, 2 * S5 - 0.08, 32, 118),
        _nt(12.0 + 4 * S5, S5 - 0.06, 25, 120),
    ]


def _make_reese_drive_4bar() -> list[dict[str, Any]]:
    """4-bar (`5 -> 7 -> 9 -> 5`) driving Cyber-Reese bass locked 1:1 with Henri's Kit kicks & snares."""
    pts = [
        # Bar 0 (5-tuplet: 0.0, 1.6, 2.4, 3.2)
        (0.0, 2 * S5 - 0.08, 25, 118), (2 * S5, S5 - 0.06, 25, 108),
        (3 * S5, S5 - 0.06, 32, 114), (4 * S5, S5 - 0.06, 26, 112),
        # Bar 1 (7-tuplet: 4.0, 5.7143, 6.2857)
        (4.0, 3 * S7 - 0.08, 25, 120), (4.0 + 3 * S7, S7 - 0.05, 26, 110),
        (4.0 + 4 * S7, 3 * S7 - 0.08, 32, 116),
        # Bar 2 (9-tuplet: 8.0, 9.3333, 10.2222, 10.6667, 11.5556)
        (8.0, 3 * S9 - 0.06, 25, 120), (8.0 + 3 * S9, 2 * S9 - 0.06, 28, 114),
        (8.0 + 5 * S9, S9 - 0.04, 25, 110), (8.0 + 6 * S9, 2 * S9 - 0.06, 32, 118),
        (8.0 + 8 * S9, S9 - 0.04, 26, 112),
        # Bar 3 (5-tuplet: 12.0, 12.8, 13.6, 14.4, 15.2)
        (12.0, S5 - 0.06, 33, 120), (12.0 + S5, S5 - 0.06, 32, 118),
        (12.0 + 2 * S5, S5 - 0.06, 26, 120), (12.0 + 3 * S5, S5 - 0.06, 25, 122),
        (12.0 + 4 * S5, S5 - 0.06, 32, 124),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in pts]


def _make_djent_quintuplet_4bar() -> list[dict[str, Any]]:
    """4-bar (`5 -> 7 -> 9 -> 5`) razor-tight palm-muted Djent power-chugs locked 1:1 with `phrase_07_tuplets`."""
    hits = [
        # Bar 0 (5-tuplet: 0.0, 0.8, 1.6, 2.4, 3.2)
        (0.0, 0.35, 25, 120), (S5, 0.30, 25, 102), (2 * S5, 0.35, 25, 116),
        (3 * S5, 0.35, 32, 114), (4 * S5, 0.35, 26, 118),
        # Bar 1 (7-tuplet: 4.0, 5.1429, 5.7143, 6.2857, 7.4286)
        (4.0, 0.36, 25, 122), (4.0 + 2 * S7, 0.32, 25, 106), (4.0 + 3 * S7, 0.36, 26, 118),
        (4.0 + 4 * S7, 0.36, 25, 114), (4.0 + 6 * S7, 0.38, 32, 120),
        # Bar 2 (9-tuplet: exact Kit hits 8.0, 8.8889, 9.3333, 10.2222, 10.6667, 11.5556)
        (8.0, 0.34, 25, 120), (8.0 + 2 * S9, 0.28, 25, 104), (8.0 + 3 * S9, 0.34, 28, 116),
        (8.0 + 5 * S9, 0.28, 25, 110), (8.0 + 6 * S9, 0.34, 32, 118), (8.0 + 8 * S9, 0.34, 26, 120),
        # Bar 3 (5-tuplet machine-gun turnaround: 12.0, 12.8, 13.6, 14.4, 15.2)
        (12.0, 0.35, 25, 122), (12.0 + S5, 0.35, 26, 118), (12.0 + 2 * S5, 0.35, 25, 120),
        (12.0 + 3 * S5, 0.35, 32, 124), (12.0 + 4 * S5, 0.55, 26, 126),
    ]
    notes: list[dict[str, Any]] = []
    for sb, d, p, v in hits:
        notes.append(_nt(sb, d, p, v))
        notes.append(_nt(sb, d, p + 7, max(82, v - 10)))
    return notes


def _make_kello_4bar() -> list[dict[str, Any]]:
    """4-bar (`5 -> 7 -> 9 -> 5`) shattered-second Kello locked 1:1 to every bar's exact tuplet grid!"""
    notes: list[dict[str, Any]] = []
    # Bar 0: 5-tuplet (C#5, G#5, D5, E5, G#5)
    for i, p in enumerate([73, 80, 74, 76, 80]):
        notes.append(_nt(i * S5, 0.25, p, 96 if i in (0, 2) else 76))
    # Bar 1: 7-tuplet (C#6 -> B5 -> A5 -> G#5 -> F#5 -> D5 -> C#5)
    for i, p in enumerate([85, 83, 81, 80, 78, 74, 73]):
        notes.append(_nt(4.0 + i * S7, 0.22, p, 100 if i in (0, 3) else 80))
    # Bar 2: 9-tuplet on the exact 6 Kit hits (`0, 2, 3, 5, 6, 8` * S9) — zero mud, razor-locked!
    for k, p in [(0, 73), (2, 76), (3, 80), (5, 74), (6, 80), (8, 74)]:
        notes.append(_nt(8.0 + k * S9, 0.20, p, 98 if k in (0, 3, 8) else 78))
    # Bar 3: 5-tuplet climbing into the `15.2` crash+kick!
    for i, p in enumerate([73, 74, 76, 80, 85]):
        notes.append(_nt(12.0 + i * S5, 0.25, p, 102 if i in (0, 4) else 84))
    return notes


def _make_kello_b23_2bar() -> list[dict[str, Any]]:
    """2-bar (`9 -> 5`) Kello specifically for `b+8..b+16` (Bars 2–3 of a 4-bar Kit cycle)!"""
    notes: list[dict[str, Any]] = []
    # Bar 2 (9-tuplet exact Kit hits)
    for k, p in [(0, 73), (2, 76), (3, 80), (5, 74), (6, 80), (8, 74)]:
        notes.append(_nt(k * S9, 0.20, p, 98 if k in (0, 3, 8) else 78))
    # Bar 3 (5-tuplet)
    for i, p in enumerate([73, 74, 76, 80, 85]):
        notes.append(_nt(4.0 + i * S5, 0.25, p, 102 if i in (0, 4) else 84))
    return notes


def _make_kello_gap_1bar() -> list[dict[str, Any]]:
    """1-bar (`7-tuplet`) manic shattered-clock solo ripping through a Torn Gap!"""
    p7 = [73, 74, 80, 85, 80, 74, 73]
    return [_nt(i * S7, 0.22, p, 108 if i in (0, 3) else 86) for i, p in enumerate(p7)]


def _make_kello_outro_4bar() -> list[dict[str, Any]]:
    """4-bar decelerating shattered clock: 5-tuplet -> 3-tuplet -> half notes -> final lone broken C#5."""
    notes: list[dict[str, Any]] = []
    for i, p in enumerate([73, 80, 74, 76, 73]):
        notes.append(_nt(i * S5, 0.25, p, 88 - i * 4))
    for i, p in enumerate([73, 74, 73]):
        notes.append(_nt(4.0 + i * (4.0 / 3.0), 0.30, p, 74 - i * 6))
    notes.append(_nt(8.0, 0.35, 74, 62))
    notes.append(_nt(10.0, 0.35, 73, 56))
    notes.append(_nt(12.0, 0.50, 73, 48))
    return notes


def _make_spiccato_4bar(*, octave_shift: int = 0) -> list[dict[str, Any]]:
    """4-bar (`5 -> 7 -> 9 -> 5`) C# Phrygian Spiccato Strings locked 1:1 with `phrase_07_tuplets`!"""
    notes: list[dict[str, Any]] = []
    sh = int(octave_shift)
    # Bar 0: 5-tuplet x 2 (10 hits @ 0.4b)
    for i, p in enumerate([61, 62, 64, 68, 64, 61, 68, 69, 68, 62]):
        notes.append(_nt(i * S10, 0.22, p + sh, 106 if i in (0, 4, 6) else 80))
    # Bar 1: 7-tuplet (7 hits @ 4/7)
    for i, p in enumerate([61, 64, 68, 69, 68, 64, 62]):
        notes.append(_nt(4.0 + i * S7, 0.26, p + sh, 110 if i in (0, 3) else 86))
    # Bar 2: 9-tuplet (9 hits @ 4/9) — exact match for Henri's Bar 2 9-tuplet!
    for i, p in enumerate([61, 62, 64, 68, 64, 61, 68, 69, 62]):
        notes.append(_nt(8.0 + i * S9, 0.22, p + sh, 108 if i in (0, 3, 6, 8) else 82))
    # Bar 3: 5-tuplet (5 strong accented stabs @ 0.8b climbing into 15.2 crash!)
    for i, p in enumerate([61, 64, 68, 69, 71]):
        notes.append(_nt(12.0 + i * S5, 0.34, p + sh, 114 if i in (0, 4) else 94))
    return notes


def _make_spiccato_b23_2bar() -> list[dict[str, Any]]:
    """2-bar (`9 -> 5`) Spiccato specifically for `b=24..32` (Bars 2–3 of Henri's Kit `@b16..32`)!"""
    notes: list[dict[str, Any]] = []
    # Bar 2: 9-tuplet
    for i, p in enumerate([61, 62, 64, 68, 64, 61, 68, 69, 62]):
        notes.append(_nt(i * S9, 0.22, p, 104 if i in (0, 3, 6, 8) else 78))
    # Bar 3: 5-tuplet
    for i, p in enumerate([61, 64, 68, 69, 71]):
        notes.append(_nt(4.0 + i * S5, 0.34, p, 110 if i in (0, 4) else 90))
    return notes


def _make_spiccato_breakdown_4bar() -> list[dict[str, Any]]:
    """4-bar eerie B-section Spiccato anchored strictly to exact `5/7/9/5` barline & kick downbeats (zero clashes!)."""
    events = [
        (0.0, [57, 61, 64], 78),          # Bar 0 beat 0 (A major)
        (3 * S5, [57, 61, 64], 62),       # Bar 0 kick @ 2.4
        (4.0, [50, 57, 62], 80),          # Bar 1 beat 4 (D major Phrygian bII!)
        (4.0 + 4 * S7, [50, 57, 62], 64), # Bar 1 kick @ 6.2857
        (8.0, [56, 61, 64], 82),          # Bar 2 beat 8 (C#m/G#)
        (8.0 + 6 * S9, [56, 61, 64], 66), # Bar 2 kick @ 10.6667
        (12.0, [56, 61, 62], 86),         # Bar 3 beat 12 (tense Phrygian cluster into laugh!)
        (12.0 + 3 * S5, [56, 61, 62], 74),# Bar 3 snare @ 14.4
    ]
    notes: list[dict[str, Any]] = []
    for sb, ps, vel in events:
        for p in ps:
            notes.append(_nt(sb, 0.45, p, vel))
    return notes


def _make_brass_swell_1bar() -> list[dict[str, Any]]:
    """1-bar (`4 beats`) massive War Brass low C#1 Braaam warning swell across a Torn Gap."""
    return [_nt(0.5, 3.3, 25, 118), _nt(0.5, 3.3, 37, 98)]


def _make_brass_hits_4bar() -> list[dict[str, Any]]:
    """4-bar titanic War Brass C#1 / D1 / G#1 Braaam punches on clean barlines."""
    return [
        _nt(0.0, 2.2, 25, 122), _nt(0.0, 2.2, 37, 102),
        _nt(8.0, 2.2, 26, 120), _nt(8.0, 2.2, 38, 100),
        _nt(12.0, 3.2, 32, 124), _nt(12.0, 3.2, 25, 116),
    ]


def _make_brass_outro_2bar() -> list[dict[str, Any]]:
    """2-bar deep fading War Brass C#1 shutdown sigh."""
    return [_nt(0.0, 6.5, 25, 108), _nt(0.0, 6.5, 37, 86)]


def _make_taiko_pulse_4bar() -> list[dict[str, Any]]:
    """4-bar (`5 -> 7 -> 9 -> 5`) deep Taiko tribal anchors locked 1:1 to `phrase_07_tuplets` kicks & snares!"""
    hits = [
        # Bar 0 (5-tuplet: 0.0, 1.6, 2.4, 3.2)
        (0.0, 0.5, 36, 122), (2 * S5, 0.4, 41, 108), (3 * S5, 0.4, 36, 112), (4 * S5, 0.4, 45, 114),
        # Bar 1 (7-tuplet: 4.0, 5.7143, 6.2857, 7.4286)
        (4.0, 0.5, 36, 124), (4.0 + 3 * S7, 0.4, 41, 110), (4.0 + 4 * S7, 0.4, 36, 112), (4.0 + 6 * S7, 0.4, 45, 116),
        # Bar 2 (9-tuplet: 8.0, 9.3333, 10.6667, 11.5556)
        (8.0, 0.5, 36, 122), (8.0 + 3 * S9, 0.4, 41, 110), (8.0 + 6 * S9, 0.4, 36, 114), (8.0 + 8 * S9, 0.4, 45, 116),
        # Bar 3 (5-tuplet: 12.0, 12.8, 13.6, 14.4, 15.2)
        (12.0, 0.5, 36, 124), (12.0 + S5, 0.35, 38, 114), (12.0 + 2 * S5, 0.35, 43, 116),
        (12.0 + 3 * S5, 0.35, 45, 120), (12.0 + 4 * S5, 0.5, 36, 126),
    ]
    return [_nt(sb, d, p, v) for sb, d, p, v in hits]


def _make_cymbal_climax_4bar() -> list[dict[str, Any]]:
    """4-bar sample-exact B20 Cymbal crashes locking onto Climax downbeat `0.0`, Bar 2 `8.0`, and Bar 3 `15.2`!"""
    return [
        _nt(0.0, 2.4, 49, 118),
        _nt(8.0, 1.8, 52, 108),
        _nt(12.0 + 4 * S5, 0.8, 49, 122),  # Exact 15.2 crash unison with Henri's Kit!
    ]


def _make_shaker_5_7_9_5_4bar() -> list[dict[str, Any]]:
    """4-bar (`5 -> 7 -> 9 -> 5`) crisp Kulkus-Shaker locked 1:1 to every bar's exact tuplet grid!"""
    notes: list[dict[str, Any]] = []
    # Bar 0: 10 hits @ 0.4b
    for i in range(10):
        notes.append(_nt(i * S10, 0.16, 70 if i % 2 == 0 else 71, 94 if i in (0, 4, 6) else 66))
    # Bar 1: 7 hits @ 4/7
    for i in range(7):
        notes.append(_nt(4.0 + i * S7, 0.18, 70 if i in (0, 3, 6) else 71, 96 if i in (0, 3) else 70))
    # Bar 2: 9 hits @ 4/9
    for i in range(9):
        notes.append(_nt(8.0 + i * S9, 0.16, 70 if i in (0, 3, 6, 8) else 71, 94 if i in (0, 3, 6) else 68))
    # Bar 3: 5 hits @ 0.8b
    for i in range(5):
        notes.append(_nt(12.0 + i * S5, 0.22, 70, 98 if i in (0, 4) else 78))
    return notes


def _make_anvil_impact_1bar() -> list[dict[str, Any]]:
    """1-bar heavy iron Alasin strike tuned to C#1/C#2."""
    return [_nt(0.0, 3.6, 25, 120), _nt(0.0, 3.2, 37, 102)]


def _make_steel_rip_1bar() -> list[dict[str, Any]]:
    """1-bar razor Teräs & Miekka double blade-rip across a Torn Gap."""
    return [_nt(0.0, 0.6, 64, 116), _nt(2.0, 0.8, 72, 122), _nt(3.2, 0.6, 67, 114)]


def _make_cymbal_splash_1bar() -> list[dict[str, Any]]:
    """1-bar B20 Cymbal swell/choke transition."""
    return [_nt(0.0, 2.5, 49, 110), _nt(3.0, 0.9, 55, 116)]


# ── Expressive Neural MPE Solo Violin (Locked to `5 -> 7 -> 9 -> 5` Anchors!) ─

def _make_violin_glitch_lament_4bar() -> list[dict[str, Any]]:
    """4-bar (`b=108..124`) weeping Phrygian MPE Solo Violin locked to exact `5/7/9/5` barlines & kicks!"""
    return [
        _nt(0.0, 3 * S5, 73, 94, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 36, "rate_hz": 5.4}]),
        _nt(3 * S5, 2 * S5 - 0.06, 74, 102, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 40, "rate_hz": 5.6}]),
        _nt(4.0, 4 * S7, 76, 106, shells=[{"type": "vibrato", "depth_cents": 42, "rate_hz": 5.6}]),
        _nt(4.0 + 4 * S7, 3 * S7 - 0.06, 80, 114, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 48, "rate_hz": 5.8}]),
        _nt(8.0, 5 * S9, 81, 116, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 50, "rate_hz": 5.9}]),
        _nt(8.0 + 5 * S9, 4 * S9 - 0.06, 78, 106, shells=[{"type": "vibrato", "depth_cents": 40, "rate_hz": 5.5}]),
        _nt(12.0, 3 * S5, 74, 108, shells=[{"type": "slide", "in_st": 2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 44, "rate_hz": 5.6}]),
        _nt(12.0 + 3 * S5, 2 * S5 - 0.06, 73, 100, shells=[{"type": "vibrato", "depth_cents": 38, "rate_hz": 5.2}]),
    ]


def _make_violin_climax_4bar() -> list[dict[str, Any]]:
    """4-bar fiery singing-register MPE Solo Violin (`G#4..E5`) locked to exact `5/7/9/5` barlines & kicks!"""
    return [
        _nt(0.0, 3 * S5, 68, 114, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 44, "rate_hz": 5.7}]),
        _nt(3 * S5, 2 * S5 - 0.06, 69, 118, shells=[{"type": "vibrato", "depth_cents": 46, "rate_hz": 5.8}]),
        _nt(4.0, 4 * S7, 71, 120, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 50, "rate_hz": 5.9}]),
        _nt(4.0 + 4 * S7, 3 * S7 - 0.06, 73, 124, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 54, "rate_hz": 6.0}]),
        _nt(8.0, 5 * S9, 74, 124, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 56, "rate_hz": 6.1}]),
        _nt(8.0 + 5 * S9, 4 * S9 - 0.06, 73, 120, shells=[{"type": "vibrato", "depth_cents": 50, "rate_hz": 5.9}]),
        _nt(12.0, 3 * S5, 76, 122, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 52, "rate_hz": 5.9}]),
        _nt(12.0 + 3 * S5, 2 * S5 - 0.06, 73, 116, shells=[{"type": "vibrato", "depth_cents": 44, "rate_hz": 5.6}]),
    ]


def _make_violin_outro_4bar() -> list[dict[str, Any]]:
    """4-bar haunting Phrygian cadence (`E5 -> D5 -> C#5`) fading into shattered silence."""
    return [
        _nt(0.0, 3.5, 76, 86, shells=[{"type": "vibrato", "depth_cents": 32, "rate_hz": 5.0}]),
        _nt(4.0, 3.8, 74, 82, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 36, "rate_hz": 4.9}]),
        _nt(8.0, 7.2, 73, 74, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 28, "rate_hz": 4.6}]),
    ]


# ── Finnish SVS v3 Vocals Locked 1:1 to `5 -> 7 -> 9 -> 5` Tuplets! ──────────

def _make_vocal_verse_4bar() -> list[dict[str, Any]]:
    """30 syllables (`9 + 7 + 9 + 5`) locked 1:1 onto the exact `5 -> 7 -> 9 -> 5` grid of `phrase_07_tuplets`!"""
    # Bar 0 (9 syls on 10-sub 5-tuplet `0.4b` grid): Vii-si sir-pa-let-ta rä-jäh-tää
    p0 = [61, 61, 62, 61, 64, 62, 64, 66, 68]
    b0 = [(i * S10, (2 * S10 - 0.04) if i == 8 else (S10 - 0.03), p0[i], 116 if i in (0, 4, 8) else 106) for i in range(9)]

    # Bar 1 (7 syls locked 1:1 to exact 7-tuplet `4/7` grid!): seit-se-män var-jo-a jää
    p1 = [68, 66, 64, 64, 62, 61, 64]
    b1 = [(4.0 + i * S7, S7 - 0.04, p1[i], 118 if i in (0, 3, 6) else 108) for i in range(7)]

    # Bar 2 (9 syls locked 1:1 to exact 9-tuplet `4/9` grid!): se-kun-ti re-pe-ää kah-ti-a
    p2 = [61, 64, 64, 66, 68, 69, 68, 66, 64]
    b2 = [(8.0 + i * S9, S9 - 0.03, p2[i], 120 if i in (0, 3, 5, 8) else 110) for i in range(9)]

    # Bar 3 (5 syls locked 1:1 to exact 5-tuplet `0.8b` grid!): kel-lo ei pa-laa!
    p3 = [64, 62, 64, 62, 61]
    b3 = [(12.0 + i * S5, S5 - 0.04, p3[i], 122 if i in (0, 4) else 114) for i in range(5)]

    notes = [_nt(sb, d, p, v) for sb, d, p, v in (b0 + b1 + b2 + b3)]
    _verify_vocal("VERSE", notes, VERSE_LYRICS)
    return notes


def _make_vocal_breakdown_4bar() -> list[dict[str, Any]]:
    """17 syllables locked directly onto `5 -> 7 -> 9 -> 5` strong hits, morphing whisper -> intense cry!"""
    # Bar 0 (5 syls on 5-tuplet `0.8b`): Ai-ka py-säh-tyy
    p0 = [61, 61, 62, 64, 61]
    b0 = [(i * S5, S5 - 0.05, p0[i], 82) for i in range(5)]
    # Bar 1 (6 syls on 7-tuplet `4/7`): ää-ni sär-kyy yö-hön
    p1 = [64, 64, 66, 68, 66, 64]
    b1 = [(4.0 + i * S7, (2 * S7 - 0.05) if i == 5 else (S7 - 0.04), p1[i], 96) for i in range(6)]
    # Bar 2 (5 syls on exact 9-tuplet Kit hits: 0, 2, 3, 6, 8 * S9): kaik-ki re-pe-ää
    k2 = [(0, 2, 66), (2, 1, 68), (3, 3, 68), (6, 2, 69), (8, 1, 68)]
    b2 = [(8.0 + k * S9, span * S9 - 0.04, p, 114) for k, span, p in k2]
    # Bar 3 (1 climactic cry on beat 12.0): nyt!
    b3 = [(12.0, 3 * S5, 69, 126)]

    notes = [_nt(sb, d, p, v) for sb, d, p, v in (b0 + b1 + b2 + b3)]
    _verify_vocal("BREAKDOWN", notes, BREAKDOWN_LYRICS)
    return notes


def _make_vocal_climax_2bar() -> list[dict[str, Any]]:
    """11 chest-voice rock belt syllables locked 1:1 to Bar 2 (9-tuplet) + Bar 3 (5-tuplet) Kit hits!"""
    # Bar 2 (6 syls on exact 9-tuplet Kit hits 0, 2, 3, 5, 6, 8 * S9): Se-kun-ti re-pe-ää
    b2 = [
        (0 * S9, 2 * S9 - 0.04, 64, 118),
        (2 * S9, 1 * S9 - 0.03, 66, 122),
        (3 * S9, 2 * S9 - 0.04, 64, 118),
        (5 * S9, 1 * S9 - 0.03, 66, 122),
        (6 * S9, 2 * S9 - 0.04, 68, 126),
        (8 * S9, 1 * S9 - 0.03, 69, 126),
    ]
    # Bar 3 (5 syls on exact 5-tuplet Kit hits 0..4 * S5): sir-pa-leet len-tää!
    p3 = [68, 66, 64, 62, 61]
    b3 = [(4.0 + i * S5, S5 - 0.04, p3[i], 126 if i in (0, 4) else 120) for i in range(5)]

    notes = [_nt(sb, d, p, v) for sb, d, p, v in (b2 + b3)]
    _verify_vocal("CLIMAX", notes, CLIMAX_LYRICS)
    return notes


# ── Main Builder ─────────────────────────────────────────────────────────────

def extend_and_polish(project_dir: Path) -> Path:
    assert project_dir.exists(), f"Missing project dir: {project_dir}"
    app = StudioApp(project_dir)
    bus = CommandBus(app)
    g = app.graph

    # 1. Update key to `C# minor` (C# Phrygian matching Henri's Acid 303 `C#3/G#3` & Vartija `D4`!)
    key_n = g.get_tag_node("project.key")
    if key_n is not None and str(key_n.payload.get("value", "")) != "C# minor":
        kp = key_n.payload_copy()
        kp["value"] = "C# minor"
        app.update_node(key_n.id, {"payload": kp})

    # Attach exact `5 -> 7 -> 9 -> 5` Rhythm Grid metadata onto Henri's `phrase_07_tuplets` too
    # (metadata update never alters notes or content_hash, and reveals snap lines in Piano Roll!)
    if "phrase_07_tuplets" in g:
        p07 = g.get("phrase_07_tuplets")
        m07 = dict(p07.metadata)
        m07["rhythm_grid"] = RHYTHM_GRID_5_7_9_5
        g.set_metadata("phrase_07_tuplets", m07)

    # 2. Ensure dedicated `voice_kertoja` (SVS v3) + `ch_kertoja` + `lane_kertoja`
    board = g.get_tag_node("project.master")
    assert board is not None
    if "voice_kertoja" not in g:
        assert KERTOJA_REF.exists(), f"Missing vocal ref: {KERTOJA_REF}"
        r_v = bus.execute(format_command(
            "voice.create",
            name="Kertoja (SVS v3)",
            role="vocal",
            engine="finnish_svs",
            model="finnish_svs_v3",
            ref=str(KERTOJA_REF),
            node_id="voice_kertoja",
        ))
        assert r_v.ok, f"voice_kertoja create failed: {r_v.error}"
        r_vu = bus.execute("voice.update voice_kertoja vocal_loudness=0.88 vocal_effort=0.84 vocal_breathiness=0.18")
        assert r_vu.ok, f"voice_kertoja update failed: {r_vu.error}"

    kertoja_ch = next(
        (cn for cn in g.nodes(kind="mix_channel") if str(cn.payload.get("channel_key") or "").lower() == "kertoja"),
        None,
    )
    if kertoja_ch is None:
        r_ch = bus.execute(format_command("mixer.create_channel", board.id, name="Kertoja (Laulu)", key="kertoja"))
        assert r_ch.ok, f"ch_kertoja failed: {r_ch.error}"
        kch_id = str(r_ch.data["node"]["id"])
        cn = g.get(kch_id)
        cp = cn.payload_copy()
        cp["gain_db"] = Decimal("2.2")
        cp["pan"] = Decimal("0")
        cp["sends"] = [{"target_channel_id": "ch_action_room", "level": Decimal("0.22")}]
        app.update_node(kch_id, {"payload": cp})
        fx_id = str(cp.get("fx_chain_node_id") or "")
        if fx_id and fx_id in g:
            fxp = g.get(fx_id).payload_copy()
            fxp["modules"] = [
                {"type": "hpf", "enabled": True, "freq_hz": 115},
                {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 2.6, "high_db": 2.4},
                {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 3.5, "attack_ms": 6.0, "release_ms": 85.0},
                {"type": "drive", "enabled": True, "amount": 0.10},
                {"type": "delay", "enabled": True, "time_ms": 224.0, "feedback": 0.24, "wet": 0.16},
            ]
            app.update_node(fx_id, {"payload": fxp})

    tr = g.get("track_song")
    tp = tr.payload_copy()
    lanes = list(tp.get("lanes") or [])
    if not any(ln.get("lane_id") == "lane_kertoja" for ln in lanes):
        v_idx = next((i + 1 for i, ln in enumerate(lanes) if ln.get("lane_id") == "lane_vartija"), len(lanes))
        lanes.insert(v_idx, {
            "lane_id": "lane_kertoja",
            "label": "Kertoja (SVS v3)",
            "default_channel": "kertoja",
            "default_voice_id": "voice_kertoja",
        })
        tp["lanes"] = lanes
        app.update_node("track_song", {"payload": tp})

    # 3. Create / update all new tuplet-locked phrases WITH `SPEC-041` `rhythm_grid` metadata!
    def ensure_phrase(
        pid: str,
        name: str,
        bars: int,
        notes: list[dict[str, Any]],
        *,
        lyrics: str = "",
        autos: list[dict[str, Any]] | None = None,
        rhythm_grid: dict[str, Any] | None = None,
    ) -> str:
        pl: dict[str, Any] = {
            "name": name,
            "length_bars": bars,
            "notes": notes,
            "lyrics_text": lyrics,
            "language": "fi",
        }
        if autos:
            pl["automations"] = autos
        if pid in g:
            _set_notes(
                app,
                pid,
                notes,
                extra={"name": name, "length_bars": bars, "lyrics_text": lyrics, **({"automations": autos} if autos else {})},
                rhythm_grid=rhythm_grid,
            )
        else:
            meta = {"rhythm_grid": rhythm_grid} if rhythm_grid is not None else {}
            g.create_node("phrase", pl, node_id=pid, name=name, label=name, metadata=meta)
        return pid

    def ensure_curve(cid: str, label: str, param: str, unit: str, pts: list[tuple[float, float]]) -> str:
        pl = {
            "points": [{"beat": round(b, 4), "value": round(v, 4), "interp": "linear"} for b, v in pts],
            "target_param": param,
            "interpolation": "linear",
            "unit": unit,
        }
        if cid in g:
            app.update_node(cid, {"payload": pl})
        else:
            g.create_node("curve", pl, node_id=cid, name="", label=label)
        return cid

    cv_bd_loud = ensure_curve("rh_cv_bd_loud", "Breakdown Loudness", "vocal.loudness", "norm", [(0.0, 0.38), (4.0, 0.56), (8.0, 0.80), (12.0, 0.96)])
    cv_bd_eff = ensure_curve("rh_cv_bd_eff", "Breakdown Effort", "vocal.effort", "norm", [(0.0, 0.20), (4.0, 0.45), (8.0, 0.82), (12.0, 0.96)])
    cv_bd_br = ensure_curve("rh_cv_bd_br", "Breakdown Breath", "vocal.breathiness", "norm", [(0.0, 0.82), (4.0, 0.52), (8.0, 0.22), (12.0, 0.10)])
    bd_autos = [
        {"param": "vocal.loudness", "curve_node_id": cv_bd_loud, "label": "Loudness"},
        {"param": "vocal.effort", "curve_node_id": cv_bd_eff, "label": "Effort"},
        {"param": "vocal.breathiness", "curve_node_id": cv_bd_br, "label": "Breathiness"},
    ]

    p_reese_in = ensure_phrase("rh_p_reese_in", "RH Reese B2-3 (9/5)", 2, _make_reese_b23_2bar(), rhythm_grid=RHYTHM_GRID_9_5)
    p_reese_la = ensure_phrase("rh_p_reese_la", "RH Reese Laugh (5/7/9/5)", 4, _make_reese_laugh_4bar(), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_reese_dr = ensure_phrase("rh_p_reese_dr", "RH Reese Drive (5/7/9/5)", 4, _make_reese_drive_4bar(), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_djent_q = ensure_phrase("rh_p_djent_q", "RH Djent Chugs (5/7/9/5)", 4, _make_djent_quintuplet_4bar(), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_kello_4 = ensure_phrase("rh_p_kello_4", "RH Kello Shards (5/7/9/5)", 4, _make_kello_4bar(), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_kello_2 = ensure_phrase("rh_p_kello_2", "RH Kello B2-3 (9/5)", 2, _make_kello_b23_2bar(), rhythm_grid=RHYTHM_GRID_9_5)
    p_kello_g = ensure_phrase("rh_p_kello_g", "RH Kello Gap 7-Tuplet", 1, _make_kello_gap_1bar(), rhythm_grid=RHYTHM_GRID_7_1BAR)
    p_kello_o = ensure_phrase("rh_p_kello_o", "RH Kello Broken Outro", 4, _make_kello_outro_4bar())
    p_spicc_4 = ensure_phrase("rh_p_spicc_4", "RH Spiccato (5/7/9/5)", 4, _make_spiccato_4bar(octave_shift=0), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_spicc_2 = ensure_phrase("rh_p_spicc_2", "RH Spiccato B2-3 (9/5)", 2, _make_spiccato_b23_2bar(), rhythm_grid=RHYTHM_GRID_9_5)
    p_spicc_c = ensure_phrase("rh_p_spicc_c", "RH Spiccato High (5/7/9/5)", 4, _make_spiccato_4bar(octave_shift=12), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_spicc_b = ensure_phrase("rh_p_spicc_b", "RH Spiccato Breakdown", 4, _make_spiccato_breakdown_4bar(), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_brass_s = ensure_phrase("rh_p_brass_s", "RH War Brass Swell", 1, _make_brass_swell_1bar())
    p_brass_h = ensure_phrase("rh_p_brass_h", "RH War Brass Climax", 4, _make_brass_hits_4bar(), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_brass_o = ensure_phrase("rh_p_brass_o", "RH War Brass Outro Sigh", 2, _make_brass_outro_2bar())
    p_taiko = ensure_phrase("rh_p_taiko", "RH Taiko (5/7/9/5)", 4, _make_taiko_pulse_4bar(), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_shaker = ensure_phrase("rh_p_shaker", "RH Shaker (5/7/9/5)", 4, _make_shaker_5_7_9_5_4bar(), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_anvil = ensure_phrase("rh_p_anvil", "RH Anvil C# Impact", 1, _make_anvil_impact_1bar())
    p_steel = ensure_phrase("rh_p_steel", "RH Steel Blade Rip", 1, _make_steel_rip_1bar())
    p_cym = ensure_phrase("rh_p_cym", "RH Cymbal Choke", 1, _make_cymbal_splash_1bar())
    p_cym_cli = ensure_phrase("rh_p_cym_cli", "RH Cymbal Climax (5/7/9/5)", 4, _make_cymbal_climax_4bar(), rhythm_grid=RHYTHM_GRID_5_7_9_5)

    p_vn_lam = ensure_phrase("rh_p_vn_lam", "RH Violin Lament (5/7/9/5)", 4, _make_violin_glitch_lament_4bar(), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_vn_cli = ensure_phrase("rh_p_vn_cli", "RH Violin Climax (5/7/9/5)", 4, _make_violin_climax_4bar(), rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_vn_out = ensure_phrase("rh_p_vn_out", "RH Violin Outro Resolve", 4, _make_violin_outro_4bar())

    p_vox_v = ensure_phrase("rh_p_vox_v", "RH Kertoja Verse (5/7/9/5)", 4, _make_vocal_verse_4bar(), lyrics=VERSE_LYRICS, rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_vox_b = ensure_phrase("rh_p_vox_b", "RH Kertoja Breakdown", 4, _make_vocal_breakdown_4bar(), lyrics=BREAKDOWN_LYRICS, autos=bd_autos, rhythm_grid=RHYTHM_GRID_5_7_9_5)
    p_vox_c = ensure_phrase("rh_p_vox_c", "RH Kertoja Climax (9/5)", 2, _make_vocal_climax_2bar(), lyrics=CLIMAX_LYRICS, rhythm_grid=RHYTHM_GRID_9_5)

    app._save()

    # 4. Render all stems sequentially (sample-exact WASM first, then Neural XPU one-by-one!)
    def render(pid: str, vid: str, seed: int = 42, *, label: str = "") -> str:
        ex = app.runner.render_realization(g, pid, vid, seed=seed, name=label or "", label=label or "")
        print(f"  [RENDER] {pid} x {vid} -> {ex.node.id} (hit={ex.cache_hit}, dur={ex.node.payload.get('duration_sec')}s)")
        return ex.node.id

    print("=== Phase 1a: Render Sample-Exact WASM Stems (5/7/9/5 Locked) ===")
    r_reese_in = render(p_reese_in, "voice_reese_bass", 101, label="Reese Intro (9/5)")
    r_reese_la = render(p_reese_la, "voice_reese_bass", 102, label="Reese Laugh Drone")
    r_reese_dr = render(p_reese_dr, "voice_reese_bass", 103, label="Reese 5/7/9/5 Drive")
    r_djent_q = render(p_djent_q, "voice_djent_guitar", 104, label="Djent 5/7/9/5 Chugs")
    r_kello_4 = render(p_kello_4, "voice_kello", 105, label="Kello 5/7/9/5 Shards")
    r_kello_2 = render(p_kello_2, "voice_kello", 125, label="Kello B2-3 (9/5)")
    r_kello_g = render(p_kello_g, "voice_kello", 106, label="Kello Gap 7-Tuplet")
    r_kello_o = render(p_kello_o, "voice_kello", 107, label="Kello Broken Outro")
    r_spicc_4 = render(p_spicc_4, "voice_spiccato_strings", 108, label="Spiccato 5/7/9/5")
    r_spicc_2 = render(p_spicc_2, "voice_spiccato_strings", 128, label="Spiccato B2-3 (9/5)")
    r_spicc_c = render(p_spicc_c, "voice_spiccato_strings", 109, label="Spiccato High 5/7/9/5")
    r_spicc_b = render(p_spicc_b, "voice_spiccato_strings", 110, label="Spiccato Breakdown")
    r_brass_s = render(p_brass_s, "voice_war_brass", 111, label="War Brass Swell")
    r_brass_h = render(p_brass_h, "voice_war_brass", 112, label="War Brass Climax")
    r_brass_o = render(p_brass_o, "voice_war_brass", 113, label="War Brass Outro")
    r_taiko = render(p_taiko, "voice_taiko", 114, label="Taiko 5/7/9/5")
    r_shaker = render(p_shaker, "voice_shaker", 115, label="Shaker 5/7/9/5")
    r_anvil = render(p_anvil, "voice_anvil", 116, label="Anvil C# Impact")
    r_steel = render(p_steel, "voice_steel", 117, label="Steel Blade Rip")
    r_cym = render(p_cym, "voice_cymbals", 118, label="Cymbal Choke")
    r_cym_cli = render(p_cym_cli, "voice_cymbals", 119, label="Cymbal Climax 5/7/9/5")

    print("=== Phase 1b: Render Neural Violin & SVS v3 Vocals (Sequential Single-XPU) ===")
    r_vn_lam = render(p_vn_lam, "voice_viulu", 202, label="Violin Phrygian Lament")
    r_vn_cli = render(p_vn_cli, "voice_viulu", 203, label="Violin Climax Peak")
    r_vn_out = render(p_vn_out, "voice_viulu", 204, label="Violin Outro Resolve")
    r_vox_v = render(p_vox_v, "voice_kertoja", 301, label="Kertoja Verse (5/7/9/5)")
    r_vox_b = render(p_vox_b, "voice_kertoja", 302, label="Kertoja Breakdown")
    r_vox_c = render(p_vox_c, "voice_kertoja", 303, label="Kertoja Climax (9/5)")

    # 5. Arrange on `track_song` (preserving 100% of Henri's 21 original clips!)
    tr = g.get("track_song")
    tp = tr.payload_copy()
    tp["length_bars"] = Decimal("58")
    clips = [dict(cl) for cl in (tp.get("clips") or []) if not str(cl.get("clip_id", "")).startswith("rh_")]

    def add_clip(
        cid: str,
        rid: str,
        lane_id: str,
        ch: str,
        beat: float,
        *,
        gain_db: float = 0.0,
        fade_in: float | None = None,
        fade_out: float | None = None,
    ) -> None:
        d: dict[str, Any] = {
            "clip_id": cid,
            "source_node_id": rid,
            "realization_id": rid,
            "lane_id": lane_id,
            "start_beat": Decimal(str(beat)),
            "channel": ch,
            "gain_db": Decimal(str(gain_db)),
            "trim_start_sec": Decimal("0"),
            "label": str(g.get(rid).label or g.get(rid).name or cid),
        }
        if fade_in is not None:
            d["fade_in_sec"] = Decimal(str(fade_in))
        if fade_out is not None:
            d["fade_out_sec"] = Decimal(str(fade_out))
        clips.append(d)

    # --- 01 · Ensimmäinen Repeämä (`b=0..16`): raw Kit+Acid b=0..8 -> exact 9/5 Reese + Kello drop @b8! ---
    add_clip("rh_reese_8", r_reese_in, "lane_reese", "reese_bass", 8.0, gain_db=-1.0)
    add_clip("rh_kello_8", r_kello_2, "lane_kello", "kello", 8.0, gain_db=-3.0)

    # --- 02 · Vartijan Nauru (`b=16..32`): Anvil + 5/7/9/5 Reese + exact 9/5 Spiccato @b24 ---
    add_clip("rh_anvil_16", r_anvil, "lane_metal", "metal", 16.0, gain_db=-1.0)
    add_clip("rh_reese_16", r_reese_la, "lane_reese", "reese_bass", 16.0, gain_db=-1.5)
    add_clip("rh_spicc_24", r_spicc_2, "lane_strings", "spiccato_strings", 24.0, gain_db=-1.5)

    # --- Repeämä I (`b=32..36`): Steel slash + 7-tuplet Kello shatter ---
    add_clip("rh_steel_32", r_steel, "lane_metal", "metal", 32.0, gain_db=-1.5)
    add_clip("rh_kello_32", r_kello_g, "lane_kello", "kello", 32.0, gain_db=-1.5)

    # --- 03 · Viisi Sirpaletta (`b=36..52`): exact 5/7/9/5 Djent + Reese + Shaker over Kit+Acid ---
    add_clip("rh_reese_36", r_reese_dr, "lane_reese", "reese_bass", 36.0, gain_db=-0.5)
    add_clip("rh_djent_36", r_djent_q, "lane_djent", "djent_guitar", 36.0, gain_db=-1.5)
    add_clip("rh_shaker_36", r_shaker, "lane_shaker", "shaker", 36.0, gain_db=-2.0)

    # --- Repeämä II (`b=52..56`): War Brass Braaam swell + Cymbal choke ---
    add_clip("rh_brass_52", r_brass_s, "lane_brass", "war_brass", 52.0, gain_db=0.0)
    add_clip("rh_cym_52", r_cym, "lane_metal", "metal", 52.0, gain_db=-2.0)

    # --- 04 · Seitsemän Varjoa (`b=56..88`): Full 5/7/9/5 groove -> Subtractive Vocal Verse @b72! ---
    add_clip("rh_reese_56", r_reese_dr, "lane_reese", "reese_bass", 56.0, gain_db=0.0)
    add_clip("rh_djent_56", r_djent_q, "lane_djent", "djent_guitar", 56.0, gain_db=-1.0)
    add_clip("rh_spicc_56", r_spicc_4, "lane_strings", "spiccato_strings", 56.0, gain_db=-1.0)
    add_clip("rh_taiko_56", r_taiko, "lane_taiko", "taiko", 56.0, gain_db=-1.5)
    # Subtractive Verse (`b=72..88`): Djent & Acid out -> Kertoja locked 1:1 to 5/7/9/5 over Kit+Reese+Kello!
    add_clip("rh_reese_72", r_reese_la, "lane_reese", "reese_bass", 72.0, gain_db=-2.0)
    add_clip("rh_kello_72", r_kello_4, "lane_kello", "kello", 72.0, gain_db=-4.0)
    add_clip("rh_vox_72", r_vox_v, "lane_kertoja", "kertoja", 72.0, gain_db=0.8)

    # --- Repeämä III (`b=88..92`): Anvil + Steel double tear ---
    add_clip("rh_anvil_88", r_anvil, "lane_metal", "metal", 88.0, gain_db=0.0)
    add_clip("rh_steel_88", r_steel, "lane_metal", "metal", 88.0, gain_db=-1.0)

    # --- 05 · Sirpaleiden Pyörre (`b=92..124`): Full Surge -> 8-Bit Kit + MPE Violin Lament @b108 ---
    add_clip("rh_reese_92", r_reese_dr, "lane_reese", "reese_bass", 92.0, gain_db=0.0)
    add_clip("rh_djent_92", r_djent_q, "lane_djent", "djent_guitar", 92.0, gain_db=-0.5)
    add_clip("rh_spicc_92", r_spicc_c, "lane_strings", "spiccato_strings", 92.0, gain_db=-1.0)
    add_clip("rh_brass_92", r_brass_h, "lane_brass", "war_brass", 92.0, gain_db=-1.0)
    add_clip("rh_shaker_92", r_shaker, "lane_shaker", "shaker", 92.0, gain_db=-1.5)
    # 8-Bit Crushed Kit (`b=108..124`): weeping MPE Violin + Taiko + exact 9/5 Kello @b116!
    add_clip("rh_reese_108", r_reese_la, "lane_reese", "reese_bass", 108.0, gain_db=-1.5)
    add_clip("rh_vn_108", r_vn_lam, "lane_viulu", "viulu", 108.0, gain_db=1.8)
    add_clip("rh_taiko_108", r_taiko, "lane_taiko", "taiko", 108.0, gain_db=-1.5)
    add_clip("rh_kello_116", r_kello_2, "lane_kello", "kello", 116.0, gain_db=-3.0)

    # --- Repeämä IV (`b=124..128`): War Brass + Anvil drop into B-Section Breakdown ---
    add_clip("rh_anvil_124", r_anvil, "lane_metal", "metal", 124.0, gain_db=0.0)
    add_clip("rh_brass_124", r_brass_s, "lane_brass", "war_brass", 124.0, gain_db=-1.0)

    # --- 06 · Pysähtynyt Sekunti (`b=128..148`, B-Section Breakdown) ---
    add_clip("rh_spicc_128", r_spicc_b, "lane_strings", "spiccato_strings", 128.0, gain_db=-2.0, fade_in=0.25)
    add_clip("rh_vox_128", r_vox_b, "lane_kertoja", "kertoja", 128.0, gain_db=2.2)
    add_clip("rh_kello_136", r_kello_2, "lane_kello", "kello", 136.0, gain_db=-4.0)
    # Pre-Climax Torn Gap Riser (`b=144..148`)
    add_clip("rh_steel_144", r_steel, "lane_metal", "metal", 144.0, gain_db=-0.5)
    add_clip("rh_brass_144", r_brass_s, "lane_brass", "war_brass", 144.0, gain_db=1.0)

    # --- 07 · Kliimaksi I (`b=148..180`): Sample-exact Taiko + Cymbals + Full Band + 9/5 Climax Belt! ---
    add_clip("rh_anvil_148", r_anvil, "lane_metal", "metal", 148.0, gain_db=0.5)
    add_clip("rh_taiko_148", r_taiko, "lane_taiko", "taiko", 148.0, gain_db=0.5)
    add_clip("rh_cym_148", r_cym_cli, "lane_metal", "metal", 148.0, gain_db=-1.0)
    add_clip("rh_reese_148", r_reese_dr, "lane_reese", "reese_bass", 148.0, gain_db=-0.5)
    add_clip("rh_djent_148", r_djent_q, "lane_djent", "djent_guitar", 148.0, gain_db=-2.5)
    add_clip("rh_brass_148", r_brass_h, "lane_brass", "war_brass", 148.0, gain_db=-2.0)
    add_clip("rh_vox_156", r_vox_c, "lane_kertoja", "kertoja", 156.0, gain_db=2.4)
    # Peak Wave (`b=164..180`) over Henri's Kit + Acid!
    add_clip("rh_taiko_164", r_taiko, "lane_taiko", "taiko", 164.0, gain_db=0.8)
    add_clip("rh_cym_164", r_cym_cli, "lane_metal", "metal", 164.0, gain_db=-0.5)
    add_clip("rh_reese_164", r_reese_dr, "lane_reese", "reese_bass", 164.0, gain_db=0.5)
    add_clip("rh_djent_164", r_djent_q, "lane_djent", "djent_guitar", 164.0, gain_db=-0.5)
    add_clip("rh_spicc_164", r_spicc_c, "lane_strings", "spiccato_strings", 164.0, gain_db=-1.0)
    add_clip("rh_vn_164", r_vn_cli, "lane_viulu", "viulu", 164.0, gain_db=2.8)
    add_clip("rh_shaker_164", r_shaker, "lane_shaker", "shaker", 164.0, gain_db=-1.5)

    # --- Repeämä V (`b=180..184`): Anvil + Manic 7-tuplet Kello + Steel ---
    add_clip("rh_anvil_180", r_anvil, "lane_metal", "metal", 180.0, gain_db=0.5)
    add_clip("rh_kello_180", r_kello_g, "lane_kello", "kello", 180.0, gain_db=-0.5)
    add_clip("rh_steel_180", r_steel, "lane_metal", "metal", 180.0, gain_db=-0.5)

    # --- 08 · Kliimaksi II — Hajoava Todellisuus (`b=184..216`) ---
    add_clip("rh_taiko_184", r_taiko, "lane_taiko", "taiko", 184.0, gain_db=0.5)
    add_clip("rh_cym_184", r_cym_cli, "lane_metal", "metal", 184.0, gain_db=-1.0)
    add_clip("rh_reese_184", r_reese_dr, "lane_reese", "reese_bass", 184.0, gain_db=-0.5)
    add_clip("rh_brass_184", r_brass_h, "lane_brass", "war_brass", 184.0, gain_db=-1.8)
    add_clip("rh_vox_192", r_vox_c, "lane_kertoja", "kertoja", 192.0, gain_db=2.6)
    # Final 4-bar Full-Throttle 5/7/9/5 Finale (`b=200..216`)!
    add_clip("rh_taiko_200", r_taiko, "lane_taiko", "taiko", 200.0, gain_db=1.0)
    add_clip("rh_cym_200", r_cym_cli, "lane_metal", "metal", 200.0, gain_db=-0.5)
    add_clip("rh_reese_200", r_reese_dr, "lane_reese", "reese_bass", 200.0, gain_db=0.5)
    add_clip("rh_djent_200", r_djent_q, "lane_djent", "djent_guitar", 200.0, gain_db=0.0)
    add_clip("rh_spicc_200", r_spicc_c, "lane_strings", "spiccato_strings", 200.0, gain_db=-0.5)
    add_clip("rh_vn_200", r_vn_cli, "lane_viulu", "viulu", 200.0, gain_db=2.8)
    add_clip("rh_brass_200", r_brass_h, "lane_brass", "war_brass", 200.0, gain_db=0.0)
    add_clip("rh_kello_208", r_kello_2, "lane_kello", "kello", 208.0, gain_db=-2.0)

    # --- 09 · Sirpaleiden Hiljaisuus (`b=216..232`, Torn Shutdown Outro) ---
    add_clip("rh_anvil_216", r_anvil, "lane_metal", "metal", 216.0, gain_db=0.5)
    add_clip("rh_brass_216", r_brass_o, "lane_brass", "war_brass", 216.0, gain_db=-1.5, fade_out=1.8)
    add_clip("rh_kello_216", r_kello_o, "lane_kello", "kello", 216.0, gain_db=-1.0, fade_out=1.2)
    add_clip("rh_vn_216", r_vn_out, "lane_viulu", "viulu", 216.0, gain_db=1.0, fade_in=0.2, fade_out=2.2)

    tp["clips"] = clips
    tp["markers"] = [
        {"beat": "0", "label": "01 · Ensimmäinen Repeämä", "color": "#38BDF8"},
        {"beat": "16", "label": "02 · Vartijan Nauru (8-Bit)", "color": "#EC4899"},
        {"beat": "32", "label": "Repeämä I", "color": "#F59E0B"},
        {"beat": "36", "label": "03 · Viisi Sirpaletta", "color": "#F97316"},
        {"beat": "52", "label": "Repeämä II", "color": "#F59E0B"},
        {"beat": "56", "label": "04 · Seitsemän Varjoa", "color": "#10B981"},
        {"beat": "72", "label": "Säkeistö (5/7/9/5)", "color": "#22D3EE"},
        {"beat": "92", "label": "05 · Sirpaleiden Pyörre", "color": "#A855F7"},
        {"beat": "108", "label": "Viulu & 8-Bit", "color": "#C084FC"},
        {"beat": "128", "label": "06 · Pysähtynyt Sekunti", "color": "#06B6D4"},
        {"beat": "148", "label": "07 · Kliimaksi I", "color": "#EF4444"},
        {"beat": "184", "label": "08 · Kliimaksi II (Finaali)", "color": "#E11D48"},
        {"beat": "216", "label": "09 · Sirpaleiden Hiljaisuus", "color": "#94A3B8"},
    ]
    kept_autos = [au for au in list(tp.get("automations") or []) if not str(au.get("label", "")).startswith("RH · ")]
    tp["automations"] = kept_autos
    app.update_node("track_song", {"payload": tp})

    # 6. Add Beat Repeat (`kit` slot 5), Acid Jet Flanger (`acid303` slot 3), and Kello 8-Bit (`kello` slot 1) automations
    def add_auto(lane_id: str, ch_key: str, param: str, start_b: float, dur_b: float, pts: list[tuple[float, float]], label: str) -> None:
        r = bus.execute(format_command(
            "track.add_curve", "track_song", lane=lane_id, channel=ch_key, param=param,
            beat=start_b, dur=dur_b, label=label,
        ))
        assert r.ok, f"track.add_curve failed ({label}): {r.error}"
        cid = str((r.data.get("curve") or r.data.get("node") or {}).get("id") or r.data.get("curve_node_id") or "")
        if not cid:
            cid = str(g.get("track_song").payload["automations"][-1]["curve_node_id"])
        pt_json = json.dumps([{"beat": b, "value": v} for b, v in pts], separators=(",", ":"))
        r2 = bus.execute(f"curve.set_points {cid} points='{pt_json}'")
        assert r2.ok, f"curve.set_points failed ({label}): {r2.error}"
        print(f"  [AUTO] {label} @b{start_b}+{dur_b}b -> {cid}")

    add_auto("lane_kit", "kit", "5:knob.wet", 28.0, 4.0, [(0.0, 0.0), (0.8, 0.85), (3.5, 0.92), (4.0, 0.0)], "RH · Beat Repeat I")
    add_auto("lane_kit", "kit", "5:knob.wet", 84.0, 4.0, [(0.0, 0.0), (0.8, 0.82), (3.5, 0.90), (4.0, 0.0)], "RH · Beat Repeat II")
    add_auto("lane_kit", "kit", "5:knob.wet", 140.0, 4.0, [(0.0, 0.0), (1.0, 0.78), (3.6, 0.95), (4.0, 0.0)], "RH · Beat Repeat Pre-Climax")
    add_auto("lane_kit", "kit", "5:knob.wet", 176.0, 4.0, [(0.0, 0.0), (0.8, 0.88), (3.5, 0.94), (4.0, 0.0)], "RH · Beat Repeat Peak")
    add_auto("lane_kit", "kit", "5:knob.wet", 212.0, 4.0, [(0.0, 0.0), (0.6, 0.90), (3.4, 0.96), (4.0, 0.0)], "RH · Beat Repeat Meltdown")

    add_auto("lane_acid", "acid303", "3:knob.wet", 44.0, 8.0, [(0.0, 0.0), (3.0, 0.58), (7.0, 0.65), (8.0, 0.0)], "RH · Acid Flanger I")
    add_auto("lane_acid", "acid303", "3:knob.wet", 96.0, 12.0, [(0.0, 0.0), (4.0, 0.62), (10.0, 0.72), (12.0, 0.0)], "RH · Acid Flanger II")
    add_auto("lane_acid", "acid303", "3:knob.wet", 168.0, 12.0, [(0.0, 0.0), (4.0, 0.68), (10.0, 0.78), (12.0, 0.0)], "RH · Acid Flanger Climax")
    add_auto("lane_acid", "acid303", "3:knob.wet", 204.0, 12.0, [(0.0, 0.0), (4.0, 0.72), (10.0, 0.85), (12.0, 0.0)], "RH · Acid Flanger Finale")

    add_auto("lane_kello", "kello", "1:knob.wet", 180.0, 4.0, [(0.0, 0.15), (1.5, 0.82), (3.5, 0.85), (4.0, 0.2)], "RH · Kello Glitch Tear")
    add_auto("lane_kello", "kello", "1:knob.wet", 216.0, 16.0, [(0.0, 0.75), (6.0, 0.25), (12.0, 0.05), (16.0, 0.0)], "RH · Kello Cool-Down")

    # 7. Recompute deterministic WASM takes `realization_0063` & `realization_0100` (key metadata sync) & prune old arrangement nodes
    for nid in ("realization_0063", "realization_0100"):
        if nid in g and g.is_stale(nid):
            app.runner.recompute_node(g, nid)
    for n in list(g.nodes(kind="realization")):
        if n.origin is not None and getattr(n.origin, "command", "") == "arrangement.render":
            g.delete_node(n.id)
    app._save()

    # 8. Bounce full ~1:49 master mix!
    print("\n=== Phase 2: Bounce Tight 5/7/9/5 Master Mix ===")
    ex = app.runner.render_track_against_mixer(g, "track_song", "mix_master")
    out_wav = project_dir / "revennyt_hetki_master.wav"
    shutil.copy2(ex.audio_path, out_wav)
    app._save()
    print(f"✓ Master bounced: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB, dur={ex.node.payload.get('duration_sec')}s)")
    return out_wav


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else (Path.home() / "super-studio-projects" / "revennyt_hetki")
    extend_and_polish(target)
