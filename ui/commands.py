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
from engine.wasm_cartridge import discover_cartridges, import_sswasm_archive
from engine.wasm_fx import discover_fx_cartridges, import_sswasmfx_archive, resolve_fx_cartridge
from .server import StudioApp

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
    if eng in ("stem_synth", "wasm_synth"):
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
        # Scan until whitespace or quote; check if `ident=` prefix
        tok_start = i
        eq_pos = -1
        while i < n and not line[i].isspace() and line[i] != '"':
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


class CommandBus:
    """Single command execution & transcript recording bus for Super Studio (`SPEC-015`)."""

    def __init__(
        self,
        controller: StudioApp,
        *,
        view_hooks: Mapping[str, Callable[..., Any]] | None = None,
    ) -> None:
        self.controller = controller
        self.view_hooks: dict[str, Callable[..., Any]] = dict(view_hooks or {})
        self.transcript: list[TranscriptEntry] = []
        self._undo_labels: list[str] = []
        self._redo_labels: list[str] = []
        self._seq: int = 0

    def register_view_hook(self, name: str, fn: Callable[..., Any]) -> None:
        self.view_hooks[name] = fn

    @property
    def last_undo_label(self) -> str:
        return self._undo_labels[-1] if self._undo_labels else ""

    @property
    def last_redo_label(self) -> str:
        return self._redo_labels[-1] if self._redo_labels else ""

    def _resolve_node_ref(self, ref: str) -> str:
        r = ref.strip()
        g = self.controller.graph
        if r.startswith("#"):
            tag = r[1:]
            node = g.get_tag_node(tag)
            if node is None:
                raise KeyError(f"Tag `{tag}` is not bound")
            return node.id
        if r in g:
            return r
        # Friendly fallback: `bpm` -> `#project.bpm`, `key` -> `#project.key`
        tagged = g.get_tag_node(f"project.{r}")
        if tagged is not None:
            return tagged.id
        return r

    def _record(self, line: str, verb: str, ok: bool, summary: str, *, mutating: bool = True) -> None:
        self._seq += 1
        self.transcript.append(
            TranscriptEntry(seq=self._seq, line=line, verb=verb, ok=ok, summary=summary, mutating=mutating)
        )

    def execute_formatted(self, verb: str, *args: Any, **kwargs: Any) -> CommandResult:
        return self.execute(format_command(verb, *args, **kwargs))

    def execute(self, cmd_line: str) -> CommandResult:
        """Parse, execute, and log a single 1-line command."""
        raw = cmd_line.strip()
        if not raw or raw.startswith("#"):
            return CommandResult(ok=True, line=raw, verb="noop", summary="comment")
        try:
            cmd = parse_command(raw)
        except Exception as exc:
            self._record(raw, "parse_error", False, f"Parse error: {exc}", mutating=False)
            return CommandResult(ok=False, line=raw, verb="parse_error", summary=str(exc), error=str(exc))

        try:
            summary, data, mutating, canonical = self._dispatch(cmd)
            if mutating and cmd.verb not in ("history.undo", "history.redo"):
                self._undo_labels.append(summary)
                self._redo_labels.clear()
            self._record(canonical, cmd.verb, True, summary, mutating=mutating)
            return CommandResult(ok=True, line=canonical, verb=cmd.verb, summary=summary, data=data)
        except Exception as exc:
            err = str(exc)
            self._record(raw, cmd.verb, False, err, mutating=False)
            return CommandResult(ok=False, line=raw, verb=cmd.verb, summary=err, error=err)

    def _call_hook(self, name: str, *args: Any, **kwargs: Any) -> Any:
        fn = self.view_hooks.get(name)
        if fn is not None:
            return fn(*args, **kwargs)
        return None

    def _dispatch(self, cmd: ParsedCommand) -> tuple[str, dict[str, Any], bool, str]:
        v = cmd.verb
        args = cmd.args
        kw = cmd.kwargs
        c = self.controller
        g = c.graph

        # ---- Nodes & DAG ----
        if v == "node.set":
            if len(args) < 2:
                raise ValueError("Usage: node.set <id|#tag> <value>")
            nid = self._resolve_node_ref(args[0])
            val_str = " ".join(args[1:])
            node = g.get(nid)
            if node.kind == "decimal":
                unit = str(node.payload.get("unit", ""))
                res = c.update_node(nid, {"payload": {"value": Decimal(val_str), "unit": unit}})
                canon = format_command("node.set", args[0], val_str)
                return f"Set {node.name or nid} = {val_str}", res, True, canon
            if node.kind == "text":
                p = node.payload_copy()
                p["value"] = val_str
                res = c.update_node(nid, {"payload": p})
                if str(p.get("role", "")).lower() == "lyrics":
                    with c._lock:
                        casc = c.runner.cascade_stale_procedural_phrases(c.graph, nid)
                        if casc:
                            c._save()
                canon = format_command("node.set", args[0], val_str)
                return f"Set {node.name or nid} = {val_str!r}", res, True, canon
            raise ValueError(f"`node.set` only supports `decimal` and `text` nodes (got `{node.kind}`)")

        if v == "node.rename":
            if len(args) < 2:
                raise ValueError("Usage: node.rename <id> <name>")
            nid = self._resolve_node_ref(args[0])
            new_name = args[1]
            res = c.rename_node(nid, {"name": new_name})
            canon = format_command("node.rename", nid, new_name)
            return f"Renamed {nid} -> {new_name or '(private)'}", res, True, canon

        if v == "node.bind_tag":
            if len(args) < 2:
                raise ValueError("Usage: node.bind_tag <tag> <node_id>")
            tag = args[0].lstrip("#")
            nid = self._resolve_node_ref(args[1])
            res = c.bind_tag({"tag": tag, "node_id": nid})
            canon = format_command("node.bind_tag", tag, nid)
            return f"Bound #{tag} -> {nid}", res, True, canon

        if v == "node.replace":
            if len(args) < 2:
                raise ValueError("Usage: node.replace <old_id> <new_id> [delete_old=false]")
            old_id = self._resolve_node_ref(args[0])
            new_id = self._resolve_node_ref(args[1])
            del_old = _as_bool(kw.get("delete_old"), False)
            res = c.replace_node(old_id, {"new_id": new_id, "delete_old": del_old})
            self._call_hook("on_node_replaced", old_id, new_id)
            canon = format_command("node.replace", old_id, new_id, delete_old=del_old)
            return f"Replaced {old_id} -> {new_id}", res, True, canon

        if v == "node.thaw":
            if len(args) < 1:
                raise ValueError("Usage: node.thaw <id> [bind_tag=<tag>]")
            nid = self._resolve_node_ref(args[0])
            tags_before = g.tags_for_node(nid)
            res = c.thaw_node(nid, {"new_node_id": kw.get("new_id"), "label": kw.get("label")})
            new_id = str(res["node"]["id"])
            bind_t = kw.get("bind_tag")
            rebind_all = _as_bool(kw.get("rebind_tags"), False)
            if bind_t:
                c.bind_tag({"tag": bind_t.lstrip("#"), "node_id": new_id})
            elif rebind_all and tags_before:
                for t in tags_before:
                    c.bind_tag({"tag": t, "node_id": new_id})
            self._call_hook("on_node_replaced", nid, new_id)
            canon = format_command("node.thaw", nid, bind_tag=bind_t, rebind_tags=True if rebind_all else None)
            return f"Thawed {nid} -> {new_id}", res, True, canon

        if v == "node.detach":
            if len(args) < 1:
                raise ValueError("Usage: node.detach <id>")
            nid = self._resolve_node_ref(args[0])
            res = c.detach_thaw(nid)
            return f"Detached thaw origin on {nid}", res, True, format_command("node.detach", nid)

        if v == "node.recompute":
            if len(args) < 1:
                raise ValueError("Usage: node.recompute <id> [async=true]")
            nid = self._resolve_node_ref(args[0])
            async_m = _as_bool(kw.get("async"), False)
            if async_m and "enqueue_nodes" in self.view_hooks:
                node_obj = g.get(nid)
                orig = node_obj.origin
                if isinstance(orig, Derivation) and orig.command == "score.to_track" and orig.inputs.get("score"):
                    res = c.prepare_score_to_track_async(
                        {
                            "score_id": orig.inputs["score"][0],
                            "seed": int(orig.params.get("seed", 42)),
                            "engine_id": str(orig.params.get("engine_override", "")) or None,
                            "track_name": str(node_obj.name or node_obj.payload.get("name", "")),
                            "track_id": nid,
                        }
                    )
                    q_ids = list(res.get("queued_ids") or [])
                    if q_ids:
                        self._call_hook("enqueue_nodes", q_ids)
                        return f"Synced Score Track `{nid}` ({len(q_ids)} queued, {res['reused_count']} cached)", res, True, format_command("node.recompute", nid)
                    return f"Synced Score Track `{nid}` ({res['reused_count']} cached)", res, True, format_command("node.recompute", nid)
                q_ids = c.plan_stale_recompute(node_id=nid)
                if not q_ids:
                    return f"{nid} is already fresh", {"queued_ids": [], "queued": False}, False, format_command("node.recompute", nid)
                self._call_hook("enqueue_nodes", q_ids)
                return f"Queued recompute ({len(q_ids)} node(s))", {"queued_ids": q_ids, "queued": True}, False, format_command("node.recompute", nid)
            res = c.recompute_node(nid)
            return f"Recomputed {len(res['refreshed_ids'])} node(s)", res, True, format_command("node.recompute", nid)

        if v == "node.delete":
            if len(args) < 1:
                raise ValueError("Usage: node.delete <id> [cascade=false]")
            nid = self._resolve_node_ref(args[0])
            casc = _as_bool(kw.get("cascade"), False)
            res = c.delete_node(nid, cascade=casc)
            self._call_hook("on_node_deleted", nid)
            return f"Deleted {nid}", res, True, format_command("node.delete", nid, cascade=casc)

        # ---- Live Derivations ----
        if v == "decimal.derive":
            if len(args) < 1:
                raise ValueError("Usage: decimal.derive <input_id> op=scale|offset [factor=0.5|delta=10] [replace_id=<id>]")
            in_id = self._resolve_node_ref(args[0])
            op = kw.get("op", "scale")
            factor = kw.get("factor")
            delta = kw.get("delta")
            rep_raw = kw.get("replace_id")
            rep_id = self._resolve_node_ref(rep_raw) if rep_raw else None
            res = c.command_derive_decimal({
                "input_id": in_id,
                "op": op,
                "factor": factor,
                "delta": delta,
                "replace_id": rep_id,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            if rep_id:
                self._call_hook("on_node_replaced", rep_id, new_id)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command(
                "decimal.derive",
                in_id,
                op=op,
                factor=factor,
                delta=delta,
                replace_id=rep_id,
                name=kw.get("name"),
            )
            val_out = res["node"]["payload"]["value"]
            return f"Derived {new_id} ({val_out})", res, True, canon

        if v == "phrase.transpose":
            if len(args) < 1:
                raise ValueError("Usage: phrase.transpose <phrase_id> semitones=-12 [replace_id=<id>]")
            pid = self._resolve_node_ref(args[0])
            semi = int(kw.get("semitones", args[1] if len(args) > 1 else "0"))
            rep_raw = kw.get("replace_id")
            rep_id = self._resolve_node_ref(rep_raw) if rep_raw else None
            res = c.command_transpose_phrase({
                "phrase_id": pid,
                "semitones": semi,
                "replace_id": rep_id,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            if rep_id:
                self._call_hook("on_node_replaced", rep_id, new_id)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command(
                "phrase.transpose",
                pid,
                semitones=semi,
                replace_id=rep_id,
                name=kw.get("name"),
            )
            sign = "+" if semi >= 0 else ""
            return f"Transposed {pid} ({sign}{semi}st) -> {new_id}", res, True, canon

        # ---- Composable Procedural Phrase Algebra (`SPEC-020` / `WRK-016`) ----
        if v == "phrase.chords":
            prog = kw.get("progression") or (" ".join(args) if args else "")
            prog_nid = self._resolve_node_ref(kw["progression_node_id"]) if kw.get("progression_node_id") else None
            if not prog and not prog_nid:
                raise ValueError("Usage: phrase.chords \"Am | F | C | G\" [bars=auto|N] [voicing=close] [octave=3]")
            raw_bars = kw.get("bars")
            if raw_bars is None or str(raw_bars).strip().lower() in ("", "auto", "none"):
                bars_val: float | str = "auto"
            else:
                bars_val = float(raw_bars)
            voicing = str(kw.get("voicing", "close"))
            octave = int(kw.get("octave", "3"))
            vel = int(kw.get("velocity", kw.get("vel", "84")))
            gate = float(kw.get("gate", "0.95"))
            key_nid = self._resolve_node_ref(kw["key_id"]) if kw.get("key_id") else None
            res = c.command_procedural_phrase("chords", {
                "progression": prog if not prog_nid else None,
                "progression_node_id": prog_nid,
                "key_node_id": key_nid,
                "bars": bars_val,
                "voicing": voicing,
                "octave": octave,
                "velocity": vel,
                "gate": gate,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            self._call_hook("on_node_selected", new_id)
            bars_fmt: Any = (
                "auto"
                if isinstance(bars_val, str)
                else (int(bars_val) if bars_val.is_integer() else bars_val)
            )
            canon = format_command(
                "phrase.chords",
                prog or prog_nid,
                bars=bars_fmt,
                voicing=voicing,
                octave=octave,
                name=kw.get("name"),
            )
            return f"Chords `{prog or prog_nid}` -> {new_id}", res, True, canon

        if v == "phrase.euclidean":
            k_val = int(kw.get("k", args[0] if len(args) >= 1 else "5"))
            n_val = int(kw.get("n", args[1] if len(args) >= 2 else "8"))
            rot = int(kw.get("rot", kw.get("rotation", args[2] if len(args) >= 3 else "0")))
            step = float(kw.get("step", kw.get("step_beats", "0.25")))
            bars = float(kw.get("bars", "4"))
            pitch = int(kw.get("pitch", "60"))
            swing = float(kw.get("swing", "0"))
            gate = float(kw.get("gate", "0.8"))
            res = c.command_procedural_phrase("euclidean", {
                "k": k_val,
                "n": n_val,
                "rotation": rot,
                "step_beats": step,
                "bars": bars,
                "pitch": pitch,
                "swing": swing,
                "gate": gate,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            self._call_hook("on_node_selected", new_id)
            canon = format_command(
                "phrase.euclidean",
                k_val,
                n_val,
                rot=rot,
                step=step,
                bars=int(bars) if bars.is_integer() else bars,
                pitch=pitch,
                swing=swing if swing else None,
                name=kw.get("name"),
            )
            return f"Euclidean E({k_val},{n_val}) -> {new_id}", res, True, canon

        if v == "phrase.arpeggiate":
            if len(args) < 1:
                raise ValueError("Usage: phrase.arpeggiate <phrase_id> [pattern=up] [rate=0.25] [octaves=1]")
            pid = self._resolve_node_ref(args[0])
            pat = str(kw.get("pattern", args[1] if len(args) >= 2 else "up"))
            rate = float(kw.get("rate", kw.get("rate_beats", "0.25")))
            octaves = int(kw.get("octaves", "1"))
            gate = float(kw.get("gate", "0.85"))
            seed = int(kw.get("seed", "42"))
            rep_id = self._resolve_node_ref(kw["replace_id"]) if kw.get("replace_id") else None
            res = c.command_procedural_phrase("arpeggiate", {
                "phrase_id": pid,
                "pattern": pat,
                "rate_beats": rate,
                "octaves": octaves,
                "gate": gate,
                "seed": seed,
                "replace_id": rep_id,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            if rep_id:
                self._call_hook("on_node_replaced", rep_id, new_id)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command(
                "phrase.arpeggiate",
                pid,
                pattern=pat,
                rate=rate,
                octaves=octaves,
                gate=gate,
                replace_id=rep_id,
                name=kw.get("name"),
            )
            return f"Arpeggiated {pid} ({pat}) -> {new_id}", res, True, canon

        if v == "phrase.apply_rhythm":
            if len(args) < 2:
                raise ValueError("Usage: phrase.apply_rhythm <harmony_id> <rhythm_id> [mode=chord] [octaves=1]")
            hid = self._resolve_node_ref(args[0])
            rid = self._resolve_node_ref(args[1])
            mode = str(kw.get("mode", args[2] if len(args) >= 3 else "chord"))
            octaves = int(kw.get("octaves", "1"))
            gate = float(kw.get("gate", "0.9"))
            seed = int(kw.get("seed", "42"))
            res = c.command_procedural_phrase("apply_rhythm", {
                "harmony_id": hid,
                "rhythm_id": rid,
                "mode": mode,
                "octaves": octaves,
                "gate": gate,
                "seed": seed,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            self._call_hook("on_node_selected", new_id)
            canon = format_command(
                "phrase.apply_rhythm",
                hid,
                rid,
                mode=mode,
                octaves=octaves,
                gate=gate,
                name=kw.get("name"),
            )
            return f"Applied rhythm {rid} to {hid} ({mode}) -> {new_id}", res, True, canon

        if v == "phrase.merge":
            if len(args) < 2:
                raise ValueError("Usage: phrase.merge <phrase_id1> <phrase_id2> [phrase_id3 ...] [name=...]")
            pids = [self._resolve_node_ref(a) for a in args]
            bars_val = float(kw["bars"]) if kw.get("bars") is not None else None
            dedupe = _as_bool(kw.get("dedupe"), True)
            res = c.command_procedural_phrase("merge", {
                "phrase_ids": pids,
                "bars": bars_val,
                "dedupe": dedupe,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            self._call_hook("on_node_selected", new_id)
            canon = format_command("phrase.merge", *pids, bars=bars_val, dedupe=dedupe, name=kw.get("name"))
            return f"Merged {len(pids)} phrases -> {new_id}", res, True, canon

        if v == "phrase.concat":
            if len(args) < 2:
                raise ValueError("Usage: phrase.concat <phrase_id1> <phrase_id2> [phrase_id3 ...] [name=...]")
            pids = [self._resolve_node_ref(a) for a in args]
            res = c.command_procedural_phrase("concat", {
                "phrase_ids": pids,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            self._call_hook("on_node_selected", new_id)
            canon = format_command("phrase.concat", *pids, name=kw.get("name"))
            return f"Concatenated {len(pids)} phrases -> {new_id}", res, True, canon

        if v == "phrase.harmonize":
            if len(args) < 1:
                raise ValueError("Usage: phrase.harmonize <phrase_id> [degree=3] [include_source=true]")
            pid = self._resolve_node_ref(args[0])
            deg = int(kw.get("degree", args[1] if len(args) >= 2 else "3"))
            inc = _as_bool(kw.get("include_source"), False)
            vscale = float(kw.get("velocity_scale", "0.88"))
            rep_id = self._resolve_node_ref(kw["replace_id"]) if kw.get("replace_id") else None
            res = c.command_procedural_phrase("harmonize", {
                "phrase_id": pid,
                "degree": deg,
                "include_source": inc,
                "velocity_scale": vscale,
                "replace_id": rep_id,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            if rep_id:
                self._call_hook("on_node_replaced", rep_id, new_id)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command(
                "phrase.harmonize",
                pid,
                degree=deg,
                include_source=inc,
                replace_id=rep_id,
                name=kw.get("name"),
            )
            sign = "+" if deg > 0 else ""
            return f"Harmonized {pid} ({sign}{deg}) -> {new_id}", res, True, canon

        if v == "phrase.humanize":
            if len(args) < 1:
                raise ValueError("Usage: phrase.humanize <phrase_id> [timing=0.02] [vel=10] [seed=42]")
            pid = self._resolve_node_ref(args[0])
            tb = float(kw.get("timing", kw.get("timing_beats", "0.02")))
            vj = int(kw.get("vel", kw.get("vel_jitter", "10")))
            seed = int(kw.get("seed", "42"))
            rep_id = self._resolve_node_ref(kw["replace_id"]) if kw.get("replace_id") else None
            res = c.command_procedural_phrase("humanize", {
                "phrase_id": pid,
                "timing_beats": tb,
                "vel_jitter": vj,
                "seed": seed,
                "replace_id": rep_id,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            if rep_id:
                self._call_hook("on_node_replaced", rep_id, new_id)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command(
                "phrase.humanize",
                pid,
                timing=tb,
                vel=vj,
                seed=seed,
                replace_id=rep_id,
                name=kw.get("name"),
            )
            return f"Humanized {pid} -> {new_id}", res, True, canon

        if v == "phrase.repeat":
            if len(args) < 1:
                raise ValueError("Usage: phrase.repeat <phrase_id> [times=2]")
            pid = self._resolve_node_ref(args[0])
            times = int(kw.get("times", args[1] if len(args) >= 2 else "2"))
            rep_id = self._resolve_node_ref(kw["replace_id"]) if kw.get("replace_id") else None
            res = c.command_procedural_phrase("repeat", {
                "phrase_id": pid,
                "times": times,
                "replace_id": rep_id,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            if rep_id:
                self._call_hook("on_node_replaced", rep_id, new_id)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command("phrase.repeat", pid, times=times, replace_id=rep_id, name=kw.get("name"))
            return f"Repeated {pid} ×{times} -> {new_id}", res, True, canon

        if v == "phrase.slice":
            if len(args) < 1:
                raise ValueError("Usage: phrase.slice <phrase_id> [start_bar=0] [end_bar=2]")
            pid = self._resolve_node_ref(args[0])
            sb = float(kw.get("start_bar", kw.get("start", "0")))
            eb_raw = kw.get("end_bar", kw.get("end"))
            eb = float(eb_raw) if eb_raw is not None else None
            rep_id = self._resolve_node_ref(kw["replace_id"]) if kw.get("replace_id") else None
            res = c.command_procedural_phrase("slice", {
                "phrase_id": pid,
                "start_bar": sb,
                "end_bar": eb,
                "replace_id": rep_id,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            if rep_id:
                self._call_hook("on_node_replaced", rep_id, new_id)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command("phrase.slice", pid, start_bar=sb, end_bar=eb, replace_id=rep_id, name=kw.get("name"))
            return f"Sliced {pid} [{sb:g}..{eb if eb is not None else 'end'}] -> {new_id}", res, True, canon

        if v == "phrase.invert":
            if len(args) < 1:
                raise ValueError("Usage: phrase.invert <phrase_id> [axis=<midi>] [diatonic=true]")
            pid = self._resolve_node_ref(args[0])
            axis_raw = kw.get("axis", kw.get("axis_pitch"))
            axis = int(axis_raw) if axis_raw is not None and str(axis_raw).strip() != "" else None
            dia = _as_bool(kw.get("diatonic"), True)
            rep_id = self._resolve_node_ref(kw["replace_id"]) if kw.get("replace_id") else None
            res = c.command_procedural_phrase("invert", {
                "phrase_id": pid,
                "axis_pitch": axis,
                "diatonic": dia,
                "replace_id": rep_id,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            if rep_id:
                self._call_hook("on_node_replaced", rep_id, new_id)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command("phrase.invert", pid, axis=axis, diatonic=dia, replace_id=rep_id, name=kw.get("name"))
            return f"Inverted {pid} -> {new_id}", res, True, canon

        if v == "phrase.retrograde":
            if len(args) < 1:
                raise ValueError("Usage: phrase.retrograde <phrase_id>")
            pid = self._resolve_node_ref(args[0])
            rep_id = self._resolve_node_ref(kw["replace_id"]) if kw.get("replace_id") else None
            res = c.command_procedural_phrase("retrograde", {
                "phrase_id": pid,
                "replace_id": rep_id,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            if rep_id:
                self._call_hook("on_node_replaced", rep_id, new_id)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command("phrase.retrograde", pid, replace_id=rep_id, name=kw.get("name"))
            return f"Retrograded {pid} -> {new_id}", res, True, canon

        if v == "phrase.scale_time":
            if len(args) < 1:
                raise ValueError("Usage: phrase.scale_time <phrase_id> [factor=0.5]")
            pid = self._resolve_node_ref(args[0])
            fac = float(kw.get("factor", args[1] if len(args) >= 2 else "0.5"))
            rep_id = self._resolve_node_ref(kw["replace_id"]) if kw.get("replace_id") else None
            res = c.command_procedural_phrase("scale_time", {
                "phrase_id": pid,
                "factor": fac,
                "replace_id": rep_id,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            if rep_id:
                self._call_hook("on_node_replaced", rep_id, new_id)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command("phrase.scale_time", pid, factor=fac, replace_id=rep_id, name=kw.get("name"))
            return f"Scaled time {pid} ×{fac:g} -> {new_id}", res, True, canon

        if v == "phrase.edit_derivation":
            if len(args) < 1:
                raise ValueError("Usage: phrase.edit_derivation <phrase_id> [param=val ...] [inputs=id1,id2,...]")
            nid = self._resolve_node_ref(args[0])
            params_d: dict[str, Any] = {}
            inputs_d: dict[str, Any] | None = None
            for k, val in kw.items():
                if k in ("inputs", "phrases"):
                    raw_ids = [self._resolve_node_ref(x.strip()) for x in str(val).split(",") if x.strip()]
                    inputs_d = {"phrases": raw_ids}
                elif k in ("harmony", "rhythm", "phrase"):
                    inputs_d = dict(inputs_d or {})
                    inputs_d[k] = self._resolve_node_ref(str(val).strip())
                elif k in ("semitones", "k", "n", "rot", "hits", "steps", "rotation", "pitch", "octaves", "degree", "times", "seed", "vel_jitter", "octave", "velocity", "axis_pitch"):
                    params_d[k] = None if str(val).strip().lower() in ("none", "") else int(val)
                elif k in ("bars", "start_bar", "end_bar", "factor", "rate_beats", "step_beats", "gate", "timing_beats", "velocity_scale"):
                    s_low = str(val).strip().lower()
                    if k == "bars" and s_low == "auto":
                        params_d[k] = "auto"
                    else:
                        params_d[k] = None if s_low in ("none", "") else float(val)
                elif k in ("diatonic", "include_source", "dedupe"):
                    params_d[k] = _as_bool(val, True)
                else:
                    params_d[k] = val
            res = c.command_update_procedural_phrase({
                "node_id": nid,
                "params": params_d or None,
                "inputs": inputs_d,
            })
            self._call_hook("on_graph_changed")
            casc = len(res.get("cascaded_ids") or ())
            extra = f" (+{casc} downstream)" if casc else ""
            canon = format_command("phrase.edit_derivation", nid, **kw)
            return f"Updated {nid} in place{extra}", res, True, canon

        if v == "phrase.arrange":
            name_b = kw.get("name") or (args[0] if args else f"Motif Board {len(g.nodes(kind='phrase')) + 1}")
            bars_b = float(kw.get("bars", "8"))
            ts_b = str(kw.get("time_sig", "4/4"))
            blocks_in: list[dict[str, Any]] = []
            seed_pid = self._resolve_node_ref(kw["seed_phrase"]) if kw.get("seed_phrase") else None
            if seed_pid is not None:
                snode = g.get(seed_pid)
                if snode.kind != "phrase":
                    raise TypeError(f"Expected `phrase` for `seed_phrase`, got `{snode.kind}`")
                # Expand existing `phrase.concat` cleanly into editable blocks, else place 1 block of `seed_phrase`
                orig_s = snode.origin
                if isinstance(orig_s, Derivation) and orig_s.command == "phrase.concat":
                    cur_beat = 0.0
                    for bi, sub_id in enumerate(orig_s.inputs.get("phrases", ()), start=1):
                        if sub_id not in g or g.get(sub_id).kind != "phrase":
                            continue
                        sub_n = g.get(sub_id)
                        blocks_in.append({"block_id": f"b{bi}", "phrase_id": sub_id, "start_beat": cur_beat})
                        sub_bpb = beats_per_bar(str(sub_n.payload.get("time_sig") or "4/4"))
                        cur_beat += float(Decimal(str(sub_n.payload.get("length_bars", 4)))) * sub_bpb
                    bars_b = max(bars_b, cur_beat / max(0.25, beats_per_bar(ts_b)))
                else:
                    blocks_in.append({"block_id": "b1", "phrase_id": seed_pid, "start_beat": 0.0})
                    s_bars = float(Decimal(str(snode.payload.get("length_bars", 4))))
                    bars_b = max(bars_b, s_bars)
            res = c.command_procedural_phrase("arrange", {
                "name": name_b,
                "length_bars": bars_b,
                "time_sig": ts_b,
                "blocks": blocks_in,
            })
            new_id = str(res["node"]["id"])
            self._call_hook("on_node_selected", new_id)
            canon = format_command("phrase.arrange", name=name_b, bars=bars_b, seed_phrase=seed_pid)
            return f"Created Motif Board `{name_b}` ({new_id})", res, True, canon

        if v == "lab.add_block":
            if len(args) < 1:
                raise ValueError("Usage: lab.add_block <board_id> phrase=<pid> [beat=0] [transpose=0] [diatonic_shift=0]")
            bid = self._resolve_node_ref(args[0])
            bnode = g.get(bid)
            if bnode.kind != "phrase" or not isinstance(bnode.origin, Derivation) or bnode.origin.command != "phrase.arrange":
                raise TypeError(f"Expected `phrase.arrange` board node, got `{bid}`")
            raw_pid = kw.get("phrase") or (args[1] if len(args) >= 2 else "")
            if not raw_pid:
                raise ValueError("lab.add_block requires `phrase=<phrase_id>`")
            pid = self._resolve_node_ref(raw_pid)
            if g.get(pid).kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{g.get(pid).kind}` ({pid})")
            blocks = [dict(b) for b in (bnode.origin.params.get("blocks") or ())]
            used = {str(b.get("block_id")) for b in blocks}
            n_i = len(blocks) + 1
            while f"b{n_i}" in used:
                n_i += 1
            new_blk_id = kw.get("block_id") or f"b{n_i}"
            if "beat" in kw:
                sb = max(0.0, float(kw["beat"]))
            else:
                # Auto-place cleanly right after the end of the rightmost block (or beat 0 if empty)
                sb = 0.0
                for ex_b in blocks:
                    ep = str(ex_b.get("phrase_id") or "")
                    if ep in g:
                        en = g.get(ep)
                        e_ts = float(ex_b.get("trim_start_beats", 0.0) or 0.0)
                        e_src_b = float(Decimal(str(en.payload.get("length_bars", 4)))) * beats_per_bar(str(en.payload.get("time_sig") or "4/4"))
                        e_te = e_src_b if ex_b.get("trim_end_beats") is None else float(ex_b["trim_end_beats"])
                        e_dur = max(0.25, (e_te - e_ts) * float(ex_b.get("time_scale", 1.0) or 1.0))
                        sb = max(sb, float(ex_b.get("start_beat", 0.0)) + e_dur)
            new_blk: dict[str, Any] = {
                "block_id": new_blk_id,
                "phrase_id": pid,
                "start_beat": round(sb, 4),
                "transpose": max(-36, min(36, int(kw.get("transpose", "0")))),
                "diatonic_shift": max(-14, min(14, int(kw.get("diatonic_shift", "0")))),
            }
            if "trim_start" in kw or "trim_start_beats" in kw:
                new_blk["trim_start_beats"] = max(0.0, round(float(kw.get("trim_start", kw.get("trim_start_beats"))), 4))
            if "trim_end" in kw or "trim_end_beats" in kw:
                raw_te = str(kw.get("trim_end", kw.get("trim_end_beats"))).strip().lower()
                new_blk["trim_end_beats"] = None if raw_te in ("", "none", "null") else max(0.25, round(float(raw_te), 4))
            if "invert" in kw:
                new_blk["invert"] = str(kw["invert"]).strip().lower() not in ("0", "false", "no", "")
            if "invert_diatonic" in kw:
                new_blk["invert_diatonic"] = str(kw["invert_diatonic"]).strip().lower() not in ("0", "false", "no", "")
            if "retrograde" in kw:
                new_blk["retrograde"] = str(kw["retrograde"]).strip().lower() not in ("0", "false", "no", "")
            if "time_scale" in kw:
                new_blk["time_scale"] = max(0.25, min(4.0, round(float(kw["time_scale"]), 4)))
            if "arp" in kw or "arp_pattern" in kw:
                raw_arp = str(kw.get("arp", kw.get("arp_pattern"))).strip().lower()
                new_blk["arp_pattern"] = "" if raw_arp in ("", "none", "off", "null") else raw_arp
            if "arp_rate" in kw:
                new_blk["arp_rate"] = max(0.0625, min(2.0, round(float(kw["arp_rate"]), 4)))
            if "harm" in kw or "harm_degree" in kw:
                new_blk["harm_degree"] = int(kw.get("harm", kw.get("harm_degree")))
            if "mute" in kw:
                new_blk["mute"] = str(kw["mute"]).strip().lower() not in ("0", "false", "no", "")
            blocks.append(new_blk)
            res = c.command_update_procedural_phrase({"node_id": bid, "params": {"blocks": blocks}})
            res["block_id"] = new_blk_id
            self._call_hook("on_graph_changed")
            canon = format_command("lab.add_block", bid, phrase=pid, beat=round(sb, 4), transpose=new_blk["transpose"], diatonic_shift=new_blk["diatonic_shift"])
            return f"Added block `{new_blk_id}` ({pid}) at beat {sb:g}", res, True, canon

        if v == "lab.update_block":
            if len(args) < 1:
                raise ValueError("Usage: lab.update_block <board_id> block_id=<bid> [beat=...] [transpose=...] [diatonic_shift=...] [trim_start=...] [trim_end=...] [invert=...] [retrograde=...] [time_scale=...] [arp=...] [harm=...] [mute=...]")
            bid = self._resolve_node_ref(args[0])
            bnode = g.get(bid)
            if bnode.kind != "phrase" or not isinstance(bnode.origin, Derivation) or bnode.origin.command != "phrase.arrange":
                raise TypeError(f"Expected `phrase.arrange` board node, got `{bid}`")
            blk_id = kw.get("block_id") or (args[1] if len(args) >= 2 else "")
            blocks = [dict(b) for b in (bnode.origin.params.get("blocks") or ())]
            tgt = next((b for b in blocks if str(b.get("block_id")) == blk_id), None)
            if tgt is None:
                raise LookupError(f"Block `{blk_id}` not found on board `{bid}`")
            if "beat" in kw or "start_beat" in kw:
                tgt["start_beat"] = max(0.0, round(float(kw.get("beat", kw.get("start_beat"))), 4))
            if "transpose" in kw:
                tgt["transpose"] = max(-36, min(36, int(kw["transpose"])))
            if "diatonic_shift" in kw:
                tgt["diatonic_shift"] = max(-14, min(14, int(kw["diatonic_shift"])))
            if "trim_start" in kw or "trim_start_beats" in kw:
                tgt["trim_start_beats"] = max(0.0, round(float(kw.get("trim_start", kw.get("trim_start_beats"))), 4))
            if "trim_end" in kw or "trim_end_beats" in kw:
                raw_te = str(kw.get("trim_end", kw.get("trim_end_beats"))).strip()
                tgt["trim_end_beats"] = None if raw_te.lower() in ("", "none") else round(float(raw_te), 4)
            if "invert" in kw:
                tgt["invert"] = _as_bool(kw["invert"], False)
            if "invert_diatonic" in kw:
                tgt["invert_diatonic"] = _as_bool(kw["invert_diatonic"], True)
            if "retrograde" in kw:
                tgt["retrograde"] = _as_bool(kw["retrograde"], False)
            if "time_scale" in kw:
                tgt["time_scale"] = max(0.25, min(4.0, round(float(kw["time_scale"]), 4)))
            if "arp" in kw or "arp_pattern" in kw:
                raw_a = str(kw.get("arp", kw.get("arp_pattern"))).strip().lower()
                tgt["arp_pattern"] = "" if raw_a in ("", "none", "off") else raw_a
            if "arp_rate" in kw:
                tgt["arp_rate"] = max(0.125, min(4.0, round(float(kw["arp_rate"]), 4)))
            if "harm" in kw or "harm_degree" in kw:
                tgt["harm_degree"] = max(-12, min(12, int(kw.get("harm", kw.get("harm_degree")))))
            if "vel" in kw or "velocity_scale" in kw:
                tgt["velocity_scale"] = max(0.2, min(1.5, round(float(kw.get("vel", kw.get("velocity_scale"))), 3)))
            if "mute" in kw:
                tgt["mute"] = _as_bool(kw["mute"], False)
            res = c.command_update_procedural_phrase({"node_id": bid, "params": {"blocks": blocks}})
            self._call_hook("on_graph_changed")
            canon = format_command("lab.update_block", bid, **kw)
            return f"Updated block `{blk_id}` on {bid}", res, True, canon

        if v == "lab.dup_block":
            if len(args) < 1:
                raise ValueError("Usage: lab.dup_block <board_id> block_id=<bid> [beat=...]")
            bid = self._resolve_node_ref(args[0])
            bnode = g.get(bid)
            if bnode.kind != "phrase" or not isinstance(bnode.origin, Derivation) or bnode.origin.command != "phrase.arrange":
                raise TypeError(f"Expected `phrase.arrange` board node, got `{bid}`")
            blk_id = kw.get("block_id") or (args[1] if len(args) >= 2 else "")
            blocks = [dict(b) for b in (bnode.origin.params.get("blocks") or ())]
            src_b = next((b for b in blocks if str(b.get("block_id")) == blk_id), None)
            if src_b is None:
                raise LookupError(f"Block `{blk_id}` not found on board `{bid}`")
            used = {str(b.get("block_id")) for b in blocks}
            n_i = len(blocks) + 1
            while f"b{n_i}" in used:
                n_i += 1
            dup = dict(src_b)
            dup["block_id"] = f"b{n_i}"
            if "beat" in kw:
                dup["start_beat"] = max(0.0, round(float(kw["beat"]), 4))
            else:
                ep = str(src_b.get("phrase_id") or "")
                en = g.get(ep) if ep in g else None
                e_ts = float(src_b.get("trim_start_beats", 0.0) or 0.0)
                e_src_b = float(Decimal(str(en.payload.get("length_bars", 4)))) * beats_per_bar(str(en.payload.get("time_sig") or "4/4")) if en else 4.0
                e_te = e_src_b if src_b.get("trim_end_beats") is None else float(src_b["trim_end_beats"])
                e_dur = max(0.25, (e_te - e_ts) * float(src_b.get("time_scale", 1.0) or 1.0))
                dup["start_beat"] = round(float(src_b.get("start_beat", 0.0)) + e_dur, 4)
            blocks.append(dup)
            res = c.command_update_procedural_phrase({"node_id": bid, "params": {"blocks": blocks}})
            res["block_id"] = dup["block_id"]
            self._call_hook("on_graph_changed")
            canon = format_command("lab.dup_block", bid, block_id=blk_id, beat=dup["start_beat"])
            return f"Duplicated `{blk_id}` -> `{dup['block_id']}` at beat {dup['start_beat']:g}", res, True, canon

        if v == "lab.split_block":
            if len(args) < 1:
                raise ValueError("Usage: lab.split_block <board_id> block_id=<bid> [beat=...]")
            bid = self._resolve_node_ref(args[0])
            bnode = g.get(bid)
            if bnode.kind != "phrase" or not isinstance(bnode.origin, Derivation) or bnode.origin.command != "phrase.arrange":
                raise TypeError(f"Expected `phrase.arrange` board node, got `{bid}`")
            blk_id = kw.get("block_id") or (args[1] if len(args) >= 2 else "")
            blocks = [dict(b) for b in (bnode.origin.params.get("blocks") or ())]
            idx_s = next((i for i, b in enumerate(blocks) if str(b.get("block_id")) == blk_id), -1)
            if idx_s < 0:
                raise LookupError(f"Block `{blk_id}` not found on board `{bid}`")
            src_b = blocks[idx_s]
            ep = str(src_b.get("phrase_id") or "")
            en = g.get(ep)
            src_total = float(Decimal(str(en.payload.get("length_bars", 4)))) * beats_per_bar(str(en.payload.get("time_sig") or "4/4"))
            ts_b = float(src_b.get("trim_start_beats", 0.0) or 0.0)
            te_b = src_total if src_b.get("trim_end_beats") is None else min(src_total, float(src_b["trim_end_beats"]))
            t_sc = float(src_b.get("time_scale", 1.0) or 1.0)
            fx_dur_mul = 1.0
            for fx_m in src_b.get("fx") or ():
                if not fx_m.get("enabled", True):
                    continue
                if fx_m.get("kind") == "time_scale":
                    fx_dur_mul *= max(0.25, float((fx_m.get("params") or {}).get("factor", 1.0) or 1.0))
                elif fx_m.get("kind") == "repeat":
                    fx_dur_mul *= max(1, int((fx_m.get("params") or {}).get("times", 2) or 2))
            eff_scale = t_sc * fx_dur_mul
            b_start = float(src_b.get("start_beat", 0.0))
            b_dur = max(0.25, (te_b - ts_b) * eff_scale)
            split_b = float(kw["beat"]) if "beat" in kw else (b_start + b_dur * 0.5)
            if not (b_start + 0.125 < split_b < b_start + b_dur - 0.125):
                raise ValueError(f"Split beat {split_b:g} must lie strictly inside block [{b_start:g}, {b_start + b_dur:g}]")
            cut_src = round(ts_b + (split_b - b_start) / max(0.125, eff_scale), 4)
            cut_src = max(ts_b + 0.125, min(te_b - 0.125, cut_src))
            used = {str(b.get("block_id")) for b in blocks}
            n_i = len(blocks) + 1
            while f"b{n_i}" in used:
                n_i += 1
            import copy as _copy
            left_b = _copy.deepcopy(src_b)
            left_b["trim_end_beats"] = cut_src
            right_b = _copy.deepcopy(src_b)
            right_b["block_id"] = f"b{n_i}"
            right_b["start_beat"] = round(split_b, 4)
            right_b["trim_start_beats"] = cut_src
            blocks[idx_s] = left_b
            blocks.insert(idx_s + 1, right_b)
            res = c.command_update_procedural_phrase({"node_id": bid, "params": {"blocks": blocks}})
            res["right_block_id"] = right_b["block_id"]
            self._call_hook("on_graph_changed")
            canon = format_command("lab.split_block", bid, block_id=blk_id, beat=round(split_b, 4))
            return f"Split `{blk_id}` at beat {split_b:g} -> `{right_b['block_id']}`", res, True, canon

        if v == "lab.delete_block":
            if len(args) < 1:
                raise ValueError("Usage: lab.delete_block <board_id> block_id=<bid>")
            bid = self._resolve_node_ref(args[0])
            bnode = g.get(bid)
            if bnode.kind != "phrase" or not isinstance(bnode.origin, Derivation) or bnode.origin.command != "phrase.arrange":
                raise TypeError(f"Expected `phrase.arrange` board node, got `{bid}`")
            blk_id = kw.get("block_id") or (args[1] if len(args) >= 2 else "")
            blocks = [dict(b) for b in (bnode.origin.params.get("blocks") or ()) if str(b.get("block_id")) != blk_id]
            res = c.command_update_procedural_phrase({"node_id": bid, "params": {"blocks": blocks}})
            self._call_hook("on_graph_changed")
            canon = format_command("lab.delete_block", bid, block_id=blk_id)
            return f"Removed block `{blk_id}` from {bid}", res, True, canon

        if v == "phrase.voicing":
            if len(args) < 1:
                raise ValueError("Usage: phrase.voicing <phrase_id> [shape=open] [octaves=0] [bass_oct=0] [top_oct=0] [name=...]")
            pid = self._resolve_node_ref(args[0])
            sh = kw.get("shape", "open")
            octs = kw.get("octaves", "0")
            boct = int(kw.get("bass_oct", "0"))
            toct = int(kw.get("top_oct", "0"))
            res = c.command_procedural_phrase("voicing", {
                "phrase_id": pid,
                "shape": sh,
                "octaves": octs,
                "bass_oct": boct,
                "top_oct": toct,
                "name": kw.get("name", ""),
            })
            self._call_hook("on_graph_changed")
            canon = format_command("phrase.voicing", pid, shape=sh, octaves=octs, bass_oct=boct, top_oct=toct)
            return f"Voiced `{pid}` ({sh})", res, True, canon

        if v in ("lab.fx_add", "lab.fx_update", "lab.fx_move", "lab.fx_delete"):
            import copy as _copy
            from core import default_block_fx_module, normalize_block_fx_module

            if len(args) < 1:
                raise ValueError(f"Usage: {v} <board_id> block_id=<bid> ...")
            bid = self._resolve_node_ref(args[0])
            bnode = g.get(bid)
            if bnode.kind != "phrase" or not isinstance(bnode.origin, Derivation) or bnode.origin.command != "phrase.arrange":
                raise TypeError(f"Expected `phrase.arrange` board node, got `{bid}`")
            blk_id = kw.get("block_id") or (args[1] if len(args) >= 2 else "")
            blocks = _copy.deepcopy(list(bnode.origin.params.get("blocks") or ()))
            tgt = next((b for b in blocks if str(b.get("block_id")) == blk_id), None)
            if tgt is None:
                raise LookupError(f"Block `{blk_id}` not found on board `{bid}`")
            fx_list = [dict(m) for m in (tgt.get("fx") or ())]

            def _apply_fx_kw(mod: dict[str, Any], kws: Mapping[str, str]) -> dict[str, Any]:
                kind_m = str(mod["kind"])
                mp = dict(mod.get("params") or {})
                if "enabled" in kws:
                    mod["enabled"] = _as_bool(kws.get("enabled"), True)
                if kind_m == "voicing":
                    if "shape" in kws:
                        mp["shape"] = str(kws["shape"]).strip().lower()
                    if "octaves" in kws:
                        mp["octaves"] = str(kws["octaves"])
                    if "bass_oct" in kws:
                        mp["bass_oct"] = int(kws["bass_oct"])
                    if "top_oct" in kws:
                        mp["top_oct"] = int(kws["top_oct"])
                elif kind_m == "arp":
                    if "pattern" in kws:
                        mp["pattern"] = str(kws["pattern"]).strip().lower()
                    if "rate" in kws:
                        mp["rate"] = float(kws["rate"])
                    if "octaves" in kws:
                        mp["octaves"] = int(kws["octaves"])
                    if "gate" in kws:
                        mp["gate"] = float(kws["gate"])
                    if "seed" in kws:
                        mp["seed"] = int(kws["seed"])
                elif kind_m == "rhythm":
                    if "phrase_id" in kws or "phrase" in kws:
                        raw_rp = kws.get("phrase_id", kws.get("phrase", "")).strip()
                        mp["phrase_id"] = self._resolve_node_ref(raw_rp) if raw_rp else ""
                    if "mode" in kws:
                        mp["mode"] = str(kws["mode"]).strip().lower()
                elif kind_m == "harmonize":
                    if "degree" in kws:
                        mp["degree"] = int(kws["degree"])
                    if "include_source" in kws:
                        mp["include_source"] = _as_bool(kws.get("include_source"), True)
                elif kind_m == "invert":
                    if "diatonic" in kws:
                        mp["diatonic"] = _as_bool(kws.get("diatonic"), True)
                elif kind_m == "time_scale":
                    if "factor" in kws:
                        mp["factor"] = float(kws["factor"])
                elif kind_m == "repeat":
                    if "times" in kws:
                        mp["times"] = int(kws["times"])
                elif kind_m == "humanize":
                    if "timing" in kws:
                        mp["timing"] = float(kws["timing"])
                    if "vel" in kws:
                        mp["vel"] = int(kws["vel"])
                    if "seed" in kws:
                        mp["seed"] = int(kws["seed"])
                elif kind_m == "transpose":
                    if "semitones" in kws:
                        mp["semitones"] = int(kws["semitones"])
                    if "diatonic" in kws:
                        mp["diatonic"] = int(kws["diatonic"])
                elif kind_m == "swing":
                    if "amount" in kws:
                        mp["amount"] = max(0.50, min(0.75, round(float(kws["amount"]), 3)))
                    if "grid_beats" in kws:
                        mp["grid_beats"] = max(0.125, min(2.0, round(float(kws["grid_beats"]), 4)))
                elif kind_m == "follow_chords":
                    if "phrase_id" in kws or "phrase" in kws or "chords" in kws:
                        raw_cp = kws.get("phrase_id", kws.get("phrase", kws.get("chords", ""))).strip()
                        mp["phrase_id"] = self._resolve_node_ref(raw_cp) if raw_cp else ""
                    if "mode" in kws:
                        mp["mode"] = str(kws["mode"]).strip().lower()
                mod["params"] = mp
                return normalize_block_fx_module(mod, fallback_id=str(mod.get("id") or "fx1"))

            if v == "lab.fx_add":
                kind_new = str(kw.get("kind") or "").strip().lower()
                used_f = {str(m.get("id")) for m in fx_list}
                fi = len(fx_list) + 1
                while f"fx{fi}" in used_f:
                    fi += 1
                fid = kw.get("fx_id") or f"fx{fi}"
                mod_new = _apply_fx_kw(default_block_fx_module(kind_new, fx_id=fid), kw)
                fx_list.append(mod_new)
                tgt["fx"] = fx_list
                res = c.command_update_procedural_phrase({"node_id": bid, "params": {"blocks": blocks}})
                res["fx_id"] = mod_new["id"]
                self._call_hook("on_graph_changed")
                return f"Added `{kind_new}` FX to `{blk_id}`", res, True, format_command("lab.fx_add", bid, block_id=blk_id, kind=kind_new)

            fid = str(kw.get("fx_id") or "")
            f_idx = next((i for i, m in enumerate(fx_list) if str(m.get("id")) == fid), -1)
            if f_idx < 0:
                raise LookupError(f"FX module `{fid}` not found on block `{blk_id}`")

            if v == "lab.fx_update":
                fx_list[f_idx] = _apply_fx_kw(fx_list[f_idx], kw)
                tgt["fx"] = fx_list
                res = c.command_update_procedural_phrase({"node_id": bid, "params": {"blocks": blocks}})
                self._call_hook("on_graph_changed")
                return f"Updated FX `{fid}` on `{blk_id}`", res, True, format_command("lab.fx_update", bid, block_id=blk_id, fx_id=fid)

            if v == "lab.fx_move":
                d_str = str(kw.get("dir") or "up").strip().lower()
                new_i = max(0, min(len(fx_list) - 1, f_idx + (-1 if d_str == "up" else 1)))
                if new_i != f_idx:
                    fx_list[f_idx], fx_list[new_i] = fx_list[new_i], fx_list[f_idx]
                    tgt["fx"] = fx_list
                    res = c.command_update_procedural_phrase({"node_id": bid, "params": {"blocks": blocks}})
                    self._call_hook("on_graph_changed")
                    return f"Moved FX `{fid}` {d_str}", res, True, format_command("lab.fx_move", bid, block_id=blk_id, fx_id=fid, dir=d_str)
                return f"FX `{fid}` already at edge", {"node": {"id": bid}}, False, format_command("lab.fx_move", bid, block_id=blk_id, fx_id=fid, dir=d_str)

            # lab.fx_delete
            fx_list.pop(f_idx)
            if fx_list:
                tgt["fx"] = fx_list
            else:
                tgt.pop("fx", None)
            res = c.command_update_procedural_phrase({"node_id": bid, "params": {"blocks": blocks}})
            self._call_hook("on_graph_changed")
            return f"Removed FX `{fid}` from `{blk_id}`", res, True, format_command("lab.fx_delete", bid, block_id=blk_id, fx_id=fid)

        if v == "lab.set_bars":
            if len(args) < 1:
                raise ValueError("Usage: lab.set_bars <board_id> bars=<n>")
            bid = self._resolve_node_ref(args[0])
            bars_v = max(1.0, min(128.0, float(kw.get("bars", args[1] if len(args) >= 2 else "8"))))
            res = c.command_update_procedural_phrase({"node_id": bid, "params": {"length_bars": bars_v}})
            self._call_hook("on_graph_changed")
            canon = format_command("lab.set_bars", bid, bars=bars_v)
            return f"Set board `{bid}` length to {bars_v:g} bars", res, True, canon

        if v == "key.detect":
            if len(args) < 1:
                raise ValueError("Usage: key.detect <phrase_id> [bind=true]")
            pid = self._resolve_node_ref(args[0])
            bind = _as_bool(kw.get("bind"), True)
            res = c.command_detect_key({"phrase_id": pid, "bind_project_key": bind})
            canon = format_command("key.detect", pid, bind=bind)
            return f"Detected key: {res['key']}", res, True, canon

        # ---- Composer ----
        if v == "phrase.create":
            name = kw.get("name") or (args[0] if args else f"Phrase {len(g.nodes(kind='phrase')) + 1}")
            bars = float(kw.get("bars", "4"))
            lyrics = kw.get("lyrics", "")
            node_id = kw.get("node_id")
            res = c.create_node({
                "kind": "phrase",
                "node_id": node_id,
                "name": name,
                "label": name,
                "payload": {
                    "name": name,
                    "length_bars": bars,
                    "notes": [],
                    "lyrics_text": lyrics,
                    "language": kw.get("language", "fi"),
                },
            })
            created_id = str(res["node"]["id"])
            self._call_hook("on_node_selected", created_id)
            canon = format_command(
                "phrase.create",
                name=name,
                bars=int(bars) if bars.is_integer() else bars,
                node_id=created_id,
            )
            return f"Created phrase {name} ({created_id})", res, True, canon

        if v == "note.add":
            if len(args) < 1:
                raise ValueError("Usage: note.add <phrase_id> beat=0 dur=0.5 pitch=60 [vel=96]")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            beat = float(kw.get("beat", "0"))
            dur = float(kw.get("dur", "0.5"))
            pitch = int(kw.get("pitch", "60"))
            vel = int(kw.get("vel", "96"))
            syl = kw.get("syllable", "")
            p = phrase.payload_copy()
            notes = list(p.get("notes") or [])
            nt: dict[str, Any] = {"start_beat": beat, "dur_beats": dur, "pitch": pitch, "velocity": vel}
            if syl:
                nt["syllable"] = syl
            notes.append(nt)
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            canon = format_command("note.add", pid, beat=beat, dur=dur, pitch=pitch, vel=vel)
            return f"Added note pitch={pitch} @ beat {beat:g}", {"index": len(notes) - 1, **res}, True, canon

        if v == "step.toggle":
            if len(args) < 1:
                raise ValueError("Usage: step.toggle <phrase_id> pitch=36 beat=0 [dur=0.25] [vel=104] [cycle=true]")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
            pitch = int(kw.get("pitch", "36"))
            if not (0 <= pitch <= 127):
                raise ValueError(f"MIDI pitch must be in 0..127, got {pitch}")
            beat = round(float(kw.get("beat", "0")), 4)
            if beat < 0.0:
                raise ValueError(f"Step beat must be >= 0, got {beat}")
            dur = round(float(kw.get("dur", "0.25")), 4)
            if dur <= 0.0:
                raise ValueError(f"Step duration must be > 0, got {dur}")
            vel = max(1, min(127, int(kw.get("vel", "104"))))
            cycle = kw.get("cycle", "true").strip().lower() not in ("0", "false", "no")

            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            hit_idx = -1
            for idx_n, n in enumerate(notes):
                if int(n.get("pitch", -1)) == pitch and abs(float(Decimal(str(n.get("start_beat", 0)))) - beat) < 0.04:
                    hit_idx = idx_n
                    break

            action = "added"
            out_vel = vel
            if hit_idx >= 0:
                if not cycle:
                    notes.pop(hit_idx)
                    action = "off"
                    out_vel = 0
                else:
                    cur_v = int(notes[hit_idx].get("velocity", 104))
                    if 80 <= cur_v <= 115:
                        notes[hit_idx]["velocity"] = 125
                        action = "accent"
                        out_vel = 125
                    elif cur_v > 115:
                        notes[hit_idx]["velocity"] = 56
                        action = "ghost"
                        out_vel = 56
                    else:
                        notes.pop(hit_idx)
                        action = "off"
                        out_vel = 0
            else:
                notes.append({"start_beat": beat, "dur_beats": dur, "pitch": pitch, "velocity": vel})
                action = "on"
                out_vel = vel

            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            canon = format_command("step.toggle", pid, pitch=pitch, beat=beat, dur=dur, vel=vel, cycle=cycle)
            return f"Step p={pitch} @ {beat:g} -> {action}", {"action": action, "velocity": out_vel, "count": len(notes), **res}, True, canon

        if v == "step.clear_row":
            if len(args) < 1:
                raise ValueError("Usage: step.clear_row <phrase_id> pitch=36 [bar=0]")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
            pitch = int(kw.get("pitch", "36"))
            bar_filter = int(kw["bar"]) if "bar" in kw else None
            p = phrase.payload_copy()
            bpb = beats_per_bar(p.get("time_sig", "4/4"))
            orig_notes = [dict(n) for n in (p.get("notes") or [])]
            kept: list[dict[str, Any]] = []
            removed = 0
            for n in orig_notes:
                npitch = int(n.get("pitch", -1))
                nbeat = float(Decimal(str(n.get("start_beat", 0))))
                in_bar = True if bar_filter is None else (bar_filter * bpb - 1e-4 <= nbeat < (bar_filter + 1) * bpb - 1e-4)
                if npitch == pitch and in_bar:
                    removed += 1
                else:
                    kept.append(n)
            p["notes"] = kept
            res = c.update_node(pid, {"payload": p})
            canon = format_command("step.clear_row", pid, pitch=pitch, bar=bar_filter)
            return f"Cleared {removed} step(s) on pitch={pitch}", {"removed": removed, "count": len(kept), **res}, True, canon

        if v == "note.move":
            if len(args) < 1:
                raise ValueError("Usage: note.move <phrase_id> idx=0 beat=1.0 pitch=62")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            idx = int(kw["idx"])
            beat = float(kw["beat"])
            pitch = int(kw["pitch"])
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            if not (0 <= idx < len(notes)):
                raise IndexError(f"Note index {idx} out of range (0..{len(notes) - 1})")
            notes[idx]["start_beat"] = beat
            notes[idx]["pitch"] = pitch
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            canon = format_command("note.move", pid, idx=idx, beat=beat, pitch=pitch)
            return f"Moved note #{idx} -> beat {beat:g}, pitch {pitch}", res, True, canon

        if v == "note.resize":
            if len(args) < 1:
                raise ValueError("Usage: note.resize <phrase_id> idx=0 dur=1.5")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            idx = int(kw["idx"])
            dur = float(kw["dur"])
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            if not (0 <= idx < len(notes)):
                raise IndexError(f"Note index {idx} out of range")
            notes[idx]["dur_beats"] = dur
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            canon = format_command("note.resize", pid, idx=idx, dur=dur)
            return f"Resized note #{idx} -> dur {dur:g}", res, True, canon

        if v == "note.delete":
            if len(args) < 1:
                raise ValueError("Usage: note.delete <phrase_id> idx=0")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            idx = int(kw["idx"])
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            if not (0 <= idx < len(notes)):
                raise IndexError(f"Note index {idx} out of range")
            notes.pop(idx)
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            canon = format_command("note.delete", pid, idx=idx)
            return f"Deleted note #{idx}", res, True, canon

        if v == "phrase.set_bars":
            if len(args) < 2:
                raise ValueError("Usage: phrase.set_bars <phrase_id> <bars>")
            pid = self._resolve_node_ref(args[0])
            bars = float(args[1])
            if not (1.0 <= bars <= 64.0):
                raise ValueError(f"Phrase length_bars must be in [1, 64], got {bars}")
            phrase = g.get(pid)
            p = phrase.payload_copy()
            p["length_bars"] = int(bars) if bars.is_integer() else bars
            res = c.update_node(pid, {"payload": p})
            return f"Phrase length = {p['length_bars']} bars", res, True, format_command("phrase.set_bars", pid, p["length_bars"])

        if v == "phrase.set_meter":
            if len(args) < 2:
                raise ValueError("Usage: phrase.set_meter <phrase_id> <num/den>")
            pid = self._resolve_node_ref(args[0])
            ts = canonical_time_sig(args[1])
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
            if not phrase.is_editable:
                raise ValueError(f"Phrase `{pid}` is derived/immutable — thaw it first")
            p = phrase.payload_copy()
            if ts == "4/4":
                p.pop("time_sig", None)
            else:
                p["time_sig"] = ts
            res = c.update_node(pid, {"payload": p})
            return f"Phrase meter = {ts}", res, True, format_command("phrase.set_meter", pid, ts)

        if v == "note.move_many":
            if len(args) < 1 or "indices" not in kw:
                raise ValueError("Usage: note.move_many <phrase_id> indices=0,1 dbeat=1.0 dpitch=0")
            pid = self._resolve_node_ref(args[0])
            idxs = _parse_indices(kw["indices"])
            dbeat = float(kw.get("dbeat", "0"))
            dpitch = int(kw.get("dpitch", "0"))
            phrase = g.get(pid)
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            if not idxs:
                raise ValueError("No note indices specified")
            min_b = min(float(notes[i].get("start_beat", 0.0)) for i in idxs if 0 <= i < len(notes))
            eff_db = max(-min_b, dbeat)
            for i in idxs:
                if 0 <= i < len(notes):
                    notes[i]["start_beat"] = max(0.0, round((float(notes[i].get("start_beat", 0.0)) + eff_db) * 16.0) / 16.0)
                    notes[i]["pitch"] = max(0, min(127, int(notes[i].get("pitch", 60)) + dpitch))
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            canon = format_command("note.move_many", pid, indices=",".join(str(i) for i in idxs), dbeat=eff_db, dpitch=dpitch)
            return f"Moved {len(idxs)} note(s)", res, True, canon

        if v == "note.delete_many":
            if len(args) < 1 or "indices" not in kw:
                raise ValueError("Usage: note.delete_many <phrase_id> indices=0,1")
            pid = self._resolve_node_ref(args[0])
            idxs = _parse_indices(kw["indices"])
            phrase = g.get(pid)
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            idx_set = {i for i in idxs if 0 <= i < len(notes)}
            if not idx_set:
                raise IndexError("No valid note indices to delete")
            p["notes"] = [n for i, n in enumerate(notes) if i not in idx_set]
            res = c.update_node(pid, {"payload": p})
            canon = format_command("note.delete_many", pid, indices=",".join(str(i) for i in sorted(idx_set)))
            return f"Deleted {len(idx_set)} note(s)", res, True, canon

        if v == "note.transpose":
            if len(args) < 1 or "semitones" not in kw:
                raise ValueError("Usage: note.transpose <phrase_id> semitones=12 [indices=0,1]")
            pid = self._resolve_node_ref(args[0])
            semi = int(kw["semitones"])
            phrase = g.get(pid)
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            target_idxs = _parse_indices(kw["indices"]) if kw.get("indices") else list(range(len(notes)))
            for i in target_idxs:
                if 0 <= i < len(notes):
                    notes[i]["pitch"] = max(0, min(127, int(notes[i].get("pitch", 60)) + semi))
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            sign = "+" if semi >= 0 else ""
            canon = format_command("note.transpose", pid, semitones=semi, indices=kw.get("indices"))
            return f"Transposed {len(target_idxs)} note(s) by {sign}{semi}st", res, True, canon

        if v in ("note.set_shell", "note.toggle_shell"):
            if len(args) < 1 or ("idx" not in kw and "indices" not in kw) or "type" not in kw:
                raise ValueError(f"Usage: {v} <phrase_id> idx=0[,1] type=slide|vibrato|tremolo|volume|swell|accent|staccato [param=val ...]")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
            idxs = _parse_indices(str(kw.get("indices", kw.get("idx", ""))))
            st = str(kw["type"]).strip().lower()
            if st not in NOTE_SHELL_SPECS:
                raise ValueError(f"Unknown note shell type `{st}` (valid: {', '.join(NOTE_SHELL_SPECS)})")
            overrides: dict[str, Any] = {}
            for k, val in kw.items():
                if k in ("idx", "indices", "type"):
                    continue
                overrides[k] = val
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            valid_idxs = [i for i in idxs if 0 <= i < len(notes)]
            if not valid_idxs:
                raise IndexError("No valid note indices specified")
            # For multi-select toggle: if ALL selected wear it (and no overrides), remove from all; else apply to all
            if v == "note.toggle_shell" and not overrides:
                all_have = all(find_note_shell(notes[i].get("shells"), st) is not None for i in valid_idxs)
                for i in valid_idxs:
                    cur = list(notes[i].get("shells") or [])
                    nxt = remove_note_shell(cur, st) if all_have else apply_note_shell(cur, st)
                    if nxt:
                        notes[i]["shells"] = nxt
                    else:
                        notes[i].pop("shells", None)
                verb_txt = "Removed" if all_have else "Applied"
            else:
                for i in valid_idxs:
                    cur = list(notes[i].get("shells") or [])
                    nxt = apply_note_shell(cur, st, **overrides) if v == "note.set_shell" else toggle_note_shell(cur, st, **overrides)
                    if nxt:
                        notes[i]["shells"] = nxt
                    else:
                        notes[i].pop("shells", None)
                verb_txt = "Set"
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            idx_s = ",".join(str(i) for i in valid_idxs)
            canon = format_command(v, pid, idx=idx_s, type=st, **overrides)
            return f"{verb_txt} `{st}` shell on {len(valid_idxs)} note(s)", res, True, canon

        if v == "note.remove_shell":
            if len(args) < 1 or ("idx" not in kw and "indices" not in kw) or "type" not in kw:
                raise ValueError("Usage: note.remove_shell <phrase_id> idx=0[,1] type=slide")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            idxs = _parse_indices(str(kw.get("indices", kw.get("idx", ""))))
            st = str(kw["type"]).strip().lower()
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            valid_idxs = [i for i in idxs if 0 <= i < len(notes)]
            if not valid_idxs:
                raise IndexError("No valid note indices specified")
            for i in valid_idxs:
                nxt = remove_note_shell(notes[i].get("shells"), st)
                if nxt:
                    notes[i]["shells"] = nxt
                else:
                    notes[i].pop("shells", None)
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            idx_s = ",".join(str(i) for i in valid_idxs)
            return f"Removed `{st}` shell from {len(valid_idxs)} note(s)", res, True, format_command("note.remove_shell", pid, idx=idx_s, type=st)

        if v == "note.clear_shells":
            if len(args) < 1 or ("idx" not in kw and "indices" not in kw):
                raise ValueError("Usage: note.clear_shells <phrase_id> idx=0[,1]")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            idxs = _parse_indices(str(kw.get("indices", kw.get("idx", ""))))
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            valid_idxs = [i for i in idxs if 0 <= i < len(notes)]
            if not valid_idxs:
                raise IndexError("No valid note indices specified")
            for i in valid_idxs:
                notes[i].pop("shells", None)
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            idx_s = ",".join(str(i) for i in valid_idxs)
            return f"Cleared shells on {len(valid_idxs)} note(s)", res, True, format_command("note.clear_shells", pid, idx=idx_s)

        if v == "note.set_slide":
            if len(args) < 1 or ("idx" not in kw and "indices" not in kw):
                raise ValueError("Usage: note.set_slide <phrase_id> idx=0 [in_st=-2] [in_beats=0.25] [out_st=0] [out_beats=0.25] [curve=smooth]")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            idxs = _parse_indices(str(kw.get("indices", kw.get("idx", ""))))
            slide_kw = {k: kw[k] for k in ("in_st", "in_beats", "out_st", "out_beats", "curve") if k in kw}
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            valid_idxs = [i for i in idxs if 0 <= i < len(notes)]
            if not valid_idxs:
                raise IndexError("No valid note indices specified")
            for i in valid_idxs:
                notes[i]["shells"] = apply_note_shell(notes[i].get("shells"), "slide", **slide_kw)
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            idx_s = ",".join(str(i) for i in valid_idxs)
            return f"Updated slide on {len(valid_idxs)} note(s)", res, True, format_command("note.set_slide", pid, idx=idx_s, **slide_kw)

        if v == "note.paste":
            if len(args) < 1 or "notes_json" not in kw:
                raise ValueError("Usage: note.paste <phrase_id> notes_json=<json> [offset_beat=0]")
            pid = self._resolve_node_ref(args[0])
            raw_list = json.loads(kw["notes_json"])
            if not isinstance(raw_list, list) or not raw_list:
                raise ValueError("`notes_json` must be a non-empty JSON list of note dicts")
            offset_b = float(kw.get("offset_beat", "0"))
            phrase = g.get(pid)
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            start_idx = len(notes)
            for item in raw_list:
                nt = dict(item)
                nt["start_beat"] = max(0.0, float(nt.get("start_beat", 0.0)) + offset_b)
                nt["dur_beats"] = max(0.0625, float(nt.get("dur_beats", nt.get("duration_beats", 0.5))))
                nt["pitch"] = max(0, min(127, int(nt.get("pitch", 60))))
                nt["velocity"] = max(1, min(127, int(nt.get("velocity", 96))))
                notes.append(nt)
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p})
            new_idxs = list(range(start_idx, len(notes)))
            canon = format_command("note.paste", pid, notes_json=kw["notes_json"], offset_beat=offset_b)
            return f"Pasted {len(new_idxs)} note(s)", {"indices": new_idxs, **res}, True, canon

        if v == "lyrics.set":
            if len(args) < 2:
                raise ValueError("Usage: lyrics.set <phrase_id> <text>")
            pid = self._resolve_node_ref(args[0])
            text = args[1]
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"`lyrics.set` expects a `phrase` node, got `{phrase.kind}` ({pid})")
            lnid = phrase.payload.get("lyrics_node_id")
            if lnid and str(lnid) in g and g.get(str(lnid)).is_editable:
                ln = g.get(str(lnid))
                lp = ln.payload_copy()
                lp["value"] = text
                res = c.update_node(ln.id, {"payload": lp})
                with c._lock:
                    casc = c.runner.cascade_stale_procedural_phrases(c.graph, ln.id)
                    if casc:
                        c._save()
                        res = {**res, "cascaded_ids": list(casc), "state": c.get_state()}
            elif phrase.is_editable:
                pp = phrase.payload_copy()
                pp["lyrics_text"] = text
                res = c.update_node(pid, {"payload": pp})
                with c._lock:
                    casc = c.runner.cascade_stale_procedural_phrases(c.graph, pid)
                    if casc:
                        c._save()
                        res = {**res, "cascaded_ids": list(casc), "state": c.get_state()}
            else:
                # Derived `phrase.*` node: auto-create an editable `text` lyrics node & attach via `origin.inputs["lyrics"]` (`SPEC-039`)
                disp = phrase.name or phrase.label or str(phrase.payload.get("name") or pid)
                lang = str(phrase.payload.get("language") or "fi").strip() or "fi"
                lyr_name = f"Lyrics: {disp}"
                created = c.create_node({
                    "kind": "text",
                    "name": lyr_name,
                    "label": lyr_name,
                    "payload": {"value": text, "language": lang, "role": "lyrics"},
                })
                new_tid = str(created["node"]["id"])
                res = c.command_update_procedural_phrase({
                    "node_id": pid,
                    "inputs": {"lyrics": (new_tid,)},
                })
                res["lyrics_node_id"] = new_tid
            self._call_hook("on_graph_changed")
            canon = format_command("lyrics.set", pid, text)
            return f"Updated lyrics on {pid}", res, True, canon

        if v == "lyrics.attach":
            if len(args) < 2:
                raise ValueError("Usage: lyrics.attach <phrase_id> <text_node_id|new|none>")
            pid = self._resolve_node_ref(args[0])
            target_raw = str(args[1]).strip()
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"`lyrics.attach` expects a `phrase` node, got `{phrase.kind}` ({pid})")
            low = target_raw.lower()
            if low in ("none", "off", "detach", "clear", "auto", "inline"):
                if phrase.is_editable:
                    pp = phrase.payload_copy()
                    old_lnid = pp.pop("lyrics_node_id", None)
                    if old_lnid and str(old_lnid) in g and not str(pp.get("lyrics_text", "")).strip():
                        pp["lyrics_text"] = g.get(str(old_lnid)).as_text()
                    res = c.update_node(pid, {"payload": pp})
                    with c._lock:
                        casc = c.runner.cascade_stale_procedural_phrases(c.graph, pid)
                        if casc:
                            c._save()
                            res = {**res, "cascaded_ids": list(casc), "state": c.get_state()}
                else:
                    res = c.command_update_procedural_phrase({
                        "node_id": pid,
                        "inputs": {"lyrics": ()},
                    })
                self._call_hook("on_graph_changed")
                canon = format_command("lyrics.attach", pid, "none")
                return f"Detached lyrics node from {pid}", res, True, canon

            if low == "new":
                disp = phrase.name or phrase.label or str(phrase.payload.get("name") or pid)
                lang = str(phrase.payload.get("language") or "fi").strip() or "fi"
                cur_txt = ""
                old_lnid = phrase.payload.get("lyrics_node_id")
                if old_lnid and str(old_lnid) in g:
                    cur_txt = g.get(str(old_lnid)).as_text()
                else:
                    cur_txt = str(phrase.payload.get("lyrics_text", ""))
                lyr_name = kw.get("name") or f"Lyrics: {disp}"
                created = c.create_node({
                    "kind": "text",
                    "name": lyr_name,
                    "label": lyr_name,
                    "payload": {"value": cur_txt, "language": lang, "role": "lyrics"},
                })
                tid = str(created["node"]["id"])
            else:
                tid = self._resolve_node_ref(target_raw)
                tnode = g.get(tid)
                if tnode.kind != "text":
                    raise TypeError(f"`lyrics.attach` target must be a `text` node, got `{tnode.kind}` ({tid})")

            if phrase.is_editable:
                pp = phrase.payload_copy()
                pp["lyrics_node_id"] = tid
                res = c.update_node(pid, {"payload": pp})
                with c._lock:
                    casc = c.runner.cascade_stale_procedural_phrases(c.graph, pid)
                    if casc:
                        c._save()
                        res = {**res, "cascaded_ids": list(casc), "state": c.get_state()}
            else:
                res = c.command_update_procedural_phrase({
                    "node_id": pid,
                    "inputs": {"lyrics": (tid,)},
                })
            res["lyrics_node_id"] = tid
            self._call_hook("on_graph_changed")
            canon = format_command("lyrics.attach", pid, tid)
            return f"Attached lyrics `{tid}` to {pid}", res, True, canon

        # ---- Voice & Instrument Commands (`SPEC-016`) ----
        if v == "voice.create":
            name = kw.get("name") or (args[0] if args else f"Voice {len(g.nodes(kind='voice')) + 1}")
            role = kw.get("role", "vocal").strip().lower()
            if role not in ("vocal", "instrument"):
                raise ValueError(f"Voice role must be 'vocal' or 'instrument', got `{role}`")
            engine_id = kw.get("engine", "finnish_svs" if role == "vocal" else "stem_synth").strip()
            wasm_default_ref = ""
            if engine_id == "wasm_synth":
                raw_cart = (kw.get("cartridge") or kw.get("cartridge_id") or kw.get("model") or "").strip()
                if raw_cart:
                    wasm_default_ref = raw_cart
                else:
                    try:
                        carts = discover_cartridges()
                        if carts:
                            wasm_default_ref = carts[0].id
                    except Exception:
                        wasm_default_ref = ""
            default_model = (
                "finnish_svs_v2"
                if engine_id == "finnish_svs"
                else (
                    DEFAULT_STEM_MODEL_REF
                    if engine_id == "stem_synth"
                    else (
                        wasm_default_ref
                        if engine_id == "wasm_synth"
                        else ("guide_synth" if engine_id == "guide_synth" else ("stage5_fi_vocal_xl" if role == "vocal" else "stage2_xl_super"))
                    )
                )
            )
            model_ref = (kw.get("model") or kw.get("cartridge") or kw.get("cartridge_id") or default_model).strip()
            default_params: dict[str, Any] = {}
            if engine_id == "wasm_synth" and model_ref:
                default_params["cartridge_id"] = model_ref
            if engine_id == "stem_synth":
                raw_inst = kw.get("instrument", "").strip()
                if model_ref.lower() in _LEGACY_STEM_INST_ALIASES:
                    raw_inst = raw_inst or model_ref
                    model_ref = DEFAULT_STEM_MODEL_REF
                default_params["instrument"] = resolve_stem_instrument(raw_inst or "piano")
            forced = forced_role_for_engine(engine_id, model_ref)
            if forced is not None:
                role = forced
            caption = kw.get("caption", "")
            cap_res = c.create_node({
                "kind": "text",
                "name": "",
                "label": f"{name} Caption",
                "payload": {"value": caption, "language": "en", "role": "caption"},
            })
            cap_id = str(cap_res["node"]["id"])
            res = c.create_node({
                "kind": "voice",
                "node_id": kw.get("node_id"),
                "name": name,
                "label": name,
                "payload": {
                    "name": name,
                    "role": role,
                    "caption": "",
                    "caption_node_id": cap_id,
                    "engine_id": engine_id,
                    "model_ref": model_ref,
                    "reference_audio_path": kw.get("ref", ""),
                    "default_params": default_params,
                },
            })
            created_id = str(res["node"]["id"])
            self._call_hook("on_node_selected", created_id)
            canon = format_command(
                "voice.create",
                name=name,
                role=role,
                engine=engine_id,
                model=model_ref,
                instrument=default_params.get("instrument"),
                caption=caption if caption else None,
                node_id=created_id,
            )
            return f"Created voice {name} ({created_id})", res, True, canon

        if v == "voice.design":
            if len(args) < 1:
                raise ValueError("Usage: voice.design <voice_id> [mode=synth|sculpt|morph] [formant=0] [pitch=0] [breath=0.15] [grit=0.08]")
            vid = self._resolve_node_ref(args[0])
            spec_d: dict[str, Any] = {
                "mode": str(kw.get("mode", "synth")).strip().lower(),
                "source_a": str(kw.get("source_a", "")).strip(),
                "source_b": str(kw.get("source_b", "")).strip(),
                "morph": float(kw.get("morph", "0.5")),
                "formant_shift": float(kw.get("formant", kw.get("formant_shift", "0.0"))),
                "pitch_bias": float(kw.get("pitch", kw.get("pitch_bias", "0.0"))),
                "breathiness": float(kw.get("breath", kw.get("breathiness", "0.15"))),
                "grit": float(kw.get("grit", "0.08")),
                "brightness": float(kw.get("bright", kw.get("brightness", "0.0"))),
                "nasality": float(kw.get("nasal", kw.get("nasality", "0.0"))),
                "warmth": float(kw.get("warmth", "0.1")),
                "vibrato_depth": float(kw.get("vib", kw.get("vibrato_depth", "18.0"))),
                "duration_sec": float(kw.get("duration", kw.get("duration_sec", "5.0"))),
                "seed": int(kw.get("seed", "42")),
            }
            res = c.command_design_voice({
                "voice_id": vid,
                "spec": spec_d,
                "bind_to_voice": _as_bool(kw.get("bind"), True),
                "name": kw.get("name", ""),
            })
            ref_id = str(res["node"]["id"])
            canon = format_command(
                "voice.design",
                vid,
                mode=spec_d["mode"],
                source_a=spec_d["source_a"] or None,
                source_b=spec_d["source_b"] or None,
                morph=spec_d["morph"] if spec_d["mode"] == "morph" else None,
                formant=spec_d["formant_shift"],
                pitch=spec_d["pitch_bias"],
                breath=spec_d["breathiness"],
                grit=spec_d["grit"],
                bright=spec_d["brightness"],
                nasal=spec_d["nasality"],
                warmth=spec_d["warmth"],
                vib=spec_d["vibrato_depth"],
                seed=spec_d["seed"],
                name=kw.get("name"),
            )
            return f"Designed voice ref {ref_id} ({spec_d['mode']}) -> {vid}", res, True, canon

        if v == "voice.update":
            if len(args) < 1:
                raise ValueError("Usage: voice.update <voice_id> [engine=...] [model=...] [instrument=...] [role=...] [ref=...]")
            vid = self._resolve_node_ref(args[0])
            voice = g.get(vid)
            if voice.kind != "voice":
                raise TypeError(f"Expected `voice` node, got `{voice.kind}` ({vid})")
            vp = voice.payload_copy()
            dp = dict(vp.get("default_params") or {})
            if "role" in kw:
                vp["role"] = kw["role"].strip().lower()
            if "engine" in kw:
                vp["engine_id"] = kw["engine"].strip()
            if "model" in kw:
                vp["model_ref"] = kw["model"].strip()
            if "instrument" in kw:
                dp["instrument"] = resolve_stem_instrument(kw["instrument"].strip())
            if "gesture_style" in kw:
                dp["gesture_style"] = kw["gesture_style"].strip().lower()
            if "intensity" in kw:
                dp["intensity"] = max(0.0, min(1.0, round(float(kw["intensity"]), 3)))
            if "expression" in kw:
                dp["expression_strength"] = max(0.0, min(2.0, round(float(kw["expression"]), 3)))
            if kw.get("reset_knobs", "").strip().lower() in ("1", "true", "yes"):
                dp.pop("knobs", None)
            knob_updates: dict[str, float] = {}
            for k_key, k_val in kw.items():
                if k_key.startswith("knob."):
                    kid = k_key[len("knob.") :].strip()
                    if kid:
                        knob_updates[kid] = round(float(k_val), 4)
            if knob_updates:
                knobs_d = dict(dp.get("knobs") or {})
                knobs_d.update(knob_updates)
                dp["knobs"] = knobs_d
            if "ref" in kw:
                vp["reference_audio_path"] = kw["ref"].strip()
            if str(vp.get("engine_id", "")).strip() == "stem_synth":
                m_cur = str(vp.get("model_ref", "")).strip()
                if not m_cur or m_cur.lower() in _LEGACY_STEM_INST_ALIASES:
                    if m_cur and ("instrument" not in kw and ("model" in kw or not dp.get("instrument"))):
                        dp["instrument"] = resolve_stem_instrument(m_cur)
                    vp["model_ref"] = DEFAULT_STEM_MODEL_REF
                dp.setdefault("instrument", "piano")
            elif str(vp.get("engine_id", "")).strip() == "wasm_synth":
                if not str(vp.get("model_ref", "")).strip():
                    carts = discover_cartridges()
                    if carts:
                        vp["model_ref"] = carts[0].id
            vp["default_params"] = dp
            forced = forced_role_for_engine(str(vp.get("engine_id", "")), str(vp.get("model_ref", "")))
            if forced is not None:
                vp["role"] = forced
            res = c.update_node(vid, {"payload": vp})
            canon_kw: dict[str, Any] = {
                "role": vp.get("role") if ("role" in kw or forced is not None) else None,
                "engine": kw.get("engine"),
                "model": vp.get("model_ref") if ("model" in kw or str(vp.get("engine_id", "")) in ("stem_synth", "wasm_synth")) else None,
                "instrument": dp.get("instrument") if "instrument" in kw else None,
                "gesture_style": dp.get("gesture_style") if "gesture_style" in kw else None,
                "intensity": dp.get("intensity") if "intensity" in kw else None,
                "expression": dp.get("expression_strength") if "expression" in kw else None,
                "ref": kw.get("ref"),
            }
            for kid, kval in knob_updates.items():
                canon_kw[f"knob.{kid}"] = kval
            canon = format_command("voice.update", vid, **canon_kw)
            return f"Updated voice {voice.name or vid}", res, True, canon

        if v == "wasm.import":
            if len(args) < 1:
                raise ValueError("Usage: wasm.import <archive.sswasm.zip> [voice=<voice_id>]")
            cart = import_sswasm_archive(args[0])
            res_data: dict[str, Any] = {"cartridge": cart.to_summary_dict()}
            if kw.get("voice"):
                vid = self._resolve_node_ref(kw["voice"])
                voice = g.get(vid)
                if voice.kind == "voice" and voice.is_editable:
                    vp = voice.payload_copy()
                    vp["engine_id"] = "wasm_synth"
                    vp["model_ref"] = cart.id
                    vp["role"] = "instrument"
                    c.update_node(vid, {"payload": vp})
                    res_data["voice_id"] = vid
            canon = format_command("wasm.import", args[0], voice=kw.get("voice"))
            return f"Imported WASM cartridge {cart.name} ({cart.id})", res_data, True, canon

        if v == "voice.set_caption":
            if len(args) < 2:
                raise ValueError("Usage: voice.set_caption <voice_id> <text>")
            vid = self._resolve_node_ref(args[0])
            text = args[1]
            voice = g.get(vid)
            if voice.kind != "voice":
                raise TypeError(f"Expected `voice` node, got `{voice.kind}` ({vid})")
            cid = voice.payload.get("caption_node_id")
            if cid and str(cid) in g and g.get(str(cid)).is_editable:
                cn = g.get(str(cid))
                cp = cn.payload_copy()
                cp["value"] = text
                res = c.update_node(cn.id, {"payload": cp})
            else:
                vp = voice.payload_copy()
                vp["caption"] = text
                res = c.update_node(vid, {"payload": vp})
            canon = format_command("voice.set_caption", vid, text)
            return f"Updated caption on {voice.name or vid}", res, True, canon

        # ---- Multi-Stave Partituuri (`score`) Nodes (`SPEC-032`) ----
        if v == "score.create":
            name = kw.get("name") or (args[0] if args else "") or f"Score {len(g.nodes(kind='score')) + 1}"
            bars = int(round(float(kw.get("bars", 4))))
            ts = canonical_time_sig(kw.get("time_sig", "4/4"))
            key_override = str(kw.get("key", "")).strip()
            if key_override:
                parse_key_signature(key_override)
            staves: list[dict[str, Any]] = []
            if kw.get("phrase"):
                pid = self._resolve_node_ref(kw["phrase"])
                pnode = g.get(pid)
                if pnode.kind != "phrase":
                    raise TypeError(f"Expected `phrase` node, got `{pnode.kind}`")
                vid = self._resolve_node_ref(kw["voice"]) if kw.get("voice") else ""
                if vid and g.get(vid).kind != "voice":
                    raise TypeError(f"Expected `voice` node, got `{g.get(vid).kind}`")
                clef = str(kw.get("clef", "auto")).strip().lower()
                if clef not in VALID_CLEFS:
                    raise ValueError(f"Invalid clef `{clef}` (expected one of {', '.join(VALID_CLEFS)})")
                st_lbl = str(kw.get("label", "")).strip() or (g.get(vid).name if vid else pnode.name) or "Staff 1"
                staves.append(
                    {
                        "staff_id": "staff_1",
                        "label": st_lbl,
                        "phrase_id": pid,
                        "voice_id": vid,
                        "clef": clef,
                        "channel": str(kw.get("channel", "")).strip(),
                        "mute": False,
                        "solo": False,
                    }
                )
                bars = max(bars, int(round(float(Decimal(str(pnode.payload.get("length_bars", 4)))))))
            payload: dict[str, Any] = {
                "name": name,
                "length_bars": Decimal(str(max(1, bars))),
                "key": key_override,
                "staves": staves,
            }
            if ts != "4/4":
                payload["time_sig"] = ts
            res = c.create_node({"kind": "score", "name": name, "label": name, "payload": payload})
            nid = res["node"]["id"]
            self._call_hook("on_node_selected", nid)
            self._call_hook("on_graph_changed")
            canon = format_command(
                "score.create",
                name=name,
                bars=max(1, bars),
                time_sig=(ts if ts != "4/4" else None),
                key=(key_override or None),
                phrase=(staves[0]["phrase_id"] if staves else None),
                voice=(staves[0]["voice_id"] if staves and staves[0]["voice_id"] else None),
                clef=(staves[0]["clef"] if staves else None),
            )
            return f"Created score `{name}` ({nid})", {"node_id": nid, "node": res["node"]}, True, canon

        if v == "score.add_staff":
            if len(args) < 1:
                raise ValueError("Usage: score.add_staff <score_id> phrase=<pid> [voice=<vid>] [clef=auto] [label=...]")
            sid = self._resolve_node_ref(args[0])
            sc_node = g.get(sid)
            if sc_node.kind != "score":
                raise TypeError(f"Expected `score` node, got `{sc_node.kind}`")
            raw_pid = kw.get("phrase") or (args[1] if len(args) > 1 else "")
            if not raw_pid:
                raise ValueError("score.add_staff requires `phrase=<phrase_id>`")
            pid = self._resolve_node_ref(raw_pid)
            pnode = g.get(pid)
            if pnode.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{pnode.kind}`")
            vid = self._resolve_node_ref(kw["voice"]) if kw.get("voice") else ""
            if vid and g.get(vid).kind != "voice":
                raise TypeError(f"Expected `voice` node, got `{g.get(vid).kind}`")
            clef = str(kw.get("clef", "auto")).strip().lower()
            if clef not in VALID_CLEFS:
                raise ValueError(f"Invalid clef `{clef}` (expected one of {', '.join(VALID_CLEFS)})")
            payload = sc_node.payload_copy()
            staves = list(payload.get("staves") or [])
            used_ids = {str(s.get("staff_id", "")) for s in staves}
            n_idx = len(staves) + 1
            while f"staff_{n_idx}" in used_ids:
                n_idx += 1
            staff_id = kw.get("staff_id") or f"staff_{n_idx}"
            lbl = str(kw.get("label", "")).strip() or (
                (g.get(vid).name or g.get(vid).label) if vid else (pnode.name or pnode.label or f"Staff {n_idx}")
            )
            staves.append(
                {
                    "staff_id": staff_id,
                    "label": lbl,
                    "phrase_id": pid,
                    "voice_id": vid,
                    "clef": clef,
                    "channel": str(kw.get("channel", "")).strip(),
                    "mute": False,
                    "solo": False,
                }
            )
            payload["staves"] = staves
            p_bars = float(Decimal(str(pnode.payload.get("length_bars", 4))))
            s_bars = float(Decimal(str(payload.get("length_bars", 4))))
            if p_bars > s_bars:
                payload["length_bars"] = Decimal(str(int(round(p_bars)) if p_bars.is_integer() else round(p_bars, 4)))
            c.update_node(sid, {"payload": payload})
            self._call_hook("on_graph_changed")
            canon = format_command(
                "score.add_staff", sid, phrase=pid, voice=(vid or None), clef=clef, label=lbl,
                channel=(kw.get("channel") or None),
            )
            return f"Added staff `{lbl}` ({staff_id})", {"score_id": sid, "staff_id": staff_id}, True, canon

        if v == "score.update_staff":
            if len(args) < 2:
                raise ValueError("Usage: score.update_staff <score_id> <staff_id> [phrase=...] [voice=...] [clef=...] [label=...] [mute=...] [solo=...]")
            sid = self._resolve_node_ref(args[0])
            staff_id = args[1]
            sc_node = g.get(sid)
            if sc_node.kind != "score":
                raise TypeError(f"Expected `score` node, got `{sc_node.kind}`")
            payload = sc_node.payload_copy()
            staves = list(payload.get("staves") or [])
            target = next((s for s in staves if str(s.get("staff_id")) == staff_id), None)
            if target is None:
                raise LookupError(f"Staff `{staff_id}` not found on score `{sid}`")
            if "phrase" in kw:
                pid = self._resolve_node_ref(kw["phrase"])
                pnode = g.get(pid)
                if pnode.kind != "phrase":
                    raise TypeError(f"Expected `phrase` node, got `{pnode.kind}`")
                target["phrase_id"] = pid
                p_bars = float(Decimal(str(pnode.payload.get("length_bars", 4))))
                s_bars = float(Decimal(str(payload.get("length_bars", 4))))
                if p_bars > s_bars:
                    payload["length_bars"] = Decimal(str(int(round(p_bars)) if p_bars.is_integer() else round(p_bars, 4)))
            if "voice" in kw:
                raw_v = str(kw["voice"]).strip()
                if raw_v:
                    vid = self._resolve_node_ref(raw_v)
                    if g.get(vid).kind != "voice":
                        raise TypeError(f"Expected `voice` node, got `{g.get(vid).kind}`")
                    target["voice_id"] = vid
                else:
                    target["voice_id"] = ""
            if "clef" in kw:
                cl = str(kw["clef"]).strip().lower()
                if cl not in VALID_CLEFS:
                    raise ValueError(f"Invalid clef `{cl}`")
                target["clef"] = cl
            if "label" in kw:
                target["label"] = str(kw["label"])
            if "channel" in kw:
                target["channel"] = str(kw["channel"]).strip()
            if "mute" in kw:
                target["mute"] = _as_bool(kw["mute"], False)
            if "solo" in kw:
                target["solo"] = _as_bool(kw["solo"], False)
            payload["staves"] = staves
            c.update_node(sid, {"payload": payload})
            self._call_hook("on_graph_changed")
            canon = format_command("score.update_staff", sid, staff_id, **kw)
            return f"Updated staff `{staff_id}`", {"score_id": sid, "staff_id": staff_id}, True, canon

        if v == "score.move_staff":
            if len(args) < 2:
                raise ValueError("Usage: score.move_staff <score_id> <staff_id> delta=<-1|1>")
            sid = self._resolve_node_ref(args[0])
            staff_id = args[1]
            sc_node = g.get(sid)
            if sc_node.kind != "score":
                raise TypeError(f"Expected `score` node, got `{sc_node.kind}`")
            payload = sc_node.payload_copy()
            staves = list(payload.get("staves") or [])
            idx = next((i for i, s in enumerate(staves) if str(s.get("staff_id")) == staff_id), -1)
            if idx < 0:
                raise LookupError(f"Staff `{staff_id}` not found on score `{sid}`")
            if "to" in kw:
                dst = max(0, min(len(staves) - 1, int(kw["to"])))
            else:
                delta = int(kw.get("delta", 0))
                dst = max(0, min(len(staves) - 1, idx + delta))
            if dst != idx:
                item = staves.pop(idx)
                staves.insert(dst, item)
                payload["staves"] = staves
                c.update_node(sid, {"payload": payload})
                self._call_hook("on_graph_changed")
            canon = format_command("score.move_staff", sid, staff_id, to=dst)
            return f"Moved staff `{staff_id}` -> #{dst + 1}", {"score_id": sid, "staff_id": staff_id, "index": dst}, dst != idx, canon

        if v == "score.remove_staff":
            if len(args) < 2:
                raise ValueError("Usage: score.remove_staff <score_id> <staff_id>")
            sid = self._resolve_node_ref(args[0])
            staff_id = args[1]
            sc_node = g.get(sid)
            if sc_node.kind != "score":
                raise TypeError(f"Expected `score` node, got `{sc_node.kind}`")
            payload = sc_node.payload_copy()
            staves = list(payload.get("staves") or [])
            new_staves = [s for s in staves if str(s.get("staff_id")) != staff_id]
            if len(new_staves) == len(staves):
                raise LookupError(f"Staff `{staff_id}` not found on score `{sid}`")
            payload["staves"] = new_staves
            c.update_node(sid, {"payload": payload})
            self._call_hook("on_graph_changed")
            canon = format_command("score.remove_staff", sid, staff_id)
            return f"Removed staff `{staff_id}`", {"score_id": sid, "staff_id": staff_id}, True, canon

        if v == "score.set_bars":
            if len(args) < 2:
                raise ValueError("Usage: score.set_bars <score_id> <bars>")
            sid = self._resolve_node_ref(args[0])
            bars = max(1, min(128, int(round(float(args[1])))))
            sc_node = g.get(sid)
            if sc_node.kind != "score":
                raise TypeError(f"Expected `score` node, got `{sc_node.kind}`")
            payload = sc_node.payload_copy()
            payload["length_bars"] = Decimal(str(bars))
            c.update_node(sid, {"payload": payload})
            self._call_hook("on_graph_changed")
            canon = format_command("score.set_bars", sid, bars)
            return f"Set score length to {bars} bars", {"score_id": sid, "length_bars": bars}, True, canon

        if v == "score.set_meter":
            if len(args) < 2:
                raise ValueError("Usage: score.set_meter <score_id> <time_sig>")
            sid = self._resolve_node_ref(args[0])
            ts = canonical_time_sig(args[1])
            sc_node = g.get(sid)
            if sc_node.kind != "score":
                raise TypeError(f"Expected `score` node, got `{sc_node.kind}`")
            payload = sc_node.payload_copy()
            if ts == "4/4":
                payload.pop("time_sig", None)
            else:
                payload["time_sig"] = ts
            c.update_node(sid, {"payload": payload})
            self._call_hook("on_graph_changed")
            canon = format_command("score.set_meter", sid, ts)
            return f"Set score meter to {ts}", {"score_id": sid, "time_sig": ts}, True, canon

        if v == "score.set_key":
            if len(args) < 1:
                raise ValueError("Usage: score.set_key <score_id> [key]")
            sid = self._resolve_node_ref(args[0])
            raw_key = (args[1] if len(args) > 1 else kw.get("key", "")).strip()
            if raw_key:
                parse_key_signature(raw_key)
            sc_node = g.get(sid)
            if sc_node.kind != "score":
                raise TypeError(f"Expected `score` node, got `{sc_node.kind}`")
            payload = sc_node.payload_copy()
            payload["key"] = raw_key
            c.update_node(sid, {"payload": payload})
            self._call_hook("on_graph_changed")
            canon = format_command("score.set_key", sid, raw_key)
            lbl_k = raw_key or "#project.key"
            return f"Set score key to {lbl_k}", {"score_id": sid, "key": raw_key}, True, canon

        if v == "score.to_track":
            if len(args) < 1:
                raise ValueError("Usage: score.to_track <score_id> [seed=42] [engine=...] [name=...] [async=true]")
            sid = self._resolve_node_ref(args[0])
            seed = int(kw.get("seed", 42))
            eng = kw.get("engine") or None
            t_name = str(kw.get("name", ""))
            tid = self._resolve_node_ref(kw["track"]) if kw.get("track") else None
            async_m = _as_bool(kw.get("async"), False)
            body = {
                "score_id": sid,
                "seed": seed,
                "engine_id": eng,
                "track_name": t_name,
                "track_id": tid,
            }
            if async_m and "enqueue_nodes" in self.view_hooks:
                res = c.prepare_score_to_track_async(body)
                self._call_hook("on_node_selected", res["track_id"])
                self._call_hook("on_graph_changed")
                q_ids = list(res.get("queued_ids") or [])
                if q_ids:
                    self._call_hook("enqueue_nodes", q_ids)
                canon = format_command("score.to_track", sid, seed=seed, engine=eng, name=(t_name or None))
                return (
                    f"Score → Track `{res['track_id']}` ({len(q_ids)} queued, {res['reused_count']} cached)",
                    res,
                    True,
                    canon,
                )
            res = c.command_score_to_track(body)
            self._call_hook("on_node_selected", res["track_id"])
            self._call_hook("on_graph_changed")
            canon = format_command("score.to_track", sid, seed=seed, engine=eng, name=(t_name or None))
            return (
                f"Score → Track `{res['track_id']}` ({res['rendered_count']} rendered, {res['reused_count']} cached)",
                res,
                True,
                canon,
            )

        # ---- Track Arrangement Commands (`SPEC-017`) ----
        if v == "track.create":
            name = kw.get("name") or (args[0] if args else f"Track {len(g.nodes(kind='track')) + 1}")
            bars = float(kw.get("bars", "8"))
            res = c.create_node({
                "kind": "track",
                "node_id": kw.get("node_id"),
                "name": name,
                "label": f"Track: {name}",
                "payload": {
                    "name": name,
                    "length_bars": bars,
                    "lanes": [
                        {"lane_id": "lane_1", "label": "Lane 1", "default_channel": "piano"},
                        {"lane_id": "lane_2", "label": "Lane 2", "default_channel": "lead_vocal"},
                    ],
                    "clips": [],
                    "automations": [],
                },
            })
            tid = str(res["node"]["id"])
            self._call_hook("on_node_selected", tid)
            canon = format_command("track.create", name=name, bars=bars, node_id=tid)
            return f"Created track {name} ({tid})", res, True, canon

        if v == "track.add_lane":
            if len(args) < 1:
                raise ValueError("Usage: track.add_lane <track_id> label=<str> [channel=<key>]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            tp = tr.payload_copy()
            lanes = list(tp.get("lanes") or [])
            idx = len(lanes) + 1
            lid = kw.get("lane_id") or f"lane_{idx}"
            lbl = kw.get("label") or f"Lane {idx}"
            ch = kw.get("channel") or "piano"
            lanes.append({"lane_id": lid, "label": lbl, "default_channel": ch})
            tp["lanes"] = lanes
            res = c.update_node(tid, {"payload": tp})
            canon = format_command("track.add_lane", tid, label=lbl, channel=ch)
            return f"Added lane {lbl} to {tr.name or tid}", res, True, canon

        if v == "track.update_lane":
            if len(args) < 1 or "lane_id" not in kw:
                raise ValueError("Usage: track.update_lane <track_id> lane_id=<id> [label=<str>] [channel=<key>] [mute=true|false] [solo=true|false] [update_clips=true]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived/immutable — thaw it first")
            lid = str(kw["lane_id"])
            tp = tr.payload_copy()
            lanes = [dict(ln) for ln in (tp.get("lanes") or [])]
            target = next((ln for ln in lanes if str(ln.get("lane_id")) == lid), None)
            if target is None:
                raise LookupError(f"Lane `{lid}` not found on track `{tid}`")
            old_ch = str(target.get("default_channel", ""))
            if "label" in kw and str(kw["label"]).strip():
                target["label"] = str(kw["label"]).strip()
            new_ch = old_ch
            if "channel" in kw and str(kw["channel"]).strip():
                new_ch = str(kw["channel"]).strip().lower().replace(" ", "_")
                target["default_channel"] = new_ch
            if "mute" in kw:
                m_val = _as_bool(kw.get("mute"), False)
                if m_val:
                    target["mute"] = True
                else:
                    target.pop("mute", None)
            if "solo" in kw:
                s_val = _as_bool(kw.get("solo"), False)
                if s_val:
                    target["solo"] = True
                else:
                    target.pop("solo", None)
            upd_clips = _as_bool(kw.get("update_clips"), True)
            if upd_clips and new_ch != old_ch:
                clips = [dict(cl) for cl in (tp.get("clips") or [])]
                for cl in clips:
                    if str(cl.get("lane_id")) == lid and str(cl.get("channel", "")) == old_ch:
                        cl["channel"] = new_ch
                tp["clips"] = clips
            tp["lanes"] = lanes
            res = c.update_node(tid, {"payload": tp})
            canon_kw: dict[str, Any] = {"lane_id": lid, "label": target["label"], "channel": new_ch}
            if "mute" in kw:
                canon_kw["mute"] = bool(target.get("mute", False))
            if "solo" in kw:
                canon_kw["solo"] = bool(target.get("solo", False))
            canon = format_command("track.update_lane", tid, **canon_kw)
            ms_bits: list[str] = []
            if target.get("mute"):
                ms_bits.append("M")
            if target.get("solo"):
                ms_bits.append("S")
            ms_str = f" [{'/'.join(ms_bits)}]" if ms_bits else ""
            return f"Updated lane {target['label']} (ch: {new_ch}){ms_str}", res, True, canon

        if v == "track.move_lane":
            if len(args) < 1 or "lane_id" not in kw:
                raise ValueError("Usage: track.move_lane <track_id> lane_id=<id> [dir=up|down] [index=<int>]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived/immutable — thaw it first")
            lid = str(kw["lane_id"])
            tp = tr.payload_copy()
            lanes = [dict(ln) for ln in (tp.get("lanes") or [])]
            cur_idx = next((i for i, ln in enumerate(lanes) if str(ln.get("lane_id")) == lid), -1)
            if cur_idx < 0:
                raise LookupError(f"Lane `{lid}` not found on track `{tid}`")
            if "index" in kw:
                new_idx = max(0, min(len(lanes) - 1, int(kw["index"])))
            else:
                direction = str(kw.get("dir", "")).strip().lower()
                if direction in ("up", "-1", "left"):
                    new_idx = max(0, cur_idx - 1)
                elif direction in ("down", "1", "+1", "right"):
                    new_idx = min(len(lanes) - 1, cur_idx + 1)
                else:
                    raise ValueError("Specify dir=up|down or index=<int>")
            if new_idx == cur_idx:
                return f"Lane {lid} already at position {cur_idx + 1}", {"node": {"id": tid}}, False, format_command("track.move_lane", tid, lane_id=lid, index=new_idx)
            item = lanes.pop(cur_idx)
            lanes.insert(new_idx, item)
            tp["lanes"] = lanes
            res = c.update_node(tid, {"payload": tp})
            canon = format_command("track.move_lane", tid, lane_id=lid, index=new_idx)
            return f"Moved lane {item.get('label', lid)} -> #{new_idx + 1}", res, True, canon

        if v == "track.delete_lane":
            if len(args) < 1 or "lane_id" not in kw:
                raise ValueError("Usage: track.delete_lane <track_id> lane_id=<id> [reassign=false] [force=false]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived/immutable — thaw it first")
            lid = str(kw["lane_id"])
            tp = tr.payload_copy()
            lanes = [dict(ln) for ln in (tp.get("lanes") or [])]
            if len(lanes) <= 1:
                raise ValueError("Track must keep at least 1 lane")
            cur_idx = next((i for i, ln in enumerate(lanes) if str(ln.get("lane_id")) == lid), -1)
            if cur_idx < 0:
                raise LookupError(f"Lane `{lid}` not found on track `{tid}`")
            clips = [dict(cl) for cl in (tp.get("clips") or [])]
            autos = [dict(au) for au in (tp.get("automations") or [])]
            lane_clips = [cl for cl in clips if str(cl.get("lane_id")) == lid]
            lane_autos = [au for au in autos if str(au.get("lane_id")) == lid]
            reassign = _as_bool(kw.get("reassign"), False)
            force = _as_bool(kw.get("force"), False)
            if (lane_clips or lane_autos) and not (reassign or force):
                raise ValueError(
                    f"Lane `{lid}` has {len(lane_clips)} clip(s) and {len(lane_autos)} automation(s) — pass reassign=true or force=true"
                )
            removed = lanes.pop(cur_idx)
            fallback_lid = str(lanes[max(0, cur_idx - 1)]["lane_id"])
            if reassign:
                for cl in clips:
                    if str(cl.get("lane_id")) == lid:
                        cl["lane_id"] = fallback_lid
                for au in autos:
                    if str(au.get("lane_id")) == lid:
                        au["lane_id"] = fallback_lid
            elif force:
                clips = [cl for cl in clips if str(cl.get("lane_id")) != lid]
                autos = [au for au in autos if str(au.get("lane_id")) != lid]
            tp["lanes"] = lanes
            tp["clips"] = clips
            tp["automations"] = autos
            res = c.update_node(tid, {"payload": tp})
            moved_n = len(lane_clips) + len(lane_autos)
            extra = f" (moved {moved_n} item(s) -> {fallback_lid})" if (reassign and moved_n) else ""
            canon = format_command("track.delete_lane", tid, lane_id=lid, reassign=reassign if reassign else None, force=force if force else None)
            return f"Deleted lane {removed.get('label', lid)}{extra}", {"fallback_lane_id": fallback_lid, **res}, True, canon

        if v == "track.add_clip":
            if len(args) < 2:
                raise ValueError("Usage: track.add_clip <track_id> <source_id> [lane=...] [beat=0] [channel=...]")
            tid = self._resolve_node_ref(args[0])
            src_id = self._resolve_node_ref(args[1])
            tr = g.get(tid)
            src = g.get(src_id)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if src.kind not in ("realization", "track"):
                raise TypeError(f"Clip source must be `realization` or `track`, got `{src.kind}` ({src_id})")
            tp = tr.payload_copy()
            lanes = list(tp.get("lanes") or [])
            lane_id = kw.get("lane") or (lanes[0]["lane_id"] if lanes else "lane_1")
            lane_obj = next((ln for ln in lanes if ln.get("lane_id") == lane_id), None)
            # Nested `track` clips default to `channel=""` so they preserve all inner Mixer channels!
            if "channel" in kw:
                channel = str(kw["channel"]).strip()
            elif src.kind == "track":
                channel = ""
            else:
                channel = (str(lane_obj.get("default_channel", "")) if lane_obj else "") or "piano"
            start_beat = max(0.0, float(kw.get("beat", "0")))
            clips = list(tp.get("clips") or [])
            clip_id = kw.get("clip_id") or f"clip_{len(clips) + 1}_{src_id[-4:]}"
            while any(cl.get("clip_id") == clip_id for cl in clips):
                clip_id += "x"
            clips.append({
                "clip_id": clip_id,
                "source_node_id": src_id,
                "lane_id": lane_id,
                "start_beat": start_beat,
                "channel": channel,
                "label": kw.get("label", ""),
            })
            tp["clips"] = clips
            res = c.update_node(tid, {"payload": tp})
            canon = format_command("track.add_clip", tid, src_id, lane=lane_id, beat=start_beat, channel=(channel if (channel or src.kind != "track") else None))
            return f"Placed {src.name or src_id} @ beat {start_beat:g}", {"clip_id": clip_id, **res}, True, canon

        if v == "track.move_clip":
            if len(args) < 1 or "clip_id" not in kw:
                raise ValueError("Usage: track.move_clip <track_id> clip_id=<id> [beat=...] [lane=...]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            tp = tr.payload_copy()
            cid = kw["clip_id"]
            clips = [dict(cl) for cl in (tp.get("clips") or [])]
            target = next((cl for cl in clips if cl.get("clip_id") == cid), None)
            if target is None:
                raise LookupError(f"Clip `{cid}` not found on track `{tid}`")
            if "beat" in kw:
                target["start_beat"] = max(0.0, float(kw["beat"]))
            if "lane" in kw:
                old_ch = str(target.get("channel") or "")
                target["lane_id"] = kw["lane"]
                src_nid = str(target.get("source_node_id") or target.get("realization_id") or "")
                is_nested_tr = src_nid in g and g.get(src_nid).kind == "track"
                lane_obj = next((ln for ln in (tp.get("lanes") or []) if ln.get("lane_id") == kw["lane"]), None)
                if lane_obj and lane_obj.get("default_channel") and not (is_nested_tr and not old_ch):
                    new_ch = str(lane_obj["default_channel"])
                    target["channel"] = new_ch
                    cur_lbl = str(target.get("label") or "")
                    if old_ch and new_ch != old_ch:
                        if cur_lbl.startswith(old_ch + " · "):
                            target["label"] = new_ch + cur_lbl[len(old_ch) :]
                        elif cur_lbl.startswith(old_ch + "."):
                            target["label"] = new_ch + cur_lbl[len(old_ch) :]
            tp["clips"] = clips
            res = c.update_node(tid, {"payload": tp})
            canon = format_command("track.move_clip", tid, clip_id=cid, beat=target.get("start_beat"), lane=target.get("lane_id"))
            return f"Moved clip {cid} -> beat {float(target['start_beat']):g}", res, True, canon

        if v == "track.move_auto":
            if len(args) < 1 or "auto_id" not in kw:
                raise ValueError("Usage: track.move_auto <track_id> auto_id=<id> [beat=<f>] [lane=<lane_id>]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            tp = tr.payload_copy()
            aid = kw["auto_id"]
            autos = [dict(a) for a in (tp.get("automations") or [])]
            target = next((a for a in autos if a.get("auto_id") == aid), None)
            if target is None:
                raise LookupError(f"Automation `{aid}` not found on track `{tid}`")
            if "beat" in kw:
                target["start_beat"] = max(0.0, float(kw["beat"]))
            if "lane" in kw:
                old_ch = str(target.get("channel") or "")
                target["lane_id"] = kw["lane"]
                src_nid = str(target.get("source_node_id") or target.get("realization_id") or "")
                is_nested_tr = src_nid in g and g.get(src_nid).kind == "track"
                lane_obj = next((ln for ln in (tp.get("lanes") or []) if ln.get("lane_id") == kw["lane"]), None)
                if lane_obj and lane_obj.get("default_channel") and not (is_nested_tr and not old_ch):
                    new_ch = str(lane_obj["default_channel"])
                    target["channel"] = new_ch
                    cur_lbl = str(target.get("label") or "")
                    if old_ch and new_ch != old_ch:
                        if cur_lbl.startswith(old_ch + " · "):
                            target["label"] = new_ch + cur_lbl[len(old_ch) :]
                        elif cur_lbl.startswith(old_ch + "."):
                            target["label"] = new_ch + cur_lbl[len(old_ch) :]
            tp["automations"] = autos
            res = c.update_node(tid, {"payload": tp})
            canon = format_command("track.move_auto", tid, auto_id=aid, beat=target.get("start_beat"), lane=target.get("lane_id"))
            return f"Moved auto {aid} -> beat {float(target['start_beat']):g} ({target.get('channel')})", res, True, canon

        if v == "track.move_many":
            if len(args) < 1:
                raise ValueError("Usage: track.move_many <track_id> [clips=c1,c2] [autos=a1,a2] dbeat=<f> [dlane=<int>]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            cids = {s.strip() for s in kw.get("clips", "").split(",") if s.strip()}
            aids = {s.strip() for s in kw.get("autos", "").split(",") if s.strip()}
            if not cids and not aids:
                raise ValueError("No clip or automation IDs specified")
            dbeat = float(kw.get("dbeat", "0"))
            dlane = int(kw.get("dlane", "0"))
            tp = tr.payload_copy()
            lanes = list(tp.get("lanes") or [])
            lane_order = [str(ln["lane_id"]) for ln in lanes]
            lane_ch = {str(ln["lane_id"]): str(ln.get("default_channel") or "") for ln in lanes}
            clips = [dict(cl) for cl in (tp.get("clips") or [])]
            autos = [dict(a) for a in (tp.get("automations") or [])]

            sel_beats: list[float] = []
            for cl in clips:
                if cl.get("clip_id") in cids:
                    sel_beats.append(float(cl.get("start_beat", 0.0)))
            for au in autos:
                if au.get("auto_id") in aids:
                    sel_beats.append(float(au.get("start_beat", 0.0)))
            if not sel_beats:
                raise LookupError("No matching items found to move")
            eff_db = max(-min(sel_beats), dbeat)

            def _shift_lane(cur_lid: str) -> tuple[str, str]:
                if not lane_order or dlane == 0 or cur_lid not in lane_order:
                    return cur_lid, lane_ch.get(cur_lid, "")
                ni = max(0, min(len(lane_order) - 1, lane_order.index(cur_lid) + dlane))
                nl = lane_order[ni]
                return nl, lane_ch.get(nl, "")

            for cl in clips:
                if cl.get("clip_id") in cids:
                    cl["start_beat"] = max(0.0, round((float(cl.get("start_beat", 0.0)) + eff_db) * 4.0) / 4.0)
                    nl, nch = _shift_lane(str(cl.get("lane_id", "")))
                    cl["lane_id"] = nl
                    if dlane != 0 and nch:
                        cl["channel"] = nch
            for au in autos:
                if au.get("auto_id") in aids:
                    au["start_beat"] = max(0.0, round((float(au.get("start_beat", 0.0)) + eff_db) * 4.0) / 4.0)
                    nl, nch = _shift_lane(str(au.get("lane_id", "")))
                    au["lane_id"] = nl
                    if dlane != 0 and nch:
                        au["channel"] = nch
            tp["clips"] = clips
            tp["automations"] = autos
            res = c.update_node(tid, {"payload": tp})
            canon = format_command(
                "track.move_many",
                tid,
                clips=",".join(sorted(cids)) if cids else None,
                autos=",".join(sorted(aids)) if aids else None,
                dbeat=eff_db,
                dlane=dlane,
            )
            return f"Moved {len(cids) + len(aids)} item(s)", res, True, canon

        if v == "track.delete_many":
            if len(args) < 1:
                raise ValueError("Usage: track.delete_many <track_id> [clips=c1,c2] [autos=a1,a2]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            cids = {s.strip() for s in kw.get("clips", "").split(",") if s.strip()}
            aids = {s.strip() for s in kw.get("autos", "").split(",") if s.strip()}
            if not cids and not aids:
                raise ValueError("No clip or automation IDs specified")
            tp = tr.payload_copy()
            before_c = list(tp.get("clips") or [])
            before_a = list(tp.get("automations") or [])
            after_c = [cl for cl in before_c if cl.get("clip_id") not in cids]
            after_a = [au for au in before_a if au.get("auto_id") not in aids]
            removed = (len(before_c) - len(after_c)) + (len(before_a) - len(after_a))
            if removed == 0:
                raise LookupError("No matching clips/automations found to delete")
            tp["clips"] = after_c
            tp["automations"] = after_a
            res = c.update_node(tid, {"payload": tp})
            canon = format_command(
                "track.delete_many",
                tid,
                clips=",".join(sorted(cids)) if cids else None,
                autos=",".join(sorted(aids)) if aids else None,
            )
            return f"Deleted {removed} item(s)", res, True, canon

        if v == "track.paste_items":
            if len(args) < 1 or "items_json" not in kw:
                raise ValueError("Usage: track.paste_items <track_id> items_json=<json> [offset_beat=0]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            raw_items = json.loads(kw["items_json"])
            if not isinstance(raw_items, dict):
                raise ValueError("items_json must be a JSON object with `clips` and/or `autos`")
            offset_b = max(0.0, float(kw.get("offset_beat", "0")))
            tp = tr.payload_copy()
            lanes = list(tp.get("lanes") or [])
            default_lane = str(lanes[0]["lane_id"]) if lanes else "lane_1"
            clips = [dict(cl) for cl in (tp.get("clips") or [])]
            autos = [dict(a) for a in (tp.get("automations") or [])]

            new_cids: list[str] = []
            for cl in raw_items.get("clips") or ():
                src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                if not src_id or src_id not in g:
                    continue
                cid_new = f"clip_{len(clips) + 1}_{src_id[-4:]}"
                while any(x.get("clip_id") == cid_new for x in clips):
                    cid_new += "x"
                lid = str(cl.get("lane_id") or default_lane)
                sb = max(0.0, round((offset_b + float(cl.get("rel_beat", 0.0))) * 4.0) / 4.0)
                clips.append(
                    {
                        "clip_id": cid_new,
                        "source_node_id": src_id,
                        "lane_id": lid,
                        "start_beat": sb,
                        "channel": str(cl.get("channel") or "piano"),
                        "gain_db": cl.get("gain_db", 0),
                        "trim_start_sec": cl.get("trim_start_sec", 0),
                        **({"trim_end_sec": cl["trim_end_sec"]} if cl.get("trim_end_sec") is not None else {}),
                        "label": str(cl.get("label") or ""),
                    }
                )
                new_cids.append(cid_new)

            new_aids: list[str] = []
            created_curves: list[str] = []
            for au in raw_items.get("autos") or ():
                pts = list(au.get("points") or [{"beat": 0, "value": -12}, {"beat": 4, "value": 0}])
                param = str(au.get("param") or "gain_db")
                unit = str(au.get("unit") or ("dB" if param == "gain_db" else "pan"))
                cv_lbl = str(au.get("label") or f"{au.get('channel', 'master')}.{param}")
                cv_res = c.create_node(
                    {
                        "kind": "curve",
                        "name": "",
                        "label": cv_lbl,
                        "payload": {"points": pts, "target_param": param, "interpolation": "linear", "unit": unit},
                    }
                )
                new_cv_id = str(cv_res["node"]["id"])
                created_curves.append(new_cv_id)
                aid_new = f"auto_{len(autos) + 1}_{new_cv_id[-4:]}"
                while any(x.get("auto_id") == aid_new for x in autos):
                    aid_new += "x"
                sb = max(0.0, round((offset_b + float(au.get("rel_beat", 0.0))) * 4.0) / 4.0)
                autos.append(
                    {
                        "auto_id": aid_new,
                        "curve_node_id": new_cv_id,
                        "lane_id": str(au.get("lane_id") or default_lane),
                        "channel": str(au.get("channel") or "master"),
                        "param": param,
                        "start_beat": sb,
                        "duration_beats": float(au.get("duration_beats", 4.0)),
                        "label": cv_lbl,
                    }
                )
                new_aids.append(aid_new)

            tp["clips"] = clips
            tp["automations"] = autos
            try:
                res = c.update_node(tid, {"payload": tp})
            except Exception:
                for cvid in created_curves:
                    if cvid in g:
                        c.delete_node(cvid)
                raise
            canon = format_command("track.paste_items", tid, items_json=kw["items_json"], offset_beat=offset_b)
            return f"Pasted {len(new_cids)} clip(s) & {len(new_aids)} auto(s)", {"clip_ids": new_cids, "auto_ids": new_aids, **res}, True, canon

        if v == "track.delete_clip":
            if len(args) < 1 or "clip_id" not in kw:
                raise ValueError("Usage: track.delete_clip <track_id> clip_id=<id>")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            tp = tr.payload_copy()
            cid = kw["clip_id"]
            before = list(tp.get("clips") or [])
            after = [cl for cl in before if cl.get("clip_id") != cid]
            if len(after) == len(before):
                raise LookupError(f"Clip `{cid}` not found on track `{tid}`")
            tp["clips"] = after
            res = c.update_node(tid, {"payload": tp})
            return f"Deleted clip {cid}", res, True, format_command("track.delete_clip", tid, clip_id=cid)

        if v == "track.add_auto":
            if len(args) < 1:
                raise ValueError("Usage: track.add_auto <track_id> channel=<key> param=gain_db|pan beat=0 dur=4 [from=-12] [to=0]")
            tid = self._resolve_node_ref(args[0])
            channel = kw.get("channel", "master")
            param = kw.get("param", "gain_db")
            beat = max(0.0, float(kw.get("beat", "0")))
            dur = max(0.5, float(kw.get("dur", "4")))
            v0 = float(kw.get("from", "-12" if param == "gain_db" else "-0.5"))
            v1 = float(kw.get("to", "0" if param == "gain_db" else "0.5"))
            body: dict[str, Any] = {
                "track_id": tid,
                "channel": channel,
                "param": param,
                "start_beat": beat,
                "duration_beats": dur,
                "points": [{"beat": 0, "value": v0}, {"beat": dur, "value": v1}],
                "label": f"{channel}.{param} ({v0:g}→{v1:g})",
            }
            if kw.get("lane"):
                body["lane_id"] = kw["lane"]
            res = c.command_add_automation(body)
            canon = format_command("track.add_auto", tid, channel=channel, param=param, beat=beat, dur=dur, **{"from": v0, "to": v1})
            return f"Added {channel}.{param} automation @ beat {beat:g}", res, True, canon

        if v == "track.add_auto_preset":
            if len(args) < 1 or "preset" not in kw:
                raise ValueError(
                    f"Usage: track.add_auto_preset <track_id> preset={'|'.join(AUTOMATION_PRESETS)} [lane=...] [beat=0] [dur=4] [channel=...]"
                )
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            pkey = str(kw["preset"]).strip().lower()
            if pkey not in AUTOMATION_PRESETS:
                raise ValueError(f"Unknown automation preset `{pkey}` (valid: {', '.join(AUTOMATION_PRESETS)})")
            spec = AUTOMATION_PRESETS[pkey]
            lanes = list(tr.payload.get("lanes") or [])
            lane_id = kw.get("lane") or (lanes[0]["lane_id"] if lanes else "lane_1")
            lane_obj = next((ln for ln in lanes if ln.get("lane_id") == lane_id), None)
            channel = kw.get("channel") or (str(lane_obj.get("default_channel", "")) if lane_obj else "") or "master"
            beat = max(0.0, float(kw.get("beat", "0")))
            dur = max(0.5, float(kw.get("dur", "4")))
            pts = [{"beat": round(f * dur, 4), "value": val, "interp": "linear"} for f, val in spec["points"]]
            body = {
                "track_id": tid,
                "lane_id": lane_id,
                "channel": channel,
                "param": spec["param"],
                "start_beat": beat,
                "duration_beats": dur,
                "points": pts,
                "label": f"{channel} · {spec['label']}",
            }
            res = c.command_add_automation(body)
            autos_now = res.get("track", {}).get("payload", {}).get("automations") or []
            auto_id_out = str(autos_now[-1]["auto_id"]) if autos_now else ""
            curve_id_out = str(res.get("curve", {}).get("id", ""))
            canon = format_command("track.add_auto_preset", tid, preset=pkey, lane=lane_id, beat=beat, dur=dur, channel=channel)
            return f"Added {spec['label']} on {channel} @ beat {beat:g}", {"auto_id": auto_id_out, "curve_id": curve_id_out, **res}, True, canon

        if v == "curve.add_point":
            if len(args) < 1 or "beat" not in kw or "value" not in kw:
                raise ValueError("Usage: curve.add_point <curve_id> beat=<f> value=<f> [interp=linear|step]")
            cid = self._resolve_node_ref(args[0])
            cn = g.get(cid)
            if cn.kind != "curve":
                raise TypeError(f"Expected `curve` node, got `{cn.kind}` ({cid})")
            beat = max(0.0, round(float(kw["beat"]), 4))
            val = round(float(kw["value"]), 4)
            interp = str(kw.get("interp", "linear")).strip().lower()
            if interp not in ("linear", "step"):
                raise ValueError(f"interp must be 'linear' or 'step', got {interp!r}")
            cp = cn.payload_copy()
            pts = [dict(pt) for pt in (cp.get("points") or [])]
            pts.append({"beat": beat, "value": val, "interp": interp})
            pts.sort(key=lambda x: float(x["beat"]))
            new_idx = next((i for i, pt in enumerate(pts) if abs(float(pt["beat"]) - beat) < 1e-4 and abs(float(pt["value"]) - val) < 1e-4), len(pts) - 1)
            cp["points"] = pts
            res = c.update_node(cid, {"payload": cp})
            canon = format_command("curve.add_point", cid, beat=beat, value=val, interp=interp)
            return f"Added curve point ({beat:g}, {val:g})", {"index": new_idx, **res}, True, canon

        if v == "curve.move_point":
            if len(args) < 1 or "idx" not in kw:
                raise ValueError("Usage: curve.move_point <curve_id> idx=<i> [beat=<f>] [value=<f>]")
            cid = self._resolve_node_ref(args[0])
            cn = g.get(cid)
            if cn.kind != "curve":
                raise TypeError(f"Expected `curve` node, got `{cn.kind}` ({cid})")
            idx = int(kw["idx"])
            cp = cn.payload_copy()
            pts = [dict(pt) for pt in (cp.get("points") or [])]
            if not (0 <= idx < len(pts)):
                raise IndexError(f"Curve point index {idx} out of range (0..{len(pts) - 1})")
            if "beat" in kw:
                pts[idx]["beat"] = max(0.0, round(float(kw["beat"]), 4))
            if "value" in kw:
                pts[idx]["value"] = round(float(kw["value"]), 4)
            target_pt = pts[idx]
            pts.sort(key=lambda x: float(x["beat"]))
            new_idx = pts.index(target_pt)
            cp["points"] = pts
            res = c.update_node(cid, {"payload": cp})
            canon = format_command("curve.move_point", cid, idx=idx, beat=target_pt["beat"], value=target_pt["value"])
            return f"Moved point #{idx} -> ({float(target_pt['beat']):g}, {float(target_pt['value']):g})", {"index": new_idx, **res}, True, canon

        if v == "curve.delete_point":
            if len(args) < 1 or "idx" not in kw:
                raise ValueError("Usage: curve.delete_point <curve_id> idx=<i>")
            cid = self._resolve_node_ref(args[0])
            cn = g.get(cid)
            if cn.kind != "curve":
                raise TypeError(f"Expected `curve` node, got `{cn.kind}` ({cid})")
            idx = int(kw["idx"])
            cp = cn.payload_copy()
            pts = [dict(pt) for pt in (cp.get("points") or [])]
            if len(pts) <= 1:
                raise ValueError("Cannot delete the last remaining curve breakpoint")
            if not (0 <= idx < len(pts)):
                raise IndexError(f"Curve point index {idx} out of range")
            pts.pop(idx)
            cp["points"] = pts
            res = c.update_node(cid, {"payload": cp})
            return f"Deleted curve point #{idx}", res, True, format_command("curve.delete_point", cid, idx=idx)

        if v == "curve.toggle_interp":
            if len(args) < 1 or "idx" not in kw:
                raise ValueError("Usage: curve.toggle_interp <curve_id> idx=<i>")
            cid = self._resolve_node_ref(args[0])
            cn = g.get(cid)
            if cn.kind != "curve":
                raise TypeError(f"Expected `curve` node, got `{cn.kind}` ({cid})")
            idx = int(kw["idx"])
            cp = cn.payload_copy()
            pts = [dict(pt) for pt in (cp.get("points") or [])]
            if not (0 <= idx < len(pts)):
                raise IndexError(f"Curve point index {idx} out of range")
            cur_i = str(pts[idx].get("interp", "linear")).lower()
            nxt_i = "step" if cur_i == "linear" else "linear"
            pts[idx]["interp"] = nxt_i
            cp["points"] = pts
            res = c.update_node(cid, {"payload": cp})
            return f"Point #{idx} interp = {nxt_i}", res, True, format_command("curve.toggle_interp", cid, idx=idx)

        if v == "curve.apply_preset":
            if len(args) < 1 or "preset" not in kw:
                raise ValueError(f"Usage: curve.apply_preset <curve_id> preset={'|'.join(AUTOMATION_PRESETS)} [dur=...]")
            cid = self._resolve_node_ref(args[0])
            cn = g.get(cid)
            if cn.kind != "curve":
                raise TypeError(f"Expected `curve` node, got `{cn.kind}` ({cid})")
            pkey = str(kw["preset"]).strip().lower()
            if pkey not in AUTOMATION_PRESETS:
                raise ValueError(f"Unknown automation preset `{pkey}` (valid: {', '.join(AUTOMATION_PRESETS)})")
            spec = AUTOMATION_PRESETS[pkey]
            cp = cn.payload_copy()
            cur_pts = list(cp.get("points") or [])
            default_dur = max((float(pt.get("beat", 0.0)) for pt in cur_pts), default=4.0)
            dur = max(0.5, float(kw["dur"])) if "dur" in kw else max(1.0, default_dur)
            cp["points"] = [{"beat": round(f * dur, 4), "value": val, "interp": "linear"} for f, val in spec["points"]]
            cp["unit"] = spec["unit"]
            res = c.update_node(cid, {"payload": cp})
            return f"Applied `{spec['label']}` preset to {cid}", res, True, format_command("curve.apply_preset", cid, preset=pkey, dur=dur)

        if v == "track.render":
            if len(args) < 1:
                raise ValueError("Usage: track.render <track_id> [mixer=<board_id>] [async=true]")
            tid = self._resolve_node_ref(args[0])
            mid = self._resolve_node_ref(kw["mixer"]) if kw.get("mixer") else None
            async_m = _as_bool(kw.get("async"), False)
            if async_m and "enqueue_nodes" in self.view_hooks:
                res = c.prepare_arrangement_placeholder({"track_id": tid, "mixer_id": mid})
                self._call_hook("on_rendered", res)
                canon = format_command("track.render", tid, mixer=mid)
                if res.get("cache_hit"):
                    return f"Anchored arrangement {res['node']['id']}", res, False, canon
                self._call_hook("enqueue_nodes", [res["node"]["id"]])
                return f"Queued arrangement {res['node']['id']}", res, True, canon
            res = c.command_render_arrangement({"track_id": tid, "mixer_id": mid})
            self._call_hook("on_rendered", res)
            canon = format_command("track.render", tid, mixer=mid)
            return f"Rendered arrangement {res['node']['id']}", res, not bool(res.get("cache_hit")), canon

        if v == "track.set_bars":
            if len(args) < 2:
                raise ValueError("Usage: track.set_bars <track_id> <bars>")
            tid = self._resolve_node_ref(args[0])
            bars = float(args[1])
            if not (1.0 <= bars <= 128.0):
                raise ValueError(f"Track length_bars must be in [1, 128], got {bars}")
            tr = g.get(tid)
            tp = tr.payload_copy()
            tp["length_bars"] = int(bars) if bars.is_integer() else bars
            res = c.update_node(tid, {"payload": tp})
            return f"Track length = {tp['length_bars']} bars", res, True, format_command("track.set_bars", tid, tp["length_bars"])

        if v == "track.set_meter":
            if len(args) < 2:
                raise ValueError("Usage: track.set_meter <track_id> <num/den> [bar=1]")
            tid = self._resolve_node_ref(args[0])
            ts = canonical_time_sig(args[1])
            bar_no = int(kw.get("bar", "1"))
            if bar_no < 1:
                raise ValueError(f"Bar number must be >= 1, got {bar_no}")
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived/immutable — thaw it first")
            tp = tr.payload_copy()
            if bar_no == 1:
                if ts == "4/4":
                    tp.pop("time_sig", None)
                else:
                    tp["time_sig"] = ts
            else:
                mcs = [dict(m) for m in (tp.get("meter_changes") or []) if int(m.get("bar", 0)) != bar_no]
                mcs.append({"bar": bar_no, "time_sig": ts})
                mcs.sort(key=lambda m: int(m["bar"]))
                tp["meter_changes"] = mcs
            res = c.update_node(tid, {"payload": tp})
            canon = format_command("track.set_meter", tid, ts, bar=bar_no if bar_no > 1 else None)
            where = f" @ B{bar_no}" if bar_no > 1 else ""
            return f"Track meter = {ts}{where}", res, True, canon

        if v == "track.remove_meter":
            if len(args) < 1 or "bar" not in kw:
                raise ValueError("Usage: track.remove_meter <track_id> bar=<int>")
            tid = self._resolve_node_ref(args[0])
            bar_no = int(kw["bar"])
            if bar_no < 2:
                raise ValueError("Cannot remove base meter at bar 1; use `track.set_meter <id> 4/4` instead")
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived/immutable — thaw it first")
            tp = tr.payload_copy()
            before = list(tp.get("meter_changes") or [])
            after = [dict(m) for m in before if int(m.get("bar", 0)) != bar_no]
            if len(after) == len(before):
                raise LookupError(f"No meter change at bar {bar_no} on track `{tid}`")
            if after:
                tp["meter_changes"] = after
            else:
                tp.pop("meter_changes", None)
            res = c.update_node(tid, {"payload": tp})
            return f"Removed meter change @ B{bar_no}", res, True, format_command("track.remove_meter", tid, bar=bar_no)

        if v == "track.add_marker":
            if len(args) < 1 or "beat" not in kw or "label" not in kw:
                raise ValueError("Usage: track.add_marker <track_id> beat=<float> label=<str> [color=#hex]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived/immutable — thaw it first")
            beat_v = max(0.0, float(kw["beat"]))
            lbl = str(kw["label"]).strip()
            if not lbl:
                raise ValueError("Marker `label` must be non-empty")
            col = str(kw.get("color") or "").strip()
            tp = tr.payload_copy()
            markers = [dict(m) for m in (tp.get("markers") or []) if abs(float(m.get("beat", -999)) - beat_v) > 1e-4]
            item: dict[str, Any] = {"beat": str(round(beat_v, 4)), "label": lbl}
            if col:
                item["color"] = col
            markers.append(item)
            tp["markers"] = markers
            res = c.update_node(tid, {"payload": tp})
            canon = format_command("track.add_marker", tid, beat=round(beat_v, 4), label=lbl, color=col or None)
            return f"Marker '{lbl}' @ beat {beat_v:.2f}", res, True, canon

        if v == "track.remove_marker":
            if len(args) < 1 or "beat" not in kw:
                raise ValueError("Usage: track.remove_marker <track_id> beat=<float>")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived/immutable — thaw it first")
            beat_v = float(kw["beat"])
            tp = tr.payload_copy()
            before = list(tp.get("markers") or [])
            after = [dict(m) for m in before if abs(float(m.get("beat", -999)) - beat_v) > 0.05]
            if len(after) == len(before):
                raise LookupError(f"No marker near beat {beat_v:.2f} on track `{tid}`")
            if after:
                tp["markers"] = after
            else:
                tp.pop("markers", None)
            res = c.update_node(tid, {"payload": tp})
            return f"Removed marker @ beat {beat_v:.2f}", res, True, format_command("track.remove_marker", tid, beat=round(beat_v, 4))

        if v == "track.delete_auto":
            if len(args) < 1 or "auto_id" not in kw:
                raise ValueError("Usage: track.delete_auto <track_id> auto_id=<id>")
            tid = self._resolve_node_ref(args[0])
            aid = kw["auto_id"]
            tr = g.get(tid)
            tp = tr.payload_copy()
            autos = list(tp.get("automations") or [])
            removed = next((a for a in autos if a.get("auto_id") == aid), None)
            if removed is None:
                raise LookupError(f"Automation `{aid}` not found on track `{tid}`")
            tp["automations"] = [a for a in autos if a.get("auto_id") != aid]
            res = c.update_node(tid, {"payload": tp})
            cnid = str(removed.get("curve_node_id") or "")
            if cnid and cnid in g:
                cn = g.get(cnid)
                if not cn.is_named and not g.owner_ids(cnid) and not g.tags_for_node(cnid):
                    c.delete_node(cnid)
            return f"Deleted automation {aid}", res, True, format_command("track.delete_auto", tid, auto_id=aid)

        # ---- Mixer & FX Rack Commands (`SPEC-017`) ----
        if v == "mixer.create_channel":
            if len(args) < 1:
                raise ValueError("Usage: mixer.create_channel <board_id> name=<str> [preset=...]")
            bid = self._resolve_node_ref(args[0])
            name = kw.get("name") or f"Channel {len(g.nodes(kind='mix_channel')) + 1}"
            preset = kw.get("preset", "")
            res = c.command_create_channel({"board_id": bid, "name": name, "preset": preset})
            cid = str(res["node"]["id"])
            self._call_hook("on_graph_changed")
            canon = format_command("mixer.create_channel", bid, name=name, preset=preset or None)
            return f"Added mixer channel {name} ({cid})", res, True, canon

        if v == "mixer.delete_channel":
            if len(args) < 1:
                raise ValueError("Usage: mixer.delete_channel <channel_id>")
            cid = self._resolve_node_ref(args[0])
            res = c.command_delete_channel({"channel_id": cid})
            self._call_hook("on_node_deleted", cid)
            return f"Deleted mixer channel {cid}", res, True, format_command("mixer.delete_channel", cid)

        if v == "mixer.move_channel":
            if len(args) < 2:
                raise ValueError("Usage: mixer.move_channel <board_id> <channel_id> [dir=left|right] [index=<int>]")
            bid = self._resolve_node_ref(args[0])
            cid = self._resolve_node_ref(args[1])
            bd = g.get(bid)
            if bd.kind != "mix_board":
                raise TypeError(f"Expected `mix_board`, got `{bd.kind}` ({bid})")
            if not bd.is_editable:
                raise ValueError(f"Mix board `{bid}` is derived/immutable — thaw it first")
            bp = bd.payload_copy()
            ch_ids = [str(x) for x in (bp.get("channel_ids") or [])]
            if cid not in ch_ids:
                raise LookupError(f"Channel `{cid}` not on mix board `{bid}`")
            cur_idx = ch_ids.index(cid)
            if "index" in kw:
                new_idx = max(0, min(len(ch_ids) - 1, int(kw["index"])))
            else:
                direction = str(kw.get("dir", "")).strip().lower()
                if direction in ("left", "up", "-1"):
                    new_idx = max(0, cur_idx - 1)
                elif direction in ("right", "down", "1", "+1"):
                    new_idx = min(len(ch_ids) - 1, cur_idx + 1)
                else:
                    raise ValueError("Specify dir=left|right or index=<int>")
            if new_idx == cur_idx:
                return f"Channel {cid} already at slot {cur_idx + 1}", {"index": new_idx}, False, format_command("mixer.move_channel", bid, cid, index=new_idx)
            ch_ids.pop(cur_idx)
            ch_ids.insert(new_idx, cid)
            bp["channel_ids"] = ch_ids
            res = c.update_node(bid, {"payload": bp})
            ch_n = g.get(cid) if cid in g else None
            ch_lbl = (ch_n.name or ch_n.label or cid) if ch_n else cid
            canon = format_command("mixer.move_channel", bid, cid, index=new_idx)
            return f"Moved channel {ch_lbl} -> #{new_idx + 1}", {"index": new_idx, **res}, True, canon

        if v == "mixer.set_gain":
            if len(args) < 2:
                raise ValueError("Usage: mixer.set_gain <channel_or_board_id> <db>")
            nid = self._resolve_node_ref(args[0])
            db = max(-48.0, min(12.0, round(float(args[1]), 1)))
            node = g.get(nid)
            if node.kind not in ("mix_channel", "mix_board"):
                raise TypeError(f"Expected `mix_channel` or `mix_board`, got `{node.kind}` ({nid})")
            gnid = node.payload.get("gain_node_id")
            if gnid and str(gnid) in g:
                gn = g.get(str(gnid))
                if not gn.is_editable:
                    raise ValueError(f"Gain node `{gn.id}` is derived/immutable — thaw it first")
                res = c.update_node(gn.id, {"payload": {"value": Decimal(str(db)), "unit": "dB"}})
            else:
                npay = node.payload_copy()
                npay["gain_db"] = Decimal(str(db))
                res = c.update_node(nid, {"payload": npay})
            self._call_hook("on_mixer_live_update", nid, "gain_db", db)
            return f"Gain {node.name or nid} = {db:+.1f} dB", res, True, format_command("mixer.set_gain", nid, db)

        if v == "mixer.set_pan":
            if len(args) < 2:
                raise ValueError("Usage: mixer.set_pan <channel_id> <pan>")
            nid = self._resolve_node_ref(args[0])
            pan = max(-1.0, min(1.0, round(float(args[1]), 2)))
            node = g.get(nid)
            if node.kind != "mix_channel":
                raise TypeError(f"Expected `mix_channel`, got `{node.kind}` ({nid})")
            pnid = node.payload.get("pan_node_id")
            if pnid and str(pnid) in g:
                pn = g.get(str(pnid))
                if not pn.is_editable:
                    raise ValueError(f"Pan node `{pn.id}` is derived/immutable — thaw it first")
                res = c.update_node(pn.id, {"payload": {"value": Decimal(str(pan)), "unit": "pan"}})
            else:
                npay = node.payload_copy()
                npay["pan"] = Decimal(str(pan))
                res = c.update_node(nid, {"payload": npay})
            self._call_hook("on_mixer_live_update", nid, "pan", pan)
            return f"Pan {node.name or nid} = {pan:+.2f}", res, True, format_command("mixer.set_pan", nid, pan)

        if v in ("mixer.toggle_mute", "mixer.toggle_solo"):
            if len(args) < 1:
                raise ValueError(f"Usage: {v} <channel_id>")
            nid = self._resolve_node_ref(args[0])
            node = g.get(nid)
            if node.kind != "mix_channel":
                raise TypeError(f"Expected `mix_channel`, got `{node.kind}` ({nid})")
            field = "mute" if v == "mixer.toggle_mute" else "solo"
            npay = node.payload_copy()
            new_val = not bool(npay.get(field, False))
            npay[field] = new_val
            res = c.update_node(nid, {"payload": npay})
            self._call_hook("on_mixer_live_update", nid, field, new_val)
            return f"{field.title()} {node.name or nid} = {'ON' if new_val else 'OFF'}", res, True, format_command(v, nid)

        if v == "mixer.bounce":
            if len(args) < 1:
                raise ValueError("Usage: mixer.bounce <board_id>")
            bid = self._resolve_node_ref(args[0])
            res = c.command_bounce_mix({"board_id": bid})
            self._call_hook("on_rendered", res)
            return f"Bounced mix {res['node']['id']}", res, not bool(res.get("cache_hit")), format_command("mixer.bounce", bid)

        if v == "fx.apply_preset":
            if len(args) < 2:
                raise ValueError("Usage: fx.apply_preset <fx_chain_id> <preset>")
            fid = self._resolve_node_ref(args[0])
            preset = args[1].strip()
            if preset not in FX_ROLE_PRESETS:
                raise ValueError(f"Unknown FX preset `{preset}` (available: {', '.join(sorted(FX_ROLE_PRESETS))})")
            fn = g.get(fid)
            if fn.kind != "fx_chain":
                raise TypeError(f"Expected `fx_chain`, got `{fn.kind}` ({fid})")
            res = c.update_node(fid, {"payload": {"modules": [dict(m) for m in FX_ROLE_PRESETS[preset]], "preset": preset}})
            return f"Applied FX preset `{preset}` to {fn.name or fid}", res, True, format_command("fx.apply_preset", fid, preset)

        if v == "fx.toggle_module":
            if len(args) < 1 or "idx" not in kw:
                raise ValueError("Usage: fx.toggle_module <fx_chain_id> idx=<int>")
            fid = self._resolve_node_ref(args[0])
            idx = int(kw["idx"])
            fn = g.get(fid)
            fp = fn.payload_copy()
            mods = [dict(m) for m in (fp.get("modules") or [])]
            if not (0 <= idx < len(mods)):
                raise IndexError(f"FX module index {idx} out of range")
            mods[idx]["enabled"] = not bool(mods[idx].get("enabled", True))
            fp["modules"] = mods
            res = c.update_node(fid, {"payload": fp})
            st = "ON" if mods[idx]["enabled"] else "BYP"
            return f"FX {mods[idx].get('type', '?').upper()} -> {st}", res, True, format_command("fx.toggle_module", fid, idx=idx)

        if v == "fx.set_param":
            if len(args) < 1 or "idx" not in kw or "key" not in kw or "value" not in kw:
                raise ValueError("Usage: fx.set_param <fx_chain_id> idx=<int> key=<str> value=<val>")
            fid = self._resolve_node_ref(args[0])
            idx = int(kw["idx"])
            key = kw["key"].strip()
            fn = g.get(fid)
            fp = fn.payload_copy()
            mods = [dict(m) for m in (fp.get("modules") or [])]
            if not (0 <= idx < len(mods)):
                raise IndexError(f"FX module index {idx} out of range")
            mod = mods[idx]
            if str(mod.get("type", "")).lower() == "wasm_fx" and key == "cartridge_id":
                cart = resolve_fx_cartridge(str(kw["value"]).strip())
                mod["cartridge_id"] = cart.id
                mod["knobs"] = cart.default_knob_values()
                fp["modules"] = mods
                res = c.update_node(fid, {"payload": fp})
                return (
                    f"WASM FX -> {cart.name}",
                    res,
                    True,
                    format_command("fx.set_param", fid, idx=idx, key="cartridge_id", value=cart.id),
                )
            if str(mod.get("type", "")).lower() == "wasm_fx" and key.startswith("knob."):
                kid = key[len("knob.") :].strip()
                raw_v = float(kw["value"])
                val = round(raw_v, 4)
                try:
                    cart = resolve_fx_cartridge(str(mod.get("cartridge_id") or ""))
                    k_spec = next((k for k in cart.knobs if k.id == kid), None)
                    if k_spec is not None:
                        val = round(k_spec.clamp_value(raw_v), 4)
                except Exception:
                    pass
                knobs_d = dict(mod.get("knobs") or {})
                knobs_d[kid] = val
                mod["knobs"] = knobs_d
                fp["modules"] = mods
                res = c.update_node(fid, {"payload": fp})
                return (
                    f"WASM FX.{kid} = {val:g}",
                    res,
                    True,
                    format_command("fx.set_param", fid, idx=idx, key=key, value=val),
                )
            val = round(float(kw["value"]), 3)
            mod[key] = val
            fp["modules"] = mods
            res = c.update_node(fid, {"payload": fp})
            return f"FX {mod.get('type', '?').upper()}.{key} = {val:g}", res, True, format_command("fx.set_param", fid, idx=idx, key=key, value=val)

        if v == "mixer.set_send":
            if len(args) < 1 or "send_id" not in kw or "level" not in kw:
                raise ValueError("Usage: mixer.set_send <channel_id> send_id=<id> level=<0..1.5>")
            cid = self._resolve_node_ref(args[0])
            sid = kw["send_id"]
            lvl = max(0.0, min(1.5, round(float(kw["level"]), 2)))
            ch = g.get(cid)
            if ch.kind != "mix_channel":
                raise TypeError(f"Expected `mix_channel`, got `{ch.kind}` ({cid})")
            sends = list(ch.payload.get("sends") or []) if isinstance(ch.payload.get("sends"), list) else []
            target_s = next((s for s in sends if s.get("send_id") == sid), None)
            if target_s is None:
                raise LookupError(f"Send `{sid}` not found on channel `{cid}`")
            lnid = target_s.get("level_node_id")
            if lnid and str(lnid) in g:
                ln = g.get(str(lnid))
                if not ln.is_editable:
                    raise ValueError(f"Send level node `{ln.id}` is derived/immutable — thaw it first")
                res = c.update_node(ln.id, {"payload": {"value": Decimal(str(lvl)), "unit": "send"}})
            else:
                cp = ch.payload_copy()
                for s in cp["sends"]:
                    if s.get("send_id") == sid:
                        s["level"] = Decimal(str(lvl))
                res = c.update_node(cid, {"payload": cp})
            return f"Send {sid} = {lvl:.2f}", res, True, format_command("mixer.set_send", cid, send_id=sid, level=lvl)

        if v == "fx.add_module":
            if len(args) < 1 or "type" not in kw:
                raise ValueError("Usage: fx.add_module <fx_chain_id> type=<hpf|eq3|comp|drive|chorus|delay|room|limiter|wasm_fx> [cartridge=<id>]")
            fid = self._resolve_node_ref(args[0])
            raw_type = kw["type"].strip()
            mtype = raw_type.lower()
            cart_override = str(kw.get("cartridge") or "").strip()
            if mtype.startswith("wasm_fx:"):
                cart_override = raw_type.split(":", 1)[1].strip()
                mtype = "wasm_fx"
            fn = g.get(fid)
            fp = fn.payload_copy()
            mods = [dict(m) for m in (fp.get("modules") or [])]
            if mtype == "wasm_fx":
                if cart_override:
                    cart = resolve_fx_cartridge(cart_override)
                else:
                    avail = discover_fx_cartridges()
                    if not avail:
                        raise LookupError("No WASM FX cartridges found in models/wasm_fx/")
                    cart = avail[0]
                mods.append(
                    {
                        "type": "wasm_fx",
                        "enabled": True,
                        "cartridge_id": cart.id,
                        "knobs": cart.default_knob_values(),
                    }
                )
                fp["modules"] = mods
                res = c.update_node(fid, {"payload": fp})
                return (
                    f"Added ⚡ {cart.name} to {fn.name or fid}",
                    res,
                    True,
                    format_command("fx.add_module", fid, type="wasm_fx", cartridge=cart.id),
                )
            if mtype not in FX_MODULE_DEFAULTS:
                raise ValueError(f"Unknown FX module type `{mtype}` (valid: {', '.join(sorted(FX_MODULE_DEFAULTS))}, wasm_fx)")
            mods.append(dict(FX_MODULE_DEFAULTS[mtype]))
            fp["modules"] = mods
            res = c.update_node(fid, {"payload": fp})
            return f"Added {mtype.upper()} to {fn.name or fid}", res, True, format_command("fx.add_module", fid, type=mtype)

        if v == "wasm_fx.import":
            if len(args) < 1:
                raise ValueError("Usage: wasm_fx.import <archive.sswasmfx.zip>")
            cart = import_sswasmfx_archive(Path(args[0]).expanduser())
            return (
                f"Imported WASM FX `{cart.name}` ({cart.id})",
                {"cartridge": cart.to_summary_dict()},
                True,
                format_command("wasm_fx.import", args[0]),
            )

        if v == "fx.remove_module":
            if len(args) < 1 or "idx" not in kw:
                raise ValueError("Usage: fx.remove_module <fx_chain_id> idx=<int>")
            fid = self._resolve_node_ref(args[0])
            idx = int(kw["idx"])
            fn = g.get(fid)
            fp = fn.payload_copy()
            mods = [dict(m) for m in (fp.get("modules") or [])]
            if not (0 <= idx < len(mods)):
                raise IndexError(f"FX module index {idx} out of range")
            removed = mods.pop(idx)
            fp["modules"] = mods
            res = c.update_node(fid, {"payload": fp})
            return f"Removed {str(removed.get('type', '?')).upper()}", res, True, format_command("fx.remove_module", fid, idx=idx)

        if v == "mixer.set_channel_key":
            if len(args) < 2:
                raise ValueError("Usage: mixer.set_channel_key <channel_id> <key>")
            cid = self._resolve_node_ref(args[0])
            new_key = args[1].strip()
            if not new_key:
                raise ValueError("Channel key cannot be empty")
            ch = g.get(cid)
            if ch.kind != "mix_channel":
                raise TypeError(f"Expected `mix_channel`, got `{ch.kind}` ({cid})")
            cp = ch.payload_copy()
            cp["channel_key"] = new_key
            res = c.update_node(cid, {"payload": cp})
            norm_k = str(res["node"]["payload"]["channel_key"])
            return f"Routing key -> {norm_k}", res, True, format_command("mixer.set_channel_key", cid, norm_k)

        if v == "mixer.set_lufs":
            if len(args) < 2:
                raise ValueError("Usage: mixer.set_lufs <board_id> <lufs>")
            bid = self._resolve_node_ref(args[0])
            lufs = round(float(args[1]), 1)
            if not (-24.0 <= lufs <= -6.0):
                raise ValueError(f"Target LUFS must be in [-24, -6], got {lufs}")
            bd = g.get(bid)
            if bd.kind != "mix_board":
                raise TypeError(f"Expected `mix_board`, got `{bd.kind}` ({bid})")
            lnid = bd.payload.get("target_lufs_node_id")
            if lnid and str(lnid) in g:
                ln = g.get(str(lnid))
                if not ln.is_editable:
                    raise ValueError(f"Target LUFS node `{ln.id}` is derived/immutable — thaw it first")
                res = c.update_node(ln.id, {"payload": {"value": Decimal(str(lufs)), "unit": "LUFS"}})
            else:
                bp = bd.payload_copy()
                bp["target_lufs"] = Decimal(str(lufs))
                res = c.update_node(bid, {"payload": bp})
            return f"Target LUFS = {lufs:.1f}", res, True, format_command("mixer.set_lufs", bid, lufs)

        if v == "mixer.add_send":
            if len(args) < 1 or "target" not in kw:
                raise ValueError("Usage: mixer.add_send <channel_id> target=<target_ch_id> [level=0.20] [pre_fader=false]")
            cid = self._resolve_node_ref(args[0])
            tgt_id = self._resolve_node_ref(kw["target"])
            if cid == tgt_id:
                raise ValueError("Cannot route a channel send to itself")
            ch = g.get(cid)
            tgt = g.get(tgt_id)
            if ch.kind != "mix_channel" or tgt.kind != "mix_channel":
                raise TypeError("Both source and target of `mixer.add_send` must be `mix_channel` nodes")
            lvl = max(0.0, min(1.5, round(float(kw.get("level", "0.2")), 2)))
            pre = _as_bool(kw.get("pre_fader"), False)
            sends = list(ch.payload.get("sends") or []) if isinstance(ch.payload.get("sends"), list) else []
            if any(s.get("target_channel_id") == tgt_id for s in sends):
                raise ValueError(f"Channel `{cid}` already sends to `{tgt_id}`")
            lvl_res = c.create_node({"kind": "decimal", "name": "", "payload": {"value": Decimal(str(lvl)), "unit": "send"}})
            lvl_id = str(lvl_res["node"]["id"])
            sid = kw.get("send_id") or f"s_{tgt.payload.get('channel_key', tgt_id)[-8:]}_{len(sends) + 1}"
            try:
                cp = ch.payload_copy()
                cur_s = list(cp.get("sends") or []) if isinstance(cp.get("sends"), list) else []
                cur_s.append({"send_id": sid, "target_channel_id": tgt_id, "level_node_id": lvl_id, "pre_fader": pre})
                cp["sends"] = cur_s
                res = c.update_node(cid, {"payload": cp})
            except Exception:
                if lvl_id in g:
                    c.delete_node(lvl_id)
                raise
            canon = format_command("mixer.add_send", cid, target=tgt_id, level=lvl, pre_fader=pre)
            return f"Added send -> {tgt.name or tgt_id}", {"send_id": sid, **res}, True, canon

        if v == "mixer.remove_send":
            if len(args) < 1 or "send_id" not in kw:
                raise ValueError("Usage: mixer.remove_send <channel_id> send_id=<id>")
            cid = self._resolve_node_ref(args[0])
            sid = kw["send_id"]
            ch = g.get(cid)
            if ch.kind != "mix_channel":
                raise TypeError(f"Expected `mix_channel`, got `{ch.kind}` ({cid})")
            sends = list(ch.payload.get("sends") or []) if isinstance(ch.payload.get("sends"), list) else []
            removed = next((s for s in sends if s.get("send_id") == sid), None)
            if removed is None:
                raise LookupError(f"Send `{sid}` not found on channel `{cid}`")
            cp = ch.payload_copy()
            cp["sends"] = [s for s in sends if s.get("send_id") != sid]
            res = c.update_node(cid, {"payload": cp})
            lnid = str(removed.get("level_node_id") or "")
            if lnid and lnid in g:
                ln = g.get(lnid)
                if not ln.is_named and not g.owner_ids(lnid) and not g.tags_for_node(lnid):
                    c.delete_node(lnid)
            return f"Removed send {sid}", res, True, format_command("mixer.remove_send", cid, send_id=sid)

        if v == "mixer.toggle_send_pre":
            if len(args) < 1 or "send_id" not in kw:
                raise ValueError("Usage: mixer.toggle_send_pre <channel_id> send_id=<id>")
            cid = self._resolve_node_ref(args[0])
            sid = kw["send_id"]
            ch = g.get(cid)
            if ch.kind != "mix_channel":
                raise TypeError(f"Expected `mix_channel`, got `{ch.kind}` ({cid})")
            cp = ch.payload_copy()
            sends = [dict(s) for s in (cp.get("sends") or [])] if isinstance(cp.get("sends"), list) else []
            target_s = next((s for s in sends if s.get("send_id") == sid), None)
            if target_s is None:
                raise LookupError(f"Send `{sid}` not found on channel `{cid}`")
            new_pre = not bool(target_s.get("pre_fader", False))
            target_s["pre_fader"] = new_pre
            cp["sends"] = sends
            res = c.update_node(cid, {"payload": cp})
            return f"Send {sid} -> {'PRE' if new_pre else 'POST'}", res, True, format_command("mixer.toggle_send_pre", cid, send_id=sid)

        if v == "fx.move_module":
            if len(args) < 1 or "idx" not in kw or "dir" not in kw:
                raise ValueError("Usage: fx.move_module <fx_chain_id> idx=<int> dir=-1|1")
            fid = self._resolve_node_ref(args[0])
            idx = int(kw["idx"])
            delta = -1 if int(kw["dir"]) < 0 else 1
            fn = g.get(fid)
            fp = fn.payload_copy()
            mods = [dict(m) for m in (fp.get("modules") or [])]
            nxt = idx + delta
            if not (0 <= idx < len(mods)) or not (0 <= nxt < len(mods)):
                raise IndexError("Cannot move FX module past chain boundary")
            mods[idx], mods[nxt] = mods[nxt], mods[idx]
            fp["modules"] = mods
            res = c.update_node(fid, {"payload": fp})
            return f"Moved {str(mods[nxt].get('type', '?')).upper()} {'left' if delta < 0 else 'right'}", res, True, format_command("fx.move_module", fid, idx=idx, dir=delta)

        if v == "fx.set_sidechain":
            if len(args) < 1 or "idx" not in kw or "source" not in kw:
                raise ValueError("Usage: fx.set_sidechain <fx_chain_id> idx=<int> source=<channel_id|none>")
            fid = self._resolve_node_ref(args[0])
            idx = int(kw["idx"])
            src_raw = kw["source"].strip()
            fn = g.get(fid)
            fp = fn.payload_copy()
            mods = [dict(m) for m in (fp.get("modules") or [])]
            if not (0 <= idx < len(mods)):
                raise IndexError(f"FX module index {idx} out of range")
            if src_raw.lower() in ("", "none", "off"):
                mods[idx].pop("sidechain_node_id", None)
                lbl = "None"
            else:
                src_id = self._resolve_node_ref(src_raw)
                src_n = g.get(src_id)
                mods[idx]["sidechain_node_id"] = src_id
                lbl = src_n.name or src_id
            fp["modules"] = mods
            res = c.update_node(fid, {"payload": fp})
            return f"Sidechain -> {lbl}", res, True, format_command("fx.set_sidechain", fid, idx=idx, source=src_raw)

        if v == "export.master":
            tid = self._resolve_node_ref(kw["track"]) if kw.get("track") else None
            mid = self._resolve_node_ref(kw["mixer"]) if kw.get("mixer") else None
            if mid is None:
                m_tag = g.get_tag_node("project.master")
                mid = m_tag.id if m_tag is not None and m_tag.kind == "mix_board" else None
            # Prefer rendering active track against master mixer; fall back to latest realization if track empty
            out_node: dict[str, Any] | None = None
            if tid is None:
                tracks = g.nodes(kind="track")
                tid = next((t.id for t in tracks if t.payload.get("clips")), tracks[0].id if tracks else None)
            if tid and tid in g and g.get(tid).payload.get("clips"):
                r = c.command_render_arrangement({"track_id": tid, "mixer_id": mid})
                out_node = r["node"]
                self._call_hook("on_rendered", r)
            elif mid and mid in g:
                # Check if any channel has direct placements
                bd = g.get(mid)
                has_pl = any(g.get(str(cid)).payload.get("placements") for cid in (bd.payload.get("channel_ids") or ()) if str(cid) in g)
                if has_pl:
                    r = c.command_bounce_mix({"board_id": mid})
                    out_node = r["node"]
                    self._call_hook("on_rendered", r)
            if out_node is None:
                reals = g.nodes(kind="realization")
                if not reals:
                    raise ValueError("Nothing to export — place clips on a track or render a take first")
                out_node = {"id": reals[-1].id, "payload": reals[-1].payload}

            sha = str(out_node["payload"]["audio_sha256"])
            pcm, sr = read_audio_file(c.blob_store.path_for(sha), target_sr=48000)
            pcm = ensure_stereo_f32(pcm)
            peak = float(np.max(np.abs(pcm))) if len(pcm) else 0.0
            rms = float(np.sqrt(np.mean(np.square(pcm.astype(np.float64))))) if len(pcm) else 0.0
            peak_dbfs = round(20.0 * math.log10(max(1e-9, peak)), 2)
            rms_db = round(20.0 * math.log10(max(1e-9, rms)), 2)
            dur_sec = round(len(pcm) / float(sr), 3)

            raw_path = kw.get("path", "").strip()
            out_path = Path(raw_path).expanduser() if raw_path else (c.project_dir / "exports" / f"{c.project_dir.name}_master.wav")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            write_audio_file(out_path, pcm, sr)
            data = {
                "path": str(out_path.resolve()),
                "duration_sec": dur_sec,
                "peak_dbfs": peak_dbfs,
                "rms_db": rms_db,
                "source_node_id": out_node["id"],
            }
            canon = format_command("export.master", path=str(out_path))
            return f"Exported {out_path.name} ({dur_sec:.1f}s · peak {peak_dbfs:+.1f} dBFS · RMS {rms_db:+.1f} dB)", data, False, canon

        # ---- Engine & Graph ----
        if v == "render.run":
            if len(args) < 2:
                raise ValueError("Usage: render.run <phrase_id> <voice_id> [seed=42] [engine=guide_synth]")
            pid = self._resolve_node_ref(args[0])
            vid = self._resolve_node_ref(args[1])
            seed = int(kw.get("seed", "42"))
            seed_nid = self._resolve_node_ref(kw["seed_node_id"]) if kw.get("seed_node_id") else None
            eng = kw.get("engine")
            async_m = _as_bool(kw.get("async"), False)
            body: dict[str, Any] = {"phrase_id": pid, "voice_id": vid, "seed": seed, "engine_id": eng}
            if seed_nid:
                body["seed_node_id"] = seed_nid
            if async_m and "enqueue_nodes" in self.view_hooks:
                res = c.prepare_render_placeholder(body)
                self._call_hook("on_rendered", res)
                canon = format_command("render.run", pid, vid, seed=seed, engine=eng)
                if res.get("cache_hit"):
                    return f"Anchored existing clip {res['node']['id']}", res, False, canon
                self._call_hook("enqueue_nodes", [res["node"]["id"]])
                return f"Queued take {res['node']['id']}", res, True, canon
            # Ship-anchor fast-path: if an identical clip is already derived, point straight to it!
            anchored = c.resolve_render_anchor(pid, vid, seed=seed, engine_id=eng)
            if anchored is not None and (eng is None or anchored.origin is not None and anchored.origin.command == f"audio.render.{eng}"):
                res = c.command_render({"phrase_id": pid, "voice_id": vid, "seed": seed, "engine_id": eng})
                self._call_hook("on_rendered", res)
                canon = format_command("render.run", pid, vid, seed=seed, engine=eng)
                return f"Anchored existing clip {res['node']['id']}", res, False, canon
            if async_m and "enqueue_render" in self.view_hooks:
                self._call_hook("enqueue_render", pid, vid, seed, eng, True, seed_nid)
                canon = format_command("render.run", pid, vid, seed=seed, engine=eng)
                return f"Queued render ({eng or 'auto'})", {"queued": True}, False, canon
            res = c.command_render(body)
            self._call_hook("on_rendered", res)
            canon = format_command("render.run", pid, vid, seed=seed, engine=eng)
            verb_s = "Anchored existing clip" if res.get("cache_hit") else "Rendered"
            return f"{verb_s} {res['node']['id']}", res, not bool(res.get("cache_hit")), canon

        if v == "graph.refresh_stale":
            active_only = _as_bool(kw.get("active_only"), True)
            async_m = _as_bool(kw.get("async"), False)
            if async_m and "enqueue_nodes" in self.view_hooks:
                q_ids = c.plan_stale_recompute(active_only=active_only)
                canon = format_command("graph.refresh_stale", active_only=active_only)
                if not q_ids:
                    return "No stale nodes to refresh", {"queued_ids": [], "queued": False}, False, canon
                self._call_hook("enqueue_nodes", q_ids)
                return f"Queued {len(q_ids)} stale node(s)", {"queued_ids": q_ids, "queued": True}, False, canon
            res = c.recompute_all_stale({"active_only": active_only})
            canon = format_command("graph.refresh_stale", active_only=active_only)
            return f"Refreshed {len(res['refreshed_ids'])} stale node(s)", res, True, canon

        if v == "graph.prune_unused":
            res = c.prune_unused_takes()
            self._call_hook("on_graph_changed")
            return f"Pruned {len(res['pruned_ids'])} unused take(s)", res, True, "graph.prune_unused"

        # ---- Transport & View ----
        if v == "transport.play":
            mode = args[0] if args else kw.get("mode", "melody")
            self._call_hook("transport_play", mode)
            return f"Play ({mode})", {"mode": mode}, False, format_command("transport.play", mode)

        if v == "transport.stop":
            self._call_hook("transport_stop")
            return "Stop", {}, False, "transport.stop"

        if v in ("view.canvas", "view.lineage"):
            self._call_hook("view_canvas")
            return "Lineage view", {}, False, "view.lineage"

        if v in ("view.lab", "view.forge"):
            self._call_hook("view_lab")
            return "Phrase Lab view", {}, False, "view.lab"

        if v == "view.toggle_outliner":
            val = _as_bool(args[0], True) if args else None
            self._call_hook("view_toggle_outliner", val)
            canon = format_command("view.toggle_outliner", val) if val is not None else "view.toggle_outliner"
            return "Toggled DAG outliner", {"value": val}, False, canon

        if v == "view.focus":
            if len(args) < 1:
                raise ValueError("Usage: view.focus <node_id>")
            nid = self._resolve_node_ref(args[0])
            open_ed = _as_bool(kw.get("open_editor"), True)
            self._call_hook("view_focus", nid, open_ed)
            return f"Focused {nid}", {"node_id": nid}, False, format_command("view.focus", nid, open_editor=open_ed)

        if v == "focus.kind":
            if len(args) < 1:
                raise ValueError("Usage: focus.kind <kind> [open_editor=true]")
            kind = args[0].strip().lower()
            open_ed = _as_bool(kw.get("open_editor"), True)
            if not g.nodes(kind=kind):
                raise LookupError(f"No nodes of kind `{kind}` exist in the project")
            focused_id = self._call_hook("focus_kind", kind, open_ed)
            if not focused_id:
                focused_id = g.nodes(kind=kind)[0].id
            return (
                f"Focused {kind}: {focused_id}",
                {"kind": kind, "node_id": focused_id},
                False,
                format_command("focus.kind", kind, open_editor=open_ed),
            )

        if v == "view.zoom":
            if len(args) < 1:
                raise ValueError("Usage: view.zoom <px_per_beat>")
            px = float(args[0])
            self._call_hook("view_zoom", px)
            return f"Zoom {px:g}px/beat", {"px_per_beat": px}, False, format_command("view.zoom", px)

        if v == "view.snap":
            if len(args) < 1:
                raise ValueError("Usage: view.snap <beats>")
            sb = float(args[0])
            self._call_hook("view_snap", sb)
            return f"Snap {sb:g} beats", {"snap_beats": sb}, False, format_command("view.snap", sb)

        if v == "view.loop":
            if not args or str(args[0]).strip().lower() in ("off", "clear", "none"):
                self._call_hook("view_loop", None, None, "clear")
                return "Track loop cleared", {"loop": None}, False, "view.loop off"
            if str(args[0]).strip().lower() == "toggle":
                self._call_hook("view_loop", None, None, "toggle")
                return "Track loop toggled", {"action": "toggle"}, False, "view.loop toggle"
            if len(args) < 2:
                raise ValueError("Usage: view.loop <start_beat> <end_beat> | off | toggle")
            b0 = max(0.0, float(args[0]))
            b1 = float(args[1])
            if b1 <= b0:
                raise ValueError(f"Loop end beat ({b1}) must be > start beat ({b0})")
            self._call_hook("view_loop", b0, b1, "set")
            return f"Track loop [{b0:g}..{b1:g}] beats", {"start_beat": b0, "end_beat": b1}, False, format_command("view.loop", b0, b1)

        if v == "phrase.set_mask":
            if len(args) < 1:
                raise ValueError("Usage: phrase.set_mask <phrase_id> [<mask_phrase_id|off>] [enforce=true|false]")
            pid = self._resolve_node_ref(args[0])
            pnode = g.get(pid)
            if pnode.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{pnode.kind}` ({pid})")
            raw_m = (args[1] if len(args) >= 2 else kw.get("mask", "")).strip()
            enf_arg = _as_bool(kw.get("enforce"), True) if "enforce" in kw else None
            patch: dict[str, Any] = {}
            if raw_m:
                if raw_m.lower() in ("off", "none", "clear"):
                    patch["mask_phrase_id"] = None
                    patch["mask_enforce"] = None
                else:
                    mid = self._resolve_node_ref(raw_m)
                    mn = g.get(mid)
                    if mn.kind != "phrase":
                        raise TypeError(f"Expected `phrase` node for mask, got `{mn.kind}` ({mid})")
                    if mid == pid:
                        raise ValueError("A phrase cannot mask itself")
                    patch["mask_phrase_id"] = mid
                    if enf_arg is None and "mask_enforce" not in pnode.metadata:
                        patch["mask_enforce"] = True
            if enf_arg is not None:
                patch["mask_enforce"] = enf_arg
            res = c.update_metadata(pid, patch)
            self._call_hook("on_graph_changed")
            saved_m = res["node"]["metadata"].get("mask_phrase_id")
            saved_e = bool(res["node"]["metadata"].get("mask_enforce", True))
            lbl_s = f"Phrase mask on `{pid}`: {saved_m} ({'Lock' if saved_e else 'Free'})" if saved_m else f"Cleared phrase mask on `{pid}`"
            canon = format_command("phrase.set_mask", pid, saved_m or "off", enforce=saved_e if saved_m else None)
            return lbl_s, {"node": res["node"], "mask_phrase_id": saved_m, "enforce": saved_e}, True, canon

        if v == "phrase.set_grid":
            if len(args) < 1:
                raise ValueError(
                    "Usage: phrase.set_grid <phrase_id> [default_subdiv=1..12] [default_ratios=2,1|none] "
                    "[span=start:end div=1..12 ratios=...] [clear_span=start:end] [reset=true]"
                )
            pid = self._resolve_node_ref(args[0])
            pnode = g.get(pid)
            if pnode.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{pnode.kind}` ({pid})")
            cur_grid = normalize_rhythm_grid(pnode.metadata.get("rhythm_grid"))
            if _as_bool(kw.get("reset"), False):
                cur_grid = default_rhythm_grid(2)
            if "default_subdiv" in kw:
                ds = int(kw["default_subdiv"])
                dr = kw.get("default_ratios")
                if dr is not None and str(dr).strip().lower() in ("none", "off", "equal", ""):
                    dr = None
                cur_grid = normalize_rhythm_grid({
                    **cur_grid,
                    "default_subdiv": ds,
                    "default_ratios": dr if "default_ratios" in kw else (cur_grid.get("default_ratios") if ds == cur_grid["default_subdiv"] else None),
                })
            elif "default_ratios" in kw:
                dr_raw = str(kw["default_ratios"]).strip()
                dr_val: Any = None if dr_raw.lower() in ("none", "off", "equal", "") else dr_raw
                cur_grid = normalize_rhythm_grid({**cur_grid, "default_ratios": dr_val})
            if "clear_span" in kw:
                parts = str(kw["clear_span"]).split(":")
                if len(parts) != 2:
                    raise ValueError("`clear_span` must be `start:end` (e.g. `3:4`)")
                cur_grid = clear_grid_span(cur_grid, float(parts[0]), float(parts[1]))
            if "span" in kw:
                parts = str(kw["span"]).split(":")
                if len(parts) != 2:
                    raise ValueError("`span` must be `start:end` (e.g. `3:4`)")
                sp_s, sp_e = float(parts[0]), float(parts[1])
                sp_div = int(kw.get("div", 3))
                sp_rat_raw = kw.get("ratios")
                sp_rat: Any = None if (sp_rat_raw is None or str(sp_rat_raw).strip().lower() in ("none", "off", "equal", "")) else sp_rat_raw
                if _as_bool(kw.get("per_beat"), False) and (sp_e - sp_s) > 1.0 + 1e-4:
                    cur_b = sp_s
                    while cur_b < sp_e - 1e-4:
                        nxt_b = min(sp_e, round(cur_b + 1.0, 4))
                        cur_grid = set_grid_span(cur_grid, cur_b, nxt_b, sp_div, ratios=sp_rat)
                        cur_b = nxt_b
                else:
                    cur_grid = set_grid_span(cur_grid, sp_s, sp_e, sp_div, ratios=sp_rat)

            patch_val = None if is_default_grid(cur_grid) else cur_grid
            res = c.update_metadata(pid, {"rhythm_grid": patch_val})
            self._call_hook("on_graph_changed")
            lbl_s = f"Updated rhythm grid on `{pid}`" if patch_val is not None else f"Reset rhythm grid on `{pid}`"
            canon = format_command("phrase.set_grid", pid, **kw)
            return lbl_s, {"node": res["node"], "rhythm_grid": cur_grid}, True, canon

        if v == "view.mask":
            raw_m = (args[0] if args else kw.get("phrase", "")).strip()
            enf_arg = _as_bool(kw.get("enforce"), True) if "enforce" in kw else None
            if not raw_m and enf_arg is not None:
                self._call_hook("view_mask_enforce", enf_arg)
                return f"Phrase mask {'locked' if enf_arg else 'free (guide only)'}", {"enforce": enf_arg}, False, format_command("view.mask", enforce=enf_arg)
            if not raw_m or raw_m.lower() in ("off", "none", "clear"):
                self._call_hook("view_mask", None)
                return "Phrase mask off", {"mask_phrase_id": None}, False, "view.mask off"
            mid = self._resolve_node_ref(raw_m)
            mn = g.get(mid)
            if mn.kind != "phrase":
                raise TypeError(f"Expected `phrase` node for mask, got `{mn.kind}` ({mid})")
            self._call_hook("view_mask", mid)
            if enf_arg is not None:
                self._call_hook("view_mask_enforce", enf_arg)
            return f"Phrase mask: {mn.name or mn.label or mid}", {"mask_phrase_id": mid, "enforce": enf_arg}, False, format_command("view.mask", mid, enforce=enf_arg)

        if v == "studio.rec_start":
            tw = int(kw.get("width", "1920"))
            th = int(kw.get("height", "1080"))
            fps = int(kw.get("fps", "30"))
            stem = str(kw.get("name", "")).strip()
            out_p = self._call_hook("studio_rec_start", width=tw, height=th, fps=fps, stem=stem)
            return f"Recording {tw}x{th} video + 48kHz audio...", {"mp4_path": str(out_p or "")}, False, format_command("studio.rec_start", width=tw, height=th, fps=fps)

        if v == "studio.rec_stop":
            wait_ex = _as_bool(kw.get("wait"), False)
            res_rec = self._call_hook("studio_rec_stop", wait=wait_ex)
            mp4_s = str(res_rec) if res_rec else ""
            msg_s = f"Exporting YouTube MP4 -> {mp4_s}" if mp4_s else "Recording stopped"
            return msg_s, {"mp4_path": mp4_s}, False, format_command("studio.rec_stop", wait=wait_ex if wait_ex else None)

        if v == "view.seed":
            if len(args) < 1:
                raise ValueError("Usage: view.seed <int>")
            sv = int(args[0])
            self._call_hook("view_seed", sv)
            return f"Seed {sv}", {"seed": sv}, False, format_command("view.seed", sv)

        if v == "view.select_voice":
            if len(args) < 1:
                raise ValueError("Usage: view.select_voice <voice_id>")
            vid = self._resolve_node_ref(args[0])
            self._call_hook("view_select_voice", vid)
            return f"Selected voice {vid}", {"voice_id": vid}, False, format_command("view.select_voice", vid)

        if v == "view.toggle_hidden":
            val = _as_bool(args[0], True) if args else None
            self._call_hook("view_toggle_hidden", val)
            canon = format_command("view.toggle_hidden", val) if val is not None else "view.toggle_hidden"
            return "Toggled hidden nodes", {"value": val}, False, canon

        if v == "project.reload":
            diff = c.sync_from_disk_if_changed(force=True)
            if diff is not None and diff.has_changes:
                summary_part = diff.summary(c.graph)
                self._undo_labels.append(f"External sync ({summary_part})")
                self._redo_labels.clear()
                self._call_hook("on_external_sync", diff)
                self._call_hook("on_graph_changed")
                return (
                    f"Synced: {summary_part}",
                    {
                        "changed": True,
                        "added": list(diff.added),
                        "updated": list(diff.updated),
                        "removed": list(diff.removed),
                        "tags_changed": list(diff.tags_changed),
                    },
                    False,
                    "project.reload",
                )
            return "Project already up to date", {"changed": False}, False, "project.reload"

        if v in ("project.bundle", "project.freeze"):
            raw_zip = kw.get("zip")
            export_zip = False
            zip_out: str | None = None
            if raw_zip is not None:
                s_z = str(raw_zip).strip()
                if s_z.lower() in ("1", "true", "yes", "on"):
                    export_zip = True
                elif s_z.lower() not in ("0", "false", "no", "off", ""):
                    export_zip = True
                    zip_out = s_z
            res = c.command_bundle_project(export_zip=export_zip, zip_path=zip_out)
            self._call_hook("on_graph_changed")
            parts: list[str] = []
            if res["assets_copied"]:
                parts.append(f"{res['assets_copied']} asset(s)")
            if res["paths_relativized"]:
                parts.append(f"{res['paths_relativized']} path(s) portable")
            if res["wasm_bundled"]:
                parts.append(f"{len(res['wasm_bundled'])} WASM")
            if res["wasm_fx_bundled"]:
                parts.append(f"{len(res['wasm_fx_bundled'])} WASM FX")
            if res["zip_path"]:
                parts.append(f"zip={Path(res['zip_path']).name}")
            if res["warnings"]:
                parts.append(f"{len(res['warnings'])} warning(s)")
            summary = ", ".join(parts) if parts else "already self-contained"
            canon = format_command("project.bundle", zip=zip_out or (True if export_zip else None))
            return f"Bundled project ({summary})", res, bool(res["paths_relativized"]), canon

        if v == "project.check":
            rep = c.command_audit_project()
            if rep["is_self_contained"]:
                msg = f"Project OK ({rep['schema_version']}, {rep['node_count']} nodes, self-contained)"
            else:
                issues: list[str] = []
                if rep["missing_audio_blobs"]:
                    issues.append(f"{len(rep['missing_audio_blobs'])} missing audio")
                if rep["external_reference_paths"]:
                    issues.append(f"{len(rep['external_reference_paths'])} ext ref(s)")
                if rep["missing_reference_paths"]:
                    issues.append(f"{len(rep['missing_reference_paths'])} missing ref(s)")
                if rep["unbundled_wasm_synths"]:
                    issues.append(f"{len(rep['unbundled_wasm_synths'])} unbundled WASM")
                if rep["unbundled_wasm_fx"]:
                    issues.append(f"{len(rep['unbundled_wasm_fx'])} unbundled FX")
                msg = f"Project check: {', '.join(issues)} — run `project.bundle`"
            return msg, rep, False, "project.check"

        if v == "project.set_title":
            val = str(kw["value"]) if "value" in kw else (" ".join(args) if args else "")
            res = c.command_set_project_text(
                "project.title",
                val.strip(),
                role="project_title",
                default_name="Song Title",
                language="fi",
            )
            self._call_hook("on_graph_changed")
            disp = val.strip() or "(untitled)"
            return f"Song title -> {disp}", res, bool(res.get("changed")), format_command("project.set_title", val.strip())

        if v == "project.set_notes":
            val = str(kw["value"]) if "value" in kw else (" ".join(args) if args else "")
            res = c.command_set_project_text(
                "project.notes",
                val,
                role="project_notes",
                default_name="Song Memories & Notes",
                language="fi",
            )
            self._call_hook("on_graph_changed")
            return f"Saved song memories ({len(val)} chars)", res, bool(res.get("changed")), format_command("project.set_notes", val)

        if v == "history.undo":
            res = c.undo()
            if res["changed"] and self._undo_labels:
                lbl = self._undo_labels.pop()
                self._redo_labels.append(lbl)
                msg = f"Undo: {lbl}"
            else:
                msg = "Undid last action" if res["changed"] else "Nothing to undo"
            self._call_hook("on_graph_changed")
            return msg, res, False, "history.undo"

        if v == "history.redo":
            res = c.redo()
            if res["changed"] and self._redo_labels:
                lbl = self._redo_labels.pop()
                self._undo_labels.append(lbl)
                msg = f"Redo: {lbl}"
            else:
                msg = "Redid action" if res["changed"] else "Nothing to redo"
            self._call_hook("on_graph_changed")
            return msg, res, False, "history.redo"

        raise ValueError(f"Unknown command `{v}`")

    def export_transcript(self, *, include_view: bool = False) -> str:
        """Emit replayable `.ss` transcript lines (successful mutating commands by default)."""
        lines = ["# Super Studio Command Transcript (.ss)"]
        for entry in self.transcript:
            if not entry.ok:
                continue
            if not entry.mutating and not include_view:
                continue
            lines.append(entry.line)
        return "\n".join(lines) + "\n"

    def replay(self, script: str) -> list[CommandResult]:
        """Deterministically replay a `.ss` transcript string line-by-line."""
        results: list[CommandResult] = []
        for raw in script.splitlines():
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            results.append(self.execute(stripped))
        return results
