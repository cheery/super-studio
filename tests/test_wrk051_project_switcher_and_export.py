"""Comprehensive offline & headless GPU tests for `WRK-051` / `SPEC-044`:
UI Project Switcher, New Project Dialog & 1-Click Multi-Format Export (`wav`, `mp3`, `stems`, `zip`).
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import zipfile

import numpy as np
import pytest

from engine.audio_io import read_audio_file
from engine.project_io import list_projects, resolve_new_project_dir, slugify_project_name
from engine.protocol import GuideSynthEngine
from engine.wasm_cartridge import default_wasm_search_roots
from engine.wasm_fx import default_wasm_fx_search_dirs
from ui.gesso_app import GessoStudioApp, _import_gesso


def _make_studio(project_dir: Path) -> GessoStudioApp:
    return GessoStudioApp(
        project_dir,
        engines={"guide_synth": GuideSynthEngine()},
        enable_audio=True,
        start_audio_device=False,
        auto_sync_external=False,
    )


def _populate_two_channel_track(studio: GessoStudioApp) -> None:
    """Render two takes and place them on two distinct channels (`piano` + `lead_vocal`) of `track_song`."""
    r1 = studio.run_command("render.run phrase_piano voice_piano seed=11 engine=guide_synth")
    assert r1.ok, r1.error
    t1 = r1.data["node"]["id"]
    r2 = studio.run_command("render.run phrase_vocal voice_piano seed=12 engine=guide_synth")
    assert r2.ok, r2.error
    t2 = r2.data["node"]["id"]
    assert studio.run_command(f"track.add_clip track_song {t1} lane=lane_piano channel=piano beat=0").ok
    assert studio.run_command(f"track.add_clip track_song {t2} lane=lane_vocal channel=lead_vocal beat=4").ok


def test_pos01_pos02_neg01_neg02_project_switch_create_and_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proj_root = tmp_path / "projects"
    proj_root.mkdir()
    recent_file = tmp_path / "recent.json"
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(proj_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(recent_file))

    proj_a = proj_root / "song_alpha"
    proj_b = proj_root / "song_beta"

    # Seed Project B with a distinct BPM (142) and title
    with _make_studio(proj_b) as sb:
        assert sb.run_command("bpm 142").ok
        assert sb.run_command('project.set_title "Beta March"').ok

    # Open Project A (default BPM 120) and test POS-01, POS-02, NEG-01, NEG-02
    with _make_studio(proj_a) as studio:
        assert studio.run_command('project.set_title "Alpha Sketch"').ok
        assert studio._get_bpm() == pytest.approx(120.0)
        assert (proj_a / "wasm").resolve() == default_wasm_search_roots()[0].resolve()
        assert (proj_a / "wasm_fx").resolve() == default_wasm_fx_search_dirs()[0].resolve()

        # NEG-01: Opening a nonexistent project fails closed without altering Project A
        bad_open = studio.run_command(f"project.open {tmp_path / 'does_not_exist'}")
        assert not bad_open.ok
        assert studio.controller.project_dir == proj_a.resolve()
        assert studio._get_bpm() == pytest.approx(120.0)

        # NEG-02: Duplicate project name & path traversal are rejected cleanly
        dup_new = studio.run_command("project.new song_beta")
        assert not dup_new.ok
        assert studio.controller.project_dir == proj_a.resolve()

        trav_new = studio.run_command("project.new ../escape_dir")
        assert not trav_new.ok
        assert not (tmp_path / "escape_dir").exists()
        assert studio.controller.project_dir == proj_a.resolve()

        # POS-01: Hot-swap from Project A -> Project B updates graph, BPM, WASM roots, and recent list
        ok_open = studio.run_command("project.open song_beta")
        assert ok_open.ok, ok_open.error
        assert studio.controller.project_dir == proj_b.resolve()
        assert studio._get_bpm() == pytest.approx(142.0)
        assert studio._get_song_title() == "Beta March"
        assert (proj_b / "wasm").resolve() == default_wasm_search_roots()[0].resolve()
        assert (proj_b / "wasm_fx").resolve() == default_wasm_fx_search_dirs()[0].resolve()

        # POS-02: Create new project with Finnish title, custom BPM & key
        ok_new = studio.run_command('project.new "Kesäinen Valssi" bpm=108 key="G major"')
        assert ok_new.ok, ok_new.error
        expected_dir = (proj_root / "kesainen_valssi").resolve()
        assert studio.controller.project_dir == expected_dir
        assert (expected_dir / "studio.json").is_file()
        assert studio._get_song_title() == "Kesäinen Valssi"
        assert studio._get_bpm() == pytest.approx(108.0)
        assert studio._get_key() == "G major"
        assert (expected_dir / "wasm").resolve() == default_wasm_search_roots()[0].resolve()

        # Discovery lists all 3 projects with current project first
        listed = list_projects(proj_root, current_dir=expected_dir, recent_file=recent_file)
        assert len(listed) == 3
        assert listed[0]["is_current"] is True
        assert listed[0]["dir_name"] == "kesainen_valssi"
        assert {it["dir_name"] for it in listed} == {"song_alpha", "song_beta", "kesainen_valssi"}

        # NEG-03: Hot-swap is blocked while an async render is busy
        studio._render_busy_override = True
        try:
            blocked = studio.run_command("project.open song_alpha")
            assert not blocked.ok
            assert "render" in (blocked.error or "").lower()
            assert studio.controller.project_dir == expected_dir
        finally:
            studio._render_busy_override = False


def test_pos03_neg04_multi_format_export_wav_mp3_stems_zip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proj_root = tmp_path / "projects"
    proj_root.mkdir()
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(proj_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = proj_root / "export_demo"
    with _make_studio(proj_dir) as studio:
        assert studio.run_command('project.set_title "Export Demo"').ok

        # NEG-04: Invalid mode & empty-track stems fail cleanly
        bad_mode = studio.run_command("project.export mode=ogg")
        assert not bad_mode.ok
        empty_stems = studio.run_command("project.export mode=stems")
        assert not empty_stems.ok

        # Populate a 2-channel Track (`piano` + `lead_vocal`)
        _populate_two_channel_track(studio)

        # 1) Master WAV
        res_wav = studio.run_command("project.export mode=wav")
        assert res_wav.ok, res_wav.error
        wav_path = Path(res_wav.data["path"])
        assert wav_path.is_file() and wav_path.suffix == ".wav"
        pcm, sr = read_audio_file(wav_path)
        assert sr == 48000 and pcm.ndim == 2 and pcm.shape[1] == 2
        assert len(pcm) > sr * 2
        assert float(np.max(np.abs(pcm))) > 0.01
        assert np.all(np.isfinite(pcm))

        # 2) MP3 320 kbps (if ffmpeg is installed — present on this Linux workstation)
        if shutil.which("ffmpeg"):
            res_mp3 = studio.run_command("project.export mode=mp3")
            assert res_mp3.ok, res_mp3.error
            mp3_path = Path(res_mp3.data["path"])
            assert mp3_path.is_file() and mp3_path.suffix == ".mp3"
            assert mp3_path.stat().st_size > 8000
            assert res_mp3.data["bitrate_kbps"] == 320

        # 3) Sample-aligned Stems folder (piano + lead_vocal + studio_room send return!)
        res_stems = studio.run_command("project.export mode=stems")
        assert res_stems.ok, res_stems.error
        stem_files = [Path(p) for p in res_stems.data["stem_files"]]
        assert len(stem_files) >= 2
        lengths = set()
        for sf in stem_files:
            assert sf.is_file() and sf.suffix == ".wav"
            spcm, ssr = read_audio_file(sf)
            assert ssr == 48000 and spcm.ndim == 2 and spcm.shape[1] == 2
            lengths.add(len(spcm))
        # All stems share the exact same sample length for drop-in DAW alignment!
        assert len(lengths) == 1

        # 4) Self-contained portable .zip bundle
        res_zip = studio.run_command("project.export mode=zip")
        assert res_zip.ok, res_zip.error
        zip_path = Path(res_zip.data["path"])
        assert zip_path.is_file() and zip_path.suffix == ".zip"
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = set(zf.namelist())
            assert any(n.endswith("studio.json") for n in names)
            assert any(n.endswith("bundle_manifest.json") for n in names)


def test_pos04_headless_gesso_projects_and_export_modals_and_png_renders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proj_root = tmp_path / "projects"
    proj_root.mkdir()
    recent_file = tmp_path / "recent.json"
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(proj_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(recent_file))

    proj_1 = proj_root / "iloinen_marssi"
    proj_2 = proj_root / "ravit_teknomaailmaan"
    with _make_studio(proj_2) as s2:
        assert s2.run_command("bpm 128").ok
        assert s2.run_command('project.set_title "Ravit Teknomaailmaan"').ok

    gesso = _import_gesso()
    with _make_studio(proj_1) as studio:
        assert studio.run_command('project.set_title "Iloinen Marssi"').ok
        _populate_two_channel_track(studio)

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_open_projects" in wmap
            assert "btn_open_export" in wmap

            # Open Projects modal via Topbar click & render PNG for visual verification
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_open_projects", "kind": "button"}))
            assert studio.show_projects_modal is True
            Path("/tmp/wrk051_projects_modal.png").write_bytes(ui.render_png())

            # Verify wheel scroll hit region has capture_wheel=True (Trap T01!)
            msgs_p = studio.notebook.build_update_messages()
            hrs = msgs_p[-1]["doc"].get("hit_regions", [])
            scroll_hr = next(h for h in hrs if h["id"] == "projects_list_scroll")
            assert scroll_hr.get("capture_wheel") is True

            # Click the Open button on the non-active project (`ravit_teknomaailmaan`) -> hot-swap!
            wmap_p = {w["id"]: w for w in msgs_p[-1]["doc"]["widgets"]}
            open_btn_id = next(k for k in wmap_p if k.startswith("btn_proj_open_"))
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": open_btn_id, "kind": "button"}))
            assert studio.controller.project_dir == proj_2.resolve()
            assert studio.show_projects_modal is False
            assert studio._get_bpm() == pytest.approx(128.0)

            # Switch back to proj_1 and test the Export modal via click + PNG render
            assert studio.run_command(f"project.open {proj_1}").ok
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_open_export", "kind": "button"}))
            assert studio.show_export_modal is True
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_exp_wav", "kind": "button"}))
            assert "Exported" in studio._export_modal_status
            assert studio._export_modal_err == ""
            Path("/tmp/wrk051_export_modal.png").write_bytes(ui.render_png())

        # Also verify compact 1219x686 HiDPI logical viewport Topbar has zero overlap!
        with gesso.HeadlessSession(studio.notebook, 1219, 686, software=True) as ui_compact:
            studio.show_export_modal = False
            msgs_c = studio.notebook.build_update_messages()
            ui_compact.apply(msgs_c)
            wmap_c = {w["id"]: w for w in msgs_c[-1]["doc"]["widgets"]}
            rec_r = wmap_c["btn_rec_video"]["rect"]
            proj_r = wmap_c["btn_open_projects"]["rect"]
            exp_r = wmap_c["btn_open_export"]["rect"]
            song_r = wmap_c["btn_toggle_song_info"]["rect"]
            help_r = wmap_c["btn_toggle_help"]["rect"]
            assert rec_r[0] + rec_r[2] <= proj_r[0]
            assert proj_r[0] + proj_r[2] <= exp_r[0]
            assert exp_r[0] + exp_r[2] <= song_r[0]
            assert song_r[0] + song_r[2] <= help_r[0]
            Path("/tmp/wrk051_topbar_compact_1219.png").write_bytes(ui_compact.render_png())


def test_bug086_bounce_and_export_show_live_processing_overlay_and_modal_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`BUG-086`: Mixer Bounce/Export WAV & Export Modal buttons run off-thread with live processing UI."""
    import threading

    proj_root = tmp_path / "projects"
    proj_root.mkdir()
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(proj_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))

    proj_dir = proj_root / "bug086_demo"
    gesso = _import_gesso()
    with _make_studio(proj_dir) as studio:
        assert studio.run_command('project.set_title "Bug086 Processing Demo"').ok
        _populate_two_channel_track(studio)
        studio._force_async_export = True

        # Gate command execution so we can deterministically inspect the active mid-processing UI & PNGs!
        gate_entered = threading.Event()
        gate_release = threading.Event()
        orig_run_cmd = studio.run_command

        def _gated_run_cmd(cmd: str, *args: object, **kwargs: object):
            if kwargs.get("from_worker") and cmd.startswith(("project.export", "mixer.bounce", "export.master")):
                gate_entered.set()
                gate_release.wait(timeout=5.0)
            return orig_run_cmd(cmd, *args, **kwargs)

        monkeypatch.setattr(studio, "run_command", _gated_run_cmd)

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())

            # 1) Export Modal -> click Master WAV -> immediately enters async processing state!
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_open_export", "kind": "button"}))
            assert studio.show_export_modal is True
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_exp_wav", "kind": "button"}))
            assert gate_entered.wait(timeout=3.0)
            assert studio.render_busy is True
            assert studio._export_busy_label == "Master WAV"
            assert studio._export_busy_btn == "btn_exp_wav"
            msgs_busy = studio.notebook.build_update_messages()
            ui.apply(msgs_busy)
            wmap_busy = {w["id"]: w for w in msgs_busy[-1]["doc"]["widgets"]}
            assert "Processing" in wmap_busy["btn_exp_wav"]["label"]
            ov_modal = studio._build_export_modal_progress_overlay()
            assert len(ov_modal.commands) >= 3
            ov_pill = studio._build_render_overlay()
            assert any("EXPORT" in str(c.get("text", "")) for c in ov_pill.commands)
            Path("/tmp/bug086_export_modal_processing.png").write_bytes(ui.render_png())

            # Release export -> finishes cleanly & clears busy state!
            gate_release.set()
            assert studio.wait_for_render_queue(timeout=10.0)
            assert studio.render_busy is False
            assert studio._export_busy_label == ""
            assert "Exported" in studio._export_modal_status
            assert studio._export_modal_err == ""

            # 2) Close modal, switch to Mixer, click Bounce -> live BOUNCE pill + amber `↻ Bounce` button!
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_export_done", "kind": "button"}))
            assert studio.show_export_modal is False
            assert studio.run_command("focus mix_master open_editor=true").ok
            ui.apply(studio.notebook.build_update_messages())

            gate_entered.clear()
            gate_release.clear()
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_mix_bounce", "kind": "button"}))
            assert gate_entered.wait(timeout=3.0)
            assert studio.render_busy is True
            assert studio._export_busy_btn == "btn_mix_bounce"
            msgs_mx = studio.notebook.build_update_messages()
            ui.apply(msgs_mx)
            doc_mx = next(m["doc"] for m in reversed(msgs_mx) if "doc" in m)
            wmap_mx = {w["id"]: w for w in doc_mx["widgets"]}
            assert wmap_mx["btn_mix_bounce"]["label"] == "↻ Bounce"
            ov_bounce = studio._build_render_overlay()
            assert any("BOUNCE" in str(c.get("text", "")) for c in ov_bounce.commands)
            Path("/tmp/bug086_mixer_bounce_processing.png").write_bytes(ui.render_png())

            gate_release.set()
            assert studio.wait_for_render_queue(timeout=10.0)
            assert studio.render_busy is False
            assert studio._export_busy_btn == ""


