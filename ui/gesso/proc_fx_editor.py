"""Direct Live Procedural FX Strip (`ƒ FX`) for Phrase Editor (`SPEC-099` / `WRK-113`).

Renders a compact 34 px live parameter strip directly above the Piano Roll / Steps / Sheet card
for any derived procedural phrase other than `phrase.chords` / `phrase.euclidean` (which have
full-screen dedicated editors via `WRK-112`), allowing musicians to tweak `Arp`, `Harmonize`,
`Apply Rhythm`, `Transpose`, `Humanize`, `Counterpoint`, `Voicing`, `Repeat`, `Scale Time`,
`Invert`, `Slice`, or jump to `ƒ Open Board →` (`phrase.arrange`) / `↖ Source` / `↻ Sync (Stale)`
while watching Piano Roll notes update live in 1 atomic Undo step.
"""
from __future__ import annotations

from core.rekey import (
    REKEY_MODES,
    REKEY_MODE_LABELS,
    REKEY_ROOTS,
    format_key_signature,
    split_key_signature,
)
from .shared import *  # noqa: F401,F403

_PROC_FX_BADGES: dict[str, tuple[str, int]] = {
    "phrase.arpeggiate": ("ƒ ARP", 0x0EA5E9),
    "phrase.harmonize": ("ƒ HARM", 0x6366F1),
    "phrase.apply_rhythm": ("ƒ RHYTHM", 0xA855F7),
    "phrase.transpose": ("ƒ TRANSP", 0x38BDF8),
    "phrase.rekey": ("ƒ REKEY", 0x6366F1),
    "phrase.humanize": ("ƒ HUMAN", 0x10B981),
    "phrase.counterpoint": ("ƒ CP", 0xEC4899),
    "phrase.voicing": ("ƒ VOIC", 0x14B8A6),
    "phrase.repeat": ("ƒ REPEAT", 0xF59E0B),
    "phrase.scale_time": ("ƒ TIME", 0xF97316),
    "phrase.invert": ("ƒ INVERT", 0x8B5CF6),
    "phrase.retrograde": ("ƒ RETRO", 0x8B5CF6),
    "phrase.slice": ("ƒ SLICE", 0x06B6D4),
    "phrase.split": ("ƒ SPLIT", 0x06B6D4),
    "phrase.merge": ("ƒ MERGE", 0x64748B),
    "phrase.concat": ("ƒ CONCAT", 0x64748B),
    "phrase.split_voice": ("ƒ VOICE", 0x0284C7),
    "phrase.arrange": ("ƒ BOARD", 0x059669),
}

_ARP_PAT_OPTS: list[tuple[str, str]] = [
    ("up", "Pat: Up"),
    ("down", "Pat: Down"),
    ("updown", "Pat: UpDown"),
    ("downup", "Pat: DownUp"),
    ("random", "Pat: Rand"),
    ("chord", "Pat: Chord"),
]
_ARP_RATE_OPTS: list[tuple[str, str]] = [
    ("0.25", "1/16"),
    ("0.3333", "1/8T"),
    ("0.5", "1/8"),
    ("1", "1/4"),
    ("2", "1/2"),
]
_ARP_OCT_OPTS: list[tuple[str, str]] = [("1", "1 Oct"), ("2", "2 Oct"), ("3", "3 Oct")]
_ARP_GATE_OPTS: list[tuple[str, str]] = [("0.5", "Gate 50%"), ("0.75", "Gate 75%"), ("0.85", "Gate 85%"), ("1", "Gate 100%")]

