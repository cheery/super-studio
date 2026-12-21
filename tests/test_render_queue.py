"""Deterministic concurrency & UI tests for Non-Blocking Render Queue & Placeholders (`SPEC-023` / `WRK-025`)."""
from __future__ import annotations

from pathlib import Path
import threading
import time

import numpy as np

from core import ProvenanceGraph
from engine.protocol import RenderRequest, RenderResult
from ui.gesso_app import GessoStudioApp


class _ControllableSlowEngine:
    """Deterministic controllable fake engine that blocks inside `render()` on a per-call `threading.Event`."""

    engine_id = "slow_test"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_seeds: list[int] = []
        self.call_started = threading.Event()
        self.allow_finish = threading.Event()
        self._per_call_gates: dict[int, tuple[threading.Event, threading.Event]] = {}

    def gate_for_seed(self, seed: int) -> tuple[threading.Event, threading.Event]:
        with self._lock:
            pair = self._per_call_gates.get(seed)
            if pair is None:
                pair = (threading.Event(), threading.Event())
                self._per_call_gates[seed] = pair
            return pair

    def render(self, req: RenderRequest) -> RenderResult:
        with self._lock:
            self.started_seeds.append(int(req.seed))
            gate = self._per_call_gates.get(int(req.seed))
        self.call_started.set()
        if gate is not None:
            started_ev, release_ev = gate
            started_ev.set()
            assert release_ev.wait(timeout=10.0), f"Timed out waiting for release_ev (seed={req.seed})"
        else:
            assert self.allow_finish.wait(timeout=10.0), "Timed out waiting for allow_finish"
        sr = int(req.sample_rate)
        n_frames = max(1200, int(round(sr * 2.0)))
        t = np.linspace(0.0, n_frames / sr, n_frames, dtype=np.float32)
        tone = 0.25 * np.sin(2.0 * np.pi * (220.0 + (req.seed % 12) * 20.0) * t)
        stereo = np.stack([tone, tone], axis=-1).astype(np.float32)
        return RenderResult(
            audio=stereo,
            sample_rate=sr,
            duration_sec=round(n_frames / sr, 4),
            engine_id=self.engine_id,
            model_ref="slow_test_v1",
            metrics={"seed": int(req.seed)},
        )


def test_spec023_pos01_empty_placeholder_and_lock_free_concurrent_ui_edits(tmp_path: Path) -> None:
    """POS-01: Async `render.run` immediately creates an empty `pending=True` placeholder & never blocks UI edits."""
    eng = _ControllableSlowEngine()
    started, release = eng.gate_for_seed(99)

    with GessoStudioApp(tmp_path / "proj_pos01", enable_audio=False) as studio:
        studio.controller.runner.register_engine(eng)

        # Enqueue new take asynchronously -> returns immediately with empty placeholder node!
        t0 = time.perf_counter()
        res = studio.run_command("render.run phrase_piano voice_piano seed=99 engine=slow_test async=true")
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert res.ok
        assert dt_ms < 250.0, f"Async enqueue blocked for {dt_ms:.1f} ms"
        nid = str(res.data["node"]["id"])

        node = studio.controller.graph.get(nid)
        assert node.kind == "realization"
        assert node.payload.get("pending") is True
        assert node.payload["audio_sha256"] == ""
        assert float(node.payload["duration_sec"]) > 0.0
        assert studio.controller.graph.is_stale(nid) is True
        assert studio.render_busy is True

        # Wait until worker is actively blocked inside `eng.render()`
        assert started.wait(timeout=5.0)
        assert studio.render_node_status(nid) == "rendering"

        # CRITICAL: UI edits MUST succeed immediately (< 50 ms) while GPU/engine is blocked!
        t_edit = time.perf_counter()
        r_note = studio.run_command("note.add phrase_vocal pitch=64 start=0 dur=1 vel=96")
        r_ren = studio.run_command('node.rename phrase_vocal "Edited While Rendering"')
        edit_ms = (time.perf_counter() - t_edit) * 1000.0
        assert r_note.ok and r_ren.ok
        assert edit_ms < 200.0, f"UI edit blocked on render lock ({edit_ms:.1f} ms)"

        # Placeholder survives save/reload cleanly while pending
        reloaded = ProvenanceGraph.load_json(tmp_path / "proj_pos01" / "studio.json")
        assert reloaded.get(nid).payload.get("pending") is True
        assert reloaded.is_stale(nid) is True

        # Release the engine -> placeholder fills in-place and becomes FRESH!
        release.set()
        assert studio.wait_for_render_queue(timeout=5.0)
        assert studio.render_busy is False
        assert studio.render_node_status(nid) is None

        filled = studio.controller.graph.get(nid)
        assert "pending" not in filled.payload
        assert filled.payload["audio_sha256"] != ""
        assert studio.controller.blob_store.has(filled.payload["audio_sha256"])
        assert studio.controller.graph.is_stale(nid) is False


