"""Pure-stdlib diatonic key & mode remapping (`SPEC-109` / `WRK-132`).

Maps phrase notes from any source key & diatonic mode (e.g. `D minor`) onto any target key &
diatonic mode (e.g. `G major`, `A dorian`, `C lydian`) by scale degree rather than purely
chromatic transposition, while preserving register, rhythm, velocity, lyrics, shells, and
expressive chromatic/borrowed accidentals.
"""
from __future__ import annotations

import copy
from typing import Any, Mapping

from .procedural import SCALE_INTERVALS, parse_key_signature

REKEY_ROOTS: tuple[str, ...] = (
    "C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B",
)

REKEY_MODES: tuple[str, ...] = (
    "major",
    "minor",
    "dorian",
    "phrygian",
    "lydian",
    "mixolydian",
    "locrian",
)

REKEY_MODE_LABELS: dict[str, str] = {
    "major": "Major",
    "minor": "Minor",
    "dorian": "Dorian",
    "phrygian": "Phrygian",
    "lydian": "Lydian",
    "mixolydian": "Mixolydian",
    "locrian": "Locrian",
}

VALID_ACCIDENTAL_MODES: tuple[str, ...] = ("preserve", "snap")

_PC_TO_CANON_ROOT: tuple[str, ...] = REKEY_ROOTS
_LETTERS: tuple[str, ...] = ("C", "D", "E", "F", "G", "A", "B")
_LETTER_PC: dict[str, int] = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SHARP_NAMES: tuple[str, ...] = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_FLAT_NAMES: tuple[str, ...] = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")


def canonical_root_name(root_pc: int, raw_hint: str = "") -> str:
    """Return a clean tonic root label (respecting flat/sharp preference when given)."""
    hint = raw_hint.strip()
    if hint and hint[0].upper() in _LETTER_PC:
        cand = hint[0].upper() + (hint[1] if len(hint) > 1 and hint[1] in ("#", "b") else "")
        if cand in ("C", "C#", "Db", "D", "D#", "Eb", "E", "F", "F#", "Gb", "G", "G#", "Ab", "A", "A#", "Bb", "B"):
            return cand
    return _PC_TO_CANON_ROOT[int(root_pc) % 12]


def split_key_signature(key: str) -> tuple[str, str]:
    """Split a key signature string into `(canonical_root, mode)` matching `REKEY_ROOTS` and `REKEY_MODES`."""
    root_pc, mode = parse_key_signature(key)
    return _PC_TO_CANON_ROOT[root_pc % 12], mode


def format_key_signature(root: str, mode: str) -> str:
    """Validate and format `(root, mode)` as `'D minor'` / `'G major'`."""
    key_str = f"{str(root).strip()} {str(mode).strip()}".strip()
    root_pc, clean_mode = parse_key_signature(key_str)
    r_clean = canonical_root_name(root_pc, str(root).strip())
    return f"{r_clean} {clean_mode}"


def nearest_root_shift(src_root: int, dst_root: int) -> int:
    """Return the signed shortest semitone interval in `[-5, +6]` from `src_root` to `dst_root`."""
    raw = (int(dst_root) - int(src_root)) % 12
    return raw if raw <= 6 else raw - 12


def scale_note_names(key: str) -> tuple[str, ...]:
    """Return properly spelled 7-letter note names for `key` (e.g. `D minor` -> `D E F G A Bb C`)."""
    root_pc, mode = parse_key_signature(key)
    raw = (key or "C major").strip()
    root_letter = raw[0].upper() if raw and raw[0].upper() in _LETTER_PC else _PC_TO_CANON_ROOT[root_pc][0]
    start_idx = _LETTERS.index(root_letter)
    scale = SCALE_INTERVALS[mode]
    out: list[str] = []
    for deg, iv in enumerate(scale):
        letter = _LETTERS[(start_idx + deg) % 7]
        target_pc = (root_pc + iv) % 12
        nat_pc = _LETTER_PC[letter]
        diff = (target_pc - nat_pc + 6) % 12 - 6
        if diff == 0:
            out.append(letter)
        elif diff == 1:
            out.append(f"{letter}#")
        elif diff == -1:
            out.append(f"{letter}b")
        elif diff == 2:
            out.append(f"{letter}##")
        elif diff == -2:
            out.append(f"{letter}bb")
        else:
            out.append((_FLAT_NAMES if "b" in raw else _SHARP_NAMES)[target_pc])
    return tuple(out)