_HARM_DEG_OPTS: list[tuple[str, str]] = [
    ("-8", "−8va"), ("-6", "−6th"), ("-3", "−3rd"),
    ("3", "+3rd"), ("5", "+5th"), ("6", "+6th"), ("8", "+8va"),
]
_RHY_MODE_OPTS: list[tuple[str, str]] = [
    ("chord", "Chord"), ("arp_up", "Arp Up"), ("arp_down", "Arp Down"),
    ("arp_updown", "Arp U/D"), ("bass", "Bass"), ("top", "Top"),
]
_RHY_GATE_OPTS: list[tuple[str, str]] = [("0.5", "Gate 50%"), ("0.75", "Gate 75%"), ("0.9", "Gate 90%"), ("1", "Gate 100%")]
_HUM_TIMING_OPTS: list[tuple[str, str]] = [
    ("0.01", "Tim 0.01b"), ("0.02", "Tim 0.02b"), ("0.04", "Tim 0.04b"), ("0.06", "Tim 0.06b"), ("0.08", "Tim 0.08b"),
]
_HUM_VEL_OPTS: list[tuple[str, str]] = [("0", "Vel ±0"), ("6", "Vel ±6"), ("10", "Vel ±10"), ("16", "Vel ±16"), ("24", "Vel ±24")]
_CP_STYLE_OPTS: list[tuple[str, str]] = [
    ("contrary", "Contrary"), ("lament", "Lament"), ("halo", "Halo"), ("suspension", "Susp"),
]
_CP_REG_OPTS: list[tuple[str, str]] = [("auto", "Reg Auto"), ("above", "Above"), ("below", "Below")]
_CP_LENS_OPTS: list[tuple[str, str]] = [("strict", "Strict"), ("dark", "Dark")]
_VOIC_SHAPE_OPTS: list[tuple[str, str]] = [
    ("keep", "Keep"), ("close", "Close"), ("open", "Open"), ("drop2", "Drop2"),
    ("shell", "Shell"), ("spread", "Spread"), ("power", "Power"),
]
_VOIC_OCT_OPTS: list[tuple[str, str]] = [("-1", "−1 Oct"), ("0", "0 Oct"), ("1", "+1 Oct")]
_REPEAT_OPTS: list[tuple[str, str]] = [("2", "×2"), ("3", "×3"), ("4", "×4"), ("6", "×6"), ("8", "×8")]
_SCALE_TIME_OPTS: list[tuple[str, str]] = [
    ("0.25", "×0.25"), ("0.5", "×0.5 (2×)"), ("0.75", "×0.75"), ("1.5", "×1.5"), ("2", "×2 (Half)"), ("4", "×4"),
]


def _closest_opt(options: Sequence[tuple[str, str]], cur_val: Any) -> tuple[list[tuple[str, str]], str]:
    """Ensure `cur_val` matches an option key (by numeric closeness if numeric, else append)."""
    opts = list(options)
    s_cur = str(cur_val).strip()
    for k, _lbl in opts:
        if k == s_cur:
            return opts, k
    try:
        fv = float(cur_val)
        for k, _lbl in opts:
            try:
                if abs(float(k) - fv) < 1e-3:
                    return opts, k
            except ValueError:
                pass
        key_s = f"{fv:g}"
        opts.append((key_s, key_s))
        return opts, key_s
    except Exception:
        opts.append((s_cur, s_cur))
        return opts, s_cur


