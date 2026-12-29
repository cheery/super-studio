"""Offline unit tests for `WRK-102` / `SPEC-093`: Finnish SVS zero-retrain inference clarity upgrades."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from engine.protocol import RenderRequest
from engine.svs_engine import FinnishSVSEngine
from engine.svs_planner import (
    SVS_HOP_SEC,
    compute_svs_active_window,
    damp_flow_f0_residual,
    plan_phrase_frames,
    plan_svs_chunks,
)
from engine.training.alignment import FINNISH_IPA_VOCAB, SIL_TOKEN


def test_pos01_crisp_auto_default_and_explicit_flow_override_plus_damping(tmp_path: Path) -> None:
    """POS-01: `auto` defaults to crisp `humanize=0.35`, explicit `flow` still resolves, and fast flow residuals damp."""
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (models_dir / "finnish_svs_v3.pt").write_bytes(b"stub-svs")
    (models_dir / "finnish_svs_flow_expr_v2.pt").write_bytes(b"stub-flow")

    eng = FinnishSVSEngine(search_roots=[models_dir], persistent=False)
    base_notes = (
        {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 60, "velocity": 96},
        {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 62, "velocity": 96},
    )

    # 1. Default (`params={}` / `auto`) -> crisp humanize=0.35, vibrato=10c, portamento=0.030
    req_auto = RenderRequest(
        phrase_notes=base_notes,
        length_bars=1.0,
        bpm=120.0,
        key="C major",
        voice_name="SVS",
        voice_role="vocal",
        caption="",
        model_ref="finnish_svs_v3",
        lyrics_text="Kylmä",
        language="fi",
        seed=42,
        params={},
    )
    job_auto, _, _ = eng.build_worker_job(req_auto, output_path=tmp_path / "a.wav", duration_sec=2.0)
    assert job_auto["expression_mode"] == "humanize"
    assert job_auto["humanize"] == pytest.approx(0.35)
    assert job_auto["vibrato_depth_cents"] == pytest.approx(10.0)
    assert job_auto["portamento_sec"] == pytest.approx(0.030)
    assert job_auto["expression_checkpoint_path"] is None

    # 2. Explicit `expression_mode="flow"` still resolves `finnish_svs_flow_expr_v2` cleanly
    req_flow = RenderRequest(
        phrase_notes=base_notes,
        length_bars=1.0,
        bpm=120.0,
        key="C major",
        voice_name="SVS",
        voice_role="vocal",
        caption="",
        model_ref="finnish_svs_v3",
        lyrics_text="Kylmä",
        language="fi",
        seed=42,
        params={"expression_mode": "flow"},
    )
    job_flow, _, _ = eng.build_worker_job(req_flow, output_path=tmp_path / "b.wav", duration_sec=2.0)
    assert job_flow["expression_mode"] == "flow"
    assert job_flow["expression_checkpoint_path"] == str((models_dir / "finnish_svs_flow_expr_v2.pt").resolve())

    # 3. `damp_flow_f0_residual` attenuates fast (< 240 ms) notes and clamps > 1.25 st spikes
    n_fr = 100
    raw_res = np.full(n_fr, 2.5, dtype=np.float32)  # huge 2.5-semitone spike
    fast_and_slow = [
        {"start_sec": 0.0, "end_sec": 0.14, "pitch": 60},  # 140 ms -> 0.25x scale -> 0.625 st
        {"start_sec": 0.40, "end_sec": 1.00, "pitch": 62},  # 600 ms -> 1.0x scale, clamped to 1.25 st
    ]
    damped = damp_flow_f0_residual(raw_res, fast_and_slow, n_fr, hop_sec=SVS_HOP_SEC)
    f_fast = int(round(0.06 / SVS_HOP_SEC))
    f_slow = int(round(0.70 / SVS_HOP_SEC))
    assert float(damped[f_fast]) == pytest.approx(0.625, abs=0.02)
    assert float(damped[f_slow]) == pytest.approx(1.25, abs=1e-4)


def test_pos02_and_neg01_empty_tail_active_window() -> None:
    """POS-02 + NEG-01: Empty trailing bars trim cleanly to `last_end + 0.55 s`; empty/short tails stay untouched."""
    notes_5s = [
        {"start_sec": 0.0, "end_sec": 2.5, "pitch": 60},
        {"start_sec": 2.5, "end_sec": 5.0, "pitch": 62},
    ]
    act, trimmed = compute_svs_active_window(notes_5s, 12.0)
    assert trimmed is True
    assert act == pytest.approx(5.55, abs=1e-3)

    # No wasted tail (only 0.30 s left past active window < 0.40 s min saving) -> untouched
    act2, trimmed2 = compute_svs_active_window(notes_5s, 5.80)
    assert trimmed2 is False
    assert act2 == pytest.approx(5.80, abs=1e-3)

    # NEG-01: empty notes fail safely without crashing
    act_e, trim_e = compute_svs_active_window([], 4.0)
    assert trim_e is False
    assert act_e == pytest.approx(4.0)


def test_pos03_and_neg01_breath_gap_chunking_preserves_alignment() -> None:
    """POS-03 + NEG-01: 20 s 4-clause Finnish phrase splits cleanly at word-boundary rests into `<= 10.5 s` chunks."""
    # 4 clauses x 8 syllables = 32 notes across 19.55 s with 1.0 s breath gaps between clauses
    clauses = [
        ("Kylmä tuuli metsän taa soi", 0.0),
        ("talvi peittää vanhan maan nyt", 5.0),
        ("tähdet loistaa yli yön tään", 10.0),
        ("sydän kuulee kaukaa äänen", 15.0),
    ]
    notes: list[dict[str, float | int]] = []
    for text_c, base_t in clauses:
        # 8 notes per clause (0.5 s each = 4.0 s active, followed by 1.0 s rest!)
        for k in range(8):
            notes.append({
                "start_sec": round(base_t + k * 0.5, 4),
                "end_sec": round(base_t + (k + 1) * 0.5, 4),
                "pitch": 60 + (k % 5),
                "velocity": 0.85,
            })
    full_lyrics = ", ".join(c[0] for c in clauses)
    chunks = plan_svs_chunks(notes, full_lyrics, active_duration_sec=19.55, bpm=120.0)

    assert len(chunks) >= 2
    assert all(ch.duration_sec <= 10.5 for ch in chunks)
    # Every single note preserved exactly once with zero overlap between chunks!
    assert sum(len(ch.notes_local) for ch in chunks) == len(notes)
    for idx in range(len(chunks) - 1):
        assert chunks[idx].end_sec <= chunks[idx + 1].start_sec + 1e-4
    # Every chunk plans cleanly with zero syllable overflow warnings!
    for ch in chunks:
        pl = plan_phrase_frames(ch.notes_local, ch.lyrics_text, ch.duration_sec, bpm=120.0, humanize=0.35)
        assert not any("overflow" in w.lower() for w in pl.warnings), (ch.lyrics_text, pl.warnings)
        assert pl.n_frames > 0

    # NEG-01: Unbroken 14.0 s legato wall with 0.0 s gaps never slices mid-note
    wall_notes = [{"start_sec": i * 0.5, "end_sec": (i + 1) * 0.5, "pitch": 60, "velocity": 0.8} for i in range(28)]
    wall_chunks = plan_svs_chunks(wall_notes, " ".join(["laa"] * 28), active_duration_sec=14.0)
    assert len(wall_chunks) == 1
    assert len(wall_chunks[0].notes_local) == 28


def test_pos04_fast_note_word_boundary_guard_preserves_short_syllables() -> None:
    """POS-04: Normal 0.5 s touching joins keep `<sil>` glottal onset; fast 0.18 s joins skip carving."""
    sil_id = FINNISH_IPA_VOCAB[SIL_TOKEN]

    # Normal 0.5 s touching notes: "ja esteet" MUST still carve a crisp `<sil>` between "ja" and "es"
    notes_slow = [
        {"start_sec": 0.0, "end_sec": 0.5, "pitch": 60, "velocity": 0.85},
        {"start_sec": 0.5, "end_sec": 1.0, "pitch": 62, "velocity": 0.85},
        {"start_sec": 1.0, "end_sec": 1.5, "pitch": 64, "velocity": 0.85},
    ]
    pl_slow = plan_phrase_frames(notes_slow, "ja esteet", duration_sec=2.0, humanize=0.0)
    mid_slow = pl_slow.ph_ids[int(0.35 / SVS_HOP_SEC) : int(0.65 / SVS_HOP_SEC)]
    assert int(np.sum(mid_slow == sil_id)) >= 4

    # Fast 0.18 s touching notes: "ja esteet" MUST NOT carve 90 ms `<sil>` out of 180 ms syllable!
    notes_fast = [
        {"start_sec": 0.0, "end_sec": 0.18, "pitch": 60, "velocity": 0.85},
        {"start_sec": 0.18, "end_sec": 0.36, "pitch": 62, "velocity": 0.85},
        {"start_sec": 0.36, "end_sec": 0.54, "pitch": 64, "velocity": 0.85},
    ]
    pl_fast = plan_phrase_frames(notes_fast, "ja esteet", duration_sec=0.80, humanize=0.0)
    mid_fast = pl_fast.ph_ids[int(0.05 / SVS_HOP_SEC) : int(0.50 / SVS_HOP_SEC)]
    assert int(np.sum(mid_fast == sil_id)) == 0
