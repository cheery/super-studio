#!/usr/bin/env python3
"""Generate *"Yli hilseen"* — a full-length 102-bar (~3:02 @ 138 BPM, C minor)
Finnish indie synth-rock song built verbatim around Henri's two melodies from
`~/super-studio-projects/default`:

  - Motif A (`Night Piano Motif`, 4 bars / 20 notes):
      "mikä on nyt mikä on nyt mikä on nyt / mikä menee yli hilseen."
  - Motif B (`Night Piano Motif 2`, 3 bars / 10 notes):
      Asymmetric 3-bar descending turnaround (`Bb4 -> Ab4 -> G4 -> F4 -> Eb4 -> G4`)
      paired with the soaring answer hook: "kaikki vilkkuu, kiertää ympäri pään!"

Structure (102 bars = 408 beats @ 138 BPM ≈ 2:57 + tail):
  B001–B004 ( 4b)           Intro         — Nocturnal Rhodes + Choir Halo + soft bass/drum build (saves hook for Chorus 1!)
  B005–B012 ( 8b)           Verse 1       — Tight driving drums, bass, Rhodes, Intiimi SVS v3 vocal
  B013–B016 ( 4b)           Pre-Chorus 1  — Rising spiccato strings, snare build, 0.5-bar stop
  B017–B027 (11b: 4+3+4)    Chorus 1      — Henri's exact 4+3+4 hook explodes with full band!
  B028–B031 ( 4b)           Turnaround    — Punchy synth & piano instrumental breather
  B032–B039 ( 8b)           Verse 2       — Adds 16th tambourine/shaker & piano sparkle
  B040–B043 ( 4b)           Pre-Chorus 2  — Bigger build into Chorus 2
  B044–B054 (11b: 4+3+4)    Chorus 2      — Full power + 3-voice SVS Stereo Choir + Spiccato
  B055–B062 ( 8b)           Bridge        — Stripped breakdown: SVS v3 Whisper->Belt ramp + MPE Violin + Choir Halo
  B063–B073 (11b: 4+4+3)    Solo / Build  — Heartbeat build -> MPE Violin & Polysaw duet over Motif A + B
  B074–B091 (18b: 4+3+4+3+4) Final Chorus — Stripped Motif A -> massive Double Chorus + Choir climax!
  B092–B102 (11b: 4+3+4)    Outro         — Subtractive wind-down back to pure solo Piano Motif A

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/songs/generate_yli_hilseen.py \
      ~/super-studio-projects/yli_hilseen --render --bounce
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

from engine.finnish import align_lyrics_to_notes, syllabify_text
from engine.mixer_dsp import FX_ROLE_PRESETS
from ui.commands import CommandBus, format_command
from ui.server import StudioApp

BPM = 138
KEY = "C minor"
SINGER_REF = REPO_ROOT / "models" / "voices" / "fi_alto_pop.flac"
DEFAULT_SKETCH = Path.home() / "super-studio-projects" / "default" / "studio.json"


def _nt(sb: float, dur: float, pitch: int, vel: int = 96, **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    d.update(extra)
    return d


# ── Henri's Verbatim Original Melodies (from ~/super-studio-projects/default) ─
HENRI_MOTIF_A_FALLBACK: list[dict[str, Any]] = [
    _nt(0.0, 0.25, 75, 82),
    _nt(0.5, 0.25, 75, 59),
    _nt(1.0, 0.5, 75, 66),
    _nt(1.5, 0.5, 72, 61),
    _nt(2.0, 0.25, 75, 57),
    _nt(2.5, 0.25, 75, 57),
    _nt(3.0, 0.3333, 75, 51),
    _nt(3.5, 0.5, 72, 62),
    _nt(4.0, 0.25, 75, 55),
    _nt(4.4167, 0.25, 75, 66),
    _nt(5.0, 0.25, 75, 74),
    _nt(5.5, 0.75, 72, 62),
    _nt(6.5, 0.5, 75, 58),
    _nt(7.0, 0.5, 72, 68),
    _nt(7.5, 0.75, 75, 55),
    _nt(8.5, 0.75, 74, 64),
    _nt(9.5625, 1.4375, 72, 55),
    _nt(11.0, 0.4375, 70, 50),
    _nt(11.5, 1.0, 70, 57),
    _nt(12.5, 2.0, 67, 68),
]

HENRI_MOTIF_B_FALLBACK: list[dict[str, Any]] = [
    _nt(0.0, 0.1667, 70, 74),
    _nt(0.4167, 0.75, 70, 70),
    _nt(2.0, 0.1667, 68, 70),
    _nt(2.5, 0.75, 68, 61),
    _nt(4.0, 0.25, 67, 78),
    _nt(4.5, 1.0, 67, 64),
    _nt(6.0, 0.1667, 65, 70),
    _nt(6.5, 1.0, 65, 70),
    _nt(7.5, 1.0, 63, 50),
    _nt(8.5, 2.0, 67, 84),
]

MOTIF_A_LYRICS = "mikä on nyt mikä on nyt mikä on nyt\nmikä menee yli hilseen."
MOTIF_B_LYRICS = "kaikki vilkkuu kiertää ympäri pään"


def _load_henri_motifs() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load Henri's exact notes from ~/super-studio-projects/default if present."""
    if DEFAULT_SKETCH.is_file():
        try:
            raw = json.loads(DEFAULT_SKETCH.read_text(encoding="utf-8"))
            by_id = {n["id"]: n for n in raw.get("nodes", [])}
            pa = by_id.get("phrase_piano", {}).get("payload", {}).get("notes")
            pb = by_id.get("phrase_0019", {}).get("payload", {}).get("notes")
            if pa and pb and len(pa) == 20 and len(pb) == 10:
                norm_a = [
                    _nt(float(n["start_beat"]), float(n["dur_beats"]), int(n["pitch"]), int(n.get("velocity", 64)))
                    for n in pa
                ]
                norm_b = [
                    _nt(float(n["start_beat"]), float(n["dur_beats"]), int(n["pitch"]), int(n.get("velocity", 68)))
                    for n in pb
                ]
                return norm_a, norm_b
        except Exception:
            pass
    return list(HENRI_MOTIF_A_FALLBACK), list(HENRI_MOTIF_B_FALLBACK)


def _transpose_notes(notes: list[dict[str, Any]], semitones: int, *, min_vel: int = 0) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for n in notes:
        c = dict(n)
        c["pitch"] = int(n["pitch"]) + semitones
        if min_vel > 0:
            c["velocity"] = max(min_vel, int(n.get("velocity", 80)))
        out.append(c)
    return out


# ── Vocal Melodies (Exact 1:1 Finnish Syllable Alignment Verified!) ──────────
VERSE1_LYRICS = (
    "Kello kolme yöllä, ruutu hohtaa valoaan\n"
    "ulkona ei kaupunki nuku vieläkään\n"
    "kaikki huutaa samaan aikaan ohi toistensa\n"
    "kahvikuppi jäähtyy pöydällä, mä nauran vaan"
)


def _vocal_verse1_8bar() -> list[dict[str, Any]]:
    """51 syllables across 8 bars (Cm | Cm | Ab | Bb | Cm | Ab | Fm | Gm), G3..Eb4."""
    # Line 1 (13 syl, beats 0..7.5, Cm | Cm):
    # Kel-lo kol-me yöl-lä, ruu-tu hoh-taa va-lo-aan
    l1 = [
        (0.0, 0.45, 60, 88), (0.5, 0.45, 60, 84), (1.0, 0.45, 63, 96), (1.5, 0.45, 62, 86),
        (2.0, 0.55, 60, 92), (2.6, 0.65, 58, 86),
        (4.0, 0.45, 60, 90), (4.5, 0.45, 63, 94), (5.0, 0.50, 62, 92), (5.5, 0.45, 60, 88),
        (6.0, 0.45, 58, 88), (6.5, 0.45, 60, 90), (7.0, 0.75, 55, 92),
    ]
    # Line 2 (12 syl, beats 8..15.5, Ab | Bb):
    # ul-ko-na ei kau-pun-ki nu-ku vie-lä-kään
    l2 = [
        (8.0, 0.45, 60, 90), (8.5, 0.45, 60, 86), (9.0, 0.45, 63, 96), (9.5, 0.45, 63, 92),
        (10.0, 0.50, 62, 94), (10.5, 0.45, 60, 88), (11.0, 0.55, 60, 88),
        (12.0, 0.45, 62, 94), (12.5, 0.45, 62, 90), (13.0, 0.50, 60, 92), (13.5, 0.45, 58, 88),
        (14.0, 1.25, 58, 94),
    ]
    # Line 3 (13 syl, beats 16..23.5, Cm | Ab):
    # kaik-ki huu-taa sa-maan ai-kaan o-hi tois-ten-sa
    l3 = [
        (16.0, 0.45, 63, 96), (16.5, 0.45, 63, 90), (17.0, 0.50, 62, 94), (17.5, 0.45, 60, 88),
        (18.0, 0.45, 60, 90), (18.5, 0.45, 62, 92), (19.0, 0.50, 63, 96), (19.5, 0.45, 60, 88),
        (20.0, 0.45, 60, 90), (20.5, 0.45, 63, 94), (21.0, 0.55, 62, 94), (21.6, 0.45, 60, 88),
        (22.1, 0.90, 60, 90),
    ]
    # Line 4 (13 syl, beats 24..31.5, Fm | Gm):
    # kah-vi-kup-pi jääh-tyy pöy-däl-lä, mä nau-ran vaan
    l4 = [
        (24.0, 0.45, 60, 92), (24.5, 0.45, 60, 88), (25.0, 0.45, 63, 96), (25.5, 0.45, 60, 88),
        (26.0, 0.55, 60, 94), (26.6, 0.55, 56, 88),
        (28.0, 0.45, 58, 92), (28.5, 0.45, 58, 88), (29.0, 0.45, 55, 86),
        (29.5, 0.40, 58, 90), (30.0, 0.50, 62, 98), (30.5, 0.45, 58, 92), (31.0, 0.90, 55, 96),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (l1 + l2 + l3 + l4)]


VERSE2_LYRICS = (
    "Joku myy jo pilvenreunaa, toinen ostaa kuun\n"
    "uutisvirta vyöryy eikä lopu milloinkaan\n"
    "avaan ikkunan ja yötuuli tuo raikkaan sään\n"
    "päässä soi tää melodia, se ei lähde pois"
)


def _vocal_verse2_8bar() -> list[dict[str, Any]]:
    """52 syllables across 8 bars (Cm | Cm | Ab | Bb | Cm | Ab | Fm | Gm), lively lift."""
    # Line 1 (13 syl, Cm | Cm): Jo-ku myy jo pil-ven-reu-naa, toi-nen os-taa kuun
    l1 = [
        (0.0, 0.45, 60, 92), (0.5, 0.45, 62, 90), (1.0, 0.50, 63, 98), (1.5, 0.45, 60, 90),
        (2.0, 0.45, 63, 96), (2.5, 0.45, 62, 92), (3.0, 0.50, 60, 94), (3.5, 0.45, 60, 90),
        (4.5, 0.45, 63, 96), (5.0, 0.45, 62, 92), (5.5, 0.50, 60, 94), (6.0, 0.50, 62, 96),
        (6.5, 1.10, 63, 100),
    ]
    # Line 2 (13 syl, Ab | Bb): uu-tis-vir-ta vyö-ryy ei-kä lo-pu mil-loin-kaan
    l2 = [
        (8.0, 0.45, 63, 96), (8.5, 0.45, 63, 92), (9.0, 0.45, 60, 92), (9.5, 0.45, 60, 88),
        (10.0, 0.55, 63, 98), (10.6, 0.55, 60, 92),
        (12.0, 0.45, 62, 96), (12.5, 0.45, 62, 92), (13.0, 0.45, 60, 94), (13.5, 0.45, 58, 90),
        (14.0, 0.45, 62, 96), (14.5, 0.45, 60, 92), (15.0, 0.85, 58, 96),
    ]
    # Line 3 (13 syl, Cm | Ab): a-vaan ik-ku-nan ja yö-tuu-li tuo raik-kaan sään
    l3 = [
        (16.0, 0.45, 60, 92), (16.5, 0.45, 63, 98), (17.0, 0.45, 63, 94), (17.5, 0.45, 62, 90),
        (18.0, 0.45, 60, 92), (18.5, 0.45, 60, 88), (19.0, 0.50, 63, 98), (19.5, 0.45, 62, 92),
        (20.0, 0.45, 60, 92), (20.5, 0.45, 60, 90), (21.0, 0.55, 63, 100), (21.6, 0.55, 62, 96),
        (22.2, 0.95, 60, 98),
    ]
    # Line 4 (13 syl, Fm | Gm): pääs-sä soi tää me-lo-di-a, se ei läh-de pois
    l4 = [
        (24.0, 0.45, 60, 96), (24.5, 0.45, 60, 92), (25.0, 0.50, 63, 100), (25.5, 0.45, 60, 92),
        (26.0, 0.45, 60, 94), (26.5, 0.45, 58, 90), (27.0, 0.45, 56, 90), (27.5, 0.45, 56, 88),
        (28.5, 0.45, 58, 94), (29.0, 0.45, 58, 92), (29.5, 0.50, 62, 100), (30.0, 0.50, 58, 94),
        (30.6, 1.10, 55, 98),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (l1 + l2 + l3 + l4)]


