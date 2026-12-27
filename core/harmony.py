"""Pure-Python Functional Harmony Engine & Tone-Role Classifier (`core/harmony.py`, `SPEC-081`).

Zero third-party, UI, engine, or GPU/ML imports (`G06-core-boundary` clean).
Models harmony as a mode-aware functional state machine + constraint/Viterbi solver
serving all four compositional workflows from one engine:
  1. Top-Down Section Generation (`generate_section_progression`)
  2. Bottom-Up Melody → Chords Viterbi Harmonization (`harmonize_melody_viterbi`)
  3. Pin-Locked Inpainting (`inpaint_progression`)
  4. 1-Click Functional / Modal / Borrowed / Extension Substitutes (`suggest_substitutes`)

Plus `analyze_progression()` ("Why this chord?") and `classify_pitch_tone_role()` for
Piano Roll visual distinction between Root, Chord Tone, Modal Characteristic Color,
In-Scale Tension (`9`/`11`/`13`), and Chromatic Outside tones.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
import random
from typing import Any, Mapping, Sequence

from .procedural import (
    CHORD_QUALITIES,
    NOTE_TO_PC,
    ROMAN_DEGREE,
    SCALE_INTERVALS,
    _beats_per_bar_local,
    _prefer_flats_for_key,
    format_chord_duration,
    format_modulation_directive,
    parse_chord_symbol,
    parse_key_signature,
    parse_modulation_directive,
    resolve_chord_symbol_name,
    resolve_progression_slot_timings,
    resolve_progression_slot_timings_with_keys,
    split_chord_duration,
)

VALID_FUNCTIONS: tuple[str, ...] = (
    "tonic",
    "subdominant",
    "dominant",
    "modal_color",
    "borrowed",
)

VALID_SECTIONS: tuple[str, ...] = (
    "auto",
    "verse",
    "pre_chorus",
    "chorus",
    "bridge",
    "floating",
    "drone",
)

FUNCTION_LABELS: dict[str, str] = {
    "tonic": "Home (Tonic)",
    "subdominant": "Travel (Subdom)",
    "dominant": "Tension (Dom)",
    "modal_color": "Modal Color",
    "borrowed": "Borrowed",
}

FUNCTION_SHORT: dict[str, str] = {
    "tonic": "T",
    "subdominant": "S",
    "dominant": "D",
    "modal_color": "M",
    "borrowed": "B",
}

# Hex RGB accents for UI chord cards & badges (pure data constants, no UI imports)
FUNCTION_COLORS: dict[str, int] = {
    "tonic": 0x38BDF8,        # sky blue — stable home
    "subdominant": 0x10B981,  # emerald — open travel
    "dominant": 0xF97316,     # warm orange — magnetic tension
    "modal_color": 0x06B6D4,  # luminous cyan — signature modal flavor
    "borrowed": 0xA855F7,     # violet — modal interchange / secondary
}

# Characteristic interval(s) (semitones from tonic) that define each mode's distinct flavor
MODAL_CHARACTERISTIC_INTERVALS: dict[str, tuple[int, ...]] = {
    "major": (),
    "minor": (),
    "dorian": (9,),       # natural 6th (e.g. B in D dorian)
    "lydian": (6,),       # raised #4th (e.g. F# in C lydian)
    "phrygian": (1,),     # lowered b2nd (e.g. F in E phrygian)
    "mixolydian": (10,),  # lowered b7th (e.g. F in G mixolydian)
    "locrian": (1, 6),    # b2nd and b5th
}

_MODAL_COLOR_DESC: dict[str, str] = {
    "dorian": "Dorian major 6th (bright mysterious lift)",
    "lydian": "Lydian #4 (floating cinematic shimmer)",
    "phrygian": "Phrygian b2 (dark tense gravity)",
    "mixolydian": "Mixolydian b7 (earthy open resolution)",
    "locrian": "Locrian b2/b5 (unstable dark shadow)",
}

_WILDCARD_TOKENS: frozenset[str] = frozenset({"?", "_", "-", ".", "nc", "n.c.", "rest", ""})

_ROMAN_UP = ("I", "II", "III", "IV", "V", "VI", "VII")
_ROMAN_LO = ("i", "ii", "iii", "iv", "v", "vi", "vii")


@dataclass(frozen=True)
class ChordCandidate:
    """One functional chord degree inside a mode's harmonic state machine."""

    token: str
    function: str
    tension: float
    source: str  # "diatonic" | "modal" | "borrowed"
    min_spice: float
    explanation: str
    next_weights: tuple[tuple[str, float], ...]
    root_pc: int
    chord_pcs: frozenset[int]
    is_tonic_home: bool = False


@dataclass(frozen=True)
class ChordSlotAnalysis:
    """Rich harmonic analysis of a single chord slot in a progression."""

    slot_index: int
    bar_index: int
    token: str
    sounding_name: str
    function: str
    role_label: str
    tension: float
    is_borrowed: bool
    is_modal_color: bool
    root_pc: int | None
    chord_pcs: frozenset[int]
    tension_pcs: frozenset[int]
    modal_color_pcs: frozenset[int]
    explanation: str
    dur_beats: float = 4.0
    slot_key: str = ""
    is_modulation: bool = False


@dataclass(frozen=True)
class ChordSubstitute:
    """Ranked replacement chord for a single slot with musical explanation."""

    token: str
    sounding_name: str
    category: str  # "functional" | "modal_color" | "borrowed" | "extension"
    function: str
    tension: float
    explanation: str
    melody_fit: float | None = None


@dataclass(frozen=True)
class HarmonyResult:
    """Result of generating, harmonizing, or inpainting a chord progression."""

    progression: str
    sounding_progression: str
    key: str
    section: str
    bars: int
    chords_per_bar: int
    slots: tuple[ChordSlotAnalysis, ...]
    melody_fit: float | None = None


# ---------------------------------------------------------------------------
# Mode-Aware Pitch & Scale Utilities
# ---------------------------------------------------------------------------


def modal_characteristic_pcs(key: str = "C major") -> frozenset[int]:
    """Return the pitch class(es) that uniquely characterize `key`'s mode (e.g. `B` in D dorian)."""
    root_pc, mode = parse_key_signature(key)
    ivs = MODAL_CHARACTERISTIC_INTERVALS.get(mode, ())
    return frozenset((root_pc + iv) % 12 for iv in ivs)


def scale_pitch_classes(key: str = "C major") -> frozenset[int]:
    """Return the 7 pitch classes belonging to `key`."""
    root_pc, mode = parse_key_signature(key)
    return frozenset((root_pc + iv) % 12 for iv in SCALE_INTERVALS[mode])


def classify_pitch_tone_role(
    pitch: int,
    *,
    key: str = "C major",
    chord_pcs: Sequence[int] | frozenset[int] | set[int] | None = None,
    chord_root_pc: int | None = None,
) -> str:
    """Classify a MIDI pitch into its musical tone role (`SPEC-081`).

    Returns one of:
      - `"root"`: chord root (when Mask active) or key tonic (when no Mask)
      - `"chord_tone"`: 3rd/5th/7th of the active Mask chord
      - `"modal_color"`: characteristic color tone of the active mode (e.g. Dorian 6, Lydian #4)
      - `"tension"`: in-scale non-chord tone (9th/11th/13th) over an active Mask chord
      - `"scale"`: regular diatonic scale tone when no Mask chord is active
      - `"outside"`: chromatic non-scale / non-chord tone
    """
    pc = int(pitch) % 12
    root_pc, _mode = parse_key_signature(key)
    scale_pcs = scale_pitch_classes(key)
    color_pcs = modal_characteristic_pcs(key)

    if chord_pcs is not None and len(chord_pcs) > 0:
        cpcs = {int(c) % 12 for c in chord_pcs}
        if chord_root_pc is not None and pc == (int(chord_root_pc) % 12):
            return "root"
        if pc in cpcs:
            return "chord_tone"
        if pc in color_pcs and pc in scale_pcs:
            return "modal_color"
        if pc in scale_pcs:
            return "tension"
        return "outside"

    if pc == root_pc:
        return "root"
    if pc in color_pcs:
        return "modal_color"
    if pc in scale_pcs:
        return "scale"
    return "outside"


