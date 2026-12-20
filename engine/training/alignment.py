"""Pure-Python Finnish forced-alignment projection, IPA vocabulary & quality control (`WRK-005a`).

Zero heavy ML imports (`torch`/`torchaudio`/`modal`) so all unit tests and schema checks run
deterministically offline in `< 1 s`. Consumed directly by `engine/training/modal_align.py` on
Modal GPU workers and downstream `WRK-006` SVS dataset loaders.
"""
from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence

from engine.finnish import (
    FINNISH_VOWELS,
    extract_lyric_words,
    syllabify_word,
    word_to_ipa,
)

# ---------------------------------------------------------------------------
# 1. Canonical Finnish IPA Phoneme Vocabulary
# ---------------------------------------------------------------------------

PAD_TOKEN = "<pad>"
SIL_TOKEN = "<sil>"
SP_TOKEN = "<sp>"

_SHORT_VOWELS: tuple[str, ...] = ("ɑ", "e", "i", "o", "u", "y", "æ", "ø")
_LONG_VOWELS: tuple[str, ...] = tuple(v + "ː" for v in _SHORT_VOWELS)

_SHORT_CONSONANTS: tuple[str, ...] = (
    "b",
    "d",
    "f",
    "ɡ",
    "h",
    "j",
    "k",
    "l",
    "m",
    "n",
    "ŋ",
    "p",
    "r",
    "s",
    "ʃ",
    "t",
    "ʋ",
    "ʒ",
)
_GEMINATE_CONSONANTS: tuple[str, ...] = tuple(c + "ː" for c in _SHORT_CONSONANTS)

FINNISH_IPA_TOKENS: tuple[str, ...] = (
    (PAD_TOKEN, SIL_TOKEN, SP_TOKEN)
    + _SHORT_VOWELS
    + _LONG_VOWELS
    + _SHORT_CONSONANTS
    + _GEMINATE_CONSONANTS
)

FINNISH_IPA_VOCAB: dict[str, int] = {tok: idx for idx, tok in enumerate(FINNISH_IPA_TOKENS)}

_VOWEL_IPA: dict[str, str] = {
    "a": "ɑ",
    "e": "e",
    "i": "i",
    "o": "o",
    "u": "u",
    "y": "y",
    "ä": "æ",
    "ö": "ø",
    "å": "o",
}

_CONSONANT_IPA: dict[str, str] = {
    "b": "b",
    "d": "d",
    "f": "f",
    "g": "ɡ",
    "h": "h",
    "j": "j",
    "k": "k",
    "l": "l",
    "m": "m",
    "n": "n",
    "p": "p",
    "q": "k",
    "r": "r",
    "s": "s",
    "t": "t",
    "v": "ʋ",
    "w": "ʋ",
    "x": "ks",
    "z": "ts",
    "š": "ʃ",
    "ž": "ʒ",
}

_MMS_ROMANIZE: dict[str, str] = {
    "ä": "a",
    "ö": "o",
    "å": "o",
    "š": "s",
    "ž": "z",
}


def build_finnish_ipa_vocab() -> dict[str, Any]:
    """Return a JSON-serializable Finnish IPA vocabulary manifest for SVS training."""
    return {
        "version": 1,
        "language": "fi",
        "pad_token": PAD_TOKEN,
        "sil_token": SIL_TOKEN,
        "sp_token": SP_TOKEN,
        "size": len(FINNISH_IPA_TOKENS),
        "tokens": list(FINNISH_IPA_TOKENS),
        "token_to_id": dict(FINNISH_IPA_VOCAB),
    }


# ---------------------------------------------------------------------------
# 2. Orthography -> Romanized MMS_FA Targets + Exact IPA Unit Mapping
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class IpaUnit:
    """One canonical Finnish IPA phoneme linked back to its romanized character range."""

    ipa: str
    grapheme: str
    char_start: int  # inclusive index inside subword `mms_chars`
    char_end: int  # exclusive index inside subword `mms_chars`
    syllable_idx: int  # 0-based syllable index within the parent word
    sub_index: int = 0  # >0 only when 1 letter expands to multiple phonemes (`x -> k,s`, `z -> t,s`)
    sub_count: int = 1


@dataclass(frozen=True)
class AlignedSubwordSpec:
    """One contiguous alphabetic subword sent as a single token string to `MMS_FA`."""

    raw_subword: str
    mms_chars: str  # lowercase ASCII a-z aligned 1:1 with `raw_subword` letters
    units: tuple[IpaUnit, ...]


