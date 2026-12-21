#!/usr/bin/env python3
"""Generate *"Hämähäkkivalssi (Pirtin Lämpö)"* — a cozy 2:44 Finnish 3/4 winter-cabin folk waltz!

100% Super-Instrument 2.0 (`Stem Synth v1` Piano, Acoustic Guitar, Upright Bass, Pelimanni Solo Violin,
Playful Bird-Chirp Woodwind + `SVS 2.0 v2` singing Henri's hilarious winter-spider lyrics in his warm
storytelling baritone `henri_vocal.wav` with the `deep_baritone_vocal` FX preset!).

Math note: Every 4 waltz bars (4 x 3 = 12 beats) equals exactly 3 four-beat Super Studio bars,
so every waltz section aligns to exact integer bar boundaries with zero drift.

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/generate_hamahakkivalssi.py /tmp/hamahakkivalssi --bounce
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
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.protocol import AudioEngine, GuideSynthEngine
from engine.runner import StudioRunner
from engine.stem_engine import StemSynthEngine
from engine.store import AudioBlobStore
from engine.svs_engine import FinnishSVSEngine
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("132")  # Cheerful classic Finnish folk-waltz tempo (3 beats/waltz-bar = 1.364s/bar)
KEY = "A minor"
DEFAULT_SINGER = REPO_ROOT / "models" / "voices" / "henri_vocal_gritty.wav"


# ── Classic 3/4 Finnish Waltz Accompaniment Builders ───────────────────────

def _waltz_piano(bars: list[tuple[int, list[int]]]) -> list[dict[str, Any]]:
    """Classic Finnish oom-pah-pah waltz piano: warm bass on beat 1, lilting chords on beats 2 & 3."""
    notes: list[dict[str, Any]] = []
    for i, (bass_p, ch) in enumerate(bars):
        sb = i * 3.0
        notes.append({"start_beat": sb, "dur_beats": 1.6, "pitch": bass_p, "velocity": 82})
        for off, vel in ((1.0, 68), (2.0, 64)):
            for p in ch:
                notes.append({"start_beat": sb + off, "dur_beats": 0.72, "pitch": p, "velocity": vel})
    return notes


def _waltz_guitar(bars: list[tuple[int, list[int]]]) -> list[dict[str, Any]]:
    """Cozy fingerpicked 3/4 acoustic guitar waltz."""
    notes: list[dict[str, Any]] = []
    for i, (bass_p, ch) in enumerate(bars):
        sb = i * 3.0
        gb = bass_p + 12 if bass_p < 40 else bass_p
        notes.append({"start_beat": sb, "dur_beats": 1.3, "pitch": gb, "velocity": 78})
        for off, vel in ((1.0, 66), (2.0, 62)):
            for p in ch[:3]:
                notes.append({"start_beat": sb + off, "dur_beats": 0.75, "pitch": p, "velocity": vel})
    return notes


def _waltz_bass(roots: list[tuple[int, int]]) -> list[dict[str, Any]]:
    """Warm upright bass: resonant beat-1 root + gentle fifth/passing pickup on beat 3."""
    notes: list[dict[str, Any]] = []
    for i, (r, fifth) in enumerate(roots):
        sb = i * 3.0
        notes.append({"start_beat": sb, "dur_beats": 1.7, "pitch": r, "velocity": 90})
        notes.append({"start_beat": sb + 2.0, "dur_beats": 0.85, "pitch": fifth, "velocity": 74})
    return notes


# ── Harmonic Progressions (1 bar = 3 beats!) ───────────────────────────────

# 8-waltz-bar Intro (24 beats = 6 four-beat bars): Am - Dm - E7 - Am (x2)
INTRO_WALTZ: list[tuple[int, list[int]]] = [
    (45, [57, 60, 64]), (45, [57, 60, 64]),  # Am x2
    (38, [57, 62, 65]), (38, [57, 62, 65]),  # Dm x2
    (40, [56, 59, 64]), (40, [56, 59, 62]),  # E7 x2
    (45, [57, 60, 64]), (45, [57, 60, 64]),  # Am x2
]
INTRO_BASS: list[tuple[int, int]] = [
    (45, 40), (45, 43), (38, 45), (38, 41), (40, 47), (40, 44), (45, 40), (45, 40),
]

# 16-waltz-bar Verse (48 beats = 12 four-beat bars): cozy nostalgic Finnish minor waltz
VERSE_WALTZ: list[tuple[int, list[int]]] = [
    (45, [57, 60, 64]), (45, [57, 60, 64]),  # 1-2: Am
    (38, [57, 62, 65]), (38, [57, 62, 65]),  # 3-4: Dm
    (40, [56, 59, 64]), (40, [56, 59, 62]),  # 5-6: E7
    (45, [57, 60, 64]), (45, [57, 60, 64]),  # 7-8: Am
    (41, [57, 60, 65]), (41, [57, 60, 65]),  # 9-10: F
    (48, [55, 60, 64]), (48, [55, 60, 64]),  # 11-12: C
    (38, [57, 62, 65]), (40, [56, 59, 64]),  # 13-14: Dm -> E7
    (45, [57, 60, 64]), (45, [57, 60, 64]),  # 15-16: Am
]
VERSE_BASS: list[tuple[int, int]] = [
    (45, 40), (45, 43), (38, 45), (38, 41), (40, 47), (40, 44), (45, 40), (45, 43),
    (41, 45), (41, 48), (48, 43), (48, 40), (38, 45), (40, 47), (45, 40), (45, 40),
]

# 20-waltz-bar Verse 2 (60 beats = 15 four-beat bars — 5 quirky spider lines!)
VERSE2_WALTZ: list[tuple[int, list[int]]] = VERSE_WALTZ[:12] + [
    (38, [57, 62, 65]), (38, [57, 62, 65]),  # 13-14: Dm
    (43, [55, 59, 62]), (48, [55, 60, 64]),  # 15-16: G -> C
    (38, [57, 62, 65]), (40, [56, 59, 64]),  # 17-18: Dm -> E7
    (45, [57, 60, 64]), (45, [57, 60, 64]),  # 19-20: Am
]
VERSE2_BASS: list[tuple[int, int]] = VERSE_BASS[:12] + [
    (38, 45), (38, 41), (43, 47), (48, 43), (38, 45), (40, 47), (45, 40), (45, 40),
]

# 16-waltz-bar Chorus (48 beats = 12 four-beat bars): bouncy bright F -> C -> G7 -> C -> Dm -> Am -> E7 -> Am!
CHORUS_WALTZ: list[tuple[int, list[int]]] = [
    (41, [57, 60, 65]), (41, [57, 60, 65]),  # 1-2: F ("Linnut sisään lentämällä pyrkii")
    (48, [55, 60, 64]), (48, [55, 60, 64]),  # 3-4: C
    (43, [55, 59, 62]), (43, [55, 59, 65]),  # 5-6: G7 ("Mut ikkunapinnat niitä hylkii")
    (48, [55, 60, 64]), (48, [55, 60, 64]),  # 7-8: C
    (38, [57, 62, 65]), (38, [57, 62, 65]),  # 9-10: Dm ("Vaan eristeet ne niille kelpaa")
    (45, [57, 60, 64]), (45, [57, 60, 64]),  # 11-12: Am
    (40, [56, 59, 64]), (40, [56, 59, 62]),  # 13-14: E7 (Punchline!)
    (45, [57, 60, 64]), (45, [57, 60, 64]),  # 15-16: Am
]
CHORUS_BASS: list[tuple[int, int]] = [
    (41, 45), (41, 48), (48, 43), (48, 40), (43, 47), (43, 43), (48, 43), (48, 45),
    (38, 45), (38, 41), (45, 40), (45, 43), (40, 47), (40, 44), (45, 40), (45, 40),
]

# 12-waltz-bar Outro (36 beats = 9 four-beat bars): Pirkka-niksi -> warm cabin hearth cadence!
OUTRO_WALTZ: list[tuple[int, list[int]]] = [
    (38, [57, 62, 65]), (38, [57, 62, 65]),  # 1-2: Dm
    (45, [57, 60, 64]), (45, [57, 60, 64]),  # 3-4: Am
    (41, [57, 60, 65]), (43, [55, 59, 62]),  # 5-6: F -> G
    (48, [55, 60, 64]), (40, [56, 59, 64]),  # 7-8: C -> E7
    (45, [57, 60, 64]), (38, [57, 62, 65]),  # 9-10: Am -> Dm
    (40, [56, 59, 64]), (45, [57, 61, 64]),  # 11-12: E7 -> A major warm hearth resolve!
]
OUTRO_BASS: list[tuple[int, int]] = [
    (38, 45), (38, 41), (45, 40), (45, 43), (41, 45), (43, 47),
    (48, 43), (40, 47), (45, 40), (38, 45), (40, 44), (45, 45),
]


# ── Playful Folk-Waltz Fiddle & Bird-Chirp Woodwind Parts ──────────────────

def _intro_fiddle_8w() -> list[dict[str, Any]]:
    """Cheerful Finnish pelimanni violin opening waltz melody with expressive folk slides & accents (8w = 24b)."""
    line = [
        (0.0, 2.0, 69, [{"type": "accent", "boost": 1.25, "decay_frac": 0.35}]),
        (2.0, 1.0, 72, None),
        (3.0, 2.0, 76, [{"type": "slide", "in_st": -2.0, "in_beats": 0.22, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"}, {"type": "vibrato", "depth_cents": 28.0, "rate_hz": 5.8, "delay_frac": 0.25}]),
        (5.0, 1.0, 74, None),
        (6.0, 2.0, 74, [{"type": "accent", "boost": 1.22, "decay_frac": 0.35}]),
        (8.0, 1.0, 72, None),
        (9.0, 2.5, 69, [{"type": "vibrato", "depth_cents": 26.0, "rate_hz": 5.6, "delay_frac": 0.25}]),
        (12.0, 1.5, 68, [{"type": "accent", "boost": 1.2, "decay_frac": 0.35}]),
        (13.5, 0.5, 69, None), (14.0, 1.0, 71, None),
        (15.0, 2.0, 76, [{"type": "slide", "in_st": -2.0, "in_beats": 0.22, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"}]),
        (17.0, 1.0, 74, None),
        (18.0, 2.0, 72, None), (20.0, 1.0, 71, None),
        (21.0, 2.8, 69, [{"type": "vibrato", "depth_cents": 30.0, "rate_hz": 5.6, "delay_frac": 0.2}]),
    ]
    out: list[dict[str, Any]] = []
    for sb, db, p, sh in line:
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 86}
        if sh:
            nt["shells"] = sh
        out.append(nt)
    return out


def _spider_dance_fiddle_16w() -> list[dict[str, Any]]:
    """Playful tiptoeing violin countermelody with pelimanni slides & accents for Verse 3."""
    line = [
        (9.0, 0.5, 76), (9.5, 0.5, 77), (10.0, 0.5, 76), (10.5, 0.5, 74), (11.0, 1.0, 72),
        (21.0, 0.5, 72), (21.5, 0.5, 74), (22.0, 0.5, 76), (22.5, 0.5, 79), (23.0, 1.0, 81),
        (24.0, 2.0, 77), (26.0, 1.0, 76), (27.0, 2.0, 72), (29.0, 1.0, 74),
        (30.0, 2.0, 76), (32.0, 1.0, 79), (33.0, 2.5, 76),
        (36.0, 1.5, 74), (37.5, 1.5, 72), (39.0, 2.0, 71), (41.0, 1.0, 76),
        (42.0, 2.0, 72), (44.0, 1.0, 71), (45.0, 2.8, 69),
    ]
    out: list[dict[str, Any]] = []
    for sb, db, p in line:
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 82}
        if sb in (24.0, 30.0):
            nt["shells"] = [{"type": "slide", "in_st": -2.0, "in_beats": 0.22, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"}]
        elif db >= 2.4:
            nt["shells"] = [{"type": "vibrato", "depth_cents": 28.0, "rate_hz": 5.6, "delay_frac": 0.2}]
        out.append(nt)
    return out


def _cabin_waltz_perc_16w() -> list[dict[str, Any]]:
    """Feather-light acoustic cabin waltz pulse (soft kick on 1, warm rimshot on 2 & 3, gentle tambourine on 2)."""
    notes: list[dict[str, Any]] = []
    for bar in range(16):
        sb = bar * 3.0
        notes.append({"start_beat": sb, "dur_beats": 0.25, "pitch": 36, "velocity": 68})
        notes.append({"start_beat": sb + 1.0, "dur_beats": 0.25, "pitch": 37, "velocity": 58})
        notes.append({"start_beat": sb + 1.0, "dur_beats": 0.25, "pitch": 54, "velocity": 50})
        notes.append({"start_beat": sb + 2.0, "dur_beats": 0.25, "pitch": 37, "velocity": 52})
    return notes


def _bird_woodwind_chorus_16w() -> list[dict[str, Any]]:
    """Cheerful little flute bird-chirp fills answering 'Linnut sisään lentämällä pyrkii' in Chorus!"""
    line = [
        # Little bird flutter in bar 4 (beats 9..12)
        (9.0, 0.5, 79), (9.5, 0.5, 81), (10.0, 0.5, 84), (10.5, 0.5, 81), (11.0, 1.0, 79),
        # Second chirp in bar 8 (beats 21..24)
        (21.0, 0.5, 79), (21.5, 0.5, 83), (22.0, 0.5, 86), (22.5, 0.5, 83), (23.0, 1.0, 79),
        # Playful sigh in bar 12 (beats 33..36)
        (33.0, 1.0, 81), (34.0, 0.5, 79), (34.5, 0.5, 76), (35.0, 1.0, 74),
        # Final flourish in bar 16 (beats 45..48)
        (45.0, 1.0, 76), (46.0, 0.5, 79), (46.5, 0.5, 81), (47.0, 1.0, 76),
    ]
    return [{"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 80} for sb, db, p in line]


# ── 100% Verbatim Henri Lyrics, Strictly 1:1 Aligned in Cozy 3/4 Waltz Rhythm! ──

def _vnotes(lyrics: str, spec: list[tuple[float, float, int]]) -> list[dict[str, Any]]:
    notes = []
    for idx, (sb, db, p) in enumerate(spec):
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 96}
        if db >= 2.0 or (idx == len(spec) - 1 and db >= 1.5):
            nt["shells"] = [{"type": "vibrato", "depth_cents": 22.0, "rate_hz": 5.3, "delay_frac": 0.25}]
        notes.append(nt)
    rep = align_lyrics_to_notes(lyrics, notes)
    if rep.status != "exact":
        raise AssertionError(f"1:1 Finnish alignment mismatch on {lyrics!r}: {rep.syllable_count} vs {rep.note_count}")
    return notes


# Every phrase is 8 waltz bars (24 beats = 6 four-beat bars) or 12 waltz bars (36 beats = 9 four-beat bars)!
# Pitched right in Henri's warm storytelling baritone range (A2=45..C4=60, centered on E3..A3 = 52..57!)
WALTZ_VOCALS: list[dict[str, Any]] = [
    # --- VERSE 1A (8 waltz bars = 24 beats = 6 four-beat bars; Am - Dm - E7 - Am) ---
    # [8] Kah-vin-kei-tin hil-jaa huo-kaa + [10] Nyt o-li-si nes-te-mäis-tä ruo-kaa = 18!
    {
        "id": "v1a",
        "name": "Verse 1A · Kahvinkeitin hiljaa huokaa",
        "bars": 6,
        "lyrics": "[Chorus]\nKahvinkeitin hiljaa huokaa.\nNyt olisi nestemäistä ruokaa.",
        "notes": [
            # Bars 1-4 (beats 0..12): Am -> Dm
            (0.0, 1.0, 52), (1.0, 1.0, 57), (2.0, 1.0, 60),     # Kah-vin-kei-
            (3.0, 1.5, 59), (4.5, 0.5, 57), (5.0, 1.0, 55),     # tin hil-jaa
            (6.0, 2.0, 57), (8.0, 2.5, 53),                     # huo-kaa (Dm)
            # Bars 5-8 (beats 12..24): E7 -> Am
            (12.0, 1.0, 52), (13.0, 0.5, 53), (13.5, 0.5, 55), (14.0, 1.0, 56),  # Nyt o-li-si
            (15.0, 1.0, 59), (16.0, 1.0, 57), (17.0, 0.5, 56), (17.5, 0.5, 52),  # nes-te-mäis-tä
            (18.0, 2.0, 57), (20.0, 2.5, 57),                                    # ruo-kaa (Am)
        ],
    },
    # --- VERSE 1B (8 waltz bars = 24 beats = 6 four-beat bars; F - C - Dm - E7 - Am) ---
    # [9] Tal-vi ul-ko-na kyl-mää tuo ja + [10] pak-ka-sel-la läm-pö kaup-pan-sa suo = 19!
    {
        "id": "v1b",
        "name": "Verse 1B · Talvi ulkona kylmää tuo",
        "bars": 6,
        "lyrics": "[Chorus]\nTalvi ulkona kylmää tuo ja\npakkasella lämpö kauppansa suo.",
        "notes": [
            # Bars 9-12 (beats 0..12): F -> C
            (0.0, 1.0, 57), (1.0, 1.0, 57), (2.0, 1.0, 60),     # Tal-vi ul-
            (3.0, 1.0, 57), (4.0, 1.0, 53), (5.0, 1.0, 55),     # ko-na kyl-
            (6.0, 2.0, 55), (8.0, 1.5, 52), (9.5, 1.0, 55),     # mää tuo ja (C)
            # Bars 13-16 (beats 12..24): Dm -> E7 -> Am
            (12.0, 1.0, 57), (13.0, 0.5, 55), (13.5, 0.5, 53), (14.0, 1.0, 52),  # pak-ka-sel-la
            (15.0, 1.0, 56), (16.0, 1.0, 59), (17.0, 0.5, 57), (17.5, 0.5, 56),  # läm-pö kaup-pan-
            (18.0, 1.0, 52), (19.0, 3.0, 57),                                    # sa suo (Am)
        ],
    },
    # --- CHORUS SHARED FIRST HALF (8 waltz bars = 24 beats = 6 four-beat bars; F - C - G7 - C) ---
    # [10] Lin-nut si-sään len-tä-mäl-lä pyr-kii + [10] Mut ik-ku-na-pin-nat nii-tä hyl-kii = 20!
    {
        "id": "ch_a",
        "name": "Chorus A · Linnut sisään lentämällä pyrkii",
        "bars": 6,
        "lyrics": "[Chorus]\nLinnut sisään lentämällä pyrkii.\nMut ikkunapinnat niitä hylkii.",
        "notes": [
            # Bars 1-4 (beats 0..12): F -> C
            (0.0, 1.0, 57), (1.0, 1.0, 60), (2.0, 1.0, 60),                      # Lin-nut si-
            (3.0, 1.5, 57), (4.5, 0.5, 57), (5.0, 0.5, 55), (5.5, 0.5, 53),      # sään len-tä-mäl-
            (6.0, 1.0, 52), (7.0, 1.5, 55), (8.5, 2.0, 55),                      # lä pyr-kii (C)
            # Bars 5-8 (beats 12..24): G7 -> C
            (12.0, 1.0, 55), (13.0, 0.5, 57), (13.5, 0.5, 59), (14.0, 1.0, 59),  # Mut ik-ku-na-
            (15.0, 1.0, 62), (16.0, 1.0, 59), (17.0, 0.5, 57), (17.5, 0.5, 55),  # pin-nat nii-tä
            (18.0, 1.5, 60), (19.5, 2.5, 60),                                    # hyl-kii (C)
        ],
    },
    # --- CHORUS 1B (8 waltz bars = 24 beats = 6 four-beat bars; Dm - Am - E7 - Am) ---
    # [9] Vaan e-ris-teet ne niil-le kel-paa + [12] En len-tä-vi-ä si-säl-le huo-li-si-kaan = 21!
    {
        "id": "ch_1b",
        "name": "Chorus 1B · En lentäviä sisälle huolisikaan",
        "bars": 6,
        "lyrics": "[Chorus]\nVaan eristeet ne niille kelpaa.\nEn lentäviä sisälle huolisikaan.",
        "notes": [
            (0.0, 1.0, 53), (1.0, 1.0, 57), (2.0, 1.0, 57),                      # Vaan e-ris-
            (3.0, 1.5, 62), (4.5, 0.5, 60), (5.0, 1.0, 57),                      # teet ne niil-
            (6.0, 1.0, 55), (7.0, 1.5, 57), (8.5, 2.0, 57),                      # le kel-paa (Am)
            (12.0, 0.75, 52), (12.75, 0.75, 56), (13.5, 0.75, 59), (14.25, 0.75, 59),  # En len-tä-vi-
            (15.0, 0.75, 57), (15.75, 0.75, 56), (16.5, 0.75, 52), (17.25, 0.75, 56),  # ä si-säl-le
            (18.0, 1.0, 57), (19.0, 0.75, 55), (19.75, 0.75, 52), (20.5, 2.25, 57),    # huo-li-si-kaan (Am!)
        ],
    },
    # --- VERSE 2A (8 waltz bars = 24 beats = 6 four-beat bars; Am - Dm - E7 - Am) ---
    # [11] Kah-vin tuok-su hä-mä-hä-kit he-rät-tää + [6] Meil-le myös-kin kii-tos = 17!
    {
        "id": "v2a",
        "name": "Verse 2A · Kahvin tuoksu hämähäkit herättää",
        "bars": 6,
        "lyrics": "[Chorus]\nKahvin tuoksu hämähäkit herättää.\nMeille myöskin, kiitos!",
        "notes": [
            (0.0, 1.0, 52), (1.0, 1.0, 57), (2.0, 1.0, 60),                      # Kah-vin tuok-
            (3.0, 1.0, 59), (4.0, 0.5, 57), (4.5, 0.5, 55), (5.0, 0.5, 57), (5.5, 0.5, 59),  # su hä-mä-hä-kit
            (6.0, 1.0, 57), (7.0, 1.0, 53), (8.0, 2.5, 57),                      # he-rät-tää (Dm)
            (12.0, 1.5, 59), (13.5, 1.5, 56),                                    # Meil-le
            (15.0, 1.5, 59), (16.5, 1.5, 52),                                    # myös-kin
            (18.0, 2.0, 60), (20.0, 2.5, 57),                                    # kii-tos! (Am)
        ],
    },
    # --- VERSE 2B (12 waltz bars = 36 beats = 9 four-beat bars; F - C - Dm - G - C - Dm - E7 - Am) ---
    # [8] Kah-dek-san-jal-kais-ta kan-saa + [9] lat-ti-aa pit-kin kun va-el-taa + [9] si-tä-hän i-lol-la kat-se-lee = 26!
    {
        "id": "v2b",
        "name": "Verse 2B · Kahdeksanjalkaista kansaa",
        "bars": 9,
        "lyrics": "[Chorus]\nKahdeksanjalkaista kansaa\nlattiaa pitkin kun vaeltaa,\nsitähän ilolla katselee.",
        "notes": [
            # Bars 1-4 (beats 0..12): F -> C
            (0.0, 1.0, 57), (1.0, 1.0, 57), (2.0, 1.0, 60),                      # Kah-dek-san-
            (3.0, 1.0, 57), (4.0, 1.0, 53), (5.0, 1.0, 55),                      # jal-kais-ta
            (6.0, 2.0, 55), (8.0, 2.5, 52),                                      # kan-saa (C)
            # Bars 5-8 (beats 12..24): Dm -> G -> C
            (12.0, 1.0, 53), (13.0, 1.0, 57), (14.0, 1.0, 57),                   # lat-ti-aa
            (15.0, 1.0, 59), (16.0, 1.0, 55), (17.0, 1.0, 55),                   # pit-kin kun
            (18.0, 1.5, 57), (19.5, 1.0, 55), (20.5, 2.5, 60),                   # va-el-taa (C)
            # Bars 9-12 (beats 24..36): Dm -> E7 -> Am
            (24.0, 1.0, 57), (25.0, 1.0, 55), (26.0, 1.0, 53),                   # si-tä-hän
            (27.0, 1.0, 56), (28.0, 1.0, 59), (29.0, 1.0, 56),                   # i-lol-la
            (30.0, 1.5, 57), (31.5, 1.5, 52), (33.0, 2.5, 57),                   # kat-se-lee (Am)
        ],
    },
    # --- CHORUS 2B (8 waltz bars = 24 beats = 6 four-beat bars; Dm - Am - E7 - Am) ---
    # [9] Vaan e-ris-teet ne niil-le kel-paa + [10] Kyl-mä si-säl-le au-kois-ta kar-kaa = 19!
    {
        "id": "ch_2b",
        "name": "Chorus 2B · Kylmä sisälle aukoista karkaa",
        "bars": 6,
        "lyrics": "[Chorus]\nVaan eristeet ne niille kelpaa.\nKylmä sisälle aukoista karkaa.",
        "notes": [
            (0.0, 1.0, 53), (1.0, 1.0, 57), (2.0, 1.0, 57),                      # Vaan e-ris-
            (3.0, 1.5, 62), (4.5, 0.5, 60), (5.0, 1.0, 57),                      # teet ne niil-
            (6.0, 1.0, 55), (7.0, 1.5, 57), (8.5, 2.0, 57),                      # le kel-paa (Am)
            (12.0, 1.0, 56), (13.0, 1.0, 59), (14.0, 1.0, 59),                   # Kyl-mä si-
            (15.0, 1.0, 57), (16.0, 0.5, 56), (16.5, 0.5, 52), (17.0, 0.5, 56), (17.5, 0.5, 59),  # säl-le au-kois-ta
            (18.0, 2.0, 60), (20.0, 2.5, 57),                                    # kar-kaa (Am)
        ],
    },
    # --- VERSE 3A (8 waltz bars = 24 beats = 6 four-beat bars; Am - Dm - E7 - Am) ---
    # [11] Hä-mä-hä-kit rie-muk-seen tans-sii vals-sin + [9] Ja-loil-la mä pol-jen ryt-mi-ä = 20!
    {
        "id": "v3a",
        "name": "Verse 3A · Hämähäkit riemukseen tanssii valssin",
        "bars": 6,
        "lyrics": "[Chorus]\nHämähäkit riemukseen tanssii valssin.\nJaloilla mä poljen rytmiä,",
        "notes": [
            (0.0, 0.75, 52), (0.75, 0.75, 57), (1.5, 0.75, 57), (2.25, 0.75, 60),  # Hä-mä-hä-kit
            (3.0, 1.0, 59), (4.0, 1.0, 57), (5.0, 1.0, 55),                        # rie-muk-seen
            (6.0, 1.0, 57), (7.0, 1.0, 53), (8.0, 1.5, 57), (9.5, 1.5, 53),        # tans-sii vals-sin
            (12.0, 1.0, 52), (13.0, 1.0, 56), (14.0, 1.0, 59),                     # Ja-loil-la
            (15.0, 1.0, 57), (16.0, 1.0, 56), (17.0, 1.0, 52),                     # mä pol-jen
            (18.0, 1.5, 57), (19.5, 1.0, 60), (20.5, 2.0, 57),                     # ryt-mi-ä
        ],
    },
    # --- VERSE 3B (8 waltz bars = 24 beats = 6 four-beat bars; F - C - Dm - E7 - Am) ---
    # [7] vain es-tän it-se-ä-ni + [8] va-ron pääl-le as-tu-mas-ta = 15!
    {
        "id": "v3b",
        "name": "Verse 3B · Varon päälle astumasta",
        "bars": 6,
        "lyrics": "[Chorus]\nvain estän itseäni,\nvaron päälle astumasta.",
        "notes": [
            (0.0, 1.5, 57), (1.5, 1.5, 60), (3.0, 1.5, 57),                        # vain es-tän
            (4.5, 1.5, 53), (6.0, 1.5, 55), (7.5, 1.5, 52), (9.0, 2.0, 55),        # it-se-ä-ni (C)
            (12.0, 1.0, 57), (13.0, 1.0, 53), (14.0, 1.0, 57),                     # va-ron pääl-
            (15.0, 1.0, 56), (16.0, 1.0, 59), (17.0, 1.0, 56),                     # le as-tu-
            (18.0, 1.5, 57), (19.5, 2.5, 57),                                      # mas-ta (Am)
        ],
    },
    # --- CHORUS 3B (8 waltz bars = 24 beats = 6 four-beat bars; Dm - Am - E7 - Am) ---
    # [9] Vaan e-ris-teet ne niil-le kel-paa + [10] Mi-täs täl-le oi-kein kek-si-sin-kään = 19!
    {
        "id": "ch_3b",
        "name": "Chorus 3B · Mitäs tälle oikein keksisinkään",
        "bars": 6,
        "lyrics": "[Chorus]\nVaan eristeet ne niille kelpaa.\nMitäs tälle oikein keksisinkään?",
        "notes": [
            (0.0, 1.0, 53), (1.0, 1.0, 57), (2.0, 1.0, 57),                      # Vaan e-ris-
            (3.0, 1.5, 62), (4.5, 0.5, 60), (5.0, 1.0, 57),                      # teet ne niil-
            (6.0, 1.0, 55), (7.0, 1.5, 57), (8.5, 2.0, 57),                      # le kel-paa (Am)
            (12.0, 1.0, 56), (13.0, 1.0, 59), (14.0, 1.0, 59),                   # Mi-täs täl-
            (15.0, 1.0, 57), (16.0, 1.0, 56), (17.0, 0.5, 52), (17.5, 0.5, 56),  # le oi-kein kek-
            (18.0, 1.0, 57), (19.0, 1.0, 60), (20.0, 2.5, 57),                   # si-sin-kään?
        ],
    },
    # --- OUTRO (12 waltz bars = 36 beats = 9 four-beat bars; Dm - Am - F - G - C - E7 - Am - Dm - E7 - A) ---
    # [10] Hä-mä-hä-kit ker-too pirk-ka-nik-sin + [9] Lyö lau-doil-la peit-toon e-ris-teet + [13] Sil-loin py-syy har-ras läm-pö pir-tin si-säl-lä = 32!
    {
        "id": "out",
        "name": "Outro · Hämähäkkien pirkka-niksi",
        "bars": 9,
        "lyrics": "[Chorus]\nHämähäkit kertoo pirkka-niksin.\nLyö laudoilla peittoon eristeet!\nSilloin pysyy harras lämpö pirtin sisällä.",
        "notes": [
            # Bars 1-4 (beats 0..12): Dm -> Am
            (0.0, 0.75, 53), (0.75, 0.75, 57), (1.5, 0.75, 57), (2.25, 0.75, 60),  # Hä-mä-hä-kit
            (3.0, 1.5, 57), (4.5, 1.5, 53),                                        # ker-too
            (6.0, 1.0, 57), (7.0, 1.0, 55), (8.0, 1.5, 57), (9.5, 1.5, 52),        # pirk-ka-nik-sin
            # Bars 5-8 (beats 12..24): F -> G -> C -> E7
            (12.0, 1.5, 57), (13.5, 0.75, 60), (14.25, 0.75, 60),                  # Lyö lau-doil-
            (15.0, 1.0, 59), (16.0, 1.0, 59), (17.0, 1.0, 55),                     # la peit-toon
            (18.0, 1.5, 60), (19.5, 1.5, 57), (21.0, 2.5, 56),                     # e-ris-teet! (E7)
            # Bars 9-12 (beats 24..36): Am -> Dm -> E7 -> A major warm hearth!
            (24.0, 1.0, 57), (25.0, 1.0, 57), (26.0, 1.0, 60),                     # Sil-loin py-
            (27.0, 1.0, 57), (28.0, 1.0, 53), (29.0, 1.0, 57),                     # syy har-ras
            (30.0, 1.0, 56), (31.0, 1.0, 59), (32.0, 0.5, 57), (32.5, 0.5, 56),    # läm-pö pir-tin
            (33.0, 1.0, 57), (34.0, 1.0, 57), (35.0, 1.0, 57),                     # si-säl-lä (warm A!)
        ],
    },
]


def build_hamahakkivalssi(
    out_dir: Path,
    *,
    singer_ref: Path = DEFAULT_SINGER,
    render: bool = True,
    bounce: bool = True,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    g = ProvenanceGraph()

    bpm_n = g.create_node("decimal", {"value": BPM, "unit": "bpm"}, node_id="tag_bpm", name="Tempo (BPM)")
    key_n = g.create_node("text", {"value": KEY, "language": "", "role": "key"}, node_id="tag_key", name="Song Key")
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)

    eng_inst = "stem_synth" if render else "guide_synth"
    eng_vox = "finnish_svs" if render else "guide_synth"

    def mk_inst_voice(vid: str, name: str, inst_cls: str, tail: float = 1.6) -> str:
        g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": f"warm dry cozy acoustic folk waltz {inst_cls.replace('_', ' ')}",
                "engine_id": eng_inst,
                "model_ref": "stem_synth_v1" if render else "default",
                "default_params": {"instrument": inst_cls, "steps": 24, "guidance_scale": 2.0, "tail_sec": tail},
            },
            node_id=vid,
            name=name,
        )
        return vid

    v_piano = mk_inst_voice("v_piano", "Cabin Waltz Piano", "piano", tail=1.8)
    v_guitar = mk_inst_voice("v_guitar", "Folk Acoustic Guitar", "acoustic_guitar", tail=1.6)
    v_bass = mk_inst_voice("v_bass", "Upright Waltz Bass", "bass", tail=1.4)
    v_violin = mk_inst_voice("v_violin", "Pelimanni Violin", "violin", tail=1.8)
    v_woodwind = mk_inst_voice("v_woodwind", "Bird-Chirp Woodwind", "woodwind", tail=1.4)

    v_vocal = g.create_node(
        "voice",
        {
            "name": "Henri Baritone (SVS v2)",
            "role": "vocal",
            "caption": "warm storytelling Finnish folk baritone vocal, dry close mic",
            "engine_id": eng_vox,
            "model_ref": "finnish_svs_v2" if render else "default",
            "reference_audio_path": str(singer_ref.resolve()) if singer_ref.is_file() else "",
            "default_params": {
                "steps": 24,
                "guidance_scale": 2.05,
                "expression_mode": "flow",
                "expression_strength": 0.48,
                "tail_sec": 0.6,
            },
        },
        node_id="v_vocal",
        name="Henri Baritone (SVS v2)",
    ).id

    def mk_ph(pid: str, name: str, bars: int, notes: list[dict[str, Any]], lyrics: str = "") -> str:
        payload: dict[str, Any] = {"name": name, "length_bars": bars, "notes": notes}
        if lyrics:
            lyr_n = g.create_node("text", {"value": lyrics, "language": "fi", "role": "lyrics"}, label=f"Lyrics: {name}")
            payload["lyrics_node_id"] = lyr_n.id
            payload["language"] = "fi"
        g.create_node("phrase", payload, node_id=pid, name=name)
        return pid

    # Instrument phrases
    p_pno_in = mk_ph("p_pno_in", "Piano · Intro (8w)", 6, _waltz_piano(INTRO_WALTZ))
    p_pno_v = mk_ph("p_pno_v", "Piano · Verse (16w)", 12, _waltz_piano(VERSE_WALTZ))
    p_pno_v2 = mk_ph("p_pno_v2", "Piano · Verse 2 (20w)", 15, _waltz_piano(VERSE2_WALTZ))
    p_pno_ch = mk_ph("p_pno_ch", "Piano · Chorus (16w)", 12, _waltz_piano(CHORUS_WALTZ))
    p_pno_out = mk_ph("p_pno_out", "Piano · Outro (12w)", 9, _waltz_piano(OUTRO_WALTZ))

    p_gtr_in = mk_ph("p_gtr_in", "Guitar · Intro (8w)", 6, _waltz_guitar(INTRO_WALTZ))
    p_gtr_v = mk_ph("p_gtr_v", "Guitar · Verse (16w)", 12, _waltz_guitar(VERSE_WALTZ))
    p_gtr_v2 = mk_ph("p_gtr_v2", "Guitar · Verse 2 (20w)", 15, _waltz_guitar(VERSE2_WALTZ))
    p_gtr_ch = mk_ph("p_gtr_ch", "Guitar · Chorus (16w)", 12, _waltz_guitar(CHORUS_WALTZ))
    p_gtr_out = mk_ph("p_gtr_out", "Guitar · Outro (12w)", 9, _waltz_guitar(OUTRO_WALTZ))

    p_bas_in = mk_ph("p_bas_in", "Bass · Intro (8w)", 6, _waltz_bass(INTRO_BASS))
    p_bas_v = mk_ph("p_bas_v", "Bass · Verse (16w)", 12, _waltz_bass(VERSE_BASS))
    p_bas_v2 = mk_ph("p_bas_v2", "Bass · Verse 2 (20w)", 15, _waltz_bass(VERSE2_BASS))
    p_bas_ch = mk_ph("p_bas_ch", "Bass · Chorus (16w)", 12, _waltz_bass(CHORUS_BASS))
    p_bas_out = mk_ph("p_bas_out", "Bass · Outro (12w)", 9, _waltz_bass(OUTRO_BASS))

    p_vln_in = mk_ph("p_vln_in", "Violin · Pelimanni Intro (8w)", 6, _intro_fiddle_8w())
    p_vln_v3 = mk_ph("p_vln_v3", "Violin · Spider Waltz (16w)", 12, _spider_dance_fiddle_16w())
    p_ww_ch = mk_ph("p_ww_ch", "Woodwind · Bird Chirps (16w)", 12, _bird_woodwind_chorus_16w())
    p_perc_ch = mk_ph("p_perc_ch", "Cabin Waltz Percussion · Chorus (16w)", 12, _cabin_waltz_perc_16w())

    v_perc = g.create_node(
        "voice",
        {
            "name": "Cabin Waltz Percussion (WASM)",
            "role": "instrument",
            "caption": "",
            "engine_id": "wasm_synth" if render else "guide_synth",
            "model_ref": "gestate_drums_v1" if render else "default",
            "default_params": {},
        },
        node_id="v_perc",
        name="Cabin Waltz Percussion (WASM)",
    ).id

    vox_pids: list[str] = []
    for item in WALTZ_VOCALS:
        v_notes = _vnotes(item["lyrics"], item["notes"])
        vox_pids.append(mk_ph(f"ph_{item['id']}", item["name"], int(item["bars"]), v_notes, lyrics=item["lyrics"]))

    engines: dict[str, AudioEngine] = {"guide_synth": GuideSynthEngine()}
    if render:
        engines["stem_synth"] = StemSynthEngine()
        engines["finnish_svs"] = FinnishSVSEngine()
        engines["wasm_synth"] = WasmSynthEngine()
    runner = StudioRunner(AudioBlobStore(out_dir / "audio"), engines=engines)

    def r_inst(pid: str, vid: str, seed: int) -> str:
        ex = runner.render_realization(g, pid, vid, engine_id=eng_inst, seed=seed)
        m = ex.node.payload.get("metrics") or {}
        print(f"  [{eng_inst}] {g.get(pid).name}: oct={m.get('oct_fold')}", flush=True)
        return ex.node.id

    def r_vox(pid: str, seed: int) -> str:
        ex = runner.render_realization(g, pid, v_vocal, engine_id=eng_vox, seed=seed)
        m = ex.node.payload.get("metrics") or {}
        print(f"  [{eng_vox}] {g.get(pid).name}: oct={m.get('oct_fold')}", flush=True)
        return ex.node.id

    print("[valssi] Rendering 18 cozy folk-waltz stems...", flush=True)
    r_pno_in = r_inst(p_pno_in, v_piano, 101)
    r_pno_v = r_inst(p_pno_v, v_piano, 102)
    r_pno_v2 = r_inst(p_pno_v2, v_piano, 103)
    r_pno_ch = r_inst(p_pno_ch, v_piano, 104)
    r_pno_out = r_inst(p_pno_out, v_piano, 105)

    r_gtr_in = r_inst(p_gtr_in, v_guitar, 201)
    r_gtr_v = r_inst(p_gtr_v, v_guitar, 202)
    r_gtr_v2 = r_inst(p_gtr_v2, v_guitar, 203)
    r_gtr_ch = r_inst(p_gtr_ch, v_guitar, 204)
    r_gtr_out = r_inst(p_gtr_out, v_guitar, 205)

    r_bas_in = r_inst(p_bas_in, v_bass, 301)
    r_bas_v = r_inst(p_bas_v, v_bass, 302)
    r_bas_v2 = r_inst(p_bas_v2, v_bass, 303)
    r_bas_ch = r_inst(p_bas_ch, v_bass, 304)
    r_bas_out = r_inst(p_bas_out, v_bass, 305)

    r_vln_in = r_inst(p_vln_in, v_violin, 401)
    r_vln_v3 = r_inst(p_vln_v3, v_violin, 402)
    r_ww_ch = r_inst(p_ww_ch, v_woodwind, 501)

    if render:
        engines["stem_synth"].close()  # type: ignore[attr-defined]

    print("[valssi] Rendering 11 Finnish storytelling baritone vocal phrases...", flush=True)
    vox_r = {pid: r_vox(pid, 700 + i) for i, pid in enumerate(vox_pids)}
    if render:
        engines["finnish_svs"].close()  # type: ignore[attr-defined]

    r_perc_ch = runner.render_realization(g, p_perc_ch, v_perc, engine_id="wasm_synth" if render else "guide_synth", seed=801).node.id
    if render:
        engines["wasm_synth"].close()  # type: ignore[attr-defined]

    # ── Cozy Winter-Cabin Studio Mixer (`deep_baritone_vocal` + carved accompaniment) ──
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, label=lbl).id

    ch_room = g.create_node(
        "mix_channel",
        {
            "name": "Wooden Cabin Room",
            "channel_key": "room",
            "gain_node_id": _dec(-3.0, "dB", "Room Gain"),
            "pan_node_id": _dec(0.0, "pan", "Room Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 180},
                    {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 1.5},
                ],
                "studio_room_send",
                "Cabin Room FX",
            ),
        },
        node_id="ch_room",
        name="Wooden Cabin Room",
    ).id

    def mk_ch(cid: str, key: str, name: str, gain_db: float, pan: float, send: float, fx_mods: list[dict[str, Any]], preset: str = "custom") -> str:
        return g.create_node(
            "mix_channel",
            {
                "name": name,
                "channel_key": key,
                "gain_node_id": _dec(gain_db, "dB", f"{name} Gain"),
                "pan_node_id": _dec(pan, "pan", f"{name} Pan"),
                "fx_chain_node_id": _fx(fx_mods, preset, f"{name} FX"),
                "sends": [{"send_id": f"s_{key}", "target_channel_id": ch_room, "pre_fader": False, "level_node_id": _dec(send, "send", f"{name} Room")}],
            },
            node_id=cid,
            name=name,
        ).id

    ch_vocal = mk_ch(
        "ch_vocal", "lead_vocal", "Henri Baritone", 5.2, 0.0, 0.12,
        [dict(m) for m in FX_ROLE_PRESETS["deep_baritone_vocal"]],
        preset="deep_baritone_vocal",
    )
    ch_piano = mk_ch("ch_piano", "piano", "Waltz Piano", -2.8, -0.25, 0.18, [
        {"type": "hpf", "enabled": True, "freq_hz": 75},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -1.0, "high_db": 1.0},
    ])
    ch_guitar = mk_ch("ch_guitar", "guitar", "Folk Guitar", -2.5, 0.28, 0.16, [
        {"type": "hpf", "enabled": True, "freq_hz": 100},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -0.5, "high_db": 1.5},
    ])
    ch_bass = mk_ch("ch_bass", "bass", "Upright Bass", -2.0, 0.0, 0.04, [dict(m) for m in FX_ROLE_PRESETS["bass"]], preset="bass")
    ch_violin = mk_ch("ch_violin", "violin", "Pelimanni Violin", -1.5, 0.22, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.5, "high_db": 1.5},
    ])
    ch_woodwind = mk_ch("ch_woodwind", "woodwind", "Bird Woodwind", -2.0, -0.22, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 200},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 0.5, "high_db": 1.5},
    ])
    ch_perc = mk_ch("ch_perc", "perc", "Cabin Percussion", -8.0, 0.0, 0.14, [
        {"type": "hpf", "enabled": True, "freq_hz": 45},
        {"type": "eq3", "enabled": True, "low_db": 0.0, "mid_db": -1.0, "high_db": 0.5},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Hämähäkkivalssi Master",
            "channel_ids": [ch_vocal, ch_piano, ch_guitar, ch_bass, ch_violin, ch_woodwind, ch_perc, ch_room],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-14.0, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx([{"type": "limiter", "enabled": True, "ceiling_db": -1.0}], "master", "Master Limiter"),
        },
        node_id="mix_master",
        name="Hämähäkkivalssi Master",
    )

    g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": 0.0, "value": 0.0, "interp": "linear"},
                {"beat": 7.8, "value": -1.5, "interp": "linear"},
                {"beat": 10.8, "value": -10.0, "interp": "linear"},
                {"beat": 12.0, "value": -28.0, "interp": "linear"},
            ],
        },
        node_id="curve_outro",
        name="Warm Cabin Outro Fade",
    )

    # ── Exact Waltz Timeline (120 waltz bars = 360 beats = 163.6s @ 132 BPM!) ──
    #   0..24   (8w):  Intro (Fiddle + Piano + Guitar + Bass)
    #  24..72  (16w):  Verse 1 ("Kahvinkeitin hiljaa huokaa...")
    #  72..120 (16w):  Chorus 1 ("Linnut sisään... En lentäviä sisälle huolisikaan") + Bird Woodwind
    # 120..180 (20w):  Verse 2 ("Kahvin tuoksu hämähäkit herättää...")
    # 180..228 (16w):  Chorus 2 ("Linnut sisään... Kylmä sisälle aukoista karkaa") + Bird Woodwind
    # 228..276 (16w):  Verse 3 ("Hämähäkit riemukseen tanssii valssin...") + Spider-Dance Fiddle!
    # 276..324 (16w):  Chorus 3 ("Linnut sisään... Mitäs tälle oikein keksisinkään?") + Bird Woodwind
    # 324..360 (12w):  Outro ("Hämähäkit kertoo pirkka-niksin... harras lämpö pirtin sisällä")
    g.create_node(
        "track",
        {
            "name": "Hämähäkkivalssi (Pirtin Lämpö)",
            "lanes": [
                {"lane_id": "lane_vocal", "name": "Henri Baritone"},
                {"lane_id": "lane_violin", "name": "Pelimanni Violin"},
                {"lane_id": "lane_woodwind", "name": "Bird Woodwind"},
                {"lane_id": "lane_piano", "name": "Waltz Piano"},
                {"lane_id": "lane_guitar", "name": "Folk Guitar"},
                {"lane_id": "lane_bass", "label": "Upright Bass", "default_channel": "bass"},
                {"lane_id": "lane_perc", "label": "Cabin Percussion", "default_channel": "perc"},
                {"lane_id": "lane_auto", "label": "Master Automation", "default_channel": "master"},
            ],
            "clips": [
                # Intro (0..24)
                {"clip_id": "in_vln", "source_node_id": r_vln_in, "start_beat": 0.0, "lane_id": "lane_violin", "channel": "violin", "fade_in_sec": 0.2},
                {"clip_id": "in_pno", "source_node_id": r_pno_in, "start_beat": 0.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "in_gtr", "source_node_id": r_gtr_in, "start_beat": 0.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "in_bas", "source_node_id": r_bas_in, "start_beat": 0.0, "lane_id": "lane_bass", "channel": "bass"},
                # Verse 1 (24..72)
                {"clip_id": "v1_pno", "source_node_id": r_pno_v, "start_beat": 24.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "v1_gtr", "source_node_id": r_gtr_v, "start_beat": 24.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v1_bas", "source_node_id": r_bas_v, "start_beat": 24.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v1_va", "source_node_id": vox_r["ph_v1a"], "start_beat": 24.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "v1_vb", "source_node_id": vox_r["ph_v1b"], "start_beat": 48.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Chorus 1 (72..120)
                {"clip_id": "c1_pno", "source_node_id": r_pno_ch, "start_beat": 72.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "c1_gtr", "source_node_id": r_gtr_ch, "start_beat": 72.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "c1_bas", "source_node_id": r_bas_ch, "start_beat": 72.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "c1_ww", "source_node_id": r_ww_ch, "start_beat": 72.0, "lane_id": "lane_woodwind", "channel": "woodwind"},
                {"clip_id": "c1_pr", "source_node_id": r_perc_ch, "start_beat": 72.0, "lane_id": "lane_perc", "channel": "perc"},
                {"clip_id": "c1_va", "source_node_id": vox_r["ph_ch_a"], "start_beat": 72.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "c1_vb", "source_node_id": vox_r["ph_ch_1b"], "start_beat": 96.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Verse 2 (120..180)
                {"clip_id": "v2_pno", "source_node_id": r_pno_v2, "start_beat": 120.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "v2_gtr", "source_node_id": r_gtr_v2, "start_beat": 120.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v2_bas", "source_node_id": r_bas_v2, "start_beat": 120.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v2_va", "source_node_id": vox_r["ph_v2a"], "start_beat": 120.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "v2_vb", "source_node_id": vox_r["ph_v2b"], "start_beat": 144.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Chorus 2 (180..228)
                {"clip_id": "c2_pno", "source_node_id": r_pno_ch, "start_beat": 180.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "c2_gtr", "source_node_id": r_gtr_ch, "start_beat": 180.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "c2_bas", "source_node_id": r_bas_ch, "start_beat": 180.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "c2_ww", "source_node_id": r_ww_ch, "start_beat": 180.0, "lane_id": "lane_woodwind", "channel": "woodwind"},
                {"clip_id": "c2_pr", "source_node_id": r_perc_ch, "start_beat": 180.0, "lane_id": "lane_perc", "channel": "perc"},
                {"clip_id": "c2_va", "source_node_id": vox_r["ph_ch_a"], "start_beat": 180.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "c2_vb", "source_node_id": vox_r["ph_ch_2b"], "start_beat": 204.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Verse 3 (228..276) — Spider Dance with Playful Violin!
                {"clip_id": "v3_pno", "source_node_id": r_pno_v, "start_beat": 228.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "v3_gtr", "source_node_id": r_gtr_v, "start_beat": 228.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v3_bas", "source_node_id": r_bas_v, "start_beat": 228.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v3_vln", "source_node_id": r_vln_v3, "start_beat": 228.0, "lane_id": "lane_violin", "channel": "violin"},
                {"clip_id": "v3_va", "source_node_id": vox_r["ph_v3a"], "start_beat": 228.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "v3_vb", "source_node_id": vox_r["ph_v3b"], "start_beat": 252.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Chorus 3 (276..324)
                {"clip_id": "c3_pno", "source_node_id": r_pno_ch, "start_beat": 276.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "c3_gtr", "source_node_id": r_gtr_ch, "start_beat": 276.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "c3_bas", "source_node_id": r_bas_ch, "start_beat": 276.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "c3_ww", "source_node_id": r_ww_ch, "start_beat": 276.0, "lane_id": "lane_woodwind", "channel": "woodwind"},
                {"clip_id": "c3_pr", "source_node_id": r_perc_ch, "start_beat": 276.0, "lane_id": "lane_perc", "channel": "perc"},
                {"clip_id": "c3_va", "source_node_id": vox_r["ph_ch_a"], "start_beat": 276.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "c3_vb", "source_node_id": vox_r["ph_ch_3b"], "start_beat": 300.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Outro (324..360): Pirkka-niksi & cozy warm cabin hearth!
                {"clip_id": "out_pno", "source_node_id": r_pno_out, "start_beat": 324.0, "lane_id": "lane_piano", "channel": "piano", "fade_out_sec": 2.0},
                {"clip_id": "out_gtr", "source_node_id": r_gtr_out, "start_beat": 324.0, "lane_id": "lane_guitar", "channel": "guitar", "fade_out_sec": 2.0},
                {"clip_id": "out_bas", "source_node_id": r_bas_out, "start_beat": 324.0, "lane_id": "lane_bass", "channel": "bass", "fade_out_sec": 2.0},
                {"clip_id": "out_v", "source_node_id": vox_r["ph_out"], "start_beat": 324.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
            ],
            "automations": [
                {"auto_id": "auto_out", "curve_node_id": "curve_outro", "channel": "master", "param": "gain_db", "start_beat": 348.0, "duration_beats": 12.0, "lane_id": "lane_auto"},
            ],
        },
        node_id="track_song",
        name="Hämähäkkivalssi (Pirtin Lämpö)",
        metadata={"active": True},
    )

    master_wav: str | None = None
    if bounce:
        print("[valssi] Bouncing full 2:44 Finnish Spider Waltz Master...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "hamahakkivalssi.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)

    g._undo_stack.clear()
    g._redo_stack.clear()
    g.save_json(out_dir / "studio.json")
    return {
        "project_dir": str(out_dir),
        "duration_sec": round(360.0 * 60.0 / float(BPM), 2),
        "node_count": len(g.nodes()),
        "master_wav": master_wav,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate 'Hämähäkkivalssi (Pirtin Lämpö)' (3/4 Finnish folk waltz, 100% Super-Instrument 2.0).")
    ap.add_argument("project_dir", type=Path)
    ap.add_argument("--singer", type=Path, default=DEFAULT_SINGER)
    ap.add_argument("--guide-only", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()

    res = build_hamahakkivalssi(args.project_dir, singer_ref=args.singer, render=not args.guide_only, bounce=args.bounce)
    print(f"\nGenerated 'Hämähäkkivalssi' ({res['duration_sec']}s, {res['node_count']} DAG nodes):")
    print(f"  Project: {res['project_dir']}")
    if res["master_wav"]:
        print(f"  Master:  {res['master_wav']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
