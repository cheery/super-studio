"""Pure-Python Composable Procedural Phrase Algebra (`core/procedural.py`).

Zero third-party, UI, engine, or GPU/ML imports (`G06-core-boundary` clean).
Every generator and combinator produces a canonical `phrase` payload dict so
procedural and handmade phrases compose seamlessly in `ProvenanceGraph` and
can be merged into a single polyphonic `phrase` or 1-click `Thaw`ed for editing.
"""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
import math
import random
import re
from typing import Any, Mapping, Sequence


def _with_time_sig(out: dict[str, Any], ts: str | None) -> dict[str, Any]:
    s = str(ts or "").strip()
    if s and s != "4/4":
        out["time_sig"] = s
    return out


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
    "11": (0, 4, 7, 10, 14, 17),
    "m11": (0, 3, 7, 10, 14, 17),
    "13": (0, 4, 7, 10, 14, 21), "m13": (0, 3, 7, 10, 14, 21), "maj13": (0, 4, 7, 11, 14, 21),
    "maj7#11": (0, 4, 7, 11, 18), "maj9#11": (0, 4, 7, 11, 14, 18),
    "7#11": (0, 4, 7, 10, 18), "9#11": (0, 4, 7, 10, 14, 18), "13#11": (0, 4, 7, 10, 14, 18, 21),
    "7b9": (0, 4, 7, 10, 13), "7#9": (0, 4, 7, 10, 15), "7b5": (0, 4, 6, 10), "7#5": (0, 4, 8, 10),
    "7b13": (0, 4, 7, 10, 20), "7alt": (0, 4, 8, 10, 13, 15), "9b5": (0, 4, 6, 10, 14), "9#5": (0, 4, 8, 10, 14), "13b9": (0, 4, 7, 10, 13, 21),
    "6/9": (0, 4, 7, 9, 14), "m6/9": (0, 3, 7, 9, 14), "69": (0, 4, 7, 9, 14), "m69": (0, 3, 7, 9, 14),
    "m(maj7)": (0, 3, 7, 11), "mMaj7": (0, 3, 7, 11), "minmaj7": (0, 3, 7, 11), "m(maj9)": (0, 3, 7, 11, 14), "mMaj9": (0, 3, 7, 11, 14),
    "7sus2": (0, 2, 7, 10),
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

VALID_VOICINGS = ("close", "open", "drop2", "shell", "power", "spread", "smooth")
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


@lru_cache(maxsize=64)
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
    if v in ("close", "smooth"):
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


def split_chord_duration(token: str) -> tuple[str, float | None]:
    """Split an optional `:beats` suffix from a chord token (e.g. `'IV:2'` -> `('IV', 2.0)`).

    Accepts integer or decimal beat lengths (`IV:1`, `IV:2`, `IV:3`, `IV:1.5`, `IV:2b`).
    Returns `(symbol, None)` when no explicit duration is attached.
    """
    raw = (token or "").strip()
    if ":" not in raw:
        return raw, None
    sym, dur_s = raw.rsplit(":", 1)
    sym = sym.strip()
    dur_clean = dur_s.strip().lower()
    if dur_clean.endswith("b"):
        dur_clean = dur_clean[:-1].strip()
    if not dur_clean:
        raise ValueError(f"Empty beat duration after `:` in chord token `{token}`")
    try:
        val = float(dur_clean)
    except ValueError as exc:
        raise ValueError(f"Invalid beat duration `{dur_s}` in chord token `{token}`") from exc
    if not math.isfinite(val) or val <= 0.0 or val > 32.0:
        raise ValueError(f"Chord beat duration must be in (0, 32], got {val} in `{token}`")
    return sym, val


