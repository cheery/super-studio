"""Tests for `WRK-012` / `SPEC-071` Streaming MIDI-to-Score Partituuri Transcriber."""
from __future__ import annotations

from pathlib import Path
import random

import pytest

from core.score_transcribe import (
    RawMidiNote,
    extract_note_event_features,
    format_gestate_notes,
)
from engine.midi_to_score import (
    MidiToScoreTranscriber,
    StreamingMidiToScoreSession,
    transcribe_midi_events,
)
from ui.gesso_app import GessoStudioApp


def _make_rubato_triplet_two_hand_notes() -> list[RawMidiNote]:
    """2-hand C-major triplet melody (RH C5-D5-E5-G5) + quarter bass (LH C3-G2-A2-F2) with continuous rubato."""
    rng = random.Random(12)
    notes: list[RawMidiNote] = []
    # 4 bars @ ~110 BPM drifting smoothly 110 -> 96 -> 114 BPM (no metronome!)
    beat_durs = [0.545, 0.560, 0.585, 0.610, 0.620, 0.595, 0.565, 0.540, 0.530, 0.545, 0.560, 0.575, 0.580, 0.560, 0.540, 0.530]
    t_b = [0.0]
    for bd in beat_durs:
        t_b.append(t_b[-1] + bd)

    bass_pitches = [48, 43, 45, 41] * 4  # C3, G2, A2, F2
    for b_idx in range(16):
        bd = beat_durs[b_idx]
        t0 = t_b[b_idx]
        # LH quarter bass note on every beat
        notes.append(
            RawMidiNote(
                pitch=bass_pitches[b_idx],
                onset_sec=max(0.0, t0 + rng.uniform(-0.012, 0.012)),
                dur_sec=bd * 0.90,
                velocity=88,
            )
        )
        # RH: triplets on even beats (0, 1/3, 2/3), quarter note on odd beats!
        if b_idx % 2 == 0:
            for ti, p in enumerate((72, 74, 76)):  # C5, D5, E5
                notes.append(
                    RawMidiNote(
                        pitch=p,
                        onset_sec=max(0.0, t0 + (ti / 3.0) * bd + rng.uniform(-0.010, 0.010)),
                        dur_sec=(bd / 3.0) * 0.88,
                        velocity=100,
                    )
                )
        else:
            notes.append(
                RawMidiNote(
                    pitch=79,  # G5
                    onset_sec=max(0.0, t0 + rng.uniform(-0.010, 0.010)),
                    dur_sec=bd * 0.92,
                    velocity=104,
                )
            )
    return notes


def test_pos01_streaming_rubato_triplets_voice_split_and_gestate_notes() -> None:
    """POS-01: Streaming rolling-window session tracks rubato BPM, preserves triplets, splits RH/LH & exports `.notes`."""
    raw = _make_rubato_triplet_two_hand_notes()
    # Force heuristic mode (checkpoint_path to nonexistent file) to test offline stdlib determinism
    tr = MidiToScoreTranscriber(checkpoint_path="/tmp/_nonexistent_m2s_test.pt")
    assert not tr.is_neural_ready

    sess = StreamingMidiToScoreSession(transcriber=tr, time_sig="4/4", split_voices=True)
    # Feed note-ons / note-offs chronologically like a live MIDI controller!
    events: list[tuple[float, int, int, int]] = []  # (t, is_on, pitch, vel)
    for n in raw:
        events.append((n.onset_sec, 1, n.pitch, n.velocity))
        events.append((n.onset_sec + n.dur_sec, 0, n.pitch, 0))
    events.sort(key=lambda e: (e[0], e[1]))

    mid_snap = None
    for idx, (t, is_on, p, v) in enumerate(events):
        if is_on:
            sess.feed_note_on(p, v, t)
        else:
            sess.feed_note_off(p, t)
        if idx == len(events) // 2:
            mid_snap = sess.snapshot(now_sec=t)

    assert mid_snap is not None and len(mid_snap.all_notes) > 10
    res = sess.finish()

    # Estimated BPM within reasonable tolerance of ~106 BPM
    assert 85.0 <= res.estimated_bpm <= 130.0
    assert len(res.all_notes) == len(raw)
    assert len(res.expressive_offsets_sec) == len(raw)
    # RH (0) & LH (1) voices cleanly separated!
    assert 0 in res.voices and 1 in res.voices
    rh_pitches = [n["pitch"] for n in res.voices[0]]
    lh_pitches = [n["pitch"] for n in res.voices[1]]
    assert min(rh_pitches) >= 64
    assert max(lh_pitches) <= 52

    # Triplet subdivisions (1/3 ≈ 0.3333 or 2/3 ≈ 0.6667) preserved — NOT mangled into 16ths!
    fracs = [round(n["start_beat"] % 1.0, 4) for n in res.voices[0]]
    triplet_hits = sum(1 for f in fracs if abs(f - 0.3333) < 0.02 or abs(f - 0.6667) < 0.02)
    assert triplet_hits >= 10

    # Gestate `.notes` serialization
    txt = format_gestate_notes(res.voices[0], bpm=res.estimated_bpm, title="Rubato RH")
    assert "# Rubato RH" in txt
    assert "BPM" in txt
    assert len([ln for ln in txt.splitlines() if ln and not ln.startswith("#")]) == len(res.voices[0])


