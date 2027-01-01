"""Tests for `WRK-132` (`SPEC-109`): Diatonic `phrase.rekey` Scale & Mode Remapper + Gesso UI."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from core.rekey import (
    format_key_signature,
    nearest_root_shift,
    rekey_phrase_payload,
    rekey_pitch,
    scale_note_names,
)
from ui.gesso_app import GessoStudioApp


def _render(studio: GessoStudioApp, ui: Any) -> dict[str, Any]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return msgs[-1]["doc"]


def test_core_rekey_d_minor_to_g_major_and_roundtrip() -> None:
    """POS-1: `D minor` -> `G major` maps scale degrees 1..7 bijectively and round-trips exactly."""
    assert scale_note_names("D minor") == ("D", "E", "F", "G", "A", "Bb", "C")
    assert scale_note_names("G major") == ("G", "A", "B", "C", "D", "E", "F#")
    assert nearest_root_shift(2, 7) == 5
    assert nearest_root_shift(2, 0) == -2

    d_min_scale = [62, 64, 65, 67, 69, 70, 72, 74]  # D4 E4 F4 G4 A4 Bb4 C5 D5
    g_maj_expected = [67, 69, 71, 72, 74, 76, 78, 79]  # G4 A4 B4 C5 D5 E5 F#5 G5
    remapped = [rekey_pitch(p, "D minor", "G major") for p in d_min_scale]
    assert remapped == g_maj_expected

    roundtrip = [rekey_pitch(p, "G major", "D minor") for p in remapped]
    assert roundtrip == d_min_scale

    # Octave shift -1 brings G4..G5 down to G3..G4 (-7 st from D4)
    shifted_dn = [rekey_pitch(p, "D minor", "G major", octave_shift=-1) for p in d_min_scale]
    assert shifted_dn == [p - 12 for p in g_maj_expected]


def test_core_rekey_nearest_register_and_accidentals() -> None:
    """POS-2: `D minor` -> `C major` shifts -2 st (not +10) and preserves leading-tone / chromatic inflections."""
    # C4(60), C#4(61, leading tone), D4(62), F4(65, m3), G#4(68, #4)
    src = [60, 61, 62, 65, 68]
    out = [rekey_pitch(p, "D minor", "C major") for p in src]
    assert out == [59, 59, 60, 64, 66]  # B3, B3, C4, E4, F#4

    # `accidental_mode="snap"` forces #4 (G#4) strictly onto diatonic F4/G4
    assert rekey_pitch(68, "D minor", "C major", accidental_mode="snap") in (65, 67)

    # Invalid key fails closed
    with pytest.raises(ValueError):
        rekey_pitch(62, "H major", "G major")
    with pytest.raises(ValueError):
        rekey_phrase_payload({"name": "x", "length_bars": Decimal("2"), "notes": []}, "D minor", "X lydian")
    assert format_key_signature("d", "minor") == "D minor"


def test_command_bus_rekey_derived_live_cascade_and_inplace_undo(tmp_path: Path) -> None:
    """POS-3 & NEG-1: `phrase.rekey` supports live DAG derivation, `phrase.edit_derivation`, `in_place` + Undo, and fails closed on RO."""
    with GessoStudioApp(tmp_path / "proj_wrk132_cmd", clean_starter=False, enable_audio=False) as studio:
        g = studio.controller.graph
        p = g.create_node(
            "phrase",
            {
                "name": "D Minor Melody",
                "length_bars": Decimal("2"),
                "notes": [
                    {"pitch": 62, "start_beat": Decimal("0"), "dur_beats": Decimal("1"), "velocity": 95},
                    {"pitch": 65, "start_beat": Decimal("1"), "dur_beats": Decimal("1"), "velocity": 95},
                    {"pitch": 69, "start_beat": Decimal("2"), "dur_beats": Decimal("1"), "velocity": 95},
                    {"pitch": 70, "start_beat": Decimal("3"), "dur_beats": Decimal("1"), "velocity": 95},
                ],
            },
            name="D Minor Melody",
        )

        # 1. Derive live `phrase.rekey` node (D minor -> G major)
        r_der = studio.run_command(f'phrase.rekey {p.id} from="D minor" to="G major"')
        assert r_der.ok, r_der.error
        der_id = str(r_der.data["node"]["id"])
        der_node = g.get(der_id)
        assert der_node.origin is not None and der_node.origin.command == "phrase.rekey"
        assert [int(n["pitch"]) for n in der_node.payload["notes"]] == [67, 71, 74, 76]  # G4, B4, D5, E5

        # 2. Live edit derivation (`to_key="G minor"`) updates pitches in place
        r_ed = studio.run_command(f'phrase.edit_derivation {der_id} to_key="G minor"')
        assert r_ed.ok, r_ed.error
        assert [int(n["pitch"]) for n in g.get(der_id).payload["notes"]] == [67, 70, 74, 75]  # G4, Bb4, D5, Eb5

        # 3. Fail closed when trying `in_place=true` on a derived read-only phrase
        r_ro = studio.run_command(f'phrase.rekey {der_id} from="G minor" to="A major" in_place=true')
        assert not r_ro.ok

        # 4. In-place rekey on editable source + 1-step Undo restores exact original pitches
        r_ip = studio.run_command(f'phrase.rekey {p.id} from="D minor" to="G major" in_place=true')
        assert r_ip.ok, r_ip.error
        assert [int(n["pitch"]) for n in g.get(p.id).payload["notes"]] == [67, 71, 74, 76]

        r_undo = studio.run_command("undo")
        assert r_undo.ok
        assert [int(n["pitch"]) for n in g.get(p.id).payload["notes"]] == [62, 65, 69, 70]


def test_gesso_rekey_modal_and_live_strip_headless(tmp_path: Path) -> None:
    """Headless Gesso UI flow: Re-Key button -> Detect -> D minor to G major -> Derive -> Live `ƒ REKEY` strip + PNGs."""
    with GessoStudioApp(tmp_path / "proj_wrk132_ui", clean_starter=False, enable_audio=False) as studio:
        g = studio.controller.graph
        p = g.create_node(
            "phrase",
            {
                "name": "Veljen Melodia",
                "length_bars": Decimal("2"),
                "notes": [
                    {"pitch": 62, "start_beat": Decimal("0"), "dur_beats": Decimal("1"), "velocity": 96},
                    {"pitch": 64, "start_beat": Decimal("1"), "dur_beats": Decimal("1"), "velocity": 92},
                    {"pitch": 65, "start_beat": Decimal("2"), "dur_beats": Decimal("1"), "velocity": 94},
                    {"pitch": 69, "start_beat": Decimal("3"), "dur_beats": Decimal("1"), "velocity": 98},
                    {"pitch": 70, "start_beat": Decimal("4"), "dur_beats": Decimal("1"), "velocity": 92},
                    {"pitch": 69, "start_beat": Decimal("5"), "dur_beats": Decimal("1"), "velocity": 94},
                    {"pitch": 65, "start_beat": Decimal("6"), "dur_beats": Decimal("1"), "velocity": 90},
                    {"pitch": 62, "start_beat": Decimal("7"), "dur_beats": Decimal("1"), "velocity": 96},
                ],
            },
            name="Veljen Melodia",
        )
        assert studio.run_command(f"view.focus {p.id} open_editor=true").ok

        def _click(wid: str) -> None:
            studio.notebook.handle_event({"type": "widget_event", "kind": "button", "id": wid})

        def _select(wid: str, val: str) -> None:
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": wid, "value": val})

        with studio.gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            doc0 = _render(studio, ui)
            wmap0 = {w["id"]: w for w in doc0["widgets"]}
            assert "btn_pr_rekey" in wmap0
            # Open Re-Key modal via Piano Roll header button
            _click("btn_pr_rekey")
            assert studio.show_rekey_modal

            # Auto-detect D minor from notes
            _click("btn_rk_detect")
            assert studio._rk_from_root == "D"
            assert studio._rk_from_mode == "minor"

            # Choose target key G major
            _select("rk_to_root", "G")
            _select("rk_to_mode", "major")
            _render(studio, ui)
            Path("/tmp/wrk132_rekey_modal_1280.png").write_bytes(ui.render_png())

            # Test Swap button round-trip
            _click("btn_rk_swap")
            assert (studio._rk_from_root, studio._rk_from_mode) == ("G", "major")
            assert (studio._rk_to_root, studio._rk_to_mode) == ("D", "minor")
            _click("btn_rk_swap")
            assert (studio._rk_from_root, studio._rk_from_mode) == ("D", "minor")
            assert (studio._rk_to_root, studio._rk_to_mode) == ("G", "major")

            # Click `✦ Derive Live Copy` -> opens derived phrase with live `ƒ REKEY` strip!
            _click("btn_rk_derive")
            assert not studio.show_rekey_modal
            der_id = studio.focal_node_id
            assert der_id and der_id != p.id
            der_p = g.get(der_id)
            assert [int(n["pitch"]) for n in der_p.payload["notes"]] == [67, 69, 71, 74, 76, 74, 71, 67]

            _render(studio, ui)
            Path("/tmp/wrk132_rekey_strip_1280.png").write_bytes(ui.render_png())

            # Tweak target mode live in the `ƒ REKEY` strip (`G major` -> `G dorian`)
            _select("pfx_rk_to_mode", "dorian")
            assert [int(n["pitch"]) for n in g.get(der_id).payload["notes"]] == [67, 69, 70, 74, 76, 74, 70, 67]

            # Focus original editable phrase, reopen modal, and apply in place
            assert studio.run_command(f"view.focus {p.id} open_editor=true").ok
            _click("btn_pr_rekey")
            _select("rk_from_root", "D")
            _select("rk_from_mode", "minor")
            _select("rk_to_root", "G")
            _select("rk_to_mode", "major")
            _click("btn_rk_apply")
            assert not studio.show_rekey_modal
            assert [int(n["pitch"]) for n in g.get(p.id).payload["notes"]] == [67, 69, 71, 74, 76, 74, 71, 67]

        # Compact viewport render verification (1024x640)
        with studio.gesso.HeadlessSession(studio.notebook, 1024, 640, software=True) as ui_sm:
            _click("btn_pr_rekey")
            _render(studio, ui_sm)
            Path("/tmp/wrk132_rekey_modal_1024.png").write_bytes(ui_sm.render_png())