@dataclass(frozen=True)
class AlignedWordSpec:
    """One lyric word decomposed into alignment subwords, syllables, and canonical IPA."""

    word_idx: int
    word: str
    ipa: str
    syllables: tuple[str, ...]
    subwords: tuple[AlignedSubwordSpec, ...]

    @property
    def mms_char_count(self) -> int:
        return sum(len(sw.mms_chars) for sw in self.subwords)


def _romanize_finnish_letter(ch: str) -> str:
    low = ch.lower()
    if low in _MMS_ROMANIZE:
        return _MMS_ROMANIZE[low]
    if "a" <= low <= "z":
        return low
    raise ValueError(f"Unsupported Finnish letter for MMS_FA romanization: {ch!r}")


def _char_to_syllable_map(subword: str, syl_offset: int) -> list[int]:
    """Map every character index of a cleaned lowercase alphabetic subword to its syllable index."""
    syls = syllabify_word(subword)
    mapping: list[int] = []
    for rel_idx, syl in enumerate(syls):
        mapping.extend([syl_offset + rel_idx] * len(syl))
    if len(mapping) != len(subword):
        # Defensive fallback (should never happen for clean alphabetic Finnish subwords)
        return [syl_offset] * len(subword)
    return mapping


def _subword_to_spec(raw_part: str, syl_offset: int) -> tuple[AlignedSubwordSpec | None, int]:
    w = re.sub(r"[^a-zåäöšž]", "", raw_part.lower())
    if not w:
        return None, syl_offset

    syls = syllabify_word(w)
    syl_map = _char_to_syllable_map(w, syl_offset)
    next_syl_offset = syl_offset + len(syls)
    mms_chars = "".join(_romanize_finnish_letter(ch) for ch in w)

    units: list[IpaUnit] = []
    n = len(w)
    i = 0
    while i < n:
        ch = w[i]
        nxt = w[i + 1] if i + 1 < n else ""
        s_idx = syl_map[i]

        # Velar nasal rules: `ng` -> `ŋː` (intervocalic/final) or `ŋ` (before consonant); `nk` -> `ŋ` + `k`
        if ch == "n" and nxt == "g":
            after = w[i + 2] if i + 2 < n else ""
            ipa = "ŋː" if (not after or after in FINNISH_VOWELS) else "ŋ"
            units.append(IpaUnit(ipa=ipa, grapheme=w[i : i + 2], char_start=i, char_end=i + 2, syllable_idx=s_idx))
            i += 2
            continue
        if ch == "n" and nxt == "k":
            units.append(IpaUnit(ipa="ŋ", grapheme=ch, char_start=i, char_end=i + 1, syllable_idx=s_idx))
            i += 1
            continue

        # Long vowel or geminate consonant (`aa -> ɑː`, `ää -> æː`, `ss -> sː`, `kk -> kː`)
        if nxt == ch:
            if ch in _VOWEL_IPA:
                units.append(
                    IpaUnit(
                        ipa=_VOWEL_IPA[ch] + "ː",
                        grapheme=w[i : i + 2],
                        char_start=i,
                        char_end=i + 2,
                        syllable_idx=s_idx,
                    )
                )
                i += 2
                continue
            if ch in _CONSONANT_IPA and ch not in ("x", "z"):
                units.append(
                    IpaUnit(
                        ipa=_CONSONANT_IPA[ch] + "ː",
                        grapheme=w[i : i + 2],
                        char_start=i,
                        char_end=i + 2,
                        syllable_idx=s_idx,
                    )
                )
                i += 2
                continue

        # Single letter (including 2-phoneme `x -> k+s`, `z -> t+s`)
        if ch == "x":
            units.append(IpaUnit(ipa="k", grapheme=ch, char_start=i, char_end=i + 1, syllable_idx=s_idx, sub_index=0, sub_count=2))
            units.append(IpaUnit(ipa="s", grapheme=ch, char_start=i, char_end=i + 1, syllable_idx=s_idx, sub_index=1, sub_count=2))
        elif ch == "z":
            units.append(IpaUnit(ipa="t", grapheme=ch, char_start=i, char_end=i + 1, syllable_idx=s_idx, sub_index=0, sub_count=2))
            units.append(IpaUnit(ipa="s", grapheme=ch, char_start=i, char_end=i + 1, syllable_idx=s_idx, sub_index=1, sub_count=2))
        elif ch in _VOWEL_IPA:
            units.append(IpaUnit(ipa=_VOWEL_IPA[ch], grapheme=ch, char_start=i, char_end=i + 1, syllable_idx=s_idx))
        elif ch == "c":
            ipa = "s" if nxt in ("e", "i", "y", "ä", "ö") else "k"
            units.append(IpaUnit(ipa=ipa, grapheme=ch, char_start=i, char_end=i + 1, syllable_idx=s_idx))
        else:
            ipa = _CONSONANT_IPA.get(ch, ch)
            units.append(IpaUnit(ipa=ipa, grapheme=ch, char_start=i, char_end=i + 1, syllable_idx=s_idx))
        i += 1

    return AlignedSubwordSpec(raw_subword=w, mms_chars=mms_chars, units=tuple(units)), next_syl_offset


