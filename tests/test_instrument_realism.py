"""Unit & headless UI tests for instrument pitch ranges & bowed-string playability."""
from __future__ import annotations

from pathlib import Path

from core.instrument_ranges import (
    INSTRUMENT_RANGES,
    analyze_phrase_playability,
    check_bowed_string_chord,
    pitch_label,
    resolve_instrument_range,
)
from ui.gesso_app import GessoStudioApp, KEY_RAIL_W, PR_HEADER_H, PR_RULER_H, VISIBLE_PITCH_ROWS


# ---------------------------------------------------------------------------
# 1. Pure Core Instrument Range Resolution
# ---------------------------------------------------------------------------


def test_resolve_instrument_ranges_for_wasm_stem_and_finnish_names() -> None:
    vn = resolve_instrument_range({"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_violin_v1"})
    assert vn is not None and vn.key == "violin" and vn.min_pitch == 55  # G3

    vn_fi = resolve_instrument_range({"role": "instrument", "name": "Sooloviulu"})
    assert vn_fi is not None and vn_fi.key == "violin"

    cel = resolve_instrument_range({"role": "instrument", "default_params": {"instrument": "cello"}})
    assert cel is not None and cel.key == "cello" and cel.min_pitch == 36  # C2

    ep = resolve_instrument_range({"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_epiano_v1"})
    assert ep is not None and ep.key == "epiano"

    fl = resolve_instrument_range({"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_windpipe_v1"})
    assert fl is not None and fl.key == "woodwind" and fl.max_polyphony == 1

    voc = resolve_instrument_range({"role": "vocal", "engine_id": "svs_v2", "model_ref": "fi_vocal_v2"})
    assert voc is not None and voc.key == "vocal" and voc.max_polyphony == 1

    # Drums / unpitched percussion return None (pitched shading does not apply)
    assert resolve_instrument_range({"role": "instrument", "model_ref": "gestate_drums_v1"}) is None
    assert resolve_instrument_range({"role": "instrument", "model_ref": "gestate_violin_v1"}, has_drum_map=True) is None


# ---------------------------------------------------------------------------
# 2. Exact Violin & Cello Bowed-String Playability Solver
# ---------------------------------------------------------------------------


def test_violin_double_stops_valid_and_impossible() -> None:
    vn = INSTRUMENT_RANGES["violin"]

    # Open 5th D4+A4 -> 0mm stretch, adjacent strings (D, A)
    r_open = check_bowed_string_chord([62, 69], vn)
    assert r_open.status == "ok" and r_open.stretch_mm == 0.0

    # Major 3rd A4+C#5 -> D string (f=7) + A string (f=4), stretch ~41mm -> ok
    r_3rd = check_bowed_string_chord([69, 73], vn)
    assert r_3rd.status == "ok" and r_3rd.stretch_mm < 50.0

    # 1st-position octave A3+A4 -> G string (f=2) + D string (f=7), stretch ~73mm -> ok
    r_oct = check_bowed_string_chord([57, 69], vn)
    assert r_oct.status == "ok" and 70.0 < r_oct.stretch_mm < 78.0

    # Open G3 + A4 -> open G (0 fingers) + A4 on D string (f=7) -> playable!
    r_open_g = check_bowed_string_chord([55, 69], vn)
    assert r_open_g.status == "ok" and r_open_g.stretch_mm == 0.0

    # G3 + B3 -> BOTH below D4 (62), forced onto G string -> IMPOSSIBLE!
    r_same = check_bowed_string_chord([55, 59], vn)
    assert r_same.status == "impossible"
    assert "G string" in r_same.reason

    # G#3 + C5 -> adjacent (G f=1, D f=10) stretch ~125.5mm > 115mm max -> IMPOSSIBLE!
    r_stretch = check_bowed_string_chord([56, 72], vn)
    assert r_stretch.status == "impossible"
    assert "stretch" in r_stretch.reason and r_stretch.stretch_mm > 115.0

    # A3 + C5 (fingered minor 10th) -> stretch ~108mm (96 < 108 <= 115) -> WARN!
    r_10th = check_bowed_string_chord([57, 72], vn)
    assert r_10th.status == "warn"
    assert "stretch" in r_10th.reason

    # G3 + F#6 (90) -> G3 only on G, F#6 only on A/E (>24st on D) -> non-adjacent strings!
    r_nonadj = check_bowed_string_chord([55, 90], vn)
    assert r_nonadj.status == "impossible"
    assert "non-adjacent" in r_nonadj.reason

    # 5 simultaneous notes on a 4-string violin -> IMPOSSIBLE!
    r_five = check_bowed_string_chord([55, 62, 69, 76, 81], vn)
    assert r_five.status == "impossible"
    assert "5 notes" in r_five.reason


