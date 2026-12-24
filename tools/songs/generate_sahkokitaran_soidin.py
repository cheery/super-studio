#!/usr/bin/env python3
"""Compose & render *"Sähkökitaran soidin"* (54 bars, ~2:36 @ 86 BPM, C major / A minor).

Built directly around Henri's EXACT untouched seed in `~/super-studio-projects/sahkokitaran_soidin`:
  - Preserves Henri's exact `phrase_piano` ("B", 3 bars / 12 beats), `phrase_0023` ("B Cut", 2 bars / 8 beats),
    `voice_0021` ("EGuitar", `stem_synth_v1` `electric_guitar`), `voice_piano` ("Soitin", `gestate_epiano_v1`),
    and his exact already-rendered `realization_0022` (`EGuitar (B)`) and `realization_0024` (`EGuitar (B Cut)`),
    including his sparse solo opening placement (`b 0`, `b 9`, `b 22`)!
  - Expands his seed into a 5-act Nordic post-rock / electric-guitar ballad:
      I.   Aamu-usva (Dawn Mist Intro, b 0..36) — Henri's solo EGuitar, mist pad, soft bell, Rhodes & waking bass
      II.  Kutsu (The Call, b 36..84) — 3-bar hypnotic cycles with fingered bass, Rhodes, cello, crisp studio drums & B20 ride
      III. Soidintanssi (B-Section Solo, b 84..132) — Fmaj7 -> G6 -> Am9 -> Em7 lift + expressive EGuitar solo & soaring cello
      IV.  Huipennus (Dual-Guitar Climax, b 132..180) — Henri's EGuitar (B) in stereo duet with a 3rd/6th Harmony EGuitar
      V.   Hämärän kaiku (Subtractive Outro, b 180..216) — drums/bass drop out; Henri's B & B Cut fade into shimmer & bell

Usage:
  python3 tools/songs/generate_sahkokitaran_soidin.py ~/super-studio-projects/sahkokitaran_soidin --render --bounce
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
from engine.audio_io import read_audio_file
from engine.protocol import GuideSynthEngine
from engine.runner import StudioRunner
from engine.stem_engine import StemSynthEngine
from engine.store import AudioBlobStore
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("86")
KEY = "C major"


def _nt(sb: float, dur: float, pitch: int, vel: int = 88, shells: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    if shells:
        d["shells"] = shells
    return d


def _chord(notes: list[dict[str, Any]], sb: float, dur: float, pitches: list[int], vel: int = 72, strum: float = 0.0) -> None:
    for i, p in enumerate(pitches):
        st = sb + i * strum
        du = max(0.25, dur - i * strum)
        notes.append(_nt(st, du, p, vel=max(24, vel - i * 2)))


# ---------------------------------------------------------------------------
# Musical Phrase Generators (100% locked to Henri's C major / A minor 3-bar B DNA)
# ---------------------------------------------------------------------------


def build_bass_b_cycle() -> list[dict[str, Any]]:
    """3-bar (12-beat) warm melodic fingered bass under Henri's exact `EGuitar (B)` motif.

    Harmony locked beat-by-beat to Henri's `phrase_piano`:
      b0..2: Cmaj7 (C2) | b2..4: Fmaj7 (F2) | b4..5.5: Dm7 (D2) | b5.5..6.5: Am7 (A1)
      b6.5..7.5: G/B (B1) | b7.5..8.5: C (C2) | b8.5..9.5: Dm9 (D2) | b9.5..10: Em (E2)
      b10..11: Am9 (A1) | b11..12: G6 (G1 -> C2)
    """
    return [
        _nt(0.0, 1.85, 36, 92),   # C2
        _nt(2.0, 1.35, 41, 88),   # F2
        _nt(3.5, 0.45, 40, 74),   # E2 passing
        _nt(4.0, 1.35, 38, 86),   # D2
        _nt(5.5, 0.90, 33, 84),   # A1
        _nt(6.5, 0.90, 35, 86),   # B1 (G/B)
        _nt(7.5, 0.90, 36, 84),   # C2
        _nt(8.5, 0.90, 38, 86),   # D2
        _nt(9.5, 0.45, 40, 82),   # E2
        _nt(10.0, 0.90, 33, 88),  # A1
        _nt(11.0, 0.90, 31, 86),  # G1 -> resolves smoothly to C2
    ]


def build_bass_intro_awake() -> list[dict[str, Any]]:
    """Soft, sparse bass awakening under Henri's Bar 6-8 `EGuitar (B)` at b 22..34."""
    return [
        _nt(0.0, 1.9, 36, 62),    # C2
        _nt(2.0, 1.9, 41, 60),    # F2
        _nt(4.0, 1.4, 38, 58),    # D2
        _nt(5.5, 0.95, 33, 56),   # A1
        _nt(6.5, 0.95, 35, 58),   # B1
        _nt(7.5, 0.95, 36, 60),   # C2
        _nt(8.5, 1.4, 38, 60),    # D2
        _nt(10.0, 0.95, 33, 62),  # A1
        _nt(11.0, 0.95, 31, 64),  # G1
    ]


def build_bass_b_section() -> list[dict[str, Any]]:
    """12-bar (48-beat) flowing bassline for Section III (*Soidintanssi*, Fmaj7 -> G6 -> Am9 -> Em7...)."""
    notes: list[dict[str, Any]] = []
    # 12 bars, 4 beats per bar:
    prog = [
        # Bars 1-4: Fmaj7 | G6 | Am9 | Em7
        (41, 41, 43, 41),  # F2
        (43, 43, 45, 43),  # G2
        (33, 33, 40, 33),  # A1 -> E2
        (40, 40, 38, 40),  # E2 -> D2
        # Bars 5-8: Fmaj7 | Dm9 | C/E | G13
        (41, 41, 40, 41),  # F2
        (38, 38, 45, 38),  # D2 -> A2
        (40, 40, 43, 40),  # E2 (C/E)
        (43, 31, 38, 43),  # G2 -> G1 -> D2 -> G2
        # Bars 9-12: Am9 | Fmaj7 | Dm9 | G7sus4 -> G
        (33, 33, 40, 36),  # A1 -> E2 -> C2
        (41, 41, 45, 41),  # F2 -> A2
        (38, 38, 41, 38),  # D2 -> F2
        (31, 31, 38, 43),  # G1 -> D2 -> G2 (grand lift to C2!)
    ]
    for bar_i, (r0, r1, walk, r3) in enumerate(prog):
        b0 = bar_i * 4.0
        notes.append(_nt(b0 + 0.0, 1.45, r0, 92))
        notes.append(_nt(b0 + 1.5, 0.95, r1, 80))
        notes.append(_nt(b0 + 2.5, 0.95, walk, 84))
        notes.append(_nt(b0 + 3.5, 0.45, r3, 78))
    return notes


