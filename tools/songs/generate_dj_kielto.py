#!/usr/bin/env python3
"""Generate *"DJ-kielto"* — a 64-bar (~2:02 @ 126 BPM, F# minor) ironic Finnish club-electro
anthem about joking you'll get a DJ ban even though you're not even a DJ!

Showcases:
  - Finnish SVS (`finnish_svs_v2` or `finnish_svs_v3` with continuous `vocal.loudness`,
    `vocal.effort`, and `vocal.breathiness` automation curves on the Whisper -> Belt Breakdown!)
  - Henri's own baritone vocal reference (`models/voices/henri_vocal.wav`)
  - Elektron-style `p_locks` on `gestate_acid_303_v1` (`cutoff`, `env_mod`) + `5/16` polymetric
    percussion accents (`WRK-072`)
  - Full 100% Gestate WASM club instrumentation:
      * `gestate_drums_v1`        — 126 BPM 4-on-the-floor club kick, crisp clap, 16th hats & rolls
      * `gestate_moog_sub_v1`     — Funky bouncy F# minor octave electro bass
      * `gestate_acid_303_v1`     — Cheeky Acid 303 squelch hook + deadpan outro solo squelch
      * `gestate_polysaw_v1`      — Wide syncopated club stabs carved strictly out of vocal register
      * `gestate_shaker_bells_v1` — Crisp 16th maracas & tambourine chorus lift
      * `gestate_stereopad_v1`    — Atmospheric breakdown shimmer pad
      * `gestate_choir_v1`        — Dramatic ironic cathedral choir backing the Final Chorus medal hook
      * `gestate_cymbal_plate_v1` — B20 bronze drop crashes

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/songs/generate_dj_kielto.py \
      ~/super-studio-projects/dj_kielto --render --bounce --svs-model finnish_svs_v2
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
from engine.finnish import align_lyrics_to_notes
from engine.protocol import AudioEngine, GuideSynthEngine
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from engine.svs_engine import FinnishSVSEngine
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("126")
KEY = "F# minor"
DEFAULT_SINGER = REPO_ROOT / "models" / "voices" / "henri_vocal.wav"


def _nt(sb: float, dur: float, pitch: int, vel: int = 96, **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    d.update(extra)
    return d


# ── Lyrics & Exact 1:1 Finnish Syllable-to-Note Vocal Melodies ────────────
# F# minor baritone sweet spot for henri_vocal.wav: C#3 (49) .. E4 (64).
# Every phrase is verified against `align_lyrics_to_notes` for exact 1:1 pairing.

VERSE1_LYRICS = (
    "En omista edes dekkii, en tiedä missä on kjuu\n"
    "mut kaverit jo nauraa, kohta ovi sulkeutuu\n"
    "sormi meni liian lähelle nuppia\n"
    "ja basso lähti kaataa pöydältä kuppia"
)


def _vocal_verse1_8bar() -> list[dict[str, Any]]:
    """54 syllables across 8 bars (F#m | D | E | C#m) x 2, cheeky bouncy delivery."""
    # Line 1 (15 syl): En o-mis-ta e-des dek-kii, en tie-dä mis-sä on kjuu  (bars 0..1)
    l1 = [
        (0.0, 0.35, 54, 90), (0.5, 0.35, 54, 88), (1.0, 0.35, 57, 94), (1.5, 0.35, 56, 88),
        (2.0, 0.35, 54, 92), (2.5, 0.35, 52, 88), (3.0, 0.45, 54, 102), (3.5, 0.45, 57, 98),
        (4.0, 0.35, 57, 92), (4.5, 0.35, 59, 98), (5.0, 0.35, 57, 92), (5.5, 0.35, 54, 90),
        (6.0, 0.35, 57, 94), (6.5, 0.35, 56, 88), (7.0, 0.85, 54, 104),
    ]
    # Line 2 (14 syl): mut ka-ve-rit jo nau-raa, koh-ta o-vi sul-keu-tuu  (bars 2..3)
    l2 = [
        (8.0, 0.35, 56, 90), (8.5, 0.35, 59, 96), (9.0, 0.35, 59, 92), (9.5, 0.35, 57, 90),
        (10.0, 0.35, 56, 92), (10.5, 0.60, 59, 104), (11.25, 0.60, 56, 98),
        (12.0, 0.40, 56, 96), (12.5, 0.40, 54, 92), (13.0, 0.40, 52, 90), (13.5, 0.40, 54, 92),
        (14.0, 0.45, 56, 98), (14.5, 0.50, 52, 96), (15.0, 0.85, 49, 102),
    ]
    # Line 3 (12 syl): sor-mi me-ni lii-an lä-hel-le nup-pi-a  (bars 4..5)
    l3 = [
        (16.0, 0.45, 54, 96), (16.5, 0.40, 54, 90), (17.0, 0.40, 57, 96), (17.5, 0.40, 56, 90),
        (18.0, 0.65, 59, 104), (18.75, 0.45, 57, 94), (20.0, 0.45, 57, 96), (20.5, 0.40, 56, 92),
        (21.0, 0.45, 54, 92), (21.5, 0.55, 57, 102), (22.25, 0.45, 54, 94), (22.75, 0.90, 54, 98),
    ]
    # Line 4 (13 syl): ja bas-so läh-ti kaa-taa pöy-däl-tä kup-pi-a  (bars 6..7)
    l4 = [
        (24.0, 0.35, 52, 90), (24.5, 0.45, 56, 100), (25.0, 0.40, 56, 92), (25.5, 0.45, 59, 98),
        (26.0, 0.40, 57, 92), (26.5, 0.65, 59, 104), (27.25, 0.55, 56, 96),
        (28.0, 0.45, 56, 98), (28.5, 0.40, 54, 92), (29.0, 0.40, 52, 90),
        (29.5, 0.55, 56, 102), (30.25, 0.45, 52, 94), (30.75, 0.95, 49, 100),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (l1 + l2 + l3 + l4)]


PRECHORUS_LYRICS = (
    "Älä koske piuhaan\n"
    "näpit irti mikserist\n"
    "mut kun rytmi kutsuu mua\n"
    "kohtalo on päätetty"
)


def _vocal_prechorus_4bar() -> list[dict[str, Any]]:
    """28 syllables across 4 bars (Bm | C#m | D | C#7), roomy punchy build into Chorus drop."""
    # Bar 0 (6 syl): Ä-lä kos-ke piu-haan
    b0 = [
        (0.0, 0.50, 59, 98), (0.6, 0.45, 57, 94), (1.15, 0.50, 59, 102), (1.75, 0.45, 54, 94),
        (2.35, 0.65, 61, 106), (3.1, 0.70, 59, 102),
    ]
    # Bar 1 (7 syl): nä-pit ir-ti mik-se-rist
    b1 = [
        (4.0, 0.45, 56, 98), (4.5, 0.45, 59, 100), (5.05, 0.45, 61, 104), (5.6, 0.45, 59, 98),
        (6.15, 0.45, 56, 100), (6.65, 0.45, 59, 102), (7.15, 0.70, 61, 106),
    ]
    # Bar 2 (8 syl): mut kun ryt-mi kut-suu mu-a
    b2 = [
        (8.0, 0.40, 57, 100), (8.45, 0.40, 59, 102), (8.9, 0.45, 62, 110), (9.4, 0.45, 61, 104),
        (9.9, 0.50, 62, 112), (10.45, 0.50, 61, 108), (11.0, 0.40, 59, 106), (11.45, 0.45, 57, 104),
    ]
    # Bar 3 (7 syl): koh-ta-lo on pää-tet-ty  (beat 3.5 stop -> huge chorus pickup!)
    b3 = [
        (12.0, 0.45, 61, 110), (12.5, 0.40, 59, 104), (13.0, 0.40, 56, 102), (13.5, 0.40, 59, 108),
        (14.0, 0.50, 61, 118), (14.55, 0.40, 61, 116), (15.0, 0.80, 61, 120),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (b0 + b1 + b2 + b3)]


CHORUS_LYRICS = (
    "Vielä joku ilta mä saan dee jii kiellon\n"
    "vaikken ole edes dee jii\n"
    "kultakehyksissä seinälle roikkumaan\n"
    "mä kannan sitä kuin mitalia"
)


def _vocal_chorus_8bar() -> list[dict[str, Any]]:
    """42 syllables across 8 bars (F#m | D | E | C#m) x 2 — THE ANTHEMIC CLUB HOOK!"""
    # Line 1 (12 syl): Vie-lä jo-ku il-ta mä saan | dee jii kiel-lon  (bars 0..1)
    l1 = [
        (0.0, 0.38, 57, 104), (0.45, 0.38, 57, 100), (0.9, 0.38, 59, 104), (1.35, 0.38, 57, 100),
        (1.8, 0.45, 61, 108), (2.3, 0.40, 59, 104), (2.75, 0.40, 57, 106), (3.2, 0.65, 61, 114),
        (4.0, 0.85, 62, 122), (5.0, 0.85, 61, 120), (6.0, 0.85, 59, 118), (7.0, 0.85, 57, 114),
    ]
    # Line 2 (8 syl): vaik-ken o-le e-des dee jii  (bars 2..3, catchy syncopation + 303 answer!)
    l2 = [
        (8.0, 0.45, 59, 110), (8.55, 0.45, 56, 104), (9.1, 0.45, 59, 110), (9.65, 0.40, 56, 104),
        (10.15, 0.45, 59, 112), (10.7, 0.45, 61, 114), (11.25, 0.85, 59, 120), (12.25, 1.35, 56, 118),
    ]
    # Line 3 (12 syl): kul-ta-ke-hyk-sis-sä sei-näl-le roik-ku-maan  (bars 4..5)
    l3 = [
        (16.0, 0.40, 57, 106), (16.45, 0.40, 57, 102), (16.9, 0.40, 59, 106), (17.35, 0.40, 57, 104),
        (17.8, 0.45, 61, 110), (18.3, 0.45, 59, 106), (19.0, 0.45, 61, 112), (19.5, 0.45, 62, 116),
        (20.0, 0.45, 61, 114), (20.55, 0.55, 62, 118), (21.2, 0.55, 61, 114), (21.85, 1.35, 57, 116),
    ]
    # Line 4 (10 syl): mä kan-nan si-tä kuin | mi-ta-li-a  (bars 6..7 — TRIUMPHANT MEDAL HOOK!)
    l4 = [
        (24.0, 0.42, 59, 110), (24.5, 0.60, 64, 124), (25.2, 0.55, 62, 118), (25.85, 0.45, 61, 114),
        (26.4, 0.45, 59, 112), (26.95, 0.65, 61, 118), (28.0, 0.60, 61, 122), (28.75, 0.60, 59, 120),
        (29.5, 0.65, 56, 116), (30.25, 1.45, 54, 120),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (l1 + l2 + l3 + l4)]


VERSE2_LYRICS = (
    "Ne painaa mun naaman jo kopin oveen\n"
    "punaisella rastilla varoitukseks\n"
    "ei kuulokkeita, ei savukonetta\n"
    "oon vaan tyyppi joka vitsaili liikaa"
)


def _vocal_verse2_8bar() -> list[dict[str, Any]]:
    """44 syllables across 8 bars (11 per 2-bar line), rhythmic swagger."""
    # Line 1 (11 syl): Ne pai-naa mun naa-man jo ko-pin o-veen
    l1 = [
        (0.0, 0.40, 54, 92), (0.5, 0.55, 57, 100), (1.15, 0.45, 57, 94), (1.75, 0.40, 54, 92),
        (2.25, 0.60, 59, 104), (3.0, 0.50, 57, 96), (3.6, 0.35, 54, 92),
        (4.0, 0.50, 57, 98), (4.6, 0.50, 56, 94), (5.25, 0.60, 54, 96), (6.0, 1.15, 57, 102),
    ]
    # Line 2 (11 syl): pu-nai-sel-la ras-til-la va-roi-tuk-seks
    l2 = [
        (8.0, 0.40, 56, 94), (8.5, 0.45, 59, 100), (9.0, 0.40, 59, 94), (9.5, 0.40, 57, 92),
        (10.0, 0.50, 59, 102), (10.6, 0.45, 56, 94), (11.15, 0.45, 56, 94),
        (12.0, 0.45, 56, 98), (12.5, 0.50, 54, 94), (13.1, 0.50, 52, 94), (13.75, 1.10, 49, 100),
    ]
    # Line 3 (11 syl): ei kuu-lok-kei-ta, ei sa-vu-ko-net-ta
    l3 = [
        (16.0, 0.45, 54, 96), (16.5, 0.55, 57, 102), (17.15, 0.45, 56, 94), (17.75, 0.50, 59, 102),
        (18.4, 0.55, 57, 96), (19.5, 0.45, 54, 94),
        (20.0, 0.45, 57, 98), (20.5, 0.45, 56, 94), (21.0, 0.45, 54, 92), (21.5, 0.55, 57, 100),
        (22.25, 0.95, 54, 98),
    ]
    # Line 4 (11 syl): oon vaan tyyp-pi jo-ka vit-sai-li lii-kaa
    l4 = [
        (24.0, 0.45, 56, 96), (24.5, 0.50, 59, 102), (25.1, 0.55, 61, 106), (25.75, 0.45, 59, 98),
        (26.35, 0.45, 56, 94), (26.9, 0.45, 59, 100),
        (28.0, 0.45, 56, 98), (28.5, 0.55, 54, 96), (29.15, 0.45, 52, 94), (29.75, 0.65, 56, 104),
        (30.5, 1.00, 49, 100),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (l1 + l2 + l3 + l4)]


BREAKDOWN_LYRICS = (
    "En ole dee jii, en koskaan ollutkaan\n"
    "silti mun nimi on jo listalla\n"
    "pistäkää leima heti paperiin\n"
    "mä saan dee jii kiellon ja hymyilen"
)


def _vocal_breakdown_8bar() -> list[dict[str, Any]]:
    """41 syllables across 8 bars — SVS v3 WHISPER (bars 0..3) -> FULL BELT (bars 4..7)!"""
    # Bars 0..1 (11 syl, soft whisper): En o-le dee jii, en kos-kaan ol-lut-kaan
    l1 = [
        (0.0, 0.50, 54, 68), (0.6, 0.45, 54, 66), (1.1, 0.45, 52, 64),
        (1.75, 0.85, 54, 72), (2.75, 0.90, 52, 70),
        (4.0, 0.45, 50, 68), (4.5, 0.65, 54, 74), (5.25, 0.65, 54, 72),
        (6.0, 0.50, 52, 70), (6.6, 0.50, 50, 68), (7.2, 0.70, 50, 72),
    ]
    # Bars 2..3 (10 syl, intimate creeping up): sil-ti mun ni-mi on jo lis-tal-la
    l2 = [
        (8.0, 0.55, 54, 78), (8.65, 0.50, 54, 76), (9.25, 0.50, 57, 80),
        (9.85, 0.50, 59, 84), (10.45, 0.50, 57, 80), (11.0, 0.50, 54, 78),
        (11.6, 0.40, 56, 82), (12.25, 0.70, 56, 88), (13.1, 0.65, 54, 86), (13.9, 1.35, 52, 86),
    ]
    # Bars 4..5 (10 syl, rising belt!): pis-tä-kää lei-ma he-ti pa-pe-riin
    l3 = [
        (16.0, 0.50, 57, 102), (16.55, 0.45, 57, 100), (17.05, 0.65, 59, 108),
        (17.85, 0.75, 62, 114), (18.75, 0.65, 61, 110),
        (20.0, 0.50, 59, 108), (20.55, 0.50, 61, 112), (21.15, 0.55, 62, 116),
        (21.8, 0.55, 61, 114), (22.45, 1.25, 64, 120),
    ]
    # Bars 6..7 (10 syl, MAXIMUM BELT into Final Chorus!): mä saan dee jii kiel-lon ja hy-myi-len
    l4 = [
        (24.0, 0.45, 61, 114), (24.5, 0.70, 64, 124), (25.35, 0.85, 64, 126),
        (26.35, 0.85, 62, 124), (27.35, 0.60, 61, 122), (28.0, 0.65, 61, 122),
        (28.75, 0.45, 59, 116), (29.25, 0.55, 61, 120), (29.9, 0.65, 61, 122),
        (30.65, 1.20, 61, 126),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (l1 + l2 + l3 + l4)]


OUTRO_LYRICS = "enkä ole edes dee jii"


def _vocal_outro_4bar() -> list[dict[str, Any]]:
    """8 syllables, dry deadpan punchline right before the final solo 303 squelch."""
    # Beats 4.5 .. 9.8: en-kä o-le e-des dee jii
    raw = [
        (4.5, 0.45, 54, 82), (5.0, 0.45, 54, 78), (5.5, 0.45, 52, 78), (6.0, 0.45, 52, 76),
        (6.5, 0.45, 52, 78), (7.0, 0.45, 50, 76), (7.6, 0.85, 52, 84), (8.6, 1.20, 49, 86),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in raw]


# ── Club Instrumentation (126 BPM, F# minor: F#m | D | E | C#m) ───────────

def _drums_intro_4bar() -> list[dict[str, Any]]:
    """4-bar tight club intro: kick + offbeat open hat + snare pickup on bar 4."""
    out: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        for beat in range(4):
            out.append(_nt(b + beat, 0.25, 36, 118))  # Punchy club kick
            out.append(_nt(b + beat + 0.5, 0.20, 46 if bar >= 2 else 42, 86 if bar >= 2 else 74))
            if bar >= 1 and beat in (1, 3):
                out.append(_nt(b + beat, 0.20, 39, 102))  # Crisp club handclap
        if bar == 3:
            for s in (3.0, 3.25, 3.5, 3.75):
                out.append(_nt(b + s, 0.16, 38, 92 + int((s - 3.0) * 32)))
    return out


def _drums_verse_8bar(*, polymetric_rim: bool = False) -> list[dict[str, Any]]:
    """8-bar tight club groove with crisp 16th hats + optional 5/16 polymetric rimshot (WRK-072)."""
    out: list[dict[str, Any]] = []
    for bar in range(8):
        b = bar * 4.0
        for beat in range(4):
            out.append(_nt(b + beat, 0.25, 36, 120))
            if beat in (1, 3):
                out.append(_nt(b + beat, 0.22, 39, 108))  # Clap on 2 & 4
                out.append(_nt(b + beat, 0.18, 38, 72))   # Snare body layer
        for step in range(16):
            t = b + step * 0.25
            if step % 4 == 2:
                out.append(_nt(t, 0.22, 46, 86))          # Offbeat open hat
            elif step % 2 == 0:
                out.append(_nt(t, 0.14, 42, 68))          # Tight closed hat
            elif step in (7, 15):
                out.append(_nt(t, 0.12, 42, 58))          # Ghost 16th bounce
        if bar == 7:
            out.append(_nt(b + 3.5, 0.18, 38, 96))
            out.append(_nt(b + 3.75, 0.18, 38, 108))
    if polymetric_rim:
        # 5-step polymetric rimshot (MIDI 37) every 1.25 beats across 8 bars!
        step_idx = 0
        while step_idx * 1.25 < 31.5:
            out.append(_nt(step_idx * 1.25, 0.15, 37, 88 if step_idx % 2 == 0 else 72))
            step_idx += 1
    return out


def _drums_prechorus_4bar() -> list[dict[str, Any]]:
    """4-bar driving pre-chorus build with hard stop on beat 15.0 for vocal drop!"""
    out: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        for beat in range(4):
            if bar == 3 and beat >= 3:
                continue  # Dramatic silence before Chorus drop!
            out.append(_nt(b + beat, 0.24, 36, 122))
            if beat in (1, 3):
                out.append(_nt(b + beat, 0.20, 39, 110))
            out.append(_nt(b + beat + 0.5, 0.18, 46, 90))
        if bar == 2:
            for i in range(8):
                out.append(_nt(b + i * 0.5, 0.18, 38, 74 + i * 4))
        elif bar == 3:
            for i in range(12):
                out.append(_nt(b + i * 0.25, 0.15, 38, 86 + i * 3))
    return out


def _drums_chorus_8bar() -> list[dict[str, Any]]:
    """8-bar massive club chorus drums with syncopated kick pickups & crisp snare/clap."""
    out: list[dict[str, Any]] = []
    for bar in range(8):
        b = bar * 4.0
        for beat in range(4):
            out.append(_nt(b + beat, 0.25, 36, 126))
            if beat in (1, 3):
                out.append(_nt(b + beat, 0.22, 39, 118))
                out.append(_nt(b + beat, 0.20, 38, 92))
        if bar % 2 == 1:
            out.append(_nt(b + 3.75, 0.20, 36, 104))  # Club kick pickup
        for step in range(16):
            t = b + step * 0.25
            if step % 4 == 2:
                out.append(_nt(t, 0.24, 46, 96))
            else:
                out.append(_nt(t, 0.12, 42, 74 if step % 2 == 0 else 58))
        if bar == 7:
            for i, p in enumerate((48, 47, 45, 43)):
                out.append(_nt(b + 3.0 + i * 0.25, 0.20, p, 102 + i * 5))
    return out


def _drums_breakdown_build_4bar() -> list[dict[str, Any]]:
    """Bars 49..52 (second half of Breakdown): classic club snare roll launching Final Chorus."""
    out: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        if bar < 2:
            for beat in range(4):
                out.append(_nt(b + beat, 0.24, 36, 106 + bar * 8))
                out.append(_nt(b + beat, 0.18, 38, 72 + bar * 10 + beat * 3))
        elif bar == 2:
            for i in range(8):
                out.append(_nt(b + i * 0.5, 0.18, 38, 88 + i * 4))
                if i % 2 == 0:
                    out.append(_nt(b + i * 0.5, 0.22, 36, 118))
        else:
            for i in range(12):
                out.append(_nt(b + i * 0.25, 0.14, 38, 98 + i * 2))
            # Beat 15.0 silence -> beat 15.5 clap pickup!
            out.append(_nt(b + 3.5, 0.22, 39, 124))
    return out


def _drums_outro_4bar() -> list[dict[str, Any]]:
    """Minimal ticking closed hat for bars 1..2, silence for deadpan punchline, final clap on bar 4."""
    out: list[dict[str, Any]] = []
    for bar in range(2):
        b = bar * 4.0
        out.append(_nt(b + 0.0, 0.22, 36, 98 - bar * 18))
        for step in (0, 2, 4, 6, 8, 10, 12, 14):
            out.append(_nt(b + step * 0.25, 0.12, 42, 64 - bar * 12))
    out.append(_nt(14.0, 0.25, 39, 108))  # Cheeky rim/clap punctuation right after 303 squelch!
    return out


def _moog_bass_8bar(*, energetic: bool = False) -> list[dict[str, Any]]:
    """Funky bouncy F# minor octave club bassline (`F#m | D | E | C#m` x 2)."""
    roots = [42, 38, 40, 37, 42, 38, 40, 37]  # F#2, D2, E2, C#2
    out: list[dict[str, Any]] = []
    for bar, r in enumerate(roots):
        b = bar * 4.0
        if energetic:
            # Driving octave-pumping French-electro groove
            pat = [
                (0.0, 0.35, r, 118), (0.5, 0.35, r + 12, 104), (1.0, 0.35, r, 112), (1.5, 0.35, r + 12, 100),
                (2.0, 0.35, r, 116), (2.5, 0.35, r + 12, 106), (3.0, 0.35, r, 112), (3.5, 0.35, r + 7, 102),
            ]
        else:
            # Tighter syncopated verse groove leaving pocket for vocals
            pat = [
                (0.0, 0.45, r, 112), (0.75, 0.30, r + 12, 92), (1.5, 0.35, r, 106),
                (2.0, 0.45, r, 110), (2.75, 0.30, r + 12, 94), (3.5, 0.35, r + 7, 98),
            ]
        for off, dur, p, v in pat:
            out.append(_nt(b + off, dur, p, v))
    return out


def _moog_bass_prechorus_4bar() -> list[dict[str, Any]]:
    """Pumping 8th-note bass over `Bm | C#m | D | C#7`, stops cleanly at beat 15.0."""
    roots = [35, 37, 38, 37]  # B1, C#2, D2, C#2
    out: list[dict[str, Any]] = []
    for bar, r in enumerate(roots):
        b = bar * 4.0
        steps = 6 if bar == 3 else 8
        for i in range(steps):
            out.append(_nt(b + i * 0.5, 0.35, r if i % 2 == 0 else r + 12, 112 if i % 2 == 0 else 94))
    return out


def _acid_303_hook_8bar(*, hot: bool = False) -> list[dict[str, Any]]:
    """Cheeky Acid 303 squelch hook with Elektron `p_locks` (`cutoff`, `env_mod`)!"""
    roots = [42, 38, 40, 37, 42, 38, 40, 37]
    out: list[dict[str, Any]] = []
    for bar, r in enumerate(roots):
        b = bar * 4.0
        # Leave space on beat 0 for vocal downbeats, squelch on syncopated offbeats & bar endings!
        seq = [
            (0.5, 0.25, r + 12, 102, 0.48, 0.72),
            (1.25, 0.25, r + 15, 96, 0.56, 0.78),
            (1.75, 0.25, r + 12, 108, 0.68 if hot else 0.52, 0.84),
            (2.5, 0.25, r + 19, 112, 0.74 if hot else 0.58, 0.86),
            (3.0, 0.25, r + 15, 98, 0.54, 0.72),
            (3.5, 0.35, r + 12, 116, 0.82 if hot else 0.64, 0.90),
        ]
        for off, dur, p, v, cut, env in seq:
            out.append(_nt(b + off, dur, p, v, p_locks={"cutoff": cut, "env_mod": env}))
    return out


def _acid_303_solo_4bar() -> list[dict[str, Any]]:
    """4-bar cheeky Acid 303 instrumental turnaround riff (`F#m | D | E | C#m`)."""
    blocks = [
        (0, [42, 54, 42, 57, 42, 54, 59, 57]),
        (1, [38, 50, 38, 54, 38, 50, 57, 54]),
        (2, [40, 52, 40, 56, 40, 52, 59, 56]),
        (3, [37, 49, 37, 52, 49, 56, 54, 49]),
    ]
    out: list[dict[str, Any]] = []
    for bar, pitches in blocks:
        b = bar * 4.0
        for i, p in enumerate(pitches):
            cut = 0.45 + 0.06 * i
            out.append(_nt(b + i * 0.5, 0.30, p, 108 if i % 2 == 1 else 96, p_locks={"cutoff": round(cut, 2), "env_mod": 0.84}))
    return out


def _acid_303_outro_punchline_4bar() -> list[dict[str, Any]]:
    """ONE cheeky solo Acid 303 squelch right after `...enkä ole edes dee jii.`!"""
    return [
        _nt(12.0, 0.30, 42, 114, p_locks={"cutoff": 0.42, "env_mod": 0.82}),
        _nt(12.35, 0.35, 54, 122, p_locks={"cutoff": 0.78, "env_mod": 0.94}),
        _nt(12.75, 0.25, 57, 118, p_locks={"cutoff": 0.86, "env_mod": 0.94}),
        _nt(13.05, 0.65, 42, 116, p_locks={"cutoff": 0.34, "env_mod": 0.76}),
    ]


def _polysaw_stabs_8bar(*, sparse: bool = False) -> list[dict[str, Any]]:
    """Syncopated wide club Polysaw stabs pitched high (`F#4..E5`) so vocal baritone stays crystal clear!"""
    chords = [
        [66, 69, 73],  # F#m (F#4, A4, C#5)
        [66, 69, 74],  # D   (F#4, A4, D5)
        [68, 71, 76],  # E   (G#4, B4, E5)
        [68, 73, 76],  # C#m (G#4, C#5, E5)
    ] * 2
    out: list[dict[str, Any]] = []
    for bar, ch in enumerate(chords):
        b = bar * 4.0
        hits = [(1.5, 0.30, 80), (3.5, 0.30, 84)] if sparse else [
            (0.5, 0.28, 92), (1.5, 0.28, 96), (2.75, 0.25, 88), (3.5, 0.32, 98),
        ]
        for off, dur, vel in hits:
            for p in ch:
                out.append(_nt(b + off, dur, p, vel))
    return out


def _shaker_chorus_8bar() -> list[dict[str, Any]]:
    """Crisp 16th maracas (70/71) + offbeat tambourine (54/55) club chorus lift."""
    out: list[dict[str, Any]] = []
    for bar in range(8):
        b = bar * 4.0
        for step in range(16):
            p = 70 if step % 2 == 0 else 71
            v = 96 if step % 4 == 2 else (82 if step % 4 == 0 else 64)
            out.append(_nt(b + step * 0.25, 0.16, p, v))
        out.append(_nt(b + 1.0, 0.30, 54, 102))
        out.append(_nt(b + 3.0, 0.30, 54, 106))
    return out


def _pad_breakdown_8bar() -> list[dict[str, Any]]:
    """Lush atmospheric Breakdown stereo pad (`F#m | D | Bm | C#m | D | E | F#m | C#7`)."""
    chords = [
        [54, 61, 66, 69],  # F#m
        [50, 57, 62, 66],  # D
        [59, 62, 66, 71],  # Bm
        [56, 61, 64, 68],  # C#m
        [50, 57, 62, 66],  # D
        [52, 59, 64, 68],  # E
        [54, 61, 66, 69],  # F#m
        [56, 61, 65, 68],  # C#7
    ]
    out: list[dict[str, Any]] = []
    for bar, ch in enumerate(chords):
        vel = 72 + bar * 4
        for p in ch:
            out.append(_nt(bar * 4.0, 3.85, p, vel))
    return out


def _choir_final_chorus_8bar() -> list[dict[str, Any]]:
    """Ironic heroic cathedral choir swelling behind `"mä kannan sitä kuin mitalia!"` in Final Chorus."""
    chords = [
        (0, [66, 69, 73]),  # F#m
        (1, [66, 69, 74]),  # D
        (2, [68, 71, 76]),  # E
        (3, [68, 73, 76]),  # C#m
        (4, [66, 69, 73]),  # F#m
        (5, [66, 69, 74]),  # D
        (6, [68, 71, 76]),  # E
        (7, [66, 69, 73]),  # F#m resolution
    ]
    out: list[dict[str, Any]] = []
    for bar, ch in chords:
        vel = 84 if bar < 4 else 102
        for p in ch:
            out.append(_nt(bar * 4.0, 3.8, p, vel))
    return out


def _cymbals_8bar() -> list[dict[str, Any]]:
    """B20 bronze crash hits on Chorus drop downbeats (bar 0 and bar 4)."""
    return [
        _nt(0.0, 0.6, 49, 118),
        _nt(16.0, 0.6, 57, 108),
    ]


def _verify_all_vocal_alignments() -> None:
    """Fail-fast check: every Finnish vocal phrase must align 1:1 with zero mismatch warnings."""
    checks = [
        ("Verse 1", _vocal_verse1_8bar(), VERSE1_LYRICS),
        ("Pre-Chorus", _vocal_prechorus_4bar(), PRECHORUS_LYRICS),
        ("Chorus", _vocal_chorus_8bar(), CHORUS_LYRICS),
        ("Verse 2", _vocal_verse2_8bar(), VERSE2_LYRICS),
        ("Breakdown", _vocal_breakdown_8bar(), BREAKDOWN_LYRICS),
        ("Outro", _vocal_outro_4bar(), OUTRO_LYRICS),
    ]
    for label, notes, lyrics in checks:
        rep = align_lyrics_to_notes(lyrics, notes)
        if rep.warnings or len(rep.pairs) != len(notes):
            raise RuntimeError(
                f"Vocal alignment mismatch in {label}: notes={len(notes)}, pairs={len(rep.pairs)}, warnings={rep.warnings}"
            )
        print(f"[dj_kielto] Verified 1:1 Finnish alignment: {label:<12} ({len(notes)} syllables == {len(rep.pairs)} notes)")


def build_dj_kielto(
    out_dir: Path,
    *,
    render: bool = True,
    bounce: bool = True,
    svs_model: str = "finnish_svs_v2",
    singer_ref: Path = DEFAULT_SINGER,
) -> dict[str, Any]:
    _verify_all_vocal_alignments()
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    blob_dir = out_dir / "blobs"
    blob_dir.mkdir(exist_ok=True)

    g = ProvenanceGraph()
    store = AudioBlobStore(blob_dir)
    engines: dict[str, AudioEngine] = {"guide_synth": GuideSynthEngine()}
    if render:
        engines["wasm_synth"] = WasmSynthEngine()
        engines["finnish_svs"] = FinnishSVSEngine()
    runner = StudioRunner(store, engines)

    g.create_node(
        "song_map",
        {
            "bpm": BPM,
            "time_sig": "4/4",
            "key": KEY,
            "sections": [
                {"name": "Intro", "bars": 4},
                {"name": "Verse 1", "bars": 8},
                {"name": "Pre-Chorus", "bars": 4},
                {"name": "Chorus 1", "bars": 8},
                {"name": "Acid Turnaround", "bars": 4},
                {"name": "Verse 2", "bars": 8},
                {"name": "Chorus 2", "bars": 8},
                {"name": "Breakdown (Whisper->Belt)", "bars": 8},
                {"name": "Final Chorus", "bars": 8},
                {"name": "Deadpan Outro", "bars": 4},
            ],
        },
        node_id="song_map",
        name="DJ-kielto (126 BPM F#m)",
    )

    # ── Voices ───────────────────────────────────────────────────────────
    def mk_wasm(vid: str, name: str, cart: str, knobs: dict[str, float], desc: str, tail_sec: float = 1.6) -> str:
        return g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": desc,
                "engine_id": "wasm_synth" if render else "guide_synth",
                "model_ref": cart,
                "default_params": {"cartridge_id": cart, "tail_sec": tail_sec, **knobs},
            },
            node_id=vid,
            name=name,
        ).id

    v_drums = mk_wasm("v_drums", "Club 126 Drums", "gestate_drums_v1", {"punch": 0.72, "tone": 0.62, "room_mix": 0.14}, "Punchy 126 BPM club kit", tail_sec=1.0)
    v_bass = mk_wasm("v_bass", "Electro Moog Bass", "gestate_moog_sub_v1", {"wave": 0.74, "fat": 0.64, "cutoff": 0.50, "resonance": 0.34, "env_mod": 0.56, "shape": 0.44}, "Bouncy F#m electro bass", tail_sec=1.0)
    v_acid = mk_wasm("v_acid", "Acid 303 Squelch", "gestate_acid_303_v1", {"wave": 0.12, "cutoff": 0.46, "resonance": 0.82, "env_mod": 0.80, "decay_knob": 0.40, "drive_knob": 0.52}, "Cheeky club 303 acid hook", tail_sec=1.2)
    v_poly = mk_wasm("v_polysaw", "Club Polysaw Stabs", "gestate_polysaw_v1", {"cutoff": 0.60, "resonance": 0.46, "detune": 0.42, "drive_amt": 0.18}, "Wide high club stabs", tail_sec=1.2)
    v_shaker = mk_wasm("v_shaker", "Club Percussion", "gestate_shaker_bells_v1", {"shimmer": 0.66, "shake": 0.62, "body": 0.50, "room": 0.18}, "16th maracas & tambourine", tail_sec=0.8)
    v_pad = mk_wasm("v_pad", "Breakdown Pad", "gestate_stereopad_v1", {"brightness": 0.46, "detune_amt": 0.48, "spread_amt": 0.68, "reverb_mix": 0.44}, "Atmospheric breakdown pad", tail_sec=3.0)
    v_choir = mk_wasm("v_choir", "Medal Choir", "gestate_choir_v1", {"vowel": 0.68, "tract": 0.46, "ensemble": 0.66, "breath": 0.22, "vibrato": 0.38, "hall": 0.50}, "Ironic heroic medal backing choir", tail_sec=2.6)
    v_cym = mk_wasm("v_cym", "B20 Drop Crash", "gestate_cymbal_plate_v1", {"plate_bright": 0.64, "turbulence": 0.62, "decay_knob": 0.70}, "Drop crashes", tail_sec=2.8)

    ref_str = str(singer_ref.resolve()) if singer_ref.is_file() else ""
    is_v3 = "v3" in svs_model

    def mk_vocal_voice(vid: str, name: str, *, loudness: float | None = None, effort: float | None = None, breathiness: float | None = None, gesture: bool = False) -> str:
        dp: dict[str, Any] = {
            "steps": 24,
            "guidance_scale": 1.65,
            "expression_mode": "flow",
            "expression_strength": 0.35,
            "tail_sec": 0.7,
        }
        if is_v3:
            if loudness is not None:
                dp["vocal_loudness"] = loudness
            if effort is not None:
                dp["vocal_effort"] = effort
            if breathiness is not None:
                dp["vocal_breathiness"] = breathiness
            if gesture:
                dp["vocal_gesture"] = True
        return g.create_node(
            "voice",
            {
                "name": name,
                "role": "vocal",
                "caption": "cheeky Finnish baritone club-electro lead vocal, crystal clear diction",
                "engine_id": "finnish_svs" if render else "guide_synth",
                "model_ref": svs_model if render else "default",
                "reference_audio_path": ref_str,
                "default_params": dp,
            },
            node_id=vid,
            name=name,
        ).id

    v_vox_verse = mk_vocal_voice("v_vox_verse", f"Henri Lead — Verse ({svs_model})", loudness=0.62, effort=0.58, breathiness=0.06, gesture=True)
    v_vox_chorus = mk_vocal_voice("v_vox_chorus", f"Henri Lead — Chorus Belt ({svs_model})", loudness=0.92, effort=0.92, breathiness=0.02, gesture=True)
    v_vox_break = mk_vocal_voice("v_vox_break", f"Henri Lead — Breakdown Curve ({svs_model})")
    v_vox_outro = mk_vocal_voice("v_vox_outro", f"Henri Lead — Deadpan Outro ({svs_model})", loudness=0.42, effort=0.45, breathiness=0.28)

    # ── Phrases ──────────────────────────────────────────────────────────
    def mk_ph(
        pid: str,
        name: str,
        bars: int,
        notes: list[dict[str, Any]],
        *,
        lyrics: str = "",
        automations: list[dict[str, Any]] | None = None,
    ) -> str:
        payload: dict[str, Any] = {"name": name, "length_bars": bars, "notes": notes}
        if lyrics:
            lyr_n = g.create_node("text", {"value": lyrics, "language": "fi", "role": "lyrics"}, name=f"Lyrics: {name}")
            payload["lyrics_node_id"] = lyr_n.id
            payload["language"] = "fi"
        if automations:
            payload["automations"] = automations
        return g.create_node("phrase", payload, node_id=pid, name=name).id

    # Vocal phrases — Breakdown carries canonical WRK-013 continuous Whisper -> Belt curve nodes!
    def mk_curve(cid: str, target: str, points: list[tuple[float, float]]) -> dict[str, Any]:
        cn = g.create_node(
            "curve",
            {
                "name": f"Breakdown {target}",
                "unit": "norm",
                "points": [{"beat": b, "value": v} for b, v in points],
            },
            node_id=cid,
            name=f"Breakdown {target}",
        )
        return {"param": target, "curve_node_id": cn.id}

    breakdown_curves = [
        mk_curve("c_br_loud", "vocal.loudness", [(0.0, 0.24), (8.0, 0.34), (15.5, 0.48), (16.0, 0.74), (24.0, 0.92), (31.5, 0.96)]),
        mk_curve("c_br_eff", "vocal.effort", [(0.0, 0.22), (8.0, 0.32), (15.5, 0.48), (16.0, 0.72), (24.0, 0.92), (31.5, 0.96)]),
        mk_curve("c_br_brth", "vocal.breathiness", [(0.0, 0.72), (8.0, 0.58), (15.5, 0.35), (16.0, 0.14), (24.0, 0.04), (31.5, 0.02)]),
    ]

    p_vox_v1 = mk_ph("p_vox_v1", "Vocal — Verse 1 (8b)", 8, _vocal_verse1_8bar(), lyrics=VERSE1_LYRICS)
    p_vox_pre = mk_ph("p_vox_pre", "Vocal — Pre-Chorus (4b)", 4, _vocal_prechorus_4bar(), lyrics=PRECHORUS_LYRICS)
    p_vox_ch = mk_ph("p_vox_ch", "Vocal — Chorus Hook (8b)", 8, _vocal_chorus_8bar(), lyrics=CHORUS_LYRICS)
    p_vox_v2 = mk_ph("p_vox_v2", "Vocal — Verse 2 (8b)", 8, _vocal_verse2_8bar(), lyrics=VERSE2_LYRICS)
    p_vox_br = mk_ph("p_vox_br", "Vocal — Breakdown Whisper->Belt (8b)", 8, _vocal_breakdown_8bar(), lyrics=BREAKDOWN_LYRICS, automations=breakdown_curves)
    p_vox_ou = mk_ph("p_vox_ou", "Vocal — Deadpan Outro (4b)", 4, _vocal_outro_4bar(), lyrics=OUTRO_LYRICS)

    # Instrumental phrases
    p_drm_in = mk_ph("p_drm_in", "Drums Intro (4b)", 4, _drums_intro_4bar())
    p_drm_v1 = mk_ph("p_drm_v1", "Drums Verse 1 (8b)", 8, _drums_verse_8bar(polymetric_rim=False))
    p_drm_v2 = mk_ph("p_drm_v2", "Drums Verse 2 5/16 Rim (8b)", 8, _drums_verse_8bar(polymetric_rim=True))
    p_drm_pr = mk_ph("p_drm_pr", "Drums Pre-Chorus (4b)", 4, _drums_prechorus_4bar())
    p_drm_ch = mk_ph("p_drm_ch", "Drums Chorus (8b)", 8, _drums_chorus_8bar())
    p_drm_br = mk_ph("p_drm_br", "Drums Breakdown Roll (4b)", 4, _drums_breakdown_build_4bar())
    p_drm_ou = mk_ph("p_drm_ou", "Drums Outro (4b)", 4, _drums_outro_4bar())

    p_bas_in = mk_ph("p_bas_in", "Bass Intro (4b)", 4, [n for n in _moog_bass_8bar(energetic=False) if n["start_beat"] < 16.0])
    p_bas_v = mk_ph("p_bas_v", "Bass Verse (8b)", 8, _moog_bass_8bar(energetic=False))
    p_bas_pr = mk_ph("p_bas_pr", "Bass Pre-Chorus (4b)", 4, _moog_bass_prechorus_4bar())
    p_bas_ch = mk_ph("p_bas_ch", "Bass Chorus Octave (8b)", 8, _moog_bass_8bar(energetic=True))

    p_ac_ch = mk_ph("p_ac_ch", "Acid 303 Hook (8b)", 8, _acid_303_hook_8bar(hot=False))
    p_ac_ht = mk_ph("p_ac_ht", "Acid 303 Overdrive (8b)", 8, _acid_303_hook_8bar(hot=True))
    p_ac_sl = mk_ph("p_ac_sl", "Acid 303 Turnaround (4b)", 4, _acid_303_solo_4bar())
    p_ac_ou = mk_ph("p_ac_ou", "Acid 303 Outro Punchline (4b)", 4, _acid_303_outro_punchline_4bar())

    p_ply_v = mk_ph("p_ply_v", "Polysaw Verse Sparse (8b)", 8, _polysaw_stabs_8bar(sparse=True))
    p_ply_c = mk_ph("p_ply_c", "Polysaw Chorus Stabs (8b)", 8, _polysaw_stabs_8bar(sparse=False))
    p_shk_c = mk_ph("p_shk_c", "Shaker Chorus (8b)", 8, _shaker_chorus_8bar())
    p_pad_b = mk_ph("p_pad_b", "Breakdown Shimmer Pad (8b)", 8, _pad_breakdown_8bar())
    p_chr_f = mk_ph("p_chr_f", "Medal Choir Final Chorus (8b)", 8, _choir_final_chorus_8bar())
    p_cym_c = mk_ph("p_cym_c", "B20 Drop Crashes (8b)", 8, _cymbals_8bar())

    # ── Render Takes ─────────────────────────────────────────────────────
    def r_take(pid: str, vid: str, seed_i: int, *, eng_id: str | None = None) -> str:
        eid = eng_id if eng_id else ("wasm_synth" if render else "guide_synth")
        return runner.render_realization(g, pid, vid, engine_id=eid, seed=seed_i).node.id

    print(f"[dj_kielto] Rendering 21 WASM instrumental takes...", flush=True)
    r_drm_in = r_take(p_drm_in, v_drums, 101)
    r_drm_v1 = r_take(p_drm_v1, v_drums, 102)
    r_drm_v2 = r_take(p_drm_v2, v_drums, 103)
    r_drm_pr = r_take(p_drm_pr, v_drums, 104)
    r_drm_ch = r_take(p_drm_ch, v_drums, 105)
    r_drm_br = r_take(p_drm_br, v_drums, 106)
    r_drm_ou = r_take(p_drm_ou, v_drums, 107)

    r_bas_in = r_take(p_bas_in, v_bass, 201)
    r_bas_v = r_take(p_bas_v, v_bass, 202)
    r_bas_pr = r_take(p_bas_pr, v_bass, 203)
    r_bas_ch = r_take(p_bas_ch, v_bass, 204)

    r_ac_ch = r_take(p_ac_ch, v_acid, 301)
    r_ac_ht = r_take(p_ac_ht, v_acid, 302)
    r_ac_sl = r_take(p_ac_sl, v_acid, 303)
    r_ac_ou = r_take(p_ac_ou, v_acid, 304)

    r_ply_v = r_take(p_ply_v, v_poly, 401)
    r_ply_c = r_take(p_ply_c, v_poly, 402)
    r_shk_c = r_take(p_shk_c, v_shaker, 501)
    r_pad_b = r_take(p_pad_b, v_pad, 601)
    r_chr_f = r_take(p_chr_f, v_choir, 701)
    r_cym_c = r_take(p_cym_c, v_cym, 801)

    vox_eid = "finnish_svs" if render else "guide_synth"
    print(f"[dj_kielto] Rendering 6 Finnish vocal takes with {svs_model} (ref={singer_ref.name})...", flush=True)
    r_vox_v1 = r_take(p_vox_v1, v_vox_verse, 42, eng_id=vox_eid)
    r_vox_pre = r_take(p_vox_pre, v_vox_verse, 43, eng_id=vox_eid)
    r_vox_ch = r_take(p_vox_ch, v_vox_chorus, 44, eng_id=vox_eid)
    r_vox_v2 = r_take(p_vox_v2, v_vox_verse, 45, eng_id=vox_eid)
    r_vox_br = r_take(p_vox_br, v_vox_break, 46, eng_id=vox_eid)
    r_vox_ou = r_take(p_vox_ou, v_vox_outro, 47, eng_id=vox_eid)

    if render:
        engines["wasm_synth"].close()  # type: ignore[attr-defined]
        engines["finnish_svs"].close()  # type: ignore[attr-defined]

    # ── Club Mix Board ───────────────────────────────────────────────────
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, name=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, name=lbl).id

    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Club Shimmer Room",
            "channel_key": "club_hall",
            "gain_node_id": _dec(-5.2, "dB", "Club Room Gain"),
            "pan_node_id": _dec(0.0, "pan", "Club Room Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 300},
                    {
                        "type": "wasm_fx",
                        "enabled": True,
                        "cartridge_id": "gestate_shimmer_reverb_v1",
                        "knobs": {"wet": 0.92, "decay": 0.62, "shimmer": 0.22, "tone": 0.60},
                    },
                ],
                "custom",
                "Club Room FX",
            ),
        },
        node_id="ch_hall",
        name="Club Shimmer Room",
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
                        "level_node_id": _dec(hall_send, "send", f"{name} Room"),
                    }
                ],
            },
            node_id=cid,
            name=name,
        ).id

    ch_vox = mk_ch("ch_vox", "vocal", "Henri Lead Vocal", 3.6, 0.0, 0.20, [
        {"type": "hpf", "enabled": True, "freq_hz": 95},
        {"type": "eq3", "enabled": True, "low_db": -1.4, "mid_db": 2.4, "high_db": 1.4},
        {"type": "comp", "enabled": True, "threshold_db": -16.5, "ratio": 3.4, "attack_ms": 6.0, "release_ms": 85.0},
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_tapeloop_v1",
            "knobs": {"wet": 0.11, "time": 0.476, "decay": 0.30, "chalk": 0.06},
        },
    ])
    ch_vox_dry = mk_ch("ch_vox_dry", "vocal_dry", "Henri Deadpan Outro", 3.8, 0.0, 0.02, [
        {"type": "hpf", "enabled": True, "freq_hz": 100},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 2.2, "high_db": 1.6},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 3.0, "attack_ms": 6.0, "release_ms": 90.0},
    ])
    ch_drums = mk_ch("ch_drums", "drums", "Club 126 Drums", -1.8, 0.0, 0.08, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.4, "mid_db": -1.6, "high_db": 0.6},
        {"type": "comp", "enabled": True, "threshold_db": -13.0, "ratio": 3.0, "attack_ms": 8.0, "release_ms": 95.0},
    ])
    ch_bass = mk_ch("ch_bass", "bass", "Electro Moog Bass", -3.6, 0.0, 0.04, [
        {"type": "hpf", "enabled": True, "freq_hz": 32},
        {"type": "eq3", "enabled": True, "low_db": 1.6, "mid_db": -2.4, "high_db": -2.4},
    ])
    ch_acid = mk_ch("ch_acid", "acid", "Acid 303 Squelch", -6.2, -0.16, 0.16, [
        {"type": "hpf", "enabled": True, "freq_hz": 100},
        {"type": "eq3", "enabled": True, "low_db": -1.2, "mid_db": -0.8, "high_db": 0.8},
    ])
    ch_poly = mk_ch("ch_poly", "polysaw", "Club Polysaw Stabs", -8.8, 0.20, 0.26, [
        {"type": "hpf", "enabled": True, "freq_hz": 260},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -2.2, "high_db": 0.4},
    ])
    ch_shaker = mk_ch("ch_shaker", "shaker", "Club Percussion", -8.6, -0.24, 0.14, [
        {"type": "hpf", "enabled": True, "freq_hz": 1100},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -0.6, "high_db": 0.2},
    ])
    ch_pad = mk_ch("ch_pad", "pad", "Breakdown Pad", -10.2, 0.0, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 220},
        {"type": "eq3", "enabled": True, "low_db": -2.4, "mid_db": -2.2, "high_db": 0.4},
    ])
    ch_choir = mk_ch("ch_choir", "choir", "Medal Choir", -7.6, 0.0, 0.42, [
        {"type": "hpf", "enabled": True, "freq_hz": 260},
        {"type": "eq3", "enabled": True, "low_db": -2.2, "mid_db": -1.4, "high_db": 0.8},
    ])
    ch_cym = mk_ch("ch_cym", "cymbals", "B20 Drop Crash", -9.5, 0.16, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 450},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "DJ-kielto Master",
            "channel_ids": [
                ch_vox, ch_vox_dry, ch_drums, ch_bass, ch_acid, ch_poly, ch_shaker, ch_pad, ch_choir, ch_cym, ch_hall,
            ],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-12.5, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx(
                [{"type": "limiter", "enabled": True, "ceiling_db": -1.0}],
                "master",
                "Master Limiter",
            ),
        },
        node_id="mix_master",
        name="DJ-kielto Master",
    )
    g.bind_tag("project.master", "mix_master")

    # ── 64-Bar Arrangement (256 beats @ 126 BPM ≈ 2:02) ──────────────────
    g.create_node(
        "track",
        {
            "name": "DJ-kielto",
            "length_bars": 64,
            "markers": [
                {"beat": 0, "label": "1. Intro", "color": "#38BDF8"},
                {"beat": 16, "label": "2. Verse 1", "color": "#F59E0B"},
                {"beat": 48, "label": "3. Pre-Chorus", "color": "#FB7185"},
                {"beat": 64, "label": "4. Chorus 1 (DJ-kielto!)", "color": "#34D399"},
                {"beat": 96, "label": "5. Acid Turnaround", "color": "#A78BFA"},
                {"beat": 112, "label": "6. Verse 2 (5/16 Rim)", "color": "#F59E0B"},
                {"beat": 144, "label": "7. Chorus 2", "color": "#34D399"},
                {"beat": 176, "label": "8. Breakdown (Whisper->Belt)", "color": "#C084FC"},
                {"beat": 208, "label": "9. Final Chorus (Mitali!)", "color": "#22C55E"},
                {"beat": 240, "label": "10. Deadpan Outro", "color": "#94A3B8"},
            ],
            "lanes": [
                {"lane_id": "lane_vox", "label": "Henri Lead Vocal", "default_channel": "vocal"},
                {"lane_id": "lane_acid", "label": "Acid 303 Squelch", "default_channel": "acid"},
                {"lane_id": "lane_poly", "label": "Club Polysaw Stabs", "default_channel": "polysaw"},
                {"lane_id": "lane_pad", "label": "Breakdown Pad", "default_channel": "pad"},
                {"lane_id": "lane_choir", "label": "Medal Choir", "default_channel": "choir"},
                {"lane_id": "lane_bass", "label": "Electro Moog Bass", "default_channel": "bass"},
                {"lane_id": "lane_shaker", "label": "Club Percussion", "default_channel": "shaker"},
                {"lane_id": "lane_drums", "label": "Club 126 Drums", "default_channel": "drums"},
                {"lane_id": "lane_cym", "label": "B20 Drop Crash", "default_channel": "cymbals"},
            ],
            "clips": [
                # === 1. Intro (Bars 1..4, beats 0..16) ===
                {"clip_id": "in_drm", "source_node_id": r_drm_in, "start_beat": 0.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "in_bas", "source_node_id": r_bas_in, "start_beat": 0.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "in_ac", "source_node_id": r_ac_sl, "start_beat": 0.0, "lane_id": "lane_acid", "channel": "acid", "gain_db": -2.0, "fade_in_sec": 0.6},

                # === 2. Verse 1 (Bars 5..12, beats 16..48) ===
                {"clip_id": "v1_vox", "source_node_id": r_vox_v1, "start_beat": 16.0, "lane_id": "lane_vox", "channel": "vocal"},
                {"clip_id": "v1_drm", "source_node_id": r_drm_v1, "start_beat": 16.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "v1_bas", "source_node_id": r_bas_v, "start_beat": 16.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v1_ply", "source_node_id": r_ply_v, "start_beat": 16.0, "lane_id": "lane_poly", "channel": "polysaw", "gain_db": -1.5},

                # === 3. Pre-Chorus (Bars 13..16, beats 48..64) ===
                {"clip_id": "pr_vox", "source_node_id": r_vox_pre, "start_beat": 48.0, "lane_id": "lane_vox", "channel": "vocal", "gain_db": 0.6},
                {"clip_id": "pr_drm", "source_node_id": r_drm_pr, "start_beat": 48.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "pr_bas", "source_node_id": r_bas_pr, "start_beat": 48.0, "lane_id": "lane_bass", "channel": "bass"},

                # === 4. Chorus 1 (Bars 17..24, beats 64..96) ===
                {"clip_id": "c1_vox", "source_node_id": r_vox_ch, "start_beat": 64.0, "lane_id": "lane_vox", "channel": "vocal", "gain_db": 1.2},
                {"clip_id": "c1_drm", "source_node_id": r_drm_ch, "start_beat": 64.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "c1_bas", "source_node_id": r_bas_ch, "start_beat": 64.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "c1_ac", "source_node_id": r_ac_ch, "start_beat": 64.0, "lane_id": "lane_acid", "channel": "acid"},
                {"clip_id": "c1_ply", "source_node_id": r_ply_c, "start_beat": 64.0, "lane_id": "lane_poly", "channel": "polysaw"},
                {"clip_id": "c1_shk", "source_node_id": r_shk_c, "start_beat": 64.0, "lane_id": "lane_shaker", "channel": "shaker"},
                {"clip_id": "c1_cym", "source_node_id": r_cym_c, "start_beat": 64.0, "lane_id": "lane_cym", "channel": "cymbals"},

                # === 5. Acid Turnaround (Bars 25..28, beats 96..112) ===
                {"clip_id": "ta_drm", "source_node_id": r_drm_in, "start_beat": 96.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "ta_bas", "source_node_id": r_bas_in, "start_beat": 96.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "ta_ac", "source_node_id": r_ac_sl, "start_beat": 96.0, "lane_id": "lane_acid", "channel": "acid", "gain_db": 1.0},

                # === 6. Verse 2 (Bars 29..36, beats 112..144) ===
                {"clip_id": "v2_vox", "source_node_id": r_vox_v2, "start_beat": 112.0, "lane_id": "lane_vox", "channel": "vocal"},
                {"clip_id": "v2_drm", "source_node_id": r_drm_v2, "start_beat": 112.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "v2_bas", "source_node_id": r_bas_v, "start_beat": 112.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v2_ply", "source_node_id": r_ply_v, "start_beat": 112.0, "lane_id": "lane_poly", "channel": "polysaw", "gain_db": -1.0},

                # === 7. Chorus 2 (Bars 37..44, beats 144..176) ===
                {"clip_id": "c2_vox", "source_node_id": r_vox_ch, "start_beat": 144.0, "lane_id": "lane_vox", "channel": "vocal", "gain_db": 1.2},
                {"clip_id": "c2_drm", "source_node_id": r_drm_ch, "start_beat": 144.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "c2_bas", "source_node_id": r_bas_ch, "start_beat": 144.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "c2_ac", "source_node_id": r_ac_ht, "start_beat": 144.0, "lane_id": "lane_acid", "channel": "acid"},
                {"clip_id": "c2_ply", "source_node_id": r_ply_c, "start_beat": 144.0, "lane_id": "lane_poly", "channel": "polysaw"},
                {"clip_id": "c2_shk", "source_node_id": r_shk_c, "start_beat": 144.0, "lane_id": "lane_shaker", "channel": "shaker"},
                {"clip_id": "c2_cym", "source_node_id": r_cym_c, "start_beat": 144.0, "lane_id": "lane_cym", "channel": "cymbals"},

                # === 8. Breakdown Whisper->Belt (Bars 45..52, beats 176..208) ===
                {"clip_id": "br_vox", "source_node_id": r_vox_br, "start_beat": 176.0, "lane_id": "lane_vox", "channel": "vocal", "gain_db": 1.4},
                {"clip_id": "br_pad", "source_node_id": r_pad_b, "start_beat": 176.0, "lane_id": "lane_pad", "channel": "pad", "fade_in_sec": 0.4},
                {"clip_id": "br_drm", "source_node_id": r_drm_br, "start_beat": 192.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "br_ac", "source_node_id": r_ac_sl, "start_beat": 192.0, "lane_id": "lane_acid", "channel": "acid", "gain_db": -1.5, "fade_in_sec": 1.2},

                # === 9. Final Chorus — Medal Climax (Bars 53..60, beats 208..240) ===
                {"clip_id": "fc_vox", "source_node_id": r_vox_ch, "start_beat": 208.0, "lane_id": "lane_vox", "channel": "vocal", "gain_db": 1.5},
                {"clip_id": "fc_drm", "source_node_id": r_drm_ch, "start_beat": 208.0, "lane_id": "lane_drums", "channel": "drums", "gain_db": 0.4},
                {"clip_id": "fc_bas", "source_node_id": r_bas_ch, "start_beat": 208.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "fc_ac", "source_node_id": r_ac_ht, "start_beat": 208.0, "lane_id": "lane_acid", "channel": "acid", "gain_db": 0.6},
                {"clip_id": "fc_ply", "source_node_id": r_ply_c, "start_beat": 208.0, "lane_id": "lane_poly", "channel": "polysaw"},
                {"clip_id": "fc_shk", "source_node_id": r_shk_c, "start_beat": 208.0, "lane_id": "lane_shaker", "channel": "shaker"},
                {"clip_id": "fc_chr", "source_node_id": r_chr_f, "start_beat": 208.0, "lane_id": "lane_choir", "channel": "choir"},
                {"clip_id": "fc_cym", "source_node_id": r_cym_c, "start_beat": 208.0, "lane_id": "lane_cym", "channel": "cymbals", "gain_db": 0.6},

                # === 10. Deadpan Outro (Bars 61..64, beats 240..256) ===
                {"clip_id": "ou_drm", "source_node_id": r_drm_ou, "start_beat": 240.0, "lane_id": "lane_drums", "channel": "drums"},
                {"clip_id": "ou_vox", "source_node_id": r_vox_ou, "start_beat": 240.0, "lane_id": "lane_vox", "channel": "vocal_dry"},
                {"clip_id": "ou_ac", "source_node_id": r_ac_ou, "start_beat": 240.0, "lane_id": "lane_acid", "channel": "acid", "gain_db": 1.6},
            ],
        },
        node_id="track_song",
        name="DJ-kielto",
        metadata={"active": True},
    )
    g.bind_tag("project.arrangement", "track_song")

    master_wav: str | None = None
    if bounce:
        print(f"[dj_kielto] Bouncing DJ-kielto ({svs_model}) Master WAV...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / f"dj_kielto_{svs_model}_master.wav"
        shutil.copy2(ex.audio_path, out_wav)
        shutil.copy2(ex.audio_path, out_dir / "dj_kielto_master.wav")
        master_wav = str(out_wav)
        print(f"[dj_kielto] Saved master WAV: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB)", flush=True)

    g.save_json(out_dir / "studio.json")
    print(f"[dj_kielto] Saved project: {out_dir / 'studio.json'} ({len(g.nodes())} nodes)", flush=True)
    return {"studio_json": str(out_dir / "studio.json"), "master_wav": master_wav}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate DJ-kielto (126 BPM F#m Finnish club-electro)")
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    ap.add_argument("--svs-model", default="finnish_svs_v2", help="finnish_svs_v2 or finnish_svs_v3")
    ap.add_argument("--singer-ref", type=Path, default=DEFAULT_SINGER)
    args = ap.parse_args(argv)
    build_dj_kielto(
        args.out_dir,
        render=args.render,
        bounce=args.bounce,
        svs_model=args.svs_model,
        singer_ref=args.singer_ref,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
