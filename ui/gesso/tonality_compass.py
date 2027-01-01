"""Live Tonality & Meter Compass Assistant for Gesso Phrase Editor (`SPEC-110` / `WRK-134`).

Mirrors the ergonomics of `GessoCounterpointMixin` (`⇄ CP`):
  - Compact `◎ Key` (`btn_pr_compass_toggle`) button right beside `⇄ CP` in Phrase Editor Bottom Take Bar
  - Per-phrase persistent settings (`compass_enabled`, `compass_lens`, `compass_target_key` in `phrase.metadata`,
    omitted when off/default for zero `v1` hash drift)
  - Sleek `layer=10` Compass Popover with:
    * Overlay tabs: `Overlay Off | Tonal Lens | Atonal / 12-Tone`
    * Target key override (`#key` auto or explicit Root + Mode)
    * Live Tonality Gravity diagnosis (Target vs. Detected, confidence, drift reason, bar drift list)
    * Live 12-Pitch-Class Coverage Strip (`C..B` highlighting used vs. unused pitch classes for atonal/chromatic work)
    * Live Meter & Grouping Gravity diagnosis (Declared vs. Felt grouping, flat-pulse / competing-meter alerts)
    * 1-click `✓ Set #key -> <Detected>` and `⇄ Open Re-Key…`
  - Live Piano Roll Overlay (`_draw_pr_compass_overlay`):
    * Subtle outline & `≠` badge on out-of-scale notes (`Tonal` lens) or novel pitch-class cues (`Atonal` lens)
    * Top-of-grid bar-drift ticks on bars that drift tonally or metrically
    * Compact top-right HUD pill cleanly stacked beneath `⇄ CP` HUD when both are enabled
"""
from __future__ import annotations

from typing import Any

from core.kinds import beats_per_bar
from core.procedural import SCALE_INTERVALS, parse_key_signature
from core.rekey import (
    REKEY_MODES,
    REKEY_MODE_LABELS,
    REKEY_ROOTS,
    format_key_signature,
    split_key_signature,
)
from core.tonality_compass import (
    PITCH_CLASS_NAMES,
    VALID_COMPASS_LENSES,
    CompassReport,
    analyze_tonality_and_meter,
)
from .shared import *  # noqa: F401,F403

_CMP_ROOT_OPTS: list[tuple[str, str]] = [("auto", "#key (Auto)")] + [(r, r) for r in REKEY_ROOTS]
_CMP_MODE_OPTS: list[tuple[str, str]] = [(m, REKEY_MODE_LABELS[m]) for m in REKEY_MODES]


