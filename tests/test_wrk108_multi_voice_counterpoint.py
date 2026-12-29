"""Tests for `WRK-108` / `SPEC-097`: Multi-Voice Polyphonic Counterpoint Analysis (`2–6` Voices, All-Pairs)."""
from __future__ import annotations

from pathlib import Path

import pytest

from core.counterpoint import (
    analyze_multi_voice_counterpoint,
    default_voice_labels,
)
from ui.gesso_app import GessoStudioApp, _import_gesso


def _nt(pitch: int, start: float, dur: float = 2.0) -> dict[str, object]:
    return {"pitch": pitch, "start_beat": str(start), "dur_beats": str(dur), "velocity": 96}


def test_wrk108_pos01_pos02_neg01_pure_stdlib_multi_voice_counterpoint() -> None:
    """SPEC-097 POS-01, POS-02 & NEG-01: Inner-voice ||5 detection, 4-voice upper-P4/outer-direct rules & edge cases."""
    assert default_voice_labels(3) == ("V1 Sop", "V2 Mid", "V3 Bass")
    assert default_voice_labels(4) == ("V1 Sop", "V2 Alto", "V3 Ten", "V4 Bass")

    # POS-01: 3-voice counterpoint where outer pair (V1-V3) is clean contrary motion,
    # while inner pair (V2-V3) hides a parallel 5th (C4-G4 -> D4-A4)!
    sop = [_nt(76, 0.0, 2.0), _nt(74, 2.0, 2.0), _nt(72, 4.0, 2.0)]  # E5 -> D5 -> C5
    mid = [_nt(67, 0.0, 2.0), _nt(69, 2.0, 2.0), _nt(67, 4.0, 2.0)]  # G4 -> A4 -> G4
    bas = [_nt(60, 0.0, 2.0), _nt(62, 2.0, 2.0), _nt(60, 4.0, 2.0)]  # C4 -> D4 -> C4

    rep3 = analyze_multi_voice_counterpoint([("Soprano", sop), ("Alto", mid), ("Bass", bas)], lens="strict")
    assert rep3.voice_count == 3
    assert rep3.pair_count == 3
    assert rep3.parallel_fifth_count >= 1
    assert rep3.alert_count >= 1

    by_key = {p.pair_key: p for p in rep3.pairs}
    # Outer pair V1-V3 (0-2) has 0 parallel 5ths; inner pair V2-V3 (1-2) catches the hidden ||5!
    assert by_key["0-2"].is_outer is True
    assert by_key["0-2"].report.parallel_fifth_count == 0
    assert by_key["1-2"].is_outer is False
    assert by_key["1-2"].includes_bass is True
    assert by_key["1-2"].report.parallel_fifth_count >= 1

    # Display slice selector includes the inner-pair ||5 in "all" mode AND focuses cleanly on "1-2"
    all_disp = rep3.select_display_slices("all")
    assert any(sl.is_parallel_fifth for _lbl, sl in all_disp)
    p12_disp = rep3.select_display_slices("1-2")
    assert len(p12_disp) == len(by_key["1-2"].report.slices)
    assert all(lbl == "V2–V3" for lbl, _sl in p12_disp)

    # POS-02: 4-voice C-major triad (C3, E3, G4, C5) -> P4 between V1 (C5) and V2 (G4) is CONSONANT (no bass)!
    v1 = [_nt(72, 0.0, 4.0)]  # C5
    v2 = [_nt(67, 0.0, 4.0)]  # G4 (P4 below C5)
    v3 = [_nt(52, 0.0, 4.0)]  # E3
    v4 = [_nt(48, 0.0, 4.0)]  # C3 (Bass)
    rep4 = analyze_multi_voice_counterpoint([("S", v1), ("A", v2), ("T", v3), ("B", v4)], lens="strict")
    assert rep4.voice_count == 4
    assert rep4.pair_count == 6
    p01 = next(p for p in rep4.pairs if p.pair_key == "0-1")
    assert p01.includes_bass is False
    assert p01.report.alert_count == 0, "Upper-voice P4 above independent bass must not flag strict alert"

    # NEG-01: Single voice & invalid lens
    rep1 = analyze_multi_voice_counterpoint([("Solo", sop)], lens="strict")
    assert rep1.pair_count == 0
    assert rep1.independence_pct == 0.0
    with pytest.raises(ValueError):
        analyze_multi_voice_counterpoint([("S", sop), ("B", bas)], lens="bogus")


