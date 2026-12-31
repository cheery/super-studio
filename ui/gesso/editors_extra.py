"""Kind editors for Voice, Realization (Take), Value (Decimal/Text/FX), and Curve Automation nodes."""
from __future__ import annotations

from core.tuning import (
    TUNING_PRESET_CHOICES,
    TuningTable,
    midi_to_note_name,
    resolve_effective_tuning_spec,
    tuning_from_spec,
)
from .shared import *  # noqa: F401,F403


class GessoExtraEditorsMixin:
    def _active_tuning_table(self, voice: Node | None = None) -> TuningTable | None:
        v = voice if voice is not None else self._active_voice()
        spec, _ = resolve_effective_tuning_spec(self.controller.graph, v.payload if v is not None else None)
        return tuning_from_spec(spec) if spec else None

    def _effective_voice_payload_with_tuning(self, voice: Node | None) -> dict[str, Any] | None:
        if voice is None:
            return None
        vp = dict(voice.payload)
        spec, _ = resolve_effective_tuning_spec(self.controller.graph, vp)
        if spec is not None:
            dp = dict(vp.get("default_params") or {})
            dp["tuning"] = spec
            vp["default_params"] = dp
        return vp

    def _prepare_wasm_preview_params(
        self, voice: Node, knob_curves: Mapping[str, Any] | None
    ) -> tuple[dict[str, Any], str]:
        dp = dict(voice.payload.get("default_params") or {})
        dp["skip_eval"] = True
        if knob_curves:
            dp["knob_curves"] = knob_curves
        spec, _ = resolve_effective_tuning_spec(self.controller.graph, voice.payload)
        t_sig = "12tet"
        if spec is not None:
            dp["tuning"] = spec
            tbl = tuning_from_spec(spec)
            if tbl is not None:
                t_sig = tbl.signature()
        return dp, t_sig

    def _render_voice_editor(self, ctx: Any, vw: float, vh: float, voice: Node) -> None:
        """Kind Editor for `voice` nodes (`SPEC-016` §2): Engine, Model, Caption, Timbre Ref (`file_drop`), & Test Render."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        phrase = self._active_phrase()

        # Toolbar
        cx, cw = self._content_bounds(vw)
        sc.rounded_rect(
            cx, 84, cw, 34, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        v_opts = [
            (v.id, (_display_name(v)[:18] + "…") if len(_display_name(v)) > 19 else _display_name(v))
            for v in self._voices()
        ]
        compact_vbar = (vw - 298.0) - (cx + 6.0) < 596.0
        v_sel_w = 132.0 if compact_vbar else 174.0
        v_ren_w = 96.0 if compact_vbar else 130.0
        new_v_w = 56.0 if compact_vbar else 70.0
        rnd_v_w = 60.0 if compact_vbar else 70.0
        des_v_w = 68.0 if compact_vbar else 92.0
        vx = cx + 6.0
        v_sel_r = (vx, 87.0, v_sel_w, 28.0)
        nb.dropdown("voice_ed_sel", "Voice", v_opts, value=voice.id, rect=v_sel_r)
        sc.hit_region(f"node:{voice.id}", *v_sel_r, capture_drag=False)
        vx += v_sel_w + 5.0

        v_ren_r = (vx, 87.0, v_ren_w, 28.0)
        nb.text_input("voice_ed_rename", "", value=_display_name(voice), placeholder="Rename voice...", rect=v_ren_r)
        vx += v_ren_w + 5.0

        nb.button("btn_new_voice", "+ Voi" if compact_vbar else "+ Voice", accent=C.from_hex(0x38BDF8), rect=(vx, 87.0, new_v_w, 28.0))
        vx += new_v_w + 5.0
        nb.button("btn_new_random_voice", "✦ Rnd" if compact_vbar else "✦ +Rnd", accent=C.from_hex(0xD97706), rect=(vx, 87.0, rnd_v_w, 28.0))
        vx += rnd_v_w + 5.0
        nb.button(
            "btn_open_voice_designer",
            "◉ Des" if compact_vbar else "◉ Designer",
            accent=C.from_hex(0x7C3AED if self.show_voice_designer else 0xA855F7),
            rect=(vx, 87.0, des_v_w, 28.0),
        )

        # Right side: Test Guide & Test Render against chambered Phrase + Seed
        seed_node = self._ensure_seed_node()
        seed_derived = seed_node.is_derived
        seed_box = (vw - 292.0, 86.0, 74.0, 30.0)
        sc.rounded_rect(
            *seed_box, corner_radius=5,
            fill=C.from_hex(0x1E1B12 if seed_derived else 0x0F172A),
            border_width=1.0, border_color=C.from_hex(0xF59E0B if seed_derived else 0x334155),
        )
        sc.text(vw - 288.0, 95.0, "ƒ#" if seed_derived else "#", font_size=10.0, mono=True, color=C.from_hex(0xFBBF24 if seed_derived else 0x94A3B8))
        seed_r = (vw - 268.0, 87.0, 48.0, 28.0)
        nb.text_input("seed_input", "", value=str(self.seed_value), rect=seed_r)
        sc.hit_region(f"node:{seed_node.id}", *seed_box, capture_drag=False, cursor="pointer")

        q_cnt = self.render_queue_count()
        guide_lbl = "⚡ WASM" if self._active_wasm_voice() is not None else "⚡ Guide"
        for wid, lbl, acc, rect in [
            ("btn_roll_seed", "Rnd", 0x64748B, (vw - 212.0, 87.0, 38.0, 28.0)),
            ("btn_preview_guide", guide_lbl, 0x10B981 if guide_lbl == "⚡ WASM" else 0x22C55E, (vw - 168.0, 87.0, 74.0, 28.0)),
            (
                "btn_render_voice",
                f"✦ +Q ({q_cnt})" if q_cnt > 0 else "✦ Render",
                0x7C3AED if q_cnt > 0 else 0xA855F7,
                (vw - 88.0, 87.0, 76.0, 28.0),
            ),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        # Left Panel: Voice Profile, Engine, Model & Zero-Shot Reference Audio Drop Zone
        lx = cx
        ly = 124.0
        lw = max(400.0, (cw - 12.0) * 0.58)
        lh = max(280.0, vh - ly - 48.0)
        sc.rounded_rect(
            lx, ly, lw, lh, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        sc.text(lx + 14, ly + 12, f"Voice & Instrument Profile · {voice.id}", font_size=13.0, bold=True, color=C.from_hex(0xF8FAFC))
        stale_v_takes = [
            nid
            for nid in self.controller.graph.downstream(voice.id, recursive=False)
            if nid in self.controller.graph
            and self.controller.graph.is_stale(nid)
            and self.controller.graph.get(nid).kind == "realization"
            and str(getattr(self.controller.graph.get(nid).origin, "command", "")).startswith("audio.render.")
            and str(getattr(self.controller.graph.get(nid).origin, "command", "")) != "audio.render.guide_synth"
        ]
        if stale_v_takes:
            nb.button(
                "btn_voice_refresh_takes",
                f"↻ Sync {len(stale_v_takes)} Take{'s' if len(stale_v_takes) != 1 else ''}",
                accent=C.from_hex(0xD97706),
                rect=(lx + lw - 142.0, ly + 7.0, 128.0, 24.0),
            )
        if self._inst_modal_target_track() is not None:
            tr_btn_x = (lx + lw - 224.0) if stale_v_takes else (lx + lw - 90.0)
            nb.button(
                "btn_voice_add_to_track",
                "→ Track",
                accent=C.from_hex(0x0EA5E9),
                rect=(tr_btn_x, ly + 7.0, 76.0, 24.0),
            )

        role = str(voice.payload.get("role", "instrument"))
        eng = str(voice.payload.get("engine_id", "stem_synth"))
        model_ref = str(voice.payload.get("model_ref", ""))
        dp = dict(voice.payload.get("default_params") or {})
        ref_path = str(voice.payload.get("reference_audio_path") or "")
        if self._voice_ref_node_id != voice.id:
            self._voice_ref_node_id = voice.id
            self._voice_ref_buf = ref_path

        # 1. Engine FIRST (drives Model/Instrument choices and auto-forces Role when obvious)
        sc.text(lx + 14, ly + 46, "Engine", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
        eng_r = (lx + 110.0, ly + 40.0, min(296.0, lw - 126.0), 28.0)
        nb.dropdown(
            "voice_engine_sel",
            "",
            [
                ("stem_synth", "Stem Synth v2 (58.9M · 13 Inst + Drums)"),
                ("finnish_svs", "Finnish SVS 2.0 (78.9M · Vocal)"),
                ("wasm_synth", "WASM Synth Cartridge (Gestate)"),
                ("sampler", "Sampler & Transient Slicer (sampler_v1)"),
                ("guide_synth", "Guide Synth (Instant)"),
                ("acestep", "ACE-Step 1.5 Dual-LoRA (Legacy 4B)"),
            ],
            value=eng,
            rect=eng_r,
        )

        # 2. Instrument (Stem Synth) | Cartridge (WASM Synth) | Model (SVS / ACE-Step / Guide)
        active_cart: WasmCartridge | None = None
        if eng == "stem_synth":
            sc.text(lx + 14, ly + 86, "Instrument", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
            cur_inst = resolve_stem_instrument(
                str(dp.get("instrument", "")).strip()
                or (model_ref if model_ref not in (DEFAULT_STEM_MODEL_REF, "stem_synth_v2") else "")
                or "piano"
            )
            inst_opts = [
                (ic, "Drums & Percussion (Neural)" if ic == "drums" else ic.replace("_", " ").title())
                for ic in STEM_INSTRUMENTS
            ]
            inst_w = min(192.0, max(120.0, (lw - 134.0) * 0.52))
            inst_r = (lx + 110.0, ly + 80.0, inst_w, 28.0)
            nb.dropdown("voice_stem_inst_sel", "", inst_opts, value=cur_inst, rect=inst_r)
            stem_mod_opts = [
                ("stem_synth_v2", "v2 (Drums+MPE+Ctx)"),
                ("stem_synth_v1", "v1 (Legacy 12-Inst)"),
            ]
            cur_smod = model_ref if model_ref in ("stem_synth_v2", "stem_synth_v1") else DEFAULT_STEM_MODEL_REF
            smod_x = inst_r[0] + inst_r[2] + 6.0
            smod_r = (smod_x, ly + 80.0, max(108.0, (lx + lw - 16.0) - smod_x), 28.0)
            nb.dropdown("voice_stem_model_sel", "", stem_mod_opts, value=cur_smod, rect=smod_r)
        elif eng == "wasm_synth":
            sc.text(lx + 14, ly + 86, "Cartridge", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
            carts = self._get_wasm_cartridges()
            active_cart = self._active_wasm_cartridge(voice)
            cart_opts = [(c.id, f"{c.name} ({c.wasm_path.stat().st_size / 1024.0:.0f} KB)") for c in carts]
            if not cart_opts:
                cart_opts = [("", "(No cartridges in models/wasm/)")]
            browse_w = 80.0
            rnd_w = 62.0
            cart_w = max(120.0, min(230.0, (lx + lw - 16.0) - (lx + 110.0) - browse_w - rnd_w - 12.0))
            cart_r = (lx + 110.0, ly + 80.0, cart_w, 28.0)
            nb.dropdown(
                "voice_wasm_cart_sel", "", cart_opts,
                value=active_cart.id if active_cart is not None else "",
                rect=cart_r,
            )
            browse_x = cart_r[0] + cart_r[2] + 6.0
            nb.button(
                "btn_voice_wasm_browse",
                "◈ Browse…",
                accent=C.from_hex(0x0284C7),
                rect=(browse_x, ly + 80.0, browse_w, 28.0),
            )
            nb.button(
                "btn_voice_wasm_rnd",
                "✦ Rnd",
                accent=C.from_hex(0xD97706),
                rect=(browse_x + browse_w + 6.0, ly + 80.0, rnd_w, 28.0),
            )
        else:
            sc.text(lx + 14, ly + 86, "Model", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
            if eng == "finnish_svs":
                model_opts = [
                    ("finnish_svs_v3", "finnish_svs_v3 (Emotional Timbre)"),
                    ("finnish_svs_v2", "finnish_svs_v2 (Human Singing)"),
                    ("finnish_svs_v1", "finnish_svs_v1"),
                ]
            elif eng == "sampler":
                model_opts = [("sampler_v1", "sampler_v1 (Transient Slicer)")]
            elif eng == "guide_synth":
                model_opts = [("guide_synth", "guide_synth (Dry Sine/Saw)")]
            else:
                model_opts = [
                    ("stage5_fi_vocal_xl", "stage5_fi_vocal_xl (Finnish Vocal)"),
                    ("stage2_xl_super", "stage2_xl_super (4B XL Instrument)"),
                    ("stage2_turbo_super", "stage2_turbo_super (2B Fast Sketch)"),
                ]
            if model_ref and not any(k == model_ref for k, _ in model_opts):
                model_opts.insert(0, (model_ref, model_ref))
            mod_r = (lx + 110.0, ly + 80.0, min(320.0, lw - 126.0), 28.0)
            nb.dropdown("voice_model_sel", "", model_opts, value=model_ref or model_opts[0][0], rect=mod_r)

        # 3. Role BELOW Engine/Model (auto-forced & locked whenever Engine/Model makes it obvious!)
        sc.text(lx + 14, ly + 126, "Role", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
        forced_role = forced_role_for_engine(eng, model_ref)
        role_r = (lx + 110.0, ly + 120.0, min(260.0, lw - 126.0), 28.0)
        if forced_role is not None:
            is_voc = forced_role == "vocal"
            sc.rounded_rect(
                *role_r, corner_radius=5,
                fill=C.from_hex(0x1E1B12 if is_voc else 0x0F1D2E),
                border_width=1.0,
                border_color=C.from_hex(0xF59E0B if is_voc else 0x38BDF8),
            )
            lbl_r = "◆ Vocal · forced by engine" if is_voc else "◆ Instrument · forced by engine"
            sc.text(
                role_r[0] + 10.0, ly + 127.0, lbl_r,
                font_size=10.5, mono=True, bold=True,
                color=C.from_hex(0xFBBF24 if is_voc else 0x7DD3FC),
            )
        else:
            nb.segmented_tabs("voice_role_tabs", [("vocal", "Vocal"), ("instrument", "Instrument")], value=role, rect=role_r)

        # Reference Audio Drop Zone (or WASM Gesture & Cartridge Info Panel!)
        ref_y = ly + 168.0
        if eng == "wasm_synth":
            sc.rounded_rect(
                lx + 14, ref_y, lw - 28, 114.0, corner_radius=7,
                fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x22C55E if active_cart else 0x334155),
            )
            if active_cart is not None and active_cart.polyphony_mode == "monophonic":
                poly_w = 104.0
                poly_x = lx + lw - 22.0 - poly_w
                sc.text(
                    lx + 24, ref_y + 10,
                    self._trunc("Neural Gesture Controller", max(90.0, poly_x - (lx + 62.0)), 11.0, bold=True),
                    font_size=11.0, bold=True, color=C.from_hex(0x38BDF8),
                )
                raw_poly = dp.get("polyphony")
                cur_poly_val = "native" if raw_poly is None else str(raw_poly).strip().lower()
                poly_opts = [
                    ("native", "Native (1v)"),
                    ("4", "4 Voices"),
                    ("8", "8 Voices"),
                    ("12", "12 Voices"),
                    ("auto", "Auto (12v)"),
                ]
                if not any(k == cur_poly_val for k, _ in poly_opts):
                    poly_opts.append((cur_poly_val, f"{cur_poly_val} Voices"))
                sc.text(poly_x - 32.0, ref_y + 11.0, "Poly", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
                nb.dropdown("voice_wasm_poly_sel", "", poly_opts, value=cur_poly_val, rect=(poly_x, ref_y + 6.0, poly_w, 22.0))
                cur_style = str(dp.get("gesture_style") or active_cart.default_gesture_style)
                style_opts = [(s, s.replace("_", " ").title()) for s in GESTURE_STYLES]
                sc.text(lx + 24, ref_y + 42, "Style", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
                nb.dropdown("voice_wasm_style_sel", "", style_opts, value=cur_style, rect=(lx + 74.0, ref_y + 36.0, 168.0, 26.0))
                pending_v = self._wasm_pending_kwargs.get(voice.id) or {}
                cur_int = float(pending_v.get("intensity", dp.get("intensity", 0.72)))
                cur_exp = float(pending_v.get("expression", dp.get("expression_strength", 1.0)))
                sl_w = max(120.0, (lw - 64.0) * 0.46)
                nb.slider("voice_wasm_intensity", "Intensity", 0.0, 1.0, value=cur_int, rect=(lx + 24.0, ref_y + 70.0, sl_w, 34.0))
                ex_x = lx + 36.0 + sl_w
                nb.slider("voice_wasm_expr", "Expression", 0.0, 1.5, value=cur_exp, rect=(ex_x, ref_y + 70.0, max(110.0, lw - (ex_x - lx) - 24.0), 34.0))
            elif active_cart is not None:
                n_v = sum(len(rows) for rows in active_cart.polyphony_banks.values())
                poly_w = 108.0
                poly_x = lx + lw - 22.0 - poly_w
                sc.text(
                    lx + 24, ref_y + 10,
                    self._trunc(f"WASM · {active_cart.name}", max(90.0, poly_x - (lx + 62.0)), 11.0, bold=True),
                    font_size=11.0, bold=True, color=C.from_hex(0x22C55E),
                )
                raw_poly = dp.get("polyphony")
                cur_poly_val = "native" if raw_poly is None else str(raw_poly).strip().lower()
                poly_opts = [
                    ("native", f"Native ({n_v}v)"),
                    ("12", "12 Voices"),
                    ("18", "18 Voices"),
                    ("24", "24 Voices"),
                    ("32", "32 Voices"),
                    ("auto", f"Auto ({n_v * 12}v)"),
                ]
                if not any(k == cur_poly_val for k, _ in poly_opts):
                    poly_opts.append((cur_poly_val, f"{cur_poly_val} Voices"))
                sc.text(poly_x - 32.0, ref_y + 11.0, "Poly", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
                nb.dropdown("voice_wasm_poly_sel", "", poly_opts, value=cur_poly_val, rect=(poly_x, ref_y + 6.0, poly_w, 22.0))
                poly_tag = f"{n_v}v Bank" if cur_poly_val == "native" else f"{n_v}v×Pool→{cur_poly_val}"
                sc.text(
                    lx + 24, ref_y + 36,
                    self._trunc(
                        f"ABI: {active_cart.abi} · {poly_tag} · {active_cart.sample_rate // 1000} kHz · {len(active_cart.knobs)} Knobs",
                        lw - 52.0, 10.5, mono=True,
                    ),
                    font_size=10.5, mono=True, color=C.from_hex(0xCBD5E1),
                )
                # Surface hot voice-steal crackle warning if any recent non-stale take on this voice saturated (`BUG-133`)
                max_steals = 0
                if not active_cart.drum_map and cur_poly_val != "auto":
                    for rn in self.controller.graph.nodes():
                        if rn.kind == "realization" and rn.origin is not None and voice.id in (rn.origin.inputs.get("voice") or ()):
                            if not self.controller.graph.is_stale(rn.id):
                                st_n = int((rn.payload.get("metrics") or {}).get("voice_steals") or 0)
                                if st_n > max_steals:
                                    max_steals = st_n
                if max_steals > 0:
                    sc.text(
                        lx + 24, ref_y + 60,
                        self._trunc(f"! {max_steals} voice steals (may crackle!) — switch Poly -> Auto", lw - 52.0, 10.0, mono=True, bold=True),
                        font_size=10.0, mono=True, bold=True, color=C.from_hex(0xFB923C),
                    )
                elif active_cart.playing_tips:
                    sc.text(lx + 24, ref_y + 60, self._trunc(f"Tip: {active_cart.playing_tips}", lw - 52.0, 10.0, mono=True), font_size=10.0, mono=True, color=C.from_hex(0xFCD34D))
                elif active_cart.drum_map:
                    dm_str = ", ".join(f"{k}:{v}" for k, v in list(sorted(active_cart.drum_map.items()))[:6])
                    sc.text(lx + 24, ref_y + 60, self._trunc(f"GM Kit: {dm_str}", lw - 52.0, 10.0, mono=True), font_size=10.0, mono=True, color=C.from_hex(0xFBBF24))
                sc.text(
                    lx + 24, ref_y + 84,
                    f"SHA: {active_cart.wasm_sha256[:12]} · Drop .sswasm.zip anywhere to import",
                    font_size=10.0, mono=True, color=C.from_hex(0x64748B),
                )
            else:
                sc.text(lx + 24, ref_y + 14, "No WASM cartridges found — drop a .sswasm.zip archive anywhere", font_size=11.0, color=C.from_hex(0x94A3B8))
        elif eng == "sampler":
            self._render_sampler_left_panel(sc, nb, voice, lx, ref_y, lw)
        else:
            sc.rounded_rect(
                lx + 14, ref_y, lw - 28, 114.0, corner_radius=7,
                fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x38BDF8 if ref_path else 0x334155),
            )
            sc.text(lx + 24, ref_y + 10, "Zero-Shot Timbre Reference Audio (Drop .WAV / .FLAC anywhere)", font_size=11.0, bold=True, color=C.from_hex(0x38BDF8))
            ref_in_r = (lx + 24.0, ref_y + 36.0, lw - 122.0, 28.0)
            nb.text_input("voice_ref_input", "", value=self._voice_ref_buf, placeholder="/path/to/singer_or_instrument.wav", rect=ref_in_r)
            ref_btn_r = (lx + lw - 92.0, ref_y + 36.0, 68.0, 28.0)
            nb.button("btn_voice_ref_apply", "Apply", accent=C.from_hex(0x0284C7), rect=ref_btn_r)
            sc.text(
                lx + 24, ref_y + 78,
                self._trunc(f"Active ref: {Path(ref_path).name}" if ref_path else "Active ref: (none — default timbre)", lw - 240.0, 10.5, mono=True),
                font_size=10.5, mono=True, color=C.from_hex(0x22C55E if ref_path else 0x64748B),
            )
            if ref_path:
                nb.button("btn_audition_voice_ref", "▶ Audition", accent=C.from_hex(0x22C55E), rect=(lx + lw - 196.0, ref_y + 72.0, 82.0, 26.0))
            nb.button("btn_open_voice_designer_ref", "◉ Design", accent=C.from_hex(0xA855F7), rect=(lx + lw - 108.0, ref_y + 72.0, 84.0, 26.0))

        # Chambered Phrase + Ship-Anchored Test Take Summary at bottom of Left Panel
        tp_y = ref_y + 130.0
        sc.rounded_rect(
            lx + 14, tp_y, lw - 28, 72.0, corner_radius=7,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        p_lbl = _display_name(phrase) if phrase is not None else "(no phrase)"
        sc.text(lx + 24, tp_y + 10, f"Chambered Test Phrase: {p_lbl}", font_size=11.5, bold=True, color=C.from_hex(0xE2E8F0))
        if self.selected_realization_id and self.selected_realization_id in self.controller.graph:
            rn = self.controller.graph.get(self.selected_realization_id)
            dur_s = float(rn.payload.get("duration_sec", 0.0))
            rn_lbl = _display_name(rn)
            if len(rn_lbl) > 26:
                rn_lbl = rn_lbl[:25] + "…"
            sc.text(
                lx + 24, tp_y + 39,
                self._trunc(f"◆ Anchored: {rn_lbl} ({dur_s:.1f}s)", max(80.0, lw - 244.0), 10.5, mono=True),
                font_size=10.5, mono=True, color=C.from_hex(0x38BDF8),
            )
            pt_r = (lx + lw - 208.0, tp_y + 32.0, 92.0, 28.0)
            nb.button("btn_play_take", "▶ Play Take", accent=C.from_hex(0x22C55E), rect=pt_r)
        else:
            sc.text(
                lx + 24, tp_y + 36,
                f"No clip yet for seed={self.seed_value} — click ⚡ Guide or ✦ Render",
                font_size=10.5, mono=True, color=C.from_hex(0x94A3B8),
            )
        ep_r = (lx + lw - 110.0, tp_y + 32.0, 86.0, 28.0)
        nb.button("btn_voice_edit_phrase", "♪ Phrase", accent=C.from_hex(0x475569), rect=ep_r)

        # Microtonal Tuning Card (`.scl` Scala & Just Intonation, `SPEC-069` / `WRK-074`)
        tun_y = tp_y + 84.0
        if tun_y + 78.0 <= ly + lh - 8.0:
            eff_spec, proj_tun_nid = resolve_effective_tuning_spec(self.controller.graph, voice.payload)
            eff_tbl = tuning_from_spec(eff_spec) if eff_spec else None
            is_micro = eff_tbl is not None and not eff_tbl.is_12tet
            sc.rounded_rect(
                lx + 14, tun_y, lw - 28, 76.0, corner_radius=7,
                fill=C.from_hex(0x0B1220),
                border_width=1.2,
                border_color=C.from_hex(0xF59E0B if is_micro else 0x1E293B),
            )
            hdr_lbl = "Microtonal Tuning (Scala .scl)" + (" · Project" if proj_tun_nid else "")
            sc.text(lx + 24, tun_y + 9, hdr_lbl, font_size=10.8, bold=True, color=C.from_hex(0xF59E0B if is_micro else 0x94A3B8))
            sum_lbl = eff_tbl.summary_label() if eff_tbl is not None else "12-TET · A4=440 Hz (Drop .scl)"
            sc.text(
                lx + 216, tun_y + 10,
                self._trunc(sum_lbl, max(80.0, lw - 240.0), 9.6, mono=True),
                font_size=9.6, mono=True, color=C.from_hex(0xFDE68A if is_micro else 0x64748B),
            )
            cur_preset = eff_tbl.preset if eff_tbl is not None else "12tet"
            t_opts = list(TUNING_PRESET_CHOICES)
            if cur_preset == "custom" and eff_tbl is not None:
                t_opts.append(("custom", f"★ {eff_tbl.name[:22]}"))
            cur_root_m = eff_tbl.root_midi if eff_tbl is not None else 60
            cur_a4 = eff_tbl.a4_hz if eff_tbl is not None else 440.0
            root_opts = [(str(60 + pc), midi_to_note_name(60 + pc)) for pc in range(12)]
            if not any(int(k) == cur_root_m for k, _ in root_opts):
                root_opts.insert(0, (str(cur_root_m), midi_to_note_name(cur_root_m)))
            row_y = tun_y + 36.0
            clr_w = 54.0 if (is_micro and proj_tun_nid is None) else 0.0
            a4_w = 68.0
            rt_w = 62.0
            pre_w = max(130.0, lw - 48.0 - rt_w - a4_w - clr_w - (18.0 if clr_w else 12.0))
            nb.dropdown("voice_tuning_preset_sel", "", t_opts, value=cur_preset, rect=(lx + 24.0, row_y, pre_w, 26.0))
            rx_r = lx + 24.0 + pre_w + 6.0
            nb.dropdown("voice_tuning_root_sel", "", root_opts, value=str(cur_root_m), rect=(rx_r, row_y, rt_w, 26.0))
            ax_r = rx_r + rt_w + 6.0
            nb.button("btn_voice_tuning_a4", f"A4 {cur_a4:g}", accent=C.from_hex(0xB45309 if abs(cur_a4 - 440.0) > 1e-2 else 0x334155), rect=(ax_r, row_y, a4_w, 26.0))
            if clr_w > 0.0:
                nb.button("btn_voice_tuning_clear", "Reset", accent=C.from_hex(0x475569), rect=(ax_r + a4_w + 6.0, row_y, clr_w, 26.0))

        # Right Panel: Dynamic WASM Cartridge Knobs (when `wasm_synth`) OR Live Caption Editor
        rx = lx + lw + 12.0
        rw = max(260.0, vw - rx - 12.0)
        sc.rounded_rect(
            rx, ly, rw, lh, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        if eng == "wasm_synth" and active_cart is not None:
            btn_reset_r = (rx + rw - 54.0, ly + 8.0, 44.0, 24.0)
            if active_cart.knobs:
                btn_rand_r = (btn_reset_r[0] - 58.0, ly + 8.0, 54.0, 24.0)
                btn_live_r = (btn_rand_r[0] - 58.0, ly + 8.0, 54.0, 24.0)
            else:
                btn_rand_r = None
                btn_live_r = (btn_reset_r[0] - 58.0, ly + 8.0, 54.0, 24.0)
            btn_aud_r = (btn_live_r[0] - 74.0, ly + 8.0, 70.0, 24.0)
            title_max_w = max(44.0, btn_aud_r[0] - (rx + 14.0) - 6.0)
            sc.text(
                rx + 14, ly + 12,
                self._trunc(f"Knobs · {active_cart.id}", title_max_w, 12.0, bold=True),
                font_size=12.0, bold=True, color=C.from_hex(0xF8FAFC),
            )
            nb.button("btn_wasm_audition", "♪ Audition", accent=C.from_hex(0x0284C7), rect=btn_aud_r)
            nb.button(
                "btn_wasm_live_toggle",
                "⚡ Live" if self.wasm_live_auto_recompute else "○ Live",
                accent=C.from_hex(0x10B981 if self.wasm_live_auto_recompute else 0x475569),
                rect=btn_live_r,
            )
            if btn_rand_r is not None:
                nb.button("btn_wasm_rand_knobs", "✦ Rand", accent=C.from_hex(0x7C3AED), rect=btn_rand_r)
            nb.button("btn_wasm_reset_knobs", "Reset", accent=C.from_hex(0x475569), rect=btn_reset_r)
            sc.text(
                rx + 14, ly + 32,
                f"Author: {active_cart.author} · v{active_cart.version} · Sandboxed V8 WASM",
                font_size=10.0, mono=True, color=C.from_hex(0x64748B),
            )
            cur_knobs = dict(dp.get("knobs") or {})
            pending_v = self._wasm_pending_kwargs.get(voice.id) or {}
            ky = ly + 54.0
            if active_cart.presets:
                # Detect if current knobs match a preset (`SPEC-043`)
                cur_eff = {
                    kdef.id: float(pending_v.get(f"knob.{kdef.id}", cur_knobs.get(kdef.id, kdef.default)))
                    for kdef in active_cart.knobs
                }
                matched_pid = ""
                for pr in active_cart.presets:
                    if pr.knobs and all(abs(cur_eff.get(k, 0.0) - float(v)) <= 0.015 for k, v in pr.knobs.items()):
                        matched_pid = pr.id
                        break
                preset_opts = [("", "Preset: Custom")] + [(pr.id, f"★ {pr.label}") for pr in active_cart.presets]
                sc.text(rx + 14, ky + 6, "Preset", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
                nb.dropdown(
                    "voice_wasm_preset_sel", "", preset_opts,
                    value=matched_pid,
                    rect=(rx + 70.0, ky, rw - 84.0, 26.0),
                )
                ky += 34.0
            if not active_cart.knobs:
                sc.text(rx + 14, ky + 6, "This cartridge declares no user knobs.", font_size=11.0, color=C.from_hex(0x94A3B8))
            for kidx, kdef in enumerate(active_cart.knobs[:8]):
                kval = float(pending_v.get(f"knob.{kdef.id}", cur_knobs.get(kdef.id, kdef.default)))
                kp = f"knob.{kdef.id}"
                cc_b = self._binding_for_target("voice_knob", voice.id, kp)
                cc_armed = self._is_midi_learn_armed_for("voice_knob", voice.id, kp)
                nb.slider(
                    f"voice_wasm_knob_{kidx}",
                    self._trunc(kdef.label, rw - 142.0, 11.0),
                    float(kdef.min_val),
                    float(kdef.max_val),
                    value=kval,
                    rect=(rx + 14.0, ky, rw - 80.0, 36.0),
                )
                cc_lbl = "◎…" if cc_armed else (cc_b.source_label(short=True) if cc_b is not None else "CC")
                cc_acc = 0xF59E0B if cc_armed else (0x0284C7 if cc_b is not None else 0x1E293B)
                nb.button(
                    f"btn_wasm_learn_{kidx}",
                    cc_lbl,
                    accent=C.from_hex(cc_acc),
                    rect=(rx + rw - 60.0, ky + 12.0, 48.0, 22.0),
                )
                ky += 44.0
            if active_cart.gesture_bindings:
                ky += 6.0
                sc.text(rx + 14, ky, "Bound Gesture Channels:", font_size=10.5, bold=True, color=C.from_hex(0x94A3B8))
                ky += 16.0
                for b in active_cart.gesture_bindings[:7]:
                    tag = " (opt)" if b.optional else ""
                    sc.text(
                        rx + 18, ky,
                        self._trunc(f"slot {b.slot} <- {b.source}{tag}", rw - 32.0, 9.8, mono=True),
                        font_size=9.8, mono=True, color=C.from_hex(0x64748B if b.optional else 0x7DD3FC),
                    )
                    ky += 14.0
            if active_cart.playing_tips and ky + 48.0 <= ly + lh - 8.0:
                ky += 8.0
                # Word-wrap `playing_tips` cleanly across up to 3 lines inside an amber tip box!
                max_ch = max(28, int((rw - 44.0) / 6.0))
                words = active_cart.playing_tips.split()
                tip_lines: list[str] = []
                cur_ln = ""
                for w in words:
                    cand = f"{cur_ln} {w}".strip()
                    if len(cand) <= max_ch:
                        cur_ln = cand
                    else:
                        if cur_ln:
                            tip_lines.append(cur_ln)
                        cur_ln = w
                if cur_ln:
                    tip_lines.append(cur_ln)
                tip_lines = tip_lines[:3]
                box_h = 22.0 + len(tip_lines) * 14.0
                sc.rounded_rect(
                    rx + 14.0, ky, rw - 28.0, box_h, corner_radius=6.0,
                    fill=C(120, 53, 15, 70), border_width=1.0, border_color=C.from_hex(0xF59E0B),
                )
                sc.text(rx + 22.0, ky + 5.0, "◆ Playing Tip", font_size=9.8, bold=True, color=C.from_hex(0xFBBF24))
                for li, tln in enumerate(tip_lines):
                    sc.text(rx + 22.0, ky + 19.0 + li * 14.0, tln, font_size=9.6, mono=True, color=C.from_hex(0xFEF3C7))
        elif eng == "sampler":
            self._render_sampler_right_panel(sc, nb, voice, rx, ly, rw, lh)
        else:
            cap_nid = voice.payload.get("caption_node_id")
            cap_target = str(cap_nid) if (cap_nid and str(cap_nid) in self.controller.graph) else voice.id
            sc.text(rx + 14, ly + 12, "Timbre / Performance Caption", font_size=12.5, bold=True, color=C.from_hex(0xF8FAFC))
            is_svs = eng == "finnish_svs"
            is_stem = eng == "stem_synth"
            timbre_card_h = 136.0 if is_svs else 0.0
            choir_card_h = 148.0 if is_svs else 0.0
            stem_v2_card_h = 92.0 if is_stem else 0.0
            svs_stack_h = (timbre_card_h + choir_card_h + 22.0) if is_svs else ((stem_v2_card_h + 14.0) if is_stem else 0.0)
            cap_region_h = (lh - svs_stack_h) if (is_svs or is_stem) else lh
            # BUG-022 fix: cover BOTH header AND caption TextArea so right-click works anywhere inside the box!
            sc.hit_region(f"node:{cap_target}", rx, ly, rw, cap_region_h, capture_drag=False)
            sc.text(
                rx + 14, ly + 32,
                f"Node: {cap_nid} (right-click header for DAG menu)" if cap_nid else "Inline voice caption",
                font_size=10.0, mono=True, color=C.from_hex(0x64748B),
            )
            cap_h = max(84.0, cap_region_h - 62.0) if (is_svs or is_stem) else max(160.0, lh - 120.0)
            cap_r = (rx + 12.0, ly + 52.0, rw - 24.0, cap_h)
            nb.text_area(
                "voice_caption_area",
                "",
                value=self._voice_caption_text(voice),
                placeholder="Describe timbre, mic placement, and style...",
                rect=cap_r,
            )
            if is_stem:
                sy_v2 = ly + lh - stem_v2_card_h - 10.0
                use_ctx = bool(dp.get("stem_context", False))
                is_v2_mod = model_ref == "stem_synth_v2"
                sc.rounded_rect(
                    rx + 12.0, sy_v2, rw - 24.0, stem_v2_card_h, corner_radius=7,
                    fill=C.from_hex(0x0B1220),
                    border_width=1.2,
                    border_color=C.from_hex(0x38BDF8 if (use_ctx or is_v2_mod) else 0x334155),
                )
                sc.text(
                    rx + 22.0, sy_v2 + 10.0,
                    "✦ Stem Synth v2 · Expressive & Context",
                    font_size=10.8, bold=True, color=C.from_hex(0x7DD3FC if (use_ctx or is_v2_mod) else 0xE2E8F0),
                )
                nb.button(
                    "btn_stem_context_toggle",
                    "✦ Band Context" if use_ctx else "○ Band Context",
                    accent=C.from_hex(0x0284C7 if use_ctx else 0x334155),
                    rect=(rx + rw - 134.0, sy_v2 + 6.0, 112.0, 24.0),
                )
                sc.text(
                    rx + 22.0, sy_v2 + 38.0,
                    self._trunc(
                        "Locks groove, tone & phrasing to sibling Track clips."
                        if use_ctx
                        else "Enable to condition on sibling band audio during render.",
                        rw - 44.0, 10.0, mono=True,
                    ),
                    font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1 if use_ctx else 0x94A3B8),
                )
                sc.text(
                    rx + 22.0, sy_v2 + 62.0,
                    self._trunc(
                        "v2 Native: Neural Drums · MPE Slides/Vib · Band Context",
                        rw - 44.0, 9.6, mono=True,
                    ),
                    font_size=9.6, mono=True, color=C.from_hex(0x38BDF8 if is_v2_mod else 0x64748B),
                )
            if is_svs:
                # SVS v3 Continuous Emotional Timbre Control Card (`SPEC-070` / `WRK-013`)
                ty_v3 = ly + lh - choir_card_h - timbre_card_h - 18.0
                v_loud = dp.get("vocal_loudness")
                v_eff = dp.get("vocal_effort")
                v_br = dp.get("vocal_breathiness")
                v_gest = bool(dp.get("vocal_gesture", False))
                has_v3 = (v_loud is not None) or (v_eff is not None) or (v_br is not None) or v_gest
                sc.rounded_rect(
                    rx + 12.0, ty_v3, rw - 24.0, timbre_card_h, corner_radius=7,
                    fill=C.from_hex(0x0B1220),
                    border_width=1.2,
                    border_color=C.from_hex(0xA855F7 if has_v3 else 0x334155),
                )
                sc.text(
                    rx + 22.0, ty_v3 + 9.0,
                    "✦ Vocal Expression · SVS v3",
                    font_size=10.8, bold=True, color=C.from_hex(0xC084FC if has_v3 else 0xE2E8F0),
                )
                nb.button(
                    "btn_svs_v3_gesture",
                    "✦ Gesture" if v_gest else "○ Gesture",
                    accent=C.from_hex(0x7C3AED if v_gest else 0x334155),
                    rect=(rx + rw - 156.0, ty_v3 + 5.0, 76.0, 22.0),
                )
                nb.button(
                    "btn_svs_v3_reset",
                    "Reset",
                    accent=C.from_hex(0x475569),
                    rect=(rx + rw - 74.0, ty_v3 + 5.0, 52.0, 22.0),
                )
                # Quick 1-click presets: Kuiskaus (Whisper) / Intiimi (Intimate) / Lujaa (Belt)
                def _v3_match(tl: float, te: float, tb: float) -> bool:
                    return (
                        v_loud is not None and v_eff is not None and v_br is not None
                        and abs(float(v_loud) - tl) < 0.04
                        and abs(float(v_eff) - te) < 0.04
                        and abs(float(v_br) - tb) < 0.04
                    )

                pr_w = max(68.0, (rw - 60.0) / 3.0)
                pr_y = ty_v3 + 31.0
                nb.button(
                    "btn_svs_v3_whisper",
                    "Kuiskaus",
                    accent=C.from_hex(0x0EA5E9 if _v3_match(0.25, 0.15, 0.85) else 0x1E293B),
                    rect=(rx + 22.0, pr_y, pr_w, 22.0),
                )
                nb.button(
                    "btn_svs_v3_intimate",
                    "Intiimi",
                    accent=C.from_hex(0xA855F7 if _v3_match(0.50, 0.40, 0.45) else 0x1E293B),
                    rect=(rx + 30.0 + pr_w, pr_y, pr_w, 22.0),
                )
                nb.button(
                    "btn_svs_v3_belt",
                    "Lujaa",
                    accent=C.from_hex(0xEF4444 if _v3_match(0.95, 0.95, 0.05) else 0x1E293B),
                    rect=(rx + 38.0 + 2.0 * pr_w, pr_y, pr_w, 22.0),
                )
                sl3_w = max(84.0, (rw - 60.0) / 3.0)
                sl3_y = ty_v3 + 58.0
                nb.slider("voice_svs_loud_sl", "Loudness", 0.0, 1.0, value=float(v_loud if v_loud is not None else 0.55), rect=(rx + 22.0, sl3_y, sl3_w, 34.0))
                nb.slider("voice_svs_eff_sl", "Effort/Belt", 0.0, 1.0, value=float(v_eff if v_eff is not None else 0.50), rect=(rx + 30.0 + sl3_w, sl3_y, sl3_w, 34.0))
                nb.slider("voice_svs_br_sl", "Breathiness", 0.0, 1.0, value=float(v_br if v_br is not None else 0.25), rect=(rx + 38.0 + 2.0 * sl3_w, sl3_y, sl3_w, 34.0))
                v3_hint = (
                    f"Active: L={float(v_loud):.2f} E={float(v_eff):.2f} B={float(v_br):.2f}"
                    if (v_loud is not None and v_eff is not None and v_br is not None)
                    else ("GestureController v1 vocal curves ON" if v_gest else "Drag sliders or automate vocal.{loudness,effort,breathiness}")
                )
                sc.text(rx + 22.0, ty_v3 + 112.0, self._trunc(v3_hint, rw - 44.0, 9.4, mono=True), font_size=9.4, mono=True, color=C.from_hex(0x94A3B8))

                cy_ch = ly + lh - choir_card_h - 10.0
                cur_cv = max(1, min(6, int(dp.get("choir_voices", 1) or 1)))
                cur_sec = str(dp.get("choir_section", "mixed") or "mixed").strip().lower()
                if cur_sec not in ("mixed", "female", "male", "same"):
                    cur_sec = "mixed"
                cur_sp = max(0.0, min(1.0, float(dp.get("choir_spread", 0.65))))
                is_choir = cur_cv > 1
                sc.rounded_rect(
                    rx + 12.0, cy_ch, rw - 24.0, choir_card_h, corner_radius=7,
                    fill=C.from_hex(0x0B1220),
                    border_width=1.2,
                    border_color=C.from_hex(0x22C55E if is_choir else 0x334155),
                )
                sc.text(
                    rx + 22.0, cy_ch + 10.0,
                    "♬ Choir Ensemble · Multi-Singer SVS",
                    font_size=11.0, bold=True, color=C.from_hex(0x38BDF8 if is_choir else 0xE2E8F0),
                )
                badge_txt = f"{cur_cv} SINGERS · {cur_sec.upper()}" if is_choir else "SOLO"
                sc.text(
                    rx + rw - 134.0, cy_ch + 11.0,
                    self._trunc(badge_txt, 112.0, 9.5, mono=True),
                    font_size=9.5, mono=True, bold=True,
                    color=C.from_hex(0x22C55E if is_choir else 0x64748B),
                )
                ctrl_w = max(140.0, rw - 116.0)
                sc.text(rx + 22.0, cy_ch + 39.0, "Singers", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
                nb.dropdown(
                    "voice_svs_choir_sel", "",
                    [
                        ("1", "Solo (1 singer)"),
                        ("2", "2 · Duet"),
                        ("3", "3 · Trio"),
                        ("4", "4 · Quartet (SATB)"),
                        ("6", "6 · Full Choir"),
                    ],
                    value=str(cur_cv) if cur_cv in (1, 2, 3, 4, 6) else "4",
                    rect=(rx + 84.0, cy_ch + 33.0, ctrl_w, 26.0),
                )
                sc.text(rx + 22.0, cy_ch + 72.0, "Section", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
                nb.dropdown(
                    "voice_svs_section_sel", "",
                    [
                        ("mixed", "Mixed SATB (S/T/A/B)"),
                        ("female", "Female SA"),
                        ("male", "Male TB"),
                        ("same", "Same Singer (Chorus)"),
                    ],
                    value=cur_sec,
                    rect=(rx + 84.0, cy_ch + 66.0, ctrl_w, 26.0),
                )
                nb.slider(
                    "voice_svs_spread_sl",
                    "Stereo Spread",
                    0.0, 1.0, value=cur_sp,
                    rect=(rx + 22.0, cy_ch + 100.0, rw - 44.0, 36.0),
                )

    def _render_realization_editor(self, ctx: Any, vw: float, vh: float, real: Node) -> None:
        """Kind Editor for `realization` (Take) nodes (`SPEC-016` §2)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cx, cw = self._content_bounds(vw)
        px, py, pw, ph = cx, 84.0, cw, vh - 128.0
        sc.rounded_rect(
            px, py, pw, ph, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        q_st = self.render_node_status(real.id)
        q_pos = self.render_queue_position(real.id)
        is_pending = bool(real.payload.get("pending"))
        stale = g.is_stale(real.id)
        dur_s = float(real.payload.get("duration_sec", 0.0))
        sr = int(real.payload.get("sample_rate", 48000))
        eng = str(real.payload.get("metrics", {}).get("engine_id") or "?")
        model = str(real.payload.get("metrics", {}).get("model_ref") or "—")
        if q_st == "rendering":
            st_lbl, st_col = "◌ RENDERING...", 0xC084FC
        elif q_st == "queued":
            st_lbl, st_col = f"↻ QUEUED (#{q_pos})", 0x38BDF8
        elif is_pending:
            st_lbl, st_col = "○ EMPTY (PENDING)", 0x94A3B8
        elif stale:
            st_lbl, st_col = "STALE", 0xF59E0B
        else:
            st_lbl, st_col = "FRESH", 0x22C55E
        prov_tag = "ƒ DERIVED" if real.is_derived else ("✎ THAWED" if real.origin is not None else "✎ SOURCE")
        eng_disp = eng if (eng and eng != "?") else (real.origin.command if real.is_derived and hasattr(real.origin, "command") else "?")
        sc.text(px + 18, py + 16, f"Take Inspector · {_display_name(real)}", font_size=15.0, bold=True, color=C.from_hex(0xF8FAFC))
        sc.text(
            px + 18, py + 44,
            f"ID: {real.id} · {prov_tag} · Engine: {eng_disp} ({model}) · {dur_s:.2f}s @ {sr} Hz · {st_lbl}",
            font_size=11.5, mono=True, color=C.from_hex(st_col),
        )
        # Show source project & original BPM/Key for cross-project pulled takes (`SPEC-083` / `BUG-097`)
        imp_o = real.metadata.get("imported_from") if isinstance(real.metadata, dict) else None
        orig_bpm_s = ""
        if isinstance(imp_o, dict) and imp_o.get("project"):
            orig_bpm_s = str(imp_o.get("bpm") or "").strip()
            if not orig_bpm_s:
                # Infer recorded BPM from `core_duration_sec` + upstream phrase bars for takes pulled before `BUG-097`
                try:
                    core_s = float(real.payload.get("core_duration_sec") or 0.0)
                    pid_o = (
                        str(real.origin.inputs["phrase"][0])
                        if (real.origin is not None and hasattr(real.origin, "inputs") and real.origin.inputs.get("phrase"))
                        else str(real.metadata.get("source_phrase_id") or "")
                    )
                    if core_s > 0.2 and pid_o and pid_o in g and g.get(pid_o).kind == "phrase":
                        pn_o = g.get(pid_o)
                        lb_o = float(pn_o.payload.get("length_bars") or 0.0)
                        ts_o = str(pn_o.payload.get("time_sig") or "4/4").split("/", 1)
                        bpb_o = float(ts_o[0]) * (4.0 / float(ts_o[1])) if len(ts_o) == 2 else 4.0
                        if lb_o > 0:
                            est_bpm = round((lb_o * bpb_o * 60.0) / core_s, 1)
                            if 30.0 <= est_bpm <= 260.0:
                                orig_bpm_s = f"{int(est_bpm)}" if abs(est_bpm - round(est_bpm)) < 0.15 else f"{est_bpm:.1f}"
                except Exception:
                    pass
            sp_disp = str(imp_o.get("project_name") or imp_o.get("project") or "")
            ok_s = str(imp_o.get("key") or "").strip()
            meta_bits = [b for b in (f"{orig_bpm_s} BPM" if orig_bpm_s else "", ok_s) if b]
            meta_str = f" · {' · '.join(meta_bits)}" if meta_bits else ""
            sc.text(
                px + 18, py + 64,
                self._trunc(f"↖ From: {sp_disp}{meta_str}", max(120.0, pw - 36.0), 10.5, mono=True, bold=True),
                font_size=10.5, mono=True, bold=True, color=C.from_hex(0xC084FC),
            )
            by = py + 88.0
        else:
            by = py + 78.0
        bx = px + 18.0
        top_take_btns = [
            ("btn_play_take", "■ Stop" if self.is_playing else "▶ Play Take", 0xEF4444 if self.is_playing else 0x22C55E, 116.0),
            ("btn_take_to_phrase", "♪ → Phrase", 0xA855F7, 106.0),
            ("btn_insp_recompute", "↻ Sync / Recompute" if stale else "↻ Recompute", 0xF59E0B if stale else 0x0EA5E9, 142.0 if stale else 118.0),
        ]
        if not real.is_editable:
            top_take_btns.append(("btn_insp_thaw", "☀ Thaw", 0xF59E0B, 92.0))
        top_take_btns.extend([
            ("btn_insp_ctx_menu", "⋮ Node Menu", 0x818CF8, 114.0),
            ("btn_insp_delete", "× Delete Take", 0xEF4444, 118.0),
        ])
        for wid, lbl, acc, bw in top_take_btns:
            r = (bx, by, bw, 30.0)
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
            bx += bw + 10.0

        # 1-Click Switch Voice row (`SPEC-043`): rewire `inputs["voice"]` & recompute in-place!
        inp_y = by + 54.0
        cur_vid = ""
        if real.origin is not None and hasattr(real.origin, "inputs"):
            v_ids = real.origin.inputs.get("voice", ())
            if v_ids:
                cur_vid = str(v_ids[0])
        all_voices = self._voices()
        if cur_vid and all_voices:
            sw_y = by + 42.0
            sc.text(px + 18, sw_y + 7, "Switch Voice", font_size=11.0, bold=True, color=C.from_hex(0x7DD3FC))
            v_opts = [(vn.id, f"{_display_name(vn)} ({vn.payload.get('engine_id', '?')})") for vn in all_voices]
            nb.dropdown("take_voice_sel", "", v_opts, value=cur_vid, rect=(px + 116.0, sw_y, min(360.0, pw - 140.0), 28.0))
            sc.text(
                px + 116.0 + min(360.0, pw - 140.0) + 12.0, sw_y + 7,
                "Recomputes in-place (Track clips stay wired!)",
                font_size=10.0, mono=True, color=C.from_hex(0x64748B),
            )
            inp_y = sw_y + 44.0

        # Interactive Waveform Trimmer & Chopper (`SPEC-090` / `WRK-098`)
        inp_y = self._render_take_waveform_chopper(ctx, real, px, inp_y, pw, py + ph - 12.0)

        # Clickable Provenance Inputs Card (when derived)
        if real.origin is not None and hasattr(real.origin, "inputs") and inp_y + 52.0 < py + ph:
            sc.text(px + 18, inp_y, "Derivation Recipe Inputs (click to edit · right-click for DAG menu):", font_size=12.0, bold=True, color=C.from_hex(0xCBD5E1))
            cy = inp_y + 26.0
            for slot, ids in sorted(real.origin.inputs.items()):
                for uid in ids:
                    if uid not in g or cy + 32.0 > py + ph - 6.0:
                        continue
                    un = g.get(uid)
                    row_w = min(720.0, pw - 36.0)
                    row_r = (px + 18.0, cy, row_w, 28.0)
                    sc.rounded_rect(*row_r, corner_radius=6, fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x334155))
                    row_txt = f"{slot:<10} ->  {_display_name(un)} ({un.kind} · {un.id})"
                    sc.text(px + 28, cy + 7, self._trunc(row_txt, row_w - 20.0, 11.0, mono=True), font_size=11.0, mono=True, color=C.from_hex(0xE2E8F0))
                    sc.hit_region(f"crumb:{un.id}", *row_r, capture_drag=False, cursor="pointer")
                    cy += 34.0

    def _phrase_velocity_target_info(
        self, phrase: Node | None, notes: Sequence[Mapping[str, Any]]
    ) -> tuple[int, str, list[int] | None, bool]:
        """Return `(avg_vel, scope_label, selected_indices_or_none, can_edit)` for the Phrase Velocity strip."""
        if phrase is None or not notes:
            return 84, "—", None, False
        if phrase.is_editable:
            vel_pv = (
                self._pr_drag.get("preview_vels")
                if (self._pr_drag is not None and self._pr_drag.get("mode") == "velocity")
                else None
            )
            sel = sorted(i for i in self.selected_note_indices if 0 <= i < len(notes))
            if sel:
                avg = int(
                    round(
                        sum(
                            int(vel_pv[i]) if (vel_pv is not None and i in vel_pv) else int(notes[i].get("velocity", 90))
                            for i in sel
                        )
                        / float(len(sel))
                    )
                )
                return max(1, min(127, avg)), f"Sel({len(sel)})", sel, True
            avg = int(round(sum(int(nt.get("velocity", 90)) for nt in notes) / float(len(notes))))
            return max(1, min(127, avg)), "All", None, True
        orig = phrase.origin
        can_der = bool(phrase.is_derived and str(getattr(orig, "command", "") or "").startswith("phrase."))
        avg = int(round(sum(int(nt.get("velocity", 84)) for nt in notes) / float(len(notes))))
        return max(1, min(127, avg)), "ƒ All", None, can_der

    def _render_phrase_velocity_strip(
        self,
        ctx: Any,
        phrase: Node | None,
        notes: Sequence[Mapping[str, Any]],
        rx: float,
        rw: float,
        vel_y: float,
    ) -> None:
        """Render the compact `26 px` Phrase / Selection Velocity bar (works on BOTH mutable & derived phrases)."""
        if phrase is None:
            return
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        avg_v, scope_lbl, sel_idxs, can_edit = self._phrase_velocity_target_info(phrase, notes)
        is_sel = bool(sel_idxs)
        is_der = not phrase.is_editable
        bdr = 0x38BDF8 if is_sel else (0xA855F7 if (is_der and can_edit) else 0x1E293B)
        lbl_col = 0x38BDF8 if is_sel else (0xC084FC if (is_der and can_edit) else (0xE2E8F0 if can_edit else 0x64748B))
        sc.rounded_rect(
            rx + 10.0, vel_y, rw - 20.0, 30.0, corner_radius=5,
            fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(bdr),
        )
        sc.text(
            rx + 16.0, vel_y + 9.0,
            self._trunc(f"Vel {avg_v:>3d} · {scope_lbl}", 98.0, 9.4, mono=True, bold=True),
            font_size=9.4, mono=True, bold=True, color=C.from_hex(lbl_col),
        )
        if not can_edit:
            return
        dec_x = rx + 114.0
        inc_x = rx + rw - 36.0
        sl_x = dec_x + 25.0
        sl_w = max(56.0, inc_x - sl_x - 3.0)
        nb.button("btn_phr_vel_dec", "−", accent=C.from_hex(0x334155), rect=(dec_x, vel_y + 4.0, 22.0, 22.0))
        nb.slider(
            "phrase_vel_slider", "",
            10.0, 127.0,
            value=float(avg_v),
            step=1.0,
            rect=(sl_x, vel_y + 2.0, sl_w, 26.0),
        )
        nb.button("btn_phr_vel_inc", "+", accent=C.from_hex(0x334155), rect=(inc_x, vel_y + 4.0, 22.0, 22.0))

    def _render_value_editor(self, ctx: Any, vw: float, vh: float, node: Node) -> None:
        """Kind Editor for `decimal` and `text` nodes (`SPEC-016` §2)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cx, cw = self._content_bounds(vw)
        px, py, pw, ph = cx, 84.0, cw, vh - 128.0
        sc.rounded_rect(
            px, py, pw, ph, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        cur_val = str(node.payload.get("value", ""))
        if self._val_edit_node_id != node.id:
            self._val_edit_node_id = node.id
            self._val_edit_buf = cur_val

        tags = g.tags_for_node(node.id)
        tag_s = f" · #{', #'.join(tags)}" if tags else ""
        sc.text(px + 18, py + 16, f"{node.kind.title()} Editor · {_display_name(node)}", font_size=15.0, bold=True, color=C.from_hex(0xF8FAFC))
        sc.text(
            px + 18, py + 44,
            f"ID: {node.id}{tag_s} · {'MUTABLE' if node.is_editable else 'DERIVED (immutable)'}",
            font_size=11.5, mono=True, color=C.from_hex(0x22C55E if node.is_editable else 0xF59E0B),
        )

        y = py + 80.0
        if node.is_editable:
            in_h = 28.0 if node.kind == "decimal" else max(140.0, min(280.0, ph * 0.42))
            in_r = (px + 18.0, y, min(420.0, pw - 130.0), in_h)
            if node.kind == "decimal":
                nb.text_input("val_editor_input", "", value=self._val_edit_buf, placeholder="Value...", rect=in_r)
            else:
                nb.text_area("val_editor_input", "", value=self._val_edit_buf, placeholder="Text value...", rect=in_r)
            sc.hit_region(f"node:{node.id}", *in_r, capture_drag=False)
            ap_r = (px + min(420.0, pw - 130.0) + 28.0, y, 86.0, 28.0)
            nb.button("btn_val_apply", "Apply", accent=C.from_hex(0x22C55E), rect=ap_r)
            y += in_h + 18.0
        else:
            cmd_txt = node.origin.command if (node.origin is not None and hasattr(node.origin, "command")) else "derived"
            params_txt = str(getattr(node.origin, "params", {}))
            sc.rounded_rect(px + 18, y, min(580.0, pw - 36), 62, corner_radius=6, fill=C.from_hex(0x1E1B12), border_width=1.0, border_color=C.from_hex(0xF59E0B))
            sc.text(px + 28, y + 10, f"Current value: {cur_val}", font_size=12.5, mono=True, bold=True, color=C.from_hex(0xFBBF24))
            sc.text(px + 28, y + 34, f"Formula: {cmd_txt} {params_txt}", font_size=10.5, mono=True, color=C.from_hex(0xCBD5E1))
            y += 74.0
            for idx, (wid, lbl, acc) in enumerate([
                ("btn_insp_thaw", "Thaw Editable Copy", 0xF59E0B),
                ("btn_insp_recompute", "↻ Recompute", 0x0EA5E9),
            ]):
                r = (px + 18.0 + idx * 158.0, y, 148.0, 28.0)
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
            y += 42.0

        if node.kind == "decimal":
            sc.text(px + 18, y, "Live Derivations (Derive & Replace in place):", font_size=11.5, bold=True, color=C.from_hex(0xCBD5E1))
            y += 24.0
            for idx, (wid, lbl, acc) in enumerate([
                ("btn_val_half", "× 0.5 & Replace", 0xF59E0B),
                ("btn_val_double", "× 2 & Replace", 0xF59E0B),
                ("btn_val_plus10", "+ 10 & Replace", 0x38BDF8),
                ("btn_val_minus10", "- 10 & Replace", 0x38BDF8),
            ]):
                r = (px + 18.0 + idx * 140.0, y, 130.0, 28.0)
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
            y += 44.0

        # Clickable upstream & downstream links
        rel_ids = list(g.upstream(node.id, recursive=False, include_structural=True)) + list(g.downstream(node.id, recursive=False))
        if rel_ids:
            sc.text(px + 18, y, "Connected DAG Nodes (click to focus):", font_size=11.5, bold=True, color=C.from_hex(0x94A3B8))
            y += 24.0
            for rid in rel_ids[:5]:
                if rid not in g:
                    continue
                rn = g.get(rid)
                rr = (px + 18.0, y, min(480.0, pw - 36.0), 28.0)
                sc.rounded_rect(*rr, corner_radius=5, fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x334155))
                sc.text(px + 28, y + 7, f"{_display_name(rn)} ({rn.kind} · {rn.id})", font_size=10.5, mono=True, color=C.from_hex(0xE2E8F0))
                sc.hit_region(f"crumb:{rn.id}", *rr, capture_drag=False, cursor="pointer")
                y += 34.0

    # --- Interactive GPU `curve` Kind Editor (`SPEC-028`) ---

    def _curve_parent_phrase(self, node: Node) -> tuple[Node | None, dict[str, Any] | None]:
        """Return `(phrase_node, automation_entry)` if `node` is bound to a Phrase's `automations`."""
        g = self.controller.graph
        # Check active phrase first for fast deterministic lookup
        ordered: list[Node] = []
        ap = self._active_phrase()
        if ap is not None and ap.kind == "phrase":
            ordered.append(ap)
        for pn in g.nodes(kind="phrase"):
            if not ordered or pn.id != ordered[0].id:
                ordered.append(pn)
        for pn in ordered:
            for au in (pn.payload.get("automations") or ()):
                if isinstance(au, Mapping) and str(au.get("curve_node_id") or "") == node.id:
                    return pn, dict(au)
        return None, None

    @staticmethod
    def _curve_bounds_meta(node: Node) -> tuple[float, float, str, str, bool]:
        """Return `(lim_min, lim_max, min_label, max_label, hard_clamp)` for a `curve` node."""
        unit = str(node.payload.get("unit") or "").strip().lower()
        tp = str(node.payload.get("target_param") or "").strip().lower()
        if tp == "bpm" or (not tp and unit == "bpm"):
            return 20.0, 320.0, "MIN 20 BPM", "MAX 320 BPM", True
        if tp == "vocal.loudness":
            return 0.0, 1.0, "MIN 0.0 (Kuiskaus)", "MAX 1.0 (Lujaa)", True
        if tp in ("vocal.effort", "vocal.brightness"):
            return 0.0, 1.0, "MIN 0.0 (Pehmeä)", "MAX 1.0 (Belt)", True
        if tp == "vocal.breathiness":
            return 0.0, 1.0, "MIN 0.0 (Puhdas)", "MAX 1.0 (Henkäily)", True
        if tp.startswith("vocal.") or tp.startswith("knob.") or "knob." in tp or unit in ("norm", "prob", "ratio"):
            return 0.0, 1.0, "MIN 0.0", "MAX 1.0", True
        if unit == "send" or tp.startswith("send."):
            return 0.0, 1.5, "MIN 0.0 (Off)", "MAX 1.5 (Throw)", True
        if unit == "pan" or tp == "pan":
            return -1.0, 1.0, "MIN -1.0 (L)", "MAX +1.0 (R)", True
        if unit == "db" or tp in ("gain", "gain_db"):
            return -24.0, 6.0, "MIN -24 dB", "MAX +6 dB", False
        pts = list(node.payload.get("points") or ())
        vals = [float(pt.get("value", 0.0)) for pt in pts] or [0.0, 1.0]
        lo, hi = min(vals) - 1.0, max(vals) + 1.0
        return lo, hi, f"MIN {lo:g}", f"MAX {hi:g}", False

    @classmethod
    def _curve_domain(cls, node: Node, *, parent_au: Mapping[str, Any] | None = None) -> tuple[float, float, float]:
        """Return `(max_beat, v_min, v_max)` for displaying/editing a `curve` node."""
        pts = list(node.payload.get("points") or ())
        au_dur = float(Decimal(str(parent_au.get("duration_beats", 0) or 0))) if parent_au else 0.0
        max_b = max(4.0, au_dur, max((float(pt.get("beat", 0.0)) for pt in pts), default=4.0))
        v_min, v_max, _, _, hard_clamp = cls._curve_bounds_meta(node)
        if not hard_clamp:
            for pt in pts:
                v = float(pt.get("value", 0.0))
                if v < v_min:
                    v_min = math.floor(v - 1.0)
                if v > v_max:
                    v_max = math.ceil(v + 1.0)
        if v_max <= v_min + 1e-4:
            v_max = v_min + 1.0
        return max_b, v_min, v_max

    def _curve_view_params(
        self,
        node: Node,
        plot_w: float,
        *,
        parent_au: Mapping[str, Any] | None = None,
    ) -> tuple[float, float, float, float, float, float, float]:
        """Return `(max_b, v_min, v_max, left_beat, px_per_beat, vis_beats, max_left)`."""
        max_b, v_min, v_max = self._curve_domain(node, parent_au=parent_au)
        if getattr(self, "_curve_view_cid", None) != node.id:
            self._curve_view_cid = node.id
            self._curve_left_beat = 0.0
            self._curve_px_per_beat = 0.0
        fit_ppb = max(8.0, plot_w / max(1.0, max_b))
        cur_ppb = float(getattr(self, "_curve_px_per_beat", 0.0) or 0.0)
        if cur_ppb <= 0.0:
            # Auto-fit short curves (<= 16 beats); give long phrases a readable scrollable default zoom!
            eff_ppb = fit_ppb if max_b <= 16.0 else max(fit_ppb, 44.0)
        else:
            eff_ppb = max(fit_ppb, min(220.0, cur_ppb))
        vis_beats = plot_w / max(1.0, eff_ppb)
        max_left = max(0.0, max_b - vis_beats)
        left_b = max(0.0, min(max_left, float(getattr(self, "_curve_left_beat", 0.0) or 0.0)))
        self._curve_left_beat = left_b
        return max_b, v_min, v_max, left_b, eff_ppb, vis_beats, max_left

    def _set_curve_left_beat(self, node: Node, new_left: float) -> None:
        _cx, _cy, cw, _ch = self._curve_rect
        plot_w = max(40.0, cw - 54.0 - 20.0)
        _pp, p_au = self._curve_parent_phrase(node)
        _max_b, _vmin, _vmax, _lb, _ppb, _vb, max_left = self._curve_view_params(node, plot_w, parent_au=p_au)
        self._curve_left_beat = max(0.0, min(max_left, float(new_left)))

    def _curve_zoom(self, node: Node, factor: float | None, *, anchor_frac: float = 0.5) -> None:
        _cx, _cy, cw, _ch = self._curve_rect
        plot_w = max(40.0, cw - 54.0 - 20.0)
        _pp, p_au = self._curve_parent_phrase(node)
        max_b, _vmin, _vmax, left_b, cur_ppb, vis_b, _max_left = self._curve_view_params(node, plot_w, parent_au=p_au)
        fit_ppb = max(8.0, plot_w / max(1.0, max_b))
        if factor is None:
            self._curve_px_per_beat = fit_ppb
            self._curve_left_beat = 0.0
            return
        anchor_b = left_b + max(0.0, min(1.0, anchor_frac)) * vis_b
        new_ppb = max(fit_ppb, min(220.0, cur_ppb * float(factor)))
        self._curve_px_per_beat = new_ppb
        new_vis = plot_w / max(1.0, new_ppb)
        new_max_left = max(0.0, max_b - new_vis)
        self._curve_left_beat = max(0.0, min(new_max_left, anchor_b - max(0.0, min(1.0, anchor_frac)) * new_vis))

    def _curve_hscroll_from_local_x(self, lx: float) -> None:
        focal = self._focal_node()
        if focal is None or focal.kind != "curve":
            return
        hs_rect = getattr(self, "_curve_hscroll_rect", None)
        if not hs_rect:
            return
        track_w = max(20.0, float(hs_rect[2]))
        _cx, _cy, cw, _ch = self._curve_rect
        plot_w = max(40.0, cw - 54.0 - 20.0)
        _pp, p_au = self._curve_parent_phrase(focal)
        max_b, _vmin, _vmax, _lb, _ppb, vis_b, max_left = self._curve_view_params(focal, plot_w, parent_au=p_au)
        if max_left <= 1e-5:
            self._curve_left_beat = 0.0
            return
        thumb_w = max(28.0, track_w * min(1.0, vis_b / max(1e-4, max_b)))
        avail = max(1.0, track_w - thumb_w)
        frac = max(0.0, min(1.0, (lx - thumb_w * 0.5) / avail))
        self._curve_left_beat = frac * max_left

    def _curve_local_to_bv(self, node: Node, lx: float, ly: float) -> tuple[float, float]:
        _cx, _cy, cw, ch = self._curve_rect
        pad_l, pad_r, pad_t, pad_b = 54.0, 20.0, 18.0, 38.0
        plot_w = max(40.0, cw - pad_l - pad_r)
        plot_h = max(40.0, ch - pad_t - pad_b)
        p_phr, p_au = self._curve_parent_phrase(node)
        max_b, v_min, v_max, left_b, ppb, _vis_b, _max_left = self._curve_view_params(node, plot_w, parent_au=p_au)
        lim_min, lim_max, _, _, hard_clamp = self._curve_bounds_meta(node)
        raw_beat = max(0.0, min(max_b, left_b + (lx - pad_l) / max(1.0, ppb)))
        if p_phr is not None:
            au_start = float(Decimal(str((p_au or {}).get("start_beat", 0) or 0)))
            bpb = beats_per_bar(str(p_phr.payload.get("time_sig") or "4/4"))
            lead_b = float(Decimal(str(p_phr.payload.get("lead_in_beats", 0) or 0)))
            tail_b = float(Decimal(str(p_phr.payload.get("tail_beats", 0) or 0)))
            tot_pb = float(Decimal(str(p_phr.payload.get("length_bars", 4)))) * bpb + tail_b
            rg = normalize_rhythm_grid(p_phr.payload.get("rhythm_grid"))
            snapped_pb = snap_beat_to_grid(
                rg, au_start + raw_beat, total_beats=max(tot_pb, au_start + max_b), beats_per_bar=bpb, min_beat=-lead_b
            )
            beat = max(0.0, min(max_b, round(snapped_pb - au_start, 4)))
        else:
            beat = round(raw_beat * 4.0) / 4.0
        fy = max(0.0, min(1.0, 1.0 - (ly - pad_t) / plot_h))
        raw_v = v_min + fy * (v_max - v_min)
        step_v = 1.0 if (v_max - v_min) > 60.0 else (0.5 if (v_max - v_min) > 4.0 else 0.05)
        val = round(raw_v / step_v) * step_v
        if hard_clamp:
            val = max(lim_min, min(lim_max, val))
        return max(0.0, beat), round(val, 3)

    def _curve_bv_to_local(self, node: Node, beat: float, value: float) -> tuple[float, float]:
        _cx, _cy, cw, ch = self._curve_rect
        pad_l, pad_r, pad_t, pad_b = 54.0, 20.0, 18.0, 38.0
        plot_w = max(40.0, cw - pad_l - pad_r)
        plot_h = max(40.0, ch - pad_t - pad_b)
        _pp, p_au = self._curve_parent_phrase(node)
        _max_b, v_min, v_max, left_b, ppb, _vis_b, _max_left = self._curve_view_params(node, plot_w, parent_au=p_au)
        x = pad_l + (beat - left_b) * ppb
        y = pad_t + (1.0 - (value - v_min) / max(1e-4, v_max - v_min)) * plot_h
        return x, y

    def _handle_curve_pointer_down(self, ctx: Any, lx: float, ly: float, btn: str) -> None:
        focal = self._focal_node()
        if focal is None or focal.kind != "curve" or not focal.is_editable:
            return
        pts = list(focal.payload.get("points") or ())
        hit_idx: int | None = None
        best_d = 12.0
        for i, pt in enumerate(pts):
            px_i, py_i = self._curve_bv_to_local(focal, float(pt.get("beat", 0.0)), float(pt.get("value", 0.0)))
            d = math.hypot(lx - px_i, ly - py_i)
            if d <= best_d:
                best_d = d
                hit_idx = i

        if btn == "right":
            if hit_idx is not None:
                res = self.run_command(format_command("curve.delete_point", focal.id, idx=hit_idx), ctx=ctx)
                if res.ok:
                    self._curve_selected_pt = max(0, hit_idx - 1) if len(pts) > 1 else None
            return

        if btn != "left":
            return

        if hit_idx is not None:
            self._curve_selected_pt = hit_idx
            pt = pts[hit_idx]
            self._curve_drag = {
                "curve_id": focal.id,
                "idx": hit_idx,
                "last_b": float(pt.get("beat", 0.0)),
                "last_v": float(pt.get("value", 0.0)),
            }
            return

        # Left-click empty grid: add breakpoint!
        beat, val = self._curve_local_to_bv(focal, lx, ly)
        res = self.run_command(format_command("curve.add_point", focal.id, beat=beat, value=val), ctx=ctx, toast=False)
        if res.ok:
            new_idx = int(res.data.get("index", len(pts)))
            self._curve_selected_pt = new_idx
            self._curve_drag = {"curve_id": focal.id, "idx": new_idx, "last_b": beat, "last_v": val}

    def _handle_curve_pointer_move(self, ctx: Any, lx: float, ly: float) -> None:
        if not self._curve_drag:
            return
        cid = str(self._curve_drag["curve_id"])
        if cid not in self.controller.graph:
            return
        cn = self.controller.graph.get(cid)
        if cn.kind != "curve" or not cn.is_editable:
            return
        beat, val = self._curve_local_to_bv(cn, lx, ly)
        if abs(beat - float(self._curve_drag["last_b"])) > 1e-4 or abs(val - float(self._curve_drag["last_v"])) > 1e-4:
            idx = int(self._curve_drag["idx"])
            res = self.run_command(format_command("curve.move_point", cid, idx=idx, beat=beat, value=val), ctx=ctx, toast=False)
            if res.ok:
                new_idx = int(res.data.get("index", idx))
                self._curve_drag["idx"] = new_idx
                self._curve_drag["last_b"] = beat
                self._curve_drag["last_v"] = val
                self._curve_selected_pt = new_idx

    def _render_curve_editor(self, ctx: Any, vw: float, vh: float, node: Node) -> None:
        """Interactive GPU Breakpoint Curve Editor (`SPEC-028`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        cx, cw = self._content_bounds(vw)
        parent_phrase, parent_au = self._curve_parent_phrase(node)

        # Toolbar: Name + 6 1-click Presets + Point Interp / Del + Back to Phrase/Track
        sc.rounded_rect(
            cx, 84, cw, 34, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        back_lbl = "← Phrase" if parent_phrase is not None else "← Track"
        nb.button("btn_cv_back_track", back_lbl, accent=C.from_hex(0x0284C7 if parent_phrase is not None else 0x334155), rect=(cx + 6.0, 87.0, 76.0, 28.0))
        nb.text_input("curve_rename", "", value=_display_name(node), placeholder="Curve name...", rect=(cx + 88.0, 87.0, 144.0, 28.0))
        bx = cx + 238.0
        tp_cur = str(node.payload.get("target_param") or "").strip().lower()
        unit_cur = str(node.payload.get("unit") or "").strip().lower()
        if tp_cur == "bpm" or (not tp_cur and unit_cur == "bpm"):
            preset_btns: list[tuple[str, str]] = [
                ("fade_in", "Accel ↑"),
                ("fade_out", "Ritard ↓"),
                ("boost", "Push +"),
                ("duck", "Dip −"),
                ("flat", "= Base"),
            ]
        elif tp_cur.startswith("send.") or tp_cur.startswith("vocal.") or tp_cur.startswith("knob.") or ":knob." in tp_cur or unit_cur in ("send", "norm", "prob", "ratio"):
            preset_btns = [
                ("fade_in", "Ramp ↑"),
                ("fade_out", "Ramp ↓"),
                ("boost", "Throw" if (tp_cur.startswith("send.") or unit_cur == "send") else "Peak"),
                ("duck", "Dip"),
                ("flat", "Flat"),
            ]
        else:
            short_lbls = {"fade_in": "Fade In", "fade_out": "Fade Out", "boost": "Boost", "duck": "Duck", "pan_lr": "Pan L→R", "pan_rl": "Pan R→L"}
            preset_btns = [(pkey, short_lbls.get(pkey, str(pspec["label"]))) for pkey, pspec in AUTOMATION_PRESETS.items()]
        for pkey, plbl in preset_btns:
            pw_b = 66.0 if cw >= 980.0 else 56.0
            if bx + pw_b < vw - 170.0:
                nb.button(f"btn_cv_pre_{pkey}", plbl, accent=C.from_hex(0x4F46E5), rect=(bx, 87.0, pw_b, 28.0))
                bx += pw_b + 4.0

        pts = list(node.payload.get("points") or ())
        sel_pt = pts[self._curve_selected_pt] if (self._curve_selected_pt is not None and 0 <= self._curve_selected_pt < len(pts)) else None
        cur_interp = str(sel_pt.get("interp", "linear")).upper() if sel_pt is not None else "LIN"
        nb.button("btn_cv_tog_interp", f"Mode: {cur_interp}", accent=C.from_hex(0x0284C7), rect=(vw - 166.0, 87.0, 84.0, 28.0))
        nb.button("btn_cv_del_pt", "× Del Pt", accent=C.from_hex(0xDC2626 if len(pts) > 1 else 0x334155), rect=(vw - 78.0, 87.0, 66.0, 28.0))

        # Tempo-Synced `∿ LFO` Generator Strip (`SPEC-108` / `WRK-125`)
        from core.lfo import LFO_RATES, default_lfo_range_for_param, lfo_rate_hz

        cur_bpm = float(self._get_bpm())
        if self._cv_lfo_sync_cid != node.id:
            d_lo, d_hi = default_lfo_range_for_param(tp_cur, unit_cur, base_bpm=cur_bpm)
            self._cv_lfo_lo = f"{d_lo:g}"
            self._cv_lfo_hi = f"{d_hi:g}"
            self._cv_lfo_sync_cid = node.id

        ly = 122.0
        sc.rounded_rect(
            cx, ly, cw, 32.0, corner_radius=7,
            fill=C.from_hex(0x0C1628), border_width=1.0, border_color=C.from_hex(0x164E63),
        )
        lx = cx + 8.0
        sc.text(lx, ly + 9.0, "∿ LFO", font_size=10.5, bold=True, color=C.from_hex(0x22D3EE))
        lx += 48.0
        compact_lfo = cw < 960.0
        sh_w = 78.0 if compact_lfo else 90.0
        nb.dropdown(
            "cv_lfo_shape",
            "",
            options=[
                ("pulse", "Pulse"),
                ("tri", "Tri"),
                ("sine", "Sine"),
                ("saw_up", "Saw ↑"),
                ("saw_down", "Saw ↓"),
            ],
            value=self._cv_lfo_shape,
            rect=(lx, ly + 3.0, sh_w, 26.0),
        )
        lx += sh_w + 6.0
        rt_w = 104.0 if compact_lfo else 128.0
        rate_opts = [
            (rk, f"{rk} ({lfo_rate_hz(rk, cur_bpm):.1f}Hz)")
            for rk, _pb in LFO_RATES
        ]
        nb.dropdown("cv_lfo_rate", "", options=rate_opts, value=self._cv_lfo_rate, rect=(lx, ly + 3.0, rt_w, 26.0))
        lx += rt_w + 6.0
        env_w = 78.0 if compact_lfo else 90.0
        nb.dropdown(
            "cv_lfo_env",
            "",
            options=[("flat", "Flat"), ("fade_in", "Fade In"), ("fade_out", "Fade Out"), ("swell", "Swell")],
            value=self._cv_lfo_env,
            rect=(lx, ly + 3.0, env_w, 26.0),
        )
        lx += env_w + 8.0
        sc.text(lx, ly + 9.0, "Lo", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
        lx += 18.0
        in_w = 46.0 if compact_lfo else 54.0
        nb.text_input("cv_lfo_lo", "", value=self._cv_lfo_lo, placeholder="Lo", rect=(lx, ly + 3.0, in_w, 26.0))
        lx += in_w + 8.0
        sc.text(lx, ly + 9.0, "Hi", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
        lx += 18.0
        nb.text_input("cv_lfo_hi", "", value=self._cv_lfo_hi, placeholder="Hi", rect=(lx, ly + 3.0, in_w, 26.0))
        lx += in_w + 8.0

        sm_ms = float(self._cv_lfo_smooth_ms)
        sm_lbl = "Sharp 0ms" if sm_ms <= 0.1 else (f"Smooth {int(round(sm_ms))}ms" if sm_ms >= 8.0 else f"Soft {int(round(sm_ms))}ms")
        sm_w = 78.0 if compact_lfo else 92.0
        app_w = 88.0 if compact_lfo else 104.0
        if lx + sm_w + app_w + 10.0 <= cx + cw:
            nb.button(
                "btn_cv_lfo_smooth",
                sm_lbl,
                accent=C.from_hex(0x0F766E if sm_ms > 0.1 else 0xB45309),
                rect=(cx + cw - app_w - sm_w - 12.0, ly + 3.0, sm_w, 26.0),
            )
        nb.button(
            "btn_cv_lfo_apply",
            "∿ Apply LFO",
            accent=C.from_hex(0x06B6D4),
            rect=(cx + cw - app_w - 6.0, ly + 3.0, app_w, 26.0),
        )

        # Main Breakpoint Canvas Card
        gx, gy, gw = cx, 158.0, cw
        gh = max(240.0, vh - gy - 62.0)
        self._curve_rect = (gx, gy + 28.0, gw, gh - 28.0)
        sc.rounded_rect(gx, gy, gw, gh, corner_radius=8, fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x334155))
        sc.rounded_rect(gx, gy, gw, 28.0, corner_radius=0, fill=C.from_hex(0x111827))
        unit = str(node.payload.get("unit") or "norm")
        sel_txt = (
            f" · #{self._curve_selected_pt}: {float(sel_pt['beat']):g}b, {float(sel_pt['value']):g} ({cur_interp})"
            if sel_pt is not None
            else ""
        )
        phr_txt = f" · ♪ {_display_name(parent_phrase)}" if parent_phrase is not None else ""
        sc.text(
            gx + 12.0, gy + 7.0,
            f"Curve · {_display_name(node)}{phr_txt} ({len(pts)} pts){sel_txt} · Wheel=Scroll · Ctrl+Wheel=Zoom",
            font_size=10.3, mono=True, color=C.from_hex(0xE2E8F0), max_width=max(120.0, gw - 146.0),
        )
        nb.button("btn_cv_zoom_out", "−", accent=C.from_hex(0x334155), rect=(gx + gw - 122.0, gy + 3.0, 28.0, 22.0))
        nb.button("btn_cv_zoom_fit", "Fit", accent=C.from_hex(0x334155), rect=(gx + gw - 90.0, gy + 3.0, 48.0, 22.0))
        nb.button("btn_cv_zoom_in", "+", accent=C.from_hex(0x334155), rect=(gx + gw - 38.0, gy + 3.0, 28.0, 22.0))

        # Plot grid & axes
        ccx, ccy, ccw, cch = self._curve_rect
        pad_l, pad_r, pad_t, pad_b = 54.0, 20.0, 18.0, 38.0
        plot_x = ccx + pad_l
        plot_y = ccy + pad_t
        plot_w = max(40.0, ccw - pad_l - pad_r)
        plot_h = max(40.0, cch - pad_t - pad_b)
        max_b, v_min, v_max, left_b, ppb, vis_b, max_left = self._curve_view_params(node, plot_w, parent_au=parent_au)
        right_b = left_b + vis_b
        lim_min, lim_max, min_lbl, max_lbl, _hard = self._curve_bounds_meta(node)

        sc.rounded_rect(plot_x, plot_y, plot_w, plot_h, corner_radius=4.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))

        # 1. Vertical rhythm & bar gridlines (exact same grid as parent phrase when attached!)
        au_start_b = float(Decimal(str((parent_au or {}).get("start_beat", 0) or 0)))
        if parent_phrase is not None:
            ts_str = str(parent_phrase.payload.get("time_sig") or "4/4")
            bpb = beats_per_bar(ts_str)
            lead_b = float(Decimal(str(parent_phrase.payload.get("lead_in_beats", 0) or 0)))
            tail_b = float(Decimal(str(parent_phrase.payload.get("tail_beats", 0) or 0)))
            tot_pb = max(float(Decimal(str(parent_phrase.payload.get("length_bars", 4)))) * bpb + tail_b, au_start_b + max_b)
            rg = normalize_rhythm_grid(parent_phrase.payload.get("rhythm_grid"))
            glines = resolve_grid_lines(rg, tot_pb, beats_per_bar=bpb, min_beat=-lead_b)
            last_lbl_x = -1e9
            for gl in glines:
                cb = gl.beat - au_start_b
                if cb < left_b - 1e-4 or cb > right_b + 1e-4 or cb < -1e-4 or cb > max_b + 1e-4:
                    continue
                xx = plot_x + (cb - left_b) * ppb
                if gl.level == "bar":
                    sc.rounded_rect(xx, plot_y, 1.6, plot_h, fill=C.from_hex(0x3B4C66))
                    if xx - last_lbl_x >= 34.0:
                        bar_num = int(math.floor(gl.beat / max(0.5, bpb) + 1e-6)) + 1
                        sc.text(xx + 2.0, plot_y + plot_h + 4.0, f"B{bar_num}", font_size=9.2, mono=True, bold=True, color=C.from_hex(0x94A3B8))
                        last_lbl_x = xx
                elif gl.level == "beat":
                    sc.rounded_rect(xx, plot_y, 1.0, plot_h, fill=C.from_hex(0x222E44))
                    if ppb >= 38.0 and xx - last_lbl_x >= 26.0:
                        sc.text(xx - 4.0, plot_y + plot_h + 4.0, f"{cb:g}b", font_size=8.6, mono=True, color=C.from_hex(0x64748B))
                        last_lbl_x = xx
                elif gl.level == "primary":
                    if ppb >= 24.0:
                        sc.rounded_rect(xx, plot_y, 1.0, plot_h, fill=C.from_hex(0x162033))
                else:
                    if ppb >= 56.0:
                        sc.rounded_rect(xx, plot_y, 1.0, plot_h, fill=C.from_hex(0x111929))
        else:
            bpb = 4.0
            n_beats_i = max(1, int(math.ceil(max_b)))
            beat_step_g = 1 if ppb >= 28.0 else (2 if ppb >= 14.0 else 4)
            first_bi = max(0, int(math.floor(left_b)))
            last_bi = min(n_beats_i, int(math.ceil(right_b)))
            for bi in range(first_bi - (first_bi % beat_step_g), last_bi + 1, beat_step_g):
                if bi < left_b - 1e-4 or bi > right_b + 1e-4:
                    continue
                xx = plot_x + (float(bi) - left_b) * ppb
                is_bar = (bi % 4 == 0)
                sc.rounded_rect(xx, plot_y, 1.4 if is_bar else 1.0, plot_h, fill=C.from_hex(0x334155 if is_bar else 0x172033))
                lbl_b = f"B{bi // 4 + 1}" if is_bar else f"{bi}b"
                sc.text(xx - 4.0, plot_y + plot_h + 4.0, lbl_b, font_size=9.0, mono=True, bold=is_bar, color=C.from_hex(0x94A3B8 if is_bar else 0x64748B))

        # 2. Ghost Phrase Rhythm & Melody Shadow Overlay (behind curve!)
        if parent_phrase is not None:
            p_notes = list(parent_phrase.payload.get("notes") or ())
            if p_notes:
                pitches = [int(n.get("pitch", 60)) for n in p_notes]
                p_lo = min(pitches) - 2
                p_hi = max(pitches) + 2
                if p_hi - p_lo < 12:
                    mid_p = 0.5 * (p_lo + p_hi)
                    p_lo, p_hi = mid_p - 6.0, mid_p + 6.0
                ghost_top = plot_y + 24.0
                ghost_h = max(36.0, plot_h - 48.0)
                note_h = max(7.0, min(11.0, ghost_h / max(12.0, float(p_hi - p_lo))))
                contour_pts: list[tuple[float, float]] = []
                last_syl_x = -1e9
                for nt in sorted(p_notes, key=lambda item: (float(item.get("start_beat", 0.0)), int(item.get("pitch", 60)))):
                    nb0 = float(nt.get("start_beat", 0.0)) - au_start_b
                    nb1 = nb0 + max(0.08, float(nt.get("dur_beats", 0.5)))
                    if nb1 < left_b or nb0 > right_b:
                        continue
                    vis_x0 = plot_x + (max(left_b, nb0) - left_b) * ppb
                    vis_x1 = plot_x + (min(right_b, nb1) - left_b) * ppb
                    pitch_f = float(nt.get("pitch", 60))
                    pf = (pitch_f - float(p_lo)) / max(1.0, float(p_hi - p_lo))
                    ny = ghost_top + (1.0 - max(0.0, min(1.0, pf))) * (ghost_h - note_h)
                    # Subtle vertical rhythm-onset shadow line spanning plot height
                    if nb0 >= left_b - 1e-4 and nb0 <= right_b + 1e-4:
                        sc.rounded_rect(vis_x0, plot_y + 2.0, 1.0, plot_h - 4.0, fill=C(56, 189, 248, 28))
                    # Translucent melody note shadow bar
                    bw = max(4.0, vis_x1 - vis_x0)
                    sc.rounded_rect(
                        vis_x0, ny, bw, note_h, corner_radius=2.5,
                        fill=C(148, 163, 184, 38),
                        border_width=1.0,
                        border_color=C(148, 163, 184, 82),
                    )
                    contour_pts.append((vis_x0 + bw * 0.5, ny + note_h * 0.5))
                    syl = str(nt.get("syllable") or "").strip()
                    if syl and vis_x0 >= last_syl_x + 18.0 and vis_x0 + 10.0 < plot_x + plot_w:
                        sc.text(
                            vis_x0 + 2.0, max(plot_y + 22.0, ny - 11.0),
                            syl[:10],
                            font_size=8.6, mono=True, color=C(203, 213, 225, 128),
                        )
                        last_syl_x = vis_x0 + min(36.0, len(syl[:10]) * 5.2)
                if len(contour_pts) >= 2:
                    sc.polyline(contour_pts, stroke_width=1.2, color=C(148, 163, 184, 58))

        # 3. Horizontal value gridlines & upper/lower bound rails
        n_rows = 4 if abs(v_max - v_min) <= 2.0 else 6
        for ri in range(n_rows + 1):
            frac = ri / float(n_rows)
            val = v_max - frac * (v_max - v_min)
            yy = plot_y + frac * plot_h
            is_bound = (ri == 0 or ri == n_rows)
            is_zero = (not is_bound) and abs(val) < 0.05
            line_col = 0x38BDF8 if ri == 0 else (0xF59E0B if ri == n_rows else (0x475569 if is_zero else 0x172033))
            sc.rounded_rect(plot_x, yy, plot_w, 1.8 if is_bound else (1.4 if is_zero else 1.0), fill=C.from_hex(line_col))
            is_bpm_axis = (tp_cur == "bpm" or (not tp_cur and unit_cur == "bpm"))
            lbl_v = (
                f"{val:.2f}" if abs(v_max - v_min) <= 2.0
                else (f"{val:+.1f}" if abs(v_max - v_min) <= 4.0 else (f"{val:.0f}" if is_bpm_axis else f"{val:+.0f}"))
            )
            sc.text(ccx + 6.0, yy - 5.0, lbl_v, font_size=9.5, mono=True, bold=is_bound, color=C.from_hex(line_col if is_bound else (0xCBD5E1 if is_zero else 0x64748B)))

        # Crisp Upper & Lower Bound badges right inside the plot so limits are unmistakable!
        sc.rounded_rect(plot_x + 8.0, plot_y + 4.0, max(96.0, len(max_lbl) * 6.8 + 18.0), 17.0, corner_radius=4.0, fill=C(12, 30, 52, 220), border_width=1.0, border_color=C.from_hex(0x38BDF8))
        sc.text(plot_x + 14.0, plot_y + 7.0, f"▲ {max_lbl}", font_size=9.2, mono=True, bold=True, color=C.from_hex(0x7DD3FC))
        sc.rounded_rect(plot_x + 8.0, plot_y + plot_h - 21.0, max(96.0, len(min_lbl) * 6.8 + 18.0), 17.0, corner_radius=4.0, fill=C(42, 26, 12, 220), border_width=1.0, border_color=C.from_hex(0xF59E0B))
        sc.text(plot_x + 14.0, plot_y + plot_h - 18.0, f"▼ {min_lbl}", font_size=9.2, mono=True, bold=True, color=C.from_hex(0xFDE68A))

        # 4. Curve polyline (honoring `linear` & `step`, clipped cleanly to visible plot X span!)
        raw_poly: list[tuple[float, float]] = []
        screen_pts: list[tuple[float, float, int]] = []
        for i, pt in enumerate(pts):
            lx_p, ly_p = self._curve_bv_to_local(node, float(pt.get("beat", 0.0)), float(pt.get("value", 0.0)))
            sx_p, sy_p = ccx + lx_p, ccy + ly_p
            if i > 0 and str(pts[i - 1].get("interp", "linear")).lower() == "step":
                raw_poly.append((sx_p, raw_poly[-1][1]))
            raw_poly.append((sx_p, sy_p))
            if plot_x - 8.0 <= sx_p <= plot_x + plot_w + 8.0:
                screen_pts.append((sx_p, sy_p, i))
        # Clip polyline segments cleanly against [plot_x, plot_x + plot_w]
        x_lo, x_hi = plot_x, plot_x + plot_w
        clipped_poly: list[tuple[float, float]] = []
        for si in range(len(raw_poly) - 1):
            ax, ay = raw_poly[si]
            bx_s, by_s = raw_poly[si + 1]
            if (ax < x_lo and bx_s < x_lo) or (ax > x_hi and bx_s > x_hi):
                continue
            dx_s = bx_s - ax
            t0, t1 = 0.0, 1.0
            if abs(dx_s) > 1e-6:
                if ax < x_lo:
                    t0 = max(t0, (x_lo - ax) / dx_s)
                if bx_s > x_hi:
                    t1 = min(t1, (x_hi - ax) / dx_s)
                if ax > x_hi:
                    t0 = max(t0, (x_hi - ax) / dx_s)
                if bx_s < x_lo:
                    t1 = min(t1, (x_lo - ax) / dx_s)
            if t1 < t0:
                continue
            p0 = (ax + t0 * dx_s, ay + t0 * (by_s - ay))
            p1 = (ax + t1 * dx_s, ay + t1 * (by_s - ay))
            if not clipped_poly or math.hypot(clipped_poly[-1][0] - p0[0], clipped_poly[-1][1] - p0[1]) > 0.5:
                clipped_poly.append(p0)
            clipped_poly.append(p1)
        if len(clipped_poly) >= 2:
            sc.polyline(clipped_poly, stroke_width=2.8, color=C.from_hex(0xA855F7))

        # Breakpoint diamond handles
        for sx_p, sy_p, i in screen_pts:
            is_sel = i == self._curve_selected_pt
            is_step = str(pts[i].get("interp", "linear")).lower() == "step"
            r_pt = 7.0 if is_sel else 5.5
            fill_c = 0x38BDF8 if is_sel else (0xF59E0B if is_step else 0xE9D5FF)
            sc.polygon(
                [(sx_p, sy_p - r_pt), (sx_p + r_pt, sy_p), (sx_p, sy_p + r_pt), (sx_p - r_pt, sy_p)],
                fill=C.from_hex(fill_c),
                stroke_width=1.6,
                stroke_color=C.from_hex(0xF8FAFC),
            )
            if is_sel:
                lbl_x = sx_p + 10.0 if sx_p < plot_x + plot_w - 92.0 else sx_p - 86.0
                sc.text(
                    lbl_x, sy_p - 12.0,
                    f"({float(pts[i]['beat']):g}b, {float(pts[i]['value']):g})",
                    font_size=9.5, mono=True, bold=True, color=C.from_hex(0x38BDF8),
                )

        # Horizontal scrollbar along the bottom of the plot when zoomed / scrollable
        hs_y = plot_y + plot_h + 18.0
        hs_h = 11.0
        self._curve_hscroll_rect = (plot_x, hs_y, plot_w, hs_h)
        if max_left > 1e-4:
            sc.rounded_rect(plot_x, hs_y, plot_w, hs_h, corner_radius=5.0, fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B))
            thumb_w = max(28.0, plot_w * min(1.0, vis_b / max(1e-4, max_b)))
            thumb_x = plot_x + (left_b / max(1e-4, max_left)) * max(0.0, plot_w - thumb_w)
            sc.rounded_rect(thumb_x, hs_y + 1.5, thumb_w, hs_h - 3.0, corner_radius=4.0, fill=C.from_hex(0x475569))
            sc.hit_region("curve_hscroll", plot_x, hs_y - 2.0, plot_w, hs_h + 4.0, capture_drag=True, capture_wheel=True, cursor="pointer")

        sc.hit_region("curve_canvas", ccx, ccy, ccw, plot_y + plot_h - ccy + 16.0, capture_drag=True, capture_wheel=True, cursor="crosshair")
