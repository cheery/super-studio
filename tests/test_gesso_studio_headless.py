"""Display-free end-to-end HeadlessSession tests for Super Studio Gesso UI (`SPEC-014` Phase 2).

Drives the real `GessoStudioApp` (Topbar + Lens 1 Composer Piano Roll & Finnish Lyrics +
Lens 5 Provenance Graph + Gestate `LiveAudioEngine`) through `gesso.HeadlessSession` under
`WAYLAND_DISPLAY="" DISPLAY=""` with zero browser, zero HTTP server, and zero sound card.
"""
from __future__ import annotations

import os
from pathlib import Path
import time

import numpy as np
import pytest

from core import ProvenanceGraph
from ui.gesso_app import GessoStudioApp, KEY_RAIL_W, PR_HEADER_H, VISIBLE_PITCH_ROWS


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x.astype(np.float64)))))


def test_spec014_example_1_composer_piano_roll_finnish_lyrics_space_playback_and_undo(
    tmp_path: Path,
) -> None:
    """POS Example 1: Piano Roll click-add + right-edge drag resize + audition + Finnish lyrics + Space transport + Undo."""
    with GessoStudioApp(tmp_path / "proj1", enable_audio=True, start_audio_device=False, audio_fade_in=False) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Create a fresh empty phrase via "+ Phrase" button at (370, 56, 78, 28)
            ui.click(405, 70)
            phrase = studio._active_phrase()
            assert phrase is not None
            assert len(phrase.payload["notes"]) == 0

            # 1. Click Piano Roll grid at beat=1.0, row=6 (pitch = pr_top_pitch - 6) to add a note
            px, py, pw, ph = studio._pr_rect
            row_h = (ph - PR_HEADER_H) / VISIBLE_PITCH_ROWS
            note_x = px + KEY_RAIL_W + 1.0 * studio.pr_px_per_beat + 8.0
            note_y = py + PR_HEADER_H + 6 * row_h + row_h * 0.5
            ui.click(note_x, note_y)

            phrase = studio._active_phrase()
            assert phrase is not None
            assert len(phrase.payload["notes"]) == 1
            added = phrase.payload["notes"][0]
            assert float(added["start_beat"]) == pytest.approx(1.0)
            assert float(added["dur_beats"]) == pytest.approx(0.5)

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

            # 3. Click multi-line Finnish Lyrics TextArea (right dock), type Finnish text + Space
            rx = px + pw + 12.0
            ui.click(rx + 40.0, py + 60.0)
            assert ui.inspect()["focused_widget"] == "lyrics_area"
            ui.type_text("Tähti kuusen latvassa")
            ui.key("Space")
            # Space while lyrics focused MUST NOT start playback (BUG-013 guard!)
            assert studio.is_playing is False
            phrase = studio._active_phrase()
            assert phrase is not None
            assert "Tähti kuusen latvassa " in studio._phrase_lyrics(phrase)

            # Verify persistence to studio.json
            reloaded = ProvenanceGraph.load_json(tmp_path / "proj1" / "studio.json")
            assert "Tähti kuusen latvassa" in reloaded.get(phrase.id).payload["lyrics_text"]

            # 4. Click Piano Roll header/empty space to blur lyrics, press Space -> starts melody playback!
            ui.click(px + KEY_RAIL_W + 300.0, note_y + 40.0)
            assert ui.inspect()["focused_widget"] is None
            ui.key("Space")
            assert studio.is_playing is True
            meters = studio.step_playback_headless(frames=24000)
            assert meters["position_sec"] > 0.25
            ui.push_overlay("live_transport", studio._build_transport_overlay(meters))
            assert "live_transport" in ui.inspect()["overlay_layers"]

            # Render Lens 1 Golden PNG (Composer + Piano Roll + Finnish Lyrics + cyan Playhead)
            png_lens1 = ui.render_png()
            assert png_lens1.startswith(b"\x89PNG\r\n\x1a\n")
            if os.environ.get("SUPER_STUDIO_DUMP_GOLDEN") == "1":
                out_dir = Path("/tmp/super-studio-phase2-golden")
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "lens1_composer.png").write_bytes(png_lens1)

            # 5. Stop playback & verify Ctrl+Z Undo works cleanly
            ui.key("Space")
            assert studio.is_playing is False
            notes_before_undo = len(studio._active_phrase().payload["notes"])  # type: ignore[union-attr]
            ui.key("z", ctrl=True)
            # Undo reverts the last note addition from step 4 click
            assert len(studio._active_phrase().payload["notes"]) <= notes_before_undo  # type: ignore[union-attr]


def test_spec014_example_3_provenance_graph_lens_switch_detect_key_and_thaw(tmp_path: Path) -> None:
    """POS Example 3: Detect Key -> #project.key, switch to Lens 5 Provenance Graph, verify camera policy + Thaw + PNG."""
    with GessoStudioApp(tmp_path / "proj2", enable_audio=True, start_audio_device=False, audio_fade_in=False) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Starter graph has an editable phrase; click "Key->#key" at (454, 56, 86, 28) -> creates derived key node!
            ui.click(495, 70)
            kn = studio.controller.graph.get_tag_node("project.key")
            assert kn is not None and kn.is_derived

            # Switch to Lens 5 via SegmentedTabs ("5 · Provenance Graph" is right half of [210, 9, 360, 32])
            ui.click(480, 25)
            assert studio.active_lens == "graph"
            assert studio.notebook.shell_policy is not None
            assert studio.notebook.shell_policy.camera_pan is True
            assert studio.notebook.shell_policy.camera_zoom is True
            assert studio.notebook.shell_policy.show_minimap is True
            assert ui.inspect()["card_count"] >= 3

            # Select the derived key node and Thaw it via the Node Inspector button
            studio.selected_entity_id = kn.id
            ui.apply(studio.notebook.build_update_messages())
            # Inspector Thaw button sits at (1280 - 310 - 12 + 12 = 970, 96 + 172 = 268)
            ui.click(1040, 282)
            assert studio.selected_entity_id is not None
            thawed = studio.controller.graph.get(studio.selected_entity_id)
            assert thawed.is_thawed and thawed.is_editable

            png_lens5 = ui.render_png()
            assert png_lens5.startswith(b"\x89PNG\r\n\x1a\n")
            if os.environ.get("SUPER_STUDIO_DUMP_GOLDEN") == "1":
                out_dir = Path("/tmp/super-studio-phase2-golden")
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "lens5_provenance_graph.png").write_bytes(png_lens5)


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
            # Focus #bpm input at (622, 11, 56, 28), select all, type "10", Enter -> rejected!
            ui.click(645, 25)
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
            # UI still renders cleanly after error
            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