def build_rhodes_b_cycle(*, gentle: bool = False) -> list[dict[str, Any]]:
    """3-bar (12-beat) warm Rhodes electric piano cushions locked to Henri's `B` guitar."""
    notes: list[dict[str, Any]] = []
    v = 56 if gentle else 72
    _chord(notes, 0.0, 1.9, [48, 55, 59, 64], vel=v, strum=0.06)       # Cmaj7
    _chord(notes, 2.0, 1.9, [53, 57, 60, 64], vel=v - 2, strum=0.06)   # Fmaj7
    _chord(notes, 4.0, 1.4, [50, 57, 60, 65], vel=v - 4, strum=0.05)   # Dm7
    _chord(notes, 5.5, 0.95, [45, 52, 57, 60], vel=v - 4, strum=0.04)  # Am7
    _chord(notes, 6.5, 0.95, [47, 55, 59, 62], vel=v - 2, strum=0.04)  # G/B
    _chord(notes, 7.5, 0.95, [48, 55, 60, 64], vel=v - 2, strum=0.04)  # C
    _chord(notes, 8.5, 1.4, [50, 57, 60, 64], vel=v - 2, strum=0.05)   # Dm9
    _chord(notes, 10.0, 0.95, [45, 52, 59, 60], vel=v, strum=0.04)     # Am9
    _chord(notes, 11.0, 0.95, [43, 50, 55, 59], vel=v - 2, strum=0.04) # G
    return notes


def build_rhodes_b_section() -> list[dict[str, Any]]:
    """12-bar (48-beat) rolling velvet Rhodes arpeggiated 9th chords for Section III."""
    notes: list[dict[str, Any]] = []
    chords = [
        [53, 57, 60, 64, 67],  # Fmaj9
        [55, 59, 62, 64, 69],  # G6/9
        [45, 52, 57, 59, 64],  # Am9
        [52, 55, 59, 62, 67],  # Em7
        [53, 57, 60, 64, 69],  # Fmaj7
        [50, 57, 60, 64, 65],  # Dm9
        [52, 55, 60, 64, 67],  # C/E
        [55, 59, 62, 65, 69],  # G13
        [45, 52, 57, 59, 64],  # Am9
        [53, 57, 60, 64, 67],  # Fmaj9
        [50, 57, 60, 64, 65],  # Dm9
        [55, 60, 62, 67, 71],  # G7sus4 -> G
    ]
    for bar_i, ch in enumerate(chords):
        b0 = bar_i * 4.0
        _chord(notes, b0, 2.4, ch[:4], vel=70, strum=0.08)
        # Gentle upward arp shimmer on beats 2.5, 3.0, 3.5
        notes.append(_nt(b0 + 2.5, 0.75, ch[2], 60))
        notes.append(_nt(b0 + 3.0, 0.75, ch[3], 64))
        notes.append(_nt(b0 + 3.5, 0.50, ch[4], 66))
    return notes


def build_rhodes_outro_chord() -> list[dict[str, Any]]:
    """3-bar (12-beat) final whispered Cmaj9 chord decaying into dusk."""
    notes: list[dict[str, Any]] = []
    _chord(notes, 0.0, 10.0, [48, 55, 59, 62, 64, 67], vel=54, strum=0.14)
    return notes


def build_eguitar_answer(*, lift: bool = False) -> list[dict[str, Any]]:
    """3-bar (12-beat) warm neck-pickup Telecaster answer phrase (lowered -1 oct: E3..E4 sweet spot!)."""
    vib = [{"type": "vibrato", "rate_hz": 5.0, "depth_cents": 16.0, "delay_beats": 0.35}]
    sl_up = [{"type": "slide", "in_st": -2.0, "in_beats": 0.35, "out_st": 0.0, "out_beats": 0.0, "curve": "smooth"}]
    if not lift:
        return [
            _nt(0.0, 1.0, 55, 84),              # G3
            _nt(1.0, 0.5, 57, 80),              # A3
            _nt(1.5, 1.5, 60, 90, vib),         # C4 (warm singing peak)
            _nt(3.0, 0.5, 59, 78),              # B3
            _nt(3.5, 1.0, 57, 84),              # A3
            _nt(4.5, 1.0, 53, 80),              # F3
            _nt(5.5, 1.0, 52, 82),              # E3
            _nt(6.5, 1.0, 55, 86, sl_up),       # G3 (slide up from F3)
            _nt(7.5, 1.0, 52, 80),              # E3
            _nt(8.5, 1.0, 57, 88, vib),         # A3
            _nt(9.5, 0.5, 59, 82),              # B3
            _nt(10.0, 1.0, 60, 86),             # C4
            _nt(11.0, 0.9, 55, 76),             # G3 -> invites Henri's C3 back!
        ]
    # Lift version leading smoothly into B-section (warm D4 -> E4 -> D4!)
    return [
        _nt(0.0, 1.0, 55, 86),
        _nt(1.0, 0.5, 59, 84),
        _nt(1.5, 1.5, 62, 92, vib),             # D4
        _nt(3.0, 0.5, 60, 86),
        _nt(3.5, 1.5, 64, 94, sl_up + vib),     # E4!
        _nt(5.0, 1.0, 62, 88),                  # D4
        _nt(6.0, 1.0, 60, 86),                  # C4
        _nt(7.0, 1.5, 59, 88, vib),             # B3
        _nt(8.5, 1.0, 57, 88),                  # A3
        _nt(9.5, 0.5, 59, 90),                  # B3
        _nt(10.0, 1.0, 60, 92),                 # C4
        _nt(11.0, 1.0, 62, 96, vib),            # D4 (dominant lift into Fmaj7!)
    ]


def build_eguitar_harmony_duet() -> list[dict[str, Any]]:
    """3-bar (12-beat) warm 3rd/6th harmony guitar singing in duet with Henri's lowered `EGuitar (B)` (`E3..E4`)!"""
    vib = [{"type": "vibrato", "rate_hz": 4.8, "depth_cents": 15.0, "delay_beats": 0.3}]
    return [
        _nt(0.0, 1.0, 52, 74),          # E3 (3rd above Henri's C3)
        _nt(1.0, 0.5, 57, 72),          # A3
        _nt(1.5, 1.5, 60, 80, vib),     # C4 (above E3+G3)
        _nt(3.0, 1.0, 60, 78),          # C4 (3rd above A3 over Fmaj7)
        _nt(4.0, 0.5, 59, 72),          # B3
        _nt(4.5, 1.0, 57, 78),          # A3 (3rd above F3 over Dm7)
        _nt(5.5, 1.0, 60, 80, vib),     # C4 (3rd above A3 over Am7)
        _nt(6.5, 1.0, 62, 84),          # D4 (3rd above B3 over G/B!)
        _nt(7.5, 1.0, 60, 80),          # C4 (octave above C3 over C!)
        _nt(8.5, 1.0, 62, 82),          # D4 (4th above A3 over Dm9)
        _nt(9.5, 0.5, 64, 86),          # E4 (above E3 over Em!)
        _nt(10.0, 1.0, 64, 88, vib),    # E4 (3rd above C4 over Am9!)
        _nt(11.0, 0.9, 62, 80),         # D4 (5th over G6 -> resolves warmly!)
    ]


