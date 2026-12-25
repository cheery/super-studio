"""Bulk Song-Authoring & Atomic Transaction CommandBus Verbs (`ui/cmd/bulk_authoring.py`, `WRK-075` / `SPEC-065`).

Verbs:
  - `phrase.set_notes <phrase_id> notes='<json>' [clear=true|false] [bars=<float>] [time_sig=<ts>]`
  - `track.add_curve <track_id> channel=<key> param=<param> beat=<f> dur=<f> points='<json>' [lane=<id>] [label=<str>]`
  - `curve.set_points <curve_id> points='<json>'`
  - `tx.begin [label=<str>]`
  - `tx.commit`
  - `tx.rollback`
"""
from __future__ import annotations

import json
import math
from typing import Any

from core.kinds import canonical_time_sig

from .shared import *  # noqa: F401,F403


def _parse_bulk_notes_json(raw: str) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in `notes=`: {exc}") from exc
    if not isinstance(parsed, list):
        raise ValueError("`notes=` must be a JSON array of note objects")
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(parsed):
        if isinstance(item, (list, tuple)) and len(item) >= 3:
            # Concise array shorthand: `[start_beat, dur_beats, pitch, velocity?, syllable?]`
            entry: dict[str, Any] = {
                "start_beat": item[0],
                "dur_beats": item[1],
                "pitch": int(item[2]),
                "velocity": int(item[3]) if len(item) >= 4 else 96,
            }
            if len(item) >= 5 and item[4] is not None and str(item[4]) != "":
                entry["syllable"] = str(item[4])
            out.append(entry)
            continue
        if not isinstance(item, dict):
            raise ValueError(f"`notes[{idx}]` must be an object or [beat, dur, pitch, vel?] array")
        sb = item.get("start_beat", item.get("beat", item.get("b")))
        db = item.get("dur_beats", item.get("dur", item.get("d", 1)))
        pitch = item.get("pitch", item.get("p"))
        vel = item.get("velocity", item.get("vel", item.get("v", 96)))
        if sb is None or pitch is None:
            raise ValueError(f"`notes[{idx}]` requires `start_beat`/`b` and `pitch`/`p`")
        if isinstance(pitch, bool) or not isinstance(pitch, int):
            raise ValueError(f"`notes[{idx}].pitch` must be an int, got {pitch!r}")
        if isinstance(vel, bool) or not isinstance(vel, int):
            raise ValueError(f"`notes[{idx}].velocity` must be an int, got {vel!r}")
        entry = {
            "start_beat": sb,
            "dur_beats": db,
            "pitch": pitch,
            "velocity": vel,
        }
        syl = item.get("syllable", item.get("s"))
        if syl is not None:
            entry["syllable"] = str(syl)
        if "shells" in item and item["shells"] is not None:
            entry["shells"] = item["shells"]
        out.append(entry)
    return out


def _parse_bulk_points_json(raw: str) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in `points=`: {exc}") from exc
    if not isinstance(parsed, list) or len(parsed) == 0:
        raise ValueError("`points=` must be a non-empty JSON array of curve points")
    pts: list[dict[str, Any]] = []
    for idx, item in enumerate(parsed):
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            b = float(item[0])
            val = float(item[1])
            interp = str(item[2]).strip().lower() if len(item) >= 3 else "linear"
        elif isinstance(item, dict):
            if "beat" not in item and "b" not in item:
                raise ValueError(f"`points[{idx}]` requires `beat`/`b`")
            if "value" not in item and "v" not in item:
                raise ValueError(f"`points[{idx}]` requires `value`/`v`")
            b = float(item.get("beat", item.get("b")))
            val = float(item.get("value", item.get("v")))
            interp = str(item.get("interp", "linear")).strip().lower()
        else:
            raise ValueError(f"`points[{idx}]` must be an object or [beat, value, interp?] array")
        if not math.isfinite(b) or b < 0.0:
            raise ValueError(f"`points[{idx}].beat` must be finite and >= 0, got {b}")
        if not math.isfinite(val):
            raise ValueError(f"`points[{idx}].value` must be finite, got {val}")
        if interp not in ("linear", "step"):
            raise ValueError(f"`points[{idx}].interp` must be 'linear' or 'step', got {interp!r}")
        pts.append({"beat": round(b, 5), "value": round(val, 5), "interp": interp})
    pts.sort(key=lambda pt: float(pt["beat"]))
    return pts


