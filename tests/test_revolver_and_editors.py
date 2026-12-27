"""Headless tests for Revolver Selection & Kind-Driven Editors (`SPEC-016` / `WRK-019`)."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from core import ProvenanceGraph
from engine.audio_io import write_audio_file
from ui.gesso_app import GessoStudioApp, KEY_RAIL_W, PR_HEADER_H, PR_HSCROLL_H, PR_RULER_H, VISIBLE_PITCH_ROWS


def _maybe_dump(name: str, png: bytes) -> None:
    if os.environ.get("SUPER_STUDIO_DUMP_GOLDEN") == "1":
        out = Path("/tmp/super-studio-spec016-golden")
        out.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(png)


def test_spec016_example_1_revolver_rotation_preserves_chambers(tmp_path: Path) -> None:
    """POS Example 1: Studio launches Revolver-First (`view_mode == 'editor'`, `show_outliner == True`) and rotating between Phrase & Voice preserves each chamber."""
    with GessoStudioApp(tmp_path / "proj_rev", enable_audio=False) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            assert studio.view_mode == "editor"
            assert studio.show_outliner is True
            assert studio.selection_by_kind["phrase"] == "phrase_piano"
            assert studio.selection_by_kind["voice"] == "voice_piano"
            _maybe_dump("revolver_outliner.png", ui.render_png())

            # Focus `phrase_vocal` -> chambers `phrase_vocal` and stays in Phrase Editor
            assert studio.run_command("focus phrase_vocal open_editor=true").ok
            assert studio.view_mode == "editor"
            assert studio.focal_node_id == "phrase_vocal"
            assert studio.selection_by_kind["phrase"] == "phrase_vocal"

            # Click `◈ Voice` Revolver chamber chip at (x=240, y=65) -> opens Voice Editor on chambered `voice_piano`!
            ui.apply(studio.notebook.build_update_messages())
            ui.click(240.0, 65.0)
            assert studio.focal_node_id == "voice_piano"
            assert studio.selection_by_kind["voice"] == "voice_piano"
            # Phrase chamber was preserved untouched!
            assert studio.selection_by_kind["phrase"] == "phrase_vocal"

            # Click `♪ Phrase` Revolver chamber chip at (x=148, y=65) -> rotates straight back to `phrase_vocal`!
            ui.click(148.0, 65.0)
            assert studio.focal_node_id == "phrase_vocal"
            assert studio.view_mode == "editor"


def test_spec016_example_2_voice_editor_caption_file_drop_and_test_render(tmp_path: Path) -> None:
    """POS Example 2: Voice Editor edits upstream caption, accepts `file_drop` WAV ref, and test-renders against chambered phrase."""
    ref_wav = tmp_path / "singer_ref.wav"
    write_audio_file(ref_wav, np.zeros((4800, 2), dtype=np.float32), 48000)

    with GessoStudioApp(tmp_path / "proj_voice", enable_audio=False) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Chamber `phrase_vocal`, then open Voice Editor on `voice_vocal`
            assert studio.run_command("focus phrase_vocal open_editor=true").ok
            assert studio.run_command("focus voice_vocal open_editor=true").ok
            assert studio.focal_node_id == "voice_vocal"
            assert studio.selection_by_kind["phrase"] == "phrase_vocal"
            ui.apply(studio.notebook.build_update_messages())

            # Edit voice caption via `voice.set_caption` -> persists to upstream `caption_node_id`
            assert studio.run_command('voice.set_caption voice_vocal "intimate warm Finnish baritone, close studio mic"').ok
            reloaded = ProvenanceGraph.load_json(tmp_path / "proj_voice" / "studio.json")
            cap_id = reloaded.get("voice_vocal").payload["caption_node_id"]
            assert "warm Finnish baritone" in reloaded.get(cap_id).as_text()

            # Drag-and-drop WAV reference file via Gesso `file_drop`!
            ui.file_drop([str(ref_wav)], at=(300.0, 340.0))
            assert studio.controller.graph.get("voice_vocal").payload["reference_audio_path"] == str(ref_wav)

            # Click `⚡ Guide` inside Voice Editor (vw - 130, 101) -> renders `voice_vocal` against chambered `phrase_vocal`!
            ui.click(1280.0 - 130.0, 101.0)
            assert studio.selected_realization_id is not None
            rn = studio.controller.graph.get(studio.selected_realization_id)
            assert rn.origin is not None and rn.origin.inputs["phrase"] == ("phrase_vocal",)
            assert rn.origin.inputs["voice"] == ("voice_vocal",)
            # Focal node stays on `voice_vocal` while `realization` chamber updates cleanly!
            assert studio.focal_node_id == "voice_vocal"

            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump("voice_editor.png", png)


def test_spec016_example_3_decimal_and_realization_kind_editors(tmp_path: Path) -> None:
    """POS Example 3: Focusing `#bpm` opens Value & Formula Editor (`× 0.5 & Replace`); focusing Take opens Take Inspector."""
    with GessoStudioApp(tmp_path / "proj_val", enable_audio=False) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Focus `#bpm` -> opens Decimal Value Editor!
            assert studio.run_command("focus bpm open_editor=true").ok
            assert studio.focal_node_id == "bpm"
            ui.apply(studio.notebook.build_update_messages())

            # Click `× 0.5 & Replace` button inside Decimal Editor (with Outliner open, content_x = 244, y = 84 + 80 + 28 + 18 + 24 = 234)
            ui.click(310.0, 246.0)
            bpm_node = studio.controller.graph.resolve_tag("project.bpm")
            assert bpm_node.is_derived is True
            assert float(bpm_node.as_decimal()) == pytest.approx(60.0)
            assert studio.focal_node_id == bpm_node.id

            png_val = ui.render_png()
            assert png_val.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump("value_editor.png", png_val)

            # Render a guide take, then rotate Revolver to `realization` (`focus.kind realization`) -> Take Inspector!
            assert studio.run_command("render.run phrase_piano voice_piano seed=42 engine=guide_synth").ok
            assert studio.run_command("focus.kind realization open_editor=true").ok
            focal = studio._focal_node()
            assert focal is not None and focal.kind == "realization"
            ui.apply(studio.notebook.build_update_messages())
            png_take = ui.render_png()
            assert png_take.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump("take_editor.png", png_take)


def test_spec016_example_4_neg_empty_kind_and_deleting_focal_voice(tmp_path: Path) -> None:
    """NEG Example 4: `focus.kind` on empty kind fails cleanly; deleting focal voice rotates to remaining voice."""
    with GessoStudioApp(tmp_path / "proj_neg", enable_audio=False) as studio:
        # Zero `curve` nodes exist in starter graph -> `focus.kind curve` fails cleanly without mutating focus
        prev_focal = studio.focal_node_id
        res = studio.run_command("focus.kind curve")
        assert res.ok is False
        assert studio.focal_node_id == prev_focal

        # Focus `voice_vocal` in Editor, then delete it -> cleanly rotates to `voice_piano`!
        assert studio.run_command("focus voice_vocal open_editor=true").ok
        assert studio.focal_node_id == "voice_vocal"
        assert studio.run_command("node.delete voice_vocal").ok
        assert "voice_vocal" not in studio.controller.graph
        assert studio.focal_node_id == "voice_piano"
        assert studio.selection_by_kind["voice"] == "voice_piano"


def test_wrk020_outliner_rail_local_lineage_and_bug022_textarea_right_click(tmp_path: Path) -> None:
    """Verify Left DAG Outliner Rail, scoped Local Lineage view, and `BUG-022` right-click inside Lyrics & Caption TextAreas."""
    with GessoStudioApp(tmp_path / "proj_wrk020", enable_audio=False) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Starts Revolver-First with Outliner Rail open; click `Hiljainen Huone (Vocal)` row in Outliner
            #    (list_y = 84 + 84 = 168 after WRK-049 search+filter bar; row 0 = section header, row 1 = phrase_vocal -> y = 204)
            ui.click(110.0, 204.0)
            assert studio.focal_node_id == "phrase_vocal"

            # 2. BUG-022 regression: right-click directly INSIDE the Lyrics `TextArea` (right dock) -> opens NodeContextMenu on lyrics `text` node!
            px, py, pw, _ph = studio._pr_rect
            lyr_box_x = px + pw + 80.0
            lyr_box_y = py + 90.0
            ui.click(lyr_box_x, lyr_box_y, button="right")
            assert studio._context_menu is not None
            expected_lyr_id = studio.controller.graph.get("phrase_vocal").payload["lyrics_node_id"]
            assert studio._context_menu["node_id"] == expected_lyr_id
            # Dismiss menu
            ui.key("Escape")
            assert studio._context_menu is None

            # 3. BUG-022 regression: switch to Voice Editor (`voice_vocal`), right-click directly INSIDE Voice Caption `TextArea`!
            assert studio.run_command("focus voice_vocal open_editor=true").ok
            ui.apply(studio.notebook.build_update_messages())
            ui.click(1050.0, 250.0, button="right")
            assert studio._context_menu is not None
            expected_cap_id = studio.controller.graph.get("voice_vocal").payload["caption_node_id"]
            assert studio._context_menu["node_id"] == expected_cap_id
            ui.key("Escape")

            # 4. Toggle Outliner closed via `☰ DAG` button at (210, 25) and back via `Ctrl+B`
            ui.click(210.0, 25.0)
            assert studio.show_outliner is False
            ui.key("b", ctrl=True)
            assert studio.show_outliner is True

            # 5. Render a guide take, then open scoped `☍ Lineage` view -> shows ONLY focal node's connected subgraph (NOT all 16+ cards!)
            assert studio.run_command("render.run phrase_vocal voice_vocal seed=42 engine=guide_synth").ok
            assert studio.run_command("focus.kind realization open_editor=true").ok
            assert studio.run_command("view.lineage").ok
            ui.apply(studio.notebook.build_update_messages())
            local_cards = ui.inspect()["card_count"]
            # Realization + upstream (phrase, lyrics, voice, caption, bpm, key, seed) = 8 connected nodes (< full graph 18+)
            assert 4 <= local_cards <= 10
            _maybe_dump("local_lineage.png", ui.render_png())

            # Toggle `Full Graph` on -> expands to full project graph (> local_cards)
            studio.lineage_show_all = True
            ui.apply(studio.notebook.build_update_messages())
            assert ui.inspect()["card_count"] > local_cards


def test_bug023_outliner_wheel_scroll_bug024_piano_roll_hscroll_and_text_drag_select(tmp_path: Path) -> None:
    """Verify BUG-023 (Outliner scroll over node rows), BUG-024 (Piano Roll horizontal scroll + hit accuracy), and Gesso mouse-drag text selection."""
    with GessoStudioApp(tmp_path / "proj_scroll_sel", enable_audio=False) as studio:
        # Add extra phrases so the Outliner visibly overflows vertically
        for i in range(18):
            assert studio.run_command(f'phrase.create name="Extra Phrase {i + 1}" bars=8').ok
        assert studio.run_command("focus phrase_piano open_editor=true").ok
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. BUG-023: Wheel directly over an Outliner node row (`outliner:<id>`) falls through to `outliner_scroll`!
            assert studio._outliner_scroll == 0
            ui.wheel(100.0, 220.0, dy=-1.0)
            assert studio._outliner_scroll > 0
            scrolled = studio._outliner_scroll
            ui.wheel(100.0, 220.0, dy=1.0)
            assert studio._outliner_scroll < scrolled

            # 2. BUG-024: Zoom in Piano Roll (`100 px/beat`), scroll horizontally via `Shift+Wheel` AND `dx` AND scrollbar drag!
            assert studio.run_command("view.zoom 100").ok
            ui.apply(studio.notebook.build_update_messages())
            px, py, pw, ph = studio._pr_rect
            assert studio.pr_left_beat == pytest.approx(0.0)
            ui.wheel(px + 200.0, py + 150.0, dy=-1.0, shift=True)
            assert studio.pr_left_beat > 0.0
            after_shift = studio.pr_left_beat
            ui.wheel(px + 200.0, py + 150.0, dx=-1.0, dy=0.0)
            assert studio.pr_left_beat > after_shift

            # Drag the bottom horizontal scrollbar thumb right -> `pr_left_beat` increases further!
            grid_x = px + KEY_RAIL_W
            grid_w = pw - KEY_RAIL_W
            hs_y = py + ph - PR_HSCROLL_H * 0.5
            ui.drag((grid_x + 40.0, hs_y), (grid_x + grid_w * 0.8, hs_y), steps=4)
            assert studio.pr_left_beat > 2.0

            # Click to add a note while scrolled horizontally -> lands at `pr_left_beat + offset`, NOT beat 0!
            row_h = (ph - PR_HEADER_H - PR_RULER_H - PR_HSCROLL_H) / VISIBLE_PITCH_ROWS
            before_n = len(studio._active_phrase().payload["notes"])  # type: ignore[union-attr]
            click_x = grid_x + 1.0 * studio.pr_px_per_beat + 8.0
            click_y = py + PR_HEADER_H + PR_RULER_H + 5 * row_h + row_h * 0.5
            ui.click(click_x, click_y)
            notes = studio._active_phrase().payload["notes"]  # type: ignore[union-attr]
            assert len(notes) == before_n + 1
            assert float(notes[-1]["start_beat"]) >= studio.pr_left_beat + 0.5
            _maybe_dump("hscroll_outliner.png", ui.render_png())

            # 3. Mouse-drag text selection in Gesso `TextInput` (`phrase_rename`) + replacement typing!
            assert studio.run_command("phrase.create name=AlphaBeta bars=4").ok
            p = studio._active_phrase()
            assert p is not None
            assert studio.run_command(f"focus {p.id} open_editor=true").ok
            ui.apply(studio.notebook.build_update_messages())
            # Drag from near left edge to right edge of `phrase_rename` across "AlphaBeta" and type "Gamma"
            ren_rect = next(w.rect for w in studio.notebook._widgets if w.id == "phrase_rename" and w.rect is not None)
            ui.drag((ren_rect[0] + 4.0, ren_rect[1] + ren_rect[3] * 0.5), (ren_rect[0] + ren_rect[2] - 4.0, ren_rect[1] + ren_rect[3] * 0.5), steps=6)
            assert ui.inspect()["focused_widget"] == "phrase_rename"
            ui.type_text("Gamma")
            ui.key("Enter")
            assert studio._active_phrase().name == "Gamma"  # type: ignore[union-attr]

            # 4. Mouse-drag text selection in Gesso `TextArea` (`lyrics_area`) + Backspace deletion!
            assert studio.run_command(f'lyrics.set {p.id} "Kuu loistaa"').ok
            ui.apply(studio.notebook.build_update_messages())
            lyr_rect = next(w.rect for w in studio.notebook._widgets if w.id == "lyrics_area" and w.rect is not None)
            ui.drag((lyr_rect[0] + 4.0, lyr_rect[1] + 12.0), (lyr_rect[0] + 170.0, lyr_rect[1] + 12.0), steps=6)
            assert ui.inspect()["focused_widget"] == "lyrics_area"
            ui.key("Backspace")
            assert studio._phrase_lyrics(studio._active_phrase()) == ""  # type: ignore[arg-type]


def test_bug025_stem_synth_model_ref_and_engine_forces_role(tmp_path: Path) -> None:
    """Verify BUG-025 (`stem_synth` uses `stem_synth_v1` + `default_params['instrument']`) and Engine-driven Role auto-forcing."""
    from engine.protocol import RenderRequest
    from engine.stem_engine import StemSynthEngine

    # Create a mock `stem_synth_v1.pt` checkpoint for pure offline resolution testing
    ckpt = tmp_path / "stem_synth_v1.pt"
    ckpt.write_bytes(b"stub")

    # 1. Legacy saved voice with `model_ref="cello"` & empty `default_params` STILL resolves `stem_synth_v1.pt` + `instrument="cello"`!
    eng = StemSynthEngine(search_roots=[tmp_path], persistent=False)
    req = RenderRequest(
        phrase_notes=({"start_beat": 0.0, "dur_beats": 1.0, "pitch": 60, "velocity": 96},),
        bpm=120.0,
        key="C major",
        length_bars=1.0,
        lyrics_text="",
        language="fi",
        voice_name="Voice 3",
        voice_role="instrument",
        caption="",
        model_ref="cello",
        seed=42,
        params={},
    )
    job, model_name = eng.build_worker_job(req, output_path=tmp_path / "out.wav", core_duration_sec=2.0)
    assert model_name == "stem_synth_v1"
    assert job["checkpoint_path"] == str(ckpt.resolve())
    assert job["instrument"] == "cello"

    # 2. Voice commands & Gesso Voice Editor: Engine sits above Role and auto-forces Role when obvious!
    with GessoStudioApp(tmp_path / "proj_stem", enable_audio=False) as studio:
        # Even if `role=vocal` is passed, `engine=stem_synth` forces `role='instrument'` and `model_ref='stem_synth_v1'`!
        res = studio.run_command('voice.create name="Studio Cello" role=vocal engine=stem_synth instrument=cello')
        assert res.ok
        vid = str(res.data["node"]["id"])
        v = studio.controller.graph.get(vid)
        assert v.payload["engine_id"] == "stem_synth"
        assert v.payload["model_ref"] == "stem_synth_v1"
        assert v.payload["default_params"]["instrument"] == "cello"
        assert v.payload["role"] == "instrument"

        # Switching to `finnish_svs` forces `role='vocal'`!
        assert studio.run_command(f"voice.update {vid} engine=finnish_svs model=finnish_svs_v2").ok
        assert studio.controller.graph.get(vid).payload["role"] == "vocal"

        # Switching back to `stem_synth` with legacy `model=violin` normalizes to `stem_synth_v1` + `instrument='violin'` + `role='instrument'`!
        assert studio.run_command(f"voice.update {vid} engine=stem_synth model=violin").ok
        v2 = studio.controller.graph.get(vid)
        assert v2.payload["model_ref"] == "stem_synth_v1"
        assert v2.payload["default_params"]["instrument"] == "violin"
        assert v2.payload["role"] == "instrument"

        # Switching to `guide_synth` unlocks Role so either `vocal` or `instrument` is freely selectable!
        assert studio.run_command(f"voice.update {vid} engine=guide_synth model=guide_synth role=vocal").ok
        assert studio.controller.graph.get(vid).payload["role"] == "vocal"
        assert studio.run_command(f"voice.update {vid} role=instrument").ok
        assert studio.controller.graph.get(vid).payload["role"] == "instrument"

        # Render golden PNG of Voice Editor on `stem_synth` showing Engine -> Instrument -> Locked Role!
        assert studio.run_command(f"voice.update {vid} engine=stem_synth model=stem_synth_v1 instrument=cello").ok
        assert studio.run_command(f"focus {vid} open_editor=true").ok
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump("voice_editor_stem.png", png)


def test_piano_roll_full_0_127_range_and_syllable_labels(tmp_path: Path) -> None:
    """Verify Piano Roll scrolls across the full 0..127 MIDI range and renders Finnish syllable labels on vocal notes."""
    from ui.gesso_app import MAX_PITCH, MIN_PITCH

    assert MIN_PITCH == 0 and MAX_PITCH == 127
    with GessoStudioApp(tmp_path / "proj_full_range", enable_audio=False) as studio:
        assert studio.run_command("focus phrase_vocal open_editor=true").ok
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            png_voc = ui.render_png()
            assert png_voc.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump("vocal_syllables.png", png_voc)

            # Scroll all the way up to pitch 127 (G9) and all the way down to bottom row = 0 (C-1)!
            px, py, _pw, _ph = studio._pr_rect
            for _ in range(90):
                ui.wheel(px + 200.0, py + 120.0, dy=1.0)
            assert studio.pr_top_pitch == 127
            for _ in range(180):
                ui.wheel(px + 200.0, py + 120.0, dy=-1.0)
            assert studio.pr_top_pitch - VISIBLE_PITCH_ROWS + 1 == 0


def test_bug099_draggable_list_scrollbars_outliner_modals_and_lab(tmp_path: Path) -> None:
    """BUG-099: Every vertical list scrollbar (DAG Outliner, Cartridge Browser, Asset Crate/Projects, Lab Palette & FX) supports click + drag + wheel."""
    # Prepare a rich source project for testing Asset Crate scrollbar too
    src_dir = tmp_path / "src_crate"
    with GessoStudioApp(src_dir, enable_audio=False) as src_app:
        for i in range(16):
            assert src_app.run_command(f'phrase.create name="Seed Motif {i + 1:02d}" bars=4').ok

    with GessoStudioApp(tmp_path / "proj_bug099", enable_audio=False) as studio:
        for i in range(18):
            assert studio.run_command(f'phrase.create name="Extra Phrase {i + 1:02d}" bars=4').ok
        assert studio.run_command("focus phrase_piano open_editor=true").ok
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. DAG Outliner (`outliner_vscroll`): drag blue thumb down -> bottom, drag up -> mid, click top -> 0, wheel over thumb
            assert studio._outliner_scroll == 0
            hx, hy, hw, hh = studio._list_vscroll_rects["outliner_vscroll"]
            max_out = studio._list_vscroll_meta["outliner_vscroll"][3]
            assert max_out > 4
            cx = hx + hw * 0.5
            ui.drag((cx, hy + 10.0), (cx, hy + hh - 6.0), steps=6)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._outliner_scroll == max_out
            Path("/tmp/bug099_outliner_vscroll.png").write_bytes(ui.render_png())

            ui.drag((cx, hy + hh - 10.0), (cx, hy + hh * 0.5), steps=5)
            ui.apply(studio.notebook.build_update_messages())
            assert 0 < studio._outliner_scroll < max_out

            ui.click(cx, hy + 4.0)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._outliner_scroll == 0

            ui.wheel(cx, hy + hh * 0.5, dy=-1.0)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._outliner_scroll > 0

            # 2. Cartridge Browser (`cb_vscroll`, layer=10): drag down -> bottom, click top -> 0
            studio.open_cartridge_browser()
            ui.apply(studio.notebook.build_update_messages())
            assert "cb_vscroll" in studio._list_vscroll_rects
            bx, by, bw, bh = studio._list_vscroll_rects["cb_vscroll"]
            max_cb = studio._list_vscroll_meta["cb_vscroll"][3]
            assert max_cb > 0
            ui.drag((bx + bw * 0.5, by + 10.0), (bx + bw * 0.5, by + bh - 6.0), steps=6)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._cb_scroll == max_cb
            Path("/tmp/bug099_cb_vscroll.png").write_bytes(ui.render_png())
            ui.click(bx + bw * 0.5, by + 4.0)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._cb_scroll == 0
            studio.show_cartridge_browser = False
            ui.apply(studio.notebook.build_update_messages())

            # 3. Cross-Project Asset Crate (`proj_vscroll`, layer=10): drag down -> bottom, click top -> 0
            studio.show_projects_modal = True
            studio._open_project_import_crate(str(src_dir))
            ui.apply(studio.notebook.build_update_messages())
            assert "proj_vscroll" in studio._list_vscroll_rects
            px, py, pw, ph = studio._list_vscroll_rects["proj_vscroll"]
            max_pr = studio._list_vscroll_meta["proj_vscroll"][3]
            assert max_pr > 0
            ui.drag((px + pw * 0.5, py + 10.0), (px + pw * 0.5, py + ph - 6.0), steps=6)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._proj_imp_scroll == max_pr
            Path("/tmp/bug099_proj_vscroll.png").write_bytes(ui.render_png())
            ui.click(px + pw * 0.5, py + 4.0)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._proj_imp_scroll == 0
            studio.show_projects_modal = False
            studio._proj_import_src_path = ""
            ui.apply(studio.notebook.build_update_messages())

            # 4. Phrase Lab Palette (`lab_pal_vscroll`) & FX Rack (`lab_fx_vscroll`)
            r_bd = studio.run_command('phrase.arrange name="LabScrollTest" bars=4')
            assert r_bd.ok
            lab_id = str(r_bd.data["node"]["id"])
            r_blk = studio.run_command(f"lab.add_block {lab_id} phrase=phrase_piano beat=0")
            assert r_blk.ok
            blk_id = str(r_blk.data["block_id"])
            for cmd in (
                f"lab.fx_add {lab_id} block_id={blk_id} kind=voicing shape=open octaves=0",
                f"lab.fx_add {lab_id} block_id={blk_id} kind=arp pattern=up rate=0.5 octaves=2",
                f"lab.fx_add {lab_id} block_id={blk_id} kind=harmonize degree=3 include_source=true",
                f"lab.fx_add {lab_id} block_id={blk_id} kind=invert diatonic=true",
                f"lab.fx_add {lab_id} block_id={blk_id} kind=retrograde",
                f"lab.fx_add {lab_id} block_id={blk_id} kind=humanize timing=0.02 vel=10",
                f"lab.fx_add {lab_id} block_id={blk_id} kind=repeat times=2",
                f"lab.fx_add {lab_id} block_id={blk_id} kind=transpose semitones=2 diatonic=0",
            ):
                assert studio.run_command(cmd).ok
            assert studio.run_command("view.lab").ok
            studio._lab_board_id = lab_id
            studio.selected_phrase_id = lab_id
            studio._lab_selected_block_id = blk_id
            studio._lab_right_tab = "fx"
            studio._lab_fx_scroll = 0
            studio._lab_pal_scroll = 0
            ui.apply(studio.notebook.build_update_messages())
            assert "lab_pal_vscroll" in studio._list_vscroll_rects
            assert "lab_fx_vscroll" in studio._list_vscroll_rects

            lpx, lpy, lpw, lph = studio._list_vscroll_rects["lab_pal_vscroll"]
            max_lp = studio._list_vscroll_meta["lab_pal_vscroll"][3]
            ui.drag((lpx + lpw * 0.5, lpy + 10.0), (lpx + lpw * 0.5, lpy + lph - 6.0), steps=6)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._lab_pal_scroll == max_lp

            lfx, lfy, lfw, lfh = studio._list_vscroll_rects["lab_fx_vscroll"]
            max_lf = studio._list_vscroll_meta["lab_fx_vscroll"][3]
            ui.drag((lfx + lfw * 0.5, lfy + 10.0), (lfx + lfw * 0.5, lfy + lfh - 6.0), steps=6)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._lab_fx_scroll == max_lf
            Path("/tmp/bug099_lab_vscrolls.png").write_bytes(ui.render_png())


def test_bug100_empty_revolver_chambers_and_dag_delete_key(tmp_path: Path) -> None:
    """BUG-100: Emptying any Revolver chamber allows 1-click creation (`+ Phrase`/`+ Voice`/`+ Take`/`+ Track`/`+ Mixer`), and Delete/Shift+Delete works in DAG Canvas with 1-step Undo."""
    with GessoStudioApp(tmp_path / "proj_bug100", enable_audio=False) as studio:
        g = studio.controller.graph
        # Render one quick guide take from phrase_piano to test cascade protection on Delete vs Shift+Delete
        r_tk = studio.controller.command_render(
            {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "engine_id": "guide_synth", "seed": 7}
        )
        tk_id = str(r_tk["node"]["id"])
        assert tk_id in g

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. DAG Canvas `Delete` key deletes leaf node cleanly + `Ctrl+Z` restores it!
            assert studio.run_command("view.canvas").ok
            studio.lineage_show_all = True
            studio.selected_entity_id = tk_id
            ui.apply(studio.notebook.build_update_messages())
            ui.key("Delete")
            ui.apply(studio.notebook.build_update_messages())
            assert tk_id not in g

            # Undo restores deleted take!
            assert studio.run_command("history.undo").ok
            assert tk_id in g

            # Selecting `phrase_piano` (which has downstream take `tk_id`): plain Delete refuses safely, Shift+Delete cascades!
            studio.selected_entity_id = "phrase_piano"
            ui.apply(studio.notebook.build_update_messages())
            ui.key("Delete")
            assert "phrase_piano" in g and tk_id in g

            ui.key("Delete", shift=True)
            ui.apply(studio.notebook.build_update_messages())
            assert "phrase_piano" not in g and tk_id not in g
            assert studio.run_command("history.undo").ok
            assert "phrase_piano" in g and tk_id in g

            # 2. Empty ALL 5 Revolver chambers (`phrase`, `voice`, `realization`, `track`, `mix_board`)!
            for kind in ("realization", "track", "mix_board", "phrase", "voice"):
                for n in list(g.nodes(kind=kind)):
                    if n.id in g:
                        studio.controller.delete_node(n.id, cascade=True)
            for kind in ("phrase", "voice", "realization", "track", "mix_board"):
                assert not g.nodes(kind=kind)

            studio.view_mode = "editor"
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/bug100_empty_revolver_chambers.png").write_bytes(ui.render_png())

            # Revolver chips are at y=65: Phrase (104+44=148), Voice (197+44=241), Take (290+38=328), Track (371+38=409), Mixer (452+38=490)
            # Clicking empty `+ Take` before Phrase/Voice exists fails gracefully without crash
            ui.click(328.0, 65.0)
            ui.apply(studio.notebook.build_update_messages())
            assert not g.nodes(kind="realization")

            # Click `+ Phrase` -> creates a new 4-bar Phrase and opens Phrase Editor
            ui.click(148.0, 65.0)
            ui.apply(studio.notebook.build_update_messages())
            assert len(g.nodes(kind="phrase")) == 1
            assert studio._focal_node() is not None and studio._focal_node().kind == "phrase"

            # Click `+ Voice` -> creates a new WASM instrument Voice and opens Voice Editor
            ui.click(241.0, 65.0)
            ui.apply(studio.notebook.build_update_messages())
            assert len(g.nodes(kind="voice")) == 1
            assert studio._focal_node() is not None and studio._focal_node().kind == "voice"
            assert studio._focal_node().payload.get("role") == "instrument"

            # Click `+ Track` -> creates a new 8-bar Track and opens Track Editor
            ui.click(409.0, 65.0)
            ui.apply(studio.notebook.build_update_messages())
            assert len(g.nodes(kind="track")) == 1
            assert studio._focal_node() is not None and studio._focal_node().kind == "track"

            # Click `+ Mixer` -> creates a new Master Mix board and opens Mixer Editor
            ui.click(490.0, 65.0)
            ui.apply(studio.notebook.build_update_messages())
            assert len(g.nodes(kind="mix_board")) == 1
            assert studio._focal_node() is not None and studio._focal_node().kind == "mix_board"

            # Click `+ Take` (now that Phrase & Voice exist!) -> renders a real Take & opens Take Editor
            ui.click(328.0, 65.0)
            ui.apply(studio.notebook.build_update_messages())
            assert len(g.nodes(kind="realization")) == 1
            assert studio._focal_node() is not None and studio._focal_node().kind == "realization"
            Path("/tmp/bug100_revolver_repopulated.png").write_bytes(ui.render_png())


def test_wrk092_clean_minimal_starter_template_and_outliner_delete_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """WRK-092: New projects use the minimal clean template (0 phrases/voices, Main Arrangement w/ Automation lane, Master Mix + FX + Studio Room send) and Left DAG Outliner click + Delete deletes cleanly."""
    projs_root = tmp_path / "projects"
    projs_root.mkdir()
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(projs_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    with GessoStudioApp(projs_root / "seed_host", enable_audio=False) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Create a brand-new project via `project.new` -> minimal clean template!
            r_new = studio.run_command('project.new "Puhdas Alku" bpm=112 key="A minor"')
            assert r_new.ok, r_new.error
            g = studio.controller.graph
            assert len(g.nodes(kind="phrase")) == 0
            assert len(g.nodes(kind="voice")) == 0
            assert len(g.nodes(kind="realization")) == 0
            tracks = g.nodes(kind="track")
            assert len(tracks) == 1 and tracks[0].id == "track_song"
            assert tracks[0].name == "Main Arrangement"
            assert [ln["lane_id"] for ln in tracks[0].payload["lanes"]] == ["lane_auto"]
            boards = g.nodes(kind="mix_board")
            assert len(boards) == 1 and boards[0].id == "mix_master"
            assert boards[0].payload["channel_ids"] == ["ch_room"]
            assert g.get(boards[0].payload["fx_chain_node_id"]).kind == "fx_chain"
            assert g.get("ch_room").name == "Studio Room (Send)"
            assert studio._focal_node() is not None and studio._focal_node().id == "track_song"

            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk092_clean_starter_project.png").write_bytes(ui.render_png())

            # 2. Create a phrase, click it in the Left `DAG` Outliner rail (staying in `editor` view!), press Delete -> deleted!
            r_ph = studio.run_command('phrase.create name="Temp Idea" bars=4')
            assert r_ph.ok
            pid = str(r_ph.data["node"]["id"])
            ui.apply(studio.notebook.build_update_messages())
            # Click first phrase row in Left DAG Outliner (`PHRASES (1)` header at y=168..192, `Temp Idea` at y=193..214)
            ui.click(100.0, 203.0)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._dag_delete_armed_id == pid
            assert studio.view_mode == "editor"
            ui.key("Delete")
            ui.apply(studio.notebook.build_update_messages())
            assert pid not in studio.controller.graph

            # 1-step Undo brings `Temp Idea` right back!
            assert studio.run_command("history.undo").ok
            assert pid in studio.controller.graph


def test_bug102_lyrics_textarea_expands_and_scrolls_cleanly(tmp_path: Path) -> None:
    """BUG-102: `lyrics_area` scales smoothly up to 220 px on tall screens, never overlaps dock controls, and scrolls cleanly."""
    with GessoStudioApp(tmp_path / "proj_bug102_lyrics", enable_audio=False) as studio:
        g = studio.controller.graph
        pid = g.nodes(kind="phrase")[0].id
        studio.focal_node_id = pid
        studio.selection_by_kind["phrase"] = pid
        from ui.commands import format_command
        lines = "\n".join(f"Rivi {i} tanssin kyynelten kans" for i in range(1, 10))
        assert studio.run_command(format_command("lyrics.set", pid, lines), toast=False).ok

        gesso = studio.gesso
        # 1. 720p viewport: compact height (88 px), zero overlap with Lyrics->Melody, wheel + ArrowDown scroll cleanly
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            r720 = wmap["lyrics_area"]["rect"]
            assert 80.0 <= r720[3] <= 110.0
            assert r720[1] + r720[3] + 40.0 <= wmap["btn_lyr_to_melody"]["rect"][1]
            # Unfocused wheel scroll + click + ArrowDown + render check
            ui.wheel(r720[0] + r720[2] * 0.5, r720[1] + r720[3] * 0.5, dy=-2.0)
            ui.click(r720[0] + 30.0, r720[1] + 12.0)
            for _ in range(5):
                ui.key("ArrowDown")
            ui.apply(studio.notebook.build_update_messages())
            assert len(ui.render_png()) > 5000

        # 2. 1080p viewport: expands generously to 220 px (~13 visible lines) with zero overlap
        with gesso.HeadlessSession(studio.notebook, 1920, 1080, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            r1080 = wmap["lyrics_area"]["rect"]
            assert r1080[3] >= 200.0
            assert r1080[1] + r1080[3] + 40.0 <= wmap["btn_lyr_to_melody"]["rect"][1]




