"""Elektron-Style Step Sequencer CommandBus Verbs (`ui/cmd/step_elektron.py`, `WRK-072` / `SPEC-068`).

Verbs:
  - `step.set_plock <phrase_id> pitch=<p> beat=<b> knob=<id> value=<f|clear>`
  - `step.set_prob <phrase_id> pitch=<p> beat=<b> prob=<0.05..1.0>`
  - `step.set_lane_len <phrase_id> pitch=<p> steps=<1..64|off>`
"""
from __future__ import annotations

from decimal import Decimal
import math
from typing import Any

from .shared import *  # noqa: F401,F403


class CmdStepElektronMixin:
    @staticmethod
    def _find_step_note_idx(notes: list[dict[str, Any]], pitch: int, beat: float) -> int:
        for idx, nt in enumerate(notes):
            if int(nt.get("pitch", -1)) == pitch and abs(float(Decimal(str(nt.get("start_beat", 0)))) - beat) < 0.04:
                return idx
        return -1

    def _dispatch_step_elektron(
        self,
        cmd: ParsedCommand,
        v: str,
        args: tuple[str, ...],
        kw: dict[str, str],
        c: StudioApp,
        g: Any,
    ) -> tuple[str, dict[str, Any], bool, str] | None:
        if v not in ("step.set_plock", "step.set_prob", "step.set_lane_len"):
            return None

        if len(args) < 1:
            raise ValueError(f"Usage: {v} <phrase_id> ...")
        pid = self._resolve_node_ref(args[0])
        phrase = g.get(pid)
        if phrase.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
        if not phrase.is_editable:
            raise ImmutableNodeError(f"Derived phrase `{pid}` is immutable; Thaw a copy first")

        if v == "step.set_plock":
            if "pitch" not in kw or "beat" not in kw or "knob" not in kw or "value" not in kw:
                raise ValueError("Usage: step.set_plock <phrase_id> pitch=<p> beat=<b> knob=<id> value=<f|clear>")
            pitch = int(kw["pitch"])
            beat = round(float(kw["beat"]), 4)
            knob_id = str(kw["knob"]).strip()
            if not knob_id:
                raise ValueError("`knob` must not be empty")
            raw_val = str(kw["value"]).strip().lower()
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            idx = self._find_step_note_idx(notes, pitch, beat)
            if idx < 0:
                raise LookupError(f"No note at pitch={pitch} beat={beat:g} on phrase `{pid}`")
            pl = dict(notes[idx].get("p_locks") or {})
            if raw_val in ("clear", "none", "off", "del", ""):
                pl.pop(knob_id, None)
                if pl:
                    notes[idx]["p_locks"] = pl
                else:
                    notes[idx].pop("p_locks", None)
                canon_val: Any = "clear"
                msg = f"Cleared P-Lock `{knob_id}` @ p={pitch} b={beat:g}"
            else:
                fv = round(float(raw_val), 4)
                if not math.isfinite(fv):
                    raise ValueError(f"P-Lock value must be finite, got {raw_val!r}")
                pl[knob_id] = fv
                notes[idx]["p_locks"] = pl
                canon_val = fv
                msg = f"Locked `{knob_id}={fv:g}` @ p={pitch} b={beat:g}"
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p}, include_state=False)
            canon = format_command("step.set_plock", pid, pitch=pitch, beat=beat, knob=knob_id, value=canon_val)
            return msg, {"p_locks": pl, **res}, True, canon

        if v == "step.set_prob":
            if "pitch" not in kw or "beat" not in kw or "prob" not in kw:
                raise ValueError("Usage: step.set_prob <phrase_id> pitch=<p> beat=<b> prob=<0.05..1.0>")
            pitch = int(kw["pitch"])
            beat = round(float(kw["beat"]), 4)
            prob_f = round(float(kw["prob"]), 4)
            if not math.isfinite(prob_f) or prob_f <= 0.0 or prob_f > 1.0:
                raise ValueError(f"`prob` must be in (0, 1], got {prob_f}")
            p = phrase.payload_copy()
            notes = [dict(n) for n in (p.get("notes") or [])]
            idx = self._find_step_note_idx(notes, pitch, beat)
            if idx < 0:
                raise LookupError(f"No note at pitch={pitch} beat={beat:g} on phrase `{pid}`")
            if prob_f >= 1.0 - 1e-6:
                notes[idx].pop("prob", None)
                prob_f = 1.0
            else:
                notes[idx]["prob"] = prob_f
            p["notes"] = notes
            res = c.update_node(pid, {"payload": p}, include_state=False)
            canon = format_command("step.set_prob", pid, pitch=pitch, beat=beat, prob=prob_f)
            return f"Set step prob={int(round(prob_f * 100))}% @ p={pitch} b={beat:g}", {"prob": prob_f, **res}, True, canon

        if v == "step.set_lane_len":
            if "pitch" not in kw or "steps" not in kw:
                raise ValueError("Usage: step.set_lane_len <phrase_id> pitch=<p> steps=<1..64|off>")
            pitch = int(kw["pitch"])
            if not (0 <= pitch <= 127):
                raise ValueError(f"MIDI pitch must be in 0..127, got {pitch}")
            raw_st = str(kw["steps"]).strip().lower()
            p = phrase.payload_copy()
            ll = dict(p.get("lane_lengths") or {})
            if raw_st in ("off", "none", "default", ""):
                ll.pop(str(pitch), None)
                if ll:
                    p["lane_lengths"] = ll
                else:
                    p.pop("lane_lengths", None)
                canon_st: Any = "off"
                msg = f"Cleared polymetric length on pitch={pitch}"
            else:
                st_i = int(raw_st)
                if not (1 <= st_i <= 64):
                    raise ValueError(f"`steps` must be in 1..64, got {st_i}")
                ll[str(pitch)] = st_i
                p["lane_lengths"] = ll
                canon_st = st_i
                msg = f"Set polymetric lane pitch={pitch} -> {st_i}/16 steps"
            res = c.update_node(pid, {"payload": p}, include_state=False)
            canon = format_command("step.set_lane_len", pid, pitch=pitch, steps=canon_st)
            return msg, {"lane_lengths": ll, **res}, True, canon

        return None
