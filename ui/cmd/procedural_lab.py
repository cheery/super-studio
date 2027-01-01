"""CommandBus handlers for node.*, decimal.*, procedural phrase.*, lab.*, and key.detect."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


class CmdProceduralLabMixin:
    def _dispatch_procedural_lab(self, cmd: ParsedCommand, v: str, args: tuple[str, ...], kw: dict[str, str], c: StudioApp, g: Any) -> tuple[str, dict[str, Any], bool, str] | None:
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
                # Auto-thaw derived `#project.key` (e.g. from `key.detect`) when user changes the song key (`BUG-059`)
                if args[0].strip().lower() == "#project.key" and not node.is_editable:
                    thaw_res = c.thaw_node(nid, {})
                    new_kid = str(thaw_res["node"]["id"])
                    c.bind_tag({"tag": "project.key", "node_id": new_kid})
                    c.replace_node(nid, {"new_id": new_kid, "delete_old": False})
                    self._call_hook("on_node_replaced", nid, new_kid)
                    nid = new_kid
                    node = c.graph.get(nid)
                p = node.payload_copy()
                p["value"] = val_str
                res = c.update_node(nid, {"payload": p})
                if str(p.get("role", "")).lower() in ("lyrics", "key"):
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
                raise ValueError("Usage: node.replace <old_id> <new_id> [delete_old=false] [splice=false]")
            old_id = self._resolve_node_ref(args[0])
            new_id = self._resolve_node_ref(args[1])
            del_old = _as_bool(kw.get("delete_old"), False)
            do_splice = _as_bool(kw.get("splice"), False)
            if do_splice:
                if del_old:
                    raise ValueError("Cannot pass `delete_old=true` with `splice=true` (parent is still an input to the spliced child)")
                res = c.splice_node(old_id, {"new_id": new_id})
                self._call_hook("on_node_replaced", old_id, new_id)
                rw = int(res.get("rewired_count", 0))
                canon = format_command("node.splice", old_id, new_id)
                return f"Spliced {new_id} into {old_id} refs ({rw} rewired)", res, True, canon
            res = c.replace_node(old_id, {"new_id": new_id, "delete_old": del_old})
            self._call_hook("on_node_replaced", old_id, new_id)
            canon = format_command("node.replace", old_id, new_id, delete_old=del_old)
            return f"Replaced {old_id} -> {new_id}", res, True, canon

        if v == "node.splice":
            if len(args) < 2:
                raise ValueError("Usage: node.splice <parent_id> <derived_child_id>")
            old_id = self._resolve_node_ref(args[0])
            new_id = self._resolve_node_ref(args[1])
            res = c.splice_node(old_id, {"new_id": new_id})
            self._call_hook("on_node_replaced", old_id, new_id)
            rw = int(res.get("rewired_count", 0))
            casc = len(res.get("cascaded_ids") or ())
            extra = f" (+{casc} cascaded)" if casc else ""
            canon = format_command("node.splice", old_id, new_id)
            if rw == 0:
                return f"No external refs on {old_id} to rewire into {new_id}", res, False, canon
            return f"Spliced {new_id} into {old_id} refs ({rw} rewired{extra})", res, True, canon

        if v == "node.duplicate":
            if len(args) < 1:
                raise ValueError('Usage: node.duplicate <id> [name="..."] [open=false]')
            nid = self._resolve_node_ref(args[0])
            custom_name = kw.get("name")
            open_ed = _as_bool(kw.get("open"), False)
            with c._lock:
                dup = g.duplicate_node(nid, name=custom_name)
                c._save()
                res = {"node": c._serialize_node(dup)}
            new_id = str(dup.id)
            if open_ed:
                self._call_hook("view_focus", new_id, True)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command("node.duplicate", nid, name=custom_name, open=True if open_ed else None)
            return f"Duplicated {nid} -> {new_id} ({dup.name or new_id})", res, True, canon

        if v == "project.inspect":
            if len(args) < 1:
                raise ValueError("Usage: project.inspect <project_slug_or_path> [kind=phrase|voice|realization|fx_chain|curve|text]")
            from engine.project_import import list_project_assets
            info = list_project_assets(args[0], kind=kw.get("kind"))
            return f"{info['project_name']}: {len(info['assets'])} importable asset(s)", info, False, format_command("project.inspect", args[0], kind=kw.get("kind"))

        if v == "project.import":
            if len(args) < 2:
                raise ValueError('Usage: project.import <project_slug_or_path> <source_node_id> [name="..."]')
            from engine.project_import import import_node_from_project
            with c._lock:
                imp = import_node_from_project(
                    g,
                    c.project_dir,
                    args[0],
                    args[1],
                    custom_name=kw.get("name"),
                )
                c._save()
                new_node = imp["node"]
                comp = imp.get("companion_phrase")
                comp_v = imp.get("companion_voice")
                res = {
                    "node": c._serialize_node(new_node),
                    "imported_from": imp["imported_from"],
                    "copied_files": imp["copied_files"],
                    "companion_phrase": c._serialize_node(comp) if comp is not None else None,
                    "companion_voice": c._serialize_node(comp_v) if comp_v is not None else None,
                }
            self._call_hook("on_node_selected", str(new_node.id))
            src_p = imp["imported_from"]["project"]
            canon = format_command("project.import", args[0], args[1], name=kw.get("name"))
            extras: list[str] = []
            if comp is not None:
                extras.append(f"phrase `{comp.name or comp.id}`")
            if comp_v is not None:
                extras.append(f"voice `{comp_v.name or comp_v.id}`")
            bpm_mm = imp.get("bpm_mismatch")
            mm_note = f" ({bpm_mm[0]}→{bpm_mm[1]} BPM: STALE — click ↻ Recompute)" if bpm_mm else ""
            if extras:
                msg = f"Pulled take `{new_node.name or new_node.id}` + {' + '.join(extras)} ← {src_p}{mm_note}"
            else:
                msg = f"Pulled {new_node.kind} `{new_node.name or new_node.id}` ← {src_p}{mm_note}"
            return msg, res, True, canon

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

        if v == "phrase.rekey":
            if len(args) < 1:
                raise ValueError('Usage: phrase.rekey <phrase_id> from="D minor" to="G major" [octave_shift=0] [in_place=false] [replace_id=<id>]')
            pid = self._resolve_node_ref(args[0])
            fk = str(kw.get("from") or kw.get("from_key") or (args[1] if len(args) > 1 else "")).strip()
            tk = str(kw.get("to") or kw.get("to_key") or (args[2] if len(args) > 2 else "")).strip()
            if not fk or not tk:
                raise ValueError('Usage: phrase.rekey <phrase_id> from="D minor" to="G major" [octave_shift=0] [in_place=false]')
            oct_s = int(kw.get("octave_shift", kw.get("oct", "0")) or 0)
            acc_m = str(kw.get("accidental_mode", kw.get("accidentals", "preserve")) or "preserve").strip().lower()
            in_place = _as_bool(kw.get("in_place"), False)
            rep_raw = kw.get("replace_id")
            rep_id = self._resolve_node_ref(rep_raw) if rep_raw else None
            res = c.command_rekey_phrase({
                "phrase_id": pid,
                "from_key": fk,
                "to_key": tk,
                "octave_shift": oct_s,
                "accidental_mode": acc_m,
                "in_place": in_place,
                "replace_id": rep_id,
                "name": kw.get("name", ""),
            })
            new_id = str(res["node"]["id"])
            if in_place:
                self._call_hook("on_graph_changed")
                canon = format_command(
                    "phrase.rekey",
                    pid,
                    from_key=fk,
                    to_key=tk,
                    octave_shift=oct_s if oct_s else None,
                    accidental_mode=acc_m if acc_m != "preserve" else None,
                    in_place=True,
                )
                return f"Re-keyed {pid} ({fk} → {tk}) in place", res, True, canon
            if rep_id:
                self._call_hook("on_node_replaced", rep_id, new_id)
            else:
                self._call_hook("on_node_selected", new_id)
            canon = format_command(
                "phrase.rekey",
                pid,
                from_key=fk,
                to_key=tk,
                octave_shift=oct_s if oct_s else None,
                accidental_mode=acc_m if acc_m != "preserve" else None,
                replace_id=rep_id,
                name=kw.get("name"),
            )
            return f"Re-keyed {pid} ({fk} → {tk}) -> {new_id}", res, True, canon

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
            ts_val = str(kw.get("time_sig", "4/4") or "4/4").strip()
            key_nid = self._resolve_node_ref(kw["key_id"]) if kw.get("key_id") else None
            key_ov = str(kw.get("key") or kw.get("key_override") or "").strip() or None
            res = c.command_procedural_phrase("chords", {
                "progression": prog if not prog_nid else None,
                "progression_node_id": prog_nid,
                "key_node_id": key_nid,
                "key_override": key_ov,
                "bars": bars_val,
                "voicing": voicing,
                "octave": octave,
                "velocity": vel,
                "gate": gate,
                "time_sig": ts_val,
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
                time_sig=ts_val if ts_val != "4/4" else None,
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
            ts_val = canonical_time_sig(str(kw.get("time_sig") or kw.get("meter") or "4/4").strip())
            res = c.command_procedural_phrase("euclidean", {
                "k": k_val,
                "n": n_val,
                "rotation": rot,
                "step_beats": step,
                "bars": bars,
                "pitch": pitch,
                "swing": swing,
                "gate": gate,
                "time_sig": ts_val,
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
                time_sig=ts_val if ts_val != "4/4" else None,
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
                elif k in ("semitones", "octave_shift", "k", "n", "rot", "hits", "steps", "rotation", "pitch", "octaves", "degree", "times", "seed", "vel_jitter", "octave", "velocity", "axis_pitch", "bass_oct", "top_oct"):
                    params_d[k] = None if str(val).strip().lower() in ("none", "") else int(val)
                elif k in ("bars", "start_bar", "end_bar", "cut_beat", "factor", "rate_beats", "step_beats", "gate", "timing_beats", "velocity_scale"):
                    s_low = str(val).strip().lower()
                    if k == "bars" and s_low == "auto":
                        params_d[k] = "auto"
                    else:
                        params_d[k] = None if s_low in ("none", "") else float(val)
                elif k in ("diatonic", "include_source", "dedupe"):
                    params_d[k] = _as_bool(val, True)
                elif k == "time_sig":
                    s_ts = str(val).strip()
                    params_d[k] = None if (not s_ts or s_ts.lower() == "none" or canonical_time_sig(s_ts) == "4/4") else canonical_time_sig(s_ts)
                elif k in ("key_override", "local_key"):
                    s_ko = str(val).strip()
                    params_d["key_override"] = None if (not s_ko or s_ko.lower() == "none") else s_ko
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
                elif kind_m == "punch":
                    if "phrase_id" in kws or "phrase" in kws or "overlay" in kws:
                        raw_pp = kws.get("phrase_id", kws.get("phrase", kws.get("overlay", ""))).strip()
                        mp["phrase_id"] = self._resolve_node_ref(raw_pp) if raw_pp else ""
                    if "every_bars" in kws:
                        mp["every_bars"] = float(kws["every_bars"])
                    if "at_beat" in kws:
                        mp["at_beat"] = float(kws["at_beat"])
                    if "window_beats" in kws:
                        mp["window_beats"] = float(kws["window_beats"])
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

        # ---- Functional Harmony Chord Generator (`SPEC-081` / `WRK-083` / `WRK-088` / `WRK-089`) ----
        if v in ("harmony.generate", "harmony.from_melody", "harmony.inpaint", "harmony.substitute", "harmony.analyze", "harmony.read_phrase", "harmony.modulate"):
            from core.harmony import (
                analyze_progression,
                extract_progression_from_phrase,
                generate_section_progression,
                harmonize_melody_viterbi,
                inpaint_progression,
                replace_progression_slot,
                suggest_substitutes,
            )
            from core.modulation import build_modulation_progression, find_pivot_chords

            key_str = str(kw.get("key") or "").strip()
            key_nid = self._resolve_node_ref(kw["key_id"]) if kw.get("key_id") else None
            if not key_str:
                key_str, key_nid = c.runner._resolve_key_only(g, key_node_id=key_nid)

            def _pack_slots(slots: Any) -> list[dict[str, Any]]:
                return [
                    {
                        "slot_index": s.slot_index,
                        "bar_index": s.bar_index,
                        "token": s.token,
                        "sounding_name": s.sounding_name,
                        "function": s.function,
                        "role_label": s.role_label,
                        "tension": s.tension,
                        "is_borrowed": s.is_borrowed,
                        "is_modal_color": s.is_modal_color,
                        "dur_beats": s.dur_beats,
                        "slot_key": s.slot_key,
                        "is_modulation": s.is_modulation,
                        "explanation": s.explanation,
                    }
                    for s in slots
                ]

            if v == "harmony.modulate":
                to_key = str(kw.get("to") or (args[0] if args else "")).strip()
                if not to_key:
                    raise ValueError('Usage: harmony.modulate to="Eb lydian" [from="C dorian"] [style=pivot|dominant|parallel|direct] [bars_a=4] [bars_b=4] [spice=0.40] [seed=42] [create=false]')
                from_key = str(kw.get("from") or key_str).strip() or key_str
                style_v = str(kw.get("style", "pivot")).strip().lower()
                ba = int(kw.get("bars_a", "4"))
                bb = int(kw.get("bars_b", "4"))
                sec_a = str(kw.get("section_a", "verse"))
                sec_b = str(kw.get("section_b", "chorus"))
                sp = float(kw.get("spice", "0.40"))
                seed_v = int(kw.get("seed", "42"))
                create_p = _as_bool(kw.get("create"), False)
                plan = build_modulation_progression(
                    from_key=from_key,
                    to_key=to_key,
                    style=style_v,
                    bars_a=ba,
                    bars_b=bb,
                    section_a=sec_a,
                    section_b=sec_b,
                    spice=sp,
                    seed=seed_v,
                )
                pivs = [
                    {"sounding_name": p.sounding_name, "from_token": p.from_token, "to_token": p.to_token, "explanation": p.explanation}
                    for p in find_pivot_chords(plan.from_key, plan.to_key, limit=4)
                ]
                data = {
                    "progression": plan.progression,
                    "sounding_progression": plan.sounding_progression,
                    "from_key": plan.from_key,
                    "to_key": plan.to_key,
                    "style": plan.style,
                    "bridge_chord": plan.bridge_chord,
                    "bridge_explanation": plan.bridge_explanation,
                    "key_changes": list(plan.key_changes),
                    "pivots": pivs,
                    "slots": _pack_slots(plan.slots),
                }
                changed = False
                if create_p:
                    use_ko = plan.from_key if plan.from_key.lower() != key_str.lower() else None
                    res = c.command_procedural_phrase("chords", {
                        "progression": plan.progression,
                        "key_node_id": None if use_ko else key_nid,
                        "key_override": use_ko,
                        "bars": "auto",
                        "voicing": str(kw.get("voicing", "smooth")),
                        "octave": int(kw.get("octave", "3")),
                        "gate": float(kw.get("gate", "0.95")),
                        "time_sig": str(kw.get("time_sig", "4/4")),
                        "name": kw.get("name", f"Mod {plan.from_key} -> {plan.to_key}"),
                    })
                    data["node"] = res["node"]
                    self._call_hook("on_node_selected", str(res["node"]["id"]))
                    changed = True
                canon = format_command("harmony.modulate", to=plan.to_key, style=style_v, bars_a=ba, bars_b=bb, spice=sp, seed=seed_v, create=create_p if create_p else None)
                return f"Modulated {plan.from_key} -> {plan.to_key} ({style_v}): {plan.progression}", data, changed, canon

            if v == "harmony.read_phrase":
                if len(args) < 1 and not kw.get("phrase"):
                    raise ValueError("Usage: harmony.read_phrase <phrase_id> [roman=true|false]")
                mpid = self._resolve_node_ref(kw.get("phrase") or args[0])
                mnode = g.get(mpid)
                if mnode.kind != "phrase":
                    raise TypeError(f"Expected `phrase` node for chord extraction, got `{mnode.kind}`")
                use_roman = _as_bool(kw.get("roman"), True)
                hres = extract_progression_from_phrase(mnode.payload, key=key_str, roman=use_roman)
                data = {
                    "progression": hres.progression,
                    "sounding_progression": hres.sounding_progression,
                    "key": hres.key,
                    "bars": hres.bars,
                    "time_sig": hres.time_sig,
                    "slots": _pack_slots(hres.slots),
                }
                canon = format_command("harmony.read_phrase", mpid, roman=use_roman if not use_roman else None)
                return f"Read {len(hres.slots)} chords from {mpid}: {hres.progression} ({hres.sounding_progression})", data, False, canon

            if v == "harmony.analyze":
                prog = kw.get("progression") or (" ".join(args) if args else "")
                if not prog:
                    raise ValueError("Usage: harmony.analyze \"I | V | vi | IV\" [key=\"C major\"]")
                slots = analyze_progression(prog, key=key_str)
                summary = " | ".join(f"{s.token}({s.sounding_name}:{s.function[:3]})" for s in slots)
                return summary, {"key": key_str, "progression": prog, "slots": _pack_slots(slots)}, False, format_command("harmony.analyze", prog, key=key_str)

            if v == "harmony.substitute":
                if len(args) < 2 and not (kw.get("progression") and "slot" in kw):
                    raise ValueError("Usage: harmony.substitute \"I | IV | V | I\" <slot_index> [melody=<phrase_id>] [spice=0.5]")
                prog = kw.get("progression") or args[0]
                slot_i = int(kw.get("slot", args[1] if len(args) >= 2 else "0"))
                mel_payload = None
                if kw.get("melody"):
                    mpid = self._resolve_node_ref(kw["melody"])
                    mel_payload = g.get(mpid).payload
                sp = float(kw.get("spice", "0.5"))
                lim = int(kw.get("limit", "8"))
                subs = suggest_substitutes(prog, slot_i, key=key_str, melody_payload=mel_payload, spice=sp, limit=lim)
                sub_dicts = [
                    {
                        "token": s.token,
                        "sounding_name": s.sounding_name,
                        "category": s.category,
                        "function": s.function,
                        "tension": s.tension,
                        "explanation": s.explanation,
                        "melody_fit": s.melody_fit,
                        "replaced_progression": replace_progression_slot(prog, slot_i, s.token),
                    }
                    for s in subs
                ]
                lbl = ", ".join(f"{s.token}({s.sounding_name})" for s in subs[:5])
                return f"Substitutes @ slot {slot_i}: {lbl}", {"key": key_str, "slot": slot_i, "substitutes": sub_dicts}, False, format_command("harmony.substitute", prog, slot_i, spice=sp)

            if v == "harmony.generate":
                sec = str(kw.get("section", args[0] if args else "verse"))
                bars_n = int(kw.get("bars", "4"))
                sp = float(kw.get("spice", "0.35"))
                cpb = int(kw.get("chords_per_bar", kw.get("rhythm", "1")))
                seed_v = int(kw.get("seed", "42"))
                create_p = _as_bool(kw.get("create"), False)
                hres = generate_section_progression(key=key_str, section=sec, bars=bars_n, spice=sp, chords_per_bar=cpb, seed=seed_v)
                data: dict[str, Any] = {
                    "progression": hres.progression,
                    "sounding_progression": hres.sounding_progression,
                    "key": hres.key,
                    "section": hres.section,
                    "bars": hres.bars,
                    "slots": _pack_slots(hres.slots),
                }
                changed = False
                if create_p:
                    res = c.command_procedural_phrase("chords", {
                        "progression": hres.progression,
                        "key_node_id": key_nid,
                        "bars": "auto",
                        "voicing": str(kw.get("voicing", "smooth")),
                        "octave": int(kw.get("octave", "3")),
                        "gate": float(kw.get("gate", "0.95")),
                        "time_sig": str(kw.get("time_sig", "4/4")),
                        "name": kw.get("name", f"Chords ({sec.title()})"),
                    })
                    data["node"] = res["node"]
                    self._call_hook("on_node_selected", str(res["node"]["id"]))
                    changed = True
                canon = format_command("harmony.generate", section=sec, bars=bars_n, spice=sp, chords_per_bar=cpb, seed=seed_v, create=create_p if create_p else None)
                return f"Harmony ({sec}, {key_str}): {hres.progression} ({hres.sounding_progression})", data, changed, canon

            if v == "harmony.from_melody":
                if len(args) < 1 and not kw.get("phrase"):
                    raise ValueError("Usage: harmony.from_melody <phrase_id> [section=auto] [spice=0.35] [chords_per_bar=1] [time_sig=auto] [seed=42] [create=false]")
                mpid = self._resolve_node_ref(kw.get("phrase") or args[0])
                mnode = g.get(mpid)
                if mnode.kind != "phrase":
                    raise TypeError(f"Expected `phrase` node for melody harmonization, got `{mnode.kind}`")
                sec = str(kw.get("section", "auto"))
                sp = float(kw.get("spice", "0.35"))
                cpb = int(kw.get("chords_per_bar", kw.get("rhythm", "1")))
                raw_ts = str(kw.get("time_sig") or "").strip()
                req_ts = raw_ts if (raw_ts and raw_ts.lower() != "auto") else None
                seed_v = int(kw.get("seed", "42"))
                create_p = _as_bool(kw.get("create"), False)
                hres = harmonize_melody_viterbi(
                    mnode.payload,
                    key=key_str,
                    section=sec,
                    spice=sp,
                    chords_per_bar=cpb,
                    seed=seed_v,
                    time_sig=req_ts,
                )
                ts_out = hres.time_sig
                data = {
                    "progression": hres.progression,
                    "sounding_progression": hres.sounding_progression,
                    "key": hres.key,
                    "section": hres.section,
                    "bars": hres.bars,
                    "time_sig": ts_out,
                    "melody_fit": hres.melody_fit,
                    "slots": _pack_slots(hres.slots),
                }
                changed = False
                if create_p:
                    res = c.command_procedural_phrase("chords", {
                        "progression": hres.progression,
                        "key_node_id": key_nid,
                        "bars": "auto",
                        "voicing": str(kw.get("voicing", "smooth")),
                        "octave": int(kw.get("octave", "3")),
                        "gate": float(kw.get("gate", "0.95")),
                        "time_sig": ts_out,
                        "name": kw.get("name", f"Chords for {mnode.name or mpid}"),
                    })
                    data["node"] = res["node"]
                    self._call_hook("on_node_selected", str(res["node"]["id"]))
                    changed = True
                canon = format_command(
                    "harmony.from_melody",
                    mpid,
                    section=sec,
                    spice=sp,
                    chords_per_bar=cpb,
                    time_sig=req_ts,
                    seed=seed_v,
                    create=create_p if create_p else None,
                )
                fit_pct = int(round((hres.melody_fit or 0.0) * 100))
                meter_tag = f"{hres.bars}b · {ts_out}, " if ts_out != "4/4" else f"{hres.bars}b, "
                return f"Harmonized {mpid} ({meter_tag}{fit_pct}% fit): {hres.progression} ({hres.sounding_progression})", data, changed, canon

            # harmony.inpaint
            prog = kw.get("progression") or (args[0] if args else "")
            if not prog:
                raise ValueError("Usage: harmony.inpaint \"vi | ? | ? | V\" [pins=0,3] [section=auto] [spice=0.35] [seed=42]")
            pins_raw = str(kw.get("pins", "")).strip()
            pins = tuple(int(x.strip()) for x in pins_raw.split(",") if x.strip()) if pins_raw else ()
            sec = str(kw.get("section", "auto"))
            sp = float(kw.get("spice", "0.35"))
            seed_v = int(kw.get("seed", "42"))
            create_p = _as_bool(kw.get("create"), False)
            hres = inpaint_progression(prog, key=key_str, pinned_indices=pins, section=sec, spice=sp, seed=seed_v)
            data = {
                "progression": hres.progression,
                "sounding_progression": hres.sounding_progression,
                "key": hres.key,
                "section": hres.section,
                "bars": hres.bars,
                "slots": _pack_slots(hres.slots),
            }
            changed = False
            if create_p:
                res = c.command_procedural_phrase("chords", {
                    "progression": hres.progression,
                    "key_node_id": key_nid,
                    "bars": "auto",
                    "voicing": str(kw.get("voicing", "smooth")),
                    "octave": int(kw.get("octave", "3")),
                    "gate": float(kw.get("gate", "0.95")),
                    "time_sig": str(kw.get("time_sig", "4/4")),
                    "name": kw.get("name", "Chords (Inpainted)"),
                })
                data["node"] = res["node"]
                self._call_hook("on_node_selected", str(res["node"]["id"]))
                changed = True
            canon = format_command("harmony.inpaint", prog, pins=pins_raw or None, section=sec, spice=sp, seed=seed_v, create=create_p if create_p else None)
            return f"Inpainted ({key_str}): {hres.progression} ({hres.sounding_progression})", data, changed, canon

        return None
