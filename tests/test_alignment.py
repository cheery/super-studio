"""Offline tests for `engine/training/alignment.py` (`specs/008-finnish-alignment-and-f0.md`)."""
from __future__ import annotations

import pytest

from engine.finnish import word_to_ipa
from engine.training.alignment import (
    FINNISH_IPA_VOCAB,
    SIL_TOKEN,
    CharSpan,
    PhonemeSpan,
    build_finnish_ipa_vocab,
    build_mms_subword_transcript,
    evaluate_alignment_quality,
    prepare_alignment_words,
    project_char_spans_to_ipa,
    summarize_alignment_records,
    validate_phoneme_timeline,
    word_to_ipa_units,
)


def _synth_char_spans(
    subwords: list[str],
    *,
    start_sec: float = 0.10,
    char_dur: float = 0.08,
    intra_gap: float = 0.01,
    word_gap: float = 0.12,
    score: float = 0.85,
) -> list[CharSpan]:
    spans: list[CharSpan] = []
    t = start_sec
    for sw_i, sw in enumerate(subwords):
        if sw_i > 0:
            t += word_gap
        for ch_i, ch in enumerate(sw):
            if ch_i > 0:
                t += intra_gap
            spans.append(CharSpan(char=ch, start_sec=t, end_sec=t + char_dur, score=score))
            t += char_dur
    return spans


def test_pos01_finnish_word_to_mms_chars_and_ipa_bijection() -> None:
    """Spec 008 POS-01 & ALN-1: exact orthography -> MMS_FA chars -> canonical IPA bijection."""
    cases = [
        ("tämä", ["tama"], [("t", "t", 0, 1), ("æ", "ä", 1, 2), ("m", "m", 2, 3), ("æ", "ä", 3, 4)]),
        ("jäässä", ["jaassa"], [("j", "j", 0, 1), ("æː", "ää", 1, 3), ("sː", "ss", 3, 5), ("æ", "ä", 5, 6)]),
        ("kangas", ["kangas"], [("k", "k", 0, 1), ("ɑ", "a", 1, 2), ("ŋː", "ng", 2, 4), ("ɑ", "a", 4, 5), ("s", "s", 5, 6)]),
        ("pankki", ["pankki"], [("p", "p", 0, 1), ("ɑ", "a", 1, 2), ("ŋ", "n", 2, 3), ("kː", "kk", 3, 5), ("i", "i", 5, 6)]),
    ]
    for word, exp_subwords, exp_units in cases:
        words = prepare_alignment_words(word)
        assert len(words) == 1
        assert build_mms_subword_transcript(words) == exp_subwords
        got = [(u.ipa, u.grapheme, u.char_start, u.char_end) for u in word_to_ipa_units(word)]
        assert got == exp_units
        assert "".join(u.ipa for u in word_to_ipa_units(word)) == word_to_ipa(word)

    # Apostrophe hiatus `vaa'an` -> two subwords under same word_idx
    vaaan = prepare_alignment_words("vaa'an")
    assert len(vaaan) == 1
    assert build_mms_subword_transcript(vaaan) == ["vaa", "an"]
    assert vaaan[0].ipa == word_to_ipa("vaa'an") == "ʋɑːɑn"

    # Multi-phoneme letters `x -> k+s`, `z -> t+s` and broad Finnish stress list
    taxi_units = word_to_ipa_units("taxi")
    assert [(u.ipa, u.sub_index, u.sub_count) for u in taxi_units] == [
        ("t", 0, 1),
        ("ɑ", 0, 1),
        ("k", 0, 2),
        ("s", 1, 2),
        ("i", 0, 1),
    ]
    assert "".join(u.ipa for u in taxi_units) == word_to_ipa("taxi") == "tɑksi"

    broad_words = [
        "yöhön",
        "katkarapukonsertto",
        "kuoriäyriäinen",
        "linja-auto",
        "pizza",
        "šokki",
        "cappuccino",
        "Åland",
        "sähköpalon",
        "räntää",
    ]
    vocab = build_finnish_ipa_vocab()
    for w in broad_words:
        units = word_to_ipa_units(w)
        assert "".join(u.ipa for u in units) == word_to_ipa(w)
        for u in units:
            assert u.ipa in vocab["token_to_id"]


