"""Phrase Editor (Piano Roll, Step Sequencer, Phrase Score) and Multi-Stave Partituuri Score Editor."""
from __future__ import annotations

from core.instrument_ranges import (
    InstrumentRangeSpec,
    PlayabilityReport,
    analyze_phrase_playability,
    resolve_instrument_range,
)
from core.vocal_clarity import analyze_vocal_clarity
from .shared import *  # noqa: F401,F403
from .step_elektron import GessoStepElektronMixin


class GessoPhraseScoreMixin(GessoStepElektronMixin):
    def _active_playability_report(
        self,
        voice: Node | None,
        notes: Sequence[Mapping[str, Any]],
        *,
        has_drum_map: bool = False,
    ) -> tuple[InstrumentRangeSpec | None, PlayabilityReport | None]:
        """Resolve non-blocking instrument pitch register & playability diagnostics."""
        if voice is None:
            return None, None
        spec = resolve_instrument_range(
            voice.payload,
            voice_label=_display_name(voice),
            has_drum_map=has_drum_map,
        )
        if spec is None:
            return None, None
        return spec, analyze_phrase_playability(notes, spec)
    def _resolve_step_lane_mode(self, phrase: Node | None, voice: Node | None) -> str:
        if self.step_lane_mode in ("kit", "scale"):
            return self.step_lane_mode
        if voice is not None:
            eng_id = str(voice.payload.get("engine_id", ""))
            if eng_id == "wasm_synth":
                cart = self._active_wasm_cartridge(voice)
                if cart is not None and cart.drum_map:
                    return "kit"
            elif eng_id == "stem_synth":
                if str((voice.payload.get("default_params") or {}).get("instrument") or "").strip().lower() == "drums":
                    return "kit"
            elif eng_id == "sampler":
                scfg = (voice.payload.get("default_params") or {}).get("sampler")
                if isinstance(scfg, Mapping) and str(scfg.get("play_mode", "slices")).strip().lower() == "slices":
                    if scfg.get("slices"):
                        return "kit"
        if phrase is not None:
            notes = list(phrase.payload.get("notes") or ())
            if notes:
                drum_hits = sum(1 for n in notes if 35 <= int(n.get("pitch", 60)) <= 54)
                if drum_hits * 2 >= len(notes):
                    return "kit"
        return "scale"

    def _step_sequencer_lanes(self, phrase: Node | None, voice: Node | None) -> list[tuple[int, str, int]]:
        """Return `(midi_pitch, label, accent_hex)` lanes top-to-bottom for the Step Sequencer (`BUG-083`)."""
        mode = self._resolve_step_lane_mode(phrase, voice)
        if mode == "kit":
            gm_colors = {36: 0xEF4444, 38: 0xF97316, 37: 0xA855F7, 39: 0xEC4899, 41: 0x0EA5E9, 43: 0x38BDF8, 45: 0x38BDF8, 47: 0x60A5FA, 48: 0x818CF8, 50: 0xA78BFA, 42: 0xFDE047, 44: 0xFACC15, 46: 0xFBBF24, 49: 0xF59E0B, 51: 0x22D3EE, 54: 0x34D399, 56: 0x2DD4BF}
            kit_palette = [0xF59E0B, 0xFBBF24, 0xFDE047, 0x34D399, 0x38BDF8, 0x818CF8, 0xA855F7, 0xEC4899, 0xF97316, 0xEF4444]
            base_kit: list[tuple[int, str, int]] | None = None
            if voice is not None:
                eng_id = str(voice.payload.get("engine_id", ""))
                if eng_id == "wasm_synth":
                    cart = self._active_wasm_cartridge(voice)
                    if cart is not None and cart.drum_map:
                        entries = sorted(((int(p), str(lbl).strip()) for p, lbl in cart.drum_map.items()), reverse=True)
                        base_kit = [(p, lbl or midi_name(p), gm_colors.get(p, kit_palette[i % len(kit_palette)])) for i, (p, lbl) in enumerate(entries)]
                elif eng_id == "sampler":
                    scfg = (voice.payload.get("default_params") or {}).get("sampler")
                    if isinstance(scfg, Mapping) and str(scfg.get("play_mode", "slices")).strip().lower() == "slices":
                        raw_sl = list(scfg.get("slices") or ())[:64]
                        if raw_sl:
                            base_p = int(scfg.get("base_pitch", 36))
                            base_kit = list(reversed([(min(127, max(0, base_p + i)), str(sl.get("label") or f"Slice {i + 1}").strip(), kit_palette[i % len(kit_palette)]) for i, sl in enumerate(raw_sl)]))
            if base_kit is None:
                gm_std = [(56, "Cowbell"), (54, "Tambourine"), (51, "Ride"), (50, "Top Tom"), (49, "Crash"), (48, "High Tom"), (47, "Hi-Mid Tom"), (46, "Open Hat"), (45, "Mid Tom"), (44, "Pedal Hat"), (43, "Low Tom"), (42, "Closed Hat"), (41, "Floor Tom"), (39, "Clap"), (38, "Snare"), (37, "Rim"), (36, "Kick")]
                base_kit = [(p, lbl, gm_colors.get(p, kit_palette[i % len(kit_palette)])) for i, (p, lbl) in enumerate(gm_std)]
                if phrase is not None and phrase.payload.get("notes"):
                    have_p = {p for p, _, _ in base_kit}
                    extras = sorted({int(nt.get("pitch", 36)) for nt in phrase.payload.get("notes") or () if 27 <= int(nt.get("pitch", 36)) <= 87 and int(nt.get("pitch", 36)) not in have_p}, reverse=True)
                    if extras:
                        base_kit = sorted(base_kit + [(p, midi_name(p), gm_colors.get(p, kit_palette[p % len(kit_palette)])) for p in extras], key=lambda x: x[0], reverse=True)
            return base_kit

        key_str = self._get_key()
        try:
            root_pc, mode_name = parse_key_signature(key_str)
        except Exception:
            root_pc, mode_name = 0, "major"
        ivs = SCALE_INTERVALS.get(mode_name, SCALE_INTERVALS["major"])
        palette = [0x38BDF8, 0x0EA5E9, 0x818CF8, 0xA855F7, 0x22C55E, 0x14B8A6, 0xF59E0B, 0x38BDF8]
        lanes: list[tuple[int, str, int]] = []
        seen_p: set[int] = set()
        for oct_n in range(2, 7):
            bm = 12 * (oct_n + 1) + root_pc
            for i, iv in enumerate(ivs):
                p = min(108, max(24, bm + iv))
                if p not in seen_p:
                    seen_p.add(p)
                    lanes.append((p, f"{midi_name(p)}", palette[i % len(palette)]))
        top_p = min(108, max(24, 12 * 8 + root_pc))
        if top_p not in seen_p:
            lanes.append((top_p, f"{midi_name(top_p)}", palette[0]))
        lanes.reverse()  # Highest pitch on top, matching Piano Roll (`BUG-094`)
        return lanes

    def _render_score_editor(self, ctx: Any, vw: float, vh: float, score: Node) -> None:
        """Dedicated Gesso GPU Multi-Stave Partituuri (`score`) Editor (`SPEC-032`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cx, cw = self._content_bounds(vw)
        compact = cw < 1100.0

        # 1. Score Toolbar
        sc.rounded_rect(
            cx, 84.0, cw, 34.0, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        score_opts = [
            (s.id, self._trunc(_display_name(s), 130.0, 10.5))
            for s in self._scores()
        ]
        s_sel_w = 112.0 if compact else 148.0
        s_ren_w = 76.0 if compact else 104.0
        s_sel_r = (cx + 6.0, 87.0, s_sel_w, 28.0)
        nb.dropdown("score_ed_sel", "Score", score_opts, value=score.id, rect=s_sel_r)
        sc.hit_region(f"node:{score.id}", *s_sel_r, capture_drag=False)

        s_ren_r = (s_sel_r[0] + s_sel_w + 5.0, 87.0, s_ren_w, 28.0)
        nb.text_input("score_rename", "", value=_display_name(score), placeholder="Score name...", rect=s_ren_r)

        bx = s_ren_r[0] + s_ren_w + 5.0
        new_sc_w = 54.0 if compact else 62.0
        nb.button("btn_new_score", "+ Sc" if compact else "+ Score", accent=C.from_hex(0x38BDF8), rect=(bx, 87.0, new_sc_w, 28.0))
        bx += new_sc_w + 5.0

        sc_key = str(score.payload.get("key") or "")
        key_opts = list(SCORE_KEY_OPTIONS)
        if sc_key and not any(k == sc_key for k, _ in key_opts):
            key_opts.insert(1, (sc_key, sc_key[:8]))
        k_w = 68.0 if compact else 74.0
        nb.dropdown("score_key_sel", "", key_opts, value=sc_key, rect=(bx, 87.0, k_w, 28.0))
        bx += k_w + 5.0

        sc_ts = self._score_time_sig(score)
        ts_opts = [(t, t) for t in TIME_SIG_PRESETS]
        if sc_ts not in TIME_SIG_PRESETS:
            ts_opts.insert(0, (sc_ts, sc_ts))
        m_w = 52.0 if compact else 56.0
        nb.dropdown("score_meter_sel", "", ts_opts, value=sc_ts, rect=(bx, 87.0, m_w, 28.0))
        bx += m_w + 5.0

        sc_bars = int(round(float(Decimal(str(score.payload.get("length_bars", 4))))))
        nb.button("btn_sc_bars_dec", "−b", accent=C.from_hex(0x334155), rect=(bx, 87.0, 24.0, 28.0))
        sc.text(bx + 27.0, 95.0, f"{sc_bars}b", font_size=10.0, mono=True, bold=True, color=C.from_hex(0xE2E8F0))
        nb.button("btn_sc_bars_inc", "+b", accent=C.from_hex(0x334155), rect=(bx + 50.0, 87.0, 24.0, 28.0))
        bx += 79.0

        mode_tab_w = 104.0 if compact else 112.0
        nb.segmented_tabs(
            "score_view_tabs",
            [("sheet", "Sheet"), ("roll", "Roll")],
            value=self.score_view_mode,
            rect=(bx, 87.0, mode_tab_w, 28.0),
        )
        bx += mode_tab_w + 5.0

        if self.score_view_mode == "roll":
            snap_v = f"{self.snap_beats:g}"
            if snap_v == "1":
                snap_v = "1.0"
            elif snap_v == "2":
                snap_v = "2.0"
            elif snap_v not in ("0.25", "0.5", "1.0", "2.0"):
                snap_v = "0.5"
            nb.dropdown(
                "score_snap_sel", "",
                [("0.25", "1/16"), ("0.5", "1/8"), ("1.0", "1/4"), ("2.0", "1/2")],
                value=snap_v,
                rect=(bx, 87.0, 56.0, 28.0),
            )
            bx += 60.0
            g_w = 72.0 if compact else 82.0
            nb.button(
                "btn_sc_ghosts",
                ("◉ Ghost" if compact else "◉ Ghosts") if self.sc_show_ghosts else ("◌ Ghost" if compact else "◌ Ghosts"),
                accent=C.from_hex(0x0284C7 if self.sc_show_ghosts else 0x334155),
                rect=(bx, 87.0, g_w, 28.0),
            )
        else:
            nb.dropdown("score_dur_sel", "", SCORE_DUR_OPTIONS, value=f"{self.score_note_dur}", rect=(bx, 87.0, 52.0, 28.0))
            bx += 56.0
            nb.button(
                "btn_sc_dot",
                "·",
                accent=C.from_hex(0x0284C7 if self.score_note_dotted else 0x334155),
                rect=(bx, 87.0, 24.0, 28.0),
            )

        # Right-aligned playback (`▶ Score`, `▶ @B<n>` In-Track Draft Context) & Score -> Track buttons
        tr_btn_w = 88.0 if compact else 96.0
        sc_play_w = 68.0 if compact else 76.0
        ctx_btn_w = 82.0 if compact else 96.0
        tr_btn_x = cx + cw - tr_btn_w - 6.0
        sc_play_x = tr_btn_x - sc_play_w - 5.0
        ctx_btn_x = sc_play_x - ctx_btn_w - 5.0

        dplan_ui = self._resolve_score_draft_plan(score=score)
        dbar_ui = dplan_ui["primary_bar"] if dplan_ui is not None else 1
        is_ctx_load = self._play_loading and self.play_mode == "track" and self.sc_draft_inject_enabled
        is_ctx_play = self.is_playing and self.play_mode == "track" and self.sc_draft_inject_enabled
        ctx_lbl = (
            "⏳ Load"
            if is_ctx_load
            else ("■ Stop" if is_ctx_play else (f"▶ @B{dbar_ui}" if compact else f"▶ Trk @B{dbar_ui}"))
        )
        nb.button(
            "btn_play_score_in_track",
            ctx_lbl,
            accent=C.from_hex(0xF59E0B if is_ctx_load else (0xEF4444 if is_ctx_play else 0x0D9488)),
            rect=(ctx_btn_x, 87.0, ctx_btn_w, 28.0),
        )

        is_sc_load = self._play_loading and self.play_mode == "score"
        is_sc_play = self.is_playing and self.play_mode == "score"
        nb.button(
            "btn_play_score",
            "⏳ Load" if is_sc_load else ("■ Stop" if is_sc_play else "▶ Score"),
            accent=C.from_hex(0xF59E0B if is_sc_load else (0xEF4444 if is_sc_play else 0x22C55E)),
            rect=(sc_play_x, 87.0, sc_play_w, 28.0),
        )
        linked_tr = next(
            (
                t for t in g.nodes(kind="track")
                if t.is_derived
                and getattr(t.origin, "command", "") == "score.to_track"
                and getattr(t.origin, "inputs", {}).get("score") == (score.id,)
            ),
            None,
        )
        sc_q_cnt = self.render_queue_count()
        linked_rendering = False
        if linked_tr is not None:
            for cl in linked_tr.payload.get("clips") or ():
                cid_s = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                if cid_s and self.render_node_status(cid_s) is not None:
                    linked_rendering = True
                    break
        if linked_rendering or sc_q_cnt > 0:
            tr_btn_lbl, tr_btn_col = f"◌ Queue ({sc_q_cnt})", 0x7C3AED
        elif linked_tr is not None and g.is_stale(linked_tr.id):
            tr_btn_lbl, tr_btn_col = "↻ Sync Track", 0xD97706
        elif linked_tr is not None:
            tr_btn_lbl, tr_btn_col = "✓ Track", 0x0284C7
        else:
            tr_btn_lbl, tr_btn_col = "✦ → Track", 0xA855F7
        nb.button(
            "btn_score_to_track",
            tr_btn_lbl,
            accent=C.from_hex(tr_btn_col),
            rect=(tr_btn_x, 87.0, tr_btn_w, 28.0),
        )

        # 2. Selected Staff Inspector Bar (`y = 122..156`)
        staves = list(score.payload.get("staves") or [])
        if staves and (
            not self._sc_selected_staff_id
            or not any(str(s.get("staff_id")) == self._sc_selected_staff_id for s in staves)
        ):
            self._sc_selected_staff_id = str(staves[0]["staff_id"])
        elif not staves:
            self._sc_selected_staff_id = None
        sel_st = next((s for s in staves if str(s.get("staff_id")) == self._sc_selected_staff_id), None)

        iy = 122.0
        ih = 34.0
        sc.rounded_rect(
            cx, iy, cw, ih, corner_radius=7,
            fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        nb.button("btn_sc_add_staff", "+ Staff", accent=C.from_hex(0x0EA5E9), rect=(cx + 6.0, iy + 3.0, 64.0, 28.0))

        ix = cx + 76.0
        if sel_st is not None:
            ph_opts = [(p.id, self._trunc(_display_name(p), 120.0, 10.5)) for p in self._phrases()]
            vc_opts = [("", "(Guide)")] + [(v.id, self._trunc(_display_name(v), 120.0, 10.5)) for v in self._voices()]
            ch_val = str(sel_st.get("channel") or "").strip()
            pw_sel = 136.0 if compact else 164.0
            vw_sel = 136.0 if compact else 164.0
            cw_in = 96.0 if compact else 116.0
            nb.dropdown("sc_staff_phrase_sel", "Phrase", ph_opts, value=str(sel_st.get("phrase_id", "")), rect=(ix, iy + 3.0, pw_sel, 28.0))
            ix += pw_sel + 5.0
            nb.dropdown("sc_staff_voice_sel", "Voice", vc_opts, value=str(sel_st.get("voice_id", "")), rect=(ix, iy + 3.0, vw_sel, 28.0))
            ix += vw_sel + 5.0
            nb.dropdown("sc_staff_clef_sel", "Clef", SCORE_CLEF_OPTIONS, value=str(sel_st.get("clef", "auto")), rect=(ix, iy + 3.0, 88.0, 28.0))
            ix += 93.0
            sc.text(ix + 2.0, iy + 10.0, "Ch", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            ix += 22.0
            nb.text_input("sc_staff_channel_in", "", value=ch_val, placeholder="auto", rect=(ix, iy + 3.0, cw_in, 28.0))
            ix += cw_in + 6.0
            pid_sel = str(sel_st.get("phrase_id", ""))
            if pid_sel in g and g.get(pid_sel).is_derived:
                nb.button("btn_sc_thaw_staff", "Thaw ƒ", accent=C.from_hex(0xF59E0B), rect=(ix, iy + 3.0, 62.0, 28.0))
                ix += 68.0
        else:
            sc.text(ix + 6.0, iy + 10.0, "No staves yet — click + Staff to add a Phrase + Voice", font_size=11.0, color=C.from_hex(0x94A3B8))

        # Bar-Scoped Key Modulation control (`Mod B<n>`) right before Zoom controls (`SPEC-060`)
        sc_bars_max = max(1, int(round(float(Decimal(str(score.payload.get("length_bars", 4)))))))
        self._sc_mod_bar = max(1, min(sc_bars_max, int(getattr(self, "_sc_mod_bar", 1))))
        mod_w = 162.0
        mod_x = cx + cw - 124.0 - mod_w
        if mod_x >= ix + 4.0:
            kc_map = {int(e["bar"]): str(e["key"]) for e in (score.payload.get("key_changes") or ()) if isinstance(e, Mapping) and e.get("key")}
            cur_mod_k = kc_map.get(self._sc_mod_bar, "")
            nb.button("btn_sc_mod_bar_dec", "<", accent=C.from_hex(0x334155), rect=(mod_x, iy + 3.0, 20.0, 28.0))
            sc.text(
                mod_x + 23.0, iy + 10.0, f"B{self._sc_mod_bar}",
                font_size=10.0, mono=True, bold=bool(cur_mod_k),
                color=C.from_hex(0xC084FC if cur_mod_k else 0x94A3B8),
            )
            nb.button("btn_sc_mod_bar_inc", ">", accent=C.from_hex(0x334155), rect=(mod_x + 50.0, iy + 3.0, 20.0, 28.0))
            mod_opts = [("", "Mod…")] + [(k, lbl) for k, lbl in SCORE_KEY_OPTIONS if k]
            if cur_mod_k and not any(k == cur_mod_k for k, _ in mod_opts):
                mod_opts.insert(1, (cur_mod_k, cur_mod_k[:8]))
            nb.dropdown("sc_mod_key_sel", "", mod_opts, value=cur_mod_k, rect=(mod_x + 74.0, iy + 3.0, 86.0, 28.0))

        # Zoom controls on right edge of Inspector bar
        sc.text(cx + cw - 118.0, iy + 10.0, f"{self.sc_px_per_beat:.0f}px", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.button("btn_sc_zoom_out", "−", accent=C.from_hex(0x475569), rect=(cx + cw - 74.0, iy + 3.0, 32.0, 28.0))
        nb.button("btn_sc_zoom_in", "+", accent=C.from_hex(0x475569), rect=(cx + cw - 38.0, iy + 3.0, 32.0, 28.0))

        # 3. Multi-Stave Vertically Beat-Aligned Engraving Canvas
        sy = iy + ih + 6.0
        sh = max(220.0, vh - sy - 42.0)
        self._sc_rect = (cx, sy, cw, sh)
        sc.rounded_rect(
            cx, sy, cw, sh, corner_radius=8,
            fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x334155),
        )

        eff_key = self._score_key(score)
        total_beats = self._score_total_beats(score)
        bpb = beats_per_bar(sc_ts)
        total_bars = max(1, int(math.ceil(total_beats / max(0.25, bpb))))
        if self.score_view_mode == "roll":
            self._render_score_piano_roll_body(
                ctx,
                score,
                staves,
                sel_st,
                cx=cx,
                cw=cw,
                sy=sy,
                sh=sh,
                eff_key=eff_key,
                sc_ts=sc_ts,
                total_beats=total_beats,
                bpb=bpb,
                total_bars=total_bars,
            )
            return
        line_gap = 8.5

        # Pre-engrave every staff so we know shared header width & total vertical height
        pre_items: list[dict[str, Any]] = []
        shared_header_w = 72.0
        palette = [0x38BDF8, 0xA855F7, 0x22C55E, 0xF59E0B, 0xEC4899, 0x14B8A6]

        for idx, st in enumerate(staves):
            pid = str(st.get("phrase_id", ""))
            vid = str(st.get("voice_id", ""))
            pnode = g.get(pid) if (pid in g and g.get(pid).kind == "phrase") else None
            vnode = g.get(vid) if (vid in g and g.get(vid).kind == "voice") else None
            p_notes = list(pnode.payload.get("notes") or []) if pnode else []
            lyr_txt = self._phrase_lyrics(pnode) if pnode else ""
            syls = syllabify_text(lyr_txt) if lyr_txt.strip() else None
            eng = engrave_phrase_to_measures(
                p_notes,
                length_bars=float(total_bars),
                time_sig=sc_ts,
                key=eff_key,
                clef=str(st.get("clef", "auto")),
                voice_payload=(vnode.payload if vnode else None),
                syllables=syls,
                rhythm_grid=(pnode.metadata.get("rhythm_grid") if pnode is not None else None),
                key_changes=score.payload.get("key_changes"),
            )
            shared_header_w = max(shared_header_w, compute_staff_header_width(eng, line_gap))
            has_lyr = bool(syls)
            row_h = max(92.0, recommended_staff_height(eng.clef, line_gap, has_lyrics=has_lyr))
            pre_items.append(
                {
                    "idx": idx,
                    "staff": st,
                    "phrase": pnode,
                    "voice": vnode,
                    "engraved": eng,
                    "height": row_h,
                    "color": palette[idx % len(palette)],
                }
            )

        self._sc_content_h = sum(it["height"] for it in pre_items) + 12.0
        vis_h = max(80.0, sh - SC_HSCROLL_H)
        self._set_sc_scroll_y(self.sc_scroll_y)
        need_vscroll = self._sc_content_h > vis_h + 1.0
        vscroll_w = SC_VSCROLL_W if need_vscroll else 0.0
        staff_area_x = cx + SC_RAIL_W
        staff_area_w = max(140.0, cw - SC_RAIL_W - vscroll_w)
        self._sc_shared_measure_x0 = staff_area_x + shared_header_w
        self._sc_shared_measure_w = max(60.0, staff_area_w - shared_header_w)
        self._set_sc_left_beat(self.sc_left_beat)

        self._sc_staff_renders = []

        # Clip scrollable multi-stave viewport
        sc.push_clip(cx + 1.0, sy + 1.0, cw - 2.0 - vscroll_w, vis_h - 2.0)
        cur_y = sy + 4.0 - self.sc_scroll_y
        first_visible_top: float | None = None
        last_visible_bot: float | None = None

        for it in pre_items:
            row_h = float(it["height"])
            row_top = cur_y
            row_bot = cur_y + row_h
            cur_y = row_bot

            if row_bot < sy or row_top > sy + vis_h:
                continue

            st = it["staff"]
            sid = str(st["staff_id"])
            pnode: Node | None = it["phrase"]
            vnode: Node | None = it["voice"]
            eng: EngravedStaff = it["engraved"]
            is_sel = sid == self._sc_selected_staff_id
            is_der = pnode is not None and pnode.is_derived
            is_muted = bool(st.get("mute"))
            is_solo = bool(st.get("solo"))

            # Left Staff Rail Card (`cx .. cx + SC_RAIL_W`)
            rail_fill = 0x132038 if is_sel else 0x0E1627
            rail_bdr = 0x38BDF8 if is_sel else 0x1E293B
            sc.rounded_rect(
                cx + 3.0, row_top + 2.0, SC_RAIL_W - 6.0, row_h - 4.0, corner_radius=6.0,
                fill=C.from_hex(rail_fill), border_width=1.2 if is_sel else 0.8, border_color=C.from_hex(rail_bdr),
            )
            sc.rounded_rect(cx + 5.0, row_top + 6.0, 4.0, max(12.0, row_h - 12.0), corner_radius=2.0, fill=C.from_hex(it["color"]))

            lbl_raw = str(st.get("label") or "").strip() or (
                _display_name(vnode) if vnode else (_display_name(pnode) if pnode else sid)
            )
            pre_lbl = ("ƒ " if is_der else "") + lbl_raw
            sc.text(
                cx + 14.0, row_top + 8.0,
                self._trunc(pre_lbl, SC_RAIL_W - 26.0, 11.0, bold=True),
                font_size=11.0, bold=True, color=C.from_hex(0xFBBF24 if is_der else 0xF8FAFC),
            )
            sub_p = _display_name(pnode) if pnode else "?"
            sub_v = _display_name(vnode) if vnode else "Guide"
            ch_disp = str(st.get("channel") or "").strip() or "auto"
            sc.text(
                cx + 14.0, row_top + 24.0,
                self._trunc(f"{sub_p} → {sub_v}", SC_RAIL_W - 24.0, 9.5, mono=True),
                font_size=9.5, mono=True, color=C.from_hex(0x94A3B8),
            )
            sc.text(
                cx + 14.0, row_top + 68.0,
                self._trunc(f"Mix Ch: {ch_disp}", SC_RAIL_W - 24.0, 9.0, mono=True),
                font_size=9.0, mono=True, color=C.from_hex(0x38BDF8 if ch_disp != "auto" else 0x64748B),
            )

            # Rail row hit region (below title, above micro buttons)
            sc.hit_region(f"sc_staff_row:{sid}", cx + 3.0, row_top + 2.0, SC_RAIL_W - 6.0, 40.0, capture_drag=False, cursor="pointer")

            # Compact Staff Controls: Clef pill + M / S / ↑ / ↓ / ✎ / ×
            ctrl_y = row_top + 44.0
            clef_short = {"treble": "Tr", "bass": "Bs", "grand": "Gr", "percussion": "Pc"}.get(eng.clef, "Tr")
            sc.rounded_rect(cx + 14.0, ctrl_y, 24.0, 20.0, corner_radius=4.0, fill=C.from_hex(0x1E293B))
            sc.text(cx + 18.0, ctrl_y + 4.0, clef_short, font_size=9.5, mono=True, bold=True, color=C.from_hex(0xCBD5E1))

            micro_btns = [
                (f"sc_staff_mute:{sid}", "M", 0xDC2626 if is_muted else 0x1E293B, 0xF8FAFC if is_muted else 0x94A3B8, 22.0),
                (f"sc_staff_solo:{sid}", "S", 0xD97706 if is_solo else 0x1E293B, 0xF8FAFC if is_solo else 0x94A3B8, 22.0),
                (f"sc_staff_up:{sid}", "↑", 0x1E293B, 0xCBD5E1, 20.0),
                (f"sc_staff_down:{sid}", "↓", 0x1E293B, 0xCBD5E1, 20.0),
                (f"sc_staff_open:{sid}", "✎", 0x1E293B, 0x38BDF8, 22.0),
                (f"sc_staff_del:{sid}", "×", 0x1E293B, 0xF87171, 20.0),
            ]
            mbx = cx + 42.0
            for mrid, mlbl, mbg, mfg, mw_b in micro_btns:
                sc.rounded_rect(mbx, ctrl_y, mw_b, 20.0, corner_radius=4.0, fill=C.from_hex(mbg), border_width=0.6, border_color=C.from_hex(0x334155))
                sc.text(mbx + 6.0, ctrl_y + 4.0, mlbl, font_size=10.0, mono=True, bold=True, color=C.from_hex(mfg))
                sc.hit_region(mrid, mbx, ctrl_y, mw_b, 20.0, capture_drag=False, cursor="pointer")
                mbx += mw_b + 3.0

            # Right Engraved Staff
            sout = draw_engraved_staff(
                sc,
                C,
                eng,
                staff_area_x,
                row_top,
                staff_area_w,
                row_h,
                left_beat=self.sc_left_beat,
                px_per_beat=self.sc_px_per_beat,
                line_gap=line_gap,
                selected_note_indices=(self.selected_note_indices if is_sel else ()),
                is_derived=is_der,
                phrase_id=(pnode.id if pnode else ""),
                staff_id=sid,
                show_bar_numbers=(it["idx"] == 0),
                header_w_override=shared_header_w,
                accent_hex=(0x64748B if is_muted else 0xF8FAFC),
            )
            # Subtle horizontal divider between staves
            sc.rounded_rect(cx + 4.0, row_bot - 1.0, cw - 8.0 - vscroll_w, 1.0, fill=C.from_hex(0x162033))

            if first_visible_top is None and sout.sub_staves:
                first_visible_top = sout.sub_staves[0].step_to_y(8)
            if sout.sub_staves:
                last_visible_bot = sout.sub_staves[-1].step_to_y(0)

            self._sc_staff_renders.append(
                {
                    "staff_id": sid,
                    "phrase_id": (pnode.id if pnode else ""),
                    "engraved": eng,
                    "out": sout,
                    "top_y": row_top,
                    "height": row_h,
                    "editable": bool(pnode and pnode.is_editable),
                }
            )

        # Continuous vertical system barlines connecting all visible staves!
        if len(pre_items) >= 2 and first_visible_top is not None and last_visible_bot is not None:
            sys_h = max(1.0, last_visible_bot - first_visible_top)
            # Left system brace bar
            sc.rounded_rect(staff_area_x + 7.5, first_visible_top, 2.2, sys_h, fill=C.from_hex(0x94A3B8))
            sc.push_clip(self._sc_shared_measure_x0, sy, self._sc_shared_measure_w, vis_h)
            for b_i in range(1, total_bars):
                bx_bar = self._sc_shared_measure_x0 + (b_i * bpb - self.sc_left_beat) * self.sc_px_per_beat
                if self._sc_shared_measure_x0 <= bx_bar <= self._sc_shared_measure_x0 + self._sc_shared_measure_w:
                    sc.rounded_rect(bx_bar - 0.5, first_visible_top, 1.0, sys_h, fill=C.from_hex(0x334155))
            sc.pop_clip()

        sc.pop_clip()

        # Interactive hit region over the multi-stave notation area
        sc.hit_region(
            "score_canvas",
            staff_area_x, sy, staff_area_w, vis_h,
            capture_drag=True, capture_wheel=True, cursor="pointer",
        )

        # Horizontal scrollbar (`score_hscroll`)
        hs_y = sy + sh - SC_HSCROLL_H
        sc.rounded_rect(self._sc_shared_measure_x0, hs_y, self._sc_shared_measure_w, SC_HSCROLL_H, fill=C.from_hex(0x0A101E))
        vis_b = max(1.0, self._sc_shared_measure_w / max(8.0, self.sc_px_per_beat))
        max_l = max(0.0, total_beats - vis_b + 1.0)
        frac_w = min(1.0, vis_b / max(1.0, total_beats + 1.0))
        thumb_w = max(32.0, self._sc_shared_measure_w * frac_w)
        thumb_x = self._sc_shared_measure_x0 + (
            (self.sc_left_beat / max_l) * max(0.0, self._sc_shared_measure_w - thumb_w) if max_l > 1e-4 else 0.0
        )
        sc.rounded_rect(thumb_x, hs_y + 2.0, thumb_w, SC_HSCROLL_H - 4.0, corner_radius=4.0, fill=C.from_hex(0x38BDF8 if max_l > 1e-4 else 0x334155))
        sc.hit_region("score_hscroll", self._sc_shared_measure_x0, hs_y, self._sc_shared_measure_w, SC_HSCROLL_H, capture_drag=True, capture_wheel=True, cursor="pointer")

        # Vertical scrollbar (`score_vscroll`) when staves overflow
        if need_vscroll:
            vs_x = cx + cw - SC_VSCROLL_W
            sc.rounded_rect(vs_x, sy, SC_VSCROLL_W, vis_h, fill=C.from_hex(0x0A101E))
            th_v = max(28.0, vis_h * (vis_h / max(1.0, self._sc_content_h)))
            ty_v = sy + (self.sc_scroll_y / max(1.0, self._sc_max_scroll_y())) * max(0.0, vis_h - th_v)
            sc.rounded_rect(vs_x + 2.0, ty_v, SC_VSCROLL_W - 4.0, th_v, corner_radius=3.0, fill=C.from_hex(0x38BDF8))
            sc.hit_region("score_vscroll", vs_x, sy, SC_VSCROLL_W, vis_h, capture_drag=True, capture_wheel=True, cursor="pointer")

        # Footer hint
        sc.text(
            cx + 10.0, sy + sh + 6.0,
            f"Partituuri ({len(staves)} staves · {eff_key} · {sc_ts})  ·  Click staff: Add/Select/Drag note  ·  Right-click: Delete/Menu  ·  Space: Polyphonic Preview",
            font_size=10.0, mono=True, color=C.from_hex(0x64748B),
        )

    def _render_phrase_score_body(
        self,
        ctx: Any,
        px: float,
        py: float,
        pw: float,
        ph: float,
        phrase: Node | None,
        voice: Node | None,
        notes: list[dict[str, Any]],
        length_bars: float,
        lyrics_text: str,
    ) -> None:
        """Render the Sheet Music Notation view inside single-Phrase Editor (`Piano | Steps | Score`, `SPEC-032`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color

        # Header controls for Score view (Clef, Duration, Dotted, Bars, Zoom)
        nb.dropdown(
            "phrase_score_clef_sel", "", SCORE_CLEF_OPTIONS, value=self.phrase_score_clef,
            rect=(px + pw - 344.0, py + 3.0, 68.0, 22.0),
        )
        nb.dropdown(
            "phrase_score_dur_sel", "", SCORE_DUR_OPTIONS, value=f"{self.score_note_dur}",
            rect=(px + pw - 272.0, py + 3.0, 52.0, 22.0),
        )
        nb.button(
            "btn_phrase_score_dot", "·",
            accent=C.from_hex(0x0284C7 if self.score_note_dotted else 0x334155),
            rect=(px + pw - 216.0, py + 3.0, 22.0, 22.0),
        )
        nb.button("btn_pr_bars_dec", "−b", accent=C.from_hex(0x334155), rect=(px + pw - 190.0, py + 3.0, 26.0, 22.0))
        nb.button("btn_pr_bars_inc", "+b", accent=C.from_hex(0x334155), rect=(px + pw - 160.0, py + 3.0, 26.0, 22.0))
        nb.button("btn_pr_zoom_out", "−", accent=C.from_hex(0x475569), rect=(px + pw - 128.0, py + 3.0, 34.0, 22.0))
        nb.button("btn_pr_zoom_in", "+", accent=C.from_hex(0x475569), rect=(px + pw - 90.0, py + 3.0, 34.0, 22.0))
        sc.text(px + pw - 50.0, py + 7.0, f"{self.pr_px_per_beat:.0f}px", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))

        ts = self._phrase_time_sig(phrase)
        key_str = self._get_key()
        syls = syllabify_text(lyrics_text) if lyrics_text.strip() else None
        eng = engrave_phrase_to_measures(
            notes,
            length_bars=length_bars,
            time_sig=ts,
            key=key_str,
            clef=self.phrase_score_clef,
            voice_payload=(voice.payload if voice else None),
            syllables=syls,
            rhythm_grid=(phrase.metadata.get("rhythm_grid") if phrase is not None else None),
            key_changes=(phrase.payload.get("key_changes") if phrase is not None else None),
        )
        self._phrase_score_engraved = eng

        footer_h = 20.0
        body_y = py + PR_HEADER_H
        body_h = max(140.0, ph - PR_HEADER_H - PR_HSCROLL_H - footer_h)
        line_gap = 10.5 if eng.clef != "grand" else 9.0
        px_beat = max(36.0, self.pr_px_per_beat * 1.15)
        self._set_pr_left_beat(self.pr_left_beat)

        sout = draw_engraved_staff(
            sc,
            C,
            eng,
            px + 1.0,
            body_y,
            pw - 2.0,
            body_h,
            left_beat=self.pr_left_beat,
            px_per_beat=px_beat,
            line_gap=line_gap,
            selected_note_indices=self.selected_note_indices,
            is_derived=bool(phrase is not None and phrase.is_derived),
            phrase_id=(phrase.id if phrase else ""),
            show_bar_numbers=True,
        )
        self._phrase_score_out = sout

        sc.hit_region(
            "phrase_score_canvas",
            px + 1.0, body_y, pw - 2.0, body_h,
            capture_drag=True, capture_wheel=True, cursor="pointer",
        )

        # Horizontal scrollbar (`piano_roll_hscroll`)
        hs_y = body_y + body_h
        total_b = max(1.0, eng.total_beats)
        vis_b = max(1.0, sout.measure_w / max(8.0, px_beat))
        max_l = max(0.0, total_b - vis_b + 1.0)
        sc.rounded_rect(sout.measure_x0, hs_y, sout.measure_w, PR_HSCROLL_H, fill=C.from_hex(0x0A101E))
        frac_w = min(1.0, vis_b / max(1.0, total_b + 1.0))
        tw = max(30.0, sout.measure_w * frac_w)
        tx = sout.measure_x0 + ((self.pr_left_beat / max_l) * max(0.0, sout.measure_w - tw) if max_l > 1e-4 else 0.0)
        sc.rounded_rect(tx, hs_y + 2.0, tw, PR_HSCROLL_H - 4.0, corner_radius=4.0, fill=C.from_hex(0x38BDF8 if max_l > 1e-4 else 0x334155))
        sc.hit_region("piano_roll_hscroll", sout.measure_x0, hs_y, sout.measure_w, PR_HSCROLL_H, capture_drag=True, capture_wheel=True, cursor="pointer")

        # Footer hint
        sc.text(
            px + 10.0, hs_y + PR_HSCROLL_H + 3.0,
            self._trunc(
                f"Score ({eng.clef} · {key_str} · {ts})  ·  Click: Add/Select  ·  Drag: Move  ·  R-Click: Delete",
                pw - 20.0, 9.5, mono=True,
            ),
            font_size=9.5, mono=True, color=C.from_hex(0x64748B),
        )

    def _render_piano_roll_grid(
        self,
        ctx: Any,
        px: float,
        py: float,
        pw: float,
        ph: float,
        phrase: Node | None,
        notes: list[dict[str, Any]],
        report: Any,
        inst_spec: InstrumentRangeSpec | None = None,
        play_rep: PlayabilityReport | None = None,
    ) -> None:
        sc = ctx.screen
        C = self.gesso.Color
        total_beats = self._pr_total_beats()
        self._set_pr_left_beat(self.pr_left_beat)
        grid_y0 = py + PR_HEADER_H + PR_RULER_H
        grid_h = self._pr_grid_h()
        row_h = max(12.0, grid_h / VISIBLE_PITCH_ROWS)
        in_scale = parse_scale_pcs(self._get_key())
        mask_node = self._active_mask_phrase(phrase)
        drum_map = self._active_drum_map()
        cur_vid = self.selected_voice_id
        if drum_map:
            if cur_vid != self._last_drum_framed_voice_id:
                self._auto_frame_drum_map()
                self._last_drum_framed_voice_id = cur_vid
        else:
            self._last_drum_framed_voice_id = None
        rg_raw = phrase.metadata.get("rhythm_grid") if phrase is not None else None
        rg = normalize_rhythm_grid(rg_raw) if isinstance(rg_raw, Mapping) else None
        has_custom_grid = rg is not None and not is_default_grid(rg)
        grid_x = px + KEY_RAIL_W
        grid_w = max(40.0, pw - KEY_RAIL_W - PR_VSCROLL_W)
        ts = self._phrase_time_sig(phrase)
        bpb = beats_per_bar(ts)

        # --- Interactive Moldable Hierarchical Grid Ruler (`PR_RULER_H = 18px`, `SPEC-041`) ---
        ruler_y = py + PR_HEADER_H
        sc.rounded_rect(px + 1, ruler_y, pw - 2, PR_RULER_H, fill=C.from_hex(0x0D1526))
        sc.rounded_rect(px + 1, ruler_y + PR_RULER_H - 1.0, pw - 2, 1.0, fill=C.from_hex(0x1E293B))
        grid_badge_txt = "GRID*" if has_custom_grid else "GRID"
        sc.text(
            px + 6, ruler_y + 4.0,
            grid_badge_txt, font_size=8.8, mono=True, bold=has_custom_grid,
            color=C.from_hex(0xFBBF24 if has_custom_grid else 0x64748B),
        )
        sc.hit_region("pr_grid_badge", px + 1, ruler_y, KEY_RAIL_W - 2, PR_RULER_H, capture_drag=False, cursor="pointer")
        sc.push_clip(grid_x, ruler_y, grid_w - 1, PR_RULER_H)
        # Selected beat/span highlight on ruler
        if self._pr_grid_sel is not None:
            sx0 = max(grid_x, grid_x + (self._pr_grid_sel[0] - self.pr_left_beat) * self.pr_px_per_beat)
            sx1 = min(px + pw, grid_x + (self._pr_grid_sel[1] - self.pr_left_beat) * self.pr_px_per_beat)
            if sx1 > sx0 + 1.0:
                sc.rounded_rect(
                    sx0, ruler_y + 1.0, sx1 - sx0, PR_RULER_H - 3.0, corner_radius=3.0,
                    fill=C(56, 189, 248, 70), border_width=1.0, border_color=C.from_hex(0x38BDF8),
                )
        # Bar numbers & beat ticks on ruler (core region; tails drawn cleanly by `_draw_pr_tail_ruler`)
        core_beats = self._pr_core_beats()
        tail_beats = self._phrase_tail_beats(phrase)
        ruler_end_b = (core_beats - 1e-4) if tail_beats > 1e-6 else (total_beats + 0.01)
        pr_kcs = list(phrase.payload.get("key_changes") or []) if phrase is not None else []
        pr_kc_by_bar = {int(e["bar"]): str(e["key"]) for e in pr_kcs if isinstance(e, Mapping) and e.get("key")}
        pr_total_bars = max(1, int(math.ceil(core_beats / max(0.25, bpb))))
        pr_key_regions = compute_key_change_regions(pr_total_bars, self._get_key(), pr_kcs)
        self._draw_pr_tail_ruler(
            sc, C, phrase, grid_x=grid_x, ruler_y=ruler_y, px=px, pw=pw,
        )
        bar_idx = max(0, int(math.floor(self.pr_left_beat / max(0.25, bpb))))
        while True:
            b_start = bar_idx * bpb
            if b_start > ruler_end_b:
                break
            bx_bar = grid_x + (b_start - self.pr_left_beat) * self.pr_px_per_beat
            if bx_bar > px + pw:
                break
            kc_k = pr_kc_by_bar.get(bar_idx + 1)
            if bx_bar >= grid_x - 2.0:
                sc.rounded_rect(bx_bar, ruler_y, 1.5, PR_RULER_H, fill=C.from_hex(0xC084FC if kc_k else 0x475569))
                if kc_k:
                    short_k = kc_k.replace(" major", " maj").replace(" minor", " min")
                    b_lbl = f"B{bar_idx + 1} · {short_k}"
                    pill_w = min(max(44.0, len(b_lbl) * 5.5 + 8.0), max(36.0, bpb * self.pr_px_per_beat - 4.0))
                    sc.rounded_rect(
                        bx_bar + 2.0, ruler_y + 2.0, pill_w, PR_RULER_H - 4.0, corner_radius=3.0,
                        fill=C(168, 85, 247, 78), border_width=0.9, border_color=C.from_hex(0xC084FC),
                    )
                    sc.text(
                        bx_bar + 5.0, ruler_y + 3.5,
                        self._trunc(b_lbl, pill_w - 6.0, 8.5, mono=True),
                        font_size=8.5, mono=True, bold=True, color=C.from_hex(0xF3E8FF),
                    )
                else:
                    b_lbl = f"B1 {ts}" if bar_idx == 0 else f"B{bar_idx + 1}"
                    sc.text(bx_bar + 3.0, ruler_y + 4.0, b_lbl, font_size=8.5, mono=True, color=C.from_hex(0x94A3B8))
            b_i = 1.0
            while b_i < bpb - 1e-4:
                bx_b = grid_x + (b_start + b_i - self.pr_left_beat) * self.pr_px_per_beat
                if grid_x <= bx_b <= px + pw:
                    sc.rounded_rect(bx_b, ruler_y + PR_RULER_H - 6.0, 1.0, 5.0, fill=C.from_hex(0x334155))
                b_i += 1.0
            bar_idx += 1

        # Custom span pills (`÷3`, `÷5`, `3:2`, `Sw66`, `3+3+2`) + draggable swing divider handle on ruler
        pr_min_b = -self._phrase_lead_beats(phrase)
        if rg is not None:
            for sp_b in list_ruler_badges(rg, total_beats, min_beat=pr_min_b):
                rx0 = grid_x + (sp_b.start - self.pr_left_beat) * self.pr_px_per_beat
                rx1 = grid_x + (sp_b.end - self.pr_left_beat) * self.pr_px_per_beat
                if rx1 < grid_x or rx0 > px + pw:
                    continue
                cx0 = max(grid_x, rx0)
                cx1 = min(px + pw, rx1)
                if cx1 - cx0 >= 12.0:
                    sc.rounded_rect(
                        cx0 + 1.0, ruler_y + 2.0, cx1 - cx0 - 2.0, PR_RULER_H - 4.0, corner_radius=3.0,
                        fill=C(108, 48, 12, 232), border_width=1.0, border_color=C.from_hex(0xF59E0B),
                    )
                    lbl_s = f"÷{sp_b.label}" if sp_b.label.isdigit() else sp_b.label
                    sc.text(
                        cx0 + 4.0, ruler_y + 3.5,
                        self._trunc(lbl_s, max(10.0, cx1 - cx0 - 8.0), 8.5, mono=True),
                        font_size=8.5, mono=True, bold=True, color=C.from_hex(0xFEF3C7),
                    )
                    if sp_b.div == 2 and sp_b.ratios and len(sp_b.ratios) == 2:
                        r0, r1 = sp_b.ratios
                        sb_div = sp_b.start + (sp_b.end - sp_b.start) * (r0 / max(1e-6, r0 + r1))
                        dx = grid_x + (sb_div - self.pr_left_beat) * self.pr_px_per_beat
                        if grid_x <= dx <= px + pw:
                            sc.rounded_rect(dx - 2.0, ruler_y + 2.0, 4.0, PR_RULER_H - 4.0, corner_radius=1.5, fill=C.from_hex(0xFBBF24))
        sc.pop_clip()
        sc.hit_region(
            "pr_grid_ruler", grid_x, ruler_y, grid_w, PR_RULER_H,
            capture_drag=True, hover_events=bool(getattr(self, "_pr_cut_mode", False)), cursor="ew-resize",
        )

        # Precompute horizontal per-bar key regions for Piano Roll scale shading (`SPEC-060`)
        pr_key_segs: list[tuple[float, float, set[int]]] = []
        if pr_kcs:
            for r_b0, r_b1, r_ki in pr_key_regions:
                sx0 = max(grid_x, grid_x + (r_b0 * bpb - self.pr_left_beat) * self.pr_px_per_beat)
                sx1 = min(grid_x + grid_w, grid_x + (r_b1 * bpb - self.pr_left_beat) * self.pr_px_per_beat)
                if sx1 > sx0 + 0.5:
                    pr_key_segs.append((sx0, sx1, parse_scale_pcs(r_ki.key)))
            if pr_key_segs and pr_key_segs[0][0] > grid_x + 0.5:
                pr_key_segs.insert(0, (grid_x, pr_key_segs[0][0], parse_scale_pcs(pr_key_regions[0][2].key)))
            if pr_key_segs and pr_key_segs[-1][1] < grid_x + grid_w - 0.5:
                pr_key_segs.append((pr_key_segs[-1][1], grid_x + grid_w, parse_scale_pcs(pr_key_regions[-1][2].key)))
        if not pr_key_segs:
            pr_key_segs = [(grid_x, grid_x + grid_w, in_scale)]

        sc.push_clip(px + 1, grid_y0, pw - 2, grid_h)
        for r in range(VISIBLE_PITCH_ROWS):
            pitch = self.pr_top_pitch - r
            ry = grid_y0 + r * row_h
            pc = pitch % 12
            is_black = pc in BLACK_PCS
            in_key = pc in in_scale
            drum_lbl = drum_map.get(pitch)
            is_oor = (
                inst_spec is not None
                and not drum_lbl
                and (pitch < inst_spec.min_pitch or pitch > inst_spec.max_pitch)
            )
            is_ext = (
                inst_spec is not None
                and not drum_lbl
                and not is_oor
                and (pitch < inst_spec.comfort_min or pitch > inst_spec.comfort_max)
            )
            is_range_edge = (
                inst_spec is not None
                and not drum_lbl
                and pitch in (inst_spec.min_pitch, inst_spec.comfort_max, inst_spec.max_pitch)
            )
            if drum_lbl:
                key_fill = 0x2D1F4B
            elif is_oor:
                key_fill = 0x2B1019 if is_black else 0x3D1522
            elif is_ext:
                key_fill = 0x2A2013 if is_black else 0x3A2C18
            else:
                key_fill = 0x1E293B if is_black else 0x334155
            sc.rounded_rect(
                px + 1, ry, KEY_RAIL_W - 2, row_h - 1,
                fill=C.from_hex(key_fill),
            )
            self._draw_pr_key_rail_modal_pip(sc, C, px=px, ry=ry, row_h=row_h, pitch=pitch, key_str=self._get_key(), drum_lbl=drum_lbl)
            if drum_lbl:
                sc.text(
                    px + 4, ry + max(1.0, (row_h - 10.0) * 0.4),
                    self._trunc(drum_lbl, KEY_RAIL_W - 8.0, 9.0, mono=True),
                    font_size=9.0, mono=True, bold=True, color=C.from_hex(0xFDE047),
                )
            elif is_range_edge or pc == 0 or r % 3 == 0:
                if is_oor:
                    key_txt_col = 0x9F6B7A
                elif inst_spec is not None and pitch == inst_spec.min_pitch:
                    key_txt_col = 0xFDA4AF
                elif inst_spec is not None and pitch in (inst_spec.comfort_max, inst_spec.max_pitch):
                    key_txt_col = 0xFCD34D
                elif pc == 0:
                    key_txt_col = 0x38BDF8
                else:
                    key_txt_col = 0xCBD5E1
                sc.text(
                    px + 6, ry + max(1.0, (row_h - 10.0) * 0.4),
                    midi_name(pitch), font_size=10.0, mono=True, bold=is_range_edge,
                    color=C.from_hex(key_txt_col),
                )
            if is_oor:
                sc.rounded_rect(grid_x, ry, grid_w, row_h - 1, fill=C.from_hex(0x160A10 if is_black else 0x1D0D15))
            elif mask_node is not None:
                sc.rounded_rect(grid_x, ry, grid_w, row_h - 1, fill=C.from_hex(0x060A14 if is_black else 0x080D1A))
            elif drum_lbl:
                sc.rounded_rect(grid_x, ry, grid_w, row_h - 1, fill=C.from_hex(0x18132B))
            else:
                for sx0, sx1, seg_pcs in pr_key_segs:
                    seg_in_k = pc in seg_pcs
                    if is_ext:
                        rc = C.from_hex(0x17141F if seg_in_k else 0x110F18)
                    else:
                        rc = C.from_hex(0x132036 if (seg_in_k and not is_black) else (0x0E1728 if seg_in_k else 0x090F1C))
                    sc.rounded_rect(sx0, ry, max(1.0, sx1 - sx0), row_h - 1, fill=rc)

        # Non-blocking register boundary hairlines (physical floor/ceiling in rose, comfort ceiling in amber)
        if inst_spec is not None and not drum_map:
            r_min = self.pr_top_pitch - inst_spec.min_pitch
            if 0 <= r_min < VISIBLE_PITCH_ROWS:
                y_floor = grid_y0 + (r_min + 1) * row_h - 1.5
                sc.rounded_rect(px + 1, y_floor, pw - 2, 1.8, fill=C(244, 63, 94, 190))
            r_max = self.pr_top_pitch - inst_spec.max_pitch
            if 0 <= r_max < VISIBLE_PITCH_ROWS:
                y_ceil = grid_y0 + r_max * row_h
                sc.rounded_rect(px + 1, y_ceil, pw - 2, 1.8, fill=C(244, 63, 94, 190))
            if inst_spec.comfort_max < inst_spec.max_pitch:
                r_cmax = self.pr_top_pitch - inst_spec.comfort_max
                if 0 <= r_cmax < VISIBLE_PITCH_ROWS:
                    y_cmax = grid_y0 + r_cmax * row_h
                    sc.rounded_rect(px + 1, y_cmax, pw - 2, 1.3, fill=C(245, 158, 11, 135))
            if inst_spec.comfort_min > inst_spec.min_pitch:
                r_cmin = self.pr_top_pitch - inst_spec.comfort_min
                if 0 <= r_cmin < VISIBLE_PITCH_ROWS:
                    y_cmin = grid_y0 + (r_cmin + 1) * row_h - 1.2
                    sc.rounded_rect(px + 1, y_cmin, pw - 2, 1.2, fill=C(245, 158, 11, 120))

        sc.push_clip(grid_x, grid_y0, grid_w - 1, grid_h)
        # Subtle warm amber highlight over custom tuplet / weighted rhythm cells (`SPEC-041`)
        if has_custom_grid and rg is not None:
            for gc in resolve_grid_cells(rg, total_beats, beats_per_bar=bpb):
                if not (gc.is_tuplet or gc.is_weighted or gc.depth > 0):
                    continue
                cx0 = max(grid_x, grid_x + (gc.start - self.pr_left_beat) * self.pr_px_per_beat)
                cx1 = min(px + pw, grid_x + (gc.end - self.pr_left_beat) * self.pr_px_per_beat)
                if cx1 > cx0 + 1.0:
                    sc.rounded_rect(
                        cx0, grid_y0, cx1 - cx0, grid_h,
                        fill=C(245, 158, 11, 22 if gc.depth > 0 else 14),
                    )
        mask_enriched_spans: list[dict[str, Any]] = []
        mask_total_b = 0.0
        if mask_node is not None:
            mask_enriched_spans, mask_total_b = self._draw_pr_mask_tone_roles(
                sc, C, mask_node=mask_node, key_str=self._get_key(),
                grid_x=grid_x, grid_y0=grid_y0, grid_w=grid_w, row_h=row_h,
                px=px, pw=pw, total_beats=total_beats, visible_rows=VISIBLE_PITCH_ROWS,
            )
        # Hierarchical vertical grid lines from `core/rhythm_grid.py` (`SPEC-041` + `BUG-074` Front/Back Tails)
        if has_custom_grid and rg is not None:
            for gl in resolve_grid_lines(rg, total_beats, beats_per_bar=bpb, min_beat=pr_min_b):
                bx = grid_x + (gl.beat - self.pr_left_beat) * self.pr_px_per_beat
                if bx < grid_x - 2.0 or bx > px + pw + 1.0:
                    continue
                if gl.level == "bar":
                    sc.rounded_rect(bx, grid_y0, 1.5, grid_h, fill=C.from_hex(0x334155))
                elif gl.level == "beat":
                    sc.rounded_rect(bx, grid_y0, 1.0, grid_h, fill=C.from_hex(0x253248))
                elif gl.level == "primary":
                    sc.rounded_rect(
                        bx, grid_y0, 1.0, grid_h,
                        fill=C(245, 158, 11, 88) if gl.is_custom else C.from_hex(0x162033),
                    )
                else:
                    sc.rounded_rect(bx, grid_y0, 0.8, grid_h, fill=C(56, 189, 248, 80))
        else:
            b_step = beat_subdivision(ts)
            bar_idx = max(0, int(math.floor(self.pr_left_beat / max(0.25, bpb))))
            while True:
                b_start = bar_idx * bpb
                if b_start > total_beats + 0.01:
                    break
                bx_bar = grid_x + (b_start - self.pr_left_beat) * self.pr_px_per_beat
                if bx_bar > px + pw:
                    break
                if bx_bar >= grid_x - 2.0:
                    sc.rounded_rect(bx_bar, grid_y0, 1.5, grid_h, fill=C.from_hex(0x334155))
                sub = b_step
                while sub < bpb - 1e-4:
                    bx_s = grid_x + (b_start + sub - self.pr_left_beat) * self.pr_px_per_beat
                    if grid_x <= bx_s <= px + pw:
                        sc.rounded_rect(bx_s, grid_y0, 1.0, grid_h, fill=C.from_hex(0x1E293B))
                    sub += b_step
                bar_idx += 1

        # Front & Back Tail zones + Bar-1 / Core-End anchor lines (`SPEC-052`)
        for kc_bar in pr_kc_by_bar:
            if kc_bar > 1:
                kx_b = grid_x + ((kc_bar - 1) * bpb - self.pr_left_beat) * self.pr_px_per_beat
                if grid_x <= kx_b <= px + pw:
                    sc.rounded_rect(kx_b - 0.5, grid_y0, 2.2, grid_h, fill=C.from_hex(0xC084FC))
        self._draw_pr_tail_grid(
            sc, C, phrase, grid_x=grid_x, grid_y0=grid_y0, grid_h=grid_h, px=px, pw=pw,
        )

        # Previous-phrase final-bar ghost notes (`SPEC-051`) + Revolver Track sibling ghosts (`SPEC-063`)
        self._draw_prev_phrase_ghost_notes(
            sc, C, phrase, grid_x=grid_x, grid_y0=grid_y0, row_h=row_h, bpb=bpb, px=px, pw=pw,
        )
        self._render_phrase_track_ctx_ghosts(
            sc, phrase, grid_x=grid_x, grid_y=grid_y0, grid_w=grid_w, grid_h=grid_h, row_h=row_h,
        )

        # Polymetric Elektron ghost notes (`lane_lengths`) so 5/16 & 7/16 lanes dance visibly across Piano Roll!
        ll_map = dict(phrase.payload.get("lane_lengths") or {}) if phrase is not None else {}
        if ll_map and notes:
            from core.step_seq import expand_polymetric_notes

            seed_keys = {(int(n.get("pitch", 60)), round(float(n.get("start_beat", 0.0)), 4)) for n in notes}
            for gn in expand_polymetric_notes(notes, core_beats=core_beats, lane_lengths=ll_map):
                gp = int(gn.get("pitch", 60))
                gs = float(gn.get("start_beat", 0.0))
                if (gp, round(gs, 4)) in seed_keys:
                    continue
                grow = self.pr_top_pitch - gp
                if not (0 <= grow < VISIBLE_PITCH_ROWS):
                    continue
                gx_g = grid_x + (gs - self.pr_left_beat) * self.pr_px_per_beat
                gw_g = max(8.0, _note_dur(gn) * self.pr_px_per_beat)
                if gx_g + gw_g < grid_x or gx_g > px + pw:
                    continue
                gy_g = grid_y0 + grow * row_h + 1.5
                gh_g = max(5.0, row_h - 4.0)
                if gp in drum_map and _note_dur(gn) <= 0.35:
                    dr = max(4.5, min(7.0, gh_g * 0.48))
                    cx_d, cy_d = gx_g + dr, gy_g + gh_g * 0.5
                    sc.polygon([(cx_d, cy_d - dr), (cx_d + dr, cy_d), (cx_d, cy_d + dr), (cx_d - dr, cy_d)], fill=C(56, 189, 248, 56), stroke_width=1.1, stroke_color=C(56, 189, 248, 150))
                else:
                    sc.rounded_rect(gx_g, gy_g, gw_g, gh_g, corner_radius=3.0, fill=C(56, 189, 248, 44), border_width=1.0, border_color=C(56, 189, 248, 135))

        sorted_note_order = sorted(
            range(len(notes)),
            key=lambda i: (float(notes[i].get("start_beat", 0.0)), int(notes[i].get("pitch", 60))),
        )
        syl_by_note_idx: dict[int, tuple[str, bool]] = {}
        for rank, orig_idx in enumerate(sorted_note_order):
            if rank < len(report.pairs):
                pr = report.pairs[rank]
                syl_by_note_idx[orig_idx] = (pr.syllable, pr.is_melisma_extension)
            else:
                explicit_syl = str(notes[orig_idx].get("syllable", "")).strip()
                if explicit_syl:
                    syl_by_note_idx[orig_idx] = (explicit_syl, False)

        for idx, nt in enumerate(notes):
            pitch = int(nt.get("pitch", 60))
            row = self.pr_top_pitch - pitch
            if not (0 <= row < VISIBLE_PITCH_ROWS):
                continue
            nx = grid_x + (float(nt.get("start_beat", 0.0)) - self.pr_left_beat) * self.pr_px_per_beat
            nw = max(10.0, _note_dur(nt) * self.pr_px_per_beat)
            if nx + nw < grid_x or nx > px + pw:
                continue
            ny = grid_y0 + row * row_h + 1.0
            nh = max(6.0, row_h - 3.0)
            is_sel = idx in self.selected_note_indices
            shells = list(nt.get("shells") or [])
            badges = note_shell_badges(shells)
            tone_role = (
                self._pr_note_tone_role(
                    enriched_spans=mask_enriched_spans,
                    mask_total=mask_total_b,
                    start_beat=float(nt.get("start_beat", 0.0)),
                    pitch=pitch,
                    key_str=self._get_key(),
                )
                if mask_node is not None
                else None
            )
            play_sev = play_rep.note_severity.get(idx) if play_rep is not None else None
            if play_sev == "impossible":
                # Non-blocking realism alert: out-of-range pitch or unplayable violin double/multi-stop
                base_col = 0xE11D48 if is_sel else 0xBE123C
                bdr_default = 0xFB7185
            elif phrase is not None and phrase.is_derived:
                base_col = 0xD97706
                bdr_default = 0xFCD34D
            elif tone_role == "modal_color":
                # Characteristic modal color tone (e.g. Dorian 6, Lydian #4, Phrygian b2)
                base_col = 0x22D3EE if is_sel else 0x0891B2
                bdr_default = 0xA5F3FC
            elif tone_role == "tension":
                # In-scale non-chord tension (9th / 11th / 13th)
                base_col = 0xFBBF24 if is_sel else 0xD97706
                bdr_default = 0xFDE68A
            elif tone_role == "outside":
                # Chromatic outside passing/blue tone
                base_col = 0xA855F7 if is_sel else 0x9333EA
                bdr_default = 0xE9D5FF
            elif float(nt.get("start_beat", 0.0)) < -1e-6:
                # Front Tail (pickup / anacrusis) note — teal tint (`SPEC-052`)
                base_col = 0x14B8A6 if is_sel else 0x0D9488
                bdr_default = 0x5EEAD4
            elif tail_beats > 1e-6 and float(nt.get("start_beat", 0.0)) >= core_beats - 1e-6:
                # Back Tail (overhang / turnaround) note — amber tint (`SPEC-052`)
                base_col = 0xF59E0B if is_sel else 0xD97706
                bdr_default = 0xFDE68A
            else:
                base_col = 0x0EA5E9 if is_sel else 0x0284C7
                bdr_default = 0x7DD3FC
            if play_sev == "impossible":
                bdr_w = 2.0
                bdr_hex = 0xFFE4E6 if is_sel else 0xFB7185
            elif play_sev == "warn":
                bdr_w = 1.8
                bdr_hex = 0xF8FAFC if is_sel else 0xF59E0B
            else:
                bdr_w = 1.8 if (is_sel or shells) else 1.0
                bdr_hex = 0xF8FAFC if is_sel else (0xFDE047 if shells else bdr_default)
            is_drum_diamond = (pitch in drum_map) and (_note_dur(nt) <= 0.35)
            if is_drum_diamond:
                dr = max(5.0, min(8.0, nh * 0.50))
                cx_d, cy_d = nx + dr, ny + nh * 0.5
                sc.polygon(
                    [(cx_d, cy_d - dr), (cx_d + dr, cy_d), (cx_d, cy_d + dr), (cx_d - dr, cy_d)],
                    fill=C.from_hex(0x38BDF8 if is_sel else 0xF59E0B),
                    stroke_width=1.6 if is_sel else 1.2,
                    stroke_color=C.from_hex(0xF8FAFC if is_sel else 0xFEF08A),
                )
            else:
                sc.rounded_rect(
                    nx, ny, nw, nh, corner_radius=4.0,
                    fill=C.from_hex(base_col),
                    border_width=bdr_w,
                    border_color=C.from_hex(bdr_hex),
                )
            # Elektron P-Lock (`P`) and Hit Probability (`%`) mini-badges right on Piano Roll notes!
            has_pl = bool(nt.get("p_locks"))
            prob_raw = nt.get("prob")
            has_prob = prob_raw is not None and float(Decimal(str(prob_raw))) < 0.999
            if has_pl:
                px_b = (nx + 16.0) if is_drum_diamond else (nx + nw - 11.0)
                sc.rounded_rect(px_b, ny + 1.0, 9.5, min(11.0, nh - 1.0), corner_radius=2.0, fill=C.from_hex(0xF59E0B))
                sc.text(px_b + 1.8, ny + 1.5, "P", font_size=7.8, mono=True, bold=True, color=C.from_hex(0x0B1220))
            if has_prob:
                pct_s = f"{int(round(float(Decimal(str(prob_raw))) * 100))}%"
                prob_x = (nx + (27.0 if has_pl else 16.0)) if is_drum_diamond else max(nx + 3.0, nx + nw - (34.0 if has_pl else 24.0))
                sc.text(prob_x, ny + 1.5, pct_s, font_size=7.8, mono=True, bold=True, color=C.from_hex(0xFDE047))
            syl_info = syl_by_note_idx.get(idx)
            play_prefix = "! " if play_sev == "impossible" else ("~ " if play_sev == "warn" else "")
            badge_prefix = f"{play_prefix}{badges} " if badges else play_prefix
            note_lbl_base = drum_map.get(pitch) or midi_name(pitch)
            if is_drum_diamond:
                pass
            elif syl_info is not None and nw >= 20.0:
                syl_raw, is_mel = syl_info
                syl_txt = f"~{syl_raw}" if is_mel else syl_raw
                full_lbl = f"{badge_prefix}{syl_txt} · {note_lbl_base}" if nw >= 68.0 else f"{badge_prefix}{syl_txt}"
                max_ch = max(2, int((nw - 6.0) // 6.2))
                shown_lbl = full_lbl if len(full_lbl) <= max_ch else full_lbl[: max(1, max_ch - 1)] + "…"
                sc.text(
                    nx + 4.0, ny + max(0.0, (nh - 10.0) * 0.35),
                    shown_lbl, font_size=10.0, mono=True, bold=True,
                    color=C.from_hex(0xFFE4E6 if play_sev == "impossible" else (0xFDE68A if play_sev == "warn" else (0xE2E8F0 if is_mel else 0xFEF08A))),
                )
            elif nw >= 20.0:
                lbl_txt = f"{badge_prefix}{note_lbl_base}" if nw >= 38.0 else (play_prefix.strip() + (badges or note_lbl_base))
                max_ch = max(2, int((nw - 6.0) // 6.0))
                shown_lbl = lbl_txt if len(lbl_txt) <= max_ch else lbl_txt[: max(1, max_ch - 1)] + "…"
                sc.text(
                    nx + 4.0, ny + max(0.0, (nh - 10.0) * 0.35),
                    shown_lbl, font_size=10.0, mono=True, bold=True,
                    color=C.from_hex(0xFFE4E6 if play_sev == "impossible" else (0xFDE68A if play_sev == "warn" else (0xFDE047 if (pitch in drum_map) else (0xFEF08A if badges else 0xF8FAFC)))),
                )

            # Zero-collision Slide Curves & Draggable Diamond Handles — rendered ONLY for notes wearing `slide` shell!
            sl_sh = find_note_shell(shells, "slide")
            if sl_sh is not None:
                coords = self._slide_handle_coords(nt, row_h, grid_h)
                if coords is not None:
                    (hin_x, hin_y), (hout_x, hout_y), kin_x, kout_x, mid_y = coords
                    gx0 = px
                    gy0 = grid_y0
                    dur_b = _note_dur(nt)
                    in_st = float(sl_sh.get("in_st", 0.0))
                    out_st = float(sl_sh.get("out_st", 0.0))
                    # Lead-in smooth glide curve (cyan)
                    if abs(in_st) > 0.01 and kin_x > hin_x + 1.0:
                        in_pts: list[tuple[float, float]] = []
                        in_b = max(0.01, float(sl_sh.get("in_beats", 0.25)))
                        for si in range(8):
                            u = si / 7.0
                            off_st = slide_pitch_offset_st(
                                {"in_st": in_st, "in_beats": in_b, "out_st": 0.0, "out_beats": 0.0, "curve": sl_sh.get("curve", "smooth")},
                                u * in_b, max(dur_b, in_b), sec_per_beat=1.0,
                            )
                            px_s = gx0 + hin_x + u * (kin_x - hin_x)
                            py_s = gy0 + max(5.0, min(grid_h - 5.0, mid_y - off_st * row_h))
                            in_pts.append((px_s, py_s))
                        sc.polyline(in_pts, stroke_width=2.4, color=C.from_hex(0x38BDF8))
                    # Tail-out smooth glide curve (amber/coral)
                    if abs(out_st) > 0.01 and hout_x > kout_x + 1.0:
                        out_pts: list[tuple[float, float]] = []
                        out_b = max(0.01, float(sl_sh.get("out_beats", 0.25)))
                        for si in range(8):
                            u = si / 7.0
                            off_st = slide_pitch_offset_st(
                                {"in_st": 0.0, "in_beats": 0.0, "out_st": out_st, "out_beats": out_b, "curve": sl_sh.get("curve", "smooth")},
                                max(dur_b, out_b) - (1.0 - u) * out_b, max(dur_b, out_b), sec_per_beat=1.0,
                            )
                            px_s = gx0 + kout_x + u * (hout_x - kout_x)
                            py_s = gy0 + max(5.0, min(grid_h - 5.0, mid_y - off_st * row_h))
                            out_pts.append((px_s, py_s))
                        sc.polyline(out_pts, stroke_width=2.4, color=C.from_hex(0xFB923C))
                    # Draggable diamond handles at start (cyan) and end (amber)
                    r_h = 5.5 if is_sel else 4.5
                    for hx, hy, hcol in ((gx0 + hin_x, gy0 + hin_y, 0x38BDF8), (gx0 + hout_x, gy0 + hout_y, 0xFB923C)):
                        sc.polygon(
                            [(hx, hy - r_h), (hx + r_h, hy), (hx, hy + r_h), (hx - r_h, hy)],
                            fill=C.from_hex(hcol),
                            stroke_width=1.4,
                            stroke_color=C.from_hex(0xF8FAFC),
                        )
        # Live MIDI recording preview notes (`SPEC-049` / `BUG-061`)
        if self._midi_session is not None and phrase is not None and self._midi_session.phrase_id == phrase.id:
            _in_ci, _clk, cur_mb = self._midi_rec_turnaround_state()
            for mn in self._midi_session.preview_notes(cur_mb):
                mp = int(mn["pitch"])
                mrow = self.pr_top_pitch - mp
                if 0 <= mrow < VISIBLE_PITCH_ROWS:
                    mnx = grid_x + (float(mn["start_beat"]) - self.pr_left_beat) * self.pr_px_per_beat
                    mnw = max(8.0, float(mn["dur_beats"]) * self.pr_px_per_beat)
                    mny = grid_y0 + mrow * row_h + 1.5
                    if mnx + mnw >= grid_x and mnx <= grid_x + grid_w:
                        sc.rounded_rect(
                            mnx, mny, mnw, max(6.0, row_h - 3.0), corner_radius=4.0,
                            fill=C(244, 63, 94, 215), border_width=1.2, border_color=C.from_hex(0xFDA4AF),
                        )
        if self._pr_marquee is not None:
            mx0 = px + min(self._pr_marquee["x0"], self._pr_marquee["x1"])
            my0 = grid_y0 + min(self._pr_marquee["y0"], self._pr_marquee["y1"])
            mw0 = abs(self._pr_marquee["x1"] - self._pr_marquee["x0"])
            mh0 = abs(self._pr_marquee["y1"] - self._pr_marquee["y0"])
            sc.rounded_rect(
                mx0, my0, max(2.0, mw0), max(2.0, mh0), corner_radius=3.0,
                fill=C(56, 189, 248, 48), border_width=1.2, border_color=C.from_hex(0x38BDF8),
            )
        self._render_phrase_cut_guide(sc, C, phrase, grid_x, grid_y0, grid_w, grid_h)
        self._draw_pr_counterpoint_overlay(
            sc, C, phrase, notes=notes, grid_x=grid_x, grid_y0=grid_y0,
            grid_w=grid_w, grid_h=grid_h, row_h=row_h, bpb=bpb,
        )
        sc.pop_clip()
        sc.pop_clip()
        self._draw_pr_tone_role_legend(
            sc, C, px=px, py=py, pw=pw, grid_y0=grid_y0,
            mask_active=(mask_node is not None), key_str=self._get_key(),
        )
        self._draw_pr_selected_chord_pill(sc, C, px=px, py=py, pw=pw, grid_y0=grid_y0, notes=notes, mask_active=(mask_node is not None), is_drum=bool(drum_map))

        hs_y = grid_y0 + grid_h
        sc.rounded_rect(px + 1, hs_y, pw - 2, PR_HSCROLL_H, fill=C.from_hex(0x0A101E))
        sc.text(
            px + 6, hs_y + 1,
            f"b{self.pr_left_beat:.1f}", font_size=8.5, mono=True, color=C.from_hex(0x64748B),
        )
        vis_beats = self._pr_visible_beats()
        min_b = self._pr_min_beat()
        span_beats = max(0.01, total_beats - min_b)
        max_travel_b = max(0.0, span_beats - vis_beats)
        frac_w = min(1.0, vis_beats / span_beats)
        thumb_w = max(28.0, (grid_w - 4.0) * frac_w)
        max_travel = max(0.0, (grid_w - 4.0) - thumb_w)
        thumb_x = grid_x + 2.0 + (
            0.0 if max_travel_b <= 1e-6 else max(0.0, min(1.0, (self.pr_left_beat - min_b) / max_travel_b)) * max_travel
        )
        thumb_col = 0x38BDF8 if (self._pr_hscroll_drag or max_travel_b > 1e-6) else 0x1E293B
        sc.rounded_rect(
            thumb_x, hs_y + 2.0, thumb_w, PR_HSCROLL_H - 4.0, corner_radius=3.0,
            fill=C.from_hex(thumb_col),
        )

        sc.hit_region(
            "piano_roll", px, grid_y0, pw - PR_VSCROLL_W, grid_h,
            capture_drag=True, capture_wheel=True,
            hover_events=bool(getattr(self, "_pr_cut_mode", False)),
            cursor="crosshair",
        )
        self._render_pr_vscroll(sc, C, px, pw, grid_y0, grid_h, notes)
        sc.hit_region(
            "piano_roll_hscroll", grid_x, hs_y, grid_w, PR_HSCROLL_H,
            capture_drag=True, capture_wheel=True, cursor="pointer",
        )

    def _render_phrase_editor(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        phrase = self._active_phrase()
        voice = self._active_voice()

        # Composer Toolbar (adapts cleanly whether Left DAG Outliner Rail is open or collapsed)
        cx, cw = self._content_bounds(vw)
        compact = cw < 1100.0
        sc.rounded_rect(
            cx, 84, cw, 34, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        phrase_opts = [
            (p.id, (_display_name(p)[:14] + "…") if len(_display_name(p)) > 15 else _display_name(p))
            for p in self._phrases()
        ]
        p_w = 114.0 if compact else 190.0
        ren_w = 76.0 if compact else 120.0
        new_w = 46.0 if compact else 72.0
        key_w = 38.0 if compact else 76.0
        gen_w = 50.0 if compact else 74.0
        p_sel_rect = (cx + 6.0, 87.0, p_w, 28.0)
        nb.dropdown("phrase_sel", "Phrase", phrase_opts, value=phrase.id if phrase else "", rect=p_sel_rect)
        if phrase is not None:
            sc.hit_region(f"node:{phrase.id}", *p_sel_rect, capture_drag=False)

        p_ren_rect = (p_sel_rect[0] + p_w + 5.0, 87.0, ren_w, 28.0)
        nb.text_input(
            "phrase_rename", "",
            value=_display_name(phrase) if phrase else "",
            placeholder="Rename...", rect=p_ren_rect,
        )
        new_x = p_ren_rect[0] + ren_w + 5.0
        key_x = new_x + new_w + 5.0
        gen_x = key_x + key_w + 5.0
        for wid, lbl, acc, rect in [
            ("btn_new_phrase", "+ Phrase" if not compact else "+ New", 0x38BDF8, (new_x, 87.0, new_w, 28.0)),
            ("btn_detect_key", "Key→#key" if not compact else "Key", 0x818CF8, (key_x, 87.0, key_w, 28.0)),
            ("btn_open_compose", "ƒ Gen", 0x0284C7 if self.show_compose else 0x0EA5E9, (gen_x, 87.0, gen_w, 28.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        voice_opts = [
            (v.id, (_display_name(v)[:16] + "…") if len(_display_name(v)) > 17 else _display_name(v))
            for v in self._voices()
        ]
        v_w = 142.0 if compact else 196.0
        snap_w = 70.0 if compact else 86.0
        v_rect = (vw - 298.0 - snap_w - 6.0 - v_w, 87.0, v_w, 28.0)
        cont_x = gen_x + gen_w + 5.0
        cont_w = 50.0 if compact else 54.0
        if phrase is not None and cont_x + cont_w + 6.0 <= v_rect[0]:
            nb.button("btn_pr_continue", "→Cont" if compact else "→ Cont", accent=C.from_hex(0x0D9488), rect=(cont_x, 87.0, cont_w, 28.0))
        cut_x = cont_x + cont_w + 5.0
        if phrase is not None and not phrase.is_editable:
            thaw_w = min(52.0 if compact else 76.0, max(0.0, v_rect[0] - cut_x - 6.0))
            if thaw_w >= 36.0:
                nb.button("btn_thaw_phrase", "Thaw" if thaw_w < 70.0 else "Thaw Copy", accent=C.from_hex(0xF59E0B), rect=(cut_x, 87.0, thaw_w, 28.0))
                cut_x += thaw_w + 5.0
        self._render_phrase_cut_button(nb, C, phrase, cut_x, 87.0, v_rect[0])
        nb.dropdown("voice_sel", "Voice", voice_opts, value=voice.id if voice else "", rect=v_rect)
        if voice is not None:
            sc.hit_region(f"node:{voice.id}", *v_rect, capture_drag=False)

        snap_r = (vw - 298.0 - snap_w, 87.0, snap_w, 28.0)
        rg_cur = self._active_rhythm_grid(phrase)
        if rg_cur is not None and rg_cur.get("default_ratios") is not None and rg_cur["default_subdiv"] == 2:
            snap_val = "swing66"
        elif rg_cur is not None and rg_cur["default_subdiv"] == 3:
            snap_val = "1/8T"
        elif rg_cur is not None and rg_cur["default_subdiv"] == 6:
            snap_val = "1/16T"
        else:
            snap_val = f"{self.snap_beats:g}"
            if snap_val not in ("0.25", "0.5", "1", "2"):
                snap_val = "0.5"
            elif snap_val == "1":
                snap_val = "1.0"
            elif snap_val == "2":
                snap_val = "2.0"
        nb.dropdown(
            "snap_sel", "Snap" if not compact else "",
            [
                ("0.25", "1/16"),
                ("0.5", "1/8"),
                ("1/8T", "1/8T"),
                ("1/16T", "1/16T"),
                ("swing66", "Sw66"),
                ("1.0", "1/4"),
                ("2.0", "1/2"),
            ],
            value=snap_val, rect=snap_r,
        )
        seed_node = self._ensure_seed_node()
        seed_derived = seed_node.is_derived
        seed_box = (vw - 292.0, 86.0, 74.0, 30.0)
        sc.rounded_rect(
            *seed_box, corner_radius=5,
            fill=C.from_hex(0x1E1B12 if seed_derived else 0x0F172A),
            border_width=1.0,
            border_color=C.from_hex(0xF59E0B if seed_derived else 0x334155),
        )
        sc.text(
            vw - 288.0, 95.0,
            "ƒ#" if seed_derived else "#",
            font_size=10.0, mono=True, bold=seed_derived,
            color=C.from_hex(0xFBBF24 if seed_derived else 0x94A3B8),
        )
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

        # --- Piano Roll / Step Sequencer Card ---
        px, py, pw, ph = self._pr_geometry(vw, vh)
        active_mask_pr = self._active_mask_phrase(phrase)
        sc.rounded_rect(
            px, py, pw, ph, corner_radius=8,
            fill=C.from_hex(0x0B1220), border_width=1.4 if active_mask_pr is not None else 1.2,
            border_color=C.from_hex(0x10B981 if active_mask_pr is not None else 0x334155),
        )
        sc.rounded_rect(px, py, pw, PR_HEADER_H, corner_radius=0, fill=C.from_hex(0x111827))
        length_bars = float(phrase.payload.get("length_bars", 4.0)) if phrase else 4.0
        notes = list(phrase.payload.get("notes") or []) if phrase else []
        lyrics_text = self._phrase_lyrics(phrase) if phrase else ""
        report = align_lyrics_to_notes(lyrics_text, notes)
        derived_mark = " · ƒ DERIVED" if (phrase is not None and phrase.is_derived) else ""
        inst_spec, play_rep = self._active_playability_report(
            voice, notes, has_drum_map=bool(self._active_drum_map()),
        )

        # Sync phrase-saved `view_mode` (`piano` | `steps` | `score`) when switching phrases or via Undo/Redo
        if phrase is not None:
            saved_vm = str(phrase.payload.get("view_mode") or "piano").strip().lower()
            if saved_vm not in ("piano", "steps", "score"):
                saved_vm = "piano"
            prev_pid = getattr(self, "_pr_synced_view_pid", None)
            prev_saved = getattr(self, "_pr_synced_view_saved", None)
            if phrase.id != prev_pid:
                self._pr_synced_view_pid = phrase.id
                self._pr_synced_view_saved = saved_vm
                if prev_pid is not None or saved_vm != "piano":
                    self.phrase_view_mode = saved_vm
            elif saved_vm != prev_saved:
                self._pr_synced_view_saved = saved_vm
                self.phrase_view_mode = saved_vm

        # View Mode Toggle: Piano Roll | Step Sequencer | Sheet Music (`SPEC-022` / `SPEC-032`) + Meter Selector (`WRK-027`)
        nb.segmented_tabs(
            "phrase_view_tabs",
            [("piano", "Piano"), ("steps", "Steps"), ("score", "Sheet")],
            value=self.phrase_view_mode,
            rect=(px + 6.0, py + 3.0, 156.0, 22.0),
        )
        pr_ts = self._phrase_time_sig(phrase)
        if bool(getattr(self, "_pr_meter_custom_mode", False)):
            nb.text_input(
                "phrase_meter_custom_in", "",
                value=str(getattr(self, "_pr_meter_custom_str", pr_ts) or pr_ts),
                placeholder="11/8",
                rect=(px + 166.0, py + 3.0, 56.0, 22.0),
            )
        else:
            pr_m_opts = [(ts, ts) for ts in TIME_SIG_PRESETS]
            if pr_ts not in TIME_SIG_PRESETS:
                pr_m_opts.insert(0, (pr_ts, pr_ts))
            pr_m_opts.append(("__custom__", "Custom…"))
            nb.dropdown("phrase_meter_sel", "", pr_m_opts, value=pr_ts, rect=(px + 166.0, py + 3.0, 56.0, 22.0))

        if self.phrase_view_mode == "steps":
            sc.text(
                px + 228, py + 7,
                self._trunc(f"{len(notes)}n · {length_bars:.0f}b{derived_mark}", max(60.0, pw - 552.0), 10.5),
                font_size=10.5, bold=True, color=C.from_hex(0xFBBF24 if derived_mark else 0xE2E8F0),
            )
            self._render_step_sequencer_body(ctx, px, py, pw, ph, phrase, voice, notes, length_bars)
        elif self.phrase_view_mode == "score":
            sc.text(
                px + 228, py + 7,
                self._trunc(f"{len(notes)}n · {length_bars:.0f}b{derived_mark}", max(60.0, pw - 578.0), 10.5),
                font_size=10.5, bold=True, color=C.from_hex(0xFBBF24 if derived_mark else 0xE2E8F0),
            )
            self._render_phrase_score_body(ctx, px, py, pw, ph, phrase, voice, notes, length_bars, lyrics_text)
        else:
            # Phrase Mask Selector ("Fraasimaski" — `SPEC-037` + `SPEC-088` `♫ Context`):
            mask_opts = self._phrase_mask_dropdown_options(phrase)
            cur_mask_val = active_mask_pr.id if active_mask_pr is not None else "off"
            mask_enforced = self._active_mask_enforced(phrase)
            right_ctrl_x = px + pw - (
                324.0 if self._pr_grid_sel is not None
                else (336.0 if pw >= 690.0 else (256.0 if pw >= 560.0 else 152.0))
            )
            max_mask_w = max(72.0, right_ctrl_x - (px + 272.0 if active_mask_pr is not None else px + 232.0))
            mask_w = min(max_mask_w, 96.0 if (self._pr_grid_sel is not None and active_mask_pr is not None) else (108.0 if self._pr_grid_sel is not None else 134.0))
            nb.dropdown("pr_mask_sel", "", mask_opts, value=cur_mask_val, rect=(px + 226.0, py + 3.0, mask_w, 22.0))
            hdr_info_x = px + 230.0 + mask_w
            if active_mask_pr is not None:
                nb.button(
                    "btn_pr_mask_enforce",
                    "Lock" if mask_enforced else "Free",
                    accent=C.from_hex(0x059669 if mask_enforced else 0x7C3AED),
                    rect=(px + 229.0 + mask_w, py + 3.0, 36.0, 22.0),
                )
                hdr_info_x = px + 269.0 + mask_w
            rem_hdr_w = right_ctrl_x - hdr_info_x
            if rem_hdr_w >= 48.0:
                if self._pr_grid_sel is not None:
                    g_lbl = f"Grid [{self._pr_grid_sel[0]:g}..{self._pr_grid_sel[1]:g}b]"
                    sc.text(hdr_info_x, py + 7, self._trunc(g_lbl, rem_hdr_w, 10.0), font_size=10.0, bold=True, color=C.from_hex(0x38BDF8))
                elif play_rep is not None and (play_rep.impossible_count > 0 or play_rep.warn_count > 0):
                    sel_one = sorted(i for i in self.selected_note_indices if 0 <= i < len(notes))
                    sel_reason = play_rep.note_reason.get(sel_one[0]) if len(sel_one) == 1 else None
                    sel_sev = play_rep.note_severity.get(sel_one[0]) if len(sel_one) == 1 else None
                    if sel_reason and sel_sev in ("impossible", "warn"):
                        pfx = "!" if sel_sev == "impossible" else "~"
                        hdr_msg = f"{pfx} {play_rep.spec.label}: {sel_reason}"
                        is_imp_hdr = sel_sev == "impossible"
                    else:
                        hdr_msg = play_rep.summary
                        is_imp_hdr = play_rep.impossible_count > 0
                    pill_w = min(rem_hdr_w - 4.0, max(72.0, len(hdr_msg) * 6.0 + 14.0))
                    sc.rounded_rect(
                        hdr_info_x, py + 3.5, pill_w, 21.0, corner_radius=4.0,
                        fill=C(190, 18, 60, 115) if is_imp_hdr else C(180, 83, 9, 95),
                        border_width=1.0,
                        border_color=C.from_hex(0xFB7185 if is_imp_hdr else 0xF59E0B),
                    )
                    sc.text(
                        hdr_info_x + 6.0, py + 7.5,
                        self._trunc(hdr_msg, pill_w - 10.0, 9.5, mono=True),
                        font_size=9.5, mono=True, bold=True,
                        color=C.from_hex(0xFFE4E6 if is_imp_hdr else 0xFEF3C7),
                    )
                else:
                    clean_info = (
                        f"✓ {inst_spec.label} {inst_spec.range_text()} · {len(notes)}n · {length_bars:.0f}b{derived_mark}"
                        if inst_spec is not None
                        else f"{midi_name(self.pr_top_pitch - VISIBLE_PITCH_ROWS + 1)}..{midi_name(self.pr_top_pitch)} · {len(notes)}n · {length_bars:.0f}b{derived_mark}"
                    )
                    clean_col = (
                        0x34D399 if (active_mask_pr is not None and mask_enforced)
                        else (0xC084FC if active_mask_pr is not None else (0xFBBF24 if derived_mark else (0x5EEAD4 if inst_spec is not None else 0xE2E8F0)))
                    )
                    sc.text(
                        hdr_info_x, py + 7,
                        self._trunc(clean_info, rem_hdr_w, 10.0),
                        font_size=10.0, bold=True, color=C.from_hex(clean_col),
                    )

            # When a beat/span is selected on the Grid Ruler, show inline hierarchical split pills (`SPEC-041`),
            # while ALWAYS keeping `−b` / `+b` and zoom controls accessible!
            if self._pr_grid_sel is not None:
                gx_p = px + pw - 322.0
                for gwid, glbl, gacc, gw_b in [
                    ("btn_grid_div2", "÷2", 0x334155, 22.0),
                    ("btn_grid_div3", "÷3", 0xD97706, 22.0),
                    ("btn_grid_div4", "÷4", 0x334155, 22.0),
                    ("btn_grid_div5", "÷5", 0xB45309, 22.0),
                    ("btn_grid_sw", "Sw", 0x0284C7, 24.0),
                    ("btn_grid_sw_span", "Sw~", 0x0E7490, 30.0),
                    ("btn_grid_clr", "↺", 0x475569, 20.0),
                ]:
                    nb.button(gwid, glbl, accent=C.from_hex(gacc), rect=(gx_p, py + 3.0, gw_b, 22.0))
                    gx_p += gw_b + 1.5
            elif pw >= 560.0:
                lead_b_hdr = self._phrase_lead_beats(phrase)
                tail_b_hdr = self._phrase_tail_beats(phrase)
                if pw >= 690.0:
                    nb.button("btn_pr_oct_down", "-8va", accent=C.from_hex(0x475569), rect=(px + pw - 332.0, py + 3.0, 36.0, 22.0))
                    nb.button("btn_pr_oct_up", "+8va", accent=C.from_hex(0x475569), rect=(px + pw - 292.0, py + 3.0, 36.0, 22.0))
                nb.button(
                    "btn_pr_lead_tail",
                    f"←L {lead_b_hdr:g}",
                    accent=C.from_hex(0x0F766E if lead_b_hdr > 1e-6 else 0x334155),
                    rect=(px + pw - 252.0, py + 3.0, 48.0, 22.0),
                )
                nb.button(
                    "btn_pr_back_tail",
                    f"T {tail_b_hdr:g}→",
                    accent=C.from_hex(0xB45309 if tail_b_hdr > 1e-6 else 0x334155),
                    rect=(px + pw - 200.0, py + 3.0, 48.0, 22.0),
                )

            # Always-visible Bar Length (`−b`/`+b`) and Zoom (`−`/`+`)
            nb.button("btn_pr_bars_dec", "−b", accent=C.from_hex(0x334155), rect=(px + pw - 148.0, py + 3.0, 26.0, 22.0))
            nb.button("btn_pr_bars_inc", "+b", accent=C.from_hex(0x334155), rect=(px + pw - 120.0, py + 3.0, 26.0, 22.0))
            sc.text(
                px + pw - 90, py + 8,
                f"{self.pr_px_per_beat:.0f}px",
                font_size=10.0, mono=True, color=C.from_hex(0x94A3B8),
            )
            z_out_r = (px + pw - 56.0, py + 3.0, 24.0, 22.0)
            z_in_r = (px + pw - 30.0, py + 3.0, 24.0, 22.0)
            nb.button("btn_pr_zoom_out", "−", accent=C.from_hex(0x475569), rect=z_out_r)
            nb.button("btn_pr_zoom_in", "+", accent=C.from_hex(0x475569), rect=z_in_r)
            self._render_piano_roll_grid(
                ctx, px, py, pw, ph, phrase, notes, report,
                inst_spec=inst_spec, play_rep=play_rep,
            )

        # --- Bottom Realization Take Bar (right-clickable! + unobtrusive `▦ MIDI` pill, `SPEC-049`) ---
        bar_y = py + ph + 6.0
        sc.rounded_rect(
            px, bar_y, pw, 32.0, corner_radius=6,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        midi_rec_on = self._midi_session is not None
        midi_conn_on = self.midi.connected_port is not None
        midi_btn_w = 68.0
        smart_btn_w = 66.0
        midi_lbl = "● MIDI" if midi_rec_on else "▦ MIDI"
        midi_acc = 0xDC2626 if midi_rec_on else (0x059669 if midi_conn_on else 0x334155)
        if self.selected_realization_id and self.selected_realization_id in self.controller.graph:
            rn = self.controller.graph.get(self.selected_realization_id)
            dur_s = float(rn.payload.get("duration_sec", 0.0))
            eng_id = str(rn.payload.get("metrics", {}).get("engine_id") or rn.payload.get("engine_id", "?"))
            q_st = self.render_node_status(rn.id)
            q_pos = self.render_queue_position(rn.id)
            is_pending = bool(rn.payload.get("pending"))
            if q_st == "rendering":
                state_txt, bar_col = " · ◌ RENDERING...", 0xC084FC
            elif q_st == "queued":
                state_txt, bar_col = f" · ↻ QUEUED #{q_pos}", 0x38BDF8
            elif is_pending:
                state_txt, bar_col = " · ○ EMPTY", 0x94A3B8
            elif self.controller.graph.is_stale(rn.id):
                state_txt, bar_col = " · STALE", 0xF59E0B
            else:
                state_txt, bar_col = "", (0x38BDF8 if self._anchor_hit else 0xE2E8F0)
            prefix = "◆ Anchored:" if self._anchor_hit else "Take:"
            smart_x = px + pw - 106.0 - midi_btn_w - smart_btn_w - 12.0
            midi_x = px + pw - 106.0 - midi_btn_w - 6.0
            cp_left_x = self._render_pr_cp_take_bar_button(nb, C, right_x=smart_x, bar_y=bar_y, min_x=px + 130.0)
            ctx_left_x = self._render_phrase_track_ctx_take_bar_controls(
                ctx, phrase, right_x=cp_left_x, bar_y=bar_y, min_x=px + 130.0
            )
            take_bar_txt = self._trunc(
                f"{prefix} {_display_name(rn)} ({eng_id}, {dur_s:.1f}s){state_txt} · {self.render_status}",
                max(80.0, ctx_left_x - px - 20.0),
                11.0,
                mono=True,
            )
            sc.text(
                px + 12, bar_y + 9,
                take_bar_txt,
                font_size=11.0, mono=True, color=C.from_hex(bar_col),
            )
            nb.button("btn_pr_smart_score", "✦ Smart", accent=C.from_hex(0x7C3AED), rect=(smart_x, bar_y + 2.0, smart_btn_w, 28.0))
            nb.button("btn_midi_modal", midi_lbl, accent=C.from_hex(midi_acc), rect=(midi_x, bar_y + 2.0, midi_btn_w, 28.0))
            pt_r = (px + pw - 106.0, bar_y + 2.0, 96.0, 28.0)
            nb.button("btn_play_take", "▶ Play Take", accent=C.from_hex(0x38BDF8), rect=pt_r)
            sc.hit_region(f"node:{rn.id}", px, bar_y, max(80.0, smart_x - px - 6.0), 32.0, capture_drag=False)
        else:
            midi_x = px + pw - midi_btn_w - 10.0
            smart_x = midi_x - smart_btn_w - 6.0
            cp_left_x = self._render_pr_cp_take_bar_button(nb, C, right_x=smart_x, bar_y=bar_y, min_x=px + 130.0)
            ctx_left_x = self._render_phrase_track_ctx_take_bar_controls(
                ctx, phrase, right_x=cp_left_x, bar_y=bar_y, min_x=px + 130.0
            )
            sc.text(
                px + 12, bar_y + 9,
                self._trunc(
                    f"No clip for seed={self.seed_value} — click ⚡ Guide or ✦ Render · {self.render_status}",
                    max(80.0, ctx_left_x - px - 20.0),
                    11.0,
                    mono=True,
                ),
                font_size=11.0, mono=True, color=C.from_hex(0x94A3B8),
            )
            nb.button("btn_pr_smart_score", "✦ Smart", accent=C.from_hex(0x7C3AED), rect=(smart_x, bar_y + 2.0, smart_btn_w, 28.0))
            nb.button("btn_midi_modal", midi_lbl, accent=C.from_hex(midi_acc), rect=(midi_x, bar_y + 2.0, midi_btn_w, 28.0))

        # --- Right Dock: Finnish Lyrics & Syllable Guard ---
        rx = px + pw + 12.0
        rw = max(280.0, vw - rx - 12.0)
        sc.rounded_rect(
            rx, py, rw, ph + 38.0, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        syls = syllabify_text(lyrics_text)
        ipa = text_to_ipa(lyrics_text)

        sc.text(rx + 12, py + 10, "Finnish Lyrics & Guard", font_size=12.0, bold=True)
        cur_lnid = str(phrase.payload.get("lyrics_node_id") or "").strip() if phrase is not None else ""
        has_linked_lyr = bool(cur_lnid and cur_lnid in self.controller.graph)
        lyr_target_id = cur_lnid if has_linked_lyr else (phrase.id if phrase else "")
        ta_h = max(76.0, min(220.0, ph - 424.0))
        # BUG-022 fix: cover BOTH header AND the full Lyrics TextArea so right-click works anywhere inside the box!
        if lyr_target_id and lyr_target_id in self.controller.graph:
            sc.hit_region(f"node:{lyr_target_id}", rx, py, rw, 60.0 + ta_h, capture_drag=False)

        is_inst_voice = voice is not None and str(voice.payload.get("role", "instrument")) != "vocal"
        is_overflow = "overflow" in report.status.lower()
        if is_inst_voice and not syls:
            badge_col = C.from_hex(0x334155)
            badge_txt = "INSTRUMENT"
        else:
            badge_col = (
                C.from_hex(0x16A34A)
                if report.status == "ok"
                else (C.from_hex(0xDC2626) if is_overflow else C.from_hex(0x475569))
            )
            badge_label = "OVERFLOW" if is_overflow else report.status.upper()
            badge_txt = f"{report.syllable_count}/{report.note_count} {badge_label}"
        sc.rounded_rect(rx + rw - 134, py + 7, 124, 22, corner_radius=5, fill=badge_col)
        sc.text(
            rx + rw - 126, py + 12,
            badge_txt,
            font_size=10.5, mono=True, bold=True, color=C.from_hex(0xF8FAFC),
        )

        # Lyrics Source Strip (`SPEC-039`): attach/share/detach a canonical `text` lyrics node on ANY editable or derived phrase!
        is_derived_phr = phrase is not None and not phrase.is_editable
        default_src_lbl = "ƒ Auto (inherited)" if is_derived_phr else "Inline (phrase)"
        lyr_opts: list[tuple[str, str]] = [("", default_src_lbl)]
        for tn in self.controller.graph.nodes(kind="text"):
            role = str(tn.payload.get("role", "")).lower()
            if role == "lyrics" or tn.id == cur_lnid:
                t_lbl = _display_name(tn)
                if len(t_lbl) > 22:
                    t_lbl = t_lbl[:21] + "…"
                lyr_opts.append((tn.id, f"¶ {t_lbl}"))
        nb.dropdown(
            "lyrics_source_sel",
            "",
            lyr_opts,
            value=cur_lnid if has_linked_lyr else "",
            rect=(rx + 10.0, py + 34.0, rw - 82.0, 22.0),
        )
        act_lbl = ("× Auto" if is_derived_phr else "× Inline") if has_linked_lyr else "+ Text"
        act_acc = 0x475569 if has_linked_lyr else 0x0284C7
        nb.button(
            "btn_lyrics_source_act",
            act_lbl,
            accent=C.from_hex(act_acc),
            rect=(rx + rw - 68.0, py + 34.0, 58.0, 22.0),
        )

        ta_r = (rx + 10.0, py + 60.0, rw - 20.0, ta_h)
        ta_placeholder = (
            "[Chorus]\nType lyrics (auto-links a text node)..."
            if is_derived_phr
            else ("[Chorus]\nKirjoita suomenkieliset lyriikat..." if not is_inst_voice else "Optional lyrics / notes (instrument voice)...")
        )
        nb.text_area(
            "lyrics_area", "",
            value=lyrics_text,
            placeholder=ta_placeholder,
            rect=ta_r,
        )

        info_y = py + 66 + ta_h
        syl_line = f"Syllables ({len(syls)}): {' · '.join(syls[:10])}" if syls else ("Instrument voice (no lyrics needed)" if is_inst_voice else "Syllables: —")
        ipa_line = f"IPA: {ipa}" if ipa else "IPA: —"
        sc.text(
            rx + 12, info_y,
            self._trunc(syl_line, rw - 24.0, 10.5, mono=True),
            font_size=10.5, mono=True, color=C.from_hex(0x38BDF8 if syls else 0x64748B),
        )
        sc.text(
            rx + 12, info_y + 18,
            self._trunc(ipa_line, rw - 24.0, 10.0, mono=True),
            font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1 if ipa else 0x64748B),
        )
        prosody_hint = None
        clarity_rep = None
        if not is_inst_voice and notes:
            if syls:
                prosody_rep = analyze_finnish_prosody(lyrics_text, notes, bpm=self._get_bpm())
                if prosody_rep.hints:
                    prosody_hint = prosody_rep.hints[0]
            if voice is not None and str(voice.payload.get("engine_id", "")) == "finnish_svs":
                clarity_rep = analyze_vocal_clarity(
                    notes,
                    syllable_count=len(syls),
                    bpm=self._get_bpm(),
                    length_bars=length_bars,
                    beats_per_bar=self._phrase_bpb(phrase),
                    timbre_ref_path=str(voice.payload.get("timbre_ref_path") or "") or None,
                    voice_name=_display_name(voice),
                    params=voice.payload.get("default_params") or {},
                )
        clarity_warn = clarity_rep.warning_messages[0] if (clarity_rep is not None and clarity_rep.warning_messages) else ""
        active_warn = (
            (str(report.warnings[0]) if report.warnings else "")
            or clarity_warn
            or (prosody_hint.message if prosody_hint is not None else "")
            or (clarity_rep.summary if (clarity_rep is not None and clarity_rep.status == "crisp" and syls) else "")
        )
        if active_warn and (not is_inst_voice or syls):
            if report.warnings or (clarity_rep is not None and clarity_rep.status == "risk"):
                b_fill, b_border, b_txt = C(127, 29, 29, 210), C.from_hex(0xF87171), C.from_hex(0xFECACA)
            elif clarity_warn or (prosody_hint is not None and prosody_hint.severity == "warn"):
                b_fill, b_border, b_txt = C(120, 53, 15, 210), C.from_hex(0xF59E0B), C.from_hex(0xFEF3C7)
            else:
                b_fill, b_border, b_txt = C(15, 64, 72, 200), C.from_hex(0x2DD4BF), C.from_hex(0xCCFBF1)
            sc.rounded_rect(
                rx + 10, info_y + 36, rw - 20, 22, corner_radius=5,
                fill=b_fill,
                border_width=1.0,
                border_color=b_border,
            )
            sc.text(
                rx + 15, info_y + 41,
                self._trunc(active_warn, rw - 30.0, 9.5, mono=True),
                font_size=9.5, mono=True, color=b_txt,
            )

        # --- Phrase Velocity Strip + Phrase-Local Automation Curves Strip (`SPEC-057` / `WRK-064`) ---
        sh_h = 152.0
        sh_y = py + ph - 38.0 - sh_h
        vel_y = sh_y - 34.0
        self._render_phrase_velocity_strip(ctx, phrase, notes, rx, rw, vel_y)
        phr_autos = list(phrase.payload.get("automations") or ()) if phrase is not None else []
        _act_v = self._active_voice()
        _is_svs_v = (_act_v is not None and str(_act_v.payload.get("engine_id") or "") == "finnish_svs")
        _can_add_auto = (
            phrase is not None
            and phrase.is_editable
            and (self._active_wasm_voice() is not None or _is_svs_v)
        )
        _show_auto_strip = phrase is not None and (phr_autos or _can_add_auto)
        au_y = (vel_y - 30.0) if _show_auto_strip else vel_y
        self._render_lyrics_melody_bar(
            ctx, phrase, notes, rx, rw,
            info_y=info_y, au_y=au_y, has_syls=bool(syls), has_warn=bool(active_warn and (not is_inst_voice or syls)),
        )
        if _show_auto_strip and au_y >= info_y + 42.0:
            sc.rounded_rect(
                rx + 10, au_y, rw - 20, 26.0, corner_radius=5,
                fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(0x1E293B),
            )
            sc.text(rx + 16, au_y + 7.0, "∿ Auto:", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x38BDF8 if phr_autos else 0x64748B))
            px_au = rx + 66.0
            max_au_x = rx + rw - (54.0 if _can_add_auto else 14.0)
            for ai, au in enumerate(phr_autos[:3]):
                albl = str(au.get("label") or au.get("param") or "auto")
                if albl.startswith("knob."):
                    albl = albl[5:]
                elif albl.startswith("vocal."):
                    albl = albl[6:]
                short_lbl = albl if len(albl) <= 7 else (albl[:6] + "…")
                pill_txt = f"∿ {short_lbl}"
                pw_au = min(84.0, max(48.0, len(pill_txt) * 6.6 + 14.0))
                if px_au + pw_au <= max_au_x:
                    nb.button(f"btn_phr_auto_{ai}", pill_txt, accent=C.from_hex(0x7C3AED if str(au.get("param") or "").startswith("vocal.") else 0x0284C7), rect=(px_au, au_y + 3.0, pw_au, 20.0))
                    px_au += pw_au + 4.0
            if _can_add_auto:
                nb.button("btn_phr_auto_add", "+∿", accent=C.from_hex(0x7C3AED if _is_svs_v else 0x0F766E), rect=(rx + rw - 48.0, au_y + 3.0, 34.0, 20.0))

        # --- Composable Note Shells ("Nuottikuoret") Panel (`SPEC-026` + `WRK-047`) ---
        sc.rounded_rect(
            rx + 10, sh_y, rw - 20, sh_h, corner_radius=6,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x334155),
        )
        sel_idxs = sorted(i for i in self.selected_note_indices if 0 <= i < len(notes))
        sel_nt = notes[sel_idxs[0]] if sel_idxs else None
        worn_shells = list(sel_nt.get("shells") or []) if sel_nt is not None else []
        worn_types = {str(s.get("type", "")) for s in worn_shells}
        if sel_nt is not None:
            _sel_p = int(sel_nt.get("pitch", 60))
            _sel_p_lbl = self._active_drum_map().get(_sel_p) or midi_name(_sel_p)
            sel_title = (
                f"Note Shells · #{sel_idxs[0] + 1} ({_sel_p_lbl})"
                if len(sel_idxs) == 1
                else f"Note Shells · {len(sel_idxs)} notes"
            )
        else:
            sel_title = "Note Shells · select a note"
        sc.text(
            rx + 16, sh_y + 5,
            sel_title,
            font_size=10.2, bold=True, color=C.from_hex(0xE2E8F0 if sel_nt is not None else 0x64748B),
        )

        # 3 compact rows of 4 stackable/exclusive shell toggle buttons
        btn_gap = 4.0
        btn_w = (rw - 32.0 - 3.0 * btn_gap) / 4.0
        shell_rows = [
            [("slide", "↗ Slide"), ("vibrato", "∿ Vib"), ("grace", "♩ Grace"), ("fall", "↘ Fall")],
            [("tremolo", "≡ Trem"), ("volume", "♪ Vol"), ("swell", "◊ Swell"), ("accent", "> Acc")],
            [("staccato", "· Stac"), ("sustain", "Ped Sust"), ("clear", "× Clear")],
        ]
        for r_i, r_items in enumerate(shell_rows):
            by = sh_y + 22.0 + r_i * 26.0
            for c_i, (st_key, st_lbl) in enumerate(r_items):
                bx = rx + 16.0 + c_i * (btn_w + btn_gap)
                w_this = (btn_w * 2.0 + btn_gap) if (st_key == "clear" and len(r_items) == 3) else btn_w
                if st_key == "clear":
                    acc_hex = 0x475569 if worn_types else 0x1E293B
                    nb.button("btn_shell_clear", st_lbl, accent=C.from_hex(acc_hex), rect=(bx, by, w_this, 22.0))
                else:
                    is_on = st_key in worn_types
                    acc_hex = int(NOTE_SHELL_SPECS[st_key]["color_hex"]) if is_on else 0x1E293B
                    nb.button(f"btn_shell_{st_key}", st_lbl, accent=C.from_hex(acc_hex), rect=(bx, by, w_this, 22.0))

        # Active shell parameter quick steppers (row 4 inside Note Shells card)
        py_row = sh_y + 104.0
        active_sh = find_note_shell(worn_shells, self._active_shell_type) or (worn_shells[0] if worn_shells else None)
        if active_sh is not None:
            ast = str(active_sh["type"])
            p_labels: list[str] = []
            if ast == "slide":
                p_labels = [
                    f"In {float(active_sh.get('in_st', 0)):+.1f}st",
                    f"Out {float(active_sh.get('out_st', 0)):+.1f}st",
                ]
            elif ast == "vibrato":
                p_labels = [f"Vib {float(active_sh.get('depth_cents', 38)):.0f}c", f"{float(active_sh.get('rate_hz', 5.8)):.1f}Hz"]
            elif ast == "grace":
                p_labels = [f"Gr {float(active_sh.get('in_st', -1.0)):+.0f}st", f"{float(active_sh.get('in_beats', 0.08)):.2f}b"]
            elif ast == "fall":
                p_labels = [f"Fl {float(active_sh.get('out_st', -4.0)):+.0f}st", f"{float(active_sh.get('out_beats', 0.35)):.2f}b"]
            elif ast == "tremolo":
                p_labels = [f"Tr {int(round(float(active_sh.get('depth', 0.55)) * 100))}%", f"{float(active_sh.get('rate_hz', 10)):.0f}Hz"]
            elif ast == "volume":
                p_labels = [f"Vol {float(active_sh.get('gain_db', 0)):+.1f}dB"]
            elif ast == "swell":
                p_labels = [f"Pk {int(round(float(active_sh.get('peak_pos', 0.65)) * 100))}%", f"Min {int(round(float(active_sh.get('min_gain', 0.25)) * 100))}%"]
            elif ast == "accent":
                p_labels = [f"Acc ×{float(active_sh.get('boost', 1.35)):.2f}", f"Dec {int(round(float(active_sh.get('decay_frac', 0.35)) * 100))}%"]
            elif ast == "staccato":
                p_labels = [f"Gate {int(round(float(active_sh.get('gate', 0.45)) * 100))}%"]
            elif ast == "sustain":
                p_labels = [f"Ped +{float(active_sh.get('extra_beats', 1.5)):.2f}b"]

            col_w = (rw - 32.0 - 4.0) / max(1, len(p_labels))
            for pi, plbl in enumerate(p_labels):
                px0 = rx + 16.0 + pi * (col_w + 4.0)
                sc.text(px0 + 2.0, py_row + 1.0, plbl, font_size=9.5, mono=True, color=C.from_hex(0x38BDF8))
                nb.button(f"btn_sh_p{pi}_dec", "−", accent=C.from_hex(0x334155), rect=(px0, py_row + 16.0, 26.0, 20.0))
                nb.button(f"btn_sh_p{pi}_inc", "+", accent=C.from_hex(0x334155), rect=(px0 + 30.0, py_row + 16.0, 26.0, 20.0))
        else:
            sc.text(
                rx + 16, py_row + 10,
                "Stackable: Slide/Grace/Fall + Vib + Trem + Vol + Sust",
                font_size=9.2, mono=True, color=C.from_hex(0x64748B), max_width=rw - 32,
            )

        if voice is not None:
            vy = py + ph - 32.0
            sc.rounded_rect(
                rx + 10, vy, rw - 20, 62.0, corner_radius=6,
                fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
            )
            sc.text(
                rx + 18, vy + 8,
                f"Voice: {_display_name(voice)} ({voice.payload.get('role', '')})",
                font_size=11.5, bold=True, color=C.from_hex(0xF8FAFC),
            )
            sc.text(
                rx + 18, vy + 26,
                f"Engine: {voice.payload.get('engine_id', '?')} · {voice.payload.get('model_ref', '')}",
                font_size=10.0, mono=True, color=C.from_hex(0x94A3B8), max_width=rw - 36,
            )
            if play_rep is not None:
                rng_col = 0xFDA4AF if play_rep.impossible_count > 0 else (0xFCD34D if play_rep.warn_count > 0 else 0x5EEAD4)
                rng_line = (
                    f"Range {play_rep.spec.range_text()} · {play_rep.summary}"
                    if (play_rep.impossible_count > 0 or play_rep.warn_count > 0)
                    else f"Range {play_rep.spec.range_text()} · ✓ playable"
                )
                sc.text(
                    rx + 18, vy + 43,
                    self._trunc(rng_line, rw - 36.0, 9.5, mono=True),
                    font_size=9.5, mono=True, bold=(play_rep.impossible_count > 0),
                    color=C.from_hex(rng_col),
                )
            sc.hit_region(f"node:{voice.id}", rx + 10, vy, rw - 20, 62.0, capture_drag=False)

