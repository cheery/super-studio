#!/usr/bin/env python3
"""Generate *"Aikavartijat"* (`~/super-studio-projects/aikavartijat`) — Track 06 of *Murtunut sekunti*!

Starter foundation (~61 s, 20 bars of `13/8` = 130 beats @ 134 BPM, D minor) built directly
from `~/super-studio-projects/toimintarytmit`'s seed `06 · 13/8 Titaanien Marssi (3+3+2+3+2)`:

  - Verbatim `13/8` seed phrases: `Sotatimpani & Taiko` + `Alasin (Rauta)` (`D1/A1/D2`)
  - Dedicated **Aikavartija (Robottiääni)** channel: `finnish_svs_v3` (`fi_bass_folk.flac`) routed
    through `gestate_robot_voice_v1` (Ring-Mod + Metal Throat, `dalek_cylon` / `1978 Kraftwerk` grit!)
    with easy-to-edit draft Finnish Time-Guardian lines (`phrase.lyrics_text`)
  - Dual **Choir** architecture:
      * **Kuoro (SVS 4v Mieskuoro)**: 4-singer `finnish_svs_v3` stereo male choir chanting in 13/8
      * **Katedraalikuoro (`gestate_choir_v1`)**: dark low-tract (`0.28`) formant choir pad with
        phrase-local `knob.vowel` automation (`Mmm -> Oh -> Aah`)
  - Full `13/8` Action Arsenal: `Sotatorvi · Braaam`, `Cyber-Reese Basso`, `Konepaja-Kit`,
    `Djent-Kitara`, `Spiccato-Jouset`, and `Peltilautaset (B20)`

Structure (20 bars of `13/8`, `6.5` beats/bar -> 130 beats ≈ 58.2 s + ~3 s tail ≈ 61 s):
  B01–B04 (b=  0.. 26)  01 · Askeleet Sumussa      — Taiko + Alasin + Katedraalikuoro (vowel swell)
  B05–B08 (b= 26.. 52)  02 · Aikavartija Puhuu     — Robot Voice warnings + Sotatorvi + Reese + Taiko/Alasin
  B09–B12 (b= 52.. 78)  03 · Titaanien Marssi      — Full 13/8 band (Kit + Djent + Spiccato + Brass + SVS 4v Kuoro!)
  B13–B16 (b= 78..104)  04 · Robotti & Kuoro       — Call-and-response between Robot Voice & 4v Choir over full march
  B17–B20 (b=104..130)  05 · Avoin Jatko (Suvanto) — Stripped Taiko/Alasin + Choir + final Robot command (ready to extend!)

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/songs/generate_aikavartijat.py \
      ~/super-studio-projects/aikavartijat --render --bounce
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
from ui.commands import CommandBus, format_command
from ui.server import StudioApp

BPM = 134
KEY = "D minor"
BPB = 6.5  # 13/8 = 6.5 quarter-note beats per bar (3+3+2+3+2 eighths -> 0.0, 1.5, 3.0, 4.0, 5.5)
SEED_PROJECT = Path.home() / "super-studio-projects" / "toimintarytmit" / "studio.json"
ROBOT_SINGER = REPO_ROOT / "models" / "voices" / "fi_bass_folk.flac"
CHOIR_SINGER = REPO_ROOT / "models" / "voices" / "fi_baritone_pop.flac"


def _nt(sb: float, dur: float, pitch: int, vel: int = 100, **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    d.update(extra)
    return d


def _load_seed_13_8() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load verbatim `phrase_06_13_8_taiko` & `phrase_06_13_8_anvil` from `toimintarytmit`."""
    raw = json.loads(SEED_PROJECT.read_text(encoding="utf-8"))
    by_id = {n["id"]: n for n in raw.get("nodes", [])}
    taiko = [
        _nt(float(x["start_beat"]), float(x["dur_beats"]), int(x["pitch"]), int(x.get("velocity", 100)))
        for x in by_id["phrase_06_13_8_taiko"]["payload"]["notes"]
    ]
    anvil = [
        _nt(float(x["start_beat"]), float(x["dur_beats"]), int(x["pitch"]), int(x.get("velocity", 100)))
        for x in by_id["phrase_06_13_8_anvil"]["payload"]["notes"]
    ]
    return taiko, anvil


# ── Draft Lyrics (100% 1:1 Finnish Syllabification — Easy to Edit Later!) ────
ROBOT_MAIN_LYRICS = (
    "Seis kulkija, aika on murtunut\n"
    "luovuta nyt viimeinen sekunti\n"
    "rauta valvoo jokaisen askeleen\n"
    "et pakene, kellot pysähtyy"
)

CHOIR_MARCH_LYRICS = (
    "Aika vaatii velkansa takaisin\n"
    "rauta ei väisty, titaanit marssii\n"
    "kukaan ei karkaa kellon varjosta\n"
    "viimeinen hetki kuuluu vartijoille"
)

ROBOT_CALL_LYRICS = (
    "Seis kulkija, aika on murtunut\n"
    "rauta valvoo jokaisen askeleen"
)

CHOIR_ANSWER_LYRICS = (
    "rauta ei väisty, titaanit marssii\n"
    "viimeinen hetki kuuluu vartijoille"
)

ROBOT_OUTRO_LYRICS = "Palauta sekunti"