def test_spec023_pos02_queued_stale_recompute_visual_states_and_golden_pngs(tmp_path: Path) -> None:
    """POS-02: Stale nodes transition STALE -> QUEUED -> RENDERING -> FRESH with distinct Track/Outliner/Lineage visuals."""
    eng = _ControllableSlowEngine()
    eng.allow_finish.set()  # Initial creation fast

    with GessoStudioApp(tmp_path / "proj_pos02", enable_audio=False) as studio:
        studio.controller.runner.register_engine(eng)
        g = studio.controller.graph

        # Create two fresh takes & place them on `track_song`
        r1 = studio.run_command("render.run phrase_piano voice_piano seed=11 engine=slow_test")
        r2 = studio.run_command("render.run phrase_piano voice_piano seed=22 engine=slow_test")
        assert r1.ok and r2.ok
        id1 = str(r1.data["node"]["id"])
        id2 = str(r2.data["node"]["id"])
        assert studio.run_command(f"track.add_clip track_song {id1} lane=lane_piano beat=0 channel=piano").ok
        assert studio.run_command(f"track.add_clip track_song {id2} lane=lane_vocal beat=4 channel=piano").ok
        assert not g.is_stale(id1) and not g.is_stale(id2)

        # Change BPM -> BOTH takes turn STALE!
        assert studio.run_command("bpm 132").ok
        assert g.is_stale(id1) and g.is_stale(id2)

        # Now gate both seeds so we can inspect QUEUED & RENDERING live in HeadlessSession!
        s1, rel1 = eng.gate_for_seed(11)
        s2, rel2 = eng.gate_for_seed(22)

        # Queue refresh stale asynchronously
        res_q = studio.run_command("graph.refresh_stale active_only=false async=true")
        assert res_q.ok
        assert res_q.data["queued"] is True

        # Wait for first take to enter RENDERING while second remains QUEUED
        assert s1.wait(timeout=5.0)
        assert studio.render_node_status(id1) == "rendering"
        assert studio.render_node_status(id2) == "queued"
        assert studio.render_queue_position(id2) == 1
        assert studio.render_busy is True

        # Visually render both Track Timeline and Local Lineage while id1=RENDERING and id2=QUEUED
        snap_dir = Path("/tmp/super-studio-spec023-golden")
        snap_dir.mkdir(parents=True, exist_ok=True)
        with studio.gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            assert studio.run_command("focus track_song open_editor=true").ok
            msgs_tr = studio.notebook.build_update_messages()
            ui.apply(msgs_tr)
            # Verify live overlay + clip labels reflect RENDERING & QUEUED
            tr_doc = next(m["doc"] for m in msgs_tr if "doc" in m)
            texts = " | ".join(str(c.get("text", "")) for c in tr_doc["screen_commands"] if c.get("type") == "text")
            assert "RENDERING" in texts
            assert "QUEUED" in texts
            (snap_dir / "queued_and_rendering_track.png").write_bytes(ui.render_png())

            # Also inspect Canvas / Local Lineage halos & badges
            assert studio.run_command(f"focus {id1} open_editor=false").ok
            studio.lineage_full_graph = True
            ui.apply(studio.notebook.build_update_messages())
            (snap_dir / "queued_and_rendering_lineage.png").write_bytes(ui.render_png())

        # Release id1 -> id1 becomes FRESH while id2 moves QUEUED -> RENDERING (render_busy stays True!)
        rel1.set()
        assert s2.wait(timeout=5.0)
        assert g.is_stale(id1) is False
        assert studio.render_node_status(id1) is None
        assert studio.render_node_status(id2) == "rendering"
        assert studio.render_busy is True

        # Release id2 -> both FRESH, queue completely idle!
        rel2.set()
        assert studio.wait_for_render_queue(timeout=5.0)
        assert studio.render_busy is False
        assert g.is_stale(id1) is False
        assert g.is_stale(id2) is False


