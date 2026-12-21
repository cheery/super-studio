#!/usr/bin/env python3
"""Generate *"Kettu Juoksi Yli Järven"* — a peaceful, cheerful 2:00 Finnish winter folk song!

Built directly from Henri's tapped melody in `/tmp/kettu-juoksi/studio.json` (`phrase_0019`,
29 notes in bright B major: `F#-E-D#-C#-D#-E-G#-F#` x2, `F#-F#-B` x2, `F#-E-D#-E-C#-C#-B`)!

100% Super-Instrument 2.0 (`Stem Synth v1` Acoustic Guitar, Felt Piano, Upright Bass,
Solo Violin, Playful Woodwind, Warm Cello, Soft Strings + `SVS 2.0 v2` singing in Henri's
clear storytelling baritone `henri_vocal_gritty.wav` right in his relaxed B2–B3 sweet spot!).

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/generate_kettu_juoksi.py /tmp/kettu-juoksi-full --bounce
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

BPM = Decimal("112")  # Peaceful, joyful Nordic winter-folk lilt (1 bar = 2.143s)
KEY = "B major"
DEFAULT_SINGER = REPO_ROOT / "models" / "voices" / "henri_vocal_gritty.wav"

# ── Henri's EXACT 29-note melody from `/tmp/kettu-juoksi/studio.json` (`phrase_0019`, B major) ──
# Stored at original treble pitch (B4=71 .. B5=83); transpose -24 for Henri's relaxed B2..B3 baritone,
# -12 for warm Violin (B3..B4), and 0 for sparkling Woodwind/Flute!
# (Only final note dur gently extended 0.5 -> 1.5 beats so the sung tonic phrase rings out naturally.)
HENRI_FOX_MELODY: list[tuple[float, float, int]] = [
    # Line 1 (bars 1-2, 8 notes): Ket-tu juok-si y-li jär-ven
    (0.0, 1.0, 78), (1.0, 0.5, 76), (1.5, 0.5, 75), (2.5, 0.5, 73),
    (3.0, 1.0, 75), (4.0, 0.5, 76), (4.5, 1.5, 80), (6.0, 1.0, 78),
    # Line 2 (bars 3-4, 8 notes): Ket-tu juok-si y-li jär-ven
    (8.0, 1.0, 78), (9.0, 0.5, 76), (9.5, 0.5, 75), (10.5, 0.5, 73),
    (11.0, 1.0, 75), (12.0, 0.5, 76), (12.5, 1.5, 80), (14.0, 1.0, 78),
    # Line 3 (bar 5, 3 notes): han-gel-la
    (16.0, 1.5, 78), (17.5, 0.5, 78), (18.0, 2.0, 83),
    # Line 4 (bar 6, 3 notes): hil-jal-leen
    (20.0, 1.5, 78), (21.5, 0.5, 78), (22.0, 2.0, 83),
    # Line 5 (bars 7-8, 7 notes): pu-na-turk-ki lois-taa vaan
    (24.0, 1.5, 78), (25.5, 0.5, 76), (26.0, 1.5, 75), (27.5, 0.5, 76),
    (28.0, 1.0, 73), (29.0, 1.5, 73), (30.5, 1.5, 71),
]


def _transpose_melody(
    raw: list[tuple[float, float, int]],
    semitones: int,
    vel: int = 84,
) -> list[dict[str, Any]]:
    return [
        {"start_beat": sb, "dur_beats": dur, "pitch": p + semitones, "velocity": vel}
        for sb, dur, p in raw
    ]


# ── Bright, Peaceful B-Major Folk Accompaniment (8 bars = 32 beats per stanza) ──
# Chords under Henri's exact melody:
#   Bar 1: B        | Bar 2: E (2b) -> B (2b)
#   Bar 3: B        | Bar 4: E (2b) -> B (2b)
#   Bar 5: B        | Bar 6: G#m7
#   Bar 7: E -> C#m7| Bar 8: F#7 -> B
VERSE_CHORDS: list[tuple[float, float, int, list[int]]] = [
    (0.0, 4.0, 47, [59, 63, 66]),          # Bar 1: B
    (4.0, 2.0, 40, [56, 59, 64]),          # Bar 2a: E  (supports G# melody!)
    (6.0, 2.0, 47, [59, 63, 66]),          # Bar 2b: B  (supports F# melody!)
    (8.0, 4.0, 47, [59, 63, 66]),          # Bar 3: B
    (12.0, 2.0, 40, [56, 59, 64]),         # Bar 4a: E
    (14.0, 2.0, 47, [59, 63, 66]),         # Bar 4b: B
    (16.0, 4.0, 47, [59, 63, 66]),         # Bar 5: B   (F#-F#-B!)
    (20.0, 4.0, 44, [56, 59, 63, 66]),     # Bar 6: G#m7 (F#-F#-B warm lift!)
    (24.0, 2.0, 40, [56, 59, 64]),         # Bar 7a: E
    (26.0, 2.0, 49, [56, 61, 64]),         # Bar 7b: C#m
    (28.0, 2.5, 42, [58, 61, 66]),         # Bar 8a: F# (C#-C#!)
    (30.5, 1.5, 47, [59, 63, 66]),         # Bar 8b: B  (home!)
]

# Playful 8-bar Winter-Ice Instrumental Bridge: E -> B -> G#m7 -> F# -> E -> B -> C#m7 -> F#7
BRIDGE_CHORDS: list[tuple[float, float, int, list[int]]] = [
    (0.0, 4.0, 40, [56, 59, 64]),          # Bar 1: E
    (4.0, 4.0, 47, [59, 63, 66]),          # Bar 2: B
    (8.0, 4.0, 44, [56, 59, 63, 66]),      # Bar 3: G#m7
    (12.0, 4.0, 42, [58, 61, 66]),         # Bar 4: F#
    (16.0, 4.0, 40, [56, 59, 64]),         # Bar 5: E
    (20.0, 4.0, 47, [59, 63, 66]),         # Bar 6: B
    (24.0, 4.0, 49, [56, 61, 64]),         # Bar 7: C#m
    (28.0, 4.0, 42, [58, 61, 64, 66]),     # Bar 8: F#7 -> back to B!
]


def _folk_guitar(chords: list[tuple[float, float, int, list[int]]]) -> list[dict[str, Any]]:
    """Cheerful, airy fingerpicked Travis-style acoustic guitar pattern."""
    notes: list[dict[str, Any]] = []
    for sb, dur, bass_p, ch in chords:
        gb = bass_p if bass_p >= 40 else bass_p + 12
        # Gentle alternating thumb + arpeggio across each 2-beat or 4-beat span
        steps = int(round(dur / 0.5))
        for k in range(steps):
            t = sb + k * 0.5
            if k % 4 == 0:
                notes.append({"start_beat": t, "dur_beats": 1.2, "pitch": gb, "velocity": 80})
            elif k % 4 == 1:
                notes.append({"start_beat": t, "dur_beats": 0.9, "pitch": ch[0], "velocity": 68})
            elif k % 4 == 2:
                notes.append({"start_beat": t, "dur_beats": 0.9, "pitch": ch[1 % len(ch)], "velocity": 72})
            else:
                notes.append({"start_beat": t, "dur_beats": 0.85, "pitch": ch[2 % len(ch)], "velocity": 66})
    return notes


def _felt_piano(chords: list[tuple[float, float, int, list[int]]], *, outro: bool = False) -> list[dict[str, Any]]:
    """Warm, sparkling Nordic felt piano: crisp roots + open upper shimmer."""
    notes: list[dict[str, Any]] = []
    for i, (sb, dur, bass_p, ch) in enumerate(chords):
        is_last = outro and (i == len(chords) - 1)
        notes.append({"start_beat": sb, "dur_beats": min(dur, 3.6), "pitch": bass_p, "velocity": 72})
        # Light chord on beat 1 and gentle lilt on beat 3 (if 4-beat chord)
        for p in ch[:3]:
            notes.append({"start_beat": sb, "dur_beats": min(dur, 2.2), "pitch": p, "velocity": 64})
        if dur >= 3.5 and not is_last:
            notes.append({"start_beat": sb + 2.0, "dur_beats": 1.6, "pitch": ch[-1] + 12, "velocity": 58})
        if is_last:
            # Final sunlit B-major sparkle fading into snow
            for p in (59, 63, 66, 71):
                notes.append({"start_beat": sb, "dur_beats": 3.5, "pitch": p, "velocity": 62})
    return notes


def _upright_bass(chords: list[tuple[float, float, int, list[int]]]) -> list[dict[str, Any]]:
    """Bouncy, peaceful acoustic upright bass: root on 1, warm fifth on 3."""
    notes: list[dict[str, Any]] = []
    for sb, dur, root, _ in chords:
        r = root - 12 if root >= 47 else root  # keep rich upright range E2..D#3 (40..49)
        fifth = r + 7 if r + 7 <= 52 else r - 5
        notes.append({"start_beat": sb, "dur_beats": min(1.8, dur * 0.9), "pitch": r, "velocity": 86})
        if dur >= 3.5:
            notes.append({"start_beat": sb + 2.0, "dur_beats": 1.6, "pitch": fifth, "velocity": 74})
    return notes


def _warm_cello_verse() -> list[dict[str, Any]]:
    """Lyrical singing cello counter-line under Verses 2 & 3 with gentle swells & vibrato."""
    line = [
        (0.0, 3.6, 47), (4.0, 1.8, 52), (6.0, 1.8, 51),
        (8.0, 3.6, 47), (12.0, 1.8, 52), (14.0, 1.8, 54),
        (16.0, 3.6, 51), (20.0, 3.6, 56),
        (24.0, 1.8, 52), (26.0, 1.8, 49), (28.0, 2.2, 54), (30.5, 1.5, 47),
    ]
    return [
        {
            "start_beat": sb,
            "dur_beats": d,
            "pitch": p,
            "velocity": 74,
            **({"shells": [{"type": "swell", "peak_pos": 0.55, "min_gain": 0.58}, {"type": "vibrato", "depth_cents": 20.0, "rate_hz": 5.0, "delay_frac": 0.28}]} if d >= 3.0 else {}),
        }
        for sb, d, p in line
    ]


def _bridge_woodwind() -> list[dict[str, Any]]:
    """Playful flute-like woodwind dancing like fox footprints across frozen snow (bars 1-8)."""
    line = [
        # Bars 1-2 (E -> B): nimble sunlit arpeggio
        (0.0, 0.5, 76), (0.5, 0.5, 78), (1.0, 1.0, 80), (2.0, 1.0, 78), (3.0, 1.0, 76),
        (4.0, 1.5, 75), (5.5, 0.5, 76), (6.0, 1.8, 78),
        # Bars 3-4 (G#m7 -> F#): playful echo
        (8.0, 1.0, 83), (9.0, 0.5, 80), (9.5, 0.5, 78), (10.0, 1.5, 80),
        (12.0, 1.0, 78), (13.0, 1.0, 75), (14.0, 1.8, 73),
        # Bars 5-6 (E -> B): soaring lighthearted answer
        (16.0, 1.0, 76), (17.0, 0.5, 78), (17.5, 0.5, 80), (18.0, 1.5, 83),
        (20.0, 1.0, 80), (21.0, 1.0, 78), (22.0, 1.8, 75),
        # Bars 7-8 (C#m -> F#7): gentle turn back to Verse 3
        (24.0, 1.0, 76), (25.0, 1.0, 75), (26.0, 1.5, 73),
        (28.0, 1.5, 75), (29.5, 0.5, 76), (30.0, 1.8, 78),
    ]
    return [{"start_beat": sb, "dur_beats": d, "pitch": p, "velocity": 80} for sb, d, p in line]


def _bridge_violin() -> list[dict[str, Any]]:
    """Warm singing folk-violin harmony answering the woodwind with playful slides & vibrato."""
    line = [
        (0.0, 2.0, 68), (2.0, 2.0, 71),
        (4.0, 2.0, 71), (6.0, 1.8, 75),
        (8.0, 2.0, 75), (10.0, 2.0, 71),
        (12.0, 2.0, 70), (14.0, 1.8, 66),
        (16.0, 2.0, 68), (18.0, 2.0, 71),
        (20.0, 2.0, 75), (22.0, 1.8, 71),
        (24.0, 2.0, 73), (26.0, 2.0, 68),
        (28.0, 2.0, 70), (30.0, 1.8, 73),
    ]
    out: list[dict[str, Any]] = []
    for sb, d, p in line:
        nt: dict[str, Any] = {"start_beat": sb, "dur_beats": d, "pitch": p, "velocity": 78}
        if sb in (8.0, 20.0):
            nt["shells"] = [
                {"type": "slide", "in_st": -2.0, "in_beats": 0.22, "out_st": 0.0, "out_beats": 0.2, "curve": "smooth"},
                {"type": "vibrato", "depth_cents": 26.0, "rate_hz": 5.6, "delay_frac": 0.25},
            ]
        elif sb in (6.0, 22.0, 30.0):
            nt["shells"] = [{"type": "vibrato", "depth_cents": 24.0, "rate_hz": 5.5, "delay_frac": 0.25}]
        out.append(nt)
    return out


def _strings_bloom() -> list[dict[str, Any]]:
    """Luminous winter-sunlight chamber strings for Verse 4 & Outro."""
    pads = [
        (0.0, 3.8, [66, 71]),
        (4.0, 1.9, [64, 68]), (6.0, 1.9, [66, 71]),
        (8.0, 3.8, [66, 71]),
        (12.0, 1.9, [64, 68]), (14.0, 1.9, [66, 71]),
        (16.0, 3.8, [66, 75]),
        (20.0, 3.8, [68, 75]),
        (24.0, 1.9, [68, 71]), (26.0, 1.9, [64, 68]),
        (28.0, 2.4, [66, 70]), (30.5, 2.5, [66, 71]),
    ]
    notes: list[dict[str, Any]] = []
    for sb, d, ps in pads:
        for p in ps:
            notes.append({"start_beat": sb, "dur_beats": d, "pitch": p, "velocity": 66})
    return notes


# ── Four Joyful, Peaceful Finnish Stanzas (EXACT 29 syllables = 8+8+3+3+7 per stanza!) ──
FOX_VERSES: list[dict[str, str]] = [
    {
        "id": "v1",
        "name": "Verse 1 · Kettu juoksi yli järven",
        "lyrics": (
            "[Chorus]\n"
            "Kettu juoksi yli järven,\n"
            "kettu juoksi yli järven,\n"
            "hangella,\n"
            "hiljalleen,\n"
            "punaturkki loistaa vaan."
        ),
    },
    {
        "id": "v2",
        "name": "Verse 2 · Nostin katseen ruudun takaa",
        "lyrics": (
            "[Chorus]\n"
            "Nostin katseen ruudun takaa,\n"
            "kone hurraa, talvi makaa,\n"
            "ikkunaan,\n"
            "piirtyy jää,\n"
            "kettu jäällä hymyilee."
        ),
    },
    {
        "id": "v3",
        "name": "Verse 3 · Ei se piittaa kaavoistamme",
        "lyrics": (
            "[Chorus]\n"
            "Ei se piittaa kaavoistamme,\n"
            "juoksee ohi ikkunamme,\n"
            "jälki jää,\n"
            "valkeaan,\n"
            "tuuli peittää askeleet."
        ),
    },
    {
        "id": "v4",
        "name": "Verse 4 · Juoksi suureen kuusimetsään",
        "lyrics": (
            "[Chorus]\n"
            "Kettu juoksi yli järven,\n"
            "juoksi suureen kuusimetsään,\n"
            "rauhalleen,\n"
            "vapaakseen,\n"
            "talvipäivä kirkastuu."
        ),
    },
]


def _vocal_notes_for_stanza(lyrics: str) -> list[dict[str, Any]]:
    """Map exact 29 Finnish syllables onto Henri's B2..B3 baritone melody (`HENRI_FOX_MELODY - 24`)."""
    notes = _transpose_melody(HENRI_FOX_MELODY, -24, vel=86)
    rep = align_lyrics_to_notes(lyrics, notes)
    if rep.syllable_count != rep.note_count:
        raise ValueError(
            f"Syllable/note mismatch: {rep.syllable_count} syllables vs {rep.note_count} notes:\n"
            f"  syllables={[p.syllable for p in rep.pairs]}\n  lyrics={lyrics!r}"
        )
    for idx, (n, pair) in enumerate(zip(notes, rep.pairs)):
        n["lyric"] = pair.syllable
        if float(n["dur_beats"]) >= 1.5 and idx in (6, 14, 18, 21, 28):
            n["shells"] = [{"type": "vibrato", "depth_cents": 22.0, "rate_hz": 5.4, "delay_frac": 0.25}]
    return notes


