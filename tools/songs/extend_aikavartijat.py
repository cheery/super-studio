#!/usr/bin/env python3
"""Extend `~/super-studio-projects/aikavartijat` from 20 bars (~1:00) into a full 40-bar (~2:01)
13/8 symphonic-industrial epic (`06 · Aikavartijat` — *Murtunut sekunti*):

Preserves 100% of Sections 01–05 (`b=0..130`, including all dual Robot/Choir sidechain duckers),
and adds Henri's requested continuation arc (`b=130..260`):
  - **06 · Nousu (Melodia Nousee)** (`b=130..156`, B21–B24):
      Rising `13/8` progression (`Gm -> Am -> Bb -> C`), rising MPE Solo Violin + rising 4v Choir +
      rising Katedraalikuoro vowel swell (`0.18 -> 0.85`) + rising Spiccato/Reese/Taiko.
  - **07 · Kliimaksi (Rautainen Tuomio)** (`b=156..208`, B25–B32, 8 bars = 4+4):
      Full 13/8 titan band + Male Choir + High-Octave SATB Choir (`D4..A4`) + blazing high MPE Violin
      (`D5..Bb5`) + Wave 2 Robot Voice vs Choir overlap battle!
  - **08 · Rauhoitus** (`b=208..234`, B33–B36):
      Heavy drums/Djent/Brass/Reese drop out on an iron crash -> gentle breathy SVS v3 Soft Choir
      singing the Chorus over cooling Katedraalikuoro, soft Taiko heartbeats, and tender descending Violin.
  - **09 · Hiljenevä Kertosäe** (`b=234..260`, B37–B40):
      The Chorus sings one final time on Soft Choir + Katedraalikuoro while slowly fading away
      into the vast `Aikahalli` cathedral reverb (`fade_out_sec=7.5..8.5`).
"""
from __future__ import annotations

from decimal import Decimal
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

BPB = 6.5  # 13/8 = 6.5 beats/bar
CHOIR_HIGH_REF = REPO_ROOT / "models" / "voices" / "fi_alto_pop.flac"
CHOIR_SOFT_REF = REPO_ROOT / "models" / "voices" / "fi_mezzo_indie.flac"

RISE_LYRICS = (
    "Kellot nousee, varjot murtuu yöstä\n"
    "rauta soi kun taivas repeää\n"
    "koko kaupunki kuulee askelten kaiun\n"
    "viimeinen sekunti palaa nyt kotiin"
)


def _nt(sb: float, dur: float, pitch: int, vel: int = 100, **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start_beat": round(float(sb), 4),
        "dur_beats": round(float(dur), 4),
        "pitch": int(pitch),
        "velocity": max(1, min(127, int(vel))),
    }
    d.update(extra)
    return d


def _set_notes(app: StudioApp, pid: str, notes: list[dict[str, Any]], *, extra: dict[str, Any] | None = None) -> None:
    pl = app.graph.get(pid).payload_copy()
    pl["notes"] = notes
    if extra:
        pl.update(extra)
    app.update_node(pid, {"payload": pl})


def _verify_vocal(name: str, notes: list[dict[str, Any]], lyrics: str) -> None:
    syls = syllabify_text(lyrics)
    assert len(syls) == len(notes), f"[{name}] syllable mismatch: {len(syls)} vs {len(notes)}"
    rep = align_lyrics_to_notes(lyrics, notes)
    assert rep.status == "exact" and not rep.overflow_syllables, f"[{name}] alignment: {rep}"


# ── Section 06: Rising Melody Phrases (`Gm -> Am -> Bb -> C` in 13/8) ────────

