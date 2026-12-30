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


def test_bug135_duplicate_derived_phrases_preserves_provenance_and_isolates_subnodes(tmp_path: Path) -> None:
    """BUG-135: `node.duplicate` preserves live `Derivation` on `phrase.arpeggiate`, `phrase.chords`, `phrase.euclidean`, etc. and isolates private sub-nodes."""
    app = StudioApp(tmp_path / "proj_bug135")
    bus = CommandBus(app)
    g = app.graph

    # 1. Derived `phrase.arpeggiate` duplicate keeps its live `Derivation` & swaps source independently!
    r_src2 = bus.execute('phrase.create "Alt Chords" bars=2')
    assert r_src2.ok
    src2_id = str(r_src2.data["node"]["id"])
    for p in (62, 65, 69):
        assert bus.execute(f"note.add {src2_id} beat=0 dur=4 pitch={p}").ok

    r_arp = bus.execute("phrase.arpeggiate phrase_piano pattern=up rate=0.5 octaves=1")
    assert r_arp.ok
    arp_id = str(r_arp.data["node"]["id"])

    r_dup_arp = bus.execute(f"node.duplicate {arp_id}")
    assert r_dup_arp.ok
    dup_arp_id = str(r_dup_arp.data["node"]["id"])
    dup_arp = g.get(dup_arp_id)
    assert dup_arp.is_derived and dup_arp.origin.command == "phrase.arpeggiate"
    assert dup_arp.origin.inputs["phrase"] == ("phrase_piano",)
    assert not g.is_stale(dup_arp_id)

    # Swapping source on duplicated Arp leaves original Arp completely untouched!
    assert bus.execute(f"phrase.edit_derivation {dup_arp_id} phrase={src2_id}").ok
    assert g.get(dup_arp_id).origin.inputs["phrase"] == (src2_id,)
    assert g.get(arp_id).origin.inputs["phrase"] == ("phrase_piano",)

    # 2. Derived `phrase.chords` duplicate preserves `Derivation` AND clones private `progression` text node!
    r_ch = bus.execute('phrase.chords "I | V | vi | IV" bars=4')
    assert r_ch.ok
    ch_id = str(r_ch.data["node"]["id"])
    orig_prog_id = g.get(ch_id).origin.inputs["progression"][0]
    n_before_ch_dup = len(list(g.nodes()))

    r_dup_ch = bus.execute(f"node.duplicate {ch_id}")
    assert r_dup_ch.ok
    dup_ch_id = str(r_dup_ch.data["node"]["id"])
    dup_ch = g.get(dup_ch_id)
    assert dup_ch.is_derived and dup_ch.origin.command == "phrase.chords"
    dup_prog_id = dup_ch.origin.inputs["progression"][0]
    assert dup_prog_id != orig_prog_id
    assert not g.is_stale(dup_ch_id)

    # Editing duplicated chord progression NEVER mutates original chord progression!
    assert bus.execute(f'phrase.edit_derivation {dup_ch_id} progression="ii | V7 | I | vi"').ok
    assert g.get(orig_prog_id).as_text().strip() == "I | V | vi | IV"
    assert g.get(dup_prog_id).as_text().strip() == "ii | V7 | I | vi"

    # Undo edit + Undo duplicate restores exact node count cleanly!
    assert bus.execute("undo").ok
    assert bus.execute("undo").ok
    assert dup_ch_id not in g and dup_prog_id not in g
    assert len(list(g.nodes())) == n_before_ch_dup

    # 3. Derived `phrase.euclidean` duplicate preserves `Derivation` AND clones private `k`/`n`/`rot` decimals!
    r_eu = bus.execute("phrase.euclidean k=5 n=16 rot=0 bars=2")
    assert r_eu.ok
    eu_id = str(r_eu.data["node"]["id"])
    orig_k = g.get(eu_id).origin.inputs["k"][0]
    r_dup_eu = bus.execute(f"node.duplicate {eu_id}")
    assert r_dup_eu.ok
    dup_eu_id = str(r_dup_eu.data["node"]["id"])
    dup_eu = g.get(dup_eu_id)
    assert dup_eu.is_derived and dup_eu.origin.command == "phrase.euclidean"
    assert dup_eu.origin.inputs["k"][0] != orig_k
    assert not g.is_stale(dup_eu_id)

