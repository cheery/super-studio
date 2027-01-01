"""Gesso UI mixin for Anti-Loop Creative Variation Flow (`SPEC-051` / `WRK-059`).

Provides:
  - Track clip repeat-honesty badges (`×2`, `×3`, ...)
  - 1-click Track selection bar actions (`✦ Fork`, `→ Cont`, `✂ Split`)
  - Track clip right-click context-menu variation & split actions (`ƒ Quick Var`)
  - Piano Roll previous-phrase final-bar ghost notes for effortless continuation
"""
from __future__ import annotations

from core.phrase_paint import (
    build_paint_stroke_spans,
    format_paint_spans,
    sample_paint_stroke_cells,
)
from .counterpoint import GessoCounterpointMixin
from .tonality_compass import GessoTonalityCompassMixin
from .shared import *  # noqa: F401,F403


class GessoVariationsMixin(GessoCounterpointMixin, GessoTonalityCompassMixin):
    def _hook_variation_ready(self, data: Mapping[str, Any]) -> None:
        """Open a freshly forked or continued phrase in Phrase Editor with voice/take pre-wired."""
        g = self.controller.graph
        vid = str(data.get("voice_id") or "")
        if vid and vid in g:
            self.selected_voice_id = vid
            self.selection_by_kind["voice"] = vid
        rid = str(data.get("realization_id") or "")
        if rid and rid in g:
            self.selected_realization_id = rid
            self.selection_by_kind["realization"] = rid
        cid = str(data.get("clip_id") or "")
        if cid:
            self._tr_selected_clip_ids = {cid}
            self._tr_selected_auto_ids.clear()
        pid = str(data.get("phrase_id") or "")
        if pid and pid in g:
            self._focus_node(pid, open_editor=True)
            self._sync_render_anchor()

    def _hook_track_section(self, data: Mapping[str, Any]) -> None:
        """Select newly packed Section clip (or unpacked clips) and optionally open the Section Track (`WRK-091`)."""
        cids = [str(x) for x in (data.get("clip_ids") or ()) if str(x)]
        aids = [str(x) for x in (data.get("auto_ids") or ()) if str(x)]
        self._tr_selected_clip_ids = set(cids)
        self._tr_selected_auto_ids = set(aids)
        self._mark_track_selection_changed()
        if data.get("open") and data.get("section_track_id") and str(data["section_track_id"]) in self.controller.graph:
            self._focus_node(str(data["section_track_id"]), open_editor=True)

    def _track_make_section_from_selection(self, ctx: Any) -> None:
        tr = self._active_track()
        cids = sorted(self._tr_selected_clip_ids)
        if tr is None or not tr.is_editable or not cids:
            return
        aids = sorted(self._tr_selected_auto_ids)
        self.run_command(
            format_command(
                "track.make_section",
                tr.id,
                clips=",".join(cids),
                autos=",".join(aids) if aids else None,
            ),
            ctx=ctx,
        )

    def _track_unpack_selected_section(self, ctx: Any) -> None:
        tr = self._active_track()
        cid = self._tr_selected_clip_id
        if tr is None or not tr.is_editable or not cid:
            return
        self.run_command(format_command("track.unpack_section", tr.id, clip_id=cid), ctx=ctx)

    def _wire_variation_handlers(self, nb: Any) -> None:
        self._wire_step_elektron_handlers(nb)
        self._wire_counterpoint_handlers(nb)
        self._wire_compass_handlers(nb)

        @nb.on_click("btn_tr_fork_var")
        def _on_tr_fork_var(ctx: Any) -> None:
            self._track_fork_selected(ctx, place="replace")

        @nb.on_click("btn_tr_cont")
        def _on_tr_cont(ctx: Any) -> None:
            tr = self._active_track()
            cid = self._tr_selected_clip_id
            if tr is not None and tr.is_editable and cid:
                self.run_command(format_command("track.continue_clip", tr.id, cid, open=True), ctx=ctx)

        @nb.on_click("btn_tr_split")
        def _on_tr_split(ctx: Any) -> None:
            self._track_split_selected(ctx)

        @nb.on_click("btn_tr_swap_prev")
        def _on_tr_swap_prev(ctx: Any) -> None:
            self._cycle_selected_clip_take(ctx, step=-1)

        @nb.on_click("btn_tr_swap_next")
        def _on_tr_swap_next(ctx: Any) -> None:
            self._cycle_selected_clip_take(ctx, step=1)

        @nb.on_click("btn_tr_make_section")
        def _on_tr_make_section(ctx: Any) -> None:
            self._track_make_section_from_selection(ctx)

        @nb.on_click("btn_tr_unpack_section")
        def _on_tr_unpack_section(ctx: Any) -> None:
            self._track_unpack_selected_section(ctx)

        @nb.on_click("btn_tr_fade_in")
        def _on_tr_fade_in(ctx: Any) -> None:
            self._cycle_selected_clip_fade(ctx, edge="in")

        @nb.on_click("btn_tr_fade_out")
        def _on_tr_fade_out(ctx: Any) -> None:
            self._cycle_selected_clip_fade(ctx, edge="out")

        @nb.on_click("btn_tr_reset_trim")
        def _on_tr_reset_trim(ctx: Any) -> None:
            tr = self._active_track()
            cid = self._tr_selected_clip_id
            if tr is not None and tr.is_editable and cid:
                self.run_command(format_command("track.trim_clip", tr.id, cid, reset=True), ctx=ctx)

        @nb.on_click("btn_pr_continue")
        def _on_pr_continue(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is not None:
                self.run_command(format_command("phrase.continue", phr.id, open=True), ctx=ctx)

        @nb.on_click("btn_pr_paint_mode")
        def _on_pr_paint_mode(ctx: Any) -> None:
            self._toggle_phrase_paint_mode(ctx)

        @nb.on_click("btn_pr_cut_mode")
        def _on_pr_cut_mode(ctx: Any) -> None:
            self._toggle_phrase_cut_mode(ctx)

        @nb.on_click("btn_pr_split_voices")
        def _on_pr_split_voices(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is not None and len(phr.payload.get("notes") or ()) >= 2:
                self.run_command(format_command("phrase.split_voices", phr.id), ctx=ctx)

        @nb.on_click("btn_pr_lead_tail")
        def _on_pr_lead_tail(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is None or not phr.is_editable:
                return
            steps = (0.0, 1.0, 2.0, 4.0)
            cur = self._phrase_lead_beats(phr)
            nxt = next((s for s in steps if s > cur + 1e-4), 0.0)
            res = self.run_command(format_command("phrase.set_tails", phr.id, lead=nxt, trim=True), ctx=ctx)
            if res.ok:
                self.pr_left_beat = -nxt if nxt > 0.0 else 0.0
                self._sync_live_audio_if_needed()

        @nb.on_click("btn_pr_back_tail")
        def _on_pr_back_tail(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is None or not phr.is_editable:
                return
            steps = (0.0, 1.0, 2.0, 4.0)
            cur = self._phrase_tail_beats(phr)
            nxt = next((s for s in steps if s > cur + 1e-4), 0.0)
            res = self.run_command(format_command("phrase.set_tails", phr.id, tail=nxt, trim=True), ctx=ctx)
            if res.ok:
                if nxt > 0.0:
                    core_b = self._pr_core_beats()
                    vis_b = self._pr_visible_beats()
                    if self.pr_left_beat + vis_b < core_b + nxt:
                        self._set_pr_left_beat((core_b + nxt) - vis_b + 0.5)
                self._sync_live_audio_if_needed()

    @staticmethod
    def _phrase_lead_beats(phrase: Node | None) -> float:
        if phrase is None:
            return 0.0
        return max(0.0, float(Decimal(str(phrase.payload.get("lead_in_beats", "0")))))

    @staticmethod
    def _phrase_tail_beats(phrase: Node | None) -> float:
        if phrase is None:
            return 0.0
        return max(0.0, float(Decimal(str(phrase.payload.get("tail_out_beats", "0")))))

    def _pr_min_beat(self) -> float:
        return -self._phrase_lead_beats(self._active_phrase())

    def _pr_core_beats(self) -> float:
        phrase = self._active_phrase()
        length_bars = float(phrase.payload.get("length_bars", 4.0)) if phrase else 4.0
        bpb = self._phrase_bpb(phrase)
        return max(bpb, length_bars * bpb)

    def _draw_pr_tail_ruler(
        self,
        sc: Any,
        C: Any,
        phrase: Node | None,
        *,
        grid_x: float,
        ruler_y: float,
        px: float,
        pw: float,
    ) -> None:
        """Render shaded teal Front Tail (`[-lead, 0)`) and amber Back Tail (`[core, core+tail)`) ruler zones (`SPEC-052`)."""
        lead_b = self._phrase_lead_beats(phrase)
        tail_b = self._phrase_tail_beats(phrase)
        if lead_b <= 1e-6 and tail_b <= 1e-6:
            return
        core_b = self._pr_core_beats()
        px_b = self.pr_px_per_beat

        if lead_b > 1e-6:
            lx0 = max(grid_x, grid_x + (-lead_b - self.pr_left_beat) * px_b)
            lx1 = min(px + pw, grid_x + (0.0 - self.pr_left_beat) * px_b)
            if lx1 > lx0 + 1.0:
                sc.rounded_rect(lx0, ruler_y, lx1 - lx0, PR_RULER_H - 1.0, fill=C(13, 148, 136, 52))
                b_tick = -int(math.ceil(lead_b))
                while b_tick < 0:
                    if b_tick >= -lead_b - 1e-4:
                        tx_b = grid_x + (float(b_tick) - self.pr_left_beat) * px_b
                        if grid_x <= tx_b <= px + pw - 8.0:
                            sc.rounded_rect(tx_b, ruler_y + PR_RULER_H - 6.0, 1.0, 5.0, fill=C.from_hex(0x2DD4BF))
                            sc.text(tx_b + 3.0, ruler_y + 4.0, f"{b_tick}", font_size=8.5, mono=True, color=C.from_hex(0x5EEAD4))
                    b_tick += 1
            bx0 = grid_x + (0.0 - self.pr_left_beat) * px_b
            if grid_x <= bx0 <= px + pw:
                sc.rounded_rect(bx0 - 1.0, ruler_y, 2.2, PR_RULER_H, fill=C.from_hex(0x2DD4BF))

        if tail_b > 1e-6:
            tx0 = max(grid_x, grid_x + (core_b - self.pr_left_beat) * px_b)
            tx1 = min(px + pw, grid_x + (core_b + tail_b - self.pr_left_beat) * px_b)
            if tx1 > tx0 + 1.0:
                sc.rounded_rect(tx0, ruler_y, tx1 - tx0, PR_RULER_H - 1.0, fill=C(245, 158, 11, 48))
                k = 0
                while k < int(math.ceil(tail_b)):
                    bt = core_b + float(k)
                    tx_b = grid_x + (bt - self.pr_left_beat) * px_b
                    if grid_x <= tx_b <= px + pw - 8.0:
                        sc.rounded_rect(tx_b, ruler_y + PR_RULER_H - 6.0, 1.0, 5.0, fill=C.from_hex(0xFBBF24))
                        lbl_t = ("+Tail" if px_b >= 42.0 else "+T") if k == 0 else f"+{k}"
                        sc.text(tx_b + 3.0, ruler_y + 4.0, lbl_t, font_size=8.5, mono=True, color=C.from_hex(0xFDE68A))
                    k += 1
            bx_end = grid_x + (core_b - self.pr_left_beat) * px_b
            if grid_x <= bx_end <= px + pw:
                sc.rounded_rect(bx_end - 1.0, ruler_y, 2.2, PR_RULER_H, fill=C.from_hex(0xF59E0B))

    def _draw_pr_tail_grid(
        self,
        sc: Any,
        C: Any,
        phrase: Node | None,
        *,
        grid_x: float,
        grid_y0: float,
        grid_h: float,
        px: float,
        pw: float,
    ) -> None:
        """Render shaded teal Front Tail and amber Back Tail grid zones + core anchor lines (`SPEC-052`)."""
        lead_b = self._phrase_lead_beats(phrase)
        tail_b = self._phrase_tail_beats(phrase)
        if lead_b <= 1e-6 and tail_b <= 1e-6:
            return
        core_b = self._pr_core_beats()
        px_b = self.pr_px_per_beat

        if lead_b > 1e-6:
            lx0 = max(grid_x, grid_x + (-lead_b - self.pr_left_beat) * px_b)
            lx1 = min(px + pw, grid_x + (0.0 - self.pr_left_beat) * px_b)
            if lx1 > lx0 + 1.0:
                sc.rounded_rect(lx0, grid_y0, lx1 - lx0, grid_h, fill=C(13, 148, 136, 26))
                b_tick = -int(math.ceil(lead_b))
                while b_tick < 0:
                    if b_tick >= -lead_b - 1e-4:
                        tx_b = grid_x + (float(b_tick) - self.pr_left_beat) * px_b
                        if grid_x <= tx_b <= px + pw:
                            sc.rounded_rect(tx_b, grid_y0, 1.0, grid_h, fill=C(45, 212, 191, 48))
                    b_tick += 1
            bx0 = grid_x + (0.0 - self.pr_left_beat) * px_b
            if grid_x <= bx0 <= px + pw:
                sc.rounded_rect(bx0 - 1.0, grid_y0, 2.2, grid_h, fill=C.from_hex(0x2DD4BF))

        if tail_b > 1e-6:
            tx0 = max(grid_x, grid_x + (core_b - self.pr_left_beat) * px_b)
            tx1 = min(px + pw, grid_x + (core_b + tail_b - self.pr_left_beat) * px_b)
            if tx1 > tx0 + 1.0:
                sc.rounded_rect(tx0, grid_y0, tx1 - tx0, grid_h, fill=C(245, 158, 11, 24))
                k = 0
                while k < int(math.ceil(tail_b)):
                    bt = core_b + float(k)
                    tx_b = grid_x + (bt - self.pr_left_beat) * px_b
                    if grid_x <= tx_b <= px + pw:
                        sc.rounded_rect(tx_b, grid_y0, 1.0, grid_h, fill=C(251, 191, 36, 48))
                    k += 1
            bx_end = grid_x + (core_b - self.pr_left_beat) * px_b
            if grid_x <= bx_end <= px + pw:
                sc.rounded_rect(bx_end - 1.0, grid_y0, 2.2, grid_h, fill=C.from_hex(0xF59E0B))

    def _track_fork_selected(self, ctx: Any, *, place: str = "replace") -> None:
        tr = self._active_track()
        cid = self._tr_selected_clip_id
        if tr is None or not tr.is_editable or not cid:
            return
        self.run_command(format_command("track.fork_clip", tr.id, cid, place=place, open=True), ctx=ctx)

    def _track_split_selected(self, ctx: Any) -> None:
        tr = self._active_track()
        cid = self._tr_selected_clip_id
        if tr is None or not tr.is_editable or not cid:
            return
        cl = next((c for c in (tr.payload.get("clips") or ()) if str(c.get("clip_id")) == cid), None)
        if cl is None:
            return
        sb = float(cl.get("start_beat", 0.0))
        _lead_b, core_b, _tail_b = self._clip_timing_beats(cl)
        # Prefer active playhead beat, else Track insert cursor beat, if it lies cleanly inside the selected clip; else midpoint
        split_b: float | None = None
        if self.audio is not None and self.play_mode == "track" and self.is_playing:
            cur_b = float(self.audio.position_sec) * float(self._get_bpm()) / 60.0
            cur_snap = round(cur_b * 2.0) / 2.0
            if sb + 0.25 <= cur_snap <= sb + core_b - 0.25:
                split_b = cur_snap
        if split_b is None:
            cur_c = getattr(self, "_tr_cursor_beat", None)
            if cur_c is not None:
                c_snap = round(float(cur_c) * 4.0) / 4.0
                if sb + 0.25 <= c_snap <= sb + core_b - 0.25:
                    split_b = c_snap
        if split_b is not None:
            res = self.run_command(format_command("track.split_clip", tr.id, cid, beat=split_b), ctx=ctx)
        else:
            res = self.run_command(format_command("track.split_clip", tr.id, cid), ctx=ctx)
        if res.ok and res.data.get("right_clip_id"):
            self._tr_selected_clip_ids = {str(res.data["right_clip_id"])}

    def _build_track_clip_context_items(self, node: Node) -> list[tuple[str, str, int]]:
        """Return Track clip-scoped section/variation/split items when right-clicking selected Track clip(s)."""
        focal = self._focal_node()
        if self.view_mode != "editor" or focal is None or focal.kind != "track" or not focal.is_editable:
            return []
        sel_cids = sorted(self._tr_selected_clip_ids)
        if not sel_cids:
            return []
        clips_map = {str(c.get("clip_id")): c for c in (focal.payload.get("clips") or ())}
        sel_clips = [clips_map[c] for c in sel_cids if c in clips_map]
        if not sel_clips or not any(str(c.get("source_node_id") or c.get("realization_id") or "") == node.id for c in sel_clips):
            return []

        out: list[tuple[str, str, int]] = []
        sel_aids = sorted(self._tr_selected_auto_ids)
        if len(sel_clips) > 1 or node.kind != "track":
            lbl_sec = f"⊞ Make Section ({len(sel_clips)} clips)" if len(sel_clips) > 1 else "⊞ Make Section from Clip"
            out.append(
                (
                    lbl_sec,
                    format_command(
                        "track.make_section",
                        focal.id,
                        clips=",".join(sel_cids),
                        autos=",".join(sel_aids) if sel_aids else None,
                    ),
                    0x0D9488,
                )
            )
        if len(sel_clips) == 1 and node.kind == "track":
            out.append(("⊟ Unpack Section to Track", format_command("track.unpack_section", focal.id, clip_id=sel_cids[0]), 0x0D9488))
        if len(sel_clips) != 1:
            return out

        cid = sel_cids[0]
        cl = sel_clips[0]
        has_phrase_origin = (
            node.kind == "realization"
            and node.is_derived
            and hasattr(node.origin, "inputs")
            and bool((node.origin.inputs or {}).get("phrase"))
        )
        if has_phrase_origin:
            out.append(("✦ Fork Variation (In-Place)", format_command("track.fork_clip", focal.id, cid, place="replace", open=True), 0x10B981))
            out.append(("✦ Fork Variation After (Ctrl+Shift+D)", format_command("track.fork_clip", focal.id, cid, place="after", open=True), 0x059669))
            out.append(("→ Continue New Phrase After", format_command("track.continue_clip", focal.id, cid, open=True), 0x0EA5E9))
            out.append(("ƒ Quick Var: +1 Oct", format_command("track.quick_var_clip", focal.id, cid, mode="oct_up", **{"async": True}), 0x8B5CF6))
            out.append(("ƒ Quick Var: −1 Oct", format_command("track.quick_var_clip", focal.id, cid, mode="oct_down", **{"async": True}), 0x7C3AED))
            out.append(("ƒ Quick Var: Thin 50% (B-osa)", format_command("track.quick_var_clip", focal.id, cid, mode="thin", **{"async": True}), 0xF59E0B))
        sb = float(cl.get("start_beat", 0.0))
        _lead_b, core_b, _tail_b = self._clip_timing_beats(cl)
        click_b = getattr(self, "_tr_ctx_click_beat", None)
        if click_b is not None and sb + 0.25 <= float(click_b) <= sb + core_b - 0.25:
            sb_cut = round(float(click_b) * 4.0) / 4.0
            out.append((f"✂ Split Here (@ {sb_cut:g}b)", format_command("track.split_clip", focal.id, cid, beat=sb_cut), 0x38BDF8))
        else:
            out.append(("✂ Split Clip Midpoint (S)", format_command("track.split_clip", focal.id, cid), 0x38BDF8))
        ob_cur = float(cl.get("offset_beats", 0.0) or 0.0)
        out.append(("« Micro-Shift −¼b (−1/16)", format_command("track.trim_clip", focal.id, cid, nudge_offset=-0.25), 0x06B6D4))
        out.append(("» Micro-Shift +¼b (+1/16)", format_command("track.trim_clip", focal.id, cid, nudge_offset=0.25), 0x06B6D4))
        if abs(ob_cur) > 1e-4:
            out.append((f"↺ Reset Micro-Shift ({ob_cur:+g}b)", format_command("track.trim_clip", focal.id, cid, offset="none"), 0x475569))

        # On-the-fly Take / Variation Swap list (right-click context menu — unlimited room!)
        swap_cands = self._clip_swap_candidates(focal, cl)
        cur_sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
        other_cands = [cn for cn in swap_cands if cn.id != cur_sid][:6]
        for cn in other_cands:
            c_lbl = _display_name(cn)
            # Prefer concise phrase name when derived take label is `"Voice (Phrase)"`
            if cn.kind == "realization" and cn.is_derived and cn.origin is not None and isinstance(getattr(cn.origin, "inputs", None), Mapping):
                p_in = cn.origin.inputs.get("phrase") or ()
                if p_in and p_in[0] in self.controller.graph:
                    c_lbl = _display_name(self.controller.graph.get(p_in[0]))
            if len(c_lbl) > 26:
                c_lbl = c_lbl[:25] + "…"
            out.append((f"⇄ Swap: {c_lbl}", format_command("track.swap_clip", focal.id, cid, cn.id), 0x6366F1))
        return out

    def _clip_swap_candidates(self, track: Node, clip: Mapping[str, Any]) -> list[Node]:
        """Return ordered sibling/alternative Takes (or Sections) compatible with `clip` for live swapping."""
        g = self.controller.graph
        src_id = str(clip.get("source_node_id") or clip.get("realization_id") or "")
        if not src_id or src_id not in g:
            return []
        src = g.get(src_id)
        if src.kind == "track":
            # Nested section clip -> other non-cyclic sub-tracks
            out_tr = [
                n for n in g.nodes(kind="track")
                if n.id != track.id and track.id not in g.downstream(n.id)
            ]
            out_tr.sort(key=lambda n: n.id)
            return out_tr
        if src.kind != "realization":
            return []

        def _is_mix_bounce(rn: Node) -> bool:
            if not rn.is_derived or rn.origin is None:
                return False
            cmd = str(getattr(rn.origin, "command", "") or "")
            return cmd.startswith("mix.") or cmd.startswith("track.") or cmd.startswith("export.")

        # Infer clip's target Voice ID from take origin or lane default
        voice_id = ""
        if src.is_derived and src.origin is not None and isinstance(getattr(src.origin, "inputs", None), Mapping):
            v_in = src.origin.inputs.get("voice") or ()
            if v_in:
                voice_id = str(v_in[0])
        if not voice_id:
            lid = str(clip.get("lane_id") or "")
            for ln in (track.payload.get("lanes") or ()):
                if isinstance(ln, Mapping) and str(ln.get("lane_id") or "") == lid:
                    voice_id = str(ln.get("default_voice_id") or "")
                    break

        same_voice: list[Node] = []
        raw_takes: list[Node] = []
        other_takes: list[Node] = []
        for rn in sorted(g.nodes(kind="realization"), key=lambda n: n.id):
            if _is_mix_bounce(rn):
                continue
            r_vid = ""
            if rn.is_derived and rn.origin is not None and isinstance(getattr(rn.origin, "inputs", None), Mapping):
                v_in = rn.origin.inputs.get("voice") or ()
                if v_in:
                    r_vid = str(v_in[0])
            if voice_id and r_vid == voice_id:
                same_voice.append(rn)
            elif not rn.is_derived:
                raw_takes.append(rn)
            else:
                other_takes.append(rn)

        if len(same_voice) >= 2:
            return same_voice
        if not src.is_derived and len(raw_takes) >= 2:
            return raw_takes
        merged: list[Node] = []
        seen: set[str] = set()
        for grp in (same_voice, [src], raw_takes, other_takes):
            for rn in grp:
                if rn.id not in seen:
                    seen.add(rn.id)
                    merged.append(rn)
        return merged

    def _cycle_selected_clip_take(self, ctx: Any, *, step: int = 1) -> None:
        """Cycle the selected Track clip to the next/previous sibling Take in-place (hot-swaps live playback!)."""
        tr = self._active_track()
        cid = self._tr_selected_clip_id
        if tr is None or not tr.is_editable or not cid:
            return
        cl = next((c for c in (tr.payload.get("clips") or ()) if str(c.get("clip_id")) == cid), None)
        if cl is None:
            return
        cands = self._clip_swap_candidates(tr, cl)
        if len(cands) < 2:
            ctx.toast("No other takes to swap with — use ✦ Fork to create a variation")
            return
        cur_sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
        cur_i = next((i for i, n in enumerate(cands) if n.id == cur_sid), 0)
        nxt = cands[(cur_i + step) % len(cands)]
        self.run_command(format_command("track.swap_clip", tr.id, cid, nxt.id), ctx=ctx)

    def _draw_clip_repeat_badge(
        self, sc: Any, C: Any, cx_core: float, ly: float, cw_core: float, repeat_n: int
    ) -> None:
        """Render subtle amber `×2` / `×3` repeat-honesty badge on repeated Track clips (`SPEC-051`)."""
        if repeat_n < 2 or cw_core < 50.0:
            return
        badge_txt = f"×{repeat_n}"
        bw = max(22.0, 9.0 + len(badge_txt) * 6.5)
        bx = cx_core + cw_core - bw - 5.0
        by = ly + 10.0
        sc.rounded_rect(
            bx, by, bw, 15.0, corner_radius=3.5,
            fill=C(180, 83, 9, 215), border_width=0.9, border_color=C.from_hex(0xFCD34D),
        )
        sc.text(bx + 4.5, by + 2.5, badge_txt, font_size=9.0, mono=True, bold=True, color=C.from_hex(0xFEF3C7))

    def _render_track_variation_buttons(
        self, nb: Any, C: Any, track: Node, bar_y: float, lx_b: float, right_limit: float
    ) -> float:
        """Render compact `✦ Fork`, `→ Cont`, and `✂ Split` buttons in the Track selection bar."""
        cid = self._tr_selected_clip_id
        if not track.is_editable or not cid or len(self._tr_selected_clip_ids) != 1:
            return lx_b
        cl = next((c for c in (track.payload.get("clips") or ()) if str(c.get("clip_id")) == cid), None)
        if cl is None:
            return lx_b
        src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
        g = self.controller.graph
        src_n = g.get(src_id) if (src_id and src_id in g) else None
        can_fork = (
            src_n is not None
            and src_n.kind == "realization"
            and src_n.is_derived
            and hasattr(src_n.origin, "inputs")
            and bool((src_n.origin.inputs or {}).get("phrase"))
        )
        # Each entry: (widget_id, full_label, compact_label, accent_hex, full_w, compact_w)
        btns: list[tuple[str, str, str, int, float, float]] = []
        if src_n is not None and src_n.kind == "track":
            btns.append(("btn_tr_unpack_section", "⊟ Unpack", "⊟ Unp", 0x0D9488, 68.0, 50.0))
        else:
            btns.append(("btn_tr_make_section", "⊞ Section", "⊞ Sec", 0x0D9488, 70.0, 48.0))
        if can_fork:
            btns.append(("btn_tr_fork_var", "✦ Fork", "✦ Frk", 0x10B981, 54.0, 44.0))
            btns.append(("btn_tr_cont", "→ Cont", "→ Cnt", 0x0EA5E9, 54.0, 44.0))
        btns.append(("btn_tr_split", "✂ Split", "✂ Spl", 0xD97706, 54.0, 44.0))
        if len(self._clip_swap_candidates(track, cl)) >= 2:
            btns.append(("btn_tr_swap_prev", "◀", "◀", 0x6366F1, 22.0, 20.0))
            btns.append(("btn_tr_swap_next", "▶", "▶", 0x6366F1, 22.0, 20.0))
        ob_v = float(cl.get("offset_beats", 0.0) or 0.0)
        ob_lbl = f"{ob_v:+g}b" if abs(ob_v) > 1e-4 else "±0b"
        btns.append(("btn_tr_offset_dec", "«¼", "«¼", 0x0891B2 if abs(ob_v) > 1e-4 else 0x334155, 26.0, 22.0))
        btns.append(("btn_tr_offset_reset", ob_lbl, ob_lbl, 0x0E7490 if abs(ob_v) > 1e-4 else 0x1E293B, 44.0 if abs(ob_v) > 1e-4 else 34.0, 38.0 if abs(ob_v) > 1e-4 else 30.0))
        btns.append(("btn_tr_offset_inc", "¼»", "¼»", 0x0891B2 if abs(ob_v) > 1e-4 else 0x334155, 26.0, 22.0))
        if src_n is not None and src_n.kind == "realization":
            fi = float(cl["fade_in_sec"]) if cl.get("fade_in_sec") is not None else 0.0
            fo = float(cl["fade_out_sec"]) if cl.get("fade_out_sec") is not None else 0.0
            fi_lbl = f"In:{fi:.2g}s" if cl.get("fade_in_sec") is not None else "Fade In"
            fo_lbl = f"Out:{fo:.2g}s" if cl.get("fade_out_sec") is not None else "Fade Out"
            fi_cmp = f"In:{fi:.2g}" if cl.get("fade_in_sec") is not None else "In"
            fo_cmp = f"Out:{fo:.2g}" if cl.get("fade_out_sec") is not None else "Out"
            btns.append(("btn_tr_fade_in", fi_lbl, fi_cmp, 0x0284C7 if fi > 0.015 else 0x334155, 60.0, 46.0))
            btns.append(("btn_tr_fade_out", fo_lbl, fo_cmp, 0x0284C7 if fo > 0.015 else 0x334155, 64.0, 50.0))
            is_trimmed = (
                float(cl.get("trim_start_sec", 0.0) or 0.0) > 1e-4
                or cl.get("trim_end_sec") is not None
                or cl.get("fade_in_sec") is not None
                or cl.get("fade_out_sec") is not None
                or abs(ob_v) > 1e-4
            )
            if is_trimmed:
                btns.append(("btn_tr_reset_trim", "↺ Trim", "↺", 0x475569, 52.0, 26.0))
        gap = 3.0
        avail_w = max(0.0, right_limit - lx_b)
        need_full = sum(b[4] + gap for b in btns)
        use_compact = need_full > avail_w
        for wid, lbl_full, lbl_cmp, acc, bw_full, bw_cmp in btns:
            lbl = lbl_cmp if use_compact else lbl_full
            bw_b = bw_cmp if use_compact else bw_full
            if lx_b + bw_b <= right_limit + 1.0:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=(lx_b, bar_y + 3.0, bw_b, 26.0))
                lx_b += bw_b + gap
        return lx_b

    def _cycle_selected_clip_fade(self, ctx: Any, *, edge: str) -> None:
        """Cycle clip fade-in/out ramp duration cleanly (`auto -> 0.05 -> 0.25 -> 0.5 -> 1.0 -> 0 -> auto`)."""
        tr = self._active_track()
        cid = self._tr_selected_clip_id
        if tr is None or not tr.is_editable or not cid:
            return
        cl = next((c for c in (tr.payload.get("clips") or ()) if str(c.get("clip_id")) == cid), None)
        if cl is None:
            return
        fk = "fade_in_sec" if edge == "in" else "fade_out_sec"
        kw_name = "fade_in" if edge == "in" else "fade_out"
        cur_raw = cl.get(fk)
        steps: tuple[float | str, ...] = (0.05, 0.25, 0.5, 1.0, 0.0, "none")
        if cur_raw is None:
            nxt: float | str = steps[0]
        else:
            cur_v = float(cur_raw)
            if cur_v <= 1e-4:
                nxt = "none"
            else:
                nxt = next((s for s in steps[:-2] if isinstance(s, float) and s > cur_v + 1e-3), 0.0)
        self.run_command(format_command("track.trim_clip", tr.id, cid, **{kw_name: nxt}), ctx=ctx)

    def _try_start_track_clip_trim_drag(
        self,
        tr: Node,
        cl: Mapping[str, Any],
        lx: float,
        beat: float,
        lead_b: float,
        core_b: float,
        tail_b: float,
    ) -> dict[str, Any] | None:
        """Start non-destructive left/right edge trim drag when pointer lands within 8 px of an audio clip edge."""
        g = self.controller.graph
        src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
        if src_id not in g or g.get(src_id).kind != "realization":
            return None
        rn = g.get(src_id)
        src_dur_s = float(Decimal(str(rn.payload.get("duration_sec", "0"))))
        if src_dur_s <= 0.05:
            return None
        sb = float(cl.get("start_beat", 0.0))
        px_b = max(10.0, self.tr_px_per_beat)
        x_left = TR_LANE_W + ((sb - lead_b) - self.tr_left_beat) * px_b
        x_right = TR_LANE_W + ((sb + core_b + tail_b) - self.tr_left_beat) * px_b
        if (x_right - x_left) < 22.0:
            return None
        orig_ts = float(cl.get("trim_start_sec", 0.0) or 0.0)
        orig_te = float(cl["trim_end_sec"]) if cl.get("trim_end_sec") is not None else src_dur_s
        if abs(lx - x_left) <= 8.0:
            return {
                "kind": "trim_left",
                "clip_id": str(cl.get("clip_id")),
                "orig_beat": sb,
                "start_beat": beat,
                "orig_ts": orig_ts,
                "orig_te": orig_te,
                "src_dur_s": src_dur_s,
                "last_ts": orig_ts,
            }
        if abs(lx - x_right) <= 8.0:
            return {
                "kind": "trim_right",
                "clip_id": str(cl.get("clip_id")),
                "orig_beat": sb,
                "start_beat": beat,
                "orig_ts": orig_ts,
                "orig_te": orig_te,
                "src_dur_s": src_dur_s,
                "last_te": orig_te,
            }
        return None

    def _handle_track_clip_trim_drag_move(self, ctx: Any, tr: Node, beat: float) -> bool:
        """Apply live edge-drag trimming on the Track Timeline (`SPEC-066`)."""
        kind = str(self._tr_drag.get("kind") or "")
        if kind not in ("trim_left", "trim_right"):
            return False
        bpm = max(30.0, float(self._get_bpm()))
        spb = 60.0 / bpm
        delta_b = round((beat - float(self._tr_drag["start_beat"])) * 4.0) / 4.0
        cid = str(self._tr_drag["clip_id"])
        orig_ts = float(self._tr_drag["orig_ts"])
        orig_te = float(self._tr_drag["orig_te"])
        src_dur = float(self._tr_drag["src_dur_s"])

        if kind == "trim_left":
            new_ts = max(0.0, min(orig_te - 0.05, round(orig_ts + delta_b * spb, 4)))
            eff_db = (new_ts - orig_ts) / spb
            new_beat = max(0.0, round(float(self._tr_drag["orig_beat"]) + eff_db, 4))
            if abs(new_ts - float(self._tr_drag["last_ts"])) > 1e-4:
                res = self.run_command(
                    format_command("track.trim_clip", tr.id, cid, trim_start=new_ts, beat=new_beat),
                    ctx=ctx,
                    toast=False,
                )
                if res.ok:
                    self._tr_drag["last_ts"] = new_ts
            return True

        new_te = max(orig_ts + 0.05, min(src_dur, round(orig_te + delta_b * spb, 4)))
        if abs(new_te - float(self._tr_drag["last_te"])) > 1e-4:
            te_arg: float | str = "none" if abs(new_te - src_dur) < 0.015 else new_te
            res = self.run_command(
                format_command("track.trim_clip", tr.id, cid, trim_end=te_arg),
                ctx=ctx,
                toast=False,
            )
            if res.ok:
                self._tr_drag["last_te"] = new_te
        return True

    def _draw_clip_trim_and_fades(
        self,
        sc: Any,
        C: Any,
        cl: Mapping[str, Any],
        cx_lead: float,
        cx_core: float,
        cx_core_end: float,
        cx_tail_end: float,
        ly: float,
        ch0: float,
        is_sel: bool,
    ) -> None:
        """Render visual half-cosine fade-in/out ramps & crisp edge-trim handles on Track audio clips (`SPEC-066`)."""
        px_per_sec = max(10.0, self.tr_px_per_beat) * (max(30.0, float(self._get_bpm())) / 60.0)
        x0 = min(cx_lead, cx_core)
        x1 = max(cx_core_end, cx_tail_end)
        span_w = max(1.0, x1 - x0)
        y_top = ly + 9.0
        y_bot = ly + 8.0 + ch0 - 1.0

        fi_raw = cl.get("fade_in_sec")
        if fi_raw is not None and float(fi_raw) > 0.015:
            fw = min(span_w * 0.48, float(fi_raw) * px_per_sec)
            if fw >= 4.0:
                sc.polyline([(x0 + 1.0, y_bot), (x0 + fw * 0.5, (y_top + y_bot) * 0.5), (x0 + fw, y_top)], stroke_width=1.8, color=C.from_hex(0x38BDF8))
        fo_raw = cl.get("fade_out_sec")
        if fo_raw is not None and float(fo_raw) > 0.015:
            fw = min(span_w * 0.48, float(fo_raw) * px_per_sec)
            if fw >= 4.0:
                sc.polyline([(x1 - fw, y_top), (x1 - fw * 0.5, (y_top + y_bot) * 0.5), (x1 - 1.0, y_bot)], stroke_width=1.8, color=C.from_hex(0xFBBF24))

        if is_sel and span_w >= 26.0:
            sc.rounded_rect(x0 + 1.0, ly + 12.0, 3.0, max(12.0, ch0 - 8.0), corner_radius=1.5, fill=C.from_hex(0x38BDF8))
            has_slim_tail = (cx_tail_end - cx_core_end) >= 2.0
            r_y = (ly + 11.0) if has_slim_tail else (ly + 12.0)
            r_h = (max(10.0, min(20.0, ch0 * 0.34) - 4.0)) if has_slim_tail else max(12.0, ch0 - 8.0)
            sc.rounded_rect(x1 - 4.0, r_y, 3.0, r_h, corner_radius=1.5, fill=C.from_hex(0x38BDF8))
        ob_draw = float(cl.get("offset_beats", 0.0) or 0.0)
        if abs(ob_draw) > 1e-4 and (cx_core_end - cx_core) >= 54.0:
            ob_txt = f"«{abs(ob_draw):g}b" if ob_draw < 0.0 else f"+{ob_draw:g}b»"
            ob_w = max(34.0, len(ob_txt) * 5.8 + 8.0)
            ob_x = cx_core_end - ob_w - 5.0
            ob_y = ly + ch0 - 10.0
            sc.rounded_rect(
                ob_x, ob_y, ob_w, 14.0, corner_radius=3.0,
                fill=C(8, 145, 178, 225), border_width=0.8, border_color=C.from_hex(0x67E8F9),
            )
            sc.text(ob_x + 4.0, ob_y + 2.0, ob_txt, font_size=8.5, mono=True, bold=True, color=C.from_hex(0xECFEFF))

    def _draw_prev_phrase_ghost_notes(
        self,
        sc: Any,
        C: Any,
        phrase: Node | None,
        *,
        grid_x: float,
        grid_y0: float,
        row_h: float,
        bpb: float,
        px: float,
        pw: float,
    ) -> None:
        """Draw translucent ghost notes of the linked previous phrase's final bar inside Bar 1 (`SPEC-051`)."""
        if phrase is None:
            return
        prev_id = str(phrase.metadata.get("prev_phrase_id") or "").strip()
        g = self.controller.graph
        if not prev_id or prev_id == phrase.id or prev_id not in g:
            return
        prev_node = g.get(prev_id)
        if prev_node.kind != "phrase":
            return
        prev_notes = list(prev_node.payload.get("notes") or ())
        if not prev_notes:
            return
        prev_bars = max(1.0, float(Decimal(str(prev_node.payload.get("length_bars", 4)))))
        prev_bpb = beats_per_bar(self._phrase_time_sig(prev_node))
        prev_total = prev_bars * prev_bpb
        win_start = max(0.0, prev_total - prev_bpb)

        ghost_fill = C(167, 139, 250, 56)
        ghost_bdr = C(196, 181, 253, 135)
        for gn in prev_notes:
            gsb = float(gn.get("start_beat", 0.0))
            gdur = _note_dur(gn)
            if gsb + gdur <= win_start + 1e-4:
                continue
            rel_s = max(0.0, gsb - win_start)
            rel_e = min(bpb, (gsb + gdur) - win_start)
            if rel_e <= rel_s + 1e-4:
                continue
            pitch = int(gn.get("pitch", 60))
            r = self.pr_top_pitch - pitch
            if not (0 <= r < VISIBLE_PITCH_ROWS):
                continue
            nx = grid_x + (rel_s - self.pr_left_beat) * self.pr_px_per_beat
            nw = max(8.0, (rel_e - rel_s) * self.pr_px_per_beat)
            if nx + nw < grid_x or nx > px + pw:
                continue
            ry = grid_y0 + r * row_h
            sc.rounded_rect(
                nx + 1.0, ry + 1.5, max(6.0, nw - 2.0), max(6.0, row_h - 3.0),
                corner_radius=3.0, fill=ghost_fill, border_width=1.0, border_color=ghost_bdr,
            )

        # Subtle badge showing the linked previous phrase at top-right of Piano Roll grid
        lbl = self._trunc(f"← Ghost: {_display_name(prev_node)}", 180.0, 9.0, mono=True)
        bw = min(192.0, max(78.0, len(lbl) * 5.8 + 14.0))
        bx = px + pw - bw - 8.0
        by = grid_y0 + 4.0
        sc.rounded_rect(
            bx, by, bw, 16.0, corner_radius=4.0,
            fill=C(46, 16, 101, 185), border_width=0.8, border_color=C(196, 181, 253, 150),
        )
        sc.text(bx + 6.0, by + 3.0, lbl, font_size=9.0, mono=True, color=C.from_hex(0xDDD6FE))

    # --- Phrase Editor Scissors (`✂ Cut` / `phrase.split` — `WRK-093` / `SPEC-085`) ---

    def _hook_phrase_split(self, data: Mapping[str, Any]) -> None:
        """Immediately chamber the right half in the Revolver at beat 0 for rapid 'snip, snip, snip' chaining."""
        rid = str(data.get("right_phrase_id") or "")
        if rid and rid in self.controller.graph:
            self.selection_by_kind["phrase"] = rid
            self.focal_node_id = rid
            self.view_mode = "editor"
            self.pr_left_beat = 0.0
            self.selected_note_indices.clear()
            self._pr_grid_sel = None
            self._pr_cut_hover_beat = None
            self._ensure_selections()

    def _toggle_phrase_paint_mode(self, ctx: Any = None, *, force: bool | None = None) -> None:
        cur = bool(getattr(self, "_pr_paint_mode", False))
        nxt = (not cur) if force is None else bool(force)
        self._pr_paint_mode = nxt
        if nxt:
            self._pr_cut_mode = False
            self._pr_cut_hover_beat = None
        if ctx is not None:
            ctx.toast(
                "✎ Paint Brush ON — drag L→R to merge (respects Mask Lock; B / Esc / Right-click to exit)"
                if nxt
                else "↖ Select / Draw Tool"
            )

    def _toggle_phrase_cut_mode(self, ctx: Any = None, *, force: bool | None = None) -> None:
        cur = bool(getattr(self, "_pr_cut_mode", False))
        nxt = (not cur) if force is None else bool(force)
        self._pr_cut_mode = nxt
        self._pr_cut_hover_beat = None
        if nxt:
            self._pr_paint_mode = False
        if ctx is not None:
            ctx.toast(
                "✂ Scissors ON — click Piano Roll to split (C / Esc / Right-click to exit)"
                if nxt
                else "↖ Select / Draw Tool"
            )

    def _exit_phrase_tools(self, ctx: Any = None) -> bool:
        if bool(getattr(self, "_pr_paint_mode", False)):
            self._toggle_phrase_paint_mode(ctx, force=False)
            return True
        if bool(getattr(self, "_pr_cut_mode", False)):
            self._toggle_phrase_cut_mode(ctx, force=False)
            return True
        return False

    def _track_add_chambered_phrase_at_cursor(self, ctx: Any) -> bool:
        """Hotkey `A` in Track View: render (or reuse) chambered Phrase+Voice and drop under the yellow cursor."""
        tr = self._active_track()
        if tr is None or not tr.is_editable:
            return False
        ph = self._active_phrase()
        if ph is None:
            ctx.toast("No phrase chambered in Revolver — pick or create a Phrase first")
            return True
        vn = self._active_voice()
        if vn is None:
            ctx.toast("No voice chambered in Revolver — pick a Voice first")
            return True
        from core.track_harmony import is_chord_lane

        lanes = list(tr.payload.get("lanes") or [])
        def _is_playable_lane(ln: Mapping[str, Any] | None) -> bool:
            if not isinstance(ln, Mapping):
                return False
            lid_s = str(ln.get("lane_id") or "")
            if lid_s == "lane_auto" or is_chord_lane(ln):
                return False
            return True

        sel_ln = next((ln for ln in lanes if ln.get("lane_id") == self._tr_selected_lane_id), None)
        if _is_playable_lane(sel_ln):
            lane_id = str(sel_ln["lane_id"])
        else:
            v_ln = next((ln for ln in lanes if _is_playable_lane(ln) and str(ln.get("default_voice_id") or "") == vn.id), None)
            if v_ln is not None:
                lane_id = str(v_ln["lane_id"])
            else:
                any_ln = next((ln for ln in lanes if _is_playable_lane(ln)), None)
                lane_id = str(any_ln["lane_id"]) if any_ln is not None else (str(lanes[0]["lane_id"]) if lanes else "lane_1")

        cur_c = getattr(self, "_tr_cursor_beat", None)
        if cur_c is not None:
            insert_beat = round(max(0.0, float(cur_c)) * 4.0) / 4.0
        else:
            insert_beat = self._resolve_track_insert_beat(tr, lane_id)

        res = self.run_command(
            format_command(
                "track.add_clip",
                tr.id,
                ph.id,
                lane=lane_id,
                beat=insert_beat,
                voice=vn.id,
                render=True,
                seed=self.seed_value,
                **{"async": True},
            ),
            ctx=ctx,
        )
        if res.ok and res.data.get("clip_id"):
            self._tr_selected_clip_id = str(res.data["clip_id"])
            self._tr_selected_clip_ids = {str(res.data["clip_id"])}
            self._tr_selected_auto_ids.clear()
            self._tr_selected_lane_id = lane_id
            self._mark_track_selection_changed()
            tr_now = self._active_track()
            cl_new = next(
                (c for c in ((tr_now.payload.get("clips") or ()) if tr_now else ()) if str(c.get("clip_id")) == str(res.data["clip_id"])),
                None,
            )
            dur_b = self._clip_duration_beats(cl_new) if cl_new is not None else 4.0
            self._ensure_track_range_visible(tr_now, insert_beat, insert_beat + dur_b)
        return True

    def _handle_phrase_tool_key(self, ctx: Any, key: str, ctrl: bool, mods: Mapping[str, Any]) -> bool:
        if self.view_mode != "editor" or ctrl or bool(mods.get("alt")) or bool(mods.get("shift")):
            return False
        if (
            self._context_menu
            or self.show_compose
            or self.show_voice_designer
            or self.show_projects_modal
            or self.show_inst_modal
            or self.show_export_modal
            or self.show_midi_modal
            or self.show_mic_modal
            or self.show_song_info
            or self.show_help
            or self.show_cartridge_browser
        ):
            return False
        kl = key.lower()
        f_n = self._focal_node()
        if f_n is None:
            return False
        if kl == "a" and f_n.kind == "track" and f_n.is_editable:
            return self._track_add_chambered_phrase_at_cursor(ctx)
        if kl not in ("c", "b") or f_n.kind != "phrase":
            return False
        if kl == "c":
            self._toggle_phrase_cut_mode(ctx)
            return True
        if kl == "b" and self.phrase_view_mode == "piano":
            self._toggle_phrase_paint_mode(ctx)
            return True
        return False

    def _render_phrase_cut_button(
        self,
        nb: Any,
        C: Any,
        phrase: Node | None,
        cut_x: float,
        y: float,
        right_limit: float,
    ) -> None:
        if phrase is None:
            return
        avail = right_limit - cut_x - 6.0
        if avail < 30.0:
            return
        paint_on = bool(getattr(self, "_pr_paint_mode", False))
        cut_on = bool(getattr(self, "_pr_cut_mode", False))
        x_cur = cut_x
        can_split = len(phrase.payload.get("notes") or ()) >= 2
        if self.phrase_view_mode == "piano" and avail >= 60.0:
            vw_b = 0.0
            vlbl = ""
            gap = 4.0
            if can_split and avail >= 178.0:
                pw_b, plbl = 58.0, "✎ Paint"
                cw_b, clbl = 52.0, "✂ Cut"
                vw_b, vlbl = 60.0, "≡ Voices"
            elif can_split and avail >= 132.0:
                gap = 3.0
                pw_b, plbl = 48.0, "✎ Drw"
                cw_b, clbl = 42.0, "✂ Cut"
                vw_b, vlbl = 42.0, "≡ Voi"
            elif can_split and avail >= 96.0:
                gap = 3.0
                pw_b, plbl = 30.0, "✎"
                cw_b, clbl = 30.0, "✂"
                vw_b, vlbl = 30.0, "≡"
            elif avail >= 114.0:
                pw_b, plbl = 58.0, "✎ Paint"
                cw_b, clbl = 52.0, "✂ Cut"
            elif avail >= 86.0:
                pw_b, plbl = 46.0, "✎ Drw"
                cw_b, clbl = 36.0, "✂"
            else:
                pw_b, plbl = 28.0, "✎"
                cw_b, clbl = 28.0, "✂"
            nb.button(
                "btn_pr_paint_mode",
                plbl,
                accent=C.from_hex(0x0D9488 if paint_on else 0x334155),
                rect=(x_cur, y, pw_b, 28.0),
            )
            x_cur += pw_b + gap
            nb.button(
                "btn_pr_cut_mode",
                clbl,
                accent=C.from_hex(0xD97706 if cut_on else 0x334155),
                rect=(x_cur, y, cw_b, 28.0),
            )
            if vw_b > 0.0:
                x_cur += cw_b + gap
                nb.button(
                    "btn_pr_split_voices",
                    vlbl,
                    accent=C.from_hex(0x4F46E5),
                    rect=(x_cur, y, vw_b, 28.0),
                )
            return
        w = 54.0 if avail >= 54.0 else 32.0
        lbl = "✂ Cut" if w >= 50.0 else "✂"
        nb.button(
            "btn_pr_cut_mode",
            lbl,
            accent=C.from_hex(0xD97706 if cut_on else 0x334155),
            rect=(cut_x, y, w, 28.0),
        )

    def _phrase_paint_cell_bounds(self, phrase: Node, beat: float) -> tuple[float, float]:
        b = max(self._pr_min_beat(), float(beat))
        s = float(self._snap(b, phrase))
        d = max(0.0625, float(self._cell_dur(s, phrase)))
        return s, s + d

    def _recompute_phrase_paint_preview(self, phrase: Node) -> list[dict[str, Any]]:
        if not self._pr_drag or self._pr_drag.get("mode") != "paint":
            return []
        raw_pts = list(self._pr_drag.get("raw_points") or ())
        cells = sample_paint_stroke_cells(
            raw_pts,
            lambda b: self._phrase_paint_cell_bounds(phrase, b),
        )
        mask_node = self._active_mask_phrase(phrase)
        mask_enf = bool(mask_node is not None and self._active_mask_enforced(phrase))
        spans = build_paint_stroke_spans(
            cells,
            mask_payload=(mask_node.payload if mask_node is not None else None),
            mask_enforced=mask_enf,
        )
        self._pr_drag["preview_spans"] = spans
        return spans

    def _handle_phrase_paint_move(self, ctx: Any, phrase: Node, beat: float, pitch: int) -> None:
        if not self._pr_drag or self._pr_drag.get("mode") != "paint":
            return
        prev_spans = list(self._pr_drag.get("preview_spans") or ())
        self._pr_drag["raw_points"].append((float(beat), int(pitch)))
        spans = self._recompute_phrase_paint_preview(phrase)
        if spans:
            tail_p = int(spans[-1]["pitch"])
            if (
                tail_p != self._pr_drag.get("last_audition_pitch")
                or len(spans) > len(prev_spans)
            ):
                self._pr_drag["last_audition_pitch"] = tail_p
                if self.audio is not None:
                    self.audio.audition_note(tail_p, velocity=0.75, duration_sec=0.18)
        if spans == prev_spans and hasattr(ctx, "suppress_full_render"):
            ctx.suppress_full_render()

    def _finish_phrase_paint_stroke(self, ctx: Any) -> None:
        drag = self._pr_drag
        if not drag or drag.get("mode") != "paint":
            return
        pid = str(drag.get("phrase_id") or "")
        spans = list(drag.get("preview_spans") or ())
        self._pr_drag = None
        if not pid or pid not in self.controller.graph:
            return
        if not spans:
            phr = self.controller.graph.get(pid)
            mask_node = self._active_mask_phrase(phr)
            if mask_node is not None and self._active_mask_enforced(phr) and ctx is not None:
                ctx.toast("Blocked by Phrase Mask — click Free to paint outside chords")
            return
        res = self.run_command(
            format_command("phrase.paint", pid, spans=format_paint_spans(spans)),
            ctx=ctx,
            toast=False,
        )
        if res.ok:
            self.selected_note_indices = {int(i) for i in (res.data.get("affected_indices") or ())}
            self._sync_live_audio_if_needed()

    def _phrase_cut_snap_beat(
        self,
        phrase: Node,
        lx: float,
        *,
        is_ruler: bool = False,
        shift: bool = False,
    ) -> float | None:
        px_per_b = max(12.0, float(self.pr_px_per_beat))
        x_in_grid = lx if is_ruler else (lx - KEY_RAIL_W)
        if x_in_grid < 0.0:
            return None
        raw_b = self.pr_left_beat + x_in_grid / px_per_b
        bpb = max(0.25, float(beats_per_bar(self._phrase_time_sig(phrase))))
        total_b = max(bpb, float(self._pr_total_beats()))
        if shift or is_ruler:
            cut_b = round(raw_b / bpb) * bpb
        else:
            cut_b = float(self._snap(raw_b, phrase))
        if cut_b <= 1e-4 or cut_b >= total_b - 1e-4:
            return None
        return round(cut_b, 4)

    def _update_phrase_cut_hover(self, ctx: Any, ev: Mapping[str, Any]) -> bool:
        if not bool(getattr(self, "_pr_cut_mode", False)) or self.view_mode != "editor":
            if getattr(self, "_pr_cut_hover_beat", None) is not None:
                self._pr_cut_hover_beat = None
            return False
        rid = str(ev.get("region_id") or "")
        phrase = self._active_phrase()
        if phrase is not None and rid in ("piano_roll", "pr_grid_ruler") and not ev.get("dragging"):
            loc = ev.get("local")
            if isinstance(loc, list) and len(loc) >= 1:
                mods = ev.get("modifiers") or {}
                cut_b = self._phrase_cut_snap_beat(
                    phrase,
                    float(loc[0]),
                    is_ruler=(rid == "pr_grid_ruler"),
                    shift=bool(mods.get("shift")),
                )
                prev = getattr(self, "_pr_cut_hover_beat", None)
                if cut_b != prev:
                    self._pr_cut_hover_beat = cut_b
                    self._render_studio(ctx)
                elif hasattr(ctx, "suppress_full_render"):
                    ctx.suppress_full_render()
                return True
        if getattr(self, "_pr_cut_hover_beat", None) is not None:
            self._pr_cut_hover_beat = None
            self._render_studio(ctx)
            return True
        return False

    def _try_phrase_cut_click(self, ctx: Any, ev: Mapping[str, Any], *, is_ruler: bool = False) -> bool:
        if bool(getattr(self, "_pr_cut_mode", False)):
            btn = str(ev.get("button") or "left")
            if btn == "right":
                self._toggle_phrase_cut_mode(ctx, force=False)
                return True
            if btn != "left":
                return True
            phrase = self._active_phrase()
            loc = ev.get("local")
            if phrase is None or not isinstance(loc, list) or len(loc) < 1:
                return True
            mods = ev.get("modifiers") or {}
            cut_b = self._phrase_cut_snap_beat(
                phrase,
                float(loc[0]),
                is_ruler=is_ruler,
                shift=bool(mods.get("shift")),
            )
            if cut_b is None:
                if ctx is not None:
                    ctx.toast("Click inside the phrase (past beat 0 and before the end) to split")
                return True
            self.run_command(format_command("phrase.split", phrase.id, beat=cut_b), ctx=ctx)
            return True

        if not is_ruler and bool(getattr(self, "_pr_paint_mode", False)):
            btn = str(ev.get("button") or "left")
            if btn == "right":
                self._toggle_phrase_paint_mode(ctx, force=False)
                return True
            if btn != "left":
                return True
            loc = ev.get("local")
            if not isinstance(loc, list) or len(loc) < 2:
                return True
            lx, ly = float(loc[0]), float(loc[1])
            if lx < KEY_RAIL_W:
                return False
            phrase = self._active_phrase()
            if phrase is None:
                return True
            if not phrase.is_editable:
                if ctx is not None:
                    ctx.toast("Phrase is derived/immutable — click Thaw to paint")
                return True
            beat, pitch = self._local_to_beat_pitch(lx, ly)
            self._pr_drag = {
                "mode": "paint",
                "phrase_id": phrase.id,
                "raw_points": [(beat, pitch)],
                "preview_spans": [],
                "last_audition_pitch": None,
            }
            spans = self._recompute_phrase_paint_preview(phrase)
            if spans:
                tail_p = int(spans[-1]["pitch"])
                self._pr_drag["last_audition_pitch"] = tail_p
                if self.audio is not None:
                    self.audio.audition_note(tail_p, velocity=0.82, duration_sec=0.22)
            return True

        return False

    def _render_phrase_cut_guide(
        self,
        sc: Any,
        C: Any,
        phrase: Node | None,
        grid_x: float,
        grid_y0: float,
        grid_w: float,
        grid_h: float,
    ) -> None:
        if phrase is None:
            return
        if bool(getattr(self, "_pr_paint_mode", False)):
            mask_node = self._active_mask_phrase(phrase)
            mask_lock = bool(mask_node is not None and self._active_mask_enforced(phrase))
            pill_txt = "✎ PAINT · Mask Lock (L→R)" if mask_lock else "✎ PAINT · Drag L→R to merge"
            pw_b = max(172.0, len(pill_txt) * 6.0 + 14.0)
            sc.rounded_rect(
                grid_x + 6.0, grid_y0 + 4.0, pw_b, 18.0, corner_radius=4.0,
                fill=C(6, 95, 70, 215) if mask_lock else C(15, 118, 110, 215),
                border_width=1.0,
                border_color=C.from_hex(0x34D399 if mask_lock else 0x5EEAD4),
            )
            sc.text(
                grid_x + 12.0, grid_y0 + 7.5,
                pill_txt,
                font_size=9.2, mono=True, bold=True, color=C.from_hex(0xCCFBF1),
            )
            drag = self._pr_drag
            if drag and drag.get("mode") == "paint":
                row_h = max(12.0, grid_h / VISIBLE_PITCH_ROWS)
                for sp in drag.get("preview_spans") or ():
                    sp_p = int(sp["pitch"])
                    row = self.pr_top_pitch - sp_p
                    if not (0 <= row < VISIBLE_PITCH_ROWS):
                        continue
                    nx = grid_x + (float(sp["start_beat"]) - self.pr_left_beat) * self.pr_px_per_beat
                    nw = max(8.0, float(sp["dur_beats"]) * self.pr_px_per_beat)
                    ny = grid_y0 + row * row_h + 1.5
                    if nx + nw < grid_x or nx > grid_x + grid_w:
                        continue
                    sc.rounded_rect(
                        nx, ny, nw, max(6.0, row_h - 3.0), corner_radius=4.0,
                        fill=C(16, 185, 129, 185) if mask_lock else C(20, 184, 166, 185),
                        border_width=1.4,
                        border_color=C.from_hex(0xA7F3D0 if mask_lock else 0x99F6E4),
                    )
            return
        if not bool(getattr(self, "_pr_cut_mode", False)):
            return
        # Subtle top-left Scissors active indicator pill
        sc.rounded_rect(
            grid_x + 6.0, grid_y0 + 4.0, 174.0, 18.0, corner_radius=4.0,
            fill=C(180, 83, 9, 215), border_width=1.0, border_color=C.from_hex(0xFCD34D),
        )
        sc.text(
            grid_x + 12.0, grid_y0 + 7.5,
            "✂ CUT MODE · Click to split",
            font_size=9.2, mono=True, bold=True, color=C.from_hex(0xFEF3C7),
        )
        cut_b = getattr(self, "_pr_cut_hover_beat", None)
        if cut_b is None:
            return
        cx_cut = grid_x + (float(cut_b) - self.pr_left_beat) * self.pr_px_per_beat
        if not (grid_x <= cx_cut <= grid_x + grid_w):
            return
        # Glowing amber vertical scissor guide line
        sc.rounded_rect(cx_cut - 2.0, grid_y0, 4.0, grid_h, fill=C(245, 158, 11, 55))
        sc.rounded_rect(cx_cut - 0.8, grid_y0, 1.8, grid_h, fill=C.from_hex(0xFBBF24))
        bpb = max(0.25, float(beats_per_bar(self._phrase_time_sig(phrase))))
        bar_idx = int(math.floor(float(cut_b) / bpb)) + 1
        in_bar = float(cut_b) - (bar_idx - 1) * bpb
        pill_txt = (
            f"✂ B{bar_idx} ({cut_b:g}b)"
            if abs(in_bar) < 1e-3
            else f"✂ B{bar_idx}+{in_bar:g} ({cut_b:g}b)"
        )
        pw_p = max(66.0, len(pill_txt) * 6.0 + 12.0)
        px_p = max(grid_x + 4.0, min(grid_x + grid_w - pw_p - 4.0, cx_cut - pw_p * 0.5))
        sc.rounded_rect(
            px_p, grid_y0 + 24.0, pw_p, 18.0, corner_radius=4.0,
            fill=C(146, 64, 14, 235), border_width=1.0, border_color=C.from_hex(0xFDE68A),
        )
        sc.text(px_p + 6.0, grid_y0 + 27.5, pill_txt, font_size=9.2, mono=True, bold=True, color=C.from_hex(0xFFFBEB))

    def _render_pr_vscroll(
        self,
        sc: Any,
        C: Any,
        px: float,
        pw: float,
        grid_y0: float,
        grid_h: float,
        notes: Sequence[Mapping[str, Any]],
    ) -> None:
        """Draw Piano Roll right-edge draggable vertical pitch scrollbar + mini note-density radar ticks."""
        vx = px + pw - PR_VSCROLL_W
        sc.rounded_rect(vx, grid_y0, PR_VSCROLL_W - 1.0, grid_h, fill=C.from_hex(0x0A101E))
        sc.rounded_rect(vx, grid_y0, 1.0, grid_h, fill=C.from_hex(0x1E293B))
        min_top = MIN_PITCH + VISIBLE_PITCH_ROWS - 1
        max_scroll = max(1, MAX_PITCH - min_top)
        total_pitches = max(1, MAX_PITCH - MIN_PITCH + 1)
        self._draw_list_vscroll(
            sc, sc, "piano_roll_vscroll",
            track_x=vx + 3.0, track_y=grid_y0 + 2.0,
            track_w=PR_VSCROLL_W - 6.0, track_h=max(24.0, grid_h - 4.0),
            hit_x=vx, hit_w=PR_VSCROLL_W,
            scroll_idx=self._pr_vscroll_idx,
            vis_count=VISIBLE_PITCH_ROWS,
            total_count=total_pitches,
            max_scroll=max_scroll,
            track_fill=0x111827,
        )
        # Overlay subtle glowing cyan pitch-radar ticks so off-screen octaves are visible at a glance
        span_p = float(max(1, MAX_PITCH - MIN_PITCH))
        seen_p: set[int] = set()
        for nt in notes:
            p_val = int(nt.get("pitch", 60))
            if p_val in seen_p or not (MIN_PITCH <= p_val <= MAX_PITCH):
                continue
            seen_p.add(p_val)
            frac_p = (MAX_PITCH - p_val) / span_p
            ry = grid_y0 + 3.0 + frac_p * max(4.0, grid_h - 8.0)
            in_view = (self.pr_top_pitch - VISIBLE_PITCH_ROWS + 1) <= p_val <= self.pr_top_pitch
            sc.rounded_rect(
                vx + 2.0, ry, PR_VSCROLL_W - 4.0, 2.0, corner_radius=1.0,
                fill=C(248, 250, 252, 210) if in_view else C(56, 189, 248, 195),
            )
