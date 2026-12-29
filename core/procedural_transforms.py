"""Pure-stdlib phrase transformation helpers extracted from `core/procedural.py` (`WRK-107`)."""
from __future__ import annotations

from decimal import Decimal
import hashlib
import math
from typing import Any, Mapping, Sequence

from .procedural import (
    _beats_per_bar_local,
    _clamp_pitch,
    _clamp_vel,
    _dec,
    _make_note,
    _note_dur,
    _note_start,
    _note_vel,
    _phrase_bars,
    _with_time_sig,
    concat_phrases,
    parse_key_signature,
    SCALE_INTERVALS,
)

def repeat_phrase(
    src_payload: Mapping[str, Any],
    *,
    times: int = 2,
    name: str = "",
) -> dict[str, Any]:
    """Repeat a `phrase` `times` (`2..16`) sequentially into one longer `phrase`."""
    t = int(times)
    if not (2 <= t <= 16):
        raise ValueError(f"repeat `times` must be in [2, 16], got {times}")
    base_name = str(src_payload.get("name") or "Phrase")
    return concat_phrases([src_payload] * t, name=name or f"{base_name} (×{t})")


def slice_phrase(
    src_payload: Mapping[str, Any],
    *,
    start_bar: float = 0.0,
    end_bar: float | None = None,
    name: str = "",
) -> dict[str, Any]:
    """Extract bars `[start_bar, end_bar)` from `src_payload`, shifting note starts to beat 0 (`SPEC-034`)."""
    src_bars = _phrase_bars(src_payload)
    sb = float(start_bar)
    eb = float(src_bars if end_bar is None else end_bar)
    if sb < 0.0:
        raise ValueError(f"slice `start_bar` must be >= 0, got {start_bar}")
    if sb >= src_bars:
        raise ValueError(f"slice `start_bar` ({sb:g}) must be < source length ({src_bars:g} bars)")
    if eb <= sb:
        raise ValueError(f"slice `end_bar` ({eb:g}) must be > `start_bar` ({sb:g})")
    eb = min(eb, src_bars)

    ts = str(src_payload.get("time_sig") or "4/4")
    bpb = _beats_per_bar_local(ts)
    start_beat = sb * bpb
    end_beat = eb * bpb
    span_beats = end_beat - start_beat
    notes: list[dict[str, Any]] = []
    for nt in src_payload.get("notes") or ():
        ns = _note_start(nt)
        nd = _note_dur(nt)
        ne = ns + nd
        if ne <= start_beat + 1e-6 or ns >= end_beat - 1e-6:
            continue
        clipped_s = max(ns, start_beat) - start_beat
        clipped_e = min(ne, end_beat) - start_beat
        clipped_d = max(0.03125, min(span_beats - clipped_s, clipped_e - clipped_s))
        notes.append(
            _make_note(
                int(nt["pitch"]),
                clipped_s,
                clipped_d,
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    return _with_time_sig({
        "name": name or f"{base_name} (Slice {sb:g}-{eb:g})",
        "length_bars": _dec(eb - sb),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": "",
        "notes": notes,
    }, ts)


def invert_phrase(
    src_payload: Mapping[str, Any],
    *,
    axis_pitch: int | None = None,
    key: str = "C major",
    diatonic: bool = True,
    name: str = "",
) -> dict[str, Any]:
    """Mirror/invert melody pitches around `axis_pitch` (diatonically in `key` or chromatically) (`SPEC-034`)."""
    raw_notes = list(src_payload.get("notes") or ())
    if axis_pitch is None:
        if raw_notes:
            first_nt = min(raw_notes, key=lambda n: (_note_start(n), int(n["pitch"])))
            axis = _clamp_pitch(int(first_nt["pitch"]))
        else:
            axis = 60
    else:
        axis = _clamp_pitch(int(axis_pitch))

    scale_notes: list[int] = []
    axis_idx = 0
    if diatonic:
        root_pc, mode = parse_key_signature(key)
        scale = SCALE_INTERVALS.get(mode, SCALE_INTERVALS["major"])
        scale_notes = [m for m in range(128) if ((m - root_pc) % 12) in scale]
        axis_idx = min(range(len(scale_notes)), key=lambda i: (abs(scale_notes[i] - axis), i))

    notes: list[dict[str, Any]] = []
    for nt in raw_notes:
        p = int(nt["pitch"])
        if diatonic and scale_notes:
            p_idx = min(range(len(scale_notes)), key=lambda i: (abs(scale_notes[i] - p), i))
            inv_idx = max(0, min(len(scale_notes) - 1, 2 * axis_idx - p_idx))
            new_p = scale_notes[inv_idx]
        else:
            new_p = _clamp_pitch(2 * axis - p)
        notes.append(
            _make_note(
                new_p,
                _note_start(nt),
                _note_dur(nt),
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    ts = str(src_payload.get("time_sig") or "4/4")
    return _with_time_sig({
        "name": name or f"{base_name} (Invert{' dia' if diatonic else ' chr'})",
        "length_bars": _dec(_phrase_bars(src_payload)),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": notes,
    }, ts)


def retrograde_phrase(
    src_payload: Mapping[str, Any],
    *,
    name: str = "",
) -> dict[str, Any]:
    """Reverse a phrase in time within its bar span (`SPEC-034`)."""
    bars = _phrase_bars(src_payload)
    ts = str(src_payload.get("time_sig") or "4/4")
    bpb = _beats_per_bar_local(ts)
    total_beats = bars * bpb
    notes: list[dict[str, Any]] = []
    for nt in src_payload.get("notes") or ():
        ns = _note_start(nt)
        nd = _note_dur(nt)
        new_s = max(0.0, total_beats - (ns + nd))
        notes.append(
            _make_note(
                int(nt["pitch"]),
                new_s,
                nd,
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    out: dict[str, Any] = {
        "name": name or f"{base_name} (Retro)",
        "length_bars": _dec(bars),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": "",
        "notes": notes,
    }
    if ts and ts != "4/4":
        out["time_sig"] = ts
    return out


def scale_time_phrase(
    src_payload: Mapping[str, Any],
    *,
    factor: float = 0.5,
    name: str = "",
) -> dict[str, Any]:
    """Scale note timing & duration by `factor` (`0.5` = double-time, `2.0` = half-time) (`SPEC-034`)."""
    f = float(factor)
    if not (0.125 <= f <= 8.0):
        raise ValueError(f"scale_time `factor` must be in [0.125, 8.0], got {factor}")
    bars = max(0.25, _phrase_bars(src_payload) * f)
    ts = str(src_payload.get("time_sig") or "4/4")
    notes: list[dict[str, Any]] = []
    for nt in src_payload.get("notes") or ():
        notes.append(
            _make_note(
                int(nt["pitch"]),
                _note_start(nt) * f,
                _note_dur(nt) * f,
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    out: dict[str, Any] = {
        "name": name or f"{base_name} (×{f:g}t)",
        "length_bars": _dec(bars),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": notes,
    }
    if ts and ts != "4/4":
        out["time_sig"] = ts
    return out


VALID_VOICING_SHAPES: tuple[str, ...] = (
    "keep",
    "close",
    "open",
    "drop2",
    "drop3",
    "spread",
    "inv1",
    "inv2",
    "inv_dn",
)

VALID_BLOCK_FX_KINDS: tuple[str, ...] = (
    "voicing",
    "arp",
    "rhythm",
    "follow_chords",
    "punch",
    "swing",
    "harmonize",
    "invert",
    "retrograde",
    "time_scale",
    "repeat",
    "humanize",
    "transpose",
)


def follow_chords_phrase(
    src_payload: Mapping[str, Any],
    chord_payload: Mapping[str, Any],
    *,
    mode: str = "root",
    name: str = "",
) -> dict[str, Any]:
    """Transpose/adapt a motif automatically along a chord-progression phrase (`WRK-047`).

    - `mode="root"`: shifts each note by the shortest semitone delta from the first chord's root
      to the active chord's root at that beat (e.g. a 2-bar C boogie riff tiled across `C7 | F7 | G7`
      automatically shifts `+5` over `F7` and `-5` over `G7`!).
    - `mode="snap_tones"`: shifts by root delta and snaps each pitch to the nearest chord tone PC.
    """
    from .arrange import compute_phrase_mask_spans
    m_spans, m_total = compute_phrase_mask_spans(chord_payload)
    src_notes = list(src_payload.get("notes") or ())
    if not m_spans or m_total <= 0.0 or not src_notes:
        return dict(src_payload)

    base_span = next((sp for sp in m_spans if sp.get("pitches")), None)
    if base_span is None:
        return dict(src_payload)
    base_root_pc = min(int(p) for p in base_span["pitches"]) % 12
    eff_mode = str(mode or "root").strip().lower()
    bpb = _beats_per_bar_local(str(src_payload.get("time_sig") or "4/4"))
    src_bars = _phrase_bars(src_payload)
    src_total_beats = max(bpb, src_bars * bpb)
    target_beats = max(src_total_beats, m_total)
    n_tiles = max(1, int(math.ceil((target_beats - 1e-4) / src_total_beats)))

    def _span_at(b: float) -> Mapping[str, Any]:
        b_mod = b % m_total
        for sp in m_spans:
            if float(sp["start_beat"]) - 1e-4 <= b_mod < float(sp["end_beat"]) - 1e-4:
                return sp
        return m_spans[-1]

    out_notes: list[dict[str, Any]] = []
    for tile_i in range(n_tiles):
        off_b = tile_i * src_total_beats
        for nt in src_notes:
            sb = off_b + _note_start(nt)
            if sb >= target_beats - 1e-4:
                continue
            dur = min(_note_dur(nt), max(0.0625, target_beats - sb))
            sp = _span_at(sb)
            sp_pitches = sp.get("pitches") or ()
            delta = 0
            if sp_pitches:
                cur_root_pc = min(int(p) for p in sp_pitches) % 12
                # [-4, +7] maps I=0, II=+2, III=+4, IV=+5, V=+7, VI=-3, bVII=-2, VII=-1
                delta = ((cur_root_pc - base_root_pc + 4) % 12) - 4
            p_new = _clamp_pitch(int(nt["pitch"]) + delta)
            if eff_mode == "snap_tones":
                pcs = sp.get("pcs") or ()
                if pcs and (p_new % 12) not in pcs:
                    for step in range(1, 7):
                        if (p_new + step) <= 127 and ((p_new + step) % 12) in pcs:
                            p_new = p_new + step
                            break
                        if (p_new - step) >= 0 and ((p_new - step) % 12) in pcs:
                            p_new = p_new - step
                            break
            out_notes.append(
                _make_note(
                    p_new,
                    sb,
                    dur,
                    velocity=_note_vel(nt),
                    syllable=str(nt.get("syllable", "")),
                    shells=nt.get("shells"),
                )
            )
    out_notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    chd_name = str(chord_payload.get("name") or "Chords")
    out_bars = max(src_bars, target_beats / max(0.25, bpb))
    return _with_time_sig({
        "name": name or f"{base_name} → {chd_name}",
        "length_bars": _dec(out_bars),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": out_notes,
    }, str(src_payload.get("time_sig", "") or ""))


def swing_phrase(
    src_payload: Mapping[str, Any],
    *,
    amount: float = 0.667,
    grid_beats: float = 0.5,
    name: str = "",
) -> dict[str, Any]:
    """Warp straight `grid_beats` (e.g. `0.5` = 8th, `0.25` = 16th) off-beats into authentic Swing/Shuffle (`SPEC-041`)."""
    amt = max(0.50, min(0.75, float(amount)))
    g = max(0.125, min(2.0, float(grid_beats)))
    pair = g * 2.0
    src_notes = list(src_payload.get("notes") or ())
    if abs(amt - 0.50) < 1e-4 or not src_notes:
        return dict(src_payload)

    def _warp_beat(b: float) -> float:
        idx = math.floor((b + 1e-6) / pair)
        rem = b - idx * pair
        frac = rem / pair
        if frac <= 0.5:
            warped = (frac / 0.5) * amt
        else:
            warped = amt + ((frac - 0.5) / 0.5) * (1.0 - amt)
        return max(0.0, round((idx + warped) * pair, 4))

    notes: list[dict[str, Any]] = []
    for nt in src_notes:
        sb0 = _note_start(nt)
        eb0 = sb0 + _note_dur(nt)
        sb1 = _warp_beat(sb0)
        eb1 = _warp_beat(eb0)
        dur1 = max(0.0625, round(eb1 - sb1, 4))
        notes.append(
            _make_note(
                int(nt["pitch"]),
                sb1,
                dur1,
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    return _with_time_sig({
        "name": name or f"{base_name} (Sw{int(round(amt * 100))})",
        "length_bars": _dec(_phrase_bars(src_payload)),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": notes,
    }, str(src_payload.get("time_sig", "") or ""))


def _parse_octaves_list(raw: Any) -> list[int]:
    """Parse octave offset spec (`'0'`, `'-1,0'`, `[-1, 0, 1]`) into sorted unique ints in `[-2, 2]`."""
    vals: list[int] = []
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace(" ", ",").split(",") if p.strip()]
        for p in parts:
            try:
                vals.append(max(-2, min(2, int(p))))
            except ValueError:
                continue
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            try:
                vals.append(max(-2, min(2, int(item))))
            except (TypeError, ValueError):
                continue
    elif isinstance(raw, (int, float)):
        vals.append(max(-2, min(2, int(raw))))
    uniq = sorted(set(vals))
    return uniq or [0]


def voicing_shape_phrase(
    src_payload: Mapping[str, Any],
    *,
    shape: str = "keep",
    octaves: Sequence[int] | str = (0,),
    bass_oct: int = 0,
    top_oct: int = 0,
    name: str = "",
) -> dict[str, Any]:
    """Universal voicing & octave shaper working on ANY phrase (chords or melodies, `SPEC-036`).

    Groups simultaneous note onsets (`<= 0.05` beat) into vertical sonorities sorted low->high,
    applies chord voicing redistribution (`close`, `open`, `drop2`, `drop3`, `spread`, `inv1`,
    `inv2`, `inv_dn`), then duplicates/shifts notes across `octaves` plus optional `bass_oct`
    (doubles lowest voice down) and `top_oct` (doubles highest voice up).
    """
    sh = str(shape or "keep").strip().lower()
    if sh not in VALID_VOICING_SHAPES:
        raise ValueError(f"Invalid voicing shape `{shape}`, expected one of {VALID_VOICING_SHAPES}")
    oct_list = _parse_octaves_list(octaves)
    b_oct = max(-2, min(0, int(bass_oct or 0)))
    t_oct = max(0, min(2, int(top_oct or 0)))

    src_notes = sorted(
        (dict(nt) for nt in (src_payload.get("notes") or ())),
        key=lambda n: (_note_start(n), int(n["pitch"])),
    )
    # Cluster notes with nearly identical onset times into vertical sonorities
    groups: list[list[dict[str, Any]]] = []
    for nt in src_notes:
        st = _note_start(nt)
        if groups and abs(st - _note_start(groups[-1][0])) <= 0.05:
            groups[-1].append(nt)
        else:
            groups.append([nt])

    out_notes: list[dict[str, Any]] = []
    for grp in groups:
        grp.sort(key=lambda n: int(n["pitch"]))
        pitches = [int(n["pitch"]) for n in grp]
        if len(pitches) >= 2 and sh != "keep":
            if sh == "close":
                base = pitches[0]
                pitches = [base + ((p - base) % 12) for p in pitches]
            elif sh == "open":
                if len(pitches) == 2:
                    pitches = [pitches[0], pitches[1] + 12]
                else:
                    pitches = [p + (12 if (i % 2 == 1) else 0) for i, p in enumerate(pitches)]
            elif sh == "drop2":
                idx = -2 if len(pitches) >= 3 else 0
                pitches[idx] -= 12
            elif sh == "drop3":
                idx = -3 if len(pitches) >= 4 else (-2 if len(pitches) >= 3 else 0)
                pitches[idx] -= 12
            elif sh == "spread":
                pitches = [p + (12 if (i == 1 or i >= 3) else 0) for i, p in enumerate(pitches)]
            elif sh == "inv1":
                pitches[0] += 12
            elif sh == "inv2":
                pitches[0] += 12
                if len(pitches) >= 3:
                    pitches[1] += 12
            elif sh == "inv_dn":
                pitches[-1] -= 12

        shaped_pairs = sorted(
            [(_clamp_pitch(p), nt) for p, nt in zip(pitches, grp)],
            key=lambda x: x[0],
        )
        seen_p: set[int] = set()
        for base_p, ref_nt in shaped_pairs:
            for oct_off in oct_list:
                ep = _clamp_pitch(base_p + 12 * oct_off)
                if ep in seen_p:
                    continue
                seen_p.add(ep)
                out_notes.append(
                    _make_note(
                        ep,
                        _note_start(ref_nt),
                        _note_dur(ref_nt),
                        velocity=_note_vel(ref_nt),
                        syllable=str(ref_nt.get("syllable", "")) if oct_off == 0 else "",
                        shells=ref_nt.get("shells"),
                    )
                )
        if b_oct < 0 and shaped_pairs:
            low_p, low_nt = shaped_pairs[0]
            bp = _clamp_pitch(low_p + 12 * b_oct)
            if bp not in seen_p:
                seen_p.add(bp)
                out_notes.append(
                    _make_note(
                        bp,
                        _note_start(low_nt),
                        _note_dur(low_nt),
                        velocity=_note_vel(low_nt),
                        shells=low_nt.get("shells"),
                    )
                )
        if t_oct > 0 and shaped_pairs:
            hi_p, hi_nt = shaped_pairs[-1]
            tp = _clamp_pitch(hi_p + 12 * t_oct)
            if tp not in seen_p:
                seen_p.add(tp)
                out_notes.append(
                    _make_note(
                        tp,
                        _note_start(hi_nt),
                        _note_dur(hi_nt),
                        velocity=_note_vel(hi_nt),
                        shells=hi_nt.get("shells"),
                    )
                )

    out_notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    base_name = str(src_payload.get("name") or "Phrase")
    ts = str(src_payload.get("time_sig") or "4/4")
    tags: list[str] = []
    if sh != "keep":
        tags.append(sh)
    if oct_list != [0]:
        tags.append("oct " + ",".join(f"{o:+d}" if o else "0" for o in oct_list))
    if b_oct:
        tags.append(f"B{b_oct:+d}")
    if t_oct:
        tags.append(f"T{t_oct:+d}")
    tag_s = f" ({' · '.join(tags)})" if tags else " (Voicing)"
    out: dict[str, Any] = {
        "name": name or f"{base_name}{tag_s}",
        "length_bars": _dec(_phrase_bars(src_payload)),
        "language": str(src_payload.get("language", "")),
        "lyrics_text": str(src_payload.get("lyrics_text", "")),
        "notes": out_notes,
    }
    if ts and ts != "4/4":
        out["time_sig"] = ts
    return out



