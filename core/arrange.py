"""Pure stdlib Motif Board (`phrase.arrange`), stackable block FX, and Phrase Mask evaluators."""
from __future__ import annotations

import copy
import math
from typing import Any, Mapping, Sequence

from .procedural import (
    Decimal,
    SCALE_INTERVALS,
    VALID_ARP_PATTERNS,
    VALID_BLOCK_FX_KINDS,
    VALID_RHYTHM_MODES,
    VALID_VOICING_SHAPES,
    _beats_per_bar_local,
    _clamp_pitch,
    _dec,
    _has_non_tag_lyrics,
    _make_note,
    _note_dur,
    _note_start,
    _note_vel,
    _parse_octaves_list,
    _phrase_bars,
    apply_rhythm_to_phrase,
    arpeggiate_phrase,
    follow_chords_phrase,
    harmonize_phrase,
    humanize_phrase,
    invert_phrase,
    parse_key_signature,
    repeat_phrase,
    retrograde_phrase,
    scale_time_phrase,
    swing_phrase,
    voicing_shape_phrase,
)


def default_block_fx_module(kind: str, *, fx_id: str = "fx1") -> dict[str, Any]:
    """Return a canonical default stackable Motif Block FX module (`SPEC-036`)."""
    k = str(kind or "").strip().lower()
    if k not in VALID_BLOCK_FX_KINDS:
        raise ValueError(f"Unknown block FX kind `{kind}`, expected one of {VALID_BLOCK_FX_KINDS}")
    defaults: dict[str, dict[str, Any]] = {
        "voicing": {"shape": "open", "octaves": [0], "bass_oct": 0, "top_oct": 0},
        "arp": {"pattern": "up", "rate": 0.5, "octaves": 1, "gate": 0.85, "seed": 42},
        "rhythm": {"phrase_id": "", "mode": "chord"},
        "follow_chords": {"phrase_id": "", "mode": "root"},
        "punch": {"phrase_id": "", "every_bars": 1.0, "at_beat": 1.0, "window_beats": 1.0, "mode": "replace"},
        "swing": {"amount": 0.667, "grid_beats": 0.5},
        "harmonize": {"degree": 3, "include_source": True},
        "invert": {"diatonic": True},
        "retrograde": {},
        "time_scale": {"factor": 0.5},
        "repeat": {"times": 2},
        "humanize": {"timing": 0.02, "vel": 10, "seed": 42},
        "transpose": {"semitones": 0, "diatonic": 0},
    }
    return {"id": fx_id, "kind": k, "enabled": True, "params": dict(defaults[k])}


def normalize_block_fx_module(raw: Mapping[str, Any], *, fallback_id: str = "fx1") -> dict[str, Any]:
    """Validate and normalize one stackable Motif Block FX module (`SPEC-036`)."""
    k = str(raw.get("kind") or "").strip().lower()
    if k not in VALID_BLOCK_FX_KINDS:
        raise ValueError(f"Invalid block FX kind `{k}`")
    fid = str(raw.get("id") or fallback_id).strip() or fallback_id
    enabled = bool(raw.get("enabled", True))
    rp = dict(raw.get("params") or {})
    if k == "voicing":
        sh = str(rp.get("shape") or "keep").strip().lower()
        if sh not in VALID_VOICING_SHAPES:
            sh = "keep"
        params: dict[str, Any] = {
            "shape": sh,
            "octaves": _parse_octaves_list(rp.get("octaves", [0])),
            "bass_oct": max(-2, min(0, int(rp.get("bass_oct", 0) or 0))),
            "top_oct": max(0, min(2, int(rp.get("top_oct", 0) or 0))),
        }
    elif k == "arp":
        pat = str(rp.get("pattern") or "up").strip().lower()
        if pat not in VALID_ARP_PATTERNS:
            pat = "up"
        params = {
            "pattern": pat,
            "rate": max(0.0625, min(4.0, round(float(Decimal(str(rp.get("rate", 0.5)))), 4))),
            "octaves": max(1, min(3, int(rp.get("octaves", 1) or 1))),
            "gate": max(0.1, min(1.0, round(float(Decimal(str(rp.get("gate", 0.85)))), 3))),
            "seed": int(rp.get("seed", 42) or 42),
        }
    elif k == "rhythm":
        mode = str(rp.get("mode") or "chord").strip().lower()
        if mode not in VALID_RHYTHM_MODES:
            mode = "chord"
        params = {
            "phrase_id": str(rp.get("phrase_id") or "").strip(),
            "mode": mode,
        }
    elif k == "follow_chords":
        fc_mode = str(rp.get("mode") or "root").strip().lower()
        if fc_mode not in ("root", "snap_tones"):
            fc_mode = "root"
        params = {
            "phrase_id": str(rp.get("phrase_id") or "").strip(),
            "mode": fc_mode,
        }
    elif k == "punch":
        p_mode = str(rp.get("mode") or "replace").strip().lower()
        if p_mode not in ("replace", "layer"):
            p_mode = "replace"
        params = {
            "phrase_id": str(rp.get("phrase_id") or "").strip(),
            "every_bars": max(0.5, min(16.0, round(float(Decimal(str(rp.get("every_bars", 1.0)))), 4))),
            "at_beat": max(0.0, min(64.0, round(float(Decimal(str(rp.get("at_beat", 1.0)))), 4))),
            "window_beats": max(0.25, min(16.0, round(float(Decimal(str(rp.get("window_beats", 1.0)))), 4))),
            "mode": p_mode,
        }
    elif k == "swing":
        params = {
            "amount": max(0.50, min(0.75, round(float(Decimal(str(rp.get("amount", 0.667)))), 3))),
            "grid_beats": max(0.125, min(2.0, round(float(Decimal(str(rp.get("grid_beats", 0.5)))), 4))),
        }
    elif k == "harmonize":
        deg = max(-12, min(12, int(rp.get("degree", 3) or 3)))
        if abs(deg) < 2:
            deg = 3
        params = {
            "degree": deg,
            "include_source": bool(rp.get("include_source", True)),
        }
    elif k == "invert":
        params = {"diatonic": bool(rp.get("diatonic", True))}
    elif k == "retrograde":
        params = {}
    elif k == "time_scale":
        params = {"factor": max(0.25, min(4.0, round(float(Decimal(str(rp.get("factor", 0.5)))), 4)))}
    elif k == "repeat":
        params = {"times": max(2, min(8, int(rp.get("times", 2) or 2)))}
    elif k == "humanize":
        params = {
            "timing": max(0.0, min(0.2, round(float(Decimal(str(rp.get("timing", 0.02)))), 4))),
            "vel": max(0, min(40, int(rp.get("vel", 10) or 10))),
            "seed": int(rp.get("seed", 42) or 42),
        }
    else:  # transpose
        params = {
            "semitones": max(-36, min(36, int(rp.get("semitones", 0) or 0))),
            "diatonic": max(-14, min(14, int(rp.get("diatonic", 0) or 0))),
        }
    return {"id": fid, "kind": k, "enabled": enabled, "params": params}


