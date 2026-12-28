"""Tests for `tools/rpp_to_midi.py` standalone Reaper `.rpp` -> Standard MIDI extractor."""
from __future__ import annotations

from pathlib import Path

from core.interchange import read_midi_file
from tools.rpp_to_midi import (
    extract_rpp_project,
    format_inspection_report,
    main as rpp_main,
    write_smf_type1,
)

SAMPLE_RPP = """<REAPER_PROJECT 0.1 "7.15/linux" 1700000000
  TEMPO 120 3 4
  <TRACK {AAA-111}
    NAME "Kevät Piano"
    MUTESOLO 0 0 0
    <ITEM
      POSITION 1.5
      LENGTH 3.0
      LOOP 1
      SOFFS 0
      NAME "Chord Loop"
      <SOURCE MIDI
        HASDATA 1 960 QN
        E 0 90 3c 64
        E 0 90 40 5a
        E 960 80 3c 00
        E 0 80 40 00
        E 480 90 43 60
        E 480 80 43 00
        E 960 b0 7b 00
      >
    >
  >
  <TRACK {BBB-222}
    NAME "Muted Bass"
    MUTESOLO 1 0 0
    <ITEM
      POSITION 0
      LENGTH 2.0
      LOOP 0
      <SOURCE MIDI
        HASDATA 1 960 QN
        E 0 90 24 70
        e 480 80 24 00
        Em 480 90 26 60
        Em 480 80 26 00
        E 960 b0 7b 00
      >
    >
  >
  <TRACK {CCC-333}
    NAME "Audio Only"
    <ITEM
      POSITION 0
      LENGTH 4.0
      <SOURCE WAVE
        FILE "guitar.wav"
      >
    >
  >
>
"""


def test_rpp_extracts_tracks_looped_items_muted_notes_and_roundtrips_super_studio_midi(tmp_path: Path) -> None:
    rpp_p = tmp_path / "vanha_idea.rpp"
    rpp_p.write_text(SAMPLE_RPP, encoding="utf-8")

    proj = extract_rpp_project(rpp_p)
    assert proj.bpm == 120.0
    assert proj.time_sig == "3/4"
    # Audio-only track excluded cleanly; 2 MIDI tracks kept
    assert len(proj.tracks) == 2

    # Track 1: starts at 1.5s (= 3.0 QN at 120 BPM), length 3.0s (= 6.0 QN), source loop len = 2880/960 = 3.0 QN -> 2 exact loops!
    tr1 = proj.tracks[0]
    assert tr1.name == "Kevät Piano"
    assert not tr1.muted
    assert tr1.note_count == 6  # 3 notes x 2 loop iterations!
    assert [round(n.start_qn, 3) for n in tr1.notes] == [3.0, 3.0, 4.5, 6.0, 6.0, 7.5]
    assert [n.pitch for n in tr1.notes] == [60, 64, 67, 60, 64, 67]

    # Track 2: muted track kept by default, muted inline note `Em` skipped!
    tr2 = proj.tracks[1]
    assert tr2.name == "Muted Bass"
    assert tr2.muted
    assert tr2.note_count == 1
    assert tr2.notes[0].pitch == 36 and round(tr2.notes[0].end_qn, 3) == 0.5

    # Export multi-track .mid and verify round-trip through Super Studio's own `core.interchange.read_midi_file`!
    mid_p = tmp_path / "vanha_idea.mid"
    write_smf_type1(
        mid_p,
        bpm=proj.bpm,
        time_sig_num=proj.time_sig_num,
        time_sig_den=proj.time_sig_den,
        tracks=list(proj.tracks),
    )
    parsed = read_midi_file(mid_p)
    assert abs(float(parsed.bpm) - 120.0) < 0.1
    assert parsed.time_sig == "3/4"
    assert len(parsed.tracks) == 2
    assert parsed.tracks[0].name == "Kevät Piano"
    assert len(parsed.tracks[0].notes) == 6
    assert parsed.tracks[0].notes[0]["pitch"] == 60
    assert abs(float(parsed.tracks[0].notes[0]["start_beat"]) - 3.0) < 0.01


def test_rpp_cli_inspect_split_and_skip_muted(tmp_path: Path, capsys) -> None:
    sub = tmp_path / "backups"
    sub.mkdir()
    rpp_p = sub / "demo.rpp"
    rpp_p.write_text(SAMPLE_RPP, encoding="utf-8")

    # 1. Inspect folder report
    assert rpp_main(["--inspect", str(sub)]) == 0
    out = capsys.readouterr().out
    assert "1/1 projektissa MIDI-raitoja" in out
    assert "3/4" in out and "Kevät Piano" in out

    # 2. Split per-track export skipping muted tracks
    out_dir = tmp_path / "split_out"
    assert rpp_main([str(rpp_p), "--split", "--skip-muted", "-o", str(out_dir)]) == 0
    mids = sorted(out_dir.glob("*.mid"))
    assert len(mids) == 1
    assert "Kevat_Piano" in mids[0].name
    parsed = read_midi_file(mids[0])
    assert len(parsed.tracks) == 1 and len(parsed.tracks[0].notes) == 6
