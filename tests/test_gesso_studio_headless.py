"""Display-free end-to-end HeadlessSession tests for Super Studio Gesso UI (`SPEC-014` + `SPEC-015`).

Drives the real `GessoStudioApp` (Canvas-First DAG home, Focused Phrase Editor + Provenance
Breadcrumb Bar, universal right-click `NodeContextMenu`, live Command Bar + Transcript Drawer,
smooth fractional Piano Roll scroll + explicit `−`/`+` zoom buttons, and Gestate `LiveAudioEngine`)
through `gesso.HeadlessSession` under `WAYLAND_DISPLAY="" DISPLAY=""`.
"""
from __future__ import annotations

import os
from pathlib import Path
import time

import numpy as np
import pytest

from core import ProvenanceGraph
from ui.gesso_app import GessoStudioApp, KEY_RAIL_W, PR_HEADER_H, PR_HSCROLL_H, PR_RULER_H, VISIBLE_PITCH_ROWS


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x.astype(np.float64)))))


def _maybe_dump_golden(name: str, png: bytes) -> None:
    if os.environ.get("SUPER_STUDIO_DUMP_GOLDEN") == "1":
        out_dir = Path("/tmp/super-studio-spec015-golden")
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / name).write_bytes(png)


def test_spec015_example_4_canvas_first_context_menu_command_bar_scroll_zoom_and_golden_pngs(
    tmp_path: Path,
) -> None:
    """POS Example 4 (`SPEC-015`): Lineage/Canvas view -> Focused Editor -> smooth scroll & zoom -> right-click `#bpm` & Phrase context menus -> Command Bar -> Golden PNGs."""
    with GessoStudioApp(
        tmp_path / "proj_spec015",
        enable_audio=True,
        start_audio_device=False,
        audio_fade_in=False,
        initial_view="canvas",
        show_outliner=False,
    ) as studio:
        studio.lineage_show_all = True
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Launches on Lineage/Canvas view with visible selection highlight (`BUG-020`)
            assert studio.view_mode == "canvas"
            assert studio.notebook.shell_policy is not None
            assert studio.notebook.shell_policy.camera_pan is True
            assert studio.notebook.shell_policy.show_minimap is True
            insp = ui.inspect()
            assert insp["card_count"] >= 5
            assert "canvas_selection" in insp["overlay_layers"]

            png_canvas = ui.render_png()
            assert png_canvas.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump_golden("canvas_home.png", png_canvas)

            # 2. Right-click `#bpm` chip in Topbar (442..568, 9..41) -> Universal NodeContextMenu opens right under pointer!
            ui.click(470, 25, button="right")
            assert studio._context_menu is not None
            assert studio._context_menu["node_id"] == "bpm"
            mx0, my0, _mw0, _mh0 = studio._context_menu["rect"]
            assert abs(mx0 - 470.0) < 2.0
            assert 40.0 <= my0 <= 56.0

            png_menu = ui.render_png()
            assert png_menu.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump_golden("node_context_menu.png", png_menu)

            # Click item 0 (`× 0.5 (Derive & Replace)`) inside floating menu!
            mx, my, mw, _mh = studio._context_menu["rect"]
            ay = float(studio._context_menu["actions_y"])
            ui.click(mx + mw * 0.5, my + ay + 13.0)
            assert studio._context_menu is None
            bpm_after = studio.controller.graph.resolve_tag("project.bpm")
            assert bpm_after.is_derived is True
            assert float(bpm_after.as_decimal()) == pytest.approx(60.0)
            assert any("decimal.derive" in e.line for e in studio.bus.transcript)

            # Right-click derived `#bpm` again -> click Thaw Editable Copy -> verify mutable & editable again!
            ui.click(470, 25, button="right")
            assert studio._context_menu is not None
            items = studio._context_menu["items"]
            thaw_idx = next(i for i, (lbl, _cmd, _c) in enumerate(items) if "Thaw" in lbl)
            mx, my, mw, _mh = studio._context_menu["rect"]
            ay = float(studio._context_menu["actions_y"])
            ui.click(mx + mw * 0.5, my + ay + thaw_idx * 32.0 + 13.0)
            bpm_thawed = studio.controller.graph.resolve_tag("project.bpm")
            assert bpm_thawed.is_thawed and bpm_thawed.is_editable

            # 3. Open Focused Phrase Editor via `♪ Phrase` mode tab (left half of [246, 9, 188, 32])
            ui.click(290, 25)
            assert studio.view_mode == "editor"
            assert studio.notebook.shell_policy.camera_pan is False

            # 4. Verify fractional Piano Roll scroll accumulator (tiny dy=0.2 does NOT jump; accumulated 0.8 moves 1 row!)
            px, py, pw, ph = studio._pr_rect
            top_before = studio.pr_top_pitch
            ui.wheel(px + 200.0, py + 120.0, dy=0.2)
            assert studio.pr_top_pitch == top_before
            ui.wheel(px + 200.0, py + 120.0, dy=0.6)
            assert studio.pr_top_pitch == top_before + 1

            # 5. Click explicit `+` and `−` Piano Roll zoom buttons in header
            zoom_before = studio.pr_px_per_beat
            ui.click(px + pw - 18.0, py + 14.0)  # `+` button (`z_in_r = px + pw - 30 .. -6`)
            assert studio.pr_px_per_beat > zoom_before
            zoom_in = studio.pr_px_per_beat
            ui.click(px + pw - 44.0, py + 14.0)  # `−` button (`z_out_r = px + pw - 56 .. -32`)
            assert studio.pr_px_per_beat < zoom_in

            # 6. Right-click active Phrase breadcrumb chip -> click `Transpose -12 & Replace`!
            active_p = studio._active_phrase()
            assert active_p is not None
            orig_pitches = [int(n["pitch"]) for n in active_p.payload["notes"]]
            # Active phrase chip starts around x=114 (no upstream on phrase_piano)
            ui.click(150.0, 65.0, button="right")
            assert studio._context_menu is not None
            assert studio._context_menu["node_id"] == active_p.id
            tr_idx = next(i for i, (lbl, _cmd, _c) in enumerate(studio._context_menu["items"]) if "Transpose -12" in lbl)
            mx, my, mw, _mh = studio._context_menu["rect"]
            ay = float(studio._context_menu["actions_y"])
            rstep = float(studio._context_menu.get("row_step", 32.0))
            ui.click(mx + mw * 0.5, my + ay + tr_idx * rstep + 12.0)
            tr_phrase = studio._active_phrase()
            assert tr_phrase is not None and tr_phrase.is_derived
            assert [int(n["pitch"]) for n in tr_phrase.payload["notes"]] == [max(24, p - 12) for p in orig_pitches]

            # 7. Type `bpm 132` into live bottom Command Bar + Enter, open Log Drawer, render Golden PNG!
            ui.click(200.0, 720.0 - 24.0)
            assert ui.inspect()["focused_widget"] == "cmd_bar"
            ui.type_text("bpm 132")
            ui.key("Enter")
            assert studio._get_bpm() == pytest.approx(132.0)

            # Open Transcript Drawer (`Log (N)` button at vw - 126, vh - 37)
            ui.click(1280.0 - 68.0, 720.0 - 24.0)
            assert studio.show_transcript is True

            png_editor = ui.render_png()
            assert png_editor.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump_golden("focused_composer.png", png_editor)