def normalize_arrange_block(raw: Mapping[str, Any], *, fallback_id: str = "b1") -> dict[str, Any]:
    """Validate and normalize one `phrase.arrange` Motif Block spec (`SPEC-035` + `SPEC-036`)."""
    bid = str(raw.get("block_id") or fallback_id).strip() or fallback_id
    pid = str(raw.get("phrase_id") or "").strip()
    if not pid:
        raise ValueError("`arrange` block requires non-empty `phrase_id`")
    sb = max(0.0, round(float(Decimal(str(raw.get("start_beat", 0.0)))), 4))
    tr = max(-36, min(36, int(raw.get("transpose", 0) or 0)))
    dia = max(-14, min(14, int(raw.get("diatonic_shift", 0) or 0)))
    ts_b = max(0.0, round(float(Decimal(str(raw.get("trim_start_beats", 0.0)))), 4))
    te_raw = raw.get("trim_end_beats")
    te_b: float | None = None
    if te_raw is not None and str(te_raw).strip() != "":
        te_v = round(float(Decimal(str(te_raw))), 4)
        if te_v <= ts_b + 1e-4:
            raise ValueError(f"`trim_end_beats` ({te_v}) must be > `trim_start_beats` ({ts_b})")
        te_b = te_v
    t_scale = float(Decimal(str(raw.get("time_scale", 1.0))))
    if not (0.25 <= t_scale <= 4.0):
        raise ValueError(f"`time_scale` must be in [0.25, 4.0], got {t_scale}")
    arp = str(raw.get("arp_pattern") or "").strip().lower()
    if arp and arp not in VALID_ARP_PATTERNS:
        raise ValueError(f"Invalid `arp_pattern` `{arp}`")
    arp_rate = max(0.125, min(4.0, float(Decimal(str(raw.get("arp_rate", 0.5))))))
    harm = max(-12, min(12, int(raw.get("harm_degree", 0) or 0)))
    vel_sc = max(0.2, min(1.5, round(float(Decimal(str(raw.get("velocity_scale", 1.0)))), 3)))
    raw_fx = raw.get("fx") or ()
    fx_list = [
        normalize_block_fx_module(m, fallback_id=f"fx{fi + 1}")
        for fi, m in enumerate(raw_fx)
        if isinstance(m, Mapping)
    ]
    out: dict[str, Any] = {
        "block_id": bid,
        "phrase_id": pid,
        "start_beat": sb,
        "transpose": tr,
        "diatonic_shift": dia,
        "trim_start_beats": ts_b,
        "trim_end_beats": te_b,
        "invert": bool(raw.get("invert", False)),
        "invert_diatonic": bool(raw.get("invert_diatonic", True)),
        "retrograde": bool(raw.get("retrograde", False)),
        "time_scale": round(t_scale, 4),
        "arp_pattern": arp,
        "arp_rate": round(arp_rate, 4),
        "harm_degree": harm,
        "velocity_scale": vel_sc,
        "mute": bool(raw.get("mute", False)),
    }
    if fx_list:
        out["fx"] = fx_list
    return out


def _shift_by_scale_steps(pitch: int, steps: int, root_pc: int, scale: tuple[int, ...]) -> int:
    """Shift `pitch` by `steps` diatonic scale degrees (`+1` = next scale note up, `-1` = down)."""
    if steps == 0:
        return _clamp_pitch(pitch)
    scale_notes = [m for m in range(128) if ((m - root_pc) % 12) in scale]
    nearest_idx = min(range(len(scale_notes)), key=lambda i: (abs(scale_notes[i] - pitch), i))
    target_idx = max(0, min(len(scale_notes) - 1, nearest_idx + int(steps)))
    return scale_notes[target_idx]


