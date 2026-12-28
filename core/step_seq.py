"""Pure-stdlib Elektron-Style Step Sequencer Evaluator (`core/step_seq.py`, `WRK-072` / `SPEC-068`).

Zero third-party, NumPy, UI, or GPU imports (`G06-core-boundary` clean).
Evaluates:
  - Polymetric lane loop lengths (`phrase.lane_lengths`: `{str(pitch): steps_in_16ths}`)
  - Deterministic seeded per-step hit probability (`note.prob` in `(0, 1]`)
  - Per-step WASM synth parameter locks (`note.p_locks`: `{knob_id: value}`) compiled into
    step-interpolated `knob_curves` compatible with `WRK-062` per-block WASM automation.
"""
from __future__ import annotations

from decimal import Decimal
import hashlib
from typing import Any, Mapping, Sequence

from .kinds import beats_per_bar

STEP_BEATS = 0.25


def has_elektron_features(phrase_payload: Mapping[str, Any]) -> bool:
    """Fast check returning True iff `phrase_payload` uses `lane_lengths`, `prob`, or `p_locks`."""
    if phrase_payload.get("lane_lengths"):
        return True
    for nt in phrase_payload.get("notes") or ():
        if not isinstance(nt, Mapping):
            continue
        if nt.get("prob") is not None or nt.get("p_locks"):
            return True
    return False


def _deterministic_unit_hash(seed: int, pitch: int, beat: float, idx: int) -> float:
    """Deterministic uniform `[0.0, 1.0)` draw from `(seed, pitch, beat, idx)` with zero global RNG state."""
    msg = f"ss-step-prob:{int(seed)}:{int(pitch)}:{round(float(beat), 4):.4f}:{int(idx)}".encode("utf-8")
    digest = hashlib.sha256(msg).digest()
    val64 = int.from_bytes(digest[:8], "big")
    return float(val64) / float(1 << 64)


def expand_polymetric_notes(
    notes: Sequence[Mapping[str, Any]],
    *,
    core_beats: float,
    lane_lengths: Mapping[str, Any] | None = None,
    step_beats: float = STEP_BEATS,
) -> list[dict[str, Any]]:
    """Expand any pitch listed in `lane_lengths` (`{pitch: steps}`) across `[0, core_beats)`."""
    if not lane_lengths:
        return [dict(nt) for nt in notes]
    ll_map: dict[int, int] = {}
    for k, v in lane_lengths.items():
        try:
            p_i = int(str(k))
            st_i = int(v)
            if 0 <= p_i <= 127 and 1 <= st_i <= 64:
                ll_map[p_i] = st_i
        except (TypeError, ValueError):
            continue
    if not ll_map:
        return [dict(nt) for nt in notes]

    out: list[dict[str, Any]] = []
    poly_buckets: dict[int, list[dict[str, Any]]] = {}
    for raw_nt in notes:
        nt = dict(raw_nt)
        p_i = int(nt.get("pitch", 60))
        if p_i in ll_map:
            sb = float(Decimal(str(nt.get("start_beat", 0))))
            loop_b = ll_map[p_i] * float(step_beats)
            if sb < 0.0:
                # Front-tail pickup notes pass through directly
                out.append(nt)
            elif sb < loop_b - 1e-4:
                poly_buckets.setdefault(p_i, []).append(nt)
        else:
            out.append(nt)

    for p_i, seed_notes in poly_buckets.items():
        loop_b = ll_map[p_i] * float(step_beats)
        if loop_b <= 1e-6:
            continue
        k = 0
        while k * loop_b < core_beats - 1e-4:
            offset = k * loop_b
            for snt in seed_notes:
                sb = float(Decimal(str(snt.get("start_beat", 0)))) + offset
                if sb >= core_beats - 1e-4:
                    continue
                cloned = dict(snt)
                cloned["start_beat"] = str(round(sb, 4))
                out.append(cloned)
            k += 1

    out.sort(key=lambda n: (float(Decimal(str(n.get("start_beat", 0)))), int(n.get("pitch", 60))))
    return out


