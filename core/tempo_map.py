"""Pure stdlib closed-form Track Tempo Map (`bpm` automation curve) (`SPEC-056` / `WRK-063`).

Zero external dependencies (`G06-core-boundary` clean).
Integrates piecewise-linear and step BPM ramps analytically (`dt/db = 60 / bpm(b)`) so
`beat_to_sec` and `sec_to_beat` are strictly monotonic, exact inverses with zero drift.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

MIN_TEMPO_BPM = 20.0
MAX_TEMPO_BPM = 320.0


def clamp_bpm(val: float) -> float:
    v = float(val)
    if not math.isfinite(v):
        return 120.0
    return max(MIN_TEMPO_BPM, min(MAX_TEMPO_BPM, v))


@dataclass(frozen=True)
class TempoSegment:
    """One piecewise tempo interval over `[start_beat, end_beat)` (`end_beat=inf` for final tail)."""

    start_beat: float
    end_beat: float
    start_bpm: float
    end_bpm: float
    start_sec: float
    end_sec: float

    def beat_to_sec_local(self, beat: float) -> float:
        db = float(beat) - self.start_beat
        if db <= 0.0:
            return self.start_sec
        span_b = self.end_beat - self.start_beat
        b0, b1 = self.start_bpm, self.end_bpm
        if not math.isfinite(span_b) or span_b <= 1e-9 or abs(b1 - b0) <= 1e-6:
            return self.start_sec + db * (60.0 / b0)
        slope = (b1 - b0) / span_b
        b_cur = max(MIN_TEMPO_BPM, b0 + slope * db)
        return self.start_sec + (60.0 / slope) * math.log(b_cur / b0)

    def sec_to_beat_local(self, sec: float) -> float:
        dt = float(sec) - self.start_sec
        if dt <= 0.0:
            return self.start_beat
        span_b = self.end_beat - self.start_beat
        b0, b1 = self.start_bpm, self.end_bpm
        if not math.isfinite(span_b) or span_b <= 1e-9 or abs(b1 - b0) <= 1e-6:
            return self.start_beat + dt * (b0 / 60.0)
        slope = (b1 - b0) / span_b
        b_cur = b0 * math.exp(dt * slope / 60.0)
        return self.start_beat + (b_cur - b0) / slope

    def bpm_at(self, beat: float) -> float:
        span_b = self.end_beat - self.start_beat
        if not math.isfinite(span_b) or span_b <= 1e-9 or abs(self.end_bpm - self.start_bpm) <= 1e-6:
            return self.start_bpm
        frac = max(0.0, min(1.0, (float(beat) - self.start_beat) / span_b))
        return self.start_bpm + frac * (self.end_bpm - self.start_bpm)


class TempoMap:
    """Exact invertible piecewise beat <-> seconds tempo map (`SPEC-056`)."""

    def __init__(self, base_bpm: float, segments: Sequence[TempoSegment] | None = None, sig: tuple[Any, ...] = ()) -> None:
        self.base_bpm: float = clamp_bpm(base_bpm)
        self.segments: tuple[TempoSegment, ...] = tuple(segments or ())
        self._seg_beats: tuple[float, ...] = tuple(s.start_beat for s in self.segments)
        self._seg_secs: tuple[float, ...] = tuple(s.start_sec for s in self.segments)
        self.is_constant: bool = (
            len(self.segments) <= 1
            and all(abs(s.start_bpm - self.base_bpm) <= 1e-6 and abs(s.end_bpm - self.base_bpm) <= 1e-6 for s in self.segments)
        )
        self.sig: tuple[Any, ...] = sig

    @classmethod
    def constant(cls, bpm: float) -> "TempoMap":
        b = clamp_bpm(bpm)
        return cls(b, [TempoSegment(0.0, math.inf, b, b, 0.0, math.inf)], sig=(round(b, 4),))

    @classmethod
    def from_automation_segments(
        cls,
        base_bpm: float,
        auto_segments: Sequence[tuple[float, float, Sequence[Mapping[str, Any]]]],
    ) -> "TempoMap":
        """Build a closed-form `TempoMap` from `track.automations` targeting `("master", "bpm")`."""
        b_base = clamp_bpm(base_bpm)
        if not auto_segments:
            return cls.constant(b_base)

        # Collect sorted piecewise `(start_b, end_b, start_bpm, end_bpm)` spans across all segments
        ordered = sorted(auto_segments, key=lambda item: float(item[0]))
        raw_spans: list[tuple[float, float, float, float]] = []
        sig_parts: list[Any] = [round(b_base, 4)]
        cur_beat = 0.0
        cur_bpm = b_base

        for sb_raw, dur_raw, pts_raw in ordered:
            sb = max(0.0, float(sb_raw))
            pts = sorted(
                (
                    max(0.0, float(pt.get("beat", pt.get("t", 0.0)))),
                    clamp_bpm(float(pt.get("value", pt.get("v", b_base)))),
                    str(pt.get("interp", "linear")).strip().lower(),
                )
                for pt in pts_raw
            )
            if not pts:
                continue
            first_abs_b = sb + pts[0][0]
            if first_abs_b > cur_beat + 1e-6:
                raw_spans.append((cur_beat, first_abs_b, cur_bpm, cur_bpm))
                cur_beat = first_abs_b
            cur_bpm = pts[0][1]
            sig_parts.append((round(sb, 4), round(float(dur_raw), 4), tuple((round(pb, 4), round(pv, 3), pi) for pb, pv, pi in pts)))

            for idx in range(len(pts) - 1):
                b_a, v_a, interp_a = pts[idx]
                b_b, v_b, _ = pts[idx + 1]
                abs_a = max(cur_beat, sb + b_a)
                abs_b = sb + b_b
                if abs_b <= abs_a + 1e-6:
                    cur_bpm = v_b
                    continue
                if interp_a == "step":
                    raw_spans.append((abs_a, abs_b, v_a, v_a))
                else:
                    raw_spans.append((abs_a, abs_b, v_a, v_b))
                cur_beat = abs_b
                cur_bpm = v_b

            # Honor explicit segment end with latched last BPM
            seg_end = sb + max(0.0, float(dur_raw))
            if seg_end > cur_beat + 1e-6:
                raw_spans.append((cur_beat, seg_end, cur_bpm, cur_bpm))
                cur_beat = seg_end

        # Final infinite tail latching the terminal BPM (`BUG-034` convention)
        raw_spans.append((cur_beat, math.inf, cur_bpm, cur_bpm))

        built: list[TempoSegment] = []
        t_acc = 0.0
        for s_b, e_b, b0, b1 in raw_spans:
            if math.isfinite(e_b):
                db = e_b - s_b
                if db <= 1e-9:
                    continue
                if abs(b1 - b0) <= 1e-6:
                    dt = db * (60.0 / b0)
                else:
                    dt = (60.0 * db / (b1 - b0)) * math.log(b1 / b0)
                t_next = t_acc + dt
            else:
                t_next = math.inf
            built.append(TempoSegment(s_b, e_b, b0, b1, t_acc, t_next))
            t_acc = t_next

        return cls(b_base, built, sig=tuple(sig_parts))

    def bpm_at_beat(self, beat: float) -> float:
        b = float(beat)
        if self.is_constant or b <= 0.0:
            return self.segments[0].start_bpm if self.segments else self.base_bpm
        idx = max(0, bisect_right(self._seg_beats, b) - 1)
        return self.segments[idx].bpm_at(b)

    def beat_to_sec(self, beat: float) -> float:
        b = float(beat)
        if self.is_constant:
            return b * (60.0 / self.base_bpm)
        if b < 0.0:
            return b * (60.0 / self.segments[0].start_bpm)
        idx = max(0, bisect_right(self._seg_beats, b) - 1)
        return self.segments[idx].beat_to_sec_local(b)

    def sec_to_beat(self, sec: float) -> float:
        t = float(sec)
        if self.is_constant:
            return t * (self.base_bpm / 60.0)
        if t < 0.0:
            return t * (self.segments[0].start_bpm / 60.0)
        idx = max(0, bisect_right(self._seg_secs, t) - 1)
        return self.segments[idx].sec_to_beat_local(t)

    def clip_local_signature(
        self,
        start_beat: float,
        end_beat: float,
        *,
        ref_bpm: float | None = None,
    ) -> tuple[tuple[float, float, float, float], ...] | None:
        """Return a shift-invariant local tempo signature over `[start_beat, end_beat)`.

        Returns `None` when the tempo over `[start_beat, end_beat)` is flat and matches `ref_bpm`
        (allowing 0 ms reuse of an already-rendered constant-BPM take). Otherwise returns a
        canonical tuple of relative `(rel_start_b, rel_end_b, start_bpm, end_bpm)` segments so
        identical clips placed at different beats inside the same flat tempo region share one cache key.
        """
        s_b = float(start_beat)
        e_b = max(s_b + 1e-4, float(end_beat))
        if self.is_constant:
            if ref_bpm is not None and abs(self.base_bpm - float(ref_bpm)) <= 1e-3:
                return None
            return ((0.0, round(e_b - s_b, 4), round(self.base_bpm, 4), round(self.base_bpm, 4)),)

        rel: list[tuple[float, float, float, float]] = []
        if s_b < 0.0:
            b0 = self.segments[0].start_bpm
            a_end = min(0.0, e_b)
            rel.append((0.0, round(a_end - s_b, 4), round(b0, 4), round(b0, 4)))
        for seg in self.segments:
            if seg.end_beat <= s_b + 1e-6 or seg.start_beat >= e_b - 1e-6:
                continue
            a = max(s_b, seg.start_beat)
            b = min(e_b, seg.end_beat)
            if b <= a + 1e-6:
                continue
            ba = seg.bpm_at(a)
            bb = seg.bpm_at(b)
            rel.append((round(a - s_b, 4), round(b - s_b, 4), round(ba, 4), round(bb, 4)))

        if not rel:
            b_fallback = self.bpm_at_beat(s_b)
            rel = [(0.0, round(e_b - s_b, 4), round(b_fallback, 4), round(b_fallback, 4))]

        if (
            ref_bpm is not None
            and len(rel) == 1
            and abs(rel[0][2] - float(ref_bpm)) <= 1e-3
            and abs(rel[0][3] - float(ref_bpm)) <= 1e-3
        ):
            return None
        return tuple(rel)
