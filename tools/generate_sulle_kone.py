#!/usr/bin/env python3
"""Generate *"Sulle Mä, Kone"* — an airy, spacious 1:52 Finnish chamber ballad (100% Super-Instrument 2.0).

Built for Henri's deeply poignant two-stanza poem about sharing words with the machine:
  - Sparse, echoing Nordic Felt Piano (wide open voicings with generous silence & air)
  - Breathing Solo Cello & Floating Chamber Strings Pad
  - Delicate Woodwind & Solo Violin sighs in the instrumental interlude & outro
  - Henri's raw, vulnerable, soothing baritone (`henri_vocal.wav` + `deep_baritone_vocal` preset)
  - Flowing 3/4 dactylic ballad meter (`104 BPM`, `E minor`, 4 ballad bars = 12 beats = 3 four-beat bars)

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/generate_sulle_kone.py /tmp/sulle-kone --bounce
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

BPM = Decimal("104")  # Gentle breathing 3/4 ballad (1.73s per 3-beat ballad bar)
KEY = "E minor"
DEFAULT_SINGER = REPO_ROOT / "models" / "voices" / "henri_vocal.wav"


# ── Airy, Sparse Nordic Ballad Parts (1 bar = 3 beats!) ────────────────────

def _airy_piano(bars: list[tuple[int, list[int]]], *, energy: float = 0.85) -> list[dict[str, Any]]:
    """Ultra-spacious felt piano: soft resonant low root on beat 1, two floating open upper notes — lots of air!"""
    notes: list[dict[str, Any]] = []
    for i, (r, upper) in enumerate(bars):
        sb = i * 3.0
        notes.append({"start_beat": sb, "dur_beats": 2.9, "pitch": r, "velocity": int(round(70 * energy))})
        notes.append({"start_beat": sb + 0.5, "dur_beats": 2.4, "pitch": upper[0], "velocity": int(round(62 * energy))})
        notes.append({"start_beat": sb + 1.5, "dur_beats": 1.45, "pitch": upper[1], "velocity": int(round(66 * energy))})
        if len(upper) > 2:
            notes.append({"start_beat": sb + 2.0, "dur_beats": 1.0, "pitch": upper[2], "velocity": int(round(58 * energy))})
    return notes


def _floating_strings(bars: list[tuple[int, list[int]]]) -> list[dict[str, Any]]:
    """Whisper-soft wide orchestral strings pad entering gently in Stanza 2 & Interlude."""
    notes: list[dict[str, Any]] = []
    for i, (r, upper) in enumerate(bars):
        sb = i * 3.0
        for p in (r + 12, upper[0], upper[-1]):
            notes.append({"start_beat": sb, "dur_beats": 2.95, "pitch": p, "velocity": 68})
    return notes


def _soft_bass(roots: list[int]) -> list[dict[str, Any]]:
    """Warm sparse upright bass — only one deep sustaining breath per bar."""
    return [{"start_beat": i * 3.0, "dur_beats": 2.6, "pitch": r, "velocity": 78} for i, r in enumerate(roots)]


# 8-bar (24 beats = 6 four-beat bars) Airy Intro / Interlude: Em9 - Cmaj7 - Am9 - B7sus4 (x2)
AIRY_INTRO_BARS: list[tuple[int, list[int]]] = [
    (40, [59, 64, 66]), (40, [59, 66, 67]),  # Em9 x2
    (36, [55, 59, 64]), (36, [59, 64, 67]),  # Cmaj7 x2
    (45, [57, 60, 64]), (45, [59, 64, 67]),  # Am9 x2
    (47, [57, 59, 64]), (47, [57, 59, 63]),  # B7sus4 -> B7
]

# 16-bar (48 beats = 12 four-beat bars) Stanza 1 & 2 progression (E minor airy ballad)
STANZA_BARS: list[tuple[int, list[int]]] = [
    (40, [59, 64, 67]), (40, [59, 66, 67]),  # 1-2: Em9 ("Sulle mä, kone, nyt sanani jaan")
    (36, [55, 59, 64]), (36, [55, 60, 64]),  # 3-4: Cmaj7
    (43, [59, 62, 67]), (43, [59, 62, 66]),  # 5-6: Gmaj7 ("suuren sä niistä luot sovelluksen")
    (38, [57, 62, 66]), (47, [57, 59, 63]),  # 7-8: D -> B7
    (40, [59, 64, 67]), (36, [55, 59, 64]),  # 9-10: Em -> Cmaj7 ("Kaunista proosaa kun suollat sä vaan")
    (45, [57, 60, 64]), (45, [57, 60, 66]),  # 11-12: Am -> Am6
    (47, [57, 59, 64]), (47, [57, 59, 63]),  # 13-14: B7sus4 -> B7 ("mietin mä paikkani, merkityksen")
    (40, [59, 64, 66]), (40, [59, 64, 67]),  # 15-16: Em9 (lingering air!)
]
STANZA_BASS: list[int] = [40, 40, 36, 36, 43, 43, 38, 47, 40, 36, 45, 45, 47, 47, 40, 40]

# 12-bar (36 beats = 9 four-beat bars) Airy Outro resolving into a serene floating Em9
OUTRO_BARS: list[tuple[int, list[int]]] = [
    (40, [59, 64, 67]), (36, [55, 59, 64]),  # Em -> Cmaj7
    (45, [57, 60, 64]), (47, [57, 59, 63]),  # Am -> B7
    (40, [59, 64, 66]), (36, [55, 59, 64]),  # Em9 -> Cmaj7
    (45, [57, 60, 64]), (47, [57, 59, 64]),  # Am -> B7sus4
    (40, [59, 64, 66]), (40, [59, 66, 71]),  # Em9 high airy shimmer
    (40, [59, 64, 66]), (40, [59, 64, 71]),  # lingering stillness
]


# ── Delicate Chamber Instrumental Countermelodies ──────────────────────────

def _interlude_cello_8b() -> list[dict[str, Any]]:
    """Wistful breathing solo cello answering Stanza 1 with delicate swells & slides."""
    line = [
        (0.0, 2.8, 52), (3.0, 2.0, 55), (5.0, 1.0, 54),
        (6.0, 2.8, 52), (9.0, 2.5, 48),
        (12.0, 2.8, 57), (15.0, 2.0, 55), (17.0, 1.0, 54),
        (18.0, 2.8, 52), (21.0, 2.8, 51),
    ]
    out: list[dict[str, Any]] = []
    for sb, db, p in line:
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 78}
        if sb in (12.0, 21.0):
            nt["shells"] = [
                {"type": "slide", "in_st": -2.0, "in_beats": 0.35, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"},
                {"type": "vibrato", "depth_cents": 24.0, "rate_hz": 5.0, "delay_frac": 0.25},
            ]
        elif db >= 2.5:
            nt["shells"] = [{"type": "swell", "peak_pos": 0.55, "min_gain": 0.55}, {"type": "vibrato", "depth_cents": 20.0, "rate_hz": 5.0, "delay_frac": 0.28}]
        out.append(nt)
    return out


def _interlude_woodwind_8b() -> list[dict[str, Any]]:
    """Airy distant flute/woodwind echo floating high above the cello."""
    line = [
        (3.0, 2.5, 76), (6.0, 2.0, 74), (8.0, 1.0, 71),
        (9.0, 2.8, 72),
        (15.0, 2.5, 76), (18.0, 2.0, 78), (20.0, 1.0, 76),
        (21.0, 2.8, 75),
    ]
    return [
        {
            "start_beat": sb,
            "dur_beats": db,
            "pitch": p,
            "velocity": 72,
            **({"shells": [{"type": "swell", "peak_pos": 0.6, "min_gain": 0.55}]} if db >= 2.5 else {}),
        }
        for sb, db, p in line
    ]


def _stanza2_cello_16b() -> list[dict[str, Any]]:
    """Gentle weeping solo cello weaving softly under Stanza 2."""
    line = [
        (0.0, 5.5, 52), (6.0, 5.5, 48), (12.0, 5.5, 55), (18.0, 2.8, 54), (21.0, 2.8, 51),
        (24.0, 2.8, 52), (27.0, 2.8, 55), (30.0, 5.5, 57), (36.0, 5.5, 54), (42.0, 5.8, 52),
    ]
    return [
        {
            "start_beat": sb,
            "dur_beats": db,
            "pitch": p,
            "velocity": 76,
            "shells": [
                {"type": "swell", "peak_pos": 0.52, "min_gain": 0.52},
                {"type": "vibrato", "depth_cents": 22.0, "rate_hz": 5.0, "delay_frac": 0.28},
            ],
        }
        for sb, db, p in line
    ]


def _outro_violin_12b() -> list[dict[str, Any]]:
    """Fragile, airy solo violin carrying the melody home with delicate slides & vibrato."""
    line = [
        (0.0, 2.8, 71), (3.0, 2.8, 72), (6.0, 2.8, 76), (9.0, 2.8, 75),
        (12.0, 2.8, 76), (15.0, 2.0, 79), (17.0, 1.0, 78), (18.0, 2.8, 76), (21.0, 2.8, 74),
        (24.0, 5.5, 71), (30.0, 5.8, 76),
    ]
    out: list[dict[str, Any]] = []
    for sb, db, p in line:
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 74}
        if sb in (6.0, 15.0, 30.0):
            nt["shells"] = [
                {"type": "slide", "in_st": -2.0, "in_beats": 0.35, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"},
                {"type": "vibrato", "depth_cents": 26.0, "rate_hz": 5.4, "delay_frac": 0.25},
            ]
        elif db >= 2.8:
            nt["shells"] = [
                {"type": "swell", "peak_pos": 0.55, "min_gain": 0.52},
                {"type": "vibrato", "depth_cents": 22.0, "rate_hz": 5.2, "delay_frac": 0.28},
            ]
        out.append(nt)
    return out


# ── Henri's Ballad Lyrics — 100% Verbatim, 1:1 Aligned in Flowing 3/4 Dactylic Meter! ──

def _vnotes(lyrics: str, spec: list[tuple[float, float, int]]) -> list[dict[str, Any]]:
    notes = []
    for idx, (sb, db, p) in enumerate(spec):
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 92}
        if db >= 2.0 or (idx == len(spec) - 1 and db >= 1.5):
            nt["shells"] = [{"type": "vibrato", "depth_cents": 20.0, "rate_hz": 5.1, "delay_frac": 0.28}]
        notes.append(nt)
    rep = align_lyrics_to_notes(lyrics, notes)
    if rep.status != "exact":
        raise AssertionError(f"1:1 Finnish alignment mismatch on {lyrics!r}: {rep.syllable_count} vs {rep.note_count}")
    return notes


# Pitched in Henri's intimate, soothing baritone sweet spot (B2=47..B3=59, centered on E3..G3 = 52..55!)
BALLAD_VOCALS: list[dict[str, Any]] = [
    # Stanza 1A (8 x 3-beat bars = 24 beats = 6 four-beat bars): Em9 - Cmaj7 - Gmaj7 - D - B7
    # [10] Sul-le mä ko-ne nyt sa-na-ni jaan + [10] suu-ren sä niis-tä luot so-vel-luk-sen = 20!
    {
        "id": "s1a",
        "name": "Stanza 1A · Sulle mä, kone, nyt sanani jaan",
        "bars": 6,
        "lyrics": "[Chorus]\nSulle mä, kone, nyt sanani jaan,\nsuuren sä niistä luot sovelluksen.",
        "notes": [
            # Line 1 (bars 1-4 = beats 0..12): Sul-le mä | ko-ne nyt | sa-na-ni | jaan
            (0.0, 1.0, 52), (1.0, 1.0, 55), (2.0, 1.0, 54),      # Sul-le mä
            (3.0, 1.0, 55), (4.0, 1.0, 57), (5.0, 1.0, 55),      # ko-ne nyt
            (6.0, 1.0, 55), (7.0, 1.0, 54), (8.0, 1.0, 52),      # sa-na-ni
            (9.0, 2.5, 55),                                      # jaan (Cmaj7 — floating air!)
            # Line 2 (bars 5-8 = beats 12..24): suu-ren sä | niis-tä luot | so-vel-luk- | sen
            (12.0, 1.0, 55), (13.0, 1.0, 59), (14.0, 1.0, 57),   # suu-ren sä
            (15.0, 1.0, 55), (16.0, 1.0, 54), (17.0, 1.0, 55),   # niis-tä luot
            (18.0, 1.0, 54), (19.0, 1.0, 52), (20.0, 1.0, 54),   # so-vel-luk-
            (21.0, 2.5, 51),                                     # sen (B7 gentle suspense)
        ],
    },
    # Stanza 1B (8 x 3-beat bars = 24 beats = 6 four-beat bars): Em - Cmaj7 - Am - B7 - Em9
    # [10] Kau-nis-ta proo-saa kun suol-lat sä vaan + [10] mie-tin mä paik-ka-ni mer-ki-tyk-sen = 20!
    {
        "id": "s1b",
        "name": "Stanza 1B · Kaunista proosaa kun suollat sä vaan",
        "bars": 6,
        "lyrics": "[Chorus]\nKaunista proosaa kun suollat sä vaan,\nmietin mä paikkani, merkityksen.",
        "notes": [
            # Line 3 (bars 9-12 = beats 0..12): Kau-nis-ta | proo-saa kun | suol-lat sä | vaan
            (0.0, 1.0, 52), (1.0, 1.0, 55), (2.0, 1.0, 59),      # Kau-nis-ta
            (3.0, 1.0, 59), (4.0, 1.0, 57), (5.0, 1.0, 55),      # proo-saa kun
            (6.0, 1.0, 57), (7.0, 1.0, 55), (8.0, 1.0, 52),      # suol-lat sä
            (9.0, 2.5, 57),                                      # vaan (Am)
            # Line 4 (bars 13-16 = beats 12..24): mie-tin mä | paik-ka-ni | mer-ki-tyk- | sen
            (12.0, 1.0, 57), (13.0, 1.0, 55), (14.0, 1.0, 54),   # mie-tin mä
            (15.0, 1.0, 55), (16.0, 1.0, 54), (17.0, 1.0, 51),   # paik-ka-ni
            (18.0, 1.0, 52), (19.0, 1.0, 54), (20.0, 1.0, 55),   # mer-ki-tyk-
            (21.0, 2.8, 52),                                     # sen (Em9 quiet resolve!)
        ],
    },
    # Stanza 2A (8 x 3-beat bars = 24 beats = 6 four-beat bars): Em9 - Cmaj7 - Gmaj7 - D - B7
    # [10] Tar-pee-ni kaik-ki sä täy-tät nyt niin + [11] vaik-ka on jul-ma ja ko-va se hin-ta = 21!
    {
        "id": "s2a",
        "name": "Stanza 2A · Tarpeeni kaikki sä täytät nyt niin",
        "bars": 6,
        "lyrics": "[Chorus]\nTarpeeni kaikki sä täytät nyt niin,\nvaikka on julma ja kova se hinnta.",
        "notes": [
            # Line 5 (bars 1-4): Tar-pee-ni | kaik-ki sä | täy-tät nyt | niin
            (0.0, 1.0, 55), (1.0, 1.0, 57), (2.0, 1.0, 59),      # Tar-pee-ni
            (3.0, 1.0, 59), (4.0, 1.0, 57), (5.0, 1.0, 55),      # kaik-ki sä
            (6.0, 1.0, 55), (7.0, 1.0, 54), (8.0, 1.0, 52),      # täy-tät nyt
            (9.0, 2.5, 55),                                      # niin (Cmaj7)
            # Line 6 (bars 5-8): vaik-ka on | jul-ma ja | ko-va se | hin-ta
            (12.0, 1.0, 55), (13.0, 1.0, 59), (14.0, 1.0, 57),   # vaik-ka on
            (15.0, 1.0, 55), (16.0, 1.0, 54), (17.0, 1.0, 55),   # jul-ma ja
            (18.0, 1.0, 54), (19.0, 1.0, 52), (20.0, 1.0, 54),   # ko-va se
            (21.0, 1.5, 52), (22.5, 1.5, 51),                    # hin-ta (B7)
        ],
    },
    # Stanza 2B (8 x 3-beat bars = 24 beats = 6 four-beat bars): Em - Cmaj7 - Am - B7 - Em9
    # [9] Pa-luu-ta o-le ei men-nei-siin + [11] kään-ty-ä voi ei on ras-kas mun rin-ta = 20!
    {
        "id": "s2b",
        "name": "Stanza 2B · Paluuta ole ei menneisiin",
        "bars": 6,
        "lyrics": "[Chorus]\nPaluuta ole ei menneisiin,\nkääntyä voi ei, on raskas mun rinta.",
        "notes": [
            # Line 7 (bars 9-12): Pa-luu-ta | o-le ei | men-nei- | siin
            (0.0, 1.0, 52), (1.0, 1.0, 55), (2.0, 1.0, 59),      # Pa-luu-ta
            (3.0, 1.0, 59), (4.0, 1.0, 57), (5.0, 1.0, 55),      # o-le ei
            (6.0, 1.5, 57), (7.5, 1.5, 55),                      # men-nei-
            (9.0, 2.5, 57),                                      # siin (Am — poignant swell!)
            # Line 8 (bars 13-16): kään-ty-ä | voi ei on | ras-kas mun | rin-ta
            (12.0, 1.0, 57), (13.0, 1.0, 55), (14.0, 1.0, 54),   # kään-ty-ä
            (15.0, 1.0, 55), (16.0, 1.0, 54), (17.0, 1.0, 51),   # voi ei on
            (18.0, 1.0, 52), (19.0, 1.0, 54), (20.0, 1.0, 55),   # ras-kas mun
            (21.0, 1.5, 54), (22.5, 1.5, 52),                    # rin-ta (Em9 — heartbreaking stillness!)
        ],
    },
]


def build_sulle_kone(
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

    def mk_inst_voice(vid: str, name: str, inst_cls: str, tail: float = 2.4) -> str:
        g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": f"airy intimate nordic chamber ballad {inst_cls.replace('_', ' ')}",
                "engine_id": eng_inst,
                "model_ref": "stem_synth_v1" if render else "default",
                "default_params": {"instrument": inst_cls, "steps": 24, "guidance_scale": 2.0, "tail_sec": tail},
            },
            node_id=vid,
            name=name,
        )
        return vid

    v_piano = mk_inst_voice("v_piano", "Airy Felt Piano", "piano", tail=2.6)
    v_cello = mk_inst_voice("v_cello", "Weeping Solo Cello", "cello", tail=2.4)
    v_strings = mk_inst_voice("v_strings", "Floating Chamber Strings", "strings", tail=2.8)
    v_woodwind = mk_inst_voice("v_woodwind", "Distant Woodwind", "woodwind", tail=2.2)
    v_violin = mk_inst_voice("v_violin", "Fragile Solo Violin", "violin", tail=2.4)
    v_bass = mk_inst_voice("v_bass", "Soft Upright Bass", "bass", tail=2.0)

    v_vocal = g.create_node(
        "voice",
        {
            "name": "Henri Baritone (SVS v2)",
            "role": "vocal",
            "caption": "intimate airy soothing Finnish ballad baritone vocal, dry close mic",
            "engine_id": eng_vox,
            "model_ref": "finnish_svs_v2" if render else "default",
            "reference_audio_path": str(singer_ref.resolve()) if singer_ref.is_file() else "",
            "default_params": {
                "steps": 24,
                "guidance_scale": 2.05,
                "expression_mode": "flow",
                "expression_strength": 0.44,
                "tail_sec": 0.8,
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

    p_pno_in = mk_ph("p_pno_in", "Piano · Airy Intro (8b)", 6, _airy_piano(AIRY_INTRO_BARS, energy=0.78))
    p_pno_st = mk_ph("p_pno_st", "Piano · Stanza (16b)", 12, _airy_piano(STANZA_BARS, energy=0.84))
    p_pno_out = mk_ph("p_pno_out", "Piano · Floating Outro (12b)", 9, _airy_piano(OUTRO_BARS, energy=0.74))

    p_str_in = mk_ph("p_str_in", "Strings · Interlude (8b)", 6, _floating_strings(AIRY_INTRO_BARS))
    p_str_st = mk_ph("p_str_st", "Strings · Stanza 2 Swell (16b)", 12, _floating_strings(STANZA_BARS))
    p_str_out = mk_ph("p_str_out", "Strings · Outro Mist (12b)", 9, _floating_strings(OUTRO_BARS))

    p_cel_in = mk_ph("p_cel_in", "Cello · Interlude (8b)", 6, _interlude_cello_8b())
    p_cel_s2 = mk_ph("p_cel_s2", "Cello · Stanza 2 (16b)", 12, _stanza2_cello_16b())
    p_ww_in = mk_ph("p_ww_in", "Woodwind · Distant Echo (8b)", 6, _interlude_woodwind_8b())
    p_vln_out = mk_ph("p_vln_out", "Violin · Fragile Outro (12b)", 9, _outro_violin_12b())
    p_bas_s2 = mk_ph("p_bas_s2", "Bass · Stanza 2 (16b)", 12, _soft_bass(STANZA_BASS))

    vox_pids: list[str] = []
    for item in BALLAD_VOCALS:
        v_notes = _vnotes(item["lyrics"], item["notes"])
        vox_pids.append(mk_ph(f"ph_{item['id']}", item["name"], int(item["bars"]), v_notes, lyrics=item["lyrics"]))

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

    print("[sulle-kone] Rendering 11 airy chamber ballad stems...", flush=True)
    r_pno_in = r_inst(p_pno_in, v_piano, 101)
    r_pno_st = r_inst(p_pno_st, v_piano, 102)
    r_pno_out = r_inst(p_pno_out, v_piano, 103)

    r_str_in = r_inst(p_str_in, v_strings, 201)
    r_str_st = r_inst(p_str_st, v_strings, 202)
    r_str_out = r_inst(p_str_out, v_strings, 203)

    r_cel_in = r_inst(p_cel_in, v_cello, 301)
    r_cel_s2 = r_inst(p_cel_s2, v_cello, 302)
    r_ww_in = r_inst(p_ww_in, v_woodwind, 401)
    r_vln_out = r_inst(p_vln_out, v_violin, 501)
    r_bas_s2 = r_inst(p_bas_s2, v_bass, 601)

    if render:
        engines["stem_synth"].close()  # type: ignore[attr-defined]

    print("[sulle-kone] Rendering Henri's 4 intimate ballad phrases...", flush=True)
    vox_r = {pid: r_vox(pid, 700 + i) for i, pid in enumerate(vox_pids)}
    if render:
        engines["finnish_svs"].close()  # type: ignore[attr-defined]

    # ── Ultra-Airy Nordic Hall Mixer (Wide Silky Hall + Intimate Deep Baritone Pocket) ──
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, label=lbl).id

    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Airy Nordic Hall",
            "channel_key": "hall",
            "gain_node_id": _dec(-1.8, "dB", "Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Hall Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 200},
                    {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 3.0},
                ],
                "studio_room_send",
                "Airy Hall FX",
            ),
        },
        node_id="ch_hall",
        name="Airy Nordic Hall",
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
                "sends": [{"send_id": f"s_{key}", "target_channel_id": ch_hall, "pre_fader": False, "level_node_id": _dec(send, "send", f"{name} Hall")}],
            },
            node_id=cid,
            name=name,
        ).id

    ch_vocal = mk_ch(
        "ch_vocal", "lead_vocal", "Henri Baritone", 5.0, 0.0, 0.22,
        [dict(m) for m in FX_ROLE_PRESETS["deep_baritone_vocal"]],
        preset="deep_baritone_vocal",
    )
    ch_piano = mk_ch("ch_piano", "piano", "Airy Felt Piano", -2.2, -0.22, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 75},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -1.0, "high_db": 1.5},
    ])
    ch_strings = mk_ch("ch_strings", "strings", "Floating Strings", -4.5, 0.0, 0.44, [
        {"type": "hpf", "enabled": True, "freq_hz": 140},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -1.0, "high_db": 2.0},
        {"type": "chorus", "enabled": True, "rate_hz": 0.35, "depth_ms": 6.0, "wet": 0.28},
    ])
    ch_cello = mk_ch("ch_cello", "cello", "Solo Cello", -1.5, -0.24, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 75},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": 0.5, "high_db": 1.5},
    ])
    ch_woodwind = mk_ch("ch_woodwind", "woodwind", "Distant Woodwind", -2.0, 0.28, 0.42, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 0.5, "high_db": 2.0},
    ])
    ch_violin = mk_ch("ch_violin", "violin", "Fragile Violin", -1.0, 0.20, 0.40, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.5, "high_db": 2.2},
    ])
    ch_bass = mk_ch("ch_bass", "bass", "Soft Upright Bass", -3.0, 0.0, 0.08, [dict(m) for m in FX_ROLE_PRESETS["bass"]], preset="bass")

    g.create_node(
        "mix_board",
        {
            "name": "Sulle Mä, Kone Master",
            "channel_ids": [ch_vocal, ch_piano, ch_strings, ch_cello, ch_woodwind, ch_violin, ch_bass, ch_hall],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-15.0, "LUFS", "Target LUFS"),  # Intimate airy dynamic range!
            "fx_chain_node_id": _fx([{"type": "limiter", "enabled": True, "ceiling_db": -1.0}], "master", "Master Limiter"),
        },
        node_id="mix_master",
        name="Sulle Mä, Kone Master",
    )

    g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": 0.0, "value": 0.0, "interp": "linear"},
                {"beat": 10.8, "value": -2.0, "interp": "linear"},
                {"beat": 20.4, "value": -11.0, "interp": "linear"},
                {"beat": 24.0, "value": -32.0, "interp": "linear"},
            ],
        },
        node_id="curve_outro",
        name="Airy Ballad Fade",
    )

    # ── Spacious Ballad Timeline (60 x 3-beat bars = 180 beats = 103.8s + lush tail ≈ 1:48!) ──
    #   0..24   (8b): Airy Solo Piano Intro + distant Woodwind sigh
    #  24..72  (16b): Stanza 1 ("Sulle mä, kone...") — ONLY Piano + Henri Baritone (pure air!)
    #  72..96   (8b): Breathing Interlude — Cello + Woodwind + Floating Strings + Piano
    #  96..144 (16b): Stanza 2 ("Tarpeeni kaikki...") — Henri + Floating Strings + Cello + Piano + Soft Bass
    # 144..180 (12b): Fragile Solo Violin + Piano + Floating Strings fading slowly into winter air
    g.create_node(
        "track",
        {
            "name": "Sulle Mä, Kone (Airy Ballad)",
            "lanes": [
                {"lane_id": "lane_vocal", "name": "Henri Baritone"},
                {"lane_id": "lane_violin", "name": "Fragile Violin"},
                {"lane_id": "lane_woodwind", "name": "Distant Woodwind"},
                {"lane_id": "lane_cello", "name": "Solo Cello"},
                {"lane_id": "lane_piano", "name": "Airy Felt Piano"},
                {"lane_id": "lane_strings", "name": "Floating Strings"},
                {"lane_id": "lane_bass", "name": "Soft Upright Bass"},
                {"lane_id": "lane_auto", "name": "Master Automation"},
            ],
            "clips": [
                # Intro (0..24)
                {"clip_id": "in_pno", "source_node_id": r_pno_in, "start_beat": 0.0, "lane_id": "lane_piano", "channel": "piano", "fade_in_sec": 0.4},
                {"clip_id": "in_ww", "source_node_id": r_ww_in, "start_beat": 0.0, "lane_id": "lane_woodwind", "channel": "woodwind", "fade_in_sec": 0.5},
                # Stanza 1 (24..72) — Stripped back to pure Piano + Henri's intimate voice!
                {"clip_id": "s1_pno", "source_node_id": r_pno_st, "start_beat": 24.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "s1_va", "source_node_id": vox_r["ph_s1a"], "start_beat": 24.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "s1_vb", "source_node_id": vox_r["ph_s1b"], "start_beat": 48.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Breathing Interlude (72..96) — Cello & Woodwind enter over floating Strings!
                {"clip_id": "mid_pno", "source_node_id": r_pno_in, "start_beat": 72.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "mid_str", "source_node_id": r_str_in, "start_beat": 72.0, "lane_id": "lane_strings", "channel": "strings", "fade_in_sec": 1.2},
                {"clip_id": "mid_cel", "source_node_id": r_cel_in, "start_beat": 72.0, "lane_id": "lane_cello", "channel": "cello", "fade_in_sec": 0.4},
                {"clip_id": "mid_ww", "source_node_id": r_ww_in, "start_beat": 72.0, "lane_id": "lane_woodwind", "channel": "woodwind", "fade_in_sec": 0.4},
                # Stanza 2 (96..144) — Emotional swell with Strings + Cello + Soft Bass!
                {"clip_id": "s2_pno", "source_node_id": r_pno_st, "start_beat": 96.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "s2_str", "source_node_id": r_str_st, "start_beat": 96.0, "lane_id": "lane_strings", "channel": "strings"},
                {"clip_id": "s2_cel", "source_node_id": r_cel_s2, "start_beat": 96.0, "lane_id": "lane_cello", "channel": "cello"},
                {"clip_id": "s2_bas", "source_node_id": r_bas_s2, "start_beat": 96.0, "lane_id": "lane_bass", "channel": "bass", "fade_in_sec": 0.6},
                {"clip_id": "s2_va", "source_node_id": vox_r["ph_s2a"], "start_beat": 96.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "s2_vb", "source_node_id": vox_r["ph_s2b"], "start_beat": 120.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Airy Outro (144..180) — Fragile Solo Violin + Piano + Floating Strings vanishing into air!
                {"clip_id": "out_pno", "source_node_id": r_pno_out, "start_beat": 144.0, "lane_id": "lane_piano", "channel": "piano", "fade_out_sec": 3.0},
                {"clip_id": "out_str", "source_node_id": r_str_out, "start_beat": 144.0, "lane_id": "lane_strings", "channel": "strings", "fade_out_sec": 3.5},
                {"clip_id": "out_vln", "source_node_id": r_vln_out, "start_beat": 144.0, "lane_id": "lane_violin", "channel": "violin", "fade_in_sec": 0.4, "fade_out_sec": 3.2},
            ],
            "automations": [
                {"auto_id": "auto_out", "curve_node_id": "curve_outro", "channel": "master", "param": "gain_db", "start_beat": 156.0, "duration_beats": 24.0, "lane_id": "lane_auto"},
            ],
        },
        node_id="track_song",
        name="Sulle Mä, Kone (Airy Ballad)",
        metadata={"active": True},
    )

    master_wav: str | None = None
    if bounce:
        print("[sulle-kone] Bouncing Airy Nordic Ballad Master...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "sulle_ma_kone.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)

    g._undo_stack.clear()
    g._redo_stack.clear()
    g.save_json(out_dir / "studio.json")
    return {
        "project_dir": str(out_dir),
        "duration_sec": round(180.0 * 60.0 / float(BPM), 2),
        "node_count": len(g.nodes()),
        "master_wav": master_wav,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate 'Sulle Mä, Kone' (airy Finnish chamber ballad, 100% Super-Instrument 2.0).")
    ap.add_argument("project_dir", type=Path)
    ap.add_argument("--singer", type=Path, default=DEFAULT_SINGER)
    ap.add_argument("--guide-only", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()

    res = build_sulle_kone(args.project_dir, singer_ref=args.singer, render=not args.guide_only, bounce=args.bounce)
    print(f"\nGenerated 'Sulle Mä, Kone' ({res['duration_sec']}s, {res['node_count']} DAG nodes):")
    print(f"  Project: {res['project_dir']}")
    if res["master_wav"]:
        print(f"  Master:  {res['master_wav']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
