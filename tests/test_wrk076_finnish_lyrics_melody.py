"""Tests for WRK-076 / SPEC-073: Finnish Lyrics -> Prosody Rhythm & Chord-Aware Melody Generator."""
from __future__ import annotations

from pathlib import Path
import pytest

from core.lyrics_melody import (
    MELODY_CONTOURS,
    generate_lyrics_melody,
    reintonate_phrase_notes,
    syllabify_finnish_prosody,
)
from engine.finnish import syllabify_text
from ui.commands import CommandBus
from ui.server import StudioApp


def _make_bus(tmp_path: Path) -> tuple[StudioApp, CommandBus]:
    app = StudioApp(tmp_path / "proj_wrk076")
    bus = CommandBus(app)
    return app, bus


def test_pos01_finnish_syllabification_exact_parity_with_engine_finnish() -> None:
    """Pure-stdlib `core.lyrics_melody` MUST stay 1:1 aligned with `engine.finnish.syllabify_text`."""
    samples = [
        "Saan DJ-kiellon, kannan sitä kuin mitalia",
        "Yö on hiljainen, tähdet loistaa taivaalla.",
        "[Chorus]\nKaunis kesäyö, kuu nousee pilvien taa!",
        "Rakkaus palaa sydämessäin — ei sammu koskaan",
        "Mennään tanssimaan; basso jytisee yössä?",
        "Hyvää huomenta Suomi, aurinko paistaa!",
        "Kylmä tuuli puhaltaa mereltä rantaan",
        "Aamuyön sininen valo, hiljaa hengitän",
    ]
    for text in samples:
        expected = syllabify_text(text)
        specs = syllabify_finnish_prosody(text)
        got = [s.text for s in specs]
        assert got == expected, f"Parity mismatch for {text!r}: got={got!r}, expected={expected!r}"
        assert len(specs) > 0
        # Word-initial Finnish stress: first syllable of every word must be marked `is_word_start`
        assert specs[0].is_word_start is True
        # Breath-group breaks must appear when commas/major punctuation are present
        if "," in text or "—" in text or ";" in text:
            assert max(s.breath_group_idx for s in specs) >= 1


