"""Tests for WRK-075 / SPEC-065: Scriptable CommandBus Batch Runner & Bulk Song-Authoring Ergonomics.

Covers:
  - POS-01: Bulk `phrase.set_notes`, `track.add_curve`, and `curve.set_points` with single-step Undo/Redo
  - POS-02: Atomic `tx.begin` / `tx.commit` / `tx.rollback`, `let <var>` expansion, `\\` continuations, and canonical `.ss` round-trip replay
  - POS-03: Subprocess CLI `python3 -m ui.cli run`, `check`, `exec`, stdin `-`, `--json`, and `--emit-transcript`
  - NEG-01: Atomic rollback leaves zero partial mutations on disk & in memory when a later line fails
  - NEG-02: Fail-closed validation (malformed JSON, OOB pitch, nested transactions, orphan-free overlapping curve rejection)
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from ui.commands import CommandBus
from ui.server import StudioApp

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_spec065_pos01_bulk_phrase_set_notes_and_track_add_curve_single_undo(tmp_path: Path) -> None:
    """POS-01: `phrase.set_notes`, `track.add_curve`, and `curve.set_points` commit atomically with 1-step Undo."""
    app = StudioApp(tmp_path / "proj_bulk")
    bus = CommandBus(app)
    orig_notes = list(app.graph.get("phrase_piano").payload["notes"])
    orig_bars = app.graph.get("phrase_piano").payload["length_bars"]

    # 1. Bulk replace notes with shorthand keys & single-quoted JSON + bar count change
    res = bus.execute(
        """phrase.set_notes phrase_piano notes='[{"b":0,"d":1,"p":60,"v":102},{"b":1,"d":1,"p":64,"v":106},{"b":2,"d":2,"p":67,"v":110}]' bars=2"""
    )
    assert res.ok, res.error
    assert res.data["note_count"] == 3
    p_after = app.graph.get("phrase_piano")
    assert len(p_after.payload["notes"]) == 3
    assert str(p_after.payload["length_bars"]) == "2"
    assert [n["pitch"] for n in p_after.payload["notes"]] == [60, 64, 67]

    # Single-step Undo restores exact original starter phrase!
    assert bus.execute("history.undo").ok
    assert app.graph.get("phrase_piano").payload["notes"] == orig_notes
    assert app.graph.get("phrase_piano").payload["length_bars"] == orig_bars

    # Redo + append (`clear=false`) with compact tuple shorthand `[beat, dur, pitch, vel]`
    assert bus.execute("history.redo").ok
    res_app = bus.execute("phrase.set_notes phrase_piano notes='[[4,1,72,115]]' clear=false")
    assert res_app.ok, res_app.error
    assert [n["pitch"] for n in app.graph.get("phrase_piano").payload["notes"]] == [60, 64, 67, 72]

    # 2. Bulk multi-point `track.add_curve` (Tempo Map `master.bpm`) in 1 atomic Undo step
    nodes_before = set(n.id for n in app.graph.nodes())
    r_cv = bus.execute(
        "track.add_curve track_song channel=master param=bpm beat=0 dur=8 points='[[0,95],[4,132],[8,110]]' label='Tempo Ramp'"
    )
    assert r_cv.ok, r_cv.error
    cid = str(r_cv.data["curve_id"])
    assert cid in app.graph
    pts = app.graph.get(cid).payload["points"]
    assert len(pts) == 3 and [float(pt["value"]) for pt in pts] == [95.0, 132.0, 110.0]

    # 3. `curve.set_points` updates curve in 1 step
    r_cp = bus.execute(f"curve.set_points {cid} points='[[0,100,\"step\"],[4,140,\"linear\"],[8,90,\"linear\"]]'")
    assert r_cp.ok, r_cp.error
    assert len(app.graph.get(cid).payload["points"]) == 3
    assert app.graph.get(cid).payload["points"][0]["interp"] == "step"

    # Undo `curve.set_points` then undo `track.add_curve` -> removes both automation entry AND curve node!
    assert bus.execute("history.undo").ok
    assert float(app.graph.get(cid).payload["points"][0]["value"]) == 95.0
    assert bus.execute("history.undo").ok
    assert set(n.id for n in app.graph.nodes()) == nodes_before
    assert not any(a.get("curve_node_id") == cid for a in app.graph.get("track_song").payload.get("automations") or ())


def test_spec065_pos02_atomic_transactions_let_vars_and_roundtrip_replay(tmp_path: Path) -> None:
    """POS-02: `tx.begin`/`tx.commit` collapses to 1 Undo step; emitted canonical `.ss` replays identically."""
    proj_a = tmp_path / "proj_a"
    app_a = StudioApp(proj_a)
    bus_a = CommandBus(app_a)
    undo_depth_0 = len(app_a.graph._undo_stack)
    nodes_0 = set(n.id for n in app_a.graph.nodes())

    script = """
    # Build a 2-bar riff, voice, draft clip & tempo curve in one atomic transaction
    tx.begin label="Build Intro Riff"
    let p_intro phrase.create name="Intro Synth" bars=2
    phrase.set_notes $p_intro \\
        notes='[{"b":0,"d":0.5,"p":60,"v":104},{"b":1,"d":0.5,"p":63,"v":106},{"b":2,"d":1,"p":67,"v":112}]'
    let v_synth voice.create name="Pluck" role=instrument engine=guide_synth
    track.add_clip track_song $p_intro voice=$v_synth beat=0
    track.add_curve track_song channel=master param=bpm beat=0 dur=8 \\
        points='[[0,118],[4,126],[8,120]]'
    tx.commit
    """
    run = bus_a.execute_script(script, atomic=False)
    assert run.ok, f"Script failed at L{run.failed_line}: {run.error}"
    assert "p_intro" in run.variables and "v_synth" in run.variables
    p_id = run.variables["p_intro"]
    v_id = run.variables["v_synth"]
    assert len(app_a.graph.get(p_id).payload["notes"]) == 3
    assert app_a.graph.get(v_id).payload["name"] == "Pluck"
    # Entire 5-command transaction collapsed to EXACTLY 1 Undo step!
    assert len(app_a.graph._undo_stack) == undo_depth_0 + 1
    assert bus_a.last_undo_label == "Build Intro Riff"

    # Export canonical `.ss` transcript (contains concrete IDs, zero `$var` references)
    transcript = bus_a.export_transcript(include_view=False)
    assert "$p_intro" not in transcript
    assert p_id in transcript and v_id in transcript

    # Replay canonical transcript on a fresh project -> identical phrases, voices, notes & curves!
    proj_b = tmp_path / "proj_b"
    app_b = StudioApp(proj_b)
    bus_b = CommandBus(app_b)
    replay_run = bus_b.execute_script(transcript, atomic=True)
    assert replay_run.ok, f"Replay failed at L{replay_run.failed_line}: {replay_run.error}"
    assert app_b.graph.get(p_id).payload == app_a.graph.get(p_id).payload
    assert app_b.graph.get(v_id).payload["name"] == app_a.graph.get(v_id).payload["name"]
    assert len(app_b.graph.get("track_song").payload["automations"]) == len(app_a.graph.get("track_song").payload["automations"])

    # Single Undo in proj_a reverts the ENTIRE transaction cleanly!
    assert bus_a.execute("history.undo").ok
    assert set(n.id for n in app_a.graph.nodes()) == nodes_0


def test_spec065_pos03_and_neg01_cli_run_check_exec_and_atomic_rollback(tmp_path: Path) -> None:
    """POS-03 & NEG-01: Subprocess CLI `check`, `run --atomic --json --emit-transcript`, `exec`, and rollback on error."""
    proj_dir = tmp_path / "cli_proj"
    StudioApp(proj_dir)  # seed starter studio.json
    studio_json = proj_dir / "studio.json"
    orig_bytes = studio_json.read_bytes()

    good_ss = tmp_path / "song.ss"
    good_ss.write_text(
        "# Valid authoring script\n"
        'bpm 128\n'
        'let p1 phrase.create name="CLI Riff" bars=2\n'
        "phrase.set_notes $p1 notes='[[0,1,60,100],[1,1,67,108]]'\n"
        "track.add_curve track_song channel=master param=gain_db beat=0 dur=4 points='[[0,-6],[4,0]]'\n",
        encoding="utf-8",
    )

    # 1. `check` (dry-run) validates cleanly and leaves studio.json byte-for-byte untouched!
    cp_chk = subprocess.run(
        [sys.executable, "-m", "ui.cli", "check", str(good_ss), "--project", str(proj_dir), "--json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert cp_chk.returncode == 0, cp_chk.stdout + cp_chk.stderr
    rep_chk = json.loads(cp_chk.stdout)
    assert rep_chk["ok"] is True and rep_chk["dry_run"] is True and rep_chk["rolled_back"] is True
    assert studio_json.read_bytes() == orig_bytes

    # 2. NEG-01: Failing `--atomic` script rolls back completely (exit 1, zero partial disk mutations!)
    bad_ss = tmp_path / "bad.ss"
    bad_ss.write_text(
        'let p_tmp phrase.create name="Should Roll Back" bars=2\n'
        "phrase.set_notes $p_tmp notes='[[0,1,60,100]]'\n"
        "phrase.set_notes $p_tmp notes='[[0,1,999,100]]'\n",
        encoding="utf-8",
    )
    cp_bad = subprocess.run(
        [sys.executable, "-m", "ui.cli", "run", str(bad_ss), "--project", str(proj_dir), "--atomic", "--json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert cp_bad.returncode == 1
    rep_bad = json.loads(cp_bad.stdout)
    assert rep_bad["ok"] is False and rep_bad["rolled_back"] is True and rep_bad["failed_line"] == 3
    assert studio_json.read_bytes() == orig_bytes

    # 3. `run --atomic --emit-transcript` persists cleanly & emits replayable transcript!
    out_ss = tmp_path / "out_transcript.ss"
    cp_run = subprocess.run(
        [
            sys.executable, "-m", "ui.cli", "run", str(good_ss),
            "--project", str(proj_dir), "--atomic", "--json", "--emit-transcript", str(out_ss),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert cp_run.returncode == 0, cp_run.stdout + cp_run.stderr
    rep_run = json.loads(cp_run.stdout)
    assert rep_run["ok"] is True and rep_run["succeeded"] == 4
    assert out_ss.is_file()

    # Verify persisted state on disk
    reloaded = StudioApp(proj_dir)
    assert float(reloaded.graph.get_tag_node("project.bpm").as_decimal()) == 128.0
    p1_id = rep_run["variables"]["p1"]
    assert len(reloaded.graph.get(p1_id).payload["notes"]) == 2

    # 4. `exec` one-shot command + stdin `-` piping
    cp_exec = subprocess.run(
        [sys.executable, "-m", "ui.cli", "exec", "bpm 134", "--project", str(proj_dir), "--json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert cp_exec.returncode == 0, cp_exec.stdout + cp_exec.stderr
    assert json.loads(cp_exec.stdout)["ok"] is True
    assert float(StudioApp(proj_dir).graph.get_tag_node("project.bpm").as_decimal()) == 134.0

    cp_stdin = subprocess.run(
        [sys.executable, "-m", "ui.cli", "run", "-", "--project", str(proj_dir), "--atomic"],
        input="bpm 112\n",
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert cp_stdin.returncode == 0, cp_stdin.stdout + cp_stdin.stderr
    assert float(StudioApp(proj_dir).graph.get_tag_node("project.bpm").as_decimal()) == 112.0


def test_spec065_neg02_fail_closed_validation_and_zero_orphan_curves(tmp_path: Path) -> None:
    """NEG-02: Bad JSON, nested tx, unmatched commit/rollback, and overlapping `track.add_curve` fail closed cleanly."""
    app = StudioApp(tmp_path / "proj_neg")
    bus = CommandBus(app)

    # Malformed JSON
    assert not bus.execute("phrase.set_notes phrase_piano notes='{bad json}'").ok
    # Non-phrase target
    assert not bus.execute("phrase.set_notes voice_piano notes='[[0,1,60,100]]'").ok
    # Commit / rollback without begin
    assert not bus.execute("tx.commit").ok
    assert not bus.execute("tx.rollback").ok
    # Nested tx.begin rejected, then explicit tx.rollback succeeds cleanly
    assert bus.execute("tx.begin label=outer").ok
    assert not bus.execute("tx.begin label=nested").ok
    assert bus.execute("tx.rollback").ok

    # Overlapping `track.add_curve` must fail closed AND leave zero orphaned `curve` nodes!
    assert bus.execute("track.add_curve track_song channel=piano param=gain_db beat=0 dur=4 points='[[0,-6],[4,0]]'").ok
    curve_count_before = len(app.graph.nodes(kind="curve"))
    r_ov = bus.execute("track.add_curve track_song channel=piano param=gain_db beat=2 dur=4 points='[[0,0],[4,-6]]'")
    assert not r_ov.ok
    assert len(app.graph.nodes(kind="curve")) == curve_count_before