PRECHORUS1_LYRICS = (
    "Sormi kääntää volyymia ylöspäin\n"
    "anna mennä, tää on ihan hulluu näin"
)

PRECHORUS2_LYRICS = (
    "Sormi kääntää volyymia ylöspäin\n"
    "anna soida, lähtee kohta taivaisiin"
)


def _vocal_prechorus_4bar() -> list[dict[str, Any]]:
    """22 syllables across 4 bars (Ab | Bb | Cm | Gm -> stop at beat 14.5!), climbing G3 -> G4!"""
    # Line 1 (11 syl, beats 0..7.5, Ab | Bb):
    # Sor-mi kään-tää vo-lyy-mi-a y-lös-päin
    l1 = [
        (0.0, 0.50, 60, 96), (0.55, 0.45, 60, 92), (1.05, 0.55, 63, 102), (1.65, 0.55, 63, 98),
        (2.5, 0.45, 60, 96), (3.0, 0.50, 63, 104), (3.55, 0.45, 62, 98), (4.05, 0.55, 62, 100),
        (5.0, 0.55, 62, 104), (5.6, 0.55, 65, 110), (6.2, 1.20, 65, 112),
    ]
    # Line 2 (11 syl, beats 8..14.5, Cm | Gm -> silent drop before Chorus!):
    # an-na men-nä, tää on i-han hul-luu näin  (or an-na soi-da, läh-tee koh-ta tai-vai-siin)
    l2 = [
        (8.0, 0.50, 63, 106), (8.55, 0.45, 63, 102), (9.05, 0.55, 67, 114), (9.65, 0.55, 65, 108),
        (10.5, 0.45, 63, 106), (11.0, 0.45, 63, 104), (11.5, 0.45, 65, 110), (12.0, 0.50, 67, 116),
        (12.6, 0.55, 67, 118), (13.2, 0.55, 65, 116), (13.8, 0.90, 67, 122),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (l1 + l2)]


BRIDGE_LYRICS = (
    "Pysähdy hetkeksi, hengitä sisään\n"
    "hiljaisuus kätkee sen kaikkein tärkeimmän\n"
    "mutta kun rytmi taas herää yössä\n"
    "ei mikään meitä enää pidättele"
)


def _vocal_bridge_8bar() -> list[dict[str, Any]]:
    """43 syllables across 8 bars (Ab | Eb | Fm | Cm | Ab | Eb | Fm | G), spacious Whisper -> Belt arc."""
    # Line 1 (11 syl, beats 0..7.5, Ab | Eb): Py-säh-dy het-kek-si, hen-gi-tä si-sään
    l1 = [
        (0.0, 0.60, 60, 78), (0.65, 0.60, 63, 82), (1.3, 0.60, 60, 78),
        (2.0, 0.65, 63, 84), (2.7, 0.55, 62, 80), (3.3, 0.60, 60, 78),
        (4.2, 0.60, 63, 84), (4.85, 0.55, 62, 80), (5.45, 0.55, 58, 78),
        (6.05, 0.65, 63, 86), (6.75, 1.05, 63, 88),
    ]
    # Line 2 (11 syl, beats 8..15.5, Fm | Cm): hil-jai-suus kät-kee sen kaik-kein tär-keim-män
    l2 = [
        (8.0, 0.60, 60, 82), (8.65, 0.60, 65, 88), (9.3, 0.65, 63, 86),
        (10.0, 0.65, 60, 84), (10.7, 0.60, 60, 82), (11.35, 0.55, 58, 80),
        (12.0, 0.60, 60, 86), (12.65, 0.60, 63, 90), (13.3, 0.60, 62, 88),
        (13.95, 0.65, 60, 86), (14.65, 1.15, 60, 88),
    ]
    # Line 3 (10 syl, beats 16..23.5, Ab | Eb): mut-ta kun ryt-mi taas he-rää yös-sä (building!)
    l3 = [
        (16.0, 0.60, 63, 94), (16.65, 0.55, 63, 92), (17.25, 0.55, 65, 98),
        (18.0, 0.70, 67, 104), (18.75, 0.65, 65, 100), (19.45, 0.55, 63, 98),
        (20.2, 0.65, 67, 106), (20.9, 0.65, 67, 108), (21.6, 0.75, 65, 106), (22.4, 1.25, 63, 104),
    ]
    # Line 4 (11 syl, beats 24..31.5, Fm | G): ei mi-kään mei-tä e-nää pi-dät-te-le (BELT PEAK!)
    l4 = [
        (24.0, 0.55, 65, 108), (24.6, 0.55, 65, 108), (25.2, 0.70, 68, 114),
        (26.0, 0.65, 68, 114), (26.7, 0.60, 65, 110), (27.35, 0.55, 65, 110), (27.95, 0.60, 67, 114),
        (28.6, 0.60, 67, 118), (29.25, 0.55, 67, 118), (29.85, 0.60, 65, 116), (30.5, 1.35, 67, 122),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (l1 + l2 + l3 + l4)]


# ── Harmonic Progressions (100% Verified Consonant With All Melodies) ────────
# Chorus Motif A (4 bars): Cm | Ab | Bb5(->Bb) | Gm
# Note: Henri's Motif A holds Eb5 from beat 7.5..8.25 before moving to D5 at 8.5,
# so Bar 3 uses open Bb5 (Bb-F-Bb) on beat 8.0 and avoids any D5-vs-Eb5 rub!
CHORDS_MOTIF_A = [
    (0.0, 4.0, [48, 55, 60, 63]),  # Cm
    (4.0, 4.0, [44, 51, 56, 60]),  # Ab
    (8.0, 4.0, [46, 53, 58, 65]),  # Bb5 (open fifth, leaves room for Henri's Eb5->D5 suspension!)
    (12.0, 4.0, [43, 50, 55, 58]), # Gm
]

# Chorus Motif B (3 bars = 12 beats): Eb(2) -> Ab(2) | Cm/G(2) -> Fm7(2) | Cm(2.5) -> Gm(1.5)
CHORDS_MOTIF_B = [
    (0.0, 2.0, [51, 55, 58, 63]),  # Eb
    (2.0, 2.0, [44, 51, 56, 60]),  # Ab
    (4.0, 2.0, [43, 48, 55, 60]),  # Cm/G
    (6.0, 2.0, [41, 48, 53, 56]),  # Fm
    (8.0, 2.5, [48, 55, 60, 63]),  # Cm
    (10.5, 1.5, [43, 50, 55, 58]), # Gm turnaround
]

# Verse (8 bars = 32 beats): voiced warmly in C3..F3 so Lead Vocal (G3..Eb4) breathes cleanly above!
CHORDS_VERSE = [
    (0.0, 4.0, [48, 51, 55]),      # Cm
    (4.0, 4.0, [48, 51, 55]),      # Cm
    (8.0, 4.0, [44, 48, 51]),      # Ab
    (12.0, 4.0, [46, 50, 53]),     # Bb
    (16.0, 4.0, [48, 51, 55]),     # Cm
    (20.0, 4.0, [44, 48, 51]),     # Ab
    (24.0, 4.0, [41, 44, 48]),     # Fm
    (28.0, 4.0, [43, 46, 50]),     # Gm
]

# Pre-Chorus (4 bars = 16 beats): Ab | Bb | Cm | Gm (stop on beat 14.5!)
CHORDS_PRECHORUS = [
    (0.0, 4.0, [44, 51, 56, 60]),
    (4.0, 4.0, [46, 53, 58, 62]),
    (8.0, 4.0, [48, 55, 60, 63]),
    (12.0, 2.5, [43, 50, 55, 58]),
]

# Bridge (8 bars = 32 beats): Ab | Eb | Fm | Cm | Ab | Eb | Fm | Gm (warm mid-low Rhodes pocket)
CHORDS_BRIDGE = [
    (0.0, 4.0, [44, 48, 51]),
    (4.0, 4.0, [51, 55, 58]),
    (8.0, 4.0, [41, 44, 48]),
    (12.0, 4.0, [48, 51, 55]),
    (16.0, 4.0, [44, 48, 51]),
    (20.0, 4.0, [51, 55, 58]),
    (24.0, 4.0, [41, 44, 48]),
    (28.0, 4.0, [43, 46, 50]),
]


# Intro (4 bars = 16 beats): Cm | Ab | Bb | Gm — warm nocturnal Rhodes pocket (saves main melody for Chorus 1!)
CHORDS_INTRO = [
    (0.0, 4.0, [48, 51, 55]),      # Cm
    (4.0, 4.0, [44, 48, 51]),      # Ab
    (8.0, 4.0, [46, 50, 53]),      # Bb
    (12.0, 4.0, [43, 46, 50]),     # Gm
]

# ── Instrumental Phrase Generators ───────────────────────────────────────────
def _make_drums_intro_pickup_4bar() -> list[dict[str, Any]]:
    """4-bar nocturnal build: Bar 1 breathes -> Bar 2 soft hats -> Bar 3 kick joins -> Bar 4 fill into Verse 1."""
    notes: list[dict[str, Any]] = []
    for bar in range(1, 4):
        b = bar * 4.0
        for sub in range(8):
            vel = 48 + bar * 12 + (8 if sub % 2 == 0 else -6)
            notes.append(_nt(b + sub * 0.5, 0.20, 42, vel))
        if bar >= 2:
            notes.append(_nt(b + 0.0, 0.25, 36, 78 + (bar - 2) * 14))
            notes.append(_nt(b + 2.0, 0.25, 36, 74 + (bar - 2) * 14))
        if bar == 2:
            notes.append(_nt(b + 3.0, 0.22, 37, 72))  # gentle rim click
    # Bar 4 pickup fill (beats 14.5..16.0)
    notes.extend([
        _nt(14.5, 0.22, 48, 86),
        _nt(15.0, 0.22, 45, 96),
        _nt(15.5, 0.22, 38, 108),
        _nt(15.75, 0.20, 38, 104),
    ])
    return notes


