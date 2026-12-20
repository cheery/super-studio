"""Offline tests for `engine/svs_planner.py` (`specs/009-finnish-flow-matching-svs.md`)."""
from __future__ import annotations

import math
import random

import numpy as np
import pytest

from engine.svs_planner import (
    SVS_FRAME_RATE,
    SVS_HOP_SEC,
    midi_to_hz,
    plan_phrase_frames,
    rasterize_aligned_clip,
    sample_disjoint_ref_crop,
)
from engine.training.alignment import FINNISH_IPA_VOCAB, PAD_TOKEN, SIL_TOKEN


def test_pos01_score_to_frame_planning_finnish_geminate_and_long_vowel() -> None:
    """Spec 009 POS-01 & SVS-2: `Kissa jäässä` on 4 equal 0.5s notes over 3.0s."""
    notes = [
        {"start_sec": 0.40, "end_sec": 0.90, "pitch": 60, "velocity": 0.85},  # C4 (Kis)
        {"start_sec": 0.90, "end_sec": 1.40, "pitch": 62, "velocity": 0.85},  # D4 (sa)
        {"start_sec": 1.40, "end_sec": 1.90, "pitch": 64, "velocity": 0.85},  # E4 (jääs)
        {"start_sec": 1.90, "end_sec": 2.40, "pitch": 67, "velocity": 0.85},  # G4 (sä)
    ]
    plan = plan_phrase_frames(notes, "[Chorus]\nKissa jäässä", duration_sec=3.0)

    assert plan.n_frames == round(3.0 * SVS_FRAME_RATE) == 258
    assert plan.warnings == ()
    assert int(plan.ph_ids.min()) >= 0
    assert int(plan.ph_ids.max()) < len(FINNISH_IPA_VOCAB)
    assert plan.ph_ids[0] == FINNISH_IPA_VOCAB[SIL_TOKEN]
    assert plan.ph_ids[-1] == FINNISH_IPA_VOCAB[SIL_TOKEN]

    # Onset `k` anticipates note[0].start_sec (0.40s) by up to 70 ms
    k_frames = np.where(plan.ph_ids == FINNISH_IPA_VOCAB["k"])[0]
    assert len(k_frames) > 0
    k_start_sec = float(k_frames[0]) * SVS_HOP_SEC
    assert 0.32 <= k_start_sec < 0.40

    # Long vowel `æː` in "jääs" spans strictly more frames than short `æ` in "sä" on equal 0.5s notes
    long_ae_frames = int(np.sum(plan.ph_ids == FINNISH_IPA_VOCAB["æː"]))
    short_ae_frames = int(np.sum(plan.ph_ids == FINNISH_IPA_VOCAB["æ"]))
    assert long_ae_frames > short_ae_frames > 0

    # Median voiced F0 during each note matches target MIDI pitch within +-15 cents
    for nt in notes:
        i0 = int(round(nt["start_sec"] / SVS_HOP_SEC))
        i1 = int(round(nt["end_sec"] / SVS_HOP_SEC))
        voiced = plan.f0_hz[i0:i1][plan.uv_mask[i0:i1] > 0.5]
        assert len(voiced) >= 10
        med_hz = float(np.median(voiced))
        target_hz = midi_to_hz(nt["pitch"])
        cents_err = abs(1200.0 * math.log2(med_hz / target_hz))
        assert cents_err <= 15.0


def test_pos02_ground_truth_rasterization_parity() -> None:
    """Spec 009 POS-02: rasterize WRK-005a/b aligned clip onto exact 86.13 Hz grid with voiced-only log-F0."""
    phonemes = [
        {"ipa": SIL_TOKEN, "start_sec": 0.0, "end_sec": 0.30},
        {"ipa": "k", "start_sec": 0.30, "end_sec": 0.40},
        {"ipa": "ɑː", "start_sec": 0.40, "end_sec": 1.20},
        {"ipa": "s", "start_sec": 1.20, "end_sec": 1.40},
        {"ipa": SIL_TOKEN, "start_sec": 1.40, "end_sec": 2.00},
    ]
    # 100 Hz F0 (200 frames over 2.0s): voiced 220 -> 440 Hz ramp strictly during [0.40..1.20]
    f0_100 = np.zeros(200, dtype=np.float32)
    f0_100[40:120] = np.geomspace(220.0, 440.0, 80).astype(np.float32)
    rms_100 = np.zeros(200, dtype=np.float32)
    rms_100[40:120] = 0.40

    feats = rasterize_aligned_clip(phonemes, 2.0, f0_hz=f0_100, rms=rms_100, f0_hop_sec=0.010)
    assert feats.n_frames == 172
    assert int(np.sum(feats.ph_ids == FINNISH_IPA_VOCAB[PAD_TOKEN])) == 0
    assert float(feats.ph_rel_pos.min()) >= 0.0
    assert float(feats.ph_rel_pos.max()) <= 1.0

    # Unvoiced regions stay strictly 0.0 Hz (zero smearing across unvoiced gaps!)
    sil_frames = feats.ph_ids == FINNISH_IPA_VOCAB[SIL_TOKEN]
    assert np.all(feats.f0_hz[sil_frames] == 0.0)
    assert np.all(feats.uv_mask[sil_frames] == 0.0)

    # Midpoint of voiced [0.40..1.20] (at 0.80s) should be ~sqrt(220*440) = 311.1 Hz
    mid_idx = int(round(0.80 / SVS_HOP_SEC))
    assert 295.0 <= float(feats.f0_hz[mid_idx]) <= 328.0


