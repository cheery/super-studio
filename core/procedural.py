"""Pure-Python Composable Procedural Phrase Algebra (`core/procedural.py`).

Zero third-party, UI, engine, or GPU/ML imports (`G06-core-boundary` clean).
Every generator and combinator produces a canonical `phrase` payload dict so
procedural and handmade phrases compose seamlessly in `ProvenanceGraph` and
can be merged into a single polyphonic `phrase` or 1-click `Thaw`ed for editing.
"""
from __future__ import annotations

from decimal import Decimal
import math
import random
import re
from typing import Any, Mapping, Sequence


def _beats_per_bar_local(time_sig: str | None) -> float:
    s = str(time_sig or "4/4").strip()
    if "/" not in s:
        return 4.0
    parts = s.split("/", 1)
    try:
        num, den = int(parts[0]), int(parts[1])
        if num > 0 and den > 0:
            return float(num) * (4.0 / float(den))
    except ValueError:
        pass
    return 4.0


NOTE_TO_PC: dict[str, int] = {
    "C": 0,
    "C#": 1,
    "DB": 1,
    "D": 2,
    "D#": 3,
    "EB": 3,
    "E": 4,
    "FB": 4,
    "E#": 5,
    "F": 5,
    "F#": 6,
    "GB": 6,
    "G": 7,
    "G#": 8,
    "AB": 8,
    "A": 9,
    "A#": 10,
    "BB": 10,
    "B": 11,
    "CB": 11,
    "B#": 0,
}

SCALE_INTERVALS: dict[str, tuple[int, ...]] = {
    "major": (0, 2, 4, 5, 7, 9, 11),
    "minor": (0, 2, 3, 5, 7, 8, 10),
    "dorian": (0, 2, 3, 5, 7, 9, 10),
    "mixolydian": (0, 2, 4, 5, 7, 9, 10),
    "lydian": (0, 2, 4, 6, 7, 9, 11),
    "phrygian": (0, 1, 3, 5, 7, 8, 10),
    "locrian": (0, 1, 3, 5, 6, 8, 10),
}

CHORD_QUALITIES: dict[str, tuple[int, ...]] = {
    "": (0, 4, 7),
    "maj": (0, 4, 7),
    "M": (0, 4, 7),
    "m": (0, 3, 7),
    "min": (0, 3, 7),
    "-": (0, 3, 7),
    "7": (0, 4, 7, 10),
    "dom7": (0, 4, 7, 10),
    "maj7": (0, 4, 7, 11),
    "M7": (0, 4, 7, 11),
    "Δ": (0, 4, 7, 11),
    "Δ7": (0, 4, 7, 11),
    "m7": (0, 3, 7, 10),
    "min7": (0, 3, 7, 10),
    "-7": (0, 3, 7, 10),
    "mM7": (0, 3, 7, 11),
    "mmaj7": (0, 3, 7, 11),
    "dim": (0, 3, 6),
    "°": (0, 3, 6),
    "o": (0, 3, 6),
    "dim7": (0, 3, 6, 9),
    "°7": (0, 3, 6, 9),
    "o7": (0, 3, 6, 9),
    "m7b5": (0, 3, 6, 10),
    "ø": (0, 3, 6, 10),
    "ø7": (0, 3, 6, 10),
    "aug": (0, 4, 8),
    "+": (0, 4, 8),
    "sus2": (0, 2, 7),
    "sus4": (0, 5, 7),
    "sus": (0, 5, 7),
    "7sus4": (0, 5, 7, 10),
    "5": (0, 7),
    "6": (0, 4, 7, 9),
    "m6": (0, 3, 7, 9),
    "add9": (0, 4, 7, 14),
    "madd9": (0, 3, 7, 14),
    "9": (0, 4, 7, 10, 14),
    "maj9": (0, 4, 7, 11, 14),
    "m9": (0, 3, 7, 10, 14),
}

ROMAN_DEGREE: dict[str, int] = {
    "I": 0,
    "II": 1,
    "III": 2,
    "IV": 3,
    "V": 4,
    "VI": 5,
    "VII": 6,
}

VALID_VOICINGS = ("close", "open", "drop2", "shell", "power", "spread")
VALID_ARP_PATTERNS = ("up", "down", "updown", "downup", "chord", "random")
VALID_RHYTHM_MODES = ("chord", "arp_up", "arp_down", "arp_updown", "bass", "bass_oct")

_KEY_RE = re.compile(r"^\s*([A-Ga-g])([#b]?)\s*(.*)$")
_ROMAN_RE = re.compile(r"^([#b]?)(VII|VI|IV|V|III|II|I|vii|vi|iv|v|iii|ii|i)(.*)$")
_LETTER_CHORD_RE = re.compile(r"^([A-Ga-g])([#b]?)(.*)$")


def _dec(val: float | Decimal) -> Decimal:
    return Decimal(str(round(float(val), 4)))


def _clamp_pitch(p: int) -> int:
    return max(0, min(127, int(p)))


def _clamp_vel(v: int | float) -> int:
    return max(1, min(127, int(round(v))))


def _make_note(
    pitch: int,
    start_beat: float,
    dur_beats: float,
    velocity: int = 90,
    syllable: str = "",
    shells: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "pitch": _clamp_pitch(pitch),
        "start_beat": _dec(max(0.0, start_beat)),
        "dur_beats": _dec(max(0.03125, dur_beats)),
        "velocity": _clamp_vel(velocity),
    }
    if syllable:
        out["syllable"] = syllable
    if shells:
        out["shells"] = [dict(s) for s in shells]
    return out


def _note_start(nt: Mapping[str, Any]) -> float:
    return float(Decimal(str(nt.get("start_beat", 0))))


def _note_dur(nt: Mapping[str, Any]) -> float:
    return float(Decimal(str(nt.get("dur_beats", nt.get("duration_beats", 0.5)))))


def _note_vel(nt: Mapping[str, Any]) -> int:
    return _clamp_vel(int(nt.get("velocity", 90)))


def _phrase_bars(payload: Mapping[str, Any]) -> float:
    return max(0.25, float(Decimal(str(payload.get("length_bars", 4)))))


# ---------------------------------------------------------------------------
# Key & Chord Symbol Engine
# ---------------------------------------------------------------------------


def parse_key_signature(key: str) -> tuple[int, str]:
    """Parse a key string like `'C# major'`, `'A minor'`, `'Dm'`, or `'Bb dorian'` into `(root_pc, mode)`."""
    raw = (key or "C major").strip()
    m = _KEY_RE.match(raw)
    if not m:
        raise ValueError(f"Cannot parse key signature `{key}`")
    root_name = (m.group(1) + m.group(2)).upper()
    if root_name not in NOTE_TO_PC:
        raise ValueError(f"Unknown key root `{root_name}` in `{key}`")
    root_pc = NOTE_TO_PC[root_name]
    rest = m.group(3).strip().lower()
    if not rest or rest in ("maj", "major"):
        mode = "major"
    elif rest in ("m", "min", "minor"):
        mode = "minor"
    elif rest in SCALE_INTERVALS:
        mode = rest
    else:
        raise ValueError(f"Unsupported key mode `{rest}` in `{key}`")
    return root_pc, mode


def _apply_voicing(pitches: list[int], voicing: str) -> list[int]:
    if not pitches:
        return []
    v = (voicing or "close").strip().lower()
    if v not in VALID_VOICINGS:
        raise ValueError(f"Unsupported voicing `{voicing}` (expected one of {', '.join(VALID_VOICINGS)})")
    pts = sorted(pitches)
    if v == "close":
        return [_clamp_pitch(p) for p in pts]
    if v == "open":
        if len(pts) >= 3:
            pts[1] += 12
        return sorted({_clamp_pitch(p) for p in pts})
    if v == "drop2":
        if len(pts) >= 3:
            pts[-2] -= 12
        return sorted({_clamp_pitch(p) for p in pts})
    if v == "shell":
        if len(pts) >= 4:
            return [_clamp_pitch(pts[0]), _clamp_pitch(pts[1]), _clamp_pitch(pts[3])]
        if len(pts) == 3:
            return [_clamp_pitch(pts[0]), _clamp_pitch(pts[1]), _clamp_pitch(pts[2])]
        return [_clamp_pitch(p) for p in pts]
    if v == "power":
        root = pts[0]
        fifth = root + 7
        return sorted({_clamp_pitch(root), _clamp_pitch(fifth), _clamp_pitch(root + 12)})
    # spread: drop root an octave and keep upper voices bright
    root = pts[0]
    upper = [p for p in pts[1:]]
    if not upper:
        return sorted({_clamp_pitch(root - 12), _clamp_pitch(root)})
    return sorted({_clamp_pitch(root - 12), *(_clamp_pitch(p) for p in upper)})


