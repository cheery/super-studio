"""Tests for `WRK-112` / `SPEC-098`: Direct DAG-Click Live Editors for `phrase.chords` & `phrase.euclidean`."""
from __future__ import annotations

from pathlib import Path
import pytest

from ui.gesso_app import GessoStudioApp


def _click_widget(studio: GessoStudioApp, ui_sess, wid: str) -> dict:
    msgs = studio.notebook.build_update_messages()
    ui_sess.apply(msgs)
    wm = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
    assert wid in wm, f"Widget `{wid}` not found in {sorted(wm.keys())}"
    r = wm[wid]["rect"]
    ui_sess.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
    return wm


def _render_widgets(studio: GessoStudioApp, ui_sess) -> dict:
    msgs = studio.notebook.build_update_messages()
    ui_sess.apply(msgs)
    return {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}


def _assert_no_widget_overlap(wmap: dict, ids: list[str]) -> None:
    rects = [(wid, wmap[wid]["rect"]) for wid in ids if wid in wmap]
    for i in range(len(rects)):
        id_a, (ax, ay, aw, ah) = rects[i]
        for j in range(i + 1, len(rects)):
            id_b, (bx, by, bw, bh) = rects[j]
            ox = min(ax + aw, bx + bw) - max(ax, bx)
            oy = min(ay + ah, by + bh) - max(ay, by)
            assert ox <= 0.5 or oy <= 0.5, f"Overlap between `{id_a}` {(ax, ay, aw, ah)} and `{id_b}` {(bx, by, bw, bh)}"