def test_pos02_commandbus_midi_to_score_atomic_undo_and_smart_rec(tmp_path: Path) -> None:
    """POS-02: `midi.to_score` splits 2-hand phrase with 1-step Undo, exports `.notes`, and `quantize=smart` records cleanly."""
    app = GessoStudioApp(tmp_path / "proj_wrk012", enable_audio=False)
    try:
        g = app.controller.graph
        # Create a rubato 2-hand phrase
        raw = _make_rubato_triplet_two_hand_notes()
        spb = 0.5  # 120 BPM project clock
        phr_notes = [
            {
                "start_beat": round(n.onset_sec / spb, 4),
                "dur_beats": round(n.dur_sec / spb, 4),
                "pitch": n.pitch,
                "velocity": n.velocity,
            }
            for n in raw
        ]
        res_p = app.controller.create_node(
            {
                "kind": "phrase",
                "name": "Rubato Sketch",
                "payload": {"name": "Rubato Sketch", "length_bars": 5, "notes": phr_notes},
            }
        )
        src_pid = str(res_p["node"]["id"])
        before_ids = set(n.id for n in g.nodes())
        notes_out = tmp_path / "rubato.notes"

        r = app.run_command(
            f"midi.to_score {src_pid} split_voices=true export_notes={notes_out}",
            toast=False,
        )
        assert r.ok, r.message
        created = r.data["phrase_ids"]
        assert len(created) == 2
        assert notes_out.is_file()
        assert "BPM" in notes_out.read_text(encoding="utf-8")
        # Metadata preserves rubato info
        m0 = g.get(created[0]).metadata.get("midi_to_score")
        assert isinstance(m0, dict) and m0["estimated_bpm"] > 0

        # Single Undo removes BOTH RH & LH phrases atomically!
        assert app.run_command("undo", toast=False).ok
        assert set(n.id for n in g.nodes()) == before_ids

        # Smart Rubato live MIDI recording (`quantize=smart`)
        p_rec = app.controller.create_node(
            {"kind": "phrase", "name": "Live Smart", "payload": {"name": "Live Smart", "length_bars": 2, "notes": []}}
        )["node"]["id"]
        assert app.run_command(f"midi.rec_start {p_rec} quantize=smart mode=replace", toast=False).ok
        for i, p in enumerate((60, 62, 64, 67)):
            b = i * 0.52
            assert app.run_command(f"midi.note_on {p} vel=96 beat={b:.3f}", toast=False).ok
            assert app.run_command(f"midi.note_off {p} beat={b + 0.45:.3f}", toast=False).ok
        r_stop = app.run_command("midi.rec_stop", toast=False)
        assert r_stop.ok, r_stop.message
        assert len(g.get(p_rec).payload["notes"]) == 4
        assert "midi_to_score" in g.get(p_rec).metadata
    finally:
        app.close()


def test_neg01_midi_to_score_fail_closed(tmp_path: Path) -> None:
    """NEG-01: Invalid phrase ID, missing `.mid` file, and 0-note phrase fail closed without mutating graph."""
    app = GessoStudioApp(tmp_path / "proj_wrk012_neg", enable_audio=False)
    try:
        g = app.controller.graph
        empty_pid = app.controller.create_node(
            {"kind": "phrase", "name": "Empty", "payload": {"name": "Empty", "length_bars": 2, "notes": []}}
        )["node"]["id"]
        before_cnt = len(g.nodes())

        assert not app.run_command("midi.to_score nonexistent_id_xyz", toast=False).ok
        assert not app.run_command("midi.to_score /tmp/_no_such_midi_file_999.mid", toast=False).ok
        assert not app.run_command(f"midi.to_score {empty_pid}", toast=False).ok
        assert len(g.nodes()) == before_cnt
    finally:
        app.close()


