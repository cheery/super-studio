"""Legacy Multi-Staff Score & Phrase Sheet Editor renderer mixin (`WRK-107`)."""
from __future__ import annotations

from core.instrument_ranges import (
    InstrumentRangeSpec,
    PlayabilityReport,
    analyze_phrase_playability,
    resolve_instrument_range,
)
from .shared import *  # noqa: F401,F403


class GessoScoreEditorMixin:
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

