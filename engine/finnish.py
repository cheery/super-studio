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


@dataclass(frozen=True)
class LyricWordToken:
    """One extracted lyric word plus inter-word punctuation/line-break pause metadata (`SPEC-048`)."""

    word: str
    word_index: int
    preceded_by_pause_punct: bool = False
    pause_strength: str = "none"  # "none" | "minor" | "major"


def extract_lyric_word_tokens(text: str) -> list[LyricWordToken]:
    """Extract ordered lyric words while preserving punctuation and line-break pause boundaries."""
    cleaned = _TAG_RE.sub("\n", text)
    tokens: list[LyricWordToken] = []
    prev_end = 0
    for m in _WORD_RE.finditer(cleaned):
        word = m.group(0)
        if not tokens:
            pause_strength = "none"
            has_pause = False
        else:
            sep = cleaned[prev_end : m.start()]
            if any(ch in sep for ch in ".!?"):
                pause_strength = "major"
                has_pause = True
            elif any(ch in sep for ch in ",;:—–…\n"):
                pause_strength = "minor"
                has_pause = True
            else:
                pause_strength = "none"
                has_pause = False
        tokens.append(
            LyricWordToken(
                word=word,
                word_index=len(tokens),
                preceded_by_pause_punct=has_pause,
                pause_strength=pause_strength,
            )
        )
        prev_end = m.end()
    return tokens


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


_IPA_VOWELS = frozenset("ɑeiouyæø")


def _syllable_has_long_vowel(ipa: str) -> bool:
    for idx, ch in enumerate(ipa):
        if ch in _IPA_VOWELS and idx + 1 < len(ipa) and ipa[idx + 1] == "ː":
            return True
    return False


def _syllable_has_ipa_geminate(ipa: str) -> bool:
    for idx, ch in enumerate(ipa):
        if ch not in _IPA_VOWELS and ch != "ː" and idx + 1 < len(ipa) and ipa[idx + 1] == "ː":
            return True
    return False


def _word_syllable_hiatus_flags(word: str) -> list[bool]:
    """Return per-syllable boolean flags marking explicit apostrophe/hyphen vowel hiatus (e.g. `vaa'an`, `ilta-indie`)."""
    cleaned = word.strip()
    if not cleaned:
        return []
    parts = re.split(r"[-'’]+", cleaned)
    flags: list[bool] = []
    seen_part = False
    for part in parts:
        letters = re.sub(r"[^A-Za-zÅÄÖåäöŠšŽž]", "", part)
        if not letters:
            continue
        sub_syls = _syllabify_simple_subword(letters)
        for s_i, s_txt in enumerate(sub_syls):
            is_hiatus = seen_part and s_i == 0 and bool(s_txt) and s_txt[0].lower() in FINNISH_VOWELS
            flags.append(is_hiatus)
        seen_part = True
    return flags


@dataclass(frozen=True)
class SyllableNotePair:
    note_index: int
    syllable: str
    ipa: str
    is_melisma_extension: bool = False
    word_index: int = 0
    is_word_start: bool = False
    is_word_end: bool = False
    preceded_by_pause_punct: bool = False
    has_long_vowel: bool = False
    has_geminate: bool = False
    starts_with_vowel: bool = False
    has_apostrophe_hiatus: bool = False


