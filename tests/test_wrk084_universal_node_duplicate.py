"""Tests for `WRK-084` (`SPEC-082`): Universal Node Duplication (`node.duplicate` & DAG right-click `✦ Duplicate as New`)."""
from __future__ import annotations

from pathlib import Path
from ui.commands import CommandBus
from ui.gesso_app import GessoStudioApp
from ui.server import StudioApp


def test_wrk084_duplicate_phrase_voice_track_mixer_and_atomic_undo(tmp_path: Path) -> None:
    app = StudioApp(tmp_path / "proj_dup")
    bus = CommandBus(app)
    g = app.graph

    # 1. Phrase + private automation curve isolation + collision-free numbering + 1-step Undo
    r_ca = bus.execute("phrase.add_auto phrase_piano param=vocal.effort")
    assert r_ca.ok
    orig_p = g.get("phrase_piano")
    orig_curve_id = str((orig_p.payload.get("automations") or [{}])[0]["curve_node_id"])
    n_nodes_before = len(list(g.nodes()))

    r1 = bus.execute("node.duplicate phrase_piano")
    assert r1.ok and r1.data.get("node")
    dup1_id = str(r1.data["node"]["id"])
    dup1 = g.get(dup1_id)
    assert dup1.kind == "phrase"
    assert dup1.name == "Evening Piano Motif (Copy)"
    assert dup1.is_editable
    assert len(dup1.payload["notes"]) == len(orig_p.payload["notes"])
    dup1_curve_id = str((dup1.payload.get("automations") or [{}])[0]["curve_node_id"])
    assert dup1_curve_id != orig_curve_id and dup1_curve_id in g

    # Second duplicate gets `(Copy 2)`, and duplicating `(Copy)` also increments cleanly (never `(Copy) (Copy)`)
    r2 = bus.execute(f"node.duplicate {dup1_id}")
    assert r2.ok
    dup2_id = str(r2.data["node"]["id"])
    assert g.get(dup2_id).name == "Evening Piano Motif (Copy 2)"

    # 1-step Undo removes `dup2` AND its cloned curve atomically!
    dup2_curve_id = str((g.get(dup2_id).payload.get("automations") or [{}])[0]["curve_node_id"])
    assert bus.execute("undo").ok
    assert dup2_id not in g and dup2_curve_id not in g
    assert dup1_id in g and dup1_curve_id in g

    # Undo once more removes `dup1` and its cloned curve back to exact initial node count
    assert bus.execute("undo").ok
    assert len(list(g.nodes())) == n_nodes_before

    # 2. Mix channel isolation: duplicated channel has independent gain/pan/fx_chain/send decimals
    orig_ch = g.get("ch_piano")
    r_ch = bus.execute("node.duplicate ch_piano")
    assert r_ch.ok
    dup_ch = g.get(str(r_ch.data["node"]["id"]))
    assert dup_ch.kind == "mix_channel"
    assert dup_ch.payload["gain_node_id"] != orig_ch.payload["gain_node_id"]
    assert dup_ch.payload["pan_node_id"] != orig_ch.payload["pan_node_id"]
    assert dup_ch.payload["fx_chain_node_id"] != orig_ch.payload["fx_chain_node_id"]
    assert dup_ch.payload["sends"][0]["level_node_id"] != orig_ch.payload["sends"][0]["level_node_id"]

    # 3. Mix board, Voice, Track, Decimal, and derived `phrase.arrange` board all duplicate cleanly
    for nid, exp_kind in [
        ("mix_master", "mix_board"),
        ("voice_piano", "voice"),
        ("track_song", "track"),
        (g.resolve_tag("project.bpm").id, "decimal"),
    ]:
        r_d = bus.execute(f"node.duplicate {nid}")
        assert r_d.ok, f"Failed to duplicate {nid}: {r_d.error}"
        dn = g.get(str(r_d.data["node"]["id"]))
        assert dn.kind == exp_kind and dn.id != nid

    # Derived `phrase.arrange` board stays a native Motif Board in `ƒ Lab`!
    r_bd = bus.execute('phrase.arrange name="My Board" bars=4 seed_phrase=phrase_piano')
    assert r_bd.ok
    bd_id = str(r_bd.data["node"]["id"])
    r_bd_dup = bus.execute(f"node.duplicate {bd_id}")
    assert r_bd_dup.ok
    bd_dup = g.get(str(r_bd_dup.data["node"]["id"]))
    assert bd_dup.is_derived and bd_dup.origin.command == "phrase.arrange"
    assert bd_dup.name == "My Board (Copy)"

    # 4. NEG-01: Unknown node fails closed
    r_bad = bus.execute("node.duplicate does_not_exist_xyz")
    assert not r_bad.ok


def test_wrk084_gesso_dag_context_menu_duplicate_as_new(tmp_path: Path) -> None:
    with GessoStudioApp(tmp_path / "proj_dup_ui", enable_audio=False) as studio:
        gesso = studio.gesso
        assert studio.run_command("view.canvas").ok

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())

            # Open right-click NodeContextMenu on `phrase_piano` in DAG Canvas
            studio.open_context_menu("phrase_piano", 420.0, 220.0)
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            Path("/tmp/wrk084_dag_context_menu_duplicate.png").write_bytes(ui.render_png())

            # Find and click `✦ Duplicate as New` button in the context menu
            dup_wid = next(
                (wid for wid, w in wmap.items() if "Duplicate as New" in str(w.get("label", ""))),
                None,
            )
            assert dup_wid is not None, f"Duplicate button missing from context menu: {[w.get('label') for w in wmap.values()]}"
            r = wmap[dup_wid]["rect"]
            n_phr_before = len(list(studio.controller.graph.nodes(kind="phrase")))
            ui.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())

            n_phr_after = len(list(studio.controller.graph.nodes(kind="phrase")))
            assert n_phr_after == n_phr_before + 1
            assert studio.focal_node_id is not None and studio.focal_node_id != "phrase_piano"
            assert "(Copy)" in studio.controller.graph.get(studio.focal_node_id).name