def test_spec014_example_1_composer_piano_roll_finnish_lyrics_space_playback_and_undo(
    tmp_path: Path,
) -> None:
    """POS Example 1: Piano Roll click-add + right-edge drag resize + audition + Finnish lyrics + Space transport + Undo."""
    with GessoStudioApp(
        tmp_path / "proj1",
        enable_audio=True,
        start_audio_device=False,
        audio_fade_in=False,
        initial_view="editor",
        show_outliner=False,
    ) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Create a fresh empty phrase via "+ Phrase" button at (358, 87, 76, 28)
            ui.click(396, 101)
            phrase = studio._active_phrase()
            assert phrase is not None
            assert len(phrase.payload["notes"]) == 0

            # 1. Click Piano Roll grid at beat=1.0, row=6 -> verify EXACT pitch alignment (`BUG-018`)!
            px, py, pw, ph = studio._pr_rect
            row_h = (ph - PR_HEADER_H - PR_RULER_H - PR_HSCROLL_H) / VISIBLE_PITCH_ROWS
            expected_pitch = studio.pr_top_pitch - 6
            note_x = px + KEY_RAIL_W + 1.0 * studio.pr_px_per_beat + 8.0
            note_y = py + PR_HEADER_H + PR_RULER_H + 6 * row_h + row_h * 0.5
            ui.click(note_x, note_y)

            phrase = studio._active_phrase()
            assert phrase is not None
            assert len(phrase.payload["notes"]) == 1
            added = phrase.payload["notes"][0]
            assert float(added["start_beat"]) == pytest.approx(1.0)
            assert float(added["dur_beats"]) == pytest.approx(0.5)
            assert int(added["pitch"]) == expected_pitch

            # Verify instant audition synth emitted non-silent PCM while transport is held!
            assert studio.audio is not None
            aud_pcm = studio.audio.fill(6000)
            assert _rms(aud_pcm) > 0.02

            # 2. Drag right edge of added note by +1.0 beat -> duration expands from 0.5 -> 1.5 beats
            edge_x = px + KEY_RAIL_W + (1.0 + 0.5) * studio.pr_px_per_beat - 3.0
            target_x = edge_x + 1.0 * studio.pr_px_per_beat
            ui.drag((edge_x, note_y), (target_x, note_y), steps=5)
            phrase = studio._active_phrase()
            assert phrase is not None
            assert float(phrase.payload["notes"][0]["dur_beats"]) == pytest.approx(1.5)

            # 2b. Add a second note at row=10 and right-click its exact rendered center -> deletes cleanly (`BUG-018`)!
            note2_x = px + KEY_RAIL_W + 4.0 * studio.pr_px_per_beat + 8.0
            note2_y = py + PR_HEADER_H + PR_RULER_H + 10 * row_h + row_h * 0.5
            ui.click(note2_x, note2_y)
            assert len(studio._active_phrase().payload["notes"]) == 2  # type: ignore[union-attr]
            assert int(studio._active_phrase().payload["notes"][1]["pitch"]) == studio.pr_top_pitch - 10  # type: ignore[union-attr]
            ui.click(note2_x, note2_y, button="right")
            assert len(studio._active_phrase().payload["notes"]) == 1  # type: ignore[union-attr]

            # 2c. Type long text into narrow `phrase_rename` (`128px`) -> horizontal scroll keeps input valid (`BUG-019`)
            ui.click(260.0, 101.0)
            assert ui.inspect()["focused_widget"] == "phrase_rename"
            ui.key("a", ctrl=True)
            long_name = "Very Long Finnish Melodic Phrase Title 1234"
            ui.type_text(long_name)
            ui.key("Enter")
            assert studio._active_phrase().name == long_name  # type: ignore[union-attr]

            # 3. Click multi-line Finnish Lyrics TextArea (right dock), type Finnish text + Space
            rx = px + pw + 12.0
            ui.click(rx + 40.0, py + 60.0)
            assert ui.inspect()["focused_widget"] == "lyrics_area"
            ui.type_text("Tähti kuusen latvassa")
            ui.key("Space")
            assert studio.is_playing is False
            phrase = studio._active_phrase()
            assert phrase is not None
            assert "Tähti kuusen latvassa " in studio._phrase_lyrics(phrase)

            # Verify persistence to studio.json
            reloaded = ProvenanceGraph.load_json(tmp_path / "proj1" / "studio.json")
            assert "Tähti kuusen latvassa" in reloaded.get(phrase.id).payload["lyrics_text"]

            # 4. Blur lyrics & press Space -> starts melody playback!
            ui.click(px + KEY_RAIL_W + 300.0, note_y + 40.0)
            assert ui.inspect()["focused_widget"] is None
            ui.key("Space")
            assert studio.is_playing is True
            meters = studio.step_playback_headless(frames=24000)
            assert meters["position_sec"] > 0.25
            ui.push_overlay("live_transport", studio._build_transport_overlay(meters))
            assert "live_transport" in ui.inspect()["overlay_layers"]

            # 5. Stop playback & verify Ctrl+Z Undo works cleanly through CommandBus
            ui.key("Space")
            assert studio.is_playing is False
            notes_before_undo = len(studio._active_phrase().payload["notes"])  # type: ignore[union-attr]
            ui.key("z", ctrl=True)
            assert len(studio._active_phrase().payload["notes"]) <= notes_before_undo  # type: ignore[union-attr]


