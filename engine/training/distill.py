"""Pure-Python Finnish singing prompt & 1:1 syllable-to-note melody planner (`WRK-005b`).

Zero heavy ML imports (`torch`/`modal`) so all unit tests run deterministically offline in `< 1 s`.
Generates diverse, singable, Finnish-vowel-length-aware melodies guaranteed to satisfy:
  - **T01**: `[Chorus]` section tag on every sung Finnish prompt.
  - **T04**: Strict `1:1` syllable-to-note alignment (`align_lyrics_to_notes().status == "exact"`).
  - **Exact Stage 5 caption template**: matches `stage5_fi_vocal_xl` training prompts across 8 personas.
"""
from __future__ import annotations

import math
import random
import re
from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence

from engine.finnish import (
    CLOSING_DIPHTHONGS,
    FINNISH_VOWELS,
    OPENING_DIPHTHONGS,
    align_lyrics_to_notes,
    extract_lyric_words,
    syllabify_word,
)
from engine.guide_synth import GuideNote

# ---------------------------------------------------------------------------
# 1. Vocal Personas (Matched to Stage 5 XL Training Caption Distribution)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VocalPersona:
    """One synthetic Finnish singer persona with realistic tessitura and Stage 5 caption."""

    persona_id: str
    gender: str  # "male" | "female"
    voice_type: str
    midi_min: int
    midi_max: int
    caption: str


VOCAL_PERSONAS: tuple[VocalPersona, ...] = (
    VocalPersona(
        persona_id="fi_baritone_pop",
        gender="male",
        voice_type="baritone",
        midi_min=48,
        midi_max=63,
        caption=(
            "solo expressive clear smooth legato baritone male pop singing voice in finnish, "
            "crisp native finnish articulation, clean dry studio acapella vocals only, no instruments"
        ),
    ),
    VocalPersona(
        persona_id="fi_tenor_rock",
        gender="male",
        voice_type="tenor",
        midi_min=55,
        midi_max=70,
        caption=(
            "solo bright expressive tenor male indie pop singing voice in finnish, "
            "crisp native finnish articulation, clean dry studio acapella vocals only, no instruments"
        ),
    ),
    VocalPersona(
        persona_id="fi_bass_folk",
        gender="male",
        voice_type="bass_baritone",
        midi_min=45,
        midi_max=59,
        caption=(
            "solo warm deep resonant bass baritone male ballad singing voice in finnish, "
            "crisp native finnish articulation, clean dry studio acapella vocals only, no instruments"
        ),
    ),
    VocalPersona(
        persona_id="fi_male_soft",
        gender="male",
        voice_type="light_baritone",
        midi_min=50,
        midi_max=65,
        caption=(
            "solo intimate gentle smooth male acoustic singing voice in finnish, "
            "crisp native finnish articulation, clean dry studio acapella vocals only, no instruments"
        ),
    ),
    VocalPersona(
        persona_id="fi_alto_pop",
        gender="female",
        voice_type="alto",
        midi_min=57,
        midi_max=72,
        caption=(
            "solo expressive warm female alto pop singing voice in finnish, "
            "crisp native finnish articulation, clean dry studio acapella vocals only, no instruments"
        ),
    ),
    VocalPersona(
        persona_id="fi_soprano_clear",
        gender="female",
        voice_type="soprano",
        midi_min=62,
        midi_max=77,
        caption=(
            "solo crystal clear bright female soprano pop singing voice in finnish, "
            "crisp native finnish articulation, clean dry studio acapella vocals only, no instruments"
        ),
    ),
    VocalPersona(
        persona_id="fi_mezzo_indie",
        gender="female",
        voice_type="mezzo",
        midi_min=59,
        midi_max=74,
        caption=(
            "solo soulful expressive female mezzo soprano indie singing voice in finnish, "
            "crisp native finnish articulation, clean dry studio acapella vocals only, no instruments"
        ),
    ),
    VocalPersona(
        persona_id="fi_female_ballad",
        gender="female",
        voice_type="lyric_alto",
        midi_min=58,
        midi_max=73,
        caption=(
            "solo lyrical smooth legato female ballad singing voice in finnish, "
            "crisp native finnish articulation, clean dry studio acapella vocals only, no instruments"
        ),
    ),
)

PERSONA_BY_ID: dict[str, VocalPersona] = {p.persona_id: p for p in VOCAL_PERSONAS}

