"""Tests for `WRK-113` (`SPEC-099`): Direct Live Procedural FX Strip (`ƒ FX`), `↻ Sync` & `phrase.arrange` Board Shortcut."""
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


def test_wrk113_arp_live_fx_bar_stale_sync_undo_source_jump_and_thaw(tmp_path: Path) -> None:
    """POS-01 & NEG-01: `phrase.arpeggiate` renders live FX strip above Piano Roll, edits live in 1 Undo, shows `↻ Sync` when STALE, jumps to source, and collapses cleanly on `☀ Thaw`."""
    with GessoStudioApp(tmp_path / "proj_wrk113_arp", clean_starter=True, enable_audio=False) as studio:
        g = studio.controller.graph
        r_src = studio.run_command('phrase.create "Dm Triad" bars=1')
        assert r_src.ok
        src_id = str(r_src.data["node"]["id"])
        for p in (57, 62, 65):
            assert studio.run_command(f"note.add {src_id} start=0 dur=4 pitch={p}").ok

        # NEG-01a: Raw phrase has no FX bar (`pr_y == 124.0`)
        assert studio.run_command(f"view.focus {src_id} open_editor=true").ok
        assert studio._phrase_has_live_fx_bar(g.get(src_id)) is False
        assert studio._pr_geometry(1280.0, 720.0)[1] == 124.0

        # Derive `phrase.arpeggiate` and focus in Editor
        r_arp = studio.run_command(f"phrase.arpeggiate {src_id} pattern=up rate=0.25 octaves=1")
        assert r_arp.ok
        arp_id = str(r_arp.data["node"]["id"])
        assert studio.run_command(f"view.focus {arp_id} open_editor=true").ok
        assert studio._phrase_has_live_fx_bar(g.get(arp_id)) is True
        assert studio._pr_geometry(1280.0, 720.0)[1] == 162.0

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap = _render_widgets(studio, ui)
            for wid in ("btn_pfx_goto_src", "pfx_arp_pat", "pfx_arp_rate", "pfx_arp_oct", "pfx_arp_gate", "btn_pfx_seed_rnd"):
                assert wid in wmap
            assert "btn_pfx_recompute" not in wmap  # Fresh node hides STALE Sync button
            _assert_no_overlap(
                wmap,
                ["btn_pfx_goto_src", "pfx_arp_pat", "pfx_arp_rate", "pfx_arp_oct", "pfx_arp_gate", "btn_pfx_seed_rnd", "phrase_view_tabs", "btn_thaw_phrase"],
            )
            Path("/tmp/wrk113_arp_fx_bar_1280.png").write_bytes(ui.render_png())

            # Live change Pattern -> downup & Octaves -> 2 (strictly 1-step Undo each!)
            old_pitches = [int(n["pitch"]) for n in g.get(arp_id).payload["notes"]]
            undo_before = len(g._undo_stack)
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "pfx_arp_pat", "value": "downup"})
            assert g.get(arp_id).origin.params["pattern"] == "downup"
            assert len(g._undo_stack) == undo_before + 1
            downup_pitches = [int(n["pitch"]) for n in g.get(arp_id).payload["notes"]]
            assert downup_pitches != old_pitches

            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "pfx_arp_oct", "value": "2"})
            assert int(g.get(arp_id).origin.params["octaves"]) == 2
            assert max(int(n["pitch"]) for n in g.get(arp_id).payload["notes"]) >= 74  # Expanded to 2nd octave!

            # 1 single Undo restores 1-octave downup!
            assert studio.run_command("history.undo").ok
            assert int(g.get(arp_id).origin.params["octaves"]) == 1
            assert [int(n["pitch"]) for n in g.get(arp_id).payload["notes"]] == downup_pitches

            # Edit upstream `src_id` -> `arp_id` becomes STALE -> amber `↻ Sync` button appears & recomputes cleanly!
            assert studio.run_command(f"note.add {src_id} start=0 dur=4 pitch=69").ok
            assert g.is_stale(arp_id) is True
            wmap_st = _render_widgets(studio, ui)
            assert "btn_pfx_recompute" in wmap_st
            _assert_no_overlap(
                wmap_st,
                ["btn_pfx_goto_src", "pfx_arp_pat", "pfx_arp_rate", "pfx_arp_oct", "pfx_arp_gate", "btn_pfx_seed_rnd", "btn_pfx_recompute"],
            )
            Path("/tmp/wrk113_arp_fx_bar_stale_1280.png").write_bytes(ui.render_png())

            _click_widget(studio, ui, "btn_pfx_recompute")
            assert g.is_stale(arp_id) is False
            assert 69 in {int(n["pitch"]) for n in g.get(arp_id).payload["notes"]}

            # Click `↖ Source` -> focuses `src_id`, FX strip hides (`pr_y == 124.0`)
            _click_widget(studio, ui, "btn_pfx_goto_src")
            assert studio.selected_phrase_id == src_id
            assert studio._pr_geometry(1280.0, 720.0)[1] == 124.0

        # Narrow 1024x720 check (zero overlap on STALE arp bar!)
        assert studio.run_command(f"view.focus {arp_id} open_editor=true").ok
        assert studio.run_command(f"note.add {src_id} start=0 dur=4 pitch=72").ok
        assert g.is_stale(arp_id)
        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_n:
            wmap_n = _render_widgets(studio, ui_n)
            assert "btn_pfx_recompute" in wmap_n
            _assert_no_overlap(
                wmap_n,
                ["btn_pfx_goto_src", "pfx_arp_pat", "pfx_arp_rate", "pfx_arp_oct", "pfx_arp_gate", "btn_pfx_seed_rnd", "btn_pfx_recompute"],
            )
            Path("/tmp/wrk113_arp_fx_bar_1024.png").write_bytes(ui_n.render_png())

        # NEG-01b: `☀ Thaw` button at 1280x720 creates & focuses an editable copy, collapses FX strip, and restores `pr_y == 124.0`
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui_th:
            _click_widget(studio, ui_th, "btn_thaw_phrase")
            thawed = studio._active_phrase()
            assert thawed is not None and thawed.is_editable is True
            assert studio._phrase_has_live_fx_bar(thawed) is False
            assert studio._pr_geometry(1280.0, 720.0)[1] == 124.0