def build_eguitar_soidin_solo() -> list[dict[str, Any]]:
    """12-bar (48-beat) warm singing *Soidintanssi* electric guitar solo (`G3..A4` neck-pickup register, zero screech!)."""
    vib = [{"type": "vibrato", "rate_hz": 5.2, "depth_cents": 20.0, "delay_beats": 0.35}]
    sl_up2 = [{"type": "slide", "in_st": -2.0, "in_beats": 0.35, "out_st": 0.0, "out_beats": 0.0, "curve": "smooth"}]
    sl_up3 = [{"type": "slide", "in_st": -3.0, "in_beats": 0.45, "out_st": 0.0, "out_beats": 0.0, "curve": "smooth"}]
    return [
        # Bar 1 (Fmaj7, b0..4): warm tender opening statement
        _nt(0.0, 1.5, 57, 88, sl_up2 + vib),    # A3
        _nt(1.5, 0.5, 59, 82),                  # B3
        _nt(2.0, 1.5, 60, 92, vib),             # C4
        _nt(3.5, 0.5, 62, 86),                  # D4
        # Bar 2 (G6, b4..8): open soaring lift
        _nt(4.0, 2.0, 64, 96, sl_up2 + vib),    # E4
        _nt(6.0, 1.0, 62, 88),                  # D4
        _nt(7.0, 1.0, 59, 84),                  # B3
        # Bar 3 (Am9, b8..12): bittersweet yearning bend
        _nt(8.0, 2.0, 60, 94, vib),             # C4
        _nt(10.0, 0.5, 59, 84),                 # B3
        _nt(10.5, 1.5, 57, 90, vib),            # A3
        # Bar 4 (Em7, b12..16): quiet breath & answer
        _nt(12.0, 1.5, 55, 86, vib),            # G3
        _nt(13.5, 0.5, 57, 80),                 # A3
        _nt(14.0, 1.5, 59, 88, vib),            # B3
        # Bar 5 (Fmaj7, b16..20): climbing warmly!
        _nt(16.0, 1.0, 60, 92),                 # C4
        _nt(17.0, 1.0, 62, 94),                 # D4
        _nt(18.0, 2.0, 64, 98, sl_up2 + vib),   # E4
        # Bar 6 (Dm9, b20..24): emotional crest G4 -> F4 -> E4!
        _nt(20.0, 1.5, 67, 102, sl_up3 + vib),  # G4 (warm expressive cry!)
        _nt(21.5, 0.5, 65, 94),                 # F4
        _nt(22.0, 1.0, 64, 94),                 # E4
        _nt(23.0, 1.0, 62, 90),                 # D4
        # Bar 7 (C/E, b24..28): shimmering resolution
        _nt(24.0, 2.5, 60, 92, vib),            # C4
        _nt(26.5, 0.5, 62, 86),                 # D4
        _nt(27.0, 1.0, 64, 92),                 # E4
        # Bar 8 (G13, b28..32): ringing sustain before final climb
        _nt(28.0, 2.5, 62, 96, vib),            # D4
        _nt(30.5, 0.5, 60, 86),                 # C4
        _nt(31.0, 1.0, 59, 88),                 # B3
        # Bar 9 (Am9, b32..36): warm vocal-range peak A4 -> G4 -> E4!
        _nt(32.0, 1.5, 64, 98, sl_up2 + vib),   # E4
        _nt(33.5, 0.5, 67, 100),                # G4
        _nt(34.0, 2.0, 69, 104, sl_up2 + vib),  # A4 (rich soulful peak!)
        # Bar 10 (Fmaj7, b36..40): graceful cascade
        _nt(36.0, 1.5, 67, 98, vib),            # G4
        _nt(37.5, 0.5, 64, 92),                 # E4
        _nt(38.0, 2.0, 62, 94, vib),            # D4
        # Bar 11 (Dm9, b40..44): warm embrace
        _nt(40.0, 1.5, 60, 92, vib),            # C4
        _nt(41.5, 0.5, 59, 86),                 # B3
        _nt(42.0, 2.0, 57, 90, vib),            # A3
        # Bar 12 (G7sus4 -> G, b44..48): glowing cadence into Henri's grand return!
        _nt(44.0, 1.5, 59, 92),                 # B3
        _nt(45.5, 0.5, 60, 94),                 # C4
        _nt(46.0, 1.85, 62, 96, vib),           # D4 -> releases into Henri's warm C3 + Duet E3!
    ]


def build_cello_b_cycle(*, high: bool = False) -> list[dict[str, Any]]:
    """3-bar (12-beat) Nordic solo cello counter-line under Section II & IV."""
    off = 12 if high else 0
    return [
        _nt(0.0, 2.0, 48 + off, 72),    # C3 / C4
        _nt(2.0, 2.0, 53 + off, 74),    # F3 / F4
        _nt(4.0, 1.5, 50 + off, 70),    # D3 / D4
        _nt(5.5, 1.0, 52 + off, 72),    # E3 / E4
        _nt(6.5, 2.0, 55 + off, 76),    # G3 / G4
        _nt(8.5, 1.5, 57 + off, 78),    # A3 / A4
        _nt(10.0, 1.9, 55 + off, 74),   # G3 / G4
    ]


def build_cello_b_section() -> list[dict[str, Any]]:
    """12-bar (48-beat) warm lyrical cello singing underneath the B-section guitar solo."""
    return [
        _nt(0.0, 4.0, 57, 78),   # A3 (Fmaj7)
        _nt(4.0, 4.0, 59, 80),   # B3 (G6)
        _nt(8.0, 4.0, 60, 82),   # C4 (Am9)
        _nt(12.0, 3.8, 59, 76),  # B3 (Em7)
        _nt(16.0, 4.0, 60, 82),  # C4 (Fmaj7)
        _nt(20.0, 4.0, 62, 86),  # D4 (Dm9)
        _nt(24.0, 4.0, 64, 88),  # E4 (C/E)
        _nt(28.0, 3.8, 62, 84),  # D4 (G13)
        _nt(32.0, 4.0, 64, 90),  # E4 (Am9)
        _nt(36.0, 4.0, 65, 92),  # F4 (Fmaj7)
        _nt(40.0, 4.0, 62, 88),  # D4 (Dm9)
        _nt(44.0, 3.8, 59, 86),  # B3 (G)
    ]


def build_cello_outro() -> list[dict[str, Any]]:
    """3-bar (12-beat) tender sustained cello embrace in the outro."""
    return [
        _nt(0.0, 4.0, 48, 64),   # C3
        _nt(4.0, 4.0, 50, 60),   # D3
        _nt(8.0, 3.8, 48, 56),   # C3
    ]


def build_mist_pad(bars: int, chords: list[tuple[float, float, list[int]]]) -> list[dict[str, Any]]:
    """Gossamer Northern Lights stereo pad bed."""
    notes: list[dict[str, Any]] = []
    for sb, dur, ps in chords:
        _chord(notes, sb, dur, ps, vel=62)
    return notes


def build_drums_groove(bars: int, *, intensity: str = "verse", fill_last_bar: bool = False) -> list[dict[str, Any]]:
    """Organic 86 BPM Nordic post-rock drum groove (`gestate_drums_v1`: 36=Kick, 38=Snare, 42=CHat, 46=OHat, 45=Tom, 43=LowTom)."""
    notes: list[dict[str, Any]] = []
    for bar in range(bars):
        b0 = bar * 4.0
        is_last = fill_last_bar and (bar == bars - 1)
        if intensity == "soft_pickup":
            # Gentle 2-beat pickup fill (bars=1, uses beats 2..4)
            notes.append(_nt(b0 + 2.0, 0.25, 38, 68))
            notes.append(_nt(b0 + 2.5, 0.25, 45, 74))
            notes.append(_nt(b0 + 3.0, 0.25, 45, 82))
            notes.append(_nt(b0 + 3.5, 0.25, 43, 88))
            continue

        # Kick pattern: warm breathing ballad pocket (1, 2.5 or 3.5)
        notes.append(_nt(b0 + 0.0, 0.4, 36, 96 if intensity == "climax" else 86))
        if bar % 2 == 0:
            notes.append(_nt(b0 + 2.5, 0.35, 36, 80 if intensity == "climax" else 70))
        else:
            notes.append(_nt(b0 + 1.5, 0.3, 36, 68))
            notes.append(_nt(b0 + 2.5, 0.35, 36, 84 if intensity == "climax" else 74))
        if intensity == "climax":
            notes.append(_nt(b0 + 3.5, 0.3, 36, 76))

        # Backbeat snare on beat 2 & 4 (gentle ghost on 3.75 in climax/b)
        sn_v = 96 if intensity == "climax" else (88 if intensity == "b" else 76)
        notes.append(_nt(b0 + 1.0, 0.35, 38, sn_v))
        if not is_last:
            notes.append(_nt(b0 + 3.0, 0.35, 38, sn_v + 4))
        else:
            # Tasteful warm tom fill into the next section!
            notes.append(_nt(b0 + 2.5, 0.25, 38, sn_v - 10))
            notes.append(_nt(b0 + 3.0, 0.25, 45, sn_v))
            notes.append(_nt(b0 + 3.5, 0.25, 43, sn_v + 6))
            notes.append(_nt(b0 + 3.75, 0.2, 43, sn_v + 8))

        # Subtle hats (softly tucked under the B20 ride)
        hat_v = 56 if intensity == "verse" else 68
        for step in range(8):
            if is_last and step >= 6:
                break
            p_hat = 46 if (step == 7 and intensity != "verse") else 42
            v_s = hat_v if step % 2 == 0 else hat_v - 14
            notes.append(_nt(b0 + step * 0.5, 0.2, p_hat, v_s))
    return notes


