"""Deterministic Finnish syllabifier, IPA G2P, lyric-note alignment guard & auto key-detector.

Pure Python stdlib (zero heavy ML dependencies, < 1 ms execution) so it runs identically
inside the local studio UI, offline unit tests, and Modal SVS training workers.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

# ---------------------------------------------------------------------------
# Finnish Phonology Constants
# ---------------------------------------------------------------------------

FINNISH_VOWELS = frozenset("aeiouyäöå")

# 15 closing diphthongs (valid in any syllable)
CLOSING_DIPHTHONGS = frozenset(
    {
        "ai",
        "ei",
        "oi",
        "ui",
        "yi",
        "äi",
        "öi",
        "au",
        "eu",
        "iu",
        "ou",
        "ey",
        "iy",
        "äy",
        "öy",
    }
)

# 3 opening diphthongs (diphthong in initial syllable; hiatus in non-initial syllables like `pil-vi-en`)
OPENING_DIPHTHONGS = frozenset({"ie", "uo", "yö"})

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

_TAG_RE = re.compile(r"\[[^\]]*\]")
_WORD_RE = re.compile(r"[A-Za-zÅÄÖåäöŠšŽž]+(?:['’-][A-Za-zÅÄÖåäöŠšŽž]+)*")


# ---------------------------------------------------------------------------
# 1. Finnish Syllabification
# ---------------------------------------------------------------------------


def _is_valid_vowel_pair(pair: str, *, is_initial_nucleus: bool) -> bool:
    if len(pair) != 2:
        return False
    if pair[0] == pair[1]:
        return True  # Long vowel (aa, ee, ii, oo, uu, yy, ää, öö)
    if pair in CLOSING_DIPHTHONGS:
        return True
    if is_initial_nucleus and pair in OPENING_DIPHTHONGS:
        return True
    return False


def _syllabify_simple_subword(subword: str) -> tuple[str, ...]:
    """Syllabify a single Finnish alphabetic subword (no hyphens/apostrophes)."""
    if not subword:
        return ()
    w = subword.lower()
    n = len(w)

    # Step 1: Collect contiguous vowel runs
    runs: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if w[i] in FINNISH_VOWELS:
            start = i
            while i < n and w[i] in FINNISH_VOWELS:
                i += 1
            runs.append((start, i))
        else:
            i += 1

    if not runs:
        return (subword,)

    # Step 2: Segment each vowel run into syllable nuclei left-to-right
    nuclei: list[tuple[int, int]] = []
    for run_idx, (r_start, r_end) in enumerate(runs):
        pos = r_start
        while pos < r_end:
            is_initial = run_idx == 0 and pos == r_start
            if pos + 1 < r_end and _is_valid_vowel_pair(w[pos : pos + 2], is_initial_nucleus=is_initial):
                nuclei.append((pos, pos + 2))
                pos += 2
            else:
                nuclei.append((pos, pos + 1))
                pos += 1

    # Step 3: Place syllable boundaries between adjacent nuclei
    boundaries: list[int] = [0]
    for idx in range(len(nuclei) - 1):
        gap_start = nuclei[idx][1]
        gap_end = nuclei[idx + 1][0]
        if gap_start == gap_end:
            # Vowel hiatus: split directly between nuclei
            boundaries.append(gap_start)
        else:
            # Finnish CV rule: exactly one consonant begins the next syllable
            boundaries.append(gap_end - 1)
    boundaries.append(n)

    return tuple(subword[boundaries[k] : boundaries[k + 1]] for k in range(len(boundaries) - 1))


def syllabify_word(word: str) -> tuple[str, ...]:
    """Split a Finnish word (including hyphenated or apostrophe forms like `vaa'an`) into syllables."""
    cleaned = word.strip()
    if not cleaned:
        return ()
    parts = re.split(r"[-'’]+", cleaned)
    out: list[str] = []
    for part in parts:
        # Strip non-letter edges if caller passed punctuation directly
        letters = re.sub(r"[^A-Za-zÅÄÖåäöŠšŽž]", "", part)
        if letters:
            out.extend(_syllabify_simple_subword(letters))
    return tuple(out)


def extract_lyric_words(text: str) -> list[str]:
    """Extract clean lyric words from text, stripping `[Chorus]`-style section tags and punctuation."""
    no_tags = _TAG_RE.sub(" ", text)
    return _WORD_RE.findall(no_tags)


def syllabify_text(text: str) -> list[str]:
    """Return the flat ordered list of Finnish syllables for all lyric words in `text`."""
    syllables: list[str] = []
    for word in extract_lyric_words(text):
        syllables.extend(syllabify_word(word))
    return syllables


# ---------------------------------------------------------------------------
# 2. Finnish Orthographic -> IPA G2P
# ---------------------------------------------------------------------------


def _map_single_letter(ch: str, next_ch: str) -> str:
    if ch in _VOWEL_IPA:
        return _VOWEL_IPA[ch]
    if ch == "c":
        return "s" if next_ch in ("e", "i", "y", "ä", "ö") else "k"
    return _CONSONANT_IPA.get(ch, ch)


def _subword_to_ipa(subword: str) -> str:
    w = re.sub(r"[^a-zåäöšž]", "", subword.lower())
    n = len(w)
    out: list[str] = []
    i = 0
    while i < n:
        ch = w[i]
        nxt = w[i + 1] if i + 1 < n else ""

        # Velar nasal rules: `ng` -> `ŋː` (intervocalic/final) or `ŋ` (before consonant); `nk` -> `ŋ` + `k`
        if ch == "n" and nxt == "g":
            after = w[i + 2] if i + 2 < n else ""
            out.append("ŋː" if (not after or after in FINNISH_VOWELS) else "ŋ")
            i += 2
            continue
        if ch == "n" and nxt == "k":
            out.append("ŋ")
            i += 1
            continue

        # Long vowel or geminate consonant (`aa -> ɑː`, `ss -> sː`, `kk -> kː`)
        if nxt == ch:
            if ch in _VOWEL_IPA:
                out.append(_VOWEL_IPA[ch] + "ː")
                i += 2
                continue
            if ch in _CONSONANT_IPA and ch not in ("x", "z"):
                out.append(_CONSONANT_IPA[ch] + "ː")
                i += 2
                continue

        out.append(_map_single_letter(ch, nxt))
        i += 1
    return "".join(out)


def word_to_ipa(word: str) -> str:
    """Convert a Finnish word to IPA, preserving vowel length, geminates, `ä/ö/y`, and `ng/nk`."""
    parts = [p for p in re.split(r"[-'’]+", word.strip()) if p]
    return "".join(_subword_to_ipa(p) for p in parts)


def syllabify_with_ipa(word: str) -> tuple[tuple[str, str], ...]:
    """Return `((syllable_text, syllable_ipa), ...)` with cross-syllable `ng`/`nk` assimilation."""
    syls = syllabify_word(word)
    if not syls:
        return ()
    lows = [s.lower() for s in syls]
    ipas: list[str] = []
    for idx, syl_l in enumerate(lows):
        prev_l = lows[idx - 1] if idx > 0 else ""
        next_l = lows[idx + 1] if idx + 1 < len(lows) else ""

        # Handle syllable-boundary velar nasal assimilation (`kan-gas` -> `kɑŋ` + `ŋɑs`; `pank-ki` -> `pɑŋk` + `ki`)
        seg = syl_l
        prefix_ipa = ""
        suffix_ipa = ""
        if prev_l.endswith("n") and seg.startswith("g"):
            prefix_ipa = "ŋ"
            seg = seg[1:]
        if seg.endswith("n") and (next_l.startswith("g") or next_l.startswith("k")):
            suffix_ipa = "ŋ"
            seg = seg[:-1]

        ipas.append(prefix_ipa + _subword_to_ipa(seg) + suffix_ipa)
    return tuple(zip(syls, ipas))


def text_to_ipa(text: str) -> str:
    """Convert Finnish lyric text (stripping `[Chorus]` tags) into space-separated IPA words."""
    return " ".join(word_to_ipa(w) for w in extract_lyric_words(text))


# ---------------------------------------------------------------------------
# 3. Syllable-to-Note Alignment Guard (T04)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SyllableNotePair:
    note_index: int
    syllable: str
    ipa: str
    is_melisma_extension: bool = False


@dataclass(frozen=True)
class AlignmentReport:
    status: str  # "exact" | "melisma_ok" | "overflow_warning" | "empty"
    syllable_count: int
    note_count: int
    ratio: float
    pairs: tuple[SyllableNotePair, ...]
    overflow_syllables: tuple[str, ...]
    warnings: tuple[str, ...]


def align_lyrics_to_notes(lyrics_text: str, notes: Sequence[Any]) -> AlignmentReport:
    """Align syllabified Finnish lyrics to melody notes and warn if syllables outnumber notes."""
    syl_ipa_pairs: list[tuple[str, str]] = []
    for word in extract_lyric_words(lyrics_text):
        syl_ipa_pairs.extend(syllabify_with_ipa(word))

    n_syl = len(syl_ipa_pairs)
    n_notes = len(notes)

    if n_syl == 0 or n_notes == 0:
        warnings = []
        if n_syl == 0:
            warnings.append("Lyrics contain zero singable syllables (after stripping section tags).")
        if n_notes == 0:
            warnings.append("Melody contains zero guide notes.")
        return AlignmentReport(
            status="empty",
            syllable_count=n_syl,
            note_count=n_notes,
            ratio=0.0,
            pairs=(),
            overflow_syllables=tuple(s for s, _ in syl_ipa_pairs),
            warnings=tuple(warnings),
        )

    ratio = n_syl / n_notes
    pairs: list[SyllableNotePair] = []
    if n_syl <= n_notes:
        for idx in range(n_notes):
            if idx < n_syl:
                syl, ipa = syl_ipa_pairs[idx]
                pairs.append(SyllableNotePair(note_index=idx, syllable=syl, ipa=ipa, is_melisma_extension=False))
            else:
                # Sustain final syllable across remaining melisma notes
                syl, ipa = syl_ipa_pairs[-1]
                pairs.append(SyllableNotePair(note_index=idx, syllable=syl, ipa=ipa, is_melisma_extension=True))
        status = "exact" if n_syl == n_notes else "melisma_ok"
        return AlignmentReport(
            status=status,
            syllable_count=n_syl,
            note_count=n_notes,
            ratio=round(ratio, 3),
            pairs=tuple(pairs),
            overflow_syllables=(),
            warnings=(),
        )

    # Overflow: more syllables than guide notes -> warn before burning GPU time!
    for idx in range(n_notes):
        syl, ipa = syl_ipa_pairs[idx]
        pairs.append(SyllableNotePair(note_index=idx, syllable=syl, ipa=ipa, is_melisma_extension=False))
    overflow = tuple(s for s, _ in syl_ipa_pairs[n_notes:])
    msg = (
        f"Syllable overflow: {n_syl} syllables for {n_notes} guide notes (ratio {ratio:.2f}x; "
        f"{len(overflow)} extra syllables). Add guide notes or trim lyrics to avoid vocal stuttering."
    )
    return AlignmentReport(
        status="overflow_warning",
        syllable_count=n_syl,
        note_count=n_notes,
        ratio=round(ratio, 3),
        pairs=tuple(pairs),
        overflow_syllables=overflow,
        warnings=(msg,),
    )


# ---------------------------------------------------------------------------
# 4. Automatic Key Detector (Duration-Weighted Krumhansl-Schmuckler)
# ---------------------------------------------------------------------------

# Krumhansl-Kessler (1990) tonal hierarchy profiles
_MAJOR_PROFILE: tuple[float, ...] = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
_MINOR_PROFILE: tuple[float, ...] = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)

_MAJOR_SCALE_PCS = frozenset({0, 2, 4, 5, 7, 9, 11})
_MINOR_SCALE_PCS = frozenset({0, 2, 3, 5, 7, 8, 10})

_MAJOR_NAMES: tuple[str, ...] = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_MINOR_NAMES: tuple[str, ...] = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B")


@dataclass(frozen=True)
class KeyEstimate:
    key: str  # e.g. "C# major", "A minor"
    root: str  # e.g. "C#"
    mode: str  # "major" | "minor"
    tonic_pc: int  # 0..11
    correlation: float
    confidence: float  # margin over second-best candidate
    in_scale_ratio: float
    runners_up: tuple[tuple[str, float], ...]


def _extract_pitch_duration(item: Any) -> tuple[int, float]:
    if isinstance(item, int) and not isinstance(item, bool):
        pitch, dur = item, 1.0
    elif isinstance(item, (tuple, list)) and len(item) >= 2:
        pitch, dur = int(item[0]), float(item[1])
    elif isinstance(item, Mapping):
        if "pitch" not in item:
            raise ValueError(f"Note mapping missing `pitch`: {item!r}")
        pitch = int(item["pitch"])
        raw_dur = (
            item.get("dur_beats")
            if "dur_beats" in item
            else item.get("duration_ticks", item.get("duration_sec", item.get("duration", 1.0)))
        )
        dur = float(raw_dur)
    elif hasattr(item, "pitch"):
        pitch = int(getattr(item, "pitch"))
        raw_dur = getattr(item, "dur_beats", getattr(item, "duration_sec", getattr(item, "duration_ticks", 1.0)))
        dur = float(raw_dur)
    else:
        raise ValueError(f"Unsupported note representation: {item!r}")

    if not (0 <= pitch <= 127):
        raise ValueError(f"MIDI pitch must be in [0, 127], got {pitch}")
    if not math.isfinite(dur) or dur <= 0:
        raise ValueError(f"Note duration must be finite and > 0, got {dur}")
    return pitch, dur


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0.0 or dy == 0.0:
        return 0.0
    return num / (dx * dy)


def detect_key(notes: Sequence[Any]) -> KeyEstimate:
    """Detect the most likely musical key (`"<Root> major|minor"`) from MIDI notes.

    Uses duration-weighted 12-bin pitch-class histogram correlated against all 24
    Krumhansl-Kessler major/minor tonal profiles, with a small diatonic coverage tie-breaker
    so strictly diatonic melodies strongly prefer keys containing 100% of their notes.
    """
    if not notes:
        raise ValueError("Cannot detect key from an empty note sequence")

    hist = [0.0] * 12
    total_dur = 0.0
    for item in notes:
        pitch, dur = _extract_pitch_duration(item)
        hist[pitch % 12] += dur
        total_dur += dur

    candidates: list[tuple[float, float, float, int, str, str]] = []
    for tonic in range(12):
        rotated = [hist[(tonic + i) % 12] for i in range(12)]

        # Major
        corr_maj = _pearson(rotated, _MAJOR_PROFILE)
        in_maj = sum(rotated[i] for i in _MAJOR_SCALE_PCS) / total_dur
        score_maj = corr_maj + 0.15 * in_maj
        candidates.append((score_maj, corr_maj, in_maj, tonic, _MAJOR_NAMES[tonic], "major"))

        # Minor
        corr_min = _pearson(rotated, _MINOR_PROFILE)
        in_min = sum(rotated[i] for i in _MINOR_SCALE_PCS) / total_dur
        score_min = corr_min + 0.15 * in_min
        candidates.append((score_min, corr_min, in_min, tonic, _MINOR_NAMES[tonic], "minor"))

    candidates.sort(key=lambda row: row[0], reverse=True)
    best_score, best_corr, best_in, best_pc, best_root, best_mode = candidates[0]
    second_score = candidates[1][0]
    runners = tuple((f"{r} {m}", round(corr, 4)) for _, corr, _, _, r, m in candidates[1:5])

    return KeyEstimate(
        key=f"{best_root} {best_mode}",
        root=best_root,
        mode=best_mode,
        tonic_pc=best_pc,
        correlation=round(best_corr, 4),
        confidence=round(max(0.0, best_score - second_score), 4),
        in_scale_ratio=round(best_in, 4),
        runners_up=runners,
    )
