"""Pure-stdlib Microtonal Tuning & Scala `.scl` Parser (`core/tuning.py`, `WRK-074` / `SPEC-069`).

Zero third-party, NumPy, UI, or GPU imports (`G06-core-boundary` clean).
Supports:
  - Official Huygens-Fokker Scala `.scl` text parsing (cents & rational ratios, comments, arbitrary periods)
  - 11 built-in musical tuning presets (12-TET, 5-Limit Just Intonation, Pythagorean, Quarter-Comma Meantone,
    7-Limit Harmonic, 19-EDO, 24-EDO Quarter-Tone, 31-EDO, Bohlen-Pierce 3/1, Slendro 5, Pelog 7)
  - Exact `TuningTable.midi_to_hz()`, fractional MIDI interpolation, and `nearest_12tet_and_ratio()`
    for universal microtonal playback across both monophonic (`derived.f0_hz`) and polyphonic
    `voice_bank` WASM synths, Guide Synth, and Live MIDI Audition.
  - Zero `v1` golden-fixture drift: standard `12tet` at `A4=440 Hz` normalizes to `None` (omitted).
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import re
from typing import Any, Mapping

_NOTE_PC_MAP: dict[str, int] = {
    "c": 0, "c#": 1, "db": 1, "d": 2, "d#": 3, "eb": 3, "e": 4,
    "f": 5, "f#": 6, "gb": 6, "g": 7, "g#": 8, "ab": 8, "a": 9,
    "a#": 10, "bb": 10, "b": 11,
}
_PC_NAMES: tuple[str, ...] = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_NOTE_RE = re.compile(r"^([A-Ga-g])([#b]?)(-?\d+)$")


def parse_note_name_or_midi(raw: str | int) -> int:
    """Parse MIDI integer (`0..127`) or scientific note name (`C4`, `A4`, `F#3`, `Bb2`)."""
    if isinstance(raw, bool):
        raise ValueError(f"Invalid MIDI root note: {raw!r}")
    if isinstance(raw, int):
        if 0 <= raw <= 127:
            return raw
        raise ValueError(f"MIDI root note out of range 0..127: {raw}")
    s = str(raw).strip()
    if not s:
        raise ValueError("MIDI root note must not be empty")
    try:
        iv = int(s)
        if 0 <= iv <= 127:
            return iv
        raise ValueError(f"MIDI root note out of range 0..127: {iv}")
    except ValueError:
        pass
    m = _NOTE_RE.match(s)
    if not m:
        raise ValueError(f"Invalid root note {raw!r} (expected MIDI 0..127 or note like C4, A4, F#3)")
    pc = _NOTE_PC_MAP.get((m.group(1) + m.group(2)).lower())
    if pc is None:
        raise ValueError(f"Unknown pitch class in root note {raw!r}")
    octv = int(m.group(3))
    midi = (octv + 1) * 12 + pc
    if not (0 <= midi <= 127):
        raise ValueError(f"Root note {raw!r} resolves to out-of-range MIDI {midi}")
    return midi


def midi_to_note_name(midi: int) -> str:
    m = max(0, min(127, int(midi)))
    return f"{_PC_NAMES[m % 12]}{(m // 12) - 1}"


@dataclass(frozen=True)
class ScalaScale:
    """Parsed immutable Scala `.scl` scale definition."""

    name: str
    description: str
    cents: tuple[float, ...]   # length N+1: index 0 is 0.0, index N is period_cents (> 0)
    ratios: tuple[float, ...]  # length N+1: index 0 is 1.0, index N is period_ratio (> 1)

    @property
    def degree_count(self) -> int:
        return len(self.ratios) - 1

    @property
    def period_cents(self) -> float:
        return self.cents[-1]

    @property
    def period_ratio(self) -> float:
        return self.ratios[-1]


def _parse_scl_pitch_line(line: str, line_no: int) -> tuple[float, float]:
    """Parse one Scala `.scl` pitch entry line -> `(cents, ratio)`."""
    tok = line.strip().split()[0]
    if "." in tok:
        val = float(tok)
        if not math.isfinite(val):
            raise ValueError(f"Scala line {line_no}: non-finite cents value {tok!r}")
        ratio = 2.0 ** (val / 1200.0)
        return val, ratio
    if "/" in tok:
        parts = tok.split("/")
        if len(parts) != 2:
            raise ValueError(f"Scala line {line_no}: malformed ratio {tok!r}")
        num = int(parts[0])
        den = int(parts[1])
        if num <= 0 or den <= 0:
            raise ValueError(f"Scala line {line_no}: ratio numerator and denominator must be > 0, got {tok!r}")
        ratio = float(num) / float(den)
        cents = 1200.0 * math.log2(ratio)
        return cents, ratio
    iv = int(tok)
    if iv <= 0:
        raise ValueError(f"Scala line {line_no}: integer ratio must be > 0, got {tok!r}")
    ratio = float(iv)
    cents = 1200.0 * math.log2(ratio)
    return cents, ratio


def parse_scl_text(text: str, *, name: str = "") -> ScalaScale:
    """Parse a Huygens-Fokker Scala `.scl` file string into an immutable `ScalaScale`.

    Fails closed (`ValueError`) on malformed headers, zero/negative ratios, non-positive periods,
    or note counts that do not match the declared count.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Scala `.scl` content must not be empty")
    raw_lines = text.splitlines()
    data_lines: list[tuple[int, str]] = []
    for idx, raw in enumerate(raw_lines, start=1):
        stripped = raw.strip()
        if stripped.startswith("!"):
            continue
        # Keep description line even if blank once we haven't seen description yet
        if not data_lines:
            data_lines.append((idx, raw.rstrip()))
            continue
        if not stripped:
            continue
        data_lines.append((idx, stripped))

    if len(data_lines) < 2:
        raise ValueError("Scala `.scl` file must include description and note count")

    description = data_lines[0][1].strip()
    try:
        n_notes = int(data_lines[1][1].strip().split()[0])
    except Exception as exc:
        raise ValueError(f"Scala line {data_lines[1][0]}: invalid note count {data_lines[1][1]!r}") from exc

    if not (1 <= n_notes <= 128):
        raise ValueError(f"Scala note count must be in 1..128, got {n_notes}")

    pitch_lines = data_lines[2:]
    if len(pitch_lines) < n_notes:
        raise ValueError(f"Scala declares {n_notes} notes, but only {len(pitch_lines)} pitch lines found")
    if len(pitch_lines) > n_notes:
        raise ValueError(f"Scala declares {n_notes} notes, but {len(pitch_lines)} pitch lines found")

    cents_list: list[float] = [0.0]
    ratios_list: list[float] = [1.0]
    for line_no, pline in pitch_lines:
        c_val, r_val = _parse_scl_pitch_line(pline, line_no)
        cents_list.append(c_val)
        ratios_list.append(r_val)

    if cents_list[-1] <= 1e-6 or ratios_list[-1] <= 1.0 + 1e-9:
        raise ValueError(f"Scala period (final entry) must be > 1/1 (0 cents), got {cents_list[-1]:.3f} cents")

    scale_name = name.strip() or description or f"{n_notes}-tone Scala"
    return ScalaScale(
        name=scale_name,
        description=description or scale_name,
        cents=tuple(cents_list),
        ratios=tuple(ratios_list),
    )