def parse_chord_symbol(
    token: str,
    *,
    key: str = "C major",
    octave: int = 3,
    voicing: str = "close",
) -> list[int]:
    """Parse a letter chord (`Am7`, `F#m`, `C/E`) or Roman numeral (`i`, `VI`, `V7`) into MIDI pitches."""
    raw = token.strip()
    if not raw or raw.lower() in ("_", ".", "-", "nc", "n.c.", "rest"):
        return []
    if not (0 <= int(octave) <= 8):
        raise ValueError(f"Chord octave must be in [0, 8], got {octave}")

    # Optional slash bass (`C/E`, `Am7/G`)
    bass_pc: int | None = None
    chord_part = raw
    if "/" in raw:
        chord_part, bass_part = raw.split("/", 1)
        chord_part = chord_part.strip()
        bass_part = bass_part.strip()
        bm = _LETTER_CHORD_RE.match(bass_part)
        if not bm or bm.group(3):
            raise ValueError(f"Invalid slash bass `{bass_part}` in chord `{token}`")
        bname = (bm.group(1) + bm.group(2)).upper()
        if bname not in NOTE_TO_PC:
            raise ValueError(f"Unknown slash bass `{bass_part}` in chord `{token}`")
        bass_pc = NOTE_TO_PC[bname]

    root_pc: int
    intervals: tuple[int, ...]

    rm = _ROMAN_RE.match(chord_part)
    if rm:
        acc, numeral, suffix = rm.group(1), rm.group(2), rm.group(3).strip()
        key_pc, mode = parse_key_signature(key)
        scale = SCALE_INTERVALS[mode]
        deg = ROMAN_DEGREE[numeral.upper()]
        acc_semi = 1 if acc == "#" else (-1 if acc == "b" else 0)
        root_pc = (key_pc + scale[deg] + acc_semi) % 12
        is_lower = numeral.islower()

        if suffix:
            if suffix in CHORD_QUALITIES:
                # For minor numeral with `7` (e.g. `ii7`, `vi7`), make it m7 unless explicitly maj/dim
                if is_lower and suffix == "7":
                    intervals = CHORD_QUALITIES["m7"]
                elif is_lower and suffix == "9":
                    intervals = CHORD_QUALITIES["m9"]
                elif is_lower and suffix == "6":
                    intervals = CHORD_QUALITIES["m6"]
                else:
                    intervals = CHORD_QUALITIES[suffix]
            else:
                raise ValueError(f"Unsupported chord quality `{suffix}` in Roman chord `{token}`")
        else:
            # Diatonic triad if unmodified; uppercase/lowercase explicitly sets major/minor when borrowed
            third_iv = (scale[(deg + 2) % 7] - scale[deg]) % 12
            fifth_iv = (scale[(deg + 4) % 7] - scale[deg]) % 12
            if is_lower and third_iv == 4:
                third_iv = 3
            elif (not is_lower) and third_iv == 3:
                third_iv = 4
            intervals = (0, third_iv, fifth_iv)
    else:
        lm = _LETTER_CHORD_RE.match(chord_part)
        if not lm:
            raise ValueError(f"Cannot parse chord symbol `{token}`")
        rname = (lm.group(1) + lm.group(2)).upper()
        if rname not in NOTE_TO_PC:
            raise ValueError(f"Unknown chord root `{rname}` in `{token}`")
        root_pc = NOTE_TO_PC[rname]
        qual = lm.group(3).strip()
        if qual not in CHORD_QUALITIES:
            raise ValueError(f"Unsupported chord quality `{qual}` in `{token}`")
        intervals = CHORD_QUALITIES[qual]

    base_midi = (int(octave) + 1) * 12 + root_pc
    pitches = _apply_voicing([base_midi + iv for iv in intervals], voicing)
    if bass_pc is not None and pitches:
        lowest = pitches[0]
        # Place slash bass cleanly below the lowest chord tone
        bass_midi = lowest - ((lowest - bass_pc) % 12 or 12)
        pitches = sorted({_clamp_pitch(bass_midi), *pitches})
    return pitches


def parse_progression(progression: str, total_bars: float) -> list[tuple[float, float, str]]:
    """Parse pipe-separated bar chords (`'Am | F | C | G'` or `'Am F | C G'`) tiled across `total_bars`."""
    bars = float(total_bars)
    if bars <= 0:
        raise ValueError(f"total_bars must be > 0, got {total_bars}")
    raw = (progression or "").strip()
    if not raw:
        raise ValueError("Chord progression string must not be empty")

    raw_bars = [seg.strip() for seg in raw.split("|") if seg.strip()] if "|" in raw else [raw]
    if not raw_bars:
        raise ValueError("Chord progression contains no bars")

    # If no pipe was given and there are multiple whitespace tokens, treat each token as 1 bar
    if "|" not in raw:
        toks = raw.split()
        if len(toks) > 1:
            raw_bars = toks

    events: list[tuple[float, float, str]] = []
    total_beats = bars * 4.0
    bar_idx = 0
    cur_beat = 0.0
    while cur_beat < total_beats - 1e-6:
        bar_str = raw_bars[bar_idx % len(raw_bars)]
        bar_tokens = bar_str.split()
        bar_len = min(4.0, total_beats - cur_beat)
        slot_dur = bar_len / max(1, len(bar_tokens))
        for i, tok in enumerate(bar_tokens):
            st = cur_beat + i * slot_dur
            if st < total_beats - 1e-6:
                events.append((st, min(slot_dur, total_beats - st), tok))
        cur_beat += 4.0
        bar_idx += 1
    return events


# ---------------------------------------------------------------------------
# Generators (Sources -> canonical `phrase` payload)
# ---------------------------------------------------------------------------


def count_progression_bars(progression: str) -> int:
    """Count the natural bar length of a chord progression string (e.g. `'Am | F | G'` -> 3).

    Matches `parse_progression()` bar-splitting rules exactly so callers (`bars="auto"`)
    never truncate odd-length (3, 5, 6, 7, 12...) progressions.
    """
    raw = (progression or "").strip()
    if not raw:
        return 1
    if "|" in raw:
        raw_bars = [seg.strip() for seg in raw.split("|") if seg.strip()]
        return max(1, len(raw_bars))
    toks = raw.split()
    return max(1, len(toks))


def generate_chord_phrase(
    progression: str,
    *,
    key: str = "C major",
    bars: float | str | None = None,
    octave: int = 3,
    voicing: str = "close",
    velocity: int = 84,
    gate: float = 0.95,
    name: str = "",
) -> dict[str, Any]:
    """Generate a canonical block-chord `phrase` payload from a chord progression.

    When `bars` is `None` or `"auto"`, matches the natural bar count of `progression`
    (`count_progression_bars(progression)`) instead of truncating or padding.
    """
    if bars is None or (isinstance(bars, str) and bars.strip().lower() in ("", "auto", "none")):
        total_bars = float(count_progression_bars(progression))
    else:
        total_bars = float(bars)
    if total_bars <= 0 or total_bars > 64:
        raise ValueError(f"bars must be in (0, 64], got {bars}")
    g_ratio = max(0.1, min(1.0, float(gate)))
    slots = parse_progression(progression, total_bars)
    notes: list[dict[str, Any]] = []
    for st, dur, tok in slots:
        pitches = parse_chord_symbol(tok, key=key, octave=octave, voicing=voicing)
        ndur = max(0.0625, dur * g_ratio)
        for p in pitches:
            notes.append(_make_note(p, st, ndur, velocity=velocity))
    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    return {
        "name": name or f"Chords ({progression.strip()[:24]})",
        "length_bars": _dec(total_bars),
        "language": "",
        "lyrics_text": "",
        "notes": notes,
    }


def bjorklund_pattern(k: int, n: int, rotation: int = 0) -> list[int]:
    """Classic Bjorklund Euclidean rhythm generator `E(k, n, rotation)`."""
    ki = int(k)
    ni = int(n)
    if ni < 1 or ni > 128:
        raise ValueError(f"Euclidean steps `n` must be in [1, 128], got {n}")
    if ki < 0 or ki > ni:
        raise ValueError(f"Euclidean pulses `k` must be in [0, {ni}], got {k}")
    if ki == 0:
        return [0] * ni
    if ki == ni:
        return [1] * ni

    groups: list[list[int]] = [[1] for _ in range(ki)] + [[0] for _ in range(ni - ki)]
    num_ones = ki
    num_rem = ni - ki
    while num_rem > 1:
        pair_count = min(num_ones, num_rem)
        new_groups: list[list[int]] = []
        for i in range(pair_count):
            new_groups.append(groups[i] + groups[num_ones + i])
        if num_ones > pair_count:
            leftover = groups[pair_count:num_ones]
            new_groups.extend(leftover)
            num_ones = pair_count
            num_rem = len(leftover)
        else:
            leftover = groups[num_ones + pair_count :]
            new_groups.extend(leftover)
            num_ones = pair_count
            num_rem = len(leftover)
        groups = new_groups

    pattern = [bit for grp in groups for bit in grp]
    rot = int(rotation) % ni
    if rot:
        pattern = pattern[-rot:] + pattern[:-rot]
    return pattern


