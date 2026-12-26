"""Offline & headless GPU tests for `WRK-057` / `SPEC-054`:
Live MIDI CC-Learn, Mod Wheel (CC1), Pitch Bend, Aftertouch & Automation Curve Recording.
"""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path

import pytest

from core.midi_cc import (
    MidiCCBinding,
    format_midi_source,
    load_midi_bindings_file,
    map_midi_to_param,
    normalize_midi_value,
    parse_midi_source_token,
    pitch_bend_to_semitones,
    save_midi_bindings_file,
    simplify_cc_points,
    splice_track_automation,
)
from ui.gesso_app import GessoStudioApp


def test_core_midi_cc_normalization_simplification_and_tm1_splice(tmp_path: Path) -> None:
    """Verify pure-core normalization, Ramer-Douglas-Peucker simplification, TM-1 splice & fail-safe persistence."""
    assert normalize_midi_value("cc", 0) == 0.0
    assert normalize_midi_value("cc", 127) == 1.0
    assert abs(normalize_midi_value("pitch_bend", 0) - 0.5) < 1e-4
    assert normalize_midi_value("pitch_bend", -8192) == 0.0
    assert normalize_midi_value("pitch_bend", 8191) == 1.0
    assert abs(pitch_bend_to_semitones(8191, bend_range=2.0) - 2.0) < 1e-3
    assert abs(pitch_bend_to_semitones(-8192, bend_range=2.0) + 2.0) < 1e-3
    assert map_midi_to_param(0.5, -24.0, 6.0, step=0.5) == -9.0
    assert map_midi_to_param(0.0, 0.0, 1.0, invert=True) == 1.0
    assert parse_midi_source_token("cc74") == ("cc", 74)
    assert parse_midi_source_token("pb") == ("pitch_bend", -1)
    assert parse_midi_source_token("at") == ("aftertouch", -2)
    assert format_midi_source("cc", 1) == "CC1 Mod"

    # Dense 60-sample triangle sweep (-18 -> +2 -> -6 dB) simplifies cleanly without bloating studio.json!
    raw = [(i * (4.0 / 30.0), -18.0 + 20.0 * (i / 30.0)) for i in range(31)] + [
        (4.0 + i * (4.0 / 30.0), 2.0 - 8.0 * (i / 30.0)) for i in range(1, 31)
    ]
    sb, dur, pts = simplify_cc_points(raw, min_val=-36.0, max_val=6.0)
    assert sb == 0.0
    assert abs(dur - 8.0) < 1e-3
    assert len(pts) <= 6, f"Expected triangle sweep to simplify dramatically, got {len(pts)} pts"
    vals = [float(p["value"]) for p in pts]
    assert abs(vals[0] - (-18.0)) < 0.2
    assert abs(max(vals) - 2.0) < 0.2
    assert abs(vals[-1] - (-6.0)) < 0.2

    # NEG-02: TM-1 non-overlapping splice trims prior overlapping segment cleanly
    existing = [
        {"auto_id": "a1", "curve_node_id": "c1", "channel": "piano", "param": "gain_db", "start_beat": "0", "duration_beats": "8"},
        {"auto_id": "a2", "curve_node_id": "c2", "channel": "bass", "param": "gain_db", "start_beat": "0", "duration_beats": "8"},
    ]
    spliced = splice_track_automation(
        existing,
        {"auto_id": "a_new", "curve_node_id": "c_new", "channel": "piano", "param": "gain_db", "start_beat": "3", "duration_beats": "5"},
    )
    piano_autos = [a for a in spliced if a["channel"] == "piano"]
    assert len(piano_autos) == 2
    assert float(piano_autos[0]["start_beat"]) == 0.0 and float(piano_autos[0]["duration_beats"]) == 3.0
    assert float(piano_autos[1]["start_beat"]) == 3.0 and float(piano_autos[1]["duration_beats"]) == 5.0

    # NEG-01: Corrupt bindings JSON fails safe to []
    bad = tmp_path / "midi_bindings.json"
    bad.write_text("{corrupt json", encoding="utf-8")
    assert load_midi_bindings_file(bad) == []
    b = MidiCCBinding("b1", "cc", 74, -1, "voice_knob", "v1", "knob.cutoff", 0.0, 1.0, 0.01, False, "Cutoff")
    save_midi_bindings_file(bad, [b])
    assert len(load_midi_bindings_file(bad)) == 1


