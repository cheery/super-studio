"""Shared Euclidean Rhythm (`◎ Rhy` / `◎ Euc`) Live Editor for both `ƒ Lab` and Direct DAG Phrase Editing (`SPEC-098` / `WRK-112`)."""
from __future__ import annotations

from core import bjorklund_pattern
from core.kinds import canonical_time_sig
from core.procedural import generate_euclidean_phrase
from .shared import *  # noqa: F401,F403

_EUCLID_PRESETS: tuple[tuple[str, str, int, int, int, str], ...] = (
    ("btn_euc_pre_0", "Tresillo E(3,8)", 3, 8, 0, "0.5"),
    ("btn_euc_pre_1", "Cinquillo E(5,8)", 5, 8, 0, "0.5"),
    ("btn_euc_pre_2", "Bossa E(5,16)", 5, 16, 0, "0.25"),
    ("btn_euc_pre_3", "Aksak E(4,9)", 4, 9, 0, "0.5"),
    ("btn_euc_pre_4", "Gahu E(7,16)", 7, 16, 0, "0.25"),
    ("btn_euc_pre_5", "Samba E(7,12)", 7, 12, 0, "0.25"),
)

_EUCLID_STEP_OPTS: list[tuple[str, str]] = [
    ("0.125", "1/32"),
    ("0.25", "1/16"),
    ("0.5", "1/8"),
    ("1", "1/4"),
]

_EUCLID_PITCH_OPTS: list[tuple[str, str]] = [
    ("60", "C4 (60)"),
    ("48", "C3 (48)"),
    ("36", "Kick (36)"),
    ("38", "Snare (38)"),
    ("42", "Hat (42)"),
]


