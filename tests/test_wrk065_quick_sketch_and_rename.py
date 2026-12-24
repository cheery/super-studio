"""Tests for `WRK-065` / `SPEC-058`:
1-Click Quick Sketch (`project.sketch` / `✦ Sketch`) and fail-closed Live Project Rename (`project.rename` / `✎ Rename`).
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path
import pytest

from engine.project_io import load_recent_projects, next_sketch_project_name
from ui.gesso_app import GessoStudioApp, _import_gesso


def test_pos01_quick_sketch_collision_free_sequencing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """POS-01: Repeated `project.sketch` calls create collision-free dated sketch projects `_01`, `_02`."""
    projs_root = tmp_path / "projects"
    projs_root.mkdir()
    rec_file = tmp_path / "recent.json"
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(projs_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(rec_file))

    slug1, title1 = next_sketch_project_name(projs_root, today=_dt.date(2026, 12, 24))
    assert slug1 == "luonnos_2026-12-24_01"
    assert title1 == "Luonnos 2026-12-24 #1"

    app = GessoStudioApp(projs_root / "starter", enable_audio=False, start_audio_device=False)
    try:
        r1 = app.run_command('project.sketch bpm=116 key="D minor"', toast=False)
        assert r1.ok, r1.error
        d1 = Path(r1.data["project_dir"])
        assert d1.parent == projs_root
        assert d1.name.startswith("luonnos_") and d1.name.endswith("_01")
        assert (d1 / "studio.json").is_file()
        assert app._get_bpm() == 116.0
        assert app._get_key() == "D minor"

        r2 = app.run_command("project.sketch", toast=False)
        assert r2.ok, r2.error
        d2 = Path(r2.data["project_dir"])
        assert d2 != d1 and d2.name.endswith("_02")
        assert (d2 / "studio.json").is_file()
    finally:
        app.close()


def test_pos02_neg01_live_rename_preserves_blobs_recents_and_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POS-02 & NEG-01: `project.rename` moves folder + updates title/recents/blobs; invalid or colliding names fail closed."""
    projs_root = tmp_path / "projects"
    projs_root.mkdir()
    rec_file = tmp_path / "recent.json"
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(projs_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(rec_file))

    app = GessoStudioApp(projs_root / "existing_song", enable_audio=False, start_audio_device=False)
    try:
        # 1. Start a Quick Sketch, add a phrase + render a guide take (creates an audio blob!)
        sk = app.run_command("project.sketch", toast=False)
        assert sk.ok
        old_dir = Path(sk.data["project_dir"])
        p_id = str(app.run_command('phrase.create name="JamIdea" bars=2', toast=False).data["node"]["id"])
        assert app.run_command(f"note.add {p_id} pitch=62 beat=0 dur=1 vel=100", toast=False).ok
        v_id = str(app.run_command('voice.create name="Guide" role=instrument engine=guide_synth', toast=False).data["node"]["id"])
        tk = app.run_command(f"render.run {p_id} {v_id} seed=3", toast=False)
        assert tk.ok
        sha = str(app.controller.graph.get(str(tk.data["node"]["id"])).payload["audio_sha256"])
        assert app.controller.blob_store.has(sha)

        # 2. NEG-01: Empty, traversal, and collision with `existing_song` MUST fail closed!
        assert not app.run_command("project.rename", toast=False).ok
        assert not app.run_command('project.rename "../escape"', toast=False).ok
        assert not app.run_command('project.rename "existing_song"', toast=False).ok
        assert app.controller.project_dir.resolve() == old_dir.resolve()
        assert old_dir.is_dir()

        # 3. POS-02: Rename to Finnish name with diacritics -> folder moves to `kesainen_valssi`, blobs & title intact!
        rn = app.run_command('project.rename "Kesäinen Valssi"', toast=False)
        assert rn.ok, rn.error
        new_dir = Path(rn.data["project_dir"])
        assert new_dir == (projs_root / "kesainen_valssi").resolve()
        assert new_dir.is_dir() and (new_dir / "studio.json").is_file()
        assert not old_dir.exists()
        assert app.controller.blob_store.has(sha)
        t_node = app.controller.graph.get_tag_node("project.title")
        assert t_node is not None and t_node.as_text() == "Kesäinen Valssi"

        recents = load_recent_projects(rec_file)
        assert str(new_dir) in recents
        assert str(old_dir) not in recents

        # 4. Same-folder title-only refinement succeeds without failing on itself!
        rn2 = app.run_command('project.rename "Kesäinen valssi"', toast=False)
        assert rn2.ok, rn2.error
        assert app.controller.graph.get_tag_node("project.title").as_text() == "Kesäinen valssi"
    finally:
        app.close()


def test_proj_modal_quick_sketch_and_rename_ui_and_png(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Headless Gesso modal click test for `✦ Sketch` and `✎ Rename` + PNG screenshot verification."""
    projs_root = tmp_path / "projects"
    projs_root.mkdir()
    rec_file = tmp_path / "recent.json"
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(projs_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(rec_file))

    gesso = _import_gesso()
    app = GessoStudioApp(projs_root / "demo_song", enable_audio=False, start_audio_device=False)
    try:
        with gesso.HeadlessSession(app.notebook, width=1280, height=800) as ui:
            app.viewport_width, app.viewport_height = 1280.0, 800.0
            app.show_projects_modal = True
            app._proj_rename_buf = "Demo Song"
            app._refresh_projects_catalog()
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            Path("/tmp/wrk065_projects_modal.png").write_bytes(ui.render_png())

            # Click real `✦ Sketch` button inside layer=10 modal!
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            r_sk = wmap["btn_proj_sketch"]["rect"]
            ui.click(r_sk[0] + r_sk[2] * 0.5, r_sk[1] + r_sk[3] * 0.5)
            ui.apply(app.notebook.build_update_messages())
            assert app.controller.project_dir.name.startswith("luonnos_")
            assert not app.show_projects_modal

            # Re-open modal, type a new name, and click `✎ Rename`!
            app.show_projects_modal = True
            app._proj_rename_buf = "Yövalssi"
            app._refresh_projects_catalog()
            msgs2 = app.notebook.build_update_messages()
            ui.apply(msgs2)
            wmap2 = {w["id"]: w for w in msgs2[-1]["doc"]["widgets"]}
            r_ren = wmap2["btn_proj_rename"]["rect"]
            ui.click(r_ren[0] + r_ren[2] * 0.5, r_ren[1] + r_ren[3] * 0.5)
            ui.apply(app.notebook.build_update_messages())
            assert app.controller.project_dir.name == "yovalssi"
            assert app.controller.graph.get_tag_node("project.title").as_text() == "Yövalssi"
    finally:
        app.close()
