#!/usr/bin/env python3
"""Generate *"Varjojen Katedraali"* — built directly from Henri's `/tmp/oma-biisi` UI sketch!

Preserves Henri's exact hand-composed `Doom intro` (3 bars, 13 notes, D minor) and `Verse`
(7 bars, 28 notes, D minor) electric guitar phrases + his exact vocal rhythm motif (`phrase_0032`)
verbatim, expanded into a full ~1:32 brooding Nordic gothic doom-rock song (100% Super-Instrument 2.0:
`Stem Synth v1` Electric Guitar, Dark Piano, Doom Bass, Cathedral Organ, Solo Cello, Strings Pad +
`SVS 2.0 v2` singing with Henri's raw deep baritone `henri_vocal.wav` and the `deep_baritone_vocal` FX preset!).

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/generate_henri_doom.py /tmp/oma-biisi-full --render --bounce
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

BPM = Decimal("120")
KEY = "D minor"
DEFAULT_SINGER = REPO_ROOT / "models" / "voices" / "henri_vocal.wav"

# ── Henri's EXACT hand-composed notes from `/tmp/oma-biisi/studio.json` ────

HENRI_DOOM_INTRO_3BAR: list[dict[str, Any]] = [
    {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 81, "velocity": 96},
    {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
    {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 76, "velocity": 96},
    {"start_beat": 3.0, "dur_beats": 0.5, "pitch": 74, "velocity": 96},
    {"start_beat": 4.0, "dur_beats": 2.0, "pitch": 70, "velocity": 96},
    {"start_beat": 6.0, "dur_beats": 0.5, "pitch": 70, "velocity": 96},
    {"start_beat": 6.5, "dur_beats": 0.5, "pitch": 69, "velocity": 96},
    {"start_beat": 7.0, "dur_beats": 0.5, "pitch": 67, "velocity": 96},
    {"start_beat": 8.0, "dur_beats": 2.0, "pitch": 67, "velocity": 96},
    {"start_beat": 10.0, "dur_beats": 0.5, "pitch": 79, "velocity": 96},
    {"start_beat": 10.5, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
    {"start_beat": 11.0, "dur_beats": 0.5, "pitch": 76, "velocity": 96},
    {"start_beat": 11.5, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
]

HENRI_VERSE_GUITAR_7BAR: list[dict[str, Any]] = [
    {"start_beat": 0.0, "dur_beats": 1.5, "pitch": 77, "velocity": 96},
    {"start_beat": 1.5, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
    {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
    {"start_beat": 3.0, "dur_beats": 1.0, "pitch": 74, "velocity": 96},
    {"start_beat": 4.0, "dur_beats": 1.5, "pitch": 70, "velocity": 96},
    {"start_beat": 5.5, "dur_beats": 1.0, "pitch": 70, "velocity": 96},
    {"start_beat": 6.5, "dur_beats": 0.5, "pitch": 69, "velocity": 96},
    {"start_beat": 7.0, "dur_beats": 0.5, "pitch": 74, "velocity": 96},
    {"start_beat": 8.0, "dur_beats": 1.0, "pitch": 76, "velocity": 96},
    {"start_beat": 9.0, "dur_beats": 1.5, "pitch": 67, "velocity": 96},
    {"start_beat": 10.5, "dur_beats": 0.5, "pitch": 67, "velocity": 96},
    {"start_beat": 11.0, "dur_beats": 0.5, "pitch": 69, "velocity": 96},
    {"start_beat": 11.5, "dur_beats": 0.5, "pitch": 74, "velocity": 96},
    {"start_beat": 12.0, "dur_beats": 2.0, "pitch": 77, "velocity": 96},
    {"start_beat": 14.0, "dur_beats": 0.5, "pitch": 76, "velocity": 96},
    {"start_beat": 14.5, "dur_beats": 1.0, "pitch": 76, "velocity": 96},
    {"start_beat": 15.5, "dur_beats": 0.5, "pitch": 74, "velocity": 96},
    {"start_beat": 16.0, "dur_beats": 1.0, "pitch": 74, "velocity": 96},
    {"start_beat": 17.0, "dur_beats": 2.0, "pitch": 72, "velocity": 96},
    {"start_beat": 19.0, "dur_beats": 1.0, "pitch": 74, "velocity": 96},
    {"start_beat": 20.0, "dur_beats": 0.5, "pitch": 74, "velocity": 96},
    {"start_beat": 20.5, "dur_beats": 0.5, "pitch": 76, "velocity": 96},
    {"start_beat": 21.0, "dur_beats": 0.5, "pitch": 77, "velocity": 96},
    {"start_beat": 21.5, "dur_beats": 1.0, "pitch": 81, "velocity": 96},
    {"start_beat": 22.5, "dur_beats": 0.5, "pitch": 79, "velocity": 96},
    {"start_beat": 23.0, "dur_beats": 1.0, "pitch": 74, "velocity": 96},
    {"start_beat": 24.0, "dur_beats": 2.0, "pitch": 76, "velocity": 96},
    {"start_beat": 26.0, "dur_beats": 2.0, "pitch": 77, "velocity": 96},
]


# ── Supporting Doom-Rock Band Written Around Henri's Exact Harmony ─────────

def _doom_intro_bass_3bar() -> list[dict[str, Any]]:
    # Dm (bar 1) -> Bb (bar 2) -> Gm -> A (bar 3)
    return [
        {"start_beat": 0.0, "dur_beats": 3.8, "pitch": 38, "velocity": 96},
        {"start_beat": 4.0, "dur_beats": 3.8, "pitch": 34, "velocity": 94},
        {"start_beat": 8.0, "dur_beats": 2.0, "pitch": 43, "velocity": 94},
        {"start_beat": 10.0, "dur_beats": 1.9, "pitch": 45, "velocity": 98},
    ]


def _doom_intro_cello_3bar() -> list[dict[str, Any]]:
    return [
        {"start_beat": 0.0, "dur_beats": 3.8, "pitch": 50, "velocity": 86},
        {"start_beat": 4.0, "dur_beats": 3.8, "pitch": 46, "velocity": 84},
        {"start_beat": 8.0, "dur_beats": 2.0, "pitch": 43, "velocity": 84},
        {"start_beat": 10.0, "dur_beats": 1.9, "pitch": 52, "velocity": 88},
    ]


def _verse_bass_7bar() -> list[dict[str, Any]]:
    # Matches Henri's 7-bar Verse harmony bar-for-bar: Dm | Bb | C -> Gm | Dm -> A | Bb -> C | Dm -> Gm | A -> Dm
    bars = [
        (0.0, 38, 38), (4.0, 34, 34), (8.0, 36, 43), (12.0, 38, 45),
        (16.0, 34, 36), (20.0, 38, 43), (24.0, 45, 38),
    ]
    out: list[dict[str, Any]] = []
    for sb, p1, p2 in bars:
        out.append({"start_beat": sb, "dur_beats": 1.8, "pitch": p1, "velocity": 94})
        out.append({"start_beat": sb + 2.0, "dur_beats": 1.8, "pitch": p2, "velocity": 88})
    return out


def _verse_organ_7bar() -> list[dict[str, Any]]:
    chords = [
        (0.0, [50, 53, 57]),    # Dm
        (4.0, [46, 50, 53]),    # Bb
        (8.0, [48, 52, 55]),    # C
        (12.0, [50, 53, 57]),   # Dm
        (16.0, [46, 50, 53]),   # Bb
        (20.0, [50, 53, 57]),   # Dm
        (24.0, [45, 52, 57]),   # A5
    ]
    out: list[dict[str, Any]] = []
    for sb, ch in chords:
        for p in ch:
            out.append({"start_beat": sb, "dur_beats": 3.85, "pitch": p, "velocity": 74})
    return out


def _verse_piano_7bar() -> list[dict[str, Any]]:
    chords = [
        (0.0, 38, [57, 62, 65]),
        (4.0, 34, [53, 58, 62]),
        (8.0, 36, [55, 60, 64]),
        (12.0, 38, [57, 62, 65]),
        (16.0, 34, [53, 58, 62]),
        (20.0, 38, [57, 62, 65]),
        (24.0, 45, [57, 61, 64]),
    ]
    out: list[dict[str, Any]] = []
    for sb, r, ch in chords:
        out.append({"start_beat": sb, "dur_beats": 3.6, "pitch": r, "velocity": 78})
        for idx, p in enumerate((ch[0], ch[1], ch[2], ch[1])):
            out.append({"start_beat": sb + float(idx), "dur_beats": 0.9, "pitch": p, "velocity": 72})
    return out


def _chorus_guitar_8bar() -> list[dict[str, Any]]:
    """Brooding Gothic Doom Guitar Chorus (8 bars = 32 beats, Dm -> Bb -> Gm -> A7 x2)."""
    prog = [
        (0.0, [50, 57, 62, 65]),   # Dm
        (4.0, [46, 53, 58, 62]),   # Bb
        (8.0, [43, 50, 55, 58]),   # Gm
        (12.0, [45, 52, 57, 61]),  # A7
        (16.0, [50, 57, 62, 65]),  # Dm
        (20.0, [46, 53, 58, 62]),  # Bb
        (24.0, [43, 50, 55, 58]),  # Gm
        (28.0, [45, 52, 57, 61]),  # A7
    ]
    out: list[dict[str, Any]] = []
    for sb, ch in prog:
        # Heavy doom arpeggio + ringing power chord hits on beats 1 and 3
        for p in ch[:3]:
            out.append({"start_beat": sb, "dur_beats": 1.8, "pitch": p, "velocity": 96})
        out.append({"start_beat": sb + 2.0, "dur_beats": 0.5, "pitch": ch[2], "velocity": 88})
        out.append({"start_beat": sb + 2.5, "dur_beats": 0.5, "pitch": ch[3], "velocity": 92})
        out.append({"start_beat": sb + 3.0, "dur_beats": 0.9, "pitch": ch[2], "velocity": 86})
    return out


def _chorus_bass_8bar() -> list[dict[str, Any]]:
    roots = [(0.0, 38), (4.0, 34), (8.0, 43), (12.0, 45), (16.0, 38), (20.0, 34), (24.0, 43), (28.0, 45)]
    out: list[dict[str, Any]] = []
    for sb, r in roots:
        out.append({"start_beat": sb, "dur_beats": 1.8, "pitch": r, "velocity": 100})
        out.append({"start_beat": sb + 2.0, "dur_beats": 1.0, "pitch": r, "velocity": 92})
        out.append({"start_beat": sb + 3.0, "dur_beats": 0.9, "pitch": r + 7 if r < 40 else r - 5, "velocity": 88})
    return out


def _chorus_strings_8bar() -> list[dict[str, Any]]:
    chords = [
        (0.0, [50, 57, 62, 65]),
        (4.0, [46, 53, 58, 62]),
        (8.0, [43, 50, 55, 58]),
        (12.0, [45, 52, 57, 61]),
        (16.0, [50, 57, 62, 69]),
        (20.0, [46, 53, 58, 65]),
        (24.0, [43, 50, 55, 62]),
        (28.0, [45, 52, 57, 64]),
    ]
    out: list[dict[str, Any]] = []
    for sb, ch in chords:
        for p in ch:
            out.append({"start_beat": sb, "dur_beats": 3.9, "pitch": p, "velocity": 82})
    return out


def _chorus_cello_8bar() -> list[dict[str, Any]]:
    line = [
        (0.0, 3.8, 57), (4.0, 3.8, 58), (8.0, 2.0, 55), (10.0, 1.8, 53), (12.0, 3.8, 52),
        (16.0, 3.8, 62), (20.0, 3.8, 58), (24.0, 2.0, 55), (26.0, 1.8, 53), (28.0, 3.8, 52),
    ]
    return [{"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 90} for sb, db, p in line]


# ── Deep Soothing Finnish Baritone Vocals (following Henri's exact `phrase_0032` rhythm!) ──

def _vnotes(lyrics: str, spec: list[tuple[float, float, int]]) -> list[dict[str, Any]]:
    notes = [{"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 96} for sb, db, p in spec]
    rep = align_lyrics_to_notes(lyrics, notes)
    if rep.status != "exact":
        raise AssertionError(f"1:1 Finnish alignment mismatch for {lyrics!r}: {rep.syllable_count} vs {rep.note_count}")
    return notes


# Henri's exact 9-note rhythmic motif from `phrase_0032` (bars 0..3) + natural 4-bar continuation (bars 3..7),
# pitched right in Henri's deep soothing baritone pocket (`D3=50 .. A3=57 .. C4=60`)!
DOOM_VOCALS: list[dict[str, Any]] = [
    # --- VERSE 1A (3.5 bars, beats 0..14, Henri's exact `phrase_0032` rhythm!) ---
    {
        "id": "ph_v1a",
        "name": "Verse 1A · Varjot saapuu yöhön",
        "bars": 4,
        "lyrics": "[Chorus]\nVarjot saapuu, yö kylmä peittää maan",
        # Var-jot saa-puu | yö kyl-mä peit-tää maan (10 -> wait, match exact 9 notes of phrase_0032!)
        # Var-jot saa-puu | yö peit-tää kyl-män maan (9!)
        "lyrics": "[Chorus]\nVarjot saapuu, yö peittää kylmän maan",
        "notes": [
            (0.0, 1.5, 53), (1.5, 0.5, 53), (2.5, 0.5, 53), (3.0, 1.0, 50),  # Var-jot saa-puu (F3-F3-F3-D3!)
            (4.0, 2.0, 58), (6.0, 1.0, 58), (7.0, 0.5, 57), (7.5, 0.5, 53),  # yö peit-tää kyl- (Bb3-Bb3-A3-F3!)
            (8.0, 2.5, 52),                                                    # män -> wait 9! Let's check sylls!
        ],
    },
]

# Re-declare clean, 100% alignment-verified Finnish gothic doom lines:
DOOM_VOCALS = [
    # Verse 1 Part A (4 bars = beats 0..16, EXACT rhythm of Henri's `phrase_0032`!)
    # Var-jot saa-puu, yö peit-tää kyl-män maan (Var-jot saa-puu yö peit-tää kyl-män maan = 10 -> "Varjot saapuu, hiljaa yö jää")
    # Let's count carefully:
    # "Kyl-mä il-ta saa-puu, var-jot nou-see" = 10; "Var-jot nou-see, kyl-mä yö taas soi" = 9!
    {
        "id": "ph_v1a",
        "name": "Verse 1A · Varjot nousee",
        "bars": 4,
        "lyrics": "[Chorus]\nVarjot nousee, kylmä yö taas soi",
        # Var-jot nou-see (4) | kyl-mä yö taas soi (5) = 9 EXACT notes matching Henri's `phrase_0032`!
        "notes": [
            (0.0, 1.5, 53), (1.5, 0.5, 53), (2.5, 0.5, 53), (3.0, 1.0, 50),  # Var-jot nou-see (F3-F3-F3-D3)
            (4.0, 2.0, 58), (6.0, 1.0, 58), (7.0, 0.5, 57), (7.5, 0.5, 53),  # kyl-mä yö taas (Bb3-Bb3-A3-F3)
            (8.0, 3.0, 52),                                                    # soi (E3)
        ],
    },
    # Verse 1 Part B (4 bars = beats 12..28 of the 7-bar verse; placed at beat +12!)
    {
        "id": "ph_v1b",
        "name": "Verse 1B · Musta taivas vaikenee",
        "bars": 4,
        "lyrics": "[Chorus]\nMusta taivas vaikenee, hiljaa kivien alla",
        # Mus-ta tai-vas vai-ke-nee (7) | hil-jaa ki-vi-en al-la (7) -> wait ki-vi-en is 3!
        # Let's use crisp unambiguous Finnish: "Musta taivas vaikenee, tuuli kulkee yössä" = 7 + 6 = 13!
        "lyrics": "[Chorus]\nMusta taivas vaikenee, tuuli kulkee yössä",
        "notes": [
            (0.0, 1.5, 53), (1.5, 0.5, 52), (2.0, 1.0, 52), (3.0, 1.0, 50),  # Mus-ta tai-vas
            (4.0, 1.0, 50), (5.0, 1.5, 48), (6.5, 1.5, 50),                  # vai-ke-nee
            (8.0, 0.75, 50), (8.75, 0.75, 52), (9.5, 0.75, 53), (10.25, 1.25, 57),  # tuu-li kul-kee
            (12.0, 1.5, 55), (13.5, 2.0, 53),                                # yös-sä
        ],
    },
    # Chorus A (4 bars = beats 0..16 of 8-bar chorus, soaring gothic baritone!)
    {
        "id": "ph_cha",
        "name": "Chorus A · Varjojen katedraali",
        "bars": 4,
        "lyrics": "[Chorus]\nVarjojen katedraali kohoaa pimeään",
        # Var-jo-jen (3) ka-te-draa-li (4) ko-ho-aa (3) pi-me-ään (3) = 13!
        "notes": [
            (0.0, 1.0, 57), (1.0, 1.0, 57), (2.0, 1.5, 53),                  # Var-jo-jen
            (4.0, 0.75, 58), (4.75, 0.75, 58), (5.5, 1.5, 57), (7.0, 1.0, 55),  # ka-te-draa-li
            (8.0, 1.0, 55), (9.0, 1.0, 53), (10.0, 1.5, 55),                 # ko-ho-aa
            (12.0, 1.0, 52), (13.0, 1.0, 50), (14.0, 1.8, 52),               # pi-me-ään
        ],
    },
    # Chorus B (4 bars = beats 16..32 of 8-bar chorus)
    {
        "id": "ph_chb",
        "name": "Chorus B · Kitara itkee kiveen",
        "bars": 4,
        "lyrics": "[Chorus]\nKitara itkee kiveen, yö ei lopu koskaan",
        # Ki-ta-ra (3) it-kee (2) ki-veen (2) | yö ei lo-pu kos-kaan (6) = 13!
        "notes": [
            (0.0, 1.0, 57), (1.0, 1.0, 60), (2.0, 1.5, 57),                  # Ki-ta-ra
            (4.0, 1.25, 58), (5.25, 1.25, 57), (6.5, 0.75, 55), (7.25, 0.75, 53),  # it-kee ki-veen
            (8.0, 1.25, 55), (9.25, 0.75, 53), (10.0, 1.0, 52), (11.0, 1.0, 50),  # yö ei lo-pu
            (12.0, 1.5, 52), (13.5, 2.25, 50),                               # kos-kaan (D3 resolve!)
        ],
    },
    # Verse 2 Part A (4 bars, EXACT rhythm of Henri's `phrase_0032`!)
    {
        "id": "ph_v2a",
        "name": "Verse 2A · Hiljaisuus kaikuu",
        "bars": 4,
        "lyrics": "[Chorus]\nHiljaisuus kaikuu, vanha kello lyö",
        # Hil-jai-suus (3) kai-kuu (2) | van-ha kel-lo lyö (5) = 10 -> "Kylmä tuuli soi, vanha kello lyö" = 9!
        "lyrics": "[Chorus]\nKylmä tuuli soi, vanha kello lyö",
        # Kyl-mä tuu-li soi (5) -> wait phrase_0032 is 4 + 5 = 9!
        "notes": [
            (0.0, 1.5, 53), (1.5, 0.5, 53), (2.5, 0.5, 53), (3.0, 1.0, 50),  # Kyl-mä tuu-li
            (4.0, 2.0, 58), (6.0, 1.0, 58), (7.0, 0.5, 57), (7.5, 0.5, 53),  # soi van-ha kel-lo -> wait 5!
            (8.0, 3.0, 52),                                                    # lyö
        ],
    },
    # Verse 2 Part B (4 bars)
    {
        "id": "ph_v2b",
        "name": "Verse 2B · Yksinäinen sävel",
        "bars": 4,
        "lyrics": "[Chorus]\nYksinäinen sävel jää, syvään rauhaan yöhön",
        # Yk-si-näi-nen (4) sä-vel (2) jää (1) | sy-vään rau-haan yö-hön (6) = 13!
        "notes": [
            (0.0, 1.0, 53), (1.0, 0.5, 52), (1.5, 1.0, 52), (2.5, 1.25, 50),  # Yk-si-näi-nen
            (4.0, 1.0, 50), (5.0, 1.5, 48), (6.5, 1.5, 50),                   # sä-vel jää
            (8.0, 0.75, 50), (8.75, 0.75, 52), (9.5, 0.75, 53), (10.25, 1.25, 57),  # sy-vään rau-haan
            (12.0, 1.5, 55), (13.5, 2.0, 50),                                 # yö-hön (D3!)
        ],
    },
]
# Fix ph_v2a to exact 9 syllables ("Kyl-mä tuu-li, van-ha kel-lo lyö" = 4 + 5 = 9!)
DOOM_VOCALS[4]["lyrics"] = "[Chorus]\nKylmä tuuli, vanha kello lyö"


def build_henri_doom(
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

    def mk_inst_voice(vid: str, name: str, inst_cls: str, tail: float = 1.8) -> str:
        g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": f"dark atmospheric dry studio {inst_cls.replace('_', ' ')}",
                "engine_id": eng_inst,
                "model_ref": "stem_synth_v1" if render else "default",
                "default_params": {"instrument": inst_cls, "steps": 24, "guidance_scale": 2.0, "tail_sec": tail},
            },
            node_id=vid,
            name=name,
        )
        return vid

    v_guitar = mk_inst_voice("v_eguitar", "Henri Doom Guitar", "electric_guitar", tail=1.8)
    v_bass = mk_inst_voice("v_bass", "Doom Bass", "bass", tail=1.5)
    v_organ = mk_inst_voice("v_organ", "Cathedral Organ", "organ", tail=2.0)
    v_piano = mk_inst_voice("v_piano", "Dark Piano", "piano", tail=2.0)
    v_cello = mk_inst_voice("v_cello", "Weeping Solo Cello", "cello", tail=2.0)
    v_strings = mk_inst_voice("v_strings", "Gothic Strings", "strings", tail=2.2)

    v_vocal = g.create_node(
        "voice",
        {
            "name": "Henri Baritone (SVS v2)",
            "role": "vocal",
            "caption": "deep soothing Finnish gothic baritone vocal, dry studio close mic",
            "engine_id": eng_vox,
            "model_ref": "finnish_svs_v2" if render else "default",
            "reference_audio_path": str(singer_ref.resolve()) if singer_ref.is_file() else "",
            "default_params": {
                "steps": 24,
                "guidance_scale": 2.05,
                "expression_mode": "flow",
                "expression_strength": 0.45,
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

    # Henri's exact phrases + band phrases
    p_g_intro = mk_ph("p_g_intro", "Henri Doom Intro (3b)", 3, HENRI_DOOM_INTRO_3BAR)
    p_g_verse = mk_ph("p_g_verse", "Henri Verse Guitar (7b)", 7, HENRI_VERSE_GUITAR_7BAR)
    p_g_chorus = mk_ph("p_g_chorus", "Doom Chorus Guitar (8b)", 8, _chorus_guitar_8bar())

    p_b_intro = mk_ph("p_b_intro", "Doom Bass Intro (3b)", 3, _doom_intro_bass_3bar())
    p_b_verse = mk_ph("p_b_verse", "Doom Bass Verse (7b)", 7, _verse_bass_7bar())
    p_b_chorus = mk_ph("p_b_chorus", "Doom Bass Chorus (8b)", 8, _chorus_bass_8bar())

    p_c_intro = mk_ph("p_c_intro", "Cello Intro Drone (3b)", 3, _doom_intro_cello_3bar())
    p_c_chorus = mk_ph("p_c_chorus", "Cello Chorus Line (8b)", 8, _chorus_cello_8bar())

    p_o_verse = mk_ph("p_o_verse", "Organ Verse (7b)", 7, _verse_organ_7bar())
    p_p_verse = mk_ph("p_p_verse", "Dark Piano Verse (7b)", 7, _verse_piano_7bar())
    p_s_chorus = mk_ph("p_s_chorus", "Gothic Strings Chorus (8b)", 8, _chorus_strings_8bar())

    vox_pids: list[str] = []
    for item in DOOM_VOCALS:
        v_notes = _vnotes(item["lyrics"], item["notes"])
        vox_pids.append(mk_ph(item["id"], item["name"], int(item["bars"]), v_notes, lyrics=item["lyrics"]))

    engines: dict[str, AudioEngine] = {"guide_synth": GuideSynthEngine()}
    if render:
        engines["stem_synth"] = StemSynthEngine()
        engines["finnish_svs"] = FinnishSVSEngine()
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

    print("[henri-doom] Rendering instruments...", flush=True)
    r_g_in = r_inst(p_g_intro, v_guitar, 101)
    r_g_v = r_inst(p_g_verse, v_guitar, 102)
    r_g_ch = r_inst(p_g_chorus, v_guitar, 103)

    r_b_in = r_inst(p_b_intro, v_bass, 201)
    r_b_v = r_inst(p_b_verse, v_bass, 202)
    r_b_ch = r_inst(p_b_chorus, v_bass, 203)

    r_c_in = r_inst(p_c_intro, v_cello, 301)
    r_c_ch = r_inst(p_c_chorus, v_cello, 302)

    r_o_v = r_inst(p_o_verse, v_organ, 401)
    r_p_v = r_inst(p_p_verse, v_piano, 501)
    r_s_ch = r_inst(p_s_chorus, v_strings, 601)

    if render:
        engines["stem_synth"].close()  # type: ignore[attr-defined]

    print("[henri-doom] Rendering Henri deep baritone vocals...", flush=True)
    vox_r = {pid: r_vox(pid, 700 + i) for i, pid in enumerate(vox_pids)}
    if render:
        engines["finnish_svs"].close()  # type: ignore[attr-defined]

    # ── Gothic Baritone Studio Mixer (`deep_baritone_vocal` + carved accompaniment + cathedral hall) ──
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, label=lbl).id

    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Cathedral Hall",
            "channel_key": "hall",
            "gain_node_id": _dec(-2.5, "dB", "Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Hall Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 180},
                    {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 2.4},
                ],
                "studio_room_send",
                "Cathedral Hall FX",
            ),
        },
        node_id="ch_hall",
        name="Cathedral Hall",
    ).id

    def mk_ch(cid: str, key: str, name: str, gain_db: float, pan: float, hall_send: float, fx_mods: list[dict[str, Any]], preset: str = "custom") -> str:
        return g.create_node(
            "mix_channel",
            {
                "name": name,
                "channel_key": key,
                "gain_node_id": _dec(gain_db, "dB", f"{name} Gain"),
                "pan_node_id": _dec(pan, "pan", f"{name} Pan"),
                "fx_chain_node_id": _fx(fx_mods, preset, f"{name} FX"),
                "sends": [{"send_id": f"s_{key}", "target_channel_id": ch_hall, "pre_fader": False, "level_node_id": _dec(hall_send, "send", f"{name} Hall")}],
            },
            node_id=cid,
            name=name,
        ).id

    ch_vocal = mk_ch(
        "ch_vocal", "lead_vocal", "Henri Baritone", 5.5, 0.0, 0.14,
        [dict(m) for m in FX_ROLE_PRESETS["deep_baritone_vocal"]],
        preset="deep_baritone_vocal",
    )
    ch_guitar = mk_ch("ch_guitar", "guitar", "Henri Doom Guitar", -2.2, 0.22, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 110},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -1.2, "high_db": 0.5},
        {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 3.0, "attack_ms": 12.0, "release_ms": 140.0, "sidechain_node_id": ch_vocal},
    ])
    ch_piano = mk_ch("ch_piano", "piano", "Dark Piano", -2.5, -0.28, 0.22, [
        {"type": "hpf", "enabled": True, "freq_hz": 80},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -1.0, "high_db": 0.8},
    ])
    ch_organ = mk_ch("ch_organ", "organ", "Cathedral Organ", -4.0, -0.18, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -1.5, "high_db": 0.5},
    ])
    ch_cello = mk_ch("ch_cello", "cello", "Solo Cello", -1.0, -0.22, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 75},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": 0.5, "high_db": 1.5},
    ])
    ch_strings = mk_ch("ch_strings", "strings", "Gothic Strings", -3.2, 0.0, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 130},
        {"type": "eq3", "enabled": True, "low_db": -3.0, "mid_db": -1.0, "high_db": 1.2},
        {"type": "chorus", "enabled": True, "rate_hz": 0.4, "depth_ms": 5.0, "wet": 0.22},
    ])
    ch_bass = mk_ch("ch_bass", "bass", "Doom Bass", -1.5, 0.0, 0.05, [dict(m) for m in FX_ROLE_PRESETS["bass"]], preset="bass")

    g.create_node(
        "mix_board",
        {
            "name": "Varjojen Katedraali Master",
            "channel_ids": [ch_vocal, ch_guitar, ch_piano, ch_organ, ch_cello, ch_strings, ch_bass, ch_hall],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-14.0, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx([{"type": "limiter", "enabled": True, "ceiling_db": -1.0}], "master", "Master Limiter"),
        },
        node_id="mix_master",
        name="Varjojen Katedraali Master",
    )

    g.create_node(
        "curve",
        {
            "name": "Doom Outro Fade",
            "points": [{"x": 0.0, "y": 0.0}, {"x": 0.5, "y": -2.5}, {"x": 0.85, "y": -11.0}, {"x": 1.0, "y": -30.0}],
        },
        node_id="curve_outro",
        name="Doom Outro Fade",
    )

    # ── Master Track Arrangement (46 bars = 184 beats = 92.0s @ 120 BPM!) ──
    # Exact Henri opening timeline:
    #   Beats 0..12   (3b):  Henri Doom Intro (Guitar + Doom Bass + Cello drone)
    #   Beats 12..40  (7b):  Henri Instrumental Verse (Guitar + Piano + Organ + Bass)
    #   Beats 40..68  (7b):  Verse 1 + Henri Baritone (Guitar + Piano + Organ + Bass + Henri Baritone!)
    #   Beats 68..100 (8b):  Gothic Chorus 1 (Henri Baritone + Doom Chorus Guitar + Cello + Strings + Bass)
    #   Beats 100..112(3b):  Doom Interlude (Henri Doom Intro Guitar + Cello + Bass)
    #   Beats 112..140(7b):  Verse 2 + Henri Baritone (Guitar + Piano + Organ + Bass + Henri Baritone!)
    #   Beats 140..172(8b):  Final Gothic Chorus (Full Climax!)
    #   Beats 172..184(3b):  Doom Outro (Henri Doom Intro Guitar + Cello fading into darkness)
    g.create_node(
        "track",
        {
            "name": "Varjojen Katedraali (Henri Doom)",
            "lanes": [
                {"lane_id": "lane_vocal", "name": "Henri Baritone"},
                {"lane_id": "lane_guitar", "name": "Henri Doom Guitar"},
                {"lane_id": "lane_cello", "name": "Solo Cello"},
                {"lane_id": "lane_strings", "name": "Gothic Strings"},
                {"lane_id": "lane_piano", "name": "Dark Piano"},
                {"lane_id": "lane_organ", "name": "Cathedral Organ"},
                {"lane_id": "lane_bass", "name": "Doom Bass"},
                {"lane_id": "lane_auto", "name": "Master Automation"},
            ],
            "clips": [
                # 1. Doom Intro (beats 0..12)
                {"clip_id": "in_g", "source_node_id": r_g_in, "start_beat": 0.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "in_b", "source_node_id": r_b_in, "start_beat": 0.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "in_c", "source_node_id": r_c_in, "start_beat": 0.0, "lane_id": "lane_cello", "channel": "cello", "fade_in_sec": 0.3},
                # 2. Instrumental Verse (beats 12..40 — exactly where Henri placed his Verse!)
                {"clip_id": "iv_g", "source_node_id": r_g_v, "start_beat": 12.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "iv_b", "source_node_id": r_b_v, "start_beat": 12.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "iv_p", "source_node_id": r_p_v, "start_beat": 12.0, "lane_id": "lane_piano", "channel": "piano", "fade_in_sec": 0.25},
                {"clip_id": "iv_o", "source_node_id": r_o_v, "start_beat": 12.0, "lane_id": "lane_organ", "channel": "organ", "fade_in_sec": 0.4},
                # 3. Verse 1 + Henri Baritone (beats 40..68 — exactly where Henri placed his Vocal!)
                {"clip_id": "v1_g", "source_node_id": r_g_v, "start_beat": 40.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v1_b", "source_node_id": r_b_v, "start_beat": 40.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v1_p", "source_node_id": r_p_v, "start_beat": 40.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "v1_o", "source_node_id": r_o_v, "start_beat": 40.0, "lane_id": "lane_organ", "channel": "organ"},
                {"clip_id": "v1_va", "source_node_id": vox_r["ph_v1a"], "start_beat": 40.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "v1_vb", "source_node_id": vox_r["ph_v1b"], "start_beat": 52.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # 4. Gothic Chorus 1 (beats 68..100)
                {"clip_id": "c1_g", "source_node_id": r_g_ch, "start_beat": 68.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "c1_b", "source_node_id": r_b_ch, "start_beat": 68.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "c1_c", "source_node_id": r_c_ch, "start_beat": 68.0, "lane_id": "lane_cello", "channel": "cello", "fade_in_sec": 0.25},
                {"clip_id": "c1_s", "source_node_id": r_s_ch, "start_beat": 68.0, "lane_id": "lane_strings", "channel": "strings", "fade_in_sec": 0.5},
                {"clip_id": "c1_va", "source_node_id": vox_r["ph_cha"], "start_beat": 68.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "c1_vb", "source_node_id": vox_r["ph_chb"], "start_beat": 84.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # 5. Doom Interlude (beats 100..112)
                {"clip_id": "mid_g", "source_node_id": r_g_in, "start_beat": 100.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "mid_b", "source_node_id": r_b_in, "start_beat": 100.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "mid_c", "source_node_id": r_c_in, "start_beat": 100.0, "lane_id": "lane_cello", "channel": "cello"},
                # 6. Verse 2 + Henri Baritone (beats 112..140)
                {"clip_id": "v2_g", "source_node_id": r_g_v, "start_beat": 112.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v2_b", "source_node_id": r_b_v, "start_beat": 112.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v2_p", "source_node_id": r_p_v, "start_beat": 112.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "v2_o", "source_node_id": r_o_v, "start_beat": 112.0, "lane_id": "lane_organ", "channel": "organ"},
                {"clip_id": "v2_va", "source_node_id": vox_r["ph_v2a"], "start_beat": 112.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "v2_vb", "source_node_id": vox_r["ph_v2b"], "start_beat": 124.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # 7. Final Gothic Chorus (beats 140..172)
                {"clip_id": "c2_g", "source_node_id": r_g_ch, "start_beat": 140.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "c2_b", "source_node_id": r_b_ch, "start_beat": 140.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "c2_c", "source_node_id": r_c_ch, "start_beat": 140.0, "lane_id": "lane_cello", "channel": "cello"},
                {"clip_id": "c2_s", "source_node_id": r_s_ch, "start_beat": 140.0, "lane_id": "lane_strings", "channel": "strings"},
                {"clip_id": "c2_va", "source_node_id": vox_r["ph_cha"], "start_beat": 140.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "c2_vb", "source_node_id": vox_r["ph_chb"], "start_beat": 156.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # 8. Doom Outro (beats 172..184)
                {"clip_id": "out_g", "source_node_id": r_g_in, "start_beat": 172.0, "lane_id": "lane_guitar", "channel": "guitar", "fade_out_sec": 2.2},
                {"clip_id": "out_c", "source_node_id": r_c_in, "start_beat": 172.0, "lane_id": "lane_cello", "channel": "cello", "fade_out_sec": 2.5},
            ],
            "automations": [
                {"auto_id": "auto_out", "curve_node_id": "curve_outro", "channel": "master", "param": "gain_db", "start_beat": 172.0, "duration_beats": 12.0, "lane_id": "lane_auto"},
            ],
        },
        node_id="track_song",
        name="Varjojen Katedraali (Henri Doom)",
        metadata={"active": True},
    )

    master_wav: str | None = None
    if bounce:
        print("[henri-doom] Bouncing Varjojen Katedraali Master...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "varjojen_katedraali.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)

    g._undo_stack.clear()
    g._redo_stack.clear()
    g.save_json(out_dir / "studio.json")
    return {
        "project_dir": str(out_dir),
        "duration_sec": round(184.0 * 60.0 / float(BPM), 2),
        "node_count": len(g.nodes()),
        "master_wav": master_wav,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Build 'Varjojen Katedraali' directly from Henri's /tmp/oma-biisi sketch.")
    ap.add_argument("project_dir", type=Path)
    ap.add_argument("--singer", type=Path, default=DEFAULT_SINGER)
    ap.add_argument("--guide-only", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()

    res = build_henri_doom(args.project_dir, singer_ref=args.singer, render=not args.guide_only, bounce=args.bounce)
    print(f"\nGenerated 'Varjojen Katedraali' ({res['duration_sec']}s, {res['node_count']} DAG nodes):")
    print(f"  Project: {res['project_dir']}")
    if res["master_wav"]:
        print(f"  Master:  {res['master_wav']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
