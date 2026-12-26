#!/usr/bin/env python3
"""Extend and polish `~/super-studio-projects/rataskoneisto` to ~90 seconds (54 bars @ 146 BPM, Eb minor).

Preserves 100% of Henri's original clips (`b=0..152`), voices, FX chains, and `8-Bit Crush` automation,
while:
  1. Updating `#project.key` to `Eb minor` (matching Henri's `phrase_0103` / `phrase_0104`: Eb-Gb-Bb / Ab-Cb-Eb)
     and replacing leftover template markers with accurate `Rataskoneisto` section markers.
  2. Polishing `b=0..152` with subterranean `Cyber-Reese` bass pulses on the `Kit + Spiccato` hits,
     crisp `Alasin/Teräs` gear-lock accents, `Sotatorvi` foreshadowing swell (`b=128..136`),
     and a `gestate_beat_repeat_v1` glitch stutter build (`b=148..152`).
  3. Extending `b=152..216` (Bars 39–54 -> 88.8 s + ~3 s tail ≈ 91.5 s):
       - B39–B42 (b=152..168): Ylikierrokset I (Kit + Neural Drums + Reese + Djent + High Spiccato + War Brass)
       - B43–B46 (b=168..184): Ylikierrokset II (Peak + Kello 8-Bit sweep + MPE Solo Violin + Taiko)
       - B47–B50 (b=184..200): Ratakset Hajoavat (Anvil crash -> Kello cool-down + dark Spiccato + Vesiputki)
       - B51–B54 (b=200..216): Sammutus (Kit Beat-Repeat shutdown + War Brass sigh + lone Vesiputki & Anvil chime)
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

from ui.commands import CommandBus, format_command
from ui.server import StudioApp


def _nt(sb: float, dur: float, pitch: int, vel: int = 96, **extra: Any) -> dict[str, Any]:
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


# ── New Eb minor Industrial Clockwork Phrases ────────────────────────────────
# Henri's harmony in `phrase_0104`: beats 0..2 = Ebm (Eb-Gb-Bb), beats 2..4 = Abm (Ab-Cb-Eb) per bar!

def _make_reese_pulse_4bar() -> list[dict[str, Any]]:
    """4-bar subterranean Cyber-Reese bass locked 1:1 with Henri's Ebm <-> Abm Spiccato arpeggio."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        if bar < 3:
            notes.append(_nt(b + 0.0, 1.85, 27, 114))   # Eb1
            notes.append(_nt(b + 2.0, 1.85, 32, 108))   # Ab1
        else:
            # Bar 4 industrial tension lift: Eb1 -> B1 (35) -> Bb1 (34)
            notes.append(_nt(b + 0.0, 1.85, 27, 116))   # Eb1
            notes.append(_nt(b + 2.0, 0.90, 35, 112))   # B1 (Cb2)
            notes.append(_nt(b + 3.0, 0.90, 34, 118))   # Bb1 (V turnaround!)
    return notes


def _make_reese_climax_4bar() -> list[dict[str, Any]]:
    """4-bar driving climax Reese bass with rhythmic syncopated industrial punches."""
    notes: list[dict[str, Any]] = []
    pattern = [
        (0.0, 1.25, 27, 120), (1.5, 0.45, 27, 104), (2.0, 1.25, 32, 116), (3.5, 0.45, 30, 104),
        (4.0, 1.25, 27, 120), (5.5, 0.45, 34, 106), (6.0, 1.25, 32, 116), (7.5, 0.45, 35, 110),
        (8.0, 1.25, 27, 122), (9.5, 0.45, 27, 106), (10.0, 1.25, 32, 118), (11.5, 0.45, 30, 106),
        (12.0, 1.25, 35, 122), (13.5, 0.45, 35, 110), (14.0, 1.85, 34, 124),
    ]
    for sb, d, p, v in pattern:
        notes.append(_nt(sb, d, p, v))
    return notes


