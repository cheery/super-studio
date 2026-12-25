#!/usr/bin/env python3
"""Generate *"Karkaisu"* — Chapter IV of *Kirjokannen Kaiku* (~2:30, 32 bars @ 52 BPM, D minor).

Fire meets ice (quenching the glowing Sampo steel in cold northern water):
  - `gestate_hull_tear_v1`   (`edo24` Quarter-Tone) — Deep abyssal cooling/groaning steel swells
  - `gestate_waterdrop_v1`   (`slendro5` Slendro 5) — Warm resonant icy spring droplets quenching metal
  - `gestate_erhu_v1`        (long `huayin` slides) — Weeping solo Erhu answering the whispered incantation
  - `finnish_svs_v3`         (`fi_male_soft.flac`)  — 4 sparse whispered-to-intimate Finnish Kalevala lines
  - `stem_synth_v2`          (`cello`)              — Minimal bowed Nordic gravity in Acts II–III
  - `Tape Memory 5s` + `Shimmer Abyss` + clean `-60 dB` outro fade.

Usage:
  python3 tools/songs/generate_karkaisu.py ~/super-studio-projects/karkaisu --render --bounce
"""
from __future__ import annotations

import argparse
from decimal import Decimal
from pathlib import Path
import shutil
import sys
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import ProvenanceGraph
from core.lyrics_melody import syllabify_finnish_prosody
from core.tuning import tuning_from_spec
from engine.audio_io import read_audio_file, write_audio_file
from engine.project_io import record_recent_project
from engine.protocol import GuideSynthEngine
from engine.runner import StudioRunner
from engine.stem_engine import StemSynthEngine
from engine.store import AudioBlobStore
from engine.svs_engine import FinnishSVSEngine
from engine.wasm_synth_engine import WasmSynthEngine

BPM = Decimal("52")
KEY = "D minor"
TOTAL_BARS = 32  # 128 beats = 147.69s @ 52 BPM


