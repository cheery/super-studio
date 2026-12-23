"""Tests for `WRK-050` / `SPEC-048`: Finnish SVS Prosody, Glottal Vowel Onsets & Quantity Weighting."""
from __future__ import annotations

from pathlib import Path
import sys

import numpy as np

from engine.finnish import (
    align_lyrics_to_notes,
    analyze_finnish_prosody,
    extract_lyric_word_tokens,
    extract_lyric_words,
)
from engine.svs_planner import SVS_HOP_SEC, plan_phrase_frames
from engine.training.alignment import FINNISH_IPA_VOCAB, SIL_TOKEN


def _import_gesso():
    for candidate in (Path("/home/henri/gesso/python"), Path.home() / "gesso" / "python"):
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
            break
    import gesso  # type: ignore

    return gesso


def _rle_phonemes(ph_ids: np.ndarray) -> list[tuple[int, int, int]]:
    """Return `[(ph_id, start_frame, count_frames), ...]`."""
    out: list[tuple[int, int, int]] = []
    cur = int(ph_ids[0])
    start = 0
    cnt = 1
    for i in range(1, len(ph_ids)):
        val = int(ph_ids[i])
        if val == cur:
            cnt += 1
        else:
            out.append((cur, start, cnt))
            cur = val
            start = i
            cnt = 1
    out.append((cur, start, cnt))
    return out


def test_spec048_pos01_legato_vowel_initial_word_boundary_glottal_onset() -> None:
    """POS-01: Touching legato joins before vowel-initial words (`ja esteet`, `kun aamu`, `vaa'an`) insert crisp `<sil>` glottal reset even at `humanize=0.0` (`flow` mode)."""
    sil_id = FINNISH_IPA_VOCAB[SIL_TOKEN]

    # 1) "ja esteet" (`ja` + `es` + `teet`) on touching 0.5s notes in `flow` mode (`humanize=0.0`)
    notes_3 = [
        {"start_sec": 0.40, "end_sec": 0.90, "pitch": 60, "velocity": 0.85},  # ja
        {"start_sec": 0.90, "end_sec": 1.40, "pitch": 64, "velocity": 0.85},  # es
        {"start_sec": 1.40, "end_sec": 1.90, "pitch": 67, "velocity": 0.85},  # teet
    ]
    plan_je = plan_phrase_frames(notes_3, "ja esteet", duration_sec=2.4, humanize=0.0)
    runs_je = _rle_phonemes(plan_je.ph_ids)
    # Locate `<sil>` strictly between `ɑ` (ja) and `e` (es) around 0.85..0.95s
    a_id, e_id = FINNISH_IPA_VOCAB["ɑ"], FINNISH_IPA_VOCAB["e"]
    internal_sil = [
        (st, cnt)
        for idx, (pid, st, cnt) in enumerate(runs_je)
        if pid == sil_id and 0 < idx < len(runs_je) - 1 and runs_je[idx - 1][0] == a_id and runs_je[idx + 1][0] == e_id
    ]
    assert len(internal_sil) == 1, f"Expected glottal <sil> between ja|es, got runs={runs_je}"
    sil_st, sil_cnt = internal_sil[0]
    assert 6 <= sil_cnt <= 9, f"Expected 6-9 frames (~70-105ms) clean glottal reset, got {sil_cnt} frames"
    assert np.all(plan_je.uv_mask[sil_st : sil_st + sil_cnt] == 0.0)
    assert np.all(plan_je.f0_hz[sil_st : sil_st + sil_cnt] == 0.0)

    # 2) "kun aamu" (`kun` + `aa` + `mu`) — voiced nasal coda `n` before vowel-initial `aamu`
    plan_ka = plan_phrase_frames(notes_3, "kun aamu", duration_sec=2.4, humanize=0.0)
    runs_ka = _rle_phonemes(plan_ka.ph_ids)
    n_id, aa_id = FINNISH_IPA_VOCAB["n"], FINNISH_IPA_VOCAB["ɑː"]
    nasal_glottal = [
        (st, cnt)
        for idx, (pid, st, cnt) in enumerate(runs_ka)
        if pid == sil_id and 0 < idx < len(runs_ka) - 1 and runs_ka[idx - 1][0] == n_id and runs_ka[idx + 1][0] == aa_id
    ]
    assert len(nasal_glottal) == 1, f"Expected glottal <sil> between kun|aa, got runs={runs_ka}"
    assert 5 <= nasal_glottal[0][1] <= 8
    # Verify `n` was NOT crushed below 30 ms (`BUG-014` invariant!)
    n_runs = [cnt * SVS_HOP_SEC for pid, _, cnt in runs_ka if pid == n_id]
    assert n_runs and min(n_runs) >= 0.030

    # 3) Explicit Finnish apostrophe hiatus (`vaa'an`) also receives glottal separation
    notes_2 = [
        {"start_sec": 0.40, "end_sec": 0.90, "pitch": 62, "velocity": 0.85},  # vaa
        {"start_sec": 0.90, "end_sec": 1.40, "pitch": 62, "velocity": 0.85},  # an
    ]
    plan_va = plan_phrase_frames(notes_2, "vaa'an", duration_sec=2.0, humanize=0.0)
    runs_va = _rle_phonemes(plan_va.ph_ids)
    hiatus_sil = [
        cnt
        for idx, (pid, _, cnt) in enumerate(runs_va)
        if pid == sil_id and 0 < idx < len(runs_va) - 1 and runs_va[idx - 1][0] == aa_id and runs_va[idx + 1][0] == a_id
    ]
    assert len(hiatus_sil) == 1 and 6 <= hiatus_sil[0] <= 9