def word_to_ipa_units(word: str) -> tuple[IpaUnit, ...]:
    """Return the flat tuple of `IpaUnit`s for a single Finnish word (concat IPA == `word_to_ipa(word)`)."""
    spec = prepare_alignment_word(word, word_idx=0)
    if spec is None:
        return ()
    out: list[IpaUnit] = []
    for sw in spec.subwords:
        out.extend(sw.units)
    return tuple(out)


def prepare_alignment_word(word: str, *, word_idx: int) -> AlignedWordSpec | None:
    """Build an `AlignedWordSpec` for one Finnish word, splitting hyphen/apostrophe hiatus cleanly."""
    cleaned = word.strip()
    if not cleaned:
        return None
    parts = [p for p in re.split(r"[-'’]+", cleaned) if p]
    subwords: list[AlignedSubwordSpec] = []
    syl_offset = 0
    for part in parts:
        sw, syl_offset = _subword_to_spec(part, syl_offset)
        if sw is not None:
            subwords.append(sw)
    if not subwords:
        return None

    syls = syllabify_word(cleaned)
    ipa = "".join(u.ipa for sw in subwords for u in sw.units)
    expected_ipa = word_to_ipa(cleaned)
    if ipa != expected_ipa:
        raise AssertionError(f"IPA bijection mismatch for {word!r}: {ipa!r} != {expected_ipa!r}")

    return AlignedWordSpec(
        word_idx=word_idx,
        word=cleaned,
        ipa=ipa,
        syllables=syls,
        subwords=tuple(subwords),
    )


def prepare_alignment_words(text: str) -> list[AlignedWordSpec]:
    """Parse transcript text into ordered `AlignedWordSpec` entries ready for `MMS_FA`."""
    out: list[AlignedWordSpec] = []
    for raw_word in extract_lyric_words(text):
        spec = prepare_alignment_word(raw_word, word_idx=len(out))
        if spec is not None:
            out.append(spec)
    return out


def build_mms_subword_transcript(words: Sequence[AlignedWordSpec]) -> list[str]:
    """Return the flat list of romanized ASCII subword strings for `MMS_FA` tokenization."""
    return [sw.mms_chars for w in words for sw in w.subwords]


# ---------------------------------------------------------------------------
# 3. CTC Character Spans -> Contiguous Gap-Free IPA Phoneme & Word Spans
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CharSpan:
    """One aligned character span emitted by `torchaudio.functional.merge_tokens`."""

    char: str
    start_sec: float
    end_sec: float
    score: float


@dataclass
class PhonemeSpan:
    """One contiguous phoneme (or `<sil>`) segment in seconds."""

    ipa: str
    grapheme: str
    start_sec: float
    end_sec: float
    score: float
    word_idx: int  # -1 for `<sil>`
    syllable_idx: int  # -1 for `<sil>`

    def to_dict(self) -> dict[str, Any]:
        return {
            "ipa": self.ipa,
            "grapheme": self.grapheme,
            "start_sec": round(float(self.start_sec), 5),
            "end_sec": round(float(self.end_sec), 5),
            "score": round(float(self.score), 4),
            "word_idx": int(self.word_idx),
            "syllable_idx": int(self.syllable_idx),
        }


@dataclass(frozen=True)
class WordSpan:
    """Word-level span aggregated from projected phoneme spans."""

    word_idx: int
    word: str
    ipa: str
    syllables: tuple[str, ...]
    start_sec: float
    end_sec: float
    score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "word_idx": int(self.word_idx),
            "word": self.word,
            "ipa": self.ipa,
            "syllables": list(self.syllables),
            "start_sec": round(float(self.start_sec), 5),
            "end_sec": round(float(self.end_sec), 5),
            "score": round(float(self.score), 4),
        }