def _nt(sb: float, dur: float, pitch: int, vel: int = 86, shells: list[dict[str, Any]] | None = None, syl: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    if shells:
        d["shells"] = shells
    if syl:
        d["syllable"] = syl
    return d


def _tuning_spec(preset: str, *, root_midi: int = 62, a4_hz: float = 436.0) -> dict[str, Any]:
    t = tuning_from_spec({"preset": preset, "root_midi": root_midi, "a4_hz": a4_hz})
    assert t is not None
    return t.to_spec()


def _make_legato_vocal_phrase(text: str, pitches: list[int], durs: list[float], *, start_offset: float = 0.5) -> list[dict[str, Any]]:
    """Build 100%-legato, exact 1:1 syllable-aligned Finnish SVS v3 notes."""
    syls = [s.text for s in syllabify_finnish_prosody(text)]
    assert len(syls) == len(pitches) == len(durs), (
        f"Syllable mismatch for {text!r}: {len(syls)} syls ({syls}) vs {len(pitches)} pitches vs {len(durs)} durs"
    )
    out: list[dict[str, Any]] = []
    cur = start_offset
    for syl, p, d in zip(syls, pitches, durs):
        out.append(_nt(cur, d, p, 84, syl=syl))
        cur += d
    return out


# ── Musical Parts ────────────────────────────────────────────────────────

def _hull_cooling_notes() -> list[dict[str, Any]]:
    """Slow, ominous red-hot-to-ice cooling steel swells across 32 bars (128 beats)."""
    swells = [
        (0.0,  10.0, 38, 62),  # D2 glowing iron plunge
        (16.0, 10.0, 34, 56),  # Bb1
        (32.0, 10.0, 33, 54),  # A1
        (52.0, 12.0, 38, 60),  # D2
        (72.0, 10.0, 31, 56),  # G1
        (92.0, 12.0, 33, 58),  # A1
        (108.0, 10.0, 38, 48), # D2 final cooling sigh
    ]
    return [_nt(b, d, p, v) for b, d, p, v in swells]


def _waterdrop_slendro_notes() -> list[dict[str, Any]]:
    """Warm resonant icy spring waterdrops (Slendro 5, MIDI 56..68 — never shrill!) across 32 bars."""
    drops = [
        # Act I: Steam & first cold drops hitting iron
        (2.5, 58, 68), (5.25, 62, 58), (8.75, 60, 62), (12.5, 65, 54),
        (18.0, 56, 64), (21.5, 63, 56), (25.25, 60, 60), (29.5, 66, 52),
        # Act II: Sparse droplets between whispered loitsu lines
        (39.5, 62, 56), (44.0, 58, 60), (48.5, 65, 52), (55.0, 60, 58),
        (64.5, 63, 54), (69.0, 58, 56), (75.5, 66, 50), (79.5, 62, 54),
        # Act III: Quenching slows down
        (89.5, 60, 52), (95.0, 65, 48), (101.5, 58, 52), (106.5, 62, 46),
        (114.5, 60, 44), (119.5, 64, 40),
    ]
    return [_nt(b, 0.75, p, v) for b, p, v in drops]


def _erhu_act1() -> list[dict[str, Any]]:
    """Act I Solo Erhu (8 bars, Beats 0..32): Long weeping huayin slides (0.6-1.2 b, ±2-4 st) + vibrato."""
    return [
        _nt(6.0,  3.5, 69, 86, [{"type": "slide", "semitones": -3.0, "dur_beats": 0.9, "curve": "exp"}, {"type": "vibrato", "depth_cents": 34.0, "rate_hz": 5.4, "delay_frac": 0.28}]),  # A4 slide up
        _nt(9.5,  2.5, 70, 82, [{"type": "slide", "semitones": -1.5, "dur_beats": 0.6, "curve": "exp"}, {"type": "vibrato", "depth_cents": 32.0, "rate_hz": 5.2, "delay_frac": 0.25}]),  # Bb4
        _nt(12.0, 3.5, 69, 78, [{"type": "slide", "semitones": 2.0, "dur_beats": 0.8, "curve": "exp"}, {"type": "vibrato", "depth_cents": 30.0, "rate_hz": 5.0, "delay_frac": 0.25}]),   # A4
        _nt(20.0, 3.0, 74, 88, [{"type": "slide", "semitones": -4.0, "dur_beats": 1.0, "curve": "exp"}, {"type": "vibrato", "depth_cents": 36.0, "rate_hz": 5.6, "delay_frac": 0.25}]),  # D5 huayin!
        _nt(23.0, 2.5, 72, 82, [{"type": "slide", "semitones": 2.0, "dur_beats": 0.6, "curve": "exp"}]),                                                                                  # C5
        _nt(25.5, 4.0, 69, 76, [{"type": "slide", "semitones": 3.0, "dur_beats": 1.1, "curve": "exp"}, {"type": "vibrato", "depth_cents": 34.0, "rate_hz": 5.0, "delay_frac": 0.30}]),   # A4
    ]


def _erhu_act2_answer() -> list[dict[str, Any]]:
    """Act II–III Erhu Answers (16 bars, placed at Beat 44..108, replying strictly BETWEEN vocal lines!)."""
    return [
        # Reply after Line 1 (local 0..12 = global 44..56)
        _nt(1.0,  3.0, 74, 86, [{"type": "slide", "semitones": -3.0, "dur_beats": 0.9, "curve": "exp"}, {"type": "vibrato", "depth_cents": 34.0, "rate_hz": 5.4, "delay_frac": 0.25}]),
        _nt(4.0,  2.5, 76, 84, [{"type": "slide", "semitones": -2.0, "dur_beats": 0.7, "curve": "exp"}]),
        _nt(6.5,  3.5, 77, 88, [{"type": "slide", "semitones": -2.0, "dur_beats": 0.8, "curve": "exp"}, {"type": "vibrato", "depth_cents": 36.0, "rate_hz": 5.6, "delay_frac": 0.25}]),
        # Reply after Line 2 (local 24..36 = global 68..80)
        _nt(25.0, 3.0, 79, 88, [{"type": "slide", "semitones": -3.0, "dur_beats": 1.0, "curve": "exp"}, {"type": "vibrato", "depth_cents": 36.0, "rate_hz": 5.5, "delay_frac": 0.25}]),
        _nt(28.0, 2.5, 77, 84, [{"type": "slide", "semitones": 2.0, "dur_beats": 0.6, "curve": "exp"}]),
        _nt(30.5, 4.0, 74, 80, [{"type": "slide", "semitones": 3.0, "dur_beats": 1.0, "curve": "exp"}, {"type": "vibrato", "depth_cents": 34.0, "rate_hz": 5.2, "delay_frac": 0.28}]),
        # Reply after Line 3 (local 48..60 = global 92..104)
        _nt(49.0, 3.0, 73, 88, [{"type": "slide", "semitones": -4.0, "dur_beats": 1.0, "curve": "exp"}, {"type": "vibrato", "depth_cents": 38.0, "rate_hz": 5.6, "delay_frac": 0.25}]),
        _nt(52.0, 4.5, 74, 84, [{"type": "slide", "semitones": -1.5, "dur_beats": 0.8, "curve": "exp"}, {"type": "vibrato", "depth_cents": 34.0, "rate_hz": 5.0, "delay_frac": 0.30}]),
    ]


def _cello_mid() -> list[dict[str, Any]]:
    """Minimal bowed Nordic Cello grounding Acts II–III (16 bars, placed at Beat 48..112)."""
    v = {"type": "vibrato", "depth_cents": 18.0, "rate_hz": 4.2, "delay_frac": 0.3}
    return [
        _nt(0.0,  12.0, 38, 82, [v]),  # D2
        _nt(16.0, 12.0, 34, 80, [v]),  # Bb1
        _nt(32.0, 12.0, 43, 80, [v]),  # G2
        _nt(48.0, 12.0, 45, 84, [v]),  # A2
    ]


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
    title_n = g.create_node("text", {"value": "Karkaisu", "language": "fi", "role": "title"}, name="Song Title", label="Karkaisu", node_id="title")
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)
    g.bind_tag("project.title", title_n.id)

    # ── Voices ────────────────────────────────────────────────────────────
    def _wasm_voice(nid: str, name: str, cart_id: str, knobs: dict[str, float], tuning: dict[str, Any] | None = None) -> Any:
        cap = g.create_node("text", {"value": f"{name} ({cart_id})", "language": "fi", "role": "caption"}, label=f"{name} Caption")
        dp: dict[str, Any] = {"knobs": knobs}
        if tuning is not None:
            dp["tuning"] = tuning
        return g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": "",
                "caption_node_id": cap.id,
                "engine_id": "wasm_synth",
                "model_ref": cart_id,
                "default_params": dp,
            },
            name=name,
            label=name,
            node_id=nid,
        )

    v_hull = _wasm_voice(
        "voice_hull",
        "Jäähtyvä Teräs (24-EDO)",
        "gestate_hull_tear_v1",
        {"tear": 0.42, "stress": 0.50, "shriek": 0.18, "swell": 0.68, "abyss": 0.72},
        _tuning_spec("edo24", root_midi=62, a4_hz=436.0),
    )
    v_water = _wasm_voice(
        "voice_water",
        "Karkaisuvesi (Slendro 5)",
        "gestate_waterdrop_v1",
        {"bloop": 0.66, "size": 0.74, "splash": 0.24, "ripples": 0.54, "cave": 0.58},
        _tuning_spec("slendro5", root_midi=62, a4_hz=436.0),
    )
    v_erhu = _wasm_voice(
        "voice_erhu",
        "Soolo-Erhu",
        "gestate_erhu_v1",
        {"skin_tone": 0.62, "vibrato": 0.68, "silk_bite": 0.42, "hall_mix": 0.44},
    )

    cap_c = g.create_node("text", {"value": "deep dark bowed Nordic cello", "language": "en", "role": "caption"}, label="Sello Caption")
    v_cello = g.create_node(
        "voice",
        {
            "name": "Syvä Sello",
            "role": "instrument",
            "caption": "",
            "caption_node_id": cap_c.id,
            "engine_id": "stem_synth",
            "model_ref": "stem_synth_v2",
            "default_params": {"instrument": "cello"},
        },
        name="Syvä Sello",
        label="Syvä Sello",
        node_id="voice_cello",
    )

    # Whispered -> Intimate Finnish SVS v3 Voice (`fi_male_soft.flac`)
    cap_v = g.create_node("text", {"value": "whispered intimate Finnish folk incantation", "language": "en", "role": "caption"}, label="Loitsu Caption")
    v_loitsu = g.create_node(
        "voice",
        {
            "name": "Loitsu (SVS v3)",
            "role": "vocal",
            "caption": "",
            "caption_node_id": cap_v.id,
            "engine_id": "finnish_svs",
            "model_ref": "finnish_svs_v3",
            "default_params": {
                "timbre_ref": str((REPO_ROOT / "models/voices/fi_male_soft.flac").resolve()),
                "vocal_loudness": 0.58,
                "vocal_effort": 0.40,
                "vocal_breathiness": 0.46,
            },
        },
        name="Loitsu (SVS v3)",
        label="Loitsu (SVS v3)",
        node_id="voice_loitsu",
    )

    # ── 4 Whispered Kalevala Incantation Phrases (100% 1:1 Finnish syllabification!) ──
    # Verify exact syllable counts:
    # 1. "Tuli jäähtyy, rauta hiljenee" -> Tu-li jääh-tyy rau-ta hil-je-nee (9 syls)
    l1_txt = "Tuli jäähtyy, rauta hiljenee"
    l1_notes = _make_legato_vocal_phrase(
        l1_txt,
        [50, 50, 53, 52, 50, 52, 53, 52, 50],
        [0.75, 0.75, 1.0, 1.5, 0.75, 0.75, 0.75, 0.75, 2.0],
        start_offset=0.5,
    )
    # 2. "Kylmä vesi kantaa kipinän" -> Kyl-mä ve-si kan-taa ki-pi-nän (9 syls)
    l2_txt = "Kylmä vesi kantaa kipinän"
    l2_notes = _make_legato_vocal_phrase(
        l2_txt,
        [53, 52, 50, 53, 57, 55, 53, 52, 50],
        [0.75, 0.75, 0.75, 0.75, 1.0, 1.25, 0.75, 0.75, 2.25],
        start_offset=0.5,
    )
    # 3. "Varjosta nousee kirkas kansi" -> Var-jos-ta nou-see kir-kas kan-si (9 syls)
    l3_txt = "Varjosta nousee kirkas kansi"
    l3_notes = _make_legato_vocal_phrase(
        l3_txt,
        [55, 53, 55, 57, 58, 57, 55, 57, 53],
        [0.75, 0.75, 0.75, 1.0, 1.25, 0.75, 0.75, 1.0, 2.0],
        start_offset=0.5,
    )
    # 4. "Jää ja tuli, yksi ääni" -> Jää ja tu-li yk-si ää-ni (8 syls)
    l4_txt = "Jää ja tuli, yksi ääni"
    l4_notes = _make_legato_vocal_phrase(
        l4_txt,
        [57, 55, 53, 52, 53, 52, 50, 50],
        [1.25, 0.75, 0.75, 1.25, 0.75, 0.75, 1.5, 2.5],
        start_offset=0.5,
    )

    def _phr(nid: str, name: str, bars: int, notes: list[dict[str, Any]], lyrics: str = "") -> Any:
        return g.create_node(
            "phrase",
            {"name": name, "length_bars": Decimal(str(bars)), "notes": notes, "lyrics_text": lyrics, "language": "fi"},
            name=name,
            label=name,
            node_id=nid,
        )

    p_hull = _phr("phrase_hull", "Jäähtyvä Teräs", 32, _hull_cooling_notes())
    p_water = _phr("phrase_water", "Karkaisuvesi (Slendro 5)", 32, _waterdrop_slendro_notes())
    p_erhu_1 = _phr("phrase_erhu_1", "Erhu · Act I", 8, _erhu_act1())
    p_erhu_2 = _phr("phrase_erhu_2", "Erhu · Vastaukset", 16, _erhu_act2_answer())
    p_cello = _phr("phrase_cello", "Syvä Sello", 16, _cello_mid())

    p_v1 = _phr("phrase_loitsu_1", "Loitsu I · Tuli jäähtyy", 3, l1_notes, l1_txt)
    p_v2 = _phr("phrase_loitsu_2", "Loitsu II · Kylmä vesi", 3, l2_notes, l2_txt)
    p_v3 = _phr("phrase_loitsu_3", "Loitsu III · Kirkas kansi", 3, l3_notes, l3_txt)
    p_v4 = _phr("phrase_loitsu_4", "Loitsu IV · Yksi ääni", 3, l4_notes, l4_txt)

    # ── Mixer ─────────────────────────────────────────────────────────────
    def _dec(val: str, unit: str) -> Any:
        return g.create_node("decimal", {"value": Decimal(val), "unit": unit})

    def _fx(mods: list[dict[str, Any]], name: str, preset: str = "") -> Any:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, name=name, label=name)

    def _ch(nid: str, name: str, ck: str, gain_db: str, pan: str, fx_mods: list[dict[str, Any]], sends: list[tuple[str, str, str]]) -> Any:
        gn = _dec(gain_db, "dB")
        pn = _dec(pan, "pan")
        fxn = _fx(fx_mods, f"{name} FX")
        s_list = []
        for sid, tid, lvl in sends:
            ln = _dec(lvl, "send")
            s_list.append({"send_id": sid, "target_channel_id": tid, "pre_fader": False, "level_node_id": ln.id})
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
                "sends": s_list,
                "placements": [],
                "gain_node_id": gn.id,
                "pan_node_id": pn.id,
                "fx_chain_node_id": fxn.id,
            },
            name=f"Mix: {name}",
            label=f"Mix: {name}",
            node_id=nid,
        )

    ch_tape = _ch(
        "ch_tape",
        "Tape Memory 5s",
        "tape_memory",
        "-4.5",
        "0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 160},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_tape_memory_v1", "params": {"wet": 1.0, "loop_sec": 4.2, "warp": 0.68, "hall": 0.56}},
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
            {"type": "hpf", "enabled": True, "freq_hz": 170},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_shimmer_reverb_v1", "params": {"wet": 1.0, "decay": 0.86, "shimmer": 0.24, "tone": 0.40}},
        ],
        [],
    )

    ch_hull = _ch(
        "ch_hull",
        "Jäähtyvä Teräs",
        "hull",
        "-11.0",
        "-0.10",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 36},
            {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": -2.0, "high_db": -5.5},
        ],
        [("s_shim", ch_shimmer.id, "0.32")],
    )
    ch_water = _ch(
        "ch_water",
        "Karkaisuvesi",
        "water",
        "-5.5",
        "0.22",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 140},
            {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": 0.0, "high_db": -2.0},
        ],
        [("s_tape", ch_tape.id, "0.34"), ("s_shim", ch_shimmer.id, "0.40")],
    )
    ch_erhu = _ch(
        "ch_erhu",
        "Soolo-Erhu",
        "erhu",
        "-14.5",
        "-0.22",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 180},
            {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": -2.0, "high_db": -4.0},
        ],
        [("s_tape", ch_tape.id, "0.26"), ("s_shim", ch_shimmer.id, "0.40")],
    )
    ch_cello = _ch(
        "ch_cello",
        "Syvä Sello",
        "cello",
        "-3.5",
        "0.14",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 40},
            {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": 0.5, "high_db": -1.5},
            {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 2.2, "attack_ms": 20.0, "release_ms": 200.0},
        ],
        [("s_shim", ch_shimmer.id, "0.24")],
    )
    ch_loitsu = _ch(
        "ch_loitsu",
        "Loitsu (Kuiskaus)",
        "loitsu",
        "-2.5",
        "0.0",
        [
            {"type": "hpf", "enabled": True, "freq_hz": 110},
            {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 1.0, "high_db": 0.5},
            {"type": "comp", "enabled": True, "threshold_db": -18.0, "ratio": 2.8, "attack_ms": 14.0, "release_ms": 160.0},
        ],
        [("s_tape", ch_tape.id, "0.26"), ("s_shim", ch_shimmer.id, "0.44")],
    )

    m_gn = _dec("0", "dB")
    m_lufs = _dec("-16", "LUFS")
    m_fx = _fx(
        [
            {"type": "hpf", "enabled": True, "freq_hz": 26},
            {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 1.8, "attack_ms": 28.0, "release_ms": 260.0},
            {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
        ],
        "Master Bus FX",
        "master",
    )
    board = g.create_node(
        "mix_board",
        {
            "name": "Master Mix",
            "channel_ids": [ch_loitsu.id, ch_erhu.id, ch_water.id, ch_hull.id, ch_cello.id, ch_tape.id, ch_shimmer.id],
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

    c_master_fade = g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": "0",   "value": "0",   "interp": "linear"},
                {"beat": "116", "value": "0",   "interp": "linear"},
                {"beat": "123", "value": "-10", "interp": "linear"},
                {"beat": "127", "value": "-32", "interp": "linear"},
                {"beat": "128", "value": "-60", "interp": "linear"},
            ],
        },
        name="Master Outro Fade",
        label="Master · Outro",
        node_id="curve_master_fade",
    )

    lanes = [
        {"lane_id": "lane_loitsu", "label": "Loitsu (SVS v3)",       "default_channel": "loitsu"},
        {"lane_id": "lane_erhu",   "label": "Soolo-Erhu",            "default_channel": "erhu"},
        {"lane_id": "lane_water",  "label": "Karkaisuvesi (Slendro)","default_channel": "water"},
        {"lane_id": "lane_hull",   "label": "Jäähtyvä Teräs (24EDO)","default_channel": "hull"},
        {"lane_id": "lane_cello",  "label": "Syvä Sello",            "default_channel": "cello"},
        {"lane_id": "lane_auto",   "label": "Automation",            "default_channel": "master"},
    ]

    plan = [
        # (phrase, voice, lane_id, channel, start_beat, seed, label, extra_params)
        (p_v1,     v_loitsu, "lane_loitsu", "loitsu", 32,  41, "Loitsu I · Tuli jäähtyy",   {"vocal_effort": 0.36, "vocal_breathiness": 0.50, "vocal_loudness": 0.52}),
        (p_v2,     v_loitsu, "lane_loitsu", "loitsu", 56,  42, "Loitsu II · Kylmä vesi",    {"vocal_effort": 0.42, "vocal_breathiness": 0.46, "vocal_loudness": 0.58}),
        (p_v3,     v_loitsu, "lane_loitsu", "loitsu", 80,  43, "Loitsu III · Kirkas kansi", {"vocal_effort": 0.52, "vocal_breathiness": 0.40, "vocal_loudness": 0.64}),
        (p_v4,     v_loitsu, "lane_loitsu", "loitsu", 104, 44, "Loitsu IV · Yksi ääni",     {"vocal_effort": 0.35, "vocal_breathiness": 0.52, "vocal_loudness": 0.50}),
        (p_cello,  v_cello,  "lane_cello",  "cello",  48,  51, "Syvä Sello",                {"skip_eval": True}),
        (p_erhu_1, v_erhu,   "lane_erhu",   "erhu",   0,   61, "Erhu · Act I",              {"skip_eval": True, "use_physics_fallback": True}),
        (p_erhu_2, v_erhu,   "lane_erhu",   "erhu",   44,  62, "Erhu · Vastaukset",         {"skip_eval": True, "use_physics_fallback": True}),
        (p_water,  v_water,  "lane_water",  "water",  0,   71, "Karkaisuvesi (Slendro 5)",  {"skip_eval": True, "use_physics_fallback": True}),
        (p_hull,   v_hull,   "lane_hull",   "hull",   0,   81, "Jäähtyvä Teräs (24-EDO)",   {"skip_eval": True, "use_physics_fallback": True}),
    ]

    blob_store = AudioBlobStore(audio_dir)
    wasm_eng = WasmSynthEngine(persistent=True)
    stem_eng = StemSynthEngine()
    svs_eng = FinnishSVSEngine()
    runner = StudioRunner(
        blob_store,
        engines={"wasm_synth": wasm_eng, "stem_synth": stem_eng, "finnish_svs": svs_eng, "guide_synth": GuideSynthEngine()},
    )

    clips: list[dict[str, Any]] = []
    try:
        for idx, (phr, voc, lane_id, chan, sb, seed, lbl, ep) in enumerate(plan, start=1):
            if render:
                print(f"[{idx}/{len(plan)}] Rendering {lbl} ({voc.name})...", flush=True)
                ex = runner.render_realization(
                    g,
                    phrase_id=phr.id,
                    voice_id=voc.id,
                    seed=seed,
                    params=ep,
                    label=lbl,
                )
                clips.append(
                    {
                        "clip_id": f"clip_{idx:02d}",
                        "source_node_id": ex.node.id,
                        "realization_id": ex.node.id,
                        "lane_id": lane_id,
                        "channel": chan,
                        "start_beat": Decimal(str(sb)),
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
                        "start_beat": Decimal(str(sb)),
                        "gain_db": Decimal("0"),
                        "trim_start_sec": Decimal("0"),
                        "label": lbl,
                    }
                )

        track = g.create_node(
            "track",
            {
                "name": "Karkaisu",
                "length_bars": Decimal(str(TOTAL_BARS)),
                "clips": clips,
                "lanes": lanes,
                "automations": [
                    {
                        "auto_id": "auto_master_fade",
                        "curve_node_id": c_master_fade.id,
                        "lane_id": "lane_auto",
                        "channel": "master",
                        "param": "gain_db",
                        "start_beat": Decimal("0"),
                        "duration_beats": Decimal("128"),
                        "label": "Master Outro",
                    }
                ],
            },
            name="Karkaisu",
            label="Track: Karkaisu",
            node_id="track_song",
            metadata={"active": True},
        )

        g.save_json(project_dir / "studio.json")
        record_recent_project(project_dir)

        if render and bounce:
            print("Rendering FULL Master Mix of Karkaisu (SVS v3 + Erhu + Slendro Waterdrops + 24-EDO Hull Tear)...", flush=True)
            ex_m = runner.render_track_against_mixer(
                g, track.id, board.id, name="Karkaisu (Master)", label="Karkaisu (Master)"
            )
            g.save_json(project_dir / "studio.json")
            src_wav = blob_store.path_for(str(ex_m.node.payload["audio_sha256"]))
            out_wav = project_dir / "karkaisu_master.wav"
            pcm, sr = read_audio_file(src_wav)
            target_sec = float(TOTAL_BARS * 4) * 60.0 / float(BPM) + 1.5
            end_f = min(len(pcm), int(round(target_sec * sr)))
            pcm = pcm[:end_f].copy()
            fade_n = min(len(pcm) // 4, int(round(3.0 * sr)))
            if fade_n > 1:
                ramp = (0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fade_n, dtype=np.float32)))).reshape(-1, 1)
                pcm[end_f - fade_n : end_f] *= ramp
            write_audio_file(out_wav, pcm, sr)
            peak = float(np.max(np.abs(pcm)))
            rms_db = 20.0 * np.log10(max(1e-12, float(np.sqrt(np.mean(pcm * pcm)))))
            print(f"DONE -> {out_wav}: {len(pcm)/sr:.2f}s, peak={peak:.4f}, rms={rms_db:.2f} dBFS, clips={int(np.sum(np.abs(pcm)>=0.999))}", flush=True)
    finally:
        wasm_eng.close()
        stem_eng.close()
        svs_eng.close()

    return project_dir


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("project_dir", type=Path, default=Path("~/super-studio-projects/karkaisu"), nargs="?")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()
    build_project(args.project_dir, render=args.render, bounce=args.bounce)


if __name__ == "__main__":
    main()