def _make_choir_rise_4bar() -> list[dict[str, Any]]:
    """42 syllables climbing G3 -> A3 -> Bb3 -> C4 -> D4 -> E4 across 4 bars of 13/8!"""
    # Bar 0 (10 syl, Gm, 0..6.5): Kel-lot nou-see, var-jot mur-tuu yös-tä
    b0 = [
        (0.0, 0.55, 55, 102), (0.6, 0.50, 55, 98), (1.5, 0.65, 58, 108), (2.2, 0.65, 58, 104),
        (3.0, 0.50, 58, 106), (3.5, 0.45, 55, 102), (4.0, 0.55, 58, 110), (4.6, 0.55, 62, 112),
        (5.2, 0.50, 58, 108), (5.75, 0.65, 55, 106),
    ]
    # Bar 1 (9 syl, Am, 6.5..13.0): rau-ta soi kun tai-vas re-pe-ää
    b1 = [
        (6.5, 0.60, 57, 108), (7.15, 0.55, 57, 104), (8.0, 0.70, 60, 112), (8.8, 0.55, 57, 108),
        (9.5, 0.60, 60, 114), (10.15, 0.55, 64, 116),
        (10.8, 0.50, 60, 114), (11.35, 0.55, 62, 116), (11.95, 0.90, 64, 118),
    ]
    # Bar 2 (12 syl, Bb, 13.0..19.5): ko-ko kau-pun-ki kuu-lee as-kel-ten kai-un
    b2 = [
        (13.0, 0.45, 58, 112), (13.45, 0.45, 58, 110), (13.95, 0.50, 62, 116), (14.5, 0.45, 62, 114), (15.0, 0.45, 62, 114),
        (15.5, 0.55, 65, 120), (16.1, 0.55, 65, 118),
        (16.75, 0.45, 62, 116), (17.2, 0.45, 65, 118), (17.7, 0.45, 65, 118),
        (18.2, 0.55, 67, 122), (18.8, 0.65, 65, 120),
    ]
    # Bar 3 (11 syl, C -> climax launch!, 19.5..26.0): vii-mei-nen se-kun-ti pa-laa nyt ko-tiin
    b3 = [
        (19.5, 0.50, 64, 118), (20.0, 0.50, 64, 118), (20.5, 0.45, 60, 114),
        (21.0, 0.50, 64, 120), (21.55, 0.50, 67, 122), (22.1, 0.45, 64, 118),
        (22.6, 0.55, 67, 124), (23.2, 0.55, 67, 124), (23.8, 0.50, 64, 120),
        (24.35, 0.55, 67, 126), (24.95, 1.35, 69, 126),
    ]
    return [_nt(sb, d, p, v) for (sb, d, p, v) in (b0 + b1 + b2 + b3)]


def _make_violin_rise_4bar() -> list[dict[str, Any]]:
    """4-bar soaring MPE Solo Violin climbing continuously from G4 -> A4 -> Bb4 -> C5 -> E5 -> A5!"""
    return [
        _nt(0.0, 3.0, 67, 86, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 34, "rate_hz": 5.3}]),
        _nt(3.0, 3.2, 70, 94, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 38, "rate_hz": 5.4}]),
        _nt(6.5, 3.0, 72, 98, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 40, "rate_hz": 5.5}]),
        _nt(9.5, 3.2, 76, 104, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 42, "rate_hz": 5.6}]),
        _nt(13.0, 3.0, 77, 108, shells=[{"type": "vibrato", "depth_cents": 44, "rate_hz": 5.7}]),
        _nt(16.0, 3.2, 79, 114, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 46, "rate_hz": 5.8}]),
        _nt(19.5, 3.0, 79, 116, shells=[{"type": "vibrato", "depth_cents": 48, "rate_hz": 5.9}]),
        _nt(22.5, 3.4, 81, 122, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 52, "rate_hz": 6.0}]),
    ]


def _make_violin_climax_4bar() -> list[dict[str, Any]]:
    """4-bar blazing high MPE Solo Violin melody in D minor (`Dm | Bb | Gm | A`) over the Climax!"""
    return [
        _nt(0.0, 3.0, 81, 114, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 46, "rate_hz": 5.8}]),  # A5
        _nt(3.0, 3.3, 86, 120, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 50, "rate_hz": 5.9}]),  # D6!
        _nt(6.5, 3.0, 82, 116, shells=[{"type": "vibrato", "depth_cents": 48, "rate_hz": 5.8}]),                                                     # Bb5
        _nt(9.5, 3.3, 81, 112, shells=[{"type": "slide", "in_st": 1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 46, "rate_hz": 5.7}]),   # A5
        _nt(13.0, 3.0, 79, 114, shells=[{"type": "vibrato", "depth_cents": 46, "rate_hz": 5.7}]),                                                    # G5
        _nt(16.0, 3.3, 82, 118, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 48, "rate_hz": 5.8}]), # Bb5
        _nt(19.5, 3.0, 81, 120, shells=[{"type": "vibrato", "depth_cents": 50, "rate_hz": 5.9}]),                                                    # A5
        _nt(22.5, 3.3, 88, 122, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 52, "rate_hz": 6.0}, {"type": "fall", "out_st": -3.0}]),  # E6 peak!
    ]


