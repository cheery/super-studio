"""Extensible `NodeKindRegistry` and built-in Studio node kinds (`core/kinds.py`).

Built-in kinds include primitives (`text`, `decimal`) and studio domain kinds
(`song_map`, `phrase`, `voice`, `realization`, `mix_channel`, `mix_chain`).
Additional kinds can be registered at runtime without modifying the DAG engine.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Mapping, Sequence

from .errors import OverlappingAutomationError, PayloadValidationError, UnknownNodeKindError
from .hashing import canonical_decimal_str, normalize_json_value
from .procedural import parse_key_signature
from .shells import normalize_note_shells

NormalizerFn = Callable[[Any], dict[str, Any]]


@dataclass(frozen=True)
class KindSpec:
    """Declarative registration for a node kind."""

    name: str
    normalizer: NormalizerFn
    description: str = ""


TIME_SIG_PRESETS: tuple[str, ...] = (
    "4/4",
    "3/4",
    "6/8",
    "2/4",
    "5/4",
    "7/4",
    "5/8",
    "7/8",
    "9/8",
    "11/8",
    "12/8",
    "13/8",
    "15/16",
)

_VALID_METER_DENS = frozenset({1, 2, 4, 8, 16})


def parse_time_signature(raw: Any) -> tuple[int, int]:
    """Parse and validate a musical time signature like `'4/4'`, `'3/4'`, `'7/8'`."""
    s = str(raw or "4/4").strip()
    if "/" not in s:
        raise PayloadValidationError(f"Time signature must be '<num>/<den>' (e.g. '3/4'), got {raw!r}")
    parts = s.split("/")
    if len(parts) != 2:
        raise PayloadValidationError(f"Invalid time signature: {raw!r}")
    try:
        num = int(parts[0].strip())
        den = int(parts[1].strip())
    except ValueError as exc:
        raise PayloadValidationError(f"Invalid time signature numbers: {raw!r}") from exc
    if not (1 <= num <= 32):
        raise PayloadValidationError(f"Time signature numerator must be in [1, 32], got {num}")
    if den not in _VALID_METER_DENS:
        raise PayloadValidationError(f"Time signature denominator must be one of {sorted(_VALID_METER_DENS)}, got {den}")
    return num, den


def canonical_time_sig(raw: Any) -> str:
    num, den = parse_time_signature(raw)
    return f"{num}/{den}"


def beats_per_bar(time_sig: Any = "4/4") -> float:
    """Return quarter-note beats per bar (`4/4` -> 4.0, `3/4` -> 3.0, `6/8` -> 3.0, `7/8` -> 3.5)."""
    num, den = parse_time_signature(time_sig)
    return float(num) * (4.0 / float(den))


def beat_subdivision(time_sig: Any = "4/4") -> float:
    """Return quarter-note spacing between primary beat lines (`4/4` -> 1.0, `7/8` -> 0.5)."""
    _num, den = parse_time_signature(time_sig)
    return 4.0 / float(den)


def steps_per_bar(time_sig: Any = "4/4", step_beats: float = 0.25) -> int:
    """Return number of step-sequencer columns per bar (`4/4` -> 16, `3/4` -> 12, `7/8` -> 14, `5/4` -> 20)."""
    return max(1, int(round(beats_per_bar(time_sig) / max(1e-4, float(step_beats)))))


def compute_track_bar_grid(
    total_bars: int,
    base_time_sig: str = "4/4",
    meter_changes: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Build deterministic 1-indexed bar geometry supporting mid-track time-signature changes (`SPEC-025`)."""
    n_bars = max(1, int(total_bars))
    cur_ts = canonical_time_sig(base_time_sig or "4/4")
    changes_by_bar: dict[int, str] = {}
    for mc in meter_changes or ():
        try:
            b = int(mc.get("bar", 0))
            ts = canonical_time_sig(mc.get("time_sig", "4/4"))
            if b == 1:
                cur_ts = ts
            elif b >= 2:
                changes_by_bar[b] = ts
        except (ValueError, TypeError, PayloadValidationError):
            continue
    out: list[dict[str, Any]] = []
    beat_pos = 0.0
    for bar_no in range(1, n_bars + 1):
        is_change = bar_no == 1
        if bar_no in changes_by_bar:
            new_ts = changes_by_bar[bar_no]
            if new_ts != cur_ts:
                cur_ts = new_ts
                is_change = True
            else:
                is_change = True
        bpb = beats_per_bar(cur_ts)
        out.append(
            {
                "bar": bar_no,
                "start_beat": round(beat_pos, 6),
                "dur_beats": bpb,
                "time_sig": cur_ts,
                "beat_step": beat_subdivision(cur_ts),
                "is_change": is_change,
            }
        )
        beat_pos += bpb
    return out


def track_total_beats_from_grid(
    total_bars: float,
    base_time_sig: str = "4/4",
    meter_changes: Sequence[Mapping[str, Any]] = (),
) -> float:
    """Return total quarter-note beats spanned by `total_bars` honoring mid-track `meter_changes`."""
    full_bars = max(1, int(total_bars))
    frac = max(0.0, float(total_bars) - float(full_bars))
    grid = compute_track_bar_grid(full_bars + (1 if frac > 1e-6 else 0), base_time_sig, meter_changes)
    if frac <= 1e-6:
        last = grid[full_bars - 1]
        return float(last["start_beat"]) + float(last["dur_beats"])
    last = grid[full_bars]
    return float(last["start_beat"]) + float(last["dur_beats"]) * frac


def bar_to_start_beat(
    bar_no: int,
    base_time_sig: str = "4/4",
    meter_changes: Sequence[Mapping[str, Any]] = (),
) -> float:
    """Return the exact quarter-note start beat of 1-indexed `bar_no`, honoring mid-track `meter_changes` (`BUG-136`)."""
    b_idx = max(1, int(bar_no))
    grid = compute_track_bar_grid(b_idx, base_time_sig, meter_changes)
    return float(grid[b_idx - 1]["start_beat"])