def _make_djent_climax_4bar() -> list[dict[str, Any]]:
    """4-bar tight syncopated Eb1/Ab1/B1/Bb1 Djent palm-muted chugs locking with the polymetric kit."""
    notes: list[dict[str, Any]] = []
    hits = [
        # Bar 1: Ebm -> Abm
        (0.0, 0.45, 27, 120), (0.75, 0.35, 27, 104), (1.25, 0.35, 27, 112),
        (2.0, 0.45, 32, 116), (2.75, 0.35, 32, 102), (3.5, 0.35, 27, 108),
        # Bar 2
        (4.0, 0.45, 27, 120), (4.5, 0.35, 27, 100), (5.25, 0.35, 27, 114),
        (6.0, 0.45, 32, 116), (6.75, 0.35, 32, 104), (7.25, 0.45, 35, 114),
        # Bar 3
        (8.0, 0.45, 27, 122), (8.75, 0.35, 27, 106), (9.25, 0.35, 27, 114),
        (10.0, 0.45, 32, 118), (10.75, 0.35, 32, 106), (11.5, 0.35, 30, 110),
        # Bar 4: B1 -> Bb1 power turnaround!
        (12.0, 0.75, 35, 122), (13.0, 0.45, 35, 114), (13.5, 0.35, 35, 110),
        (14.0, 0.75, 34, 124), (15.0, 0.45, 34, 118), (15.5, 0.35, 34, 120),
    ]
    for sb, d, p, v in hits:
        notes.append(_nt(sb, d, p, v))
        notes.append(_nt(sb, d, p + 7, max(80, v - 10)))  # tight fifth power-chug!
    return notes


def _make_spiccato_high_4bar() -> list[dict[str, Any]]:
    """4-bar climax Spiccato Strings: Henri's exact Eb-Gb-Bb / Ab-Cb-Eb motif lifted +12st with Bar 4 climb!"""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        if bar < 3:
            seq = [
                (0.0, 75), (0.5, 78), (1.0, 82), (1.5, 75),
                (2.0, 80), (2.5, 83), (3.0, 75), (3.5, 78),
            ]
        else:
            # Bar 4 dramatic climb over B -> Bb
            seq = [
                (0.0, 75), (0.5, 78), (1.0, 83), (1.5, 78),
                (2.0, 82), (2.5, 83), (3.0, 82), (3.5, 78),
            ]
        for off, p in seq:
            notes.append(_nt(b + off, 0.42, p, 104 if off in (0.0, 2.0) else 92))
    return notes


def _make_war_brass_swell_2bar() -> list[dict[str, Any]]:
    """2-bar ominous low War Brass Braaam swell (`Eb1 + Bb1`) building into the climax."""
    return [
        _nt(0.0, 7.2, 27, 108),  # Eb1
        _nt(0.0, 7.2, 34, 96),   # Bb1
    ]


def _make_war_brass_climax_4bar() -> list[dict[str, Any]]:
    """4-bar colossal War Brass stabs on Bar 1 (Eb) & Bar 3 (Eb) + Bar 4 (Bb)."""
    return [
        _nt(0.0, 3.2, 27, 118), _nt(0.0, 3.2, 34, 108),
        _nt(8.0, 3.2, 27, 120), _nt(8.0, 3.2, 34, 110),
        _nt(14.0, 1.8, 34, 122), _nt(14.0, 1.8, 41, 110),
    ]


def _make_war_brass_shutdown_2bar() -> list[dict[str, Any]]:
    """2-bar deep exhalation on Eb1 as the machine powers down."""
    return [
        _nt(0.0, 7.0, 27, 94),
        _nt(0.0, 7.0, 39, 82),
    ]


def _make_anvil_impact_1bar() -> list[dict[str, Any]]:
    """Single ringing iron anvil strike (`Eb3 = 51` + `Bb3 = 58`) locking big section boundaries."""
    return [
        _nt(0.0, 3.5, 51, 112),
        _nt(0.0, 3.5, 58, 92),
    ]


def _make_anvil_final_chime_2bar() -> list[dict[str, Any]]:
    """Final lonely iron bell strike at shutdown (`Eb4 = 63`)."""
    return [
        _nt(4.0, 3.8, 63, 86),
    ]


