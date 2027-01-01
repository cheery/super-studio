"""WRK-060 / SPEC-052 tests: Phrase Front & Back Tails ("Etuhäntä & Takahäntä").

Covers:
  - POS-01: Default phrase omits `lead_in_beats`/`tail_out_beats` (zero golden-hash drift);
            non-zero tails persist canonically and allow notes in `[-lead, core+tail)`
  - POS-02: Phrase render shifts notes by `+lead_in_beats` and populates `lead_in_sec`,
            `core_duration_sec`, `tail_sec`; Track placement at Bar 5 (`start_beat=16`)
            renders real audio energy BEFORE Bar 5 (pickup), ON Bar 5 Beat 1, and AFTER Bar 8 (tail)
  - POS-03: Piano Roll UI controls (`btn_pr_lead_tail`, `btn_pr_back_tail`), negative-beat
            ruler (`-2`, `-1`, `B1`, `+Tail`, `+1`), snapping/moving into negative beats,
            and Track Timeline teal/amber wing rendering (with optional PNG dump)
  - POS-04: `phrase.set_tails` with `trim=true` + atomic `history.undo`
  - NEG-01: Note before `-lead_in_beats` or out-of-range tail length rejected in `core/kinds.py`
  - NEG-02: `phrase.set_tails` shrinking `lead` with `trim=false` over pickup notes rejected cleanly
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from core import PayloadValidationError, compute_content_hash, default_kind_registry
from engine.audio_io import read_audio_file
from ui.gesso_app import GessoStudioApp


_REG = default_kind_registry()


def normalize_payload(kind: str, payload: dict) -> dict:
    return _REG.validate_and_normalize(kind, payload)


def _screen_texts(msgs: list[dict]) -> list[str]:
    out: list[str] = []
    for m in msgs:
        for cmd in (m.get("doc") or {}).get("screen_commands", []):
            txt = cmd.get("text") or cmd.get("content")
            if isinstance(txt, str):
                out.append(txt)
    return out


def _widget_ids(msgs: list[dict]) -> set[str]:
    out: set[str] = set()
    for m in msgs:
        for w in (m.get("doc") or {}).get("widgets", []):
            if "id" in w:
                out.add(str(w["id"]))
    return out


def test_wrk060_core_normalization_and_zero_hash_drift() -> None:
    # POS-01: Zero-tail phrase omits `lead_in_beats` / `tail_out_beats` so v1 hashes stay identical
    base_payload = {
        "name": "Core Only",
        "length_bars": 4,
        "notes": [{"pitch": 60, "start_beat": 0, "dur_beats": 1, "vel": 100}],
    }
    norm_a = normalize_payload("phrase", base_payload)
    norm_b = normalize_payload("phrase", {**base_payload, "lead_in_beats": 0, "tail_out_beats": "0.0"})
    assert "lead_in_beats" not in norm_a
    assert "tail_out_beats" not in norm_a
    assert norm_a == norm_b
    assert compute_content_hash("phrase", norm_a) == compute_content_hash("phrase", norm_b)

    # Non-zero Front & Back Tails persist canonically and permit negative & overhang beats
    tailed = normalize_payload(
        "phrase",
        {
            "name": "Fill Phrase",
            "length_bars": 4,
            "lead_in_beats": 2,
            "tail_out_beats": 2,
            "notes": [
                {"pitch": 38, "start_beat": -2, "dur_beats": 0.5, "vel": 96},
                {"pitch": 45, "start_beat": -0.5, "dur_beats": 0.5, "vel": 104},
                {"pitch": 36, "start_beat": 0, "dur_beats": 1.0, "vel": 115},
                {"pitch": 49, "start_beat": 16, "dur_beats": 1.5, "vel": 110},
            ],
        },
    )
    assert tailed["lead_in_beats"] == "2"
    assert tailed["tail_out_beats"] == "2"
    assert [n["start_beat"] for n in tailed["notes"]] == ["-2", "-0.5", "0", "16"]

    # NEG-01: Notes earlier than -lead_in_beats or invalid tail bounds are rejected
    with pytest.raises(PayloadValidationError, match="start_beat"):
        normalize_payload(
            "phrase",
            {
                "name": "Too Early",
                "length_bars": 4,
                "lead_in_beats": 2,
                "notes": [{"pitch": 38, "start_beat": -2.5, "dur_beats": 0.5, "vel": 90}],
            },
        )
    with pytest.raises(PayloadValidationError, match="lead_in_beats"):
        normalize_payload("phrase", {"name": "Neg Lead", "length_bars": 4, "lead_in_beats": -1, "notes": []})
    with pytest.raises(PayloadValidationError, match="tail_out_beats"):
        normalize_payload("phrase", {"name": "Huge Tail", "length_bars": 4, "tail_out_beats": 24, "notes": []})


def test_wrk060_render_timing_and_track_bounce_energy(tmp_path: Path) -> None:
    app = GessoStudioApp(tmp_path / "proj_tails_audio", enable_audio=False)
    try:
        # 120 BPM => 1 beat = 0.5 s; 4 bars = 16 beats = 8.0 s core
        p_id = str(app.run_command('phrase.create name="Pickup Fill" bars=4', toast=False).data["node"]["id"])
        assert app.run_command(f"phrase.set_tails {p_id} lead=2 tail=2", toast=False).ok
        # Pickup note at beat -1.0 (0.5 s before Bar 1), downbeat at beat 0.0, overhang at beat 16.0
        assert app.run_command(f"note.add {p_id} pitch=64 beat=-1.0 dur=0.5 vel=112", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=60 beat=0.0 dur=0.75 vel=118", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=72 beat=16.0 dur=0.75 vel=112", toast=False).ok

        v_id = str(
            app.run_command('voice.create name="Guide Bell" role=instrument engine=guide_synth', toast=False).data["node"]["id"]
        )
        tk_res = app.run_command(f"render.run {p_id} {v_id} seed=11", toast=False)
        assert tk_res.ok, tk_res.error
        tk_id = str(tk_res.data["node"]["id"])
        tk_node = app.controller.graph.get(tk_id)

        lead_sec = float(tk_node.payload.get("lead_in_sec", 0.0))
        core_sec = float(tk_node.payload.get("core_duration_sec", 0.0))
        tail_sec = float(tk_node.payload.get("tail_sec", 0.0))
        assert lead_sec >= 1.0 - 1e-4
        assert abs(core_sec - 8.0) < 1e-3
        assert tail_sec >= 1.0 - 1e-4

        # Place on Track at Bar 5 (`start_beat=16` => 8.0 s) and bounce offline mix
        tr_id = str(app.run_command("track.create name=Song bars=12", toast=False).data["node"]["id"])
        ln_id = app.controller.graph.get(tr_id).payload["lanes"][0]["lane_id"]
        assert app.run_command(f"track.add_clip {tr_id} {tk_id} lane={ln_id} beat=16", toast=False).ok
        b_res = app.run_command(f"track.render {tr_id} seed=11", toast=False)
        assert b_res.ok, b_res.error
        mix_node = app.controller.graph.get(str(b_res.data["node"]["id"]))
        wav_path = app.controller.blob_store.path_for(str(mix_node.payload["audio_sha256"]))
        pcm, sr = read_audio_file(wav_path)

        def _window_peak(t0: float, t1: float) -> float:
            s0 = max(0, int(round(t0 * sr)))
            s1 = min(len(pcm), int(round(t1 * sr)))
            assert s1 > s0
            return float(np.max(np.abs(pcm[s0:s1])))

        # Silence well before the pickup (0.5 s .. 6.5 s)
        assert _window_peak(0.5, 6.5) < 1e-4
        # Pickup note at beat 15.0 (7.5 s) sounds BEFORE Bar 5 (`8.0 s`)!
        assert _window_peak(7.52, 7.80) > 0.02
        # Bar 5 Beat 1 anchor at beat 16.0 (`8.0 s`) lands right on the downbeat!
        assert _window_peak(8.02, 8.35) > 0.02
        # Back-tail overhang note at beat 32.0 (`16.0 s`, after Bar 8!) sounds cleanly!
        assert _window_peak(16.02, 16.35) > 0.02
    finally:
        app.close()


def test_wrk060_command_trim_undo_and_negative_errors(tmp_path: Path) -> None:
    app = GessoStudioApp(tmp_path / "proj_tails_cmd", enable_audio=False)
    try:
        p_id = str(app.run_command('phrase.create name="Fill Undo" bars=4', toast=False).data["node"]["id"])
        assert app.run_command(f"phrase.set_tails {p_id} lead=2 tail=2", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=38 beat=-1.5 dur=0.5 vel=100", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=36 beat=0.0 dur=1.0 vel=110", toast=False).ok

        # note.move_many clamps cleanly to -lead_in_beats (-2.0), never dropping to 0.0
        assert app.run_command(f"note.move_many {p_id} indices=0 dbeat=-1.0 dpitch=0", toast=False).ok
        assert float(app.controller.graph.get(p_id).payload["notes"][0]["start_beat"]) == pytest.approx(-2.0)

        # NEG-02: Shrinking lead with trim=false refuses to drop pickup notes
        r_fail = app.run_command(f"phrase.set_tails {p_id} lead=0 trim=false", toast=False)
        assert not r_fail.ok
        assert "trim=true" in (r_fail.error or "")
        assert float(app.controller.graph.get(p_id).payload["lead_in_beats"]) == pytest.approx(2.0)
        assert len(app.controller.graph.get(p_id).payload["notes"]) == 2

        # POS-04: Shrinking lead with trim=true drops pickup note and Undo restores both atomically
        r_trim = app.run_command(f"phrase.set_tails {p_id} lead=0 trim=true", toast=False)
        assert r_trim.ok
        assert r_trim.data["trimmed_notes"] == 1
        assert "lead_in_beats" not in app.controller.graph.get(p_id).payload
        assert len(app.controller.graph.get(p_id).payload["notes"]) == 1

        assert app.run_command("history.undo", toast=False).ok
        restored = app.controller.graph.get(p_id).payload
        assert float(restored["lead_in_beats"]) == pytest.approx(2.0)
        assert len(restored["notes"]) == 2
        assert float(restored["notes"][0]["start_beat"]) == pytest.approx(-2.0)
    finally:
        app.close()


def test_wrk060_piano_roll_and_track_ui_visuals(tmp_path: Path) -> None:
    app = GessoStudioApp(tmp_path / "proj_tails_ui", enable_audio=False)
    try:
        p_id = str(app.run_command('phrase.create name="Drum Fill Intro" bars=4', toast=False).data["node"]["id"])
        # Core notes in bars 1..4
        for b, pt in [(0.0, 60), (2.0, 62), (4.0, 64), (8.0, 67), (12.0, 65), (14.0, 64), (15.0, 62)]:
            assert app.run_command(f"note.add {p_id} pitch={pt} beat={b} dur=0.75 vel=100", toast=False).ok
        assert app.run_command(f"view.focus {p_id} open_editor=true", toast=False).ok

        # Click `btn_pr_lead_tail` twice (0 -> 1 -> 2) and `btn_pr_back_tail` twice (0 -> 1 -> 2)
        with app.gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            for wid in ("btn_pr_lead_tail", "btn_pr_lead_tail", "btn_pr_back_tail", "btn_pr_back_tail"):
                ui.apply(app.notebook.build_update_messages())
                ui.apply(app.notebook.handle_event({"type": "widget_event", "id": wid, "kind": "button"}))

            phr = app.controller.graph.get(p_id)
            assert float(phr.payload["lead_in_beats"]) == pytest.approx(2.0)
            assert float(phr.payload["tail_out_beats"]) == pytest.approx(2.0)

            # Snapping into negative pickup region works cleanly
            assert app._snap(-1.48, phr) == pytest.approx(-1.5)
            assert app.run_command(f"note.add {p_id} pitch=67 beat=-2.0 dur=0.5 vel=95", toast=False).ok
            assert app.run_command(f"note.add {p_id} pitch=69 beat=-1.5 dur=0.5 vel=102", toast=False).ok
            assert app.run_command(f"note.add {p_id} pitch=71 beat=-1.0 dur=0.5 vel=108", toast=False).ok
            assert app.run_command(f"note.add {p_id} pitch=72 beat=-0.5 dur=0.5 vel=114", toast=False).ok
            # Overhang crash/turnaround note in Back Tail
            assert app.run_command(f"note.add {p_id} pitch=72 beat=16.0 dur=1.5 vel=116", toast=False).ok

            # Frame the full phrase [-2 .. +18] cleanly in Piano Roll
            app.pr_px_per_beat = 26.0
            app._set_pr_left_beat(-2.0)
            assert app.pr_left_beat == pytest.approx(-2.0)

            msgs_pr = app.notebook.build_update_messages()
            texts_pr = _screen_texts(msgs_pr)
            wids_pr = _widget_ids(msgs_pr)
            assert {"btn_pr_lead_tail", "btn_pr_back_tail"}.issubset(wids_pr)
            assert "-2" in texts_pr and "-1" in texts_pr
            assert ("+T" in texts_pr or "+Tail" in texts_pr) and "+1" in texts_pr

            if os.environ.get("SUPER_STUDIO_DUMP_PNG") == "1":
                ui.apply(msgs_pr)
                Path("/tmp/wrk060_pr_tails.png").write_bytes(ui.render_png())

            # Now render realization, place on Track at Bar 5, and verify teal/amber Lead/Tail wings!
            v_id = str(
                app.run_command('voice.create name="Fill Synth" role=instrument engine=guide_synth', toast=False).data["node"]["id"]
            )
            tk_id = str(app.run_command(f"render.run {p_id} {v_id} seed=7", toast=False).data["node"]["id"])
            tr_id = str(app.run_command("track.create name=Arrangement bars=12", toast=False).data["node"]["id"])
            ln_id = app.controller.graph.get(tr_id).payload["lanes"][0]["lane_id"]
            assert app.run_command(f"track.add_clip {tr_id} {tk_id} lane={ln_id} beat=16", toast=False).ok
            assert app.run_command(f"view.focus {tr_id} open_editor=true", toast=False).ok
            app.tr_px_per_beat = 24.0
            msgs_tr = app.notebook.build_update_messages()
            texts_tr = _screen_texts(msgs_tr)
            assert any(t.startswith("-1.") and t.endswith("s") for t in texts_tr)
            assert any(t.startswith("+1.") and t.endswith("s") for t in texts_tr)

            if os.environ.get("SUPER_STUDIO_DUMP_PNG") == "1":
                ui.apply(msgs_tr)
                Path("/tmp/wrk060_track_tails.png").write_bytes(ui.render_png())
    finally:
        app.close()


def test_bug074_front_and_back_tail_rhythm_grid_spans_and_snapping(tmp_path: Path) -> None:
    """BUG-074: Front Tail (`[-lead, 0)`) and Back Tail (`[core, core+tail)`) support custom rhythm grid spans & snapping."""
    from core.rhythm_grid import (
        cell_at_beat,
        clear_grid_span,
        list_ruler_badges,
        resolve_grid_lines,
        set_grid_span,
        snap_beat_to_grid,
    )

    # 1. Pure core/rhythm_grid.py checks on negative Front Tail & Back Tail spans
    g0 = set_grid_span(None, -2.0, -1.0, 3)
    g1 = set_grid_span(g0, -1.0, 0.0, 2, ratios=[2, 1])
    g2 = set_grid_span(g1, 16.0, 17.0, 5)
    badges = list_ruler_badges(g2, total_beats=18.0, min_beat=-2.0)
    assert [(b.start, b.end, b.label) for b in badges] == [(-2.0, -1.0, "3"), (-1.0, 0.0, "Sw67"), (16.0, 17.0, "5")]

    lines = resolve_grid_lines(g2, total_beats=18.0, beats_per_bar=4.0, min_beat=-2.0)
    line_beats = [ln.beat for ln in lines]
    assert any(abs(b - (-1.6667)) < 1e-3 for b in line_beats)  # Front tail triplet
    assert any(abs(b - (-0.3333)) < 1e-3 for b in line_beats)  # Front tail swing
    assert any(abs(b - 16.2) < 1e-3 for b in line_beats)       # Back tail quintuplet

    assert abs(snap_beat_to_grid(g2, -1.65, total_beats=18.0, min_beat=-2.0) - (-1.6667)) < 1e-3
    assert abs(snap_beat_to_grid(g2, 16.41, total_beats=18.0, min_beat=-2.0) - 16.4) < 1e-3
    assert abs(cell_at_beat(g2, -1.8, total_beats=18.0, min_beat=-2.0).dur - (1.0 / 3.0)) < 1e-3
    assert abs(cell_at_beat(g2, 16.1, total_beats=18.0, min_beat=-2.0).dur - 0.2) < 1e-3

    g_clr = clear_grid_span(g2, -2.0, -1.0)
    assert all(sp["start"] >= -1.0 - 1e-4 for sp in g_clr["spans"])

    # 2. Gesso UI Grid Ruler click & Piano Roll snapping on Front & Back Tails + visual PNG
    import sys

    gesso_py = Path.home() / "gesso" / "python"
    if not gesso_py.is_dir():
        pytest.skip("gesso python bindings not installed")
    if str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))
    import gesso
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "bug074_ui", enable_audio=False, start_audio_device=False)
    try:
        assert studio.run_command("phrase.set_bars phrase_piano 2").ok
        assert studio.run_command("phrase.set_tails phrase_piano lead=2 tail=2").ok
        assert studio.run_command("phrase.set_grid phrase_piano span=-2:-1 div=3").ok
        assert studio.run_command("phrase.set_grid phrase_piano span=8:9 div=5").ok
        studio.run_command("view.focus phrase_piano open_editor=true")

        phr = studio.controller.graph.get("phrase_piano")
        # Front tail snaps to triplet (-1.6667), Back tail snaps to quintuplet (8.4) — never clamped to 0 or 8!
        assert abs(studio._snap(-1.65, phr) - (-1.6667)) < 1e-3
        assert abs(studio._snap(8.41, phr) - 8.4) < 1e-3
        assert abs(studio._cell_dur(-1.8, phr) - (1.0 / 3.0)) < 1e-3
        assert abs(studio._cell_dur(8.1, phr) - 0.2) < 1e-3

        with gesso.HeadlessSession(studio.notebook, 1280, 760, software=True) as ui:
            studio.pr_left_beat = -2.0
            ui.apply(studio.notebook.build_update_messages())
            # Right-click Front Tail beat -1..-0 on pr_grid_ruler -> creates triplet span [-1, 0)
            lx_neg1 = (-0.5 - studio.pr_left_beat) * studio.pr_px_per_beat
            studio.notebook.handle_event(
                {"type": "pointer_down", "region_id": "pr_grid_ruler", "button": "right", "local": [lx_neg1, 9.0], "screen": [300.0, 120.0]}
            )
            spans_now = studio.controller.graph.get("phrase_piano").metadata["rhythm_grid"]["spans"]
            assert any(abs(sp["start"] - (-1.0)) < 1e-3 and sp["div"] == 3 for sp in spans_now)

            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/bug074_tails_custom_grid.png").write_bytes(ui.render_png())
    finally:
        studio.close()


def test_bug144_phrase_snap_16th_draws_16th_note(tmp_path: Path) -> None:
    """BUG-144: Selecting 1/16 (`0.25`) Snap in Phrase Editor draws 1/16 notes directly (not clamped to 1/8 `0.5`)."""
    import sys

    gesso_py = Path.home() / "gesso" / "python"
    if not gesso_py.is_dir():
        pytest.skip("gesso python bindings not installed")
    if str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))
    import gesso
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "bug144_snap16", enable_audio=False, start_audio_device=False)
    try:
        # Clear notes on phrase_piano and open it in Piano Roll
        p0 = dict(studio.controller.graph.get("phrase_piano").payload)
        p0["notes"] = []
        studio.controller.graph.update_node("phrase_piano", p0)
        studio.run_command("view.focus phrase_piano open_editor=true")

        with gesso.HeadlessSession(studio.notebook, 1280, 760, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())

            # Select 1/16 ("0.25") via the Phrase Editor Snap dropdown
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "snap_sel", "value": "0.25"})
            ui.apply(studio.notebook.build_update_messages())

            phr = studio.controller.graph.get("phrase_piano")
            assert abs(studio.snap_beats - 0.25) < 1e-6
            assert abs(studio._cell_dur(0.0, phr) - 0.25) < 1e-6
            s0, s1 = studio._phrase_paint_cell_bounds(phr, 0.25)
            assert abs((s1 - s0) - 0.25) < 1e-6

            # Click empty Piano Roll grid at beat ~0.25 -> must draw a 0.25-beat (1/16) note directly!
            from ui.gesso.shared import KEY_RAIL_W
            lx_q = KEY_RAIL_W + (0.25 - studio.pr_left_beat) * studio.pr_px_per_beat
            studio.notebook.handle_event(
                {"type": "pointer_down", "region_id": "piano_roll", "button": "left", "local": [lx_q, 60.0], "screen": [300.0, 260.0]}
            )
            studio.notebook.handle_event(
                {"type": "pointer_up", "region_id": "piano_roll", "button": "left", "local": [lx_q, 60.0], "screen": [300.0, 260.0]}
            )
            notes = studio.controller.graph.get("phrase_piano").payload["notes"]
            assert len(notes) == 1
            assert abs(float(notes[0]["start_beat"]) - 0.25) < 1e-4
            assert abs(float(notes[0]["dur_beats"]) - 0.25) < 1e-4

            # Switch to 1/8 ("0.5") -> draws a 0.5-beat note; 1/4 ("1.0") -> draws a 1.0-beat note
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "snap_sel", "value": "0.5"})
            assert abs(studio._cell_dur(1.0, phr) - 0.5) < 1e-6
            lx_8 = KEY_RAIL_W + (1.0 - studio.pr_left_beat) * studio.pr_px_per_beat
            studio.notebook.handle_event(
                {"type": "pointer_down", "region_id": "piano_roll", "button": "left", "local": [lx_8, 60.0], "screen": [340.0, 260.0]}
            )
            studio.notebook.handle_event(
                {"type": "pointer_up", "region_id": "piano_roll", "button": "left", "local": [lx_8, 60.0], "screen": [340.0, 260.0]}
            )
            notes2 = studio.controller.graph.get("phrase_piano").payload["notes"]
            assert len(notes2) == 2
            assert abs(float(notes2[1]["dur_beats"]) - 0.5) < 1e-4

            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "snap_sel", "value": "1.0"})
            assert abs(studio._cell_dur(2.0, phr) - 1.0) < 1e-6
    finally:
        studio.close()