def build_plock_knob_curves(
    fired_notes: Sequence[Mapping[str, Any]],
    *,
    total_beats: float,
    base_knobs: Mapping[str, float] | None = None,
    lead_in_beats: float = 0.0,
) -> dict[str, list[tuple[float, float, list[dict[str, Any]]]]]:
    """Compile fired notes' `p_locks` into step-interpolated `knob_curves` for WASM synths (`WRK-062`)."""
    # Collect `(shifted_start_beat, shifted_end_beat, value)` events per knob ID
    events_by_knob: dict[str, list[tuple[float, float, float]]] = {}
    lb = max(0.0, float(lead_in_beats))
    for nt in fired_notes:
        pl = nt.get("p_locks")
        if not isinstance(pl, Mapping) or not pl:
            continue
        sb = max(0.0, float(Decimal(str(nt.get("start_beat", 0)))) + lb)
        db = max(0.0625, float(Decimal(str(nt.get("dur_beats", STEP_BEATS)))))
        eb = sb + db
        for kid, raw_v in pl.items():
            try:
                fv = float(Decimal(str(raw_v)))
            except Exception:
                continue
            events_by_knob.setdefault(str(kid).strip(), []).append((sb, eb, fv))

    if not events_by_knob:
        return {}

    bk = base_knobs or {}
    span_end = max(0.25, float(total_beats) + lb)
    curves: dict[str, list[tuple[float, float, list[dict[str, Any]]]]] = {}

    for kid, evs in events_by_knob.items():
        evs.sort(key=lambda e: (e[0], e[1]))
        base_val = float(bk[kid]) if kid in bk else 0.5
        # Build step-interpolated timeline: base value by default, jumping to locked value during each locked step
        pts: list[dict[str, Any]] = []
        if evs[0][0] > 1e-4:
            pts.append({"beat": 0.0, "value": round(base_val, 5), "interp": "step"})
        for idx, (sb, eb, val) in enumerate(evs):
            # If previous point was at same beat, overwrite with latest lock
            if pts and abs(float(pts[-1]["beat"]) - sb) < 1e-4:
                pts[-1] = {"beat": round(sb, 4), "value": round(val, 5), "interp": "step"}
            else:
                pts.append({"beat": round(sb, 4), "value": round(val, 5), "interp": "step"})
            nxt_sb = evs[idx + 1][0] if (idx + 1 < len(evs)) else span_end
            restore_b = min(eb, nxt_sb)
            # Only insert restore point if there's an unlocked gap before the next locked step (or phrase end)
            if nxt_sb - restore_b > 1e-4 or (idx + 1 == len(evs) and restore_b < span_end - 1e-4):
                pts.append({"beat": round(restore_b, 4), "value": round(base_val, 5), "interp": "step"})
        if not pts or float(pts[-1]["beat"]) < span_end - 1e-4:
            pts.append({"beat": round(span_end, 4), "value": float(pts[-1]["value"]) if pts else round(base_val, 5), "interp": "step"})
        curves[kid] = [(0.0, round(span_end, 4), pts)]

    return curves


def merge_knob_curves(
    base_curves: Mapping[str, Sequence[tuple[float, float, list[dict[str, Any]]]]] | None,
    plock_curves: Mapping[str, Sequence[tuple[float, float, list[dict[str, Any]]]]] | None,
) -> dict[str, list[tuple[float, float, list[dict[str, Any]]]]]:
    """Combine `phrase.automations` knob curves with per-step P-Lock curves (P-Locks override when targeting same knob)."""
    out: dict[str, list[tuple[float, float, list[dict[str, Any]]]]] = {}
    if base_curves:
        for k, segs in base_curves.items():
            out[str(k)] = [tuple(s) for s in segs]  # type: ignore[misc]
    if plock_curves:
        for k, segs in plock_curves.items():
            out[str(k)] = [tuple(s) for s in segs]  # type: ignore[misc]
    return out


