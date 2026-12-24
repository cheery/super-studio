"""Zero-dependency Standard MIDI (`.mid`), MusicXML 4.0 & Vector Sheet Music PDF tests (`WRK-055` / `SPEC-047`)."""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import xml.etree.ElementTree as ET

import pytest

from core import (
    MidiTrackData,
    StaffExportSpec,
    export_musicxml,
    export_sheet_pdf,
    parse_midi_bytes,
    write_midi_bytes,
)
from engine.protocol import GuideSynthEngine
from ui.gesso_app import GessoStudioApp, _import_gesso


def _make_studio(project_dir: Path) -> GessoStudioApp:
    return GessoStudioApp(
        project_dir,
        engines={"guide_synth": GuideSynthEngine()},
        enable_audio=False,
        start_audio_device=False,
        auto_sync_external=False,
    )


def test_pos01_pos02_pos03_neg01_pure_core_midi_musicxml_pdf_roundtrip(tmp_path: Path) -> None:
    melody = (
        {"start_beat": "0", "dur_beats": "1", "pitch": 68, "velocity": 96, "syllable": "I"},
        {"start_beat": "1", "dur_beats": "0.5", "pitch": 72, "velocity": 92, "syllable": "loi"},
        {"start_beat": "1.5", "dur_beats": "0.5", "pitch": 75, "velocity": 94, "syllable": "nen"},
        {"start_beat": "2", "dur_beats": "2", "pitch": 73, "velocity": 90, "syllable": "mars"},
        {"start_beat": "4", "dur_beats": "1", "pitch": 72, "velocity": 95, "syllable": "si"},
        {"start_beat": "5", "dur_beats": "1", "pitch": 72, "velocity": 88},
        {"start_beat": "5", "dur_beats": "1", "pitch": 75, "velocity": 88},  # simultaneous chord!
    )
    bass = (
        {"start_beat": "0", "dur_beats": "2", "pitch": 44, "velocity": 84},
        {"start_beat": "2", "dur_beats": "2", "pitch": 49, "velocity": 84},
        {"start_beat": "4", "dur_beats": "2", "pitch": 51, "velocity": 86},
        {"start_beat": "6", "dur_beats": "2", "pitch": 44, "velocity": 88},
    )

    # POS-01: Multi-track SMF Format 1 round-trip with Finnish lyrics, BPM, time sig & key
    mid_bytes = write_midi_bytes(
        [
            MidiTrackData(name="Laulu", notes=melody, channel=0),
            MidiTrackData(name="Basso", notes=bass, channel=1),
        ],
        bpm=124.0,
        time_sig="4/4",
        key="Ab major",
    )
    assert mid_bytes[:4] == b"MThd"
    doc = parse_midi_bytes(mid_bytes)
    assert doc.bpm == pytest.approx(124.0, abs=0.1)
    assert doc.time_sig == "4/4"
    assert doc.key == "Ab major"
    assert len(doc.tracks) == 2
    assert doc.tracks[0].name == "Laulu"
    assert len(doc.tracks[0].notes) == len(melody)
    assert [n["pitch"] for n in doc.tracks[0].notes] == [n["pitch"] for n in melody]
    assert [n.get("syllable") for n in doc.tracks[0].notes[:5]] == ["I", "loi", "nen", "mars", "si"]
    assert len(doc.tracks[1].notes) == len(bass)
    for orig, got in zip(bass, doc.tracks[1].notes):
        assert abs(float(orig["start_beat"]) - float(got["start_beat"])) < 0.01
        assert abs(float(orig["dur_beats"]) - float(got["dur_beats"])) < 0.01
        assert orig["pitch"] == got["pitch"]

    # POS-02: MusicXML 4.0 Partwise well-formed XML with key fifths (-4 for Ab major), chords & lyrics
    specs = [
        StaffExportSpec(name="Laulu", notes=melody, length_bars=4, time_sig="4/4", key="Ab major", clef="treble"),
        StaffExportSpec(name="Basso", notes=bass, length_bars=4, time_sig="4/4", key="Ab major", clef="bass"),
    ]
    xml_str = export_musicxml(specs, title="Iloinen Marssi", bpm=124.0, key="Ab major", time_sig="4/4")
    root = ET.fromstring(xml_str)
    assert root.tag == "score-partwise"
    assert root.findtext(".//work-title") == "Iloinen Marssi"
    assert root.findtext(".//key/fifths") == "-4"
    assert root.find(".//chord") is not None
    lyrics = [el.text for el in root.findall(".//lyric/text")]
    assert "I" in lyrics and "loi" in lyrics and "mars" in lyrics

    # POS-03: Pure stdlib Vector PDF 1.4 sheet music
    pdf_bytes = export_sheet_pdf(specs, title="Iloinen Marssi (Ääkköset)", bpm=124.0, key="Ab major", time_sig="4/4")
    assert pdf_bytes.startswith(b"%PDF-1.4\n")
    assert b"xref\n" in pdf_bytes
    assert pdf_bytes.rstrip().endswith(b"%%EOF")
    assert len(pdf_bytes) > 1500
    pdf_out = Path("/tmp/wrk055_sheet_sample.pdf")
    pdf_out.write_bytes(pdf_bytes)
    if shutil.which("pdftoppm"):
        proc = subprocess.run(
            ["pdftoppm", "-png", "-r", "150", "-singlefile", str(pdf_out), "/tmp/wrk055_sheet_sample"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr
        assert Path("/tmp/wrk055_sheet_sample.png").is_file()

    # NEG-01: Malformed MIDI bytes fail closed
    with pytest.raises(ValueError):
        parse_midi_bytes(b"NOT_A_MIDI_FILE")


def test_pos04_neg01_commandbus_drag_drop_context_menu_and_export_modal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = tmp_path / "projects" / "interchange_demo"
    # Prepare a 2-track Reaper-style `.mid` sketch on disk
    sketch_mid = tmp_path / "reaper_space_sketch.mid"
    sketch_mid.write_bytes(
        write_midi_bytes(
            [
                MidiTrackData(
                    name="Lead Synth",
                    notes=(
                        {"start_beat": "0", "dur_beats": "1", "pitch": 69, "velocity": 95},
                        {"start_beat": "1", "dur_beats": "1", "pitch": 72, "velocity": 90},
                        {"start_beat": "2", "dur_beats": "2", "pitch": 76, "velocity": 96},
                    ),
                    channel=0,
                ),
                MidiTrackData(
                    name="Deep Bass",
                    notes=(
                        {"start_beat": "0", "dur_beats": "2", "pitch": 45, "velocity": 88},
                        {"start_beat": "2", "dur_beats": "2", "pitch": 40, "velocity": 88},
                    ),
                    channel=1,
                ),
            ],
            bpm=116.0,
            time_sig="4/4",
            key="A minor",
        )
    )

    gesso = _import_gesso()
    with _make_studio(proj_dir) as studio:
        # NEG-01: Unsupported node kinds fail closed
        assert not studio.run_command("export.musicxml voice_piano").ok
        assert not studio.run_command("export.pdf track_song").ok
        assert not studio.run_command(f"import.midi {tmp_path / 'missing.mid'}").ok

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())

            # POS-04a: Drag-and-drop multi-track `.mid` imports both tracks directly into a multi-lane Track
            # with Draft `(phrase, voice)` clips (ZERO legacy `score` objects created under `SPEC-063`!)
            ui.apply(studio.notebook.handle_event({"type": "file_drop", "paths": [str(sketch_mid)]}))
            assert len(studio.controller.graph.nodes(kind="score")) == 0
            tr_node = studio.controller.graph.get(studio.focal_node_id)
            assert tr_node.kind == "track"
            assert len(tr_node.payload["clips"]) == 2
            assert all(studio.controller.graph.get(c["source_node_id"]).kind == "phrase" for c in tr_node.payload["clips"])

            # POS-04b: Right-click context menu on Track exposes Export MIDI / MusicXML / Sheet PDF
            studio.open_context_menu(tr_node.id, 300.0, 200.0)
            assert studio._context_menu is not None
            labels = [it[0] for it in studio._context_menu["items"]]
            assert any("Export MIDI" in lbl for lbl in labels)
            assert any("Export MusicXML" in lbl for lbl in labels)
            assert any("Export Sheet PDF" in lbl for lbl in labels)
            studio.close_context_menu()

            # POS-04c: 1-click export buttons inside Export Modal export MIDI, MusicXML, and PDF cleanly!
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_open_export", "kind": "button"}))
            assert studio.show_export_modal is True
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_exp_midi", "kind": "button"}))
            assert "Exported MIDI" in studio._export_modal_status
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_exp_musicxml", "kind": "button"}))
            assert "Exported MusicXML" in studio._export_modal_status
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_exp_pdf", "kind": "button"}))
            assert "Exported Sheet PDF" in studio._export_modal_status
            Path("/tmp/wrk055_export_modal_with_notation.png").write_bytes(ui.render_png())

        # Verify all 3 exported files exist and are valid on disk!
        exp_dir = proj_dir / "exports"
        assert list(exp_dir.glob("*.mid"))
        assert list(exp_dir.glob("*.musicxml"))
        assert list(exp_dir.glob("*.pdf"))
