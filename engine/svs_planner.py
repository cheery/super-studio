"""Pure-Python Score-to-Frame Singing Planner & Alignment Rasterizer (`engine/svs_planner.py`).

Implements Spec 009 (`WRK-006`) contracts SVS-1, SVS-2, and SVS-3 with zero `torch` dependency so
all planning, timing, Finnish vowel-length weighting, and ground-truth rasterization tests run
offline in `< 1 s`.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

from core.shells import effective_note_duration, evaluate_note_shells, find_note_shell
from engine.finnish import (
    _word_syllable_hiatus_flags,
    align_lyrics_to_notes,
    extract_lyric_word_tokens,
)
from engine.training.alignment import (
    FINNISH_IPA_VOCAB,
    SIL_TOKEN,
    IpaUnit,
    prepare_alignment_word,
)

# ---------------------------------------------------------------------------
# SVS-1: Unified BigVGAN-v2 44.1 kHz / 128-Mel Frame Grid Constants
# ---------------------------------------------------------------------------

SVS_VOCODER_REPO = "nvidia/bigvgan_v2_44khz_128band_512x"
SVS_SAMPLE_RATE = 44100
SVS_N_MELS = 128
SVS_N_FFT = 2048
SVS_WIN_SIZE = 2048
SVS_HOP_LENGTH = 512
SVS_FMIN = 0.0
SVS_FMAX = 22050.0
SVS_FRAME_RATE = float(SVS_SAMPLE_RATE) / float(SVS_HOP_LENGTH)  # 86.1328125 Hz
SVS_HOP_SEC = float(SVS_HOP_LENGTH) / float(SVS_SAMPLE_RATE)

# Unvoiced Finnish obstruents (zero vocal-fold vibration during closure/frication)
_UNVOICED_IPA = frozenset({"p", "pː", "t", "tː", "k", "kː", "s", "sː", "ʃ", "ʃː", "h", "hː", "f", "fː"})
_VOWEL_BASES = frozenset({"ɑ", "e", "i", "o", "u", "y", "æ", "ø"})

# Phoneme-class natural Finnish singing consonant durations (seconds)
_SIBILANT_IPA = frozenset({"s", "sː", "ʃ", "ʃː"})
_STOP_IPA = frozenset({"p", "pː", "t", "tː", "k", "kː", "b", "bː", "d", "dː", "ɡ", "ɡː"})
_TRILL_IPA = frozenset({"r", "rː"})


def _base_consonant_dur(ipa: str) -> float:
    is_gem = ipa.endswith("ː")
    if ipa in _SIBILANT_IPA:
        return 0.165 if is_gem else 0.078
    if ipa in _STOP_IPA:
        return 0.155 if is_gem else 0.062
    if ipa in _TRILL_IPA:
        return 0.145 if is_gem else 0.055
    return 0.145 if is_gem else 0.060


def is_vowel_ipa(ipa: str) -> bool:
    return bool(ipa) and ipa[0] in _VOWEL_BASES


def is_long_ipa(ipa: str) -> bool:
    return ipa.endswith("ː")


def sec_to_svs_frames(duration_sec: float) -> int:
    if not math.isfinite(duration_sec) or duration_sec <= 0.0:
        raise ValueError(f"duration_sec must be finite and > 0, got {duration_sec}")
    return max(1, int(round(duration_sec * SVS_FRAME_RATE)))


def midi_to_hz(midi_pitch: float) -> float:
    return 440.0 * (2.0 ** ((float(midi_pitch) - 69.0) / 12.0))


def f0_hz_to_log2_norm(f0_hz: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Convert raw F0 (Hz, `0` = unvoiced) into `(log2_f0_norm, uv_mask)` centered at A3 (220 Hz)."""
    f0 = np.asarray(f0_hz, dtype=np.float32)
    uv = (np.isfinite(f0) & (f0 > 35.0)).astype(np.float32)
    safe = np.where(uv > 0.5, f0, 220.0)
    log2_norm = np.where(uv > 0.5, np.log2(safe / 220.0), 0.0).astype(np.float32)
    return log2_norm, uv


@dataclass(frozen=True)
class SVSFrameFeatures:
    """Frame-aligned SVS conditioning bundle on the 86.13 Hz BigVGAN-v2 mel grid."""

    n_frames: int
    duration_sec: float
    ph_ids: np.ndarray  # [T] int64 in FINNISH_IPA_VOCAB
    ph_rel_pos: np.ndarray  # [T] float32 in [0, 1]
    ph_log_dur: np.ndarray  # [T] float32 log(dur_sec)
    f0_hz: np.ndarray  # [T] float32 Hz (0 = unvoiced)
    uv_mask: np.ndarray  # [T] float32 {0.0, 1.0}
    energy: np.ndarray  # [T] float32 [0, 1]
    warnings: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# SVS-2a: Ground-Truth Rasterizer from WRK-005a/b Aligned Manifests
# ---------------------------------------------------------------------------


def _resample_f0_voiced_aware(
    src_f0: np.ndarray,
    src_hop_sec: float,
    n_target_frames: int,
    target_hop_sec: float = SVS_HOP_SEC,
) -> np.ndarray:
    """Resample F0 contour in log2 space strictly within voiced frames (never smears across zeros)."""
    src = np.asarray(src_f0, dtype=np.float32).reshape(-1)
    if len(src) == 0:
        return np.zeros(n_target_frames, dtype=np.float32)

    out = np.zeros(n_target_frames, dtype=np.float32)
    n_src = len(src)
    for t in range(n_target_frames):
        t_sec = (t + 0.5) * target_hop_sec
        pos = t_sec / max(1e-6, src_hop_sec) - 0.5
        lo = max(0, min(n_src - 1, int(math.floor(pos))))
        hi = max(0, min(n_src - 1, lo + 1))
        frac = max(0.0, min(1.0, pos - lo))
        f_lo = float(src[lo])
        f_hi = float(src[hi])
        v_lo = math.isfinite(f_lo) and f_lo > 35.0
        v_hi = math.isfinite(f_hi) and f_hi > 35.0
        if v_lo and v_hi:
            log_f = (1.0 - frac) * math.log2(f_lo) + frac * math.log2(f_hi)
            out[t] = float(2.0 ** log_f)
        elif v_lo and frac < 0.5:
            out[t] = f_lo
        elif v_hi and frac >= 0.5:
            out[t] = f_hi
        else:
            out[t] = 0.0
    return out