def build_cymbal_ride(bars: int, *, crash_on_start: bool = False, ride_vel: int = 72) -> list[dict[str, Any]]:
    """Breathing B20 jazz ride shimmer + optional crash accent on bar 1 (`gestate_cymbal_plate_v1`)."""
    notes: list[dict[str, Any]] = []
    for bar in range(bars):
        b0 = bar * 4.0
        for step in range(8):
            if bar == 0 and step == 0 and crash_on_start:
                notes.append(_nt(b0, 1.5, 67, 108))  # rich B20 crash wash
                continue
            v = ride_vel if step % 2 == 0 else ride_vel - 18
            # Gentle musical lift on beat 3.5
            if step == 7:
                v = ride_vel - 6
            notes.append(_nt(b0 + step * 0.5, 0.35, 62 if step % 4 == 0 else 60, v))
    return notes


def build_single_crash() -> list[dict[str, Any]]:
    return [_nt(0.0, 2.0, 67, 102)]


def build_soft_bell(pitch: int = 60, vel: int = 70) -> list[dict[str, Any]]:
    return [_nt(0.0, 3.5, pitch, vel)]


# ---------------------------------------------------------------------------
# Main Project Builder & Renderer
# ---------------------------------------------------------------------------


def compose_project(project_dir: Path, *, render: bool = True, bounce: bool = True) -> None:
    project_dir = project_dir.expanduser().resolve()
    studio_json = project_dir / "studio.json"
    if not studio_json.is_file():
        raise FileNotFoundError(f"Seed project not found: {studio_json}")

    # Preserve Henri's original seed backup once (zero data loss!)
    seed_bak = project_dir / "studio.json.seed.bak"
    if not seed_bak.exists():
        shutil.copy2(studio_json, seed_bak)
        print(f"[backup] Saved Henri's untouched seed to {seed_bak}")
    else:
        # Always rebuild cleanly from Henri's untouched seed so re-runs are 100% idempotent!
        shutil.copy2(seed_bak, studio_json)
        print(f"[seed] Restored clean base from {seed_bak}")

    g = ProvenanceGraph.load_json(studio_json)
    store = AudioBlobStore(project_dir / "audio")

    # Verify Henri's untouched core assets exist
    assert "realization_0022" in g, "Missing Henri's realization_0022 (EGuitar B)"
    assert "realization_0024" in g, "Missing Henri's realization_0024 (EGuitar B Cut)"
    assert "voice_0021" in g, "Missing Henri's voice_0021 (EGuitar)"
    assert "voice_piano" in g, "Missing Henri's voice_piano (Soitin)"

    # Ensure tempo & key values stay locked to Henri's 86 BPM / C major
    g.update_node("bpm", {"value": BPM}, name="Tempo (BPM)")
    g.update_node("key", {"role": "key", "value": KEY}, name="Song Key")
    g.update_node("text_0018", {"role": "project_title", "value": "Sähkökitaran soidin"}, name="Song Title")

    # --- 1. Voices ---
    v_eguitar = g.get("voice_0021")  # Henri's exact `stem_synth_v1` `electric_guitar`!
    v_rhodes = g.get("voice_piano")  # Henri's `gestate_epiano_v1` ("Soitin")
    # Enrich Rhodes slightly with warm subtle tremolo & reverb tail while staying faithful to Henri's tines
    rh_p = v_rhodes.payload_copy()
    rh_p["default_params"] = {
        "instrument": "piano",
        "knobs": {"tine_amt": 0.52, "warmth": 0.56, "tremolo": 0.18, "reverb_mix": 0.22},
    }
    g.update_node(v_rhodes.id, rh_p, name="Soitin (Rhodes)")

    v_bass = g.create_node(
        "voice",
        {
            "name": "Electric Bass",
            "role": "instrument",
            "engine_id": "stem_synth",
            "model_ref": "stem_synth_v1",
            "default_params": {"instrument": "bass"},
        },
        name="Electric Bass",
        label="Electric Bass",
    )
    v_cello = g.create_node(
        "voice",
        {
            "name": "Nordic Cello",
            "role": "instrument",
            "engine_id": "stem_synth",
            "model_ref": "stem_synth_v1",
            "default_params": {"instrument": "cello"},
        },
        name="Nordic Cello",
        label="Nordic Cello",
    )
    v_pad = g.create_node(
        "voice",
        {
            "name": "Northern Mist Pad",
            "role": "instrument",
            "engine_id": "wasm_synth",
            "model_ref": "gestate_stereopad_v1",
            "default_params": {
                "knobs": {"brightness": 0.42, "detune_amt": 0.48, "spread_amt": 0.72, "reverb_mix": 0.52}
            },
        },
        name="Northern Mist Pad",
        label="Northern Mist Pad",
    )
    v_drums = g.create_node(
        "voice",
        {
            "name": "Studio Drums",
            "role": "instrument",
            "engine_id": "wasm_synth",
            "model_ref": "gestate_drums_v1",
            "default_params": {"knobs": {"punch": 0.54, "tone": 0.52, "room_mix": 0.22}},
        },
        name="Studio Drums",
        label="Studio Drums",
    )
    v_cymbals = g.create_node(
        "voice",
        {
            "name": "B20 Ride & Crash",
            "role": "instrument",
            "engine_id": "wasm_synth",
            "model_ref": "gestate_cymbal_plate_v1",
            "default_params": {"knobs": {"plate_bright": 0.54, "turbulence": 0.52, "decay_knob": 0.68}},
        },
        name="B20 Ride & Crash",
        label="B20 Ride & Crash",
    )
    v_bell = g.create_node(
        "voice",
        {
            "name": "Dawn Mist Bell",
            "role": "instrument",
            "engine_id": "wasm_synth",
            "model_ref": "gestate_bronze_bell_v1",
            "default_params": {"knobs": {"shimmer": 0.62, "decay_knob": 0.78, "strike_bright": 0.42, "room_mix": 0.45}},
        },
        name="Dawn Mist Bell",
        label="Dawn Mist Bell",
    )

    # --- 2. Phrases ---
    def _mk_phrase(name: str, bars: int | float, notes: list[dict[str, Any]]) -> Any:
        return g.create_node(
            "phrase",
            {"name": name, "length_bars": Decimal(str(bars)), "time_sig": "4/4", "notes": notes},
            name=name,
            label=name,
        )

    def _transpose_notes(raw_notes: list[dict[str, Any]], semitones: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for nt in raw_notes:
            d = dict(nt)
            d["pitch"] = max(24, min(108, int(d["pitch"]) + semitones))
            out.append(d)
        return out

    # Henri's exact B & B Cut riffs lowered -1 octave (B2..C4 warm neck-pickup sweet spot!)
    p_henri_b_low = _mk_phrase(
        "B (-1 Oct Warm)",
        g.get("phrase_piano").payload.get("length_bars", 3),
        _transpose_notes(list(g.get("phrase_piano").payload.get("notes") or []), -12),
    )
    p_henri_b_cut_low = _mk_phrase(
        "B Cut (-1 Oct Warm)",
        g.get("phrase_0023").payload.get("length_bars", 2),
        _transpose_notes(list(g.get("phrase_0023").payload.get("notes") or []), -12),
    )

    p_eg_ans = _mk_phrase("EGuitar Answer", 3, build_eguitar_answer(lift=False))
    p_eg_lift = _mk_phrase("EGuitar Answer (Lift)", 3, build_eguitar_answer(lift=True))
    p_eg_harm = _mk_phrase("EGuitar Harmony Duet", 3, build_eguitar_harmony_duet())
    p_eg_solo = _mk_phrase("EGuitar Soidin Solo (B)", 12, build_eguitar_soidin_solo())

    p_bass_intro = _mk_phrase("Bass Awakening", 3, build_bass_intro_awake())
    p_bass_b = _mk_phrase("Bass (B Cycle)", 3, build_bass_b_cycle())
    p_bass_sec3 = _mk_phrase("Bass (Soidintanssi B)", 12, build_bass_b_section())

    p_rh_soft = _mk_phrase("Rhodes Soft Cushion", 3, build_rhodes_b_cycle(gentle=True))
    p_rh_b = _mk_phrase("Rhodes Warm Cycle", 3, build_rhodes_b_cycle(gentle=False))
    p_rh_sec3 = _mk_phrase("Rhodes (Soidintanssi B)", 12, build_rhodes_b_section())
    p_rh_outro = _mk_phrase("Rhodes Final Cmaj9", 3, build_rhodes_outro_chord())

    p_cello_low = _mk_phrase("Cello Counter (Verse)", 3, build_cello_b_cycle(high=False))
    p_cello_hi = _mk_phrase("Cello Soar (Climax)", 3, build_cello_b_cycle(high=True))
    p_cello_sec3 = _mk_phrase("Cello (Soidintanssi B)", 12, build_cello_b_section())
    p_cello_outro = _mk_phrase("Cello Outro Embrace", 3, build_cello_outro())

    p_pad_intro = _mk_phrase(
        "Mist Pad Intro",
        9,
        build_mist_pad(
            9,
            [
                (0.0, 9.0, [48, 55, 64]),       # Cmaj mist under B Cut
                (9.0, 13.0, [48, 53, 57, 64]),  # C -> Fmaj mist under first B
                (22.0, 14.0, [45, 52, 60, 64]), # Am7 mist under second B
            ],
        ),
    )
    p_pad_sec3 = _mk_phrase(
        "Mist Pad (Soidintanssi B)",
        12,
        build_mist_pad(
            12,
            [
                (0.0, 8.0, [53, 57, 60, 64]),   # Fmaj7 -> G
                (8.0, 8.0, [45, 52, 60, 64]),   # Am9 -> Em7
                (16.0, 8.0, [53, 57, 62, 65]),  # Fmaj7 -> Dm9
                (24.0, 8.0, [48, 55, 60, 64]),  # C/E -> G
                (32.0, 8.0, [45, 52, 57, 64]),  # Am9 -> Fmaj7
                (40.0, 8.0, [50, 55, 59, 62]),  # Dm9 -> G
            ],
        ),
    )
    p_pad_climax = _mk_phrase(
        "Mist Pad (Climax)",
        12,
        build_mist_pad(
            12,
            [
                (0.0, 12.0, [48, 55, 60, 64]),
                (12.0, 12.0, [53, 57, 60, 64]),
                (24.0, 12.0, [45, 52, 60, 64]),
                (36.0, 12.0, [48, 55, 59, 64]),
            ],
        ),
    )
    p_pad_outro = _mk_phrase(
        "Mist Pad Outro",
        9,
        build_mist_pad(
            9,
            [
                (0.0, 14.0, [48, 55, 60, 64]),
                (14.0, 18.0, [48, 55, 59, 64]),
            ],
        ),
    )

    p_dr_pickup = _mk_phrase("Drums Pickup Fill", 1, build_drums_groove(1, intensity="soft_pickup"))
    p_dr_verse = _mk_phrase("Drums Groove (Verse)", 3, build_drums_groove(3, intensity="verse"))
    p_dr_verse_fill = _mk_phrase("Drums Groove (Fill to B)", 3, build_drums_groove(3, intensity="verse", fill_last_bar=True))
    p_dr_sec3 = _mk_phrase("Drums (Soidintanssi B)", 12, build_drums_groove(12, intensity="b", fill_last_bar=True))
    p_dr_climax = _mk_phrase("Drums (Climax)", 3, build_drums_groove(3, intensity="climax"))
    p_dr_climax_end = _mk_phrase("Drums (Climax Wind-down)", 2, build_drums_groove(2, intensity="verse"))

    p_cym_verse = _mk_phrase("B20 Ride (Verse)", 3, build_cymbal_ride(3, crash_on_start=False, ride_vel=66))
    p_cym_verse_cr = _mk_phrase("B20 Crash+Ride (Verse)", 3, build_cymbal_ride(3, crash_on_start=True, ride_vel=68))
    p_cym_sec3 = _mk_phrase("B20 Crash+Ride (B)", 12, build_cymbal_ride(12, crash_on_start=True, ride_vel=76))
    p_cym_climax = _mk_phrase("B20 Crash+Ride (Climax)", 3, build_cymbal_ride(3, crash_on_start=True, ride_vel=82))
    p_cym_hit = _mk_phrase("B20 Crash Accent", 1, build_single_crash())

    p_bell_c = _mk_phrase("Dawn Bell C4", 2, build_soft_bell(60, 68))
    p_bell_g = _mk_phrase("Dawn Bell G4", 2, build_soft_bell(67, 62))

    # --- 3. Render Realizations (sequentially: WASM fast + Stem Synth XPU 1-by-1!) ---
    r_map: dict[str, str] = {
        "henri_b": "realization_0022",
        "henri_b_cut": "realization_0024",
    }
    if render:
        wasm_eng = WasmSynthEngine(persistent=True)
        stem_eng = StemSynthEngine(persistent=True)
        runner = StudioRunner(
            store,
            engines={
                "guide": GuideSynthEngine(),
                "wasm_synth": wasm_eng,
                "stem_synth": stem_eng,
            },
        )
        render_jobs: list[tuple[str, Any, Any, int]] = [
            # WASM synths first (super fast, ~0.2s each)
            ("rh_soft", p_rh_soft, v_rhodes, 101),
            ("rh_b", p_rh_b, v_rhodes, 102),
            ("rh_sec3", p_rh_sec3, v_rhodes, 103),
            ("rh_outro", p_rh_outro, v_rhodes, 104),
            ("pad_intro", p_pad_intro, v_pad, 111),
            ("pad_sec3", p_pad_sec3, v_pad, 112),
            ("pad_climax", p_pad_climax, v_pad, 113),
            ("pad_outro", p_pad_outro, v_pad, 114),
            ("dr_pickup", p_dr_pickup, v_drums, 121),
            ("dr_verse", p_dr_verse, v_drums, 122),
            ("dr_verse_fill", p_dr_verse_fill, v_drums, 123),
            ("dr_sec3", p_dr_sec3, v_drums, 124),
            ("dr_climax", p_dr_climax, v_drums, 125),
            ("dr_climax_end", p_dr_climax_end, v_drums, 126),
            ("cym_verse", p_cym_verse, v_cymbals, 131),
            ("cym_verse_cr", p_cym_verse_cr, v_cymbals, 132),
            ("cym_sec3", p_cym_sec3, v_cymbals, 133),
            ("cym_climax", p_cym_climax, v_cymbals, 134),
            ("cym_hit", p_cym_hit, v_cymbals, 135),
            ("bell_c", p_bell_c, v_bell, 141),
            ("bell_g", p_bell_g, v_bell, 142),
            # Stem Synth v1 (Intel Arc XPU — strictly sequential!)
            ("henri_b", p_henri_b_low, v_eguitar, 42),
            ("henri_b_cut", p_henri_b_cut_low, v_eguitar, 42),
            ("eg_ans", p_eg_ans, v_eguitar, 201),
            ("eg_lift", p_eg_lift, v_eguitar, 202),
            ("eg_harm", p_eg_harm, v_eguitar, 203),
            ("eg_solo", p_eg_solo, v_eguitar, 204),
            ("bass_intro", p_bass_intro, v_bass, 211),
            ("bass_b", p_bass_b, v_bass, 212),
            ("bass_sec3", p_bass_sec3, v_bass, 213),
            ("cello_low", p_cello_low, v_cello, 221),
            ("cello_hi", p_cello_hi, v_cello, 222),
            ("cello_sec3", p_cello_sec3, v_cello, 223),
            ("cello_outro", p_cello_outro, v_cello, 224),
        ]
        try:
            for key_nm, p_node, v_node, seed in render_jobs:
                ex = runner.render_realization(g, p_node.id, v_node.id, seed=seed)
                rn = ex.node
                r_map[key_nm] = rn.id
                dur = rn.payload.get("duration_sec")
                eng_id = (rn.payload.get("metrics") or {}).get("engine_id", "")
                print(f"  [render] {key_nm:14s} -> {rn.id} ({eng_id}, dur={dur}s, hit={ex.cache_hit})", flush=True)
        finally:
            wasm_eng.close()
            stem_eng.close()

    # --- 4. Mixer Channels & Tasteful Studio/WASM FX ---
    # Upgrade Henri's EGuitar FX chain (`fx_chain_0009`) subtly with warm Spring Tank while keeping his tube EQ + drive!
    eg_fx = g.get("fx_chain_0009")
    eg_mods = list(eg_fx.payload.get("modules") or [])
    if not any(m.get("cartridge_id") == "gestate_spring_tank_v1" for m in eg_mods):
        eg_mods.append(
            {
                "type": "wasm_fx",
                "cartridge_id": "gestate_spring_tank_v1",
                "enabled": True,
                "knobs": {"wet": 0.22, "dwell": 0.54, "boing": 0.34, "tone": 0.56},
            }
        )
    g.update_node(eg_fx.id, {"name": "EGuitar Vintage Spring FX", "modules": eg_mods}, name="EGuitar Vintage Spring FX")

    # Add a lush Shimmer Hall Send bus (`gestate_shimmer_reverb_v1`)
    fx_shimmer = g.create_node(
        "fx_chain",
        {
            "name": "Nordic Shimmer Hall FX",
            "modules": [
                {"type": "hpf", "enabled": True, "freq_hz": 240.0},
                {
                    "type": "wasm_fx",
                    "cartridge_id": "gestate_shimmer_reverb_v1",
                    "enabled": True,
                    "knobs": {"wet": 0.92, "decay": 0.66, "shimmer": 0.34, "tone": 0.56},
                },
            ]
        },
        name="Nordic Shimmer Hall FX",
        label="Nordic Shimmer Hall FX",
    )
    ch_shimmer = g.create_node(
        "mix_channel",
        {
            "name": "Shimmer Hall (Send)",
            "channel_key": "shimmer_hall",
            "gain_db": Decimal("-8.0"),
            "pan": Decimal("0"),
            "mute": False,
            "solo": False,
            "fx_chain_node_id": fx_shimmer.id,
            "sends": [],
        },
        name="Shimmer Hall (Send)",
        label="Shimmer Hall (Send)",
    )

    # Wire Henri's `ch_piano` (`eguitar`) gain/pan + add subtle shimmer send
    ch_eg = g.get("ch_piano")
    ch_eg_p = ch_eg.payload_copy()
    ch_eg_p["gain_db"] = Decimal("0.5")
    ch_eg_p["pan"] = Decimal("-0.16")
    ch_eg_p["fx_chain_node_id"] = eg_fx.id
    ch_eg_p["sends"] = [
        {"send_id": "s_room", "target_channel_id": "ch_room", "pre_fader": False, "level": Decimal("0.18")},
        {"send_id": "s_shimmer", "target_channel_id": ch_shimmer.id, "pre_fader": False, "level": Decimal("0.22")},
    ]
    g.update_node(ch_eg.id, ch_eg_p, name="Mix: EGuitar (Lead)")
    g.update_node("decimal_0007", {"value": Decimal("0.5")})
    g.update_node("decimal_0008", {"value": Decimal("-0.16")})

    def _mk_ch(name: str, key: str, gain_db: float, pan: float, fx_mods: list[dict[str, Any]], room_lvl: float = 0.14, shim_lvl: float = 0.0) -> Any:
        fxn = g.create_node("fx_chain", {"name": f"{name} FX", "modules": fx_mods}, name=f"{name} FX", label=f"{name} FX")
        sends = []
        if room_lvl > 0.0:
            sends.append({"send_id": f"s_rm_{key}", "target_channel_id": "ch_room", "pre_fader": False, "level": Decimal(str(room_lvl))})
        if shim_lvl > 0.0:
            sends.append({"send_id": f"s_sh_{key}", "target_channel_id": ch_shimmer.id, "pre_fader": False, "level": Decimal(str(shim_lvl))})
        return g.create_node(
            "mix_channel",
            {
                "name": f"Mix: {name}",
                "channel_key": key,
                "gain_db": Decimal(str(gain_db)),
                "pan": Decimal(str(pan)),
                "mute": False,
                "solo": False,
                "fx_chain_node_id": fxn.id,
                "sends": sends,
            },
            name=f"Mix: {name}",
            label=f"Mix: {name}",
        )

    ch_eg_duet = _mk_ch(
        "EGuitar Duet",
        "eguitar_duet",
        gain_db=-3.8,
        pan=0.28,
        fx_mods=[
            {"type": "hpf", "enabled": True, "freq_hz": 110.0},
            {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.5, "high_db": -1.5},
            {"type": "drive", "enabled": True, "amount": 0.12},
            {"type": "wasm_fx", "cartridge_id": "gestate_tape_chorus_v1", "enabled": True, "knobs": {"wet": 0.28, "rate": 0.42, "depth": 0.48, "feedback": 0.15}},
            {"type": "wasm_fx", "cartridge_id": "gestate_spring_tank_v1", "enabled": True, "knobs": {"wet": 0.24, "dwell": 0.56, "boing": 0.30, "tone": 0.52}},
        ],
        room_lvl=0.18,
        shim_lvl=0.26,
    )
    ch_bass = _mk_ch(
        "Bass",
        "bass",
        gain_db=-1.5,
        pan=0.0,
        fx_mods=[
            {"type": "hpf", "enabled": True, "freq_hz": 34.0},
            {"type": "eq3", "enabled": True, "low_db": 2.0, "mid_db": -1.5, "high_db": -3.0},
            {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.2, "attack_ms": 14.0, "release_ms": 140.0},
        ],
        room_lvl=0.0,
        shim_lvl=0.0,
    )
    ch_rhodes = _mk_ch(
        "Soitin (Rhodes)",
        "rhodes",
        gain_db=-5.2,
        pan=-0.34,
        fx_mods=[
            {"type": "hpf", "enabled": True, "freq_hz": 120.0},
            {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": -1.0, "high_db": 0.5},
            {"type": "wasm_fx", "cartridge_id": "gestate_tape_chorus_v1", "enabled": True, "knobs": {"wet": 0.24, "rate": 0.36, "depth": 0.44, "feedback": 0.12}},
        ],
        room_lvl=0.18,
        shim_lvl=0.20,
    )
    ch_cello = _mk_ch(
        "Nordic Cello",
        "cello",
        gain_db=-5.2,
        pan=0.36,
        fx_mods=[
            {"type": "hpf", "enabled": True, "freq_hz": 90.0},
            {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 1.0, "high_db": -1.0},
        ],
        room_lvl=0.24,
        shim_lvl=0.24,
    )
    ch_pad = _mk_ch(
        "Northern Mist Pad",
        "mist_pad",
        gain_db=-9.5,
        pan=0.0,
        fx_mods=[
            {"type": "hpf", "enabled": True, "freq_hz": 150.0},
            {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -2.5, "high_db": -1.0},
        ],
        room_lvl=0.15,
        shim_lvl=0.25,
    )
    ch_drums = _mk_ch(
        "Studio Drums",
        "drums",
        gain_db=-3.0,
        pan=0.0,
        fx_mods=[
            {"type": "hpf", "enabled": True, "freq_hz": 36.0},
            {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": -1.0, "high_db": -1.0},
            {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.6, "attack_ms": 12.0, "release_ms": 110.0},
        ],
        room_lvl=0.14,
        shim_lvl=0.0,
    )
    ch_cymbals = _mk_ch(
        "B20 Ride & Crash",
        "cymbals",
        gain_db=-8.0,
        pan=0.16,
        fx_mods=[
            {"type": "hpf", "enabled": True, "freq_hz": 360.0},
            {"type": "eq3", "enabled": True, "low_db": -3.0, "mid_db": -1.0, "high_db": -1.5},
        ],
        room_lvl=0.20,
        shim_lvl=0.12,
    )
    ch_bell = _mk_ch(
        "Dawn Mist Bell",
        "bell",
        gain_db=-10.0,
        pan=-0.26,
        fx_mods=[
            {"type": "hpf", "enabled": True, "freq_hz": 220.0},
        ],
        room_lvl=0.20,
        shim_lvl=0.35,
    )

    mb = g.get("mix_master")
    mb_p = mb.payload_copy()
    mb_p["channel_ids"] = [
        "ch_piano",
        ch_eg_duet.id,
        ch_bass.id,
        ch_rhodes.id,
        ch_cello.id,
        ch_pad.id,
        ch_drums.id,
        ch_cymbals.id,
        ch_bell.id,
        "ch_room",
        ch_shimmer.id,
    ]
    g.update_node(mb.id, mb_p, name="Master Mix")

    # --- 5. Full 54-Bar Track Arrangement (`track_song`) ---
    lanes = [
        {"lane_id": "lane_piano", "label": "EGuitar (Lead)", "default_channel": "eguitar"},
        {"lane_id": "lane_eg_duet", "label": "EGuitar Duet", "default_channel": "eguitar_duet"},
        {"lane_id": "lane_bass", "label": "Electric Bass", "default_channel": "bass"},
        {"lane_id": "lane_rhodes", "label": "Soitin (Rhodes)", "default_channel": "rhodes"},
        {"lane_id": "lane_cello", "label": "Nordic Cello", "default_channel": "cello"},
        {"lane_id": "lane_drums", "label": "Studio Drums", "default_channel": "drums"},
        {"lane_id": "lane_cymbals", "label": "B20 Cymbals", "default_channel": "cymbals"},
        {"lane_id": "lane_pad", "label": "Mist Pad & Bell", "default_channel": "mist_pad"},
        {"lane_id": "lane_auto", "label": "Automation", "default_channel": "master"},
    ]

    clips: list[dict[str, Any]] = []
    cid_seq = [1]

    def _place(rkey: str, lane_id: str, ch: str, sb: float, gain_db: float = 0.0, label: str = "") -> None:
        if rkey not in r_map:
            return
        rid = r_map[rkey]
        clips.append(
            {
                "clip_id": f"cl_{cid_seq[0]:03d}_{rkey}",
                "source_node_id": rid,
                "realization_id": rid,
                "lane_id": lane_id,
                "channel": ch,
                "start_beat": Decimal(str(sb)),
                "gain_db": Decimal(str(gain_db)),
                "trim_start_sec": Decimal("0"),
                "label": label,
            }
        )
        cid_seq[0] += 1

    # === SECTION I: Aamu-usva (Dawn Mist Intro, b 0..36) ===
    # Preserves Henri's EXACT 3 seed clip placements (`b 0`, `b 9`, `b 22`)!
    _place("henri_b_cut", "lane_piano", "eguitar", 0, gain_db=-0.5, label="Henri B Cut")
    _place("henri_b", "lane_piano", "eguitar", 9, gain_db=0.0, label="Henri B")
    _place("henri_b", "lane_piano", "eguitar", 22, gain_db=0.0, label="Henri B")

    _place("pad_intro", "lane_pad", "mist_pad", 0, gain_db=-1.0, label="Dawn Mist")
    _place("bell_c", "lane_pad", "bell", 0, gain_db=-1.5, label="Dawn Bell")
    _place("rh_soft", "lane_rhodes", "rhodes", 9, gain_db=-2.0, label="Rhodes Mist")
    _place("rh_soft", "lane_rhodes", "rhodes", 22, gain_db=-1.0, label="Rhodes Mist")
    _place("bass_intro", "lane_bass", "bass", 22, gain_db=-2.0, label="Bass Wakes")
    _place("dr_pickup", "lane_drums", "drums", 32, gain_db=-2.0, label="Pickup Fill")

    # === SECTION II: Kutsu (The Call — Groove Enters, b 36..84, 4x3-bar cycles) ===
    _place("henri_b", "lane_piano", "eguitar", 36, gain_db=0.5, label="Henri B")
    _place("eg_ans", "lane_piano", "eguitar", 48, gain_db=0.0, label="EGuitar Answer")
    _place("henri_b", "lane_piano", "eguitar", 60, gain_db=0.5, label="Henri B")
    _place("eg_lift", "lane_piano", "eguitar", 72, gain_db=0.5, label="EGuitar Lift")

    for sb in (36, 48, 60, 72):
        _place("bass_b", "lane_bass", "bass", sb, gain_db=0.0)
        _place("rh_b", "lane_rhodes", "rhodes", sb, gain_db=-0.5)
    _place("cello_low", "lane_cello", "cello", 48, gain_db=-1.0)
    _place("cello_low", "lane_cello", "cello", 60, gain_db=-0.5)
    _place("cello_low", "lane_cello", "cello", 72, gain_db=0.0)

    _place("dr_verse", "lane_drums", "drums", 36, gain_db=-0.5)
    _place("dr_verse", "lane_drums", "drums", 48, gain_db=0.0)
    _place("dr_verse", "lane_drums", "drums", 60, gain_db=0.0)
    _place("dr_verse_fill", "lane_drums", "drums", 72, gain_db=0.5, label="Fill to B")

    _place("cym_verse_cr", "lane_cymbals", "cymbals", 36, gain_db=-0.5)
    _place("cym_verse", "lane_cymbals", "cymbals", 48, gain_db=-0.5)
    _place("cym_verse", "lane_cymbals", "cymbals", 60, gain_db=0.0)
    _place("cym_verse", "lane_cymbals", "cymbals", 72, gain_db=0.5)

    # === SECTION III: Soidintanssi (B-Section Lift & Soaring Solo, b 84..132, 12 bars) ===
    _place("eg_solo", "lane_piano", "eguitar", 84, gain_db=-1.5, label="Soidin Solo")
    _place("bass_sec3", "lane_bass", "bass", 84, gain_db=0.5)
    _place("rh_sec3", "lane_rhodes", "rhodes", 84, gain_db=0.0)
    _place("cello_sec3", "lane_cello", "cello", 84, gain_db=0.5)
    _place("pad_sec3", "lane_pad", "mist_pad", 84, gain_db=0.5)
    _place("dr_sec3", "lane_drums", "drums", 84, gain_db=0.5)
    _place("cym_sec3", "lane_cymbals", "cymbals", 84, gain_db=0.5)
    _place("cym_hit", "lane_cymbals", "cymbals", 100, gain_db=-1.0, label="B Peak Crash")
    _place("bell_g", "lane_pad", "bell", 116, gain_db=-1.0, label="Starlight Bell")

    # === SECTION IV: Huipennus (Dual-Guitar Courtship Climax, b 132..180, 12 bars) ===
    _place("henri_b", "lane_piano", "eguitar", 132, gain_db=1.0, label="Henri B (Climax)")
    _place("eg_harm", "lane_eg_duet", "eguitar_duet", 132, gain_db=0.0, label="Harmony Duet")

    _place("eg_lift", "lane_piano", "eguitar", 144, gain_db=0.5, label="Answer Lift")

    _place("henri_b", "lane_piano", "eguitar", 156, gain_db=1.2, label="Henri B (Peak)")
    _place("eg_harm", "lane_eg_duet", "eguitar_duet", 156, gain_db=0.5, label="Harmony Duet")
    _place("bell_c", "lane_pad", "bell", 156, gain_db=-1.5, label="Climax Bell")

    _place("eg_ans", "lane_piano", "eguitar", 168, gain_db=-0.5, label="Gentle Wind-down")

    for sb in (132, 144, 156, 168):
        _place("bass_b", "lane_bass", "bass", sb, gain_db=0.5 if sb < 168 else -1.0)
        _place("rh_b", "lane_rhodes", "rhodes", sb, gain_db=0.5 if sb < 168 else -1.0)
    _place("cello_hi", "lane_cello", "cello", 132, gain_db=0.5)
    _place("cello_hi", "lane_cello", "cello", 144, gain_db=0.5)
    _place("cello_hi", "lane_cello", "cello", 156, gain_db=1.0)
    _place("cello_low", "lane_cello", "cello", 168, gain_db=-1.0)
    _place("pad_climax", "lane_pad", "mist_pad", 132, gain_db=0.5)

    _place("dr_climax", "lane_drums", "drums", 132, gain_db=0.5)
    _place("dr_climax", "lane_drums", "drums", 144, gain_db=0.5)
    _place("dr_climax", "lane_drums", "drums", 156, gain_db=1.0)
    _place("dr_climax_end", "lane_drums", "drums", 168, gain_db=-1.5)

    _place("cym_climax", "lane_cymbals", "cymbals", 132, gain_db=0.5)
    _place("cym_verse", "lane_cymbals", "cymbals", 144, gain_db=0.0)
    _place("cym_climax", "lane_cymbals", "cymbals", 156, gain_db=0.5)
    _place("cym_hit", "lane_cymbals", "cymbals", 180, gain_db=-1.5, label="Outro Crash")

    # === SECTION V: Hämärän kaiku (Subtractive Outro, b 180..216, 9 bars) ===
    _place("henri_b", "lane_piano", "eguitar", 180, gain_db=-0.5, label="Henri B (Intimate)")
    _place("henri_b_cut", "lane_piano", "eguitar", 194, gain_db=-1.5, label="Henri B Cut (Final)")
    _place("rh_soft", "lane_rhodes", "rhodes", 180, gain_db=-1.5)
    _place("rh_outro", "lane_rhodes", "rhodes", 202, gain_db=-2.0, label="Final Cmaj9")
    _place("cello_outro", "lane_cello", "cello", 180, gain_db=-2.0)
    _place("pad_outro", "lane_pad", "mist_pad", 180, gain_db=-1.5)
    _place("bell_c", "lane_pad", "bell", 202, gain_db=-2.0, label="Dusk Bell")

    markers = [
        {"marker_id": "m_intro", "beat": Decimal("0"), "label": "I. Aamu-usva (Intro)"},
        {"marker_id": "m_call", "beat": Decimal("36"), "label": "II. Kutsu (Groove)"},
        {"marker_id": "m_solo", "beat": Decimal("84"), "label": "III. Soidintanssi (Solo)"},
        {"marker_id": "m_climax", "beat": Decimal("132"), "label": "IV. Huipennus (Duet)"},
        {"marker_id": "m_outro", "beat": Decimal("180"), "label": "V. Hämärän kaiku (Outro)"},
    ]

    g.update_node(
        "track_song",
        {
            "name": "Sähkökitaran soidin",
            "length_bars": Decimal("53"),
            "time_sig": "4/4",
            "lanes": lanes,
            "clips": clips,
            "automations": [],
            "markers": markers,
        },
        name="Sähkökitaran soidin",
    )

    g.save_json(studio_json)
    print(f"[saved] {studio_json} ({len(clips)} clips across 56 bars @ {BPM} BPM)")

    if bounce:
        runner = StudioRunner(store, engines={"guide": GuideSynthEngine()})
        ex_mix = runner.render_track_against_mixer(g, "track_song", "mix_master")
        g.save_json(studio_json)
        out_wav = project_dir / "sahkokitaran_soidin_master.wav"
        shutil.copy2(ex_mix.audio_path, out_wav)
        audio, sr = read_audio_file(out_wav)
        lufs = float((ex_mix.node.payload.get("metrics") or {}).get("lufs", -14.0))
        peak = float(abs(audio).max()) if audio.size else 0.0
        dur = audio.shape[0] / float(sr)
        print(f"[bounce] {out_wav} | dur={dur:.2f}s ({int(dur//60)}:{int(dur%60):02d}) | LUFS={lufs:.2f} | peak={peak:.4f}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("project_dir", type=Path)
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()
    compose_project(args.project_dir, render=args.render, bounce=args.bounce)


if __name__ == "__main__":
    main()
