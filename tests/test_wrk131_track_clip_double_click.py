"""Regression tests for `WRK-131`: Double-Click Track Clip Opens Source Phrase / Take / Sub-Track."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np

from ui.gesso_app import GessoStudioApp


def _render(studio: GessoStudioApp, ui: Any) -> dict[str, Any]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return msgs[-1]["doc"]


def _put_dummy_audio(studio: GessoStudioApp, dur_sec: float = 2.0) -> tuple[str, int]:
    sr = 48000
    n = int(dur_sec * sr)
    t = np.linspace(0.0, dur_sec, n, dtype=np.float32)
    sig = (0.25 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    stereo = np.stack([sig, sig], axis=-1)
    sha, _ = studio.controller.runner.blob_store.put_audio(stereo, sr)
    return sha, sr


def test_wrk131_double_click_track_clip_opens_phrase_take_or_subtrack(tmp_path: Path) -> None:
    """Double-clicking Track clips opens source Phrase (with voice), Take Editor, or nested Track."""
    with GessoStudioApp(tmp_path / "proj_wrk131", clean_starter=False, enable_audio=False) as studio:
        g = studio.controller.graph
        tr = studio._active_track()
        assert tr is not None

        # Create two distinct voices so we verify voice chambering on double-click
        v_a = g.create_node("voice", {"name": "Warm EPiano", "engine": "gestate_epiano_v1", "params": {}}, name="Warm EPiano")
        v_b = g.create_node("voice", {"name": "Round Bass", "engine": "gestate_bass_v1", "params": {}}, name="Round Bass")

        # 1. Draft phrase (placed directly on lane with default_voice_id=v_a)
        p_draft = g.create_node(
            "phrase",
            {"name": "Draft Motif", "length_bars": Decimal("2"), "notes": [{"pitch": 60, "start_beat": Decimal("0"), "duration_beats": Decimal("2"), "velocity": 90}]},
            name="Draft Motif",
        )

        # 2. Rendered realization derived from (p_rendered + v_b)
        p_rendered = g.create_node(
            "phrase",
            {"name": "Bass Line", "length_bars": Decimal("2"), "notes": [{"pitch": 48, "start_beat": Decimal("0"), "duration_beats": Decimal("4"), "velocity": 96}]},
            name="Bass Line",
        )
        sha, sr = _put_dummy_audio(studio, 2.0)
        rel_rendered = g.derive(
            "render",
            {"phrase": p_rendered.id, "voice": v_b.id},
            "realization",
            {
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal("2.0"),
                "core_duration_sec": Decimal("2.0"),
            },
            name="Bass Line Take",
        )

        # 3. Chained derived take (take.reverse -> rel_rendered -> p_rendered + v_b)
        rel_chained = g.derive(
            "take.reverse",
            {"take": rel_rendered.id},
            "realization",
            {
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal("2.0"),
                "core_duration_sec": Decimal("2.0"),
            },
            name="Bass Line Reversed",
        )

        # 4. Pure audio / mic take with NO upstream phrase
        rel_mic = g.create_node(
            "realization",
            {
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal("2.0"),
                "core_duration_sec": Decimal("2.0"),
            },
            name="Live Mic Vocal",
        )

        # 5. Nested sub-track
        sub_tr = g.create_node(
            "track",
            {"name": "Bridge Sub-Track", "lanes": [{"lane_id": "sub_l1", "label": "Sub 1", "default_channel": "main"}], "clips": []},
            name="Bridge Sub-Track",
        )

        tp = tr.payload_copy()
        lane_id = str(tp["lanes"][0]["lane_id"])
        tp["lanes"][0]["default_voice_id"] = v_a.id
        tp["clips"] = [
            {"clip_id": "cl_draft", "lane_id": lane_id, "source_node_id": p_draft.id, "channel": "main", "start_beat": Decimal("0"), "gain_db": Decimal("0")},
            {"clip_id": "cl_rend", "lane_id": lane_id, "source_node_id": rel_rendered.id, "realization_id": rel_rendered.id, "channel": "main", "start_beat": Decimal("8"), "gain_db": Decimal("0")},
            {"clip_id": "cl_chain", "lane_id": lane_id, "source_node_id": rel_chained.id, "realization_id": rel_chained.id, "channel": "main", "start_beat": Decimal("16"), "gain_db": Decimal("0")},
            {"clip_id": "cl_mic", "lane_id": lane_id, "source_node_id": rel_mic.id, "realization_id": rel_mic.id, "channel": "main", "start_beat": Decimal("24"), "gain_db": Decimal("0")},
            {"clip_id": "cl_sub", "lane_id": lane_id, "source_node_id": sub_tr.id, "channel": "main", "start_beat": Decimal("32"), "gain_db": Decimal("0")},
        ]
        studio.controller.update_node(tr.id, {"payload": tp})

        # Also create a read-only / derived track referencing `rel_rendered`
        ro_tr = g.derive(
            "score.to_track",
            {"source": tr.id},
            "track",
            {
                "name": "Derived Read-Only Track",
                "lanes": [{"lane_id": "ro_l1", "label": "RO Lane", "default_channel": "main"}],
                "clips": [
                    {"clip_id": "cl_ro", "lane_id": "ro_l1", "source_node_id": rel_rendered.id, "realization_id": rel_rendered.id, "channel": "main", "start_beat": Decimal("0"), "gain_db": Decimal("0")},
                ],
            },
            name="Derived Read-Only Track",
        )
        assert not ro_tr.is_editable

        def _click_at_beat(beat: float, *, clicks: int = 2, shift_held: bool = False) -> None:
            lx = 132.0 + (beat - studio.tr_left_beat) * studio.tr_px_per_beat
            ly = 28.0
            studio._handle_track_pointer_down(
                studio.notebook, lx, ly, "left", 200.0 + lx, 160.0 + ly, shift_held=shift_held, clicks=clicks
            )
            studio._tr_drag = None

        with studio.gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Case 1: Draft phrase clip -> opens p_draft & chambers lane default voice v_a
            assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok
            studio.selection_by_kind["voice"] = v_b.id
            _render(studio, ui)
            _click_at_beat(2.0, clicks=2)
            assert studio.view_mode == "editor"
            assert studio.focal_node_id == p_draft.id
            assert studio.selection_by_kind.get("voice") == v_a.id

            # Case 2: Rendered realization clip -> opens upstream p_rendered & chambers render voice v_b
            assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok
            studio.selection_by_kind["voice"] = v_a.id
            _click_at_beat(9.5, clicks=2)
            assert studio.view_mode == "editor"
            assert studio.focal_node_id == p_rendered.id
            assert studio.selection_by_kind.get("voice") == v_b.id

            # Case 3: Chained derived take (take.reverse -> render -> phrase) -> walks to p_rendered & v_b
            assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok
            studio.selection_by_kind["voice"] = v_a.id
            _click_at_beat(17.5, clicks=2)
            assert studio.view_mode == "editor"
            assert studio.focal_node_id == p_rendered.id
            assert studio.selection_by_kind.get("voice") == v_b.id

            # Case 4: Pure audio / mic take -> falls back to opening Take Editor on rel_mic
            assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok
            _click_at_beat(25.5, clicks=2)
            assert studio.view_mode == "editor"
            assert studio.focal_node_id == rel_mic.id

            # Case 5: Nested track clip -> opens sub_tr
            assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok
            _click_at_beat(33.0, clicks=2)
            assert studio.view_mode == "editor"
            assert studio.focal_node_id == sub_tr.id

            # Case 6: Rapid 2x clicks=1 fallback opens source phrase cleanly
            assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok
            studio._tr_last_clip_click_id = None
            _click_at_beat(9.5, clicks=1)
            assert studio.focal_node_id == tr.id
            _click_at_beat(9.5, clicks=1)
            assert studio.focal_node_id == p_rendered.id

            # Case 7: Shift+double-click does NOT open editor (stays on Track)
            assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok
            _click_at_beat(2.0, clicks=2, shift_held=True)
            assert studio.focal_node_id == tr.id

            # Case 8: Track Cut mode (`_tr_cut_mode=True`) does NOT open editor on double-click
            studio._tr_cut_mode = True
            _click_at_beat(2.0, clicks=2)
            assert studio.focal_node_id == tr.id
            studio._tr_cut_mode = False

            # Case 9: Read-only / derived track clip double-click STILL opens upstream phrase
            assert studio.run_command(f"view.focus {ro_tr.id} open_editor=true").ok
            studio.selection_by_kind["voice"] = v_a.id
            _click_at_beat(1.5, clicks=2)
            assert studio.view_mode == "editor"
            assert studio.focal_node_id == p_rendered.id
            assert studio.selection_by_kind.get("voice") == v_b.id

            # Case 10: Chord lane rendered realization clip double-click resolves upstream phrase too
            tp_ch = tr.payload_copy()
            tp_ch["lanes"].append({"lane_id": "lane_chords", "label": "Chords", "kind": "chord", "default_channel": "main"})
            tp_ch["clips"].append(
                {
                    "clip_id": "cl_chord_rend",
                    "lane_id": "lane_chords",
                    "source_node_id": rel_rendered.id,
                    "realization_id": rel_rendered.id,
                    "channel": "main",
                    "start_beat": Decimal("0"),
                    "gain_db": Decimal("0"),
                }
            )
            studio.controller.update_node(tr.id, {"payload": tp_ch})
            assert studio.run_command(f"view.focus {tr.id} open_editor=true").ok
            studio.selection_by_kind["voice"] = v_a.id
            lx_ch = 132.0 + (1.5 - studio.tr_left_beat) * studio.tr_px_per_beat
            studio._handle_track_chord_pointer_down(
                studio.notebook, lx_ch, 20.0, "left", 200.0 + lx_ch, 120.0, shift_held=False, clicks=2
            )
            assert studio.view_mode == "editor"
            assert studio.focal_node_id == p_rendered.id
            assert studio.selection_by_kind.get("voice") == v_b.id
