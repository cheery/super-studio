"""Command-oriented UI bus, 1-line command language, and replayable `.ss` transcripts (`SPEC-015`).

Every GUI gesture (buttons, piano roll note edits, lyrics edits, right-click `NodeContextMenu`
actions, transport, and focus switches) compiles into a single typed, parseable UTF-8 command line
and executes through `CommandBus`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import json
import math
from pathlib import Path
import re
from typing import Any, Callable, Mapping

import numpy as np

from core import (
    Derivation,
    NOTE_SHELL_SPECS,
    VALID_CLEFS,
    apply_note_shell,
    beats_per_bar,
    canonical_time_sig,
    find_note_shell,
    parse_key_signature,
    remove_note_shell,
    shift_track_payload_bars,
    toggle_note_shell,
)
from core.rhythm_grid import (
    clear_grid_span,
    default_rhythm_grid,
    is_default_grid,
    normalize_rhythm_grid,
    set_grid_span,
)
from engine.audio_io import ensure_stereo_f32, read_audio_file, write_audio_file
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.stem_engine import DEFAULT_STEM_MODEL_REF
from engine.stem_planner import STEM_INST_TO_ID, resolve_stem_instrument
from engine.wasm_cartridge import discover_cartridges, import_sswasm_archive, resolve_cartridge
from engine.wasm_fx import discover_fx_cartridges, import_sswasmfx_archive, resolve_fx_cartridge
from ..server import StudioApp

FX_MODULE_DEFAULTS: dict[str, dict[str, Any]] = {
    "hpf": {"type": "hpf", "enabled": True, "freq_hz": 80.0},
    "eq3": {"type": "eq3", "enabled": True, "low_db": 0.0, "mid_db": 0.0, "high_db": 0.0},
    "comp": {"type": "comp", "enabled": True, "threshold_db": -16.0, "ratio": 3.0, "attack_ms": 12.0, "release_ms": 140.0},
    "drive": {"type": "drive", "enabled": True, "amount": 0.25},
    "chorus": {"type": "chorus", "enabled": True, "wet": 0.25, "rate_hz": 1.2, "depth_ms": 6.0},
    "delay": {"type": "delay", "enabled": True, "wet": 0.22, "time_ms": 375.0, "feedback": 0.35},
    "room": {"type": "room", "enabled": True, "wet": 0.22, "decay_sec": 1.6},
    "limiter": {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
}

AUTOMATION_PRESETS: dict[str, dict[str, Any]] = {
    "fade_in": {
        "label": "Fade In",
        "param": "gain_db",
        "unit": "dB",
        "points": [(0.0, -18.0), (1.0, 0.0)],
    },
    "fade_out": {
        "label": "Fade Out",
        "param": "gain_db",
        "unit": "dB",
        "points": [(0.0, 0.0), (1.0, -18.0)],
    },
    "boost": {
        "label": "Boost",
        "param": "gain_db",
        "unit": "dB",
        "points": [(0.0, 0.0), (0.25, 3.0), (0.75, 3.0), (1.0, 0.0)],
    },
    "duck": {
        "label": "Duck / Dip",
        "param": "gain_db",
        "unit": "dB",
        "points": [(0.0, 0.0), (0.20, -6.0), (0.80, -6.0), (1.0, 0.0)],
    },
    "pan_lr": {
        "label": "Pan L→R",
        "param": "pan",
        "unit": "pan",
        "points": [(0.0, -0.8), (1.0, 0.8)],
    },
    "pan_rl": {
        "label": "Pan R→L",
        "param": "pan",
        "unit": "pan",
        "points": [(0.0, 0.8), (1.0, -0.8)],
    },
}


def _parse_indices(raw: str) -> list[int]:
    out: list[int] = []
    for part in raw.split(","):
        s = part.strip()
        if s:
            out.append(int(s))
    return sorted(set(out))

_SIMPLE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.\-:#/@+]+$")
_LEGACY_STEM_INST_ALIASES = frozenset(STEM_INST_TO_ID) | frozenset({"piano_ballad", "upright_bass", "strings_ensemble"})


def forced_role_for_engine(engine_id: str, model_ref: str = "") -> str | None:
    """Return the forced Voice role (`'vocal'` | `'instrument'`) when obvious from engine/model, else `None`."""
    eng = engine_id.strip().lower()
    if eng == "finnish_svs":
        return "vocal"
    if eng in ("stem_synth", "wasm_synth", "sampler"):
        return "instrument"
    if eng == "acestep":
        m = model_ref.strip().lower()
        if "vocal" in m or "stage5" in m:
            return "vocal"
        if "stage2" in m:
            return "instrument"
    return None


@dataclass(frozen=True)
class ParsedCommand:
    """Structured representation of a single 1-line Super Studio command."""

    verb: str
    args: tuple[str, ...]
    kwargs: dict[str, str]
    raw: str


@dataclass(frozen=True)
class TranscriptEntry:
    """One executed command recorded in `CommandBus.transcript`."""

    seq: int
    line: str
    verb: str
    ok: bool
    summary: str
    mutating: bool = True


@dataclass(frozen=True)
class CommandResult:
    """Return value from `CommandBus.execute(...)`."""

    ok: bool
    line: str
    verb: str
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


def _encode_atom(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, Decimal)):
        return str(val)
    if isinstance(val, float):
        s = f"{val:.6f}".rstrip("0").rstrip(".")
        return s if s else "0"
    s = str(val)
    if s and _SIMPLE_TOKEN_RE.match(s):
        return s
    return json.dumps(s, ensure_ascii=False)


def format_command(verb: str, *args: Any, **kwargs: Any) -> str:
    """Serialize `(verb, *args, **kwargs)` into a single canonical UTF-8 command line."""
    parts: list[str] = [verb.strip()]
    for arg in args:
        if arg is None:
            continue
        parts.append(_encode_atom(arg))
    for k, v in kwargs.items():
        if v is None:
            continue
        parts.append(f"{k}={_encode_atom(v)}")
    return " ".join(parts)


def _tokenize_line(line: str) -> list[str]:
    """Tokenize a single command line supporting JSON-quoted strings (positional or `key="..."`)."""
    tokens: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        while i < n and line[i].isspace():
            i += 1
        if i >= n:
            break
        if line[i] == "#":
            # '#' at start of token is a comment ONLY if it's the first token; otherwise tag ref like `#project.bpm`
            if not tokens:
                break
        if line[i] == '"':
            end = _scan_json_string(line, i)
            tokens.append(json.loads(line[i:end]))
            i = end
            continue
        start = i
        buf: list[str] = []
        while i < n and not line[i].isspace():
            if line[i] == '"':
                end = _scan_json_string(line, i)
                buf.append(json.loads(line[i:end]))
                i = end
            else:
                buf.append(line[i])
                i += 1
        if start < i:
            tokens.append("".join(buf))
    return tokens


def _scan_json_string(text: str, start: int) -> int:
    i = start + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == '"':
            return i + 1
        i += 1
    raise ValueError(f"Unterminated quoted string in command: {text!r}")


def _scan_single_string(text: str, start: int) -> tuple[int, str]:
    """Scan a single-quoted `'...'` string literal supporting `\\'` and `\\\\` escapes (`SPEC-065`)."""
    i = start + 1
    n = len(text)
    buf: list[str] = []
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in ("'", "\\"):
            buf.append(text[i + 1])
            i += 2
            continue
        if ch == "'":
            return i + 1, "".join(buf)
        buf.append(ch)
        i += 1
    raise ValueError(f"Unterminated single-quoted string in command: {text!r}")


def _tokenize_raw_kv(line: str) -> list[tuple[str | None, str]]:
    """Parse tokens distinguishing `key=value` kwargs from positional args cleanly."""
    out: list[tuple[str | None, str]] = []
    i = 0
    n = len(line)
    while i < n:
        while i < n and line[i].isspace():
            i += 1
        if i >= n:
            break
        if line[i] == "#" and not out:
            break
        if line[i] == '"':
            end = _scan_json_string(line, i)
            out.append((None, str(json.loads(line[i:end]))))
            i = end
            continue
        if line[i] == "'":
            end, val_s = _scan_single_string(line, i)
            out.append((None, val_s))
            i = end
            continue
        # Scan until whitespace or quote; check if `ident=` prefix
        tok_start = i
        eq_pos = -1
        while i < n and not line[i].isspace() and line[i] not in ('"', "'"):
            if line[i] == "=" and eq_pos == -1 and i > tok_start:
                eq_pos = i
            i += 1
        if eq_pos != -1 and re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", line[tok_start:eq_pos]):
            key = line[tok_start:eq_pos]
            val_parts: list[str] = [line[eq_pos + 1 : i]]
            while i < n and not line[i].isspace():
                if line[i] == '"':
                    end = _scan_json_string(line, i)
                    val_parts.append(str(json.loads(line[i:end])))
                    i = end
                elif line[i] == "'":
                    end, val_s = _scan_single_string(line, i)
                    val_parts.append(val_s)
                    i = end
                else:
                    val_parts.append(line[i])
                    i += 1
            out.append((key, "".join(val_parts)))
        else:
            val_parts = [line[tok_start:i]]
            while i < n and not line[i].isspace():
                if line[i] == '"':
                    end = _scan_json_string(line, i)
                    val_parts.append(str(json.loads(line[i:end])))
                    i = end
                elif line[i] == "'":
                    end, val_s = _scan_single_string(line, i)
                    val_parts.append(val_s)
                    i = end
                else:
                    val_parts.append(line[i])
                    i += 1
            out.append((None, "".join(val_parts)))
    return out


def parse_command(line: str) -> ParsedCommand:
    """Parse a 1-line Super Studio command into `ParsedCommand`."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        raise ValueError("Empty or comment line")
    items = _tokenize_raw_kv(stripped)
    if not items:
        raise ValueError("Empty command")
    first_k, first_v = items[0]
    if first_k is not None:
        raise ValueError(f"Command must start with a verb, got `{first_k}={first_v}`")
    verb = first_v.strip().lower()
    args: list[str] = []
    kwargs: dict[str, str] = {}
    for k, v in items[1:]:
        if k is None:
            args.append(v)
        else:
            kwargs[k.lower()] = v

    # Ergonomic interactive shorthands
    if verb == "bpm" and len(args) == 1:
        return ParsedCommand("node.set", ("#project.bpm", args[0]), kwargs, stripped)
    if verb == "key" and len(args) >= 1:
        return ParsedCommand("node.set", ("#project.key", " ".join(args)), kwargs, stripped)
    if verb == "undo":
        return ParsedCommand("history.undo", (), {}, stripped)
    if verb == "redo":
        return ParsedCommand("history.redo", (), {}, stripped)
    if verb == "play":
        return ParsedCommand("transport.play", tuple(args), kwargs, stripped)
    if verb == "stop":
        return ParsedCommand("transport.stop", (), {}, stripped)
    if verb in ("canvas", "lineage"):
        return ParsedCommand("view.lineage", (), {}, stripped)
    if verb in ("lab", "forge"):
        return ParsedCommand("view.lab", (), {}, stripped)
    if verb == "focus" and len(args) >= 1:
        return ParsedCommand("view.focus", tuple(args), kwargs, stripped)

    return ParsedCommand(verb=verb, args=tuple(args), kwargs=kwargs, raw=stripped)


