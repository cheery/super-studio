"""CommandBus handlers for track.*, curve.*, mixer.*, fx.*, wasm_fx.import, and export.master."""
from __future__ import annotations

import copy

from core.arrange import shift_track_payload_beats
from core.song_forms import analyze_track_form, build_form_markers
from core.tempo_map import MAX_TEMPO_BPM, MIN_TEMPO_BPM, clamp_bpm
from core.track_harmony import is_chord_lane, reorder_track_lanes_preserving_chords
from .shared import *  # noqa: F401,F403


from .mixer_fx import CmdMixerFxMixin


class CmdTrackMixerMixin(CmdMixerFxMixin):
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
            valid_presets = (*AUTOMATION_PRESETS, "flat")
            if len(args) < 1 or "preset" not in kw:
                raise ValueError(f"Usage: curve.apply_preset <curve_id> preset={'|'.join(valid_presets)} [dur=...]")
            cid = self._resolve_node_ref(args[0])
            cn = g.get(cid)
            if cn.kind != "curve":
                raise TypeError(f"Expected `curve` node, got `{cn.kind}` ({cid})")
            pkey = str(kw["preset"]).strip().lower()
            if pkey not in valid_presets:
                raise ValueError(f"Unknown automation preset `{pkey}` (valid: {', '.join(valid_presets)})")
            cp = cn.payload_copy()
            cur_pts = list(cp.get("points") or [])
            default_dur = max((float(pt.get("beat", 0.0)) for pt in cur_pts), default=4.0)
            dur = max(0.5, float(kw["dur"])) if "dur" in kw else max(1.0, default_dur)
            tp = str(cp.get("target_param") or "").strip().lower()
            cur_unit = str(cp.get("unit") or "").strip().lower()

            if tp == "bpm" or (not tp and cur_unit == "bpm"):
                if pkey in ("pan_lr", "pan_rl"):
                    raise ValueError(f"Preset `{pkey}` is not valid for a BPM tempo curve")
                bn = g.get_tag_node("project.bpm")
                base_bpm = clamp_bpm(float(bn.as_decimal())) if (bn is not None and bn.kind == "decimal") else 120.0
                bpm_shapes: dict[str, tuple[str, list[tuple[float, float]]]] = {
                    "fade_in": ("Accel ↑", [(0.0, base_bpm), (1.0, clamp_bpm(base_bpm + 20.0))]),
                    "fade_out": ("Ritard ↓", [(0.0, base_bpm), (1.0, clamp_bpm(base_bpm - 20.0))]),
                    "boost": ("Push +", [(0.0, base_bpm), (0.25, clamp_bpm(base_bpm + 12.0)), (0.75, clamp_bpm(base_bpm + 12.0)), (1.0, base_bpm)]),
                    "duck": ("Dip −", [(0.0, base_bpm), (0.20, clamp_bpm(base_bpm - 16.0)), (0.80, clamp_bpm(base_bpm - 16.0)), (1.0, base_bpm)]),
                    "flat": ("= Base BPM", [(0.0, base_bpm), (1.0, base_bpm)]),
                }
                lbl_out, pts_spec = bpm_shapes[pkey]
                cp["points"] = [{"beat": round(f * dur, 4), "value": round(val, 2), "interp": "linear"} for f, val in pts_spec]
                cp["unit"] = "bpm"
            elif tp.startswith("send.") or (not tp and cur_unit == "send"):
                if pkey in ("pan_lr", "pan_rl"):
                    raise ValueError(f"Preset `{pkey}` is not valid for a Send level curve")
                send_shapes: dict[str, tuple[str, list[tuple[float, float]]]] = {
                    "fade_in": ("Ramp ↑", [(0.0, 0.0), (1.0, 0.85)]),
                    "fade_out": ("Ramp ↓", [(0.0, 0.85), (1.0, 0.0)]),
                    "boost": ("Throw", [(0.0, 0.0), (0.15, 0.95), (0.85, 0.95), (1.0, 0.0)]),
                    "duck": ("Dip", [(0.0, 0.85), (0.20, 0.0), (0.80, 0.0), (1.0, 0.85)]),
                    "flat": ("Flat", [(0.0, 0.5), (1.0, 0.5)]),
                }
                lbl_out, pts_spec = send_shapes[pkey]
                cp["points"] = [{"beat": round(f * dur, 4), "value": val, "interp": "linear"} for f, val in pts_spec]
                cp["unit"] = "send"
            elif tp.startswith("vocal.") or tp.startswith("knob.") or ":knob." in tp or (not tp and cur_unit in ("norm", "prob", "ratio")):
                if pkey in ("pan_lr", "pan_rl"):
                    raise ValueError(f"Preset `{pkey}` is not valid for a normalized parameter curve")
                norm_shapes: dict[str, tuple[str, list[tuple[float, float]]]] = {
                    "fade_in": ("Ramp ↑", [(0.0, 0.0), (1.0, 1.0)]),
                    "fade_out": ("Ramp ↓", [(0.0, 1.0), (1.0, 0.0)]),
                    "boost": ("Peak", [(0.0, 0.5), (0.25, 0.9), (0.75, 0.9), (1.0, 0.5)]),
                    "duck": ("Dip", [(0.0, 0.8), (0.20, 0.2), (0.80, 0.2), (1.0, 0.8)]),
                    "flat": ("Flat", [(0.0, 0.5), (1.0, 0.5)]),
                }
                lbl_out, pts_spec = norm_shapes[pkey]
                cp["points"] = [{"beat": round(f * dur, 4), "value": val, "interp": "linear"} for f, val in pts_spec]
                if not cp.get("unit"):
                    cp["unit"] = "norm"
            elif pkey == "flat":
                flat_v = 0.0
                lbl_out = "Flat"
                cp["points"] = [{"beat": 0.0, "value": flat_v, "interp": "linear"}, {"beat": round(dur, 4), "value": flat_v, "interp": "linear"}]
            else:
                spec = AUTOMATION_PRESETS[pkey]
                lbl_out = str(spec["label"])
                cp["points"] = [{"beat": round(f * dur, 4), "value": val, "interp": "linear"} for f, val in spec["points"]]
                cp["unit"] = spec["unit"]
            res = c.update_node(cid, {"payload": cp})
            return f"Applied `{lbl_out}` preset to {cid}", res, True, format_command("curve.apply_preset", cid, preset=pkey, dur=dur)

        if v == "curve.apply_lfo":
            from core.lfo import (
                default_lfo_range_for_param,
                generate_lfo_points,
                parse_lfo_rate_beats,
            )

            if len(args) < 1:
                raise ValueError(
                    "Usage: curve.apply_lfo <curve_id> [shape=pulse|tri|sine|saw_up|saw_down] "
                    "[rate=1/1..1/32] [hz=<f>] [lo=<f>] [hi=<f>] [dur=<f>] [smooth_ms=4.0] [duty=0.5] [env=flat|fade_in|fade_out|swell]"
                )
            cid = self._resolve_node_ref(args[0])
            cn = g.get(cid)
            if cn.kind != "curve":
                raise TypeError(f"Expected `curve` node, got `{cn.kind}` ({cid})")
            cp = cn.payload_copy()
            cur_pts = list(cp.get("points") or [])
            default_dur = max((float(pt.get("beat", 0.0)) for pt in cur_pts), default=4.0)
            dur = max(0.25, float(kw["dur"])) if "dur" in kw else max(0.5, default_dur)
            bn = g.get_tag_node("project.bpm")
            base_bpm = clamp_bpm(float(bn.as_decimal())) if (bn is not None and bn.kind == "decimal") else 120.0
            tp = str(cp.get("target_param") or "").strip().lower()
            cur_unit = str(cp.get("unit") or "").strip().lower()
            def_lo, def_hi = default_lfo_range_for_param(tp, cur_unit, base_bpm=base_bpm)

            shape = str(kw.get("shape", "pulse")).strip().lower()
            hz_val = float(kw["hz"]) if "hz" in kw and str(kw["hz"]).strip() else None
            rate_str = str(kw.get("rate", "1/8")).strip().lower()
            period_b = parse_lfo_rate_beats(rate=rate_str if hz_val is None else None, hz=hz_val, bpm=base_bpm)
            lo_v = float(kw["lo"]) if "lo" in kw and str(kw["lo"]).strip() else def_lo
            hi_v = float(kw["hi"]) if "hi" in kw and str(kw["hi"]).strip() else def_hi
            if tp == "bpm" or (not tp and cur_unit == "bpm"):
                lo_v, hi_v = clamp_bpm(lo_v), clamp_bpm(hi_v)
            smooth_ms = float(kw.get("smooth_ms", "4.0"))
            duty = float(kw.get("duty", "0.5"))
            env = str(kw.get("env", "flat")).strip().lower()

            pts = generate_lfo_points(
                dur,
                shape=shape,
                period_beats=period_b,
                low=lo_v,
                high=hi_v,
                duty=duty,
                smooth_ms=smooth_ms,
                bpm=base_bpm,
                envelope=env,
            )
            cp["points"] = pts
            res = c.update_node(cid, {"payload": cp})
            rate_lbl = f"{hz_val:g}Hz" if hz_val is not None else rate_str
            canon = format_command(
                "curve.apply_lfo", cid, shape=shape,
                rate=rate_str if hz_val is None else None,
                hz=hz_val, lo=lo_v, hi=hi_v, dur=dur, smooth_ms=smooth_ms, duty=duty, env=env,
            )
            return f"Applied {shape} LFO ({rate_lbl}, {len(pts)} pts) to {cid}", res, True, canon

        if v == "track.add_lfo":
            from core.lfo import (
                default_lfo_range_for_param,
                generate_lfo_points,
                parse_lfo_rate_beats,
            )

            if len(args) < 1:
                raise ValueError(
                    "Usage: track.add_lfo <track_id> channel=<key> param=<param> beat=<f> dur=<f> "
                    "[shape=pulse|tri|sine|saw_up|saw_down] [rate=1/8] [hz=<f>] [lo=<f>] [hi=<f>] [smooth_ms=4.0] [duty=0.5] [env=flat] [lane=<id>] [label=<str>]"
                )
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            channel = str(kw.get("channel", "master")).strip() or "master"
            param = str(kw.get("param", "gain_db")).strip() or "gain_db"
            beat = max(0.0, float(kw.get("beat", "0")))
            dur = max(0.25, float(kw.get("dur", "4")))
            bn = g.get_tag_node("project.bpm")
            base_bpm = clamp_bpm(float(bn.as_decimal())) if (bn is not None and bn.kind == "decimal") else 120.0
            def_lo, def_hi = default_lfo_range_for_param(param, "", base_bpm=base_bpm)

            shape = str(kw.get("shape", "pulse")).strip().lower()
            hz_val = float(kw["hz"]) if "hz" in kw and str(kw["hz"]).strip() else None
            rate_str = str(kw.get("rate", "1/8")).strip().lower()
            period_b = parse_lfo_rate_beats(rate=rate_str if hz_val is None else None, hz=hz_val, bpm=base_bpm)
            lo_v = float(kw["lo"]) if "lo" in kw and str(kw["lo"]).strip() else def_lo
            hi_v = float(kw["hi"]) if "hi" in kw and str(kw["hi"]).strip() else def_hi
            if param.lower() == "bpm":
                lo_v, hi_v = clamp_bpm(lo_v), clamp_bpm(hi_v)
            smooth_ms = float(kw.get("smooth_ms", "4.0"))
            duty = float(kw.get("duty", "0.5"))
            env = str(kw.get("env", "flat")).strip().lower()
            pts = generate_lfo_points(
                dur,
                shape=shape,
                period_beats=period_b,
                low=lo_v,
                high=hi_v,
                duty=duty,
                smooth_ms=smooth_ms,
                bpm=base_bpm,
                envelope=env,
            )
            rate_lbl = f"{hz_val:g}Hz" if hz_val is not None else rate_str
            lbl = str(kw.get("label") or f"LFO {shape} {rate_lbl} ({param})").strip()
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

            # Atomic 1-step Undo and zero orphan curve on overlap failure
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
            while len(g._undo_stack) > undo_before + 1:
                g._undo_stack.pop()
            c._suspend_save = prev_susp
            if not c._suspend_save:
                c._save()
            curve_id = str((res.get("curve") or {}).get("id", ""))
            canon = format_command(
                "track.add_lfo", tid, channel=channel, param=param, beat=beat, dur=dur,
                shape=shape, rate=rate_str if hz_val is None else None, hz=hz_val,
                lo=lo_v, hi=hi_v, smooth_ms=smooth_ms, duty=duty, env=env,
                lane=kw.get("lane"), label=lbl,
            )
            return f"Added {shape} LFO ({rate_lbl}) on `{channel}.{param}` @{beat:g}b ({curve_id})", res, True, canon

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

        if v in ("track.insert_bars", "track.shift_bars", "track.shift_time"):
            if len(args) < 1:
                raise ValueError("Usage: track.shift_time <track_id> beats=<float> [at_beat=0] | track.insert_bars <track_id> <delta_bars> [at_bar=1]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived/immutable — thaw it first")
            if "beats" in kw or v == "track.shift_time":
                delta_beats = float(kw.get("beats", args[1] if len(args) >= 2 else "4"))
                at_beat = float(kw.get("at_beat", "0"))
                new_tp = shift_track_payload_beats(tr.payload_copy(), at_beat=at_beat, delta_beats=delta_beats)
                res = c.update_node(tid, {"payload": new_tp})
                verb_txt = f"Inserted +{delta_beats:g}b" if delta_beats > 0 else f"Pulled {delta_beats:g}b"
                return (
                    f"{verb_txt} @ beat {at_beat:g} (len {new_tp['length_bars']}B)",
                    res,
                    True,
                    format_command("track.shift_time", tid, beats=delta_beats, at_beat=at_beat),
                )
            if len(args) < 2:
                raise ValueError("Usage: track.insert_bars <track_id> <delta_bars> [at_bar=1]")
            delta_b = int(round(float(args[1])))
            at_bar = int(kw.get("at_bar", "1"))
            new_tp = shift_track_payload_bars(tr.payload_copy(), at_bar=at_bar, delta_bars=delta_b)
            res = c.update_node(tid, {"payload": new_tp})
            verb_txt = f"Inserted +{delta_b} bars" if delta_b > 0 else f"Shifted {delta_b} bars"
            return (
                f"{verb_txt} @ B{at_bar} (len {new_tp['length_bars']}b)",
                res,
                True,
                format_command("track.insert_bars", tid, delta_b, at_bar=at_bar),
            )

        if v == "track.apply_form":
            if len(args) < 2:
                raise ValueError("Usage: track.apply_form <track_id> <form_id|random> [scale=short|medium|epic] [replace=true|false] [seed=1]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived/immutable — thaw it first")
            form_id = str(args[1]).strip().lower()
            scale = str(kw.get("scale") or "medium").strip().lower()
            replace_m = str(kw.get("replace", "true")).strip().lower() not in ("false", "0", "no", "off")
            seed_i = int(kw.get("seed", "1"))
            tp = tr.payload_copy()
            base_ts = str(tp.get("time_sig") or "4/4")
            mcs = list(tp.get("meter_changes") or ())
            bp, new_markers, total_bars = build_form_markers(
                form_id, scale=scale, time_sig=base_ts, meter_changes=mcs, start_bar=1, seed=seed_i
            )
            if replace_m:
                tp["markers"] = new_markers
            else:
                existing_m = list(tp.get("markers") or ())
                existing_beats = {float(Decimal(str(m.get("beat", "0")))) for m in existing_m}
                for nm in new_markers:
                    if float(Decimal(str(nm["beat"]))) not in existing_beats:
                        existing_m.append(nm)
                existing_m.sort(key=lambda m: float(Decimal(str(m.get("beat", "0")))))
                tp["markers"] = existing_m
            cur_bars = max(1, int(round(float(Decimal(str(tp.get("length_bars", "8")))))))
            if total_bars > cur_bars:
                tp["length_bars"] = total_bars
            res = c.update_node(tid, {"payload": tp})
            canon = format_command("track.apply_form", tid, bp.id, scale=scale, replace=str(replace_m).lower())
            return (
                f"⊞ Applied form `{bp.name}` ({bp.formula}, {len(new_markers)} markers, {total_bars}b)",
                {**res, "form_id": bp.id, "form_name": bp.name, "markers_added": len(new_markers), "total_bars": total_bars},
                True,
                canon,
            )

        if v == "track.analyze_form":
            if len(args) < 1:
                raise ValueError("Usage: track.analyze_form <track_id>")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            rep = analyze_track_form(g, tr)
            return rep.summary, rep.to_dict(), False, format_command("track.analyze_form", tid)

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
            old_ts = str(tp.get("time_sig") or "4/4")
            old_mcs = [dict(m) for m in (tp.get("meter_changes") or [])]
            if bar_no == 1:
                if ts == "4/4":
                    tp.pop("time_sig", None)
                else:
                    tp["time_sig"] = ts
            else:
                mcs = [dict(m) for m in old_mcs if int(m.get("bar", 0)) != bar_no]
                mcs.append({"bar": bar_no, "time_sig": ts})
                mcs.sort(key=lambda m: int(m["bar"]))
                tp["meter_changes"] = mcs
            if tp.get("markers"):
                from core.kinds import remap_markers_for_meter_change

                tp["markers"] = remap_markers_for_meter_change(
                    tp["markers"],
                    old_ts,
                    old_mcs,
                    str(tp.get("time_sig") or "4/4"),
                    tp.get("meter_changes") or (),
                )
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
            old_ts = str(tp.get("time_sig") or "4/4")
            before = list(tp.get("meter_changes") or [])
            after = [dict(m) for m in before if int(m.get("bar", 0)) != bar_no]
            if len(after) == len(before):
                raise LookupError(f"No meter change at bar {bar_no} on track `{tid}`")
            if after:
                tp["meter_changes"] = after
            else:
                tp.pop("meter_changes", None)
            if tp.get("markers"):
                from core.kinds import remap_markers_for_meter_change

                tp["markers"] = remap_markers_for_meter_change(
                    tp["markers"],
                    old_ts,
                    before,
                    old_ts,
                    after,
                )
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
        return self._dispatch_mixer_fx(cmd, v, args, kw, c, g)
