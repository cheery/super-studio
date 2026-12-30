"""Tests for `WRK-122`: Slim Upper-Ribbon Clip Tails & Click-Through Track Cursor Placement Underneath Tails."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np

from engine.audio_io import write_audio_file
from ui.gesso_app import GessoStudioApp


def _render(studio: GessoStudioApp, ui: Any) -> dict[str, Any]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return msgs[-1]["doc"]


def test_wrk122_slim_tail_ribbon_allows_cursor_click_underneath_and_keeps_ribbon_clickable(tmp_path: Path) -> None:
    """Clicking below a clip's slim upper reverb tail places `_tr_cursor_beat`; clicking the ribbon or core selects the clip."""
    with GessoStudioApp(tmp_path / "proj_wrk122", clean_starter=False, enable_audio=False) as studio:
        tr = studio._active_track()
        assert tr is not None
        g = studio.controller.graph

        # Create a real realization node with 4.0s core (8 beats @ 120 BPM) + 2.5s reverb tail (5 beats -> beats 8..13)
        sr = 48000
        n_f = int(6.5 * sr)
        t = np.linspace(0.0, 6.5, n_f, dtype=np.float32)
        env = np.where(t < 4.0, 0.35, 0.35 * np.exp(-(t - 4.0) * 1.4)).astype(np.float32)
        sig = (np.sin(2.0 * np.pi * 220.0 * t) * env).astype(np.float32)
        stereo = np.stack([sig, sig], axis=-1)
        sha, _wav_p = studio.controller.runner.blob_store.put_audio(stereo, sr)
        rel = g.create_node(
            "realization",
            {
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal("6.5"),
                "core_duration_sec": Decimal("4.0"),
                "lead_in_sec": Decimal("0"),
                "tail_sec": Decimal("2.5"),
            },
            name="Lush Pad Tail",
        )

        tp = tr.payload_copy()
        lane_id = str(tp["lanes"][0]["lane_id"])
        tp["clips"] = [
            {
                "clip_id": "clip_pad_tail",
                "lane_id": lane_id,
                "source_node_id": rel.id,
                "realization_id": rel.id,
                "channel": str(tp["lanes"][0].get("default_channel") or "main"),
                "start_beat": Decimal("0"),
                "gain_db": Decimal("0"),
            }
        ]
        studio.controller.update_node(tr.id, {"payload": tp})
        assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok

        with studio.gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            doc = _render(studio, ui)
            hits = {h["id"]: h["rect"] for h in (doc.get("hit_regions") or [])}
            assert "track_timeline" in hits
            gx, gy, _gw, _gh = hits["track_timeline"]

            # Coordinate inside the tail span (`beat = 10.0`, well past core end at beat 8.0, inside tail 8..13)
            lane_h = float(studio._tr_lane_h(studio._active_track()))
            lx_tail = 132.0 + (10.0 - studio.tr_left_beat) * studio.tr_px_per_beat
            lx_core = 132.0 + (4.0 - studio.tr_left_beat) * studio.tr_px_per_beat

            # 1. Click in the LOWER open zone underneath the slim tail ribbon (`ly = 52 px`) -> sets cursor & deselects clip!
            ly_under_tail = min(lane_h - 8.0, 52.0)
            studio._tr_selected_clip_ids = {"clip_pad_tail"}
            studio._handle_track_pointer_down(
                studio.notebook, lx_tail, ly_under_tail, "left", gx + lx_tail, gy + ly_under_tail, shift_held=False, clicks=1
            )
            studio._tr_marquee = None
            assert "clip_pad_tail" not in studio._tr_selected_clip_ids, "Clicking under tail must NOT grab clip"
            assert abs(float(studio._tr_cursor_beat) - 10.0) < 0.35, f"Expected cursor near 10.0, got {studio._tr_cursor_beat}"
            _render(studio, ui)
            Path("/tmp/wrk122_slim_tail_cursor_1280.png").write_bytes(ui.render_png())

            # 2. Click directly ON the slim upper tail ribbon (`ly = 18 px`) -> selects the clip!
            studio._handle_track_pointer_down(
                studio.notebook, lx_tail, 18.0, "left", gx + lx_tail, gy + 18.0, shift_held=False, clicks=1
            )
            studio._tr_drag = None
            assert "clip_pad_tail" in studio._tr_selected_clip_ids, "Clicking slim tail ribbon should still select clip"

            # 3. Click in lower half of the MUSICAL CORE (`beat = 4.0`, `ly = 52 px`) -> full-height core still selects clip!
            studio._tr_selected_clip_ids.clear()
            studio._handle_track_pointer_down(
                studio.notebook, lx_core, ly_under_tail, "left", gx + lx_core, gy + ly_under_tail, shift_held=False, clicks=1
            )
            studio._tr_drag = None
            assert "clip_pad_tail" in studio._tr_selected_clip_ids
