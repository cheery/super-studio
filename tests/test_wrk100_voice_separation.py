"""Offline tests for WRK-100 / SPEC-091: Stochastic Polyphonic Voice Separation."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from core.voice_separation import (
    CostVector,
    VoiceSeparationConfig,
    separate_voices,
    split_phrase_into_voices,
    voice_role_labels,
)
from ui.commands import CommandBus
from ui.server import StudioApp


def _gothic_three_voice_notes() -> list[dict]:
    """3-voice gothic counterpoint patterned on *Varjo ilman miekkaa* (bars 1..4)."""
    raw = [
        # Bar 1: D3(4) + D4(4) + moving soprano D5-C#5-D5-C#5
        (0.0, 4.0, 50), (0.0, 4.0, 62), (0.0, 1.0, 74),
        (1.0, 1.0, 73), (2.0, 1.5, 74), (3.5, 0.5, 73),
        # Bar 2: F3(4) + D4(4) + E5-D5-C#5
        (4.0, 4.0, 53), (4.0, 4.0, 62), (4.0, 2.0, 76),
        (6.0, 1.0, 74), (7.0, 1.0, 73),
        # Bar 3: E3(4) + E4(4) + A4-G#4-G4
        (8.0, 4.0, 52), (8.0, 4.0, 64), (8.0, 2.0, 69),
        (10.0, 1.0, 68), (11.0, 1.0, 67),
        # Bar 4: D3(4) + E4(4) + G4-G#4
        (12.0, 4.0, 50), (12.0, 4.0, 64), (12.0, 3.0, 67),
        (15.0, 1.0, 68),
    ]
    return [
        {"start_beat": Decimal(str(s)), "dur_beats": Decimal(str(d)), "pitch": p, "velocity": 96}
        for s, d, p in raw
    ]


def test_gothic_three_voice_exact_separation_even_with_max_voices_6() -> None:
    notes = _gothic_three_voice_notes()
    on = [float(n["start_beat"]) for n in notes]
    off = [float(n["start_beat"] + n["dur_beats"]) for n in notes]
    pit = [int(n["pitch"]) for n in notes]

    groups = separate_voices(on, off, pit, config=VoiceSeparationConfig(max_voices=6, seed=0))
    assert len(groups) == 3, f"Expected exact 3 voices, got {len(groups)}"

    # Exact partition of all 20 notes
    flat = sorted(idx for g in groups for idx in g)
    assert flat == list(range(len(notes)))

    # Soprano = all 12 moving notes (dur < 4.0), Inner = 4 held mid notes, Bass = 4 held low notes
    sop_durs = sorted(off[i] - on[i] for i in groups[0])
    inner_pitches = [pit[i] for i in groups[1]]
    bass_pitches = [pit[i] for i in groups[2]]
    assert len(groups[0]) == 12
    assert max(sop_durs) <= 3.0
    assert inner_pitches == [62, 62, 64, 64]
    assert bass_pitches == [50, 53, 52, 50]
    assert voice_role_labels(3) == ["Soprano", "Inner", "Bass"]


def test_legacy_c_bug_regressions_max_voices_1_zero_dur_unsorted_and_determinism() -> None:
    # 1. max_voices=1 must never write OOB or crash
    g1 = separate_voices([0.0, 0.0, 1.0], [1.0, 1.0, 2.0], [60, 67, 64], config=VoiceSeparationConfig(max_voices=1))
    assert g1 == [[0, 1, 2]]

    # 2. Zero-duration notes must never produce NaN or ZeroDivisionError
    g_zero = separate_voices([0.0, 0.0, 1.0], [0.0, 1.0, 1.0], [60, 67, 64], config=VoiceSeparationConfig(max_voices=4))
    assert sorted(i for grp in g_zero for i in grp) == [0, 1, 2]

    # 3. Unsorted input order produces identical musical partition
    notes = _gothic_three_voice_notes()
    rev = list(reversed(notes))
    g_fwd = separate_voices(
        [float(n["start_beat"]) for n in notes],
        [float(n["start_beat"] + n["dur_beats"]) for n in notes],
        [int(n["pitch"]) for n in notes],
        config=VoiceSeparationConfig(max_voices=4, seed=7),
    )
    g_rev = separate_voices(
        [float(n["start_beat"]) for n in rev],
        [float(n["start_beat"] + n["dur_beats"]) for n in rev],
        [int(n["pitch"]) for n in rev],
        config=VoiceSeparationConfig(max_voices=4, seed=7),
    )
    fwd_sets = [{(float(notes[i]["start_beat"]), int(notes[i]["pitch"])) for i in grp} for grp in g_fwd]
    rev_sets = [{(float(rev[i]["start_beat"]), int(rev[i]["pitch"])) for i in grp} for grp in g_rev]
    assert fwd_sets == rev_sets

    # 4. Monitor callback receives finite CostVector values
    seen: list[CostVector] = []
    separate_voices(
        [0.0, 0.0, 1.0, 1.0],
        [1.0, 1.0, 2.0, 2.0],
        [48, 72, 50, 74],
        config=VoiceSeparationConfig(max_voices=3, seed=1),
        monitor=lambda s, e, vl, cv, st: seen.append(cv),
    )
    assert seen
    assert all(cv.total == cv.total and cv.total >= 0.0 for cv in seen)  # not NaN


def test_mid_piece_fourth_voice_entry_and_no_spurious_voice_leak() -> None:
    # Beats 0..4: 2 voices (C3 + C5), then beat 4..8: true 3rd voice enters (G4) while C3 & C5 continue!
    on = [0.0, 0.0, 2.0, 2.0, 4.0, 4.0, 4.0]
    off = [2.0, 2.0, 4.0, 4.0, 6.0, 6.0, 6.0]
    pit = [48, 72, 50, 74, 48, 67, 72]
    groups = separate_voices(on, off, pit, config=VoiceSeparationConfig(max_voices=6, seed=0))
    assert len(groups) == 3
    means = [sum(pit[i] for i in g) / len(g) for g in groups]
    assert means[0] > means[1] > means[2]
    assert [pit[i] for i in groups[0]] == [72, 74, 72]
    assert [pit[i] for i in groups[1]] == [67]
    assert [pit[i] for i in groups[2]] == [48, 50, 48]


def test_command_phrase_split_voices_atomic_undo_and_fail_closed(tmp_path: Path) -> None:
    app = StudioApp(tmp_path / "proj", clean_starter=True)
    bus = CommandBus(app)
    g = app.graph

    # Fail-closed on empty phrase
    p_empty = g.create_node("phrase", {"name": "Empty", "time_sig": "4/4", "length_bars": 2, "notes": []}, name="Empty")
    res_bad = bus.execute(f"phrase.split_voices {p_empty.id}")
    assert not res_bad.ok

    # Polyphonic 3-voice phrase with key_changes
    p_poly = g.create_node(
        "phrase",
        {
            "name": "Varjo",
            "time_sig": "4/4",
            "length_bars": 4,
            "key_changes": [{"bar": 1, "key": "D minor"}],
            "notes": _gothic_three_voice_notes(),
        },
        name="Varjo",
    )
    count_before = len(g.nodes(kind="phrase"))

    res = bus.execute(f"phrase.split_voices {p_poly.id} max_voices=6")
    assert res.ok, res.summary
    assert res.data["voice_count"] == 3
    v_ids = res.data["voice_phrase_ids"]
    assert len(v_ids) == 3
    assert len(g.nodes(kind="phrase")) == count_before + 3
    assert p_poly.id in g  # original preserved by default

    # Labels & metadata preserved
    labels = [g.get(vid).name for vid in v_ids]
    assert labels == ["Varjo (Soprano)", "Varjo (Inner)", "Varjo (Bass)"]
    assert g.get(v_ids[0]).payload.get("key_changes") == [{"bar": 1, "key": "D minor"}]
    assert sum(res.data["note_counts"]) == 20

    # 1-step atomic Undo removes ALL 3 created voice phrases at once
    res_undo = bus.execute("undo")
    assert res_undo.ok
    assert len(g.nodes(kind="phrase")) == count_before
    assert all(vid not in g for vid in v_ids)
    assert p_poly.id in g

    # Redo restores all 3
    res_redo = bus.execute("redo")
    assert res_redo.ok
    assert len(g.nodes(kind="phrase")) == count_before + 3


def test_phrase_split_voices_live_provenance_staleness_recompute_and_thaw(tmp_path: Path) -> None:
    app = StudioApp(tmp_path / "prov_proj", clean_starter=True)
    bus = CommandBus(app)
    g = app.graph

    p_poly = g.create_node(
        "phrase",
        {
            "name": "Varjo",
            "time_sig": "4/4",
            "length_bars": 4,
            "notes": _gothic_three_voice_notes(),
        },
        name="Varjo",
    )

    res = bus.execute(f"phrase.split_voices {p_poly.id} max_voices=6")
    assert res.ok, res.summary
    assert res.data["derived"] is True
    sop_id, inner_id, bass_id = res.data["voice_phrase_ids"]

    # All 3 outputs are derived from p_poly with live provenance links!
    for vid in (sop_id, inner_id, bass_id):
        vn = g.get(vid)
        assert vn.is_derived
        assert vn.origin is not None
        assert vn.origin.command == "phrase.split_voice"
        assert vn.origin.inputs == {"phrase": (p_poly.id,)}
        assert not g.is_stale(vid)

    # Edit source phrase: raise bar 1 soprano D5(74) -> F5(77) and lower bass D3(50) -> C3(48)
    edited_notes = [dict(n) for n in g.get(p_poly.id).payload["notes"]]
    for n in edited_notes:
        if float(n["start_beat"]) == 0.0 and int(n["pitch"]) == 74:
            n["pitch"] = 77
        elif float(n["start_beat"]) == 0.0 and int(n["pitch"]) == 50:
            n["pitch"] = 48
    pl_edit = g.get(p_poly.id).payload_copy()
    pl_edit["notes"] = edited_notes
    g.update_node(p_poly.id, payload=pl_edit)

    # All 3 derived voice phrases automatically become STALE!
    assert g.is_stale(sop_id)
    assert g.is_stale(inner_id)
    assert g.is_stale(bass_id)

    # Recomputing refreshes Soprano (F5) and Bass (C3) cleanly and clears staleness!
    for vid in (sop_id, inner_id, bass_id):
        r_rec = bus.execute(f"node.recompute {vid}")
        assert r_rec.ok, r_rec.summary
        assert not g.is_stale(vid)

    sop_first_pitch = int(g.get(sop_id).payload["notes"][0]["pitch"])
    bass_first_pitch = int(g.get(bass_id).payload["notes"][0]["pitch"])
    assert sop_first_pitch == 77
    assert bass_first_pitch == 48

    # Edge case: edit source down to 1 solo voice -> recomputing bass_id yields valid empty phrase (no crash!)
    pl_solo = g.get(p_poly.id).payload_copy()
    pl_solo["notes"] = [{"start_beat": Decimal("0"), "dur_beats": Decimal("1"), "pitch": 72, "velocity": 96}]
    g.update_node(p_poly.id, payload=pl_solo)
    assert g.is_stale(bass_id)
    r_empty = bus.execute(f"node.recompute {bass_id}")
    assert r_empty.ok, r_empty.summary
    assert g.get(bass_id).payload["notes"] == []

    # Thaw detaches a derived voice cleanly into a new editable copy
    r_thaw = bus.execute(f"node.thaw {sop_id}")
    assert r_thaw.ok, r_thaw.summary
    thawed_id = r_thaw.data["node"]["id"]
    assert g.get(thawed_id).is_editable


def test_gesso_phrase_split_voices_button_and_context_menu(tmp_path: Path) -> None:
    from ui.gesso_app import GessoStudioApp

    with GessoStudioApp(tmp_path / "gesso_proj", enable_audio=False) as ga:
        gesso = ga.gesso
        g = ga.controller.graph
        p_poly = g.create_node(
            "phrase",
            {
                "name": "Varjo",
                "time_sig": "4/4",
                "length_bars": 4,
                "notes": _gothic_three_voice_notes(),
            },
            name="Varjo",
        )
        ga.run_command(f"view.focus {p_poly.id} open_editor=true", toast=False)
        ga.phrase_view_mode = "piano"

        # Context menu includes `≡ Split Voices`
        ctx_items = ga._build_context_menu_items(p_poly)
        assert any(lbl == "≡ Split Voices" and "phrase.split_voices" in cmd for lbl, cmd, _ in ctx_items)

        with gesso.HeadlessSession(ga.notebook, 1280, 720, software=True) as ui:
            msgs = ga.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_pr_split_voices" in wmap
            vb = wmap["btn_pr_split_voices"]["rect"]

            # Save PNG before click to verify `≡ Voi` button rendering & layout
            png_path = Path("/tmp/wrk100_voice_separation_ui.png")
            png_path.write_bytes(ui.render_png())
            assert png_path.exists() and png_path.stat().st_size > 5000

            # Click `≡ Voi` button and verify 3 separated voices appear in the DAG!
            n_before = len(g.nodes(kind="phrase"))
            ui.click(vb[0] + vb[2] * 0.5, vb[1] + vb[3] * 0.5)
            ui.apply(ga.notebook.build_update_messages())
            assert len(g.nodes(kind="phrase")) == n_before + 3
            names = {n.name for n in g.nodes(kind="phrase")}
            assert {"Varjo (Soprano)", "Varjo (Inner)", "Varjo (Bass)"}.issubset(names)
            Path("/tmp/wrk100_voice_separation_after.png").write_bytes(ui.render_png())


def test_bug119_rest_gaps_do_not_splinter_voices_and_cp_modal_max_voices(tmp_path: Path) -> None:
    """BUG-119: 1-2 beat rests in 2-voice counterpoint must NOT splinter into 3-6 fragmented voices."""
    # Exact reproduction of Henri's `Kontrapunkti 2` (2 voices with 1-beat bass rest at beat 3..4)
    k2 = [
        (0.0, 1.0, 62), (0.0, 3.0, 74),
        (1.0, 1.0, 63), (2.0, 1.0, 60),
        (3.0, 1.0, 75),
        (4.0, 2.0, 62), (4.0, 2.0, 72),
        (6.0, 2.0, 64), (6.0, 2.0, 76),
    ]
    g2 = separate_voices(
        [s for s, _, _ in k2],
        [s + d for s, d, _ in k2],
        [p for _, _, p in k2],
        config=VoiceSeparationConfig(max_voices=6, seed=0),
    )
    assert len(g2) == 2, f"Expected exact 2 voices for Kontrapunkti 2, got {len(g2)}"
    assert [k2[i][2] for i in g2[0]] == [74, 75, 72, 76]
    assert [k2[i][2] for i in g2[1]] == [62, 63, 60, 62, 64]

    # Exact reproduction of Henri's `Kontrapunkti 1` (24-note 2-voice motif with staggered rests)
    k1 = [
        (0.0, 1.0, 70), (1.0, 1.0, 58), (1.0, 1.0, 77), (2.0, 1.0, 63), (3.0, 1.0, 62),
        (4.0, 1.0, 70), (5.0, 1.0, 57), (5.0, 1.0, 77), (6.0, 1.0, 63), (6.0, 3.0, 69),
        (7.0, 1.0, 62), (8.0, 1.0, 55), (9.0, 1.0, 62), (9.0, 1.0, 74), (10.0, 1.0, 60),
        (10.0, 1.0, 69), (11.0, 1.0, 70), (12.0, 1.0, 56), (12.0, 1.0, 74), (13.0, 1.0, 62),
        (14.0, 1.0, 60), (14.0, 1.0, 69), (15.0, 1.0, 56), (15.0, 1.0, 62),
    ]
    g1 = separate_voices(
        [s for s, _, _ in k1],
        [s + d for s, d, _ in k1],
        [p for _, _, p in k1],
        config=VoiceSeparationConfig(max_voices=6, seed=0),
    )
    assert len(g1) == 2, f"Expected exact 2 voices for Kontrapunkti 1, got {len(g1)}"
    # Bar 2 downbeat Bb4 (index 5) must stay in Upper voice (matching Bar 1 Bb4 -> F5 motif)
    assert 0 in g1[0] and 5 in g1[0]

    # Also verify the `max_voices` selector & `≡ Split (≤N)` button inside the `⇄ CP` modal
    from ui.gesso_app import GessoStudioApp

    with GessoStudioApp(tmp_path / "cp_split_mv", enable_audio=False, clean_starter=True) as ga:
        g = ga.controller.graph
        p3 = g.create_node(
            "phrase",
            {"name": "Trio", "length_bars": 4, "notes": _gothic_three_voice_notes()},
            name="Trio",
        )
        ga.run_command(f"view.focus {p3.id} open_editor=true", toast=False)
        with ga.gesso.HeadlessSession(ga.notebook, 1280, 720, software=True) as ui:
            ga.show_cp_modal = True
            ga._cp_split_max_voices = 2
            msgs = ga.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "cp_split_max_tabs" in wmap and "btn_cp_split_voices" in wmap
            Path("/tmp/bug119_cp_modal_max_voices.png").write_bytes(ui.render_png())
            r = wmap["btn_cp_split_voices"]["rect"]
            ui.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            ui.apply(ga.notebook.build_update_messages())
            assert ga.show_cp_modal is False
            derived_v = [n for n in g.nodes(kind="phrase") if n.is_derived and n.origin and n.origin.command == "phrase.split_voice"]
            assert len(derived_v) == 2

