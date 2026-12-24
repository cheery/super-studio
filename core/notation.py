"""Pure-Python Music Notation Engraving Engine (`core/notation.py`, `SPEC-032`).

Zero third-party, UI, engine, or GPU/ML imports (`G06-core-boundary` clean).
Converts canonical `phrase` notes (`start_beat`, `dur_beats`, `pitch`, `velocity`,
`syllable`, `shells`), key signature, meter (`time_sig`), and clef into structured
engraved measures with:
- Exact circle-of-fifths key signatures (`-7..+7`) & bar-scoped accidentals (`#`, `b`, `n`)
- Inverse click-to-MIDI mapping (`staff_step_to_midi`) respecting key signatures
- Barline splitting & rhythmic tie chains (`whole` .. `sixteenth`, dotted figures)
- Chord clustering with 2nd-interval head offsets, stem directions & ledger lines
- Beat-grouped 8th/16th beaming & beat-aligned automatic measure rests
- Grand Staff (`treble` + `bass`) splitting & Percussion 5-line drum mapping
- Note Shell articulation badges & aligned lyrics syllables
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import math
import re
from typing import Any, Mapping, Sequence

from .kinds import beats_per_bar, canonical_time_sig, parse_time_signature
from .procedural import parse_key_signature
from .rhythm_grid import TupletSpan, extract_tuplet_spans, snap_beat_to_grid

VALID_CLEFS: tuple[str, ...] = ("auto", "treble", "bass", "grand", "percussion")

# Diatonic letter indices: C=0, D=1, E=2, F=3, G=4, A=5, B=6
LETTER_NAMES: tuple[str, ...] = ("C", "D", "E", "F", "G", "A", "B")
LETTER_PC: tuple[int, ...] = (0, 2, 4, 5, 7, 9, 11)
PC_TO_NATURAL_LETTER: dict[int, int] = {pc: idx for idx, pc in enumerate(LETTER_PC)}

# Circle-of-fifths index for major keys
_MAJOR_FIFTHS: dict[str, int] = {
    "CB": -7,
    "GB": -6,
    "DB": -5,
    "AB": -4,
    "EB": -3,
    "BB": -2,
    "F": -1,
    "C": 0,
    "G": 1,
    "D": 2,
    "A": 3,
    "E": 4,
    "B": 5,
    "F#": 6,
    "C#": 7,
    # Enharmonic fallbacks
    "G#": -4,
    "D#": -3,
    "A#": -2,
    "E#": -1,
    "B#": 0,
    "FB": 4,
}

_MODE_FIFTHS_OFFSET: dict[str, int] = {
    "major": 0,
    "minor": -3,
    "dorian": -2,
    "phrygian": -4,
    "lydian": 1,
    "mixolydian": -1,
    "locrian": -5,
}

_KEY_PARSE_RE = re.compile(r"^\s*([A-Ga-g])([#b]?)\s*(.*)$")

SHARP_ORDER: tuple[int, ...] = (3, 0, 4, 1, 5, 2, 6)  # F, C, G, D, A, E, B
FLAT_ORDER: tuple[int, ...] = (6, 2, 5, 1, 4, 0, 3)   # B, E, A, D, G, C, F

# Staff step positions (bottom line = 0, top line = 8) for key signature accidentals
TREBLE_SHARP_STEPS: tuple[int, ...] = (8, 5, 9, 6, 3, 7, 4)
TREBLE_FLAT_STEPS: tuple[int, ...] = (4, 7, 3, 6, 2, 5, 1)
BASS_SHARP_STEPS: tuple[int, ...] = (6, 3, 7, 4, 1, 5, 2)
BASS_FLAT_STEPS: tuple[int, ...] = (2, 5, 1, 4, 0, 3, -1)

# Bottom line diatonic step (`octave * 7 + letter_idx`)
TREBLE_BOTTOM_DIATONIC = 4 * 7 + 2  # E4 = 30
BASS_BOTTOM_DIATONIC = 2 * 7 + 4    # G2 = 18

# Standard rhythmic decomposition table (duration in quarter-note beats, figure, dotted)
RHYTHM_FIGURES: tuple[tuple[float, str, bool], ...] = (
    (4.0, "whole", False),
    (3.0, "half", True),
    (2.0, "half", False),
    (1.5, "quarter", True),
    (1.0, "quarter", False),
    (0.75, "eighth", True),
    (0.5, "eighth", False),
    (0.25, "sixteenth", False),
)

# GM Percussion -> (staff_step, head_style, extra_articulation)
PERCUSSION_STAFF_MAP: dict[int, tuple[int, str, str]] = {
    35: (0, "oval", ""),
    36: (1, "oval", ""),      # Kick (1st space)
    41: (2, "oval", ""),      # Low floor tom
    43: (2, "oval", ""),      # High floor tom
    44: (-1, "x", ""),        # Pedal hi-hat
    38: (5, "oval", ""),      # Snare (3rd space)
    40: (5, "oval", ""),      # Electric snare
    37: (5, "x", ""),         # Rim / side stick
    39: (4, "x", ""),         # Hand clap
    45: (6, "oval", ""),      # Low/Mid tom (4th line)
    47: (6, "oval", ""),      # Low-mid tom
    48: (7, "oval", ""),      # High-mid tom
    50: (7, "oval", ""),      # High tom
    51: (8, "x", ""),         # Ride cymbal (top line)
    59: (8, "x", ""),         # Ride 2
    42: (9, "x", ""),         # Closed hi-hat (above top line)
    46: (9, "x", "open"),     # Open hi-hat (above top line + o)
    49: (10, "x", ""),        # Crash 1 (ledger above)
    57: (10, "x", ""),        # Crash 2
    80: (10, "x", "mute"),    # Muted triangle
    81: (10, "x", ""),        # Open triangle
}

# Inverse click map for percussion staff steps
PERCUSSION_STEP_TO_MIDI: dict[int, int] = {
    -1: 44,
    0: 35,
    1: 36,
    2: 41,
    3: 36,
    4: 39,
    5: 38,
    6: 45,
    7: 48,
    8: 51,
    9: 42,
    10: 49,
}


@dataclass(frozen=True)
class KeySignatureInfo:
    """Parsed key signature with circle-of-fifths count and per-letter accidentals."""

    key: str
    root_pc: int
    mode: str
    fifths: int  # -7..+7
    accidental_type: str  # "sharp" | "flat" | "none"
    key_accidentals: Mapping[int, int]  # letter_idx (0..6) -> +1 or -1

    def signature_steps(self, clef: str) -> tuple[int, ...]:
        """Return ordered staff steps (bottom line = 0) for rendering this key signature."""
        if clef == "percussion" or self.fifths == 0:
            return ()
        n = abs(self.fifths)
        if clef == "bass":
            src = BASS_SHARP_STEPS if self.fifths > 0 else BASS_FLAT_STEPS
        else:
            src = TREBLE_SHARP_STEPS if self.fifths > 0 else TREBLE_FLAT_STEPS
        return src[:n]

    @property
    def accidental_glyph(self) -> str:
        if self.fifths > 0:
            return "♯"
        if self.fifths < 0:
            return "♭"
        return ""


@dataclass(frozen=True)
class EngravedNote:
    """One engraved notehead belonging to a chord cluster inside a measure."""

    source_note_idx: int
    pitch: int
    velocity: int
    staff_step: int  # 0 = bottom line, 8 = top line (can be negative or >8 for ledger lines)
    diatonic_step: int
    accidental: str  # "" | "#" | "b" | "n"
    head_style: str  # "filled" | "hollow" | "whole" | "x"
    head_dx: float  # 0.0 normal, +1.0 or -1.0 offset for 2nd-interval cluster
    tie_to_next: bool = False
    tie_from_prev: bool = False
    articulations: tuple[str, ...] = ()
    slide_in_st: float = 0.0
    slide_out_st: float = 0.0


@dataclass(frozen=True)
class EngravedChord:
    """One or more simultaneous noteheads sharing a beat position and stem."""

    bar_idx: int
    sub_staff: int  # 0 = primary/treble, 1 = bass (only used for clef == "grand")
    beat_in_bar: float
    abs_beat: float
    dur_beats: float
    figure: str  # "whole" | "half" | "quarter" | "eighth" | "sixteenth"
    dotted: bool
    notes: tuple[EngravedNote, ...]
    stem_dir: int  # +1 up, -1 down, 0 none (whole note)
    ledger_steps: tuple[int, ...] = ()
    syllable: str = ""
    beam_group_id: int | None = None

    @property
    def min_step(self) -> int:
        return min(n.staff_step for n in self.notes) if self.notes else 4

    @property
    def max_step(self) -> int:
        return max(n.staff_step for n in self.notes) if self.notes else 4


@dataclass(frozen=True)
class EngravedRest:
    """Automatic rest filling an uncovered rhythmic gap in a measure."""

    bar_idx: int
    sub_staff: int
    beat_in_bar: float
    abs_beat: float
    dur_beats: float
    figure: str  # "whole" | "half" | "quarter" | "eighth" | "sixteenth"
    dotted: bool


@dataclass(frozen=True)
class EngravedBeam:
    """Beam connecting 2+ consecutive eighth/sixteenth chords in one beat group."""

    bar_idx: int
    sub_staff: int
    beam_group_id: int
    chord_indices: tuple[int, ...]  # indices into measure.chords
    stem_dir: int  # +1 up, -1 down
    beam_levels: int  # 1 = 8th, 2 = 16th


@dataclass(frozen=True)
class EngravedTuplet:
    """Tuplet bracket & ratio label (`3`, `5`, `3:2`, etc.) drawn over/under a beat span (`SPEC-041`)."""

    bar_idx: int
    sub_staff: int
    start_beat: float
    end_beat: float
    label: str
    chord_indices: tuple[int, ...]
    above: bool = True


@dataclass(frozen=True)
class EngravedMeasure:
    """All engraved musical elements inside a single bar."""

    bar_idx: int
    start_beat: float
    dur_beats: float
    chords: tuple[EngravedChord, ...]
    rests: tuple[EngravedRest, ...]
    beams: tuple[EngravedBeam, ...]
    tuplets: tuple[EngravedTuplet, ...] = ()
    key_info: KeySignatureInfo | None = None
    key_change_from: KeySignatureInfo | None = None


@dataclass(frozen=True)
class EngravedStaff:
    """Complete engraved representation of one `phrase` node across all measures."""

    clef: str  # resolved: "treble" | "bass" | "grand" | "percussion"
    time_sig: str
    beats_per_bar: float
    key_info: KeySignatureInfo
    total_bars: int
    total_beats: float
    measures: tuple[EngravedMeasure, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------------------
# Key Signature & Pitch Spelling
# ---------------------------------------------------------------------------


def key_signature_info(key: str = "C major") -> KeySignatureInfo:
    """Parse key string (e.g. `'D major'`, `'F# minor'`, `'Eb major'`) into circle-of-fifths metadata."""
    raw = (key or "C major").strip()
    try:
        root_pc, mode = parse_key_signature(raw)
    except ValueError:
        root_pc, mode = 0, "major"
        raw = "C major"

    m = _KEY_PARSE_RE.match(raw)
    letter_acc = (m.group(1) + m.group(2)).upper() if m else "C"
    base_fifths = _MAJOR_FIFTHS.get(letter_acc, 0)
    fifths = base_fifths + _MODE_FIFTHS_OFFSET.get(mode, 0)
    while fifths > 7:
        fifths -= 12
    while fifths < -7:
        fifths += 12

    key_acc: dict[int, int] = {}
    if fifths > 0:
        for l_idx in SHARP_ORDER[:fifths]:
            key_acc[l_idx] = 1
        acc_type = "sharp"
    elif fifths < 0:
        for l_idx in FLAT_ORDER[: abs(fifths)]:
            key_acc[l_idx] = -1
        acc_type = "flat"
    else:
        acc_type = "none"

    return KeySignatureInfo(
        key=raw,
        root_pc=root_pc,
        mode=mode,
        fifths=fifths,
        accidental_type=acc_type,
        key_accidentals=key_acc,
    )


def resolve_key_at_bar(
    bar_idx_0: int,
    base_key: str = "C major",
    key_changes: Sequence[Mapping[str, Any]] | None = None,
) -> str:
    """Resolve the active musical key string at 0-indexed bar `bar_idx_0` (`SPEC-060`)."""
    eff = (base_key or "C major").strip() or "C major"
    if not key_changes:
        return eff
    target_bar = max(1, int(bar_idx_0) + 1)
    best_bar = 0
    for item in key_changes:
        if not isinstance(item, Mapping):
            continue
        try:
            b = int(item.get("bar", 0))
        except (TypeError, ValueError):
            continue
        k = str(item.get("key") or "").strip()
        if k and 1 <= b <= target_bar and b >= best_bar:
            best_bar = b
            eff = k
    return eff


def resolve_key_info_at_bar(
    bar_idx_0: int,
    base_key: str = "C major",
    key_changes: Sequence[Mapping[str, Any]] | None = None,
) -> KeySignatureInfo:
    """Resolve parsed `KeySignatureInfo` at 0-indexed bar `bar_idx_0` (`SPEC-060`)."""
    return key_signature_info(resolve_key_at_bar(bar_idx_0, base_key, key_changes))


def compute_key_change_regions(
    total_bars: int,
    base_key: str = "C major",
    key_changes: Sequence[Mapping[str, Any]] | None = None,
) -> list[tuple[int, int, KeySignatureInfo]]:
    """Partition `[0, total_bars)` into contiguous `(bar_start, bar_end, KeySignatureInfo)` regions."""
    n_bars = max(1, int(total_bars))
    if not key_changes:
        return [(0, n_bars, key_signature_info(base_key))]
    regions: list[tuple[int, int, KeySignatureInfo]] = []
    cur_start = 0
    cur_ki = resolve_key_info_at_bar(0, base_key, key_changes)
    for b_idx in range(1, n_bars):
        ki = resolve_key_info_at_bar(b_idx, base_key, key_changes)
        if ki.root_pc != cur_ki.root_pc or ki.mode != cur_ki.mode or ki.fifths != cur_ki.fifths:
            regions.append((cur_start, b_idx, cur_ki))
            cur_start = b_idx
            cur_ki = ki
    regions.append((cur_start, n_bars, cur_ki))
    return regions


def clef_bottom_diatonic(clef: str) -> int:
    """Return the diatonic step (`octave*7 + letter_idx`) of the bottom staff line."""
    return BASS_BOTTOM_DIATONIC if clef == "bass" else TREBLE_BOTTOM_DIATONIC


def midi_to_diatonic(
    pitch: int,
    key_info: KeySignatureInfo,
    measure_state: dict[tuple[int, int], int] | None = None,
) -> tuple[int, str]:
    """Spell a MIDI pitch `0..127` in `key_info` with bar-scoped accidental tracking.

    Returns `(diatonic_step, accidental_display)` where `accidental_display` is one of
    `""` (no sign needed), `"#"` (sharp), `"b"` (flat), or `"n"` (natural).
    """
    p = max(0, min(127, int(pitch)))
    pc = p % 12

    chosen_letter: int | None = None
    chosen_acc = 0

    # 1. Prefer exact diatonic spelling inside the active key signature
    for l_idx in range(7):
        k_acc = key_info.key_accidentals.get(l_idx, 0)
        if (LETTER_PC[l_idx] + k_acc) % 12 == pc:
            chosen_letter = l_idx
            chosen_acc = k_acc
            break

    # 2. If chromatic: white-key pitches spell as natural letters (e.g., F♮ in D major, B♮ in F major)
    if chosen_letter is None and pc in PC_TO_NATURAL_LETTER:
        chosen_letter = PC_TO_NATURAL_LETTER[pc]
        chosen_acc = 0

    # 3. Black-key chromatic pitches follow key signature polarity (sharps if fifths >= 0, else flats)
    if chosen_letter is None:
        if key_info.fifths >= 0:
            # Spell as sharp of lower natural letter
            chosen_letter = PC_TO_NATURAL_LETTER[(pc - 1) % 12]
            chosen_acc = 1
        else:
            # Spell as flat of upper natural letter
            chosen_letter = PC_TO_NATURAL_LETTER[(pc + 1) % 12]
            chosen_acc = -1

    # Compute exact octave accounting for B# / Cb boundary crossings
    octave = (p - chosen_acc - LETTER_PC[chosen_letter]) // 12 - 1
    diatonic_step = octave * 7 + chosen_letter

    key_acc = key_info.key_accidentals.get(chosen_letter, 0)
    prev_acc = key_acc if measure_state is None else measure_state.get((octave, chosen_letter), key_acc)
    if chosen_acc == prev_acc:
        acc_display = ""
    else:
        acc_display = "#" if chosen_acc == 1 else ("b" if chosen_acc == -1 else "n")
        if measure_state is not None:
            measure_state[(octave, chosen_letter)] = chosen_acc

    return diatonic_step, acc_display


def staff_step_to_midi(staff_step: int, clef: str, key_info: KeySignatureInfo) -> int:
    """Convert an interactive click at `staff_step` (bottom line = 0) into an in-key MIDI pitch."""
    if clef == "percussion":
        clamped = max(-1, min(10, int(staff_step)))
        return PERCUSSION_STEP_TO_MIDI.get(clamped, 38)
    base_dia = clef_bottom_diatonic(clef)
    dia = base_dia + int(staff_step)
    octave, letter_idx = divmod(dia, 7)
    acc = key_info.key_accidentals.get(letter_idx, 0)
    midi = (octave + 1) * 12 + LETTER_PC[letter_idx] + acc
    return max(0, min(127, int(midi)))


def resolve_clef(
    clef: str,
    notes: Sequence[Mapping[str, Any]],
    *,
    voice_payload: Mapping[str, Any] | None = None,
) -> str:
    """Resolve `'auto'` into `'treble'`, `'bass'`, `'grand'`, or `'percussion'`."""
    c = str(clef or "auto").strip().lower()
    if c in ("treble", "bass", "grand", "percussion"):
        return c
    if voice_payload is not None:
        mref = str(voice_payload.get("model_ref", "")).lower()
        vname = str(voice_payload.get("name", "")).lower()
        dparams = voice_payload.get("default_params") or {}
        inst = str(dparams.get("instrument", "")).lower() if isinstance(dparams, Mapping) else ""
        if any(tok in mref or tok in vname for tok in ("drum", "cymbal", "membrane", "triangle", "perc")):
            return "percussion"
        if any(tok in inst or tok in vname for tok in ("bass", "cello", "tuba", "contrabass")):
            return "bass"
        if "piano" in inst or "piano" in vname or "organ" in inst:
            if notes:
                pitches = [int(n.get("pitch", 60)) for n in notes]
                if (max(pitches) - min(pitches)) >= 14 and min(pitches) < 60 <= max(pitches):
                    return "grand"
    if not notes:
        return "treble"
    pitches = sorted(int(n.get("pitch", 60)) for n in notes)
    # Check GM percussion range heuristic if all notes are short/drum-range and non-melodic
    med = pitches[len(pitches) // 2]
    span = pitches[-1] - pitches[0]
    if span >= 18 and pitches[0] < 57 and pitches[-1] >= 64:
        return "grand"
    if med < 55:
        return "bass"
    return "treble"


# ---------------------------------------------------------------------------
# Rhythmic Splitting, Ledger Lines, Rests & Beaming
# ---------------------------------------------------------------------------


def _quantize_16th(val: float) -> float:
    return round(float(val) * 4.0) / 4.0


def _decompose_duration(dur_beats: float, *, max_beat_in_bar: float | None = None) -> list[tuple[float, str, bool]]:
    """Decompose a positive duration (in beats) into standard rhythmic figures."""
    rem = max(0.25, _quantize_16th(dur_beats))
    if max_beat_in_bar is not None:
        rem = min(rem, max(0.25, _quantize_16th(max_beat_in_bar)))
    out: list[tuple[float, str, bool]] = []
    guard = 0
    while rem >= 0.249 and guard < 16:
        guard += 1
        picked = False
        for fig_dur, fig_name, is_dot in RHYTHM_FIGURES:
            if rem + 1e-6 >= fig_dur:
                out.append((fig_dur, fig_name, is_dot))
                rem = round(rem - fig_dur, 4)
                picked = True
                break
        if not picked:
            out.append((0.25, "sixteenth", False))
            break
    return out


def _decompose_rest_gap(start_in_bar: float, end_in_bar: float, bar_dur: float) -> list[tuple[float, float, str, bool]]:
    """Fill a silent gap `[start_in_bar, end_in_bar)` with cleanly aligned musical rests."""
    s = _quantize_16th(start_in_bar)
    e = _quantize_16th(end_in_bar)
    if e - s < 0.249:
        return []
    # Full empty measure -> single whole-measure rest
    if s <= 1e-4 and abs(e - bar_dur) <= 0.01:
        return [(0.0, bar_dur, "whole", False)]

    rests: list[tuple[float, float, str, bool]] = []
    cur = s
    guard = 0
    while e - cur >= 0.249 and guard < 32:
        guard += 1
        rem = round(e - cur, 4)
        frac = round(cur - math.floor(cur), 4)
        # Align off-beat gaps to the next integer beat first so rests read naturally
        if frac > 1e-4:
            to_next_beat = round(math.ceil(cur) - cur, 4)
            step = min(rem, to_next_beat)
            for fd, fn, fd_dot in _decompose_duration(step):
                rests.append((cur, fd, fn, fd_dot))
                cur = round(cur + fd, 4)
            continue

        # On a beat boundary: allow half rests on strong beats (0 or 2), otherwise quarter/smaller
        picked = False
        for fd, fn, fd_dot in RHYTHM_FIGURES:
            if fd > rem + 1e-6:
                continue
            if fn == "whole" and (cur > 1e-4 or abs(fd - bar_dur) > 0.01):
                continue
            if fn == "half" and fd_dot and cur > 1e-4:
                continue
            if fn == "half" and not fd_dot and int(round(cur)) % 2 != 0:
                continue
            rests.append((cur, fd, fn, fd_dot))
            cur = round(cur + fd, 4)
            picked = True
            break
        if not picked:
            rests.append((cur, 0.25, "sixteenth", False))
            cur = round(cur + 0.25, 4)
    return rests


def _ledger_steps_for_range(min_step: int, max_step: int) -> tuple[int, ...]:
    """Return even staff steps requiring ledger lines (< 0 or > 8)."""
    ledgers: list[int] = []
    s = -2
    while s >= min_step:
        ledgers.append(s)
        s -= 2
    s = 10
    while s <= max_step:
        ledgers.append(s)
        s += 2
    return tuple(sorted(ledgers))


def _beam_group_unit(time_sig: str) -> float:
    """Return quarter-note duration of one beaming beat group (`1.5` for compound `6/8`/`9/8`/`12/8`, else `1.0`)."""
    num, den = parse_time_signature(time_sig)
    if den == 8 and num in (6, 9, 12):
        return 1.5
    return 1.0


def _extract_shell_decorations(note: Mapping[str, Any]) -> tuple[tuple[str, ...], float, float]:
    """Extract engraving articulation tags and slide offsets from canonical `note.shells`."""
    shells = note.get("shells") or ()
    artics: list[str] = []
    slide_in = 0.0
    slide_out = 0.0
    if isinstance(shells, Sequence):
        for sh in shells:
            if not isinstance(sh, Mapping):
                continue
            stype = str(sh.get("type", "")).strip().lower()
            if stype == "accent":
                artics.append("accent")
            elif stype == "staccato":
                artics.append("staccato")
            elif stype == "vibrato":
                artics.append("vibrato")
            elif stype == "tremolo":
                artics.append("tremolo")
            elif stype == "swell":
                artics.append("swell")
            elif stype == "slide":
                artics.append("slide")
                slide_in = float(sh.get("slide_in_st", 0.0) or 0.0)
                slide_out = float(sh.get("slide_out_st", 0.0) or 0.0)
    return tuple(artics), slide_in, slide_out


# ---------------------------------------------------------------------------
# Main Phrase Engraving Pipeline
# ---------------------------------------------------------------------------


def engrave_phrase_to_measures(
    notes: Sequence[Mapping[str, Any]],
    *,
    length_bars: float = 4.0,
    time_sig: str = "4/4",
    key: str = "C major",
    clef: str = "auto",
    voice_payload: Mapping[str, Any] | None = None,
    syllables: Sequence[str] | None = None,
    rhythm_grid: Mapping[str, Any] | None = None,
    key_changes: Sequence[Mapping[str, Any]] | None = None,
) -> EngravedStaff:
    """Engrave canonical `phrase` notes into structured bar-aligned sheet music (`SPEC-032` + `SPEC-041` + `SPEC-060`)."""
    ts = canonical_time_sig(time_sig or "4/4")
    bpb = beats_per_bar(ts)
    total_bars = max(1, int(math.ceil(float(length_bars))))
    total_beats = round(total_bars * bpb, 4)
    key_info = resolve_key_info_at_bar(0, key, key_changes)
    resolved_clef = resolve_clef(clef, notes, voice_payload=voice_payload)
    sub_staves = (0, 1) if resolved_clef == "grand" else (0,)
    beam_unit = _beam_group_unit(ts)
    tuplet_spans: list[TupletSpan] = (
        extract_tuplet_spans(rhythm_grid, total_beats, beats_per_bar=bpb) if rhythm_grid else []
    )

    def _tuplet_for_beat(b: float) -> TupletSpan | None:
        for tsp in tuplet_spans:
            if tsp.start - 1e-3 <= b < tsp.end - 1e-3:
                return tsp
        return None

    def _quantize_onset(raw_b: float) -> float:
        b = max(0.0, raw_b)
        if rhythm_grid and _tuplet_for_beat(b) is not None:
            return snap_beat_to_grid(rhythm_grid, b, total_beats=total_beats, beats_per_bar=bpb, mode="nearest")
        return _quantize_16th(b)

    # Sort note indices by (start_beat, pitch) to map aligned lyrics deterministically
    sorted_indices = sorted(
        range(len(notes)),
        key=lambda i: (float(Decimal(str(notes[i].get("start_beat", 0)))), int(notes[i].get("pitch", 60))),
    )
    syl_by_idx: dict[int, str] = {}
    if syllables:
        # Assign syllables sequentially to distinct note onsets (so chords don't consume extra syllables)
        seen_onsets: dict[float, str] = {}
        s_cursor = 0
        for idx in sorted_indices:
            explicit = str(notes[idx].get("syllable", "") or "").strip()
            if explicit:
                syl_by_idx[idx] = explicit
                continue
            st_q = _quantize_onset(float(Decimal(str(notes[idx].get("start_beat", 0)))))
            if st_q not in seen_onsets and s_cursor < len(syllables):
                seen_onsets[st_q] = str(syllables[s_cursor])
                s_cursor += 1
            if st_q in seen_onsets:
                syl_by_idx[idx] = seen_onsets[st_q]
    else:
        for idx in sorted_indices:
            explicit = str(notes[idx].get("syllable", "") or "").strip()
            if explicit:
                syl_by_idx[idx] = explicit

    # Step 1: Split every note across barlines and into standard tied rhythmic segments
    # Bucketed by `(bar_idx, sub_staff, beat_in_bar, figure, dotted)`
    @dataclass
    class _RawSeg:
        source_idx: int
        pitch: int
        velocity: int
        bar_idx: int
        sub_staff: int
        beat_in_bar: float
        abs_beat: float
        dur_beats: float
        figure: str
        dotted: bool
        tie_to_next: bool
        tie_from_prev: bool
        articulations: tuple[str, ...]
        slide_in_st: float
        slide_out_st: float
        syllable: str

    # Compute next onset per sub-staff so legato/gate breaths (e.g. `3.80` beats for a 4-beat chord)
    # engrave cleanly as full musical values (whole/half/quarter) instead of `dotted-half + tie + 16th rest`.
    onsets_by_ss: dict[int, list[float]] = {ss: [] for ss in sub_staves}
    for idx in sorted_indices:
        nt = notes[idx]
        st_q = _quantize_onset(float(Decimal(str(nt.get("start_beat", 0)))))
        p = max(0, min(127, int(nt.get("pitch", 60))))
        ss = (1 if p < 60 else 0) if resolved_clef == "grand" else 0
        if not onsets_by_ss[ss] or abs(onsets_by_ss[ss][-1] - st_q) > 1e-4:
            onsets_by_ss[ss].append(st_q)

    segs_by_bar: dict[int, list[_RawSeg]] = {b: [] for b in range(total_bars)}

    for idx in sorted_indices:
        nt = notes[idx]
        raw_start = max(0.0, float(Decimal(str(nt.get("start_beat", 0)))))
        tsp = _tuplet_for_beat(raw_start)
        start_b = _quantize_onset(raw_start)
        raw_dur = float(Decimal(str(nt.get("dur_beats", nt.get("duration_beats", 1)))))
        pitch = max(0, min(127, int(nt.get("pitch", 60))))
        sub_staff = (1 if pitch < 60 else 0) if resolved_clef == "grand" else 0

        vel = max(1, min(127, int(nt.get("velocity", 96))))
        artics, s_in, s_out = _extract_shell_decorations(nt)
        syl = syl_by_idx.get(idx, "")

        if tsp is not None and raw_start + raw_dur <= tsp.end + 0.04:
            # Tuplet note: preserve exact tuplet onset & scale sounding duration by `actual / normal` for written notehead!
            b_idx = int(start_b // bpb)
            if b_idx < total_bars:
                b_start = b_idx * bpb
                end_t = min(tsp.end, start_b + max(0.05, raw_dur))
                act_dur = round(max(0.05, end_t - start_b), 4)
                written_dur = max(0.25, _quantize_16th(act_dur * (float(tsp.actual) / max(1.0, float(tsp.normal)))))
                decomp = _decompose_duration(written_dur, max_beat_in_bar=bpb)
                fn, fdot = (decomp[0][1], decomp[0][2]) if decomp else ("eighth", False)
                pos_in_bar = round(start_b - b_start, 4)
                segs_by_bar[b_idx].append(
                    _RawSeg(
                        source_idx=idx,
                        pitch=pitch,
                        velocity=vel,
                        bar_idx=b_idx,
                        sub_staff=sub_staff,
                        beat_in_bar=pos_in_bar,
                        abs_beat=round(start_b, 4),
                        dur_beats=act_dur,
                        figure=fn,
                        dotted=fdot,
                        tie_to_next=False,
                        tie_from_prev=False,
                        articulations=artics,
                        slide_in_st=s_in,
                        slide_out_st=s_out,
                        syllable=syl,
                    )
                )
            continue

        # Notation gate-breath snapping: if raw_dur is slightly shy (<= 0.25 beat) of a clean integer beat
        # or bar boundary and no later note starts in that tiny breath gap, snap to the clean musical duration!
        q_dur = max(0.25, _quantize_16th(raw_dur))
        ceil_beat = math.ceil(start_b + raw_dur - 1e-4)
        gap_to_beat = ceil_beat - (start_b + raw_dur)
        if 0.0 < gap_to_beat <= 0.26 and raw_dur >= 0.75:
            next_on = next((o for o in onsets_by_ss[sub_staff] if o > start_b + 1e-4), total_beats)
            if ceil_beat <= next_on + 1e-4 and ceil_beat <= total_beats + 1e-4:
                q_dur = round(ceil_beat - start_b, 4)

        end_b = min(total_beats, _quantize_16th(start_b + q_dur))
        if start_b >= total_beats - 1e-4 or end_b <= start_b + 1e-4:
            continue

        # Break across bar boundaries first
        bar_chunks: list[tuple[int, float, float, str, bool]] = []
        cur = start_b
        while cur < end_b - 1e-4:
            b_idx = int(cur // bpb)
            if b_idx >= total_bars:
                break
            b_start = b_idx * bpb
            b_end = (b_idx + 1) * bpb
            chunk_end = min(end_b, b_end)
            chunk_dur = round(chunk_end - cur, 4)
            pos_in_bar = round(cur - b_start, 4)
            for fd, fn, fdot in _decompose_duration(chunk_dur, max_beat_in_bar=bpb - pos_in_bar):
                bar_chunks.append((b_idx, pos_in_bar, fd, fn, fdot))
                pos_in_bar = round(pos_in_bar + fd, 4)
            cur = chunk_end

        n_chunks = len(bar_chunks)
        for ci, (b_idx, pos_in_bar, fd, fn, fdot) in enumerate(bar_chunks):
            segs_by_bar[b_idx].append(
                _RawSeg(
                    source_idx=idx,
                    pitch=pitch,
                    velocity=vel,
                    bar_idx=b_idx,
                    sub_staff=sub_staff,
                    beat_in_bar=pos_in_bar,
                    abs_beat=round(b_idx * bpb + pos_in_bar, 4),
                    dur_beats=fd,
                    figure=fn,
                    dotted=fdot,
                    tie_to_next=(ci < n_chunks - 1),
                    tie_from_prev=(ci > 0),
                    articulations=artics if ci == 0 else (),
                    slide_in_st=s_in if ci == 0 else 0.0,
                    slide_out_st=s_out if ci == n_chunks - 1 else 0.0,
                    syllable=syl if ci == 0 else "",
                )
            )

    # Step 2: Build each EngravedMeasure (spelling, chords, rests, beams, per-bar key modulations)
    measures: list[EngravedMeasure] = []
    prev_bar_key: KeySignatureInfo | None = None
    for b_idx in range(total_bars):
        b_start = round(b_idx * bpb, 4)
        m_key = resolve_key_info_at_bar(b_idx, key, key_changes)
        kc_from = (
            prev_bar_key
            if (
                prev_bar_key is not None
                and (
                    m_key.fifths != prev_bar_key.fifths
                    or m_key.root_pc != prev_bar_key.root_pc
                    or m_key.mode != prev_bar_key.mode
                )
            )
            else None
        )
        prev_bar_key = m_key
        raw_segs = segs_by_bar[b_idx]
        # Bar-scoped active accidental states (separate per sub-staff)
        bar_states: dict[int, dict[tuple[int, int], int]] = {ss: {} for ss in sub_staves}

        # Group simultaneous segments on the same `(sub_staff, beat_in_bar)` into chord clusters
        # (If two simultaneous notes have different durations, cluster by `(sub_staff, beat_in_bar, dur_beats)`.)
        grouped: dict[tuple[int, float, float], list[_RawSeg]] = {}
        for seg in sorted(raw_segs, key=lambda s: (s.sub_staff, s.beat_in_bar, -s.dur_beats, s.pitch)):
            gkey = (seg.sub_staff, seg.beat_in_bar, seg.dur_beats)
            grouped.setdefault(gkey, []).append(seg)

        chords_list: list[EngravedChord] = []
        for (ss, beat_in_bar, dur_b), grp in sorted(grouped.items(), key=lambda kv: (kv[0][0], kv[0][1], -kv[0][2])):
            eff_clef = "percussion" if resolved_clef == "percussion" else ("bass" if (resolved_clef == "bass" or ss == 1) else "treble")
            bot_dia = clef_bottom_diatonic(eff_clef)
            fig = grp[0].figure
            dotted = grp[0].dotted

            # Spell pitches low -> high so 2nd-interval head offset calculation is deterministic
            spelled: list[tuple[_RawSeg, int, int, str, str, tuple[str, ...]]] = []
            for seg in sorted(grp, key=lambda s: s.pitch):
                extra_artics = seg.articulations
                if eff_clef == "percussion":
                    p_step, p_style, p_extra = PERCUSSION_STAFF_MAP.get(
                        seg.pitch,
                        (max(0, min(10, (seg.pitch - 36) % 11)), "oval", ""),
                    )
                    dia_step = bot_dia + p_step
                    acc = ""
                    if p_extra and p_extra not in extra_artics:
                        extra_artics = (*extra_artics, p_extra)
                    head_style = "x" if p_style == "x" else ("whole" if fig == "whole" else ("hollow" if fig == "half" else "filled"))
                else:
                    dia_step, acc = midi_to_diatonic(seg.pitch, m_key, bar_states[ss])
                    p_step = dia_step - bot_dia
                    head_style = "whole" if fig == "whole" else ("hollow" if fig == "half" else "filled")
                spelled.append((seg, p_step, dia_step, acc, head_style, extra_artics))

            # Stem direction: furthest note from middle line (step 4) decides
            steps = [item[1] for item in spelled]
            if fig == "whole":
                stem_dir = 0
            else:
                above_dist = max(steps) - 4
                below_dist = 4 - min(steps)
                stem_dir = -1 if above_dist >= below_dist else 1

            # 2nd-interval collision offset (`dx = +1` for up-stems, `-1` for down-stems)
            en_notes: list[EngravedNote] = []
            prev_step: int | None = None
            prev_offset = False
            for seg, p_step, dia_step, acc, head_style, extra_artics in spelled:
                dx = 0.0
                if prev_step is not None and abs(p_step - prev_step) <= 1 and not prev_offset:
                    dx = 1.0 if stem_dir >= 0 else -1.0
                    prev_offset = True
                else:
                    prev_offset = False
                prev_step = p_step
                en_notes.append(
                    EngravedNote(
                        source_note_idx=seg.source_idx,
                        pitch=seg.pitch,
                        velocity=seg.velocity,
                        staff_step=p_step,
                        diatonic_step=dia_step,
                        accidental=acc,
                        head_style=head_style,
                        head_dx=dx,
                        tie_to_next=seg.tie_to_next,
                        tie_from_prev=seg.tie_from_prev,
                        articulations=extra_artics,
                        slide_in_st=seg.slide_in_st,
                        slide_out_st=seg.slide_out_st,
                    )
                )

            syl = next((seg.syllable for seg in grp if seg.syllable), "")
            ledgers = _ledger_steps_for_range(min(steps), max(steps)) if eff_clef != "percussion" else (
                (10,) if max(steps) >= 10 else ()
            )
            chords_list.append(
                EngravedChord(
                    bar_idx=b_idx,
                    sub_staff=ss,
                    beat_in_bar=beat_in_bar,
                    abs_beat=round(b_start + beat_in_bar, 4),
                    dur_beats=dur_b,
                    figure=fig,
                    dotted=dotted,
                    notes=tuple(en_notes),
                    stem_dir=stem_dir,
                    ledger_steps=ledgers,
                    syllable=syl,
                    beam_group_id=None,
                )
            )

        # Compute automatic rests per sub-staff
        rests_list: list[EngravedRest] = []
        for ss in sub_staves:
            ss_chords = [ch for ch in chords_list if ch.sub_staff == ss]
            intervals = sorted((ch.beat_in_bar, min(bpb, round(ch.beat_in_bar + ch.dur_beats, 4))) for ch in ss_chords)
            merged: list[tuple[float, float]] = []
            for iv_s, iv_e in intervals:
                if merged and iv_s <= merged[-1][1] + 1e-4:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], iv_e))
                else:
                    merged.append((iv_s, iv_e))
            cursor = 0.0
            for iv_s, iv_e in merged:
                if iv_s > cursor + 0.24:
                    for r_pos, r_dur, r_fig, r_dot in _decompose_rest_gap(cursor, iv_s, bpb):
                        rests_list.append(
                            EngravedRest(
                                bar_idx=b_idx,
                                sub_staff=ss,
                                beat_in_bar=r_pos,
                                abs_beat=round(b_start + r_pos, 4),
                                dur_beats=r_dur,
                                figure=r_fig,
                                dotted=r_dot,
                            )
                        )
                cursor = max(cursor, iv_e)
            if bpb - cursor >= 0.24:
                for r_pos, r_dur, r_fig, r_dot in _decompose_rest_gap(cursor, bpb, bpb):
                    rests_list.append(
                        EngravedRest(
                            bar_idx=b_idx,
                            sub_staff=ss,
                            beat_in_bar=r_pos,
                            abs_beat=round(b_start + r_pos, 4),
                            dur_beats=r_dur,
                            figure=r_fig,
                            dotted=r_dot,
                        )
                    )

        # Compute beat-grouped beaming for consecutive 8th / 16th chords
        beams_list: list[EngravedBeam] = []
        next_beam_id = 1
        updated_chords = list(chords_list)

        for ss in sub_staves:
            ss_indices = [i for i, ch in enumerate(updated_chords) if ch.sub_staff == ss]
            run: list[int] = []

            def _flush_run() -> None:
                nonlocal next_beam_id
                if len(run) >= 2:
                    bid = next_beam_id
                    next_beam_id += 1
                    all_steps = [n.staff_step for ci in run for n in updated_chords[ci].notes]
                    avg_dist = (max(all_steps) - 4) - (4 - min(all_steps))
                    b_dir = -1 if avg_dist >= 0 else 1
                    b_levels = 2 if any(updated_chords[ci].figure == "sixteenth" for ci in run) else 1
                    for ci in run:
                        old = updated_chords[ci]
                        updated_chords[ci] = EngravedChord(
                            bar_idx=old.bar_idx,
                            sub_staff=old.sub_staff,
                            beat_in_bar=old.beat_in_bar,
                            abs_beat=old.abs_beat,
                            dur_beats=old.dur_beats,
                            figure=old.figure,
                            dotted=old.dotted,
                            notes=old.notes,
                            stem_dir=b_dir,
                            ledger_steps=old.ledger_steps,
                            syllable=old.syllable,
                            beam_group_id=bid,
                        )
                    beams_list.append(
                        EngravedBeam(
                            bar_idx=b_idx,
                            sub_staff=ss,
                            beam_group_id=bid,
                            chord_indices=tuple(run),
                            stem_dir=b_dir,
                            beam_levels=b_levels,
                        )
                    )
                run.clear()

            for ci in ss_indices:
                ch = updated_chords[ci]
                beamable = ch.figure in ("eighth", "sixteenth") and not ch.dotted
                if not beamable:
                    _flush_run()
                    continue
                if run:
                    prev = updated_chords[run[-1]]
                    prev_grp = int((prev.beat_in_bar + 1e-4) // beam_unit)
                    cur_grp = int((ch.beat_in_bar + 1e-4) // beam_unit)
                    contiguous = abs((prev.beat_in_bar + prev.dur_beats) - ch.beat_in_bar) <= 0.05
                    if prev_grp != cur_grp or not contiguous:
                        _flush_run()
                run.append(ci)
            _flush_run()

        # Collect Score tuplet brackets overlapping this bar (`SPEC-041`)
        tuplets_list: list[EngravedTuplet] = []
        b_end = round(b_start + bpb, 4)
        for tsp in tuplet_spans:
            if tsp.end <= b_start + 1e-3 or tsp.start >= b_end - 1e-3:
                continue
            ov_s = max(b_start, tsp.start)
            ov_e = min(b_end, tsp.end)
            for ss in sub_staves:
                c_idxs = tuple(
                    ci
                    for ci, ch in enumerate(updated_chords)
                    if ch.sub_staff == ss and ov_s - 0.02 <= ch.abs_beat < ov_e - 1e-3
                )
                if len(c_idxs) >= 2:
                    avg_dir = sum(updated_chords[ci].stem_dir for ci in c_idxs)
                    tuplets_list.append(
                        EngravedTuplet(
                            bar_idx=b_idx,
                            sub_staff=ss,
                            start_beat=round(ov_s, 4),
                            end_beat=round(ov_e, 4),
                            label=tsp.label,
                            chord_indices=c_idxs,
                            above=(avg_dir >= 0),
                        )
                    )

        measures.append(
            EngravedMeasure(
                bar_idx=b_idx,
                start_beat=b_start,
                dur_beats=bpb,
                chords=tuple(updated_chords),
                rests=tuple(rests_list),
                beams=tuple(beams_list),
                tuplets=tuple(tuplets_list),
                key_info=m_key,
                key_change_from=kc_from,
            )
        )

    return EngravedStaff(
        clef=resolved_clef,
        time_sig=ts,
        beats_per_bar=bpb,
        key_info=key_info,
        total_bars=total_bars,
        total_beats=total_beats,
        measures=tuple(measures),
    )
