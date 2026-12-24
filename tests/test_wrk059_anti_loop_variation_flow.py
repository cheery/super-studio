"""WRK-059 / SPEC-051 tests: Anti-Loop Creative Variation Flow.

Covers:
  - POS-01: `track.fork_clip` (replace & after), isolated staleness, 1-step atomic Undo
  - POS-02: `compute_clip_repeat_counts` + visual `×2`/`×3` repeat-honesty badges on Track
  - POS-03: `track.split_clip` (`✂ Split` / `S`) + exact `trim_start_sec`/`trim_end_sec` & Undo
  - POS-04: `track.continue_clip` / `phrase.continue` (`→ Cont`) + Piano Roll previous-bar ghost notes
  - POS-05: `track.quick_var_clip` (`oct_up`, `oct_down`, `thin`) + `thin_phrase_notes`
  - NEG-01..03: Out-of-bounds split, non-phrase raw take fork, immutable derived track rejection
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from core import (
    compute_clip_repeat_counts,
    split_track_clip_payload,
    thin_phrase_notes,
)
from ui.gesso_app import GessoStudioApp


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


def test_pure_core_repeat_counts_split_and_thin() -> None:
    # POS-02: repeat-honesty counts per (lane_id, source_node_id)
    clips = [
        {"clip_id": "c3", "lane_id": "l1", "source_node_id": "r1", "start_beat": "32"},
        {"clip_id": "c1", "lane_id": "l1", "source_node_id": "r1", "start_beat": "0"},
        {"clip_id": "c2", "lane_id": "l1", "source_node_id": "r1", "start_beat": "16"},
        {"clip_id": "c4", "lane_id": "l1", "source_node_id": "r2", "start_beat": "48"},
        {"clip_id": "c5", "lane_id": "l2", "source_node_id": "r1", "start_beat": "0"},
    ]
    counts = compute_clip_repeat_counts(clips)
    assert counts == {"c1": 1, "c2": 2, "c3": 3, "c4": 1, "c5": 1}

    # POS-03: split track clip payload cleanly at beat 12 (120 BPM => 6.0 s)
    tp = {
        "name": "Arr",
        "length_bars": "8",
        "lanes": [{"lane_id": "l1", "label": "Lead", "default_channel": "piano"}],
        "clips": [
            {
                "clip_id": "c1",
                "source_node_id": "r1",
                "lane_id": "l1",
                "start_beat": "0",
                "trim_start_sec": "0",
                "channel": "piano",
                "gain_db": "0",
                "label": "Riff",
            }
        ],
    }
    new_tp, left_id, right_id = split_track_clip_payload(
        tp, "c1", split_beat=12.0, bpm=120.0, source_duration_sec=8.0
    )
    assert left_id == "c1"
    assert right_id == "c1_r"
    assert len(new_tp["clips"]) == 2
    assert new_tp["clips"][0]["trim_end_sec"] == "6"
    assert new_tp["clips"][1]["start_beat"] == "12"
    assert new_tp["clips"][1]["trim_start_sec"] == "6"

    # NEG-01: split outside clip bounds fails cleanly
    with pytest.raises(ValueError):
        split_track_clip_payload(tp, "c1", split_beat=0.0, bpm=120.0, source_duration_sec=8.0)
    with pytest.raises(ValueError):
        split_track_clip_payload(tp, "c1", split_beat=99.0, bpm=120.0, source_duration_sec=8.0)

    # POS-05 helper: thin_phrase_notes prioritizes downbeats & strong beats
    dense = [
        {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 60, "vel": 0.9},
        {"start_beat": 0.5, "dur_beats": 0.5, "pitch": 62, "vel": 0.7},
        {"start_beat": 1.0, "dur_beats": 0.5, "pitch": 64, "vel": 0.8},
        {"start_beat": 1.5, "dur_beats": 0.5, "pitch": 65, "vel": 0.7},
        {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 67, "vel": 0.85},
        {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 65, "vel": 0.7},
        {"start_beat": 3.0, "dur_beats": 0.5, "pitch": 64, "vel": 0.8},
        {"start_beat": 3.5, "dur_beats": 0.5, "pitch": 62, "vel": 0.7},
    ]
    thinned = thin_phrase_notes(dense, keep_ratio=0.5)
    assert len(thinned) == 4
    assert [float(n["start_beat"]) for n in thinned] == [0.0, 1.0, 2.0, 3.0]


def test_wrk059_fork_continue_split_quick_var_and_ui_visuals(tmp_path: Path) -> None:
    app = GessoStudioApp(tmp_path / "proj_var", enable_audio=False)
    try:
        # Build a 4-bar source phrase + guide take and place it 3 times on track (×1, ×2, ×3)
        p_id = str(app.run_command('phrase.create name="Main Riff" bars=4', toast=False).data["node"]["id"])
        for b, pt in [(0, 60), (1, 64), (2, 67), (3, 64), (12, 65), (13, 67), (14, 69), (15, 72)]:
            assert app.run_command(f"note.add {p_id} pitch={pt} beat={b} dur=0.75 vel=100", toast=False).ok
        v_id = str(app.run_command('voice.create name="Lead Guide" role=instrument engine=guide_synth', toast=False).data["node"]["id"])
        tk_id = str(app.run_command(f"render.run {p_id} {v_id} seed=7", toast=False).data["node"]["id"])

        tr_id = str(app.run_command("track.create name=Song bars=16", toast=False).data["node"]["id"])
        ln_id = app.controller.graph.get(tr_id).payload["lanes"][0]["lane_id"]
        assert app.run_command(f"track.add_clip {tr_id} {tk_id} lane={ln_id} beat=0", toast=False).ok
        assert app.run_command(f"track.add_clip {tr_id} {tk_id} lane={ln_id} beat=16", toast=False).ok
        assert app.run_command(f"track.add_clip {tr_id} {tk_id} lane={ln_id} beat=32", toast=False).ok
        assert app.run_command(f"view.focus {tr_id} open_editor=true", toast=False).ok

        tr_clips = app.controller.graph.get(tr_id).payload["clips"]
        c1_id, c2_id, c3_id = [str(c["clip_id"]) for c in tr_clips]
        app._tr_selected_clip_ids = {c2_id}
        app.tr_px_per_beat = 18.0  # frame all 3 clips (beats 0..48) in viewport

        # Verify `×2`, `×3` repeat-honesty badges AND `btn_tr_fork_var` / `btn_tr_cont` / `btn_tr_split` render!
        msgs = app.notebook.build_update_messages()
        texts = _screen_texts(msgs)
        wids = _widget_ids(msgs)
        assert "×2" in texts and "×3" in texts
        assert {"btn_tr_fork_var", "btn_tr_cont", "btn_tr_split"}.issubset(wids)

        # Verify Track clip context menu exposes Fork / Continue / Split / Quick Var!
        ctx_items = [lbl for lbl, _, _ in app._build_context_menu_items(app.controller.graph.get(tk_id))]
        assert any("Fork Variation (In-Place)" in lbl for lbl in ctx_items)
        assert any("Quick Var: +1 Oct" in lbl for lbl in ctx_items)
        assert any("Split Clip Here" in lbl for lbl in ctx_items)

        if os.environ.get("SUPER_STUDIO_DUMP_PNG") == "1":
            with app.gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
                ui.apply(app.notebook.build_update_messages())
                Path("/tmp/wrk059_track_repeat_and_fork.png").write_bytes(ui.render_png())

        # POS-01: Fork `c2_id` in-place via `track.fork_clip`
        r_fork = app.run_command(f"track.fork_clip {tr_id} {c2_id} place=replace open=true", toast=False)
        assert r_fork.ok
        var_pid = str(r_fork.data["phrase_id"])
        var_rid = str(r_fork.data["realization_id"])
        assert app.focal_node_id == var_pid
        assert app.controller.graph.get(var_pid).metadata.get("prev_phrase_id") == p_id
        # Editing the forked phrase marks ONLY `var_rid` stale (original `tk_id` stays fresh!)
        assert app.run_command(f"note.add {var_pid} pitch=74 beat=4 dur=1 vel=100", toast=False).ok
        assert app.controller.graph.is_stale(var_rid) is True
        assert app.controller.graph.is_stale(tk_id) is False
        # Clip c1 still points to original `tk_id`, while c2 points to `var_rid`
        clips_now = {c["clip_id"]: c["source_node_id"] for c in app.controller.graph.get(tr_id).payload["clips"]}
        assert clips_now[c1_id] == tk_id
        assert clips_now[c2_id] == var_rid

        # POS-04: Continue from `c3_id` -> blank phrase with `prev_phrase_id` + ghost notes in Piano Roll!
        assert app.run_command(f"view.focus {tr_id} open_editor=true", toast=False).ok
        r_cont = app.run_command(f"track.continue_clip {tr_id} {c3_id} open=true", toast=False)
        assert r_cont.ok
        cont_pid = str(r_cont.data["phrase_id"])
        cont_node = app.controller.graph.get(cont_pid)
        assert cont_node.payload["notes"] == []
        assert cont_node.metadata.get("prev_phrase_id") == p_id
        assert app.focal_node_id == cont_pid
        msgs_pr = app.notebook.build_update_messages()
        assert any("← Ghost:" in t for t in _screen_texts(msgs_pr))
        assert "btn_pr_continue" in _widget_ids(msgs_pr)

        if os.environ.get("SUPER_STUDIO_DUMP_PNG") == "1":
            with app.gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
                ui.apply(app.notebook.build_update_messages())
                Path("/tmp/wrk059_piano_roll_ghost_continue.png").write_bytes(ui.render_png())

        # POS-03: Split `c1_id` at beat 12 & Undo cleanly restores 1 clip
        n_clips_before = len(app.controller.graph.get(tr_id).payload["clips"])
        r_sp = app.run_command(f"track.split_clip {tr_id} {c1_id} beat=12", toast=False)
        assert r_sp.ok
        assert len(app.controller.graph.get(tr_id).payload["clips"]) == n_clips_before + 1
        assert app.run_command("history.undo", toast=False).ok
        assert len(app.controller.graph.get(tr_id).payload["clips"]) == n_clips_before

        # POS-05: Quick Var (`oct_up` & `thin`) renders & swaps clip in-place!
        r_qv = app.run_command(f"track.quick_var_clip {tr_id} {c3_id} mode=oct_up", toast=False)
        assert r_qv.ok
        qv_pid = str(r_qv.data["phrase_id"])
        qv_pitches = [int(n["pitch"]) for n in app.controller.graph.get(qv_pid).payload["notes"]]
        orig_pitches = [int(n["pitch"]) for n in app.controller.graph.get(p_id).payload["notes"]]
        assert qv_pitches == [p + 12 for p in orig_pitches]

        r_thin = app.run_command(f"track.quick_var_clip {tr_id} {c3_id} mode=thin", toast=False)
        assert r_thin.ok
        thin_pid = str(r_thin.data["phrase_id"])
        assert len(app.controller.graph.get(thin_pid).payload["notes"]) < len(qv_pitches)

        # NEG-02: Forking a raw non-phrase realization fails cleanly
        raw_r = app.controller.graph.create_node(
            "realization",
            {"audio_sha256": "0" * 64, "sample_rate": 48000, "duration_sec": "4", "metrics": {"engine_id": "mic_record"}},
            name="Raw Mic",
        )
        assert app.run_command(f"track.add_clip {tr_id} {raw_r.id} lane={ln_id} beat=64", toast=False).ok
        raw_cid = str(app.controller.graph.get(tr_id).payload["clips"][-1]["clip_id"])
        r_neg_raw = app.run_command(f"track.fork_clip {tr_id} {raw_cid}", toast=False)
        assert not r_neg_raw.ok

        # NEG-03: Immutable derived track rejects split/fork cleanly
        der_tr = app.controller.graph.derive(
            "score.to_track",
            inputs={"phrase": p_id},
            kind="track",
            payload=app.controller.graph.get(tr_id).payload_copy(),
            output_key="track",
            name="Derived Track",
        )
        r_neg_imm = app.run_command(f"track.split_clip {der_tr.id} {c1_id} beat=8", toast=False)
        assert not r_neg_imm.ok
    finally:
        app.close()
