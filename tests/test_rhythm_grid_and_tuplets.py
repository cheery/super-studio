"""Tests for `SPEC-041` / `WRK-046`: Moldable Hierarchical Rhythm Grid, Score Tuplets & Groove Tools."""
from __future__ import annotations

from pathlib import Path

import pytest

from core.notation import engrave_phrase_to_measures
from core.procedural import swing_phrase
from core.rhythm_grid import (
    cell_at_beat,
    clear_grid_span,
    default_rhythm_grid,
    extract_tuplet_spans,
    is_default_grid,
    resolve_grid_cells,
    resolve_grid_lines,
    set_grid_span,
    snap_beat_to_grid,
)
from ui.commands import format_command
from ui.gesso_app import GessoStudioApp


def test_hierarchical_rhythm_grid_local_tuplets_nesting_and_swing() -> None:
    """POS-1 & POS-2 & NEG-1 (`core/rhythm_grid.py`): local triplets, 3:2, nested splits, weighted swing, validation."""
    g = default_rhythm_grid(2)
    assert is_default_grid(g)

    # Beat 4 (`[3, 4)`) -> 3-triplet; Beats 5..6 (`[4, 6)`) -> 3:2 quarter-note triplet;
    # Cell 2 of `[4, 6)` (`[5.3333, 6.0)`) -> nested 2-split!
    g = set_grid_span(g, 3.0, 4.0, 3)
    g = set_grid_span(g, 4.0, 6.0, 3)
    g = set_grid_span(g, 5.3333, 6.0, 2)
    # Bar 3 (`[8, 12)`) -> asymmetric [3, 3, 2] clave grouping!
    g = set_grid_span(g, 8.0, 12.0, 3, ratios=[3.0, 3.0, 2.0])
    assert not is_default_grid(g)

    # Check exact local snapping across all four regions
    assert abs(snap_beat_to_grid(g, 0.45, total_beats=12.0) - 0.5) < 1e-3  # straight 1/8
    assert abs(snap_beat_to_grid(g, 3.31, total_beats=12.0) - 3.3333) < 1e-3  # 1/8T triplet
    assert abs(snap_beat_to_grid(g, 4.65, total_beats=12.0) - 4.6667) < 1e-3  # 3:2 quarter triplet
    assert abs(snap_beat_to_grid(g, 5.65, total_beats=12.0) - 5.6667) < 1e-3  # nested duplet inside 3:2!
    assert abs(snap_beat_to_grid(g, 9.48, total_beats=12.0) - 9.5) < 1e-3  # [3, 3, 2] -> 8 + 1.5 = 9.5
    assert abs(snap_beat_to_grid(g, 11.02, total_beats=12.0) - 11.0) < 1e-3  # [3, 3, 2] -> 8 + 3.0 = 11.0

    # Leaf cell durations match exact local subdivision
    c_trip = cell_at_beat(g, 3.4, total_beats=12.0)
    assert abs(c_trip.dur - (1.0 / 3.0)) < 2e-3 and c_trip.is_tuplet
    c_nest = cell_at_beat(g, 5.7, total_beats=12.0)
    assert abs(c_nest.dur - (1.0 / 3.0)) < 2e-3 and c_nest.depth == 1

    # Tuplet spans extracted for Score engraving (`3` and `3:2`, NOT weighted `[3,3,2]`)
    tups = extract_tuplet_spans(g, 12.0)
    assert [(t.start, t.end, t.label) for t in tups] == [(3.0, 4.0, "3"), (4.0, 6.0, "3:2")]

    # Clearing spans leaves grid valid & restores straight beats
    g2 = clear_grid_span(g, 3.0, 12.0)
    assert is_default_grid(g2)

    # NEG-1: invalid spans / ratios raise ValueError
    with pytest.raises(ValueError):
        set_grid_span(g, 4.0, 2.0, 3)
    with pytest.raises(ValueError):
        set_grid_span(g, 0.0, 1.0, 0)
    with pytest.raises(ValueError):
        set_grid_span(g, 0.0, 1.0, 2, ratios=[1.0, -0.5])