class GessoEuclidEditorMixin:
    """Unified Euclidean Rhythm editor shared between `ƒ Lab` sidebar and Direct DAG `phrase.euclidean` view."""

    def _euclid_direct_node(self) -> Node | None:
        """Return the bound `phrase.euclidean` node when in Direct DAG Rhythm Editor mode, else `None`."""
        if self.view_mode != "editor" or getattr(self, "phrase_view_mode", "piano") != "euclid":
            return None
        phr = self._active_phrase()
        if phr is not None and phr.is_derived and getattr(phr.origin, "command", "") == "phrase.euclidean":
            return phr
        return None

    def _euclid_active_time_sig(self) -> str:
        """Resolve active meter for Euclidean rhythm creation/editing (`BUG-139`)."""
        raw = str(getattr(self, "_lab_euc_meter", "auto") or "auto").strip()
        if raw and raw.lower() != "auto":
            return canonical_time_sig(raw)
        dn = self._euclid_direct_node()
        if dn is not None:
            return canonical_time_sig(str(dn.payload.get("time_sig") or dn.origin.params.get("time_sig") or "4/4"))
        return self._harmony_inherited_time_sig()

    def _sync_euclid_state_from_node(self, src: Node) -> None:
        """Populate `_lab_euc_*` state directly from any live `phrase.euclidean` node."""
        if not (src.is_derived and src.origin is not None and getattr(src.origin, "command", "") == "phrase.euclidean"):
            return
        g = self.controller.graph
        for ek, attr in (("k", "_lab_euc_k"), ("n", "_lab_euc_n"), ("rot", "_lab_euc_rot")):
            nid = src.origin.inputs.get(ek, ("",))[0]
            if nid and nid in g:
                setattr(self, attr, str(int(g.get(nid).as_decimal())))
        self._lab_euc_step = f"{float(src.origin.params.get('step_beats', 0.5)):g}"
        self._lab_euc_bars = f"{float(src.origin.params.get('bars', 2)):g}"
        self._lab_euc_pitch = str(int(src.origin.params.get("pitch", 60)))
        self._lab_euc_meter = canonical_time_sig(str(src.payload.get("time_sig") or src.origin.params.get("time_sig") or "4/4"))

    def _parse_euc_params(self) -> tuple[int, int, int, float, float, int]:
        try:
            k_v = max(1, min(32, int(str(self._lab_euc_k or "").strip() or "5")))
        except ValueError:
            k_v = 5
        try:
            n_v = max(1, min(32, int(str(self._lab_euc_n or "").strip() or "8")))
        except ValueError:
            n_v = 8
        k_v = min(k_v, n_v)
        try:
            r_v = int(str(self._lab_euc_rot or "").strip() or "0") % max(1, n_v)
        except ValueError:
            r_v = 0
        try:
            st_v = float(self._lab_euc_step or "0.5")
        except ValueError:
            st_v = 0.5
        try:
            br_v = float(self._lab_euc_bars or "2")
        except ValueError:
            br_v = 2.0
        try:
            pt_v = int(self._lab_euc_pitch or "60")
        except ValueError:
            pt_v = 60
        return k_v, n_v, r_v, st_v, br_v, pt_v

    def _commit_euclid_to_node(self, ctx: Any, target: Node | None = None, *, toast: bool = False) -> bool:
        """Apply current `_lab_euc_*` parameters live in-place to `target` (1-step Undo + downstream STALE)."""
        node = target or self._euclid_direct_node()
        if node is None or not (node.is_derived and getattr(node.origin, "command", "") == "phrase.euclidean"):
            return False
        k_v, n_v, r_v, st_v, br_v, pt_v = self._parse_euc_params()
        self._lab_euc_k = str(k_v)
        self._lab_euc_n = str(n_v)
        self._lab_euc_rot = str(r_v)
        ts_v = self._euclid_active_time_sig()
        res = self.run_command(
            format_command(
                "phrase.edit_derivation",
                node.id,
                k=k_v,
                n=n_v,
                rot=r_v,
                step_beats=st_v,
                bars=br_v,
                pitch=pt_v,
                time_sig=ts_v,
            ),
            ctx=ctx,
            toast=toast,
        )
        if res.ok and node.id in self.controller.graph:
            updated = self.controller.graph.get(node.id)
            self._direct_proc_synced_sig = (updated.id, updated.content_hash)
            return True
        return False

    def _auto_commit_direct_euclid(self, ctx: Any) -> None:
        tgt = self._euclid_direct_node()
        if tgt is not None:
            self._commit_euclid_to_node(ctx, tgt, toast=False)

    def _toggle_hear_euclid_rhythm(self, ctx: Any) -> None:
        """Audition the live Euclidean rhythm pattern through the active Voice (`WRK-112`)."""
        if self.audio is None:
            return
        if self.is_playing and bool(getattr(self, "_lab_euc_hearing", False)):
            self._stop_playback()
            self._lab_euc_hearing = False
            self._render_studio(ctx)
            return
        k_v, n_v, r_v, st_v, br_v, pt_v = self._parse_euc_params()
        ts_v = self._euclid_active_time_sig()
        try:
            pl = generate_euclidean_phrase(k_v, n_v, rotation=r_v, step_beats=st_v, bars=br_v, pitch=pt_v, time_sig=ts_v)
        except Exception as exc:
            ctx.toast(f"Cannot preview rhythm: {exc}")
            return
        notes = list(pl.get("notes") or ())
        if not notes:
            return
        bpm = float(self._get_bpm())
        bpb = float(beats_per_bar(ts_v))
        span_bars = max(1.0, float(Decimal(str(pl.get("length_bars", br_v)))))
        loop_sec = span_bars * bpb * 60.0 / max(30.0, bpm)
        loop_frames = max(1, int(round(loop_sec * self.audio.sample_rate)))

        pcm: np.ndarray | None = None
        wv_pair = self._active_wasm_voice()
        if wv_pair is not None:
            wv, cart = wv_pair
            pcm = self._render_wasm_preview_pcm(
                wv, cart, notes, length_bars=span_bars, bpm=bpm, bpb=bpb, sample_rate=self.audio.sample_rate,
            )
        if pcm is None or len(pcm) == 0:
            g_notes, core_dur = phrase_notes_to_guide_notes(notes, bpm=bpm, length_bars=span_bars, beats_per_bar=bpb)
            pcm = render_notes_to_guide(
                g_notes, max(loop_sec, core_dur), sample_rate=self.audio.sample_rate,
                sec_per_beat=60.0 / max(30.0, bpm), tuning=self._active_tuning_table(),
            )
        self._publish_preview_audio(
            pcm,
            fallback_key="euclid_preview",
            trim_db=-6.0 if wv_pair is not None else 0.0,
            start_frame=0,
            loop_frames=loop_frames,
            apply_loop_taper=True,
        )
        self.audio.set_loop(0, loop_frames)
        self.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
        self.audio.advancing = True
        self.audio.seek(0)
        self.audio.playing = True
        self.is_playing = True
        self.play_mode = "melody"
        self._lab_euc_hearing = True
        self._live_audio_sync_dirty = False
        self._render_studio(ctx)

    def _bind_euclid_editor_handlers(self, add_fx_to_sel: Any) -> None:
        """Bind shared Euclidean Rhythm handlers used by both `ƒ Lab` and Direct DAG `phrase.euclidean` editing."""
        nb = self.notebook
        if not hasattr(self, "_lab_euc_hearing"):
            self._lab_euc_hearing: bool = False

        @nb.on_change("lab_euc_k")
        def _on_lab_euc_k(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_euc_k = str(ev.get("value", ""))
            if ev.get("submitted"):
                self._auto_commit_direct_euclid(ctx)
            self._render_studio(ctx)

        @nb.on_change("lab_euc_n")
        def _on_lab_euc_n(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_euc_n = str(ev.get("value", ""))
            if ev.get("submitted"):
                self._auto_commit_direct_euclid(ctx)
            self._render_studio(ctx)

        @nb.on_change("lab_euc_rot")
        def _on_lab_euc_rot(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_euc_rot = str(ev.get("value", ""))
            if ev.get("submitted"):
                self._auto_commit_direct_euclid(ctx)
            self._render_studio(ctx)

        @nb.on_change("lab_euc_step")
        def _on_lab_euc_step(ctx: Any) -> None:
            self._lab_euc_step = str(ctx.value("lab_euc_step"))
            self._auto_commit_direct_euclid(ctx)
            self._render_studio(ctx)

        @nb.on_change("lab_euc_bars")
        def _on_lab_euc_bars(ctx: Any) -> None:
            self._lab_euc_bars = str(ctx.value("lab_euc_bars"))
            self._auto_commit_direct_euclid(ctx)
            self._render_studio(ctx)

        @nb.on_change("lab_euc_pitch")
        def _on_lab_euc_pitch(ctx: Any) -> None:
            self._lab_euc_pitch = str(ctx.value("lab_euc_pitch"))
            self._auto_commit_direct_euclid(ctx)
            self._render_studio(ctx)

        @nb.on_change("lab_euc_meter")
        def _on_lab_euc_meter(ctx: Any) -> None:
            self._lab_euc_meter = str(ctx.value("lab_euc_meter") or "auto").strip()
            self._auto_commit_direct_euclid(ctx)
            self._render_studio(ctx)

        def _step_euc(ctx: Any, *, dk: int = 0, dn: int = 0, dr: int = 0) -> None:
            k_v, n_v, r_v, _st, _br, _pt = self._parse_euc_params()
            n_v = max(1, min(32, n_v + dn))
            k_v = max(1, min(n_v, k_v + dk))
            r_v = (r_v + dr) % max(1, n_v)
            self._lab_euc_k = str(k_v)
            self._lab_euc_n = str(n_v)
            self._lab_euc_rot = str(r_v)
            self._auto_commit_direct_euclid(ctx)
            self._render_studio(ctx)

        for wid, dk, dn, dr in (
            ("btn_euc_k_dec", -1, 0, 0),
            ("btn_euc_k_inc", 1, 0, 0),
            ("btn_euc_n_dec", 0, -1, 0),
            ("btn_euc_n_inc", 0, 1, 0),
            ("btn_euc_rot_dec", 0, 0, -1),
            ("btn_euc_rot_inc", 0, 0, 1),
        ):
            def _make_stepper(_dk: int, _dn: int, _dr: int) -> Any:
                def _h(ctx: Any) -> None:
                    _step_euc(ctx, dk=_dk, dn=_dn, dr=_dr)
                return _h
            nb.on_click(wid)(_make_stepper(dk, dn, dr))

        for p_wid, _p_lbl, p_k, p_n, p_r, p_st in _EUCLID_PRESETS:
            def _make_preset(_k: int, _n: int, _r: int, _st: str) -> Any:
                def _h(ctx: Any) -> None:
                    self._lab_euc_k = str(_k)
                    self._lab_euc_n = str(_n)
                    self._lab_euc_rot = str(_r)
                    self._lab_euc_step = _st
                    self._auto_commit_direct_euclid(ctx)
                    self._render_studio(ctx)
                return _h
            nb.on_click(p_wid)(_make_preset(p_k, p_n, p_r, p_st))

        @nb.on_click("btn_lab_euc_hear")
        def _on_lab_euc_hear(ctx: Any) -> None:
            self._toggle_hear_euclid_rhythm(ctx)

        @nb.on_click("btn_lab_euc_create")
        def _on_lab_euc_create(ctx: Any) -> None:
            k_v, n_v, r_v, st_v, br_v, pt_v = self._parse_euc_params()
            ts_v = self._euclid_active_time_sig()
            res = self.run_command(
                format_command(
                    "phrase.euclidean",
                    k_v,
                    n_v,
                    rot=r_v,
                    step=st_v,
                    bars=br_v,
                    pitch=pt_v,
                    time_sig=ts_v if ts_v != "4/4" else None,
                ),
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
            k_v, n_v, r_v, st_v, br_v, pt_v = self._parse_euc_params()
            ts_v = self._euclid_active_time_sig()
            res = self.run_command(
                format_command(
                    "phrase.euclidean",
                    k_v,
                    n_v,
                    rot=r_v,
                    step=st_v,
                    bars=br_v,
                    pitch=pt_v,
                    time_sig=ts_v if ts_v != "4/4" else None,
                ),
                ctx=ctx,
            )
            if res.ok and res.data.get("node"):
                pid = str(res.data["node"]["id"])
                add_fx_to_sel(ctx, "rhythm", phrase_id=pid, mode="chord")

        @nb.on_click("btn_lab_euc_update")
        def _on_lab_euc_update(ctx: Any) -> None:
            direct_node = self._euclid_direct_node()
            if direct_node is not None:
                self._commit_euclid_to_node(ctx, direct_node, toast=True)
                return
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
            self._commit_euclid_to_node(ctx, src, toast=True)

    def _euclid_dropdown_options(self) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[tuple[str, str]], list[tuple[str, str]], str]:
        step_opts = list(_EUCLID_STEP_OPTS)
        if self._lab_euc_step and not any(k == self._lab_euc_step for k, _ in step_opts):
            step_opts.append((self._lab_euc_step, f"{self._lab_euc_step}b"))
        bar_opts = [(str(b), f"{b} bar" if b == 1 else f"{b} bars") for b in (1, 2, 3, 4, 5, 6, 7, 8)]
        if self._lab_euc_bars and not any(k == self._lab_euc_bars for k, _ in bar_opts):
            bar_opts.append((self._lab_euc_bars, f"{self._lab_euc_bars} bars"))
        pitch_opts = list(_EUCLID_PITCH_OPTS)
        if self._lab_euc_pitch and not any(k == self._lab_euc_pitch for k, _ in pitch_opts):
            try:
                p_i = int(self._lab_euc_pitch)
                pitch_opts.insert(0, (self._lab_euc_pitch, f"{midi_name(p_i)} ({p_i})"))
            except ValueError:
                pitch_opts.insert(0, (self._lab_euc_pitch, self._lab_euc_pitch))
        inh_ts = self._harmony_inherited_time_sig()
        meter_val = str(getattr(self, "_lab_euc_meter", "auto") or "auto").strip()
        meter_opts: list[tuple[str, str]] = [("auto", f"Auto {inh_ts}")] + [(ts, ts) for ts in TIME_SIG_PRESETS]
        if meter_val != "auto" and not any(k == meter_val for k, _ in meter_opts):
            meter_opts.insert(1, (meter_val, meter_val))
        return step_opts, bar_opts, pitch_opts, meter_opts, meter_val

    def _render_euclid_editor(
        self,
        ctx: Any,
        *,
        ix: float,
        iy: float,
        iw: float,
        max_y: float,
        sel_blk: dict[str, Any] | None = None,
        direct_node: Node | None = None,
    ) -> None:
        """Render the shared Euclidean Rhythm Editor (Compact for `ƒ Lab` sidebar, Wide for Direct DAG editing)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        if not self.is_playing:
            self._lab_euc_hearing = False
        step_opts, euc_bar_opts, pitch_opts, meter_opts, meter_val = self._euclid_dropdown_options()
        k_v, n_v, r_v, st_v, br_v, pt_v = self._parse_euc_params()
        ts_v = self._euclid_active_time_sig()
        try:
            pat = bjorklund_pattern(k_v, n_v, rotation=r_v)
        except Exception:
            pat = [True, False, True, True, False, True, False, True]

        if iw < 480.0 and direct_node is None:
            # === Compact `ƒ Lab` Sidebar Euclidean Rhythm Editor ===
            sc.text(ix, iy, f"Euclidean Rhythm E(k, n) · {ts_v}", font_size=10.0, bold=True, color=C.from_hex(0xC084FC))
            tw3 = (iw - 12.0) / 3.0
            sc.text(ix, iy + 16.0, "Hits (k)", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + tw3 + 6.0, iy + 16.0, "Steps (n)", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + (tw3 + 6.0) * 2.0, iy + 16.0, "Rot", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            nb.text_input("lab_euc_k", "", value=self._lab_euc_k, placeholder="5", rect=(ix, iy + 30.0, tw3, 25.0))
            nb.text_input("lab_euc_n", "", value=self._lab_euc_n, placeholder="8", rect=(ix + tw3 + 6.0, iy + 30.0, tw3, 25.0))
            nb.text_input("lab_euc_rot", "", value=self._lab_euc_rot, placeholder="0", rect=(ix + (tw3 + 6.0) * 2.0, iy + 30.0, tw3, 25.0))

            sc.rounded_rect(ix, iy + 62.0, iw, 26.0, corner_radius=5.0, fill=C.from_hex(0x090F1C), border_width=0.8, border_color=C.from_hex(0x1E293B))
            step_w = (iw - 12.0) / max(1, len(pat))
            dot_w = max(3.0, min(14.0, step_w - 2.0))
            for pi, hit_b in enumerate(pat):
                dx = ix + 6.0 + pi * step_w + (step_w - dot_w) * 0.5
                sc.rounded_rect(dx, iy + 68.0, dot_w, 14.0, corner_radius=3.0, fill=C.from_hex(0xC084FC if hit_b else 0x1E293B))

            hw = (iw - 6.0) / 2.0
            sc.text(ix, iy + 96.0, "Step", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + hw + 6.0, iy + 96.0, "Bars", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            nb.dropdown("lab_euc_step", "", step_opts, value=self._lab_euc_step, rect=(ix, iy + 110.0, hw, 26.0))
            nb.dropdown("lab_euc_bars", "", euc_bar_opts, value=self._lab_euc_bars, rect=(ix + hw + 6.0, iy + 110.0, hw, 26.0))

            sc.text(ix, iy + 144.0, "Pitch", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + hw + 6.0, iy + 144.0, "Meter", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            nb.dropdown("lab_euc_pitch", "", pitch_opts, value=self._lab_euc_pitch, rect=(ix, iy + 158.0, hw, 26.0))
            nb.dropdown("lab_euc_meter", "", meter_opts, value=meter_val, rect=(ix + hw + 6.0, iy + 158.0, hw, 26.0))
            nb.button("btn_lab_euc_create", "✦ Create + Drop on Board", accent=C.from_hex(0xA855F7), rect=(ix, iy + 194.0, iw, 28.0))
            if sel_blk is not None:
                nb.button("btn_lab_euc_apply", "⚡ Apply Rhythm to Block", accent=C.from_hex(0x0284C7), rect=(ix, iy + 228.0, iw, 28.0))
            sel_src = g.get(str(sel_blk["phrase_id"])) if (sel_blk and str(sel_blk.get("phrase_id")) in g) else None
            can_upd_euc = sel_src is not None and sel_src.is_derived and getattr(sel_src.origin, "command", "") == "phrase.euclidean"
            if can_upd_euc:
                nb.button("btn_lab_euc_update", "↻ Update Selected Euclid", accent=C.from_hex(0x10B981), rect=(ix, iy + 262.0, iw, 28.0))
            return

        # === Spacious Wide / Direct DAG Euclidean Rhythm Editor (`WRK-112`) ===
        cur_y = iy
        pat_txt = "".join("●" if h else "·" for h in pat)
        cycle_beats = n_v * st_v
        total_b = br_v * float(beats_per_bar(ts_v))
        hdr_h = 54.0
        sc.rounded_rect(ix, cur_y, iw, hdr_h, corner_radius=6.0, fill=C.from_hex(0x0B1222), border_width=1.0, border_color=C.from_hex(0x3B0764))
        node_lbl = _display_name(direct_node) if direct_node is not None else "Euclidean Rhythm"
        hdr_line = f"◎ Euclidean Rhythm Studio   ·   {node_lbl}   ·   E({k_v}, {n_v}) rot {r_v}   ·   {ts_v} ({br_v:g} bars = {total_b:g}b) · {midi_name(pt_v)}"
        sc.text(ix + 12.0, cur_y + 8.0, self._trunc(hdr_line, iw - 24.0, 11.0, bold=True), font_size=11.0, bold=True, color=C.from_hex(0xC084FC))
        sub_line = f"Live DAG node — edits update in place (1-step Undo) · Cycle {cycle_beats:g}b · Pattern: {pat_txt}"
        sc.text(ix + 12.0, cur_y + 29.0, self._trunc(sub_line, iw - 24.0, 9.6, mono=True), font_size=9.6, mono=True, color=C.from_hex(0x94A3B8))
        cur_y += hdr_h + 10.0

        # Large Interactive Visual Pulse Strip (`1..n`, rotation marker `▼`)
        vis_h = 84.0
        sc.rounded_rect(ix, cur_y, iw, vis_h, corner_radius=6.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))
        sc.text(ix + 12.0, cur_y + 8.0, f"Pulse Grid ({k_v} hits / {n_v} steps, step = {st_v:g}b)", font_size=10.0, bold=True, color=C.from_hex(0xE2E8F0))
        cell_area_w = iw - 24.0
        cell_w = cell_area_w / max(1, len(pat))
        bar_w = max(5.0, min(42.0, cell_w - 5.0))
        hit_idx = 0
        for pi, hit_b in enumerate(pat):
            cx_p = ix + 12.0 + pi * cell_w + (cell_w - bar_w) * 0.5
            is_accent = hit_b and (hit_idx % 4 == 0)
            if hit_b:
                hit_idx += 1
            fill_hex = 0xE879F9 if is_accent else (0xA855F7 if hit_b else 0x1E293B)
            bdr_hex = 0xF5D0FE if is_accent else (0xC084FC if hit_b else 0x334155)
            bar_h = 34.0 if is_accent else (28.0 if hit_b else 16.0)
            bar_y = cur_y + 30.0 + (34.0 - bar_h) * 0.5
            sc.rounded_rect(cx_p, bar_y, bar_w, bar_h, corner_radius=4.0, fill=C.from_hex(fill_hex), border_width=1.0, border_color=C.from_hex(bdr_hex))
            if pi == (r_v % max(1, len(pat))):
                sc.text(cx_p + bar_w * 0.5 - 4.0, cur_y + 18.0, "▼", font_size=8.5, color=C.from_hex(0x38BDF8))
            if cell_w >= 18.0:
                sc.text(cx_p + max(0.0, bar_w * 0.5 - 5.0), cur_y + 68.0, str(pi + 1), font_size=8.2, mono=True, color=C.from_hex(0xE2E8F0 if hit_b else 0x64748B))
        cur_y += vis_h + 12.0

        # Parameter Cards: Hits (k) · Steps (n) · Rotation (rot) with tactile `−` / `+` steppers
        card_gap = 10.0
        cw3 = (iw - card_gap * 2.0) / 3.0
        card_h = 70.0
        for ci, (title, wid_in, val_s, wid_dec, wid_inc, hint_s, acc_hex) in enumerate((
            ("Hits (k)", "lab_euc_k", self._lab_euc_k, "btn_euc_k_dec", "btn_euc_k_inc", "Active pulses (1..n)", 0xA855F7),
            ("Steps (n)", "lab_euc_n", self._lab_euc_n, "btn_euc_n_dec", "btn_euc_n_inc", "Cycle steps (1..32)", 0x0284C7),
            ("Rotation", "lab_euc_rot", self._lab_euc_rot, "btn_euc_rot_dec", "btn_euc_rot_inc", "Phase shift (0..n-1)", 0x0D9488),
        )):
            cx_c = ix + ci * (cw3 + card_gap)
            sc.rounded_rect(cx_c, cur_y, cw3, card_h, corner_radius=6.0, fill=C.from_hex(0x0B1222), border_width=1.0, border_color=C.from_hex(0x1E293B))
            sc.rounded_rect(cx_c, cur_y + 2.0, 3.5, card_h - 4.0, corner_radius=1.5, fill=C.from_hex(acc_hex))
            sc.text(cx_c + 12.0, cur_y + 8.0, title, font_size=10.5, bold=True, color=C.from_hex(0xE2E8F0))
            sc.text(cx_c + cw3 - 10.0 - len(hint_s) * 5.0, cur_y + 10.0, hint_s, font_size=8.4, mono=True, color=C.from_hex(0x64748B))
            btn_w = 32.0
            in_w = max(56.0, cw3 - 24.0 - btn_w * 2.0 - 12.0)
            ry_c = cur_y + 32.0
            nb.button(wid_dec, "−", accent=C.from_hex(0x334155), rect=(cx_c + 12.0, ry_c, btn_w, 28.0))
            nb.text_input(wid_in, "", value=val_s, placeholder="0", rect=(cx_c + 12.0 + btn_w + 6.0, ry_c, in_w, 28.0))
            nb.button(wid_inc, "+", accent=C.from_hex(acc_hex), rect=(cx_c + 12.0 + btn_w + 6.0 + in_w + 6.0, ry_c, btn_w, 28.0))
        cur_y += card_h + 12.0

        # Classic Euclidean Rhythm Presets Row (1-click apply)
        sc.text(ix + 2.0, cur_y, "World & Groove Presets (1-click live apply):", font_size=10.0, bold=True, color=C.from_hex(0x38BDF8))
        cur_y += 18.0
        p_cols = 3 if iw < 900.0 else 6
        p_gap = 6.0
        p_bw = (iw - (p_cols - 1) * p_gap) / float(p_cols)
        for pi, (p_wid, p_lbl, p_k, p_n, p_r, p_st) in enumerate(_EUCLID_PRESETS):
            pr = pi // p_cols
            pc = pi % p_cols
            is_cur = (k_v == p_k and n_v == p_n and r_v == p_r and abs(st_v - float(p_st)) < 1e-4)
            nb.button(
                p_wid,
                self._trunc(p_lbl, p_bw - 10.0, 9.6),
                accent=C.from_hex(0x9333EA if is_cur else 0x1E293B),
                rect=(ix + pc * (p_bw + p_gap), cur_y + pr * 32.0, p_bw, 26.0),
            )
        p_rows = (len(_EUCLID_PRESETS) + p_cols - 1) // p_cols
        cur_y += p_rows * 32.0 + 10.0

        # Bottom Timing, Pitch, Meter, Hear & Update Strip
        fy = max_y - 36.0
        sc.rounded_rect(ix, fy - 4.0, iw, 40.0, corner_radius=6.0, fill=C.from_hex(0x0B1222), border_width=1.0, border_color=C.from_hex(0x1E293B))
        tight_e = iw < 880.0
        sw_e = 66.0 if tight_e else 82.0
        bw_e = 72.0 if tight_e else 88.0
        pw_e = 94.0 if tight_e else 118.0
        mw_e = 76.0 if tight_e else 92.0
        gap_e = 6.0 if tight_e else 10.0
        fx = ix + 8.0
        sc.text(fx, fy + 8.0, "Step", font_size=9.2, mono=True, color=C.from_hex(0x94A3B8))
        fx += 28.0
        nb.dropdown("lab_euc_step", "", step_opts, value=self._lab_euc_step, rect=(fx, fy + 2.0, sw_e, 28.0))
        fx += sw_e + gap_e
        sc.text(fx, fy + 8.0, "Bars", font_size=9.2, mono=True, color=C.from_hex(0x94A3B8))
        fx += 28.0
        nb.dropdown("lab_euc_bars", "", euc_bar_opts, value=self._lab_euc_bars, rect=(fx, fy + 2.0, bw_e, 28.0))
        fx += bw_e + gap_e
        sc.text(fx, fy + 8.0, "Pitch", font_size=9.2, mono=True, color=C.from_hex(0x94A3B8))
        fx += 32.0
        nb.dropdown("lab_euc_pitch", "", pitch_opts, value=self._lab_euc_pitch, rect=(fx, fy + 2.0, pw_e, 28.0))
        fx += pw_e + gap_e
        sc.text(fx, fy + 8.0, "Meter", font_size=9.2, mono=True, color=C.from_hex(0x94A3B8))
        fx += 34.0
        nb.dropdown("lab_euc_meter", "", meter_opts, value=meter_val, rect=(fx, fy + 2.0, mw_e, 28.0))

        is_hr = bool(self.is_playing and getattr(self, "_lab_euc_hearing", False))
        upd_w = 96.0 if tight_e else 124.0
        hr_w = 88.0 if tight_e else 116.0
        rx_e = ix + iw - 8.0
        nb.button("btn_lab_euc_update", "↻ Apply" if tight_e else "↻ Apply Rhythm", accent=C.from_hex(0x10B981), rect=(rx_e - upd_w, fy + 2.0, upd_w, 28.0))
        rx_e -= upd_w + 6.0
        nb.button("btn_lab_euc_hear", "■ Stop" if is_hr else ("▶ Hear" if tight_e else "▶ Hear Rhythm"), accent=C.from_hex(0xEF4444 if is_hr else 0x0EA5E9), rect=(rx_e - hr_w, fy + 2.0, hr_w, 28.0))
