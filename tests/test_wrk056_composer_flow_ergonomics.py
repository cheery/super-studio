"""Offline tests for `WRK-056` / `SPEC-043` Composer Flow Ergonomics.

Covers all 4 upgrades (`POS-01..04`, `NEG-01..04`) plus headless Gesso UI interactions:
  1. In-place Take Voice Switch (`ProvenanceGraph.rewire_derivation_input` + `take.set_voice`).
  2. Track Bar Insert / Shift (`shift_track_payload_bars` + `track.insert_bars`).
  3. Curated Reference Presets on all 10 WASM Synth & 4 WASM FX cartridges (`voice.update preset=` / `fx.set_param preset=`).
  4. Procedural `Punch / Overlay` FX in `ƒ Lab` (`punch_overlay_phrase` + `lab.fx_add kind=punch` + cycle check).
"""
from __future__ import annotations

from pathlib import Path
import pytest

from core import (
    CycleError,
    punch_overlay_phrase,
    shift_track_payload_bars,
)
from engine.wasm_cartridge import discover_cartridges
from engine.wasm_fx import discover_fx_cartridges
from ui.gesso_app import GessoStudioApp


def _gallop_phrase_payload() -> dict:
    notes = []
    for bar in range(4):
        b0 = bar * 4.0
        for beat in range(4):
            for off in (0.0, 0.5, 0.75):
                notes.append({"start_beat": str(b0 + beat + off), "dur_beats": "0.25", "pitch": 69, "velocity": 96})
    return {"name": "Gallop", "length_bars": "4", "notes": notes, "lyrics_text": "", "language": "fi"}


def _power_turnaround_payload() -> dict:
    return {
        "name": "Power Pop",
        "length_bars": "1",
        "notes": [
            {"start_beat": "0", "dur_beats": "0.25", "pitch": 72, "velocity": 100},
            {"start_beat": "0.5", "dur_beats": "0.25", "pitch": 71, "velocity": 96},
            {"start_beat": "0.75", "dur_beats": "0.25", "pitch": 72, "velocity": 100},
        ],
        "lyrics_text": "",
        "language": "fi",
    }


def test_pos01_and_neg01_take_voice_switch_in_place_and_undo(tmp_path: Path) -> None:
    with GessoStudioApp(tmp_path / "proj", enable_audio=False, auto_sync_external=False) as app:
        g = app.controller.graph
        # Create two distinct WASM synth voices so offline recompute is instant & deterministic
        r_v1 = app.run_command("voice.create Bell engine=wasm_synth cartridge=gestate_bronze_bell_v1")
        assert r_v1.ok
        v1 = r_v1.data["node"]["id"]
        r_v2 = app.run_command("voice.create Saw engine=wasm_synth cartridge=gestate_polysaw_v1")
        assert r_v2.ok
        v2 = r_v2.data["node"]["id"]

        # Render a take with v1 and place it on track_song
        r_ren = app.run_command(f"render.run phrase_piano {v1} engine=wasm_synth seed=42")
        assert r_ren.ok
        take_id = r_ren.data["node"]["id"]
        sha_before = g.get(take_id).payload["audio_sha256"]

        r_add = app.run_command(f"track.add_clip track_song {take_id} beat=4 lane=lane_piano channel=piano")
        assert r_add.ok

        # POS-01: Switch Voice in-place from Bell -> Saw without re-wiring track_song!
        r_sw = app.run_command(f"take.set_voice {take_id} {v2} async=false")
        assert r_sw.ok, r_sw.error or r_sw.summary
        take_after = g.get(take_id)
        assert take_after.origin is not None
        assert take_after.origin.inputs["voice"] == (v2,)
        assert take_after.origin.command == "audio.render.wasm_synth"
        assert take_after.payload["audio_sha256"] != sha_before
        assert not g.is_stale(take_id)
        # Track clip still points to the exact same take_id!
        clips = g.get("track_song").payload["clips"]
        assert any(c["source_node_id"] == take_id for c in clips)

        # Right-click context menu on take offers 1-click Switch Voice items!
        menu_items = app._build_context_menu_items(take_after)
        assert any(cmd.startswith(f"take.set_voice {take_id} ") for _, cmd, _ in menu_items)

        # Undo restores previous voice cleanly
        r_undo = app.run_command("history.undo")
        assert r_undo.ok
        assert g.get(take_id).origin.inputs["voice"] == (v1,)

        # NEG-01: Reject non-realization target or non-voice target
        r_bad1 = app.run_command(f"take.set_voice phrase_piano {v2} async=false")
        assert not r_bad1.ok
        r_bad2 = app.run_command(f"take.set_voice {take_id} phrase_piano async=false")
        assert not r_bad2.ok