class GessoTonalityCompassMixin:
    def _init_compass_state(self) -> None:
        self.compass_overlay_enabled: bool = False
        self.compass_lens: str = "tonal"        # "tonal" | "atonal"
        self.compass_target_key: str = ""       # "" -> follow #project.key, else explicit e.g. "D minor"
        self.show_compass_modal: bool = False
        self._cmp_synced_pid: str | None = None
        self._cmp_synced_tuple: tuple[bool, str, str] | None = None
        self._cmp_cache: dict[tuple[Any, ...], CompassReport] = {}

    # --- Per-Phrase Persistent Settings (`phrase.metadata`) ---

    @staticmethod
    def _read_phrase_compass_meta(phrase: Node | None) -> tuple[bool, str, str]:
        if phrase is None:
            return False, "tonal", ""
        m = phrase.metadata or {}
        en = bool(m.get("compass_enabled", False))
        ln = str(m.get("compass_lens") or "tonal").strip().lower()
        if ln not in VALID_COMPASS_LENSES:
            ln = "tonal"
        tk = str(m.get("compass_target_key") or "").strip()
        return en, ln, tk

    def _sync_compass_from_phrase(self, phrase: Node | None) -> None:
        if phrase is None:
            return
        saved = self._read_phrase_compass_meta(phrase)
        if phrase.id != self._cmp_synced_pid or saved != self._cmp_synced_tuple:
            self._cmp_synced_pid = phrase.id
            self._cmp_synced_tuple = saved
            self.compass_overlay_enabled, self.compass_lens, self.compass_target_key = saved

    def _persist_compass_to_active_phrase(self, phrase: Node | None = None) -> None:
        focal = self._focal_node()
        if phrase is None:
            if focal is None or focal.kind != "phrase":
                return
            phrase = focal
        if phrase.id not in self.controller.graph:
            return
        en = bool(self.compass_overlay_enabled)
        ln = self.compass_lens if self.compass_lens in VALID_COMPASS_LENSES else "tonal"
        tk = str(self.compass_target_key or "").strip()
        patch: dict[str, Any] = {
            "compass_enabled": True if en else None,
            "compass_lens": ln if (en or ln != "tonal") else None,
            "compass_target_key": tk if tk else None,
        }
        cur_saved = self._read_phrase_compass_meta(phrase)
        new_saved = (en, ln if (en or ln != "tonal") else "tonal", tk)
        if cur_saved != new_saved:
            self.controller.update_metadata(phrase.id, patch)
        self._cmp_synced_pid = phrase.id
        self._cmp_synced_tuple = new_saved

    def _effective_compass_target_key(self) -> str:
        if self.compass_target_key:
            return self.compass_target_key
        kn = self.controller.graph.get_tag_node("project.key")
        if kn is not None:
            v = str(kn.payload.get("value") or kn.payload.get("text") or "").strip()
            if v:
                return v
        return "C major"

    def _cached_compass_report(self, phrase: Node | None) -> CompassReport | None:
        if phrase is None or phrase.kind != "phrase":
            return None
        notes = list(phrase.payload.get("notes") or ())
        target_key = self._effective_compass_target_key()
        ts = self._phrase_time_sig(phrase)
        lb = float(phrase.payload.get("length_bars", 4.0) or 4.0)
        sig = (
            phrase.id,
            phrase.content_hash,
            target_key,
            ts,
            round(lb, 3),
        )
        rep = self._cmp_cache.get(sig)
        if rep is None:
            if len(self._cmp_cache) > 64:
                self._cmp_cache.clear()
            rep = analyze_tonality_and_meter(
                notes,
                target_key=target_key,
                time_sig=ts,
                length_bars=lb,
            )
            self._cmp_cache[sig] = rep
        return rep

    # --- Widget Handlers ---

    def _wire_compass_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_pr_compass_toggle")
        def _on_compass_btn(ctx: Any) -> None:
            self._sync_compass_from_phrase(self._active_phrase())
            self.show_compass_modal = not self.show_compass_modal
            if self.show_compass_modal:
                self.show_cp_modal = False
                self.show_rekey_modal = False
            self._render_studio(ctx)

        @nb.on_click("btn_cmp_close")
        def _on_cmp_close(ctx: Any) -> None:
            self.show_compass_modal = False
            self._render_studio(ctx)

        @nb.on_click("btn_cmp_done")
        def _on_cmp_done(ctx: Any) -> None:
            self.show_compass_modal = False
            self._render_studio(ctx)

        @nb.on_change("cmp_overlay_tabs")
        def _on_cmp_overlay_tabs(ctx: Any) -> None:
            val = str(ctx.value("cmp_overlay_tabs") or "off").strip().lower()
            if val == "off":
                self.compass_overlay_enabled = False
            elif val in VALID_COMPASS_LENSES:
                self.compass_overlay_enabled = True
                self.compass_lens = val
            self._persist_compass_to_active_phrase()
            self._render_studio(ctx)

        @nb.on_change("cmp_target_root")
        def _on_cmp_target_root(ctx: Any) -> None:
            rv = str(ctx.value("cmp_target_root") or "auto").strip()
            if rv == "auto":
                self.compass_target_key = ""
            else:
                _cur_r, cur_m = split_key_signature(self._effective_compass_target_key())
                self.compass_target_key = format_key_signature(rv, cur_m)
            self._persist_compass_to_active_phrase()
            self._render_studio(ctx)

        @nb.on_change("cmp_target_mode")
        def _on_cmp_target_mode(ctx: Any) -> None:
            mv = str(ctx.value("cmp_target_mode") or "major").strip().lower()
            cur_r, _cur_m = split_key_signature(self._effective_compass_target_key())
            self.compass_target_key = format_key_signature(cur_r, mv)
            self._persist_compass_to_active_phrase()
            self._render_studio(ctx)

        @nb.on_click("btn_cmp_adopt_key")
        def _on_cmp_adopt_key(ctx: Any) -> None:
            phrase = self._active_phrase()
            rep = self._cached_compass_report(phrase)
            if rep is None or rep.tonal_status in ("empty", "atonal"):
                return
            det = rep.detected_key
            res = self.run_command(format_command("node.set", "#project.key", det), ctx=ctx, toast=False)
            if res.ok:
                self.compass_target_key = ""
                self._persist_compass_to_active_phrase(phrase)
                ctx.toast(f"Project #key -> {det}")
            self._render_studio(ctx)

        @nb.on_click("btn_cmp_adopt_meter")
        def _on_cmp_adopt_meter(ctx: Any) -> None:
            phrase = self._active_phrase()
            rep = self._cached_compass_report(phrase)
            if phrase is None or rep is None or not rep.suggested_meter:
                return
            ts_new = rep.suggested_meter
            res = self.run_command(format_command("phrase.set_meter", phrase.id, ts_new), ctx=ctx, toast=False)
            if res.ok:
                ctx.toast(f"Phrase meter -> {ts_new}")
            self._render_studio(ctx)

        @nb.on_click("btn_cmp_open_rekey")
        def _on_cmp_open_rekey(ctx: Any) -> None:
            phrase = self._active_phrase()
            rep = self._cached_compass_report(phrase)
            self.show_compass_modal = False
            if hasattr(self, "_open_rekey_modal_for_phrase"):
                self._open_rekey_modal_for_phrase(phrase.id if phrase is not None else None, ctx=ctx)
                if rep is not None and rep.tonal_status in ("relative_drift", "key_drift"):
                    dr, dm = split_key_signature(rep.detected_key)
                    tr, tm = split_key_signature(rep.target_key)
                    self._rk_from_root, self._rk_from_mode = dr, dm
                    self._rk_to_root, self._rk_to_mode = tr, tm
                    self._rk_user_picked_to = True
                    self._rk_detect_hint = f"Compass: {rep.detected_key} -> {rep.target_key}"
            self._render_studio(ctx)

    # --- Compact `◎ Key` Button in Phrase Editor Bottom Take Bar (beside `⇄ CP`) ---

    def _render_pr_compass_take_bar_button(
        self,
        nb: Any,
        C: Any,
        *,
        right_x: float,
        bar_y: float,
        min_x: float,
    ) -> float:
        """Draw compact `◎ Key` button beside `⇄ CP` in Phrase Editor Bottom Take Bar."""
        phrase = self._active_phrase()
        self._sync_compass_from_phrase(phrase)
        btn_w = 58.0
        if right_x - btn_w - 6.0 < min_x:
            return right_x
        bx = right_x - btn_w - 6.0
        acc = 0x334155
        lbl = "◎ Key"
        if self.show_compass_modal:
            acc = 0x0284C7
        elif self.compass_overlay_enabled:
            if self.compass_lens == "atonal":
                acc = 0x7C3AED
                lbl = "◎ Atn"
            else:
                rep = self._cached_compass_report(phrase)
                if rep is not None and (
                    rep.tonal_status in ("relative_drift", "key_drift")
                    or rep.meter_status == "drifting"
                ):
                    acc = 0xD97706
                elif rep is not None and rep.tonal_status == "atonal":
                    acc = 0x7C3AED
                    lbl = "◎ Atn"
                else:
                    acc = 0x059669
        nb.button("btn_pr_compass_toggle", lbl, accent=C.from_hex(acc), rect=(bx, bar_y + 2.0, btn_w, 28.0))
        return bx

    # --- Live Piano Roll Overlay (`_draw_pr_compass_overlay`) ---

    def _draw_pr_compass_overlay(
        self,
        sc: Any,
        C: Any,
        phrase: Node | None,
        *,
        notes: Sequence[Mapping[str, Any]],
        grid_x: float,
        grid_y0: float,
        grid_w: float,
        grid_h: float,
        row_h: float,
        bpb: float,
    ) -> None:
        if phrase is None:
            return
        self._sync_compass_from_phrase(phrase)
        if not self.compass_overlay_enabled:
            return
        rep = self._cached_compass_report(phrase)
        if rep is None:
            return

        px_b = max(8.0, float(self.pr_px_per_beat))
        left_b = float(self.pr_left_beat)
        top_p = int(self.pr_top_pitch)

        # 1. Per-note halos (Tonal: amber/rose border + `≠` on out-of-scale notes; Atonal: violet glow on first appearance of each PC)
        seen_pcs: set[int] = set()
        for idx, nt in enumerate(notes):
            pitch = int(nt.get("pitch", 60))
            row = top_p - pitch
            if not (0 <= row < VISIBLE_PITCH_ROWS):
                continue
            sb = float(nt.get("start_beat", 0.0))
            dur = _note_dur(nt)
            nx = grid_x + (sb - left_b) * px_b
            nw = max(10.0, dur * px_b)
            if nx + nw < grid_x or nx > grid_x + grid_w:
                continue
            ny = grid_y0 + row * row_h + 1.5
            nh = max(6.0, row_h - 3.0)
            cx0 = max(grid_x, nx)
            cx1 = min(grid_x + grid_w, nx + nw)
            if cx1 <= cx0:
                continue

            if self.compass_lens == "atonal":
                pc = pitch % 12
                if pc not in seen_pcs:
                    seen_pcs.add(pc)
                    sc.rounded_rect(
                        cx0 - 0.5, ny - 0.5, (cx1 - cx0) + 1.0, nh + 1.0,
                        corner_radius=3.5, fill=C(0, 0, 0, 0),
                        border_width=1.4, border_color=C.from_hex(0xC084FC),
                    )
            else:
                role = rep.note_roles[idx] if idx < len(rep.note_roles) else "in_scale"
                if role == "out_of_scale":
                    sc.rounded_rect(
                        cx0 - 1.0, ny - 1.0, (cx1 - cx0) + 2.0, nh + 2.0,
                        corner_radius=4.0, fill=C(244, 63, 94, 42),
                        border_width=1.6, border_color=C.from_hex(0xFB7185),
                    )
                    if (cx1 - cx0) >= 14.0 and nh >= 10.0:
                        sc.text(cx1 - 9.0, ny + max(0.0, (nh - 9.0) * 0.5), "≠", font_size=8.5, mono=True, bold=True, color=C.from_hex(0xFDA4AF))

        # 2. Top-of-grid bar drift strips (tonal drift = rose/amber, meter drift = sky/amber)
        if self.compass_lens == "tonal":
            for br in rep.bars:
                if not (br.is_tonal_drift or br.is_meter_drift):
                    continue
                bx0 = grid_x + ((br.bar_index - 1) * bpb - left_b) * px_b
                bx1 = grid_x + (br.bar_index * bpb - left_b) * px_b
                x0c = max(grid_x, bx0)
                x1c = min(grid_x + grid_w, bx1)
                if x1c - x0c < 8.0:
                    continue
                col = 0xFB7185 if br.is_tonal_drift else 0xF59E0B
                sc.rounded_rect(x0c + 1.0, grid_y0 + 1.0, max(4.0, x1c - x0c - 2.0), 4.0, corner_radius=2.0, fill=C.from_hex(col))

        # 3. Compact top-right HUD pill (stacks cleanly below `⇄ CP` HUD if CP overlay is also active!)
        hud_y = grid_y0 + (32.0 if getattr(self, "cp_overlay_enabled", False) else 8.0)
        if self.compass_lens == "atonal":
            hud_txt = f"◎ Atonal {rep.distinct_pcs}/12 (H={rep.entropy:.2f}) · {rep.detected_grouping}"
            bdr, fg, bg = 0xC084FC, 0xF3E8FF, (38, 16, 62, 224)
        elif rep.tonal_status in ("relative_drift", "key_drift") or rep.meter_status == "drifting":
            hud_txt = rep.hud_summary
            bdr, fg, bg = 0xF59E0B, 0xFEF3C7, (45, 24, 8, 228)
        elif rep.tonal_status == "atonal":
            hud_txt = rep.hud_summary
            bdr, fg, bg = 0xA78BFA, 0xEDE9FE, (34, 18, 56, 226)
        else:
            hud_txt = rep.hud_summary
            bdr, fg, bg = 0x10B981, 0xD1FAE5, (6, 36, 28, 222)

        hud_w = min(grid_w - 24.0, max(180.0, len(hud_txt) * 6.3 + 22.0))
        hud_x = grid_x + grid_w - hud_w - 10.0
        sc.rounded_rect(
            hud_x, hud_y, hud_w, 22.0, corner_radius=6.0,
            fill=C(*bg), border_width=1.0, border_color=C.from_hex(bdr),
        )
        sc.text(
            hud_x + 9.0, hud_y + 5.0,
            self._trunc(hud_txt, hud_w - 16.0, 9.2, mono=True),
            font_size=9.2, mono=True, bold=True, color=C.from_hex(fg),
        )

    # --- Sleek `layer=10` Tonality & Meter Compass Popover ---

    def _render_compass_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        C = self.gesso.Color
        phrase = self._active_phrase()
        self._sync_compass_from_phrase(phrase)
        rep = self._cached_compass_report(phrase)

        mw, mh = 532.0, 486.0
        mx = max(16.0, (vw - mw) * 0.5)
        my = max(44.0, (vh - mh) * 0.44)

        ov = self.gesso.ScreenCanvas()
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(2, 6, 23, 128))
        ov.hit_region("compass_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)
        bdr_col = 0xC084FC if self.compass_lens == "atonal" else 0x38BDF8
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=10.0,
            fill=C.from_hex(0x0B1222), border_width=1.5, border_color=C.from_hex(bdr_col),
        )
        ov.hit_region("compass_card", mx, my, mw, mh, capture_drag=False, layer=10)
        ov.rounded_rect(mx + 1.0, my + 1.0, mw - 2.0, 36.0, corner_radius=9.0, fill=C.from_hex(0x111B33))
        ov.text(
            mx + 14.0, my + 11.0,
            "◎ Tonality & Meter Compass",
            font_size=12.5, bold=True, color=C.from_hex(0xF8FAFC),
        )
        nb.button("btn_cmp_close", "×", accent=C.from_hex(0x475569), rect=(mx + mw - 36.0, my + 6.0, 26.0, 24.0), layer=10)

        # --- Section 1: Lens & Target Key ---
        y = my + 48.0
        ov.text(mx + 14.0, y, "1 · LIVE OVERLAY & LENS (SAVED PER PHRASE)", font_size=9.2, mono=True, bold=True, color=C.from_hex(0x38BDF8))
        y += 18.0
        ov_val = "off" if not self.compass_overlay_enabled else self.compass_lens
        nb.segmented_tabs(
            "cmp_overlay_tabs",
            [("off", "Overlay Off"), ("tonal", "Tonal Lens"), ("atonal", "Atonal / 12-Tone")],
            value=ov_val,
            rect=(mx + 14.0, y, mw - 28.0, 26.0),
            layer=10,
        )
        y += 34.0
        eff_key = self._effective_compass_target_key()
        cur_r, cur_m = split_key_signature(eff_key)
        dd_r_val = "auto" if not self.compass_target_key else cur_r
        ov.text(mx + 14.0, y + 6.0, "Target Key:", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown("cmp_target_root", "", _CMP_ROOT_OPTS, value=dd_r_val, rect=(mx + 96.0, y, 134.0, 26.0), layer=10)
        nb.dropdown("cmp_target_mode", "", _CMP_MODE_OPTS, value=cur_m, rect=(mx + 238.0, y, 138.0, 26.0), layer=10)
        ov.text(
            mx + 384.0, y + 7.0,
            self._trunc(f"({eff_key})", 136.0, 9.2, mono=True),
            font_size=9.2, mono=True, color=C.from_hex(0x64748B),
        )
        y += 36.0

        # --- Section 2: Tonality Gravity & 12-Tone Coverage ---
        ov.text(mx + 14.0, y, "2 · TONALITY GRAVITY & 12-TONE COVERAGE", font_size=9.2, mono=True, bold=True, color=C.from_hex(0x34D399))
        y += 16.0
        t_box_h = 136.0
        ov.rounded_rect(
            mx + 14.0, y, mw - 28.0, t_box_h, corner_radius=6.0,
            fill=C.from_hex(0x0E182E), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        if rep is not None and rep.tonal_status != "empty":
            status_map = {
                "on_key": ("ON KEY", 0x065F46, 0x34D399),
                "relative_drift": ("RELATIVE DRIFT", 0x78350F, 0xFBBF24),
                "key_drift": ("KEY DRIFT", 0x7F1D1D, 0xFB7185),
                "atonal": ("ATONAL / CHROM", 0x4C1D95, 0xC084FC),
            }
            s_lbl, s_bg, s_fg = status_map.get(rep.tonal_status, ("INFO", 0x1E293B, 0x94A3B8))
            ov.rounded_rect(mx + 22.0, y + 8.0, 118.0, 20.0, corner_radius=4.0, fill=C.from_hex(s_bg), border_width=1.0, border_color=C.from_hex(s_fg))
            ov.text(mx + 30.0, y + 12.0, s_lbl, font_size=9.0, mono=True, bold=True, color=C.from_hex(s_fg))
            ov.text(
                mx + 148.0, y + 12.0,
                self._trunc(
                    f"Felt: {rep.detected_key} ({rep.tonal_confidence_pct:.0f}%)  ·  In-Scale: {rep.target_in_scale_pct:.0f}%",
                    mw - 170.0, 9.6, mono=True,
                ),
                font_size=9.6, mono=True, bold=True, color=C.from_hex(0xF8FAFC),
            )
            ov.text(
                mx + 22.0, y + 34.0,
                self._trunc(rep.tonal_reason, mw - 44.0, 9.0, mono=False),
                font_size=9.0, color=C.from_hex(0xCBD5E1),
            )
            # Per-bar drift or runner-up keys line
            if rep.tonal_drift_bars:
                b_str = ", ".join(f"B{b}" for b in rep.tonal_drift_bars[:10])
                ov.text(
                    mx + 22.0, y + 52.0,
                    self._trunc(f"Drift bars: {b_str}  ({rep.out_of_scale_count} out-of-scale notes)", mw - 44.0, 8.8, mono=True),
                    font_size=8.8, mono=True, color=C.from_hex(0xFCA5A5),
                )
            elif rep.top_candidates:
                alts = "  ·  ".join(f"{c.key} ({c.in_scale_pct:.0f}%)" for c in rep.top_candidates[:3])
                ov.text(
                    mx + 22.0, y + 52.0,
                    self._trunc(f"Top pulls: {alts}", mw - 44.0, 8.6, mono=True),
                    font_size=8.6, mono=True, color=C.from_hex(0x94A3B8),
                )

            # 12-Pitch-Class Coverage Strip (`C C# D ... B`)
            ov.text(
                mx + 22.0, y + 74.0,
                f"12-Tone Pitch Classes ({rep.distinct_pcs}/12 used · entropy {rep.entropy:.2f}):",
                font_size=8.6, mono=True, color=C.from_hex(0x94A3B8),
            )
            cell_w = (mw - 48.0 - 11.0 * 3.0) / 12.0
            t_root_pc, t_mode = parse_key_signature(rep.target_key)
            t_scale = frozenset((t_root_pc + iv) % 12 for iv in SCALE_INTERVALS.get(t_mode, SCALE_INTERVALS["major"]))
            for pc in range(12):
                cx = mx + 22.0 + pc * (cell_w + 3.0)
                cy = y + 90.0
                cnt = rep.pitch_class_counts[pc]
                if cnt > 0:
                    if self.compass_lens == "atonal":
                        c_fill, c_bdr, c_txt = 0x3B0764, 0xC084FC, 0xF3E8FF
                    elif pc == t_root_pc:
                        c_fill, c_bdr, c_txt = 0x065F46, 0x34D399, 0xECFDF5
                    elif pc in t_scale:
                        c_fill, c_bdr, c_txt = 0x1E3A5F, 0x38BDF8, 0xE0F2FE
                    else:
                        c_fill, c_bdr, c_txt = 0x7F1D1D, 0xFB7185, 0xFFE4E6
                else:
                    c_fill, c_bdr, c_txt = 0x0F172A, 0x1E293B, 0x475569
                ov.rounded_rect(cx, cy, cell_w, 34.0, corner_radius=4.0, fill=C.from_hex(c_fill), border_width=1.0, border_color=C.from_hex(c_bdr))
                ov.text(cx + 4.0, cy + 4.0, PITCH_CLASS_NAMES[pc], font_size=8.6, mono=True, bold=(cnt > 0), color=C.from_hex(c_txt))
                ov.text(cx + 4.0, cy + 18.0, str(cnt) if cnt > 0 else "·", font_size=8.2, mono=True, color=C.from_hex(c_txt))
        else:
            ov.text(mx + 22.0, y + 54.0, "Draw at least 2 notes in the Phrase Editor to analyze tonality.", font_size=9.6, color=C.from_hex(0x94A3B8))

        y += t_box_h + 14.0

        # --- Section 3: Meter & Grouping Compass ---
        ov.text(mx + 14.0, y, "3 · METER & GROUPING GRAVITY", font_size=9.2, mono=True, bold=True, color=C.from_hex(0xFBBF24))
        y += 16.0
        m_box_h = 100.0
        ov.rounded_rect(
            mx + 14.0, y, mw - 28.0, m_box_h, corner_radius=6.0,
            fill=C.from_hex(0x0E182E), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        if rep is not None and rep.meter_status != "empty":
            m_map = {
                "locked": ("LOCKED", 0x065F46, 0x34D399),
                "syncopated": ("SYNCOPATED", 0x1E3A5F, 0x38BDF8),
                "ambiguous": ("FLAT / WEAK", 0x78350F, 0xFBBF24),
                "drifting": ("METER DRIFT", 0x7F1D1D, 0xFB7185),
            }
            ml, mbg, mfg = m_map.get(rep.meter_status, ("INFO", 0x1E293B, 0x94A3B8))
            ov.rounded_rect(mx + 22.0, y + 8.0, 98.0, 20.0, corner_radius=4.0, fill=C.from_hex(mbg), border_width=1.0, border_color=C.from_hex(mfg))
            ov.text(mx + 29.0, y + 12.0, ml, font_size=9.0, mono=True, bold=True, color=C.from_hex(mfg))
            has_sugg_btn = bool(rep.suggested_meter and phrase is not None and phrase.is_editable)
            hdr_max_w = (mw - 244.0) if has_sugg_btn else (mw - 150.0)
            ov.text(
                mx + 128.0, y + 12.0,
                self._trunc(f"Meter: {rep.declared_meter}  ·  Felt: {rep.felt_meter} ({rep.meter_confidence_pct:.0f}%)", hdr_max_w, 9.5, mono=True),
                font_size=9.5, mono=True, bold=True, color=C.from_hex(0xF8FAFC),
            )
            if has_sugg_btn:
                nb.button(
                    "btn_cmp_adopt_meter",
                    f"✓ Use {rep.suggested_meter}",
                    accent=C.from_hex(0x059669),
                    rect=(mx + mw - 110.0, y + 6.0, 88.0, 24.0),
                    layer=10,
                )
            ov.text(
                mx + 22.0, y + 35.0,
                self._trunc(rep.meter_reason, mw - 44.0, 9.0, mono=False),
                font_size=9.0, color=C.from_hex(0xCBD5E1),
            )
            metrics_parts = [
                f"Beat-1: {rep.downbeat_pct:.0f}%",
                f"Off-beat: {rep.offbeat_pct:.0f}%",
            ]
            if rep.barline_crossings > 0:
                metrics_parts.append(f"Ties: {rep.barline_crossings}")
            if rep.meter_drift_bars:
                mb_str = ", ".join(f"B{b}" for b in rep.meter_drift_bars[:8])
                metrics_parts.append(f"Off bars: {mb_str}")
                m_line_col = 0xFCD34D
            else:
                metrics_parts.append(f"Group: {rep.detected_grouping}")
                m_line_col = 0x94A3B8
            ov.text(
                mx + 22.0, y + 54.0,
                self._trunc("  ·  ".join(metrics_parts), mw - 44.0, 8.6, mono=True),
                font_size=8.6, mono=True, color=C.from_hex(m_line_col),
            )
            if rep.top_meter_candidates:
                fit_str = "  ·  ".join(f"{c.time_sig} ({c.fit_pct:.0f}%)" for c in rep.top_meter_candidates[:3])
                prefix_lbl = f"Suggested: {rep.suggested_meter}  |  Fits: " if rep.suggested_meter else "Top meter fits: "
                ov.text(
                    mx + 22.0, y + 74.0,
                    self._trunc(f"{prefix_lbl}{fit_str}", mw - 44.0, 8.6, mono=True),
                    font_size=8.6, mono=True, bold=bool(rep.suggested_meter),
                    color=C.from_hex(0x34D399 if rep.suggested_meter else 0x64748B),
                )
        else:
            ov.text(mx + 22.0, y + 36.0, "Add at least 3 notes to analyze meter & internal grouping.", font_size=9.4, color=C.from_hex(0x94A3B8))

        # --- Action Footer ---
        fy = my + mh - 40.0
        can_adopt = bool(rep is not None and rep.tonal_status in ("relative_drift", "key_drift"))
        if can_adopt and rep is not None:
            nb.button(
                "btn_cmp_adopt_key",
                self._trunc(f"✓ Set #key → {rep.detected_key}", 180.0, 10.0),
                accent=C.from_hex(0x059669),
                rect=(mx + 14.0, fy, 192.0, 28.0),
                layer=10,
            )
            nb.button(
                "btn_cmp_open_rekey",
                "⇄ Open Re-Key…",
                accent=C.from_hex(0x4F46E5),
                rect=(mx + 214.0, fy, 138.0, 28.0),
                layer=10,
            )
        else:
            nb.button(
                "btn_cmp_open_rekey",
                "⇄ Open Re-Key…",
                accent=C.from_hex(0x4F46E5),
                rect=(mx + 14.0, fy, 146.0, 28.0),
                layer=10,
            )
        nb.button("btn_cmp_done", "Done", accent=C.from_hex(0x334155), rect=(mx + mw - 94.0, fy, 80.0, 28.0), layer=10)

        ctx.patch_overlay("modal_popover", ov, z_layer=10)