def evaluate_step_sequencer_phrase(
    phrase_payload: Mapping[str, Any],
    *,
    seed: int = 42,
    base_knobs: Mapping[str, float] | None = None,
    lead_in_beats: float | None = None,
) -> tuple[list[dict[str, Any]], dict[str, list[tuple[float, float, list[dict[str, Any]]]]]]:
    """Deterministically evaluate polymetric lanes, hit probabilities, and WASM P-Locks for a phrase.

    Returns `(evaluated_notes, plock_knob_curves)` where `evaluated_notes` are still in canonical phrase beat
    coordinates (before `lead_in_beats` shift), and `plock_knob_curves` are aligned to shifted render coordinates.
    """
    raw_notes = list(phrase_payload.get("notes") or ())
    if not has_elektron_features(phrase_payload):
        return [dict(nt) for nt in raw_notes], {}

    bpb = beats_per_bar(phrase_payload.get("time_sig", "4/4"))
    core_bars = float(Decimal(str(phrase_payload.get("length_bars", 4))))
    core_beats = max(0.25, core_bars * bpb)
    lb = (
        float(lead_in_beats)
        if lead_in_beats is not None
        else float(Decimal(str(phrase_payload.get("lead_in_beats", 0) or 0)))
    )
    tail_b = float(Decimal(str(phrase_payload.get("tail_out_beats", 0) or 0)))

    # 1. Expand polymetric lanes across `[0, core_beats)`
    expanded = expand_polymetric_notes(
        raw_notes,
        core_beats=core_beats,
        lane_lengths=phrase_payload.get("lane_lengths"),
    )

    # 2. Filter notes deterministically by `prob` using `(seed, pitch, start_beat, idx)`
    fired: list[dict[str, Any]] = []
    for idx, nt in enumerate(expanded):
        raw_prob = nt.get("prob")
        if raw_prob is not None:
            p_val = float(Decimal(str(raw_prob)))
            if p_val < 1.0:
                u = _deterministic_unit_hash(seed, int(nt.get("pitch", 60)), float(Decimal(str(nt.get("start_beat", 0)))), idx)
                if u >= p_val:
                    continue
        fired.append(nt)

    # 3. Compile per-step P-Locks into step-interpolated WASM `knob_curves`
    plock_curves = build_plock_knob_curves(
        fired,
        total_beats=core_beats + tail_b,
        base_knobs=base_knobs,
        lead_in_beats=lb,
    )
    return fired, plock_curves


def transpose_lane_lengths(
    lane_lengths: Mapping[str, Any] | None,
    semitones: int,
    *,
    min_pitch: int = 0,
    max_pitch: int = 127,
    only_pitches: set[int] | None = None,
    remaining_pitches: set[int] | None = None,
) -> dict[str, int]:
    """Shift polymetric `phrase.lane_lengths` keys by `semitones` alongside transposed notes (`BUG-110`).

    - When `only_pitches is None` (whole-phrase transpose), shifts every `{pitch: steps}` key by `semitones`
      clamped to `[min_pitch, max_pitch]`.
    - When `only_pitches` is given (partial selection transpose/move), shifts only moved pitch keys and
      retains an old key if `remaining_pitches` still contains unmoved notes on that pitch.
    """
    if not lane_lengths:
        return {}
    semi = int(semitones)
    if semi == 0:
        return {str(k): int(v) for k, v in lane_lengths.items()}
    out: dict[str, int] = {}
    for rk, rv in lane_lengths.items():
        try:
            p_old = int(str(rk))
            steps = int(rv)
        except (TypeError, ValueError):
            continue
        if only_pitches is None or p_old in only_pitches:
            p_new = max(min_pitch, min(max_pitch, p_old + semi))
            out[str(p_new)] = steps
            if only_pitches is not None and remaining_pitches and p_old in remaining_pitches:
                out.setdefault(str(p_old), steps)
        else:
            out.setdefault(str(p_old), steps)
    return out