def test_pos02_and_neg02_track_insert_and_shift_bars(tmp_path: Path) -> None:
    # Pure core unit test (POS-02 & NEG-02)
    tp = {
        "name": "Arrangement",
        "length_bars": "8",
        "time_sig": "4/4",
        "lanes": [{"lane_id": "l1", "label": "Lead", "default_channel": "piano"}],
        "clips": [
            {"clip_id": "c1", "source_node_id": "r1", "lane_id": "l1", "channel": "piano", "start_beat": "0", "gain_db": "0"},
            {"clip_id": "c2", "source_node_id": "r1", "lane_id": "l1", "channel": "piano", "start_beat": "16", "gain_db": "0"},
        ],
        "automations": [
            {"auto_id": "a1", "curve_node_id": "cv1", "lane_id": "l1", "channel": "master", "param": "gain_db", "start_beat": "16", "duration_beats": "8"},
        ],
        "markers": [
            {"marker_id": "m1", "beat": "0", "label": "Start", "color": "#38BDF8"},
            {"marker_id": "m2", "beat": "16", "label": "Chorus", "color": "#F59E0B"},
        ],
        "meter_changes": [{"bar": 5, "time_sig": "3/4"}],
    }
    shifted = shift_track_payload_bars(tp, at_bar=1, delta_bars=4)
    assert shifted["length_bars"] == "12"
    assert [c["start_beat"] for c in shifted["clips"]] == ["16", "32"]
    assert shifted["automations"][0]["start_beat"] == "32"
    assert [m["beat"] for m in shifted["markers"]] == ["16", "32"]
    assert shifted["meter_changes"] == [{"bar": 9, "time_sig": "3/4"}]

    # NEG-02: shifting earlier than beat 0 raises ValueError
    with pytest.raises(ValueError):
        shift_track_payload_bars(tp, at_bar=1, delta_bars=-4)

    # CommandBus + Undo/Redo round-trip
    with GessoStudioApp(tmp_path / "proj2", enable_audio=False, auto_sync_external=False) as app:
        r_ren = app.run_command("render.run phrase_piano voice_piano engine=guide_synth seed=42")
        tid = r_ren.data["node"]["id"]
        app.run_command(f"track.add_clip track_song {tid} beat=0 lane=lane_piano channel=piano")
        app.run_command("track.add_marker track_song beat=0 label=Intro")
        r_ins = app.run_command("track.insert_bars track_song 4 at_bar=1")
        assert r_ins.ok, r_ins.error or r_ins.summary
        tr = app.controller.graph.get("track_song")
        assert int(float(tr.payload["length_bars"])) == 12
        assert float(tr.payload["clips"][0]["start_beat"]) == 16.0
        assert float(tr.payload["markers"][0]["beat"]) == 16.0
        # Undo restores 8 bars & beat 0 in 1 step
        app.run_command("history.undo")
        tr_u = app.controller.graph.get("track_song")
        assert int(float(tr_u.payload["length_bars"])) == 8
        assert float(tr_u.payload["clips"][0]["start_beat"]) == 0.0


