"""Offline tests for `SPEC-030` / `WRK-035`: Live External Project Sync & Smooth Hot-Reload."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import threading
import time

import numpy as np

from core import ProvenanceGraph
from engine.store import AudioBlobStore
from ui.gesso_app import GessoStudioApp


def _external_add_note(project_dir: Path, phrase_id: str, pitch: int, start_beat: float = 0.0) -> None:
    g = ProvenanceGraph.load_json(project_dir / "studio.json")
    ph = g.get(phrase_id)
    payload = dict(ph.payload)
    notes = list(payload.get("notes") or [])
    notes.append({"start_beat": start_beat, "dur_beats": 1.0, "pitch": pitch, "velocity": 100})
    payload["notes"] = notes
    g.update_node(phrase_id, payload)
    g.save_json(project_dir / "studio.json")


def test_external_note_and_take_sync_preserves_viewport_undo_and_audio(tmp_path: Path) -> None:
    """SPEC-030 POS-1 + NEG-1: external edit flows smoothly into open UI, live audio & Undo; local edit never self-reloads."""
    proj = tmp_path / "proj_sync"
    with GessoStudioApp(proj, enable_audio=True, start_audio_device=False) as studio:
        # NEG-1: local edit updates disk signature so sync_external_changes() is a no-op
        res = studio.run_command("note.add phrase_piano 0 1 60 96", toast=False)
        assert res.ok
        assert studio.sync_external_changes() is None

        # Customize viewport & start live melody playback
        studio.focal_node_id = "phrase_piano"
        studio.selection_by_kind["phrase"] = "phrase_piano"
        studio.pr_top_pitch = 84
        studio.pr_left_beat = 2.0
        studio.pr_px_per_beat = 64.0
        studio._start_playback(mode="melody")
        assert studio.is_playing and studio.audio is not None
        studio.audio.seek(11025)
        studio.audio.fill(256)
        ver_before = studio.controller.graph.version
        notes_before = len(studio.controller.graph.get("phrase_piano").payload["notes"])

        # External actor edits phrase_piano + writes a new audio blob & realization node
        ext_g = ProvenanceGraph.load_json(proj / "studio.json")
        ph = ext_g.get("phrase_piano")
        payload = dict(ph.payload)
        notes = list(payload["notes"])
        notes.append({"start_beat": 3.0, "dur_beats": 1.0, "pitch": 76, "velocity": 110})
        payload["notes"] = notes
        ext_g.update_node("phrase_piano", payload)

        # Also add a rendered realization with real WAV in audio/
        store = AudioBlobStore(proj / "audio")
        tone = np.zeros((44100, 2), dtype=np.float32)
        t = np.arange(44100, dtype=np.float32) / 44100.0
        tone[:, 0] = 0.25 * np.sin(2.0 * np.pi * 440.0 * t)
        tone[:, 1] = tone[:, 0]
        blob_sha, _blob_path = store.put_audio(tone, 44100)
        ext_take = ext_g.create_node(
            "realization",
            {
                "audio_sha256": blob_sha,
                "sample_rate": 44100,
                "channels": 2,
                "duration_sec": 1.0,
                "engine_id": "guide_synth",
                "model_ref": "guide_v1",
                "metrics": {},
            },
            label="External Take",
        )
        ext_g.save_json(proj / "studio.json")

        # Sync detects change, preserves viewport, updates audio in-place, and supports Undo!
        diff = studio.sync_external_changes(from_worker=True, push_ui=False)
        assert diff is not None and diff.has_changes
        assert "phrase_piano" in diff.updated
        assert ext_take.id in diff.added
        assert studio.status_message == "Synced"
        assert studio.controller.graph.version > ver_before
        assert len(studio.controller.graph.get("phrase_piano").payload["notes"]) == notes_before + 1
        assert ext_take.id in studio.controller.graph
        assert studio.controller.blob_store.has(blob_sha)

        # Viewport & focus preserved
        assert studio.focal_node_id == "phrase_piano"
        assert studio.pr_top_pitch == 84
        assert studio.pr_left_beat == 2.0
        assert studio.pr_px_per_beat == 64.0

        # Live audio stayed playing and preserved playhead (~11281 frames, not reset to 0)
        assert studio.is_playing
        assert studio.audio.position >= 11025
        assert studio._live_melody_sig is not None
        assert studio._live_melody_sig[:3] == (
            "phrase_piano",
            studio.controller.graph.get("phrase_piano").content_hash,
            round(float(studio._get_bpm()), 4),
        )

        # Second call with no further disk change is a complete no-op
        assert studio.sync_external_changes() is None

        # Undo (`Ctrl+Z`) reverts external reload cleanly!
        undo_res = studio.run_command("history.undo", toast=False)
        assert undo_res.ok and undo_res.data["changed"]
        assert len(studio.controller.graph.get("phrase_piano").payload["notes"]) == notes_before
        assert ext_take.id not in studio.controller.graph


def test_drag_deferral_and_partial_write_safety(tmp_path: Path) -> None:
    """SPEC-030 NEG-2: active mouse drag defers reload; truncated JSON never crashes or corrupts state."""
    proj = tmp_path / "proj_defer"
    with GessoStudioApp(proj, enable_audio=False) as studio:
        orig_count = len(studio.controller.graph.get("phrase_piano").payload["notes"])

        # 1. Active drag defers external reload
        studio._pr_drag = {"kind": "move", "idx": 0}
        _external_add_note(proj, "phrase_piano", pitch=72, start_beat=1.0)
        assert studio.sync_external_changes() is None
        assert len(studio.controller.graph.get("phrase_piano").payload["notes"]) == orig_count

        # Release drag -> next sync picks it up immediately
        studio._pr_drag = None
        diff = studio.sync_external_changes()
        assert diff is not None and "phrase_piano" in diff.updated
        assert len(studio.controller.graph.get("phrase_piano").payload["notes"]) == orig_count + 1

        # 2. Local render busy also defers reload
        studio.render_busy = True
        _external_add_note(proj, "phrase_piano", pitch=74, start_beat=2.0)
        assert studio.sync_external_changes() is None
        studio.render_busy = False
        diff2 = studio.sync_external_changes()
        assert diff2 is not None and len(studio.controller.graph.get("phrase_piano").payload["notes"]) == orig_count + 2

        # 3. Partial / truncated JSON on disk must not crash or corrupt graph, and must recover once valid!
        valid_bytes = (proj / "studio.json").read_bytes()
        (proj / "studio.json").write_text("{ truncated json ...", encoding="utf-8")
        assert studio.sync_external_changes() is None
        assert len(studio.controller.graph.get("phrase_piano").payload["notes"]) == orig_count + 2

        # External writer completes valid JSON with another note -> cleanly recovered
        (proj / "studio.json").write_bytes(valid_bytes)
        _external_add_note(proj, "phrase_piano", pitch=77, start_beat=3.0)
        diff3 = studio.sync_external_changes()
        assert diff3 is not None
        assert len(studio.controller.graph.get("phrase_piano").payload["notes"]) == orig_count + 3


def test_deleted_focal_node_and_selection_pruning(tmp_path: Path) -> None:
    """SPEC-030 NEG-3: deleted focal node and out-of-range note/clip selections prune cleanly without crash."""
    proj = tmp_path / "proj_prune"
    with GessoStudioApp(proj, enable_audio=False) as studio:
        # Create an extra phrase, focus it, and select out-of-range note indices
        res = studio.run_command('phrase.create "Temp Phrase" bars=2', toast=False)
        assert res.ok
        temp_id = res.data["node"]["id"]
        studio.focal_node_id = temp_id
        studio.selection_by_kind["phrase"] = temp_id
        studio.selected_note_indices = {0, 99}
        studio._context_menu = {"node_id": temp_id}

        # Externally delete temp_id and shrink phrase_piano to 1 note
        ext_g = ProvenanceGraph.load_json(proj / "studio.json")
        ext_g.delete_node(temp_id)
        ph = ext_g.get("phrase_piano")
        payload = dict(ph.payload)
        payload["notes"] = [{"start_beat": 0.0, "dur_beats": 1.0, "pitch": 64, "velocity": 90}]
        ext_g.update_node("phrase_piano", payload)
        ext_g.save_json(proj / "studio.json")

        diff = studio.sync_external_changes()
        assert diff is not None and temp_id in diff.removed
        assert studio.focal_node_id != temp_id
        assert studio.focal_node_id in studio.controller.graph
        assert studio._context_menu is None
        assert studio.selected_note_indices <= {0}


def test_external_track_and_mixer_sync_updates_live_track_playback_and_headless_frame(tmp_path: Path) -> None:
    """SPEC-030 POS-2: external mixer/track edits live-sync Track playback & render cleanly via Gesso HeadlessSession."""
    proj = tmp_path / "proj_track_sync"
    with GessoStudioApp(proj, enable_audio=True, start_audio_device=False) as studio:
        # Render a fast guide take and create a track + mixer board
        r1 = studio.run_command("render.run phrase_piano voice_piano engine=guide_synth", toast=False)
        assert r1.ok
        take_id = r1.data["node"]["id"]
        r2 = studio.run_command('track.create "Main Song" bars=4', toast=False)
        assert r2.ok
        track_id = r2.data["node"]["id"]
        r3 = studio.run_command(f"track.add_clip {track_id} {take_id} beat=0 channel=piano", toast=False)
        assert r3.ok

        # Start live Track playback
        studio.focal_node_id = track_id
        studio.selection_by_kind["track"] = track_id
        studio._start_playback(mode="track")
        assert studio.is_playing and studio.audio is not None
        studio.audio.seek(4000)
        studio.audio.fill(256)

        # Externally change BPM + add a second clip on beat 4 and save
        ext_g = ProvenanceGraph.load_json(proj / "studio.json")
        bpm_node = ext_g.get_tag_node("project.bpm")
        assert bpm_node is not None
        ext_g.update_node(bpm_node.id, {"value": Decimal("108"), "unit": "bpm"})
        tr = ext_g.get(track_id)
        tr_payload = dict(tr.payload)
        clips = list(tr_payload.get("clips") or [])
        clips.append(
            {
                "id": "clip_ext_2",
                "source_node_id": take_id,
                "start_beat": 4.0,
                "channel": "piano",
                "lane_id": clips[0]["lane_id"],
                "gain_db": -2.0,
            }
        )
        tr_payload["clips"] = clips
        ext_g.update_node(track_id, tr_payload)
        ext_g.save_json(proj / "studio.json")

        # Also test explicit `project.reload` command!
        reload_res = studio.run_command("project.reload", toast=False)
        assert reload_res.ok and reload_res.data["changed"] is True
        assert studio.status_message == "Synced"
        assert abs(studio._get_bpm() - 108.0) < 1e-6
        assert len(studio.controller.graph.get(track_id).payload["clips"]) == 2
        assert studio.is_playing
        assert studio._live_track_sig is not None and abs(studio._live_track_sig[2] - 108.0) < 1e-4

        # Verify HeadlessSession renders the synced graph cleanly with zero error
        with studio.gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n") and len(png) > 1000


def test_background_watcher_thread_auto_syncs_external_edits(tmp_path: Path) -> None:
    """Verify the live `_meter_push_loop` background thread detects and applies external edits smoothly."""
    proj = tmp_path / "proj_bg_watch"
    with GessoStudioApp(
        proj,
        enable_audio=False,
        auto_sync_external=True,
        external_sync_interval_sec=0.05,
    ) as studio:
        # Start the background loop directly (without opening a Wayland window)
        studio._meter_thread = threading.Thread(target=studio._meter_push_loop, daemon=True)
        studio._meter_thread.start()

        orig_count = len(studio.controller.graph.get("phrase_piano").payload["notes"])
        _external_add_note(proj, "phrase_piano", pitch=79, start_beat=2.0)

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with studio.controller._lock:
                if len(studio.controller.graph.get("phrase_piano").payload["notes"]) == orig_count + 1:
                    break
            time.sleep(0.03)

        with studio.controller._lock:
            assert len(studio.controller.graph.get("phrase_piano").payload["notes"]) == orig_count + 1
            assert studio.status_message == "Synced"


def test_local_save_race_guard_never_overwrites_fresh_local_edit(tmp_path: Path) -> None:
    """SPEC-030 Invariant 2: if a local `_save()` lands while an external file is being parsed, discard stale parse."""
    proj = tmp_path / "proj_race"
    with GessoStudioApp(proj, enable_audio=False) as studio:
        _external_add_note(proj, "phrase_piano", pitch=81, start_beat=0.0)
        orig_from_dict = ProvenanceGraph.from_dict

        def _racy_from_dict(data, *, registry=None):
            parsed = orig_from_dict(data, registry=registry)
            # Simulate a concurrent local edit finishing `_save()` before commit acquires `_lock`
            studio.controller.update_node(
                "bpm",
                {"payload": {"value": Decimal("133"), "unit": "bpm"}},
            )
            return parsed

        # Monkeypatch temporarily on ProvenanceGraph.from_dict
        ProvenanceGraph.from_dict = classmethod(lambda cls, data, registry=None: _racy_from_dict(data, registry=registry))  # type: ignore[assignment]
        try:
            diff = studio.controller.sync_from_disk_if_changed()
            assert diff is None
            # Local BPM edit survived intact (not clobbered back to 120!)
            assert float(studio.controller.graph.get("bpm").as_decimal()) == 133.0
        finally:
            ProvenanceGraph.from_dict = orig_from_dict  # type: ignore[assignment]
