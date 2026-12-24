"""`ƒ Lab` Focused Piano-Roll Motif Board helpers, handlers, and GPU renderer."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


class GessoLabMixin:
    # --- `ƒ Lab` Focused Piano-Roll Motif Board (`SPEC-035` / `WRK-040`) ---

    def _lab_boards(self) -> list[Node]:
        return [
            n for n in self.controller.graph.nodes(kind="phrase")
            if n.is_derived and getattr(n.origin, "command", "") == "phrase.arrange"
        ]

    def _active_lab_board(self) -> Node | None:
        g = self.controller.graph
        if self._lab_board_id and self._lab_board_id in g and g.get(self._lab_board_id).kind == "phrase":
            return g.get(self._lab_board_id)
        if self.selected_phrase_id and self.selected_phrase_id in g:
            sn = g.get(self.selected_phrase_id)
            if sn.is_derived and getattr(sn.origin, "command", "") == "phrase.arrange":
                self._lab_board_id = sn.id
                return sn
        boards = self._lab_boards()
        if boards:
            self._lab_board_id = boards[0].id
            return boards[0]
        p = self._active_phrase()
        if p is not None:
            self._lab_board_id = p.id
            return p
        ps = self._phrases()
        if ps:
            self._lab_board_id = ps[0].id
            return ps[0]
        return None

    def _lab_blocks_for_node(self, node: Node | None) -> list[dict[str, Any]]:
        """Return placed Motif Block specs for `node` (native for `phrase.arrange`, preview expansion for `concat`/source)."""
        if node is None:
            return []
        g = self.controller.graph
        orig = node.origin
        if node.is_derived and getattr(orig, "command", "") == "phrase.arrange":
            return [dict(b) for b in (orig.params.get("blocks") or ())]
        if node.is_derived and getattr(orig, "command", "") == "phrase.concat":
            out: list[dict[str, Any]] = []
            cur_b = 0.0

            def _expand_concat(nid: str, depth: int = 0) -> None:
                nonlocal cur_b
                if nid not in g or depth > 6:
                    return
                cn = g.get(nid)
                co = cn.origin
                if cn.is_derived and getattr(co, "command", "") == "phrase.concat":
                    for sub_id in co.inputs.get("phrases", ()):
                        _expand_concat(str(sub_id), depth + 1)
                    return
                if cn.kind == "phrase":
                    out.append({"block_id": f"prev_{len(out) + 1}", "phrase_id": cn.id, "start_beat": round(cur_b, 4)})
                    bpb = beats_per_bar(str(cn.payload.get("time_sig") or "4/4"))
                    cur_b += float(Decimal(str(cn.payload.get("length_bars", 4)))) * bpb

            _expand_concat(node.id)
            return out
        return [{"block_id": "prev_1", "phrase_id": node.id, "start_beat": 0.0}]

    def _ensure_editable_lab_board(self, ctx: Any) -> Node | None:
        """Ensure the active `ƒ Lab` target is a canonical `phrase.arrange` board (auto-promoting preview if needed)."""
        bd = self._active_lab_board()
        if bd is not None and bd.is_derived and getattr(bd.origin, "command", "") == "phrase.arrange":
            return bd
        seed_id = bd.id if bd is not None else None
        base_name = f"{_display_name(bd)} (Board)" if bd is not None else f"Motif Board {len(self._lab_boards()) + 1}"
        # If previewing a nested concat, expand all leaf blocks into the newly created `phrase.arrange` board
        prev_blocks = self._lab_blocks_for_node(bd)
        if bd is not None and len(prev_blocks) > 1:
            res = self.run_command(format_command("phrase.arrange", name=base_name, bars=8), ctx=ctx, toast=False)
            if not res.ok or not res.data.get("node"):
                return None
            new_id = str(res.data["node"]["id"])
            clean_blks = [
                {"block_id": f"b{i + 1}", "phrase_id": str(b["phrase_id"]), "start_beat": float(b.get("start_beat", 0.0))}
                for i, b in enumerate(prev_blocks)
            ]
            self.controller.command_update_procedural_phrase({"node_id": new_id, "params": {"blocks": clean_blks}})
        else:
            res = self.run_command(
                format_command("phrase.arrange", name=base_name, bars=8, seed_phrase=seed_id),
                ctx=ctx,
                toast=False,
            )
            if not res.ok or not res.data.get("node"):
                return None
            new_id = str(res.data["node"]["id"])
        self._lab_board_id = new_id
        self.selected_phrase_id = new_id
        self.focal_node_id = new_id
        return self.controller.graph.get(new_id)

    def _lab_selected_block(self, board: Node | None) -> dict[str, Any] | None:
        blocks = self._lab_blocks_for_node(board)
        if not blocks:
            return None
        if self._lab_selected_block_id:
            found = next((b for b in blocks if str(b.get("block_id")) == self._lab_selected_block_id), None)
            if found is not None:
                return found
        self._lab_selected_block_id = str(blocks[0].get("block_id"))
        return blocks[0]

    def _sync_lab_editors_from_selected_block(self) -> None:
        """Populate inline Chords / Euclidean editors from the selected block's source phrase when applicable."""
        g = self.controller.graph
        bd = self._active_lab_board()
        blk = self._lab_selected_block(bd)
        if blk is None:
            return
        spid = str(blk.get("phrase_id") or "")
        if not spid or spid not in g:
            return
        src = g.get(spid)
        if not src.is_derived or src.origin is None or not hasattr(src.origin, "command"):
            return
        cmd = str(src.origin.command)
        if cmd == "phrase.chords":
            pid_txt = src.origin.inputs.get("progression", ("",))[0]
            if pid_txt and pid_txt in g:
                self._lab_chd_prog = g.get(pid_txt).as_text()
            raw_b_p = src.origin.params.get("bars", "auto")
            if raw_b_p is None or (isinstance(raw_b_p, str) and raw_b_p.strip().lower() in ("", "auto", "none")):
                self._lab_chd_bars = "auto"
            else:
                self._lab_chd_bars = f"{float(raw_b_p):g}"
            self._lab_chd_oct = str(int(src.origin.params.get("octave", 3)))
            self._lab_chd_voicing = str(src.origin.params.get("voicing", "close"))
            self._lab_chd_gate = f"{float(src.origin.params.get('gate', 0.95)):g}"
        elif cmd == "phrase.euclidean":
            for ek, attr in (("k", "_lab_euc_k"), ("n", "_lab_euc_n"), ("rot", "_lab_euc_rot")):
                nid = src.origin.inputs.get(ek, ("",))[0]
                if nid and nid in g:
                    setattr(self, attr, str(int(g.get(nid).as_decimal())))
            self._lab_euc_step = f"{float(src.origin.params.get('step_beats', 0.5)):g}"
            self._lab_euc_bars = f"{float(src.origin.params.get('bars', 2)):g}"
            self._lab_euc_pitch = str(int(src.origin.params.get("pitch", 60)))

    def _lab_vscroll_from_local_y(self, ctx: Any, ly: float) -> None:
        bout = self._lab_board_out
        if bout is None or bout.grid_h <= 1.0:
            return
        min_top = LAB_MIN_PITCH + bout.visible_rows - 1
        span = max(1, LAB_MAX_PITCH - min_top)
        full_rows = max(1, LAB_MAX_PITCH - LAB_MIN_PITCH + 1)
        thumb_h = max(24.0, (bout.grid_h - 4.0) * min(1.0, bout.visible_rows / float(full_rows)))
        travel = max(1.0, (bout.grid_h - 4.0) - thumb_h)
        frac = max(0.0, min(1.0, (ly - 2.0 - thumb_h * 0.5) / travel))
        new_top = int(round(LAB_MAX_PITCH - frac * span))
        new_top = max(min_top, min(LAB_MAX_PITCH, new_top))
        if new_top != self._lab_top_pitch:
            self._lab_top_pitch = new_top
            self._render_studio(ctx)

    def _lab_hscroll_from_local_x(self, ctx: Any, lx: float) -> None:
        bout = self._lab_board_out
        if bout is None or bout.grid_w <= 1.0:
            return
        vis_b = bout.grid_w / max(10.0, bout.px_per_beat)
        max_left = max(0.0, bout.total_beats - vis_b)
        if max_left <= 1e-6:
            if self._lab_left_beat != 0.0:
                self._lab_left_beat = 0.0
                self._render_studio(ctx)
            return
        thumb_w = max(28.0, (bout.grid_w - 4.0) * min(1.0, vis_b / max(0.01, bout.total_beats)))
        travel = max(1.0, (bout.grid_w - 4.0) - thumb_w)
        frac = max(0.0, min(1.0, (lx - 2.0 - thumb_w * 0.5) / travel))
        new_left = round(frac * max_left, 2)
        if abs(new_left - self._lab_left_beat) >= 0.01:
            self._lab_left_beat = new_left
            self._render_studio(ctx)

    def _update_lab_cut_hover(self, ctx: Any, ev: dict[str, Any]) -> None:
        """Track snapped cut-line beat & hovered block while the interactive `✂ Cut` tool is active."""
        bout = self._lab_board_out
        if bout is None:
            return
        scr = ev.get("screen") or [0.0, 0.0]
        sx, sy = float(scr[0]), float(scr[1])
        raw_beat = bout.left_beat + (sx - bout.grid_x) / max(10.0, bout.px_per_beat)
        mods = ev.get("modifiers") or {}
        snap = 0.25 if mods.get("alt") else max(0.25, float(self._lab_snap_beats))
        snapped = max(0.0, round(raw_beat / snap) * snap)
        hov_id: str | None = None
        for b in reversed(bout.blocks):
            if b.x <= sx <= b.x + b.w and b.y <= sy <= b.y + b.h:
                hov_id = b.block_id
                break
        if snapped != self._lab_cut_hover_beat or hov_id != self._lab_cut_hover_block_id:
            self._lab_cut_hover_beat = snapped
            self._lab_cut_hover_block_id = hov_id
            self._render_studio(ctx)

    def _handle_lab_board_pointer_down(self, ctx: Any, ev: dict[str, Any], btn: str, sx: float, sy: float) -> None:
        bout = self._lab_board_out
        if bout is None:
            return
        hit: MotifBlockHit | None = None
        for b in reversed(bout.blocks):
            if b.x <= sx <= b.x + b.w and b.y <= sy <= b.y + b.h:
                hit = b
                break
        if hit is None:
            if btn == "left":
                self._lab_selected_block_id = None
                self._render_studio(ctx)
            return

        if btn == "right":
            self._lab_selected_block_id = hit.block_id
            self._sync_lab_editors_from_selected_block()
            if hit.phrase_id in self.controller.graph:
                self.open_context_menu(hit.phrase_id, sx, sy)
            self._render_studio(ctx)
            return

        if btn != "left":
            return

        # Interactive `✂ Cut` tool: click anywhere inside a block to slice it at the exact snapped beat!
        if self._lab_tool == "cut":
            bd = self._active_lab_board()
            is_native = bd is not None and bd.is_derived and getattr(bd.origin, "command", "") == "phrase.arrange"
            if not is_native:
                bd = self._ensure_editable_lab_board(ctx)
                if bd is None:
                    return
                new_blks = self._lab_blocks_for_node(bd)
                matched = next((b for b in new_blks if str(b.get("phrase_id")) == hit.phrase_id and abs(float(b.get("start_beat", 0.0)) - hit.start_beat) < 0.1), None)
                if matched is None and new_blks:
                    matched = new_blks[0]
                if matched is None:
                    return
                blk_id = str(matched["block_id"])
            else:
                blk_id = hit.block_id
            raw_b = bout.left_beat + (sx - bout.grid_x) / max(10.0, bout.px_per_beat)
            mods = ev.get("modifiers") or {}
            snap = 0.25 if mods.get("alt") else max(0.25, float(self._lab_snap_beats))
            cut_b = max(0.0, round(raw_b / snap) * snap)
            # If snapped beat falls on the edge, fall back to fine 0.25-beat snap inside block
            if not (hit.start_beat + 0.125 < cut_b < hit.start_beat + hit.dur_beats - 0.125):
                cut_b = round(raw_b * 4.0) / 4.0
            if hit.start_beat + 0.125 < cut_b < hit.start_beat + hit.dur_beats - 0.125:
                res = self.run_command(
                    format_command("lab.split_block", bd.id, block_id=blk_id, beat=round(cut_b, 4)),
                    ctx=ctx,
                    toast=True,
                )
                if res.ok and res.data.get("right_block_id"):
                    self._lab_selected_block_id = str(res.data["right_block_id"])
                    self._sync_lab_editors_from_selected_block()
            else:
                self._lab_selected_block_id = blk_id
                self._render_studio(ctx)
            return

        now_ts = time.monotonic()
        is_dbl = (self._lab_last_click_blk == hit.block_id) and ((now_ts - self._lab_last_click_ts) < 0.38)
        self._lab_last_click_blk = hit.block_id
        self._lab_last_click_ts = now_ts
        self._lab_selected_block_id = hit.block_id
        self._lab_fx_scroll = 0
        self._sync_lab_editors_from_selected_block()

        if is_dbl and hit.phrase_id in self.controller.graph:
            self.run_command(format_command("view.focus", hit.phrase_id, open_editor=True), ctx=ctx, toast=False)
            return

        bd = self._active_lab_board()
        is_native = bd is not None and bd.is_derived and getattr(bd.origin, "command", "") == "phrase.arrange"
        if not is_native:
            bd = self._ensure_editable_lab_board(ctx)
            if bd is None:
                return
            new_blks = self._lab_blocks_for_node(bd)
            matched = next((b for b in new_blks if str(b.get("phrase_id")) == hit.phrase_id and abs(float(b.get("start_beat", 0.0)) - hit.start_beat) < 0.1), None)
            if matched is None and new_blks:
                matched = new_blks[0]
            if matched is None:
                return
            blk_id = str(matched["block_id"])
            self._lab_selected_block_id = blk_id
        else:
            blk_id = hit.block_id

        mods = ev.get("modifiers") or {}
        if mods.get("alt"):
            res = self.run_command(format_command("lab.dup_block", bd.id, block_id=blk_id, beat=hit.start_beat), ctx=ctx, toast=False)
            if res.ok and res.data.get("block_id"):
                blk_id = str(res.data["block_id"])
                self._lab_selected_block_id = blk_id

        if hit.w >= 26.0 and (sx - hit.x) <= LAB_TRIM_EDGE_PX:
            mode = "trim_left"
        elif hit.w >= 26.0 and (hit.x + hit.w - sx) <= LAB_TRIM_EDGE_PX:
            mode = "trim_right"
        else:
            mode = "move"

        loc = ev.get("local") or [sx - bout.grid_x, sy - bout.grid_y]
        lx = float(loc[0]) if isinstance(loc, list) and len(loc) >= 1 else (sx - bout.grid_x)
        ly = float(loc[1]) if isinstance(loc, list) and len(loc) >= 2 else (sy - bout.grid_y)
        self._lab_drag = {
            "board_id": bd.id,
            "block_id": blk_id,
            "mode": mode,
            "start_lx": lx,
            "start_ly": ly,
            "orig_beat": hit.start_beat,
            "orig_tr": hit.transpose,
            "orig_dia": hit.diatonic_shift,
            "orig_ts": hit.trim_start_beats,
            "orig_te": hit.trim_end_beats,
            "src_total": hit.src_total_beats,
            "time_scale": hit.time_scale,
            "last_beat": hit.start_beat,
            "last_tr": hit.transpose,
            "last_dia": hit.diatonic_shift,
            "last_ts": hit.trim_start_beats,
            "last_te": hit.trim_end_beats,
        }
        self._render_studio(ctx)

    def _handle_lab_board_pointer_move(self, ctx: Any, ev: dict[str, Any]) -> None:
        drag = self._lab_drag
        bout = self._lab_board_out
        if drag is None or bout is None:
            return
        loc = ev.get("local")
        if not isinstance(loc, list) or len(loc) < 2:
            return
        lx, ly = float(loc[0]), float(loc[1])
        dx_beats = (lx - float(drag["start_lx"])) / max(10.0, bout.px_per_beat)
        snap = max(0.25, float(self._lab_snap_beats))
        bid = str(drag["board_id"])
        blk_id = str(drag["block_id"])
        mode = str(drag["mode"])

        if mode == "move":
            new_b = max(0.0, round((float(drag["orig_beat"]) + dx_beats) / snap) * snap)
            dy_rows = int(round((float(drag["start_ly"]) - ly) / max(4.0, bout.row_h)))
            mods = ev.get("modifiers") or {}
            use_dia = (self._lab_pitch_mode == "diatonic") ^ bool(mods.get("shift"))
            if use_dia:
                dia_steps = int(round(dy_rows * (7.0 / 12.0)))
                new_tr = int(drag["orig_tr"])
                new_dia = max(-14, min(14, int(drag["orig_dia"]) + dia_steps))
            else:
                new_tr = max(-36, min(36, int(drag["orig_tr"]) + dy_rows))
                new_dia = int(drag["orig_dia"])

            if (
                abs(new_b - float(drag["last_beat"])) > 1e-4
                or new_tr != int(drag["last_tr"])
                or new_dia != int(drag["last_dia"])
            ):
                drag["last_beat"] = new_b
                drag["last_tr"] = new_tr
                drag["last_dia"] = new_dia
                self.run_command(
                    format_command(
                        "lab.update_block",
                        bid,
                        block_id=blk_id,
                        beat=round(new_b, 4),
                        transpose=new_tr,
                        diatonic_shift=new_dia,
                    ),
                    ctx=ctx,
                    toast=False,
                )
        elif mode == "trim_right":
            t_sc = max(0.125, float(drag["time_scale"]))
            orig_dur = max(0.25, (float(drag["orig_te"]) - float(drag["orig_ts"])) * t_sc)
            new_dur = max(snap, round((orig_dur + dx_beats) / snap) * snap)
            new_te = min(float(drag["src_total"]), round(float(drag["orig_ts"]) + new_dur / t_sc, 4))
            if new_te > float(drag["orig_ts"]) + 0.125 and abs(new_te - float(drag["last_te"])) > 1e-4:
                drag["last_te"] = new_te
                self.run_command(
                    format_command("lab.update_block", bid, block_id=blk_id, trim_end=new_te),
                    ctx=ctx,
                    toast=False,
                )
        elif mode == "trim_left":
            t_sc = max(0.125, float(drag["time_scale"]))
            snapped_dx = round(dx_beats / snap) * snap
            new_ts = max(0.0, min(float(drag["orig_te"]) - 0.5 / t_sc, round(float(drag["orig_ts"]) + snapped_dx / t_sc, 4)))
            eff_dx = (new_ts - float(drag["orig_ts"])) * t_sc
            new_b = max(0.0, round(float(drag["orig_beat"]) + eff_dx, 4))
            if abs(new_ts - float(drag["last_ts"])) > 1e-4:
                drag["last_ts"] = new_ts
                drag["last_beat"] = new_b
                self.run_command(
                    format_command("lab.update_block", bid, block_id=blk_id, beat=new_b, trim_start=new_ts),
                    ctx=ctx,
                    toast=False,
                )

    def _lab_rhythm_phrase_candidates(self, board: Node | None) -> list[Node]:
        """Return cycle-safe candidate phrases for `rhythm` FX modules (Euclidean phrases sorted first)."""
        g = self.controller.graph
        disallowed: set[str] = set()
        if board is not None and board.is_derived and getattr(board.origin, "command", "") == "phrase.arrange":
            disallowed = {board.id} | set(g.downstream(board.id, recursive=True))
        cands = [p for p in self._phrases() if p.id not in disallowed]
        cands.sort(key=lambda p: (0 if (p.is_derived and getattr(p.origin, "command", "") == "phrase.euclidean") else 1, p.id))
        return cands

    def _lab_chord_phrase_candidates(self, board: Node | None) -> list[Node]:
        """Return cycle-safe candidate phrases for `follow_chords` FX modules (`phrase.chords` sorted first)."""
        g = self.controller.graph
        disallowed: set[str] = set()
        if board is not None and board.is_derived and getattr(board.origin, "command", "") == "phrase.arrange":
            disallowed = {board.id} | set(g.downstream(board.id, recursive=True))
        cands = [p for p in self._phrases() if p.id not in disallowed]
        cands.sort(key=lambda p: (0 if (p.is_derived and getattr(p.origin, "command", "") == "phrase.chords") else 1, p.id))
        return cands

    def _wire_phrase_lab_handlers(self, nb: Any) -> None:
        """Register CommandBus handlers for the focused `ƒ Lab` Motif Board (`SPEC-035` + `SPEC-036`)."""

        def _update_sel_block(ctx: Any, **kw: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            if bd is None:
                return
            blk = self._lab_selected_block(bd)
            if blk is None:
                return
            self.run_command(
                format_command("lab.update_block", bd.id, block_id=str(blk["block_id"]), **kw),
                ctx=ctx,
                toast=False,
            )

        def _add_fx_to_sel(ctx: Any, kind: str, **kw: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            blk = self._lab_selected_block(bd)
            if bd is None or blk is None:
                ctx.toast("Select a Motif Block first")
                return
            if kind == "rhythm" and not kw.get("phrase_id"):
                cands = self._lab_rhythm_phrase_candidates(bd)
                if cands:
                    kw["phrase_id"] = cands[0].id
            if kind == "follow_chords" and not kw.get("phrase_id"):
                cands = self._lab_chord_phrase_candidates(bd)
                if cands:
                    kw["phrase_id"] = cands[0].id
            if kind == "punch" and not kw.get("phrase_id"):
                cands = self._lab_rhythm_phrase_candidates(bd)
                if cands:
                    kw["phrase_id"] = cands[0].id
            res = self.run_command(
                format_command("lab.fx_add", bd.id, block_id=str(blk["block_id"]), kind=kind, **kw),
                ctx=ctx,
                toast=False,
            )
            if res.ok:
                self._lab_right_tab = "fx"
                new_blk = self._lab_selected_block(self._active_lab_board())
                n_fx = len((new_blk or {}).get("fx") or ())
                if n_fx > 4:
                    self._lab_fx_scroll = n_fx - 4
                self._render_studio(ctx)

        def _slot_fx_context(slot_i: int) -> tuple[Node | None, dict[str, Any] | None, dict[str, Any] | None]:
            bd = self._active_lab_board()
            blk = self._lab_selected_block(bd)
            if bd is None or blk is None:
                return None, None, None
            fx_list = list(blk.get("fx") or ())
            idx = self._lab_fx_scroll + slot_i
            if idx < 0 or idx >= len(fx_list):
                return bd, blk, None
            return bd, blk, fx_list[idx]

        @nb.on_change("lab_board_sel")
        def _on_lab_board_sel(ctx: Any) -> None:
            nid = str(ctx.value("lab_board_sel")).strip()
            if nid and nid in self.controller.graph:
                self._lab_board_id = nid
                self.selected_phrase_id = nid
                self.focal_node_id = nid
                self._lab_selected_block_id = None
                self._lab_left_beat = 0.0
                self._lab_fx_scroll = 0
                self._render_studio(ctx)

        @nb.on_change("lab_board_rename")
        def _on_lab_board_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            bd = self._active_lab_board()
            val = str(ev.get("value", "")).strip()
            if bd is not None and val and val != _display_name(bd):
                self.run_command(format_command("node.rename", bd.id, val), ctx=ctx)

        @nb.on_click("btn_lab_new_board")
        def _on_lab_new_board(ctx: Any) -> None:
            res = self.run_command(format_command("phrase.arrange", bars=8), ctx=ctx)
            if res.ok and res.data.get("node"):
                nid = str(res.data["node"]["id"])
                self._lab_board_id = nid
                self.selected_phrase_id = nid
                self.focal_node_id = nid
                self._lab_selected_block_id = None

        @nb.on_click("btn_lab_tool_select")
        def _on_lab_tool_select(ctx: Any) -> None:
            self._lab_tool = "select"
            self._lab_cut_hover_beat = None
            self._lab_cut_hover_block_id = None
            self._render_studio(ctx)

        @nb.on_click("btn_lab_tool_cut")
        def _on_lab_tool_cut(ctx: Any) -> None:
            self._lab_tool = "select" if self._lab_tool == "cut" else "cut"
            self._lab_cut_hover_beat = None
            self._lab_cut_hover_block_id = None
            self._render_studio(ctx)

        @nb.on_click("btn_lab_pitch_mode")
        def _on_lab_pitch_mode(ctx: Any) -> None:
            self._lab_pitch_mode = "diatonic" if self._lab_pitch_mode == "chromatic" else "chromatic"
            self._render_studio(ctx)

        @nb.on_change("lab_snap_sel")
        def _on_lab_snap_sel(ctx: Any) -> None:
            try:
                self._lab_snap_beats = max(0.25, float(ctx.value("lab_snap_sel")))
            except ValueError:
                pass
            self._render_studio(ctx)

        @nb.on_click("btn_lab_bars_dec")
        def _on_lab_bars_dec(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            if bd is not None:
                cur = int(round(float(Decimal(str(bd.payload.get("length_bars", 8))))))
                self.run_command(format_command("lab.set_bars", bd.id, bars=max(1, cur - 1)), ctx=ctx, toast=False)

        @nb.on_click("btn_lab_bars_inc")
        def _on_lab_bars_inc(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            if bd is not None:
                cur = int(round(float(Decimal(str(bd.payload.get("length_bars", 8))))))
                self.run_command(format_command("lab.set_bars", bd.id, bars=min(128, cur + 2)), ctx=ctx, toast=False)

        @nb.on_click("btn_lab_zoom_out")
        def _on_lab_zoom_out(ctx: Any) -> None:
            self._lab_px_per_beat = max(14.0, round(self._lab_px_per_beat * 0.82, 1))
            self._render_studio(ctx)

        @nb.on_click("btn_lab_zoom_in")
        def _on_lab_zoom_in(ctx: Any) -> None:
            self._lab_px_per_beat = min(96.0, round(self._lab_px_per_beat * 1.22, 1))
            self._render_studio(ctx)

        @nb.on_click("btn_lab_play_board")
        def _on_lab_play_board(ctx: Any) -> None:
            bd = self._active_lab_board()
            if bd is not None:
                if bd.is_derived and self.controller.graph.is_stale(bd.id) and str(getattr(bd.origin, "command", "")).startswith("phrase."):
                    self.controller.runner.recompute_all_stale(self.controller.graph, target_ids=[bd.id])
                    self.controller._save()
                was_same = self.is_playing and self.play_mode == "melody" and self.selected_phrase_id == bd.id
                self.selected_phrase_id = bd.id
                self.focal_node_id = bd.id
                if was_same:
                    self.stop_playback()
                else:
                    self._start_playback(mode="melody")
                self._render_studio(ctx)

        @nb.on_change("lab_pal_search")
        def _on_lab_pal_search(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_pal_search = str(ev.get("value", ""))
            self._lab_pal_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_lab_new_phrase")
        def _on_lab_new_phrase(ctx: Any) -> None:
            res = self.run_command("phrase.create bars=4", ctx=ctx)
            if res.ok and res.data.get("node"):
                self.run_command(format_command("view.focus", str(res.data["node"]["id"]), open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_lab_new_chords")
        def _on_lab_new_chords(ctx: Any) -> None:
            self._lab_right_tab = "chords"
            self._sync_lab_editors_from_selected_block()
            self._render_studio(ctx)

        @nb.on_click("btn_lab_new_euclid")
        def _on_lab_new_euclid(ctx: Any) -> None:
            self._lab_right_tab = "euclid"
            self._sync_lab_editors_from_selected_block()
            self._render_studio(ctx)

        @nb.on_click("btn_lab_tab_fx")
        def _on_lab_tab_fx(ctx: Any) -> None:
            self._lab_right_tab = "fx"
            self._render_studio(ctx)

        @nb.on_click("btn_lab_tab_chords")
        def _on_lab_tab_chords(ctx: Any) -> None:
            self._lab_right_tab = "chords"
            self._sync_lab_editors_from_selected_block()
            self._render_studio(ctx)

        @nb.on_click("btn_lab_tab_euclid")
        def _on_lab_tab_euclid(ctx: Any) -> None:
            self._lab_right_tab = "euclid"
            self._sync_lab_editors_from_selected_block()
            self._render_studio(ctx)

        # --- Bottom Quick Strip Handlers ---

        @nb.on_click("btn_lab_blk_dup")
        def _on_lab_blk_dup(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            blk = self._lab_selected_block(bd)
            if bd is not None and blk is not None:
                res = self.run_command(format_command("lab.dup_block", bd.id, block_id=str(blk["block_id"])), ctx=ctx)
                if res.ok and res.data.get("block_id"):
                    self._lab_selected_block_id = str(res.data["block_id"])

        def _make_blk_pitch(delta_semi: int) -> Any:
            def _h(ctx: Any) -> None:
                bd = self._ensure_editable_lab_board(ctx)
                blk = self._lab_selected_block(bd)
                if bd is None or blk is None:
                    return
                if self._lab_pitch_mode == "diatonic" and abs(delta_semi) == 1:
                    cur = int(blk.get("diatonic_shift", 0) or 0)
                    _update_sel_block(ctx, diatonic_shift=cur + delta_semi)
                else:
                    cur = int(blk.get("transpose", 0) or 0)
                    _update_sel_block(ctx, transpose=cur + delta_semi)
            return _h

        nb.on_click("btn_lab_blk_dn1")(_make_blk_pitch(-1))
        nb.on_click("btn_lab_blk_up1")(_make_blk_pitch(1))
        nb.on_click("btn_lab_blk_dn12")(_make_blk_pitch(-12))
        nb.on_click("btn_lab_blk_up12")(_make_blk_pitch(12))

        @nb.on_click("btn_lab_blk_mute")
        def _on_lab_blk_mute(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            blk = self._lab_selected_block(bd)
            if blk is not None:
                _update_sel_block(ctx, mute=not bool(blk.get("mute", False)))

        @nb.on_click("btn_lab_blk_src")
        def _on_lab_blk_src(ctx: Any) -> None:
            bd = self._active_lab_board()
            blk = self._lab_selected_block(bd)
            if blk is not None and str(blk.get("phrase_id")) in self.controller.graph:
                self.run_command(format_command("view.focus", str(blk["phrase_id"]), open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_lab_blk_del")
        def _on_lab_blk_del(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            blk = self._lab_selected_block(bd)
            if bd is not None and blk is not None:
                self.run_command(format_command("lab.delete_block", bd.id, block_id=str(blk["block_id"])), ctx=ctx)
                self._lab_selected_block_id = None

        # --- Stackable Block FX Rack Handlers (`SPEC-036`) ---

        @nb.on_change("lab_fx_add_kind")
        def _on_lab_fx_add_kind(ctx: Any) -> None:
            self._lab_fx_add_kind = str(ctx.value("lab_fx_add_kind")).strip().lower() or "voicing"

        @nb.on_click("btn_lab_fx_add")
        def _on_lab_fx_add(ctx: Any) -> None:
            _add_fx_to_sel(ctx, self._lab_fx_add_kind)

        @nb.on_click("btn_lab_qfx_open")
        def _on_lab_qfx_open(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "voicing", shape="open", octaves="0")

        @nb.on_click("btn_lab_qfx_oct")
        def _on_lab_qfx_oct(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "voicing", shape="keep", octaves="-1,0")

        @nb.on_click("btn_lab_qfx_arp")
        def _on_lab_qfx_arp(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "arp", pattern="up", rate=0.5, octaves=1)

        @nb.on_click("btn_lab_qfx_rhy")
        def _on_lab_qfx_rhy(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "rhythm", mode="chord")

        @nb.on_click("btn_lab_qfx_harm")
        def _on_lab_qfx_harm(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "harmonize", degree=3, include_source=True)

        @nb.on_click("btn_lab_qfx_swg")
        def _on_lab_qfx_swg(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "swing", amount=0.667, grid_beats=0.5)

        @nb.on_click("btn_lab_fx_scroll_up")
        def _on_lab_fx_scroll_up(ctx: Any) -> None:
            self._lab_fx_scroll = max(0, self._lab_fx_scroll - 1)
            self._render_studio(ctx)

        @nb.on_click("btn_lab_fx_scroll_dn")
        def _on_lab_fx_scroll_dn(ctx: Any) -> None:
            self._lab_fx_scroll += 1
            self._render_studio(ctx)

        for _si in range(8):
            def _make_fx_slot_handlers(slot_i: int) -> None:
                @nb.on_click(f"btn_lab_fx_tog_{slot_i}")
                def _on_tog(ctx: Any) -> None:
                    bd, blk, mod = _slot_fx_context(slot_i)
                    if bd is not None and blk is not None and mod is not None:
                        bd = self._ensure_editable_lab_board(ctx) or bd
                        self.run_command(
                            format_command("lab.fx_update", bd.id, block_id=str(blk["block_id"]), fx_id=str(mod["id"]), enabled=not bool(mod.get("enabled", True))),
                            ctx=ctx, toast=False,
                        )

                @nb.on_click(f"btn_lab_fx_up_{slot_i}")
                def _on_up(ctx: Any) -> None:
                    bd, blk, mod = _slot_fx_context(slot_i)
                    if bd is not None and blk is not None and mod is not None:
                        bd = self._ensure_editable_lab_board(ctx) or bd
                        self.run_command(
                            format_command("lab.fx_move", bd.id, block_id=str(blk["block_id"]), fx_id=str(mod["id"]), dir="up"),
                            ctx=ctx, toast=False,
                        )

                @nb.on_click(f"btn_lab_fx_dn_{slot_i}")
                def _on_dn(ctx: Any) -> None:
                    bd, blk, mod = _slot_fx_context(slot_i)
                    if bd is not None and blk is not None and mod is not None:
                        bd = self._ensure_editable_lab_board(ctx) or bd
                        self.run_command(
                            format_command("lab.fx_move", bd.id, block_id=str(blk["block_id"]), fx_id=str(mod["id"]), dir="down"),
                            ctx=ctx, toast=False,
                        )

                @nb.on_click(f"btn_lab_fx_del_{slot_i}")
                def _on_del(ctx: Any) -> None:
                    bd, blk, mod = _slot_fx_context(slot_i)
                    if bd is not None and blk is not None and mod is not None:
                        bd = self._ensure_editable_lab_board(ctx) or bd
                        self.run_command(
                            format_command("lab.fx_delete", bd.id, block_id=str(blk["block_id"]), fx_id=str(mod["id"])),
                            ctx=ctx, toast=False,
                        )

                def _make_sel_handler(p_idx: int) -> Any:
                    wid = f"lab_fx_sel{p_idx}_{slot_i}"

                    def _on_sel(ctx: Any) -> None:
                        bd, blk, mod = _slot_fx_context(slot_i)
                        if bd is None or blk is None or mod is None:
                            return
                        val = str(ctx.value(wid)).strip()
                        mk = str(mod["kind"])
                        kw_u: dict[str, Any] = {}
                        if mk == "voicing":
                            if p_idx == 1:
                                kw_u["shape"] = val
                            elif p_idx == 2:
                                kw_u["octaves"] = val
                            elif p_idx == 3:
                                kw_u["bass_oct"] = int(val)
                            elif p_idx == 4:
                                kw_u["top_oct"] = int(val)
                        elif mk == "arp":
                            if p_idx == 1:
                                kw_u["pattern"] = val
                            elif p_idx == 2:
                                kw_u["rate"] = float(val)
                            elif p_idx == 3:
                                kw_u["octaves"] = int(val)
                            elif p_idx == 4:
                                kw_u["gate"] = float(val)
                        elif mk == "rhythm":
                            if p_idx == 1:
                                kw_u["phrase_id"] = val
                            elif p_idx == 2:
                                kw_u["mode"] = val
                        elif mk == "swing":
                            if p_idx == 1:
                                kw_u["amount"] = float(val)
                            elif p_idx == 2:
                                kw_u["grid_beats"] = float(val)
                        elif mk == "follow_chords":
                            if p_idx == 1:
                                kw_u["phrase_id"] = val
                            elif p_idx == 2:
                                kw_u["mode"] = val
                        elif mk == "punch":
                            if p_idx == 1:
                                kw_u["phrase_id"] = val
                            elif p_idx == 2:
                                kw_u["every_bars"] = float(val)
                            elif p_idx == 3:
                                kw_u["at_beat"] = float(val)
                            elif p_idx == 4:
                                w_s, m_s = val.split(":", 1)
                                kw_u["window_beats"] = float(w_s)
                                kw_u["mode"] = m_s
                        elif mk == "harmonize":
                            if p_idx == 1:
                                kw_u["degree"] = int(val)
                            elif p_idx == 2:
                                kw_u["include_source"] = val == "layer"
                        elif mk == "invert":
                            if p_idx == 1:
                                kw_u["diatonic"] = val == "diatonic"
                        elif mk == "time_scale":
                            if p_idx == 1:
                                kw_u["factor"] = float(val)
                        elif mk == "repeat":
                            if p_idx == 1:
                                kw_u["times"] = int(val)
                        elif mk == "humanize":
                            if p_idx == 1:
                                parts = val.split(",")
                                kw_u["timing"] = float(parts[0])
                                kw_u["vel"] = int(parts[1])
                            elif p_idx == 2:
                                kw_u["seed"] = int(val)
                        elif mk == "transpose":
                            if p_idx == 1:
                                kw_u["semitones"] = int(val)
                            elif p_idx == 2:
                                kw_u["diatonic"] = int(val)
                        if kw_u:
                            bd = self._ensure_editable_lab_board(ctx) or bd
                            self.run_command(
                                format_command("lab.fx_update", bd.id, block_id=str(blk["block_id"]), fx_id=str(mod["id"]), **kw_u),
                                ctx=ctx, toast=False,
                            )

                    return _on_sel

                for _pi in (1, 2, 3, 4):
                    nb.on_change(f"lab_fx_sel{_pi}_{slot_i}")(_make_sel_handler(_pi))

            _make_fx_slot_handlers(_si)

        # --- Inline Chords Editor Handlers (`SPEC-036`) ---

        @nb.on_change("lab_chd_prog")
        def _on_lab_chd_prog(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_chd_prog = str(ev.get("value", ""))
            self._render_studio(ctx)

        @nb.on_change("lab_chd_bars")
        def _on_lab_chd_bars(ctx: Any) -> None:
            self._lab_chd_bars = str(ctx.value("lab_chd_bars"))

        @nb.on_change("lab_chd_oct")
        def _on_lab_chd_oct(ctx: Any) -> None:
            self._lab_chd_oct = str(ctx.value("lab_chd_oct"))

        @nb.on_change("lab_chd_voicing")
        def _on_lab_chd_voicing(ctx: Any) -> None:
            self._lab_chd_voicing = str(ctx.value("lab_chd_voicing"))

        @nb.on_change("lab_chd_gate")
        def _on_lab_chd_gate(ctx: Any) -> None:
            self._lab_chd_gate = str(ctx.value("lab_chd_gate"))

        for _p_idx, _pid_btn in enumerate(("btn_lab_chd_p1", "btn_lab_chd_p2", "btn_lab_chd_p3")):
            def _make_chd_preset(idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    presets = chord_presets_for_key(self._get_key())
                    self._lab_chd_prog = presets[idx][1]
                    self._render_studio(ctx)
                return _h
            nb.on_click(_pid_btn)(_make_chd_preset(_p_idx))

        @nb.on_click("btn_lab_chd_create")
        def _on_lab_chd_create(ctx: Any) -> None:
            prog = self._lab_chd_prog.strip() or chord_presets_for_key(self._get_key())[0][1]
            raw_b = (self._lab_chd_bars or "auto").strip().lower()
            bars_v: float | str = "auto" if raw_b in ("", "auto", "none") else float(raw_b)
            oct_v = int(self._lab_chd_oct or "3")
            gate_v = float(self._lab_chd_gate or "0.95")
            res = self.run_command(
                format_command("phrase.chords", prog, bars=bars_v, octave=oct_v, voicing=self._lab_chd_voicing, gate=gate_v),
                ctx=ctx,
            )
            if res.ok and res.data.get("node"):
                pid = str(res.data["node"]["id"])
                bd = self._ensure_editable_lab_board(ctx)
                if bd is not None and pid != bd.id:
                    r2 = self.run_command(format_command("lab.add_block", bd.id, phrase=pid), ctx=ctx)
                    if r2.ok and r2.data.get("block_id"):
                        self._lab_selected_block_id = str(r2.data["block_id"])
                        self._lab_right_tab = "fx"
                        self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_update")
        def _on_lab_chd_update(ctx: Any) -> None:
            bd = self._active_lab_board()
            blk = self._lab_selected_block(bd)
            if blk is None:
                return
            spid = str(blk.get("phrase_id") or "")
            if spid not in self.controller.graph:
                return
            src = self.controller.graph.get(spid)
            if not (src.is_derived and getattr(src.origin, "command", "") == "phrase.chords"):
                ctx.toast("Selected block source is not a Chord phrase")
                return
            prog = self._lab_chd_prog.strip() or chord_presets_for_key(self._get_key())[0][1]
            raw_b = (self._lab_chd_bars or "auto").strip().lower()
            bars_v: float | str = "auto" if raw_b in ("", "auto", "none") else float(raw_b)
            self.run_command(
                format_command(
                    "phrase.edit_derivation",
                    spid,
                    progression=prog,
                    bars=bars_v,
                    octave=int(self._lab_chd_oct or "3"),
                    voicing=self._lab_chd_voicing,
                    gate=float(self._lab_chd_gate or "0.95"),
                ),
                ctx=ctx,
            )

        # --- Inline Euclidean Editor Handlers (`SPEC-036`) ---

        @nb.on_change("lab_euc_k")
        def _on_lab_euc_k(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_euc_k = str(ev.get("value", ""))
            self._render_studio(ctx)

        @nb.on_change("lab_euc_n")
        def _on_lab_euc_n(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_euc_n = str(ev.get("value", ""))
            self._render_studio(ctx)

        @nb.on_change("lab_euc_rot")
        def _on_lab_euc_rot(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_euc_rot = str(ev.get("value", ""))
            self._render_studio(ctx)

        @nb.on_change("lab_euc_step")
        def _on_lab_euc_step(ctx: Any) -> None:
            self._lab_euc_step = str(ctx.value("lab_euc_step"))

        @nb.on_change("lab_euc_bars")
        def _on_lab_euc_bars(ctx: Any) -> None:
            self._lab_euc_bars = str(ctx.value("lab_euc_bars"))

        @nb.on_change("lab_euc_pitch")
        def _on_lab_euc_pitch(ctx: Any) -> None:
            self._lab_euc_pitch = str(ctx.value("lab_euc_pitch"))

        def _parse_euc_params() -> tuple[int, int, int, float, float, int]:
            try:
                k_v = max(1, min(32, int(self._lab_euc_k.strip() or "5")))
            except ValueError:
                k_v = 5
            try:
                n_v = max(1, min(32, int(self._lab_euc_n.strip() or "8")))
            except ValueError:
                n_v = 8
            k_v = min(k_v, n_v)
            try:
                r_v = int(self._lab_euc_rot.strip() or "0") % max(1, n_v)
            except ValueError:
                r_v = 0
            st_v = float(self._lab_euc_step or "0.5")
            br_v = float(self._lab_euc_bars or "2")
            pt_v = int(self._lab_euc_pitch or "60")
            return k_v, n_v, r_v, st_v, br_v, pt_v

        @nb.on_click("btn_lab_euc_create")
        def _on_lab_euc_create(ctx: Any) -> None:
            k_v, n_v, r_v, st_v, br_v, pt_v = _parse_euc_params()
            res = self.run_command(
                format_command("phrase.euclidean", k_v, n_v, rot=r_v, step=st_v, bars=br_v, pitch=pt_v),
                ctx=ctx,
            )
            if res.ok and res.data.get("node"):
                pid = str(res.data["node"]["id"])
                bd = self._ensure_editable_lab_board(ctx)
                if bd is not None and pid != bd.id:
                    r2 = self.run_command(format_command("lab.add_block", bd.id, phrase=pid), ctx=ctx)
                    if r2.ok and r2.data.get("block_id"):
                        self._lab_selected_block_id = str(r2.data["block_id"])
                        self._lab_right_tab = "fx"
                        self._render_studio(ctx)

        @nb.on_click("btn_lab_euc_apply")
        def _on_lab_euc_apply(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            blk = self._lab_selected_block(bd)
            if bd is None or blk is None:
                ctx.toast("Select a Motif Block first")
                return
            k_v, n_v, r_v, st_v, br_v, pt_v = _parse_euc_params()
            res = self.run_command(
                format_command("phrase.euclidean", k_v, n_v, rot=r_v, step=st_v, bars=br_v, pitch=pt_v),
                ctx=ctx,
            )
            if res.ok and res.data.get("node"):
                pid = str(res.data["node"]["id"])
                _add_fx_to_sel(ctx, "rhythm", phrase_id=pid, mode="chord")

        @nb.on_click("btn_lab_euc_update")
        def _on_lab_euc_update(ctx: Any) -> None:
            bd = self._active_lab_board()
            blk = self._lab_selected_block(bd)
            if blk is None:
                return
            spid = str(blk.get("phrase_id") or "")
            if spid not in self.controller.graph:
                return
            src = self.controller.graph.get(spid)
            if not (src.is_derived and getattr(src.origin, "command", "") == "phrase.euclidean"):
                ctx.toast("Selected block source is not a Euclidean phrase")
                return
            k_v, n_v, r_v, st_v, br_v, pt_v = _parse_euc_params()
            self.run_command(
                format_command(
                    "phrase.edit_derivation",
                    spid,
                    k=k_v,
                    n=n_v,
                    rot=r_v,
                    step_beats=st_v,
                    bars=br_v,
                    pitch=pt_v,
                ),
                ctx=ctx,
            )

    def _render_phrase_lab(self, ctx: Any, vw: float, vh: float) -> None:
        """Render the focused `ƒ Lab` Piano-Roll Motif Board + Cut Tool + FX Rack & Editors (`SPEC-035` + `SPEC-036`)."""
        from core import bjorklund_pattern

        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph

        cx, cw = 12.0, max(760.0, vw - 24.0)
        board = self._active_lab_board()
        is_native_board = board is not None and board.is_derived and getattr(board.origin, "command", "") == "phrase.arrange"
        blocks = self._lab_blocks_for_node(board)
        sel_blk = self._lab_selected_block(board)

        # 1. Focused Motif Board Toolbar (`y = 52..88`) — NO Revolver Bar here!
        tb_y = 52.0
        tb_h = 36.0
        sc.rounded_rect(
            cx, tb_y, cw, tb_h, corner_radius=7.0,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        by = tb_y + 4.0
        bh = 28.0
        bx = cx + 6.0

        boards_list = self._lab_boards()
        board_opts = [(b.id, self._trunc(f"ƒ {_display_name(b)}", 122.0, 10.0)) for b in boards_list]
        if board is not None and not any(k == board.id for k, _ in board_opts):
            board_opts.insert(0, (board.id, self._trunc(f"♪ {_display_name(board)}", 122.0, 10.0)))
        if not board_opts:
            board_opts = [("", "(No boards)")]
        nb.dropdown("lab_board_sel", "", board_opts, value=board.id if board else "", rect=(bx, by, 152.0, bh))
        bx += 157.0

        nb.text_input(
            "lab_board_rename", "",
            value=_display_name(board) if board else "",
            placeholder="Board name...",
            rect=(bx, by, 108.0, bh),
        )
        bx += 113.0

        nb.button("btn_lab_new_board", "+ Board", accent=C.from_hex(0x0EA5E9), rect=(bx, by, 58.0, bh))
        bx += 66.0

        # Interactive Tool Mode (`↖ Sel` | `✂ Cut` — replaces fixed-midpoint Split!)
        is_cut = self._lab_tool == "cut"
        nb.button("btn_lab_tool_select", "↖ Sel", accent=C.from_hex(0x0284C7 if not is_cut else 0x1E293B), rect=(bx, by, 50.0, bh))
        nb.button("btn_lab_tool_cut", "✂ Cut", accent=C.from_hex(0xD97706 if is_cut else 0x1E293B), rect=(bx + 53.0, by, 54.0, bh))
        bx += 115.0

        is_dia = self._lab_pitch_mode == "diatonic"
        nb.button(
            "btn_lab_pitch_mode",
            "Pitch: Dia (Key)" if is_dia else "Pitch: Chr (st)",
            accent=C.from_hex(0x7C3AED if is_dia else 0x334155),
            rect=(bx, by, 102.0, bh),
        )
        bx += 108.0

        nb.dropdown(
            "lab_snap_sel", "Snap",
            [("0.25", "1/16"), ("0.5", "1/8"), ("1.0", "1/4"), ("2.0", "1/2"), ("4.0", "1/1")],
            value=f"{self._lab_snap_beats}",
            rect=(bx, by, 84.0, bh),
        )
        bx += 90.0

        cur_bars = max(1.0, float(Decimal(str(board.payload.get("length_bars", 8)))) if board else 8.0)
        nb.button("btn_lab_bars_dec", "−b", accent=C.from_hex(0x334155), rect=(bx, by, 26.0, bh))
        sc.text(bx + 30.0, by + 7.0, f"{cur_bars:g}b", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        nb.button("btn_lab_bars_inc", "+b", accent=C.from_hex(0x334155), rect=(bx + 58.0, by, 26.0, bh))
        bx += 90.0

        nb.button("btn_lab_zoom_out", "−", accent=C.from_hex(0x334155), rect=(bx, by, 24.0, bh))
        nb.button("btn_lab_zoom_in", "+", accent=C.from_hex(0x334155), rect=(bx + 27.0, by, 24.0, bh))

        is_pl_bd = self.is_playing and self.play_mode == "melody" and board is not None and self.selected_phrase_id == board.id
        nb.button(
            "btn_lab_play_board",
            "■ Stop" if is_pl_bd else "▶ Play Board",
            accent=C.from_hex(0xEF4444 if is_pl_bd else 0x22C55E),
            rect=(cx + cw - 98.0, by, 92.0, bh),
        )
        mode_hint = "✂ Click block to cut" if is_cut else (f"{len(blocks)} blk" if is_native_board else f"Preview ({len(blocks)} blk)")
        if not self.render_busy:
            sc.text(
                cx + cw - 234.0, by + 7.0,
                mode_hint,
                font_size=9.5, mono=True, color=C.from_hex(0xFBBF24 if (is_cut or not is_native_board) else 0x38BDF8),
            )

        # 2. Three-Column Body (`Left Palette 200px` | `Center Piano-Roll Motif Board` | `Right Inspector 252px`)
        body_y = tb_y + tb_h + 8.0
        body_h = max(260.0, vh - body_y - 48.0)
        pal_w = 200.0
        insp_w = 252.0
        board_x = cx + pal_w + 8.0
        board_w = max(320.0, cw - pal_w - insp_w - 16.0)
        insp_x = board_x + board_w + 8.0

        # --- Left Searchable Motif Palette ---
        sc.rounded_rect(
            cx, body_y, pal_w, body_h, corner_radius=8.0,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x1E293B),
        )
        sc.text(cx + 10.0, body_y + 7.0, "Motif Palette", font_size=10.5, bold=True, color=C.from_hex(0x38BDF8))
        nb.text_input(
            "lab_pal_search", "",
            value=self._lab_pal_search,
            placeholder="Search phrases...",
            rect=(cx + 8.0, body_y + 25.0, pal_w - 16.0, 24.0),
        )
        qb_y = body_y + 54.0
        qb_w = (pal_w - 24.0) / 3.0
        nb.button("btn_lab_new_phrase", "+ Phr", accent=C.from_hex(0x0284C7), rect=(cx + 8.0, qb_y, qb_w, 22.0))
        nb.button("btn_lab_new_chords", "♫ Chd", accent=C.from_hex(0x10B981 if self._lab_right_tab == "chords" else 0x047857), rect=(cx + 12.0 + qb_w, qb_y, qb_w, 22.0))
        nb.button("btn_lab_new_euclid", "◎ Euc", accent=C.from_hex(0xA855F7 if self._lab_right_tab == "euclid" else 0x6D28D9), rect=(cx + 16.0 + qb_w * 2.0, qb_y, qb_w, 22.0))

        q_low = self._lab_pal_search.strip().lower()
        disallowed: set[str] = set()
        if is_native_board and board is not None:
            disallowed = {board.id} | set(g.downstream(board.id, recursive=True))
        pal_phrases = [
            p for p in self._phrases()
            if p.id not in disallowed
            and (not q_low or q_low in _display_name(p).lower() or q_low in p.id.lower())
        ]
        list_y = body_y + 82.0
        list_h = max(80.0, body_h - 88.0)
        row_h_p = 30.0
        max_rows_p = max(1, int(list_h // row_h_p))
        max_sc_p = max(0, len(pal_phrases) - max_rows_p)
        self._lab_pal_scroll = max(0, min(self._lab_pal_scroll, max_sc_p))
        sc.hit_region("lab_palette", cx, list_y, pal_w, list_h, capture_drag=False, capture_wheel=True)

        for ri, pnode in enumerate(pal_phrases[self._lab_pal_scroll : self._lab_pal_scroll + max_rows_p]):
            ry = list_y + ri * row_h_p
            is_der_p = pnode.is_derived
            sc.rounded_rect(
                cx + 6.0, ry + 1.0, pal_w - 12.0, row_h_p - 3.0, corner_radius=5.0,
                fill=C.from_hex(0x131B2E if is_der_p else 0x111827),
                border_width=0.9, border_color=C.from_hex(0x1E293B),
            )
            p_bars = float(Decimal(str(pnode.payload.get("length_bars", 4))))
            p_nc = len(pnode.payload.get("notes") or ())
            lbl_p = ("ƒ " if is_der_p else "") + _display_name(pnode)
            sc.text(
                cx + 11.0, ry + 4.0,
                self._trunc(lbl_p, pal_w - 64.0, 9.2, bold=False),
                font_size=9.2, color=C.from_hex(0xE2E8F0),
            )
            sc.text(
                cx + 11.0, ry + 16.0,
                f"{p_bars:g}b · {p_nc}n",
                font_size=8.0, mono=True, color=C.from_hex(0x64748B),
            )
            sc.hit_region(f"lab_pal_row:{pnode.id}", cx + 6.0, ry + 1.0, pal_w - 56.0, row_h_p - 3.0, capture_drag=False, cursor="pointer")

            pl_r = (cx + pal_w - 47.0, ry + 4.0, 18.0, 20.0)
            is_pl_p = self.is_playing and self.play_mode == "melody" and self.selected_phrase_id == pnode.id
            sc.rounded_rect(*pl_r, corner_radius=4.0, fill=C.from_hex(0xEF4444 if is_pl_p else 0x1E293B))
            sc.text(pl_r[0] + 5.0, pl_r[1] + 4.0, "■" if is_pl_p else "▶", font_size=8.5, color=C.from_hex(0xE2E8F0))
            sc.hit_region(f"lab_pal_play:{pnode.id}", *pl_r, capture_drag=False, cursor="pointer")

            add_r = (cx + pal_w - 26.0, ry + 4.0, 18.0, 20.0)
            sc.rounded_rect(*add_r, corner_radius=4.0, fill=C.from_hex(0x16A34A))
            sc.text(add_r[0] + 4.5, add_r[1] + 2.5, "+", font_size=11.5, bold=True, color=C.from_hex(0xF8FAFC))
            sc.hit_region(f"lab_pal_add:{pnode.id}", *add_r, capture_drag=False, cursor="pointer")

        if not pal_phrases:
            sc.text(cx + 12.0, list_y + 12.0, "No matching phrases.", font_size=9.5, mono=True, color=C.from_hex(0x64748B))

        # --- Center Focused Piano-Roll Motif Board + Compact Quick Strip ---
        strip_h = 34.0
        board_h = max(180.0, body_h - strip_h - 6.0)
        ts_str = str(board.payload.get("time_sig") or "4/4") if board is not None else "4/4"

        self._lab_board_out = draw_motif_board(
            sc,
            C,
            g,
            blocks,
            rect=(board_x, body_y, board_w, board_h),
            key_str=self._get_key(),
            length_bars=cur_bars,
            time_sig=ts_str,
            left_beat=self._lab_left_beat,
            px_per_beat=self._lab_px_per_beat,
            top_pitch=self._lab_top_pitch,
            selected_block_id=str(sel_blk["block_id"]) if sel_blk is not None else None,
            display_name_fn=_display_name,
            trunc_fn=self._trunc,
            tool_mode=self._lab_tool,
            cut_hover_beat=self._lab_cut_hover_beat,
            cut_hover_block_id=self._lab_cut_hover_block_id,
        )

        sy = body_y + board_h + 6.0
        sc.rounded_rect(
            board_x, sy, board_w, strip_h, corner_radius=6.0,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        if sel_blk is None:
            sc.text(
                board_x + 10.0, sy + 10.0,
                "Click a Motif Block · Horiz: Move · Vert: Transpose (Chr/Shift=Dia) · Edge: Trim · C: ✂ Cut Tool · Alt+Drag: Dup",
                font_size=9.2, mono=True, color=C.from_hex(0x64748B),
            )
        else:
            spid = str(sel_blk.get("phrase_id") or "")
            s_lbl = _display_name(g.get(spid)) if spid in g else spid
            tr_v = int(sel_blk.get("transpose", 0) or 0)
            dia_v = int(sel_blk.get("diatonic_shift", 0) or 0)
            n_fx = len(sel_blk.get("fx") or ())
            info_s = f"{s_lbl} @b{float(sel_blk.get('start_beat', 0)):g}"
            if tr_v:
                info_s += f" {tr_v:+d}st"
            if dia_v:
                info_s += f" {dia_v:+d}d"
            if n_fx:
                info_s += f" · {n_fx}FX"
            sc.text(
                board_x + 10.0, sy + 10.0,
                self._trunc(info_s, max(90.0, board_w - 310.0), 9.8, bold=True),
                font_size=9.8, bold=True, color=C.from_hex(0x38BDF8),
            )
            is_mut = bool(sel_blk.get("mute", False))
            q_btns = [
                ("btn_lab_blk_dup", "Dup", 0x0284C7, 40.0),
                ("btn_lab_blk_dn12", "-8va", 0x334155, 38.0),
                ("btn_lab_blk_dn1", "−1", 0x334155, 28.0),
                ("btn_lab_blk_up1", "+1", 0x334155, 28.0),
                ("btn_lab_blk_up12", "+8va", 0x334155, 38.0),
                ("btn_lab_blk_mute", "M", 0xDC2626 if is_mut else 0x334155, 24.0),
                ("btn_lab_blk_src", "✎ Src", 0x475569, 48.0),
                ("btn_lab_blk_del", "×", 0x991B1B, 26.0),
            ]
            rx_s = board_x + board_w - 6.0
            for wid, lbl, acc, w in reversed(q_btns):
                rx_s -= w
                if rx_s >= board_x + 110.0:
                    nb.button(wid, lbl, accent=C.from_hex(acc), rect=(rx_s, sy + 4.0, w, 26.0))
                rx_s -= 4.0

        # --- Right `ƒ Lab` Inspector (`ƒ FX` Stack | `♫ Chd` Editor | `◎ Euc` Editor) ---
        sc.rounded_rect(
            insp_x, body_y, insp_w, body_h, corner_radius=8.0,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x1E293B),
        )
        tab_w = (insp_w - 20.0) / 3.0
        tab_y = body_y + 6.0
        nb.button("btn_lab_tab_fx", "ƒ FX", accent=C.from_hex(0x0284C7 if self._lab_right_tab == "fx" else 0x1E293B), rect=(insp_x + 6.0, tab_y, tab_w, 24.0))
        nb.button("btn_lab_tab_chords", "♫ Chd", accent=C.from_hex(0x10B981 if self._lab_right_tab == "chords" else 0x1E293B), rect=(insp_x + 10.0 + tab_w, tab_y, tab_w, 24.0))
        nb.button("btn_lab_tab_euclid", "◎ Euc", accent=C.from_hex(0xA855F7 if self._lab_right_tab == "euclid" else 0x1E293B), rect=(insp_x + 14.0 + tab_w * 2.0, tab_y, tab_w, 24.0))

        iy = tab_y + 30.0
        ix = insp_x + 8.0
        iw = insp_w - 16.0

        if self._lab_right_tab == "chords":
            # === Inline Chords Editor (`BUG-058`: key- & mode-aware Roman presets + live preview) ===
            cur_key = self._get_key()
            chd_presets = chord_presets_for_key(cur_key)
            sc.text(ix, iy, "Chord Progression", font_size=10.0, bold=True, color=C.from_hex(0x34D399))
            key_badge = f"Key: {cur_key}"
            sc.text(
                ix + max(108.0, iw - len(key_badge) * 5.6), iy + 1.0,
                self._trunc(key_badge, max(60.0, iw - 108.0), 8.8),
                font_size=8.8, mono=True, bold=True, color=C.from_hex(0x38BDF8),
            )
            nb.text_input("lab_chd_prog", "", value=self._lab_chd_prog, placeholder="I | V | vi | IV  or  F | C | Dm | Bb", rect=(ix, iy + 16.0, iw, 26.0))
            pw_c = (iw - 8.0) / 3.0
            for _pi, (_pbtn, (_plbl, _pprog)) in enumerate(zip(("btn_lab_chd_p1", "btn_lab_chd_p2", "btn_lab_chd_p3"), chd_presets)):
                is_cur_p = self._lab_chd_prog.strip() == _pprog
                nb.button(
                    _pbtn, _plbl,
                    accent=C.from_hex(0x0F766E if is_cur_p else 0x1E293B),
                    rect=(ix + (pw_c + 4.0) * _pi, iy + 47.0, pw_c, 22.0),
                )

            raw_prog_s = self._lab_chd_prog.strip()
            preview_s = format_progression_preview(raw_prog_s, key=cur_key) if raw_prog_s else ""
            if preview_s and preview_s != raw_prog_s:
                sc.text(
                    ix, iy + 74.0,
                    self._trunc(f"→ {preview_s}", iw, 8.8),
                    font_size=8.8, mono=True, color=C.from_hex(0x5EEAD4),
                )
            else:
                sc.text(
                    ix, iy + 74.0,
                    self._trunc("Literal chords · use I/V/vi/IV to follow Key", iw, 8.2),
                    font_size=8.2, mono=True, color=C.from_hex(0x64748B),
                )

            hw = (iw - 6.0) / 2.0
            sc.text(ix, iy + 94.0, "Bars", font_size=9.0, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + hw + 6.0, iy + 94.0, "Octave", font_size=9.0, mono=True, color=C.from_hex(0x94A3B8))
            prog_n = count_progression_bars(self._lab_chd_prog)
            chd_bar_opts: list[tuple[str, str]] = [
                ("auto", f"Auto ({prog_n}b)"),
                ("1", "1 bar"),
                ("2", "2 bars"),
                ("3", "3 bars"),
                ("4", "4 bars"),
                ("5", "5 bars"),
                ("6", "6 bars"),
                ("7", "7 bars"),
                ("8", "8 bars"),
                ("9", "9 bars"),
                ("10", "10 bars"),
                ("12", "12 bars"),
                ("16", "16 bars"),
            ]
            if self._lab_chd_bars and not any(k == self._lab_chd_bars for k, _ in chd_bar_opts):
                chd_bar_opts.append((self._lab_chd_bars, f"{self._lab_chd_bars} bars"))
            nb.dropdown("lab_chd_bars", "", chd_bar_opts, value=self._lab_chd_bars, rect=(ix, iy + 108.0, hw, 26.0))
            nb.dropdown("lab_chd_oct", "", [("2", "Oct 2"), ("3", "Oct 3"), ("4", "Oct 4"), ("5", "Oct 5")], value=self._lab_chd_oct, rect=(ix + hw + 6.0, iy + 108.0, hw, 26.0))

            sc.text(ix, iy + 142.0, "Base Voicing", font_size=9.0, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + hw + 6.0, iy + 142.0, "Gate", font_size=9.0, mono=True, color=C.from_hex(0x94A3B8))
            nb.dropdown(
                "lab_chd_voicing", "",
                [("close", "Close"), ("open", "Open"), ("drop2", "Drop2"), ("shell", "Shell"), ("power", "Power"), ("spread", "Spread")],
                value=self._lab_chd_voicing,
                rect=(ix, iy + 156.0, hw, 26.0),
            )
            nb.dropdown(
                "lab_chd_gate", "",
                [("0.5", "0.50"), ("0.8", "0.80"), ("0.95", "0.95"), ("1", "1.00")],
                value=self._lab_chd_gate,
                rect=(ix + hw + 6.0, iy + 156.0, hw, 26.0),
            )

            nb.button("btn_lab_chd_create", "✦ Create + Drop on Board", accent=C.from_hex(0x10B981), rect=(ix, iy + 194.0, iw, 28.0))
            sel_src = g.get(str(sel_blk["phrase_id"])) if (sel_blk and str(sel_blk.get("phrase_id")) in g) else None
            can_upd_chd = sel_src is not None and sel_src.is_derived and getattr(sel_src.origin, "command", "") == "phrase.chords"
            if can_upd_chd:
                nb.button("btn_lab_chd_update", "↻ Update Selected Chords", accent=C.from_hex(0x0284C7), rect=(ix, iy + 228.0, iw, 28.0))
            tip_y = iy + (268.0 if can_upd_chd else 234.0)
            if self._lab_chd_bars != "auto":
                try:
                    sel_b_num = float(self._lab_chd_bars)
                except ValueError:
                    sel_b_num = float(prog_n)
                if sel_b_num + 1e-6 < float(prog_n):
                    sc.text(
                        ix, tip_y,
                        f"⚠ Prog has {prog_n}b (truncates to {sel_b_num:g}b)\nSwitch Bars to Auto ({prog_n}b)!",
                        font_size=8.6, mono=True, color=C.from_hex(0xFBBF24),
                    )
                    tip_y += 28.0
            sc.text(
                ix, tip_y,
                "Tip: Stack 'Voicing/Oct' in ƒ FX\nto open/close/double ANY phrase!",
                font_size=8.8, mono=True, color=C.from_hex(0x64748B),
            )
            return

        if self._lab_right_tab == "euclid":
            # === Inline Euclidean Rhythm Editor ===
            sc.text(ix, iy, "Euclidean Rhythm E(k, n)", font_size=10.0, bold=True, color=C.from_hex(0xC084FC))
            tw3 = (iw - 12.0) / 3.0
            sc.text(ix, iy + 16.0, "Hits (k)", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + tw3 + 6.0, iy + 16.0, "Steps (n)", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + (tw3 + 6.0) * 2.0, iy + 16.0, "Rot", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            nb.text_input("lab_euc_k", "", value=self._lab_euc_k, placeholder="5", rect=(ix, iy + 30.0, tw3, 25.0))
            nb.text_input("lab_euc_n", "", value=self._lab_euc_n, placeholder="8", rect=(ix + tw3 + 6.0, iy + 30.0, tw3, 25.0))
            nb.text_input("lab_euc_rot", "", value=self._lab_euc_rot, placeholder="0", rect=(ix + (tw3 + 6.0) * 2.0, iy + 30.0, tw3, 25.0))

            # Live Euclidean visual step pattern strip
            try:
                pk = max(1, min(32, int(self._lab_euc_k.strip() or "5")))
                pn = max(1, min(32, int(self._lab_euc_n.strip() or "8")))
                pk = min(pk, pn)
                pr = int(self._lab_euc_rot.strip() or "0") % pn
                pat = bjorklund_pattern(pk, pn, rotation=pr)
            except Exception:
                pat = [True, False, True, True, False, True, False, True]
            sc.rounded_rect(ix, iy + 62.0, iw, 26.0, corner_radius=5.0, fill=C.from_hex(0x090F1C), border_width=0.8, border_color=C.from_hex(0x1E293B))
            step_w = (iw - 12.0) / max(1, len(pat))
            dot_w = max(3.0, min(14.0, step_w - 2.0))
            for pi, hit_b in enumerate(pat):
                dx = ix + 6.0 + pi * step_w + (step_w - dot_w) * 0.5
                sc.rounded_rect(
                    dx, iy + 68.0, dot_w, 14.0, corner_radius=3.0,
                    fill=C.from_hex(0xC084FC if hit_b else 0x1E293B),
                )

            hw = (iw - 6.0) / 2.0
            sc.text(ix, iy + 96.0, "Step", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + hw + 6.0, iy + 96.0, "Bars", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            nb.dropdown("lab_euc_step", "", [("0.125", "1/32"), ("0.25", "1/16"), ("0.5", "1/8"), ("1", "1/4")], value=self._lab_euc_step, rect=(ix, iy + 110.0, hw, 26.0))
            euc_bar_opts = [(str(b), f"{b} bar" if b == 1 else f"{b} bars") for b in (1, 2, 3, 4, 5, 6, 7, 8)]
            if self._lab_euc_bars and not any(k == self._lab_euc_bars for k, _ in euc_bar_opts):
                euc_bar_opts.append((self._lab_euc_bars, f"{self._lab_euc_bars} bars"))
            nb.dropdown("lab_euc_bars", "", euc_bar_opts, value=self._lab_euc_bars, rect=(ix + hw + 6.0, iy + 110.0, hw, 26.0))

            sc.text(ix, iy + 144.0, "Pitch", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            nb.dropdown(
                "lab_euc_pitch", "",
                [("60", "C4 (60)"), ("48", "C3 (48)"), ("36", "Kick (36)"), ("38", "Snare (38)"), ("42", "Hat (42)")],
                value=self._lab_euc_pitch,
                rect=(ix, iy + 158.0, iw, 26.0),
            )
            nb.button("btn_lab_euc_create", "✦ Create + Drop on Board", accent=C.from_hex(0xA855F7), rect=(ix, iy + 194.0, iw, 28.0))
            if sel_blk is not None:
                nb.button("btn_lab_euc_apply", "⚡ Apply Rhythm to Block", accent=C.from_hex(0x0284C7), rect=(ix, iy + 228.0, iw, 28.0))
            sel_src = g.get(str(sel_blk["phrase_id"])) if (sel_blk and str(sel_blk.get("phrase_id")) in g) else None
            can_upd_euc = sel_src is not None and sel_src.is_derived and getattr(sel_src.origin, "command", "") == "phrase.euclidean"
            if can_upd_euc:
                nb.button("btn_lab_euc_update", "↻ Update Selected Euclid", accent=C.from_hex(0x10B981), rect=(ix, iy + 262.0, iw, 28.0))
            return

        # === Tab 1: `ƒ FX` Stackable Block Transform Rack ===
        if sel_blk is None:
            sc.text(ix, iy + 8.0, "Select a Motif Block on the\nPiano Roll to build a stackable\nFX transform chain:", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix, iy + 64.0, "◈ Voicing / Octaves (all phrases)\n♫ Arpeggiate (pat/rate/oct/gate)\n⚡ Apply Rhythm (Euclidean/any)\n♯ Harmonize (layer / voice only)\n↕ Invert · ⇄ Retro · ×Time · ×Rep\n≈ Humanize · ±Transpose", font_size=8.8, mono=True, color=C.from_hex(0x64748B))
            return

        # Add FX selector + Add button
        nb.dropdown(
            "lab_fx_add_kind", "",
            [
                ("voicing", "◈ Voicing / Oct"),
                ("arp", "♫ Arpeggiate"),
                ("rhythm", "⚡ Apply Rhythm"),
                ("follow_chords", "♬ Follow Chords"),
                ("punch", "✦ Punch / Overlay"),
                ("swing", "♪ Swing / Shuffle"),
                ("harmonize", "♯ Harmonize"),
                ("invert", "↕ Invert"),
                ("retrograde", "⇄ Retrograde"),
                ("time_scale", "× Time Scale"),
                ("repeat", "× Repeat N"),
                ("humanize", "≈ Humanize"),
                ("transpose", "± Transpose"),
            ],
            value=self._lab_fx_add_kind,
            rect=(ix, iy, iw - 54.0, 26.0),
        )
        nb.button("btn_lab_fx_add", "+ Add", accent=C.from_hex(0x0EA5E9), rect=(ix + iw - 50.0, iy, 50.0, 26.0))

        # Fast 1-click musical stack shortcuts
        qy = iy + 30.0
        q_items = [
            ("btn_lab_qfx_open", "+Voi", 0x0F766E),
            ("btn_lab_qfx_oct", "+Oct", 0x0369A1),
            ("btn_lab_qfx_arp", "+Arp", 0x6D28D9),
            ("btn_lab_qfx_rhy", "+Rhy", 0x9333EA),
            ("btn_lab_qfx_swg", "+Swg", 0xD97706),
            ("btn_lab_qfx_harm", "+Hrm", 0x4338CA),
        ]
        qw6 = (iw - 15.0) / 6.0
        for qi, (qwid, qlbl, qacc) in enumerate(q_items):
            nb.button(qwid, qlbl, accent=C.from_hex(qacc), rect=(ix + qi * (qw6 + 3.0), qy, qw6, 20.0))

        fx_list = list(sel_blk.get("fx") or ())
        rack_y = qy + 26.0
        rack_h = max(80.0, (body_y + body_h) - rack_y - 6.0)
        sc.hit_region("lab_fx_rack", insp_x, rack_y, insp_w, rack_h, capture_drag=False, capture_wheel=True)

        if not fx_list:
            sc.text(ix + 2.0, rack_y + 10.0, "No stacked FX yet.\nClick + Add or a preset above\nto stack Voicing, Arp, Rhythm...", font_size=9.0, mono=True, color=C.from_hex(0x64748B))
            return

        def _fx_card_h(m: Mapping[str, Any]) -> float:
            k_m = str(m.get("kind") or "")
            return 28.0 if k_m == "retrograde" else (80.0 if k_m in ("voicing", "arp", "punch") else 54.0)

        card_hs = [_fx_card_h(m) for m in fx_list]
        total_fx_h = sum(card_hs) + max(0, len(card_hs) - 1) * 6.0
        needs_scroll = total_fx_h > (rack_h - 4.0)
        avail_h = (rack_h - 28.0) if needs_scroll else (rack_h - 4.0)
        # Compute exact largest start index that still fills the bottom viewport cleanly
        max_fx_sc = 0
        if needs_scroll:
            acc_tail = 0.0
            for idx_b in range(len(card_hs) - 1, -1, -1):
                need_b = card_hs[idx_b] + (6.0 if acc_tail > 0.0 else 0.0)
                if acc_tail + need_b > avail_h and acc_tail > 0.0:
                    max_fx_sc = idx_b + 1
                    break
                acc_tail += need_b
            else:
                max_fx_sc = 0
            max_fx_sc = max(1, max_fx_sc)
        self._lab_fx_scroll = max(0, min(self._lab_fx_scroll, max_fx_sc))

        rhy_cands = self._lab_rhythm_phrase_candidates(board)
        rhy_opts = [(p.id, self._trunc(_display_name(p), 96.0, 9.0)) for p in rhy_cands] or [("", "(none)")]
        chd_cands = self._lab_chord_phrase_candidates(board)
        chd_opts = [(p.id, self._trunc(_display_name(p), 96.0, 9.0)) for p in chd_cands] or [("", "(none)")]

        kind_titles = {
            "voicing": ("◈ Voicing / Oct", 0x14B8A6),
            "arp": ("♫ Arpeggiate", 0x8B5CF6),
            "rhythm": ("⚡ Apply Rhythm", 0xA855F7),
            "follow_chords": ("♬ Follow Chords", 0x06B6D4),
            "punch": ("✦ Punch / Overlay", 0xEC4899),
            "swing": ("♪ Swing / Shuffle", 0xF59E0B),
            "harmonize": ("♯ Harmonize", 0x6366F1),
            "invert": ("↕ Invert", 0xEC4899),
            "retrograde": ("⇄ Retrograde", 0xD946EF),
            "time_scale": ("× Time Scale", 0xF59E0B),
            "repeat": ("× Repeat", 0xF97316),
            "humanize": ("≈ Humanize", 0x10B981),
            "transpose": ("± Transpose", 0x38BDF8),
        }

        card_w = iw - (8.0 if needs_scroll else 0.0)
        cur_y = rack_y
        hw_f = (card_w - 14.0) / 2.0
        shown_n = 0
        for slot_i, mod in enumerate(fx_list[self._lab_fx_scroll : self._lab_fx_scroll + 8]):
            mk = str(mod.get("kind") or "")
            mp = mod.get("params") or {}
            is_en = bool(mod.get("enabled", True))
            card_h = _fx_card_h(mod)
            if cur_y + card_h > rack_y + avail_h + 1.0 and shown_n > 0:
                break
            shown_n += 1

            title_s, accent_c = kind_titles.get(mk, (mk, 0x38BDF8))
            sc.rounded_rect(
                ix, cur_y, card_w, card_h, corner_radius=6.0,
                fill=C.from_hex(0x131C31 if is_en else 0x0B111F),
                border_width=1.0,
                border_color=C.from_hex(accent_c if is_en else 0x1E293B),
            )
            # Card header: `#N Title` + bypass `●`/`○` + `↑` + `↓` + `×`
            sc.text(
                ix + 6.0, cur_y + 6.0,
                f"{self._lab_fx_scroll + slot_i + 1}. {title_s}",
                font_size=9.2, bold=True, color=C.from_hex(0xF8FAFC if is_en else 0x64748B),
            )
            nb.button(f"btn_lab_fx_tog_{slot_i}", "●" if is_en else "○", accent=C.from_hex(0x22C55E if is_en else 0x334155), rect=(ix + card_w - 78.0, cur_y + 3.0, 18.0, 19.0))
            nb.button(f"btn_lab_fx_up_{slot_i}", "↑", accent=C.from_hex(0x1E293B), rect=(ix + card_w - 58.0, cur_y + 3.0, 17.0, 19.0))
            nb.button(f"btn_lab_fx_dn_{slot_i}", "↓", accent=C.from_hex(0x1E293B), rect=(ix + card_w - 39.0, cur_y + 3.0, 17.0, 19.0))
            nb.button(f"btn_lab_fx_del_{slot_i}", "×", accent=C.from_hex(0x7F1D1D), rect=(ix + card_w - 20.0, cur_y + 3.0, 17.0, 19.0))

            r1_y = cur_y + 26.0
            r2_y = cur_y + 52.0
            if mk == "voicing":
                oct_s = ",".join(str(x) for x in (mp.get("octaves") or [0]))
                oct_opts = [("0", "Oct: 0"), ("-1,0", "Oct: -1,0"), ("0,1", "Oct: 0,+1"), ("-1,0,1", "Oct: -1..+1"), ("-1", "Shift -8va"), ("1", "Shift +8va")]
                if not any(k == oct_s for k, _ in oct_opts):
                    oct_opts.insert(0, (oct_s, f"Oct: {oct_s}"))
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("keep", "Keep"), ("close", "Close"), ("open", "Open"), ("drop2", "Drop-2"), ("drop3", "Drop-3"), ("spread", "Spread"), ("inv1", "Inv 1↑"), ("inv2", "Inv 2↑"), ("inv_dn", "Inv ↓")],
                    value=str(mp.get("shape") or "keep"),
                    rect=(ix + 5.0, r1_y, hw_f, 22.0),
                )
                nb.dropdown(f"lab_fx_sel2_{slot_i}", "", oct_opts, value=oct_s, rect=(ix + 9.0 + hw_f, r1_y, hw_f, 22.0))
                nb.dropdown(
                    f"lab_fx_sel3_{slot_i}", "",
                    [("0", "Bass: off"), ("-1", "Bass -1oct"), ("-2", "Bass -2oct")],
                    value=str(int(mp.get("bass_oct", 0) or 0)),
                    rect=(ix + 5.0, r2_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel4_{slot_i}", "",
                    [("0", "Top: off"), ("1", "Top +1oct")],
                    value=str(int(mp.get("top_oct", 0) or 0)),
                    rect=(ix + 9.0 + hw_f, r2_y, hw_f, 22.0),
                )
            elif mk == "arp":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("up", "Up"), ("down", "Down"), ("updown", "Up-Dn"), ("downup", "Dn-Up"), ("chord", "Chord"), ("random", "Rand")],
                    value=str(mp.get("pattern") or "up"),
                    rect=(ix + 5.0, r1_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [("0.125", "1/32"), ("0.25", "1/16"), ("0.5", "1/8"), ("1", "1/4")],
                    value=f"{float(mp.get('rate', 0.5)):g}",
                    rect=(ix + 9.0 + hw_f, r1_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel3_{slot_i}", "",
                    [("1", "1 oct"), ("2", "2 oct"), ("3", "3 oct")],
                    value=str(int(mp.get("octaves", 1) or 1)),
                    rect=(ix + 5.0, r2_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel4_{slot_i}", "",
                    [("0.5", "Gate 50%"), ("0.85", "Gate 85%"), ("1", "Gate 100%")],
                    value=f"{float(mp.get('gate', 0.85)):g}",
                    rect=(ix + 9.0 + hw_f, r2_y, hw_f, 22.0),
                )
            elif mk == "rhythm":
                cur_rp = str(mp.get("phrase_id") or "")
                nb.dropdown(f"lab_fx_sel1_{slot_i}", "", rhy_opts, value=cur_rp if any(k == cur_rp for k, _ in rhy_opts) else rhy_opts[0][0], rect=(ix + 5.0, r1_y, hw_f + 14.0, 22.0))
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [("chord", "Chord"), ("arp_up", "Arp ↑"), ("arp_down", "Arp ↓"), ("bass", "Bass"), ("bass_oct", "Bass-8")],
                    value=str(mp.get("mode") or "chord"),
                    rect=(ix + 23.0 + hw_f, r1_y, hw_f - 14.0, 22.0),
                )
            elif mk == "swing":
                amt_v = round(float(mp.get("amount", 0.667) or 0.667), 3)
                amt_opts = [("0.55", "55% Light"), ("0.6", "60% Jazz"), ("0.667", "66% Boogie"), ("0.72", "72% Hard")]
                amt_s = min((k for k, _ in amt_opts), key=lambda k: abs(float(k) - amt_v))
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    amt_opts,
                    value=amt_s,
                    rect=(ix + 5.0, r1_y, hw_f + 10.0, 22.0),
                )
                gb_v = float(mp.get("grid_beats", 0.5) or 0.5)
                gb_opts = [("0.25", "1/16 Grid"), ("0.5", "1/8 Grid"), ("1.0", "1/4 Grid"), ("2.0", "1/2 Grid")]
                gb_s = min((k for k, _ in gb_opts), key=lambda k: abs(float(k) - gb_v))
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    gb_opts,
                    value=gb_s,
                    rect=(ix + 19.0 + hw_f, r1_y, hw_f - 10.0, 22.0),
                )
            elif mk == "follow_chords":
                cur_cp = str(mp.get("phrase_id") or "")
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    chd_opts,
                    value=cur_cp if any(k == cur_cp for k, _ in chd_opts) else chd_opts[0][0],
                    rect=(ix + 5.0, r1_y, hw_f + 14.0, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [("root", "Root Shift"), ("snap_tones", "Snap Tones")],
                    value=str(mp.get("mode") or "root"),
                    rect=(ix + 23.0 + hw_f, r1_y, hw_f - 14.0, 22.0),
                )
            elif mk == "punch":
                cur_pp = str(mp.get("phrase_id") or "")
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    rhy_opts,
                    value=cur_pp if any(k == cur_pp for k, _ in rhy_opts) else rhy_opts[0][0],
                    rect=(ix + 5.0, r1_y, hw_f + 14.0, 22.0),
                )
                eb_v = f"{float(mp.get('every_bars', 1.0) or 1.0):g}"
                eb_opts = [("0.5", "Ev 0.5b"), ("1", "Ev 1b"), ("2", "Ev 2b"), ("4", "Ev 4b"), ("8", "Ev 8b")]
                if not any(k == eb_v for k, _ in eb_opts):
                    eb_opts.insert(0, (eb_v, f"Ev {eb_v}b"))
                nb.dropdown(f"lab_fx_sel2_{slot_i}", "", eb_opts, value=eb_v, rect=(ix + 23.0 + hw_f, r1_y, hw_f - 14.0, 22.0))
                ab_v = f"{float(mp.get('at_beat', 1.0) or 1.0):g}"
                ab_opts = [("0", "@ Beat 0"), ("1", "@ Beat 1"), ("2", "@ Beat 2"), ("3", "@ Beat 3"), ("4", "@ Beat 4"), ("8", "@ Beat 8"), ("12", "@ Beat 12")]
                if not any(k == ab_v for k, _ in ab_opts):
                    ab_opts.insert(0, (ab_v, f"@ Beat {ab_v}"))
                nb.dropdown(f"lab_fx_sel3_{slot_i}", "", ab_opts, value=ab_v, rect=(ix + 5.0, r2_y, hw_f, 22.0))
                wm_v = f"{float(mp.get('window_beats', 1.0) or 1.0):g}:{str(mp.get('mode') or 'replace')}"
                wm_opts = [
                    ("0.5:replace", "0.5b Repl"),
                    ("1:replace", "1b Repl"),
                    ("2:replace", "2b Repl"),
                    ("4:replace", "4b Repl"),
                    ("1:layer", "1b Layer"),
                    ("2:layer", "2b Layer"),
                    ("4:layer", "4b Layer"),
                ]
                if not any(k == wm_v for k, _ in wm_opts):
                    wm_opts.insert(0, (wm_v, wm_v.replace(":", " ")))
                nb.dropdown(f"lab_fx_sel4_{slot_i}", "", wm_opts, value=wm_v, rect=(ix + 9.0 + hw_f, r2_y, hw_f, 22.0))
            elif mk == "harmonize":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("3", "+3rd"), ("-3", "-3rd"), ("5", "+5th"), ("6", "+6th"), ("-6", "-6th"), ("8", "+8va"), ("-8", "-8va")],
                    value=str(int(mp.get("degree", 3) or 3)),
                    rect=(ix + 5.0, r1_y, hw_f - 12.0, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [("layer", "Layer (1 Phr)"), ("only", "Voice Only")],
                    value="layer" if bool(mp.get("include_source", True)) else "only",
                    rect=(ix - 3.0 + hw_f, r1_y, hw_f + 12.0, 22.0),
                )
            elif mk == "invert":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("diatonic", "Diatonic (Key)"), ("chromatic", "Chromatic")],
                    value="diatonic" if bool(mp.get("diatonic", True)) else "chromatic",
                    rect=(ix + 5.0, r1_y, card_w - 10.0, 22.0),
                )
            elif mk == "time_scale":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("0.5", "×0.5 (2× Fast)"), ("0.75", "×0.75"), ("1.5", "×1.5"), ("2", "×2.0 (Half)")],
                    value=f"{float(mp.get('factor', 0.5)):g}",
                    rect=(ix + 5.0, r1_y, card_w - 10.0, 22.0),
                )
            elif mk == "repeat":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("2", "Repeat ×2"), ("3", "Repeat ×3"), ("4", "Repeat ×4")],
                    value=str(int(mp.get("times", 2) or 2)),
                    rect=(ix + 5.0, r1_y, card_w - 10.0, 22.0),
                )
            elif mk == "humanize":
                t_val = float(mp.get("timing", 0.02) or 0.02)
                feel_v = "0.01,6" if t_val <= 0.015 else ("0.04,18" if t_val >= 0.03 else "0.02,10")
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("0.01,6", "Subtle"), ("0.02,10", "Medium"), ("0.04,18", "Loose")],
                    value=feel_v,
                    rect=(ix + 5.0, r1_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [("42", "Seed 42"), ("7", "Seed 7"), ("19", "Seed 19"), ("99", "Seed 99")],
                    value=str(int(mp.get("seed", 42) or 42)),
                    rect=(ix + 9.0 + hw_f, r1_y, hw_f, 22.0),
                )
            elif mk == "transpose":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [(str(s), f"{s:+d} st" if s else "0 st") for s in (-12, -7, -5, -2, -1, 0, 1, 2, 3, 5, 7, 12)],
                    value=str(int(mp.get("semitones", 0) or 0)),
                    rect=(ix + 5.0, r1_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [(str(d), f"{d:+d} dia" if d else "0 dia") for d in (-7, -4, -2, -1, 0, 1, 2, 4, 7)],
                    value=str(int(mp.get("diatonic", 0) or 0)),
                    rect=(ix + 9.0 + hw_f, r1_y, hw_f, 22.0),
                )

            cur_y += card_h + 6.0

        if needs_scroll:
            # Visual right-edge scroll track + thumb
            tr_x = ix + card_w + 3.0
            tr_h = max(24.0, avail_h)
            sc.rounded_rect(tr_x, rack_y, 4.0, tr_h, corner_radius=2.0, fill=C.from_hex(0x1E293B))
            th_h = max(18.0, tr_h * min(1.0, shown_n / max(1, len(fx_list))))
            frac_s = self._lab_fx_scroll / max(1, max_fx_sc)
            th_y = rack_y + frac_s * max(0.0, tr_h - th_h)
            sc.rounded_rect(tr_x, th_y, 4.0, th_h, corner_radius=2.0, fill=C.from_hex(0x38BDF8))

            # Explicit compact bottom scroll strip (`↑` | `1–4 / 6` | `↓`)
            sb_y = body_y + body_h - 26.0
            nb.button(
                "btn_lab_fx_scroll_up", "↑",
                accent=C.from_hex(0x334155 if self._lab_fx_scroll > 0 else 0x1E293B),
                rect=(ix, sb_y, 34.0, 21.0),
            )
            sc.text(
                ix + 44.0, sb_y + 4.0,
                f"FX {self._lab_fx_scroll + 1}–{min(len(fx_list), self._lab_fx_scroll + shown_n)} / {len(fx_list)}",
                font_size=8.8, mono=True, color=C.from_hex(0x94A3B8),
            )
            nb.button(
                "btn_lab_fx_scroll_dn", "↓",
                accent=C.from_hex(0x334155 if self._lab_fx_scroll < max_fx_sc else 0x1E293B),
                rect=(ix + iw - 34.0, sb_y, 34.0, 21.0),
            )