def infer_chord_root_pc(pitches: Sequence[int]) -> int | None:
    """Infer the most likely root pitch class of a set of chord pitches (lowest pitch or triad root)."""
    if not pitches:
        return None
    pts = sorted(int(p) for p in pitches)
    pcs = sorted({p % 12 for p in pts})
    if len(pcs) == 1:
        return pcs[0]
    # Prefer a pitch class that forms a recognizable triad/7th (0,3/4,7)
    pc_set = set(pcs)
    for cand in pcs:
        has_3 = ((cand + 3) % 12 in pc_set) or ((cand + 4) % 12 in pc_set)
        has_5 = ((cand + 7) % 12 in pc_set) or ((cand + 6) % 12 in pc_set)
        if has_3 and has_5:
            # Prefer the lowest sounding pitch if it is also a valid root
            if pts[0] % 12 == cand:
                return cand
    for cand in pcs:
        has_3 = ((cand + 3) % 12 in pc_set) or ((cand + 4) % 12 in pc_set)
        has_5 = ((cand + 7) % 12 in pc_set) or ((cand + 6) % 12 in pc_set)
        if has_3 and has_5:
            return cand
    return pts[0] % 12


# ---------------------------------------------------------------------------
# Mode-Aware Functional Graph Builder
# ---------------------------------------------------------------------------