def test_violin_triple_and_quadruple_stops() -> None:
    vn = INSTRUMENT_RANGES["violin"]

    # Classic G major triple stop: G3 (open G), D4 (open D), B4 (1st finger A) -> rolled 3-stop warn!
    r_tri = check_bowed_string_chord([55, 62, 71], vn)
    assert r_tri.status == "warn"
    assert "rolled 3-stop" in r_tri.reason

    # Classic G major 4-note chord: G3, D4, B4, G5 -> rolled 4-stop warn!
    r_quad = check_bowed_string_chord([55, 62, 71, 79], vn)
    assert r_quad.status == "warn"
    assert "rolled 4-stop" in r_quad.reason

    # Impossible triple stop: G3 + B3 + D4 (G3 and B3 both forced on G string!)
    r_bad_tri = check_bowed_string_chord([55, 59, 62], vn)
    assert r_bad_tri.status == "impossible"


def test_cello_chord_and_range() -> None:
    cel = INSTRUMENT_RANGES["cello"]
    assert check_bowed_string_chord([36, 40], cel).status == "impossible"  # C2+E2 both on C string
    assert check_bowed_string_chord([36, 43], cel).status == "ok"          # open C2+G2


# ---------------------------------------------------------------------------
# 3. Phrase-Level Sweep & Non-Blocking Diagnostics
# ---------------------------------------------------------------------------


def test_phrase_playability_flags_f3_and_overlapping_chords_but_allows_sequential_notes() -> None:
    vn = INSTRUMENT_RANGES["violin"]
    notes = [
        # 0: F3 (53) -> below G3 (55), impossible!
        {"pitch": 53, "start_beat": 0.0, "duration_beats": 1.0},
        # 1, 2: G3 + B3 simultaneous -> impossible double stop!
        {"pitch": 55, "start_beat": 2.0, "duration_beats": 1.0},
        {"pitch": 59, "start_beat": 2.0, "duration_beats": 1.0},
        # 3, 4: G3 followed sequentially by B3 (tiny 0.02b legato touch ignored!) -> OK!
        {"pitch": 55, "start_beat": 4.0, "duration_beats": 0.52},
        {"pitch": 59, "start_beat": 4.5, "duration_beats": 0.5},
        # 5: high extreme G6 (91 > comfort E6=88, <= max E7=100) -> warn!
        {"pitch": 91, "start_beat": 6.0, "duration_beats": 1.0},
    ]
    rep = analyze_phrase_playability(notes, vn)
    assert rep is not None
    assert rep.note_severity.get(0) == "impossible"
    assert "F3 below G3" in rep.note_reason[0]
    assert rep.note_severity.get(1) == "impossible"
    assert rep.note_severity.get(2) == "impossible"
    assert "G string" in rep.note_reason[1]
    assert 3 not in rep.note_severity
    assert 4 not in rep.note_severity
    assert rep.note_severity.get(5) == "warn"
    assert rep.impossible_count == 3
    assert rep.warn_count == 1
    assert rep.summary.startswith("! Violin:")


