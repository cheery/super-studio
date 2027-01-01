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
from .score_editor import GessoScoreEditorMixin
from .step_elektron import GessoStepElektronMixin


class GessoPhraseScoreMixin(GessoScoreEditorMixin, GessoStepElektronMixin):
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
        vis_start_b = self._phrase_visible_start_beat(phrase)
        bar_idx = max(0, int(math.floor(self.pr_left_beat / max(0.25, bpb))))
        while True:
            b_start = bar_idx * bpb
            if b_start > ruler_end_b:
                break
            bx_bar = grid_x + (b_start - self.pr_left_beat) * self.pr_px_per_beat
            if bx_bar > px + pw:
                break
            kc_k = pr_kc_by_bar.get(bar_idx + 1)
            is_play_start = vis_start_b > 1e-4 and abs(b_start - vis_start_b) < 1e-3
            if bx_bar >= grid_x - 2.0:
                bar_col = 0x22C55E if is_play_start else (0xC084FC if kc_k else 0x475569)
                sc.rounded_rect(bx_bar, ruler_y, 2.0 if is_play_start else 1.5, PR_RULER_H, fill=C.from_hex(bar_col))
                if kc_k:
                    short_k = kc_k.replace(" major", " maj").replace(" minor", " min")
                    b_lbl = f"{'▶' if is_play_start else ''}B{bar_idx + 1} · {short_k}"
                    pill_w = min(max(44.0, len(b_lbl) * 5.5 + 8.0), max(36.0, bpb * self.pr_px_per_beat - 4.0))
                    sc.rounded_rect(
                        bx_bar + 2.0, ruler_y + 2.0, pill_w, PR_RULER_H - 4.0, corner_radius=3.0,
                        fill=C(168, 85, 247, 78), border_width=0.9, border_color=C.from_hex(0x22C55E if is_play_start else 0xC084FC),
                    )
                    sc.text(
                        bx_bar + 5.0, ruler_y + 3.5,
                        self._trunc(b_lbl, pill_w - 6.0, 8.5, mono=True),
                        font_size=8.5, mono=True, bold=True, color=C.from_hex(0xF3E8FF),
                    )
                else:
                    b_lbl = f"B1 {ts}" if bar_idx == 0 else (f"▶B{bar_idx + 1}" if is_play_start else f"B{bar_idx + 1}")
                    sc.text(
                        bx_bar + 3.0, ruler_y + 4.0, b_lbl, font_size=8.5, mono=True, bold=is_play_start,
                        color=C.from_hex(0x4ADE80 if is_play_start else 0x94A3B8),
                    )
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

        vel_preview: dict[int, int] | None = (
            self._pr_drag.get("preview_vels")
            if (self._pr_drag is not None and self._pr_drag.get("mode") == "velocity")
            else None
        )
        # Precompute next same-pitch start beat so minimum visual width never overlaps the following note (`BUG-134`)
        next_same_pitch_sb: dict[int, float] = {}
        _lane_order: dict[int, list[tuple[float, int]]] = {}
        for _i, _nt in enumerate(notes):
            _lane_order.setdefault(int(_nt.get("pitch", 60)), []).append((float(_nt.get("start_beat", 0.0)), _i))
        for _lane in _lane_order.values():
            if len(_lane) > 1:
                _lane.sort(key=lambda x: x[0])
                for _k in range(len(_lane) - 1):
                    next_same_pitch_sb[_lane[_k][1]] = _lane[_k + 1][0]

        for idx, nt in enumerate(notes):
            pitch = int(nt.get("pitch", 60))
            row = self.pr_top_pitch - pitch
            if not (0 <= row < VISIBLE_PITCH_ROWS):
                continue
            sb_n = float(nt.get("start_beat", 0.0))
            nx = grid_x + (sb_n - self.pr_left_beat) * self.pr_px_per_beat
            nw = max(10.0, _note_dur(nt) * self.pr_px_per_beat)
            nxt_sb = next_same_pitch_sb.get(idx)
            if nxt_sb is not None and nxt_sb > sb_n + 1e-6:
                max_vis_w = (nxt_sb - sb_n) * self.pr_px_per_beat - 1.5
                if max_vis_w < nw:
                    nw = max(3.0, max_vis_w)
            if nx + nw < grid_x or nx > px + pw:
                continue
            ny = grid_y0 + row * row_h + 1.0
            nh = max(6.0, row_h - 3.0)
            is_sel = idx in self.selected_note_indices
            vel = max(
                1,
                min(
                    127,
                    int(vel_preview[idx])
                    if (vel_preview is not None and idx in vel_preview)
                    else int(nt.get("velocity", 96)),
                ),
            )
            v_norm = vel / 127.0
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
            locked_bdr = bool(is_sel or shells or play_sev in ("impossible", "warn"))
            if is_drum_diamond:
                dr = max(4.2, min(8.6, nh * (0.36 + 0.18 * v_norm)))
                cx_d, cy_d = nx + dr, ny + nh * 0.5
                d_fill = velocity_note_rgb(0x38BDF8 if is_sel else 0xF59E0B, vel, selected=is_sel)
                d_bdr = velocity_border_rgb(0xF8FAFC if is_sel else 0xFEF08A, vel, locked_bright=is_sel)
                sc.polygon(
                    [(cx_d, cy_d - dr), (cx_d + dr, cy_d), (cx_d, cy_d + dr), (cx_d - dr, cy_d)],
                    fill=C(*d_fill, 255),
                    stroke_width=1.6 if is_sel else 1.2,
                    stroke_color=C(*d_bdr, 255),
                )
            else:
                n_fill = velocity_note_rgb(base_col, vel, selected=is_sel)
                n_bdr = velocity_border_rgb(bdr_hex, vel, locked_bright=locked_bdr)
                sc.rounded_rect(
                    nx, ny, nw, nh, corner_radius=4.0,
                    fill=C(*n_fill, 255),
                    border_width=bdr_w,
                    border_color=C(*n_bdr, 255),
                )
                # Subtle interior bottom velocity gauge bar (`WRK-109`): zero collision with left CP stripes or right badges
                if nh >= 9.0 and nw >= 14.0:
                    vg_x = nx + 3.0
                    vg_w = max(2.0, nw - 6.0)
                    vg_y = ny + nh - 3.0
                    sc.rounded_rect(vg_x, vg_y, vg_w, 2.0, corner_radius=1.0, fill=C(11, 18, 32, 115))
                    sc.rounded_rect(
                        vg_x, vg_y, max(2.0, vg_w * v_norm), 2.0, corner_radius=1.0,
                        fill=C(248, 250, 252, int(round(105 + 140 * v_norm))),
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
                    nx + 4.0, ny + max(0.0, (nh - 11.5) * 0.30),
                    shown_lbl, font_size=10.0, mono=True, bold=True,
                    color=C.from_hex(0xFFE4E6 if play_sev == "impossible" else (0xFDE68A if play_sev == "warn" else (0xE2E8F0 if is_mel else 0xFEF08A))),
                )
            elif nw >= 20.0:
                lbl_txt = f"{badge_prefix}{note_lbl_base}" if nw >= 38.0 else (play_prefix.strip() + (badges or note_lbl_base))
                max_ch = max(2, int((nw - 6.0) // 6.0))
                shown_lbl = lbl_txt if len(lbl_txt) <= max_ch else lbl_txt[: max(1, max_ch - 1)] + "…"
                sc.text(
                    nx + 4.0, ny + max(0.0, (nh - 11.5) * 0.30),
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
        self._draw_pr_compass_overlay(
            sc, C, phrase, notes=notes, grid_x=grid_x, grid_y0=grid_y0,
            grid_w=grid_w, grid_h=grid_h, row_h=row_h, bpb=bpb,
        )
        # Live floating HUD pill during `Alt + vertical drag` velocity sculpting (`WRK-109`)
        if self._pr_drag is not None and self._pr_drag.get("mode") == "velocity" and vel_preview:
            v_vals = list(vel_preview.values())
            avg_pv = int(round(sum(v_vals) / float(max(1, len(v_vals)))))
            d_pv = int(self._pr_drag.get("cur_delta", 0))
            d_txt = f" ({d_pv:+d})" if d_pv != 0 else ""
            pill_txt = (
                f"{len(v_vals)} notes · Vel {avg_pv}{d_txt}"
                if len(v_vals) > 1
                else f"Vel {avg_pv}{d_txt}"
            )
            pill_w = max(84.0, len(pill_txt) * 6.4 + 16.0)
            pill_h = 22.0
            ax_p = px + float(self._pr_drag.get("anchor_lx", KEY_RAIL_W + 40.0)) + 10.0
            ay_p = grid_y0 + float(self._pr_drag.get("anchor_ly", 40.0)) - pill_h - 8.0
            if ay_p < grid_y0 + 6.0:
                ay_p = grid_y0 + float(self._pr_drag.get("anchor_ly", 40.0)) + 14.0
            ax_p = max(grid_x + 6.0, min(grid_x + grid_w - pill_w - 6.0, ax_p))
            ay_p = max(grid_y0 + 6.0, min(grid_y0 + grid_h - pill_h - 6.0, ay_p))
            sc.rounded_rect(
                ax_p, ay_p, pill_w, pill_h, corner_radius=5.0,
                fill=C(15, 23, 42, 242), border_width=1.2, border_color=C.from_hex(0x38BDF8),
            )
            sc.text(
                ax_p + 8.0, ay_p + 4.0, pill_txt,
                font_size=10.0, mono=True, bold=True, color=C.from_hex(0xF8FAFC),
            )
            sc.rounded_rect(ax_p + 6.0, ay_p + pill_h - 3.5, pill_w - 12.0, 2.0, corner_radius=1.0, fill=C(30, 41, 59, 220))
            sc.rounded_rect(
                ax_p + 6.0, ay_p + pill_h - 3.5, max(2.0, (pill_w - 12.0) * (avg_pv / 127.0)), 2.0,
                corner_radius=1.0, fill=C.from_hex(0x38BDF8),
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
            thaw_w = min(58.0 if compact else 76.0, max(0.0, v_rect[0] - cut_x - 6.0))
            if thaw_w >= 36.0:
                nb.button("btn_thaw_phrase", "☀ Thaw" if thaw_w >= 54.0 else "Thaw", accent=C.from_hex(0xF59E0B), rect=(cut_x, 87.0, thaw_w, 28.0))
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

        # --- Sync Phrase View Mode & Direct Procedural Editor State (`SPEC-098` / `WRK-112`) ---
        proc_mode = self._phrase_procedural_editor_mode(phrase)
        if phrase is not None:
            saved_vm = str(phrase.payload.get("view_mode") or "piano").strip().lower()
            if saved_vm not in ("piano", "steps", "score", "draw"):
                saved_vm = "piano"
            prev_pid = getattr(self, "_pr_synced_view_pid", None)
            prev_saved = getattr(self, "_pr_synced_view_saved", None)
            if phrase.id != prev_pid:
                self._pr_synced_view_pid = phrase.id
                self._pr_synced_view_saved = saved_vm
                if proc_mode is not None:
                    self.phrase_view_mode = proc_mode
                elif prev_pid is not None or saved_vm != "piano" or self.phrase_view_mode in ("chords", "euclid", "board"):
                    self.phrase_view_mode = saved_vm
            elif saved_vm != prev_saved and proc_mode is None:
                self._pr_synced_view_saved = saved_vm
                self.phrase_view_mode = saved_vm
            if proc_mode is None and self.phrase_view_mode in ("chords", "euclid", "board"):
                self.phrase_view_mode = saved_vm
            elif proc_mode is not None and self.phrase_view_mode in ("chords", "euclid", "board") and self.phrase_view_mode != proc_mode:
                self.phrase_view_mode = proc_mode
            if proc_mode is not None:
                cur_sig = (phrase.id, phrase.content_hash)
                if proc_mode == "board":
                    self._lab_board_id = phrase.id
                if getattr(self, "_direct_proc_synced_sig", None) != cur_sig:
                    if proc_mode == "chords":
                        self._sync_harmony_state_from_node(phrase)
                    elif proc_mode == "euclid":
                        self._sync_euclid_state_from_node(phrase)
                    self._direct_proc_synced_sig = cur_sig
        elif self.phrase_view_mode in ("chords", "euclid", "board"):
            self.phrase_view_mode = "piano"

        is_direct_proc = proc_mode is not None and self.phrase_view_mode == proc_mode

        # --- Direct Live Procedural FX Strip (`SPEC-099` / `WRK-113`) ---
        if phrase is not None and not is_direct_proc and self._phrase_has_live_fx_bar(phrase):
            self._render_proc_fx_bar(ctx, cx=cx, cw=cw, phrase=phrase)

        # --- Piano Roll / Step Sequencer / Direct Procedural Editor Card ---
        pr_px, pr_py, pr_pw, pr_ph = self._pr_geometry(vw, vh)
        if is_direct_proc:
            px, py, pw, ph = cx, pr_py, cw, pr_ph
        else:
            px, py, pw, ph = pr_px, pr_py, pr_pw, pr_ph
        active_mask_pr = self._active_mask_phrase(phrase)
        card_bdr_hex = (
            0x10B981 if (is_direct_proc and proc_mode in ("chords", "board"))
            else (0xA855F7 if (is_direct_proc and proc_mode == "euclid")
            else (0x10B981 if active_mask_pr is not None else 0x334155))
        )
        sc.rounded_rect(
            px, py, pw, ph, corner_radius=8,
            fill=C.from_hex(0x0B1220), border_width=1.4 if (is_direct_proc or active_mask_pr is not None) else 1.2,
            border_color=C.from_hex(card_bdr_hex),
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

        # View Mode Toggle: [♫ Chd / ◎ Rhy / ƒ Board |] Piano | Steps | Sheet | ∿ Draw (`SPEC-022`/`032`/`098`/`101`/`102`) + Meter
        if proc_mode == "chords":
            view_tabs = [("chords", "♫ Chd"), ("piano", "Piano"), ("steps", "Steps"), ("score", "Sheet"), ("draw", "∿ Draw")]
            tabs_w = 258.0 if pw >= 540.0 else 234.0
        elif proc_mode == "euclid":
            view_tabs = [("euclid", "◎ Rhy"), ("piano", "Piano"), ("steps", "Steps"), ("score", "Sheet"), ("draw", "∿ Draw")]
            tabs_w = 258.0 if pw >= 540.0 else 234.0
        elif proc_mode == "board":
            view_tabs = [("board", "ƒ Board"), ("piano", "Piano"), ("steps", "Steps"), ("score", "Sheet"), ("draw", "∿ Draw")]
            tabs_w = 264.0 if pw >= 540.0 else 238.0
        else:
            view_tabs = [("piano", "Piano"), ("steps", "Steps"), ("score", "Sheet"), ("draw", "∿ Draw")]
            tabs_w = 216.0 if pw >= 540.0 else 204.0
        nb.segmented_tabs(
            "phrase_view_tabs",
            view_tabs,
            value=self.phrase_view_mode,
            rect=(px + 6.0, py + 3.0, tabs_w, 22.0),
        )
        meter_x = px + tabs_w + 8.0
        pr_ts = self._phrase_time_sig(phrase)
        if bool(getattr(self, "_pr_meter_custom_mode", False)):
            nb.text_input(
                "phrase_meter_custom_in", "",
                value=str(getattr(self, "_pr_meter_custom_str", pr_ts) or pr_ts),
                placeholder="11/8",
                rect=(meter_x, py + 3.0, 56.0, 22.0),
            )
        else:
            pr_m_opts = [(ts, ts) for ts in TIME_SIG_PRESETS]
            if pr_ts not in TIME_SIG_PRESETS:
                pr_m_opts.insert(0, (pr_ts, pr_ts))
            pr_m_opts.append(("__custom__", "Custom…"))
            nb.dropdown("phrase_meter_sel", "", pr_m_opts, value=pr_ts, rect=(meter_x, py + 3.0, 56.0, 22.0))
        hdr_after_meter_x = meter_x + 60.0

        if is_direct_proc and proc_mode == "chords" and phrase is not None:
            mod_on = bool(getattr(self, "_lab_chd_mod_open", False))
            keys_on = bool(getattr(self, "_lab_chd_keys_open", False))
            avg_vel = int(round(sum(int(n.get("velocity", 84)) for n in notes) / max(1, len(notes)))) if notes else int(phrase.origin.params.get("velocity", 84) if phrase.origin else 84)
            vel_x = px + pw - 252.0
            sc.text(vel_x, py + 7.5, f"Vel {avg_vel}", font_size=9.2, mono=True, bold=True, color=C.from_hex(0xCBD5E1))
            nb.button("btn_phr_vel_dec", "−", accent=C.from_hex(0x334155), rect=(vel_x + 48.0, py + 3.0, 22.0, 22.0))
            nb.button("btn_phr_vel_inc", "+", accent=C.from_hex(0x334155), rect=(vel_x + 73.0, py + 3.0, 22.0, 22.0))
            nb.button("btn_lab_chd_mod_open", "→ Mod", accent=C.from_hex(0x7C3AED if mod_on else 0x1E293B), rect=(px + pw - 148.0, py + 3.0, 68.0, 22.0))
            nb.button("btn_lab_chd_keys", "♬ Keys", accent=C.from_hex(0x0D9488 if keys_on else 0x1E293B), rect=(px + pw - 74.0, py + 3.0, 68.0, 22.0))
            badge_rem = max(40.0, (vel_x - 8.0) - hdr_after_meter_x)
            ko_s = str(phrase.origin.params.get("key_override") or "").strip() if phrase.origin is not None else ""
            key_info = f"◆ Own Key: {ko_s}" if ko_s else f"Key: {self._get_key()}"
            sc.text(
                hdr_after_meter_x + 4.0, py + 7.0,
                self._trunc(f"ƒ LIVE CHORDS · {len(notes)}n · {length_bars:g}b · {key_info}", badge_rem, 10.0, bold=True),
                font_size=10.0, bold=True, color=C.from_hex(0x34D399),
            )
            self._render_lab_harmony_wide(
                ctx,
                ix=px + 10.0,
                iy=py + PR_HEADER_H + 8.0,
                iw=pw - 20.0,
                max_y=py + ph - 8.0,
                sel_blk=None,
                direct_node=phrase,
            )
        elif is_direct_proc and proc_mode == "euclid" and phrase is not None:
            avg_vel = int(round(sum(int(n.get("velocity", 92)) for n in notes) / max(1, len(notes)))) if notes else int(phrase.origin.params.get("velocity", 92) if phrase.origin else 92)
            vel_x = px + pw - 104.0
            sc.text(vel_x, py + 7.5, f"Vel {avg_vel}", font_size=9.2, mono=True, bold=True, color=C.from_hex(0xCBD5E1))
            nb.button("btn_phr_vel_dec", "−", accent=C.from_hex(0x334155), rect=(vel_x + 48.0, py + 3.0, 22.0, 22.0))
            nb.button("btn_phr_vel_inc", "+", accent=C.from_hex(0x334155), rect=(vel_x + 73.0, py + 3.0, 22.0, 22.0))
            badge_rem = max(40.0, (vel_x - 8.0) - hdr_after_meter_x)
            sc.text(
                hdr_after_meter_x + 4.0, py + 7.0,
                self._trunc(f"ƒ LIVE EUCLIDEAN RHYTHM · {len(notes)}n · {length_bars:g}b", badge_rem, 10.0, bold=True),
                font_size=10.0, bold=True, color=C.from_hex(0xC084FC),
            )
            self._render_euclid_editor(
                ctx,
                ix=px + 10.0,
                iy=py + PR_HEADER_H + 8.0,
                iw=pw - 20.0,
                max_y=py + ph - 8.0,
                sel_blk=None,
                direct_node=phrase,
            )
        elif is_direct_proc and proc_mode == "board" and phrase is not None:
            blks_n = len(list((phrase.origin.params or {}).get("blocks") or ())) if phrase.origin is not None else 0
            badge_rem = max(40.0, (px + pw - 12.0) - hdr_after_meter_x)
            sc.text(
                hdr_after_meter_x + 4.0, py + 7.0,
                self._trunc(f"ƒ LIVE MOTIF BOARD · {blks_n} blk · {len(notes)}n · {length_bars:g}b", badge_rem, 10.0, bold=True),
                font_size=10.0, bold=True, color=C.from_hex(0x34D399),
            )
            self._render_phrase_lab(
                ctx,
                vw,
                vh,
                direct_rect=(px + 6.0, py + PR_HEADER_H + 6.0, pw - 12.0, max(200.0, ph - PR_HEADER_H - 12.0)),
                direct_board=phrase,
            )
        elif self.phrase_view_mode == "steps":
            sc.text(
                hdr_after_meter_x + 2.0, py + 7,
                self._trunc(f"{len(notes)}n · {length_bars:.0f}b{derived_mark}", max(60.0, pw - (hdr_after_meter_x - px) - 324.0), 10.5),
                font_size=10.5, bold=True, color=C.from_hex(0xFBBF24 if derived_mark else 0xE2E8F0),
            )
            self._render_step_sequencer_body(ctx, px, py, pw, ph, phrase, voice, notes, length_bars)
        elif self.phrase_view_mode == "score":
            sc.text(
                hdr_after_meter_x + 2.0, py + 7,
                self._trunc(f"{len(notes)}n · {length_bars:.0f}b{derived_mark}", max(60.0, pw - (hdr_after_meter_x - px) - 350.0), 10.5),
                font_size=10.5, bold=True, color=C.from_hex(0xFBBF24 if derived_mark else 0xE2E8F0),
            )
            self._render_phrase_score_body(ctx, px, py, pw, ph, phrase, voice, notes, length_bars, lyrics_text)
        elif self.phrase_view_mode == "draw":
            # Expose Phrase Mask selector (`pr_mask_sel`) directly in `∿ Draw` header too (`BUG-129`)!
            mask_opts_d = self._phrase_mask_dropdown_options(phrase)
            cur_mask_val_d = active_mask_pr.id if active_mask_pr is not None else "off"
            mask_x_d = hdr_after_meter_x
            mask_w_d = min(132.0, max(78.0, (px + pw - 10.0) - mask_x_d - 96.0)) if pw >= 520.0 else 86.0
            nb.dropdown("pr_mask_sel", "", mask_opts_d, value=cur_mask_val_d, rect=(mask_x_d, py + 3.0, mask_w_d, 22.0))
            hdr_draw_x = mask_x_d + mask_w_d + 6.0
            rem_draw_w = (px + pw - 10.0) - hdr_draw_x
            if rem_draw_w >= 48.0:
                sc.text(
                    hdr_draw_x, py + 7,
                    self._trunc(
                        f"{len(notes)}n · {length_bars:g}b · ∿ FREEHAND{derived_mark}",
                        rem_draw_w,
                        10.0,
                        bold=True,
                    ),
                    font_size=10.0, bold=True, color=C.from_hex(0xFBBF24 if derived_mark else (0x34D399 if active_mask_pr is not None else 0x38BDF8)),
                )
            self._render_gesture_draw_body(ctx, px, py, pw, ph, phrase, voice, notes, length_bars)
        else:
            # Phrase Mask Selector ("Fraasimaski" — `SPEC-037` + `SPEC-088` `♫ Context`):
            mask_opts = self._phrase_mask_dropdown_options(phrase)
            cur_mask_val = active_mask_pr.id if active_mask_pr is not None else "off"
            mask_enforced = self._active_mask_enforced(phrase)
            right_ctrl_x = px + pw - (
                324.0 if self._pr_grid_sel is not None
                else (396.0 if pw >= 740.0 else (314.0 if pw >= 560.0 else 152.0))
            )
            mask_x = hdr_after_meter_x
            max_mask_w = max(62.0, right_ctrl_x - (mask_x + (46.0 if active_mask_pr is not None else 6.0)))
            mask_w = min(max_mask_w, 96.0 if (self._pr_grid_sel is not None and active_mask_pr is not None) else (108.0 if self._pr_grid_sel is not None else 134.0))
            nb.dropdown("pr_mask_sel", "", mask_opts, value=cur_mask_val, rect=(mask_x, py + 3.0, mask_w, 22.0))
            hdr_info_x = mask_x + 4.0 + mask_w
            if active_mask_pr is not None:
                nb.button(
                    "btn_pr_mask_enforce",
                    "Lock" if mask_enforced else "Free",
                    accent=C.from_hex(0x059669 if mask_enforced else 0x7C3AED),
                    rect=(mask_x + 3.0 + mask_w, py + 3.0, 36.0, 22.0),
                )
                hdr_info_x = mask_x + 43.0 + mask_w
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
                rk_on = bool(getattr(self, "show_rekey_modal", False))
                if pw >= 740.0:
                    nb.button("btn_pr_rekey", "Re-Key", accent=C.from_hex(0x4F46E5 if rk_on else 0x6366F1), rect=(px + pw - 392.0, py + 3.0, 56.0, 22.0))
                    nb.button("btn_pr_oct_down", "-8va", accent=C.from_hex(0x475569), rect=(px + pw - 332.0, py + 3.0, 36.0, 22.0))
                    nb.button("btn_pr_oct_up", "+8va", accent=C.from_hex(0x475569), rect=(px + pw - 292.0, py + 3.0, 36.0, 22.0))
                else:
                    nb.button("btn_pr_rekey", "Re-Key", accent=C.from_hex(0x4F46E5 if rk_on else 0x6366F1), rect=(px + pw - 310.0, py + 3.0, 54.0, 22.0))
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
            cmp_left_x = self._render_pr_compass_take_bar_button(nb, C, right_x=cp_left_x, bar_y=bar_y, min_x=px + 130.0)
            ctx_left_x = self._render_phrase_track_ctx_take_bar_controls(
                ctx, phrase, right_x=cmp_left_x, bar_y=bar_y, min_x=px + 130.0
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
            cmp_left_x = self._render_pr_compass_take_bar_button(nb, C, right_x=cp_left_x, bar_y=bar_y, min_x=px + 130.0)
            ctx_left_x = self._render_phrase_track_ctx_take_bar_controls(
                ctx, phrase, right_x=cmp_left_x, bar_y=bar_y, min_x=px + 130.0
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

        if is_direct_proc:
            return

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