def test_pos01_pos02_midi_learn_modwheel_and_pitch_bend_live(tmp_path: Path) -> None:
    """POS-01 & POS-02: Interactive MIDI Learn -> WASM knob, zero-setup CC1 Mod Wheel, and Pitch Bend live audition."""
    app = GessoStudioApp(tmp_path / "proj_cc", enable_audio=True, start_audio_device=False)
    try:
        v_res = app.run_command(
            'voice.create name="Acid Lead" role=instrument engine=wasm_synth cartridge=gestate_acid_303_v1',
            toast=False,
        )
        assert v_res.ok, v_res.error
        vid = str(v_res.data["node"]["id"])
        assert app.run_command(f"view.focus {vid} open_editor=true", toast=False).ok

        # POS-02 (Zero-setup CC1 Mod Wheel before any bindings -> drives Acid 303 `cutoff`!)
        assert app.run_command("midi.cc 1 127", toast=False).ok
        knobs = dict((app.controller.graph.get(vid).payload.get("default_params") or {}).get("knobs") or {})
        assert float(knobs["cutoff"]) >= 0.99

        # POS-02 (Pitch Bend -> shifts live audition pitch cleanly & resets on 0)
        assert app.run_command("midi.pitch_bend 8191", toast=False).ok
        assert app.midi.pitch_bend_raw == 8191
        assert app.run_command("midi.note_on 60 vel=110", toast=False).ok
        pcm = app.audio.fill(4096)
        assert float(abs(pcm).max()) > 0.01
        assert app.run_command("midi.note_off 60", toast=False).ok
        assert app.run_command("midi.pitch_bend 0", toast=False).ok
        assert app.midi.pitch_bend_raw == 0

        # POS-01 (Interactive MIDI Learn: arm -> receive CC 74 -> auto-bind & update knob!)
        l_res = app.run_command(f"midi.learn voice_knob {vid} knob.resonance", toast=False)
        assert l_res.ok and l_res.data.get("armed") is True
        assert app.run_command("midi.cc 74 100", toast=False).ok
        b_res = app.run_command("midi.bindings", toast=False)
        assert b_res.ok and b_res.data["armed"] is None
        assert len(b_res.data["bindings"]) == 1
        assert b_res.data["bindings"][0]["cc"] == 74
        knobs2 = dict((app.controller.graph.get(vid).payload.get("default_params") or {}).get("knobs") or {})
        assert abs(float(knobs2["resonance"]) - round(100.0 / 127.0, 2)) <= 0.02

        # Subsequent CC 74 updates resonance immediately
        assert app.run_command("midi.cc 74 32", toast=False).ok
        knobs3 = dict((app.controller.graph.get(vid).payload.get("default_params") or {}).get("knobs") or {})
        assert abs(float(knobs3["resonance"]) - round(32.0 / 127.0, 2)) <= 0.02
    finally:
        app.close()


