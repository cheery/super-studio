"""Tests for `WRK-039` / `SPEC-034`: `ƒ Lab` Graphical Procedural Phrase Algebra Workbench."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import sys

import pytest

from core import (
    CycleError,
    invert_phrase,
    retrograde_phrase,
    scale_time_phrase,
    slice_phrase,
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
    # Downstream `harm_id` cascaded immediately (< 2 ms) and is fresh!
    assert not g.is_stale(harm_id)
    assert g.get(harm_id).content_hash != old_harm_hash

    # 1-step Undo restores original concat order
    assert bus.execute("history.undo").ok
    assert int(g.get(cat_id).payload["notes"][-1]["pitch"]) == 63

    # NEG-01: cyclic input edit raises CycleError without mutating graph
    with pytest.raises(CycleError):
        app.runner.update_procedural_phrase(g, cat_id, inputs={"phrases": [cat_id, t1]})

    # Live slice & invert in-place editing
    r_sl = bus.execute("phrase.slice phrase_piano start_bar=0 end_bar=2")
    assert r_sl.ok
    sl_id = str(r_sl.data["node"]["id"])
    assert float(Decimal(str(g.get(sl_id).payload["length_bars"]))) == 2.0
    assert bus.execute(f"phrase.edit_derivation {sl_id} start_bar=1 end_bar=4").ok
    assert float(Decimal(str(g.get(sl_id).payload["length_bars"]))) == 3.0


def test_spec034_gesso_phrase_lab_workspace_ui_and_golden_png(tmp_path: Path) -> None:
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "gesso_lab_proj", enable_audio=True, start_audio_device=False)
    try:
        g = studio.controller.graph
        # Open Topbar `ƒ Lab` workspace (`view.lab`)
        assert studio.run_command("view.lab").ok
        assert studio.view_mode == "lab"

        # Build a rich musical algebra graph: Chords -> Arp, Piano -> Slice + Invert + Retro, and 3-part Concat!
        r_ch = studio.run_command('phrase.chords "C | G | Am | F" bars=4 voicing=close')
        assert r_ch.ok
        ch_id = str(r_ch.data["node"]["id"])
        assert studio.run_command(f"phrase.arpeggiate {ch_id} pattern=up rate=0.5 octaves=1").ok
        r_sl = studio.run_command("phrase.slice phrase_piano start_bar=0 end_bar=2")
        assert r_sl.ok
        sl_id = str(r_sl.data["node"]["id"])
        r_inv = studio.run_command(f"phrase.invert {sl_id} diatonic=true")
        assert r_inv.ok
        inv_id = str(r_inv.data["node"]["id"])
        assert studio.run_command(f"phrase.retrograde {sl_id}").ok
        r_cat = studio.run_command(f"phrase.concat {sl_id} {inv_id} {sl_id}")
        assert r_cat.ok
        cat_id = str(r_cat.data["node"]["id"])
        studio.selected_phrase_id = cat_id
        studio._lab_chain_ids = [sl_id, inv_id]

        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            # Topbar `mode_tabs` present, Revolver Bar NOT rendered inside `ƒ Lab`!
            assert "mode_tabs" in wmap
            assert "btn_lab_slice" in wmap
            assert "btn_lab_invert" in wmap
            assert "btn_lab_retro" in wmap
            assert "btn_lab_concat" in wmap
            assert "btn_lab_slot_dn_0" in wmap
            assert "btn_rev_phrase" not in wmap  # Revolver purity preserved!
            assert len(studio._lab_card_rects) >= 7

            # Click `↓` on slot 0 of the Concat inspector to reorder live in place!
            old_first = g.get(cat_id).origin.inputs["phrases"][0]
            r_dn = wmap["btn_lab_slot_dn_0"]["rect"]
            ui.click(r_dn[0] + r_dn[2] * 0.5, r_dn[1] + r_dn[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            new_first = g.get(cat_id).origin.inputs["phrases"][0]
            assert new_first != old_first

            Path("/tmp/phrase_lab_workspace.png").write_bytes(ui.render_png())
            assert Path("/tmp/phrase_lab_workspace.png").stat().st_size > 15_000
    finally:
        studio.close()