def test_wrk112_pos01_direct_dag_chord_editor_live_updates_mod_undo_stale_and_pngs(tmp_path: Path) -> None:
    """SPEC-098 POS-01: Focusing a `phrase.chords` node opens unified `♫ Chd` live editor, updates in place (1-step Undo + STALE), and switches views cleanly."""
    with GessoStudioApp(tmp_path / "proj_wrk112_chd", enable_audio=True, start_audio_device=False) as studio:
        gesso = studio.gesso
        g = studio.controller.graph
        assert studio.run_command('node.set #project.key "C major"').ok

        r_ch = studio.run_command('phrase.chords "I | V | vi | IV" voicing=smooth octave=3')
        assert r_ch.ok
        ch_id = str(r_ch.data["node"]["id"])

        # Create a downstream realization so we can verify STALE propagation on live chord edits
        r_ren = studio.run_command(f"render.run {ch_id} voice_piano seed=1")
        assert r_ren.ok
        rel_id = str(r_ren.data["node"]["id"])
        assert not g.is_stale(rel_id)

        # Open a raw phrase first, then click/focus the `phrase.chords` node (same path as Outliner/Canvas click)
        assert studio.run_command("view.focus phrase_piano open_editor=true").ok
        assert studio.phrase_view_mode == "piano"

        assert studio.run_command(f"view.focus {ch_id} open_editor=true").ok
        assert studio.view_mode == "editor"
        assert studio.phrase_view_mode == "chords"
        assert studio._lab_chd_prog == "I | V | vi | IV"
        assert studio._harmony_direct_node() is not None
        assert studio._harmony_direct_node().id == ch_id

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap = _render_widgets(studio, ui)
            assert "phrase_view_tabs" in wmap
            assert "btn_lab_chd_update" in wmap
            assert "btn_lab_chd_hear" in wmap
            assert "btn_lab_chd_create" not in wmap  # Direct mode updates bound node, no Drop on Board
            assert "btn_lab_chd_mod_open" in wmap
            assert "btn_lab_chd_keys" in wmap
            assert "btn_phr_vel_dec" in wmap
            assert "btn_thaw_phrase" in wmap
            assert "lyrics_area" not in wmap  # Full-width Chord Studio hides lyrics dock
            _assert_no_widget_overlap(
                wmap,
                ["phrase_view_tabs", "phrase_meter_sel", "btn_phr_vel_dec", "btn_phr_vel_inc", "btn_lab_chd_mod_open", "btn_lab_chd_keys"],
            )
            _assert_no_widget_overlap(
                wmap,
                ["lab_chd_meter", "lab_chd_bars", "lab_chd_oct", "lab_chd_voicing", "lab_chd_gate", "btn_lab_chd_hear", "btn_lab_chd_update", "btn_midi_modal", "btn_play_take", "btn_cmd_run"],
            )
            Path("/tmp/wrk112_direct_chords_1280.png").write_bytes(ui.render_png())

            # 1) Click Substitute #0 -> updates `ch_id` live in place, marks `rel_id` STALE, 1-step Undo restores!
            old_notes = list(g.get(ch_id).payload["notes"])
            old_prog = studio._lab_chd_prog
            undo_before = len(g._undo_stack)
            _click_widget(studio, ui, "btn_lab_chd_sub_0")
            assert studio._lab_chd_prog != old_prog
            assert g.get(ch_id).payload["notes"] != old_notes
            assert g.is_stale(rel_id)
            assert len(g._undo_stack) == undo_before + 1

            # 1 single Undo restores BOTH graph notes AND live editor progression!
            assert studio.run_command("history.undo").ok
            _render_widgets(studio, ui)
            assert g.get(ch_id).payload["notes"] == old_notes
            assert studio._lab_chd_prog == old_prog

            # 2) Duration button `2b` -> updates `ch_id` in place (1-step Undo)
            _click_widget(studio, ui, "btn_lab_chd_dur_2")
            assert ":2" in studio._lab_chd_prog
            assert float(g.get(ch_id).payload["length_bars"]) == 3.5
            assert studio.run_command("history.undo").ok
            _render_widgets(studio, ui)
            assert float(g.get(ch_id).payload["length_bars"]) == 4.0

            # 3) Open `→ Mod` drawer, toggle `◆ Own Key` -> detaches from `#project.key`, set `@C_lydian` on slot #2!
            _click_widget(studio, ui, "btn_lab_chd_mod_open")
            assert studio._lab_chd_mod_open is True
            _click_widget(studio, ui, "btn_lab_chd_local_key")
            assert studio._lab_chd_use_local_key is True
            assert g.get(ch_id).origin.params.get("key_override") == "C major"
            assert "key" not in g.get(ch_id).origin.inputs

            _click_widget(studio, ui, "btn_lab_chd_slot_2")
            studio._lab_chd_mod_root = "C"
            studio._lab_chd_mod_mode = "lydian"
            _click_widget(studio, ui, "btn_lab_chd_mod_set")
            assert "@C_lydian" in studio._lab_chd_prog
            assert any(kc.get("key") == "C lydian" for kc in (g.get(ch_id).payload.get("key_changes") or ()))

            # Also open `♬ Keys` mini-keyboard and capture PNG of Mod + Keys drawers together!
            _click_widget(studio, ui, "btn_lab_chd_keys")
            assert studio._lab_chd_keys_open is True
            wmap_mk = _render_widgets(studio, ui)
            _assert_no_widget_overlap(
                wmap_mk,
                ["btn_lab_chd_local_key", "lab_chd_lkey_root", "lab_chd_lkey_mode", "lab_chd_mod_root", "lab_chd_mod_mode", "lab_chd_mod_style", "btn_lab_chd_gen_mod", "btn_lab_chd_mod_set", "btn_lab_chd_mod_clr"],
            )
            Path("/tmp/wrk112_direct_chords_mod_keys_1280.png").write_bytes(ui.render_png())

            # 4) Voicing & Octave changes update `ch_id` in place
            assert studio.run_command(f"phrase.edit_derivation {ch_id} voicing=spread octave=4").ok
            _render_widgets(studio, ui)
            assert studio._lab_chd_voicing == "spread"
            assert studio._lab_chd_oct == "4"
            assert g.get(ch_id).origin.params.get("voicing") == "spread"
            assert int(g.get(ch_id).origin.params.get("octave")) == 4

            # 5) 1-click view switch to Piano Roll (inspect derived notes) & back to `♫ Chd`
            studio.phrase_view_mode = "piano"
            wmap_pr = _render_widgets(studio, ui)
            assert "pr_mask_sel" in wmap_pr
            assert "lyrics_area" in wmap_pr
            _assert_no_widget_overlap(wmap_pr, ["phrase_view_tabs", "phrase_meter_sel", "pr_mask_sel"])
            Path("/tmp/wrk112_direct_chords_piano_tab_1280.png").write_bytes(ui.render_png())

        # Narrow 1024x720 check with Left Outliner open -> zero overlap!
        studio.phrase_view_mode = "chords"
        studio._lab_chd_mod_open = False
        studio._lab_chd_keys_open = False
        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_n:
            wmap_n = _render_widgets(studio, ui_n)
            _assert_no_widget_overlap(
                wmap_n,
                ["phrase_view_tabs", "phrase_meter_sel", "btn_phr_vel_dec", "btn_phr_vel_inc", "btn_lab_chd_mod_open", "btn_lab_chd_keys"],
            )
            _assert_no_widget_overlap(
                wmap_n,
                ["lab_chd_prog", "lab_chd_section", "lab_chd_spice", "btn_lab_chd_gen", "btn_lab_chd_fill", "lab_chd_mel_sel", "btn_lab_chd_from_mel", "btn_lab_chd_read"],
            )
            _assert_no_widget_overlap(
                wmap_n,
                ["lab_chd_meter", "lab_chd_bars", "lab_chd_oct", "lab_chd_voicing", "lab_chd_gate", "btn_lab_chd_hear", "btn_lab_chd_update"],
            )
            Path("/tmp/wrk112_direct_chords_1024.png").write_bytes(ui_n.render_png())


