"""Regression tests for BUG-044 (six UX & correctness fixes surfaced in real project `kelkun`)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import sys
import numpy as np

from core import ProvenanceGraph, concat_phrases
from engine.protocol import RenderRequest, RenderResult
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from ui.commands import CommandBus
from ui.server import StudioApp


def _import_gesso():
    for candidate in (Path("/home/henri/gesso/python"), Path.home() / "gesso" / "python"):
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
            break
    import gesso  # type: ignore

    return gesso


class _StubTailEngine:
    engine_id = "stub_tail"

    def render(self, request: RenderRequest) -> RenderResult:
        sr = int(request.sample_rate)
        core_sec = float(request.length_bars) * float(request.beats_per_bar) * 60.0 / float(request.bpm)
        tail_sec = 1.5
        lead_sec = 0.25
        total_sec = round(lead_sec + core_sec + tail_sec, 4)
        n = int(round(total_sec * sr))
        audio = np.zeros((n, 2), dtype=np.float32)
        audio[:, 0] = 0.1
        audio[:, 1] = 0.1
        return RenderResult(
            audio=audio,
            sample_rate=sr,
            duration_sec=total_sec,
            engine_id=self.engine_id,
            model_ref="stub_v1",
            lead_in_sec=lead_sec,
            tail_sec=tail_sec,
            metrics={"stub": True},
        )


def test_bug044_concat_naming_lyrics_cleanup_and_recompute_tail_sec(tmp_path: Path) -> None:
    # 1. Distinct `A + B` concat naming + stripping redundant tag-only `[Chorus]`
    p_a = {"name": "Phrase A", "length_bars": "3", "lyrics_text": "", "language": "fi", "notes": [{"pitch": 60, "start_beat": 0, "dur_beats": 2, "velocity": 96}]}
    p_t1 = {"name": "Phrase A Tail", "length_bars": "1", "lyrics_text": "[Chorus]\n", "language": "fi", "notes": [{"pitch": 62, "start_beat": 0, "dur_beats": 2, "velocity": 96}]}
    p_t2 = {"name": "Phrase A Tail 2", "length_bars": "1", "lyrics_text": "[Chorus]\n", "language": "fi", "notes": [{"pitch": 64, "start_beat": 0, "dur_beats": 4, "velocity": 96}]}

    c1 = concat_phrases([p_a, p_t1])
    c2 = concat_phrases([p_a, p_t2])
    assert c1["name"] == "Phrase A + Tail"
    assert c2["name"] == "Phrase A + Tail 2"
    assert c1["name"] != c2["name"]
    assert c1["lyrics_text"] == ""
    assert c2["lyrics_text"] == ""

    # Rename propagation on `phrase.concat`
    app = StudioApp(tmp_path / "concat_proj")
    bus = CommandBus(app)
    assert app.graph.get_tag_node("project.key").as_text() == "C major"
    r_new = bus.execute("phrase.create Tail1 bars=1")
    assert r_new.ok
    t1_id = str(r_new.data["node"]["id"])
    assert app.graph.get(t1_id).payload["lyrics_text"] == ""
    r_cat = bus.execute(f"phrase.concat phrase_piano {t1_id}")
    assert r_cat.ok
    cat_id = str(r_cat.data["node"]["id"])
    assert "Tail1" in (app.graph.get(cat_id).name or app.graph.get(cat_id).label)
    bus.execute(f"node.rename {t1_id} EndingOne")
    assert "EndingOne" in (app.graph.get(cat_id).name or app.graph.get(cat_id).label)

    # 2. Both sync and async `audio.render.*` recompute preserve `lead_in_sec`, `core_duration_sec`, and `tail_sec`
    store = AudioBlobStore(tmp_path / "blobs")
    runner = StudioRunner(store, engines={"stub_tail": _StubTailEngine()})
    g = ProvenanceGraph()
    bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="bpm")
    key = g.create_node("text", {"value": "C major", "role": "key"}, node_id="key")
    g.bind_tag("project.bpm", bpm.id)
    g.bind_tag("project.key", key.id)
    ph = g.create_node("phrase", {"name": "P", "length_bars": "4", "notes": [{"pitch": 60, "start_beat": 0, "dur_beats": 4, "velocity": 96}]}, node_id="p1")
    vo = g.create_node("voice", {"name": "V", "role": "instrument", "engine_id": "stub_tail"}, node_id="v1")

    # Async path (placeholder -> execute -> commit)
    rnode, hit = runner.prepare_realization_placeholder(g, phrase_id=ph.id, voice_id=vo.id, seed=42, engine_id="stub_tail")
    assert not hit
    job, _, _ = runner.snapshot_async_recompute(g, rnode.id)
    assert job is not None
    payload, _ = runner.execute_async_job(job)
    committed = runner.commit_async_job(g, job, payload)
    assert committed is not None
    assert float(Decimal(committed.payload["lead_in_sec"])) == 0.25
    assert float(Decimal(committed.payload["tail_sec"])) == 1.5
    assert float(Decimal(committed.payload["core_duration_sec"])) == 8.0

    # Sync recompute path (mutate phrase -> recompute)
    ph_p = g.get(ph.id).payload_copy()
    ph_p["length_bars"] = Decimal("2")
    g.update_node(ph.id, ph_p)
    assert g.is_stale(rnode.id)
    rep = runner.recompute_node(g, rnode.id)
    assert rnode.id in rep.refreshed_ids
    refreshed = g.get(rnode.id)
    assert float(Decimal(refreshed.payload["lead_in_sec"])) == 0.25
    assert float(Decimal(refreshed.payload["tail_sec"])) == 1.5
    assert float(Decimal(refreshed.payload["core_duration_sec"])) == 4.0


def test_bug044_score_auto_length_async_sync_topbar_key_and_mixer_fx_ui(tmp_path: Path) -> None:
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "ux_proj", enable_audio=True, start_audio_device=False)
    try:
        g = studio.controller.graph
        # Starter key is C major
        assert studio._get_key() == "C major"

        # 3. `score.set_staff` auto-expands `score.length_bars` + async `score.to_track` creates placeholder & reuses Track
        r_p8 = studio.run_command("phrase.create Long8 bars=8")
        assert r_p8.ok
        p8_id = str(r_p8.data["node"]["id"])
        studio.run_command(f"note.add {p8_id} pitch=60 start=0 dur=4 vel=96")
        r_sc = studio.run_command("score.create TestScore bars=4")
        sc_id = str(r_sc.data["node"]["id"])
        studio.run_command(f"score.add_staff {sc_id} phrase=phrase_piano voice=voice_piano")
        assert float(Decimal(str(g.get(sc_id).payload["length_bars"]))) == 4.0
        assert studio.run_command(f"score.update_staff {sc_id} staff_1 phrase={p8_id}").ok
        assert float(Decimal(str(g.get(sc_id).payload["length_bars"]))) == 8.0

        r_async = studio.run_command(f"score.to_track {sc_id} engine=guide_synth async=true")
        assert r_async.ok
        tr_id = str(r_async.data["track_id"])
        assert tr_id in g
        # Calling `score.to_track` again with a different seed reuses the existing derived Track (no duplicates!)
        r_async2 = studio.run_command(f"score.to_track {sc_id} seed=99 engine=guide_synth async=true")
        assert r_async2.ok
        assert str(r_async2.data["track_id"]) == tr_id

        # 4. Master Bus FX hash is tracked in `_active_track_live_sig()`
        bd = studio._active_mix_board()
        assert bd is not None
        sig_before = studio._active_track_live_sig()
        m_fx_id = str(bd.payload["fx_chain_node_id"])
        assert studio.run_command(f"fx.add_module {m_fx_id} type=wasm_fx:gestate_tape_chorus_v1").ok
        sig_after = studio._active_track_live_sig()
        assert sig_before != sig_after

        # 5. Mixer FX Rack sliders + >5 FX modules paging + Topbar `#key` dropdown
        ch0_id = str(bd.payload["channel_ids"][0])
        studio.selected_mixer_channel_id = ch0_id
        ch0 = g.get(ch0_id)
        fx0_id = str(ch0.payload["fx_chain_node_id"])
        for cid in ("gestate_shimmer_reverb_v1", "gestate_spring_tank_v1", "gestate_tape_chorus_v1"):
            assert studio.run_command(f"fx.add_module {fx0_id} type=wasm_fx:{cid}").ok
        assert len(g.get(fx0_id).payload["modules"]) >= 6

        assert studio.run_command(f"view.focus {bd.id} open_editor=true").ok
        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "top_key_sel" in wmap
            assert (0, 0) in studio._fx_bar_meta
            assert "btn_fx_scroll_left" in wmap
            assert "btn_fx_scroll_right" in wmap

        # 6. BUG-045: dragging a Track clip while playing defers heavy `_sync_audio_for_track` off-thread until release!
        r_g = studio.run_command("render.run phrase_piano voice_piano engine=guide_synth")
        assert r_g.ok
        rid = str(r_g.data["node"]["id"])
        assert studio.run_command(f"track.add_clip track_song {rid} beat=0 lane=lane_piano").ok
        cid = str(g.get("track_song").payload["clips"][-1]["clip_id"])
        assert studio.run_command("view.focus track_song open_editor=true").ok
        studio.play_mode = "track"
        studio.is_playing = True
        studio._sync_audio_for_track()
        sig0 = studio._live_track_sig

        studio._tr_drag = {"kind": "clip", "clip_id": cid}
        for i in range(1, 5):
            assert studio.run_command(f"track.move_clip track_song clip_id={cid} beat={i * 0.5} lane=lane_piano", toast=False).ok
        assert studio._live_audio_sync_dirty is True
        assert studio._live_track_sig == sig0  # deferred while dragging!
        assert studio.flush_live_audio_sync(force=False) is False  # holds while drag active

        studio._tr_drag = None
        assert studio.flush_live_audio_sync(force=True) is True
        assert studio._live_track_sig != sig0
    finally:
        studio.close()


def test_bug046_voice_engine_switch_recomputes_takes_in_place_without_rewiring(tmp_path: Path) -> None:
    """BUG-046: switching a Voice's `engine_id` (e.g. `stem_synth` -> `wasm_synth` -> `stub_tail`) updates
    downstream takes IN PLACE (preserving node IDs & Track clip wiring) on both sync and async recompute!
    """
    from engine.wasm_synth_engine import WasmSynthEngine

    store = AudioBlobStore(tmp_path / "blobs")
    runner = StudioRunner(store, engines={"stub_tail": _StubTailEngine(), "wasm_synth": WasmSynthEngine()})
    g = ProvenanceGraph()
    bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="bpm")
    key = g.create_node("text", {"value": "C major", "role": "key"}, node_id="key")
    g.bind_tag("project.bpm", bpm.id)
    g.bind_tag("project.key", key.id)
    ph = g.create_node("phrase", {"name": "Theme", "length_bars": "1", "notes": [{"pitch": 67, "start_beat": 0, "dur_beats": 2, "velocity": 96}]}, node_id="p1")
    vo = g.create_node("voice", {"name": "Lead", "role": "instrument", "engine_id": "stub_tail", "default_params": {"instrument": "piano"}}, node_id="v1")

    # 1. Render initial take on `stub_tail` AND a separate `guide_synth` sketch take
    ex_main = runner.render_realization(g, phrase_id=ph.id, voice_id=vo.id, seed=42, engine_id="stub_tail")
    ex_guide = runner.render_realization(g, phrase_id=ph.id, voice_id=vo.id, seed=42, engine_id="guide_synth")
    rid = ex_main.node.id
    gid = ex_guide.node.id
    assert g.get(rid).origin.command == "audio.render.stub_tail"

    # Wire `rid` into a Track
    tr = g.create_node(
        "track",
        {
            "name": "Arrangement",
            "length_bars": "4",
            "lanes": [{"lane_id": "l1", "label": "Lead", "default_channel": "lead"}],
            "clips": [{"clip_id": "c1", "source_node_id": rid, "lane_id": "l1", "channel": "lead", "start_beat": "0"}],
        },
        node_id="tr1",
    )

    # 2. Switch Voice engine to `wasm_synth` (`gestate_marimba_v1`) -> both takes become stale
    vp = g.get(vo.id).payload_copy()
    vp["engine_id"] = "wasm_synth"
    vp["model_ref"] = "gestate_marimba_v1"
    vp["default_params"] = {"cartridge_id": "gestate_marimba_v1"}
    g.update_node(vo.id, vp)
    assert g.is_stale(rid)
    assert g.is_stale(gid)

    # Async recompute updates `rid` IN PLACE to `audio.render.wasm_synth` (Track wiring unchanged!)
    job, _, _ = runner.snapshot_async_recompute(g, rid)
    assert job is not None
    assert job.new_command == "audio.render.wasm_synth"
    payload, _ = runner.execute_async_job(job)
    updated = runner.commit_async_job(g, job, payload)
    assert updated is not None
    assert updated.id == rid
    assert updated.origin.command == "audio.render.wasm_synth"
    assert updated.payload["metrics"]["engine_id"] == "wasm_synth"
    assert not g.is_stale(rid)
    assert g.get(tr.id).payload["clips"][0]["source_node_id"] == rid

    # Explicit `guide_synth` sketch take stays `guide_synth` when recomputed
    rep_g = runner.recompute_node(g, gid)
    assert gid in rep_g.refreshed_ids
    assert g.get(gid).origin.command == "audio.render.guide_synth"

    # 3. Switch Voice engine BACK to `stub_tail` -> sync recompute switches `rid` back IN PLACE!
    vp2 = g.get(vo.id).payload_copy()
    vp2["engine_id"] = "stub_tail"
    vp2["default_params"] = {"instrument": "piano"}
    g.update_node(vo.id, vp2)
    assert g.is_stale(rid)
    rep_back = runner.recompute_node(g, rid)
    assert rid in rep_back.refreshed_ids
    assert g.get(rid).origin.command == "audio.render.stub_tail"
    assert g.get(rid).payload["metrics"]["engine_id"] == "stub_tail"
    assert not g.is_stale(rid)
    assert g.get(tr.id).payload["clips"][0]["source_node_id"] == rid


def test_bug049_fx_bar_drag_commits_and_never_snaps_back_in_desktop_mode(tmp_path: Path) -> None:
    """`BUG-049`: dragging `fx_bar` in desktop mode (`_meter_thread` active) commits cleanly and never snaps back."""
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "proj_bug049", enable_audio=False)
    try:
        # Focus Mixer board & pick Piano channel's FX chain
        bd = studio.controller.graph.nodes(kind="mix_board")[0]
        assert studio.run_command(f"view.focus {bd.id} open_editor=true", toast=False).ok
        studio.selected_mixer_channel_id = "ch_piano"
        studio.notebook.build_update_messages()

        fx_id = str(studio.controller.graph.get("ch_piano").payload.get("fx_chain_node_id") or "")
        assert fx_id and fx_id in studio.controller.graph
        # Ensure module 0 has a draggable parameter (e.g. HPF `freq_hz`)
        meta = studio._fx_bar_meta.get((0, 0))
        assert meta is not None
        fid, pkey, lo, hi, step_v, bar_w = meta
        assert fid == fx_id
        orig_val = float(studio.controller.graph.get(fx_id).payload["modules"][0][pkey])

        # Simulate active desktop `_meter_thread` (the exact code path where `from_worker=True` raised `TypeError`!)
        studio._meter_thread = object()  # type: ignore[assignment]
        try:
            # Pointer down & drag `fx_bar:0:0` to 85% across the bar
            studio.notebook.handle_event({
                "type": "pointer_down",
                "region_id": "fx_bar:0:0",
                "button": "left",
                "screen": [120.0, 560.0],
                "local": [bar_w * 0.85, 8.0],
                "clicks": 1,
            })
            assert (fx_id, 0, pkey) in studio._fx_pending_edits
            staged_val = studio._fx_pending_edits[(fx_id, 0, pkey)]
            assert abs(staged_val - orig_val) > 1e-3

            # Mid-drag flush should defer until mouse release (no intermediate Undo spam!)
            assert studio.flush_fx_slider_edits(force=False) == 0
            assert (fx_id, 0, pkey) in studio._fx_pending_edits

            # Release mouse -> marks `_fx_dirty_at = 0.0` so next meter tick commits immediately!
            studio.notebook.handle_event({"type": "pointer_up", "region_id": "fx_bar:0:0", "screen": [120.0, 560.0]})
            assert studio._fx_dirty_at == 0.0

            # Simulate `_meter_push_loop` calling `flush_fx_slider_edits()` (must NOT raise TypeError or snap back!)
            applied = studio.flush_fx_slider_edits(force=False)
            assert applied == 1
            assert not studio._fx_pending_edits
            persisted = float(studio.controller.graph.get(fx_id).payload["modules"][0][pkey])
            assert abs(persisted - staged_val) < 1e-3, f"FX bar snapped back: expected {staged_val}, got {persisted}"
        finally:
            studio._meter_thread = None
    finally:
        studio.close()