def _mode_raw_specs(mode: str) -> list[tuple[str, str, float, str, float, str, dict[str, float]]]:
    """Return `(token, function, tension, source, min_spice, explanation, next_weights)` per mode.

    Tokens follow `core/procedural.py::parse_chord_symbol` conventions exactly so unmodified
    Roman numerals index the active mode's scale degrees (e.g. `VII` in minor/dorian/mixolydian
    = b7 degree; `II` in phrygian = b2 degree; `II` in lydian = major 2nd with #4).
    """
    m = mode.strip().lower()
    if m == "major":
        return [
            ("I", "tonic", 0.05, "diatonic", 0.0, "Home (Tonic): stable center of the key.",
             {"IV": 0.28, "V": 0.24, "vi": 0.24, "ii": 0.12, "iii": 0.06, "bVII": 0.04, "iv": 0.02}),
            ("ii", "subdominant", 0.42, "diatonic", 0.0, "Travel (Subdominant): smooth minor lift toward V.",
             {"V": 0.48, "V7": 0.24, "IV": 0.10, "vii°": 0.08, "vi": 0.06, "I": 0.04}),
            ("iii", "tonic", 0.35, "diatonic", 0.0, "Soft Tonic: bittersweet bridge between I and IV/vi.",
             {"vi": 0.38, "IV": 0.34, "ii": 0.14, "V": 0.08, "iv": 0.06}),
            ("IV", "subdominant", 0.38, "diatonic", 0.0, "Travel (Subdominant): opens the story away from home.",
             {"V": 0.34, "I": 0.24, "vi": 0.16, "ii": 0.12, "iv": 0.10, "V7": 0.04}),
            ("V", "dominant", 0.85, "diatonic", 0.0, "Tension (Dominant): magnetic pull back to Home (I).",
             {"I": 0.56, "vi": 0.24, "IV": 0.12, "iii": 0.04, "bVI": 0.04}),
            ("vi", "tonic", 0.22, "diatonic", 0.0, "Relative Minor Home: reflective, open alternative to I.",
             {"IV": 0.36, "ii": 0.20, "V": 0.20, "I": 0.12, "iii": 0.08, "bVII": 0.04}),
            ("vii°", "dominant", 0.92, "diatonic", 0.65, "Leading-Tone Tension: sharp pull into I or iii.",
             {"I": 0.62, "iii": 0.22, "vi": 0.16}),
            ("V7", "dominant", 0.92, "diatonic", 0.20, "Dominant 7th: tritone intensifies pull to Home (I).",
             {"I": 0.64, "vi": 0.22, "IV": 0.08, "bVI": 0.06}),
            ("Imaj7", "tonic", 0.15, "diatonic", 0.30, "Lush Home (maj7): warm floating tonic color.",
             {"IV": 0.28, "ii7": 0.22, "vi7": 0.22, "iii": 0.14, "V": 0.14}),
            ("ii7", "subdominant", 0.48, "diatonic", 0.30, "Jazz-Pop Pre-Dominant: silky setup for V7.",
             {"V7": 0.52, "V": 0.28, "iii": 0.10, "IV": 0.10}),
            ("vi7", "tonic", 0.28, "diatonic", 0.30, "Warm Minor Home (m7): adds dreamy 7th glow.",
             {"IV": 0.34, "ii7": 0.26, "V": 0.20, "I": 0.12, "iv": 0.08}),
            # Borrowed / Modal interchange from parallel minor & secondary dominants
            ("iv", "borrowed", 0.68, "borrowed", 0.45, "Borrowed from parallel minor: nostalgic bittersweet turn.",
             {"I": 0.56, "V": 0.20, "bVII": 0.12, "vi": 0.12}),
            ("bVI", "borrowed", 0.66, "borrowed", 0.48, "Borrowed bVI (parallel minor): epic cinematic lift.",
             {"bVII": 0.44, "V": 0.28, "I": 0.18, "iv": 0.10}),
            ("bVII", "borrowed", 0.60, "borrowed", 0.42, "Borrowed bVII (Mixolydian/minor): anthemic rock resolution to I.",
             {"I": 0.52, "IV": 0.26, "V": 0.14, "vi": 0.08}),
            ("II7", "borrowed", 0.78, "borrowed", 0.60, "Secondary Dominant (V/V): bright thrust into V.",
             {"V": 0.54, "V7": 0.28, "IV": 0.18}),
            ("III7", "borrowed", 0.80, "borrowed", 0.62, "Secondary Dominant (V/vi): dramatic pull into vi.",
             {"vi": 0.64, "IV": 0.24, "ii": 0.12}),
        ]

    if m == "minor":
        return [
            ("i", "tonic", 0.08, "diatonic", 0.0, "Minor Home (Tonic): grounded dark center.",
             {"VI": 0.26, "iv": 0.24, "VII": 0.22, "III": 0.14, "v": 0.08, "V7": 0.06}),
            ("ii°", "subdominant", 0.74, "diatonic", 0.48, "Half-Dim Travel: tense pre-dominant toward V.",
             {"V": 0.42, "V7": 0.34, "v": 0.14, "i": 0.10}),
            ("III", "tonic", 0.22, "diatonic", 0.0, "Relative Major: warm sunlit window inside minor.",
             {"VII": 0.32, "VI": 0.28, "iv": 0.22, "i": 0.10, "V": 0.08}),
            ("iv", "subdominant", 0.42, "diatonic", 0.0, "Minor Travel (Subdominant): deep emotional pull away from i.",
             {"i": 0.24, "V": 0.24, "VII": 0.22, "VI": 0.16, "v": 0.14}),
            ("v", "dominant", 0.58, "diatonic", 0.0, "Natural Minor Dominant: moody, gentle pull back to i.",
             {"i": 0.42, "VI": 0.28, "iv": 0.18, "III": 0.12}),
            ("VI", "tonic", 0.32, "diatonic", 0.0, "Submediant Major: heroic, wide cinematic release.",
             {"VII": 0.36, "III": 0.24, "iv": 0.20, "V": 0.12, "i": 0.08}),
            ("VII", "dominant", 0.56, "diatonic", 0.0, "Subtonic Major: strong modal cadence into i or III.",
             {"i": 0.44, "III": 0.32, "VI": 0.14, "iv": 0.10}),
            ("V", "borrowed", 0.88, "borrowed", 0.18, "Harmonic-Minor V: raised leading tone pulls sharply to i.",
             {"i": 0.66, "VI": 0.24, "iv": 0.10}),
            ("V7", "borrowed", 0.94, "borrowed", 0.25, "Harmonic-Minor V7: dramatic classical/noir tension to i.",
             {"i": 0.70, "VI": 0.22, "iv": 0.08}),
            ("i7", "tonic", 0.18, "diatonic", 0.30, "Minor 7th Home: smooth, velvet tonic.",
             {"iv7": 0.30, "VI": 0.26, "VII": 0.22, "III": 0.14, "V7": 0.08}),
            ("iv7", "subdominant", 0.46, "diatonic", 0.30, "Minor 7th Travel: rich melancholic motion.",
             {"VII": 0.28, "V7": 0.28, "i": 0.24, "VI": 0.20}),
            ("IV", "borrowed", 0.54, "borrowed", 0.45, "Borrowed Dorian IV: sudden bright major shaft of light.",
             {"i": 0.42, "VII": 0.28, "VI": 0.18, "V": 0.12}),
            ("bII", "borrowed", 0.76, "borrowed", 0.58, "Neapolitan / Phrygian bII: dark exotic cinema tension.",
             {"V": 0.44, "V7": 0.30, "i": 0.26}),
        ]

    if m == "dorian":
        return [
            ("i", "tonic", 0.08, "diatonic", 0.0, "Dorian Home: grounded minor tonic.",
             {"IV": 0.38, "VII": 0.22, "ii": 0.18, "III": 0.14, "v": 0.08}),
            ("ii", "modal_color", 0.46, "modal", 0.0, "Dorian Color (ii): highlights the bright natural 6th.",
             {"i": 0.34, "IV": 0.30, "III": 0.20, "v": 0.16}),
            ("III", "tonic", 0.24, "diatonic", 0.0, "Relative Major III: open bright contrast.",
             {"IV": 0.36, "VII": 0.26, "i": 0.22, "ii": 0.16}),
            ("IV", "modal_color", 0.44, "modal", 0.0, "Signature Dorian IV: bright major 4th locks the Dorian 6th.",
             {"i": 0.46, "VII": 0.22, "III": 0.16, "ii": 0.16}),
            ("v", "dominant", 0.52, "diatonic", 0.0, "Soft Minor Dominant: gentle modal return to i.",
             {"i": 0.44, "IV": 0.30, "III": 0.14, "VII": 0.12}),
            ("VII", "subdominant", 0.40, "diatonic", 0.0, "Dorian VII: earthy step-wise cadence into i or IV.",
             {"i": 0.44, "IV": 0.32, "III": 0.16, "ii": 0.08}),
            ("i7", "tonic", 0.16, "diatonic", 0.25, "Dorian i7: funky/velvet modal groove anchor.",
             {"IV7": 0.42, "IV": 0.24, "VII": 0.18, "ii": 0.16}),
            ("IV7", "modal_color", 0.54, "modal", 0.28, "Dorian IV7: soulful jazz-funk signature chord.",
             {"i7": 0.48, "i": 0.28, "VII": 0.14, "ii": 0.10}),
            ("bVI", "borrowed", 0.66, "borrowed", 0.52, "Borrowed Aeolian bVI: darkens Dorian momentarily.",
             {"VII": 0.42, "i": 0.32, "IV": 0.26}),
            ("V7", "borrowed", 0.86, "borrowed", 0.60, "Borrowed V7: strong turnaround tension back to i.",
             {"i": 0.72, "IV": 0.18, "bVI": 0.10}),
        ]

    if m == "lydian":
        return [
            ("I", "tonic", 0.06, "diatonic", 0.0, "Lydian Home: luminous, open tonic center.",
             {"II": 0.42, "V": 0.20, "vii": 0.16, "vi": 0.14, "iii": 0.08}),
            ("II", "modal_color", 0.48, "modal", 0.0, "Signature Lydian II: major 2nd exposes the dreamy #4.",
             {"I": 0.46, "V": 0.20, "iii": 0.18, "vi": 0.16}),
            ("iii", "tonic", 0.28, "diatonic", 0.0, "Floating Mediant: smooth bridge between II and vi.",
             {"II": 0.36, "vi": 0.28, "V": 0.20, "I": 0.16}),
            ("V", "dominant", 0.64, "diatonic", 0.0, "Bright Dominant: clean lift back toward I or vi.",
             {"I": 0.44, "II": 0.26, "vi": 0.20, "iii": 0.10}),
            ("vi", "tonic", 0.24, "diatonic", 0.0, "Reflective vi: emotional depth without breaking Lydian.",
             {"II": 0.38, "V": 0.26, "I": 0.20, "vii": 0.16}),
            ("vii", "modal_color", 0.54, "modal", 0.0, "Lydian Color (vii): minor 7th degree shimmers with #4.",
             {"I": 0.42, "II": 0.28, "iii": 0.18, "vi": 0.12}),
            ("Imaj7", "tonic", 0.16, "diatonic", 0.25, "Lydian Imaj7: weightless glass-like home.",
             {"II": 0.44, "vii": 0.20, "vi": 0.20, "V": 0.16}),
            ("Imaj7#11", "modal_color", 0.34, "modal", 0.40, "Pure Lydian Imaj7#11: tonic + #4 shimmer in one chord.",
             {"II": 0.42, "V": 0.24, "vi": 0.20, "vii": 0.14}),
            ("bVII", "borrowed", 0.62, "borrowed", 0.52, "Borrowed bVII: dramatic Mixolydian contrast.",
             {"I": 0.48, "II": 0.32, "V": 0.20}),
        ]

    if m == "mixolydian":
        return [
            ("I", "tonic", 0.06, "diatonic", 0.0, "Mixolydian Home: warm major tonic.",
             {"VII": 0.36, "IV": 0.28, "v": 0.16, "ii": 0.12, "vi": 0.08}),
            ("ii", "subdominant", 0.38, "diatonic", 0.0, "Travel (ii): smooth link toward IV or VII.",
             {"IV": 0.34, "VII": 0.32, "v": 0.20, "I": 0.14}),
            ("IV", "subdominant", 0.34, "diatonic", 0.0, "Open Travel (IV): classic folk/rock lift.",
             {"I": 0.34, "VII": 0.34, "v": 0.18, "ii": 0.14}),
            ("v", "modal_color", 0.50, "modal", 0.0, "Mixolydian Color (v): minor 5th showcases the b7.",
             {"I": 0.38, "IV": 0.30, "VII": 0.22, "ii": 0.10}),
            ("vi", "tonic", 0.26, "diatonic", 0.0, "Reflective vi: keeps verse open before I.",
             {"IV": 0.36, "VII": 0.30, "v": 0.20, "I": 0.14}),
            ("VII", "modal_color", 0.48, "modal", 0.0, "Signature Mixolydian bVII: whole-step cadence into I.",
             {"I": 0.46, "IV": 0.32, "v": 0.12, "vi": 0.10}),
            ("I7", "tonic", 0.26, "diatonic", 0.30, "Bluesy Mixolydian I7: b7 baked straight into home.",
             {"IV": 0.38, "VII": 0.34, "v": 0.18, "ii": 0.10}),
            ("iv", "borrowed", 0.64, "borrowed", 0.50, "Borrowed Minor iv: tender bittersweet drop to I.",
             {"I": 0.58, "VII": 0.26, "IV": 0.16}),
            ("V", "borrowed", 0.80, "borrowed", 0.55, "Borrowed Major V: temporary classical pull home.",
             {"I": 0.68, "vi": 0.20, "IV": 0.12}),
        ]

    if m == "phrygian":
        return [
            ("i", "tonic", 0.10, "diatonic", 0.0, "Phrygian Home: brooding dark tonic center.",
             {"II": 0.42, "vii": 0.22, "iv": 0.18, "VI": 0.12, "III": 0.06}),
            ("II", "modal_color", 0.58, "modal", 0.0, "Signature Phrygian bII: half-step gravity pulls down to i.",
             {"i": 0.52, "vii": 0.20, "III": 0.16, "iv": 0.12}),
            ("III", "tonic", 0.28, "diatonic", 0.0, "Bright Mediant III: brief release from darkness.",
             {"II": 0.42, "iv": 0.24, "i": 0.20, "VI": 0.14}),
            ("iv", "subdominant", 0.44, "diatonic", 0.0, "Dark Travel (iv): heavy shadow motion.",
             {"II": 0.38, "i": 0.28, "vii": 0.20, "VI": 0.14}),
            ("VI", "subdominant", 0.40, "diatonic", 0.0, "Epic VI: wide contrast before sliding down to II/i.",
             {"II": 0.36, "vii": 0.26, "iv": 0.22, "i": 0.16}),
            ("vii", "modal_color", 0.54, "modal", 0.0, "Phrygian Color (bvii): carries the tense b2 tone.",
             {"i": 0.46, "II": 0.30, "VI": 0.14, "iv": 0.10}),
            ("IImaj7", "modal_color", 0.62, "modal", 0.30, "Cinematic Phrygian bIImaj7: lush ominous tension.",
             {"i": 0.58, "vii": 0.22, "iv": 0.20}),
            ("I", "borrowed", 0.60, "borrowed", 0.48, "Phrygian Dominant I (Picardy): Spanish/desert flare.",
             {"II": 0.52, "iv": 0.28, "vii": 0.20}),
        ]

    # Locrian
    return [
        ("i°", "tonic", 0.30, "diatonic", 0.0, "Locrian Home (dim): inherently unstable dark center.",
         {"II": 0.36, "iii": 0.24, "iv": 0.20, "V": 0.12, "VI": 0.08}),
        ("II", "modal_color", 0.42, "modal", 0.0, "Locrian Color (bII): major oasis containing b2.",
         {"i°": 0.38, "iii": 0.26, "VI": 0.20, "iv": 0.16}),
        ("iii", "subdominant", 0.36, "diatonic", 0.0, "Minor iii: stable resting island in Locrian.",
         {"II": 0.34, "iv": 0.28, "i°": 0.22, "VI": 0.16}),
        ("iv", "subdominant", 0.44, "diatonic", 0.0, "Travel (iv): dark movement across the scale.",
         {"II": 0.34, "i°": 0.28, "vii": 0.22, "iii": 0.16}),
        ("V", "modal_color", 0.62, "modal", 0.0, "Locrian Color (bV): highlights the haunting tritone b5.",
         {"II": 0.36, "i°": 0.34, "iv": 0.18, "VI": 0.12}),
        ("VI", "subdominant", 0.38, "diatonic", 0.0, "Major VI: dramatic beam of light.",
         {"II": 0.34, "vii": 0.26, "iv": 0.22, "i°": 0.18}),
        ("vii", "dominant", 0.52, "diatonic", 0.0, "Locrian vii: subtle cadence back to i° or II.",
         {"i°": 0.44, "II": 0.30, "iii": 0.26}),
    ]


