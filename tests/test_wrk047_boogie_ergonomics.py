"""WRK-047 tests: drum_map auto-frame, Follow Chords FX, Grace/Fall/Sustain shells, Track markers, unified mixer.bounce."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from core import (
    default_kind_registry,
    effective_note_duration,
    evaluate_note_shells,
    follow_chords_phrase,
    generate_chord_phrase,
    normalize_note_shells,
)
from engine.guide_synth import GuideNote, render_notes_to_guide
from engine.mixer_dsp import apply_note_shells_to_audio
from ui.gesso_app import VISIBLE_PITCH_ROWS, GessoStudioApp


def _make_app(tmp_path: Path) -> GessoStudioApp:
    return GessoStudioApp(tmp_path / "proj", enable_audio=False)


# ---------------------------------------------------------------------------
# 1. Chord-Following Motifs (`follow_chords` pure stdlib + `ƒ Lab` FX + STALE)
# ---------------------------------------------------------------------------


def test_follow_chords_pure_root_and_snap() -> None:
    chords = generate_chord_phrase("C7 | F7 | G7", key="C major", bars=3.0, octave=3, voicing="close")
    motif = {
        "name": "Boogie Riff",
        "length_bars": 1,
        "notes": [
            {"pitch": 48, "start_beat": "0", "dur_beats": "1", "velocity": 100},
            {"pitch": 52, "start_beat": "1", "dur_beats": "1", "velocity": 95},
            {"pitch": 55, "start_beat": "2", "dur_beats": "1", "velocity": 95},
            {"pitch": 57, "start_beat": "3", "dur_beats": "1", "velocity": 95},
        ],
    }

    followed = follow_chords_phrase(motif, chords, mode="root")
    notes = followed["notes"]
    assert float(followed["length_bars"]) == pytest.approx(3.0)
    assert len(notes) == 12
    assert [int(n["pitch"]) for n in notes[:4]] == [48, 52, 55, 57]
    assert [int(n["pitch"]) for n in notes[4:8]] == [53, 57, 60, 62]
    assert [int(n["pitch"]) for n in notes[8:12]] == [55, 59, 62, 64]

    snapped = follow_chords_phrase(motif, chords, mode="snap_tones")
    assert len(snapped["notes"]) == 12
    c7_pcs = {0, 4, 7, 10}
    f7_pcs = {5, 9, 0, 3}
    g7_pcs = {7, 11, 2, 5}
    assert all(int(n["pitch"]) % 12 in c7_pcs for n in snapped["notes"][:4])
    assert all(int(n["pitch"]) % 12 in f7_pcs for n in snapped["notes"][4:8])
    assert all(int(n["pitch"]) % 12 in g7_pcs for n in snapped["notes"][8:12])


def test_follow_chords_in_phrase_lab_tracks_provenance(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    try:
        g = app.controller.graph
        r_ch = app.run_command('phrase.chords "C7 | F7 | G7" bars=3 name=Chords12', toast=False)
        assert r_ch.ok, r_ch.error
        ch_id = str(r_ch.data["node"]["id"])

        r_mo = app.run_command("phrase.create name=Riff1 bars=1", toast=False)
        assert r_mo.ok, r_mo.error
        mo_id = str(r_mo.data["node"]["id"])
        app.run_command(f"note.add {mo_id} pitch=48 beat=0 dur=1 vel=100", toast=False)
        app.run_command(f"note.add {mo_id} pitch=52 beat=1 dur=1 vel=95", toast=False)

        r_bd = app.run_command(f'phrase.arrange name="BoogieLab" bars=3 seed_phrase={mo_id}', toast=False)
        assert r_bd.ok, r_bd.error
        bd_id = str(r_bd.data["node"]["id"])
        blk_id = g.get(bd_id).origin.params["blocks"][0]["block_id"]
        r_fx = app.run_command(
            f"lab.fx_add {bd_id} block_id={blk_id} kind=follow_chords phrase_id={ch_id} mode=root",
            toast=False,
        )
        assert r_fx.ok, r_fx.error

        bd = g.get(bd_id)
        assert ch_id in (bd.origin.inputs.get("phrases") or ())
        pitches = [int(n["pitch"]) for n in bd.payload["notes"]]
        assert pitches == [48, 52, 53, 57, 55, 59]
    finally:
        app.close()


# ---------------------------------------------------------------------------
# 2. Expressive Note Shells (`grace`, `fall`, `sustain`)
# ---------------------------------------------------------------------------


def test_expressive_note_shells_core_and_dsp() -> None:
    shells = normalize_note_shells([
        {"type": "grace", "in_st": -1.0, "in_beats": 0.1},
        {"type": "fall", "out_st": -5.0, "out_beats": 0.4},
        {"type": "sustain", "extra_beats": 1.5},
    ])
    assert [s["type"] for s in shells] == ["grace", "fall", "sustain"]

    eff = effective_note_duration(shells, 0.5, sec_per_beat=0.5)
    assert eff == pytest.approx(1.25)

    p0, _, _, _ = evaluate_note_shells(shells, 0.0, 0.5, sec_per_beat=0.5)
    pmid, _, _, _ = evaluate_note_shells(shells, 0.25, 0.5, sec_per_beat=0.5)
    pend, _, _, _ = evaluate_note_shells(shells, 1.24, 0.5, sec_per_beat=0.5)
    assert p0 == pytest.approx(-1.0, abs=0.05)
    assert abs(pmid) < 0.05
    assert pend < -4.0

    sr = 24000
    dry = render_notes_to_guide([GuideNote(0.0, 0.25, 60, 0.9)], 1.2, sample_rate=sr, sec_per_beat=0.5)
    sust = render_notes_to_guide(
        [GuideNote(0.0, 0.25, 60, 0.9, shells=({"type": "sustain", "extra_beats": 1.0},))],
        1.2,
        sample_rate=sr,
        sec_per_beat=0.5,
    )
    s0, s1 = int(0.40 * sr), int(0.65 * sr)
    assert float(np.sqrt(np.mean(dry[s0:s1] ** 2))) < 1e-4
    assert float(np.sqrt(np.mean(sust[s0:s1] ** 2))) > 0.02

    tone_t = np.arange(int(sr * 1.0)) / float(sr)
    tone = (0.3 * np.sin(2.0 * np.pi * 440.0 * tone_t)).astype(np.float32)
    stereo = np.stack([tone, tone], axis=-1)
    notes_in = [{"start_sec": 0.0, "end_sec": 0.8, "shells": [{"type": "grace", "in_st": -2.0}, {"type": "fall", "out_st": -4.0}]}]
    mod = apply_note_shells_to_audio(stereo, sr, notes_in, bpm=120.0)
    assert mod.shape == stereo.shape
    assert np.all(np.isfinite(mod))
    assert float(np.max(np.abs(mod - stereo))) > 0.05


# ---------------------------------------------------------------------------
# 3. Track Timeline Section Markers (`core/kinds.py` + `ui/commands.py`)
# ---------------------------------------------------------------------------


def test_track_section_markers_and_legacy_hash_parity(tmp_path: Path) -> None:
    base = default_kind_registry().validate_and_normalize("track", {"name": "Arr", "length_bars": 8, "clips": []})
    assert "markers" not in base

    app = _make_app(tmp_path)
    try:
        r_tr = app.run_command("track.create name=Song bars=16", toast=False)
        assert r_tr.ok, r_tr.error
        tid = str(r_tr.data["node"]["id"])

        assert app.run_command(f'track.add_marker {tid} beat=16 label="Chorus 1" color=#10B981', toast=False).ok
        assert app.run_command(f"track.add_marker {tid} beat=0 label=Intro", toast=False).ok
        assert app.run_command(f"track.add_marker {tid} beat=32 label=Solo", toast=False).ok

        markers = app.controller.graph.get(tid).payload["markers"]
        assert [m["label"] for m in markers] == ["Intro", "Chorus 1", "Solo"]
        assert [float(m["beat"]) for m in markers] == [0.0, 16.0, 32.0]

        assert app.run_command(f"track.remove_marker {tid} beat=16", toast=False).ok
        markers2 = app.controller.graph.get(tid).payload["markers"]
        assert [m["label"] for m in markers2] == ["Intro", "Solo"]
    finally:
        app.close()


# ---------------------------------------------------------------------------
# 4. Unified `mixer.bounce` auto-routing `#project.arrangement`
# ---------------------------------------------------------------------------


def test_mixer_bounce_auto_routes_project_arrangement(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    try:
        g = app.controller.graph
        r_p = app.run_command("phrase.create name=Lead bars=2", toast=False)
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])
        app.run_command(f"note.add {pid} pitch=60 beat=0 dur=2 vel=100", toast=False)
        app.run_command(f"note.add {pid} pitch=64 beat=2 dur=2 vel=100", toast=False)

        r_v = app.run_command("voice.create name=GuideLead role=instrument engine=guide_synth", toast=False)
        assert r_v.ok
        vid = str(r_v.data["node"]["id"])

        r_ren = app.run_command(f"render.run {pid} {vid} seed=1", toast=False)
        assert r_ren.ok, r_ren.error
        rid = str(r_ren.data["node"]["id"])

        # Create a clean mix_board whose channel has NO direct source_node_id
        bid = g.create_node(
            "mix_board",
            {"name": "ArrMix", "channel_ids": [], "master_gain_db": "0", "master_fx": []},
            name="arr_mix",
        ).id
        assert app.run_command(f"mixer.create_channel {bid} name=lead", toast=False).ok

        r_tr = app.run_command("track.create name=Arrangement bars=4", toast=False)
        assert r_tr.ok
        tid = str(r_tr.data["node"]["id"])
        app.run_command(f"tag.set project.arrangement {tid}", toast=False)
        app.run_command(f"track.add_lane {tid} label=Lead channel=lead", toast=False)
        lead_lane_id = g.get(tid).payload["lanes"][-1]["lane_id"]
        assert app.run_command(f"track.add_clip {tid} {rid} lane={lead_lane_id} beat=0", toast=False).ok

        r_b = app.run_command(f"mixer.bounce {bid}", toast=False)
        assert r_b.ok, r_b.error
        mix_node_id = str(r_b.data["node"]["id"])
        mix_node = g.get(mix_node_id)
        assert mix_node.origin.inputs.get("track") == (tid,)
        assert float(mix_node.payload["duration_sec"]) > 0.5
        audio, _sr = app.controller.runner.blob_store.get_audio(mix_node.payload["audio_sha256"])
        assert float(np.max(np.abs(audio))) > 0.01

        assert app.run_command(f"track.add_clip {tid} {rid} lane={lead_lane_id} beat=4", toast=False).ok
        assert g.is_stale(mix_node_id)
    finally:
        app.close()


# ---------------------------------------------------------------------------
# 5. Piano Roll `drum_map` auto-frame + Visual GPU Snapshots
# ---------------------------------------------------------------------------


def test_drum_map_auto_frame_and_visual_snapshots(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    try:
        r_v = app.run_command(
            "voice.create name=Drums role=instrument engine=wasm_synth cartridge=gestate_drums_v1",
            toast=False,
        )
        assert r_v.ok, r_v.error
        dvid = str(r_v.data["node"]["id"])

        r_p = app.run_command("phrase.create name=ShuffleBeat bars=2", toast=False)
        assert r_p.ok
        dpid = str(r_p.data["node"]["id"])
        for b, p in [(0, 36), (1, 42), (2, 38), (2.67, 42), (3, 51), (4, 36), (6, 38), (7, 49)]:
            app.run_command(f"note.add {dpid} pitch={p} beat={b} dur=0.5 vel=105", toast=False)
        app.run_command(f"note.toggle_shell {dpid} idx=0 type=grace", toast=False)
        app.run_command(f"note.toggle_shell {dpid} idx=0 type=sustain", toast=False)

        app.run_command(f"view.focus {dpid} open_editor=true", toast=False)
        app.run_command(f"view.select_voice {dvid}", toast=False)
        app.selected_note_indices = {0}
        dmap = app._active_drum_map()
        assert 36 in dmap and 38 in dmap and 51 in dmap
        vis_lo = app.pr_top_pitch - VISIBLE_PITCH_ROWS + 1
        vis_hi = app.pr_top_pitch
        assert vis_lo <= 36 and vis_hi >= 54, f"Drum kit 36..54 not framed in [{vis_lo}, {vis_hi}]"

        r_tr = app.run_command("track.create name=BoogieArr bars=16", toast=False)
        assert r_tr.ok
        tid = str(r_tr.data["node"]["id"])
        app.run_command(f"track.add_marker {tid} beat=0 label=Intro color=#F59E0B", toast=False)
        app.run_command(f'track.add_marker {tid} beat=16 label="Chorus 1" color=#10B981', toast=False)
        app.run_command(f"track.add_marker {tid} beat=32 label=Solo color=#38BDF8", toast=False)
        app.run_command(f"track.add_marker {tid} beat=48 label=Ending color=#EC4899", toast=False)

        with app.gesso.HeadlessSession(app.notebook, 1220, 686, software=True) as ui:
            app.run_command(f"view.focus {dpid} open_editor=true", toast=False)
            app.run_command(f"view.select_voice {dvid}", toast=False)
            app.selected_note_indices = {0}
            app._active_shell_type = "sustain"
            ui.apply(app.notebook.build_update_messages())
            # BUG-051 regression: clicking `+` / `−` on `sustain` shell steps `extra_beats` cleanly without TypeError!
            out_inc = app.notebook.handle_event({"type": "widget_event", "id": "btn_sh_p0_inc", "kind": "button"})
            assert not any(m.get("type") == "error" for m in (out_inc or ())), out_inc
            s_sh = next(s for s in app.controller.graph.get(dpid).payload["notes"][0]["shells"] if s["type"] == "sustain")
            assert float(s_sh["extra_beats"]) == pytest.approx(2.0)
            out_dec = app.notebook.handle_event({"type": "widget_event", "id": "btn_sh_p0_dec", "kind": "button"})
            assert not any(m.get("type") == "error" for m in (out_dec or ())), out_dec
            s_sh2 = next(s for s in app.controller.graph.get(dpid).payload["notes"][0]["shells"] if s["type"] == "sustain")
            assert float(s_sh2["extra_beats"]) == pytest.approx(1.5)
            if os.environ.get("SUPER_STUDIO_DUMP_PNG") == "1":
                Path("/tmp/wrk047_drum_map.png").write_bytes(ui.render_png())

            app.run_command(f"view.focus {tid} open_editor=true", toast=False)
            app._tr_selected_marker_beat = 16.0
            ui.apply(app.notebook.build_update_messages())
            # Inline rename + color change via bottom Marker Editor
            app.notebook.handle_event({"type": "widget_event", "id": "tr_marker_label_in", "kind": "text_input", "value": "Kertosäe 1", "submitted": True})
            m_renamed = next(m for m in app.controller.graph.get(tid).payload["markers"] if abs(float(m["beat"]) - 16.0) < 0.05)
            assert m_renamed["label"] == "Kertosäe 1"
            app.notebook.handle_event({"type": "widget_event", "id": "tr_marker_color_sel", "kind": "dropdown", "value": "#EC4899"})
            m_recol = next(m for m in app.controller.graph.get(tid).payload["markers"] if abs(float(m["beat"]) - 16.0) < 0.05)
            assert m_recol["color"] == "#EC4899"
            ui.apply(app.notebook.build_update_messages())
            if os.environ.get("SUPER_STUDIO_DUMP_PNG") == "1":
                Path("/tmp/wrk047_track_markers.png").write_bytes(ui.render_png())
    finally:
        app.close()
