"""CommandBus handlers for voice.*, take.set_voice, wasm.import, and score.* (`WRK-107`)."""
from __future__ import annotations

import random

from .shared import *  # noqa: F401,F403


class CmdVoiceScoreMixin:
    def _dispatch_voice_score(self, cmd: ParsedCommand, v: str, args: tuple[str, ...], kw: dict[str, str], c: StudioApp, g: Any) -> tuple[str, dict[str, Any], bool, str] | None:
        if v == "voice.create":
            name = kw.get("name") or (args[0] if args else f"Voice {len(g.nodes(kind='voice')) + 1}")
            role = kw.get("role", "vocal").strip().lower()
            if role not in ("vocal", "instrument"):
                raise ValueError(f"Voice role must be 'vocal' or 'instrument', got `{role}`")
            engine_id = kw.get("engine", "finnish_svs" if role == "vocal" else "stem_synth").strip()
            wasm_default_ref = ""
            if engine_id == "wasm_synth":
                raw_cart = (kw.get("cartridge") or kw.get("cartridge_id") or kw.get("model") or kw.get("model_ref") or "").strip()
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
            model_ref = (kw.get("model") or kw.get("model_ref") or kw.get("cartridge") or kw.get("cartridge_id") or default_model).strip()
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

        if v == "voice.random":
            import random as _rnd
            from engine.cartridge_library import scan_cartridge_index

            create_new = _as_bool(kw.get("create"), False) or (len(args) == 0)
            family_filter = str(kw.get("family") or "").strip().lower()
            raw_seed = kw.get("seed")
            rng = _rnd.Random(int(raw_seed)) if raw_seed is not None and str(raw_seed).strip() != "" else _rnd.Random()

            carts = list(discover_cartridges())
            if family_filter:
                fam_ids = {
                    e.id
                    for e in scan_cartridge_index("synth")
                    if str(e.family or "").strip().lower() == family_filter
                }
                carts = [ct for ct in carts if ct.id in fam_ids]
            if not carts:
                raise ValueError(
                    f"No installed WASM synth cartridges found"
                    + (f" for family `{family_filter}`" if family_filter else "")
                )

            target_voice = None
            cur_ref = ""
            if not create_new:
                vid = self._resolve_node_ref(args[0])
                target_voice = g.get(vid)
                if target_voice.kind != "voice":
                    raise TypeError(f"Expected `voice` node, got `{target_voice.kind}` ({vid})")
                if not target_voice.is_editable:
                    raise ValueError(f"Voice `{vid}` is derived/immutable; thaw or use `create=true`")
                cur_ref = str(target_voice.payload.get("model_ref") or "").strip()

            pool = [
                ct
                for ct in carts
                if not cur_ref or (ct.id != cur_ref and str(ct.cartridge_dir) != cur_ref)
            ] or carts
            picked = rng.choice(pool)
            preset_id = ""
            preset_label = ""
            dp_new: dict[str, Any] = {"cartridge_id": picked.id}
            if picked.presets:
                pr = rng.choice(list(picked.presets))
                preset_id = str(pr.id)
                preset_label = str(pr.label or pr.id)
                dp_new.update(dict(pr.knobs))
                dp_new["preset"] = preset_id

            short_cart = picked.name
            if short_cart.lower().startswith("gestate "):
                short_cart = short_cart[8:].strip()
            if "(" in short_cart and len(short_cart) > 28:
                short_cart = short_cart.split("(", 1)[0].strip()
            pretty_name = f"{short_cart} · {preset_label}" if preset_label else short_cart

            if target_voice is not None:
                vp = target_voice.payload_copy()
                old_dp = dict(vp.get("default_params") or {})
                if "tuning" in old_dp:
                    dp_new["tuning"] = old_dp["tuning"]
                vp["engine_id"] = "wasm_synth"
                vp["role"] = "instrument"
                vp["model_ref"] = picked.id
                vp["default_params"] = dp_new
                res = c.update_node(target_voice.id, {"payload": vp})
                canon = format_command(
                    "voice.random",
                    target_voice.id,
                    family=family_filter or None,
                    seed=raw_seed if raw_seed is not None else None,
                )
                return (
                    f"Random instrument -> {pretty_name}",
                    {
                        **res,
                        "cartridge_id": picked.id,
                        "cartridge_name": picked.name,
                        "preset_id": preset_id,
                        "preset_label": preset_label,
                    },
                    True,
                    canon,
                )

            # Create a brand-new random WASM instrument voice
            existing_names = {str(n.name or "") for n in g.nodes(kind="voice")}
            vname = pretty_name
            suffix = 2
            while vname in existing_names:
                vname = f"{pretty_name} {suffix}"
                suffix += 1
            cap_res = c.create_node({
                "kind": "text",
                "name": "",
                "label": f"{vname} Caption",
                "payload": {"value": "", "language": "en", "role": "caption"},
            })
            cap_id = str(cap_res["node"]["id"])
            res = c.create_node({
                "kind": "voice",
                "name": vname,
                "label": vname,
                "payload": {
                    "name": vname,
                    "role": "instrument",
                    "caption": "",
                    "caption_node_id": cap_id,
                    "engine_id": "wasm_synth",
                    "model_ref": picked.id,
                    "reference_audio_path": "",
                    "default_params": dp_new,
                },
            })
            created_id = str(res["node"]["id"])
            self._call_hook("on_node_selected", created_id)
            canon = format_command(
                "voice.random",
                create="true",
                family=family_filter or None,
                seed=raw_seed if raw_seed is not None else None,
            )
            return (
                f"Created random instrument {vname} ({created_id})",
                {
                    **res,
                    "cartridge_id": picked.id,
                    "cartridge_name": picked.name,
                    "preset_id": preset_id,
                    "preset_label": preset_label,
                },
                True,
                canon,
            )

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
                new_m = kw["model"].strip()
                if vp.get("model_ref") != new_m and str(vp.get("engine_id") or "") == "wasm_synth":
                    dp["cartridge_id"] = new_m
                    dp.pop("wasm_sha256", None)
                vp["model_ref"] = new_m
            if "instrument" in kw:
                dp["instrument"] = resolve_stem_instrument(kw["instrument"].strip())
            if "gesture_style" in kw:
                dp["gesture_style"] = kw["gesture_style"].strip().lower()
            if "intensity" in kw:
                dp["intensity"] = max(0.0, min(1.0, round(float(kw["intensity"]), 3)))
            if "expression" in kw:
                dp["expression_strength"] = max(0.0, min(2.0, round(float(kw["expression"]), 3)))
            if "polyphony" in kw:
                from engine.wasm_cartridge import normalize_polyphony_setting

                norm_poly = normalize_polyphony_setting(kw["polyphony"])
                if norm_poly is None:
                    dp.pop("polyphony", None)
                else:
                    dp["polyphony"] = norm_poly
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
            if kw.get("randomize_knobs", "").strip().lower() in ("1", "true", "yes"):
                cart_id = str(vp.get("model_ref") or dp.get("cartridge_id") or "").strip()
                cart_obj = resolve_cartridge(cart_id)
                if not cart_obj.knobs:
                    raise ValueError(f"Cartridge `{cart_obj.id}` declares no user knobs to randomize")
                seed_raw = str(kw.get("seed", "")).strip()
                rng = random.Random(int(seed_raw)) if seed_raw else random.Random()
                knobs_d = dict(dp.get("knobs") or {})
                for kdef in cart_obj.knobs:
                    lo = float(kdef.min_val)
                    hi = float(kdef.max_val)
                    step = float(getattr(kdef, "step", 0.01) or 0.01)
                    raw = rng.uniform(lo, hi)
                    if step > 0.0:
                        raw = lo + round((raw - lo) / step) * step
                    val = max(lo, min(hi, round(raw, 4)))
                    knobs_d[kdef.id] = val
                    knob_updates[kdef.id] = val
                dp["knobs"] = knobs_d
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
                "polyphony": (dp.get("polyphony", "native") if "polyphony" in kw else None),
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
