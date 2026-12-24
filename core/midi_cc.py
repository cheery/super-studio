"""Pure stdlib MIDI CC / Pitch Bend mapping, curve simplification & automation splice (`SPEC-054` / `WRK-057`).

Zero external dependencies (`G06-core-boundary` clean).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

VALID_MIDI_SOURCE_KINDS = frozenset({"cc", "pitch_bend", "aftertouch"})
VALID_MIDI_TARGET_KINDS = frozenset(
    {"voice_knob", "fx_param", "mixer_gain", "mixer_pan", "mixer_master_gain"}
)

# Common GM / DAW CC friendly names for concise UI labels
MIDI_CC_NAMES: dict[int, str] = {
    1: "Mod",
    2: "Breath",
    7: "Vol",
    10: "Pan",
    11: "Expr",
    64: "Sustain",
    71: "Reso",
    72: "Rel",
    73: "Atk",
    74: "Filter",
    91: "Reverb",
    93: "Chorus",
}


def normalize_midi_value(kind: str, raw_value: int) -> float:
    """Normalize a raw MIDI value (`cc`/`aftertouch` 0..127, `pitch_bend` -8192..8191) to `[0.0, 1.0]`."""
    k = str(kind).strip().lower()
    if k == "pitch_bend":
        v = max(-8192, min(8191, int(raw_value)))
        return (v + 8192) / 16383.0
    v = max(0, min(127, int(raw_value)))
    return v / 127.0


def pitch_bend_to_semitones(raw_value: int, *, bend_range: float = 2.0) -> float:
    """Convert signed 14-bit MIDI pitch bend (`-8192..8191`) into semitones (`±bend_range`)."""
    v = max(-8192, min(8191, int(raw_value)))
    if v >= 0:
        return (v / 8191.0) * float(bend_range)
    return (v / 8192.0) * float(bend_range)


def map_midi_to_param(
    norm: float,
    min_val: float,
    max_val: float,
    *,
    step: float = 0.0,
    invert: bool = False,
) -> float:
    """Map normalized `[0, 1]` MIDI control value into `[min_val, max_val]` with optional step quantization."""
    t = max(0.0, min(1.0, float(norm)))
    if invert:
        t = 1.0 - t
    lo = float(min_val)
    hi = float(max_val)
    if hi < lo:
        lo, hi = hi, lo
    val = lo + t * (hi - lo)
    st = float(step)
    if st > 1e-9:
        val = round(val / st) * st
    val = max(lo, min(hi, val))
    return round(val, 4)


def parse_midi_source_token(token: str) -> tuple[str, int]:
    """Parse a CLI/UI MIDI source token (`'74'`, `'cc74'`, `'pb'`, `'pitch_bend'`, `'at'`, `'aftertouch'`)."""
    s = str(token or "").strip().lower()
    if s in ("pb", "pitch", "pitchbend", "pitch_bend", "bend"):
        return "pitch_bend", -1
    if s in ("at", "aftertouch", "pressure", "chanpress"):
        return "aftertouch", -2
    if s.startswith("cc"):
        s = s[2:].lstrip(":_- ")
    cc_num = int(s)
    if cc_num < 0 or cc_num > 127:
        raise ValueError(f"MIDI CC number must be in 0..127, got {cc_num}")
    return "cc", cc_num


def format_midi_source(source_kind: str, cc: int, channel: int = -1, *, short: bool = False) -> str:
    """Human-readable label for a MIDI CC / Pitch Bend / Aftertouch source."""
    sk = str(source_kind).strip().lower()
    if sk == "pitch_bend":
        base = "PB" if short else "Pitch Bend"
    elif sk == "aftertouch":
        base = "AT" if short else "Aftertouch"
    else:
        cname = MIDI_CC_NAMES.get(int(cc), "")
        base = f"CC{int(cc)}" if (short or not cname) else f"CC{int(cc)} {cname}"
    if int(channel) >= 0:
        return f"{base}·ch{int(channel) + 1}"
    return base


@dataclass(frozen=True)
class MidiCCBinding:
    """One persistent mapping from a MIDI CC / Pitch Bend / Aftertouch source to a Super Studio parameter."""

    binding_id: str
    source_kind: str  # "cc" | "pitch_bend" | "aftertouch"
    cc: int           # 0..127 for cc, -1 for pitch_bend, -2 for aftertouch
    channel: int      # -1 (Omni) or 0..15
    target_kind: str  # "voice_knob" | "fx_param" | "mixer_gain" | "mixer_pan" | "mixer_master_gain"
    node_id: str
    param: str
    min_val: float = 0.0
    max_val: float = 1.0
    step: float = 0.0
    invert: bool = False
    label: str = ""

    def matches_event(self, kind: str, cc: int, channel: int) -> bool:
        if self.source_kind != kind:
            return False
        if kind == "cc" and int(self.cc) != int(cc):
            return False
        if self.channel >= 0 and int(self.channel) != int(channel):
            return False
        return True

    def map_raw(self, raw_value: int) -> float:
        norm = normalize_midi_value(self.source_kind, raw_value)
        return map_midi_to_param(norm, self.min_val, self.max_val, step=self.step, invert=self.invert)

    def source_label(self, *, short: bool = False) -> str:
        return format_midi_source(self.source_kind, self.cc, self.channel, short=short)

    def to_dict(self) -> dict[str, Any]:
        return {
            "binding_id": self.binding_id,
            "source_kind": self.source_kind,
            "cc": int(self.cc),
            "channel": int(self.channel),
            "target_kind": self.target_kind,
            "node_id": self.node_id,
            "param": self.param,
            "min_val": float(self.min_val),
            "max_val": float(self.max_val),
            "step": float(self.step),
            "invert": bool(self.invert),
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "MidiCCBinding":
        sk = str(raw.get("source_kind", "cc")).strip().lower()
        if sk not in VALID_MIDI_SOURCE_KINDS:
            raise ValueError(f"Unsupported MIDI source_kind `{sk}`")
        tk = str(raw.get("target_kind", "")).strip().lower()
        if tk not in VALID_MIDI_TARGET_KINDS:
            raise ValueError(f"Unsupported MIDI target_kind `{tk}`")
        cc = int(raw.get("cc", -1 if sk == "pitch_bend" else (-2 if sk == "aftertouch" else 1)))
        if sk == "cc":
            cc = max(0, min(127, cc))
        ch = int(raw.get("channel", -1))
        if ch < -1 or ch > 15:
            ch = -1
        nid = str(raw.get("node_id") or "").strip()
        prm = str(raw.get("param") or "").strip()
        if not nid or not prm:
            raise ValueError("MIDI binding requires non-empty `node_id` and `param`")
        bid = str(raw.get("binding_id") or f"cc_{sk}_{cc}_{nid}_{prm}").strip()
        return cls(
            binding_id=bid,
            source_kind=sk,
            cc=cc,
            channel=ch,
            target_kind=tk,
            node_id=nid,
            param=prm,
            min_val=float(raw.get("min_val", 0.0)),
            max_val=float(raw.get("max_val", 1.0)),
            step=max(0.0, float(raw.get("step", 0.0))),
            invert=bool(raw.get("invert", False)),
            label=str(raw.get("label") or ""),
        )


def load_midi_bindings_file(path: Path) -> list[MidiCCBinding]:
    """Fail-safe loader for `<project_dir>/midi_bindings.json` (corrupt/missing files return `[]`)."""
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    items = raw.get("bindings") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    out: list[MidiCCBinding] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        try:
            out.append(MidiCCBinding.from_dict(item))
        except Exception:
            continue
    return out


def save_midi_bindings_file(path: Path, bindings: Sequence[MidiCCBinding]) -> None:
    """Atomically write `<project_dir>/midi_bindings.json` (removes file cleanly when empty)."""
    if not bindings:
        try:
            if path.exists():
                path.unlink()
        except OSError:
            pass
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "bindings": [b.to_dict() for b in bindings]}
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _fmt_dec(val: float) -> str:
    s = f"{float(val):.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def simplify_cc_points(
    raw_points: Sequence[tuple[float, float]],
    *,
    min_val: float = 0.0,
    max_val: float = 1.0,
    beat_eps: float = 0.0625,
    rel_tol: float = 0.015,
    max_points: int = 96,
) -> tuple[float, float, list[dict[str, Any]]]:
    """Simplify dense hardware MIDI CC `(beat, value)` samples into canonical `curve.points`.

    Returns `(start_beat, duration_beats, points)` where `points` have local beats starting at `0`.
    Uses iterative Ramer-Douglas-Peucker simplification so linear sweeps compress to 2 points
    while preserving peaks/valleys accurately without bloating `studio.json`.
    """
    if not raw_points:
        return 0.0, 0.25, []
    ordered = sorted((max(0.0, float(b)), float(v)) for b, v in raw_points)
    # Collapse near-simultaneous events within `beat_eps`, keeping the latest value at each timestamp
    dedup: list[tuple[float, float]] = [ordered[0]]
    eps = max(1e-4, float(beat_eps))
    for b, v in ordered[1:]:
        if b - dedup[-1][0] < eps:
            dedup[-1] = (dedup[-1][0], v)
        else:
            dedup.append((b, v))

    start_beat = round(dedup[0][0], 4)
    if len(dedup) == 1:
        v0 = dedup[0][1]
        pts = [
            {"beat": "0", "value": _fmt_dec(v0), "interp": "linear"},
            {"beat": "0.25", "value": _fmt_dec(v0), "interp": "linear"},
        ]
        return start_beat, 0.25, pts

    local = [(b - start_beat, v) for b, v in dedup]
    duration = max(0.25, round(local[-1][0], 4))
    span = max(1e-6, abs(float(max_val) - float(min_val)))
    tol = max(1e-5, float(rel_tol) * span)

    def _rdp(pts: list[tuple[float, float]], eps_val: float) -> list[tuple[float, float]]:
        n = len(pts)
        if n <= 2:
            return pts
        keep = [False] * n
        keep[0] = True
        keep[-1] = True
        stack: list[tuple[int, int]] = [(0, n - 1)]
        while stack:
            i0, i1 = stack.pop()
            if i1 <= i0 + 1:
                continue
            x0, y0 = pts[i0]
            x1, y1 = pts[i1]
            dx = max(1e-9, x1 - x0)
            best_idx = -1
            best_err = -1.0
            for i in range(i0 + 1, i1):
                xi, yi = pts[i]
                # Vertical interpolation error directly matches piecewise-linear automation accuracy!
                frac = (xi - x0) / dx
                y_interp = y0 + frac * (y1 - y0)
                err = abs(yi - y_interp)
                if err > best_err:
                    best_err = err
                    best_idx = i
            if best_idx > i0 and best_err > eps_val:
                keep[best_idx] = True
                stack.append((i0, best_idx))
                stack.append((best_idx, i1))
        return [pt for pt, k in zip(pts, keep) if k]

    simplified = _rdp(local, tol)
    cur_tol = tol
    while len(simplified) > max(2, int(max_points)) and cur_tol < span * 0.5:
        cur_tol *= 1.5
        simplified = _rdp(local, cur_tol)
    if len(simplified) > max(2, int(max_points)):
        # Uniform safety decimation preserving endpoints
        cap = max(2, int(max_points))
        idxs = [int(round(i * (len(simplified) - 1) / (cap - 1))) for i in range(cap)]
        simplified = [simplified[i] for i in sorted(set(idxs))]

    out_pts = [
        {"beat": _fmt_dec(max(0.0, b)), "value": _fmt_dec(v), "interp": "linear"}
        for b, v in simplified
    ]
    return start_beat, duration, out_pts


def splice_track_automation(
    automations: Sequence[Mapping[str, Any]],
    new_auto: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Insert `new_auto` into `track.automations` without violating `TM-1` non-overlapping intervals.

    Any existing automation on the exact same `(channel, param)` overlapping `[new_s, new_e)` is
    cleanly trimmed or removed so overdubbing hardware CC curves always validates.
    """
    tgt_ch = str(new_auto.get("channel") or "master").strip().lower()
    tgt_pr = str(new_auto.get("param") or "gain_db").strip().lower()
    new_s = Decimal(str(new_auto.get("start_beat", 0)))
    new_d = Decimal(str(new_auto.get("duration_beats", 1)))
    new_e = new_s + new_d

    out: list[dict[str, Any]] = []
    for raw in automations:
        au = dict(raw)
        ch = str(au.get("channel") or "master").strip().lower()
        pr = str(au.get("param") or "gain_db").strip().lower()
        if ch != tgt_ch or pr != tgt_pr:
            out.append(au)
            continue
        old_s = Decimal(str(au.get("start_beat", 0)))
        old_d = Decimal(str(au.get("duration_beats", 1)))
        old_e = old_s + old_d
        # Strictly non-overlapping -> keep intact
        if old_e <= new_s or old_s >= new_e:
            out.append(au)
            continue
        # Fully covered by new segment -> drop
        if old_s >= new_s and old_e <= new_e:
            continue
        # Left remnant survives (`old_s < new_s`) -> trim its duration to end at `new_s`
        if old_s < new_s:
            rem_d = new_s - old_s
            if rem_d >= Decimal("0.0625"):
                left_au = dict(au)
                left_au["duration_beats"] = _fmt_dec(float(rem_d))
                out.append(left_au)
        # Right remnant survives (`old_e > new_e`) -> shift start to `new_e`
        if old_e > new_e and old_s >= new_s:
            rem_d = old_e - new_e
            if rem_d >= Decimal("0.0625"):
                right_au = dict(au)
                right_au["start_beat"] = _fmt_dec(float(new_e))
                right_au["duration_beats"] = _fmt_dec(float(rem_d))
                out.append(right_au)

    out.append(dict(new_auto))
    out.sort(key=lambda a: (Decimal(str(a.get("start_beat", 0))), str(a.get("auto_id", ""))))
    return out