def test_neural_model_tiny_forward_loss_and_checkpoint_roundtrip(tmp_path: Path) -> None:
    """Verify StreamingMidiToScoreModel forward, streaming lookahead mask, loss, and checkpoint loading."""
    torch = pytest.importorskip("torch")
    from engine.midi_to_score_model import MidiToScoreConfig, StreamingMidiToScoreModel

    cfg = MidiToScoreConfig.tiny_test()
    m = StreamingMidiToScoreModel(cfg)
    raw = _make_rubato_triplet_two_hand_notes()[:32]
    feats = extract_note_event_features(raw)
    x = torch.tensor(feats, dtype=torch.float32).unsqueeze(0)
    vm = torch.ones((1, len(raw)), dtype=torch.bool)

    # Zero-lookahead streaming & default lookahead both produce finite logits
    out0 = m(x, vm, lookahead_override=0)
    out8 = m(x, vm, lookahead_override=8)
    assert out0["subdiv_logits"].shape == (1, 32, 12)
    assert out8["voice_logits"].shape == (1, 32, 3)

    losses = m.compute_loss(
        x,
        vm,
        target_log_beat_dur=torch.full((1, 32), -0.6),
        target_subdiv=torch.zeros((1, 32), dtype=torch.long),
        target_dur=torch.full((1, 32), 6, dtype=torch.long),
        target_voice=torch.zeros((1, 32), dtype=torch.long),
        target_downbeat=torch.zeros((1, 32)),
        target_phrase_break=torch.zeros((1, 32)),
    )
    assert torch.isfinite(losses["loss"])
    losses["loss"].backward()

    # Save checkpoint & run through MidiToScoreTranscriber
    ckpt_p = tmp_path / "tiny_m2s.pt"
    torch.save({"config": cfg.to_dict(), "state_dict": m.state_dict()}, ckpt_p)
    res = transcribe_midi_events(raw, checkpoint_path=ckpt_p)
    assert res.used_neural is True
    assert len(res.all_notes) == len(raw)


def test_bug076_smart_score_button_callback_uses_summary_and_zero_crash(tmp_path: Path) -> None:
    """BUG-076: Clicking `btn_pr_smart_score` / `btn_midi_smart_score` uses `r.summary` cleanly with zero crash."""
    app = GessoStudioApp(tmp_path / "proj_bug076", enable_audio=False)
    try:
        phr = app.controller.graph.nodes(kind="phrase")[0]
        app.selected_node_id = phr.id
        with app.gesso.HeadlessSession(app.notebook, 1219, 686, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            for btn_id in ("btn_pr_smart_score", "btn_midi_smart_score"):
                handlers = [h for wid, h in app.notebook._click_handlers if wid == btn_id]
                assert handlers, f"Missing click handler for {btn_id}"
                before_n = len(app.controller.graph.nodes(kind="phrase"))
                handlers[0](app.notebook.ctx)
                assert len(app.controller.graph.nodes(kind="phrase")) >= before_n + 1
    finally:
        app.close()


def test_bug077_neural_reconstruction_preserves_monotonic_melody_and_barlines() -> None:
    """BUG-077: Hybrid PLL + trust-region phase & duration guards prevent collapsed chords and tempo drift."""
    from core.score_transcribe import NoteScorePrediction, reconstruct_score_notes

    raw_mel = [
        RawMidiNote(60, 0.00, 0.45, 90),
        RawMidiNote(62, 0.48, 0.22, 85),
        RawMidiNote(64, 0.72, 0.24, 92),
        RawMidiNote(65, 0.99, 0.48, 95),
        RawMidiNote(67, 1.50, 0.16, 88),
        RawMidiNote(65, 1.67, 0.16, 84),
        RawMidiNote(64, 1.84, 0.16, 82),
        RawMidiNote(62, 2.02, 0.95, 96),
    ]
    # Adversarial neural predictions: halved tempo (~65 BPM), all subdiv_12=0, chopped dur_class=1 (0.1667)
    bad_preds = [
        NoteScorePrediction(beat_dur_sec=0.92, subdiv_12=0, dur_class=1, voice_id=0)
        for _ in raw_mel
    ]
    res = reconstruct_score_notes(raw_mel, bad_preds, time_sig="4/4", used_neural=True, reference_bpm=120.0)
    beats = [n["start_beat"] for n in res.all_notes]
    # Strict monotonic advance: zero sequential notes collapsed onto the same beat!
    assert all(beats[i] < beats[i + 1] for i in range(len(beats) - 1)), beats
    # Final downbeat stays locked on beat 4.0 (zero barline drift) and keeps sustained duration >= 1.5 beats!
    assert abs(beats[-1] - 4.0) <= 0.10, beats
    assert res.all_notes[-1]["dur_beats"] >= 1.5, res.all_notes[-1]