def test_pos03_and_neg03_wasm_cartridge_presets_synth_and_fx(tmp_path: Path) -> None:
    synths = discover_cartridges()
    fxs = discover_fx_cartridges()
    assert len(synths) >= 10
    assert len(fxs) >= 4
    for c in synths:
        assert len(c.presets) >= 3, f"Synth cartridge {c.id} must ship >= 3 presets"
        k_ids = {k.id for k in c.knobs}
        for pr in c.presets:
            assert pr.knobs and set(pr.knobs.keys()).issubset(k_ids)
    for c in fxs:
        assert len(c.presets) >= 3, f"FX cartridge {c.id} must ship >= 3 presets"
        k_ids = {k.id for k in c.knobs}
        for pr in c.presets:
            assert pr.knobs and set(pr.knobs.keys()).issubset(k_ids)

    with GessoStudioApp(tmp_path / "proj3", enable_audio=False, auto_sync_external=False) as app:
        g = app.controller.graph
        r_v = app.run_command("voice.create Gamelan engine=wasm_synth cartridge=gestate_bronze_bell_v1")
        vid = r_v.data["node"]["id"]

        # POS-03: Apply preset on Voice
        r_pr = app.run_command(f"voice.update {vid} preset=gamelan")
        assert r_pr.ok, r_pr.error or r_pr.summary
        knobs = g.get(vid).payload["default_params"]["knobs"]
        assert abs(knobs["shimmer"] - 0.68) < 1e-4
        assert abs(knobs["decay_knob"] - 0.72) < 1e-4

        # NEG-03: Unknown preset rejected
        r_bad = app.run_command(f"voice.update {vid} preset=no_such_preset")
        assert not r_bad.ok

        # POS-03 FX: Apply preset on WASM FX module
        fx_id = g.get("ch_piano").payload["fx_chain_node_id"]
        r_add = app.run_command(f"fx.add_module {fx_id} type=wasm_fx cartridge=gestate_shimmer_reverb_v1")
        assert r_add.ok
        mods = g.get(fx_id).payload["modules"]
        w_idx = len(mods) - 1
        r_fxp = app.run_command(f"fx.set_param {fx_id} idx={w_idx} key=preset value=cathedral_shimmer")
        assert r_fxp.ok, r_fxp.error or r_fxp.summary
        fx_knobs = g.get(fx_id).payload["modules"][w_idx]["knobs"]
        assert abs(fx_knobs["shimmer"] - 0.68) < 1e-4
        assert abs(fx_knobs["decay"] - 0.84) < 1e-4

        # NEG-03 FX: Unknown FX preset rejected
        r_fbad = app.run_command(f"fx.set_param {fx_id} idx={w_idx} key=preset value=bogus_preset")
        assert not r_fbad.ok


def test_pos04_and_neg04_procedural_punch_overlay_fx_and_cycle_guard(tmp_path: Path) -> None:
    # POS-04: Pure core punch_overlay_phrase recreates Ravit teknomaailmaan's Melody (Powerful)!
    base = _gallop_phrase_payload()
    ov = _power_turnaround_payload()
    punched = punch_overlay_phrase(base, ov, every_bars=1.0, at_beat=1.0, window_beats=1.0, mode="replace")
    assert len(punched["notes"]) == len(base["notes"])  # 3 notes replaced by 3 notes per bar
    b1_notes = [n for n in punched["notes"] if 1.0 - 1e-4 <= float(n["start_beat"]) < 2.0 - 1e-4]
    assert [n["pitch"] for n in b1_notes] == [72, 71, 72]
    b0_notes = [n for n in punched["notes"] if float(n["start_beat"]) < 1.0 - 1e-4]
    assert [n["pitch"] for n in b0_notes] == [69, 69, 69]

    # Layer mode keeps base notes underneath
    layered = punch_overlay_phrase(base, ov, every_bars=1.0, at_beat=1.0, window_beats=1.0, mode="layer")
    assert len(layered["notes"]) == len(base["notes"]) + 4 * 3

    # End-to-end in `ƒ Lab` (`phrase.arrange`) with live DAG cascade & NEG-04 cycle guard
    with GessoStudioApp(tmp_path / "proj4", enable_audio=False, auto_sync_external=False) as app:
        g = app.controller.graph
        p_base = g.create_node("phrase", base, name="Gallop", label="Gallop")
        p_ov = g.create_node("phrase", ov, name="Power Pop", label="Power Pop")
        r_bd = app.run_command("phrase.arrange bars=4")
        assert r_bd.ok
        bd_id = r_bd.data["node"]["id"]
        r_blk = app.run_command(f"lab.add_block {bd_id} {p_base.id} beat=0")
        assert r_blk.ok
        blk_id = r_blk.data["block_id"]
        r_fx = app.run_command(
            f"lab.fx_add {bd_id} block_id={blk_id} kind=punch phrase_id={p_ov.id} every_bars=1 at_beat=1 window_beats=1 mode=replace"
        )
        assert r_fx.ok, r_fx.error or r_fx.summary
        bd = g.get(bd_id)
        assert p_ov.id in bd.origin.inputs["phrases"]
        b1_pitches = [n["pitch"] for n in bd.payload["notes"] if 1.0 - 1e-4 <= float(n["start_beat"]) < 2.0 - 1e-4]
        assert b1_pitches == [72, 71, 72]

        # NEG-04: Self-referential punch phrase raises CycleError cleanly
        r_cyc = app.run_command(
            f"lab.fx_add {bd_id} block_id={blk_id} kind=punch phrase_id={bd_id} every_bars=1 at_beat=1 window_beats=1"
        )
        assert not r_cyc.ok
        err_s = (r_cyc.error or r_cyc.summary).lower()
        assert "cycle" in err_s or "self-loop" in err_s