def _make_drums_verse_4bar() -> list[dict[str, Any]]:
    """4-bar crisp driving indie-rock / synth-pop verse kit (138 BPM)."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        notes.append(_nt(b + 0.0, 0.25, 36, 110))
        notes.append(_nt(b + 1.5, 0.25, 36, 86))
        notes.append(_nt(b + 2.0, 0.25, 36, 104))
        if bar % 2 == 1:
            notes.append(_nt(b + 2.5, 0.25, 36, 92))
        notes.append(_nt(b + 1.0, 0.25, 38, 104))
        notes.append(_nt(b + 3.0, 0.25, 38, 108))
        notes.append(_nt(b + 1.75, 0.18, 38, 54, prob=0.60))
        notes.append(_nt(b + 3.75, 0.18, 38, 58, prob=0.65))
        for sub in range(8):
            notes.append(_nt(b + sub * 0.5, 0.20, 42, 92 if sub % 2 == 0 else 68))
    return notes


def _make_drums_prechorus_4bar() -> list[dict[str, Any]]:
    """4-bar rising pre-chorus build with dramatic beat 14.5 silent drop before Chorus!"""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        if bar < 3:
            notes.append(_nt(b + 0.0, 0.25, 36, 112))
            notes.append(_nt(b + 1.0, 0.25, 36, 100))
            notes.append(_nt(b + 2.0, 0.25, 36, 112))
            notes.append(_nt(b + 3.0, 0.25, 36, 104))
            notes.append(_nt(b + 1.0, 0.25, 38, 104 + bar * 4))
            notes.append(_nt(b + 3.0, 0.25, 38, 110 + bar * 4))
            for sub in range(8):
                p = 46 if (bar == 2 and sub == 7) else 42
                notes.append(_nt(b + sub * 0.5, 0.22, p, 96 if sub % 2 == 0 else 78))
        else:
            # Bar 4: 8th snare+tom build beats 12..14.0, then dramatic silence 14.5..16.0!
            notes.append(_nt(12.0, 0.25, 36, 118))
            notes.append(_nt(12.0, 0.22, 38, 102))
            notes.append(_nt(12.5, 0.22, 38, 108))
            notes.append(_nt(13.0, 0.22, 38, 114))
            notes.append(_nt(13.5, 0.22, 38, 120))
            notes.append(_nt(14.0, 0.25, 49, 114))
            notes.append(_nt(14.0, 0.25, 36, 120))
    return notes


def _make_drums_chorus_a_4bar() -> list[dict[str, Any]]:
    """4-bar full driving Chorus Motif A kit (Crash + driving 8ths + punchy backbeat)."""
    notes: list[dict[str, Any]] = [_nt(0.0, 0.50, 49, 118)]
    for bar in range(4):
        b = bar * 4.0
        notes.append(_nt(b + 0.0, 0.25, 36, 120))
        notes.append(_nt(b + 1.5, 0.25, 36, 94))
        notes.append(_nt(b + 2.0, 0.25, 36, 114))
        notes.append(_nt(b + 2.5, 0.25, 36, 98))
        notes.append(_nt(b + 1.0, 0.25, 38, 118))
        notes.append(_nt(b + 3.0, 0.25, 38, 122))
        for sub in range(8):
            p = 46 if sub in (3, 7) else 42
            notes.append(_nt(b + sub * 0.5, 0.22, p, 102 if sub % 2 == 0 else 80))
    return notes


def _make_drums_chorus_b_3bar() -> list[dict[str, Any]]:
    """3-bar asymmetric turnaround drum kit matching Henri's exact 3-bar Motif B!"""
    notes: list[dict[str, Any]] = [_nt(0.0, 0.45, 49, 114)]
    for bar in range(3):
        b = bar * 4.0
        notes.append(_nt(b + 0.0, 0.25, 36, 118))
        notes.append(_nt(b + 2.0, 0.25, 36, 116))
        if bar < 2:
            notes.append(_nt(b + 1.0, 0.25, 38, 116))
            notes.append(_nt(b + 3.0, 0.25, 38, 120))
            for sub in range(8):
                notes.append(_nt(b + sub * 0.5, 0.22, 46 if sub == 7 else 42, 98 if sub % 2 == 0 else 78))
        else:
            # Bar 3 of Motif B (beats 8..12): hit on 8.5 with Henri's G4, then explosive turnaround fill!
            notes.append(_nt(8.5, 0.30, 49, 116))
            notes.append(_nt(8.5, 0.25, 36, 120))
            notes.append(_nt(9.5, 0.25, 38, 116))
            notes.append(_nt(10.5, 0.22, 48, 104))
            notes.append(_nt(10.75, 0.22, 45, 108))
            notes.append(_nt(11.0, 0.22, 38, 116))
            notes.append(_nt(11.25, 0.22, 43, 112))
            notes.append(_nt(11.5, 0.22, 38, 122))
            notes.append(_nt(11.75, 0.22, 38, 120))
    return notes


def _make_drums_bridge_build_4bar() -> list[dict[str, Any]]:
    """4-bar pulsing floor-tom + kick heartbeat rising into Solo."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        for beat in range(4):
            notes.append(_nt(b + beat, 0.25, 36, 92 + bar * 8))
            notes.append(_nt(b + beat + 0.5, 0.22, 43, 74 + bar * 9))
        if bar >= 2:
            notes.append(_nt(b + 1.0, 0.25, 38, 96 + bar * 8))
            notes.append(_nt(b + 3.0, 0.25, 38, 104 + bar * 8))
        if bar == 3:
            notes.extend([
                _nt(14.5, 0.20, 38, 112),
                _nt(15.0, 0.20, 38, 118),
                _nt(15.5, 0.20, 38, 122),
            ])
    return notes


def _make_bass_8ths(spec: list[tuple[float, float, int, int]], *, drive: bool = True) -> list[dict[str, Any]]:
    """Generate tight, melodic indie-rock 8th-note basslines."""
    notes: list[dict[str, Any]] = []
    for start, dur, root, fifth in spec:
        steps = int(round(dur / 0.5))
        for i in range(steps):
            sb = start + i * 0.5
            if not drive and i % 2 == 1 and i != steps - 1:
                continue
            p = fifth if (i == steps - 1 and steps >= 4) else root
            vel = 112 if i == 0 else (98 if i % 2 == 0 else 84)
            n_dur = 0.44 if (drive or i == steps - 1) else 0.90
            notes.append(_nt(sb, n_dur, p, vel))
    return notes


def _make_bass_verse_8bar() -> list[dict[str, Any]]:
    return _make_bass_8ths([
        (0.0, 4.0, 36, 43),   # C2 / G2
        (4.0, 4.0, 36, 39),   # C2 / Eb2
        (8.0, 4.0, 44, 39),   # Ab2 / Eb2
        (12.0, 4.0, 46, 41),  # Bb2 / F2
        (16.0, 4.0, 36, 43),  # C2 / G2
        (20.0, 4.0, 44, 39),  # Ab2 / Eb2
        (24.0, 4.0, 41, 48),  # F2 / C3
        (28.0, 4.0, 43, 38),  # G2 / D2
    ], drive=False)


def _make_bass_prechorus_4bar() -> list[dict[str, Any]]:
    return _make_bass_8ths([
        (0.0, 4.0, 44, 39),   # Ab2 / Eb2
        (4.0, 4.0, 46, 41),   # Bb2 / F2
        (8.0, 4.0, 48, 43),   # C3 / G2
        (12.0, 2.5, 43, 43),  # G2 -> stop at beat 14.5!
    ], drive=True)


def _make_bass_motif_a_4bar() -> list[dict[str, Any]]:
    return _make_bass_8ths([
        (0.0, 4.0, 36, 43),   # Cm (C2 / G2)
        (4.0, 4.0, 44, 39),   # Ab (Ab2 / Eb2)
        (8.0, 4.0, 46, 41),   # Bb (Bb2 / F2)
        (12.0, 4.0, 43, 38),  # Gm (G2 / D2)
    ], drive=True)


def _make_bass_motif_b_3bar() -> list[dict[str, Any]]:
    return _make_bass_8ths([
        (0.0, 2.0, 39, 46),   # Eb2 / Bb2
        (2.0, 2.0, 44, 39),   # Ab2 / Eb2
        (4.0, 2.0, 43, 48),   # G2 / C3 (Cm/G)
        (6.0, 2.0, 41, 48),   # F2 / C3 (Fm7)
        (8.0, 2.5, 36, 43),   # C2 / G2 (Cm)
        (10.5, 1.5, 43, 43),  # G2 turnaround
    ], drive=True)


def _make_bass_build_4bar() -> list[dict[str, Any]]:
    return _make_bass_8ths([
        (0.0, 4.0, 44, 46),
        (4.0, 4.0, 46, 48),
        (8.0, 4.0, 48, 43),
        (12.0, 4.0, 43, 43),
    ], drive=True)


def _make_chord_comp(chords: list[tuple[float, float, list[int]]], *, rhythmic: bool = False, vel: int = 82) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for sb, dur, ps in chords:
        if rhythmic and dur >= 4.0:
            for off, d, v_off in ((0.0, 1.35, 4), (1.5, 0.90, -6), (2.5, 1.35, 0)):
                for p in ps:
                    notes.append(_nt(sb + off, d, p, vel + v_off))
        else:
            for p in ps:
                notes.append(_nt(sb, max(0.5, dur - 0.15), p, vel))
    return notes


def _make_polysaw_motif_a_4bar() -> list[dict[str, Any]]:
    """Wide syncopated Chorus synth stabs carved strictly around vocal register."""
    chords = [
        (0.0, [60, 67, 72]),   # C4 G4 C5
        (4.0, [56, 63, 68]),   # Ab3 Eb4 Ab4
        (8.0, [58, 65, 70]),   # Bb3 F4 Bb4
        (12.0, [55, 62, 67]),  # G3 D4 G4
    ]
    notes: list[dict[str, Any]] = []
    for sb, ps in chords:
        for off, d, v in ((0.0, 0.75, 92), (1.5, 0.45, 78), (2.5, 0.75, 86)):
            for p in ps:
                notes.append(_nt(sb + off, d, p, v))
    return notes


def _make_polysaw_turnaround_4bar() -> list[dict[str, Any]]:
    """Punchy 4-bar synth riff bridging Chorus 1 -> Verse 2 (echoes Eb5-C5 motif!)."""
    notes: list[dict[str, Any]] = []
    seq = [
        (0.0, 0.40, 75, 96), (0.5, 0.40, 72, 86), (1.0, 0.40, 79, 98), (1.5, 0.40, 75, 88),
        (2.0, 0.75, 72, 92), (3.0, 0.45, 74, 88), (3.5, 0.45, 75, 94),
        (4.0, 0.40, 75, 94), (4.5, 0.40, 72, 84), (5.0, 0.80, 68, 92), (6.0, 0.80, 72, 90), (7.0, 0.75, 75, 92),
        (8.0, 0.40, 74, 96), (8.5, 0.40, 70, 86), (9.0, 0.80, 77, 98), (10.0, 0.80, 74, 92), (11.0, 0.80, 70, 88),
        (12.0, 1.50, 67, 92), (14.0, 0.45, 70, 84), (14.5, 0.45, 72, 88), (15.0, 0.75, 74, 92),
    ]
    for sb, d, p, v in seq:
        notes.append(_nt(sb, d, p, v))
    return notes


def _make_spiccato_8ths(chords: list[tuple[float, float, list[int]]], *, octave: int = 12) -> list[dict[str, Any]]:
    """Driving spiccato string 8th ostinato for Pre-Chorus & big Choruses."""
    notes: list[dict[str, Any]] = []
    for sb, dur, ps in chords:
        # Use top 2 notes of voicing shifted up for airy string sparkle
        top = [p + octave for p in ps[-2:]]
        steps = int(round(dur / 0.5))
        for i in range(steps):
            v = 96 if i % 4 == 0 else (84 if i % 2 == 0 else 68)
            for p in top:
                notes.append(_nt(sb + i * 0.5, 0.22, p, v))
    return notes


def _make_tambourine_4bar() -> list[dict[str, Any]]:
    """Bright 16th/8th tambourine & shaker pattern (`gestate_shaker_bells_v1`: 54=Tambourine, 70=Maracas)."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        for sub in range(8):
            notes.append(_nt(b + sub * 0.5, 0.20, 70, 84 if sub % 2 == 0 else 62))
        notes.append(_nt(b + 1.0, 0.30, 54, 96))
        notes.append(_nt(b + 3.0, 0.30, 54, 102))
    return notes


def _make_tambourine_3bar() -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for bar in range(3):
        b = bar * 4.0
        for sub in range(8):
            notes.append(_nt(b + sub * 0.5, 0.20, 70, 86 if sub % 2 == 0 else 64))
        notes.append(_nt(b + 1.0, 0.30, 54, 98))
        notes.append(_nt(b + 3.0, 0.30, 54, 104))
    return notes