def beat_to_bar_and_offset(
    beat: float,
    base_time_sig: str = "4/4",
    meter_changes: Sequence[Mapping[str, Any]] = (),
) -> tuple[int, float]:
    """Map `beat >= 0` onto `(1-indexed bar_no, beat_offset_within_bar)` across mixed `meter_changes` (`BUG-136`)."""
    b_val = max(0.0, float(beat))
    if b_val <= 1e-6:
        return 1, 0.0
    # Estimate upper bound of bars needed (smallest meter is 1/16 = 0.25 beats, cap gracefully)
    min_bpb = beats_per_bar(base_time_sig or "4/4")
    for mc in meter_changes or ():
        try:
            min_bpb = min(min_bpb, beats_per_bar(str(mc.get("time_sig") or "4/4")))
        except Exception:
            pass
    est_bars = max(16, int(b_val / max(0.25, min_bpb)) + 4)
    grid = compute_track_bar_grid(est_bars, base_time_sig, meter_changes)
    for row in grid:
        sb = float(row["start_beat"])
        eb = sb + float(row["dur_beats"])
        if b_val < eb - 1e-5:
            off = max(0.0, b_val - sb)
            if off < 1e-4:
                off = 0.0
            return int(row["bar"]), round(off, 6)
    last = grid[-1]
    extra_b = max(0.0, b_val - (float(last["start_beat"]) + float(last["dur_beats"])))
    step = max(0.25, float(last["dur_beats"]))
    add_bars = int(extra_b // step) + 1
    rem = extra_b - (add_bars - 1) * step
    return int(last["bar"]) + add_bars, round(max(0.0, rem), 6)


def snap_beat_to_track_bar(
    beat: float,
    base_time_sig: str = "4/4",
    meter_changes: Sequence[Mapping[str, Any]] = (),
) -> float:
    """Snap `beat` to the nearest true bar downbeat honoring mid-track `meter_changes` (`BUG-136`)."""
    b_val = max(0.0, float(beat))
    bar_no, off = beat_to_bar_and_offset(b_val, base_time_sig, meter_changes)
    grid = compute_track_bar_grid(bar_no + 1, base_time_sig, meter_changes)
    cur_row = grid[bar_no - 1]
    cur_sb = float(cur_row["start_beat"])
    cur_dur = float(cur_row["dur_beats"])
    if off >= cur_dur * 0.5:
        return round(float(grid[bar_no]["start_beat"]), 4)
    return round(cur_sb, 4)


def remap_markers_for_meter_change(
    markers: Sequence[Mapping[str, Any]],
    old_time_sig: str,
    old_meter_changes: Sequence[Mapping[str, Any]],
    new_time_sig: str,
    new_meter_changes: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Keep Track Markers anchored to their musical bar positions when meter or `meter_changes` change (`BUG-136`)."""
    if not markers:
        return []
    out: list[dict[str, Any]] = []
    seen_beats: set[float] = set()
    for mk in markers:
        old_b = float(Decimal(str(mk.get("beat", "0"))))
        bar_no, off = beat_to_bar_and_offset(old_b, old_time_sig, old_meter_changes)
        grid_new = compute_track_bar_grid(bar_no, new_time_sig, new_meter_changes)
        row_new = grid_new[bar_no - 1]
        new_sb = float(row_new["start_beat"])
        new_dur = float(row_new["dur_beats"])
        eff_off = 0.0 if off < 1e-4 else min(off, max(0.0, new_dur - 0.0625))
        new_b = round(new_sb + eff_off, 4)
        if new_b in seen_beats:
            continue
        seen_beats.add(new_b)
        item = dict(mk)
        item["beat"] = canonical_decimal_str(Decimal(f"{new_b:.4f}".rstrip("0").rstrip(".") or "0"))
        out.append(item)
    out.sort(key=lambda m: float(Decimal(str(m.get("beat", "0")))))
    return out


def _require_dict(kind: str, payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise PayloadValidationError(f"Kind `{kind}` expects a dict payload, got {type(payload).__name__}")
    return payload


def _require_str(kind: str, field: str, value: Any, *, allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise PayloadValidationError(f"`{kind}.{field}` must be a string, got {type(value).__name__}")
    if not allow_empty and not value.strip():
        raise PayloadValidationError(f"`{kind}.{field}` must not be empty")
    return value


def _normalize_text(payload: Any) -> dict[str, Any]:
    if isinstance(payload, str):
        return {"value": payload, "language": "", "role": ""}
    d = _require_dict("text", payload)
    if "value" not in d:
        raise PayloadValidationError("`text` payload requires `value`")
    value = _require_str("text", "value", d["value"], allow_empty=True)
    language = _require_str("text", "language", d.get("language", ""), allow_empty=True)
    role = _require_str("text", "role", d.get("role", ""), allow_empty=True)
    return {"value": value, "language": language, "role": role}


def _normalize_decimal(payload: Any) -> dict[str, Any]:
    if isinstance(payload, (Decimal, int, float, str)) and not isinstance(payload, bool):
        return {"value": canonical_decimal_str(payload), "unit": ""}
    d = _require_dict("decimal", payload)
    if "value" not in d:
        raise PayloadValidationError("`decimal` payload requires `value`")
    val_str = canonical_decimal_str(d["value"])
    unit = _require_str("decimal", "unit", d.get("unit", ""), allow_empty=True)
    return {"value": val_str, "unit": unit}


def _normalize_song_map(payload: Any) -> dict[str, Any]:
    d = _require_dict("song_map", payload)
    bpm = canonical_decimal_str(d.get("bpm", 120))
    if Decimal(bpm) <= 0:
        raise PayloadValidationError(f"`song_map.bpm` must be > 0, got {bpm}")
    key = _require_str("song_map", "key", d.get("key", "C major"), allow_empty=False)
    time_sig = _require_str("song_map", "time_sig", d.get("time_sig", "4/4"), allow_empty=False)
    raw_sections = d.get("sections", [])
    if not isinstance(raw_sections, list):
        raise PayloadValidationError("`song_map.sections` must be a list")
    sections: list[dict[str, Any]] = []
    for idx, sec in enumerate(raw_sections):
        if not isinstance(sec, dict):
            raise PayloadValidationError(f"`song_map.sections[{idx}]` must be a dict")
        name = _require_str("song_map", f"sections[{idx}].name", sec.get("name", ""), allow_empty=False)
        start_bar = canonical_decimal_str(sec.get("start_bar", 0))
        end_bar = canonical_decimal_str(sec.get("end_bar", 4))
        if Decimal(end_bar) <= Decimal(start_bar):
            raise PayloadValidationError(
                f"`song_map.sections[{idx}]` end_bar ({end_bar}) must be > start_bar ({start_bar})"
            )
        chords = sec.get("chords", [])
        if not isinstance(chords, list) or not all(isinstance(c, str) for c in chords):
            raise PayloadValidationError(f"`song_map.sections[{idx}].chords` must be a list of strings")
        sections.append(
            {
                "name": name,
                "start_bar": start_bar,
                "end_bar": end_bar,
                "chords": list(chords),
            }
        )
    return {"bpm": bpm, "key": key, "time_sig": time_sig, "sections": sections}


def _normalize_phrase(payload: Any) -> dict[str, Any]:
    d = _require_dict("phrase", payload)
    name = _require_str("phrase", "name", d.get("name", ""), allow_empty=False)
    length_bars = canonical_decimal_str(d.get("length_bars", 4))
    if Decimal(length_bars) <= 0:
        raise PayloadValidationError(f"`phrase.length_bars` must be > 0, got {length_bars}")
    lead_in_beats = canonical_decimal_str(d.get("lead_in_beats", 0))
    if Decimal(lead_in_beats) < 0 or Decimal(lead_in_beats) > Decimal("16"):
        raise PayloadValidationError(f"`phrase.lead_in_beats` must be in [0, 16], got {lead_in_beats}")
    tail_out_beats = canonical_decimal_str(d.get("tail_out_beats", 0))
    if Decimal(tail_out_beats) < 0 or Decimal(tail_out_beats) > Decimal("16"):
        raise PayloadValidationError(f"`phrase.tail_out_beats` must be in [0, 16], got {tail_out_beats}")
    min_start = -Decimal(lead_in_beats)
    raw_notes = d.get("notes", [])
    if not isinstance(raw_notes, list):
        raise PayloadValidationError("`phrase.notes` must be a list")
    notes: list[dict[str, Any]] = []
    for idx, note in enumerate(raw_notes):
        if not isinstance(note, dict):
            raise PayloadValidationError(f"`phrase.notes[{idx}]` must be a dict")
        start_beat = canonical_decimal_str(note.get("start_beat", 0))
        dur_beats = canonical_decimal_str(note.get("dur_beats", 1))
        if Decimal(start_beat) < min_start:
            raise PayloadValidationError(
                f"`phrase.notes[{idx}].start_beat` ({start_beat}) must be >= {min_start}"
            )
        if Decimal(dur_beats) <= 0:
            raise PayloadValidationError(f"`phrase.notes[{idx}].dur_beats` must be > 0")
        pitch = note.get("pitch")
        if isinstance(pitch, bool) or not isinstance(pitch, int) or not (0 <= pitch <= 127):
            raise PayloadValidationError(f"`phrase.notes[{idx}].pitch` must be int in [0, 127], got {pitch!r}")
        velocity = note.get("velocity", 96)
        if isinstance(velocity, bool) or not isinstance(velocity, int) or not (1 <= velocity <= 127):
            raise PayloadValidationError(f"`phrase.notes[{idx}].velocity` must be int in [1, 127], got {velocity!r}")
        entry: dict[str, Any] = {
            "start_beat": start_beat,
            "dur_beats": dur_beats,
            "pitch": pitch,
            "velocity": velocity,
        }
        if "syllable" in note and note["syllable"] is not None:
            entry["syllable"] = _require_str("phrase", f"notes[{idx}].syllable", note["syllable"], allow_empty=True)
        if "shells" in note and note["shells"] is not None:
            norm_shells = normalize_note_shells(note["shells"], field_name=f"phrase.notes[{idx}].shells")
            if norm_shells:
                entry["shells"] = norm_shells
        if "prob" in note and note["prob"] is not None:
            prob_s = canonical_decimal_str(note["prob"])
            prob_d = Decimal(prob_s)
            if prob_d <= 0 or prob_d > Decimal("1"):
                raise PayloadValidationError(f"`phrase.notes[{idx}].prob` must be in (0, 1], got {prob_s}")
            if prob_d < Decimal("1"):
                entry["prob"] = prob_s
        if "p_locks" in note and note["p_locks"] is not None:
            raw_pl = note["p_locks"]
            if not isinstance(raw_pl, dict):
                raise PayloadValidationError(f"`phrase.notes[{idx}].p_locks` must be a dict")
            pl_clean: dict[str, str] = {}
            for pk, pv in sorted(raw_pl.items()):
                k_str = _require_str("phrase", f"notes[{idx}].p_locks key", pk, allow_empty=False).strip()
                pl_clean[k_str] = canonical_decimal_str(pv)
            if pl_clean:
                entry["p_locks"] = pl_clean
        notes.append(entry)
    lyrics_text = _require_str("phrase", "lyrics_text", d.get("lyrics_text", ""), allow_empty=True)
    language = _require_str("phrase", "language", d.get("language", "fi"), allow_empty=True)
    out: dict[str, Any] = {
        "name": name,
        "length_bars": length_bars,
        "notes": notes,
        "lyrics_text": lyrics_text,
        "language": language,
    }
    if d.get("lyrics_node_id") is not None and str(d["lyrics_node_id"]).strip():
        out["lyrics_node_id"] = _require_str("phrase", "lyrics_node_id", d["lyrics_node_id"], allow_empty=False)
    if d.get("time_sig") is not None and str(d["time_sig"]).strip():
        ts = canonical_time_sig(d["time_sig"])
        if ts != "4/4":
            out["time_sig"] = ts
    if Decimal(lead_in_beats) > 0:
        out["lead_in_beats"] = lead_in_beats
    if Decimal(tail_out_beats) > 0:
        out["tail_out_beats"] = tail_out_beats
    raw_autos = d.get("automations")
    if raw_autos is not None:
        if not isinstance(raw_autos, list):
            raise PayloadValidationError("`phrase.automations` must be a list")
        autos: list[dict[str, Any]] = []
        seen_aids: set[str] = set()
        spans_by_param: dict[str, list[tuple[Decimal, Decimal, str]]] = {}
        for idx, au in enumerate(raw_autos):
            if not isinstance(au, dict):
                raise PayloadValidationError(f"`phrase.automations[{idx}]` must be a dict")
            aid = _require_str("phrase", f"automations[{idx}].auto_id", au.get("auto_id", f"pauto_{idx + 1}"), allow_empty=False)
            if aid in seen_aids:
                raise PayloadValidationError(f"Duplicate phrase automation id `{aid}`")
            seen_aids.add(aid)
            cid = _require_str("phrase", f"automations[{idx}].curve_node_id", au.get("curve_node_id", ""), allow_empty=False)
            param = _require_str("phrase", f"automations[{idx}].param", au.get("param", ""), allow_empty=False).lower()
            s_beat = canonical_decimal_str(au.get("start_beat", 0))
            d_beats = canonical_decimal_str(au.get("duration_beats", 4))
            sb_dec, db_dec = Decimal(s_beat), Decimal(d_beats)
            if sb_dec < min_start:
                raise PayloadValidationError(
                    f"`phrase.automations[{idx}].start_beat` ({s_beat}) must be >= {min_start}"
                )
            if db_dec <= 0:
                raise PayloadValidationError(f"`phrase.automations[{idx}].duration_beats` must be > 0")
            eb_dec = sb_dec + db_dec
            for osb, oeb, oaid in spans_by_param.get(param, ()):
                if sb_dec < oeb and osb < eb_dec:
                    raise PayloadValidationError(
                        f"Overlapping phrase automation on `{param}` (`{oaid}` [{osb}, {oeb}) vs `{aid}` [{sb_dec}, {eb_dec}))"
                    )
            spans_by_param.setdefault(param, []).append((sb_dec, eb_dec, aid))
            entry: dict[str, Any] = {
                "auto_id": aid,
                "curve_node_id": cid,
                "param": param,
                "start_beat": s_beat,
                "duration_beats": d_beats,
            }
            if au.get("label") is not None and str(au["label"]).strip():
                entry["label"] = _require_str("phrase", f"automations[{idx}].label", au["label"], allow_empty=False)
            autos.append(entry)
        if autos:
            autos.sort(key=lambda a: (Decimal(a["start_beat"]), a["param"], a["auto_id"]))
            out["automations"] = autos
    key_changes = _normalize_key_changes("phrase", d.get("key_changes"))
    if key_changes:
        out["key_changes"] = key_changes
    raw_ll = d.get("lane_lengths")
    if raw_ll is not None:
        if not isinstance(raw_ll, dict):
            raise PayloadValidationError("`phrase.lane_lengths` must be a dict of {pitch: steps}")
        ll_clean: dict[str, int] = {}
        for rk, rv in sorted(raw_ll.items(), key=lambda kv: int(str(kv[0]))):
            try:
                p_int = int(str(rk).strip())
            except ValueError as exc:
                raise PayloadValidationError(f"`phrase.lane_lengths` pitch key must be int in 0..127, got {rk!r}") from exc
            if not (0 <= p_int <= 127):
                raise PayloadValidationError(f"`phrase.lane_lengths` pitch key out of 0..127: {p_int}")
            if isinstance(rv, bool) or not isinstance(rv, int) or not (1 <= rv <= 64):
                raise PayloadValidationError(f"`phrase.lane_lengths[{p_int}]` must be int in 1..64, got {rv!r}")
            ll_clean[str(p_int)] = rv
        if ll_clean:
            out["lane_lengths"] = ll_clean
    raw_vm = d.get("view_mode")
    if raw_vm is not None and str(raw_vm).strip():
        vm_s = str(raw_vm).strip().lower()
        if vm_s == "sheet":
            vm_s = "score"
        elif vm_s in ("gesture", "upic"):
            vm_s = "draw"
        if vm_s not in ("piano", "steps", "score", "draw"):
            raise PayloadValidationError(f"`phrase.view_mode` must be piano|steps|score|draw, got {raw_vm!r}")
        if vm_s != "piano":
            out["view_mode"] = vm_s
    return out


def _normalize_voice(payload: Any) -> dict[str, Any]:
    d = _require_dict("voice", payload)
    name = _require_str("voice", "name", d.get("name", ""), allow_empty=False)
    role = d.get("role", d.get("kind", "instrument"))
    if role not in ("vocal", "instrument"):
        raise PayloadValidationError(f"`voice.role` must be 'vocal' or 'instrument', got {role!r}")
    caption = _require_str("voice", "caption", d.get("caption", ""), allow_empty=True)
    engine_id = _require_str("voice", "engine_id", d.get("engine_id", "acestep"), allow_empty=False)
    model_ref = _require_str("voice", "model_ref", d.get("model_ref", ""), allow_empty=True)
    default_params = d.get("default_params", {})
    if not isinstance(default_params, dict):
        raise PayloadValidationError("`voice.default_params` must be a dict")
    out: dict[str, Any] = {
        "name": name,
        "role": role,
        "caption": caption,
        "engine_id": engine_id,
        "model_ref": model_ref,
        "default_params": normalize_json_value(default_params),
    }
    if d.get("timbre_ref_sha") is not None:
        out["timbre_ref_sha"] = _require_str("voice", "timbre_ref_sha", d["timbre_ref_sha"], allow_empty=True)
    if d.get("reference_audio_path") is not None and str(d["reference_audio_path"]).strip():
        out["reference_audio_path"] = _require_str("voice", "reference_audio_path", d["reference_audio_path"], allow_empty=False)
    for ref_key in ("caption_node_id", "timbre_ref_node_id"):
        if d.get(ref_key) is not None and str(d[ref_key]).strip():
            out[ref_key] = _require_str("voice", ref_key, d[ref_key], allow_empty=False)
    return out


_VALID_FX_TYPES = frozenset({"hpf", "eq3", "comp", "drive", "chorus", "delay", "room", "limiter", "wasm_fx"})


def _normalize_fx_modules(raw_modules: Any, *, field_name: str = "fx_chain.modules") -> list[dict[str, Any]]:
    if not isinstance(raw_modules, list):
        raise PayloadValidationError(f"`{field_name}` must be a list")
    out: list[dict[str, Any]] = []
    for idx, mod in enumerate(raw_modules):
        if not isinstance(mod, dict):
            raise PayloadValidationError(f"`{field_name}[{idx}]` must be a dict")
        mtype = str(mod.get("type", "")).strip().lower()
        if mtype not in _VALID_FX_TYPES:
            raise PayloadValidationError(
                f"`{field_name}[{idx}].type` must be one of {sorted(_VALID_FX_TYPES)}, got {mtype!r}"
            )
        norm = normalize_json_value(mod)
        norm["type"] = mtype
        norm["enabled"] = bool(mod.get("enabled", True))
        if mtype == "wasm_fx":
            cid = str(mod.get("cartridge_id", "")).strip()
            if not cid:
                raise PayloadValidationError(f"`{field_name}[{idx}].cartridge_id` must be a non-empty string for `wasm_fx`")
            norm["cartridge_id"] = cid
            knobs = mod.get("knobs")
            if knobs is not None and not isinstance(knobs, dict):
                raise PayloadValidationError(f"`{field_name}[{idx}].knobs` must be a dict")
            norm["knobs"] = normalize_json_value(knobs or {})
        out.append(norm)
    return out


def _normalize_fx_chain(payload: Any) -> dict[str, Any]:
    if isinstance(payload, list):
        return {"modules": _normalize_fx_modules(payload), "preset": ""}
    d = _require_dict("fx_chain", payload)
    modules = _normalize_fx_modules(d.get("modules", []))
    preset = _require_str("fx_chain", "preset", d.get("preset", ""), allow_empty=True)
    return {"modules": modules, "preset": preset}


def _normalize_sends_field(raw_sends: Any, *, kind_name: str) -> list[dict[str, Any]] | dict[str, str]:
    """Accept either dynamic channel-target send list or legacy `{bus: level}` dict."""
    if isinstance(raw_sends, dict):
        return {
            _require_str(kind_name, "sends key", k, allow_empty=False): canonical_decimal_str(v)
            for k, v in raw_sends.items()
        }
    if not isinstance(raw_sends, list):
        raise PayloadValidationError(f"`{kind_name}.sends` must be a list of send specs or a dict")
    sends: list[dict[str, Any]] = []
    for idx, s in enumerate(raw_sends):
        if not isinstance(s, dict):
            raise PayloadValidationError(f"`{kind_name}.sends[{idx}]` must be a dict")
        send_id = _require_str(kind_name, f"sends[{idx}].send_id", s.get("send_id", f"send_{idx + 1}"), allow_empty=False)
        target_ch = _require_str(
            kind_name, f"sends[{idx}].target_channel_id", s.get("target_channel_id", ""), allow_empty=False
        )
        entry: dict[str, Any] = {
            "send_id": send_id,
            "target_channel_id": target_ch,
            "pre_fader": bool(s.get("pre_fader", False)),
        }
        if s.get("level_node_id") is not None:
            entry["level_node_id"] = _require_str(
                kind_name, f"sends[{idx}].level_node_id", s["level_node_id"], allow_empty=False
            )
        if s.get("level") is not None or "level_node_id" not in entry:
            lvl = canonical_decimal_str(s.get("level", 0))
            if Decimal(lvl) < 0:
                raise PayloadValidationError(f"`{kind_name}.sends[{idx}].level` must be >= 0, got {lvl}")
            entry["level"] = lvl
        sends.append(entry)
    return sends


def _normalize_realization(payload: Any) -> dict[str, Any]:
    d = _require_dict("realization", payload)
    pending = bool(d.get("pending", False))
    audio_sha256 = _require_str(
        "realization", "audio_sha256", d.get("audio_sha256", ""), allow_empty=pending
    )
    sample_rate = d.get("sample_rate", 48000)
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
        raise PayloadValidationError(f"`realization.sample_rate` must be positive int, got {sample_rate!r}")
    duration_sec = canonical_decimal_str(d.get("duration_sec", 0))
    if Decimal(duration_sec) < 0:
        raise PayloadValidationError(f"`realization.duration_sec` must be >= 0, got {duration_sec}")
    lead_in_sec = canonical_decimal_str(d.get("lead_in_sec", 0))
    tail_sec = canonical_decimal_str(d.get("tail_sec", 0))
    if Decimal(lead_in_sec) < 0 or Decimal(tail_sec) < 0:
        raise PayloadValidationError("`realization.lead_in_sec` and `tail_sec` must be >= 0")
    if Decimal(duration_sec) > 0 and (Decimal(lead_in_sec) + Decimal(tail_sec)) > (Decimal(duration_sec) + Decimal("0.001")):
        raise PayloadValidationError(
            f"`realization` lead_in_sec ({lead_in_sec}) + tail_sec ({tail_sec}) exceeds duration_sec ({duration_sec})"
        )
    if d.get("core_duration_sec") is not None:
        core_dur_sec = canonical_decimal_str(d["core_duration_sec"])
        if Decimal(core_dur_sec) < 0:
            raise PayloadValidationError(f"`realization.core_duration_sec` must be >= 0, got {core_dur_sec}")
    else:
        core_calc = max(Decimal("0"), Decimal(duration_sec) - Decimal(lead_in_sec) - Decimal(tail_sec))
        core_dur_sec = canonical_decimal_str(core_calc)
    section_name = _require_str("realization", "section_name", d.get("section_name", ""), allow_empty=True)
    metrics = d.get("metrics", {})
    if not isinstance(metrics, dict):
        raise PayloadValidationError("`realization.metrics` must be a dict")
    out: dict[str, Any] = {
        "audio_sha256": audio_sha256,
        "sample_rate": sample_rate,
        "duration_sec": duration_sec,
        "lead_in_sec": lead_in_sec,
        "core_duration_sec": core_dur_sec,
        "tail_sec": tail_sec,
        "section_name": section_name,
        "metrics": normalize_json_value(metrics),
    }
    if pending:
        out["pending"] = True
    return out


def _slug_channel_key(text: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in text.strip().lower())
    parts = [p for p in cleaned.split("_") if p]
    return "_".join(parts) or "main"


def _normalize_curve(payload: Any) -> dict[str, Any]:
    """Normalize an automation curve node (`points: [{beat, value, interp}]`)."""
    d = _require_dict("curve", payload)
    raw_points = d.get("points")
    if not isinstance(raw_points, list) or not raw_points:
        raise PayloadValidationError("`curve.points` must be a non-empty list of {beat, value} dicts")
    points: list[dict[str, Any]] = []
    for idx, pt in enumerate(raw_points):
        if not isinstance(pt, dict):
            raise PayloadValidationError(f"`curve.points[{idx}]` must be a dict")
        beat = canonical_decimal_str(pt.get("beat", pt.get("t", 0)))
        if Decimal(beat) < 0:
            raise PayloadValidationError(f"`curve.points[{idx}].beat` must be >= 0, got {beat}")
        val = canonical_decimal_str(pt.get("value", pt.get("v", 0)))
        interp = str(pt.get("interp", d.get("interpolation", "linear"))).strip().lower()
        if interp not in ("linear", "step"):
            raise PayloadValidationError(f"`curve.points[{idx}].interp` must be 'linear' or 'step', got {interp!r}")
        points.append({"beat": beat, "value": val, "interp": interp})
    points.sort(key=lambda p: Decimal(p["beat"]))
    return {
        "target_param": _require_str("curve", "target_param", d.get("target_param", "gain_db"), allow_empty=True),
        "unit": _require_str("curve", "unit", d.get("unit", ""), allow_empty=True),
        "points": points,
    }


def _normalize_key_changes(kind_name: str, raw: Any) -> list[dict[str, Any]]:
    """Normalize optional bar-scoped key signature modulations (`[{bar, key}]`, `SPEC-060`)."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise PayloadValidationError(f"`{kind_name}.key_changes` must be a list")
    out: list[dict[str, Any]] = []
    seen_bars: set[int] = set()
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise PayloadValidationError(f"`{kind_name}.key_changes[{idx}]` must be a dict")
        bar_val = item.get("bar")
        if isinstance(bar_val, bool) or not isinstance(bar_val, int) or bar_val < 1:
            raise PayloadValidationError(
                f"`{kind_name}.key_changes[{idx}].bar` must be int >= 1, got {bar_val!r}"
            )
        if bar_val in seen_bars:
            raise PayloadValidationError(
                f"Duplicate `{kind_name}.key_changes` entry at bar {bar_val}"
            )
        seen_bars.add(bar_val)
        k_str = _require_str(
            kind_name, f"key_changes[{idx}].key", item.get("key", ""), allow_empty=False
        ).strip()
        try:
            parse_key_signature(k_str)
        except ValueError as exc:
            raise PayloadValidationError(
                f"`{kind_name}.key_changes[{idx}].key` invalid key signature: {exc}"
            ) from exc
        out.append({"bar": bar_val, "key": k_str})
    out.sort(key=lambda e: int(e["bar"]))
    return out


_VALID_SCORE_CLEFS = frozenset({"auto", "treble", "bass", "grand", "percussion"})


def _normalize_score(payload: Any) -> dict[str, Any]:
    """Normalize a canonical multi-stave Partituuri (`score`) DAG node (`SPEC-032`)."""
    d = _require_dict("score", payload)
    name = _require_str("score", "name", d.get("name", "Score"), allow_empty=False)
    length_bars = canonical_decimal_str(d.get("length_bars", 4))
    if Decimal(length_bars) <= 0:
        raise PayloadValidationError(f"`score.length_bars` must be > 0, got {length_bars}")

    key_val = _require_str("score", "key", d.get("key", ""), allow_empty=True).strip()
    if key_val:
        try:
            parse_key_signature(key_val)
        except ValueError as exc:
            raise PayloadValidationError(f"`score.key` invalid key signature: {exc}") from exc

    raw_staves = d.get("staves", [])
    if not isinstance(raw_staves, list):
        raise PayloadValidationError("`score.staves` must be a list")
    staves: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, st in enumerate(raw_staves):
        if not isinstance(st, dict):
            raise PayloadValidationError(f"`score.staves[{idx}]` must be a dict")
        sid = _require_str(
            "score", f"staves[{idx}].staff_id", st.get("staff_id", f"staff_{idx + 1}"), allow_empty=False
        ).strip()
        if sid in seen_ids:
            raise PayloadValidationError(f"Duplicate `score.staves` staff_id `{sid}`")
        seen_ids.add(sid)
        phrase_id = _require_str(
            "score", f"staves[{idx}].phrase_id", st.get("phrase_id", ""), allow_empty=False
        ).strip()
        voice_id = _require_str(
            "score", f"staves[{idx}].voice_id", st.get("voice_id", ""), allow_empty=True
        ).strip()
        clef = str(st.get("clef", "auto") or "auto").strip().lower()
        if clef not in _VALID_SCORE_CLEFS:
            raise PayloadValidationError(
                f"`score.staves[{idx}].clef` must be one of {sorted(_VALID_SCORE_CLEFS)}, got {clef!r}"
            )
        label = _require_str("score", f"staves[{idx}].label", st.get("label", ""), allow_empty=True)
        channel = _require_str("score", f"staves[{idx}].channel", st.get("channel", ""), allow_empty=True).strip()
        mute = st.get("mute", False)
        solo = st.get("solo", False)
        if not isinstance(mute, bool) or not isinstance(solo, bool):
            raise PayloadValidationError(f"`score.staves[{idx}].mute` and `solo` must be booleans")
        entry: dict[str, Any] = {
            "staff_id": sid,
            "label": label,
            "phrase_id": phrase_id,
            "voice_id": voice_id,
            "clef": clef,
            "channel": channel,
            "mute": mute,
            "solo": solo,
        }
        staves.append(entry)

    out: dict[str, Any] = {
        "name": name,
        "length_bars": length_bars,
        "key": key_val,
        "staves": staves,
    }
    if d.get("time_sig") is not None and str(d["time_sig"]).strip():
        ts = canonical_time_sig(d["time_sig"])
        if ts != "4/4":
            out["time_sig"] = ts
    key_changes = _normalize_key_changes("score", d.get("key_changes"))
    if key_changes:
        out["key_changes"] = key_changes
    return out


def _normalize_track(payload: Any) -> dict[str, Any]:
    d = _require_dict("track", payload)
    name = _require_str("track", "name", d.get("name", ""), allow_empty=False)
    length_bars = canonical_decimal_str(d.get("length_bars", 8))
    if Decimal(length_bars) <= 0:
        raise PayloadValidationError(f"`track.length_bars` must be > 0, got {length_bars}")

    raw_lanes = d.get("lanes", [])
    if not isinstance(raw_lanes, list):
        raise PayloadValidationError("`track.lanes` must be a list")
    lanes: list[dict[str, Any]] = []
    lane_defaults: dict[str, str] = {}
    for idx, ln in enumerate(raw_lanes):
        if not isinstance(ln, dict):
            raise PayloadValidationError(f"`track.lanes[{idx}]` must be a dict")
        lid = _require_str("track", f"lanes[{idx}].lane_id", ln.get("lane_id", f"lane_{idx + 1}"), allow_empty=False)
        lbl = _require_str("track", f"lanes[{idx}].label", ln.get("label", f"Lane {idx + 1}"), allow_empty=True)
        def_ch = _require_str("track", f"lanes[{idx}].default_channel", ln.get("default_channel", ""), allow_empty=True).strip()
        lane_defaults[lid] = def_ch
        lane_entry: dict[str, Any] = {"lane_id": lid, "label": lbl, "default_channel": def_ch}
        raw_dvid = ln.get("default_voice_id")
        if raw_dvid is not None and str(raw_dvid).strip():
            lane_entry["default_voice_id"] = _require_str(
                "track", f"lanes[{idx}].default_voice_id", raw_dvid, allow_empty=False
            ).strip()
        if bool(ln.get("mute", False)):
            lane_entry["mute"] = True
        if bool(ln.get("solo", False)):
            lane_entry["solo"] = True
        raw_role = ln.get("role")
        if raw_role is not None and str(raw_role).strip():
            role_s = _require_str("track", f"lanes[{idx}].role", raw_role, allow_empty=False).strip().lower()
            if role_s != "chords":
                raise PayloadValidationError(
                    f"`track.lanes[{idx}].role` must be 'chords', got `{role_s}`"
                )
            lane_entry["role"] = role_s
        if bool(ln.get("collapsed", False)):
            lane_entry["collapsed"] = True
        if bool(ln.get("audition", False)):
            lane_entry["audition"] = True
        lanes.append(lane_entry)

    raw_clips = d.get("clips", [])
    if not isinstance(raw_clips, list):
        raise PayloadValidationError("`track.clips` must be a list")
    clips: list[dict[str, Any]] = []
    for idx, clip in enumerate(raw_clips):
        if not isinstance(clip, dict):
            raise PayloadValidationError(f"`track.clips[{idx}]` must be a dict")
        clip_id = _require_str("track", f"clips[{idx}].clip_id", clip.get("clip_id", f"clip_{idx + 1}"), allow_empty=False)
        src_id = _require_str(
            "track",
            f"clips[{idx}].source_node_id",
            clip.get("source_node_id") or clip.get("realization_id", ""),
            allow_empty=False,
        )
        start_beat = canonical_decimal_str(clip.get("start_beat", 0))
        if Decimal(start_beat) < 0:
            raise PayloadValidationError(f"`track.clips[{idx}].start_beat` must be >= 0, got {start_beat}")
        gain_db = canonical_decimal_str(clip.get("gain_db", 0))
        trim_start = canonical_decimal_str(clip.get("trim_start_sec", 0))
        if Decimal(trim_start) < 0:
            raise PayloadValidationError(f"`track.clips[{idx}].trim_start_sec` must be >= 0, got {trim_start}")
        lane_id = _require_str("track", f"clips[{idx}].lane_id", clip.get("lane_id", lanes[0]["lane_id"] if lanes else "lane_1"), allow_empty=True)
        channel = _require_str("track", f"clips[{idx}].channel", clip.get("channel", lane_defaults.get(lane_id, "")), allow_empty=True).strip()
        entry: dict[str, Any] = {
            "clip_id": clip_id,
            "source_node_id": src_id,
            "realization_id": src_id,  # backward-compatible alias
            "lane_id": lane_id,
            "channel": channel,
            "start_beat": start_beat,
            "gain_db": gain_db,
            "trim_start_sec": trim_start,
            "label": _require_str("track", f"clips[{idx}].label", clip.get("label", ""), allow_empty=True),
        }
        if clip.get("trim_end_sec") is not None:
            trim_end = canonical_decimal_str(clip["trim_end_sec"])
            if Decimal(trim_end) <= Decimal(trim_start):
                raise PayloadValidationError(
                    f"`track.clips[{idx}].trim_end_sec` ({trim_end}) must be > trim_start_sec ({trim_start})"
                )
            entry["trim_end_sec"] = trim_end
        for fk in ("fade_in_sec", "fade_out_sec"):
            if clip.get(fk) is not None:
                fv = canonical_decimal_str(clip[fk])
                if Decimal(fv) < 0:
                    raise PayloadValidationError(f"`track.clips[{idx}].{fk}` must be >= 0, got {fv}")
                entry[fk] = fv
        if clip.get("offset_beats") is not None:
            ob = canonical_decimal_str(clip["offset_beats"])
            ob_d = Decimal(ob)
            if ob_d < Decimal("-4") or ob_d > Decimal("4"):
                raise PayloadValidationError(f"`track.clips[{idx}].offset_beats` must be in [-4, 4], got {ob}")
            if ob_d != 0:
                entry["offset_beats"] = ob
        raw_vid = clip.get("voice_node_id")
        if raw_vid is not None and str(raw_vid).strip():
            entry["voice_node_id"] = _require_str("track", f"clips[{idx}].voice_node_id", raw_vid, allow_empty=False).strip()
        clips.append(entry)

    # Automation curves with strict non-overlapping validation per `(channel, param)` (TM-1)
    raw_autos = d.get("automations", [])
    if not isinstance(raw_autos, list):
        raise PayloadValidationError("`track.automations` must be a list")
    automations: list[dict[str, Any]] = []
    intervals_by_target: dict[tuple[str, str], list[tuple[Decimal, Decimal, str]]] = {}
    for idx, auto in enumerate(raw_autos):
        if not isinstance(auto, dict):
            raise PayloadValidationError(f"`track.automations[{idx}]` must be a dict")
        auto_id = _require_str("track", f"automations[{idx}].auto_id", auto.get("auto_id", f"auto_{idx + 1}"), allow_empty=False)
        curve_id = _require_str("track", f"automations[{idx}].curve_node_id", auto.get("curve_node_id", ""), allow_empty=False)
        lane_id = _require_str("track", f"automations[{idx}].lane_id", auto.get("lane_id", lanes[0]["lane_id"] if lanes else "lane_1"), allow_empty=True)
        channel = _require_str("track", f"automations[{idx}].channel", auto.get("channel", lane_defaults.get(lane_id, "master")), allow_empty=False).strip()
        param = _require_str("track", f"automations[{idx}].param", auto.get("param", "gain_db"), allow_empty=False).strip()
        start_beat = canonical_decimal_str(auto.get("start_beat", 0))
        dur_beats = canonical_decimal_str(auto.get("duration_beats", 4))
        s_dec, d_dec = Decimal(start_beat), Decimal(dur_beats)
        if s_dec < 0:
            raise PayloadValidationError(f"`track.automations[{idx}].start_beat` must be >= 0")
        if d_dec <= 0:
            raise PayloadValidationError(f"`track.automations[{idx}].duration_beats` must be > 0")
        e_dec = s_dec + d_dec

        target_key = (channel.lower(), param.lower())
        for prev_s, prev_e, prev_id in intervals_by_target.get(target_key, ()):
            if s_dec < prev_e and prev_s < e_dec:
                raise OverlappingAutomationError(
                    f"Overlapping automation curves on `{channel}.{param}`: `{auto_id}` [{s_dec}, {e_dec}) "
                    f"conflicts with `{prev_id}` [{prev_s}, {prev_e})."
                )
        intervals_by_target.setdefault(target_key, []).append((s_dec, e_dec, auto_id))

        automations.append(
            {
                "auto_id": auto_id,
                "curve_node_id": curve_id,
                "lane_id": lane_id,
                "channel": channel,
                "param": param,
                "start_beat": start_beat,
                "duration_beats": dur_beats,
                "label": _require_str("track", f"automations[{idx}].label", auto.get("label", ""), allow_empty=True),
            }
        )

    out: dict[str, Any] = {
        "name": name,
        "length_bars": length_bars,
        "clips": clips,
    }
    if lanes:
        out["lanes"] = lanes
    if automations:
        out["automations"] = automations
    if d.get("time_sig") is not None and str(d["time_sig"]).strip():
        ts = canonical_time_sig(d["time_sig"])
        if ts != "4/4":
            out["time_sig"] = ts
    raw_mc = d.get("meter_changes")
    if raw_mc is not None:
        if not isinstance(raw_mc, list):
            raise PayloadValidationError("`track.meter_changes` must be a list of {bar, time_sig} dicts")
        mc_by_bar: dict[int, str] = {}
        for idx, mc in enumerate(raw_mc):
            if not isinstance(mc, dict):
                raise PayloadValidationError(f"`track.meter_changes[{idx}]` must be a dict")
            b = mc.get("bar")
            if isinstance(b, bool) or not isinstance(b, int) or b < 1:
                raise PayloadValidationError(f"`track.meter_changes[{idx}].bar` must be int >= 1, got {b!r}")
            ts = canonical_time_sig(mc.get("time_sig", "4/4"))
            if b == 1:
                if ts != "4/4":
                    out["time_sig"] = ts
                else:
                    out.pop("time_sig", None)
            else:
                mc_by_bar[b] = ts
        if mc_by_bar:
            out["meter_changes"] = [{"bar": b, "time_sig": mc_by_bar[b]} for b in sorted(mc_by_bar.keys())]
    raw_markers = d.get("markers")
    if raw_markers is not None:
        if not isinstance(raw_markers, list):
            raise PayloadValidationError("`track.markers` must be a list of {beat, label, color?} dicts")
        markers_norm: list[dict[str, Any]] = []
        for idx, mk in enumerate(raw_markers):
            if not isinstance(mk, dict):
                raise PayloadValidationError(f"`track.markers[{idx}]` must be a dict")
            beat_s = canonical_decimal_str(mk.get("beat", 0))
            if Decimal(beat_s) < 0:
                raise PayloadValidationError(f"`track.markers[{idx}].beat` must be >= 0, got {beat_s}")
            lbl = _require_str("track", f"markers[{idx}].label", mk.get("label", ""), allow_empty=False).strip()
            item: dict[str, Any] = {"beat": beat_s, "label": lbl}
            col = str(mk.get("color") or "").strip()
            if col:
                item["color"] = col
            markers_norm.append(item)
        if markers_norm:
            markers_norm.sort(key=lambda m: (Decimal(m["beat"]), m["label"]))
            out["markers"] = markers_norm
    return out


def _normalize_mix_channel(payload: Any) -> dict[str, Any]:
    d = _require_dict("mix_channel", payload)
    name = _require_str("mix_channel", "name", d.get("name", ""), allow_empty=False)
    gain_db = canonical_decimal_str(d.get("gain_db", 0))
    pan = canonical_decimal_str(d.get("pan", 0))
    if not (Decimal("-1") <= Decimal(pan) <= Decimal("1")):
        raise PayloadValidationError(f"`mix_channel.pan` must be in [-1, 1], got {pan}")
    mute = d.get("mute", False)
    solo = d.get("solo", False)
    if not isinstance(mute, bool) or not isinstance(solo, bool):
        raise PayloadValidationError("`mix_channel.mute` and `solo` must be booleans")
    fx = d.get("fx", [])
    if not isinstance(fx, list) or not all(isinstance(x, dict) for x in fx):
        raise PayloadValidationError("`mix_channel.fx` must be a list of dicts")
    sends = _normalize_sends_field(d.get("sends", []), kind_name="mix_channel")
    placements = d.get("placements", [])
    if not isinstance(placements, list) or not all(isinstance(p, dict) for p in placements):
        raise PayloadValidationError("`mix_channel.placements` must be a list of dicts")
    out: dict[str, Any] = {
        "name": name,
        "channel_key": _slug_channel_key(str(d.get("channel_key") or name)),
        "gain_db": gain_db,
        "pan": pan,
        "mute": mute,
        "solo": solo,
        "fx": normalize_json_value(fx),
        "sends": sends,
        "placements": normalize_json_value(placements),
    }
    for ref_key in ("source_node_id", "gain_node_id", "pan_node_id", "fx_chain_node_id"):
        if d.get(ref_key) is not None and str(d[ref_key]).strip():
            out[ref_key] = _require_str("mix_channel", ref_key, d[ref_key], allow_empty=False)
    return out


def _normalize_mix_board(payload: Any) -> dict[str, Any]:
    """Composite channel node: sums a list of child channels/boards and IS itself a Channel."""
    d = _require_dict("mix_board", payload)
    name = _require_str("mix_board", "name", d.get("name", "Mixer"), allow_empty=False)
    channel_ids = d.get("channel_ids", [])
    if not isinstance(channel_ids, list) or not all(isinstance(c, str) and c.strip() for c in channel_ids):
        raise PayloadValidationError("`mix_board.channel_ids` must be a list of non-empty node ID strings")
    gain_db = canonical_decimal_str(d.get("gain_db", 0))
    pan = canonical_decimal_str(d.get("pan", 0))
    if not (Decimal("-1") <= Decimal(pan) <= Decimal("1")):
        raise PayloadValidationError(f"`mix_board.pan` must be in [-1, 1], got {pan}")
    mute = d.get("mute", False)
    solo = d.get("solo", False)
    if not isinstance(mute, bool) or not isinstance(solo, bool):
        raise PayloadValidationError("`mix_board.mute` and `solo` must be booleans")
    target_lufs = canonical_decimal_str(d.get("target_lufs", -14))
    sends = _normalize_sends_field(d.get("sends", []), kind_name="mix_board")
    out: dict[str, Any] = {
        "name": name,
        "channel_ids": list(channel_ids),
        "gain_db": gain_db,
        "pan": pan,
        "mute": mute,
        "solo": solo,
        "target_lufs": target_lufs,
        "sends": sends,
    }
    for ref_key in ("gain_node_id", "pan_node_id", "target_lufs_node_id", "fx_chain_node_id"):
        if d.get(ref_key) is not None and str(d[ref_key]).strip():
            out[ref_key] = _require_str("mix_board", ref_key, d[ref_key], allow_empty=False)
    raw_muted = d.get("muted_channel_ids")
    if raw_muted is not None:
        if not isinstance(raw_muted, list) or not all(isinstance(c, str) and c.strip() for c in raw_muted):
            raise PayloadValidationError("`mix_board.muted_channel_ids` must be a list of non-empty node ID strings")
        dedup_muted: list[str] = []
        for cid in raw_muted:
            s_cid = cid.strip()
            if s_cid not in dedup_muted:
                dedup_muted.append(s_cid)
        if dedup_muted:
            out["muted_channel_ids"] = dedup_muted
    return out


def extract_structural_refs(kind: str, payload: dict[str, Any]) -> tuple[str, ...]:
    """Return ordered unique node IDs structurally referenced by an editable node's payload."""
    refs: list[str] = []

    def _add(val: Any) -> None:
        if isinstance(val, str) and val.strip() and val not in refs:
            refs.append(val)

    if kind == "phrase":
        _add(payload.get("lyrics_node_id"))
        for auto in payload.get("automations") or ():
            if isinstance(auto, dict):
                _add(auto.get("curve_node_id"))
    elif kind == "voice":
        _add(payload.get("caption_node_id"))
        _add(payload.get("timbre_ref_node_id"))
    elif kind == "fx_chain":
        for mod in payload.get("modules") or ():
            if isinstance(mod, dict):
                _add(mod.get("sidechain_node_id"))
                extra_in = mod.get("inputs")
                if isinstance(extra_in, dict):
                    for v in extra_in.values():
                        _add(v)
    elif kind == "score":
        for st in payload.get("staves") or ():
            if isinstance(st, dict):
                _add(st.get("phrase_id"))
                _add(st.get("voice_id"))
    elif kind == "track":
        for ln in payload.get("lanes") or ():
            if isinstance(ln, dict):
                _add(ln.get("default_voice_id"))
        for clip in payload.get("clips") or ():
            if isinstance(clip, dict):
                _add(clip.get("source_node_id") or clip.get("realization_id"))
                _add(clip.get("voice_node_id"))
        for auto in payload.get("automations") or ():
            if isinstance(auto, dict):
                _add(auto.get("curve_node_id"))
    elif kind == "mix_channel":
        for key in ("source_node_id", "gain_node_id", "pan_node_id", "fx_chain_node_id"):
            _add(payload.get(key))
        sends = payload.get("sends")
        if isinstance(sends, list):
            for s in sends:
                if isinstance(s, dict):
                    _add(s.get("target_channel_id"))
                    _add(s.get("level_node_id"))
    elif kind == "mix_board":
        for cid in payload.get("channel_ids") or ():
            _add(cid)
        for cid in payload.get("muted_channel_ids") or ():
            _add(cid)
        for key in ("gain_node_id", "pan_node_id", "target_lufs_node_id", "fx_chain_node_id"):
            _add(payload.get(key))
        sends = payload.get("sends")
        if isinstance(sends, list):
            for s in sends:
                if isinstance(s, dict):
                    _add(s.get("target_channel_id"))
                    _add(s.get("level_node_id"))
    elif kind == "mix_chain":
        for cid in payload.get("channel_ids") or ():
            _add(cid)
    return tuple(refs)


def rewrite_structural_refs(
    kind: str, payload: dict[str, Any], old_id: str, new_id: str
) -> tuple[dict[str, Any], bool]:
    """Return a deep-copied payload with structural references to `old_id` rewritten to `new_id`."""
    out = deepcopy(payload)
    changed = False

    def _rw_field(container: dict[str, Any], key: str) -> None:
        nonlocal changed
        if container.get(key) == old_id:
            container[key] = new_id
            changed = True

    if kind == "phrase":
        _rw_field(out, "lyrics_node_id")
        for auto in out.get("automations") or ():
            if isinstance(auto, dict):
                _rw_field(auto, "curve_node_id")
    elif kind == "voice":
        _rw_field(out, "caption_node_id")
        _rw_field(out, "timbre_ref_node_id")
    elif kind == "fx_chain":
        for mod in out.get("modules") or ():
            if isinstance(mod, dict):
                _rw_field(mod, "sidechain_node_id")
                extra_in = mod.get("inputs")
                if isinstance(extra_in, dict):
                    for k, v in list(extra_in.items()):
                        if v == old_id:
                            extra_in[k] = new_id
                            changed = True
    elif kind == "score":
        for st in out.get("staves") or ():
            if isinstance(st, dict):
                _rw_field(st, "phrase_id")
                _rw_field(st, "voice_id")
    elif kind == "track":
        for ln in out.get("lanes") or ():
            if isinstance(ln, dict):
                _rw_field(ln, "default_voice_id")
        for clip in out.get("clips") or ():
            if isinstance(clip, dict):
                _rw_field(clip, "source_node_id")
                _rw_field(clip, "realization_id")
                _rw_field(clip, "voice_node_id")
        for auto in out.get("automations") or ():
            if isinstance(auto, dict):
                _rw_field(auto, "curve_node_id")
    elif kind == "mix_channel":
        for key in ("source_node_id", "gain_node_id", "pan_node_id", "fx_chain_node_id"):
            _rw_field(out, key)
        sends = out.get("sends")
        if isinstance(sends, list):
            for s in sends:
                if isinstance(s, dict):
                    _rw_field(s, "target_channel_id")
                    _rw_field(s, "level_node_id")
    elif kind == "mix_board":
        ch_ids = out.get("channel_ids")
        if isinstance(ch_ids, list):
            for i, cid in enumerate(ch_ids):
                if cid == old_id:
                    ch_ids[i] = new_id
                    changed = True
        muted_ids = out.get("muted_channel_ids")
        if isinstance(muted_ids, list):
            for i, cid in enumerate(muted_ids):
                if cid == old_id:
                    muted_ids[i] = new_id
                    changed = True
        for key in ("gain_node_id", "pan_node_id", "target_lufs_node_id", "fx_chain_node_id"):
            _rw_field(out, key)
        sends = out.get("sends")
        if isinstance(sends, list):
            for s in sends:
                if isinstance(s, dict):
                    _rw_field(s, "target_channel_id")
                    _rw_field(s, "level_node_id")
    elif kind == "mix_chain":
        ch_ids = out.get("channel_ids")
        if isinstance(ch_ids, list):
            for i, cid in enumerate(ch_ids):
                if cid == old_id:
                    ch_ids[i] = new_id
                    changed = True
    return out, changed


def _normalize_mix_chain(payload: Any) -> dict[str, Any]:
    d = _require_dict("mix_chain", payload)
    name = _require_str("mix_chain", "name", d.get("name", "Master"), allow_empty=False)
    master_gain_db = canonical_decimal_str(d.get("master_gain_db", 0))
    target_lufs = canonical_decimal_str(d.get("target_lufs", -14))
    channel_ids = d.get("channel_ids", [])
    if not isinstance(channel_ids, list) or not all(isinstance(c, str) for c in channel_ids):
        raise PayloadValidationError("`mix_chain.channel_ids` must be a list of node ID strings")
    master_fx = d.get("master_fx", [])
    if not isinstance(master_fx, list) or not all(isinstance(x, dict) for x in master_fx):
        raise PayloadValidationError("`mix_chain.master_fx` must be a list of dicts")
    return {
        "name": name,
        "master_gain_db": master_gain_db,
        "target_lufs": target_lufs,
        "channel_ids": list(channel_ids),
        "master_fx": normalize_json_value(master_fx),
    }


class NodeKindRegistry:
    """Extensible registry mapping node kind names to schema normalizers/validators."""

    def __init__(self) -> None:
        self._specs: dict[str, KindSpec] = {}

    def register(self, spec: KindSpec, *, overwrite: bool = False) -> None:
        name = spec.name.strip()
        if not name:
            raise ValueError("Node kind name must not be empty")
        if name in self._specs and not overwrite:
            raise ValueError(f"Node kind `{name}` is already registered")
        self._specs[name] = spec

    def has(self, kind: str) -> bool:
        return kind in self._specs

    def list_kinds(self) -> tuple[str, ...]:
        return tuple(sorted(self._specs.keys()))

    def validate_and_normalize(self, kind: str, payload: Any) -> dict[str, Any]:
        spec = self._specs.get(kind)
        if spec is None:
            raise UnknownNodeKindError(f"Unknown node kind `{kind}` (registered: {', '.join(self.list_kinds())})")
        normalized = spec.normalizer(payload)
        if not isinstance(normalized, dict):
            raise PayloadValidationError(f"Normalizer for `{kind}` must return a dict")
        return deepcopy(normalized)


def default_kind_registry() -> NodeKindRegistry:
    """Create a fresh registry preloaded with Super Studio's built-in primitive and domain kinds."""
    reg = NodeKindRegistry()
    reg.register(KindSpec("text", _normalize_text, "Reusable text value (lyrics, prompt, caption, title)"))
    reg.register(KindSpec("decimal", _normalize_decimal, "Exact canonical Decimal parameter (BPM, gain, scale)"))
    reg.register(KindSpec("curve", _normalize_curve, "Time-domain automation curve (beat -> value)"))
    reg.register(KindSpec("song_map", _normalize_song_map, "Tempo, key, time signature, and ordered song sections"))
    reg.register(KindSpec("phrase", _normalize_phrase, "Reusable melody notes + syllable-aligned lyrics"))
    reg.register(KindSpec("score", _normalize_score, "Multi-stave Partituuri binding phrases to voices & clefs"))
    reg.register(KindSpec("voice", _normalize_voice, "Reusable vocal or instrument synthesis profile"))
    reg.register(KindSpec("realization", _normalize_realization, "Derived rendered audio clip with lead-in & tail"))
    reg.register(KindSpec("fx_chain", _normalize_fx_chain, "Modular ordered audio FX processing chain"))
    reg.register(KindSpec("track", _normalize_track, "Timeline arrangement placing audio realizations at beat positions"))
    reg.register(KindSpec("mix_channel", _normalize_mix_channel, "Channel strip referencing audio, FX, params & sends"))
    reg.register(KindSpec("mix_board", _normalize_mix_board, "Composite mixer channel summing child channels & submixes"))
    reg.register(KindSpec("mix_chain", _normalize_mix_chain, "Legacy master mix bus and channel ordering"))
    return reg