def _shift_phrase_pitches(
    pl: dict[str, Any],
    *,
    semitones: int = 0,
    diatonic_steps: int = 0,
    key: str = "C major",
) -> dict[str, Any]:
    if semitones == 0 and diatonic_steps == 0:
        return pl
    root_pc, mode = parse_key_signature(key)
    scale = SCALE_INTERVALS.get(mode, SCALE_INTERVALS["major"])
    shifted: list[dict[str, Any]] = []
    for nt in pl.get("notes") or ():
        p = int(nt["pitch"])
        if diatonic_steps != 0:
            p = _shift_by_scale_steps(p, diatonic_steps, root_pc, scale)
        if semitones != 0:
            p = _clamp_pitch(p + semitones)
        shifted.append(
            _make_note(
                p,
                _note_start(nt),
                _note_dur(nt),
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    out = dict(pl)
    out["notes"] = shifted
    return out


def evaluate_arrange_block(
    src_payload: Mapping[str, Any],
    block: Mapping[str, Any],
    *,
    key: str = "C major",
    sources_by_id: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], float]:
    """Evaluate one Motif Block into `(board_beat_notes, block_duration_beats)` (`SPEC-035` + `SPEC-036`)."""
    blk = normalize_arrange_block(block)
    src_ts = str(src_payload.get("time_sig") or "4/4")
    src_bpb = _beats_per_bar_local(src_ts)
    src_total_beats = _phrase_bars(src_payload) * src_bpb

    ts_b = min(blk["trim_start_beats"], max(0.0, src_total_beats - 0.125))
    te_b = src_total_beats if blk["trim_end_beats"] is None else min(src_total_beats, blk["trim_end_beats"])
    if te_b <= ts_b + 1e-4:
        te_b = min(src_total_beats, ts_b + 0.5)
    span_beats = max(0.25, te_b - ts_b)

    # 1. Trim / slice source notes to `[ts_b, te_b)` shifted to 0
    trimmed_notes: list[dict[str, Any]] = []
    for nt in src_payload.get("notes") or ():
        ns = _note_start(nt)
        nd = _note_dur(nt)
        ne = ns + nd
        if ne <= ts_b + 1e-6 or ns >= te_b - 1e-6:
            continue
        cs = max(ns, ts_b) - ts_b
        ce = min(ne, te_b) - ts_b
        cd = max(0.03125, min(span_beats - cs, ce - cs))
        trimmed_notes.append(
            _make_note(
                int(nt["pitch"]),
                cs,
                cd,
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    cur_pl: dict[str, Any] = {
        "name": str(src_payload.get("name") or "Motif"),
        "length_bars": _dec(span_beats / max(0.25, src_bpb)),
        "time_sig": src_ts,
        "notes": trimmed_notes,
        "lyrics_text": "",
        "language": str(src_payload.get("language", "")),
    }

    # 2. Legacy flat block flags (backward compatibility with `SPEC-035`)
    if blk["arp_pattern"]:
        cur_pl = arpeggiate_phrase(cur_pl, pattern=blk["arp_pattern"], rate_beats=blk["arp_rate"], octaves=1)
    if blk["invert"]:
        cur_pl = invert_phrase(cur_pl, key=key, diatonic=blk["invert_diatonic"])
    if blk["retrograde"]:
        cur_pl = retrograde_phrase(cur_pl)
    dur_beats = span_beats
    if abs(blk["time_scale"] - 1.0) > 1e-4:
        cur_pl = scale_time_phrase(cur_pl, factor=blk["time_scale"])
        dur_beats = max(0.25, span_beats * blk["time_scale"])

    # 3. Ordered stackable Block FX Rack (`SPEC-036`) — runs in exact user stack order!
    for mod in blk.get("fx") or ():
        if not mod.get("enabled", True):
            continue
        mk = str(mod.get("kind") or "")
        mp = mod.get("params") or {}
        if mk == "voicing":
            cur_pl = voicing_shape_phrase(
                cur_pl,
                shape=str(mp.get("shape") or "keep"),
                octaves=mp.get("octaves", [0]),
                bass_oct=int(mp.get("bass_oct", 0) or 0),
                top_oct=int(mp.get("top_oct", 0) or 0),
            )
        elif mk == "arp":
            cur_pl = arpeggiate_phrase(
                cur_pl,
                pattern=str(mp.get("pattern") or "up"),
                rate_beats=float(mp.get("rate", 0.5) or 0.5),
                octaves=int(mp.get("octaves", 1) or 1),
                gate=float(mp.get("gate", 0.85) or 0.85),
                seed=int(mp.get("seed", 42) or 42),
            )
        elif mk == "rhythm":
            rpid = str(mp.get("phrase_id") or "").strip()
            r_src = (sources_by_id or {}).get(rpid)
            if r_src is not None:
                cur_pl = apply_rhythm_to_phrase(
                    cur_pl,
                    r_src,
                    mode=str(mp.get("mode") or "chord"),
                )
        elif mk == "follow_chords":
            cpid = str(mp.get("phrase_id") or "").strip()
            c_src = (sources_by_id or {}).get(cpid)
            if c_src is not None:
                cur_pl = follow_chords_phrase(
                    cur_pl,
                    c_src,
                    mode=str(mp.get("mode") or "root"),
                )
        elif mk == "punch":
            ppid = str(mp.get("phrase_id") or "").strip()
            p_src = (sources_by_id or {}).get(ppid)
            if p_src is not None:
                cur_pl = punch_overlay_phrase(
                    cur_pl,
                    p_src,
                    every_bars=float(mp.get("every_bars", 1.0) or 1.0),
                    at_beat=float(mp.get("at_beat", 1.0) or 1.0),
                    window_beats=float(mp.get("window_beats", 1.0) or 1.0),
                    mode=str(mp.get("mode") or "replace"),
                )
        elif mk == "swing":
            cur_pl = swing_phrase(
                cur_pl,
                amount=float(mp.get("amount", 0.667) or 0.667),
                grid_beats=float(mp.get("grid_beats", 0.5) or 0.5),
            )
        elif mk == "harmonize":
            deg = int(mp.get("degree", 3) or 3)
            if abs(deg) >= 2:
                cur_pl = harmonize_phrase(
                    cur_pl,
                    degree=deg,
                    key=key,
                    include_source=bool(mp.get("include_source", True)),
                )
        elif mk == "invert":
            cur_pl = invert_phrase(cur_pl, key=key, diatonic=bool(mp.get("diatonic", True)))
        elif mk == "retrograde":
            cur_pl = retrograde_phrase(cur_pl)
        elif mk == "time_scale":
            fac = float(mp.get("factor", 1.0) or 1.0)
            if abs(fac - 1.0) > 1e-4:
                cur_pl = scale_time_phrase(cur_pl, factor=fac)
                dur_beats = max(0.25, dur_beats * fac)
        elif mk == "repeat":
            times = max(2, min(8, int(mp.get("times", 2) or 2)))
            cur_pl = repeat_phrase(cur_pl, times=times)
            dur_beats = max(0.25, dur_beats * times)
        elif mk == "humanize":
            cur_pl = humanize_phrase(
                cur_pl,
                timing_beats=float(mp.get("timing", 0.02) or 0.02),
                vel_jitter=int(mp.get("vel", 10) or 10),
                seed=int(mp.get("seed", 42) or 42),
            )
        elif mk == "transpose":
            cur_pl = _shift_phrase_pitches(
                cur_pl,
                semitones=int(mp.get("semitones", 0) or 0),
                diatonic_steps=int(mp.get("diatonic", 0) or 0),
                key=key,
            )

    # 4. Block-level pitch drag (`diatonic_shift` + `transpose`) & legacy `harm_degree`
    cur_pl = _shift_phrase_pitches(
        cur_pl,
        semitones=int(blk["transpose"]),
        diatonic_steps=int(blk["diatonic_shift"]),
        key=key,
    )
    if blk["harm_degree"] != 0 and abs(blk["harm_degree"]) >= 2:
        cur_pl = harmonize_phrase(cur_pl, degree=blk["harm_degree"], key=key, include_source=True)

    # 5. Place at `start_beat` & apply `velocity_scale`
    sb = float(blk["start_beat"])
    vsc = float(blk["velocity_scale"])
    placed: list[dict[str, Any]] = []
    for nt in cur_pl.get("notes") or ():
        placed.append(
            _make_note(
                int(nt["pitch"]),
                sb + _note_start(nt),
                _note_dur(nt),
                velocity=int(round(_note_vel(nt) * vsc)),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )
    placed.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    return placed, dur_beats


def arrange_phrases(
    sources_by_id: Mapping[str, Mapping[str, Any]],
    blocks: Sequence[Mapping[str, Any]],
    *,
    key: str = "C major",
    length_bars: float | None = None,
    time_sig: str = "4/4",
    name: str = "",
) -> dict[str, Any]:
    """Evaluate a focused Piano-Roll Motif Board (`phrase.arrange`) into one canonical `phrase` (`SPEC-035` + `SPEC-036`)."""
    bpb = _beats_per_bar_local(time_sig)
    all_notes: list[dict[str, Any]] = []
    max_end_beat = float(length_bars) * bpb if length_bars is not None else 4.0 * bpb
    lyric_chunks: list[tuple[float, int, str]] = []
    lang = "fi"

    for idx, raw_blk in enumerate(blocks):
        blk = normalize_arrange_block(raw_blk, fallback_id=f"b{idx + 1}")
        src = sources_by_id.get(blk["phrase_id"])
        if src is None:
            continue
        placed, dur_b = evaluate_arrange_block(src, blk, key=key, sources_by_id=sources_by_id)
        max_end_beat = max(max_end_beat, float(blk["start_beat"]) + dur_b)
        if not blk["mute"]:
            all_notes.extend(placed)
            src_lyr = str(src.get("lyrics_text", "") or "").strip()
            if src_lyr and _has_non_tag_lyrics(src_lyr):
                lyric_chunks.append((float(blk["start_beat"]), idx, src_lyr))
            src_lang = str(src.get("language", "") or "").strip()
            if src_lang:
                lang = src_lang

    all_notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    lyric_chunks.sort(key=lambda item: (item[0], item[1]))
    # Join unmuted block lyrics chronologically, deduplicating consecutive identical [Tag] headers (`SPEC-039`)
    merged_lines: list[str] = []
    last_tag = ""
    for _sb, _idx, chunk in lyric_chunks:
        for ln in chunk.splitlines():
            s = ln.strip()
            if not s:
                continue
            if s.startswith("[") and s.endswith("]"):
                if s == last_tag:
                    continue
                last_tag = s
            merged_lines.append(s)
    auto_lyrics = "\n".join(merged_lines)

    bars_raw = max(1.0, max_end_beat / max(0.25, bpb))
    total_bars = float(int(bars_raw)) if abs(bars_raw - round(bars_raw)) < 1e-4 else round(bars_raw, 4)
    out: dict[str, Any] = {
        "name": name or "Motif Board",
        "length_bars": _dec(total_bars),
        "language": lang,
        "lyrics_text": auto_lyrics,
        "notes": all_notes,
    }
    if time_sig and time_sig != "4/4":
        out["time_sig"] = time_sig
    return out


def compute_phrase_mask_spans(
    mask_payload: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], float]:
    """Compute contiguous `(start_beat, end_beat, pcs, pitches)` spans for a Phrase Mask (`SPEC-037`).

    Bridges small trailing legato gate breaths (`<= 0.30` beat) on sustained notes (`dur >= 1.0` beat)
    so chord phrases generated with `gate=0.95` cover their full bar cleanly, while genuine rests
    remain strictly empty (`pcs = frozenset()`).
    """
    ts = str(mask_payload.get("time_sig") or "4/4")
    bpb = _beats_per_bar_local(ts)
    total_beats = max(0.25, _phrase_bars(mask_payload) * bpb)
    raw_notes = list(mask_payload.get("notes") or ())
    if not raw_notes:
        return [], total_beats

    # Collect onset & barline boundaries for smart legato gate-breath bridging
    bounds: set[float] = {total_beats}
    bar_t = bpb
    while bar_t < total_beats + 1e-4:
        bounds.add(round(min(total_beats, bar_t), 5))
        bar_t += bpb
    parsed: list[tuple[float, float, float, int]] = []
    for nt in raw_notes:
        ns = max(0.0, _note_start(nt))
        if ns >= total_beats - 1e-5:
            continue
        nd = max(0.03125, _note_dur(nt))
        ne = min(total_beats, ns + nd)
        parsed.append((ns, ne, nd, int(nt["pitch"])))
        bounds.add(round(ns, 5))
    sorted_bounds = sorted(bounds)

    intervals: list[tuple[float, float, int]] = []
    event_pts: set[float] = {0.0, round(total_beats, 5)}
    for ns, ne, nd, pitch in parsed:
        eff_end = ne
        if nd >= 1.0:
            for b_cand in sorted_bounds:
                if b_cand > ns + 1e-4 and b_cand >= ne - 1e-4:
                    if 0.0 < (b_cand - ne) <= 0.30 + 1e-5:
                        eff_end = b_cand
                    break
        intervals.append((ns, eff_end, pitch))
        event_pts.add(round(ns, 5))
        event_pts.add(round(eff_end, 5))

    pts = sorted(event_pts)
    spans: list[dict[str, Any]] = []
    for a, b in zip(pts, pts[1:]):
        if b - a <= 1e-5:
            continue
        mid = (a + b) * 0.5
        active_pitches = frozenset(p for ns, ne, p in intervals if ns <= mid < ne)
        if not active_pitches:
            continue
        active_pcs = frozenset(p % 12 for p in active_pitches)
        if (
            spans
            and abs(spans[-1]["end_beat"] - a) <= 1e-4
            and spans[-1]["pcs"] == active_pcs
            and spans[-1]["pitches"] == active_pitches
        ):
            spans[-1]["end_beat"] = b
        else:
            spans.append({
                "start_beat": a,
                "end_beat": b,
                "pcs": active_pcs,
                "pitches": active_pitches,
            })
    return spans, total_beats


def phrase_mask_allowed_pcs(mask_payload: Mapping[str, Any], beat: float) -> frozenset[int]:
    """Return the set of allowed pitch classes (`0..11`) at `beat` under `mask_payload` (`SPEC-037`)."""
    spans, total_b = compute_phrase_mask_spans(mask_payload)
    if not spans or total_b <= 0.0:
        return frozenset()
    b_mod = float(beat) % total_b
    if abs(b_mod - total_b) <= 1e-6:
        b_mod = 0.0
    for sp in spans:
        if sp["start_beat"] - 1e-5 <= b_mod < sp["end_beat"] - 1e-5:
            return sp["pcs"]
    return frozenset()


def phrase_mask_is_allowed(mask_payload: Mapping[str, Any], beat: float, pitch: int) -> bool:
    """Return True iff `pitch` (in any octave) is permitted at `beat` by `mask_payload` (`SPEC-037`)."""
    return (int(pitch) % 12) in phrase_mask_allowed_pcs(mask_payload, beat)


def phrase_mask_nearest_pitch(
    mask_payload: Mapping[str, Any],
    beat: float,
    target_pitch: int,
) -> int | None:
    """Return the nearest MIDI pitch in `0..127` whose pitch class is allowed at `beat`, or None in a rest."""
    pcs = phrase_mask_allowed_pcs(mask_payload, beat)
    if not pcs:
        return None
    tp = max(0, min(127, int(target_pitch)))
    return min((m for m in range(128) if (m % 12) in pcs), key=lambda m: (abs(m - tp), m))


def phrase_mask_max_dur(
    mask_payload: Mapping[str, Any],
    beat: float,
    pitch: int,
    requested_dur: float,
) -> float:
    """Clamp `requested_dur` to the contiguous span from `beat` where `pitch % 12` stays allowed (`SPEC-037`)."""
    req = max(0.0, float(requested_dur))
    spans, total_b = compute_phrase_mask_spans(mask_payload)
    if not spans or total_b <= 0.0 or req <= 1e-6:
        return 0.0
    pc = int(pitch) % 12
    cur = float(beat)
    acc = 0.0
    for _ in range(128):
        if acc >= req - 1e-5:
            return round(req, 4)
        b_mod = cur % total_b
        if abs(b_mod - total_b) <= 1e-6:
            b_mod = 0.0
        matched = next((sp for sp in spans if sp["start_beat"] - 1e-5 <= b_mod < sp["end_beat"] - 1e-5), None)
        if matched is None or pc not in matched["pcs"]:
            break
        step_avail = max(0.0, matched["end_beat"] - b_mod)
        if step_avail <= 1e-5:
            break
        take = min(req - acc, step_avail)
        acc += take
        cur += take
    return round(acc, 4)


def punch_overlay_phrase(
    base_payload: Mapping[str, Any],
    overlay_payload: Mapping[str, Any],
    *,
    every_bars: float = 1.0,
    at_beat: float = 1.0,
    window_beats: float = 1.0,
    mode: str = "replace",
) -> dict[str, Any]:
    """Procedurally punch-in (replace or layer) `overlay_payload` across recurring beat slots (`SPEC-043`)."""
    p_mode = str(mode or "replace").strip().lower()
    if p_mode not in ("replace", "layer"):
        raise ValueError(f"Unsupported punch mode `{mode}`, expected 'replace' or 'layer'")
    bpb = _beats_per_bar_local(base_payload)
    bars = _phrase_bars(base_payload)
    total_beats = bars * bpb
    period = max(0.25, float(every_bars) * bpb)
    offset = max(0.0, float(at_beat))
    win = max(0.25, float(window_beats))

    # Build recurring target slots [slot_start, slot_end)
    slots: list[tuple[float, float]] = []
    k = 0
    while True:
        s0 = k * period + offset
        if s0 >= total_beats - 1e-6:
            break
        s1 = min(total_beats, s0 + win)
        if s1 > s0 + 1e-6:
            slots.append((s0, s1))
        k += 1

    base_notes = list(base_payload.get("notes") or ())
    overlay_notes = list(overlay_payload.get("notes") or ())
    # Normalize overlay notes relative to beat 0 (preserve local rhythm within [0, win))
    out_notes: list[dict[str, Any]] = []
    for nt in base_notes:
        st = _note_start(nt)
        if p_mode == "replace" and any(s0 - 1e-6 <= st < s1 - 1e-6 for s0, s1 in slots):
            continue
        out_notes.append(
            _make_note(
                int(nt["pitch"]),
                st,
                _note_dur(nt),
                velocity=_note_vel(nt),
                syllable=str(nt.get("syllable", "")),
                shells=nt.get("shells"),
            )
        )

    for s0, s1 in slots:
        slot_len = s1 - s0
        for ont in overlay_notes:
            ost = _note_start(ont)
            if ost < -1e-6 or ost >= slot_len - 1e-6:
                continue
            out_notes.append(
                _make_note(
                    int(ont["pitch"]),
                    s0 + ost,
                    _note_dur(ont),
                    velocity=_note_vel(ont),
                    syllable=str(ont.get("syllable", "")),
                    shells=ont.get("shells"),
                )
            )

    out_notes.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    out = dict(base_payload)
    out["notes"] = out_notes
    return out


def shift_track_payload_bars(
    payload: Mapping[str, Any],
    *,
    at_bar: int = 1,
    delta_bars: int = 4,
) -> dict[str, Any]:
    """Shift clips, automations, markers, and meter changes on a `track` by `delta_bars` from `at_bar` (`SPEC-043`)."""
    if int(at_bar) < 1:
        raise ValueError(f"`at_bar` must be >= 1, got {at_bar}")
    d_bars = int(delta_bars)
    out = copy.deepcopy(dict(payload))
    if d_bars == 0:
        return out

    old_bars = max(1, int(round(float(Decimal(str(out.get("length_bars", "8")))))))
    base_ts = str(out.get("time_sig") or "4/4")
    meter_changes = list(out.get("meter_changes") or ())
    from .kinds import compute_track_bar_grid
    grid_bars = max(old_bars + abs(d_bars) + 2, int(at_bar) + abs(d_bars) + 2)
    grid = compute_track_bar_grid(grid_bars, base_ts, meter_changes)
    target_entry = grid[int(at_bar) - 1]
    at_beat = float(target_entry["start_beat"])
    bar_beats = float(target_entry["dur_beats"])
    delta_beats = d_bars * bar_beats

    if d_bars < 0:
        if int(at_bar) + d_bars < 1 and at_beat + delta_beats < -1e-6:
            # Verify no existing item would be pushed below beat 0
            for clip in out.get("clips") or ():
                sb = float(Decimal(str(clip.get("start_beat", "0"))))
                if sb >= at_beat - 1e-6 and sb + delta_beats < -1e-6:
                    raise ValueError(
                        f"Cannot shift track by {d_bars} bars at bar {at_bar}: "
                        f"clip `{clip.get('clip_id', '')}` at beat {sb:g} would become negative"
                    )
            for au in out.get("automations") or ():
                sb = float(Decimal(str(au.get("start_beat", "0"))))
                if sb >= at_beat - 1e-6 and sb + delta_beats < -1e-6:
                    raise ValueError(
                        f"Cannot shift track by {d_bars} bars at bar {at_bar}: "
                        f"automation `{au.get('auto_id', '')}` at beat {sb:g} would become negative"
                    )
            for mk in out.get("markers") or ():
                mb = float(Decimal(str(mk.get("beat", "0"))))
                if mb >= at_beat - 1e-6 and mb + delta_beats < -1e-6:
                    raise ValueError(
                        f"Cannot shift track by {d_bars} bars at bar {at_bar}: "
                        f"marker `{mk.get('label', '')}` at beat {mb:g} would become negative"
                    )
        else:
            min_allowed = max(0.0, at_beat + delta_beats)
            for clip in out.get("clips") or ():
                sb = float(Decimal(str(clip.get("start_beat", "0"))))
                if sb >= at_beat - 1e-6 and sb + delta_beats < min_allowed - 1e-6:
                    raise ValueError(f"Shift would move clip `{clip.get('clip_id', '')}` before beat {min_allowed:g}")

    from .hashing import canonical_decimal_str
    for clip in out.get("clips") or ():
        sb = float(Decimal(str(clip.get("start_beat", "0"))))
        if sb >= at_beat - 1e-6:
            clip["start_beat"] = canonical_decimal_str(_dec(max(0.0, sb + delta_beats)))

    for au in out.get("automations") or ():
        sb = float(Decimal(str(au.get("start_beat", "0"))))
        if sb >= at_beat - 1e-6:
            au["start_beat"] = canonical_decimal_str(_dec(max(0.0, sb + delta_beats)))

    for mk in out.get("markers") or ():
        mb = float(Decimal(str(mk.get("beat", "0"))))
        if mb >= at_beat - 1e-6:
            mk["beat"] = canonical_decimal_str(_dec(max(0.0, mb + delta_beats)))

    if meter_changes:
        shifted_mc = []
        for mc in meter_changes:
            b = int(mc.get("bar", 2))
            if b >= int(at_bar):
                nb = b + d_bars
                if nb >= 2:
                    shifted_mc.append({"bar": nb, "time_sig": str(mc.get("time_sig", base_ts))})
            else:
                shifted_mc.append(mc)
        out["meter_changes"] = shifted_mc

    new_bars = max(1, old_bars + d_bars)
    out["length_bars"] = canonical_decimal_str(Decimal(new_bars))
    return out


def shift_track_payload_beats(
    payload: Mapping[str, Any],
    *,
    at_beat: float = 0.0,
    delta_beats: float = 4.0,
) -> dict[str, Any]:
    """Ripple-insert (`delta_beats > 0`) or reverse-pull (`delta_beats < 0`) a track at `at_beat` (`SPEC-104`).

    Shifts clips, automations, markers, and bar-aligned meter changes atomically.
    On negative pulls (`delta_beats < 0`), safely supports BOTH cursor conventions:
      - Mode A: cursor at start of an empty gap `[at_beat, at_beat + pull)` -> pulls items at `>= at_beat + pull` left.
      - Mode B: cursor at first item after an empty gap `[at_beat - pull, at_beat)` -> pulls items at `>= at_beat` left.
    Fails closed (`ValueError`) if neither mode is clear or an item would drop below beat `0`.
    """
    at_b = float(at_beat)
    d_b = float(delta_beats)
    if at_b < -1e-6:
        raise ValueError(f"`at_beat` must be >= 0, got {at_beat}")
    at_b = max(0.0, at_b)
    out = copy.deepcopy(dict(payload))
    if abs(d_b) < 1e-6:
        return out

    from .hashing import canonical_decimal_str
    from .kinds import beats_per_bar, compute_track_bar_grid

    old_bars = max(1, int(round(float(Decimal(str(out.get("length_bars", "8")))))))
    base_ts = str(out.get("time_sig") or "4/4")
    meter_changes = list(out.get("meter_changes") or ())
    bpb = max(0.25, float(beats_per_bar(base_ts)))
    # Resolve local bar duration & 1-based bar index at `at_b`
    grid_bars = max(old_bars + 16, int(math.ceil((at_b + abs(d_b)) / bpb)) + 8)
    grid = compute_track_bar_grid(grid_bars, base_ts, meter_changes)
    at_bar_1 = 1
    local_bpb = bpb
    for idx_g, entry in enumerate(grid):
        eb = float(entry["start_beat"]) + float(entry["dur_beats"])
        if at_b < eb - 1e-6 or idx_g == len(grid) - 1:
            at_bar_1 = idx_g + 1
            local_bpb = max(0.25, float(entry["dur_beats"]))
            break

    clips = out.get("clips") or []
    autos = out.get("automations") or []
    markers = out.get("markers") or []

    def _item_beats() -> list[tuple[str, float]]:
        items: list[tuple[str, float]] = []
        for cl in clips:
            items.append((f"clip `{cl.get('clip_id', '')}`", float(Decimal(str(cl.get("start_beat", "0"))))))
        for au in autos:
            items.append((f"automation `{au.get('auto_id', '')}`", float(Decimal(str(au.get("start_beat", "0"))))))
        for mk in markers:
            items.append((f"marker `{mk.get('label', '')}`", float(Decimal(str(mk.get("beat", "0"))))))
        return items

    shift_from_beat = at_b
    if d_b < 0.0:
        pull = abs(d_b)
        all_items = _item_beats()
        in_right_gap = [(lbl, sb) for lbl, sb in all_items if (at_b - 1e-4) <= sb < (at_b + pull - 1e-4)]
        has_after_right = any(sb >= at_b + pull - 1e-4 for _, sb in all_items)
        if not in_right_gap and has_after_right:
            # Mode A: cursor is at the start of an empty gap `[at_b, at_b + pull)`
            shift_from_beat = at_b + pull
        else:
            # Mode B: cursor is on the item(s) to pull left into `[at_b - pull, at_b)`
            if at_b - pull < -1e-4:
                blocker = in_right_gap[0][0] if in_right_gap else "beat 0"
                raise ValueError(
                    f"Cannot pull -{pull:g} beats at beat {at_b:g}: {blocker} would move before beat 0"
                )
            in_left_gap = [(lbl, sb) for lbl, sb in all_items if (at_b - pull - 1e-4) <= sb < (at_b - 1e-4)]
            if in_left_gap:
                blk_lbl, blk_b = in_left_gap[0]
                raise ValueError(
                    f"Cannot pull -{pull:g} beats at beat {at_b:g}: {blk_lbl} occupies beat {blk_b:g}"
                )
            has_from_cur = any(sb >= at_b - 1e-4 for _, sb in all_items)
            if not has_from_cur:
                raise ValueError(f"Nothing to pull left at or after beat {at_b:g}")
            shift_from_beat = at_b

    for cl in clips:
        sb = float(Decimal(str(cl.get("start_beat", "0"))))
        if sb >= shift_from_beat - 1e-4:
            cl["start_beat"] = canonical_decimal_str(_dec(max(0.0, sb + d_b)))
    for au in autos:
        sb = float(Decimal(str(au.get("start_beat", "0"))))
        if sb >= shift_from_beat - 1e-4:
            au["start_beat"] = canonical_decimal_str(_dec(max(0.0, sb + d_b)))
    for mk in markers:
        mb = float(Decimal(str(mk.get("beat", "0"))))
        if mb >= shift_from_beat - 1e-4:
            mk["beat"] = canonical_decimal_str(_dec(max(0.0, mb + d_b)))

    # Shift meter_changes cleanly when delta is an integer bar multiple (local or base meter)
    raw_bars_local = d_b / local_bpb
    raw_bars_base = d_b / bpb
    if abs(raw_bars_local - round(raw_bars_local)) < 1e-4:
        whole_bars_d = int(round(raw_bars_local))
    elif abs(raw_bars_base - round(raw_bars_base)) < 1e-4:
        whole_bars_d = int(round(raw_bars_base))
    else:
        whole_bars_d = 0
    if meter_changes and whole_bars_d != 0:
        mc_cut_bar = at_bar_1 if d_b > 0 else max(2, at_bar_1 + (abs(whole_bars_d) if shift_from_beat > at_b + 1e-4 else 0))
        shifted_mc = []
        for mc in meter_changes:
            b = int(mc.get("bar", 2))
            if b >= mc_cut_bar:
                nb = b + whole_bars_d
                if nb >= 2:
                    shifted_mc.append({"bar": nb, "time_sig": str(mc.get("time_sig", base_ts))})
            else:
                shifted_mc.append(mc)
        out["meter_changes"] = shifted_mc

    # Update length_bars cleanly (never chop existing content, never drop < 1 or exceed 128)
    max_sb = max((sb for _, sb in _item_beats()), default=0.0)
    min_bars_needed = max(1, int(math.ceil((max_sb + 0.01) / bpb))) if max_sb > 0 else 1
    if whole_bars_d != 0:
        new_bars = max(min_bars_needed, old_bars + whole_bars_d)
    elif d_b > 0:
        new_bars = max(old_bars, min_bars_needed)
    else:
        new_bars = max(min_bars_needed, old_bars)
    new_bars = max(1, min(128, new_bars))
    out["length_bars"] = canonical_decimal_str(Decimal(new_bars))
    return out


def compute_clip_repeat_counts(clips: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Return 1-based per-lane repeat occurrence index for every clip (`SPEC-051`).

    Clips sharing `(lane_id, source_node_id)` are ordered by `(start_beat, clip_id)`.
    Occurrence `1` is the first appearance; `2`, `3`, ... surface subtle `×2`, `×3`
    repeat-honesty badges on the Track Timeline.
    """
    grouped: dict[tuple[str, str], list[tuple[float, str]]] = {}
    for cl in clips:
        cid = str(cl.get("clip_id") or "")
        src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
        lid = str(cl.get("lane_id") or "")
        if not cid or not src_id:
            continue
        sb = float(Decimal(str(cl.get("start_beat", "0"))))
        grouped.setdefault((lid, src_id), []).append((sb, cid))
    counts: dict[str, int] = {}
    for entries in grouped.values():
        entries.sort(key=lambda item: (item[0], item[1]))
        for idx, (_, cid) in enumerate(entries, start=1):
            counts[cid] = idx
    return counts


def split_track_clip_payload(
    track_payload: Mapping[str, Any],
    clip_id: str,
    *,
    split_beat: float,
    bpm: float,
    source_duration_sec: float,
    crossfade_sec: float = 0.010,
) -> tuple[dict[str, Any], str, str]:
    """Purely split one clip inside a `track` payload at `split_beat` (`SPEC-051`).

    Returns `(new_track_payload, left_clip_id, right_clip_id)`.
    """
    out = copy.deepcopy(dict(track_payload))
    clips = [dict(c) for c in (out.get("clips") or ())]
    target_idx = next((i for i, c in enumerate(clips) if str(c.get("clip_id")) == str(clip_id)), -1)
    if target_idx < 0:
        raise ValueError(f"Clip `{clip_id}` not found on track")

    cl = clips[target_idx]
    spb = 60.0 / max(20.0, float(bpm))
    sb = float(Decimal(str(cl.get("start_beat", "0"))))
    trim_start_s = float(Decimal(str(cl.get("trim_start_sec", "0"))))
    orig_trim_end_raw = cl.get("trim_end_sec")
    orig_trim_end_s = (
        float(Decimal(str(orig_trim_end_raw)))
        if orig_trim_end_raw is not None
        else max(trim_start_s + 0.05, float(source_duration_sec))
    )
    eff_sec = max(0.0, orig_trim_end_s - trim_start_s)
    eff_beats = eff_sec / spb
    margin_b = 0.125
    if not (sb + margin_b <= float(split_beat) <= sb + eff_beats - margin_b):
        raise ValueError(
            f"Split beat {split_beat:g} is outside clip `{clip_id}` span "
            f"[{sb + margin_b:.3f} .. {sb + eff_beats - margin_b:.3f}]"
        )

    left_beats = float(split_beat) - sb
    mid_trim_s = round(trim_start_s + left_beats * spb, 4)
    if mid_trim_s <= trim_start_s + 1e-4 or mid_trim_s >= orig_trim_end_s - 1e-4:
        raise ValueError(f"Split beat {split_beat:g} produces an empty trim slice on `{clip_id}`")

    from .hashing import canonical_decimal_str

    xf_s = max(0.0, min(0.5, round(float(crossfade_sec), 4)))
    left_cl = dict(cl)
    left_cl["trim_end_sec"] = canonical_decimal_str(_dec(mid_trim_s))
    if xf_s > 0.0:
        left_cl["fade_out_sec"] = canonical_decimal_str(_dec(xf_s))

    existing_ids = {str(c.get("clip_id", "")) for c in clips}
    base_right = f"{clip_id}_r"
    right_cid = base_right
    suffix = 2
    while right_cid in existing_ids:
        right_cid = f"{base_right}{suffix}"
        suffix += 1

    right_cl = dict(cl)
    right_cl["clip_id"] = right_cid
    right_cl["start_beat"] = canonical_decimal_str(_dec(round(float(split_beat), 4)))
    right_cl["trim_start_sec"] = canonical_decimal_str(_dec(mid_trim_s))
    if xf_s > 0.0:
        right_cl["fade_in_sec"] = canonical_decimal_str(_dec(xf_s))
    if orig_trim_end_raw is not None:
        right_cl["trim_end_sec"] = canonical_decimal_str(_dec(round(orig_trim_end_s, 4)))
    else:
        right_cl.pop("trim_end_sec", None)

    clips[target_idx] = left_cl
    clips.insert(target_idx + 1, right_cl)
    out["clips"] = clips
    return out, str(clip_id), right_cid


def thin_phrase_notes(
    notes: Sequence[Mapping[str, Any]],
    *,
    keep_ratio: float = 0.5,
) -> list[dict[str, Any]]:
    """Deterministically thin phrase notes for subtractive B-sections (`SPEC-051`).

    Prioritizes bar downbeats and strong beats so groove anchors remain intact.
    """
    if not notes:
        return []
    ratio = max(0.1, min(1.0, float(keep_ratio)))
    by_onset: dict[float, list[dict[str, Any]]] = {}
    for raw_n in notes:
        n_copy = copy.deepcopy(dict(raw_n))
        sb = round(_note_start(n_copy), 4)
        by_onset.setdefault(sb, []).append(n_copy)

    if len(by_onset) <= 1 or ratio >= 0.999:
        return [copy.deepcopy(dict(n)) for n in notes]

    def _metric_rank(onset_b: float, grp: list[dict[str, Any]]) -> tuple[int, float, float]:
        if abs(onset_b % 4.0) < 1e-3:
            tier = 0
        elif abs(onset_b % 2.0) < 1e-3:
            tier = 1
        elif abs(onset_b % 1.0) < 1e-3:
            tier = 2
        elif abs(onset_b % 0.5) < 1e-3:
            tier = 3
        else:
            tier = 4
        max_vel = max((_note_vel(x) for x in grp), default=0.8)
        return (tier, -max_vel, onset_b)

    ranked = sorted(by_onset.items(), key=lambda kv: _metric_rank(kv[0], kv[1]))
    keep_n = max(1, int(round(len(ranked) * ratio)))
    kept_onsets = {sb for sb, _ in ranked[:keep_n]}
    out: list[dict[str, Any]] = []
    for sb in sorted(kept_onsets):
        out.extend(by_onset[sb])
    out.sort(key=lambda n: (_note_start(n), int(n["pitch"])))
    return out
