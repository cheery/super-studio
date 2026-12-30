"""Pure-stdlib chord recognition & phrase progression extraction (`WRK-088` / `WRK-107`)."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
from typing import Any, Mapping, Sequence

from .kinds import beats_per_bar
from .procedural import (
    CHORD_QUALITIES,
    NOTE_TO_PC,
    ROMAN_DEGREE,
    SCALE_INTERVALS,
    _beats_per_bar_local,
    _prefer_flats_for_key,
    format_chord_duration,
    parse_chord_symbol,
    parse_key_signature,
    split_chord_duration,
)
from .harmony import (
    _ROMAN_LO,
    _ROMAN_UP,
    HarmonyResult,
    _split_mod_prefix,
    analyze_progression,
    join_progression_bars,
    split_progression_bars,
)

# ---------------------------------------------------------------------------
# Bidirectional Piano Roll / MIDI ↔ Harmony Studio Recognizer & Reorder (`WRK-088`)
# ---------------------------------------------------------------------------

_RECOGNITION_TEMPLATES: tuple[tuple[str, tuple[int, ...], float], ...] = (
    # (quality_suffix, pitch_class_intervals, simplicity_bonus)
    ("", (0, 4, 7), 1.40),
    ("m", (0, 3, 7), 1.38),
    ("5", (0, 7), 0.90),
    ("sus2", (0, 2, 7), 1.10),
    ("sus4", (0, 5, 7), 1.10),
    ("dim", (0, 3, 6), 1.12),
    ("aug", (0, 4, 8), 1.05),
    ("7", (0, 4, 7, 10), 1.28),
    ("maj7", (0, 4, 7, 11), 1.26),
    ("m7", (0, 3, 7, 10), 1.26),
    ("m7b5", (0, 3, 6, 10), 1.18),
    ("dim7", (0, 3, 6, 9), 1.15),
    ("6", (0, 4, 7, 9), 1.08),
    ("m6", (0, 3, 7, 9), 1.08),
    ("mmaj7", (0, 3, 7, 11), 1.05),
    ("add9", (0, 2, 4, 7), 1.14),
    ("madd9", (0, 2, 3, 7), 1.12),
    ("7sus4", (0, 5, 7, 10), 1.04),
    ("9", (0, 2, 4, 7, 10), 1.12),
    ("maj9", (0, 2, 4, 7, 11), 1.12),
    ("m9", (0, 2, 3, 7, 10), 1.12),
    ("maj7#11", (0, 4, 6, 7, 11), 0.98),
    ("11", (0, 2, 4, 5, 7, 10), 0.90),
    ("13", (0, 2, 4, 7, 9, 10), 0.90),
)


@dataclass(frozen=True)
class IdentifiedChord:
    """Recognized chord symbol & Roman degree for an arbitrary set of MIDI pitches (`WRK-088`)."""

    symbol: str
    roman: str
    root_pc: int
    bass_pc: int
    quality: str
    pitches: tuple[int, ...]
    score: float


def _pc_label_for_key(pc: int, key: str) -> str:
    names = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B") if _prefer_flats_for_key(key) else (
        "C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"
    )
    return names[int(pc) % 12]


def _roman_for_root_and_quality(
    root_pc: int,
    quality: str,
    target_pcs: frozenset[int],
    *,
    key: str,
) -> str | None:
    """Convert `(root_pc, quality)` to a verified Roman numeral token in `key` (round-trip checked)."""
    key_pc, mode = parse_key_signature(key)
    scale = SCALE_INTERVALS[mode]
    rel = (int(root_pc) - key_pc) % 12
    deg_prefix: tuple[str, int] | None = None
    for deg_i, sc_iv in enumerate(scale):
        if sc_iv == rel:
            deg_prefix = ("", deg_i)
            break
    if deg_prefix is None:
        for deg_i, sc_iv in enumerate(scale):
            if (sc_iv - 1) % 12 == rel:
                deg_prefix = ("b", deg_i)
                break
        if deg_prefix is None:
            for deg_i, sc_iv in enumerate(scale):
                if (sc_iv + 1) % 12 == rel:
                    deg_prefix = ("#", deg_i)
                    break
    if deg_prefix is None:
        return None
    acc, deg_i = deg_prefix
    is_minor_q = quality in ("m", "m7", "m9", "m6", "madd9", "m7b5", "mmaj7", "dim", "dim7")
    numeral = _ROMAN_LO[deg_i] if is_minor_q else _ROMAN_UP[deg_i]

    # Map letter quality to clean Roman suffix (e.g. `m` -> `""`, `m7` -> `"7"`, `m9` -> `"9"`)
    suf_map = {
        "": "",
        "m": "",
        "m7": "7",
        "m9": "9",
        "m6": "6",
        "madd9": "add9",
    }
    suf = suf_map.get(quality, quality)
    cand = f"{acc}{numeral}{suf}"
    try:
        rt_pts = parse_chord_symbol(cand, key=key, octave=3, voicing="close")
        if frozenset(p % 12 for p in rt_pts) == target_pcs:
            return cand
    except ValueError:
        pass
    # Fallback: try explicit full suffix
    cand2 = f"{acc}{numeral}{quality}"
    try:
        rt_pts2 = parse_chord_symbol(cand2, key=key, octave=3, voicing="close")
        if frozenset(p % 12 for p in rt_pts2) == target_pcs:
            return cand2
    except ValueError:
        pass
    return None


def identify_chord_pitches(
    pitches: Sequence[int],
    *,
    key: str = "C major",
) -> IdentifiedChord | None:
    """Identify the best-matching chord symbol & Roman degree for `pitches` (`>= 2` pitch classes, `WRK-088`)."""
    clean = sorted({int(p) for p in pitches if 0 <= int(p) <= 127})
    if len(clean) < 2:
        return None
    pcs = frozenset(p % 12 for p in clean)
    if len(pcs) < 2:
        return None
    bass_pc = clean[0] % 12

    best: tuple[float, int, str, frozenset[int]] | None = None
    for cand_root in sorted(pcs):
        is_root_bass = cand_root == bass_pc
        for qual, ivs, simp_bonus in _RECOGNITION_TEMPLATES:
            tmpl_pcs = frozenset((cand_root + iv) % 12 for iv in ivs)
            matched = len(pcs & tmpl_pcs)
            extra = len(pcs - tmpl_pcs)
            missing = len(tmpl_pcs - pcs)
            if matched < 2:
                continue
            if extra > 1 or missing > 1:
                continue
            if len(pcs) == 2 and qual != "5" and missing > 0:
                # For 2-note dyads, allow bare major/minor 3rds only as weak fallback behind power `5`
                if qual not in ("", "m"):
                    continue
            sc = (
                matched * 3.0
                + (10.0 if (extra == 0 and missing == 0) else 0.0)
                - extra * 4.0
                - missing * 2.6
                + (2.2 if is_root_bass else 0.0)
                + simp_bonus
            )
            if best is None or sc > best[0]:
                best = (sc, cand_root, qual, tmpl_pcs)

    if best is None:
        return None
    score, root_pc, qual, tmpl_pcs = best
    root_name = _pc_label_for_key(root_pc, key)
    bass_name = _pc_label_for_key(bass_pc, key)
    is_slash = (root_pc != bass_pc) and (qual not in ("dim7", "aug"))
    symbol = f"{root_name}{qual}/{bass_name}" if is_slash else f"{root_name}{qual}"

    roman: str | None = None
    if not is_slash:
        roman = _roman_for_root_and_quality(root_pc, qual, tmpl_pcs, key=key)
    return IdentifiedChord(
        symbol=symbol,
        roman=roman or symbol,
        root_pc=root_pc,
        bass_pc=bass_pc,
        quality=qual,
        pitches=tuple(clean),
        score=round(float(score), 3),
    )


def _snap_beat_dur(dur: float) -> float:
    snapped = round(float(dur) * 2.0) / 2.0
    return max(0.5, min(16.0, snapped))


def extract_progression_from_phrase(
    phrase_payload: Mapping[str, Any],
    *,
    key: str = "C major",
    roman: bool = True,
    max_slots: int = 16,
) -> HarmonyResult:
    """Read chords + exact beat durations from any played/drawn/rearranged `phrase` payload (`WRK-088`)."""
    raw_notes = list(phrase_payload.get("notes") or ())
    if not raw_notes:
        raise ValueError("Phrase contains no notes to read chords from")
    ts = str(phrase_payload.get("time_sig") or "4/4")
    bpb = _beats_per_bar_local(ts)
    length_bars = max(1.0, float(Decimal(str(phrase_payload.get("length_bars", 4)))))
    total_beats = length_bars * bpb

    # Normalize & sort notes
    norm_notes: list[tuple[float, float, int]] = []
    for nt in raw_notes:
        st = float(Decimal(str(nt.get("start_beat", 0))))
        du = max(0.0625, float(Decimal(str(nt.get("dur_beats", 1)))))
        pi = int(nt["pitch"])
        norm_notes.append((st, du, pi))
    norm_notes.sort(key=lambda x: (x[0], x[2]))

    # Cluster near-simultaneous onsets (<= 0.125 beats tolerates human MIDI roll)
    clusters: list[tuple[float, list[tuple[float, float, int]]]] = []
    for st, du, pi in norm_notes:
        if clusters and abs(st - clusters[-1][0]) <= 0.125:
            clusters[-1][1].append((st, du, pi))
        else:
            clusters.append((st, [(st, du, pi)]))

    chord_events: list[tuple[float, float, IdentifiedChord]] = []
    for ci, (cst, grp) in enumerate(clusters):
        st_q = round(cst * 4.0) / 4.0
        pitches = [p for _s, _d, p in grp]
        # If single attack on top of already-sustained notes, include sounding voices
        if len(set(p % 12 for p in pitches)) < 2:
            for ost, odu, opi in norm_notes:
                if ost < cst - 0.125 and (ost + odu) > cst + 0.05:
                    pitches.append(opi)
        ident = identify_chord_pitches(pitches, key=key)
        if ident is None:
            continue
        max_d = max(d for _s, d, _p in grp)
        chord_events.append((st_q, max_d, ident))

    if not chord_events:
        raise ValueError("No chords (2+ simultaneous notes) found in phrase — try `♪ From Mel` for single-note melodies")

    chord_events = chord_events[: max(1, int(max_slots))]
    tokens_with_dur: list[str] = []
    for idx, (st, max_d, ident) in enumerate(chord_events):
        if idx + 1 < len(chord_events):
            span = chord_events[idx + 1][0] - st
        else:
            rem = total_beats - st
            span = rem if (0.25 <= rem <= max(bpb * 2.0, max_d * 1.5)) else max_d
        dur_b = _snap_beat_dur(span if span > 0.25 else max_d)
        base_tok = ident.roman if roman else ident.symbol
        tokens_with_dur.append(format_chord_duration(base_tok, dur_b, default_beats=bpb))

    prog = " | ".join(tokens_with_dur)
    slots = tuple(analyze_progression(prog, key=key, time_sig=ts))
    sounding = " | ".join(
        format_chord_duration(s.sounding_name, s.dur_beats, default_beats=bpb) for s in slots
    )
    bars_n = max(1, int(math.ceil(sum(s.dur_beats for s in slots) / max(1e-6, bpb))))
    return HarmonyResult(
        progression=prog,
        sounding_progression=sounding,
        key=key,
        section="auto",
        bars=bars_n,
        chords_per_bar=1,
        slots=slots,
        melody_fit=None,
        time_sig=ts,
    )


def move_progression_slot(progression: str, slot_index: int, delta: int) -> tuple[str, int]:
    """Move `slot_index` left (`delta=-1`) or right (`delta=+1`) preserving durations & bar grouping (`WRK-088`)."""
    bars = split_progression_bars(progression)
    flat = [tok for b in bars for tok in b]
    n = len(flat)
    if n == 0:
        raise ValueError("Progression is empty")
    idx = int(slot_index)
    if not (0 <= idx < n):
        raise ValueError(f"slot_index {idx} out of range [0, {n - 1}]")
    target = max(0, min(n - 1, idx + int(delta)))
    if target == idx:
        return join_progression_bars(bars), idx
    item = flat.pop(idx)
    flat.insert(target, item)
    new_bars: list[list[str]] = []
    cur = 0
    for b in bars:
        k = len(b)
        new_bars.append(flat[cur : cur + k])
        cur += k
    return join_progression_bars(new_bars), target


def append_progression_chord(
    progression: str,
    token: str,
    *,
    dur_beats: float | None = None,
    time_sig: str = "4/4",
    max_slots: int = 16,
) -> str:
    """Append a chord token (with optional `:beats`) to `progression` cleanly (`WRK-088`)."""
    tok = (token or "").strip()
    if not tok:
        raise ValueError("token must not be empty")
    sym, exp_dur = split_chord_duration(tok)
    bpb = _beats_per_bar_local(time_sig)
    use_dur = exp_dur if exp_dur is not None else dur_beats
    formatted = format_chord_duration(sym, use_dur, default_beats=bpb)
    bars = split_progression_bars(progression)
    if sum(len(b) for b in bars) >= int(max_slots):
        raise ValueError(f"Maximum {max_slots} chords reached")
    bars.append([formatted])
    return join_progression_bars(bars)