class CmdBulkAuthoringMixin:
    def _begin_transaction(self, label: str = "") -> dict[str, Any]:
        if getattr(self, "_tx_state", None) is not None:
            raise ValueError("Transaction already active (nested `tx.begin` is not permitted)")
        c = self.controller
        g = c.graph
        self._tx_state = {
            "label": label.strip(),
            "nodes": dict(g._nodes),
            "tags": dict(g._tags),
            "counter": int(g._counter),
            "undo_stack": list(g._undo_stack),
            "redo_stack": list(g._redo_stack),
            "undo_labels": list(self._undo_labels),
            "redo_labels": list(self._redo_labels),
            "prev_suspend_save": bool(getattr(c, "_suspend_save", False)),
            "mutating_cmds": 0,
        }
        c._suspend_save = True
        return {"active": True, "label": label.strip()}

    def _commit_transaction(self, *, persist: bool = True) -> dict[str, Any]:
        tx = getattr(self, "_tx_state", None)
        if tx is None:
            raise ValueError("No active transaction to commit (`tx.begin` not called)")
        c = self.controller
        g = c.graph
        self._tx_state = None
        c._suspend_save = bool(tx["prev_suspend_save"])

        mut_n = int(tx["mutating_cmds"])
        # Collapse all intermediate undo snapshots into 1 single atomic Undo step!
        base_undo = list(tx["undo_stack"])
        if mut_n > 0:
            base_undo.append((tx["nodes"], tx["tags"], tx["counter"]))
            g._undo_stack = base_undo
            g._redo_stack.clear()
            lbl = tx["label"] or f"Transaction ({mut_n} cmd{'s' if mut_n != 1 else ''})"
            self._undo_labels = list(tx["undo_labels"]) + [lbl]
            self._redo_labels.clear()
            if persist and not c._suspend_save:
                c._save()
        else:
            g._undo_stack = base_undo
            g._redo_stack = list(tx["redo_stack"])
            self._undo_labels = list(tx["undo_labels"])
            self._redo_labels = list(tx["redo_labels"])
        self._call_hook("on_graph_changed")
        return {"committed": True, "commands": mut_n, "label": tx["label"]}

    def _rollback_transaction(self, *, persist: bool = False) -> dict[str, Any]:
        tx = getattr(self, "_tx_state", None)
        if tx is None:
            raise ValueError("No active transaction to rollback (`tx.begin` not called)")
        c = self.controller
        g = c.graph
        self._tx_state = None
        g._nodes = dict(tx["nodes"])
        g._tags = dict(tx["tags"])
        g._counter = int(tx["counter"])
        g._undo_stack = list(tx["undo_stack"])
        g._redo_stack = list(tx["redo_stack"])
        self._undo_labels = list(tx["undo_labels"])
        self._redo_labels = list(tx["redo_labels"])
        c._suspend_save = bool(tx["prev_suspend_save"])
        if persist and not c._suspend_save:
            c._save()
        self._call_hook("on_graph_changed")
        return {"rolled_back": True, "commands_reverted": int(tx["mutating_cmds"])}

    def _dispatch_bulk_authoring(
        self,
        cmd: ParsedCommand,
        v: str,
        args: tuple[str, ...],
        kw: dict[str, str],
        c: StudioApp,
        g: Any,
    ) -> tuple[str, dict[str, Any], bool, str] | None:
        if v == "tx.begin":
            lbl = str(kw.get("label") or (" ".join(args) if args else "")).strip()
            data = self._begin_transaction(lbl)
            canon = format_command("tx.begin", label=lbl or None)
            return f"Transaction started{f': {lbl}' if lbl else ''}", data, False, canon

        if v == "tx.commit":
            data = self._commit_transaction(persist=True)
            return f"Committed transaction ({data['commands']} cmd(s))", data, False, "tx.commit"

        if v == "tx.rollback":
            data = self._rollback_transaction(persist=False)
            return f"Rolled back transaction ({data['commands_reverted']} cmd(s))", data, False, "tx.rollback"

        if v == "phrase.set_notes":
            if len(args) < 1 or "notes" not in kw:
                raise ValueError(
                    "Usage: phrase.set_notes <phrase_id> notes='<json>' [clear=true|false] [bars=<float>] [time_sig=<num/den>]"
                )
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
            if not phrase.is_editable:
                raise ValueError(f"Phrase `{pid}` is derived/immutable — thaw it first")
            new_notes = _parse_bulk_notes_json(kw["notes"])
            clear_existing = _as_bool(kw.get("clear"), True)
            p = phrase.payload_copy()
            if "bars" in kw and str(kw["bars"]).strip():
                p["length_bars"] = float(kw["bars"])
            if "time_sig" in kw and str(kw["time_sig"]).strip():
                p["time_sig"] = canonical_time_sig(kw["time_sig"])
            if clear_existing:
                p["notes"] = new_notes
            else:
                p["notes"] = list(p.get("notes") or []) + new_notes
            res = c.update_node(pid, {"payload": p})
            saved_notes = g.get(pid).payload.get("notes") or []
            canon_notes = json.dumps(new_notes, separators=(",", ":"), ensure_ascii=False)
            canon = format_command(
                "phrase.set_notes",
                pid,
                notes=canon_notes,
                clear=None if clear_existing else False,
                bars=kw.get("bars"),
                time_sig=kw.get("time_sig"),
            )
            verb_word = "Set" if clear_existing else "Appended"
            return (
                f"{verb_word} {len(new_notes)} note(s) on {phrase.name or pid} (total {len(saved_notes)})",
                {"note_count": len(saved_notes), **res},
                True,
                canon,
            )

        if v == "track.add_curve":
            if len(args) < 1:
                raise ValueError(
                    "Usage: track.add_curve <track_id> channel=<key> param=<param> beat=<f> dur=<f> points='<json>' [lane=<id>] [label=<str>]"
                )
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived/immutable — thaw it first")
            channel = str(kw.get("channel", "master")).strip()
            param = str(kw.get("param", "gain_db")).strip()
            beat = max(0.0, float(kw.get("beat", "0")))
            dur = max(0.25, float(kw.get("dur", "4")))
            if "points" in kw and str(kw["points"]).strip():
                pts = _parse_bulk_points_json(kw["points"])
            else:
                v0 = float(kw.get("from", "0"))
                v1 = float(kw.get("to", "1"))
                pts = [{"beat": 0.0, "value": v0, "interp": "linear"}, {"beat": dur, "value": v1, "interp": "linear"}]
            lbl = str(kw.get("label") or f"{channel}.{param}").strip()
            body: dict[str, Any] = {
                "track_id": tid,
                "channel": channel,
                "param": param,
                "start_beat": beat,
                "duration_beats": dur,
                "points": pts,
                "label": lbl,
            }
            if kw.get("lane"):
                body["lane_id"] = kw["lane"]

            # Atomic 1-step Undo and zero orphan curve on track validation failure!
            snap_nodes = dict(g._nodes)
            snap_tags = dict(g._tags)
            snap_ctr = int(g._counter)
            undo_before = len(g._undo_stack)
            prev_susp = bool(getattr(c, "_suspend_save", False))
            c._suspend_save = True
            try:
                res = c.command_add_automation(body)
            except Exception:
                g._nodes = snap_nodes
                g._tags = snap_tags
                g._counter = snap_ctr
                while len(g._undo_stack) > undo_before:
                    g._undo_stack.pop()
                c._suspend_save = prev_susp
                raise
            # Collapse create_curve + update_track into 1 single Undo step
            while len(g._undo_stack) > undo_before + 1:
                g._undo_stack.pop()
            c._suspend_save = prev_susp
            if not c._suspend_save:
                c._save()
            curve_id = str((res.get("curve") or {}).get("id", ""))
            autos_now = (res.get("track") or {}).get("payload", {}).get("automations") or []
            auto_id = str(autos_now[-1]["auto_id"]) if autos_now else ""
            canon_pts = json.dumps(pts, separators=(",", ":"), ensure_ascii=False)
            canon = format_command(
                "track.add_curve",
                tid,
                channel=channel,
                param=param,
                beat=beat,
                dur=dur,
                points=canon_pts,
                lane=kw.get("lane"),
                label=kw.get("label"),
            )
            return (
                f"Added {len(pts)}-pt curve `{channel}.{param}` @ beat {beat:g} ({curve_id})",
                {"curve_id": curve_id, "auto_id": auto_id, **res},
                True,
                canon,
            )

        if v == "curve.set_points":
            if len(args) < 1 or "points" not in kw:
                raise ValueError("Usage: curve.set_points <curve_id> points='<json>'")
            cid = self._resolve_node_ref(args[0])
            cn = g.get(cid)
            if cn.kind != "curve":
                raise TypeError(f"Expected `curve` node, got `{cn.kind}` ({cid})")
            if not cn.is_editable:
                raise ValueError(f"Curve `{cid}` is derived/immutable — thaw it first")
            pts = _parse_bulk_points_json(kw["points"])
            cp = cn.payload_copy()
            cp["points"] = pts
            res = c.update_node(cid, {"payload": cp})
            canon_pts = json.dumps(pts, separators=(",", ":"), ensure_ascii=False)
            canon = format_command("curve.set_points", cid, points=canon_pts)
            return f"Set {len(pts)} point(s) on curve {cid}", {"point_count": len(pts), **res}, True, canon

        return None