def test_swing_phrase_warps_straight_eighths_to_boogie_shuffle() -> None:
    """POS-2 (`core/procedural.py`): `swing_phrase()` warps 1/8 off-beats to 66.7% shuffle cleanly."""
    straight = {
        "name": "Boogie Bass",
        "length_bars": 1,
        "notes": [
            {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 36, "velocity": 100},
            {"start_beat": 0.5, "dur_beats": 0.5, "pitch": 43, "velocity": 80},
            {"start_beat": 1.0, "dur_beats": 0.5, "pitch": 40, "velocity": 98},
            {"start_beat": 1.5, "dur_beats": 0.5, "pitch": 43, "velocity": 80},
        ],
    }
    swung = swing_phrase(straight, amount=0.667, grid_beats=0.5)
    ns = swung["notes"]
    assert abs(float(ns[0]["start_beat"]) - 0.0) < 1e-3
    assert abs(float(ns[0]["dur_beats"]) - 0.667) < 2e-3
    assert abs(float(ns[1]["start_beat"]) - 0.667) < 2e-3
    assert abs(float(ns[1]["dur_beats"]) - 0.333) < 2e-3
    assert abs(float(ns[2]["start_beat"]) - 1.0) < 1e-3
    assert abs(float(ns[3]["start_beat"]) - 1.667) < 2e-3


def test_score_engraver_emits_tuplet_brackets_from_rhythm_grid() -> None:
    """`core/notation.py`: `engrave_phrase_to_measures()` preserves exact tuplet onsets & emits `EngravedTuplet`s."""
    rg = default_rhythm_grid(2)
    rg = set_grid_span(rg, 2.0, 3.0, 3)  # beat 3: 8th-note triplet
    rg = set_grid_span(rg, 4.0, 6.0, 3)  # beats 5-6: 3:2 quarter-note triplet
    notes = [
        {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 60, "velocity": 96},
        {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 64, "velocity": 96},
        # Beat 3 triplet: exact 0.3333 spacing!
        {"start_beat": 2.0, "dur_beats": 0.3333, "pitch": 67, "velocity": 96},
        {"start_beat": 2.3333, "dur_beats": 0.3333, "pitch": 69, "velocity": 96},
        {"start_beat": 2.6667, "dur_beats": 0.3333, "pitch": 70, "velocity": 96},
        {"start_beat": 3.0, "dur_beats": 1.0, "pitch": 72, "velocity": 96},
        # Bar 2 beats 1-2: 3:2 quarter-note triplet!
        {"start_beat": 4.0, "dur_beats": 0.6667, "pitch": 72, "velocity": 96},
        {"start_beat": 4.6667, "dur_beats": 0.6667, "pitch": 70, "velocity": 96},
        {"start_beat": 5.3333, "dur_beats": 0.6667, "pitch": 67, "velocity": 96},
    ]
    eng = engrave_phrase_to_measures(notes, length_bars=2.0, time_sig="4/4", key="C major", rhythm_grid=rg)
    assert len(eng.measures[0].tuplets) == 1
    assert eng.measures[0].tuplets[0].label == "3"
    assert len(eng.measures[0].tuplets[0].chord_indices) == 3
    # Verify exact triplet chord onsets were NOT mangled to 16ths!
    t_chords = [eng.measures[0].chords[i] for i in eng.measures[0].tuplets[0].chord_indices]
    assert abs(t_chords[1].abs_beat - 2.3333) < 1e-3
    assert all(ch.figure == "eighth" for ch in t_chords)

    assert len(eng.measures[1].tuplets) == 1
    assert eng.measures[1].tuplets[0].label == "3:2"
    q_chords = [eng.measures[1].chords[i] for i in eng.measures[1].tuplets[0].chord_indices]
    assert all(ch.figure == "quarter" for ch in q_chords)


