"""Pure-stdlib Counterpoint & Voice-Leading Analyzer + Companion-Line Generator (`SPEC-092` / `WRK-101`).

Strictly headless (`G06-core-boundary` clean — imports only stdlib and `core.*`).

Provides:
  1. Two-voice vertical interval & voice-leading motion analysis (`analyze_two_voice_counterpoint`)
     with two musical lenses:
       - `strict` (Baroque / Strict): rewards contrary/oblique imperfect consonances & prepared
         suspensions (`4-3`, `7-6`, `9-8`, `2-3`); flags parallel/direct 5ths & 8ves, voice crossings,
         and unprepared strong-beat dissonances.
       - `dark` (Dark / Modern): celebrates intentional biting semitone/tritone/major-7th tension
         (`m2`, `TT`, `M7`) as expressive color rather than errors, while gently flagging hollow
         parallel 5ths/8ves and unintentional voice crossings.
  2. Deterministic companion-line generator (`generate_counterpoint_phrase`) with 4 idioms:
       - `contrary`   : Contrary Shadow (anti-parallel stepwise counterpoint opposing melody contour)
       - `lament`     : Chromatic / Diatonic Lament Bass (*passus duriusculus* descending anchor)
       - `halo`       : 3rd/6th Halo (luminous imperfect consonances with anti-robotic breathing)
       - `suspension` : 4-3 / 7-6 / 9-8 (and 2-3 bass) prepared-held-resolved suspensions
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping, Sequence

from .notation import beats_per_bar, resolve_key_at_bar
from .procedural import SCALE_INTERVALS, parse_key_signature

VALID_CP_LENSES: tuple[str, ...] = ("strict", "dark")
VALID_CP_STYLES: tuple[str, ...] = ("contrary", "lament", "halo", "suspension")
VALID_CP_REGISTERS: tuple[str, ...] = ("auto", "above", "below")

STYLE_DISPLAY_LABELS: dict[str, str] = {
    "contrary": "Contrary Shadow",
    "lament": "Lament Bass",
    "halo": "3rd/6th Halo",
    "suspension": "Suspensions",
}

_SIMPLE_INTERVAL_LABELS: tuple[str, ...] = (
    "U", "m2", "M2", "m3", "M3", "P4", "TT", "P5", "m6", "M6", "m7", "M7",
)
_COMPOUND_INTERVAL_LABELS: tuple[str, ...] = (
    "8", "m9", "M9", "m10", "M10", "P11", "#11", "P12", "m13", "M13", "m14", "M14",
)
_SHORT_INTERVAL_LABELS: tuple[str, ...] = (
    "8", "m2", "2", "3", "3", "4", "TT", "5", "6", "6", "7", "M7",
)
_BITE_ICS = frozenset((1, 6, 11))  # m2, TT, M7


@dataclass(frozen=True)
class CounterpointSlice:
    start_beat: float
    end_beat: float
    pitch_a: int
    pitch_b: int
    semitones: int
    interval_class: int
    interval_label: str
    interval_short: str
    consonance: str       # "perfect" | "imperfect" | "fourth" | "dissonant"
    motion: str           # "start" | "contrary" | "oblique" | "similar" | "parallel" | "static"
    is_crossing: bool
    is_parallel_fifth: bool
    is_parallel_octave: bool
    is_direct_perfect: bool
    is_suspension: bool
    suspension_tag: str   # "" | "4-3" | "7-6" | "9-8" | "2-3"
    severity: str         # "good" | "neutral" | "color" | "warn" | "alert"
    note_index_a: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_beat": round(self.start_beat, 4),
            "end_beat": round(self.end_beat, 4),
            "pitch_a": self.pitch_a,
            "pitch_b": self.pitch_b,
            "semitones": self.semitones,
            "interval_class": self.interval_class,
            "interval_label": self.interval_label,
            "interval_short": self.interval_short,
            "consonance": self.consonance,
            "motion": self.motion,
            "is_crossing": self.is_crossing,
            "is_parallel_fifth": self.is_parallel_fifth,
            "is_parallel_octave": self.is_parallel_octave,
            "is_direct_perfect": self.is_direct_perfect,
            "is_suspension": self.is_suspension,
            "suspension_tag": self.suspension_tag,
            "severity": self.severity,
            "note_index_a": self.note_index_a,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CounterpointReport:
    lens: str
    slices: tuple[CounterpointSlice, ...]
    contrary_count: int
    oblique_count: int
    similar_count: int
    parallel_count: int
    parallel_fifth_count: int
    parallel_octave_count: int
    crossing_count: int
    suspension_count: int
    bite_count: int
    alert_count: int
    warn_count: int
    independence_pct: float
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "lens": self.lens,
            "slice_count": len(self.slices),
            "contrary_count": self.contrary_count,
            "oblique_count": self.oblique_count,
            "similar_count": self.similar_count,
            "parallel_count": self.parallel_count,
            "parallel_fifth_count": self.parallel_fifth_count,
            "parallel_octave_count": self.parallel_octave_count,
            "crossing_count": self.crossing_count,
            "suspension_count": self.suspension_count,
            "bite_count": self.bite_count,
            "alert_count": self.alert_count,
            "warn_count": self.warn_count,
            "independence_pct": round(self.independence_pct, 1),
            "summary": self.summary,
            "slices": [s.to_dict() for s in self.slices],
        }


def _f(val: Any, default: float = 0.0) -> float:
    try:
        return float(Decimal(str(val)))
    except Exception:
        return float(default)


def _dec_str(val: float) -> str:
    d = Decimal(str(round(float(val), 4))).normalize()
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def classify_vertical_interval(semitones: int) -> tuple[int, str, str, str]:
    """Return `(interval_class, full_label, short_pill_label, consonance)` for `abs(pa - pb)`."""
    st = abs(int(semitones))
    ic = st % 12
    if st == 0:
        full_lbl = "U"
        short_lbl = "1"
    elif st < 12:
        full_lbl = _SIMPLE_INTERVAL_LABELS[st]
        short_lbl = _SHORT_INTERVAL_LABELS[ic]
    elif st < 24:
        full_lbl = _COMPOUND_INTERVAL_LABELS[st - 12]
        if st in (13, 14):
            short_lbl = "m9" if st == 13 else "9"
        elif st in (15, 16):
            short_lbl = "10"
        elif st == 12:
            short_lbl = "8"
        else:
            short_lbl = _SHORT_INTERVAL_LABELS[ic]
    else:
        full_lbl = "15" if st == 24 else _SIMPLE_INTERVAL_LABELS[ic]
        short_lbl = "8" if ic == 0 else _SHORT_INTERVAL_LABELS[ic]

    if ic in (0, 7):
        cons = "perfect"
    elif ic in (3, 4, 8, 9):
        cons = "imperfect"
    elif ic == 5:
        cons = "fourth"
    else:
        cons = "dissonant"
    return ic, full_lbl, short_lbl, cons


def _normalize_note_stream(
    notes: Sequence[Mapping[str, Any]],
) -> list[tuple[float, float, int, int]]:
    """Return sorted `(start, end, pitch, orig_idx)` tuples with positive durations."""
    out: list[tuple[float, float, int, int]] = []
    for idx, nt in enumerate(notes or ()):
        if not isinstance(nt, Mapping) or "pitch" not in nt:
            continue
        sb = _f(nt.get("start_beat", 0.0), 0.0)
        db = max(0.05, _f(nt.get("dur_beats", nt.get("duration_beats", 0.5)), 0.5))
        p = max(0, min(127, int(nt.get("pitch", 60))))
        out.append((sb, sb + db, p, idx))
    out.sort(key=lambda x: (x[0], x[2], x[1]))
    return out


def _is_strong_beat(beat: float, beats_per_bar_val: float) -> bool:
    bpb = max(1.0, float(beats_per_bar_val))
    pos = beat % bpb
    if pos < 0.08 or (bpb - pos) < 0.08:
        return True
    if abs(bpb - 4.0) < 0.05 and abs(pos - 2.0) < 0.08:
        return True
    if abs(bpb - 6.0) < 0.05 and abs(pos - 3.0) < 0.08:
        return True
    return False


def _detect_suspension_tag(
    prev_raw: dict[str, Any] | None,
    cur_raw: dict[str, Any],
    nxt_raw: dict[str, Any] | None,
) -> str:
    """Detect textbook `4-3`, `7-6`, `9-8`, or `2-3` prepared-held-resolved suspensions."""
    if prev_raw is None or nxt_raw is None:
        return ""
    if cur_raw["t0"] - prev_raw["t1"] > 0.25 or nxt_raw["t0"] - cur_raw["t1"] > 0.25:
        return ""
    if prev_raw["cons"] not in ("perfect", "imperfect"):
        return ""
    if cur_raw["cons"] not in ("fourth", "dissonant"):
        return ""

    pa0, pb0 = prev_raw["pa"], prev_raw["pb"]
    pa1, pb1 = cur_raw["pa"], cur_raw["pb"]
    pa2, pb2 = nxt_raw["pa"], nxt_raw["pb"]
    ic1 = cur_raw["ic"]
    st1 = cur_raw["st"]

    # Determine which voice is upper on the current slice
    upper_is_a = pa1 >= pb1
    if upper_is_a:
        u0, u1, u2 = pa0, pa1, pa2
        l0, l1, l2 = pb0, pb1, pb2
        u_held = (u1 == u0) and (l1 != l0)
        l_held = (l1 == l0) and (u1 != u0)
    else:
        u0, u1, u2 = pb0, pb1, pb2
        l0, l1, l2 = pa0, pa1, pa2
        u_held = (u1 == u0) and (l1 != l0)
        l_held = (l1 == l0) and (u1 != u0)

    ic2 = abs(u2 - l2) % 12
    # Upper-voice suspensions: 4-3, 7-6, 9-8 (upper held into dissonance, resolves down by 1-2 st)
    if u_held and (-2 <= (u2 - u1) <= -1):
        if ic1 == 5 and ic2 in (3, 4):
            return "4-3"
        if ic1 in (10, 11) and ic2 in (8, 9):
            return "7-6"
        if st1 in (13, 14) and ic2 == 0:
            return "9-8"
        if ic1 in (1, 2) and st1 >= 12 and ic2 == 0:
            return "9-8"
    # Lower-voice (bass) suspension: 2-3 (lower held into 2nd/9th, resolves down by 1-2 st to 3rd/10th)
    if l_held and (-2 <= (l2 - l1) <= -1):
        if ic1 in (1, 2) and ic2 in (3, 4):
            return "2-3"
    return ""


def analyze_two_voice_counterpoint(
    notes_a: Sequence[Mapping[str, Any]],
    notes_b: Sequence[Mapping[str, Any]],
    *,
    lens: str = "strict",
    beats_per_bar: float = 4.0,
    time_window: tuple[float, float] | None = None,
    outer_pair: bool = True,
    includes_bass: bool = True,
) -> CounterpointReport:
    """Analyze vertical intervals, voice-leading motion, parallels, crossings & suspensions."""
    norm_lens = str(lens or "strict").strip().lower()
    if norm_lens not in VALID_CP_LENSES:
        raise ValueError(f"Invalid counterpoint lens `{lens}` (expected strict|dark)")

    sa = _normalize_note_stream(notes_a)
    sb = _normalize_note_stream(notes_b)
    if not sa or not sb:
        return CounterpointReport(
            lens=norm_lens,
            slices=(),
            contrary_count=0,
            oblique_count=0,
            similar_count=0,
            parallel_count=0,
            parallel_fifth_count=0,
            parallel_octave_count=0,
            crossing_count=0,
            suspension_count=0,
            bite_count=0,
            alert_count=0,
            warn_count=0,
            independence_pct=0.0,
            summary="No overlapping two-voice notes",
        )

    mean_a = sum(x[2] for x in sa) / float(len(sa))
    mean_b = sum(x[2] for x in sb) / float(len(sb))
    a_usually_upper = mean_a >= mean_b

    # Collect sweep boundaries
    raw_bounds: list[float] = []
    for s, e, _p, _i in sa:
        raw_bounds.append(s)
        raw_bounds.append(e)
    for s, e, _p, _i in sb:
        raw_bounds.append(s)
        raw_bounds.append(e)
    if time_window is not None:
        w0, w1 = float(time_window[0]), float(time_window[1])
        raw_bounds.append(w0)
        raw_bounds.append(w1)
    else:
        w0, w1 = -1e9, 1e9

    raw_bounds.sort()
    bounds: list[float] = []
    for b in raw_bounds:
        if b < w0 - 1e-4 or b > w1 + 1e-4:
            continue
        if not bounds or (b - bounds[-1]) > 1e-4:
            bounds.append(b)

    raw_slices: list[dict[str, Any]] = []
    for bi in range(len(bounds) - 1):
        t0, t1 = bounds[bi], bounds[bi + 1]
        if t1 - t0 < 0.03:
            continue
        mid = 0.5 * (t0 + t1)
        act_a = [x for x in sa if x[0] <= mid <= x[1] and x[1] - x[0] > 1e-5]
        if not act_a:
            continue
        act_b = [x for x in sb if x[0] <= mid <= x[1] and x[1] - x[0] > 1e-5]
        if not act_b:
            continue
        # Pick outer/primary pitches cleanly if either voice has small chordal overlaps
        pick_a = max(act_a, key=lambda x: (x[2], -x[0])) if a_usually_upper else min(act_a, key=lambda x: (x[2], x[0]))
        pick_b = min(act_b, key=lambda x: (x[2], x[0])) if a_usually_upper else max(act_b, key=lambda x: (x[2], -x[0]))
        pa, idx_a = pick_a[2], pick_a[3]
        pb, idx_b = pick_b[2], pick_b[3]
        if (
            raw_slices
            and abs(raw_slices[-1]["t1"] - t0) < 1e-3
            and raw_slices[-1]["pa"] == pa
            and raw_slices[-1]["pb"] == pb
            and raw_slices[-1]["idx_a"] == idx_a
            and raw_slices[-1]["idx_b"] == idx_b
        ):
            raw_slices[-1]["t1"] = t1
            continue
        st = abs(pa - pb)
        ic, full_lbl, short_lbl, cons = classify_vertical_interval(st)
        raw_slices.append(
            {
                "t0": t0,
                "t1": t1,
                "pa": pa,
                "pb": pb,
                "idx_a": idx_a,
                "idx_b": idx_b,
                "st": st,
                "ic": ic,
                "full_lbl": full_lbl,
                "short_lbl": short_lbl,
                "cons": cons,
            }
        )

    if not raw_slices:
        return CounterpointReport(
            lens=norm_lens,
            slices=(),
            contrary_count=0,
            oblique_count=0,
            similar_count=0,
            parallel_count=0,
            parallel_fifth_count=0,
            parallel_octave_count=0,
            crossing_count=0,
            suspension_count=0,
            bite_count=0,
            alert_count=0,
            warn_count=0,
            independence_pct=0.0,
            summary="No overlapping two-voice notes",
        )

    diffs = [r["pa"] - r["pb"] for r in raw_slices if r["pa"] != r["pb"]]
    dom_sign = 1 if (sum(diffs) >= 0) else -1

    built: list[CounterpointSlice] = []
    contrary_n = 0
    oblique_n = 0
    similar_n = 0
    parallel_n = 0
    par5_n = 0
    par8_n = 0
    cross_n = 0
    susp_n = 0
    bite_n = 0
    alert_n = 0
    warn_n = 0

    for i, cur in enumerate(raw_slices):
        prev = raw_slices[i - 1] if i > 0 else None
        nxt = raw_slices[i + 1] if (i + 1) < len(raw_slices) else None
        pa, pb = cur["pa"], cur["pb"]
        st, ic = cur["st"], cur["ic"]
        full_lbl, short_lbl, cons = cur["full_lbl"], cur["short_lbl"], cur["cons"]

        is_crossing = (pa != pb) and ((pa - pb) * dom_sign < 0)
        if is_crossing:
            cross_n += 1

        motion = "start"
        is_par5 = False
        is_par8 = False
        is_dir_perf = False
        if prev is not None and (cur["t0"] - prev["t1"]) <= 1.05:
            da = pa - prev["pa"]
            db = pb - prev["pb"]
            if da == 0 and db == 0:
                motion = "static"
            elif da == 0 or db == 0:
                motion = "oblique"
                oblique_n += 1
            elif da * db < 0:
                motion = "contrary"
                contrary_n += 1
            else:
                # Same direction (`da * db > 0`)
                same_generic = (
                    (da == db)
                    or (prev["ic"] in (3, 4) and ic in (3, 4))
                    or (prev["ic"] in (8, 9) and ic in (8, 9))
                    or (prev["ic"] == ic)
                )
                if same_generic:
                    motion = "parallel"
                    parallel_n += 1
                else:
                    motion = "similar"
                    similar_n += 1
                if prev["ic"] == 7 and ic == 7:
                    is_par5 = True
                    par5_n += 1
                elif prev["ic"] == 0 and ic == 0:
                    is_par8 = True
                    par8_n += 1
                elif ic in (0, 7):
                    d_upper = da if pa >= pb else db
                    if abs(d_upper) >= 3:
                        is_dir_perf = True

        susp_tag = _detect_suspension_tag(prev, cur, nxt)
        is_susp = bool(susp_tag)
        if is_susp:
            susp_n += 1

        strong = _is_strong_beat(cur["t0"], beats_per_bar)
        is_bite = ic in _BITE_ICS

        if norm_lens == "strict":
            is_strict_diss = (cons == "dissonant") or (cons == "fourth" and includes_bass)
            if is_par5:
                sev, reason = "alert", "Parallel 5th (‖5)"
            elif is_par8:
                sev, reason = "alert", "Parallel 8ve/Unison (‖8)"
            elif is_susp:
                sev, reason = "good", f"{susp_tag} suspension"
            elif is_strict_diss and strong:
                sev, reason = "alert", f"Unprepared strong-beat {full_lbl}"
            elif is_crossing:
                sev, reason = "warn", "Voice crossing (×)"
            elif is_dir_perf and outer_pair:
                sev, reason = "warn", f"Direct {full_lbl}"
            elif is_strict_diss:
                sev, reason = "neutral", f"Passing/neighbor {full_lbl}"
            elif motion in ("contrary", "oblique"):
                sev, reason = "good", f"{motion.title()} {full_lbl}"
            else:
                sev, reason = "neutral", f"{motion.title()} {full_lbl}"
        else:
            # Dark / Modern lens: intentional semitone/tritone/M7 bites are celebrated as `color`!
            if is_susp:
                sev, reason = "good", f"{susp_tag} suspension"
            elif is_bite:
                sev, reason = "color", f"Dark bite ({full_lbl})"
                bite_n += 1
            elif is_par5:
                sev, reason = "warn", "Hollow parallel 5th"
            elif is_par8:
                sev, reason = "warn", "Parallel 8ve/Unison"
            elif is_crossing:
                sev, reason = "warn", "Voice crossing (×)"
            elif motion in ("contrary", "oblique"):
                sev, reason = "good", f"{motion.title()} {full_lbl}"
            else:
                sev, reason = "neutral", f"{motion.title()} {full_lbl}"

        if sev == "alert":
            alert_n += 1
        elif sev == "warn":
            warn_n += 1

        built.append(
            CounterpointSlice(
                start_beat=cur["t0"],
                end_beat=cur["t1"],
                pitch_a=pa,
                pitch_b=pb,
                semitones=st,
                interval_class=ic,
                interval_label=full_lbl,
                interval_short=short_lbl,
                consonance=cons,
                motion=motion,
                is_crossing=is_crossing,
                is_parallel_fifth=is_par5,
                is_parallel_octave=is_par8,
                is_direct_perfect=is_dir_perf,
                is_suspension=is_susp,
                suspension_tag=susp_tag,
                severity=sev,
                note_index_a=cur["idx_a"],
                reason=reason,
            )
        )

    moving_total = contrary_n + oblique_n + similar_n + parallel_n
    indep_pct = ((contrary_n + oblique_n) * 100.0 / float(moving_total)) if moving_total > 0 else 100.0
    par_tot = par5_n + par8_n
    if norm_lens == "strict":
        summary = (
            f"Baroque: {indep_pct:.0f}% indep ({contrary_n}⇄ {oblique_n}→) · "
            f"{par_tot} ‖5/8 · {susp_n} susp · {cross_n} ×"
        )
    else:
        summary = (
            f"Dark: {indep_pct:.0f}% indep ({contrary_n}⇄ {oblique_n}→) · "
            f"{bite_n}◆ bite · {susp_n} susp · {par_tot} ‖5/8"
        )

    return CounterpointReport(
        lens=norm_lens,
        slices=tuple(built),
        contrary_count=contrary_n,
        oblique_count=oblique_n,
        similar_count=similar_n,
        parallel_count=parallel_n,
        parallel_fifth_count=par5_n,
        parallel_octave_count=par8_n,
        crossing_count=cross_n,
        suspension_count=susp_n,
        bite_count=bite_n,
        alert_count=alert_n,
        warn_count=warn_n,
        independence_pct=indep_pct,
        summary=summary,
    )


# ---------------------------------------------------------------------------
# Multi-Voice All-Pairs Counterpoint Analysis (`SPEC-097` / `WRK-108`)
# ---------------------------------------------------------------------------


def default_voice_labels(n_voices: int) -> tuple[str, ...]:
    """Return canonical highest-to-lowest short labels for `2..6` polyphonic voices."""
    n = max(1, int(n_voices))
    if n == 1:
        return ("V1",)
    if n == 2:
        return ("V1 Sop", "V2 Bass")
    if n == 3:
        return ("V1 Sop", "V2 Mid", "V3 Bass")
    if n == 4:
        return ("V1 Sop", "V2 Alto", "V3 Ten", "V4 Bass")
    return tuple(f"V{i + 1}" for i in range(n))


@dataclass(frozen=True)
class VoicePairReport:
    voice_a_idx: int
    voice_b_idx: int
    voice_a_label: str
    voice_b_label: str
    is_outer: bool
    includes_bass: bool
    report: CounterpointReport

    @property
    def pair_key(self) -> str:
        return f"{self.voice_a_idx}-{self.voice_b_idx}"

    @property
    def short_label(self) -> str:
        return f"V{self.voice_a_idx + 1}–V{self.voice_b_idx + 1}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "pair_key": self.pair_key,
            "voice_a_idx": self.voice_a_idx,
            "voice_b_idx": self.voice_b_idx,
            "voice_a_label": self.voice_a_label,
            "voice_b_label": self.voice_b_label,
            "is_outer": self.is_outer,
            "includes_bass": self.includes_bass,
            **self.report.to_dict(),
        }


@dataclass(frozen=True)
class MultiVoiceCounterpointReport:
    lens: str
    voice_labels: tuple[str, ...]
    pairs: tuple[VoicePairReport, ...]
    contrary_count: int
    oblique_count: int
    similar_count: int
    parallel_count: int
    parallel_fifth_count: int
    parallel_octave_count: int
    crossing_count: int
    suspension_count: int
    bite_count: int
    alert_count: int
    warn_count: int
    independence_pct: float
    summary: str

    @property
    def voice_count(self) -> int:
        return len(self.voice_labels)

    @property
    def pair_count(self) -> int:
        return len(self.pairs)

    def select_display_slices(self, pair_key: str = "all") -> tuple[tuple[str, CounterpointSlice], ...]:
        """Return `(pair_short_label, slice)` tuples filtered for clean UI rendering (`SPEC-097`).

        - Explicit `pair_key` (`"0-2"`): all slices of that specific pair.
        - `"all"` with 2 voices: all slices of the single pair.
        - `"all"` with `>= 3` voices: all priority events (`alert`, `warn`, `crossing`, `suspension`,
          `color` bite) from EVERY pair PLUS outer-pair motion slices so inner-voice issues and
          outer-voice flow stay visible together without cluttering the Piano/Track Roll.
        """
        if not self.pairs:
            return ()
        pk = str(pair_key or "all").strip().lower()
        if pk != "all":
            for pr in self.pairs:
                if pr.pair_key == pk:
                    return tuple((pr.short_label, sl) for sl in pr.report.slices)
        if len(self.pairs) == 1:
            pr0 = self.pairs[0]
            return tuple((pr0.short_label, sl) for sl in pr0.report.slices)

        out: list[tuple[str, CounterpointSlice]] = []
        for pr in self.pairs:
            for sl in pr.report.slices:
                is_prio = (
                    sl.severity in ("alert", "warn", "color")
                    or sl.is_suspension
                    or sl.is_crossing
                    or sl.is_parallel_fifth
                    or sl.is_parallel_octave
                )
                if is_prio or pr.is_outer:
                    out.append((pr.short_label, sl))
        out.sort(key=lambda item: (item[1].start_beat, item[0]))
        return tuple(out)

    def to_dict(self) -> dict[str, Any]:
        return {
            "lens": self.lens,
            "voice_count": self.voice_count,
            "pair_count": self.pair_count,
            "voice_labels": list(self.voice_labels),
            "contrary_count": self.contrary_count,
            "oblique_count": self.oblique_count,
            "similar_count": self.similar_count,
            "parallel_count": self.parallel_count,
            "parallel_fifth_count": self.parallel_fifth_count,
            "parallel_octave_count": self.parallel_octave_count,
            "crossing_count": self.crossing_count,
            "suspension_count": self.suspension_count,
            "bite_count": self.bite_count,
            "alert_count": self.alert_count,
            "warn_count": self.warn_count,
            "independence_pct": round(self.independence_pct, 1),
            "summary": self.summary,
            "pairs": [p.to_dict() for p in self.pairs],
        }


def analyze_multi_voice_counterpoint(
    voices: Sequence[tuple[str, Sequence[Mapping[str, Any]]]],
    *,
    lens: str = "strict",
    beats_per_bar: float = 4.0,
    time_window: tuple[float, float] | None = None,
) -> MultiVoiceCounterpointReport:
    """Analyze all `N*(N-1)/2` voice pairs in a `2..6`-voice polyphonic texture (`SPEC-097` / `WRK-108`).

    Applies classical multi-voice weighting:
    - Parallel 5ths/8ves, crossings, suspensions & Dark bites are caught across EVERY voice pair.
    - Direct/hidden 5ths & 8ves (`direct_perfect`) are flagged only on the outer pair (top ↔ bass).
    - Upper-voice perfect 4ths (between two upper voices above an independent bass) are consonant.
    """
    norm_lens = str(lens or "strict").strip().lower()
    if norm_lens not in VALID_CP_LENSES:
        raise ValueError(f"Invalid counterpoint lens `{lens}` (expected strict|dark)")

    cleaned: list[tuple[str, list[Mapping[str, Any]], float]] = []
    for raw_lbl, raw_notes in voices[:6]:
        nl = [n for n in (raw_notes or ()) if _f(n.get("dur_beats", 0.0), 0.0) > 1e-5]
        if not nl:
            continue
        mean_p = sum(int(n.get("pitch", 60)) for n in nl) / float(len(nl))
        cleaned.append((str(raw_lbl or "").strip(), nl, mean_p))

    if len(cleaned) < 2:
        lbls = tuple(c[0] or f"V{i + 1}" for i, c in enumerate(cleaned))
        return MultiVoiceCounterpointReport(
            lens=norm_lens,
            voice_labels=lbls,
            pairs=(),
            contrary_count=0,
            oblique_count=0,
            similar_count=0,
            parallel_count=0,
            parallel_fifth_count=0,
            parallel_octave_count=0,
            crossing_count=0,
            suspension_count=0,
            bite_count=0,
            alert_count=0,
            warn_count=0,
            independence_pct=0.0,
            summary="Need at least 2 voices with notes",
        )

    # Sort highest-to-lowest by mean pitch so index 0 = top (Soprano) and index N-1 = lowest (Bass)
    cleaned.sort(key=lambda item: -item[2])
    auto_lbls = default_voice_labels(len(cleaned))
    final_labels = tuple(cleaned[i][0] or auto_lbls[i] for i in range(len(cleaned)))
    n_v = len(cleaned)

    pair_reports: list[VoicePairReport] = []
    tot_con = tot_obl = tot_sim = tot_par = 0
    tot_p5 = tot_p8 = tot_cr = tot_su = tot_bi = tot_al = tot_wn = 0

    for i in range(n_v):
        for j in range(i + 1, n_v):
            is_outer = (i == 0 and j == n_v - 1)
            includes_bass = (j == n_v - 1)
            rep = analyze_two_voice_counterpoint(
                cleaned[i][1],
                cleaned[j][1],
                lens=norm_lens,
                beats_per_bar=beats_per_bar,
                time_window=time_window,
                outer_pair=is_outer,
                includes_bass=includes_bass,
            )
            pair_reports.append(
                VoicePairReport(
                    voice_a_idx=i,
                    voice_b_idx=j,
                    voice_a_label=final_labels[i],
                    voice_b_label=final_labels[j],
                    is_outer=is_outer,
                    includes_bass=includes_bass,
                    report=rep,
                )
            )
            tot_con += rep.contrary_count
            tot_obl += rep.oblique_count
            tot_sim += rep.similar_count
            tot_par += rep.parallel_count
            tot_p5 += rep.parallel_fifth_count
            tot_p8 += rep.parallel_octave_count
            tot_cr += rep.crossing_count
            tot_su += rep.suspension_count
            tot_bi += rep.bite_count
            tot_al += rep.alert_count
            tot_wn += rep.warn_count

    moving = tot_con + tot_obl + tot_sim + tot_par
    indep_pct = ((tot_con + tot_obl) * 100.0 / float(moving)) if moving > 0 else 100.0
    par_tot = tot_p5 + tot_p8
    lens_lbl = "Baroque" if norm_lens == "strict" else "Dark"
    if norm_lens == "strict":
        summary = (
            f"{lens_lbl} ({n_v}v/{len(pair_reports)}p): {indep_pct:.0f}% indep ({tot_con}⇄ {tot_obl}→) · "
            f"{par_tot} ‖5/8 · {tot_su} susp · {tot_cr} ×"
        )
    else:
        summary = (
            f"{lens_lbl} ({n_v}v/{len(pair_reports)}p): {indep_pct:.0f}% indep ({tot_con}⇄ {tot_obl}→) · "
            f"{tot_bi}◆ bite · {tot_su} susp · {par_tot} ‖5/8"
        )

    return MultiVoiceCounterpointReport(
        lens=norm_lens,
        voice_labels=final_labels,
        pairs=tuple(pair_reports),
        contrary_count=tot_con,
        oblique_count=tot_obl,
        similar_count=tot_sim,
        parallel_count=tot_par,
        parallel_fifth_count=tot_p5,
        parallel_octave_count=tot_p8,
        crossing_count=tot_cr,
        suspension_count=tot_su,
        bite_count=tot_bi,
        alert_count=tot_al,
        warn_count=tot_wn,
        independence_pct=indep_pct,
        summary=summary,
    )


# ---------------------------------------------------------------------------
# Deterministic Companion-Line Generator (`phrase.counterpoint`)
# ---------------------------------------------------------------------------


def _scale_pitches_in_range(key_str: str, lo: int, hi: int) -> list[int]:
    try:
        root_pc, mode_name = parse_key_signature(key_str)
    except Exception:
        root_pc, mode_name = 0, "minor"
    ivs = SCALE_INTERVALS.get(mode_name, SCALE_INTERVALS["minor"])
    pcs = {(root_pc + iv) % 12 for iv in ivs}
    return [p for p in range(max(24, lo), min(108, hi) + 1) if (p % 12) in pcs]


def _extract_cantus_events(
    notes: Sequence[Mapping[str, Any]],
    *,
    pick_high: bool,
) -> list[dict[str, Any]]:
    """Collapse a potentially polyphonic source phrase into an ordered cantus-firmus event stream."""
    norm = _normalize_note_stream(notes)
    if not norm:
        return []
    groups: list[list[tuple[float, float, int, int]]] = []
    for item in norm:
        if groups and abs(item[0] - groups[-1][0][0]) <= 0.06:
            groups[-1].append(item)
        else:
            groups.append([item])

    events: list[dict[str, Any]] = []
    for g_idx, grp in enumerate(groups):
        chosen = max(grp, key=lambda x: x[2]) if pick_high else min(grp, key=lambda x: x[2])
        sb, eb, p, orig_i = chosen
        if g_idx + 1 < len(groups):
            nxt_sb = groups[g_idx + 1][0][0]
            eb = min(eb, max(sb + 0.125, nxt_sb))
        vel = int(notes[orig_i].get("velocity", 92)) if 0 <= orig_i < len(notes) else 92
        events.append({"start": sb, "dur": max(0.125, eb - sb), "pitch": p, "vel": vel})
    return events


def _seed_jitter(seed: int, step_i: int, pitch: int) -> float:
    """Tiny deterministic tie-breaker in `[-0.18, +0.18]` so `seed` explores fresh valid contours."""
    h = ((seed * 2654435761) ^ (step_i * 2246822519) ^ (pitch * 3266489917)) & 0xFFFFFFFF
    return ((h / 4294967295.0) - 0.5) * 0.36


def _resolve_target_register(
    events: Sequence[Mapping[str, Any]],
    *,
    style: str,
    register: str,
) -> str:
    reg = str(register or "auto").strip().lower()
    if reg not in VALID_CP_REGISTERS:
        raise ValueError(f"Invalid register `{register}` (expected auto|above|below)")
    if reg != "auto":
        return reg
    mean_p = sum(int(e["pitch"]) for e in events) / float(max(1, len(events)))
    if style == "lament":
        return "below"
    if style == "halo":
        return "above" if mean_p < 67.0 else "below"
    return "below" if mean_p >= 60.0 else "above"


def _step_down_in_scale(pitch: int, scale_set: set[int]) -> int | None:
    if (pitch - 1) in scale_set:
        return pitch - 1
    if (pitch - 2) in scale_set:
        return pitch - 2
    return None


def _generate_dp_line(
    events: Sequence[Mapping[str, Any]],
    *,
    style: str,
    side: str,
    lens: str,
    base_key: str,
    key_changes: Sequence[Mapping[str, Any]],
    bpb: float,
    seed: int,
) -> list[dict[str, Any]]:
    """Dynamic-programming voice-leading solver for `contrary` and `halo` styles."""
    n = len(events)
    if n == 0:
        return []

    cand_lists: list[list[int]] = []
    for i, ev in enumerate(events):
        bar0 = max(0, int(math.floor(float(ev["start"]) / max(0.25, bpb))))
        k_bar = resolve_key_at_bar(bar0, base_key, key_changes)
        mp = int(ev["pitch"])
        if side == "above":
            lo, hi = max(36, mp + 1), min(96, mp + 19)
        else:
            lo, hi = max(28, mp - 19), min(88, mp - 1)
        cands = _scale_pitches_in_range(k_bar, lo, hi)
        if lens == "dark" and style == "contrary":
            # Add select expressive chromatic color pitches (m2/TT/M7) as dark options!
            extra = [
                p for p in range(lo, hi + 1)
                if (abs(p - mp) % 12) in (1, 6, 11) and p not in cands
            ]
            cands = sorted(set(cands + extra))
        if not cands:
            cands = [max(28, min(96, mp + (4 if side == "above" else -4)))]
        cand_lists.append(cands)

    # DP state: dp[i][c_idx] = (best_score, back_ptr, parallel_imperfect_streak)
    dp: list[list[tuple[float, int, int]]] = []
    for i in range(n):
        ev = events[i]
        mp = int(ev["pitch"])
        is_end = (i == 0 or i == n - 1)
        bar0 = max(0, int(math.floor(float(ev["start"]) / max(0.25, bpb))))
        k_bar = resolve_key_at_bar(bar0, base_key, key_changes)
        try:
            root_pc, _ = parse_key_signature(k_bar)
        except Exception:
            root_pc = 0
        row_dp: list[tuple[float, int, int]] = []

        for ci, p in enumerate(cand_lists[i]):
            st = abs(p - mp)
            ic = st % 12
            # Base vertical interval score
            v_score = 0.0
            if style == "halo":
                if ic in (3, 4, 8, 9):
                    v_score += 6.2
                elif ic in (0, 7) and is_end:
                    v_score += 4.2
                elif ic in (0, 7):
                    v_score += 0.6
                elif ic == 5:
                    v_score -= 3.5
                else:
                    v_score -= 6.5 if lens == "strict" else 2.2
                # Prefer cozy 3rd..10th halo spacing
                if 3 <= st <= 16:
                    v_score += 1.4
                else:
                    v_score -= 0.4 * abs(st - 9)
            else:
                # Contrary Shadow
                if ic in (3, 4, 8, 9):
                    v_score += 4.6
                elif ic in (0, 7):
                    v_score += 4.5 if is_end else 0.8
                elif lens == "dark" and ic in (1, 6, 11) and not is_end:
                    v_score += 2.3  # Intentional gothic tension!
                elif ic == 5:
                    v_score -= 3.2 if lens == "strict" else 0.8
                else:
                    v_score -= 6.0 if lens == "strict" else 1.0
                if 3 <= st <= 17:
                    v_score += 1.0
                else:
                    v_score -= 0.35 * abs(st - 10)
            if is_end and (p % 12) == root_pc and side == "below":
                v_score += 2.5
            v_score += _seed_jitter(seed, i, p)

            if i == 0:
                row_dp.append((v_score, -1, 0))
                continue

            prev_mp = int(events[i - 1]["pitch"])
            dm = mp - prev_mp
            best_sc = -1e18
            best_prev = 0
            best_streak = 0
            for pi, prev_p in enumerate(cand_lists[i - 1]):
                prev_sc, _bp, prev_streak = dp[i - 1][pi]
                dc = p - prev_p
                prev_ic = abs(prev_p - prev_mp) % 12
                t_score = 0.0

                # Hard anti-parallel 5ths & 8ves!
                if dm != 0 and dc != 0 and dm * dc > 0:
                    if prev_ic == 7 and ic == 7:
                        t_score -= 22.0
                    elif prev_ic == 0 and ic == 0:
                        t_score -= 22.0
                    elif ic in (0, 7) and abs(dc if side == "above" else dm) >= 3:
                        t_score -= 6.0  # Direct 5th/8ve

                # Motion quality
                if dm != 0 and dc != 0 and dm * dc < 0:
                    t_score += 6.0 if style == "contrary" else 3.4
                elif (dm == 0) != (dc == 0):
                    t_score += 2.4
                elif dm == 0 and dc == 0:
                    t_score -= 1.8
                else:
                    # Similar / parallel
                    if style == "contrary":
                        t_score -= 3.6
                    else:
                        t_score -= 0.4

                # Avoid consecutive dissonances even in dark mode (resolve tension cleanly!)
                if prev_ic in (1, 2, 5, 6, 10, 11) and ic in (1, 2, 5, 6, 10, 11):
                    t_score -= 8.5
                if prev_ic in (1, 6, 11) and ic in (3, 4, 8, 9) and 1 <= abs(dc) <= 2:
                    t_score += 3.2  # Reward stepwise resolution out of dark bite!

                # Anti-robotic parallel 3rds/6ths streak cap
                is_par_imp = (
                    dm != 0 and dc != 0 and dm * dc > 0
                    and ((prev_ic in (3, 4) and ic in (3, 4)) or (prev_ic in (8, 9) and ic in (8, 9)))
                )
                streak = (prev_streak + 1) if is_par_imp else 0
                if streak >= 3:
                    t_score -= 3.5 * (streak - 2)

                # Smooth stepwise melodic line
                step = abs(dc)
                if 1 <= step <= 2:
                    t_score += 2.6
                elif 3 <= step <= 4:
                    t_score += 1.2
                elif step == 0:
                    t_score += 0.2
                elif step <= 7:
                    t_score -= 0.8 * (step - 4)
                else:
                    t_score -= 2.0 * (step - 5)

                tot = prev_sc + v_score + t_score
                if tot > best_sc:
                    best_sc = tot
                    best_prev = pi
                    best_streak = streak
            row_dp.append((best_sc, best_prev, best_streak))
        dp.append(row_dp)

    # Backtrack
    chosen_pitches = [0] * n
    cur_idx = max(range(len(dp[-1])), key=lambda k: dp[-1][k][0])
    for i in range(n - 1, -1, -1):
        chosen_pitches[i] = cand_lists[i][cur_idx]
        cur_idx = dp[i][cur_idx][1]

    out_notes: list[dict[str, Any]] = []
    for ev, cp in zip(events, chosen_pitches):
        vel = max(36, min(112, int(round(int(ev["vel"]) * 0.86))))
        out_notes.append(
            {
                "pitch": int(cp),
                "start_beat": _dec_str(float(ev["start"])),
                "dur_beats": _dec_str(float(ev["dur"])),
                "velocity": vel,
            }
        )
    return out_notes


def _generate_lament_bass(
    events: Sequence[Mapping[str, Any]],
    *,
    side: str,
    lens: str,
    base_key: str,
    key_changes: Sequence[Mapping[str, Any]],
    length_bars: float,
    bpb: float,
    seed: int,
) -> list[dict[str, Any]]:
    """Generate a descending chromatic/diatonic lament bass (*passus duriusculus*) synced to bar pulse."""
    n_bars = max(1, int(math.ceil(length_bars)))
    min_mel = min((int(e["pitch"]) for e in events), default=60)
    max_mel = max((int(e["pitch"]) for e in events), default=64)

    try:
        root0, mode0 = parse_key_signature(resolve_key_at_bar(0, base_key, key_changes))
    except Exception:
        root0, mode0 = 0, "minor"

    if side == "below":
        # Anchor comfortably below melody in C2..E3 range
        target_hi = max(36, min(56, min_mel - 5))
        anchor = 36 + root0
        while anchor + 12 <= target_hi:
            anchor += 12
        anchor = max(31, min(58, anchor))
    else:
        target_lo = min(84, max(64, max_mel + 5))
        anchor = 60 + root0
        while anchor < target_lo:
            anchor += 12
        anchor = max(55, min(88, anchor))

    # Choose iconic descending lament pattern
    if lens == "dark":
        # Full chromatic passus duriusculus (1 -> 7 -> b7 -> 6 -> b6 -> 5)
        cycle_4 = (0, -1, -2, -5) if (seed % 2 == 1) else (0, -1, -2, -3, -4, -5)
        steps = (0, -1, -2, -3, -4, -5) if n_bars >= 6 else (0, -1, -2, -5) if n_bars == 4 else cycle_4
    else:
        # Diatonic / Baroque descending tetrachord
        if mode0 in ("major", "lydian"):
            steps = (0, -1, -3, -5)
        elif mode0 == "phrygian":
            steps = (0, -2, -4, -5)
        else:
            steps = (0, -2, -4, -5) if n_bars <= 4 else (0, -1, -2, -3, -4, -5)

    # Decide harmonic step duration: 1 bar per lament step (or half-bar if phrase is very short <= 2 bars)
    step_dur = bpb if n_bars >= 3 else max(1.0, bpb * 0.5)
    total_beats = max(bpb, length_bars * bpb)
    n_steps = max(1, int(round(total_beats / step_dur)))

    # Helper to find melody pitch sounding at beat `t`
    def _mel_at(t: float) -> int | None:
        for ev in events:
            if float(ev["start"]) - 1e-4 <= t < float(ev["start"]) + float(ev["dur"]) - 1e-4:
                return int(ev["pitch"])
        return None

    out_notes: list[dict[str, Any]] = []
    prev_p: int | None = None
    for si in range(n_steps):
        t0 = si * step_dur
        if t0 >= total_beats - 1e-4:
            break
        dur = min(step_dur, total_beats - t0)
        bar0 = max(0, int(math.floor(t0 / max(0.25, bpb))))
        k_bar = resolve_key_at_bar(bar0, base_key, key_changes)
        try:
            r_bar, _ = parse_key_signature(k_bar)
        except Exception:
            r_bar = root0
        # Transpose anchor smoothly if modulation changes root
        bar_shift = ((r_bar - root0 + 6) % 12) - 6
        raw_off = steps[si % len(steps)]
        p = max(28, min(92, anchor + bar_shift + raw_off))

        # Anti-parallel 5th/8ve micro-guard against melody immediately before & at `t0`
        mel_p = _mel_at(t0)
        prev_m = _mel_at(t0 - 0.08) if t0 > 0.08 else None
        if prev_p is not None and prev_m is not None and mel_p is not None:
            dm = mel_p - prev_m
            dc = p - prev_p
            prev_ic = abs(prev_m - prev_p) % 12
            cur_ic = abs(mel_p - p) % 12
            if dm != 0 and dc != 0 and dm * dc > 0 and ((prev_ic == 7 and cur_ic == 7) or (prev_ic == 0 and cur_ic == 0)):
                # Prefer subtle downward step nudge preserving lament gravity
                for alt in (p - 1, p + 1, p - 2):
                    alt_ic = abs(mel_p - alt) % 12
                    if alt >= 28 and alt_ic not in (0, 7):
                        p = alt
                        break

        vel = 84 if (si % len(steps) == 0) else 76
        out_notes.append(
            {
                "pitch": int(p),
                "start_beat": _dec_str(t0),
                "dur_beats": _dec_str(max(0.25, dur)),
                "velocity": vel,
            }
        )
        prev_p = p
    return out_notes


def _generate_suspension_line(
    events: Sequence[Mapping[str, Any]],
    *,
    side: str,
    lens: str,
    base_key: str,
    key_changes: Sequence[Mapping[str, Any]],
    bpb: float,
    seed: int,
) -> list[dict[str, Any]]:
    """Generate a companion line weaving prepared, held, and downward-resolved suspensions (`4-3`/`7-6`/`9-8`/`2-3`)."""
    # Start from a smooth contrary backbone, then sculpt genuine tied suspensions wherever melody moves!
    backbone = _generate_dp_line(
        events,
        style="contrary",
        side=side,
        lens="strict" if lens == "strict" else "dark",
        base_key=base_key,
        key_changes=key_changes,
        bpb=bpb,
        seed=seed,
    )
    if len(events) < 2 or len(backbone) != len(events):
        return backbone

    notes_out: list[dict[str, Any]] = []
    i = 0
    n = len(events)
    while i < n:
        ev = events[i]
        base_p = int(backbone[i]["pitch"])
        sb = float(ev["start"])
        db = float(ev["dur"])
        vel = int(backbone[i]["velocity"])

        # Try to form a suspension preparing on `i`, holding across `i + 1`, and resolving mid-`i + 1`!
        made_susp = False
        if i + 1 < n:
            nxt_ev = events[i + 1]
            nsb = float(nxt_ev["start"])
            ndb = float(nxt_ev["dur"])
            mp0 = int(ev["pitch"])
            mp1 = int(nxt_ev["pitch"])
            if mp1 != mp0 and abs(nsb - (sb + db)) <= 0.15 and ndb >= 0.5:
                bar0 = max(0, int(math.floor(sb / max(0.25, bpb))))
                bar1 = max(0, int(math.floor(nsb / max(0.25, bpb))))
                sc0 = set(_scale_pitches_in_range(resolve_key_at_bar(bar0, base_key, key_changes), 28, 96))
                sc1 = set(_scale_pitches_in_range(resolve_key_at_bar(bar1, base_key, key_changes), 28, 96))

                # Search candidate preparation pitches near `base_p`
                lo_c = max(28, mp1 + 1) if side == "above" else max(28, mp1 - 19)
                hi_c = min(96, mp1 + 19) if side == "above" else min(88, mp1 - 1)
                best_cand: tuple[float, int, int] | None = None
                for p_prep in sorted(sc0):
                    if not (lo_c <= p_prep <= hi_c):
                        continue
                    ic_prep = abs(p_prep - mp0) % 12
                    if ic_prep not in (0, 3, 4, 7, 8, 9):
                        continue  # Must be consonant preparation!
                    st_susp = abs(p_prep - mp1)
                    ic_susp = st_susp % 12
                    p_res = _step_down_in_scale(p_prep, sc1)
                    if p_res is None:
                        continue
                    ic_res = abs(p_res - mp1) % 12
                    ok_pair = False
                    if side == "above" and p_prep > mp1:
                        if ic_susp == 5 and ic_res in (3, 4):
                            ok_pair = True  # 4-3
                        elif ic_susp in (10, 11) and ic_res in (8, 9):
                            ok_pair = True  # 7-6
                        elif st_susp in (13, 14) and ic_res == 0:
                            ok_pair = True  # 9-8
                    elif side == "below" and p_prep < mp1:
                        if ic_susp in (1, 2) and ic_res in (3, 4):
                            ok_pair = True  # 2-3 bass suspension
                    if not ok_pair:
                        continue
                    dist = abs(p_prep - base_p)
                    # Prefer close voice leading + classic 4-3 / 7-6 / 2-3
                    bonus = 2.0 if ic_susp in (5, 10, 11, 2) else 1.0
                    sc_val = bonus - 0.35 * dist + _seed_jitter(seed, i, p_prep)
                    if best_cand is None or sc_val > best_cand[0]:
                        best_cand = (sc_val, p_prep, p_res)

                if best_cand is not None:
                    _sv, p_prep, p_res = best_cand
                    hold_d = max(0.25, round(ndb * 0.5 * 4.0) / 4.0)
                    res_d = max(0.25, ndb - hold_d)
                    # Tied preparation + suspension hold!
                    notes_out.append(
                        {
                            "pitch": int(p_prep),
                            "start_beat": _dec_str(sb),
                            "dur_beats": _dec_str((nsb - sb) + hold_d),
                            "velocity": vel,
                        }
                    )
                    # Downward stepwise resolution!
                    notes_out.append(
                        {
                            "pitch": int(p_res),
                            "start_beat": _dec_str(nsb + hold_d),
                            "dur_beats": _dec_str(res_d),
                            "velocity": max(40, vel - 8),
                        }
                    )
                    i += 2
                    made_susp = True

        if not made_susp:
            notes_out.append(backbone[i])
            i += 1
    return notes_out


def generate_counterpoint_phrase(
    source_payload: Mapping[str, Any],
    *,
    style: str = "contrary",
    register: str = "auto",
    lens: str = "strict",
    key: str = "C major",
    seed: int = 0,
    name: str | None = None,
) -> dict[str, Any]:
    """Generate a deterministic companion counterpoint `phrase` payload from `source_payload`."""
    st = str(style or "contrary").strip().lower()
    if st not in VALID_CP_STYLES:
        raise ValueError(f"Invalid counterpoint style `{style}` (expected {'|'.join(VALID_CP_STYLES)})")
    ln = str(lens or "strict").strip().lower()
    if ln not in VALID_CP_LENSES:
        raise ValueError(f"Invalid counterpoint lens `{lens}` (expected {'|'.join(VALID_CP_LENSES)})")
    reg = str(register or "auto").strip().lower()
    if reg not in VALID_CP_REGISTERS:
        raise ValueError(f"Invalid register `{register}` (expected {'|'.join(VALID_CP_REGISTERS)})")

    raw_notes = list(source_payload.get("notes") or ())
    if not raw_notes:
        raise ValueError("Source phrase has no notes to generate counterpoint against")

    ts = str(source_payload.get("time_sig") or "4/4").strip() or "4/4"
    bpb = max(0.25, float(beats_per_bar(ts)))
    length_bars = max(1.0, float(_f(source_payload.get("length_bars", 4.0), 4.0)))
    key_changes = list(source_payload.get("key_changes") or ())

    # Extract cantus firmus contour
    pre_events = _extract_cantus_events(raw_notes, pick_high=True)
    side = _resolve_target_register(pre_events, style=st, register=reg)
    events = pre_events if side == "above" else _extract_cantus_events(raw_notes, pick_high=False)

    if st in ("contrary", "halo"):
        out_notes = _generate_dp_line(
            events,
            style=st,
            side=side,
            lens=ln,
            base_key=key,
            key_changes=key_changes,
            bpb=bpb,
            seed=int(seed),
        )
    elif st == "lament":
        out_notes = _generate_lament_bass(
            events,
            side=side,
            lens=ln,
            base_key=key,
            key_changes=key_changes,
            length_bars=length_bars,
            bpb=bpb,
            seed=int(seed),
        )
    else:
        out_notes = _generate_suspension_line(
            events,
            side=side,
            lens=ln,
            base_key=key,
            key_changes=key_changes,
            bpb=bpb,
            seed=int(seed),
        )

    base_name = str(source_payload.get("name") or "Phrase").strip() or "Phrase"
    style_lbl = STYLE_DISPLAY_LABELS.get(st, st.title())
    final_name = (str(name).strip() if name else "") or f"{base_name} ({style_lbl})"

    payload: dict[str, Any] = {
        "name": final_name,
        "notes": out_notes,
        "length_bars": length_bars,
    }
    if ts != "4/4":
        payload["time_sig"] = ts
    if key_changes:
        payload["key_changes"] = [dict(kc) for kc in key_changes if isinstance(kc, Mapping)]
    return payload