def build_mode_palette(key: str = "C major") -> list[ChordCandidate]:
    """Build the full functional chord candidate graph for `key`."""
    _key_pc, mode = parse_key_signature(key)
    out: list[ChordCandidate] = []
    for tok, func, tens, src, min_sp, expl, nw in _mode_raw_specs(mode):
        pitches = parse_chord_symbol(tok, key=key, octave=3, voicing="close")
        if not pitches:
            continue
        rpc = pitches[0] % 12
        cpcs = frozenset(p % 12 for p in pitches)
        base_is_home = tok in ("I", "i", "i°", "Imaj7", "i7", "I7", "Imaj7#11")
        out.append(
            ChordCandidate(
                token=tok,
                function=func,
                tension=float(tens),
                source=src,
                min_spice=float(min_sp),
                explanation=expl,
                next_weights=tuple(nw.items()),
                root_pc=rpc,
                chord_pcs=cpcs,
                is_tonic_home=base_is_home,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Progression Parsing & Functional Analysis ("Why this chord?")
# ---------------------------------------------------------------------------


def _split_mod_prefix(slot_str: str) -> tuple[str | None, str]:
    """Separate an optional leading `@Root_mode` directive from a chord token (e.g. `'@Eb_major I:2'` -> `('@Eb_major', 'I:2')`)."""
    raw = (slot_str or "").strip()
    parts = raw.split()
    if len(parts) >= 2 and parts[0].startswith("@"):
        return parts[0], " ".join(parts[1:])
    return None, raw


def split_progression_bars(progression: str) -> list[list[str]]:
    """Split a progression string into bar -> list[slot_token], keeping `@Key` attached to its following chord."""
    raw = (progression or "").strip()
    if not raw:
        return []
    segs = [seg.strip() for seg in raw.split("|") if seg.strip()] if "|" in raw else [raw]
    bars: list[list[str]] = []
    pending_mod: str | None = None
    for seg in segs:
        out_seg: list[str] = []
        for tk in seg.split():
            if tk.startswith("@"):
                pending_mod = tk
            elif pending_mod is not None:
                out_seg.append(f"{pending_mod} {tk}")
                pending_mod = None
            else:
                out_seg.append(tk)
        if out_seg:
            bars.append(out_seg)
    if "|" not in raw and len(bars) == 1 and len(bars[0]) > 1:
        return [[t] for t in bars[0]]
    return bars


def join_progression_bars(bars: Sequence[Sequence[str]]) -> str:
    """Format bar-grouped tokens back into canonical `'A | B | C D | E'` notation."""
    return " | ".join(" ".join(b) for b in bars if b)


def analyze_chord_token(
    token: str,
    *,
    key: str = "C major",
    slot_index: int = 0,
    bar_index: int = 0,
    dur_beats: float = 4.0,
    is_modulation: bool = False,
) -> ChordSlotAnalysis:
    """Analyze a single chord token (Roman or letter, with optional `:beats`) in `key` with function + `"Why?"`."""
    _mpfx, core_tok = _split_mod_prefix(token)
    raw_in = core_tok.strip()
    raw, exp_dur = split_chord_duration(raw_in)
    eff_dur = float(exp_dur) if exp_dur is not None else float(dur_beats)
    key_pc, mode = parse_key_signature(key)
    scale_pcs = scale_pitch_classes(key)
    color_pcs = modal_characteristic_pcs(key)

    if raw.lower() in _WILDCARD_TOKENS:
        return ChordSlotAnalysis(
            slot_index=slot_index,
            bar_index=bar_index,
            token=raw or "?",
            sounding_name="—",
            function="tonic",
            role_label="Open Slot",
            tension=0.0,
            is_borrowed=False,
            is_modal_color=False,
            root_pc=None,
            chord_pcs=frozenset(),
            tension_pcs=frozenset(),
            modal_color_pcs=color_pcs,
            explanation="Empty/wildcard slot — click Fill to solve functionally.",
            dur_beats=round(eff_dur, 4),
            slot_key=key,
            is_modulation=bool(is_modulation),
        )

    pitches = parse_chord_symbol(raw, key=key, octave=3, voicing="close")
    cpcs = frozenset(p % 12 for p in pitches)
    rpc = pitches[0] % 12 if pitches else None
    sounding = resolve_chord_symbol_name(raw, key=key)
    tension_pcs = frozenset(pc for pc in scale_pcs if pc not in cpcs)

    palette = build_mode_palette(key)
    # 1. Exact token match in mode palette
    matched = next((c for c in palette if c.token == raw), None)
    # 2. Match by (root_pc, core triad pcs) so literal letters like `Am7` in C major get exact functional analysis!
    if matched is None and rpc is not None:
        matched = next(
            (c for c in palette if c.root_pc == rpc and c.chord_pcs.issubset(cpcs)),
            None,
        )
    if matched is None and rpc is not None:
        matched = next(
            (c for c in palette if c.root_pc == rpc and len(c.chord_pcs & cpcs) >= 2),
            None,
        )

    if matched is not None:
        func = matched.function
        tens = matched.tension
        # Subtle tension bump for added 7/9/11/13/sus extensions
        if len(cpcs) >= 4 and matched.token != raw:
            tens = min(0.98, tens + 0.08)
        is_borrowed = (func == "borrowed") or (not cpcs.issubset(scale_pcs))
        is_modal = (func == "modal_color") or (bool(cpcs & color_pcs) and not is_borrowed and rpc != key_pc)
        if is_borrowed and func != "borrowed":
            func = "borrowed"
            expl = f"Borrowed / altered color ({sounding}): adds chromatic tension outside {key}."
        elif matched.token != raw and len(cpcs) >= 4:
            expl = f"{matched.explanation} Extended voicing ({sounding}) adds expressive upper color."
        else:
            expl = matched.explanation
    else:
        is_diatonic = cpcs.issubset(scale_pcs)
        is_modal = bool(cpcs & color_pcs) and is_diatonic
        is_borrowed = not is_diatonic
        if is_borrowed:
            func = "borrowed"
            tens = 0.72
            expl = f"Borrowed / chromatic chord ({sounding}): steps outside {key} for fresh surprise."
        elif is_modal:
            func = "modal_color"
            tens = 0.50
            cdesc = _MODAL_COLOR_DESC.get(mode, f"{mode} color")
            expl = f"Modal Color ({sounding}): highlights the {cdesc}."
        elif rpc == key_pc:
            func = "tonic"
            tens = 0.12
            expl = f"Home (Tonic, {sounding}): anchors the tonal center of {key}."
        elif rpc == (key_pc + 7) % 12:
            func = "dominant"
            tens = 0.80
            expl = f"Tension (Dominant, {sounding}): pulls back toward home."
        else:
            func = "subdominant"
            tens = 0.42
            expl = f"Travel (Subdominant, {sounding}): creates forward motion in {key}."

    return ChordSlotAnalysis(
        slot_index=slot_index,
        bar_index=bar_index,
        token=raw,
        sounding_name=sounding,
        function=func,
        role_label=FUNCTION_LABELS.get(func, func.title()),
        tension=round(float(tens), 2),
        is_borrowed=is_borrowed,
        is_modal_color=is_modal,
        root_pc=rpc,
        chord_pcs=cpcs,
        tension_pcs=tension_pcs,
        modal_color_pcs=color_pcs,
        explanation=expl,
        dur_beats=round(eff_dur, 4),
        slot_key=key,
        is_modulation=bool(is_modulation),
    )


def analyze_progression(
    progression: str,
    *,
    key: str = "C major",
    time_sig: str = "4/4",
) -> list[ChordSlotAnalysis]:
    """Analyze every chord slot in `progression` relative to its active key (honoring `@Key` modulations)."""
    raw = (progression or "").strip()
    if not raw:
        return []
    timings = resolve_progression_slot_timings_with_keys(raw, key=key, time_sig=time_sig)
    out: list[ChordSlotAnalysis] = []
    for slot_i, (_st, dur_b, sym, b_idx, slot_key, is_mod) in enumerate(timings):
        out.append(analyze_chord_token(sym, key=slot_key, slot_index=slot_i, bar_index=b_idx, dur_beats=dur_b, is_modulation=is_mod))
    return out


# ---------------------------------------------------------------------------
# Shared Viterbi / Constraint Solver & Section Profiles
# ---------------------------------------------------------------------------


def _section_start_end_bonus(
    cand: ChordCandidate,
    *,
    section: str,
    slot_idx: int,
    total_slots: int,
    mode: str,
) -> float:
    """Return log-space section-profile bias for placing `cand` at `slot_idx`."""
    sec = section.strip().lower()
    is_first = slot_idx == 0
    is_last = slot_idx == (total_slots - 1)
    bonus = 0.0

    if sec == "floating":
        # "Kielletty koti" — forbid root tonic I/i completely!
        if cand.is_tonic_home:
            return -12.0
        if cand.function in ("subdominant", "modal_color"):
            bonus += 0.9
        if is_first and cand.function in ("subdominant", "modal_color"):
            bonus += 0.8
        if is_last and cand.function in ("subdominant", "modal_color", "dominant"):
            bonus += 0.5
        return bonus

    if sec == "drone":
        # Pedal-point friendly: favor tonic + modal color + contrasting non-dominant triads
        if is_first and cand.is_tonic_home:
            bonus += 1.2
        if cand.function == "modal_color":
            bonus += 1.15
        if cand.function == "borrowed":
            bonus += 0.45
        if cand.function == "dominant" and not is_last:
            bonus -= 0.45
        return bonus

    if sec == "verse":
        # Keep the door open: avoid starting heavily on I, favor vi/IV/modal color
        if is_first:
            if cand.is_tonic_home:
                bonus -= 0.65
            elif cand.function in ("tonic", "subdominant", "modal_color"):
                bonus += 0.85
        if is_last and cand.function in ("subdominant", "dominant", "modal_color"):
            bonus += 0.55
        if mode not in ("major", "minor") and cand.function == "modal_color":
            bonus += 0.65
        return bonus

    if sec == "pre_chorus":
        # Build pressure away from home and end strongly on Dominant!
        if cand.is_tonic_home:
            bonus -= 1.1
        if is_first and cand.function in ("subdominant", "modal_color"):
            bonus += 0.95
        if is_last:
            if cand.function == "dominant":
                bonus += 2.2
            elif cand.tension >= 0.7:
                bonus += 1.2
            else:
                bonus -= 1.2
        elif cand.tension >= 0.4:
            bonus += 0.45
        return bonus

    if sec == "chorus":
        # Reward: land strongly on Home (I/i) on Bar 1, soar through travel/tension
        if is_first:
            if cand.is_tonic_home:
                bonus += 2.2
            else:
                bonus -= 0.7
        if is_last and cand.function in ("dominant", "subdominant", "modal_color"):
            bonus += 0.75
        if mode not in ("major", "minor") and cand.function == "modal_color" and not is_first:
            bonus += 0.55
        return bonus

    if sec == "bridge":
        # Show a new landscape: favor borrowed / modal color / less-used degrees, end on Dominant
        if is_first:
            if cand.is_tonic_home:
                bonus -= 1.4
            if cand.function in ("borrowed", "modal_color", "subdominant"):
                bonus += 1.1
        if cand.function in ("borrowed", "modal_color"):
            bonus += 0.85
        if is_last:
            if cand.function == "dominant":
                bonus += 1.9
            elif cand.tension >= 0.65:
                bonus += 0.9
        return bonus

    # "auto": balanced musical phrasing
    if is_first and cand.function in ("tonic", "modal_color"):
        bonus += 0.45
    if is_last and cand.function in ("dominant", "modal_color", "subdominant"):
        bonus += 0.35
    if mode not in ("major", "minor") and cand.function == "modal_color":
        bonus += 0.55
    return bonus


def _transition_log_score(prev_c: ChordCandidate, next_c: ChordCandidate, *, spice: float) -> float:
    """Log-score for stepping from `prev_c` to `next_c`."""
    if prev_c.token == next_c.token:
        return -5.2  # strongly avoid stagnant immediate repeat unless melody/pins force it
    if prev_c.root_pc == next_c.root_pc:
        return -4.2  # avoid sitting on the same root (`IV -> IV7`) unless melody/pins force it
    w_map = dict(prev_c.next_weights)
    if next_c.token in w_map:
        base_w = w_map[next_c.token]
    else:
        # Smooth fallback by harmonic function pair
        pair = (prev_c.function, next_c.function)
        func_defaults = {
            ("tonic", "subdominant"): 0.24,
            ("tonic", "modal_color"): 0.28,
            ("tonic", "dominant"): 0.18,
            ("tonic", "borrowed"): 0.10 + 0.14 * spice,
            ("subdominant", "dominant"): 0.34,
            ("subdominant", "tonic"): 0.18,
            ("subdominant", "modal_color"): 0.22,
            ("subdominant", "borrowed"): 0.12 + 0.14 * spice,
            ("dominant", "tonic"): 0.40,
            ("dominant", "subdominant"): 0.12,
            ("dominant", "modal_color"): 0.16,
            ("dominant", "borrowed"): 0.08 + 0.10 * spice,
            ("modal_color", "tonic"): 0.34,
            ("modal_color", "subdominant"): 0.20,
            ("modal_color", "dominant"): 0.18,
            ("modal_color", "modal_color"): 0.16,
            ("borrowed", "tonic"): 0.34,
            ("borrowed", "dominant"): 0.24,
            ("borrowed", "subdominant"): 0.16,
        }
        base_w = func_defaults.get(pair, 0.07)
    # Higher spice flattens strong clichés slightly so surprising paths can win
    eff_w = max(0.01, base_w * (1.0 - 0.35 * spice) + 0.12 * spice)
    return math.log(eff_w)


def _spice_candidate_bonus(cand: ChordCandidate, *, spice: float) -> float:
    if cand.source == "borrowed":
        return -1.6 + 2.4 * spice
    if len(cand.chord_pcs) >= 4:
        return -0.7 + 1.3 * spice
    if cand.function == "modal_color":
        return 0.35 + 0.25 * spice
    return 0.0


def _filter_candidates(palette: Sequence[ChordCandidate], *, spice: float, section: str) -> list[ChordCandidate]:
    eff_spice = max(0.0, min(1.0, float(spice)))
    # Bridge & drone always allow slightly richer color even at moderate spice
    gate = eff_spice + (0.20 if section in ("bridge", "drone") else 0.0)
    cands = [c for c in palette if c.min_spice <= gate + 1e-6]
    if section == "floating":
        non_home = [c for c in cands if not c.is_tonic_home]
        if non_home:
            cands = non_home
    return cands or list(palette)


def _solve_viterbi_path(
    slot_candidates: Sequence[Sequence[tuple[ChordCandidate, float]]],
    *,
    spice: float,
    seed: int = 42,
    jitter: float = 0.0,
) -> list[ChordCandidate]:
    """Exact 2nd-order-aware Viterbi DP over `slot_candidates` (avoids A-B-A-B root monotony)."""
    n_slots = len(slot_candidates)
    if n_slots == 0:
        return []
    rng = random.Random(int(seed))

    dp: list[list[float]] = []
    back: list[list[int]] = []

    row0: list[float] = []
    for cand, emit in slot_candidates[0]:
        noise = rng.uniform(-jitter, jitter) if jitter > 0.0 else 0.0
        row0.append(emit + noise)
    dp.append(row0)
    back.append([-1] * len(row0))

    for t in range(1, n_slots):
        prev_cands = slot_candidates[t - 1]
        cur_cands = slot_candidates[t]
        row_t: list[float] = []
        bk_t: list[int] = []
        for c_cur, emit in cur_cands:
            noise = rng.uniform(-jitter, jitter) if jitter > 0.0 else 0.0
            best_sc = -1e18
            best_pi = 0
            for pi, (c_prev, _) in enumerate(prev_cands):
                ping_pong_pen = 0.0
                if t >= 2 and back[t - 1][pi] >= 0:
                    prev2 = slot_candidates[t - 2][back[t - 1][pi]][0]
                    if prev2.root_pc == c_cur.root_pc and len(cur_cands) > 1:
                        ping_pong_pen = -0.85
                sc = dp[t - 1][pi] + _transition_log_score(c_prev, c_cur, spice=spice) + ping_pong_pen + emit + noise
                if sc > best_sc:
                    best_sc = sc
                    best_pi = pi
            row_t.append(best_sc)
            bk_t.append(best_pi)
        dp.append(row_t)
        back.append(bk_t)

    # Backtrack best final state
    best_last = max(range(len(dp[-1])), key=lambda i: dp[-1][i])
    idxs = [0] * n_slots
    idxs[-1] = best_last
    for t in range(n_slots - 1, 0, -1):
        idxs[t - 1] = back[t][idxs[t]]
    return [slot_candidates[t][idxs[t]][0] for t in range(n_slots)]


def _pack_slots_to_bars(tokens: Sequence[str], bars: int, chords_per_bar: int) -> list[list[str]]:
    cpb = max(1, int(chords_per_bar))
    out: list[list[str]] = []
    for b in range(bars):
        chunk = list(tokens[b * cpb : (b + 1) * cpb])
        if chunk:
            out.append(chunk)
    return out


def _build_harmony_result(
    bar_tokens: Sequence[Sequence[str]],
    *,
    key: str,
    section: str,
    chords_per_bar: int,
    melody_fit: float | None = None,
) -> HarmonyResult:
    prog = join_progression_bars(bar_tokens)
    slots = tuple(analyze_progression(prog, key=key))
    sounding_bars = [[resolve_chord_symbol_name(t, key=key) for t in bar] for bar in bar_tokens]
    sounding = join_progression_bars(sounding_bars)
    return HarmonyResult(
        progression=prog,
        sounding_progression=sounding,
        key=key,
        section=section,
        bars=len(bar_tokens),
        chords_per_bar=chords_per_bar,
        slots=slots,
        melody_fit=melody_fit,
    )


# ---------------------------------------------------------------------------
# Workflow 1: Top-Down Section Generator
# ---------------------------------------------------------------------------


def generate_section_progression(
    *,
    key: str = "C major",
    section: str = "verse",
    bars: int = 4,
    spice: float = 0.35,
    chords_per_bar: int = 1,
    seed: int = 42,
) -> HarmonyResult:
    """Generate a section- & mode-aware functional chord progression (`SPEC-081`)."""
    sec = (section or "verse").strip().lower()
    if sec not in VALID_SECTIONS:
        raise ValueError(f"Unsupported section `{section}` (expected one of {', '.join(VALID_SECTIONS)})")
    n_bars = int(bars)
    if n_bars < 1 or n_bars > 16:
        raise ValueError(f"bars must be in [1, 16], got {bars}")
    sp = float(spice)
    if not (0.0 <= sp <= 1.0):
        raise ValueError(f"spice must be in [0.0, 1.0], got {spice}")
    cpb = int(chords_per_bar)
    if cpb not in (1, 2):
        raise ValueError(f"chords_per_bar must be 1 or 2, got {chords_per_bar}")

    _key_pc, mode = parse_key_signature(key)
    palette = build_mode_palette(key)
    cands = _filter_candidates(palette, spice=sp, section=sec)

    # Pre-chorus naturally accelerates harmonic rhythm on the final bar when cpb == 1
    total_slots = n_bars * cpb
    slot_candidates: list[list[tuple[ChordCandidate, float]]] = []
    for t in range(total_slots):
        entries: list[tuple[ChordCandidate, float]] = []
        for c in cands:
            em = (
                _section_start_end_bonus(c, section=sec, slot_idx=t, total_slots=total_slots, mode=mode)
                + _spice_candidate_bonus(c, spice=sp)
            )
            entries.append((c, em))
        slot_candidates.append(entries)

    # Controlled stochastic jitter so changing `seed` explores fresh valid functional paths
    jitter = 0.45 + 0.55 * sp
    chosen = _solve_viterbi_path(slot_candidates, spice=sp, seed=int(seed), jitter=jitter)
    bar_toks = _pack_slots_to_bars([c.token for c in chosen], n_bars, cpb)
    return _build_harmony_result(bar_toks, key=key, section=sec, chords_per_bar=cpb)


# ---------------------------------------------------------------------------
# Workflow 2: Bottom-Up Melody → Chords Viterbi Harmonizer
# ---------------------------------------------------------------------------


def _melody_slot_pc_weights(
    notes: Sequence[Mapping[str, Any]],
    *,
    slot_start: float,
    slot_end: float,
    beats_per_bar: float,
) -> dict[int, float]:
    """Compute strong-beat & duration-weighted pitch-class profile for `[slot_start, slot_end)`."""
    weights: dict[int, float] = {}
    for nt in notes:
        st = float(Decimal(str(nt.get("start_beat", 0))))
        dur = float(Decimal(str(nt.get("dur_beats", nt.get("duration_beats", 0.5)))))
        en = st + max(0.03125, dur)
        ov = min(en, slot_end) - max(st, slot_start)
        if ov <= 1e-6:
            continue
        pc = int(nt.get("pitch", 60)) % 12
        # Beat-in-bar metric accent boost: downbeat (0) & half-bar strongest
        bar_pos = st % max(1.0, beats_per_bar)
        metric_boost = 1.0
        if abs(st - slot_start) <= 0.125:
            metric_boost = 2.0
        elif bar_pos <= 0.125 or abs(bar_pos - beats_per_bar * 0.5) <= 0.125:
            metric_boost = 1.65
        elif abs(bar_pos - round(bar_pos)) <= 0.125:
            metric_boost = 1.25
        w = ov * metric_boost
        weights[pc] = weights.get(pc, 0.0) + w
    return weights


def score_chord_against_melody_weights(
    chord_pcs: frozenset[int],
    chord_root_pc: int,
    pc_weights: Mapping[int, float],
    *,
    scale_pcs: frozenset[int],
) -> float:
    """Score how musically well a chord supports a slot's melody pitch-class weights (`0.0..1.0`)."""
    total_w = sum(pc_weights.values())
    if total_w <= 1e-6:
        return 0.5  # rest bar: neutral
    score = 0.0
    for pc, w in pc_weights.items():
        iv = (pc - chord_root_pc) % 12
        if pc in chord_pcs:
            # Chord tone: root/3rd/5th/7th
            score += w * (1.05 if iv in (3, 4) else 1.0)
        elif pc in scale_pcs:
            # Tasteful upper tension (9th = 2, 11th = 5/6, 13th = 9) vs. avoid-note half-step clash
            # Penalize minor-9th (1 semitone above chord tone) slightly more than open 9th/13th
            has_b9_clash = any((pc - cp) % 12 == 1 for cp in chord_pcs)
            if has_b9_clash:
                score += w * 0.18
            elif iv in (2, 9, 5, 6):
                score += w * 0.58
            else:
                score += w * 0.40
        else:
            # Chromatic passing tone outside both chord & scale
            score -= w * 0.20
    return max(0.0, min(1.0, score / total_w))


def harmonize_melody_viterbi(
    melody_payload: Mapping[str, Any],
    *,
    key: str = "C major",
    section: str = "auto",
    spice: float = 0.35,
    chords_per_bar: int = 1,
    seed: int = 42,
) -> HarmonyResult:
    """Harmonize a melody `phrase` payload using exact Viterbi DP over functional harmony (`SPEC-081`)."""
    sec = (section or "auto").strip().lower()
    if sec not in VALID_SECTIONS:
        raise ValueError(f"Unsupported section `{section}` (expected one of {', '.join(VALID_SECTIONS)})")
    sp = float(spice)
    if not (0.0 <= sp <= 1.0):
        raise ValueError(f"spice must be in [0.0, 1.0], got {spice}")
    cpb = int(chords_per_bar)
    if cpb not in (1, 2):
        raise ValueError(f"chords_per_bar must be 1 or 2, got {chords_per_bar}")

    notes = list(melody_payload.get("notes") or ())
    ts = str(melody_payload.get("time_sig") or "4/4")
    bpb = _beats_per_bar_local(ts)
    n_bars = max(1, min(16, int(math.ceil(float(Decimal(str(melody_payload.get("length_bars", 4))))))))
    total_slots = n_bars * cpb
    slot_len = bpb / float(cpb)

    _key_pc, mode = parse_key_signature(key)
    scale_pcs = scale_pitch_classes(key)
    palette = build_mode_palette(key)
    cands = _filter_candidates(palette, spice=sp, section=sec)

    slot_weights: list[dict[int, float]] = [
        _melody_slot_pc_weights(
            notes,
            slot_start=t * slot_len,
            slot_end=(t + 1) * slot_len,
            beats_per_bar=bpb,
        )
        for t in range(total_slots)
    ]

    slot_candidates: list[list[tuple[ChordCandidate, float]]] = []
    for t in range(total_slots):
        pw = slot_weights[t]
        entries: list[tuple[ChordCandidate, float]] = []
        for c in cands:
            fit = score_chord_against_melody_weights(c.chord_pcs, c.root_pc, pw, scale_pcs=scale_pcs)
            # Strong melody fit weight so Viterbi genuinely follows the melody while keeping smooth function
            mel_emit = (fit - 0.5) * 6.5
            sec_emit = _section_start_end_bonus(c, section=sec, slot_idx=t, total_slots=total_slots, mode=mode) * 0.6
            sp_emit = _spice_candidate_bonus(c, spice=sp) * 0.55
            entries.append((c, mel_emit + sec_emit + sp_emit))
        slot_candidates.append(entries)

    # Small seed jitter (0 at seed==42? no, small enough to allow variation on Rnd without breaking fit)
    jitter = 0.0 if int(seed) == 42 else (0.28 + 0.35 * sp)
    chosen = _solve_viterbi_path(slot_candidates, spice=sp, seed=int(seed), jitter=jitter)

    # Measure mean chord-melody fit across non-rest slots
    fits = [
        score_chord_against_melody_weights(c.chord_pcs, c.root_pc, slot_weights[t], scale_pcs=scale_pcs)
        for t, c in enumerate(chosen)
        if slot_weights[t]
    ]
    avg_fit = round(sum(fits) / len(fits), 3) if fits else 1.0
    bar_toks = _pack_slots_to_bars([c.token for c in chosen], n_bars, cpb)
    return _build_harmony_result(bar_toks, key=key, section=sec, chords_per_bar=cpb, melody_fit=avg_fit)


# ---------------------------------------------------------------------------
# Workflow 3: Pin-Locked Inpainting
# ---------------------------------------------------------------------------


def inpaint_progression(
    progression: str,
    *,
    key: str = "C major",
    pinned_indices: Sequence[int] = (),
    section: str = "auto",
    spice: float = 0.35,
    seed: int = 42,
) -> HarmonyResult:
    """Keep pinned slots locked and functionally solve all unpinned/wildcard slots (`SPEC-081`)."""
    sec = (section or "auto").strip().lower()
    if sec not in VALID_SECTIONS:
        raise ValueError(f"Unsupported section `{section}` (expected one of {', '.join(VALID_SECTIONS)})")
    sp = float(spice)
    if not (0.0 <= sp <= 1.0):
        raise ValueError(f"spice must be in [0.0, 1.0], got {spice}")

    bar_toks = split_progression_bars(progression)
    if not bar_toks:
        raise ValueError("Progression must contain at least one chord or wildcard slot")

    flat_toks = [tok for bar in bar_toks for tok in bar]
    flat_mods = [_split_mod_prefix(tok) for tok in flat_toks]
    flat_parsed = [split_chord_duration(core_t) for _mp, core_t in flat_mods]
    total_slots = len(flat_toks)
    pinned_set: set[int] = set()
    for idx in pinned_indices:
        ii = int(idx)
        if not (0 <= ii < total_slots):
            raise ValueError(f"Pinned slot index {ii} out of range [0, {total_slots - 1}]")
        if flat_parsed[ii][0].strip().lower() not in _WILDCARD_TOKENS:
            pinned_set.add(ii)

    # If no explicit pins given, treat every non-wildcard token as pinned when any wildcard exists
    if not pinned_set and any(sym.strip().lower() in _WILDCARD_TOKENS for sym, _d in flat_parsed):
        pinned_set = {i for i, (sym, _d) in enumerate(flat_parsed) if sym.strip().lower() not in _WILDCARD_TOKENS}

    _key_pc, mode = parse_key_signature(key)
    palette = build_mode_palette(key)
    cands = _filter_candidates(palette, spice=sp, section=sec)

    slot_candidates: list[list[tuple[ChordCandidate, float]]] = []
    for t, (sym, _dur) in enumerate(flat_parsed):
        if t in pinned_set:
            # Lock this exact token as a single-state Viterbi anchor
            an = analyze_chord_token(sym, key=key, slot_index=t)
            matched = next((c for c in palette if c.token == sym), None)
            locked = matched or ChordCandidate(
                token=sym,
                function=an.function,
                tension=an.tension,
                source="borrowed" if an.is_borrowed else "diatonic",
                min_spice=0.0,
                explanation=an.explanation,
                next_weights=(),
                root_pc=an.root_pc if an.root_pc is not None else 0,
                chord_pcs=an.chord_pcs,
                is_tonic_home=(an.function == "tonic" and an.root_pc == _key_pc),
            )
            slot_candidates.append([(locked, 0.0)])
        else:
            entries: list[tuple[ChordCandidate, float]] = []
            for c in cands:
                em = (
                    _section_start_end_bonus(c, section=sec, slot_idx=t, total_slots=total_slots, mode=mode)
                    + _spice_candidate_bonus(c, spice=sp)
                )
                entries.append((c, em))
            slot_candidates.append(entries)

    jitter = 0.38 + 0.50 * sp
    chosen = _solve_viterbi_path(slot_candidates, spice=sp, seed=int(seed), jitter=jitter)

    # Re-pack into original bar grouping structure while preserving `@Key` directives & `:beats` durations
    new_bars: list[list[str]] = []
    cursor = 0
    for bar in bar_toks:
        n_in_bar = len(bar)
        repacked: list[str] = []
        for i in range(n_in_bar):
            mod_pfx, _core = flat_mods[cursor + i]
            _orig_sym, orig_dur = flat_parsed[cursor + i]
            tk_out = format_chord_duration(chosen[cursor + i].token, orig_dur)
            repacked.append(f"{mod_pfx} {tk_out}" if mod_pfx else tk_out)
        new_bars.append(repacked)
        cursor += n_in_bar

    cpb = max((len(b) for b in new_bars), default=1)
    return _build_harmony_result(new_bars, key=key, section=sec, chords_per_bar=cpb)


# ---------------------------------------------------------------------------
# Workflow 4: 1-Click Substitutes & Reharmonization
# ---------------------------------------------------------------------------


def _extension_variants(token: str, *, key: str) -> list[tuple[str, str]]:
    """Return tasteful `(extended_token, explanation)` color variations for `token`."""
    raw = (token or "").strip()
    if not raw or raw.lower() in _WILDCARD_TOKENS or "/" in raw:
        return []
    # Strip trailing common suffix to find bare chord base
    base = raw
    for suf in ("maj7#11", "maj9", "maj7", "m7b5", "madd9", "add9", "7sus4", "sus4", "sus2", "dim7", "m9", "m7", "m6", "7", "9", "6", "°"):
        if base.endswith(suf) and len(base) > len(suf):
            base = base[: -len(suf)]
            break

    is_minor_roman = base in _ROMAN_LO or base.lstrip("#b") in _ROMAN_LO
    is_minor_letter = base.endswith("m") and not base.endswith("dim")
    is_minor = is_minor_roman or is_minor_letter

    cands: list[tuple[str, str]]
    if is_minor:
        cands = [
            (f"{base}7", "Adds warm minor 7th glow without changing chord function."),
            (f"{base}9", "Adds dreamy 9th upper tension for a lush open color."),
            (f"{base}add9", "Adds crystalline 9th shimmer while keeping triad clarity."),
            (f"{base}6", "Adds Dorian-tinged 6th warmth."),
        ]
    else:
        cands = [
            (f"{base}maj7", "Adds floating major 7th sheen — softens cliché triads."),
            (f"{base}add9", "Adds open 9th sparkle while staying firmly grounded."),
            (f"{base}7", "Adds bluesy/dominant 7th tension pulling forward."),
            (f"{base}sus2", "Removes the 3rd for a weightless, ambiguous open chord."),
            (f"{base}sus4", "Creates suspended 4th anticipation before resolution."),
        ]
    valid: list[tuple[str, str]] = []
    for tok, expl in cands:
        if tok == raw:
            continue
        try:
            pts = parse_chord_symbol(tok, key=key, octave=3, voicing="close")
            if pts:
                valid.append((tok, expl))
        except ValueError:
            continue
    return valid


def suggest_substitutes(
    progression: str,
    slot_index: int,
    *,
    key: str = "C major",
    melody_payload: Mapping[str, Any] | None = None,
    spice: float = 0.5,
    limit: int = 8,
) -> list[ChordSubstitute]:
    """Suggest ranked functional, modal-color, borrowed, and extension substitutes for one slot (`SPEC-081`)."""
    bars = split_progression_bars(progression)
    flat = [tok for b in bars for tok in b]
    if not flat:
        raise ValueError("Progression is empty")
    idx = int(slot_index)
    if not (0 <= idx < len(flat)):
        raise ValueError(f"slot_index {idx} out of range [0, {len(flat) - 1}]")

    timings_k = resolve_progression_slot_timings_with_keys(progression, key=key)
    slot_key = timings_k[idx][4] if 0 <= idx < len(timings_k) else key
    _mpfx, cur_core = _split_mod_prefix(flat[idx])
    cur_tok, _cur_dur = split_chord_duration(cur_core)
    cur_an = analyze_chord_token(cur_tok, key=slot_key, slot_index=idx)
    scale_pcs = scale_pitch_classes(slot_key)
    palette = build_mode_palette(slot_key)
    key = slot_key

    # Optional melody compatibility weighting for this exact slot timing
    mel_weights: dict[int, float] | None = None
    if melody_payload is not None and melody_payload.get("notes"):
        ts = str(melody_payload.get("time_sig") or "4/4")
        bpb = _beats_per_bar_local(ts)
        timings = resolve_progression_slot_timings(progression, time_sig=ts)
        if 0 <= idx < len(timings):
            slot_s, dur_s, _sym, _bi = timings[idx]
            slot_e = slot_s + dur_s
        else:
            slot_s, slot_e = 0.0, bpb
        mel_weights = _melody_slot_pc_weights(
            melody_payload.get("notes") or (),
            slot_start=slot_s,
            slot_end=slot_e,
            beats_per_bar=bpb,
        )

    out: list[ChordSubstitute] = []
    seen: set[str] = {cur_tok}

    def _add(tok: str, cat: str, func: str, tens: float, expl: str) -> None:
        if tok in seen:
            return
        seen.add(tok)
        pts = parse_chord_symbol(tok, key=key, octave=3, voicing="close")
        if not pts:
            return
        cpcs = frozenset(p % 12 for p in pts)
        rpc = pts[0] % 12
        mfit = (
            round(score_chord_against_melody_weights(cpcs, rpc, mel_weights, scale_pcs=scale_pcs), 3)
            if mel_weights
            else None
        )
        out.append(
            ChordSubstitute(
                token=tok,
                sounding_name=resolve_chord_symbol_name(tok, key=key),
                category=cat,
                function=func,
                tension=round(float(tens), 2),
                explanation=expl,
                melody_fit=mfit,
            )
        )

    # 1. Functional substitutes (same harmonic role, different root)
    for c in palette:
        if c.function == cur_an.function and c.root_pc != cur_an.root_pc:
            _add(c.token, "functional", c.function, c.tension, f"Functional substitute ({FUNCTION_LABELS[c.function]}): {c.explanation}")

    # 2. Modal color chords
    for c in palette:
        if c.function == "modal_color" and c.token != cur_tok:
            _add(c.token, "modal_color", c.function, c.tension, c.explanation)

    # 3. Borrowed / modal interchange color
    for c in palette:
        if c.source == "borrowed" and c.token != cur_tok:
            _add(c.token, "borrowed", "borrowed", c.tension, c.explanation)

    # 4. Richer extensions of the same chord
    for ext_tok, ext_expl in _extension_variants(cur_tok, key=key)[:3]:
        _add(ext_tok, "extension", cur_an.function, min(0.95, cur_an.tension + 0.1), ext_expl)

    # Sort: keep balanced variety across categories while honoring melody_fit when provided
    cat_prio = {"functional": 0, "modal_color": 1, "borrowed": 2, "extension": 3}
    if mel_weights:
        out.sort(key=lambda s: (-(s.melody_fit or 0.0), cat_prio.get(s.category, 9), s.token))
    else:
        # Interleave categories so user sees at least 1 of each (functional, modal/borrowed, extension)
        by_cat: dict[str, list[ChordSubstitute]] = {"functional": [], "modal_color": [], "borrowed": [], "extension": []}
        for s in out:
            by_cat.setdefault(s.category, []).append(s)
        interleaved: list[ChordSubstitute] = []
        order = ("functional", "modal_color", "borrowed", "extension")
        max_len = max((len(v) for v in by_cat.values()), default=0)
        for i in range(max_len):
            for k in order:
                if i < len(by_cat[k]):
                    interleaved.append(by_cat[k][i])
        out = interleaved

    return out[: max(1, int(limit))]


def replace_progression_slot(progression: str, slot_index: int, new_token: str) -> str:
    """Replace `slot_index` in `progression` with `new_token`, preserving `@Key` directives & `:beats`."""
    bars = split_progression_bars(progression)
    flat_len = sum(len(b) for b in bars)
    idx = int(slot_index)
    if not (0 <= idx < flat_len):
        raise ValueError(f"slot_index {idx} out of range [0, {flat_len - 1}]")
    tok = (new_token or "").strip()
    if not tok:
        raise ValueError("new_token must not be empty")
    new_mod, new_core = _split_mod_prefix(tok)
    new_sym, new_dur = split_chord_duration(new_core)
    cur = 0
    new_bars: list[list[str]] = []
    for b in bars:
        nb = list(b)
        for j in range(len(nb)):
            if cur == idx:
                old_mod, old_core = _split_mod_prefix(nb[j])
                _old_sym, old_dur = split_chord_duration(old_core)
                final_dur = new_dur if new_dur is not None else old_dur
                final_mod = new_mod if new_mod is not None else old_mod
                body = format_chord_duration(new_sym, final_dur)
                nb[j] = f"{final_mod} {body}" if final_mod else body
            cur += 1
        new_bars.append(nb)
    return join_progression_bars(new_bars)


def set_progression_slot_duration(
    progression: str,
    slot_index: int,
    dur_beats: float,
    *,
    time_sig: str = "4/4",
) -> str:
    """Set the explicit beat duration (`1`, `2`, `3`, `4`, `1.5`, `6`, `8`...) of `slot_index` (`WRK-087`)."""
    bars = split_progression_bars(progression)
    flat_len = sum(len(b) for b in bars)
    idx = int(slot_index)
    if not (0 <= idx < flat_len):
        raise ValueError(f"slot_index {idx} out of range [0, {flat_len - 1}]")
    val = float(dur_beats)
    if not math.isfinite(val) or val <= 0.0 or val > 32.0:
        raise ValueError(f"dur_beats must be in (0, 32], got {dur_beats}")
    bpb = _beats_per_bar_local(time_sig)
    cur = 0
    new_bars: list[list[str]] = []
    for b in bars:
        nb = list(b)
        # Omit `:4` only when a single-chord bar returns to the default 1-bar length
        default_b = bpb if len(nb) == 1 else None
        for j in range(len(nb)):
            if cur == idx:
                old_mod, old_core = _split_mod_prefix(nb[j])
                sym, _old_d = split_chord_duration(old_core)
                body = format_chord_duration(sym, val, default_beats=default_b)
                nb[j] = f"{old_mod} {body}" if old_mod else body
            cur += 1
        new_bars.append(nb)
    return join_progression_bars(new_bars)


def mode_characteristic_summary(key: str = "C major") -> str:
    """Short human-readable summary of the active mode's characteristic color tone(s)."""
    root_pc, mode = parse_key_signature(key)
    ivs = MODAL_CHARACTERISTIC_INTERVALS.get(mode, ())
    if not ivs:
        return ""
    names = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B") if _prefer_flats_for_key(key) else (
        "C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"
    )
    notes_s = "/".join(names[(root_pc + iv) % 12] for iv in ivs)
    desc = _MODAL_COLOR_DESC.get(mode, mode)
    return f"{notes_s} · {desc}"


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