def test_wrk113_transpose_harmonize_voicing_counterpoint_and_arrange_board_shortcut(tmp_path: Path) -> None:
    """POS-02 & NEG-01c: Live FX controls for transpose/harmonize/voicing/counterpoint, `phrase.arrange` `ƒ Open Board →`, and `chords`/`euclid` unaffected."""
    with GessoStudioApp(tmp_path / "proj_wrk113_fx", clean_starter=True, enable_audio=False) as studio:
        g = studio.controller.graph
        r_src = studio.run_command('phrase.create "Motif" bars=2')
        assert r_src.ok
        src_id = str(r_src.data["node"]["id"])
        for sb, p in ((0, 60), (1, 64), (2, 67), (3, 72)):
            assert studio.run_command(f"note.add {src_id} start={sb} dur=1 pitch={p}").ok

        # 1. `phrase.transpose` live steppers
        r_tr = studio.run_command(f"phrase.transpose {src_id} semitones=2")
        assert r_tr.ok
        tr_id = str(r_tr.data["node"]["id"])
        assert studio.run_command(f"view.focus {tr_id} open_editor=true").ok
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            _click_widget(studio, ui, "btn_pfx_tr_inc")
            assert int(g.get(tr_id).origin.params["semitones"]) == 3
            _click_widget(studio, ui, "btn_pfx_tr_oct_up")
            assert int(g.get(tr_id).origin.params["semitones"]) == 15
            assert min(int(n["pitch"]) for n in g.get(tr_id).payload["notes"]) == 75

            # 2. `phrase.harmonize` live degree + layer toggle
            r_hm = studio.run_command(f"phrase.harmonize {src_id} degree=3 include_source=true")
            assert r_hm.ok
            hm_id = str(r_hm.data["node"]["id"])
            assert studio.run_command(f"view.focus {hm_id} open_editor=true").ok
            wmap_h = _render_widgets(studio, ui)
            assert "pfx_harm_deg" in wmap_h and "btn_pfx_harm_layer" in wmap_h
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "pfx_harm_deg", "value": "5"})
            assert int(g.get(hm_id).origin.params["degree"]) == 5
            _click_widget(studio, ui, "btn_pfx_harm_layer")
            assert bool(g.get(hm_id).origin.params["include_source"]) is False

            # 3. `phrase.voicing` live shape + bass_oct
            r_ch = studio.run_command('phrase.chords "I | V | vi | IV"')
            assert r_ch.ok
            ch_id = str(r_ch.data["node"]["id"])
            # NEG-01c: `phrase.chords` does NOT use the FX strip (uses dedicated WRK-112 `♫ Chd` editor)
            assert studio._phrase_has_live_fx_bar(g.get(ch_id)) is False

            r_vo = studio.run_command(f"phrase.voicing {ch_id} shape=close")
            assert r_vo.ok
            vo_id = str(r_vo.data["node"]["id"])
            assert studio.run_command(f"view.focus {vo_id} open_editor=true").ok
            _render_widgets(studio, ui)
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "pfx_voic_shape", "value": "open"})
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "pfx_voic_bass", "value": "-1"})
            assert g.get(vo_id).origin.params["shape"] == "open"
            assert int(g.get(vo_id).origin.params["bass_oct"]) == -1

            # 4. `phrase.arrange` Motif Board -> defaults to `ƒ Board` tab (`WRK-115`); on `Piano` tab shows `ƒ Open Board →` which returns to `ƒ Board` in place!
            r_bd = studio.run_command(f'phrase.arrange name="Lead Board" bars=4 seed_phrase={src_id}')
            assert r_bd.ok
            bd_id = str(r_bd.data["node"]["id"])
            assert studio.run_command(f"view.focus {bd_id} open_editor=true").ok
            assert studio.phrase_view_mode == "board"
            studio.phrase_view_mode = "piano"
            wmap_bd = _render_widgets(studio, ui)
            assert "btn_pfx_open_board" in wmap_bd
            Path("/tmp/wrk113_board_shortcut_1280.png").write_bytes(ui.render_png())
            _click_widget(studio, ui, "btn_pfx_open_board")
            assert studio.view_mode == "editor"
            assert studio.phrase_view_mode == "board"
            assert studio._lab_board_id == bd_id