# Musical scales (semitone offsets from root)
_SCALES: dict[str, tuple[int, ...]] = {
    "major": (0, 2, 4, 5, 7, 9, 11),
    "minor": (0, 2, 3, 5, 7, 8, 10),
    "dorian": (0, 2, 3, 5, 7, 9, 10),
    "harmonic_minor": (0, 2, 3, 5, 7, 8, 11),
    "pentatonic_major": (0, 2, 4, 7, 9),
    "pentatonic_minor": (0, 3, 5, 7, 10),
}

_KEY_NAMES: tuple[str, ...] = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")

_CLEAN_SENTENCE_RE = re.compile(r"^[A-Za-zÅÄÖåäö\s,.\-!?]+$")
_NOISY_PUNCT_RE = re.compile(r"(--|\?,|!\,)")
_FOREIGN_LETTER_RE = re.compile(r"[cqwxzå]", re.IGNORECASE)


# ---------------------------------------------------------------------------
# 2. Lyric Selection & Musical Line Formatting
# ---------------------------------------------------------------------------


def _has_long_nucleus(syllable: str) -> bool:
    """Return True if a Finnish syllable contains a long vowel or diphthong (deserves longer note)."""
    low = syllable.lower()
    for i in range(len(low) - 1):
        pair = low[i : i + 2]
        if pair[0] in FINNISH_VOWELS and pair[1] in FINNISH_VOWELS:
            if pair[0] == pair[1] or pair in CLOSING_DIPHTHONGS or pair in OPENING_DIPHTHONGS:
                return True
    return False


def format_finnish_singing_lines(
    raw_text: str,
    *,
    min_syllables: int = 10,
    max_syllables: int = 26,
) -> tuple[str, list[list[str]]] | None:
    """Format a Finnish sentence into 2-4 crisp musical lines (`[Chorus]\\n...`) with 10-26 syllables.

    Returns `(formatted_lyrics, lines_of_words)` or `None` if unsuitable for singing distillation.
    """
    txt = re.sub(r"\s+", " ", str(raw_text or "")).strip()
    if not txt or not _CLEAN_SENTENCE_RE.match(txt):
        return None
    if _NOISY_PUNCT_RE.search(txt) or _FOREIGN_LETTER_RE.search(txt):
        return None
    words = extract_lyric_words(txt)
    if len(words) < 3:
        return None

    # Reject overly long rare acronyms or single-letter noise
    if any(len(w) > 22 for w in words):
        return None

    word_syls = [syllabify_word(w) for w in words]
    if any(len(s) == 0 for s in word_syls):
        return None
    total_syls = sum(len(s) for s in word_syls)
    if total_syls < min_syllables or total_syls > max_syllables:
        return None

    # Split words into balanced 2-line or 3-line musical phrases (5..10 syllables/line)
    target_lines = 2 if total_syls <= 16 else (3 if total_syls <= 22 else 4)
    target_per_line = total_syls / float(target_lines)

    lines: list[list[str]] = []
    cur_words: list[str] = []
    cur_syls = 0
    for w, syls in zip(words, word_syls):
        if cur_words and len(lines) < target_lines - 1 and (cur_syls + len(syls) * 0.5) >= target_per_line:
            lines.append(cur_words)
            cur_words = [w]
            cur_syls = len(syls)
        else:
            cur_words.append(w)
            cur_syls += len(syls)
    if cur_words:
        lines.append(cur_words)

    body = "\n".join(" ".join(lw) for lw in lines)
    return f"[Chorus]\n{body}", lines


# ---------------------------------------------------------------------------
# 3. Deterministic 1:1 Syllable-to-Note Melody Planner
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DistillJobSpec:
    """Complete deterministic specification for one Stage 5 XL Finnish singing distillation clip."""

    job_id: str
    source_clip_id: str
    persona_id: str
    gender: str
    caption: str
    lyrics: str  # always starts with `[Chorus]\n`
    plain_text: str
    bpm: int
    keyscale: str
    scale_name: str
    syllable_count: int
    duration_sec: float
    seed: int
    notes: tuple[dict[str, Any], ...]  # [{start_sec, end_sec, pitch, velocity, syllable, line_idx}]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["notes"] = list(self.notes)
        return d


def _build_scale_pitches(root_pc: int, scale_intervals: tuple[int, ...], midi_min: int, midi_max: int) -> list[int]:
    pitches: list[int] = []
    for m in range(midi_min, midi_max + 1):
        if (m - root_pc) % 12 in scale_intervals:
            pitches.append(m)
    return pitches