def _make_violin_bridge_8bar() -> list[dict[str, Any]]:
    """8-bar MPE Solo Violin counterline weaving beneath & above the Whisper->Belt Bridge."""
    return [
        _nt(0.0, 3.5, 68, 74, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 32, "rate_hz": 5.2}]),
        _nt(4.0, 3.5, 67, 78, shells=[{"type": "vibrato", "depth_cents": 34, "rate_hz": 5.3}]),
        _nt(8.0, 3.5, 65, 80, shells=[{"type": "slide", "in_st": 2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 36, "rate_hz": 5.3}]),
        _nt(12.0, 3.5, 67, 82, shells=[{"type": "vibrato", "depth_cents": 34, "rate_hz": 5.2}]),
        _nt(16.0, 3.5, 72, 92, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 40, "rate_hz": 5.5}]),
        _nt(20.0, 3.5, 75, 98, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 44, "rate_hz": 5.6}]),
        _nt(24.0, 3.5, 77, 106, shells=[{"type": "vibrato", "depth_cents": 46, "rate_hz": 5.7}]),
        _nt(28.0, 3.8, 79, 114, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 50, "rate_hz": 5.8}]),
    ]


def _make_violin_solo_4bar() -> list[dict[str, Any]]:
    """4-bar soaring MPE Solo Violin melody transforming Motif A in the Instrumental Solo!"""
    return [
        _nt(0.0, 1.5, 75, 106, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 42, "rate_hz": 5.6}]),
        _nt(1.5, 0.5, 72, 96),
        _nt(2.0, 1.5, 79, 112, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 46, "rate_hz": 5.7}]),
        _nt(3.5, 0.5, 75, 98),
        _nt(4.0, 2.0, 80, 114, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 48, "rate_hz": 5.8}]),
        _nt(6.0, 1.0, 79, 104),
        _nt(7.0, 1.25, 75, 100),
        _nt(8.5, 1.5, 74, 106, shells=[{"type": "vibrato", "depth_cents": 44, "rate_hz": 5.6}]),
        _nt(10.0, 1.0, 72, 98),
        _nt(11.0, 1.0, 70, 96),
        _nt(12.0, 3.5, 67, 102, shells=[{"type": "vibrato", "depth_cents": 40, "rate_hz": 5.4}, {"type": "fall", "out_st": -2.0}]),
    ]


def _make_violin_motif_b_3bar() -> list[dict[str, Any]]:
    """3-bar soaring high-octave MPE Violin harmony over Motif B."""
    return [
        _nt(0.0, 1.8, 82, 102, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 42, "rate_hz": 5.6}]),
        _nt(2.0, 1.8, 80, 100, shells=[{"type": "vibrato", "depth_cents": 40, "rate_hz": 5.5}]),
        _nt(4.0, 1.8, 79, 98, shells=[{"type": "vibrato", "depth_cents": 40, "rate_hz": 5.5}]),
        _nt(6.0, 1.5, 77, 96, shells=[{"type": "vibrato", "depth_cents": 38, "rate_hz": 5.4}]),
        _nt(7.5, 1.0, 75, 92),
        _nt(8.5, 2.8, 79, 104, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 44, "rate_hz": 5.6}, {"type": "fall", "out_st": -2.0}]),
    ]