def _resample_linear_1d(src_arr: np.ndarray, src_hop_sec: float, n_target_frames: int, target_hop_sec: float = SVS_HOP_SEC) -> np.ndarray:
    src = np.asarray(src_arr, dtype=np.float32).reshape(-1)
    if len(src) == 0:
        return np.zeros(n_target_frames, dtype=np.float32)
    if len(src) == 1:
        return np.full(n_target_frames, float(src[0]), dtype=np.float32)
    src_t = (np.arange(len(src), dtype=np.float32) + 0.5) * float(src_hop_sec)
    dst_t = (np.arange(n_target_frames, dtype=np.float32) + 0.5) * float(target_hop_sec)
    return np.interp(dst_t, src_t, src).astype(np.float32)


def rasterize_aligned_clip(
    phonemes: Sequence[Mapping[str, Any]],
    duration_sec: float,
    *,
    f0_hz: Sequence[float] | np.ndarray,
    rms: Sequence[float] | np.ndarray | None = None,
    f0_hop_sec: float = 0.010,
    target_frames: int | None = None,
) -> SVSFrameFeatures:
    """Rasterize a `WRK-005a/b` aligned clip onto the exact 86.13 Hz BigVGAN-v2 mel frame grid."""
    if not phonemes:
        raise ValueError("Cannot rasterize an empty phoneme timeline")
    n_frames = int(target_frames) if target_frames is not None else sec_to_svs_frames(duration_sec)
    if n_frames <= 0:
        raise ValueError(f"target_frames must be > 0, got {n_frames}")

    sil_id = FINNISH_IPA_VOCAB[SIL_TOKEN]
    ph_ids = np.full(n_frames, sil_id, dtype=np.int64)
    ph_rel_pos = np.zeros(n_frames, dtype=np.float32)
    ph_log_dur = np.full(n_frames, math.log(max(duration_sec, 1e-3)), dtype=np.float32)

    # Rasterize spans using frame centers for exact alignment without gaps
    span_idx = 0
    n_spans = len(phonemes)
    for t in range(n_frames):
        center_sec = (t + 0.5) * SVS_HOP_SEC
        while span_idx + 1 < n_spans and center_sec >= float(phonemes[span_idx]["end_sec"]):
            span_idx += 1
        sp = phonemes[span_idx]
        ipa = str(sp["ipa"])
        if ipa not in FINNISH_IPA_VOCAB:
            raise ValueError(f"Unknown IPA symbol in aligned clip: {ipa!r}")
        s0 = float(sp["start_sec"])
        s1 = float(sp["end_sec"])
        dur = max(1e-3, s1 - s0)
        rel = max(0.0, min(1.0, (center_sec - s0) / dur))
        ph_ids[t] = FINNISH_IPA_VOCAB[ipa]
        ph_rel_pos[t] = rel
        ph_log_dur[t] = math.log(dur)

    f0_out = _resample_f0_voiced_aware(np.asarray(f0_hz, dtype=np.float32), f0_hop_sec, n_frames, SVS_HOP_SEC)
    _, uv_mask = f0_hz_to_log2_norm(f0_out)
    if rms is not None:
        energy = _resample_linear_1d(np.asarray(rms, dtype=np.float32), f0_hop_sec, n_frames, SVS_HOP_SEC)
        energy = np.clip(energy, 0.0, 1.0).astype(np.float32)
    else:
        energy = np.where(uv_mask > 0.5, 0.25, 0.02).astype(np.float32)

    return SVSFrameFeatures(
        n_frames=n_frames,
        duration_sec=float(duration_sec),
        ph_ids=ph_ids,
        ph_rel_pos=ph_rel_pos,
        ph_log_dur=ph_log_dur,
        f0_hz=f0_out,
        uv_mask=uv_mask,
        energy=energy,
    )


# ---------------------------------------------------------------------------
# SVS-2b: Deterministic Score-to-Frame Planner for Super Studio Phrases
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ScoreNote:
    start_sec: float
    end_sec: float
    pitch: int
    velocity: float
    shells: tuple[dict[str, Any], ...] = ()


def _normalize_score_notes(notes: Sequence[Any], *, bpm: float = 120.0) -> list[_ScoreNote]:
    if not notes:
        raise ValueError("Cannot plan SVS frames from an empty note sequence")
    sec_per_beat = 60.0 / max(30.0, float(bpm))
    out: list[_ScoreNote] = []
    for item in notes:
        if isinstance(item, Mapping):
            pitch = int(item["pitch"])
            if "start_sec" in item and "end_sec" in item:
                s0 = float(item["start_sec"])
                s1 = float(item["end_sec"])
            else:
                sb = float(item.get("start_beat", 0.0))
                db = float(item.get("dur_beats", 1.0))
                s0 = sb * sec_per_beat
                s1 = (sb + db) * sec_per_beat
            raw_vel = float(item.get("velocity", 0.85))
            raw_shells = item.get("shells") or ()
        else:
            pitch = int(getattr(item, "pitch"))
            s0 = float(getattr(item, "start_sec"))
            s1 = float(getattr(item, "end_sec"))
            raw_vel = float(getattr(item, "velocity", 0.85))
            raw_shells = getattr(item, "shells", ()) or ()
        vel = raw_vel / 127.0 if raw_vel > 1.5 else raw_vel
        vel = max(0.05, min(1.0, vel))
        if s1 <= s0:
            raise ValueError(f"Note has non-positive duration [{s0}, {s1}]")
        out.append(
            _ScoreNote(
                start_sec=max(0.0, s0),
                end_sec=s1,
                pitch=pitch,
                velocity=vel,
                shells=tuple(dict(s) for s in raw_shells),
            )
        )
    out.sort(key=lambda n: (n.start_sec, n.pitch))
    return out


@dataclass(frozen=True)
class _SyllableGroup:
    text: str
    ipa_tokens: tuple[str, ...]
    word_index: int = 0
    is_word_start: bool = False
    is_word_end: bool = False
    preceded_by_pause_punct: bool = False
    pause_strength: str = "none"
    has_apostrophe_hiatus: bool = False