def validate_phoneme_timeline(
    phonemes: Sequence[PhonemeSpan | Mapping[str, Any]],
    duration_sec: float,
    *,
    tol_sec: float = 1e-4,
) -> None:
    """Enforce ALN-2: contiguous, strictly monotonic timeline `[0.0, duration_sec]` over known IPA vocab."""
    if not math.isfinite(duration_sec) or duration_sec <= 0.0:
        raise ValueError(f"duration_sec must be finite and > 0, got {duration_sec}")
    if not phonemes:
        raise ValueError("Phoneme timeline must not be empty")

    prev_end: float | None = None
    for idx, item in enumerate(phonemes):
        if isinstance(item, Mapping):
            ipa = str(item["ipa"])
            s = float(item["start_sec"])
            e = float(item["end_sec"])
        else:
            ipa = item.ipa
            s = float(item.start_sec)
            e = float(item.end_sec)

        if ipa not in FINNISH_IPA_VOCAB:
            raise ValueError(f"Phoneme index {idx} has unknown IPA token {ipa!r}")
        if not (math.isfinite(s) and math.isfinite(e)) or e <= s:
            raise ValueError(f"Phoneme index {idx} ({ipa!r}) has non-positive span [{s}, {e}]")
        if idx == 0 and abs(s - 0.0) > tol_sec:
            raise ValueError(f"Timeline must start at 0.0s, got {s}")
        if prev_end is not None and abs(s - prev_end) > tol_sec:
            raise ValueError(f"Timeline gap/overlap at index {idx}: prev_end={prev_end}, start={s}")
        prev_end = e

    assert prev_end is not None
    if abs(prev_end - duration_sec) > tol_sec:
        raise ValueError(f"Timeline must end at duration_sec={duration_sec}, got {prev_end}")


def _resolve_zero_width_runs(spans: list[PhonemeSpan], duration_sec: float) -> None:
    """Ensure every span has strictly positive width while preserving exact contiguity."""
    n = len(spans)
    i = 0
    while i < n:
        if spans[i].end_sec > spans[i].start_sec + 1e-6:
            i += 1
            continue
        # Found a zero-width run [i..j]
        j = i
        while j + 1 < n and spans[j + 1].end_sec <= spans[j + 1].start_sec + 1e-6:
            j += 1
        run_len = j - i + 1
        # Borrow tiny room from immediate neighbors if available
        left_borrow = 0.0
        right_borrow = 0.0
        target_slice = 0.002 * run_len
        if i > 0:
            left_avail = max(0.0, (spans[i - 1].end_sec - spans[i - 1].start_sec) * 0.25)
            left_borrow = min(target_slice * 0.5, left_avail)
        if j + 1 < n:
            right_avail = max(0.0, (spans[j + 1].end_sec - spans[j + 1].start_sec) * 0.25)
            right_borrow = min(target_slice - left_borrow, right_avail)
        if left_borrow + right_borrow <= 1e-6 and i > 0:
            left_borrow = (spans[i - 1].end_sec - spans[i - 1].start_sec) * 0.5
        if left_borrow + right_borrow <= 1e-6 and j + 1 < n:
            right_borrow = (spans[j + 1].end_sec - spans[j + 1].start_sec) * 0.5

        start_bound = spans[i].start_sec - left_borrow
        end_bound = spans[j].end_sec + right_borrow
        if i > 0:
            spans[i - 1].end_sec = start_bound
        else:
            start_bound = 0.0
        if j + 1 < n:
            spans[j + 1].start_sec = end_bound
        else:
            end_bound = duration_sec

        step = (end_bound - start_bound) / float(run_len)
        for k in range(run_len):
            spans[i + k].start_sec = start_bound + k * step
            spans[i + k].end_sec = start_bound + (k + 1) * step
        i = j + 1