def _vocal_robot_main_4bar() -> list[dict[str, Any]]:
    """39 syllables across 4 bars of 13/8 (Dm | Bb | Gm | A5), menacing monotone-declamatory D3..F3."""
    # Bar 0 (10 syl, Dm, 0..6.5): Seis kul-ki-ja, ai-ka on mur-tu-nut
    b0 = [
        (0.0, 0.55, 50, 118), (0.6, 0.45, 50, 110), (1.05, 0.40, 50, 108), (1.5, 0.65, 53, 116),
        (2.4, 0.45, 50, 112), (2.9, 0.45, 50, 108), (3.4, 0.45, 48, 108),
        (4.0, 0.55, 50, 118), (4.6, 0.55, 50, 114), (5.2, 1.05, 45, 118),
    ]
    # Bar 1 (10 syl, Bb, 6.5..13.0): luo-vu-ta nyt vii-mei-nen se-kun-ti
    b1 = [
        (6.5, 0.50, 46, 116), (7.0, 0.45, 46, 110), (7.5, 0.45, 50, 114), (8.0, 0.65, 53, 118),
        (8.9, 0.50, 53, 116), (9.45, 0.45, 50, 112), (9.95, 0.45, 46, 110),
        (10.5, 0.55, 50, 118), (11.1, 0.55, 46, 114), (11.7, 1.05, 46, 118),
    ]
    # Bar 2 (10 syl, Gm, 13.0..19.5): rau-ta val-voo jo-kai-sen as-ke-leen
    b2 = [
        (13.0, 0.55, 43, 116), (13.6, 0.45, 46, 112), (14.1, 0.55, 50, 118), (14.7, 0.60, 50, 116),
        (15.5, 0.45, 46, 112), (16.0, 0.45, 46, 110), (16.5, 0.45, 43, 110),
        (17.0, 0.55, 50, 118), (17.6, 0.55, 46, 114), (18.2, 1.05, 43, 118),
    ]
    # Bar 3 (9 syl, A5/A, 19.5..26.0): et pa-ke-ne, kel-lot py-säh-tyy
    b3 = [
        (19.5, 0.50, 45, 118), (20.05, 0.45, 45, 114), (20.55, 0.45, 48, 114), (21.05, 0.70, 52, 120),
        (22.1, 0.55, 52, 120), (22.7, 0.55, 48, 116),
        (23.5, 0.55, 52, 122), (24.1, 0.55, 52, 120), (24.7, 1.15, 45, 122),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (b0 + b1 + b2 + b3)]


def _vocal_choir_march_4bar() -> list[dict[str, Any]]:
    """41 syllables across 4 bars of 13/8 (Dm | Bb | Gm | A), grand epic male-choir march D3..A3."""
    # Bar 0 (10 syl, Dm): Ai-ka vaa-tii vel-kan-sa ta-kai-sin
    b0 = [
        (0.0, 0.60, 50, 114), (0.65, 0.55, 50, 110), (1.5, 0.65, 53, 118), (2.2, 0.60, 53, 114),
        (3.0, 0.50, 57, 120), (3.5, 0.45, 55, 114), (4.0, 0.50, 53, 116),
        (4.55, 0.45, 50, 114), (5.05, 0.45, 53, 116), (5.55, 0.85, 57, 120),
    ]
    # Bar 1 (10 syl, Bb): rau-ta ei väis-ty, ti-taa-nit mars-sii
    b1 = [
        (6.5, 0.60, 58, 120), (7.15, 0.50, 58, 116), (7.7, 0.45, 53, 114), (8.2, 0.55, 58, 118), (8.8, 0.55, 53, 114),
        (9.5, 0.50, 50, 114), (10.0, 0.60, 53, 118), (10.65, 0.50, 58, 118),
        (11.2, 0.60, 57, 120), (11.85, 0.95, 53, 118),
    ]
    # Bar 2 (10 syl, Gm): ku-kaan ei kar-kaa kel-lon var-jos-ta
    b2 = [
        (13.0, 0.55, 55, 118), (13.6, 0.55, 55, 114), (14.2, 0.45, 58, 116), (14.7, 0.55, 58, 118), (15.3, 0.55, 55, 116),
        (16.0, 0.50, 50, 116), (16.5, 0.50, 55, 118),
        (17.05, 0.55, 58, 120), (17.65, 0.55, 55, 116), (18.25, 1.05, 50, 118),
    ]
    # Bar 3 (11 syl, A): vii-mei-nen het-ki kuu-luu var-ti-joil-le
    b3 = [
        (19.5, 0.50, 57, 120), (20.05, 0.45, 57, 116), (20.55, 0.45, 55, 114), (21.05, 0.55, 57, 120), (21.65, 0.50, 52, 116),
        (22.2, 0.55, 57, 122), (22.8, 0.55, 57, 120),
        (23.5, 0.50, 55, 118), (24.0, 0.50, 57, 122), (24.55, 0.55, 57, 122), (25.15, 1.15, 57, 124),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (b0 + b1 + b2 + b3)]


def _vocal_robot_call_4bar() -> list[dict[str, Any]]:
    """20 syllables on Bars 0 & 2 of 4-bar 13/8 call-and-response (Bars 1 & 3 silent for Choir answer!)."""
    all_n = _vocal_robot_main_4bar()
    # Keep Bar 0 (0..6.5) and Bar 2 (13.0..19.5) verbatim!
    return [n for n in all_n if (float(n["start_beat"]) < 6.5) or (13.0 <= float(n["start_beat"]) < 19.5)]