def test_wrk121_proc_fx_bar_live_source_phrase_swap_cycle_guard_and_screenshots(tmp_path: Path) -> None:
    """WRK-121: Swap the underlying source phrase live via `[↖] [Source ▼]` (`pfx_src_sel`) with cycle safety, cascade & 1-step Undo."""
    with GessoStudioApp(tmp_path / "proj_wrk121", clean_starter=True, enable_audio=False) as studio:
        g = studio.controller.graph
        # Source A: C major triad (60, 64, 67)
        r_a = studio.run_command('phrase.create "Chords A (C)" bars=2')
        assert r_a.ok
        src_a = str(r_a.data["node"]["id"])
        for p in (60, 64, 67):
            assert studio.run_command(f"note.add {src_a} beat=0 dur=4 pitch={p}").ok

        # Source B: F# minor triad (66, 69, 73)
        r_b = studio.run_command('phrase.create "Chords B (F#m)" bars=2')
        assert r_b.ok
        src_b = str(r_b.data["node"]["id"])
        for p in (66, 69, 73):
            assert studio.run_command(f"note.add {src_b} beat=0 dur=4 pitch={p}").ok

        # Derived Arp on Source A + downstream Transpose child (to verify cycle guard + live cascade!)
        r_arp = studio.run_command(f"phrase.arpeggiate {src_a} pattern=up rate=0.5 octaves=1")
        assert r_arp.ok
        arp_id = str(r_arp.data["node"]["id"])
        r_tr = studio.run_command(f"phrase.transpose {arp_id} 12")
        assert r_tr.ok
        child_id = str(r_tr.data["node"]["id"])

        assert studio.run_command(f"view.focus {arp_id} open_editor=true").ok
        with studio.gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap = _render_widgets(studio, ui)
            assert "btn_pfx_goto_src" in wmap and "pfx_src_sel" in wmap
            _assert_no_overlap(
                wmap,
                ["btn_pfx_goto_src", "pfx_src_sel", "pfx_arp_pat", "pfx_arp_rate", "pfx_arp_oct", "pfx_arp_gate", "btn_pfx_seed_rnd"],
            )
            # Cycle safety: neither self (`arp_id`) nor downstream (`child_id`) appears in `pfx_src_sel`!
            raw_opts = wmap["pfx_src_sel"].get("options") or []
            opt_ids = {o[0] if isinstance(o, (list, tuple)) else o.get("value") for o in raw_opts}
            assert src_a in opt_ids and src_b in opt_ids
            assert arp_id not in opt_ids and child_id not in opt_ids

            # Swap source phrase live from `Chords A (C)` -> `Chords B (F#m)`!
            pitches_before = {int(n["pitch"]) for n in g.get(arp_id).payload["notes"]}
            assert pitches_before == {60, 64, 67}
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "pfx_src_sel", "value": src_b})
            _render_widgets(studio, ui)
            assert g.get(arp_id).origin.inputs["phrase"] == (src_b,)
            pitches_after = {int(n["pitch"]) for n in g.get(arp_id).payload["notes"]}
            assert pitches_after == {66, 69, 73}
            # Downstream Transpose (+12) cascaded automatically!
            assert {int(n["pitch"]) for n in g.get(child_id).payload["notes"]} == {78, 81, 85}
            Path("/tmp/wrk121_arp_src_swap_1280.png").write_bytes(ui.render_png())

            # 1-step Undo reverts both Arp and cascaded child cleanly back to Source A!
            assert studio.run_command("undo").ok
            assert g.get(arp_id).origin.inputs["phrase"] == (src_a,)
            assert {int(n["pitch"]) for n in g.get(arp_id).payload["notes"]} == {60, 64, 67}

        with studio.gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_sm:
            wmap_sm = _render_widgets(studio, ui_sm)
            assert "btn_pfx_goto_src" in wmap_sm and "pfx_src_sel" in wmap_sm
            _assert_no_overlap(
                wmap_sm,
                ["btn_pfx_goto_src", "pfx_src_sel", "pfx_arp_pat", "pfx_arp_rate", "pfx_arp_oct", "pfx_arp_gate", "btn_pfx_seed_rnd"],
            )
            Path("/tmp/wrk121_arp_src_swap_1024.png").write_bytes(ui_sm.render_png())