def generate_euclidean_phrase(
    k: int,
    n: int,
    *,
    rotation: int = 0,
    step_beats: float = 0.25,
    bars: float = 4.0,
    pitch: int = 60,
    velocity: int = 92,
    accent_velocity: int = 116,
    accent_every: int = 4,
    swing: float = 0.0,
    gate: float = 0.8,
    name: str = "",
) -> dict[str, Any]:
    """Generate a canonical Euclidean rhythm `phrase` payload (`E(k, n, rot)`)."""
    step = float(step_beats)
    if step <= 0 or step > 4.0:
        raise ValueError(f"step_beats must be in (0, 4.0], got {step_beats}")
    total_bars = float(bars)
    if total_bars <= 0 or total_bars > 64:
        raise ValueError(f"bars must be in (0, 64], got {bars}")
    sw = max(0.0, min(0.45, float(swing)))
    g_ratio = max(0.1, min(1.0, float(gate)))
    pat = bjorklund_pattern(k, n, rotation=rotation)

    total_beats = total_bars * 4.0
    total_steps = int(round(total_beats / step))
    notes: list[dict[str, Any]] = []
    for s_idx in range(total_steps):
        if not pat[s_idx % len(pat)]:
            continue
        st = s_idx * step
        if s_idx % 2 == 1 and sw > 0.0:
            st += step * sw
        if st >= total_beats - 1e-6:
            break
        dur = min(step * g_ratio, total_beats - st)
        vel = accent_velocity if (accent_every > 0 and s_idx % int(accent_every) == 0) else velocity
        notes.append(_make_note(pitch, st, dur, velocity=vel))

    return {
        "name": name or f"Euclidean E({int(k)},{int(n)})",
        "length_bars": _dec(total_bars),
        "language": "",
        "lyrics_text": "",
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# Combinators (`phrase` [+ `phrase`] -> canonical `phrase` payload)
# ---------------------------------------------------------------------------


def _active_pitches_at(
    notes: Sequence[Mapping[str, Any]],
    beat: float,
    period_beats: float,
) -> tuple[list[int], int]:
    """Sample all active pitches (and mean velocity) at `beat` modulo `period_beats`."""
    if not notes or period_beats <= 0:
        return [], 90
    t = beat % period_beats
    active: list[tuple[int, int]] = []
    for nt in notes:
        st = _note_start(nt)
        en = st + _note_dur(nt)
        if st - 1e-6 <= t < en - 1e-6:
            active.append((int(nt["pitch"]), _note_vel(nt)))
    if not active:
        return [], 90
    pitches = sorted({p for p, _ in active})
    avg_vel = int(round(sum(v for _, v in active) / len(active)))
    return pitches, _clamp_vel(avg_vel)


def _expand_octaves(pitches: Sequence[int], octaves: int) -> list[int]:
    oct_n = max(1, min(4, int(octaves)))
    out: list[int] = []
    for oc in range(oct_n):
        for p in pitches:
            cand = _clamp_pitch(p + 12 * oc)
            if cand not in out:
                out.append(cand)
    return sorted(out)


def _select_arp_pitch(
    pool: Sequence[int],
    step_idx: int,
    pattern: str,
    rng: random.Random,
) -> int:
    if not pool:
        raise ValueError("Empty pitch pool")
    if len(pool) == 1:
        return pool[0]
    pat = pattern.strip().lower()
    if pat == "up":
        return pool[step_idx % len(pool)]
    if pat == "down":
        return pool[-(step_idx % len(pool)) - 1]
    if pat == "updown":
        seq = list(pool) + list(reversed(pool[1:-1]))
        return seq[step_idx % len(seq)]
    if pat == "downup":
        rev = list(reversed(pool))
        seq = rev + list(pool[1:-1])
        return seq[step_idx % len(seq)]
    if pat == "random":
        return rng.choice(pool)
    return pool[step_idx % len(pool)]


def arpeggiate_phrase(
    src_payload: Mapping[str, Any],
    *,
    pattern: str = "up",
    rate_beats: float = 0.25,
    octaves: int = 1,
    gate: float = 0.85,
    seed: int = 42,
    name: str = "",
) -> dict[str, Any]:
    """Turn any chord/polyphonic `phrase` (procedural or hand-drawn) into an arpeggio `phrase`."""
    pat = (pattern or "up").strip().lower()
    if pat not in VALID_ARP_PATTERNS:
        raise ValueError(f"Unsupported arp pattern `{pattern}` (expected one of {', '.join(VALID_ARP_PATTERNS)})")
    rate = float(rate_beats)
    if rate <= 0 or rate > 4.0:
        raise ValueError(f"rate_beats must be in (0, 4.0], got {rate_beats}")
    g_ratio = max(0.1, min(1.0, float(gate)))
    bars = _phrase_bars(src_payload)
    total_beats = bars * 4.0
    src_notes = list(src_payload.get("notes") or ())
    rng = random.Random(int(seed))

    notes: list[dict[str, Any]] = []
    step_count = int(round(total_beats / rate))
    arp_idx = 0
    for s in range(step_count):
        t = s * rate
        if t >= total_beats - 1e-6:
            break
        active, avg_vel = _active_pitches_at(src_notes, t, total_beats)
        if not active:
            continue
        pool = _expand_octaves(active, octaves)
        dur = min(rate * g_ratio, total_beats - t)
        if pat == "chord":
            for p in pool:
                notes.append(_make_note(p, t, dur, velocity=avg_vel))
        else:
            p = _select_arp_pitch(pool, arp_idx, pat, rng)
            notes.append(_make_note(p, t, dur, velocity=avg_vel))
            arp_idx += 1

    base_name = str(src_payload.get("name") or "Phrase")
    return {
        "name": name or f"{base_name} (Arp {pat})",
        "length_bars": _dec(bars),
        "language": "",
        "lyrics_text": "",
        "notes": notes,
    }


def apply_rhythm_to_phrase(
    harmony_payload: Mapping[str, Any],
    rhythm_payload: Mapping[str, Any],
    *,
    mode: str = "chord",
    octaves: int = 1,
    gate: float = 0.9,
    seed: int = 42,
    name: str = "",
) -> dict[str, Any]:
    """Gate/drive a harmony `phrase` with a rhythm `phrase` (wrapping whichever is shorter)."""
    m = (mode or "chord").strip().lower()
    if m not in VALID_RHYTHM_MODES:
        raise ValueError(f"Unsupported rhythm mode `{mode}` (expected one of {', '.join(VALID_RHYTHM_MODES)})")
    g_ratio = max(0.1, min(1.0, float(gate)))

    h_bars = _phrase_bars(harmony_payload)
    r_bars = _phrase_bars(rhythm_payload)
    out_bars = max(h_bars, r_bars)
    h_period = h_bars * 4.0
    r_period = r_bars * 4.0
    total_beats = out_bars * 4.0

    h_notes = list(harmony_payload.get("notes") or ())
    r_notes = list(rhythm_payload.get("notes") or ())
    if not r_notes or not h_notes:
        return {
            "name": name or f"{harmony_payload.get('name', 'Harmony')} × Rhythm",
            "length_bars": _dec(out_bars),
            "language": "",
            "lyrics_text": "",
            "notes": [],
        }

    # Collapse simultaneous rhythm hits into distinct rhythmic onset slots (max velocity, max dur)
    slot_map: dict[int, tuple[float, float, int]] = {}
    for rn in r_notes:
        st = _note_start(rn)
        dur = _note_dur(rn)
        vel = _note_vel(rn)
        key_i = int(round(st * 1000))
        if key_i not in slot_map or vel > slot_map[key_i][2]:
            slot_map[key_i] = (st, dur, vel)
    rhythm_slots = sorted(slot_map.values(), key=lambda x: x[0])

    # Tile rhythm slots across total_beats
    tiled_hits: list[tuple[float, float, int]] = []
    rep = 0
    while rep * r_period < total_beats - 1e-6:
        offset = rep * r_period
        for st, dur, vel in rhythm_slots:
            t = offset + st
            if t < total_beats - 1e-6:
                tiled_hits.append((t, min(dur, total_beats - t), vel))
        rep += 1

    rng = random.Random(int(seed))
    notes: list[dict[str, Any]] = []
    step_idx = 0
    for t, dur, vel in tiled_hits:
        active, _avg = _active_pitches_at(h_notes, t, h_period)
        if not active:
            continue
        ndur = max(0.0625, min(dur * g_ratio, total_beats - t))
        if m == "chord":
            for p in active:
                notes.append(_make_note(p, t, ndur, velocity=vel))
        elif m == "bass":
            notes.append(_make_note(active[0], t, ndur, velocity=vel))
        elif m == "bass_oct":
            notes.append(_make_note(_clamp_pitch(active[0] - 12), t, ndur, velocity=vel))
        else:
            arp_pat = m[4:] if m.startswith("arp_") else "up"
            pool = _expand_octaves(active, octaves)
            p = _select_arp_pitch(pool, step_idx, arp_pat, rng)
            notes.append(_make_note(p, t, ndur, velocity=vel))
            step_idx += 1

    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    h_name = str(harmony_payload.get("name") or "Harmony")
    return {
        "name": name or f"{h_name} × {m}",
        "length_bars": _dec(out_bars),
        "language": "",
        "lyrics_text": "",
        "notes": notes,
    }


def merge_phrases(
    payloads: Sequence[Mapping[str, Any]],
    *,
    bars: float | None = None,
    dedupe: bool = True,
    name: str = "",
) -> dict[str, Any]:
    """Compose 2+ phrases into ONE single canonical `phrase` object (polyphonic merge)."""
    if len(payloads) < 2:
        raise ValueError(f"`phrase.merge` requires at least 2 phrases (got {len(payloads)})")
    out_bars = float(bars) if bars is not None else max(_phrase_bars(p) for p in payloads)
    if out_bars <= 0 or out_bars > 64:
        raise ValueError(f"bars must be in (0, 64], got {out_bars}")
    total_beats = out_bars * 4.0

    merged: list[dict[str, Any]] = []
    for pl in payloads:
        for nt in pl.get("notes") or ():
            st = _note_start(nt)
            if st >= total_beats - 1e-6:
                continue
            dur = min(_note_dur(nt), total_beats - st)
            merged.append(
                _make_note(
                    int(nt["pitch"]),
                    st,
                    dur,
                    velocity=_note_vel(nt),
                    syllable=str(nt.get("syllable", "")),
                )
            )

    if dedupe:
        best: dict[tuple[int, int], dict[str, Any]] = {}
        for nt in merged:
            k = (int(round(_note_start(nt) * 10000)), int(nt["pitch"]))
            prev = best.get(k)
            if prev is None or _note_vel(nt) > _note_vel(prev):
                best[k] = nt
            elif _note_vel(nt) == _note_vel(prev) and _note_dur(nt) > _note_dur(prev):
                best[k] = nt
        merged = list(best.values())

    merged.sort(key=lambda n: (_note_start(n), int(n["pitch"])))

    # Preserve non-empty lyrics if exactly one (or first) source carries lyrics
    lyrics = ""
    lang = ""
    for pl in payloads:
        lt = str(pl.get("lyrics_text", "")).strip()
        if lt:
            lyrics = lt
            lang = str(pl.get("language", ""))
            break

    first_name = str(payloads[0].get("name") or "Phrase")
    return {
        "name": name or f"{first_name} + {len(payloads) - 1} merged",
        "length_bars": _dec(out_bars),
        "language": lang,
        "lyrics_text": lyrics,
        "notes": merged,
    }


def _format_concat_name(names: Sequence[str]) -> str:
    """Build a concise, distinct label for concatenated phrases (`Phrase A + Tail`)."""
    cleaned = [str(n or "Phrase").strip() or "Phrase" for n in names]
    if not cleaned:
        return "Phrase"
    if len(cleaned) == 1:
        out = cleaned[0]
    else:
        a, b = cleaned[0], cleaned[1]
        if b.startswith(a + " ") and len(b) > len(a) + 1:
            b_short = b[len(a) + 1 :].strip()
        else:
            b_short = b
        out = f"{a} + {b_short}" if len(cleaned) == 2 else f"{a} + {b_short} (+{len(cleaned) - 2})"
    return out if len(out) <= 48 else (out[:47].rstrip() + "…")


def _has_non_tag_lyrics(text: str) -> bool:
    for ln in text.splitlines():
        s = ln.strip()
        if s and not (s.startswith("[") and s.endswith("]")):
            return True
    return False


def concat_phrases(
    payloads: Sequence[Mapping[str, Any]],
    *,
    name: str = "",
) -> dict[str, Any]:
    """Chain 2+ phrases sequentially into one longer canonical `phrase`."""
    if len(payloads) < 2:
        raise ValueError(f"`phrase.concat` requires at least 2 phrases (got {len(payloads)})")

    notes: list[dict[str, Any]] = []
    lyrics_parts: list[str] = []
    lang = ""
    total_bars = 0.0
    beat_offset = 0.0

    for pl in payloads:
        pb = _phrase_bars(pl)
        for nt in pl.get("notes") or ():
            notes.append(
                _make_note(
                    int(nt["pitch"]),
                    beat_offset + _note_start(nt),
                    _note_dur(nt),
                    velocity=_note_vel(nt),
                    syllable=str(nt.get("syllable", "")),
                )
            )
        lt = str(pl.get("lyrics_text", "")).strip()
        if lt and _has_non_tag_lyrics(lt):
            lyrics_parts.append(lt)
            if not lang:
                lang = str(pl.get("language", ""))
        total_bars += pb
        beat_offset += pb * 4.0

    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    auto_name = _format_concat_name([str(pl.get("name") or "Phrase") for pl in payloads])
    return {
        "name": name or auto_name,
        "length_bars": _dec(total_bars),
        "language": lang,
        "lyrics_text": "\n".join(lyrics_parts),
        "notes": notes,
    }


def _diatonic_shift(pitch: int, degree: int, root_pc: int, scale: tuple[int, ...]) -> int:
    """Shift `pitch` by `degree` musical interval (`+3` = +2 scale steps, `-3` = -2 scale steps, `+1`/`0` = unison)."""
    d = int(degree)
    if d == 0 or abs(d) == 1:
        return _clamp_pitch(pitch)
    steps = (d - 1) if d > 0 else (d + 1)
    # Build sorted scale pitches across MIDI 0..127
    scale_notes = [m for m in range(128) if ((m - root_pc) % 12) in scale]
    # Find nearest scale note index
    nearest_idx = min(range(len(scale_notes)), key=lambda i: (abs(scale_notes[i] - pitch), i))
    target_idx = max(0, min(len(scale_notes) - 1, nearest_idx + steps))
    return scale_notes[target_idx]


def harmonize_phrase(
    src_payload: Mapping[str, Any],
    *,
    degree: int = 3,
    key: str = "C major",
    include_source: bool = False,
    velocity_scale: float = 0.88,
    name: str = "",
) -> dict[str, Any]:
    """Diatonically harmonize a `phrase` locked to `key`; optionally layer with original in one `phrase`."""
    deg = int(degree)
    if deg == 0 or not (-15 <= deg <= 15):
        raise ValueError(f"Harmony degree must be non-zero in [-15, 15], got {degree}")
    root_pc, mode = parse_key_signature(key)
    scale = SCALE_INTERVALS[mode]
    vscale = max(0.2, min(1.5, float(velocity_scale)))
    bars = _phrase_bars(src_payload)

    harm_notes: list[dict[str, Any]] = []
    for nt in src_payload.get("notes") or ():
        p = int(nt["pitch"])
        hp = _diatonic_shift(p, deg, root_pc, scale)
        harm_notes.append(
            _make_note(
                hp,
                _note_start(nt),
                _note_dur(nt),
                velocity=_clamp_vel(_note_vel(nt) * vscale),
                syllable=str(nt.get("syllable", "")),
            )
        )

    sign = "+" if deg > 0 else ""
    base_name = str(src_payload.get("name") or "Phrase")
    out_payload = {
        "name": name or f"{base_name} (Harm {sign}{deg})",
        "length_bars": _dec(bars),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": harm_notes,
    }
    if include_source:
        return merge_phrases([src_payload, out_payload], bars=bars, name=out_payload["name"])
    return out_payload


def humanize_phrase(
    src_payload: Mapping[str, Any],
    *,
    timing_beats: float = 0.02,
    vel_jitter: int = 10,
    seed: int = 42,
    name: str = "",
) -> dict[str, Any]:
    """Apply deterministic seeded micro-timing & velocity humanization to a `phrase`."""
    tb = max(0.0, min(0.25, float(timing_beats)))
    vj = max(0, min(40, int(vel_jitter)))
    bars = _phrase_bars(src_payload)
    total_beats = bars * 4.0
    rng = random.Random(int(seed))

    notes: list[dict[str, Any]] = []
    for nt in src_payload.get("notes") or ():
        st = _note_start(nt) + (rng.uniform(-tb, tb) if tb > 0 else 0.0)
        st = max(0.0, min(total_beats - 0.03125, st))
        dur = min(_note_dur(nt), total_beats - st)
        vel = _note_vel(nt) + (rng.randint(-vj, vj) if vj > 0 else 0)
        notes.append(
            _make_note(
                int(nt["pitch"]),
                st,
                dur,
                velocity=vel,
                syllable=str(nt.get("syllable", "")),
            )
        )

    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    return {
        "name": name or f"{base_name} (Humanized)",
        "length_bars": _dec(bars),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": notes,
    }


def repeat_phrase(
    src_payload: Mapping[str, Any],
    *,
    times: int = 2,
    name: str = "",
) -> dict[str, Any]:
    """Repeat a `phrase` `times` (`2..16`) sequentially into one longer `phrase`."""
    t = int(times)
    if not (2 <= t <= 16):
        raise ValueError(f"repeat `times` must be in [2, 16], got {times}")
    base_name = str(src_payload.get("name") or "Phrase")
    return concat_phrases([src_payload] * t, name=name or f"{base_name} (×{t})")


def slice_phrase(
    src_payload: Mapping[str, Any],
    *,
    start_bar: float = 0.0,
    end_bar: float | None = None,
    name: str = "",
) -> dict[str, Any]:
    """Extract bars `[start_bar, end_bar)` from `src_payload`, shifting note starts to beat 0 (`SPEC-034`)."""
    src_bars = _phrase_bars(src_payload)
    sb = float(start_bar)
    eb = float(src_bars if end_bar is None else end_bar)
    if sb < 0.0:
        raise ValueError(f"slice `start_bar` must be >= 0, got {start_bar}")
    if sb >= src_bars:
        raise ValueError(f"slice `start_bar` ({sb:g}) must be < source length ({src_bars:g} bars)")
    if eb <= sb:
        raise ValueError(f"slice `end_bar` ({eb:g}) must be > `start_bar` ({sb:g})")
    eb = min(eb, src_bars)

    ts = str(src_payload.get("time_sig") or "4/4")
    bpb = _beats_per_bar_local(ts)
    start_beat = sb * bpb
    end_beat = eb * bpb
    span_beats = end_beat - start_beat
    notes: list[dict[str, Any]] = []
    for nt in src_payload.get("notes") or ():
        ns = _note_start(nt)
        nd = _note_dur(nt)
        ne = ns + nd
        if ne <= start_beat + 1e-6 or ns >= end_beat - 1e-6:
            continue
        clipped_s = max(ns, start_beat) - start_beat
        clipped_e = min(ne, end_beat) - start_beat
        clipped_d = max(0.03125, min(span_beats - clipped_s, clipped_e - clipped_s))
        notes.append(
            _make_note(
                int(nt["pitch"]),
                clipped_s,
                clipped_d,
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    out: dict[str, Any] = {
        "name": name or f"{base_name} (Slice {sb:g}-{eb:g})",
        "length_bars": _dec(eb - sb),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": "",
        "notes": notes,
    }
    if ts and ts != "4/4":
        out["time_sig"] = ts
    return out


def invert_phrase(
    src_payload: Mapping[str, Any],
    *,
    axis_pitch: int | None = None,
    key: str = "C major",
    diatonic: bool = True,
    name: str = "",
) -> dict[str, Any]:
    """Mirror/invert melody pitches around `axis_pitch` (diatonically in `key` or chromatically) (`SPEC-034`)."""
    raw_notes = list(src_payload.get("notes") or ())
    if axis_pitch is None:
        if raw_notes:
            first_nt = min(raw_notes, key=lambda n: (_note_start(n), int(n["pitch"])))
            axis = _clamp_pitch(int(first_nt["pitch"]))
        else:
            axis = 60
    else:
        axis = _clamp_pitch(int(axis_pitch))

    scale_notes: list[int] = []
    axis_idx = 0
    if diatonic:
        root_pc, mode = parse_key_signature(key)
        scale = SCALE_INTERVALS.get(mode, SCALE_INTERVALS["major"])
        scale_notes = [m for m in range(128) if ((m - root_pc) % 12) in scale]
        axis_idx = min(range(len(scale_notes)), key=lambda i: (abs(scale_notes[i] - axis), i))

    notes: list[dict[str, Any]] = []
    for nt in raw_notes:
        p = int(nt["pitch"])
        if diatonic and scale_notes:
            p_idx = min(range(len(scale_notes)), key=lambda i: (abs(scale_notes[i] - p), i))
            inv_idx = max(0, min(len(scale_notes) - 1, 2 * axis_idx - p_idx))
            new_p = scale_notes[inv_idx]
        else:
            new_p = _clamp_pitch(2 * axis - p)
        notes.append(
            _make_note(
                new_p,
                _note_start(nt),
                _note_dur(nt),
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    ts = str(src_payload.get("time_sig") or "4/4")
    out: dict[str, Any] = {
        "name": name or f"{base_name} (Invert{' dia' if diatonic else ' chr'})",
        "length_bars": _dec(_phrase_bars(src_payload)),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": notes,
    }
    if ts and ts != "4/4":
        out["time_sig"] = ts
    return out


def retrograde_phrase(
    src_payload: Mapping[str, Any],
    *,
    name: str = "",
) -> dict[str, Any]:
    """Reverse a phrase in time within its bar span (`SPEC-034`)."""
    bars = _phrase_bars(src_payload)
    ts = str(src_payload.get("time_sig") or "4/4")
    bpb = _beats_per_bar_local(ts)
    total_beats = bars * bpb
    notes: list[dict[str, Any]] = []
    for nt in src_payload.get("notes") or ():
        ns = _note_start(nt)
        nd = _note_dur(nt)
        new_s = max(0.0, total_beats - (ns + nd))
        notes.append(
            _make_note(
                int(nt["pitch"]),
                new_s,
                nd,
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    out: dict[str, Any] = {
        "name": name or f"{base_name} (Retro)",
        "length_bars": _dec(bars),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": "",
        "notes": notes,
    }
    if ts and ts != "4/4":
        out["time_sig"] = ts
    return out


def scale_time_phrase(
    src_payload: Mapping[str, Any],
    *,
    factor: float = 0.5,
    name: str = "",
) -> dict[str, Any]:
    """Scale note timing & duration by `factor` (`0.5` = double-time, `2.0` = half-time) (`SPEC-034`)."""
    f = float(factor)
    if not (0.125 <= f <= 8.0):
        raise ValueError(f"scale_time `factor` must be in [0.125, 8.0], got {factor}")
    bars = max(0.25, _phrase_bars(src_payload) * f)
    ts = str(src_payload.get("time_sig") or "4/4")
    notes: list[dict[str, Any]] = []
    for nt in src_payload.get("notes") or ():
        notes.append(
            _make_note(
                int(nt["pitch"]),
                _note_start(nt) * f,
                _note_dur(nt) * f,
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    out: dict[str, Any] = {
        "name": name or f"{base_name} (×{f:g}t)",
        "length_bars": _dec(bars),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": notes,
    }
    if ts and ts != "4/4":
        out["time_sig"] = ts
    return out


VALID_VOICING_SHAPES: tuple[str, ...] = (
    "keep",
    "close",
    "open",
    "drop2",
    "drop3",
    "spread",
    "inv1",
    "inv2",
    "inv_dn",
)

VALID_BLOCK_FX_KINDS: tuple[str, ...] = (
    "voicing",
    "arp",
    "rhythm",
    "follow_chords",
    "swing",
    "harmonize",
    "invert",
    "retrograde",
    "time_scale",
    "repeat",
    "humanize",
    "transpose",
)


def follow_chords_phrase(
    src_payload: Mapping[str, Any],
    chord_payload: Mapping[str, Any],
    *,
    mode: str = "root",
    name: str = "",
) -> dict[str, Any]:
    """Transpose/adapt a motif automatically along a chord-progression phrase (`WRK-047`).

    - `mode="root"`: shifts each note by the shortest semitone delta from the first chord's root
      to the active chord's root at that beat (e.g. a 2-bar C boogie riff tiled across `C7 | F7 | G7`
      automatically shifts `+5` over `F7` and `-5` over `G7`!).
    - `mode="snap_tones"`: shifts by root delta and snaps each pitch to the nearest chord tone PC.
    """
    m_spans, m_total = compute_phrase_mask_spans(chord_payload)
    src_notes = list(src_payload.get("notes") or ())
    if not m_spans or m_total <= 0.0 or not src_notes:
        return dict(src_payload)

    base_span = next((sp for sp in m_spans if sp.get("pitches")), None)
    if base_span is None:
        return dict(src_payload)
    base_root_pc = min(int(p) for p in base_span["pitches"]) % 12
    eff_mode = str(mode or "root").strip().lower()
    bpb = _beats_per_bar_local(str(src_payload.get("time_sig") or "4/4"))
    src_bars = _phrase_bars(src_payload)
    src_total_beats = max(bpb, src_bars * bpb)
    target_beats = max(src_total_beats, m_total)
    n_tiles = max(1, int(math.ceil((target_beats - 1e-4) / src_total_beats)))

    def _span_at(b: float) -> Mapping[str, Any]:
        b_mod = b % m_total
        for sp in m_spans:
            if float(sp["start_beat"]) - 1e-4 <= b_mod < float(sp["end_beat"]) - 1e-4:
                return sp
        return m_spans[-1]

    out_notes: list[dict[str, Any]] = []
    for tile_i in range(n_tiles):
        off_b = tile_i * src_total_beats
        for nt in src_notes:
            sb = off_b + _note_start(nt)
            if sb >= target_beats - 1e-4:
                continue
            dur = min(_note_dur(nt), max(0.0625, target_beats - sb))
            sp = _span_at(sb)
            sp_pitches = sp.get("pitches") or ()
            delta = 0
            if sp_pitches:
                cur_root_pc = min(int(p) for p in sp_pitches) % 12
                # [-4, +7] maps I=0, II=+2, III=+4, IV=+5, V=+7, VI=-3, bVII=-2, VII=-1
                delta = ((cur_root_pc - base_root_pc + 4) % 12) - 4
            p_new = _clamp_pitch(int(nt["pitch"]) + delta)
            if eff_mode == "snap_tones":
                pcs = sp.get("pcs") or ()
                if pcs and (p_new % 12) not in pcs:
                    for step in range(1, 7):
                        if (p_new + step) <= 127 and ((p_new + step) % 12) in pcs:
                            p_new = p_new + step
                            break
                        if (p_new - step) >= 0 and ((p_new - step) % 12) in pcs:
                            p_new = p_new - step
                            break
            out_notes.append(
                _make_note(
                    p_new,
                    sb,
                    dur,
                    velocity=_note_vel(nt),
                    syllable=str(nt.get("syllable", "")),
                    shells=nt.get("shells"),
                )
            )
    out_notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    chd_name = str(chord_payload.get("name") or "Chords")
    out_bars = max(src_bars, target_beats / max(0.25, bpb))
    out: dict[str, Any] = {
        "name": name or f"{base_name} → {chd_name}",
        "length_bars": _dec(out_bars),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": out_notes,
    }
    ts = str(src_payload.get("time_sig", "") or "")
    if ts and ts != "4/4":
        out["time_sig"] = ts
    return out


def swing_phrase(
    src_payload: Mapping[str, Any],
    *,
    amount: float = 0.667,
    grid_beats: float = 0.5,
    name: str = "",
) -> dict[str, Any]:
    """Warp straight `grid_beats` (e.g. `0.5` = 8th, `0.25` = 16th) off-beats into authentic Swing/Shuffle (`SPEC-041`)."""
    amt = max(0.50, min(0.75, float(amount)))
    g = max(0.125, min(2.0, float(grid_beats)))
    pair = g * 2.0
    src_notes = list(src_payload.get("notes") or ())
    if abs(amt - 0.50) < 1e-4 or not src_notes:
        return dict(src_payload)

    def _warp_beat(b: float) -> float:
        idx = math.floor((b + 1e-6) / pair)
        rem = b - idx * pair
        frac = rem / pair
        if frac <= 0.5:
            warped = (frac / 0.5) * amt
        else:
            warped = amt + ((frac - 0.5) / 0.5) * (1.0 - amt)
        return max(0.0, round((idx + warped) * pair, 4))

    notes: list[dict[str, Any]] = []
    for nt in src_notes:
        sb0 = _note_start(nt)
        eb0 = sb0 + _note_dur(nt)
        sb1 = _warp_beat(sb0)
        eb1 = _warp_beat(eb0)
        dur1 = max(0.0625, round(eb1 - sb1, 4))
        notes.append(
            _make_note(
                int(nt["pitch"]),
                sb1,
                dur1,
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    out: dict[str, Any] = {
        "name": name or f"{base_name} (Sw{int(round(amt * 100))})",
        "length_bars": _dec(_phrase_bars(src_payload)),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": notes,
    }
    ts = str(src_payload.get("time_sig", "") or "")
    if ts and ts != "4/4":
        out["time_sig"] = ts
    return out


def _parse_octaves_list(raw: Any) -> list[int]:
    """Parse octave offset spec (`'0'`, `'-1,0'`, `[-1, 0, 1]`) into sorted unique ints in `[-2, 2]`."""
    vals: list[int] = []
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace(" ", ",").split(",") if p.strip()]
        for p in parts:
            try:
                vals.append(max(-2, min(2, int(p))))
            except ValueError:
                continue
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            try:
                vals.append(max(-2, min(2, int(item))))
            except (TypeError, ValueError):
                continue
    elif isinstance(raw, (int, float)):
        vals.append(max(-2, min(2, int(raw))))
    uniq = sorted(set(vals))
    return uniq or [0]


def voicing_shape_phrase(
    src_payload: Mapping[str, Any],
    *,
    shape: str = "keep",
    octaves: Sequence[int] | str = (0,),
    bass_oct: int = 0,
    top_oct: int = 0,
    name: str = "",
) -> dict[str, Any]:
    """Universal voicing & octave shaper working on ANY phrase (chords or melodies, `SPEC-036`).

    Groups simultaneous note onsets (`<= 0.05` beat) into vertical sonorities sorted low->high,
    applies chord voicing redistribution (`close`, `open`, `drop2`, `drop3`, `spread`, `inv1`,
    `inv2`, `inv_dn`), then duplicates/shifts notes across `octaves` plus optional `bass_oct`
    (doubles lowest voice down) and `top_oct` (doubles highest voice up).
    """
    sh = str(shape or "keep").strip().lower()
    if sh not in VALID_VOICING_SHAPES:
        raise ValueError(f"Invalid voicing shape `{shape}`, expected one of {VALID_VOICING_SHAPES}")
    oct_list = _parse_octaves_list(octaves)
    b_oct = max(-2, min(0, int(bass_oct or 0)))
    t_oct = max(0, min(2, int(top_oct or 0)))

    src_notes = sorted(
        (dict(nt) for nt in (src_payload.get("notes") or ())),
        key=lambda n: (_note_start(n), int(n["pitch"])),
    )
    # Cluster notes with nearly identical onset times into vertical sonorities
    groups: list[list[dict[str, Any]]] = []
    for nt in src_notes:
        st = _note_start(nt)
        if groups and abs(st - _note_start(groups[-1][0])) <= 0.05:
            groups[-1].append(nt)
        else:
            groups.append([nt])

    out_notes: list[dict[str, Any]] = []
    for grp in groups:
        grp.sort(key=lambda n: int(n["pitch"]))
        pitches = [int(n["pitch"]) for n in grp]
        if len(pitches) >= 2 and sh != "keep":
            if sh == "close":
                base = pitches[0]
                pitches = [base + ((p - base) % 12) for p in pitches]
            elif sh == "open":
                if len(pitches) == 2:
                    pitches = [pitches[0], pitches[1] + 12]
                else:
                    pitches = [p + (12 if (i % 2 == 1) else 0) for i, p in enumerate(pitches)]
            elif sh == "drop2":
                idx = -2 if len(pitches) >= 3 else 0
                pitches[idx] -= 12
            elif sh == "drop3":
                idx = -3 if len(pitches) >= 4 else (-2 if len(pitches) >= 3 else 0)
                pitches[idx] -= 12
            elif sh == "spread":
                pitches = [p + (12 if (i == 1 or i >= 3) else 0) for i, p in enumerate(pitches)]
            elif sh == "inv1":
                pitches[0] += 12
            elif sh == "inv2":
                pitches[0] += 12
                if len(pitches) >= 3:
                    pitches[1] += 12
            elif sh == "inv_dn":
                pitches[-1] -= 12

        shaped_pairs = sorted(
            [(_clamp_pitch(p), nt) for p, nt in zip(pitches, grp)],
            key=lambda x: x[0],
        )
        seen_p: set[int] = set()
        for base_p, ref_nt in shaped_pairs:
            for oct_off in oct_list:
                ep = _clamp_pitch(base_p + 12 * oct_off)
                if ep in seen_p:
                    continue
                seen_p.add(ep)
                out_notes.append(
                    _make_note(
                        ep,
                        _note_start(ref_nt),
                        _note_dur(ref_nt),
                        velocity=_note_vel(ref_nt),
                        syllable=str(ref_nt.get("syllable", "")) if oct_off == 0 else "",
                        shells=ref_nt.get("shells"),
                    )
                )
        if b_oct < 0 and shaped_pairs:
            low_p, low_nt = shaped_pairs[0]
            bp = _clamp_pitch(low_p + 12 * b_oct)
            if bp not in seen_p:
                seen_p.add(bp)
                out_notes.append(
                    _make_note(
                        bp,
                        _note_start(low_nt),
                        _note_dur(low_nt),
                        velocity=_note_vel(low_nt),
                        shells=low_nt.get("shells"),
                    )
                )
        if t_oct > 0 and shaped_pairs:
            hi_p, hi_nt = shaped_pairs[-1]
            tp = _clamp_pitch(hi_p + 12 * t_oct)
            if tp not in seen_p:
                seen_p.add(tp)
                out_notes.append(
                    _make_note(
                        tp,
                        _note_start(hi_nt),
                        _note_dur(hi_nt),
                        velocity=_note_vel(hi_nt),
                        shells=hi_nt.get("shells"),
                    )
                )

    out_notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    ts = str(src_payload.get("time_sig") or "4/4")
    tags: list[str] = []
    if sh != "keep":
        tags.append(sh)
    if oct_list != [0]:
        tags.append("oct " + ",".join(f"{o:+d}" if o else "0" for o in oct_list))
    if b_oct:
        tags.append(f"B{b_oct:+d}")
    if t_oct:
        tags.append(f"T{t_oct:+d}")
    tag_s = f" ({' · '.join(tags)})" if tags else " (Voicing)"
    out: dict[str, Any] = {
        "name": name or f"{base_name}{tag_s}",
        "length_bars": _dec(_phrase_bars(src_payload)),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": out_notes,
    }
    if ts and ts != "4/4":
        out["time_sig"] = ts
    return out


def default_block_fx_module(kind: str, *, fx_id: str = "fx1") -> dict[str, Any]:
    """Return a canonical default stackable Motif Block FX module (`SPEC-036`)."""
    k = str(kind or "").strip().lower()
    if k not in VALID_BLOCK_FX_KINDS:
        raise ValueError(f"Unknown block FX kind `{kind}`, expected one of {VALID_BLOCK_FX_KINDS}")
    defaults: dict[str, dict[str, Any]] = {
        "voicing": {"shape": "open", "octaves": [0], "bass_oct": 0, "top_oct": 0},
        "arp": {"pattern": "up", "rate": 0.5, "octaves": 1, "gate": 0.85, "seed": 42},
        "rhythm": {"phrase_id": "", "mode": "chord"},
        "follow_chords": {"phrase_id": "", "mode": "root"},
        "swing": {"amount": 0.667, "grid_beats": 0.5},
        "harmonize": {"degree": 3, "include_source": True},
        "invert": {"diatonic": True},
        "retrograde": {},
        "time_scale": {"factor": 0.5},
        "repeat": {"times": 2},
        "humanize": {"timing": 0.02, "vel": 10, "seed": 42},
        "transpose": {"semitones": 0, "diatonic": 0},
    }
    return {"id": fx_id, "kind": k, "enabled": True, "params": dict(defaults[k])}


def normalize_block_fx_module(raw: Mapping[str, Any], *, fallback_id: str = "fx1") -> dict[str, Any]:
    """Validate and normalize one stackable Motif Block FX module (`SPEC-036`)."""
    k = str(raw.get("kind") or "").strip().lower()
    if k not in VALID_BLOCK_FX_KINDS:
        raise ValueError(f"Invalid block FX kind `{k}`")
    fid = str(raw.get("id") or fallback_id).strip() or fallback_id
    enabled = bool(raw.get("enabled", True))
    rp = dict(raw.get("params") or {})
    if k == "voicing":
        sh = str(rp.get("shape") or "keep").strip().lower()
        if sh not in VALID_VOICING_SHAPES:
            sh = "keep"
        params: dict[str, Any] = {
            "shape": sh,
            "octaves": _parse_octaves_list(rp.get("octaves", [0])),
            "bass_oct": max(-2, min(0, int(rp.get("bass_oct", 0) or 0))),
            "top_oct": max(0, min(2, int(rp.get("top_oct", 0) or 0))),
        }
    elif k == "arp":
        pat = str(rp.get("pattern") or "up").strip().lower()
        if pat not in VALID_ARP_PATTERNS:
            pat = "up"
        params = {
            "pattern": pat,
            "rate": max(0.0625, min(4.0, round(float(Decimal(str(rp.get("rate", 0.5)))), 4))),
            "octaves": max(1, min(3, int(rp.get("octaves", 1) or 1))),
            "gate": max(0.1, min(1.0, round(float(Decimal(str(rp.get("gate", 0.85)))), 3))),
            "seed": int(rp.get("seed", 42) or 42),
        }
    elif k == "rhythm":
        mode = str(rp.get("mode") or "chord").strip().lower()
        if mode not in VALID_RHYTHM_MODES:
            mode = "chord"
        params = {
            "phrase_id": str(rp.get("phrase_id") or "").strip(),
            "mode": mode,
        }
    elif k == "follow_chords":
        fc_mode = str(rp.get("mode") or "root").strip().lower()
        if fc_mode not in ("root", "snap_tones"):
            fc_mode = "root"
        params = {
            "phrase_id": str(rp.get("phrase_id") or "").strip(),
            "mode": fc_mode,
        }
    elif k == "swing":
        params = {
            "amount": max(0.50, min(0.75, round(float(Decimal(str(rp.get("amount", 0.667)))), 3))),
            "grid_beats": max(0.125, min(2.0, round(float(Decimal(str(rp.get("grid_beats", 0.5)))), 4))),
        }
    elif k == "harmonize":
        deg = max(-12, min(12, int(rp.get("degree", 3) or 3)))
        if abs(deg) < 2:
            deg = 3
        params = {
            "degree": deg,
            "include_source": bool(rp.get("include_source", True)),
        }
    elif k == "invert":
        params = {"diatonic": bool(rp.get("diatonic", True))}
    elif k == "retrograde":
        params = {}
    elif k == "time_scale":
        params = {"factor": max(0.25, min(4.0, round(float(Decimal(str(rp.get("factor", 0.5)))), 4)))}
    elif k == "repeat":
        params = {"times": max(2, min(8, int(rp.get("times", 2) or 2)))}
    elif k == "humanize":
        params = {
            "timing": max(0.0, min(0.2, round(float(Decimal(str(rp.get("timing", 0.02)))), 4))),
            "vel": max(0, min(40, int(rp.get("vel", 10) or 10))),
            "seed": int(rp.get("seed", 42) or 42),
        }
    else:  # transpose
        params = {
            "semitones": max(-36, min(36, int(rp.get("semitones", 0) or 0))),
            "diatonic": max(-14, min(14, int(rp.get("diatonic", 0) or 0))),
        }
    return {"id": fid, "kind": k, "enabled": enabled, "params": params}


def normalize_arrange_block(raw: Mapping[str, Any], *, fallback_id: str = "b1") -> dict[str, Any]:
    """Validate and normalize one `phrase.arrange` Motif Block spec (`SPEC-035` + `SPEC-036`)."""
    bid = str(raw.get("block_id") or fallback_id).strip() or fallback_id
    pid = str(raw.get("phrase_id") or "").strip()
    if not pid:
        raise ValueError("`arrange` block requires non-empty `phrase_id`")
    sb = max(0.0, round(float(Decimal(str(raw.get("start_beat", 0.0)))), 4))
    tr = max(-36, min(36, int(raw.get("transpose", 0) or 0)))
    dia = max(-14, min(14, int(raw.get("diatonic_shift", 0) or 0)))
    ts_b = max(0.0, round(float(Decimal(str(raw.get("trim_start_beats", 0.0)))), 4))
    te_raw = raw.get("trim_end_beats")
    te_b: float | None = None
    if te_raw is not None and str(te_raw).strip() != "":
        te_v = round(float(Decimal(str(te_raw))), 4)
        if te_v <= ts_b + 1e-4:
            raise ValueError(f"`trim_end_beats` ({te_v}) must be > `trim_start_beats` ({ts_b})")
        te_b = te_v
    t_scale = float(Decimal(str(raw.get("time_scale", 1.0))))
    if not (0.25 <= t_scale <= 4.0):
        raise ValueError(f"`time_scale` must be in [0.25, 4.0], got {t_scale}")
    arp = str(raw.get("arp_pattern") or "").strip().lower()
    if arp and arp not in VALID_ARP_PATTERNS:
        raise ValueError(f"Invalid `arp_pattern` `{arp}`")
    arp_rate = max(0.125, min(4.0, float(Decimal(str(raw.get("arp_rate", 0.5))))))
    harm = max(-12, min(12, int(raw.get("harm_degree", 0) or 0)))
    vel_sc = max(0.2, min(1.5, round(float(Decimal(str(raw.get("velocity_scale", 1.0)))), 3)))
    raw_fx = raw.get("fx") or ()
    fx_list = [
        normalize_block_fx_module(m, fallback_id=f"fx{fi + 1}")
        for fi, m in enumerate(raw_fx)
        if isinstance(m, Mapping)
    ]
    out: dict[str, Any] = {
        "block_id": bid,
        "phrase_id": pid,
        "start_beat": sb,
        "transpose": tr,
        "diatonic_shift": dia,
        "trim_start_beats": ts_b,
        "trim_end_beats": te_b,
        "invert": bool(raw.get("invert", False)),
        "invert_diatonic": bool(raw.get("invert_diatonic", True)),
        "retrograde": bool(raw.get("retrograde", False)),
        "time_scale": round(t_scale, 4),
        "arp_pattern": arp,
        "arp_rate": round(arp_rate, 4),
        "harm_degree": harm,
        "velocity_scale": vel_sc,
        "mute": bool(raw.get("mute", False)),
    }
    if fx_list:
        out["fx"] = fx_list
    return out


def _shift_by_scale_steps(pitch: int, steps: int, root_pc: int, scale: tuple[int, ...]) -> int:
    """Shift `pitch` by `steps` diatonic scale degrees (`+1` = next scale note up, `-1` = down)."""
    if steps == 0:
        return _clamp_pitch(pitch)
    scale_notes = [m for m in range(128) if ((m - root_pc) % 12) in scale]
    nearest_idx = min(range(len(scale_notes)), key=lambda i: (abs(scale_notes[i] - pitch), i))
    target_idx = max(0, min(len(scale_notes) - 1, nearest_idx + int(steps)))
    return scale_notes[target_idx]


def _shift_phrase_pitches(
    pl: dict[str, Any],
    *,
    semitones: int = 0,
    diatonic_steps: int = 0,
    key: str = "C major",
) -> dict[str, Any]:
    if semitones == 0 and diatonic_steps == 0:
        return pl
    root_pc, mode = parse_key_signature(key)
    scale = SCALE_INTERVALS.get(mode, SCALE_INTERVALS["major"])
    shifted: list[dict[str, Any]] = []
    for nt in pl.get("notes") or ():
        p = int(nt["pitch"])
        if diatonic_steps != 0:
            p = _shift_by_scale_steps(p, diatonic_steps, root_pc, scale)
        if semitones != 0:
            p = _clamp_pitch(p + semitones)
        shifted.append(
            _make_note(
                p,
                _note_start(nt),
                _note_dur(nt),
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    out = dict(pl)
    out["notes"] = shifted
    return out


def evaluate_arrange_block(
    src_payload: Mapping[str, Any],
    block: Mapping[str, Any],
    *,
    key: str = "C major",
    sources_by_id: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], float]:
    """Evaluate one Motif Block into `(board_beat_notes, block_duration_beats)` (`SPEC-035` + `SPEC-036`)."""
    blk = normalize_arrange_block(block)
    src_ts = str(src_payload.get("time_sig") or "4/4")
    src_bpb = _beats_per_bar_local(src_ts)
    src_total_beats = _phrase_bars(src_payload) * src_bpb

    ts_b = min(blk["trim_start_beats"], max(0.0, src_total_beats - 0.125))
    te_b = src_total_beats if blk["trim_end_beats"] is None else min(src_total_beats, blk["trim_end_beats"])
    if te_b <= ts_b + 1e-4:
        te_b = min(src_total_beats, ts_b + 0.5)
    span_beats = max(0.25, te_b - ts_b)

    # 1. Trim / slice source notes to `[ts_b, te_b)` shifted to 0
    trimmed_notes: list[dict[str, Any]] = []
    for nt in src_payload.get("notes") or ():
        ns = _note_start(nt)
        nd = _note_dur(nt)
        ne = ns + nd
        if ne <= ts_b + 1e-6 or ns >= te_b - 1e-6:
            continue
        cs = max(ns, ts_b) - ts_b
        ce = min(ne, te_b) - ts_b
        cd = max(0.03125, min(span_beats - cs, ce - cs))
        trimmed_notes.append(
            _make_note(
                int(nt["pitch"]),
                cs,
                cd,
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    cur_pl: dict[str, Any] = {
        "name": str(src_payload.get("name") or "Motif"),
        "length_bars": _dec(span_beats / max(0.25, src_bpb)),
        "time_sig": src_ts,
        "notes": trimmed_notes,
        "lyrics_text": "",
        "language": str(src_payload.get("language", "")),
    }

    # 2. Legacy flat block flags (backward compatibility with `SPEC-035`)
    if blk["arp_pattern"]:
        cur_pl = arpeggiate_phrase(cur_pl, pattern=blk["arp_pattern"], rate_beats=blk["arp_rate"], octaves=1)
    if blk["invert"]:
        cur_pl = invert_phrase(cur_pl, key=key, diatonic=blk["invert_diatonic"])
    if blk["retrograde"]:
        cur_pl = retrograde_phrase(cur_pl)
    dur_beats = span_beats
    if abs(blk["time_scale"] - 1.0) > 1e-4:
        cur_pl = scale_time_phrase(cur_pl, factor=blk["time_scale"])
        dur_beats = max(0.25, span_beats * blk["time_scale"])

    # 3. Ordered stackable Block FX Rack (`SPEC-036`) — runs in exact user stack order!
    for mod in blk.get("fx") or ():
        if not mod.get("enabled", True):
            continue
        mk = str(mod.get("kind") or "")
        mp = mod.get("params") or {}
        if mk == "voicing":
            cur_pl = voicing_shape_phrase(
                cur_pl,
                shape=str(mp.get("shape") or "keep"),
                octaves=mp.get("octaves", [0]),
                bass_oct=int(mp.get("bass_oct", 0) or 0),
                top_oct=int(mp.get("top_oct", 0) or 0),
            )
        elif mk == "arp":
            cur_pl = arpeggiate_phrase(
                cur_pl,
                pattern=str(mp.get("pattern") or "up"),
                rate_beats=float(mp.get("rate", 0.5) or 0.5),
                octaves=int(mp.get("octaves", 1) or 1),
                gate=float(mp.get("gate", 0.85) or 0.85),
                seed=int(mp.get("seed", 42) or 42),
            )
        elif mk == "rhythm":
            rpid = str(mp.get("phrase_id") or "").strip()
            r_src = (sources_by_id or {}).get(rpid)
            if r_src is not None:
                cur_pl = apply_rhythm_to_phrase(
                    cur_pl,
                    r_src,
                    mode=str(mp.get("mode") or "chord"),
                )
        elif mk == "follow_chords":
            cpid = str(mp.get("phrase_id") or "").strip()
            c_src = (sources_by_id or {}).get(cpid)
            if c_src is not None:
                cur_pl = follow_chords_phrase(
                    cur_pl,
                    c_src,
                    mode=str(mp.get("mode") or "root"),
                )
        elif mk == "swing":
            cur_pl = swing_phrase(
                cur_pl,
                amount=float(mp.get("amount", 0.667) or 0.667),
                grid_beats=float(mp.get("grid_beats", 0.5) or 0.5),
            )
        elif mk == "harmonize":
            deg = int(mp.get("degree", 3) or 3)
            if abs(deg) >= 2:
                cur_pl = harmonize_phrase(
                    cur_pl,
                    degree=deg,
                    key=key,
                    include_source=bool(mp.get("include_source", True)),
                )
        elif mk == "invert":
            cur_pl = invert_phrase(cur_pl, key=key, diatonic=bool(mp.get("diatonic", True)))
        elif mk == "retrograde":
            cur_pl = retrograde_phrase(cur_pl)
        elif mk == "time_scale":
            fac = float(mp.get("factor", 1.0) or 1.0)
            if abs(fac - 1.0) > 1e-4:
                cur_pl = scale_time_phrase(cur_pl, factor=fac)
                dur_beats = max(0.25, dur_beats * fac)
        elif mk == "repeat":
            times = max(2, min(8, int(mp.get("times", 2) or 2)))
            cur_pl = repeat_phrase(cur_pl, times=times)
            dur_beats = max(0.25, dur_beats * times)
        elif mk == "humanize":
            cur_pl = humanize_phrase(
                cur_pl,
                timing_beats=float(mp.get("timing", 0.02) or 0.02),
                vel_jitter=int(mp.get("vel", 10) or 10),
                seed=int(mp.get("seed", 42) or 42),
            )
        elif mk == "transpose":
            cur_pl = _shift_phrase_pitches(
                cur_pl,
                semitones=int(mp.get("semitones", 0) or 0),
                diatonic_steps=int(mp.get("diatonic", 0) or 0),
                key=key,
            )

    # 4. Block-level pitch drag (`diatonic_shift` + `transpose`) & legacy `harm_degree`
    cur_pl = _shift_phrase_pitches(
        cur_pl,
        semitones=int(blk["transpose"]),
        diatonic_steps=int(blk["diatonic_shift"]),
        key=key,
    )
    if blk["harm_degree"] != 0 and abs(blk["harm_degree"]) >= 2:
        cur_pl = harmonize_phrase(cur_pl, degree=blk["harm_degree"], key=key, include_source=True)

    # 5. Place at `start_beat` & apply `velocity_scale`
    sb = float(blk["start_beat"])
    vsc = float(blk["velocity_scale"])
    placed: list[dict[str, Any]] = []
    for nt in cur_pl.get("notes") or ():
        placed.append(
            _make_note(
                int(nt["pitch"]),
                sb + _note_start(nt),
                _note_dur(nt),
                velocity=int(round(_note_vel(nt) * vsc)),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    placed.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    return placed, dur_beats


def arrange_phrases(
    sources_by_id: Mapping[str, Mapping[str, Any]],
    blocks: Sequence[Mapping[str, Any]],
    *,
    key: str = "C major",
    length_bars: float | None = None,
    time_sig: str = "4/4",
    name: str = "",
) -> dict[str, Any]:
    """Evaluate a focused Piano-Roll Motif Board (`phrase.arrange`) into one canonical `phrase` (`SPEC-035` + `SPEC-036`)."""
    bpb = _beats_per_bar_local(time_sig)
    all_notes: list[dict[str, Any]] = []
    max_end_beat = float(length_bars) * bpb if length_bars is not None else 4.0 * bpb
    lyric_chunks: list[tuple[float, int, str]] = []
    lang = "fi"

    for idx, raw_blk in enumerate(blocks):
        blk = normalize_arrange_block(raw_blk, fallback_id=f"b{idx + 1}")
        src = sources_by_id.get(blk["phrase_id"])
        if src is None:
            continue
        placed, dur_b = evaluate_arrange_block(src, blk, key=key, sources_by_id=sources_by_id)
        max_end_beat = max(max_end_beat, float(blk["start_beat"]) + dur_b)
        if not blk["mute"]:
            all_notes.extend(placed)
            src_lyr = str(src.get("lyrics_text", "") or "").strip()
            if src_lyr and _has_non_tag_lyrics(src_lyr):
                lyric_chunks.append((float(blk["start_beat"]), idx, src_lyr))
            src_lang = str(src.get("language", "") or "").strip()
            if src_lang:
                lang = src_lang

    all_notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    lyric_chunks.sort(key=lambda item: (item[0], item[1]))
    # Join unmuted block lyrics chronologically, deduplicating consecutive identical [Tag] headers (`SPEC-039`)
    merged_lines: list[str] = []
    last_tag = ""
    for _sb, _idx, chunk in lyric_chunks:
        for ln in chunk.splitlines():
            s = ln.strip()
            if not s:
                continue
            if s.startswith("[") and s.endswith("]"):
                if s == last_tag:
                    continue
                last_tag = s
            merged_lines.append(s)
    auto_lyrics = "\n".join(merged_lines)

    bars_raw = max(1.0, max_end_beat / max(0.25, bpb))
    total_bars = float(int(bars_raw)) if abs(bars_raw - round(bars_raw)) < 1e-4 else round(bars_raw, 4)
    out: dict[str, Any] = {
        "name": name or "Motif Board",
        "length_bars": _dec(total_bars),
        "language": lang,
        "lyrics_text": auto_lyrics,
        "notes": all_notes,
    }
    if time_sig and time_sig != "4/4":
        out["time_sig"] = time_sig
    return out


def compute_phrase_mask_spans(
    mask_payload: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], float]:
    """Compute contiguous `(start_beat, end_beat, pcs, pitches)` spans for a Phrase Mask (`SPEC-037`).

    Bridges small trailing legato gate breaths (`<= 0.30` beat) on sustained notes (`dur >= 1.0` beat)
    so chord phrases generated with `gate=0.95` cover their full bar cleanly, while genuine rests
    remain strictly empty (`pcs = frozenset()`).
    """
    ts = str(mask_payload.get("time_sig") or "4/4")
    bpb = _beats_per_bar_local(ts)
    total_beats = max(0.25, _phrase_bars(mask_payload) * bpb)
    raw_notes = list(mask_payload.get("notes") or ())
    if not raw_notes:
        return [], total_beats

    # Collect onset & barline boundaries for smart legato gate-breath bridging
    bounds: set[float] = {total_beats}
    bar_t = bpb
    while bar_t < total_beats + 1e-4:
        bounds.add(round(min(total_beats, bar_t), 5))
        bar_t += bpb
    parsed: list[tuple[float, float, float, int]] = []
    for nt in raw_notes:
        ns = max(0.0, _note_start(nt))
        if ns >= total_beats - 1e-5:
            continue
        nd = max(0.03125, _note_dur(nt))
        ne = min(total_beats, ns + nd)
        parsed.append((ns, ne, nd, int(nt["pitch"])))
        bounds.add(round(ns, 5))
    sorted_bounds = sorted(bounds)

    intervals: list[tuple[float, float, int]] = []
    event_pts: set[float] = {0.0, round(total_beats, 5)}
    for ns, ne, nd, pitch in parsed:
        eff_end = ne
        if nd >= 1.0:
            for b_cand in sorted_bounds:
                if b_cand > ns + 1e-4 and b_cand >= ne - 1e-4:
                    if 0.0 < (b_cand - ne) <= 0.30 + 1e-5:
                        eff_end = b_cand
                    break
        intervals.append((ns, eff_end, pitch))
        event_pts.add(round(ns, 5))
        event_pts.add(round(eff_end, 5))

    pts = sorted(event_pts)
    spans: list[dict[str, Any]] = []
    for a, b in zip(pts, pts[1:]):
        if b - a <= 1e-5:
            continue
        mid = (a + b) * 0.5
        active_pitches = frozenset(p for ns, ne, p in intervals if ns <= mid < ne)
        if not active_pitches:
            continue
        active_pcs = frozenset(p % 12 for p in active_pitches)
        if (
            spans
            and abs(spans[-1]["end_beat"] - a) <= 1e-4
            and spans[-1]["pcs"] == active_pcs
            and spans[-1]["pitches"] == active_pitches
        ):
            spans[-1]["end_beat"] = b
        else:
            spans.append({
                "start_beat": a,
                "end_beat": b,
                "pcs": active_pcs,
                "pitches": active_pitches,
            })
    return spans, total_beats


def phrase_mask_allowed_pcs(mask_payload: Mapping[str, Any], beat: float) -> frozenset[int]:
    """Return the set of allowed pitch classes (`0..11`) at `beat` under `mask_payload` (`SPEC-037`)."""
    spans, total_b = compute_phrase_mask_spans(mask_payload)
    if not spans or total_b <= 0.0:
        return frozenset()
    b_mod = float(beat) % total_b
    if abs(b_mod - total_b) <= 1e-6:
        b_mod = 0.0
    for sp in spans:
        if sp["start_beat"] - 1e-5 <= b_mod < sp["end_beat"] - 1e-5:
            return sp["pcs"]
    return frozenset()


def phrase_mask_is_allowed(mask_payload: Mapping[str, Any], beat: float, pitch: int) -> bool:
    """Return True iff `pitch` (in any octave) is permitted at `beat` by `mask_payload` (`SPEC-037`)."""
    return (int(pitch) % 12) in phrase_mask_allowed_pcs(mask_payload, beat)


def phrase_mask_nearest_pitch(
    mask_payload: Mapping[str, Any],
    beat: float,
    target_pitch: int,
) -> int | None:
    """Return the nearest MIDI pitch in `0..127` whose pitch class is allowed at `beat`, or None in a rest."""
    pcs = phrase_mask_allowed_pcs(mask_payload, beat)
    if not pcs:
        return None
    tp = max(0, min(127, int(target_pitch)))
    return min((m for m in range(128) if (m % 12) in pcs), key=lambda m: (abs(m - tp), m))


def phrase_mask_max_dur(
    mask_payload: Mapping[str, Any],
    beat: float,
    pitch: int,
    requested_dur: float,
) -> float:
    """Clamp `requested_dur` to the contiguous span from `beat` where `pitch % 12` stays allowed (`SPEC-037`)."""
    req = max(0.0, float(requested_dur))
    spans, total_b = compute_phrase_mask_spans(mask_payload)
    if not spans or total_b <= 0.0 or req <= 1e-6:
        return 0.0
    pc = int(pitch) % 12
    cur = float(beat)
    acc = 0.0
    for _ in range(128):
        if acc >= req - 1e-5:
            return round(req, 4)
        b_mod = cur % total_b
        if abs(b_mod - total_b) <= 1e-6:
            b_mod = 0.0
        matched = next((sp for sp in spans if sp["start_beat"] - 1e-5 <= b_mod < sp["end_beat"] - 1e-5), None)
        if matched is None or pc not in matched["pcs"]:
            break
        step_avail = max(0.0, matched["end_beat"] - b_mod)
        if step_avail <= 1e-5:
            break
        take = min(req - acc, step_avail)
        acc += take
        cur += take
    return round(acc, 4)