def test_spec041_ui_grid_ruler_drum_map_lab_swing_wasm_voice_and_snapshots(tmp_path: Path) -> None:
    """End-to-end UI + CommandBus verification + visual GPU snapshots of Piano Roll Grid Ruler & Score Tuplets."""
    studio = GessoStudioApp(tmp_path / "proj_spec041", enable_audio=False)
    gesso = studio.gesso
    try:
        # 1. `voice.create ... engine=wasm_synth cartridge=gestate_drums_v1` sets `model_ref` cleanly!
        r_dr = studio.run_command('voice.create name="Boogie Kit" role=instrument engine=wasm_synth cartridge=gestate_drums_v1', toast=False)
        assert r_dr.ok
        dr_vid = str(r_dr.data["node"]["id"])
        assert studio.controller.graph.get(dr_vid).payload["model_ref"] == "gestate_drums_v1"

        # 2. Drum-map row labels activate when selecting the drum Voice!
        assert studio.run_command(f"view.select_voice {dr_vid}", toast=False).ok
        dmap = studio._active_drum_map()
        assert dmap.get(36) == "Kick" and dmap.get(38) == "Snare" and dmap.get(51) == "Ride"
        assert studio.run_command("view.select_voice voice_piano", toast=False).ok

        # 3. `phrase.set_grid` persists hierarchical grid in metadata (without breaking Undo/Redo!)
        assert studio.run_command("phrase.set_grid phrase_piano span=2:3 div=3", toast=False).ok
        assert studio.run_command("phrase.set_grid phrase_piano span=4:6 div=3", toast=False).ok
        assert studio.run_command("phrase.set_grid phrase_piano span=8:9 div=2 ratios=2,1", toast=False).ok
        rg = studio._active_rhythm_grid(studio.controller.graph.get("phrase_piano"))
        assert rg is not None and len(rg["spans"]) == 3

        # Add real triplet & 3:2 notes snapped directly to the phrase's hierarchical grid!
        assert studio.run_command("note.add phrase_piano beat=2.0 dur=0.3333 pitch=67 vel=100", toast=False).ok
        assert studio.run_command("note.add phrase_piano beat=2.3333 dur=0.3333 pitch=69 vel=96", toast=False).ok
        assert studio.run_command("note.add phrase_piano beat=2.6667 dur=0.3333 pitch=70 vel=96", toast=False).ok
        assert studio.run_command("note.add phrase_piano beat=4.0 dur=0.6667 pitch=72 vel=102", toast=False).ok
        assert studio.run_command("note.add phrase_piano beat=4.6667 dur=0.6667 pitch=70 vel=98", toast=False).ok
        assert studio.run_command("note.add phrase_piano beat=5.3333 dur=0.6667 pitch=67 vel=98", toast=False).ok

        # Select beat span `[2, 3)` so inline split pills render in header, and snapshot Piano Roll!
        assert studio.run_command("view.focus phrase_piano open_editor=true", toast=False).ok
        studio._pr_grid_sel = (2.0, 3.0)
        with gesso.HeadlessSession(studio.notebook, 1220, 686, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_grid_div3" in wmap and "btn_grid_sw" in wmap
            Path("/tmp/spec041_piano_roll_grid.png").write_bytes(ui.render_png())

            # Switch to Score view and render tuplet brackets (`3` and `3:2`)!
            studio.phrase_view_mode = "score"
            msgs2 = studio.notebook.build_update_messages()
            ui.apply(msgs2)
            assert studio._phrase_score_engraved is not None
            all_tups = [t.label for m in studio._phrase_score_engraved.measures for t in m.tuplets]
            assert "3" in all_tups and "3:2" in all_tups
            Path("/tmp/spec041_score_tuplets.png").write_bytes(ui.render_png())

        # 4. `ƒ Lab` stackable `swing` FX module works via CommandBus!
        r_bd = studio.run_command('phrase.arrange name="Swing Board" bars=4 seed_phrase=phrase_piano', toast=False)
        assert r_bd.ok
        bid = str(r_bd.data["node"]["id"])
        blk_id = studio.controller.graph.get(bid).origin.params["blocks"][0]["block_id"]
        r_fx = studio.run_command(f"lab.fx_add {bid} block_id={blk_id} kind=swing amount=0.667 grid_beats=0.5", toast=False)
        assert r_fx.ok
        fx_id = str(r_fx.data["fx_id"])
        assert studio.run_command(f"lab.fx_update {bid} block_id={blk_id} fx_id={fx_id} amount=0.72", toast=False).ok
    finally:
        studio.close()


def test_bug050_resize_snaps_to_local_end_beat_and_multibeat_swing_applies_per_beat(tmp_path: Path) -> None:
    """`BUG-050`: right-edge resize snaps exact end beat across mixed/tuplet spans; multi-beat `Sw` swings each beat."""
    from ui.gesso_app import KEY_RAIL_W, PR_HEADER_H, PR_RULER_H, VISIBLE_PITCH_ROWS

    studio = GessoStudioApp(tmp_path / "proj_bug050", enable_audio=False)
    gesso = studio.gesso
    try:
        r_p = studio.run_command('phrase.create name="Resize Test" bars=4', toast=False)
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])
        assert studio.run_command(f"view.focus {pid} open_editor=true", toast=False).ok

        # Split Beat 3 (`[2, 3)`) into 3-triplet; place note at `2.3333` (`dur=0.3333`, pitch=67)
        assert studio.run_command(f"phrase.set_grid {pid} span=2:3 div=3", toast=False).ok
        assert studio.run_command(f"note.add {pid} beat=2.3333 dur=0.3333 pitch=67 vel=100", toast=False).ok

        with gesso.HeadlessSession(studio.notebook, 1220, 686, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            px, py, _pw, _ph = studio._pr_rect
            row_h = max(12.0, studio._pr_grid_h() / VISIBLE_PITCH_ROWS)
            ny = py + PR_HEADER_H + PR_RULER_H + (studio.pr_top_pitch - 67) * row_h + row_h * 0.5
            # Grab right edge of note `[2.3333 .. 2.6667]` and drag across into Beat 4 (`4.0`)!
            x0 = px + KEY_RAIL_W + (2.6667 - studio.pr_left_beat) * studio.pr_px_per_beat - 2.0
            x1 = px + KEY_RAIL_W + (4.0 - studio.pr_left_beat) * studio.pr_px_per_beat
            ui.drag((x0, ny), (x1, ny), steps=6)

            nt = studio.controller.graph.get(pid).payload["notes"][0]
            assert abs((float(nt["start_beat"]) + float(nt["dur_beats"])) - 4.0) < 1e-3, (
                f"Right-edge resize failed to snap to beat 4.0: start={nt['start_beat']} dur={nt['dur_beats']}"
            )

        # Multi-beat `Sw` (`btn_grid_sw`) over `[0..4)` applies 66.7% swing to EACH of the 4 beats cleanly,
        # while `Sw~` (`btn_grid_sw_span`) creates ONE long span-wide swing chunk across `[0..4)`!
        studio._pr_grid_sel = (0.0, 4.0)
        studio.notebook.build_update_messages()
        studio.notebook.handle_event({"type": "widget_event", "id": "btn_grid_sw", "kind": "button"})
        rg = studio._active_rhythm_grid(studio.controller.graph.get(pid))
        assert rg is not None
        assert [(sp["start"], sp["end"], sp["div"]) for sp in rg["spans"]] == [
            (0.0, 1.0, 2),
            (1.0, 2.0, 2),
            (2.0, 3.0, 2),
            (3.0, 4.0, 2),
        ]
        studio.notebook.handle_event({"type": "widget_event", "id": "btn_grid_sw_span", "kind": "button"})
        rg2 = studio._active_rhythm_grid(studio.controller.graph.get(pid))
        assert rg2 is not None
        assert [(sp["start"], sp["end"], sp["div"]) for sp in rg2["spans"]] == [(0.0, 4.0, 2)]
    finally:
        studio.close()
