"""Gesso UI mixin for Counterpoint & Voice-Leading Assist Tools (`SPEC-092` / `WRK-101`).

Provides:
  - Toggleable Piano Roll & Track Roll two-voice interval & motion overlay (`Baroque/Strict` vs `Dark/Modern` lens)
  - Per-phrase persistent Counterpoint settings (`cp_enabled`, `cp_lens`, `cp_ref_phrase_id` in `phrase.metadata`,
    omitted when off/default for zero `v1` hash drift, syncing automatically on phrase switch & Undo/Redo)
  - Live Polyphonic Self-Analysis (`Self · Upper vs Bass`) for multi-voice phrases without duplicate shadows,
    plus automatic Track-Context ghost sibling, `phrase.counterpoint` companion, split-voice sibling, or manual pick
  - Sleek `layer=10` Counterpoint Assistant Popover (`⇄ CP`) with live diagnostics, 1-click provenance-linked
    companion-line generator (`Contrary Shadow`, `Lament Bass`, `3rd/6th Halo`, `4-3/7-6/9-8 Suspensions`),
    and `max_voices` Polyphonic Voice Separator (`Max 2 | Max 3 | Max 4 | Auto ≤6`)
"""
from __future__ import annotations

from core.counterpoint import (
    CounterpointReport,
    STYLE_DISPLAY_LABELS,
    VALID_CP_LENSES,
    VALID_CP_REGISTERS,
    VALID_CP_STYLES,
    analyze_two_voice_counterpoint,
)
from core.voice_separation import VoiceSeparationConfig, separate_voices
from .shared import *  # noqa: F401,F403

_STYLE_HINTS: dict[str, str] = {
    "contrary": "Opposes melody contour in contrary/oblique motion; avoids ‖5 & ‖8.",
    "lament": "Descending chromatic/diatonic lament bass (passus duriusculus).",
    "halo": "Luminous 3rd & 6th imperfect consonances with smooth breathing.",
    "suspension": "Prepares consonances, holds into 4-3 / 7-6 / 9-8, resolves by step.",
}

_CP_MOTION_ARROW: dict[str, str] = {
    "contrary": "⇄",
    "oblique": "→",
    "similar": "↗",
    "parallel": "‖",
    "static": "·",
    "start": "",
}