def project_char_spans_to_ipa(
    words: Sequence[AlignedWordSpec],
    char_spans: Sequence[CharSpan],
    duration_sec: float,
    *,
    min_sil_sec: float = 0.08,
    max_intra_word_gap_sec: float = 0.28,
    edge_sil_sec: float = 0.005,
    frame_sec: float = 0.02,
) -> tuple[list[PhonemeSpan], list[WordSpan], dict[str, float]]:
    """Project character-level CTC spans onto a contiguous Finnish IPA phoneme timeline.

    Returns `(phonemes, word_spans, raw_stats)` where `raw_stats` carries `collapsed_ratio`
    and `speech_coverage` computed from pre-expansion CTC spans for accurate QC scoring.
    """
    if not math.isfinite(duration_sec) or duration_sec <= 0.0:
        raise ValueError(f"duration_sec must be finite and > 0, got {duration_sec}")
    if not words:
        raise ValueError("Cannot project alignment for an empty word list")

    expected_chars = sum(w.mms_char_count for w in words)
    if len(char_spans) != expected_chars:
        raise ValueError(
            f"Character span count mismatch: expected {expected_chars} chars across {len(words)} words, "
            f"got {len(char_spans)}"
        )

    # 1. Project each word/subword's IpaUnits onto raw CTC intervals
    raw_items: list[tuple[PhonemeSpan, float]] = []  # (span, raw_ctc_dur)
    cursor = 0
    for w_spec in words:
        for sw in w_spec.subwords:
            sw_len = len(sw.mms_chars)
            sw_spans = char_spans[cursor : cursor + sw_len]
            cursor += sw_len
            for idx_c, (exp_ch, sp) in enumerate(zip(sw.mms_chars, sw_spans)):
                if sp.char.lower() != exp_ch:
                    raise ValueError(
                        f"Char mismatch in word {w_spec.word!r} subword {sw.mms_chars!r}[{idx_c}]: "
                        f"expected {exp_ch!r}, got {sp.char!r}"
                    )

            for unit in sw.units:
                u_spans = sw_spans[unit.char_start : unit.char_end]
                raw_s = max(0.0, min(duration_sec, float(u_spans[0].start_sec)))
                raw_e = max(raw_s, min(duration_sec, float(u_spans[-1].end_sec)))
                if unit.sub_count > 1:
                    seg_dur = (raw_e - raw_s) / float(unit.sub_count)
                    raw_s = raw_s + seg_dur * unit.sub_index
                    raw_e = raw_s + seg_dur
                score = sum(float(s.score) for s in u_spans) / float(len(u_spans))
                raw_dur = max(0.0, raw_e - raw_s)
                raw_items.append(
                    (
                        PhonemeSpan(
                            ipa=unit.ipa,
                            grapheme=unit.grapheme,
                            start_sec=raw_s,
                            end_sec=raw_e,
                            score=score,
                            word_idx=w_spec.word_idx,
                            syllable_idx=unit.syllable_idx,
                        ),
                        raw_dur,
                    )
                )

    if not raw_items:
        raise ValueError("No IPA units produced from words")

    # Pre-expansion coverage & score stats (collapsed_ratio is measured post-expansion
    # because CTC models naturally emit 1-frame spikes separated by blanks)
    first_raw_s = raw_items[0][0].start_sec
    last_raw_e = raw_items[-1][0].end_sec
    speech_coverage = max(0.0, min(1.0, (last_raw_e - first_raw_s) / duration_sec))
    raw_mean_score = sum(p.score for p, _ in raw_items) / float(len(raw_items))

    # 2. Build contiguous timeline `[0.0, duration_sec]` inserting `<sil>` at pauses
    timeline: list[PhonemeSpan] = []

    first_p = raw_items[0][0]
    if first_p.start_sec >= edge_sil_sec:
        timeline.append(
            PhonemeSpan(
                ipa=SIL_TOKEN,
                grapheme="",
                start_sec=0.0,
                end_sec=first_p.start_sec,
                score=1.0,
                word_idx=-1,
                syllable_idx=-1,
            )
        )
    else:
        first_p.start_sec = 0.0
        first_p.end_sec = max(first_p.end_sec, first_p.start_sec)

    timeline.append(first_p)

    for curr_p, _ in raw_items[1:]:
        prev_p = timeline[-1]
        gap = curr_p.start_sec - prev_p.end_sec
        same_word = prev_p.word_idx == curr_p.word_idx

        if same_word:
            if gap >= max_intra_word_gap_sec:
                timeline.append(
                    PhonemeSpan(
                        ipa=SIL_TOKEN,
                        grapheme="",
                        start_sec=prev_p.end_sec,
                        end_sec=curr_p.start_sec,
                        score=1.0,
                        word_idx=-1,
                        syllable_idx=-1,
                    )
                )
            else:
                mid = max(prev_p.start_sec, min(curr_p.end_sec, 0.5 * (prev_p.end_sec + curr_p.start_sec)))
                prev_p.end_sec = mid
                curr_p.start_sec = mid
                curr_p.end_sec = max(curr_p.end_sec, mid)
        else:
            if gap >= min_sil_sec:
                timeline.append(
                    PhonemeSpan(
                        ipa=SIL_TOKEN,
                        grapheme="",
                        start_sec=prev_p.end_sec,
                        end_sec=curr_p.start_sec,
                        score=1.0,
                        word_idx=-1,
                        syllable_idx=-1,
                    )
                )
            else:
                mid = max(prev_p.start_sec, min(curr_p.end_sec, 0.5 * (prev_p.end_sec + curr_p.start_sec)))
                prev_p.end_sec = mid
                curr_p.start_sec = mid
                curr_p.end_sec = max(curr_p.end_sec, mid)

        timeline.append(curr_p)

    last_p = timeline[-1]
    if duration_sec - last_p.end_sec >= edge_sil_sec:
        timeline.append(
            PhonemeSpan(
                ipa=SIL_TOKEN,
                grapheme="",
                start_sec=last_p.end_sec,
                end_sec=duration_sec,
                score=1.0,
                word_idx=-1,
                syllable_idx=-1,
            )
        )
    else:
        last_p.end_sec = duration_sec

    _resolve_zero_width_runs(timeline, duration_sec)
    validate_phoneme_timeline(timeline, duration_sec)

    non_sil = [p for p in timeline if p.word_idx >= 0]
    collapsed_thresh = max(frame_sec, 0.022) + 1e-4
    n_collapsed = sum(1 for p in non_sil if (p.end_sec - p.start_sec) <= collapsed_thresh)
    collapsed_ratio = float(n_collapsed) / float(max(1, len(non_sil)))

    # 3. Aggregate word-level spans directly from projected phonemes
    by_word: dict[int, list[PhonemeSpan]] = {}
    for p in timeline:
        if p.word_idx >= 0:
            by_word.setdefault(p.word_idx, []).append(p)

    word_spans: list[WordSpan] = []
    for w_spec in words:
        w_ph = by_word.get(w_spec.word_idx, [])
        if not w_ph:
            continue
        w_score = sum(p.score for p in w_ph) / float(len(w_ph))
        word_spans.append(
            WordSpan(
                word_idx=w_spec.word_idx,
                word=w_spec.word,
                ipa=w_spec.ipa,
                syllables=w_spec.syllables,
                start_sec=w_ph[0].start_sec,
                end_sec=w_ph[-1].end_sec,
                score=w_score,
            )
        )

    raw_stats = {
        "mean_score": round(raw_mean_score, 4),
        "speech_coverage": round(speech_coverage, 4),
        "collapsed_ratio": round(collapsed_ratio, 4),
    }
    return timeline, word_spans, raw_stats