def test_pos02_ctc_char_spans_to_contiguous_gap_free_ipa_timeline() -> None:
    """Spec 008 POS-02 & ALN-2: merged geminates/long vowels, `<sil>` pauses, gap-free `[0, dur]`."""
    words = prepare_alignment_words("kissa jäässä")
    mms_sw = build_mms_subword_transcript(words)
    assert mms_sw == ["kissa", "jaassa"]

    spans = _synth_char_spans(mms_sw, start_sec=0.15, char_dur=0.07, intra_gap=0.02, word_gap=0.16, score=0.82)
    duration_sec = 2.0

    phonemes, word_spans, raw_stats = project_char_spans_to_ipa(words, spans, duration_sec)
    validate_phoneme_timeline(phonemes, duration_sec)

    # Check IPA sequence including `<sil>` at start, inter-word pause, and end
    ipa_seq = [p.ipa for p in phonemes]
    assert ipa_seq == [SIL_TOKEN, "k", "i", "sː", "ɑ", SIL_TOKEN, "j", "æː", "sː", "æ", SIL_TOKEN]
    assert phonemes[0].start_sec == pytest.approx(0.0)
    assert phonemes[-1].end_sec == pytest.approx(duration_sec)

    # Contiguity check
    for a, b in zip(phonemes, phonemes[1:]):
        assert a.end_sec == pytest.approx(b.start_sec, abs=1e-6)
        assert a.end_sec > a.start_sec

    # Word spans aggregate cleanly
    assert len(word_spans) == 2
    assert word_spans[0].word == "kissa" and word_spans[0].ipa == "kisːɑ"
    assert word_spans[1].word == "jäässä" and word_spans[1].ipa == "jæːsːæ"
    assert word_spans[0].end_sec < word_spans[1].start_sec
    assert raw_stats["mean_score"] == pytest.approx(0.82, abs=1e-3)
    assert 0.4 < raw_stats["speech_coverage"] < 0.9


def test_pos02b_x_split_and_zero_width_recovery() -> None:
    """1-letter `x -> k+s` splits evenly and zero-width edge spans still yield strictly positive durations."""
    words = prepare_alignment_words("taxi")
    spans = [
        CharSpan("t", 0.0, 0.04, 0.9),
        CharSpan("a", 0.04, 0.08, 0.9),
        CharSpan("x", 0.08, 0.12, 0.9),
        CharSpan("i", 0.12, 0.12, 0.8),  # degenerate zero-width final char
    ]
    phonemes, _, _ = project_char_spans_to_ipa(words, spans, duration_sec=0.20)
    validate_phoneme_timeline(phonemes, 0.20)
    non_sil = [p for p in phonemes if p.ipa != SIL_TOKEN]
    assert [p.ipa for p in non_sil] == ["t", "ɑ", "k", "s", "i"]
    assert all(p.end_sec > p.start_sec for p in phonemes)


def test_pos02c_realistic_mms_fa_1frame_ctc_spikes_and_stretched_diphthong() -> None:
    """1-frame (20 ms) CTC spikes expand cleanly without false collapsed_ratio or mid-diphthong `<sil>`."""
    words = prepare_alignment_words("ei kissa")
    # Realistic 20 ms spikes with a 141 ms stretched diphthong `e -> i` and 40 ms connected inter-word gap
    spans = [
        CharSpan("e", 0.50, 0.52, 0.98),
        CharSpan("i", 0.661, 0.681, 0.97),  # 141 ms intra-word blank gap -> should NOT insert `<sil>`
        CharSpan("k", 0.721, 0.741, 0.96),  # 40 ms inter-word gap (< 80 ms) -> connected speech, no `<sil>`
        CharSpan("i", 0.80, 0.82, 0.99),
        CharSpan("s", 0.88, 0.90, 0.99),
        CharSpan("s", 1.00, 1.02, 0.99),
        CharSpan("a", 1.08, 1.10, 0.95),
    ]
    phonemes, _, raw_stats = project_char_spans_to_ipa(words, spans, duration_sec=1.50, frame_sec=0.02)
    validate_phoneme_timeline(phonemes, 1.50)
    assert [p.ipa for p in phonemes] == [SIL_TOKEN, "e", "i", "k", "i", "sː", "ɑ", SIL_TOKEN]
    assert raw_stats["collapsed_ratio"] == 0.0


