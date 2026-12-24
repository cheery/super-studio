"""Tests for `WRK-038` / `SPEC-032`: Notation Editor (Sheet Music View) & Multi-Stave Partituuri (`score`) Node."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import sys

import numpy as np
import pytest

from core import (
    ImmutableNodeError,
    PayloadValidationError,
    ProvenanceGraph,
    engrave_phrase_to_measures,
    key_signature_info,
    midi_to_diatonic,
    resolve_clef,
    staff_step_to_midi,
)
from engine.finnish import syllabify_text
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from ui.commands import CommandBus
from ui.server import StudioApp


# ---------------------------------------------------------------------------
# 1. Pure Music-Notation Engraving Engine (`core/notation.py`)
# ---------------------------------------------------------------------------


def test_key_signatures_bar_accidentals_and_inverse_click_mapping() -> None:
    """SPEC-032 POS Example 1: D major key signature, bar-scoped natural, and inverse staff-step click."""
    d_maj = key_signature_info("D major")
    assert d_maj.fifths == 2
    assert d_maj.accidental_type == "sharp"
    assert d_maj.signature_steps("treble") == (8, 5)  # F5, C5
    assert d_maj.signature_steps("bass") == (6, 3)    # F3, C3

    bar_state: dict[tuple[int, int], int] = {}
    # F#4 (66) is in key of D major -> no accidental sign!
    dia_fs, acc_fs = midi_to_diatonic(66, d_maj, bar_state)
    assert acc_fs == ""
    # F4 natural (65) alters F inside the measure -> emits natural "n"
    dia_fn, acc_fn = midi_to_diatonic(65, d_maj, bar_state)
    assert dia_fn == dia_fs
    assert acc_fn == "n"
    # Second F4 natural in same bar -> no redundant natural sign!
    _, acc_fn2 = midi_to_diatonic(65, d_maj, bar_state)
    assert acc_fn2 == ""
    # Restoring F#4 in same bar -> emits explicit "#"
    _, acc_fs2 = midi_to_diatonic(66, d_maj, bar_state)
    assert acc_fs2 == "#"

    # Flat key: Eb major (-3 flats: Bb, Eb, Ab)
    eb_maj = key_signature_info("Eb major")
    assert eb_maj.fifths == -3
    assert eb_maj.accidental_type == "flat"
    assert eb_maj.signature_steps("treble") == (4, 7, 3)

    # Inverse click: step 1 on treble staff is F4 -> in D major clicks produce F#4 (66), in C major F4 (65)
    assert staff_step_to_midi(1, "treble", d_maj) == 66
    assert staff_step_to_midi(1, "treble", key_signature_info("C major")) == 65
    # Bass staff step 6 is F3 -> in D major F#3 (54), in C major F3 (53)
    assert staff_step_to_midi(6, "bass", d_maj) == 54
    assert staff_step_to_midi(6, "bass", key_signature_info("C major")) == 53


def test_engrave_barline_ties_rests_beaming_grand_percussion_shells_and_lyrics() -> None:
    """SPEC-032: barline ties, automatic rests, beat-grouped beaming, Grand/Percussion clefs, shells & lyrics."""
    notes = [
        {"start_beat": Decimal("0"), "dur_beats": Decimal("1"), "pitch": 66, "velocity": 100, "shells": [{"type": "accent"}]},
        {"start_beat": Decimal("1"), "dur_beats": Decimal("1"), "pitch": 65, "velocity": 96, "shells": [{"type": "staccato"}]},
        {"start_beat": Decimal("3.5"), "dur_beats": Decimal("1.5"), "pitch": 69, "velocity": 100},  # crosses bar 1->2!
    ]
    syls = syllabify_text("Täh-ti hoi")
    eng = engrave_phrase_to_measures(notes, length_bars=2.0, time_sig="4/4", key="D major", clef="treble", syllables=syls)
    assert eng.total_bars == 2
    assert eng.clef == "treble"

    m1, m2 = eng.measures[0], eng.measures[1]
    # Bar 1: F#4 (no acc), F4 (natural), A4 (eighth tied across barline!)
    assert len(m1.chords) == 3
    assert m1.chords[0].notes[0].accidental == ""
    assert "accent" in m1.chords[0].notes[0].articulations
    assert m1.chords[0].syllable == "Täh"
    assert m1.chords[1].notes[0].accidental == "n"
    assert "staccato" in m1.chords[1].notes[0].articulations
    assert m1.chords[2].beat_in_bar == pytest.approx(3.5)
    assert m1.chords[2].figure == "eighth"
    assert m1.chords[2].notes[0].tie_to_next is True
    # Rest fills beat 2.0..3.5 (1.5 beats = dotted quarter rest!)
    assert any(r.beat_in_bar == pytest.approx(2.0) and r.figure == "quarter" and r.dotted for r in m1.rests)

    # Bar 2: tied A4 quarter continuation at beat 0.0, followed by rests
    assert len(m2.chords) == 1
    assert m2.chords[0].beat_in_bar == pytest.approx(0.0)
    assert m2.chords[0].figure == "quarter"
    assert m2.chords[0].notes[0].tie_from_prev is True
    assert len(m2.rests) >= 1

    # Beaming: 4 consecutive 8th notes in bar 1 produce 2 beat-grouped beams (beats 0..1 and 1..2)
    eighth_notes = [
        {"start_beat": Decimal(str(i * 0.5)), "dur_beats": Decimal("0.5"), "pitch": 60 + i, "velocity": 96}
        for i in range(4)
    ]
    eng_b = engrave_phrase_to_measures(eighth_notes, length_bars=1.0, time_sig="4/4", key="C major", clef="treble")
    assert len(eng_b.measures[0].beams) == 2
    assert eng_b.measures[0].beams[0].chord_indices == (0, 1)
    assert eng_b.measures[0].beams[1].chord_indices == (2, 3)

    # Grand staff splits pitch < 60 to bass (sub_staff=1) and >= 60 to treble (sub_staff=0)
    piano_notes = [
        {"start_beat": Decimal("0"), "dur_beats": Decimal("2"), "pitch": 48, "velocity": 90},
        {"start_beat": Decimal("0"), "dur_beats": Decimal("2"), "pitch": 67, "velocity": 96},
    ]
    assert resolve_clef("auto", piano_notes) == "grand"
    eng_g = engrave_phrase_to_measures(piano_notes, length_bars=1.0, clef="grand")
    subs = {ch.sub_staff for ch in eng_g.measures[0].chords}
    assert subs == {0, 1}

    # Percussion clef maps hi-hat (46) to x head + "open" articulation and kick (36) to oval
    drum_notes = [
        {"start_beat": Decimal("0"), "dur_beats": Decimal("0.5"), "pitch": 36, "velocity": 110},
        {"start_beat": Decimal("0"), "dur_beats": Decimal("0.5"), "pitch": 46, "velocity": 95},
    ]
    eng_p = engrave_phrase_to_measures(drum_notes, length_bars=1.0, clef="percussion")
    heads = {n.pitch: (n.head_style, n.articulations) for ch in eng_p.measures[0].chords for n in ch.notes}
    assert heads[36][0] == "filled"
    assert heads[46][0] == "x" and "open" in heads[46][1]


# ---------------------------------------------------------------------------
# 2. Canonical `score` Node, Structural Refs, Commands & Score -> Track
# ---------------------------------------------------------------------------


def _nid(res) -> str:
    return str(res.data.get("node_id") or res.data["node"]["id"])


def test_score_node_validation_structural_refs_shared_phrase_and_to_track(tmp_path: Path) -> None:
    """SPEC-032 POS & NEG: `score` validation, structural refs, shared-phrase multi-instrument routing & `score.to_track`."""
    g = ProvenanceGraph()
    p1 = g.create_node("phrase", {"name": "Melody", "length_bars": 2, "notes": [{"start_beat": 0, "dur_beats": 1, "pitch": 64, "velocity": 96}]}, name="Melody")
    p2 = g.create_node("phrase", {"name": "Melody Alt", "length_bars": 2, "notes": [{"start_beat": 0, "dur_beats": 1, "pitch": 67, "velocity": 96}]}, name="Melody Alt")
    v1 = g.create_node("voice", {"name": "Violin", "role": "instrument", "engine_id": "guide_synth"}, name="Violin")
    v2 = g.create_node("voice", {"name": "Flute", "role": "instrument", "engine_id": "guide_synth"}, name="Flute")

    # NEG: invalid clef & empty phrase_id rejected
    with pytest.raises(PayloadValidationError):
        g.create_node("score", {"name": "Bad", "staves": [{"phrase_id": p1.id, "clef": "soprano_invalid"}]})
    with pytest.raises(PayloadValidationError):
        g.create_node("score", {"name": "Bad2", "staves": [{"phrase_id": ""}]})

    # POS: Shared phrase routed to TWO instruments simultaneously!
    sc = g.create_node(
        "score",
        {
            "name": "Duo Score",
            "length_bars": 2,
            "staves": [
                {"staff_id": "staff_1", "label": "Violin", "phrase_id": p1.id, "voice_id": v1.id, "clef": "treble"},
                {"staff_id": "staff_2", "label": "Flute", "phrase_id": p1.id, "voice_id": v2.id, "clef": "treble"},
            ],
        },
        name="Duo Score",
    )
    ups = set(g.upstream(sc.id, recursive=False, include_structural=True))
    assert {p1.id, v1.id, v2.id}.issubset(ups)

    # Replacing p1 -> p2 rewrites structural refs cleanly on BOTH staves!
    g.replace_node(p1.id, p2.id)
    sc_after = g.get(sc.id)
    assert all(st["phrase_id"] == p2.id for st in sc_after.payload["staves"])

    # Undo restores p1 on both staves
    g.undo()
    assert all(st["phrase_id"] == p1.id for st in g.get(sc.id).payload["staves"])

    # Score -> Track via CommandBus on a real StudioApp project
    app = StudioApp(tmp_path / "score_proj")
    bus = CommandBus(app)
    phrases = app.graph.nodes(kind="phrase")
    voices = app.graph.nodes(kind="voice")
    assert len(phrases) >= 1 and len(voices) >= 1
    p_id = phrases[0].id
    v_a = voices[0].id
    res_vb = bus.execute('voice.create name="Flute" engine=guide_synth role=instrument')
    assert res_vb.ok
    v_b = _nid(res_vb)

    r_create = bus.execute(f'score.create name="Shared Duo" phrase={p_id} voice={v_a} clef=treble')
    assert r_create.ok
    sc_id = _nid(r_create)

    # Route the EXACT same phrase to a second voice!
    r_add = bus.execute(f'score.add_staff {sc_id} phrase={p_id} voice={v_b} clef=treble label="Flute"')
    assert r_add.ok
    st2_id = str(r_add.data["staff_id"])

    # Reorder & update meter/key/bars
    assert bus.execute(f"score.move_staff {sc_id} {st2_id} delta=-1").ok
    assert app.graph.get(sc_id).payload["staves"][0]["staff_id"] == st2_id
    assert bus.execute(f"score.set_meter {sc_id} 3/4").ok
    assert bus.execute(f'score.set_key {sc_id} "D major"').ok
    assert app.graph.get(sc_id).payload["time_sig"] == "3/4"
    assert app.graph.get(sc_id).payload["key"] == "D major"

    # 1-click Score -> Track derives a provenance-linked Track with two distinct realizations!
    r_tr = bus.execute(f"score.to_track {sc_id} seed=7 engine=guide_synth")
    assert r_tr.ok
    reals = r_tr.data["realization_ids"]
    assert len(reals) == 2
    assert reals[0] != reals[1]  # Same phrase, two distinct voices -> two distinct audio clips!
    tr_id = str(r_tr.data["track_id"])
    tr_node = app.graph.get(tr_id)
    assert tr_node.kind == "track"
    assert tr_node.is_derived is True
    assert tr_node.origin is not None and tr_node.origin.command == "score.to_track"
    assert tr_node.origin.inputs["score"] == (sc_id,)
    assert len(tr_node.payload["lanes"]) == 2
    assert len(tr_node.payload["clips"]) == 2
    assert tr_node.payload.get("time_sig") == "3/4"

    # Second Score -> Track with same seed reuses the EXACT same derived Track + BOTH cached takes!
    r_tr2 = bus.execute(f"score.to_track {sc_id} seed=7 engine=guide_synth")
    assert r_tr2.ok
    assert str(r_tr2.data["track_id"]) == tr_id
    assert r_tr2.data["rendered_count"] == 0
    assert r_tr2.data["reused_count"] == 2

    # Updating a staff's Mixer Channel marks the derived Track STALE; recompute refreshes it in place!
    assert bus.execute(f"score.update_staff {sc_id} {st2_id} channel=piano").ok
    assert app.graph.is_stale(tr_id) is True
    assert bus.execute(f"node.recompute {tr_id}").ok
    assert app.graph.is_stale(tr_id) is False
    assert app.graph.get(tr_id).payload["clips"][0]["channel"] == "piano"

    # Renaming the Score propagates updated auto-label to derived Track with zero false staleness!
    assert bus.execute(f'node.rename {sc_id} "Winter Duo"').ok
    assert app.graph.get(tr_id).name == "Winter Duo (Track)"
    assert app.graph.is_stale(tr_id) is False

    # Remove staff & undo round-trip
    assert bus.execute(f"score.remove_staff {sc_id} {st2_id}").ok
    assert len(app.graph.get(sc_id).payload["staves"]) == 1
    assert bus.execute("history.undo").ok
    assert len(app.graph.get(sc_id).payload["staves"]) == 2


# ---------------------------------------------------------------------------
# 3. Gesso Headless UI: Phrase `Score` View, Multi-Stave Partituuri & Golden PNGs
# ---------------------------------------------------------------------------


def _import_gesso():
    gesso_py = Path.home() / "gesso" / "python"
    if gesso_py.is_dir() and str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))
    return pytest.importorskip("gesso")


def test_gesso_phrase_score_view_and_multi_stave_partituuri_ui(tmp_path: Path) -> None:
    """End-to-end Gesso HeadlessSession test + golden PNG export for Phrase Score View & Multi-Stave Partituuri."""
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "gesso_score_proj", enable_audio=True, start_audio_device=False)
    try:
        # Prepare musical project: Vocal Melody (D major, shells, lyrics), Procedural Chords, Bass Line
        studio.run_command('node.set #project.key "D major"')
        p_mel = studio._active_phrase()
        assert p_mel is not None
        # Add expressive melody notes with Note Shells + Finnish lyrics
        mel_notes = [
            (0.0, 1.0, 66, "accent"),
            (1.0, 0.5, 69, ""),
            (1.5, 0.5, 71, ""),
            (2.0, 1.5, 74, "vibrato"),
            (3.5, 1.5, 73, ""),  # crosses barline into bar 2!
            (5.0, 1.0, 71, "staccato"),
            (6.0, 2.0, 69, "swell"),
        ]
        # Clear starter notes first
        p_payload = p_mel.payload_copy()
        p_payload["notes"] = []
        p_payload["length_bars"] = Decimal("4")
        studio.controller.update_node(p_mel.id, {"payload": p_payload})
        for st_b, dur_b, pt, sh in mel_notes:
            r = studio.run_command(f"note.add {p_mel.id} beat={st_b} dur={dur_b} pitch={pt} vel=100")
            assert r.ok
            if sh:
                idx = int(r.data["index"])
                assert studio.run_command(f"note.toggle_shell {p_mel.id} idx={idx} type={sh}").ok
        assert studio.run_command(f'lyrics.set {p_mel.id} "Täh-ti lois-taa yön tai-vaal-la"').ok

        # Procedural chords phrase (derived, immutable!)
        r_ch = studio.run_command('phrase.chords "D | Bm | G | A" bars=4 voicing=open octave=3 name="Piano Chords"')
        assert r_ch.ok
        p_chords_id = _nid(r_ch)

        # Editable bass phrase
        r_bp = studio.run_command('phrase.create name="Cello Bass" bars=4')
        assert r_bp.ok
        p_bass_id = _nid(r_bp)
        for b_i, bp in enumerate((50, 47, 43, 45)):
            assert studio.run_command(f"note.add {p_bass_id} beat={b_i * 4} dur=4 pitch={bp} vel=96").ok

        # Focus back on melody phrase and switch to `Score` view!
        studio.run_command(f"view.focus {p_mel.id} open_editor=true")
        studio.phrase_view_mode = "score"

        with gesso.HeadlessSession(studio.notebook, 1280, 760, software=True) as ui:
            # 1) Phrase Editor `Piano | Steps | Score` view + golden PNG
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/phrase_score_view.png").write_bytes(ui.render_png())
            assert Path("/tmp/phrase_score_view.png").stat().st_size > 10_000
            assert studio._phrase_score_out is not None
            assert len(studio._phrase_score_out.note_hits) >= 7

            # Click empty staff area in Bar 3 to add a canonical note directly on sheet music!
            sout = studio._phrase_score_out
            before_n = len(studio.controller.graph.get(p_mel.id).payload["notes"])
            click_x = sout.beat_to_x(8.0) + 10.0
            click_y = sout.sub_staves[0].step_to_y(4)  # B4 on middle line
            ui.click(click_x, click_y)
            ui.apply(studio.notebook.build_update_messages())
            after_notes = studio.controller.graph.get(p_mel.id).payload["notes"]
            assert len(after_notes) == before_n + 1
            assert after_notes[-1]["pitch"] == 71  # B4!

            # Right-click the newly added notehead -> deletes it cleanly!
            nh_new = next(h for h in studio._phrase_score_out.note_hits if h.source_note_idx == len(after_notes) - 1)
            ui.click(nh_new.cx, nh_new.cy, button="right")
            ui.apply(studio.notebook.build_update_messages())
            assert len(studio.controller.graph.get(p_mel.id).payload["notes"]) == before_n

            # 2) Build a 4-stave Multi-Stave Partituuri (`score`) node:
            #    - Staff 1: Vocal Melody (treble, lyrics)
            #    - Staff 2: Violin Doubling (SHARED SAME phrase `p_mel` on a 2nd voice!)
            #    - Staff 3: Piano Chords (`ƒ DERIVED` procedural Grand Staff!)
            #    - Staff 4: Cello Bass (bass clef)
            voices = studio._voices()
            v_main = voices[0].id
            v_vln = _nid(studio.run_command('voice.create name="Solo Violin" engine=guide_synth role=instrument'))
            v_pno = _nid(studio.run_command('voice.create name="Grand Piano" engine=guide_synth role=instrument'))
            v_cel = _nid(studio.run_command('voice.create name="Cello" engine=guide_synth role=instrument'))

            r_sc = studio.run_command(f'score.create name="Talvi Partituuri" phrase={p_mel.id} voice={v_main} clef=treble label="Soprano"')
            assert r_sc.ok
            sc_id = _nid(r_sc)
            assert studio.run_command(f'score.add_staff {sc_id} phrase={p_mel.id} voice={v_vln} clef=treble label="Violin (Shared)"').ok
            assert studio.run_command(f'score.add_staff {sc_id} phrase={p_chords_id} voice={v_pno} clef=grand label="Piano (ƒ Chords)"').ok
            assert studio.run_command(f'score.add_staff {sc_id} phrase={p_bass_id} voice={v_cel} clef=bass label="Cello"').ok

            studio.run_command(f"view.focus {sc_id} open_editor=true")
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/partituuri_multi_stave.png").write_bytes(ui.render_png())
            assert Path("/tmp/partituuri_multi_stave.png").stat().st_size > 10_000
            assert len(studio._sc_staff_renders) >= 3

            # Clicking derived Staff 3 refuses mutation!
            derived_row = next(sr for sr in studio._sc_staff_renders if sr["phrase_id"] == p_chords_id)
            assert derived_row["editable"] is False
            der_before = len(studio.controller.graph.get(p_chords_id).payload["notes"])
            dx = derived_row["out"].beat_to_x(2.0) + 8.0
            dy = derived_row["out"].sub_staves[0].step_to_y(4)
            ui.click(dx, dy)
            ui.apply(studio.notebook.build_update_messages())
            assert len(studio.controller.graph.get(p_chords_id).payload["notes"]) == der_before

            # Clicking editable Staff 1 (shared phrase `p_mel`) adds a note -> BOTH Staff 1 & Staff 2 reflect it live!
            st1_row = studio._sc_staff_renders[0]
            assert st1_row["editable"] is True
            sx1 = st1_row["out"].beat_to_x(8.0) + 10.0
            sy1 = st1_row["out"].sub_staves[0].step_to_y(6)  # D5
            n_shared_before = len(studio.controller.graph.get(p_mel.id).payload["notes"])
            ui.click(sx1, sy1)
            ui.apply(studio.notebook.build_update_messages())
            assert len(studio.controller.graph.get(p_mel.id).payload["notes"]) == n_shared_before + 1
            # Both Staff 1 and Staff 2 now engrave the exact same updated count of notes!
            assert len(studio._sc_staff_renders[0]["out"].note_hits) == len(studio._sc_staff_renders[1]["out"].note_hits)

            # 3) Live Multi-Instrument Polyphonic Score Preview (`play_mode == "score"`) produces real audio & playhead!
            studio.toggle_playback(mode="score")
            assert studio.is_playing and studio.play_mode == "score"
            assert studio.audio is not None
            pcm = studio.audio.fill(4096)
            rms = float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2)))
            assert rms > 1e-3, f"Expected audible polyphonic score preview, got RMS={rms}"
            ov = studio._build_transport_overlay()
            assert len(ov.commands) > 0

            # 4) Score Staff Channel text input (`sc_staff_channel_in`) + BUG-043 regression:
            #    - Verify channel selector in Score view is a text input (matching Track lane Ch input)
            #    - Route Staff 1 via `sc_staff_channel_in` submit -> custom `sproing` -> clear -> `vocal`
            #    - Route Staff 3 to `piano`
            #    - Verify stale `ch_solo` from a larger earlier scene does NOT silence Track playback
            #    - Verify `score.to_track` derives Track, opens Track Editor with provenance UI,
            #      and clicking `▶ Track` while Score was playing switches straight into Track playback!
            st_list = studio.controller.graph.get(sc_id).payload["staves"]
            studio._sc_selected_staff_id = str(st_list[0]["staff_id"])
            ui.apply(studio.notebook.build_update_messages())
            sc_wids = set(ui.inspect().get("widgets", {}).keys())
            assert "sc_staff_channel_in" in sc_wids
            assert "sc_staff_channel_sel" not in sc_wids
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "sc_staff_channel_in", "kind": "text_input", "value": "sproing", "submitted": True}))
            assert studio.controller.graph.get(sc_id).payload["staves"][0]["channel"] == "sproing"
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "sc_staff_channel_in", "kind": "text_input", "value": "", "submitted": True}))
            assert studio.controller.graph.get(sc_id).payload["staves"][0]["channel"] == ""
            ui.apply(studio.notebook.handle_event({"type": "widget_event", "id": "sc_staff_channel_in", "kind": "text_input", "value": "vocal", "submitted": True}))
            assert studio.controller.graph.get(sc_id).payload["staves"][0]["channel"] == "vocal"
            assert studio.run_command(f"score.update_staff {sc_id} {st_list[2]['staff_id']} channel=piano").ok
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/partituuri_multi_stave.png").write_bytes(ui.render_png())

            # Simulate an earlier 5-channel scene with channel index 4 soloed (`BUG-043`)
            studio.audio.control.ch_solo[4] = 1
            studio.audio._refresh_any_solo()
            assert studio.audio.control.any_solo == 1

            # Derive Track from Score & inspect Track Editor golden PNG
            r_tr = studio.run_command(f"score.to_track {sc_id} seed=42 engine=guide_synth")
            assert r_tr.ok
            tr_id = str(r_tr.data["track_id"])
            assert studio.focal_node_id == tr_id
            assert studio.controller.graph.get(tr_id).is_derived is True

            # Switching directly from Score playback -> Track playback plays audible Track audio!
            studio.toggle_playback(mode="track")
            assert studio.is_playing and studio.play_mode == "track"
            assert studio.audio.control.any_solo == 0
            pcm_tr = studio.audio.fill(4096)
            rms_tr = float(np.sqrt(np.mean(pcm_tr.astype(np.float64) ** 2)))
            assert rms_tr > 1e-3, f"Expected audible derived Track playback, got RMS={rms_tr}"

            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/track_derived_from_score.png").write_bytes(ui.render_png())
            assert Path("/tmp/track_derived_from_score.png").stat().st_size > 10_000
            st_insp = ui.inspect()
            wids = set(st_insp.get("widgets", {}).keys())
            assert "btn_tr_open_source_score" in wids
            assert "btn_tr_recompute" in wids
            assert "btn_tr_thaw" in wids
            studio.stop_playback()

            # 5) Nested Track via Left DAG Outliner green `+` button!
            #    Focus editable `track_song` (`Main Arrangement`), click green `+` on derived Score Track (`tr_id`),
            #    verify inner channels are preserved (`channel == ""`), live playback plays flattened audio (`RMS > 1e-3`),
            #    and toolbar no longer has old `btn_tr_add_clip` / `track_clip_src_sel`!
            assert studio.run_command("view.focus track_song open_editor=true").ok
            # Scroll outliner down so TRACKS section is visible if needed
            studio._outliner_scroll = 8
            ui.apply(studio.notebook.build_update_messages())
            st_main = ui.inspect()
            wids_main = set(st_main.get("widgets", {}).keys())
            assert "btn_tr_add_clip" not in wids_main
            assert "track_clip_src_sel" not in wids_main
            # Find `outliner_add:<tr_id>` hit region from the rendered screen hit regions
            hit_regs = {hr.id: hr.rect for hr in studio.notebook.ctx.screen.hit_regions}
            assert f"outliner_add:{tr_id}" in hit_regs
            assert "outliner_add:track_song" not in hit_regs  # Never self-nest!
            rx, ry, rw, rh = hit_regs[f"outliner_add:{tr_id}"]
            clips_before = len(studio.controller.graph.get("track_song").payload["clips"])
            ui.click(rx + rw * 0.5, ry + rh * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            clips_after = studio.controller.graph.get("track_song").payload["clips"]
            assert len(clips_after) == clips_before + 1
            nested_cl = clips_after[-1]
            assert nested_cl["source_node_id"] == tr_id
            assert nested_cl["channel"] == ""  # Preserves inner Score Mixer channels!

            # Live playback on `track_song` plays the nested Score-derived Track seamlessly!
            studio.toggle_playback(mode="track")
            assert studio.is_playing and studio.play_mode == "track"
            pcm_nest = studio.audio.fill(4096)
            rms_nest = float(np.sqrt(np.mean(pcm_nest.astype(np.float64) ** 2)))
            assert rms_nest > 1e-3, f"Expected audible nested track playback, got RMS={rms_nest}"
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/track_nested_outliner_plus.png").write_bytes(ui.render_png())
            assert Path("/tmp/track_nested_outliner_plus.png").stat().st_size > 10_000
            studio.stop_playback()
    finally:
        studio.close()


def test_wrk066_score_piano_roll_ghost_notes_and_bug066_playback(tmp_path: Path) -> None:
    """SPEC-059 (`WRK-066`) + BUG-066: Score Piano Roll with multi-instrument ghost notes & Score playback."""
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "proj_score_roll", enable_audio=True)
    try:
        g = studio.controller.graph
        # Create 3 distinct phrases: Melody (high), Chords (mid), Bass (low), plus a derived phrase (`NEG-01`)
        r_mel = studio.run_command('phrase.create name="Lead Melody" bars=4')
        r_chd = studio.run_command('phrase.create name="Pad Chords" bars=4')
        r_bas = studio.run_command('phrase.create name="Acid Bass" bars=4')
        assert r_mel.ok and r_chd.ok and r_bas.ok
        p_mel = str(r_mel.data["node"]["id"])
        p_chd = str(r_chd.data["node"]["id"])
        p_bas = str(r_bas.data["node"]["id"])

        for b, p in ((0.0, 72), (1.0, 74), (2.0, 76), (3.0, 79)):
            assert studio.run_command(f"note.add {p_mel} beat={b} dur=1.0 pitch={p} vel=100").ok
        for p in (60, 64, 67):
            assert studio.run_command(f"note.add {p_chd} beat=0 dur=4.0 pitch={p} vel=86").ok
        for b, p in ((0.0, 48), (2.0, 43)):
            assert studio.run_command(f"note.add {p_bas} beat={b} dur=2.0 pitch={p} vel=104").ok

        r_der = studio.run_command(f"phrase.transpose {p_mel} semitones=12")
        assert r_der.ok
        p_der = _nid(r_der)
        assert g.get(p_der).is_derived

        # Build a 4-staff Score
        r_sc = studio.run_command(f'score.create name="Ghost Roll Score" phrase={p_mel} clef=treble')
        assert r_sc.ok
        sc_id = _nid(r_sc)
        r_s2 = studio.run_command(f"score.add_staff {sc_id} phrase={p_chd} clef=treble")
        r_s3 = studio.run_command(f"score.add_staff {sc_id} phrase={p_bas} clef=bass")
        r_s4 = studio.run_command(f"score.add_staff {sc_id} phrase={p_der} clef=treble")
        assert r_s2.ok and r_s3.ok and r_s4.ok
        s1_id = str(g.get(sc_id).payload["staves"][0]["staff_id"])
        s2_id = str(r_s2.data["staff_id"])
        s3_id = str(r_s3.data["staff_id"])
        s4_id = str(r_s4.data["staff_id"])

        assert studio.run_command(f"view.focus {sc_id} open_editor=true").ok
        sc_hash_before = g.get(sc_id).content_hash

        # BUG-066: `_sync_audio_for_score` works with default args & `start_frame_override` and auto-scrolls cleanly
        assert studio._sync_audio_for_score() is True
        assert studio._sync_audio_for_score(preserve_position=True, start_frame_override=4800) is True
        studio.toggle_playback(mode="score")
        assert studio.is_playing and studio.play_mode == "score"
        pcm = studio.audio.fill(4096)
        assert float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2))) > 1e-3
        studio._follow_playhead_scroll({"position_sec": 6.0})  # Must not fail or silently ignore `_score_total_beats`
        studio.stop_playback()

        # NEG-02: Invalid `view.score_mode` fails closed
        r_bad = studio.run_command("view.score_mode bogus")
        assert not r_bad.ok
        assert studio.score_view_mode == "sheet"

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            assert "score_view_tabs" in ui.inspect().get("widgets", {})

            # POS-01: Switch to `roll` view via CommandBus & verify ghosts + wheel-enabled regions
            r_roll = studio.run_command("view.score_mode roll")
            assert r_roll.ok
            assert studio.score_view_mode == "roll"
            studio._sc_selected_staff_id = s3_id  # Select Bass (43..48)
            studio._sc_roll_framed_score_staff = None
            ui.apply(studio.notebook.build_update_messages())

            # Zero canonical graph mutation from switching view mode!
            assert g.get(sc_id).content_hash == sc_hash_before

            wids = set(ui.inspect().get("widgets", {}).keys())
            assert "score_snap_sel" in wids
            assert "btn_sc_ghosts" in wids

            hmap = {hr.id: hr for hr in studio.notebook.ctx.screen.hit_regions}
            assert "score_roll_canvas" in hmap and hmap["score_roll_canvas"].capture_wheel is True
            assert "score_roll_vscroll" in hmap and hmap["score_roll_vscroll"].capture_wheel is True
            assert "score_hscroll" in hmap and hmap["score_hscroll"].capture_wheel is True

            # Smart ghost-aware auto-framing keeps Bass (43..48) visible AND shows Pad Chords (60..67) ghosts above!
            ghost_sids = {b[4] for b in studio._sc_roll_ghost_boxes}
            assert s2_id in ghost_sids, f"Expected Chords ghost ({s2_id}) visible above Bass, got {ghost_sids}"
            assert s3_id not in ghost_sids  # Active staff is editable, never duplicated as ghost!

            # Playhead overlay renders cleanly inside Roll mode
            studio.toggle_playback(mode="score")
            ov_roll = studio._build_transport_overlay()
            assert len(ov_roll.commands) > 0
            studio.stop_playback()

            # POS-02: Click empty cell in Roll mode to add note to active Bass phrase (leaving ghosts untouched!)
            mel_before = len(g.get(p_mel).payload["notes"])
            chd_before = len(g.get(p_chd).payload["notes"])
            bas_before = len(g.get(p_bas).payload["notes"])
            gx, gy, gw, gh = studio._sc_roll_grid_rect
            click_x = gx + 4.0 * studio.sc_px_per_beat + 4.0
            row_45 = studio.sc_roll_top_pitch - 45
            click_y = gy + (row_45 + 0.5) * studio._sc_roll_row_h
            ui.click(click_x, click_y)
            ui.apply(studio.notebook.build_update_messages())
            assert len(g.get(p_bas).payload["notes"]) == bas_before + 1
            assert len(g.get(p_mel).payload["notes"]) == mel_before
            assert len(g.get(p_chd).payload["notes"]) == chd_before
            # Undo restores Bass cleanly
            assert studio.run_command("history.undo").ok
            assert len(g.get(p_bas).payload["notes"]) == bas_before
            assert studio.run_command("history.redo").ok
            assert len(g.get(p_bas).payload["notes"]) == bas_before + 1

            # Alt+Click on a Chords ghost note jumps straight to editing `s2_id`!
            ui.apply(studio.notebook.build_update_messages())
            chd_box = next(b for b in studio._sc_roll_ghost_boxes if b[4] == s2_id)
            rc_rect = hmap["score_roll_canvas"].rect
            alt_sx = chd_box[0] + chd_box[2] * 0.5
            alt_sy = chd_box[1] + chd_box[3] * 0.5
            ui.apply(
                studio.notebook.handle_event(
                    {
                        "type": "pointer_down",
                        "region_id": "score_roll_canvas",
                        "button": "left",
                        "screen": [alt_sx, alt_sy],
                        "local": [alt_sx - rc_rect[0], alt_sy - rc_rect[1]],
                        "modifiers": {"alt": True},
                    }
                )
            )
            assert studio._sc_selected_staff_id == s2_id
            ui.apply(studio.notebook.build_update_messages())

            # POS-03: Per-staff ghost toggle hides `s3_id` while keeping `s1_id` visible; global toggle hides all
            hmap2 = {hr.id: hr for hr in studio.notebook.ctx.screen.hit_regions}
            assert f"sc_staff_ghost:{s3_id}" in hmap2
            gr = hmap2[f"sc_staff_ghost:{s3_id}"].rect
            ui.click(gr[0] + gr[2] * 0.5, gr[1] + gr[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            assert s3_id in studio._sc_hidden_ghost_staff_ids
            assert s3_id not in {b[4] for b in studio._sc_roll_ghost_boxes}

            assert studio.run_command("view.score_mode roll ghosts=off").ok
            ui.apply(studio.notebook.build_update_messages())
            assert studio.sc_show_ghosts is False
            assert studio._sc_roll_ghost_boxes == []

            assert studio.run_command("view.score_mode roll ghosts=on").ok
            ui.apply(studio.notebook.build_update_messages())
            assert studio.sc_show_ghosts is True

            # NEG-01: Selecting derived staff (`s4_id`) and clicking Roll grid does NOT mutate derived phrase!
            der_hash = g.get(p_der).content_hash
            der_cnt = len(g.get(p_der).payload["notes"])
            studio._sc_selected_staff_id = s4_id
            studio._sc_roll_framed_score_staff = None
            ui.apply(studio.notebook.build_update_messages())
            gx2, gy2, _gw2, _gh2 = studio._sc_roll_grid_rect
            ui.click(gx2 + 16.0, gy2 + 24.0)
            ui.apply(studio.notebook.build_update_messages())
            assert g.get(p_der).content_hash == der_hash
            assert len(g.get(p_der).payload["notes"]) == der_cnt

            # BUG-067: Swapping Voice/Phrase on staves never leaves stale swapped auto-labels behind!
            r_vp = studio.run_command('voice.create name="Grand Piano" engine=guide_synth')
            r_vb = studio.run_command('voice.create name="Acid Bass Voice" engine=guide_synth')
            assert r_vp.ok and r_vb.ok
            vp_id, vb_id = _nid(r_vp), _nid(r_vb)
            # Create score with Bass voice first, add Piano second, then swap them (repro of `luonnos`!)
            r_sw = studio.run_command(f'score.create name="Swap Test" phrase={p_bas} voice={vb_id}')
            assert r_sw.ok
            sw_id = _nid(r_sw)
            r_sw2 = studio.run_command(f"score.add_staff {sw_id} phrase={p_mel} voice={vp_id}")
            assert r_sw2.ok
            sw_s1 = str(g.get(sw_id).payload["staves"][0]["staff_id"])
            sw_s2 = str(r_sw2.data["staff_id"])
            # Simulate legacy frozen auto-labels too
            pl_sw = g.get(sw_id).payload_copy()
            pl_sw["staves"][0]["label"] = "Acid Bass Voice"
            pl_sw["staves"][1]["label"] = "Grand Piano"
            studio.controller.update_node(sw_id, {"payload": pl_sw})
            # Now swap Voices/Phrases via `score.update_staff`
            assert studio.run_command(f"score.update_staff {sw_id} {sw_s1} phrase={p_mel} voice={vp_id}").ok
            assert studio.run_command(f"score.update_staff {sw_id} {sw_s2} phrase={p_bas} voice={vb_id}").ok
            st_after = g.get(sw_id).payload["staves"]
            assert st_after[0]["label"] == ""  # Dynamically resolves to Grand Piano!
            assert st_after[1]["label"] == ""  # Dynamically resolves to Acid Bass Voice!
            # Explicit custom label is preserved even when voice changes
            assert studio.run_command(f'score.update_staff {sw_id} {sw_s1} label="Custom Lead"').ok
            assert studio.run_command(f"score.update_staff {sw_id} {sw_s1} voice={vb_id}").ok
            assert g.get(sw_id).payload["staves"][0]["label"] == "Custom Lead"
    finally:
        studio.close()