class GessoProcFxEditorMixin:
    """Direct Live Procedural FX Strip (`ƒ FX`) above Piano Roll (`SPEC-099` / `WRK-113`)."""

    @staticmethod
    def _phrase_has_live_fx_bar(phrase: Node | None) -> bool:
        """True for derived procedural `phrase.*` nodes other than `phrase.chords`/`phrase.euclidean`."""
        if phrase is None or not phrase.is_derived or phrase.origin is None:
            return False
        cmd = str(getattr(phrase.origin, "command", "") or "")
        return cmd.startswith("phrase.") and cmd not in ("phrase.chords", "phrase.euclidean")

    def _proc_fx_primary_source_slot(self, phrase: Node | None) -> tuple[str, str] | None:
        """Return `(input_key, src_phrase_id)` for swappable single-source `phrase.*` derivations (`WRK-121`)."""
        if phrase is None or not phrase.is_derived or phrase.origin is None:
            return None
        g = self.controller.graph
        ins = phrase.origin.inputs or {}
        for k in ("phrase", "harmony"):
            ids = ins.get(k) or ()
            for pid in ids:
                if pid in g and g.get(pid).kind == "phrase":
                    return k, str(pid)
        return None

    def _proc_fx_primary_source_id(self, phrase: Node | None) -> str | None:
        slot = self._proc_fx_primary_source_slot(phrase)
        if slot is not None:
            return slot[1]
        if phrase is None or not phrase.is_derived or phrase.origin is None:
            return None
        g = self.controller.graph
        for pid in (phrase.origin.inputs or {}).get("phrases") or ():
            if pid in g and g.get(pid).kind == "phrase":
                return str(pid)
        return None

    def _commit_proc_fx_edit(self, ctx: Any, **kwargs: Any) -> None:
        phr = self._active_phrase()
        if not self._phrase_has_live_fx_bar(phr) or phr is None:
            return
        res = self.run_command(format_command("phrase.edit_derivation", phr.id, **kwargs), ctx=ctx, toast=False)
        if res.ok:
            self._render_studio(ctx)

    def _wire_proc_fx_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_pfx_goto_src")
        def _on_pfx_goto_src(ctx: Any) -> None:
            src_id = self._proc_fx_primary_source_id(self._active_phrase())
            if src_id:
                self.run_command(format_command("view.focus", src_id, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("pfx_src_sel")
        def _on_pfx_src_sel(ctx: Any) -> None:
            phr = self._active_phrase()
            slot = self._proc_fx_primary_source_slot(phr)
            if phr is None or slot is None:
                return
            in_key, cur_src_id = slot
            new_src_id = str(ctx.value("pfx_src_sel") or "").strip()
            if not new_src_id or new_src_id == cur_src_id:
                return
            self._commit_proc_fx_edit(ctx, **{in_key: new_src_id})

        @nb.on_click("btn_pfx_recompute")
        def _on_pfx_recompute(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is not None and phr.is_derived:
                self.run_command(format_command("node.recompute", phr.id), ctx=ctx, toast=True)

        @nb.on_click("btn_pfx_open_board")
        def _on_pfx_open_board(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is not None and phr.is_derived and getattr(phr.origin, "command", "") == "phrase.arrange":
                self._lab_board_id = phr.id
                self.phrase_view_mode = "board"
                self._render_studio(ctx)

        def _make_dd_handler(wid: str, param_key: str) -> Any:
            def _h(ctx: Any) -> None:
                val = str(ctx.value(wid) or "").strip()
                if val:
                    self._commit_proc_fx_edit(ctx, **{param_key: val})
            return _h

        for _wid, _pkey in (
            ("pfx_arp_pat", "pattern"),
            ("pfx_arp_rate", "rate_beats"),
            ("pfx_arp_oct", "octaves"),
            ("pfx_arp_gate", "gate"),
            ("pfx_harm_deg", "degree"),
            ("pfx_rhy_src", "rhythm"),
            ("pfx_rhy_mode", "mode"),
            ("pfx_rhy_oct", "octaves"),
            ("pfx_rhy_gate", "gate"),
            ("pfx_hum_tim", "timing_beats"),
            ("pfx_hum_vel", "vel_jitter"),
            ("pfx_cp_style", "style"),
            ("pfx_cp_reg", "register"),
            ("pfx_cp_lens", "lens"),
            ("pfx_voic_shape", "shape"),
            ("pfx_voic_bass", "bass_oct"),
            ("pfx_voic_top", "top_oct"),
            ("pfx_rep_times", "times"),
            ("pfx_scale_fac", "factor"),
        ):
            nb.on_change(_wid)(_make_dd_handler(_wid, _pkey))

        @nb.on_click("btn_pfx_seed_rnd")
        def _on_pfx_seed_rnd(ctx: Any) -> None:
            phr = self._active_phrase()
            if not self._phrase_has_live_fx_bar(phr) or phr is None or phr.origin is None:
                return
            cur_s = int(phr.origin.params.get("seed", 42) or 0)
            nxt_s = (cur_s + 17) % 997 + 1
            self._commit_proc_fx_edit(ctx, seed=nxt_s)

        @nb.on_click("btn_pfx_harm_layer")
        def _on_pfx_harm_layer(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is None or phr.origin is None or phr.origin.command != "phrase.harmonize":
                return
            cur = bool(phr.origin.params.get("include_source", False))
            self._commit_proc_fx_edit(ctx, include_source=not cur)

        @nb.on_click("btn_pfx_inv_dia")
        def _on_pfx_inv_dia(ctx: Any) -> None:
            phr = self._active_phrase()
            if phr is None or phr.origin is None or phr.origin.command != "phrase.invert":
                return
            cur = bool(phr.origin.params.get("diatonic", True))
            self._commit_proc_fx_edit(ctx, diatonic=not cur)

        def _make_tr_delta(delta: int) -> Any:
            def _h(ctx: Any) -> None:
                phr = self._active_phrase()
                if phr is None or phr.origin is None or phr.origin.command != "phrase.transpose":
                    return
                cur = int(phr.origin.params.get("semitones", 0) or 0)
                nxt = max(-36, min(36, cur + delta))
                if nxt != cur:
                    self._commit_proc_fx_edit(ctx, semitones=nxt)
            return _h

        for _bid, _dlt in (
            ("btn_pfx_tr_oct_dn", -12),
            ("btn_pfx_tr_dec", -1),
            ("btn_pfx_tr_inc", 1),
            ("btn_pfx_tr_oct_up", 12),
        ):
            nb.on_click(_bid)(_make_tr_delta(_dlt))

        def _make_rk_handler(part: str) -> Any:
            def _h(ctx: Any) -> None:
                phr = self._active_phrase()
                if phr is None or phr.origin is None or phr.origin.command != "phrase.rekey":
                    return
                p = phr.origin.params or {}
                fk = str(p.get("from_key") or "C major")
                tk = str(p.get("to_key") or "C major")
                try:
                    fr, fm = split_key_signature(fk)
                except Exception:
                    fr, fm = "C", "major"
                try:
                    tr_r, tr_m = split_key_signature(tk)
                except Exception:
                    tr_r, tr_m = "C", "major"
                if part == "from_root":
                    v = str(ctx.value("pfx_rk_from_root") or "").strip()
                    if v in REKEY_ROOTS:
                        self._commit_proc_fx_edit(ctx, from_key=format_key_signature(v, fm))
                elif part == "from_mode":
                    v = str(ctx.value("pfx_rk_from_mode") or "").strip().lower()
                    if v in REKEY_MODES:
                        self._commit_proc_fx_edit(ctx, from_key=format_key_signature(fr, v))
                elif part == "to_root":
                    v = str(ctx.value("pfx_rk_to_root") or "").strip()
                    if v in REKEY_ROOTS:
                        self._commit_proc_fx_edit(ctx, to_key=format_key_signature(v, tr_m))
                elif part == "to_mode":
                    v = str(ctx.value("pfx_rk_to_mode") or "").strip().lower()
                    if v in REKEY_MODES:
                        self._commit_proc_fx_edit(ctx, to_key=format_key_signature(tr_r, v))
                elif part == "oct":
                    v = str(ctx.value("pfx_rk_oct") or "0").strip()
                    try:
                        self._commit_proc_fx_edit(ctx, octave_shift=max(-1, min(1, int(v))))
                    except ValueError:
                        pass
            return _h

        for _wid_rk, _part_rk in (
            ("pfx_rk_from_root", "from_root"),
            ("pfx_rk_from_mode", "from_mode"),
            ("pfx_rk_to_root", "to_root"),
            ("pfx_rk_to_mode", "to_mode"),
            ("pfx_rk_oct", "oct"),
        ):
            nb.on_change(_wid_rk)(_make_rk_handler(_part_rk))

        def _make_slice_delta(which: str, delta: float) -> Any:
            def _h(ctx: Any) -> None:
                phr = self._active_phrase()
                if phr is None or phr.origin is None or phr.origin.command != "phrase.slice":
                    return
                sb = float(phr.origin.params.get("start_bar", 0.0) or 0.0)
                src_id = self._proc_fx_primary_source_id(phr)
                src_bars = float(Decimal(str(self.controller.graph.get(src_id).payload.get("length_bars", 4)))) if (src_id and src_id in self.controller.graph) else 4.0
                eb_raw = phr.origin.params.get("end_bar")
                eb = float(eb_raw) if eb_raw is not None else src_bars
                if which == "start":
                    nsb = max(0.0, min(eb - 0.5, round((sb + delta) * 2.0) / 2.0))
                    if abs(nsb - sb) > 1e-4:
                        self._commit_proc_fx_edit(ctx, start_bar=nsb)
                else:
                    neb = max(sb + 0.5, min(max(src_bars, eb + 1.0), round((eb + delta) * 2.0) / 2.0))
                    if abs(neb - eb) > 1e-4:
                        self._commit_proc_fx_edit(ctx, end_bar=neb)
            return _h

        nb.on_click("btn_pfx_sl_s_dec")(_make_slice_delta("start", -0.5))
        nb.on_click("btn_pfx_sl_s_inc")(_make_slice_delta("start", 0.5))
        nb.on_click("btn_pfx_sl_e_dec")(_make_slice_delta("end", -0.5))
        nb.on_click("btn_pfx_sl_e_inc")(_make_slice_delta("end", 0.5))

        def _make_split_cut_delta(direction: int) -> Any:
            def _h(ctx: Any) -> None:
                phr = self._active_phrase()
                if phr is None or phr.origin is None or phr.origin.command != "phrase.split":
                    return
                src_id = self._proc_fx_primary_source_id(phr)
                if not src_id or src_id not in self.controller.graph:
                    return
                src = self.controller.graph.get(src_id)
                bpb = beats_per_bar(str(src.payload.get("time_sig") or "4/4"))
                src_tot = max(bpb, float(Decimal(str(src.payload.get("length_bars", 4)))) * bpb)
                cur_cut = float(phr.origin.params.get("cut_beat", bpb) or bpb)
                step = bpb if bpb >= 2.0 else 1.0
                nxt = round((cur_cut + direction * step) * 4.0) / 4.0
                if 0.25 <= nxt <= src_tot - 0.25:
                    self._commit_proc_fx_edit(ctx, cut_beat=nxt)
            return _h

        nb.on_click("btn_pfx_sp_dec")(_make_split_cut_delta(-1))
        nb.on_click("btn_pfx_sp_inc")(_make_split_cut_delta(1))

    def _render_proc_fx_bar(self, ctx: Any, *, cx: float, cw: float, phrase: Node) -> None:
        """Render the 34 px live Procedural FX strip right above Piano Roll (`y = 122..156`)."""
        if not self._phrase_has_live_fx_bar(phrase) or phrase.origin is None:
            return
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cmd = str(phrase.origin.command or "")
        params = phrase.origin.params or {}
        is_stale = bool(g.is_stale(phrase.id))
        badge_lbl, badge_col = _PROC_FX_BADGES.get(cmd, ("ƒ PROC", 0x38BDF8))
        compact = cw < 1020.0

        by = 122.0
        bh = 34.0
        sc.rounded_rect(
            cx, by, cw, bh, corner_radius=7.0,
            fill=C.from_hex(0x0D1526),
            border_width=1.2 if is_stale else 1.0,
            border_color=C.from_hex(0xF59E0B if is_stale else badge_col),
        )
        # Left colored accent strip + badge pill
        sc.rounded_rect(cx + 1.0, by + 3.0, 4.0, bh - 6.0, corner_radius=2.0, fill=C.from_hex(badge_col))
        badge_w = max(56.0, len(badge_lbl) * 6.8 + 14.0)
        sc.rounded_rect(cx + 9.0, by + 5.0, badge_w, 24.0, corner_radius=4.0, fill=C.from_hex(0x131D33), border_width=1.0, border_color=C.from_hex(badge_col))
        sc.text(cx + 15.0, by + 10.5, badge_lbl, font_size=9.5, mono=True, bold=True, color=C.from_hex(badge_col))
        lx = cx + 9.0 + badge_w + 6.0

        # Right anchor: `↻ Sync` (when STALE) and `ƒ Open Board →` (for `phrase.arrange`)
        rx = cx + cw - 8.0
        if is_stale:
            sync_w = 88.0 if compact else 112.0
            nb.button(
                "btn_pfx_recompute",
                "↻ Sync" if compact else "↻ Sync (Stale)",
                accent=C.from_hex(0xF59E0B),
                rect=(rx - sync_w, by + 4.0, sync_w, 26.0),
            )
            rx -= sync_w + 6.0
        if cmd == "phrase.arrange":
            ob_w = 112.0 if compact else 132.0
            nb.button(
                "btn_pfx_open_board",
                "ƒ Board →" if compact else "ƒ Open Board →",
                accent=C.from_hex(0x059669),
                rect=(rx - ob_w, by + 4.0, ob_w, 26.0),
            )
            rx -= ob_w + 6.0

        # Source jump + live Source Phrase swapper (`[↖] [Source ▼]`, `WRK-121`)
        src_slot = self._proc_fx_primary_source_slot(phrase)
        src_id = src_slot[1] if src_slot is not None else self._proc_fx_primary_source_id(phrase)
        if src_id is not None and cmd != "phrase.arrange":
            src_node = g.get(src_id)
            if src_slot is not None:
                # Cycle-safe candidate list: exclude self and all recursive downstream dependents!
                forbidden = {phrase.id} | set(g.downstream(phrase.id, recursive=True))
                cand_phrases = [p for p in self._phrases() if p.id not in forbidden]
                dd_w = min(104.0 if compact else 145.0, max(76.0, (rx - lx) * 0.25 - 29.0))
                if lx + 26.0 + 3.0 + dd_w + 6.0 < rx:
                    nb.button(
                        "btn_pfx_goto_src",
                        "↖",
                        accent=C.from_hex(0x1E293B),
                        rect=(lx, by + 4.0, 26.0, 26.0),
                    )
                    lx += 29.0
                    src_opts = [(p.id, self._trunc(_display_name(p), dd_w - 16.0, 9.2)) for p in cand_phrases[:24]]
                    if not any(k == src_id for k, _ in src_opts):
                        src_opts.insert(0, (src_id, self._trunc(_display_name(src_node), dd_w - 16.0, 9.2)))
                    nb.dropdown("pfx_src_sel", "", src_opts, value=src_id, rect=(lx, by + 4.0, dd_w, 26.0))
                    lx += dd_w + 7.0
            else:
                src_w = min(132.0 if compact else 174.0, max(78.0, (rx - lx) * 0.25))
                if lx + src_w + 6.0 < rx:
                    nb.button(
                        "btn_pfx_goto_src",
                        self._trunc(f"↖ {_display_name(src_node)}", src_w - 10.0, 9.6),
                        accent=C.from_hex(0x1E293B),
                        rect=(lx, by + 4.0, src_w, 26.0),
                    )
                    lx += src_w + 8.0

        # Command-specific live parameter controls (strictly bounded within `[lx, rx]`)
        def _place_dd(wid: str, opts: list[tuple[str, str]], cur_v: str, w: float) -> None:
            nonlocal lx
            if lx + w <= rx:
                nb.dropdown(wid, "", opts, value=cur_v, rect=(lx, by + 4.0, w, 26.0))
                lx += w + 5.0

        def _place_btn(wid: str, lbl: str, acc: int, w: float) -> None:
            nonlocal lx
            if lx + w <= rx:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=(lx, by + 4.0, w, 26.0))
                lx += w + 5.0

        if cmd == "phrase.arpeggiate":
            pat_opts, pat_v = _closest_opt(_ARP_PAT_OPTS, params.get("pattern", "up"))
            rate_opts, rate_v = _closest_opt(_ARP_RATE_OPTS, params.get("rate_beats", 0.25))
            oct_opts, oct_v = _closest_opt(_ARP_OCT_OPTS, params.get("octaves", 1))
            gate_opts, gate_v = _closest_opt(_ARP_GATE_OPTS, params.get("gate", 0.85))
            _place_dd("pfx_arp_pat", pat_opts, pat_v, 96.0 if compact else 112.0)
            _place_dd("pfx_arp_rate", rate_opts, rate_v, 64.0 if compact else 72.0)
            _place_dd("pfx_arp_oct", oct_opts, oct_v, 64.0 if compact else 72.0)
            _place_dd("pfx_arp_gate", gate_opts, gate_v, 82.0 if compact else 94.0)
            _place_btn("btn_pfx_seed_rnd", f"✦ S{int(params.get('seed', 42))}", 0x334155, 62.0 if compact else 70.0)
        elif cmd == "phrase.harmonize":
            deg_opts, deg_v = _closest_opt(_HARM_DEG_OPTS, params.get("degree", 3))
            inc_src = bool(params.get("include_source", False))
            _place_dd("pfx_harm_deg", deg_opts, deg_v, 76.0)
            _place_btn("btn_pfx_harm_layer", "+ Source Layer" if inc_src else "Harmony Only", 0x059669 if inc_src else 0x334155, 114.0)
        elif cmd == "phrase.apply_rhythm":
            rhy_ids = phrase.origin.inputs.get("rhythm", ())
            cur_rhy = str(rhy_ids[0]) if rhy_ids else ""
            rhy_cands = [p for p in self._phrases() if p.id != phrase.id and bool(p.payload.get("notes"))]
            rhy_opts = [(p.id, self._trunc(_display_name(p), 116.0, 9.2)) for p in rhy_cands[:16]]
            if cur_rhy and not any(k == cur_rhy for k, _ in rhy_opts) and cur_rhy in g:
                rhy_opts.insert(0, (cur_rhy, self._trunc(_display_name(g.get(cur_rhy)), 116.0, 9.2)))
            mode_opts, mode_v = _closest_opt(_RHY_MODE_OPTS, params.get("mode", "chord"))
            oct_opts, oct_v = _closest_opt(_ARP_OCT_OPTS, params.get("octaves", 1))
            gate_opts, gate_v = _closest_opt(_RHY_GATE_OPTS, params.get("gate", 0.9))
            if rhy_opts:
                _place_dd("pfx_rhy_src", rhy_opts, cur_rhy or rhy_opts[0][0], 112.0 if compact else 134.0)
            _place_dd("pfx_rhy_mode", mode_opts, mode_v, 86.0 if compact else 98.0)
            _place_dd("pfx_rhy_oct", oct_opts, oct_v, 64.0)
            _place_dd("pfx_rhy_gate", gate_opts, gate_v, 82.0 if compact else 92.0)
        elif cmd == "phrase.transpose":
            semi = int(params.get("semitones", 0) or 0)
            _place_btn("btn_pfx_tr_oct_dn", "−12", 0x334155, 42.0)
            _place_btn("btn_pfx_tr_dec", "−1", 0x334155, 36.0)
            if lx + 64.0 <= rx:
                sc.rounded_rect(lx, by + 5.0, 62.0, 24.0, corner_radius=4.0, fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x38BDF8))
                sc.text(lx + 10.0, by + 10.5, f"{semi:+d} st", font_size=10.0, mono=True, bold=True, color=C.from_hex(0x7DD3FC))
                lx += 67.0
            _place_btn("btn_pfx_tr_inc", "+1", 0x334155, 36.0)
            _place_btn("btn_pfx_tr_oct_up", "+12", 0x334155, 42.0)
        elif cmd == "phrase.rekey":
            fk = str(params.get("from_key") or "C major")
            tk = str(params.get("to_key") or "C major")
            oct_v = str(max(-1, min(1, int(params.get("octave_shift", 0) or 0))))
            try:
                fr, fm = split_key_signature(fk)
            except Exception:
                fr, fm = "C", "major"
            try:
                tr_r, tr_m = split_key_signature(tk)
            except Exception:
                tr_r, tr_m = "C", "major"
            r_opts = [(r, r) for r in REKEY_ROOTS]
            m_opts = [(m, REKEY_MODE_LABELS[m][:5] if compact else REKEY_MODE_LABELS[m]) for m in REKEY_MODES]
            o_opts = [("-1", "Oct −1"), ("0", "Oct 0"), ("1", "Oct +1")]
            _place_dd("pfx_rk_from_root", r_opts, fr, 46.0)
            _place_dd("pfx_rk_from_mode", m_opts, fm, 72.0 if compact else 88.0)
            if lx + 16.0 <= rx:
                sc.text(lx + 1.0, by + 10.5, "→", font_size=11.0, bold=True, color=C.from_hex(0x38BDF8))
                lx += 16.0
            _place_dd("pfx_rk_to_root", r_opts, tr_r, 46.0)
            _place_dd("pfx_rk_to_mode", m_opts, tr_m, 72.0 if compact else 88.0)
            _place_dd("pfx_rk_oct", o_opts, oct_v, 66.0)
        elif cmd == "phrase.humanize":
            t_opts, t_v = _closest_opt(_HUM_TIMING_OPTS, params.get("timing_beats", 0.02))
            v_opts, v_v = _closest_opt(_HUM_VEL_OPTS, params.get("vel_jitter", 10))
            _place_dd("pfx_hum_tim", t_opts, t_v, 92.0)
            _place_dd("pfx_hum_vel", v_opts, v_v, 80.0)
            _place_btn("btn_pfx_seed_rnd", f"✦ S{int(params.get('seed', 42))}", 0x334155, 68.0)
        elif cmd == "phrase.counterpoint":
            st_opts, st_v = _closest_opt(_CP_STYLE_OPTS, params.get("style", "contrary"))
            rg_opts, rg_v = _closest_opt(_CP_REG_OPTS, params.get("register", "auto"))
            ln_opts, ln_v = _closest_opt(_CP_LENS_OPTS, params.get("lens", "strict"))
            _place_dd("pfx_cp_style", st_opts, st_v, 88.0)
            _place_dd("pfx_cp_reg", rg_opts, rg_v, 84.0)
            _place_dd("pfx_cp_lens", ln_opts, ln_v, 68.0)
            _place_btn("btn_pfx_seed_rnd", f"✦ S{int(params.get('seed', 0))}", 0x334155, 66.0)
        elif cmd == "phrase.voicing":
            sh_opts, sh_v = _closest_opt(_VOIC_SHAPE_OPTS, params.get("shape", "keep"))
            ba_opts, ba_v = _closest_opt(_VOIC_OCT_OPTS, params.get("bass_oct", 0))
            to_opts, to_v = _closest_opt(_VOIC_OCT_OPTS, params.get("top_oct", 0))
            _place_dd("pfx_voic_shape", sh_opts, sh_v, 84.0)
            _place_dd("pfx_voic_bass", ba_opts, ba_v, 76.0)
            _place_dd("pfx_voic_top", to_opts, to_v, 76.0)
        elif cmd == "phrase.repeat":
            rp_opts, rp_v = _closest_opt(_REPEAT_OPTS, params.get("times", 2))
            _place_dd("pfx_rep_times", rp_opts, rp_v, 72.0)
        elif cmd == "phrase.scale_time":
            sf_opts, sf_v = _closest_opt(_SCALE_TIME_OPTS, params.get("factor", 0.5))
            _place_dd("pfx_scale_fac", sf_opts, sf_v, 102.0)
        elif cmd == "phrase.invert":
            dia = bool(params.get("diatonic", True))
            _place_btn("btn_pfx_inv_dia", "Diatonic (Key)" if dia else "Chromatic", 0x059669 if dia else 0x7C3AED, 118.0)
        elif cmd == "phrase.slice":
            sb = float(params.get("start_bar", 0.0) or 0.0)
            eb_raw = params.get("end_bar")
            eb_s = f"{float(eb_raw):g}" if eb_raw is not None else "end"
            _place_btn("btn_pfx_sl_s_dec", "S−", 0x334155, 34.0)
            _place_btn("btn_pfx_sl_s_inc", "S+", 0x334155, 34.0)
            if lx + 82.0 <= rx:
                sc.text(lx + 4.0, by + 10.5, f"Bars {sb:g}..{eb_s}", font_size=9.8, mono=True, bold=True, color=C.from_hex(0x67E8F9))
                lx += 86.0
            _place_btn("btn_pfx_sl_e_dec", "E−", 0x334155, 34.0)
            _place_btn("btn_pfx_sl_e_inc", "E+", 0x334155, 34.0)
        elif cmd == "phrase.split":
            side_lbl = "Left (Pt 1)" if phrase.origin.output_key == "left" else "Right (Pt 2)"
            cut_b = float(params.get("cut_beat", 4.0) or 4.0)
            _place_btn("btn_pfx_sp_dec", "Cut −", 0x334155, 52.0)
            if lx + 132.0 <= rx:
                sc.rounded_rect(lx, by + 5.0, 128.0, 24.0, corner_radius=4.0, fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x06B6D4))
                sc.text(lx + 8.0, by + 10.5, f"{side_lbl} @ {cut_b:g}b", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x67E8F9))
                lx += 133.0
            _place_btn("btn_pfx_sp_inc", "Cut +", 0x334155, 52.0)
        elif cmd == "phrase.arrange":
            blks = list(params.get("blocks") or ())
            lb = float(phrase.payload.get("length_bars", 8.0))
            if lx + 60.0 < rx:
                sc.text(
                    lx + 4.0, by + 10.5,
                    self._trunc(f"Motif Board · {len(blks)} block(s) · {lb:g} bars — live derived arrangement", rx - lx - 10.0, 9.8, mono=True),
                    font_size=9.8, mono=True, color=C.from_hex(0xCBD5E1),
                )
        else:
            if lx + 60.0 < rx:
                sc.text(
                    lx + 4.0, by + 10.5,
                    self._trunc(f"Live derived ({cmd}) — edits to source mark STALE", rx - lx - 10.0, 9.6, mono=True),
                    font_size=9.6, mono=True, color=C.from_hex(0x94A3B8),
                )