def test_wrk112_pos02_direct_dag_euclid_editor_steppers_presets_thaw_and_neg_guards(tmp_path: Path) -> None:
    """SPEC-098 POS-02 & NEG-01/02: Focusing `phrase.euclidean` opens unified `◎ Rhy` editor, cascades downstream, 1-step Undo, Thaw fallback, and fail-closed validation."""
    with GessoStudioApp(tmp_path / "proj_wrk112_euc", enable_audio=True, start_audio_device=False) as studio:
        gesso = studio.gesso
        g = studio.controller.graph

        r_euc = studio.run_command("phrase.euclidean 5 8 rot=0 step=0.5 bars=2 pitch=60")
        assert r_euc.ok
        euc_id = str(r_euc.data["node"]["id"])

        # Add a downstream derived `phrase.transpose` to verify live cascade + 1-step Undo
        r_tr = studio.run_command(f"phrase.transpose {euc_id} semitones=7")
        assert r_tr.ok
        tr_id = str(r_tr.data["node"]["id"])

        # NEG-02: Clicking `phrase.transpose` opens Piano Roll (NOT `chords`/`euclid`)
        assert studio.run_command(f"view.focus {tr_id} open_editor=true").ok
        assert studio.phrase_view_mode == "piano"

        # POS-02: Focusing `phrase.euclidean` opens `◎ Rhy` directly bound to `euc_id`!
        assert studio.run_command(f"view.focus {euc_id} open_editor=true").ok
        assert studio.view_mode == "editor"
        assert studio.phrase_view_mode == "euclid"
        assert studio._lab_euc_k == "5"
        assert studio._lab_euc_n == "8"
        assert studio._euclid_direct_node() is not None
        assert studio._euclid_direct_node().id == euc_id

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap = _render_widgets(studio, ui)
            assert "btn_euc_k_inc" in wmap
            assert "btn_euc_pre_2" in wmap
            assert "btn_lab_euc_hear" in wmap
            assert "btn_lab_euc_update" in wmap
            assert "btn_lab_euc_create" not in wmap
            _assert_no_widget_overlap(
                wmap,
                ["btn_euc_k_dec", "lab_euc_k", "btn_euc_k_inc", "btn_euc_n_dec", "lab_euc_n", "btn_euc_n_inc", "btn_euc_rot_dec", "lab_euc_rot", "btn_euc_rot_inc"],
            )
            _assert_no_widget_overlap(
                wmap,
                ["lab_euc_step", "lab_euc_bars", "lab_euc_pitch", "btn_lab_euc_hear", "btn_lab_euc_update"],
            )
            Path("/tmp/wrk112_direct_euclid_1280.png").write_bytes(ui.render_png())

            # Click `k +` stepper (5 -> 6) -> updates `euc_id` live, cascades `tr_id`, strictly 1 Undo step!
            n_notes_5 = len(g.get(euc_id).payload["notes"])
            undo_before = len(g._undo_stack)
            _click_widget(studio, ui, "btn_euc_k_inc")
            assert studio._lab_euc_k == "6"
            assert len(g.get(euc_id).payload["notes"]) > n_notes_5
            assert len(g.get(tr_id).payload["notes"]) == len(g.get(euc_id).payload["notes"])
            assert len(g._undo_stack) == undo_before + 1

            # 1 single Undo restores `euc_id`, `tr_id`, AND UI `k == "5"`!
            assert studio.run_command("history.undo").ok
            _render_widgets(studio, ui)
            assert len(g.get(euc_id).payload["notes"]) == n_notes_5
            assert len(g.get(tr_id).payload["notes"]) == n_notes_5
            assert studio._lab_euc_k == "5"

            # Click preset `Bossa E(5,16)` -> live in-place update!
            _click_widget(studio, ui, "btn_euc_pre_2")
            assert studio._lab_euc_k == "5" and studio._lab_euc_n == "16" and studio._lab_euc_step == "0.25"
            assert int(g.get(g.get(euc_id).origin.inputs["n"][0]).as_decimal()) == 16

            # NEG-01: Invalid `k > n` fails closed with zero partial mutation or undo pollution!
            snap_count = len(g.nodes())
            snap_undo = len(g._undo_stack)
            snap_k = int(g.get(g.get(euc_id).origin.inputs["k"][0]).as_decimal())
            r_bad_euc = studio.run_command(f"phrase.edit_derivation {euc_id} k=24 n=8")
            assert not r_bad_euc.ok
            assert len(g.nodes()) == snap_count
            assert len(g._undo_stack) == snap_undo
            assert int(g.get(g.get(euc_id).origin.inputs["k"][0]).as_decimal()) == snap_k

            # NEG-01b: Invalid chord progression on `phrase.chords` fails closed with zero orphan leakage!
            r_ch = studio.run_command('phrase.chords "I | IV | V | I" voicing=smooth')
            assert r_ch.ok
            ch2_id = str(r_ch.data["node"]["id"])
            c_nodes_before = len(g.nodes())
            c_undo_before = len(g._undo_stack)
            c_prog_id = g.get(ch2_id).origin.inputs["progression"][0]
            c_prog_before = g.get(c_prog_id).as_text()
            r_bad_ch = studio.run_command(f'phrase.edit_derivation {ch2_id} progression="ZZZ999 | ???"')
            assert not r_bad_ch.ok
            assert len(g.nodes()) == c_nodes_before
            assert len(g._undo_stack) == c_undo_before
            assert g.get(c_prog_id).as_text() == c_prog_before

            # NEG-02: Switching from `euclid` to raw `phrase_piano` cleanly leaves `euclid` mode!
            assert studio.run_command(f"view.focus {euc_id} open_editor=true").ok
            assert studio.phrase_view_mode == "euclid"
            assert studio.run_command("view.focus phrase_piano open_editor=true").ok
            _render_widgets(studio, ui)
            assert studio.phrase_view_mode == "piano"

            # Clicking `☀ Thaw` on `euc_id` turns it editable and falls back to `"piano"` automatically!
            assert studio.run_command(f"view.focus {euc_id} open_editor=true").ok
            assert studio.phrase_view_mode == "euclid"
            _click_widget(studio, ui, "btn_thaw_phrase")
            _render_widgets(studio, ui)
            assert studio._active_phrase().is_editable is True
            assert studio.phrase_view_mode == "piano"

        # Narrow 1024x720 check for Euclidean Editor
        r_euc2 = studio.run_command("phrase.euclidean 5 16 rot=2 step=0.25 bars=2 pitch=36")
        assert r_euc2.ok
        assert studio.run_command(f"view.focus {r_euc2.data['node']['id']} open_editor=true").ok
        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_en:
            wmap_en = _render_widgets(studio, ui_en)
            _assert_no_widget_overlap(
                wmap_en,
                ["lab_euc_step", "lab_euc_bars", "lab_euc_pitch", "lab_euc_meter", "btn_lab_euc_hear", "btn_lab_euc_update"],
            )
            Path("/tmp/wrk112_direct_euclid_1024.png").write_bytes(ui_en.render_png())