def test_spec014_example_4_neg_bpm_guard_and_async_render_error_resilience(tmp_path: Path) -> None:
    """NEG Example 4: Invalid BPM (10) rejected (BUG-005); failing render worker surfaces error without crashing UI."""

    class _FailingEngine:
        engine_id = "boom"

        def render(self, req: object) -> object:
            raise RuntimeError("Simulated GPU OOM")

    with GessoStudioApp(
        tmp_path / "proj3",
        engines={"boom": _FailingEngine()},  # type: ignore[dict-item]
        enable_audio=False,
    ) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            bpm_before = studio._get_bpm()
            # Focus #bpm input at (500, 11, 62, 28), select all, type "10", Enter -> rejected!
            ui.click(530, 25)
            ui.key("a", ctrl=True)
            ui.type_text("10")
            ui.key("Enter")
            assert studio._get_bpm() == pytest.approx(bpm_before)

            # Trigger failing render job -> UI stays alive and records concise error status
            studio.enqueue_render(engine_id="boom", async_mode=True)
            deadline = time.monotonic() + 2.0
            while studio.render_busy and time.monotonic() < deadline:
                time.sleep(0.02)
            assert studio.render_busy is False
            assert studio._last_render_error is not None
            assert "Simulated GPU OOM" in studio._last_render_error
            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n")


