"""CommandBus handlers for track.*, curve.*, mixer.*, fx.*, wasm_fx.import, and export.master."""
from __future__ import annotations

import copy

from core.track_harmony import is_chord_lane, reorder_track_lanes_preserving_chords
from .shared import *  # noqa: F401,F403


class CmdTrackMixerMixin:
    def _dispatch_track_mixer(self, cmd: ParsedCommand, v: str, args: tuple[str, ...], kw: dict[str, str], c: StudioApp, g: Any) -> tuple[str, dict[str, Any], bool, str] | None:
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
            if "voice" in kw:
                v_raw = str(kw.get("voice") or "").strip()
                if v_raw:
                    vid_r = self._resolve_node_ref(v_raw)
                    if g.get(vid_r).kind != "voice":
                        raise TypeError(f"Expected `voice` node, got `{g.get(vid_r).kind}` ({vid_r})")
                    target["default_voice_id"] = vid_r
                else:
                    target.pop("default_voice_id", None)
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
            if "collapsed" in kw:
                if _as_bool(kw.get("collapsed"), False):
                    target["collapsed"] = True
                else:
                    target.pop("collapsed", None)
            if "audition" in kw:
                if _as_bool(kw.get("audition"), False):
                    target["audition"] = True
                else:
                    target.pop("audition", None)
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
            if "collapsed" in kw:
                canon_kw["collapsed"] = bool(target.get("collapsed", False))
            if "audition" in kw:
                canon_kw["audition"] = bool(target.get("audition", False))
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
            new_lanes, new_idx, changed, lbl = reorder_track_lanes_preserving_chords(
                tp.get("lanes") or (),
                lid,
                index=int(kw["index"]) if "index" in kw else None,
                direction=str(kw.get("dir", "")),
            )
            if not changed:
                return f"Lane {lid} already at position {new_idx + 1}", {"node": {"id": tid}}, False, format_command("track.move_lane", tid, lane_id=lid, index=new_idx)
            tp["lanes"] = new_lanes
            res = c.update_node(tid, {"payload": tp})
            canon = format_command("track.move_lane", tid, lane_id=lid, index=new_idx)
            return f"Moved lane {lbl} -> #{new_idx + 1}", res, True, canon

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
                raise ValueError("Usage: track.add_clip <track_id> <source_id> [lane=...] [beat=0] [channel=...] [voice=...] [render=true|false]")
            tid = self._resolve_node_ref(args[0])
            src_id = self._resolve_node_ref(args[1])
            tr = g.get(tid)
            src = g.get(src_id)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if src.kind not in ("realization", "track", "phrase"):
                raise TypeError(f"Clip source must be `realization`, `phrase`, or `track`, got `{src.kind}` ({src_id})")
            tp = tr.payload_copy()
            lanes = list(tp.get("lanes") or [])
            lane_id = kw.get("lane") or (lanes[0]["lane_id"] if lanes else "lane_1")
            lane_obj = next((ln for ln in lanes if ln.get("lane_id") == lane_id), None)
            on_chord_lane = is_chord_lane(lane_obj)
            render_take = False if on_chord_lane else _as_bool(kw.get("render"), False)
            voice_nid = ""
            reused_take: bool | None = None
            queued_take_ids: list[str] = []
            resolved_take_id: str | None = None
            if src.kind == "phrase" and not on_chord_lane:
                raw_v = str(kw.get("voice") or "").strip()
                if raw_v:
                    voice_nid = self._resolve_node_ref(raw_v)
                    if g.get(voice_nid).kind != "voice":
                        raise TypeError(f"Expected `voice` node for clip voice, got `{g.get(voice_nid).kind}` ({voice_nid})")
                else:
                    voices_all = g.nodes(kind="voice")
                    voice_nid = voices_all[0].id if voices_all else ""
                if render_take:
                    if not voice_nid:
                        raise ValueError("Need an active or explicit `voice=<voice_id>` to resolve/render a take for this phrase")
                    seed = int(kw.get("seed", "42"))
                    eng_ov = str(kw.get("engine") or "").strip() or None
                    async_m = _as_bool(kw.get("async"), False)
                    with c._lock:
                        tr_res = c.runner.resolve_or_render_phrase_take(
                            g,
                            src.id,
                            voice_nid,
                            seed=seed,
                            engine_override=eng_ov,
                            placeholder_only=async_m,
                        )
                    take_node = tr_res["take_node"]
                    resolved_take_id = take_node.id
                    reused_take = bool(tr_res["reused"])
                    queued_take_ids = list(tr_res["queued_ids"])
                    # Replace clip source with the canonical take (`realization`), clearing draft `voice_node_id`!
                    src = take_node
                    src_id = take_node.id
                    voice_nid = ""
            # Nested `track` clips default to `channel=""` so they preserve all inner Mixer channels!
            if "channel" in kw:
                channel = str(kw["channel"]).strip()
            elif on_chord_lane:
                channel = "chords"
            elif src.kind == "track":
                channel = ""
            else:
                channel = (str(lane_obj.get("default_channel", "")) if lane_obj else "") or "piano"
            start_beat = max(0.0, float(kw.get("beat", "0")))
            clips = list(tp.get("clips") or [])
            clip_id = kw.get("clip_id") or f"clip_{len(clips) + 1}_{src_id[-4:]}"
            while any(cl.get("clip_id") == clip_id for cl in clips):
                clip_id += "x"
            clip_entry: dict[str, Any] = {
                "clip_id": clip_id,
                "source_node_id": src_id,
                "lane_id": lane_id,
                "start_beat": start_beat,
                "channel": channel,
                "label": kw.get("label", ""),
            }
            if voice_nid:
                clip_entry["voice_node_id"] = voice_nid
            clips.append(clip_entry)
            tp["clips"] = clips
            res = c.update_node(tid, {"payload": tp})
            if queued_take_ids and "enqueue_nodes" in self.view_hooks:
                self._call_hook("enqueue_nodes", queued_take_ids)
            canon = format_command(
                "track.add_clip",
                tid,
                args[1] if render_take else src_id,
                lane=lane_id,
                beat=start_beat,
                channel=(channel if (channel or src.kind != "track") else None),
                voice=(kw.get("voice") if render_take else (voice_nid or None)),
                render=(True if render_take else None),
            )
            extra_data: dict[str, Any] = {"clip_id": clip_id, **res}
            if resolved_take_id is not None:
                extra_data["take_id"] = resolved_take_id
                extra_data["reused"] = bool(reused_take)
                extra_data["queued_ids"] = queued_take_ids
                if reused_take:
                    msg = f"Picked existing take {src.name or src.label or src_id} @ beat {start_beat:g}"
                elif queued_take_ids:
                    msg = f"Queued render & placed {src.name or src.label or src_id} @ beat {start_beat:g}"
                else:
                    msg = f"Rendered & placed {src.name or src.label or src_id} @ beat {start_beat:g}"
                return msg, extra_data, True, canon
            tag_s = "Draft " if src.kind == "phrase" else ""
            return f"Placed {tag_s}{src.name or src_id} @ beat {start_beat:g}", extra_data, True, canon

        if v == "track.freeze_drafts":
            if len(args) < 1:
                raise ValueError("Usage: track.freeze_drafts <track_id> [seed=42] [engine=...] [async=true|false]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            seed = int(kw.get("seed", "42"))
            eng = kw.get("engine") or None
            async_m = _as_bool(kw.get("async"), False)
            body: dict[str, Any] = {"track_id": tid, "seed": seed, "placeholder_only": async_m}
            if eng:
                body["engine_id"] = eng
            res = c.command_freeze_track_drafts(body)
            q_ids = list(res.get("queued_ids") or ())
            if async_m and q_ids and "enqueue_nodes" in self.view_hooks:
                self._call_hook("enqueue_nodes", q_ids)
            self._call_hook("on_graph_changed")
            n_fr = len(res.get("frozen_ids") or ())
            msg = (
                f"Frozen {n_fr} draft clip(s)" + (f" (+{len(q_ids)} queued)" if q_ids else "")
                if n_fr
                else "No draft clips to freeze"
            )
            canon = format_command("track.freeze_drafts", tid, seed=seed, engine=eng)
            return msg, res, bool(n_fr), canon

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
            lane_order = [str(ln["lane_id"]) for ln in lanes if not is_chord_lane(ln)]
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
                        **({"fade_in_sec": cl["fade_in_sec"]} if cl.get("fade_in_sec") is not None else {}),
                        **({"fade_out_sec": cl["fade_out_sec"]} if cl.get("fade_out_sec") is not None else {}),
                        **({"offset_beats": cl["offset_beats"]} if cl.get("offset_beats") is not None else {}),
                        **({"voice_node_id": str(cl["voice_node_id"])} if str(cl.get("voice_node_id") or "").strip() else {}),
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

        if v == "track.new_phrase":
            if len(args) < 1:
                raise ValueError("Usage: track.new_phrase <track_id> [lane=<lid>] [beat=<f>] [bars=4] [voice=<vid>] [name=<str>] [open=true]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Derived track `{tid}` is immutable; Thaw a copy first")
            tp = tr.payload_copy()
            lanes = list(tp.get("lanes") or [])
            default_lane = str(lanes[0]["lane_id"]) if lanes else "lane_1"
            lid = str(kw.get("lane") or default_lane).strip() or default_lane
            lane_obj = next((ln for ln in lanes if str(ln.get("lane_id")) == lid), None)
            if lane_obj is None and lanes:
                lane_obj = lanes[0]
                lid = str(lane_obj["lane_id"])
            ch = str(kw.get("channel") or (lane_obj.get("default_channel") if lane_obj else "") or "piano").strip() or "piano"
            lane_lbl = str((lane_obj.get("label") if lane_obj else "") or ch).strip()
            tr_ts = str(tp.get("time_sig") or "4/4")
            bpb = max(0.25, beats_per_bar(tr_ts))
            beat_val = max(0.0, round(float(kw.get("beat", "0")), 4))
            bars_val = max(1.0, float(kw.get("bars", "4")))
            open_ed = _as_bool(kw.get("open"), True)

            # Infer best matching Voice for this lane: explicit > lane.default_voice_id > existing clips on lane > channel/label match > first voice
            vid = str(kw.get("voice") or "").strip()
            if vid and vid in g and g.get(vid).kind != "voice":
                vid = ""
            if not vid and lane_obj is not None:
                lvid = str(lane_obj.get("default_voice_id") or "").strip()
                if lvid and lvid in g and g.get(lvid).kind == "voice":
                    vid = lvid
            if not vid:
                for cl in reversed(list(tp.get("clips") or [])):
                    if str(cl.get("lane_id") or "") != lid:
                        continue
                    cv = str(cl.get("voice_node_id") or "")
                    if cv and cv in g and g.get(cv).kind == "voice":
                        vid = cv
                        break
                    sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                    if sid in g and g.get(sid).kind == "realization" and hasattr(g.get(sid).origin, "inputs"):
                        inp_v = (g.get(sid).origin.inputs or {}).get("voice")
                        v_cand = str(inp_v[0] if isinstance(inp_v, tuple) and inp_v else (inp_v or ""))
                        if v_cand and v_cand in g and g.get(v_cand).kind == "voice":
                            vid = v_cand
                            break
            if not vid:
                voices = list(g.nodes(kind="voice"))
                ch_low = ch.lower().replace("_", " ")
                lbl_low = lane_lbl.lower()
                for vn in voices:
                    vn_id = vn.id.lower()
                    vn_name = vn.name.lower()
                    if vn_id == f"voice_{ch.lower()}" or ch.lower() in vn_id or (ch_low and ch_low in vn_name) or (lbl_low and (lbl_low in vn_name or vn_name in lbl_low)):
                        vid = vn.id
                        break
                if not vid and voices:
                    vid = voices[0].id

            at_bar = max(1, int(beat_val // bpb) + 1)
            base_name = str(kw.get("name") or f"{lane_lbl.split('(')[0].strip() or 'Phrase'} (B{at_bar})").strip()
            existing_names = {str(n.name) for n in g.nodes(kind="phrase")}
            phr_name = base_name
            sfx = 2
            while phr_name in existing_names:
                phr_name = f"{base_name} #{sfx}"
                sfx += 1

            pl_phr: dict[str, Any] = {
                "name": phr_name,
                "length_bars": bars_val,
                "notes": [],
                "lyrics_text": "",
                "language": kw.get("language", "fi"),
            }
            if tr_ts != "4/4":
                pl_phr["time_sig"] = tr_ts

            # Inherit custom `SPEC-041` `rhythm_grid` (e.g. 5/7/9-tuplets) from an overlapping sibling Track clip!
            inherited_meta: dict[str, Any] = {}
            new_span_b = bars_val * bpb
            best_rg: tuple[int, dict[str, Any]] | None = None
            for cl in tp.get("clips") or ():
                cl_sb = float(Decimal(str(cl.get("start_beat", "0"))))
                sid_c = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                if not sid_c or sid_c not in g:
                    continue
                sn_c = g.get(sid_c)
                sp_c = sn_c if sn_c.kind == "phrase" else None
                if sp_c is None and sn_c.kind == "realization" and sn_c.is_derived and hasattr(sn_c.origin, "inputs"):
                    p_in = (sn_c.origin.inputs or {}).get("phrase")
                    p_cid = str(p_in[0] if isinstance(p_in, tuple) and p_in else (p_in or ""))
                    if p_cid and p_cid in g and g.get(p_cid).kind == "phrase":
                        sp_c = g.get(p_cid)
                if sp_c is None:
                    continue
                rg = sp_c.metadata.get("rhythm_grid") if isinstance(sp_c.metadata, Mapping) else None
                if not isinstance(rg, Mapping) or not (rg.get("spans") or ()):
                    continue
                cl_bars = float(Decimal(str(sp_c.payload.get("length_bars", "4"))))
                cl_bpb = max(0.25, beats_per_bar(str(sp_c.payload.get("time_sig") or tr_ts)))
                cl_eb = cl_sb + cl_bars * cl_bpb
                if cl_sb >= beat_val + new_span_b - 1e-4 or cl_eb <= beat_val + 1e-4:
                    continue
                shift = cl_sb - beat_val
                clipped_spans: list[dict[str, Any]] = []
                for sp in rg.get("spans") or ():
                    s0 = float(sp.get("start", 0.0)) + shift
                    s1 = float(sp.get("end", 0.0)) + shift
                    if s0 >= -1e-4 and s1 <= new_span_b + 1e-4 and s1 > s0 + 1e-4:
                        sp_cp = copy.deepcopy(dict(sp))
                        sp_cp["start"] = round(max(0.0, s0), 4)
                        sp_cp["end"] = round(min(new_span_b, s1), 4)
                        clipped_spans.append(sp_cp)
                if clipped_spans:
                    prio = 0 if abs(cl_sb - beat_val) < 1e-3 else 1
                    cand_rg = {"version": int(rg.get("version", 1)), "default_div": int(rg.get("default_div", 4)), "spans": clipped_spans}
                    if best_rg is None or prio < best_rg[0]:
                        best_rg = (prio, cand_rg)
            if best_rg is not None:
                inherited_meta["rhythm_grid"] = best_rg[1]

            undo_before = len(g._undo_stack)
            phr_node = g.create_node("phrase", pl_phr, name=phr_name, label=phr_name, metadata=inherited_meta or None)
            pid = phr_node.id

            use_draft = _as_bool(kw.get("draft"), False)
            placed_take_id: str | None = None
            if vid and not use_draft:
                seed_nid = str(kw.get("seed_node_id") or "").strip() or None
                if seed_nid and (seed_nid not in g or g.get(seed_nid).kind != "decimal"):
                    seed_nid = None
                if seed_nid is None:
                    for dn in g.nodes(kind="decimal"):
                        if str(dn.payload.get("unit", "")).lower() == "seed":
                            seed_nid = dn.id
                            break
                if seed_nid is None:
                    seed_val = int(kw.get("seed", "42"))
                    sn = g.create_node("decimal", {"value": Decimal(str(seed_val)), "unit": "seed"}, name="", label=f"Seed ({seed_val})")
                    seed_nid = sn.id
                v_node = g.get(vid)
                v_disp = v_node.name or str(v_node.payload.get("name") or vid)
                ph_take, _ = c.runner.prepare_realization_placeholder(
                    g,
                    pid,
                    vid,
                    seed_node_id=seed_nid,
                    name=f"{phr_name} × {v_disp}",
                    label=phr_name,
                    allow_empty_lyrics=True,
                )
                placed_take_id = ph_take.id

            clips = list(tp.get("clips") or [])
            src_clip_id = placed_take_id or pid
            cid_new = f"clip_{len(clips) + 1}_{src_clip_id[-4:]}"
            while any(str(x.get("clip_id")) == cid_new for x in clips):
                cid_new += "x"
            new_cl: dict[str, Any] = {
                "clip_id": cid_new,
                "source_node_id": src_clip_id,
                "lane_id": lid,
                "start_beat": beat_val,
                "channel": ch,
                "gain_db": 0,
                "trim_start_sec": 0,
                "label": phr_name,
            }
            if placed_take_id:
                new_cl["realization_id"] = placed_take_id
            elif vid:
                new_cl["voice_node_id"] = vid
            clips.append(new_cl)
            tp["clips"] = clips
            need_bars = int(math.ceil((beat_val + bars_val * bpb) / bpb))
            if need_bars > int(round(float(Decimal(str(tp.get("length_bars", "8")))))):
                tp["length_bars"] = need_bars
            g.update_node(tid, payload=tp)
            while len(g._undo_stack) > undo_before + 1:
                g._undo_stack.pop()
            c._save()
            tr_res = {"node": c._serialize_node(g.get(tid)), "track_id": tid}
            data = {
                "phrase_id": pid,
                "realization_id": placed_take_id or "",
                "clip_id": cid_new,
                "voice_id": vid,
                "beat": beat_val,
                "lane_id": lid,
                **tr_res,
            }
            if open_ed:
                self._call_hook("on_variation_ready", data)
            canon = format_command(
                "track.new_phrase", tid, lane=lid, beat=beat_val,
                bars=int(bars_val) if bars_val.is_integer() else bars_val,
                voice=vid or None, name=phr_name, open=open_ed,
            )
            return f"Created & placed render `{phr_name}` @ beat {beat_val:g}", data, True, canon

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
            v0 = float(kw.get("from", "0" if param.lower().startswith("send.") else ("-12" if param == "gain_db" else "-0.5")))
            v1 = float(kw.get("to", "0.85" if param.lower().startswith("send.") else ("0" if param == "gain_db" else "0.5")))
            lbl = str(kw.get("label") or f"{channel}.{param} ({v0:g}→{v1:g})").strip()
            shape = str(kw.get("shape") or ("throw" if param.lower().startswith("send.") and "from" not in kw and "to" not in kw else "")).strip().lower()
            pts_auto = (
                [{"beat": 0, "value": v0}, {"beat": round(dur * 0.12, 4), "value": v1}, {"beat": round(dur * 0.88, 4), "value": v1}, {"beat": dur, "value": v0}]
                if shape == "throw"
                else [{"beat": 0, "value": v0}, {"beat": dur, "value": v1}]
            )
            body: dict[str, Any] = {
                "track_id": tid,
                "channel": channel,
                "param": param,
                "start_beat": beat,
                "duration_beats": dur,
                "points": pts_auto,
                "label": lbl,
            }
            if kw.get("lane"):
                body["lane_id"] = kw["lane"]
            res = c.command_add_automation(body)
            autos_now = res.get("track", {}).get("payload", {}).get("automations") or []
            auto_id_out = str(autos_now[-1]["auto_id"]) if autos_now else ""
            curve_id_out = str(res.get("curve", {}).get("id", ""))
            canon = format_command("track.add_auto", tid, channel=channel, param=param, beat=beat, dur=dur, **{"from": v0, "to": v1})
            return f"Added {channel}.{param} automation @ beat {beat:g}", {"auto_id": auto_id_out, "curve_id": curve_id_out, **res}, True, canon

        if v == "track.update_auto":
            if len(args) < 1 or "auto_id" not in kw:
                raise ValueError("Usage: track.update_auto <track_id> auto_id=<id> [channel=...] [param=...] [beat=...] [dur=...] [from=...] [to=...] [flip=true] [label=...]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            aid = str(kw["auto_id"]).strip()
            tp = tr.payload_copy()
            autos = [dict(a) for a in (tp.get("automations") or [])]
            target = next((a for a in autos if str(a.get("auto_id")) == aid), None)
            if target is None:
                raise LookupError(f"Automation `{aid}` not found on track `{tid}`")
            old_dur = max(0.25, float(Decimal(str(target.get("duration_beats", 4)))))
            new_ch = str(kw.get("channel", target.get("channel", "master"))).strip() or "master"
            new_param = str(kw.get("param", target.get("param", "gain_db"))).strip() or "gain_db"
            new_beat = max(0.0, round(float(kw["beat"]), 4)) if "beat" in kw else float(Decimal(str(target.get("start_beat", 0))))
            new_dur = max(0.5, round(float(kw["dur"]), 4)) if "dur" in kw else old_dur
            new_lbl = str(kw["label"]).strip() if "label" in kw else str(target.get("label") or f"{new_ch}.{new_param}")
            if "label" not in kw and ("channel" in kw or "param" in kw):
                new_lbl = f"{new_ch} · {new_param}"
            target["channel"] = new_ch
            target["param"] = new_param
            target["start_beat"] = new_beat
            target["duration_beats"] = new_dur
            target["label"] = new_lbl

            cnid = str(target.get("curve_node_id") or "")
            do_flip = str(kw.get("flip", "")).strip().lower() in ("1", "true", "yes")
            if cnid and cnid in g and g.get(cnid).kind == "curve":
                cn = g.get(cnid)
                cp = cn.payload_copy()
                pts = [dict(pt) for pt in (cp.get("points") or [])]
                if not pts:
                    pts = [{"beat": 0.0, "value": 0.0, "interp": "linear"}, {"beat": new_dur, "value": 1.0, "interp": "linear"}]
                if "from" in kw or "to" in kw:
                    v0 = float(kw["from"]) if "from" in kw else float(Decimal(str(pts[0].get("value", 0.0))))
                    v1 = float(kw["to"]) if "to" in kw else float(Decimal(str(pts[-1].get("value", 1.0))))
                    pts = [
                        {"beat": 0.0, "value": round(v0, 4), "interp": "linear"},
                        {"beat": new_dur, "value": round(v1, 4), "interp": "linear"},
                    ]
                else:
                    if abs(new_dur - old_dur) > 1e-4:
                        scale_d = new_dur / old_dur
                        for pt in pts:
                            pt["beat"] = round(max(0.0, float(Decimal(str(pt.get("beat", 0.0)))) * scale_d), 4)
                    if do_flip and len(pts) >= 2:
                        vals = [float(Decimal(str(pt.get("value", 0.0)))) for pt in pts]
                        for pt, rv in zip(pts, reversed(vals)):
                            pt["value"] = round(rv, 4)
                cp["points"] = pts
                cp["target_param"] = new_param
                cp["unit"] = "dB" if new_param == "gain_db" else ("pan" if new_param == "pan" else ("bpm" if new_param == "bpm" else ("send" if new_param.lower().startswith("send.") else "")))
                c.update_node(cnid, {"payload": cp, "label": new_lbl}, include_state=False)

            tp["automations"] = autos
            res = c.update_node(tid, {"payload": tp}, include_state=False)
            canon = format_command(
                "track.update_auto", tid, auto_id=aid, channel=new_ch, param=new_param, beat=new_beat, dur=new_dur
            )
            return f"Updated automation {new_ch} · {new_param} @ {new_beat:g}b ({new_dur:g}b)", {"auto_id": aid, **res}, True, canon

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

        if v in ("track.insert_bars", "track.shift_bars"):
            if len(args) < 2:
                raise ValueError("Usage: track.insert_bars <track_id> <delta_bars> [at_bar=1]")
            tid = self._resolve_node_ref(args[0])
            delta_b = int(round(float(args[1])))
            at_bar = int(kw.get("at_bar", "1"))
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived/immutable — thaw it first")
            new_tp = shift_track_payload_bars(tr.payload_copy(), at_bar=at_bar, delta_bars=delta_b)
            res = c.update_node(tid, {"payload": new_tp})
            verb_txt = f"Inserted +{delta_b} bars" if delta_b > 0 else f"Shifted {delta_b} bars"
            return (
                f"{verb_txt} @ B{at_bar} (len {new_tp['length_bars']}b)",
                res,
                True,
                format_command("track.insert_bars", tid, delta_b, at_bar=at_bar),
            )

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
                raise ValueError("Usage: mixer.create_channel <board_id> name=<str> [key=<str>] [preset=...]")
            bid = self._resolve_node_ref(args[0])
            name = kw.get("name") or f"Channel {len(g.nodes(kind='mix_channel')) + 1}"
            ch_key = str(kw.get("key") or kw.get("channel_key") or "").strip()
            preset = kw.get("preset", "")
            res = c.command_create_channel({"board_id": bid, "name": name, "channel_key": ch_key, "preset": preset})
            cid = str(res["node"]["id"])
            self._call_hook("on_graph_changed")
            canon = format_command("mixer.create_channel", bid, name=name, key=ch_key or None, preset=preset or None)
            return f"Added mixer channel {name} ({cid})", res, True, canon

        if v == "mixer.delete_channel":
            if len(args) < 1:
                raise ValueError("Usage: mixer.delete_channel <channel_id>")
            cid = self._resolve_node_ref(args[0])
            res = c.command_delete_channel({"channel_id": cid})
            self._call_hook("on_node_deleted", cid)
            return f"Deleted mixer channel {cid}", res, True, format_command("mixer.delete_channel", cid)

        if v == "mixer.create_variant":
            if len(args) < 1:
                raise ValueError("Usage: mixer.create_variant <board_id> [name=...] [mute=<ch_id_or_key,...>]")
            src_bid = self._resolve_node_ref(args[0])
            src_bd = g.get(src_bid)
            if src_bd.kind != "mix_board":
                raise TypeError(f"Expected `mix_board`, got `{src_bd.kind}` ({src_bid})")
            existing_names = {str(b.name or b.payload.get("name") or "").strip().lower() for b in g.nodes(kind="mix_board")}
            raw_name = str(kw.get("name") or "").strip()
            if not raw_name:
                base_n = str(src_bd.name or src_bd.payload.get("name") or "Mix").strip()
                k_i = 2
                raw_name = f"{base_n} (Variant {k_i})"
                while raw_name.lower() in existing_names:
                    k_i += 1
                    raw_name = f"{base_n} (Variant {k_i})"
            bp = src_bd.payload_copy()
            bp["name"] = raw_name
            ch_ids = [str(x) for x in (bp.get("channel_ids") or [])]
            muted = [str(x) for x in (bp.get("muted_channel_ids") or [])]
            raw_mute = str(kw.get("mute") or "").strip()
            if raw_mute:
                for tok in [t.strip() for t in raw_mute.split(",") if t.strip()]:
                    found_cid: str | None = None
                    if tok in ch_ids:
                        found_cid = tok
                    else:
                        tok_low = tok.lower()
                        for cid in ch_ids:
                            if cid in g:
                                cn = g.get(cid)
                                ck = str(cn.payload.get("channel_key") or "").strip().lower()
                                nm = str(cn.name or cn.payload.get("name") or "").strip().lower()
                                if tok_low in (ck, nm, cid.lower()):
                                    found_cid = cid
                                    break
                    if found_cid is None:
                        raise LookupError(f"Channel `{tok}` not found on mix board `{src_bid}`")
                    if found_cid not in muted:
                        muted.append(found_cid)
            if muted:
                bp["muted_channel_ids"] = muted
            else:
                bp.pop("muted_channel_ids", None)
            res = c.create_node({"kind": "mix_board", "name": raw_name, "label": raw_name, "payload": bp})
            new_bid = str(res["node"]["id"])
            self._call_hook("on_graph_changed")
            canon = format_command("mixer.create_variant", src_bid, name=raw_name, mute=raw_mute or None)
            return f"Created mix variant `{raw_name}` ({new_bid})", res, True, canon

        if v == "mixer.board_mute":
            if len(args) < 2:
                raise ValueError("Usage: mixer.board_mute <board_id> <channel_id_or_key> [on|off|toggle]")
            bid = self._resolve_node_ref(args[0])
            bd = g.get(bid)
            if bd.kind != "mix_board":
                raise TypeError(f"Expected `mix_board`, got `{bd.kind}` ({bid})")
            if not bd.is_editable:
                raise ValueError(f"Mix board `{bid}` is derived/immutable — thaw it first")
            ch_ids = [str(x) for x in (bd.payload.get("channel_ids") or [])]
            tok = str(args[1]).strip()
            cid: str | None = tok if tok in ch_ids else None
            if cid is None:
                tok_low = tok.lower()
                for xid in ch_ids:
                    if xid in g:
                        cn = g.get(xid)
                        ck = str(cn.payload.get("channel_key") or "").strip().lower()
                        nm = str(cn.name or cn.payload.get("name") or "").strip().lower()
                        if tok_low in (ck, nm, xid.lower()):
                            cid = xid
                            break
            if cid is None:
                raise LookupError(f"Channel `{tok}` not found on mix board `{bid}`")
            act = str(args[2] if len(args) >= 3 else kw.get("state", "toggle")).strip().lower()
            if act not in ("on", "off", "toggle", "true", "false"):
                raise ValueError(f"Invalid mute state `{act}` (expected on|off|toggle)")
            bp = bd.payload_copy()
            muted = [str(x) for x in (bp.get("muted_channel_ids") or []) if str(x) in ch_ids]
            was_muted = cid in muted
            want_muted = (not was_muted) if act == "toggle" else (act in ("on", "true"))
            if want_muted and cid not in muted:
                muted.append(cid)
            elif not want_muted and cid in muted:
                muted.remove(cid)
            if muted:
                bp["muted_channel_ids"] = muted
            else:
                bp.pop("muted_channel_ids", None)
            res = c.update_node(bid, {"payload": bp})
            self._call_hook("on_mixer_live_update", cid, "mute", want_muted)
            ch_n = g.get(cid) if cid in g else None
            ch_lbl = (ch_n.name or ch_n.label or cid) if ch_n else cid
            canon = format_command("mixer.board_mute", bid, cid, "on" if want_muted else "off")
            return f"Board `{bd.name or bid}` mute {ch_lbl}: {'ON' if want_muted else 'OFF'}", res, True, canon

        if v == "export.target_add":
            from core.export_targets import (
                BATCH_EXPORT_MODES,
                EXPORT_TARGETS_TAG,
                load_pinned_export_targets,
                primary_mix_board_id,
                primary_track_id,
                resolve_default_export_stem,
                slugify_export_name,
            )

            tid = self._resolve_node_ref(kw["track"]) if kw.get("track") else primary_track_id(g)
            mid = self._resolve_node_ref(kw["mixer"]) if kw.get("mixer") else primary_mix_board_id(g)
            if tid is not None and g.get(tid).kind != "track":
                raise TypeError(f"Expected `track`, got `{g.get(tid).kind}` ({tid})")
            if mid is not None and g.get(mid).kind != "mix_board":
                raise TypeError(f"Expected `mix_board`, got `{g.get(mid).kind}` ({mid})")
            mode_t = str(kw.get("mode") or "wav").strip().lower()
            if mode_t not in BATCH_EXPORT_MODES:
                raise ValueError(f"Unsupported target mode `{mode_t}` (expected one of: {', '.join(BATCH_EXPORT_MODES)})")
            proj_slug = slugify_export_name(c.project_dir.name)
            name_t = str(kw.get("name") or (args[0] if args else "")).strip()
            if not name_t:
                name_t = resolve_default_export_stem(g, proj_slug, track_id=tid, mixer_id=mid)
            targets = load_pinned_export_targets(g)
            tgt_id = slugify_export_name(name_t)
            targets = [t for t in targets if t["target_id"] != tgt_id]
            new_item = {"target_id": tgt_id, "name": name_t, "track_id": tid, "mixer_id": mid, "mode": mode_t}
            targets.append(new_item)
            c.command_set_project_text(
                EXPORT_TARGETS_TAG,
                json.dumps(targets, ensure_ascii=False, separators=(",", ":")),
                role="notes",
                default_name="Export Targets",
                language="",
            )
            self._call_hook("on_graph_changed")
            canon = format_command("export.target_add", name=name_t, track=tid, mixer=mid, mode=mode_t)
            return f"Pinned export target `{name_t}` ({len(targets)} total)", {"target": new_item, "targets": targets}, True, canon

        if v == "export.target_remove":
            from core.export_targets import EXPORT_TARGETS_TAG, load_pinned_export_targets, slugify_export_name

            if len(args) < 1 and not kw.get("name") and not kw.get("id"):
                raise ValueError("Usage: export.target_remove <target_id_or_name>")
            ref = str(kw.get("id") or kw.get("name") or args[0]).strip()
            ref_slug = slugify_export_name(ref)
            targets = load_pinned_export_targets(g)
            kept = [t for t in targets if t["target_id"] != ref and t["target_id"] != ref_slug and t["name"].lower() != ref.lower()]
            if len(kept) == len(targets):
                raise LookupError(f"Export target `{ref}` not found")
            c.command_set_project_text(
                EXPORT_TARGETS_TAG,
                json.dumps(kept, ensure_ascii=False, separators=(",", ":")),
                role="notes",
                default_name="Export Targets",
                language="",
            )
            self._call_hook("on_graph_changed")
            canon = format_command("export.target_remove", ref)
            return f"Removed export target `{ref}` ({len(kept)} left)", {"targets": kept}, True, canon

        if v == "export.target_list":
            from core.export_targets import discover_project_export_variants, slugify_export_name

            proj_slug = slugify_export_name(c.project_dir.name)
            variants = discover_project_export_variants(g, proj_slug)
            items = [
                {
                    "target_id": vr.target_id,
                    "label": vr.label,
                    "track_id": vr.track_id,
                    "mixer_id": vr.mixer_id,
                    "stem": vr.stem,
                    "mode": vr.mode,
                    "pinned": vr.pinned,
                }
                for vr in variants
            ]
            summary = f"{len(items)} export variant(s): " + ", ".join(vr.stem for vr in variants[:5])
            return summary, {"variants": items}, False, "export.target_list"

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
            if str(mod.get("type", "")).lower() == "wasm_fx" and key == "preset":
                preset_key = str(kw["value"]).strip()
                cart = resolve_fx_cartridge(str(mod.get("cartridge_id") or ""))
                p_obj = cart.resolve_preset(preset_key)
                if p_obj is None:
                    avail = ", ".join(p.id for p in cart.presets) or "(none)"
                    raise ValueError(f"Unknown preset `{preset_key}` for `{cart.id}` (available: {avail})")
                knobs_d = cart.default_knob_values()
                knobs_d.update(p_obj.knobs)
                mod["knobs"] = knobs_d
                fp["modules"] = mods
                res = c.update_node(fid, {"payload": fp})
                return (
                    f"WASM FX Preset -> {p_obj.label}",
                    res,
                    True,
                    format_command("fx.set_param", fid, idx=idx, key="preset", value=p_obj.id),
                )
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
                want_sha = str(kw.get("wasm_sha256") or "").strip() or None
                if cart_override:
                    cart = resolve_fx_cartridge(cart_override, expected_sha256=want_sha)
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
                        "wasm_sha256": cart.wasm_sha256,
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
                raise ValueError("Usage: fx.set_sidechain <fx_chain_id> idx=<int> source=<key:channel_key|channel_id|none>")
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
                mods[idx].pop("sidechain_channel_key", None)
                lbl = "None"
            elif src_raw.lower().startswith("key:") or src_raw.startswith("#"):
                sc_k = (src_raw[4:] if src_raw.lower().startswith("key:") else src_raw[1:]).strip().lower().replace(" ", "_")
                if not sc_k:
                    raise ValueError("Sidechain channel key cannot be empty")
                mods[idx].pop("sidechain_node_id", None)
                mods[idx]["sidechain_channel_key"] = sc_k
                lbl = f"#{sc_k}"
            else:
                src_id = self._resolve_node_ref(src_raw)
                src_n = g.get(src_id)
                mods[idx].pop("sidechain_channel_key", None)
                mods[idx]["sidechain_node_id"] = src_id
                lbl = src_n.name or src_id
            fp["modules"] = mods
            res = c.update_node(fid, {"payload": fp})
            return f"Sidechain -> {lbl}", res, True, format_command("fx.set_sidechain", fid, idx=idx, source=src_raw)

        if v == "mixer.monitor":
            def _parse_mon_arg(raw: str) -> str:
                s = str(raw).strip().lower()
                if s in ("1", "true", "on", "yes"):
                    return "on"
                if s in ("0", "false", "off", "no"):
                    return "off"
                if s == "toggle":
                    return "toggle"
                raise ValueError(f"Invalid monitor value `{raw}` (expected true, false, or toggle)")

            mono_act: str | None = None
            laptop_act: str | None = None
            if args:
                if len(args) == 1 and str(args[0]).strip().lower() in ("off", "flat", "reset", "stereo"):
                    mono_act = "off"
                    laptop_act = "off"
                else:
                    raise ValueError("Usage: mixer.monitor [mono=true|false|toggle] [laptop=true|false|toggle] | off")
            if "mono" in kw:
                mono_act = _parse_mon_arg(kw["mono"])
            if "laptop" in kw:
                laptop_act = _parse_mon_arg(kw["laptop"])
            if mono_act is None and laptop_act is None:
                raise ValueError("Usage: mixer.monitor [mono=true|false|toggle] [laptop=true|false|toggle] | off")
            res_mon = self._call_hook("mixer_monitor", mono=mono_act, laptop=laptop_act)
            if isinstance(res_mon, dict):
                m_on = bool(res_mon.get("mono", False))
                l_on = bool(res_mon.get("laptop", False))
            else:
                m_on = mono_act == "on"
                l_on = laptop_act == "on"
            parts = ([p for p, on in (("Mono", m_on), ("Laptop", l_on)) if on]) or ["Stereo Flat"]
            canon = format_command("mixer.monitor", mono=m_on, laptop=l_on)
            return f"Monitor: {' + '.join(parts)} (live only)", {"mono": m_on, "laptop": l_on}, False, canon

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
            if raw_path:
                out_path = Path(raw_path).expanduser()
            else:
                from core.export_targets import resolve_default_export_stem, slugify_export_name

                out_stem = resolve_default_export_stem(
                    g,
                    slugify_export_name(c.project_dir.name),
                    track_id=tid,
                    mixer_id=mid,
                    custom_name=str(kw.get("name") or "").strip() or None,
                )
                out_path = c.project_dir / "exports" / f"{out_stem}.wav"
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

        return None