def test_spec048_pos02_finnish_three_way_quantity_minimal_pair() -> None:
    """POS-02: Minimal pair `tuli` vs `tuuli` vs `tulli` on identical 0.5s notes yields strict 3-way quantity contrast & zero spurious breaks inside `tulli`."""
    notes_2 = [
        {"start_sec": 0.40, "end_sec": 0.90, "pitch": 60, "velocity": 0.85},
        {"start_sec": 0.90, "end_sec": 1.40, "pitch": 62, "velocity": 0.85},
    ]
    p_tuli = plan_phrase_frames(notes_2, "tuli", duration_sec=2.0, humanize=0.0)
    p_tuuli = plan_phrase_frames(notes_2, "tuuli", duration_sec=2.0, humanize=0.0)
    p_tulli = plan_phrase_frames(notes_2, "tulli", duration_sec=2.0, humanize=0.0)

    u_short_tuli = int(np.sum(p_tuli.ph_ids == FINNISH_IPA_VOCAB["u"]))
    u_long_tuuli = int(np.sum(p_tuuli.ph_ids == FINNISH_IPA_VOCAB["uː"]))
    u_short_tulli = int(np.sum(p_tulli.ph_ids == FINNISH_IPA_VOCAB["u"]))
    l_single_tuli = int(np.sum(p_tuli.ph_ids == FINNISH_IPA_VOCAB["l"]))
    l_gem_tulli = int(np.sum(p_tulli.ph_ids == FINNISH_IPA_VOCAB["lː"]))

    assert u_long_tuuli > u_short_tuli > u_short_tulli > 0, (
        f"Expected uː(tuuli) > u(tuli) > u(tulli), got {u_long_tuuli}, {u_short_tuli}, {u_short_tulli}"
    )
    assert l_gem_tulli >= int(round(l_single_tuli * 1.8)), (
        f"Expected geminate lː >= 1.8x singleton l, got {l_gem_tulli} vs {l_single_tuli}"
    )

    # NEG-01 inside POS-02: ZERO `<sil>` break between `tul` and `li` inside `tulli`!
    sil_id = FINNISH_IPA_VOCAB[SIL_TOKEN]
    runs_tulli = _rle_phonemes(p_tulli.ph_ids)
    internal_sils = [pid for pid, _, _ in runs_tulli[1:-1] if pid == sil_id]
    assert internal_sils == [], f"Geminate word `tulli` must not split with internal <sil>: {runs_tulli}"


def test_spec048_pos03_opetat_ja_koulutat_and_punctuation_legato_breath() -> None:
    """POS-03: `opetat ja koulutat` gets clean stop release before `ja`, and comma/period inserts legato micro-breath with zero crushed consonants."""
    sil_id = FINNISH_IPA_VOCAB[SIL_TOKEN]
    # "opetat ja koulutat" = 7 syllables: o-pe-tat | ja | kou-lu-tat
    notes_7 = [
        {"start_sec": 0.40 + i * 0.45, "end_sec": 0.40 + (i + 1) * 0.45, "pitch": 60 + (i % 4), "velocity": 0.85}
        for i in range(7)
    ]
    plan_ok = plan_phrase_frames(notes_7, "opetat ja koulutat", duration_sec=4.0, humanize=0.0)
    runs_ok = _rle_phonemes(plan_ok.ph_ids)
    t_id, j_id = FINNISH_IPA_VOCAB["t"], FINNISH_IPA_VOCAB["j"]
    stop_release = [
        cnt
        for idx, (pid, _, cnt) in enumerate(runs_ok)
        if pid == sil_id and 0 < idx < len(runs_ok) - 1 and runs_ok[idx - 1][0] == t_id and runs_ok[idx + 1][0] == j_id
    ]
    assert len(stop_release) == 1 and 5 <= stop_release[0] <= 8

    # All non-silence phonemes stay >= 30 ms (`BUG-014`)
    non_sil_durs = [cnt * SVS_HOP_SEC for pid, _, cnt in runs_ok if pid != sil_id]
    assert min(non_sil_durs) >= 0.030

    # Punctuation micro-breath: "Hiljainen huone, yöhön jää" (8 syllables)
    txt_p = "Hiljainen huone, yöhön jää"
    wtoks = extract_lyric_word_tokens(txt_p)
    assert [w.word for w in wtoks] == extract_lyric_words(txt_p)
    assert wtoks[2].word == "yöhön" and wtoks[2].preceded_by_pause_punct and wtoks[2].pause_strength == "minor"

    notes_8 = [
        {"start_sec": 0.40 + i * 0.45, "end_sec": 0.40 + (i + 1) * 0.45, "pitch": 62, "velocity": 0.85}
        for i in range(8)
    ]
    plan_p = plan_phrase_frames(notes_8, txt_p, duration_sec=4.5, humanize=0.0)
    runs_p = _rle_phonemes(plan_p.ph_ids)
    e_id, y_id = FINNISH_IPA_VOCAB["e"], FINNISH_IPA_VOCAB["y"]
    comma_breath = [
        cnt
        for idx, (pid, _, cnt) in enumerate(runs_p)
        if pid == sil_id and 0 < idx < len(runs_p) - 1 and runs_p[idx - 1][0] == e_id and runs_p[idx + 1][0] == y_id
    ]
    assert len(comma_breath) == 1 and 6 <= comma_breath[0] <= 10


