#!/usr/bin/env python3
"""Generate *"Revontulten Kammari"* — a 2:00 Nordic Chamber Instrumental showcasing 100% Super-Instrument 2.0.

Zero 4B models, zero vocals — a 7-instrument expressive acoustic showcase powered entirely by our
58.5M polyphonic `WRK-007-light` `StemSynthEngine` (`models/stem_synth_v1.pt`, `< 1.2 GB` VRAM):
  - Acoustic Piano (intimate opening & cascading arpeggios)
  - Solo Cello (singing Nordic melody in D minor)
  - Fingerpicked Acoustic Guitar (shimmering accompaniment)
  - Upright Bass (resonant grounding foundation)
  - Solo Woodwind (tender pastoral F-major bridge theme)
  - Solo Violin (soaring countermelody & climax duet with Cello)
  - Orchestral Strings (lush warm swell in the climax & Picardy-third outro)

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/generate_revontulten_kammari.py /tmp/revontulten-kammari \
      --instruments stem_synth --bounce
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
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.protocol import AudioEngine, GuideSynthEngine
from engine.runner import StudioRunner
from engine.stem_engine import StemSynthEngine
from engine.store import AudioBlobStore

BPM = Decimal("92")
KEY = "D minor"
TOTAL_BARS = 46  # 46 * 4 * 60 / 92 = 120.00s (exact 2:00!)


def _arpeggio_piano(chords: list[tuple[float, int, list[int]]], *, energy: float = 1.0) -> list[dict[str, Any]]:
    """Expressive broken-chord Nordic piano part with singing top notes."""
    notes: list[dict[str, Any]] = []
    for sb, bass_p, upper in chords:
        # Left hand warm fifth + octave
        v_lo = int(round(74 * energy))
        notes.append({"start_beat": sb, "dur_beats": 3.8, "pitch": bass_p, "velocity": v_lo})
        notes.append({"start_beat": sb + 0.5, "dur_beats": 3.3, "pitch": bass_p + 7, "velocity": int(round(64 * energy))})
        # Flowing right-hand 8th-note wave
        pat = [upper[0], upper[1], upper[2], upper[-1], upper[2], upper[1], upper[-1], upper[2]]
        for idx, p in enumerate(pat):
            vel = int(round((78 if idx in (0, 3, 6) else 64) * energy))
            notes.append({"start_beat": round(sb + idx * 0.5, 3), "dur_beats": 1.15 if idx in (3, 7) else 0.75, "pitch": p, "velocity": min(115, vel)})
    return notes


def _fingerpicked_guitar(chords: list[tuple[float, int, list[int]]]) -> list[dict[str, Any]]:
    """Delicate Travis-inspired fingerpicked acoustic guitar across a section."""
    notes: list[dict[str, Any]] = []
    for sb, bass_p, upper in chords:
        g_bass = bass_p + 12 if bass_p < 40 else bass_p
        seq = [
            (0.0, 1.5, g_bass, 76),
            (0.5, 0.9, upper[0], 68),
            (1.0, 1.0, upper[1], 72),
            (1.5, 1.1, upper[2], 74),
            (2.0, 1.4, g_bass + 7, 70),
            (2.5, 0.9, upper[1], 66),
            (3.0, 1.0, upper[-1], 76),
            (3.5, 0.8, upper[2], 68),
        ]
        for off, db, p, v in seq:
            notes.append({"start_beat": round(sb + off, 3), "dur_beats": db, "pitch": p, "velocity": v})
    return notes


def _upright_bass(roots: list[tuple[float, int, int]]) -> list[dict[str, Any]]:
    """Warm lyrical acoustic upright bass with gentle passing tones on beat 4."""
    notes: list[dict[str, Any]] = []
    for sb, r, pass_p in roots:
        notes.append({"start_beat": sb, "dur_beats": 2.4, "pitch": r, "velocity": 86})
        notes.append({"start_beat": sb + 2.5, "dur_beats": 1.35, "pitch": pass_p, "velocity": 76})
    return notes


def _strings_pad(chords: list[tuple[float, int, list[int]]]) -> list[dict[str, Any]]:
    """Lush wide orchestral string pad (4-voice sustained harmony)."""
    notes: list[dict[str, Any]] = []
    for sb, bass_p, upper in chords:
        voicing = [bass_p + 12, upper[0], upper[1], upper[-1]]
        for p in voicing:
            notes.append({"start_beat": sb, "dur_beats": 3.9, "pitch": p, "velocity": 76})
    return notes


# ── Harmonic Progressions (12-bar unbroken sections!) ──────────────────────

INTRO_CHORDS: list[tuple[float, int, list[int]]] = [
    (0.0, 38, [57, 62, 65, 69]),   # Dm
    (4.0, 34, [57, 62, 65, 70]),   # Bbmaj7
    (8.0, 43, [58, 62, 65, 67]),   # Gm7
    (12.0, 45, [57, 61, 64, 69]),  # A7
]

# Section A & C (12 bars, D minor Nordic cycle)
SEC_A_CHORDS: list[tuple[float, int, list[int]]] = [
    (0.0, 38, [57, 62, 65, 69]),   # Bar 1: Dm
    (4.0, 34, [57, 62, 65, 70]),   # Bar 2: Bbmaj7
    (8.0, 43, [58, 62, 65, 67]),   # Bar 3: Gm7
    (12.0, 45, [57, 61, 64, 69]),  # Bar 4: A7
    (16.0, 38, [57, 62, 65, 72]),  # Bar 5: Dm7
    (20.0, 41, [57, 60, 65, 69]),  # Bar 6: F
    (24.0, 36, [55, 60, 64, 67]),  # Bar 7: C
    (28.0, 43, [58, 62, 65, 69]),  # Bar 8: Gm9
    (32.0, 34, [57, 62, 65, 70]),  # Bar 9: Bbmaj7
    (36.0, 43, [58, 62, 65, 67]),  # Bar 10: Gm7
    (40.0, 45, [57, 62, 64, 69]),  # Bar 11: A7sus4
    (44.0, 45, [57, 61, 64, 69]),  # Bar 12: A7 -> resolves
]
SEC_A_BASS: list[tuple[float, int, int]] = [
    (0.0, 38, 36), (4.0, 34, 38), (8.0, 43, 41), (12.0, 45, 40),
    (16.0, 38, 40), (20.0, 41, 38), (24.0, 36, 40), (28.0, 43, 41),
    (32.0, 34, 38), (36.0, 43, 41), (40.0, 45, 43), (44.0, 45, 40),
]

# Section B (12 bars, sunlit relative F major pastoral bridge -> back to A7)
SEC_B_CHORDS: list[tuple[float, int, list[int]]] = [
    (0.0, 41, [57, 60, 64, 69]),   # Bar 1: Fmaj7
    (4.0, 40, [55, 60, 64, 67]),   # Bar 2: C/E
    (8.0, 38, [57, 60, 65, 69]),   # Bar 3: Dm7
    (12.0, 34, [57, 62, 65, 70]),  # Bar 4: Bbmaj7
    (16.0, 41, [57, 60, 65, 69]),  # Bar 5: F
    (20.0, 36, [55, 60, 64, 67]),  # Bar 6: C
    (24.0, 43, [58, 62, 65, 67]),  # Bar 7: Gm7
    (28.0, 36, [55, 60, 64, 70]),  # Bar 8: C7
    (32.0, 41, [57, 60, 64, 69]),  # Bar 9: Fmaj7
    (36.0, 34, [57, 62, 65, 70]),  # Bar 10: Bbmaj7
    (40.0, 43, [58, 62, 65, 67]),  # Bar 11: Gm7
    (44.0, 45, [57, 61, 64, 69]),  # Bar 12: A7 -> dramatic return to Dm!
]
SEC_B_BASS: list[tuple[float, int, int]] = [
    (0.0, 41, 43), (4.0, 40, 36), (8.0, 38, 36), (12.0, 34, 38),
    (16.0, 41, 40), (20.0, 36, 40), (24.0, 43, 41), (28.0, 36, 40),
    (32.0, 41, 38), (36.0, 34, 38), (40.0, 43, 41), (44.0, 45, 40),
]

# Outro (6 bars, resolving onto a warm luminous D major Picardy third!)
OUTRO_CHORDS: list[tuple[float, int, list[int]]] = [
    (0.0, 38, [57, 62, 65, 69]),   # Dm
    (4.0, 34, [57, 62, 65, 70]),   # Bbmaj7
    (8.0, 43, [58, 62, 65, 67]),   # Gm7
    (12.0, 45, [57, 61, 64, 69]),  # A7
    (16.0, 38, [57, 62, 66, 69]),  # D major (Picardy!)
    (20.0, 38, [57, 62, 66, 74]),  # D major high shimmer
]


# ── Expressive Solo Melodies (12-bar singing lines!) ───────────────────────

def _cello_theme_a() -> list[dict[str, Any]]:
    """Haunting, singing solo cello theme in D minor with expressive swells, slides & vibrato."""
    line = [
        (0.0, 2.5, 50, 86), (2.5, 1.5, 53, 88),
        (4.0, 2.5, 57, 94), (6.5, 1.5, 55, 86),
        (8.0, 2.0, 53, 88), (10.0, 1.0, 55, 84), (11.0, 1.0, 53, 82),
        (12.0, 3.5, 52, 86),
        (16.0, 1.5, 57, 90), (17.5, 1.5, 60, 94), (19.0, 1.0, 62, 96),
        (20.0, 2.5, 65, 100), (22.5, 1.5, 64, 92),
        (24.0, 2.0, 60, 90), (26.0, 2.0, 55, 84),
        (28.0, 3.5, 58, 90),
        (32.0, 2.0, 62, 96), (34.0, 1.0, 60, 90), (35.0, 1.0, 58, 88),
        (36.0, 2.5, 57, 92), (38.5, 1.5, 55, 86),
        (40.0, 2.0, 53, 86), (42.0, 2.0, 52, 84),
        (44.0, 3.5, 50, 88),
    ]
    out: list[dict[str, Any]] = []
    for sb, db, p, v in line:
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": v}
        if sb in (4.0, 20.0, 32.0):
            nt["shells"] = [
                {"type": "slide", "in_st": -2.0, "in_beats": 0.3, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"},
                {"type": "vibrato", "depth_cents": 28.0, "rate_hz": 5.4, "delay_frac": 0.25},
            ]
        elif db >= 2.5:
            nt["shells"] = [
                {"type": "swell", "peak_pos": 0.55, "min_gain": 0.55},
                {"type": "vibrato", "depth_cents": 24.0, "rate_hz": 5.2, "delay_frac": 0.25},
            ]
        out.append(nt)
    return out


def _woodwind_bridge_b() -> list[dict[str, Any]]:
    """Tender Nordic flute/woodwind solo in sunlit F major with airy swells & vibrato."""
    line = [
        (0.5, 1.5, 69, 86), (2.0, 1.0, 72, 90), (3.0, 1.0, 74, 92),
        (4.0, 2.5, 76, 94), (6.5, 1.25, 72, 84),
        (16.0, 1.5, 77, 96), (17.5, 1.5, 76, 92), (19.0, 1.0, 74, 88),
        (20.0, 2.5, 72, 90), (22.5, 1.25, 69, 82),
        (32.0, 2.0, 72, 90), (34.0, 1.0, 74, 92), (35.0, 1.0, 76, 96),
        (36.0, 2.5, 77, 100), (38.5, 1.5, 74, 92),
        (40.0, 2.0, 70, 90), (42.0, 2.0, 69, 86),
        (44.0, 3.5, 67, 88),
    ]
    out: list[dict[str, Any]] = []
    for sb, db, p, v in line:
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": v}
        if db >= 2.5:
            nt["shells"] = [
                {"type": "swell", "peak_pos": 0.6, "min_gain": 0.58},
                {"type": "vibrato", "depth_cents": 22.0, "rate_hz": 5.5, "delay_frac": 0.28},
            ]
        out.append(nt)
    return out


def _violin_bridge_b() -> list[dict[str, Any]]:
    """Delicate solo violin answering the woodwind with singing slides & vibrato."""
    line = [
        (8.5, 1.5, 74, 88), (10.0, 1.0, 72, 86), (11.0, 1.0, 69, 84),
        (12.0, 2.5, 70, 90), (14.5, 1.25, 69, 82),
        (24.5, 1.5, 70, 88), (26.0, 1.0, 74, 92), (27.0, 1.0, 77, 96),
        (28.0, 2.5, 76, 94), (30.5, 1.25, 72, 86),
        (36.5, 2.0, 81, 96), (38.5, 1.5, 77, 92),
        (40.0, 2.0, 74, 94), (42.0, 2.0, 73, 96),
        (44.0, 3.5, 76, 100),
    ]
    out: list[dict[str, Any]] = []
    for sb, db, p, v in line:
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": v}
        if sb in (28.0, 36.5, 44.0):
            nt["shells"] = [
                {"type": "slide", "in_st": -2.0, "in_beats": 0.28, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"},
                {"type": "vibrato", "depth_cents": 30.0, "rate_hz": 5.6, "delay_frac": 0.2},
            ]
        elif db >= 2.5:
            nt["shells"] = [{"type": "vibrato", "depth_cents": 26.0, "rate_hz": 5.5, "delay_frac": 0.25}]
        out.append(nt)
    return out


def _violin_climax_c() -> list[dict[str, Any]]:
    """Sweeping, passionate solo violin melody with romantic slides & aurora vibrato in Section C!"""
    line = [
        (0.0, 2.5, 74, 98), (2.5, 1.5, 77, 102),
        (4.0, 2.5, 81, 108), (6.5, 1.5, 79, 98),
        (8.0, 2.0, 77, 100), (10.0, 1.0, 79, 98), (11.0, 1.0, 77, 94),
        (12.0, 3.5, 76, 98),
        (16.0, 1.5, 74, 98), (17.5, 1.5, 77, 102), (19.0, 1.0, 81, 108),
        (20.0, 2.5, 84, 112), (22.5, 1.5, 81, 102),
        (24.0, 2.0, 79, 100), (26.0, 2.0, 76, 94),
        (28.0, 3.5, 77, 98),
        (32.0, 2.0, 81, 104), (34.0, 1.0, 79, 98), (35.0, 1.0, 77, 94),
        (36.0, 2.5, 74, 96), (38.5, 1.5, 72, 90),
        (40.0, 2.0, 70, 90), (42.0, 2.0, 69, 88),
        (44.0, 3.5, 69, 92),
    ]
    out: list[dict[str, Any]] = []
    for sb, db, p, v in line:
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": v}
        if sb in (4.0, 20.0, 32.0):
            nt["shells"] = [
                {"type": "slide", "in_st": -2.0, "in_beats": 0.3, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"},
                {"type": "vibrato", "depth_cents": 32.0, "rate_hz": 5.8, "delay_frac": 0.2},
            ]
        elif db >= 2.5:
            nt["shells"] = [
                {"type": "swell", "peak_pos": 0.55, "min_gain": 0.6},
                {"type": "vibrato", "depth_cents": 28.0, "rate_hz": 5.6, "delay_frac": 0.22},
            ]
        out.append(nt)
    return out


def _cello_outro() -> list[dict[str, Any]]:
    """Gentle 6-bar farewell cello line resolving warmly onto F#3 -> D3 (Picardy third)."""
    line = [
        (0.0, 3.5, 53, 82),
        (4.0, 3.5, 57, 84),
        (8.0, 3.5, 55, 78),
        (12.0, 3.5, 52, 76),
        (16.0, 3.5, 54, 82),
        (20.0, 3.8, 50, 74),
    ]
    return [
        {
            "start_beat": sb,
            "dur_beats": db,
            "pitch": p,
            "velocity": v,
            "shells": [
                {"type": "swell", "peak_pos": 0.5, "min_gain": 0.55},
                {"type": "vibrato", "depth_cents": 22.0, "rate_hz": 5.0, "delay_frac": 0.28},
            ],
        }
        for sb, db, p, v in line
    ]


