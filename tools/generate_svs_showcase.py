#!/usr/bin/env python3
"""Generate a complete 2-minute Super Studio A/B project comparing Finnish SVS 2.0 vs. ACE-Step Stage 5.

Song: *"Yön Kirkas Kaiku"* — 116 BPM, D minor, 58 bars (~2:00 exact):
  - Intro (8 bars) -> Verse 1 (12 bars) -> Chorus 1 (12 bars, nested) ->
    Verse 2 (12 bars) -> Chorus 2 (12 bars, nested) -> Outro Fade (2 bars + tail)
  - Shared instruments (`Piano`, `Upright Bass`, `Warm Strings`) + 9 Finnish vocal phrases
    verified strictly 1:1 syllable-to-note (`align_lyrics_to_notes().status == "exact"`).
  - Two parallel full-song Arrangements (`Full Song · SVS 2.0 Vocal` vs. `Full Song · ACE-Step Vocal`)
    and two MixBoards (`Studio Mix` + `Dry Vocal Check`) for instant 1-click A/B in Super Studio UI.

Usage:
  # Instant (< 2s) offline playable project with guide realizations:
  python3 tools/generate_svs_showcase.py /tmp/svs-vs-acestep

  # Render SVS 2.0 vocals locally (requires ./models/finnish_svs_v1.pt):
  python3 tools/generate_svs_showcase.py /tmp/svs-vs-acestep --render svs

  # Full A/B render (SVS 2.0 + ACE-Step Stage 5 vocals + ACE-Step instruments) + 2-min master bounces:
  python3 tools/generate_svs_showcase.py /tmp/svs-vs-acestep --render ab --bounce

  # Open in Super Studio UI:
  python3 -m ui --project /tmp/svs-vs-acestep --port 8787
"""
from __future__ import annotations

import argparse
import shutil
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from core import ProvenanceGraph
from engine.finnish import align_lyrics_to_notes, syllabify_text
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.protocol import AudioEngine, GuideSynthEngine
from engine.runner import StudioRunner
from engine.store import AudioBlobStore


# ---------------------------------------------------------------------------
# Musical Material: "Yön Kirkas Kaiku" (116 BPM, D minor, 58 bars = 120.00 s)
# ---------------------------------------------------------------------------

BPM = 116
KEY = "D minor"
TOTAL_BARS = 58  # 58 * 4 = 232 beats @ 116 BPM = 120.000 seconds exact!


def _chord_arp_notes(chords: list[tuple[float, list[int]]]) -> list[dict[str, Any]]:
    """Build flowing 4-bar acoustic piano arpeggio/chord notes."""
    out: list[dict[str, Any]] = []
    for bar_start, pitches in chords:
        # Low root on beat 0, warm triad pulse + melodic top motion
        out.append({"start_beat": bar_start, "dur_beats": 2.0, "pitch": pitches[0], "velocity": 84})
        out.append({"start_beat": bar_start + 0.5, "dur_beats": 1.5, "pitch": pitches[1], "velocity": 78})
        out.append({"start_beat": bar_start + 1.0, "dur_beats": 1.5, "pitch": pitches[2], "velocity": 82})
        out.append({"start_beat": bar_start + 2.0, "dur_beats": 2.0, "pitch": pitches[0], "velocity": 80})
        out.append({"start_beat": bar_start + 2.5, "dur_beats": 1.5, "pitch": pitches[3], "velocity": 86})
        out.append({"start_beat": bar_start + 3.0, "dur_beats": 1.0, "pitch": pitches[2], "velocity": 78})
    return out


def _bass_pattern(roots: list[tuple[float, int, int]]) -> list[dict[str, Any]]:
    """Build 4-bar melodic upright bass notes (`(bar_beat, root_midi, fifth_or_walk_midi)`)."""
    out: list[dict[str, Any]] = []
    for b0, r, w in roots:
        out.append({"start_beat": b0, "dur_beats": 2.5, "pitch": r, "velocity": 92})
        out.append({"start_beat": b0 + 2.5, "dur_beats": 0.5, "pitch": r, "velocity": 78})
        out.append({"start_beat": b0 + 3.0, "dur_beats": 1.0, "pitch": w, "velocity": 86})
    return out


def _strings_pad(chords: list[tuple[float, list[int]]]) -> list[dict[str, Any]]:
    """Build sustained 4-bar legato string ensemble harmonies with gentle breath swells."""
    out: list[dict[str, Any]] = []
    for b0, ps in chords:
        for p in ps:
            out.append({
                "start_beat": b0,
                "dur_beats": 3.85,
                "pitch": p,
                "velocity": 76,
                "shells": [{"type": "swell", "peak_pos": 0.55, "min_gain": 0.62}],
            })
    return out


