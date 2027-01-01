"""GessoStudioApp selection, context-menu & studio frame-render lifecycle mixin (`WRK-107`)."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


class GessoAppLifecycleMixin:
    def _content_bounds(self, vw: float) -> tuple[float, float]:
        """Return `(left_x, width)` of the main editor workspace accounting for the collapsible DAG Outliner Rail."""
        if self.view_mode == "editor" and self.show_outliner:
            left_x = 12.0 + OUTLINER_W + 8.0
            return left_x, max(540.0, vw - left_x - 12.0)
        return 12.0, max(540.0, vw - 24.0)

    def _sync_shell_policy(self) -> None:
        pol = self._policy_for_view(self.view_mode)
        self.notebook.shell_policy = pol
        try:
            self.notebook.ctx.set_shell_policy(pol)
        except Exception:
            pass

    # --- Helpers & State Selection ---

    def _policy_for_view(self, mode: str) -> Any:
        is_canvas = mode == "canvas"
        return self.gesso.ShellPolicy(
            show_hud=False,
            show_minimap=is_canvas,
            camera_pan=is_canvas,
            camera_zoom=is_canvas,
            escape_exits=False,
            default_hotkeys=False,
            idle_fps=30 if (is_canvas or self.is_playing or self._play_loading or self.render_busy) else 0,
        )

    def _phrases(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="phrase"))

    def _scores(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="score"))

    def _voices(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="voice"))

    def _tracks(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="track"))

    def _mix_boards(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="mix_board"))

    def _active_score(self) -> Node | None:
        self._ensure_selections()
        focal = self._focal_node()
        if focal is not None and focal.kind == "score":
            return focal
        sid = self.selection_by_kind.get("score")
        if sid and sid in self.controller.graph:
            return self.controller.graph.get(sid)
        scs = self._scores()
        return scs[0] if scs else None

    def _score_key(self, score: Node | None) -> str:
        if score is not None:
            k = str(score.payload.get("key") or "").strip()
            if k:
                return k
        return self._get_key()

    def _score_time_sig(self, score: Node | None) -> str:
        if score is not None:
            ts = str(score.payload.get("time_sig") or "").strip()
            if ts:
                return ts
        return "4/4"

    def _score_total_beats(self, score: Node | None) -> float:
        if score is None:
            return 16.0
        bpb = beats_per_bar(self._score_time_sig(score))
        bars = max(1.0, float(Decimal(str(score.payload.get("length_bars", 4)))))
        g = self.controller.graph
        for st in score.payload.get("staves") or ():
            pid = str(st.get("phrase_id", ""))
            if pid in g and g.get(pid).kind == "phrase":
                bars = max(bars, float(Decimal(str(g.get(pid).payload.get("length_bars", 4)))))
        return max(bpb, round(bars * bpb, 4))

    def _effective_score_note_dur(self) -> float:
        base = max(0.25, float(self.score_note_dur))
        return round(base * (1.5 if self.score_note_dotted else 1.0), 4)

    def _set_sc_left_beat(self, val: float) -> None:
        sc_node = self._active_score()
        total_b = self._score_total_beats(sc_node)
        vis_b = max(1.0, self._sc_shared_measure_w / max(8.0, self.sc_px_per_beat))
        max_l = max(0.0, total_b - vis_b + 1.0)
        self.sc_left_beat = max(0.0, min(max_l, float(val)))

    def _sc_max_scroll_y(self) -> float:
        _sx, _sy, _sw, sh = self._sc_rect
        vis_h = max(80.0, sh - SC_HSCROLL_H)
        return max(0.0, self._sc_content_h - vis_h)

    def _set_sc_scroll_y(self, val: float) -> None:
        self.sc_scroll_y = max(0.0, min(self._sc_max_scroll_y(), float(val)))

    def _active_track(self) -> Node | None:
        self._ensure_selections()
        focal = self._focal_node()
        if focal is not None and focal.kind == "track":
            return focal
        tid = self.selection_by_kind.get("track")
        if tid and tid in self.controller.graph:
            return self.controller.graph.get(tid)
        ts = self._tracks()
        return ts[0] if ts else None

    def _active_mix_board(self) -> Node | None:
        self._ensure_selections()
        focal = self._focal_node()
        if focal is not None and focal.kind == "mix_board":
            return focal
        bid = self.selection_by_kind.get("mix_board")
        if bid and bid in self.controller.graph:
            return self.controller.graph.get(bid)
        master = self.controller.graph.get_tag_node("project.master")
        if master is not None and master.kind == "mix_board":
            return master
        bds = self._mix_boards()
        return bds[0] if bds else None

    def _resolve_decimal_param(self, node: Node, ref_key: str, fallback_key: str, default: float) -> float:
        g = self.controller.graph
        nid = node.payload.get(ref_key)
        if nid and str(nid) in g and g.get(str(nid)).kind == "decimal":
            return float(g.get(str(nid)).as_decimal())
        raw = node.payload.get(fallback_key)
        return float(raw) if raw is not None else float(default)

    def _channel_gain_db(self, node: Node) -> float:
        return self._resolve_decimal_param(node, "gain_node_id", "gain_db", 0.0)

    def _channel_pan(self, node: Node) -> float:
        return self._resolve_decimal_param(node, "pan_node_id", "pan", 0.0)

    def _channel_fx_modules(self, node: Node | None) -> list[dict[str, Any]]:
        if node is None:
            return []
        g = self.controller.graph
        fx_id = str(node.payload.get("fx_chain_node_id") or "")
        if fx_id and fx_id in g and g.get(fx_id).kind == "fx_chain":
            return list(g.get(fx_id).payload.get("modules") or ())
        return list(node.payload.get("fx") or ())

    def _hook_mixer_live_update(self, node_id: str, field: str, value: Any) -> None:
        """Push tactile `< 10 ms` fader/pan/mute/solo changes straight to Gestate `LiveAudioEngine`."""
        if self.audio is None or node_id not in self.controller.graph:
            return
        node = self.controller.graph.get(node_id)
        if node.kind == "mix_board" and field == "gain_db":
            self.audio.set_master_gain_db(float(value))
            return
        if node.kind == "mix_channel":
            ch_key = str(node.payload.get("channel_key") or node.id)
            if field == "gain_db":
                self.audio.set_channel_gain_db(ch_key, float(value))
            elif field == "pan":
                self.audio.set_channel_pan(ch_key, float(value))
            elif field in ("mute", "muted"):
                self.audio.set_channel_mute(ch_key, bool(value))
            elif field == "solo":
                self.audio.set_channel_solo(ch_key, bool(value))

    def _bpm_node(self) -> Node | None:
        return self.controller.graph.get_tag_node("project.bpm")

    def _key_node(self) -> Node | None:
        return self.controller.graph.get_tag_node("project.key")

    def _get_bpm(self) -> float:
        bn = self._bpm_node()
        if bn is not None and bn.kind == "decimal":
            return float(bn.as_decimal())
        return 120.0

    def _get_key(self) -> str:
        kn = self._key_node()
        if kn is not None and kn.kind == "text":
            return kn.as_text()
        return "C major"

    def _ensure_selections(self) -> None:
        g = self.controller.graph
        # Prune deleted IDs from Revolver chambers
        for k in list(self.selection_by_kind.keys()):
            nid = self.selection_by_kind[k]
            if nid not in g or g.get(nid).kind != k:
                del self.selection_by_kind[k]
        # Default chambers for core domain kinds
        for kind in ("phrase", "score", "voice", "track", "mix_board"):
            if kind not in self.selection_by_kind:
                nodes = g.nodes(kind=kind)
                if nodes:
                    self.selection_by_kind[kind] = nodes[0].id
        if not self.focal_node_id or self.focal_node_id not in g:
            self.focal_node_id = (
                self.selection_by_kind.get("phrase")
                or self.selection_by_kind.get("track")
                or self.selection_by_kind.get("voice")
                or self.selection_by_kind.get("mix_board")
                or (g.nodes()[0].id if g.nodes() else None)
            )
        self._ensure_seed_node()
        # Keep realization chamber anchored to active (phrase, voice, seed) unless user explicitly focused a take
        focal = g.get(self.focal_node_id) if (self.focal_node_id and self.focal_node_id in g) else None
        if focal is None or focal.kind != "realization":
            self._sync_render_anchor()

    def _active_phrase(self) -> Node | None:
        self._ensure_selections()
        if self.selected_phrase_id and self.selected_phrase_id in self.controller.graph:
            return self.controller.graph.get(self.selected_phrase_id)
        return None

    def _active_voice(self) -> Node | None:
        self._ensure_selections()
        if self.selected_voice_id and self.selected_voice_id in self.controller.graph:
            return self.controller.graph.get(self.selected_voice_id)
        return None

    def _realizations_for_phrase(self, phrase_id: str) -> list[Node]:
        out: list[Node] = []
        for n in self.controller.graph.nodes(kind="realization"):
            if n.origin is not None and hasattr(n.origin, "inputs"):
                if phrase_id in n.origin.inputs.get("phrase", ()):
                    out.append(n)
        return out

    def _phrase_lyrics(self, phrase: Node) -> str:
        lnid = phrase.payload.get("lyrics_node_id")
        if lnid and str(lnid) in self.controller.graph:
            return self.controller.graph.get(str(lnid)).as_text()
        return str(phrase.payload.get("lyrics_text", ""))

    # --- Universal Right-Click NodeContextMenu (`SPEC-015` §4.2) ---

    def _build_context_menu_items(self, node: Node) -> list[tuple[str, str, int]]:
        """Build kind-aware `(label, canonical_command, accent_hex)` rows for any DAG node."""
        nid = node.id
        items: list[tuple[str, str, int]] = []
        if node.kind == "decimal":
            items.extend(self._midi_learn_context_items_for_decimal(node))
            val = node.as_decimal()
            unit = str(node.payload.get("unit", "")).lower()
            is_bpm = unit == "bpm" or "project.bpm" in self.controller.graph.tags_for_node(nid)
            if not is_bpm or Decimal("30") <= val * Decimal("0.5") <= Decimal("260"):
                items.append((
                    "× 0.5 (Derive & Replace)",
                    format_command("decimal.derive", nid, op="scale", factor="0.5", replace_id=nid),
                    0xF59E0B,
                ))
            if not is_bpm or Decimal("30") <= val * Decimal("2") <= Decimal("260"):
                items.append((
                    "× 2 (Derive & Replace)",
                    format_command("decimal.derive", nid, op="scale", factor="2", replace_id=nid),
                    0xF59E0B,
                ))
            if not is_bpm or Decimal("30") <= val + Decimal("10") <= Decimal("260"):
                items.append((
                    "+ 10 (Derive & Replace)",
                    format_command("decimal.derive", nid, op="offset", delta="10", replace_id=nid),
                    0x38BDF8,
                ))
            if not is_bpm or Decimal("30") <= val - Decimal("10") <= Decimal("260"):
                items.append((
                    "- 10 (Derive & Replace)",
                    format_command("decimal.derive", nid, op="offset", delta="-10", replace_id=nid),
                    0x38BDF8,
                ))
            if node.is_derived:
                items.append(("Thaw Editable Copy", format_command("node.thaw", nid, rebind_tags=True), 0x22C55E))
                items.append(("↻ Recompute", format_command("node.recompute", nid, **{"async": True}), 0x0EA5E9))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            items.append((f"× Delete Node (+{len(deps)} deps)" if deps else "× Delete Node", format_command("node.delete", nid, cascade=bool(deps) or None), 0xEF4444))
        elif node.kind == "phrase":
            items.append(("♪ Open Editor", format_command("view.focus", nid, open_editor=True), 0x38BDF8))
            items.append(("→ Continue New Phrase", format_command("phrase.continue", nid, open=True), 0x0EA5E9))
            items.append((
                "Transpose -12 (Octave ↓)",
                format_command("phrase.transpose", nid, semitones=-12),
                0xA855F7,
            ))
            items.append((
                "Transpose +12 (Octave ↑)",
                format_command("phrase.transpose", nid, semitones=12),
                0xA855F7,
            ))
            items.append((
                "⇄ Re-Key (Scale / Mode)…",
                f"phrase.rekey:modal {nid}",
                0x6366F1,
            ))
            items.append((
                "Arpeggiate (Up 1/16)",
                format_command("phrase.arpeggiate", nid, pattern="up", rate=0.25),
                0x0EA5E9,
            ))
            items.append((
                "Harmonize (+3rd Layer)",
                format_command("phrase.harmonize", nid, degree=3, include_source=True),
                0x22C55E,
            ))
            items.append(("≡ Split Voices", format_command("phrase.split_voices", nid), 0x6366F1))
            items.append(("⇄ Counterpoint (Contrary)", format_command("phrase.counterpoint", nid), 0x0D9488))
            items.append(("Repeat ×2", format_command("phrase.repeat", nid, times=2), 0x6366F1))
            items.append(("Detect Key → #key", format_command("key.detect", nid, bind=True), 0x818CF8))
            items.extend(self._build_phrase_track_context_items(node))
            items.append(("⬇ Export MIDI (.mid)", format_command("export.midi", nid), 0x16A34A))
            if node.is_derived:
                items.append(("Thaw Editable Copy", format_command("node.thaw", nid), 0xF59E0B))
                items.append(("↻ Recompute", format_command("node.recompute", nid, **{"async": True}), 0x0EA5E9))
            if node.is_thawed:
                items.append(("Detach Origin", format_command("node.detach", nid), 0x818CF8))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            items.append((f"× Delete Phrase (+{len(deps)} deps)" if deps else "× Delete Phrase", format_command("node.delete", nid, cascade=bool(deps) or None), 0xEF4444))
        elif node.kind == "score":
            items.append(("♬ Open Partituuri", format_command("view.focus", nid, open_editor=True), 0x38BDF8))
            items.append(("✦ Render → Track", format_command("score.to_track", nid, seed=self.seed_value, **{"async": True}), 0xA855F7))
            items.append(("⬇ Export MIDI (.mid)", format_command("export.midi", nid), 0x16A34A))
            items.append(("⬇ Export MusicXML", format_command("export.musicxml", nid), 0x0284C7))
            items.append(("⬇ Export Sheet PDF", format_command("export.pdf", nid), 0x7C3AED))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            if deps:
                items.append((f"× Delete Score (+{len(deps)} deps)", format_command("node.delete", nid, cascade=True), 0xEF4444))
            else:
                items.append(("× Delete Score", format_command("node.delete", nid), 0xEF4444))
        elif node.kind == "realization":
            items.extend(self._build_track_clip_context_items(node))
            items.append(("◉ Open Take Inspector", format_command("view.focus", nid, open_editor=True), 0x38BDF8))
            items.append(("◈ Slice to Sampler", format_command("sampler.from_take", nid), 0x06B6D4))
            items.append(("♪ Audio → Phrase (MIDI)", format_command("audio.to_phrase", nid, open=True), 0xA855F7))
            if node.is_derived and hasattr(node.origin, "inputs") and "voice" in node.origin.inputs:
                cur_vid = str((node.origin.inputs.get("voice") or ("",))[0])
                other_vs = [vn for vn in self._voices() if vn.id != cur_vid][:4]
                for vn in other_vs:
                    items.append((
                        f"♪ Voice → {_display_name(vn)[:18]}",
                        format_command("take.set_voice", nid, vn.id, **{"async": True}),
                        0x10B981,
                    ))
            if node.is_derived:
                items.append(("↻ Recompute", format_command("node.recompute", nid, **{"async": True}), 0x0EA5E9))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            if deps:
                items.append((f"× Delete Take (+{len(deps)} deps)", format_command("node.delete", nid, cascade=True), 0xEF4444))
            else:
                items.append(("× Delete Take", format_command("node.delete", nid), 0xEF4444))
        else:
            if node.kind == "track":
                items.extend(self._build_track_empty_context_items(node))
                items.append(("⬇ Export MIDI (.mid)", format_command("export.midi", nid), 0x16A34A))
                items.append(("⬇ Export MusicXML", format_command("export.musicxml", nid), 0x0284C7))
                items.append(("⬇ Export Sheet PDF", format_command("export.pdf", nid), 0x7C3AED))
            if node.is_derived:
                items.append(("Thaw Editable Copy", format_command("node.thaw", nid, rebind_tags=True), 0xF59E0B))
                items.append(("↻ Recompute", format_command("node.recompute", nid, **{"async": True}), 0x0EA5E9))
            if node.is_thawed:
                items.append(("Detach Origin", format_command("node.detach", nid), 0x818CF8))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            items.append((f"× Delete Node (+{len(deps)} deps)" if deps else "× Delete Node", format_command("node.delete", nid, cascade=bool(deps) or None), 0xEF4444))
        ins_at = (
            max(0, len(items) - 2)
            if node.kind == "decimal"
            else (1 if (items and "Open " in items[0][0]) else 0)
        )
        items.insert(ins_at, ("✦ Duplicate as New", format_command("node.duplicate", nid), 0x10B981))
        # Direct 1-click Splice shortcut when right-clicking a derived child whose same-kind parent has external refs (`SPEC-106`)
        splice_parent = self._spliceable_parent_for_child(node)
        if splice_parent is not None:
            p_id, ext_cnt = splice_parent
            p_lbl = _display_name(self.controller.graph.get(p_id))
            p_short = (p_lbl[:14] + "…") if len(p_lbl) > 15 else p_lbl
            items.insert(
                ins_at + 1,
                (f"↳ Splice Into {p_short} ({ext_cnt})", format_command("node.splice", p_id, nid), 0x06B6D4),
            )
        return items

    def _spliceable_parent_for_child(self, node: Node) -> tuple[str, int] | None:
        """Return `(parent_id, external_ref_count)` if `node` is a derived child that can splice into a same-kind parent's refs (`SPEC-106`)."""
        if not node.is_derived or node.origin is None or not hasattr(node.origin, "inputs"):
            return None
        g = self.controller.graph
        up_of_child = set(g.upstream(node.id, recursive=True, include_structural=True))
        for ids in (node.origin.inputs or {}).values():
            for pid in ids:
                if pid not in g or pid == node.id:
                    continue
                pnode = g.get(pid)
                if pnode.kind != node.kind:
                    continue
                down_of_p = set(g.downstream(pid, recursive=True))
                exclude_ids = {node.id} | (down_of_p & up_of_child)
                ext_nodes = [
                    d for d in g.downstream(pid, recursive=False) if d not in exclude_ids
                ]
                ext_tags = [t for t, tgt in g._tags.items() if tgt == pid]
                ext_cnt = len(ext_nodes) + len(ext_tags)
                if ext_cnt >= 1:
                    return pid, ext_cnt
        return None

    def _replaceable_named_nodes(self, node: Node) -> list[tuple[str, str]]:
        """Return cycle-safe `(node_id, display_name)` candidates: chained same-kind descendants (`↳ `) first, then siblings (`SPEC-106`)."""
        g = self.controller.graph
        chained: list[tuple[str, str]] = []
        siblings: list[tuple[str, str]] = []
        for cand in g.nodes(kind=node.kind):
            if cand.id == node.id:
                continue
            lbl = _display_name(cand)
            if node.id in g.upstream(cand.id, recursive=True, include_structural=True):
                short = (lbl[:16] + "…") if len(lbl) > 17 else lbl
                chained.append((cand.id, f"↳ {short}"))
            elif cand.name:
                short = (lbl[:18] + "…") if len(lbl) > 19 else lbl
                siblings.append((cand.id, short))
        return chained + siblings

    def _logical_viewport(self, ctx: Any | None = None) -> tuple[float, float]:
        """Return viewport size in logical screen pixels (matching `ScreenCanvas`, `Widget.rect`, and `HitRegion`)."""
        c = ctx if ctx is not None else self.notebook.ctx
        if hasattr(c, "logical_viewport"):
            lv = c.logical_viewport
            return float(lv[0]), float(lv[1])
        s = max(0.5, float(getattr(c, "ui_scale", 1.0)))
        return float(c.viewport[0]) / s, float(c.viewport[1]) / s

    def open_context_menu(self, node_id: str, screen_x: float, screen_y: float) -> None:
        if node_id not in self.controller.graph:
            return
        node = self.controller.graph.get(node_id)
        items = self._build_context_menu_items(node)
        replace_opts = self._replaceable_named_nodes(node)
        self._ctx_rename_val = node.name
        self._ctx_replace_target = replace_opts[0][0] if replace_opts else ""
        actions_y = 118.0 if replace_opts else 86.0
        vw, vh = self._logical_viewport()
        mw = 326.0
        vis_items = (items[:17] + [items[-1]]) if len(items) > 18 else items[:18]
        row_step = 26.0 if len(vis_items) > 15 else (28.0 if len(vis_items) > 12 else 32.0)
        mh = actions_y + len(vis_items) * row_step + 8.0
        mx = max(8.0, min(screen_x, vw - mw - 8.0))
        my = max(44.0, min(screen_y, vh - mh - 42.0))
        self._context_menu = {
            "node_id": node_id,
            "items": vis_items,
            "replace_opts": replace_opts,
            "actions_y": actions_y,
            "row_step": row_step,
            "rect": (mx, my, mw, mh),
        }

    def close_context_menu(self) -> None:
        self._context_menu = None


    # --- Event Wiring (100% CommandBus-Driven) ---

    def _wire_notebook_handlers(self) -> None:
        nb = self.notebook
        self._wire_editor_handlers(nb)
        self._wire_sampler_handlers(nb)
        self._wire_mix_handlers(nb)
        self._wire_input_handlers(nb)
        self._wire_projects_modal_handlers(nb)
        self._wire_cartridge_browser_handlers(nb)
        self._wire_zen_handlers(nb)
        self._wire_live_io_handlers(nb)
        self._wire_variation_handlers(nb)
        self._wire_track_compose_handlers(nb)

    # --- Layout & Text Metrics Helpers (Gesso SPEC-021 native modal layers & text metrics) ---

    def _help_card_rect(self, vw: float) -> tuple[float, float, float, float]:
        hw, hh = 416.0, 296.0
        return (max(12.0, vw - hw - 12.0), 50.0, hw, hh)

    def _trunc(
        self,
        text: str,
        max_width: float,
        font_size: float = 11.0,
        *,
        mono: bool = False,
        bold: bool = False,
    ) -> str:
        return str(self.gesso.truncate_text(text, max_width, font_size, mono=mono, bold=bold))

    # --- Rendering (Topbar + Canvas Home / Focused Editor + Command Bar + NodeContextMenu) ---

    def _render_studio(self, ctx: Any) -> Any:
        with self.controller._lock:
            return self._render_studio_unlocked(ctx)

    def _render_studio_unlocked(self, ctx: Any) -> Any:
        self._ensure_selections()
        pol = self._policy_for_view(self.view_mode)
        if int(pol.idle_fps) != self._last_policy_idle:
            self._last_policy_idle = int(pol.idle_fps)
            self.notebook.shell_policy = pol
            try:
                ctx.set_shell_policy(pol)
            except Exception:
                pass
        vw, vh = self._logical_viewport(ctx)
        nb = self.notebook
        nb.clear_widgets()
        sc = ctx.screen
        C = self.gesso.Color
        if self.render_busy:
            ctx.patch_overlay("live_render", self._build_render_overlay(), z_layer=5)
        else:
            ctx.patch_overlay("live_render", [], z_layer=5)

        # 1. Persistent Topbar
        sc.rounded_rect(
            6, 4, vw - 12, 42, corner_radius=8,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1F2937),
        )
        sc.text(16, 15, "SUPER STUDIO", font_size=13.5, bold=True, color=C.from_hex(0x38BDF8))
        status_col = 0x38BDF8 if self.status_message == "Synced" else (0xF87171 if self.status_message == "Error" else 0x94A3B8)
        sc.text(130, 17, self._trunc(self.status_message, 48.0, 10.0, mono=True), font_size=10.0, mono=True, color=C.from_hex(status_col))

        dag_btn_rect = (182.0, 11.0, 58.0, 28.0)
        nb.button(
            "btn_toggle_outliner",
            "☰ DAG",
            accent=C.from_hex(0x0284C7 if self.show_outliner else 0x475569),
            rect=dag_btn_rect,
        )

        focal = self._focal_node()
        ed_kind_lbl = {
            "phrase": "♪ Phrase",
            "score": "♬ Score",
            "voice": "◈ Voice",
            "realization": "◉ Take",
            "decimal": "ƒ Value",
            "text": "¶ Text",
            "track": "▤ Track",
            "mix_board": "⊞ Mixer",
        }.get(focal.kind if focal else "", "♪ Editor")
        mode_rect = (246.0, 9.0, 148.0, 32.0)
        nb.segmented_tabs(
            "mode_tabs",
            [("editor", ed_kind_lbl), ("canvas", "☍ Graph")],
            value="canvas" if self.view_mode == "canvas" else "editor",
            rect=mode_rect,
        )

        # #bpm chip (right-clickable -> NodeContextMenu! Shows ƒ badge if derived!)
        bpm_node = self._bpm_node()
        bpm_derived = bpm_node is not None and bpm_node.is_derived
        bpm_box = (398.0, 9.0, 126.0, 32.0)
        sc.rounded_rect(
            *bpm_box, corner_radius=5,
            fill=C.from_hex(0x1E1B12 if bpm_derived else 0x0F172A),
            border_width=1.1,
            border_color=C.from_hex(0xF59E0B if bpm_derived else 0x334155),
        )
        sc.text(
            406, 18,
            "ƒ#bpm" if bpm_derived else "#bpm",
            font_size=10.5, mono=True, bold=bpm_derived,
            color=C.from_hex(0xFBBF24 if bpm_derived else 0x94A3B8),
        )
        bpm_input_rect = (456.0, 11.0, 62.0, 28.0)
        nb.text_input(
            "bpm_input",
            "",
            value=f"{self._get_bpm():.0f}",
            placeholder="120",
            rect=bpm_input_rect,
        )
        if bpm_node is not None:
            sc.hit_region(f"node:{bpm_node.id}", *bpm_box, capture_drag=False, cursor="pointer")

        # #key chip: split Root (`top_key_sel`) + Mode (`top_mode_sel`) selector (`WRK-085`)
        self._render_topbar_key_controls(ctx, C)

        play_rect = (676.0, 11.0, 86.0, 28.0)
        play_idle_lbl = "▶ Play"
        if not self._play_loading and not self.is_playing and self._phrase_view_start_active():
            vis_p = self._active_phrase()
            vis_b = self._phrase_visible_start_beat(vis_p)
            if vis_b > 1e-4:
                vis_bar = int(round(vis_b / max(0.25, self._phrase_bpb(vis_p)))) + 1
                play_idle_lbl = f"▶ B{vis_bar}"
        nb.button(
            "btn_play",
            "⏳ Loading" if self._play_loading else ("■ Stop" if self.is_playing else play_idle_lbl),
            accent=C.from_hex(0xF59E0B if self._play_loading else (0xEF4444 if self.is_playing else 0x22C55E)),
            rect=play_rect,
        )

        # Built-in YouTube 1080p + 48kHz Audio Recorder button (`SPEC-038` / `F9`)
        if self.recorder.is_recording:
            el_s = int(self.recorder.elapsed_sec)
            rec_lbl = f"■ {el_s // 60:02d}:{el_s % 60:02d}"
            rec_acc = 0xEF4444
        elif self.recorder.is_exporting:
            rec_lbl = f"⏳ {int(round(self.recorder.export_progress * 100)):d}%"
            rec_acc = 0xD97706
        else:
            rec_lbl = "● Rec"
            rec_acc = 0x991B1B
        nb.button("btn_rec_video", rec_lbl, accent=C.from_hex(rec_acc), rect=(768.0, 11.0, 74.0, 28.0))

        # Project Switcher (`◫ Proj`), 1-Click Export (`⬇ Export`), and Song Notes (`¶`) (`WRK-051`)
        # Keep `?` (`vw-210`), `↶ Undo` (`vw-176`), and `↷ Redo` (`vw-92`) at their exact canonical coordinates.
        right_edge = vw - 216.0
        avail_mid = max(96.0, right_edge - 892.0)
        if avail_mid < 140.0:
            proj_w, proj_lbl = 38.0, "◫"
            exp_w, exp_lbl = 38.0, "⬇"
        elif avail_mid < 200.0:
            proj_w, proj_lbl = 58.0, "◫ Proj"
            exp_w, exp_lbl = 56.0, "⬇ Exp"
        else:
            proj_w, proj_lbl = 68.0, "◫ Proj"
            exp_w, exp_lbl = 72.0, "⬇ Export"
        nb.button(
            "btn_open_projects",
            proj_lbl,
            accent=C.from_hex(0x0284C7 if self.show_projects_modal else 0x334155),
            rect=(892.0, 11.0, proj_w, 28.0),
        )
        nb.button(
            "btn_open_export",
            exp_lbl,
            accent=C.from_hex(0x16A34A if self.show_export_modal else 0x1E3A5F),
            rect=(892.0 + proj_w + 4.0, 11.0, exp_w, 28.0),
        )

        song_title_val = self._get_song_title()
        song_notes_val = self._get_song_notes()
        has_song_meta = bool(song_title_val or song_notes_val)
        song_x = 892.0 + proj_w + 4.0 + exp_w + 4.0
        song_w = max(24.0, min(156.0, right_edge - song_x))
        song_lbl = (
            "¶"
            if song_w < 54.0
            else self._trunc(f"¶ {song_title_val}" if song_title_val else "¶ Notes", song_w - 12.0, 10.0)
        )
        song_acc = 0x0284C7 if self.show_song_info else (0x1E3A5F if has_song_meta else 0x334155)
        nb.button("btn_toggle_song_info", song_lbl, accent=C.from_hex(song_acc), rect=(song_x, 11.0, song_w, 28.0))

        help_rect = (vw - 210.0, 11.0, 28.0, 28.0)
        undo_rect = (vw - 176.0, 11.0, 78.0, 28.0)
        redo_rect = (vw - 92.0, 11.0, 78.0, 28.0)
        nb.button("btn_toggle_help", "?", accent=C.from_hex(0x0284C7 if self.show_help else 0x334155), rect=help_rect)
        nb.button("btn_undo", "↶ Undo", accent=C.from_hex(0x64748B), rect=undo_rect)
        nb.button("btn_redo", "↷ Redo", accent=C.from_hex(0x64748B), rect=redo_rect)

        ws = None
        if self.view_mode == "canvas":
            ws = self._render_canvas_home(ctx, vw, vh)
        elif self.view_mode == "lab":
            ctx.patch_overlay("canvas_selection", [], space="world")
            self._render_phrase_lab(ctx, vw, vh)
        else:
            ctx.patch_overlay("canvas_selection", [], space="world")
            self._render_focused_editor(ctx, vw, vh)

        # 2. Persistent Bottom Command Bar + Optional Transcript Drawer (`SPEC-015` §4.3)
        self._render_command_bar(ctx, vw, vh)

        # 3 & 4. Floating Modal Popovers via Gesso native `z_layer=10` / `layer=10` (`SPEC-021`)
        if self._context_menu is not None:
            self._render_context_menu(ctx, vw, vh)
        elif self.show_voice_designer:
            self._render_voice_designer_modal(ctx, vw, vh)
        elif self.show_compose:
            self._render_compose_modal(ctx, vw, vh)
        elif self.show_projects_modal:
            self._render_projects_modal(ctx, vw, vh)
        elif self.show_cartridge_browser or self.show_inst_modal:
            self._render_cartridge_or_inst_modal(ctx, vw, vh)
        elif self.show_export_modal:
            self._render_export_modal(ctx, vw, vh)
        elif self.show_midi_modal:
            self._render_midi_modal(ctx, vw, vh)
        elif self.show_mic_modal:
            self._render_mic_modal(ctx, vw, vh)
        elif self.show_song_info:
            self._render_song_info_modal(ctx, vw, vh)
        elif self.show_song_form:
            self._render_song_form_modal(ctx, vw, vh)
        elif getattr(self, "show_rekey_modal", False):
            self._render_rekey_modal(ctx, vw, vh)
        elif self.show_help:
            self._render_help_card(ctx, vw, vh)
        elif self.show_cp_modal:
            self._render_cp_modal(ctx, vw, vh)
        elif getattr(self, "show_compass_modal", False):
            self._render_compass_modal(ctx, vw, vh)
        else:
            ctx.patch_overlay("modal_popover", [], z_layer=10)

        # While video recording is active, track cursor hover across panels & cache widget centers (`BUG-048`)
        if self.recorder.is_recording:
            for hr in sc.hit_regions:
                hr.hover_events = True
            if self.view_mode != "canvas":
                sc.hit_region(
                    "rec_cursor_bg",
                    0.0,
                    0.0,
                    vw,
                    vh,
                    capture_drag=False,
                    hover_events=True,
                    cursor="default",
                    layer=-100,
                )
            centers: dict[str, tuple[float, float]] = {}
            for w in getattr(nb, "_widgets", ()):
                r = getattr(w, "rect", None)
                if r is not None and len(r) == 4:
                    centers[str(w.id)] = (float(r[0]) + float(r[2]) * 0.5, float(r[1]) + float(r[3]) * 0.5)
            self._rec_widget_centers = centers

        if self._lineage_relayout_pending:
            nb.preserve_geometry = False
            self._lineage_relayout_pending = False
        else:
            nb.preserve_geometry = True

        return ws

    # --- Live Desktop Launch ---

    def run(self) -> int:
        """Open the native Wayland/X11 Gesso studio window with live Gestate audio output."""
        if self.audio is not None and self.audio.backend == "headless":
            self.audio.start_output()
        self._meter_thread = threading.Thread(
            target=self._meter_push_loop, name="super-studio-meter-30hz", daemon=True
        )
        self._meter_thread.start()
        try:
            return int(self.notebook.show())
        finally:
            self.close()