def test_pos03_pos04_neg01_cc_automation_curve_fx_persistence_and_undo(tmp_path: Path) -> None:
    """POS-03, POS-04 & NEG-01/NEG-02: CC automation recording -> simplified canonical `curve` + 1-step Undo + FX reload."""
    proj = tmp_path / "proj_cc_auto"
    app = GessoStudioApp(proj, enable_audio=True, start_audio_device=False)
    try:
        # Create an editable Track + bind CC 7 to `ch_piano` gain_db
        tr_id = str(app.run_command("track.create name=CCAutoTrack bars=8", toast=False).data["node"]["id"])
        assert app.run_command(f"view.focus {tr_id} open_editor=true", toast=False).ok
        assert app.run_command("midi.learn mixer_gain ch_piano gain_db cc=7 min=-24 max=6 step=0.25", toast=False).ok

        # POS-03: Record 40 dense CC 7 sweeps across beats 0..8 -> simplified canonical `curve`!
        assert app.run_command(f"midi.cc_rec_start {tr_id}", toast=False).ok
        for i in range(21):
            b = i * (4.0 / 20.0)
            v = int(round(20 + 95 * (i / 20.0)))
            assert app.run_command(f"midi.cc 7 {v} beat={b:.4f}", toast=False).ok
        for i in range(1, 21):
            b = 4.0 + i * (4.0 / 20.0)
            v = int(round(115 - 60 * (i / 20.0)))
            assert app.run_command(f"midi.cc 7 {v} beat={b:.4f}", toast=False).ok

        stop_res = app.run_command("midi.cc_rec_stop", toast=False)
        assert stop_res.ok, stop_res.error
        assert stop_res.data["curves_created"] == 1
        assert stop_res.data["raw_samples"] == 41
        assert stop_res.data["simplified_points"] <= 10
        cid = str(stop_res.data["curve_ids"][0])
        c_node = app.controller.graph.get(cid)
        assert c_node.kind == "curve"
        assert len(c_node.payload["points"]) <= 10
        tr = app.controller.graph.get(tr_id)
        assert len(tr.payload["automations"]) == 1

        # NEG-02: Overdub overlapping CC sweep on beats 2..6 succeeds with zero TM-1 overlap error!
        assert app.run_command(f"midi.cc_rec_start {tr_id}", toast=False).ok
        assert app.run_command("midi.cc 7 40 beat=2.0", toast=False).ok
        assert app.run_command("midi.cc 7 110 beat=6.0", toast=False).ok
        stop2 = app.run_command("midi.cc_rec_stop", toast=False)
        assert stop2.ok, stop2.error
        assert len(app.controller.graph.get(tr_id).payload["automations"]) == 2

        # Atomic 1-step Undo removes the overdubbed curve cleanly
        assert app.run_command("undo", toast=False).ok
        assert len(app.controller.graph.get(tr_id).payload["automations"]) == 1

        # NEG-01: Derived immutable Track rejects `midi.cc_rec_start` cleanly
        d_node = app.controller.graph.derive(
            "track.derive",
            {"source": tr_id},
            "track",
            {"name": "DerivedTrack2", "length_bars": Decimal("4"), "lanes": [], "clips": []},
        )
        bad_cc = app.run_command(f"midi.cc_rec_start {d_node.id}", toast=False)
        assert not bad_cc.ok

        # POS-04: Bind FX param on `gestate_tape_memory_v1` & verify persistence across project reload!
        fx_id = str(app.controller.graph.get("ch_piano").payload.get("fx_chain_node_id") or "")
        if not fx_id or fx_id not in app.controller.graph:
            fx_node = app.controller.graph.create_node("fx_chain", {"modules": [], "preset": "custom"}, name="TapeFX")
            fx_id = fx_node.id
        assert app.run_command(f"fx.add_module {fx_id} type=wasm_fx cartridge=gestate_tape_memory_v1", toast=False).ok
        mod_idx = len(app.controller.graph.get(fx_id).payload["modules"]) - 1
        assert app.run_command(f"midi.learn fx_param {fx_id} {mod_idx}:knob.wet cc=11", toast=False).ok
        assert app.run_command("midi.cc 11 96", toast=False).ok
        mod_w = app.controller.graph.get(fx_id).payload["modules"][mod_idx]
        assert abs(float(mod_w["knobs"]["wet"]) - round(96.0 / 127.0, 2)) <= 0.05
    finally:
        app.close()

    # Reopen project from disk -> MIDI bindings auto-reload from `midi_bindings.json`!
    app2 = GessoStudioApp(proj, enable_audio=True, start_audio_device=False)
    try:
        b2 = app2.run_command("midi.bindings", toast=False)
        assert b2.ok and len(b2.data["bindings"]) == 2
        assert (proj / "midi_bindings.json").is_file()
    finally:
        app2.close()


