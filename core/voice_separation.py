"""Stochastic local-search polyphonic MIDI voice separation (`SPEC-091`).

Pure-stdlib implementation ported and fixed from Henri's legacy C voice
separator (`voice_separation.c`):

- 5-term musical cost function per overlapping time slice:
  1. ``pitch_penalty``: exponentially weighted lookback pitch continuity
  2. ``gap_penalty``: temporal rest/gap continuity + controlled new-voice entry
  3. ``chord_penalty``: duration/range/onset spread within same-voice chords
  4. ``overlap_penalty``: intra-voice note overlap penalty
  5. ``cross_penalty``: voice-crossing penalty across active voices
- Fixes all 7 legacy C defects: packed cross-penalty arrays, deterministic
  tie-breaking, zero-duration division guards, ``max_voices <= 1`` OOB guard,
  controlled new-voice entry cost (preventing spurious voice proliferation on
  solo notes while allowing genuine new polyphonic entries), stable input
  sorting by ``(onset, pitch, offset)``, and pitch-ordered output voices
  (highest mean pitch -> lowest mean pitch).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any, Callable, Mapping, Sequence

LCG_A = 1664525
LCG_C = 1013904223
LCG_M = 4294967296  # 2^32
_EPS = 1e-9


@dataclass(frozen=True)
class VoiceSeparationConfig:
    """Tunable parameters for stochastic local-search voice separation."""

    max_voices: int = 6
    pitch_penalty: float = 1.0
    gap_penalty: float = 0.5
    chord_penalty: float = 1.0
    overlap_penalty: float = 1.0
    cross_penalty: float = 1.0
    new_voice_penalty: float = 0.75
    chord_spread: float = 0.0
    pitch_lookback: int = 2
    seed: int = 0
    restarts: int = 1


@dataclass(frozen=True)
class CostVector:
    """Cost breakdown emitted to optional monitor callbacks."""

    pp: float = 0.0
    gp: float = 0.0
    cp: float = 0.0
    op: float = 0.0
    rp: float = 0.0
    total: float = 0.0


MonitorFn = Callable[[int, int, list[list[int]], CostVector, int], None]


def _overlaps(onsets: list[float], offsets: list[float], a: int, b: int) -> bool:
    oa, ob = onsets[a], onsets[b]
    return (oa <= ob and offsets[a] > ob + _EPS) or (oa > ob and offsets[b] > oa + _EPS)


class _LcgRng:
    """Deterministic 32-bit Numerical Recipes LCG matching the C implementation."""

    __slots__ = ("state",)

    def __init__(self, seed: int = 0) -> None:
        self.state = int(seed) & 0xFFFFFFFF

    def next_u32(self) -> int:
        self.state = (LCG_A * self.state + LCG_C) & 0xFFFFFFFF
        return self.state

    def random(self) -> float:
        return self.next_u32() / float(LCG_M)

    def randrange(self, lo: int, hi: int) -> int:
        if hi <= lo:
            return lo
        return (self.next_u32() % (hi - lo)) + lo


class _SeparationState:
    __slots__ = (
        "n",
        "onsets",
        "offsets",
        "durations",
        "pitches",
        "chord",
        "voice",
        "link",
        "cfg",
        "rng",
        "monitor",
    )

    def __init__(
        self,
        onsets: list[float],
        offsets: list[float],
        pitches: list[int],
        cfg: VoiceSeparationConfig,
        monitor: MonitorFn | None,
    ) -> None:
        self.n = len(onsets)
        self.onsets = onsets
        self.offsets = offsets
        self.durations = [max(0.0, off - on) for on, off in zip(onsets, offsets)]
        self.pitches = pitches
        self.chord = [0] * self.n
        self.voice = [0] * self.n
        self.link = [-1] * self.n
        self.cfg = cfg
        self.rng = _LcgRng(cfg.seed)
        self.monitor = monitor

    def previous_chord(self, i: int) -> int:
        ch = self.chord[i]
        nxt = self.link[i]
        while nxt >= 0:
            if self.chord[nxt] != ch:
                return nxt
            nxt = self.link[nxt]
        return -1

    def chord_closest_pitch(self, i: int, ref_pitch: float) -> float:
        ch = self.chord[i]
        best_p = float(self.pitches[i])
        best_d = abs(best_p - ref_pitch)
        nxt = self.link[i]
        while nxt >= 0 and self.chord[nxt] == ch:
            p = float(self.pitches[nxt])
            d = abs(p - ref_pitch)
            if d < best_d:
                best_p = p
                best_d = d
            nxt = self.link[nxt]
        return best_p

    def average_chord_pitch(self, i: int) -> float:
        ch = self.chord[i]
        total = float(self.pitches[i])
        cnt = 1
        nxt = self.link[i]
        while nxt >= 0 and self.chord[nxt] == ch:
            total += float(self.pitches[nxt])
            cnt += 1
            nxt = self.link[nxt]
        return total / cnt

    def pitch_penalty(self, start: int, cands: list[int]) -> float:
        p_d = 0.0
        lookback = max(0, self.cfg.pitch_lookback)
        pitches = self.pitches
        link = self.link
        for v in range(self.cfg.max_voices):
            i = cands[v]
            pv_d = 0.0
            while i >= start:
                j = self.previous_chord(i)
                if j >= 0:
                    ref_p = float(pitches[i])
                    p = self.chord_closest_pitch(j, ref_p)
                    k = 0
                    while k < lookback:
                        j = self.previous_chord(j)
                        if j < 0:
                            break
                        k += 1
                        p = 0.8 * p + 0.2 * self.chord_closest_pitch(j, ref_p)
                    step_pen = min(1.0, abs(ref_p - p) / 48.0)
                    pv_d += (1.0 - pv_d) * step_pen
                i = link[i]
            p_d += (1.0 - p_d) * pv_d
        return p_d

    def gap_penalty(self, start: int, links: list[int], cands: list[int], offsets: list[float]) -> float:
        g_d = 0.0
        c_notes = 0
        min_active_off: float | None = None
        for w in range(self.cfg.max_voices):
            if links[w] >= 0:
                if min_active_off is None or offsets[w] < min_active_off:
                    min_active_off = offsets[w]

        onsets = self.onsets
        link = self.link
        for v in range(self.cfg.max_voices):
            i = cands[v]
            if i < start:
                continue
            while link[i] >= start:
                i = link[i]
            onset = onsets[i]
            if links[v] >= 0 and min_active_off is not None and offsets[v] < onset - _EPS:
                # Smooth bounded rest penalty (`BUG-119`): a short 1-4 beat rest stays
                # gentle instead of normalizing to 1.0 and abandoning resting voices.
                denom = max(32.0, onset - min_active_off)
                g_d += max(0.0, min(1.0, (onset - offsets[v]) / denom))
            c_notes += 1
        return 0.0 if c_notes == 0 else g_d / c_notes

    def chord_penalty(self, start: int, cands: list[int]) -> float:
        c_d = 0.0
        onsets = self.onsets
        durs = self.durations
        pitches = self.pitches
        chord = self.chord
        link = self.link
        for v in range(self.cfg.max_voices):
            i = cands[v]
            while i >= start:
                ch = chord[i]
                min_on = max_on = onsets[i]
                min_du = max_du = durs[i]
                min_p = max_p = pitches[i]
                nxt = link[i]
                while nxt >= 0 and chord[nxt] == ch:
                    on = onsets[nxt]
                    du = durs[nxt]
                    pi = pitches[nxt]
                    if on < min_on:
                        min_on = on
                    if on > max_on:
                        max_on = on
                    if du < min_du:
                        min_du = du
                    if du > max_du:
                        max_du = du
                    if pi < min_p:
                        min_p = pi
                    if pi > max_p:
                        max_p = pi
                    nxt = link[nxt]
                if max_du > _EPS:
                    p_dur = 1.0 - (min_du / max_du)
                    p_on = max(0.0, min(1.0, (max_on - min_on) / max_du))
                else:
                    p_dur = 0.0
                    p_on = 0.0
                p_range = min(1.0, (max_p - min_p) / 24.0)
                p = p_dur + (1.0 - p_dur) * p_range
                p = p + (1.0 - p) * p_on
                c_d += (1.0 - c_d) * p
                i = self.previous_chord(i)
        return c_d

    def overlap_penalty(self, start: int, stop: int, links: list[int]) -> float:
        o_d = 0.0
        onsets = self.onsets
        offsets = self.offsets
        durs = self.durations
        chord = self.chord
        voice = self.voice
        for v in range(self.cfg.max_voices):
            ov_d = 0.0
            prev = links[v]
            for nxt in range(start, stop):
                if voice[nxt] != v:
                    continue
                if prev < 0:
                    prev = nxt
                    continue
                if _overlaps(onsets, offsets, prev, nxt):
                    prev_dur = durs[prev]
                    if prev_dur > _EPS:
                        o_dist = 1.0 - (onsets[nxt] - onsets[prev]) / prev_dur
                    else:
                        o_dist = 1.0
                    ov_d += (1.0 - ov_d) * max(0.0, min(1.0, o_dist))
                if chord[prev] != chord[nxt]:
                    prev = nxt
            o_d += (1.0 - o_d) * ov_d
        return o_d

    def cross_penalty(self, links: list[int], cands: list[int]) -> float:
        """Compare relative pitch ordering of voices active in both prior & candidate slices."""
        pairs0: list[tuple[float, int]] = []
        pairs1: list[tuple[float, int]] = []
        for v in range(self.cfg.max_voices):
            if links[v] >= 0 and cands[v] >= 0:
                pairs0.append((self.average_chord_pitch(links[v]), v))
                pairs1.append((self.average_chord_pitch(cands[v]), v))
        if len(pairs0) <= 1:
            return 0.0
        # Sort by pitch with deterministic tie-breaking on prior voice order.
        pairs0.sort(key=lambda x: (x[0], x[1]))
        rank0 = {v: idx for idx, (_, v) in enumerate(pairs0)}
        pairs1.sort(key=lambda x: (x[0], rank0[x[1]]))
        for (_, v0), (_, v1) in zip(pairs0, pairs1):
            if v0 != v1:
                return 1.0
        return 0.0

    def total_cost(
        self,
        start: int,
        stop: int,
        links: list[int],
        cands: list[int],
        offsets: list[float],
        stage: int,
    ) -> float:
        for v in range(self.cfg.max_voices):
            cands[v] = links[v]
        link = self.link
        voice = self.voice
        for i in range(start, stop):
            vi = voice[i]
            link[i] = cands[vi]
            cands[vi] = i

        cfg = self.cfg
        pp = cfg.pitch_penalty * self.pitch_penalty(start, cands) if cfg.pitch_penalty else 0.0
        gp = cfg.gap_penalty * self.gap_penalty(start, links, cands, offsets) if cfg.gap_penalty else 0.0
        if cfg.new_voice_penalty > 0.0 and any(lk >= 0 for lk in links):
            # Standalone entry cost per newly opened voice mid-piece (`BUG-119`):
            # strictly cheaper than intra-voice overlap (~1.0), strictly costlier than
            # continuing an existing resting voice.
            new_voices_opened = sum(1 for v in range(cfg.max_voices) if links[v] < 0 and cands[v] >= start)
            gp += new_voices_opened * cfg.new_voice_penalty
        cp = cfg.chord_penalty * self.chord_penalty(start, cands) if cfg.chord_penalty else 0.0
        op = cfg.overlap_penalty * self.overlap_penalty(start, stop, links) if cfg.overlap_penalty else 0.0
        rp = cfg.cross_penalty * self.cross_penalty(links, cands) if cfg.cross_penalty else 0.0
        total = pp + gp + cp + op + rp

        if self.monitor is not None:
            vlist: list[list[int]] = [[] for _ in range(cfg.max_voices)]
            for i in range(start, stop):
                vlist[voice[i]].append(i)
            self.monitor(start, stop, vlist, CostVector(pp=pp, gp=gp, cp=cp, op=op, rp=rp, total=total), stage)
        return total

    def _lowest_cost_neighbor(
        self,
        start: int,
        stop: int,
        links: list[int],
        cands: list[int],
        offsets: list[float],
    ) -> None:
        best_index = start
        best_voice = self.voice[start]
        best_cost = self.total_cost(start, stop, links, cands, offsets, 1)
        max_v = self.cfg.max_voices
        voice = self.voice
        for i in range(start, stop):
            orig_v = voice[i]
            for j in range(max_v):
                if j == orig_v:
                    continue
                voice[i] = j
                new_cost = self.total_cost(start, stop, links, cands, offsets, 2)
                if new_cost < best_cost - 1e-12:
                    best_index = i
                    best_voice = j
                    best_cost = new_cost
            voice[i] = orig_v
        voice[best_index] = best_voice

    def _random_neighbor(self, start: int, stop: int) -> None:
        if self.cfg.max_voices <= 1 or stop <= start:
            return
        idx = self.rng.randrange(start, stop)
        v_idx = self.rng.randrange(0, self.cfg.max_voices - 1)
        if v_idx >= self.voice[idx]:
            v_idx += 1
        self.voice[idx] = v_idx

    def _solve_slice(
        self,
        start: int,
        stop: int,
        links: list[int],
        cands: list[int],
        offsets: list[float],
    ) -> None:
        span = stop - start
        max_v = self.cfg.max_voices
        if max_v <= 1:
            for i in range(start, stop):
                self.voice[i] = 0
                self.link[i] = links[0]
                links[0] = i
                if self.offsets[i] > offsets[0]:
                    offsets[0] = self.offsets[i]
            return

        overall_best = [0] * span
        overall_best_cost = float("inf")
        restarts = max(1, int(self.cfg.restarts))
        max_iters = span * max_v * 3

        for r in range(restarts):
            if r == 0:
                for k in range(span):
                    self.voice[start + k] = 0
            else:
                for k in range(span):
                    self.voice[start + k] = self.rng.randrange(0, max_v)
            best = [self.voice[start + k] for k in range(span)]
            best_cost = self.total_cost(start, stop, links, cands, offsets, 0)
            no_improve = 0
            while no_improve < max_iters:
                if self.rng.random() <= 0.8:
                    self._lowest_cost_neighbor(start, stop, links, cands, offsets)
                else:
                    self._random_neighbor(start, stop)
                new_cost = self.total_cost(start, stop, links, cands, offsets, 3)
                if new_cost < best_cost - 1e-12:
                    best = [self.voice[start + k] for k in range(span)]
                    best_cost = new_cost
                    no_improve = 0
                else:
                    no_improve += 1
            if best_cost < overall_best_cost - 1e-12:
                overall_best_cost = best_cost
                overall_best = best

        for k in range(span):
            self.voice[start + k] = overall_best[k]
        if self.monitor is not None:
            self.total_cost(start, stop, links, cands, offsets, 4)

        for k in range(span):
            idx = start + k
            v = overall_best[k]
            self.link[idx] = links[v]
            links[v] = idx
            if self.offsets[idx] > offsets[v]:
                offsets[v] = self.offsets[idx]

    def run(self) -> list[list[int]]:
        if self.n == 0:
            return []
        max_v = self.cfg.max_voices
        offsets = [self.onsets[0]] * max_v
        links = [-1] * max_v
        cands = [-1] * max_v

        start = 0
        stop = 0
        chord_id = 0
        while True:
            start = stop
            while stop < self.n:
                if all(_overlaps(self.onsets, self.offsets, i, stop) for i in range(start, stop)):
                    stop += 1
                else:
                    break
            if start >= stop:
                break

            base_onset = self.onsets[start]
            for i in range(start, stop):
                if self.onsets[i] - base_onset > self.cfg.chord_spread + _EPS:
                    chord_id += 1
                    base_onset = self.onsets[i]
                self.chord[i] = chord_id
            chord_id += 1

            self._solve_slice(start, stop, links, cands, offsets)

        buckets: list[list[int]] = [[] for _ in range(max_v)]
        for i in range(self.n):
            buckets[self.voice[i]].append(i)
        return [b for b in buckets if b]


def separate_voices(
    onsets: Sequence[float],
    offsets: Sequence[float],
    pitches: Sequence[int],
    *,
    config: VoiceSeparationConfig | None = None,
    monitor: MonitorFn | None = None,
) -> list[list[int]]:
    """Separate polyphonic notes into non-empty horizontal voice layers.

    Returns lists of original input indices ``0..N-1`` ordered from **highest**
    mean pitch to **lowest** mean pitch.
    """
    n = len(onsets)
    if len(offsets) != n or len(pitches) != n:
        raise ValueError("`onsets`, `offsets`, and `pitches` must have equal length")
    if n == 0:
        return []

    cfg = config or VoiceSeparationConfig()
    clamped_max_v = max(1, min(16, int(cfg.max_voices)))
    if clamped_max_v != cfg.max_voices:
        cfg = VoiceSeparationConfig(
            max_voices=clamped_max_v,
            pitch_penalty=cfg.pitch_penalty,
            gap_penalty=cfg.gap_penalty,
            chord_penalty=cfg.chord_penalty,
            overlap_penalty=cfg.overlap_penalty,
            cross_penalty=cfg.cross_penalty,
            new_voice_penalty=cfg.new_voice_penalty,
            chord_spread=cfg.chord_spread,
            pitch_lookback=cfg.pitch_lookback,
            seed=cfg.seed,
            restarts=cfg.restarts,
        )

    # Sort stably by (onset, pitch, offset) and map back to caller indices on output.
    order = sorted(range(n), key=lambda i: (float(onsets[i]), int(pitches[i]), float(offsets[i]), i))
    s_on = [float(onsets[i]) for i in order]
    s_off = [max(float(onsets[i]), float(offsets[i])) for i in order]
    s_pit = [int(pitches[i]) for i in order]

    state = _SeparationState(s_on, s_off, s_pit, cfg, monitor)
    sorted_groups = state.run()

    # Map indices back to original caller order and sort voices highest -> lowest mean pitch.
    orig_groups: list[list[int]] = []
    for grp in sorted_groups:
        orig_idxs = [order[k] for k in grp]
        orig_idxs.sort(key=lambda i: (float(onsets[i]), int(pitches[i]), i))
        orig_groups.append(orig_idxs)

    orig_groups.sort(
        key=lambda grp: (
            -(sum(int(pitches[i]) for i in grp) / len(grp)),
            min(float(onsets[i]) for i in grp),
        )
    )
    return orig_groups


def voice_role_labels(n_voices: int) -> list[str]:
    """Human-readable musical voice labels ordered highest -> lowest."""
    if n_voices <= 0:
        return []
    if n_voices == 1:
        return ["Voice 1"]
    if n_voices == 2:
        return ["Upper", "Bass"]
    if n_voices == 3:
        return ["Soprano", "Inner", "Bass"]
    if n_voices == 4:
        return ["Soprano", "Alto", "Tenor", "Bass"]
    return [f"Voice {i + 1}" for i in range(n_voices)]


def _to_float_beat(raw: Any) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, Decimal):
        return float(raw)
    if isinstance(raw, Fraction):
        return float(raw)
    s = str(raw).strip()
    if "/" in s:
        return float(Fraction(s))
    return float(s)


def _unique_name(candidate: str, taken: set[str]) -> str:
    if candidate not in taken:
        taken.add(candidate)
        return candidate
    idx = 2
    while f"{candidate} {idx}" in taken:
        idx += 1
    out = f"{candidate} {idx}"
    taken.add(out)
    return out


def split_phrase_into_voices(
    payload: Mapping[str, Any],
    *,
    base_name: str,
    existing_names: Sequence[str] = (),
    config: VoiceSeparationConfig | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """Split a canonical Super Studio ``phrase`` payload into per-voice phrase payloads.

    Preserves ``time_sig``, ``length_bars``, ``key_changes``, and ``shells``
    while omitting empty optional keys for zero ``v1`` hash drift.
    """
    raw_notes = list(payload.get("notes") or [])
    if not raw_notes:
        return []

    onsets: list[float] = []
    offsets: list[float] = []
    pitches: list[int] = []
    for n in raw_notes:
        sb = _to_float_beat(n.get("start_beat", 0))
        db = max(0.0, _to_float_beat(n.get("dur_beats", 0.25)))
        onsets.append(sb)
        offsets.append(sb + db)
        pitches.append(int(n.get("pitch", 60)))

    groups = separate_voices(onsets, offsets, pitches, config=config)
    labels = voice_role_labels(len(groups))
    taken = {str(nm) for nm in existing_names}
    clean_base = str(base_name or payload.get("name") or "Phrase").strip() or "Phrase"

    out: list[tuple[str, dict[str, Any]]] = []
    for lbl, idxs in zip(labels, groups):
        v_name = _unique_name(f"{clean_base} ({lbl})", taken)
        v_notes = [dict(raw_notes[i]) for i in idxs]
        pl: dict[str, Any] = {
            "name": v_name,
            "time_sig": str(payload.get("time_sig") or "4/4"),
            "length_bars": int(payload.get("length_bars") or 1),
            "notes": v_notes,
        }
        if payload.get("key_changes"):
            pl["key_changes"] = [dict(kc) for kc in payload["key_changes"]]
        if payload.get("shells"):
            pl["shells"] = [dict(sh) for sh in payload["shells"]]
        if payload.get("key_override"):
            pl["key_override"] = str(payload["key_override"])
        out.append((v_name, pl))
    return out


def extract_single_voice_phrase(
    payload: Mapping[str, Any],
    *,
    voice_index: int,
    base_name: str = "",
    voice_role: str = "",
    config: VoiceSeparationConfig | None = None,
    name: str = "",
) -> dict[str, Any]:
    """Recompute a single derived voice phrase (`phrase.split_voice`) from a source phrase.

    If edits to the source phrase reduce the active voice count below
    ``voice_index + 1``, returns a valid empty-note phrase carrying the source's
    meter/bar/key metadata so DAG recomputation never crashes.
    """
    raw_notes = list(payload.get("notes") or [])
    clean_base = str(base_name or payload.get("name") or "Phrase").strip() or "Phrase"
    idx = max(0, int(voice_index))

    v_notes: list[dict[str, Any]] = []
    inferred_role = str(voice_role or "").strip()
    if raw_notes:
        onsets: list[float] = []
        offsets: list[float] = []
        pitches: list[int] = []
        for n in raw_notes:
            sb = _to_float_beat(n.get("start_beat", 0))
            db = max(0.0, _to_float_beat(n.get("dur_beats", 0.25)))
            onsets.append(sb)
            offsets.append(sb + db)
            pitches.append(int(n.get("pitch", 60)))
        groups = separate_voices(onsets, offsets, pitches, config=config)
        labels = voice_role_labels(len(groups))
        if idx < len(groups):
            v_notes = [dict(raw_notes[i]) for i in groups[idx]]
            if not inferred_role and idx < len(labels):
                inferred_role = labels[idx]

    role_lbl = inferred_role or f"Voice {idx + 1}"
    disp = str(name or "").strip() or f"{clean_base} ({role_lbl})"
    pl: dict[str, Any] = {
        "name": disp,
        "time_sig": str(payload.get("time_sig") or "4/4"),
        "length_bars": int(payload.get("length_bars") or 1),
        "notes": v_notes,
    }
    if payload.get("key_changes"):
        pl["key_changes"] = [dict(kc) for kc in payload["key_changes"]]
    if payload.get("shells"):
        pl["shells"] = [dict(sh) for sh in payload["shells"]]
    if payload.get("key_override"):
        pl["key_override"] = str(payload["key_override"])
    return pl