def _lyrics_to_syllable_ipa_groups(lyrics_text: str) -> list[_SyllableGroup]:
    """Return ordered `_SyllableGroup` entries preserving word boundaries, punctuation & apostrophe hiatus (`SPEC-048`)."""
    groups: list[_SyllableGroup] = []
    for wtok in extract_lyric_word_tokens(lyrics_text):
        spec = prepare_alignment_word(wtok.word, word_idx=wtok.word_index)
        if spec is None:
            continue
        hiatus_flags = _word_syllable_hiatus_flags(wtok.word)
        syl_buckets: list[list[str]] = [[] for _ in range(max(1, len(spec.syllables)))]
        for sw in spec.subwords:
            for unit in sw.units:
                idx = min(len(syl_buckets) - 1, max(0, unit.syllable_idx))
                syl_buckets[idx].append(unit.ipa)
        non_empty = [
            (s_idx, s_txt, syl_buckets[s_idx])
            for s_idx, s_txt in enumerate(spec.syllables)
            if s_idx < len(syl_buckets) and syl_buckets[s_idx]
        ]
        n_ne = len(non_empty)
        for pos_i, (s_idx, s_txt, toks) in enumerate(non_empty):
            groups.append(
                _SyllableGroup(
                    text=s_txt,
                    ipa_tokens=tuple(toks),
                    word_index=wtok.word_index,
                    is_word_start=(pos_i == 0),
                    is_word_end=(pos_i == n_ne - 1),
                    preceded_by_pause_punct=(wtok.preceded_by_pause_punct if pos_i == 0 else False),
                    pause_strength=(wtok.pause_strength if pos_i == 0 else "none"),
                    has_apostrophe_hiatus=(hiatus_flags[s_idx] if s_idx < len(hiatus_flags) else False),
                )
            )
    return groups


def _split_syllable_ipa(ipa_tokens: Sequence[str]) -> tuple[list[str], list[str], list[str]]:
    """Split a syllable's IPA tokens into `(onset_consonants, vowel_nucleus, coda_consonants)`."""
    first_v = next((i for i, tok in enumerate(ipa_tokens) if is_vowel_ipa(tok)), -1)
    if first_v < 0:
        return [], list(ipa_tokens), []
    last_v = max(i for i, tok in enumerate(ipa_tokens) if is_vowel_ipa(tok))
    return list(ipa_tokens[:first_v]), list(ipa_tokens[first_v : last_v + 1]), list(ipa_tokens[last_v + 1 :])


