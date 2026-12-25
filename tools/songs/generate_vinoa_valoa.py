#!/usr/bin/env python3
"""Generate *"Vinoa Valoa"* — a sparse, uncanny microtonal ambient track in Bohlen-Pierce (3:1 tritave).

Design:
  - Weird scale: Project-wide **Bohlen-Pierce** (`bohlen_pierce`, 13-step 3:1 tritave, no octaves, `A4=436 Hz`)
    paired with subtly detuned sibling tunings (`-12c` Choir, `+10c` Theremin, `-4c` Acid 303 sub, `19-EDO` Bell)
    plus `Tape Chorus` & `Tape Memory 5s` wow/flutter warp for a dreamy, subtly out-of-tune atmosphere.
  - Sparse unique chords: 12 completely unique chords across 36 bars at 56 BPM (~2:40), one chord every 3 bars
    (12 beats = ~12.9 s apart) with generous reverberant silence between them — never repeating a chord.
  - Voices echoing `default`'s weird charm: `gestate_epiano_v1`, `gestate_acid_303_v1`, plus `gestate_choir_v1`,
    `gestate_theremin_v1`, and `gestate_bronze_bell_v1`.

Usage:
  python3 tools/songs/generate_vinoa_valoa.py ~/super-studio-projects/vinoa_valoa --render --bounce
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
from core.tuning import tuning_from_spec
from engine.audio_io import write_audio_file
from engine.project_io import record_recent_project
from engine.protocol import GuideSynthEngine
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("56")
KEY = "C major"
TOTAL_BARS = 36


def _nt(
    sb: float,
    dur: float,
    pitch: int,
    vel: int = 64,
    shells: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    if shells:
        d["shells"] = shells
    return d


# 12 COMPLETELY UNIQUE Bohlen-Pierce chords (1 chord every 3 bars = 12 beats = ~12.86 s apart!)
UNIQUE_CHORDS: list[tuple[int, list[int], float, int]] = [
    # (bar_0idx, pitches_bp, dur_beats, base_vel)
    # Act I — Hämärän Kynnyksellä (sparse luminous alien blooms)
    (0,  [51, 57, 60, 66],     5.5, 62),
    (3,  [50, 56, 63, 67],     5.0, 58),
    (6,  [52, 58, 61, 69],     5.5, 60),
    (9,  [49, 55, 62, 68],     5.5, 56),
    # Act II — Vääristynyt Katedraali (deeper tritave expanses)
    (12, [47, 54, 60, 67, 70], 6.0, 66),
    (15, [48, 57, 64, 71],     5.5, 62),
    (18, [51, 59, 65, 72],     6.0, 66),
    (21, [46, 53, 61, 66, 73], 6.5, 64),
    # Act III — Haihtuva Valo (fragile, receding into crooked silence)
    (24, [50, 58, 63, 70],     5.5, 58),
    (27, [53, 59, 64, 68],     5.0, 54),
    (30, [52, 56, 62, 69],     5.5, 52),
    (33, [47, 57, 60, 73],     7.0, 50),
]
assert len({tuple(c[1]) for c in UNIQUE_CHORDS}) == len(UNIQUE_CHORDS), "All 12 chords must be strictly unique!"


def _epiano_act_notes(chord_slice: list[tuple[int, list[int], float, int]], act_start_bar: int) -> list[dict[str, Any]]:
    """Build gently rolled, velocity-sculpted sparse chords for a 12-bar Act."""
    notes: list[dict[str, Any]] = []
    for idx, (bar0, pitches, dur, base_vel) in enumerate(chord_slice):
        b0 = float((bar0 - act_start_bar) * 4)
        for ni, pitch in enumerate(pitches):
            # Subtle human roll so each alien interval blooms one by one
            roll = ni * (0.11 + 0.02 * ((idx + ni) % 3))
            vel = max(36, min(88, base_vel + ((ni % 2) * 5 - 3) + (4 if ni == len(pitches) - 1 else 0)))
            shells: list[dict[str, Any]] = []
            # One note per chord carries a slow subtle pitch warble ("epävireinen hehku")
            if ni == (idx % len(pitches)):
                shells.append({"type": "vibrato", "depth_cents": 16.0 + (idx % 3) * 4.0, "rate_hz": 3.2, "delay_frac": 0.25})
            notes.append(_nt(b0 + roll, max(3.5, dur - roll), pitch, vel, shells or None))
    return notes


def _choir_echo_notes(chord_slice: list[tuple[int, list[int], float, int]], act_start_bar: int, active_indices: set[int]) -> list[dict[str, Any]]:
    """Hushed `-12c` detuned Ghost Choir blooming 1.5 beats after selected chords with just 2 upper tones."""
    notes: list[dict[str, Any]] = []
    for idx, (bar0, pitches, dur, _bv) in enumerate(chord_slice):
        if idx not in active_indices:
            continue
        b0 = float((bar0 - act_start_bar) * 4) + 1.5
        # Pick 2 airy upper/inner tones so choir floats as an uncanny mist without muddying the root
        pair = [pitches[-2], pitches[-1]]
        for ni, p in enumerate(pair):
            notes.append(_nt(b0 + ni * 0.25, dur + 0.5, p, 54 - ni * 4))
    return notes


def _acid_sub_notes() -> list[dict[str, Any]]:
    """Dark, pillowy muted 303 sub-anchors under Act II chords (Bars 13–24, 12 bars)."""
    sub_chords = UNIQUE_CHORDS[4:8]
    notes: list[dict[str, Any]] = []
    for bar0, pitches, dur, _bv in sub_chords:
        b0 = float((bar0 - 12) * 4) + 0.08
        root_p = pitches[0]
        notes.append(
            _nt(
                b0,
                dur - 0.5,
                root_p,
                58,
                [{"type": "vibrato", "depth_cents": 12.0, "rate_hz": 2.4, "delay_frac": 0.35}],
            )
        )
    return notes


def _theremin_valleys_notes() -> list[dict[str, Any]]:
    """Five distant, soft `+10c` ghost-theremin whispers floating gently in the valleys BETWEEN chords."""
    events = [
        (19.5, 3.0, 61, 36, [{"type": "slide", "semitones": -1.2, "curve": "exp"}, {"type": "vibrato", "depth_cents": 22.0, "rate_hz": 3.8, "delay_frac": 0.25}]),
        (43.5, 3.5, 62, 34, [{"type": "slide", "semitones": 1.0, "curve": "exp"}, {"type": "vibrato", "depth_cents": 20.0, "rate_hz": 3.5, "delay_frac": 0.25}]),
        (67.5, 3.5, 64, 38, [{"type": "slide", "semitones": -1.6, "curve": "exp"}, {"type": "vibrato", "depth_cents": 24.0, "rate_hz": 4.0, "delay_frac": 0.22}]),
        (91.5, 3.5, 65, 34, [{"type": "slide", "semitones": -1.1, "curve": "exp"}, {"type": "vibrato", "depth_cents": 22.0, "rate_hz": 3.6, "delay_frac": 0.25}]),
        (115.5, 3.5, 63, 32, [{"type": "slide", "semitones": -0.9, "curve": "exp"}, {"type": "vibrato", "depth_cents": 19.0, "rate_hz": 3.3, "delay_frac": 0.28}]),
    ]
    return [_nt(sb, dur, p, vel, sh) for sb, dur, p, vel, sh in events]


def _bell_harmonics_notes() -> list[dict[str, Any]]:
    """Four fragile 19-EDO bronze bell droplets floating sparsely across the 36-bar canvas."""
    events = [
        (8.5,  3.5, 72, 46),
        (56.5, 4.0, 75, 48),
        (104.5, 4.0, 70, 44),
        (138.0, 4.5, 77, 42),
    ]
    return [_nt(sb, dur, p, vel) for sb, dur, p, vel in events]


def _tuning_spec(preset: str, *, root_midi: int = 60, a4_hz: float = 436.0) -> dict[str, Any]:
    t = tuning_from_spec({"preset": preset, "root_midi": root_midi, "a4_hz": a4_hz})
    assert t is not None
    return t.to_spec()


def build_project(project_dir: Path, *, render: bool = False, bounce: bool = False) -> Path:
    project_dir = project_dir.expanduser().resolve()
    if project_dir.exists():
        shutil.rmtree(project_dir)
    project_dir.mkdir(parents=True, exist_ok=True)
    audio_dir = project_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    g = ProvenanceGraph()
    bpm_n = g.create_node("decimal", {"value": BPM, "unit": "bpm"}, name="Tempo (BPM)", label="Tempo (BPM)", node_id="bpm")
    key_n = g.create_node("text", {"value": KEY, "language": "", "role": "key"}, name="Song Key", label="Song Key", node_id="key")
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)

    # Project-wide default weird tuning: Bohlen-Pierce 13-step 3:1 tritave (`A4=436 Hz`)
    proj_tuning = _tuning_spec("bohlen_pierce", root_midi=60, a4_hz=436.0)
    tune_n = g.create_node(
        "text",
        {"value": "Bohlen-Pierce (13-step 3/1 Tritave, A4=436 Hz)", "role": "tuning"},
        name="Project Tuning (Bohlen-Pierce)",
        label="Tuning: Bohlen-Pierce",
        node_id="tuning_bp",
        metadata={"tuning": proj_tuning},
    )
    g.bind_tag("project.tuning", tune_n.id)

    # ── Voices (subtly detuned microtonal ensemble) ───────────────────────
    def _make_voice(nid: str, name: str, cart_id: str, knobs: dict[str, float], tuning: dict[str, Any]) -> Any:
        cap = g.create_node("text", {"value": f"{name} ({cart_id})", "language": "fi", "role": "caption"}, label=f"{name} Caption")
        return g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": "",
                "caption_node_id": cap.id,
                "engine_id": "wasm_synth",
                "model_ref": cart_id,
                "default_params": {"knobs": knobs, "tuning": tuning},
            },
            name=name,
            label=name,
            node_id=nid,
        )

    v_epiano = _make_voice(
        "voice_epiano",
        "Vino EPiano (BP)",
        "gestate_epiano_v1",
        {"tine_amt": 0.42, "warmth": 0.70, "tremolo": 0.38, "reverb_mix": 0.36},
        _tuning_spec("bohlen_pierce", root_midi=60, a4_hz=436.0),
    )
    v_choir = _make_voice(
        "voice_choir",
        "Haamukuoro (-12c BP)",
        "gestate_choir_v1",
        {"vowel": 0.34, "tract": 0.58, "ensemble": 0.84, "breath": 0.42, "vibrato": 0.62, "hall": 0.68},
        _tuning_spec("bohlen_pierce", root_midi=60, a4_hz=433.0),
    )
    v_theremin = _make_voice(
        "voice_theremin",
        "Vino Theremin (+10c BP)",
        "gestate_theremin_v1",
        {"glide": 0.78, "vibrato": 0.68, "tube_tone": 0.38, "space_mix": 0.56},
        _tuning_spec("bohlen_pierce", root_midi=60, a4_hz=438.5),
    )
    v_sub303 = _make_voice(
        "voice_sub303",
        "Särö-Aave 303 (-4c BP)",
        "gestate_acid_303_v1",
        {"wave": 0.18, "cutoff": 0.17, "resonance": 0.24, "env_mod": 0.12, "decay_knob": 0.85, "drive_knob": 0.22},
        _tuning_spec("bohlen_pierce", root_midi=60, a4_hz=435.0),
    )
    v_bell = _make_voice(
        "voice_bell",
        "Kelloheijastus (19-EDO)",
        "gestate_bronze_bell_v1",
        {"shimmer": 0.72, "decay_knob": 0.82, "strike_bright": 0.30, "room_mix": 0.46},
        _tuning_spec("edo19", root_midi=60, a4_hz=436.0),
    )

    # ── Phrase-local Vowel Drift Curve for Haamukuoro ─────────────────────
    c_vowel = g.create_node(
        "curve",
        {
            "target_param": "knob.vowel",
            "unit": "",
            "points": [
                {"beat": "0", "value": "0.14", "interp": "linear"},
                {"beat": "16", "value": "0.34", "interp": "linear"},
                {"beat": "32", "value": "0.20", "interp": "linear"},
                {"beat": "48", "value": "0.38", "interp": "linear"},
            ],
        },
        name="Haamukuoro Vowel Drift",
        label="Haamukuoro · vowel",
        node_id="curve_choir_vowel",
    )

    # ── Phrases (one unique sparse chord every 3 bars!) ───────────────────
    p_ep_1 = g.create_node(
        "phrase",
        {"name": "Act I · Hämärän Soinnut (1–4)", "length_bars": Decimal("12"), "notes": _epiano_act_notes(UNIQUE_CHORDS[0:4], 0), "lyrics_text": "", "language": "fi"},
        name="Act I · Hämärän Soinnut",
        label="Act I · Hämärän Soinnut",
        node_id="phrase_ep_act1",
    )
    p_ep_2 = g.create_node(
        "phrase",
        {"name": "Act II · Katedraalisoinnut (5–8)", "length_bars": Decimal("12"), "notes": _epiano_act_notes(UNIQUE_CHORDS[4:8], 12), "lyrics_text": "", "language": "fi"},
        name="Act II · Katedraalisoinnut",
        label="Act II · Katedraalisoinnut",
        node_id="phrase_ep_act2",
    )
    p_ep_3 = g.create_node(
        "phrase",
        {"name": "Act III · Haihtuvat Soinnut (9–12)", "length_bars": Decimal("12"), "notes": _epiano_act_notes(UNIQUE_CHORDS[8:12], 24), "lyrics_text": "", "language": "fi"},
        name="Act III · Haihtuvat Soinnut",
        label="Act III · Haihtuvat Soinnut",
        node_id="phrase_ep_act3",
    )

    choir_auto = [{"auto_id": "pauto_vowel", "curve_node_id": c_vowel.id, "param": "knob.vowel", "start_beat": Decimal("0"), "duration_beats": Decimal("48"), "label": "vowel"}]
    p_ch_1 = g.create_node(
        "phrase",
        {"name": "Haamukuoro · Act I", "length_bars": Decimal("12"), "notes": _choir_echo_notes(UNIQUE_CHORDS[0:4], 0, {2}), "lyrics_text": "", "language": "fi", "automations": choir_auto},
        name="Haamukuoro · Act I",
        label="Haamukuoro · Act I",
        node_id="phrase_ch_act1",
    )
    p_ch_2 = g.create_node(
        "phrase",
        {"name": "Haamukuoro · Act II", "length_bars": Decimal("12"), "notes": _choir_echo_notes(UNIQUE_CHORDS[4:8], 12, {0, 1, 2, 3}), "lyrics_text": "", "language": "fi", "automations": choir_auto},
        name="Haamukuoro · Act II",
        label="Haamukuoro · Act II",
        node_id="phrase_ch_act2",
    )
    p_ch_3 = g.create_node(
        "phrase",
        {"name": "Haamukuoro · Act III", "length_bars": Decimal("12"), "notes": _choir_echo_notes(UNIQUE_CHORDS[8:12], 24, {1, 3}), "lyrics_text": "", "language": "fi", "automations": choir_auto},
        name="Haamukuoro · Act III",
        label="Haamukuoro · Act III",
        node_id="phrase_ch_act3",
    )

    p_sub = g.create_node(
        "phrase",
        {"name": "Särö-Aave · Syvä Pohja", "length_bars": Decimal("12"), "notes": _acid_sub_notes(), "lyrics_text": "", "language": "fi"},
        name="Särö-Aave · Syvä Pohja",
        label="Särö-Aave · Syvä Pohja",
        node_id="phrase_sub_act2",
    )
    p_theremin = g.create_node(
        "phrase",
        {"name": "Theremin · Väliaaveet", "length_bars": Decimal("36"), "notes": _theremin_valleys_notes(), "lyrics_text": "", "language": "fi"},
        name="Theremin · Väliaaveet",
        label="Theremin · Väliaaveet",
        node_id="phrase_theremin",
    )
    p_bell = g.create_node(
        "phrase",
        {"name": "Kelloheijastus · 4 Pisaraa", "length_bars": Decimal("36"), "notes": _bell_harmonics_notes(), "lyrics_text": "", "language": "fi"},
        name="Kelloheijastus · 4 Pisaraa",
        label="Kelloheijastus · 4 Pisaraa",
        node_id="phrase_bell",
    )

    # ── Mixer: Tape Memory 5s + Shimmer Abyss Sends + Tape Chorus EPiano ──
    def _dec(val: str, unit: str) -> Any:
        return g.create_node("decimal", {"value": Decimal(val), "unit": unit})

    def _fx(mods: list[dict[str, Any]], name: str, preset: str = "") -> Any:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, name=name, label=name)

    def _ch(
        nid: str,
        name: str,
        ck: str,
        gain_db: str,
        pan: str,
        fx_mods: list[dict[str, Any]],
        sends: list[tuple[str, str, str]],
    ) -> Any:
        gn = _dec(gain_db, "dB")
        pn = _dec(pan, "pan")
        fxn = _fx(fx_mods, f"{name} FX")
        send_list = []
        for s_id, tgt_id, lvl in sends:
            ln = _dec(lvl, "send")
            send_list.append({"send_id": s_id, "target_channel_id": tgt_id, "pre_fader": False, "level_node_id": ln.id})
        return g.create_node(
            "mix_channel",
            {
                "name": name,
                "channel_key": ck,
                "gain_db": Decimal(gain_db),
                "pan": Decimal(pan),
                "mute": False,
                "solo": False,
                "fx": [],
                "sends": send_list,
                "placements": [],
                "gain_node_id": gn.id,
                "pan_node_id": pn.id,
                "fx_chain_node_id": fxn.id,
            },
            name=f"Mix: {name}",
            label=f"Mix: {name}",
            node_id=nid,
        )

    # Send buses
    ch_tape = _ch(
        "ch_tape",
        "Tape Memory 5s",
        "tape_memory",
        "-2.5",
        "0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 140},
            {
                "type": "wasm_fx",
                "enabled": True,
                "cartridge_id": "gestate_tape_memory_v1",
                "params": {"wet": 1.0, "loop_sec": 4.35, "warp": 0.78, "hall": 0.56},
            },
        ],
        [],
    )
    ch_shimmer = _ch(
        "ch_shimmer",
        "Shimmer Abyss",
        "shimmer_abyss",
        "-3.5",
        "0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 180},
            {
                "type": "wasm_fx",
                "enabled": True,
                "cartridge_id": "gestate_shimmer_reverb_v1",
                "params": {"wet": 1.0, "decay": 0.86, "shimmer": 0.28, "tone": 0.44},
            },
        ],
        [],
    )

    # Instrument channels
    ch_epiano = _ch(
        "ch_epiano",
        "Vino EPiano",
        "epiano",
        "1.5",
        "-0.08",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 55},
            {
                "type": "wasm_fx",
                "enabled": True,
                "cartridge_id": "gestate_tape_chorus_v1",
                "params": {"wet": 0.30, "rate": 0.24, "depth": 0.48, "feedback": 0.16},
            },
            {"type": "eq3", "enabled": True, "low_db": 1.2, "mid_db": -0.5, "high_db": -1.2},
        ],
        [("s_tape", ch_tape.id, "0.38"), ("s_shim", ch_shimmer.id, "0.32")],
    )
    ch_choir = _ch(
        "ch_choir",
        "Haamukuoro",
        "choir",
        "-14.5",
        "0.15",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 160},
            {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.0, "high_db": -4.0},
        ],
        [("s_shim", ch_shimmer.id, "0.42")],
    )
    ch_theremin = _ch(
        "ch_theremin",
        "Vino Theremin",
        "theremin",
        "-17.5",
        "-0.30",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 200},
            {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -1.5, "high_db": -5.5},
        ],
        [("s_tape", ch_tape.id, "0.36"), ("s_shim", ch_shimmer.id, "0.42")],
    )
    ch_sub = _ch(
        "ch_sub303",
        "Särö-Aave 303",
        "sub303",
        "-6.5",
        "0.0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 34},
            {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": -2.0, "high_db": -4.5},
        ],
        [("s_shim", ch_shimmer.id, "0.14")],
    )
    ch_bell = _ch(
        "ch_bell",
        "Kelloheijastus",
        "bell",
        "-13.5",
        "0.34",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 240},
            {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": -1.0, "high_db": -3.0},
        ],
        [("s_tape", ch_tape.id, "0.38"), ("s_shim", ch_shimmer.id, "0.44")],
    )
    ch_preview = _ch(
        "ch_preview",
        "Preview",
        "preview",
        "0.0",
        "0.0",
        [
            {
                "type": "wasm_fx",
                "enabled": True,
                "cartridge_id": "gestate_tape_chorus_v1",
                "params": {"wet": 0.22, "rate": 0.25, "depth": 0.40, "feedback": 0.12},
            },
        ],
        [("s_tape", ch_tape.id, "0.26"), ("s_shim", ch_shimmer.id, "0.26")],
    )

    m_gn = _dec("0", "dB")
    m_lufs = _dec("-16", "LUFS")
    m_fx = _fx(
        [
            {"type": "hpf", "enabled": True, "freq_hz": 26},
            {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 1.8, "attack_ms": 30.0, "release_ms": 280.0},
            {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
        ],
        "Master Bus FX",
        "master",
    )
    board = g.create_node(
        "mix_board",
        {
            "name": "Master Mix",
            "channel_ids": [ch_epiano.id, ch_choir.id, ch_theremin.id, ch_sub.id, ch_bell.id, ch_preview.id, ch_tape.id, ch_shimmer.id],
            "gain_db": Decimal("0"),
            "pan": Decimal("0"),
            "mute": False,
            "solo": False,
            "target_lufs": Decimal("-16"),
            "sends": [],
            "gain_node_id": m_gn.id,
            "target_lufs_node_id": m_lufs.id,
            "fx_chain_node_id": m_fx.id,
        },
        name="Master Mix",
        label="Master Mix",
        node_id="mix_master",
    )
    g.bind_tag("project.master", board.id)

    # ── Track Arrangement ────────────────────────────────────────────────
    lanes = [
        {"lane_id": "lane_epiano", "label": "Vino EPiano (BP)", "default_channel": "epiano"},
        {"lane_id": "lane_choir", "label": "Haamukuoro (-12c)", "default_channel": "choir"},
        {"lane_id": "lane_theremin", "label": "Vino Theremin (+10c)", "default_channel": "theremin"},
        {"lane_id": "lane_sub303", "label": "Särö-Aave 303", "default_channel": "sub303"},
        {"lane_id": "lane_bell", "label": "Kelloheijastus (19-EDO)", "default_channel": "bell"},
    ]

    # Render plan: (phrase, voice, lane_id, channel, start_beat, seed, clip_label)
    plan = [
        (p_ep_1,     v_epiano,   "lane_epiano",   "epiano",   0,  42, "Act I · Soinnut 1–4"),
        (p_ep_2,     v_epiano,   "lane_epiano",   "epiano",   48, 43, "Act II · Soinnut 5–8"),
        (p_ep_3,     v_epiano,   "lane_epiano",   "epiano",   96, 44, "Act III · Soinnut 9–12"),
        (p_ch_1,     v_choir,    "lane_choir",    "choir",    0,  51, "Haamukuoro · Act I"),
        (p_ch_2,     v_choir,    "lane_choir",    "choir",    48, 52, "Haamukuoro · Act II"),
        (p_ch_3,     v_choir,    "lane_choir",    "choir",    96, 53, "Haamukuoro · Act III"),
        (p_theremin, v_theremin, "lane_theremin", "theremin", 0,  61, "Theremin · Väliaaveet"),
        (p_sub,      v_sub303,   "lane_sub303",   "sub303",   48, 71, "Särö-Aave 303 · Act II"),
        (p_bell,     v_bell,     "lane_bell",     "bell",     0,  81, "Kelloheijastus · 4 Pisaraa"),
    ]

    blob_store = AudioBlobStore(audio_dir)
    wasm_eng = WasmSynthEngine(persistent=True)
    runner = StudioRunner(blob_store, engines={"wasm_synth": wasm_eng, "guide_synth": GuideSynthEngine()})

    clips: list[dict[str, Any]] = []
    try:
        for idx, (phr, voc, lane_id, chan, start_beat, seed, lbl) in enumerate(plan, start=1):
            if render:
                print(f"[{idx}/{len(plan)}] Rendering {lbl} ({voc.name})...", flush=True)
                exec_res = runner.render_realization(
                    g,
                    phrase_id=phr.id,
                    voice_id=voc.id,
                    seed=seed,
                    params={"skip_eval": True, "use_physics_fallback": True},
                    label=lbl,
                )
                real = exec_res.node
                clips.append(
                    {
                        "clip_id": f"clip_{idx:02d}",
                        "source_node_id": real.id,
                        "realization_id": real.id,
                        "lane_id": lane_id,
                        "channel": chan,
                        "start_beat": Decimal(str(start_beat)),
                        "gain_db": Decimal("0"),
                        "trim_start_sec": Decimal("0"),
                        "label": lbl,
                    }
                )
            else:
                clips.append(
                    {
                        "clip_id": f"clip_{idx:02d}",
                        "source_node_id": phr.id,
                        "voice_node_id": voc.id,
                        "lane_id": lane_id,
                        "channel": chan,
                        "start_beat": Decimal(str(start_beat)),
                        "gain_db": Decimal("0"),
                        "trim_start_sec": Decimal("0"),
                        "label": lbl,
                    }
                )

        # Length 40 bars so the final Chord 12 + Tape Memory 5s & Shimmer Abyss tail bloom naturally!
        track = g.create_node(
            "track",
            {
                "name": "Vinoa Valoa",
                "length_bars": Decimal("40"),
                "clips": clips,
                "lanes": lanes,
            },
            name="Vinoa Valoa",
            label="Track: Vinoa Valoa",
            node_id="track_song",
            metadata={"active": True},
        )

        # Save canonical studio.json
        g.save_json(project_dir / "studio.json")
        record_recent_project(project_dir)

        if render and bounce:
            print("Rendering full mixed master with Tape Chorus + Tape Memory 5s + Shimmer Abyss...", flush=True)
            bounced_exec = runner.render_track_against_mixer(
                g, track.id, board.id, name="Vinoa Valoa (Master)", label="Vinoa Valoa (Master)"
            )
            bounced = bounced_exec.node
            g.save_json(project_dir / "studio.json")
            sha = str(bounced.payload["audio_sha256"])
            src_wav = blob_store.path_for(sha)
            out_wav = project_dir / "vinoa_valoa_master.wav"
            shutil.copy2(src_wav, out_wav)
            print(f"Master bounced -> {out_wav} ({bounced.payload['duration_sec']}s)", flush=True)
    finally:
        wasm_eng.close()

    return project_dir


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("project_dir", type=Path, default=Path("~/super-studio-projects/vinoa_valoa"), nargs="?")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()
    build_project(args.project_dir, render=args.render, bounce=args.bounce)


if __name__ == "__main__":
    main()
