"""Tests for SPEC-083 / WRK-090: Cross-Project Asset Crate, Import & Origin Provenance Tag (`↖ <project>`)."""
from __future__ import annotations

import json
from pathlib import Path
import wave
import numpy as np
import pytest

from engine.project_import import import_node_from_project, list_project_assets
from ui.gesso_app import GessoStudioApp
from ui.server import StudioApp


def _write_tiny_wav(path: Path, sr: int = 24000, sec: float = 0.25) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(sr * sec)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = (0.25 * np.sin(2.0 * np.pi * 440.0 * t) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(sig.tobytes())


def _seed_source_project(proj_dir: Path) -> dict[str, str]:
    app = StudioApp(proj_dir, engines={})
    g = app.graph
    # Title
    t_res = app.create_node({"kind": "text", "name": "Project Title", "payload": {"role": "title", "value": "Noir Source Song"}})
    app.bind_tag({"tag": "project.title", "node_id": t_res["node"]["id"]})
    # Phrase with private automation curve
    c_res = app.create_node({
        "kind": "curve",
        "name": "Cutoff Sweep",
        "payload": {
            "name": "Cutoff Sweep",
            "unit": "norm",
            "points": [{"beat": "0", "value": "0.2"}, {"beat": "8", "value": "0.8"}],
        },
    })
    cid = str(c_res["node"]["id"])
    p_res = app.create_node({
        "kind": "phrase",
        "name": "Midnight Rhodes Motif",
        "payload": {
            "name": "Midnight Rhodes Motif",
            "length_bars": "4",
            "language": "",
            "lyrics_text": "",
            "notes": [
                {"pitch": 60, "start_beat": "0", "dur_beats": "2", "velocity": 80},
                {"pitch": 63, "start_beat": "0", "dur_beats": "2", "velocity": 78},
                {"pitch": 67, "start_beat": "0", "dur_beats": "2", "velocity": 82},
            ],
            "automations": [{"param": "knob.cutoff", "curve_node_id": cid}],
        },
    })
    pid = str(p_res["node"]["id"])
    # Voice (WASM synth)
    v_res = app.create_node({
        "kind": "voice",
        "name": "Smoky Rhodes",
        "payload": {
            "name": "Smoky Rhodes",
            "role": "instrument",
            "engine_id": "wasm_synth",
            "model_ref": "gestate_epiano_v1",
            "params": {"warmth": 0.8},
        },
    })
    vid = str(v_res["node"]["id"])
    # Realization (content-addressed WAV audio take `audio/<sha>.wav`)
    import hashlib
    tmp_wav = proj_dir / "audio" / "_tmp_seed.wav"
    _write_tiny_wav(tmp_wav)
    sha = hashlib.sha256(tmp_wav.read_bytes()).hexdigest()
    tmp_wav.rename(proj_dir / "audio" / f"{sha}.wav")
    r_res = app.create_node({
        "kind": "realization",
        "name": "Noir Rim Take",
        "payload": {
            "audio_sha256": sha,
            "sample_rate": 24000,
            "duration_sec": "0.25",
        },
    })
    rid = str(r_res["node"]["id"])
    # FX chain
    fx_res = app.create_node({
        "kind": "fx_chain",
        "name": "Midnight Club FX",
        "payload": {"modules": [{"enabled": True, "type": "hpf", "freq_hz": 120}, {"enabled": True, "type": "room", "wet": 0.35, "decay_sec": 2.2}], "preset": "club"},
    })
    fxid = str(fx_res["node"]["id"])
    return {"phrase": pid, "voice": vid, "realization": rid, "fx_chain": fxid, "curve": cid}


def test_wrk090_import_engine_files_curves_origin_tag_and_undo(tmp_path: Path) -> None:
    """SPEC-083 POS/NEG: Importing phrases, voices, WAV takes & FX chains copies files, clones curves, stamps `imported_from` & undoes in 1 step."""
    src_dir = tmp_path / "noir_source"
    dst_dir = tmp_path / "target_song"
    ids = _seed_source_project(src_dir)
    dst_app = StudioApp(dst_dir, engines={})

    # 1. Read-only inspection lists all importable assets cleanly
    info = list_project_assets(src_dir)
    assert info["project"] == "noir_source"
    assert info["project_name"] == "Noir Source Song"
    found_ids = {a["id"] for a in info["assets"]}
    assert {ids["phrase"], ids["voice"], ids["realization"], ids["fx_chain"]} <= found_ids

    # 2. Import phrase -> clones private automation curve & stamps `imported_from`
    before_count = len(dst_app.graph.nodes())
    imp_p = import_node_from_project(dst_app.graph, dst_dir, src_dir, ids["phrase"])
    new_p = imp_p["node"]
    assert new_p.kind == "phrase" and new_p.is_editable
    assert new_p.metadata["imported_from"]["project"] == "noir_source"
    assert new_p.metadata["imported_from"]["node_id"] == ids["phrase"]
    assert len(imp_p["cloned_aux_ids"]) == 1
    assert new_p.payload["automations"][0]["curve_node_id"] == imp_p["cloned_aux_ids"][0]
    assert imp_p["cloned_aux_ids"][0] in dst_app.graph

    # 1-step Undo removes both the imported phrase AND its cloned private curve!
    assert dst_app.graph.undo()
    assert len(dst_app.graph.nodes()) == before_count
    assert new_p.id not in dst_app.graph

    # 3. Import WAV realization -> copies `audio/<sha>.wav` into target `audio/` folder & stamps `imported_from`
    imp_r = import_node_from_project(dst_app.graph, dst_dir, src_dir, ids["realization"])
    new_r = imp_r["node"]
    assert new_r.kind == "realization"
    assert new_r.metadata["imported_from"]["project"] == "noir_source"
    assert len(imp_r["copied_files"]) == 1
    copied_p = dst_dir / "audio" / f"{new_r.payload['audio_sha256']}.wav"
    assert copied_p.is_file() and copied_p.stat().st_size > 100

    # 4. Import voice & FX chain
    imp_v = import_node_from_project(dst_app.graph, dst_dir, src_dir, ids["voice"])
    assert imp_v["node"].payload["model_ref"] == "gestate_epiano_v1"
    assert imp_v["node"].metadata["imported_from"]["project"] == "noir_source"
    imp_fx = import_node_from_project(dst_app.graph, dst_dir, src_dir, ids["fx_chain"])
    assert len(imp_fx["node"].payload["modules"]) == 2

    # 5. NEG: Missing project or missing node fails closed without mutating target graph
    cnt_now = len(dst_app.graph.nodes())
    with pytest.raises((FileNotFoundError, ValueError)):
        import_node_from_project(dst_app.graph, dst_dir, tmp_path / "does_not_exist", "phrase_0001")
    with pytest.raises(KeyError):
        import_node_from_project(dst_app.graph, dst_dir, src_dir, "phrase_9999")
    assert len(dst_app.graph.nodes()) == cnt_now


def test_wrk090_gesso_projects_crate_modal_and_origin_badges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """WRK-090 UI: `Projects` modal `↓ Pull` Asset Crate pulls assets into active song & renders `↖` origin tags in Outliner + DAG cards."""
    projects_root = tmp_path / "projects"
    projects_root.mkdir()
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(projects_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    src_dir = projects_root / "noir_source"
    cur_dir = projects_root / "active_song"
    _seed_source_project(src_dir)

    with GessoStudioApp(cur_dir, enable_audio=False) as studio:
        gesso = studio.gesso

        def _click(ui_sess, wid: str) -> dict:
            msgs = studio.notebook.build_update_messages()
            ui_sess.apply(msgs)
            wm = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert wid in wm, f"Widget `{wid}` not found in {sorted(wm)}"
            r = wm[wid]["rect"]
            ui_sess.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            return wm

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Open Projects modal
            _click(ui, "btn_open_projects")
            assert studio.show_projects_modal is True

            # Find non-active `noir_source` row and click its `↓ Pull` button
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            pull_idx = next(i for i, p in enumerate(studio._proj_visible_paths) if Path(p).name == "noir_source")
            _click(ui, f"btn_proj_pull_{pull_idx}")
            assert Path(studio._proj_import_src_path).name == "noir_source"

            # Filter to Phrases (`♪ Phr`) & capture Crate Modal PNG!
            _click(ui, "btn_proj_imp_kind_phrase")
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk090_project_import_crate.png").write_bytes(ui.render_png())

            # Click `+ Pull` on `Midnight Rhodes Motif`
            target_idx = next(
                i for i, nid in enumerate(studio._proj_imp_visible_ids)
                if any(a["id"] == nid and a["name"] == "Midnight Rhodes Motif" for a in studio._proj_import_assets)
            )
            _click(ui, f"btn_proj_imp_pull_{target_idx}")
            pulled = [n for n in studio.controller.graph.nodes(kind="phrase") if (n.metadata or {}).get("imported_from")]
            assert len(pulled) == 1
            assert pulled[0].metadata["imported_from"]["project"] == "noir_source"
            assert "✓ Pulled" in studio._proj_imp_status

            # Close modal and open Graph Canvas (`view.lineage`) to verify `↖ noir_source` badge in BOTH Outliner & DAG cards!
            _click(ui, "btn_close_projects")
            studio.run_command("view.lineage")
            studio.show_outliner = True
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk090_origin_badge_dag.png").write_bytes(ui.render_png())


def test_seed_project_flag_song_info_projects_modal_and_album_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seed / Source checkbox in Song Info (`#project.seed`), Projects modal filter/badge, and album catalog exclusion."""
    from engine.project_io import list_projects
    from tools.album_status import build_inventory
    from ui.commands import CommandBus

    projs_root = tmp_path / "projects"
    albums_root = tmp_path / "albums"
    projs_root.mkdir(parents=True)
    albums_root.mkdir(parents=True)
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(projs_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    seed_dir = projs_root / "noir_bossa_kit"
    song_dir = projs_root / "midnight_bossa_song"
    _seed_source_project(seed_dir)
    _seed_source_project(song_dir)

    # Add a clip to both so both would otherwise show up in `uncollected`
    for d, title in ((seed_dir, "Noir Bossa Starter Kit"), (song_dir, "Midnight Bossa Song")):
        c = StudioApp(d, engines={})
        c.command_set_project_text("project.title", title, role="project_title", default_name="Song Title")
        phr = c.graph.nodes(kind="phrase")[0]
        tr = c.graph.nodes(kind="track")[0]
        p = tr.payload_copy()
        p["clips"] = [{"id": "c1", "source_node_id": phr.id, "start_beat": "0", "lane": 0}]
        c.update_node(tr.id, {"payload": p})

    # Before flagging: both appear in `uncollected`
    inv_before = build_inventory(projs_root, albums_root)
    assert {p["dir_name"] for p in inv_before["uncollected"]} == {"noir_bossa_kit", "midnight_bossa_song"}
    assert inv_before["counts"]["seed_sources"] == 0

    # Mark `noir_bossa_kit` via CommandBus `project.set_seed`
    seed_ctrl = StudioApp(seed_dir, engines={})
    bus = CommandBus(seed_ctrl)
    r1 = bus.execute("project.set_seed true")
    assert r1.ok and "Seed / Source" in r1.summary
    assert seed_ctrl.graph.resolve_tag("project.seed").as_text() == "true"

    # `list_projects` reports `is_seed=True` for `noir_bossa_kit`, `False` for `midnight_bossa_song`
    listed = {p["dir_name"]: p for p in list_projects(projs_root, current_dir=seed_dir)}
    assert listed["noir_bossa_kit"]["is_seed"] is True
    assert listed["midnight_bossa_song"]["is_seed"] is False

    # `tools/album_status.py` excludes `noir_bossa_kit` from `uncollected` and lists it in `seed_sources`
    inv_after = build_inventory(projs_root, albums_root)
    assert [p["dir_name"] for p in inv_after["uncollected"]] == ["midnight_bossa_song"]
    assert [p["dir_name"] for p in inv_after["seed_sources"]] == ["noir_bossa_kit"]
    assert inv_after["counts"]["seed_sources"] == 1

    # Undo restores non-seed state cleanly
    r_undo = bus.execute("history.undo")
    assert r_undo.ok
    assert seed_ctrl.graph.get_tag_node("project.seed") is None

    # Headless Gesso verification: Song Info checkbox toggle + Projects modal `✦SEED` badge & filter
    with GessoStudioApp(seed_dir, enable_audio=False) as studio:
        gesso = studio.gesso

        def _click(ui_sess, wid: str):
            msgs = studio.notebook.build_update_messages()
            ui_sess.apply(msgs)
            wm = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert wid in wm, f"Widget `{wid}` not found in {sorted(wm)}"
            r = wm[wid]["rect"]
            ui_sess.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            return wm

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Open Song Info (`¶`) modal and toggle the Seed/Source checkbox ON
            _click(ui, "btn_toggle_song_info")
            assert studio.show_song_info is True
            assert studio._is_seed_project() is False
            _click(ui, "btn_song_info_seed")
            assert studio._is_seed_project() is True
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk090_song_info_seed_toggle.png").write_bytes(ui.render_png())

            # Close Song Info and open Projects modal -> verify `✦SEED` badge + All/Songs/Seeds filter!
            _click(ui, "btn_song_info_save")
            _click(ui, "btn_open_projects")
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk090_projects_seed_badge.png").write_bytes(ui.render_png())

            assert len(studio._filtered_projects()) == 2
            _click(ui, "btn_proj_seed_mode")  # -> songs
            assert studio._proj_seed_mode == "songs"
            assert [p["dir_name"] for p in studio._filtered_projects()] == ["midnight_bossa_song"]
            _click(ui, "btn_proj_seed_mode")  # -> seeds
            assert studio._proj_seed_mode == "seeds"
            assert [p["dir_name"] for p in studio._filtered_projects()] == ["noir_bossa_kit"]
            _click(ui, "btn_proj_seed_mode")  # -> all
            assert studio._proj_seed_mode == "all"
            assert len(studio._filtered_projects()) == 2


def test_wrk090_pre_pull_preview_and_take_brings_source_phrase(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """WRK-090+: Pre-pull `▶`/`■` audition, `✓ Pulled` guard, AND pulling a derived Take brings Phrase + Voice & stays live-recomputable."""
    from engine.project_import import render_import_asset_preview
    from engine.wasm_synth_engine import WasmSynthEngine

    projs_root = tmp_path / "projects"
    projs_root.mkdir(parents=True)
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(projs_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    src_dir = projs_root / "bossa_src"
    ids = _seed_source_project(src_dir)

    # Link the source realization take to its source phrase + voice + bpm + key via canonical `audio.render.wasm_synth`!
    src_app = StudioApp(src_dir, engines={})
    rz = src_app.graph.get(ids["realization"])
    p_node = src_app.graph.get(ids["phrase"])
    v_node = src_app.graph.get(ids["voice"])
    bpm_n = src_app.graph.get_tag_node("project.bpm")
    key_n = src_app.graph.get_tag_node("project.key")
    deriv_inputs = {"phrase": p_node.id, "voice": v_node.id}
    if bpm_n is not None:
        deriv_inputs["bpm"] = bpm_n.id
    if key_n is not None:
        deriv_inputs["key"] = key_n.id
    deriv_take = src_app.graph.derive(
        "audio.render.wasm_synth",
        deriv_inputs,
        "realization",
        dict(rz.payload),
        output_key="audio",
        params={"seed": 42, "sample_rate": 48000, "section_name": "Bossa Rhodes Take"},
        name="Bossa Rhodes Take",
    )
    src_app._save()

    # 1. Pre-pull audition works read-only across all 4 audible asset kinds (phrase, voice, realization, fx_chain)
    for k in ("phrase", "voice", "realization", "fx_chain"):
        prev = render_import_asset_preview(src_dir, ids[k], sample_rate=24000, max_sec=3.0)
        pcm = prev["audio"]
        assert pcm.ndim == 2 and pcm.shape[1] == 2
        assert len(pcm) > 1000
        assert float(np.max(np.abs(pcm))) > 0.01, f"Preview for `{k}` was silent!"
        assert prev["duration_sec"] > 0.1
        assert prev["label"]
    # Non-audible kind (`curve`) fails cleanly
    with pytest.raises(ValueError):
        render_import_asset_preview(src_dir, ids["curve"])

    # 2. Pulling `deriv_take` automatically pulls its companion source `phrase` (+ private curve) AND `voice` as a LIVE recomputable derivation!
    dst_dir = projs_root / "new_bossa_song"
    dst_app = StudioApp(dst_dir, engines={"wasm_synth": WasmSynthEngine()})
    before_ids = {n.id for n in dst_app.graph.nodes()}
    imp = import_node_from_project(dst_app.graph, dst_dir, src_dir, deriv_take.id)
    new_take = imp["node"]
    comp_phr = imp["companion_phrase"]
    comp_voice = imp["companion_voice"]
    assert new_take.is_derived is True
    assert comp_phr is not None and imp["companion_phrase_created"] is True
    assert comp_voice is not None and imp["companion_voice_created"] is True
    assert comp_phr.kind == "phrase" and comp_phr.name == "Midnight Rhodes Motif"
    assert comp_voice.kind == "voice" and comp_voice.name == "Smoky Rhodes"
    assert comp_phr.metadata["imported_from"]["project"] == "bossa_src"
    assert comp_phr.metadata["imported_from"]["node_id"] == p_node.id
    assert comp_voice.metadata["imported_from"]["project"] == "bossa_src"
    assert comp_voice.metadata["imported_from"]["node_id"] == v_node.id
    assert not dst_app.graph.is_stale(new_take.id)
    # Companion phrase's private automation curve was ALSO cloned & remapped!
    assert len(comp_phr.payload.get("automations") or ()) == 1
    comp_cid = comp_phr.payload["automations"][0]["curve_node_id"]
    assert comp_cid in dst_app.graph and comp_cid != ids["curve"]

    # Editing the imported companion phrase marks the imported take STALE -> `recompute_node` re-renders it cleanly!
    old_sha = str(new_take.payload["audio_sha256"])
    pp = comp_phr.payload_copy()
    pp["notes"] = [dict(nt, pitch=int(nt["pitch"]) + 2) for nt in pp["notes"]]
    dst_app.graph.update_node(comp_phr.id, pp)
    assert dst_app.graph.is_stale(new_take.id) is True
    rep = dst_app.runner.recompute_node(dst_app.graph, new_take.id)
    assert new_take.id in rep.refreshed_ids
    assert dst_app.graph.is_stale(new_take.id) is False
    recomputed_take = dst_app.graph.get(new_take.id)
    assert str(recomputed_take.payload["audio_sha256"]) != old_sha
    assert (dst_dir / "audio" / f"{recomputed_take.payload['audio_sha256']}.wav").is_file()

    # Undo recompute + undo phrase edit -> back to pulled state, then test deduplication on 2nd pull & 1-step Undo!
    assert dst_app.graph.undo() is True
    assert dst_app.graph.undo() is True
    phr_cnt_before_2nd = len(dst_app.graph.nodes(kind="phrase"))
    voi_cnt_before_2nd = len(dst_app.graph.nodes(kind="voice"))
    imp2 = import_node_from_project(dst_app.graph, dst_dir, src_dir, deriv_take.id)
    assert imp2["companion_phrase"] is not None and imp2["companion_phrase"].id == comp_phr.id
    assert imp2["companion_voice"] is not None and imp2["companion_voice"].id == comp_voice.id
    assert imp2["companion_phrase_created"] is False
    assert imp2["companion_voice_created"] is False
    assert len(dst_app.graph.nodes(kind="phrase")) == phr_cnt_before_2nd
    assert len(dst_app.graph.nodes(kind="voice")) == voi_cnt_before_2nd
    assert dst_app.graph.undo() is True  # undo 2nd pull

    # 1-step Undo removes the take, its companion phrase + curve, AND its companion voice atomically!
    assert dst_app.graph.undo() is True
    assert {n.id for n in dst_app.graph.nodes()} == before_ids

    # 3. Headless Gesso verification: `▶`/`■` preview, `✓ Pulled` on Take + Phrase + Voice, `+ Again?` guard, & Local Lineage DAG!
    with GessoStudioApp(dst_dir, enable_audio=False) as studio:
        gesso = studio.gesso

        def _click(ui_sess, wid: str):
            msgs = studio.notebook.build_update_messages()
            ui_sess.apply(msgs)
            wm = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert wid in wm, f"Widget `{wid}` not found in {sorted(wm)}"
            r = wm[wid]["rect"]
            ui_sess.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            return wm

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            _click(ui, "btn_open_projects")
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            pull_idx = next(i for i, p in enumerate(studio._proj_visible_paths) if Path(p).name == "bossa_src")
            _click(ui, f"btn_proj_pull_{pull_idx}")

            # Click `▶` on the first visible asset -> starts playing, switches button to `■`, updates status!
            _click(ui, "btn_proj_imp_play_0")
            assert studio._proj_imp_playing_id == studio._proj_imp_visible_ids[0]
            assert studio.is_playing is True
            assert "▶ Playing:" in studio._proj_imp_status
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk090_crate_preview_playing.png").write_bytes(ui.render_png())

            # Click `■` again -> stops preview cleanly
            _click(ui, "btn_proj_imp_play_0")
            assert studio._proj_imp_playing_id == ""
            assert studio.is_playing is False

            # Switch to `◎ Take` tab and pull `Bossa Rhodes Take` -> brings companion Phrase + Voice!
            _click(ui, "btn_proj_imp_kind_realization")
            ui.apply(studio.notebook.build_update_messages())
            take_idx = next(
                i for i, nid in enumerate(studio._proj_imp_visible_ids)
                if nid == deriv_take.id
            )
            _click(ui, f"btn_proj_imp_pull_{take_idx}")
            assert "+ phrase" in studio._proj_imp_status and "+ voice" in studio._proj_imp_status

            # Verify already-pulled guard: Take, companion Phrase, AND companion Voice ALL show `✓ Pulled` in the Crate!
            _click(ui, "btn_proj_imp_kind_all")
            msgs_after = studio.notebook.build_update_messages()
            ui.apply(msgs_after)
            wm_after = {w["id"]: w for w in msgs_after[-1]["doc"]["widgets"]}
            phr_idx = studio._proj_imp_visible_ids.index(p_node.id)
            voi_idx = studio._proj_imp_visible_ids.index(v_node.id)
            tk_idx = studio._proj_imp_visible_ids.index(deriv_take.id)
            assert wm_after[f"btn_proj_imp_pull_{phr_idx}"]["label"] == "✓ Pulled"
            assert wm_after[f"btn_proj_imp_pull_{voi_idx}"]["label"] == "✓ Pulled"
            assert wm_after[f"btn_proj_imp_pull_{tk_idx}"]["label"] == "✓ Pulled"
            Path("/tmp/wrk090_crate_already_pulled.png").write_bytes(ui.render_png())

            # First click on `✓ Pulled` arms `+ Again?` without duplicating!
            node_cnt_before_guard = len(studio.controller.graph.nodes())
            _click(ui, f"btn_proj_imp_pull_{voi_idx}")
            assert len(studio.controller.graph.nodes()) == node_cnt_before_guard
            assert studio._proj_imp_confirm_dup_id == v_node.id
            msgs_arm = studio.notebook.build_update_messages()
            ui.apply(msgs_arm)
            wm_arm = {w["id"]: w for w in msgs_arm[-1]["doc"]["widgets"]}
            assert wm_arm[f"btn_proj_imp_pull_{voi_idx}"]["label"] == "+ Again?"

            # Close modal and open Local Lineage DAG -> shows real Derivation edges (Phrase + Voice + BPM + Key -> Take)!
            _click(ui, "btn_close_projects")
            studio.run_command("view.lineage")
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk090_take_with_companion_phrase_dag.png").write_bytes(ui.render_png())


def test_wrk090_bpm_mismatch_marks_pulled_take_stale_and_syncs_cleanly(tmp_path: Path) -> None:
    """Pulling a 100 BPM take into a 120 BPM song marks it honestly STALE; either `recompute_node` syncs to 120 BPM OR setting `#bpm 100` makes it FRESH."""
    from engine.wasm_synth_engine import WasmSynthEngine

    src_dir = tmp_path / "kit_100bpm"
    ids = _seed_source_project(src_dir)
    src_app = StudioApp(src_dir, engines={})
    # Set source project BPM = 100
    src_bpm = src_app.graph.get_tag_node("project.bpm")
    sp = src_bpm.payload_copy()
    sp["value"] = "100"
    src_app.graph.update_node(src_bpm.id, sp)
    rz = src_app.graph.get(ids["realization"])
    deriv_take = src_app.graph.derive(
        "audio.render.wasm_synth",
        {"phrase": ids["phrase"], "voice": ids["voice"], "bpm": src_bpm.id},
        "realization",
        dict(rz.payload),
        output_key="audio",
        params={"seed": 42, "sample_rate": 48000, "section_name": "Bossa 100"},
        name="Bossa 100 Take",
    )
    src_app._save()

    # Target project is at default 120 BPM
    dst_dir = tmp_path / "song_120bpm"
    dst_app = StudioApp(dst_dir, engines={"wasm_synth": WasmSynthEngine()})
    imp = import_node_from_project(dst_app.graph, dst_dir, src_dir, deriv_take.id)
    tk = imp["node"]
    assert imp["bpm_mismatch"] == ("100", "120")
    assert dst_app.graph.is_stale(tk.id) is True

    # Path B: Changing target song's `#project.bpm` to 100 makes the take immediately FRESH (0 re-render needed)!
    dst_bpm = dst_app.graph.get_tag_node("project.bpm")
    dp100 = dst_bpm.payload_copy()
    dp100["value"] = "100"
    dst_app.graph.update_node(dst_bpm.id, dp100)
    assert dst_app.graph.is_stale(tk.id) is False

    # Path A: Changing target song's `#project.bpm` back to 120 makes it STALE -> `recompute_node` syncs to 120 BPM!
    dp120 = dst_bpm.payload_copy()
    dp120["value"] = "120"
    dst_app.graph.update_node(dst_bpm.id, dp120)
    assert dst_app.graph.is_stale(tk.id) is True
    rep = dst_app.runner.recompute_node(dst_app.graph, tk.id)
    assert tk.id in rep.refreshed_ids
    assert dst_app.graph.is_stale(tk.id) is False


def test_bug097_dangling_voice_caption_node_id_stripped_and_original_bpm_displayed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """BUG-097: Imported voices inline & strip source `caption_node_id`, runner tolerates legacy dangling refs, and Take Inspector shows original BPM."""
    from engine.wasm_synth_engine import WasmSynthEngine

    projs_root = tmp_path / "projects"
    projs_root.mkdir(parents=True)
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(projs_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    src_dir = projs_root / "kit_100bpm_cap"
    ids = _seed_source_project(src_dir)
    src_app = StudioApp(src_dir, engines={})
    # Set source BPM = 100 and attach an external `caption_node_id` on the source voice (exact `BUG-097` setup!)
    src_bpm = src_app.graph.get_tag_node("project.bpm")
    sp = src_bpm.payload_copy()
    sp["value"] = "100"
    src_app.graph.update_node(src_bpm.id, sp)
    cap_txt = src_app.graph.create_node("text", {"value": "Smoky noir Rhodes", "role": "caption"}, name="Voice Caption")
    vp = src_app.graph.get(ids["voice"]).payload_copy()
    vp["caption"] = ""
    vp["caption_node_id"] = cap_txt.id
    src_app.graph.update_node(ids["voice"], vp)
    rz = src_app.graph.get(ids["realization"])
    deriv_take = src_app.graph.derive(
        "audio.render.wasm_synth",
        {"phrase": ids["phrase"], "voice": ids["voice"], "bpm": src_bpm.id},
        "realization",
        dict(rz.payload),
        output_key="audio",
        params={"seed": 42, "sample_rate": 48000, "section_name": "Bossa 100"},
        name="01 Rim Intro",
    )
    src_app._save()

    # 1. `list_project_assets` exposes source BPM & Key
    info = list_project_assets(src_dir)
    assert info["bpm"] == "100"

    # 2. Importing into a 110 BPM project strips `caption_node_id`, inlines `caption`, records `imported_from["bpm"] == "100"`, and recomputes cleanly!
    dst_dir = projs_root / "song_110bpm"
    dst_app = StudioApp(dst_dir, engines={"wasm_synth": WasmSynthEngine()})
    dst_bpm = dst_app.graph.get_tag_node("project.bpm")
    dp110 = dst_bpm.payload_copy()
    dp110["value"] = "110"
    dst_app.graph.update_node(dst_bpm.id, dp110)

    imp = import_node_from_project(dst_app.graph, dst_dir, src_dir, deriv_take.id)
    tk = imp["node"]
    cv = imp["companion_voice"]
    assert cv is not None
    assert "caption_node_id" not in cv.payload
    assert cv.payload.get("caption") == "Smoky noir Rhodes"
    assert tk.metadata["imported_from"]["bpm"] == "100"
    assert dst_app.graph.is_stale(tk.id) is True

    rep = dst_app.runner.recompute_node(dst_app.graph, tk.id)
    assert tk.id in rep.refreshed_ids
    assert dst_app.graph.is_stale(tk.id) is False

    # 3. Defensive runner check: even a legacy voice with a dangling `caption_node_id` recomputes without crashing!
    cv_bad = cv.payload_copy()
    cv_bad["caption_node_id"] = "text_9999_missing"
    dst_app.graph.update_node(cv.id, cv_bad)
    assert dst_app.graph.is_stale(tk.id) is True
    rep2 = dst_app.runner.recompute_node(dst_app.graph, tk.id)
    assert tk.id in rep2.refreshed_ids
    dst_app._save()

    # 4. Headless PNG capture of Take Inspector showing `↖ From: Noir Source Song · 100 BPM · ...` & amber `↻ Sync / Recompute`!
    dp120 = dst_bpm.payload_copy()
    dp120["value"] = "120"
    dst_app.graph.update_node(dst_bpm.id, dp120)
    dst_app._save()
    with GessoStudioApp(dst_dir, enable_audio=False) as studio:
        gesso = studio.gesso
        studio.run_command(f"view.focus {tk.id} open_editor=true")
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/bug097_take_inspector_orig_bpm.png").write_bytes(ui.render_png())


def test_bug112_import_preserves_derived_chord_and_arrange_phrases(tmp_path: Path) -> None:
    """BUG-112: Pulling derived `phrase.chords` and `phrase.arrange` preserves live derivations, upstream text/phrases & 3/4 recompute."""
    from ui.commands import CommandBus

    src_dir = tmp_path / "src_chords"
    dst_dir = tmp_path / "dst_waltz"
    src_app = StudioApp(src_dir, engines={})
    src_bus = CommandBus(src_app)
    assert src_bus.execute('node.set #project.key "A minor"').ok
    r_ch = src_bus.execute('phrase.chords "Am | E7 | G | D | F | C | Dm7 | E7" voicing=smooth')
    assert r_ch.ok
    ch_src_id = str(r_ch.data["node"]["id"])
    r_base = src_bus.execute('phrase.create "Bass Pulse" bars=1')
    assert r_base.ok
    base_src_id = str(r_base.data["node"]["id"])
    assert src_bus.execute(
        f"phrase.set_notes {base_src_id} bars=1 notes='[{{\"pitch\":45,\"start_beat\":0,\"dur_beats\":2,\"velocity\":90}}]'"
    ).ok
    r_arr = src_bus.execute('phrase.arrange name="Bass Follow" bars=8')
    assert r_arr.ok
    arr_src_id = str(r_arr.data["node"]["id"])
    assert src_bus.execute(f"lab.add_block {arr_src_id} phrase={base_src_id} beat=0").ok
    arr_node = src_app.graph.get(arr_src_id)
    blks = list(arr_node.origin.params["blocks"])
    blks[0]["fx"] = [{"id": "fx1", "kind": "follow_chords", "enabled": True, "params": {"mode": "snap_tones", "phrase_id": ch_src_id}}]
    src_app.command_update_procedural_phrase({"node_id": arr_src_id, "params": {"blocks": blks}})

    # Target project in C major
    dst_app = StudioApp(dst_dir, engines={})
    dst_bus = CommandBus(dst_app)
    before_cnt = len(dst_app.graph.nodes())

    # 1. Pull derived `phrase.chords` -> stays live `phrase.chords` with cloned progression text & target `#project.key`!
    imp_ch = import_node_from_project(dst_app.graph, dst_dir, src_dir, ch_src_id)
    ch_dst = imp_ch["node"]
    assert ch_dst.is_derived and ch_dst.origin.command == "phrase.chords"
    prog_ids = ch_dst.origin.inputs.get("progression", ())
    assert len(prog_ids) == 1 and prog_ids[0] in dst_app.graph
    assert dst_app.graph.get(prog_ids[0]).as_text() == "Am | E7 | G | D | F | C | Dm7 | E7"
    assert ch_dst.origin.inputs.get("key") == (dst_app.graph.get_tag_node("project.key").id,)
    # Source key (`A minor`) != target key (`C major`) -> honestly marked STALE until recomputed or meter-switched!
    assert dst_app.graph.is_stale(ch_dst.id) is True

    # Switching imported derived chord phrase to 3/4 immediately recomputes all 8 chords to 3/4 bar starts!
    r_34 = dst_bus.execute(f"phrase.set_meter {ch_dst.id} 3/4")
    assert r_34.ok
    ch_34 = dst_app.graph.get(ch_dst.id)
    assert ch_34.payload.get("time_sig") == "3/4"
    assert sorted({float(n["start_beat"]) for n in ch_34.payload["notes"]}) == [0.0, 3.0, 6.0, 9.0, 12.0, 15.0, 18.0, 21.0]
    assert dst_app.graph.is_stale(ch_dst.id) is False

    # 2. Undo meter change + Undo import -> restores exact original node count cleanly!
    assert dst_app.graph.undo()
    assert dst_app.graph.undo()
    assert len(dst_app.graph.nodes()) == before_cnt

    # 3. Pull derived `phrase.arrange` referencing BOTH `Bass Pulse` AND `phrase.chords` -> remaps all block & FX IDs cleanly!
    imp_arr = import_node_from_project(dst_app.graph, dst_dir, src_dir, arr_src_id)
    arr_dst = imp_arr["node"]
    assert arr_dst.is_derived and arr_dst.origin.command == "phrase.arrange"
    blk0 = arr_dst.origin.params["blocks"][0]
    assert blk0["phrase_id"] in dst_app.graph and blk0["phrase_id"] != base_src_id or dst_app.graph.get(blk0["phrase_id"]).name.startswith("Bass Pulse")
    fx_ch_id = blk0["fx"][0]["params"]["phrase_id"]
    assert fx_ch_id in dst_app.graph
    assert dst_app.graph.get(fx_ch_id).is_derived and dst_app.graph.get(fx_ch_id).origin.command == "phrase.chords"
    # Recomputing the imported `phrase.arrange` succeeds with zero MissingNodeError!
    rep = dst_app.runner.recompute_node(dst_app.graph, arr_dst.id)
    assert arr_dst.id in rep.refreshed_ids