def _make_violin_calm_4bar() -> list[dict[str, Any]]:
    """4-bar tender descending MPE Solo Violin sigh cradling the calming Chorus (`08 · Rauhoitus`)."""
    return [
        _nt(0.0, 6.0, 77, 84, shells=[{"type": "slide", "in_st": 2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 36, "rate_hz": 5.2}]),   # F5
        _nt(6.5, 6.0, 74, 80, shells=[{"type": "vibrato", "depth_cents": 34, "rate_hz": 5.1}]),                                                    # D5
        _nt(13.0, 6.0, 70, 76, shells=[{"type": "slide", "in_st": 2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 32, "rate_hz": 5.0}]),  # Bb4
        _nt(19.5, 6.2, 69, 72, shells=[{"type": "vibrato", "depth_cents": 30, "rate_hz": 4.9}, {"type": "fall", "out_st": -2.0}]),                 # A4 sigh
    ]


def _make_choir_pad_rise_13_8() -> list[dict[str, Any]]:
    """4 bars of ascending Cathedral Choir chords (`Gm | Am | Bb | C`) in 13/8."""
    chords = [
        (0.0, [43, 50, 55, 58]),   # Gm
        (6.5, [45, 52, 57, 60]),   # Am
        (13.0, [46, 53, 58, 62]),  # Bb
        (19.5, [48, 55, 60, 64]),  # C
    ]
    return [_nt(sb, 6.25, p, 86 + idx * 5) for idx, (sb, ps) in enumerate(chords) for p in ps]


def _make_reese_rise_13_8() -> list[dict[str, Any]]:
    """4 bars of climbing Cyber-Reese bass (`G1 -> A1 -> Bb1 -> C2`) in 13/8."""
    roots = [(0.0, 31, 38), (6.5, 33, 40), (13.0, 34, 41), (19.5, 36, 43)]
    notes: list[dict[str, Any]] = []
    for idx, (sb, r, fifth) in enumerate(roots):
        v = 104 + idx * 5
        notes.extend([
            _nt(sb + 0.0, 1.35, r, v),
            _nt(sb + 1.5, 1.35, r, v - 4),
            _nt(sb + 3.0, 0.85, fifth, v - 6),
            _nt(sb + 4.0, 1.35, r, v),
            _nt(sb + 5.5, 0.85, fifth, v + 2),
        ])
    return notes


def _make_spiccato_rise_13_8() -> list[dict[str, Any]]:
    """4 bars of ascending 13/8 Spiccato ostinato (`Gm -> Am -> Bb -> C`) building tension!"""
    bar_seqs = [
        [62, 67, 70, 62, 67, 70, 67, 70, 62, 67, 70, 72, 70],  # Gm
        [64, 69, 72, 64, 69, 72, 69, 72, 64, 69, 72, 74, 72],  # Am
        [65, 70, 74, 65, 70, 74, 70, 74, 65, 70, 74, 76, 74],  # Bb
        [67, 72, 76, 67, 72, 76, 72, 76, 67, 72, 76, 79, 76],  # C!
    ]
    notes: list[dict[str, Any]] = []
    for bar, seq in enumerate(bar_seqs):
        o = bar * BPB
        base_v = 82 + bar * 9
        for i, p in enumerate(seq):
            v = min(124, base_v + (14 if i in (0, 3, 6, 8, 11) else 0))
            notes.append(_nt(o + i * 0.5, 0.30, p, v))
    return notes