def _vocal_choir_answer_4bar() -> list[dict[str, Any]]:
    """21 syllables on Bars 1 & 3 of 4-bar 13/8 call-and-response (Bars 0 & 2 silent for Robot call!)."""
    all_n = _vocal_choir_march_4bar()
    return [n for n in all_n if (6.5 <= float(n["start_beat"]) < 13.0) or (float(n["start_beat"]) >= 19.5)]


def _vocal_robot_outro_2bar() -> list[dict[str, Any]]:
    """6 syllables ('Pa-lau-ta se-kun-ti') chilling closing command over 2 bars of 13/8 (13 beats)."""
    return [
        _nt(6.5, 0.65, 50, 116), _nt(7.2, 0.65, 50, 114), _nt(7.9, 0.80, 48, 112),
        _nt(9.5, 0.75, 50, 118), _nt(10.3, 0.75, 45, 116), _nt(11.1, 1.50, 45, 118),
    ]


# ── 13/8 Instrumental Phrases (4 bars = 26 beats, Dm | Bb | Gm | A5) ─────────
# 13/8 stride accents per bar: beats 0.0, 1.5, 3.0, 4.0, 5.5

def _make_choir_pad_13_8() -> list[dict[str, Any]]:
    """4 bars of dark liturgical Cathedral Choir chords locked to 13/8 (Dm | Bb | Gm | A5)."""
    chords = [
        (0.0, [50, 57, 62, 65]),   # Dm
        (6.5, [46, 53, 58, 62]),   # Bb
        (13.0, [43, 50, 55, 58]),  # Gm
        (19.5, [45, 52, 57, 64]),  # A5 (open dramatic fifth)
    ]
    notes: list[dict[str, Any]] = []
    for sb, ps in chords:
        for p in ps:
            notes.append(_nt(sb, 6.25, p, 84))
    return notes


def _make_war_brass_13_8() -> list[dict[str, Any]]:
    """4 bars of colossal 13/8 War Brass Braaam blasts on the heavy iron strides."""
    roots = [
        (0.0, 26, 33),   # D1 + A1
        (6.5, 22, 29),   # Bb0 + F1 -> lift to Bb1(34)+F2(41) for crisp sub punch!
        (13.0, 31, 38),  # G1 + D2
        (19.5, 33, 40),  # A1 + E2
    ]
    roots[1] = (6.5, 34, 41)  # Bb1 + F2
    notes: list[dict[str, Any]] = []
    for sb, r, f in roots:
        # Giant blast on beat 0.0 (3 eighths) + heavy punch on beat 4.0 (3 eighths)
        notes.append(_nt(sb + 0.0, 2.75, r, 118))
        notes.append(_nt(sb + 0.0, 2.75, f, 108))
        notes.append(_nt(sb + 4.0, 2.20, r, 114))
        notes.append(_nt(sb + 4.0, 2.20, f, 104))
    return notes


def _make_reese_13_8() -> list[dict[str, Any]]:
    """4 bars of menacing 13/8 Cyber-Reese bass locked to `3+3+2+3+2` strides."""
    roots = [(0.0, 26, 33), (6.5, 34, 29), (13.0, 31, 38), (19.5, 33, 28)]
    notes: list[dict[str, Any]] = []
    for sb, r, fifth in roots:
        notes.append(_nt(sb + 0.0, 1.35, r, 116))
        notes.append(_nt(sb + 1.5, 1.35, r, 110))
        notes.append(_nt(sb + 3.0, 0.85, fifth, 106))
        notes.append(_nt(sb + 4.0, 1.35, r, 116))
        notes.append(_nt(sb + 5.5, 0.85, fifth, 112))
    return notes