def _make_violin_climax_4bar() -> list[dict[str, Any]]:
    """4-bar haunting MPE Solo Violin melody in Eb minor cutting through the Peak Climax!"""
    return [
        _nt(0.0, 2.0, 82, 106, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 40, "rate_hz": 5.6}]),  # Bb5
        _nt(2.0, 2.0, 83, 110, shells=[{"type": "slide", "in_st": -1.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 44, "rate_hz": 5.7}]),  # B5 (Cb6 over Abm!)
        _nt(4.0, 2.0, 78, 104, shells=[{"type": "vibrato", "depth_cents": 38, "rate_hz": 5.5}]),                                                      # Gb5
        _nt(6.0, 2.0, 80, 106, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 42, "rate_hz": 5.6}]),  # Ab5
        _nt(8.0, 2.0, 82, 112, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 46, "rate_hz": 5.8}]),  # Bb5
        _nt(10.0, 2.0, 83, 114, shells=[{"type": "vibrato", "depth_cents": 48, "rate_hz": 5.8}]),                                                     # B5
        _nt(12.0, 2.0, 87, 118, shells=[{"type": "slide", "in_st": -2.0, "out_st": 0.0}, {"type": "vibrato", "depth_cents": 50, "rate_hz": 6.0}]),  # Eb6 climax!
        _nt(14.0, 1.8, 82, 112, shells=[{"type": "vibrato", "depth_cents": 42, "rate_hz": 5.6}, {"type": "fall", "out_st": -3.0}]),                  # Bb5 dramatic fall!
    ]


def _make_neural_drums_climax_4bar() -> list[dict[str, Any]]:
    """4-bar heavy acoustic-industrial drum accents reinforcing Henri's polymetric kit in Climax."""
    notes: list[dict[str, Any]] = [_nt(0.0, 0.5, 49, 120)]  # Crash on downbeat
    for bar in range(4):
        b = bar * 4.0
        notes.append(_nt(b + 0.0, 0.25, 36, 120))
        notes.append(_nt(b + 1.5, 0.25, 36, 98))
        notes.append(_nt(b + 2.0, 0.25, 36, 116))
        notes.append(_nt(b + 1.0, 0.25, 38, 116))
        notes.append(_nt(b + 3.0, 0.25, 38, 122))
        for sub in range(8):
            notes.append(_nt(b + sub * 0.5, 0.20, 46 if sub == 7 else 42, 98 if sub % 2 == 0 else 76))
        if bar == 3:
            notes.extend([
                _nt(b + 3.25, 0.22, 48, 108),
                _nt(b + 3.50, 0.22, 45, 114),
                _nt(b + 3.75, 0.22, 43, 122),
            ])
    return notes


def _make_taiko_peak_4bar() -> list[dict[str, Any]]:
    """4-bar thunderous Taiko war drums pounding through the second half of Climax."""
    notes: list[dict[str, Any]] = []
    for bar in range(4):
        b = bar * 4.0
        notes.append(_nt(b + 0.0, 0.45, 36, 118))
        notes.append(_nt(b + 2.0, 0.45, 36, 112))
        if bar >= 2:
            notes.append(_nt(b + 1.0, 0.35, 41, 104))
            notes.append(_nt(b + 3.0, 0.35, 41, 112))
            notes.append(_nt(b + 3.5, 0.35, 43, 116))
    return notes


def _make_kit_shutdown_2bar() -> list[dict[str, Any]]:
    """2-bar stuttering mechanical wind-down of Henri's 5-7-11-13 kit (loses steam and halts at b=6)."""
    return [
        _nt(0.0, 0.25, 36, 116), _nt(0.5, 0.25, 38, 106), _nt(0.75, 0.25, 42, 92),
        _nt(1.25, 0.25, 36, 102), _nt(2.0, 0.25, 39, 100), _nt(2.5, 0.25, 38, 94),
        _nt(3.5, 0.25, 36, 90), _nt(4.25, 0.25, 42, 78), _nt(5.0, 0.25, 38, 84),
        _nt(6.0, 0.35, 36, 96), _nt(6.0, 0.35, 39, 88),
    ]


