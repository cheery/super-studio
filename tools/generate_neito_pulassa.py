#!/usr/bin/env python3
"""Generate *"Neito Pulassa"* — a 6:00 gothic silent-film melodrama extended from `test2`!

Built directly on Henri's original `test2` themes (`240 BPM`, `B-G-D#-F` violin ostinato,
`C-E-G#` eerie piano chimes, `D-G#-G#` tritone chase theme, `C#-E-D#-G` dark bass,
Gestate WASM gothic drums, octave-dive Note Shell slides, designed theatrical damsel SVS
voice crying `"appua!"`, and the iconic `"Kiitos, eiku apua!"` + Ba-Dum-Tss comedic outro).

Extended to a cohesive 6-minute (`360 bars` = `1440 beats` @ `240 BPM`) 6-act silent-film
narrative with three tightly integrated musical twists that grow directly from the original
motifs so the core theme stays front and center throughout:
  - Act I   (0:00–0:24): Exact `test2` Opening & Main Theme
  - Act II  (0:24–1:12): Villain's Shadow (Cello layer, vocal call, +1 st tension lift, ostinato mashup)
  - Act III (1:12–2:00): Twist 1 — False Rescue (E-major fanfare -> chromatic trap -> explosive theme return)
  - Act IV  (2:00–2:56): Twist 2 — Haunted Cellar & Music-Box (spacious half-time breath -> crescendo drop)
  - Act V   (2:56–4:16): Twist 3 — Tied to the Tracks (locomotive chase, Phantom Organ duel, +2 st surge)
  - Act VI  (4:16–6:01): Grand Reprise, `test2` drum-break callback & exact comedic `"Kiitos, eiku apua!"` outro

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/generate_neito_pulassa.py /home/henri/super-studio-projects/test2 --bounce
  python3 tools/generate_neito_pulassa.py /tmp/neito-pulassa-guide --guide-only --bounce
"""
from __future__ import annotations

import argparse
import shutil
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import ProvenanceGraph
from engine.finnish import align_lyrics_to_notes
from engine.protocol import AudioEngine, GuideSynthEngine
from engine.runner import StudioRunner
from engine.stem_engine import StemSynthEngine
from engine.store import AudioBlobStore
from engine.svs_engine import FinnishSVSEngine
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("240")  # 1 beat = 0.25s, 1 bar (4/4) = 1.000s -> 360 bars = 6:00!
KEY = "C# minor"
VOICES_DIR = REPO_ROOT / "models" / "voices"

# Theatrical operetta damsel voice: 68% crystal-clear Finnish soprano (`fi_soprano_clear.flac`)
# morphed with 32% classical operatic soprano (`human_soprano_de.wav`) + bright theatrical formant lift.
# Preserves 100% real human consonant articulation while giving dramatic silent-film operetta flair!
DAMSEL_VOICE_DESIGN: dict[str, Any] = {
    "mode": "morph",
    "source_a": str((VOICES_DIR / "fi_soprano_clear.flac").resolve()),
    "source_b": str((VOICES_DIR / "human_soprano_de.wav").resolve()),
    "morph": 0.32,
    "formant_shift": 0.5,
    "pitch_bias": 0.0,
    "breathiness": 0.06,
    "brightness": 0.28,
    "grit": 0.03,
    "nasality": 0.10,
    "warmth": 0.08,
    "vibrato_depth": 24.0,
    "vibrato_rate": 5.8,
    "duration_sec": 5.0,
    "sample_rate": 48000,
    "seed": 42,
}


# ── Note & Shell Helpers ───────────────────────────────────────────────────

def _n(
    sb: float,
    dur: float,
    pitch: int,
    vel: int = 96,
    shells: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "start_beat": sb,
        "dur_beats": dur,
        "pitch": pitch,
        "velocity": vel,
    }
    if shells:
        out["shells"] = shells
    return out


def _transpose(notes: list[dict[str, Any]], semitones: int) -> list[dict[str, Any]]:
    res: list[dict[str, Any]] = []
    for nt in notes:
        cp = dict(nt)
        cp["pitch"] = int(cp["pitch"]) + semitones
        if "shells" in nt:
            cp["shells"] = [dict(s) for s in nt["shells"]]
        res.append(cp)
    return res


def _sh_slide(
    in_st: float = 0.0,
    in_beats: float = 0.25,
    out_st: float = 0.0,
    out_beats: float = 0.25,
    curve: str = "smooth",
) -> dict[str, Any]:
    return {
        "type": "slide",
        "in_st": in_st,
        "in_beats": in_beats,
        "out_st": out_st,
        "out_beats": out_beats,
        "curve": curve,
    }


def _sh_vib(depth_cents: float = 35.0, rate_hz: float = 5.6, delay_frac: float = 0.2) -> dict[str, Any]:
    return {"type": "vibrato", "depth_cents": depth_cents, "rate_hz": rate_hz, "delay_frac": delay_frac}


def _sh_trem(rate_hz: float = 12.0, depth: float = 0.65) -> dict[str, Any]:
    return {"type": "tremolo", "rate_hz": rate_hz, "depth": depth}


def _sh_accent(boost: float = 1.32, decay_frac: float = 0.35) -> dict[str, Any]:
    return {"type": "accent", "boost": boost, "decay_frac": decay_frac}


def _sh_swell(peak_pos: float = 0.7, min_gain: float = 0.35) -> dict[str, Any]:
    return {"type": "swell", "peak_pos": peak_pos, "min_gain": min_gain}


def _sh_stac(gate: float = 0.45) -> dict[str, Any]:
    return {"type": "staccato", "gate": gate}


def _sh_vol(gain_db: float = 2.0) -> dict[str, Any]:
    return {"type": "volume", "gain_db": gain_db}


def _attach_finnish_lyrics(notes: list[dict[str, Any]], lyrics: str) -> list[dict[str, Any]]:
    """Enforce exact 1:1 Finnish syllable-to-note alignment (Trap T04)."""
    out = [dict(nt) for nt in notes]
    rep = align_lyrics_to_notes(lyrics, out)
    if rep.overflow_syllables or len(rep.pairs) != len(out):
        raise ValueError(
            f"Syllable/note mismatch: {len(rep.pairs)} syllables vs {len(out)} notes\n"
            f"  syllables={[p.syllable for p in rep.pairs]}\n  lyrics={lyrics!r}"
        )
    for nt, pair in zip(out, rep.pairs):
        nt["lyric"] = pair.syllable
    return out


# ═══════════════════════════════════════════════════════════════════════════
# 1. ORIGINAL `test2` CORE MOTIFS (100% Verbatim Notes, Timings & Shells)
# ═══════════════════════════════════════════════════════════════════════════

def _intro_violin() -> list[dict[str, Any]]:
    """Original `test2` `phrase_0019`: frantic B4-G4-D#4-F4 gothic ostinato (4b)."""
    motif = (71, 67, 63, 65)
    return [_n(i * 0.5, 0.5, motif[i % 4], 96) for i in range(32)]


def _intro_piano() -> list[dict[str, Any]]:
    """Original `test2` `phrase_0022`: eerie gothic chimes C5-E4-G#4 / B4-E4-G#4 (4b)."""
    pitches = (72, 64, 68, 72, 71, 64, 68, 71)
    return [_n(i * 2.0, 2.0, p, 96) for i, p in enumerate(pitches)]


def _verse_violin() -> list[dict[str, Any]]:
    """Original `test2` `phrase_0028`: iconic D5-G#4-G#4 tritone chase theme (4b)."""
    return [
        _n(0.0, 1.0, 74), _n(1.0, 0.5, 68), _n(2.0, 0.5, 68),
        _n(4.0, 1.0, 74), _n(5.0, 0.5, 68), _n(6.0, 0.5, 68),
        _n(8.0, 1.0, 74), _n(9.0, 0.5, 68), _n(10.0, 0.5, 68),
        _n(12.0, 0.5, 74), _n(13.0, 0.5, 74), _n(13.5, 0.5, 76), _n(14.0, 0.5, 80),
    ]


def _verse_piano() -> list[dict[str, Any]]:
    """Original `test2` `phrase_0030`: villainous D4-G#3 stomp + F#-G# turnaround (4b)."""
    return [
        _n(0.0, 1.0, 62), _n(2.0, 1.0, 56),
        _n(4.0, 1.0, 62), _n(6.0, 1.0, 56),
        _n(8.0, 1.0, 62), _n(10.0, 1.0, 56),
        _n(12.0, 0.5, 62), _n(13.0, 0.5, 62), _n(13.5, 0.5, 66), _n(14.0, 0.5, 68),
    ]


def _dark_bass() -> list[dict[str, Any]]:
    """Original `test2` `phrase_0038`: sinister C#3-E3-D#3-G3 walking bass (4b)."""
    return [
        _n(0.0, 1.0, 49), _n(2.0, 1.0, 52), _n(4.0, 1.0, 51), _n(6.0, 1.0, 55),
        _n(8.0, 0.5, 49), _n(10.0, 0.5, 52), _n(12.0, 0.5, 51), _n(14.0, 0.5, 55),
    ]


def _intro_pulse_drums() -> list[dict[str, Any]]:
    """Original `test2` `phrase_0052`: creeping kick/rim/hi-hat build + tom-snare fill (4b)."""
    raw = [
        (0.0, 36, 76), (8.0, 36, 88), (12.0, 36, 96), (14.0, 36, 102),
        (2.0, 37, 74), (6.0, 37, 78), (10.0, 37, 82), (14.0, 37, 86),
        (4.0, 42, 56), (5.0, 42, 48), (6.0, 42, 62), (7.0, 42, 50),
        (8.0, 42, 64), (9.0, 42, 52), (10.0, 42, 68), (11.0, 42, 56),
        (12.0, 42, 72), (13.0, 42, 64), (14.0, 42, 76),
        (14.5, 45, 88), (15.0, 45, 98), (15.5, 38, 108),
    ]
    return [_n(sb, 0.25, p, v) for sb, p, v in raw]


def _verse_march_drums() -> list[dict[str, Any]]:
    """Original `test2` `phrase_0053`: driving gothic march + tambourine & crash turnaround (4b)."""
    raw = [
        (0.0, 36, 118), (1.5, 36, 72), (2.0, 38, 108), (3.0, 37, 64),
        (4.0, 36, 116), (5.5, 36, 76), (6.0, 38, 110), (7.0, 37, 66),
        (8.0, 36, 118), (9.5, 36, 74), (10.0, 38, 112), (11.0, 45, 82),
        (12.0, 36, 118), (13.0, 36, 114), (13.5, 45, 104), (14.0, 38, 122),
        (14.0, 49, 96), (15.0, 45, 88),
        (0.0, 42, 82), (1.0, 42, 62), (2.0, 42, 84), (3.0, 42, 64),
        (4.0, 42, 82), (5.0, 42, 62), (6.0, 42, 84), (7.0, 42, 64),
        (8.0, 42, 84), (9.0, 42, 64), (10.0, 42, 86), (11.0, 42, 68),
        (12.0, 42, 88), (13.0, 42, 82), (15.5, 46, 74),
        (2.0, 54, 60), (6.0, 54, 62), (10.0, 54, 66),
    ]
    return [_n(sb, 0.25, p, v) for sb, p, v in raw]


def _violin_slide() -> list[dict[str, Any]]:
    """Original `test2` `phrase_0061`: haunted octave-dive violin siren swoop (4b)."""
    return [
        _n(
            0.0, 4.0, 67, 96,
            [_sh_slide(0.0, 0.25, -12.0, 6.8), _sh_vib(38.0, 5.8, 0.2)],
        )
    ]


