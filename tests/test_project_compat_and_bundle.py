"""Tests for WRK-034 / SPEC-042: Schema Migration, Frozen v1 Golden Fixtures & Self-Contained Project Bundle."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import zipfile

import numpy as np
import pytest

from core import ProvenanceGraph, SCHEMA_VERSION, SchemaVersionError, migrate_graph_dict
from engine.audio_io import write_audio_file
from engine.bundle import audit_project, bundle_project
from engine.wasm_cartridge import resolve_cartridge, set_project_wasm_search_root
from engine.wasm_fx import resolve_fx_cartridge, set_project_wasm_fx_search_dir
from ui.commands import CommandBus
from ui.server import StudioApp

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "projects"


def test_spec042_pos01_and_neg01_schema_migration_hook_and_future_rejection() -> None:
    """Pure schema migration hook handles legacy untagged files, chained migrations, cycles, and unknown future schemas."""
    g0 = ProvenanceGraph()
    g0.create_node("decimal", {"value": "120"}, node_id="bpm", name="BPM")
    raw_v1 = g0.to_dict()
    assert raw_v1["schema_version"] == SCHEMA_VERSION

    # 1. Missing schema_version (earliest pre-tag dump) upgrades cleanly to v1
    raw_legacy = dict(raw_v1)
    del raw_legacy["schema_version"]
    g_leg = ProvenanceGraph.from_dict(raw_legacy)
    assert g_leg.migration_history == (f"legacy->{SCHEMA_VERSION}",)
    assert str(g_leg.get("bpm").as_decimal()) == "120"

    # 2. Multi-step custom migration `v0a -> v0b -> super-studio-dag-v1`
    raw_v0a = json.loads(json.dumps(raw_v1))
    raw_v0a["schema_version"] = "super-studio-dag-v0a"
    raw_v0a["nodes"][0]["payload"] = {"tempo": "132"}

    def _m_v0a_to_v0b(doc: dict) -> dict:
        for n in doc.get("nodes", []):
            if n.get("kind") == "decimal" and "tempo" in n.get("payload", {}):
                n["payload"]["bpm_legacy"] = n["payload"].pop("tempo")
        return doc

    def _m_v0b_to_v1(doc: dict) -> dict:
        for n in doc.get("nodes", []):
            if n.get("kind") == "decimal" and "bpm_legacy" in n.get("payload", {}):
                n["payload"]["value"] = n["payload"].pop("bpm_legacy")
        return doc

    custom_migs = {
        "super-studio-dag-v0a": ("super-studio-dag-v0b", _m_v0a_to_v0b),
        "super-studio-dag-v0b": (SCHEMA_VERSION, _m_v0b_to_v1),
    }
    g_mig = ProvenanceGraph.from_dict(raw_v0a, migrations=custom_migs)
    assert g_mig.migration_history == (
        "super-studio-dag-v0a->super-studio-dag-v0b",
        f"super-studio-dag-v0b->{SCHEMA_VERSION}",
    )
    assert str(g_mig.get("bpm").as_decimal()) == "132"

    # 3. NEG-01: Unknown future schema version raises SchemaVersionError cleanly
    raw_future = dict(raw_v1)
    raw_future["schema_version"] = "super-studio-dag-v99"
    with pytest.raises(SchemaVersionError, match="super-studio-dag-v99"):
        ProvenanceGraph.from_dict(raw_future)

    # 4. Migration cycle guard raises SchemaVersionError
    cyclic_migs = {
        "v_a": ("v_b", lambda d: d),
        "v_b": ("v_a", lambda d: d),
    }
    with pytest.raises(SchemaVersionError, match="cycle"):
        migrate_graph_dict({"schema_version": "v_a", "nodes": []}, migrations=cyclic_migs)


def test_spec042_pos02_frozen_v1_golden_fixtures_zero_hash_drift(tmp_path: Path) -> None:
    """Every frozen `v1` golden fixture loads with zero schema errors and zero canonical `content_hash` drift."""
    fixture_dirs = sorted(p for p in FIXTURES_DIR.iterdir() if p.is_dir() and (p / "studio.json").is_file())
    assert len(fixture_dirs) >= 3, f"Expected >= 3 golden fixtures in {FIXTURES_DIR}"

    for fdir in fixture_dirs:
        pinned = json.loads((fdir / "expected_hashes.json").read_text(encoding="utf-8"))
        g = ProvenanceGraph.load_json(fdir / "studio.json")
        assert g.migration_history == ()
        g.validate_acyclic()
        assert g.list_tags() == pinned["tags"], f"Tag mismatch in frozen fixture {fdir.name}"

        actual_hashes = {n.id: n.content_hash for n in g.nodes()}
        assert actual_hashes == pinned["node_hashes"], (
            f"Canonical content_hash drift detected in frozen v1 fixture `{fdir.name}`! "
            "Backward-compatibility invariant broken."
        )

        # Also verify opening a copy inside StudioApp preserves every node cleanly
        copy_dir = tmp_path / fdir.name
        shutil.copytree(fdir, copy_dir)
        app = StudioApp(copy_dir)
        assert len(app.graph.nodes()) == len(pinned["node_hashes"])


def test_spec042_pos03_and_neg02_self_contained_bundle_survives_move_and_missing_globals(tmp_path: Path) -> None:
    """Bundling copies external refs + WASM synths + WASM FX, survives deleting externals & moving folder,
    handles missing external files cleanly with warnings, and is 100% idempotent."""
    try:
        # Prepare external voice reference WAV outside project_dir
        ext_dir = tmp_path / "external_voices"
        ext_dir.mkdir()
        ext_wav = ext_dir / "singer_ref.wav"
        write_audio_file(ext_wav, np.zeros((4800, 2), dtype=np.float32), 48000)

        proj_dir = tmp_path / "orig_project"
        app = StudioApp(proj_dir)
        bus = CommandBus(app)

        assert bus.execute(f'voice.update voice_vocal ref="{ext_wav}"').ok
        # Add a voice referencing a missing external file (NEG-02)
        assert bus.execute('voice.create name="MissingRefVoice" engine=finnish_svs ref="/nonexistent/gone_voice.wav"').ok
        # Add WASM synth via `model_ref` AND via `default_params.cartridge_id`
        assert bus.execute('voice.create name="Marimba" engine=wasm_synth cartridge=gestate_marimba_v1').ok
        app.graph.create_node(
            "voice",
            {
                "name": "Bells",
                "engine_id": "wasm_synth",
                "role": "instrument",
                "model_ref": "",
                "default_params": {"cartridge_id": "gestate_bronze_bell_v1"},
            },
            name="Bells",
        )
        # Add WASM FX module to piano channel
        ch_p = app.graph.get("ch_piano")
        fx_p_id = str(ch_p.payload["fx_chain_node_id"])
        assert bus.execute(f"fx.add_module {fx_p_id} type=wasm_fx:gestate_shimmer_reverb_v1").ok
        app._save()

        # 1. Pre-bundle `project.check` reports unbundled external ref, missing ref, WASM synths & WASM FX
        r_chk = bus.execute("project.check")
        assert r_chk.ok
        assert r_chk.data["is_self_contained"] is False
        assert len(r_chk.data["external_reference_paths"]) == 1
        assert len(r_chk.data["missing_reference_paths"]) == 1
        assert set(r_chk.data["unbundled_wasm_synths"]) == {"gestate_marimba_v1", "gestate_bronze_bell_v1"}
        assert r_chk.data["unbundled_wasm_fx"] == ["gestate_shimmer_reverb_v1"]

        # 2. Run `project.bundle zip=true`
        r_bun = bus.execute("project.bundle zip=true")
        assert r_bun.ok
        d_bun = r_bun.data
        assert d_bun["assets_copied"] == 1
        assert d_bun["paths_relativized"] == 1
        assert set(d_bun["wasm_bundled"]) == {"gestate_marimba_v1", "gestate_bronze_bell_v1"}
        assert d_bun["wasm_fx_bundled"] == ["gestate_shimmer_reverb_v1"]
        assert len(d_bun["warnings"]) == 1 and "gone_voice.wav" in d_bun["warnings"][0]
        assert Path(d_bun["manifest_path"]).is_file()
        zip_p = Path(d_bun["zip_path"])
        assert zip_p.is_file()
        with zipfile.ZipFile(zip_p, "r") as zf:
            names = set(zf.namelist())
            assert "studio.json" in names
            assert "bundle_manifest.json" in names
            assert any(n.startswith("assets/") and n.endswith("singer_ref.wav") for n in names)
            assert "wasm/gestate_marimba_v1/cartridge.json" in names
            assert "wasm/gestate_bronze_bell_v1/cartridge.json" in names
            assert "wasm_fx/gestate_shimmer_reverb_v1/cartridge.json" in names

        # 3. Second `project.bundle` run is 100% idempotent (0 copies, 0 path mutations)
        r_bun2 = bus.execute("project.bundle")
        assert r_bun2.ok
        assert r_bun2.data["assets_copied"] == 0
        assert r_bun2.data["paths_relativized"] == 0
        assert r_bun2.data["wasm_bundled"] == []
        assert r_bun2.data["wasm_fx_bundled"] == []

        # 4. Delete original external WAV and MOVE the entire project folder to a brand-new location!
        ext_wav.unlink()
        moved_dir = tmp_path / "moved_machine_project"
        shutil.move(str(proj_dir), str(moved_dir))

        app_moved = StudioApp(moved_dir)
        v_vox = app_moved.graph.get("voice_vocal")
        assert str(v_vox.payload["reference_audio_path"]).startswith("assets/")
        resolved_ref = app_moved.runner._resolve_timbre_ref_path(app_moved.graph, v_vox)
        assert resolved_ref is not None and resolved_ref.is_file()
        assert resolved_ref.parent == (moved_dir / "assets").resolve()

        # Project-local WASM synth & FX resolve cleanly even when searched ONLY inside `moved_dir` (no global models/)
        c_mar = resolve_cartridge("gestate_marimba_v1", search_roots=[moved_dir / "wasm"])
        assert c_mar.cartridge_dir == (moved_dir / "wasm" / "gestate_marimba_v1").resolve()
        c_fx = resolve_fx_cartridge("gestate_shimmer_reverb_v1", search_dirs=[moved_dir / "wasm_fx"])
        assert c_fx.cartridge_dir == (moved_dir / "wasm_fx" / "gestate_shimmer_reverb_v1").resolve()

        # 5. Also verify `tools/bundle_project.py --check` runs cleanly as a CLI!
        import subprocess

        cp = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parent.parent / "tools" / "bundle_project.py"), str(moved_dir), "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert cp.returncode == 0, cp.stdout + cp.stderr
        assert "moved_machine_project" in cp.stdout
    finally:
        set_project_wasm_search_root(None)
        set_project_wasm_fx_search_dir(None)


def test_spec042_gesso_outliner_bundle_button(tmp_path: Path) -> None:
    """Verify the compact `⊞ Bundle Project` button in DAG Outliner footer executes `project.bundle` cleanly."""
    gesso_py = Path.home() / "gesso" / "python"
    if not gesso_py.is_dir():
        pytest.skip("gesso python bindings not installed")
    if str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))
    import gesso
    from ui.gesso_app import GessoStudioApp

    try:
        studio = GessoStudioApp(tmp_path / "gesso_bundle_ui", enable_audio=False, start_audio_device=False)
        try:
            studio.show_outliner = True
            with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
                msgs = studio.notebook.build_update_messages()
                ui.apply(msgs)
                Path("/tmp/wrk034_outliner_bundle.png").write_bytes(ui.render_png())
                studio.notebook.handle_event({"type": "widget_event", "id": "btn_project_bundle", "kind": "button"})
                assert (tmp_path / "gesso_bundle_ui" / "bundle_manifest.json").is_file()
        finally:
            studio.close()
    finally:
        set_project_wasm_search_root(None)
        set_project_wasm_fx_search_dir(None)


def test_song_title_and_memories_canonical_text_nodes_and_modal(tmp_path: Path) -> None:
    """Song Title (`#project.title`) & Memories (`#project.notes`) persist as canonical `text` DAG nodes,
    support Undo/Redo, flush cleanly on backdrop/close (zero silent data loss), and render cleanly in modal UI."""
    gesso_py = Path.home() / "gesso" / "python"
    if not gesso_py.is_dir():
        pytest.skip("gesso python bindings not installed")
    if str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))
    import gesso
    from ui.gesso_app import GessoStudioApp

    proj = tmp_path / "song_memories_proj"
    try:
        studio = GessoStudioApp(proj, enable_audio=False, start_audio_device=False)
        try:
            with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
                ui.apply(studio.notebook.build_update_messages())
                # 1. Open Song Title & Memories modal via Topbar button
                studio.notebook.handle_event({"type": "widget_event", "id": "btn_toggle_song_info", "kind": "button"})
                assert studio.show_song_info is True

                # 2. Type title + multi-line Finnish memories (drafts!)
                studio.notebook.handle_event({
                    "type": "widget_event", "id": "song_title_in", "kind": "text_input",
                    "value": "Musiikki elää", "submitted": False,
                })
                studio.notebook.handle_event({
                    "type": "widget_event", "id": "song_notes_in", "kind": "text_area",
                    "value": "Tehty joulukuussa 2026.\nMusiikki tulee itsestään kun rauhoittuu.", "submitted": False,
                })
                ui.apply(studio.notebook.build_update_messages())
                Path("/tmp/song_title_memories_modal.png").write_bytes(ui.render_png())

                # 3. Clicking backdrop auto-flushes both drafts into canonical `#project.title` / `#project.notes` (zero data loss!)
                studio.notebook.handle_event({"type": "pointer_down", "region_id": "song_info_backdrop", "button": "left", "screen": [10.0, 10.0], "local": [10.0, 10.0]})
                assert studio.show_song_info is False
                g = studio.controller.graph
                t_node = g.resolve_tag("project.title")
                n_node = g.resolve_tag("project.notes")
                assert t_node is not None and t_node.kind == "text" and t_node.as_text() == "Musiikki elää"
                assert n_node is not None and n_node.kind == "text" and "rauhoittuu" in n_node.as_text()

                # 4. Reload from disk -> persisted intact!
                reloaded = ProvenanceGraph.load_json(proj / "studio.json")
                assert reloaded.resolve_tag("project.title").as_text() == "Musiikki elää"
                assert "joulukuussa 2026" in reloaded.resolve_tag("project.notes").as_text()

                # 5. Update title & verify Undo reverts cleanly
                assert studio.run_command('project.set_title "Uusi Nimi"').ok
                assert studio._get_song_title() == "Uusi Nimi"
                assert studio.run_command("history.undo").ok
                assert studio._get_song_title() == "Musiikki elää"
        finally:
            studio.close()
    finally:
        set_project_wasm_search_root(None)
        set_project_wasm_fx_search_dir(None)
