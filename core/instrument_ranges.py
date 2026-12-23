"""Pure-stdlib instrument pitch ranges & bowed-string playability solver.

Zero third-party, UI, or GPU/ML imports (enforced by `G06-core-boundary`).

Provides:
- Physical & comfortable MIDI pitch registers for Super Studio instruments.
- Non-blocking note-range and polyphony checks for Piano Roll guidance.
- Exact 4-string bowed-instrument (Violin, Viola, Cello) double-stop / triple-stop /
  quadruple-stop playability solver using injective string assignment, bridge-curvature
  contiguity, open-string zero-finger freedom, and logarithmic equal-temperament
  fingerboard geometry: ``pos_mm(f) = L * (1 - 2^(-f / 12))``.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import permutations
from typing import Any, Mapping, Sequence

_NOTE_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")


def pitch_label(pitch: int) -> str:
    """Return compact pitch name like ``G3`` or ``E6`` (MIDI 60 == ``C4``)."""
    p = int(pitch)
    return f"{_NOTE_NAMES[p % 12]}{(p // 12) - 1}"


@dataclass(frozen=True)
class InstrumentRangeSpec:
    """Physical and comfortable register + playability limits for an instrument."""

    key: str
    label: str
    min_pitch: int
    max_pitch: int
    comfort_min: int
    comfort_max: int
    max_polyphony: int = 8
    # Bowed-string physics (empty for non-bowed instruments)
    bowed_strings: tuple[int, ...] = ()
    string_names: tuple[str, ...] = ()
    scale_length_mm: float = 0.0
    comfort_stretch_mm: float = 0.0
    max_stretch_mm: float = 0.0
    max_semitones_per_string: int = 24

    @property
    def is_bowed_string(self) -> bool:
        return bool(self.bowed_strings)

    def range_text(self) -> str:
        """Concise human-readable register string like ``G3–E6``."""
        return f"{pitch_label(self.min_pitch)}–{pitch_label(self.comfort_max)}"


INSTRUMENT_RANGES: dict[str, InstrumentRangeSpec] = {
    "violin": InstrumentRangeSpec(
        key="violin",
        label="Violin",
        min_pitch=55,        # G3 (open G string)
        max_pitch=100,       # E7 (extreme harmonic/fingerboard ceiling)
        comfort_min=55,      # G3
        comfort_max=88,      # E6 (standard orchestral/solo upper register)
        max_polyphony=4,
        bowed_strings=(55, 62, 69, 76),   # G3, D4, A4, E5
        string_names=("G", "D", "A", "E"),
        scale_length_mm=328.0,            # 4/4 full-size violin vibrating string length
        comfort_stretch_mm=96.0,          # comfortable 1st–4th finger span (~octave in 1st pos)
        max_stretch_mm=115.0,             # anatomical max stretch (~minor 10th in 1st pos)
        max_semitones_per_string=24,
    ),
    "viola": InstrumentRangeSpec(
        key="viola",
        label="Viola",
        min_pitch=48,        # C3
        max_pitch=88,        # E6
        comfort_min=48,      # C3
        comfort_max=81,      # A5
        max_polyphony=4,
        bowed_strings=(48, 55, 62, 69),   # C3, G3, D4, A4
        string_names=("C", "G", "D", "A"),
        scale_length_mm=375.0,
        comfort_stretch_mm=105.0,
        max_stretch_mm=126.0,
        max_semitones_per_string=24,
    ),
    "cello": InstrumentRangeSpec(
        key="cello",
        label="Cello",
        min_pitch=36,        # C2
        max_pitch=76,        # E5
        comfort_min=36,      # C2
        comfort_max=69,      # A4
        max_polyphony=4,
        bowed_strings=(36, 43, 50, 57),   # C2, G2, D3, A3
        string_names=("C", "G", "D", "A"),
        scale_length_mm=690.0,
        comfort_stretch_mm=135.0,
        max_stretch_mm=165.0,
        max_semitones_per_string=24,
    ),
    "double_bass": InstrumentRangeSpec(
        key="double_bass",
        label="Contrabass",
        min_pitch=28,        # E1
        max_pitch=67,        # G4
        comfort_min=28,      # E1
        comfort_max=60,      # C4
        max_polyphony=2,
    ),
    "strings": InstrumentRangeSpec(
        key="strings",
        label="Strings",
        min_pitch=36,        # C2 (ensemble cello low)
        max_pitch=96,        # C7
        comfort_min=43,      # G2
        comfort_max=88,      # E6
        max_polyphony=10,
    ),
    "bass": InstrumentRangeSpec(
        key="bass",
        label="Bass",
        min_pitch=28,        # E1 (4-string bass low E)
        max_pitch=67,        # G4
        comfort_min=28,      # E1
        comfort_max=60,      # C4
        max_polyphony=4,
    ),
    "guitar": InstrumentRangeSpec(
        key="guitar",
        label="Guitar",
        min_pitch=40,        # E2
        max_pitch=88,        # E6
        comfort_min=40,      # E2
        comfort_max=81,      # A5
        max_polyphony=6,
    ),
    "flute": InstrumentRangeSpec(
        key="flute",
        label="Flute",
        min_pitch=60,        # C4
        max_pitch=96,        # C7
        comfort_min=62,      # D4
        comfort_max=91,      # G6
        max_polyphony=1,
    ),
    "woodwind": InstrumentRangeSpec(
        key="woodwind",
        label="Wind",
        min_pitch=55,        # G3 (clar/reed/blown pipe practical low)
        max_pitch=96,        # C7
        comfort_min=60,      # C4
        comfort_max=88,      # E6
        max_polyphony=1,
    ),
    "brass": InstrumentRangeSpec(
        key="brass",
        label="Brass",
        min_pitch=52,        # E3 (trumpet concert low E3 / horn overlap)
        max_pitch=84,        # C6
        comfort_min=55,      # G3
        comfort_max=79,      # G5
        max_polyphony=1,
    ),
    "marimba": InstrumentRangeSpec(
        key="marimba",
        label="Marimba",
        min_pitch=48,        # C3 (4.3-octave concert marimba)
        max_pitch=96,        # C7
        comfort_min=48,      # C3
        comfort_max=91,      # G6
        max_polyphony=4,
    ),
    "bell": InstrumentRangeSpec(
        key="bell",
        label="Bell",
        min_pitch=48,        # C3
        max_pitch=96,        # C7
        comfort_min=52,      # E3
        comfort_max=88,      # E6
        max_polyphony=6,
    ),
    "epiano": InstrumentRangeSpec(
        key="epiano",
        label="E.Piano",
        min_pitch=28,        # E1 (73/88-key Rhodes)
        max_pitch=100,       # E7
        comfort_min=33,      # A1
        comfort_max=96,      # C7
        max_polyphony=8,
    ),
    "piano": InstrumentRangeSpec(
        key="piano",
        label="Piano",
        min_pitch=21,        # A0 (88-key grand piano)
        max_pitch=108,       # C8
        comfort_min=21,      # A0
        comfort_max=108,     # C8
        max_polyphony=10,
    ),
    "organ": InstrumentRangeSpec(
        key="organ",
        label="Organ",
        min_pitch=36,        # C2
        max_pitch=96,        # C7
        comfort_min=36,      # C2
        comfort_max=96,      # C7
        max_polyphony=10,
    ),
    "synth_pad": InstrumentRangeSpec(
        key="synth_pad",
        label="Synth",
        min_pitch=24,        # C1
        max_pitch=96,        # C7
        comfort_min=36,      # C2
        comfort_max=84,      # C6
        max_polyphony=8,
    ),
    "vocal": InstrumentRangeSpec(
        key="vocal",
        label="Vocal",
        min_pitch=48,        # C3 (baritone floor)
        max_pitch=84,        # C6 (soprano ceiling)
        comfort_min=55,      # G3
        comfort_max=79,      # G5
        max_polyphony=1,
    ),
}

# Ordered token match rules (more specific instruments before broad categories)
_TOKEN_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("violin", ("violin", "viulu", "fiddle", "gestate_violin")),
    ("viola", ("viola", "alttoviulu")),
    ("cello", ("cello", "sello", "violoncello")),
    ("double_bass", ("contrabass", "double_bass", "double bass", "kontrabasso", "upright")),
    ("flute", ("flute", "huilu", "piccolo")),
    ("woodwind", ("windpipe", "woodwind", "clarinet", "klarinetti", "oboe", "bassoon", "fagotti", "sax", "reed", "pipe", "puhallin")),
    ("brass", ("brass", "trumpet", "trumpetti", "trombone", "pasuuna", "horn", "torvi", "tuba", "vaski")),
    ("marimba", ("marimba", "xylophone", "ksylofoni", "glockenspiel", "vibraphone", "modal_bar")),
    ("bell", ("bronze_bell", "bell", "gamelan", "kello", "chime")),
    ("epiano", ("epiano", "e_piano", "rhodes", "wurlitzer", "electric piano", "sähköpiano")),
    ("piano", ("piano", "keys", "grand", "flyygeli")),
    ("organ", ("organ", "hammond", "urku", "urut")),
    ("guitar", ("guitar", "kitara", "bottleneck", "acoustic_guitar", "plucked", "kantele")),
    ("bass", ("bass", "basso", "sub")),
    ("strings", ("strings", "string", "jouset", "jousi")),
    ("synth_pad", ("polysaw", "stereopad", "pad", "synth", "lead", "arp")),
)

_PERCUSSION_TOKENS = (
    "drum", "cymbal", "membrane", "triangle", "timpani", "perc", "kit", "snare", "kick", "hihat",
)


def resolve_instrument_range(
    voice_payload: Mapping[str, Any] | None,
    *,
    voice_label: str = "",
    has_drum_map: bool = False,
) -> InstrumentRangeSpec | None:
    """Resolve a Voice node payload into an `InstrumentRangeSpec` (or None for drums/unknown)."""
    if has_drum_map or voice_payload is None:
        return None
    role = str(voice_payload.get("role", "")).strip().lower()
    mref = str(voice_payload.get("model_ref", "")).strip().lower()
    vname = str(voice_payload.get("name", "")).strip().lower()
    prompt = str(voice_payload.get("prompt", "") or voice_payload.get("style_prompt", "")).strip().lower()
    dparams = voice_payload.get("default_params") or {}
    inst = str(dparams.get("instrument", "")).strip().lower() if isinstance(dparams, Mapping) else ""
    lbl = str(voice_label or "").strip().lower()

    # Check percussion first (pitched register shading does not apply to unpitched kits/plates)
    primary_blob = " ".join(s for s in (mref, inst, vname, lbl) if s)
    if any(tok in primary_blob for tok in _PERCUSSION_TOKENS):
        return None

    # Direct instrument/model match before role fallback
    for key, tokens in _TOKEN_RULES:
        if any(tok in primary_blob for tok in tokens):
            return INSTRUMENT_RANGES[key]

    if role == "vocal" or any(tok in primary_blob for tok in ("vocal", "laulu", "singer", "voice")):
        return INSTRUMENT_RANGES["vocal"]

    # Fallback: check descriptive prompt text
    if prompt:
        if any(tok in prompt for tok in _PERCUSSION_TOKENS):
            return None
        for key, tokens in _TOKEN_RULES:
            if any(tok in prompt for tok in tokens):
                return INSTRUMENT_RANGES[key]

    return None


@dataclass(frozen=True)
class ChordPlayabilityResult:
    """Result of checking a simultaneous set of pitches on a bowed string instrument."""

    status: str  # "ok" | "warn" | "impossible"
    reason: str
    assignment: tuple[tuple[int, int], ...] = ()  # ((string_idx, pitch), ...)
    stretch_mm: float = 0.0


def _fingerboard_pos_mm(semitones: int, scale_length_mm: float) -> float:
    """Distance from nut (mm) along a vibrating string of length `scale_length_mm`."""
    if semitones <= 0:
        return 0.0
    return scale_length_mm * (1.0 - (2.0 ** (-float(semitones) / 12.0)))


def check_bowed_string_chord(
    pitches: Sequence[int],
    spec: InstrumentRangeSpec,
) -> ChordPlayabilityResult:
    """Check whether simultaneous `pitches` are physically playable on a bowed string instrument.

    Algorithm (exact combinatorial search over the 4 strings):
    1. Reject chords with more unique pitches than physical strings (`> 4`).
    2. Reject any pitch below the lowest open string or above `spec.max_pitch`.
    3. Enumerate all injective assignments mapping each unique pitch to a distinct string `s`
       where ``0 <= pitch - open[s] <= spec.max_semitones_per_string``.
       - If no injective assignment exists, diagnose the bottleneck (e.g. two notes forced onto
         the same G string because both are below D4).
    4. Filter by **bow-bridge contiguity**: because the bridge is curved, the assigned strings
       MUST form a contiguous block (no skipped middle string; e.g. 2-note stops must be on
       adjacent strings, 3-note stops on G-D-A or D-A-E).
    5. Compute exact **left-hand fingerboard span** across all *stopped* notes (`semitones > 0`;
       open strings require 0 fingers and do not constrain the hand!):
       ``stretch_mm = max(pos_mm) - min(pos_mm)`` using equal-temperament logarithmic geometry
       ``pos_mm(f) = L * (1 - 2^(-f/12))``.
    6. Select the lowest-effort valid assignment:
       - ``stretch_mm > max_stretch_mm`` → ``impossible``
       - 3-note or 4-note chord (playable fingering on contiguous strings) → ``warn``
         (curved bridge requires rolling/arpeggiating the chord)
       - 2-note double stop with ``comfort_stretch_mm < stretch_mm <= max_stretch_mm`` → ``warn``
       - 2-note double stop with ``stretch_mm <= comfort_stretch_mm`` → ``ok``
    """
    unique = tuple(sorted({int(p) for p in pitches}))
    n_notes = len(unique)
    strings = spec.bowed_strings
    s_names = spec.string_names or tuple(f"S{i + 1}" for i in range(len(strings)))
    if not strings or n_notes <= 1:
        return ChordPlayabilityResult("ok", "")

    if n_notes > len(strings):
        return ChordPlayabilityResult(
            "impossible",
            f"{n_notes} notes on {len(strings)}-string {spec.label.lower()}",
        )

    for p in unique:
        if p < spec.min_pitch:
            return ChordPlayabilityResult("impossible", f"{pitch_label(p)} below {pitch_label(spec.min_pitch)}")
        if p > spec.max_pitch:
            return ChordPlayabilityResult("impossible", f"{pitch_label(p)} above {pitch_label(spec.max_pitch)}")

    # Enumerate all injective string assignments
    valid_injective: list[tuple[tuple[tuple[int, int], ...], bool, float, int]] = []
    # Tuple fields: (assignment_sorted_by_string, is_contiguous, stretch_mm, crossing_penalty)
    max_semi = spec.max_semitones_per_string
    L = spec.scale_length_mm or 328.0

    for perm in permutations(range(len(strings)), n_notes):
        ok_semi = True
        stopped_positions: list[float] = []
        pairs: list[tuple[int, int]] = []
        for p, s_idx in zip(unique, perm):
            semi = p - strings[s_idx]
            if semi < 0 or semi > max_semi:
                ok_semi = False
                break
            pairs.append((s_idx, p))
            if semi > 0:
                stopped_positions.append(_fingerboard_pos_mm(semi, L))
        if not ok_semi:
            continue
        pairs.sort(key=lambda pair: pair[0])
        s_indices = [pair[0] for pair in pairs]
        is_contiguous = (max(s_indices) - min(s_indices)) == (n_notes - 1)
        stretch = (max(stopped_positions) - min(stopped_positions)) if len(stopped_positions) >= 2 else 0.0
        # Prefer natural pitch ordering (lower pitch on lower string) as tie-breaker
        crossings = sum(1 for i in range(len(pairs) - 1) if pairs[i][1] > pairs[i + 1][1])
        valid_injective.append((tuple(pairs), is_contiguous, stretch, crossings))

    if not valid_injective:
        # Diagnose the exact bottleneck: e.g. multiple notes forced onto the lowest string
        low_cap = strings[1] if len(strings) >= 2 else spec.max_pitch + 1
        on_low = [p for p in unique if p < low_cap]
        if len(on_low) >= 2:
            if len(unique) == 2:
                return ChordPlayabilityResult(
                    "impossible",
                    f"both on {s_names[0]} string",
                )
            return ChordPlayabilityResult(
                "impossible",
                f"{pitch_label(on_low[0])}+{pitch_label(on_low[1])} both on {s_names[0]} string",
            )
        return ChordPlayabilityResult("impossible", "cannot assign notes to distinct strings")

    contiguous = [item for item in valid_injective if item[1]]
    if not contiguous:
        # All injective assignments skip a middle string -> bow cannot sound them cleanly
        best_non_adj = min(valid_injective, key=lambda x: (x[2], x[3]))
        used = [pair[0] for pair in best_non_adj[0]]
        skipped = [s_names[i] for i in range(min(used), max(used) + 1) if i not in used]
        skip_txt = "/".join(skipped)
        return ChordPlayabilityResult(
            "impossible",
            f"non-adjacent strings (skips {skip_txt})",
            assignment=best_non_adj[0],
            stretch_mm=best_non_adj[2],
        )

    best = min(contiguous, key=lambda x: (x[2], x[3]))
    best_assign, _, best_stretch, _ = best
    str_combo = "·".join(s_names[s] for s, _ in best_assign)

    if spec.max_stretch_mm > 0.0 and best_stretch > spec.max_stretch_mm:
        return ChordPlayabilityResult(
            "impossible",
            f"stretch {best_stretch:.0f}mm > {spec.max_stretch_mm:.0f}mm max",
            assignment=best_assign,
            stretch_mm=best_stretch,
        )

    if n_notes >= 3:
        if spec.comfort_stretch_mm > 0.0 and best_stretch > spec.comfort_stretch_mm:
            return ChordPlayabilityResult(
                "warn",
                f"rolled {n_notes}-stop ({str_combo}, wide {best_stretch:.0f}mm)",
                assignment=best_assign,
                stretch_mm=best_stretch,
            )
        return ChordPlayabilityResult(
            "warn",
            f"rolled {n_notes}-stop ({str_combo}, arpeggiate on bridge)",
            assignment=best_assign,
            stretch_mm=best_stretch,
        )

    if spec.comfort_stretch_mm > 0.0 and best_stretch > spec.comfort_stretch_mm:
        return ChordPlayabilityResult(
            "warn",
            f"wide {best_stretch:.0f}mm stretch ({str_combo})",
            assignment=best_assign,
            stretch_mm=best_stretch,
        )

    return ChordPlayabilityResult("ok", "", assignment=best_assign, stretch_mm=best_stretch)


@dataclass(frozen=True)
class PlayabilityIssue:
    """Single non-blocking realism diagnostic for a note or simultaneous chord."""

    severity: str  # "impossible" | "warn"
    kind: str      # "range_low" | "range_high" | "range_extreme" | "bowed_chord" | "polyphony"
    note_indices: tuple[int, ...]
    message: str


@dataclass(frozen=True)
class PlayabilityReport:
    """Aggregated non-blocking playability analysis for a Phrase + InstrumentRangeSpec."""

    spec: InstrumentRangeSpec
    issues: tuple[PlayabilityIssue, ...]
    note_severity: Mapping[int, str]   # note_idx -> "impossible" | "warn"
    note_reason: Mapping[int, str]     # note_idx -> concise human-readable reason
    impossible_count: int
    warn_count: int
    summary: str


_SEV_RANK = {"ok": 0, "warn": 1, "impossible": 2}
_OVERLAP_EPS_BEATS = 0.05  # Ignore tiny <= 1/20 beat legato touches


def analyze_phrase_playability(
    notes: Sequence[Mapping[str, Any]],
    spec: InstrumentRangeSpec | None,
) -> PlayabilityReport | None:
    """Analyze every note and overlapping chord in `notes` against `spec`.

    Pure, deterministic, non-blocking: returns diagnostics for UI overlays without
    mutating or rejecting notes.
    """
    if spec is None:
        return None

    issues: list[PlayabilityIssue] = []
    note_sev: dict[int, str] = {}
    note_msg: dict[int, str] = {}

    def _record(idxs: Sequence[int], severity: str, kind: str, message: str) -> None:
        issues.append(PlayabilityIssue(severity, kind, tuple(idxs), message))
        new_r = _SEV_RANK.get(severity, 0)
        for ni in idxs:
            cur_r = _SEV_RANK.get(note_sev.get(ni, "ok"), 0)
            if new_r > cur_r:
                note_sev[ni] = severity
                note_msg[ni] = message

    # 1. Per-note physical & comfortable pitch register checks
    spans: list[tuple[float, float, int, int]] = []  # (start, end, pitch, orig_idx)
    for idx, nt in enumerate(notes):
        pitch = int(nt.get("pitch", 60))
        start = float(nt.get("start_beat", 0.0))
        dur = float(nt.get("duration_beats", nt.get("dur_beats", 0.5)) or 0.5)
        end = start + max(0.01, dur)
        spans.append((start, end, pitch, idx))

        if pitch < spec.min_pitch:
            _record(
                (idx,),
                "impossible",
                "range_low",
                f"{pitch_label(pitch)} below {pitch_label(spec.min_pitch)}",
            )
        elif pitch > spec.max_pitch:
            _record(
                (idx,),
                "impossible",
                "range_high",
                f"{pitch_label(pitch)} above {pitch_label(spec.max_pitch)}",
            )
        elif pitch < spec.comfort_min:
            _record(
                (idx,),
                "warn",
                "range_extreme",
                f"{pitch_label(pitch)} low extreme (< {pitch_label(spec.comfort_min)})",
            )
        elif pitch > spec.comfort_max:
            _record(
                (idx,),
                "warn",
                "range_extreme",
                f"{pitch_label(pitch)} high register (> {pitch_label(spec.comfort_max)})",
            )

    # 2. Simultaneous-overlap sweep (ignoring tiny <= 0.05 beat legato touches)
    if len(spans) >= 2:
        boundaries = sorted({t for s, e, _, _ in spans for t in (s, e)})
        seen_groups: set[tuple[int, ...]] = set()
        for b0, b1 in zip(boundaries, boundaries[1:]):
            if (b1 - b0) <= _OVERLAP_EPS_BEATS:
                continue
            mid = 0.5 * (b0 + b1)
            active = [(p, idx) for s, e, p, idx in spans if s <= mid < e]
            if len(active) < 2:
                continue
            grp_idxs = tuple(sorted(idx for _, idx in active))
            if grp_idxs in seen_groups:
                continue
            seen_groups.add(grp_idxs)
            active_pitches = [p for p, _ in active]
            unique_pitches = sorted(set(active_pitches))
            if len(unique_pitches) < 2:
                continue

            if spec.is_bowed_string:
                res = check_bowed_string_chord(unique_pitches, spec)
                if res.status in ("impossible", "warn"):
                    chord_lbl = "+".join(pitch_label(p) for p in unique_pitches[:4])
                    if len(unique_pitches) > 4:
                        chord_lbl += "+…"
                    _record(grp_idxs, res.status, "bowed_chord", f"{chord_lbl}: {res.reason}")
            elif len(unique_pitches) > spec.max_polyphony:
                sev = "warn" if spec.max_polyphony == 1 else "impossible"
                msg = (
                    f"monophonic ({len(unique_pitches)} notes overlap)"
                    if spec.max_polyphony == 1
                    else f"{len(unique_pitches)} notes > {spec.max_polyphony}-voice limit"
                )
                _record(grp_idxs, sev, "polyphony", msg)

    imp_n = sum(1 for s in note_sev.values() if s == "impossible")
    warn_n = sum(1 for s in note_sev.values() if s == "warn")

    if imp_n > 0:
        first_imp = next(i for i in issues if i.severity == "impossible")
        extra = f" (+{imp_n - 1})" if imp_n > 1 else ""
        summary = f"! {spec.label}: {first_imp.message}{extra}"
    elif warn_n > 0:
        first_warn = next(i for i in issues if i.severity == "warn")
        summary = f"~ {spec.label}: {first_warn.message}"
    else:
        summary = f"✓ {spec.label} {spec.range_text()}"

    return PlayabilityReport(
        spec=spec,
        issues=tuple(issues),
        note_severity=note_sev,
        note_reason=note_msg,
        impossible_count=imp_n,
        warn_count=warn_n,
        summary=summary,
    )