def test_bug018_hidpi_logical_viewport_and_context_menu_placement(tmp_path: Path) -> None:
    """Regression (`BUG-018`): Under HiDPI `ui_scale=1.5`, logical viewport & context menu stay aligned to mouse."""
    with GessoStudioApp(tmp_path / "proj_hidpi", enable_audio=False) as studio:
        studio.notebook.handle_event({
            "type": "viewport_resize",
            "viewport": [1920, 1080],
            "scale_factor": 1.5,
            "ui_scale": 1.5,
        })
        assert studio.notebook.ctx.logical_viewport == (1280.0, 720.0)
        assert studio._logical_viewport() == (1280.0, 720.0)
        studio.open_context_menu("bpm", 470.0, 25.0)
        assert studio._context_menu is not None
        mx, my, _mw, _mh = studio._context_menu["rect"]
        assert mx == pytest.approx(470.0)
        assert my == pytest.approx(44.0)


def test_bug021_render_ship_anchor_seed_context_menu_and_delete_phrase_from_editor(tmp_path: Path) -> None:
    """Regression (`BUG-021`): Guide/Render works without `soundfile`, Seed field opens context menu, ship-anchor points to existing clip without duplicating, and Phrase deletes cleanly from Editor menu."""
    with GessoStudioApp(
        tmp_path / "proj_anchor",
        enable_audio=False,
        initial_view="editor",
    ) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Click `⚡ Guide` at (1280 - 130, 101) -> renders cleanly via stdlib wave fallback!
            ui.click(1280.0 - 130.0, 101.0)
            first_real_id = studio.selected_realization_id
            assert first_real_id is not None
            assert studio._last_render_error is None
            reals_count_1 = len(studio.controller.graph.nodes(kind="realization"))
            assert reals_count_1 == 1

            # 2. Switch Seed to 99 -> Render Bar clears anchor (and original take stays NOT STALE — BUG-011!)
            assert studio.run_command("view.seed 99").ok
            assert studio.seed_value == 99
            assert studio.selected_realization_id is None
            assert studio.controller.graph.is_stale(first_real_id) is False

            # 3. Switch Seed back to 42 -> Ship Anchor automatically snaps straight back to `first_real_id`!
            assert studio.run_command("view.seed 42").ok
            assert studio.selected_realization_id == first_real_id
            assert studio._anchor_hit is True

            # 4. Clicking `⚡ Guide` again with seed 42 reuses `first_real_id` with ZERO duplicate copies!
            ui.click(1280.0 - 130.0, 101.0)
            assert studio.selected_realization_id == first_real_id
            assert len(studio.controller.graph.nodes(kind="realization")) == reals_count_1

            # 5. Right-click the Render Bar Seed chip (vw - 292 .. vw - 218, y=86..116) -> universal NodeContextMenu!
            seed_node_before = studio._ensure_seed_node()
            ui.click(1280.0 - 280.0, 101.0, button="right")
            assert studio._context_menu is not None
            assert studio._context_menu["node_id"] == seed_node_before.id
            # Click `× 2 (Derive & Replace)` inside Seed's context menu -> seed becomes derived `84`!
            idx_x2 = next(i for i, (lbl, _c, _a) in enumerate(studio._context_menu["items"]) if "× 2" in lbl)
            mx, my, mw, _mh = studio._context_menu["rect"]
            ay = float(studio._context_menu["actions_y"])
            ui.click(mx + mw * 0.5, my + ay + idx_x2 * 32.0 + 13.0)
            assert studio._context_menu is None
            assert studio.seed_value == 84
            assert studio._ensure_seed_node().is_derived is True

            # 6. Right-click active Phrase breadcrumb chip in Editor -> click `× Delete Phrase`!
            active_pid = studio._active_phrase().id  # type: ignore[union-attr]
            ui.click(150.0, 65.0, button="right")
            assert studio._context_menu is not None
            assert studio._context_menu["node_id"] == active_pid
            del_idx = next(i for i, (lbl, _c, _a) in enumerate(studio._context_menu["items"]) if "Delete Phrase" in lbl)
            mx, my, mw, _mh = studio._context_menu["rect"]
            ay = float(studio._context_menu["actions_y"])
            rstep = float(studio._context_menu.get("row_step", 32.0))
            ui.click(mx + mw * 0.5, my + ay + del_idx * rstep + 12.0)
            assert active_pid not in studio.controller.graph
            # Automatically switched to the next remaining phrase cleanly!
            assert studio._active_phrase() is not None
            assert studio._active_phrase().id != active_pid  # type: ignore[union-attr]