def test_monophonic_wind_warns_on_overlap_without_blocking() -> None:
    wind = INSTRUMENT_RANGES["woodwind"]
    notes = [
        {"pitch": 64, "start_beat": 0.0, "duration_beats": 1.0},
        {"pitch": 67, "start_beat": 0.0, "duration_beats": 1.0},
    ]
    rep = analyze_phrase_playability(notes, wind)
    assert rep is not None
    assert rep.impossible_count == 0
    assert rep.warn_count == 2
    assert "monophonic" in rep.summary


# ---------------------------------------------------------------------------
# 4. Headless Gesso Studio Integration (Non-Blocking Note Placement + Render)
# ---------------------------------------------------------------------------


def test_gesso_piano_roll_renders_violin_realism_without_blocking_f3(tmp_path: Path) -> None:
    with GessoStudioApp(
        tmp_path / "vn_realism",
        enable_audio=False,
        start_audio_device=False,
        initial_view="phrase",
        show_outliner=False,
    ) as studio:
        g = studio.controller.graph
        vn = g.create_node(
            "voice",
            payload={
                "name": "Concert Violin",
                "role": "instrument",
                "engine_id": "wasm_synth",
                "model_ref": "gestate_violin_v1",
                "default_params": {"instrument": "violin"},
            },
            metadata={"label": "Concert Violin"},
        )
        ph = g.create_node(
            "phrase",
            payload={
                "name": "Violin Study",
                "length_bars": 4.0,
                "notes": [
                    {"pitch": 53, "start_beat": 0.0, "dur_beats": 1.5, "velocity": 95},  # F3 (below G3!)
                    {"pitch": 55, "start_beat": 2.0, "dur_beats": 1.5, "velocity": 95},  # G3+B3 impossible
                    {"pitch": 59, "start_beat": 2.0, "dur_beats": 1.5, "velocity": 95},
                    {"pitch": 62, "start_beat": 4.0, "dur_beats": 1.5, "velocity": 95},  # D4+A4 clean!
                    {"pitch": 69, "start_beat": 4.0, "dur_beats": 1.5, "velocity": 95},
                    {"pitch": 55, "start_beat": 6.0, "dur_beats": 1.5, "velocity": 95},  # G3+D4+B4 rolled 3-stop
                    {"pitch": 62, "start_beat": 6.0, "dur_beats": 1.5, "velocity": 95},
                    {"pitch": 71, "start_beat": 6.0, "dur_beats": 1.5, "velocity": 95},
                ],
            },
            metadata={"label": "Violin Study"},
        )
        studio.selected_voice_id = vn.id
        studio.selected_phrase_id = ph.id
        studio.pr_top_pitch = 74  # Frame F3 (53) alongside G3..D5
        studio.view_mode = "phrase"
        studio.phrase_view_mode = "piano"

        # Render headless frame via Gesso HeadlessSession & click F3 (53) directly on the Piano Roll
        # to prove out-of-range pitch shading is 100% NON-BLOCKING!
        with studio.gesso.HeadlessSession(studio.notebook, 1280, 760, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            px, py, _pw, _ph = studio._pr_geometry(1280.0, 760.0)
            row_h = max(12.0, studio._pr_grid_h() / VISIBLE_PITCH_ROWS)
            grid_x = px + KEY_RAIL_W
            cx = grid_x + (8.0 - studio.pr_left_beat) * studio.pr_px_per_beat + 4.0
            cy = py + PR_HEADER_H + PR_RULER_H + (studio.pr_top_pitch - 53) * row_h + row_h * 0.5
            ui.click(cx, cy)
            ui.apply(studio.notebook.build_update_messages())

            ph_after = g.get(ph.id)
            assert len(ph_after.payload["notes"]) == 9
            assert int(ph_after.payload["notes"][-1]["pitch"]) == 53

            # Verify playability report reflects both F3 notes, G3+B3, and rolled 3-stop
            spec, rep = studio._active_playability_report(vn, ph_after.payload["notes"])
            assert spec is not None and spec.key == "violin"
            assert rep is not None and rep.impossible_count == 4 and rep.warn_count == 3

            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
            assert len(png) > 10_000
    assert pitch_label(55) == "G3"