# ---------------------------------------------------------------------------
# 4. Quality Control (Non-Destructive) & F0 Summary Stats
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AlignmentQuality:
    """Structured QC report attached to every aligned clip in `manifest.jsonl`."""

    mean_score: float
    min_word_score: float
    speech_coverage: float
    collapsed_ratio: float
    voiced_ratio: float
    median_f0_hz: float
    p5_f0_hz: float
    p95_f0_hz: float
    ok: bool
    reject_reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["reject_reasons"] = list(self.reject_reasons)
        return d


def summarize_f0_contour(f0_hz: Sequence[float]) -> dict[str, float]:
    """Compute voiced ratio and 5th/50th/95th percentiles of positive F0 values (Hz)."""
    vals = [float(x) for x in f0_hz]
    if not vals:
        return {"voiced_ratio": 0.0, "median_f0_hz": 0.0, "p5_f0_hz": 0.0, "p95_f0_hz": 0.0}
    voiced = sorted(x for x in vals if math.isfinite(x) and x > 0.0)
    voiced_ratio = float(len(voiced)) / float(len(vals))
    if not voiced:
        return {"voiced_ratio": 0.0, "median_f0_hz": 0.0, "p5_f0_hz": 0.0, "p95_f0_hz": 0.0}

    def _pct(sorted_xs: list[float], q: float) -> float:
        pos = q * (len(sorted_xs) - 1)
        lo = int(math.floor(pos))
        hi = min(len(sorted_xs) - 1, lo + 1)
        frac = pos - lo
        return sorted_xs[lo] * (1.0 - frac) + sorted_xs[hi] * frac

    return {
        "voiced_ratio": round(voiced_ratio, 4),
        "median_f0_hz": round(_pct(voiced, 0.50), 2),
        "p5_f0_hz": round(_pct(voiced, 0.05), 2),
        "p95_f0_hz": round(_pct(voiced, 0.95), 2),
    }


