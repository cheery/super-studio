"""CommandBus handlers for mixer.*, fx.*, wasm_fx.import, and export.* (`WRK-107`)."""
from __future__ import annotations

import copy

from .shared import *  # noqa: F401,F403


class CmdMixerFxMixin:
    def _dispatch_mixer_fx(self, cmd: ParsedCommand, v: str, args: tuple[str, ...], kw: dict[str, str], c: StudioApp, g: Any) -> tuple[str, dict[str, Any], bool, str] | None:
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