@dataclass(frozen=True)
class AlignmentReport:
    status: str  # "exact" | "melisma_ok" | "overflow_warning" | "empty"
    syllable_count: int
    note_count: int
    ratio: float
    pairs: tuple[SyllableNotePair, ...]
    overflow_syllables: tuple[str, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class ProsodyHint:
    """One gentle, non-blocking Finnish diction / quantity hint for the Phrase Editor (`SPEC-048`)."""

    kind: str  # "fast_syllable" | "cramped_quantity" | "quantity_inversion" | "glottal_boundary"
    severity: str  # "warn" | "info"
    note_index: int
    message: str


@dataclass(frozen=True)
class ProsodyReport:
    """Finnish word-boundary and quantity prosody analysis for a vocal phrase (`SPEC-048`)."""

    glottal_boundaries: tuple[tuple[int, str, str], ...] = ()  # (note_index, prev_syl, cur_syl)
    pause_breaths: tuple[tuple[int, str], ...] = ()  # (note_index, word)
    hints: tuple[ProsodyHint, ...] = ()


def align_lyrics_to_notes(lyrics_text: str, notes: Sequence[Any]) -> AlignmentReport:
    """Align syllabified Finnish lyrics to melody notes with word-boundary & quantity metadata."""
    # Each tuple: (syl, ipa, word_idx, is_w_start, is_w_end, pause_punct, has_long_v, has_gem, starts_v, hiatus)
    syl_entries: list[tuple[str, str, int, bool, bool, bool, bool, bool, bool, bool]] = []
    for wtok in extract_lyric_word_tokens(lyrics_text):
        pairs_w = syllabify_with_ipa(wtok.word)
        hiatus_flags = _word_syllable_hiatus_flags(wtok.word)
        n_w = len(pairs_w)
        for s_i, (syl, ipa) in enumerate(pairs_w):
            syl_l = syl.lower()
            next_l = pairs_w[s_i + 1][0].lower() if s_i + 1 < n_w else ""
            cross_gem = (
                bool(syl_l)
                and bool(next_l)
                and (
                    (syl_l[-1] == next_l[0] and syl_l[-1] not in FINNISH_VOWELS)
                    or (syl_l.endswith("n") and next_l.startswith("g"))
                )
            )
            syl_entries.append(
                (
                    syl,
                    ipa,
                    wtok.word_index,
                    s_i == 0,
                    s_i == n_w - 1,
                    wtok.preceded_by_pause_punct if s_i == 0 else False,
                    _syllable_has_long_vowel(ipa),
                    _syllable_has_ipa_geminate(ipa) or cross_gem,
                    bool(syl_l) and syl_l[0] in FINNISH_VOWELS,
                    hiatus_flags[s_i] if s_i < len(hiatus_flags) else False,
                )
            )

    n_syl = len(syl_entries)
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
            overflow_syllables=tuple(e[0] for e in syl_entries),
            warnings=tuple(warnings),
        )

    ratio = n_syl / n_notes
    pairs: list[SyllableNotePair] = []
    if n_syl <= n_notes:
        for idx in range(n_notes):
            if idx < n_syl:
                syl, ipa, wi, ws, we, pp, hlv, hgm, sv, hi = syl_entries[idx]
                pairs.append(
                    SyllableNotePair(
                        note_index=idx,
                        syllable=syl,
                        ipa=ipa,
                        is_melisma_extension=False,
                        word_index=wi,
                        is_word_start=ws,
                        is_word_end=we,
                        preceded_by_pause_punct=pp,
                        has_long_vowel=hlv,
                        has_geminate=hgm,
                        starts_with_vowel=sv,
                        has_apostrophe_hiatus=hi,
                    )
                )
            else:
                # Sustain final syllable across remaining melisma notes
                syl, ipa, wi, _ws, _we, _pp, hlv, _hgm, _sv, _hi = syl_entries[-1]
                pairs.append(
                    SyllableNotePair(
                        note_index=idx,
                        syllable=syl,
                        ipa=ipa,
                        is_melisma_extension=True,
                        word_index=wi,
                        is_word_start=False,
                        is_word_end=(idx == n_notes - 1),
                        preceded_by_pause_punct=False,
                        has_long_vowel=hlv,
                        has_geminate=False,
                        starts_with_vowel=False,
                        has_apostrophe_hiatus=False,
                    )
                )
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
        syl, ipa, wi, ws, we, pp, hlv, hgm, sv, hi = syl_entries[idx]
        pairs.append(
            SyllableNotePair(
                note_index=idx,
                syllable=syl,
                ipa=ipa,
                is_melisma_extension=False,
                word_index=wi,
                is_word_start=ws,
                is_word_end=we,
                preceded_by_pause_punct=pp,
                has_long_vowel=hlv,
                has_geminate=hgm,
                starts_with_vowel=sv,
                has_apostrophe_hiatus=hi,
            )
        )
    overflow = tuple(e[0] for e in syl_entries[n_notes:])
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


