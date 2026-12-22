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