def evaluate_alignment_quality(
    *,
    raw_stats: Mapping[str, float],
    word_spans: Sequence[WordSpan],
    f0_hz: Sequence[float],
    min_mean_score: float = 0.25,
    min_speech_coverage: float = 0.15,
    max_collapsed_ratio: float = 0.50,
    min_voiced_ratio: float = 0.15,
) -> AlignmentQuality:
    """Evaluate clip alignment + F0 quality against ALN-3 thresholds without deleting rejects."""
    mean_score = float(raw_stats.get("mean_score", 0.0))
    speech_coverage = float(raw_stats.get("speech_coverage", 0.0))
    collapsed_ratio = float(raw_stats.get("collapsed_ratio", 1.0))
    min_word_score = min((float(w.score) for w in word_spans), default=0.0)
    f0_stats = summarize_f0_contour(f0_hz)
    voiced_ratio = f0_stats["voiced_ratio"]

    reasons: list[str] = []
    if mean_score < min_mean_score:
        reasons.append("low_align_score")
    if speech_coverage < min_speech_coverage:
        reasons.append("low_speech_coverage")
    if collapsed_ratio > max_collapsed_ratio:
        reasons.append("high_collapsed_ratio")
    if voiced_ratio < min_voiced_ratio:
        reasons.append("low_voiced_ratio")

    return AlignmentQuality(
        mean_score=round(mean_score, 4),
        min_word_score=round(min_word_score, 4),
        speech_coverage=round(speech_coverage, 4),
        collapsed_ratio=round(collapsed_ratio, 4),
        voiced_ratio=voiced_ratio,
        median_f0_hz=f0_stats["median_f0_hz"],
        p5_f0_hz=f0_stats["p5_f0_hz"],
        p95_f0_hz=f0_stats["p95_f0_hz"],
        ok=len(reasons) == 0,
        reject_reasons=tuple(reasons),
    )


def summarize_alignment_records(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate dataset-wide alignment metrics, reject reasons, source breakdown, and phoneme histogram."""
    total = len(records)
    passed = 0
    failed = 0
    reject_counts: dict[str, int] = {}
    by_source: dict[str, dict[str, int]] = {}
    phoneme_counts: dict[str, int] = {}
    scores: list[float] = []
    total_dur_sec = 0.0
    ok_dur_sec = 0.0

    for rec in records:
        dur = float(rec.get("duration_sec", 0.0))
        total_dur_sec += dur
        src = str(rec.get("source", "unknown"))
        src_bucket = by_source.setdefault(src, {"total": 0, "ok": 0, "rejected": 0})
        src_bucket["total"] += 1

        q = rec.get("quality") or {}
        is_ok = bool(q.get("ok", False))
        if is_ok:
            passed += 1
            ok_dur_sec += dur
            src_bucket["ok"] += 1
            scores.append(float(q.get("mean_score", 0.0)))
            for ph in rec.get("phonemes") or []:
                tok = str(ph.get("ipa", ""))
                if tok:
                    phoneme_counts[tok] = phoneme_counts.get(tok, 0) + 1
        else:
            failed += 1
            src_bucket["rejected"] += 1
            for reason in q.get("reject_reasons") or ["alignment_error"]:
                r_key = str(reason)
                reject_counts[r_key] = reject_counts.get(r_key, 0) + 1

    mean_ok_score = (sum(scores) / float(len(scores))) if scores else 0.0
    return {
        "total_clips": total,
        "ok_clips": passed,
        "rejected_clips": failed,
        "pass_rate": round(passed / float(max(1, total)), 4),
        "total_hours": round(total_dur_sec / 3600.0, 3),
        "ok_hours": round(ok_dur_sec / 3600.0, 3),
        "mean_ok_align_score": round(mean_ok_score, 4),
        "reject_reasons": dict(sorted(reject_counts.items())),
        "by_source": dict(sorted(by_source.items())),
        "phoneme_histogram": dict(sorted(phoneme_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
    }