def _vox_apua() -> tuple[str, list[dict[str, Any]]]:
    """Theatrical 'appua / appua!' cry in crystal-clear soprano sweet spot (G4->B4 lift, 4b)."""
    lyr = "appua\nappua\n"
    notes = [
        _n(0.0, 1.5, 67, 106), _n(1.5, 1.5, 66, 104), _n(3.0, 2.25, 67, 110, [_sh_vib(30.0, 5.8, 0.2)]),
        _n(6.5, 1.5, 71, 112), _n(8.0, 1.5, 70, 110), _n(9.5, 2.75, 71, 118, [_sh_slide(0.0, 0.2, 2.0, 1.0), _sh_vib(36.0, 6.0, 0.15)]),
    ]
    return lyr, _attach_finnish_lyrics(notes, lyr)


def _outro_violin() -> list[dict[str, Any]]:
    """Original `test2` `phrase_0082`: Heroic rescue fanfare -> Horror tremolo & octave dive (6b)."""
    return [
        _n(0.0, 2.0, 68, 92, [_sh_swell(0.7, 0.35)]),
        _n(2.0, 2.0, 71, 98, [_sh_accent(1.3, 0.35)]),
        _n(4.0, 2.0, 74, 106, [_sh_accent(1.35, 0.35)]),
        _n(6.0, 2.5, 76, 114, [_sh_slide(-2.0, 0.5, 0.0, 0.25), _sh_vib(40.0, 5.8, 0.2), _sh_vol(2.0)]),
        _n(14.0, 2.0, 74, 108, [_sh_trem(12.0, 0.65), _sh_accent(1.35, 0.35)]),
        _n(16.0, 4.0, 80, 112, [_sh_slide(-3.0, 0.5, -12.0, 2.5), _sh_vib(45.0, 6.2, 0.15)]),
        _n(21.0, 1.0, 68, 116, [_sh_stac(0.45)]),
    ]


def _outro_piano() -> list[dict[str, Any]]:
    """Original `test2` `phrase_0083`: E-major fanfare -> D-G# horror chord -> C#+G punchline stab (6b)."""
    return [
        _n(0.0, 2.0, 52, 92), _n(0.0, 2.0, 56, 88), _n(0.0, 2.0, 59, 90),
        _n(2.0, 2.0, 54, 96), _n(2.0, 2.0, 57, 92), _n(2.0, 2.0, 59, 94),
        _n(4.0, 2.0, 56, 100), _n(4.0, 2.0, 59, 96), _n(4.0, 2.0, 62, 98),
        _n(6.0, 2.5, 52, 116, [_sh_accent(1.3, 0.35)]),
        _n(6.0, 2.5, 59, 110), _n(6.0, 2.5, 64, 114), _n(6.0, 2.5, 68, 112),
        _n(14.0, 0.5, 50, 108), _n(14.5, 0.5, 56, 110), _n(15.0, 0.5, 59, 112), _n(15.5, 0.5, 62, 114),
        _n(16.0, 2.5, 50, 118, [_sh_accent(1.35, 0.35)]),
        _n(16.0, 2.5, 56, 114), _n(16.0, 2.5, 59, 114), _n(16.0, 2.5, 62, 116), _n(16.0, 2.5, 68, 118),
        _n(21.0, 1.0, 49, 116, [_sh_stac(0.45)]),
        _n(21.0, 1.0, 55, 112, [_sh_stac(0.45)]),
    ]


def _outro_vox() -> tuple[str, list[dict[str, Any]]]:
    """Theatrical 'Kiitos, eiku apua!' in crystal-clear soprano sweet spot with +3st panic slide (4b)."""
    lyr = "Kiitos, eiku apua!"
    notes = [
        _n(0.5, 2.0, 67, 104),
        _n(2.5, 2.0, 72, 110, [_sh_vib(32.0, 5.8, 0.2)]),
        _n(7.5, 1.25, 67, 106),
        _n(8.75, 1.25, 66, 106),
        _n(10.0, 1.25, 67, 110),
        _n(11.25, 1.5, 70, 114),
        _n(12.75, 2.5, 72, 120, [_sh_slide(0.0, 0.25, 3.0, 1.2), _sh_vib(38.0, 6.2, 0.15)]),
    ]
    return lyr, _attach_finnish_lyrics(notes, lyr)


def _outro_drums() -> list[dict[str, Any]]:
    """Original `test2` `phrase_0085`: Fanfare snare roll -> Horror hit -> Ba-Dum-Tss! (6b)."""
    raw = [
        (0.0, 0.25, 38, 62), (1.0, 0.25, 38, 66), (2.0, 0.25, 38, 71),
        (2.5, 0.25, 38, 75), (3.0, 0.25, 38, 80), (3.5, 0.25, 38, 84),
        (4.0, 0.25, 38, 89), (4.25, 0.25, 38, 93), (4.5, 0.25, 38, 98),
        (4.75, 0.25, 38, 102), (5.0, 0.25, 38, 107), (5.25, 0.25, 38, 111),
        (5.5, 0.25, 38, 116), (5.75, 0.25, 38, 120),
        (0.0, 0.25, 36, 108), (2.0, 0.25, 36, 108), (4.0, 0.25, 36, 108),
        (6.0, 0.5, 36, 126), (6.0, 0.5, 45, 120), (6.0, 0.5, 49, 124),
        (14.0, 0.5, 45, 118), (14.0, 0.5, 36, 116),
        (16.0, 0.5, 36, 124), (16.0, 0.5, 49, 120),
        (20.0, 0.25, 36, 116), (20.0, 0.25, 45, 112),
        (20.5, 0.25, 38, 118),
        (21.0, 0.5, 49, 122), (21.0, 0.5, 46, 110),
    ]
    return [_n(sb, dur, p, v) for sb, dur, p, v in raw]


# ═══════════════════════════════════════════════════════════════════════════
# 2. THEMATIC VARIATIONS & 3 SILENT-FILM TWISTS (All Rooted in `test2` DNA)
# ═══════════════════════════════════════════════════════════════════════════

# ── Act II: Villain's Shadow (Tight variations of D-G#-G# & C#-E-D#-G) ──

def _violin_theme_var() -> list[dict[str, Any]]:
    """Edgy accented/tremolo variation of the D5-G#4-G#4 main theme (4b)."""
    return [
        _n(0.0, 1.0, 74, 104, [_sh_accent(1.3, 0.35)]),
        _n(1.0, 0.5, 68, 92), _n(1.5, 0.5, 71, 96), _n(2.0, 0.5, 68, 90),
        _n(4.0, 1.0, 74, 106, [_sh_accent(1.3, 0.35)]),
        _n(5.0, 0.5, 68, 92), _n(6.0, 0.5, 68, 94), _n(7.0, 0.5, 71, 96),
        _n(8.0, 1.5, 74, 108, [_sh_trem(12.0, 0.55)]),
        _n(10.0, 0.5, 76, 100), _n(11.0, 0.5, 77, 102),
        _n(12.0, 1.0, 80, 112, [_sh_slide(-2.0, 0.35, 0.0, 0.2), _sh_vib(38.0, 5.8, 0.15)]),
        _n(13.5, 0.5, 76, 102), _n(14.0, 1.0, 74, 104, [_sh_stac(0.6)]),
    ]


def _cello_verse() -> list[dict[str, Any]]:
    """Dark brooding bowed cello counter-line underpinning the D-G# main theme (4b)."""
    return [
        _n(0.0, 2.0, 50, 88, [_sh_swell(0.55, 0.45)]),
        _n(2.0, 2.0, 56, 84),
        _n(4.0, 2.0, 49, 90),
        _n(6.0, 2.0, 51, 86),
        _n(8.0, 2.0, 52, 92, [_sh_vib(26.0, 5.2, 0.2)]),
        _n(10.0, 2.0, 55, 90),
        _n(12.0, 2.0, 54, 94),
        _n(14.0, 2.0, 56, 98, [_sh_accent(1.25, 0.35)]),
    ]


# ── Act III: Twist 1 — False Rescue (Expanded from `test2`'s E-Major Outro) ──

def _piano_hero() -> list[dict[str, Any]]:
    """Noble E-major silent-film hero fanfare chords (8b = 32 beats)."""
    # E -> B/D# -> C#m -> A -> E/B -> F#m -> B7 -> E
    chords = [
        (0.0, 4.0, 40, (52, 56, 59)),
        (4.0, 4.0, 39, (51, 54, 59)),
        (8.0, 4.0, 37, (52, 56, 61)),
        (12.0, 4.0, 45, (52, 57, 61)),
        (16.0, 4.0, 47, (52, 56, 59)),
        (20.0, 4.0, 42, (54, 57, 61)),
        (24.0, 4.0, 47, (54, 57, 59, 63)),
        (28.0, 4.0, 40, (52, 56, 59, 64)),
    ]
    notes: list[dict[str, Any]] = []
    for sb, dur, bass_p, ch in chords:
        notes.append(_n(sb, 3.6, bass_p, 92))
        for p in ch:
            notes.append(_n(sb, 1.8, p, 84))
            notes.append(_n(sb + 2.0, 1.6, p, 78))
    return notes


def _violin_hero() -> list[dict[str, Any]]:
    """Soaring heroic E-major violin expanding `test2`'s G#-B-D-E fanfare (8b)."""
    return [
        _n(0.0, 2.0, 68, 92, [_sh_swell(0.65, 0.4)]),
        _n(2.0, 2.0, 71, 96),
        _n(4.0, 2.0, 75, 102, [_sh_accent(1.25, 0.35)]),
        _n(6.0, 2.0, 76, 108, [_sh_vib(34.0, 5.5, 0.2)]),
        _n(8.0, 3.0, 73, 98, [_sh_vib(30.0, 5.4, 0.25)]),
        _n(11.0, 1.0, 76, 96),
        _n(12.0, 3.5, 73, 100, [_sh_swell(0.6, 0.45)]),
        _n(16.0, 2.0, 71, 98),
        _n(18.0, 2.0, 76, 106, [_sh_slide(-2.0, 0.4, 0.0, 0.2)]),
        _n(20.0, 2.0, 78, 108, [_sh_accent(1.25, 0.35)]),
        _n(22.0, 2.0, 80, 112, [_sh_vib(38.0, 5.8, 0.15)]),
        _n(24.0, 2.0, 78, 104),
        _n(26.0, 2.0, 75, 102),
        _n(28.0, 4.0, 76, 114, [_sh_vib(40.0, 5.6, 0.15), _sh_vol(1.5)]),
    ]


def _cello_hero() -> list[dict[str, Any]]:
    """Warm singing cello harmony under the heroic E-major rescue (8b)."""
    return [
        _n(0.0, 4.0, 52, 88, [_sh_vib(24.0, 5.0, 0.25)]),
        _n(4.0, 4.0, 51, 86),
        _n(8.0, 4.0, 49, 88),
        _n(12.0, 4.0, 45, 90, [_sh_swell(0.6, 0.45)]),
        _n(16.0, 4.0, 47, 88),
        _n(20.0, 4.0, 54, 90),
        _n(24.0, 4.0, 47, 94),
        _n(28.0, 4.0, 52, 96, [_sh_vib(28.0, 5.2, 0.2)]),
    ]