def _make_brass_rise_13_8() -> list[dict[str, Any]]:
    """4 bars of rising War Brass swells (`G1 -> A1 -> Bb1 -> C2`) into Climax."""
    roots = [(0.0, 31, 38), (6.5, 33, 40), (13.0, 34, 41), (19.5, 36, 43)]
    notes: list[dict[str, Any]] = []
    for idx, (sb, r, f) in enumerate(roots):
        v = 96 + idx * 8
        notes.append(_nt(sb, 5.8, r, v))
        notes.append(_nt(sb, 5.8, f, v - 8))
    return notes


def _make_spiccato_climax_high_13_8() -> list[dict[str, Any]]:
    """4 bars of high-octave 13/8 Spiccato ostinato (`Dm | Bb | Gm | A5`) for Climax lift."""
    bar_seqs = [
        [74, 77, 81, 74, 77, 81, 74, 81, 74, 77, 81, 82, 81],
        [74, 77, 82, 74, 77, 82, 77, 82, 74, 77, 82, 81, 77],
        [74, 79, 82, 74, 79, 82, 79, 82, 74, 79, 82, 81, 79],
        [76, 81, 88, 76, 81, 88, 81, 88, 76, 81, 88, 86, 81],
    ]
    notes: list[dict[str, Any]] = []
    for bar, seq in enumerate(bar_seqs):
        o = bar * BPB
        for i, p in enumerate(seq):
            notes.append(_nt(o + i * 0.5, 0.30, p, 112 if i in (0, 3, 6, 8, 11) else 86))
    return notes


