"""Tests for `WRK-067` / `SPEC-060`: Bar-Scoped Key Signature Modulations (`key_changes`)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from core import (
    PayloadValidationError,
    ProvenanceGraph,
    StaffExportSpec,
    compute_key_change_regions,
    engrave_phrase_to_measures,
    export_musicxml,
    export_sheet_pdf,
    resolve_key_at_bar,
    resolve_key_info_at_bar,
)
from ui.notation_draw import draw_engraved_staff


def _import_gesso():
    import sys

    gesso_py = Path.home() / "gesso" / "python"
    if gesso_py.is_dir() and str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))
    import gesso

    return gesso


def test_spec060_core_validation_and_zero_hash_drift() -> None:
    """SPEC-060 NEG-01 & NEG-02: validate `key_changes` strictly and omit when empty."""
    g = ProvenanceGraph()
    p = g.create_node("phrase", {"name": "Clean", "length_bars": 4, "notes": []})
    s = g.create_node("score", {"name": "Clean Score", "length_bars": 4, "staves": []})
    h_p = p.content_hash
    h_s = s.content_hash
    assert "key_changes" not in p.payload
    assert "key_changes" not in s.payload

    # Explicit empty list omits field and keeps identical content_hash!
    p2 = g.update_node(p.id, {**p.payload_copy(), "key_changes": []})
    s2 = g.update_node(s.id, {**s.payload_copy(), "key_changes": []})
    assert "key_changes" not in p2.payload
    assert "key_changes" not in s2.payload
    assert p2.content_hash == h_p
    assert s2.content_hash == h_s

    # Valid unsorted key_changes are canonically sorted by bar
    s3 = g.update_node(
        s.id,
        {
            **s.payload_copy(),
            "key_changes": [{"bar": 9, "key": "F major"}, {"bar": 5, "key": "D minor"}],
        },
    )
    assert s3.payload["key_changes"] == [{"bar": 5, "key": "D minor"}, {"bar": 9, "key": "F major"}]

    # NEG-01: Invalid entries fail closed
    for bad in (
        [{"bar": 0, "key": "C major"}],
        [{"bar": -2, "key": "C major"}],
        [{"bar": True, "key": "C major"}],
        [{"bar": 3, "key": "F major"}, {"bar": 3, "key": "G major"}],
        [{"bar": 2, "key": "H# nonsense"}],
        "not_a_list",
    ):
        with pytest.raises(PayloadValidationError):
            g.create_node("score", {"name": "Bad", "length_bars": 4, "staves": [], "key_changes": bad})
        with pytest.raises(PayloadValidationError):
            g.create_node("phrase", {"name": "BadP", "length_bars": 4, "notes": [], "key_changes": bad})


def test_spec060_pos01_engraving_spelling_and_click_to_pitch_modulation() -> None:
    """SPEC-060 POS-01: Bar-5 `C major -> F major` modulation spells Bb4 cleanly and shifts clicks to Bb4."""
    kcs = [{"bar": 5, "key": "F major"}]
    assert resolve_key_at_bar(0, "C major", kcs) == "C major"
    assert resolve_key_at_bar(3, "C major", kcs) == "C major"
    assert resolve_key_at_bar(4, "C major", kcs) == "F major"
    assert resolve_key_info_at_bar(4, "C major", kcs).fifths == -1

    regions = compute_key_change_regions(8, "C major", kcs)
    assert len(regions) == 2
    assert regions[0][0] == 0 and regions[0][1] == 4 and regions[0][2].fifths == 0
    assert regions[1][0] == 4 and regions[1][1] == 8 and regions[1][2].fifths == -1

    notes = [
        {"start_beat": Decimal("0"), "dur_beats": Decimal("2"), "pitch": 70, "velocity": 96},   # Bar 1: Bb4 in C major -> needs "b"
        {"start_beat": Decimal("16"), "dur_beats": Decimal("2"), "pitch": 70, "velocity": 96},  # Bar 5: Bb4 in F major -> no accidental!
    ]
    eng = engrave_phrase_to_measures(notes, length_bars=8.0, time_sig="4/4", key="C major", clef="treble", key_changes=kcs)
    m1 = eng.measures[0]
    m5 = eng.measures[4]
    assert m1.key_info is not None and m1.key_info.fifths == 0
    assert m1.key_change_from is None
    assert m1.chords[0].notes[0].accidental == "#"  # Chromatic A#4 in C major (fifths >= 0)

    assert m5.key_info is not None and m5.key_info.fifths == -1
    assert m5.key_change_from is not None and m5.key_change_from.fifths == 0
    assert m5.chords[0].notes[0].accidental == ""  # Bb4 is now diatonic in F major!

    # Inverse click mapping on treble middle line (step 4 = B4 in C major, Bb4 in F major!)
    gesso = _import_gesso()
    sc = gesso.ScreenCanvas()
    sout = draw_engraved_staff(sc, gesso.Color, eng, 0.0, 0.0, 1200.0, 140.0, left_beat=0.0, px_per_beat=30.0)
    y_step4 = sout.sub_staves[0].step_to_y(4)
    res_b1 = sout.screen_to_beat_and_midi(sout.beat_to_x(1.0), y_step4, eng)
    res_b5 = sout.screen_to_beat_and_midi(sout.beat_to_x(17.0), y_step4, eng)
    assert res_b1 is not None and res_b1[1] == 71  # B4 natural in Bar 1 (C major)
    assert res_b5 is not None and res_b5[1] == 70  # Bb4 flat in Bar 5 (F major)!


def test_spec060_pos02_musicxml_and_pdf_modulation_export() -> None:
    """SPEC-060 POS-02: MusicXML 4.0 & Vector PDF 1.4 export mid-song `Eb major -> G major` modulation."""
    notes = [
        {"start_beat": Decimal("0"), "dur_beats": Decimal("4"), "pitch": 63, "velocity": 96},   # Bar 1: Eb4
        {"start_beat": Decimal("16"), "dur_beats": Decimal("4"), "pitch": 66, "velocity": 96},  # Bar 5: F#4
    ]
    spec = StaffExportSpec(
        name="Lead",
        notes=notes,
        length_bars=8.0,
        time_sig="4/4",
        key="Eb major",
        clef="treble",
        key_changes=[{"bar": 5, "key": "G major"}],
    )
    xml_str = export_musicxml([spec], title="Modulation Demo", bpm=120.0, key="Eb major", time_sig="4/4")
    root = ET.fromstring(xml_str)
    measures = root.findall(".//part/measure")
    assert len(measures) == 8
    assert measures[0].find("attributes/key/fifths").text == "-3"
    m5 = measures[4]
    assert m5.find("barline/bar-style").text == "light-light"
    assert m5.find("attributes/key/fifths").text == "1"
    assert m5.find("attributes/key/mode").text == "major"
    # Bar 5 F#4 should spell as F + alter 1
    p_m5 = m5.find("note/pitch")
    assert p_m5 is not None and p_m5.find("step").text == "F" and p_m5.find("alter").text == "1"

    pdf_bytes = export_sheet_pdf([spec], title="Modulation Demo", bpm=120.0, key="Eb major", time_sig="4/4")
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert b"G major" in pdf_bytes
    assert len(pdf_bytes) > 1500


def test_spec060_pos03_commands_and_gesso_ui_score_roll_and_piano_roll(tmp_path: Path) -> None:
    """SPEC-060 POS-03: CommandBus `score/phrase.set_key_change`, Undo/Redo & headless Gesso Score Sheet/Roll + Piano Roll."""
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "proj_mod", enable_audio=False)
    try:
        g = studio.controller.graph
        p_id = "phrase_piano"
        p_hash_orig = g.get(p_id).content_hash

        # Phrase key change + Undo/Redo
        r_pk = studio.run_command(f'phrase.set_key_change {p_id} bar=3 key="D minor"')
        assert r_pk.ok
        assert g.get(p_id).payload["key_changes"] == [{"bar": 3, "key": "D minor"}]
        assert studio.run_command("history.undo").ok
        assert "key_changes" not in g.get(p_id).payload
        assert g.get(p_id).content_hash == p_hash_orig
        assert studio.run_command("history.redo").ok
        assert g.get(p_id).payload["key_changes"] == [{"bar": 3, "key": "D minor"}]

        # Invalid command fails closed
        assert not studio.run_command(f'phrase.set_key_change {p_id} bar=0 key="F major"').ok
        assert not studio.run_command(f'phrase.set_key_change {p_id} bar=2 key="Z# invalid"').ok

        # Score key change + UI rendering in both Sheet and Roll modes + Piano Roll
        r_sc = studio.run_command(f'score.create name="Mod Score" bars=8 phrase={p_id} key="Eb major"')
        assert r_sc.ok
        sc_id = str(r_sc.data["node"]["id"])
        assert studio.run_command(f'score.set_key_change {sc_id} bar=5 key="F major"').ok
        assert g.get(sc_id).payload["key_changes"] == [{"bar": 5, "key": "F major"}]

        with gesso.HeadlessSession(studio.notebook, 1219, 686, software=True) as ui:
            # 1) Score Sheet mode with Bar-5 modulation double-barline + new key signature
            studio.run_command(f"view.focus {sc_id} open_editor=true")
            studio.run_command("view.score_mode sheet")
            studio._sc_mod_bar = 5
            ui.apply(studio.notebook.build_update_messages())
            wids_sc = set(ui.inspect().get("widgets", {}).keys())
            assert "btn_sc_mod_bar_dec" in wids_sc
            assert "btn_sc_mod_bar_inc" in wids_sc
            assert "sc_mod_key_sel" in wids_sc
            Path("/tmp/wrk067_score_sheet_mod.png").write_bytes(ui.render_png())

            # 2) Score Roll mode with per-bar scale shading + ruler modulation pill + click ruler bar
            studio.run_command("view.score_mode roll")
            studio.sc_px_per_beat = 34.0
            ui.apply(studio.notebook.build_update_messages())
            hmap = {hr.id: hr for hr in studio.notebook.ctx.screen.hit_regions}
            assert "score_roll_ruler" in hmap
            Path("/tmp/wrk067_score_roll_mod.png").write_bytes(ui.render_png())

            # Click Bar 3 on `score_roll_ruler` -> sets `_sc_mod_bar == 3`
            rr = hmap["score_roll_ruler"].rect
            click_b3_x = rr[0] + (2.5 * 4.0) * studio.sc_px_per_beat
            ui.click(click_b3_x, rr[1] + rr[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._sc_mod_bar == 3

            # 3) Phrase Piano Roll mode with Bar-3 modulation pill & per-bar shading
            studio.run_command(f"view.focus {p_id} open_editor=true")
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk067_phrase_roll_mod.png").write_bytes(ui.render_png())

            # Clear modulation at bar 5 -> removes key_changes completely
            assert studio.run_command(f"score.set_key_change {sc_id} bar=5 clear=true").ok
            assert "key_changes" not in g.get(sc_id).payload
    finally:
        studio.close()