def _extract_note_span_sec(item: Any, *, spb: float, fallback_start: float) -> tuple[float, float]:
    """Extract `(start_sec, dur_sec)` from a Super Studio phrase note, SVS guide note, or bare pitch."""
    if isinstance(item, Mapping):
        if "start_sec" in item and "end_sec" in item:
            s0 = float(item["start_sec"])
            return s0, max(0.01, float(item["end_sec"]) - s0)
        if "start_beat" in item:
            s0 = float(item["start_beat"]) * spb
            dur_b = float(item.get("dur_beats", item.get("duration", 1.0)))
            return s0, max(0.01, dur_b * spb)
        if "duration_sec" in item:
            return fallback_start, max(0.01, float(item["duration_sec"]))
        if "dur_beats" in item:
            return fallback_start, max(0.01, float(item["dur_beats"]) * spb)
    elif hasattr(item, "start_sec") and hasattr(item, "end_sec"):
        s0 = float(getattr(item, "start_sec"))
        return s0, max(0.01, float(getattr(item, "end_sec")) - s0)
    elif hasattr(item, "start_beat") and hasattr(item, "dur_beats"):
        s0 = float(getattr(item, "start_beat")) * spb
        return s0, max(0.01, float(getattr(item, "dur_beats")) * spb)
    return fallback_start, spb


def analyze_finnish_prosody(
    lyrics_text: str,
    notes: Sequence[Any],
    *,
    bpm: float = 120.0,
) -> ProsodyReport:
    """Analyze Finnish word boundaries & quantity/duration fit for gentle Phrase Editor hints (`SPEC-048`)."""
    rep = align_lyrics_to_notes(lyrics_text, notes)
    if not rep.pairs or not notes:
        return ProsodyReport()

    spb = 60.0 / max(30.0, float(bpm))
    spans: list[tuple[float, float]] = []
    cur_t = 0.0
    for nt in notes:
        s0, dur = _extract_note_span_sec(nt, spb=spb, fallback_start=cur_t)
        spans.append((s0, dur))
        cur_t = s0 + dur

    glottal_bounds: list[tuple[int, str, str]] = []
    pause_breaths: list[tuple[int, str]] = []
    fast_warn: ProsodyHint | None = None
    cramped_warn: ProsodyHint | None = None
    inversion_info: ProsodyHint | None = None

    min_ms_seen = 1e9
    min_ms_idx = 0
    min_cramped_ms = 1e9

    active_pairs = [p for p in rep.pairs if not p.is_melisma_extension and p.note_index < len(spans)]
    for i, pr in enumerate(active_pairs):
        s0, dur_sec = spans[pr.note_index]
        dur_ms = dur_sec * 1000.0
        if dur_ms < min_ms_seen:
            min_ms_seen = dur_ms
            min_ms_idx = pr.note_index

        if (pr.has_long_vowel or pr.has_geminate) and dur_ms < 185.0 and dur_ms < min_cramped_ms:
            min_cramped_ms = dur_ms
            q_lbl = "Long vowel" if pr.has_long_vowel else "Geminate"
            cramped_warn = ProsodyHint(
                kind="cramped_quantity",
                severity="warn",
                note_index=pr.note_index,
                message=f"⚠ {q_lbl} '{pr.syllable}' on {int(round(dur_ms))}ms note — lengthen for clear Finnish quantity",
            )

        if i > 0:
            prev_pr = active_pairs[i - 1]
            prev_s0, prev_dur = spans[prev_pr.note_index]
            gap_sec = s0 - (prev_s0 + prev_dur)
            is_legato = gap_sec < 0.060
            if is_legato and ((pr.is_word_start and pr.starts_with_vowel) or pr.has_apostrophe_hiatus):
                glottal_bounds.append((pr.note_index, prev_pr.syllable, pr.syllable))
            if is_legato and pr.is_word_start and pr.preceded_by_pause_punct:
                pause_breaths.append((pr.note_index, pr.syllable))

            # Same-word quantity inversion: non-final short open syllable held >= 2.5x adjacent long vowel
            if inversion_info is None and prev_pr.word_index == pr.word_index:
                prev_open_short = (
                    not prev_pr.has_long_vowel
                    and not prev_pr.has_geminate
                    and bool(prev_pr.syllable)
                    and prev_pr.syllable[-1].lower() in FINNISH_VOWELS
                )
                if prev_open_short and pr.has_long_vowel and prev_dur >= 0.45 and prev_dur >= dur_sec * 2.5:
                    ratio_q = prev_dur / max(0.01, dur_sec)
                    inversion_info = ProsodyHint(
                        kind="quantity_inversion",
                        severity="info",
                        note_index=prev_pr.note_index,
                        message=(
                            f"i Short '{prev_pr.syllable}' ({int(round(prev_dur * 1000))}ms) held "
                            f"{ratio_q:.1f}x longer than '{pr.syllable}' — may sound long"
                        ),
                    )

    if min_ms_seen < 145.0:
        fast_warn = ProsodyHint(
            kind="fast_syllable",
            severity="warn",
            note_index=min_ms_idx,
            message=f"⚠ Fast syllable ({int(round(min_ms_seen))}ms < 145ms) — consonants may blur",
        )

    hints: list[ProsodyHint] = []
    if fast_warn is not None:
        hints.append(fast_warn)
    if cramped_warn is not None:
        hints.append(cramped_warn)
    if inversion_info is not None:
        hints.append(inversion_info)
    if glottal_bounds:
        _, p_syl, c_syl = glottal_bounds[0]
        extra = f" (+{len(glottal_bounds) - 1})" if len(glottal_bounds) > 1 else ""
        hints.append(
            ProsodyHint(
                kind="glottal_boundary",
                severity="info",
                note_index=glottal_bounds[0][0],
                message=f"✦ Auto glottal onset: {p_syl}|{c_syl}{extra}",
            )
        )

    return ProsodyReport(
        glottal_boundaries=tuple(glottal_bounds),
        pause_breaths=tuple(pause_breaths),
        hints=tuple(hints),
    )