def _as_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


__all__ = [
    "AUTOMATION_PRESETS",
    "Any",
    "Callable",
    "CommandResult",
    "DEFAULT_STEM_MODEL_REF",
    "Decimal",
    "Derivation",
    "FX_MODULE_DEFAULTS",
    "FX_ROLE_PRESETS",
    "Mapping",
    "NOTE_SHELL_SPECS",
    "ParsedCommand",
    "Path",
    "STEM_INST_TO_ID",
    "StudioApp",
    "TranscriptEntry",
    "VALID_CLEFS",
    "_LEGACY_STEM_INST_ALIASES",
    "_SIMPLE_TOKEN_RE",
    "_as_bool",
    "_encode_atom",
    "_parse_indices",
    "_scan_json_string",
    "_tokenize_line",
    "_tokenize_raw_kv",
    "apply_note_shell",
    "beats_per_bar",
    "canonical_time_sig",
    "clear_grid_span",
    "dataclass",
    "default_rhythm_grid",
    "discover_cartridges",
    "discover_fx_cartridges",
    "ensure_stereo_f32",
    "field",
    "find_note_shell",
    "forced_role_for_engine",
    "format_command",
    "import_sswasm_archive",
    "import_sswasmfx_archive",
    "is_default_grid",
    "json",
    "math",
    "normalize_rhythm_grid",
    "np",
    "parse_command",
    "parse_key_signature",
    "re",
    "read_audio_file",
    "remove_note_shell",
    "resolve_cartridge",
    "resolve_fx_cartridge",
    "resolve_stem_instrument",
    "set_grid_span",
    "shift_track_payload_bars",
    "toggle_note_shell",
    "write_audio_file",
]