def _drums_hero() -> list[dict[str, Any]]:
    """Crisp noble parade snare march for the False Rescue (8b)."""
    notes: list[dict[str, Any]] = []
    for bar in range(8):
        b = bar * 4.0
        notes.append(_n(b, 0.25, 36, 98))
        notes.append(_n(b + 2.0, 0.25, 36, 86))
        notes.append(_n(b + 1.0, 0.25, 38, 76))
        notes.append(_n(b + 2.5, 0.25, 38, 66))
        notes.append(_n(b + 3.0, 0.25, 38, 84))
        if bar in (0, 4):
            notes.append(_n(b, 0.5, 49, 92))
        if bar == 7:
            for k in range(4):
                notes.append(_n(b + 2.0 + k * 0.5, 0.25, 38, 84 + k * 9))
    return notes


def _piano_trap() -> list[dict[str, Any]]:
    """Twist 1 reveal: E major twists chromatically into Eaug -> Em -> D-G# horror chord (8b)."""
    prog = [
        (0.0, 4.0, (40, 52, 56, 59)),          # E major (still smiling...)
        (4.0, 4.0, (40, 52, 56, 60)),          # Eaug (wait a second...)
        (8.0, 4.0, (40, 52, 55, 59)),          # E minor (shadows fall!)
        (12.0, 4.0, (39, 51, 55, 59)),         # D#dim / B7b9
        (16.0, 4.0, (38, 50, 56, 59, 62)),     # D-G# tritone horror chord!
        (20.0, 4.0, (37, 49, 55, 58, 61)),     # C#dim7
        (24.0, 4.0, (38, 50, 56, 62, 68)),     # Giant D-G# villain stab!
        (28.0, 2.0, (38, 50, 56, 62)),
        (30.0, 2.0, (40, 52, 56, 64)),
    ]
    notes: list[dict[str, Any]] = []
    for sb, dur, ch in prog:
        for idx, p in enumerate(ch):
            sh = [_sh_accent(1.3, 0.35)] if (sb >= 16.0 and idx == 0) else None
            notes.append(_n(sb, dur - 0.3, p, 92 if sb < 16.0 else 108, sh))
    return notes


def _organ_trap() -> list[dict[str, Any]]:
    """Sinister Phantom Organ sneaking in under the Trap reveal (8b)."""
    chords = [
        (0.0, 4.0, (52, 56, 59)),
        (4.0, 4.0, (52, 56, 60)),
        (8.0, 4.0, (52, 55, 59)),
        (12.0, 4.0, (51, 55, 58)),
        (16.0, 4.0, (50, 56, 59, 62)),
        (20.0, 4.0, (49, 55, 58, 61)),
        (24.0, 4.0, (50, 56, 62, 68)),
        (28.0, 4.0, (50, 56, 62, 68)),
    ]
    notes: list[dict[str, Any]] = []
    for sb, dur, ch in chords:
        for p in ch:
            notes.append(_n(sb, dur - 0.15, p, 86 if sb < 16.0 else 102))
    return notes


# ── Act IV: Twist 2 — Haunted Cellar & Music-Box (Half-Time Breath) ──

def _piano_mbox() -> list[dict[str, Any]]:
    """Delicate high-register music-box variation of `test2`'s `Intro Piano` chimes (8b)."""
    # Directly mirrors C-E-G#-C | B-E-G#-B an octave up, then sighs down to A & G#
    seq = [
        (0.0, 84), (2.0, 76), (4.0, 80), (6.0, 84),
        (8.0, 83), (10.0, 76), (12.0, 80), (14.0, 83),
        (16.0, 81), (18.0, 76), (20.0, 80), (22.0, 81),
        (24.0, 80), (26.0, 74), (28.0, 77), (30.0, 80),
    ]
    notes: list[dict[str, Any]] = []
    for sb, p in seq:
        notes.append(_n(sb, 1.8, p, 72))
        # Subtle delicate music-box bell shimmer an octave below on bar downbeats
        if sb % 8.0 == 0.0:
            notes.append(_n(sb, 3.5, p - 12, 62))
    return notes


def _violin_mbox() -> list[dict[str, Any]]:
    """Ghostly half-speed echo of `Intro Violin` B-G-D#-F with swells & vibrato (8b)."""
    return [
        _n(0.0, 4.0, 71, 78, [_sh_swell(0.65, 0.3), _sh_vib(34.0, 5.2, 0.25)]),
        _n(4.0, 4.0, 67, 76, [_sh_vib(32.0, 5.0, 0.2)]),
        _n(8.0, 4.0, 63, 74, [_sh_swell(0.6, 0.35)]),
        _n(12.0, 4.0, 65, 80, [_sh_vib(36.0, 5.4, 0.2)]),
        _n(16.0, 4.0, 71, 82, [_sh_swell(0.7, 0.3)]),
        _n(20.0, 4.0, 68, 84, [_sh_slide(0.0, 0.25, -4.0, 2.2), _sh_vib(38.0, 5.6, 0.2)]),
        _n(24.0, 4.0, 64, 76, [_sh_vib(30.0, 5.0, 0.2)]),
        _n(28.0, 4.0, 68, 84, [_sh_swell(0.75, 0.3)]),
    ]


def _cello_mbox() -> list[dict[str, Any]]:
    """Haunting low cello cellar drone & slow half-step sighs (8b)."""
    return [
        _n(0.0, 8.0, 40, 76, [_sh_swell(0.55, 0.35)]),
        _n(8.0, 8.0, 41, 78, [_sh_swell(0.55, 0.35)]),
        _n(16.0, 8.0, 40, 76, [_sh_swell(0.55, 0.35)]),
        _n(24.0, 4.0, 39, 80),
        _n(28.0, 4.0, 38, 84, [_sh_vib(24.0, 4.8, 0.2)]),
    ]


def _drums_halftime() -> list[dict[str, Any]]:
    """Spacious half-time haunted cellar heartbeat pulse (8b)."""
    notes: list[dict[str, Any]] = []
    for seg in range(4):
        b = seg * 8.0
        notes.append(_n(b, 0.25, 36, 84))
        notes.append(_n(b + 1.5, 0.25, 36, 56))
        notes.append(_n(b + 4.0, 0.25, 37, 70))
        for k in range(0, 8, 2):
            notes.append(_n(b + k, 0.25, 42, 46 if k % 4 == 0 else 38))
    return notes


def _bass_tiptoe() -> list[dict[str, Any]]:
    """Creeping staccato bass footsteps echoing C#-E-D#-G in the dark (8b)."""
    hits = [
        (0.0, 49, 82), (4.0, 52, 78), (8.0, 51, 84), (12.0, 55, 86),
        (16.0, 49, 86), (18.0, 49, 70), (20.0, 52, 84),
        (24.0, 51, 88), (26.0, 54, 78), (28.0, 55, 92), (30.0, 56, 94),
    ]
    return [_n(sb, 0.5, p, v, [_sh_stac(0.5)]) for sb, p, v in hits]


def _drums_build() -> list[dict[str, Any]]:
    """8-bar accelerating tom & snare crescendo blasting back into the Main Theme (8b)."""
    notes: list[dict[str, Any]] = []
    # Bars 1-4: steady heartbeat tightening
    for bar in range(4):
        b = bar * 4.0
        notes.append(_n(b, 0.25, 36, 86 + bar * 6))
        notes.append(_n(b + 2.0, 0.25, 45, 76 + bar * 6))
        for k in range(4):
            notes.append(_n(b + k, 0.25, 42, 58 + bar * 6))
    # Bars 5-6: quarter-note toms + kicks
    for bar in (4, 5):
        b = bar * 4.0
        for k in range(4):
            notes.append(_n(b + k, 0.25, 36, 102 + k * 3))
            notes.append(_n(b + k, 0.25, 45, 92 + k * 4))
    # Bars 7-8: 8th-note snare & tom frenzy -> huge crash pickup
    for idx in range(14):
        sb = 24.0 + idx * 0.5
        vel = min(126, 88 + idx * 3)
        notes.append(_n(sb, 0.25, 38 if idx % 2 == 0 else 45, vel))
        if idx % 4 == 0:
            notes.append(_n(sb, 0.25, 36, 118))
    notes.append(_n(31.0, 0.25, 38, 124))
    notes.append(_n(31.5, 0.5, 49, 122))
    return notes


# ── Act V: Twist 3 — Tied to the Tracks (Locomotive Chase & Organ Duel) ──

def _drums_train() -> list[dict[str, Any]]:
    """Relentless silent-film steam-train chug rhythm (4b)."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        notes.append(_n(b, 0.25, 36, 120))
        notes.append(_n(b + 2.0, 0.25, 36, 114))
        notes.append(_n(b + 1.0, 0.25, 38, 102))
        notes.append(_n(b + 3.0, 0.25, 38, 112))
        for k in range(8):
            t = b + k * 0.5
            if k in (1, 5):
                notes.append(_n(t, 0.25, 38, 62))  # locomotive ghost chug!
            notes.append(_n(t, 0.25, 46 if k == 7 else 42, 86 if k % 2 == 0 else 64))
        notes.append(_n(b + 1.0, 0.25, 54, 68))
        notes.append(_n(b + 3.0, 0.25, 54, 72))
    notes.append(_n(14.5, 0.25, 45, 106))
    notes.append(_n(15.0, 0.25, 45, 114))
    notes.append(_n(15.5, 0.25, 38, 122))
    notes.append(_n(0.0, 0.5, 49, 104))
    return notes


def _bass_train() -> list[dict[str, Any]]:
    """Urgent driving 8th-note bass chug locked on C#-E-D#-G (4b)."""
    roots = (49, 52, 51, 55, 49, 52, 51, 55)
    notes: list[dict[str, Any]] = []
    for i, r in enumerate(roots):
        sb = i * 2.0
        for k in range(4):
            notes.append(_n(sb + k * 0.5, 0.4, r, 104 if k == 0 else 84))
    return notes


def _piano_train() -> list[dict[str, Any]]:
    """Pumping gothic train-chase piano chords hammered on D-G# (4b)."""
    notes: list[dict[str, Any]] = []
    for bar in range(3):
        b = bar * 4.0
        for k in range(4):
            p_lo = 50 if k % 2 == 0 else 44
            ch = (62, 68) if k % 2 == 0 else (56, 62)
            notes.append(_n(b + k, 0.65, p_lo, 102 if k % 2 == 0 else 90))
            for p in ch:
                notes.append(_n(b + k, 0.55, p, 96 if k % 2 == 0 else 86))
    # Bar 4 turnaround echoing `test2`'s exact D-D-F#-G#
    notes.extend([
        _n(12.0, 0.5, 50, 106), _n(12.0, 0.5, 62, 104),
        _n(13.0, 0.5, 50, 108), _n(13.0, 0.5, 62, 106),
        _n(13.5, 0.5, 54, 110), _n(13.5, 0.5, 66, 108),
        _n(14.0, 1.0, 56, 114), _n(14.0, 1.0, 68, 112),
    ])
    return notes


