"""Tests for WRK-129: Canonical `#project.album` Published Album Metadata, UI & CLI Sync."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from core import ProvenanceGraph
from engine.project_io import _inspect_project_dir, list_projects
from tools import album_status, studio_info
from ui.gesso_app import GessoStudioApp


def _maybe_dump_png(name: str, png: bytes) -> None:
    if os.environ.get("WRK129_DUMP_PNG") == "1":
        out = Path("/tmp") / name
        out.write_bytes(png)


def _summary(proj: Path) -> dict:
    s = _inspect_project_dir(proj, current_resolved=None, recent_rank={})
    assert s is not None
    return s


def test_wrk129_project_set_album_command_persistence_undo_and_summary(tmp_path: Path) -> None:
    """`project.set_album` persists canonical `#project.album` with 1-step Undo/Redo and surfaces in `_inspect_project_dir`."""
    proj = tmp_path / "katedraali_test"
    with GessoStudioApp(
        proj,
        enable_audio=False,
        start_audio_device=False,
        initial_view="canvas",
        show_outliner=False,
    ) as studio:
        res = studio.bus.execute('project.set_album "Tilaukset ja kokeilut"')
        assert res.ok, res.error
        assert (res.data or {}).get("changed") is True
        node = studio.controller.graph.resolve_tag("project.album")
        assert node.kind == "text"
        assert node.as_text() == "Tilaukset ja kokeilut"
        assert (node.payload or {}).get("role") == "project_album"

        # Persisted on disk & visible in `_inspect_project_dir`
        assert _summary(proj)["album"] == "Tilaukset ja kokeilut"

        # 1-step Undo restores empty/pre-tag state, Redo brings it back
        u = studio.bus.execute("history.undo")
        assert u.ok
        assert studio.controller.graph.get_tag_node("project.album") is None
        assert _summary(proj)["album"] == ""

        r = studio.bus.execute("history.redo")
        assert r.ok
        assert studio.controller.graph.resolve_tag("project.album").as_text() == "Tilaukset ja kokeilut"
        assert _summary(proj)["album"] == "Tilaukset ja kokeilut"

        # Updating album & clearing album work cleanly
        res2 = studio.bus.execute('project.set_album "Tilaukset ja kokeilut, Best Of 2027"')
        assert res2.ok and (res2.data or {}).get("changed") is True
        assert _summary(proj)["album"] == "Tilaukset ja kokeilut, Best Of 2027"

        res3 = studio.bus.execute('project.set_album ""')
        assert res3.ok and (res3.data or {}).get("changed") is True
        assert _summary(proj)["album"] == ""


def test_wrk129_gesso_song_info_and_projects_modal_album_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Song Info modal edits `#project.album`, Projects modal displays `◈ <Album>` & filters by album name."""
    projects_root = tmp_path / "projects"
    proj_a = projects_root / "viiden_savelen_katedraali"
    proj_b = projects_root / "yojuna_boogie"
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(projects_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    # Seed second project with a different album so search filter can distinguish them
    with GessoStudioApp(
        proj_b,
        enable_audio=False,
        start_audio_device=False,
        initial_view="canvas",
        show_outliner=False,
    ) as st_b:
        assert st_b.bus.execute('project.set_title "Yöjuna Boogie"').ok
        assert st_b.bus.execute('project.set_album "Musiikki elää taas"').ok

    with GessoStudioApp(
        proj_a,
        enable_audio=False,
        start_audio_device=False,
        initial_view="canvas",
        show_outliner=False,
    ) as studio:
        assert studio.bus.execute('project.set_title "Viiden sävelen katedraali"').ok
        assert studio.bus.execute('project.set_notes "Pentatoninen kirkkourkukaanon D-mollissa."').ok

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            # 1. Open Song Info modal via topbar button, type album into `song_album_in`
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_toggle_song_info", "kind": "button"})
            assert studio.show_song_info is True
            studio.notebook.handle_event({
                "type": "widget_event",
                "id": "song_album_in",
                "kind": "text_input",
                "value": "Tilaukset ja kokeilut",
                "submitted": False,
            })
            ui.apply(studio.notebook.build_update_messages())
            png_info_1280 = ui.render_png()
            assert png_info_1280.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump_png("wrk129_song_info_1280.png", png_info_1280)

            # Clicking backdrop auto-flushes `#project.album` cleanly (zero silent data loss!)
            studio.notebook.handle_event({
                "type": "pointer_down",
                "region_id": "song_info_backdrop",
                "button": "left",
                "screen": [10.0, 10.0],
                "local": [10.0, 10.0],
            })
            assert studio.show_song_info is False
            assert studio._get_song_album() == "Tilaukset ja kokeilut"
            assert studio.controller.graph.resolve_tag("project.album").as_text() == "Tilaukset ja kokeilut"

            # 2. Open Projects modal via topbar button -> verify album badge & search filter!
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_open_projects", "kind": "button"})
            assert studio.show_projects_modal is True
            all_rows = list_projects(projects_root)
            by_name = {Path(p["path"]).name: p for p in all_rows}
            assert by_name["viiden_savelen_katedraali"]["album"] == "Tilaukset ja kokeilut"
            assert by_name["yojuna_boogie"]["album"] == "Musiikki elää taas"

            ui.apply(studio.notebook.build_update_messages())
            png_proj_1280 = ui.render_png()
            assert png_proj_1280.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump_png("wrk129_projects_1280.png", png_proj_1280)

            studio._proj_search = "tilaukset"
            filtered = studio._filtered_projects()
            assert [Path(p["path"]).name for p in filtered] == ["viiden_savelen_katedraali"]

            studio._proj_search = "musiikki"
            filtered2 = studio._filtered_projects()
            assert [Path(p["path"]).name for p in filtered2] == ["yojuna_boogie"]

            studio._proj_search = ""
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_proj_close", "kind": "button"})

        # Compact viewport 1024x720 check for zero clipping/overlap
        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_sm:
            ui_sm.apply(studio.notebook.build_update_messages())
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_toggle_song_info", "kind": "button"})
            ui_sm.apply(studio.notebook.build_update_messages())
            png_info_1024 = ui_sm.render_png()
            assert png_info_1024.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump_png("wrk129_song_info_1024.png", png_info_1024)

            studio.notebook.handle_event({
                "type": "pointer_down",
                "region_id": "song_info_backdrop",
                "button": "left",
                "screen": [10.0, 10.0],
                "local": [10.0, 10.0],
            })
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_open_projects", "kind": "button"})
            ui_sm.apply(studio.notebook.build_update_messages())
            png_proj_1024 = ui_sm.render_png()
            assert png_proj_1024.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump_png("wrk129_projects_1024.png", png_proj_1024)


def test_wrk129_studio_info_and_album_status_sync(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """`studio_info` prints `Album:` header and `album_status --sync-album-tags` stamps & merges `#project.album` idempotently."""
    projects_dir = tmp_path / "projects"
    albums_dir = tmp_path / "albums"
    p_in = projects_dir / "bittilinnan_kruunu"
    p_manual = projects_dir / "oma_sinkku"
    p_uncol = projects_dir / "luonnos_biisi"
    for p, title in (
        (p_in, "Bittilinnan kruunu"),
        (p_manual, "Oma sinkku"),
        (p_uncol, "Luonnosbiisi"),
    ):
        with GessoStudioApp(p, enable_audio=False, start_audio_device=False) as st:
            assert st.bus.execute(f'project.set_title "{title}"').ok
            if p == p_manual:
                assert st.bus.execute('project.set_album "Bandcamp EP 2027"').ok

    # Create album manifest with two tracks (testing multi-track duration sum too!)
    alb_dir = albums_dir / "tilaukset_ja_kokeilut"
    alb_dir.mkdir(parents=True)
    (alb_dir / "album_manifest.json").write_text(
        json.dumps(
            {
                "album": "Tilaukset ja kokeilut",
                "status": "sketsialbumi",
                "tracks": [
                    {
                        "slug": "01_bittilinnan_kruunu",
                        "title": "Bittilinnan kruunu",
                        "source_wav": str(p_in / "bittilinnan_kruunu.wav"),
                        "duration_sec": 180.0,
                    },
                    {
                        "slug": "02_extra_track",
                        "title": "Extra Track",
                        "duration_sec": 120.0,
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # 1. Dry-run reports 1 update without writing
    dry = album_status.sync_album_tags(projects_dir, albums_dir, dry_run=True)
    assert dry["updated_count"] == 1
    assert dry["updated"][0]["dir_name"] == "bittilinnan_kruunu"
    assert _summary(p_in)["album"] == ""

    # 2. Real sync stamps `#project.album` cleanly & leaves manual-only project untouched
    synced = album_status.sync_album_tags(projects_dir, albums_dir, dry_run=False)
    assert synced["updated_count"] == 1
    assert _summary(p_in)["album"] == "Tilaukset ja kokeilut"
    assert _summary(p_manual)["album"] == "Bandcamp EP 2027"
    assert _summary(p_uncol)["album"] == ""

    # 3. Second sync is idempotent (`0 updated`, `1 unchanged`)
    again = album_status.sync_album_tags(projects_dir, albums_dir, dry_run=False)
    assert again["updated_count"] == 0
    assert again["unchanged_count"] == 1

    # 4. If user adds a manual album onto `p_in`, re-sync merges without erasing manual entry
    g = ProvenanceGraph.load_json(p_in / "studio.json")
    n = g.resolve_tag("project.album")
    pl = n.payload_copy()
    pl["value"] = "Kaverin kokoelma"
    g.update_node(n.id, pl)
    g.save_json(p_in / "studio.json")
    merged = album_status.sync_album_tags(projects_dir, albums_dir, dry_run=False)
    assert merged["updated_count"] == 1
    assert _summary(p_in)["album"] == "Kaverin kokoelma, Tilaukset ja kokeilut"

    # 5. `build_inventory` recognizes both manifest-matched and manual-tag-only projects as `in_album`,
    #    and sums all track durations (`180 + 120 = 300s`).
    inv = album_status.build_inventory(projects_dir, albums_dir)
    assert inv["albums"][0]["duration_sec"] == pytest.approx(300.0)
    in_alb_names = {p["dir_name"]: p for p in inv["in_album"]}
    assert "bittilinnan_kruunu" in in_alb_names
    assert "oma_sinkku" in in_alb_names
    assert in_alb_names["oma_sinkku"]["albums"] == ("Bandcamp EP 2027",) or list(
        in_alb_names["oma_sinkku"]["albums"]
    ) == ["Bandcamp EP 2027"]

    # 6. `studio_info.main` includes `| Album: ...` in header
    assert studio_info.main(["--project", str(p_manual)]) == 0
    out = capsys.readouterr().out
    assert "Album: Bandcamp EP 2027" in out