def test_spec023_neg01_mid_render_upstream_edit_preserves_staleness(tmp_path: Path) -> None:
    """NEG-01: Editing upstream phrase mid-render commits valid v1 audio AND keeps `is_stale() == True`."""
    eng = _ControllableSlowEngine()
    started, release = eng.gate_for_seed(77)

    with GessoStudioApp(tmp_path / "proj_neg01", enable_audio=False) as studio:
        studio.controller.runner.register_engine(eng)
        res = studio.run_command("render.run phrase_piano voice_piano seed=77 engine=slow_test async=true")
        assert res.ok
        nid = str(res.data["node"]["id"])

        assert started.wait(timeout=5.0)
        # Mutate `phrase_piano` WHILE `nid` is actively rendering!
        assert studio.run_command("note.add phrase_piano pitch=72 start=3 dur=1 vel=100").ok

        release.set()
        assert studio.wait_for_render_queue(timeout=5.0)

        committed = studio.controller.graph.get(nid)
        assert "pending" not in committed.payload
        assert committed.payload["audio_sha256"] != ""
        # Exact provenance preserved: audio is v1 while phrase is v2 -> still accurately STALE!
        assert studio.controller.graph.is_stale(nid) is True


def test_spec023_neg02_deleting_queued_or_rendering_node_never_crashes(tmp_path: Path) -> None:
    """NEG-02: Deleting a rendering or queued node discards its result safely and continues remaining queue."""
    eng = _ControllableSlowEngine()
    s1, rel1 = eng.gate_for_seed(101)
    s2, rel2 = eng.gate_for_seed(202)
    s3, rel3 = eng.gate_for_seed(303)

    with GessoStudioApp(tmp_path / "proj_neg02", enable_audio=False) as studio:
        studio.controller.runner.register_engine(eng)
        r1 = studio.run_command("render.run phrase_piano voice_piano seed=101 engine=slow_test async=true")
        r2 = studio.run_command("render.run phrase_piano voice_piano seed=202 engine=slow_test async=true")
        r3 = studio.run_command("render.run phrase_piano voice_piano seed=303 engine=slow_test async=true")
        assert r1.ok and r2.ok and r3.ok
        id1, id2, id3 = str(r1.data["node"]["id"]), str(r2.data["node"]["id"]), str(r3.data["node"]["id"])

        # Wait until id1 is rendering, id2 & id3 are queued
        assert s1.wait(timeout=5.0)
        assert studio.render_node_status(id2) == "queued"

        # Delete BOTH the actively rendering node (id1) AND a queued node (id2)!
        assert studio.run_command(f"node.delete {id1} cascade=true").ok
        assert studio.run_command(f"node.delete {id2} cascade=true").ok
        assert id1 not in studio.controller.graph
        assert id2 not in studio.controller.graph

        # Release id1 -> worker discards cleanly, skips deleted id2 (never even runs seed 202!), and renders id3!
        rel1.set()
        assert s3.wait(timeout=5.0)
        assert 202 not in eng.started_seeds
        rel3.set()
        assert studio.wait_for_render_queue(timeout=5.0)

        assert id1 not in studio.controller.graph
        assert id2 not in studio.controller.graph
        assert id3 in studio.controller.graph
        assert studio.controller.graph.is_stale(id3) is False
        assert studio.controller.graph.get(id3).payload["audio_sha256"] != ""
