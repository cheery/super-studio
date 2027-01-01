"""Modals, context help, command bar, context menu, revolver bar, outliner rail, and lineage canvas."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


from .chrome_modals import GessoChromeModalsMixin


class GessoChromeMixin(GessoChromeModalsMixin):
    def _render_context_menu(self, ctx: Any, vw: float, vh: float) -> None:
        menu = self._context_menu
        if not menu:
            ctx.patch_overlay("modal_popover", [], z_layer=10)
            return
        nid = str(menu["node_id"])
        if nid not in self.controller.graph:
            self._context_menu = None
            ctx.patch_overlay("modal_popover", [], z_layer=10)
            return
        node = self.controller.graph.get(nid)
        items: list[tuple[str, str, int]] = menu["items"]
        mx, my, mw, mh = menu["rect"]
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color

        # Modal layer=10 backdrop automatically occludes all lower-layer widgets & hit regions (`SPEC-021`)
        sc.hit_region("ctx_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)

        # Menu container painted in z_layer=10 overlay cleanly above all base widgets
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=8,
            fill=C(11, 17, 32, 250), border_width=1.4, border_color=C.from_hex(0x38BDF8),
        )
        # Provenance header
        status_tag = (
            "STALE"
            if self.controller.graph.is_stale(nid)
            else ("DERIVED" if node.is_derived else ("THAWED" if node.is_thawed else "MUTABLE"))
        )
        status_col = (
            0xEF4444
            if status_tag == "STALE"
            else (0xF59E0B if status_tag == "DERIVED" else (0x818CF8 if status_tag == "THAWED" else 0x22C55E))
        )
        ov.text(
            mx + 12, my + 8,
            self._trunc(_display_name(node), mw - 96.0, 12.0, bold=True),
            font_size=12.0, bold=True, color=C.from_hex(0xF8FAFC),
        )
        ov.rounded_rect(mx + mw - 76, my + 7, 66, 18, corner_radius=4, fill=C.from_hex(status_col))
        ov.text(mx + mw - 70, my + 10, status_tag, font_size=9.5, mono=True, bold=True, color=C.from_hex(0x0B1020))

        tags = self.controller.graph.tags_for_node(nid)
        tag_str = f" · #{', #'.join(tags)}" if tags else ""
        ov.text(
            mx + 12, my + 28,
            self._trunc(f"{node.kind} · {nid}{tag_str}", mw - 24.0, 10.0, mono=True),
            font_size=10.0, mono=True, color=C.from_hex(0x94A3B8),
        )
        ov.rounded_rect(mx + 8, my + 44, mw - 16, 1.0, fill=C.from_hex(0x1E293B))

        # Inline Name input + Save button (name/share or rename any node in place!)
        nb.text_input(
            "ctx_rename_input",
            "",
            value=self._ctx_rename_val,
            placeholder="Name to share...",
            rect=(mx + 8.0, my + 50.0, mw - 80.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_ctx_rename_save",
            "Save",
            accent=C.from_hex(0x0284C7),
            rect=(mx + mw - 66.0, my + 50.0, 58.0, 26.0),
            layer=10,
        )

        # Optional "Replace with Named" dropdown + apply button (same-kind cycle-safe named nodes)
        replace_opts: list[tuple[str, str]] = menu.get("replace_opts") or []
        if replace_opts:
            if not self._ctx_replace_target or not any(k == self._ctx_replace_target for k, _ in replace_opts):
                self._ctx_replace_target = replace_opts[0][0]
            nb.dropdown(
                "ctx_replace_sel",
                "Use",
                replace_opts,
                value=self._ctx_replace_target,
                rect=(mx + 8.0, my + 82.0, mw - 86.0, 26.0),
                layer=10,
            )
            nb.button(
                "btn_ctx_replace_apply",
                "⇄ Use",
                accent=C.from_hex(0x38BDF8),
                rect=(mx + mw - 72.0, my + 82.0, 64.0, 26.0),
                layer=10,
            )

        actions_y = float(menu.get("actions_y", 86.0))
        ov.rounded_rect(mx + 8, my + actions_y - 4.0, mw - 16, 1.0, fill=C.from_hex(0x1E293B))

        iy = my + actions_y
        row_step = float(menu.get("row_step", 32.0))
        btn_h = 22.0 if row_step <= 26.0 else (24.0 if row_step < 30.0 else 27.0)
        for idx, (label, cmd_line, accent_hex) in enumerate(items[:18]):
            verb_hint = cmd_line.split(" ")[0].split(":")[0]
            btn_text = f"{label}   [{verb_hint}]"
            nb.button(
                f"ctx_item_{idx}",
                btn_text,
                accent=C.from_hex(accent_hex),
                rect=(mx + 8.0, iy, mw - 16.0, btn_h),
                layer=10,
            )
            iy += row_step
        ctx.patch_overlay("modal_popover", ov, z_layer=10)

    # --- Revolver Chamber Strip + Provenance Lineage Bar (`SPEC-016`) ---

    def _render_revolver_bar(self, ctx: Any, vw: float, focal: Node | None) -> None:
        if self.zen_mode:
            self._render_zen_header_bar(ctx, vw, focal)
            return
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph

        sc.rounded_rect(
            12, 50, vw - 24, 30, corner_radius=6,
            fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        back_rect = (16.0, 52.0, 82.0, 26.0)
        nb.button("btn_back_canvas", "☍ Lineage", accent=C.from_hex(0x334155), rect=back_rect)

        cx = 104.0
        # Revolver chambers: 5 orthogonal core primitives (`SPEC-063` retires `score` from primary Revolver; legacy scores remain readable!)
        chambers: list[tuple[str, str]] = [
            ("phrase", "♪ Phrase"),
            ("voice", "◈ Voice"),
            ("realization", "◉ Take"),
            ("track", "▤ Track"),
            ("mix_board", "⊞ Mixer"),
        ]
        focal_kind = focal.kind if focal is not None else ""
        empty_lbls = {
            "phrase": "+ Phrase",
            "voice": "+ Voice",
            "realization": "+ Take",
            "track": "+ Track",
            "mix_board": "+ Mixer",
        }
        has_pv = bool(g.nodes(kind="phrase")) and bool(g.nodes(kind="voice"))
        for kind, lbl in chambers:
            has_any = bool(g.nodes(kind=kind))
            is_active = focal_kind == kind
            cw = 88.0 if kind in ("phrase", "voice") else 76.0
            can_create_now = (not has_any) and (kind != "realization" or has_pv)
            shown_lbl = lbl if has_any else empty_lbls.get(kind, lbl)
            if is_active:
                fill_hex, bdr_hex, txt_hex = 0x0284C7, 0x38BDF8, 0xF8FAFC
            elif has_any:
                fill_hex, bdr_hex, txt_hex = 0x111827, 0x334155, 0xCBD5E1
            elif can_create_now:
                fill_hex, bdr_hex, txt_hex = 0x0D2329, 0x14B8A6, 0x5EEAD4
            else:
                fill_hex, bdr_hex, txt_hex = 0x0A101D, 0x1E293B, 0x64748B
            sc.rounded_rect(
                cx, 53, cw, 24, corner_radius=5,
                fill=C.from_hex(fill_hex), border_width=1.2 if (is_active or can_create_now) else 1.0, border_color=C.from_hex(bdr_hex),
            )
            sc.text(cx + 8, 59, shown_lbl, font_size=10.5, mono=True, bold=(is_active or can_create_now), color=C.from_hex(txt_hex))
            sc.hit_region(f"revolver:{kind}", cx, 53, cw, 24, capture_drag=False, cursor="pointer")
            cx += cw + 5.0

        # Divider between Revolver cylinder and Focal Node Provenance Lineage
        sc.rounded_rect(cx + 2, 54, 1.5, 22, fill=C.from_hex(0x334155))
        cx += 10.0

        if focal is None:
            sc.text(cx, 59, "No focal node", font_size=10.5, mono=True, color=C.from_hex(0x64748B))
            return

        up_ids = list(g.upstream(focal.id, recursive=False, include_structural=True))
        down_ids = list(g.downstream(focal.id, recursive=False))

        chip_right_lim = (self._render_pill_rect(vw)[0] - 8.0) if self.render_busy else (vw - 90.0)

        def _draw_chip(nid: str, *, active: bool = False) -> None:
            nonlocal cx
            if nid not in g or cx > chip_right_lim - 94.0:
                return
            node = g.get(nid)
            q_st = self.render_node_status(nid)
            q_pre = "◌ " if q_st == "rendering" else ("↻ " if q_st == "queued" else ("ƒ " if node.is_derived else ""))
            raw_lbl = f"{q_pre}{_display_name(node)}"
            lbl = (raw_lbl[:17] + "…") if len(raw_lbl) > 18 else raw_lbl
            cw = max(68.0, min(168.0, len(lbl) * 6.8 + 18.0))
            if cx + cw > chip_right_lim:
                return
            if q_st == "rendering":
                fill_hex, bdr_hex = 0x2E1065, 0xC084FC
            elif q_st == "queued":
                fill_hex, bdr_hex = 0x172554, 0x38BDF8
            else:
                fill_hex = 0x1E3A5F if active else (0x1F1A12 if node.is_derived else 0x111827)
                bdr_hex = 0x38BDF8 if active else (0xF59E0B if node.is_derived else 0x334155)
            sc.rounded_rect(
                cx, 53, cw, 24, corner_radius=5,
                fill=C.from_hex(fill_hex), border_width=1.4 if (active or q_st) else 1.0, border_color=C.from_hex(bdr_hex),
            )
            sc.text(
                cx + 7, 59, lbl,
                font_size=10.0, mono=True, bold=(active or bool(q_st)),
                color=C.from_hex(0xE9D5FF if q_st == "rendering" else (0xBAE6FD if q_st == "queued" else (0xF8FAFC if active else 0xCBD5E1))),
            )
            sc.hit_region(f"crumb:{nid}", cx, 53, cw, 24, capture_drag=False, cursor="pointer")
            cx += cw + 5.0

        for uid in up_ids[:1]:
            _draw_chip(uid)
            if cx + 16.0 < vw - 24.0:
                sc.text(cx - 1, 59, "→", font_size=10.5, color=C.from_hex(0x64748B))
                cx += 13.0

        _draw_chip(focal.id, active=True)

        if down_ids and cx + 80.0 < chip_right_lim:
            sc.text(cx - 1, 59, "→", font_size=10.5, color=C.from_hex(0x64748B))
            cx += 13.0
            _draw_chip(down_ids[0])

        # 1-click Focus / Zen Mode toggle (`SPEC-046` / `WRK-053`, hotkey `Tab`)
        nb.button(
            "btn_toggle_zen",
            "✦ Zen",
            accent=C.from_hex(0x065F46),
            rect=(vw - 82.0, 53.0, 64.0, 24.0),
        )

    # --- Collapsible Left DAG Outliner Rail (`WRK-020`) ---

    def _hygiene_counts(self) -> tuple[int, int, int]:
        """O(1) cached `(active_stale_count, unused_takes_count, unnamed_count)` keyed by `graph.version` (`BUG-028`)."""
        g = self.controller.graph
        ver = g.version
        if self._hygiene_cache_ver == ver:
            return self._hygiene_cache
        all_nodes = g.nodes()
        in_use_ids = self.controller.runner.compute_in_use_ids(g)
        stale_all = g.stale_nodes()
        active_stale = sum(1 for nid in stale_all if nid in in_use_ids)
        unused_takes = len(self.controller.runner.find_unused_take_ids(g, in_use_ids=in_use_ids))
        unnamed = sum(1 for n in all_nodes if not n.is_named)
        self._hygiene_cache = (active_stale, unused_takes, unnamed)
        self._hygiene_cache_ver = ver
        return self._hygiene_cache

    def _get_wasm_cartridges(self, *, force: bool = False) -> list[WasmCartridge]:
        """Cached WASM cartridge list (avoids re-reading/hashing `.wasm` binaries from disk every UI frame — `BUG-028`)."""
        now = time.monotonic()
        if not force and self._wasm_cart_cache is not None and (now - self._wasm_cart_cache_ts) < 5.0:
            return self._wasm_cart_cache
        self._wasm_cart_cache = discover_cartridges()
        self._wasm_cart_cache_ts = now
        return self._wasm_cart_cache

    def _get_wasm_fx_cartridges(self, *, force: bool = False) -> list[WasmFxCartridge]:
        """Cached Gestate WASM FX cartridge list (`WRK-037` / `SPEC-033`)."""
        now = time.monotonic()
        if not force and self._wasm_fx_cart_cache is not None and (now - self._wasm_fx_cart_cache_ts) < 5.0:
            return self._wasm_fx_cart_cache
        self._wasm_fx_cart_cache = discover_fx_cartridges()
        self._wasm_fx_cart_cache_ts = now
        return self._wasm_fx_cart_cache

    def _load_outliner_sort_pref(self) -> bool:
        from engine.project_io import load_ui_prefs

        return bool(load_ui_prefs().get("outliner_newest_first", False))

    def _save_outliner_sort_pref(self) -> None:
        from engine.project_io import save_ui_prefs

        save_ui_prefs({"outliner_newest_first": bool(self._outliner_newest_first)})

    def _render_outliner_rail(self, ctx: Any, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        stale_n, unused_n, _unnamed_n = self._hygiene_counts()

        ox, oy, ow, oh = 12.0, 84.0, OUTLINER_W, max(240.0, vh - 128.0)
        sc.rounded_rect(
            ox, oy, ow, oh, corner_radius=8,
            fill=C.from_hex(0x0D1526), border_width=1.1, border_color=C.from_hex(0x1E293B),
        )
        sc.text(ox + 9, oy + 9, "DAG", font_size=11.5, bold=True, color=C.from_hex(0x38BDF8))

        # Compact hygiene actions right in the Outliner header
        for wid, lbl, acc, rect in [
            ("btn_refresh_stale", f"↻{stale_n}", 0xA855F7 if stale_n else 0x475569, (ox + 72.0, oy + 5.0, 36.0, 22.0)),
            ("btn_prune_unused", f"×{unused_n}", 0x64748B, (ox + 112.0, oy + 5.0, 34.0, 22.0)),
            ("btn_outliner_hidden", "Hid", 0x0284C7 if self.show_hidden_nodes else 0x334155, (ox + 150.0, oy + 5.0, 36.0, 22.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        sc.rounded_rect(ox + 8, oy + 31, ow - 16, 1.0, fill=C.from_hex(0x1E293B))

        # Search input + Quick Filter/Sort Strip (`WRK-049`)
        has_q = bool(self._outliner_search.strip())
        nb.text_input(
            "outliner_search_in",
            "",
            value=self._outliner_search,
            placeholder="Filter DAG...",
            rect=(ox + 6.0, oy + 35.0, (ow - 32.0) if has_q else (ow - 12.0), 22.0),
        )
        if has_q:
            nb.button("btn_outliner_search_clr", "×", accent=C.from_hex(0x475569), rect=(ox + ow - 24.0, oy + 35.0, 18.0, 22.0))

        fw3 = (ow - 18.0) / 3.0
        for fi, (fwid, flbl, facc) in enumerate([
            ("btn_outliner_takes_only", "Takes", 0x0284C7 if self._outliner_only_takes else 0x1E293B),
            ("btn_outliner_unplaced", "Unpl", 0x15803D if self._outliner_only_unplaced else 0x1E293B),
            ("btn_outliner_sort", "New↓" if self._outliner_newest_first else "A–Z", 0x4338CA if self._outliner_newest_first else 0x334155),
        ]):
            nb.button(fwid, flbl, accent=C.from_hex(facc), rect=(ox + 6.0 + fi * (fw3 + 3.0), oy + 60.0, fw3, 20.0))

        active_tr_now = self._active_track()
        placed_take_ids: set[str] = set()
        if active_tr_now is not None:
            for cl in active_tr_now.payload.get("clips") or ():
                sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                if sid:
                    placed_take_ids.add(sid)

        q_low = self._outliner_search.strip().lower()

        def _matches_search(node: Node) -> bool:
            if not q_low:
                return True
            if q_low in _display_name(node).lower() or q_low in node.id.lower() or q_low in node.kind.lower():
                return True
            if node.kind == "realization" and node.is_derived and node.origin is not None:
                for key_in in ("phrase", "voice", "track", "board"):
                    for ref_id in node.origin.inputs.get(key_in) or ():
                        if ref_id in g and q_low in _display_name(g.get(ref_id)).lower():
                            return True
            return False

        def _sort_items(items: list[Node], kind_group: str) -> list[Node]:
            if not self._outliner_newest_first:
                return sort_dag_nodes(items, "name")
            if kind_group in ("TAKES", "PHRASES"):
                return list(reversed(items))
            return items

        if self._outliner_only_takes:
            all_groups: list[tuple[str, list[Node]]] = [
                ("TAKES", list(g.nodes(kind="realization"))),
                ("TRACKS", list(g.nodes(kind="track"))),
            ]
        else:
            all_groups = [
                ("PHRASES", list(g.nodes(kind="phrase"))),
                ("SCORES", list(g.nodes(kind="score"))),
                ("VOICES", list(g.nodes(kind="voice"))),
                ("TAKES", list(g.nodes(kind="realization"))),
                ("TRACKS", list(g.nodes(kind="track"))),
                ("MIXERS", [*g.nodes(kind="mix_board"), *g.nodes(kind="mix_channel"), *g.nodes(kind="fx_chain")]),
                ("VALUES", [
                    n for n in (*g.nodes(kind="decimal"), *g.nodes(kind="text"), *g.nodes(kind="curve"))
                    if self.show_hidden_nodes or n.is_named or g.tags_for_node(n.id)
                ]),
            ]

        flat_rows: list[tuple[str, str, Node | None]] = []
        for title, items in all_groups:
            vis_items = [
                n for n in _sort_items(items, title)
                if (self.show_hidden_nodes or n.is_named or n.kind in ("phrase", "score", "voice", "realization", "track", "mix_board") or g.tags_for_node(n.id))
                and _matches_search(n)
            ]
            if title == "TAKES" and self._outliner_only_unplaced and active_tr_now is not None:
                vis_items = [n for n in vis_items if n.id not in placed_take_ids]
            if not vis_items:
                continue
            is_collapsed = (title in self._outliner_collapsed) and not q_low
            chev = "▸" if is_collapsed else "▾"
            flat_rows.append((title, f"{chev} {title} ({len(vis_items)})", None))
            if not is_collapsed:
                for n in vis_items:
                    flat_rows.append((title, "", n))

        list_y = oy + 84.0
        footer_h = 28.0
        list_h = max(60.0, oh - 90.0 - footer_h)
        row_h = 24.0
        max_vis = max(1, int(list_h // row_h))
        max_scroll = max(0, len(flat_rows) - max_vis)
        self._outliner_scroll = max(0, min(self._outliner_scroll, max_scroll))

        sc.hit_region("outliner_scroll", ox, list_y, ow, list_h, capture_drag=False, capture_wheel=True)

        sb_w = 11.0 if max_scroll > 0 else 0.0
        row_w = ow - 12.0 - sb_w
        focal_now = self._focal_node()
        can_add_to_track = (
            self.view_mode == "editor"
            and focal_now is not None
            and focal_now.kind == "track"
            and focal_now.is_editable
        )
        chamber_voice = self._active_voice() if can_add_to_track else None
        chamber_vid = chamber_voice.id if chamber_voice is not None else ""
        # Pre-compute which phrases already have a rendered take for the chambered Voice (`◉` pick vs `✦` render!)
        phrases_with_chamber_take: set[str] = set()
        if can_add_to_track and chamber_vid:
            for tk in g.nodes(kind="realization"):
                if not tk.is_derived or tk.origin is None or not hasattr(tk.origin, "inputs"):
                    continue
                if tk.payload.get("pending"):
                    continue
                if (tk.origin.inputs.get("voice") or ()) == (chamber_vid,):
                    for pid_t in tk.origin.inputs.get("phrase") or ():
                        phrases_with_chamber_take.add(str(pid_t))

        sc.push_clip(ox + 2, list_y, ow - 4 - sb_w, list_h)
        ry = list_y
        for sec_title, heading, node in flat_rows[self._outliner_scroll : self._outliner_scroll + max_vis + 1]:
            if ry + 14.0 > list_y + list_h:
                break
            if node is None:
                sc.rounded_rect(ox + 6, ry + 2, row_w, row_h - 4, corner_radius=3, fill=C.from_hex(0x0F1B2E))
                if sec_title == "PHRASES" and chamber_voice is not None:
                    sc.text(ox + 10, ry + 5, heading, font_size=9.2, mono=True, bold=True, color=C.from_hex(0x94A3B8))
                    vx0 = ox + 10 + min(row_w - 50.0, len(heading) * 5.7 + 4.0)
                    v_rem = max(32.0, (ox + 6 + row_w - 4.0) - vx0)
                    v_short = self._trunc(f"◈ {_display_name(chamber_voice)}", v_rem, 8.8, mono=True, bold=True)
                    sc.text(vx0, ry + 5.2, v_short, font_size=8.8, mono=True, bold=True, color=C.from_hex(0x38BDF8))
                else:
                    sc.text(ox + 10, ry + 5, self._trunc(heading, row_w - 10.0, 9.2, mono=True, bold=True), font_size=9.2, mono=True, bold=True, color=C.from_hex(0x94A3B8))
                sc.hit_region(f"outliner_sec:{sec_title}", ox + 6, ry + 1, row_w, row_h - 2, capture_drag=False, cursor="pointer")
            else:
                is_focal = node.id == self.focal_node_id
                is_chamber = self.selection_by_kind.get(node.kind) == node.id
                q_st = self.render_node_status(node.id)
                stale = g.is_stale(node.id)
                is_empty_ph = node.kind == "realization" and bool(node.payload.get("pending"))
                is_unplaced_take = (
                    can_add_to_track
                    and node.kind == "realization"
                    and not is_empty_ph
                    and node.id not in placed_take_ids
                )
                is_chamber_voice_row = can_add_to_track and node.kind == "voice" and node.id == chamber_vid
                if q_st == "rendering":
                    fill_hex, bdr_hex = 0x2E1065, 0xC084FC
                    prefix, pre_col = "◌", 0xC084FC
                elif q_st == "queued":
                    fill_hex, bdr_hex = 0x172554, 0x38BDF8
                    prefix, pre_col = "↻", 0x38BDF8
                elif is_chamber_voice_row:
                    fill_hex, bdr_hex = 0x132844, 0x38BDF8
                    prefix, pre_col = "◈", 0x38BDF8
                else:
                    fill_hex = 0x1E3A5F if is_focal else (0x131D31 if is_chamber else 0x0B1220)
                    bdr_hex = 0x38BDF8 if is_focal else (0x22C55E if is_unplaced_take else (0x334155 if is_chamber else 0x162033))
                    prefix = (
                        "○" if is_empty_ph
                        else ("!" if stale else ("●" if is_unplaced_take else ("ƒ" if node.is_derived else ("▸" if is_focal else ("·" if is_chamber else " ")))))
                    )
                    pre_col = (
                        0x94A3B8 if is_empty_ph
                        else (0xEF4444 if stale else (0x4ADE80 if is_unplaced_take else (0xFBBF24 if node.is_derived else (0x38BDF8 if is_focal else 0x64748B))))
                    )

                # Show `+` (Draft/Place), on PHRASES also `◉`/`✦` (Pick/Render), and on VOICES `◈` (Chamber without leaving Track!)
                show_add_btn = False
                show_render_add_btn = False
                show_chamber_voice_btn = can_add_to_track and node.kind == "voice"
                if can_add_to_track and focal_now is not None and node.kind in ("phrase", "realization", "track") and node.id != focal_now.id:
                    if node.kind == "phrase":
                        show_add_btn = True
                        show_render_add_btn = bool(chamber_vid)
                    elif node.kind == "realization":
                        show_add_btn = True
                    else:
                        # Cycle-safe check: only allow nesting tracks that don't already contain `focal_now`
                        show_add_btn = focal_now.id not in g.upstream(node.id, recursive=True, include_structural=True)

                add_btn_w = (42.0 if show_render_add_btn else 22.0) if show_add_btn else (22.0 if show_chamber_voice_btn else 0.0)
                body_w = row_w - add_btn_w
                sc.rounded_rect(
                    ox + 6, ry + 1, body_w, row_h - 3, corner_radius=4,
                    fill=C.from_hex(fill_hex), border_width=1.2 if (is_focal or is_chamber or is_chamber_voice_row or q_st) else 0.5,
                    border_color=C.from_hex(bdr_hex),
                )
                sc.text(ox + 10, ry + 5, prefix, font_size=10.0, mono=True, bold=True, color=C.from_hex(pre_col))
                raw_n = _display_name(node)
                imp_o = node.metadata.get("imported_from") if isinstance(node.metadata, dict) else None
                imp_proj = str(imp_o.get("project") or "").strip() if isinstance(imp_o, dict) else ""
                if imp_proj:
                    imp_lbl = f"↖{imp_proj[:9]}"
                    imp_w = min(66.0, len(imp_lbl) * 5.2 + 8.0)
                    shown = self._trunc(raw_n, max(36.0, body_w - 26.0 - imp_w), 10.0, mono=True, bold=(is_focal or is_chamber_voice_row or bool(q_st)))
                    sc.text(
                        ox + 22, ry + 5, shown,
                        font_size=10.0, mono=True, bold=(is_focal or is_chamber_voice_row or bool(q_st)),
                        color=C.from_hex(0xE9D5FF if q_st == "rendering" else (0xBAE6FD if q_st == "queued" else (0xF8FAFC if (is_focal or is_chamber_voice_row) else 0xCBD5E1))),
                    )
                    sc.text(
                        ox + 6 + body_w - imp_w - 2.0, ry + 6.0,
                        self._trunc(imp_lbl, imp_w, 8.0, mono=True),
                        font_size=8.0, mono=True, bold=True, color=C.from_hex(0xC084FC),
                    )
                else:
                    shown = self._trunc(raw_n, body_w - 22.0, 10.0, mono=True, bold=(is_focal or is_chamber_voice_row or bool(q_st)))
                    sc.text(
                        ox + 22, ry + 5, shown,
                        font_size=10.0, mono=True, bold=(is_focal or is_chamber_voice_row or bool(q_st)),
                        color=C.from_hex(0xE9D5FF if q_st == "rendering" else (0xBAE6FD if q_st == "queued" else (0xF8FAFC if (is_focal or is_chamber_voice_row) else 0xCBD5E1))),
                    )
                sc.hit_region(f"outliner:{node.id}", ox + 6, ry + 1, body_w, row_h - 3, capture_drag=False, cursor="pointer")
                if show_chamber_voice_btn:
                    ax = ox + 6 + body_w + 2.0
                    sc.rounded_rect(
                        ax, ry + 2, 19.0, row_h - 5, corner_radius=4,
                        fill=C.from_hex(0x0284C7 if is_chamber_voice_row else 0x162238),
                        border_width=1.0,
                        border_color=C.from_hex(0x38BDF8 if is_chamber_voice_row else 0x334155),
                    )
                    sc.text(ax + 4.8, ry + 4.5, "◈", font_size=10.2, mono=True, bold=True, color=C.from_hex(0xF8FAFC if is_chamber_voice_row else 0x7DD3FC))
                    sc.hit_region(f"outliner_chamber:{node.id}", ax, ry + 1, 20.0, row_h - 3, capture_drag=False, cursor="pointer")
                elif show_add_btn:
                    ax = ox + 6 + body_w + 2.0
                    if show_render_add_btn:
                        has_tk = node.id in phrases_with_chamber_take
                        r_fill = 0x0284C7 if has_tk else 0x7C3AED
                        r_bdr = 0x38BDF8 if has_tk else 0xC084FC
                        r_sym = "◉" if has_tk else "✦"
                        sc.rounded_rect(
                            ax, ry + 2, 19.0, row_h - 5, corner_radius=4,
                            fill=C.from_hex(r_fill), border_width=1.0, border_color=C.from_hex(r_bdr),
                        )
                        sc.text(ax + 4.8, ry + 4.5, r_sym, font_size=10.2, mono=True, bold=True, color=C.from_hex(0xF8FAFC))
                        sc.hit_region(f"outliner_render_add:{node.id}", ax, ry + 1, 20.0, row_h - 3, capture_drag=False, cursor="pointer")
                        ax += 21.0
                    sc.rounded_rect(
                        ax, ry + 2, 19.0, row_h - 5, corner_radius=4,
                        fill=C.from_hex(0x16A34A), border_width=1.0, border_color=C.from_hex(0x4ADE80),
                    )
                    sc.text(ax + 5.5, ry + 4.5, "+", font_size=11.0, mono=True, bold=True, color=C.from_hex(0xF8FAFC))
                    sc.hit_region(f"outliner_add:{node.id}", ax, ry + 1, 20.0, row_h - 3, capture_drag=False, cursor="pointer")
            ry += row_h
        sc.pop_clip()

        # Draggable & clickable vertical scrollbar thumb when Outliner overflows (`BUG-023`, `BUG-099`)
        if max_scroll > 0:
            self._draw_list_vscroll(
                sc, sc, "outliner_vscroll",
                track_x=ox + ow - 9.0, track_y=list_y + 2.0, track_w=5.5, track_h=list_h - 4.0,
                hit_x=ox + ow - 14.0, hit_w=14.0,
                scroll_idx=self._outliner_scroll, vis_count=max_vis, total_count=len(flat_rows),
                max_scroll=max_scroll, track_fill=0x0A101E,
            )

        # Compact Outliner footer: native File Import (`↑ Import`, `BUG-121`) + self-contained Bundle (`WRK-034`)
        foot_y = oy + oh - 25.0
        half_w = (ow - 16.0) * 0.5
        nb.button(
            "btn_import_file",
            "↑ Import",
            accent=C.from_hex(0x0F766E),
            rect=(ox + 6.0, foot_y, half_w, 20.0),
        )
        nb.button(
            "btn_project_bundle",
            "⊞ Bundle",
            accent=C.from_hex(0x1E293B),
            rect=(ox + 10.0 + half_w, foot_y, half_w, 20.0),
        )

    # --- Kind-Driven Editor Dispatch (`SPEC-016` §2) ---

    def _render_focused_editor(self, ctx: Any, vw: float, vh: float) -> None:
        focal = self._focal_node()
        self._render_revolver_bar(ctx, vw, focal)
        if self.show_outliner:
            self._render_outliner_rail(ctx, vh)
        if focal is None:
            return
        if focal.kind == "phrase":
            self._render_phrase_editor(ctx, vw, vh)
        elif focal.kind == "score":
            self._render_score_editor(ctx, vw, vh, focal)
        elif focal.kind == "voice":
            self._render_voice_editor(ctx, vw, vh, focal)
        elif focal.kind == "realization":
            self._render_realization_editor(ctx, vw, vh, focal)
        elif focal.kind == "track":
            self._render_track_editor(ctx, vw, vh, focal)
        elif focal.kind in ("mix_board", "mix_channel", "fx_chain"):
            self._render_mixer_editor(ctx, vw, vh, focal)
        elif focal.kind in ("decimal", "text"):
            self._render_value_editor(ctx, vw, vh, focal)
        elif focal.kind == "curve":
            self._render_curve_editor(ctx, vw, vh, focal)
        else:
            self._render_generic_node_editor(ctx, vw, vh, focal)

    def _active_wasm_cartridge(self, voice: Node) -> WasmCartridge | None:
        mref = str(voice.payload.get("model_ref", "")).strip()
        carts = self._get_wasm_cartridges()
        for c in carts:
            if c.id == mref:
                return c
        return carts[0] if carts else None

    def _voice_caption_text(self, voice: Node) -> str:
        cid = voice.payload.get("caption_node_id")
        if cid and str(cid) in self.controller.graph:
            return self.controller.graph.get(str(cid)).as_text()
        return str(voice.payload.get("caption", ""))

    # --- Scoped Local Lineage View (with optional Full Graph toggle — `WRK-020`) ---

    def _render_canvas_home(self, ctx: Any, vw: float, vh: float) -> Any:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        stale_n, unused_n, unnamed_n = self._hygiene_counts()
        focal = self._focal_node()

        # Lineage Subbar
        sc.rounded_rect(
            12, 52, vw - 24, 36, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        for wid, lbl, acc, rect in [
            ("btn_back_editor", "← Back to Editor", 0x0284C7, (18.0, 56.0, 120.0, 28.0)),
            ("btn_refresh_stale", f"↻ Stale ({stale_n})", 0xA855F7, (144.0, 56.0, 108.0, 28.0)),
            ("btn_prune_unused", f"× Prune ({unused_n})", 0x64748B, (258.0, 56.0, 102.0, 28.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        all_r = (368.0, 56.0, 142.0, 28.0)
        nb.toggle("chk_lineage_all", "Full Graph", value=self.lineage_show_all, rect=all_r)

        hid_r = (516.0, 56.0, 160.0, 28.0)
        nb.toggle(
            "chk_show_hidden",
            f"Hidden ({unnamed_n})",
            value=self.show_hidden_nodes,
            rect=hid_r,
        )

        sort_lbl_map = {
            "name": ("Sort: A–Z", 0x4338CA),
            "kind_name": ("Kind · A–Z", 0x0F766E),
            "raw": ("Sort: Raw", 0x334155),
        }
        sort_lbl, sort_acc = sort_lbl_map.get(self.lineage_sort_mode, ("Sort: A–Z", 0x4338CA))
        nb.button("btn_lineage_sort", sort_lbl, accent=C.from_hex(sort_acc), rect=(684.0, 56.0, 114.0, 28.0))

        # Native Gesso `Workspace` of semantic-zoom DAG cards (scoped to focal node's connected lineage by default!)
        ws = self.gesso.Workspace()
        if not self.lineage_show_all and focal is not None:
            sub_ids = (
                {focal.id}
                | set(g.upstream(focal.id, recursive=True, include_structural=True))
                | set(g.downstream(focal.id, recursive=True))
            )
            # Include persisted Phrase Mask & imported-take companion phrase provenance links in Local Lineage!
            mask_ref_f = str(focal.metadata.get("mask_phrase_id") or "").strip()
            if mask_ref_f and mask_ref_f in g:
                sub_ids.add(mask_ref_f)
            src_phr_f = str(focal.metadata.get("source_phrase_id") or "").strip()
            if src_phr_f and src_phr_f in g:
                sub_ids.add(src_phr_f)
                sub_ids.update(g.upstream(src_phr_f, recursive=True, include_structural=True))
            for pn in g.nodes(kind="phrase"):
                if str(pn.metadata.get("mask_phrase_id") or "").strip() == focal.id:
                    sub_ids.add(pn.id)
            for rn in g.nodes(kind="realization"):
                if str(rn.metadata.get("source_phrase_id") or "").strip() == focal.id:
                    sub_ids.add(rn.id)
            nodes = [g.get(nid) for nid in g.topological_order(list(sub_ids)) if nid in g]
            scope_hint = f"Local Lineage of {_display_name(focal)} ({len(nodes)} connected nodes)"
        else:
            nodes = [
                n for n in g.nodes()
                if self.show_hidden_nodes or n.is_named or n.kind in ("phrase", "score", "voice", "realization", "track", "mix_board")
            ]
            scope_hint = f"Full Project Graph ({len(nodes)} nodes)"
        scope_max_w = (self._render_pill_rect(vw)[0] - 822.0) if self.render_busy else (vw - 832.0)
        sc.text(
            810,
            63,
            self._trunc(scope_hint, max(60.0, scope_max_w), 10.5, mono=True),
            font_size=10.5,
            mono=True,
            color=C.from_hex(0x94A3B8),
        )

        depth_map: dict[str, int] = {}
        vis_set = {n.id for n in nodes}
        for nid in g.topological_order(list(vis_set)):
            ups = [u for u in g.upstream(nid, recursive=False, include_structural=True) if u in vis_set]
            depth_map[nid] = max((depth_map.get(u, 0) for u in ups), default=-1) + 1

        by_col: dict[int, list[Node]] = {}
        for n in nodes:
            by_col.setdefault(depth_map.get(n.id, 0), []).append(n)
        for col in list(by_col.keys()):
            by_col[col] = sort_dag_nodes(by_col[col], self.lineage_sort_mode)

        col_x_start: dict[int, float] = {}
        col_rows: dict[int, int] = {}
        cur_x = 0.0
        for col in sorted(by_col.keys()):
            col_x_start[col] = cur_x
            n_col = len(by_col[col])
            rows_per_col = max(3, min(7, math.ceil(math.sqrt(max(1, n_col) * 1.25))))
            col_rows[col] = rows_per_col
            n_sub = max(1, (n_col + rows_per_col - 1) // rows_per_col)
            cur_x += n_sub * 340.0 + 70.0

        card_idx_by_id: dict[str, int] = {}
        selected_card_rect: tuple[float, float, float, float] | None = None
        queue_card_halos: list[tuple[float, float, float, float, str, int]] = []
        for col in sorted(by_col.keys()):
            rows_per_col = col_rows[col]
            for idx_in_col, n in enumerate(by_col[col]):
                sub_col = idx_in_col // rows_per_col
                row = idx_in_col % rows_per_col
                x = col_x_start[col] + sub_col * 340.0
                y = row * 255.0
                q_st = self.render_node_status(n.id)
                q_pos = self.render_queue_position(n.id) if q_st == "queued" else -1
                is_pending = n.kind == "realization" and bool(n.payload.get("pending"))
                stale = g.is_stale(n.id)
                is_sel = n.id == self.selected_entity_id
                status = "running" if q_st else ("fault" if stale else ("frozen" if n.is_derived else "running"))
                title_txt = f"▸ {_display_name(n)}" if is_sel else _display_name(n)
                cidx = ws.add_card(
                    n.id,
                    title_txt,
                    f"{n.kind} · {n.id}",
                    x, y, 300.0, 225.0,
                    status=status,
                )
                card_idx_by_id[n.id] = cidx
                if is_sel:
                    ws.add_badge(cidx, "★ SELECTED")
                    selected_card_rect = (x, y, 300.0, 225.0)
                ws.add_badge(cidx, n.kind)
                if n.is_derived:
                    ws.add_badge(cidx, "derived")
                if n.is_thawed:
                    ws.add_badge(cidx, "thawed")
                imp_info = n.metadata.get("imported_from") if isinstance(n.metadata, dict) else None
                if isinstance(imp_info, dict) and imp_info.get("project"):
                    ws.add_badge(cidx, f"↖ {str(imp_info['project'])[:16]}")
                if q_st == "rendering":
                    ws.add_badge(cidx, "◌ RENDERING")
                    queue_card_halos.append((x, y, 300.0, 225.0, "rendering", 0))
                elif q_st == "queued":
                    ws.add_badge(cidx, f"↻ QUEUED #{q_pos}")
                    queue_card_halos.append((x, y, 300.0, 225.0, "queued", q_pos))
                elif is_pending:
                    ws.add_badge(cidx, "○ EMPTY")
                elif stale:
                    ws.add_badge(cidx, "STALE")
                tags = g.tags_for_node(n.id)
                if tags:
                    ws.add_metric(cidx, "TAG", ",".join(tags), C.from_hex(0x38BDF8))
                if isinstance(imp_info, dict) and imp_info.get("project"):
                    src_p = str(imp_info.get("project") or "")
                    ws.add_metric(cidx, "FROM", f"↖ {src_p[:11]}", C.from_hex(0xC084FC))
                if n.kind == "decimal":
                    ws.add_metric(cidx, "VAL", f"{n.payload.get('value')} {n.payload.get('unit', '')}".strip(), C.from_hex(0xFBBF24))
                elif n.kind == "phrase":
                    ws.add_metric(cidx, "NOTES", str(len(n.payload.get("notes") or ())), C.from_hex(0x22C55E))
                    mid_doc = str(n.metadata.get("mask_phrase_id") or "").strip()
                    if mid_doc and mid_doc in g:
                        enf_tag = "Lock" if bool(n.metadata.get("mask_enforce", True)) else "Free"
                        ws.add_metric(cidx, "MASK", f"{_display_name(g.get(mid_doc))[:18]} ({enf_tag})", C.from_hex(0x10B981))
                ws.add_metric(cidx, "HASH", n.content_hash[:8], C.from_hex(0x94A3B8))

                # World-space hit_region enables right-clicking ANY card at any zoom/pan!
                sc.hit_region(f"card:{n.id}", x, y, 300.0, 225.0, space="world", capture_drag=False, cursor="pointer")

        # Draw world-space queue/rendering halos (`SPEC-023`) + active selection halo (`BUG-020`)
        sel_ov = self.gesso.ScreenCanvas()
        for qx, qy, qw, qh, qst, qpos in queue_card_halos:
            is_ren = qst == "rendering"
            h_fill = C(192, 132, 252, 34) if is_ren else C(56, 189, 248, 26)
            h_bdr = C.from_hex(0xC084FC if is_ren else 0x38BDF8)
            sel_ov.rounded_rect(
                qx - 5.0, qy - 5.0, qw + 10.0, qh + 10.0,
                corner_radius=13.0, fill=h_fill, border_width=2.5, border_color=h_bdr,
            )
            pill_lbl = "◌ RENDERING" if is_ren else f"↻ QUEUED #{qpos}"
            sel_ov.rounded_rect(qx + qw - 122.0, qy - 24.0, 114.0, 20.0, corner_radius=5.0, fill=C.from_hex(0x7C3AED if is_ren else 0x0369A1))
            sel_ov.text(qx + qw - 115.0, qy - 20.0, pill_lbl, font_size=10.5, mono=True, bold=True, color=C.from_hex(0xF8FAFC))
        if selected_card_rect is not None:
            sx, sy, sw, sh = selected_card_rect
            sel_ov.rounded_rect(
                sx - 6.0, sy - 6.0, sw + 12.0, sh + 12.0,
                corner_radius=14.0,
                fill=C(56, 189, 248, 28),
                border_width=3.0,
                border_color=C.from_hex(0x38BDF8),
            )
            sel_ov.rounded_rect(
                sx + 10.0, sy - 24.0, 126.0, 20.0,
                corner_radius=5.0,
                fill=C.from_hex(0x0284C7),
            )
            sel_ov.text(
                sx + 18.0, sy - 20.0,
                "★ SELECTED",
                font_size=11.0, mono=True, bold=True,
                color=C.from_hex(0xF8FAFC),
            )
        ctx.patch_overlay("canvas_selection", sel_ov, space="world")

        # Draw Derivation edges (violet=rendering, sky=queued, amber=stale, cyan=fresh)
        for n in nodes:
            to_idx = card_idx_by_id.get(n.id)
            if to_idx is None:
                continue
            deriv_ups = set(g.upstream(n.id, recursive=False))
            nq = self.render_node_status(n.id)
            for up_id in deriv_ups:
                from_idx = card_idx_by_id.get(up_id)
                if from_idx is not None:
                    ec_hex = 0xC084FC if nq == "rendering" else (0x38BDF8 if nq == "queued" else (0xF59E0B if g.is_stale(n.id) else 0x38BDF8))
                    ws.add_edge(from_idx, to_idx, C.from_hex(ec_hex), 2.5)
            for ref_id in g.upstream(n.id, recursive=False, include_structural=True):
                if ref_id in deriv_ups:
                    continue
                from_idx = card_idx_by_id.get(ref_id)
                if from_idx is not None:
                    ws.add_edge(from_idx, to_idx, C.from_hex(0x6366F1), 1.8)
            # Persisted Phrase Mask documentation edge (`mask_phrase -> phrase`, emerald)
            if n.kind == "phrase":
                mid_doc = str(n.metadata.get("mask_phrase_id") or "").strip()
                if mid_doc and mid_doc != n.id and mid_doc in card_idx_by_id and mid_doc not in deriv_ups:
                    ws.add_edge(card_idx_by_id[mid_doc], to_idx, C.from_hex(0x10B981), 1.8)
            # Imported take companion source-phrase lineage edge (`source_phrase -> realization`, violet)
            elif n.kind == "realization":
                sp_doc = str(n.metadata.get("source_phrase_id") or "").strip()
                if sp_doc and sp_doc != n.id and sp_doc in card_idx_by_id and sp_doc not in deriv_ups:
                    ws.add_edge(card_idx_by_id[sp_doc], to_idx, C.from_hex(0xC084FC), 1.8)

        # Right-side Node Inspector (bottom clearance for minimap + Command Bar)
        iw = 304.0
        ix = vw - iw - 12.0
        iy = 96.0
        ih = max(230.0, vh - iy - 216.0)
        sc.rounded_rect(
            ix, iy, iw, ih, corner_radius=8,
            fill=C(15, 23, 42, 242), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        sc.text(ix + 12, iy + 10, "Node Inspector", font_size=12.5, bold=True)
        sel = g.get(self.selected_entity_id) if (self.selected_entity_id and self.selected_entity_id in g) else None
        if sel is None:
            sc.text(ix + 12, iy + 38, "Click any card to inspect.", font_size=11.0, color=C.from_hex(0x94A3B8))
        else:
            sc.hit_region(f"node:{sel.id}", ix, iy, iw, 34.0, capture_drag=False)
            sel_title = _display_name(sel)
            if len(sel_title) > 30:
                sel_title = sel_title[:29] + "…"
            sc.text(ix + 12, iy + 34, sel_title, font_size=12.0, bold=True)
            sc.text(ix + 12, iy + 54, f"{sel.kind} · {sel.id} · #{sel.content_hash[:8]}", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
            sel_q = self.render_node_status(sel.id)
            sel_qpos = self.render_queue_position(sel.id) if sel_q == "queued" else -1
            mode_txt = (
                "Status: ◌ RENDERING..."
                if sel_q == "rendering"
                else (
                    f"Status: ↻ QUEUED (#{sel_qpos})"
                    if sel_q == "queued"
                    else f"Mode: {'mutable' if sel.is_editable else 'derived (immutable)'}"
                )
            )
            mode_col = 0xC084FC if sel_q == "rendering" else (0x38BDF8 if sel_q == "queued" else (0x22C55E if sel.is_editable else 0xF59E0B))
            sc.text(
                ix + 12, iy + 72,
                mode_txt,
                font_size=10.5, mono=True,
                color=C.from_hex(mode_col),
            )
            tags = g.tags_for_node(sel.id)
            sc.text(
                ix + 12, iy + 90,
                f"Tags: {', '.join(tags) if tags else '—'}",
                font_size=10.5, mono=True, color=C.from_hex(0xE2E8F0), max_width=iw - 24,
            )
            sel_imp = sel.metadata.get("imported_from") if isinstance(sel.metadata, dict) else None
            if isinstance(sel_imp, dict) and sel_imp.get("project"):
                sp = str(sel_imp.get("project_name") or sel_imp.get("project") or "")
                sn = str(sel_imp.get("node_name") or sel_imp.get("node_id") or "")
                sb = str(sel_imp.get("bpm") or "").strip()
                sb_part = f" ({sb} BPM)" if sb else ""
                sc.text(
                    ix + 12, iy + 108,
                    self._trunc(f"↖ From: {sp}{sb_part} · {sn}", iw - 24, 10.0, mono=True, bold=True),
                    font_size=10.0, mono=True, bold=True, color=C.from_hex(0xC084FC),
                )
                by = iy + 132.0
            else:
                by = iy + 116.0
            buttons: list[tuple[str, str, int]] = [
                ("btn_insp_open_editor", f"▸ Open {sel.kind.replace('_', ' ').title()} Editor", 0x38BDF8),
                ("btn_insp_ctx_menu", "⋮ Node Actions Menu", 0x818CF8),
            ]
            if not sel.is_editable:
                buttons.append(("btn_insp_thaw", "Thaw Editable Copy", 0xF59E0B))
            if sel.is_derived:
                buttons.append(("btn_insp_recompute", "↻ Recompute Node", 0x0EA5E9))
            if sel.is_thawed:
                buttons.append(("btn_insp_detach", "Detach Thaw Origin", 0x6366F1))
            buttons.append(("btn_insp_delete", "× Delete Node", 0xEF4444))
            for wid, lbl, acc in buttons:
                if by + 30.0 > iy + ih - 6.0:
                    break
                r = (ix + 12.0, by, iw - 24.0, 28.0)
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
                by += 34.0

        return ws

    def _handle_revolver_chamber_click(self, kind: str, btn: str, sx: float, sy: float, ctx: Any) -> None:
        """Focus a populated Revolver chamber, or create a fresh node when the chamber is empty (`BUG-100`)."""
        g = self.controller.graph
        if btn == "right":
            node = self._chamber_node(kind)
            if node is not None:
                self.open_context_menu(node.id, sx, sy)
            return
        if btn != "left":
            return
        if g.nodes(kind=kind):
            self.run_command(format_command("focus.kind", kind, open_editor=True), ctx=ctx, toast=False)
            return
        # Empty chamber: 1-click creation so emptying a chamber never locks out creating a new object!
        created_id: str | None = None
        if kind == "phrase":
            res = self.run_command(format_command("phrase.create", name="New Phrase", bars=4), ctx=ctx)
            if res.ok:
                created_id = str((res.data.get("node") or {}).get("id") or "")
        elif kind == "voice":
            res = self.run_command(
                format_command("voice.create", name="New Voice", role="instrument", engine="wasm_synth", model="gestate_epiano_v1"),
                ctx=ctx,
            )
            if res.ok:
                created_id = str((res.data.get("node") or {}).get("id") or "")
        elif kind == "track":
            res = self.run_command(format_command("track.create", name="Main Arrangement", bars=8), ctx=ctx)
            if res.ok:
                created_id = str((res.data.get("node") or {}).get("id") or "")
        elif kind == "mix_board":
            res = self.run_command(format_command("mixer.create_board", name="Master Mix"), ctx=ctx)
            if res.ok:
                created_id = str(res.data.get("board_id") or (res.data.get("node") or {}).get("id") or "")
        elif kind == "realization":
            if self._active_phrase() is None or self._active_voice() is None:
                ctx.toast("Create a Phrase and Voice first (+ Phrase / + Voice)")
                return
            self.enqueue_render(async_mode=bool(getattr(self, "_worker_thread", None)))
            if g.nodes(kind="realization"):
                created_id = g.nodes(kind="realization")[-1].id
        if created_id and created_id in g:
            self.run_command(format_command("view.focus", created_id, open_editor=True), ctx=ctx, toast=False)

    # --- Unified Clickable & Draggable List Vertical Scrollbars (`BUG-099`) ---

    @property
    def _pr_vscroll_idx(self) -> int:
        min_top = MIN_PITCH + VISIBLE_PITCH_ROWS - 1
        return max(0, min(MAX_PITCH - min_top, MAX_PITCH - int(self.pr_top_pitch)))

    @_pr_vscroll_idx.setter
    def _pr_vscroll_idx(self, val: int) -> None:
        min_top = MIN_PITCH + VISIBLE_PITCH_ROWS - 1
        self.pr_top_pitch = max(min_top, min(MAX_PITCH, MAX_PITCH - int(val)))

    def _list_vscroll_attr(self, rid: str) -> tuple[str, str] | None:
        """Map a vertical list scrollbar region id to `(scroll_attr, wheel_accum_attr)`."""
        if rid == "piano_roll_vscroll":
            return ("_pr_vscroll_idx", "_pr_scroll_accum")
        if rid == "outliner_vscroll":
            return ("_outliner_scroll", "_outliner_scroll_accum")
        if rid == "cb_vscroll":
            return ("_cb_scroll", "_cb_scroll_accum")
        if rid == "proj_vscroll":
            attr = "_proj_imp_scroll" if getattr(self, "_proj_import_src_path", "") else "_proj_scroll"
            return (attr, "_proj_scroll_accum")
        if rid == "inst_vscroll":
            return ("_inst_scroll_idx", "_inst_scroll_accum")
        if rid == "lab_fx_vscroll":
            return ("_lab_fx_scroll", "_lab_fx_scroll_accum")
        if rid == "lab_pal_vscroll":
            return ("_lab_pal_scroll", "_lab_pal_scroll_accum")
        return None

    def _draw_list_vscroll(
        self,
        draw_target: Any,
        sc: Any,
        rid: str,
        *,
        track_x: float,
        track_y: float,
        track_w: float,
        track_h: float,
        hit_x: float,
        hit_w: float,
        scroll_idx: int,
        vis_count: int,
        total_count: int,
        max_scroll: int,
        layer: int = 0,
        track_fill: int = 0x1E293B,
    ) -> None:
        """Draw a sky-blue vertical list scrollbar thumb and register its draggable hit region."""
        C = self.gesso.Color
        th = max(24.0, float(track_h))
        thumb_h = max(22.0, th * min(1.0, float(vis_count) / float(max(1, total_count))))
        avail = max(0.0, th - thumb_h)
        ms = max(1, int(max_scroll))
        clamped = max(0, min(int(scroll_idx), ms))
        thumb_y = float(track_y) + (clamped / float(ms)) * avail
        is_drag = getattr(self, "_list_vscroll_drag", "") == rid
        r_rad = max(2.0, float(track_w) * 0.5)
        draw_target.rounded_rect(track_x, track_y, track_w, th, corner_radius=r_rad, fill=C.from_hex(track_fill))
        draw_target.rounded_rect(
            track_x, thumb_y, track_w, thumb_h, corner_radius=r_rad,
            fill=C.from_hex(0x7DD3FC if is_drag else 0x38BDF8),
        )
        meta = getattr(self, "_list_vscroll_meta", None)
        if not isinstance(meta, dict):
            meta = {}
            self._list_vscroll_meta = meta
        meta[rid] = (float(track_y), th, float(thumb_h), int(max_scroll))
        rects = getattr(self, "_list_vscroll_rects", None)
        if not isinstance(rects, dict):
            rects = {}
            self._list_vscroll_rects = rects
        rects[rid] = (float(hit_x), float(track_y), float(hit_w), th)
        kw: dict[str, Any] = {"capture_drag": True, "capture_wheel": True, "cursor": "pointer"}
        if layer:
            kw["layer"] = int(layer)
        sc.hit_region(rid, hit_x, track_y, hit_w, th, **kw)

    def _set_list_vscroll_from_local_y(self, rid: str, ly: float, *, grab_off: float | None = None) -> bool:
        spec = self._list_vscroll_attr(rid)
        meta_map = getattr(self, "_list_vscroll_meta", None)
        if spec is None or not isinstance(meta_map, dict) or rid not in meta_map:
            return False
        scroll_attr, _acc_attr = spec
        _ty, track_h, thumb_h, max_scroll = meta_map[rid]
        if max_scroll <= 0:
            setattr(self, scroll_attr, 0)
            return True
        avail = max(1.0, track_h - thumb_h)
        off = float(thumb_h * 0.5) if grab_off is None else float(grab_off)
        frac = max(0.0, min(1.0, (float(ly) - off) / avail))
        setattr(self, scroll_attr, max(0, min(int(max_scroll), int(round(frac * max_scroll)))))
        return True

    def _handle_list_vscroll_pointer(self, phase: str, rid: str, ev: dict[str, Any], ctx: Any = None) -> bool:
        if phase == "up":
            was = bool(getattr(self, "_list_vscroll_drag", ""))
            self._list_vscroll_drag = ""
            return was
        if phase == "down":
            if self._list_vscroll_attr(rid) is None:
                return False
            if str(ev.get("button", "left")) != "left":
                return True
            self._context_menu = None
            meta_map = getattr(self, "_list_vscroll_meta", None)
            if not isinstance(meta_map, dict) or rid not in meta_map:
                return True
            ty, track_h, thumb_h, max_scroll = meta_map[rid]
            loc = ev.get("local")
            scr = ev.get("screen")
            if isinstance(loc, list) and len(loc) >= 2:
                ly = float(loc[1])
            elif isinstance(scr, list) and len(scr) >= 2:
                ly = float(scr[1]) - ty
            else:
                return True
            spec = self._list_vscroll_attr(rid)
            assert spec is not None
            cur_idx = int(getattr(self, spec[0], 0))
            avail = max(1.0, track_h - thumb_h)
            cur_thumb_y = (max(0, min(cur_idx, max(1, max_scroll))) / float(max(1, max_scroll))) * avail
            self._list_vscroll_drag = rid
            if cur_thumb_y <= ly <= cur_thumb_y + thumb_h:
                # Grabbed the thumb itself: preserve exact grab offset (zero jump)
                self._list_vscroll_grab_off = ly - cur_thumb_y
            else:
                # Clicked on empty track: jump thumb center straight to cursor
                self._list_vscroll_grab_off = thumb_h * 0.5
                self._set_list_vscroll_from_local_y(rid, ly, grab_off=self._list_vscroll_grab_off)
            if rid in ("lab_fx_vscroll", "lab_pal_vscroll") and ctx is not None:
                self._render_studio(ctx)
            return True
        if phase == "move":
            active_rid = str(getattr(self, "_list_vscroll_drag", "") or "")
            if not active_rid or not ev.get("dragging"):
                return False
            meta_map = getattr(self, "_list_vscroll_meta", None)
            if not isinstance(meta_map, dict) or active_rid not in meta_map:
                return True
            ty = float(meta_map[active_rid][0])
            loc = ev.get("local")
            scr = ev.get("screen")
            if isinstance(loc, list) and len(loc) >= 2:
                ly = float(loc[1])
            elif isinstance(scr, list) and len(scr) >= 2:
                ly = float(scr[1]) - ty
            else:
                return True
            grab_off = float(getattr(self, "_list_vscroll_grab_off", 0.0))
            self._set_list_vscroll_from_local_y(active_rid, ly, grab_off=grab_off)
            if active_rid in ("lab_fx_vscroll", "lab_pal_vscroll") and ctx is not None:
                self._render_studio(ctx)
            return True
        return False

    def _handle_list_vscroll_wheel(self, rid: str, dy: float, ctx: Any = None) -> bool:
        wheel_map = {
            "outliner_scroll": "outliner_vscroll",
            "outliner_vscroll": "outliner_vscroll",
            "cb_list_scroll": "cb_vscroll",
            "cb_vscroll": "cb_vscroll",
            "projects_list_scroll": "proj_vscroll",
            "proj_vscroll": "proj_vscroll",
            "inst_recipe_list": "inst_vscroll",
            "inst_vscroll": "inst_vscroll",
            "lab_fx_rack": "lab_fx_vscroll",
            "lab_fx_vscroll": "lab_fx_vscroll",
            "lab_palette": "lab_pal_vscroll",
            "lab_pal_vscroll": "lab_pal_vscroll",
        }
        vrid = wheel_map.get(rid)
        if not vrid:
            return False
        if vrid == "inst_vscroll" and not getattr(self, "show_inst_modal", False):
            return False
        spec = self._list_vscroll_attr(vrid)
        if spec is None:
            return False
        scroll_attr, acc_attr = spec
        acc = float(getattr(self, acc_attr, 0.0)) + float(dy)
        steps = 0
        while acc >= 0.45:
            steps -= 1
            acc -= 0.45
        while acc <= -0.45:
            steps += 1
            acc += 0.45
        setattr(self, acc_attr, acc)
        if steps != 0:
            cur = int(getattr(self, scroll_attr, 0))
            nxt = max(0, cur + steps)
            meta_map = getattr(self, "_list_vscroll_meta", None)
            if isinstance(meta_map, dict) and vrid in meta_map:
                nxt = min(int(meta_map[vrid][3]), nxt)
            setattr(self, scroll_attr, nxt)
            if vrid in ("lab_fx_vscroll", "lab_pal_vscroll") and ctx is not None:
                self._render_studio(ctx)
        return True

