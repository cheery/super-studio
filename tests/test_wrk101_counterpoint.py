"""Offline unit, CommandBus, live-provenance, and Gesso headless UI tests for WRK-101 / SPEC-092."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from core.counterpoint import (
    analyze_two_voice_counterpoint,
    classify_vertical_interval,
    generate_counterpoint_phrase,
)
from ui.commands import CommandBus
from ui.server import StudioApp


def _sample_cantus_notes() -> list[dict]:
    """8-note D-minor cantus firmus across 4 bars (4/4)."""
    raw = [
        (0.0, 2.0, 62),
        (2.0, 2.0, 60),
        (4.0, 2.0, 58),
        (6.0, 2.0, 57),
        (8.0, 2.0, 60),
        (10.0, 2.0, 58),
        (12.0, 2.0, 57),
        (14.0, 2.0, 62),
    ]
    return [
        {"start_beat": Decimal(str(s)), "dur_beats": Decimal(str(d)), "pitch": p, "velocity": 92}
        for s, d, p in raw
    ]


def test_pos1_contrary_thirds_sixths_strict() -> None:
    va = [
        {"pitch": 76, "start_beat": 0, "dur_beats": 4},
        {"pitch": 74, "start_beat": 4, "dur_beats": 4},
        {"pitch": 72, "start_beat": 8, "dur_beats": 4},
    ]
    vb = [
        {"pitch": 60, "start_beat": 0, "dur_beats": 4},
        {"pitch": 62, "start_beat": 4, "dur_beats": 4},
        {"pitch": 64, "start_beat": 8, "dur_beats": 4},
    ]
    rep = analyze_two_voice_counterpoint(va, vb, lens="strict")
    assert len(rep.slices) == 3
    assert [s.interval_label for s in rep.slices] == ["M10", "8", "m6"]
    assert rep.contrary_count == 2
    assert rep.parallel_fifth_count == 0
    assert rep.parallel_octave_count == 0
    assert rep.crossing_count == 0
    assert rep.independence_pct == pytest.approx(100.0)
    assert rep.alert_count == 0


def test_pos2_parallel_fifths_and_octaves_strict_vs_dark() -> None:
    va = [
        {"pitch": 67, "start_beat": 0, "dur_beats": 4},
        {"pitch": 69, "start_beat": 4, "dur_beats": 4},
        {"pitch": 71, "start_beat": 8, "dur_beats": 4},
    ]
    vb = [
        {"pitch": 60, "start_beat": 0, "dur_beats": 4},
        {"pitch": 62, "start_beat": 4, "dur_beats": 4},
        {"pitch": 64, "start_beat": 8, "dur_beats": 4},
    ]
    r_strict = analyze_two_voice_counterpoint(va, vb, lens="strict")
    assert r_strict.parallel_fifth_count == 2
    assert r_strict.alert_count == 2
    assert r_strict.slices[1].is_parallel_fifth is True
    assert r_strict.slices[1].severity == "alert"

    r_dark = analyze_two_voice_counterpoint(va, vb, lens="dark")
    assert r_dark.parallel_fifth_count == 2
    assert r_dark.alert_count == 0
    assert r_dark.warn_count == 2
    assert r_dark.slices[1].severity == "warn"


def test_pos3_dark_lens_celebrates_biting_semitone_tritone_and_m7() -> None:
    va = [
        {"pitch": 76, "start_beat": 0, "dur_beats": 4},  # M7 over F4 (65)
        {"pitch": 75, "start_beat": 4, "dur_beats": 4},  # TT over A4 (69)
        {"pitch": 73, "start_beat": 8, "dur_beats": 4},  # m2 over C5 (72)
    ]
    vb = [
        {"pitch": 65, "start_beat": 0, "dur_beats": 4},
        {"pitch": 69, "start_beat": 4, "dur_beats": 4},
        {"pitch": 72, "start_beat": 8, "dur_beats": 4},
    ]
    r_strict = analyze_two_voice_counterpoint(va, vb, lens="strict")
    assert r_strict.alert_count == 3
    assert all(s.severity == "alert" for s in r_strict.slices)

    r_dark = analyze_two_voice_counterpoint(va, vb, lens="dark")
    assert r_dark.bite_count == 3
    assert r_dark.alert_count == 0
    assert all(s.severity == "color" for s in r_dark.slices)


def test_pos4_suspension_detection_and_generation() -> None:
    # Manual 4-3 suspension: upper holds G4 (67) across C4 (60) -> D4 (62), resolves to F#4 (66)
    va = [
        {"pitch": 67, "start_beat": 0, "dur_beats": 6},
        {"pitch": 66, "start_beat": 6, "dur_beats": 2},
    ]
    vb = [
        {"pitch": 60, "start_beat": 0, "dur_beats": 4},
        {"pitch": 62, "start_beat": 4, "dur_beats": 4},
    ]
    rep = analyze_two_voice_counterpoint(va, vb, lens="strict")
    assert rep.suspension_count == 1
    assert rep.slices[1].is_suspension is True
    assert rep.slices[1].suspension_tag == "4-3"
    assert rep.slices[1].severity == "good"

    # Generator emits real prepared-held-resolved suspensions
    src = {"name": "Cantus", "length_bars": 4, "notes": _sample_cantus_notes()}
    gen = generate_counterpoint_phrase(src, style="suspension", register="above", lens="strict", key="D minor")
    rep_g = analyze_two_voice_counterpoint(gen["notes"], src["notes"], lens="strict")
    assert rep_g.suspension_count >= 1
    assert rep_g.parallel_fifth_count == 0
    assert rep_g.parallel_octave_count == 0


def test_all_four_generator_styles_and_modulation_preservation() -> None:
    src = {
        "name": "Varjo Mel",
        "length_bars": 4,
        "time_sig": "3/4",
        "key_changes": [{"bar": 3, "key": "G minor"}],
        "notes": [
            {"pitch": 62, "start_beat": 0, "dur_beats": 1.5, "velocity": 92},
            {"pitch": 65, "start_beat": 1.5, "dur_beats": 1.5, "velocity": 90},
            {"pitch": 64, "start_beat": 3, "dur_beats": 3.0, "velocity": 88},
            {"pitch": 67, "start_beat": 6, "dur_beats": 1.5, "velocity": 92},
            {"pitch": 65, "start_beat": 7.5, "dur_beats": 1.5, "velocity": 90},
            {"pitch": 62, "start_beat": 9, "dur_beats": 3.0, "velocity": 86},
        ],
    }
    for style in ("contrary", "lament", "halo", "suspension"):
        for lens in ("strict", "dark"):
            reg = "above" if style == "suspension" else "auto"
            out = generate_counterpoint_phrase(src, style=style, register=reg, lens=lens, key="D minor")
            assert out["notes"]
            assert out["time_sig"] == "3/4"
            assert out["key_changes"] == [{"bar": 3, "key": "G minor"}]
            rep = analyze_two_voice_counterpoint(out["notes"], src["notes"], lens=lens, beats_per_bar=3.0)
            assert rep.parallel_fifth_count == 0
            assert rep.parallel_octave_count == 0
            if style == "lament":
                pitches = [int(n["pitch"]) for n in out["notes"]]
                # Modulates D minor (B1-B2) -> G minor (B3-B4): descends cleanly inside both regions!
                assert pitches[0] > pitches[1]
                assert pitches[2] > pitches[3]
                out_flat = generate_counterpoint_phrase(
                    {"name": "Flat", "length_bars": 4, "notes": _sample_cantus_notes()},
                    style="lament",
                    register="below",
                    lens=lens,
                    key="D minor",
                )
                flat_p = [int(n["pitch"]) for n in out_flat["notes"]]
                assert flat_p[0] > flat_p[-1]


def test_neg_empty_and_disjoint_and_interval_classifier() -> None:
    # Disjoint voices return empty report cleanly with 0.0% and zero crashes
    va = [{"pitch": 64, "start_beat": 0, "dur_beats": 2}]
    vb = [{"pitch": 52, "start_beat": 8, "dur_beats": 2}]
    rep = analyze_two_voice_counterpoint(va, vb, lens="strict")
    assert rep.slices == ()
    assert rep.independence_pct == 0.0

    # Interval classifier sanity
    assert classify_vertical_interval(0) == (0, "U", "1", "perfect")
    assert classify_vertical_interval(6) == (6, "TT", "TT", "dissonant")
    assert classify_vertical_interval(12) == (0, "8", "8", "perfect")
    assert classify_vertical_interval(15) == (3, "m10", "10", "imperfect")

    # Empty source fails closed
    with pytest.raises(ValueError):
        generate_counterpoint_phrase({"name": "Empty", "notes": []})
    with pytest.raises(ValueError):
        analyze_two_voice_counterpoint(va, vb, lens="bogus")


def test_commandbus_live_provenance_staleness_recompute_undo_and_fail_closed(tmp_path: Path) -> None:
    app = StudioApp(tmp_path / "cp_proj", clean_starter=True)
    bus = CommandBus(app)
    g = app.graph

    # Create source phrase & empty phrase
    p_src = g.create_node("phrase", {"name": "Cantus", "length_bars": 4, "notes": _sample_cantus_notes()}, name="Cantus")
    p_empty = g.create_node("phrase", {"name": "Empty", "length_bars": 4, "notes": []}, name="Empty")
    app._save()

    # NEG-1: fail closed on empty phrase or invalid style without mutating undo stack
    undo_len0 = len(g._undo_stack)
    r_empty = bus.execute(f"phrase.counterpoint {p_empty.id} style=contrary")
    assert not r_empty.ok
    r_bad = bus.execute(f"phrase.counterpoint {p_src.id} style=bogus")
    assert not r_bad.ok
    assert len(g._undo_stack) == undo_len0

    # POS-5: derived counterpoint line + 1-step Undo + Redo + staleness + recompute
    r_gen = bus.execute(f"phrase.counterpoint {p_src.id} style=lament register=below lens=dark")
    assert r_gen.ok, r_gen.summary
    cp_id = str(r_gen.data["phrase_id"])
    cp_node = g.get(cp_id)
    assert cp_node.is_derived
    assert cp_node.origin is not None
    assert cp_node.origin.command == "phrase.counterpoint"
    assert cp_node.origin.inputs["phrase"] == (p_src.id,)
    assert len(cp_node.payload["notes"]) >= 4

    # Read-only analyze command
    undo_len1 = len(g._undo_stack)
    r_ana = bus.execute(f"counterpoint.analyze {p_src.id} {cp_id} lens=dark")
    assert r_ana.ok
    assert len(g._undo_stack) == undo_len1
    assert bus.transcript[-1].mutating is False
    assert r_ana.data["slice_count"] >= 4
    assert r_ana.data["parallel_fifth_count"] == 0

    # Editing #project.key cascades live DAG recomputation to derived Lament Bass immediately!
    old_hash = cp_node.content_hash
    r_key = bus.execute('node.set #project.key "D minor"')
    assert r_key.ok
    if g.is_stale(cp_id):
        r_rec = bus.execute(f"node.recompute {cp_id}")
        assert r_rec.ok, r_rec.summary
    assert not g.is_stale(cp_id)
    assert g.get(cp_id).content_hash != old_hash

    # Derived Contrary Shadow marks stale on upstream edit & recomputes cleanly via `node.recompute`
    n_before = len(list(g.nodes(kind="phrase")))
    r_gen2 = bus.execute(f"phrase.counterpoint {p_src.id} style=contrary lens=strict")
    assert r_gen2.ok
    cp2_id = str(r_gen2.data["phrase_id"])
    assert len(list(g.nodes(kind="phrase"))) == n_before + 1
    old_hash2 = g.get(cp2_id).content_hash
    shifted_payload = dict(g.get(p_src.id).payload)
    shifted_payload["notes"] = [{**nt, "pitch": int(nt["pitch"]) + 5} for nt in shifted_payload["notes"]]
    g.update_node(p_src.id, payload=shifted_payload)
    assert g.is_stale(cp2_id)
    assert bus.execute(f"node.recompute {cp2_id}").ok
    assert not g.is_stale(cp2_id)
    assert g.get(cp2_id).content_hash != old_hash2

    # 1-step Undo removes a fresh derived generation cleanly
    r_gen3 = bus.execute(f"phrase.counterpoint {p_src.id} style=halo lens=strict")
    assert r_gen3.ok
    cp3_id = str(r_gen3.data["phrase_id"])
    r_undo = bus.execute("history.undo")
    assert r_undo.ok
    assert cp3_id not in g


def test_gesso_headless_counterpoint_modal_piano_roll_and_track_roll_overlays(tmp_path: Path) -> None:
    from ui.gesso_app import GessoStudioApp

    with GessoStudioApp(tmp_path / "cp_gesso", enable_audio=False, clean_starter=True) as studio:
        gesso = studio.gesso
        g = studio.controller.graph
        p_src = g.create_node(
            "phrase",
            {"name": "Varjo Soprano", "length_bars": 4, "notes": _sample_cantus_notes()},
            name="Varjo Soprano",
        )
        studio.controller._save()
        studio.run_command(f"view.focus {p_src.id} open_editor=true", toast=False)
        studio.phrase_view_mode = "piano"

        # Context menu includes `⇄ Counterpoint (Contrary)`
        ctx_items = studio._build_context_menu_items(p_src)
        assert any("Counterpoint" in lbl and "phrase.counterpoint" in cmd for lbl, cmd, _ in ctx_items)

        def _click_widget(ui: object, wid: str) -> None:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert wid in wmap, f"Widget `{wid}` not found in {sorted(wmap)}"
            r = wmap[wid]["rect"]
            ui.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Open Counterpoint Assistant modal via Bottom Take Bar `⇄ CP` button
            _click_widget(ui, "btn_pr_cp_toggle")
            assert studio.show_cp_modal is True

            # Switch to Dark lens and Lament Bass style, capture modal PNG, then click `✦ Generate`
            studio.cp_lens = "dark"
            studio._cp_gen_style = "lament"
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk101_cp_modal.png").write_bytes(ui.render_png())

            _click_widget(ui, "btn_cp_generate")
            assert studio.show_cp_modal is False
            assert studio.cp_overlay_enabled is True
            assert studio.cp_lens == "dark"
            assert studio.cp_ref_phrase_id != "auto"
            assert studio.cp_ref_phrase_id in g

            # Frame Piano Roll around both voices & capture live Piano Roll overlay PNG
            studio.pr_top_pitch = 68
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk101_cp_piano_roll_overlay.png").write_bytes(ui.render_png())

            # Switch to Track Roll and test `⇄ CP` cycle toggle + capture Track Roll overlay PNG
            tr = studio._active_track()
            assert tr is not None
            studio.run_command(f"track.add_lane {tr.id} label=Soprano channel=soprano")
            studio.run_command(f"track.add_lane {tr.id} label=Bass channel=bass")
            tr_now = studio._active_track()
            play_lanes = [ln["lane_id"] for ln in tr_now.payload["lanes"] if ln["lane_id"] != "lane_auto"]
            studio.run_command(f"track.add_clip {tr.id} {p_src.id} lane={play_lanes[0]} beat=0")
            studio.run_command(f"track.add_clip {tr.id} {studio.cp_ref_phrase_id} lane={play_lanes[1]} beat=0")
            studio.run_command(f"view.focus {tr.id} open_editor=true", toast=False)
            studio.run_command("view.track_mode roll", toast=False)
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk101_cp_track_roll_overlay.png").write_bytes(ui.render_png())

            # Currently Dark -> clicking cycles to Off -> Baroque -> Dark
            _click_widget(ui, "btn_tr_roll_cp")
            assert studio.cp_overlay_enabled is False
            _click_widget(ui, "btn_tr_roll_cp")
            assert studio.cp_overlay_enabled is True
            assert studio.cp_lens == "strict"
            _click_widget(ui, "btn_tr_roll_cp")
            assert studio.cp_overlay_enabled is True
            assert studio.cp_lens == "dark"


def test_bug120_polyphonic_self_counterpoint_live_move_and_per_phrase_persistence(tmp_path: Path) -> None:
    """BUG-120: Polyphonic phrase with split_voice children must use Self (Upper vs Bass) with zero stale shadow,
    update live when a note is moved, and persist CP settings per-phrase across switches & reloads."""
    from ui.gesso_app import GessoStudioApp

    proj_dir = tmp_path / "bug120_proj"
    poly_notes = [
        {"pitch": 70, "start_beat": 0.0, "dur_beats": 1.0, "velocity": 96},
        {"pitch": 58, "start_beat": 1.0, "dur_beats": 1.0, "velocity": 96},
        {"pitch": 77, "start_beat": 1.0, "dur_beats": 1.0, "velocity": 96},
        {"pitch": 63, "start_beat": 2.0, "dur_beats": 1.0, "velocity": 96},
        {"pitch": 62, "start_beat": 3.0, "dur_beats": 1.0, "velocity": 96},
        {"pitch": 57, "start_beat": 4.0, "dur_beats": 2.0, "velocity": 96},
        {"pitch": 69, "start_beat": 4.0, "dur_beats": 2.0, "velocity": 96},
    ]

    with GessoStudioApp(proj_dir, enable_audio=False, clean_starter=True) as ga:
        g = ga.controller.graph
        p_poly = g.create_node("phrase", {"name": "Kontrapunkti 1", "length_bars": 4, "notes": poly_notes}, name="Kontrapunkti 1")
        p_other = g.create_node("phrase", {"name": "Other Solo", "length_bars": 4, "notes": _sample_cantus_notes()}, name="Other Solo")
        ga.controller._save()

        # Split p_poly into derived Upper/Bass children (exact user scenario!)
        r_sp = ga.run_command(f"phrase.split_voices {p_poly.id}", toast=False)
        assert r_sp.ok

        # Focus p_poly and enable Dark Counterpoint overlay (Ref Voice = Auto)
        ga.run_command(f"view.focus {p_poly.id} open_editor=true", toast=False)
        ga.run_command("view.counterpoint on lens=dark", toast=False)

        # Must resolve to Self (Upper vs Bass) with draw_ghosts=False (NEVER matching its own Upper child!)
        na, nb, r_lbl, sa, sb, draw_ghosts = ga._resolve_pr_cp_voices(g.get(p_poly.id))
        assert r_lbl == "Self (Upper vs Bass)"
        assert draw_ghosts is False
        rep_before = ga._cached_cp_report(na, nb, sig_a=sa, sig_b=sb, lens="dark", bpb=4.0)
        assert any(sl.pitch_a == 77 and sl.pitch_b == 58 for sl in rep_before.slices)

        # Move top note F5 (77) -> E5 (76): counterpoint view must update IMMEDIATELY with zero stale shadow!
        ga.run_command(f"note.move {p_poly.id} idx=2 beat=1.0 pitch=76", toast=False)
        na2, nb2, r_lbl2, sa2, sb2, draw_ghosts2 = ga._resolve_pr_cp_voices(g.get(p_poly.id))
        assert r_lbl2 == "Self (Upper vs Bass)"
        assert draw_ghosts2 is False
        assert sa2 != sa
        rep_after = ga._cached_cp_report(na2, nb2, sig_a=sa2, sig_b=sb2, lens="dark", bpb=4.0)
        assert any(sl.pitch_a == 76 and sl.pitch_b == 58 for sl in rep_after.slices)
        assert not any(sl.pitch_a == 77 for sl in rep_after.slices)

        # Render PNG after move to verify crisp Self overlay with zero shadow
        with ga.gesso.HeadlessSession(ga.notebook, 1280, 720, software=True) as ui:
            ga.pr_top_pitch = 80
            ui.apply(ga.notebook.build_update_messages())
            Path("/tmp/bug120_self_poly_moved.png").write_bytes(ui.render_png())

        # Per-phrase persistence: switching to p_other recalls Off, switching back recalls Dark!
        assert g.get(p_poly.id).metadata.get("cp_enabled") is True
        assert g.get(p_poly.id).metadata.get("cp_lens") == "dark"
        assert "cp_enabled" not in (g.get(p_other.id).metadata or {})

        ga.run_command(f"view.focus {p_other.id} open_editor=true", toast=False)
        ga._sync_cp_from_phrase(g.get(p_other.id))
        assert ga.cp_overlay_enabled is False

        ga.run_command(f"view.focus {p_poly.id} open_editor=true", toast=False)
        ga._sync_cp_from_phrase(g.get(p_poly.id))
        assert ga.cp_overlay_enabled is True
        assert ga.cp_lens == "dark"

    # Full reload from disk (`studio.json`) preserves per-phrase Counterpoint settings!
    with GessoStudioApp(proj_dir, enable_audio=False) as ga2:
        p_reloaded = ga2.controller.graph.get(p_poly.id)
        ga2.run_command(f"view.focus {p_poly.id} open_editor=true", toast=False)
        ga2._sync_cp_from_phrase(p_reloaded)
        assert ga2.cp_overlay_enabled is True
        assert ga2.cp_lens == "dark"

