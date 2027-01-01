"""Tests for `WRK-134` (`SPEC-110`): Live Tonality & Meter Compass (`core/tonality_compass.py` + Gesso UI)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from core.tonality_compass import analyze_tonality_and_meter
from ui.gesso_app import GessoStudioApp


def _n(pitch: int, start: float, dur: float = 1.0, vel: int = 96) -> dict[str, Any]:
    return {
        "pitch": int(pitch),
        "start_beat": Decimal(str(start)),
        "dur_beats": Decimal(str(dur)),
        "velocity": int(vel),
    }


def _render(studio: GessoStudioApp, ui: Any) -> dict[str, Any]:
    msgs = studio.notebook.build_update_messages()
    ui.apply(msgs)
    return msgs[-1]["doc"]


def _rects_overlap(r1: list[float] | tuple[float, ...], r2: list[float] | tuple[float, ...]) -> bool:
    x1, y1, w1, h1 = map(float, r1)
    x2, y2, w2, h2 = map(float, r2)
    return not (x1 + w1 <= x2 + 0.5 or x2 + w2 <= x1 + 0.5 or y1 + h1 <= y2 + 0.5 or y2 + h2 <= y1 + 0.5)


# --- Pure-Stdlib Core Tests (`SPEC-110` POS/NEG + Meter Variants) ---


def test_pos1_on_key_d_minor_melody() -> None:
    """POS-1: On-key D minor melody stays locked on D minor and 4/4."""
    notes = [
        _n(62, 0.0, 1.0, 108),  # D4
        _n(65, 1.0, 0.5, 92),   # F4
        _n(69, 1.5, 1.0, 100),  # A4
        _n(67, 2.5, 0.5, 90),   # G4
        _n(65, 3.0, 0.5, 94),   # F4
        _n(64, 3.5, 0.5, 90),   # E4
        _n(62, 4.0, 2.0, 110),  # D4 cadence
    ]
    rep = analyze_tonality_and_meter(notes, target_key="D minor", time_sig="4/4", length_bars=2.0)
    assert rep.tonal_status == "on_key"
    assert rep.detected_key == "D minor"
    assert rep.target_in_scale_pct == 100.0
    assert rep.out_of_scale_count == 0
    assert rep.meter_status == "locked"
    assert rep.note_roles[0] == "tonic"
    assert rep.note_roles[2] == "dominant"


def test_pos2_relative_major_drift_d_minor_to_f_major() -> None:
    """POS-2: All notes in D minor scale, yet accent/cadence gravity pulls unmistakably to F major."""
    notes = [
        _n(65, 0.0, 1.5, 110),  # F4
        _n(69, 1.5, 0.5, 92),   # A4
        _n(72, 2.0, 1.0, 106),  # C5
        _n(70, 3.0, 0.5, 92),   # Bb4
        _n(69, 3.5, 0.5, 94),   # A4
        _n(67, 4.0, 1.0, 96),   # G4
        _n(65, 5.0, 3.0, 112),  # F4 cadence
    ]
    rep = analyze_tonality_and_meter(notes, target_key="D minor", time_sig="4/4", length_bars=2.0)
    assert rep.target_in_scale_pct == 100.0
    assert rep.tonal_status == "relative_drift"
    assert rep.detected_key == "F major"
    assert "F major" in rep.tonal_reason


def test_pos3_chromatic_twelve_tone_atonal_row() -> None:
    """POS-3: Equal-weight 12-tone row is classified as `atonal` with 12/12 pitch classes and high entropy."""
    row = [60, 66, 63, 69, 67, 61, 71, 65, 62, 68, 64, 70]
    notes = [_n(p, i * 0.5, 0.5, 92) for i, p in enumerate(row)]
    rep = analyze_tonality_and_meter(notes, target_key="C major", time_sig="4/4", length_bars=2.0)
    assert rep.tonal_status == "atonal"
    assert rep.distinct_pcs == 12
    assert rep.unused_pcs == ()
    assert rep.entropy >= 0.95


def test_pos4_six_eight_drifting_into_three_four() -> None:
    """POS-4: 6/8 phrase accented strictly on 0.0, 1.0, 2.0 (zero 1.5 pulses) flags drift toward 3/4."""
    notes = []
    for bar in range(4):
        b0 = bar * 3.0
        notes.extend([
            _n(60, b0 + 0.0, 1.0, 112),
            _n(64, b0 + 1.0, 1.0, 108),
            _n(67, b0 + 2.0, 1.0, 108),
        ])
    rep = analyze_tonality_and_meter(notes, target_key="C major", time_sig="6/8", length_bars=4.0)
    assert rep.meter_status == "drifting"
    assert "3/4" in rep.felt_meter


def test_neg1_empty_and_single_note_never_crash() -> None:
    """NEG-1: Empty or 1-note phrase returns `empty` cleanly without ZeroDivisionError."""
    rep0 = analyze_tonality_and_meter([], target_key="D minor", time_sig="4/4", length_bars=2.0)
    assert rep0.tonal_status == "empty"
    assert rep0.meter_status == "empty"
    assert rep0.tonal_drift_bars == ()
    assert rep0.meter_drift_bars == ()

    rep1 = analyze_tonality_and_meter([_n(62, 0.0, 1.0, 96)], target_key="D minor", time_sig="4/4", length_bars=1.0)
    assert rep1.tonal_status == "empty"
    assert rep1.meter_status == "empty"


def test_neg2_five_four_three_plus_two_locked() -> None:
    """NEG-2: 5/4 with clear 3+2 accents must stay locked and NOT false-alarm as 4/4."""
    notes = []
    for bar in range(4):
        b0 = bar * 5.0
        notes.extend([
            _n(62, b0 + 0.0, 3.0, 110),
            _n(69, b0 + 3.0, 2.0, 102),
        ])
    rep = analyze_tonality_and_meter(notes, target_key="D minor", time_sig="5/4", length_bars=4.0)
    assert rep.meter_status == "locked"
    assert "3+2" in rep.detected_grouping


def test_key_drift_bar_diagnostics_and_odd_meters() -> None:
    """Key drift marks exact out-of-scale notes & bars; 7/8, 9/8, and flat-pulse 6/8 diagnose accurately."""
    # Bar 1 in C major, Bar 2 jumps straight into F# major (F#, A#, C#, D#)
    drift_notes = [
        _n(60, 0.0, 1.0, 100), _n(64, 1.0, 1.0, 96), _n(67, 2.0, 1.0, 96), _n(72, 3.0, 1.0, 98),
        _n(66, 4.0, 1.0, 108), _n(70, 5.0, 1.0, 104), _n(73, 6.0, 1.0, 104), _n(66, 7.0, 1.0, 112),
    ]
    rep = analyze_tonality_and_meter(drift_notes, target_key="C major", time_sig="4/4", length_bars=2.0)
    assert rep.tonal_status == "key_drift"
    assert rep.out_of_scale_count == 4
    assert 2 in rep.tonal_drift_bars
    assert rep.note_roles[:4] == ("tonic", "in_scale", "dominant", "tonic")
    assert all(r == "out_of_scale" for r in rep.note_roles[4:])

    # 7/8 (2+2+3)
    notes_78 = []
    for bar in range(4):
        b0 = bar * 3.5
        notes_78.extend([
            _n(62, b0 + 0.0, 1.0, 112),
            _n(65, b0 + 1.0, 1.0, 104),
            _n(69, b0 + 2.0, 1.5, 108),
        ])
    rep78 = analyze_tonality_and_meter(notes_78, target_key="D minor", time_sig="7/8", length_bars=4.0)
    assert rep78.meter_status == "locked"
    assert "2+2+3" in rep78.detected_grouping

    # 9/8 (2+2+2+3 aksak)
    notes_98 = []
    for bar in range(4):
        b0 = bar * 4.5
        notes_98.extend([
            _n(62, b0 + 0.0, 1.0, 112),
            _n(65, b0 + 1.0, 1.0, 102),
            _n(67, b0 + 2.0, 1.0, 104),
            _n(69, b0 + 3.0, 1.5, 108),
        ])
    rep98 = analyze_tonality_and_meter(notes_98, target_key="D minor", time_sig="9/8", length_bars=4.0)
    assert rep98.meter_status == "locked"
    assert "2+2+2+3" in rep98.detected_grouping

    # Flat velocity / uniform 8th-note stream in 6/8 -> ambiguous pulse
    flat_68 = [_n(60 + (i % 5), i * 0.5, 0.5, 90) for i in range(12)]
    rep_flat = analyze_tonality_and_meter(flat_68, target_key="C major", time_sig="6/8", length_bars=2.0)
    assert rep_flat.meter_status == "ambiguous"


def test_meter_autocorr_cross_rhythms_syncopation_and_barline_crossings() -> None:
    """Sharpened meter diagnostics: shifted cross-rhythms, syncopation, barline ties, irregular free feel, and zero false alarms."""
    # 1. Phase-shifted 3/4 cycle inside 4/4 (accent every 3 beats starting at 0.5!)
    shifted_34 = []
    for k in range(4):
        base = 0.5 + k * 3.0
        shifted_34.extend([
            _n(62, base, 1.0, 112),
            _n(65, base + 1.0, 0.5, 84),
            _n(69, base + 2.0, 0.5, 84),
        ])
    rep_s34 = analyze_tonality_and_meter(shifted_34, target_key="D minor", time_sig="4/4", length_bars=4.0)
    assert rep_s34.meter_status == "drifting"
    assert "3/4" in rep_s34.felt_meter
    assert rep_s34.suggested_meter == "3/4"
    assert len(rep_s34.top_meter_candidates) >= 2

    # 2. 7/8 (3.5-beat) riff repeating inside 4/4
    riff_78 = []
    for k in range(4):
        base = k * 3.5
        riff_78.extend([
            _n(62, base, 1.0, 112),
            _n(65, base + 1.0, 1.0, 96),
            _n(69, base + 2.0, 1.5, 108),
        ])
    rep_78_in_44 = analyze_tonality_and_meter(riff_78, target_key="D minor", time_sig="4/4", length_bars=4.0)
    assert rep_78_in_44.meter_status == "drifting"
    assert "7/8" in rep_78_in_44.felt_meter
    assert rep_78_in_44.suggested_meter == "7/8"

    # 3. 1.5-beat dotted-quarter hemiola inside 4/4 (2 bars!)
    hemiola = [_n(62 + (i % 3) * 2, i * 1.5, 1.5, 108) for i in range(6)]
    rep_hem = analyze_tonality_and_meter(hemiola, target_key="D minor", time_sig="4/4", length_bars=3.0)
    assert rep_hem.meter_status == "drifting"
    assert "6/8" in rep_hem.felt_meter or "3/8" in rep_hem.felt_meter
    assert rep_hem.suggested_meter == "6/8"

    # 4. Syncopated 4/4 groove (hits beat 1 of B1, then off-beats + ties across B2 barline)
    sync_44 = [
        _n(62, 0.0, 0.5, 102),
        _n(65, 1.5, 1.0, 104),
        _n(69, 3.5, 1.0, 108),  # crosses barline at 4.0!
        _n(67, 5.5, 1.0, 100),
        _n(62, 7.0, 1.0, 96),
    ]
    rep_sync = analyze_tonality_and_meter(sync_44, target_key="D minor", time_sig="4/4", length_bars=2.0)
    assert rep_sync.meter_status == "syncopated"
    assert rep_sync.barline_crossings >= 1
    assert rep_sync.offbeat_pct >= 45.0

    # 5. Irregular / free unmetered rhythm avoiding beat 1 and crossing barlines
    free_44 = [
        _n(62, 0.25, 0.75, 104),
        _n(65, 1.75, 0.75, 100),
        _n(69, 3.5, 1.25, 110),   # crosses B2 (4.0)
        _n(67, 5.25, 0.75, 102),
        _n(65, 6.75, 0.5, 98),
        _n(62, 7.5, 1.25, 112),   # crosses B3 (8.0)
        _n(64, 9.25, 0.75, 100),
    ]
    rep_free = analyze_tonality_and_meter(free_44, target_key="D minor", time_sig="4/4", length_bars=3.0)
    assert rep_free.meter_status == "drifting"
    assert "Irregular" in rep_free.felt_meter
    assert rep_free.barline_crossings >= 2

    # 6. Flowing accented 6/8 eighth-note melody stays cleanly locked (no false alarm!)
    flow_68 = []
    for bar in range(2):
        b0 = bar * 3.0
        for step, vel in ((0.0, 112), (0.5, 78), (1.0, 76), (1.5, 106), (2.0, 78), (2.5, 76)):
            flow_68.append(_n(62 + int(step * 2), b0 + step, 0.5, vel))
    rep_flow68 = analyze_tonality_and_meter(flow_68, target_key="D minor", time_sig="6/8", length_bars=2.0)
    assert rep_flow68.meter_status == "locked"
    assert "3+3" in rep_flow68.detected_grouping


# --- Headless Gesso UI & Visual Verification Tests ---


def test_gesso_compass_button_popover_overlay_and_rekey_handoff_headless(tmp_path: Path) -> None:
    """Headless Gesso UI flow at 1280x760 and 1024x720 + zero-overlap checks + PNG capture."""
    with GessoStudioApp(tmp_path / "proj_wrk134_ui", clean_starter=False, enable_audio=False) as studio:
        g = studio.controller.graph
        # Set project key to D minor
        assert studio.run_command('node.set #project.key "D minor"').ok

        # Phrase 1: D minor target, but relative drift toward F major!
        p_drift = g.create_node(
            "phrase",
            {
                "name": "F-Major Drift Melody",
                "length_bars": Decimal("2"),
                "notes": [
                    _n(65, 0.0, 1.5, 110),
                    _n(69, 1.5, 0.5, 92),
                    _n(72, 2.0, 1.0, 106),
                    _n(70, 3.0, 0.5, 92),
                    _n(69, 3.5, 0.5, 94),
                    _n(67, 4.0, 1.0, 96),
                    _n(65, 5.0, 3.0, 112),
                ],
            },
            name="F-Major Drift Melody",
        )
        # Phrase 2: Chromatic / 12-tone row + out-of-scale notes for overlay & atonal checks
        row = [60, 66, 63, 69, 67, 61, 71, 65, 62, 68, 64, 70]
        p_atonal = g.create_node(
            "phrase",
            {
                "name": "12-Tone Row",
                "length_bars": Decimal("2"),
                "notes": [_n(p, i * 0.5, 0.5, 94) for i, p in enumerate(row)],
            },
            name="12-Tone Row",
        )
        # Phrase 3: Bar 1 on-key D minor, Bar 2 accidental drift (F#, C#, G#) for live overlay PNG
        p_overlay = g.create_node(
            "phrase",
            {
                "name": "Overlay Drift Demo",
                "length_bars": Decimal("2"),
                "notes": [
                    _n(62, 0.0, 1.0, 104),
                    _n(65, 1.0, 1.0, 96),
                    _n(69, 2.0, 1.0, 98),
                    _n(70, 3.0, 1.0, 94),
                    _n(66, 4.0, 1.0, 106),  # F#4 out-of-scale
                    _n(73, 5.0, 1.0, 102),  # C#5 out-of-scale
                    _n(68, 6.0, 1.0, 104),  # G#4 out-of-scale
                    _n(66, 7.0, 1.0, 108),  # F#4 out-of-scale
                ],
            },
            name="Overlay Drift Demo",
        )
        # Phrase 4: 7/8 riff written on a 4/4 grid to verify 1-click `✓ Use 7/8` suggestion!
        riff_78_notes = []
        for k in range(4):
            base = k * 3.5
            riff_78_notes.extend([
                _n(62, base, 1.0, 112),
                _n(65, base + 1.0, 1.0, 96),
                _n(69, base + 2.0, 1.5, 108),
            ])
        p_meter_drift = g.create_node(
            "phrase",
            {
                "name": "Hidden 7/8 Riff",
                "length_bars": Decimal("4"),
                "notes": riff_78_notes,
            },
            name="Hidden 7/8 Riff",
        )
        assert studio.run_command(f"view.focus {p_drift.id} open_editor=true").ok

        def _click(wid: str) -> None:
            studio.notebook.handle_event({"type": "widget_event", "kind": "button", "id": wid})

        def _tabs(wid: str, val: str) -> None:
            studio.notebook.handle_event({"type": "widget_event", "kind": "segmented_tabs", "id": wid, "value": val})

        def _select(wid: str, val: str) -> None:
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": wid, "value": val})

        with studio.gesso.HeadlessSession(studio.notebook, 1280, 760, software=True) as ui:
            doc0 = _render(studio, ui)
            wmap0 = {w["id"]: w for w in doc0["widgets"]}
            assert "btn_pr_cp_toggle" in wmap0
            assert "btn_pr_compass_toggle" in wmap0
            # Zero overlap between `◎ Key` and `⇄ CP` in Bottom Take Bar
            assert not _rects_overlap(wmap0["btn_pr_compass_toggle"]["rect"], wmap0["btn_pr_cp_toggle"]["rect"])
            assert wmap0["btn_pr_compass_toggle"]["rect"][0] < wmap0["btn_pr_cp_toggle"]["rect"][0]

            # Open Compass popover
            _click("btn_pr_compass_toggle")
            assert studio.show_compass_modal

            # Enable Tonal Lens -> persists cleanly in phrase.metadata
            _tabs("cmp_overlay_tabs", "tonal")
            assert studio.compass_overlay_enabled is True
            assert studio.compass_lens == "tonal"
            meta_on = g.get(p_drift.id).metadata
            assert meta_on.get("compass_enabled") is True
            assert meta_on.get("compass_lens") == "tonal"

            doc_modal = _render(studio, ui)
            wmap_m = {w["id"]: w for w in doc_modal["widgets"]}
            assert "btn_cmp_adopt_key" in wmap_m
            assert "btn_cmp_open_rekey" in wmap_m
            assert not _rects_overlap(wmap_m["btn_cmp_adopt_key"]["rect"], wmap_m["btn_cmp_open_rekey"]["rect"])
            assert not _rects_overlap(wmap_m["btn_cmp_open_rekey"]["rect"], wmap_m["btn_cmp_done"]["rect"])
            Path("/tmp/wrk134_compass_modal_1280.png").write_bytes(ui.render_png())

            # Test Target Key override persistence & auto reset
            _select("cmp_target_root", "G")
            _select("cmp_target_mode", "dorian")
            assert g.get(p_drift.id).metadata.get("compass_target_key") == "G dorian"
            _select("cmp_target_root", "auto")
            assert "compass_target_key" not in g.get(p_drift.id).metadata

            # Test `⇄ Open Re-Key…` handoff prefills `From = F major`, `To = D minor`!
            _click("btn_cmp_open_rekey")
            assert not studio.show_compass_modal
            assert studio.show_rekey_modal
            assert (studio._rk_from_root, studio._rk_from_mode) == ("F", "major")
            assert (studio._rk_to_root, studio._rk_to_mode) == ("D", "minor")
            studio.show_rekey_modal = False

            # Reopen Compass & test `✓ Set #key -> F major` updates `#project.key`
            _click("btn_pr_compass_toggle")
            assert studio.show_compass_modal
            _click("btn_cmp_adopt_key")
            kn = g.get_tag_node("project.key")
            assert kn is not None and str(kn.payload.get("value")) == "F major"
            # Turn overlay off -> omits keys cleanly from metadata
            _tabs("cmp_overlay_tabs", "off")
            meta_off = g.get(p_drift.id).metadata
            assert "compass_enabled" not in meta_off
            assert "compass_lens" not in meta_off
            _click("btn_cmp_done")
            assert not studio.show_compass_modal

            # Switch to Overlay Drift Demo with BOTH `⇄ CP` and `◎ Key` overlays enabled simultaneously!
            assert studio.run_command('node.set #project.key "D minor"').ok
            assert studio.run_command(f"view.focus {p_overlay.id} open_editor=true").ok
            assert studio.run_command("view.counterpoint on lens=strict").ok
            _click("btn_pr_compass_toggle")
            _tabs("cmp_overlay_tabs", "tonal")
            _click("btn_cmp_done")
            _render(studio, ui)
            Path("/tmp/wrk134_compass_overlay_1280.png").write_bytes(ui.render_png())

            # Test Meter Drift suggestion + 1-click `✓ Use 7/8` button + Undo!
            assert studio.run_command(f"view.focus {p_meter_drift.id} open_editor=true").ok
            _click("btn_pr_compass_toggle")
            doc_md = _render(studio, ui)
            wmap_md = {w["id"]: w for w in doc_md["widgets"]}
            assert "btn_cmp_adopt_meter" in wmap_md
            Path("/tmp/wrk134_compass_meter_suggest_1280.png").write_bytes(ui.render_png())

            _click("btn_cmp_adopt_meter")
            assert str(g.get(p_meter_drift.id).payload.get("time_sig")) == "7/8"
            # After switching to 7/8, phrase is now locked and `btn_cmp_adopt_meter` disappears!
            doc_md2 = _render(studio, ui)
            assert "btn_cmp_adopt_meter" not in {w["id"] for w in doc_md2["widgets"]}
            _click("btn_cmp_done")

        # Compact viewport (1024x720) with Atonal / 12-Tone Row + Atonal Lens
        assert studio.run_command(f"view.focus {p_atonal.id} open_editor=true").ok
        with studio.gesso.HeadlessSession(studio.notebook, 1024, 720, software=True) as ui_sm:
            _click("btn_pr_compass_toggle")
            _tabs("cmp_overlay_tabs", "atonal")
            assert studio.compass_lens == "atonal"
            doc_sm = _render(studio, ui_sm)
            wmap_sm = {w["id"]: w for w in doc_sm["widgets"]}
            assert "btn_pr_compass_toggle" in wmap_sm
            assert "btn_pr_cp_toggle" in wmap_sm
            assert not _rects_overlap(wmap_sm["btn_pr_compass_toggle"]["rect"], wmap_sm["btn_pr_cp_toggle"]["rect"])
            Path("/tmp/wrk134_compass_modal_1024.png").write_bytes(ui_sm.render_png())