def _edo_scl(n: int, label: str, period: str = "2/1") -> str:
    step = (1200.0 * math.log2(float(period.split("/")[0]) / float(period.split("/")[1]))) / float(n)
    lines = [f"! {label}", label, str(n)]
    for i in range(1, n):
        lines.append(f"{step * i:.6f}")
    lines.append(period)
    return "\n".join(lines) + "\n"


BUILTIN_TUNING_DEFS: dict[str, dict[str, str]] = {
    "12tet": {
        "label": "12-TET (Standard)",
        "scl": _edo_scl(12, "12-Tone Equal Temperament"),
    },
    "just_5limit": {
        "label": "5-Limit Just Intonation",
        "scl": (
            "! just_5limit.scl\n"
            "5-Limit Symmetric Just Intonation (Ptolemy Intense Diatonic)\n"
            "12\n"
            "16/15\n9/8\n6/5\n5/4\n4/3\n45/32\n3/2\n8/5\n5/3\n9/5\n15/8\n2/1\n"
        ),
    },
    "pythagorean": {
        "label": "Pythagorean (3-Limit)",
        "scl": (
            "! pythagorean.scl\n"
            "3-Limit Pythagorean Pure Fifths\n"
            "12\n"
            "256/243\n9/8\n32/27\n81/64\n4/3\n729/512\n3/2\n128/81\n27/16\n16/9\n243/128\n2/1\n"
        ),
    },
    "meantone_qc": {
        "label": "Quarter-Comma Meantone",
        "scl": (
            "! meantone_qc.scl\n"
            "Quarter-Comma Meantone (Pure 5/4 Major Thirds)\n"
            "12\n"
            "76.04900\n193.15686\n310.26471\n386.31371\n503.42157\n"
            "579.47057\n696.57843\n772.62742\n889.73529\n1006.84314\n1082.89214\n2/1\n"
        ),
    },
    "harmonic7": {
        "label": "7-Limit Septimal Just",
        "scl": (
            "! harmonic7.scl\n"
            "7-Limit Septimal Just Intonation (Pure 7/4 Harmonic Seventh)\n"
            "12\n"
            "15/14\n8/7\n7/6\n5/4\n4/3\n7/5\n3/2\n8/5\n5/3\n7/4\n15/8\n2/1\n"
        ),
    },
    "edo19": {
        "label": "19-EDO (19-Tone Equal)",
        "scl": _edo_scl(19, "19-Tone Equal Temperament"),
    },
    "edo24": {
        "label": "24-EDO (Quarter-Tone)",
        "scl": _edo_scl(24, "24-Tone Quarter-Tone Equal Temperament"),
    },
    "edo31": {
        "label": "31-EDO (Extended Meantone)",
        "scl": _edo_scl(31, "31-Tone Equal Temperament"),
    },
    "bohlen_pierce": {
        "label": "Bohlen-Pierce (13-ED3)",
        "scl": _edo_scl(13, "Bohlen-Pierce Equal Tritave (3/1)", period="3/1"),
    },
    "slendro5": {
        "label": "Slendro (5-Tone Gamelan)",
        "scl": (
            "! slendro5.scl\n"
            "Indonesian Gamelan Slendro (5-Tone)\n"
            "5\n"
            "240.0\n480.0\n720.0\n960.0\n2/1\n"
        ),
    },
    "pelog7": {
        "label": "Pelog (7-Tone Javanese)",
        "scl": (
            "! pelog7.scl\n"
            "Javanese Gamelan Pelog (7-Tone)\n"
            "7\n"
            "120.0\n270.0\n540.0\n670.0\n785.0\n955.0\n2/1\n"
        ),
    },
}

