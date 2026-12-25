"""Pure-stdlib Finnish Lyrics → Prosody Rhythm & Chord-Aware Melody Generator (`SPEC-073` / `WRK-076`).

Zero heavy dependencies (`G06-core-boundary` clean):
  - Exact Finnish syllabification matching `engine/finnish.py::syllabify_text` 1:1
  - 100% legato breath groups ("yhteen pötköön") with breaths only at punctuation / line breaks
  - Word-initial primary stress & heavy-syllable (long vowel / diphthong / closed CVC) weighting
  - Chord & key-signature aware melodic contours (`arch`, `anthem`, `conversational`, `fall`, `syncopated`)
  - Selection / beat-range splicing (`generate_lyrics_melody`) & rhythm-locked re-intonation (`reintonate_phrase_notes`)
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
import random
import re
from typing import Any, Mapping, Sequence

from .kinds import beats_per_bar
from .notation import resolve_key_at_bar
from .procedural import SCALE_INTERVALS, parse_key_signature

MELODY_CONTOURS: tuple[str, ...] = (
    "arch",
    "anthem",
    "conversational",
    "fall",
    "syncopated",
)

_FINNISH_VOWELS = frozenset("aeiouyäöå")
_CLOSING_DIPHTHONGS = frozenset(
    {
        "ai", "ei", "oi", "ui", "yi", "äi", "öi",
        "au", "eu", "iu", "ou", "ey", "iy", "äy", "öy",
    }
)
_OPENING_DIPHTHONGS = frozenset({"ie", "uo", "yö"})
_TAG_RE = re.compile(r"\[[^\]]*\]")
_WORD_RE = re.compile(r"[A-Za-zÅÄÖåäöŠšŽž]+(?:['’-][A-Za-zÅÄÖåäöŠšŽž]+)*")


@dataclass(frozen=True)
class SyllableSpec:
    """One Finnish syllable annotated with prosodic weight and breath-group metadata."""

    text: str
    word: str
    word_idx: int
    syl_idx: int
    is_word_start: bool
    is_heavy: bool
    breath_group_idx: int
    is_group_start: bool
    is_group_end: bool
    pause_after: str = "none"  # "none" | "minor" | "major"
    prosody_weight: float = 1.0


def _is_valid_vowel_pair(pair: str, *, is_initial_nucleus: bool) -> bool:
    if len(pair) != 2:
        return False
    if pair[0] == pair[1]:
        return True
    if pair in _CLOSING_DIPHTHONGS:
        return True
    if is_initial_nucleus and pair in _OPENING_DIPHTHONGS:
        return True
    return False


def _syllabify_simple_subword(subword: str) -> tuple[str, ...]:
    if not subword:
        return ()
    w = subword.lower()
    n = len(w)
    runs: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if w[i] in _FINNISH_VOWELS:
            start = i
            while i < n and w[i] in _FINNISH_VOWELS:
                i += 1
            runs.append((start, i))
        else:
            i += 1
    if not runs:
        return (subword,)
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
    boundaries: list[int] = [0]
    for idx in range(len(nuclei) - 1):
        gap_start = nuclei[idx][1]
        gap_end = nuclei[idx + 1][0]
        boundaries.append(gap_start if gap_start == gap_end else gap_end - 1)
    boundaries.append(n)
    return tuple(subword[boundaries[k] : boundaries[k + 1]] for k in range(len(boundaries) - 1))


def syllabify_finnish_word(word: str) -> tuple[str, ...]:
    """Split a Finnish word into exact syllables (matching `engine/finnish.py::syllabify_word` 1:1)."""
    cleaned = word.strip()
    if not cleaned:
        return ()
    out: list[str] = []
    for part in re.split(r"[-'’]+", cleaned):
        letters = re.sub(r"[^A-Za-zÅÄÖåäöŠšŽž]", "", part)
        if letters:
            out.extend(_syllabify_simple_subword(letters))
    return tuple(out)


def _is_heavy_finnish_syllable(syl: str) -> bool:
    s = syl.lower()
    if not s:
        return False
    # Closed syllable (ends in consonant) or contains a long vowel / diphthong
    if s[-1] not in _FINNISH_VOWELS:
        return True
    v_run = "".join(ch for ch in s if ch in _FINNISH_VOWELS)
    return len(v_run) >= 2


def syllabify_finnish_prosody(text: str) -> list[SyllableSpec]:
    """Parse Finnish lyrics into ordered `SyllableSpec` items grouped into legato breath groups."""
    cleaned = _TAG_RE.sub("\n", str(text or ""))
    words: list[tuple[str, str]] = []  # (word, pause_before_strength)
    prev_end = 0
    for m in _WORD_RE.finditer(cleaned):
        word = m.group(0)
        if not words:
            p_before = "none"
        else:
            sep = cleaned[prev_end : m.start()]
            if any(ch in sep for ch in ".!?"):
                p_before = "major"
            elif any(ch in sep for ch in ",;:—–…\n"):
                p_before = "minor"
            else:
                p_before = "none"
        words.append((word, p_before))
        prev_end = m.end()

    if not words:
        return []

    # Build raw syllable list with breath group indices
    raw_syls: list[dict[str, Any]] = []
    bg_idx = 0
    for w_idx, (word, p_before) in enumerate(words):
        if p_before != "none" and raw_syls:
            raw_syls[-1]["pause_after"] = p_before
            bg_idx += 1
        syls = syllabify_finnish_word(word)
        for s_idx, syl_txt in enumerate(syls):
            is_start = s_idx == 0
            is_heavy = _is_heavy_finnish_syllable(syl_txt)
            raw_syls.append(
                {
                    "text": syl_txt,
                    "word": word,
                    "word_idx": w_idx,
                    "syl_idx": s_idx,
                    "is_word_start": is_start,
                    "is_heavy": is_heavy,
                    "breath_group_idx": bg_idx,
                    "pause_after": "none",
                }
            )

    # Mark group boundaries and assign prosodic weights
    out: list[SyllableSpec] = []
    n_tot = len(raw_syls)
    for i, item in enumerate(raw_syls):
        is_gs = (i == 0) or (raw_syls[i - 1]["breath_group_idx"] != item["breath_group_idx"])
        is_ge = (i == n_tot - 1) or (raw_syls[i + 1]["breath_group_idx"] != item["breath_group_idx"])
        pa = str(item["pause_after"])
        if item["is_word_start"] and item["is_heavy"]:
            wt = 1.55
        elif item["is_heavy"]:
            wt = 1.30
        elif item["is_word_start"]:
            wt = 1.05
        else:
            wt = 0.78
        if is_ge:
            wt *= 2.05 if pa == "major" else (1.70 if pa == "minor" else 1.55)
        out.append(
            SyllableSpec(
                text=str(item["text"]),
                word=str(item["word"]),
                word_idx=int(item["word_idx"]),
                syl_idx=int(item["syl_idx"]),
                is_word_start=bool(item["is_word_start"]),
                is_heavy=bool(item["is_heavy"]),
                breath_group_idx=int(item["breath_group_idx"]),
                is_group_start=is_gs,
                is_group_end=is_ge,
                pause_after=pa,
                prosody_weight=round(wt, 3),
            )
        )
    return out


def _quantize_group_durations(
    weights: Sequence[float],
    target_beats: float,
    *,
    grid: float = 0.25,
) -> list[float]:
    """Allocate `target_beats` across `len(weights)` legato slots on `grid` with ZERO internal gaps."""
    k = len(weights)
    if k == 0:
        return []
    g = max(0.0625, float(grid))
    total_units = max(k, int(round(max(g * k, target_beats) / g)))
    # Start every syllable at >= 1 grid unit and distribute remaining units by prosody weight
    units = [1] * k
    rem = total_units - k
    if rem > 0:
        w_sum = sum(max(0.1, float(w)) for w in weights)
        raw_add = [(max(0.1, float(w)) / w_sum) * rem for w in weights]
        floors = [int(math.floor(x)) for x in raw_add]
        for i in range(k):
            units[i] += floors[i]
        left = rem - sum(floors)
        if left > 0:
            order = sorted(range(k), key=lambda i: (raw_add[i] - floors[i], weights[i]), reverse=True)
            for idx in order[:left]:
                units[idx] += 1
    return [round(u * g, 4) for u in units]


def build_prosody_rhythm(
    syllables: Sequence[SyllableSpec],
    *,
    start_beat: float = 0.0,
    end_beat: float | None = None,
    beats_per_bar_val: float = 4.0,
    contour: str = "arch",
    seed: int = 42,
) -> tuple[list[tuple[float, float, SyllableSpec]], float]:
    """Generate 100%-legato breath-group rhythms (`(onset_beat, dur_beat, syl)`) and total end beat."""
    if not syllables:
        return [], float(start_beat)
    rng = random.Random(int(seed) * 1009 + 17)

    # Split into breath groups
    groups: list[list[SyllableSpec]] = []
    for s in syllables:
        if not groups or groups[-1][0].breath_group_idx != s.breath_group_idx:
            groups.append([s])
        else:
            groups[-1].append(s)

    n_syl = len(syllables)
    # Estimate natural duration when `end_beat` is unspecified (~0.5–0.75 beat/syllable + breaths)
    if end_beat is None:
        base_per_syl = 0.50 if contour in ("conversational", "syncopated") else 0.62
        nat_beats = sum(max(0.35, s.prosody_weight * base_per_syl * 0.68) for s in syllables)
        nat_rests = sum(1.0 if g[-1].pause_after == "major" else (0.5 if g[-1].pause_after == "minor" else 0.0) for g in groups[:-1])
        raw_tot = max(beats_per_bar_val, nat_beats + nat_rests + 0.5)
        bars_needed = max(1, int(math.ceil(raw_tot / max(1.0, beats_per_bar_val))))
        span_beats = float(bars_needed) * beats_per_bar_val
    else:
        span_beats = max(0.25 * n_syl, float(end_beat) - float(start_beat))

    # Choose clean rhythmic grid based on density
    avg_b = span_beats / float(max(1, n_syl))
    grid = 0.25 if avg_b >= 0.35 else (0.125 if avg_b >= 0.16 else 0.0625)

    # Reserve breath rests ONLY between breath groups (never inside a breath group!)
    rests: list[float] = []
    for gi, grp in enumerate(groups):
        if gi == len(groups) - 1:
            # Leave gentle breathing room at end of full phrase if plenty of space
            rests.append(0.5 if (end_beat is None and span_beats - n_syl * grid >= 1.5) else 0.0)
        else:
            pa = grp[-1].pause_after
            rests.append(1.0 if pa == "major" else 0.5)

    total_rests = sum(rests)
    min_sing_beats = n_syl * grid
    if span_beats - total_rests < min_sing_beats:
        scale_r = max(0.0, (span_beats - min_sing_beats) / max(1e-6, total_rests))
        rests = [round((r * scale_r) / grid) * grid for r in rests]
        total_rests = sum(rests)

    sing_budget = max(min_sing_beats, span_beats - total_rests)
    grp_weights = [sum(s.prosody_weight for s in grp) for grp in groups]
    gw_sum = sum(grp_weights) or 1.0

    # Allocate singing beats to each breath group (strictly snapped to grid)
    grp_budgets: list[float] = []
    used_b = 0.0
    for gi, grp in enumerate(groups):
        if gi == len(groups) - 1:
            gb = max(len(grp) * grid, round((sing_budget - used_b) / grid) * grid)
        else:
            raw_gb = sing_budget * (grp_weights[gi] / gw_sum)
            gb = max(len(grp) * grid, round(raw_gb / grid) * grid)
        grp_budgets.append(gb)
        used_b += gb

    # Construct 100%-legato notes inside every breath group
    events: list[tuple[float, float, SyllableSpec]] = []
    cur_b = float(start_beat)
    for gi, grp in enumerate(groups):
        # Slight seed-driven prosodic nuance (±12% jitter on weights) so `Rnd` produces fresh rhythms!
        w_var = [
            max(0.35, s.prosody_weight * (1.0 + rng.uniform(-0.14, 0.14)))
            for s in grp
        ]
        if contour == "syncopated" and len(w_var) >= 3:
            for si in range(1, len(w_var) - 1):
                if grp[si].is_word_start:
                    w_var[si] *= 1.25
        durs = _quantize_group_durations(w_var, grp_budgets[gi], grid=grid)

        # Optional syncopated anticipation push while preserving 100% legato (`prev_dur - push`, `cur_dur + push`)!
        if contour == "syncopated" and len(durs) >= 3:
            for si in range(1, len(durs) - 1):
                if grp[si].is_word_start and durs[si - 1] >= grid * 2 and rng.random() < 0.45:
                    durs[si - 1] = round(durs[si - 1] - grid, 4)
                    durs[si] = round(durs[si] + grid, 4)

        for syl, dur in zip(grp, durs):
            events.append((round(cur_b, 4), round(dur, 4), syl))
            cur_b = round(cur_b + dur, 4)
        cur_b = round(cur_b + rests[gi], 4)

    # Ensure final event does not overshoot explicit `end_beat`
    if end_beat is not None and events:
        eb = float(end_beat)
        if events[-1][0] + events[-1][1] > eb + 1e-4:
            # Trim proportionally from the last syllable while preserving legato continuity
            last_s, last_d, last_syl = events[-1]
            new_d = max(grid, round((eb - last_s) / grid) * grid)
            events[-1] = (last_s, new_d, last_syl)
            cur_b = round(last_s + new_d, 4)

    return events, max(cur_b, float(end_beat) if end_beat is not None else cur_b)


def _safe_key(key_str: str) -> tuple[int, str]:
    try:
        return parse_key_signature(key_str)
    except ValueError:
        return 0, "major"


def _scale_pcs_for_key(key_str: str) -> set[int]:
    root_pc, mode = _safe_key(key_str)
    ivs = SCALE_INTERVALS.get(mode, SCALE_INTERVALS["major"])
    return {(root_pc + int(iv)) % 12 for iv in ivs}


def _tonic_triad_pcs(key_str: str) -> set[int]:
    root, mode = _safe_key(key_str)
    is_min = mode in ("minor", "dorian", "phrygian", "aeolian", "locrian")
    third = (root + (3 if is_min else 4)) % 12
    fifth = (root + 7) % 12
    return {root % 12, third, fifth}


def _chord_pcs_at_beat(
    beat: float,
    key_str: str,
    chord_spans: Sequence[tuple[float, float, set[int]]] | None,
) -> set[int]:
    if chord_spans:
        hits: set[int] = set()
        for s0, s1, pcs in chord_spans:
            if s0 - 1e-4 <= beat < s1 - 1e-4 and pcs:
                hits.update(int(pc) % 12 for pc in pcs)
        if hits:
            return hits
    return _tonic_triad_pcs(key_str)


def _contour_target_norm(contour: str, u: float, rng: random.Random) -> float:
    """Normalized height in `[0.0, 1.0]` along a breath group (`u ∈ [0, 1]`)."""
    c = contour.strip().lower()
    if c == "anthem":
        # Bold climb toward high chorus peak at u ~ 0.65, strong elevated cadence
        if u < 0.65:
            base = 0.42 + 0.48 * math.sin((u / 0.65) * (math.pi * 0.5))
        else:
            base = 0.90 - 0.30 * ((u - 0.65) / 0.35)
    elif c == "conversational":
        # Natural narrow Finnish speech range with gentle declination
        base = 0.48 - 0.14 * u + 0.08 * math.sin(u * math.pi * 2.0)
    elif c == "fall":
        # Expressive melancholic sigh from upper register down to tonic
        base = 0.78 - 0.54 * (u ** 0.85)
    elif c == "syncopated":
        # Lively rhythmic wave with bright climax
        base = 0.48 + 0.28 * math.sin(u * math.pi * 2.2) + 0.10 * math.sin(u * math.pi)
    else:
        # "arch" (classic singing arch peaking near golden ratio ~0.60)
        base = 0.32 + 0.48 * math.sin((u ** 0.85) * math.pi)
    return max(0.05, min(0.95, base + rng.uniform(-0.08, 0.08)))


def assign_contour_pitches(
    items: Sequence[tuple[float, float, bool, bool, int]],
    *,
    beats_per_bar_val: float = 4.0,
    key: str = "C major",
    key_changes: Sequence[Mapping[str, Any]] | None = None,
    chord_spans: Sequence[tuple[float, float, set[int]]] | None = None,
    contour: str = "arch",
    seed: int = 42,
    low_midi: int = 55,
    high_midi: int = 76,
) -> list[int]:
    """Assign singable, chord- & key-aware MIDI pitches to `(beat, dur, is_stressed, is_group_end, group_idx)`."""
    if not items:
        return []
    lo = max(36, min(96, int(low_midi)))
    hi = max(lo + 7, min(108, int(high_midi)))
    rng = random.Random(int(seed) * 7919 + 31)

    # Group lengths so each breath group gets its own normalized `u ∈ [0, 1]` arc
    group_counts: dict[int, int] = {}
    group_pos: list[int] = []
    for _b, _d, _st, _ge, gidx in items:
        pos = group_counts.get(gidx, 0)
        group_pos.append(pos)
        group_counts[gidx] = pos + 1

    pitches_out: list[int] = []
    prev_p: int | None = None
    prev_gidx: int | None = None
    repeat_run = 0
    max_step = 5 if contour == "conversational" else (9 if contour == "anthem" else 7)

    for idx, (beat, _dur, is_stressed, is_ge, gidx) in enumerate(items):
        bar_1 = max(1, int(math.floor(max(0.0, beat) / max(0.25, beats_per_bar_val))) + 1)
        eff_key = resolve_key_at_bar(key, key_changes, bar_1) if key_changes else key
        scale_pcs = _scale_pcs_for_key(eff_key)
        chord_pcs = _chord_pcs_at_beat(beat, eff_key, chord_spans)
        tonic_pc = _safe_key(eff_key)[0] % 12

        cands = [p for p in range(lo, hi + 1) if (p % 12) in scale_pcs]
        if not cands:
            cands = list(range(lo, hi + 1))

        g_len = max(1, group_counts[gidx])
        u = float(group_pos[idx]) / float(max(1, g_len - 1)) if g_len > 1 else 0.5
        t_norm = _contour_target_norm(contour, u, rng)
        target_p = lo + t_norm * float(hi - lo)
        if is_stressed and contour != "fall":
            target_p += 1.2

        is_new_group = (prev_gidx is None) or (gidx != prev_gidx)
        is_strong_beat = abs((beat % 1.0)) < 0.08 or abs((beat % 1.0) - 1.0) < 0.08
        best_p = cands[0]
        best_cost = 1e9
        for p in cands:
            pc = p % 12
            cost = abs(float(p) - target_p) * 0.90
            # Chord-tone lock on stressed syllables, strong beats, and phrase resolutions
            if pc in chord_pcs:
                cost -= 3.2 if (is_stressed or is_strong_beat or is_ge) else 0.9
            else:
                cost += 1.8 if (is_stressed or is_ge) else 0.1
            if is_ge and pc == tonic_pc:
                cost -= 1.6
            # Voice-leading smoothness inside a breath group
            if prev_p is not None and not is_new_group:
                jump = abs(p - prev_p)
                if jump > max_step:
                    cost += (jump - max_step) * 2.2
                elif jump == 0:
                    if contour == "conversational" and not is_stressed and repeat_run < 2:
                        cost -= 0.4
                    else:
                        cost += 1.2 + repeat_run * 1.5
                elif jump <= 3:
                    cost -= 0.55
            # Tiny deterministic tie-breaker for variety across seeds
            cost += rng.uniform(0.0, 0.35)
            if cost < best_cost:
                best_cost = cost
                best_p = p

        pitches_out.append(best_p)
        if prev_p == best_p and not is_new_group:
            repeat_run += 1
        else:
            repeat_run = 0
        prev_p = best_p
        prev_gidx = gidx

    return pitches_out


def generate_lyrics_melody(
    lyrics_text: str,
    *,
    existing_notes: Sequence[Mapping[str, Any]] = (),
    start_beat: float | None = None,
    end_beat: float | None = None,
    length_bars: float = 4.0,
    time_sig: str = "4/4",
    key: str = "C major",
    key_changes: Sequence[Mapping[str, Any]] | None = None,
    chord_spans: Sequence[tuple[float, float, set[int]]] | None = None,
    contour: str = "arch",
    seed: int = 42,
    low_midi: int = 55,
    high_midi: int = 76,
) -> tuple[list[dict[str, Any]], float, int, tuple[float, float]]:
    """Generate 1:1 Finnish syllable-aligned legato melody, optionally spliced into `[start_beat, end_beat)`."""
    c_norm = contour.strip().lower()
    if c_norm not in MELODY_CONTOURS:
        raise ValueError(f"Unknown melody contour `{contour}` (valid: {', '.join(MELODY_CONTOURS)})")
    syls = syllabify_finnish_prosody(lyrics_text)
    if not syls:
        raise ValueError("Lyrics text contains no singable Finnish syllables")

    bpb = beats_per_bar(time_sig)
    if start_beat is not None and end_beat is not None and float(end_beat) <= float(start_beat) + 1e-4:
        raise ValueError(f"`end` ({end_beat}) must be greater than `start` ({start_beat})")

    is_span_splice = start_beat is not None
    sb = float(start_beat) if start_beat is not None else 0.0
    eb = float(end_beat) if end_beat is not None else None

    rhythm_ev, used_end = build_prosody_rhythm(
        syls,
        start_beat=sb,
        end_beat=eb,
        beats_per_bar_val=bpb,
        contour=c_norm,
        seed=seed,
    )
    pitch_items = [
        (onset, dur, syl.is_word_start, syl.is_group_end, syl.breath_group_idx)
        for onset, dur, syl in rhythm_ev
    ]
    pitches = assign_contour_pitches(
        pitch_items,
        beats_per_bar_val=bpb,
        key=key,
        key_changes=key_changes,
        chord_spans=chord_spans,
        contour=c_norm,
        seed=seed,
        low_midi=low_midi,
        high_midi=high_midi,
    )

    new_notes: list[dict[str, Any]] = []
    for (onset, dur, syl), pitch in zip(rhythm_ev, pitches):
        vel = 104 if syl.is_word_start else (92 if syl.is_heavy else 84)
        new_notes.append(
            {
                "start_beat": round(onset, 4),
                "dur_beats": round(dur, 4),
                "pitch": int(pitch),
                "velocity": vel,
                "syllable": syl.text,
            }
        )

    span_hi = float(eb) if eb is not None else used_end
    if is_span_splice:
        kept: list[dict[str, Any]] = []
        for nt in existing_notes:
            nb = float(Decimal(str(nt.get("start_beat", 0))))
            if nb < sb - 1e-4 or nb >= span_hi - 1e-4:
                kept.append(dict(nt))
        merged = sorted([*kept, *new_notes], key=lambda n: (float(Decimal(str(n["start_beat"]))), int(n["pitch"])))
    else:
        merged = new_notes

    max_end_b = max((float(Decimal(str(n["start_beat"]))) + float(Decimal(str(n["dur_beats"]))) for n in merged), default=bpb)
    new_bars = max(float(length_bars), float(max(1, int(math.ceil((max_end_b - 1e-4) / max(1.0, bpb))))))
    return merged, new_bars, len(new_notes), (round(sb, 4), round(span_hi, 4))


def reintonate_phrase_notes(
    existing_notes: Sequence[Mapping[str, Any]],
    *,
    target_indices: Sequence[int] | None = None,
    start_beat: float | None = None,
    end_beat: float | None = None,
    time_sig: str = "4/4",
    key: str = "C major",
    key_changes: Sequence[Mapping[str, Any]] | None = None,
    chord_spans: Sequence[tuple[float, float, set[int]]] | None = None,
    contour: str = "arch",
    seed: int = 42,
    low_midi: int = 55,
    high_midi: int = 76,
) -> tuple[list[dict[str, Any]], int]:
    """Lock rhythm (`start_beat`, `dur_beats`, `syllable`, `shells`) and generate fresh chord/key-aware pitches."""
    c_norm = contour.strip().lower()
    if c_norm not in MELODY_CONTOURS:
        raise ValueError(f"Unknown melody contour `{contour}` (valid: {', '.join(MELODY_CONTOURS)})")
    if not existing_notes:
        raise ValueError("Phrase has 0 notes to re-intonate")
    if start_beat is not None and end_beat is not None and float(end_beat) <= float(start_beat) + 1e-4:
        raise ValueError(f"`end` ({end_beat}) must be greater than `start` ({start_beat})")

    out = [dict(n) for n in existing_notes]
    if target_indices is not None:
        idxs = sorted({i for i in target_indices if 0 <= i < len(out)})
    elif start_beat is not None or end_beat is not None:
        sb = float(start_beat) if start_beat is not None else -1e9
        eb = float(end_beat) if end_beat is not None else 1e9
        idxs = [
            i
            for i, n in enumerate(out)
            if sb - 1e-4 <= float(Decimal(str(n.get("start_beat", 0)))) < eb - 1e-4
        ]
    else:
        idxs = list(range(len(out)))

    if not idxs:
        raise ValueError("No notes matched the requested selection / beat range to re-intonate")

    # Sort target indices chronologically for coherent voice-leading & breath-group detection
    ordered_idxs = sorted(idxs, key=lambda i: (float(Decimal(str(out[i].get("start_beat", 0)))), int(out[i].get("pitch", 60))))
    pitch_items: list[tuple[float, float, bool, bool, int]] = []
    gidx = 0
    for pos, i in enumerate(ordered_idxs):
        nt = out[i]
        sb_n = float(Decimal(str(nt.get("start_beat", 0))))
        db_n = max(0.0625, float(Decimal(str(nt.get("dur_beats", 0.5)))))
        if pos > 0:
            prev_nt = out[ordered_idxs[pos - 1]]
            prev_end = float(Decimal(str(prev_nt.get("start_beat", 0)))) + float(Decimal(str(prev_nt.get("dur_beats", 0.5))))
            if sb_n - prev_end >= 0.35:
                gidx += 1
        is_ge = (pos == len(ordered_idxs) - 1)
        if not is_ge:
            nxt_nt = out[ordered_idxs[pos + 1]]
            nxt_sb = float(Decimal(str(nxt_nt.get("start_beat", 0))))
            if nxt_sb - (sb_n + db_n) >= 0.35:
                is_ge = True
        is_stressed = (pos == 0) or (abs(sb_n % 1.0) < 0.08) or (int(nt.get("velocity", 96)) >= 100)
        pitch_items.append((sb_n, db_n, is_stressed, is_ge, gidx))

    new_pitches = assign_contour_pitches(
        pitch_items,
        beats_per_bar_val=beats_per_bar(time_sig),
        key=key,
        key_changes=key_changes,
        chord_spans=chord_spans,
        contour=c_norm,
        seed=seed,
        low_midi=low_midi,
        high_midi=high_midi,
    )
    for i, npitch in zip(ordered_idxs, new_pitches):
        out[i]["pitch"] = int(npitch)
    return out, len(ordered_idxs)


__all__ = [
    "MELODY_CONTOURS",
    "SyllableSpec",
    "assign_contour_pitches",
    "build_prosody_rhythm",
    "generate_lyrics_melody",
    "reintonate_phrase_notes",
    "syllabify_finnish_prosody",
    "syllabify_finnish_word",
]