# ---------------------------------------------------------------------------
# 4. Automatic Key & Mode Detector (7-Mode Tonal + Structural Gravity, SPEC-087)
# ---------------------------------------------------------------------------

# Krumhansl-Kessler (1990) tonal hierarchy profiles + mode-adapted profiles
_MAJOR_PROFILE: tuple[float, ...] = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
_MINOR_PROFILE: tuple[float, ...] = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
_DORIAN_PROFILE: tuple[float, ...] = (6.33, 2.55, 3.52, 5.38, 2.55, 3.53, 2.50, 4.85, 2.55, 4.05, 3.45, 2.55)
_PHRYGIAN_PROFILE: tuple[float, ...] = (6.33, 4.15, 2.50, 5.38, 2.55, 3.53, 2.50, 4.85, 3.85, 2.55, 3.45, 2.55)
_LYDIAN_PROFILE: tuple[float, ...] = (6.35, 2.23, 3.48, 2.33, 4.38, 2.45, 4.10, 5.19, 2.39, 3.66, 2.29, 2.95)
_MIXOLYDIAN_PROFILE: tuple[float, ...] = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.45, 5.19, 2.39, 3.66, 3.85, 2.35)
_LOCRIAN_PROFILE: tuple[float, ...] = (6.33, 4.10, 2.45, 5.20, 2.45, 3.65, 4.55, 2.45, 3.75, 2.45, 3.45, 2.45)

_MAJOR_SCALE_PCS = frozenset({0, 2, 4, 5, 7, 9, 11})
_MINOR_SCALE_PCS = frozenset({0, 2, 3, 5, 7, 8, 10})
_DORIAN_SCALE_PCS = frozenset({0, 2, 3, 5, 7, 9, 10})
_PHRYGIAN_SCALE_PCS = frozenset({0, 1, 3, 5, 7, 8, 10})
_LYDIAN_SCALE_PCS = frozenset({0, 2, 4, 6, 7, 9, 11})
_MIXOLYDIAN_SCALE_PCS = frozenset({0, 2, 4, 5, 7, 9, 10})
_LOCRIAN_SCALE_PCS = frozenset({0, 1, 3, 5, 6, 8, 10})

_MAJOR_NAMES: tuple[str, ...] = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_MINOR_NAMES: tuple[str, ...] = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B")

# (profile, scale_pcs, fifth_interval, prior, root_names)
_MODE_SPECS: dict[str, tuple[tuple[float, ...], frozenset[int], int, float, tuple[str, ...]]] = {
    "major": (_MAJOR_PROFILE, _MAJOR_SCALE_PCS, 7, 0.05, _MAJOR_NAMES),
    "minor": (_MINOR_PROFILE, _MINOR_SCALE_PCS, 7, 0.05, _MINOR_NAMES),
    "dorian": (_DORIAN_PROFILE, _DORIAN_SCALE_PCS, 7, 0.00, _MAJOR_NAMES),
    "phrygian": (_PHRYGIAN_PROFILE, _PHRYGIAN_SCALE_PCS, 7, 0.00, _MAJOR_NAMES),
    "lydian": (_LYDIAN_PROFILE, _LYDIAN_SCALE_PCS, 7, 0.00, _MAJOR_NAMES),
    "mixolydian": (_MIXOLYDIAN_PROFILE, _MIXOLYDIAN_SCALE_PCS, 7, 0.00, _MAJOR_NAMES),
    "locrian": (_LOCRIAN_PROFILE, _LOCRIAN_SCALE_PCS, 6, -0.06, _MAJOR_NAMES),
}