def generate_singable_melody(
    lyrics_lines: Sequence[Sequence[str]],
    persona: VocalPersona,
    *,
    seed: int,
    lead_in_sec: float = 0.45,
    tail_sec: float = 0.85,
    max_duration_sec: float = 15.5,
) -> tuple[list[dict[str, Any]], int, str, str, float]:
    """Generate a musical 1:1 syllable-to-note melody inside `persona`'s vocal range.

    Returns `(notes_dicts, bpm, keyscale, scale_name, duration_sec)`.
    """
    rng = random.Random(seed)
    bpm = rng.randint(82, 126)
    sec_per_beat = 60.0 / float(bpm)

    scale_name = rng.choice(list(_SCALES.keys()))
    scale_intervals = _SCALES[scale_name]
    root_pc = rng.randint(0, 11)
    mode_label = "major" if "major" in scale_name else "minor"
    keyscale = f"{_KEY_NAMES[root_pc]} {mode_label}"

    scale_pitches = _build_scale_pitches(root_pc, scale_intervals, persona.midi_min, persona.midi_max)
    if len(scale_pitches) < 5:
        scale_pitches = list(range(persona.midi_min, persona.midi_max + 1))

    # Flatten syllables with structural metadata (line_idx, is_line_end, is_word_start, is_long)
    flat_syls: list[tuple[str, int, bool, bool, bool]] = []
    for line_idx, line_words in enumerate(lyrics_lines):
        line_flat: list[tuple[str, bool]] = []
        for w in line_words:
            syls = syllabify_word(w)
            for s_i, s in enumerate(syls):
                line_flat.append((s, s_i == 0))
        for idx_in_line, (syl, is_w_start) in enumerate(line_flat):
            is_line_end = idx_in_line == len(line_flat) - 1
            flat_syls.append((syl, line_idx, is_line_end, is_w_start, _has_long_nucleus(syl)))

    if not flat_syls:
        raise ValueError("Cannot build melody from empty lyrics_lines")

    # Contour shape guides target scale degree across phrase
    contour = rng.choice(("arch", "rising", "wave", "anthem", "falling"))
    n_tot = len(flat_syls)
    n_p = len(scale_pitches)
    cur_idx = rng.randint(max(0, n_p // 4), min(n_p - 1, (3 * n_p) // 5))

    # Build beat-domain durations first, then scale slightly if needed to keep clip <= max_duration_sec
    raw_events: list[tuple[float, float, int, float, str, int]] = []  # (start_b, dur_b, pitch, vel, syl, line_idx)
    t_beat = 0.0
    for idx, (syl, line_idx, is_line_end, is_w_start, is_long) in enumerate(flat_syls):
        frac = idx / float(max(1, n_tot - 1))
        if contour == "arch":
            target_frac = 0.25 + 0.60 * math.sin(math.pi * frac)
        elif contour == "rising":
            target_frac = 0.20 + 0.65 * frac
        elif contour == "falling":
            target_frac = 0.80 - 0.55 * frac
        elif contour == "wave":
            target_frac = 0.50 + 0.35 * math.sin(2.0 * math.pi * frac)
        else:  # anthem
            target_frac = 0.35 + (0.45 if frac > 0.45 and frac < 0.85 else 0.0)

        target_idx = int(round(target_frac * (n_p - 1)))
        if idx > 0:
            diff = target_idx - cur_idx
            step_roll = rng.random()
            if step_roll < 0.12:
                step = 0  # lyrical repeated pitch
            elif step_roll < 0.78:
                step = 1 if diff > 0 else (-1 if diff < 0 else rng.choice((-1, 1)))
            else:
                step = max(-3, min(3, diff if diff != 0 else rng.choice((-2, 2))))
            cur_idx = max(0, min(n_p - 1, cur_idx + step))

        # Cadential resolution on the final syllable to tonic or 5th
        if idx == n_tot - 1:
            tonics = [i for i, p in enumerate(scale_pitches) if (p - root_pc) % 12 in (0, 7)]
            if tonics:
                cur_idx = min(tonics, key=lambda i: abs(i - cur_idx))

        pitch = scale_pitches[cur_idx]

        # Finnish vowel-length-aware rhythm
        if is_line_end:
            dur_beats = rng.choice((1.5, 2.0)) if is_long else rng.choice((1.0, 1.5))
        elif is_long:
            dur_beats = rng.choice((0.75, 1.0, 1.25))
        elif is_w_start:
            dur_beats = rng.choice((0.5, 0.75, 1.0))
        else:
            dur_beats = rng.choice((0.5, 0.5, 0.75))

        vel = round(rng.uniform(0.80, 0.92) if (is_w_start or is_line_end) else rng.uniform(0.72, 0.85), 3)
        raw_events.append((t_beat, dur_beats, pitch, vel, syl, line_idx))
        t_beat += dur_beats
        if is_line_end and idx < n_tot - 1:
            t_beat += rng.choice((0.5, 0.75, 1.0))  # musical breath rest between lines

    # Convert to seconds; gently speed up only if total exceeds max_duration_sec
    avail_sec = max(2.0, max_duration_sec - lead_in_sec - tail_sec)
    raw_span_sec = t_beat * sec_per_beat
    time_scale = min(1.0, avail_sec / max(1e-6, raw_span_sec))
    eff_sec_per_beat = sec_per_beat * time_scale

    notes: list[dict[str, Any]] = []
    for sb, db, pitch, vel, syl, line_idx in raw_events:
        s0 = lead_in_sec + sb * eff_sec_per_beat
        s1 = s0 + max(0.14, db * eff_sec_per_beat)
        notes.append(
            {
                "start_sec": round(s0, 4),
                "end_sec": round(s1, 4),
                "pitch": int(pitch),
                "velocity": float(vel),
                "syllable": syl,
                "line_idx": int(line_idx),
            }
        )

    duration_sec = round(max(6.0, notes[-1]["end_sec"] + tail_sec), 3)
    return notes, bpm, keyscale, scale_name, duration_sec


def build_distill_job_specs(
    source_records: Sequence[Mapping[str, Any]],
    *,
    count: int = 900,
    seed: int = 505,
    min_syllables: int = 10,
    max_syllables: int = 26,
) -> list[DistillJobSpec]:
    """Deterministically plan `count` balanced Stage 5 XL Finnish singing distillation jobs.

    Cycles evenly across all 8 `VOCAL_PERSONAS` and enforces `T01` (`[Chorus]`) + `T04` (1:1 notes).
    """
    rng = random.Random(seed)
    candidates: list[tuple[str, str, list[list[str]], str]] = []
    seen_texts: set[str] = set()

    for rec in source_records:
        q = rec.get("quality")
        if isinstance(q, Mapping) and not q.get("ok", True):
            continue
        raw_text = str(rec.get("text", "")).strip()
        low = raw_text.lower()
        if not raw_text or low in seen_texts:
            continue
        formatted = format_finnish_singing_lines(
            raw_text, min_syllables=min_syllables, max_syllables=max_syllables
        )
        if formatted is None:
            continue
        lyrics, lines = formatted
        seen_texts.add(low)
        candidates.append((str(rec.get("id", f"src_{len(candidates):05d}")), lyrics, lines, raw_text))

    rng.shuffle(candidates)
    if not candidates:
        return []

    jobs: list[DistillJobSpec] = []
    for idx in range(min(count, len(candidates))):
        src_id, lyrics, lines, plain_text = candidates[idx]
        persona = VOCAL_PERSONAS[idx % len(VOCAL_PERSONAS)]
        job_seed = seed * 1000 + idx + 1
        notes, bpm, keyscale, scale_name, dur_sec = generate_singable_melody(lines, persona, seed=job_seed)

        # Enforce T04 strictly before any GPU time is spent
        guide_notes = [GuideNote(n["start_sec"], n["end_sec"], n["pitch"], n["velocity"]) for n in notes]
        rep = align_lyrics_to_notes(lyrics, guide_notes)
        if rep.status != "exact":
            raise AssertionError(f"Expected exact 1:1 syllable-note alignment for {src_id}, got {rep.status}")

        jobs.append(
            DistillJobSpec(
                job_id=f"distill_{idx:05d}_{persona.persona_id}",
                source_clip_id=src_id,
                persona_id=persona.persona_id,
                gender=persona.gender,
                caption=persona.caption,
                lyrics=lyrics,
                plain_text=plain_text,
                bpm=bpm,
                keyscale=keyscale,
                scale_name=scale_name,
                syllable_count=rep.syllable_count,
                duration_sec=dur_sec,
                seed=job_seed,
                notes=tuple(notes),
            )
        )
    return jobs


# ---------------------------------------------------------------------------
# 4. Non-Destructive Distillation Quality Tiers & Pitch Fidelity Against FCPE
# ---------------------------------------------------------------------------


def measure_fcpe_note_fidelity(
    notes: Sequence[Mapping[str, Any]],
    f0_hz: Sequence[float],
    *,
    hop_sec: float = 0.010,
) -> dict[str, float]:
    """Compare 100 Hz `torchfcpe` F0 directly against guide MIDI notes (octave-folded & exact)."""
    if not notes or not f0_hz:
        return {
            "fcpe_voiced_note_frames": 0.0,
            "fcpe_within_1st": 0.0,
            "fcpe_oct_fold": 0.0,
            "fcpe_median_cents_err": 999.0,
            "f0_range_semitones": 0.0,
        }

    voiced_midis = [69.0 + 12.0 * math.log2(float(f) / 440.0) for f in f0_hz if math.isfinite(float(f)) and float(f) > 45.0]
    f0_range_st = (max(voiced_midis) - min(voiced_midis)) if len(voiced_midis) >= 5 else 0.0

    raw_errs: list[float] = []
    fold_errs: list[float] = []
    n_f = len(f0_hz)
    for note in notes:
        i0 = max(0, int(round(float(note["start_sec"]) / hop_sec)))
        i1 = min(n_f, int(round(float(note["end_sec"]) / hop_sec)))
        target_midi = float(note["pitch"])
        for i in range(i0, i1):
            hz = float(f0_hz[i])
            if not math.isfinite(hz) or hz <= 45.0:
                continue
            pred_midi = 69.0 + 12.0 * math.log2(hz / 440.0)
            cents = abs(pred_midi - target_midi) * 100.0
            c_mod = cents % 1200.0
            c_fold = min(c_mod, 1200.0 - c_mod)
            raw_errs.append(cents)
            fold_errs.append(c_fold)

    if len(raw_errs) < 10:
        return {
            "fcpe_voiced_note_frames": float(len(raw_errs)),
            "fcpe_within_1st": 0.0,
            "fcpe_oct_fold": 0.0,
            "fcpe_median_cents_err": 999.0,
            "f0_range_semitones": round(f0_range_st, 2),
        }

    sorted_raw = sorted(raw_errs)
    med = sorted_raw[len(sorted_raw) // 2]
    return {
        "fcpe_voiced_note_frames": float(len(raw_errs)),
        "fcpe_within_1st": round(sum(1 for c in raw_errs if c < 100.0) / float(len(raw_errs)), 4),
        "fcpe_oct_fold": round(sum(1 for c in fold_errs if c < 100.0) / float(len(fold_errs)), 4),
        "fcpe_median_cents_err": round(med, 2),
        "f0_range_semitones": round(f0_range_st, 2),
    }


def compute_finnish_cer_nospace(reference: str, hypothesis: str) -> float:
    """Compute Finnish CER ignoring only space differences (handles compound-word splits like `puolen päivän`)."""
    from engine.eval import normalize_finnish_text

    ref = normalize_finnish_text(reference).replace(" ", "")
    hyp = normalize_finnish_text(hypothesis).replace(" ", "")
    if not ref:
        return 0.0 if not hyp else 1.0
    n, m = len(ref), len(hyp)
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        rc = ref[i - 1]
        cur = [i] + [0] * m
        for j in range(1, m + 1):
            cost = 0 if rc == hyp[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return round(float(prev[m]) / float(n), 4)


def classify_distill_tier(
    *,
    cer: float,
    oct_fold: float,
    align_ok: bool,
    voiced_ratio: float,
    f0_range_semitones: float,
) -> tuple[str, tuple[str, ...]]:
    """Classify a distilled singing clip into `strict_gold` | `gold` | `silver` | `reject`.

    - `strict_gold`: `CER <= 0.02`, `oct_fold >= 0.90`, `align_ok`, `voiced_ratio >= 0.30`, `f0_range >= 2.5 st`
    - `gold`:        `CER <= 0.03`, `oct_fold >= 0.75`, `align_ok`, `voiced_ratio >= 0.25`, `f0_range >= 2.0 st`
    - `silver`:      `CER <= 0.06`, `oct_fold >= 0.50`, `align_ok`, `voiced_ratio >= 0.20`, `f0_range >= 1.5 st`
    - `reject`:      anything below `silver` (still kept in manifest metadata with `reject_reasons`)
    """
    reasons: list[str] = []
    if not align_ok:
        reasons.append("align_failed")
    if voiced_ratio < 0.20:
        reasons.append("low_voiced_ratio")
    if f0_range_semitones < 1.5:
        reasons.append("monotone_or_spoken")
    if cer > 0.06:
        reasons.append("high_cer")
    if oct_fold < 0.50:
        reasons.append("low_pitch_fidelity")

    if reasons:
        return "reject", tuple(reasons)
    if cer <= 0.02 and oct_fold >= 0.90 and voiced_ratio >= 0.30 and f0_range_semitones >= 2.5:
        return "strict_gold", ()
    if cer <= 0.03 and oct_fold >= 0.75 and voiced_ratio >= 0.25 and f0_range_semitones >= 2.0:
        return "gold", ()
    return "silver", ()