def _vocal_phrase_notes(lyrics: str, raw_notes: list[tuple[float, float, int]]) -> list[dict[str, Any]]:
    """Attach exact Finnish syllables 1:1 to melody notes and assert zero T04 overflow."""
    syls = syllabify_text(lyrics)
    if len(syls) != len(raw_notes):
        raise ValueError(f"Syllable-note mismatch for {lyrics!r}: {len(syls)} syls ({syls}) vs {len(raw_notes)} notes")
    notes = []
    for idx, ((sb, db, p), s) in enumerate(zip(raw_notes, syls)):
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 94, "syllable": s}
        if db >= 2.0 or (idx == len(raw_notes) - 1 and db >= 1.5):
            nt["shells"] = [{"type": "vibrato", "depth_cents": 24.0, "rate_hz": 5.4, "delay_frac": 0.25}]
        notes.append(nt)
    rep = align_lyrics_to_notes(lyrics, notes)
    if rep.status != "exact":
        raise AssertionError(f"Expected exact alignment for {lyrics!r}, got {rep.status}")
    return notes


# 9 Finnish vocal phrases (each 4 bars = 16 beats @ 116 BPM ≈ 8.28 s) in D minor (A3..D5 alto/baritone friendly)
VOCAL_PHRASES: list[dict[str, Any]] = [
    # Verse 1 (Dm - Bb - F - C)
    {
        "id": "phrase_vox_v1a",
        "name": "Verse 1A · Hiljainen ilta",
        "lyrics": "[Chorus]\nHiljainen ilta saapuu kaupunkiin",
        "notes": [
            (1.0, 1.0, 62), (2.0, 1.0, 65), (3.0, 1.5, 64),  # Hil-jai-nen
            (4.5, 1.0, 62), (5.5, 1.5, 60),  # il-ta
            (8.0, 1.5, 62), (9.5, 1.5, 65),  # saa-puu
            (11.0, 1.5, 67), (12.5, 1.0, 65), (13.5, 2.0, 64),  # kau-pun-kiin
        ],
    },
    {
        "id": "phrase_vox_v1b",
        "name": "Verse 1B · Valot piirtää",
        "lyrics": "[Chorus]\nValot piirtää varjot ikkunaan",
        "notes": [
            (1.0, 1.0, 62), (2.0, 1.5, 65),  # Va-lot
            (4.0, 1.5, 67), (5.5, 1.5, 65),  # piir-tää
            (8.0, 1.0, 64), (9.0, 1.5, 62),  # var-jot
            (11.0, 1.0, 60), (12.0, 1.0, 62), (13.0, 2.5, 62),  # ik-ku-naan
        ],
    },
    {
        "id": "phrase_vox_v1c",
        "name": "Verse 1C · Tuuli kantaa",
        "lyrics": "[Chorus]\nTuuli kantaa äänen yöhön päin",
        "notes": [
            (1.0, 1.5, 65), (2.5, 1.0, 67),  # Tuu-li
            (4.0, 1.5, 69), (5.5, 1.5, 67),  # kan-taa
            (8.0, 1.5, 65), (9.5, 1.5, 64),  # ää-nen
            (11.0, 1.5, 65), (12.5, 1.0, 64), (13.5, 2.0, 62),  # yö-hön päin
        ],
    },
    # Chorus (Dm - Bb - F - C -> soaring hooks, reused in Chorus 1 & Chorus 2!)
    {
        "id": "phrase_vox_ch_a",
        "name": "Chorus A · Yön kirkas kaiku",
        "lyrics": "[Chorus]\nYön kirkas kaiku soi nyt meissä",
        "notes": [
            (0.5, 1.5, 69),  # Yön
            (2.0, 1.0, 70), (3.0, 1.5, 69),  # kir-kas
            (5.0, 1.5, 67), (6.5, 1.5, 65),  # kai-ku
            (8.5, 1.5, 67), (10.0, 1.0, 69),  # soi nyt
            (11.5, 1.5, 67), (13.0, 2.5, 65),  # meis-sä
        ],
    },
    {
        "id": "phrase_vox_ch_b",
        "name": "Chorus B · Läpi talven",
        "lyrics": "[Chorus]\nLaulan läpi talven hämärän",
        "notes": [
            (0.5, 1.5, 72), (2.0, 1.5, 70),  # Lau-lan
            (4.0, 1.0, 69), (5.0, 1.5, 67),  # lä-pi
            (7.5, 1.5, 65), (9.0, 1.5, 67),  # tal-ven
            (11.0, 1.0, 69), (12.0, 1.0, 67), (13.0, 2.5, 65),  # hä-mä-rän
        ],
    },
    {
        "id": "phrase_vox_ch_c",
        "name": "Chorus C · Tähti syttyy",
        "lyrics": "[Chorus]\nTähti syttyy tummaan taivaaseen",
        "notes": [
            (0.5, 1.5, 69), (2.0, 1.5, 67),  # Täh-ti
            (4.0, 1.5, 65), (5.5, 1.5, 64),  # syt-tyy
            (8.0, 1.5, 65), (9.5, 1.5, 67),  # tum-maan
            (11.0, 1.5, 69), (12.5, 1.0, 65), (13.5, 2.2, 62),  # tai-vaa-seen
        ],
    },
    # Verse 2 (Dm - Gm - C - A7/Dm)
    {
        "id": "phrase_vox_v2a",
        "name": "Verse 2A · Jäätynyt ranta",
        "lyrics": "[Chorus]\nJäätynyt ranta kuulee askeleet",
        "notes": [
            (1.0, 1.5, 65), (2.5, 1.0, 64), (3.5, 1.0, 62),  # Jää-ty-nyt
            (5.0, 1.5, 65), (6.5, 1.5, 67),  # ran-ta
            (8.5, 1.5, 69), (10.0, 1.0, 67),  # kuu-lee
            (11.5, 1.0, 65), (12.5, 1.0, 64), (13.5, 2.0, 62),  # as-ke-leet
        ],
    },
    {
        "id": "phrase_vox_v2b",
        "name": "Verse 2B · Sävel nousee",
        "lyrics": "[Chorus]\nSävel nousee yli kattojen",
        "notes": [
            (1.0, 1.0, 62), (2.0, 1.5, 65),  # Sä-vel
            (4.0, 1.5, 67), (5.5, 1.5, 69),  # nou-see
            (8.0, 1.0, 67), (9.0, 1.5, 65),  # y-li
            (11.0, 1.0, 64), (12.0, 1.0, 65), (13.0, 2.5, 67),  # kat-to-jen
        ],
    },
    {
        "id": "phrase_vox_v2c",
        "name": "Verse 2C · Aamu odottaa",
        "lyrics": "[Chorus]\nAamu odottaa jo kaukana",
        "notes": [
            (1.0, 1.5, 69), (2.5, 1.0, 67),  # Aa-mu
            (4.0, 1.0, 65), (5.0, 1.0, 64), (6.0, 1.5, 65),  # o-dot-taa
            (8.5, 1.5, 67),  # jo
            (10.5, 1.5, 65), (12.0, 1.0, 64), (13.0, 2.5, 62),  # kau-ka-na
        ],
    },
]


