"""Tests for `WRK-077` / `SPEC-075`: Track Instrument Recipes & Revolver Mixer Routing."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from core.graph import ProvenanceGraph
from core.instrument_recipes import (
    INSTRUMENT_RECIPES,
    ROUTING_RECIPES,
    allocate_unique_channel_key,
    find_board_send_targets,
    infer_routing_recipe_for_voice,
    slugify_channel_key,
)
from core.kinds import extract_structural_refs, rewrite_structural_refs
from ui.commands import CommandBus, format_command
from ui.gesso_app import GessoStudioApp
from ui.server import StudioApp


def _setup_studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[StudioApp, CommandBus, Path]:
    rec_path = tmp_path / "recipes.json"
    monkeypatch.setenv("SUPER_STUDIO_RECIPES_PATH", str(rec_path))
    app = StudioApp(tmp_path / "proj")
    bus = CommandBus(app)
    return app, bus, rec_path


def test_core_slug_alloc_infer_and_lane_structural_refs():
    assert slugify_channel_key("Särö-Rhodes #1!") == "saro_rhodes_1"
    assert slugify_channel_key("Öljy & Ääni") == "oljy_aani"
    assert allocate_unique_channel_key("rhodes", ["piano", "rhodes", "rhodes_2"]) == "rhodes_3"

    g = ProvenanceGraph()
    v_voc = g.create_node("voice", {"name": "Laulaja", "role": "vocal", "engine_id": "finnish_svs", "model_ref": "finnish_svs_v3"}, name="Laulaja")
    v_bass = g.create_node("voice", {"name": "Cyber Reese", "role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_reese_bass_v1"}, name="Cyber Reese")
    v_keys = g.create_node("voice", {"name": "Rhodes", "role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_epiano_v1"}, name="Rhodes")
    assert infer_routing_recipe_for_voice(v_voc).id == "vocal"
    assert infer_routing_recipe_for_voice(v_bass).id == "tight_bass"
    assert infer_routing_recipe_for_voice(v_keys).id == "warm_keys"

    # Optional `default_voice_id` omitted when absent (zero v1 hash drift), tracked in structural refs when set
    tr_plain = g.create_node(
        "track",
        {"name": "Plain", "length_bars": 4, "lanes": [{"lane_id": "l1", "label": "P", "default_channel": "piano"}], "clips": [], "automations": []},
    )
    assert "default_voice_id" not in tr_plain.payload["lanes"][0]
    assert extract_structural_refs("track", tr_plain.payload) == ()

    tr_bound = g.create_node(
        "track",
        {
            "name": "Bound",
            "length_bars": 4,
            "lanes": [{"lane_id": "l1", "label": "R", "default_channel": "rhodes", "default_voice_id": v_keys.id}],
            "clips": [],
            "automations": [],
        },
    )
    assert tr_bound.payload["lanes"][0]["default_voice_id"] == v_keys.id
    assert v_keys.id in extract_structural_refs("track", tr_bound.payload)
    rewritten, changed = rewrite_structural_refs("track", tr_bound.payload, v_keys.id, v_bass.id)
    assert changed is True
    assert rewritten["lanes"][0]["default_voice_id"] == v_bass.id


def test_pos01_add_instrument_revolver_voice_custom_name_and_single_undo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    app, bus, _ = _setup_studio(tmp_path, monkeypatch)
    g = app.graph
    tr = g.nodes(kind="track")[0]
    board = g.get_tag_node("project.master")
    assert board is not None

    # Create a custom WASM Rhodes voice
    vres = app.create_node(
        {
            "kind": "voice",
            "name": "Särö-Rhodes",
            "payload": {"name": "Särö-Rhodes", "role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_epiano_v1", "default_params": {}},
        }
    )
    vid = vres["node"]["id"]
    phrases_before = len(list(g.nodes(kind="phrase")))
    lanes_before = len(tr.payload["lanes"])
    ch_before = len(board.payload["channel_ids"])
    nodes_before = len(list(g.nodes()))

    res = bus.execute(
        format_command(
            "track.add_instrument",
            tr.id,
            board=board.id,
            voice=vid,
            recipe="auto",
            name="Särö-Rhodes",
        )
    )
    assert res.ok, res.error
    assert res.data["created_channel"] is True
    assert res.data["created_voice"] is False
    assert res.data["channel_key"] == "saro_rhodes"
    assert res.data["voice_id"] == vid
    # Must NOT create an unwanted empty phrase
    assert len(list(g.nodes(kind="phrase"))) == phrases_before

    tr_now = g.get(tr.id)
    assert len(tr_now.payload["lanes"]) == lanes_before + 1
    new_lane = tr_now.payload["lanes"][-1]
    assert new_lane["label"] == "Särö-Rhodes"
    assert new_lane["default_channel"] == "saro_rhodes"
    assert new_lane["default_voice_id"] == vid

    # Channel created on board with warm_piano FX + auto Room send (starter graph has room send bus)
    bd_now = g.get(board.id)
    assert len(bd_now.payload["channel_ids"]) == ch_before + 1
    ch_node = g.get(res.data["channel_id"])
    assert ch_node.payload["channel_key"] == "saro_rhodes"
    fx_node = g.get(ch_node.payload["fx_chain_node_id"])
    assert fx_node.payload["preset"] == "warm_piano"
    targets = find_board_send_targets(g, board.id)
    if targets.get("room"):
        assert any(s["target_channel_id"] == targets["room"] for s in ch_node.payload["sends"])

    # Subsequent `track.new_phrase` on this lane automatically inherits `default_voice_id`
    pr_res = bus.execute(format_command("track.new_phrase", tr.id, lane=new_lane["lane_id"], beat=0, bars=2, open=False))
    assert pr_res.ok, pr_res.error
    assert pr_res.data["voice_id"] == vid

    # Verify single-step Undo of `track.add_instrument` directly on a fresh call
    undo_depth = len(g._undo_stack)
    lanes_pre = len(g.get(tr.id).payload["lanes"])
    ch_pre = len(g.get(board.id).payload["channel_ids"])
    nodes_pre = len(list(g.nodes()))
    res2 = bus.execute(
        format_command("track.add_instrument", tr.id, board=board.id, voice=vid, recipe="lead_space", name="Lead Rhodes")
    )
    assert res2.ok, res2.error
    assert len(g._undo_stack) == undo_depth + 1
    assert len(g.get(tr.id).payload["lanes"]) == lanes_pre + 1
    assert len(g.get(board.id).payload["channel_ids"]) == ch_pre + 1

    # ONE single Undo reverts the entire `track.add_instrument` (lane + channel + gain/pan/fx/sends)!
    assert bus.execute("history.undo").ok
    assert len(g.get(tr.id).payload["lanes"]) == lanes_pre
    assert len(g.get(board.id).payload["channel_ids"]) == ch_pre
    assert len(list(g.nodes())) == nodes_pre


def test_pos02_route_existing_lane_and_create_missing_channel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    app, bus, _ = _setup_studio(tmp_path, monkeypatch)
    g = app.graph
    tr = g.nodes(kind="track")[0]
    board = g.get_tag_node("project.master")
    assert board is not None

    r_add = bus.execute(format_command("track.add_lane", tr.id, label="Synth Pad", channel="synth_pad"))
    assert r_add.ok
    lid = g.get(tr.id).payload["lanes"][-1]["lane_id"]
    ch_before = len(g.get(board.id).payload["channel_ids"])

    # Route + create missing channel in 1 Undo step
    r_route = bus.execute(
        format_command("track.route_lane", tr.id, lane_id=lid, channel="synth_pad", board=board.id, create_channel=True)
    )
    assert r_route.ok, r_route.error
    assert r_route.data["created_channel"] is True
    assert len(g.get(board.id).payload["channel_ids"]) == ch_before + 1
    assert g.get(r_route.data["channel_id"]).payload["channel_key"] == "synth_pad"

    # Single Undo removes the created channel cleanly
    assert bus.execute("history.undo").ok
    assert len(g.get(board.id).payload["channel_ids"]) == ch_before


def test_pos03_save_and_reuse_custom_recipe_and_fail_closed_neg_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    app, bus, rec_path = _setup_studio(tmp_path, monkeypatch)
    g = app.graph
    tr = g.nodes(kind="track")[0]
    board = g.get_tag_node("project.master")
    assert board is not None

    # Built-in full-stack recipe creates Voice + Channel + Lane with custom name override
    r_full = bus.execute(
        format_command("track.add_instrument", tr.id, board=board.id, recipe="warm_rhodes", name="Kertosäe Rhodes", channel="my_rhodes")
    )
    assert r_full.ok, r_full.error
    assert r_full.data["created_voice"] is True
    assert r_full.data["created_channel"] is True
    assert r_full.data["channel_key"] == "my_rhodes"
    lid = r_full.data["lane_id"]
    ch_node = g.get(r_full.data["channel_id"])
    # Add custom Leslie-style FX module to channel FX chain before saving recipe
    fx_id = ch_node.payload["fx_chain_node_id"]
    fxp = g.get(fx_id).payload_copy()
    fxp["modules"] = [*fxp["modules"], {"type": "drive", "enabled": True, "amount": 0.77}]
    app.update_node(fx_id, {"payload": fxp})

    # Save as reusable custom recipe
    r_save = bus.execute(format_command("recipe.save", tr.id, lane_id=lid, name="Oma Särö-Rhodes", board=board.id))
    assert r_save.ok, r_save.error
    rec_id = r_save.data["recipe"]["id"]
    assert rec_path.exists()
    assert any(m.get("type") == "drive" and float(m.get("amount", 0)) == pytest.approx(0.77) for m in r_save.data["recipe"]["fx_modules"])

    # Reuse custom recipe in a brand-new project!
    app2 = StudioApp(tmp_path / "proj2")
    bus2 = CommandBus(app2)
    tr2 = app2.graph.nodes(kind="track")[0]
    bd2 = app2.graph.get_tag_node("project.master")
    r_reuse = bus2.execute(format_command("track.add_instrument", tr2.id, board=bd2.id, recipe=rec_id, name="Uusi Rhodes"))
    assert r_reuse.ok, r_reuse.error
    assert r_reuse.data["created_voice"] is True
    ch2 = app2.graph.get(r_reuse.data["channel_id"])
    fx2 = app2.graph.get(ch2.payload["fx_chain_node_id"])
    assert any(m.get("type") == "drive" and float(m.get("amount", 0)) == pytest.approx(0.77) for m in fx2.payload["modules"])

    # NEG-01: unknown recipe & deleting built-in recipe fail closed with zero mutations
    nodes_snap = len(list(app2.graph.nodes()))
    assert not bus2.execute(format_command("track.add_instrument", tr2.id, recipe="nonexistent_recipe")).ok
    assert len(list(app2.graph.nodes())) == nodes_snap
    assert not bus2.execute("recipe.delete warm_rhodes").ok
    assert bus2.execute(format_command("recipe.delete", rec_id)).ok
    assert len(ROUTING_RECIPES) >= 6 and len(INSTRUMENT_RECIPES) >= 10


def test_gesso_headless_inst_modal_and_mixer_routing_bar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SUPER_STUDIO_RECIPES_PATH", str(tmp_path / "ui_recipes.json"))
    studio = GessoStudioApp(tmp_path / "ui_proj", enable_audio=False)
    gesso = studio.gesso
    tr = studio.controller.graph.nodes(kind="track")[0]
    studio.run_command(format_command("view.focus", tr.id, open_editor=True), toast=False)
    # Add an unrouted lane so we verify both dropdown AND `+ Ch` button visually
    studio.run_command(format_command("track.add_lane", tr.id, label="Uusi Syna", channel="uusi_syna"), toast=False)
    studio._tr_selected_lane_id = studio.controller.graph.get(tr.id).payload["lanes"][-1]["lane_id"]

    with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
        Path("/tmp/wrk077_track_routing_bar.png").write_bytes(ui.render_png())

        # Click real `+ Inst` button in Track top bar (opens modal on Revolver Voice tab)
        ui.click(586.0, 101.0)
        assert studio.show_inst_modal is True
        Path("/tmp/wrk077_inst_modal_revolver.png").write_bytes(ui.render_png())

        # Save custom recipe for selected lane, then click `★ Recipes` tab inside modal
        studio.run_command(format_command("recipe.save", tr.id, lane_id=studio._tr_selected_lane_id, name="Oma Syna"), toast=False)
        ui.click(760.0, 198.0)  # right half of segmented_tabs `inst_modal_tabs`
        assert studio._inst_tab == "recipes"
        Path("/tmp/wrk077_inst_modal_recipes.png").write_bytes(ui.render_png())

        # Click modal close `×` button (`mx + mw - 40 + 13`, `my + 10 + 12`)
        ui.click(883.0, 148.0)
        assert studio.show_inst_modal is False

        # Click Revolver `◈ Voice` chamber to inspect Voice Editor `→ Track` button
        ui.click(235.0, 65.0)
        assert studio._focal_node() is not None and studio._focal_node().kind == "voice"
        Path("/tmp/wrk077_voice_add_to_track.png").write_bytes(ui.render_png())