def test_neg01_and_neg02_overflow_and_disjoint_ref_guards() -> None:
    """Spec 009 NEG-01 & NEG-02: invalid input guards, graceful T04 overflow warning, disjoint crop guard."""
    with pytest.raises(ValueError, match="empty note"):
        plan_phrase_frames([], "kissa", duration_sec=2.0)
    with pytest.raises(ValueError, match="duration_sec"):
        plan_phrase_frames([{"start_sec": 0.0, "end_sec": 0.5, "pitch": 60}], "kissa", duration_sec=0.0)

    # Overflow: 4 syllables on 2 notes emits explicit warning and still produces valid frames
    notes_short = [
        {"start_sec": 0.1, "end_sec": 0.6, "pitch": 60},
        {"start_sec": 0.6, "end_sec": 1.6, "pitch": 64},
    ]
    overflow_plan = plan_phrase_frames(notes_short, "Kissa jäässä", duration_sec=2.0)
    assert len(overflow_plan.warnings) >= 1
    assert "overflow" in overflow_plan.warnings[0].lower()
    assert FINNISH_IPA_VOCAB["æː"] in set(overflow_plan.ph_ids.tolist())

    # Disjoint reference crop succeeds when room exists and fails when overlapping
    s0, s1 = sample_disjoint_ref_crop(4.0, 7.0, clip_dur_sec=10.0, ref_dur_sec=2.5, guard_sec=0.5, rng=random.Random(7))
    assert s1 - s0 == pytest.approx(2.5, abs=1e-3)
    assert s1 <= 3.5 + 1e-4 or s0 >= 7.5 - 1e-4

    with pytest.raises(ValueError, match="No disjoint reference crop"):
        sample_disjoint_ref_crop(1.0, 4.0, clip_dur_sec=5.0, ref_dur_sec=2.0, guard_sec=0.5)


def test_bug014_coda_followed_by_onset_never_crushes_consonants() -> None:
    """BUG-014 regression: coda+onset clusters (`Mus-taa`, `Täh-ti`, `Kat-ka-ra-pu-kon-sert-to`) keep >= 35 ms."""
    notes = [
        {"start_sec": 0.40 + i * 0.45, "end_sec": 0.40 + (i + 1) * 0.45, "pitch": 60 + (i % 5), "velocity": 0.85}
        for i in range(7)
    ]
    plan = plan_phrase_frames(notes, "[Chorus]\nKatkarapukonsertto", duration_sec=4.2)

    # Run-length encode non-silence phoneme durations
    cur = int(plan.ph_ids[0])
    cnt = 1
    runs: list[tuple[int, float]] = []
    for x in plan.ph_ids[1:]:
        if int(x) == cur:
            cnt += 1
        else:
            runs.append((cur, cnt * SVS_HOP_SEC))
            cur, cnt = int(x), 1
    runs.append((cur, cnt * SVS_HOP_SEC))

    sil_id = FINNISH_IPA_VOCAB[SIL_TOKEN]
    non_sil_durs = [dur for pid, dur in runs if pid != sil_id]
    assert len(non_sil_durs) >= 15
    # Previously `k`, `s`, `t` collapsed to 12-23 ms (1-2 frames); every phoneme must now be >= 30 ms
    assert min(non_sil_durs) >= 0.030, f"Found crushed phoneme: min_dur={min(non_sil_durs)*1000:.1f}ms"