def _violin_train() -> list[dict[str, Any]]:
    """Fiery locomotive chase variation of D-G#-G# with tremolos & steam-whistle slide (4b)."""
    return [
        _n(0.0, 1.0, 74, 108, [_sh_trem(14.0, 0.6), _sh_accent(1.3, 0.35)]),
        _n(1.0, 0.5, 68, 96), _n(1.5, 0.5, 68, 94), _n(2.0, 0.5, 71, 98), _n(2.5, 0.5, 68, 94),
        _n(4.0, 1.0, 74, 110, [_sh_trem(14.0, 0.6), _sh_accent(1.3, 0.35)]),
        _n(5.0, 0.5, 68, 96), _n(5.5, 0.5, 68, 94), _n(6.0, 0.5, 74, 100), _n(6.5, 0.5, 71, 96),
        _n(8.0, 1.0, 74, 112, [_sh_trem(14.0, 0.65)]),
        _n(9.0, 0.5, 76, 104), _n(10.0, 0.5, 77, 106), _n(11.0, 0.5, 79, 108),
        _n(12.0, 2.5, 80, 116, [_sh_slide(-2.0, 0.35, 2.0, 0.9), _sh_vib(42.0, 6.2, 0.15)]),
    ]


def _organ_duel() -> list[dict[str, Any]]:
    """Dramatic Phantom Organ cathedral call-and-response riffs (8b, leaves gaps for Violin!)."""
    # Organ strikes bars 1-2 (beats 0..8) and bars 5-6 (beats 16..24), holds quiet pad while Violin shreds!
    notes: list[dict[str, Any]] = []
    # Call 1 (beats 0..8): thunderous gothic D-G# -> C#m -> Ddim -> E!
    stabs_1 = [
        (0.0, 1.5, (50, 56, 62, 68)),
        (2.0, 1.5, (49, 52, 56, 61)),
        (4.0, 1.5, (50, 56, 59, 65)),
        (6.0, 1.5, (52, 56, 59, 64)),
    ]
    for sb, dur, ch in stabs_1:
        for p in ch:
            notes.append(_n(sb, dur, p, 108))
    # Soft dark pedal during Violin answer 1 (8..16)
    for p in (50, 56):
        notes.append(_n(8.0, 7.5, p, 64))
    # Call 2 (beats 16..24): ascending cathedral horror fanfare!
    stabs_2 = [
        (16.0, 1.5, (50, 56, 62, 68)),
        (18.0, 1.5, (51, 57, 63, 69)),
        (20.0, 1.5, (52, 58, 64, 70)),
        (22.0, 1.8, (50, 56, 62, 68, 74)),
    ]
    for sb, dur, ch in stabs_2:
        for p in ch:
            notes.append(_n(sb, dur, p, 112))
    # Soft pedal during Violin answer 2 (24..32)
    for p in (49, 55):
        notes.append(_n(24.0, 7.5, p, 66))
    return notes


def _violin_duel() -> list[dict[str, Any]]:
    """Virtuosic Violin answer weaving B-G-D#-F and D-G#-G# against Phantom Organ (8b)."""
    # Rests/sustains softly while Organ strikes (0..8), then shreds (8..16) and (24..32)!
    notes: list[dict[str, Any]] = [
        # Answer 1 (8..16): furious B-G-D#-F arpeggio into tritone shriek!
        _n(8.0, 0.5, 71, 104), _n(8.5, 0.5, 67, 98), _n(9.0, 0.5, 63, 96), _n(9.5, 0.5, 65, 98),
        _n(10.0, 0.5, 71, 106), _n(10.5, 0.5, 74, 108), _n(11.0, 0.5, 76, 110), _n(11.5, 0.5, 80, 114),
        _n(12.0, 2.0, 80, 116, [_sh_trem(14.0, 0.65), _sh_accent(1.35, 0.35)]),
        _n(14.0, 2.0, 74, 110, [_sh_slide(0.0, 0.2, -6.0, 1.4)]),
        # Answer 2 (24..32): heroic gothic climb -> dramatic dive back to theme!
        _n(24.0, 1.0, 74, 110, [_sh_accent(1.3, 0.35)]),
        _n(25.0, 0.5, 68, 100), _n(25.5, 0.5, 71, 102),
        _n(26.0, 1.0, 74, 112, [_sh_accent(1.3, 0.35)]),
        _n(27.0, 0.5, 76, 106), _n(27.5, 0.5, 77, 108),
        _n(28.0, 2.0, 80, 118, [_sh_vib(44.0, 6.2, 0.15), _sh_vol(2.0)]),
        _n(30.0, 2.0, 74, 112, [_sh_slide(0.0, 0.2, -6.0, 1.5)]),
    ]
    return notes


def _organ_climax() -> list[dict[str, Any]]:
    """Mighty sustained gothic Phantom Organ chords reinforcing the Main Theme (4b)."""
    chords = [
        (0.0, 3.8, (50, 56, 62, 68)),
        (4.0, 3.8, (49, 52, 56, 61)),
        (8.0, 3.8, (50, 56, 62, 68)),
        (12.0, 1.8, (50, 56, 62, 68)),
        (14.0, 1.8, (52, 56, 64, 68)),
    ]
    notes: list[dict[str, Any]] = []
    for sb, dur, ch in chords:
        for p in ch:
            notes.append(_n(sb, dur, p, 96))
    return notes


# ═══════════════════════════════════════════════════════════════════════════
# 3. THEATRICAL FINNISH VOCAL PHRASES (Soprano Sweet Spot E4-D5, 1.25-3.5b!)
# ═══════════════════════════════════════════════════════════════════════════

def _vox_kuka() -> tuple[str, list[dict[str, Any]]]:
    """Act II: 'Kuka siellä? / Ovi kiinni!' (8 syl, 4b, 375-625 ms/syl)."""
    lyr = "Kuka siellä?\nOvi kiinni!"
    notes = [
        _n(0.0, 1.5, 67, 102), _n(1.5, 1.5, 66, 100), _n(3.0, 1.75, 70, 106), _n(4.75, 2.0, 67, 104, [_sh_vib(30.0, 5.6, 0.2)]),
        _n(8.0, 1.5, 67, 104), _n(9.5, 1.5, 70, 108), _n(11.0, 2.0, 72, 114, [_sh_vib(34.0, 5.8, 0.2)]), _n(13.0, 2.5, 70, 108),
    ]
    return lyr, _attach_finnish_lyrics(notes, lyr)


def _vox_ritari() -> tuple[str, list[dict[str, Any]]]:
    """Act III Twist 1: 'Ritari saapuu viimein!' in bright E major (7 syl, 4b)."""
    lyr = "Ritari saapuu viimein!"
    notes = [
        _n(0.0, 1.5, 64, 100), _n(1.5, 1.5, 66, 102), _n(3.0, 1.5, 68, 106),
        _n(4.5, 2.25, 71, 110, [_sh_vib(30.0, 5.6, 0.2)]), _n(6.75, 2.0, 68, 106),
        _n(9.25, 2.5, 66, 106), _n(11.75, 3.25, 71, 114, [_sh_vib(36.0, 5.8, 0.2)]),
    ]
    return lyr, _attach_finnish_lyrics(notes, lyr)


def _vox_pelasta() -> tuple[str, list[dict[str, Any]]]:
    """Act III Twist 1: 'Pelasta minut täältä!' in warm E major (7 syl, 4b)."""
    lyr = "Pelasta minut täältä!"
    notes = [
        _n(0.0, 1.5, 68, 102), _n(1.5, 1.5, 69, 104), _n(3.0, 2.0, 71, 110),
        _n(5.5, 1.5, 73, 108), _n(7.0, 2.0, 71, 106),
        _n(9.5, 2.5, 68, 108), _n(12.0, 3.25, 71, 116, [_sh_vib(38.0, 5.8, 0.2)]),
    ]
    return lyr, _attach_finnish_lyrics(notes, lyr)


def _vox_konna() -> tuple[str, list[dict[str, Any]]]:
    """Act III Twist 1 reveal: 'Ei, se on konna! / Pakoon nyt!' (8 syl, 4b)."""
    lyr = "Ei, se on konna!\nPakoon nyt!"
    notes = [
        _n(0.0, 2.0, 72, 116, [_sh_accent(1.3, 0.35)]),
        _n(2.25, 1.25, 67, 106), _n(3.5, 1.25, 66, 106),
        _n(4.75, 1.75, 67, 110), _n(6.5, 1.75, 70, 114),
        _n(9.0, 1.5, 70, 112), _n(10.5, 2.0, 72, 116),
        _n(12.5, 2.75, 72, 120, [_sh_slide(0.0, 0.25, 2.5, 1.2), _sh_vib(38.0, 6.2, 0.15)]),
    ]
    return lyr, _attach_finnish_lyrics(notes, lyr)


def _vox_askel() -> tuple[str, list[dict[str, Any]]]:
    """Act IV Twist 2: 'Pimeässä kuuluu askel!' hushed gothic tension (8 syl, 4b)."""
    lyr = "Pimeässä kuuluu askel!"
    notes = [
        _n(0.0, 1.5, 64, 94), _n(1.5, 1.5, 67, 96), _n(3.0, 1.5, 66, 96), _n(4.5, 1.75, 67, 98),
        _n(6.75, 2.0, 71, 102), _n(8.75, 2.0, 68, 100),
        _n(11.25, 1.75, 66, 102), _n(13.0, 2.5, 64, 100, [_sh_vib(32.0, 5.4, 0.25)]),
    ]
    return lyr, _attach_finnish_lyrics(notes, lyr)


def _vox_nauraa() -> tuple[str, list[dict[str, Any]]]:
    """Act IV Twist 2: 'Kuka siellä nauraa?' eerie lingering cry (6 syl, 4b)."""
    lyr = "Kuka siellä nauraa?"
    notes = [
        _n(0.5, 1.75, 67, 98), _n(2.25, 1.75, 66, 98),
        _n(4.5, 2.0, 70, 104), _n(6.5, 2.0, 67, 102),
        _n(9.0, 2.5, 70, 108, [_sh_vib(34.0, 5.6, 0.2)]),
        _n(11.5, 3.5, 72, 110, [_sh_slide(0.0, 0.3, -2.0, 1.5), _sh_vib(36.0, 5.8, 0.2)]),
    ]
    return lyr, _attach_finnish_lyrics(notes, lyr)


def _vox_juna() -> tuple[str, list[dict[str, Any]]]:
    """Act V Twist 3: 'Juna tulee jo lujaa!' crystal-clear urgent train panic (7 syl, 4b)."""
    lyr = "Juna tulee jo lujaa!"
    notes = [
        _n(0.0, 1.5, 69, 108), _n(1.5, 1.5, 67, 104),
        _n(3.5, 1.5, 69, 108), _n(5.0, 2.5, 71, 112),
        _n(8.0, 1.5, 69, 108),
        _n(9.5, 2.0, 71, 114), _n(11.5, 3.5, 74, 118, [_sh_vib(38.0, 6.0, 0.15)]),
    ]
    return lyr, _attach_finnish_lyrics(notes, lyr)


def _vox_koydet() -> tuple[str, list[dict[str, Any]]]:
    """Act V Twist 3: 'Köydet eivät aukea!' frantic damsel cry (7 syl, 4b)."""
    lyr = "Köydet eivät aukea!"
    notes = [
        _n(0.0, 1.75, 70, 112), _n(1.75, 1.75, 67, 108),
        _n(4.0, 1.75, 66, 110), _n(5.75, 1.75, 67, 112),
        _n(8.0, 2.0, 70, 116), _n(10.0, 2.0, 72, 118),
        _n(12.0, 3.25, 71, 116, [_sh_slide(0.0, 0.25, 2.0, 1.2), _sh_vib(38.0, 6.0, 0.15)]),
    ]
    return lyr, _attach_finnish_lyrics(notes, lyr)


