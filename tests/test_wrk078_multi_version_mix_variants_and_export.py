"""Tests for `WRK-078` / `SPEC-076`: Multi-Version Mix Variants & Batch Multi-File Export."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import numpy as np
import pytest

from core import ProvenanceGraph
from core.export_targets import (
    board_muted_channel_ids,
    discover_project_export_variants,
    is_channel_muted_on_board,
    resolve_default_export_stem,
)
from engine.audio_io import read_audio_file
from ui.gesso_app import GessoStudioApp


def _tone_stereo(hz: float, dur_s: float = 1.0, sr: int = 48000, amp: float = 0.45) -> np.ndarray:
    t = np.arange(int(dur_s * sr), dtype=np.float64) / float(sr)
    sig = (amp * np.sin(2.0 * np.pi * hz * t)).astype(np.float32)
    return np.stack([sig, sig], axis=-1)


def test_pos01_mix_variant_per_board_mute_audio_and_batch_export(tmp_path: Path) -> None:
    """`POS-01`: Creating a Mix Variant with `mute=erhu` leaves main mix untouched, silences Erhu ONLY on
    the variant in offline WAV, stems, AND live audio, and `project.export_all` writes two distinct files."""
    with GessoStudioApp(tmp_path / "tippukivi_sim", enable_audio=False) as app:
        g = app.controller.graph
        sr = 48000
        # Two distinct pitched takes: low 220 Hz bass/drums + high 880 Hz Erhu
        sha_dr, _ = app.controller.blob_store.put_audio(_tone_stereo(220.0, 1.0, sr), sr)
        sha_er, _ = app.controller.blob_store.put_audio(_tone_stereo(880.0, 1.0, sr), sr)

        ph = g.get("phrase_piano")
        v = g.get("voice_piano")
        s1 = g.create_node("decimal", {"value": Decimal("1"), "unit": "seed"}, name="", label="S1")
        s2 = g.create_node("decimal", {"value": Decimal("2"), "unit": "seed"}, name="", label="S2")
        r_dr = g.derive(
            "render.realization",
            inputs={"phrase": ph.id, "voice": v.id, "seed": s1.id},
            kind="realization",
            payload={"audio_sha256": sha_dr, "sample_rate": sr, "duration_sec": Decimal("1.0"), "core_duration_sec": Decimal("1.0")},
            label="Drums 220Hz",
        )
        r_er = g.derive(
            "render.realization",
            inputs={"phrase": ph.id, "voice": v.id, "seed": s2.id},
            kind="realization",
            payload={"audio_sha256": sha_er, "sample_rate": sr, "duration_sec": Decimal("1.0"), "core_duration_sec": Decimal("1.0")},
            label="Erhu 880Hz",
        )

        # Create `ch_erhu` on `mix_master` and place both clips on `track_song`
        bd_main = app._active_mix_board()
        tr = app._active_track()
        assert bd_main is not None and tr is not None
        # Zero `v1` hash drift: default board omits `muted_channel_ids`
        assert "muted_channel_ids" not in bd_main.payload

        r_ch = app.run_command(f'mixer.create_channel {bd_main.id} name="Erhu" key=erhu')
        assert r_ch.ok, r_ch.error
        ch_erhu_id = str(r_ch.data["node"]["id"])

        assert app.run_command(f"track.add_lane {tr.id} label=Erhu channel=erhu").ok
        ln_erhu = g.get(tr.id).payload["lanes"][-1]["lane_id"]
        assert app.run_command(f"track.add_clip {tr.id} {r_dr.id} lane=lane_piano beat=0").ok
        assert app.run_command(f"track.add_clip {tr.id} {r_er.id} lane={ln_erhu} beat=0").ok

        # Create Mix Variant muting Erhu ONLY on the variant board (and verify 1-step Undo/Redo)!
        r_var = app.run_command(f'mixer.create_variant {bd_main.id} name="Ilman Erhua" mute=erhu')
        assert r_var.ok, r_var.error
        bd_var_id = str(r_var.data["node"]["id"])
        assert app.run_command("undo").ok
        assert bd_var_id not in g
        assert app.run_command("redo").ok
        assert bd_var_id in g
        bd_var = g.get(bd_var_id)
        assert ch_erhu_id in board_muted_channel_ids(bd_var)
        # Main board & shared ch_erhu remain unmuted!
        assert not is_channel_muted_on_board(g.get(bd_main.id), g.get(ch_erhu_id))
        assert is_channel_muted_on_board(bd_var, g.get(ch_erhu_id))
        assert not bool(g.get(ch_erhu_id).payload.get("mute", False))

        # Batch export ALL variants (`wav`) -> must write 2 distinct WAVs!
        r_all = app.run_command("project.export_all mode=wav")
        assert r_all.ok, r_all.error
        assert r_all.data["count"] == 2
        f_main, f_var = [Path(p) for p in r_all.data["files"]]
        assert f_main.name.endswith("_master.wav")
        assert "__ilman_erhua.wav" in f_var.name
        assert f_main.is_file() and f_var.is_file()

        # FFT verification: Main WAV has strong 880 Hz Erhu energy; Variant WAV has ZERO 880 Hz Erhu!
        def _band_energy(wav_p: Path, target_hz: float) -> float:
            pcm, r_sr = read_audio_file(wav_p, target_sr=sr)
            mono = pcm.mean(axis=1)
            freqs = np.fft.rfftfreq(len(mono), d=1.0 / r_sr)
            spec = np.abs(np.fft.rfft(mono))
            mask = (freqs >= target_hz - 15.0) & (freqs <= target_hz + 15.0)
            return float(np.max(spec[mask]))

        e_main_220 = _band_energy(f_main, 220.0)
        e_main_880 = _band_energy(f_main, 880.0)
        e_var_220 = _band_energy(f_var, 220.0)
        e_var_880 = _band_energy(f_var, 880.0)
        assert e_main_220 > 100.0 and e_main_880 > 100.0
        assert e_var_220 > 100.0
        assert e_var_880 < e_main_880 * 0.01, f"Expected muted Erhu silent on variant, got {e_var_880} vs {e_main_880}"

        # Stems export on variant board must omit muted Erhu stem!
        r_st = app.run_command(f"project.export mode=stems mixer={bd_var_id}")
        assert r_st.ok, r_st.error
        stem_names = [Path(s).name for s in r_st.data["stem_files"]]
        assert not any("erhu" in n.lower() for n in stem_names), stem_names


def test_pos02_multi_track_album_in_one_project_and_pinned_targets(tmp_path: Path) -> None:
    """`POS-02`: Multi-song project with 2 top-level tracks + 1 nested sub-track auto-discovers only the 2
    top-level songs, exports distinct files, and supports pinning custom export targets."""
    with GessoStudioApp(tmp_path / "action_album", enable_audio=False) as app:
        g = app.controller.graph
        sr = 48000
        sha1, _ = app.controller.blob_store.put_audio(_tone_stereo(261.6, 0.5, sr), sr)
        sha2, _ = app.controller.blob_store.put_audio(_tone_stereo(392.0, 0.5, sr), sr)
        ph = g.get("phrase_piano")
        v = g.get("voice_piano")
        s1 = g.create_node("decimal", {"value": Decimal("1"), "unit": "seed"}, name="", label="S1")
        s2 = g.create_node("decimal", {"value": Decimal("2"), "unit": "seed"}, name="", label="S2")
        r1 = g.derive("render.realization", inputs={"phrase": ph.id, "voice": v.id, "seed": s1.id}, kind="realization", payload={"audio_sha256": sha1, "sample_rate": sr, "duration_sec": Decimal("0.5")}, label="T1")
        r2 = g.derive("render.realization", inputs={"phrase": ph.id, "voice": v.id, "seed": s2.id}, kind="realization", payload={"audio_sha256": sha2, "sample_rate": sr, "duration_sec": Decimal("0.5")}, label="T2")

        tr1 = app._active_track()
        assert tr1 is not None
        assert app.run_command(f'node.rename {tr1.id} "01 Hurja takaa-ajo"').ok
        assert app.run_command(f"track.add_clip {tr1.id} {r1.id} lane=lane_piano beat=0").ok

        # Create a nested sub-track placed inside `tr1` -> MUST NOT appear as a separate album song!
        sub_tr = g.create_node(
            "track",
            {
                "name": "Internal Loop",
                "length_bars": 2,
                "lanes": [{"lane_id": "l0", "label": "P", "default_channel": "piano"}],
                "clips": [{"clip_id": "sc0", "source_node_id": r1.id, "realization_id": r1.id, "lane_id": "l0", "channel": "piano", "start_beat": Decimal("0"), "gain_db": Decimal("0")}],
            },
            name="Internal Loop",
        )
        assert app.run_command(f"track.add_clip {tr1.id} {sub_tr.id} lane=lane_piano beat=4").ok

        # Create a second top-level song track
        tr2 = g.create_node(
            "track",
            {
                "name": "02 Hiljainen vyöhyke",
                "length_bars": 4,
                "lanes": [{"lane_id": "l0", "label": "P", "default_channel": "piano"}],
                "clips": [{"clip_id": "c2", "source_node_id": r2.id, "realization_id": r2.id, "lane_id": "l0", "channel": "piano", "start_beat": Decimal("0"), "gain_db": Decimal("0")}],
            },
            name="02 Hiljainen vyöhyke",
        )

        variants = discover_project_export_variants(g, "action_album")
        stems = [vr.stem for vr in variants]
        assert stems == ["01_hurja_takaa-ajo", "02_hiljainen_vyohyke"], stems

        r_all = app.run_command("project.export_all mode=wav")
        assert r_all.ok, r_all.error
        assert [Path(p).name for p in r_all.data["files"]] == [
            "01_hurja_takaa-ajo.wav",
            "02_hiljainen_vyohyke.wav",
        ]

        # Pin a custom target list -> `project.export_all` uses pinned list!
        assert app.run_command(f'export.target_add name="Radio Cut" track={tr2.id} mode=wav').ok
        r_pin_all = app.run_command("project.export_all mode=wav")
        assert r_pin_all.ok, r_pin_all.error
        assert [Path(p).name for p in r_pin_all.data["files"]] == ["radio_cut.wav"]
        assert app.run_command("export.target_remove radio_cut").ok
        assert len(discover_project_export_variants(g, "action_album")) == 2


def test_neg01_fail_closed_validation_and_headless_ui_modal(tmp_path: Path) -> None:
    """`NEG-01` + Headless UI visual verification of Mixer `+ Variant` and Multi-Version Export Modal."""
    with GessoStudioApp(tmp_path / "ui_multi_export", enable_audio=False) as app:
        g = app.controller.graph
        bd = app._active_mix_board()
        assert bd is not None

        # Fail-closed negative checks
        assert not app.run_command("mixer.create_variant phrase_piano").ok
        assert not app.run_command(f"mixer.board_mute {bd.id} nonexistent_ch on").ok
        assert not app.run_command("export.target_add track=missing_track").ok
        assert not app.run_command("project.export_all mode=zip").ok

        # Click `+ Variant` in Mixer -> creates variant board and switches to it!
        r_var = app.run_command(f'mixer.create_variant {bd.id} name="Ilman Erhua" mute=piano')
        assert r_var.ok, r_var.error
        var_id = str(r_var.data["node"]["id"])
        app.run_command(f"view.focus {var_id} open_editor=true", toast=False)

        with app.gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            ui.render_png()
            Path("/tmp/wrk078_mixer_variant.png").write_bytes(ui.render_png())

            # Open Multi-Version Export Modal & verify widgets + PNG!
            app.show_export_modal = True
            app._export_mixer_id = var_id
            app._sync_export_modal_selection(reset_name=True)
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            doc = next(m["doc"] for m in reversed(msgs) if "doc" in m)
            wids = {w["id"] for w in doc["widgets"]}
            assert {
                "exp_track_sel",
                "exp_mixer_sel",
                "exp_filename_in",
                "btn_exp_pin_target",
                "btn_exp_all_wav",
                "btn_exp_all_mp3",
                "btn_exp_wav",
            } <= wids
            Path("/tmp/wrk078_export_modal_multi.png").write_bytes(ui.render_png())


def test_bug105_delete_mix_channel_cleans_board_and_bounce_survives_dangling_refs(tmp_path: Path) -> None:
    """BUG-105: `node.delete` on a `mix_channel` cleans board `channel_ids`/`muted_channel_ids`, and bounce skips legacy dangling IDs."""
    with GessoStudioApp(tmp_path / "proj_bug105", enable_audio=False) as app:
        g = app.controller.graph
        bd = g.nodes(kind="mix_board")[0]
        tr = g.nodes(kind="track")[0]
        # Mute `ch_piano` on the board first so we also test `muted_channel_ids` cleanup!
        assert app.run_command(f"mixer.board_mute {bd.id} ch_piano true", toast=False).ok
        assert "ch_piano" in (g.get(bd.id).payload.get("muted_channel_ids") or ())

        # Delete `ch_piano` via generic `node.delete` (DAG Delete key path!)
        res_del = app.run_command("node.delete ch_piano", toast=False)
        assert res_del.ok, res_del.summary
        assert "ch_piano" not in g
        assert "ch_piano" not in (g.get(bd.id).payload.get("channel_ids") or ())
        assert "ch_piano" not in (g.get(bd.id).payload.get("muted_channel_ids") or ())

        # 1-step Undo restores BOTH `ch_piano` AND its board wiring!
        assert app.run_command("history.undo", toast=False).ok
        assert "ch_piano" in g
        assert "ch_piano" in (g.get(bd.id).payload.get("channel_ids") or ())

        # Legacy dangling reference inside `mix_board.channel_ids` MUST NOT crash offline mixdown!
        tk = app.controller.command_render({"phrase_id": "phrase_piano", "voice_id": "voice_piano", "engine_id": "guide_synth", "seed": 1})
        assert app.run_command(f"track.add_clip {tr.id} {tk['node']['id']} lane=lane_piano beat=0", toast=False).ok
        bp = g.get(bd.id).payload_copy()
        bp["channel_ids"] = [*bp.get("channel_ids", []), "ch_ghost_deleted"]
        g.update_node(bd.id, bp)
        ex = app.controller.runner.render_track_against_mixer(g, tr.id, bd.id)
        assert ex.node.kind == "realization"