def splice_phrase_automation(
    automations: Sequence[Mapping[str, Any]],
    new_auto: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Insert `new_auto` into `phrase.automations` without overlapping intervals on the same `param`."""
    tgt_pr = str(new_auto.get("param") or "").strip().lower()
    new_s = Decimal(str(new_auto.get("start_beat", 0)))
    new_d = Decimal(str(new_auto.get("duration_beats", 1)))
    new_e = new_s + new_d

    out: list[dict[str, Any]] = []
    for raw in automations:
        au = dict(raw)
        pr = str(au.get("param") or "").strip().lower()
        if pr != tgt_pr:
            out.append(au)
            continue
        old_s = Decimal(str(au.get("start_beat", 0)))
        old_d = Decimal(str(au.get("duration_beats", 1)))
        old_e = old_s + old_d
        if old_e <= new_s or old_s >= new_e:
            out.append(au)
            continue
        if old_s >= new_s and old_e <= new_e:
            continue
        if old_s < new_s:
            rem_d = new_s - old_s
            if rem_d >= Decimal("0.0625"):
                left_au = dict(au)
                left_au["duration_beats"] = _fmt_dec(float(rem_d))
                out.append(left_au)
        if old_e > new_e and old_s >= new_s:
            rem_d = old_e - new_e
            if rem_d >= Decimal("0.0625"):
                right_au = dict(au)
                right_au["start_beat"] = _fmt_dec(float(new_e))
                right_au["duration_beats"] = _fmt_dec(float(rem_d))
                out.append(right_au)

    out.append(dict(new_auto))
    out.sort(key=lambda a: (Decimal(str(a.get("start_beat", 0))), str(a.get("param", "")), str(a.get("auto_id", ""))))
    return out