def _vox_pakoon() -> tuple[str, list[dict[str, Any]]]:
    """Act VI Grand Reprise: 'Vielä mä pakoon pääsen!' defiant operetta stand (7 syl, 4b)."""
    lyr = "Vielä mä pakoon pääsen!"
    notes = [
        _n(0.0, 1.75, 67, 110), _n(1.75, 1.75, 70, 112),
        _n(3.5, 1.5, 67, 108),
        _n(5.5, 2.0, 70, 114), _n(7.5, 2.0, 72, 118),
        _n(10.0, 2.25, 74, 120, [_sh_vib(38.0, 5.8, 0.2)]),
        _n(12.25, 3.0, 71, 116, [_sh_vib(34.0, 5.6, 0.2)]),
    ]
    return lyr, _attach_finnish_lyrics(notes, lyr)


# ═══════════════════════════════════════════════════════════════════════════
# 4. PROJECT & 6:00 ARRANGEMENT BUILDER
# ═══════════════════════════════════════════════════════════════════════════

def build_neito_pulassa(
    out_dir: Path,
    *,
    render: bool = True,
    bounce: bool = True,
    seed: int = 42,
) -> dict[str, Any]:
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    g = ProvenanceGraph()

    # Project Tags
    bpm_n = g.create_node("decimal", {"value": BPM, "unit": "bpm"}, node_id="bpm", name="Tempo (BPM)")
    key_n = g.create_node("text", {"value": KEY, "language": "", "role": "key"}, node_id="key", name="Song Key")
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)

    eng_inst = "stem_synth" if render else "guide_synth"
    eng_vox = "finnish_svs" if render else "guide_synth"
    eng_drm = "wasm_synth" if render else "guide_synth"

    def mk_stem_voice(vid: str, name: str, inst_cls: str, tail: float = 1.5) -> str:
        cap_n = g.create_node("text", {"value": "", "language": "en", "role": "caption"}, label=f"{name} Caption")
        g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": "",
                "caption_node_id": cap_n.id,
                "engine_id": eng_inst,
                "model_ref": "stem_synth_v1" if render else "default",
                "default_params": {"instrument": inst_cls, "tail_sec": tail},
            },
            node_id=vid,
            name=name,
        )
        return vid

    v_piano = mk_stem_voice("v_piano", "Gothic Piano", "piano", tail=1.5)
    v_violin = mk_stem_voice("v_violin", "Gothic Violin", "violin", tail=1.5)
    v_bass = mk_stem_voice("v_bass", "Dark Bass", "bass", tail=1.5)
    v_cello = mk_stem_voice("v_cello", "Gothic Cello", "cello", tail=1.6)
    v_organ = mk_stem_voice("v_organ", "Phantom Organ", "organ", tail=1.6)

    drm_cap = g.create_node("text", {"value": "", "language": "en", "role": "caption"}, label="Gothic Drums Caption")
    v_drums = g.create_node(
        "voice",
        {
            "name": "Gothic Drums (WASM)",
            "role": "instrument",
            "caption": "",
            "caption_node_id": drm_cap.id,
            "engine_id": eng_drm,
            "model_ref": "gestate_drums_v1" if render else "default",
            "default_params": {},
        },
        node_id="v_drums",
        name="Gothic Drums (WASM)",
    ).id

    vox_cap = g.create_node("text", {"value": "", "language": "en", "role": "caption"}, label="Vocalist Caption")
    v_vocal = g.create_node(
        "voice",
        {
            "name": "Vocalist (Neito · Operetta)",
            "role": "vocal",
            "caption": "",
            "caption_node_id": vox_cap.id,
            "engine_id": eng_vox,
            "model_ref": "finnish_svs_v2" if render else "default",
            "default_params": {
                "voice_design": dict(DAMSEL_VOICE_DESIGN),
                "steps": 24,
                "guidance_scale": 2.05,
                "expression_mode": "flow",
                "expression_strength": 0.50,
            },
        },
        node_id="v_vocal",
        name="Vocalist (Neito · Operetta)",
    ).id

    # Engines & StudioRunner
    engines: dict[str, AudioEngine] = {"guide_synth": GuideSynthEngine()}
    if render:
        engines["stem_synth"] = StemSynthEngine()
        engines["finnish_svs"] = FinnishSVSEngine()
        engines["wasm_synth"] = WasmSynthEngine()
    runner = StudioRunner(AudioBlobStore(out_dir / "audio"), engines=engines)

    # Synthesize & bind the theatrical operetta damsel voice (morphed human Finnish + German soprano)!
    runner.synthesize_voice_reference(
        g,
        v_vocal,
        spec=DAMSEL_VOICE_DESIGN,
        bind_to_voice=True,
        name="Designed Voice (Neito · Operetta Morph)",
    )

    def mk_ph(pid: str, name: str, bars: int, notes: list[dict[str, Any]], lyrics: str = "") -> str:
        payload: dict[str, Any] = {"name": name, "length_bars": bars, "notes": notes}
        if lyrics:
            payload["lyrics_text"] = lyrics
            payload["language"] = "fi"
        g.create_node("phrase", payload, node_id=pid, name=name)
        return pid

    # ── Create All Canonical Phrase Nodes ──
    # Original `test2` core phrases
    vln_v_notes = _verse_violin()
    pno_v_notes = _verse_piano()
    bas_v_notes = _dark_bass()

    p_vln_intro = mk_ph("p_vln_intro", "Intro Violin (Ostinato)", 4, _intro_violin())
    p_pno_intro = mk_ph("p_pno_intro", "Intro Piano (Chimes)", 4, _intro_piano())
    p_vln_verse = mk_ph("p_vln_verse", "Verse Violin (Main Theme)", 4, vln_v_notes)
    p_pno_verse = mk_ph("p_pno_verse", "Verse Piano (Main Stomp)", 4, pno_v_notes)
    p_bas_verse = mk_ph("p_bas_verse", "Dark Bass (Main Walk)", 4, bas_v_notes)
    p_vln_slide = mk_ph("p_vln_slide", "Violin Slide (Octave Dive)", 4, _violin_slide())
    p_drm_intro = mk_ph("p_drm_intro", "Intro Pulse (Drums)", 4, _intro_pulse_drums())
    p_drm_verse = mk_ph("p_drm_verse", "Verse March (Drums)", 4, _verse_march_drums())
    p_vln_outro = mk_ph("p_vln_outro", "Outro Violin (Pelastus?)", 6, _outro_violin())
    p_pno_outro = mk_ph("p_pno_outro", "Outro Piano (Kauhusointu)", 6, _outro_piano())
    p_drm_outro = mk_ph("p_drm_outro", "Outro Drums (Fanfaari & Ba-Dum-Tss)", 6, _outro_drums())

    # Thematic variations & tension lifts (+1 st, +2 st)
    p_vln_var = mk_ph("p_vln_var", "Violin Theme Var (Tremolo)", 4, _violin_theme_var())
    p_cel_verse = mk_ph("p_cel_verse", "Cello (Dark Counterline)", 4, _cello_verse())
    p_vln_up1 = mk_ph("p_vln_up1", "Verse Violin (+1 st Tension)", 4, _transpose(vln_v_notes, 1))
    p_pno_up1 = mk_ph("p_pno_up1", "Verse Piano (+1 st Tension)", 4, _transpose(pno_v_notes, 1))
    p_bas_up1 = mk_ph("p_bas_up1", "Dark Bass (+1 st Tension)", 4, _transpose(bas_v_notes, 1))
    p_vln_up2 = mk_ph("p_vln_up2", "Verse Violin (+2 st Panic)", 4, _transpose(vln_v_notes, 2))
    p_pno_up2 = mk_ph("p_pno_up2", "Verse Piano (+2 st Panic)", 4, _transpose(pno_v_notes, 2))
    p_bas_up2 = mk_ph("p_bas_up2", "Dark Bass (+2 st Panic)", 4, _transpose(bas_v_notes, 2))

    # Twist 1 — False Rescue & Trap
    p_vln_hero = mk_ph("p_vln_hero", "Twist 1 Violin (False Rescue)", 8, _violin_hero())
    p_pno_hero = mk_ph("p_pno_hero", "Twist 1 Piano (E-Major Hero)", 8, _piano_hero())
    p_cel_hero = mk_ph("p_cel_hero", "Twist 1 Cello (Heroic Warmth)", 8, _cello_hero())
    p_drm_hero = mk_ph("p_drm_hero", "Twist 1 Drums (Parade March)", 8, _drums_hero())
    p_pno_trap = mk_ph("p_pno_trap", "Twist 1 Piano (Chromatic Trap)", 8, _piano_trap())
    p_org_trap = mk_ph("p_org_trap", "Twist 1 Organ (Villain Reveal)", 8, _organ_trap())

    # Twist 2 — Haunted Cellar & Music-Box
    p_pno_mbox = mk_ph("p_pno_mbox", "Twist 2 Piano (Haunted Music-Box)", 8, _piano_mbox())
    p_vln_mbox = mk_ph("p_vln_mbox", "Twist 2 Violin (Slow Ostinato)", 8, _violin_mbox())
    p_cel_mbox = mk_ph("p_cel_mbox", "Twist 2 Cello (Cellar Drone)", 8, _cello_mbox())
    p_drm_half = mk_ph("p_drm_half", "Twist 2 Drums (Half-Time Pulse)", 8, _drums_halftime())
    p_bas_tiptoe = mk_ph("p_bas_tiptoe", "Twist 2 Bass (Creeping Steps)", 8, _bass_tiptoe())
    p_drm_build = mk_ph("p_drm_build", "Twist 2 Drums (Crescendo Build)", 8, _drums_build())

    # Twist 3 — Tied to the Tracks & Phantom Organ Duel
    p_drm_train = mk_ph("p_drm_train", "Twist 3 Drums (Locomotive Chug)", 4, _drums_train())
    p_bas_train = mk_ph("p_bas_train", "Twist 3 Bass (Train Drive)", 4, _bass_train())
    p_pno_train = mk_ph("p_pno_train", "Twist 3 Piano (Train Chords)", 4, _piano_train())
    p_vln_train = mk_ph("p_vln_train", "Twist 3 Violin (Train Whistle)", 4, _violin_train())
    p_org_duel = mk_ph("p_org_duel", "Twist 3 Organ (Cathedral Duel)", 8, _organ_duel())
    p_vln_duel = mk_ph("p_vln_duel", "Twist 3 Violin (Virtuoso Duel)", 8, _violin_duel())
    p_org_climax = mk_ph("p_org_climax", "Climax Organ (Main Theme Chords)", 4, _organ_climax())

    # Vocal phrases
    vox_specs: list[tuple[str, str, int, tuple[str, list[dict[str, Any]]]]] = [
        ("p_vox_apua", "Vocal · Appua!", 4, _vox_apua()),
        ("p_vox_kuka", "Vocal · Kuka siellä?", 4, _vox_kuka()),
        ("p_vox_ritari", "Vocal · Ritari saapuu!", 4, _vox_ritari()),
        ("p_vox_pelasta", "Vocal · Pelasta minut!", 4, _vox_pelasta()),
        ("p_vox_konna", "Vocal · Se on konna!", 4, _vox_konna()),
        ("p_vox_askel", "Vocal · Pimeässä askel", 4, _vox_askel()),
        ("p_vox_nauraa", "Vocal · Kuka nauraa?", 4, _vox_nauraa()),
        ("p_vox_juna", "Vocal · Juna tulee!", 4, _vox_juna()),
        ("p_vox_koydet", "Vocal · Köydet eivät aukea!", 4, _vox_koydet()),
        ("p_vox_pakoon", "Vocal · Vielä mä pakoon pääsen!", 4, _vox_pakoon()),
        ("p_vox_outro", "Outro Vocal (Kiitos, eiku apua!)", 4, _outro_vox()),
    ]
    vox_pids: dict[str, str] = {}
    for pid, name, bars, (lyr, notes) in vox_specs:
        vox_pids[pid] = mk_ph(pid, name, bars, notes, lyrics=lyr)

    # ── Render Stems Sequentially (Trap T06: One XPU Worker at a Time!) ──
    def r_take(pid: str, vid: str, eng_id: str, take_seed: int) -> str:
        ex = runner.render_realization(g, pid, vid, engine_id=eng_id, seed=take_seed)
        m = ex.node.payload.get("metrics") or {}
        print(f"  [{eng_id:11s}] {g.get(pid).name:38s} dur={ex.node.payload.get('duration_sec')}s oct={m.get('oct_fold')}", flush=True)
        return ex.node.id

    print("[neito-pulassa] 1/3 Rendering Stem Synth instruments...", flush=True)
    r_vln_intro = r_take(p_vln_intro, v_violin, eng_inst, seed)
    r_pno_intro = r_take(p_pno_intro, v_piano, eng_inst, seed)
    r_vln_verse = r_take(p_vln_verse, v_violin, eng_inst, seed)
    r_pno_verse = r_take(p_pno_verse, v_piano, eng_inst, seed)
    r_bas_verse = r_take(p_bas_verse, v_bass, eng_inst, seed)
    r_vln_slide = r_take(p_vln_slide, v_violin, eng_inst, seed)
    r_vln_outro = r_take(p_vln_outro, v_violin, eng_inst, seed)
    r_pno_outro = r_take(p_pno_outro, v_piano, eng_inst, seed)

    r_vln_var = r_take(p_vln_var, v_violin, eng_inst, seed + 1)
    r_cel_verse = r_take(p_cel_verse, v_cello, eng_inst, seed + 2)
    r_vln_up1 = r_take(p_vln_up1, v_violin, eng_inst, seed + 3)
    r_pno_up1 = r_take(p_pno_up1, v_piano, eng_inst, seed + 4)
    r_bas_up1 = r_take(p_bas_up1, v_bass, eng_inst, seed + 5)
    r_vln_up2 = r_take(p_vln_up2, v_violin, eng_inst, seed + 6)
    r_pno_up2 = r_take(p_pno_up2, v_piano, eng_inst, seed + 7)
    r_bas_up2 = r_take(p_bas_up2, v_bass, eng_inst, seed + 8)

    r_vln_hero = r_take(p_vln_hero, v_violin, eng_inst, seed + 10)
    r_pno_hero = r_take(p_pno_hero, v_piano, eng_inst, seed + 11)
    r_cel_hero = r_take(p_cel_hero, v_cello, eng_inst, seed + 12)
    r_pno_trap = r_take(p_pno_trap, v_piano, eng_inst, seed + 13)
    r_org_trap = r_take(p_org_trap, v_organ, eng_inst, seed + 14)

    r_pno_mbox = r_take(p_pno_mbox, v_piano, eng_inst, seed + 20)
    r_vln_mbox = r_take(p_vln_mbox, v_violin, eng_inst, seed + 21)
    r_cel_mbox = r_take(p_cel_mbox, v_cello, eng_inst, seed + 22)
    r_bas_tiptoe = r_take(p_bas_tiptoe, v_bass, eng_inst, seed + 23)

    r_bas_train = r_take(p_bas_train, v_bass, eng_inst, seed + 30)
    r_pno_train = r_take(p_pno_train, v_piano, eng_inst, seed + 31)
    r_vln_train = r_take(p_vln_train, v_violin, eng_inst, seed + 32)
    r_org_duel = r_take(p_org_duel, v_organ, eng_inst, seed + 33)
    r_vln_duel = r_take(p_vln_duel, v_violin, eng_inst, seed + 34)
    r_org_climax = r_take(p_org_climax, v_organ, eng_inst, seed + 35)

    if render:
        engines["stem_synth"].close()  # type: ignore[attr-defined]

    print("[neito-pulassa] 2/3 Rendering Finnish SVS v2 theatrical damsel vocals...", flush=True)
    r_vox: dict[str, str] = {}
    for idx, (pid, _name, _bars, _spec) in enumerate(vox_specs):
        # Preserve exact seed=42 for original `test2` vocal clips
        v_seed = seed if pid in ("p_vox_apua", "p_vox_outro") else seed + 100 + idx
        r_vox[pid] = r_take(vox_pids[pid], v_vocal, eng_vox, v_seed)
    if render:
        engines["finnish_svs"].close()  # type: ignore[attr-defined]

    print("[neito-pulassa] 3/3 Rendering Gestate WASM gothic drums...", flush=True)
    r_drm_intro = r_take(p_drm_intro, v_drums, eng_drm, seed)
    r_drm_verse = r_take(p_drm_verse, v_drums, eng_drm, seed)
    r_drm_outro = r_take(p_drm_outro, v_drums, eng_drm, seed)
    r_drm_hero = r_take(p_drm_hero, v_drums, eng_drm, seed + 1)
    r_drm_half = r_take(p_drm_half, v_drums, eng_drm, seed + 2)
    r_drm_build = r_take(p_drm_build, v_drums, eng_drm, seed + 3)
    r_drm_train = r_take(p_drm_train, v_drums, eng_drm, seed + 4)
    if render:
        engines["wasm_synth"].close()  # type: ignore[attr-defined]

    # ── Mixer Board (Preserving `test2`'s Punchy Gothic Balance + Cello & Organ) ──
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, label=lbl).id

    ch_room = g.create_node(
        "mix_channel",
        {
            "name": "Studio Room",
            "channel_key": "studio_room",
            "gain_node_id": _dec(-2.0, "dB", "Room Gain"),
            "pan_node_id": _dec(0.0, "pan", "Room Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 180},
                    {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 1.8},
                ],
                "studio_room_send",
                "Studio Room FX",
            ),
        },
        node_id="ch_room",
        name="Studio Room",
    ).id

    def mk_ch(
        cid: str,
        key: str,
        name: str,
        gain_db: float,
        pan: float,
        send: float,
        fx_mods: list[dict[str, Any]],
        preset: str = "",
    ) -> str:
        sends = (
            [
                {
                    "send_id": f"s_room_{key}",
                    "target_channel_id": ch_room,
                    "pre_fader": False,
                    "level_node_id": _dec(send, "send", f"{name} Room"),
                }
            ]
            if send > 0.0
            else []
        )
        return g.create_node(
            "mix_channel",
            {
                "name": name,
                "channel_key": key,
                "gain_node_id": _dec(gain_db, "dB", f"{name} Gain"),
                "pan_node_id": _dec(pan, "pan", f"{name} Pan"),
                "fx_chain_node_id": _fx(fx_mods, preset, f"{name} FX"),
                "sends": sends,
            },
            node_id=cid,
            name=f"Mix: {name}",
        ).id

    ch_violin = mk_ch(
        "ch_violin", "violin", "Gothic Violin", -1.0, 0.22, 0.26,
        [
            {"type": "hpf", "enabled": True, "freq_hz": 140.0},
            {"type": "eq3", "enabled": True, "low_db": 0.0, "mid_db": 1.0, "high_db": 1.5},
        ],
    )
    ch_piano = mk_ch(
        "ch_piano", "piano", "Gothic Piano", -1.5, -0.18, 0.15,
        [
            {"type": "hpf", "enabled": True, "freq_hz": 65},
            {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": -0.5, "high_db": 0.5},
            {"type": "drive", "enabled": True, "amount": 0.15},
        ],
        preset="warm_piano",
    )
    ch_bass = mk_ch(
        "ch_bass", "bass", "Dark Bass", 1.5, 0.0, 0.0,
        [
            {"type": "hpf", "enabled": True, "freq_hz": 32},
            {"type": "eq3", "enabled": True, "low_db": 2.0, "mid_db": -1.5, "high_db": -2.0},
            {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 4.0, "attack_ms": 15.0, "release_ms": 150.0},
        ],
        preset="bass",
    )
    ch_cello = mk_ch(
        "ch_cello", "cello", "Gothic Cello", -2.5, -0.24, 0.22,
        [
            {"type": "hpf", "enabled": True, "freq_hz": 55.0},
            {"type": "eq3", "enabled": True, "low_db": 0.5, "mid_db": -0.5, "high_db": 0.5},
        ],
    )
    ch_organ = mk_ch(
        "ch_organ", "organ", "Phantom Organ", -3.2, 0.16, 0.28,
        [
            {"type": "hpf", "enabled": True, "freq_hz": 85.0},
            {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": -0.5, "high_db": 1.0},
        ],
    )
    ch_drums = mk_ch(
        "ch_drums", "drums", "Gothic Drums", -2.5, 0.0, 0.16,
        [
            {"type": "hpf", "enabled": True, "freq_hz": 35.0},
            {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 3.5, "attack_ms": 12.0, "release_ms": 140.0},
        ],
    )
    ch_vocal = mk_ch(
        "ch_vocal", "lead_vocal", "Lead Vocal", 3.5, 0.0, 0.22,
        [
            {"type": "hpf", "enabled": True, "freq_hz": 100},
            {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 1.5, "high_db": 2.0},
            {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.5, "attack_ms": 10.0, "release_ms": 120.0},
        ],
        preset="finnish_vocal",
    )

    mix_master = g.create_node(
        "mix_board",
        {
            "name": "Master Mix",
            "channel_ids": [ch_violin, ch_piano, ch_bass, ch_cello, ch_organ, ch_drums, ch_vocal, ch_room],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-14.0, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 28},
                    {"type": "comp", "enabled": True, "threshold_db": -12.0, "ratio": 2.0, "attack_ms": 20.0, "release_ms": 180.0},
                    {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
                ],
                "master",
                "Master Bus FX",
            ),
        },
        node_id="mix_master",
        name="Master Mix",
    ).id
    g.bind_tag("project.master", mix_master)

    # ── Automation Curves ──
    c_vln_in = g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [{"beat": 0, "value": -14, "interp": "linear"}, {"beat": 8, "value": 0, "interp": "linear"}],
        },
        node_id="curve_vln_intro",
        label="violin.gain_db (-14→0)",
    ).id
    c_vln_hero = g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [{"beat": 0, "value": -6, "interp": "linear"}, {"beat": 6, "value": 0, "interp": "linear"}],
        },
        node_id="curve_vln_hero",
        label="violin.gain_db (-6→0)",
    ).id
    c_vln_build = g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [{"beat": 0, "value": -12, "interp": "linear"}, {"beat": 16, "value": 0, "interp": "linear"}],
        },
        node_id="curve_vln_build",
        label="violin.gain_db (-12→0)",
    ).id
    c_org_trap = g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [{"beat": 0, "value": -10, "interp": "linear"}, {"beat": 16, "value": 0, "interp": "linear"}],
        },
        node_id="curve_org_trap",
        label="organ.gain_db (-10→0)",
    ).id
    c_vox_boost = g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": 0, "value": 0, "interp": "linear"},
                {"beat": 4, "value": 3, "interp": "linear"},
                {"beat": 12, "value": 3, "interp": "linear"},
                {"beat": 16, "value": 0, "interp": "linear"},
            ],
        },
        node_id="curve_vox_outro_boost",
        label="lead_vocal · Boost",
    ).id

    # ── 6:00 Master Arrangement Timeline (360 bars = 1440 beats @ 240 BPM) ──
    clips: list[dict[str, Any]] = []
    clip_seq = 0

    def add_clip(
        src_id: str,
        lane_id: str,
        channel: str,
        start_beat: float,
        *,
        gain_db: float = 0.0,
        label: str = "",
    ) -> None:
        nonlocal clip_seq
        clip_seq += 1
        clips.append(
            {
                "clip_id": f"c_{clip_seq:03d}",
                "source_node_id": src_id,
                "lane_id": lane_id,
                "channel": channel,
                "start_beat": start_beat,
                "gain_db": gain_db,
                "label": label,
            }
        )

    def add_main_theme(
        sb: float,
        *,
        vln: str | None = None,
        cello: bool = False,
        organ: bool = False,
        drums: str | None = None,
    ) -> None:
        """Place one 4-bar (16-beat) block of the iconic `test2` Main Theme."""
        add_clip(vln or r_vln_verse, "lane_violin", "violin", sb)
        add_clip(r_pno_verse, "lane_piano", "piano", sb)
        add_clip(r_bas_verse, "lane_bass", "bass", sb)
        add_clip(drums or r_drm_verse, "lane_drums", "drums", sb)
        if cello:
            add_clip(r_cel_verse, "lane_cello", "cello", sb)
        if organ:
            add_clip(r_org_climax, "lane_organ", "organ", sb)

    def add_theme_shifted(sb: float, shift: int, *, drums: str | None = None) -> None:
        if shift == 1:
            add_clip(r_vln_up1, "lane_violin", "violin", sb)
            add_clip(r_pno_up1, "lane_piano", "piano", sb)
            add_clip(r_bas_up1, "lane_bass", "bass", sb)
        else:
            add_clip(r_vln_up2, "lane_violin", "violin", sb)
            add_clip(r_pno_up2, "lane_piano", "piano", sb)
            add_clip(r_bas_up2, "lane_bass", "bass", sb)
        add_clip(drums or r_drm_verse, "lane_drums", "drums", sb)

    # ── ACT I: Esirippu nousee (0 .. 96 = 0:00 – 0:24) — EXACT `test2` Opening! ──
    add_clip(r_vln_intro, "lane_violin", "violin", 0.0)
    add_clip(r_pno_intro, "lane_piano", "piano", 0.0)
    add_clip(r_vln_intro, "lane_violin", "violin", 16.0)
    add_clip(r_pno_intro, "lane_piano", "piano", 16.0)
    add_clip(r_drm_intro, "lane_drums", "drums", 16.0)

    add_main_theme(32.0)
    add_main_theme(48.0)

    add_clip(r_vln_slide, "lane_violin", "violin", 62.0)
    add_clip(r_pno_verse, "lane_piano", "piano", 64.0)
    add_clip(r_drm_intro, "lane_drums", "drums", 64.0)
    add_clip(r_vox["p_vox_apua"], "lane_vocal", "lead_vocal", 68.0)

    add_main_theme(80.0)

    # ── ACT II: Konnan varjo (96 .. 288 = 0:24 – 1:12) ──
    add_main_theme(96.0, vln=r_vln_var, cello=True)
    add_main_theme(112.0, vln=r_vln_var, cello=True)

    # Vocal Interlude 1: "Kuka siellä? Ovi kiinni!"
    add_clip(r_pno_verse, "lane_piano", "piano", 128.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 128.0)
    add_clip(r_drm_intro, "lane_drums", "drums", 128.0)
    add_clip(r_vox["p_vox_kuka"], "lane_vocal", "lead_vocal", 128.0)

    add_clip(r_pno_intro, "lane_piano", "piano", 144.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 144.0)
    add_clip(r_drm_intro, "lane_drums", "drums", 144.0)
    add_clip(r_vln_slide, "lane_violin", "violin", 156.0)

    # Main Theme + Cello, then +1 st rising panic lift, then snap home!
    add_main_theme(160.0, cello=True)
    add_main_theme(176.0, cello=True)
    add_theme_shifted(192.0, 1)
    add_theme_shifted(208.0, 1)
    add_main_theme(224.0, cello=True)
    add_main_theme(240.0, cello=True)

    # Intro Ostinato layered over Verse Groove + "appua!"
    add_clip(r_vln_intro, "lane_violin", "violin", 256.0)
    add_clip(r_pno_verse, "lane_piano", "piano", 256.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 256.0)
    add_clip(r_drm_verse, "lane_drums", "drums", 256.0)

    add_clip(r_vln_intro, "lane_violin", "violin", 272.0)
    add_clip(r_pno_verse, "lane_piano", "piano", 272.0)
    add_clip(r_drm_intro, "lane_drums", "drums", 272.0)
    add_clip(r_vox["p_vox_apua"], "lane_vocal", "lead_vocal", 276.0)

    # ── ACT III: KÄÄNNE 1 — Valeritarin saapuminen (288 .. 480 = 1:12 – 2:00) ──
    add_clip(r_vln_hero, "lane_violin", "violin", 288.0)
    add_clip(r_pno_hero, "lane_piano", "piano", 288.0)
    add_clip(r_cel_hero, "lane_cello", "cello", 288.0)
    add_clip(r_drm_hero, "lane_drums", "drums", 288.0)

    add_clip(r_pno_hero, "lane_piano", "piano", 320.0)
    add_clip(r_cel_hero, "lane_cello", "cello", 320.0)
    add_clip(r_drm_hero, "lane_drums", "drums", 320.0)
    add_clip(r_vox["p_vox_ritari"], "lane_vocal", "lead_vocal", 320.0)
    add_clip(r_vox["p_vox_pelasta"], "lane_vocal", "lead_vocal", 336.0)

    # The Chromatic Trap!
    add_clip(r_pno_trap, "lane_piano", "piano", 352.0)
    add_clip(r_org_trap, "lane_organ", "organ", 352.0)
    add_clip(r_drm_intro, "lane_drums", "drums", 368.0)
    add_clip(r_vln_slide, "lane_violin", "violin", 378.0)

    # "Ei, se on konna! Pakoon nyt!" -> Explosive Return of Main Theme!
    add_clip(r_pno_verse, "lane_piano", "piano", 384.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 384.0)
    add_clip(r_drm_build, "lane_drums", "drums", 384.0)
    add_clip(r_vox["p_vox_konna"], "lane_vocal", "lead_vocal", 386.0)
    add_clip(r_vln_intro, "lane_violin", "violin", 400.0)
    add_clip(r_pno_verse, "lane_piano", "piano", 400.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 400.0)

    add_main_theme(416.0, cello=True)
    add_main_theme(432.0, cello=True)
    add_main_theme(448.0, vln=r_vln_var, cello=True)
    add_main_theme(464.0, cello=True)

    # ── ACT IV: KÄÄNNE 2 — Kellarin hiljaisuus & Kellopeli (480 .. 704 = 2:00 – 2:56) ──
    add_clip(r_pno_mbox, "lane_piano", "piano", 480.0)
    add_clip(r_cel_mbox, "lane_cello", "cello", 480.0)
    add_clip(r_drm_half, "lane_drums", "drums", 480.0)

    add_clip(r_vln_mbox, "lane_violin", "violin", 512.0)
    add_clip(r_pno_mbox, "lane_piano", "piano", 512.0)
    add_clip(r_cel_mbox, "lane_cello", "cello", 512.0)
    add_clip(r_drm_half, "lane_drums", "drums", 512.0)

    # Creeping footsteps + whispers in the dark
    add_clip(r_pno_mbox, "lane_piano", "piano", 544.0)
    add_clip(r_bas_tiptoe, "lane_bass", "bass", 544.0)
    add_clip(r_org_trap, "lane_organ", "organ", 544.0, gain_db=-5.0)
    add_clip(r_drm_half, "lane_drums", "drums", 544.0)
    add_clip(r_vox["p_vox_askel"], "lane_vocal", "lead_vocal", 548.0)

    add_clip(r_pno_intro, "lane_piano", "piano", 576.0)
    add_clip(r_pno_intro, "lane_piano", "piano", 592.0)
    add_clip(r_bas_tiptoe, "lane_bass", "bass", 576.0)
    add_clip(r_cel_mbox, "lane_cello", "cello", 576.0)
    add_clip(r_drm_intro, "lane_drums", "drums", 592.0)
    add_clip(r_vox["p_vox_nauraa"], "lane_vocal", "lead_vocal", 580.0)
    add_clip(r_vox["p_vox_apua"], "lane_vocal", "lead_vocal", 596.0)

    # Ostinato & Percussion Crescendo back into Main Theme!
    add_clip(r_vln_intro, "lane_violin", "violin", 608.0)
    add_clip(r_vln_intro, "lane_violin", "violin", 624.0)
    add_clip(r_pno_intro, "lane_piano", "piano", 608.0)
    add_clip(r_pno_intro, "lane_piano", "piano", 624.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 624.0)
    add_clip(r_drm_build, "lane_drums", "drums", 608.0)

    add_clip(r_vln_intro, "lane_violin", "violin", 640.0)
    add_clip(r_pno_verse, "lane_piano", "piano", 640.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 640.0)
    add_clip(r_drm_verse, "lane_drums", "drums", 640.0)

    add_clip(r_vln_slide, "lane_violin", "violin", 654.0)
    add_clip(r_pno_verse, "lane_piano", "piano", 656.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 656.0)
    add_clip(r_drm_intro, "lane_drums", "drums", 656.0)

    add_main_theme(672.0, cello=True)
    add_main_theme(688.0, cello=True)

    # ── ACT V: KÄÄNNE 3 — Kiskoilla! Junatakaa-ajo & Urkukaksintaistelu (704 .. 1024 = 2:56 – 4:16) ──
    for sb in (704.0, 720.0):
        add_clip(r_vln_train, "lane_violin", "violin", sb)
        add_clip(r_pno_train, "lane_piano", "piano", sb)
        add_clip(r_bas_train, "lane_bass", "bass", sb)
        add_clip(r_drm_train, "lane_drums", "drums", sb)

    add_clip(r_vln_verse, "lane_violin", "violin", 736.0)
    add_clip(r_vln_train, "lane_violin", "violin", 752.0)
    for sb in (736.0, 752.0):
        add_clip(r_pno_train, "lane_piano", "piano", sb)
        add_clip(r_bas_train, "lane_bass", "bass", sb)
        add_clip(r_cel_verse, "lane_cello", "cello", sb)
        add_clip(r_drm_train, "lane_drums", "drums", sb)

    # Tied to the tracks vocal sequence!
    for sb in (768.0, 784.0):
        add_clip(r_pno_train, "lane_piano", "piano", sb)
        add_clip(r_bas_train, "lane_bass", "bass", sb)
        add_clip(r_drm_train, "lane_drums", "drums", sb)
    add_clip(r_vox["p_vox_juna"], "lane_vocal", "lead_vocal", 770.0)
    add_clip(r_vox["p_vox_koydet"], "lane_vocal", "lead_vocal", 786.0)
    add_clip(r_vln_slide, "lane_violin", "violin", 796.0)

    for sb in (800.0, 816.0):
        add_clip(r_vln_train, "lane_violin", "violin", sb)
        add_clip(r_pno_train, "lane_piano", "piano", sb)
        add_clip(r_bas_train, "lane_bass", "bass", sb)
        add_clip(r_drm_train, "lane_drums", "drums", sb)
    add_clip(r_vox["p_vox_apua"], "lane_vocal", "lead_vocal", 818.0)

    # Phantom Organ & Violin Cathedral Duel!
    add_clip(r_org_duel, "lane_organ", "organ", 832.0)
    add_clip(r_vln_duel, "lane_violin", "violin", 832.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 832.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 848.0)
    add_clip(r_drm_verse, "lane_drums", "drums", 832.0)
    add_clip(r_drm_verse, "lane_drums", "drums", 848.0)

    add_clip(r_org_duel, "lane_organ", "organ", 864.0)
    add_clip(r_vln_duel, "lane_violin", "violin", 864.0)
    for sb in (864.0, 880.0):
        add_clip(r_pno_train, "lane_piano", "piano", sb)
        add_clip(r_bas_train, "lane_bass", "bass", sb)
        add_clip(r_drm_train, "lane_drums", "drums", sb)

    # High-Stakes +2 st Chase Surge -> Breathless Drum Break -> Triumphant Main Theme Return!
    add_theme_shifted(896.0, 2, drums=r_drm_train)
    add_theme_shifted(912.0, 2, drums=r_drm_train)

    add_clip(r_drm_verse, "lane_drums", "drums", 928.0)
    add_clip(r_drm_verse, "lane_drums", "drums", 944.0)
    add_clip(r_vln_intro, "lane_violin", "violin", 944.0)
    add_clip(r_vln_slide, "lane_violin", "violin", 958.0)

    add_main_theme(960.0, cello=True, organ=True)
    add_main_theme(976.0, cello=True, organ=True)
    add_main_theme(992.0, vln=r_vln_var, cello=True, organ=True)
    add_main_theme(1008.0, cello=True, organ=True)

    # ── ACT VI: Viimeinen takaa-ajo & Koominen Loppu (1024 .. 1432 = 4:16 – 6:01) ──
    # The Great Mashup (Intro Violin + Main Verse Groove)
    for sb in (1024.0, 1040.0):
        add_clip(r_vln_intro, "lane_violin", "violin", sb)
        add_clip(r_pno_verse, "lane_piano", "piano", sb)
        add_clip(r_bas_verse, "lane_bass", "bass", sb)
        add_clip(r_cel_verse, "lane_cello", "cello", sb)
        add_clip(r_drm_verse, "lane_drums", "drums", sb)

    add_main_theme(1056.0, organ=True)
    add_clip(r_vln_intro, "lane_violin", "violin", 1072.0)
    add_clip(r_pno_verse, "lane_piano", "piano", 1072.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 1072.0)
    add_clip(r_org_climax, "lane_organ", "organ", 1072.0)
    add_clip(r_drm_verse, "lane_drums", "drums", 1072.0)

    # Last Stand Vocal Hook
    for sb in (1088.0, 1104.0):
        add_clip(r_pno_verse, "lane_piano", "piano", sb)
        add_clip(r_bas_verse, "lane_bass", "bass", sb)
        add_clip(r_cel_verse, "lane_cello", "cello", sb)
        add_clip(r_drm_verse, "lane_drums", "drums", sb)
    add_clip(r_vox["p_vox_pakoon"], "lane_vocal", "lead_vocal", 1090.0)
    add_clip(r_vox["p_vox_apua"], "lane_vocal", "lead_vocal", 1108.0)

    # Silent-Film Staircase Climax (+1 st -> +2 st -> SLAM HOME!)
    add_theme_shifted(1120.0, 1, drums=r_drm_train)
    add_theme_shifted(1136.0, 2, drums=r_drm_train)

    # Grand Finale Full-Band Main Theme
    add_main_theme(1152.0, cello=True, organ=True)
    add_main_theme(1168.0, cello=True, organ=True)
    add_main_theme(1184.0, vln=r_vln_var, cello=True, organ=True, drums=r_drm_train)
    add_main_theme(1200.0, cello=True, organ=True)

    # Direct Homage to `test2`'s Iconic Strip-Down & Drum Break (beats 62..128 callback!)
    add_clip(r_vln_slide, "lane_violin", "violin", 1214.0)
    add_clip(r_pno_verse, "lane_piano", "piano", 1216.0)
    add_clip(r_drm_intro, "lane_drums", "drums", 1216.0)
    add_clip(r_vox["p_vox_apua"], "lane_vocal", "lead_vocal", 1220.0)

    add_clip(r_drm_verse, "lane_drums", "drums", 1232.0)
    add_clip(r_drm_verse, "lane_drums", "drums", 1248.0)

    add_clip(r_pno_verse, "lane_piano", "piano", 1264.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 1264.0)
    add_clip(r_drm_intro, "lane_drums", "drums", 1264.0)

    # Final Breathless Sprint
    add_clip(r_vln_intro, "lane_violin", "violin", 1280.0)
    add_clip(r_pno_intro, "lane_piano", "piano", 1280.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 1280.0)
    add_clip(r_drm_verse, "lane_drums", "drums", 1280.0)

    add_clip(r_vln_intro, "lane_violin", "violin", 1296.0)
    add_clip(r_pno_verse, "lane_piano", "piano", 1296.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 1296.0)
    add_clip(r_drm_verse, "lane_drums", "drums", 1296.0)

    add_main_theme(1312.0, cello=True, organ=True)
    add_main_theme(1328.0, cello=True, organ=True)
    add_main_theme(1344.0, vln=r_vln_var, drums=r_drm_train)
    add_main_theme(1360.0)

    # Final Setup into the Exact `test2` Comedic Outro!
    add_clip(r_vln_slide, "lane_violin", "violin", 1374.0)
    add_clip(r_pno_verse, "lane_piano", "piano", 1376.0)
    add_clip(r_drm_intro, "lane_drums", "drums", 1376.0)
    add_clip(r_vox["p_vox_apua"], "lane_vocal", "lead_vocal", 1380.0)

    add_clip(r_pno_verse, "lane_piano", "piano", 1392.0)
    add_clip(r_bas_verse, "lane_bass", "bass", 1392.0)
    add_clip(r_drm_verse, "lane_drums", "drums", 1392.0)

    # EXACT `test2` COMEDIC OUTRO (Pelastus? -> Kauhusointu -> Kiitos, eiku apua! -> Ba-Dum-Tss!)
    add_clip(r_vln_outro, "lane_violin", "violin", 1408.0)
    add_clip(r_pno_outro, "lane_piano", "piano", 1408.0)
    add_clip(r_drm_outro, "lane_drums", "drums", 1408.0)
    add_clip(r_vox["p_vox_outro"], "lane_vocal", "lead_vocal", 1416.0)

    g.create_node(
        "track",
        {
            "name": "Neito Pulassa (Main Arrangement)",
            "length_bars": 360,
            "lanes": [
                {"lane_id": "lane_violin", "label": "Violin", "default_channel": "violin"},
                {"lane_id": "lane_piano", "label": "Piano", "default_channel": "piano"},
                {"lane_id": "lane_vocal", "label": "Vocals (Neito)", "default_channel": "lead_vocal"},
                {"lane_id": "lane_bass", "label": "Dark Bass", "default_channel": "bass"},
                {"lane_id": "lane_cello", "label": "Gothic Cello", "default_channel": "cello"},
                {"lane_id": "lane_organ", "label": "Phantom Organ", "default_channel": "organ"},
                {"lane_id": "lane_drums", "label": "Gothic Drums", "default_channel": "drums"},
                {"lane_id": "lane_auto", "label": "Automation", "default_channel": "master"},
            ],
            "clips": clips,
            "automations": [
                {
                    "auto_id": "auto_vln_intro",
                    "curve_node_id": c_vln_in,
                    "lane_id": "lane_auto",
                    "channel": "violin",
                    "param": "gain_db",
                    "start_beat": 0.0,
                    "duration_beats": 8.0,
                    "label": "violin.gain_db (-14→0)",
                },
                {
                    "auto_id": "auto_vln_hero",
                    "curve_node_id": c_vln_hero,
                    "lane_id": "lane_auto",
                    "channel": "violin",
                    "param": "gain_db",
                    "start_beat": 288.0,
                    "duration_beats": 6.0,
                    "label": "violin.gain_db (-6→0)",
                },
                {
                    "auto_id": "auto_org_trap",
                    "curve_node_id": c_org_trap,
                    "lane_id": "lane_auto",
                    "channel": "organ",
                    "param": "gain_db",
                    "start_beat": 352.0,
                    "duration_beats": 16.0,
                    "label": "organ.gain_db (-10→0)",
                },
                {
                    "auto_id": "auto_vln_build",
                    "curve_node_id": c_vln_build,
                    "lane_id": "lane_auto",
                    "channel": "violin",
                    "param": "gain_db",
                    "start_beat": 608.0,
                    "duration_beats": 16.0,
                    "label": "violin.gain_db (-12→0)",
                },
                {
                    "auto_id": "auto_vox_outro",
                    "curve_node_id": c_vox_boost,
                    "lane_id": "lane_vocal",
                    "channel": "lead_vocal",
                    "param": "gain_db",
                    "start_beat": 1416.0,
                    "duration_beats": 16.0,
                    "label": "lead_vocal · Boost",
                },
            ],
        },
        node_id="track_song",
        name="Track: Main Arrangement",
        metadata={"active": True},
    )

    master_wav: str | None = None
    actual_dur_sec: float = round(1440.0 * 60.0 / float(BPM), 2)
    if bounce:
        print("[neito-pulassa] Bouncing 6:00 Gothic Silent-Film Master...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        actual_dur_sec = float(ex.node.payload.get("duration_sec", actual_dur_sec))
        exports_dir = out_dir / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        out_wav = exports_dir / f"{out_dir.name}_master.wav"
        shutil.copy2(ex.audio_path, out_wav)
        if out_dir.name != "neito_pulassa":
            shutil.copy2(ex.audio_path, exports_dir / "neito_pulassa_master.wav")
        master_wav = str(out_wav)
        if ex.warnings:
            print(f"[neito-pulassa] Mixer warnings: {ex.warnings}", flush=True)

    g._undo_stack.clear()
    g._redo_stack.clear()
    g.save_json(out_dir / "studio.json")
    return {
        "project_dir": str(out_dir),
        "duration_sec": round(actual_dur_sec, 2),
        "clip_count": len(clips),
        "node_count": len(g.nodes()),
        "master_wav": master_wav,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Generate 6-minute 'Neito Pulassa' gothic silent-film melodrama (extended from test2)."
    )
    ap.add_argument("project_dir", type=Path, help="Target Super Studio project directory")
    ap.add_argument("--guide-only", action="store_true", help="Fast offline guide synth render (no GPU)")
    ap.add_argument("--bounce", action="store_true", help="Bounce Track x Master Mix to exports/*.wav")
    ap.add_argument("--seed", type=int, default=42, help="Base render seed (default: 42)")
    args = ap.parse_args()

    res = build_neito_pulassa(
        args.project_dir,
        render=not args.guide_only,
        bounce=args.bounce,
        seed=args.seed,
    )
    mins = int(res["duration_sec"] // 60)
    secs = res["duration_sec"] % 60.0
    print(f"\nGenerated 'Neito Pulassa' ({mins}:{secs:05.2f}, {res['clip_count']} clips, {res['node_count']} DAG nodes):")
    print(f"  Project: {res['project_dir']}")
    if res["master_wav"]:
        print(f"  Master:  {res['master_wav']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