def _make_kit_13_8() -> list[dict[str, Any]]:
    """4 bars of heavy industrial 13/8 Konepaja-Kit (3+3+2+3+2 = 0.0, 1.5, 3.0, 4.0, 5.5)."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        o = bar * BPB
        if bar == 0:
            notes.append(_nt(o, 0.5, 49, 118))
        notes.extend([
            _nt(o + 0.0, 0.25, 36, 124),
            _nt(o + 1.5, 0.25, 38, 120),
            _nt(o + 2.5, 0.25, 36, 98),
            _nt(o + 3.0, 0.25, 36, 118),
            _nt(o + 4.0, 0.25, 38, 122),
            _nt(o + 5.0, 0.25, 36, 104),
            _nt(o + 5.5, 0.25, 38, 118),
            _nt(o + 6.0, 0.25, 45, 112),
        ])
        for eighth in range(13):
            p = 46 if eighth in (5, 12) else 42
            v = 104 if eighth in (0, 3, 6, 8, 11) else 72
            notes.append(_nt(o + eighth * 0.5, 0.22, p, v))
    return notes


def _make_djent_13_8() -> list[dict[str, Any]]:
    """4 bars of syncopated 13/8 low-D iron-march Djent chugs (`3+3+2+3+2`)."""
    roots = [(0.0, 26), (6.5, 34), (13.0, 31), (19.5, 33)]
    notes: list[dict[str, Any]] = []
    for sb, r in roots:
        for off, dur, vel in (
            (0.0, 0.45, 120), (0.5, 0.35, 104), (1.0, 0.35, 108),
            (1.5, 0.45, 118), (2.25, 0.35, 102),
            (3.0, 0.45, 116), (3.5, 0.35, 106),
            (4.0, 0.45, 120), (4.5, 0.35, 106), (5.0, 0.35, 110),
            (5.5, 0.75, 122),
        ):
            notes.append(_nt(sb + off, dur, r, vel))
            notes.append(_nt(sb + off, dur, r + 7, max(82, vel - 10)))
    return notes


def _make_spiccato_13_8() -> list[dict[str, Any]]:
    """4 bars of razor-tight 13/8 Spiccato Strings ostinato (13 eighth notes/bar)."""
    bar_seqs = [
        [62, 65, 69, 62, 65, 69, 62, 69, 62, 65, 69, 70, 69],  # Dm
        [62, 65, 70, 62, 65, 70, 65, 70, 62, 65, 70, 69, 65],  # Bb
        [62, 67, 70, 62, 67, 70, 67, 70, 62, 67, 70, 69, 67],  # Gm
        [64, 69, 73, 64, 69, 73, 69, 73, 64, 69, 73, 74, 73],  # A (leading tone C#!)
    ]
    # Keep Bar 3 open A5 (avoid C# clash if choir sings C or D -> use D/E/A!)
    bar_seqs[3] = [64, 69, 76, 64, 69, 76, 69, 76, 64, 69, 76, 74, 69]
    notes: list[dict[str, Any]] = []
    for bar, seq in enumerate(bar_seqs):
        o = bar * BPB
        for i, p in enumerate(seq):
            v = 108 if i in (0, 3, 6, 8, 11) else 82
            notes.append(_nt(o + i * 0.5, 0.32, p, v))
    return notes


def _make_cymbals_13_8() -> list[dict[str, Any]]:
    """Dramatic B20 bronze cymbal crashes marking the 13/8 bar downbeats."""
    return [
        _nt(0.0, 2.0, 49, 114),
        _nt(13.0, 2.0, 57, 108),
    ]


def _verify_vocal(name: str, notes: list[dict[str, Any]], lyrics: str) -> None:
    syls = syllabify_text(lyrics)
    assert len(syls) == len(notes), f"[{name}] syllable mismatch: {len(syls)} vs {len(notes)} ({syls})"
    rep = align_lyrics_to_notes(lyrics, notes)
    assert rep.status == "exact" and not rep.overflow_syllables, f"[{name}] alignment: {rep}"


def _set_notes(app: StudioApp, pid: str, notes: list[dict[str, Any]], *, extra: dict[str, Any] | None = None) -> None:
    pl = app.graph.get(pid).payload_copy()
    pl["notes"] = notes
    if extra:
        pl.update(extra)
    app.update_node(pid, {"payload": pl})


def build_aikavartijat(project_dir: Path, *, render: bool = True, bounce: bool = True) -> Path:
    taiko_seed, anvil_seed = _load_seed_13_8()

    rob_main = _vocal_robot_main_4bar()
    cho_march = _vocal_choir_march_4bar()
    rob_call = _vocal_robot_call_4bar()
    cho_ans = _vocal_choir_answer_4bar()
    rob_out = _vocal_robot_outro_2bar()

    _verify_vocal("Robot Main", rob_main, ROBOT_MAIN_LYRICS)
    _verify_vocal("Choir March", cho_march, CHOIR_MARCH_LYRICS)
    _verify_vocal("Robot Call", rob_call, ROBOT_CALL_LYRICS)
    _verify_vocal("Choir Answer", cho_ans, CHOIR_ANSWER_LYRICS)
    _verify_vocal("Robot Outro", rob_out, ROBOT_OUTRO_LYRICS)
    print("✓ Verified 1:1 Finnish syllable alignment across all 5 Aikavartijat vocal/choir phrases!")

    if project_dir.exists():
        shutil.rmtree(project_dir)
    app = StudioApp(project_dir)
    bus = CommandBus(app)
    g = app.graph

    # Clean starter template except project + bpm/key
    keep_ids = {n.id for n in g.nodes(kind="project")}
    for tag_k in ("project.bpm", "project.key"):
        tn = g.get_tag_node(tag_k)
        if tn is not None:
            keep_ids.add(tn.id)
    for kind in ("track", "mix_board", "mix_channel", "fx_chain", "realization", "curve", "phrase", "voice", "text", "decimal"):
        for n in list(g.nodes(kind=kind)):
            if n.id not in keep_ids:
                try:
                    g.delete_node(n.id)
                except Exception:
                    pass

    bus.execute(f"node.set #project.bpm {BPM}")
    bus.execute(f'node.set #project.key "{KEY}"')
    g.create_node("text", {"value": "Aikavartijat", "language": "fi", "role": "title"}, name="Song Title", label="Aikavartijat")
    g.create_node(
        "text",
        {
            "value": (
                "Murtunut sekunti — Kappale 06: Aikavartijat (13/8 Titaanien Marssi, 3+3+2+3+2, 134 BPM, D-molli).\n"
                "Kohtaus: Raskaat rautaiset ajanvartijat marssivat vastaan — alasimet ja sotatorvet jyrisevät.\n"
                "Alkurunko (20 tahtia / ~1 min): Robottiääni (finnish_svs_v3 -> Vintage Robot Voice FX), "
                "4-ääninen mieskuoro + Katedraalikuoro (gestate_choir_v1) — sanoitukset ovat helppoja luonnoksia, "
                "jotka voi vaihtaa suoraan Phrase Editorissa!"
            ),
            "language": "fi",
            "role": "story",
        },
        name="Song Notes",
        label="Kohtaus 06 · Aikavartijat",
    )

    # ── 1. Voices ────────────────────────────────────────────────────────────
    r_ref = str(ROBOT_SINGER) if ROBOT_SINGER.is_file() else ""
    c_ref = str(CHOIR_SINGER) if CHOIR_SINGER.is_file() else ""

    v_robot = str(bus.execute(
        f'voice.create name="Aikavartija (Robotti SVS)" role=vocal engine=finnish_svs model=finnish_svs_v3 ref="{r_ref}"'
    ).data["node"]["id"])
    bus.execute(f"voice.update {v_robot} vocal_loudness=0.88 vocal_effort=0.82 vocal_breathiness=0.14")

    v_choir_svs = str(bus.execute(
        f'voice.create name="Kuoro (SVS 4v Mieskuoro)" role=vocal engine=finnish_svs model=finnish_svs_v3 ref="{c_ref}"'
    ).data["node"]["id"])
    bus.execute(f"voice.update {v_choir_svs} choir_voices=4 choir_section=male choir_spread=0.70 vocal_loudness=0.86 vocal_effort=0.78 vocal_breathiness=0.18")

    def mk_wasm(name: str, cart: str, knobs: dict[str, float]) -> str:
        vid = str(bus.execute(f'voice.create name="{name}" role=instrument engine=wasm_synth cartridge={cart}').data["node"]["id"])
        vp = g.get(vid).payload_copy()
        vp["default_params"] = {**dict(vp.get("default_params") or {}), **knobs}
        app.update_node(vid, {"payload": vp})
        return vid

    v_choir_pad = mk_wasm("Katedraalikuoro (WASM)", "gestate_choir_v1", {"vowel": 0.32, "tract": 0.28, "ensemble": 0.74, "breath": 0.22, "vibrato": 0.34, "hall": 0.56})
    v_taiko = mk_wasm("Sotatimpani & Taiko", "gestate_membrane_v1", {"kettle_tune": 0.36, "skin_decay": 0.58, "stick_snap": 0.76, "room_mix": 0.28})
    v_anvil = mk_wasm("Alasin (Rauta)", "gestate_monolith_bell_v1", {"alloy": 0.52, "clang": 0.84, "grit": 0.56, "decay_knob": 0.72, "abyss": 0.44})
    v_brass = mk_wasm("Sotatorvi · Braaam", "gestate_war_brass_v1", {"blare": 0.78, "sub_amt": 0.72, "growl": 0.48, "swell": 0.46, "hall": 0.48})
    v_reese = mk_wasm("Cyber-Reese Basso", "gestate_reese_bass_v1", {"detune": 0.56, "snarl": 0.70, "grit": 0.74, "sub_amt": 0.66, "glide": 0.24})
    v_kit = mk_wasm("Konepaja-Kit (13/8)", "gestate_drums_v1", {"punch": 0.80, "tone": 0.60, "room_mix": 0.22})
    v_djent = mk_wasm("Djent-Kitara (13/8)", "gestate_djent_guitar_v1", {"palm_mute": 0.64, "amp_gain": 0.82, "pick_amt": 0.68, "cab_tone": 0.58, "room_amt": 0.24})
    v_spicc = mk_wasm("Spiccato-Jouset (13/8)", "gestate_string_spiccato_v1", {"bite": 0.74, "tight": 0.76, "section_amt": 0.66, "tone": 0.54, "hall": 0.36})
    v_cym = mk_wasm("Peltilautaset (B20)", "gestate_cymbal_plate_v1", {"plate_bright": 0.64, "turbulence": 0.72, "decay_knob": 0.58})

    # ── 2. Phrases (ALL in native 13/8!) ─────────────────────────────────────
    def mk_phrase(name: str, bars: int, notes: list[dict[str, Any]], *, lyrics: str = "", extra: dict[str, Any] | None = None) -> str:
        pid = str(bus.execute(f'phrase.create name="{name}" bars={bars}').data["node"]["id"])
        ep = {"time_sig": "13/8", **dict(extra or {})}
        if lyrics:
            ep["lyrics_text"] = lyrics
            ep["language"] = "fi"
        _set_notes(app, pid, notes, extra=ep)
        return pid

    p_taiko = mk_phrase("06 · 13/8 Titaanien Marssi (Taiko)", 4, taiko_seed, extra={"view_mode": "steps"})
    p_anvil = mk_phrase("06 · 13/8 Titaanien Alasin", 4, anvil_seed)
    p_kit = mk_phrase("13/8 Konepaja-Kit Marssi", 4, _make_kit_13_8(), extra={"view_mode": "steps"})
    p_cym = mk_phrase("13/8 Peltilautaset", 4, _make_cymbals_13_8())
    p_brass = mk_phrase("13/8 Sotatorvi Braaam", 4, _make_war_brass_13_8())
    p_reese = mk_phrase("13/8 Cyber-Reese Marssi", 4, _make_reese_13_8())
    p_djent = mk_phrase("13/8 Djent Rautamarssi", 4, _make_djent_13_8())
    p_spicc = mk_phrase("13/8 Spiccato Ostinato", 4, _make_spiccato_13_8())
    p_ch_pad = mk_phrase("13/8 Katedraalikuoro (Dm-Bb-Gm-A)", 4, _make_choir_pad_13_8())
    assert bus.execute(f"phrase.add_auto {p_ch_pad} param=knob.vowel beat=0 dur=26 from=0.14 to=0.68").ok

    p_rob_main = mk_phrase("Robotti: Varoitus (Luonnos)", 4, rob_main, lyrics=ROBOT_MAIN_LYRICS)
    p_cho_march = mk_phrase("Kuoro: Titaanien Laulu (Luonnos)", 4, cho_march, lyrics=CHOIR_MARCH_LYRICS)
    p_rob_call = mk_phrase("Robotti: Kutsu (Vuoropuhelu)", 4, rob_call, lyrics=ROBOT_CALL_LYRICS)
    p_cho_ans = mk_phrase("Kuoro: Vastaus (Vuoropuhelu)", 4, cho_ans, lyrics=CHOIR_ANSWER_LYRICS)
    p_rob_out = mk_phrase("Robotti: Palauta Sekunti", 2, rob_out, lyrics=ROBOT_OUTRO_LYRICS)

    # ── 3. Mixer Channels (With Vintage Robot Voice FX Module!) ──────────────
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, name=lbl, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"preset": preset, "modules": mods}, name=lbl, label=lbl).id

    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Aikahalli (Send)",
            "channel_key": "time_hall",
            "is_bus": True,
            "gain_node_id": _dec(-4.0, "dB", "Hall Gain"),
            "pan_node_id": _dec(0.0, "pan", "Hall Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 160},
                    {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 2.2},
                ],
                "custom",
                "Aikahalli FX",
            ),
        },
        node_id="ch_hall",
        name="Aikahalli (Send)",
    ).id

    def mk_ch(cid: str, key: str, name: str, gain_db: float, pan: float, send_lv: float, fx_mods: list[dict[str, Any]]) -> str:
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
                        "level_node_id": _dec(send_lv, "send", f"{name} Hall"),
                    }
                ],
            },
            node_id=cid,
            name=name,
        ).id

    # Signature Robot Voice channel with `gestate_robot_voice_v1` (Ring-Mod + Metal Throat)!
    ch_robot = mk_ch("ch_robot_voice", "robot_voice", "Aikavartija (Robot FX)", 2.8, 0.0, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 110},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.5, "attack_ms": 6.0, "release_ms": 90.0},
        {
            "type": "wasm_fx",
            "enabled": True,
            "cartridge_id": "gestate_robot_voice_v1",
            "knobs": {"wet": 0.90, "carrier": 0.30, "metallic": 0.74, "crunch": 0.56},
        },
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 2.2, "high_db": 1.6},
    ])
    ch_choir_svs = mk_ch("ch_choir_svs", "choir_svs", "Kuoro (SVS 4v)", 3.2, 0.0, 0.36, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 2.0, "high_db": 1.8},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.0, "attack_ms": 10.0, "release_ms": 120.0},
    ])
    def _duckers(thr: float, rat: float, atk: float, rel: float) -> list[dict[str, Any]]:
        return [
            {"type": "comp", "enabled": True, "threshold_db": thr, "ratio": rat, "attack_ms": atk, "release_ms": rel, "sidechain_node_id": "ch_robot_voice"},
            {"type": "comp", "enabled": True, "threshold_db": thr, "ratio": rat, "attack_ms": atk + 2.0, "release_ms": rel + 20.0, "sidechain_node_id": "ch_choir_svs"},
        ]

    ch_choir_pad = mk_ch("ch_choir_pad", "choir_pad", "Katedraalikuoro", -5.8, 0.0, 0.42, [
        {"type": "hpf", "enabled": True, "freq_hz": 140},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": -1.2, "high_db": 1.2},
        *_duckers(-28.0, 4.5, 12.0, 170.0),
    ])
    ch_brass = mk_ch("ch_war_brass", "war_brass", "Sotatorvi · Braaam", -6.2, 0.0, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 32},
        {"type": "eq3", "enabled": True, "low_db": 1.0, "mid_db": -0.5, "high_db": 1.0},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 2.4, "attack_ms": 14.0, "release_ms": 150.0},
        *_duckers(-28.0, 5.0, 8.0, 150.0),
    ])
    ch_spicc = mk_ch("ch_spiccato", "spiccato", "Spiccato-Jouset", -6.5, -0.26, 0.26, [
        {"type": "hpf", "enabled": True, "freq_hz": 140},
        {"type": "eq3", "enabled": True, "low_db": -1.2, "mid_db": 0.5, "high_db": 1.4},
        *_duckers(-27.0, 4.0, 10.0, 150.0),
    ])
    ch_djent = mk_ch("ch_djent", "djent", "Djent-Kitara", -6.8, 0.26, 0.16, [
        {"type": "hpf", "enabled": True, "freq_hz": 90},
        {"type": "eq3", "enabled": True, "low_db": 0.0, "mid_db": 0.4, "high_db": 0.8},
        {"type": "drive", "enabled": True, "amount": 0.14},
        *_duckers(-28.0, 5.0, 6.0, 135.0),
    ])
    ch_reese = mk_ch("ch_reese", "reese", "Cyber-Reese Basso", -5.6, 0.0, 0.08, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.4, "mid_db": -1.4, "high_db": 0.4},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.2, "attack_ms": 8.0, "release_ms": 100.0},
        *_duckers(-27.0, 4.5, 8.0, 140.0),
    ])
    ch_anvil = mk_ch("ch_anvil", "anvil", "Alasin (Rauta)", -3.8, 0.18, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 110},
        {"type": "eq3", "enabled": True, "low_db": -1.0, "mid_db": 0.4, "high_db": -1.0},
    ])
    ch_taiko = mk_ch("ch_taiko", "taiko", "Sotatimpani & Taiko", -1.4, -0.06, 0.26, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.6, "mid_db": 0.0, "high_db": 0.8},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.6, "attack_ms": 12.0, "release_ms": 130.0},
    ])
    ch_kit = mk_ch("ch_kit", "kit", "Konepaja-Kit (13/8)", -2.0, 0.0, 0.16, [
        {"type": "hpf", "enabled": True, "freq_hz": 34},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.8, "attack_ms": 8.0, "release_ms": 95.0},
        {"type": "drive", "enabled": True, "amount": 0.14},
    ])
    ch_cym = mk_ch("ch_cym", "cymbals", "Peltilautaset (B20)", -5.5, -0.22, 0.30, [
        {"type": "hpf", "enabled": True, "freq_hz": 220},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Aikavartijat Master",
            "channel_ids": [ch_robot, ch_choir_svs, ch_choir_pad, ch_brass, ch_spicc, ch_djent, ch_reese, ch_anvil, ch_taiko, ch_kit, ch_cym, ch_hall],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-12.5, "LUFS", "Target LUFS"),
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
        name="Aikavartijat Master",
    )
    g.bind_tag("project.master", "mix_master")

    # ── 4. Track Layout (20 Bars of 13/8 = 130 Beats @ 134 BPM ≈ 58.2s) ──────
    lanes = [
        {"lane_id": "robot_voice", "label": "Aikavartija (Robot FX)", "default_channel": "robot_voice"},
        {"lane_id": "choir_svs", "label": "Kuoro (SVS 4v)", "default_channel": "choir_svs"},
        {"lane_id": "choir_pad", "label": "Katedraalikuoro (WASM)", "default_channel": "choir_pad"},
        {"lane_id": "war_brass", "label": "Sotatorvi · Braaam", "default_channel": "war_brass"},
        {"lane_id": "spiccato", "label": "Spiccato-Jouset", "default_channel": "spiccato"},
        {"lane_id": "djent", "label": "Djent-Kitara", "default_channel": "djent"},
        {"lane_id": "reese", "label": "Cyber-Reese Basso", "default_channel": "reese"},
        {"lane_id": "anvil", "label": "Alasin (Rauta)", "default_channel": "anvil"},
        {"lane_id": "taiko", "label": "Sotatimpani & Taiko", "default_channel": "taiko"},
        {"lane_id": "kit", "label": "Konepaja-Kit (13/8)", "default_channel": "kit"},
        {"lane_id": "cymbals", "label": "Peltilautaset (B20)", "default_channel": "cymbals"},
    ]
    markers = [
        {"beat": 0, "label": "01 · Askeleet Sumussa (13/8)", "color": "#38BDF8"},
        {"beat": 26, "label": "02 · Aikavartija Puhuu (Robot FX)", "color": "#F59E0B"},
        {"beat": 52, "label": "03 · Titaanien Marssi (+Kuoro)", "color": "#EF4444"},
        {"beat": 78, "label": "04 · Robotti & Kuoro (Vuoropuhelu)", "color": "#A855F7"},
        {"beat": 104, "label": "05 · Avoin Jatko (Suvanto)", "color": "#94A3B8"},
    ]
    main_tr = g.create_node(
        "track",
        {"name": "Aikavartijat", "length_bars": 20, "time_sig": "13/8", "markers": markers, "lanes": lanes, "clips": []},
        node_id="track_song",
        name="Aikavartijat",
        metadata={"active": True},
    )
    g.bind_tag("project.active_track", main_tr.id)
    g.bind_tag("project.arrangement", main_tr.id)

    def add_clip(cid: str, src_id: str, lane: str, beat: float, *, gain_db: float = 0.0, fade_in: float = 0.0, fade_out: float = 0.0) -> None:
        tp = g.get(main_tr.id).payload_copy()
        cl: dict[str, Any] = {
            "clip_id": cid,
            "source_node_id": src_id,
            "realization_id": src_id,
            "lane_id": lane,
            "channel": lane,
            "start_beat": str(int(beat) if float(beat).is_integer() else beat),
            "gain_db": str(gain_db),
        }
        if fade_in > 0:
            cl["fade_in_sec"] = str(fade_in)
        if fade_out > 0:
            cl["fade_out_sec"] = str(fade_out)
        tp["clips"] = list(tp.get("clips") or []) + [cl]
        g.update_node(main_tr.id, payload=tp)

    def ren(pid: str, vid: str, seed: int = 42) -> str:
        r = bus.execute(format_command("render.run", pid, vid, seed=seed))
        assert r.ok, f"Render failed ({pid}, {vid}): {r.error}"
        nid = str(r.data["node"]["id"])
        m = r.data["node"]["payload"].get("metrics") or {}
        print(f"  [RENDER] {g.get(pid).name:32s} -> {nid} (eng={m.get('engine_id')} oct={m.get('oct_fold')} gen={m.get('gen_sec')}s)")
        return nid

    if render:
        print("\n=== Phase 1: Render 13/8 WASM Arsenal ===")
        r_taiko = ren(p_taiko, v_taiko)
        r_anvil = ren(p_anvil, v_anvil)
        r_kit = ren(p_kit, v_kit)
        r_cym = ren(p_cym, v_cym)
        r_brass = ren(p_brass, v_brass)
        r_reese = ren(p_reese, v_reese)
        r_djent = ren(p_djent, v_djent)
        r_spicc = ren(p_spicc, v_spicc)
        r_ch_pad = ren(p_ch_pad, v_choir_pad)

        print("\n=== Phase 2: Render Finnish SVS v3 Robot Voice & 4-Voice Male Choir ===")
        r_rob_main = ren(p_rob_main, v_robot)
        r_cho_march = ren(p_cho_march, v_choir_svs)
        r_rob_call = ren(p_rob_call, v_robot)
        r_cho_ans = ren(p_cho_ans, v_choir_svs)
        r_rob_out = ren(p_rob_out, v_robot)

        # 01 · Askeleet Sumussa (b=0..26)
        add_clip("s1_taiko", r_taiko, "taiko", 0.0)
        add_clip("s1_anvil", r_anvil, "anvil", 0.0)
        add_clip("s1_pad", r_ch_pad, "choir_pad", 0.0, fade_in=0.6)

        # 02 · Aikavartija Puhuu (b=26..52)
        add_clip("s2_robot", r_rob_main, "robot_voice", 26.0)
        add_clip("s2_taiko", r_taiko, "taiko", 26.0)
        add_clip("s2_anvil", r_anvil, "anvil", 26.0)
        add_clip("s2_brass", r_brass, "war_brass", 26.0, gain_db=-1.5)
        add_clip("s2_reese", r_reese, "reese", 26.0, gain_db=-1.0)
        add_clip("s2_pad", r_ch_pad, "choir_pad", 26.0, gain_db=-1.5)

        # 03 · Titaanien Marssi (b=52..78)
        add_clip("s3_choir", r_cho_march, "choir_svs", 52.0)
        add_clip("s3_pad", r_ch_pad, "choir_pad", 52.0)
        add_clip("s3_taiko", r_taiko, "taiko", 52.0)
        add_clip("s3_kit", r_kit, "kit", 52.0)
        add_clip("s3_cym", r_cym, "cymbals", 52.0)
        add_clip("s3_anvil", r_anvil, "anvil", 52.0)
        add_clip("s3_brass", r_brass, "war_brass", 52.0)
        add_clip("s3_reese", r_reese, "reese", 52.0)
        add_clip("s3_djent", r_djent, "djent", 52.0)
        add_clip("s3_spicc", r_spicc, "spiccato", 52.0)

        # 04 · Robotti & Kuoro — Vuoropuhelu (b=78..104)
        add_clip("s4_robot", r_rob_call, "robot_voice", 78.0, gain_db=0.5)
        add_clip("s4_choir", r_cho_ans, "choir_svs", 78.0, gain_db=0.5)
        add_clip("s4_pad", r_ch_pad, "choir_pad", 78.0)
        add_clip("s4_taiko", r_taiko, "taiko", 78.0)
        add_clip("s4_kit", r_kit, "kit", 78.0)
        add_clip("s4_cym", r_cym, "cymbals", 78.0)
        add_clip("s4_anvil", r_anvil, "anvil", 78.0)
        add_clip("s4_brass", r_brass, "war_brass", 78.0)
        add_clip("s4_reese", r_reese, "reese", 78.0)
        add_clip("s4_djent", r_djent, "djent", 78.0)
        add_clip("s4_spicc", r_spicc, "spiccato", 78.0)

        # 05 · Avoin Jatko / Suvanto (b=104..130)
        add_clip("s5_taiko", r_taiko, "taiko", 104.0, gain_db=-1.5, fade_out=1.5)
        add_clip("s5_anvil", r_anvil, "anvil", 104.0, gain_db=-1.0)
        add_clip("s5_pad", r_ch_pad, "choir_pad", 104.0, fade_out=1.8)
        add_clip("s5_robot", r_rob_out, "robot_voice", 117.0)

    app._save()

    out_wav = project_dir / "aikavartijat_master.wav"
    if render and bounce:
        print("\n=== Phase 3: Bounce Master Mix ===")
        ex = app.runner.render_track_against_mixer(g, main_tr.id, "mix_master")
        shutil.copy2(ex.audio_path, out_wav)
        print(f"✓ Master bounced: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB, dur={ex.node.payload.get('duration_sec')}s)")
    app._save()
    return out_wav


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate Track 06 'Aikavartijat' starter from toimintarytmit 13/8 seed")
    ap.add_argument("project_dir", type=Path, nargs="?", default=Path.home() / "super-studio-projects" / "aikavartijat")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()
    build_aikavartijat(args.project_dir.expanduser(), render=args.render, bounce=args.bounce)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