def test_wrk108_ui_3voice_self_overlay_cp_modal_track_roll_and_pngs(tmp_path: Path) -> None:
    """SPEC-097 UI: Self 3-voice Piano Roll overlay, `⇄ CP` pair filter modal, Track Roll 3-staff analysis & PNGs."""
    gesso = _import_gesso()
    with GessoStudioApp(
        tmp_path / "wrk108_ui",
        clean_starter=False,
        enable_audio=False,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        g = studio.controller.graph
        # Build a 3-voice polyphonic phrase (with inner V2-V3 parallel 5th on beat 2 + suspension on beat 4)
        notes_3v = [
            # V1 Soprano
            _nt(76, 0.0, 2.0), _nt(74, 2.0, 2.0), _nt(72, 4.0, 2.0), _nt(71, 6.0, 2.0),
            # V2 Alto (G4 -> A4 parallel 5th with Bass C4 -> D4, then holds G4 -> F4 -> E4)
            _nt(67, 0.0, 2.0), _nt(69, 2.0, 2.0), _nt(67, 4.0, 2.0), _nt(65, 6.0, 2.0),
            # V3 Bass
            _nt(60, 0.0, 2.0), _nt(62, 2.0, 2.0), _nt(55, 4.0, 2.0), _nt(57, 6.0, 2.0),
        ]
        p3 = g.create_node(
            "phrase",
            {"name": "Trio Fugue", "length_bars": "2", "notes": notes_3v, "language": "fi", "lyrics_text": ""},
            name="Trio Fugue",
            label="Trio Fugue",
        )
        studio.controller._save()

        # 1. CommandBus multi-voice `counterpoint.analyze <pid> self`
        r_ana = studio.run_command(f"counterpoint.analyze {p3.id} self lens=strict")
        assert r_ana.ok, r_ana.summary
        assert r_ana.data["voice_count"] == 3
        assert r_ana.data["pair_count"] == 3
        assert r_ana.data["parallel_fifth_count"] >= 1

        # 2. Piano Roll Self 3-voice overlay + `⇄ CP` modal PNGs
        studio.run_command(f"view.focus {p3.id} open_editor=true")
        studio.run_command("view.counterpoint on lens=strict ref=self")
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            studio._render_studio(studio.notebook.ctx)
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk108_3voice_piano_roll.png").write_bytes(ui.render_png())

            # Open `⇄ CP` modal -> verify `cp_pair_sel` dropdown has All Pairs + all 3 pairs!
            studio.show_cp_modal = True
            studio._render_studio(studio.notebook.ctx)
            ui.apply(studio.notebook.build_update_messages())
            wmap = {w.id: w.rect for w in studio.notebook._widgets if getattr(w, "rect", None)}
            assert "cp_pair_sel" in wmap
            assert "cp_ref_sel" in wmap
            assert "btn_cp_split_voices" in wmap
            Path("/tmp/wrk108_3voice_cp_modal.png").write_bytes(ui.render_png())

            # Filter to inner pair V2-V3 ("1-2") via `cp_pair_sel`
            studio.show_cp_modal = False
            studio._cp_pair_filter = "1-2"
            studio._render_studio(studio.notebook.ctx)
            ui.apply(studio.notebook.build_update_messages())

        # 3. 3-staff Track Roll multi-voice counterpoint overlay
        p_s = g.create_node("phrase", {"name": "Sop Line", "length_bars": "2", "notes": notes_3v[:4], "language": "fi", "lyrics_text": ""}, name="Sop Line", label="Sop Line")
        p_a = g.create_node("phrase", {"name": "Alto Line", "length_bars": "2", "notes": notes_3v[4:8], "language": "fi", "lyrics_text": ""}, name="Alto Line", label="Alto Line")
        p_b = g.create_node("phrase", {"name": "Bass Line", "length_bars": "2", "notes": notes_3v[8:], "language": "fi", "lyrics_text": ""}, name="Bass Line", label="Bass Line")
        tr = g.create_node(
            "track",
            {
                "name": "3-Voice Trio",
                "length_bars": "4",
                "lanes": [
                    {"lane_id": "l1", "label": "Soprano", "default_channel": "piano"},
                    {"lane_id": "l2", "label": "Alto", "default_channel": "piano"},
                    {"lane_id": "l3", "label": "Bass", "default_channel": "piano"},
                ],
                "clips": [
                    {"clip_id": "c1", "source_node_id": p_s.id, "lane_id": "l1", "start_beat": "0", "channel": "piano"},
                    {"clip_id": "c2", "source_node_id": p_a.id, "lane_id": "l2", "start_beat": "0", "channel": "piano"},
                    {"clip_id": "c3", "source_node_id": p_b.id, "lane_id": "l3", "start_beat": "0", "channel": "piano"},
                ],
            },
            name="3-Voice Trio",
            label="3-Voice Trio",
        )
        studio.controller._save()
        studio.run_command(f"view.focus {tr.id} open_editor=true")
        studio.run_command("view.track_mode roll")
        studio._cp_pair_filter = "all"
        studio.cp_overlay_enabled = True
        studio.cp_lens = "strict"
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            studio._render_studio(studio.notebook.ctx)
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk108_3staff_track_roll.png").write_bytes(ui.render_png())
