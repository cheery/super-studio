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
from engine.finnish import align_lyrics_to_notes, extract_lyric_words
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
        return 0.140 if is_gem else 0.082
    if ipa in _STOP_IPA:
        return 0.125 if is_gem else 0.065
    if ipa in _TRILL_IPA:
        return 0.115 if is_gem else 0.055
    return 0.120 if is_gem else 0.062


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


def _lyrics_to_syllable_ipa_groups(lyrics_text: str) -> list[tuple[str, list[str]]]:
    """Return `[(syllable_text, [ipa_tokens...]), ...]` handling cross-syllable geminates cleanly."""
    groups: list[tuple[str, list[str]]] = []
    for raw_w in extract_lyric_words(lyrics_text):
        spec = prepare_alignment_word(raw_w, word_idx=0)
        if spec is None:
            continue
        syl_buckets: list[list[str]] = [[] for _ in range(max(1, len(spec.syllables)))]
        for sw in spec.subwords:
            for unit in sw.units:
                idx = min(len(syl_buckets) - 1, max(0, unit.syllable_idx))
                syl_buckets[idx].append(unit.ipa)
        for s_idx, s_txt in enumerate(spec.syllables):
            toks = syl_buckets[s_idx] if s_idx < len(syl_buckets) else []
            if toks:
                groups.append((s_txt, toks))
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
) -> SVSFrameFeatures:
    """Deterministically plan 86.13 Hz SVS phoneme + F0 + energy frames from Super Studio notes & Finnish lyrics.

    `humanize` in `[0.0, 1.0]` controls singing micro-prosody:
      - `0.0`: strict quantized MIDI pace & clean flat pitch + uniform vibrato
      - `0.65` (default): natural onset pitch scoops, 62/38 diphthongs, subtle syllable rubato,
        organic per-note vibrato rate/envelope, and gentle phrase-end pitch relax.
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
        syl_groups = [("aa", ["ɑː"])]
        warnings.append("Empty lyrics: defaulting to open vocalize 'ɑː'.")
    else:
        rep = align_lyrics_to_notes(lyrics_text, score_notes)
        warnings.extend(rep.warnings)

    # Pair syllables with note time intervals:
    # - Exact or melisma: 1 syllable per note; extra notes extend final vowel nucleus.
    # - Overflow (T04): subdivide the final note evenly across overflow syllables instead of dropping lyrics.
    paired: list[tuple[_ScoreNote, list[str], bool]] = []  # (note, ipa_tokens, is_melisma_ext)
    n_syl = len(syl_groups)
    n_notes = len(score_notes)
    if n_syl <= n_notes:
        for i, nt in enumerate(score_notes):
            if i < n_syl:
                paired.append((nt, syl_groups[i][1], False))
            else:
                _, prev_v, _ = _split_syllable_ipa(syl_groups[-1][1])
                ext_toks = [prev_v[-1]] if prev_v else [syl_groups[-1][1][-1]]
                paired.append((nt, ext_toks, True))
    else:
        for i in range(n_notes - 1):
            paired.append((score_notes[i], syl_groups[i][1], False))
        rem_syls = syl_groups[n_notes - 1 :]
        last_nt = score_notes[-1]
        sub_dur = (last_nt.end_sec - last_nt.start_sec) / float(len(rem_syls))
        for k, (_, toks) in enumerate(rem_syls):
            sub_nt = _ScoreNote(
                start_sec=last_nt.start_sec + k * sub_dur,
                end_sec=last_nt.start_sec + (k + 1) * sub_dur,
                pitch=last_nt.pitch,
                velocity=last_nt.velocity,
            )
            paired.append((sub_nt, toks, False))

    # Build contiguous phoneme spans with pre-beat onset anticipation & Finnish vowel-length weighting
    # Track per-span note metadata `(ipa, s0, s1, midi_pitch, vel, note_idx, is_phrase_start, is_phrase_end)`
    raw_spans: list[tuple[str, float, float, int, float, int, bool, bool]] = []
    prev_end_sec = 0.0

    for idx, (nt, toks, _is_ext) in enumerate(paired):
        onset, vowels, coda = _split_syllable_ipa(toks)
        note_dur = max(0.04, nt.end_sec - nt.start_sec)
        prev_end_nt = paired[idx - 1][0].end_sec if idx > 0 else -1.0
        next_start = paired[idx + 1][0].start_sec if idx + 1 < len(paired) else duration_sec
        has_preceding_rest = idx == 0 or (nt.start_sec - prev_end_nt) >= 0.06
        has_following_rest = (next_start - nt.end_sec) >= 0.06 or idx == len(paired) - 1

        # Subtle organic rubato jitter on internal syllable starts (+/- 10 ms at humanize=1.0)
        rubato = (rng.uniform(-0.010, 0.010) * hum) if (hum > 0.0 and not has_preceding_rest) else 0.0
        nt_start = max(0.0, nt.start_sec + rubato)
        nt_end = max(nt_start + 0.04, nt.end_sec)

        # 1. Pre-beat onset consonant anticipation (singers land the vowel on the musical beat
        # when preceded by a rest or open vowel; when preceded by a coda consonant, preserve
        # full consonant duration by extending cleanly into the start of this note — never crush
        # consonants down to 1-2 frames, BUG-014).
        onset_dur = 0.0
        if onset:
            base_onset = sum(_base_consonant_dur(c) for c in onset)
            if hum > 0.0:
                base_onset *= 1.0 + rng.uniform(-0.10, 0.12) * hum
            onset_dur = min(base_onset, note_dur * 0.36)
            prev_is_vowel = bool(raw_spans) and is_vowel_ipa(raw_spans[-1][0])
            anticipation = min(onset_dur, max_onset_anticipation_sec)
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

        # 2. Coda consonant duration (phoneme-class aware; geminates straddle syllable boundary)
        coda_dur = 0.0
        coda_spill_into_next = 0.0
        if coda:
            base_coda = sum(_base_consonant_dur(c) for c in coda)
            if hum > 0.0:
                base_coda *= 1.0 + rng.uniform(-0.08, 0.10) * hum
            coda_dur = min(base_coda, note_dur * 0.35)
            if idx + 1 < len(paired) and is_long_ipa(coda[-1]) and not has_following_rest:
                next_onset, _, _ = _split_syllable_ipa(paired[idx + 1][1])
                if not next_onset:
                    coda_spill_into_next = min(
                        0.060,
                        coda_dur * 0.5,
                        (paired[idx + 1][0].end_sec - paired[idx + 1][0].start_sec) * 0.22,
                    )

        # 3. Finnish phonemic vowel length contrast on open/final notes
        has_long_v = any(is_long_ipa(v) for v in vowels) or len(vowels) >= 2
        if has_following_rest and not has_long_v and not coda:
            eff_note_end = nt_start + max(0.06, note_dur * 0.74)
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