def extend_and_polish(project_dir: Path) -> Path:
    # 0. Backup Henri's original studio.json before any edit!
    backup = Path("/tmp/rataskoneisto_backup_studio.json")
    shutil.copy2(project_dir / "studio.json", backup)
    print(f"✓ Backed up original studio.json -> {backup}")

    app = StudioApp(project_dir)
    bus = CommandBus(app)
    g = app.graph

    # 1. Update #project.key to Eb minor (matching Henri's actual Spiccato notes!)
    assert bus.execute('node.set #project.key "Eb minor"').ok

    # Helper to create phrase + render cleanly
    def mk_phrase(name: str, bars: int, notes: list[dict[str, Any]], *, extra: dict[str, Any] | None = None) -> str:
        pid = str(bus.execute(f'phrase.create name="{name}" bars={bars}').data["node"]["id"])
        _set_notes(app, pid, notes, extra=extra)
        return pid

    def ren(pid: str, vid: str, seed: int = 42) -> str:
        r = bus.execute(format_command("render.run", pid, vid, seed=seed))
        assert r.ok, f"Render failed ({pid}, {vid}): {r.error}"
        nid = str(r.data["node"]["id"])
        m = r.data["node"]["payload"].get("metrics") or {}
        print(f"  [RENDER] {g.get(pid).name:32s} -> {nid} (eng={m.get('engine_id')} oct={m.get('oct_fold')} gen={m.get('gen_sec')}s)")
        return nid

    # 2. Freeze Henri's draft clip `phrase_0103` (`Spiccato-Jouset (B5)`) so offline & live match 100%!
    print("\n=== Phase 1: Render New Eb Minor Stems (WASM + MPE Violin + Neural Drums) ===")
    r_spicc_sust = ren("phrase_0103", "voice_spiccato_strings", seed=42)

    p_reese_pulse = mk_phrase("Rataskone: Reese Pulssi (Ebm)", 4, _make_reese_pulse_4bar())
    p_reese_climax = mk_phrase("Rataskone: Reese Ylikierros", 4, _make_reese_climax_4bar())
    p_djent_climax = mk_phrase("Rataskone: Djent Chug (Ebm)", 4, _make_djent_climax_4bar())
    p_spicc_high = mk_phrase("Rataskone: Spiccato Yläoktaavi", 4, _make_spiccato_high_4bar())
    p_brass_swell = mk_phrase("Rataskone: Sotatorvi Nousu", 2, _make_war_brass_swell_2bar())
    p_brass_climax = mk_phrase("Rataskone: Sotatorvi Huippu", 4, _make_war_brass_climax_4bar())
    p_brass_down = mk_phrase("Rataskone: Sotatorvi Sammutus", 2, _make_war_brass_shutdown_2bar())
    p_anvil_hit = mk_phrase("Rataskone: Alasin Isku (Eb)", 1, _make_anvil_impact_1bar())
    p_anvil_end = mk_phrase("Rataskone: Alasin Loppu (Eb4)", 2, _make_anvil_final_chime_2bar())
    p_taiko_peak = mk_phrase("Rataskone: Taiko Huippu", 4, _make_taiko_peak_4bar(), extra={"view_mode": "steps"})
    p_kit_down = mk_phrase("Rataskone: Kit Sammutus", 2, _make_kit_shutdown_2bar(), extra={"view_mode": "steps"})
    p_ndr_climax = mk_phrase("Rataskone: Neurorummut Huippu", 4, _make_neural_drums_climax_4bar(), extra={"view_mode": "steps"})
    p_vn_climax = mk_phrase("Rataskone: MPE-Viulu Huippu (Ebm)", 4, _make_violin_climax_4bar())

    r_reese_pulse = ren(p_reese_pulse, "voice_reese_bass")
    r_reese_climax = ren(p_reese_climax, "voice_reese_bass")
    r_djent_climax = ren(p_djent_climax, "voice_djent_guitar")
    r_spicc_high = ren(p_spicc_high, "voice_spiccato_strings")
    r_brass_swell = ren(p_brass_swell, "voice_war_brass")
    r_brass_climax = ren(p_brass_climax, "voice_war_brass")
    r_brass_down = ren(p_brass_down, "voice_war_brass")
    r_anvil_hit = ren(p_anvil_hit, "voice_anvil")
    r_anvil_end = ren(p_anvil_end, "voice_anvil")
    r_taiko_peak = ren(p_taiko_peak, "voice_taiko")
    r_kit_down = ren(p_kit_down, "voice_kit")
    r_ndr_climax = ren(p_ndr_climax, "voice_neural_drums")
    r_vn_climax = ren(p_vn_climax, "voice_viulu")

    # 3. Polish Mixer gains slightly for massive clarity & zero mud
    def _set_ch_gain(ch_id: str, db: float) -> None:
        if ch_id not in g:
            return
        ch = g.get(ch_id)
        gid = ch.payload.get("gain_node_id")
        if gid and gid in g:
            app.update_node(gid, {"payload": {"value": Decimal(str(db)), "unit": "dB"}})

    _set_ch_gain("ch_reese_bass", -4.2)
    _set_ch_gain("ch_djent_guitar", -5.2)
    _set_ch_gain("ch_war_brass", -6.0)
    _set_ch_gain("ch_metal", -5.5)
    _set_ch_gain("ch_viulu", -2.0)
    _set_ch_gain("ch_neural_drums", -2.2)
    _set_ch_gain("ch_taiko", -2.8)

    # 4. Assemble 54-bar (216 beats ≈ 88.8 s + tail ≈ 91.5 s) Track Arrangement
    tr = g.get("track_song")
    tp = tr.payload_copy()
    tp["name"] = "Rataskoneisto"
    tp["length_bars"] = 54

    # Keep ALL 15 of Henri's original clips (upgrading only draft `clip_12_0103` to its rendered take!)
    clips = []
    for c in tp.get("clips") or []:
        nc = dict(c)
        if nc.get("clip_id") == "clip_12_0103":
            nc["source_node_id"] = r_spicc_sust
            nc["realization_id"] = r_spicc_sust
        clips.append(nc)

    # Verify lane IDs present on track_song
    lane_map = {ln["default_channel"]: ln["lane_id"] for ln in (tp.get("lanes") or [])}
    print("Track lanes:", lane_map)

    def add_clip(cid: str, rid: str, ch_key: str, beat: float, *, gain_db: float = 0.0, fade_in: float = 0.0, fade_out: float = 0.0) -> None:
        lid = lane_map.get(ch_key)
        if not lid:
            lid = f"lane_{ch_key}"
            tp["lanes"] = list(tp.get("lanes") or []) + [{"lane_id": lid, "label": ch_key, "default_channel": ch_key}]
            lane_map[ch_key] = lid
        cl: dict[str, Any] = {
            "clip_id": cid,
            "source_node_id": rid,
            "realization_id": rid,
            "lane_id": lid,
            "channel": ch_key,
            "start_beat": str(int(beat) if float(beat).is_integer() else beat),
            "gain_db": str(gain_db),
        }
        if fade_in > 0:
            cl["fade_in_sec"] = str(fade_in)
        if fade_out > 0:
            cl["fade_out_sec"] = str(fade_out)
        clips.append(cl)

    # Existing Henri realizations we reuse in the climax & breakdown:
    r_kit_poly = "realization_0060"
    r_kello_poly = "realization_0093"
    r_vesi = "realization_0097"
    r_spicc_arp = "realization_0105"

    # --- Subtle Polish inside Henri's `b=0..152` (zero clutter in sparse intro!) ---
    add_clip("rk_reese_32", r_reese_pulse, "reese_bass", 32.0, gain_db=-2.0)
    add_clip("rk_anvil_32", r_anvil_hit, "metal", 32.0, gain_db=-1.5)
    add_clip("rk_reese_64", r_reese_pulse, "reese_bass", 64.0, gain_db=-1.0)
    add_clip("rk_anvil_64", r_anvil_hit, "metal", 64.0, gain_db=-1.0)
    add_clip("rk_reese_104", r_reese_pulse, "reese_bass", 104.0, gain_db=-0.5)
    add_clip("rk_anvil_104", r_anvil_hit, "metal", 104.0, gain_db=-0.5)
    add_clip("rk_brass_128", r_brass_swell, "war_brass", 128.0, gain_db=-1.5, fade_in=0.6)

    # --- Section A: Ylikierrokset I (`b=152..168`, 4 bars, 1:02.5–1:09.1) ---
    add_clip("rk_kit_152", r_kit_poly, "kit", 152.0)
    add_clip("rk_ndr_152", r_ndr_climax, "neural_drums", 152.0)
    add_clip("rk_reese_152", r_reese_climax, "reese_bass", 152.0, gain_db=0.5)
    add_clip("rk_djent_152", r_djent_climax, "djent_guitar", 152.0)
    add_clip("rk_spicc_152", r_spicc_high, "spiccato_strings", 152.0, gain_db=-0.5)
    add_clip("rk_brass_152", r_brass_climax, "war_brass", 152.0)
    add_clip("rk_anvil_152", r_anvil_hit, "metal", 152.0)

    # --- Section B: Ylikierrokset II — Peak + MPE Violin & Kello (`b=168..184`, 4 bars, 1:09.1–1:15.6) ---
    add_clip("rk_kit_168", r_kit_poly, "kit", 168.0)
    add_clip("rk_ndr_168", r_ndr_climax, "neural_drums", 168.0, gain_db=0.5)
    add_clip("rk_taiko_168", r_taiko_peak, "taiko", 168.0)
    add_clip("rk_reese_168", r_reese_climax, "reese_bass", 168.0, gain_db=0.8)
    add_clip("rk_djent_168", r_djent_climax, "djent_guitar", 168.0, gain_db=0.5)
    add_clip("rk_spicc_168", r_spicc_arp, "spiccato_strings", 168.0, gain_db=-1.5)
    add_clip("rk_kello_168", r_kello_poly, "kello", 168.0, gain_db=-1.5)
    add_clip("rk_vn_168", r_vn_climax, "viulu", 168.0, gain_db=1.0)
    add_clip("rk_brass_168", r_brass_climax, "war_brass", 168.0, gain_db=0.5)

    # --- Section C: Ratakset Hajoavat — Breakdown (`b=184..200`, 4 bars, 1:15.6–1:22.2) ---
    add_clip("rk_anvil_184", r_anvil_hit, "metal", 184.0, gain_db=0.5)
    add_clip("rk_kello_184", r_kello_poly, "kello", 184.0, gain_db=-0.5)
    add_clip("rk_spicc_184", r_spicc_sust, "spiccato_strings", 184.0, gain_db=-1.0, fade_in=0.3)
    add_clip("rk_vesi_192", r_vesi, "vesi", 192.0)

    # --- Section D: Sammutus — Shutdown Outro (`b=200..216`, 4 bars, 1:22.2–1:28.8 + tail ≈ 91s) ---
    add_clip("rk_kit_200", r_kit_down, "kit", 200.0, fade_out=0.25)
    add_clip("rk_brass_200", r_brass_down, "war_brass", 200.0, gain_db=-2.0, fade_out=1.2)
    add_clip("rk_vesi_208", r_vesi, "vesi", 208.0, fade_out=1.2)
    add_clip("rk_anvil_208", r_anvil_end, "metal", 208.0, gain_db=-1.0)

    tp["clips"] = clips
    tp["markers"] = [
        {"beat": "0", "label": "01 · Käynnistys (5-7-11-13)", "color": "#38BDF8"},
        {"beat": "16", "label": "02 · Kello & Jouset", "color": "#A855F7"},
        {"beat": "32", "label": "03 · Koneisto Herää", "color": "#F97316"},
        {"beat": "56", "label": "bitcrush", "color": "#EC4899"},
        {"beat": "80", "label": "04 · Vesiputki", "color": "#22D3EE"},
        {"beat": "104", "label": "05 · Raskas Vaihe", "color": "#F59E0B"},
        {"beat": "120", "label": "06 · Jännite & Torvi", "color": "#8B5CF6"},
        {"beat": "152", "label": "07 · Ylikierrokset I", "color": "#EF4444"},
        {"beat": "168", "label": "08 · Ylikierrokset II (Huippu!)", "color": "#E11D48"},
        {"beat": "184", "label": "09 · Ratakset Hajoavat", "color": "#06B6D4"},
        {"beat": "200", "label": "10 · Sammutus", "color": "#94A3B8"},
    ]
    app.update_node("track_song", {"payload": tp})

    # 5. Add dynamic FX automations (preserving Henri's `auto_1_0102` bitcrush @b56+8b!)
    # - Beat Repeat stutter lock on `ch_kit` (slot 4) right before Ylikierrokset (`b=148..152`) & shutdown (`b=204..208`)!
    # - 8-Bit Crush sweep on `ch_kello` (slot 1) during Peak (`b=168..184`) and cool-down (`b=184..200`)!
    def add_auto(lane_id: str, ch_key: str, param: str, start_b: float, dur_b: float, pts: list[tuple[float, float]], label: str) -> None:
        r = bus.execute(format_command(
            "track.add_curve", "track_song", lane=lane_id, channel=ch_key, param=param,
            beat=start_b, dur=dur_b, label=label,
        ))
        assert r.ok, f"track.add_curve failed ({label}): {r.error}"
        cid = str((r.data.get("curve") or r.data.get("node") or {}).get("id") or r.data.get("curve_node_id") or "")
        if not cid:
            cid = str(g.get("track_song").payload["automations"][-1]["curve_node_id"])
        import json as _json
        pt_json = _json.dumps([{"beat": b, "value": v} for b, v in pts], separators=(",", ":"))
        r2 = bus.execute(f"curve.set_points {cid} points='{pt_json}'")
        assert r2.ok, f"curve.set_points failed ({label}): {r2.error}"
        print(f"  [AUTO] {label} @b{start_b}+{dur_b}b -> {cid}")

    add_auto("lane_kit", "kit", "4:knob.wet", 148.0, 4.0, [(0.0, 0.0), (1.0, 0.88), (3.5, 0.92), (4.0, 0.0)], "⚡ Beat Repeat · Lock")
    add_auto("lane_kit", "kit", "4:knob.wet", 203.0, 5.0, [(0.0, 0.0), (1.0, 0.78), (4.5, 0.88), (5.0, 0.0)], "⚡ Beat Repeat · Halt")
    add_auto("lane_kello", "kello", "1:knob.wet", 168.0, 16.0, [(0.0, 0.2), (12.0, 0.85), (16.0, 0.9)], "⚡ 8-Bit Crush · Peak")
    add_auto("lane_kello", "kello", "1:knob.wet", 184.0, 16.0, [(0.0, 0.85), (10.0, 0.25), (16.0, 0.05)], "⚡ 8-Bit Crush · Cool")

    # 6. Remove any old superseded `arrangement.render` nodes so Stale == 0
    for n in list(g.nodes(kind="realization")):
        if n.origin is not None and getattr(n.origin, "command", "") == "arrangement.render":
            g.delete_node(n.id)
    app._save()

    # 7. Bounce final ~90 s master mix!
    print("\n=== Phase 2: Bounce ~90s Master Mix ===")
    ex = app.runner.render_track_against_mixer(g, "track_song", "mix_master")
    out_wav = project_dir / "rataskoneisto_master.wav"
    shutil.copy2(ex.audio_path, out_wav)
    app._save()
    print(f"✓ Master bounced: {out_wav} ({out_wav.stat().st_size / 1e6:.2f} MB, dur={ex.node.payload.get('duration_sec')}s)")
    return out_wav


if __name__ == "__main__":
    extend_and_polish(Path.home() / "super-studio-projects" / "rataskoneisto")
