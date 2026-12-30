"""Tests for `WRK-123` (`SPEC-106`): Generalized DAG Child Splice (`node.splice`) & Non-Hijacking `Transpose ±12`."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ui.commands import CommandBus
from ui.gesso_app import GessoStudioApp
from ui.server import StudioApp


def _render_widgets(studio: GessoStudioApp, ui: Any) -> dict[str, dict[str, Any]]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}


def _click_widget(ui: Any, wmap: dict[str, dict[str, Any]], wid: str) -> None:
    x, y, w, h = wmap[wid]["rect"]
    ui.click(x + w * 0.5, y + h * 0.5)


def test_pos01_pos02_neg01_core_and_command_bus_splice(tmp_path: Path) -> None:
    """POS-01, POS-02 & NEG-01: 1-hop & multi-hop `node.splice`, cascade, 1-step Undo, and fail-closed guards."""
    app = StudioApp(tmp_path / "proj_wrk123")
    bus = CommandBus(app)
    g = app.graph

    # Setup: `Pad` -> `Arp` (external consumer 1) AND `Pad` -> `Render_Pad` (external consumer 2)
    r_pad = bus.execute('phrase.create "Pad" bars=2')
    assert r_pad.ok
    pad_id = str(r_pad.data["node"]["id"])
    for p in (60, 64, 67):
        assert bus.execute(f"note.add {pad_id} beat=0 dur=4 pitch={p}").ok

    r_arp = bus.execute(f"phrase.arpeggiate {pad_id} pattern=up rate=0.5 octaves=1")
    assert r_arp.ok
    arp_id = str(r_arp.data["node"]["id"])

    r_ren = app.command_render({"phrase_id": pad_id, "voice_id": "voice_piano"})
    ren_id = str(r_ren["node"]["id"])
    assert not g.is_stale(ren_id)

    # POS-01 (1-hop splice): derive `Pad (-12st)` WITHOUT replacing, then splice it into `Pad`'s external refs!
    r_tr = bus.execute(f"phrase.transpose {pad_id} -12")
    assert r_tr.ok
    tr_id = str(r_tr.data["node"]["id"])
    # Before splice: Arp & Render still point to original `Pad`
    assert g.get(arp_id).origin.inputs["phrase"] == (pad_id,)
    assert g.get(ren_id).origin.inputs["phrase"] == (pad_id,)

    r_sp = bus.execute(f"node.splice {pad_id} {tr_id}")
    assert r_sp.ok, r_sp.error
    assert r_sp.data["rewired_count"] == 2
    # Chain preserved: `Pad -> Pad (-12st)` intact!
    assert g.get(tr_id).origin.inputs["phrase"] == (pad_id,)
    # External consumers rewired onto `Pad (-12st)`!
    assert g.get(arp_id).origin.inputs["phrase"] == (tr_id,)
    assert g.get(ren_id).origin.inputs["phrase"] == (tr_id,)
    # Arp cascaded immediately to -12st pitches, Render flipped STALE cleanly!
    assert {int(n["pitch"]) for n in g.get(arp_id).payload["notes"]} == {48, 52, 55}
    assert g.is_stale(ren_id)

    # 1-step Undo restores BOTH `Arp` and `Render` back to `Pad`!
    assert bus.execute("undo").ok
    assert g.get(arp_id).origin.inputs["phrase"] == (pad_id,)
    assert g.get(ren_id).origin.inputs["phrase"] == (pad_id,)
    assert {int(n["pitch"]) for n in g.get(arp_id).payload["notes"]} == {60, 64, 67}
    assert not g.is_stale(ren_id)

    # POS-02 (Multi-hop chain splice): `Pad -> Pad (-12st) -> Pad (-12st) (Humanized)` spliced into `Pad`!
    r_hum = bus.execute(f"phrase.humanize {tr_id} timing=0.02 vel=10 seed=7")
    assert r_hum.ok
    hum_id = str(r_hum.data["node"]["id"])

    r_sp2 = bus.execute(f"node.splice {pad_id} {hum_id}")
    assert r_sp2.ok, r_sp2.error
    assert r_sp2.data["rewired_count"] == 2
    # Entire 2-hop chain `Pad -> Pad (-12st) -> Pad (-12st) (Humanized)` stays intact & acyclic!
    assert g.get(tr_id).origin.inputs["phrase"] == (pad_id,)
    assert g.get(hum_id).origin.inputs["phrase"] == (tr_id,)
    assert g.get(arp_id).origin.inputs["phrase"] == (hum_id,)
    assert g.get(ren_id).origin.inputs["phrase"] == (hum_id,)

    # NEG-01: Fail-closed on unrelated node, self-splice, kind mismatch, or delete_old=true with splice=true
    r_unrel = bus.execute('phrase.create "Unrelated" bars=2')
    unrel_id = str(r_unrel.data["node"]["id"])
    assert not bus.execute(f"node.splice {pad_id} {unrel_id}").ok
    assert not bus.execute(f"node.splice {pad_id} {pad_id}").ok
    assert not bus.execute(f"node.splice {pad_id} voice_piano").ok
    assert not bus.execute(f"node.replace {pad_id} {hum_id} splice=true delete_old=true").ok


def test_pos03_gesso_context_menu_clean_octave_and_splice_ui_screenshots(tmp_path: Path) -> None:
    """POS-03: Right-click `Transpose -12` branches cleanly without hijacking refs; child menu offers `↳ Splice Into <Parent>` and parent `Replace With…` lists `↳ <Child>`."""
    with GessoStudioApp(tmp_path / "proj_wrk123_ui", clean_starter=True, enable_audio=False) as studio:
        g = studio.controller.graph
        r_p = studio.run_command('phrase.create "7/4 Pad" bars=2')
        assert r_p.ok
        pad_id = str(r_p.data["node"]["id"])
        for p in (60, 64, 67):
            assert studio.run_command(f"note.add {pad_id} beat=0 dur=4 pitch={p}").ok

        r_arp = studio.run_command(f"phrase.arpeggiate {pad_id} pattern=up rate=0.5 octaves=1")
        assert r_arp.ok
        arp_id = str(r_arp.data["node"]["id"])
        assert studio.run_command("view.canvas").ok

        with studio.gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            _render_widgets(studio, ui)

            # 1. Right-click `7/4 Pad` -> click `Transpose -12 (Octave ↓)` -> must NOT hijack `Arp`!
            studio.open_context_menu(pad_id, 380.0, 140.0)
            wmap1 = _render_widgets(studio, ui)
            tr_wid = next((wid for wid, w in wmap1.items() if "Transpose -12" in str(w.get("label", ""))), None)
            assert tr_wid is not None
            assert "Replace" not in str(wmap1[tr_wid].get("label", ""))
            _click_widget(ui, wmap1, tr_wid)
            _render_widgets(studio, ui)

            tr_id = str(studio.focal_node_id)
            assert tr_id != pad_id and g.get(tr_id).origin.command == "phrase.transpose"
            assert g.get(arp_id).origin.inputs["phrase"] == (pad_id,), "Transpose -12 must NOT hijack existing Arp ref!"

            # 2. Right-click `7/4 Pad` -> `Replace With…` lists `↳ 7/4 Pad (-12st)`!
            studio.open_context_menu(pad_id, 380.0, 140.0)
            wmap_par = _render_widgets(studio, ui)
            rep_opts = wmap_par["ctx_replace_sel"].get("options") or []
            rep_map = {
                (o[0] if isinstance(o, (list, tuple)) else o["value"]): (o[1] if isinstance(o, (list, tuple)) else o["label"])
                for o in rep_opts
            }
            assert tr_id in rep_map and rep_map[tr_id].startswith("↳ "), f"Expected chained child in Replace With: {rep_map}"
            Path("/tmp/wrk123_ctx_menu_parent_1280.png").write_bytes(ui.render_png())

            # 3. Right-click derived child `7/4 Pad (-12st)` -> shows `↳ Splice Into 7/4 Pad (1)` AND keeps `× Delete Phrase` visible!
            studio.open_context_menu(tr_id, 420.0, 140.0)
            wmap_ch = _render_widgets(studio, ui)
            sp_wid = next((wid for wid, w in wmap_ch.items() if "↳ Splice Into" in str(w.get("label", ""))), None)
            assert sp_wid is not None, f"Missing Splice shortcut in child menu: {[w.get('label') for w in wmap_ch.values()]}"
            assert any("Delete Phrase" in str(w.get("label", "")) for w in wmap_ch.values()), "× Delete Phrase must not be truncated!"
            Path("/tmp/wrk123_ctx_menu_child_1280.png").write_bytes(ui.render_png())

            # Click `↳ Splice Into 7/4 Pad (1)` -> rewires `Arp` onto `7/4 Pad (-12st)` & cascades pitches!
            _click_widget(ui, wmap_ch, sp_wid)
            _render_widgets(studio, ui)
            assert g.get(tr_id).origin.inputs["phrase"] == (pad_id,)
            assert g.get(arp_id).origin.inputs["phrase"] == (tr_id,)
            assert {int(n["pitch"]) for n in g.get(arp_id).payload["notes"]} == {48, 52, 55}
