#!/usr/bin/env python3
"""Generate *"Skies (Symphonic)"* — built directly from Henri's hand-ported `/home/henri/super-studio-projects/skies`!

Preserves Henri's EXACT 32-bar Violin melody (`phrase_0019`), `VIntro Pad` (`phrase_0025`),
`Verse Pad` (`phrase_0029`), `Arp base` (`phrase_0031`), and `phrase.arpeggiate` piano arpeggios
verbatim at 98 BPM (C major with Lydian F#5 shimmer), expanded into a 56-bar (~2:17) widescreen
Nordic Sky / Studio Ghibli symphonic arrangement featuring:
  - `stem_synth_v1` Solo Violin (with subtle vibrato/swell Note Shells), Acoustic Piano Arps,
    Warm Synth Pad, Orchestral Strings, Weeping Solo Cello, High Sky Woodwind, and Warm Sky Bass
  - `wasm_synth` Physical-Modeling Gestate Cartridges (`WRK-030`):
      * `gestate_membrane_v1` — Cathedral Orchestral Timpani (`C2 -> B1 -> C2 -> D2`)
      * `gestate_cymbal_plate_v1` — Physical B20 Bronze Cymbal swells & shimmering crashes
      * `gestate_bronze_bell_v1` — Shimmering Beating Bronze Sky Bells
      * `gestate_marimba_v1` — Warm Rosewood Marimba sky-droplets
  - Dedicated per-instrument studio mixing (panned stereo stage + Sky Hall reverb + latched outro fade).

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/generate_skies.py /home/henri/super-studio-projects/skies_symphonic --render --bounce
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
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("98")
KEY = "C major"
ORIG_SKIES_JSON = Path("/home/henri/super-studio-projects/skies/studio.json")


def _load_henri_skies_phrases(src_json: Path = ORIG_SKIES_JSON) -> dict[str, list[dict[str, Any]]]:
    """Load Henri's exact hand-ported notes from `/home/henri/super-studio-projects/skies/studio.json`."""
    g0 = ProvenanceGraph.load_json(src_json)
    out: dict[str, list[dict[str, Any]]] = {}
    for pid, key in (
        ("phrase_0019", "violin_32"),
        ("phrase_0025", "vintro_pad"),
        ("phrase_0029", "verse_pad"),
        ("phrase_0031", "arp_base"),
    ):
        notes = []
        for nt in g0.get(pid).payload.get("notes") or ():
            notes.append({
                "start_beat": float(Decimal(str(nt["start_beat"]))),
                "dur_beats": float(Decimal(str(nt["dur_beats"]))),
                "pitch": int(nt["pitch"]),
                "velocity": int(nt.get("velocity", 96)),
            })
        out[key] = notes
    return out