def test_pos01_100pct_legato_breath_groups_chord_lock_and_contours(tmp_path: Path) -> None:
    """`lyrics.to_melody` generates 100%-legato breath groups, locks to Phrase Mask chords, and is deterministic."""
    app, bus = _make_bus(tmp_path)
    bus.execute('node.set #project.key "A minor"')

    # Create a 4-bar chord mask: Bar 1 Am (A C E), Bar 2 F (F A C), Bar 3 C (C E G), Bar 4 G (G B D)
    mask_res = bus.execute('phrase.create name="Chords" bars=4')
    assert mask_res.ok
    mask_id = str(mask_res.data["node"]["id"])
    chord_bars = [
        (0.0, [57, 60, 64]),   # Am
        (4.0, [53, 57, 60]),   # F
        (8.0, [60, 64, 67]),   # C
        (12.0, [55, 59, 62]),  # G
    ]
    p_mask = app.graph.get(mask_id).payload_copy()
    p_mask["notes"] = [
        {"start_beat": b, "dur_beats": 4.0, "pitch": p, "velocity": 88}
        for b, pitches in chord_bars
        for p in pitches
    ]
    app.update_node(mask_id, {"payload": p_mask})

    # Create vocal phrase attached to the chord mask
    lyrics = "Saan DJ-kiellon, kannan sitä kuin mitalia"
    phr_res = bus.execute(f'phrase.create name="Vocal" bars=4 lyrics="{lyrics}"')
    assert phr_res.ok
    pid = str(phr_res.data["node"]["id"])
    app.graph.set_metadata(pid, {"mask_phrase_id": mask_id})

    # Test all 5 contours + determinism
    contour_pitches: dict[str, list[int]] = {}
    expected_syls = syllabify_text(lyrics)
    for contour in MELODY_CONTOURS:
        r1 = bus.execute(f"lyrics.to_melody {pid} contour={contour} seed=42 range=57-74")
        assert r1.ok, r1.error
        notes1 = list(app.graph.get(pid).payload["notes"])
        assert len(notes1) == len(expected_syls)
        assert [n["syllable"] for n in notes1] == expected_syls
        # Pitch range guard
        assert all(57 <= int(n["pitch"]) <= 74 for n in notes1)
        # 100% legato inside breath groups ("yhteen pötköön")
        specs = syllabify_finnish_prosody(lyrics)
        for i in range(len(notes1) - 1):
            end_i = float(notes1[i]["start_beat"]) + float(notes1[i]["dur_beats"])
            next_s = float(notes1[i + 1]["start_beat"])
            if specs[i].breath_group_idx == specs[i + 1].breath_group_idx:
                assert abs(end_i - next_s) < 1e-4, f"Gap inside breath group ({contour}): {end_i} vs {next_s}"
            else:
                # Breath pause at comma
                assert next_s >= end_i - 1e-4
        # Chord-tone lock check: majority of stressed/strong-beat notes must land on active bar chord tones
        chord_hits = 0
        stressed_tot = 0
        for nt, sp in zip(notes1, specs):
            if sp.is_word_start:
                stressed_tot += 1
                bar_idx = min(3, max(0, int(float(nt["start_beat"]) // 4.0)))
                bar_pcs = {p % 12 for p in chord_bars[bar_idx][1]}
                if int(nt["pitch"]) % 12 in bar_pcs:
                    chord_hits += 1
        assert chord_hits >= max(1, int(stressed_tot * 0.6)), (
            f"Expected chord-tone lock for {contour}, got {chord_hits}/{stressed_tot}"
        )

        # Determinism check (same seed -> identical notes)
        r2 = bus.execute(f"lyrics.to_melody {pid} contour={contour} seed=42 range=57-74")
        assert r2.ok
        assert list(app.graph.get(pid).payload["notes"]) == notes1
        contour_pitches[contour] = [int(n["pitch"]) for n in notes1]

    # Different contours must yield distinct melodic shapes
    assert len({tuple(ps) for ps in contour_pitches.values()}) >= 4


def test_pos02_selection_splicing_reintonate_rhythm_lock_track_context_and_undo(tmp_path: Path) -> None:
    """Selection-scoped splicing, rhythm-locked `lyrics.reintonate`, sibling track chords, and 1-step Undo."""
    app, bus = _make_bus(tmp_path)
    bus.execute('node.set #project.key "C major"')

    # Build a phrase with 2 existing notes in Bars 1-2 (beats 0..4), with a Note Shell attached
    phr_res = bus.execute('phrase.create name="Verse" bars=4')
    assert phr_res.ok
    pid = str(phr_res.data["node"]["id"])
    init_notes = [
        {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 60, "velocity": 100, "syllable": "yö", "shells": [{"type": "vibrato", "depth_cents": 40, "rate_hz": 5.5}]},
        {"start_beat": 2.0, "dur_beats": 2.0, "pitch": 64, "velocity": 92, "syllable": "on"},
    ]
    p0 = app.graph.get(pid).payload_copy()
    p0["notes"] = init_notes
    app.update_node(pid, {"payload": p0})
    init_notes = list(app.graph.get(pid).payload["notes"])

    # Place vocal phrase + chord accompaniment on a Track so sibling chord context works even without a Mask!
    chord_phr = bus.execute('phrase.create name="TrackChords" bars=4')
    cpid = str(chord_phr.data["node"]["id"])
    cp = app.graph.get(cpid).payload_copy()
    cp["notes"] = [
        {"start_beat": 8.0, "dur_beats": 8.0, "pitch": p, "velocity": 85}
        for p in (53, 57, 60)  # F major triad on beats 8..16
    ]
    app.update_node(cpid, {"payload": cp})
    v_inst = bus.execute('voice.create name="Piano" role=instrument engine=guide_synth')
    v_voc = bus.execute('voice.create name="Vocal" role=vocal engine=finnish_svs')
    tr_res = bus.execute('track.create name="Main"')
    tr_id = str(tr_res.data["node"]["id"])
    bus.execute(f"track.add_clip {tr_id} {cpid} voice={v_inst.data['node']['id']} beat=0")
    bus.execute(f"track.add_clip {tr_id} {pid} voice={v_voc.data['node']['id']} beat=0")

    # 1) Splice Finnish lyrics specifically into beats 8..16 (Bars 3-4)
    sp_res = bus.execute(f'lyrics.to_melody {pid} start=8 end=16 contour=arch seed=7 text="Kannan sitä kuin mitalia"')
    assert sp_res.ok, sp_res.error
    after_splice = list(app.graph.get(pid).payload["notes"])
    # Bars 1-2 untouched verbatim!
    assert after_splice[0] == init_notes[0]
    assert after_splice[1] == init_notes[1]
    spliced = [n for n in after_splice if float(n["start_beat"]) >= 8.0 - 1e-4]
    assert [n["syllable"] for n in spliced] == syllabify_text("Kannan sitä kuin mitalia")
    assert all(float(n["start_beat"]) >= 8.0 - 1e-4 and float(n["start_beat"]) + float(n["dur_beats"]) <= 16.0 + 1e-4 for n in spliced)

    # 2) 1-step Undo restores exact pre-splice notes
    u1 = bus.execute("history.undo")
    assert u1.ok
    assert list(app.graph.get(pid).payload["notes"]) == init_notes

    # Redo back to spliced state, then test `lyrics.reintonate` on ONLY indices 0,1 (keeping rhythm & shells locked!)
    r_redo = bus.execute("history.redo")
    assert r_redo.ok
    pre_reint = [dict(n) for n in app.graph.get(pid).payload["notes"]]
    ri_res = bus.execute(f"lyrics.reintonate {pid} indices=0,1 contour=anthem seed=101 range=62-76")
    assert ri_res.ok, ri_res.error
    post_reint = list(app.graph.get(pid).payload["notes"])
    assert len(post_reint) == len(pre_reint)
    # Rhythm, velocity, syllable, and Note Shells MUST stay verbatim!
    for i in (0, 1):
        for k in ("start_beat", "dur_beats", "velocity", "syllable", "shells"):
            assert post_reint[i].get(k) == pre_reint[i].get(k), f"Field `{k}` mutated on index {i}"
        assert 62 <= int(post_reint[i]["pitch"]) <= 76
    # Non-selected notes (indices >= 2) MUST be untouched verbatim!
    assert post_reint[2:] == pre_reint[2:]

    # 1-step Undo restores pre-reintonate pitches
    u2 = bus.execute("history.undo")
    assert u2.ok
    assert list(app.graph.get(pid).payload["notes"]) == pre_reint


def test_neg01_fail_closed_invalid_inputs_and_derived_phrase(tmp_path: Path) -> None:
    """Invalid contours, invalid spans, empty lyrics, 0-note reintonate, and derived phrases fail closed."""
    app, bus = _make_bus(tmp_path)
    phr_res = bus.execute('phrase.create name="Empty" bars=4')
    pid = str(phr_res.data["node"]["id"])
    snap_before = app.graph.get(pid).payload_copy()

    # Empty lyrics -> fail closed
    assert not bus.execute(f"lyrics.to_melody {pid}").ok
    # Unknown contour -> fail closed
    assert not bus.execute(f'lyrics.to_melody {pid} contour=nonexistent text="Hei"').ok
    # Invalid span start >= end -> fail closed
    assert not bus.execute(f'lyrics.to_melody {pid} start=8 end=4 text="Hei"').ok
    # Reintonate on 0 notes -> fail closed
    assert not bus.execute(f"lyrics.reintonate {pid}").ok
    # Zero mutation guaranteed
    assert app.graph.get(pid).payload_copy() == snap_before

    # Direct pure-core fail-closed checks
    with pytest.raises(ValueError):
        generate_lyrics_melody("   [Chorus]  ")
    with pytest.raises(ValueError):
        reintonate_phrase_notes([], contour="arch")

    # Derived/immutable phrase -> fail closed
    bus.execute(f'lyrics.to_melody {pid} text="Hei maailma"')
    drv = bus.execute(f"phrase.transpose {pid} semitones=2")
    assert drv.ok
    dpid = str(drv.data["node"]["id"])
    drv_before = app.graph.get(dpid).payload_copy()
    assert not bus.execute(f'lyrics.to_melody {dpid} text="Uusi teksti"').ok
    assert not bus.execute(f"lyrics.reintonate {dpid}").ok
    assert app.graph.get(dpid).payload_copy() == drv_before
