"""Track Instrument Recipe & Revolver Mixer Routing CommandBus Verbs (`SPEC-075` / `WRK-077`).

Verbs:
  - `track.add_instrument <track_id> [board=<bid>] [voice=<vid>] [recipe=<id>] [name=<str>] [channel=<key>] [room_send=true|false] [delay_send=true|false] [reuse_channel=true|false]`
  - `track.route_lane <track_id> lane_id=<lid> [channel=<key>] [board=<bid>] [create_channel=true|false] [recipe=<id>] [voice=<vid>] [update_clips=true|false]`
  - `recipe.list`
  - `recipe.save <track_id> lane_id=<lid> name=<str> [board=<bid>] [voice=<vid>]`
  - `recipe.delete <recipe_id>`
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from typing import Any

from core.graph import ImmutableNodeError
from core.track_harmony import find_chord_lane, is_chord_lane
from core.instrument_recipes import (
    INSTRUMENT_RECIPE_BY_ID,
    ROUTING_RECIPE_BY_ID,
    ROUTING_RECIPES,
    InstrumentRecipe,
    RoutingRecipe,
    allocate_unique_channel_key,
    delete_user_recipe,
    find_board_send_targets,
    infer_routing_recipe_for_voice,
    list_all_instrument_recipes,
    resolve_recipe,
    save_user_recipe,
    slugify_channel_key,
)

from .shared import *  # noqa: F401,F403


def _resolve_target_board(bus: Any, g: Any, board_ref: str) -> Any | None:
    if board_ref:
        bid = bus._resolve_node_ref(board_ref)
        bd = g.get(bid)
        if bd.kind != "mix_board":
            raise TypeError(f"Expected `mix_board` node, got `{bd.kind}` ({bid})")
        if not bd.is_editable:
            raise ImmutableNodeError(f"Mix board `{bid}` is derived/immutable — thaw it first")
        return bd
    tagged = g.get_tag_node("project.master")
    if tagged is not None and tagged.kind == "mix_board" and tagged.is_editable:
        return tagged
    for bd in g.nodes(kind="mix_board"):
        if bd.is_editable:
            return bd
    return None


def _board_channel_map(g: Any, board: Any | None) -> dict[str, Any]:
    """Return `{channel_key_lower: mix_channel_node}` for channels on `board`."""
    out: dict[str, Any] = {}
    if board is None:
        return out
    for raw_cid in board.payload.get("channel_ids") or ():
        cid = str(raw_cid)
        if cid in g and g.get(cid).kind == "mix_channel":
            cn = g.get(cid)
            ck = str(cn.payload.get("channel_key") or "").strip().lower()
            if ck and ck not in out:
                out[ck] = cn
    return out


def _apply_channel_tuning_and_sends(
    g: Any,
    board: Any,
    ch_node: Any,
    *,
    gain_db: float,
    pan: float,
    fx_modules: list[dict[str, Any]] | None,
    fx_preset: str,
    room_send_db: float | None,
    delay_send_db: float | None,
) -> None:
    """Configure gain, pan, custom FX modules, and automatic Room/Delay sends on a newly created `mix_channel`."""
    gid = str(ch_node.payload.get("gain_node_id") or "")
    if gid in g and abs(float(gain_db)) > 1e-6:
        gp = g.get(gid).payload_copy()
        gp["value"] = Decimal(str(round(float(gain_db), 2)))
        g.update_node(gid, gp)

    pid = str(ch_node.payload.get("pan_node_id") or "")
    if pid in g and abs(float(pan)) > 1e-6:
        pp = g.get(pid).payload_copy()
        pp["value"] = Decimal(str(round(max(-1.0, min(1.0, float(pan))), 3)))
        g.update_node(pid, pp)

    fid = str(ch_node.payload.get("fx_chain_node_id") or "")
    if fid in g and fx_modules is not None:
        g.update_node(fid, {"modules": [deepcopy(m) for m in fx_modules], "preset": fx_preset})

    targets = find_board_send_targets(g, board.id)
    new_sends: list[dict[str, Any]] = []
    for bus_kind, level_db in (("room", room_send_db), ("delay", delay_send_db)):
        tgt_cid = targets.get(bus_kind)
        if level_db is None or not tgt_cid or tgt_cid == ch_node.id:
            continue
        lvl_node = g.create_node(
            "decimal",
            {"value": Decimal(str(round(float(level_db), 2))), "unit": "dB"},
            name="",
        )
        new_sends.append(
            {
                "target_channel_id": tgt_cid,
                "level_node_id": lvl_node.id,
                "pre_fader": False,
            }
        )
    if new_sends:
        cp = g.get(ch_node.id).payload_copy()
        cp["sends"] = [*list(cp.get("sends") or ()), *new_sends]
        g.update_node(ch_node.id, cp)


def _next_lane_id(lanes: list[dict[str, Any]], ch_key: str) -> str:
    used = {str(ln.get("lane_id") or "") for ln in lanes}
    cand = f"lane_{slugify_channel_key(ch_key, fallback='inst')}"
    if cand not in used:
        return cand
    n = 2
    while f"{cand}_{n}" in used:
        n += 1
    return f"{cand}_{n}"


class CmdTrackRecipesMixin:
    def _dispatch_track_recipes(
        self,
        cmd: ParsedCommand,
        v: str,
        args: tuple[str, ...],
        kw: dict[str, str],
        c: StudioApp,
        g: Any,
    ) -> tuple[str, dict[str, Any], bool, str] | None:
        if v == "track.add_instrument":
            if len(args) < 1:
                raise ValueError(
                    "Usage: track.add_instrument <track_id> [board=<bid>] [voice=<vid>] [recipe=<id>] [name=<str>] [channel=<key>] [room_send=true|false] [delay_send=true|false] [reuse_channel=true|false]"
                )
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Track `{tid}` is derived/immutable — thaw it first")

            board = _resolve_target_board(self, g, str(kw.get("board") or "").strip())
            recipe_arg = str(kw.get("recipe") or "auto").strip()
            resolved = resolve_recipe(recipe_arg)
            if resolved is None:
                raise ValueError(f"Unknown recipe `{recipe_arg}`")
            rec_kind, rec_obj = resolved

            # Resolve Voice input for Revolver Voice mode
            explicit_vid = str(kw.get("voice") or "").strip()
            voice_node: Any | None = None
            if explicit_vid:
                vid_res = self._resolve_node_ref(explicit_vid)
                vn = g.get(vid_res)
                if vn.kind != "voice":
                    raise TypeError(f"Expected `voice` node, got `{vn.kind}` ({vid_res})")
                voice_node = vn
            elif rec_kind == "routing":
                voices = list(g.nodes(kind="voice"))
                if voices:
                    voice_node = voices[0]

            custom_name = str(kw.get("name") or "").strip()
            custom_ch_raw = str(kw.get("channel") or "").strip()
            reuse_ch = _as_bool(kw.get("reuse_channel"), False)

            # Determine effective routing parameters
            voice_spec_to_create: dict[str, Any] | None = None
            fx_modules_override: list[dict[str, Any]] | None = None
            if rec_kind == "instrument":
                assert isinstance(rec_obj, InstrumentRecipe)
                if rec_obj.voice_spec is not None and not explicit_vid:
                    voice_spec_to_create = deepcopy(rec_obj.voice_spec)
                display_name = custom_name or (voice_node.name if voice_node is not None else rec_obj.name) or rec_obj.name
                ch_base = custom_ch_raw or rec_obj.channel_key_base or display_name
                fx_preset = rec_obj.fx_preset
                if rec_obj.fx_modules:
                    fx_modules_override = [deepcopy(m) for m in rec_obj.fx_modules]
                gain_db = rec_obj.gain_db
                pan = rec_obj.pan
                room_send_db = rec_obj.room_send_db
                delay_send_db = rec_obj.delay_send_db
                eff_recipe_id = rec_obj.id
            else:
                assert isinstance(rec_obj, RoutingRecipe)
                eff_rr = infer_routing_recipe_for_voice(voice_node) if rec_obj.id == "auto" else rec_obj
                display_name = custom_name or (voice_node.name if voice_node is not None else "") or f"Instrument {len(tr.payload.get('lanes') or []) + 1}"
                ch_base = custom_ch_raw or display_name
                fx_preset = eff_rr.fx_preset
                gain_db = eff_rr.gain_db
                pan = eff_rr.pan
                room_send_db = eff_rr.room_send_db
                delay_send_db = eff_rr.delay_send_db
                eff_recipe_id = eff_rr.id

            if "room_send" in kw:
                if _as_bool(kw.get("room_send"), False):
                    if room_send_db is None:
                        room_send_db = -16.0
                else:
                    room_send_db = None
            if "delay_send" in kw:
                if _as_bool(kw.get("delay_send"), False):
                    if delay_send_db is None:
                        delay_send_db = -18.0
                else:
                    delay_send_db = None

            # Atomic 1-step Undo across Voice + MixChannel + FX/Sends + Track Lane!
            snap_nodes = dict(g._nodes)
            snap_tags = dict(g._tags)
            snap_ctr = int(g._counter)
            undo_before = len(g._undo_stack)
            prev_susp = bool(getattr(c, "_suspend_save", False))
            c._suspend_save = True
            created_voice = False
            created_channel = False
            ch_id = ""
            try:
                # 1. Create Voice if full-stack recipe requested one
                if voice_spec_to_create is not None:
                    v_payload = {
                        "name": display_name,
                        "role": str(voice_spec_to_create.get("role") or "instrument"),
                        "engine_id": str(voice_spec_to_create.get("engine_id") or "stem_synth"),
                        "model_ref": str(voice_spec_to_create.get("model_ref") or ""),
                        "default_params": deepcopy(voice_spec_to_create.get("default_params") or {}),
                    }
                    if voice_spec_to_create.get("reference_audio_path"):
                        v_payload["reference_audio_path"] = str(voice_spec_to_create["reference_audio_path"])
                    v_res = c.create_node({"kind": "voice", "name": display_name, "label": display_name, "payload": v_payload})
                    voice_node = g.get(str(v_res["node"]["id"]))
                    created_voice = True

                # 2. Allocate or reuse Mixer Channel on target board
                board_ch_map = _board_channel_map(g, board)
                if custom_ch_raw:
                    ch_key_req = slugify_channel_key(custom_ch_raw, fallback="inst")
                    if reuse_ch and ch_key_req in board_ch_map:
                        ch_key = ch_key_req
                        ch_id = board_ch_map[ch_key].id
                    else:
                        ch_key = allocate_unique_channel_key(ch_key_req, board_ch_map.keys())
                else:
                    ch_key_slug = slugify_channel_key(ch_base, fallback="inst")
                    if reuse_ch and ch_key_slug in board_ch_map:
                        ch_key = ch_key_slug
                        ch_id = board_ch_map[ch_key].id
                    else:
                        ch_key = allocate_unique_channel_key(ch_key_slug, board_ch_map.keys())

                if not ch_id and board is not None:
                    ch_res = c.command_create_channel(
                        {
                            "board_id": board.id,
                            "name": display_name,
                            "channel_key": ch_key,
                            "preset": fx_preset if fx_modules_override is None else "",
                        }
                    )
                    ch_id = str(ch_res["node"]["id"])
                    created_channel = True
                    _apply_channel_tuning_and_sends(
                        g,
                        board,
                        g.get(ch_id),
                        gain_db=gain_db,
                        pan=pan,
                        fx_modules=fx_modules_override,
                        fx_preset=fx_preset,
                        room_send_db=room_send_db,
                        delay_send_db=delay_send_db,
                    )

                # 3. Append Track Lane wired to channel + voice
                tp = g.get(tid).payload_copy()
                lanes = [dict(ln) for ln in (tp.get("lanes") or [])]
                lid = _next_lane_id(lanes, ch_key)
                new_lane: dict[str, Any] = {
                    "lane_id": lid,
                    "label": display_name,
                    "default_channel": ch_key,
                }
                if voice_node is not None:
                    new_lane["default_voice_id"] = voice_node.id
                lanes.append(new_lane)
                tp["lanes"] = lanes
                tr_res = c.update_node(tid, {"payload": tp})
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

            self._call_hook("on_graph_changed")
            data = {
                "track_id": tid,
                "board_id": board.id if board is not None else "",
                "lane_id": lid,
                "channel_id": ch_id,
                "channel_key": ch_key,
                "voice_id": voice_node.id if voice_node is not None else "",
                "recipe_id": eff_recipe_id,
                "created_voice": created_voice,
                "created_channel": created_channel,
                **tr_res,
            }
            canon = format_command(
                "track.add_instrument",
                tid,
                board=board.id if board is not None else None,
                voice=voice_node.id if (voice_node is not None and not created_voice) else None,
                recipe=recipe_arg,
                name=display_name,
                channel=ch_key,
                reuse_channel=True if reuse_ch else None,
            )
            ch_msg = f" + ch:{ch_key}" if created_channel else (f" → ch:{ch_key}" if ch_key else "")
            return f"Added {display_name}{ch_msg}", data, True, canon

        if v == "track.route_lane":
            if len(args) < 1 or "lane_id" not in kw:
                raise ValueError(
                    "Usage: track.route_lane <track_id> lane_id=<lid> [channel=<key>] [board=<bid>] [create_channel=true|false] [recipe=<id>] [voice=<vid>] [update_clips=true|false]"
                )
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Track `{tid}` is derived/immutable — thaw it first")

            lid = str(kw["lane_id"]).strip()
            tp0 = tr.payload_copy()
            lanes0 = [dict(ln) for ln in (tp0.get("lanes") or [])]
            target0 = next((ln for ln in lanes0 if str(ln.get("lane_id")) == lid), None)
            if target0 is None:
                raise LookupError(f"Lane `{lid}` not found on track `{tid}`")

            board = _resolve_target_board(self, g, str(kw.get("board") or "").strip())
            create_ch = _as_bool(kw.get("create_channel"), False)
            upd_clips = _as_bool(kw.get("update_clips"), True)
            old_ch = str(target0.get("default_channel") or "").strip()
            lane_lbl = str(target0.get("label") or lid).strip()

            raw_ch = str(kw.get("channel") or "").strip()
            new_ch = slugify_channel_key(raw_ch, fallback="inst") if raw_ch else (old_ch or slugify_channel_key(lane_lbl))

            # Optional default_voice_id update
            voice_node = None
            has_voice_kw = "voice" in kw
            if has_voice_kw and str(kw.get("voice") or "").strip():
                vid_r = self._resolve_node_ref(str(kw["voice"]).strip())
                vn = g.get(vid_r)
                if vn.kind != "voice":
                    raise TypeError(f"Expected `voice` node, got `{vn.kind}` ({vid_r})")
                voice_node = vn
            elif not has_voice_kw and target0.get("default_voice_id") and str(target0["default_voice_id"]) in g:
                cand_v = g.get(str(target0["default_voice_id"]))
                if cand_v.kind == "voice":
                    voice_node = cand_v

            recipe_arg = str(kw.get("recipe") or "auto").strip()
            resolved = resolve_recipe(recipe_arg)
            if resolved is None:
                raise ValueError(f"Unknown recipe `{recipe_arg}`")
            rec_kind, rec_obj = resolved

            snap_nodes = dict(g._nodes)
            snap_tags = dict(g._tags)
            snap_ctr = int(g._counter)
            undo_before = len(g._undo_stack)
            prev_susp = bool(getattr(c, "_suspend_save", False))
            c._suspend_save = True
            created_channel = False
            ch_id = ""
            try:
                board_ch_map = _board_channel_map(g, board)
                if new_ch.lower() in board_ch_map:
                    ch_id = board_ch_map[new_ch.lower()].id
                elif create_ch and board is not None and new_ch.lower() != "master":
                    if rec_kind == "routing":
                        assert isinstance(rec_obj, RoutingRecipe)
                        eff_rr = infer_routing_recipe_for_voice(voice_node) if rec_obj.id == "auto" else rec_obj
                        fx_preset = eff_rr.fx_preset
                        fx_mods = None
                        gain_db, pan = eff_rr.gain_db, eff_rr.pan
                        room_db, delay_db = eff_rr.room_send_db, eff_rr.delay_send_db
                    else:
                        assert isinstance(rec_obj, InstrumentRecipe)
                        fx_preset = rec_obj.fx_preset
                        fx_mods = [deepcopy(m) for m in rec_obj.fx_modules] if rec_obj.fx_modules else None
                        gain_db, pan = rec_obj.gain_db, rec_obj.pan
                        room_db, delay_db = rec_obj.room_send_db, rec_obj.delay_send_db
                    ch_res = c.command_create_channel(
                        {
                            "board_id": board.id,
                            "name": lane_lbl or new_ch,
                            "channel_key": new_ch,
                            "preset": fx_preset if fx_mods is None else "",
                        }
                    )
                    ch_id = str(ch_res["node"]["id"])
                    created_channel = True
                    _apply_channel_tuning_and_sends(
                        g,
                        board,
                        g.get(ch_id),
                        gain_db=gain_db,
                        pan=pan,
                        fx_modules=fx_mods,
                        fx_preset=fx_preset,
                        room_send_db=room_db,
                        delay_send_db=delay_db,
                    )

                tp = g.get(tid).payload_copy()
                lanes = [dict(ln) for ln in (tp.get("lanes") or [])]
                tgt = next(ln for ln in lanes if str(ln.get("lane_id")) == lid)
                tgt["default_channel"] = new_ch
                if has_voice_kw:
                    if voice_node is not None:
                        tgt["default_voice_id"] = voice_node.id
                    else:
                        tgt.pop("default_voice_id", None)
                if upd_clips and new_ch != old_ch:
                    clips = [dict(cl) for cl in (tp.get("clips") or [])]
                    for cl in clips:
                        if str(cl.get("lane_id")) == lid and str(cl.get("channel") or "") == old_ch:
                            cl["channel"] = new_ch
                    tp["clips"] = clips
                tp["lanes"] = lanes
                tr_res = c.update_node(tid, {"payload": tp})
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

            self._call_hook("on_graph_changed")
            data = {
                "track_id": tid,
                "lane_id": lid,
                "channel_key": new_ch,
                "channel_id": ch_id,
                "created_channel": created_channel,
                **tr_res,
            }
            canon = format_command(
                "track.route_lane",
                tid,
                lane_id=lid,
                channel=new_ch,
                board=board.id if board is not None else None,
                create_channel=True if create_ch else None,
            )
            msg = f"Created ch:{new_ch} & routed {lane_lbl}" if created_channel else f"Routed {lane_lbl} → ch:{new_ch}"
            return msg, data, True, canon

        if v == "recipe.list":
            data = {
                "routing_recipes": [r.to_dict() for r in ROUTING_RECIPES],
                "instrument_recipes": [r.to_dict() for r in list_all_instrument_recipes()],
            }
            return (
                f"{len(ROUTING_RECIPES)} routing + {len(data['instrument_recipes'])} instrument recipes",
                data,
                False,
                "recipe.list",
            )

        if v == "recipe.save":
            if len(args) < 1 or "lane_id" not in kw or not str(kw.get("name") or "").strip():
                raise ValueError("Usage: recipe.save <track_id> lane_id=<lid> name=<str> [board=<bid>] [voice=<vid>]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            lid = str(kw["lane_id"]).strip()
            lane_obj = next((ln for ln in (tr.payload.get("lanes") or []) if str(ln.get("lane_id")) == lid), None)
            if lane_obj is None:
                raise LookupError(f"Lane `{lid}` not found on track `{tid}`")

            rec_name = str(kw["name"]).strip()
            ch_key = str(lane_obj.get("default_channel") or "").strip() or slugify_channel_key(rec_name)
            board = _resolve_target_board(self, g, str(kw.get("board") or "").strip())

            # Locate Voice: explicit > lane.default_voice_id > latest clip on lane
            vid = str(kw.get("voice") or "").strip()
            if vid:
                vid = self._resolve_node_ref(vid)
            elif lane_obj.get("default_voice_id"):
                vid = str(lane_obj["default_voice_id"])
            else:
                for cl in reversed(list(tr.payload.get("clips") or [])):
                    if str(cl.get("lane_id") or "") != lid:
                        continue
                    cv = str(cl.get("voice_node_id") or "")
                    if cv and cv in g and g.get(cv).kind == "voice":
                        vid = cv
                        break
                    sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                    if sid in g and g.get(sid).kind == "realization" and hasattr(g.get(sid).origin, "inputs"):
                        inp_v = (g.get(sid).origin.inputs or {}).get("voice")
                        vc = str(inp_v[0] if isinstance(inp_v, tuple) and inp_v else (inp_v or ""))
                        if vc and vc in g and g.get(vc).kind == "voice":
                            vid = vc
                            break

            vspec: dict[str, Any] | None = None
            if vid and vid in g and g.get(vid).kind == "voice":
                vp = g.get(vid).payload_copy()
                vspec = {
                    "role": str(vp.get("role") or "instrument"),
                    "engine_id": str(vp.get("engine_id") or "stem_synth"),
                    "model_ref": str(vp.get("model_ref") or ""),
                    "default_params": deepcopy(vp.get("default_params") or {}),
                }
                if vp.get("reference_audio_path"):
                    vspec["reference_audio_path"] = str(vp["reference_audio_path"])

            gain_db = 0.0
            pan = 0.0
            fx_preset = ""
            fx_mods: list[dict[str, Any]] = []
            room_send_db: float | None = None
            delay_send_db: float | None = None

            ch_map = _board_channel_map(g, board)
            ch_node = ch_map.get(ch_key.lower())
            if ch_node is not None:
                gid = str(ch_node.payload.get("gain_node_id") or "")
                if gid in g:
                    gain_db = float(g.get(gid).payload.get("value", 0))
                pid = str(ch_node.payload.get("pan_node_id") or "")
                if pid in g:
                    pan = float(g.get(pid).payload.get("value", 0))
                fid = str(ch_node.payload.get("fx_chain_node_id") or "")
                if fid in g and g.get(fid).kind == "fx_chain":
                    fxp = g.get(fid).payload_copy()
                    fx_preset = str(fxp.get("preset") or "")
                    fx_mods = [dict(m) for m in (fxp.get("modules") or []) if isinstance(m, dict)]
                targets = find_board_send_targets(g, board.id) if board is not None else {}
                for s in ch_node.payload.get("sends") or ():
                    tgt = str(s.get("target_channel_id") or "")
                    lvl_id = str(s.get("level_node_id") or "")
                    lvl_v = float(g.get(lvl_id).payload.get("value", -16)) if (lvl_id in g) else -16.0
                    if tgt and tgt == targets.get("room"):
                        room_send_db = lvl_v
                    elif tgt and tgt == targets.get("delay"):
                        delay_send_db = lvl_v

            rec_id = f"custom_{slugify_channel_key(rec_name, fallback='recipe')}"
            rec = InstrumentRecipe(
                id=rec_id,
                name=rec_name,
                category="custom",
                channel_key_base=slugify_channel_key(ch_key, fallback="inst"),
                voice_spec=vspec,
                fx_preset=fx_preset,
                fx_modules=tuple(fx_mods),
                gain_db=round(gain_db, 2),
                pan=round(pan, 3),
                room_send_db=round(room_send_db, 2) if room_send_db is not None else None,
                delay_send_db=round(delay_send_db, 2) if delay_send_db is not None else None,
                description=f"Custom recipe saved from lane `{lane_obj.get('label') or lid}`.",
            )
            save_user_recipe(rec)
            canon = format_command("recipe.save", tid, lane_id=lid, name=rec_name, board=board.id if board else None)
            return f"Saved recipe ★ {rec_name} ({rec_id})", {"recipe": rec.to_dict()}, False, canon

        if v == "mixer.set_fx_chain":
            if len(args) < 2:
                raise ValueError("Usage: mixer.set_fx_chain <channel_or_board_id> <fx_chain_id>")
            oid = self._resolve_node_ref(args[0])
            fid = self._resolve_node_ref(args[1])
            owner = g.get(oid)
            if owner.kind not in ("mix_channel", "mix_board"):
                raise TypeError(f"Expected `mix_channel` or `mix_board`, got `{owner.kind}` ({oid})")
            if not owner.is_editable:
                raise ValueError(f"Mixer node `{oid}` is derived/immutable — thaw it first")
            fx_n = g.get(fid)
            if fx_n.kind != "fx_chain":
                raise TypeError(f"Expected `fx_chain`, got `{fx_n.kind}` ({fid})")
            op = owner.payload_copy()
            if op.get("fx_chain_node_id") == fid:
                return f"{owner.name or oid} already uses {fx_n.name or fid}", {"owner_id": oid, "fx_chain_id": fid}, False, format_command("mixer.set_fx_chain", oid, fid)
            op["fx_chain_node_id"] = fid
            res = c.update_node(oid, {"payload": op})
            self._call_hook("on_graph_changed")
            o_lbl = owner.name or owner.payload.get("name") or oid
            f_lbl = fx_n.name or fx_n.label or fid
            return f"Bound {o_lbl} FX -> {f_lbl}", {**res, "owner_id": oid, "fx_chain_id": fid}, True, format_command("mixer.set_fx_chain", oid, fid)

        if v == "mixer.fork_fx_chain":
            if len(args) < 1:
                raise ValueError("Usage: mixer.fork_fx_chain <channel_or_board_id> [name=<str>]")
            oid = self._resolve_node_ref(args[0])
            owner = g.get(oid)
            if owner.kind not in ("mix_channel", "mix_board"):
                raise TypeError(f"Expected `mix_channel` or `mix_board`, got `{owner.kind}` ({oid})")
            if not owner.is_editable:
                raise ValueError(f"Mixer node `{oid}` is derived/immutable — thaw it first")
            cur_fid = str(owner.payload.get("fx_chain_node_id") or "")
            if cur_fid and cur_fid in g and g.get(cur_fid).kind == "fx_chain":
                fx_payload = g.get(cur_fid).payload_copy()
            else:
                fx_payload = {"preset": "custom", "modules": []}
            o_lbl = str(owner.name or owner.payload.get("name") or oid).replace("Mix: ", "").strip()
            new_name = str(kw.get("name") or "").strip() or f"{o_lbl} FX"
            undo_before = len(g._undo_stack)
            r_fx = c.create_node({"kind": "fx_chain", "name": new_name, "label": new_name, "payload": fx_payload})
            new_fid = str(r_fx["node"]["id"])
            op = owner.payload_copy()
            op["fx_chain_node_id"] = new_fid
            c.update_node(oid, {"payload": op})
            while len(g._undo_stack) > undo_before + 1:
                g._undo_stack.pop()
            self._call_hook("on_graph_changed")
            canon = format_command("mixer.fork_fx_chain", oid, name=new_name)
            return f"Forked private FX chain `{new_name}` ({new_fid}) for {o_lbl}", {"owner_id": oid, "fx_chain_id": new_fid, "node": r_fx["node"]}, True, canon

        if v == "mixer.create_board":
            name = str(kw.get("name") or (args[0] if args else "") or "Master Mix").strip() or "Master Mix"
            existing_names = {str(b.name or b.payload.get("name") or "") for b in g.nodes(kind="mix_board")}
            if name in existing_names:
                idx = 2
                while f"{name} {idx}" in existing_names:
                    idx += 1
                name = f"{name} {idx}"
            undo_before = len(g._undo_stack)
            r_gain = c.create_node(
                {"kind": "decimal", "name": f"{name} Gain", "payload": {"name": f"{name} Gain", "value": "0", "unit": "dB", "min_val": "-48", "max_val": "12"}}
            )
            r_lufs = c.create_node(
                {"kind": "decimal", "name": f"{name} Target LUFS", "payload": {"name": f"{name} Target LUFS", "value": "-14", "unit": "LUFS", "min_val": "-30", "max_val": "-6"}}
            )
            r_fx = c.create_node(
                {
                    "kind": "fx_chain",
                    "name": f"{name} FX",
                    "payload": {
                        "preset": "master",
                        "modules": [
                            {"type": "hpf", "enabled": True, "freq_hz": 28.0},
                            {"type": "comp", "enabled": True, "threshold_db": -12.0, "ratio": 2.0, "attack_ms": 20.0, "release_ms": 180.0},
                            {"type": "limiter", "enabled": True, "ceiling_db": -1.0},
                        ],
                    },
                }
            )
            ch_ids = [ch.id for ch in g.nodes(kind="mix_channel")]
            r_bd = c.create_node(
                {
                    "kind": "mix_board",
                    "name": name,
                    "label": name,
                    "payload": {
                        "name": name,
                        "channel_ids": ch_ids,
                        "gain_db": "0",
                        "pan": "0",
                        "mute": False,
                        "solo": False,
                        "target_lufs": "-14",
                        "sends": [],
                        "gain_node_id": str(r_gain["node"]["id"]),
                        "target_lufs_node_id": str(r_lufs["node"]["id"]),
                        "fx_chain_node_id": str(r_fx["node"]["id"]),
                    },
                }
            )
            while len(g._undo_stack) > undo_before + 1:
                g._undo_stack.pop()
            self._call_hook("on_graph_changed")
            bid = str(r_bd["node"]["id"])
            canon = format_command("mixer.create_board", name=name)
            return f"Created mix board `{name}` ({bid})", {"board_id": bid, "node": r_bd["node"]}, True, canon

        if v == "track.add_chord_lane":
            if len(args) < 1:
                raise ValueError("Usage: track.add_chord_lane <track_id> [audition=true|false] [collapsed=true|false]")
            tid = self._resolve_node_ref(args[0])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Track `{tid}` is derived/immutable — thaw it first")
            tp = tr.payload_copy()
            lanes = [dict(ln) for ln in (tp.get("lanes") or [])]
            existing = next((ln for ln in lanes if is_chord_lane(ln)), None)
            aud_on = _as_bool(kw.get("audition"), True) if "audition" in kw else (
                bool(existing.get("audition", False)) if existing is not None else True
            )
            col_on = _as_bool(kw.get("collapsed"), False) if "collapsed" in kw else (
                bool(existing.get("collapsed", False)) if existing is not None else False
            )
            created = existing is None
            if existing is None:
                entry: dict[str, Any] = {
                    "lane_id": "lane_chords",
                    "label": "Chords",
                    "default_channel": "chords",
                    "role": "chords",
                }
                if aud_on:
                    entry["audition"] = True
                if col_on:
                    entry["collapsed"] = True
                lanes.insert(0, entry)
                lid = "lane_chords"
            else:
                existing["role"] = "chords"
                if aud_on:
                    existing["audition"] = True
                else:
                    existing.pop("audition", None)
                if col_on:
                    existing["collapsed"] = True
                else:
                    existing.pop("collapsed", None)
                lid = str(existing.get("lane_id") or "lane_chords")
            tp["lanes"] = lanes
            res = c.update_node(tid, {"payload": tp})
            canon = format_command("track.add_chord_lane", tid, audition=aud_on, collapsed=col_on)
            msg = f"Pinned ♫ Chords lane on {tr.name or tid}" if created else f"Updated ♫ Chords lane on {tr.name or tid}"
            return msg, {"lane_id": lid, "created": created, "audition": aud_on, "collapsed": col_on, **res}, True, canon

        if v == "view.track_harmony":
            src_arg = str(kw.get("source") or "").strip() or None
            lock_arg = kw.get("lock")
            st = self._call_hook("view_track_harmony", source=src_arg, lock=lock_arg)
            if not isinstance(st, dict):
                st = {"source": src_arg or "auto", "lock": bool(_as_bool(lock_arg, False))}
            canon_kw: dict[str, Any] = {}
            if src_arg is not None:
                canon_kw["source"] = st.get("source", src_arg)
            if lock_arg is not None:
                canon_kw["lock"] = bool(st.get("lock", False))
            return (
                f"Track Harmony: src={st.get('source', 'auto')} lock={'ON' if st.get('lock') else 'OFF'}",
                st,
                False,
                format_command("view.track_harmony", **canon_kw),
            )

        if v == "recipe.delete":
            if len(args) < 1:
                raise ValueError("Usage: recipe.delete <recipe_id>")
            rid = args[0].strip()
            if rid in ROUTING_RECIPE_BY_ID or rid in INSTRUMENT_RECIPE_BY_ID:
                raise ValueError(f"Cannot delete built-in recipe `{rid}`")
            if not delete_user_recipe(rid):
                raise LookupError(f"Custom recipe `{rid}` not found")
            return f"Deleted custom recipe `{rid}`", {"recipe_id": rid}, False, format_command("recipe.delete", rid)

        return None
