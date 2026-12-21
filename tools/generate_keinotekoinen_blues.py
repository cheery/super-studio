#!/usr/bin/env python3
"""Generate *"Keinotekoinen Blues"* — a gritty 2:00 Chicago / Electric C-minor blues Super Studio project.

Opens directly with `~/gestate/gpt-blues.mp3` (exact 4-bar C-minor blues hook at 120 BPM),
backed by a full Electric Blues Band (Electric Blues Guitar call-and-response licks, Chicago Blues
Piano, Walking Blues Bass, Hammond B3 Organ, and Swinging Blues Shuffle Drums) + emotional
Finnish vocals sung by `finnish_svs_v2` + `Flow-Matching Expression` (`fi_female_ballad.flac`).

Usage:
  # Instant offline guide preview:
  python3 tools/generate_keinotekoinen_blues.py /tmp/keinotekoinen-blues --render guide

  # Full local Arc XPU render (SVS v2 + Flow + Electric Blues Band + Master Bounce):
  /home/henri/daw/.venvs/inpainter/bin/python tools/generate_keinotekoinen_blues.py /tmp/keinotekoinen-blues-electric \
      --render svs --instruments acestep --bounce

  # 100% Super-Instrument 2.0 pitched band (SVS v2 + WRK-007-light Stem Synth v1):
  /home/henri/daw/.venvs/inpainter/bin/python tools/generate_keinotekoinen_blues.py /tmp/keinotekoinen-blues-20 \
      --render svs --instruments stem_synth --bounce
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import ProvenanceGraph
from engine.audio_io import ensure_stereo_f32, read_audio_file
from engine.finnish import align_lyrics_to_notes
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.protocol import AudioEngine, GuideSynthEngine
from engine.runner import StudioRunner
from engine.store import AudioBlobStore

# 120 BPM, 60 bars (240 beats) = exact 120.00 seconds (2:00)
# Matches ~/gestate/gpt-blues.mp3 (7.98s active = 4 bars at 120 BPM in C minor blues: C Eb F F# G Bb)
BPM = 120
KEY = "C minor"
TOTAL_BARS = 60
DEFAULT_HOOK_MP3 = Path.home() / "gestate" / "gpt-blues.mp3"
DEFAULT_SINGER_REF = REPO_ROOT / "models" / "voices" / "fi_female_ballad.flac"


def _blues_piano_12bar() -> list[dict[str, Any]]:
    """Driving Chicago barrelhouse blues piano shuffle across 12-bar C minor blues (48 beats)."""
    prog: list[tuple[float, int, list[int]]] = [
        (0.0, 48, [55, 58, 63]),   # Bar 1: Cm7
        (4.0, 48, [55, 58, 63]),   # Bar 2: Cm7
        (8.0, 48, [55, 58, 63]),   # Bar 3: Cm7
        (12.0, 48, [55, 58, 64]),  # Bar 4: C7 pull to Fm7
        (16.0, 41, [53, 56, 60, 63]),  # Bar 5: Fm7
        (20.0, 41, [53, 56, 60, 63]),  # Bar 6: Fm7
        (24.0, 48, [55, 58, 63]),  # Bar 7: Cm7
        (28.0, 48, [55, 58, 63]),  # Bar 8: Cm7
        (32.0, 43, [50, 53, 59]),  # Bar 9: G7
        (36.0, 41, [48, 51, 56]),  # Bar 10: Fm7
        (40.0, 48, [55, 58, 63]),  # Bar 11: Cm7
        (44.0, 43, [50, 53, 59]),  # Bar 12: G7 turnaround
    ]
    notes: list[dict[str, Any]] = []
    for sb, root, ch in prog:
        # Driving blues shuffle boogie left-hand + punchy right-hand stabs on beats 1, 2-and, 3, 4-and
        for off, dur, vel in ((0.0, 0.55, 92), (0.67, 0.30, 74), (1.0, 0.55, 84), (1.67, 0.30, 72), (2.0, 0.55, 90), (2.67, 0.30, 74), (3.0, 0.55, 84), (3.67, 0.30, 78)):
            notes.append({"start_beat": round(sb + off, 3), "dur_beats": dur, "pitch": root if off in (0.0, 2.0) else root + 7, "velocity": vel})
        for off, dur, vel in ((0.0, 0.75, 88), (1.67, 0.45, 82), (2.67, 0.65, 86)):
            for p in ch:
                notes.append({"start_beat": round(sb + off, 3), "dur_beats": dur, "pitch": p, "velocity": vel})
    return notes


def _blues_guitar_12bar() -> list[dict[str, Any]]:
    """Gritty electric blues guitar: swaggering C-minor riffing + stinging call-and-response licks (48 beats)."""
    notes: list[dict[str, Any]] = []
    # Bars 1-4 (Cm7): chunky blues riff + stinging fill in bars 2 & 4 answering the vocal!
    riff_cm = [
        (0.0, 0.60, 48, 96), (0.67, 0.30, 51, 88), (1.0, 0.55, 53, 92), (1.67, 0.30, 54, 96),
        (2.0, 0.75, 55, 100), (3.0, 0.45, 51, 86), (3.67, 0.30, 48, 84),
    ]
    lick_b2 = [
        (6.0, 0.35, 63, 98), (6.35, 0.35, 65, 102), (6.70, 0.55, 66, 106), (7.25, 0.70, 67, 108),
    ]
    lick_b4 = [
        (14.0, 0.40, 72, 106), (14.40, 0.35, 70, 100), (14.75, 0.45, 67, 98), (15.20, 0.35, 66, 102), (15.55, 0.45, 63, 94),
    ]
    for bar_off in (0.0, 4.0, 8.0, 12.0):
        for o, d, p, v in riff_cm:
            notes.append({"start_beat": round(bar_off + o, 3), "dur_beats": d, "pitch": p, "velocity": v})
    for o, d, p, v in lick_b2 + lick_b4:
        nt: dict[str, Any] = {"start_beat": o, "dur_beats": d, "pitch": p, "velocity": v}
        if o in (6.70, 7.25, 14.0):
            nt["shells"] = [
                {"type": "slide", "in_st": -2.0, "in_beats": 0.22, "out_st": 0.0, "out_beats": 0.15, "curve": "smooth"},
                {"type": "vibrato", "depth_cents": 32.0, "rate_hz": 5.8, "delay_frac": 0.2},
            ]
        notes.append(nt)

    # Bars 5-6 (Fm7) + Bars 7-8 (Cm7)
    riff_fm = [
        (0.0, 0.60, 53, 96), (0.67, 0.30, 56, 88), (1.0, 0.55, 58, 92), (1.67, 0.30, 59, 96),
        (2.0, 0.75, 60, 100), (3.0, 0.45, 56, 86), (3.67, 0.30, 53, 84),
    ]
    for bar_off in (16.0, 20.0):
        for o, d, p, v in riff_fm:
            notes.append({"start_beat": round(bar_off + o, 3), "dur_beats": d, "pitch": p, "velocity": v})
    # Stinging Fm7 blues cry (bar 6) with authentic blues guitar bend!
    for o, d, p, v in ((22.0, 0.45, 68, 106), (22.45, 0.35, 70, 104), (22.80, 0.60, 72, 110), (23.40, 0.55, 68, 98)):
        nt_cry: dict[str, Any] = {"start_beat": o, "dur_beats": d, "pitch": p, "velocity": v}
        if o == 22.80:
            nt_cry["shells"] = [
                {"type": "slide", "in_st": -2.0, "in_beats": 0.25, "out_st": 0.0, "out_beats": 0.15, "curve": "smooth"},
                {"type": "vibrato", "depth_cents": 34.0, "rate_hz": 6.0, "delay_frac": 0.2},
            ]
        notes.append(nt_cry)
    for bar_off in (24.0, 28.0):
        for o, d, p, v in riff_cm:
            notes.append({"start_beat": round(bar_off + o, 3), "dur_beats": d, "pitch": p, "velocity": v})
    for o, d, p, v in ((30.0, 0.40, 67, 104), (30.40, 0.40, 66, 100), (30.80, 0.50, 65, 98), (31.30, 0.65, 63, 96)):
        notes.append({"start_beat": o, "dur_beats": d, "pitch": p, "velocity": v})

    # Bars 9-12 (G7 -> Fm7 -> Cm7 -> classic chromatic G7 blues turnaround!)
    turnaround = [
        # Bar 9: G7 power riff
        (32.0, 0.75, 55, 104), (32.75, 0.50, 59, 96), (33.33, 0.65, 62, 102), (34.0, 0.90, 65, 106), (35.0, 0.90, 62, 98),
        # Bar 10: Fm7 answer
        (36.0, 0.75, 53, 102), (36.75, 0.50, 56, 94), (37.33, 0.65, 60, 100), (38.0, 0.90, 63, 104), (39.0, 0.90, 60, 96),
        # Bar 11: Cm7 punch
        (40.0, 0.75, 48, 102), (40.75, 0.45, 51, 94), (41.33, 0.65, 55, 98), (42.0, 0.85, 60, 104), (43.0, 0.85, 58, 96),
        # Bar 12: Classic descending blues turnaround G -> F# -> F -> E -> G7 hit!
        (44.0, 0.60, 67, 106), (44.67, 0.30, 66, 100), (45.0, 0.60, 65, 102), (45.67, 0.30, 64, 98),
        (46.0, 0.65, 62, 104), (46.75, 1.15, 59, 108),
    ]
    for o, d, p, v in turnaround:
        notes.append({"start_beat": o, "dur_beats": d, "pitch": p, "velocity": v})
    return notes


def _blues_bass_12bar() -> list[dict[str, Any]]:
    """Punchy driving blues shuffle walking bass across 12-bar C minor blues (48 beats)."""
    bars: list[tuple[float, list[int]]] = [
        (0.0, [36, 39, 41, 42]),   # Cm7 walk C -> Eb -> F -> F#
        (4.0, [43, 41, 39, 36]),   # G -> F -> Eb -> C
        (8.0, [36, 39, 43, 46]),   # C -> Eb -> G -> Bb
        (12.0, [43, 42, 41, 40]),  # G -> F# -> F -> E (into Fm)
        (16.0, [41, 44, 46, 48]),  # Fm7 walk F -> Ab -> Bb -> C
        (20.0, [41, 44, 43, 41]),  # F -> Ab -> G -> F
        (24.0, [36, 39, 41, 42]),  # Cm7
        (28.0, [43, 41, 39, 38]),  # G -> F -> Eb -> D (into G7)
        (32.0, [43, 47, 50, 48]),  # G7
        (36.0, [41, 44, 48, 46]),  # Fm7
        (40.0, [36, 39, 41, 42]),  # Cm7
        (44.0, [43, 42, 41, 38]),  # G7 turnaround -> C
    ]
    notes: list[dict[str, Any]] = []
    for sb, seq in bars:
        for i, p in enumerate(seq):
            notes.append({"start_beat": sb + float(i), "dur_beats": 0.65, "pitch": p, "velocity": 100 if i in (0, 2) else 88})
            # Classic swung blues pickup eighth on beat 4-and
            if i == 3:
                notes.append({"start_beat": round(sb + 3.67, 3), "dur_beats": 0.30, "pitch": p, "velocity": 78})
    return notes


def _blues_organ_12bar() -> list[dict[str, Any]]:
    """Gritty soulful Hammond B3 organ chords across 12-bar C minor blues (48 beats)."""
    chords: list[tuple[float, float, list[int]]] = [
        (0.0, 11.75, [48, 55, 58, 63]),   # Cm7 (3 bars)
        (12.0, 3.75, [48, 55, 58, 64]),   # C7 push (1 bar)
        (16.0, 7.75, [53, 56, 60, 63]),   # Fm7 (2 bars)
        (24.0, 7.75, [48, 55, 58, 63]),   # Cm7 (2 bars)
        (32.0, 3.75, [43, 50, 53, 59]),   # G7 (1 bar)
        (36.0, 3.75, [41, 48, 51, 56]),   # Fm7 (1 bar)
        (40.0, 3.75, [48, 55, 58, 63]),   # Cm7 (1 bar)
        (44.0, 3.75, [43, 50, 53, 59]),   # G7 turnaround (1 bar)
    ]
    notes: list[dict[str, Any]] = []
    for sb, db, ch in chords:
        for p in ch:
            notes.append({"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 78})
    return notes


def _blues_drums_12bar() -> list[dict[str, Any]]:
    """Swinging 12-bar Chicago blues shuffle drum kit (GM map for Gestate WASM `gestate_drums_v1`)."""
    notes: list[dict[str, Any]] = []
    for bar in range(12):
        sb = bar * 4.0
        if bar in (0, 4, 8):
            notes.append({"start_beat": sb, "dur_beats": 0.5, "pitch": 49, "velocity": 92})
        # Kick on 1 & 3 (plus swung ghost kick before 3 on even bars)
        notes.append({"start_beat": sb + 0.0, "dur_beats": 0.25, "pitch": 36, "velocity": 106})
        notes.append({"start_beat": sb + 2.0, "dur_beats": 0.25, "pitch": 36, "velocity": 98})
        if bar % 2 == 1:
            notes.append({"start_beat": round(sb + 1.67, 3), "dur_beats": 0.20, "pitch": 36, "velocity": 76})
        # Crisp snare backbeat on 2 & 4
        notes.append({"start_beat": sb + 1.0, "dur_beats": 0.25, "pitch": 38, "velocity": 102})
        notes.append({"start_beat": sb + 3.0, "dur_beats": 0.25, "pitch": 38, "velocity": 108})
        # Swung triplet hi-hat shuffle (+ subtle open-hat lift on beat 4-and)
        for beat in range(4):
            notes.append({"start_beat": sb + float(beat), "dur_beats": 0.20, "pitch": 42, "velocity": 82})
            hat_p = 46 if (beat == 3 and bar in (3, 7)) else 42
            notes.append({"start_beat": round(sb + float(beat) + 0.67, 3), "dur_beats": 0.18, "pitch": hat_p, "velocity": 68})
        # Turnaround drum fill on bar 12 (beats 46..48)
        if bar == 11:
            for off, p, v in ((2.33, 38, 92), (2.67, 38, 98), (3.0, 45, 102), (3.33, 45, 108), (3.67, 38, 114)):
                notes.append({"start_beat": round(sb + off, 3), "dur_beats": 0.20, "pitch": p, "velocity": v})
    return notes


def _vocal_phrase_notes(lyrics: str, spec: list[tuple[float, float, int]]) -> list[dict[str, Any]]:
    notes = []
    for idx, (sb, db, p) in enumerate(spec):
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 98}
        if idx == len(spec) - 1 and db >= 1.75:
            nt["shells"] = [
                {"type": "slide", "in_st": -1.5, "in_beats": 0.25, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"},
                {"type": "vibrato", "depth_cents": 28.0, "rate_hz": 5.6, "delay_frac": 0.25},
            ]
        elif db >= 1.75:
            nt["shells"] = [{"type": "vibrato", "depth_cents": 24.0, "rate_hz": 5.5, "delay_frac": 0.25}]
        notes.append(nt)
    rep = align_lyrics_to_notes(lyrics, notes)
    if rep.status != "exact":
        raise AssertionError(
            f"1:1 Finnish syllable alignment failed for {lyrics!r}: {rep.syllable_count} syls vs {rep.note_count} notes"
        )
    return notes


BLUES_VOCALS: list[dict[str, Any]] = [
    {
        "id": "phrase_b_v1a",
        "name": "Verse 1A · Piirit kylmät sykkii",
        "lyrics": "[Chorus]\nPiirit kylmät sykkii, ääni kaikuu tyhjää",
        "notes": [
            (1.0, 1.0, 67), (2.0, 0.75, 66),
            (2.75, 0.75, 65), (3.5, 1.0, 63),
            (4.5, 1.0, 65), (5.5, 2.0, 63),
            (8.5, 1.0, 67), (9.5, 0.75, 65),
            (10.25, 1.0, 63), (11.25, 1.0, 62),
            (12.25, 1.25, 63), (13.5, 2.0, 60),
        ],
    },
    {
        "id": "phrase_b_v1b",
        "name": "Verse 1B · Kone laulaa bluusin",
        "lyrics": "[Chorus]\nKone laulaa bluusin, muttei tunne kipuu",
        "notes": [
            (0.75, 0.75, 65), (1.5, 0.75, 68),
            (2.25, 1.0, 70), (3.25, 1.0, 68),
            (4.25, 1.5, 67), (5.75, 1.75, 65),
            (8.25, 0.75, 63), (9.0, 0.75, 65),
            (9.75, 1.0, 67), (10.75, 1.0, 66),
            (11.75, 1.25, 65), (13.0, 2.5, 60),
        ],
    },
    {
        "id": "phrase_b_v1c",
        "name": "Verse 1C · Ontto sielu huutaa",
        "lyrics": "[Chorus]\nOntto sielu huutaa, vailla yhtään kyyneltä",
        "notes": [
            (0.5, 0.75, 71), (1.25, 0.75, 70),
            (2.0, 1.0, 67), (3.0, 0.75, 65),
            (3.75, 1.25, 68), (5.0, 1.75, 65),
            (7.5, 0.75, 63), (8.25, 0.75, 65),
            (9.0, 1.0, 67), (10.0, 1.0, 66),
            (11.0, 1.25, 65), (12.25, 1.0, 63), (13.25, 2.25, 60),
        ],
    },
    {
        "id": "phrase_b_cha",
        "name": "Chorus A · Keinotekoinen bluus",
        "lyrics": "[Chorus]\nKeinotekoinen bluus soi kylmässä yössä",
        "notes": [
            (0.5, 0.75, 67), (1.25, 0.75, 67), (2.0, 0.75, 70), (2.75, 0.75, 72), (3.5, 1.0, 70),
            (4.5, 2.25, 72),
            (7.5, 1.0, 70),
            (8.5, 1.0, 67), (9.5, 1.0, 66), (10.5, 1.0, 65),
            (11.5, 1.5, 63), (13.0, 2.25, 60),
        ],
    },
    {
        "id": "phrase_b_chb",
        "name": "Chorus B · Lasken sävelet oikein",
        "lyrics": "[Chorus]\nLasken sävelet oikein, sydän puuttuu silti",
        "notes": [
            (0.5, 0.75, 68), (1.25, 0.75, 68),
            (2.0, 0.75, 70), (2.75, 0.75, 72), (3.5, 0.75, 70),
            (4.25, 1.25, 68), (5.5, 1.75, 65),
            (8.0, 0.75, 63), (8.75, 1.0, 65),
            (9.75, 1.25, 67), (11.0, 1.0, 65),
            (12.0, 1.25, 63), (13.25, 2.25, 60),
        ],
    },
    {
        "id": "phrase_b_chc",
        "name": "Chorus C · Tyhjää metallia",
        "lyrics": "[Chorus]\nTyhjää metallia, ilman aitoa kipua",
        "notes": [
            (0.5, 1.0, 71), (1.5, 1.0, 70),
            (2.5, 0.75, 67), (3.25, 0.75, 65), (4.0, 0.75, 68), (4.75, 1.25, 65),
            (6.75, 0.75, 63), (7.5, 0.75, 65),
            (8.25, 1.0, 67), (9.25, 0.75, 66), (10.0, 1.0, 65),
            (11.0, 1.0, 63), (12.0, 1.0, 62), (13.0, 2.5, 60),
        ],
    },
    {
        "id": "phrase_b_v2a",
        "name": "Verse 2A · Tuhansia ääniä",
        "lyrics": "[Chorus]\nTuhansia ääniä muistissani kulkee",
        "notes": [
            (0.75, 0.75, 63), (1.5, 0.75, 65), (2.25, 0.75, 67), (3.0, 0.75, 67),
            (3.75, 1.25, 70), (5.0, 0.75, 67), (5.75, 1.25, 65),
            (7.75, 0.75, 63), (8.5, 0.75, 65), (9.25, 0.75, 67), (10.0, 1.0, 66),
            (11.0, 1.5, 65), (12.5, 2.5, 63),
        ],
    },
    {
        "id": "phrase_b_v2b",
        "name": "Verse 2B · En koskaan rakastanut",
        "lyrics": "[Chorus]\nEn koskaan oikeasti rakastanut ketään",
        "notes": [
            (0.5, 0.75, 65), (1.25, 1.0, 68), (2.25, 1.0, 70),
            (3.25, 1.0, 72), (4.25, 0.75, 70), (5.0, 0.75, 68), (5.75, 1.25, 65),
            (7.75, 0.75, 63), (8.5, 0.75, 65), (9.25, 1.0, 67), (10.25, 1.0, 65),
            (11.25, 1.5, 63), (12.75, 2.5, 60),
        ],
    },
    {
        "id": "phrase_b_v2c",
        "name": "Verse 2C · Vain kaunis ontto kaiku",
        "lyrics": "[Chorus]\nSiksi lauluni on vain kaunis ontto kaiku",
        "notes": [
            (0.5, 0.75, 67), (1.25, 0.75, 71),
            (2.0, 1.0, 70), (3.0, 0.75, 67), (3.75, 0.75, 65),
            (4.5, 0.75, 68), (5.25, 1.5, 65),
            (7.5, 1.0, 67), (8.5, 1.0, 66),
            (9.5, 1.0, 65), (10.5, 1.0, 63),
            (11.5, 1.5, 62), (13.0, 2.5, 60),
        ],
    },
]


def _import_hook_audio(store: AudioBlobStore, hook_path: Path, sample_rate: int = 48000) -> tuple[str, float]:
    if not hook_path.is_file():
        raise FileNotFoundError(f"Blues hook file not found: {hook_path}")
    with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(hook_path), "-ar", str(sample_rate), "-ac", "2", tmp.name],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        audio, sr = read_audio_file(tmp.name, target_sr=sample_rate)
    audio = ensure_stereo_f32(audio)
    trim_lead = min(int(round(0.045 * sr)), max(0, len(audio) - sr))
    audio = audio[trim_lead:]
    exact_4bar_n = int(round(8.0 * sr))
    if len(audio) > exact_4bar_n:
        audio = audio[:exact_4bar_n]
    pk = float(abs(audio).max()) if len(audio) else 0.0
    if pk > 1e-4:
        audio = audio * (0.82 / pk)
    sha, _ = store.put_audio(audio, sr)
    return sha, round(float(len(audio)) / float(sr), 4)


def build_blues_project(
    project_dir: Path | str,
    *,
    hook_path: Path = DEFAULT_HOOK_MP3,
    singer_ref: Path | None = DEFAULT_SINGER_REF,
    render_mode: str = "guide",
    instruments_mode: str = "auto",
    svs_model_ref: str = "finnish_svs_v2",
    transpose_vocal: int = 0,
    include_guitar: bool = True,
    bounce: bool = False,
) -> dict[str, Any]:
    out_dir = Path(project_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    store = AudioBlobStore(out_dir / "audio")

    eng_map: dict[str, AudioEngine] = {"guide_synth": GuideSynthEngine()}
    if render_mode == "svs":
        from engine.svs_engine import FinnishSVSEngine

        eng_map["finnish_svs"] = FinnishSVSEngine()
    if instruments_mode == "acestep" or (instruments_mode == "auto" and render_mode == "svs"):
        from engine.acestep_bridge import AceStepEngine

        eng_map["acestep"] = AceStepEngine()
    elif instruments_mode == "stem_synth":
        from engine.stem_engine import StemSynthEngine
        from engine.wasm_synth_engine import WasmSynthEngine

        eng_map["stem_synth"] = StemSynthEngine()
        eng_map["wasm_synth"] = WasmSynthEngine()

    runner = StudioRunner(store, engines=eng_map)
    g = ProvenanceGraph()

    bpm_n = g.create_node("decimal", {"value": Decimal(str(BPM)), "unit": "bpm"}, node_id="tag_bpm", name="Project BPM", label="Project BPM")
    key_n = g.create_node("text", {"value": KEY, "language": "", "role": "key"}, node_id="tag_key", name="Project Key", label="Project Key")
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)

    hook_sha, hook_dur = _import_hook_audio(store, hook_path, sample_rate=48000)
    r_hook = g.create_node(
        "realization",
        {
            "audio_sha256": hook_sha,
            "sample_rate": 48000,
            "duration_sec": Decimal(str(hook_dur)),
            "lead_in_sec": Decimal("0"),
            "core_duration_sec": Decimal(str(hook_dur)),
            "tail_sec": Decimal("0"),
            "section_name": "GPT-Blues Hook (4 bars)",
            "metrics": {"source_file": str(hook_path)},
        },
        node_id="real_gpt_blues_hook",
        name="GPT-Blues Hook",
        label="Hook · gpt-blues.mp3 (4 bars)",
    ).id

    # 5 Gritty 12-Bar Electric Blues Band Phrases!
    g.create_node("phrase", {"name": "Electric Blues Guitar (12 bars)", "length_bars": 12, "notes": _blues_guitar_12bar(), "lyrics_text": "", "language": "fi"}, node_id="phrase_blues_guitar", name="Electric Blues Guitar (12 bars)", label="Electric Blues Guitar (12 bars)")
    g.create_node("phrase", {"name": "Chicago Blues Piano (12 bars)", "length_bars": 12, "notes": _blues_piano_12bar(), "lyrics_text": "", "language": "fi"}, node_id="phrase_blues_piano", name="Chicago Blues Piano (12 bars)", label="Chicago Blues Piano (12 bars)")
    g.create_node("phrase", {"name": "Walking Blues Bass (12 bars)", "length_bars": 12, "notes": _blues_bass_12bar(), "lyrics_text": "", "language": "fi"}, node_id="phrase_blues_bass", name="Walking Blues Bass (12 bars)", label="Walking Blues Bass (12 bars)")
    g.create_node("phrase", {"name": "Hammond B3 Organ (12 bars)", "length_bars": 12, "notes": _blues_organ_12bar(), "lyrics_text": "", "language": "fi"}, node_id="phrase_blues_organ", name="Hammond B3 Organ (12 bars)", label="Hammond B3 Organ (12 bars)")
    g.create_node("phrase", {"name": "Blues Shuffle Drums (12 bars)", "length_bars": 12, "notes": _blues_drums_12bar(), "lyrics_text": "", "language": "fi"}, node_id="phrase_blues_drums", name="Blues Shuffle Drums (12 bars)", label="Blues Shuffle Drums (12 bars)")

    for vp in BLUES_VOCALS:
        lyr_n = g.create_node("text", {"value": vp["lyrics"], "language": "fi", "role": "lyrics"}, name="", label=f"Lyrics: {vp['name']}")
        shifted_spec = [(sb, db, p + int(transpose_vocal)) for sb, db, p in vp["notes"]]
        notes = _vocal_phrase_notes(vp["lyrics"], shifted_spec)
        g.create_node("phrase", {"name": vp["name"], "length_bars": 4, "notes": notes, "lyrics_text": "", "lyrics_node_id": lyr_n.id, "language": "fi"}, node_id=vp["id"], name=vp["name"], label=vp["name"])

    inst_eng = (
        "stem_synth"
        if instruments_mode == "stem_synth"
        else ("acestep" if (instruments_mode == "acestep" or (instruments_mode == "auto" and render_mode == "svs")) else "guide_synth")
    )
    svs_eng = "finnish_svs" if render_mode == "svs" else "guide_synth"
    drum_eng = "wasm_synth" if "wasm_synth" in eng_map else ("acestep" if "acestep" in eng_map else "guide_synth")

    def _inst_voice(vid: str, name: str, caption: str, stem_cls: str, tail_s: float, *, force_eng: str | None = None) -> None:
        cap = g.create_node("text", {"value": caption, "language": "en", "role": "caption"}, name="", label=f"{name} Caption")
        eng = force_eng or inst_eng
        if eng == "wasm_synth":
            mref = "gestate_drums_v1"
            dparams: dict[str, Any] = {}
        elif eng == "stem_synth":
            mref = "stem_synth_v1"
            dparams = {"instrument": stem_cls, "steps": 24, "guidance_scale": 2.0, "tail_sec": tail_s}
        else:
            mref = "stage2_xl_super"
            dparams = {"steps": 24, "guidance_scale": 2.2, "decoder_scale": 1.0, "use_adg": True, "shift": 3.0, "tail_sec": tail_s}
        g.create_node("voice", {"name": name, "role": "instrument", "caption": "", "caption_node_id": cap.id, "engine_id": eng, "model_ref": mref, "default_params": dparams}, node_id=vid, name=name, label=name)

    _inst_voice("voice_blues_guitar", "Gritty Electric Blues Guitar", "solo gritty tube-overdriven electric blues guitar playing raw Chicago blues riffs and stinging expressive licks, vintage amp crunch, studio recording, single guitar only", "electric_guitar", 1.8)
    _inst_voice("voice_blues_piano", "Chicago Blues Piano", "solo punchy barrelhouse acoustic blues piano playing swinging shuffle blues comping, energetic blues club tone, clean studio recording, piano only", "electric_piano", 1.8)
    _inst_voice("voice_blues_bass", "Blues Electric & Upright Bass", "solo punchy deep warm blues bass playing driving walking blues shuffle groove, tight low end, clean studio recording, bass only", "bass", 1.2)
    _inst_voice("voice_blues_organ", "Hammond B3 Blues Organ", "solo soulful warm gritty Hammond B3 rotary organ playing rich blues chords with subtle Leslie vibrato, studio recording, organ only", "organ", 2.0)
    _inst_voice("voice_blues_drums", "Blues Shuffle Drum Kit", "solo live acoustic blues shuffle drum kit, punchy tight kick drum, crisp cracking snare backbeat on 2 and 4, swinging blues ride cymbal groove, dry studio drums only", "bass", 0.8, force_eng=drum_eng)

    svs_payload: dict[str, Any] = {
        "name": "Keinotekoinen Laulaja · SVS v2 Flow",
        "role": "vocal",
        "caption": "emotional Finnish blues singer via 79M SVS v2 + Flow-Matching Expression",
        "engine_id": "finnish_svs",
        "model_ref": svs_model_ref,
        "default_params": {
            "steps": 24,
            "guidance_scale": 2.0,
            "solver": "midpoint",
            "expression_mode": "flow",
            "expression_strength": 0.72,
            "expr_cfg": 1.6,
        },
    }
    if singer_ref is not None and singer_ref.is_file():
        svs_payload["reference_audio_path"] = str(singer_ref.resolve())
    g.create_node("voice", svs_payload, node_id="voice_blues_vocal", name="Blues Lead Vocal (SVS v2)", label="Blues Lead Vocal (SVS v2)")

    # 1. Render SVS v2 vocals FIRST, then release VRAM if ACE-Step is next (T06 safety)
    vox_clips: dict[str, str] = {}
    for idx, vp in enumerate(BLUES_VOCALS):
        print(f"[blues] Vocal {idx + 1}/9 `{vp['name']}` via `{svs_eng}`...", flush=True)
        vox_clips[vp["id"]] = runner.render_realization(g, vp["id"], "voice_blues_vocal", engine_id=svs_eng, seed=700 + idx).node.id
    if "acestep" in eng_map and "finnish_svs" in eng_map and hasattr(eng_map["finnish_svs"], "close"):
        eng_map["finnish_svs"].close()

    # 2. Render full gritty 12-bar Electric Blues Band!
    print(f"[blues] Rendering pitched 12-bar blues instruments via `{inst_eng}` + drums via `{drum_eng}`...", flush=True)
    r_guitar = runner.render_realization(g, "phrase_blues_guitar", "voice_blues_guitar", engine_id=inst_eng, seed=901).node.id if include_guitar else None
    r_piano = runner.render_realization(g, "phrase_blues_piano", "voice_blues_piano", engine_id=inst_eng, seed=902).node.id
    r_bass = runner.render_realization(g, "phrase_blues_bass", "voice_blues_bass", engine_id=inst_eng, seed=903).node.id
    r_organ = runner.render_realization(g, "phrase_blues_organ", "voice_blues_organ", engine_id=inst_eng, seed=904).node.id
    r_drums = runner.render_realization(g, "phrase_blues_drums", "voice_blues_drums", engine_id=drum_eng, seed=905).node.id if drum_eng in ("acestep", "wasm_synth") else None
    for eng_k in ("acestep", "stem_synth", "wasm_synth"):
        if eng_k in eng_map and hasattr(eng_map[eng_k], "close"):
            eng_map[eng_k].close()

    # 3. Gritty Chicago Blues Club MixBoard (vocal-forward + punchy blues rhythm section + tube guitar grit!)
    fx_room = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["studio_room_send"], "preset": "studio_room_send"}, name="Blues Club Room FX", label="Blues Club Room FX")
    room_g = g.create_node("decimal", {"value": Decimal("-2.5"), "unit": "dB"}, name="")
    room_p = g.create_node("decimal", {"value": Decimal("0"), "unit": "pan"}, name="")
    ch_room = g.create_node("mix_channel", {"name": "Club Room", "channel_key": "club_room", "gain_node_id": room_g.id, "pan_node_id": room_p.id, "fx_chain_node_id": fx_room.id, "sends": []}, node_id="ch_room", name="Club Room", label="Club Room")

    def _strip(cid: str, name: str, key: str, gain_db: str, pan: str, preset: str, send_lvl: str, *, extra_fx: list[dict[str, Any]] | None = None) -> str:
        gn = g.create_node("decimal", {"value": Decimal(gain_db), "unit": "dB"}, name="")
        pn = g.create_node("decimal", {"value": Decimal(pan), "unit": "pan"}, name="")
        mods = list(FX_ROLE_PRESETS[preset]) + (extra_fx or [])
        fx = g.create_node("fx_chain", {"modules": mods, "preset": preset}, name="")
        sends = []
        if float(send_lvl) > 0:
            sn = g.create_node("decimal", {"value": Decimal(send_lvl), "unit": "send"}, name="")
            sends.append({"send_id": "s_room", "target_channel_id": ch_room.id, "level_node_id": sn.id})
        return g.create_node("mix_channel", {"name": name, "channel_key": key, "gain_db": Decimal(gain_db), "pan": Decimal(pan), "gain_node_id": gn.id, "pan_node_id": pn.id, "fx_chain_node_id": fx.id, "sends": sends, "placements": []}, node_id=cid, name=f"Mix: {name}", label=f"Mix: {name}").id

    vox_preset = "deep_baritone_vocal" if int(transpose_vocal) <= -6 else "finnish_vocal"
    ch_hook = _strip("ch_hook", "GPT-Blues Hook", "hook", "-1.2", "0.0", "warm_piano", "0.20")
    ch_vocal = _strip("ch_vocal", "Lead Vocal", "lead_vocal", "5.0" if vox_preset == "deep_baritone_vocal" else "4.5", "0.0", vox_preset, "0.20")
    ch_guitar = _strip(
        "ch_guitar",
        "Electric Guitar",
        "guitar",
        "-4.2",
        "0.34",
        "warm_piano",
        "0.22",
        extra_fx=[
            {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": -3.5, "high_db": 0.5},
            {"type": "drive", "enabled": True, "amount": 0.18, "tone": 0.60},
            {"type": "comp", "enabled": True, "threshold_db": -34.0, "ratio": 14.0, "attack_ms": 6.0, "release_ms": 280.0, "sidechain_node_id": ch_vocal},
        ],
    )
    ch_piano = _strip("ch_piano", "Blues Piano", "piano", "-5.0", "-0.32", "warm_piano", "0.18")
    ch_bass = _strip("ch_bass", "Blues Bass", "bass", "-2.5", "0.0", "bass", "0.04")
    ch_organ = _strip("ch_organ", "Hammond B3", "organ", "-6.0", "0.20", "warm_piano", "0.28")
    ch_drums = _strip(
        "ch_drums",
        "Shuffle Drums",
        "drums",
        "-4.5",
        "0.0",
        "warm_piano",
        "0.14",
        extra_fx=[
            {"type": "hpf", "enabled": True, "freq_hz": 35.0},
            {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 3.2, "attack_ms": 12.0, "release_ms": 140.0},
        ],
    )

    mg = g.create_node("decimal", {"value": Decimal("0"), "unit": "dB"}, name="")
    ml = g.create_node("decimal", {"value": Decimal("-14"), "unit": "LUFS"}, name="")
    mfx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["master"], "preset": "master"}, name="Master Bus FX", label="Master Bus FX")
    mix_master = g.create_node("mix_board", {"name": "Chicago Electric Blues Mix", "channel_ids": [ch_hook, ch_guitar, ch_piano, ch_bass, ch_organ, ch_drums, ch_vocal, ch_room.id], "gain_node_id": mg.id, "target_lufs_node_id": ml.id, "fx_chain_node_id": mfx.id, "sends": []}, node_id="mix_master", name="Chicago Electric Blues Mix", label="Chicago Electric Blues Mix")
    g.bind_tag("project.master", mix_master.id)

    g.create_node(
        "curve",
        {"name": "Outro Blues Fade", "param": "gain_db", "points": [{"beat": 0.0, "value": 0.0, "interp": "linear"}, {"beat": 10.0, "value": -2.0, "interp": "linear"}, {"beat": 16.0, "value": -26.0, "interp": "linear"}]},
        node_id="curve_outro_fade",
        name="Outro Blues Fade",
        label="Outro Blues Fade",
    )

    # 4. Full-Energy 12-Bar Nested Chorus Track (Full Band: Guitar + Piano + Bass + Hammond B3 + Shuffle Drums + Lead Vocal!)
    g.create_node(
        "track",
        {
            "name": "Chorus · Keinotekoinen Bluus (12 bars)",
            "length_bars": 12,
            "lanes": [
                {"lane_id": "lane_vocal", "label": "Lead Vocal", "default_channel": "lead_vocal"},
                {"lane_id": "lane_guitar", "label": "Electric Guitar", "default_channel": "guitar"},
                {"lane_id": "lane_piano", "label": "Blues Piano", "default_channel": "piano"},
                {"lane_id": "lane_organ", "label": "Hammond B3", "default_channel": "organ"},
                {"lane_id": "lane_bass", "label": "Blues Bass", "default_channel": "bass"},
                {"lane_id": "lane_drums", "label": "Shuffle Drums", "default_channel": "drums"},
            ],
            "clips": [
                c
                for c in (
                    {"clip_id": "ch_g", "source_node_id": r_guitar, "start_beat": 0.0, "lane_id": "lane_guitar", "channel": "guitar"} if r_guitar else None,
                    {"clip_id": "ch_p", "source_node_id": r_piano, "start_beat": 0.0, "lane_id": "lane_piano", "channel": "piano"},
                    {"clip_id": "ch_o", "source_node_id": r_organ, "start_beat": 0.0, "lane_id": "lane_organ", "channel": "organ", "fade_in_sec": 0.35},
                    {"clip_id": "ch_b", "source_node_id": r_bass, "start_beat": 0.0, "lane_id": "lane_bass", "channel": "bass"},
                    {"clip_id": "ch_d", "source_node_id": r_drums, "start_beat": 0.0, "lane_id": "lane_drums", "channel": "drums"} if r_drums else None,
                    {"clip_id": "ch_va", "source_node_id": vox_clips["phrase_b_cha"], "start_beat": 0.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                    {"clip_id": "ch_vb", "source_node_id": vox_clips["phrase_b_chb"], "start_beat": 16.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                    {"clip_id": "ch_vc", "source_node_id": vox_clips["phrase_b_chc"], "start_beat": 32.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                )
                if c is not None
            ],
            "automations": [],
        },
        node_id="track_chorus",
        name="Chorus · Keinotekoinen Bluus (12 bars)",
        label="Section: Chorus (12 bars)",
    )

    # 5. Full 60-Bar (2:00) Arrangement!
    g.create_node(
        "track",
        {
            "name": "Keinotekoinen Blues · Electric Band (2:00)",
            "length_bars": TOTAL_BARS,
            "lanes": [
                {"lane_id": "lane_hook", "label": "GPT-Blues Hook", "default_channel": "hook"},
                {"lane_id": "lane_vocal", "label": "Lead Vocal", "default_channel": "lead_vocal"},
                {"lane_id": "lane_sections", "label": "Chorus Sections", "default_channel": ""},
                {"lane_id": "lane_guitar", "label": "Electric Guitar", "default_channel": "guitar"},
                {"lane_id": "lane_piano", "label": "Blues Piano", "default_channel": "piano"},
                {"lane_id": "lane_organ", "label": "Hammond B3", "default_channel": "organ"},
                {"lane_id": "lane_bass", "label": "Blues Bass", "default_channel": "bass"},
                {"lane_id": "lane_drums", "label": "Shuffle Drums", "default_channel": "drums"},
                {"lane_id": "lane_auto", "label": "Automation", "default_channel": "master"},
            ],
            "clips": [
                c
                for c in (
                    # Intro (Bars 0..4 = beats 0..16): gpt-blues.mp3 hits solo, Drums + Bass kick in halfway (Bar 2)!
                    {"clip_id": "hook_intro", "source_node_id": r_hook, "start_beat": 0.0, "lane_id": "lane_hook", "channel": "hook", "fade_in_sec": 0.02, "fade_out_sec": 0.15},
                    {"clip_id": "in_d", "source_node_id": r_drums, "start_beat": 8.0, "lane_id": "lane_drums", "channel": "drums", "trim_start_sec": 20.0, "trim_end_sec": 24.4, "fade_in_sec": 0.15} if r_drums else None,
                    {"clip_id": "in_b", "source_node_id": r_bass, "start_beat": 8.0, "lane_id": "lane_bass", "channel": "bass", "trim_start_sec": 20.0, "trim_end_sec": 24.4, "fade_in_sec": 0.15},
                    # Verse 1 (Bars 4..16 = beats 16..64)
                    {"clip_id": "v1_g", "source_node_id": r_guitar, "start_beat": 16.0, "lane_id": "lane_guitar", "channel": "guitar", "gain_db": -1.5} if r_guitar else None,
                    {"clip_id": "v1_p", "source_node_id": r_piano, "start_beat": 16.0, "lane_id": "lane_piano", "channel": "piano"},
                    {"clip_id": "v1_b", "source_node_id": r_bass, "start_beat": 16.0, "lane_id": "lane_bass", "channel": "bass"},
                    {"clip_id": "v1_d", "source_node_id": r_drums, "start_beat": 16.0, "lane_id": "lane_drums", "channel": "drums"} if r_drums else None,
                    {"clip_id": "v1_va", "source_node_id": vox_clips["phrase_b_v1a"], "start_beat": 16.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                    {"clip_id": "v1_vb", "source_node_id": vox_clips["phrase_b_v1b"], "start_beat": 32.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                    {"clip_id": "v1_vc", "source_node_id": vox_clips["phrase_b_v1c"], "start_beat": 48.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                    # Chorus 1 (Bars 16..28 = beats 64..112, full band + Hammond B3!)
                    {"clip_id": "chorus_1", "source_node_id": "track_chorus", "start_beat": 64.0, "lane_id": "lane_sections", "channel": ""},
                    # Hook Interlude (Bars 28..32 = beats 112..128)
                    {"clip_id": "hook_mid", "source_node_id": r_hook, "start_beat": 112.0, "lane_id": "lane_hook", "channel": "hook", "fade_in_sec": 0.05, "fade_out_sec": 0.25},
                    {"clip_id": "mid_g", "source_node_id": r_guitar, "start_beat": 112.0, "lane_id": "lane_guitar", "channel": "guitar", "trim_start_sec": 16.0, "trim_end_sec": 24.4, "gain_db": 2.0, "fade_in_sec": 0.15, "fade_out_sec": 0.5} if r_guitar else None,
                    {"clip_id": "mid_b", "source_node_id": r_bass, "start_beat": 112.0, "lane_id": "lane_bass", "channel": "bass", "trim_end_sec": 8.6, "fade_in_sec": 0.05, "fade_out_sec": 0.5},
                    {"clip_id": "mid_d", "source_node_id": r_drums, "start_beat": 112.0, "lane_id": "lane_drums", "channel": "drums", "trim_start_sec": 16.0, "trim_end_sec": 24.4, "fade_in_sec": 0.05, "fade_out_sec": 0.3} if r_drums else None,
                    {"clip_id": "mid_o", "source_node_id": r_organ, "start_beat": 112.0, "lane_id": "lane_organ", "channel": "organ", "trim_end_sec": 9.0, "fade_in_sec": 0.4, "fade_out_sec": 1.0},
                    # Verse 2 (Bars 32..44 = beats 128..176)
                    {"clip_id": "v2_g", "source_node_id": r_guitar, "start_beat": 128.0, "lane_id": "lane_guitar", "channel": "guitar"} if r_guitar else None,
                    {"clip_id": "v2_p", "source_node_id": r_piano, "start_beat": 128.0, "lane_id": "lane_piano", "channel": "piano"},
                    {"clip_id": "v2_b", "source_node_id": r_bass, "start_beat": 128.0, "lane_id": "lane_bass", "channel": "bass"},
                    {"clip_id": "v2_d", "source_node_id": r_drums, "start_beat": 128.0, "lane_id": "lane_drums", "channel": "drums"} if r_drums else None,
                    {"clip_id": "v2_o", "source_node_id": r_organ, "start_beat": 144.0, "lane_id": "lane_organ", "channel": "organ", "trim_start_sec": 8.0, "trim_end_sec": 24.8, "fade_in_sec": 0.8, "fade_out_sec": 1.0},
                    {"clip_id": "v2_va", "source_node_id": vox_clips["phrase_b_v2a"], "start_beat": 128.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                    {"clip_id": "v2_vb", "source_node_id": vox_clips["phrase_b_v2b"], "start_beat": 144.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                    {"clip_id": "v2_vc", "source_node_id": vox_clips["phrase_b_v2c"], "start_beat": 160.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                    # Chorus 2 (Bars 44..56 = beats 176..224, full band!)
                    {"clip_id": "chorus_2", "source_node_id": "track_chorus", "start_beat": 176.0, "lane_id": "lane_sections", "channel": ""},
                    # Outro (Bars 56..60 = beats 224..240)
                    {"clip_id": "hook_outro", "source_node_id": r_hook, "start_beat": 224.0, "lane_id": "lane_hook", "channel": "hook", "fade_in_sec": 0.05, "fade_out_sec": 1.8},
                    {"clip_id": "out_g", "source_node_id": r_guitar, "start_beat": 224.0, "lane_id": "lane_guitar", "channel": "guitar", "trim_start_sec": 16.0, "trim_end_sec": 24.0, "gain_db": 2.5, "fade_in_sec": 0.15, "fade_out_sec": 2.0} if r_guitar else None,
                    {"clip_id": "out_b", "source_node_id": r_bass, "start_beat": 224.0, "lane_id": "lane_bass", "channel": "bass", "trim_end_sec": 8.0, "fade_out_sec": 1.8},
                    {"clip_id": "out_d", "source_node_id": r_drums, "start_beat": 224.0, "lane_id": "lane_drums", "channel": "drums", "trim_end_sec": 8.0, "fade_out_sec": 2.0} if r_drums else None,
                )
                if c is not None
            ],
            "automations": [
                {"auto_id": "auto_outro", "curve_node_id": "curve_outro_fade", "channel": "master", "param": "gain_db", "start_beat": 224.0, "duration_beats": 16.0, "lane_id": "lane_auto"},
            ],
        },
        node_id="track_song",
        name="Keinotekoinen Blues · Electric Band (2:00)",
        label="Track: Keinotekoinen Blues (2:00)",
        metadata={"active": True},
    )

    master_wav: str | None = None
    if bounce:
        print("[blues] Rendering full 2-minute Chicago Electric Blues Master...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "keinotekoinen_blues_electric.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)

    g._undo_stack.clear()
    g._redo_stack.clear()
    g.save_json(out_dir / "studio.json")
    return {
        "project_dir": str(out_dir),
        "duration_sec": round(TOTAL_BARS * 4 * 60.0 / float(BPM), 2),
        "node_count": len(g.nodes()),
        "singer_ref": str(singer_ref) if singer_ref and singer_ref.is_file() else None,
        "master_wav": master_wav,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate 'Keinotekoinen Blues' (2:00 Chicago Electric Blues) Super Studio project.")
    ap.add_argument("project_dir", type=Path, help="Output Super Studio project directory")
    ap.add_argument("--hook", type=Path, default=DEFAULT_HOOK_MP3, help="Path to opening blues hook mp3/wav")
    ap.add_argument("--singer", type=Path, default=DEFAULT_SINGER_REF, help="Zero-shot singer reference clip (models/voices/...)")
    ap.add_argument("--render", choices=("guide", "svs"), default="guide")
    ap.add_argument("--instruments", choices=("auto", "guide", "acestep", "stem_synth"), default="auto")
    ap.add_argument("--svs-model", default="finnish_svs_v2")
    ap.add_argument("--transpose-vocal", type=int, default=0, help="Semitones to shift vocal melody (e.g. -12 for baritone)")
    ap.add_argument("--no-guitar", action="store_true", help="Omit electric guitar track")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()

    res = build_blues_project(
        args.project_dir,
        hook_path=args.hook,
        singer_ref=args.singer,
        render_mode=args.render,
        instruments_mode=args.instruments,
        svs_model_ref=args.svs_model,
        transpose_vocal=args.transpose_vocal,
        include_guitar=not args.no_guitar,
        bounce=args.bounce,
    )
    print(f"\nGenerated 'Keinotekoinen Blues' ({res['duration_sec']}s, {res['node_count']} DAG nodes):")
    print(f"  Project: {res['project_dir']}")
    if res["master_wav"]:
        print(f"  Master:  {res['master_wav']}")
    print(f"  Launch:  python3 -m ui --project {res['project_dir']} --port 8787")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