def _add_violin_shells(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep Henri's exact pitches/rhythms untouched while adding gentle singing vibrato/swell on held notes."""
    out: list[dict[str, Any]] = []
    for nt in notes:
        c = dict(nt)
        dur = float(c["dur_beats"])
        if dur >= 5.0:
            c["shells"] = [
                {"type": "swell", "peak_pos": 0.48, "min_gain": 0.62},
                {"type": "vibrato", "depth_cents": 26.0, "rate_hz": 5.3, "delay_frac": 0.22},
            ]
        elif dur >= 3.0:
            c["shells"] = [
                {"type": "vibrato", "depth_cents": 22.0, "rate_hz": 5.1, "delay_frac": 0.28},
            ]
        out.append(c)
    return out


def _slice_phrase(notes: list[dict[str, Any]], start_beat: float, end_beat: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for nt in notes:
        sb = float(nt["start_beat"])
        if start_beat <= sb < end_beat:
            c = dict(nt)
            c["start_beat"] = round(sb - start_beat, 4)
            c["dur_beats"] = min(float(nt["dur_beats"]), round(end_beat - sb, 4))
            out.append(c)
    return out


# ── Symphonic Counter-Lines Locked 100% to Henri's `C -> G/B -> F/C -> Dm` Progression ──

def _sky_bass_8bar() -> list[dict[str, Any]]:
    """Warm grounded bass mirroring Henri's hypnotic `C2 -> B1 -> C2 -> D2` pedal motion."""
    return [
        {"start_beat": 0.0, "dur_beats": 7.8, "pitch": 36, "velocity": 92},   # C2
        {"start_beat": 8.0, "dur_beats": 7.8, "pitch": 35, "velocity": 88},   # B1 (G/B!)
        {"start_beat": 16.0, "dur_beats": 7.8, "pitch": 36, "velocity": 90},  # C2 (F/C floating pedal!)
        {"start_beat": 24.0, "dur_beats": 7.8, "pitch": 38, "velocity": 94},  # D2 (Dm)
    ]


def _sky_bass_climax_8bar() -> list[dict[str, Any]]:
    """Fuller pulsing symphonic bass for the Soaring Flight & Finale sections."""
    roots = [(0.0, 36, 43), (8.0, 35, 43), (16.0, 36, 41), (24.0, 38, 45)]
    out: list[dict[str, Any]] = []
    for sb, r, fifth in roots:
        out.append({"start_beat": sb, "dur_beats": 3.8, "pitch": r, "velocity": 98})
        out.append({"start_beat": sb + 4.0, "dur_beats": 2.8, "pitch": r, "velocity": 90})
        out.append({"start_beat": sb + 7.0, "dur_beats": 0.9, "pitch": fifth, "velocity": 84})
    return out


def _sky_strings_8bar() -> list[dict[str, Any]]:
    """Wide luminous Studio Ghibli orchestral string swells over `C -> G/B -> F/C -> Dm9`."""
    chords = [
        (0.0, [48, 55, 64, 67, 72]),    # C
        (8.0, [47, 55, 62, 67, 71]),    # G/B
        (16.0, [48, 57, 65, 69, 72]),   # F/C
        (24.0, [50, 57, 65, 69, 76]),   # Dm9
    ]
    out: list[dict[str, Any]] = []
    for sb, ch in chords:
        for p in ch:
            out.append({
                "start_beat": sb, "dur_beats": 7.85, "pitch": p, "velocity": 80,
                "shells": [{"type": "swell", "peak_pos": 0.58, "min_gain": 0.52}],
            })
    return out


def _cello_lift_8bar() -> list[dict[str, Any]]:
    """Warm singing Solo Cello counter-line answering Henri's Violin in bars 9..16."""
    line = [
        (0.0, 4.0, 48), (4.0, 4.0, 52),     # C3 -> E3
        (8.0, 4.0, 50), (12.0, 4.0, 55),    # D3 -> G3
        (16.0, 4.0, 53), (20.0, 4.0, 57),   # F3 -> A3
        (24.0, 4.0, 53), (28.0, 3.8, 50),   # F3 -> D3
    ]
    out: list[dict[str, Any]] = []
    for sb, db, p in line:
        out.append({
            "start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 86,
            "shells": [
                {"type": "swell", "peak_pos": 0.55, "min_gain": 0.50},
                {"type": "vibrato", "depth_cents": 24.0, "rate_hz": 5.0, "delay_frac": 0.25},
            ],
        })
    return out


def _cello_flight_16bar() -> list[dict[str, Any]]:
    """Expressive soaring Solo Cello counter-melody beneath Henri's high `A5 / F#5` flight theme (16 bars)."""
    line = [
        # Bars 1..8
        (0.0, 4.0, 55), (4.0, 4.0, 60),     # G3 -> C4
        (8.0, 6.0, 59), (14.0, 2.0, 54),    # B3 -> F#3 (echoing Henri's Lydian F#5!)
        (16.0, 4.0, 53), (20.0, 4.0, 57),   # F3 -> A3
        (24.0, 4.0, 60), (28.0, 3.8, 57),   # C4 -> A3
        # Bars 9..16
        (32.0, 4.0, 60), (36.0, 4.0, 64),   # C4 -> E4
        (40.0, 6.0, 62), (46.0, 2.0, 59),   # D4 -> B3
        (48.0, 4.0, 57), (52.0, 4.0, 60),   # A3 -> C4
        (56.0, 7.8, 57),                    # A3 long resolve
    ]
    out: list[dict[str, Any]] = []
    for idx, (sb, db, p) in enumerate(line):
        nt: dict[str, Any] = {
            "start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 90,
            "shells": [
                {"type": "swell", "peak_pos": 0.52, "min_gain": 0.55},
                {"type": "vibrato", "depth_cents": 28.0, "rate_hz": 5.2, "delay_frac": 0.22},
            ],
        }
        if idx in (1, 8):
            nt["shells"].insert(0, {"type": "slide", "in_st": -2.0, "in_beats": 0.35, "out_st": 0.0, "out_beats": 0.15, "curve": "smooth"})
        out.append(nt)
    return out


def _cello_bridge_8bar(violin_intro_8bar: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Breathing Horizon Bridge: Henri's exact intro violin motif transferred warmly an octave lower to Solo Cello!"""
    out: list[dict[str, Any]] = []
    for nt in violin_intro_8bar:
        c = dict(nt)
        c["pitch"] = int(nt["pitch"]) - 12
        c["velocity"] = 88
        if float(c["dur_beats"]) >= 3.0:
            c["shells"] = [
                {"type": "swell", "peak_pos": 0.5, "min_gain": 0.55},
                {"type": "vibrato", "depth_cents": 26.0, "rate_hz": 5.0, "delay_frac": 0.22},
            ]
        out.append(c)
    return out


def _flute_echo_8bar() -> list[dict[str, Any]]:
    """Airy high Nordic sky woodwind answering the Solo Cello during the Bridge & Finale."""
    line = [
        (4.0, 4.0, 79),                     # G5 floating over C
        (12.0, 3.8, 74),                    # D5 over G/B
        (20.0, 4.0, 81),                    # A5 over F/C
        (26.0, 2.0, 79), (28.0, 3.8, 76),   # G5 -> E5 over Dm9
    ]
    return [
        {
            "start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 82,
            "shells": [
                {"type": "swell", "peak_pos": 0.55, "min_gain": 0.42},
                {"type": "vibrato", "depth_cents": 20.0, "rate_hz": 5.4, "delay_frac": 0.3},
            ],
        }
        for sb, db, p in line
    ]


def _sky_bells_8bar() -> list[dict[str, Any]]:
    """Luminous Modal Bronze Sky Bells (`gestate_bronze_bell_v1`) marking harmonic horizons."""
    return [
        {"start_beat": 0.0, "dur_beats": 4.0, "pitch": 64, "velocity": 78},   # E4 shimmer on C
        {"start_beat": 8.0, "dur_beats": 4.0, "pitch": 67, "velocity": 74},   # G4 on G/B
        {"start_beat": 16.0, "dur_beats": 4.0, "pitch": 69, "velocity": 80},  # A4 on F/C
        {"start_beat": 24.0, "dur_beats": 4.0, "pitch": 65, "velocity": 76},  # F4 on Dm
    ]


def _sky_marimba_8bar() -> list[dict[str, Any]]:
    """Gentle syncopated Rosewood Marimba droplets (`gestate_marimba_v1`) interlocking with Piano Arp."""
    chords = [
        (0.0, [60, 64, 67, 72]),
        (8.0, [59, 62, 67, 71]),
        (16.0, [60, 65, 69, 72]),
        (24.0, [62, 65, 69, 74]),
    ]
    out: list[dict[str, Any]] = []
    pattern = (0.0, 1.5, 3.0, 4.5, 6.0, 7.0)
    for sb, ch in chords:
        for idx, off in enumerate(pattern):
            out.append({
                "start_beat": sb + off,
                "dur_beats": 0.5,
                "pitch": ch[idx % len(ch)],
                "velocity": 78 if idx % 2 == 0 else 64,
            })
    return out


def _sky_timpani_8bar(intense: bool = False) -> list[dict[str, Any]]:
    """Orchestral Timpani (`gestate_membrane_v1`) locked to `C2 -> B1 -> C2 -> D2` with soaring rolls."""
    roots = [(0.0, 36), (8.0, 35), (16.0, 36), (24.0, 38)]
    out: list[dict[str, Any]] = []
    for idx, (sb, r) in enumerate(roots):
        out.append({"start_beat": sb, "dur_beats": 2.0, "pitch": r, "velocity": 112 if intense else 94})
        if intense:
            out.append({"start_beat": sb + 4.0, "dur_beats": 1.5, "pitch": r, "velocity": 96})
            out.append({"start_beat": sb + 6.0, "dur_beats": 1.0, "pitch": r, "velocity": 100})
        if idx == 3:
            # Majestic orchestral timpani crescendo roll on D2 -> C2!
            roll = ((6.0, 76), (6.5, 84), (7.0, 94), (7.25, 102), (7.5, 110), (7.75, 118)) if intense else ((6.5, 76), (7.0, 86), (7.5, 96))
            for off, v in roll:
                out.append({"start_beat": sb + off, "dur_beats": 0.25, "pitch": 38, "velocity": v})
    return out


def _sky_cymbals_8bar(intense: bool = False) -> list[dict[str, Any]]:
    """Physical B20 Bronze Cymbal swells & shimmering hits (`gestate_cymbal_plate_v1`) — airy, never harsh!"""
    out: list[dict[str, Any]] = [
        {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 49, "velocity": 106 if intense else 86},
        {"start_beat": 16.0, "dur_beats": 1.0, "pitch": 49, "velocity": 112 if intense else 90},
    ]
    if intense:
        out.append({"start_beat": 8.0, "dur_beats": 0.5, "pitch": 51, "velocity": 78})
        out.append({"start_beat": 24.0, "dur_beats": 0.5, "pitch": 57, "velocity": 102})
        # Subtle glassy ride shimmer every 2 beats
        for b in range(0, 32, 2):
            if b not in (0, 8, 16, 24):
                out.append({"start_beat": float(b), "dur_beats": 0.25, "pitch": 51, "velocity": 62})
    return out


def _outro_pad_8bar() -> list[dict[str, Any]]:
    """Peaceful 8-bar resolution ending on luminous sustained C major."""
    return [
        {"start_beat": 0.0, "dur_beats": 8.0, "pitch": 48, "velocity": 82},
        {"start_beat": 0.0, "dur_beats": 8.0, "pitch": 55, "velocity": 80},
        {"start_beat": 0.0, "dur_beats": 8.0, "pitch": 64, "velocity": 82},
        {"start_beat": 8.0, "dur_beats": 8.0, "pitch": 47, "velocity": 76},
        {"start_beat": 8.0, "dur_beats": 8.0, "pitch": 55, "velocity": 76},
        {"start_beat": 8.0, "dur_beats": 8.0, "pitch": 62, "velocity": 76},
        {"start_beat": 16.0, "dur_beats": 15.8, "pitch": 48, "velocity": 78},
        {"start_beat": 16.0, "dur_beats": 15.8, "pitch": 55, "velocity": 76},
        {"start_beat": 16.0, "dur_beats": 15.8, "pitch": 64, "velocity": 78},
        {"start_beat": 16.0, "dur_beats": 15.8, "pitch": 72, "velocity": 74},
    ]


def build_skies(
    out_dir: Path,
    *,
    render: bool = True,
    bounce: bool = True,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    src = _load_henri_skies_phrases()

    g = ProvenanceGraph()
    bpm_n = g.create_node("decimal", {"value": BPM, "unit": "bpm"}, node_id="tag_bpm", name="Tempo (BPM)")
    key_n = g.create_node("text", {"value": KEY, "language": "", "role": "key"}, node_id="tag_key", name="Song Key")
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)

    eng_inst = "stem_synth" if render else "guide_synth"
    eng_wasm = "wasm_synth" if render else "guide_synth"

    def mk_stem_voice(vid: str, name: str, inst_cls: str, tail: float = 2.0) -> str:
        g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": f"lush cinematic studio {inst_cls.replace('_', ' ')}",
                "engine_id": eng_inst,
                "model_ref": "stem_synth_v1" if render else "default",
                "default_params": {"instrument": inst_cls, "steps": 24, "guidance_scale": 2.0, "tail_sec": tail},
            },
            node_id=vid,
            name=name,
        )
        return vid

    v_violin = mk_stem_voice("v_violin", "Sky Solo Violin", "violin", tail=2.2)
    v_piano = mk_stem_voice("v_piano", "Sparkling Piano Arp", "piano", tail=2.0)
    v_pad = mk_stem_voice("v_pad", "Cloud Synth Pad", "synth_pad", tail=2.6)
    v_strings = mk_stem_voice("v_strings", "Nordic Sky Strings", "strings", tail=2.6)
    v_cello = mk_stem_voice("v_cello", "Warm Solo Cello", "cello", tail=2.2)
    v_flute = mk_stem_voice("v_flute", "Sky Woodwind", "woodwind", tail=1.8)
    v_bass = mk_stem_voice("v_bass", "Deep Sky Bass", "bass", tail=1.6)

    def mk_wasm_voice(vid: str, name: str, cart_id: str, knobs: dict[str, float]) -> str:
        g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": "",
                "engine_id": eng_wasm,
                "model_ref": cart_id if render else "default",
                "default_params": {"knobs": knobs} if render else {},
            },
            node_id=vid,
            name=name,
        )
        return vid

    v_timpani = mk_wasm_voice("v_timpani", "Sky Timpani (WASM)", "gestate_membrane_v1", {"kettle_tune": 0.90, "skin_decay": 0.78, "stick_snap": 0.36, "room_mix": 0.30})
    v_cymbals = mk_wasm_voice("v_cymbals", "B20 Sky Cymbals (WASM)", "gestate_cymbal_plate_v1", {"plate_bright": 0.62, "turbulence": 0.56, "decay": 0.78})
    v_bells = mk_wasm_voice("v_bells", "Sky Bronze Bells (WASM)", "gestate_bronze_bell_v1", {"shimmer": 0.60, "decay": 0.68, "strike_bright": 0.44, "room_mix": 0.38})
    v_marimba = mk_wasm_voice("v_marimba", "Sky Marimba (WASM)", "gestate_marimba_v1", {"material": 0.14, "mallet_hard": 0.32, "decay": 0.58, "room_mix": 0.30})

    def mk_ph(pid: str, name: str, bars: int, notes: list[dict[str, Any]]) -> str:
        g.create_node("phrase", {"name": name, "length_bars": bars, "notes": notes}, node_id=pid, name=name)
        return pid

    # Henri's exact phrases + expressive Note Shells on Violin
    v_all = _add_violin_shells(src["violin_32"])
    v_intro_8 = _slice_phrase(v_all, 0.0, 32.0)
    v_flight_16 = _slice_phrase(v_all, 64.0, 128.0)
    v_finale_8 = _slice_phrase(v_all, 96.0, 128.0)

    p_v_full = mk_ph("p_violin_32", "Henri Violin Theme (32b)", 32, v_all)
    p_v_intro = mk_ph("p_violin_intro", "Henri Violin Intro (8b)", 8, v_intro_8)
    p_v_finale = mk_ph("p_violin_finale", "Henri Violin Finale (8b)", 8, v_finale_8)
    p_vintro_pad = mk_ph("p_vintro_pad", "VIntro Pad (8b)", 8, src["vintro_pad"])
    p_verse_pad = mk_ph("p_verse_pad", "Verse Pad (8b)", 8, src["verse_pad"])
    p_arp_base = mk_ph("p_arp_base", "Arp Base (8b)", 8, src["arp_base"])
    p_outro_pad = mk_ph("p_outro_pad", "Cloud-Fade Outro Pad (8b)", 8, _outro_pad_8bar())

    engines: dict[str, AudioEngine] = {"guide_synth": GuideSynthEngine()}
    if render:
        engines["stem_synth"] = StemSynthEngine()
        engines["wasm_synth"] = WasmSynthEngine()
    runner = StudioRunner(AudioBlobStore(out_dir / "audio"), engines=engines)

    # Derive Henri's exact 16th-note up-arpeggios procedurally via Provenance DAG (now with BUG-037 clean names!)
    p_arp_intro = runner.derive_phrase_arpeggiate(g, p_vintro_pad, pattern="up", rate_beats=0.25, gate=0.85).id
    p_arp_verse = runner.derive_phrase_arpeggiate(g, p_arp_base, pattern="up", rate_beats=0.25, gate=0.85).id

    p_bass_soft = mk_ph("p_bass_soft", "Sky Bass Intro (8b)", 8, _sky_bass_8bar())
    p_bass_big = mk_ph("p_bass_big", "Sky Bass Flight (8b)", 8, _sky_bass_climax_8bar())
    p_strings = mk_ph("p_strings", "Nordic Sky Strings (8b)", 8, _sky_strings_8bar())
    p_cello_lift = mk_ph("p_cello_lift", "Cello Lift Counter (8b)", 8, _cello_lift_8bar())
    p_cello_flt = mk_ph("p_cello_flight", "Cello Flight Counter (16b)", 16, _cello_flight_16bar())
    p_cello_br = mk_ph("p_cello_bridge", "Cello Bridge Theme (8b)", 8, _cello_bridge_8bar(v_intro_8))
    p_flute = mk_ph("p_flute", "Sky Woodwind Echo (8b)", 8, _flute_echo_8bar())
    p_bells = mk_ph("p_bells", "Sky Bronze Bells (8b)", 8, _sky_bells_8bar())
    p_marimba = mk_ph("p_marimba", "Sky Marimba Droplets (8b)", 8, _sky_marimba_8bar())
    p_timp_soft = mk_ph("p_timp_soft", "Sky Timpani Pulse (8b)", 8, _sky_timpani_8bar(intense=False))
    p_timp_big = mk_ph("p_timp_big", "Sky Timpani Finale (8b)", 8, _sky_timpani_8bar(intense=True))
    p_cym_soft = mk_ph("p_cym_soft", "B20 Cymbals Swell (8b)", 8, _sky_cymbals_8bar(intense=False))
    p_cym_big = mk_ph("p_cym_big", "B20 Cymbals Finale (8b)", 8, _sky_cymbals_8bar(intense=True))

    def r_stem(pid: str, vid: str, seed: int) -> str:
        ex = runner.render_realization(g, pid, vid, engine_id=eng_inst, seed=seed)
        m = ex.node.payload.get("metrics") or {}
        print(f"  [{eng_inst}] {ex.node.label}: oct={m.get('oct_fold')}", flush=True)
        return ex.node.id

    def r_wasm(pid: str, vid: str, seed: int) -> str:
        ex = runner.render_realization(g, pid, vid, engine_id=eng_wasm, seed=seed)
        print(f"  [{eng_wasm}] {ex.node.label}", flush=True)
        return ex.node.id

    print("[skies] Rendering stem_synth orchestral layers...", flush=True)
    r_v_full = r_stem(p_v_full, v_violin, 101)
    r_v_intro = r_stem(p_v_intro, v_violin, 102)
    r_v_finale = r_stem(p_v_finale, v_violin, 103)

    r_arp_in = r_stem(p_arp_intro, v_piano, 201)
    r_arp_vs = r_stem(p_arp_verse, v_piano, 202)

    r_pad_in = r_stem(p_vintro_pad, v_pad, 301)
    r_pad_vs = r_stem(p_verse_pad, v_pad, 302)
    r_pad_out = r_stem(p_outro_pad, v_pad, 303)

    r_str = r_stem(p_strings, v_strings, 401)
    r_c_lift = r_stem(p_cello_lift, v_cello, 501)
    r_c_flt = r_stem(p_cello_flt, v_cello, 502)
    r_c_br = r_stem(p_cello_br, v_cello, 503)
    r_flute = r_stem(p_flute, v_flute, 601)
    r_b_soft = r_stem(p_bass_soft, v_bass, 701)
    r_b_big = r_stem(p_bass_big, v_bass, 702)
    if render:
        engines["stem_synth"].close()  # type: ignore[attr-defined]

    print("[skies] Rendering physical-modeling Gestate WASM percussion & bells...", flush=True)
    r_bells = r_wasm(p_bells, v_bells, 801)
    r_marimba = r_wasm(p_marimba, v_marimba, 802)
    r_timp_s = r_wasm(p_timp_soft, v_timpani, 803)
    r_timp_b = r_wasm(p_timp_big, v_timpani, 804)
    r_cym_s = r_wasm(p_cym_soft, v_cymbals, 805)
    r_cym_b = r_wasm(p_cym_big, v_cymbals, 806)
    if render:
        engines["wasm_synth"].close()  # type: ignore[attr-defined]

    # ── Widescreen Sky Studio Mixer (Dedicated panned channels + Sky Hall reverb!) ──
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, label=lbl).id

    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Sky Hall",
            "channel_key": "hall",
            "gain_node_id": _dec(-1.5, "dB", "Sky Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Sky Hall Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 200},
                    {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 2.8},
                ],
                "studio_room_send",
                "Sky Hall FX",
            ),
        },
        node_id="ch_hall",
        name="Sky Hall",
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

    ch_violin = mk_ch("ch_violin", "violin", "Solo Violin", 1.8, 0.14, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 160},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 0.8, "high_db": 1.6},
        {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 2.5, "attack_ms": 14.0, "release_ms": 160.0},
    ])
    ch_piano = mk_ch("ch_piano", "piano", "Piano Arp", -2.2, -0.26, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 110},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -0.5, "high_db": 1.4},
    ])
    ch_pad = mk_ch("ch_pad", "pad", "Cloud Synth Pad", -5.2, 0.0, 0.38, [
        {"type": "hpf", "enabled": True, "freq_hz": 140},
        {"type": "eq3", "enabled": True, "low_db": -3.0, "mid_db": -2.0, "high_db": 0.5},
        {"type": "chorus", "enabled": True, "rate_hz": 0.32, "depth_ms": 5.5, "wet": 0.28},
    ])
    ch_strings = mk_ch("ch_strings", "strings", "Sky Strings", -3.4, 0.0, 0.42, [
        {"type": "hpf", "enabled": True, "freq_hz": 140},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -1.2, "high_db": 1.2},
        {"type": "chorus", "enabled": True, "rate_hz": 0.35, "depth_ms": 4.8, "wet": 0.22},
    ])
    ch_cello = mk_ch("ch_cello", "cello", "Solo Cello", -1.2, -0.20, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 80},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 0.6, "high_db": 1.2},
    ])
    ch_flute = mk_ch("ch_flute", "flute", "Sky Woodwind", -2.4, 0.28, 0.40, [
        {"type": "hpf", "enabled": True, "freq_hz": 220},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.4, "high_db": 1.6},
    ])
    ch_bass = mk_ch("ch_bass", "bass", "Deep Sky Bass", -1.8, 0.0, 0.06, [dict(m) for m in FX_ROLE_PRESETS["bass"]], preset="bass")
    ch_bells = mk_ch("ch_bells", "bells", "Bronze Sky Bells", -7.5, 0.34, 0.45, [
        {"type": "hpf", "enabled": True, "freq_hz": 280},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -1.0, "high_db": 1.0},
    ])
    ch_marimba = mk_ch("ch_marimba", "marimba", "Sky Marimba", -6.0, -0.34, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 160},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 0.0, "high_db": 0.8},
    ])
    ch_timpani = mk_ch("ch_timpani", "timpani", "Sky Timpani", -4.0, -0.10, 0.44, [
        {"type": "hpf", "enabled": True, "freq_hz": 40},
        {"type": "eq3", "enabled": True, "low_db": 1.2, "mid_db": -2.0, "high_db": -0.5},
    ])
    ch_cymbals = mk_ch("ch_cymbals", "cymbals", "B20 Sky Cymbals", -8.0, 0.12, 0.46, [
        {"type": "hpf", "enabled": True, "freq_hz": 420},
        {"type": "eq3", "enabled": True, "low_db": -2.5, "mid_db": -1.0, "high_db": 1.2},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Skies Symphonic Master",
            "channel_ids": [ch_violin, ch_cello, ch_flute, ch_piano, ch_strings, ch_pad, ch_bass, ch_bells, ch_marimba, ch_timpani, ch_cymbals, ch_hall],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-14.0, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx([{"type": "limiter", "enabled": True, "ceiling_db": -1.0}], "master", "Master Limiter"),
        },
        node_id="mix_master",
        name="Skies Symphonic Master",
    )

    g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": 0.0, "value": 0.0, "interp": "linear"},
                {"beat": 14.0, "value": -2.5, "interp": "linear"},
                {"beat": 26.0, "value": -12.0, "interp": "linear"},
                {"beat": 32.0, "value": -34.0, "interp": "linear"},
            ],
        },
        node_id="curve_outro",
        name="Sky Cloud-Fade Outro",
    )

    # ── 56-Bar Cinematic Arrangement (224 beats ≈ 2:17 @ 98 BPM) ──
    g.create_node(
        "track",
        {
            "name": "Skies (Symphonic Arrangement)",
            "length_bars": 56,
            "lanes": [
                {"lane_id": "lane_violin", "label": "Solo Violin", "default_channel": "violin"},
                {"lane_id": "lane_flute", "label": "Sky Woodwind", "default_channel": "flute"},
                {"lane_id": "lane_cello", "label": "Solo Cello", "default_channel": "cello"},
                {"lane_id": "lane_piano", "label": "Piano Arp", "default_channel": "piano"},
                {"lane_id": "lane_strings", "label": "Sky Strings", "default_channel": "strings"},
                {"lane_id": "lane_pad", "label": "Cloud Synth Pad", "default_channel": "pad"},
                {"lane_id": "lane_bass", "label": "Deep Sky Bass", "default_channel": "bass"},
                {"lane_id": "lane_bells", "label": "Bronze Sky Bells", "default_channel": "bells"},
                {"lane_id": "lane_marimba", "label": "Sky Marimba", "default_channel": "marimba"},
                {"lane_id": "lane_timpani", "label": "Sky Timpani", "default_channel": "timpani"},
                {"lane_id": "lane_cymbals", "label": "B20 Sky Cymbals", "default_channel": "cymbals"},
                {"lane_id": "lane_auto", "label": "Master Automation", "default_channel": "master"},
            ],
            "clips": [
                # === ACT I..III (Beats 0..128): Henri's EXACT 32-bar Violin + evolving sky orchestra! ===
                {"clip_id": "v_main", "source_node_id": r_v_full, "start_beat": 0.0, "lane_id": "lane_violin", "channel": "violin"},
                # Act I: Bars 1..8 (beats 0..32) — Clouds Gathering
                {"clip_id": "a1_pad", "source_node_id": r_pad_in, "start_beat": 0.0, "lane_id": "lane_pad", "channel": "pad", "fade_in_sec": 0.6},
                {"clip_id": "a1_bass", "source_node_id": r_b_soft, "start_beat": 0.0, "lane_id": "lane_bass", "channel": "bass", "fade_in_sec": 0.6},
                {"clip_id": "a1_bell", "source_node_id": r_bells, "start_beat": 0.0, "lane_id": "lane_bells", "channel": "bells"},
                # Act II: Bars 9..16 (beats 32..64) — Taking Flight
                {"clip_id": "a2_pad", "source_node_id": r_pad_in, "start_beat": 32.0, "lane_id": "lane_pad", "channel": "pad"},
                {"clip_id": "a2_arp", "source_node_id": r_arp_in, "start_beat": 32.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "a2_bass", "source_node_id": r_b_soft, "start_beat": 32.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "a2_cel", "source_node_id": r_c_lift, "start_beat": 32.0, "lane_id": "lane_cello", "channel": "cello", "fade_in_sec": 0.4},
                {"clip_id": "a2_mar", "source_node_id": r_marimba, "start_beat": 32.0, "lane_id": "lane_marimba", "channel": "marimba"},
                # Act III: Bars 17..32 (beats 64..128) — Above the Clouds (Henri's Soaring F#5 / A5 Flight!)
                {"clip_id": "a3_pad1", "source_node_id": r_pad_vs, "start_beat": 64.0, "lane_id": "lane_pad", "channel": "pad"},
                {"clip_id": "a3_pad2", "source_node_id": r_pad_vs, "start_beat": 96.0, "lane_id": "lane_pad", "channel": "pad"},
                {"clip_id": "a3_arp1", "source_node_id": r_arp_vs, "start_beat": 64.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "a3_arp2", "source_node_id": r_arp_vs, "start_beat": 96.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "a3_str1", "source_node_id": r_str, "start_beat": 64.0, "lane_id": "lane_strings", "channel": "strings", "fade_in_sec": 0.6},
                {"clip_id": "a3_str2", "source_node_id": r_str, "start_beat": 96.0, "lane_id": "lane_strings", "channel": "strings"},
                {"clip_id": "a3_cel", "source_node_id": r_c_flt, "start_beat": 64.0, "lane_id": "lane_cello", "channel": "cello"},
                {"clip_id": "a3_b1", "source_node_id": r_b_big, "start_beat": 64.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "a3_b2", "source_node_id": r_b_big, "start_beat": 96.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "a3_t1", "source_node_id": r_timp_s, "start_beat": 64.0, "lane_id": "lane_timpani", "channel": "timpani"},
                {"clip_id": "a3_t2", "source_node_id": r_timp_b, "start_beat": 96.0, "lane_id": "lane_timpani", "channel": "timpani"},
                {"clip_id": "a3_cy1", "source_node_id": r_cym_s, "start_beat": 64.0, "lane_id": "lane_cymbals", "channel": "cymbals"},
                {"clip_id": "a3_cy2", "source_node_id": r_cym_s, "start_beat": 96.0, "lane_id": "lane_cymbals", "channel": "cymbals"},
                # === ACT IV: Bars 33..40 (beats 128..160) — Weightless Horizon Bridge (Quiet contrast!) ===
                {"clip_id": "a4_pad", "source_node_id": r_pad_in, "start_beat": 128.0, "lane_id": "lane_pad", "channel": "pad"},
                {"clip_id": "a4_cel", "source_node_id": r_c_br, "start_beat": 128.0, "lane_id": "lane_cello", "channel": "cello"},
                {"clip_id": "a4_fl", "source_node_id": r_flute, "start_beat": 128.0, "lane_id": "lane_flute", "channel": "flute"},
                {"clip_id": "a4_bell", "source_node_id": r_bells, "start_beat": 128.0, "lane_id": "lane_bells", "channel": "bells"},
                {"clip_id": "a4_mar", "source_node_id": r_marimba, "start_beat": 128.0, "lane_id": "lane_marimba", "channel": "marimba"},
                {"clip_id": "a4_bass", "source_node_id": r_b_soft, "start_beat": 128.0, "lane_id": "lane_bass", "channel": "bass"},
                # === ACT V: Bars 41..48 (beats 160..192) — Grand Sky Finale ===
                {"clip_id": "a5_v", "source_node_id": r_v_finale, "start_beat": 160.0, "lane_id": "lane_violin", "channel": "violin"},
                {"clip_id": "a5_fl", "source_node_id": r_flute, "start_beat": 160.0, "lane_id": "lane_flute", "channel": "flute"},
                {"clip_id": "a5_pad", "source_node_id": r_pad_vs, "start_beat": 160.0, "lane_id": "lane_pad", "channel": "pad"},
                {"clip_id": "a5_arp", "source_node_id": r_arp_vs, "start_beat": 160.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "a5_str", "source_node_id": r_str, "start_beat": 160.0, "lane_id": "lane_strings", "channel": "strings"},
                {"clip_id": "a5_cel", "source_node_id": r_c_lift, "start_beat": 160.0, "lane_id": "lane_cello", "channel": "cello"},
                {"clip_id": "a5_bass", "source_node_id": r_b_big, "start_beat": 160.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "a5_bell", "source_node_id": r_bells, "start_beat": 160.0, "lane_id": "lane_bells", "channel": "bells"},
                {"clip_id": "a5_timp", "source_node_id": r_timp_b, "start_beat": 160.0, "lane_id": "lane_timpani", "channel": "timpani"},
                {"clip_id": "a5_cym", "source_node_id": r_cym_b, "start_beat": 160.0, "lane_id": "lane_cymbals", "channel": "cymbals"},
                # === OUTRO: Bars 49..56 (beats 192..224) — Peaceful Cloud-Fade ===
                {"clip_id": "out_v", "source_node_id": r_v_intro, "start_beat": 192.0, "lane_id": "lane_violin", "channel": "violin", "fade_out_sec": 3.0},
                {"clip_id": "out_pad", "source_node_id": r_pad_out, "start_beat": 192.0, "lane_id": "lane_pad", "channel": "pad", "fade_out_sec": 3.5},
                {"clip_id": "out_bell", "source_node_id": r_bells, "start_beat": 192.0, "lane_id": "lane_bells", "channel": "bells", "fade_out_sec": 3.0},
            ],
            "automations": [
                {"auto_id": "auto_out", "curve_node_id": "curve_outro", "channel": "master", "param": "gain_db", "start_beat": 192.0, "duration_beats": 32.0, "lane_id": "lane_auto"},
            ],
        },
        node_id="track_song",
        name="Skies (Symphonic Arrangement)",
        metadata={"active": True},
    )

    master_wav: str | None = None
    if bounce:
        print("[skies] Bouncing Skies Symphonic Master...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "skies_symphonic.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)
        print(f"[skies] Saved master WAV: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB)", flush=True)

    g.save_json(out_dir / "studio.json")
    print(f"[skies] Saved project: {out_dir / 'studio.json'} ({len(g.nodes())} nodes)", flush=True)
    return {"studio_json": str(out_dir / "studio.json"), "master_wav": master_wav}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate Skies (Symphonic) from Henri's skies sketch.")
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args(argv)
    build_skies(args.out_dir, render=args.render, bounce=args.bounce)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
