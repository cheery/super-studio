"""Tests for `WRK-115` (`SPEC-101`): Unified Direct `ƒ Board` Tab, `ƒ Gen` Board Creation & Streamlined Topbar."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ui.gesso_app import GessoStudioApp


def _render_widgets(studio: GessoStudioApp, ui: Any) -> dict[str, dict[str, Any]]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}


def _click_widget(studio: GessoStudioApp, ui: Any, wid: str) -> dict[str, dict[str, Any]]:
    wmap = _render_widgets(studio, ui)
    assert wid in wmap, f"Widget `{wid}` missing from rendered UI"
    r = wmap[wid]["rect"]
    ui.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
    return _render_widgets(studio, ui)


def _assert_no_overlap(wmap: dict[str, dict[str, Any]], ids: list[str]) -> None:
    rects = [(wid, wmap[wid]["rect"]) for wid in ids if wid in wmap]
    for i, (id_a, a) in enumerate(rects):
        for id_b, b in rects[i + 1 :]:
            ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
            oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
            assert not (ox > 0.5 and oy > 0.5), f"Widget overlap `{id_a}` {a} vs `{id_b}` {b}"


def test_wrk115_direct_motif_board_tab_compose_modal_and_streamlined_topbar(tmp_path: Path) -> None:
    """POS-01, POS-02 & NEG-01: `phrase.arrange` opens directly in `ƒ Board` tab, `ƒ Gen` creates Board in 1 click, Topbar removes `ƒ Lab` cleanly, and `view.lab` stays compatible."""
    with GessoStudioApp(tmp_path / "proj_wrk115", clean_starter=True, enable_audio=False) as studio:
        g = studio.controller.graph
        r_src = studio.run_command('phrase.create "Lead Motif" bars=2')
        assert r_src.ok
        src_id = str(r_src.data["node"]["id"])
        for sb, p in ((0, 62), (1, 65), (2, 69), (3, 74)):
            assert studio.run_command(f"note.add {src_id} start={sb} dur=1 pitch={p}").ok

        assert studio.run_command(f"view.focus {src_id} open_editor=true").ok
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap = _render_widgets(studio, ui)
            # POS-02a: Topbar `mode_tabs` has exactly 2 modes (Editor | Graph), no `ƒ Lab`, zero overlap!
            mt_opts = wmap["mode_tabs"].get("options") or []
            mt_keys = [o[0] if isinstance(o, (list, tuple)) else o.get("value") for o in mt_opts]
            assert mt_keys == ["editor", "canvas"], f"Expected 2 Topbar mode_tabs, got {mt_keys}"
            _assert_no_overlap(
                wmap,
                ["btn_toggle_outliner", "mode_tabs", "bpm_input", "top_key_sel", "top_mode_sel", "btn_play", "btn_rec_video"],
            )

            # Open `ƒ Gen` Compose modal -> `btn_gen_board` present alongside `btn_gen_chords` & `btn_gen_euclid`!
            wmap_c = _click_widget(studio, ui, "btn_open_compose")
            assert "btn_gen_board" in wmap_c
            _assert_no_overlap(wmap_c, ["btn_gen_chords", "btn_gen_euclid", "btn_gen_board", "btn_do_arp"])
            Path("/tmp/wrk115_compose_modal_1280.png").write_bytes(ui.render_png())

            # Click `✦ Board` -> creates `phrase.arrange` seeded with `Lead Motif`, closes modal, opens directly in `ƒ Board` tab!
            wmap_b = _click_widget(studio, ui, "btn_gen_board")
            assert studio.show_compose is False
            bd = studio._active_phrase()
            assert bd is not None and bd.is_derived and bd.origin is not None and bd.origin.command == "phrase.arrange"
            assert studio.view_mode == "editor"
            assert studio.phrase_view_mode == "board"
            assert studio._is_board_view_active() is True
            assert studio._lab_board_id == bd.id
            assert studio._pr_geometry(1280.0, 720.0)[1] == 124.0
            for wid in ("btn_lab_tool_select", "btn_lab_tool_cut", "btn_lab_pitch_mode", "btn_lab_play_board", "lab_pal_search"):
                assert wid in wmap_b
            assert "lab_board_sel" not in wmap_b  # Redundant inner board selector omitted in direct mode
            _assert_no_overlap(
                wmap_b,
                ["btn_lab_tool_select", "btn_lab_tool_cut", "btn_lab_pitch_mode", "lab_snap_sel", "btn_lab_bars_dec", "btn_lab_bars_inc", "lab_meter_sel", "btn_lab_play_board"],
            )
            Path("/tmp/wrk115_direct_board_1280.png").write_bytes(ui.render_png())

            # `C` hotkey toggles Motif Board Cut tool inside Direct `ƒ Board` tab, `Esc` exits back to Select!
            ui.key("c")
            assert studio._lab_tool == "cut"
            ui.key("Escape")
            assert studio._lab_tool == "select"
            assert studio.view_mode == "editor"

            # Switch `phrase_view_tabs` to `Piano` -> inspects flattened notes + shows `ƒ Open Board →`; click returns to `ƒ Board`!
            studio.notebook.handle_event({"type": "widget_event", "kind": "segmented_tabs", "id": "phrase_view_tabs", "value": "piano"})
            wmap_p = _render_widgets(studio, ui)
            assert studio.phrase_view_mode == "piano"
            assert studio._is_board_view_active() is False
            assert "btn_pfx_open_board" in wmap_p
            _click_widget(studio, ui, "btn_pfx_open_board")
            assert studio.phrase_view_mode == "board"
            assert studio._is_board_view_active() is True

            # NEG-01: Switching to raw phrase exits `"board"` cleanly; `☀ Thaw` on board also exits to `"piano"`
            assert studio.run_command(f"view.focus {src_id} open_editor=true").ok
            assert studio.phrase_view_mode == "piano"
            assert studio.run_command(f"view.focus {bd.id} open_editor=true").ok
            assert studio.phrase_view_mode == "board"

        # Narrow 1024x720 check (zero overlap on embedded `ƒ Board` toolbar!)
        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_n:
            wmap_n = _render_widgets(studio, ui_n)
            _assert_no_overlap(
                wmap_n,
                ["btn_lab_tool_select", "btn_lab_tool_cut", "btn_lab_pitch_mode", "lab_snap_sel", "btn_lab_bars_dec", "btn_lab_bars_inc", "lab_meter_sel", "btn_lab_play_board"],
            )
            Path("/tmp/wrk115_direct_board_1024.png").write_bytes(ui_n.render_png())

        # `☀ Thaw` exits `"board"` to `"piano"`, and legacy `view.lab` command remains backward-compatible!
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui_th:
            _click_widget(studio, ui_th, "btn_thaw_phrase")
            assert studio.phrase_view_mode == "piano"
            assert studio._active_phrase() is not None and studio._active_phrase().is_editable is True
            assert studio.run_command("view.lab").ok
            assert studio.view_mode == "lab"
            assert studio._is_board_view_active() is True