def plan_phrase_frames(
    notes: Sequence[Any],
    lyrics_text: str,
    duration_sec: float,
    *,
    bpm: float = 120.0,
    vibrato_rate_hz: float = 5.5,
    vibrato_depth_cents: float = 18.0,
    portamento_sec: float = 0.045,
    max_onset_anticipation_sec: float = 0.075,
    humanize: float = 0.65,
    seed: int = 42,
    word_boundary_clarity: bool = True,
) -> SVSFrameFeatures:
    """Deterministically plan 86.13 Hz SVS phoneme + F0 + energy frames from Super Studio notes & Finnish lyrics.

    `humanize` in `[0.0, 1.0]` controls singing micro-prosody:
      - `0.0`: strict quantized MIDI pace & clean flat pitch + uniform vibrato
      - `0.65` (default): natural onset pitch scoops, 62/38 diphthongs, subtle syllable rubato,
        organic per-note vibrato rate/envelope, and gentle phrase-end pitch relax.
    `word_boundary_clarity=True` (`SPEC-048`, active in both `flow` and `humanize` modes) inserts
    subtle Finnish glottal micro-gaps (`<sil>`) before legato vowel-initial words (`"ja esteet"`),
    punctuation legato micro-breaths, word-final consonant release, and Finnish phonemic quantity weighting.
    """
    if not math.isfinite(duration_sec) or duration_sec <= 0.0:
        raise ValueError(f"duration_sec must be finite and > 0, got {duration_sec}")

    hum = max(0.0, min(1.0, float(humanize)))
    rng = random.Random(int(seed))
    score_notes = _normalize_score_notes(notes, bpm=bpm)
    syl_groups = _lyrics_to_syllable_ipa_groups(lyrics_text)
    warnings: list[str] = []

    if not syl_groups:
        # Pure vocalize fallback ("ɑː") if user left lyrics empty
        syl_groups = [_SyllableGroup(text="aa", ipa_tokens=("ɑː",), word_index=0, is_word_start=True, is_word_end=True)]
        warnings.append("Empty lyrics: defaulting to open vocalize 'ɑː'.")
    else:
        rep = align_lyrics_to_notes(lyrics_text, score_notes)
        warnings.extend(rep.warnings)

    # Pair syllables with note time intervals:
    # - Exact or melisma: 1 syllable per note; extra notes extend final vowel nucleus.
    # - Overflow (T04): subdivide the final note evenly across overflow syllables instead of dropping lyrics.
    paired: list[tuple[_ScoreNote, _SyllableGroup, bool]] = []  # (note, syl_group, is_melisma_ext)
    n_syl = len(syl_groups)
    n_notes = len(score_notes)
    if n_syl <= n_notes:
        for i, nt in enumerate(score_notes):
            if i < n_syl:
                paired.append((nt, syl_groups[i], False))
            else:
                last_sg = syl_groups[-1]
                _, prev_v, _ = _split_syllable_ipa(last_sg.ipa_tokens)
                ext_toks = (prev_v[-1],) if prev_v else (last_sg.ipa_tokens[-1],)
                ext_sg = _SyllableGroup(
                    text=last_sg.text,
                    ipa_tokens=ext_toks,
                    word_index=last_sg.word_index,
                    is_word_start=False,
                    is_word_end=(i == n_notes - 1),
                )
                paired.append((nt, ext_sg, True))
    else:
        for i in range(n_notes - 1):
            paired.append((score_notes[i], syl_groups[i], False))
        rem_syls = syl_groups[n_notes - 1 :]
        last_nt = score_notes[-1]
        sub_dur = (last_nt.end_sec - last_nt.start_sec) / float(len(rem_syls))
        for k, sg in enumerate(rem_syls):
            sub_nt = _ScoreNote(
                start_sec=last_nt.start_sec + k * sub_dur,
                end_sec=last_nt.start_sec + (k + 1) * sub_dur,
                pitch=last_nt.pitch,
                velocity=last_nt.velocity,
            )
            paired.append((sub_nt, sg, False))

    # Build contiguous phoneme spans with word-boundary glottal onsets, onset anticipation & Finnish quantity weighting
    # Track per-span note metadata `(ipa, s0, s1, midi_pitch, vel, note_idx, is_phrase_start, is_phrase_end)`
    raw_spans: list[tuple[str, float, float, int, float, int, bool, bool]] = []
    prev_end_sec = 0.0

    for idx, (nt, sg, is_ext) in enumerate(paired):
        onset, vowels, coda = _split_syllable_ipa(sg.ipa_tokens)
        note_dur = max(0.04, nt.end_sec - nt.start_sec)
        prev_nt = paired[idx - 1][0] if idx > 0 else None
        prev_end_nt = prev_nt.end_sec if prev_nt is not None else -1.0
        prev_note_dur = max(0.04, prev_nt.end_sec - prev_nt.start_sec) if prev_nt is not None else 0.0
        next_start = paired[idx + 1][0].start_sec if idx + 1 < len(paired) else duration_sec
        has_preceding_rest = idx == 0 or (nt.start_sec - prev_end_nt) >= 0.06
        has_following_rest = (next_start - nt.end_sec) >= 0.06 or idx == len(paired) - 1

        # Subtle organic rubato jitter on internal syllable starts (+/- 10 ms at humanize=1.0)
        rubato = (rng.uniform(-0.010, 0.010) * hum) if (hum > 0.0 and not has_preceding_rest) else 0.0
        nt_start = max(0.0, nt.start_sec + rubato)
        nt_end = max(nt_start + 0.04, nt.end_sec)

        # 0. Finnish Word-Boundary Clarity (`SPEC-048` / `WRK-050`, fast-note guard `SPEC-093` / `WRK-102`):
        # Carve a natural `<sil>` glottal-onset / punctuation micro-breath on touching legato joins
        # so vowel-initial words (`"ja esteet"`, `"kun aamu"`), apostrophe hiatus (`"vaa'an"`),
        # and punctuation breaks stay articulate without breaking mid-word geminates.
        # Ear-verified on `finnish_svs_v2/v3`: `<sil>` gaps < 55 ms can mimic unvoiced stop closures
        # (`t`/`s`), while carving 70–105 ms out of fast `< 220 ms` notes starves syllables below
        # the `145 ms` intelligibility floor (`WRK-099`), so suppress non-punctuation carving on fast
        # passages and preserve >= 62% of the preceding vowel duration.
        boundary_gap = 0.0
        if word_boundary_clarity and idx > 0 and not is_ext and not has_preceding_rest and raw_spans:
            prev_ipa = raw_spans[-1][0]
            prev_was_coda = not is_vowel_ipa(prev_ipa)
            prev_was_voiced_coda = prev_was_coda and (prev_ipa not in _UNVOICED_IPA)
            fast_join = min(prev_note_dur, note_dur) < 0.22

            if sg.is_word_start and sg.preceded_by_pause_punct and prev_note_dur >= 0.22:
                boundary_gap = 0.105 if sg.pause_strength == "major" else 0.085
            if not fast_join and ((sg.is_word_start and not onset) or sg.has_apostrophe_hiatus):
                if prev_was_voiced_coda:
                    boundary_gap = max(boundary_gap, 0.075)
                elif is_vowel_ipa(prev_ipa):
                    boundary_gap = max(boundary_gap, 0.090)
                else:
                    boundary_gap = max(boundary_gap, 0.070)
            elif not fast_join and sg.is_word_start and onset and prev_was_coda and prev_note_dur >= 0.36 and note_dur >= 0.36:
                boundary_gap = max(boundary_gap, 0.068)

            if boundary_gap > 0.0:
                last_ipa, ls0, ls1, lp, lv, lni, lps, lpe = raw_spans[-1]
                min_prev_floor = max(0.080, 0.62 * prev_note_dur) if is_vowel_ipa(last_ipa) else 0.042
                avail_prev = max(0.0, (ls1 - ls0) - min_prev_floor)
                max_push = max(0.0, (nt_end - max(0.105, 0.62 * note_dur)) - ls1)
                # Only insert the `<sil>` reset if we can fit a clean >= 60 ms breath (never a 25-45 ms phantom stop!)
                if avail_prev + max_push >= 0.060:
                    eff_gap = min(boundary_gap, avail_prev + max_push)
                    carve_prev = min(avail_prev, eff_gap)
                    if carve_prev > 1e-4:
                        new_ls1 = ls1 - carve_prev
                        raw_spans[-1] = (last_ipa, ls0, new_ls1, lp, lv, lni, lps, lpe)
                    gap_end = ls1 + (eff_gap - carve_prev)
                    prev_end_sec = max(prev_end_sec, gap_end)
                else:
                    boundary_gap = 0.0

        # 1. Pre-beat onset consonant anticipation (singers land the vowel on the musical beat
        # when preceded by a rest or open vowel; protect long vowels from excessive anticipation
        # while letting short open vowels yield cleanly, and never erase a word-boundary `<sil>` gap).
        onset_dur = 0.0
        if onset:
            base_onset = sum(_base_consonant_dur(c) for c in onset)
            if hum > 0.0:
                base_onset *= 1.0 + rng.uniform(-0.10, 0.12) * hum
            onset_dur = min(base_onset, note_dur * 0.36)
            prev_is_vowel = bool(raw_spans) and is_vowel_ipa(raw_spans[-1][0])
            prev_is_long_vowel = prev_is_vowel and is_long_ipa(raw_spans[-1][0])

            if boundary_gap > 0.0:
                # Preserve the carved word-boundary `<sil>` micro-gap intact
                onset_actual_start = max(prev_end_sec, nt_start)
            else:
                eff_max_ant = (
                    min(0.028, max_onset_anticipation_sec)
                    if (word_boundary_clarity and prev_is_long_vowel and not sg.is_word_start)
                    else max_onset_anticipation_sec
                )
                anticipation = min(onset_dur, eff_max_ant)
                desired_onset_start = max(0.0, nt_start - anticipation)

                if desired_onset_start >= prev_end_sec:
                    onset_actual_start = desired_onset_start
                elif prev_is_vowel and raw_spans:
                    last_ipa, ls0, ls1, lp, lv, lni, lps, lpe = raw_spans[-1]
                    min_prev_end = max(ls0 + 0.08, ls0 + 0.55 * (ls1 - ls0))
                    safe_start = max(min_prev_end, desired_onset_start)
                    if safe_start < ls1:
                        raw_spans[-1] = (last_ipa, ls0, safe_start, lp, lv, lni, lps, lpe)
                        prev_end_sec = safe_start
                    onset_actual_start = prev_end_sec
                else:
                    onset_actual_start = prev_end_sec

            onset_actual_end = min(nt_end - 0.04, onset_actual_start + onset_dur)
            onset_actual_end = max(onset_actual_start + min(0.045, onset_dur), onset_actual_end)
        else:
            onset_actual_start = max(prev_end_sec, nt_start)
            onset_actual_end = onset_actual_start

        # 2. Coda consonant duration (phoneme-class aware; geminates hold ~2.1-2.5x singleton and
        # straddle smoothly ONLY into a same-word post-geminate syllable, never across word boundaries)
        coda_dur = 0.0
        coda_spill_into_next = 0.0
        has_gem_coda = bool(coda) and any(is_long_ipa(c) for c in coda)
        if coda:
            base_coda = sum(_base_consonant_dur(c) for c in coda)
            if hum > 0.0:
                base_coda *= 1.0 + rng.uniform(-0.08, 0.10) * hum
            coda_cap_ratio = 0.48 if has_gem_coda else 0.34
            coda_dur = min(base_coda, note_dur * coda_cap_ratio)
            if idx + 1 < len(paired) and is_long_ipa(coda[-1]) and not has_following_rest:
                next_nt, next_sg, _ = paired[idx + 1]
                next_onset, _, _ = _split_syllable_ipa(next_sg.ipa_tokens)
                if not next_sg.is_word_start and not next_onset:
                    coda_spill_into_next = min(
                        0.075,
                        coda_dur * 0.36,
                        (next_nt.end_sec - next_nt.start_sec) * 0.26,
                    )

        # 3. Finnish phonemic vowel length contrast on open & closed phrase-final notes
        has_long_v = any(is_long_ipa(v) for v in vowels) or len(vowels) >= 2
        if has_following_rest and not has_long_v and not coda:
            eff_note_end = nt_start + max(0.06, note_dur * 0.72)
        elif has_following_rest and not has_long_v and coda and not has_gem_coda and word_boundary_clarity:
            eff_note_end = nt_start + max(0.14, note_dur * 0.82)
        else:
            eff_note_end = nt_end + coda_spill_into_next
        eff_note_end = min(duration_sec, max(onset_actual_end + 0.02, eff_note_end))

        vowel_start = onset_actual_end
        vowel_end = max(vowel_start + 0.02, eff_note_end - coda_dur)
        coda_start = vowel_end
        coda_end = max(coda_start, eff_note_end)

        # Emit onset spans
        if onset and onset_actual_end > onset_actual_start:
            ws = [_base_consonant_dur(c) for c in onset]
            w_tot = sum(ws)
            cur = onset_actual_start
            for c_tok, w in zip(onset, ws):
                nxt = cur + (onset_actual_end - onset_actual_start) * (w / w_tot)
                raw_spans.append((c_tok, cur, nxt, nt.pitch, nt.velocity, idx, has_preceding_rest, has_following_rest))
                cur = nxt

        # Emit vowel nucleus spans (long vowels 1.7x; closing diphthongs 62/38 natural sustain)
        if vowels:
            if len(vowels) == 2 and not is_long_ipa(vowels[0]) and not is_long_ipa(vowels[1]) and hum > 0.0:
                ws = [1.0 + 0.24 * hum, 1.0 - 0.24 * hum]  # ~62% / 38% at humanize=1.0
            else:
                ws = [1.7 if is_long_ipa(v) else 1.0 for v in vowels]
            w_tot = sum(ws)
            cur = vowel_start
            for v_tok, w in zip(vowels, ws):
                nxt = cur + (vowel_end - vowel_start) * (w / w_tot)
                raw_spans.append((v_tok, cur, nxt, nt.pitch, nt.velocity, idx, has_preceding_rest, has_following_rest))
                cur = nxt

        # Emit coda spans
        if coda and coda_end > coda_start:
            ws = [_base_consonant_dur(c) for c in coda]
            w_tot = sum(ws)
            cur = coda_start
            for c_tok, w in zip(coda, ws):
                nxt = cur + (coda_end - coda_start) * (w / w_tot)
                raw_spans.append((c_tok, cur, nxt, nt.pitch, nt.velocity, idx, has_preceding_rest, has_following_rest))
                cur = nxt

        prev_end_sec = coda_end

    # Fill gaps with `<sil>` into contiguous `[0.0, duration_sec]` timeline
    full_spans: list[tuple[str, float, float, int, float, int, bool, bool]] = []
    cursor = 0.0
    for ipa, s0, s1, pitch, vel, n_idx, p_start, p_end in raw_spans:
        s0 = max(cursor, min(duration_sec, s0))
        s1 = max(s0, min(duration_sec, s1))
        if s1 <= s0 + 1e-5:
            continue
        if s0 - cursor > 1e-4:
            full_spans.append((SIL_TOKEN, cursor, s0, -1, 0.0, -1, False, False))
        full_spans.append((ipa, s0, s1, pitch, vel, n_idx, p_start, p_end))
        cursor = s1
    if duration_sec - cursor > 1e-4:
        full_spans.append((SIL_TOKEN, cursor, duration_sec, -1, 0.0, -1, False, False))
    if not full_spans:
        full_spans = [(SIL_TOKEN, 0.0, duration_sec, -1, 0.0, -1, False, False)]

    # Rasterize onto 86.13 Hz grid with expressive singing pitch contour (portamento + scoop + organic vibrato + release)
    n_frames = sec_to_svs_frames(duration_sec)
    ph_ids = np.zeros(n_frames, dtype=np.int64)
    ph_rel_pos = np.zeros(n_frames, dtype=np.float32)
    ph_log_dur = np.zeros(n_frames, dtype=np.float32)
    raw_midi = np.full(n_frames, -1.0, dtype=np.float32)
    uv_mask = np.zeros(n_frames, dtype=np.float32)
    energy = np.zeros(n_frames, dtype=np.float32)
    frame_note_idx = np.full(n_frames, -1, dtype=np.int32)
    frame_p_start = np.zeros(n_frames, dtype=np.bool_)
    frame_p_end = np.zeros(n_frames, dtype=np.bool_)

    sp_i = 0
    n_sp = len(full_spans)
    for t in range(n_frames):
        center = (t + 0.5) * SVS_HOP_SEC
        while sp_i + 1 < n_sp and center >= full_spans[sp_i][2]:
            sp_i += 1
        ipa, s0, s1, pitch, vel, n_idx, p_start, p_end = full_spans[sp_i]
        dur = max(1e-3, s1 - s0)
        rel = max(0.0, min(1.0, (center - s0) / dur))
        ph_ids[t] = FINNISH_IPA_VOCAB[ipa]
        ph_rel_pos[t] = rel
        ph_log_dur[t] = math.log(dur)
        frame_note_idx[t] = n_idx
        frame_p_start[t] = p_start
        frame_p_end[t] = p_end

        if ipa == SIL_TOKEN or pitch < 0:
            uv_mask[t] = 0.0
            energy[t] = 0.01
        elif ipa in _UNVOICED_IPA:
            uv_mask[t] = 0.0
            energy[t] = float(0.12 * vel)
        else:
            uv_mask[t] = 1.0
            raw_midi[t] = float(pitch)
            energy[t] = float((0.35 if is_vowel_ipa(ipa) else 0.22) * vel)

    # Apply subtle portamento smoothing across voiced pitch transitions
    smooth_midi = raw_midi.copy()
    eff_port_sec = portamento_sec * (1.0 + 0.35 * hum)
    port_frames = max(1, int(round(eff_port_sec * SVS_FRAME_RATE)))
    if port_frames > 1:
        for t in range(1, n_frames):
            if uv_mask[t] > 0.5 and uv_mask[t - 1] > 0.5 and abs(raw_midi[t] - raw_midi[t - 1]) > 0.25:
                p_prev = float(raw_midi[t - 1])
                p_next = float(raw_midi[t])
                half = port_frames // 2
                for k in range(-half, half + 1):
                    idx_f = t + k
                    if 0 <= idx_f < n_frames and uv_mask[idx_f] > 0.5:
                        alpha = 0.5 * (1.0 - math.cos(math.pi * (k + half + 0.5) / float(2 * half + 1)))
                        smooth_midi[idx_f] = p_prev * (1.0 - alpha) + p_next * alpha

    # Per-note organic vibrato rate & onset scoop parameters (humanized singing micro-prosody)
    n_paired = len(paired)
    note_vib_rates = [vibrato_rate_hz + rng.uniform(-0.45, 0.45) * hum for _ in range(n_paired)]
    note_vib_phases = [rng.uniform(0.0, 2.0 * math.pi) * hum for _ in range(n_paired)]
    note_scoop_cents = [rng.uniform(22.0, 48.0) * hum for _ in range(n_paired)]
    note_drift_cents = [rng.uniform(-7.0, 7.0) * hum for _ in range(n_paired)]

    # Precompute voiced frame bounds per note for clean scoop/release envelopes
    note_v_bounds: dict[int, tuple[int, int]] = {}
    for t in range(n_frames):
        ni = int(frame_note_idx[t])
        if ni >= 0 and uv_mask[t] > 0.5:
            if ni not in note_v_bounds:
                note_v_bounds[ni] = (t, t)
            else:
                note_v_bounds[ni] = (note_v_bounds[ni][0], t)

    f0_hz = np.zeros(n_frames, dtype=np.float32)
    vib_onset_sec = 0.20
    sec_per_beat = 60.0 / max(30.0, float(bpm))
    for t in range(n_frames):
        if uv_mask[t] > 0.5 and smooth_midi[t] > 0.0:
            ni = int(frame_note_idx[t])
            delta_cents = 0.0
            shell_pitch_st = 0.0
            if 0 <= ni < n_paired and ni in note_v_bounds:
                t0_n, t1_n = note_v_bounds[ni]
                elapsed_n = float(t - t0_n) * SVS_HOP_SEC
                rem_n = float(t1_n - t) * SVS_HOP_SEC
                dur_n = max(SVS_HOP_SEC, float(t1_n - t0_n + 1) * SVS_HOP_SEC)
                n_shells = paired[ni][0].shells
                has_slide_shell = find_note_shell(n_shells, "slide") is not None
                has_vib_shell = find_note_shell(n_shells, "vibrato") is not None

                # 1. Onset pitch scoop after a rest or upward leap >= 2 semitones (yields to explicit `slide` shell)
                prev_pitch = paired[ni - 1][0].pitch if ni > 0 else paired[ni][0].pitch
                is_up_leap = ni > 0 and (paired[ni][0].pitch - prev_pitch) >= 2
                if hum > 0.0 and not has_slide_shell and (frame_p_start[t] or is_up_leap) and elapsed_n < 0.075:
                    scoop_env = math.exp(-elapsed_n / 0.024)
                    delta_cents -= note_scoop_cents[ni] * scoop_env

                # 2. Gentle phrase-end pitch relax (yields to explicit `slide` shell)
                if hum > 0.0 and not has_slide_shell and frame_p_end[t] and dur_n >= 0.20 and rem_n < 0.075:
                    rel_env = 1.0 - (rem_n / 0.075)
                    delta_cents -= (18.0 * hum) * (rel_env * rel_env)

                # 3. Organic vibrato (yields to explicit `vibrato` shell)
                if vibrato_depth_cents > 0.0 and not has_vib_shell and elapsed_n > vib_onset_sec:
                    in_ramp = min(1.0, (elapsed_n - vib_onset_sec) / 0.22)
                    out_ramp = min(1.0, rem_n / 0.08) if hum > 0.0 else 1.0
                    vib_rate = note_vib_rates[ni]
                    vib_phase = note_vib_phases[ni]
                    delta_cents += (
                        vibrato_depth_cents
                        * in_ramp
                        * out_ramp
                        * math.sin(2.0 * math.pi * vib_rate * elapsed_n + vib_phase)
                    )

                # 4. Tiny per-note organic intonation drift (+/- 7 cents)
                delta_cents += note_drift_cents[ni]

                # 5. Composable Note Shells (`SPEC-026`: slide, vibrato, tremolo, volume, swell, accent, staccato)
                if n_shells:
                    eff_dur_n = effective_note_duration(n_shells, dur_n, sec_per_beat=sec_per_beat)
                    if elapsed_n > eff_dur_n:
                        energy[t] = float(max(0.01, energy[t] * 0.1))
                        uv_mask[t] = 0.0
                        f0_hz[t] = 0.0
                        continue
                    sh_p, sh_amp, _sh_br, _sh_on = evaluate_note_shells(
                        n_shells, elapsed_n, dur_n, sec_per_beat=sec_per_beat
                    )
                    shell_pitch_st = sh_p
                    energy[t] = float(min(1.0, max(0.01, energy[t] * sh_amp)))

            f0_hz[t] = float(midi_to_hz(float(smooth_midi[t]) + shell_pitch_st + delta_cents / 100.0))

    return SVSFrameFeatures(
        n_frames=n_frames,
        duration_sec=float(duration_sec),
        ph_ids=ph_ids,
        ph_rel_pos=ph_rel_pos,
        ph_log_dur=ph_log_dur,
        f0_hz=f0_hz,
        uv_mask=uv_mask,
        energy=energy,
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# SVS-3: Strict Disjoint Reference Crop Guard
# ---------------------------------------------------------------------------


def sample_disjoint_ref_crop(
    target_start_sec: float,
    target_end_sec: float,
    clip_dur_sec: float,
    ref_dur_sec: float,
    *,
    guard_sec: float = 0.5,
    rng: random.Random | None = None,
) -> tuple[float, float]:
    """Sample a strictly non-overlapping `[ref_start, ref_end]` inside the same clip, or raise `ValueError`."""
    if ref_dur_sec <= 0.0 or clip_dur_sec <= 0.0:
        raise ValueError("ref_dur_sec and clip_dur_sec must be > 0")
    candidates: list[tuple[float, float]] = []
    # Left window: [0, target_start - guard_sec]
    left_end = target_start_sec - guard_sec
    if left_end >= ref_dur_sec:
        candidates.append((0.0, left_end - ref_dur_sec))
    # Right window: [target_end + guard_sec, clip_dur]
    right_start = target_end_sec + guard_sec
    if clip_dur_sec - right_start >= ref_dur_sec:
        candidates.append((right_start, clip_dur_sec - ref_dur_sec))

    if not candidates:
        raise ValueError(
            f"No disjoint reference crop of {ref_dur_sec:.2f}s available outside "
            f"[{target_start_sec:.2f}, {target_end_sec:.2f}] (guard={guard_sec:.2f}s, dur={clip_dur_sec:.2f}s)"
        )
    gen = rng or random.Random(0)
    lo, hi = gen.choice(candidates)
    start = gen.uniform(lo, hi) if hi > lo else lo
    return round(start, 4), round(start + ref_dur_sec, 4)


# ---------------------------------------------------------------------------
# SVS-4: Zero-Retrain Clarity Inference Helpers (`SPEC-093` / `WRK-102`)
# ---------------------------------------------------------------------------


def compute_svs_active_window(
    notes: Sequence[Any],
    duration_sec: float,
    *,
    bpm: float = 120.0,
    tail_pad_sec: float = 0.55,
    min_trim_saving_sec: float = 0.40,
) -> tuple[float, bool]:
    """Compute `(active_duration_sec, was_trimmed)` excluding empty trailing bars (`SPEC-093`).

    Synthesizing only up to `last_note_end + tail_pad_sec` prevents DiT RoPE extrapolation
    from hallucinating `-46 dB` room/breath noise over empty trailing bars while preserving
    natural vocal release tails.
    """
    dur = max(0.05, float(duration_sec))
    if not notes:
        return dur, False
    try:
        norm = _normalize_score_notes(notes, bpm=bpm)
    except Exception:
        return dur, False
    if not norm:
        return dur, False
    last_end = max(n.end_sec for n in norm)
    desired = min(dur, max(0.25, last_end + max(0.15, float(tail_pad_sec))))
    if dur - desired >= max(0.05, float(min_trim_saving_sec)):
        return round(desired, 4), True
    return dur, False


@dataclass(frozen=True)
class SVSChunkPlan:
    """One self-contained SVS synthesis chunk shifted to local time `[0, end_sec - start_sec]`."""

    chunk_index: int
    start_sec: float
    end_sec: float
    notes_local: tuple[dict[str, Any], ...]
    lyrics_text: str
    fade_in_sec: float = 0.0
    fade_out_sec: float = 0.0

    @property
    def duration_sec(self) -> float:
        return max(0.05, round(self.end_sec - self.start_sec, 4))


def _reconstruct_chunk_lyrics(
    word_tokens: Sequence[Any],
    word_indices: Sequence[int],
    fallback_vowel: str = "aa",
) -> str:
    """Reconstruct exact Finnish lyrics substring for a contiguous slice of word indices."""
    if not word_indices or not word_tokens:
        return fallback_vowel
    by_idx = {int(w.word_index): w for w in word_tokens}
    parts: list[str] = []
    seen: set[int] = set()
    for wi in word_indices:
        if wi in seen or wi not in by_idx:
            continue
        seen.add(wi)
        wt = by_idx[wi]
        if parts and getattr(wt, "preceded_by_pause_punct", False):
            parts[-1] = parts[-1] + ("," if getattr(wt, "pause_strength", "minor") != "major" else ".")
        parts.append(str(wt.word))
    return " ".join(parts) if parts else fallback_vowel


def plan_svs_chunks(
    notes: Sequence[Mapping[str, Any]],
    lyrics_text: str,
    active_duration_sec: float,
    *,
    bpm: float = 120.0,
    max_chunk_sec: float = 10.5,
    min_chunk_sec: float = 3.5,
    min_rest_gap_sec: float = 0.22,
) -> list[SVSChunkPlan]:
    """Split a long (`> max_chunk_sec`) SVS phrase into RoPE-safe chunks at natural rest gaps (`SPEC-093`).

    Syllables are paired across the ENTIRE phrase first so chunking never breaks word boundaries,
    melismas, or Finnish quantity/overflow alignment. When the phrase fits within `max_chunk_sec + 0.5`
    or has no safe inter-note gap, returns a single chunk covering `[0.0, active_duration_sec]`.
    """
    dur = max(0.05, float(active_duration_sec))
    raw_notes = sorted(
        (dict(n) for n in (notes or ())),
        key=lambda n: (float(n.get("start_sec", 0.0)), int(n.get("pitch", 60))),
    )
    if len(raw_notes) < 2 or dur <= max_chunk_sec + 0.5:
        return [
            SVSChunkPlan(
                chunk_index=0,
                start_sec=0.0,
                end_sec=dur,
                notes_local=tuple(raw_notes),
                lyrics_text=str(lyrics_text or ""),
                fade_in_sec=0.0,
                fade_out_sec=0.0,
            )
        ]

    word_tokens = extract_lyric_word_tokens(lyrics_text)
    syl_groups = _lyrics_to_syllable_ipa_groups(lyrics_text)
    n_notes = len(raw_notes)
    n_syl = len(syl_groups)

    # Map each note index -> word_index (None if empty lyrics or trailing melisma)
    note_word_idx: list[int | None] = []
    note_is_word_end: list[bool] = []
    if n_syl == 0:
        note_word_idx = [None] * n_notes
        note_is_word_end = [True] * n_notes
    else:
        for i in range(n_notes):
            if i < n_syl:
                sg = syl_groups[i]
                note_word_idx.append(int(sg.word_index))
                note_is_word_end.append(bool(sg.is_word_end))
            else:
                # Melisma extension on final syllable: stays attached to final word
                note_word_idx.append(int(syl_groups[-1].word_index))
                note_is_word_end.append(i == n_notes - 1)
        if n_syl > n_notes:
            # Overflow syllables all sit on the final note
            note_is_word_end[-1] = True

    # Greedily select clean split indices between note `i` and note `i + 1`
    split_after_indices: list[int] = []
    chunk_start_idx = 0
    chunk_win_start = 0.0

    while chunk_start_idx < n_notes - 1:
        chunk_rem_end = dur - chunk_win_start
        if chunk_rem_end <= max_chunk_sec + 0.5:
            break
        # Candidate split points `i` (between note `i` and `i + 1`) where `note[i].end_sec` fits in window
        best_i = -1
        best_score = -1.0
        for i in range(chunk_start_idx, n_notes - 1):
            n_end = float(raw_notes[i]["end_sec"])
            n_next_start = float(raw_notes[i + 1]["start_sec"])
            gap = n_next_start - n_end
            span = n_end - chunk_win_start
            if span < min_chunk_sec * 0.5:
                continue
            if span > max_chunk_sec:
                break
            if gap < 0.08:
                continue
            # Strongly prefer clean word boundaries (never split mid-word when a word-boundary rest exists!)
            is_wb = (
                note_word_idx[i] is None
                or note_word_idx[i + 1] is None
                or (note_is_word_end[i] and note_word_idx[i] != note_word_idx[i + 1])
            )
            if not is_wb:
                continue
            # Prefer gaps >= min_rest_gap_sec and closer to the target 6.5..9.5 s chunk length
            gap_bonus = 10.0 + min(gap, 2.0) * 4.0 if gap >= min_rest_gap_sec else gap * 6.0
            len_bonus = 2.0 * (span / max_chunk_sec) if span >= min_chunk_sec else 0.5 * (span / max(0.1, min_chunk_sec))
            score = gap_bonus + len_bonus
            if score > best_score:
                best_score = score
                best_i = i

        if best_i < 0:
            # No safe inter-word rest gap inside max_chunk_sec — keep remaining notes intact in one chunk
            break
        split_after_indices.append(best_i)
        next_s = float(raw_notes[best_i + 1]["start_sec"])
        prev_e = float(raw_notes[best_i]["end_sec"])
        gap_b = max(0.0, next_s - prev_e)
        chunk_win_start = max(prev_e, next_s - min(0.25, gap_b * 0.40))
        chunk_start_idx = best_i + 1

    if not split_after_indices:
        return [
            SVSChunkPlan(
                chunk_index=0,
                start_sec=0.0,
                end_sec=dur,
                notes_local=tuple(raw_notes),
                lyrics_text=str(lyrics_text or ""),
                fade_in_sec=0.0,
                fade_out_sec=0.0,
            )
        ]

    # Build exact non-overlapping chunk time spans and localized notes + lyrics
    ranges: list[tuple[int, int]] = []
    s_idx = 0
    for sp in split_after_indices:
        ranges.append((s_idx, sp + 1))
        s_idx = sp + 1
    ranges.append((s_idx, n_notes))

    chunks: list[SVSChunkPlan] = []
    for c_idx, (lo, hi) in enumerate(ranges):
        if c_idx == 0:
            c_start = 0.0
        else:
            prev_end = float(raw_notes[lo - 1]["end_sec"])
            cur_start = float(raw_notes[lo]["start_sec"])
            gap = max(0.0, cur_start - prev_end)
            c_start = round(max(prev_end, cur_start - min(0.25, gap * 0.40)), 4)

        if c_idx == len(ranges) - 1:
            c_end = dur
        else:
            cur_end = float(raw_notes[hi - 1]["end_sec"])
            next_start = float(raw_notes[hi]["start_sec"])
            gap = max(0.0, next_start - cur_end)
            c_end = round(min(dur, cur_end + min(0.45, gap * 0.60)), 4)

        local_notes: list[dict[str, Any]] = []
        for raw_n in raw_notes[lo:hi]:
            ln = dict(raw_n)
            ln["start_sec"] = round(max(0.0, float(raw_n["start_sec"]) - c_start), 4)
            ln["end_sec"] = round(max(ln["start_sec"] + 0.02, float(raw_n["end_sec"]) - c_start), 4)
            local_notes.append(ln)

        if n_syl == 0:
            c_lyrics = str(lyrics_text or "")
        else:
            if c_idx == len(ranges) - 1 and n_syl > n_notes:
                # Include all remaining overflow words on the final chunk
                first_wi = note_word_idx[lo]
                all_wis = [int(w.word_index) for w in word_tokens if first_wi is not None and int(w.word_index) >= first_wi]
                c_lyrics = _reconstruct_chunk_lyrics(word_tokens, all_wis)
            else:
                wis = [wi for wi in note_word_idx[lo:hi] if wi is not None]
                c_lyrics = _reconstruct_chunk_lyrics(word_tokens, wis)

        chunks.append(
            SVSChunkPlan(
                chunk_index=c_idx,
                start_sec=c_start,
                end_sec=c_end,
                notes_local=tuple(local_notes),
                lyrics_text=c_lyrics,
                fade_in_sec=0.030 if c_idx > 0 else 0.0,
                fade_out_sec=0.045 if c_idx < len(ranges) - 1 else 0.0,
            )
        )
    return chunks


def damp_flow_f0_residual(
    res_semitones: np.ndarray,
    notes: Sequence[Mapping[str, Any]],
    n_frames: int,
    *,
    hop_sec: float = SVS_HOP_SEC,
    fast_sec: float = 0.24,
    floor_sec: float = 0.14,
    min_scale: float = 0.25,
    max_abs_st: float = 1.25,
) -> np.ndarray:
    """Attenuate neural `flow` F0 residuals on fast notes (`< 240 ms`) and clamp extreme pitch swoops (`SPEC-093`)."""
    res = np.asarray(res_semitones, dtype=np.float32).reshape(-1)
    if len(res) == 0 or n_frames <= 0:
        return res
    scale = np.ones(len(res), dtype=np.float32)
    span = max(1e-4, float(fast_sec) - float(floor_sec))
    for nt in notes or ():
        s0 = float(nt.get("start_sec", 0.0))
        s1 = float(nt.get("end_sec", s0 + 0.25))
        nd = max(0.02, s1 - s0)
        if nd >= fast_sec:
            continue
        frac = max(0.0, min(1.0, (nd - floor_sec) / span))
        att = float(min_scale) + (1.0 - float(min_scale)) * frac
        f0 = max(0, int(math.floor(s0 / max(1e-6, hop_sec))))
        f1 = min(len(res), int(math.ceil(s1 / max(1e-6, hop_sec))))
        if f1 > f0:
            scale[f0:f1] = np.minimum(scale[f0:f1], np.float32(att))
    clamped = np.clip(res * scale, -float(max_abs_st), float(max_abs_st)).astype(np.float32)
    return clamped
