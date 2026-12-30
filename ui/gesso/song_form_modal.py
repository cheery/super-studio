"""Song Form Blueprints & Live Provenance-DAG Form Analyzer Modal (`SPEC-105` / `WRK-120`).

Provides:
  - Compact `⊞ Form` Track header trigger (showing subtle amber dot if active Track matches a familiar ABA/ABAB loop)
  - Sleek `layer=10` modal with:
    1) Live Track Form Analysis card (section sequence, familiarity status, density sparkline & creative nudge)
    2) Scale selector (`Short | Medium | Epic`), `Replace/Append` toggle, and `✦ Rnd Form`
    3) 3x3 visual non-ABA blueprint cards with proportional color-coded section previews & 1-click Apply
"""
from __future__ import annotations

import textwrap
from typing import Any

from core.song_forms import (
    SONG_FORM_BLUEPRINTS,
    VALID_FORM_SCALES,
    analyze_track_form,
)
from .shared import *  # noqa: F401,F403


class GessoSongFormMixin:
    def _init_song_form_state(self) -> None:
        self.show_song_form: bool = False
        self._sf_scale: str = "medium"
        self._sf_replace: bool = True
        self._sf_seed: int = 1

    def _wire_song_form_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_tr_song_form")
        def _on_open_song_form(_ctx: Any) -> None:
            self._context_menu = None
            self.show_help = False
            self.show_compose = False
            self.show_song_form = not self.show_song_form

        @nb.on_click("btn_sf_close")
        def _on_sf_close(_ctx: Any) -> None:
            self.show_song_form = False

        @nb.on_change("sf_scale_tabs")
        def _on_sf_scale(ctx: Any) -> None:
            sc_v = str(ctx.value("sf_scale_tabs") or "medium").strip().lower()
            if sc_v in VALID_FORM_SCALES:
                self._sf_scale = sc_v

        @nb.on_click("btn_sf_replace_toggle")
        def _on_sf_replace(_ctx: Any) -> None:
            self._sf_replace = not self._sf_replace

        @nb.on_click("btn_sf_random")
        def _on_sf_random(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not tr.is_editable:
                return
            seed_now = self._sf_seed
            self._sf_seed = (self._sf_seed % 999) + 1
            res = self.run_command(
                format_command(
                    "track.apply_form",
                    tr.id,
                    "random",
                    scale=self._sf_scale,
                    replace=str(self._sf_replace).lower(),
                    seed=seed_now,
                ),
                ctx=ctx,
            )
            if res.ok:
                self.show_song_form = False

        # Strict 1-arg closure factory (`Trap T01` / `BUG-051`) for each blueprint Apply button
        def _make_apply_cb(form_id: str) -> Any:
            def _on_apply(ctx: Any) -> None:
                tr = self._active_track()
                if tr is None or not tr.is_editable:
                    return
                res = self.run_command(
                    format_command(
                        "track.apply_form",
                        tr.id,
                        form_id,
                        scale=self._sf_scale,
                        replace=str(self._sf_replace).lower(),
                    ),
                    ctx=ctx,
                )
                if res.ok:
                    self.show_song_form = False

            return _on_apply

        for bp in SONG_FORM_BLUEPRINTS:
            nb.on_click(f"btn_sf_apply_{bp.id}")(_make_apply_cb(bp.id))

    def _render_song_form_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        C = self.gesso.Color
        track = self._active_track()
        mw = min(784.0, max(620.0, vw - 44.0))
        mh = min(578.0, max(490.0, vh - 58.0))
        mx = max(14.0, (vw - mw) * 0.5)
        my = max(28.0, (vh - mh) * 0.48)

        ov = self.gesso.ScreenCanvas()
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(2, 6, 23, 148))
        ov.hit_region("song_form_backdrop", 0.0, 0.0, vw, vh, capture_drag=False)

        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=10.0,
            fill=C.from_hex(0x0B1222), border_width=1.5, border_color=C.from_hex(0x38BDF8),
        )
        ov.hit_region("song_form_panel", mx, my, mw, mh, capture_drag=False)
        ov.rounded_rect(mx + 1.0, my + 1.0, mw - 2.0, 36.0, corner_radius=9.0, fill=C.from_hex(0x111B33))
        ov.text(
            mx + 14.0, my + 11.0,
            "⊞ Song Form Blueprints & Live Structure Analyzer",
            font_size=12.2, bold=True, color=C.from_hex(0xF8FAFC),
        )
        nb.button("btn_sf_close", "×", accent=C.from_hex(0x475569), rect=(mx + mw - 36.0, my + 6.0, 26.0, 24.0), layer=10)

        # --- 1. Live Provenance-DAG Form Analysis Banner ---
        ay = my + 44.0
        ah = 90.0
        rep = analyze_track_form(self.controller.graph, track) if track is not None else None
        is_fam = rep is not None and rep.familiarity == "familiar"
        is_fresh = rep is not None and rep.familiarity == "fresh"
        bdr_a = 0xF59E0B if is_fam else (0x10B981 if is_fresh else 0x334155)
        bg_a = 0x1D160B if is_fam else (0x0A1E1A if is_fresh else 0x0F172A)
        ov.rounded_rect(
            mx + 14.0, ay, mw - 28.0, ah, corner_radius=7.0,
            fill=C.from_hex(bg_a), border_width=1.2, border_color=C.from_hex(bdr_a),
        )
        if rep is not None:
            pill_txt = "! TUTTU MUOTO" if is_fam else ("✓ TUORE MUOTO" if is_fresh else "◌ LUONNOS")
            pill_bg = 0xB45309 if is_fam else (0x059669 if is_fresh else 0x334155)
            ov.rounded_rect(mx + 24.0, ay + 9.0, 108.0, 20.0, corner_radius=4.0, fill=C.from_hex(pill_bg))
            ov.text(mx + 31.0, ay + 13.0, pill_txt, font_size=9.2, mono=True, bold=True, color=C.from_hex(0xFFFFFF))

            # Density sparkline on the right of the analysis banner
            spark_w = 132.0
            spark_x = mx + mw - 24.0 - spark_w
            title_rem = max(140.0, (spark_x - 10.0) - (mx + 142.0))
            ov.text(
                mx + 142.0, ay + 11.0,
                self._trunc(f"{rep.form_label}   [{rep.sequence}]", title_rem, 11.2, bold=True),
                font_size=11.2, bold=True, color=C.from_hex(0xF8FAFC),
            )
            nudge_w = mw - 54.0 - spark_w
            nudge_cols = max(36, int(nudge_w / 5.5))
            nudge_lines = textwrap.wrap(rep.nudge, width=nudge_cols)[:2]
            for n_i, n_ln in enumerate(nudge_lines):
                ov.text(
                    mx + 24.0, ay + 35.0 + n_i * 13.0,
                    self._trunc(n_ln, nudge_w, 9.6),
                    font_size=9.6, color=C.from_hex(0xFDE68A if is_fam else (0xA7F3D0 if is_fresh else 0xCBD5E1)),
                )
            if rep.sections:
                sec_bars_txt = " · ".join(f"{s.letter}(B{s.start_bar})" for s in rep.sections[:7])
                ov.text(
                    mx + 24.0, ay + 68.0,
                    self._trunc(f"Osiot: {sec_bars_txt}", nudge_w, 8.8, mono=True),
                    font_size=8.8, mono=True, color=C.from_hex(0x94A3B8),
                )
            if rep.density_arc:
                ov.text(spark_x, ay + 8.0, "Tiheyskaari (ääniä)", font_size=8.4, mono=True, color=C.from_hex(0x94A3B8))
                max_d = max(1, max(rep.density_arc))
                n_b = len(rep.density_arc)
                bw_s = max(6.0, min(18.0, (spark_w - 6.0) / max(1, n_b) - 3.0))
                bar_base_y = ay + 73.0
                bar_max_h = 44.0
                for bi, dv in enumerate(rep.density_arc[:10]):
                    bh = max(4.0, (dv / float(max_d)) * bar_max_h)
                    bx_s = spark_x + bi * (bw_s + 3.0)
                    ov.rounded_rect(
                        bx_s, bar_base_y - bh, bw_s, bh, corner_radius=2.0,
                        fill=C.from_hex(0xF59E0B if is_fam else 0x34D399),
                    )
                    ov.text(bx_s + 1.0, bar_base_y + 2.0, str(dv), font_size=7.8, mono=True, color=C.from_hex(0xCBD5E1))
        else:
            ov.text(mx + 24.0, ay + 32.0, "Avaa Track-raita analysoidaksesi sen rakenteen.", font_size=10.5, color=C.from_hex(0x94A3B8))

        # --- 2. Scale & Options Row ---
        cy = ay + ah + 10.0
        nb.segmented_tabs(
            "sf_scale_tabs",
            [("short", "Short (~1:30)"), ("medium", "Medium (~2:30)"), ("epic", "Epic (~4:00)")],
            value=self._sf_scale,
            rect=(mx + 14.0, cy, 286.0, 26.0),
            layer=10,
        )
        rep_lbl = "Replace Markers" if self._sf_replace else "Append Markers"
        nb.button(
            "btn_sf_replace_toggle",
            rep_lbl,
            accent=C.from_hex(0x334155 if self._sf_replace else 0x0F766E),
            rect=(mx + 310.0, cy, 126.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_sf_random",
            "✦ Rnd Form",
            accent=C.from_hex(0xD97706),
            rect=(mx + mw - 114.0, cy, 100.0, 26.0),
            layer=10,
        )

        # --- 3. 3x3 Visual Non-ABA Blueprint Grid ---
        gy0 = cy + 36.0
        cols = 3
        rows = 3
        gap_x = 10.0
        gap_y = 10.0
        card_w = (mw - 28.0 - gap_x * (cols - 1)) / cols
        card_h = max(106.0, (my + mh - 14.0 - gy0 - gap_y * (rows - 1)) / rows)
        sc_mult = VALID_FORM_SCALES.get(self._sf_scale, 1.0)
        can_edit = track is not None and track.is_editable

        for idx, bp in enumerate(SONG_FORM_BLUEPRINTS[:9]):
            r_i = idx // cols
            c_i = idx % cols
            cx_k = mx + 14.0 + c_i * (card_w + gap_x)
            cy_k = gy0 + r_i * (card_h + gap_y)
            is_match = rep is not None and rep.form_id == bp.id
            ov.rounded_rect(
                cx_k, cy_k, card_w, card_h, corner_radius=7.0,
                fill=C.from_hex(0x111C31 if is_match else 0x0F172A),
                border_width=1.4 if is_match else 1.0,
                border_color=C.from_hex(0x10B981 if is_match else 0x1E293B),
            )
            ov.text(
                cx_k + 10.0, cy_k + 8.0,
                self._trunc(bp.name, card_w - 20.0, 10.5, bold=True),
                font_size=10.5, bold=True, color=C.from_hex(0xF8FAFC),
            )
            tot_b_bp = sum(max(2, int(round(s.bars * sc_mult))) for s in bp.sections)
            ov.text(
                cx_k + 10.0, cy_k + 25.0,
                self._trunc(f"{bp.formula}  ({tot_b_bp}b)", card_w - 20.0, 8.8, mono=True),
                font_size=8.8, mono=True, color=C.from_hex(0x38BDF8),
            )

            # Miniature proportional color-coded section bar preview!
            bar_x = cx_k + 10.0
            bar_y = cy_k + 42.0
            bar_w = card_w - 20.0
            bar_h = 10.0
            cur_x = bar_x
            for sec in bp.sections:
                sb_i = max(2, int(round(sec.bars * sc_mult)))
                seg_w = max(4.0, (sb_i / float(max(1, tot_b_bp))) * bar_w - 2.0)
                col_hex = int(sec.color.lstrip("#"), 16)
                ov.rounded_rect(cur_x, bar_y, seg_w, bar_h, corner_radius=2.5, fill=C.from_hex(col_hex))
                cur_x += seg_w + 2.0

            tag_cols = max(24, int((card_w - 20.0) / 4.8))
            tag_lines = textwrap.wrap(bp.tagline, width=tag_cols)[:2]
            for t_i, t_ln in enumerate(tag_lines):
                ov.text(
                    cx_k + 10.0, cy_k + 57.0 + t_i * 12.0,
                    self._trunc(t_ln, card_w - 20.0, 8.5),
                    font_size=8.5, color=C.from_hex(0x94A3B8),
                )
            nb.button(
                f"btn_sf_apply_{bp.id}",
                "Apply Markers" if can_edit else "Derived (Thaw)",
                accent=C.from_hex(0x0F766E if can_edit else 0x334155),
                rect=(cx_k + 10.0, cy_k + card_h - 28.0, card_w - 20.0, 22.0),
                layer=10,
            )

        ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)