def rekey_pitch(
    pitch: int,
    from_key: str,
    to_key: str,
    *,
    octave_shift: int = 0,
    accidental_mode: str = "preserve",
) -> int:
    """Remap a single MIDI pitch from `from_key` to `to_key` by diatonic scale degree (`SPEC-109`)."""
    acc = (accidental_mode or "preserve").strip().lower()
    if acc not in VALID_ACCIDENTAL_MODES:
        raise ValueError(f"Unsupported accidental_mode `{accidental_mode}` (expected one of {', '.join(VALID_ACCIDENTAL_MODES)})")
    src_root, src_mode = parse_key_signature(from_key)
    dst_root, dst_mode = parse_key_signature(to_key)
    src_scale = SCALE_INTERVALS[src_mode]
    dst_scale = SCALE_INTERVALS[dst_mode]

    shift = nearest_root_shift(src_root, dst_root)
    rel = int(pitch) - src_root
    oct_idx = rel // 12
    pc = rel % 12

    if pc in src_scale:
        deg = src_scale.index(pc)
        dst_iv = dst_scale[deg]
    else:
        # Find lower adjacent degree `deg_lo` in `src_scale` (`src_lo < pc < src_hi`).
        deg_lo = 0
        for i, iv in enumerate(src_scale):
            if iv < pc:
                deg_lo = i
            else:
                break
        src_lo = src_scale[deg_lo]
        src_hi = src_scale[deg_lo + 1] if deg_lo < 6 else 12
        dst_lo = dst_scale[deg_lo]
        dst_hi = dst_scale[deg_lo + 1] if deg_lo < 6 else 12

        if acc == "snap":
            dst_iv = dst_lo if (pc - src_lo) <= (src_hi - pc) else dst_hi
        elif pc == dst_lo:
            # Borrowed / harmonic-melodic accidental already matches the target scale's degree
            # (e.g. harmonic-minor leading tone C# [11] in D minor -> F# [11] in G major).
            dst_iv = dst_lo
        elif (dst_hi - dst_lo) == 2 and src_lo == dst_lo:
            # Shared whole-step gap (e.g. b2 or #4/b5): preserve chromatic inflection cleanly.
            dst_iv = dst_lo + 1
        elif (pc - src_lo) <= (src_hi - pc):
            dst_iv = dst_lo
        else:
            dst_iv = dst_hi

    target = src_root + shift + oct_idx * 12 + dst_iv + int(octave_shift) * 12
    return max(0, min(127, int(target)))


def rekey_phrase_payload(
    payload: Mapping[str, Any],
    from_key: str,
    to_key: str,
    *,
    octave_shift: int = 0,
    accidental_mode: str = "preserve",
    name: str = "",
) -> dict[str, Any]:
    """Return a deep-copied phrase payload with all note pitches remapped from `from_key` to `to_key`."""
    # Validate keys up front so empty phrases fail closed on invalid key strings too.
    parse_key_signature(from_key)
    dst_root, dst_mode = parse_key_signature(to_key)
    canon_to = format_key_signature(to_key.split()[0] if to_key.strip() else _PC_TO_CANON_ROOT[dst_root], dst_mode)
    oct_s = max(-2, min(2, int(octave_shift)))

    out = copy.deepcopy(dict(payload))
    if name:
        out["name"] = name

    notes = out.get("notes") or []
    for nt in notes:
        nt["pitch"] = rekey_pitch(
            int(nt.get("pitch", 60)),
            from_key,
            to_key,
            octave_shift=oct_s,
            accidental_mode=accidental_mode,
        )

    # If the phrase explicitly carried a bar-1 key_changes marker, keep it aligned with `to_key`.
    kcs = out.get("key_changes")
    if isinstance(kcs, list) and kcs:
        for kc in kcs:
            if isinstance(kc, dict) and int(kc.get("bar", 0)) == 1:
                kc["key"] = canon_to
                break

    return out


__all__ = [
    "REKEY_MODES",
    "REKEY_MODE_LABELS",
    "REKEY_ROOTS",
    "VALID_ACCIDENTAL_MODES",
    "canonical_root_name",
    "format_key_signature",
    "nearest_root_shift",
    "rekey_phrase_payload",
    "rekey_pitch",
    "scale_note_names",
    "split_key_signature",
]