def test_neg03_gesso_midi_modal_layer10_and_visual_pngs(tmp_path: Path) -> None:
    """NEG-03 & visual check: verify `layer=10` invariant on MIDI modal + Voice Editor `CC` learn badges."""
    gesso = pytest.importorskip("gesso")
    app = GessoStudioApp(tmp_path / "proj_cc_ui", enable_audio=False)
    try:
        v_res = app.run_command(
            'voice.create name="Acid 303" role=instrument engine=wasm_synth cartridge=gestate_acid_303_v1',
            toast=False,
        )
        vid = str(v_res.data["node"]["id"])
        assert app.run_command(f"view.focus {vid} open_editor=true", toast=False).ok
        assert app.run_command(f"midi.learn voice_knob {vid} knob.cutoff cc=74", toast=False).ok
        assert app.run_command("midi.learn mixer_gain ch_piano gain_db cc=7", toast=False).ok
        assert app.run_command("midi.cc 74 96", toast=False).ok

        # 1. Render Voice Editor showing `CC74` badge next to Cutoff slider
        with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            Path("/tmp/wrk057_voice_cc_badges.png").write_bytes(ui.render_png())

            # Real screen-coordinate click on `btn_wasm_learn_2` (Resonance CC button) -> arms interactive MIDI Learn!
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            r_btn = wmap["btn_wasm_learn_2"]["rect"]
            ui.click(r_btn[0] + r_btn[2] * 0.5, r_btn[1] + r_btn[3] * 0.5)
            ui.apply(app.notebook.build_update_messages())
            assert app._midi_learn_armed is not None
            assert app._midi_learn_armed["param"] == "knob.resonance"

            # Clicking the armed amber pill cancels Learn cleanly
            ui.click(r_btn[0] + r_btn[2] * 0.5, r_btn[1] + r_btn[3] * 0.5)
            ui.apply(app.notebook.build_update_messages())
            assert app._midi_learn_armed is None

            # Real screen-coordinate click on the blue bound `CC74` pill (`btn_wasm_learn_1`, Cutoff) -> unlearns it!
            assert wmap["btn_wasm_learn_1"]["label"] == "CC74"
            r_cut = wmap["btn_wasm_learn_1"]["rect"]
            ui.click(r_cut[0] + r_cut[2] * 0.5, r_cut[1] + r_cut[3] * 0.5)
            msgs_after = app.notebook.build_update_messages()
            ui.apply(msgs_after)
            assert app._binding_for_target("voice_knob", vid, "knob.cutoff") is None
            assert app._midi_learn_armed is None
            wmap_after = {w["id"]: w for w in msgs_after[-1]["doc"]["widgets"]}
            assert wmap_after["btn_wasm_learn_1"]["label"] == "CC"
            Path("/tmp/wrk057_voice_cc_badges_after_unlearn.png").write_bytes(ui.render_png())

            # Clicking the now-muted `CC` pill arms Learn again cleanly
            ui.click(r_cut[0] + r_cut[2] * 0.5, r_cut[1] + r_cut[3] * 0.5)
            ui.apply(app.notebook.build_update_messages())
            assert app._midi_learn_armed is not None
            assert app._midi_learn_armed["param"] == "knob.cutoff"
            assert app.run_command("midi.learn_cancel", toast=False).ok

            # Open `▦ MIDI` modal -> verify EVERY modal widget & hit region is at `layer=10` (`BUG-064`)!
            app.show_midi_modal = True
            msgs_m = app.notebook.build_update_messages()
            ui.apply(msgs_m)
            hrs = msgs_m[-1]["doc"].get("hit_regions", [])
            midi_hrs = [h for h in hrs if str(h.get("id", "")).startswith("midi_")]
            assert midi_hrs and all(int(h.get("layer", 0)) == 10 for h in midi_hrs)
            ws = msgs_m[-1]["doc"].get("widgets", [])
            midi_ws = [w for w in ws if "midi" in str(w.get("id", "")) and w.get("id") != "btn_midi_modal"]
            assert midi_ws and all(int(w.get("layer", 0)) == 10 for w in midi_ws)
            Path("/tmp/wrk057_midi_cc_modal.png").write_bytes(ui.render_png())
    finally:
        app.close()