def test_spec048_neg01_melisma_and_phrase_editor_gentle_prosody_hints(tmp_path: Path) -> None:
    """NEG-01 & UI: Melisma never gets spurious glottal breaks; Phrase Editor surfaces gentle non-blocking glottal/quantity hints on vocal voices only."""
    sil_id = FINNISH_IPA_VOCAB[SIL_TOKEN]
    notes_4 = [
        {"start_sec": 0.40 + i * 0.45, "end_sec": 0.40 + (i + 1) * 0.45, "pitch": 60 + i, "velocity": 0.85}
        for i in range(4)
    ]
    # 2 syllables ("yö-hön") on 4 notes -> melisma across notes 2 & 3, ZERO internal `<sil>`
    plan_mel = plan_phrase_frames(notes_4, "yöhön", duration_sec=2.6, humanize=0.0)
    runs_mel = _rle_phonemes(plan_mel.ph_ids)
    assert [pid for pid, _, _ in runs_mel[1:-1] if pid == sil_id] == []

    # Pure prosody analyzer: glottal onset + cramped quantity + quantity inversion
    rep_glottal = analyze_finnish_prosody(
        "ja esteet",
        [
            {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 60},
            {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 64},
            {"start_beat": 2.0, "dur_beats": 1.0, "pitch": 67},
        ],
        bpm=120.0,
    )
    assert rep_glottal.glottal_boundaries == ((1, "ja", "es"),)
    assert any(h.kind == "glottal_boundary" and h.severity == "info" and "ja|es" in h.message for h in rep_glottal.hints)

    rep_cramped = analyze_finnish_prosody(
        "jäässä",
        [
            {"start_beat": 0.0, "dur_beats": 0.32, "pitch": 64},  # 160 ms at 120 BPM (< 185 ms, >= 145 ms)
            {"start_beat": 0.32, "dur_beats": 1.0, "pitch": 62},
        ],
        bpm=120.0,
    )
    assert any(h.kind == "cramped_quantity" and h.severity == "warn" for h in rep_cramped.hints)

    # Alignment metadata keeps full backwards compatibility + accurate flags
    al = align_lyrics_to_notes("Kissa jäässä", notes_4)
    assert al.status == "exact"
    assert al.pairs[0].has_geminate is True and al.pairs[0].is_word_start is True
    assert al.pairs[2].has_long_vowel is True and al.pairs[2].has_geminate is True

    # Phrase Editor GPU visual check: vocal voice shows teal `✦ Auto glottal onset: ja|es` hint
    from ui.gesso_app import GessoStudioApp

    gesso = _import_gesso()
    studio = GessoStudioApp(tmp_path / "wrk050_ui", enable_audio=True, start_audio_device=False)
    try:
        # Pick vocal voice + phrase with `"ja esteet"` on 3 touching notes
        vocal_v = next(v for v in studio.controller.graph.nodes(kind="voice") if v.payload.get("role") == "vocal")
        r_p = studio.run_command('phrase.create name="Ja Esteet" bars=2')
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])
        for beat, pitch in ((0.0, 60), (1.0, 64), (2.0, 67)):
            assert studio.run_command(f"note.add {pid} pitch={pitch} beat={beat} dur=1.0").ok
        assert studio.run_command(f'lyrics.set {pid} "ja esteet"').ok
        studio.selected_voice_id = vocal_v.id
        assert studio.run_command(f"view.focus {pid} open_editor=true").ok

        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            blob = str(msgs)
            assert "Auto glottal onset: ja|es" in blob
            Path("/tmp/wrk050_phrase_prosody_hint.png").write_bytes(ui.render_png())
    finally:
        studio.close()
