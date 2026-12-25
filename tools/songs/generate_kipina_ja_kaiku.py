#!/usr/bin/env python3
"""Generate *"Kipinä ja Kaiku"* — a 36-bar (~1:19 @ 110 BPM, D minor) showcase song
demonstrating Super Studio's complete 2026-12-25 feature set in one cohesive musical piece!

Showcases (all inspectable directly inside the Gesso Desktop Studio):
  1. `WRK-076` — Finnish Lyrics -> 100% Legato Prosody Rhythm & Chord-Aware Melody (`lyrics.to_melody`)
  2. `WRK-013` — Finnish SVS v3 Continuous Emotional Timbre Control (`Intiimi` Verse, `Lujaa` Chorus,
                 and Phrase-Local `vocal.loudness`/`vocal.effort`/`vocal.breathiness` Whisper -> Belt Ramp!)
  3. `WRK-007-full` — Neural Acoustic Drums (`stem_synth_v2`), `✦ Band Context` Bass & Piano,
                      and Native MPE Solo Violin (`slide` + `vibrato` + `fall` Note Shells)
  4. `BUG-079` — Clean instrument-physical Butterworth HPF on MPE Violin (zero URMP room rumble)
  5. `BUG-080` — Per-Take Band Context: ONE shared bass phrase rendered as Take 1 (Verse drums)
                 & Take 2 (Chorus full band)
  6. `WRK-072` + `BUG-078` — Elektron Step Sequencer (`Prob %` ghost snares, polymetric `7/16` hi-hats,
                             and Acid 303 per-step `cutoff`/`resonance` P-Locks + exact dB `volume` Note Shells)
  7. `WRK-074` — Microtonal 5-Limit Just Intonation (`tuning.set ... just_5limit`) on Choir Halo
  8. `WRK-073` — Non-destructive audio clip fades (`track.trim_clip` smooth fade-in / fade-out)

Usage:
  python3 tools/songs/generate_kipina_ja_kaiku.py ~/super-studio-projects/kipina_ja_kaiku --render --bounce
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

from engine.audio_io import write_audio_file
from engine.mixer_dsp import FX_ROLE_PRESETS
from ui.commands import CommandBus, format_command
from ui.server import StudioApp

BPM = 110
KEY = "D minor"
SINGER_REF = REPO_ROOT / "models" / "voices" / "fi_mezzo_indie.flac"

# D minor -> Bb -> F -> C (4 bars)
MAIN_CHORDS = [
    (0.0, [50, 53, 57]),   # Dm (D3 F3 A3)
    (4.0, [46, 50, 53]),   # Bb (Bb2 D3 F3)
    (8.0, [53, 57, 60]),   # F  (F3 A3 C4)
    (12.0, [48, 52, 55]),  # C  (C3 E3 G3)
]

# Breakdown: Gm -> Dm -> Bb -> A (4 bars, dominant V back to Dm!)
BRIDGE_CHORDS = [
    (0.0, [55, 58, 62]),   # Gm (G3 Bb3 D4)
    (4.0, [50, 53, 57]),   # Dm (D3 F3 A3)
    (8.0, [46, 50, 53]),   # Bb (Bb2 D3 F3)
    (12.0, [45, 49, 52]),  # A  (A2 C#3 E3)
]


def _nt(sb: float, dur: float, pitch: int, vel: int = 96, **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    d.update(extra)
    return d


def _set_notes(app: StudioApp, pid: str, notes: list[dict[str, Any]], *, extra_payload: dict[str, Any] | None = None) -> None:
    p = app.graph.get(pid).payload_copy()
    p["notes"] = notes
    if extra_payload:
        p.update(extra_payload)
    app.update_node(pid, {"payload": p})


def _make_verse_drums() -> tuple[list[dict[str, Any]], dict[str, int]]:
    """4-bar organic groove with Elektron `prob` ghost snares + polymetric `7/16` hi-hat lane (`WRK-072`)."""
    notes: list[dict[str, Any]] = []
    # Polymetric 7-step (7/16) hi-hat groove (stored inside steps 0..6, tiled across all 4 bars!)
    for step_i, vel in ((0, 96), (2, 72), (3, 62), (5, 86)):
        notes.append(_nt(step_i * 0.25, 0.20, 42, vel))
    for bar in range(4):
        b = bar * 4.0
        # Warm syncopated kick (1, 2-and, 3-and)
        notes.append(_nt(b + 0.0, 0.25, 36, 110))
        notes.append(_nt(b + 1.5, 0.25, 36, 86))
        notes.append(_nt(b + 2.5, 0.25, 36, 102))
        # Backbeat snare on 2 & 4
        notes.append(_nt(b + 1.0, 0.25, 38, 104))
        notes.append(_nt(b + 3.0, 0.25, 38, 108))
        # Probabilistic Elektron ghost snare hits (`prob=0.65`)
        notes.append(_nt(b + 1.75, 0.20, 38, 58, prob=0.65))
        notes.append(_nt(b + 3.75, 0.20, 38, 64, prob=0.70))
    return notes, {"42": 7}


def _make_chorus_drums() -> tuple[list[dict[str, Any]], dict[str, int]]:
    """4-bar driving acoustic chorus kit with Crash, Open Hat lift, and probabilistic fills."""
    notes: list[dict[str, Any]] = []
    notes.append(_nt(0.0, 0.50, 49, 114))  # Downbeat crash
    for bar in range(4):
        b = bar * 4.0
        # Driving kick
        notes.append(_nt(b + 0.0, 0.25, 36, 118))
        notes.append(_nt(b + 0.75, 0.25, 36, 84, prob=0.75))
        notes.append(_nt(b + 2.0, 0.25, 36, 112))
        notes.append(_nt(b + 2.5, 0.25, 36, 98))
        # Punchy snare on 2 & 4 + ghost notes
        notes.append(_nt(b + 1.0, 0.25, 38, 116))
        notes.append(_nt(b + 3.0, 0.25, 38, 120))
        notes.append(_nt(b + 1.75, 0.20, 38, 62, prob=0.70))
        # Steady 8th hats with open-hat lift on beat 3.5
        for sub in range(8):
            sb = b + sub * 0.5
            if sub == 7:
                notes.append(_nt(sb, 0.40, 46, 94))
            else:
                notes.append(_nt(sb, 0.22, 42, 100 if sub % 2 == 0 else 76))
        if bar == 3:
            # Tasteful bar-4 tom fill
            notes.append(_nt(b + 3.25, 0.22, 48, 96))
            notes.append(_nt(b + 3.50, 0.22, 45, 104))
            notes.append(_nt(b + 3.75, 0.22, 43, 112))
    return notes, {}


def _make_shared_bass() -> list[dict[str, Any]]:
    """4-bar D minor -> Bb -> F -> C melodic bassline (reused across Verse Take 1 & Chorus Take 2!)."""
    roots = [(0.0, 38, 45), (4.0, 34, 41), (8.0, 41, 48), (12.0, 36, 43)]  # D2/A2, Bb1/F2, F2/C3, C2/G2
    notes: list[dict[str, Any]] = []
    for b, root, fifth in roots:
        notes.append(_nt(b + 0.0, 1.40, root, 108))
        notes.append(_nt(b + 1.5, 0.90, root, 90))
        notes.append(_nt(b + 2.5, 0.90, fifth, 96))
        notes.append(_nt(b + 3.5, 0.45, root + 12, 88))
    return notes


def _make_piano_chords() -> list[dict[str, Any]]:
    """4-bar warm open-voiced acoustic piano chords (Dm -> Bb -> F -> C, clean block hits)."""
    voicings = [
        (0.0, [50, 57, 62, 65]),   # Dm
        (4.0, [46, 53, 58, 62]),   # Bb
        (8.0, [53, 60, 65, 69]),   # F
        (12.0, [48, 55, 60, 64]),  # C
    ]
    notes: list[dict[str, Any]] = []
    for b, ps in voicings:
        for i, p in enumerate(ps):
            notes.append(_nt(b, 2.25, p, 86 if i == 0 else 80))
            notes.append(_nt(b + 2.5, 1.35, p, 76))
    return notes


def _make_acid_303_chorus() -> list[dict[str, Any]]:
    """4-bar Acid 303 line showcasing Elektron per-step `p_locks` (`WRK-072`) AND `volume` Note Shells (`BUG-078`)."""
    bars = [
        (0.0, [38, 38, 50, 45, 38, 50, 45, 50]),  # Dm
        (4.0, [34, 34, 46, 41, 34, 46, 41, 46]),  # Bb
        (8.0, [41, 41, 53, 48, 41, 53, 48, 53]),  # F
        (12.0, [36, 36, 48, 43, 36, 48, 52, 48]),  # C
    ]
    notes: list[dict[str, Any]] = []
    for b, seq in bars:
        for i, p in enumerate(seq):
            sb = b + i * 0.5
            is_accent = i in (2, 5, 6)
            is_ghost = i in (1, 4)
            extra: dict[str, Any] = {}
            if is_accent:
                # Per-step P-Lock opens 303 cutoff + resonance AND `+3 dB` volume shell punches forward!
                extra["p_locks"] = {"cutoff": 0.78 if i == 6 else 0.66, "resonance": 0.74}
                extra["shells"] = [{"type": "volume", "gain_db": 3.0}]
                vel = 116
            elif is_ghost:
                # Dark tucked ghost step with `-9 dB` volume shell (`BUG-078`)!
                extra["p_locks"] = {"cutoff": 0.24, "resonance": 0.35}
                extra["shells"] = [{"type": "volume", "gain_db": -9.0}]
                vel = 78
            else:
                extra["p_locks"] = {"cutoff": 0.38, "resonance": 0.48}
                vel = 92
            notes.append(_nt(sb, 0.38, p, vel, **extra))
    return notes


def _make_ji_choir_halo(chords: list[tuple[float, list[int]]], octave_shift: int = 12) -> list[dict[str, Any]]:
    """4-bar pure 5-limit Just Intonation sustained choir halo."""
    notes: list[dict[str, Any]] = []
    for b, ps in chords:
        for p in ps:
            notes.append(_nt(b, 3.85, p + octave_shift, 78))
    return notes


def _make_violin_intro() -> list[dict[str, Any]]:
    """4-bar MPE Solo Violin opening theme with expressive `slide` + `vibrato` + `fall` Note Shells."""
    return [
        _nt(0.0, 3.0, 69, 86, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 34, "rate_hz": 5.3}]),
        _nt(3.0, 1.0, 72, 90, shells=[{"type": "vibrato", "depth_cents": 28, "rate_hz": 5.4}]),
        _nt(4.0, 3.5, 74, 96, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 40, "rate_hz": 5.5}]),
        _nt(8.0, 2.5, 77, 100, shells=[{"type": "vibrato", "depth_cents": 42, "rate_hz": 5.6}]),
        _nt(10.5, 1.5, 76, 92, shells=[{"type": "vibrato", "depth_cents": 32, "rate_hz": 5.4}]),
        _nt(12.0, 3.5, 72, 88, shells=[{"type": "vibrato", "depth_cents": 35, "rate_hz": 5.2}, {"type": "fall", "out_st": -2.0}]),
    ]


def _make_violin_chorus() -> list[dict[str, Any]]:
    """4-bar soaring MPE Solo Violin high countermelody in Chorus."""
    return [
        _nt(0.0, 2.0, 74, 96, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 38, "rate_hz": 5.5}]),
        _nt(2.0, 2.0, 77, 102, shells=[{"type": "vibrato", "depth_cents": 42, "rate_hz": 5.6}]),
        _nt(4.0, 3.0, 81, 106, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 46, "rate_hz": 5.7}]),
        _nt(7.0, 1.0, 79, 96),
        _nt(8.0, 2.5, 77, 100, shells=[{"type": "vibrato", "depth_cents": 40, "rate_hz": 5.5}]),
        _nt(10.5, 1.5, 76, 94),
        _nt(12.0, 3.5, 74, 92, shells=[{"type": "vibrato", "depth_cents": 36, "rate_hz": 5.3}, {"type": "fall", "out_st": -2.0}]),
    ]


def _make_violin_breakdown() -> list[dict[str, Any]]:
    """4-bar rising MPE Violin swell mirroring the Whisper -> Belt vocal crescendo."""
    return [
        _nt(0.0, 3.5, 67, 74, shells=[{"type": "vibrato", "depth_cents": 30, "rate_hz": 5.2}]),
        _nt(4.0, 3.5, 69, 86, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 36, "rate_hz": 5.4}]),
        _nt(8.0, 3.5, 74, 98, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 44, "rate_hz": 5.6}]),
        _nt(12.0, 3.8, 76, 110, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 50, "rate_hz": 5.8}]),
    ]


def _make_violin_outro() -> list[dict[str, Any]]:
    """4-bar gentle descending sigh resolving on D4."""
    return [
        _nt(0.0, 3.0, 74, 82, shells=[{"type": "vibrato", "depth_cents": 36, "rate_hz": 5.2}]),
        _nt(3.0, 1.0, 72, 76),
        _nt(4.0, 3.5, 69, 74, shells=[{"type": "vibrato", "depth_cents": 34, "rate_hz": 5.1}]),
        _nt(8.0, 6.0, 62, 70, shells=[{"type": "slide", "in_st": 2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 32, "rate_hz": 4.9}, {"type": "fall", "out_st": -1.0}]),
    ]


def build_song(project_dir: Path, *, render: bool = True, bounce: bool = True) -> Path:
    if project_dir.exists():
        shutil.rmtree(project_dir)
    app = StudioApp(project_dir)
    bus = CommandBus(app)
    g = app.graph

    # Clear starter template nodes except project (and project bpm/key decimals)
    keep_ids = {n.id for n in g.nodes(kind="project")}
    for tag_k in ("project.bpm", "project.key"):
        tn = g.get_tag_node(tag_k)
        if tn is not None:
            keep_ids.add(tn.id)
    for kind in ("track", "mix_board", "mix_channel", "fx_chain", "realization", "curve", "phrase", "voice", "text", "decimal"):
        for n in list(g.nodes(kind=kind)):
            if n.id in keep_ids:
                continue
            try:
                g.delete_node(n.id)
            except Exception:
                pass

    bus.execute(f"node.set #project.bpm {BPM}")
    bus.execute(f'node.set #project.key "{KEY}"')
    # Canonical title & song story text nodes
    g.create_node("text", {"value": "Kipinä ja Kaiku", "language": "fi", "role": "title"}, name="Song Title", label="Kipinä ja Kaiku")
    g.create_node(
        "text",
        {
            "value": (
                "Showcase-demobiisi 2026-12-25: Finnish Lyrics -> Prosody Melody (WRK-076), "
                "SVS v3 Kuiskaus->Belt -käyrät (WRK-013), Neural Drums + Band-Context Bass & Piano + "
                "MPE Violin (WRK-007-full + BUG-079/080), Elektron P-Locks & Prob % (WRK-072), "
                "Acid 303 Volume Shells (BUG-078), Just Intonation Choir Halo (WRK-074) & Clip Fades (WRK-073)."
            ),
            "language": "fi",
            "role": "story",
        },
        name="Song Notes",
        label="Demo Feature Map",
    )

    # ── 1. Voices ────────────────────────────────────────────────────────────
    ref_s = str(SINGER_REF) if SINGER_REF.is_file() else ""
    v_voc_int = str(bus.execute(
        f'voice.create name="Laulu (SVS v3 Intiimi)" role=vocal engine=finnish_svs model=finnish_svs_v3 ref="{ref_s}"'
    ).data["node"]["id"])
    bus.execute(f"voice.update {v_voc_int} vocal_loudness=0.62 vocal_effort=0.44 vocal_breathiness=0.46")

    v_voc_belt = str(bus.execute(
        f'voice.create name="Laulu (SVS v3 Lujaa)" role=vocal engine=finnish_svs model=finnish_svs_v3 ref="{ref_s}"'
    ).data["node"]["id"])
    bus.execute(f"voice.update {v_voc_belt} vocal_loudness=0.86 vocal_effort=0.78 vocal_breathiness=0.16")

    v_voc_ramp = str(bus.execute(
        f'voice.create name="Laulu (SVS v3 Ramp)" role=vocal engine=finnish_svs model=finnish_svs_v3 ref="{ref_s}"'
    ).data["node"]["id"])

    v_drums = str(bus.execute(
        'voice.create name="Neurorummut (Stem v2)" role=instrument engine=stem_synth model=stem_synth_v2 instrument=drums'
    ).data["node"]["id"])

    v_bass = str(bus.execute(
        'voice.create name="Kontekstibasso (Stem v2)" role=instrument engine=stem_synth model=stem_synth_v2 instrument=bass stem_context=true'
    ).data["node"]["id"])

    v_piano = str(bus.execute(
        'voice.create name="Kontekstipiano (Stem v2)" role=instrument engine=stem_synth model=stem_synth_v2 instrument=piano stem_context=true'
    ).data["node"]["id"])

    v_violin = str(bus.execute(
        'voice.create name="MPE-Viulu (Stem v2)" role=instrument engine=stem_synth model=stem_synth_v2 instrument=violin'
    ).data["node"]["id"])

    v_acid = str(bus.execute(
        'voice.create name="Acid 303 (P-Lock+Vol)" role=instrument engine=wasm_synth cartridge=gestate_acid_303_v1'
    ).data["node"]["id"])

    v_choir = str(bus.execute(
        'voice.create name="JI-Kuorohalo (Just 5-Lim)" role=instrument engine=wasm_synth cartridge=gestate_choir_v1'
    ).data["node"]["id"])
    # Apply pure 5-limit Just Intonation (`WRK-074`) to Choir Halo + warm "Ooh/Oh" vowel settings
    assert bus.execute(f"tuning.set {v_choir} just_5limit").ok
    vp_ch = g.get(v_choir).payload_copy()
    dp_ch = dict(vp_ch.get("default_params") or {})
    dp_ch.update({"vowel": 0.34, "breath": 0.25, "ensemble": 0.72, "hall": 0.58})
    vp_ch["default_params"] = dp_ch
    app.update_node(v_choir, {"payload": vp_ch})

    # ── 2. Chord Masks (`Dm Bb F C` & `Gm Dm Bb A`) ──────────────────────────
    p_mask_main = str(bus.execute('phrase.create name="Mask: Dm-Bb-F-C" bars=4').data["node"]["id"])
    _set_notes(app, p_mask_main, [_nt(b, 4.0, p, 80) for b, ps in MAIN_CHORDS for p in ps])

    p_mask_br = str(bus.execute('phrase.create name="Mask: Gm-Dm-Bb-A" bars=4').data["node"]["id"])
    _set_notes(app, p_mask_br, [_nt(b, 4.0, p, 80) for b, ps in BRIDGE_CHORDS for p in ps])

    # ── 3. Vocal Phrases Generated Straight Via `WRK-076` `lyrics.to_melody` ──
    def _make_vocal_phrase(name: str, lyrics: str, mask_id: str, contour: str, seed: int, lo_hi: str) -> str:
        pid = str(bus.execute(f'phrase.create name="{name}" bars=4 lyrics="{lyrics}"').data["node"]["id"])
        g.set_metadata(pid, {"mask_phrase_id": mask_id})
        r = bus.execute(f"lyrics.to_melody {pid} contour={contour} seed={seed} range={lo_hi}")
        assert r.ok, f"lyrics.to_melody failed for {name}: {r.error}"
        print(f"  [WRK-076] {name}: {r.summary}")
        return pid

    p_voc_v1 = _make_vocal_phrase("Laulu: Säkeistö A", "Hämärä laskeutuu, kadulla hiljaisuus", p_mask_main, "arch", 11, "57-69")
    p_voc_v2 = _make_vocal_phrase("Laulu: Säkeistö B", "Sydän lyö hiljaa, yössä syttyy valo uus", p_mask_main, "arch", 23, "57-70")
    p_voc_c1 = _make_vocal_phrase("Laulu: Kertosäe A", "Kipinä ja kaiku, me kuljetaan yön läpi", p_mask_main, "anthem", 42, "60-71")
    p_voc_c2 = _make_vocal_phrase("Laulu: Kertosäe B", "Rytmi kantaa meitä, ei sammu tämä liekki", p_mask_main, "anthem", 55, "60-71")
    p_voc_br = _make_vocal_phrase("Laulu: Breakdown Ramp", "Kuuntele hiljaa, kunnes taivas aukeaa", p_mask_br, "arch", 77, "58-72")

    # Attach SVS v3 Whisper -> Belt Phrase-Local Automation Curves (`WRK-013`) onto Breakdown vocal!
    assert bus.execute(f"phrase.add_auto {p_voc_br} param=vocal.loudness beat=0 dur=16 from=0.28 to=0.96").ok
    assert bus.execute(f"phrase.add_auto {p_voc_br} param=vocal.effort beat=0 dur=16 from=0.36 to=0.92").ok
    assert bus.execute(f"phrase.add_auto {p_voc_br} param=vocal.breathiness beat=0 dur=16 from=0.56 to=0.14").ok

    # ── 4. Instrumental Phrases ──────────────────────────────────────────────
    p_dr_v = str(bus.execute('phrase.create name="Rummut: Säkeistö (7/16+Prob)" bars=4').data["node"]["id"])
    dr_v_notes, dr_v_lanes = _make_verse_drums()
    _set_notes(app, p_dr_v, dr_v_notes, extra_payload={"lane_lengths": dr_v_lanes, "view_mode": "steps"})

    p_dr_c = str(bus.execute('phrase.create name="Rummut: Kertosäe (Drive)" bars=4').data["node"]["id"])
    dr_c_notes, _ = _make_chorus_drums()
    _set_notes(app, p_dr_c, dr_c_notes, extra_payload={"view_mode": "steps"})

    p_bass = str(bus.execute('phrase.create name="Basso: Dm-Bb-F-C (Shared)" bars=4').data["node"]["id"])
    _set_notes(app, p_bass, _make_shared_bass())

    p_piano = str(bus.execute('phrase.create name="Piano: Dm9-Bb-F-C" bars=4').data["node"]["id"])
    _set_notes(app, p_piano, _make_piano_chords())

    p_acid = str(bus.execute('phrase.create name="Acid 303: P-Locks + Vol Shells" bars=4').data["node"]["id"])
    _set_notes(app, p_acid, _make_acid_303_chorus())

    p_ch_main = str(bus.execute('phrase.create name="JI Halo: Dm-Bb-F-C" bars=4').data["node"]["id"])
    _set_notes(app, p_ch_main, _make_ji_choir_halo(MAIN_CHORDS, octave_shift=12))

    p_ch_br = str(bus.execute('phrase.create name="JI Halo: Breakdown" bars=4').data["node"]["id"])
    _set_notes(app, p_ch_br, _make_ji_choir_halo(BRIDGE_CHORDS, octave_shift=12))

    p_ch_out = str(bus.execute('phrase.create name="JI Halo: Outro Dm" bars=4').data["node"]["id"])
    _set_notes(app, p_ch_out, [_nt(0.0, 15.0, p + 12, 74) for p in (50, 57, 62, 65)])

    p_vn_in = str(bus.execute('phrase.create name="Viulu MPE: Intro" bars=4').data["node"]["id"])
    _set_notes(app, p_vn_in, _make_violin_intro())

    p_vn_ch = str(bus.execute('phrase.create name="Viulu MPE: Kertosäe" bars=4').data["node"]["id"])
    _set_notes(app, p_vn_ch, _make_violin_chorus())

    p_vn_br = str(bus.execute('phrase.create name="Viulu MPE: Breakdown" bars=4').data["node"]["id"])
    _set_notes(app, p_vn_br, _make_violin_breakdown())

    p_vn_out = str(bus.execute('phrase.create name="Viulu MPE: Outro" bars=4').data["node"]["id"])
    _set_notes(app, p_vn_out, _make_violin_outro())

    # ── 5. Mixer & Send Buses (`mix_channel` + `mix_board` + `fx_chain`) ─────
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, name=lbl, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"preset": preset, "modules": mods}, name=lbl, label=lbl).id

    ch_hall = g.create_node(
        "mix_channel",
        {
            "name": "Studio Shimmer Room",
            "channel_key": "room_send",
            "is_bus": True,
            "gain_node_id": _dec(-3.5, "dB", "Room Gain"),
            "pan_node_id": _dec(0.0, "pan", "Room Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 200},
                    {"type": "room", "enabled": True, "wet": 1.0, "decay_sec": 2.1},
                ],
                "custom",
                "Studio Room FX",
            ),
        },
        node_id="ch_hall",
        name="Studio Shimmer Room",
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
                "sends": [
                    {
                        "send_id": f"s_{key}",
                        "target_channel_id": ch_hall,
                        "pre_fader": False,
                        "level_node_id": _dec(hall_send, "send", f"{name} Room"),
                    }
                ],
            },
            node_id=cid,
            name=name,
        ).id

    ch_voc = mk_ch("ch_voc", "vocal", "Laulu (SVS v3)", 1.0, 0.0, 0.24, [
        {"type": "hpf", "enabled": True, "freq_hz": 100},
        {"type": "eq3", "enabled": True, "low_db": -0.8, "mid_db": 1.2, "high_db": 1.2},
        {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.0, "attack_ms": 8.0, "release_ms": 110.0},
    ])
    ch_drums = mk_ch("ch_drums", "drums", "Neurorummut", -1.5, 0.0, 0.10, [
        {"type": "hpf", "enabled": True, "freq_hz": 28},
        {"type": "comp", "enabled": True, "threshold_db": -14.0, "ratio": 2.8, "attack_ms": 12.0, "release_ms": 100.0},
    ])
    ch_bass = mk_ch("ch_bass", "bass", "Kontekstibasso", -2.8, 0.0, 0.04, [
        {"type": "hpf", "enabled": True, "freq_hz": 30},
        {"type": "eq3", "enabled": True, "low_db": 1.5, "mid_db": -1.8, "high_db": -2.2},
        {"type": "comp", "enabled": True, "threshold_db": -15.0, "ratio": 3.2, "attack_ms": 14.0, "release_ms": 120.0},
    ])
    ch_piano = mk_ch("ch_piano", "piano", "Kontekstipiano", -5.8, -0.22, 0.22, FX_ROLE_PRESETS["warm_piano"])
    ch_violin = mk_ch("ch_violin", "violin", "MPE-Viulu", -4.8, 0.28, 0.32, [
        {"type": "hpf", "enabled": True, "freq_hz": 140},
        {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 0.6, "high_db": 1.4},
    ])
    ch_acid = mk_ch("ch_acid", "acid", "Acid 303 (P-Lock)", -6.2, -0.32, 0.16, [
        {"type": "hpf", "enabled": True, "freq_hz": 110},
        {"type": "eq3", "enabled": True, "low_db": -2.2, "mid_db": 0.8, "high_db": 0.6},
    ])
    ch_choir = mk_ch("ch_choir", "choir", "JI-Kuorohalo", -8.8, 0.0, 0.42, [
        {"type": "hpf", "enabled": True, "freq_hz": 160},
        {"type": "eq3", "enabled": True, "low_db": -2.0, "mid_db": -1.6, "high_db": 1.4},
    ])

    g.create_node(
        "mix_board",
        {
            "name": "Kipinä ja Kaiku Master",
            "channel_ids": [ch_voc, ch_violin, ch_choir, ch_piano, ch_acid, ch_bass, ch_drums, ch_hall],
            "gain_node_id": _dec(0.0, "dB", "Master Gain"),
            "target_lufs_node_id": _dec(-13.5, "LUFS", "Target LUFS"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 28},
                    {"type": "comp", "enabled": True, "threshold_db": -12.0, "ratio": 2.0, "attack_ms": 20.0, "release_ms": 150.0},
                    {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
                ],
                "master",
                "Master Bus FX",
            ),
        },
        node_id="mix_master",
        name="Kipinä ja Kaiku Master",
    )
    g.bind_tag("project.master", "mix_master")

    # ── 6. Track Setup (36 Bars = 144 Beats) ─────────────────────────────────
    lanes = [
        {"lane_id": "vocal", "label": "Laulu (SVS v3)", "default_channel": "vocal"},
        {"lane_id": "violin", "label": "MPE-Viulu (Stem v2)", "default_channel": "violin"},
        {"lane_id": "choir", "label": "JI-Kuorohalo (5-Lim)", "default_channel": "choir"},
        {"lane_id": "piano", "label": "Kontekstipiano", "default_channel": "piano"},
        {"lane_id": "acid", "label": "Acid 303 (P-Lock+Vol)", "default_channel": "acid"},
        {"lane_id": "bass", "label": "Kontekstibasso", "default_channel": "bass"},
        {"lane_id": "drums", "label": "Neurorummut (7/16)", "default_channel": "drums"},
    ]
    markers = [
        {"beat": 0, "label": "1. Intro (JI Halo + MPE Viulu)", "color": "#38BDF8"},
        {"beat": 16, "label": "2. Säkeistö (Intiimi + 7/16 + Basso T1)", "color": "#F59E0B"},
        {"beat": 48, "label": "3. Kertosäe (Belt + 303 + Basso T2)", "color": "#34D399"},
        {"beat": 80, "label": "4. Breakdown (Kuiskaus -> Belt Ramp)", "color": "#C084FC"},
        {"beat": 96, "label": "5. Finaalikertosäe", "color": "#22C55E"},
        {"beat": 128, "label": "6. Outro (JI Kaiku + Fade)", "color": "#94A3B8"},
    ]
    main_tr = g.create_node(
        "track",
        {"name": "Kipinä ja Kaiku", "length_bars": 36, "markers": markers, "lanes": lanes, "clips": []},
        node_id="track_song",
        name="Kipinä ja Kaiku",
        metadata={"active": True},
    )
    g.bind_tag("project.active_track", main_tr.id)
    g.bind_tag("project.arrangement", main_tr.id)

    def _add_clip(cid: str, src_id: str, lane: str, beat: float, *, voice_id: str = "", gain_db: float = 0.0, fade_in: float = 0.0, fade_out: float = 0.0) -> None:
        tp = g.get(main_tr.id).payload_copy()
        cl: dict[str, Any] = {
            "clip_id": cid,
            "source_node_id": src_id,
            "lane_id": lane,
            "channel": lane,
            "start_beat": str(beat),
            "gain_db": str(gain_db),
        }
        if voice_id:
            cl["voice_id"] = voice_id
        if fade_in > 0:
            cl["fade_in_sec"] = str(fade_in)
        if fade_out > 0:
            cl["fade_out_sec"] = str(fade_out)
        tp["clips"] = list(tp.get("clips") or []) + [cl]
        g.update_node(main_tr.id, payload=tp)

    def _ren(pid: str, vid: str, seed: int = 42, eng: str | None = None) -> str:
        r = bus.execute(format_command("render.run", pid, vid, seed=seed, engine=eng))
        assert r.ok, f"Render failed ({pid}, {vid}): {r.error}"
        nid = str(r.data["node"]["id"])
        m = r.data["node"]["payload"].get("metrics") or {}
        print(
            f"  [RENDER] {g.get(pid).name:28s} -> {nid} "
            f"(eng={m.get('engine_id', eng)} ctx={m.get('used_context')} mpe={m.get('native_mpe')} "
            f"oct={m.get('oct_fold')} gen={m.get('gen_sec')}s)"
        )
        return nid

    if render:
        print("\n=== Phase 1: Render Foundation (Neural Drums, JI Choir Halo, Acid 303, MPE Violin) ===")
        r_dr_v = _ren(p_dr_v, v_drums, seed=42)
        r_dr_c = _ren(p_dr_c, v_drums, seed=42)
        r_ch_main = _ren(p_ch_main, v_choir, seed=42)
        r_ch_br = _ren(p_ch_br, v_choir, seed=42)
        r_ch_out = _ren(p_ch_out, v_choir, seed=42)
        r_acid = _ren(p_acid, v_acid, seed=42)
        r_vn_in = _ren(p_vn_in, v_violin, seed=42)
        r_vn_ch = _ren(p_vn_ch, v_violin, seed=42)
        r_vn_br = _ren(p_vn_br, v_violin, seed=42)
        r_vn_out = _ren(p_vn_out, v_violin, seed=42)

        # Place foundation clips on Track BEFORE rendering Band-Context Bass & Piano!
        # Intro (Bars 1-4, beats 0..16)
        _add_clip("ch_intro", r_ch_main, "choir", 0.0, fade_in=0.25)
        _add_clip("vn_intro", r_vn_in, "violin", 0.0)
        # Verse (Bars 5-12, beats 16..48)
        _add_clip("dr_v1", r_dr_v, "drums", 16.0)
        _add_clip("dr_v2", r_dr_v, "drums", 32.0)
        # Chorus 1 (Bars 13-20, beats 48..80)
        _add_clip("dr_c1", r_dr_c, "drums", 48.0)
        _add_clip("dr_c2", r_dr_c, "drums", 64.0)
        _add_clip("ac_c1", r_acid, "acid", 48.0)
        _add_clip("ac_c2", r_acid, "acid", 64.0)
        _add_clip("vn_c1", r_vn_ch, "violin", 64.0, gain_db=-3.5)
        # Breakdown (Bars 21-24, beats 80..96)
        _add_clip("ch_br", r_ch_br, "choir", 80.0, fade_in=0.15)
        _add_clip("vn_br", r_vn_br, "violin", 80.0)
        # Final Chorus (Bars 25-32, beats 96..128)
        _add_clip("dr_fc1", r_dr_c, "drums", 96.0)
        _add_clip("dr_fc2", r_dr_c, "drums", 112.0)
        _add_clip("ac_fc1", r_acid, "acid", 96.0)
        _add_clip("ac_fc2", r_acid, "acid", 112.0)
        _add_clip("ch_fc1", r_ch_main, "choir", 96.0, gain_db=-1.5)
        _add_clip("ch_fc2", r_ch_main, "choir", 112.0, gain_db=-1.5)
        _add_clip("vn_fc1", r_vn_ch, "violin", 96.0, gain_db=-3.5)
        _add_clip("vn_fc2", r_vn_ch, "violin", 112.0, gain_db=-2.8)
        # Outro (Bars 33-36, beats 128..144) — `WRK-073` smooth clip fade_out!
        _add_clip("ch_out", r_ch_out, "choir", 128.0, fade_out=1.8)
        _add_clip("vn_out", r_vn_out, "violin", 128.0, fade_out=1.2)

        print("\n=== Phase 2: Render Band-Context Piano & Per-Take Context Bass (BUG-080!) ===")
        # Place draft Piano at beat 16 (Verse) & beat 48 (Chorus) -> render context piano locked to drums!
        _add_clip("pi_draft_tmp", p_piano, "piano", 48.0, voice_id=v_piano)
        r_pi_ch = _ren(p_piano, v_piano, seed=42)
        # Replace draft clip with rendered piano across Verse (quiet), Chorus 1, Final Chorus
        tp = g.get(main_tr.id).payload_copy()
        tp["clips"] = [c for c in tp["clips"] if c["clip_id"] != "pi_draft_tmp"]
        g.update_node(main_tr.id, payload=tp)
        _add_clip("pi_v2", r_pi_ch, "piano", 32.0, gain_db=-2.5, fade_in=0.15)
        _add_clip("pi_c1", r_pi_ch, "piano", 48.0)
        _add_clip("pi_c2", r_pi_ch, "piano", 64.0)
        _add_clip("pi_fc1", r_pi_ch, "piano", 96.0)
        _add_clip("pi_fc2", r_pi_ch, "piano", 112.0)

        # BUG-080 Showcase: ONE shared Bass phrase -> Take 1 (seed=42) placed at Verse (beat 16)
        # and Take 2 (seed=43) placed at Chorus (beat 48) -> each locks into its own section's band!
        _add_clip("ba_draft_v", p_bass, "bass", 16.0, voice_id=v_bass)
        r_bass_v = _ren(p_bass, v_bass, seed=42)
        tp = g.get(main_tr.id).payload_copy()
        tp["clips"] = [c for c in tp["clips"] if c["clip_id"] != "ba_draft_v"]
        g.update_node(main_tr.id, payload=tp)
        _add_clip("ba_v1", r_bass_v, "bass", 16.0)
        _add_clip("ba_v2", r_bass_v, "bass", 32.0)

        _add_clip("ba_draft_c", p_bass, "bass", 48.0, voice_id=v_bass)
        r_bass_c = _ren(p_bass, v_bass, seed=43)
        tp = g.get(main_tr.id).payload_copy()
        tp["clips"] = [c for c in tp["clips"] if c["clip_id"] != "ba_draft_c"]
        g.update_node(main_tr.id, payload=tp)
        _add_clip("ba_c1", r_bass_c, "bass", 48.0, gain_db=1.0)
        _add_clip("ba_c2", r_bass_c, "bass", 64.0, gain_db=1.0)
        _add_clip("ba_fc1", r_bass_c, "bass", 96.0, gain_db=1.2)
        _add_clip("ba_fc2", r_bass_c, "bass", 112.0, gain_db=1.2)

        print("\n=== Phase 3: Render Finnish SVS v3 Vocals (Intiimi, Lujaa, Whisper->Belt Ramp) ===")
        r_voc_v1 = _ren(p_voc_v1, v_voc_int, seed=42)
        r_voc_v2 = _ren(p_voc_v2, v_voc_int, seed=42)
        r_voc_c1 = _ren(p_voc_c1, v_voc_belt, seed=42)
        r_voc_c2 = _ren(p_voc_c2, v_voc_belt, seed=42)
        r_voc_br = _ren(p_voc_br, v_voc_ramp, seed=42)

        _add_clip("voc_v1", r_voc_v1, "vocal", 16.0, gain_db=1.0)
        _add_clip("voc_v2", r_voc_v2, "vocal", 32.0, gain_db=1.0)
        _add_clip("voc_c1", r_voc_c1, "vocal", 48.0, gain_db=-0.5)
        _add_clip("voc_c2", r_voc_c2, "vocal", 64.0, gain_db=-0.5)
        _add_clip("voc_br", r_voc_br, "vocal", 80.0, gain_db=0.5)
        _add_clip("voc_fc1", r_voc_c1, "vocal", 96.0, gain_db=-0.2)
        _add_clip("voc_fc2", r_voc_c2, "vocal", 112.0, gain_db=-0.2)

    app._save()

    out_wav = project_dir / "kipina_ja_kaiku_master.wav"
    if render and bounce:
        print("\n=== Phase 4: Bounce Master Mix ===")
        ex = app.runner.render_track_against_mixer(g, main_tr.id, "mix_master")
        shutil.copy2(ex.audio_path, out_wav)
        print(f"Master bounced: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB, metrics={ex.node.payload.get('metrics')})")
    app._save()
    return out_wav


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate Kipinä ja Kaiku showcase demo song")
    ap.add_argument("project_dir", type=Path, nargs="?", default=Path.home() / "super-studio-projects" / "kipina_ja_kaiku")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--bounce", action="store_true")
    args = ap.parse_args()
    build_song(args.project_dir.expanduser(), render=args.render, bounce=args.bounce)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