def test_bug139_euclidean_rhythm_honors_custom_and_inherited_time_sig(tmp_path: Path) -> None:
    """BUG-139: Euclidean rhythms honor custom `time_sig` (3/4, 6/8, 5/4, 7/8), `phrase.set_meter`, Track meter inheritance, and zero 4/4 drift."""
    from core.procedural import generate_euclidean_phrase

    # 1. Pure-core `generate_euclidean_phrase` honors time_sig and omits `"time_sig"` on 4/4 (zero hash drift)
    pl_44 = generate_euclidean_phrase(5, 8, step_beats=0.5, bars=2)
    assert "time_sig" not in pl_44
    assert max(float(n["start_beat"]) + float(n["dur_beats"]) for n in pl_44["notes"]) <= 8.0 + 1e-6

    pl_34 = generate_euclidean_phrase(3, 6, step_beats=0.5, bars=2, time_sig="3/4")
    assert pl_34["time_sig"] == "3/4"
    starts_34 = [float(n["start_beat"]) for n in pl_34["notes"]]
    assert starts_34 == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]  # exact 2 bars * 3 beats = 6.0b!

    pl_54 = generate_euclidean_phrase(5, 10, step_beats=0.5, bars=2, time_sig="5/4")
    assert pl_54["time_sig"] == "5/4"
    assert len(pl_54["notes"]) == 10
    assert max(float(n["start_beat"]) for n in pl_54["notes"]) == 9.0  # 2 bars * 5 beats = 10.0b!

    pl_78 = generate_euclidean_phrase(4, 7, step_beats=0.5, bars=2, time_sig="7/8")
    assert pl_78["time_sig"] == "7/8"
    assert len(pl_78["notes"]) == 8
    assert max(float(n["start_beat"]) + float(n["dur_beats"]) for n in pl_78["notes"]) <= 7.0 + 1e-6

    # 2. CommandBus + Direct DAG UI + `phrase.set_meter` + 1-step Undo + Track meter inheritance
    with GessoStudioApp(tmp_path / "proj_bug139", enable_audio=False) as studio:
        gesso = studio.gesso
        g = studio.controller.graph
        # Set Track to 3/4 so `◎ Rhy` inherits `3/4` automatically
        assert studio.run_command("track.set_meter track_song 3/4").ok
        assert studio.run_command("phrase.euclidean 3 6 rot=0 step=0.5 bars=2 pitch=60 time_sig=3/4").ok
        euc_node = next(n for n in g.nodes(kind="phrase") if n.is_derived and n.origin.command == "phrase.euclidean")
        assert euc_node.payload.get("time_sig") == "3/4"
        assert [float(n["start_beat"]) for n in euc_node.payload["notes"]] == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]

        # `phrase.set_meter` works live on derived `phrase.euclidean` (with 1-step Undo!)
        r_m = studio.run_command(f"phrase.set_meter {euc_node.id} 5/4")
        assert r_m.ok, r_m.error
        euc_54 = g.get(euc_node.id)
        assert euc_54.payload.get("time_sig") == "5/4"
        assert max(float(n["start_beat"]) for n in euc_54.payload["notes"]) == 9.5 or max(float(n["start_beat"]) for n in euc_54.payload["notes"]) >= 8.5
        assert studio.run_command("history.undo").ok
        assert g.get(euc_node.id).payload.get("time_sig") == "3/4"

        # Headless UI check: Direct DAG `◎ Rhy` (`lab_euc_meter` + `phrase_meter_sel`) & `ƒ Lab` sidebar
        assert studio.run_command(f"view.focus {euc_node.id} open_editor=true").ok
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap = _render_widgets(studio, ui)
            _assert_no_widget_overlap(
                wmap,
                ["lab_euc_step", "lab_euc_bars", "lab_euc_pitch", "lab_euc_meter", "btn_lab_euc_hear", "btn_lab_euc_update"],
            )
            Path("/tmp/bug139_euclid_direct_1280.png").write_bytes(ui.render_png())

            # Switch via `lab_euc_meter` dropdown to 6/8 live!
            studio.notebook.handle_event({"type": "widget_event", "id": "lab_euc_meter", "kind": "dropdown", "value": "6/8"})
            assert g.get(euc_node.id).payload.get("time_sig") == "6/8"

            # Switch via top-bar `phrase_meter_sel` dropdown to 7/8 live!
            studio.notebook.handle_event({"type": "widget_event", "id": "phrase_meter_sel", "kind": "dropdown", "value": "7/8"})
            assert g.get(euc_node.id).payload.get("time_sig") == "7/8"

            # Compact `ƒ Lab` -> `◎ Euc` sidebar inherits `3/4` from Track cleanly with zero overlap!
            studio._lab_euc_meter = "auto"
            assert studio.run_command("view.lab").ok
            studio._lab_right_tab = "euclid"
            wmap_lab = _render_widgets(studio, ui)
            assert "lab_euc_meter" in wmap_lab and "lab_euc_pitch" in wmap_lab
            _assert_no_widget_overlap(wmap_lab, ["lab_euc_pitch", "lab_euc_meter"])
            Path("/tmp/bug139_euclid_lab_1280.png").write_bytes(ui.render_png())