def test_fx_bar_cc_badge_right_click_unlearn_and_modal_binding_paging(tmp_path: Path) -> None:
    """Mixer FX Rack shows `CCxx` badges + right-click unlearns, and `▦ MIDI` modal pages > 4 bindings cleanly."""
    gesso = pytest.importorskip("gesso")
    app = GessoStudioApp(tmp_path / "proj_cc_fx_paging", enable_audio=False)
    try:
        ch = app.controller.graph.get("ch_piano")
        fx_id = str(ch.payload["fx_chain_node_id"])
        assert app.run_command("view.focus mix_master open_editor=true", toast=False).ok
        app.selected_mixer_channel_id = "ch_piano"
        # Bind 6 controls so MIDI modal paging (`▲` / `▼`) activates!
        assert app.run_command(f"midi.learn fx_param {fx_id} 0:freq_hz cc=74 min=20 max=600 step=5", toast=False).ok
        assert app.run_command("midi.learn mixer_gain ch_piano gain_db cc=7", toast=False).ok
        assert app.run_command("midi.learn mixer_pan ch_piano pan cc=10", toast=False).ok
        assert app.run_command("midi.learn mixer_gain ch_vocal gain_db cc=11", toast=False).ok
        assert app.run_command("midi.learn mixer_pan ch_vocal pan cc=12", toast=False).ok
        assert app.run_command("midi.learn mixer_master_gain mix_master gain_db cc=13", toast=False).ok

        with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            msgs_mx = app.notebook.build_update_messages()
            ui.apply(msgs_mx)
            # Verify `CC74` badge is drawn on the FX bar in Mixer FX Rack!
            cmds_mx = msgs_mx[-1]["doc"].get("screen_commands", [])
            assert any(str(c.get("text", "")) == "CC74" for c in cmds_mx)
            Path("/tmp/wrk057_mixer_fx_cc_badge.png").write_bytes(ui.render_png())

            # Right-click `fx_bar:0:0` -> unlearns `CC74` in 1 click!
            app.notebook.handle_event({"type": "pointer_down", "region_id": "fx_bar:0:0", "button": "right", "screen": [100.0, 600.0]})
            ui.apply(app.notebook.build_update_messages())
            assert app._binding_for_target("fx_param", fx_id, "0:freq_hz") is None
            assert len(app._midi_bindings) == 5

            # Open `▦ MIDI` modal -> 5 bindings shows `▲`/`▼` paging buttons at `layer=10`!
            app.show_midi_modal = True
            msgs_m1 = app.notebook.build_update_messages()
            ui.apply(msgs_m1)
            wmap1 = {w["id"]: w for w in msgs_m1[-1]["doc"]["widgets"]}
            assert "btn_midi_bind_next" in wmap1 and int(wmap1["btn_midi_bind_next"]["layer"]) == 10
            assert "btn_midi_bind_prev" in wmap1 and int(wmap1["btn_midi_bind_prev"]["layer"]) == 10

            # Page down (`▼`) -> shows binding #5 (`CC13`) and clicking `btn_midi_unlearn_0` removes binding #5 specifically!
            app.notebook.handle_event({"type": "widget_event", "id": "btn_midi_bind_next", "kind": "button"})
            ui.apply(app.notebook.build_update_messages())
            assert app._midi_bind_scroll == 1
            Path("/tmp/wrk057_midi_cc_modal_paged.png").write_bytes(ui.render_png())

            fifth_id = app._midi_bindings[1].binding_id
            app.notebook.handle_event({"type": "widget_event", "id": "btn_midi_unlearn_0", "kind": "button"})
            ui.apply(app.notebook.build_update_messages())
            assert all(b.binding_id != fifth_id for b in app._midi_bindings)
            assert len(app._midi_bindings) == 4
    finally:
        app.close()