# Relative (major_offset, minor_offset) from modal tonic sharing the exact same 7-note diatonic collection
_MODAL_RELATIVE_OFFSETS: dict[str, tuple[int, int]] = {
    "dorian": (-2, 7),
    "phrygian": (-4, 5),
    "lydian": (-5, 4),
    "mixolydian": (-7, 2),
    "locrian": (1, 10),
}


@dataclass(frozen=True)
class KeyEstimate:
    key: str  # e.g. "C# major", "A minor", "E phrygian", "D dorian"
    root: str  # e.g. "C#", "E"
    mode: str  # "major" | "minor" | "dorian" | "phrygian" | "lydian" | "mixolydian" | "locrian"
    tonic_pc: int  # 0..11
    correlation: float
    confidence: float  # margin over second-best candidate
    in_scale_ratio: float
    runners_up: tuple[tuple[str, float], ...]


def _extract_pitch_duration_onset(item: Any, fallback_onset: float) -> tuple[int, float, float, bool]:
    has_onset = False
    onset = fallback_onset
    if isinstance(item, int) and not isinstance(item, bool):
        pitch, dur = item, 1.0
    elif isinstance(item, (tuple, list)) and len(item) >= 2:
        pitch, dur = int(item[0]), float(item[1])
        if len(item) >= 3:
            onset = float(item[2])
            has_onset = True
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
        if "start_beat" in item:
            onset = float(item["start_beat"])
            has_onset = True
        elif "beat" in item:
            onset = float(item["beat"])
            has_onset = True
    elif hasattr(item, "pitch"):
        pitch = int(getattr(item, "pitch"))
        raw_dur = getattr(item, "dur_beats", getattr(item, "duration_sec", getattr(item, "duration_ticks", 1.0)))
        dur = float(raw_dur)
        if hasattr(item, "start_beat"):
            onset = float(getattr(item, "start_beat"))
            has_onset = True
    else:
        raise ValueError(f"Unsupported note representation: {item!r}")

    if not (0 <= pitch <= 127):
        raise ValueError(f"MIDI pitch must be in [0, 127], got {pitch}")
    if not math.isfinite(dur) or dur <= 0:
        raise ValueError(f"Note duration must be finite and > 0, got {dur}")
    if not math.isfinite(onset):
        onset = fallback_onset
        has_onset = False
    return pitch, dur, onset, has_onset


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


def _modal_characteristic_gate(mode: str, rn: Sequence[float]) -> bool:
    """Require clear presence of a mode's signature color tone over the contrasting major/minor degree."""
    if mode == "dorian":
        return rn[9] >= 0.04 and rn[9] > rn[8] * 1.5 and rn[3] >= 0.03 and rn[3] >= rn[4]
    if mode == "phrygian":
        return rn[1] >= 0.04 and rn[1] > rn[2] * 1.5 and rn[3] >= 0.03 and rn[3] >= rn[4] * 0.6
    if mode == "lydian":
        return rn[6] >= 0.04 and rn[6] > rn[5] * 1.5 and rn[4] >= 0.03 and rn[4] >= rn[3]
    if mode == "mixolydian":
        return rn[10] >= 0.04 and rn[10] > rn[11] * 1.5 and rn[4] >= 0.03 and rn[4] >= rn[3]
    if mode == "locrian":
        return rn[1] >= 0.04 and rn[6] >= 0.04 and rn[6] > rn[7] * 1.8 and rn[3] >= 0.03 and rn[3] >= rn[4]
    return True


