"""CommandBus handlers for phrase.create, note.*, step.*, lyrics.*, voice.*, wasm.import, and score.*."""
from __future__ import annotations

from core.step_seq import transpose_lane_lengths
from .shared import *  # noqa: F401,F403


class CmdPhraseVoiceScoreMixin:
    def _dispatch_phrase_voice_score(self, cmd: ParsedCommand, v: str, args: tuple[str, ...], kw: dict[str, str], c: StudioApp, g: Any) -> tuple[str, dict[str, Any], bool, str] | None:
        # ---- Composer ----
        if v == "phrase.create":
            name = kw.get("name") or (args[0] if args else f"Phrase {len(g.nodes(kind='phrase')) + 1}")
            bars = float(kw.get("bars", "4"))
            lyrics = kw.get("lyrics", "")
            node_id = kw.get("node_id")
            raw_ts = str(kw.get("time_sig") or "").strip()
            pl_new: dict[str, Any] = {
                "name": name,
                "length_bars": bars,
                "notes": [],
                "lyrics_text": lyrics,
                "language": kw.get("language", "fi"),
            }
            if raw_ts and raw_ts != "4/4":
                pl_new["time_sig"] = raw_ts
            res = c.create_node({
                "kind": "phrase",
                "node_id": node_id,
                "name": name,
                "label": name,
                "payload": pl_new,
            })
            created_id = str(res["node"]["id"])
            self._call_hook("on_node_selected", created_id)
            canon = format_command(
                "phrase.create",
                name=name,
                bars=int(bars) if bars.is_integer() else bars,
                time_sig=raw_ts if (raw_ts and raw_ts != "4/4") else None,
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

        if v == "phrase.velocity":
            if len(args) < 1:
                raise ValueError("Usage: phrase.velocity <phrase_id> [target=N | set=N | delta=±N | scale=F] [indices=0,1,...]")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
            raw_set = kw.get("set")
            raw_target = kw.get("target")
            raw_delta = kw.get("delta")
            raw_scale = kw.get("scale")
            if raw_set is None and raw_target is None and raw_delta is None and raw_scale is None:
                if len(args) >= 2:
                    raw_target = args[1]
                else:
                    raise ValueError("Specify one of `target=`, `set=`, `delta=`, or `scale=`")

            notes_cur = list(phrase.payload.get("notes") or [])
            if not notes_cur:
                raise ValueError(f"Phrase `{pid}` has no notes")

            # Derived `phrase.*` nodes adjust velocity in-place while staying 100% live & derived!
            if not phrase.is_editable:
                orig = phrase.origin
                if not isinstance(orig, Derivation) or not orig.command.startswith("phrase."):
                    raise ValueError(f"Phrase `{pid}` is immutable and cannot adjust velocity in-place")
                cur_vels = [max(1, min(127, int(nt.get("velocity", 84)))) for nt in notes_cur]
                cur_avg = sum(cur_vels) / float(len(cur_vels))
                if raw_set is not None:
                    new_avg = float(int(round(float(raw_set))))
                elif raw_target is not None:
                    new_avg = float(int(round(float(raw_target))))
                elif raw_delta is not None:
                    new_avg = cur_avg + float(raw_delta)
                else:
                    new_avg = cur_avg * float(raw_scale)
                new_avg_c = max(1, min(127, int(round(new_avg))))
                with c._lock:
                    if orig.command in ("phrase.chords", "phrase.euclidean"):
                        updated, cascaded = c.runner.update_procedural_phrase(
                            g, pid, params={"velocity": new_avg_c, "vel_mult": None}
                        )
                    else:
                        cur_mult = float(orig.params.get("vel_mult", 1.0))
                        base_avg = cur_avg / max(0.05, cur_mult)
                        new_mult = max(0.08, min(4.0, round(float(new_avg_c) / max(1.0, base_avg), 4)))
                        updated, cascaded = c.runner.update_procedural_phrase(
                            g, pid, params={"vel_mult": None if abs(new_mult - 1.0) < 1e-3 else new_mult}
                        )
                    c._save()
                    res = {"node": c._serialize_node(updated), "cascaded_ids": list(cascaded), "velocity": new_avg_c}
                self._call_hook("on_graph_changed")
                canon = format_command("phrase.velocity", pid, target=new_avg_c)
                return f"Velocity ({updated.name or updated.id} · derived) -> {new_avg_c}", res, True, canon

            # Editable phrase: adjust selected indices (if provided) or the entire phrase!
            idx_raw = str(kw.get("indices") or "").strip()
            if idx_raw:
                idxs = sorted({int(x.strip()) for x in idx_raw.split(",") if x.strip() and 0 <= int(x.strip()) < len(notes_cur)})
                if not idxs:
                    raise ValueError(f"No valid note indices in `{idx_raw}`")
            else:
                idxs = list(range(len(notes_cur)))

            p = phrase.payload_copy()
            notes_out = list(p.get("notes") or [])
            sel_vels = [max(1, min(127, int(notes_out[i].get("velocity", 90)))) for i in idxs]
            cur_avg = sum(sel_vels) / float(len(sel_vels))
            for i in idxs:
                ov = max(1, min(127, int(notes_out[i].get("velocity", 90))))
                if raw_set is not None:
                    nv = int(round(float(raw_set)))
                elif raw_target is not None:
                    nv = int(round(ov * (float(raw_target) / max(1.0, cur_avg))))
                elif raw_delta is not None:
                    nv = int(round(ov + float(raw_delta)))
                else:
                    nv = int(round(ov * float(raw_scale)))
                notes_out[i]["velocity"] = max(1, min(127, nv))
            p["notes"] = notes_out
            res = c.update_node(pid, {"payload": p})
            new_avg_out = int(round(sum(int(notes_out[i]["velocity"]) for i in idxs) / float(len(idxs))))
            scope_s = f"{len(idxs)} notes" if idx_raw else "all notes"
            canon = format_command(
                "phrase.velocity", pid,
                set=raw_set, target=raw_target, delta=raw_delta, scale=raw_scale,
                indices=idx_raw or None,
            )
            return f"Velocity ({scope_s}) -> {new_avg_out}", {"velocity": new_avg_out, **res}, True, canon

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
            res = c.update_node(pid, {"payload": p}, include_state=False)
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
            res = c.update_node(pid, {"payload": p}, include_state=False)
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

        if v == "phrase.set_view_mode":
            if len(args) < 2:
                raise ValueError("Usage: phrase.set_view_mode <phrase_id> <piano|steps|score>")
            pid = self._resolve_node_ref(args[0])
            vm = str(args[1]).strip().lower()
            if vm == "sheet":
                vm = "score"
            if vm not in ("piano", "steps", "score"):
                raise ValueError(f"`view_mode` must be piano|steps|score, got {args[1]!r}")
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
            if not phrase.is_editable:
                raise ValueError(f"Phrase `{pid}` is derived/immutable — thaw it first")
            p = phrase.payload_copy()
            if vm == "piano":
                p.pop("view_mode", None)
            else:
                p["view_mode"] = vm
            res = c.update_node(pid, {"payload": p})
            return f"Phrase view = {vm}", res, True, format_command("phrase.set_view_mode", pid, vm)

        if v == "phrase.set_meter":
            if len(args) < 2:
                raise ValueError("Usage: phrase.set_meter <phrase_id> <num/den>")
            pid = self._resolve_node_ref(args[0])
            ts = canonical_time_sig(args[1])
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
            if not phrase.is_editable:
                orig = phrase.origin
                if isinstance(orig, Derivation) and orig.command in ("phrase.chords", "phrase.arrange"):
                    res = c.command_update_procedural_phrase({
                        "node_id": pid,
                        "params": {"time_sig": None if ts == "4/4" else ts},
                    })
                    self._call_hook("on_graph_changed")
                    return f"Phrase meter = {ts}", res, True, format_command("phrase.set_meter", pid, ts)
                raise ValueError(f"Phrase `{pid}` is derived/immutable — thaw it first")
            p = phrase.payload_copy()
            if ts == "4/4":
                p.pop("time_sig", None)
            else:
                p["time_sig"] = ts
            res = c.update_node(pid, {"payload": p})
            return f"Phrase meter = {ts}", res, True, format_command("phrase.set_meter", pid, ts)

        if v == "phrase.set_tails":
            if len(args) < 1:
                raise ValueError("Usage: phrase.set_tails <phrase_id> [lead=0..16] [tail=0..16] [trim=true|false]")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
            p = phrase.payload_copy()
            cur_lead = float(Decimal(str(p.get("lead_in_beats", "0"))))
            cur_tail = float(Decimal(str(p.get("tail_out_beats", "0"))))
            new_lead = round(float(kw["lead"]), 4) if "lead" in kw else cur_lead
            new_tail = round(float(kw["tail"]), 4) if "tail" in kw else cur_tail
            if not (0.0 <= new_lead <= 16.0):
                raise ValueError(f"`lead` must be in [0, 16] beats, got {new_lead}")
            if not (0.0 <= new_tail <= 16.0):
                raise ValueError(f"`tail` must be in [0, 16] beats, got {new_tail}")
            trim_notes = _as_bool(kw.get("trim"), False)
            notes = [dict(n) for n in (p.get("notes") or [])]
            oob = [n for n in notes if float(Decimal(str(n.get("start_beat", "0")))) < -new_lead - 1e-6]
            if oob:
                if not trim_notes:
                    raise ValueError(
                        f"Cannot shrink lead_in_beats to {new_lead:g}: {len(oob)} note(s) start before -{new_lead:g} (pass trim=true to drop them)"
                    )
                notes = [n for n in notes if float(Decimal(str(n.get("start_beat", "0")))) >= -new_lead - 1e-6]
                p["notes"] = notes
            if new_lead > 1e-6:
                p["lead_in_beats"] = Decimal(str(new_lead))
            else:
                p.pop("lead_in_beats", None)
            if new_tail > 1e-6:
                p["tail_out_beats"] = Decimal(str(new_tail))
            else:
                p.pop("tail_out_beats", None)
            res = c.update_node(pid, {"payload": p})
            canon = format_command("phrase.set_tails", pid, lead=new_lead, tail=new_tail, **({"trim": True} if trim_notes else {}))
            trimmed_cnt = len(oob) if (oob and trim_notes) else 0
            return f"Phrase tails: lead={new_lead:g}b, tail={new_tail:g}b", {"trimmed_notes": trimmed_cnt, **res}, True, canon

        if v == "phrase.add_auto":
            if len(args) < 1:
                raise ValueError(
                    "Usage: phrase.add_auto <phrase_id> param=knob.<id> [beat=0] [dur=<beats>] [from=0.1] [to=0.9]"
                )
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
            if not phrase.is_editable:
                raise ValueError(f"Phrase `{pid}` is derived (immutable) — Thaw a copy to attach automations")
            param = str(kw.get("param") or "").strip().lower()
            if not param:
                raise ValueError("`phrase.add_auto` requires `param=knob.<id>`")
            from core.midi_cc import splice_phrase_automation

            bpb = beats_per_bar(str(phrase.payload.get("time_sig") or "4/4"))
            def_dur = max(1.0, float(Decimal(str(phrase.payload.get("length_bars", 4)))) * bpb)
            min_b = -float(Decimal(str(phrase.payload.get("lead_in_beats", 0) or 0)))
            sb = max(min_b, float(kw.get("beat", "0")))
            dur = max(0.25, float(kw.get("dur", str(def_dur))))
            v0 = float(kw.get("from", "0.15"))
            v1 = float(kw.get("to", "0.85"))
            lbl = str(kw.get("label") or (param[5:] if param.startswith("knob.") else param)).strip()
            undo_before = len(g._undo_stack)
            c_node = g.create_node(
                "curve",
                {
                    "target_param": param,
                    "unit": "",
                    "points": [
                        {"beat": Decimal("0"), "value": Decimal(f"{v0:.4f}".rstrip("0").rstrip(".") or "0"), "interp": "linear"},
                        {"beat": Decimal(f"{dur:.4f}".rstrip("0").rstrip(".") or "1"), "value": Decimal(f"{v1:.4f}".rstrip("0").rstrip(".") or "0"), "interp": "linear"},
                    ],
                },
                name=f"Phrase: {lbl}",
                label=f"{phrase.name or pid} · {lbl}",
            )
            p = phrase.payload_copy()
            autos = list(p.get("automations") or ())
            auto_id = f"pauto_{c_node.id}"
            new_au = {
                "auto_id": auto_id,
                "curve_node_id": c_node.id,
                "param": param,
                "start_beat": Decimal(f"{sb:.4f}".rstrip("0").rstrip(".") or "0"),
                "duration_beats": Decimal(f"{dur:.4f}".rstrip("0").rstrip(".") or "1"),
                "label": lbl,
            }
            p["automations"] = splice_phrase_automation(autos, new_au)
            g.update_node(pid, payload=p)
            while len(g._undo_stack) > undo_before + 1:
                g._undo_stack.pop()
            c._save()
            canon = format_command("phrase.add_auto", pid, param=param, beat=sb, dur=dur, **{"from": v0, "to": v1})
            return (
                f"Added phrase automation `{param}` on {phrase.name or pid}",
                {"auto_id": auto_id, "curve": c_node.to_dict(), "phrase": g.get(pid).to_dict()},
                True,
                canon,
            )

        if v == "phrase.remove_auto":
            if len(args) < 2:
                raise ValueError("Usage: phrase.remove_auto <phrase_id> <auto_id|param|all>")
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({pid})")
            tgt = args[1].strip().lower()
            p = phrase.payload_copy()
            before = list(p.get("automations") or ())
            if tgt in ("all", "*"):
                after = []
            else:
                after = [
                    a for a in before
                    if str(a.get("auto_id") or "").lower() != tgt
                    and str(a.get("param") or "").lower() != tgt
                    and str(a.get("curve_node_id") or "").lower() != tgt
                ]
            if len(after) == len(before):
                raise ValueError(f"No phrase automation matching `{args[1]}` on {pid}")
            if after:
                p["automations"] = after
            else:
                p.pop("automations", None)
            res = c.update_node(pid, {"payload": p})
            return (
                f"Removed {len(before) - len(after)} phrase automation(s) from {phrase.name or pid}",
                {"removed": len(before) - len(after), **res},
                True,
                format_command("phrase.remove_auto", pid, args[1]),
            )

        if v == "note.move_many":
            if len(args) < 1 or "indices" not in kw:
                raise ValueError("Usage: note.move_many <phrase_id> indices=0,1 dbeat=1.0 dpitch=0")
            pid = self._resolve_node_ref(args[0])
            idxs = _parse_indices(kw["indices"])
            dbeat = float(kw.get("dbeat", "0"))
            dpitch = int(kw.get("dpitch", "0"))
            phrase = g.get(pid)
            p = phrase.payload_copy()
            min_allowed = -float(Decimal(str(p.get("lead_in_beats", "0"))))
            notes = [dict(n) for n in (p.get("notes") or [])]
            if not idxs:
                raise ValueError("No note indices specified")
            min_b = min(float(notes[i].get("start_beat", 0.0)) for i in idxs if 0 <= i < len(notes))
            eff_db = max(min_allowed - min_b, dbeat)
            idx_set = {i for i in idxs if 0 <= i < len(notes)}
            moved_old_p = {int(notes[i].get("pitch", 60)) for i in idx_set}
            rem_old_p = {int(notes[i].get("pitch", 60)) for i in range(len(notes)) if i not in idx_set}
            for i in idxs:
                if 0 <= i < len(notes):
                    notes[i]["start_beat"] = max(min_allowed, round((float(notes[i].get("start_beat", 0.0)) + eff_db) * 16.0) / 16.0)
                    notes[i]["pitch"] = max(0, min(127, int(notes[i].get("pitch", 60)) + dpitch))
            if dpitch != 0 and p.get("lane_lengths"):
                p["lane_lengths"] = transpose_lane_lengths(
                    p.get("lane_lengths"),
                    dpitch,
                    only_pitches=None if len(idx_set) == len(notes) else moved_old_p,
                    remaining_pitches=rem_old_p,
                )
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
            idx_set = {i for i in target_idxs if 0 <= i < len(notes)}
            moved_old_p = {int(notes[i].get("pitch", 60)) for i in idx_set}
            rem_old_p = {int(notes[i].get("pitch", 60)) for i in range(len(notes)) if i not in idx_set}
            for i in target_idxs:
                if 0 <= i < len(notes):
                    notes[i]["pitch"] = max(0, min(127, int(notes[i].get("pitch", 60)) + semi))
            if semi != 0 and p.get("lane_lengths"):
                p["lane_lengths"] = transpose_lane_lengths(
                    p.get("lane_lengths"),
                    semi,
                    only_pitches=None if not kw.get("indices") else moved_old_p,
                    remaining_pitches=rem_old_p,
                )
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
            min_allowed = -float(Decimal(str(p.get("lead_in_beats", "0"))))
            notes = [dict(n) for n in (p.get("notes") or [])]
            start_idx = len(notes)
            for item in raw_list:
                nt = dict(item)
                nt["start_beat"] = max(min_allowed, float(nt.get("start_beat", 0.0)) + offset_b)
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

        if v in ("lyrics.to_melody", "lyrics.reintonate"):
            from core.instrument_ranges import resolve_instrument_range
            from core.lyrics_melody import (
                MELODY_CONTOURS,
                generate_lyrics_melody,
                reintonate_phrase_notes,
            )
            from core.procedural import compute_phrase_mask_spans
            from core.track_context import find_phrase_contexts_in_track

            if len(args) < 1:
                if v == "lyrics.to_melody":
                    raise ValueError(
                        "Usage: lyrics.to_melody <phrase_id> [contour=arch|anthem|conversational|fall|syncopated] "
                        "[seed=42] [start=<b0>] [end=<b1>] [range=55-76] [voice=<vid>] [text=\"...\"]"
                    )
                raise ValueError(
                    "Usage: lyrics.reintonate <phrase_id> [contour=arch|anthem|conversational|fall|syncopated] "
                    "[seed=42] [indices=0,1,...] [start=<b0>] [end=<b1>] [range=55-76] [voice=<vid>]"
                )
            pid = self._resolve_node_ref(args[0])
            phrase = g.get(pid)
            if phrase.kind != "phrase":
                raise TypeError(f"`{v}` expects a `phrase` node, got `{phrase.kind}` ({pid})")
            if not phrase.is_editable:
                raise ValueError(f"Phrase `{pid}` is derived/immutable — Thaw a copy before editing melody")

            contour = str(kw.get("contour", "arch")).strip().lower()
            if contour not in MELODY_CONTOURS:
                raise ValueError(f"Unknown contour `{contour}` (valid: {', '.join(MELODY_CONTOURS)})")
            try:
                seed = int(str(kw.get("seed", "42")).strip())
            except ValueError as exc:
                raise ValueError(f"`seed` must be an integer, got {kw.get('seed')!r}") from exc

            start_b: float | None = None
            end_b: float | None = None
            if "start" in kw and str(kw["start"]).strip() != "":
                start_b = float(kw["start"])
            if "end" in kw and str(kw["end"]).strip() != "":
                end_b = float(kw["end"])
            if end_b is not None and start_b is None:
                start_b = 0.0
            if start_b is not None and end_b is not None and end_b <= start_b + 1e-4:
                raise ValueError(f"`end` ({end_b}) must be greater than `start` ({start_b})")

            # Resolve comfort pitch range (explicit `range=lo-hi` > `voice=` > vocal default G3..E5)
            low_m, high_m = 55, 76
            if "range" in kw and str(kw["range"]).strip():
                rm = re.match(r"^\s*(\d+)\s*[-:]\s*(\d+)\s*$", str(kw["range"]))
                if not rm:
                    raise ValueError(f"`range` must be `<lo>-<hi>` MIDI (e.g. 55-76), got {kw['range']!r}")
                low_m, high_m = int(rm.group(1)), int(rm.group(2))
                if not (24 <= low_m < high_m <= 108):
                    raise ValueError(f"`range` MIDI bounds invalid: {low_m}-{high_m}")
            elif kw.get("voice"):
                vid_r = self._resolve_node_ref(kw["voice"])
                vnode = g.get(vid_r)
                if vnode.kind == "voice":
                    spec = resolve_instrument_range(vnode.payload, voice_label=vnode.name or vnode.label)
                    if spec is not None:
                        low_m, high_m = int(spec.comfort_min), int(spec.comfort_max)

            # Resolve key + bar-scoped key_changes
            projs = g.nodes(kind="project")
            proj_key = str(projs[0].payload.get("key") or "C major").strip() if projs else "C major"
            eff_key = str(phrase.payload.get("key") or "").strip() or proj_key
            key_changes = list(phrase.payload.get("key_changes") or ())
            ts = str(phrase.payload.get("time_sig") or "4/4")
            cur_bars = float(Decimal(str(phrase.payload.get("length_bars", 4))))

            # Resolve harmonic chord spans: (1) Phrase Mask -> (2) overlapping non-drum Track siblings -> (3) key tonic triad
            chord_spans: list[tuple[float, float, set[int]]] | None = None
            mask_pid = str(phrase.metadata.get("mask_phrase_id") or "").strip()
            if mask_pid and mask_pid in g and g.get(mask_pid).kind == "phrase":
                m_spans, _ = compute_phrase_mask_spans(g.get(mask_pid).payload)
                if m_spans:
                    chord_spans = [
                        (float(s["start_beat"]), float(s["end_beat"]), {int(pc) % 12 for pc in s["pcs"]})
                        for s in m_spans
                    ]
            if not chord_spans:
                bpb_p = beats_per_bar(ts)
                total_p_beats = max(bpb_p, cur_bars * bpb_p)
                shifted_sib_notes: list[dict[str, Any]] = []
                for tr in g.nodes(kind="track"):
                    ctxs = find_phrase_contexts_in_track(g, tr.id, pid)
                    if not ctxs:
                        continue
                    for sib in ctxs[0].siblings:
                        if not sib.event.phrase_id or sib.event.phrase_id not in g:
                            continue
                        if sib.event.voice_id and sib.event.voice_id in g:
                            sv = g.get(sib.event.voice_id)
                            sdp = sv.payload.get("default_params") or {}
                            if str(sdp.get("instrument", "")).lower() == "drums" or str(sv.payload.get("role", "")).lower() == "vocal":
                                continue
                        sp_node = g.get(sib.event.phrase_id)
                        if sp_node.kind != "phrase" or sp_node.payload.get("drum_map"):
                            continue
                        for snt in sp_node.payload.get("notes") or ():
                            if not isinstance(snt, Mapping):
                                continue
                            ns = float(Decimal(str(snt.get("start_beat", 0)))) + float(sib.rel_start_beat)
                            nd = max(0.0625, float(Decimal(str(snt.get("dur_beats", snt.get("duration_beats", 0.5))))))
                            if ns + nd <= 0.0 or ns >= total_p_beats:
                                continue
                            shifted_sib_notes.append({
                                "start_beat": max(0.0, ns),
                                "dur_beats": min(total_p_beats - max(0.0, ns), ns + nd - max(0.0, ns)),
                                "pitch": int(snt.get("pitch", 60)),
                            })
                    if shifted_sib_notes:
                        break
                if shifted_sib_notes:
                    s_spans, _ = compute_phrase_mask_spans({
                        "time_sig": ts,
                        "length_bars": cur_bars,
                        "notes": shifted_sib_notes,
                    })
                    if s_spans:
                        chord_spans = [
                            (float(s["start_beat"]), float(s["end_beat"]), {int(pc) % 12 for pc in s["pcs"]})
                            for s in s_spans
                        ]

            p = phrase.payload_copy()
            existing_notes = [dict(n) for n in (p.get("notes") or ())]

            if v == "lyrics.to_melody":
                raw_text_override = kw.get("text")
                if raw_text_override is None and len(args) >= 2:
                    raw_text_override = args[1]
                if raw_text_override is not None:
                    lyr_txt = str(raw_text_override)
                else:
                    lnid = str(p.get("lyrics_node_id") or "").strip()
                    if lnid and lnid in g:
                        lyr_txt = g.get(lnid).as_text()
                    else:
                        lyr_txt = str(p.get("lyrics_text") or "")

                new_notes, new_bars, gen_cnt, used_span = generate_lyrics_melody(
                    lyr_txt,
                    existing_notes=existing_notes,
                    start_beat=start_b,
                    end_beat=end_b,
                    length_bars=cur_bars,
                    time_sig=ts,
                    key=eff_key,
                    key_changes=key_changes,
                    chord_spans=chord_spans,
                    contour=contour,
                    seed=seed,
                    low_midi=low_m,
                    high_midi=high_m,
                )
                p["notes"] = new_notes
                p["length_bars"] = int(new_bars) if float(new_bars).is_integer() else round(float(new_bars), 4)
                if raw_text_override is not None and start_b is None and not str(p.get("lyrics_node_id") or "").strip():
                    p["lyrics_text"] = lyr_txt
                res = c.update_node(pid, {"payload": p})
                with c._lock:
                    casc = c.runner.cascade_stale_procedural_phrases(c.graph, pid)
                    if casc:
                        c._save()
                        res = {**res, "cascaded_ids": list(casc), "state": c.get_state()}
                self._call_hook("on_graph_changed")
                canon = format_command(
                    "lyrics.to_melody",
                    pid,
                    contour=contour,
                    seed=seed,
                    start=start_b,
                    end=end_b,
                    range=kw.get("range"),
                    voice=kw.get("voice"),
                    text=raw_text_override,
                )
                span_lbl = f" [{used_span[0]:g}–{used_span[1]:g}b]" if start_b is not None else ""
                return (
                    f"Generated {gen_cnt} legato note(s) ({contour}, seed={seed}){span_lbl}",
                    {"generated": gen_cnt, "span": list(used_span), "contour": contour, "seed": seed, **res},
                    True,
                    canon,
                )

            # `lyrics.reintonate`
            target_indices: list[int] | None = None
            if "indices" in kw and str(kw["indices"]).strip():
                raw_idxs = [tok.strip() for tok in str(kw["indices"]).split(",") if tok.strip()]
                try:
                    target_indices = [int(tok) for tok in raw_idxs]
                except ValueError as exc:
                    raise ValueError(f"`indices` must be comma-separated integers, got {kw['indices']!r}") from exc
                oob = [i for i in target_indices if not (0 <= i < len(existing_notes))]
                if oob:
                    raise IndexError(f"`indices` out of range (0..{len(existing_notes) - 1}): {oob}")

            new_notes, mod_cnt = reintonate_phrase_notes(
                existing_notes,
                target_indices=target_indices,
                start_beat=start_b,
                end_beat=end_b,
                time_sig=ts,
                key=eff_key,
                key_changes=key_changes,
                chord_spans=chord_spans,
                contour=contour,
                seed=seed,
                low_midi=low_m,
                high_midi=high_m,
            )
            p["notes"] = new_notes
            res = c.update_node(pid, {"payload": p})
            with c._lock:
                casc = c.runner.cascade_stale_procedural_phrases(c.graph, pid)
                if casc:
                    c._save()
                    res = {**res, "cascaded_ids": list(casc), "state": c.get_state()}
            self._call_hook("on_graph_changed")
            canon = format_command(
                "lyrics.reintonate",
                pid,
                contour=contour,
                seed=seed,
                indices=kw.get("indices"),
                start=start_b,
                end=end_b,
                range=kw.get("range"),
                voice=kw.get("voice"),
            )
            return (
                f"Re-intonated {mod_cnt} note(s) ({contour}, seed={seed})",
                {"reintonated": mod_cnt, "contour": contour, "seed": seed, **res},
                True,
                canon,
            )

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
                        else (
                            "sampler_v1"
                            if engine_id == "sampler"
                            else ("guide_synth" if engine_id == "guide_synth" else ("stage5_fi_vocal_xl" if role == "vocal" else "stage2_xl_super"))
                        )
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
                eff_inst = resolve_stem_instrument(raw_inst or "piano")
                default_params["instrument"] = eff_inst
                if "stem_context" in kw:
                    sc_s = str(kw["stem_context"]).strip().lower()
                    if sc_s in ("1", "true", "yes", "on"):
                        default_params["stem_context"] = True
                    elif sc_s not in ("0", "false", "no", "off", "clear"):
                        raise ValueError(f"`stem_context` must be true|false, got {kw['stem_context']!r}")
                if not kw.get("model") and (eff_inst == "drums" or default_params.get("stem_context")):
                    model_ref = "stem_synth_v2"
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
            if "choir_voices" in kw:
                try:
                    cv_i = int(str(kw["choir_voices"]).strip())
                except ValueError as exc:
                    raise ValueError(f"`choir_voices` must be an integer in 1..6, got {kw['choir_voices']!r}") from exc
                if not (1 <= cv_i <= 6):
                    raise ValueError(f"`choir_voices` must be in 1..6, got {cv_i}")
                if cv_i == 1:
                    dp.pop("choir_voices", None)
                    dp.pop("choir_section", None)
                    dp.pop("choir_spread", None)
                else:
                    dp["choir_voices"] = cv_i
                    dp.setdefault("choir_section", "mixed")
                    dp.setdefault("choir_spread", 0.65)
            if "choir_section" in kw:
                sec = str(kw["choir_section"]).strip().lower()
                if sec not in ("mixed", "female", "male", "same"):
                    raise ValueError(f"`choir_section` must be one of mixed|female|male|same, got {kw['choir_section']!r}")
                if int(dp.get("choir_voices", 1) or 1) > 1 or "choir_voices" not in kw:
                    dp["choir_section"] = sec
            if "choir_spread" in kw:
                try:
                    sp_f = float(str(kw["choir_spread"]).strip())
                except ValueError as exc:
                    raise ValueError(f"`choir_spread` must be a float in 0..1, got {kw['choir_spread']!r}") from exc
                if not (0.0 <= sp_f <= 1.0):
                    raise ValueError(f"`choir_spread` must be in 0.0..1.0, got {sp_f}")
                if int(dp.get("choir_voices", 1) or 1) > 1 or "choir_voices" not in kw:
                    dp["choir_spread"] = round(sp_f, 3)
            for _vk in ("vocal_loudness", "vocal_effort", "vocal_breathiness"):
                if _vk in kw:
                    raw_s = str(kw[_vk]).strip().lower()
                    if raw_s in ("off", "none", "clear", "default", ""):
                        dp.pop(_vk, None)
                    else:
                        try:
                            fv = float(raw_s)
                        except ValueError as exc:
                            raise ValueError(f"`{_vk}` must be in 0..1 or `off`, got {kw[_vk]!r}") from exc
                        if not math.isfinite(fv) or not (0.0 <= fv <= 1.0):
                            raise ValueError(f"`{_vk}` must be in 0.0..1.0, got {fv}")
                        dp[_vk] = round(fv, 3)
            if "vocal_gesture" in kw:
                vg_s = str(kw["vocal_gesture"]).strip().lower()
                if vg_s in ("1", "true", "yes", "on"):
                    dp["vocal_gesture"] = True
                elif vg_s in ("0", "false", "no", "off", "clear"):
                    dp.pop("vocal_gesture", None)
                else:
                    raise ValueError(f"`vocal_gesture` must be true|false, got {kw['vocal_gesture']!r}")
            if "stem_context" in kw:
                sc_s = str(kw["stem_context"]).strip().lower()
                if sc_s in ("1", "true", "yes", "on"):
                    dp["stem_context"] = True
                elif sc_s in ("0", "false", "no", "off", "clear"):
                    dp.pop("stem_context", None)
                else:
                    raise ValueError(f"`stem_context` must be true|false, got {kw['stem_context']!r}")
            if kw.get("reset_knobs", "").strip().lower() in ("1", "true", "yes"):
                dp.pop("knobs", None)
            if "preset" in kw and str(kw["preset"]).strip():
                preset_key = str(kw["preset"]).strip()
                cart_id = str(vp.get("model_ref") or dp.get("cartridge_id") or "").strip()
                cart_obj = resolve_cartridge(cart_id)
                p_obj = cart_obj.resolve_preset(preset_key)
                if p_obj is None:
                    avail = ", ".join(p.id for p in cart_obj.presets) or "(none)"
                    raise ValueError(f"Unknown preset `{preset_key}` for `{cart_obj.id}` (available: {avail})")
                knobs_d = cart_obj.default_knob_values()
                knobs_d.update(p_obj.knobs)
                dp["knobs"] = knobs_d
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
                if "cartridge" in kw and kw["cartridge"].strip():
                    vp["model_ref"] = kw["cartridge"].strip()
                if not str(vp.get("model_ref", "")).strip():
                    carts = discover_cartridges()
                    if carts:
                        vp["model_ref"] = carts[0].id
                if "wasm_sha256" in kw and kw["wasm_sha256"].strip():
                    dp["wasm_sha256"] = kw["wasm_sha256"].strip().lower()
                elif ("model" in kw or "cartridge" in kw) and str(vp.get("model_ref", "")).strip():
                    try:
                        resolved_c = resolve_cartridge(str(vp["model_ref"]))
                        dp["wasm_sha256"] = resolved_c.wasm_sha256
                    except Exception:
                        dp.pop("wasm_sha256", None)
            elif str(vp.get("engine_id", "")).strip() == "sampler":
                if not str(vp.get("model_ref", "")).strip():
                    vp["model_ref"] = "sampler_v1"
                if "sampler" not in dp:
                    from core.sampler import default_sampler_config
                    dp["sampler"] = default_sampler_config(duration_sec=1.0)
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
                "choir_voices": (dp.get("choir_voices", 1) if "choir_voices" in kw else None),
                "choir_section": (dp.get("choir_section") if "choir_section" in kw else None),
                "choir_spread": (dp.get("choir_spread") if "choir_spread" in kw else None),
                "vocal_loudness": (dp.get("vocal_loudness", "off") if "vocal_loudness" in kw else None),
                "vocal_effort": (dp.get("vocal_effort", "off") if "vocal_effort" in kw else None),
                "vocal_breathiness": (dp.get("vocal_breathiness", "off") if "vocal_breathiness" in kw else None),
                "vocal_gesture": (str(bool(dp.get("vocal_gesture", False))).lower() if "vocal_gesture" in kw else None),
                "stem_context": (str(bool(dp.get("stem_context", False))).lower() if "stem_context" in kw else None),
                "ref": kw.get("ref"),
            }
            for kid, kval in knob_updates.items():
                canon_kw[f"knob.{kid}"] = kval
            canon = format_command("voice.update", vid, **canon_kw)
            return f"Updated voice {voice.name or vid}", res, True, canon

        if v == "take.set_voice":
            if len(args) < 2:
                raise ValueError("Usage: take.set_voice <take_id> <voice_id> [async=true|false]")
            tid = self._resolve_node_ref(args[0])
            vid = self._resolve_node_ref(args[1])
            take = g.get(tid)
            if take.kind != "realization" or not take.is_derived or not isinstance(take.origin, Derivation):
                raise ValueError(f"Expected derived `realization` node, got `{take.kind}` ({tid})")
            if "voice" not in take.origin.inputs:
                raise ValueError(f"Realization `{tid}` has no `voice` input slot to rewire")
            voice = g.get(vid)
            if voice.kind != "voice":
                raise ValueError(f"Expected `voice` node, got `{voice.kind}` ({vid})")
            new_eng = str(voice.payload.get("engine_id") or "guide_synth").strip() or "guide_synth"
            cur_cmd = str(take.origin.command or "")
            new_cmd = cur_cmd if cur_cmd == "audio.render.guide_synth" else f"audio.render.{new_eng}"
            undo_depth_before = len(g._undo_stack)
            g.rewire_derivation_input(tid, "voice", (vid,), new_command=new_cmd)
            c._save()
            if _as_bool(kw.get("async"), False) and "enqueue_nodes" in self.view_hooks:
                self._call_hook("enqueue_nodes", [tid])
                res = {"node": g.get(tid).to_dict(), "queued": True, "voice_id": vid}
                return (
                    f"Switched voice -> {voice.name or vid} (queued recompute)",
                    res,
                    True,
                    format_command("take.set_voice", tid, vid, **{"async": True}),
                )
            res = c.recompute_node(tid)
            # Collapse rewire + recompute into 1 atomic Undo step!
            while len(g._undo_stack) > undo_depth_before + 1:
                g._undo_stack.pop()
            res["voice_id"] = vid
            self._call_hook("on_rendered", {"node": g.get(tid).to_dict()})
            return (
                f"Switched voice -> {voice.name or vid} ({tid})",
                res,
                True,
                format_command("take.set_voice", tid, vid),
            )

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
                st_lbl = str(kw.get("label", "")).strip()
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
            lbl = str(kw.get("label", "")).strip()
            disp_lbl = lbl or ((g.get(vid).name or g.get(vid).label) if vid else (pnode.name or pnode.label or f"Staff {n_idx}"))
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
                "score.add_staff", sid, phrase=pid, voice=(vid or None), clef=clef, label=(lbl or None),
                channel=(kw.get("channel") or None),
            )
            return f"Added staff `{disp_lbl}` ({staff_id})", {"score_id": sid, "staff_id": staff_id}, True, canon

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
            old_pid = str(target.get("phrase_id") or "")
            old_vid = str(target.get("voice_id") or "")
            old_lbl = str(target.get("label") or "").strip()
            auto_label_pool: set[str] = {""}
            for cand_id in (old_pid, old_vid):
                if cand_id and cand_id in g:
                    cn = g.get(cand_id)
                    for nm in (cn.name, cn.label, str((cn.payload or {}).get("name") or "")):
                        if nm and nm.strip():
                            auto_label_pool.add(nm.strip())
            for vn_all in g.nodes(kind="voice"):
                for nm in (vn_all.name, vn_all.label, str((vn_all.payload or {}).get("name") or "")):
                    if nm and nm.strip():
                        auto_label_pool.add(nm.strip())
            for pn_all in g.nodes(kind="phrase"):
                for nm in (pn_all.name, pn_all.label, str((pn_all.payload or {}).get("name") or "")):
                    if nm and nm.strip():
                        auto_label_pool.add(nm.strip())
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
                target["label"] = str(kw["label"]).strip()
            elif ("voice" in kw or "phrase" in kw) and (
                old_lbl in auto_label_pool or old_lbl.startswith("Staff ")
            ):
                # Clear stale auto-derived label so the staff dynamically tracks its Voice/Phrase name (`BUG-067`)
                target["label"] = ""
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

        if v in ("score.set_key_change", "phrase.set_key_change"):
            expected_kind = "score" if v == "score.set_key_change" else "phrase"
            if len(args) < 1:
                raise ValueError(f"Usage: {v} <{expected_kind}_id> bar=<1..N> [key=\"<Key>\" | clear=true | clear_all=true]")
            nid = self._resolve_node_ref(args[0])
            node = g.get(nid)
            if node.kind != expected_kind:
                raise TypeError(f"Expected `{expected_kind}` node, got `{node.kind}` ({nid})")
            payload = node.payload_copy()
            kcs = [dict(e) for e in (payload.get("key_changes") or ())]
            clear_all = _as_bool(kw.get("clear_all"), False)
            if clear_all:
                payload.pop("key_changes", None)
                c.update_node(nid, {"payload": payload})
                self._call_hook("on_graph_changed")
                canon = format_command(v, nid, clear_all=True)
                return f"Cleared all key modulations on {nid}", {"node_id": nid, "key_changes": []}, True, canon
            raw_bar = kw.get("bar") if "bar" in kw else (args[1] if len(args) > 1 else None)
            if raw_bar is None:
                raise ValueError(f"{v} requires `bar=<1..N>` (or `clear_all=true`)")
            try:
                bar_num = int(raw_bar)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid bar `{raw_bar}`; expected integer >= 1") from exc
            if bar_num < 1:
                raise ValueError(f"bar must be >= 1, got {bar_num}")
            clear_one = _as_bool(kw.get("clear"), False)
            raw_k = str(kw.get("key") if "key" in kw else (args[2] if len(args) > 2 else "")).strip()
            if clear_one or not raw_k:
                new_kcs = [e for e in kcs if int(e.get("bar", 0)) != bar_num]
                if new_kcs:
                    payload["key_changes"] = new_kcs
                else:
                    payload.pop("key_changes", None)
                c.update_node(nid, {"payload": payload})
                self._call_hook("on_graph_changed")
                canon = format_command(v, nid, bar=bar_num, clear=True)
                return f"Cleared key change at Bar {bar_num}", {"node_id": nid, "bar": bar_num, "key_changes": new_kcs}, True, canon
            parse_key_signature(raw_k)
            new_kcs = [e for e in kcs if int(e.get("bar", 0)) != bar_num]
            new_kcs.append({"bar": bar_num, "key": raw_k})
            new_kcs.sort(key=lambda e: int(e["bar"]))
            payload["key_changes"] = new_kcs
            c.update_node(nid, {"payload": payload})
            self._call_hook("on_graph_changed")
            canon = format_command(v, nid, bar=bar_num, key=raw_k)
            return f"Modulation Bar {bar_num} → {raw_k}", {"node_id": nid, "bar": bar_num, "key": raw_k, "key_changes": new_kcs}, True, canon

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

        return None