def build_revontulten_kammari(
    out_dir: Path,
    *,
    instruments_mode: str = "stem_synth",
    bounce: bool = False,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    g = ProvenanceGraph()

    bpm_n = g.create_node("decimal", {"value": BPM, "unit": "bpm"}, node_id="tag_bpm", name="Tempo (BPM)")
    key_n = g.create_node("text", {"value": KEY, "language": "", "role": "key"}, node_id="tag_key", name="Song Key")
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)

    eng_id = "stem_synth" if instruments_mode == "stem_synth" else "guide_synth"
    m_ref = "stem_synth_v1" if eng_id == "stem_synth" else "default"

    def mk_voice(vid: str, name: str, inst_cls: str, tail: float = 2.0, steps: int = 24) -> str:
        g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": f"dry expressive studio {inst_cls.replace('_', ' ')}",
                "engine_id": eng_id,
                "model_ref": m_ref,
                "default_params": {"instrument": inst_cls, "steps": steps, "guidance_scale": 2.0, "tail_sec": tail},
            },
            node_id=vid,
            name=name,
        )
        return vid

    v_piano = mk_voice("v_piano", "Nordic Felt Piano", "piano", tail=2.4)
    v_guitar = mk_voice("v_guitar", "Fingerpicked Acoustic Guitar", "acoustic_guitar", tail=2.0)
    v_bass = mk_voice("v_bass", "Acoustic Upright Bass", "bass", tail=1.8)
    v_cello = mk_voice("v_cello", "Solo Cello", "cello", tail=2.2)
    v_woodwind = mk_voice("v_woodwind", "Solo Woodwind", "woodwind", tail=1.8)
    v_violin = mk_voice("v_violin", "Solo Violin", "violin", tail=2.2)
    v_strings = mk_voice("v_strings", "Chamber Strings Pad", "strings", tail=2.5)

    def mk_phrase(pid: str, name: str, bars: int, notes: list[dict[str, Any]]) -> str:
        g.create_node("phrase", {"name": name, "length_bars": bars, "notes": notes}, node_id=pid, name=name)
        return pid

    # Phrases
    p_pno_in = mk_phrase("p_pno_in", "Piano · Intro (4b)", 4, _arpeggio_piano(INTRO_CHORDS, energy=0.82))
    p_pno_a = mk_phrase("p_pno_a", "Piano · Section A (12b)", 12, _arpeggio_piano(SEC_A_CHORDS, energy=0.92))
    p_pno_b = mk_phrase("p_pno_b", "Piano · Bridge B (12b)", 12, _arpeggio_piano(SEC_B_CHORDS, energy=0.86))
    p_pno_c = mk_phrase("p_pno_c", "Piano · Climax C (12b)", 12, _arpeggio_piano(SEC_A_CHORDS, energy=1.06))
    p_pno_out = mk_phrase("p_pno_out", "Piano · Picardy Outro (6b)", 6, _arpeggio_piano(OUTRO_CHORDS, energy=0.78))

    p_gtr_a = mk_phrase("p_gtr_a", "Guitar · Section A (12b)", 12, _fingerpicked_guitar(SEC_A_CHORDS))
    p_gtr_b = mk_phrase("p_gtr_b", "Guitar · Bridge B (12b)", 12, _fingerpicked_guitar(SEC_B_CHORDS))

    p_bas_a = mk_phrase("p_bas_a", "Bass · Section A (12b)", 12, _upright_bass(SEC_A_BASS))
    p_bas_b = mk_phrase("p_bas_b", "Bass · Bridge B (12b)", 12, _upright_bass(SEC_B_BASS))

    p_cel_a = mk_phrase("p_cel_a", "Cello · Theme A (12b)", 12, _cello_theme_a())
    p_cel_out = mk_phrase("p_cel_out", "Cello · Farewell Outro (6b)", 6, _cello_outro())

    p_ww_b = mk_phrase("p_ww_b", "Woodwind · Pastoral B (12b)", 12, _woodwind_bridge_b())
    p_vln_b = mk_phrase("p_vln_b", "Violin · Answer B (12b)", 12, _violin_bridge_b())
    p_vln_c = mk_phrase("p_vln_c", "Violin · Climax C (12b)", 12, _violin_climax_c())

    p_str_c = mk_phrase("p_str_c", "Strings · Climax Pad (12b)", 12, _strings_pad(SEC_A_CHORDS))
    p_str_out = mk_phrase("p_str_out", "Strings · Picardy Fade (6b)", 6, _strings_pad(OUTRO_CHORDS))

    # Engines & Runner
    engines: dict[str, AudioEngine] = {"guide_synth": GuideSynthEngine()}
    if eng_id == "stem_synth":
        engines["stem_synth"] = StemSynthEngine()
    runner = StudioRunner(AudioBlobStore(out_dir / "audio"), engines=engines)

    def r_stem(pid: str, vid: str, seed: int) -> str:
        ex = runner.render_realization(g, pid, vid, engine_id=eng_id, seed=seed)
        m = ex.node.payload.get("metrics") or {}
        print(f"  [{eng_id}] {g.get(pid).name}: oct={m.get('oct_fold')} dur={ex.node.payload.get('duration_sec')}s", flush=True)
        return ex.node.id

    print(f"[kammari] Rendering 16 expressive chamber stems via {eng_id}...", flush=True)
    r_pno_in = r_stem(p_pno_in, v_piano, 101)
    r_pno_a = r_stem(p_pno_a, v_piano, 102)
    r_pno_b = r_stem(p_pno_b, v_piano, 103)
    r_pno_c = r_stem(p_pno_c, v_piano, 104)
    r_pno_out = r_stem(p_pno_out, v_piano, 105)

    r_gtr_a = r_stem(p_gtr_a, v_guitar, 201)
    r_gtr_b = r_stem(p_gtr_b, v_guitar, 202)

    r_bas_a = r_stem(p_bas_a, v_bass, 301)
    r_bas_b = r_stem(p_bas_b, v_bass, 302)

    r_cel_a = r_stem(p_cel_a, v_cello, 401)
    r_cel_out = r_stem(p_cel_out, v_cello, 402)

    r_ww_b = r_stem(p_ww_b, v_woodwind, 501)
    r_vln_b = r_stem(p_vln_b, v_violin, 601)
    r_vln_c = r_stem(p_vln_c, v_violin, 602)

    r_str_c = r_stem(p_str_c, v_strings, 701)
    r_str_out = r_stem(p_str_out, v_strings, 702)

    # ── Concert-Hall Chamber Mixer (Wide Stereo Stage + Lush Hall Send) ──
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, label=lbl).id

    # Shared Chamber Hall Send
    hall_fx = _fx(
        [
            {"type": "hpf", "enabled": True, "freq_hz": 160},
            {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 2.3},
        ],
        "studio_room_send",
        "Chamber Hall FX",
    )
    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Chamber Hall",
            "channel_key": "hall",
            "gain_node_id": _dec(-2.5, "dB", "Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Hall Pan"),
            "fx_chain_node_id": hall_fx,
        },
        node_id="ch_hall",
        name="Chamber Hall",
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
                "sends": [{"send_id": f"s_{key}", "target_channel_id": ch_hall, "pre_fader": False, "level_node_id": _dec(hall_send, "send", f"{name} Hall")}],
            },
            node_id=cid,
            name=name,
        ).id

    ch_piano = mk_ch("ch_piano", "piano", "Nordic Piano", -1.2, -0.22, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 55},
        {"type": "eq3", "enabled": True, "low_db": 0.5, "mid_db": -0.5, "high_db": 1.2},
    ])
    ch_guitar = mk_ch("ch_guitar", "guitar", "Acoustic Guitar", -2.2, 0.32, 0.20, [
        {"type": "hpf", "enabled": True, "freq_hz": 90},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 0.5, "high_db": 1.8},
    ])
    ch_bass = mk_ch("ch_bass", "bass", "Upright Bass", -1.5, 0.0, 0.06, [dict(m) for m in FX_ROLE_PRESETS["bass"]])
    ch_cello = mk_ch("ch_cello", "cello", "Solo Cello", 1.8, -0.16, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 65},
        {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": 1.5, "high_db": 1.8},
        {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 2.4, "attack_ms": 14.0, "release_ms": 160.0},
    ])
    ch_woodwind = mk_ch("ch_woodwind", "woodwind", "Solo Woodwind", 1.6, 0.14, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 140},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 1.2, "high_db": 2.2},
    ])
    ch_violin = mk_ch("ch_violin", "violin", "Solo Violin", 1.5, 0.20, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 160},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 1.0, "high_db": 2.0},
        {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 2.2, "attack_ms": 14.0, "release_ms": 150.0},
    ])
    ch_strings = mk_ch("ch_strings", "strings", "Strings Pad", -3.0, 0.0, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 100},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": -0.5, "high_db": 1.5},
        {"type": "chorus", "enabled": True, "rate_hz": 0.45, "depth_ms": 5.0, "wet": 0.22},
    ])

    master_fx = _fx([{"type": "limiter", "enabled": True, "ceiling_db": -1.0}], "master", "Master Limiter")
    g.create_node(
        "mix_board",
        {
            "name": "Chamber Hall Master",
            "channel_ids": [ch_piano, ch_guitar, ch_bass, ch_cello, ch_woodwind, ch_violin, ch_strings, ch_hall],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-14.0, "LUFS", "Target LUFS"),
            "fx_chain_node_id": master_fx,
        },
        node_id="mix_master",
        name="Chamber Hall Master",
    )

    # Gentle Outro fade-out curve (last 4 bars: beats 168..184)
    g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": 0.0, "value": 0.0, "interp": "linear"},
                {"beat": 8.8, "value": -2.0, "interp": "linear"},
                {"beat": 13.6, "value": -10.0, "interp": "linear"},
                {"beat": 16.0, "value": -28.0, "interp": "linear"},
            ],
        },
        node_id="curve_outro",
        name="Outro Fade",
    )

    # ── Master Track Arrangement (46 bars = 184 beats = 120.00s!) ──
    g.create_node(
        "track",
        {
            "name": "Revontulten Kammari (2:00)",
            "lanes": [
                {"lane_id": "lane_violin", "name": "Solo Violin"},
                {"lane_id": "lane_woodwind", "name": "Solo Woodwind"},
                {"lane_id": "lane_cello", "name": "Solo Cello"},
                {"lane_id": "lane_piano", "name": "Nordic Piano"},
                {"lane_id": "lane_guitar", "name": "Acoustic Guitar"},
                {"lane_id": "lane_strings", "name": "Strings Pad"},
                {"lane_id": "lane_bass", "name": "Upright Bass"},
                {"lane_id": "lane_auto", "name": "Master Automation"},
            ],
            "clips": [
                # Intro (Bars 0..4 = beats 0..16): Solo Piano
                {"clip_id": "in_pno", "source_node_id": r_pno_in, "start_beat": 0.0, "lane_id": "lane_piano", "channel": "piano", "fade_in_sec": 0.25},
                # Section A (Bars 4..16 = beats 16..64): Solo Cello + Piano + Guitar + Upright Bass
                {"clip_id": "a_cel", "source_node_id": r_cel_a, "start_beat": 16.0, "lane_id": "lane_cello", "channel": "cello", "fade_in_sec": 0.25},
                {"clip_id": "a_pno", "source_node_id": r_pno_a, "start_beat": 16.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "a_gtr", "source_node_id": r_gtr_a, "start_beat": 16.0, "lane_id": "lane_guitar", "channel": "guitar", "fade_in_sec": 0.35},
                {"clip_id": "a_bas", "source_node_id": r_bas_a, "start_beat": 16.0, "lane_id": "lane_bass", "channel": "bass", "fade_in_sec": 0.25},
                # Section B (Bars 16..28 = beats 64..112): Sunlit F-major Woodwind & Violin Dialogue
                {"clip_id": "b_ww", "source_node_id": r_ww_b, "start_beat": 64.0, "lane_id": "lane_woodwind", "channel": "woodwind", "fade_in_sec": 0.25},
                {"clip_id": "b_vln", "source_node_id": r_vln_b, "start_beat": 64.0, "lane_id": "lane_violin", "channel": "violin", "fade_in_sec": 0.25},
                {"clip_id": "b_pno", "source_node_id": r_pno_b, "start_beat": 64.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "b_gtr", "source_node_id": r_gtr_b, "start_beat": 64.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "b_bas", "source_node_id": r_bas_b, "start_beat": 64.0, "lane_id": "lane_bass", "channel": "bass"},
                # Section C (Bars 28..40 = beats 112..160): Full Chamber Climax (Violin + Cello Duet + Lush Strings + Band!)
                {"clip_id": "c_vln", "source_node_id": r_vln_c, "start_beat": 112.0, "lane_id": "lane_violin", "channel": "violin", "fade_in_sec": 0.20},
                {"clip_id": "c_cel", "source_node_id": r_cel_a, "start_beat": 112.0, "lane_id": "lane_cello", "channel": "cello", "fade_in_sec": 0.20},
                {"clip_id": "c_str", "source_node_id": r_str_c, "start_beat": 112.0, "lane_id": "lane_strings", "channel": "strings", "fade_in_sec": 0.75},
                {"clip_id": "c_pno", "source_node_id": r_pno_c, "start_beat": 112.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "c_gtr", "source_node_id": r_gtr_a, "start_beat": 112.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "c_bas", "source_node_id": r_bas_a, "start_beat": 112.0, "lane_id": "lane_bass", "channel": "bass"},
                # Outro (Bars 40..46 = beats 160..184): Solo Cello + Piano + Luminous D-major Strings Fade
                {"clip_id": "o_cel", "source_node_id": r_cel_out, "start_beat": 160.0, "lane_id": "lane_cello", "channel": "cello", "fade_out_sec": 2.4},
                {"clip_id": "o_pno", "source_node_id": r_pno_out, "start_beat": 160.0, "lane_id": "lane_piano", "channel": "piano", "fade_out_sec": 2.4},
                {"clip_id": "o_str", "source_node_id": r_str_out, "start_beat": 160.0, "lane_id": "lane_strings", "channel": "strings", "fade_out_sec": 2.8},
            ],
            "automations": [
                {"auto_id": "auto_out", "curve_node_id": "curve_outro", "channel": "master", "param": "gain_db", "start_beat": 168.0, "duration_beats": 16.0, "lane_id": "lane_auto"},
            ],
        },
        node_id="track_song",
        name="Revontulten Kammari (2:00)",
        metadata={"active": True},
    )

    master_wav: str | None = None
    if bounce:
        print("[kammari] Bouncing full 2:00 Nordic Chamber Master...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "revontulten_kammari.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)

    if eng_id == "stem_synth":
        engines["stem_synth"].close()  # type: ignore[attr-defined]

    g._undo_stack.clear()
    g._redo_stack.clear()
    g.save_json(out_dir / "studio.json")
    return {
        "project_dir": str(out_dir),
        "duration_sec": round(TOTAL_BARS * 4 * 60.0 / float(BPM), 2),
        "node_count": len(g.nodes()),
        "master_wav": master_wav,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate 'Revontulten Kammari' (2:00 Nordic Chamber Instrumental, 100% Stem Synth 2.0).")
    ap.add_argument("project_dir", type=Path)
    ap.add_argument("--instruments", choices=("guide", "stem_synth"), default="stem_synth")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()

    res = build_revontulten_kammari(args.project_dir, instruments_mode=args.instruments, bounce=args.bounce)
    print(f"\nGenerated 'Revontulten Kammari' ({res['duration_sec']}s, {res['node_count']} DAG nodes):")
    print(f"  Project: {res['project_dir']}")
    if res["master_wav"]:
        print(f"  Master:  {res['master_wav']}")
    print(f"  Launch:  python3 -m ui --project {res['project_dir']} --port 8787")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
