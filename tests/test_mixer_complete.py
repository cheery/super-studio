"""Headless tests for Complete Mixer Console & Selected Channel Inspector (`SPEC-019` / `WRK-023`)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from core import ProvenanceGraph
from ui.gesso_app import GessoStudioApp


def _maybe_dump(name: str, png: bytes) -> None:
    if os.environ.get("SUPER_STUDIO_DUMP_GOLDEN") == "1":
        out = Path("/tmp/super-studio-spec019-golden")
        out.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(png)


def test_spec019_example_1_channel_inspector_key_precision_reset_and_master_lufs(tmp_path: Path) -> None:
    """POS Example 1: Rename, edit routing key, precision gain/pan, double-click reset, and Master Target LUFS."""
    with GessoStudioApp(tmp_path / "proj_mix1", enable_audio=False) as studio:
        assert studio.run_command("focus mix_master open_editor=true").ok
        assert studio.run_command('node.rename ch_piano "Grand Piano"').ok
        assert studio.run_command("mixer.set_channel_key ch_piano grand_piano").ok
        assert studio.run_command("mixer.set_gain ch_piano -3.5").ok
        assert studio.run_command("mixer.set_pan ch_piano 0.25").ok

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            assert studio.controller.graph.get("ch_piano").payload["channel_key"] == "grand_piano"
            assert studio._channel_gain_db(studio.controller.graph.get("ch_piano")) == pytest.approx(-3.5)
            assert studio._channel_pan(studio.controller.graph.get("ch_piano")) == pytest.approx(0.25)

            # Double-click fader resets gain to 0.0 dB; double-click pan resets pan to 0.00!
            fx, fy, fw, fh = studio._mixer_fader_rects["ch_piano"]
            ui.click(fx + fw * 0.5, fy + fh * 0.5, clicks=2)
            assert studio._channel_gain_db(studio.controller.graph.get("ch_piano")) == pytest.approx(0.0)

            px, py, pw, ph = studio._mixer_pan_rects["ch_piano"]
            ui.click(px + pw * 0.5, py + ph * 0.5, clicks=2)
            assert studio._channel_pan(studio.controller.graph.get("ch_piano")) == pytest.approx(0.0)

            # Select `ch_vocal` so Inspector + COMP/EQ3/HPF FX Rack are both visible for golden PNG
            studio.selected_mixer_channel_id = "ch_vocal"
            ui.apply(studio.notebook.build_update_messages())
            png_ch = ui.render_png()
            assert png_ch.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump("mixer_complete.png", png_ch)

            # Select Master Bus & update Target LUFS `-14 -> -12`!
            studio.selected_mixer_channel_id = "__master__"
            assert studio.run_command("mixer.set_lufs mix_master -12").ok
            reloaded = ProvenanceGraph.load_json(tmp_path / "proj_mix1" / "studio.json")
            lufs_nid = str(reloaded.get("mix_master").payload["target_lufs_node_id"])
            assert float(reloaded.get(lufs_nid).as_decimal()) == pytest.approx(-12.0)

            ui.apply(studio.notebook.build_update_messages())
            png_m = ui.render_png()
            assert png_m.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump("mixer_master_inspector.png", png_m)


def test_spec019_example_2_multi_send_add_pre_post_and_remove(tmp_path: Path) -> None:
    """POS Example 2: Add a second Send bus, route `ch_vocal -> Tape Delay`, toggle PRE/POST, and remove cleanly."""
    with GessoStudioApp(tmp_path / "proj_mix2", enable_audio=False) as studio:
        res_ch = studio.run_command('mixer.create_channel mix_master name="Tape Delay" preset=tape_delay_send')
        assert res_ch.ok
        delay_ch_id = str(res_ch.data["node"]["id"])

        res_s = studio.run_command(f"mixer.add_send ch_vocal target={delay_ch_id} level=0.35 pre_fader=false")
        assert res_s.ok
        sid = str(res_s.data["send_id"])
        sends = studio.controller.graph.get("ch_vocal").payload["sends"]
        added = next(s for s in sends if s["send_id"] == sid)
        lvl_nid = str(added["level_node_id"])
        assert added["pre_fader"] is False
        assert float(studio.controller.graph.get(lvl_nid).as_decimal()) == pytest.approx(0.35)

        # Toggle PRE/POST -> flips to PRE!
        assert studio.run_command(f"mixer.toggle_send_pre ch_vocal send_id={sid}").ok
        sends2 = studio.controller.graph.get("ch_vocal").payload["sends"]
        assert next(s for s in sends2 if s["send_id"] == sid)["pre_fader"] is True

        # Remove send -> deletes private `level_node_id` cleanly!
        assert studio.run_command(f"mixer.remove_send ch_vocal send_id={sid}").ok
        assert lvl_nid not in studio.controller.graph


def test_spec019_example_3_all_param_fx_reorder_and_sidechain(tmp_path: Path) -> None:
    """POS Example 3: Reorder FX modules (`←`/`→`), edit COMP attack/release + sidechain, and edit CHORUS depth."""
    with GessoStudioApp(tmp_path / "proj_mix3", enable_audio=False) as studio:
        fx_id = str(studio.controller.graph.get("ch_vocal").payload["fx_chain_node_id"])
        # Starter Finnish Vocal chain: [hpf, eq3, comp]
        assert [m["type"] for m in studio.controller.graph.get(fx_id).payload["modules"]] == ["hpf", "eq3", "comp"]

        # Move COMP left (before EQ3): [hpf, comp, eq3]
        assert studio.run_command(f"fx.move_module {fx_id} idx=2 dir=-1").ok
        assert [m["type"] for m in studio.controller.graph.get(fx_id).payload["modules"]] == ["hpf", "comp", "eq3"]

        # Edit COMP attack_ms, release_ms & bind sidechain to `ch_piano`!
        assert studio.run_command(f"fx.set_param {fx_id} idx=1 key=attack_ms value=4").ok
        assert studio.run_command(f"fx.set_param {fx_id} idx=1 key=release_ms value=220").ok
        assert studio.run_command(f"fx.set_sidechain {fx_id} idx=1 source=ch_piano").ok

        # Add CHORUS and tweak `depth_ms`!
        assert studio.run_command(f"fx.add_module {fx_id} type=chorus").ok
        assert studio.run_command(f"fx.set_param {fx_id} idx=3 key=depth_ms value=11").ok

        reloaded = ProvenanceGraph.load_json(tmp_path / "proj_mix3" / "studio.json")
        mods = reloaded.get(fx_id).payload["modules"]
        assert float(mods[1]["attack_ms"]) == pytest.approx(4.0)
        assert float(mods[1]["release_ms"]) == pytest.approx(220.0)
        assert mods[1]["sidechain_node_id"] == "ch_piano"
        assert float(mods[3]["depth_ms"]) == pytest.approx(11.0)


def test_spec019_example_4_neg_self_send_and_invalid_lufs_guards(tmp_path: Path) -> None:
    """NEG Example 4: Self-send rejects without leaving orphan decimals; out-of-range LUFS rejects cleanly."""
    with GessoStudioApp(tmp_path / "proj_mix4", enable_audio=False) as studio:
        dec_before = len(studio.controller.graph.nodes(kind="decimal"))
        assert studio.run_command("mixer.add_send ch_piano target=ch_piano level=0.5").ok is False
        assert len(studio.controller.graph.nodes(kind="decimal")) == dec_before

        assert studio.run_command("mixer.set_lufs mix_master -99").ok is False
        assert studio.run_command("mixer.set_lufs mix_master -2").ok is False


def test_in_context_help_popover_adapts_by_view_and_stays_compact(tmp_path: Path) -> None:
    """Verify Topbar `?` button & `F1`/`Escape` open/close a compact, context-aware help card across Phrase, Track & Mixer."""
    with GessoStudioApp(tmp_path / "proj_help", enable_audio=False) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            assert studio.show_help is False
            # Click Topbar `?` button at (1280 - 196, 25)
            ui.click(1280.0 - 196.0, 25.0)
            assert studio.show_help is True
            title_p, rows_p, _ = studio._context_help_content()
            assert "Piano Roll" in title_p
            assert len(rows_p) <= 8
            hx, hy, hw, hh = studio._help_card_rect(1280.0)
            assert hw <= 440.0 and hh <= 320.0
            _maybe_dump("help_piano_roll.png", ui.render_png())

            # Switching context updates help content dynamically (Track & Mixer)
            assert studio.run_command("focus track_song open_editor=true").ok
            title_t, rows_t, _ = studio._context_help_content()
            assert "Track" in title_t and len(rows_t) <= 8

            assert studio.run_command("focus mix_master open_editor=true").ok
            title_m, rows_m, _ = studio._context_help_content()
            assert "Mixer" in title_m and len(rows_m) <= 8

            # `Escape` dismisses help card cleanly
            ui.key("Escape")
            assert studio.show_help is False
            # `F1` re-opens it
            ui.key("F1")
            assert studio.show_help is True