def test_pos03_quality_control_pass_reject_and_summary() -> None:
    """Spec 008 POS-03 & ALN-3: non-destructive QC pass/reject + aggregate summary."""
    words = prepare_alignment_words("kissa jäässä")
    spans = _synth_char_spans(build_mms_subword_transcript(words), score=0.78)
    phonemes, word_spans, raw_stats = project_char_spans_to_ipa(words, spans, duration_sec=2.0)

    good_f0 = [0.0] * 40 + [185.0, 190.0, 195.0, 200.0, 210.0] * 24 + [0.0] * 40
    q_ok = evaluate_alignment_quality(raw_stats=raw_stats, word_spans=word_spans, f0_hz=good_f0)
    assert q_ok.ok is True
    assert q_ok.reject_reasons == ()
    assert 185.0 <= q_ok.median_f0_hz <= 205.0

    # Bad alignment score + silent F0
    q_bad = evaluate_alignment_quality(
        raw_stats={"mean_score": 0.14, "speech_coverage": 0.10, "collapsed_ratio": 0.65},
        word_spans=word_spans,
        f0_hz=[0.0] * 100,
    )
    assert q_bad.ok is False
    assert set(q_bad.reject_reasons) == {
        "low_align_score",
        "low_speech_coverage",
        "high_collapsed_ratio",
        "low_voiced_ratio",
    }

    summary = summarize_alignment_records(
        [
            {"duration_sec": 2.0, "source": "common_voice", "quality": q_ok.to_dict(), "phonemes": [p.to_dict() for p in phonemes]},
            {"duration_sec": 3.0, "source": "css10", "quality": q_bad.to_dict(), "phonemes": []},
        ]
    )
    assert summary["total_clips"] == 2
    assert summary["ok_clips"] == 1
    assert summary["rejected_clips"] == 1
    assert summary["pass_rate"] == pytest.approx(0.5)
    assert summary["reject_reasons"]["low_align_score"] == 1
    assert summary["phoneme_histogram"]["sː"] == 2


def test_neg01_and_neg02_invalid_inputs_and_timeline_guards() -> None:
    """Spec 008 NEG-01 & NEG-02: reject empty text, span mismatch, gaps, and unknown IPA symbols."""
    assert prepare_alignment_words("[Chorus] !!! 123") == []

    words = prepare_alignment_words("kissa")
    with pytest.raises(ValueError, match="mismatch"):
        project_char_spans_to_ipa(words, [CharSpan("k", 0.0, 0.1, 0.9)], duration_sec=1.0)
    with pytest.raises(ValueError, match="duration_sec"):
        project_char_spans_to_ipa(words, _synth_char_spans(["kissa"]), duration_sec=0.0)

    # Gap guard
    with pytest.raises(ValueError, match="gap/overlap"):
        validate_phoneme_timeline(
            [
                PhonemeSpan("k", "k", 0.0, 0.4, 0.9, 0, 0),
                PhonemeSpan("ɑ", "a", 0.5, 1.0, 0.9, 0, 0),
            ],
            duration_sec=1.0,
        )

    # Unknown vocab symbol guard
    with pytest.raises(ValueError, match="unknown IPA token"):
        validate_phoneme_timeline([PhonemeSpan("θ", "th", 0.0, 1.0, 0.9, 0, 0)], duration_sec=1.0)
    assert "θ" not in FINNISH_IPA_VOCAB