def format_chord_duration(
    symbol: str,
    dur_beats: float | None,
    *,
    default_beats: float | None = None,
) -> str:
    """Attach a concise `:beats` suffix unless `dur_beats` is unset or matches `default_beats`."""
    sym = (symbol or "").strip()
    if dur_beats is None:
        return sym
    val = float(dur_beats)
    if not math.isfinite(val) or val <= 0.0 or val > 32.0:
        raise ValueError(f"Chord beat duration must be in (0, 32], got {dur_beats}")
    if default_beats is not None and abs(val - float(default_beats)) < 1e-6:
        return sym
    if abs(val - round(val)) < 1e-6:
        ds = str(int(round(val)))
    else:
        ds = f"{val:.3f}".rstrip("0").rstrip(".")
    return f"{sym}:{ds}"


def parse_chord_symbol(
    token: str,
    *,
    key: str = "C major",
    octave: int = 3,
    voicing: str = "close",
) -> list[int]:
    """Parse a letter chord (`Am7`, `F#m`, `C/E`) or Roman numeral (`i`, `VI`, `V7`), with optional `:beats`."""
    raw, _dur = split_chord_duration(token)
    if not raw or raw.lower() in ("_", ".", "-", "nc", "n.c.", "rest"):
        return []
    if not (0 <= int(octave) <= 8):
        raise ValueError(f"Chord octave must be in [0, 8], got {octave}")

    # Optional slash bass (`C/E`, `Am7/G`, `Cm6/9/G`), preserving numeric chord fractions like `6/9` (`BUG-098`)
    bass_pc: int | None = None
    chord_part = raw
    if "/" in raw:
        head_p, tail_p = raw.rsplit("/", 1)
        if tail_p.strip() and not tail_p.strip()[0].isdigit():
            chord_part, bass_part = head_p.strip(), tail_p.strip()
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
            q_flat = qual.replace("(", "").replace(")", "")
            qual = q_flat if q_flat in CHORD_QUALITIES else qual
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