def build_kettu_juoksi(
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

    def mk_inst_voice(vid: str, name: str, inst_cls: str, tail: float = 1.6) -> str:
        g.create_node(
            "voice",
            {
                "name": name,
                "role": "instrument",
                "caption": f"peaceful cheerful nordic winter folk {inst_cls.replace('_', ' ')}",
                "engine_id": eng_inst,
                "model_ref": "stem_synth_v1" if render else "default",
                "default_params": {"instrument": inst_cls, "steps": 24, "guidance_scale": 2.0, "tail_sec": tail},
            },
            node_id=vid,
            name=name,
        )
        return vid

    v_guitar = mk_inst_voice("v_guitar", "Winter Folk Guitar", "guitar", tail=1.5)
    v_piano = mk_inst_voice("v_piano", "Sunlit Felt Piano", "piano", tail=1.8)
    v_bass = mk_inst_voice("v_bass", "Bouncy Upright Bass", "bass", tail=1.2)
    v_violin = mk_inst_voice("v_violin", "Joyful Folk Violin", "violin", tail=1.8)
    v_woodwind = mk_inst_voice("v_woodwind", "Fox-Footsteps Woodwind", "woodwind", tail=1.6)
    v_cello = mk_inst_voice("v_cello", "Warm Chamber Cello", "cello", tail=1.8)
    v_strings = mk_inst_voice("v_strings", "Winter Sunlight Strings", "strings", tail=2.2)

    v_vocal = g.create_node(
        "voice",
        {
            "name": "Henri Cheerful Folk Baritone (SVS v2)",
            "role": "vocal",
            "caption": "warm peaceful cheerful Finnish folk baritone vocal, dry close mic",
            "engine_id": eng_vox,
            "model_ref": "finnish_svs_v2" if render else "default",
            "reference_audio_path": str(singer_ref.resolve()) if singer_ref.is_file() else "",
            "default_params": {
                "steps": 24,
                "guidance_scale": 2.05,
                "expression_mode": "flow",
                "expression_strength": 0.45,
                "tail_sec": 0.7,
            },
        },
        node_id="v_vocal",
        name="Henri Cheerful Folk Baritone (SVS v2)",
    ).id

    def mk_ph(pid: str, name: str, bars: int, notes: list[dict[str, Any]], lyrics: str = "") -> str:
        payload: dict[str, Any] = {"name": name, "length_bars": bars, "notes": notes}
        if lyrics:
            lyr_n = g.create_node("text", {"value": lyrics, "language": "fi", "role": "lyrics"}, label=f"Lyrics: {name}")
            payload["lyrics_node_id"] = lyr_n.id
            payload["language"] = "fi"
        g.create_node("phrase", payload, node_id=pid, name=name)
        return pid

    # Instrument phrases (all cleanly 8 bars = 32 beats — seamless tiling with zero gaps!)
    p_gtr_v = mk_ph("p_gtr_v", "Guitar · Verse Folk (8b)", 8, _folk_guitar(VERSE_CHORDS))
    p_gtr_br = mk_ph("p_gtr_br", "Guitar · Ice Bridge (8b)", 8, _folk_guitar(BRIDGE_CHORDS))
    p_pno_v = mk_ph("p_pno_v", "Piano · Verse Sparkle (8b)", 8, _felt_piano(VERSE_CHORDS))
    p_pno_br = mk_ph("p_pno_br", "Piano · Ice Bridge (8b)", 8, _felt_piano(BRIDGE_CHORDS))
    p_pno_out = mk_ph("p_pno_out", "Piano · Sunlit Outro (8b)", 8, _felt_piano(VERSE_CHORDS, outro=True))
    p_bas_v = mk_ph("p_bas_v", "Bass · Verse Folk (8b)", 8, _upright_bass(VERSE_CHORDS))
    p_bas_br = mk_ph("p_bas_br", "Bass · Ice Bridge (8b)", 8, _upright_bass(BRIDGE_CHORDS))
    p_vln_mel = mk_ph("p_vln_mel", "Violin · Henri's Fox Melody (8b)", 8, _transpose_melody(HENRI_FOX_MELODY, -12, vel=84))
    p_ww_mel = mk_ph("p_ww_mel", "Woodwind · Henri's Fox Melody (8b)", 8, _transpose_melody(HENRI_FOX_MELODY, 0, vel=76))
    p_vln_br = mk_ph("p_vln_br", "Violin · Ice Bridge (8b)", 8, _bridge_violin())
    p_ww_br = mk_ph("p_ww_br", "Woodwind · Ice Bridge (8b)", 8, _bridge_woodwind())
    p_cel_v = mk_ph("p_cel_v", "Cello · Warm Counterline (8b)", 8, _warm_cello_verse())
    p_str_v = mk_ph("p_str_v", "Strings · Winter Sunlight (8b)", 8, _strings_bloom())

    vox_pids: list[str] = []
    for item in FOX_VERSES:
        v_notes = _vocal_notes_for_stanza(item["lyrics"])
        vox_pids.append(mk_ph(f"ph_{item['id']}", item["name"], 8, v_notes, lyrics=item["lyrics"]))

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

    print("[kettu] Rendering 13 bright winter-folk chamber stems...", flush=True)
    r_gtr_v = r_inst(p_gtr_v, v_guitar, 101)
    r_gtr_br = r_inst(p_gtr_br, v_guitar, 102)
    r_pno_v = r_inst(p_pno_v, v_piano, 201)
    r_pno_br = r_inst(p_pno_br, v_piano, 202)
    r_pno_out = r_inst(p_pno_out, v_piano, 203)
    r_bas_v = r_inst(p_bas_v, v_bass, 301)
    r_bas_br = r_inst(p_bas_br, v_bass, 302)
    r_vln_mel = r_inst(p_vln_mel, v_violin, 401)
    r_ww_mel = r_inst(p_ww_mel, v_woodwind, 501)
    r_vln_br = r_inst(p_vln_br, v_violin, 402)
    r_ww_br = r_inst(p_ww_br, v_woodwind, 502)
    r_cel_v = r_inst(p_cel_v, v_cello, 601)
    r_str_v = r_inst(p_str_v, v_strings, 651)

    if render:
        engines["stem_synth"].close()  # type: ignore[attr-defined]

    print("[kettu] Rendering Henri's 4 joyful winter-fox verses (exact B2–B3 melody)...", flush=True)
    vox_r = {pid: r_vox(pid, 700 + i) for i, pid in enumerate(vox_pids)}
    if render:
        engines["finnish_svs"].close()  # type: ignore[attr-defined]

    # ── Crisp, Bright Nordic Folk Mixer ──
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"modules": mods, "preset": preset}, label=lbl).id

    ch_room = g.create_node(
        "mix_channel",
        {
            "name": "Crisp Winter Hall",
            "channel_key": "room",
            "gain_node_id": _dec(-2.5, "dB", "Room Gain"),
            "pan_node_id": _dec(0.0, "pan", "Room Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 180},
                    {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 1.8},
                ],
                "studio_room_send",
                "Winter Hall FX",
            ),
        },
        node_id="ch_room",
        name="Crisp Winter Hall",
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
                "sends": [{"send_id": f"s_{key}", "target_channel_id": ch_room, "pre_fader": False, "level_node_id": _dec(send, "send", f"{name} Room")}],
            },
            node_id=cid,
            name=name,
        ).id

    ch_vocal = mk_ch(
        "ch_vocal", "lead_vocal", "Henri Baritone", 5.0, 0.0, 0.14,
        [dict(m) for m in FX_ROLE_PRESETS["deep_baritone_vocal"]],
        preset="deep_baritone_vocal",
    )
    ch_guitar = mk_ch("ch_guitar", "guitar", "Folk Guitar", -2.2, 0.28, 0.18, [
        {"type": "hpf", "enabled": True, "freq_hz": 100},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -0.5, "high_db": 2.0},
    ])
    ch_piano = mk_ch("ch_piano", "piano", "Felt Piano", -3.2, -0.26, 0.22, [
        {"type": "hpf", "enabled": True, "freq_hz": 75},
        {"type": "eq3", "enabled": True, "low_db": -3.5, "mid_db": -1.0, "high_db": 1.5},
    ])
    ch_bass = mk_ch("ch_bass", "bass", "Upright Bass", -2.2, 0.0, 0.04, [dict(m) for m in FX_ROLE_PRESETS["bass"]], preset="bass")
    ch_violin = mk_ch("ch_violin", "violin", "Folk Violin", -1.5, 0.24, 0.26, [
        {"type": "hpf", "enabled": True, "freq_hz": 180},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.5, "high_db": 1.5},
    ])
    ch_woodwind = mk_ch("ch_woodwind", "woodwind", "Fox Woodwind", -2.2, -0.24, 0.28, [
        {"type": "hpf", "enabled": True, "freq_hz": 220},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": 0.5, "high_db": 1.5},
    ])
    ch_cello = mk_ch("ch_cello", "cello", "Warm Cello", -2.8, -0.20, 0.22, [
        {"type": "hpf", "enabled": True, "freq_hz": 60},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": -0.5, "high_db": 1.0},
    ])
    ch_strings = mk_ch("ch_strings", "strings", "Sunlight Strings", -4.0, 0.0, 0.34, [
        {"type": "hpf", "enabled": True, "freq_hz": 120},
        {"type": "eq3", "enabled": True, "low_db": -3.0, "mid_db": -1.0, "high_db": 2.0},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Kettu Juoksi Yli Järven Master",
            "channel_ids": [ch_vocal, ch_guitar, ch_piano, ch_bass, ch_violin, ch_woodwind, ch_cello, ch_strings, ch_room],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-14.0, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx([{"type": "limiter", "enabled": True, "ceiling_db": -1.0}], "master", "Master Limiter"),
        },
        node_id="mix_master",
        name="Kettu Juoksi Yli Järven Master",
    )

    g.create_node(
        "curve",
        {
            "target_param": "gain_db",
            "unit": "dB",
            "points": [
                {"beat": 0.0, "value": 0.0, "interp": "linear"},
                {"beat": 6.6, "value": -1.0, "interp": "linear"},
                {"beat": 10.2, "value": -8.0, "interp": "linear"},
                {"beat": 12.0, "value": -28.0, "interp": "linear"},
            ],
        },
        node_id="curve_outro",
        name="Sunlit Snow Fade",
    )

    # ── Exact 56-Bar Timeline (224 beats = 120.00s @ 112 BPM — crisp 2:00 gem!) ──
    #   0..32  (8b): Intro (Violin + Woodwind playing Henri's fox melody + Guitar + Piano + Bass)
    #  32..64  (8b): Verse 1 ("Kettu juoksi yli järven... punaturkki loistaa vaan")
    #  64..96  (8b): Verse 2 ("Nostin katseen ruudun takaa... kettu jäällä hymyilee") + Cello!
    #  96..128 (8b): Instrumental Bridge (Playful Woodwind & Violin dancing on frozen lake!)
    # 128..160 (8b): Verse 3 ("Ei se piittaa kaavoistamme... tuuli peittää askeleet") + Cello
    # 160..192 (8b): Verse 4 ("Kettu juoksi yli järven, juoksi suureen kuusimetsään...") + Strings!
    # 192..224 (8b): Sunlit Outro (Violin + Woodwind reprise Henri's fox theme into snow!)
    g.create_node(
        "track",
        {
            "name": "Kettu Juoksi Yli Järven",
            "lanes": [
                {"lane_id": "lane_vocal", "name": "Henri Baritone"},
                {"lane_id": "lane_violin", "name": "Folk Violin"},
                {"lane_id": "lane_woodwind", "name": "Fox Woodwind"},
                {"lane_id": "lane_guitar", "name": "Folk Guitar"},
                {"lane_id": "lane_piano", "name": "Felt Piano"},
                {"lane_id": "lane_cello", "name": "Warm Cello"},
                {"lane_id": "lane_strings", "name": "Sunlight Strings"},
                {"lane_id": "lane_bass", "name": "Upright Bass"},
                {"lane_id": "lane_auto", "name": "Master Automation"},
            ],
            "clips": [
                # Intro (0..32)
                {"clip_id": "in_vln", "source_node_id": r_vln_mel, "start_beat": 0.0, "lane_id": "lane_violin", "channel": "violin", "fade_in_sec": 0.25},
                {"clip_id": "in_ww", "source_node_id": r_ww_mel, "start_beat": 0.0, "lane_id": "lane_woodwind", "channel": "woodwind", "fade_in_sec": 0.25},
                {"clip_id": "in_gtr", "source_node_id": r_gtr_v, "start_beat": 0.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "in_pno", "source_node_id": r_pno_v, "start_beat": 0.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "in_bas", "source_node_id": r_bas_v, "start_beat": 0.0, "lane_id": "lane_bass", "channel": "bass"},
                # Verse 1 (32..64)
                {"clip_id": "v1_gtr", "source_node_id": r_gtr_v, "start_beat": 32.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v1_pno", "source_node_id": r_pno_v, "start_beat": 32.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "v1_bas", "source_node_id": r_bas_v, "start_beat": 32.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v1_vox", "source_node_id": vox_r["ph_v1"], "start_beat": 32.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Verse 2 (64..96) — Cello joins softly!
                {"clip_id": "v2_gtr", "source_node_id": r_gtr_v, "start_beat": 64.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v2_pno", "source_node_id": r_pno_v, "start_beat": 64.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "v2_bas", "source_node_id": r_bas_v, "start_beat": 64.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v2_cel", "source_node_id": r_cel_v, "start_beat": 64.0, "lane_id": "lane_cello", "channel": "cello", "fade_in_sec": 0.4},
                {"clip_id": "v2_vox", "source_node_id": vox_r["ph_v2"], "start_beat": 64.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Instrumental Bridge (96..128) — Fox footsteps on the ice!
                {"clip_id": "br_gtr", "source_node_id": r_gtr_br, "start_beat": 96.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "br_pno", "source_node_id": r_pno_br, "start_beat": 96.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "br_bas", "source_node_id": r_bas_br, "start_beat": 96.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "br_vln", "source_node_id": r_vln_br, "start_beat": 96.0, "lane_id": "lane_violin", "channel": "violin"},
                {"clip_id": "br_ww", "source_node_id": r_ww_br, "start_beat": 96.0, "lane_id": "lane_woodwind", "channel": "woodwind"},
                # Verse 3 (128..160)
                {"clip_id": "v3_gtr", "source_node_id": r_gtr_v, "start_beat": 128.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v3_pno", "source_node_id": r_pno_v, "start_beat": 128.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "v3_bas", "source_node_id": r_bas_v, "start_beat": 128.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v3_cel", "source_node_id": r_cel_v, "start_beat": 128.0, "lane_id": "lane_cello", "channel": "cello"},
                {"clip_id": "v3_vox", "source_node_id": vox_r["ph_v3"], "start_beat": 128.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Verse 4 (160..192) — Sunlit Strings bloom!
                {"clip_id": "v4_gtr", "source_node_id": r_gtr_v, "start_beat": 160.0, "lane_id": "lane_guitar", "channel": "guitar"},
                {"clip_id": "v4_pno", "source_node_id": r_pno_v, "start_beat": 160.0, "lane_id": "lane_piano", "channel": "piano"},
                {"clip_id": "v4_bas", "source_node_id": r_bas_v, "start_beat": 160.0, "lane_id": "lane_bass", "channel": "bass"},
                {"clip_id": "v4_cel", "source_node_id": r_cel_v, "start_beat": 160.0, "lane_id": "lane_cello", "channel": "cello"},
                {"clip_id": "v4_str", "source_node_id": r_str_v, "start_beat": 160.0, "lane_id": "lane_strings", "channel": "strings", "fade_in_sec": 0.6},
                {"clip_id": "v4_vox", "source_node_id": vox_r["ph_v4"], "start_beat": 160.0, "lane_id": "lane_vocal", "channel": "lead_vocal"},
                # Outro (192..224) — Henri's fox melody floats peacefully into the spruce forest!
                {"clip_id": "out_vln", "source_node_id": r_vln_mel, "start_beat": 192.0, "lane_id": "lane_violin", "channel": "violin", "fade_out_sec": 2.0},
                {"clip_id": "out_ww", "source_node_id": r_ww_mel, "start_beat": 192.0, "lane_id": "lane_woodwind", "channel": "woodwind", "fade_out_sec": 2.0},
                {"clip_id": "out_gtr", "source_node_id": r_gtr_v, "start_beat": 192.0, "lane_id": "lane_guitar", "channel": "guitar", "fade_out_sec": 2.2},
                {"clip_id": "out_pno", "source_node_id": r_pno_out, "start_beat": 192.0, "lane_id": "lane_piano", "channel": "piano", "fade_out_sec": 2.5},
                {"clip_id": "out_str", "source_node_id": r_str_v, "start_beat": 192.0, "lane_id": "lane_strings", "channel": "strings", "fade_out_sec": 2.5},
            ],
            "automations": [
                {"auto_id": "auto_out", "curve_node_id": "curve_outro", "channel": "master", "param": "gain_db", "start_beat": 212.0, "duration_beats": 12.0, "lane_id": "lane_auto"},
            ],
        },
        node_id="track_song",
        name="Kettu Juoksi Yli Järven",
        metadata={"active": True},
    )

    master_wav: str | None = None
    if bounce:
        print("[kettu] Bouncing 2:00 Peaceful Winter-Fox Master...", flush=True)
        ex = runner.render_track_against_mixer(g, "track_song", "mix_master")
        out_wav = out_dir / "kettu_juoksi_yli_jarven.wav"
        shutil.copy2(ex.audio_path, out_wav)
        master_wav = str(out_wav)

    g._undo_stack.clear()
    g._redo_stack.clear()
    g.save_json(out_dir / "studio.json")
    return {
        "project_dir": str(out_dir),
        "duration_sec": round(224.0 * 60.0 / float(BPM), 2),
        "node_count": len(g.nodes()),
        "master_wav": master_wav,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate 'Kettu Juoksi Yli Järven' from Henri's melody (100% Super-Instrument 2.0).")
    ap.add_argument("project_dir", type=Path)
    ap.add_argument("--singer", type=Path, default=DEFAULT_SINGER)
    ap.add_argument("--guide-only", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()

    res = build_kettu_juoksi(args.project_dir, singer_ref=args.singer, render=not args.guide_only, bounce=args.bounce)
    print(f"\nGenerated 'Kettu Juoksi Yli Järven' ({res['duration_sec']}s, {res['node_count']} DAG nodes):")
    print(f"  Project: {res['project_dir']}")
    if res["master_wav"]:
        print(f"  Master:  {res['master_wav']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