def detect_key(notes: Sequence[Any], *, include_modes: bool = True) -> KeyEstimate:
    """Detect the most likely musical key and mode (`"<Root> <mode>"`) from MIDI notes (`SPEC-087`).

    Combines duration-weighted pitch-class correlation across all 7 diatonic modes
    (`major`, `minor`, `dorian`, `phrygian`, `lydian`, `mixolydian`, `locrian`) with
    metric/bass/cadential tonic gravity and strict characteristic-tone evidence gates
    so standard major/minor/pentatonic melodies never falsely flip to exotic modes.
    """
    if not notes:
        raise ValueError("Cannot detect key from an empty note sequence")

    hist = [0.0] * 12
    total_dur = 0.0
    by_onset: dict[float, list[tuple[int, float]]] = {}
    has_beats = False
    for idx, item in enumerate(notes):
        pitch, dur, onset, item_has_onset = _extract_pitch_duration_onset(item, float(idx))
        has_beats = has_beats or item_has_onset
        hist[pitch % 12] += dur
        total_dur += dur
        by_onset.setdefault(round(onset, 3), []).append((pitch, dur))

    onsets = sorted(by_onset.keys())
    is_poly = any(len(grp) >= 2 for grp in by_onset.values())
    anchor = [0.0] * 12
    bass_dur = [0.0] * 12
    for k in onsets:
        lo_p, lo_d = min(by_onset[k], key=lambda x: x[0])
        w_dur = min(lo_d, 4.0)
        bass_dur[lo_p % 12] += w_dur
        if has_beats:
            mod4 = k % 4.0
            mod2 = k % 2.0
            if min(mod4, 4.0 - mod4) < 0.08:
                anchor[lo_p % 12] += 1.2 * w_dur
            elif min(mod2, 2.0 - mod2) < 0.08:
                anchor[lo_p % 12] += 0.45 * w_dur
            else:
                anchor[lo_p % 12] += 0.15 * w_dur
        else:
            anchor[lo_p % 12] += 0.35 * w_dur

    first_pc = min(by_onset[onsets[0]], key=lambda x: x[0])[0] % 12
    last_pc = min(by_onset[onsets[-1]], key=lambda x: x[0])[0] % 12
    prev_pc = min(by_onset[onsets[-2]], key=lambda x: x[0])[0] % 12 if len(onsets) >= 2 else None
    anchor[first_pc] += 2.2 if is_poly else 1.2
    anchor[last_pc] += 1.0
    if first_pc == last_pc and len(onsets) >= 2:
        anchor[first_pc] += 1.4

    a_sum = sum(anchor) or 1.0
    anchor = [x / a_sum for x in anchor]
    b_sum = sum(bass_dur) or 1.0
    bass_norm = [x / b_sum for x in bass_dur]
    h_norm = [x / total_dur for x in hist]

    active_modes = tuple(_MODE_SPECS.keys()) if include_modes else ("major", "minor")
    candidates: list[tuple[float, float, float, int, str, str]] = []
    for tonic in range(12):
        rotated = [hist[(tonic + i) % 12] for i in range(12)]
        rn = [h_norm[(tonic + i) % 12] for i in range(12)]
        for mode in active_modes:
            prof, scale_pcs, fifth_iv, prior, root_names = _MODE_SPECS[mode]
            if mode in _MODAL_RELATIVE_OFFSETS:
                strong_tonic = (rn[0] >= 0.15) or (is_poly and rn[0] >= 0.10 and bass_norm[tonic] >= 0.20)
                if not strong_tonic or rn[fifth_iv] < 0.03:
                    continue
                if not _modal_characteristic_gate(mode, rn):
                    continue
                rel_maj = (tonic + _MODAL_RELATIVE_OFFSETS[mode][0]) % 12
                rel_min = (tonic + _MODAL_RELATIVE_OFFSETS[mode][1]) % 12
                rel_anchor = max(anchor[rel_maj], anchor[rel_min])
                is_framed = (tonic == first_pc) or (tonic == last_pc)
                if not (is_framed and anchor[tonic] >= rel_anchor * 0.90) and anchor[tonic] < max(0.24, rel_anchor * 1.25):
                    continue

            corr = _pearson(rotated, prof)
            in_sc = sum(rotated[i] for i in scale_pcs) / total_dur
            anc = anchor[tonic] + 0.12 * anchor[(tonic + fifth_iv) % 12]
            cad = 0.0
            if tonic == first_pc and tonic == last_pc and len(onsets) >= 2:
                cad += 0.06
            elif tonic == first_pc and len(onsets) >= 2:
                cad += 0.10 if is_poly else 0.05
            elif tonic == last_pc and len(onsets) >= 2 and in_sc >= 0.99:
                cad += 0.02
            if tonic == last_pc and prev_pc is not None:
                iv_prev = (prev_pc - tonic) % 12
                if mode == "phrygian" and iv_prev == 1:
                    cad += 0.05
                elif mode in ("major", "lydian") and iv_prev == 11:
                    cad += 0.02
                elif mode in ("minor", "dorian", "mixolydian") and iv_prev == 10:
                    cad += 0.02

            score = corr + 0.28 * in_sc + (0.14 * anc + cad) * (in_sc ** 4) + prior
            candidates.append((score, corr, in_sc, tonic, root_names[tonic], mode))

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
