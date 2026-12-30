"""Tests for `WRK-119` (`SPEC-104`): Track Ripple Time Insert & Reverse Pull with Selectable Step."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from core.arrange import shift_track_payload_beats
from ui.gesso_app import GessoStudioApp


def _render_widgets(studio: GessoStudioApp, ui: Any) -> dict[str, dict[str, Any]]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}


def _assert_no_overlap(wmap: dict[str, dict[str, Any]], ids: list[str]) -> None:
    rects = [(wid, wmap[wid]["rect"]) for wid in ids if wid in wmap]
    for i, (id_a, a) in enumerate(rects):
        for id_b, b in rects[i + 1 :]:
            ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
            oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
            assert not (ox > 0.5 and oy > 0.5), f"Widget overlap `{id_a}` {a} vs `{id_b}` {b}"


def test_core_shift_track_payload_beats_pos_and_neg() -> None:
    """POS-01, POS-02 & NEG-01: pure-stdlib beat/bar ripple insert, Mode A & Mode B reverse pull, and fail-closed guards."""
    base_tp = {
        "name": "Song",
        "length_bars": "16",
        "time_sig": "4/4",
        "lanes": [{"lane_id": "lane_1", "name": "L1", "default_channel": "main"}],
        "clips": [
            {"clip_id": "c1", "lane_id": "lane_1", "realization_id": "r1", "start_beat": "0"},
            {"clip_id": "c2", "lane_id": "lane_1", "realization_id": "r2", "start_beat": "16"},
        ],
        "automations": [
            {"auto_id": "a1", "curve_node_id": "cv1", "lane_id": "lane_1", "channel": "main", "param": "pan", "start_beat": "16", "duration_beats": "4"},
        ],
        "markers": [{"beat": "16", "label": "Drop"}],
        "meter_changes": [{"bar": 5, "time_sig": "5/8"}],
    }

    # POS-01: Insert 2-beat comedic pause at beat 16 -> c2/a1/marker shift 16 -> 18, c1 untouched!
    p2 = shift_track_payload_beats(base_tp, at_beat=16.0, delta_beats=2.0)
    assert float(Decimal(p2["clips"][0]["start_beat"])) == 0.0
    assert float(Decimal(p2["clips"][1]["start_beat"])) == 18.0
    assert float(Decimal(p2["automations"][0]["start_beat"])) == 18.0
    assert float(Decimal(p2["markers"][0]["beat"])) == 18.0

    # Reverse pull Mode A (cursor at start of empty gap beat 16) pulls 18 -> 16!
    back_a = shift_track_payload_beats(p2, at_beat=16.0, delta_beats=-2.0)
    assert float(Decimal(back_a["clips"][1]["start_beat"])) == 16.0
    assert float(Decimal(back_a["automations"][0]["start_beat"])) == 16.0
    assert float(Decimal(back_a["markers"][0]["beat"])) == 16.0

    # Reverse pull Mode B (cursor directly on shifted clip at beat 18) ALSO pulls 18 -> 16!
    back_b = shift_track_payload_beats(p2, at_beat=18.0, delta_beats=-2.0)
    assert float(Decimal(back_b["clips"][1]["start_beat"])) == 16.0

    # POS-02: Multi-bar shift (+2 bars = +8 beats at beat 16) shifts meter_changes too (bar 5 -> 7) and reverses cleanly!
    p_bars = shift_track_payload_beats(base_tp, at_beat=16.0, delta_beats=8.0)
    assert float(Decimal(p_bars["clips"][1]["start_beat"])) == 24.0
    assert p_bars["meter_changes"][0]["bar"] == 7
    assert int(Decimal(p_bars["length_bars"])) == 18
    p_back = shift_track_payload_beats(p_bars, at_beat=16.0, delta_beats=-8.0)
    assert float(Decimal(p_back["clips"][1]["start_beat"])) == 16.0
    assert p_back["meter_changes"][0]["bar"] == 5
    assert int(Decimal(p_back["length_bars"])) == 16

    # NEG-01: Pulling across beat 0 or colliding with an existing clip fails closed!
    with pytest.raises(ValueError):
        shift_track_payload_beats(base_tp, at_beat=0.0, delta_beats=-4.0)
    with pytest.raises(ValueError):
        # Pulling -20 beats at beat 16 would push c2 negative
        shift_track_payload_beats(base_tp, at_beat=16.0, delta_beats=-20.0)
    with pytest.raises(ValueError):
        # Placing a clip right inside the gap blocks reverse pull
        blocked = {
            **p2,
            "clips": list(p2["clips"]) + [{"clip_id": "c_mid", "lane_id": "lane_1", "realization_id": "r3", "start_beat": "17"}],
        }
        shift_track_payload_beats(blocked, at_beat=18.0, delta_beats=-2.0)


def test_wrk119_gesso_track_ripple_trio_ui_and_screenshots(tmp_path: Path) -> None:
    """Headless Gesso UI test at 1280x720 & 1024x720: `[Step ▼] [← −] [+ →]` push/pull + Undo + zero overlap."""
    with GessoStudioApp(tmp_path / "proj_wrk119", clean_starter=False, enable_audio=False) as studio:
        tr = studio._active_track()
        assert tr is not None
        assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok

        # Ensure track has a clip at beat 0 and beat 16
        r_p = studio.run_command('phrase.create "BeatTest" bars=2')
        pid = str(r_p.data["node"]["id"])
        assert studio.run_command(f"note.add {pid} start=0 dur=1 pitch=60").ok
        tr_now = studio.controller.graph.get(tr.id)
        lid = str(tr_now.payload["lanes"][0]["lane_id"])
        tp = tr_now.payload_copy()
        tp["clips"] = [
            {"clip_id": "c_a", "lane_id": lid, "source_node_id": pid, "channel": "main", "start_beat": Decimal("0")},
            {"clip_id": "c_b", "lane_id": lid, "source_node_id": pid, "channel": "main", "start_beat": Decimal("16")},
        ]
        studio.controller.update_node(tr.id, {"payload": tp})
        assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok
        studio._set_track_cursor_beat(16.0)

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap = _render_widgets(studio, ui)
            for wid in ("tr_shift_step_sel", "btn_tr_pull_cur", "btn_tr_ins_cur"):
                assert wid in wmap, f"Missing ripple control `{wid}`"
            _assert_no_overlap(
                wmap,
                ["btn_tr_loop_toggle", "tr_view_tabs", "tr_shift_step_sel", "btn_tr_pull_cur", "btn_tr_ins_cur", "tr_auto_preset_sel", "btn_tr_add_auto"],
            )

            # Switch step dropdown to `2 bt`, push right at cursor beat 16 -> clip `c_b` moves 16 -> 18!
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "tr_shift_step_sel", "value": "2bt"})
            assert studio._tr_shift_step == "2bt"
            studio.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_ins_cur"})
            clips_after_push = studio.controller.graph.get(tr.id).payload["clips"]
            cb_push = next(c for c in clips_after_push if c["clip_id"] == "c_b")
            assert float(Decimal(str(cb_push["start_beat"]))) == 18.0
            _render_widgets(studio, ui)
            Path("/tmp/wrk119_track_ripple_1280.png").write_bytes(ui.render_png())

            # Click reverse pull `btn_tr_pull_cur` -> pulls `c_b` right back from 18 -> 16!
            studio.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_tr_pull_cur"})
            clips_after_pull = studio.controller.graph.get(tr.id).payload["clips"]
            cb_pull = next(c for c in clips_after_pull if c["clip_id"] == "c_b")
            assert float(Decimal(str(cb_pull["start_beat"]))) == 16.0

            # Undo restores 18.0 in 1 step!
            assert studio.run_command("undo").ok
            cb_undo = next(c for c in studio.controller.graph.get(tr.id).payload["clips"] if c["clip_id"] == "c_b")
            assert float(Decimal(str(cb_undo["start_beat"]))) == 18.0

        # Narrow 1024x720 check: zero overlap across Track toolbar!
        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_n:
            wmap_n = _render_widgets(studio, ui_n)
            _assert_no_overlap(
                wmap_n,
                ["btn_tr_loop_toggle", "tr_view_tabs", "tr_shift_step_sel", "btn_tr_pull_cur", "btn_tr_ins_cur", "tr_auto_preset_sel", "btn_tr_add_auto"],
            )
            Path("/tmp/wrk119_track_ripple_1024.png").write_bytes(ui_n.render_png())