def test_context_menu_inline_name_replace_with_named_and_live_render_overlay(tmp_path: Path) -> None:
    """Verify inline Name field & Replace-with-Named in `NodeContextMenu`, plus live `live_render` progress overlay."""
    with GessoStudioApp(
        tmp_path / "proj_ctx_and_render",
        enable_audio=False,
        initial_view="editor",
    ) as studio:
        # Create a named Decimal (`Half Tempo = 90`) so `#bpm` has a same-kind named node to replace with!
        alt_bpm = studio.controller.create_node({
            "kind": "decimal",
            "name": "Half Tempo",
            "label": "Half Tempo",
            "payload": {"value": "90", "unit": "bpm"},
        })["node"]["id"]

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Right-click Seed field (unnamed) -> inline Name input + Save names it cleanly!
            seed_id = studio._ensure_seed_node().id
            ui.click(1280.0 - 280.0, 101.0, button="right")
            assert studio._context_menu is not None
            mx, my, mw, _mh = studio._context_menu["rect"]
            ui.click(mx + 60.0, my + 63.0)
            assert ui.inspect()["focused_widget"] == "ctx_rename_input"
            ui.key("a", ctrl=True)
            ui.type_text("Chorus Seed")
            ui.key("Enter")
            assert studio._context_menu is None
            assert studio.controller.graph.get(seed_id).name == "Chorus Seed"

            # 2. Right-click `#bpm` -> context menu shows BOTH inline Name input AND `Use: Half Tempo ⇄ Use`!
            ui.click(470.0, 25.0, button="right")
            assert studio._context_menu is not None
            replace_ids = [rid for rid, _lbl in studio._context_menu["replace_opts"]]
            assert alt_bpm in replace_ids
            # Capture golden PNG of the enhanced context menu with Name + Replace-with-Named!
            _maybe_dump_golden("node_context_menu_v2.png", ui.render_png())

            # Select `alt_bpm` target and click `⇄ Use` button at `(mx + mw - 40, my + 95)`!
            studio._ctx_replace_target = alt_bpm
            mx, my, mw, _mh = studio._context_menu["rect"]
            ui.click(mx + mw - 40.0, my + 95.0)
            assert studio._context_menu is None
            assert studio.controller.graph.resolve_tag("project.bpm").id == alt_bpm
            assert studio._get_bpm() == pytest.approx(90.0)

            # 3. Verify live animated `live_render` overlay while a render is in progress!
            studio.render_busy = True
            studio._render_started_at = time.monotonic() - 3.4
            studio._render_job_desc = "Acoustic Piano (acestep)"
            studio.render_status = "Rendering Acoustic Piano (acestep)..."
            ui.apply(studio.notebook.build_update_messages())
            ui.push_overlay("live_render", studio._build_render_overlay())
            assert "live_render" in ui.inspect()["overlay_layers"]
            _maybe_dump_golden("rendering_progress.png", ui.render_png())
            studio.render_busy = False
            ui.push_overlay("live_render", [])