class GessoCounterpointMixin:
    def _init_counterpoint_state(self) -> None:
        self.cp_overlay_enabled: bool = False
        self.cp_lens: str = "strict"            # "strict" | "dark"
        self.cp_ref_phrase_id: str = "auto"     # "auto" | "self" | explicit phrase_id
        self.show_cp_modal: bool = False
        self._cp_gen_style: str = "contrary"    # contrary | lament | halo | suspension
        self._cp_gen_register: str = "auto"     # auto | above | below
        self._cp_gen_seed: int = 0
        self._cp_split_max_voices: int = 6
        self._cp_synced_pid: str | None = None
        self._cp_synced_tuple: tuple[bool, str, str] | None = None
        self._cp_analysis_cache: dict[tuple[Any, ...], CounterpointReport] = {}
        self._cp_self_split_cache: dict[tuple[str, str], tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}

    # --- Per-Phrase Persistent Settings (`phrase.metadata`, `BUG-120`) ---

    @staticmethod
    def _read_phrase_cp_meta(phrase: Node | None) -> tuple[bool, str, str]:
        if phrase is None:
            return False, "strict", "auto"
        m = phrase.metadata or {}
        enabled = bool(m.get("cp_enabled", False))
        lens = str(m.get("cp_lens") or "strict").strip().lower()
        if lens not in VALID_CP_LENSES:
            lens = "strict"
        ref = str(m.get("cp_ref_phrase_id") or "auto").strip() or "auto"
        return enabled, lens, ref

    def _sync_cp_from_phrase(self, phrase: Node | None) -> None:
        """Sync UI counterpoint state from the active phrase's persisted metadata on switch or Undo/Redo."""
        if phrase is None:
            return
        saved = self._read_phrase_cp_meta(phrase)
        if phrase.id != self._cp_synced_pid or saved != self._cp_synced_tuple:
            self._cp_synced_pid = phrase.id
            self._cp_synced_tuple = saved
            self.cp_overlay_enabled, self.cp_lens, self.cp_ref_phrase_id = saved

    def _persist_cp_to_active_phrase(self, phrase: Node | None = None) -> None:
        """Persist current counterpoint settings into the active phrase's `metadata` (omitted when off/default)."""
        focal = self._focal_node()
        if phrase is None:
            if focal is None or focal.kind != "phrase":
                return
            phrase = focal
        if phrase.id not in self.controller.graph:
            return
        en = bool(self.cp_overlay_enabled)
        ln = self.cp_lens if self.cp_lens in VALID_CP_LENSES else "strict"
        rf = str(self.cp_ref_phrase_id or "auto").strip() or "auto"
        patch: dict[str, Any] = {
            "cp_enabled": True if en else None,
            "cp_lens": ln if (en or ln != "strict") else None,
            "cp_ref_phrase_id": rf if (rf != "auto") else None,
        }
        cur_saved = self._read_phrase_cp_meta(phrase)
        new_saved = (en, ln if (en or ln != "strict") else "strict", rf)
        if cur_saved != new_saved:
            self.controller.update_metadata(phrase.id, patch)
        self._cp_synced_pid = phrase.id
        self._cp_synced_tuple = new_saved

    # --- CommandBus View Hooks (`view.counterpoint` & `on_counterpoint_ready`) ---

    def _set_counterpoint_view(
        self,
        action: str = "toggle",
        *,
        lens: str | None = None,
        ref: str | None = None,
    ) -> dict[str, Any]:
        focal = self._focal_node()
        if focal is not None and focal.kind == "phrase":
            self._sync_cp_from_phrase(focal)
        act = str(action or "toggle").strip().lower()
        if lens is not None and lens in VALID_CP_LENSES:
            self.cp_lens = lens
        if ref is not None:
            self.cp_ref_phrase_id = str(ref).strip() or "auto"
        if act == "on":
            self.cp_overlay_enabled = True
        elif act == "off":
            self.cp_overlay_enabled = False
        elif act == "toggle":
            self.cp_overlay_enabled = not self.cp_overlay_enabled
        elif act != "keep":
            raise ValueError(f"Invalid view.counterpoint action `{action}`")
        if focal is not None and focal.kind == "phrase":
            self._persist_cp_to_active_phrase(focal)
        return {
            "enabled": self.cp_overlay_enabled,
            "lens": self.cp_lens,
            "ref": self.cp_ref_phrase_id,
        }

    def _hook_counterpoint_ready(self, data: Mapping[str, Any]) -> None:
        """Immediately show the newly generated companion line against the source phrase & persist metadata."""
        new_pid = str(data.get("phrase_id") or "")
        src_pid = str(data.get("source_phrase_id") or "")
        ln = str(data.get("lens") or "")
        if ln in VALID_CP_LENSES:
            self.cp_lens = ln
        if new_pid and new_pid in self.controller.graph:
            self.cp_ref_phrase_id = new_pid
            self.cp_overlay_enabled = True
            target = (
                self.controller.graph.get(src_pid)
                if (src_pid and src_pid in self.controller.graph)
                else self._active_phrase()
            )
            if target is not None and target.kind == "phrase":
                self._persist_cp_to_active_phrase(target)

    # --- Notebook Event Wiring ---

    def _wire_counterpoint_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_pr_cp_toggle")
        def _on_pr_cp_toggle(ctx: Any) -> None:
            self._sync_cp_from_phrase(self._active_phrase())
            self.show_cp_modal = not self.show_cp_modal
            self._render_studio(ctx)

        @nb.on_click("btn_tr_roll_cp")
        def _on_tr_roll_cp(ctx: Any) -> None:
            # Cycle Track Roll overlay: Off -> Baroque -> Dark -> Off
            if not self.cp_overlay_enabled:
                self.run_command("view.counterpoint on lens=strict", ctx=ctx)
            elif self.cp_lens == "strict":
                self.run_command("view.counterpoint on lens=dark", ctx=ctx)
            else:
                self.run_command("view.counterpoint off", ctx=ctx)
            self._render_studio(ctx)

        @nb.on_click("btn_cp_close")
        def _on_cp_close(ctx: Any) -> None:
            self.show_cp_modal = False
            self._render_studio(ctx)

        @nb.on_change("cp_overlay_tabs")
        def _on_cp_overlay_tabs(ctx: Any) -> None:
            val = str(ctx.value("cp_overlay_tabs") or "off").strip().lower()
            if val == "off":
                self.run_command("view.counterpoint off", ctx=ctx, toast=False)
            elif val in VALID_CP_LENSES:
                self.run_command(format_command("view.counterpoint", "on", lens=val), ctx=ctx, toast=False)
            self._render_studio(ctx)

        @nb.on_change("cp_ref_sel")
        def _on_cp_ref_sel(ctx: Any) -> None:
            val = str(ctx.value("cp_ref_sel") or "auto").strip()
            self.cp_ref_phrase_id = val or "auto"
            if self.cp_ref_phrase_id != "auto" and not self.cp_overlay_enabled:
                self.cp_overlay_enabled = True
            self._persist_cp_to_active_phrase(self._active_phrase())
            self._render_studio(ctx)

        @nb.on_change("cp_style_tabs")
        def _on_cp_style_tabs(ctx: Any) -> None:
            val = str(ctx.value("cp_style_tabs") or "contrary").strip().lower()
            if val in VALID_CP_STYLES:
                self._cp_gen_style = val
            self._render_studio(ctx)

        @nb.on_change("cp_reg_tabs")
        def _on_cp_reg_tabs(ctx: Any) -> None:
            val = str(ctx.value("cp_reg_tabs") or "auto").strip().lower()
            if val in VALID_CP_REGISTERS:
                self._cp_gen_register = val
            self._render_studio(ctx)

        @nb.on_click("btn_cp_seed_dec")
        def _on_cp_seed_dec(ctx: Any) -> None:
            self._cp_gen_seed = max(0, int(self._cp_gen_seed) - 1)
            self._render_studio(ctx)

        @nb.on_click("btn_cp_seed_inc")
        def _on_cp_seed_inc(ctx: Any) -> None:
            self._cp_gen_seed = int(self._cp_gen_seed) + 1
            self._render_studio(ctx)

        @nb.on_click("btn_cp_generate")
        def _on_cp_generate(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is None:
                ctx.toast("Select a Phrase with notes first")
                return
            res = self.run_command(
                format_command(
                    "phrase.counterpoint",
                    phr.id,
                    style=self._cp_gen_style,
                    register=self._cp_gen_register,
                    lens=self.cp_lens,
                    seed=self._cp_gen_seed if self._cp_gen_seed != 0 else None,
                ),
                ctx=ctx,
            )
            if res.ok:
                self.show_cp_modal = False
            self._render_studio(ctx)

        @nb.on_change("cp_split_max_tabs")
        def _on_cp_split_max_tabs(ctx: Any) -> None:
            raw = str(ctx.value("cp_split_max_tabs") or "6").strip()
            try:
                self._cp_split_max_voices = max(2, min(16, int(raw)))
            except ValueError:
                self._cp_split_max_voices = 6
            self._render_studio(ctx)

        @nb.on_click("btn_cp_split_voices")
        def _on_cp_split_voices(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is None or len(phr.payload.get("notes") or ()) < 2:
                ctx.toast("Select a Phrase with at least 2 notes to split voices")
                return
            mv = max(2, min(16, int(getattr(self, "_cp_split_max_voices", 6))))
            res = self.run_command(
                format_command("phrase.split_voices", phr.id, max_voices=mv),
                ctx=ctx,
            )
            if res.ok:
                self.show_cp_modal = False
            self._render_studio(ctx)

    # --- Cached Reference Resolution (including Live Self-Polyphonic Upper vs Bass) ---

    @staticmethod
    def _phrase_has_polyphony(notes: Sequence[Mapping[str, Any]]) -> bool:
        if len(notes) < 2:
            return False
        spans = sorted(
            (
                float(Decimal(str(n.get("start_beat", "0")))),
                float(Decimal(str(n.get("start_beat", "0")))) + max(0.05, _note_dur(n)),
            )
            for n in notes
        )
        max_end = spans[0][1]
        for s0, e0 in spans[1:]:
            if s0 < max_end - 0.03:
                return True
            if e0 > max_end:
                max_end = e0
        return False

    def _split_self_poly_voices(
        self, phrase: Node
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Cached live 2-voice split (`Upper` vs `Bass`) for internal polyphonic counterpoint analysis."""
        ckey = (phrase.id, phrase.content_hash)
        hit = self._cp_self_split_cache.get(ckey)
        if hit is not None:
            return hit
        raw = [dict(n) for n in (phrase.payload.get("notes") or ())]
        if not self._phrase_has_polyphony(raw):
            res: tuple[list[dict[str, Any]], list[dict[str, Any]]] = ([], [])
        else:
            on = [float(Decimal(str(n.get("start_beat", "0")))) for n in raw]
            off = [o + max(0.05, _note_dur(n)) for o, n in zip(on, raw)]
            pit = [int(n.get("pitch", 60)) for n in raw]
            groups = separate_voices(on, off, pit, config=VoiceSeparationConfig(max_voices=2, seed=0))
            if len(groups) >= 2:
                res = ([raw[i] for i in groups[0]], [raw[i] for i in groups[1]])
            else:
                res = ([], [])
        if len(self._cp_self_split_cache) >= 32:
            self._cp_self_split_cache.clear()
        self._cp_self_split_cache[ckey] = res
        return res

    def _resolve_pr_cp_voices(
        self, phrase: Node | None
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, str, str, bool]:
        """Return `(notes_a, notes_b, ref_label, sig_a, sig_b, draw_ref_ghosts)` for Phrase Editor (`BUG-120`)."""
        if phrase is None:
            return [], [], "", "", "", False
        raw_a = [dict(n) for n in (phrase.payload.get("notes") or ())]
        if not raw_a:
            return [], [], "", "", "", False
        sig_a = f"{phrase.id}:{phrase.content_hash}"
        g = self.controller.graph
        ref_sel = str(self.cp_ref_phrase_id or "auto").strip() or "auto"

        # 0. Explicit Self (Upper vs Bass inside this polyphonic phrase)
        if ref_sel == "self":
            up, lo = self._split_self_poly_voices(phrase)
            if up and lo:
                return up, lo, "Self (Upper vs Bass)", f"self_u:{sig_a}", f"self_l:{sig_a}", False
            return [], [], "", "", "", False

        # 1. Explicit user-picked Reference Phrase
        if ref_sel != "auto":
            if ref_sel != phrase.id and ref_sel in g:
                rn = g.get(ref_sel)
                if rn.kind == "phrase":
                    return (
                        raw_a,
                        [dict(n) for n in (rn.payload.get("notes") or ())],
                        _display_name(rn),
                        sig_a,
                        f"phr:{rn.id}:{rn.content_hash}",
                        True,
                    )

        # 2. Active Revolver Track-Context ghost sibling (automatically shifted to phrase-local beats!)
        p_ctx, _i, _n = self._current_phrase_track_context(phrase)
        if p_ctx is not None and p_ctx.siblings:
            for sib in p_ctx.siblings:
                ev = sib.event
                if not ev.phrase_id or ev.phrase_id not in g or ev.phrase_id == phrase.id:
                    continue
                sn = g.get(ev.phrase_id)
                raw = list(sn.payload.get("notes") or ())
                if not raw:
                    continue
                shifted = [
                    {**nt, "start_beat": round(sib.rel_start_beat + float(Decimal(str(nt.get("start_beat", "0")))), 4)}
                    for nt in raw
                ]
                lbl = ev.label or _display_name(sn)
                sig_b = f"ctx:{sn.id}:{sn.content_hash}:{sib.rel_start_beat:.3f}"
                already_ghost = bool(self.pr_track_ctx_enabled and self.pr_track_ctx_show_ghosts)
                return raw_a, shifted, lbl, sig_a, sig_b, (not already_ghost)

        # 3. Genuine counterpart in DAG (NEVER match a `phrase.split_voice` child against its own polyphonic parent!)
        my_orig = phrase.origin if phrase.is_derived else None
        my_cmd = str(getattr(my_orig, "command", "") or "")
        my_parent = str(((getattr(my_orig, "inputs", None) or {}).get("phrase") or ("",))[0])
        for cand in self._phrases():
            if cand.id == phrase.id or not cand.payload.get("notes"):
                continue
            c_orig = cand.origin if cand.is_derived else None
            c_cmd = str(getattr(c_orig, "command", "") or "")
            c_inp = (getattr(c_orig, "inputs", None) or {}).get("phrase") or ()
            # Case 3a: A `phrase.counterpoint` companion derived from this phrase (or vice versa)
            is_cp_pair = (
                (c_cmd == "phrase.counterpoint" and phrase.id in c_inp)
                or (my_cmd == "phrase.counterpoint" and cand.id == my_parent)
            )
            # Case 3b: Two sibling `phrase.split_voice` layers from the same parent (e.g. Upper vs Bass)
            is_voice_sibling = (
                my_cmd == "phrase.split_voice"
                and c_cmd == "phrase.split_voice"
                and bool(my_parent)
                and my_parent in c_inp
            )
            if is_cp_pair or is_voice_sibling:
                return (
                    raw_a,
                    [dict(n) for n in (cand.payload.get("notes") or ())],
                    _display_name(cand),
                    sig_a,
                    f"sib:{cand.id}:{cand.content_hash}",
                    True,
                )

        # 4. Polyphonic phrase with no external counterpart -> Live Self (Upper vs Bass) with ZERO stale shadow!
        up, lo = self._split_self_poly_voices(phrase)
        if up and lo:
            return up, lo, "Self (Upper vs Bass)", f"self_u:{sig_a}", f"self_l:{sig_a}", False

        return [], [], "", "", "", False

    def _cached_cp_report(
        self,
        notes_a: Sequence[Mapping[str, Any]],
        notes_b: Sequence[Mapping[str, Any]],
        *,
        sig_a: str,
        sig_b: str,
        lens: str,
        bpb: float,
    ) -> CounterpointReport:
        ckey = (sig_a, sig_b, lens, round(float(bpb), 2))
        hit = self._cp_analysis_cache.get(ckey)
        if hit is not None:
            return hit
        rep = analyze_two_voice_counterpoint(notes_a, notes_b, lens=lens, beats_per_bar=bpb)
        if len(self._cp_analysis_cache) >= 32:
            self._cp_analysis_cache.clear()
        self._cp_analysis_cache[ckey] = rep
        return rep

    # --- Shared Piano Roll / Track Roll Interval & Motion Overlay Renderer ---

    def _draw_cp_slices_on_grid(
        self,
        sc: Any,
        C: Any,
        report: CounterpointReport,
        *,
        ref_label: str,
        grid_x: float,
        grid_y: float,
        grid_w: float,
        grid_h: float,
        row_h: float,
        top_pitch: int,
        visible_rows: int,
        left_beat: float,
        px_per_beat: float,
    ) -> None:
        """Render vertical interval connectors, motion pills & compact bottom-left Counterpoint HUD."""
        vis_b0 = left_beat - 0.5
        vis_b1 = left_beat + (grid_w / max(8.0, px_per_beat)) + 0.5

        palette: dict[str, tuple[int, int, int, int]] = {
            "good":    (0x065F46, 0x34D399, 0xECFDF5, 0x10B981),
            "color":   (0x581C87, 0xE879F9, 0xFAF5FF, 0xC084FC),
            "neutral": (0x1E293B, 0x64748B, 0xE2E8F0, 0x64748B),
            "warn":    (0x78350F, 0xFBBF24, 0xFEF3C7, 0xF59E0B),
            "alert":   (0x881337, 0xFB7185, 0xFFE4E6, 0xF43F5E),
        }

        last_pill_x = -1e9
        for sl in report.slices:
            if sl.end_beat < vis_b0 or sl.start_beat > vis_b1:
                continue
            ra = top_pitch - sl.pitch_a
            rb = top_pitch - sl.pitch_b
            if (ra < -2 and rb < -2) or (ra > visible_rows + 2 and rb > visible_rows + 2):
                continue

            x0 = grid_x + (sl.start_beat - left_beat) * px_per_beat
            x1 = grid_x + (sl.end_beat - left_beat) * px_per_beat
            sw = max(4.0, x1 - x0)
            xm = max(grid_x + 14.0, min(grid_x + grid_w - 22.0, x0 + min(14.0, sw * 0.45)))
            ya = max(grid_y + 4.0, min(grid_y + grid_h - 4.0, grid_y + (ra + 0.5) * row_h))
            yb = max(grid_y + 4.0, min(grid_y + grid_h - 4.0, grid_y + (rb + 0.5) * row_h))

            bg_h, bdr_h, txt_h, line_h = palette.get(sl.severity, palette["neutral"])
            y_lo, y_hi = (ya, yb) if ya <= yb else (yb, ya)
            if y_hi - y_lo >= 4.0:
                lr, lg, lb = (line_h >> 16) & 0xFF, (line_h >> 8) & 0xFF, line_h & 0xFF
                sc.rounded_rect(xm - 0.8, y_lo, 1.6, y_hi - y_lo, fill=C(lr, lg, lb, 135))

            if sl.is_parallel_fifth:
                pill = "‖5!" if report.lens == "strict" else "‖5"
            elif sl.is_parallel_octave:
                pill = "‖8!" if report.lens == "strict" else "‖8"
            elif sl.is_suspension:
                pill = sl.suspension_tag
            elif sl.is_crossing:
                pill = f"×{sl.interval_short}"
            elif sl.severity == "color":
                pill = f"{sl.interval_short}◆"
            else:
                arr = _CP_MOTION_ARROW.get(sl.motion, "")
                pill = f"{sl.interval_short}{arr}"

            is_priority = sl.severity in ("alert", "warn", "color") or sl.is_suspension
            if (xm - last_pill_x) < 28.0 and not is_priority:
                continue
            last_pill_x = xm

            pw_b = max(20.0, len(pill) * 5.8 + 8.0)
            ph_b = 14.0
            px_b = max(grid_x + 2.0, min(grid_x + grid_w - pw_b - 2.0, xm - pw_b * 0.5))
            py_b = max(grid_y + 4.0, min(grid_y + grid_h - ph_b - 26.0, 0.5 * (ya + yb) - ph_b * 0.5))
            sc.rounded_rect(
                px_b, py_b, pw_b, ph_b, corner_radius=3.5,
                fill=C.from_hex(bg_h), border_width=1.0, border_color=C.from_hex(bdr_h),
            )
            sc.text(
                px_b + 4.0, py_b + 2.2, pill,
                font_size=8.2, mono=True, bold=True, color=C.from_hex(txt_h),
            )

        lens_tag = "Baroque" if report.lens == "strict" else "Dark"
        hud_bdr = 0xC084FC if report.lens == "dark" else 0x2DD4BF
        hud_bg = C(36, 16, 62, 224) if report.lens == "dark" else C(11, 46, 56, 224)
        ref_short = (ref_label[:16] + "…") if len(ref_label) > 17 else ref_label
        if report.lens == "dark":
            hud_txt = f"⇄ {lens_tag} · {ref_short} · {report.independence_pct:.0f}% indep · {report.bite_count}◆ bite · {report.parallel_fifth_count + report.parallel_octave_count} ‖5/8"
        else:
            hud_txt = f"⇄ {lens_tag} · {ref_short} · {report.independence_pct:.0f}% indep · {report.parallel_fifth_count + report.parallel_octave_count} ‖5/8 · {report.suspension_count} susp · {report.crossing_count} ×"
        hud_w = min(grid_w - 12.0, max(160.0, len(hud_txt) * 5.6 + 14.0))
        hud_y = grid_y + grid_h - 22.0
        sc.rounded_rect(
            grid_x + 6.0, hud_y, hud_w, 18.0, corner_radius=4.0,
            fill=hud_bg, border_width=1.0, border_color=C.from_hex(hud_bdr),
        )
        sc.text(
            grid_x + 12.0, hud_y + 3.5,
            self._trunc(hud_txt, hud_w - 12.0, 8.8, mono=True),
            font_size=8.8, mono=True, bold=True,
            color=C.from_hex(0xF3E8FF if report.lens == "dark" else 0xCCFBF1),
        )

    # --- Phrase Editor Piano Roll Integration ---

    def _render_pr_cp_take_bar_button(
        self,
        nb: Any,
        C: Any,
        *,
        right_x: float,
        bar_y: float,
        min_x: float,
    ) -> float:
        """Draw compact `⇄ CP` button in Phrase Editor Bottom Take Bar and return updated `right_x`."""
        self._sync_cp_from_phrase(self._active_phrase())
        btn_w = 54.0
        if right_x - btn_w - 6.0 < min_x:
            return right_x
        bx = right_x - btn_w - 6.0
        if self.show_cp_modal:
            acc = 0x0284C7
        elif self.cp_overlay_enabled:
            acc = 0x7C3AED if self.cp_lens == "dark" else 0x0D9488
        else:
            acc = 0x334155
        lbl = "⇄ Drk" if (self.cp_overlay_enabled and self.cp_lens == "dark") else "⇄ CP"
        nb.button("btn_pr_cp_toggle", lbl, accent=C.from_hex(acc), rect=(bx, bar_y + 2.0, btn_w, 28.0))
        return bx

    def _draw_pr_counterpoint_overlay(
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
        """Render optional external Reference Voice ghosts + live two-voice Counterpoint Overlay in Piano Roll."""
        self._sync_cp_from_phrase(phrase)
        if not self.cp_overlay_enabled or phrase is None or not notes:
            return
        notes_a, notes_b, ref_lbl, sig_a, sig_b, draw_ghosts = self._resolve_pr_cp_voices(phrase)
        if not notes_a or not notes_b:
            hint = "⇄ CP: Pick a Reference Voice, add a 2nd voice, or click ✦ Generate in ⇄ CP"
            hw = min(grid_w - 12.0, 396.0)
            hy = grid_y0 + grid_h - 22.0
            sc.rounded_rect(grid_x + 6.0, hy, hw, 18.0, corner_radius=4.0, fill=C(15, 23, 42, 220), border_width=1.0, border_color=C.from_hex(0x475569))
            sc.text(grid_x + 12.0, hy + 3.5, self._trunc(hint, hw - 12.0, 8.6, mono=True), font_size=8.6, mono=True, color=C.from_hex(0x94A3B8))
            return

        if draw_ghosts:
            ref_fill = C(139, 92, 246, 54) if self.cp_lens == "dark" else C(45, 212, 191, 48)
            ref_bdr = C(192, 132, 252, 155) if self.cp_lens == "dark" else C(94, 234, 212, 145)
            ref_txt = C(233, 213, 255, 190) if self.cp_lens == "dark" else C(204, 251, 241, 190)
            short_ref = ref_lbl[:9]
            for rnt in notes_b:
                rp = int(rnt.get("pitch", 60))
                rrow = self.pr_top_pitch - rp
                if not (0 <= rrow < VISIBLE_PITCH_ROWS):
                    continue
                rsb = float(Decimal(str(rnt.get("start_beat", "0"))))
                rdb = _note_dur(rnt)
                rx = grid_x + (rsb - self.pr_left_beat) * self.pr_px_per_beat
                rw = max(8.0, rdb * self.pr_px_per_beat)
                if rx + rw < grid_x or rx > grid_x + grid_w:
                    continue
                ry = grid_y0 + rrow * row_h + 1.5
                rh = max(5.0, row_h - 3.0)
                sc.rounded_rect(rx, ry, rw, rh, corner_radius=3.0, fill=ref_fill, border_width=0.9, border_color=ref_bdr)
                if rw >= 44.0 and rh >= 10.0:
                    sc.text(rx + 4.0, ry + 1.5, f"{short_ref}·{midi_name(rp)}", font_size=7.6, mono=True, color=ref_txt)

        rep = self._cached_cp_report(
            notes_a,
            notes_b,
            sig_a=sig_a,
            sig_b=sig_b,
            lens=self.cp_lens,
            bpb=bpb,
        )
        self._draw_cp_slices_on_grid(
            sc,
            C,
            rep,
            ref_label=ref_lbl,
            grid_x=grid_x,
            grid_y=grid_y0,
            grid_w=grid_w,
            grid_h=grid_h,
            row_h=row_h,
            top_pitch=self.pr_top_pitch,
            visible_rows=VISIBLE_PITCH_ROWS,
            left_beat=self.pr_left_beat,
            px_per_beat=self.pr_px_per_beat,
        )

    # --- Track Roll Integration ---

    def _draw_track_roll_counterpoint_overlay(
        self,
        sc: Any,
        C: Any,
        *,
        staves: Sequence[Any],
        active_idx: int,
        grid_x: float,
        grid_y: float,
        grid_w: float,
        grid_h: float,
        row_h: float,
        bpb: float,
        visible_rows: int,
    ) -> None:
        """Render live two-voice Counterpoint Overlay between active Track Roll staff & primary visible ghost staff."""
        if not self.cp_overlay_enabled or len(staves) < 2:
            return
        g = self.controller.graph
        active_st = staves[active_idx]
        ref_st = None
        for idx, st in enumerate(staves):
            if idx != active_idx and st.staff_id not in self._tr_roll_hidden_staves:
                ref_st = st
                break
        if ref_st is None:
            return

        def _collect_staff_notes(st_obj: Any) -> tuple[list[dict[str, Any]], str]:
            out: list[dict[str, Any]] = []
            sig_parts: list[str] = [st_obj.staff_id]
            for ev in st_obj.events:
                if not ev.phrase_id or ev.phrase_id not in g:
                    continue
                pn = g.get(ev.phrase_id)
                sig_parts.append(f"{pn.id}:{pn.content_hash}@{ev.start_beat:.2f}")
                for nt in pn.payload.get("notes") or ():
                    out.append(
                        {
                            **nt,
                            "start_beat": round(ev.start_beat + float(Decimal(str(nt.get("start_beat", "0")))), 4),
                        }
                    )
            return out, "|".join(sig_parts)

        notes_a, sig_a = _collect_staff_notes(active_st)
        notes_b, sig_b = _collect_staff_notes(ref_st)
        if not notes_a or not notes_b:
            return
        rep = self._cached_cp_report(notes_a, notes_b, sig_a=sig_a, sig_b=sig_b, lens=self.cp_lens, bpb=bpb)
        self._draw_cp_slices_on_grid(
            sc,
            C,
            rep,
            ref_label=f"vs {ref_st.label}",
            grid_x=grid_x,
            grid_y=grid_y,
            grid_w=grid_w,
            grid_h=grid_h,
            row_h=row_h,
            top_pitch=self._tr_roll_top_pitch,
            visible_rows=visible_rows,
            left_beat=self.tr_left_beat,
            px_per_beat=self.tr_px_per_beat,
        )

    # --- Sleek `layer=10` Counterpoint Assistant Popover ---

    def _render_cp_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        C = self.gesso.Color
        phrase = self._active_phrase()
        self._sync_cp_from_phrase(phrase)
        mw, mh = 512.0, 424.0
        mx = max(16.0, (vw - mw) * 0.5)
        my = max(44.0, (vh - mh) * 0.45)

        ov = self.gesso.ScreenCanvas()
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(2, 6, 23, 128))
        bdr_col = 0xC084FC if self.cp_lens == "dark" else 0x2DD4BF
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=10.0,
            fill=C.from_hex(0x0B1222), border_width=1.5, border_color=C.from_hex(bdr_col),
        )
        ov.rounded_rect(mx + 1.0, my + 1.0, mw - 2.0, 36.0, corner_radius=9.0, fill=C.from_hex(0x111B33))
        ov.text(
            mx + 14.0, my + 11.0,
            "⇄ Counterpoint & Voice-Leading Assistant",
            font_size=12.5, bold=True, color=C.from_hex(0xF8FAFC),
        )
        nb.button("btn_cp_close", "×", accent=C.from_hex(0x475569), rect=(mx + mw - 36.0, my + 6.0, 26.0, 24.0), layer=10)

        # --- Section 1: Live Overlay & Reference Voice (saved per-phrase!) ---
        y = my + 48.0
        ov.text(mx + 14.0, y, "1 · LIVE INTERVAL & MOTION OVERLAY (SAVED PER PHRASE)", font_size=9.2, mono=True, bold=True, color=C.from_hex(0x38BDF8))
        y += 18.0
        ov_val = "off" if not self.cp_overlay_enabled else self.cp_lens
        nb.segmented_tabs(
            "cp_overlay_tabs",
            [("off", "Overlay Off"), ("strict", "Baroque (Strict)"), ("dark", "Dark / Modern")],
            value=ov_val,
            rect=(mx + 14.0, y, mw - 28.0, 26.0),
            layer=10,
        )
        y += 34.0
        ov.text(mx + 14.0, y + 6.0, "Ref Voice:", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        ref_opts: list[tuple[str, str]] = [
            ("auto", "Auto (Self Poly / Ghost / Sibling)"),
            ("self", "Self (Upper vs Bass in Phrase)"),
        ]
        for pn in self._phrases():
            if phrase is not None and pn.id == phrase.id:
                continue
            ref_opts.append((pn.id, _display_name(pn)[:32]))
        cur_ref = self.cp_ref_phrase_id if any(k == self.cp_ref_phrase_id for k, _ in ref_opts) else "auto"
        nb.dropdown("cp_ref_sel", "", ref_opts, value=cur_ref, rect=(mx + 92.0, y, mw - 106.0, 26.0), layer=10)
        y += 34.0

        ov.rounded_rect(
            mx + 14.0, y, mw - 28.0, 48.0, corner_radius=6.0,
            fill=C.from_hex(0x0E182E), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        if phrase is not None and phrase.payload.get("notes"):
            na, nb_n, r_lbl, sa, sb, _dg = self._resolve_pr_cp_voices(phrase)
            if na and nb_n:
                rep = self._cached_cp_report(
                    na,
                    nb_n,
                    sig_a=sa,
                    sig_b=sb,
                    lens=self.cp_lens,
                    bpb=self._phrase_bpb(phrase),
                )
                ov.text(
                    mx + 22.0, y + 7.0,
                    self._trunc(f"{_display_name(phrase)}  ·  {r_lbl}", mw - 44.0, 10.0, bold=True),
                    font_size=10.0, bold=True, color=C.from_hex(0xE2E8F0),
                )
                ov.text(
                    mx + 22.0, y + 25.0,
                    self._trunc(rep.summary, mw - 44.0, 9.4, mono=True),
                    font_size=9.4, mono=True, bold=True,
                    color=C.from_hex(0xE9D5FF if self.cp_lens == "dark" else 0x5EEAD4),
                )
            else:
                ov.text(
                    mx + 22.0, y + 16.0,
                    "No 2nd voice yet — add notes below/above, pick Ref Voice, or generate below.",
                    font_size=9.4, mono=True, color=C.from_hex(0x94A3B8),
                )
        else:
            ov.text(
                mx + 22.0, y + 16.0,
                "Open a Phrase with notes to analyze or generate counterpoint.",
                font_size=9.4, mono=True, color=C.from_hex(0x94A3B8),
            )
        y += 58.0

        # --- Section 2: Companion-Line Generator ---
        ov.rounded_rect(mx + 14.0, y - 4.0, mw - 28.0, 1.0, fill=C.from_hex(0x1E293B))
        ov.text(mx + 14.0, y + 4.0, "2 · COMPANION-LINE GENERATOR (LIVE PROVENANCE)", font_size=9.2, mono=True, bold=True, color=C.from_hex(0x34D399))
        y += 22.0
        nb.segmented_tabs(
            "cp_style_tabs",
            [
                ("contrary", "Contrary"),
                ("lament", "Lament Bass"),
                ("halo", "3rd/6th Halo"),
                ("suspension", "Suspensions"),
            ],
            value=self._cp_gen_style,
            rect=(mx + 14.0, y, mw - 28.0, 26.0),
            layer=10,
        )
        y += 31.0
        hint_s = _STYLE_HINTS.get(self._cp_gen_style, "")
        ov.text(mx + 16.0, y, self._trunc(hint_s, mw - 32.0, 9.2), font_size=9.2, color=C.from_hex(0x94A3B8))
        y += 20.0

        ov.text(mx + 14.0, y + 6.0, "Register:", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.segmented_tabs(
            "cp_reg_tabs",
            [("auto", "Auto"), ("above", "Above"), ("below", "Below")],
            value=self._cp_gen_register,
            rect=(mx + 86.0, y, 210.0, 26.0),
            layer=10,
        )
        ov.text(mx + 308.0, y + 6.0, f"Seed {self._cp_gen_seed}", font_size=9.8, mono=True, color=C.from_hex(0xCBD5E1))
        nb.button("btn_cp_seed_dec", "−", accent=C.from_hex(0x334155), rect=(mx + 388.0, y, 26.0, 26.0), layer=10)
        nb.button("btn_cp_seed_inc", "+", accent=C.from_hex(0x334155), rect=(mx + 418.0, y, 26.0, 26.0), layer=10)
        y += 38.0

        ov.text(
            mx + 14.0, y + 8.0,
            "● Good (⇄/→/4-3)   ◆ Dark Bite (m2/TT/M7)   ! ‖5/‖8",
            font_size=8.6, mono=True, color=C.from_hex(0x64748B),
        )
        nb.button(
            "btn_cp_generate",
            f"✦ Generate {STYLE_DISPLAY_LABELS.get(self._cp_gen_style, 'Line')}",
            accent=C.from_hex(0x0D9488 if self.cp_lens == "strict" else 0x7C3AED),
            rect=(mx + mw - 186.0, y, 172.0, 28.0),
            layer=10,
        )
        y += 38.0

        # --- Section 3: Polyphonic Voice Separator (`max_voices` cap) ---
        ov.rounded_rect(mx + 14.0, y - 4.0, mw - 28.0, 1.0, fill=C.from_hex(0x1E293B))
        ov.text(
            mx + 14.0, y + 3.0,
            "3 · POLYPHONIC VOICE SEPARATOR (MAX VOICES)",
            font_size=9.2, mono=True, bold=True, color=C.from_hex(0x818CF8),
        )
        y += 20.0
        mv_cur = str(max(2, min(6, int(getattr(self, "_cp_split_max_voices", 6)))))
        if mv_cur not in ("2", "3", "4", "6"):
            mv_cur = "6"
        nb.segmented_tabs(
            "cp_split_max_tabs",
            [("2", "Max 2"), ("3", "Max 3"), ("4", "Max 4"), ("6", "Auto (≤6)")],
            value=mv_cur,
            rect=(mx + 14.0, y, 296.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_cp_split_voices",
            f"≡ Split (≤{self._cp_split_max_voices})",
            accent=C.from_hex(0x6366F1),
            rect=(mx + mw - 186.0, y, 172.0, 26.0),
            layer=10,
        )
        ctx.patch_overlay("modal_popover", ov, z_layer=10)
