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
    CounterpointSlice,
    MultiVoiceCounterpointReport,
    STYLE_DISPLAY_LABELS,
    VALID_CP_LENSES,
    VALID_CP_REGISTERS,
    VALID_CP_STYLES,
    analyze_multi_voice_counterpoint,
    analyze_two_voice_counterpoint,
    default_voice_labels,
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


_CP_VOICE_COLORS: tuple[int, ...] = (
    0x38BDF8,  # V1 Soprano (sky)
    0x34D399,  # V2 Alto/Mid (emerald)
    0xFBBF24,  # V3 Tenor/Inner (amber)
    0xFB7185,  # V4 Bass (rose)
    0xC084FC,  # V5 (violet)
    0x2DD4BF,  # V6 (teal)
)


class GessoCounterpointMixin:
    def _init_counterpoint_state(self) -> None:
        self.cp_overlay_enabled: bool = False
        self.cp_lens: str = "strict"            # "strict" | "dark"
        self.cp_ref_phrase_id: str = "auto"     # "auto" | "self" | explicit phrase_id
        self._cp_pair_filter: str = "all"       # "all" | "i-j" pair key
        self.show_cp_modal: bool = False
        self._cp_gen_style: str = "contrary"    # contrary | lament | halo | suspension
        self._cp_gen_register: str = "auto"     # auto | above | below
        self._cp_gen_seed: int = 0
        self._cp_split_max_voices: int = 6
        self._cp_synced_pid: str | None = None
        self._cp_synced_tuple: tuple[bool, str, str] | None = None
        self._cp_analysis_cache: dict[tuple[Any, ...], CounterpointReport] = {}
        self._cp_multi_cache: dict[tuple[Any, ...], MultiVoiceCounterpointReport] = {}
        self._cp_self_split_cache: dict[tuple[str, str, int], list[tuple[str, list[dict[str, Any]]]]] = {}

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
            if self.show_cp_modal:
                self.show_compass_modal = False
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
            self._cp_pair_filter = "all"
            if self.cp_ref_phrase_id != "auto" and not self.cp_overlay_enabled:
                self.cp_overlay_enabled = True
            self._persist_cp_to_active_phrase(self._active_phrase())
            self._render_studio(ctx)

        @nb.on_change("cp_pair_sel")
        def _on_cp_pair_sel(ctx: Any) -> None:
            self._cp_pair_filter = str(ctx.value("cp_pair_sel") or "all").strip().lower() or "all"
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

    def _split_self_poly_voice_layers(
        self, phrase: Node, *, max_voices: int | None = None
    ) -> list[tuple[str, list[dict[str, Any]]]]:
        """Cached live multi-voice split (`2..6` voices) for internal polyphonic counterpoint (`SPEC-097`)."""
        mv = max(2, min(6, int(self._cp_split_max_voices if max_voices is None else max_voices)))
        ckey = (phrase.id, phrase.content_hash, mv)
        hit = self._cp_self_split_cache.get(ckey)
        if hit is not None:
            return hit
        raw = [dict(n) for n in (phrase.payload.get("notes") or ())]
        if not self._phrase_has_polyphony(raw):
            res: list[tuple[str, list[dict[str, Any]]]] = []
        else:
            on = [float(Decimal(str(n.get("start_beat", "0")))) for n in raw]
            off = [o + max(0.05, _note_dur(n)) for o, n in zip(on, raw)]
            pit = [int(n.get("pitch", 60)) for n in raw]
            groups = separate_voices(on, off, pit, config=VoiceSeparationConfig(max_voices=mv, seed=0))
            if len(groups) >= 2:
                lbls = default_voice_labels(len(groups))
                res = [(lbls[i], [raw[idx] for idx in grp]) for i, grp in enumerate(groups)]
            else:
                res = []
        if len(self._cp_self_split_cache) >= 32:
            self._cp_self_split_cache.clear()
        self._cp_self_split_cache[ckey] = res
        return res

    def _split_self_poly_voices(
        self, phrase: Node
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Backward-compatible 2-voice `(Upper, Bass)` view over `_split_self_poly_voice_layers`."""
        layers = self._split_self_poly_voice_layers(phrase, max_voices=2)
        if len(layers) >= 2:
            return layers[0][1], layers[-1][1]
        return [], []

    def _resolve_pr_cp_voice_set(
        self, phrase: Node | None
    ) -> tuple[list[tuple[str, list[dict[str, Any]]]], str, str, list[tuple[str, list[dict[str, Any]]]], bool]:
        """Return `(voices, ref_label, cache_sig, ghost_groups, is_self_poly)` for Phrase Editor (`SPEC-097`)."""
        if phrase is None:
            return [], "", "", [], False
        raw_a = [dict(n) for n in (phrase.payload.get("notes") or ())]
        if not raw_a:
            return [], "", "", [], False
        sig_a = f"{phrase.id}:{phrase.content_hash}"
        g = self.controller.graph
        ref_sel = str(self.cp_ref_phrase_id or "auto").strip() or "auto"
        my_lbl = _display_name(phrase)

        # 0. Explicit Self (All 2..6 voices inside this polyphonic phrase, zero duplicate shadows!)
        if ref_sel == "self":
            layers = self._split_self_poly_voice_layers(phrase)
            if len(layers) >= 2:
                rl = "Self (Upper vs Bass)" if len(layers) == 2 else f"Self ({len(layers)} voices)"
                return layers, rl, f"self:{sig_a}:{len(layers)}", [], True
            return [], "", "", [], False

        # 1. Explicit user-picked Reference Phrase
        if ref_sel != "auto":
            if ref_sel != phrase.id and ref_sel in g:
                rn = g.get(ref_sel)
                if rn.kind == "phrase":
                    rb = [dict(n) for n in (rn.payload.get("notes") or ())]
                    rl = _display_name(rn)
                    return [(my_lbl, raw_a), (rl, rb)], rl, f"{sig_a}|phr:{rn.id}:{rn.content_hash}", [(rl, rb)], False

        # 2. Active Revolver Track-Context ghost siblings (collects ALL siblings up to 6 voices!)
        p_ctx, _i, _n = self._current_phrase_track_context(phrase)
        if p_ctx is not None and p_ctx.siblings:
            voices_ctx: list[tuple[str, list[dict[str, Any]]]] = [(my_lbl, raw_a)]
            ghosts_ctx: list[tuple[str, list[dict[str, Any]]]] = []
            sig_parts = [sig_a]
            already_ghost = bool(self.pr_track_ctx_enabled and self.pr_track_ctx_show_ghosts)
            for sib in p_ctx.siblings:
                if len(voices_ctx) >= 6:
                    break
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
                voices_ctx.append((lbl, shifted))
                if not already_ghost:
                    ghosts_ctx.append((lbl, shifted))
                sig_parts.append(f"ctx:{sn.id}:{sn.content_hash}:{sib.rel_start_beat:.3f}")
            if len(voices_ctx) >= 2:
                rl = voices_ctx[1][0] if len(voices_ctx) == 2 else f"{len(voices_ctx)} Track voices"
                return voices_ctx, rl, "|".join(sig_parts), ghosts_ctx, False

        # 3. Genuine DAG counterparts (collects ALL sibling split-voice layers / counterpoint companions!)
        my_orig = phrase.origin if phrase.is_derived else None
        my_cmd = str(getattr(my_orig, "command", "") or "")
        my_parent = str(((getattr(my_orig, "inputs", None) or {}).get("phrase") or ("",))[0])
        voices_dag: list[tuple[str, list[dict[str, Any]]]] = [(my_lbl, raw_a)]
        ghosts_dag: list[tuple[str, list[dict[str, Any]]]] = []
        sig_dag = [sig_a]
        for cand in self._phrases():
            if len(voices_dag) >= 6:
                break
            if cand.id == phrase.id or not cand.payload.get("notes"):
                continue
            c_orig = cand.origin if cand.is_derived else None
            c_cmd = str(getattr(c_orig, "command", "") or "")
            c_inp = (getattr(c_orig, "inputs", None) or {}).get("phrase") or ()
            is_cp_pair = (
                (c_cmd == "phrase.counterpoint" and phrase.id in c_inp)
                or (my_cmd == "phrase.counterpoint" and cand.id == my_parent)
            )
            is_voice_sibling = (
                my_cmd == "phrase.split_voice"
                and c_cmd == "phrase.split_voice"
                and bool(my_parent)
                and my_parent in c_inp
            )
            if is_cp_pair or is_voice_sibling:
                cb = [dict(n) for n in (cand.payload.get("notes") or ())]
                cl = _display_name(cand)
                voices_dag.append((cl, cb))
                ghosts_dag.append((cl, cb))
                sig_dag.append(f"sib:{cand.id}:{cand.content_hash}")
        if len(voices_dag) >= 2:
            rl = voices_dag[1][0] if len(voices_dag) == 2 else f"{len(voices_dag)} sibling voices"
            return voices_dag, rl, "|".join(sig_dag), ghosts_dag, False

        # 4. Polyphonic phrase with no external counterpart -> Live Self (All 2..6 voices) with ZERO stale shadow!
        layers = self._split_self_poly_voice_layers(phrase)
        if len(layers) >= 2:
            rl = "Self (Upper vs Bass)" if len(layers) == 2 else f"Self ({len(layers)} voices)"
            return layers, rl, f"self:{sig_a}:{len(layers)}", [], True

        return [], "", "", [], False

    def _resolve_pr_cp_voices(
        self, phrase: Node | None
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, str, str, bool]:
        """Backward-compatible 2-voice wrapper over `_resolve_pr_cp_voice_set`."""
        voices, rl, csig, ghosts, _is_self = self._resolve_pr_cp_voice_set(phrase)
        if len(voices) >= 2:
            return voices[0][1], voices[-1][1], rl, f"{csig}:0", f"{csig}:-1", bool(ghosts)
        return [], [], "", "", "", False

    def _cached_cp_multi_report(
        self,
        voices: Sequence[tuple[str, Sequence[Mapping[str, Any]]]],
        *,
        cache_sig: str,
        lens: str,
        bpb: float,
    ) -> MultiVoiceCounterpointReport:
        ckey = (cache_sig, lens, round(float(bpb), 2))
        hit = self._cp_multi_cache.get(ckey)
        if hit is not None:
            return hit
        rep = analyze_multi_voice_counterpoint(voices, lens=lens, beats_per_bar=bpb)
        if len(self._cp_multi_cache) >= 32:
            self._cp_multi_cache.clear()
        self._cp_multi_cache[ckey] = rep
        return rep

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

    def _draw_cp_multi_on_grid(
        self,
        sc: Any,
        C: Any,
        report: MultiVoiceCounterpointReport,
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
        pair_filter: str = "all",
    ) -> None:
        """Render multi-voice (`2..6` voices) interval connectors, 2D non-overlapping pills & HUD (`SPEC-097`)."""
        vis_b0 = left_beat - 0.5
        vis_b1 = left_beat + (grid_w / max(8.0, px_per_beat)) + 0.5
        palette: dict[str, tuple[int, int, int, int]] = {
            "good":    (0x065F46, 0x34D399, 0xECFDF5, 0x10B981),
            "color":   (0x581C87, 0xE879F9, 0xFAF5FF, 0xC084FC),
            "neutral": (0x1E293B, 0x64748B, 0xE2E8F0, 0x64748B),
            "warn":    (0x78350F, 0xFBBF24, 0xFEF3C7, 0xF59E0B),
            "alert":   (0x881337, 0xFB7185, 0xFFE4E6, 0xF43F5E),
        }
        sev_rank = {"alert": 4, "warn": 3, "color": 2, "good": 1, "neutral": 0}
        disp = report.select_display_slices(pair_key=pair_filter)
        # Prioritize alerts/warnings/suspensions/bites when resolving 2D pill overlap
        ordered = sorted(
            disp,
            key=lambda item: (
                -(sev_rank.get(item[1].severity, 0) + (1 if item[1].is_suspension else 0)),
                item[1].start_beat,
            ),
        )
        placed: list[tuple[float, float, float, float]] = []
        multi_all = (report.voice_count >= 3 and str(pair_filter or "all").strip().lower() == "all")

        for pair_lbl, sl in ordered:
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
                alpha_l = 165 if sl.severity in ("alert", "warn", "color") else 115
                sc.rounded_rect(xm - 0.8, y_lo, 1.6, y_hi - y_lo, fill=C(lr, lg, lb, alpha_l))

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

            pw_b = max(20.0, len(pill) * 5.8 + 8.0)
            ph_b = 14.0
            px_b = max(grid_x + 2.0, min(grid_x + grid_w - pw_b - 2.0, xm - pw_b * 0.5))
            py_b = max(grid_y + 4.0, min(grid_y + grid_h - ph_b - 26.0, 0.5 * (ya + yb) - ph_b * 0.5))
            # 2D collision avoidance against already-placed higher-priority pills
            collides = any(
                not (px_b + pw_b + 3.0 < ox or px_b > ox + ow + 3.0 or py_b + ph_b + 2.0 < oy or py_b > oy + oh + 2.0)
                for ox, oy, ow, oh in placed
            )
            if collides:
                if sl.severity not in ("alert", "warn"):
                    continue
                # Nudge alert/warn pill slightly along connector if possible
                nudged_y = max(grid_y + 4.0, min(grid_y + grid_h - ph_b - 26.0, py_b - ph_b - 3.0))
                if any(
                    not (px_b + pw_b + 2.0 < ox or px_b > ox + ow + 2.0 or nudged_y + ph_b + 1.0 < oy or nudged_y > oy + oh + 1.0)
                    for ox, oy, ow, oh in placed
                ):
                    continue
                py_b = nudged_y
            placed.append((px_b, py_b, pw_b, ph_b))
            sc.rounded_rect(
                px_b, py_b, pw_b, ph_b, corner_radius=3.5,
                fill=C.from_hex(bg_h), border_width=1.0, border_color=C.from_hex(bdr_h),
            )
            sc.text(
                px_b + 4.0, py_b + 2.2, pill,
                font_size=8.2, mono=True, bold=True, color=C.from_hex(txt_h),
            )

        # Bottom-left Multi-Voice Counterpoint HUD
        lens_tag = "Baroque" if report.lens == "strict" else "Dark"
        hud_bdr = 0xC084FC if report.lens == "dark" else 0x2DD4BF
        hud_bg = C(36, 16, 62, 224) if report.lens == "dark" else C(11, 46, 56, 224)
        pf = str(pair_filter or "all").strip().lower()
        pair_tag = ""
        active_rep: Any = report
        if pf != "all":
            for pr in report.pairs:
                if pr.pair_key == pf:
                    pair_tag = f" [{pr.short_label}]"
                    active_rep = pr.report
                    break
        ref_short = (ref_label[:18] + "…") if len(ref_label) > 19 else ref_label
        vp_tag = f"{report.voice_count}v/{report.pair_count}p" if report.voice_count >= 3 else ref_short
        if report.lens == "dark":
            hud_txt = f"⇄ {lens_tag} · {vp_tag}{pair_tag} · {active_rep.independence_pct:.0f}% indep · {active_rep.bite_count}◆ bite · {active_rep.parallel_fifth_count + active_rep.parallel_octave_count} ‖5/8"
        else:
            hud_txt = f"⇄ {lens_tag} · {vp_tag}{pair_tag} · {active_rep.independence_pct:.0f}% indep · {active_rep.parallel_fifth_count + active_rep.parallel_octave_count} ‖5/8 · {active_rep.suspension_count} susp · {active_rep.crossing_count} ×"
        hud_w = min(grid_w - 12.0, max(168.0, len(hud_txt) * 5.6 + 14.0))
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
        """Render optional external Reference Voice ghosts + live multi-voice (`2..6` voices) Counterpoint Overlay in Piano Roll."""
        self._sync_cp_from_phrase(phrase)
        if not self.cp_overlay_enabled or phrase is None or not notes:
            return
        voices, ref_lbl, csig, ghost_groups, is_self_poly = self._resolve_pr_cp_voice_set(phrase)
        if len(voices) < 2:
            hint = "⇄ CP: Pick a Reference Voice, add a 2nd voice, or click ✦ Generate in ⇄ CP"
            hw = min(grid_w - 12.0, 396.0)
            hy = grid_y0 + grid_h - 22.0
            sc.rounded_rect(grid_x + 6.0, hy, hw, 18.0, corner_radius=4.0, fill=C(15, 23, 42, 220), border_width=1.0, border_color=C.from_hex(0x475569))
            sc.text(grid_x + 12.0, hy + 3.5, self._trunc(hint, hw - 12.0, 8.6, mono=True), font_size=8.6, mono=True, color=C.from_hex(0x94A3B8))
            return

        # Draw external reference ghost notes (when comparing separate phrases)
        for gi, (g_lbl, g_notes) in enumerate(ghost_groups):
            v_col = _CP_VOICE_COLORS[(gi + 1) % len(_CP_VOICE_COLORS)]
            vr, vg, vb = (v_col >> 16) & 0xFF, (v_col >> 8) & 0xFF, v_col & 0xFF
            ref_fill = C(vr, vg, vb, 46)
            ref_bdr = C(vr, vg, vb, 150)
            ref_txt = C(241, 245, 249, 195)
            short_ref = g_lbl[:9]
            for rnt in g_notes:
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

        # In multi-voice `Self` mode (>= 3 voices), draw crisp voice-layer left edge stripes on notes (`V1..Vn`)
        if is_self_poly and len(voices) >= 3:
            for vi, (_vlbl, vnotes) in enumerate(voices):
                vc = _CP_VOICE_COLORS[vi % len(_CP_VOICE_COLORS)]
                for nt in vnotes:
                    np_p = int(nt.get("pitch", 60))
                    nrow = self.pr_top_pitch - np_p
                    if not (0 <= nrow < VISIBLE_PITCH_ROWS):
                        continue
                    nsb = float(Decimal(str(nt.get("start_beat", "0"))))
                    nx = grid_x + (nsb - self.pr_left_beat) * self.pr_px_per_beat
                    if nx < grid_x - 4.0 or nx > grid_x + grid_w:
                        continue
                    ny = grid_y0 + nrow * row_h + 2.0
                    nh = max(4.0, row_h - 4.0)
                    sc.rounded_rect(nx + 1.0, ny, 3.0, nh, corner_radius=1.0, fill=C.from_hex(vc))

        mrep = self._cached_cp_multi_report(voices, cache_sig=csig, lens=self.cp_lens, bpb=bpb)
        self._draw_cp_multi_on_grid(
            sc,
            C,
            mrep,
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
            pair_filter=self._cp_pair_filter,
        )

    # --- Track Roll Integration (All Visible Staves, `SPEC-097`) ---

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
        """Render live multi-voice (`2..6` staves) Counterpoint Overlay across ALL visible Track Roll staves (`SPEC-097`)."""
        if not self.cp_overlay_enabled or len(staves) < 2:
            return
        g = self.controller.graph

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

        # Collect active staff + up to 5 visible non-hidden sibling staves
        vis_indices = [active_idx] + [
            idx for idx, st in enumerate(staves)
            if idx != active_idx and st.staff_id not in self._tr_roll_hidden_staves
        ]
        voices_tr: list[tuple[str, list[dict[str, Any]]]] = []
        sig_parts: list[str] = []
        for idx in vis_indices[:6]:
            st_obj = staves[idx]
            nts, sg = _collect_staff_notes(st_obj)
            if nts:
                voices_tr.append((str(st_obj.label or st_obj.staff_id), nts))
                sig_parts.append(sg)
        if len(voices_tr) < 2:
            return
        mrep = self._cached_cp_multi_report(
            voices_tr,
            cache_sig="tr:" + "||".join(sig_parts),
            lens=self.cp_lens,
            bpb=bpb,
        )
        ref_lbl = f"vs {voices_tr[1][0]}" if len(voices_tr) == 2 else f"{len(voices_tr)} staves"
        self._draw_cp_multi_on_grid(
            sc,
            C,
            mrep,
            ref_label=ref_lbl,
            grid_x=grid_x,
            grid_y=grid_y,
            grid_w=grid_w,
            grid_h=grid_h,
            row_h=row_h,
            top_pitch=self._tr_roll_top_pitch,
            visible_rows=visible_rows,
            left_beat=self.tr_left_beat,
            px_per_beat=self.tr_px_per_beat,
            pair_filter=self._cp_pair_filter,
        )

    # --- Sleek `layer=10` Counterpoint Assistant Popover ---

    def _render_cp_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        C = self.gesso.Color
        phrase = self._active_phrase()
        self._sync_cp_from_phrase(phrase)
        mw, mh = 516.0, 466.0
        mx = max(16.0, (vw - mw) * 0.5)
        my = max(44.0, (vh - mh) * 0.44)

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
            ("auto", "Auto (All Voices / Siblings)"),
            ("self", "Self (All Voices in Phrase)"),
        ]
        for pn in self._phrases():
            if phrase is not None and pn.id == phrase.id:
                continue
            ref_opts.append((pn.id, _display_name(pn)[:32]))
        cur_ref = self.cp_ref_phrase_id if any(k == self.cp_ref_phrase_id for k, _ in ref_opts) else "auto"
        nb.dropdown("cp_ref_sel", "", ref_opts, value=cur_ref, rect=(mx + 92.0, y, mw - 106.0, 26.0), layer=10)
        y += 32.0

        mrep_cur: MultiVoiceCounterpointReport | None = None
        r_lbl_cur = ""
        if phrase is not None and phrase.payload.get("notes"):
            v_set, r_lbl_cur, csig_cur, _gg, _sp = self._resolve_pr_cp_voice_set(phrase)
            if len(v_set) >= 2:
                mrep_cur = self._cached_cp_multi_report(
                    v_set, cache_sig=csig_cur, lens=self.cp_lens, bpb=self._phrase_bpb(phrase)
                )

        # Pair Focus selector (`All Pairs` or individual `Vi–Vj` pair when >= 3 voices)
        pair_opts: list[tuple[str, str]] = [("all", f"All Pairs ({mrep_cur.pair_count})" if mrep_cur else "All Pairs")]
        if mrep_cur is not None and mrep_cur.voice_count >= 3:
            for pr in mrep_cur.pairs:
                star = " ★" if pr.is_outer else ""
                p58 = pr.report.parallel_fifth_count + pr.report.parallel_octave_count
                tag = f" ({p58} ‖5/8)" if p58 else f" ({pr.report.independence_pct:.0f}%)"
                pair_opts.append((pr.pair_key, f"{pr.short_label}: {pr.voice_a_label[:10]}↔{pr.voice_b_label[:10]}{star}{tag}"))
        cur_pf = self._cp_pair_filter if any(k == self._cp_pair_filter for k, _ in pair_opts) else "all"
        self._cp_pair_filter = cur_pf
        ov.text(mx + 14.0, y + 6.0, "Pair View:", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.dropdown("cp_pair_sel", "", pair_opts, value=cur_pf, rect=(mx + 92.0, y, mw - 106.0, 24.0), layer=10)
        y += 30.0

        box_h = 62.0 if (mrep_cur is not None and mrep_cur.voice_count >= 3) else 48.0
        ov.rounded_rect(
            mx + 14.0, y, mw - 28.0, box_h, corner_radius=6.0,
            fill=C.from_hex(0x0E182E), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        if mrep_cur is not None and phrase is not None:
            ov.text(
                mx + 22.0, y + 6.0,
                self._trunc(f"{_display_name(phrase)}  ·  {r_lbl_cur}", mw - 44.0, 9.8, bold=True),
                font_size=9.8, bold=True, color=C.from_hex(0xE2E8F0),
            )
            ov.text(
                mx + 22.0, y + 23.0,
                self._trunc(mrep_cur.summary, mw - 44.0, 9.2, mono=True),
                font_size=9.2, mono=True, bold=True,
                color=C.from_hex(0xE9D5FF if self.cp_lens == "dark" else 0x5EEAD4),
            )
            if mrep_cur.voice_count >= 3:
                per_pair = []
                for pr in mrep_cur.pairs[:6]:
                    p58 = pr.report.parallel_fifth_count + pr.report.parallel_octave_count
                    if p58:
                        per_pair.append(f"{pr.short_label}:{p58}‖")
                    elif pr.report.suspension_count:
                        per_pair.append(f"{pr.short_label}:{pr.report.suspension_count}su")
                    elif self.cp_lens == "dark" and pr.report.bite_count:
                        per_pair.append(f"{pr.short_label}:{pr.report.bite_count}◆")
                    else:
                        per_pair.append(f"{pr.short_label}:OK")
                ov.text(
                    mx + 22.0, y + 41.0,
                    self._trunc("  ".join(per_pair), mw - 44.0, 8.6, mono=True),
                    font_size=8.6, mono=True, color=C.from_hex(0x94A3B8),
                )
        elif phrase is not None and phrase.payload.get("notes"):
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
        y += box_h + 10.0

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
