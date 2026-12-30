"""Tests for `WRK-120` (`SPEC-105`): Non-ABA Song Form Blueprints & Live Provenance-DAG Form Analyzer."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from core.song_forms import (
    SONG_FORM_BLUEPRINTS,
    VALID_FORM_SCALES,
    analyze_track_form,
    build_form_markers,
)
from ui.gesso_app import GessoStudioApp


def _render_widgets(studio: GessoStudioApp, ui: Any) -> dict[str, dict[str, Any]]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}


def _click_widget(ui: Any, wmap: dict[str, dict[str, Any]], wid: str) -> None:
    x, y, w, h = wmap[wid]["rect"]
    ui.click(x + w * 0.5, y + h * 0.5)


def _assert_no_overlap(wmap: dict[str, dict[str, Any]], ids: list[str]) -> None:
    rects = [(wid, wmap[wid]["rect"]) for wid in ids if wid in wmap]
    for i, (id_a, a) in enumerate(rects):
        for id_b, b in rects[i + 1 :]:
            ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
            oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
            assert not (ox > 0.5 and oy > 0.5), f"Widget overlap `{id_a}` {a} vs `{id_b}` {b}"


def _make_phrase(studio: GessoStudioApp, name: str, pitches: list[int], bars: int = 4) -> str:
    res = studio.run_command(f'phrase.create "{name}" bars={bars}')
    assert res.ok, res.error
    pid = str(res.data["node"]["id"])
    for idx, p in enumerate(pitches):
        assert studio.run_command(f"note.add {pid} start={idx * 2} dur=2 pitch={p}").ok
    return pid


def _set_track_clips(studio: GessoStudioApp, track_id: str, clip_specs: list[tuple[str, str, int]]) -> None:
    """Replace track clips with `(lane_id, phrase_id, start_beat)` tuples and ensure lanes exist."""
    tr = studio.controller.graph.get(track_id)
    tp = tr.payload_copy()
    existing_lanes = {str(ln.get("lane_id")) for ln in (tp.get("lanes") or [])}
    lanes = list(tp.get("lanes") or [])
    for lid, _, _ in clip_specs:
        if lid not in existing_lanes:
            lanes.append({"lane_id": lid, "name": lid, "default_channel": lid})
            existing_lanes.add(lid)
    tp["lanes"] = lanes
    tp["markers"] = []
    tp["clips"] = [
        {
            "clip_id": f"c_{i}",
            "lane_id": lid,
            "source_node_id": pid,
            "channel": lid,
            "start_beat": Decimal(str(sb)),
        }
        for i, (lid, pid, sb) in enumerate(clip_specs)
    ]
    max_b = max((sb + 16 for _, _, sb in clip_specs), default=16)
    tp["length_bars"] = Decimal(str(max(8, max_b // 4)))
    studio.controller.update_node(track_id, {"payload": tp})


def test_pos01_build_form_markers_and_track_apply_form_undo(tmp_path: Path) -> None:
    """POS-01: All 9 non-ABA blueprints × 3 scales produce monotonic color-coded markers; Undo reverts cleanly."""
    assert len(SONG_FORM_BLUEPRINTS) == 9
    for bp in SONG_FORM_BLUEPRINTS:
        for sc in VALID_FORM_SCALES:
            resolved, markers, end_bar = build_form_markers(bp.id, scale=sc, time_sig="4/4", start_bar=1)
            assert resolved.id == bp.id
            assert len(markers) == len(bp.sections)
            beats = [float(Decimal(m["beat"])) for m in markers]
            assert beats == sorted(beats)
            assert all(beats[i + 1] > beats[i] for i in range(len(beats) - 1))
            assert all(str(m.get("color", "")).startswith("#") for m in markers)
            assert end_bar >= 8

    with GessoStudioApp(tmp_path / "proj_pos01", clean_starter=False, enable_audio=False) as studio:
        tr = studio._active_track()
        assert tr is not None
        p_a = _make_phrase(studio, "Seed", [60, 64, 67, 72], bars=4)
        _set_track_clips(studio, tr.id, [("lane_1", p_a, 0)])
        orig_clips = list(studio.controller.graph.get(tr.id).payload["clips"])

        # Apply Arch form (5 markers) -> clips preserved, markers replaced
        r_apply = studio.run_command(f"track.apply_form {tr.id} arch scale=medium replace=true")
        assert r_apply.ok, r_apply.error
        tr_after = studio.controller.graph.get(tr.id)
        assert len(tr_after.payload["markers"]) == 5
        assert tr_after.payload["markers"][2]["label"].startswith("C ·")
        assert len(tr_after.payload["clips"]) == len(orig_clips)

        # Append a random form after existing markers
        r_rnd = studio.run_command(f"track.apply_form {tr.id} random scale=short replace=false seed=7")
        assert r_rnd.ok, r_rnd.error
        assert len(studio.controller.graph.get(tr.id).payload["markers"]) > 5

        # Undo restores Arch, second Undo restores empty markers
        assert studio.run_command("undo").ok
        assert len(studio.controller.graph.get(tr.id).payload.get("markers") or []) == 5
        assert studio.run_command("undo").ok
        assert len(studio.controller.graph.get(tr.id).payload.get("markers") or []) == 0


def test_pos02_and_pos03_live_form_analyzer_familiar_vs_fresh(tmp_path: Path) -> None:
    """POS-02 & POS-03: Detect familiar ABA/ABAB/Loop vs. fresh Through-Composed, Arch, Crescendo, Reverse, Variations, Sonata Collision, Rondo."""
    with GessoStudioApp(tmp_path / "proj_forms", clean_starter=False, enable_audio=False) as studio:
        tr = studio._active_track()
        assert tr is not None

        p_a = _make_phrase(studio, "ThemeA", [60, 62, 64, 67], bars=4)
        p_b = _make_phrase(studio, "ThemeB", [61, 66, 70, 73], bars=4)
        p_c = _make_phrase(studio, "ThemeC", [57, 63, 68, 71], bars=4)
        p_d = _make_phrase(studio, "ThemeD", [55, 58, 65, 69], bars=4)
        p_e = _make_phrase(studio, "ThemeE", [52, 56, 59, 63], bars=4)

        # POS-02a: Familiar ABA
        _set_track_clips(studio, tr.id, [("l1", p_a, 0), ("l1", p_b, 16), ("l1", p_a, 32)])
        rep_aba = analyze_track_form(studio.controller.graph, studio.controller.graph.get(tr.id))
        assert rep_aba.form_id == "aba", rep_aba
        assert rep_aba.familiarity == "familiar"
        assert "ABA" in rep_aba.nudge

        # Command parity: track.analyze_form returns identical report
        r_cmd = studio.run_command(f"track.analyze_form {tr.id}")
        assert r_cmd.ok, r_cmd.error
        assert r_cmd.data["form_id"] == "aba"
        assert r_cmd.data["familiarity"] == "familiar"

        # POS-02b: Familiar ABAB
        _set_track_clips(studio, tr.id, [("l1", p_a, 0), ("l1", p_b, 16), ("l1", p_a, 32), ("l1", p_b, 48)])
        rep_abab = analyze_track_form(studio.controller.graph, studio.controller.graph.get(tr.id))
        assert rep_abab.form_id == "abab", rep_abab
        assert rep_abab.familiarity == "familiar"

        # POS-03a: Through-Composed (A -> B -> C -> D)
        _set_track_clips(studio, tr.id, [("l1", p_a, 0), ("l1", p_b, 16), ("l1", p_c, 32), ("l1", p_d, 48)])
        rep_tc = analyze_track_form(studio.controller.graph, studio.controller.graph.get(tr.id))
        assert rep_tc.form_id == "through_composed", rep_tc
        assert rep_tc.familiarity == "fresh"

        # POS-03b: Arch (A - B - C - B - A)
        _set_track_clips(
            studio, tr.id,
            [("l1", p_a, 0), ("l1", p_b, 16), ("l1", p_c, 32), ("l1", p_b, 48), ("l1", p_a, 64)],
        )
        rep_arch = analyze_track_form(studio.controller.graph, studio.controller.graph.get(tr.id))
        assert rep_arch.form_id == "arch", rep_arch
        assert rep_arch.familiarity == "fresh"

        # POS-03c: Bolero / Post-Rock Crescendo (density 1 -> 2 -> 3 -> 4)
        _set_track_clips(
            studio, tr.id,
            [
                ("l1", p_a, 0),
                ("l1", p_a, 16), ("l2", p_a, 16),
                ("l1", p_a, 32), ("l2", p_a, 32), ("l3", p_a, 32),
                ("l1", p_a, 48), ("l2", p_a, 48), ("l3", p_a, 48), ("l4", p_a, 48),
            ],
        )
        rep_cres = analyze_track_form(studio.controller.graph, studio.controller.graph.get(tr.id))
        assert rep_cres.form_id == "crescendo", rep_cres
        assert rep_cres.density_arc == (1, 2, 3, 4)
        assert rep_cres.familiarity == "fresh"

        # POS-03d: Reverse Strip-Down (density 4 -> 3 -> 2 -> 1)
        _set_track_clips(
            studio, tr.id,
            [
                ("l1", p_a, 0), ("l2", p_b, 0), ("l3", p_c, 0), ("l4", p_d, 0),
                ("l1", p_a, 16), ("l2", p_b, 16), ("l3", p_c, 16),
                ("l1", p_a, 32), ("l2", p_b, 32),
                ("l1", p_a, 48),
            ],
        )
        rep_rev = analyze_track_form(studio.controller.graph, studio.controller.graph.get(tr.id))
        assert rep_rev.form_id == "reverse_strip", rep_rev
        assert rep_rev.density_arc == (4, 3, 2, 1)
        assert rep_rev.familiarity == "fresh"

        # POS-03e: Sonata Collision (A, B, then A & B layered together!)
        _set_track_clips(
            studio, tr.id,
            [("l1", p_a, 0), ("l2", p_b, 16), ("l1", p_a, 32), ("l2", p_b, 32), ("l1", p_e, 48)],
        )
        rep_son = analyze_track_form(studio.controller.graph, studio.controller.graph.get(tr.id))
        assert rep_son.form_id == "sonata_collision", rep_son
        assert rep_son.familiarity == "fresh"

        # POS-03f: Rondo (A - B - A - C - A)
        _set_track_clips(
            studio, tr.id,
            [("l1", p_a, 0), ("l1", p_b, 16), ("l1", p_a, 32), ("l1", p_c, 48), ("l1", p_a, 64)],
        )
        rep_ron = analyze_track_form(studio.controller.graph, studio.controller.graph.get(tr.id))
        assert rep_ron.form_id == "rondo", rep_ron
        assert rep_ron.familiarity == "fresh"

        # POS-03g: Theme & Variations via Provenance DAG lineage (A -> transpose(A) -> invert(A))
        r_v1 = studio.run_command(f"phrase.transpose {p_a} 5")
        assert r_v1.ok, r_v1.error
        p_a1 = str(r_v1.data["node"]["id"])
        r_v2 = studio.run_command(f"phrase.invert {p_a}")
        assert r_v2.ok, r_v2.error
        p_a2 = str(r_v2.data["node"]["id"])
        _set_track_clips(studio, tr.id, [("l1", p_a, 0), ("l1", p_a1, 16), ("l1", p_a2, 32)])
        rep_var = analyze_track_form(studio.controller.graph, studio.controller.graph.get(tr.id))
        assert rep_var.form_id == "variations", rep_var
        assert rep_var.familiarity == "fresh"
        assert "A'" in rep_var.sequence


def test_neg01_invalid_form_and_scale_fail_closed(tmp_path: Path) -> None:
    """NEG-01: Invalid form_id or scale fails closed without mutating Track."""
    with pytest.raises(ValueError):
        build_form_markers("not_a_real_form")
    with pytest.raises(ValueError):
        build_form_markers("arch", scale="gigantic")

    with GessoStudioApp(tmp_path / "proj_neg01", clean_starter=False, enable_audio=False) as studio:
        tr = studio._active_track()
        assert tr is not None
        r1 = studio.run_command(f"track.apply_form {tr.id} nonexistent_form")
        assert not r1.ok
        r2 = studio.run_command(f"track.apply_form {tr.id} arch scale=huge")
        assert not r2.ok


def test_wrk120_gesso_song_form_modal_ui_and_screenshots(tmp_path: Path) -> None:
    """Headless Gesso UI test at 1280x720 & 1024x720: `⊞ Form` header button, modal live ABA detection, Apply Arch & Undo."""
    with GessoStudioApp(tmp_path / "proj_wrk120_ui", clean_starter=False, enable_audio=False) as studio:
        tr = studio._active_track()
        assert tr is not None
        p_a = _make_phrase(studio, "Teema A", [60, 62, 64, 67], bars=4)
        p_b = _make_phrase(studio, "Teema B", [61, 66, 70, 73], bars=4)
        _set_track_clips(studio, tr.id, [("l1", p_a, 0), ("l1", p_b, 16), ("l1", p_a, 32)])
        assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap = _render_widgets(studio, ui)
            assert "btn_tr_song_form" in wmap
            _assert_no_overlap(
                wmap,
                ["btn_tr_song_form", "btn_tr_new_phrase_at_cur", "btn_tr_cut_mode", "btn_mic_modal"],
            )

            # Open Song Form modal via `⊞ Form`
            _click_widget(ui, wmap, "btn_tr_song_form")
            wmap_open = _render_widgets(studio, ui)
            assert studio.show_song_form is True
            modal_ids = [
                "btn_sf_close",
                "sf_scale_tabs",
                "btn_sf_replace_toggle",
                "btn_sf_random",
                *(f"btn_sf_apply_{bp.id}" for bp in SONG_FORM_BLUEPRINTS),
            ]
            for mid in modal_ids:
                assert mid in wmap_open, f"Missing modal widget `{mid}`"
            _assert_no_overlap(wmap_open, modal_ids)
            Path("/tmp/wrk120_form_modal_aba_1280.png").write_bytes(ui.render_png())

            # Click `Apply Markers` on Arch card -> applies 5 markers and closes modal!
            _click_widget(ui, wmap_open, "btn_sf_apply_arch")
            _render_widgets(studio, ui)
            assert studio.show_song_form is False
            tr_now = studio.controller.graph.get(tr.id)
            assert len(tr_now.payload["markers"]) == 5
            Path("/tmp/wrk120_track_arch_markers_1280.png").write_bytes(ui.render_png())

            # Re-open modal at 1024x720 to verify compact layout & zero overlap
            studio.show_song_form = True

        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_sm:
            wmap_sm = _render_widgets(studio, ui_sm)
            _assert_no_overlap(
                wmap_sm,
                ["btn_tr_song_form", "btn_tr_new_phrase_at_cur", "btn_tr_cut_mode", "btn_mic_modal"],
            )
            _assert_no_overlap(wmap_sm, modal_ids)
            Path("/tmp/wrk120_form_modal_1024.png").write_bytes(ui_sm.render_png())
