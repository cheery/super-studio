#!/usr/bin/env python3
"""Generate *"Ruudun Valossa"* — an intimate 2:00 Finnish baritone folk ballad (100% Super-Instrument 2.0).

Tailored directly for Henri's rich baritone (`models/voices/henri_vocal.wav`, median B2 / 124 Hz,
vocal melody pitched in E3..E4 / B2..D4 sweet spot) backed 100% by our lightweight 58.5M
`WRK-007-light` `StemSynthEngine` (Fingerpicked Acoustic Guitar, Warm Acoustic Piano, Solo Cello,
and Upright Bass — ZERO 4B models, `< 2.5 GB` VRAM total!).

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/generate_ruudun_valossa.py /tmp/ruudun-valossa \
      --render svs --instruments stem_synth --bounce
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
from engine.store import AudioBlobStore

# 88 BPM, 44 bars (176 beats) = exact 120.00 seconds (2:00) in E minor
BPM = 88
KEY = "E minor"
TOTAL_BARS = 44
DEFAULT_SINGER = REPO_ROOT / "models" / "voices" / "henri_vocal.wav"


def _tile(notes: list[dict[str, Any]], cycle_beats: float, repeats: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in range(repeats):
        off = r * cycle_beats
        for n in notes:
            out.append({**n, "start_beat": round(float(n["start_beat"]) + off, 4)})
    return out


def _folk_guitar_4bar(chords: list[tuple[float, list[int]]]) -> list[dict[str, Any]]:
    """Warm Travis-style fingerpicked acoustic guitar arpeggio in E minor."""
    notes: list[dict[str, Any]] = []
    for sb, ch in chords:
        # Bass thumb on 1 & 3, lyrical fingerpicked arpeggio on eighth notes
        pat = [
            (0.0, 2.0, ch[0], 86), (0.5, 1.5, ch[1], 72), (1.0, 1.5, ch[2], 78), (1.5, 1.5, ch[3], 74),
            (2.0, 2.0, ch[0] + 12 if ch[0] < 45 else ch[1], 80), (2.5, 1.5, ch[2], 72), (3.0, 1.2, ch[3], 76), (3.5, 0.9, ch[2], 70),
        ]
        for o, d, p, v in pat:
            notes.append({"start_beat": round(sb + o, 3), "dur_beats": d, "pitch": p, "velocity": v})
    return notes


def _folk_piano_4bar(chords: list[tuple[float, list[int]]]) -> list[dict[str, Any]]:
    """Gentle intimate felt-style acoustic piano supporting the folk guitar."""
    notes: list[dict[str, Any]] = []
    for sb, ch in chords:
        for p in ch:
            notes.append({"start_beat": sb, "dur_beats": 3.8, "pitch": p, "velocity": 70})
        notes.append({"start_beat": sb + 2.0, "dur_beats": 1.8, "pitch": ch[-1] + 12 if ch[-1] < 64 else ch[-1], "velocity": 64})
    return notes


def _folk_bass_4bar(roots: list[tuple[float, int, int]]) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for sb, r, f in roots:
        notes.append({"start_beat": sb, "dur_beats": 2.4, "pitch": r, "velocity": 86})
        notes.append({"start_beat": sb + 2.5, "dur_beats": 1.4, "pitch": f, "velocity": 76})
    return notes


def _folk_cello_12bar() -> list[dict[str, Any]]:
    """Warm singing solo cello countermelody with expressive swells & slides across 12 bars (48b) in E minor."""
    line = [
        (0.0, 3.8, 40), (4.0, 3.8, 48), (8.0, 3.8, 43), (12.0, 3.8, 45),
        (16.0, 2.0, 47), (18.0, 1.8, 48), (20.0, 3.8, 52), (24.0, 3.8, 50), (28.0, 3.8, 47),
        (32.0, 3.8, 48), (36.0, 3.8, 47), (40.0, 3.8, 45), (44.0, 3.8, 43),
    ]
    out: list[dict[str, Any]] = []
    for sb, db, p in line:
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 78}
        if sb in (20.0, 32.0):
            nt["shells"] = [
                {"type": "slide", "in_st": -2.0, "in_beats": 0.35, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"},
                {"type": "vibrato", "depth_cents": 26.0, "rate_hz": 5.2, "delay_frac": 0.25},
            ]
        elif db >= 3.5:
            nt["shells"] = [
                {"type": "swell", "peak_pos": 0.55, "min_gain": 0.55},
                {"type": "vibrato", "depth_cents": 22.0, "rate_hz": 5.0, "delay_frac": 0.3},
            ]
        out.append(nt)
    return out


def _vocal_notes(lyrics: str, spec: list[tuple[float, float, int]]) -> list[dict[str, Any]]:
    notes = []
    for idx, (sb, db, p) in enumerate(spec):
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": db, "pitch": p, "velocity": 96}
        if db >= 2.0 or (idx == len(spec) - 1 and db >= 1.5):
            nt["shells"] = [{"type": "vibrato", "depth_cents": 22.0, "rate_hz": 5.2, "delay_frac": 0.28}]
        notes.append(nt)
    rep = align_lyrics_to_notes(lyrics, notes)
    if rep.status != "exact":
        raise AssertionError(f"1:1 Finnish alignment mismatch on {lyrics!r}: {rep.syllable_count} vs {rep.note_count}")
    return notes


# 9 Poetic Baritone Finnish Folk Lines (E minor: B2=47, C3=48, D3=50, E3=52, F#3=54, G3=55, A3=57, B3=59)
# Tailored right to Henri's warm baritone range (MIDI 47..59)!
FOLK_VOCALS: list[dict[str, Any]] = [
    # --- VERSE 1 (Bars 4..16 = 3 x 4 bars; Em - C - G - D) ---
    {
        "id": "phrase_rv_v1a",
        "name": "Verse 1A · Ulkona pakkanen",
        "lyrics": "[Chorus]\nUlkona pakkanen piirtää ikkunaan jäätä",
        # Ul-ko-na pak-ka-nen piir-tää | ik-ku-naan jää-tä (13)
        "notes": [
            (0.5, 0.75, 52), (1.25, 0.75, 52), (2.0, 0.75, 55),  # Ul-ko-na
            (2.75, 0.75, 54), (3.5, 0.75, 52), (4.25, 1.0, 48),  # pak-ka-nen
            (5.25, 1.0, 52), (6.25, 1.25, 55),  # piir-tää
            (8.25, 0.75, 55), (9.0, 0.75, 54), (9.75, 1.25, 52),  # ik-ku-naan
            (11.5, 1.5, 50), (13.0, 2.5, 47),  # jää-tä
        ],
    },
    {
        "id": "phrase_rv_v1b",
        "name": "Verse 1B · Kupissa kahvi jo jäähtyy",
        "lyrics": "[Chorus]\nKupissa kahvi jo jäähtyy hiljaiseen yöhön",
        # Ku-pis-sa kah-vi jo jääh-tyy | hil-jai-seen yö-hön (13)
        "notes": [
            (0.5, 0.75, 47), (1.25, 0.75, 50), (2.0, 0.75, 52),  # Ku-pis-sa
            (2.75, 1.0, 55), (3.75, 0.75, 54),  # kah-vi
            (4.5, 0.75, 52), (5.25, 1.0, 55), (6.25, 1.25, 52),  # jo jääh-tyy
            (8.25, 0.75, 50), (9.0, 1.0, 52), (10.0, 1.0, 54),  # hil-jai-seen
            (11.25, 1.5, 52), (12.75, 2.5, 50),  # yö-hön
        ],
    },
    {
        "id": "phrase_rv_v1c",
        "name": "Verse 1C · Ruudun sininen valo",
        "lyrics": "[Chorus]\nRuudun sininen valo lämmittää käsiä",
        # Ruu-dun si-ni-nen va-lo | läm-mit-tää kä-si-ä (13)
        "notes": [
            (0.5, 1.0, 52), (1.5, 0.75, 55),  # Ruu-dun
            (2.25, 0.75, 57), (3.0, 0.75, 55), (3.75, 0.75, 54),  # si-ni-nen
            (4.5, 1.25, 52), (5.75, 1.5, 48),  # va-lo
            (8.0, 0.75, 50), (8.75, 0.75, 52), (9.5, 1.25, 55),  # läm-mit-tää
            (11.0, 1.0, 54), (12.0, 1.0, 50), (13.0, 2.5, 52),  # kä-si-ä
        ],
    },
    # --- CHORUS (12 bars = 3 x 4 bars; C - G - D - Em, soaring warmly to B3=59!) ---
    {
        "id": "phrase_rv_cha",
        "name": "Chorus A · Ruudun valossa",
        "lyrics": "[Chorus]\nRuudun valossa sävel herää eloon",
        # Ruu-dun va-los-sa | sä-vel he-rää e-loon (11)
        "notes": [
            (0.5, 1.25, 55), (1.75, 1.0, 57),  # Ruu-dun
            (2.75, 1.0, 59), (3.75, 1.0, 57), (4.75, 2.0, 55),  # va-los-sa (B3!)
            (7.5, 1.0, 54), (8.5, 1.0, 55),  # sä-vel
            (9.5, 1.25, 57), (10.75, 1.25, 55),  # he-rää
            (12.0, 1.25, 54), (13.25, 2.25, 52),  # e-loon
        ],
    },
    {
        "id": "phrase_rv_chb",
        "name": "Chorus B · Oma ääneni kaikuu",
        "lyrics": "[Chorus]\nOma ääneni kaikuu koodin sisältä",
        # O-ma ää-ne-ni kai-kuu | koo-din si-säl-tä (12)
        "notes": [
            (0.5, 1.0, 52), (1.5, 1.0, 55),  # O-ma
            (2.5, 1.25, 59), (3.75, 0.75, 57), (4.5, 1.0, 55),  # ää-ne-ni
            (5.5, 1.0, 57), (6.5, 1.5, 55),  # kai-kuu
            (8.5, 1.0, 54), (9.5, 1.0, 52),  # koo-din
            (10.5, 1.0, 50), (11.5, 1.25, 54), (12.75, 2.5, 52),  # si-säl-tä
        ],
    },
    {
        "id": "phrase_rv_chc",
        "name": "Chorus C · Mutta laulu elää",
        "lyrics": "[Chorus]\nYö on hiljainen, mutta laulu elää",
        # Yö on hil-jai-nen | mut-ta lau-lu e-lää (11)
        "notes": [
            (0.5, 1.25, 55), (1.75, 0.75, 57),  # Yö on
            (2.5, 1.25, 59), (3.75, 1.25, 57), (5.0, 2.0, 55),  # hil-jai-nen
            (7.75, 1.0, 54), (8.75, 1.0, 52),  # mut-ta
            (9.75, 1.25, 55), (11.0, 1.0, 54),  # lau-lu
            (12.0, 1.25, 50), (13.25, 2.5, 52),  # e-lää
        ],
    },
    # --- VERSE 2 (Bars 28..40 = 3 x 4 bars) ---
    {
        "id": "phrase_rv_v2a",
        "name": "Verse 2A · Rivit ja numerot",
        "lyrics": "[Chorus]\nRivit ja numerot kääntyy soinnuiksi yössä",
        # Ri-vit ja nu-me-rot kään-tyy | soin-nuik-si yös-sä (13)
        "notes": [
            (0.5, 0.75, 52), (1.25, 0.75, 52), (2.0, 0.75, 55),  # Ri-vit ja
            (2.75, 0.75, 54), (3.5, 0.75, 52), (4.25, 0.75, 48),  # nu-me-rot
            (5.0, 1.25, 52), (6.25, 1.25, 55),  # kään-tyy
            (8.25, 1.0, 55), (9.25, 0.75, 54), (10.0, 1.0, 52),  # soin-nuik-si
            (11.25, 1.5, 50), (12.75, 2.5, 47),  # yös-sä
        ],
    },
    {
        "id": "phrase_rv_v2b",
        "name": "Verse 2B · Kitara helähtää",
        "lyrics": "[Chorus]\nKitara helähtää, sello vastaa niin syvältä",
        # Ki-ta-ra he-läh-tää | sel-lo vas-taa niin sy-väl-tä (14)
        "notes": [
            (0.5, 0.75, 48), (1.25, 0.75, 50), (2.0, 0.75, 52),  # Ki-ta-ra
            (2.75, 0.75, 55), (3.5, 0.75, 54), (4.25, 1.75, 52),  # he-läh-tää
            (6.75, 0.75, 50), (7.5, 0.75, 52),  # sel-lo
            (8.25, 1.0, 55), (9.25, 1.0, 54),  # vas-taa
            (10.25, 0.75, 52),  # niin
            (11.0, 1.0, 50), (12.0, 1.0, 48), (13.0, 2.5, 47),  # sy-väl-tä
        ],
    },
    {
        "id": "phrase_rv_v2c",
        "name": "Verse 2C · Talven yö kuuntelee",
        "lyrics": "[Chorus]\nTalven yö kuuntelee, kun kone viimein laulaa",
        # Tal-ven yö kuun-te-lee | kun ko-ne vii-mein lau-laa (13)
        "notes": [
            (0.5, 0.75, 52), (1.25, 0.75, 55), (2.0, 1.25, 57),  # Tal-ven yö
            (3.25, 1.0, 55), (4.25, 0.75, 54), (5.0, 1.75, 52),  # kuun-te-lee
            (7.5, 0.75, 48), (8.25, 0.75, 50), (9.0, 0.75, 52),  # kun ko-ne
            (9.75, 1.25, 55), (11.0, 1.0, 54),  # vii-mein
            (12.0, 1.25, 50), (13.25, 2.5, 52),  # lau-laa
        ],
    },
]


def build_ruudun_valossa(
    project_dir: Path | str,
    *,
    singer_ref: Path | None = DEFAULT_SINGER,
    render_mode: str = "guide",  # "guide" | "svs"
    instruments_mode: str = "stem_synth",  # "guide" | "stem_synth" | "acestep"
    svs_model_ref: str = "finnish_svs_v2",
    bounce: bool = False,
) -> dict[str, Any]:
    out_dir = Path(project_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    store = AudioBlobStore(out_dir / "audio")

    eng_map: dict[str, AudioEngine] = {"guide_synth": GuideSynthEngine()}
    if render_mode == "svs":
        from engine.svs_engine import FinnishSVSEngine

        eng_map["finnish_svs"] = FinnishSVSEngine()
    if instruments_mode == "stem_synth":
        from engine.stem_engine import StemSynthEngine

        eng_map["stem_synth"] = StemSynthEngine()
    elif instruments_mode == "acestep":
        from engine.acestep_bridge import AceStepEngine

        eng_map["acestep"] = AceStepEngine()

    runner = StudioRunner(store, engines=eng_map)
    g = ProvenanceGraph()

    bpm_n = g.create_node("decimal", {"value": Decimal(str(BPM)), "unit": "bpm"}, node_id="tag_bpm", name="Project BPM", label="Project BPM")
    key_n = g.create_node("text", {"value": KEY, "language": "", "role": "key"}, node_id="tag_key", name="Project Key", label="Project Key")
    g.bind_tag("project.bpm", bpm_n.id)
    g.bind_tag("project.key", key_n.id)

    # E minor folk ballad progressions: Verse (Em - C - G - D), Chorus (C - G - D - Em)
    v_chords = [
        (0.0, [40, 47, 52, 55]),  # Em
        (4.0, [48, 52, 55, 60]),  # C
        (8.0, [43, 47, 50, 55]),  # G
        (12.0, [50, 54, 57, 62]), # D
    ]
    c_chords = [
        (0.0, [48, 52, 55, 60]),  # C
        (4.0, [43, 47, 50, 55]),  # G
        (8.0, [50, 54, 57, 62]),  # D
        (12.0, [40, 47, 52, 55]), # Em
    ]
    v_roots = [(0.0, 40, 47), (4.0, 36, 43), (8.0, 43, 38), (12.0, 38, 45)]
    c_roots = [(0.0, 36, 43), (4.0, 43, 38), (8.0, 38, 45), (12.0, 40, 47)]

    # Continuous section-length phrases (zero mid-section cuts!)
    g.create_node("phrase", {"name": "Acoustic Guitar · Intro (4 bars)", "length_bars": 4, "notes": _folk_guitar_4bar(v_chords), "lyrics_text": "", "language": "fi"}, node_id="ph_gtr_in", name="Acoustic Guitar · Intro", label="Acoustic Guitar · Intro")
    g.create_node("phrase", {"name": "Acoustic Guitar · Verse (12 bars)", "length_bars": 12, "notes": _tile(_folk_guitar_4bar(v_chords), 16.0, 3), "lyrics_text": "", "language": "fi"}, node_id="ph_gtr_v", name="Acoustic Guitar · Verse", label="Acoustic Guitar · Verse")
    g.create_node("phrase", {"name": "Acoustic Guitar · Chorus (12 bars)", "length_bars": 12, "notes": _tile(_folk_guitar_4bar(c_chords), 16.0, 3), "lyrics_text": "", "language": "fi"}, node_id="ph_gtr_c", name="Acoustic Guitar · Chorus", label="Acoustic Guitar · Chorus")
    g.create_node("phrase", {"name": "Acoustic Piano · Chorus (12 bars)", "length_bars": 12, "notes": _tile(_folk_piano_4bar(c_chords), 16.0, 3), "lyrics_text": "", "language": "fi"}, node_id="ph_pno_c", name="Acoustic Piano · Chorus", label="Acoustic Piano · Chorus")
    g.create_node("phrase", {"name": "Upright Bass · Verse (12 bars)", "length_bars": 12, "notes": _tile(_folk_bass_4bar(v_roots), 16.0, 3), "lyrics_text": "", "language": "fi"}, node_id="ph_bass_v", name="Upright Bass · Verse", label="Upright Bass · Verse")
    g.create_node("phrase", {"name": "Upright Bass · Chorus (12 bars)", "length_bars": 12, "notes": _tile(_folk_bass_4bar(c_roots), 16.0, 3), "lyrics_text": "", "language": "fi"}, node_id="ph_bass_c", name="Upright Bass · Chorus", label="Upright Bass · Chorus")
    g.create_node("phrase", {"name": "Solo Cello · Countermelody (12 bars)", "length_bars": 12, "notes": _folk_cello_12bar(), "lyrics_text": "", "language": "fi"}, node_id="ph_cello", name="Solo Cello · Countermelody", label="Solo Cello · Countermelody")

    for vp in FOLK_VOCALS:
        lyr_n = g.create_node("text", {"value": vp["lyrics"], "language": "fi", "role": "lyrics"}, name="", label=f"Lyrics: {vp['name']}")
        notes = _vocal_notes(vp["lyrics"], vp["notes"])
        g.create_node("phrase", {"name": vp["name"], "length_bars": 4, "notes": notes, "lyrics_text": "", "lyrics_node_id": lyr_n.id, "language": "fi"}, node_id=vp["id"], name=vp["name"], label=vp["name"])

    svs_eng = "finnish_svs" if render_mode == "svs" else "guide_synth"
    inst_eng = instruments_mode if instruments_mode in eng_map else "guide_synth"

    def _inst_v(vid: str, name: str, stem_cls: str, tail_s: float) -> None:
        g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": f"dry studio {stem_cls} via Super-Instrument 2.0 Stem Synth",
                "engine_id": inst_eng,
                "model_ref": "stem_synth_v1" if inst_eng == "stem_synth" else "stage2_xl_super",
                "default_params": {"instrument": stem_cls, "steps": 24, "guidance_scale": 2.0, "tail_sec": tail_s},
            },
            node_id=vid,
            name=name,
            label=name,
        )

    _inst_v("v_guitar", "Acoustic Guitar (Stem 2.0)", "acoustic_guitar", 2.0)
    _inst_v("v_piano", "Warm Acoustic Piano (Stem 2.0)", "piano", 2.2)
    _inst_v("v_bass", "Upright Bass (Stem 2.0)", "bass", 1.5)
    _inst_v("v_cello", "Solo Cello (Stem 2.0)", "cello", 2.2)

    svs_pl: dict[str, Any] = {
        "name": "Henri · Baritone (SVS v2 Flow)",
        "role": "vocal",
        "caption": "warm intimate Finnish baritone via 79M SVS v2 + Flow-Matching Expression",
        "engine_id": "finnish_svs",
        "model_ref": svs_model_ref,
        "default_params": {
            "steps": 24,
            "guidance_scale": 2.2,
            "solver": "midpoint",
            "expression_mode": "flow",
            "expression_strength": 0.65,
            "expr_cfg": 1.5,
        },
    }
    if singer_ref is not None and singer_ref.is_file():
        svs_pl["reference_audio_path"] = str(singer_ref.resolve())
    g.create_node("voice", svs_pl, node_id="v_vocal", name="Henri Baritone (SVS v2)", label="Henri Baritone (SVS v2)")

    # Render all 9 SVS v2 baritone vocal clips
    vox: dict[str, str] = {}
    for idx, vp in enumerate(FOLK_VOCALS):
        print(f"[ruudun] Vocal {idx + 1}/9 `{vp['name']}` via `{svs_eng}`...", flush=True)
        vox[vp["id"]] = runner.render_realization(g, vp["id"], "v_vocal", engine_id=svs_eng, seed=1100 + idx).node.id

    # Render all 7 100% Super-Instrument 2.0 stem clips (concurrent-safe < 2.5 GB VRAM!)
    print(f"[ruudun] Rendering 7 folk stems via `{inst_eng}`...", flush=True)
    r_gtr_in = runner.render_realization(g, "ph_gtr_in", "v_guitar", engine_id=inst_eng, seed=1201).node.id
    r_gtr_v = runner.render_realization(g, "ph_gtr_v", "v_guitar", engine_id=inst_eng, seed=1202).node.id
    r_gtr_c = runner.render_realization(g, "ph_gtr_c", "v_guitar", engine_id=inst_eng, seed=1203).node.id
    r_pno_c = runner.render_realization(g, "ph_pno_c", "v_piano", engine_id=inst_eng, seed=1204).node.id
    r_bass_v = runner.render_realization(g, "ph_bass_v", "v_bass", engine_id=inst_eng, seed=1205).node.id
    r_bass_c = runner.render_realization(g, "ph_bass_c", "v_bass", engine_id=inst_eng, seed=1206).node.id
    r_cello = runner.render_realization(g, "ph_cello", "v_cello", engine_id=inst_eng, seed=1207).node.id

    for k in ("finnish_svs", "stem_synth", "acestep"):
        if k in eng_map and hasattr(eng_map[k], "close"):
            eng_map[k].close()

    # Intimate Winter Folk Studio Mixer
    fx_room = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["studio_room_send"], "preset": "studio_room_send"}, name="Winter Hall Room", label="Winter Hall Room")
    rg = g.create_node("decimal", {"value": Decimal("-2.0"), "unit": "dB"}, name="")
    rp = g.create_node("decimal", {"value": Decimal("0"), "unit": "pan"}, name="")
    ch_room = g.create_node("mix_channel", {"name": "Studio Room", "channel_key": "studio_room", "gain_node_id": rg.id, "pan_node_id": rp.id, "fx_chain_node_id": fx_room.id, "sends": []}, node_id="ch_room", name="Studio Room", label="Studio Room")

    def _strip(cid: str, name: str, key: str, gain_db: str, pan: str, preset: str, send_lvl: str) -> str:
        gn = g.create_node("decimal", {"value": Decimal(gain_db), "unit": "dB"}, name="")
        pn = g.create_node("decimal", {"value": Decimal(pan), "unit": "pan"}, name="")
        fx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS[preset], "preset": preset}, name="")
        sends = [{"send_id": "s_room", "target_channel_id": ch_room.id, "level_node_id": g.create_node("decimal", {"value": Decimal(send_lvl), "unit": "send"}, name="").id}] if float(send_lvl) > 0 else []
        return g.create_node("mix_channel", {"name": name, "channel_key": key, "gain_db": Decimal(gain_db), "pan": Decimal(pan), "gain_node_id": gn.id, "pan_node_id": pn.id, "fx_chain_node_id": fx.id, "sends": sends, "placements": []}, node_id=cid, name=f"Mix: {name}", label=f"Mix: {name}").id

    ch_vocal = _strip("ch_vocal", "Henri Lead Vocal", "lead_vocal", "4.5", "0.0", "deep_baritone_vocal", "0.20")
    ch_guitar = _strip("ch_guitar", "Acoustic Guitar", "guitar", "-4.5", "-0.26", "warm_piano", "0.22")
    ch_piano = _strip("ch_piano", "Acoustic Piano", "piano", "-5.5", "0.24", "warm_piano", "0.26")
    ch_cello = _strip("ch_cello", "Solo Cello", "cello", "-6.0", "0.18", "warm_piano", "0.30")
    ch_bass = _strip("ch_bass", "Upright Bass", "bass", "-4.5", "0.0", "bass", "0.06")

    mg = g.create_node("decimal", {"value": Decimal("0"), "unit": "dB"}, name="")
    ml = g.create_node("decimal", {"value": Decimal("-14"), "unit": "LUFS"}, name="")
    mfx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["master"], "preset": "master"}, name="Master Bus FX", label="Master Bus FX")
    g.create_node("mix_board", {"name": "Winter Folk Studio Mix", "channel_ids": [ch_vocal, ch_guitar, ch_piano, ch_cello, ch_bass, ch_room.id], "gain_node_id": mg.id, "target_lufs_node_id": ml.id, "fx_chain_node_id": mfx.id, "sends": []}, node_id="mix_master", name="Winter Folk Studio Mix", label="Winter Folk Studio Mix")
    g.bind_tag("project.master", "mix_master")

    g.create_node("curve", {"name": "Outro Folk Fade", "param": "gain_db", "points": [{"beat": 0.0, "value": 0.0, "interp": "linear"}, {"beat": 16.0, "value": -26.0, "interp": "linear"}]}, node_id="curve_outro", name="Outro Folk Fade", label="Outro Folk Fade")

    # Arrangement (44 bars = 176 beats = exact 120.0s at 88 BPM):
    # Intro (0..4) -> Verse 1 (4..16) -> Chorus 1 (16..28) -> Verse 2 (28..40) -> Outro Guitar+Cello (40..44)
    g.create_node(
        "track",
        {
            "name": "Ruudun Valossa · Henri (2:00)",
            "length_bars": TOTAL_BARS,
            "lanes": [
                {"lane_id": "lane_vocal", "label": "Henri Baritone", "default_channel": "lead_vocal"},
                {"lane_id": "lane_guitar", "label": "Acoustic Guitar", "default_channel": "guitar"},
                {"lane_id": "lane_piano", "label": "Acoustic Piano", "default_channel": "piano"},
                {"lane_id": "lane_cello", "label": "Solo Cello", "default_channel": "cello"},
                {"lane_id": "lane_bass", "label": "Upright Bass", "default_channel": "bass"},
                {"lane_id": "lane_auto", "label": "Automation", "default_channel": "master"},
            ],
            "clips": [
                # Intro (Bars 0..4 = beats 0..16): Solo fingerpicked Acoustic Guitar
                {"clip_id": "in_g", "source_node_id": r_gtr_in, "start_beat": 0.0, "lane_id": "lane_guitar", "channel": "guitar"},
                # Verse 1 (Bars 4..16 = beats 16..64): Guitar + Upright Bass + Henri Baritone
                {"clip_id": "v1_g", "source_node_id": r_gtr_v, "start_beat": 16.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v1_b", "source_node_id": r_bass_v, "start_beat": 16.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v1_a", "source_node_id": vox["phrase_rv_v1a"], "start_beat": 16.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "v1_b2", "source_node_id": vox["phrase_rv_v1b"], "start_beat": 32.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "v1_c", "source_node_id": vox["phrase_rv_v1c"], "start_beat": 48.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Chorus (Bars 16..28 = beats 64..112): Full Warm Folk Band (Guitar + Piano + Solo Cello + Bass!)
                {"clip_id": "ch_g", "source_node_id": r_gtr_c, "start_beat": 64.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "ch_p", "source_node_id": r_pno_c, "start_beat": 64.0, "lane_id": "lane_piano", "channel": "piano", "fade_in_sec": 0.4},
                {"clip_id": "ch_ce", "source_node_id": r_cello, "start_beat": 64.0, "lane_id": "lane_cello", "channel": "cello", "fade_in_sec": 0.6},
                {"clip_id": "ch_b", "source_node_id": r_bass_c, "start_beat": 64.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "ch_a", "source_node_id": vox["phrase_rv_cha"], "start_beat": 64.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "ch_b2", "source_node_id": vox["phrase_rv_chb"], "start_beat": 80.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "ch_c", "source_node_id": vox["phrase_rv_chc"], "start_beat": 96.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Verse 2 (Bars 28..40 = beats 112..160): Guitar + Piano + Solo Cello + Bass + Henri!
                {"clip_id": "v2_g", "source_node_id": r_gtr_v, "start_beat": 112.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v2_ce", "source_node_id": r_cello, "start_beat": 112.0, "lane_id": "lane_cello", "channel": "cello", "fade_in_sec": 0.5},
                {"clip_id": "v2_b", "source_node_id": r_bass_v, "start_beat": 112.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v2_a", "source_node_id": vox["phrase_rv_v2a"], "start_beat": 112.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "v2_b2", "source_node_id": vox["phrase_rv_v2b"], "start_beat": 128.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                {"clip_id": "v2_c", "source_node_id": vox["phrase_rv_v2c"], "start_beat": 144.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Outro (Bars 40..44 = beats 160..176): Gentle solo Guitar fading into winter night
                {"clip_id": "out_g", "source_node_id": r_gtr_in, "start_beat": 160.0, "lane_id": "lane_guitar", "channel": "guitar", "fade_out_sec": 2.4},
            ],
            "automations": [
                {"auto_id": "auto_out", "curve_node_id": "curve_outro", "channel": "master", "param": "gain_db", "start_beat": 160.0, "duration_beats": 16.0, "lane_id": "lane_auto"},
            ],
        },
        node_id="track_song",
        name="Ruudun Valossa · Henri (2:00)",
        label="Track: Ruudun Valossa (2:00)",
        metadata={"active": True},
    )

    master_wav: str | None = None
    if bounce:
        print("[ruudun] Rendering full 2-minute Winter Folk Studio Master...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "ruudun_valossa_henri.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)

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
    ap = argparse.ArgumentParser(description="Generate 'Ruudun Valossa' (2:00 Finnish baritone folk ballad, 100% Super-Instrument 2.0).")
    ap.add_argument("project_dir", type=Path)
    ap.add_argument("--singer", type=Path, default=DEFAULT_SINGER)
    ap.add_argument("--render", choices=("guide", "svs"), default="guide")
    ap.add_argument("--instruments", choices=("guide", "stem_synth", "acestep"), default="stem_synth")
    ap.add_argument("--svs-model", default="finnish_svs_v2")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()

    res = build_ruudun_valossa(
        args.project_dir,
        singer_ref=args.singer,
        render_mode=args.render,
        instruments_mode=args.instruments,
        svs_model_ref=args.svs_model,
        bounce=args.bounce,
    )
    print(f"\nGenerated 'Ruudun Valossa' ({res['duration_sec']}s, {res['node_count']} DAG nodes):")
    print(f"  Project: {res['project_dir']}")
    if res["master_wav"]:
        print(f"  Master:  {res['master_wav']}")
    print(f"  Launch:  python3 -m ui --project {res['project_dir']} --port 8787")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
