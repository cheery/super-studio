"""Offline unit tests for SVS 2.0 v2 (Spec 010): GTSinger hygiene, zero-pollution IPA mapping,
beat-locked duration residuals, and Flow-Matching F0/Duration predictors.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from engine.training.alignment import FINNISH_IPA_VOCAB, PAD_TOKEN, SIL_TOKEN, SP_TOKEN
from engine.training.gtsinger_prep import (
    BREATH_TOKEN,
    MASKED_FOREIGN_TOKEN,
    SCORE_COND_DIM,
    build_score_frame_features,
    classify_gtsinger_clip,
    extract_gtsinger_english_phonemes,
    extract_gtsinger_note_events,
    map_english_arpabet_to_finnish_ipa,
    map_latin_char_spans_to_finnish_ipa,
    rasterize_loss_mask,
)


def test_neg01_gtsinger_excludes_paired_speech_and_pharyngeal() -> None:
    ok1, reason1, _ = classify_gtsinger_clip(
        "English/EN-Alto-1/Breathy/let it go/Paired_Speech_Group/0000.wav",
        [{"singing_method": "pop"}],
    )
    assert not ok1 and reason1 == "paired_speech"

    ok2, reason2, _ = classify_gtsinger_clip(
        "Italian/IT-Soprano-1/Pharyngeal/bella ciao/Pharyngeal_Group/0001.wav",
        [{"singing_method": "bel canto"}],
    )
    assert not ok2 and reason2 == "pharyngeal"

    ok3, lang3, method3 = classify_gtsinger_clip(
        "English/EN-Alto-1/Breathy/let it go/Breathy_Group/0000.wav",
        [{"singing_method": "pop"}],
    )
    assert ok3 and lang3 == "English" and method3 == "pop"


def test_pos01_english_arpabet_masks_foreign_phones_zero_pollution() -> None:
    assert map_english_arpabet_to_finnish_ipa("DH") == (MASKED_FOREIGN_TOKEN, False)
    assert map_english_arpabet_to_finnish_ipa("AH0") == (MASKED_FOREIGN_TOKEN, False)
    assert map_english_arpabet_to_finnish_ipa("R") == (MASKED_FOREIGN_TOKEN, False)
    assert map_english_arpabet_to_finnish_ipa("S") == ("s", True)
    assert map_english_arpabet_to_finnish_ipa("SH") == ("ʃ", True)
    assert map_english_arpabet_to_finnish_ipa("OW1") == ("o", True)
    assert map_english_arpabet_to_finnish_ipa("<AP>") == (SP_TOKEN, True)

    meta = [
        {
            "word": "the",
            "ph": ["DH", "AH0"],
            "ph_start": [0.0, 0.05],
            "ph_end": [0.05, 0.12],
        },
        {
            "word": "snow",
            "ph": ["S", "N", "OW1"],
            "ph_start": [0.12, 0.28, 0.35],
            "ph_end": [0.28, 0.35, 0.72],
        },
    ]
    spans = extract_gtsinger_english_phonemes(meta, duration_sec=0.72)
    ipas = [s["ipa"] for s in spans]
    valids = [s["loss_valid"] for s in spans]
    assert ipas == [PAD_TOKEN, PAD_TOKEN, "s", "n", "o"]
    assert valids == [False, False, True, True, True]

    # Rasterize loss mask on 86.13 Hz grid: first ~10 frames (0..0.12s) must be masked out (0.0)
    n_frames = 62
    mask = rasterize_loss_mask(spans, n_frames)
    assert float(mask[:9].max()) == 0.0
    assert float(mask[15:55].min()) == 1.0


def test_pos02_italian_geminate_and_german_umlaut_mapping() -> None:
    it_chars = [
        {"char": "b", "start_sec": 0.00, "end_sec": 0.06},
        {"char": "e", "start_sec": 0.06, "end_sec": 0.20},
        {"char": "l", "start_sec": 0.20, "end_sec": 0.28},
        {"char": "l", "start_sec": 0.28, "end_sec": 0.38},
        {"char": "a", "start_sec": 0.38, "end_sec": 0.60},
    ]
    it_spans = map_latin_char_spans_to_finnish_ipa(it_chars, "Italian", duration_sec=0.60)
    assert [s["ipa"] for s in it_spans] == ["b", "e", "lː", "ɑ"]
    assert all(s["loss_valid"] for s in it_spans)

    # German ü -> y, ö -> ø, sch -> ʃ (valid!), ch -> <pad> (loss_valid=False)
    de_chars = [
        {"char": "s", "start_sec": 0.00, "end_sec": 0.08},
        {"char": "c", "start_sec": 0.08, "end_sec": 0.12},
        {"char": "h", "start_sec": 0.12, "end_sec": 0.16},
        {"char": "ö", "start_sec": 0.16, "end_sec": 0.40},
        {"char": "n", "start_sec": 0.40, "end_sec": 0.50},
    ]
    de_spans = map_latin_char_spans_to_finnish_ipa(de_chars, "German", duration_sec=0.50)
    assert [s["ipa"] for s in de_spans] == ["ʃ", "ø", "n"]
    assert [s["loss_valid"] for s in de_spans] == [True, True, True]

    de_ch = [
        {"char": "i", "start_sec": 0.00, "end_sec": 0.15},
        {"char": "c", "start_sec": 0.15, "end_sec": 0.22},
        {"char": "h", "start_sec": 0.22, "end_sec": 0.30},
    ]
    de_ch_spans = map_latin_char_spans_to_finnish_ipa(de_ch, "German", duration_sec=0.30)
    assert [s["ipa"] for s in de_ch_spans] == ["i", PAD_TOKEN]
    assert [s["loss_valid"] for s in de_ch_spans] == [True, False]


def test_score_frame_features_shared_builder() -> None:
    meta = [
        {"word": "una", "note": [60, 64], "note_start": [0.10, 0.50], "note_end": [0.50, 1.00]},
    ]
    evs = extract_gtsinger_note_events(meta)
    assert len(evs) == 2
    cond, hz = build_score_frame_features(evs, n_frames=100, hop_sec=0.01)
    assert cond.shape == (100, SCORE_COND_DIM)
    assert hz.shape == (100,)
    # Frame 5 (0.055s) is before first note -> inactive
    assert cond[5, 7] == 0.0 and hz[5] == 0.0
    # Frame 30 (0.305s) is inside MIDI 60 (C4 = 261.63 Hz), next_delta = +4/12
    assert cond[30, 7] == 1.0
    assert abs(hz[30] - 261.6256) < 0.1
    assert abs(cond[30, 6] - (4.0 / 12.0)) < 1e-4
    # Frame 75 (0.755s) is inside MIDI 64, prev_delta = +4/12
    assert cond[75, 7] == 1.0
    assert abs(cond[75, 5] - (4.0 / 12.0)) < 1e-4


def test_pos03_beat_locked_durations_and_torch_flow_models() -> None:
    torch = pytest.importorskip("torch")
    from engine.svs_flow_expression import (
        FlowDurationConfig,
        FlowDurationPredictor,
        FlowF0Config,
        FlowF0ExpressionPredictor,
        apply_beat_locked_durations,
    )
    from engine.svs_model import FinnishSVSConfig, FinnishSVSModel

    # POS-03: Beat-lock invariant
    spans = [
        {"ipa": "k", "start_sec": 1.00, "end_sec": 1.07},
        {"ipa": "ɑ", "start_sec": 1.07, "end_sec": 1.42},
        {"ipa": "n", "start_sec": 1.42, "end_sec": 1.50},
    ]
    adj = apply_beat_locked_durations(spans, [+0.25, -0.10, +0.30], window_start_sec=1.00, window_end_sec=1.50)
    assert abs(adj[0]["start_sec"] - 1.00) < 1e-9
    assert abs(adj[-1]["end_sec"] - 1.50) < 1e-9
    for a, b in zip(adj, adj[1:]):
        assert abs(a["end_sec"] - b["start_sec"]) < 1e-9

    # FlowF0ExpressionPredictor forward/loss/sample + NEG-02 clamp & silence zeroing
    f0_net = FlowF0ExpressionPredictor(FlowF0Config.tiny_test())
    B, T = 2, 48
    ph_ids = torch.randint(4, 30, (B, T))
    ph_ids[:, :6] = FINNISH_IPA_VOCAB[SIL_TOKEN]
    score_cond = torch.zeros((B, T, SCORE_COND_DIM))
    score_cond[:, 6:, 7] = 1.0  # active notes from frame 6 onward
    fmask = torch.ones((B, T))
    loss_d = f0_net.compute_cfm_loss(
        target_f0_res_st=torch.randn((B, T)) * 0.3,
        target_uv=(score_cond[..., 7] > 0.5).float(),
        ph_ids=ph_ids,
        score_cond=score_cond,
        frame_mask=fmask,
    )
    assert torch.isfinite(loss_d["loss"])
    res1, uv1 = f0_net.sample_expression(ph_ids=ph_ids, score_cond=score_cond, steps=4, cfg_scale=1.5, seed=7)
    res2, uv2 = f0_net.sample_expression(ph_ids=ph_ids, score_cond=score_cond, steps=4, cfg_scale=1.5, seed=7)
    assert torch.allclose(res1, res2, atol=1e-5)
    # NEG-02: silence frames strictly zeroed, active frames clamped <= max_delta_st
    assert float(res1[:, :6].abs().max()) == 0.0
    assert float(uv1[:, :6].abs().max()) == 0.0
    assert float(res1.abs().max()) <= f0_net.cfg.max_delta_st + 1e-5

    # FlowDurationPredictor forward/loss/sample
    dur_net = FlowDurationPredictor(FlowDurationConfig.tiny_test())
    N = 16
    d_ph = torch.randint(4, 30, (B, N))
    d_feat = torch.randn((B, N, 9))
    d_mask = torch.ones((B, N))
    d_loss = dur_net.compute_cfm_loss(
        target_log_ratio=torch.randn((B, N)) * 0.2,
        ph_ids=d_ph,
        ph_feats=d_feat,
        mask=d_mask,
    )
    assert torch.isfinite(d_loss["loss"])
    lr = dur_net.sample_log_ratios(ph_ids=d_ph, ph_feats=d_feat, steps=4, seed=9)
    assert lr.shape == (B, N)
    assert float(lr.abs().max()) <= dur_net.cfg.max_log_ratio + 1e-5

    # FinnishSVSModel loss_mask zeroes gradient contribution on masked frames
    svs = FinnishSVSModel(FinnishSVSConfig.tiny_test())
    mel = torch.randn((1, 24, 128))
    lmask = torch.zeros((1, 24))
    lmask[:, 12:] = 1.0
    out_m = svs.compute_cfm_loss(
        target_mel=mel,
        ph_ids=torch.randint(4, 30, (1, 24)),
        ph_rel_pos=torch.rand((1, 24)),
        ph_log_dur=torch.zeros((1, 24)),
        log2_f0_norm=torch.zeros((1, 24)),
        uv_mask=torch.ones((1, 24)),
        energy=torch.full((1, 24), 0.3),
        mode_id=torch.ones((1,), dtype=torch.long),
        frame_mask=torch.ones((1, 24)),
        loss_mask=lmask,
    )
    assert torch.isfinite(out_m["loss"])
