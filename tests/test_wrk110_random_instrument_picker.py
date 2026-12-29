"""Tests for WRK-110: Random Instrument Picker (`voice.random`, Cartridge Browser `✦ Rnd` & Voice Editor `✦ Rnd`)."""
from __future__ import annotations

from pathlib import Path

from engine.cartridge_library import scan_cartridge_index
from ui.gesso_app import GessoStudioApp, _import_gesso


def _rects_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    return (ax0 < bx0 + bw - 0.5) and (bx0 < ax0 + aw - 0.5) and (ay0 < by0 + bh - 0.5) and (by0 < ay0 + ah - 0.5)


def test_wrk110_voice_random_command_create_update_family_and_undo(tmp_path: Path) -> None:
    """`voice.random` creates/rolls non-repeating WASM Synth voices with preset knobs, respects `family=`, and undoes in 1 step."""
    with GessoStudioApp(
        tmp_path / "proj_cmd",
        clean_starter=False,
        enable_audio=False,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        # 1. Create a brand-new random WASM instrument voice
        r_new = studio.run_command("voice.random create=true seed=11", toast=False)
        assert r_new.ok, r_new.summary
        vid = str(r_new.data["node"]["id"])
        vnode = studio.controller.graph.get(vid)
        assert vnode.payload["engine_id"] == "wasm_synth"
        assert vnode.payload["role"] == "instrument"
        first_cart = str(vnode.payload["model_ref"])
        assert first_cart

        # 2. Roll the active voice in-place -> guarantees a DIFFERENT cartridge and 1-step Undo
        r_roll = studio.run_command(f"voice.random {vid} seed=29", toast=False)
        assert r_roll.ok, r_roll.summary
        second_cart = str(studio.controller.graph.get(vid).payload["model_ref"])
        assert second_cart != first_cart
        assert r_roll.data["cartridge_id"] == second_cart

        r_undo = studio.run_command("undo", toast=False)
        assert r_undo.ok
        assert studio.controller.graph.get(vid).payload["model_ref"] == first_cart

        # 3. Family filter works (pick a real family from installed cartridges)
        entries = scan_cartridge_index("synth")
        fams = sorted({e.family for e in entries if e.family})
        assert fams
        target_fam = fams[0]
        fam_ids = {e.id for e in entries if e.family == target_fam}
        r_fam = studio.run_command(f"voice.random create=true family={target_fam} seed=5", toast=False)
        assert r_fam.ok, r_fam.summary
        assert r_fam.data["cartridge_id"] in fam_ids

        # 4. Invalid family fails closed
        r_bad = studio.run_command("voice.random create=true family=nonexistent_family_xyz", toast=False)
        assert not r_bad.ok


def test_wrk110_cartridge_browser_and_voice_editor_rnd_ui_and_pngs(tmp_path: Path) -> None:
    """Cartridge Browser `✦ Rnd` and Voice Editor `✦ Rnd` / `✦ +Rnd` work cleanly with zero overlap at 1280 & 1024."""
    gesso = _import_gesso()
    with GessoStudioApp(
        tmp_path / "proj_ui",
        clean_starter=False,
        enable_audio=False,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        # Spawn a random WASM voice and open Voice Editor
        r0 = studio.run_command("voice.random create=true seed=3", toast=False)
        assert r0.ok
        vid = str(r0.data["node"]["id"])
        studio.run_command(f"view.focus {vid} open_editor=true", toast=False)

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            ctx = studio.notebook.ctx
            studio._render_studio(ctx)
            ui.apply(studio.notebook.build_update_messages())
            wmap = {w.id: tuple(w.rect) for w in studio.notebook._widgets if getattr(w, "rect", None)}
            for wid in ("btn_new_voice", "btn_new_random_voice", "btn_open_voice_designer", "btn_voice_wasm_browse", "btn_voice_wasm_rnd"):
                assert wid in wmap, f"Missing widget {wid}"
            assert not _rects_overlap(wmap["btn_new_voice"], wmap["btn_new_random_voice"])
            assert not _rects_overlap(wmap["btn_new_random_voice"], wmap["btn_open_voice_designer"])
            assert not _rects_overlap(wmap["btn_voice_wasm_browse"], wmap["btn_voice_wasm_rnd"])
            Path("/tmp/wrk110_voice_editor_rnd_1280.png").write_bytes(ui.render_png())

            # Click Voice Editor `✦ Rnd` -> rolls active voice to a different cartridge!
            before_cart = str(studio.controller.graph.get(vid).payload["model_ref"])
            br = wmap["btn_voice_wasm_rnd"]
            ui.click(br[0] + br[2] * 0.5, br[1] + br[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            after_cart = str(studio.controller.graph.get(vid).payload["model_ref"])
            assert after_cart != before_cart

            # Click toolbar `✦ +Rnd` -> spawns and focuses a brand-new random WASM voice!
            v_count_before = len(studio.controller.graph.nodes(kind="voice"))
            nr = wmap["btn_new_random_voice"]
            ui.click(nr[0] + nr[2] * 0.5, nr[1] + nr[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            assert len(studio.controller.graph.nodes(kind="voice")) == v_count_before + 1

            # Open Cartridge Browser -> verify `✦ Rnd` button layout & click behavior
            studio.open_cartridge_browser("synth", ctx=ctx)
            studio._render_studio(ctx)
            ui.apply(studio.notebook.build_update_messages())
            wmap_cb = {w.id: tuple(w.rect) for w in studio.notebook._widgets if getattr(w, "rect", None)}
            assert "btn_cb_random" in wmap_cb
            assert not _rects_overlap(wmap_cb["cb_search_in"], wmap_cb["btn_cb_random"])
            assert not _rects_overlap(wmap_cb["btn_cb_random"], wmap_cb["cb_origin_sel"])

            prev_sel = studio._cb_selected_id
            cr = wmap_cb["btn_cb_random"]
            ui.click(cr[0] + cr[2] * 0.5, cr[1] + cr[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._cb_selected_id != prev_sel
            assert studio._cb_status.startswith("✦ Random:")
            Path("/tmp/wrk110_cartridge_browser_rnd.png").write_bytes(ui.render_png())

            # Close browser and also verify compact 1024x720 Voice Editor layout (zero overlap!)
            studio._cb_close_browser()

        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_sm:
            studio._render_studio(studio.notebook.ctx)
            ui_sm.apply(studio.notebook.build_update_messages())
            wmap_sm = {w.id: tuple(w.rect) for w in studio.notebook._widgets if getattr(w, "rect", None)}
            assert not _rects_overlap(wmap_sm["btn_new_voice"], wmap_sm["btn_new_random_voice"])
            assert not _rects_overlap(wmap_sm["btn_new_random_voice"], wmap_sm["btn_open_voice_designer"])
            assert not _rects_overlap(wmap_sm["btn_open_voice_designer"], wmap_sm["seed_input"])
            assert not _rects_overlap(wmap_sm["btn_voice_wasm_browse"], wmap_sm["btn_voice_wasm_rnd"])
            Path("/tmp/wrk110_voice_editor_rnd_1024.png").write_bytes(ui_sm.render_png())