def _make_taiko_calm_13_8() -> list[dict[str, Any]]:
    """4 bars of sparse, distant heartbeat Taiko strokes for `08 · Rauhoitus`."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        o = bar * BPB
        v = max(56, 88 - bar * 9)
        notes.append(_nt(o + 0.0, 0.75, 36, v))
        notes.append(_nt(o + 4.0, 0.75, 38, max(48, v - 12)))
    return notes


def _make_choir_pad_calm_13_8() -> list[dict[str, Any]]:
    """4 bars of warm, cooling Cathedral Choir chords (`Dm | Bb | Gm | Dm`) ending peacefully on Dm."""
    chords = [
        (0.0, [50, 57, 62, 65]),
        (6.5, [46, 53, 58, 62]),
        (13.0, [43, 50, 55, 58]),
        (19.5, [50, 57, 62, 65]),
    ]
    return [_nt(sb, 6.25, p, 78) for sb, ps in chords for p in ps]


def extend_aikavartijat(project_dir: Path) -> Path:
    backup = Path("/tmp/aikavartijat_backup_studio.json")
    shutil.copy2(project_dir / "studio.json", backup)
    print(f"✓ Backed up Aikavartijat studio.json -> {backup}")

    app = StudioApp(project_dir)
    bus = CommandBus(app)
    g = app.graph

    rise_notes = _make_choir_rise_4bar()
    _verify_vocal("Choir Rise", rise_notes, RISE_LYRICS)

    # Grab existing Chorus phrase notes & lyrics (verbatim!) so High SATB Climax & Soft Outro Choir sing the EXACT Chorus!
    p_cho_march = next(n for n in g.nodes(kind="phrase") if "Kuoro: Titaanien Laulu" in n.name)
    chorus_notes = [dict(x) for x in p_cho_march.payload.get("notes", [])]
    chorus_lyrics = str(p_cho_march.payload.get("lyrics_text", ""))
    chorus_high_notes = [{**dict(x), "pitch": int(x["pitch"]) + 12} for x in chorus_notes]  # D4..A4 soaring SATB!
    _verify_vocal("Chorus High SATB", chorus_high_notes, chorus_lyrics)

    # ── 1. Add New Voices (High SATB Climax Choir, Soft Breathy Outro Choir, MPE Solo Violin) ──
    h_ref = str(CHOIR_HIGH_REF) if CHOIR_HIGH_REF.is_file() else ""
    s_ref = str(CHOIR_SOFT_REF) if CHOIR_SOFT_REF.is_file() else ""

    v_choir_satb = str(bus.execute(
        f'voice.create name="Kuoro Huippu (SATB 4v)" role=vocal engine=finnish_svs model=finnish_svs_v3 ref="{h_ref}"'
    ).data["node"]["id"])
    bus.execute(f"voice.update {v_choir_satb} choir_voices=4 choir_section=mixed choir_spread=0.80 vocal_loudness=0.90 vocal_effort=0.84 vocal_breathiness=0.14")

    v_choir_soft = str(bus.execute(
        f'voice.create name="Kuoro Rauhoitus (Soft 4v)" role=vocal engine=finnish_svs model=finnish_svs_v3 ref="{s_ref}"'
    ).data["node"]["id"])
    bus.execute(f"voice.update {v_choir_soft} choir_voices=4 choir_section=mixed choir_spread=0.75 vocal_loudness=0.62 vocal_effort=0.42 vocal_breathiness=0.46")

    v_violin = str(bus.execute(
        'voice.create name="Sooloviulu MPE (Stem v2)" role=instrument engine=stem_synth model=stem_synth_v2 instrument=violin'
    ).data["node"]["id"])

    # Locate existing voices
    def find_v(substr: str) -> str:
        return next(n.id for n in g.nodes(kind="voice") if substr in n.name)

    v_choir_svs = find_v("Kuoro (SVS 4v")
    v_choir_pad = find_v("Katedraalikuoro")
    v_taiko = find_v("Sotatimpani")
    v_brass = find_v("Sotatorvi")
    v_reese = find_v("Cyber-Reese")
    v_spicc = find_v("Spiccato-Jouset")

    # ── 2. Add New Mixer Channel for MPE Solo Violin (wired into mix_master + Aikahalli send!) ──
    def _dec(val: float, unit: str, lbl: str) -> str:
        return g.create_node("decimal", {"value": Decimal(str(val)), "unit": unit}, name=lbl, label=lbl).id

    def _fx(mods: list[dict[str, Any]], preset: str, lbl: str) -> str:
        return g.create_node("fx_chain", {"preset": preset, "modules": mods}, name=lbl, label=lbl).id

    ch_violin = g.create_node(
        "mix_channel",
        {
            "name": "Sooloviulu MPE",
            "channel_key": "violin",
            "gain_node_id": _dec(-2.5, "dB", "Violin Gain"),
            "pan_node_id": _dec(0.18, "pan", "Violin Pan"),
            "fx_chain_node_id": _fx(
                [
                    {"type": "hpf", "enabled": True, "freq_hz": 160},
                    {"type": "eq3", "enabled": True, "low_db": -1.5, "mid_db": 0.8, "high_db": 1.6},
                ],
                "custom",
                "Sooloviulu MPE FX",
            ),
            "sends": [
                {
                    "send_id": "s_violin",
                    "target_channel_id": "ch_hall",
                    "pre_fader": False,
                    "level_node_id": _dec(0.38, "send", "Violin Hall"),
                }
            ],
        },
        node_id="ch_violin",
        name="Sooloviulu MPE",
    ).id

    mb = g.get("mix_master").payload_copy()
    cids = list(mb.get("channel_ids") or [])
    if ch_violin not in cids:
        cids.insert(3, ch_violin)
    mb["channel_ids"] = cids
    app.update_node("mix_master", {"payload": mb})

    # ── 3. Create & Render New Phrases (All in Native 13/8!) ─────────────────
    def mk_phrase(name: str, bars: int, notes: list[dict[str, Any]], *, lyrics: str = "", extra: dict[str, Any] | None = None) -> str:
        pid = str(bus.execute(f'phrase.create name="{name}" bars={bars}').data["node"]["id"])
        ep = {"time_sig": "13/8", **dict(extra or {})}
        if lyrics:
            ep["lyrics_text"] = lyrics
            ep["language"] = "fi"
        _set_notes(app, pid, notes, extra=ep)
        return pid

    def ren(pid: str, vid: str, seed: int = 42) -> str:
        r = bus.execute(format_command("render.run", pid, vid, seed=seed))
        assert r.ok, f"Render failed ({pid}, {vid}): {r.error}"
        nid = str(r.data["node"]["id"])
        m = r.data["node"]["payload"].get("metrics") or {}
        print(f"  [RENDER] {g.get(pid).name:34s} -> {nid} (eng={m.get('engine_id')} oct={m.get('oct_fold')} gen={m.get('gen_sec')}s)")
        return nid

    p_cho_rise = mk_phrase("Kuoro: Nousu (Gm-Am-Bb-C)", 4, rise_notes, lyrics=RISE_LYRICS)
    p_cho_high = mk_phrase("Kuoro: Kliimaksi Yläoktaavi (SATB)", 4, chorus_high_notes, lyrics=chorus_lyrics)
    p_pad_rise = mk_phrase("13/8 Katedraalikuoro Nousu", 4, _make_choir_pad_rise_13_8())
    assert bus.execute(f"phrase.add_auto {p_pad_rise} param=knob.vowel beat=0 dur=26 from=0.18 to=0.86").ok
    p_pad_calm = mk_phrase("13/8 Katedraalikuoro Rauhoitus", 4, _make_choir_pad_calm_13_8())
    assert bus.execute(f"phrase.add_auto {p_pad_calm} param=knob.vowel beat=0 dur=26 from=0.70 to=0.18").ok

    p_reese_rise = mk_phrase("13/8 Cyber-Reese Nousu", 4, _make_reese_rise_13_8())
    p_spicc_rise = mk_phrase("13/8 Spiccato Nousu", 4, _make_spiccato_rise_13_8())
    p_brass_rise = mk_phrase("13/8 Sotatorvi Nousu", 4, _make_brass_rise_13_8())
    p_spicc_high = mk_phrase("13/8 Spiccato Kliimaksi", 4, _make_spiccato_climax_high_13_8())
    p_taiko_calm = mk_phrase("13/8 Taiko Rauhoitus", 4, _make_taiko_calm_13_8(), extra={"view_mode": "steps"})

    p_vn_rise = mk_phrase("13/8 MPE-Viulu Nousu", 4, _make_violin_rise_4bar())
    p_vn_climax = mk_phrase("13/8 MPE-Viulu Kliimaksi", 4, _make_violin_climax_4bar())
    p_vn_calm = mk_phrase("13/8 MPE-Viulu Rauhoitus", 4, _make_violin_calm_4bar())

    print("\n=== Phase 1: Render Rising, Climax & Calm WASM Stems ===")
    r_pad_rise = ren(p_pad_rise, v_choir_pad)
    r_pad_calm = ren(p_pad_calm, v_choir_pad)
    r_reese_rise = ren(p_reese_rise, v_reese)
    r_spicc_rise = ren(p_spicc_rise, v_spicc)
    r_brass_rise = ren(p_brass_rise, v_brass)
    r_spicc_high = ren(p_spicc_high, v_spicc)
    r_taiko_calm = ren(p_taiko_calm, v_taiko)

    print("\n=== Phase 2: Render MPE Solo Violin (Stem Synth v2) ===")
    r_vn_rise = ren(p_vn_rise, v_violin)
    r_vn_climax = ren(p_vn_climax, v_violin)
    r_vn_calm = ren(p_vn_calm, v_violin)

    print("\n=== Phase 3: Render Rising, Climax SATB & Soft Outro Choirs (SVS v3) ===")
    r_cho_rise = ren(p_cho_rise, v_choir_svs)
    r_cho_satb = ren(p_cho_high, v_choir_satb, seed=43)
    r_cho_soft = ren(p_cho_high, v_choir_soft, seed=44)

    # Grab existing rendered takes from Sections 01–05 to reuse cleanly in Climax & Outro!
    def find_r(substr: str) -> str:
        return next(n.id for n in g.nodes(kind="realization") if substr in (n.label or ""))

    r_taiko = find_r("Titaanien Marssi (Taiko)")
    r_anvil = find_r("Titaanien Alasin")
    r_kit = find_r("Konepaja-Kit Marssi")
    r_cym = find_r("Peltilautaset")
    r_brass = find_r("Sotatorvi Braaam")
    r_reese = find_r("Cyber-Reese Marssi")
    r_djent = find_r("Djent Rautamarssi")
    r_ch_pad = find_r("Katedraalikuoro (Dm-Bb-Gm-A)")
    r_cho_march = find_r("Titaanien Laulu")
    r_rob_call = find_r("Kutsu (Vuoropuhelu)")

    # ── 4. Extend Track to 40 Bars (260 Beats @ 134 BPM ≈ 1:56 + tail ≈ 2:01) ──
    tr = g.get("track_song")
    tp = tr.payload_copy()
    tp["length_bars"] = 40
    lanes = list(tp.get("lanes") or [])
    if not any(ln.get("lane_id") == "violin" for ln in lanes):
        lanes.insert(3, {"lane_id": "violin", "label": "Sooloviulu MPE", "default_channel": "violin"})
    tp["lanes"] = lanes

    clips = list(tp.get("clips") or [])
    # Remove any old fade_out from s5_taiko / s5_pad so Section 05 flows seamlessly into Section 06 Nousu!
    for c in clips:
        if c.get("clip_id") in ("s5_taiko", "s5_pad"):
            c.pop("fade_out_sec", None)

    def add_clip(cid: str, rid: str, lane: str, beat: float, *, gain_db: float = 0.0, fade_in: float = 0.0, fade_out: float = 0.0) -> None:
        cl: dict[str, Any] = {
            "clip_id": cid,
            "source_node_id": rid,
            "realization_id": rid,
            "lane_id": lane,
            "channel": lane,
            "start_beat": str(int(beat) if float(beat).is_integer() else beat),
            "gain_db": str(gain_db),
        }
        if fade_in > 0:
            cl["fade_in_sec"] = str(fade_in)
        if fade_out > 0:
            cl["fade_out_sec"] = str(fade_out)
        clips.append(cl)

    # --- 06 · Nousu — Melodia Nousee (`b=130..156`, B21–B24) ---
    add_clip("s6_choir", r_cho_rise, "choir_svs", 130.0, gain_db=0.5)
    add_clip("s6_pad", r_pad_rise, "choir_pad", 130.0)
    add_clip("s6_vn", r_vn_rise, "violin", 130.0, gain_db=0.5)
    add_clip("s6_spicc", r_spicc_rise, "spiccato", 130.0, gain_db=-0.5)
    add_clip("s6_brass", r_brass_rise, "war_brass", 130.0, gain_db=-1.0)
    add_clip("s6_reese", r_reese_rise, "reese", 130.0)
    add_clip("s6_taiko", r_taiko, "taiko", 130.0)
    add_clip("s6_anvil", r_anvil, "anvil", 130.0)

    # --- 07 · Kliimaksi Wave 1 (`b=156..182`, B25–B28) ---
    add_clip("s7a_choir_m", r_cho_march, "choir_svs", 156.0, gain_db=0.5)
    add_clip("s7a_choir_h", r_cho_satb, "choir_svs", 156.0, gain_db=-0.8)
    add_clip("s7a_pad", r_ch_pad, "choir_pad", 156.0)
    add_clip("s7a_vn", r_vn_climax, "violin", 156.0, gain_db=1.0)
    add_clip("s7a_taiko", r_taiko, "taiko", 156.0)
    add_clip("s7a_kit", r_kit, "kit", 156.0, gain_db=0.5)
    add_clip("s7a_cym", r_cym, "cymbals", 156.0)
    add_clip("s7a_anvil", r_anvil, "anvil", 156.0)
    add_clip("s7a_brass", r_brass, "war_brass", 156.0, gain_db=0.8)
    add_clip("s7a_reese", r_reese, "reese", 156.0, gain_db=0.5)
    add_clip("s7a_djent", r_djent, "djent", 156.0, gain_db=0.5)
    add_clip("s7a_spicc", r_spicc_high, "spiccato", 156.0)

    # --- 07 · Kliimaksi Wave 2 — Peak + Robot Battle (`b=182..208`, B29–B32) ---
    add_clip("s7b_robot", r_rob_call, "robot_voice", 182.0, gain_db=0.5)
    add_clip("s7b_choir_m", r_cho_march, "choir_svs", 182.0, gain_db=0.8)
    add_clip("s7b_choir_h", r_cho_satb, "choir_svs", 182.0, gain_db=-0.4)
    add_clip("s7b_pad", r_ch_pad, "choir_pad", 182.0)
    add_clip("s7b_vn", r_vn_climax, "violin", 182.0, gain_db=1.2)
    add_clip("s7b_taiko", r_taiko, "taiko", 182.0)
    add_clip("s7b_kit", r_kit, "kit", 182.0, gain_db=0.8)
    add_clip("s7b_cym", r_cym, "cymbals", 182.0)
    add_clip("s7b_anvil", r_anvil, "anvil", 182.0)
    add_clip("s7b_brass", r_brass, "war_brass", 182.0, gain_db=1.0)
    add_clip("s7b_reese", r_reese, "reese", 182.0, gain_db=0.5)
    add_clip("s7b_djent", r_djent, "djent", 182.0, gain_db=0.5)
    add_clip("s7b_spicc", r_spicc_high, "spiccato", 182.0)

    # --- 08 · Rauhoitus — Kertosäe Jää Soimaan (`b=208..234`, B33–B36) ---
    add_clip("s8_cym", r_cym, "cymbals", 208.0, gain_db=-2.0)
    add_clip("s8_choir_m", r_cho_march, "choir_svs", 208.0, gain_db=-3.2)
    add_clip("s8_choir_s", r_cho_soft, "choir_svs", 208.0, gain_db=-0.5)
    add_clip("s8_pad", r_pad_calm, "choir_pad", 208.0, gain_db=0.5)
    add_clip("s8_vn", r_vn_calm, "violin", 208.0, gain_db=-1.0)
    add_clip("s8_taiko", r_taiko_calm, "taiko", 208.0, gain_db=-3.5, fade_out=2.0)

    # --- 09 · Hiljenevä Kertosäe (`b=234..260`, B37–B40) — Slow Fade-Out While Chorus Sings! ---
    add_clip("s9_choir_s", r_cho_soft, "choir_svs", 234.0, gain_db=-2.5, fade_out=8.5)
    add_clip("s9_choir_m", r_cho_march, "choir_svs", 234.0, gain_db=-6.5, fade_out=7.5)
    add_clip("s9_pad", r_pad_calm, "choir_pad", 234.0, gain_db=-1.5, fade_out=9.5)

    tp["clips"] = clips
    tp["markers"] = [
        {"beat": 0, "label": "01 · Askeleet Sumussa (13/8)", "color": "#38BDF8"},
        {"beat": 26, "label": "02 · Aikavartija Puhuu (Robot FX)", "color": "#F59E0B"},
        {"beat": 52, "label": "03 · Titaanien Marssi (+Kuoro)", "color": "#EF4444"},
        {"beat": 78, "label": "04 · Robotti & Kuoro (Vuoropuhelu)", "color": "#A855F7"},
        {"beat": 104, "label": "05 · Suvanto (Palauta sekunti)", "color": "#94A3B8"},
        {"beat": 130, "label": "06 · Nousu (Melodia Nousee)", "color": "#38BDF8"},
        {"beat": 156, "label": "07 · Kliimaksi (Rautainen Tuomio)", "color": "#E11D48"},
        {"beat": 208, "label": "08 · Rauhoitus (Kertosäe)", "color": "#22D3EE"},
        {"beat": 234, "label": "09 · Hiljenevä Kertosäe (Fade)", "color": "#64748B"},
    ]
    app.update_node("track_song", {"payload": tp})

    # Clean old arrangement.render and bounce full 2-minute epic master!
    for n in list(g.nodes(kind="realization")):
        if n.origin is not None and getattr(n.origin, "command", "") == "arrangement.render":
            g.delete_node(n.id)
    app._save()

    print("\n=== Phase 4: Bounce Full 40-Bar (~2:01) Aikavartijat Master ===")
    ex = app.runner.render_track_against_mixer(g, "track_song", "mix_master")
    out_wav = project_dir / "aikavartijat_master.wav"
    shutil.copy2(ex.audio_path, out_wav)
    app._save()
    print(f"✓ Master bounced: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB, dur={ex.node.payload.get('duration_sec')}s)")
    return out_wav


if __name__ == "__main__":
    extend_aikavartijat(Path.home() / "super-studio-projects" / "aikavartijat")
