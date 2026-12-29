"""Pure-stdlib Pre-Flight Finnish SVS Vocal Clarity & Intelligibility Diagnostics (`WRK-099`).

Strictly headless (`G06-core-boundary` clean — stdlib + `core.*` only).

Thresholds are empirically calibrated from the 26-clip controlled A/B sweep on `finnish_svs_v3`
and *Vanha laulu* (documented in `docs/learning/14-neuro-vokaalit-ja-selkea-laulu.md`):
  - `< 145 ms/syllable` (`> 6.9 syl/s`) -> consonants collapse into mush/gibberish (`error`)
  - `145..210 ms/syllable` -> rushed articulation (`warn`)
  - `250..900 ms/syllable` -> crisp sweet spot
  - Pitch above voice timbre sweet spot (especially `> F4` with null/baritone timbre) -> strained/slurred (`warn`)
  - Phrase `> 14.0 s` or trailing silence `> 2.5 s` -> `+10 dB` tail breath/room noise (`warn`)
  - `guidance_scale > 3.2` (with timbre ref) -> metallic sibilants (`warn`)
  - `expression_mode="flow"` on fast (`< 240 ms`) or high (`> G4`) lines -> pitch swoop (`warn`)
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping, Sequence

from .tuning import midi_to_note_name

FAST_ERROR_MS = 145.0
FAST_WARN_MS = 210.0
LONG_PHRASE_WARN_SEC = 14.0
LONG_TAIL_WARN_SEC = 2.5
HIGH_CFG_WARN = 3.2
LONG_BREATHLESS_SEC = 5.5

_VOICE_PROFILES: tuple[tuple[tuple[str, ...], str, int, int], ...] = (
    (("soprano", "sopraano"), "Soprano", 60, 76),
    (("alto", "altto", "mezzo", "female", "ballad", "nainen"), "Alto/Mezzo", 55, 71),
    (("tenor", "tenori"), "Tenor", 52, 67),
    (("bass", "basso"), "Bass", 43, 60),
    (("baritone", "baritoni", "male", "mies", "henri"), "Baritone", 48, 64),
)


@dataclass(frozen=True)
class VocalClarityIssue:
    code: str
    severity: str  # "error" | "warn" | "info"
    message: str


@dataclass(frozen=True)
class VocalClarityReport:
    status: str  # "crisp" | "warn" | "risk"
    voice_profile: str
    sweet_min_midi: int
    sweet_max_midi: int
    min_note_ms: float
    median_note_ms: float
    duration_sec: float
    trailing_silence_sec: float
    issues: tuple[VocalClarityIssue, ...]
    summary: str

    @property
    def warning_messages(self) -> tuple[str, ...]:
        return tuple(it.message for it in self.issues if it.severity in ("error", "warn"))


def _f(val: Any, default: float = 0.0) -> float:
    try:
        return float(Decimal(str(val)))
    except Exception:
        return float(default)


def infer_svs_voice_profile(
    timbre_ref_path: str | None = None,
    voice_name: str = "",
) -> tuple[str, int, int]:
    """Infer `(profile_label, sweet_min_midi, sweet_max_midi)` from timbre reference path or voice name."""
    haystack = f"{timbre_ref_path or ''} {voice_name or ''}".strip().lower()
    if haystack:
        for tokens, label, lo, hi in _VOICE_PROFILES:
            if any(tok in haystack for tok in tokens):
                return label, lo, hi
    # Null timbre (`ref=None`) defaults to the model's centered mixed-baritone/low-alto sweet spot (`C3..F4`)
    return "Default", 48, 65


def analyze_vocal_clarity(
    notes: Sequence[Mapping[str, Any]],
    *,
    syllable_count: int,
    bpm: float,
    length_bars: float,
    beats_per_bar: float = 4.0,
    timbre_ref_path: str | None = None,
    voice_name: str = "",
    params: Mapping[str, Any] | None = None,
) -> VocalClarityReport:
    """Run pre-flight `finnish_svs` intelligibility & register checks before GPU rendering."""
    eff_bpm = max(30.0, float(bpm))
    spb = 60.0 / eff_bpm
    bpb = max(0.25, float(beats_per_bar))
    dur_sec = max(0.25, float(length_bars) * bpb * spb)
    profile, sweet_lo, sweet_hi = infer_svs_voice_profile(timbre_ref_path, voice_name)

    parsed: list[tuple[float, float, int]] = []
    for nt in notes or ():
        if not isinstance(nt, Mapping) or "pitch" not in nt:
            continue
        p = max(0, min(127, int(nt["pitch"])))
        if "start_sec" in nt and "end_sec" in nt:
            s0 = max(0.0, _f(nt["start_sec"], 0.0))
            s1 = max(s0 + 0.02, _f(nt["end_sec"], s0 + 0.25))
        else:
            sb = max(0.0, _f(nt.get("start_beat", 0.0), 0.0))
            db = max(0.05, _f(nt.get("dur_beats", nt.get("duration_beats", 0.5)), 0.5))
            s0 = sb * spb
            s1 = (sb + db) * spb
        parsed.append((s0, s1, p))
    parsed.sort(key=lambda x: (x[0], x[2]))

    if not parsed:
        return VocalClarityReport(
            status="crisp",
            voice_profile=profile,
            sweet_min_midi=sweet_lo,
            sweet_max_midi=sweet_hi,
            min_note_ms=0.0,
            median_note_ms=0.0,
            duration_sec=dur_sec,
            trailing_silence_sec=dur_sec,
            issues=(),
            summary=f"SVS {profile} ({midi_to_note_name(sweet_lo)}–{midi_to_note_name(sweet_hi)})",
        )

    durs_ms = sorted((e - s) * 1000.0 for s, e, _ in parsed)
    min_ms = durs_ms[0]
    med_ms = durs_ms[len(durs_ms) // 2]
    pitches = [p for _, _, p in parsed]
    min_p, max_p = min(pitches), max(pitches)
    last_end = max(e for _, e, _ in parsed)
    trailing_sil = max(0.0, dur_sec - last_end)

    issues: list[VocalClarityIssue] = []

    # 1. Syllable overflow onto final note
    n_notes = len(parsed)
    if syllable_count > n_notes:
        extra = syllable_count - n_notes
        last_dur_ms = (parsed[-1][1] - parsed[-1][0]) * 1000.0
        cram_ms = last_dur_ms / float(extra + 1)
        issues.append(
            VocalClarityIssue(
                code="syllable_overflow",
                severity="error",
                message=f"SVS Overflow: +{extra} syl crammed on last note ({cram_ms:.0f}ms/syl) — add notes!",
            )
        )

    # 2. Syllable articulation speed threshold
    if syllable_count > 0:
        if min_ms < FAST_ERROR_MS:
            issues.append(
                VocalClarityIssue(
                    code="too_fast",
                    severity="error",
                    message=f"SVS Too fast ({min_ms:.0f}ms/syl < 145ms) — consonants will slur; lengthen notes",
                )
            )
        elif min_ms < FAST_WARN_MS:
            issues.append(
                VocalClarityIssue(
                    code="fast_phrasing",
                    severity="warn",
                    message=f"SVS Fast ({min_ms:.0f}ms/syl) — prefer simple vowels/CV syllables for clarity",
                )
            )

    # 3. Register vs timbre reference sweet spot
    if max_p > sweet_hi:
        hint = (
            "pick Soprano ref or transpose down"
            if profile in ("Default", "Baritone", "Bass")
            else "transpose down or use open vowels"
        )
        issues.append(
            VocalClarityIssue(
                code="pitch_above_sweet_spot",
                severity="warn",
                message=(
                    f"SVS High {midi_to_note_name(max_p)} > {profile} sweet spot "
                    f"({midi_to_note_name(sweet_lo)}–{midi_to_note_name(sweet_hi)}) — {hint}"
                ),
            )
        )
    if min_p < sweet_lo - 2:
        issues.append(
            VocalClarityIssue(
                code="pitch_below_sweet_spot",
                severity="warn",
                message=(
                    f"SVS Low {midi_to_note_name(min_p)} < {profile} floor "
                    f"({midi_to_note_name(sweet_lo)}) — pick Bass ref or transpose up"
                ),
            )
        )

    # 4. Phrase length & trailing silence noise floor
    if dur_sec > LONG_PHRASE_WARN_SEC:
        issues.append(
            VocalClarityIssue(
                code="long_phrase",
                severity="warn",
                message=f"SVS Long phrase ({dur_sec:.1f}s > 14s) — split into 4–8 bar clips to prevent tail noise",
            )
        )
    if trailing_sil > LONG_TAIL_WARN_SEC:
        issues.append(
            VocalClarityIssue(
                code="long_trailing_silence",
                severity="warn",
                message=f"SVS Empty tail ({trailing_sil:.1f}s) — trim bars to avoid breath/noise hallucinations",
            )
        )

    # 5. Parameter checks (`guidance_scale`, `expression_mode`)
    pdict = dict(params or {})
    cfg_val = _f(pdict.get("guidance_scale", 2.0), 2.0)
    if timbre_ref_path and cfg_val > HIGH_CFG_WARN:
        issues.append(
            VocalClarityIssue(
                code="high_cfg",
                severity="warn",
                message=f"SVS High CFG ({cfg_val:.1f} > 3.2) can roughen sibilants — try 2.0–2.5",
            )
        )
    expr_mode = str(pdict.get("expression_mode", "auto") or "auto").strip().lower()
    if expr_mode == "flow" and (min_ms < 240.0 or max_p > 67):
        issues.append(
            VocalClarityIssue(
                code="flow_fast_or_high",
                severity="warn",
                message="SVS Flow expr can swoop pitch on fast/high lines — try Humanize 0.35",
            )
        )

    # 6. Continuous breathless span check (info)
    run_start = parsed[0][0]
    run_end = parsed[0][1]
    max_run = run_end - run_start
    for s0, s1, _ in parsed[1:]:
        if s0 - run_end >= 0.25:
            run_start, run_end = s0, s1
        else:
            run_end = max(run_end, s1)
        max_run = max(max_run, run_end - run_start)
    if max_run > LONG_BREATHLESS_SEC:
        issues.append(
            VocalClarityIssue(
                code="no_breath_gap",
                severity="info",
                message=f"SVS No breath rest for {max_run:.1f}s — add a 1/2-beat rest between clauses",
            )
        )

    has_err = any(it.severity == "error" for it in issues)
    has_warn = any(it.severity == "warn" for it in issues)
    status = "risk" if has_err else ("warn" if has_warn else "crisp")
    if issues:
        summary = issues[0].message
    else:
        summary = (
            f"✓ SVS Crisp · {med_ms:.0f}ms/syl · "
            f"{midi_to_note_name(min_p)}–{midi_to_note_name(max_p)} ({profile})"
        )

    return VocalClarityReport(
        status=status,
        voice_profile=profile,
        sweet_min_midi=sweet_lo,
        sweet_max_midi=sweet_hi,
        min_note_ms=round(min_ms, 1),
        median_note_ms=round(med_ms, 1),
        duration_sec=round(dur_sec, 2),
        trailing_silence_sec=round(trailing_sil, 2),
        issues=tuple(issues),
        summary=summary,
    )
