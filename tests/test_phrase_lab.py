"""Tests for `WRK-039`/`SPEC-034` (procedural phrase algebra) & `WRK-040`/`SPEC-035` (Focused Piano-Roll Motif Board in `ƒ Lab`)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import shutil
import sys

import pytest

from core import (
    CycleError,
    arrange_phrases,
    evaluate_arrange_block,
    invert_phrase,
    retrograde_phrase,
    scale_time_phrase,
    slice_phrase,
    voicing_shape_phrase,
)
from ui.commands import CommandBus
from ui.server import StudioApp


def _import_gesso():
    for candidate in (Path("/home/henri/gesso/python"), Path.home() / "gesso" / "python"):
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
            break
    import gesso  # type: ignore

    return gesso


def test_spec034_pos01_motif_algebra_slice_invert_retrograde_scale_time() -> None:
    src = {
        "name": "Motif",
        "length_bars": "4",
        "notes": [
            {"pitch": 60, "start_beat": "0", "dur_beats": "1", "velocity": 96},
            {"pitch": 64, "start_beat": "1", "dur_beats": "1", "velocity": 92},
            {"pitch": 67, "start_beat": "2", "dur_beats": "2", "velocity": 94},
            {"pitch": 72, "start_beat": "8", "dur_beats": "4", "velocity": 100},
        ],
    }

    # Slice bars [0, 1) -> 1 bar containing the first 3 notes
    sl = slice_phrase(src, start_bar=0.0, end_bar=1.0)
    assert float(Decimal(str(sl["length_bars"]))) == 1.0
    assert [int(n["pitch"]) for n in sl["notes"]] == [60, 64, 67]
    assert [float(Decimal(str(n["start_beat"]))) for n in sl["notes"]] == [0.0, 1.0, 2.0]

    # Slice bars [2, 3) -> shifts beat 8 down to beat 0
    sl2 = slice_phrase(src, start_bar=2.0, end_bar=3.0)
    assert len(sl2["notes"]) == 1
    assert int(sl2["notes"][0]["pitch"]) == 72
    assert float(Decimal(str(sl2["notes"][0]["start_beat"]))) == 0.0

    # NEG: invalid slice bounds
    with pytest.raises(ValueError):
        slice_phrase(src, start_bar=3.0, end_bar=2.0)
    with pytest.raises(ValueError):
        slice_phrase(src, start_bar=-1.0, end_bar=2.0)

    # Diatonic inversion in C major around C4 (60): C4->C4(60), E4->A3(57), G4->F3(53), C5->C3(48)
    inv_dia = invert_phrase(src, axis_pitch=60, key="C major", diatonic=True)
    assert [int(n["pitch"]) for n in inv_dia["notes"]] == [60, 57, 53, 48]

    # Chromatic inversion around C4 (60): 60->60, 64->56, 67->53, 72->48
    inv_chr = invert_phrase(src, axis_pitch=60, diatonic=False)
    assert [int(n["pitch"]) for n in inv_chr["notes"]] == [60, 56, 53, 48]

    # Retrograde within 4 bars (16 beats): C5(8..12)->4..8, G4(2..4)->12..14, E4(1..2)->14..15, C4(0..1)->15..16
    ret = retrograde_phrase(src)
    assert [(int(n["pitch"]), float(Decimal(str(n["start_beat"]))), float(Decimal(str(n["dur_beats"])))) for n in ret["notes"]] == [
        (72, 4.0, 4.0),
        (67, 12.0, 2.0),
        (64, 14.0, 1.0),
        (60, 15.0, 1.0),
    ]

    # Time scale ×0.5 -> 2 bars, half starts & durations
    half = scale_time_phrase(src, factor=0.5)
    assert float(Decimal(str(half["length_bars"]))) == 2.0
    assert [(float(Decimal(str(n["start_beat"]))), float(Decimal(str(n["dur_beats"])))) for n in half["notes"]] == [
        (0.0, 0.5),
        (0.5, 0.5),
        (1.0, 1.0),
        (4.0, 2.0),
    ]
    with pytest.raises(ValueError):
        scale_time_phrase(src, factor=0.0)


def test_spec034_pos02_live_in_place_derivation_edit_concat_reorder_cascade_and_undo(tmp_path: Path) -> None:
    app = StudioApp(tmp_path / "lab_proj")
    bus = CommandBus(app)
    g = app.graph

    # Create Tail1 (pitch 67) and Tail2 (pitch 63)
    t1 = str(bus.execute("phrase.create Tail1 bars=1").data["node"]["id"])
    bus.execute(f"note.add {t1} pitch=67 start=0 dur=4 vel=96")
    t2 = str(bus.execute("phrase.create Tail2 bars=1").data["node"]["id"])
    bus.execute(f"note.add {t2} pitch=63 start=0 dur=4 vel=96")

    # Single-node 4-section concat: [phrase_piano (4b), Tail1 (1b), phrase_piano (4b), Tail2 (1b)] = 10b!
    r_cat = bus.execute(f"phrase.concat phrase_piano {t1} phrase_piano {t2}")
    assert r_cat.ok
    cat_id = str(r_cat.data["node"]["id"])
    assert float(Decimal(str(g.get(cat_id).payload["length_bars"]))) == 10.0
    assert int(g.get(cat_id).payload["notes"][-1]["pitch"]) == 63  # ends with Tail2

    # Downstream derived phrase (`phrase.harmonize`) chained off `cat_id`
    r_harm = bus.execute(f"phrase.harmonize {cat_id} degree=3 include_source=false")
    assert r_harm.ok
    harm_id = str(r_harm.data["node"]["id"])
    old_harm_hash = g.get(harm_id).content_hash

    # Live in-place reorder: swap Tail1 & Tail2 -> [phrase_piano, Tail2, phrase_piano, Tail1]
    r_ed = bus.execute(f"phrase.edit_derivation {cat_id} inputs=phrase_piano,{t2},phrase_piano,{t1}")
    assert r_ed.ok
    assert int(g.get(cat_id).payload["notes"][-1]["pitch"]) == 67  # now ends with Tail1!
    assert not g.is_stale(cat_id)
    assert not g.is_stale(harm_id)
    assert g.get(harm_id).content_hash != old_harm_hash

    # 1-step Undo restores original concat order
    assert bus.execute("history.undo").ok
    assert int(g.get(cat_id).payload["notes"][-1]["pitch"]) == 63

    # NEG-01: cyclic input edit raises CycleError without mutating graph
    with pytest.raises(CycleError):
        app.runner.update_procedural_phrase(g, cat_id, inputs={"phrases": [cat_id, t1]})


def test_spec035_pos01_arrange_block_chromatic_diatonic_transforms_and_mute() -> None:
    motif_a = {
        "name": "Motif A",
        "length_bars": "2",
        "notes": [
            {"pitch": 60, "start_beat": "0", "dur_beats": "1", "velocity": 96},
            {"pitch": 64, "start_beat": "1", "dur_beats": "1", "velocity": 92},
            {"pitch": 67, "start_beat": "2", "dur_beats": "2", "velocity": 94},
            {"pitch": 72, "start_beat": "4", "dur_beats": "4", "velocity": 100},
        ],
    }

    # Chromatic transpose +3 semitones (default drag mode)
    notes_chr, dur_chr = evaluate_arrange_block(
        motif_a,
        {"block_id": "b1", "phrase_id": "a", "start_beat": 4.0, "transpose": 3},
        key="C major",
    )
    assert dur_chr == pytest.approx(8.0)
    assert [int(n["pitch"]) for n in notes_chr] == [63, 67, 70, 75]
    assert [float(Decimal(str(n["start_beat"]))) for n in notes_chr] == [4.0, 5.0, 6.0, 8.0]

    # Diatonic transpose +2 scale steps in C major: C4->E4(64), E4->G4(67), G4->B4(71), C5->E5(76)
    notes_dia, _ = evaluate_arrange_block(
        motif_a,
        {"block_id": "b2", "phrase_id": "a", "start_beat": 0.0, "diatonic_shift": 2},
        key="C major",
    )
    assert [int(n["pitch"]) for n in notes_dia] == [64, 67, 71, 76]

    # Trim [0, 4) + Retrograde + Time-scale ×0.5 -> 2 beats long!
    notes_tr, dur_tr = evaluate_arrange_block(
        motif_a,
        {
            "block_id": "b3",
            "phrase_id": "a",
            "start_beat": 0.0,
            "trim_start_beats": 0.0,
            "trim_end_beats": 4.0,
            "retrograde": True,
            "time_scale": 0.5,
        },
        key="C major",
    )
    assert dur_tr == pytest.approx(2.0)
    assert [int(n["pitch"]) for n in notes_tr] == [67, 64, 60]
    assert [float(Decimal(str(n["start_beat"]))) for n in notes_tr] == [0.0, 1.0, 1.5]

    # Harmonize +3rd adds layered harmony notes; `evaluate_arrange_block` keeps ghost notes for UI,
    # while `arrange_phrases` skips muted blocks!
    notes_hm, _ = evaluate_arrange_block(
        motif_a,
        {"block_id": "b4", "phrase_id": "a", "start_beat": 0.0, "trim_end_beats": 4.0, "harm_degree": 3},
        key="C major",
    )
    assert len(notes_hm) == 6
    notes_mut, _ = evaluate_arrange_block(
        motif_a,
        {"block_id": "b5", "phrase_id": "a", "start_beat": 0.0, "mute": True},
        key="C major",
    )
    assert len(notes_mut) == 4  # UI renders ghost notes on muted blocks

    # Full `arrange_phrases` merges multiple blocks and respects explicit `length_bars`
    arranged = arrange_phrases(
        {"a": motif_a},
        [
            {"block_id": "b1", "phrase_id": "a", "start_beat": 0.0, "trim_end_beats": 4.0},
            {"block_id": "b2", "phrase_id": "a", "start_beat": 4.0, "trim_end_beats": 4.0, "transpose": 7},
            {"block_id": "b3", "phrase_id": "a", "start_beat": 8.0, "mute": True},
        ],
        key="C major",
        length_bars=4.0,
        name="Chorus Board",
    )
    assert arranged["name"] == "Chorus Board"
    assert float(Decimal(str(arranged["length_bars"]))) == 4.0
    assert [int(n["pitch"]) for n in arranged["notes"]] == [60, 64, 67, 67, 71, 74]


def test_spec035_pos02_lab_commands_drag_split_cascade_undo_and_cycle_guard(tmp_path: Path) -> None:
    app = StudioApp(tmp_path / "motif_board_proj")
    bus = CommandBus(app)
    g = app.graph

    # Create Motif A (2b, C4-E4-G4-C5) and Motif B (1b, D4-A4)
    a_id = str(bus.execute("phrase.create MotifA bars=2").data["node"]["id"])
    bus.execute(f"note.add {a_id} pitch=60 beat=0 dur=1 vel=96")
    bus.execute(f"note.add {a_id} pitch=64 beat=1 dur=1 vel=96")
    bus.execute(f"note.add {a_id} pitch=67 beat=2 dur=2 vel=96")
    bus.execute(f"note.add {a_id} pitch=72 beat=4 dur=4 vel=96")

    b_id = str(bus.execute("phrase.create MotifB bars=1").data["node"]["id"])
    bus.execute(f"note.add {b_id} pitch=62 beat=0 dur=2 vel=92")
    bus.execute(f"note.add {b_id} pitch=69 beat=2 dur=2 vel=92")

    # Create focused Motif Board with `phrase.arrange`
    r_bd = bus.execute('phrase.arrange name="Chorus Board" bars=8')
    assert r_bd.ok
    bd_id = str(r_bd.data["node"]["id"])
    assert g.get(bd_id).origin.command == "phrase.arrange"
    assert g.get(bd_id).name == "Chorus Board"

    # Drop Motif A at beat 0 and Motif B at beat 8
    r_add1 = bus.execute(f"lab.add_block {bd_id} phrase={a_id} beat=0")
    assert r_add1.ok
    blk1 = str(r_add1.data["block_id"])
    r_add2 = bus.execute(f"lab.add_block {bd_id} phrase={b_id} beat=8 transpose=5")
    assert r_add2.ok
    blk2 = str(r_add2.data["block_id"])
    assert len(g.get(bd_id).payload["notes"]) == 6
    assert int(g.get(bd_id).payload["notes"][-1]["pitch"]) == 74  # 69 + 5

    # Chromatic transpose +2 on block 1 + diatonic shift +1 on block 2
    assert bus.execute(f"lab.update_block {bd_id} block_id={blk1} transpose=2").ok
    assert int(g.get(bd_id).payload["notes"][0]["pitch"]) == 62
    assert bus.execute(f"lab.update_block {bd_id} block_id={blk2} transpose=0 diatonic_shift=1").ok
    assert int(g.get(bd_id).payload["notes"][-1]["pitch"]) == 71  # A4 -> B4 in C major

    # Split block 1 at beat 4 -> produces 2 independent half-blocks
    r_sp = bus.execute(f"lab.split_block {bd_id} block_id={blk1} beat=4")
    assert r_sp.ok
    assert len(g.get(bd_id).origin.params["blocks"]) == 3

    # Duplicate block 2 at beat 12
    r_dup = bus.execute(f"lab.dup_block {bd_id} block_id={blk2} beat=12")
    assert r_dup.ok
    dup_id = str(r_dup.data["block_id"])
    assert len(g.get(bd_id).origin.params["blocks"]) == 4

    # Live cascade: adding a note to source Motif B marks the board stale & recompute updates both copies!
    before_n = len(g.get(bd_id).payload["notes"])
    assert bus.execute(f"note.add {b_id} pitch=65 beat=1 dur=1 vel=90").ok
    assert g.is_stale(bd_id)
    assert bus.execute(f"node.recompute {bd_id}").ok
    assert len(g.get(bd_id).payload["notes"]) == before_n + 2
    assert not g.is_stale(bd_id)

    # Delete duplicate block + 1-step Undo restores it
    assert bus.execute(f"lab.delete_block {bd_id} block_id={dup_id}").ok
    assert len(g.get(bd_id).origin.params["blocks"]) == 3
    assert bus.execute("history.undo").ok
    assert len(g.get(bd_id).origin.params["blocks"]) == 4

    # NEG: Self-nesting cycle is rejected cleanly without mutating the board
    r_cyc = bus.execute(f"lab.add_block {bd_id} phrase={bd_id} beat=16")
    assert not r_cyc.ok
    err_l = (r_cyc.error or r_cyc.summary or "").lower()
    assert "cycle" in err_l or "self-loop" in err_l
    assert len(g.get(bd_id).origin.params["blocks"]) == 4


def test_spec035_gesso_focused_motif_board_ui_scale_and_golden_pngs(tmp_path: Path) -> None:
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "gesso_motif_board", enable_audio=True, start_audio_device=False)
    try:
        g = studio.controller.graph
        # Populate 24 extra phrases to prove the Left Searchable Motif Palette scales cleanly
        for i in range(1, 25):
            r_p = studio.run_command(f'phrase.create "Motif {i:02d}" bars=2')
            assert r_p.ok
        r_ch = studio.run_command('phrase.chords "C | G | Am | F" bars=4 voicing=close')
        assert r_ch.ok
        ch_id = str(r_ch.data["node"]["id"])

        # Create a rich focused Motif Board with transposed, inverted, retrograded & sliced blocks
        r_bd = studio.run_command('phrase.arrange name="Chorus Board" bars=8')
        assert r_bd.ok
        bd_id = str(r_bd.data["node"]["id"])
        r1 = studio.run_command(f"lab.add_block {bd_id} phrase=phrase_piano beat=0 trim_end=8")
        assert r1.ok
        b1 = str(r1.data["block_id"])
        r2 = studio.run_command(f"lab.add_block {bd_id} phrase=phrase_piano beat=8 trim_end=8 transpose=5 invert=true")
        assert r2.ok
        r3 = studio.run_command(f"lab.add_block {bd_id} phrase={ch_id} beat=16 trim_end=8 arp=up")
        assert r3.ok
        r4 = studio.run_command(f"lab.add_block {bd_id} phrase=phrase_piano beat=24 trim_end=8 diatonic_shift=2 retrograde=true")
        assert r4.ok

        assert studio.run_command("view.lab").ok
        studio.selected_phrase_id = bd_id
        studio._lab_board_id = bd_id
        studio._lab_selected_block_id = b1

        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}

            # Topbar `mode_tabs` present; Revolver Bar NOT rendered inside `ƒ Lab`!
            assert "mode_tabs" in wmap
            assert "btn_rev_phrase" not in wmap
            assert "lab_board_sel" in wmap
            assert "lab_pal_search" in wmap
            assert "btn_lab_tool_select" in wmap
            assert "btn_lab_tool_cut" in wmap
            assert "btn_lab_pitch_mode" in wmap
            assert "btn_lab_fx_add" in wmap
            assert "btn_lab_tab_chords" in wmap
            assert "btn_lab_tab_euclid" in wmap
            assert "btn_lab_blk_dup" in wmap
            # Default vertical drag mode is Chromatic (`Pitch: Chr (st)`)
            assert wmap["btn_lab_pitch_mode"]["label"] == "Pitch: Chr (st)"
            assert studio._lab_board_out is not None
            assert len(studio._lab_board_out.blocks) == 4

            # Capture golden PNG of the focused Piano-Roll Motif Board!
            Path("/tmp/phrase_lab_motif_board.png").write_bytes(ui.render_png())
            assert Path("/tmp/phrase_lab_motif_board.png").stat().st_size > 15_000

            # Click `Pitch: Chr (st)` -> switches to `Pitch: Dia (Key)`
            r_pm = wmap["btn_lab_pitch_mode"]["rect"]
            ui.click(r_pm[0] + r_pm[2] * 0.5, r_pm[1] + r_pm[3] * 0.5)
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert studio._lab_pitch_mode == "diatonic"
            assert wmap["btn_lab_pitch_mode"]["label"] == "Pitch: Dia (Key)"

            # Click `+Open` quick FX shortcut -> stacks a `voicing` module on the selected block!
            r_op = wmap["btn_lab_qfx_open"]["rect"]
            ui.click(r_op[0] + r_op[2] * 0.5, r_op[1] + r_op[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            blk1_after = next(b for b in g.get(bd_id).origin.params["blocks"] if b["block_id"] == b1)
            assert len(blk1_after.get("fx") or ()) == 1
            assert blk1_after["fx"][0]["kind"] == "voicing"

            # Activate interactive `✂ Cut` tool and click inside block 1 at beat 4 -> cuts cleanly into 2 pieces!
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            r_ct = wmap["btn_lab_tool_cut"]["rect"]
            ui.click(r_ct[0] + r_ct[2] * 0.5, r_ct[1] + r_ct[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._lab_tool == "cut"
            bout = studio._lab_board_out
            assert bout is not None
            h1 = next(h for h in bout.blocks if h.block_id == b1)
            cut_x = bout.grid_x + (4.0 - bout.left_beat) * bout.px_per_beat
            ui.click(cut_x, h1.y + h1.h * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            assert len(g.get(bd_id).origin.params["blocks"]) == 5
            # Both cut halves inherited the stacked `voicing` FX module!
            assert all(len(b.get("fx") or ()) == 1 for b in g.get(bd_id).origin.params["blocks"][:2])
    finally:
        studio.close()

    # Also verify on a read-only copy of Henri's real project `/home/henri/super-studio-projects/kelkun` (if present)
    kelkun_src = Path("/home/henri/super-studio-projects/kelkun")
    if (kelkun_src / "studio.json").is_file():
        kelkun_copy = tmp_path / "kelkun_ro"
        shutil.copytree(kelkun_src, kelkun_copy)
        k_studio = GessoStudioApp(kelkun_copy, enable_audio=True, start_audio_device=False)
        try:
            assert k_studio.run_command("view.lab").ok
            if "phrase_0030" in k_studio.controller.graph:
                k_studio.selected_phrase_id = "phrase_0030"
                k_studio._lab_board_id = "phrase_0030"
            with gesso.HeadlessSession(k_studio.notebook, 1280, 780, software=True) as ui:
                msgs = k_studio.notebook.build_update_messages()
                ui.apply(msgs)
                assert k_studio._lab_board_out is not None
                assert len(k_studio._lab_board_out.blocks) >= 4
                Path("/tmp/kelkun_motif_board.png").write_bytes(ui.render_png())
                assert Path("/tmp/kelkun_motif_board.png").stat().st_size > 15_000
        finally:
            k_studio.close()


def test_spec036_pos01_universal_voicing_shaper_chords_and_melodies() -> None:
    triad = {
        "name": "C Triad",
        "length_bars": "1",
        "notes": [
            {"pitch": 60, "start_beat": "0", "dur_beats": "4", "velocity": 90},
            {"pitch": 64, "start_beat": "0", "dur_beats": "4", "velocity": 90},
            {"pitch": 67, "start_beat": "0", "dur_beats": "4", "velocity": 90},
        ],
    }
    assert [int(n["pitch"]) for n in voicing_shape_phrase(triad, shape="open")["notes"]] == [60, 67, 76]
    assert [int(n["pitch"]) for n in voicing_shape_phrase(triad, shape="drop2")["notes"]] == [52, 60, 67]
    assert [int(n["pitch"]) for n in voicing_shape_phrase(triad, shape="inv1")["notes"]] == [64, 67, 72]
    assert [int(n["pitch"]) for n in voicing_shape_phrase(triad, shape="inv_dn")["notes"]] == [55, 60, 64]
    assert [int(n["pitch"]) for n in voicing_shape_phrase(triad, shape="keep", octaves=(-1, 0), top_oct=1)["notes"]] == [
        48, 52, 55, 60, 64, 67, 79,
    ]
    # Close collapses an open chord back inside 1 octave
    opened = voicing_shape_phrase(triad, shape="open")
    assert [int(n["pitch"]) for n in voicing_shape_phrase(opened, shape="close")["notes"]] == [60, 64, 67]

    # Works identically on single-note melodies (octave doubling/shifting!)
    melody = {
        "name": "Lead",
        "length_bars": "1",
        "notes": [
            {"pitch": 60, "start_beat": "0", "dur_beats": "1", "velocity": 96},
            {"pitch": 62, "start_beat": "1", "dur_beats": "1", "velocity": 96},
            {"pitch": 64, "start_beat": "2", "dur_beats": "2", "velocity": 96},
        ],
    }
    doubled = voicing_shape_phrase(melody, shape="open", octaves=(0, 1))
    assert [int(n["pitch"]) for n in doubled["notes"]] == [60, 72, 62, 74, 64, 76]


def test_spec036_pos02_stackable_fx_order_rhythm_cycle_guard_and_live_editors(tmp_path: Path) -> None:
    app = StudioApp(tmp_path / "spec036_proj")
    bus = CommandBus(app)
    g = app.graph

    r_ch = bus.execute('phrase.chords "C | G | Am | F" bars=4 octave=3 voicing=close')
    assert r_ch.ok
    ch_id = str(r_ch.data["node"]["id"])

    r_euc = bus.execute("phrase.euclidean 5 8 rot=0 step=0.5 bars=2 pitch=60")
    assert r_euc.ok
    euc_id = str(r_euc.data["node"]["id"])

    # Standalone `phrase.voicing` command
    r_v = bus.execute(f"phrase.voicing {ch_id} shape=open octaves=-1,0 bass_oct=-1")
    assert r_v.ok
    assert len(g.get(str(r_v.data["node"]["id"])).payload["notes"]) > len(g.get(ch_id).payload["notes"])

    # Board with stacked FX: Voicing(open) -> Arp(up, 0.5) -> Harmonize(+3)
    r_bd = bus.execute('phrase.arrange name="Synth Pad" bars=4')
    assert r_bd.ok
    bd_id = str(r_bd.data["node"]["id"])
    r_b1 = bus.execute(f"lab.add_block {bd_id} phrase={ch_id} beat=0")
    assert r_b1.ok
    b1 = str(r_b1.data["block_id"])

    r_f1 = bus.execute(f"lab.fx_add {bd_id} block_id={b1} kind=voicing shape=open octaves=0")
    assert r_f1.ok
    fx1 = str(r_f1.data["fx_id"])
    r_f2 = bus.execute(f"lab.fx_add {bd_id} block_id={b1} kind=arp pattern=up rate=0.5 octaves=1")
    assert r_f2.ok
    fx2 = str(r_f2.data["fx_id"])
    pitches_voic_then_arp = [int(n["pitch"]) for n in g.get(bd_id).payload["notes"]]

    # Reorder stack (`arp` BEFORE `voicing`) -> order-sensitive different output!
    assert bus.execute(f"lab.fx_move {bd_id} block_id={b1} fx_id={fx2} dir=up").ok
    pitches_arp_then_voic = [int(n["pitch"]) for n in g.get(bd_id).payload["notes"]]
    assert pitches_voic_then_arp != pitches_arp_then_voic

    # Add `rhythm` FX linked to Euclidean phrase & verify cycle guard rejects self-rhythm!
    r_f3 = bus.execute(f"lab.fx_add {bd_id} block_id={b1} kind=rhythm phrase_id={euc_id} mode=chord")
    assert r_f3.ok
    assert euc_id in g.get(bd_id).origin.inputs.get("phrases", ())
    r_cyc = bus.execute(f"lab.fx_add {bd_id} block_id={b1} kind=rhythm phrase_id={bd_id} mode=chord")
    assert not r_cyc.ok

    # Live in-place edit of Chords (`progression=`) & Euclidean (`k=`, `n=`, `rot=`) cascades straight to board!
    old_hash = g.get(bd_id).content_hash
    assert bus.execute(f'phrase.edit_derivation {ch_id} progression="Dm | G | C | Am" voicing=drop2').ok
    assert g.get(bd_id).content_hash != old_hash
    old_euc_n = len(g.get(euc_id).payload["notes"])
    assert bus.execute(f"phrase.edit_derivation {euc_id} k=7 n=8 rot=1 step_beats=0.5 bars=2").ok
    assert len(g.get(euc_id).payload["notes"]) > old_euc_n

    # Delete FX module cleanly
    assert bus.execute(f"lab.fx_delete {bd_id} block_id={b1} fx_id={fx1}").ok
    assert len(g.get(bd_id).origin.params["blocks"][0]["fx"]) == 2


def test_spec036_gesso_cut_tool_fx_rack_and_editors_golden_pngs(tmp_path: Path) -> None:
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "gesso_spec036", enable_audio=True, start_audio_device=False)
    try:
        r_ch = studio.run_command('phrase.chords "Am | F | C | G" bars=4 octave=3 voicing=close')
        assert r_ch.ok
        ch_id = str(r_ch.data["node"]["id"])
        r_euc = studio.run_command("phrase.euclidean 5 8 rot=0 step=0.5 bars=2 pitch=60")
        assert r_euc.ok
        euc_id = str(r_euc.data["node"]["id"])

        r_bd = studio.run_command('phrase.arrange name="Lead + Arp Board" bars=8')
        assert r_bd.ok
        bd_id = str(r_bd.data["node"]["id"])
        r_b1 = studio.run_command(f"lab.add_block {bd_id} phrase={ch_id} beat=0")
        assert r_b1.ok
        b1 = str(r_b1.data["block_id"])
        assert studio.run_command(f"lab.fx_add {bd_id} block_id={b1} kind=voicing shape=open octaves=0 bass_oct=-1").ok
        assert studio.run_command(f"lab.fx_add {bd_id} block_id={b1} kind=arp pattern=updown rate=0.5 octaves=2").ok
        assert studio.run_command(f"lab.fx_add {bd_id} block_id={b1} kind=harmonize degree=3 include_source=true").ok
        r_b2 = studio.run_command(f"lab.add_block {bd_id} phrase=phrase_piano beat=16 trim_end=8")
        assert r_b2.ok
        assert studio.run_command(f"lab.fx_add {bd_id} block_id={r_b2.data['block_id']} kind=rhythm phrase_id={euc_id} mode=chord").ok

        assert studio.run_command("view.lab").ok
        studio._lab_board_id = bd_id
        studio.selected_phrase_id = bd_id
        studio._lab_selected_block_id = b1
        studio._lab_tool = "cut"
        studio._lab_cut_hover_beat = 8.0
        studio._lab_cut_hover_block_id = b1
        studio._lab_right_tab = "fx"

        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            # 1) Cut tool active + Stackable FX Rack PNG
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/phrase_lab_cut_stack.png").write_bytes(ui.render_png())
            assert Path("/tmp/phrase_lab_cut_stack.png").stat().st_size > 15_000

            # 2) Inline Chords Editor tab PNG
            studio._lab_tool = "select"
            studio._lab_cut_hover_beat = None
            studio._lab_right_tab = "chords"
            studio._sync_lab_editors_from_selected_block()
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/phrase_lab_chords_editor.png").write_bytes(ui.render_png())
            assert Path("/tmp/phrase_lab_chords_editor.png").stat().st_size > 15_000

            # 3) Inline Euclidean Editor tab PNG (with live visual step pattern!)
            studio._lab_right_tab = "euclid"
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/phrase_lab_euclid_editor.png").write_bytes(ui.render_png())
            assert Path("/tmp/phrase_lab_euclid_editor.png").stat().st_size > 15_000
    finally:
        studio.close()


def test_bug052_lab_board_wheel_and_scrollbar_vertical_horizontal_scroll(tmp_path: Path) -> None:
    """BUG-052: `ƒ Lab` board must accept mouse-wheel scroll (`capture_wheel=True`), cover A0..C8,
    and support draggable vertical (`lab_vscroll`) & horizontal (`lab_hscroll`) scrollbars."""
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp
    from ui.phrase_lab_draw import LAB_MAX_PITCH, LAB_MIN_PITCH, LAB_VISIBLE_PITCH_ROWS

    studio = GessoStudioApp(tmp_path / "bug052_lab_scroll", enable_audio=True, start_audio_device=False)
    try:
        r_bd = studio.run_command('phrase.arrange name="Wide Board" bars=16')
        assert r_bd.ok
        bd_id = str(r_bd.data["node"]["id"])
        assert studio.run_command(f"lab.add_block {bd_id} phrase=phrase_piano beat=0").ok
        assert studio.run_command("view.lab").ok
        studio._lab_board_id = bd_id
        studio.selected_phrase_id = bd_id

        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)

            # 1) Verify ALL 4 interactive board regions register `capture_wheel=True`!
            regions: dict[str, dict] = {}
            for m in msgs:
                doc = m.get("doc") if isinstance(m, dict) else None
                if isinstance(doc, dict):
                    for hr in (doc.get("hit_regions") or []):
                        if isinstance(hr, dict) and hr.get("id"):
                            regions[str(hr["id"])] = hr
            for rid in ("lab_board", "lab_key_rail", "lab_vscroll", "lab_hscroll"):
                assert rid in regions, f"Missing hit_region {rid}"
                assert regions[rid].get("capture_wheel") is True, f"{rid} missing capture_wheel=True"

            # 2) Wheel over `lab_board` scrolls vertically up/down across pitch rows (and reaches above E6 / below C2!)
            start_top = studio._lab_top_pitch
            studio.notebook.handle_event({"type": "wheel", "region_id": "lab_board", "dx": 0.0, "dy": 3.0, "modifiers": {}})
            assert studio._lab_top_pitch > start_top
            studio.notebook.handle_event({"type": "wheel", "region_id": "lab_key_rail", "dx": 0.0, "dy": -5.0, "modifiers": {}})
            assert studio._lab_top_pitch < start_top

            # 3) Dragging `lab_vscroll` moves cleanly to top ceiling (`C8` = 108) and bottom floor (`A0` + rows - 1 = 50)
            bout = studio._lab_board_out
            assert bout is not None
            studio.notebook.handle_event({"type": "pointer_down", "region_id": "lab_vscroll", "button": "left", "local": [6.0, 2.0], "screen": [0.0, 0.0]})
            assert studio._lab_top_pitch == LAB_MAX_PITCH == 108
            studio.notebook.handle_event({"type": "pointer_move", "region_id": "lab_vscroll", "dragging": True, "local": [6.0, bout.grid_h - 2.0]})
            assert studio._lab_top_pitch == LAB_MIN_PITCH + LAB_VISIBLE_PITCH_ROWS - 1
            studio.notebook.handle_event({"type": "pointer_up", "region_id": "lab_vscroll", "button": "left"})
            assert not studio._lab_vscroll_drag

            # 4) Dragging `lab_hscroll` pans horizontally across the 16-bar board!
            studio._lab_top_pitch = 84
            studio.notebook.handle_event({"type": "pointer_down", "region_id": "lab_hscroll", "button": "left", "local": [bout.grid_w - 4.0, 6.0], "screen": [0.0, 0.0]})
            assert studio._lab_left_beat > 10.0
            studio.notebook.handle_event({"type": "pointer_up", "region_id": "lab_hscroll", "button": "left"})
            assert not studio._lab_hscroll_drag

            # 5) Render GPU PNG for visual inspection of scrollbars!
            studio._lab_left_beat = 0.0
            studio._lab_top_pitch = 84
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/bug052_lab_scrollbars.png").write_bytes(ui.render_png())
            assert Path("/tmp/bug052_lab_scrollbars.png").stat().st_size > 15_000
    finally:
        studio.close()


def test_bug053_chord_generator_auto_bars_and_non_power_of_two_lengths(tmp_path: Path) -> None:
    """BUG-053: Chord generator must support Auto bar length (matching progression) plus 3/5/6/7/9/10/12/16 bars
    and never silently truncate progressions whose bar count differs from a power of 2."""
    from core import count_progression_bars, generate_chord_phrase
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp

    assert count_progression_bars("Am | F | G") == 3
    assert count_progression_bars("C | G | Am | F | Dm") == 5
    assert count_progression_bars("C | G | Am | F | Dm | G") == 6
    assert count_progression_bars("C G Am F Em Dm G") == 7

    # Pure core `bars=None` / `bars="auto"` produces exact bar count with zero truncation
    p5 = generate_chord_phrase("C | G | Am | F | Dm", bars="auto")
    assert float(p5["length_bars"]) == 5.0
    assert max(float(n["start_beat"]) for n in p5["notes"]) == 16.0  # Bar 5 starts at beat 16

    studio = GessoStudioApp(tmp_path / "bug053_chords", enable_audio=True, start_audio_device=False)
    try:
        # 1) CLI `phrase.chords` without explicit `bars=` defaults to auto (3 bars -> 3 bars, 7 bars -> 7 bars)
        r3 = studio.run_command('phrase.chords "Am | F | G"')
        assert r3.ok
        p3_id = str(r3.data["node"]["id"])
        assert float(studio.controller.graph.get(p3_id).payload["length_bars"]) == 3.0

        # Editing the auto-bars chord progression from 3 bars -> 5 bars automatically grows phrase to 5 bars!
        r_grow = studio.run_command(f'phrase.edit_derivation {p3_id} progression="Am | F | C | G | Em"')
        assert r_grow.ok
        assert float(studio.controller.graph.get(p3_id).payload["length_bars"]) == 5.0

        # 2) `ƒ Lab` inline Chords editor defaults to `auto`, offers 3/5/6/7/12 bars, and creates 6-bar progression intact
        assert studio._lab_chd_bars == "auto"
        assert studio.run_command("view.lab").ok
        studio._lab_right_tab = "chords"
        studio._lab_chd_prog = "C | G | Am | F | Dm | G"
        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            # Check dropdown options contain Auto (6b), 3, 5, 6, 7, 12
            chd_dd = None
            for m in msgs:
                doc = m.get("doc") if isinstance(m, dict) else None
                if isinstance(doc, dict):
                    for w in (doc.get("widgets") or []):
                        if isinstance(w, dict) and w.get("id") == "lab_chd_bars":
                            chd_dd = w
            assert chd_dd is not None
            opt_keys = [o[0] if isinstance(o, (list, tuple)) else o.get("value") for o in (chd_dd.get("options") or [])]
            for expected in ("auto", "3", "5", "6", "7", "12"):
                assert expected in opt_keys, f"Missing bar option {expected} in {opt_keys}"

            # Render PNG showing `Auto (6b)` in `♫ Chd` tab
            Path("/tmp/bug053_chords_bars.png").write_bytes(ui.render_png())

            # Click `btn_lab_chd_create` -> creates 6-bar phrase, NOT truncated to 4!
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_lab_chd_create", "kind": "button"})
            chd_nodes = [
                n for n in studio.controller.graph.nodes(kind="phrase")
                if n.is_derived and getattr(n.origin, "command", "") == "phrase.chords" and float(n.payload.get("length_bars", 0)) == 6.0
            ]
            assert len(chd_nodes) == 1

            # 3) `ƒ Gen` modal `btn_gen_chords` also uses `auto` even when active phrase is 4 bars!
            studio._comp_chords = "Am | F | C | G | Dm | E7 | Am"
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_gen_chords", "kind": "button"})
            chd_7 = [
                n for n in studio.controller.graph.nodes(kind="phrase")
                if n.is_derived and getattr(n.origin, "command", "") == "phrase.chords" and float(n.payload.get("length_bars", 0)) == 7.0
            ]
            assert len(chd_7) == 1
    finally:
        studio.close()


def test_bug058_bug059_key_aware_chord_presets_live_transpose_and_post_detect_key_change(tmp_path: Path) -> None:
    """BUG-058 & BUG-059: `ƒ Lab` chord presets follow `#project.key` & mode, live-transpose on key change, and `top_key_sel`/`key` work after `key.detect`."""
    from core.procedural import chord_presets_for_key, format_progression_preview
    from ui.gesso_app import GessoStudioApp

    gesso = _import_gesso()

    # 1) Pure core: mode-aware presets + sharp/flat-aware live chord preview
    maj_presets = chord_presets_for_key("F major")
    assert [p[1] for p in maj_presets] == [
        "I | V | vi | IV",
        "vi | IV | I | V",
        "ii7 | V7 | Imaj7 | Imaj7",
    ]
    assert format_progression_preview("I | V | vi | IV", key="F major") == "F | C | Dm | Bb"
    assert format_progression_preview("vi | IV | I | V", key="F major") == "Dm | Bb | F | C"
    assert format_progression_preview("ii7 | V7 | Imaj7 | Imaj7", key="F major") == "Gm7 | C7 | Fmaj7 | Fmaj7"
    assert format_progression_preview("I | V | vi | IV", key="G major") == "G | D | Em | C"
    assert format_progression_preview("ii7 | V7 | Imaj7 | Imaj7", key="D major") == "Em7 | A7 | Dmaj7 | Dmaj7"
    assert format_progression_preview("G | F", key="F major") == "G | F"

    min_presets = chord_presets_for_key("D minor")
    assert [p[1] for p in min_presets] == [
        "i | VI | III | VII",
        "i | iv | v | i",
        "i | VII | VI | V7",
    ]
    assert format_progression_preview("i | VI | III | VII", key="D minor") == "Dm | Bb | F | C"
    assert format_progression_preview("i | iv | v | i", key="D minor") == "Dm | Gm | Am | Dm"
    assert format_progression_preview("i | VII | VI | V7", key="D minor") == "Dm | C | Bb | A7"

    studio = GessoStudioApp(tmp_path / "bug058_chords", enable_audio=True, start_audio_device=False)
    try:
        # 2) Reproduce `avaruuden_tutkimus`: `key.detect` binds `#project.key` to a derived immutable node
        r_det = studio.run_command("key.detect phrase_piano bind=true")
        assert r_det.ok
        det_kn = studio._key_node()
        assert det_kn is not None and not det_kn.is_editable

        # Create a Roman-numeral chord phrase while `#project.key` is STILL the derived `key.detect` node
        assert studio.run_command("view.lab").ok
        studio._lab_right_tab = "chords"

        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())

            # BUG-059: Selecting `F major` via Topbar `top_key_sel` after `key.detect` must succeed cleanly!
            studio.notebook.handle_event({"type": "widget_event", "id": "top_key_sel", "kind": "dropdown", "value": "F major"})
            assert studio._get_key() == "F major"
            assert studio._key_node() is not None and studio._key_node().is_editable

            # BUG-058: Clicking preset buttons in `F major` sets Roman numerals (NEVER hardcoded `C | G | Am | F`)
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_lab_chd_p2", "kind": "button"})
            assert studio._lab_chd_prog == "vi | IV | I | V"
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_lab_chd_p3", "kind": "button"})
            assert studio._lab_chd_prog == "ii7 | V7 | Imaj7 | Imaj7"
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_lab_chd_p1", "kind": "button"})
            assert studio._lab_chd_prog == "I | V | vi | IV"

            # Render PNG in F major (`Key: F major` + `→ F | C | Dm | Bb`)
            msgs_f = studio.notebook.build_update_messages()
            ui.apply(msgs_f)
            Path("/tmp/bug058_lab_chords_f_major.png").write_bytes(ui.render_png())

            # Click `btn_lab_chd_create` -> generates F major chords (`F, C, Dm, Bb`), NOT C major!
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_lab_chd_create", "kind": "button"})
            chd_nodes = [
                n for n in studio.controller.graph.nodes(kind="phrase")
                if n.is_derived and getattr(n.origin, "command", "") == "phrase.chords"
            ]
            assert len(chd_nodes) == 1
            chd_id = chd_nodes[0].id
            bar1_pcs_f = {int(n["pitch"]) % 12 for n in chd_nodes[0].payload["notes"] if float(n["start_beat"]) == 0.0}
            bar4_pcs_f = {int(n["pitch"]) % 12 for n in chd_nodes[0].payload["notes"] if float(n["start_beat"]) == 12.0}
            assert bar1_pcs_f == {5, 9, 0}, f"Expected F major triad {{5,9,0}}, got {bar1_pcs_f}"
            assert bar4_pcs_f == {10, 2, 5}, f"Expected Bb major triad {{10,2,5}}, got {bar4_pcs_f}"

            # Changing `#project.key` -> `G major` instantaneously transposes the Roman-numeral chord phrase!
            studio.notebook.handle_event({"type": "widget_event", "id": "top_key_sel", "kind": "dropdown", "value": "G major"})
            assert studio._get_key() == "G major"
            assert not studio.controller.graph.is_stale(chd_id)
            chd_g = studio.controller.graph.get(chd_id)
            bar1_pcs_g = {int(n["pitch"]) % 12 for n in chd_g.payload["notes"] if float(n["start_beat"]) == 0.0}
            assert bar1_pcs_g == {7, 11, 2}, f"Expected G major triad {{7,11,2}}, got {bar1_pcs_g}"

            # Also test `key.detect` followed by CLI `key "D minor"` (`BUG-059`) + minor presets (`BUG-058`)
            assert studio.run_command("key.detect phrase_piano bind=true").ok
            assert not studio._key_node().is_editable
            r_cli_key = studio.run_command('key "D minor"')
            assert r_cli_key.ok, f"CLI key command failed after key.detect: {r_cli_key.message}"
            assert studio._get_key() == "D minor"

            studio._lab_right_tab = "chords"
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_lab_chd_p1", "kind": "button"})
            assert studio._lab_chd_prog == "i | VI | III | VII"
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_lab_chd_p2", "kind": "button"})
            assert studio._lab_chd_prog == "i | iv | v | i"
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_lab_chd_p3", "kind": "button"})
            assert studio._lab_chd_prog == "i | VII | VI | V7"
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_lab_chd_p1", "kind": "button"})

            msgs_dm = studio.notebook.build_update_messages()
            ui.apply(msgs_dm)
            Path("/tmp/bug058_lab_chords_d_minor.png").write_bytes(ui.render_png())

            studio.notebook.handle_event({"type": "widget_event", "id": "btn_lab_chd_create", "kind": "button"})
            chd_nodes_2 = [
                n for n in studio.controller.graph.nodes(kind="phrase")
                if n.is_derived and getattr(n.origin, "command", "") == "phrase.chords" and n.id != chd_id
            ]
            assert len(chd_nodes_2) == 1
            bar1_pcs_dm = {int(n["pitch"]) % 12 for n in chd_nodes_2[0].payload["notes"] if float(n["start_beat"]) == 0.0}
            assert bar1_pcs_dm == {2, 5, 9}, f"Expected D minor triad {{2,5,9}}, got {bar1_pcs_dm}"
    finally:
        studio.close()
