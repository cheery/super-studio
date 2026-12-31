"""WRK-127: Voice Knobs `✦ Rand` Randomize button & `voice.update ... randomize_knobs=true`."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.wasm_cartridge import resolve_cartridge
from ui.commands import CommandBus
from ui.gesso_app import GessoStudioApp
from ui.server import StudioApp


def _render_widgets(studio: GessoStudioApp, ui: Any) -> dict[str, dict[str, Any]]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}


def test_voice_update_randomize_knobs_and_undo(tmp_path: Path) -> None:
    app = StudioApp(tmp_path)
    bus = CommandBus(app)
    v_res = bus.execute('voice.create name="Pad" engine=wasm_synth model=gestate_stereopad_v1')
    assert v_res.ok, v_res.error
    vid = v_res.data["node"]["id"]
    cart = resolve_cartridge("gestate_stereopad_v1")
    assert len(cart.knobs) >= 4

    # Deterministic seeded roll
    r1 = bus.execute(f"voice.update {vid} randomize_knobs=true seed=123")
    assert r1.ok, r1.error
    k1 = dict(app.graph.get(vid).payload["default_params"]["knobs"])
    assert set(k1.keys()) == {k.id for k in cart.knobs}
    for kdef in cart.knobs:
        assert float(kdef.min_val) <= float(k1[kdef.id]) <= float(kdef.max_val)

    # Canonical command contains concrete knob.<id>=... values for deterministic replay
    assert all(f"knob.{k.id}=" in (r1.line or "") for k in cart.knobs)

    # Different seed yields different values
    r2 = bus.execute(f"voice.update {vid} randomize_knobs=true seed=456")
    assert r2.ok, r2.error
    k2 = dict(app.graph.get(vid).payload["default_params"]["knobs"])
    assert k2 != k1

    # 1-step Undo restores previous knobs atomically
    assert app.undo() is not None
    assert dict(app.graph.get(vid).payload["default_params"]["knobs"]) == k1

    # Explicit knob override wins over randomize_knobs
    r3 = bus.execute(f"voice.update {vid} randomize_knobs=true seed=789 knob.brightness=0.77")
    assert r3.ok, r3.error
    k3 = dict(app.graph.get(vid).payload["default_params"]["knobs"])
    assert abs(float(k3["brightness"]) - 0.77) < 1e-4


def test_gesso_voice_knobs_rand_button_layout_and_click(tmp_path: Path) -> None:
    with GessoStudioApp(tmp_path / "proj_wrk127", clean_starter=True, enable_audio=False) as studio:
        r_v = studio.run_command('voice.create "Lush Pad" engine=wasm_synth model=gestate_stereopad_v1')
        assert r_v.ok, r_v.error
        vid = str(r_v.data["node"]["id"])
        assert studio.run_command(f"view.focus {vid} open_editor=true").ok

        gesso = studio.gesso
        ordered = ["btn_wasm_audition", "btn_wasm_live_toggle", "btn_wasm_rand_knobs", "btn_wasm_reset_knobs"]

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            wmap = _render_widgets(studio, ui)
            for wid in ordered:
                assert wid in wmap, f"Missing {wid} at 1280x720"
            rects = [wmap[wid]["rect"] for wid in ordered]
            for a, b in zip(rects, rects[1:]):
                assert a[0] + a[2] < b[0], f"Overlap at 1280x720: {a} vs {b}"

            before = dict(studio.controller.graph.get(vid).payload["default_params"].get("knobs") or {})
            studio.notebook.handle_event({"type": "widget_event", "kind": "button", "id": "btn_wasm_rand_knobs"})
            _render_widgets(studio, ui)
            after = dict(studio.controller.graph.get(vid).payload["default_params"].get("knobs") or {})
            assert len(after) >= 4 and after != before
            Path("/tmp/wrk127_voice_knobs_1280.png").write_bytes(ui.render_png())

            assert studio.run_command("undo").ok
            restored = dict(studio.controller.graph.get(vid).payload["default_params"].get("knobs") or {})
            assert restored == before

        with gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_n:
            wmap_n = _render_widgets(studio, ui_n)
            for wid in ordered:
                assert wid in wmap_n, f"Missing {wid} at 1024x720"
            rects_n = [wmap_n[wid]["rect"] for wid in ordered]
            for a, b in zip(rects_n, rects_n[1:]):
                assert a[0] + a[2] < b[0], f"Overlap at 1024x720: {a} vs {b}"
            Path("/tmp/wrk127_voice_knobs_1024.png").write_bytes(ui_n.render_png())
