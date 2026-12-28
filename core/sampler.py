"""Pure-stdlib canonical Sampler & Transient Slicer model (`core/sampler.py`, `SPEC-064`).

Zero third-party, UI, or NumPy imports (`G06-core-boundary` clean).
Handles deterministic validation, normalization, MIDI-to-slice/chromatic mapping,
slice splitting/merging, and groove-to-phrase MIDI generation for `engine_id="sampler"` (`sampler_v1`).
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .errors import PayloadValidationError

SAMPLER_VERSION = "sampler_v1"
VALID_SAMPLER_PLAY_MODES: tuple[str, ...] = ("slices", "chromatic")
VALID_SAMPLER_LOOP_MODES: tuple[str, ...] = ("one_shot", "gate", "loop")
MAX_SAMPLER_SLICES = 64


def _finite_float(val: Any, *, field: str, lo: float, hi: float) -> float:
    if isinstance(val, bool):
        raise PayloadValidationError(f"`{field}` must be a number, got bool")
    try:
        f = float(val)
    except (TypeError, ValueError) as exc:
        raise PayloadValidationError(f"`{field}` must be a number, got {val!r}") from exc
    if not math.isfinite(f):
        raise PayloadValidationError(f"`{field}` must be finite, got {val!r}")
    if f < lo - 1e-9 or f > hi + 1e-9:
        raise PayloadValidationError(f"`{field}` must be in [{lo}, {hi}], got {f}")
    return max(lo, min(hi, f))


def _bounded_int(val: Any, *, field: str, lo: int, hi: int) -> int:
    if isinstance(val, bool):
        raise PayloadValidationError(f"`{field}` must be an integer, got bool")
    try:
        i = int(val)
    except (TypeError, ValueError) as exc:
        raise PayloadValidationError(f"`{field}` must be an integer, got {val!r}") from exc
    if i < lo or i > hi:
        raise PayloadValidationError(f"`{field}` must be in [{lo}, {hi}], got {i}")
    return i


def default_sampler_slice(
    index: int,
    start_sec: float,
    end_sec: float,
    *,
    slice_id: str = "",
    label: str = "",
) -> dict[str, Any]:
    """Create a canonical default `sampler_v1` slice dictionary."""
    s = max(0.0, round(float(start_sec), 5))
    e = max(s + 0.005, round(float(end_sec), 5))
    sid = str(slice_id).strip() or f"s_{index + 1}"
    lbl = str(label).strip() or f"Slice {index + 1}"
    return {
        "slice_id": sid,
        "start_sec": s,
        "end_sec": e,
        "pitch_semi": 0.0,
        "reverse": False,
        "gain_db": 0.0,
        "attack_ms": 2.0,
        "release_ms": 15.0,
        "choke_group": 0,
        "loop": False,
        "label": lbl,
    }


def normalize_sampler_slice(
    raw: Mapping[str, Any],
    *,
    index: int = 0,
    max_dur_sec: float | None = None,
) -> dict[str, Any]:
    """Validate and canonicalize a single `sampler_v1` slice dict."""
    if not isinstance(raw, Mapping):
        raise PayloadValidationError(f"`sampler.slices[{index}]` must be a dict")
    sid = str(raw.get("slice_id") or f"s_{index + 1}").strip()
    if not sid:
        raise PayloadValidationError(f"`sampler.slices[{index}].slice_id` must not be empty")
    hi_sec = float(max_dur_sec) if (max_dur_sec is not None and max_dur_sec > 0.0) else 3600.0
    start_sec = round(_finite_float(raw.get("start_sec", 0.0), field=f"slices[{index}].start_sec", lo=0.0, hi=hi_sec), 5)
    end_sec = round(_finite_float(raw.get("end_sec", max(start_sec + 0.01, 0.25)), field=f"slices[{index}].end_sec", lo=0.0, hi=hi_sec + 1e-4), 5)
    if end_sec <= start_sec + 1e-4:
        raise PayloadValidationError(
            f"`sampler.slices[{index}]` end_sec ({end_sec}) must be > start_sec ({start_sec})"
        )
    pitch_semi = round(_finite_float(raw.get("pitch_semi", 0.0), field=f"slices[{index}].pitch_semi", lo=-24.0, hi=24.0), 3)
    reverse = bool(raw.get("reverse", False))
    gain_db = round(_finite_float(raw.get("gain_db", 0.0), field=f"slices[{index}].gain_db", lo=-24.0, hi=12.0), 2)
    attack_ms = round(_finite_float(raw.get("attack_ms", 2.0), field=f"slices[{index}].attack_ms", lo=0.0, hi=500.0), 2)
    release_ms = round(_finite_float(raw.get("release_ms", 15.0), field=f"slices[{index}].release_ms", lo=1.0, hi=2000.0), 2)
    choke_group = _bounded_int(raw.get("choke_group", 0), field=f"slices[{index}].choke_group", lo=0, hi=8)
    loop = bool(raw.get("loop", False))
    label = str(raw.get("label") or f"Slice {index + 1}").strip() or f"Slice {index + 1}"
    return {
        "slice_id": sid,
        "start_sec": start_sec,
        "end_sec": end_sec,
        "pitch_semi": pitch_semi,
        "reverse": reverse,
        "gain_db": gain_db,
        "attack_ms": attack_ms,
        "release_ms": release_ms,
        "choke_group": choke_group,
        "loop": loop,
        "label": label,
    }


def default_sampler_config(*, duration_sec: float = 1.0) -> dict[str, Any]:
    """Return a clean default `sampler_v1` config containing 1 full-clip slice."""
    dur = max(0.05, round(float(duration_sec), 5))
    return {
        "version": SAMPLER_VERSION,
        "play_mode": "slices",
        "base_pitch": 36,
        "root_pitch": 60,
        "active_slice": 0,
        "loop_mode": "one_shot",
        "sensitivity": 0.45,
        "min_slice_ms": 60.0,
        "polyphony": 16,
        "slices": [default_sampler_slice(0, 0.0, dur, label="Full Clip")],
    }


def normalize_sampler_config(
    raw: Mapping[str, Any] | None,
    *,
    max_dur_sec: float | None = None,
) -> dict[str, Any]:
    """Validate and canonicalize a `voice.default_params['sampler']` dictionary."""
    if raw is None:
        return default_sampler_config(duration_sec=max_dur_sec or 1.0)
    if not isinstance(raw, Mapping):
        raise PayloadValidationError("`sampler` config must be a dict")
    play_mode = str(raw.get("play_mode", "slices")).strip().lower()
    if play_mode not in VALID_SAMPLER_PLAY_MODES:
        raise PayloadValidationError(
            f"`sampler.play_mode` must be one of {VALID_SAMPLER_PLAY_MODES}, got {play_mode!r}"
        )
    loop_mode = str(raw.get("loop_mode", "one_shot")).strip().lower()
    if loop_mode not in VALID_SAMPLER_LOOP_MODES:
        raise PayloadValidationError(
            f"`sampler.loop_mode` must be one of {VALID_SAMPLER_LOOP_MODES}, got {loop_mode!r}"
        )
    base_pitch = _bounded_int(raw.get("base_pitch", 36), field="sampler.base_pitch", lo=0, hi=127)
    root_pitch = _bounded_int(raw.get("root_pitch", 60), field="sampler.root_pitch", lo=0, hi=127)
    sensitivity = round(_finite_float(raw.get("sensitivity", 0.45), field="sampler.sensitivity", lo=0.0, hi=1.0), 3)
    min_slice_ms = round(_finite_float(raw.get("min_slice_ms", 60.0), field="sampler.min_slice_ms", lo=15.0, hi=2000.0), 1)
    polyphony = _bounded_int(raw.get("polyphony", 16), field="sampler.polyphony", lo=1, hi=32)

    raw_slices = raw.get("slices")
    if raw_slices is None:
        slices = [default_sampler_slice(0, 0.0, max_dur_sec or 1.0, label="Full Clip")]
    else:
        if not isinstance(raw_slices, Sequence) or isinstance(raw_slices, (str, bytes)):
            raise PayloadValidationError("`sampler.slices` must be a list")
        if len(raw_slices) == 0:
            raise PayloadValidationError("`sampler.slices` must contain at least 1 slice")
        if len(raw_slices) > MAX_SAMPLER_SLICES:
            raise PayloadValidationError(f"`sampler.slices` cannot exceed {MAX_SAMPLER_SLICES} slices")
        slices = [normalize_sampler_slice(s, index=i, max_dur_sec=max_dur_sec) for i, s in enumerate(raw_slices)]
        slices.sort(key=lambda s: (float(s["start_sec"]), float(s["end_sec"])))
        seen_ids: set[str] = set()
        for i, sl in enumerate(slices):
            sid = str(sl["slice_id"])
            if sid in seen_ids:
                sid = f"s_{i + 1}"
                while sid in seen_ids:
                    sid = f"{sid}_x"
                sl["slice_id"] = sid
            seen_ids.add(sid)

    active_slice = _bounded_int(raw.get("active_slice", 0), field="sampler.active_slice", lo=0, hi=max(0, len(slices) - 1))
    return {
        "version": SAMPLER_VERSION,
        "play_mode": play_mode,
        "base_pitch": base_pitch,
        "root_pitch": root_pitch,
        "active_slice": active_slice,
        "loop_mode": loop_mode,
        "sensitivity": sensitivity,
        "min_slice_ms": min_slice_ms,
        "polyphony": polyphony,
        "slices": slices,
    }


def resolve_note_to_slice(
    cfg: Mapping[str, Any],
    midi_pitch: int,
) -> tuple[int, dict[str, Any], float] | None:
    """Resolve an incoming MIDI pitch to `(slice_idx, slice_dict, total_pitch_semi)` or `None` if unmapped."""
    slices = cfg.get("slices") or ()
    if not slices:
        return None
    p = int(midi_pitch)
    play_mode = str(cfg.get("play_mode", "slices")).strip().lower()
    if play_mode == "chromatic":
        idx = max(0, min(len(slices) - 1, int(cfg.get("active_slice", 0))))
        sl = dict(slices[idx])
        root_p = int(cfg.get("root_pitch", 60))
        total_semi = float(p - root_p) + float(sl.get("pitch_semi", 0.0))
        return idx, sl, max(-36.0, min(36.0, total_semi))
    base_p = int(cfg.get("base_pitch", 36))
    idx = p - base_p
    if 0 <= idx < len(slices):
        sl = dict(slices[idx])
        return idx, sl, float(sl.get("pitch_semi", 0.0))
    return None


def split_sampler_slice_at(
    cfg: Mapping[str, Any],
    split_sec: float,
    *,
    total_dur_sec: float | None = None,
) -> dict[str, Any]:
    """Insert a slice marker at `split_sec`, splitting the containing slice into two contiguous slices."""
    norm = normalize_sampler_config(cfg, max_dur_sec=total_dur_sec)
    slices = [dict(s) for s in norm["slices"]]
    if len(slices) >= MAX_SAMPLER_SLICES:
        raise PayloadValidationError(f"Cannot exceed maximum of {MAX_SAMPLER_SLICES} slices")
    t = round(float(split_sec), 5)
    max_t = float(total_dur_sec) if (total_dur_sec is not None and total_dur_sec > 0.0) else float(slices[-1]["end_sec"])
    if not math.isfinite(t) or t <= 0.005 or t >= max_t - 0.005:
        raise PayloadValidationError(f"Split timestamp {split_sec}s must lie strictly inside (0.005, {max_t - 0.005:.3f})s")

    # Find slice containing `t`
    target_idx: int | None = None
    for i, sl in enumerate(slices):
        s0, s1 = float(sl["start_sec"]), float(sl["end_sec"])
        if s0 + 0.01 <= t <= s1 - 0.01:
            target_idx = i
            break

    used_ids = {str(s["slice_id"]) for s in slices}
    nxt_n = len(slices) + 1
    while f"s_{nxt_n}" in used_ids:
        nxt_n += 1
    new_sid = f"s_{nxt_n}"

    if target_idx is not None:
        orig = slices[target_idx]
        orig_end = float(orig["end_sec"])
        orig["end_sec"] = t
        new_sl = dict(orig)
        new_sl["slice_id"] = new_sid
        new_sl["start_sec"] = t
        new_sl["end_sec"] = orig_end
        new_sl["label"] = f"Slice {target_idx + 2}"
        slices.insert(target_idx + 1, new_sl)
        active_idx = target_idx + 1
    elif slices and t <= float(slices[0]["start_sec"]) - 0.01:
        # Uncovered leading region before first slice (e.g. auto-slice started after 0.0s)
        first_start = float(slices[0]["start_sec"])
        new_sl = default_sampler_slice(0, t, first_start, label="Slice 1")
        new_sl["slice_id"] = new_sid
        slices.insert(0, new_sl)
        active_idx = 0
    elif slices and t >= float(slices[-1]["end_sec"]) + 0.01 and t <= max_t - 0.01:
        # Uncovered trailing region after last slice
        new_sl = default_sampler_slice(len(slices), t, max_t, label=f"Slice {len(slices) + 1}")
        new_sl["slice_id"] = new_sid
        slices.append(new_sl)
        active_idx = len(slices) - 1
    else:
        # Check uncovered gap between consecutive slices
        gap_idx: int | None = None
        for i in range(len(slices) - 1):
            if float(slices[i]["end_sec"]) + 0.01 <= t <= float(slices[i + 1]["start_sec"]) - 0.01:
                gap_idx = i + 1
                break
        if gap_idx is None:
            raise PayloadValidationError(
                f"Split timestamp {t:.3f}s is too close to an existing slice boundary (min 10 ms margin)"
            )
        new_sl = default_sampler_slice(
            gap_idx, t, float(slices[gap_idx]["start_sec"]), label=f"Slice {gap_idx + 1}"
        )
        new_sl["slice_id"] = new_sid
        slices.insert(gap_idx, new_sl)
        active_idx = gap_idx

    out = dict(norm)
    out["slices"] = slices
    out["active_slice"] = active_idx
    return normalize_sampler_config(out, max_dur_sec=total_dur_sec)


def remove_sampler_slice_at(cfg: Mapping[str, Any], slice_idx: int) -> dict[str, Any]:
    """Remove slice at `slice_idx`, extending the neighbor slice to cover its span. Fails closed on 1 slice."""
    norm = normalize_sampler_config(cfg)
    slices = [dict(s) for s in norm["slices"]]
    if len(slices) <= 1:
        raise PayloadValidationError("Cannot remove the last remaining slice (sampler requires >= 1 slice)")
    idx = int(slice_idx)
    if idx < 0 or idx >= len(slices):
        raise PayloadValidationError(f"Slice index {idx} out of range [0, {len(slices) - 1}]")
    removed = slices.pop(idx)
    if idx > 0:
        slices[idx - 1]["end_sec"] = max(float(slices[idx - 1]["end_sec"]), float(removed["end_sec"]))
    else:
        slices[0]["start_sec"] = min(float(slices[0]["start_sec"]), float(removed["start_sec"]))
    out = dict(norm)
    out["slices"] = slices
    out["active_slice"] = max(0, min(len(slices) - 1, idx - 1 if idx > 0 else 0))
    return normalize_sampler_config(out)


def sampler_slices_to_phrase_notes(
    cfg: Mapping[str, Any],
    *,
    bpm: float = 120.0,
    beats_per_bar: float = 4.0,
    quantize_beats: float = 0.0,
) -> tuple[list[dict[str, Any]], int]:
    """Convert sampler slice start/end timings into a playable MIDI phrase note sequence (`sampler.to_phrase`).

    Returns `(notes, length_bars)` where each slice `i` triggers `base_pitch + i` at its original beat timing.
    """
    norm = normalize_sampler_config(cfg)
    slices = norm["slices"]
    base_p = int(norm["base_pitch"])
    bps = max(30.0, float(bpm)) / 60.0
    q = max(0.0, float(quantize_beats))
    origin_sec = float(slices[0]["start_sec"]) if slices else 0.0

    notes: list[dict[str, Any]] = []
    max_end_beat = 0.0
    for i, sl in enumerate(slices):
        pitch = base_p + i
        if pitch > 127:
            break
        sb = max(0.0, (float(sl["start_sec"]) - origin_sec) * bps)
        dur = max(0.125, (float(sl["end_sec"]) - float(sl["start_sec"])) * bps)
        if q > 1e-6:
            sb = round(sb / q) * q
            dur = max(q, round(dur / q) * q)
        sb_r = round(sb, 4)
        dur_r = round(dur, 4)
        max_end_beat = max(max_end_beat, sb_r + dur_r)
        notes.append(
            {
                "start_beat": sb_r,
                "dur_beats": dur_r,
                "pitch": pitch,
                "velocity": 108,
            }
        )
    bpb = max(1.0, float(beats_per_bar))
    length_bars = max(1, int(math.ceil(max(0.25, max_end_beat) / bpb)))
    return notes, length_bars
