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
        v_sel_r = (cx + 6.0, 87.0, 198.0, 28.0)
        nb.dropdown("voice_ed_sel", "Voice", v_opts, value=voice.id, rect=v_sel_r)
        sc.hit_region(f"node:{voice.id}", *v_sel_r, capture_drag=False)

        v_ren_r = (cx + 210.0, 87.0, 146.0, 28.0)
        nb.text_input("voice_ed_rename", "", value=_display_name(voice), placeholder="Rename voice...", rect=v_ren_r)

        new_v_r = (cx + 362.0, 87.0, 76.0, 28.0)
        nb.button("btn_new_voice", "+ Voice", accent=C.from_hex(0x38BDF8), rect=new_v_r)
        nb.button(
            "btn_open_voice_designer",
            "◉ Designer",
            accent=C.from_hex(0x7C3AED if self.show_voice_designer else 0xA855F7),
            rect=(cx + 444.0, 87.0, 96.0, 28.0),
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
                ("stem_synth", "Stem Synth v1 (58.5M · 12 Inst)"),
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
                or (model_ref if model_ref != DEFAULT_STEM_MODEL_REF else "")
                or "piano"
            )
            inst_opts = [(ic, ic.replace("_", " ").title()) for ic in STEM_INSTRUMENTS]
            inst_r = (lx + 110.0, ly + 80.0, min(220.0, lw - 210.0), 28.0)
            nb.dropdown("voice_stem_inst_sel", "", inst_opts, value=cur_inst, rect=inst_r)
            sc.text(
                inst_r[0] + inst_r[2] + 10.0, ly + 88,
                f"{DEFAULT_STEM_MODEL_REF}.pt",
                font_size=10.0, mono=True, color=C.from_hex(0x64748B),
            )
        elif eng == "wasm_synth":
            sc.text(lx + 14, ly + 86, "Cartridge", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
            carts = self._get_wasm_cartridges()
            active_cart = self._active_wasm_cartridge(voice)
            cart_opts = [(c.id, f"{c.name} ({c.wasm_path.stat().st_size / 1024.0:.0f} KB)") for c in carts]
            if not cart_opts:
                cart_opts = [("", "(No cartridges in models/wasm/)")]
            cart_r = (lx + 110.0, ly + 80.0, min(236.0, lw - 216.0), 28.0)
            nb.dropdown(
                "voice_wasm_cart_sel", "", cart_opts,
                value=active_cart.id if active_cart is not None else "",
                rect=cart_r,
            )
            nb.button(
                "btn_voice_wasm_browse",
                "◈ Browse…",
                accent=C.from_hex(0x0284C7),
                rect=(cart_r[0] + cart_r[2] + 6.0, ly + 80.0, 82.0, 28.0),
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
                sc.text(lx + 24, ref_y + 10, "Neural Gesture Controller · Expressive Performance", font_size=11.0, bold=True, color=C.from_hex(0x38BDF8))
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
                sc.text(lx + 24, ref_y + 10, f"WASM Cartridge · {active_cart.name}", font_size=11.0, bold=True, color=C.from_hex(0x22C55E))
                sc.text(
                    lx + 24, ref_y + 36,
                    f"ABI: {active_cart.abi} · {n_v}-Voice Bank · {active_cart.sample_rate // 1000} kHz · {len(active_cart.knobs)} Knobs",
                    font_size=10.5, mono=True, color=C.from_hex(0xCBD5E1),
                )
                if active_cart.playing_tips:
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
            btn_reset_r = (rx + rw - 58.0, ly + 8.0, 46.0, 24.0)
            btn_live_r = (btn_reset_r[0] - 60.0, ly + 8.0, 56.0, 24.0)
            btn_aud_r = (btn_live_r[0] - 78.0, ly + 8.0, 74.0, 24.0)
            title_max_w = max(48.0, btn_aud_r[0] - (rx + 14.0) - 6.0)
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
            timbre_card_h = 136.0 if is_svs else 0.0
            choir_card_h = 148.0 if is_svs else 0.0
            svs_stack_h = (timbre_card_h + choir_card_h + 22.0) if is_svs else 0.0
            cap_region_h = (lh - svs_stack_h) if is_svs else lh
            # BUG-022 fix: cover BOTH header AND caption TextArea so right-click works anywhere inside the box!
            sc.hit_region(f"node:{cap_target}", rx, ly, rw, cap_region_h, capture_drag=False)
            sc.text(
                rx + 14, ly + 32,
                f"Node: {cap_nid} (right-click header for DAG menu)" if cap_nid else "Inline voice caption",
                font_size=10.0, mono=True, color=C.from_hex(0x64748B),
            )
            cap_h = max(84.0, cap_region_h - 62.0) if is_svs else max(160.0, lh - 120.0)
            cap_r = (rx + 12.0, ly + 52.0, rw - 24.0, cap_h)
            nb.text_area(
                "voice_caption_area",
                "",
                value=self._voice_caption_text(voice),
                placeholder="Describe timbre, mic placement, and style...",
                rect=cap_r,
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
        sc.text(px + 18, py + 16, f"Take Inspector · {_display_name(real)}", font_size=15.0, bold=True, color=C.from_hex(0xF8FAFC))
        sc.text(
            px + 18, py + 44,
            f"ID: {real.id} · Engine: {eng} ({model}) · {dur_s:.2f}s @ {sr} Hz · {st_lbl}",
            font_size=11.5, mono=True, color=C.from_hex(st_col),
        )
        by = py + 78.0
        bx = px + 18.0
        for wid, lbl, acc, bw in [
            ("btn_play_take", "■ Stop" if self.is_playing else "▶ Play Take", 0xEF4444 if self.is_playing else 0x22C55E, 116.0),
            ("btn_take_to_phrase", "♪ → Phrase", 0xA855F7, 106.0),
            ("btn_insp_recompute", "↻ Recompute", 0x0EA5E9, 118.0),
            ("btn_insp_ctx_menu", "⋮ Node Menu", 0x818CF8, 114.0),
            ("btn_insp_delete", "× Delete Take", 0xEF4444, 118.0),
        ]:
            r = (bx, by, bw, 30.0)
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
            bx += bw + 10.0

        # 1-Click Switch Voice row (`SPEC-043`): rewire `inputs["voice"]` & recompute in-place!
        inp_y = py + 132.0
        cur_vid = ""
        if real.origin is not None and hasattr(real.origin, "inputs"):
            v_ids = real.origin.inputs.get("voice", ())
            if v_ids:
                cur_vid = str(v_ids[0])
        all_voices = self._voices()
        if cur_vid and all_voices:
            sw_y = py + 120.0
            sc.text(px + 18, sw_y + 7, "Switch Voice", font_size=11.0, bold=True, color=C.from_hex(0x7DD3FC))
            v_opts = [(vn.id, f"{_display_name(vn)} ({vn.payload.get('engine_id', '?')})") for vn in all_voices]
            nb.dropdown("take_voice_sel", "", v_opts, value=cur_vid, rect=(px + 116.0, sw_y, min(360.0, pw - 140.0), 28.0))
            sc.text(
                px + 116.0 + min(360.0, pw - 140.0) + 12.0, sw_y + 7,
                "Recomputes in-place (Track clips stay wired!)",
                font_size=10.0, mono=True, color=C.from_hex(0x64748B),
            )
            inp_y = py + 164.0

        # Clickable Provenance Inputs Card
        sc.text(px + 18, inp_y, "Derivation Recipe Inputs (click to edit · right-click for DAG menu):", font_size=12.0, bold=True, color=C.from_hex(0xCBD5E1))
        cy = inp_y + 30.0
        if real.origin is not None and hasattr(real.origin, "inputs"):
            for slot, ids in sorted(real.origin.inputs.items()):
                for uid in ids:
                    if uid not in g:
                        continue
                    un = g.get(uid)
                    row_r = (px + 18.0, cy, min(520.0, pw - 36.0), 30.0)
                    sc.rounded_rect(*row_r, corner_radius=6, fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x334155))
                    sc.text(px + 28, cy + 8, f"{slot:<10} ->  {_display_name(un)} ({un.kind} · {un.id})", font_size=11.0, mono=True, color=C.from_hex(0xE2E8F0))
                    sc.hit_region(f"crumb:{un.id}", *row_r, capture_drag=False, cursor="pointer")
                    cy += 38.0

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
            in_h = 28.0 if node.kind == "decimal" else 110.0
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

    @staticmethod
    def _curve_bounds_meta(node: Node) -> tuple[float, float, str, str, bool]:
        """Return `(lim_min, lim_max, min_label, max_label, hard_clamp)` for a `curve` node."""
        unit = str(node.payload.get("unit") or "").strip().lower()
        tp = str(node.payload.get("target_param") or "").strip().lower()
        if tp == "vocal.loudness":
            return 0.0, 1.0, "MIN 0.0 (Kuiskaus)", "MAX 1.0 (Lujaa)", True
        if tp in ("vocal.effort", "vocal.brightness"):
            return 0.0, 1.0, "MIN 0.0 (Pehmeä)", "MAX 1.0 (Belt)", True
        if tp == "vocal.breathiness":
            return 0.0, 1.0, "MIN 0.0 (Puhdas)", "MAX 1.0 (Henkäily)", True
        if tp.startswith("vocal.") or tp.startswith("knob.") or "knob." in tp or unit in ("norm", "prob", "ratio"):
            return 0.0, 1.0, "MIN 0.0", "MAX 1.0", True
        if unit == "pan" or tp == "pan":
            return -1.0, 1.0, "MIN -1.0 (L)", "MAX +1.0 (R)", True
        if unit == "db" or tp in ("gain", "gain_db"):
            return -24.0, 6.0, "MIN -24 dB", "MAX +6 dB", False
        if unit == "bpm" or tp == "bpm":
            return 40.0, 220.0, "MIN 40 BPM", "MAX 220 BPM", True
        pts = list(node.payload.get("points") or ())
        vals = [float(pt.get("value", 0.0)) for pt in pts] or [0.0, 1.0]
        lo, hi = min(vals) - 1.0, max(vals) + 1.0
        return lo, hi, f"MIN {lo:g}", f"MAX {hi:g}", False

    @classmethod
    def _curve_domain(cls, node: Node) -> tuple[float, float, float]:
        """Return `(max_beat, v_min, v_max)` for displaying/editing a `curve` node."""
        pts = list(node.payload.get("points") or ())
        max_b = max(4.0, max((float(pt.get("beat", 0.0)) for pt in pts), default=4.0))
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

    def _curve_local_to_bv(self, node: Node, lx: float, ly: float) -> tuple[float, float]:
        _cx, _cy, cw, ch = self._curve_rect
        pad_l, pad_r, pad_t, pad_b = 54.0, 20.0, 18.0, 26.0
        plot_w = max(40.0, cw - pad_l - pad_r)
        plot_h = max(40.0, ch - pad_t - pad_b)
        max_b, v_min, v_max = self._curve_domain(node)
        lim_min, lim_max, _, _, hard_clamp = self._curve_bounds_meta(node)
        fx = max(0.0, min(1.0, (lx - pad_l) / plot_w))
        fy = max(0.0, min(1.0, 1.0 - (ly - pad_t) / plot_h))
        beat = round((fx * max_b) * 4.0) / 4.0
        raw_v = v_min + fy * (v_max - v_min)
        step_v = 0.5 if (v_max - v_min) > 4.0 else 0.05
        val = round(raw_v / step_v) * step_v
        if hard_clamp:
            val = max(lim_min, min(lim_max, val))
        return max(0.0, beat), round(val, 3)

    def _curve_bv_to_local(self, node: Node, beat: float, value: float) -> tuple[float, float]:
        _cx, _cy, cw, ch = self._curve_rect
        pad_l, pad_r, pad_t, pad_b = 54.0, 20.0, 18.0, 26.0
        plot_w = max(40.0, cw - pad_l - pad_r)
        plot_h = max(40.0, ch - pad_t - pad_b)
        max_b, v_min, v_max = self._curve_domain(node)
        x = pad_l + (max(0.0, min(max_b, beat)) / max(0.01, max_b)) * plot_w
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

        # Toolbar: Name + 6 1-click Presets + Point Interp / Del + Back to Track
        sc.rounded_rect(
            cx, 84, cw, 34, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        nb.button("btn_cv_back_track", "← Track", accent=C.from_hex(0x334155), rect=(cx + 6.0, 87.0, 66.0, 28.0))
        nb.text_input("curve_rename", "", value=_display_name(node), placeholder="Curve name...", rect=(cx + 78.0, 87.0, 148.0, 28.0))
        bx = cx + 232.0
        short_lbls = {"fade_in": "Fade In", "fade_out": "Fade Out", "boost": "Boost", "duck": "Duck", "pan_lr": "Pan L→R", "pan_rl": "Pan R→L"}
        for pkey, pspec in AUTOMATION_PRESETS.items():
            pw_b = 68.0 if cw >= 980.0 else 58.0
            if bx + pw_b < vw - 170.0:
                nb.button(f"btn_cv_pre_{pkey}", short_lbls.get(pkey, str(pspec["label"])), accent=C.from_hex(0x4F46E5), rect=(bx, 87.0, pw_b, 28.0))
                bx += pw_b + 4.0

        pts = list(node.payload.get("points") or ())
        sel_pt = pts[self._curve_selected_pt] if (self._curve_selected_pt is not None and 0 <= self._curve_selected_pt < len(pts)) else None
        cur_interp = str(sel_pt.get("interp", "linear")).upper() if sel_pt is not None else "LIN"
        nb.button("btn_cv_tog_interp", f"Mode: {cur_interp}", accent=C.from_hex(0x0284C7), rect=(vw - 166.0, 87.0, 84.0, 28.0))
        nb.button("btn_cv_del_pt", "× Del Pt", accent=C.from_hex(0xDC2626 if len(pts) > 1 else 0x334155), rect=(vw - 78.0, 87.0, 66.0, 28.0))

        # Main Breakpoint Canvas Card
        gx, gy, gw = cx, 124.0, cw
        gh = max(240.0, vh - gy - 62.0)
        self._curve_rect = (gx, gy + 28.0, gw, gh - 28.0)
        sc.rounded_rect(gx, gy, gw, gh, corner_radius=8, fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x334155))
        sc.rounded_rect(gx, gy, gw, 28.0, corner_radius=0, fill=C.from_hex(0x111827))
        unit = str(node.payload.get("unit") or "norm")
        sel_txt = (
            f" · Selected #{self._curve_selected_pt}: beat={float(sel_pt['beat']):g}, val={float(sel_pt['value']):g} {unit} ({cur_interp})"
            if sel_pt is not None
            else ""
        )
        sc.text(
            gx + 12.0, gy + 7.0,
            f"Curve Editor · {_display_name(node)} ({len(pts)} pts · {unit}){sel_txt} · Click=Add · Drag=Move · Right-Click=Delete",
            font_size=10.5, mono=True, color=C.from_hex(0xE2E8F0), max_width=gw - 24.0,
        )

        # Plot grid & axes
        ccx, ccy, ccw, cch = self._curve_rect
        pad_l, pad_r, pad_t, pad_b = 54.0, 20.0, 18.0, 26.0
        plot_x = ccx + pad_l
        plot_y = ccy + pad_t
        plot_w = max(40.0, ccw - pad_l - pad_r)
        plot_h = max(40.0, cch - pad_t - pad_b)
        max_b, v_min, v_max = self._curve_domain(node)
        lim_min, lim_max, min_lbl, max_lbl, _hard = self._curve_bounds_meta(node)

        sc.rounded_rect(plot_x, plot_y, plot_w, plot_h, corner_radius=4.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))

        # Horizontal value gridlines
        n_rows = 4 if abs(v_max - v_min) <= 2.0 else 6
        for ri in range(n_rows + 1):
            frac = ri / float(n_rows)
            val = v_max - frac * (v_max - v_min)
            yy = plot_y + frac * plot_h
            is_bound = (ri == 0 or ri == n_rows)
            is_zero = (not is_bound) and abs(val) < 0.05
            line_col = 0x38BDF8 if ri == 0 else (0xF59E0B if ri == n_rows else (0x475569 if is_zero else 0x172033))
            sc.rounded_rect(plot_x, yy, plot_w, 1.8 if is_bound else (1.4 if is_zero else 1.0), fill=C.from_hex(line_col))
            lbl_v = f"{val:.2f}" if abs(v_max - v_min) <= 2.0 else (f"{val:+.1f}" if abs(v_max - v_min) <= 4.0 else f"{val:+.0f}")
            sc.text(ccx + 6.0, yy - 5.0, lbl_v, font_size=9.5, mono=True, bold=is_bound, color=C.from_hex(line_col if is_bound else (0xCBD5E1 if is_zero else 0x64748B)))

        # Crisp Upper & Lower Bound badges right inside the plot so limits are unmistakable!
        sc.rounded_rect(plot_x + 8.0, plot_y + 4.0, max(96.0, len(max_lbl) * 6.8 + 18.0), 17.0, corner_radius=4.0, fill=C(12, 30, 52, 220), border_width=1.0, border_color=C.from_hex(0x38BDF8))
        sc.text(plot_x + 14.0, plot_y + 7.0, f"▲ {max_lbl}", font_size=9.2, mono=True, bold=True, color=C.from_hex(0x7DD3FC))
        sc.rounded_rect(plot_x + 8.0, plot_y + plot_h - 21.0, max(96.0, len(min_lbl) * 6.8 + 18.0), 17.0, corner_radius=4.0, fill=C(42, 26, 12, 220), border_width=1.0, border_color=C.from_hex(0xF59E0B))
        sc.text(plot_x + 14.0, plot_y + plot_h - 18.0, f"▼ {min_lbl}", font_size=9.2, mono=True, bold=True, color=C.from_hex(0xFDE68A))

        # Vertical beat gridlines
        n_beats_i = max(1, int(math.ceil(max_b)))
        beat_step_g = 1 if n_beats_i <= 16 else (2 if n_beats_i <= 32 else 4)
        for bi in range(0, n_beats_i + 1, beat_step_g):
            xx = plot_x + (float(bi) / max(0.01, max_b)) * plot_w
            sc.rounded_rect(xx, plot_y, 1.2 if bi % 4 == 0 else 1.0, plot_h, fill=C.from_hex(0x334155 if bi % 4 == 0 else 0x172033))
            sc.text(xx - 4.0, plot_y + plot_h + 6.0, f"{bi}b", font_size=9.0, mono=True, color=C.from_hex(0x64748B))

        # Curve polyline (honoring `linear` & `step`)
        poly: list[tuple[float, float]] = []
        screen_pts: list[tuple[float, float, int]] = []
        for i, pt in enumerate(pts):
            lx_p, ly_p = self._curve_bv_to_local(node, float(pt.get("beat", 0.0)), float(pt.get("value", 0.0)))
            sx_p, sy_p = ccx + lx_p, ccy + ly_p
            if i > 0 and str(pts[i - 1].get("interp", "linear")).lower() == "step":
                poly.append((sx_p, poly[-1][1]))
            poly.append((sx_p, sy_p))
            screen_pts.append((sx_p, sy_p, i))
        if len(poly) >= 2:
            sc.polyline(poly, stroke_width=2.8, color=C.from_hex(0xA855F7))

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
                sc.text(
                    sx_p + 10.0, sy_p - 12.0,
                    f"({float(pts[i]['beat']):g}b, {float(pts[i]['value']):g})",
                    font_size=9.5, mono=True, bold=True, color=C.from_hex(0x38BDF8),
                )

        sc.hit_region("curve_canvas", ccx, ccy, ccw, cch, capture_drag=True, cursor="crosshair")