def build_svs_showcase_graph() -> ProvenanceGraph:
    """Construct the canonical 2-minute *Yön Kirkas Kaiku* ProvenanceGraph (ready for any render mode)."""
    g = ProvenanceGraph()

    # Global project tags
    bpm_node = g.create_node("decimal", {"value": Decimal(str(BPM)), "unit": "bpm"}, node_id="tag_bpm", name="Project BPM", label="Project BPM")
    key_node = g.create_node("text", {"value": KEY, "language": "", "role": "key"}, node_id="tag_key", name="Project Key", label="Project Key")
    g.bind_tag("project.bpm", bpm_node.id)
    g.bind_tag("project.key", key_node.id)

    # Instrumental phrases (4 bars each in D minor: Dm - Bb - F - C)
    dm_chords = [
        (0.0, [50, 57, 62, 65]),  # Dm
        (4.0, [46, 53, 58, 62]),  # Bb
        (8.0, [48, 53, 57, 60]),  # F/C
        (12.0, [48, 55, 60, 64]),  # C
    ]
    chorus_chords = [
        (0.0, [50, 57, 62, 69]),  # Dm (open high A)
        (4.0, [46, 58, 62, 65]),  # Bb
        (8.0, [53, 57, 60, 65]),  # F
        (12.0, [48, 55, 60, 67]),  # C
    ]

    def _tile_notes(notes: list[dict[str, Any]], cycle_beats: float, repeats: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for r in range(repeats):
            off = r * cycle_beats
            for n in notes:
                item: dict[str, Any] = {
                    "start_beat": round(float(n["start_beat"]) + off, 4),
                    "dur_beats": float(n["dur_beats"]),
                    "pitch": int(n["pitch"]),
                    "velocity": int(n["velocity"]),
                }
                if n.get("shells"):
                    item["shells"] = [dict(s) for s in n["shells"]]
                out.append(item)
        return out

    # Section-length continuous instrument phrases (zero mid-section cuts; rendered with +1.5-2.2s release tails!)
    piano_v_4 = _chord_arp_notes(dm_chords)
    piano_c_4 = _chord_arp_notes(chorus_chords)
    bass_4 = _bass_pattern([(0.0, 38, 45), (4.0, 34, 41), (8.0, 41, 45), (12.0, 36, 40)])
    strings_4 = _strings_pad([(0.0, [57, 62, 65]), (4.0, [58, 62, 65]), (8.0, [57, 60, 65]), (12.0, [55, 60, 64])])

    g.create_node(
        "phrase",
        {"name": "Piano · Intro (8 bars)", "length_bars": 8, "notes": _tile_notes(piano_v_4, 16.0, 2), "lyrics_text": "", "language": "fi"},
        node_id="phrase_piano_intro",
        name="Piano · Intro (8 bars)",
        label="Piano · Intro (8 bars)",
    )
    g.create_node(
        "phrase",
        {"name": "Piano · Verse (12 bars)", "length_bars": 12, "notes": _tile_notes(piano_v_4, 16.0, 3), "lyrics_text": "", "language": "fi"},
        node_id="phrase_piano_verse",
        name="Piano · Verse (12 bars)",
        label="Piano · Verse (12 bars)",
    )
    g.create_node(
        "phrase",
        {"name": "Piano · Chorus (12 bars)", "length_bars": 12, "notes": _tile_notes(piano_c_4, 16.0, 3), "lyrics_text": "", "language": "fi"},
        node_id="phrase_piano_chorus",
        name="Piano · Chorus (12 bars)",
        label="Piano · Chorus (12 bars)",
    )
    g.create_node(
        "phrase",
        {
            "name": "Bass · Section (12 bars)",
            "length_bars": 12,
            "notes": _tile_notes(bass_4, 16.0, 3),
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="phrase_bass_main",
        name="Bass · Section (12 bars)",
        label="Bass · Section (12 bars)",
    )
    g.create_node(
        "phrase",
        {
            "name": "Strings · Warm Pad (12 bars)",
            "length_bars": 12,
            "notes": _tile_notes(strings_4, 16.0, 3),
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="phrase_strings_pad",
        name="Strings · Warm Pad (12 bars)",
        label="Strings · Warm Pad (12 bars)",
    )

    # 9 Vocal Phrases (canonical lyrics nodes + verified 1:1 Finnish syllable notes)
    for vp in VOCAL_PHRASES:
        lyr_node = g.create_node(
            "text",
            {"value": vp["lyrics"], "language": "fi", "role": "lyrics"},
            name="",
            label=f"Lyrics: {vp['name']}",
        )
        notes = _vocal_phrase_notes(vp["lyrics"], vp["notes"])
        g.create_node(
            "phrase",
            {
                "name": vp["name"],
                "length_bars": 4,
                "notes": notes,
                "lyrics_text": "",
                "lyrics_node_id": lyr_node.id,
                "language": "fi",
            },
            node_id=vp["id"],
            name=vp["name"],
            label=vp["name"],
        )

    # Voices: 3 Instruments + 2 Parallel Vocal Engines (SVS 2.0 vs. ACE-Step Stage 5 XL)
    def _make_voice(
        vid: str,
        name: str,
        role: str,
        caption: str,
        engine_id: str,
        model_ref: str,
        params: dict[str, Any],
    ) -> None:
        cap_node = g.create_node("text", {"value": caption, "language": "en", "role": "caption"}, name="", label=f"{name} Caption")
        g.create_node(
            "voice",
            {
                "name": name,
                "role": role,
                "caption": "",
                "caption_node_id": cap_node.id,
                "engine_id": engine_id,
                "model_ref": model_ref,
                "default_params": params,
            },
            node_id=vid,
            name=name,
            label=name,
        )

    _make_voice(
        "voice_piano",
        "Acoustic Piano (Stage 2 XL)",
        "instrument",
        "solo acoustic grand piano, rich natural piano tone, clean studio recording, single instrument only",
        "acestep",
        "stage2_xl_super",
        {"steps": 24, "guidance_scale": 2.0, "decoder_scale": 1.0, "use_adg": True, "shift": 3.0, "tail_sec": 2.0},
    )
    _make_voice(
        "voice_bass",
        "Upright Double Bass (Stage 2 XL)",
        "instrument",
        "solo deep acoustic double bass, warm plucked and bowed upright bass only, clean studio recording, single instrument only",
        "acestep",
        "stage2_xl_super",
        {"steps": 24, "guidance_scale": 2.0, "decoder_scale": 1.0, "use_adg": True, "shift": 3.0, "tail_sec": 1.5},
    )
    _make_voice(
        "voice_strings",
        "Warm Strings (Stage 2 XL)",
        "instrument",
        "solo expressive warm legato cello and acoustic strings, clean studio recording, single instrument only",
        "acestep",
        "stage2_xl_super",
        {"steps": 24, "guidance_scale": 2.0, "decoder_scale": 1.0, "use_adg": True, "shift": 3.0, "tail_sec": 2.2},
    )
    _make_voice(
        "voice_vocal_svs",
        "Finnish Lead · SVS 2.0 (79M)",
        "vocal",
        "dry studio Finnish alto singing voice via lightweight 79M flow-matching SVS 2.0",
        "finnish_svs",
        "finnish_svs_v2",
        {"steps": 24, "guidance_scale": 2.05, "solver": "midpoint", "expression_mode": "auto", "humanize": 0.60},
    )
    _make_voice(
        "voice_vocal_acestep",
        "Finnish Lead · ACE-Step Stage 5 (4B)",
        "vocal",
        "solo expressive warm female alto pop singing voice in finnish, crisp native finnish articulation, clean dry studio acapella vocals only, no instruments",
        "acestep",
        "stage5_fi_vocal_xl",
        {"steps": 32, "guidance_scale": 2.6, "decoder_scale": 0.85, "lyric_lora_scale": 1.0, "use_adg": True, "shift": 3.0},
    )

    # MixBoard 1: Studio Mix (Piano, Bass, Strings, Lead Vocal + Studio Room Send + Master Bus)
    fx_room = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["studio_room_send"], "preset": "studio_room_send"}, name="Studio Room FX", label="Studio Room FX")
    room_gain = g.create_node("decimal", {"value": Decimal("-2.5"), "unit": "dB"}, name="")
    room_pan = g.create_node("decimal", {"value": Decimal("0"), "unit": "pan"}, name="")
    ch_room = g.create_node(
        "mix_channel",
        {"name": "Studio Room", "channel_key": "studio_room", "gain_node_id": room_gain.id, "pan_node_id": room_pan.id, "fx_chain_node_id": fx_room.id, "sends": []},
        node_id="ch_room",
        name="Studio Room (Send)",
        label="Studio Room",
    )

    def _make_strip(cid: str, name: str, key: str, gain_db: str, pan: str, preset: str, room_send: str) -> str:
        gn = g.create_node("decimal", {"value": Decimal(gain_db), "unit": "dB"}, name="")
        pn = g.create_node("decimal", {"value": Decimal(pan), "unit": "pan"}, name="")
        fx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS[preset], "preset": preset}, name="")
        sends = []
        if float(room_send) > 0:
            sn = g.create_node("decimal", {"value": Decimal(room_send), "unit": "send"}, name="")
            sends.append({"send_id": "s_room", "target_channel_id": ch_room.id, "level_node_id": sn.id})
        ch = g.create_node(
            "mix_channel",
            {"name": name, "channel_key": key, "gain_db": Decimal(gain_db), "pan": Decimal(pan), "gain_node_id": gn.id, "pan_node_id": pn.id, "fx_chain_node_id": fx.id, "sends": sends, "placements": []},
            node_id=cid,
            name=f"Mix: {name}",
            label=f"Mix: {name}",
        )
        return ch.id

    ch_piano = _make_strip("ch_piano", "Piano", "piano", "-5.5", "-0.20", "warm_piano", "0.18")
    ch_bass = _make_strip("ch_bass", "Bass", "bass", "-4.5", "0.0", "bass", "0.04")
    ch_strings = _make_strip("ch_strings", "Strings", "strings", "-7.5", "0.24", "warm_piano", "0.26")
    ch_vocal = _make_strip("ch_vocal", "Lead Vocal", "lead_vocal", "3.0", "0.0", "finnish_vocal", "0.20")

    m_gain = g.create_node("decimal", {"value": Decimal("0"), "unit": "dB"}, name="")
    m_lufs = g.create_node("decimal", {"value": Decimal("-14"), "unit": "LUFS"}, name="")
    m_fx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["master"], "preset": "master"}, name="Master Bus FX", label="Master Bus FX")
    mix_master = g.create_node(
        "mix_board",
        {"name": "Studio Mix (Room + Master)", "channel_ids": [ch_piano, ch_bass, ch_strings, ch_vocal, ch_room.id], "gain_node_id": m_gain.id, "target_lufs_node_id": m_lufs.id, "fx_chain_node_id": m_fx.id, "sends": []},
        node_id="mix_master",
        name="Studio Mix",
        label="Studio Mix",
    )

    # MixBoard 2: Dry A/B Vocal Check (no reverb send -> hear raw vocal timbre & dryness cleanly!)
    ch_piano_dry = _make_strip("ch_piano_dry", "Piano (Dry)", "piano", "-4.0", "-0.15", "warm_piano", "0.0")
    ch_bass_dry = _make_strip("ch_bass_dry", "Bass (Dry)", "bass", "-4.5", "0.0", "bass", "0.0")
    ch_strings_dry = _make_strip("ch_strings_dry", "Strings (Dry)", "strings", "-7.0", "0.20", "warm_piano", "0.0")
    ch_vocal_dry = _make_strip("ch_vocal_dry", "Lead Vocal (Dry)", "lead_vocal", "1.0", "0.0", "finnish_vocal", "0.0")
    m_gain_dry = g.create_node("decimal", {"value": Decimal("0"), "unit": "dB"}, name="")
    m_lufs_dry = g.create_node("decimal", {"value": Decimal("-14"), "unit": "LUFS"}, name="")
    m_fx_dry = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["master"], "preset": "master"}, name="")
    g.create_node(
        "mix_board",
        {"name": "Dry Vocal A/B Stage", "channel_ids": [ch_piano_dry, ch_bass_dry, ch_strings_dry, ch_vocal_dry], "gain_node_id": m_gain_dry.id, "target_lufs_node_id": m_lufs_dry.id, "fx_chain_node_id": m_fx_dry.id, "sends": []},
        node_id="mix_dry",
        name="Dry Vocal A/B Stage",
        label="Dry Vocal A/B Stage",
    )
    g.bind_tag("project.master", mix_master.id)

    # Automation Curves: Intro strings fade-in + Outro master fade-out
    g.create_node(
        "curve",
        {
            "name": "Strings Intro Swell",
            "param": "gain_db",
            "points": [
                {"beat": 0.0, "value": -18.0, "interp": "linear"},
                {"beat": 16.0, "value": 0.0, "interp": "linear"},
            ],
        },
        node_id="curve_strings_swell",
        name="Strings Intro Swell",
        label="Strings Intro Swell",
    )
    g.create_node(
        "curve",
        {
            "name": "Outro Master Fade",
            "param": "gain_db",
            "points": [
                {"beat": 0.0, "value": 0.0, "interp": "linear"},
                {"beat": 12.0, "value": -24.0, "interp": "linear"},
            ],
        },
        node_id="curve_outro_fade",
        name="Outro Master Fade",
        label="Outro Master Fade",
    )

    g._undo_stack.clear()
    g._redo_stack.clear()
    return g