TUNING_PRESET_CHOICES: tuple[tuple[str, str], ...] = tuple(
    (pid, meta["label"]) for pid, meta in BUILTIN_TUNING_DEFS.items()
)

_PARSED_BUILTIN_CACHE: dict[str, ScalaScale] = {
    pid: parse_scl_text(meta["scl"], name=meta["label"]) for pid, meta in BUILTIN_TUNING_DEFS.items()
}


@dataclass(frozen=True)
class TuningTable:
    """Active microtonal MIDI-to-Hz frequency mapper."""

    preset: str
    name: str
    scale: ScalaScale
    root_midi: int = 60
    a4_hz: float = 440.0
    scl_text: str = ""
    scl_path: str = ""

    @property
    def is_12tet(self) -> bool:
        return self.preset == "12tet" and abs(self.a4_hz - 440.0) < 1e-6

    @property
    def root_hz(self) -> float:
        return float(self.a4_hz) * (2.0 ** ((float(self.root_midi) - 69.0) / 12.0))

    def _int_midi_to_hz(self, midi_int: int) -> float:
        n = self.scale.degree_count
        period_idx, deg = divmod(int(midi_int) - int(self.root_midi), n)
        return self.root_hz * (self.scale.period_ratio ** period_idx) * self.scale.ratios[deg]

    def midi_to_hz(self, midi: float) -> float:
        """Map integer or fractional MIDI note number to exact Hz in this tuning."""
        mf = float(midi)
        if self.is_12tet:
            return 440.0 * (2.0 ** ((mf - 69.0) / 12.0))
        m0 = math.floor(mf)
        frac = mf - m0
        f0 = self._int_midi_to_hz(m0)
        if abs(frac) < 1e-9:
            return f0
        f1 = self._int_midi_to_hz(m0 + 1)
        return f0 * ((f1 / max(1e-9, f0)) ** frac)

    def midi_to_equiv_12tet(self, midi: float) -> float:
        hz = max(1e-6, self.midi_to_hz(midi))
        return 69.0 + 12.0 * math.log2(hz / 440.0)

    def cents_deviation(self, midi: int) -> float:
        """Return cents deviation of `midi` relative to standard 12-TET (`A4=440 Hz`)."""
        hz_tuned = self.midi_to_hz(midi)
        hz_std = 440.0 * (2.0 ** ((float(midi) - 69.0) / 12.0))
        return 1200.0 * math.log2(max(1e-9, hz_tuned) / hz_std)

    def nearest_12tet_and_ratio(self, midi: int) -> tuple[int, float, float]:
        """Return `(nearest_midi_0_127, ratio = f_tuned / f_nearest_12tet, residual_cents)`."""
        hz_tuned = self.midi_to_hz(midi)
        eq_midi = 69.0 + 12.0 * math.log2(max(1e-6, hz_tuned) / 440.0)
        nearest = max(0, min(127, int(round(eq_midi))))
        hz_near = 440.0 * (2.0 ** ((float(nearest) - 69.0) / 12.0))
        ratio = hz_tuned / hz_near
        res_cents = 1200.0 * math.log2(max(1e-9, ratio))
        return nearest, ratio, res_cents

    def to_spec(self) -> dict[str, Any] | None:
        if self.is_12tet:
            return None
        out: dict[str, Any] = {
            "preset": self.preset,
            "root_midi": int(self.root_midi),
            "a4_hz": round(float(self.a4_hz), 4),
            "name": self.name,
        }
        if self.preset == "custom" and self.scl_text:
            out["scl_text"] = self.scl_text
        if self.scl_path:
            out["scl_path"] = self.scl_path
        return out

    def signature(self) -> str:
        spec = self.to_spec()
        if spec is None:
            return "12tet"
        blob = json.dumps(spec, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()[:16]

    def summary_label(self) -> str:
        if self.is_12tet:
            return "12-TET · A4=440 Hz"
        root_nm = midi_to_note_name(self.root_midi)
        n = self.scale.degree_count
        a4_str = f" · A4={self.a4_hz:g}" if abs(self.a4_hz - 440.0) > 1e-3 else ""
        if n == 12:
            d3 = self.cents_deviation(self.root_midi + 4)
            d5 = self.cents_deviation(self.root_midi + 7)
            return f"{self.name} · {root_nm}{a4_str} · 3rd:{d3:+.1f}c 5th:{d5:+.1f}c"
        return f"{self.name} ({n}n, {self.scale.period_cents:.0f}c) · {root_nm}{a4_str}"


def is_standard_12tet(spec: Mapping[str, Any] | None) -> bool:
    if not isinstance(spec, Mapping) or not spec:
        return True
    preset = str(spec.get("preset") or "12tet").strip().lower()
    a4 = float(spec.get("a4_hz", 440.0) or 440.0)
    return preset == "12tet" and abs(a4 - 440.0) < 1e-6


def normalize_tuning_spec(raw: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Validate and canonicalize a tuning dict; returns `None` when standard 12-TET (`A4=440 Hz`)."""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError(f"tuning spec must be a mapping, got {type(raw).__name__}")
    if not raw:
        return None

    preset = str(raw.get("preset") or ("custom" if raw.get("scl_text") else "12tet")).strip().lower()
    root_midi = parse_note_name_or_midi(raw.get("root_midi", 60))
    a4_hz = round(float(raw.get("a4_hz", 440.0)), 4)
    if not math.isfinite(a4_hz) or not (200.0 <= a4_hz <= 1000.0):
        raise ValueError(f"a4_hz must be in [200, 1000], got {a4_hz}")

    if preset == "12tet" and abs(a4_hz - 440.0) < 1e-6:
        return None

    scl_path = str(raw.get("scl_path") or "").strip()
    if preset == "custom":
        scl_text = str(raw.get("scl_text") or "").strip()
        if not scl_text:
            raise ValueError("Custom tuning requires non-empty `scl_text`")
        scale = parse_scl_text(scl_text, name=str(raw.get("name") or ""))
        out: dict[str, Any] = {
            "preset": "custom",
            "root_midi": int(root_midi),
            "a4_hz": a4_hz,
            "name": str(raw.get("name") or scale.name).strip() or scale.name,
            "scl_text": scl_text,
        }
        if scl_path:
            out["scl_path"] = scl_path
        return out

    if preset not in BUILTIN_TUNING_DEFS:
        valid = ", ".join(sorted(BUILTIN_TUNING_DEFS.keys()))
        raise ValueError(f"Unknown tuning preset {preset!r} (valid: {valid}, custom)")
    out = {
        "preset": preset,
        "root_midi": int(root_midi),
        "a4_hz": a4_hz,
        "name": str(raw.get("name") or BUILTIN_TUNING_DEFS[preset]["label"]).strip(),
    }
    if scl_path:
        out["scl_path"] = scl_path
    return out


def tuning_from_spec(raw: Mapping[str, Any] | None) -> TuningTable | None:
    """Build a `TuningTable` from a canonical tuning dict; returns `None` for standard 12-TET."""
    norm = normalize_tuning_spec(raw)
    if norm is None:
        return None
    preset = str(norm["preset"])
    if preset == "custom":
        scale = parse_scl_text(str(norm["scl_text"]), name=str(norm["name"]))
    else:
        scale = _PARSED_BUILTIN_CACHE[preset]
    return TuningTable(
        preset=preset,
        name=str(norm["name"]),
        scale=scale,
        root_midi=int(norm["root_midi"]),
        a4_hz=float(norm["a4_hz"]),
        scl_text=str(norm.get("scl_text") or ""),
        scl_path=str(norm.get("scl_path") or ""),
    )


def find_project_tuning_node(graph: Any) -> Any | None:
    """Find optional project-level `project.tuning` (`text` node with `role="tuning"`) in `ProvenanceGraph`."""
    if graph is None:
        return None
    try:
        tid = graph.resolve_tag("project.tuning")
        if tid and tid in graph:
            return graph.get(tid)
    except Exception:
        pass
    try:
        for n in graph.nodes(kind="text"):
            if str(n.payload.get("role") or "").strip().lower() == "tuning":
                return n
    except Exception:
        pass
    return None


def resolve_effective_tuning_spec(
    graph: Any | None = None,
    voice_payload: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Resolve effective tuning spec (`voice.default_params['tuning']` overrides project `#tuning` value node).

    Returns `(normalized_tuning_dict_or_None, source_value_node_id_if_project_level)`.
    """
    if isinstance(voice_payload, Mapping):
        dp = voice_payload.get("default_params")
        if isinstance(dp, Mapping) and dp.get("tuning"):
            spec = normalize_tuning_spec(dp.get("tuning"))
            if spec is not None:
                return spec, None
    tnode = find_project_tuning_node(graph)
    if tnode is not None:
        raw_val = tnode.payload.get("value")
        if isinstance(raw_val, str) and raw_val.strip():
            try:
                raw_val = json.loads(raw_val)
            except Exception:
                raw_val = None
        if isinstance(raw_val, Mapping) and raw_val:
            spec = normalize_tuning_spec(raw_val)
            if spec is not None:
                return spec, str(tnode.id)
    return None, None