def test_projects_modal_favorites_pin_to_top_filter_and_search_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`Proj` modal `★` favorites pin to top, persist via `ui_prefs.json`, filter by `★`, and clear search via `×`."""
    proj_root = tmp_path / "projects"
    proj_root.mkdir()
    monkeypatch.setenv("SUPER_STUDIO_PROJECTS_DIR", str(proj_root))
    monkeypatch.setenv("SUPER_STUDIO_RECENT_FILE", str(tmp_path / "recent.json"))
    prefs_file = tmp_path / "ui_prefs.json"
    monkeypatch.setenv("SUPER_STUDIO_UI_PREFS_FILE", str(prefs_file))

    p_cur = proj_root / "alpha_current"
    p_mid = proj_root / "beta_other"
    p_fav = proj_root / "zeta_favorite"
    for pd, title in ((p_mid, "Beta Other"), (p_fav, "Zeta Favorite"), (p_cur, "Alpha Current")):
        with _make_studio(pd) as s_init:
            assert s_init.run_command(f'project.set_title "{title}"').ok

    gesso = _import_gesso()
    with _make_studio(p_cur) as studio:
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_open_projects", "kind": "button"}))
            msgs0 = studio.notebook.build_update_messages()
            ui.apply(msgs0)
            # Find `zeta_favorite` slot and star it!
            z_idx = next(i for i, p in enumerate(studio._proj_visible_paths) if Path(p).name == "zeta_favorite")
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": f"btn_proj_fav_{z_idx}", "kind": "button"}))
            msgs1 = studio.notebook.build_update_messages()
            ui.apply(msgs1)
            # Starred project pins directly behind current project (`slot 1`) and persists to `ui_prefs.json`!
            assert Path(studio._proj_visible_paths[0]).name == "alpha_current"
            assert Path(studio._proj_visible_paths[1]).name == "zeta_favorite"
            assert prefs_file.is_file()
            Path("/tmp/wrk051_projects_favorites_modal.png").write_bytes(ui.render_png())

            # Toggle `★` favorites-only filter -> only `zeta_favorite` remains visible!
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_proj_fav_only", "kind": "button"}))
            ui.apply(studio.notebook.build_update_messages())
            assert [Path(p).name for p in studio._proj_visible_paths] == ["zeta_favorite"]
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_proj_fav_only", "kind": "button"}))

            # Search filter + `×` clear button (`layer=10`)
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "proj_search_in", "kind": "text_input", "value": "beta"}))
            msgs_s = studio.notebook.build_update_messages()
            ui.apply(msgs_s)
            assert [Path(p).name for p in studio._proj_visible_paths] == ["beta_other"]
            wmap_s = {w["id"]: w for w in msgs_s[-1]["doc"]["widgets"]}
            assert "btn_proj_search_clr" in wmap_s and int(wmap_s["btn_proj_search_clr"]["layer"]) == 10
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "btn_proj_search_clr", "kind": "button"}))
            ui.apply(studio.notebook.build_update_messages())
            assert studio._proj_search == ""
            assert len(studio._proj_visible_paths) == 3

    # Reload fresh studio -> remembers `zeta_favorite` pinned right behind current project!
    with _make_studio(p_cur) as studio2:
        studio2._refresh_projects_catalog()
        filtered = studio2._filtered_projects()
        assert filtered[1]["dir_name"] == "zeta_favorite" and filtered[1]["is_favorite"] is True