def _make_piano_outro_ending(motif_a_notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Henri's exact Motif A with a warm resolving low Cm chord softly supporting the final G4."""
    notes = [dict(n) for n in motif_a_notes]
    notes.extend([
        _nt(12.5, 3.2, 48, 56),  # C3
        _nt(12.5, 3.2, 55, 52),  # G3
        _nt(12.5, 3.2, 63, 50),  # Eb4
    ])
    return notes


def _set_notes(app: StudioApp, pid: str, notes: list[dict[str, Any]], *, extra_payload: dict[str, Any] | None = None) -> None:
    p = app.graph.get(pid).payload_copy()
    p["notes"] = notes
    if extra_payload:
        p.update(extra_payload)
    app.update_node(pid, {"payload": p})


def _verify_vocal(name: str, notes: list[dict[str, Any]], lyrics: str) -> None:
    syls = syllabify_text(lyrics)
    assert len(syls) == len(notes), f"[{name}] syllable mismatch: {len(syls)} syls vs {len(notes)} notes ({syls})"
    rep = align_lyrics_to_notes(lyrics, notes)
    assert rep.status == "exact" and not rep.overflow_syllables, (
        f"[{name}] alignment not exact: status={rep.status} syls={rep.syllable_count} notes={rep.note_count} warnings={rep.warnings}"
    )


def _make_motif_b_vocal_legato(motif_b_piano: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Preserve Henri's exact Motif B pitches and start beats, extending the 4 ultra-short
    (0.167b = 72 ms) piano pickup notes to legato vocal durations (~0.40–0.48b) so Finnish
    closed syllables ('kaik-ki', 'vilk-kuu', 'kier-tää', 'ym-pä-ri pään') articulate crisply."""
    notes = _transpose_notes(motif_b_piano, 0, min_vel=94)
    for i in range(len(notes) - 1):
        sb = float(notes[i]["start_beat"])
        nxt = float(notes[i + 1]["start_beat"])
        gap = nxt - sb
        if float(notes[i]["dur_beats"]) < 0.35 and gap > 0.30:
            notes[i]["dur_beats"] = round(min(0.48, gap - 0.02), 4)
    return notes


def build_song(project_dir: Path, *, render: bool = True, bounce: bool = True) -> Path:
    motif_a_piano, motif_b_piano = _load_henri_motifs()
    motif_a_vocal = _transpose_notes(motif_a_piano, -12, min_vel=86)
    motif_b_vocal = _make_motif_b_vocal_legato(motif_b_piano)  # Bb4..Eb4 soaring chorus belt!

    # Verify 100% 1:1 Finnish syllable alignment BEFORE creating anything!
    v1_notes = _vocal_verse1_8bar()
    v2_notes = _vocal_verse2_8bar()
    pc_notes = _vocal_prechorus_4bar()
    br_notes = _vocal_bridge_8bar()
    _verify_vocal("Motif A Vocal", motif_a_vocal, MOTIF_A_LYRICS)
    _verify_vocal("Motif B Vocal", motif_b_vocal, MOTIF_B_LYRICS)
    _verify_vocal("Verse 1", v1_notes, VERSE1_LYRICS)
    _verify_vocal("Verse 2", v2_notes, VERSE2_LYRICS)
    _verify_vocal("Pre-Chorus 1", pc_notes, PRECHORUS1_LYRICS)
    _verify_vocal("Pre-Chorus 2", pc_notes, PRECHORUS2_LYRICS)
    _verify_vocal("Bridge", br_notes, BRIDGE_LYRICS)
    print("✓ Verified 1:1 Finnish syllable alignment across all 7 vocal phrases!")

    if project_dir.exists():
        shutil.rmtree(project_dir)
    app = StudioApp(project_dir)
    bus = CommandBus(app)
    g = app.graph

    # Clean starter nodes except project + bpm/key
    keep_ids = {n.id for n in g.nodes(kind="project")}
    for tag_k in ("project.bpm", "project.key"):
        tn = g.get_tag_node(tag_k)
        if tn is not None:
            keep_ids.add(tn.id)
    for kind in ("track", "mix_board", "mix_channel", "fx_chain", "realization", "curve", "phrase", "voice", "text", "decimal"):
        for n in list(g.nodes(kind=kind)):
            if n.id in keep_ids:
                continue
            try:
                g.delete_node(n.id)
            except Exception:
                pass

    bus.execute(f"node.set #project.bpm {BPM}")
    bus.execute(f'node.set #project.key "{KEY}"')
    g.create_node("text", {"value": "Yli hilseen", "language": "fi", "role": "title"}, name="Song Title", label="Yli hilseen")
    g.create_node(
        "text",
        {
            "value": (
                "Ydin (koskematon): Henrin alkuperäiset 4 tahdin 'Night Piano Motif' (mikä on nyt / yli hilseen) "
                "ja epäsymmetrinen 3 tahdin 'Night Piano Motif 2' (Bb-Ab-G-F-Eb-G) säilytetty täsmälleen "
                "sellaisenaan kertosäkeen, intron, soolon ja outron selkärankana (138 BPM, C-molli, 105 tahtia)."
            ),
            "language": "fi",
            "role": "story",
        },
        name="Song Notes",
        label="Biisin ydin & rakenne",
    )

    # ── 1. Voices ────────────────────────────────────────────────────────────
    ref_s = str(SINGER_REF) if SINGER_REF.is_file() else ""
    v_voc_int = str(bus.execute(
        f'voice.create name="Laulu (Intiimi)" role=vocal engine=finnish_svs model=finnish_svs_v3 ref="{ref_s}"'
    ).data["node"]["id"])
    bus.execute(f"voice.update {v_voc_int} vocal_loudness=0.68 vocal_effort=0.48 vocal_breathiness=0.38")

    v_voc_belt = str(bus.execute(
        f'voice.create name="Laulu (Kertosäe)" role=vocal engine=finnish_svs model=finnish_svs_v3 ref="{ref_s}"'
    ).data["node"]["id"])
    bus.execute(f"voice.update {v_voc_belt} vocal_loudness=0.88 vocal_effort=0.78 vocal_breathiness=0.16")

    v_voc_ramp = str(bus.execute(
        f'voice.create name="Laulu (Bridge Ramp)" role=vocal engine=finnish_svs model=finnish_svs_v3 ref="{ref_s}"'
    ).data["node"]["id"])

    v_voc_choir = str(bus.execute(
        f'voice.create name="Taustakuoro (SVS 3v)" role=vocal engine=finnish_svs model=finnish_svs_v3 ref="{ref_s}"'
    ).data["node"]["id"])
    bus.execute(f"voice.update {v_voc_choir} choir_voices=3 choir_section=female choir_spread=0.65 vocal_loudness=0.82 vocal_effort=0.72 vocal_breathiness=0.20")

    v_piano_solo = str(bus.execute(
        'voice.create name="Grand Piano (Solo)" role=instrument engine=stem_synth model=stem_synth_v2 instrument=piano'
    ).data["node"]["id"])

    v_piano_band = str(bus.execute(
        'voice.create name="Grand Piano (Band)" role=instrument engine=stem_synth model=stem_synth_v2 instrument=piano stem_context=true'
    ).data["node"]["id"])

    v_drums = str(bus.execute(
        'voice.create name="Neurorummut (Stem v2)" role=instrument engine=stem_synth model=stem_synth_v2 instrument=drums'
    ).data["node"]["id"])

    v_bass = str(bus.execute(
        'voice.create name="Basso (Stem v2 Ctx)" role=instrument engine=stem_synth model=stem_synth_v2 instrument=bass stem_context=true'
    ).data["node"]["id"])

    v_violin = str(bus.execute(
        'voice.create name="MPE-Viulu (Stem v2)" role=instrument engine=stem_synth model=stem_synth_v2 instrument=violin'
    ).data["node"]["id"])

    v_rhodes = str(bus.execute(
        'voice.create name="Rhodes (WASM)" role=instrument engine=wasm_synth cartridge=gestate_epiano_v1'
    ).data["node"]["id"])
    vp_rh = g.get(v_rhodes).payload_copy()
    vp_rh["default_params"] = {**dict(vp_rh.get("default_params") or {}), "tine_amt": 0.45, "warmth": 0.62, "tremolo": 0.28, "reverb_mix": 0.24}
    app.update_node(v_rhodes, {"payload": vp_rh})

    v_polysaw = str(bus.execute(
        'voice.create name="Polysaw Synth (WASM)" role=instrument engine=wasm_synth cartridge=gestate_polysaw_v1'
    ).data["node"]["id"])
    vp_ps = g.get(v_polysaw).payload_copy()
    vp_ps["default_params"] = {**dict(vp_ps.get("default_params") or {}), "cutoff": 0.54, "resonance": 0.34, "detune": 0.38, "drive_amt": 0.14}
    app.update_node(v_polysaw, {"payload": vp_ps})

    v_spicc = str(bus.execute(
        'voice.create name="Spiccato Jouset (WASM)" role=instrument engine=wasm_synth cartridge=gestate_string_spiccato_v1'
    ).data["node"]["id"])
    vp_sp = g.get(v_spicc).payload_copy()
    vp_sp["default_params"] = {**dict(vp_sp.get("default_params") or {}), "bite": 0.56, "tight": 0.72, "section_amt": 0.62, "tone": 0.52, "hall": 0.34}
    app.update_node(v_spicc, {"payload": vp_sp})

    v_choir_pad = str(bus.execute(
        'voice.create name="Kuorohalo Pad (WASM)" role=instrument engine=wasm_synth cartridge=gestate_choir_v1'
    ).data["node"]["id"])
    vp_cp = g.get(v_choir_pad).payload_copy()
    vp_cp["default_params"] = {**dict(vp_cp.get("default_params") or {}), "vowel": 0.36, "tract": 0.52, "ensemble": 0.70, "breath": 0.24, "hall": 0.56}
    app.update_node(v_choir_pad, {"payload": vp_cp})

    v_tamb = str(bus.execute(
        'voice.create name="Tamburiini & Shaker" role=instrument engine=wasm_synth cartridge=gestate_shaker_bells_v1'
    ).data["node"]["id"])

    # ── 2. Phrases ───────────────────────────────────────────────────────────
    def mk_phrase(name: str, bars: int, notes: list[dict[str, Any]], *, lyrics: str = "", extra: dict[str, Any] | None = None) -> str:
        cmd = f'phrase.create name="{name}" bars={bars}'
        pid = str(bus.execute(cmd).data["node"]["id"])
        ep = dict(extra or {})
        if lyrics:
            ep["lyrics_text"] = lyrics
            ep["language"] = "fi"
        _set_notes(app, pid, notes, extra_payload=ep)
        return pid

    # Henri's canonical untouched melodies!
    p_pi_motif_a = mk_phrase("Henri Motif A (Piano)", 4, motif_a_piano, lyrics=MOTIF_A_LYRICS)
    p_pi_motif_b = mk_phrase("Henri Motif B (Piano 3b)", 3, motif_b_piano)
    p_pi_outro = mk_phrase("Henri Motif A (Outro Cm)", 4, _make_piano_outro_ending(motif_a_piano))
    p_pi_turn = mk_phrase("Piano: Turnaround Chords", 4, _make_chord_comp(CHORDS_MOTIF_A, rhythmic=True, vel=82))
    p_pi_v2_sparkle = mk_phrase("Piano: Verse 2 Comp", 8, _make_chord_comp(CHORDS_VERSE, rhythmic=True, vel=76))

    # Vocal phrases (100% 1:1 Finnish syllabification!)
    p_voc_motif_a = mk_phrase("Laulu: Motif A (Yli hilseen)", 4, motif_a_vocal, lyrics=MOTIF_A_LYRICS)
    p_voc_motif_b = mk_phrase("Laulu: Motif B (Kaikki vilkkuu)", 3, motif_b_vocal, lyrics=MOTIF_B_LYRICS)
    p_voc_v1 = mk_phrase("Laulu: Säkeistö 1", 8, v1_notes, lyrics=VERSE1_LYRICS)
    p_voc_v2 = mk_phrase("Laulu: Säkeistö 2", 8, v2_notes, lyrics=VERSE2_LYRICS)
    p_voc_pc1 = mk_phrase("Laulu: Pre-Chorus 1", 4, pc_notes, lyrics=PRECHORUS1_LYRICS)
    p_voc_pc2 = mk_phrase("Laulu: Pre-Chorus 2", 4, pc_notes, lyrics=PRECHORUS2_LYRICS)
    p_voc_br = mk_phrase("Laulu: Bridge (Kuiskaus->Belt)", 8, br_notes, lyrics=BRIDGE_LYRICS)

    # SVS v3 continuous emotional curves on the 8-bar Bridge (32 beats)!
    assert bus.execute(f"phrase.add_auto {p_voc_br} param=vocal.loudness beat=0 dur=32 from=0.34 to=0.95").ok
    assert bus.execute(f"phrase.add_auto {p_voc_br} param=vocal.effort beat=0 dur=32 from=0.38 to=0.90").ok
    assert bus.execute(f"phrase.add_auto {p_voc_br} param=vocal.breathiness beat=0 dur=32 from=0.54 to=0.14").ok

    # Drums
    p_dr_in = mk_phrase("Rummut: Intro Pickup (4b)", 4, _make_drums_intro_pickup_4bar(), extra={"view_mode": "steps"})
    p_dr_v = mk_phrase("Rummut: Säkeistö", 4, _make_drums_verse_4bar(), extra={"view_mode": "steps"})
    p_dr_pc = mk_phrase("Rummut: Pre-Chorus Build", 4, _make_drums_prechorus_4bar(), extra={"view_mode": "steps"})
    p_dr_ca = mk_phrase("Rummut: Kertosäe A", 4, _make_drums_chorus_a_4bar(), extra={"view_mode": "steps"})
    p_dr_cb = mk_phrase("Rummut: Kertosäe B (3b)", 3, _make_drums_chorus_b_3bar(), extra={"view_mode": "steps"})
    p_dr_br = mk_phrase("Rummut: Bridge Build", 4, _make_drums_bridge_build_4bar(), extra={"view_mode": "steps"})

    # Bass
    p_ba_v = mk_phrase("Basso: Säkeistö (8b)", 8, _make_bass_verse_8bar())
    p_ba_pc = mk_phrase("Basso: Pre-Chorus", 4, _make_bass_prechorus_4bar())
    p_ba_ca = mk_phrase("Basso: Motif A (4b)", 4, _make_bass_motif_a_4bar())
    p_ba_cb = mk_phrase("Basso: Motif B (3b)", 3, _make_bass_motif_b_3bar())
    p_ba_br = mk_phrase("Basso: Bridge Build", 4, _make_bass_build_4bar())

    # Rhodes, Polysaw, Spiccato, Choir Halo, Violin, Tambourine
    p_rh_in = mk_phrase("Rhodes: Intro (4b)", 4, _make_chord_comp(CHORDS_INTRO, rhythmic=True, vel=76))
    p_rh_v = mk_phrase("Rhodes: Säkeistö (8b)", 8, _make_chord_comp(CHORDS_VERSE, rhythmic=True, vel=80))
    p_rh_br = mk_phrase("Rhodes: Bridge (8b)", 8, _make_chord_comp(CHORDS_BRIDGE, rhythmic=False, vel=76))
    p_rh_cb = mk_phrase("Rhodes: Motif B (3b)", 3, _make_chord_comp(CHORDS_MOTIF_B, rhythmic=False, vel=74))

    p_ps_ca = mk_phrase("Polysaw: Motif A Stabs", 4, _make_polysaw_motif_a_4bar())
    p_ps_turn = mk_phrase("Polysaw: Turnaround Riff", 4, _make_polysaw_turnaround_4bar())

    p_sp_pc = mk_phrase("Spiccato: Pre-Chorus", 4, _make_spiccato_8ths(CHORDS_PRECHORUS, octave=12))
    p_sp_ca = mk_phrase("Spiccato: Motif A", 4, _make_spiccato_8ths(CHORDS_MOTIF_A, octave=12))
    p_sp_cb = mk_phrase("Spiccato: Motif B (3b)", 3, _make_spiccato_8ths(CHORDS_MOTIF_B, octave=12))
    p_sp_br = mk_phrase("Spiccato: Bridge Build", 4, _make_spiccato_8ths(CHORDS_PRECHORUS, octave=12))

    p_ch_ca = mk_phrase("Kuorohalo: Motif A", 4, _make_chord_comp([(b, d, [p + 12 for p in ps[1:]]) for b, d, ps in CHORDS_MOTIF_A], vel=72))
    p_ch_cb = mk_phrase("Kuorohalo: Motif B (3b)", 3, _make_chord_comp([(b, d, [p + 12 for p in ps[1:]]) for b, d, ps in CHORDS_MOTIF_B], vel=70))
    p_ch_out = mk_phrase(
        "Kuorohalo: Outro (Cm)",
        4,
        _make_chord_comp(
            [
                (0.0, 4.0, [67, 72, 75]),   # Cm
                (4.0, 4.0, [63, 68, 72]),   # Ab
                (8.0, 4.0, [65, 70, 77]),   # Bb5 (open fifth, zero D5/Eb5 rub!)
                (12.0, 4.0, [67, 72, 75]),  # Cm final resolution!
            ],
            vel=68,
        ),
    )
    p_ch_br = mk_phrase("Kuorohalo: Bridge (8b)", 8, _make_chord_comp([(b, d, [p + 12 for p in ps[:2]]) for b, d, ps in CHORDS_BRIDGE], vel=72))
    assert bus.execute(f"phrase.add_auto {p_ch_br} param=knob.vowel beat=0 dur=32 from=0.22 to=0.78").ok

    p_vn_br = mk_phrase("Viulu MPE: Bridge (8b)", 8, _make_violin_bridge_8bar())
    p_vn_solo = mk_phrase("Viulu MPE: Solo Motif A", 4, _make_violin_solo_4bar())
    p_vn_cb = mk_phrase("Viulu MPE: Motif B (3b)", 3, _make_violin_motif_b_3bar())

    p_tb_4 = mk_phrase("Tamburiini: 4b", 4, _make_tambourine_4bar(), extra={"view_mode": "steps"})
    p_tb_3 = mk_phrase("Tamburiini: 3b", 3, _make_tambourine_3bar(), extra={"view_mode": "steps"})

    # ── 3. Mixer & Sends ─────────────────────────────────────────────────────
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, name=lbl, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"preset": preset, "modules": mods}, name=lbl, label=lbl).id

    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Studio Room (Send)",
            "channel_key": "room_send",
            "is_bus": True,
            "gain_node_id": _dec(-3.5, "dB", "Room Gain"),
            "pan_node_id": _dec(0.0, "pan", "Room Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 220},
                    {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 1.9},
                ],
                "custom",
                "Studio Room FX",
            ),
        },
        node_id="ch_hall",
        name="Studio Room (Send)",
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

    ch_voc = mk_ch("ch_voc", "vocal", "Laulu (Lead)", 1.5, 0.0, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 105},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 1.5, "high_db": 1.8},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.2, "attack_ms": 8.0, "release_ms": 110.0},
    ])
    ch_bv = mk_ch("ch_bv", "backing_vocal", "Taustakuoro (SVS)", -3.8, 0.0, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 160},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -0.5, "high_db": 1.5},
        {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 3.0, "attack_ms": 12.0, "release_ms": 130.0},
    ])
    ch_piano = mk_ch("ch_piano", "piano", "Grand Piano", -3.0, -0.18, 0.22, FX_ROLE_PRESETS["warm_piano"])
    ch_violin = mk_ch("ch_violin", "violin", "MPE-Viulu", -4.5, 0.22, 0.32, [
        {"type": "hpf", "enabled": True, "freq_hz": 160},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 0.4, "high_db": 1.4},
    ])
    ch_rhodes = mk_ch("ch_rhodes", "rhodes", "Rhodes Keys", -6.2, 0.26, 0.22, [
        {"type": "hpf", "enabled": True, "freq_hz": 130},
        {"type": "eq3", "enabled": True, "low_db": -1.2, "mid_db": -1.2, "high_db": 0.8},
    ])
    ch_synth = mk_ch("ch_synth", "synth", "Polysaw Synth", -7.0, 0.34, 0.20, [
        {"type": "hpf", "enabled": True, "freq_hz": 220},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -1.2, "high_db": 1.0},
    ])
    ch_spicc = mk_ch("ch_spicc", "spiccato", "Spiccato Jouset", -8.8, -0.34, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 240},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -0.8, "high_db": 1.2},
    ])
    ch_pad = mk_ch("ch_pad", "choir_pad", "Kuorohalo Pad", -9.5, 0.0, 0.40, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -2.0, "high_db": 1.0},
    ])
    ch_tamb = mk_ch("ch_tamb", "tambourine", "Tamburiini & Shaker", -8.5, -0.28, 0.16, [
        {"type": "hpf", "enabled": True, "freq_hz": 650},
    ])
    ch_bass = mk_ch("ch_bass", "bass", "Basso (Stem v2)", -2.2, 0.0, 0.04, [
        {"type": "hpf", "enabled": True, "freq_hz": 32},
        {"type": "eq3", "enabled": True, "low_db": 1.6, "mid_db": -1.8, "high_db": -2.0},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 3.4, "attack_ms": 14.0, "release_ms": 115.0},
    ])
    ch_drums = mk_ch("ch_drums", "drums", "Neurorummut", -1.4, 0.0, 0.10, [
        {"type": "hpf", "enabled": True, "freq_hz": 28},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.8, "attack_ms": 10.0, "release_ms": 95.0},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Yli hilseen Master",
            "channel_ids": [ch_voc, ch_bv, ch_piano, ch_violin, ch_rhodes, ch_synth, ch_spicc, ch_pad, ch_tamb, ch_bass, ch_drums, ch_hall],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-13.5, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 28},
                    {"type": "comp", "enabled": True, "threshold_db": -12.0, "ratio": 2.0, "attack_ms": 18.0, "release_ms": 140.0},
                    {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
                ],
                "master",
                "Master Bus FX",
            ),
        },
        node_id="mix_master",
        name="Yli hilseen Master",
    )
    g.bind_tag("project.master", "mix_master")

    # ── 4. Track Layout (102 Bars = 408 Beats @ 138 BPM ≈ 2:57) ──────────────
    lanes = [
        {"lane_id": "vocal", "label": "Laulu (SVS v3)", "default_channel": "vocal"},
        {"lane_id": "backing_vocal", "label": "Taustakuoro (SVS)", "default_channel": "backing_vocal"},
        {"lane_id": "piano", "label": "Grand Piano (Henri)", "default_channel": "piano"},
        {"lane_id": "violin", "label": "MPE-Viulu (Stem v2)", "default_channel": "violin"},
        {"lane_id": "rhodes", "label": "Rhodes Keys", "default_channel": "rhodes"},
        {"lane_id": "synth", "label": "Polysaw Synth", "default_channel": "synth"},
        {"lane_id": "spiccato", "label": "Spiccato Jouset", "default_channel": "spiccato"},
        {"lane_id": "choir_pad", "label": "Kuorohalo Pad", "default_channel": "choir_pad"},
        {"lane_id": "tambourine", "label": "Tamburiini & Shaker", "default_channel": "tambourine"},
        {"lane_id": "bass", "label": "Basso (Stem v2)", "default_channel": "bass"},
        {"lane_id": "drums", "label": "Neurorummut", "default_channel": "drums"},
    ]
    markers = [
        {"beat": 0, "label": "1. Intro (Yö-Rhodes 4b)", "color": "#38BDF8"},
        {"beat": 16, "label": "2. Säkeistö 1", "color": "#F59E0B"},
        {"beat": 48, "label": "3. Pre-Chorus 1", "color": "#FB923C"},
        {"beat": 64, "label": "4. Kertosäe 1 (4+3+4)", "color": "#34D399"},
        {"beat": 108, "label": "5. Turnaround", "color": "#60A5FA"},
        {"beat": 124, "label": "6. Säkeistö 2", "color": "#F59E0B"},
        {"beat": 156, "label": "7. Pre-Chorus 2", "color": "#FB923C"},
        {"beat": 172, "label": "8. Kertosäe 2 (+Kuoro)", "color": "#22C55E"},
        {"beat": 216, "label": "9. Bridge (Kuiskaus->Belt)", "color": "#C084FC"},
        {"beat": 248, "label": "10. Build + Viulusoolo", "color": "#E879F9"},
        {"beat": 292, "label": "11. Finaalikertosäe (Tupla!)", "color": "#10B981"},
        {"beat": 364, "label": "12. Outro (Takaisin pianoon)", "color": "#94A3B8"},
    ]
    main_tr = g.create_node(
        "track",
        {"name": "Yli hilseen", "length_bars": 102, "markers": markers, "lanes": lanes, "clips": []},
        node_id="track_song",
        name="Yli hilseen",
        metadata={"active": True},
    )
    g.bind_tag("project.active_track", main_tr.id)
    g.bind_tag("project.arrangement", main_tr.id)

    def _add_clip(
        cid: str,
        src_id: str,
        lane: str,
        beat: float,
        *,
        voice_id: str = "",
        gain_db: float = 0.0,
        fade_in: float = 0.0,
        fade_out: float = 0.0,
    ) -> None:
        # Preserve clean 4-bar intro (beats 0..16): any legacy >=28 section beat shifts -12 beats!
        eff_beat = beat - 12.0 if (beat >= 28.0 and not cid.startswith("in_")) else beat
        tp = g.get(main_tr.id).payload_copy()
        cl: dict[str, Any] = {
            "clip_id": cid,
            "source_node_id": src_id,
            "lane_id": lane,
            "channel": lane,
            "start_beat": str(int(eff_beat) if float(eff_beat).is_integer() else eff_beat),
            "gain_db": str(gain_db),
        }
        if voice_id:
            cl["voice_node_id"] = voice_id
        if fade_in > 0:
            cl["fade_in_sec"] = str(fade_in)
        if fade_out > 0:
            cl["fade_out_sec"] = str(fade_out)
        tp["clips"] = list(tp.get("clips") or []) + [cl]
        g.update_node(main_tr.id, payload=tp)

    def _remove_clip(cid: str) -> None:
        tp = g.get(main_tr.id).payload_copy()
        tp["clips"] = [c for c in tp.get("clips") or [] if c.get("clip_id") != cid]
        g.update_node(main_tr.id, payload=tp)

    def _ren(pid: str, vid: str, seed: int = 42, eng: str | None = None) -> str:
        r = bus.execute(format_command("render.run", pid, vid, seed=seed, engine=eng))
        assert r.ok, f"Render failed ({pid}, {vid}): {r.error}"
        nid = str(r.data["node"]["id"])
        m = r.data["node"]["payload"].get("metrics") or {}
        print(
            f"  [RENDER] {g.get(pid).name:30s} -> {nid} "
            f"(eng={m.get('engine_id', eng)} ctx={m.get('used_context')} mpe={m.get('native_mpe')} "
            f"oct={m.get('oct_fold')} gen={m.get('gen_sec')}s)"
        )
        return nid

    if not render:
        # Place draft clips directly so `studio_info.py` can inspect vertical harmony across all 105 bars!
        def _place_all(src: dict[str, tuple[str, str]]) -> None:
            def _dc(cid: str, key: str, lane: str, beat: float, **kw: Any) -> None:
                pid, vid = src[key]
                _add_clip(cid, pid, lane, beat, voice_id=vid, **kw)
            # 1. Intro (0..16: 4-bar Nocturnal Rhodes + Choir Halo + soft Bass/Drum build)
            _dc("in_rh", "rh_in", "rhodes", 0.0, gain_db=1.2, fade_in=0.15)
            _dc("in_pad", "ch_ca", "choir_pad", 0.0, gain_db=-1.5, fade_in=0.8)
            _dc("in_ba", "ba_ca", "bass", 0.0, gain_db=-2.2, fade_in=1.6)
            _dc("in_dr", "dr_in", "drums", 0.0)
            # 2. Verse 1 (16..48; _add_clip shifts legacy >=28 beats by -12)
            _dc("v1_voc", "voc_v1", "vocal", 28.0)
            _dc("v1_dr1", "dr_v", "drums", 28.0)
            _dc("v1_dr2", "dr_v", "drums", 44.0)
            _dc("v1_ba", "ba_v", "bass", 28.0)
            _dc("v1_rh", "rh_v", "rhodes", 28.0)
            # 3. Pre-Chorus 1 (60..76)
            _dc("pc1_voc", "voc_pc1", "vocal", 60.0)
            _dc("pc1_dr", "dr_pc", "drums", 60.0)
            _dc("pc1_ba", "ba_pc", "bass", 60.0)
            _dc("pc1_sp", "sp_pc", "spiccato", 60.0)
            # 4. Chorus 1 (76..120: 4 + 3 + 4)
            _dc("c1_voc_a1", "voc_ca", "vocal", 76.0)
            _dc("c1_voc_b", "voc_cb", "vocal", 92.0)
            _dc("c1_voc_a2", "voc_ca", "vocal", 104.0)
            _dc("c1_pi_a1", "pi_band_a", "piano", 76.0)
            _dc("c1_pi_b", "pi_band_b", "piano", 92.0)
            _dc("c1_pi_a2", "pi_band_a", "piano", 104.0)
            _dc("c1_dr_a1", "dr_ca", "drums", 76.0)
            _dc("c1_dr_b", "dr_cb", "drums", 92.0)
            _dc("c1_dr_a2", "dr_ca", "drums", 104.0)
            _dc("c1_ba_a1", "ba_ca", "bass", 76.0)
            _dc("c1_ba_b", "ba_cb", "bass", 92.0)
            _dc("c1_ba_a2", "ba_ca", "bass", 104.0)
            _dc("c1_ps_a1", "ps_ca", "synth", 76.0)
            _dc("c1_ps_a2", "ps_ca", "synth", 104.0)
            # 5. Turnaround (120..136)
            _dc("tn_dr", "dr_v", "drums", 120.0)
            _dc("tn_ba", "ba_ca", "bass", 120.0)
            _dc("tn_ps", "ps_turn", "synth", 120.0)
            _dc("tn_pi", "pi_turn", "piano", 120.0, gain_db=-2.0)
            # 6. Verse 2 (136..168)
            _dc("v2_voc", "voc_v2", "vocal", 136.0)
            _dc("v2_dr1", "dr_v", "drums", 136.0)
            _dc("v2_dr2", "dr_v", "drums", 152.0)
            _dc("v2_ba", "ba_v", "bass", 136.0)
            _dc("v2_rh", "rh_v", "rhodes", 136.0)
            _dc("v2_pi", "pi_v2", "piano", 136.0, gain_db=-3.5)
            _dc("v2_tb1", "tb_4", "tambourine", 136.0)
            _dc("v2_tb2", "tb_4", "tambourine", 152.0)
            # 7. Pre-Chorus 2 (168..184)
            _dc("pc2_voc", "voc_pc2", "vocal", 168.0)
            _dc("pc2_dr", "dr_pc", "drums", 168.0)
            _dc("pc2_ba", "ba_pc", "bass", 168.0)
            _dc("pc2_sp", "sp_pc", "spiccato", 168.0)
            _dc("pc2_tb", "tb_4", "tambourine", 168.0)
            # 8. Chorus 2 (184..228: 4 + 3 + 4)
            _dc("c2_voc_a1", "voc_ca", "vocal", 184.0)
            _dc("c2_voc_b", "voc_cb", "vocal", 200.0)
            _dc("c2_voc_a2", "voc_ca", "vocal", 212.0)
            _dc("c2_bv_b", "bv_cb", "backing_vocal", 200.0)
            _dc("c2_bv_a2", "bv_ca", "backing_vocal", 212.0)
            _dc("c2_pi_a1", "pi_band_a", "piano", 184.0)
            _dc("c2_pi_b", "pi_band_b", "piano", 200.0)
            _dc("c2_pi_a2", "pi_band_a", "piano", 212.0)
            _dc("c2_dr_a1", "dr_ca", "drums", 184.0)
            _dc("c2_dr_b", "dr_cb", "drums", 200.0)
            _dc("c2_dr_a2", "dr_ca", "drums", 212.0)
            _dc("c2_ba_a1", "ba_ca", "bass", 184.0)
            _dc("c2_ba_b", "ba_cb", "bass", 200.0)
            _dc("c2_ba_a2", "ba_ca", "bass", 212.0)
            _dc("c2_ps_a1", "ps_ca", "synth", 184.0)
            _dc("c2_ps_a2", "ps_ca", "synth", 212.0)
            _dc("c2_sp_a1", "sp_ca", "spiccato", 184.0)
            _dc("c2_sp_b", "sp_cb", "spiccato", 200.0)
            _dc("c2_sp_a2", "sp_ca", "spiccato", 212.0)
            _dc("c2_tb_a1", "tb_4", "tambourine", 184.0)
            _dc("c2_tb_b", "tb_3", "tambourine", 200.0)
            _dc("c2_tb_a2", "tb_4", "tambourine", 212.0)
            # 9. Bridge Breakdown (228..260)
            _dc("br_voc", "voc_br", "vocal", 228.0)
            _dc("br_rh", "rh_br", "rhodes", 228.0, fade_in=0.2)
            _dc("br_pad", "ch_br", "choir_pad", 228.0, fade_in=0.3)
            _dc("br_vn", "vn_br", "violin", 228.0)
            # 10. Build (260..276) + Instrumental Solo (276..304: 4 + 3)
            _dc("sb_dr", "dr_br", "drums", 260.0)
            _dc("sb_ba", "ba_ca", "bass", 260.0)
            _dc("sb_sp", "sp_ca", "spiccato", 260.0)
            _dc("sb_pi", "pi_solo_a", "piano", 260.0, gain_db=-2.0)
            _dc("so_dr_a", "dr_ca", "drums", 276.0)
            _dc("so_dr_b", "dr_cb", "drums", 292.0)
            _dc("so_ba_a", "ba_ca", "bass", 276.0)
            _dc("so_ba_b", "ba_cb", "bass", 292.0)
            _dc("so_pi_a", "pi_band_a", "piano", 276.0, gain_db=-1.5)
            _dc("so_pi_b", "pi_band_b", "piano", 292.0)
            _dc("so_vn_a", "vn_solo", "violin", 276.0, gain_db=1.0)
            _dc("so_vn_b", "vn_cb", "violin", 292.0)
            _dc("so_ps_a", "ps_ca", "synth", 276.0)
            _dc("so_sp_a", "sp_ca", "spiccato", 276.0)
            # 11. Final Double Chorus (304..376: 4 stripped + 3 explode + 4 full + 3 full + 4 climax)
            _dc("fc_voc_a0", "voc_ca_int", "vocal", 304.0)
            _dc("fc_pi_a0", "pi_solo_a", "piano", 304.0)
            _dc("fc_pad_a0", "ch_ca", "choir_pad", 304.0, fade_in=0.25)
            # Explode at beat 320 (Motif B -> A -> B -> A)
            for idx, (b_off, is_a) in enumerate(((320.0, False), (332.0, True), (348.0, False), (360.0, True))):
                tag = f"fc{idx + 1}"
                if is_a:
                    _dc(f"{tag}_voc", "voc_ca", "vocal", b_off)
                    _dc(f"{tag}_bv", "bv_ca", "backing_vocal", b_off)
                    _dc(f"{tag}_pi", "pi_band_a", "piano", b_off)
                    _dc(f"{tag}_dr", "dr_ca", "drums", b_off)
                    _dc(f"{tag}_ba", "ba_ca", "bass", b_off)
                    _dc(f"{tag}_ps", "ps_ca", "synth", b_off)
                    _dc(f"{tag}_sp", "sp_ca", "spiccato", b_off)
                    _dc(f"{tag}_pad", "ch_ca", "choir_pad", b_off, gain_db=-1.5)
                    _dc(f"{tag}_tb", "tb_4", "tambourine", b_off)
                else:
                    _dc(f"{tag}_voc", "voc_cb", "vocal", b_off)
                    _dc(f"{tag}_bv", "bv_cb", "backing_vocal", b_off)
                    _dc(f"{tag}_pi", "pi_band_b", "piano", b_off)
                    _dc(f"{tag}_dr", "dr_cb", "drums", b_off)
                    _dc(f"{tag}_ba", "ba_cb", "bass", b_off)
                    _dc(f"{tag}_sp", "sp_cb", "spiccato", b_off)
                    _dc(f"{tag}_pad", "ch_cb", "choir_pad", b_off, gain_db=-1.5)
                    _dc(f"{tag}_vn", "vn_cb", "violin", b_off, gain_db=-2.5)
                    _dc(f"{tag}_tb", "tb_3", "tambourine", b_off)
            # 12. Outro (376..420: 4 band + 3 stripped + 4 solo piano)
            _dc("out_pi_a1", "pi_band_a", "piano", 376.0)
            _dc("out_dr_a1", "dr_v", "drums", 376.0, gain_db=-1.5)
            _dc("out_ba_a1", "ba_ca", "bass", 376.0, gain_db=-1.5)
            _dc("out_vn_a1", "vn_solo", "violin", 376.0, gain_db=-3.0)
            _dc("out_pi_b", "pi_solo_b", "piano", 392.0)
            _dc("out_rh_b", "rh_cb", "rhodes", 392.0, gain_db=-2.0)
            _dc("out_pad_b", "ch_cb", "choir_pad", 392.0, gain_db=-2.0)
            _dc("out_pi_end", "pi_outro", "piano", 404.0, fade_out=1.2)
            _dc("out_pad_end", "ch_out", "choir_pad", 404.0, gain_db=-4.5, fade_out=2.2)

        _place_all({
            "pi_solo_a": (p_pi_motif_a, v_piano_solo),
            "pi_solo_b": (p_pi_motif_b, v_piano_solo),
            "pi_band_a": (p_pi_motif_a, v_piano_band),
            "pi_band_b": (p_pi_motif_b, v_piano_band),
            "pi_turn": (p_pi_turn, v_piano_solo),
            "pi_v2": (p_pi_v2_sparkle, v_piano_solo),
            "pi_outro": (p_pi_outro, v_piano_solo),
            "voc_v1": (p_voc_v1, v_voc_int),
            "voc_v2": (p_voc_v2, v_voc_int),
            "voc_pc1": (p_voc_pc1, v_voc_belt),
            "voc_pc2": (p_voc_pc2, v_voc_belt),
            "voc_ca": (p_voc_motif_a, v_voc_belt),
            "voc_ca_int": (p_voc_motif_a, v_voc_int),
            "voc_cb": (p_voc_motif_b, v_voc_belt),
            "voc_br": (p_voc_br, v_voc_ramp),
            "bv_ca": (p_voc_motif_a, v_voc_choir),
            "bv_cb": (p_voc_motif_b, v_voc_choir),
            "dr_in": (p_dr_in, v_drums),
            "dr_v": (p_dr_v, v_drums),
            "dr_pc": (p_dr_pc, v_drums),
            "dr_ca": (p_dr_ca, v_drums),
            "dr_cb": (p_dr_cb, v_drums),
            "dr_br": (p_dr_br, v_drums),
            "ba_v": (p_ba_v, v_bass),
            "ba_pc": (p_ba_pc, v_bass),
            "ba_ca": (p_ba_ca, v_bass),
            "ba_cb": (p_ba_cb, v_bass),
            "ba_br": (p_ba_br, v_bass),
            "rh_in": (p_rh_in, v_rhodes),
            "rh_v": (p_rh_v, v_rhodes),
            "rh_br": (p_rh_br, v_rhodes),
            "rh_cb": (p_rh_cb, v_rhodes),
            "ps_ca": (p_ps_ca, v_polysaw),
            "ps_turn": (p_ps_turn, v_polysaw),
            "sp_pc": (p_sp_pc, v_spicc),
            "sp_ca": (p_sp_ca, v_spicc),
            "sp_cb": (p_sp_cb, v_spicc),
            "sp_br": (p_sp_br, v_spicc),
            "ch_ca": (p_ch_ca, v_choir_pad),
            "ch_cb": (p_ch_cb, v_choir_pad),
            "ch_out": (p_ch_out, v_choir_pad),
            "ch_br": (p_ch_br, v_choir_pad),
            "vn_br": (p_vn_br, v_violin),
            "vn_solo": (p_vn_solo, v_violin),
            "vn_cb": (p_vn_cb, v_violin),
            "tb_4": (p_tb_4, v_tamb),
            "tb_3": (p_tb_3, v_tamb),
        })
        app._save()
        print(f"Dry structure saved to {project_dir} (105 bars, zero renders).")
        return project_dir / "studio.json"

    # ── Phase 1: Render Foundation (WASM Synths + Neural Drums + Solo Piano + MPE Violin) ──
    print("\n=== Phase 1: Render WASM Synths, Neural Drums, Solo Piano & MPE Violin ===")
    r_rh_in = _ren(p_rh_in, v_rhodes)
    r_rh_v = _ren(p_rh_v, v_rhodes)
    r_rh_br = _ren(p_rh_br, v_rhodes)
    r_rh_cb = _ren(p_rh_cb, v_rhodes)
    r_ps_ca = _ren(p_ps_ca, v_polysaw)
    r_ps_turn = _ren(p_ps_turn, v_polysaw)
    r_sp_pc = _ren(p_sp_pc, v_spicc)
    r_sp_ca = _ren(p_sp_ca, v_spicc)
    r_sp_cb = _ren(p_sp_cb, v_spicc)
    r_sp_br = _ren(p_sp_br, v_spicc)
    r_ch_ca = _ren(p_ch_ca, v_choir_pad)
    r_ch_cb = _ren(p_ch_cb, v_choir_pad)
    r_ch_out = _ren(p_ch_out, v_choir_pad)
    r_ch_br = _ren(p_ch_br, v_choir_pad)
    r_tb_4 = _ren(p_tb_4, v_tamb)
    r_tb_3 = _ren(p_tb_3, v_tamb)

    r_dr_in = _ren(p_dr_in, v_drums)
    r_dr_v = _ren(p_dr_v, v_drums)
    r_dr_pc = _ren(p_dr_pc, v_drums)
    r_dr_ca = _ren(p_dr_ca, v_drums)
    r_dr_cb = _ren(p_dr_cb, v_drums)
    r_dr_br = _ren(p_dr_br, v_drums)

    r_pi_solo_a = _ren(p_pi_motif_a, v_piano_solo)
    r_pi_solo_b = _ren(p_pi_motif_b, v_piano_solo)
    r_pi_turn = _ren(p_pi_turn, v_piano_solo)
    r_pi_v2 = _ren(p_pi_v2_sparkle, v_piano_solo)
    r_pi_outro = _ren(p_pi_outro, v_piano_solo)

    r_vn_br = _ren(p_vn_br, v_violin)
    r_vn_solo = _ren(p_vn_solo, v_violin)
    r_vn_cb = _ren(p_vn_cb, v_violin)

    # Place foundation clips BEFORE rendering Band-Context Bass & Chorus Piano!
    # 1. Intro (0..16: 4-bar Nocturnal Rhodes + Choir Halo + soft Bass/Drum build)
    _add_clip("in_rh", r_rh_in, "rhodes", 0.0, gain_db=1.2, fade_in=0.15)
    _add_clip("in_pad", r_ch_ca, "choir_pad", 0.0, gain_db=-1.5, fade_in=0.8)
    _add_clip("in_dr", r_dr_in, "drums", 0.0)
    # 2. Verse 1 (28..60)
    _add_clip("v1_dr1", r_dr_v, "drums", 28.0)
    _add_clip("v1_dr2", r_dr_v, "drums", 44.0)
    _add_clip("v1_rh", r_rh_v, "rhodes", 28.0)
    # 3. Pre-Chorus 1 (60..76)
    _add_clip("pc1_dr", r_dr_pc, "drums", 60.0)
    _add_clip("pc1_sp", r_sp_pc, "spiccato", 60.0)
    # 4. Chorus 1 (76..120)
    _add_clip("c1_dr_a1", r_dr_ca, "drums", 76.0)
    _add_clip("c1_dr_b", r_dr_cb, "drums", 92.0)
    _add_clip("c1_dr_a2", r_dr_ca, "drums", 104.0)
    _add_clip("c1_ps_a1", r_ps_ca, "synth", 76.0)
    _add_clip("c1_ps_a2", r_ps_ca, "synth", 104.0)
    # 5. Turnaround (120..136)
    _add_clip("tn_dr", r_dr_v, "drums", 120.0)
    _add_clip("tn_ps", r_ps_turn, "synth", 120.0)
    _add_clip("tn_pi", r_pi_turn, "piano", 120.0, gain_db=-2.0)
    # 6. Verse 2 (136..168)
    _add_clip("v2_dr1", r_dr_v, "drums", 136.0)
    _add_clip("v2_dr2", r_dr_v, "drums", 152.0)
    _add_clip("v2_rh", r_rh_v, "rhodes", 136.0)
    _add_clip("v2_pi", r_pi_v2, "piano", 136.0, gain_db=-3.5)
    _add_clip("v2_tb1", r_tb_4, "tambourine", 136.0)
    _add_clip("v2_tb2", r_tb_4, "tambourine", 152.0)
    # 7. Pre-Chorus 2 (168..184)
    _add_clip("pc2_dr", r_dr_pc, "drums", 168.0)
    _add_clip("pc2_sp", r_sp_pc, "spiccato", 168.0)
    _add_clip("pc2_tb", r_tb_4, "tambourine", 168.0)
    # 8. Chorus 2 (184..228)
    _add_clip("c2_dr_a1", r_dr_ca, "drums", 184.0)
    _add_clip("c2_dr_b", r_dr_cb, "drums", 200.0)
    _add_clip("c2_dr_a2", r_dr_ca, "drums", 212.0)
    _add_clip("c2_ps_a1", r_ps_ca, "synth", 184.0)
    _add_clip("c2_ps_a2", r_ps_ca, "synth", 212.0)
    _add_clip("c2_sp_a1", r_sp_ca, "spiccato", 184.0)
    _add_clip("c2_sp_b", r_sp_cb, "spiccato", 200.0)
    _add_clip("c2_sp_a2", r_sp_ca, "spiccato", 212.0)
    _add_clip("c2_tb_a1", r_tb_4, "tambourine", 184.0)
    _add_clip("c2_tb_b", r_tb_3, "tambourine", 200.0)
    _add_clip("c2_tb_a2", r_tb_4, "tambourine", 212.0)
    # 9. Bridge Breakdown (228..260)
    _add_clip("br_rh", r_rh_br, "rhodes", 228.0, fade_in=0.2)
    _add_clip("br_pad", r_ch_br, "choir_pad", 228.0, fade_in=0.3)
    _add_clip("br_vn", r_vn_br, "violin", 228.0)
    # 10. Build (260..276) + Instrumental Solo (276..304)
    _add_clip("sb_dr", r_dr_br, "drums", 260.0)
    _add_clip("sb_sp", r_sp_ca, "spiccato", 260.0)
    _add_clip("sb_pi", r_pi_solo_a, "piano", 260.0, gain_db=-2.0)
    _add_clip("so_dr_a", r_dr_ca, "drums", 276.0)
    _add_clip("so_dr_b", r_dr_cb, "drums", 292.0)
    _add_clip("so_vn_a", r_vn_solo, "violin", 276.0, gain_db=1.0)
    _add_clip("so_vn_b", r_vn_cb, "violin", 292.0)
    _add_clip("so_ps_a", r_ps_ca, "synth", 276.0)
    _add_clip("so_sp_a", r_sp_ca, "spiccato", 276.0)
    # 11. Final Chorus foundation (304..376)
    _add_clip("fc_pi_a0", r_pi_solo_a, "piano", 304.0)
    _add_clip("fc_pad_a0", r_ch_ca, "choir_pad", 304.0, fade_in=0.25)
    for idx, (b_off, is_a) in enumerate(((320.0, False), (332.0, True), (348.0, False), (360.0, True))):
        tag = f"fc{idx + 1}"
        if is_a:
            _add_clip(f"{tag}_dr", r_dr_ca, "drums", b_off)
            _add_clip(f"{tag}_ps", r_ps_ca, "synth", b_off)
            _add_clip(f"{tag}_sp", r_sp_ca, "spiccato", b_off)
            _add_clip(f"{tag}_pad", r_ch_ca, "choir_pad", b_off, gain_db=-1.5)
            _add_clip(f"{tag}_tb", r_tb_4, "tambourine", b_off)
        else:
            _add_clip(f"{tag}_dr", r_dr_cb, "drums", b_off)
            _add_clip(f"{tag}_sp", r_sp_cb, "spiccato", b_off)
            _add_clip(f"{tag}_pad", r_ch_cb, "choir_pad", b_off, gain_db=-1.5)
            _add_clip(f"{tag}_vn", r_vn_cb, "violin", b_off, gain_db=-2.5)
            _add_clip(f"{tag}_tb", r_tb_3, "tambourine", b_off)
    # 12. Outro foundation (376..420)
    _add_clip("out_dr_a1", r_dr_v, "drums", 376.0, gain_db=-1.5)
    _add_clip("out_vn_a1", r_vn_solo, "violin", 376.0, gain_db=-3.0)
    _add_clip("out_pi_b", r_pi_solo_b, "piano", 392.0)
    _add_clip("out_rh_b", r_rh_cb, "rhodes", 392.0, gain_db=-2.0)
    _add_clip("out_pad_b", r_ch_cb, "choir_pad", 392.0, gain_db=-2.0)
    _add_clip("out_pi_end", r_pi_outro, "piano", 404.0, fade_out=1.2)
    _add_clip("out_pad_end", r_ch_out, "choir_pad", 404.0, gain_db=-4.5, fade_out=2.2)

    # ── Phase 2: Render Band-Context Bass & Chorus Piano (Stem Synth v2) ─────
    print("\n=== Phase 2: Render Band-Context Bass & Chorus Piano ===")
    def _ren_ctx(pid: str, vid: str, lane: str, beat: float, seed: int = 42) -> str:
        tmp_id = f"_draft_{pid}_{int(beat)}"
        _add_clip(tmp_id, pid, lane, beat, voice_id=vid)
        rid = _ren(pid, vid, seed=seed)
        _remove_clip(tmp_id)
        return rid

    r_ba_v = _ren_ctx(p_ba_v, v_bass, "bass", 28.0)
    r_ba_pc = _ren_ctx(p_ba_pc, v_bass, "bass", 60.0)
    r_ba_ca = _ren_ctx(p_ba_ca, v_bass, "bass", 76.0)
    r_ba_cb = _ren_ctx(p_ba_cb, v_bass, "bass", 92.0)

    # Place bass clips across entire song
    _add_clip("in_ba", r_ba_ca, "bass", 0.0, gain_db=-2.2, fade_in=1.6)
    _add_clip("v1_ba", r_ba_v, "bass", 28.0)
    _add_clip("pc1_ba", r_ba_pc, "bass", 60.0)
    _add_clip("c1_ba_a1", r_ba_ca, "bass", 76.0)
    _add_clip("c1_ba_b", r_ba_cb, "bass", 92.0)
    _add_clip("c1_ba_a2", r_ba_ca, "bass", 104.0)
    _add_clip("tn_ba", r_ba_ca, "bass", 120.0)
    _add_clip("v2_ba", r_ba_v, "bass", 136.0)
    _add_clip("pc2_ba", r_ba_pc, "bass", 168.0)
    _add_clip("c2_ba_a1", r_ba_ca, "bass", 184.0)
    _add_clip("c2_ba_b", r_ba_cb, "bass", 200.0)
    _add_clip("c2_ba_a2", r_ba_ca, "bass", 212.0)
    _add_clip("sb_ba", r_ba_ca, "bass", 260.0)
    _add_clip("so_ba_a", r_ba_ca, "bass", 276.0)
    _add_clip("so_ba_b", r_ba_cb, "bass", 292.0)
    for idx, (b_off, is_a) in enumerate(((320.0, False), (332.0, True), (348.0, False), (360.0, True))):
        _add_clip(f"fc{idx + 1}_ba", r_ba_ca if is_a else r_ba_cb, "bass", b_off)
    _add_clip("out_ba_a1", r_ba_ca, "bass", 376.0, gain_db=-1.5)

    # Render Band-Context Chorus Piano locked to Chorus drums + bass!
    r_pi_band_a = _ren_ctx(p_pi_motif_a, v_piano_band, "piano", 76.0)
    r_pi_band_b = _ren_ctx(p_pi_motif_b, v_piano_band, "piano", 92.0)

    _add_clip("c1_pi_a1", r_pi_band_a, "piano", 76.0)
    _add_clip("c1_pi_b", r_pi_band_b, "piano", 92.0)
    _add_clip("c1_pi_a2", r_pi_band_a, "piano", 104.0)
    _add_clip("c2_pi_a1", r_pi_band_a, "piano", 184.0)
    _add_clip("c2_pi_b", r_pi_band_b, "piano", 200.0)
    _add_clip("c2_pi_a2", r_pi_band_a, "piano", 212.0)
    _add_clip("so_pi_a", r_pi_band_a, "piano", 276.0, gain_db=-1.5)
    _add_clip("so_pi_b", r_pi_band_b, "piano", 292.0)
    for idx, (b_off, is_a) in enumerate(((320.0, False), (332.0, True), (348.0, False), (360.0, True))):
        _add_clip(f"fc{idx + 1}_pi", r_pi_band_a if is_a else r_pi_band_b, "piano", b_off)
    _add_clip("out_pi_a1", r_pi_band_a, "piano", 376.0)

    # ── Phase 3: Render Finnish SVS v3 Lead & Stereo Backing Choir Vocals ────
    print("\n=== Phase 3: Render Finnish SVS v3 Lead & Stereo Backing Vocals ===")
    r_voc_v1 = _ren(p_voc_v1, v_voc_int)
    r_voc_v2 = _ren(p_voc_v2, v_voc_int)
    r_voc_pc1 = _ren(p_voc_pc1, v_voc_belt)
    r_voc_pc2 = _ren(p_voc_pc2, v_voc_belt)
    r_voc_ca = _ren(p_voc_motif_a, v_voc_belt)
    r_voc_ca_int = _ren(p_voc_motif_a, v_voc_int)
    r_voc_cb = _ren(p_voc_motif_b, v_voc_belt)
    r_voc_br = _ren(p_voc_br, v_voc_ramp)
    r_bv_ca = _ren(p_voc_motif_a, v_voc_choir, seed=43)
    r_bv_cb = _ren(p_voc_motif_b, v_voc_choir, seed=43)

    _add_clip("v1_voc", r_voc_v1, "vocal", 28.0, gain_db=0.5)
    _add_clip("pc1_voc", r_voc_pc1, "vocal", 60.0)
    _add_clip("c1_voc_a1", r_voc_ca, "vocal", 76.0)
    _add_clip("c1_voc_b", r_voc_cb, "vocal", 92.0, gain_db=-0.5)
    _add_clip("c1_voc_a2", r_voc_ca, "vocal", 104.0)
    _add_clip("v2_voc", r_voc_v2, "vocal", 136.0, gain_db=0.5)
    _add_clip("pc2_voc", r_voc_pc2, "vocal", 168.0)
    _add_clip("c2_voc_a1", r_voc_ca, "vocal", 184.0)
    _add_clip("c2_voc_b", r_voc_cb, "vocal", 200.0, gain_db=-0.5)
    _add_clip("c2_voc_a2", r_voc_ca, "vocal", 212.0)
    _add_clip("c2_bv_b", r_bv_cb, "backing_vocal", 200.0)
    _add_clip("c2_bv_a2", r_bv_ca, "backing_vocal", 212.0)
    _add_clip("br_voc", r_voc_br, "vocal", 228.0, gain_db=0.8)
    _add_clip("fc_voc_a0", r_voc_ca_int, "vocal", 304.0, gain_db=0.5)
    for idx, (b_off, is_a) in enumerate(((320.0, False), (332.0, True), (348.0, False), (360.0, True))):
        _add_clip(f"fc{idx + 1}_voc", r_voc_ca if is_a else r_voc_cb, "vocal", b_off, gain_db=0.0 if is_a else -0.5)
        _add_clip(f"fc{idx + 1}_bv", r_bv_ca if is_a else r_bv_cb, "backing_vocal", b_off)

    app._save()

    out_wav = project_dir / "yli_hilseen_master.wav"
    if bounce:
        print("\n=== Phase 4: Bounce Master Mix ===")
        ex = app.runner.render_track_against_mixer(g, main_tr.id, "mix_master")
        shutil.copy2(ex.audio_path, out_wav)
        print(f"Master bounced: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB, metrics={ex.node.payload.get('metrics')})")
    app._save()
    return out_wav


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate full-length song 'Yli hilseen' from Henri's default melody")
    ap.add_argument("project_dir", type=Path, nargs="?", default=Path.home() / "super-studio-projects" / "yli_hilseen")
    ap.add_argument("--render", action="store_true", help="Render all neural & WASM stems")
    ap.add_argument("--bounce", action="store_true", help="Bounce final master WAV")
    args = ap.parse_args()
    build_song(args.project_dir.expanduser(), render=args.render, bounce=args.bounce)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