def populate_showcase_project(
    project_dir: Path | str,
    *,
    render_mode: str = "guide",  # "guide" | "svs" | "acestep" | "ab"
    instruments_mode: str = "auto",  # "auto" | "guide" | "acestep"
    svs_model_ref: str = "finnish_svs_v2",
    bounce: bool = False,
    reference_audio: Path | None = None,
    engines: dict[str, AudioEngine] | None = None,
) -> dict[str, Any]:
    """Build and render the 2-minute A/B Super Studio project on disk."""
    out_dir = Path(project_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    eng_map: dict[str, AudioEngine] = {"guide_synth": GuideSynthEngine()}
    if engines:
        eng_map.update(engines)
    else:
        if render_mode in ("svs", "ab"):
            from engine.svs_engine import FinnishSVSEngine

            eng_map["finnish_svs"] = FinnishSVSEngine()
        if render_mode in ("acestep", "ab") or instruments_mode == "acestep":
            from engine.acestep_bridge import AceStepEngine

            eng_map["acestep"] = AceStepEngine()
        if instruments_mode == "stem_synth":
            from engine.stem_engine import StemSynthEngine

            eng_map["stem_synth"] = StemSynthEngine()

    store = AudioBlobStore(out_dir / "audio")
    runner = StudioRunner(store, engines=eng_map)
    g = build_svs_showcase_graph()

    # Optional zero-shot reference vocal path & SVS checkpoint override
    v_svs = g.get("voice_vocal_svs")
    pl = dict(v_svs.payload)
    changed_svs = False
    if svs_model_ref and svs_model_ref != pl.get("model_ref"):
        pl["model_ref"] = svs_model_ref
        changed_svs = True
    if reference_audio is not None and reference_audio.is_file():
        pl["reference_audio_path"] = str(reference_audio.resolve())
        changed_svs = True
    if changed_svs:
        g.update_node("voice_vocal_svs", pl)

    if instruments_mode == "stem_synth":
        inst_eng = "stem_synth"
        for vid, inst_cls in (("voice_piano", "piano"), ("voice_bass", "bass"), ("voice_strings", "strings")):
            vn = g.get(vid)
            vpl = dict(vn.payload)
            vpl["engine_id"] = "stem_synth"
            vpl["model_ref"] = "stem_synth_v1"
            dp = dict(vpl.get("default_params") or {})
            dp["instrument"] = inst_cls
            vpl["default_params"] = dp
            g.update_node(vid, vpl)
    elif instruments_mode == "acestep" or (instruments_mode == "auto" and render_mode in ("acestep", "ab")):
        inst_eng = "acestep"
    else:
        inst_eng = "guide_synth"
    svs_eng = "finnish_svs" if render_mode in ("svs", "ab") else "guide_synth"
    ace_eng = "acestep" if render_mode in ("acestep", "ab") else "guide_synth"

    # 1. Render all 9 SVS 2.0 vocal clips FIRST, then release SVS VRAM cleanly (T06 safety)
    svs_clips: dict[str, str] = {}
    for idx, vp in enumerate(VOCAL_PHRASES):
        pid = vp["id"]
        print(f"[showcase] SVS vocal {idx + 1}/9 `{vp['name']}` via `{svs_eng}`...", flush=True)
        svs_clips[pid] = runner.render_realization(g, pid, "voice_vocal_svs", engine_id=svs_eng, seed=200 + idx).node.id
    svs_backend = eng_map.get("finnish_svs")
    if svs_backend is not None and hasattr(svs_backend, "close"):
        svs_backend.close()

    # 2. Render 5 continuous section-length instrument clips (+ release tails) + 9 ACE-Step vocals (T06)
    print(f"[showcase] Rendering 5 continuous section-length instrument clips via `{inst_eng}`...", flush=True)
    r_piano_in = runner.render_realization(g, "phrase_piano_intro", "voice_piano", engine_id=inst_eng, seed=100).node.id
    r_piano_v = runner.render_realization(g, "phrase_piano_verse", "voice_piano", engine_id=inst_eng, seed=101).node.id
    r_piano_c = runner.render_realization(g, "phrase_piano_chorus", "voice_piano", engine_id=inst_eng, seed=102).node.id
    r_bass = runner.render_realization(g, "phrase_bass_main", "voice_bass", engine_id=inst_eng, seed=103).node.id
    r_strings = runner.render_realization(g, "phrase_strings_pad", "voice_strings", engine_id=inst_eng, seed=104).node.id

    ace_clips: dict[str, str] = {}
    for idx, vp in enumerate(VOCAL_PHRASES):
        pid = vp["id"]
        print(f"[showcase] ACE-Step vocal {idx + 1}/9 `{vp['name']}` via `{ace_eng}`...", flush=True)
        ace_clips[pid] = runner.render_realization(g, pid, "voice_vocal_acestep", engine_id=ace_eng, seed=300 + idx).node.id
    ace_backend = eng_map.get("acestep")
    if ace_backend is not None and hasattr(ace_backend, "close"):
        ace_backend.close()

    # 3. Build reusable 12-bar nested Chorus sub-tracks (continuous 12-bar instruments + 3 vocal hooks)
    def _build_chorus_track(tid: str, label: str, vox_map: dict[str, str]) -> str:
        clips = [
            # Continuous 12-bar Piano + Bass + Strings (zero mid-chorus cuts; tails ring smoothly into next section!)
            {"clip_id": "pc_full", "source_node_id": r_piano_c, "start_beat": 0.0, "lane_id": "lane_piano", "channel": "piano"},
            {"clip_id": "bc_full", "source_node_id": r_bass, "start_beat": 0.0, "lane_id": "lane_bass", "channel": "bass"},
            {"clip_id": "sc_full", "source_node_id": r_strings, "start_beat": 0.0, "lane_id": "lane_strings", "channel": "strings", "fade_in_sec": 0.35},
            # 3 x 4-bar Lead Vocal hook
            {"clip_id": "vc1", "source_node_id": vox_map["phrase_vox_ch_a"], "start_beat": 0.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
            {"clip_id": "vc2", "source_node_id": vox_map["phrase_vox_ch_b"], "start_beat": 16.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
            {"clip_id": "vc3", "source_node_id": vox_map["phrase_vox_ch_c"], "start_beat": 32.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
        ]
        g.create_node(
            "track",
            {
                "name": label,
                "length_bars": 12,
                "lanes": [
                    {"lane_id": "lane_vocal", "label": "Lead Vocal", "default_channel": "lead_vocal"},
                    {"lane_id": "lane_piano", "label": "Piano", "default_channel": "piano"},
                    {"lane_id": "lane_bass", "label": "Bass", "default_channel": "bass"},
                    {"lane_id": "lane_strings", "label": "Strings", "default_channel": "strings"},
                ],
                "clips": clips,
                "automations": [],
            },
            node_id=tid,
            name=label,
            label=f"Section: {label}",
        )
        return tid

    ch_track_svs = _build_chorus_track("track_chorus_svs", "Chorus · SVS 2.0 (12 bars)", svs_clips)
    ch_track_ace = _build_chorus_track("track_chorus_acestep", "Chorus · ACE-Step (12 bars)", ace_clips)

    # 4. Build two parallel 58-bar (~2:00) Full Song Arrangements (seamless overlapping section tails!)
    four_bar_sec = round(16.0 * 60.0 / float(BPM), 4)
    outro_trim_sec = round(8.0 * 60.0 / float(BPM), 4)

    def _build_full_song_track(tid: str, label: str, vox_map: dict[str, str], chorus_tid: str) -> str:
        clips: list[dict[str, Any]] = [
            # Intro (Bars 0..8 = beats 0..32): continuous 8-bar Piano (+2.0s tail into Verse 1!), soft Bass + Strings swell
            {"clip_id": "p_in", "source_node_id": r_piano_in, "start_beat": 0.0, "lane_id": "lane_piano", "channel": "piano"},
            {"clip_id": "b_in", "source_node_id": r_bass, "start_beat": 16.0, "lane_id": "lane_bass", "channel": "bass", "trim_end_sec": round(four_bar_sec + 1.2, 4), "fade_in_sec": 0.25, "fade_out_sec": 0.8},
            {"clip_id": "s_in", "source_node_id": r_strings, "start_beat": 16.0, "lane_id": "lane_strings", "channel": "strings", "trim_end_sec": round(four_bar_sec + 1.8, 4), "fade_in_sec": 0.6, "fade_out_sec": 1.4},
            # Verse 1 (Bars 8..20 = beats 32..80): continuous 12-bar Piano + Bass (zero mid-verse cuts!)
            {"clip_id": "p_v1", "source_node_id": r_piano_v, "start_beat": 32.0, "lane_id": "lane_piano", "channel": "piano"},
            {"clip_id": "b_v1", "source_node_id": r_bass, "start_beat": 32.0, "lane_id": "lane_bass", "channel": "bass"},
            {"clip_id": "v_1a", "source_node_id": vox_map["phrase_vox_v1a"], "start_beat": 32.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
            {"clip_id": "v_1b", "source_node_id": vox_map["phrase_vox_v1b"], "start_beat": 48.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
            {"clip_id": "v_1c", "source_node_id": vox_map["phrase_vox_v1c"], "start_beat": 64.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
            # Chorus 1 (Bars 20..32 = beats 80..128, nested!)
            {"clip_id": "chorus_1", "source_node_id": chorus_tid, "start_beat": 80.0, "lane_id": "lane_sections", "channel": ""},
            # Verse 2 (Bars 32..44 = beats 128..176): continuous 12-bar Piano + Bass + gentle pre-chorus Strings swell
            {"clip_id": "p_v2", "source_node_id": r_piano_v, "start_beat": 128.0, "lane_id": "lane_piano", "channel": "piano"},
            {"clip_id": "b_v2", "source_node_id": r_bass, "start_beat": 128.0, "lane_id": "lane_bass", "channel": "bass"},
            {"clip_id": "s_v2c", "source_node_id": r_strings, "start_beat": 160.0, "lane_id": "lane_strings", "channel": "strings", "trim_end_sec": round(four_bar_sec + 1.5, 4), "fade_in_sec": 0.9, "fade_out_sec": 1.2},
            {"clip_id": "v_2a", "source_node_id": vox_map["phrase_vox_v2a"], "start_beat": 128.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
            {"clip_id": "v_2b", "source_node_id": vox_map["phrase_vox_v2b"], "start_beat": 144.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
            {"clip_id": "v_2c", "source_node_id": vox_map["phrase_vox_v2c"], "start_beat": 160.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
            # Chorus 2 (Bars 44..56 = beats 176..224, nested!)
            {"clip_id": "chorus_2", "source_node_id": chorus_tid, "start_beat": 176.0, "lane_id": "lane_sections", "channel": ""},
            # Outro (Bars 56..58 = beats 224..232, fades out cleanly at 2:00)
            {"clip_id": "p_out", "source_node_id": r_piano_in, "start_beat": 224.0, "lane_id": "lane_piano", "channel": "piano", "trim_end_sec": outro_trim_sec, "fade_out_sec": 1.8},
            {"clip_id": "s_out", "source_node_id": r_strings, "start_beat": 224.0, "lane_id": "lane_strings", "channel": "strings", "trim_end_sec": outro_trim_sec, "fade_in_sec": 0.3, "fade_out_sec": 2.0},
        ]
        automations = [
            {"auto_id": "auto_str_in", "curve_node_id": "curve_strings_swell", "channel": "strings", "param": "gain_db", "start_beat": 16.0, "duration_beats": 16.0, "lane_id": "lane_auto"},
            {"auto_id": "auto_outro", "curve_node_id": "curve_outro_fade", "channel": "master", "param": "gain_db", "start_beat": 220.0, "duration_beats": 12.0, "lane_id": "lane_auto"},
        ]
        g.create_node(
            "track",
            {
                "name": label,
                "length_bars": TOTAL_BARS,
                "lanes": [
                    {"lane_id": "lane_vocal", "label": "Lead Vocal", "default_channel": "lead_vocal"},
                    {"lane_id": "lane_sections", "label": "Chorus Sections", "default_channel": ""},
                    {"lane_id": "lane_piano", "label": "Piano", "default_channel": "piano"},
                    {"lane_id": "lane_bass", "label": "Bass", "default_channel": "bass"},
                    {"lane_id": "lane_strings", "label": "Strings", "default_channel": "strings"},
                    {"lane_id": "lane_auto", "label": "Automation", "default_channel": "master"},
                ],
                "clips": clips,
                "automations": automations,
            },
            node_id=tid,
            name=label,
            label=f"Track: {label}",
            metadata={"active": True},
        )
        return tid

    _build_full_song_track("track_song_svs", "Full Song · SVS 2.0 Vocal (2:00)", svs_clips, ch_track_svs)
    _build_full_song_track("track_song_acestep", "Full Song · ACE-Step Vocal (2:00)", ace_clips, ch_track_ace)

    bounced: dict[str, str] = {}
    if bounce:
        print("[showcase] Rendering full 2-minute Track x Mixer master bounces...", flush=True)
        b_svs = runner.render_track_against_mixer(g, "track_song_svs", "mix_master")
        b_ace = runner.render_track_against_mixer(g, "track_song_acestep", "mix_master")
        svs_out = out_dir / "bounce_svs_2_0.wav"
        shutil.copy2(b_svs.audio_path, svs_out)
        bounced["svs_master"] = str(svs_out)
        bounced["acestep_master"] = str(b_ace.audio_path)

    g._undo_stack.clear()
    g._redo_stack.clear()
    studio_json = out_dir / "studio.json"
    g.save_json(studio_json)

    duration_sec = round(TOTAL_BARS * 4 * 60.0 / float(BPM), 2)
    return {
        "project_dir": str(out_dir),
        "studio_json": str(studio_json),
        "bpm": BPM,
        "key": KEY,
        "bars": TOTAL_BARS,
        "duration_sec": duration_sec,
        "render_mode": render_mode,
        "node_count": len(g.nodes()),
        "bounced": bounced,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate a 2-minute Super Studio SVS 2.0 vs. ACE-Step Stage 5 A/B project.")
    ap.add_argument("project_dir", type=Path, help="Output Super Studio project directory (e.g. /tmp/svs-vs-acestep)")
    ap.add_argument("--render", choices=("guide", "svs", "acestep", "ab"), default="guide", help="Which vocal engines to render now")
    ap.add_argument("--instruments", choices=("auto", "guide", "acestep", "stem_synth"), default="auto", help="Instrument engine override")
    ap.add_argument("--svs-model", default="finnish_svs_v2", help="SVS checkpoint ref/path (e.g. finnish_svs_v2 or finnish_svs_v1)")
    ap.add_argument("--bounce", action="store_true", help="Also render full 2-minute Track x Mixer stereo bounces for both A/B tracks")
    ap.add_argument("--reference-audio", type=Path, default=None, help="Optional 2-6s reference WAV/FLAC for zero-shot SVS timbre")
    args = ap.parse_args()

    res = populate_showcase_project(
        args.project_dir,
        render_mode=args.render,
        instruments_mode=args.instruments,
        svs_model_ref=args.svs_model,
        bounce=args.bounce,
        reference_audio=args.reference_audio,
    )
    print(f"\nGenerated 2-minute A/B Super Studio project ({res['duration_sec']}s, {res['node_count']} DAG nodes):")
    print(f"  Project: {res['project_dir']}")
    if res["bounced"]:
        for k, v in res["bounced"].items():
            print(f"  Bounce ({k}): {v}")
    print(f"  Launch:  python3 -m ui --project {res['project_dir']} --port 8787")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