def _smooth_voice_next(
    prev_pitches: Sequence[int],
    raw_pitches: Sequence[int],
    *,
    center_midi: int,
    has_slash_bass: bool = False,
) -> list[int]:
    """Voice `raw_pitches` with minimal L1 semitone movement from `prev_pitches` (`SPEC-081`).

    Preserves all pitch classes while keeping common tones stationary and avoiding
    awkward parallel octave jumps across consecutive chords.
    """
    pts = sorted(int(p) for p in raw_pitches)
    if not pts:
        return []
    slash_bass: int | None = None
    upper = list(pts)
    if has_slash_bass and len(upper) >= 2:
        slash_bass = upper.pop(0)

    pcs = list(dict.fromkeys(p % 12 for p in upper))
    if not prev_pitches:
        # Anchor first chord cleanly around `center_midi`
        placed: list[int] = []
        base = center_midi - (center_midi % 12) + pcs[0]
        if base > center_midi + 5:
            base -= 12
        elif base < center_midi - 6:
            base += 12
        placed.append(_clamp_pitch(base))
        for pc in pcs[1:]:
            p = placed[-1] + ((pc - placed[-1]) % 12 or 12)
            placed.append(_clamp_pitch(p))
        if slash_bass is not None:
            bpc = slash_bass % 12
            bm = placed[0] - ((placed[0] - bpc) % 12 or 12)
            return sorted({_clamp_pitch(bm), *placed})
        return sorted(set(placed))

    prev_ref = sorted(int(p) for p in prev_pitches)
    if has_slash_bass and len(prev_ref) >= 3:
        prev_upper = prev_ref[1:]
    else:
        prev_upper = prev_ref
    prev_mean = sum(prev_upper) / max(1, len(prev_upper))
    low_bound = max(36, center_midi - 7)
    high_bound = min(84, center_midi + 17)

    # Generate compact close-position inversions across neighboring octaves
    best_voicing: list[int] | None = None
    best_cost = float("inf")
    n_pcs = len(pcs)
    for rot in range(n_pcs):
        ordered = pcs[rot:] + pcs[:rot]
        for oct_start in range(max(1, (low_bound // 12) - 1), min(7, (high_bound // 12) + 1)):
            cand: list[int] = []
            cur = oct_start * 12 + ordered[0]
            cand.append(cur)
            for pc in ordered[1:]:
                cur = cur + ((pc - cur) % 12 or 12)
                cand.append(cur)
            if cand[0] < low_bound - 4 or cand[-1] > high_bound + 4:
                continue
            # Voice-leading cost: minimal distance to previous chord + slight gravity to center
            # Match each tone in `cand` to nearest tone in `prev_upper` and vice versa (symmetric)
            d_fwd = sum(min(abs(c - p) for p in prev_upper) for c in cand)
            d_bwd = sum(min(abs(p - c) for c in cand) for p in prev_upper)
            cand_mean = sum(cand) / max(1, len(cand))
            center_drift = abs(cand_mean - (center_midi + 4.0)) * 0.35
            mean_jump = abs(cand_mean - prev_mean) * 0.25
            common_bonus = -0.6 * sum(1 for c in cand if c in prev_upper)
            cost = d_fwd + d_bwd + center_drift + mean_jump + common_bonus
            if cost < best_cost:
                best_cost = cost
                best_voicing = cand

    chosen = [_clamp_pitch(p) for p in (best_voicing or pts)]
    if slash_bass is not None and chosen:
        bpc = slash_bass % 12
        bm = chosen[0] - ((chosen[0] - bpc) % 12 or 12)
        chosen = sorted({_clamp_pitch(bm), *chosen})
    return sorted(set(chosen))


def parse_modulation_directive(token: str) -> str | None:
    """Parse an inline `@Root_mode` modulation token (e.g. `'@Eb_lydian'` -> `'Eb lydian'`), or `None`."""
    raw = (token or "").strip()
    if not raw.startswith("@"):
        return None
    body = raw[1:].replace("_", " ").strip()
    if not body:
        raise ValueError(f"Empty modulation key in directive `{token}`")
    parts = body.split()
    root_s, mode_s = parts[0], (parts[1].lower() if len(parts) >= 2 else "major")
    _rpc, canon_mode = parse_key_signature(f"{root_s} {mode_s}")
    return f"{root_s[0].upper() + root_s[1:]} {canon_mode}"


def format_modulation_directive(key: str) -> str:
    """Format a key string like `'Eb lydian'` as inline directive `'@Eb_lydian'`."""
    parts = (key or "C major").strip().split()
    root_s, mode_s = (parts[0] if parts else "C"), (parts[1].lower() if len(parts) >= 2 else "major")
    _rpc, canon_mode = parse_key_signature(f"{root_s} {mode_s}")
    return f"@{root_s[0].upper() + root_s[1:]}_{canon_mode}"


def resolve_progression_slot_timings_with_keys(
    progression: str,
    *,
    key: str = "C major",
    time_sig: str = "4/4",
) -> list[tuple[float, float, str, int, str, bool]]:
    """Resolve one cycle of `progression` into `(start_beat, dur_beats, symbol, bar_index, slot_key, is_mod)` slots.

    Supports classic equal-split bars (`'Am | F | C | G'`), explicit `:beats` durations
    (`'i:3 | IV:1 | VII:2 | V7:2'`), and inline `@Root_mode` modulation directives
    (`'i | IV | VII | v | @Eb_major I | IV | V7 | I'`, `WRK-089`).
    """
    raw = (progression or "").strip()
    if not raw:
        raise ValueError("Chord progression string must not be empty")

    raw_bars = [seg.strip() for seg in raw.split("|") if seg.strip()] if "|" in raw else [raw]
    if not raw_bars:
        raise ValueError("Chord progression contains no bars")
    if "|" not in raw:
        # Group `@Key` directives with their following chord token when no `|` separator is used
        toks = raw.split()
        grouped: list[str] = []
        pending_dir: str | None = None
        for tk in toks:
            if tk.startswith("@"):
                pending_dir = tk
            elif pending_dir is not None:
                grouped.append(f"{pending_dir} {tk}")
                pending_dir = None
            else:
                grouped.append(tk)
        if len(grouped) > 1:
            raw_bars = grouped

    bpb = _beats_per_bar_local(time_sig)
    has_explicit = any(":" in seg for seg in raw_bars)
    out: list[tuple[float, float, str, int, str, bool]] = []
    cur_key = (key or "C major").strip() or "C major"
    pending_key: str | None = None

    # Parse each segment into `[(mod_key_or_None, chord_token), ...]`
    bar_entries: list[list[tuple[str | None, str]]] = []
    for seg in raw_bars:
        entries: list[tuple[str | None, str]] = []
        for tk in seg.split():
            mk = parse_modulation_directive(tk)
            if mk is not None:
                pending_key = mk
            else:
                entries.append((pending_key, tk))
                pending_key = None
        if entries:
            bar_entries.append(entries)
    if not bar_entries:
        raise ValueError("Chord progression contains no chord symbols")

    if not has_explicit:
        cur_beat = 0.0
        for bar_idx, entries in enumerate(bar_entries):
            slot_dur = bpb / max(1, len(entries))
            for i, (mk, tok) in enumerate(entries):
                is_mod = False
                if mk is not None:
                    is_mod = (mk.lower() != cur_key.lower())
                    cur_key = mk
                out.append((cur_beat + i * slot_dur, slot_dur, tok, bar_idx, cur_key, is_mod))
            cur_beat += bpb
        return out

    cur_beat = 0.0
    for entries in bar_entries:
        parsed = [(mk, *split_chord_duration(t)) for mk, t in entries]
        explicit_sum = sum(d for _mk, _s, d in parsed if d is not None)
        n_auto = sum(1 for _mk, _s, d in parsed if d is None)
        if n_auto == len(parsed):
            auto_dur = bpb / max(1, len(parsed))
        elif n_auto > 0:
            rem = bpb - explicit_sum
            auto_dur = (rem / n_auto) if rem > 1e-6 else (bpb / max(1, len(parsed)))
        else:
            auto_dur = bpb
        for mk, sym, d in parsed:
            is_mod = False
            if mk is not None:
                is_mod = (mk.lower() != cur_key.lower())
                cur_key = mk
            dur = float(d) if d is not None else float(auto_dur)
            b_idx = int(math.floor((cur_beat + 1e-6) / max(1e-6, bpb)))
            out.append((cur_beat, dur, sym, b_idx, cur_key, is_mod))
            cur_beat += dur
    return out


def resolve_progression_slot_timings(progression: str, *, time_sig: str = "4/4") -> list[tuple[float, float, str, int]]:
    """Resolve one cycle of `progression` into `(start_beat, dur_beats, symbol, bar_index)` slots."""
    return [(st, dur, sym, bi) for st, dur, sym, bi, _sk, _im in resolve_progression_slot_timings_with_keys(progression, key="C major", time_sig=time_sig)]


def count_progression_beats(progression: str, *, time_sig: str = "4/4") -> float:
    """Return the exact total duration in beats of one cycle of `progression`."""
    raw = (progression or "").strip()
    if not raw:
        return _beats_per_bar_local(time_sig)
    cycle = resolve_progression_slot_timings(raw, time_sig=time_sig)
    return sum(d for _, d, _, _ in cycle)


def parse_progression(
    progression: str,
    total_bars: float,
    *,
    time_sig: str = "4/4",
) -> list[tuple[float, float, str]]:
    """Parse pipe-separated bar chords (including `:beats` durations) tiled across `total_bars`."""
    bars = float(total_bars)
    if bars <= 0:
        raise ValueError(f"total_bars must be > 0, got {total_bars}")
    bpb = _beats_per_bar_local(time_sig)
    total_beats = bars * bpb
    cycle = resolve_progression_slot_timings(progression, time_sig=time_sig)
    cycle_beats = sum(d for _, d, _, _ in cycle)
    if cycle_beats <= 1e-6:
        raise ValueError("Chord progression has zero total duration")

    events: list[tuple[float, float, str]] = []
    offset = 0.0
    while offset < total_beats - 1e-6:
        for st_rel, dur, sym, _b_idx in cycle:
            st = offset + st_rel
            if st >= total_beats - 1e-6:
                break
            events.append((st, min(dur, total_beats - st), sym))
        offset += cycle_beats
    return events


# ---------------------------------------------------------------------------
# Generators (Sources -> canonical `phrase` payload)
# ---------------------------------------------------------------------------


def count_progression_bars(progression: str, *, time_sig: str = "4/4") -> int | float:
    """Count the natural bar length of a chord progression string (e.g. `'Am | F | G'` -> 3).

    When explicit `:beats` durations or `@Key` directives are used, returns exact
    `total_beats / beats_per_bar`.
    """
    raw = (progression or "").strip()
    if not raw:
        return 1
    if ":" in raw or "@" in raw:
        try:
            bpb = _beats_per_bar_local(time_sig)
            bars_f = count_progression_beats(raw, time_sig=time_sig) / max(1e-6, bpb)
            if abs(bars_f - round(bars_f)) < 1e-6:
                return max(1, int(round(bars_f)))
            return round(bars_f, 4)
        except ValueError:
            pass
    if "|" in raw:
        raw_bars = [seg.strip() for seg in raw.split("|") if seg.strip()]
        return max(1, len(raw_bars))
    toks = raw.split()
    return max(1, len(toks))


_SHARP_PC_NAMES: tuple[str, ...] = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_FLAT_PC_NAMES: tuple[str, ...] = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
_FLAT_MAJOR_PCS: frozenset[int] = frozenset({5, 10, 3, 8, 1})  # F, Bb, Eb, Ab, Db
_FLAT_MINOR_PCS: frozenset[int] = frozenset({2, 7, 0, 5, 10, 3})  # Dm, Gm, Cm, Fm, Bbm, Ebm
_MINOR_FAMILY_MODES: frozenset[str] = frozenset({"minor", "dorian", "phrygian", "locrian"})


def _prefer_flats_for_key(key: str) -> bool:
    raw = (key or "C major").strip()
    if raw and "b" in raw.split()[0]:
        return True
    if raw and "#" in raw.split()[0]:
        return False
    key_pc, mode = parse_key_signature(raw)
    if mode in _MINOR_FAMILY_MODES:
        return key_pc in _FLAT_MINOR_PCS
    return key_pc in _FLAT_MAJOR_PCS


def chord_presets_for_key(key: str = "C major") -> list[tuple[str, str]]:
    """Return 3 mode-aware `(button_label, roman_progression)` presets that track `#project.key`.

    Using Roman numerals keeps generated `phrase.chords` nodes dynamically linked to `#project.key`
    so changing the song's key automatically transposes the progression without rewriting chords.
    """
    _, mode = parse_key_signature(key or "C major")
    if mode in _MINOR_FAMILY_MODES:
        return [
            ("i-VI-III", "i | VI | III | VII"),
            ("i-iv-v-i", "i | iv | v | i"),
            ("i-VII-V7", "i | VII | VI | V7"),
        ]
    return [
        ("I-V-vi-IV", "I | V | vi | IV"),
        ("vi-IV-I-V", "vi | IV | I | V"),
        ("ii-V-I", "ii7 | V7 | Imaj7 | Imaj7"),
    ]


def resolve_chord_symbol_name(token: str, *, key: str = "C major") -> str:
    """Resolve a Roman numeral chord token (e.g. `vi` in `F major` -> `'Dm'`) for live UI preview.

    Literal letter chords (`Am7`, `G`, `C/E`), optional `:beats` suffixes (`IV:2`), rests (`_`, `NC`),
    or incomplete mid-edit tokens are handled gracefully so live previews never error while typing.
    """
    raw = (token or "").strip()
    if ":" in raw:
        try:
            raw, _dur = split_chord_duration(raw)
        except ValueError:
            return raw
    if not raw or raw.lower() in ("_", ".", "-", "nc", "n.c.", "rest"):
        return raw

    chord_part = raw
    slash_part = ""
    if "/" in raw:
        chord_part, bass_part = raw.split("/", 1)
        chord_part = chord_part.strip()
        slash_part = "/" + bass_part.strip() if bass_part.strip() else ""

    rm = _ROMAN_RE.match(chord_part)
    if not rm:
        return raw

    acc, numeral, suffix = rm.group(1), rm.group(2), rm.group(3).strip()
    if suffix and suffix not in CHORD_QUALITIES:
        return raw

    key_pc, mode = parse_key_signature(key or "C major")
    scale = SCALE_INTERVALS[mode]
    deg = ROMAN_DEGREE[numeral.upper()]
    acc_semi = 1 if acc == "#" else (-1 if acc == "b" else 0)
    root_pc = (key_pc + scale[deg] + acc_semi) % 12
    is_lower = numeral.islower()

    if acc == "b":
        root_name = _FLAT_PC_NAMES[root_pc]
    elif acc == "#":
        root_name = _SHARP_PC_NAMES[root_pc]
    else:
        root_name = (_FLAT_PC_NAMES if _prefer_flats_for_key(key) else _SHARP_PC_NAMES)[root_pc]

    if suffix:
        if is_lower and suffix in ("7", "9", "6"):
            qual_str = f"m{suffix}"
        else:
            qual_str = suffix
    else:
        third_iv = (scale[(deg + 2) % 7] - scale[deg]) % 12
        fifth_iv = (scale[(deg + 4) % 7] - scale[deg]) % 12
        if is_lower and third_iv == 4:
            third_iv = 3
        elif (not is_lower) and third_iv == 3:
            third_iv = 4
        if (third_iv, fifth_iv) == (3, 6):
            qual_str = "dim"
        elif (third_iv, fifth_iv) == (4, 8):
            qual_str = "aug"
        elif third_iv == 3:
            qual_str = "m"
        else:
            qual_str = ""

    return f"{root_name}{qual_str}{slash_part}"


def format_progression_preview(progression: str, *, key: str = "C major") -> str:
    """Resolve Roman numerals in a chord progression string (including `@Key` modulations) into sounding names."""
    raw = (progression or "").strip()
    if not raw:
        return ""
    cur_key = key

    def _fmt_tok(tok: str) -> str:
        nonlocal cur_key
        if tok.startswith("@"):
            try:
                mk = parse_modulation_directive(tok)
                if mk:
                    cur_key = mk
                    return f"→ {mk}"
            except ValueError:
                return tok
        if ":" in tok:
            try:
                sym, dur = split_chord_duration(tok)
                return format_chord_duration(resolve_chord_symbol_name(sym, key=cur_key), dur)
            except ValueError:
                return tok
        return resolve_chord_symbol_name(tok, key=cur_key)

    if "|" in raw:
        bars = []
        for seg in raw.split("|"):
            s = seg.strip()
            if not s:
                continue
            bars.append(" ".join(_fmt_tok(tok) for tok in s.split()))
        return " | ".join(bars)
    return " ".join(_fmt_tok(tok) for tok in raw.split())


def generate_chord_phrase(
    progression: str,
    *,
    key: str = "C major",
    bars: float | str | None = None,
    octave: int = 3,
    voicing: str = "close",
    velocity: int = 84,
    gate: float = 0.95,
    time_sig: str = "4/4",
    name: str = "",
    include_initial_key_change: bool = False,
) -> dict[str, Any]:
    """Generate a canonical block-chord `phrase` payload from a chord progression.

    Supports `voicing="smooth"` minimal-motion voice leading (`SPEC-081`), per-chord `:beats`
    durations (`WRK-087`), and inline `@Root_mode` modulations (`WRK-089`) which automatically
    populate `key_changes` for Piano Roll & Sheet notation when modulations occur.
    """
    ts_clean = str(time_sig or "4/4").strip() or "4/4"
    if bars is None or (isinstance(bars, str) and bars.strip().lower() in ("", "auto", "none")):
        total_bars = float(count_progression_bars(progression, time_sig=ts_clean))
    else:
        total_bars = float(bars)
    if total_bars <= 0 or total_bars > 64:
        raise ValueError(f"bars must be in (0, 64], got {bars}")
    v_norm = (voicing or "close").strip().lower()
    if v_norm not in VALID_VOICINGS:
        raise ValueError(f"Unsupported voicing `{voicing}` (expected one of {', '.join(VALID_VOICINGS)})")
    g_ratio = max(0.1, min(1.0, float(gate)))
    bpb = _beats_per_bar_local(ts_clean)
    total_beats = total_bars * bpb
    cycle = resolve_progression_slot_timings_with_keys(progression, key=key, time_sig=ts_clean)
    cycle_beats = sum(d for _, d, _, _, _, _ in cycle)
    if cycle_beats <= 1e-6:
        raise ValueError("Chord progression has zero total duration")

    notes: list[dict[str, Any]] = []
    prev_voiced: list[int] = []
    key_pc, _ = parse_key_signature(key)
    center_midi = (int(octave) + 1) * 12 + key_pc
    key_changes_map: dict[int, str] = {}
    if include_initial_key_change:
        key_changes_map[1] = key

    offset = 0.0
    last_emitted_key = key
    while offset < total_beats - 1e-6:
        for st_rel, dur_rel, tok, _b_rel, slot_key, _is_mod in cycle:
            st = offset + st_rel
            if st >= total_beats - 1e-6:
                break
            dur = min(dur_rel, total_beats - st)
            if slot_key.lower() != last_emitted_key.lower():
                bar_1 = int(math.floor((st + 1e-6) / max(1e-6, bpb))) + 1
                key_changes_map[bar_1] = slot_key
                last_emitted_key = slot_key
            raw_pitches = parse_chord_symbol(tok, key=slot_key, octave=octave, voicing="close" if v_norm == "smooth" else v_norm)
            if v_norm == "smooth" and raw_pitches:
                pitches = _smooth_voice_next(
                    prev_voiced,
                    raw_pitches,
                    center_midi=center_midi,
                    has_slash_bass=("/" in tok),
                )
                prev_voiced = list(pitches)
            else:
                pitches = raw_pitches
                if pitches:
                    prev_voiced = list(pitches)
            ndur = max(0.0625, dur * g_ratio)
            for p in pitches:
                notes.append(_make_note(p, st, ndur, velocity=velocity))
        offset += cycle_beats

    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    out: dict[str, Any] = {
        "name": name or f"Chords ({progression.strip()[:24]})",
        "length_bars": _dec(total_bars),
        "language": "",
        "lyrics_text": "",
        "notes": notes,
    }
    if ts_clean != "4/4":
        out["time_sig"] = ts_clean
    if key_changes_map:
        out["key_changes"] = [{"bar": b, "key": k} for b, k in sorted(key_changes_map.items())]
    return out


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
    ts = str(src_payload.get("time_sig") or "4/4")
    total_beats = bars * _beats_per_bar_local(ts)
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
    return _with_time_sig({
        "name": name or f"{base_name} (Arp {pat})",
        "length_bars": _dec(bars),
        "language": "",
        "lyrics_text": "",
        "notes": notes,
    }, ts)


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
    h_ts = str(harmony_payload.get("time_sig") or "4/4")
    r_ts = str(rhythm_payload.get("time_sig") or "4/4")
    out_ts = h_ts if h_ts != "4/4" else r_ts
    h_period = h_bars * _beats_per_bar_local(h_ts)
    r_period = r_bars * _beats_per_bar_local(r_ts)
    total_beats = out_bars * _beats_per_bar_local(out_ts)

    h_notes = list(harmony_payload.get("notes") or ())
    r_notes = list(rhythm_payload.get("notes") or ())
    if not r_notes or not h_notes:
        return _with_time_sig({
            "name": name or f"{harmony_payload.get('name', 'Harmony')} × Rhythm",
            "length_bars": _dec(out_bars),
            "language": "",
            "lyrics_text": "",
            "notes": [],
        }, out_ts)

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
    return _with_time_sig({
        "name": name or f"{h_name} × {m}",
        "length_bars": _dec(out_bars),
        "language": "",
        "lyrics_text": "",
        "notes": notes,
    }, out_ts)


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
    out_ts = next((str(p.get("time_sig") or "") for p in payloads if str(p.get("time_sig") or "") not in ("", "4/4")), "4/4")
    total_beats = out_bars * _beats_per_bar_local(out_ts)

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
    return _with_time_sig({
        "name": name or f"{first_name} + {len(payloads) - 1} merged",
        "length_bars": _dec(out_bars),
        "language": lang,
        "lyrics_text": lyrics,
        "notes": merged,
    }, out_ts)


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
        beat_offset += pb * _beats_per_bar_local(str(pl.get("time_sig") or "4/4"))

    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    auto_name = _format_concat_name([str(pl.get("name") or "Phrase") for pl in payloads])
    out_ts = next((str(p.get("time_sig") or "") for p in payloads if str(p.get("time_sig") or "") not in ("", "4/4")), "4/4")
    return _with_time_sig({
        "name": name or auto_name,
        "length_bars": _dec(total_bars),
        "language": lang,
        "lyrics_text": "\n".join(lyrics_parts),
        "notes": notes,
    }, out_ts)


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
    out_payload = _with_time_sig({
        "name": name or f"{base_name} (Harm {sign}{deg})",
        "length_bars": _dec(bars),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": harm_notes,
    }, str(src_payload.get("time_sig") or "4/4"))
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
    ts = str(src_payload.get("time_sig") or "4/4")
    total_beats = bars * _beats_per_bar_local(ts)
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
    return _with_time_sig({
        "name": name or f"{base_name} (Humanized)",
        "length_bars": _dec(bars),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": notes,
    }, ts)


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
    return _with_time_sig({
        "name": name or f"{base_name} (Slice {sb:g}-{eb:g})",
        "length_bars": _dec(eb - sb),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": "",
        "notes": notes,
    }, ts)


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
    return _with_time_sig({
        "name": name or f"{base_name} (Invert{' dia' if diatonic else ' chr'})",
        "length_bars": _dec(_phrase_bars(src_payload)),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": notes,
    }, ts)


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
    "punch",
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
    return _with_time_sig({
        "name": name or f"{base_name} → {chd_name}",
        "length_bars": _dec(out_bars),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": out_notes,
    }, str(src_payload.get("time_sig", "") or ""))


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
    return _with_time_sig({
        "name": name or f"{base_name} (Sw{int(round(amt * 100))})",
        "length_bars": _dec(_phrase_bars(src_payload)),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": notes,
    }, str(src_payload.get("time_sig", "") or ""))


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



from .arrange import (  # noqa: E402,F401
    default_block_fx_module,
    normalize_block_fx_module,
    normalize_arrange_block,
    _shift_by_scale_steps,
    _shift_phrase_pitches,
    evaluate_arrange_block,
    arrange_phrases,
    compute_phrase_mask_spans,
    phrase_mask_allowed_pcs,
    phrase_mask_is_allowed,
    phrase_mask_nearest_pitch,
    phrase_mask_max_dur,
    punch_overlay_phrase,
    shift_track_payload_bars,
    compute_clip_repeat_counts,
    split_track_clip_payload,
    thin_phrase_notes,
)
