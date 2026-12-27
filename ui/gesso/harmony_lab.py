"""Functional Harmony `♫ Chd` Studio & Piano Roll Harmonic Tone-Role Renderer (`SPEC-081` / `WRK-083`).

Extracted into a dedicated mixin (`GessoHarmonyLabMixin`, inherited by `GessoLabMixin`)
to keep `lab.py`, `phrase_score.py`, and `gesso_app.py` cleanly below the 2,000-line `L02` budget.
"""
from __future__ import annotations

from core.harmony import (
    FUNCTION_COLORS,
    FUNCTION_SHORT,
    ChordSlotAnalysis,
    ChordSubstitute,
    analyze_progression,
    classify_pitch_tone_role,
    infer_chord_root_pc,
    modal_characteristic_pcs,
    mode_characteristic_summary,
    replace_progression_slot,
    suggest_substitutes,
)
from core.procedural import (
    chord_presets_for_key,
    count_progression_bars,
    format_progression_preview,
    parse_key_signature,
)
from .shared import *  # noqa: F401,F403

_HARMONY_SECTION_OPTS: list[tuple[str, str]] = [
    ("verse", "Verse"),
    ("pre_chorus", "Pre-Ch"),
    ("chorus", "Chorus"),
    ("bridge", "Bridge"),
    ("floating", "No-I Float"),
    ("drone", "Drone"),
]

_HARMONY_SPICE_OPTS: list[tuple[str, str]] = [
    ("0.15", "Mild"),
    ("0.40", "Rich"),
    ("0.78", "Wild"),
]

_SUB_CAT_COLORS: dict[str, int] = {
    "functional": 0x0369A1,
    "modal_color": 0x0E7490,
    "borrowed": 0x7E22CE,
    "extension": 0xB45309,
}

_MAX_CHORD_CARDS = 8
_MAX_SUB_BUTTONS = 6


class GessoHarmonyLabMixin:
    """Functional Harmony `♫ Chd` inspector + Piano Roll harmonic tone-role visual helpers."""

    def _ensure_harmony_ui_state(self) -> None:
        if not hasattr(self, "_lab_chd_section"):
            self._lab_chd_section: str = "verse"
        if not hasattr(self, "_lab_chd_spice"):
            self._lab_chd_spice: str = "0.40"
        if not hasattr(self, "_lab_chd_seed"):
            self._lab_chd_seed: int = 42
        if not hasattr(self, "_lab_chd_mel_id"):
            self._lab_chd_mel_id: str = ""
        if not hasattr(self, "_lab_chd_sel_slot"):
            self._lab_chd_sel_slot: int = 0
        if not hasattr(self, "_lab_chd_pins"):
            self._lab_chd_pins: set[int] = set()
        if not hasattr(self, "_lab_chd_last_subs"):
            self._lab_chd_last_subs: list[ChordSubstitute] = []
        if not hasattr(self, "_lab_chd_last_fit"):
            self._lab_chd_last_fit: float | None = None

    def _harmony_melody_candidates(self) -> list[Node]:
        cands = [
            p for p in self._phrases()
            if not (p.is_derived and getattr(p.origin, "command", "") in ("phrase.chords", "phrase.arrange"))
            and bool(p.payload.get("notes"))
        ]
        cands.sort(key=lambda p: (0 if p.id == self.selected_phrase_id else 1, _display_name(p).lower(), p.id))
        return cands

    def _harmony_selected_melody_payload(self) -> dict[str, Any] | None:
        self._ensure_harmony_ui_state()
        g = self.controller.graph
        mid = str(self._lab_chd_mel_id or "").strip()
        if mid and mid in g and g.get(mid).kind == "phrase":
            return dict(g.get(mid).payload)
        return None

    def _harmony_safe_analyze(self, prog: str, key: str) -> list[ChordSlotAnalysis]:
        try:
            return analyze_progression(prog, key=key)
        except Exception:
            return []

    def _harmony_safe_subs(self, prog: str, slot_idx: int, key: str) -> list[ChordSubstitute]:
        try:
            mel_p = self._harmony_selected_melody_payload()
            sp = float(self._lab_chd_spice or "0.40")
            return suggest_substitutes(prog, slot_idx, key=key, melody_payload=mel_p, spice=sp, limit=_MAX_SUB_BUTTONS)
        except Exception:
            return []

    def _bind_harmony_lab_handlers(self) -> None:
        """Register all `♫ Chd` Functional Harmony Studio event handlers on `self.notebook`."""
        self._ensure_harmony_ui_state()
        nb = self.notebook

        @nb.on_change("lab_chd_prog")
        def _on_lab_chd_prog(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_chd_prog = str(ev.get("value", ""))
            self._lab_chd_last_fit = None
            self._render_studio(ctx)

        @nb.on_change("lab_chd_bars")
        def _on_lab_chd_bars(ctx: Any) -> None:
            self._lab_chd_bars = str(ctx.value("lab_chd_bars"))
            self._render_studio(ctx)

        @nb.on_change("lab_chd_oct")
        def _on_lab_chd_oct(ctx: Any) -> None:
            self._lab_chd_oct = str(ctx.value("lab_chd_oct"))

        @nb.on_change("lab_chd_voicing")
        def _on_lab_chd_voicing(ctx: Any) -> None:
            self._lab_chd_voicing = str(ctx.value("lab_chd_voicing"))

        @nb.on_change("lab_chd_gate")
        def _on_lab_chd_gate(ctx: Any) -> None:
            self._lab_chd_gate = str(ctx.value("lab_chd_gate"))

        @nb.on_change("lab_chd_section")
        def _on_lab_chd_section(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_section = str(ctx.value("lab_chd_section") or "verse")
            self._render_studio(ctx)

        @nb.on_change("lab_chd_spice")
        def _on_lab_chd_spice(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_spice = str(ctx.value("lab_chd_spice") or "0.40")
            self._render_studio(ctx)

        @nb.on_change("lab_chd_mel_sel")
        def _on_lab_chd_mel_sel(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_mel_id = str(ctx.value("lab_chd_mel_sel") or "")
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_gen")
        def _on_lab_chd_gen(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_seed = (int(self._lab_chd_seed) + 17) % 997 + 1
            raw_b = (self._lab_chd_bars or "auto").strip().lower()
            bars_n = 4 if raw_b in ("", "auto", "none") else max(1, min(16, int(round(float(raw_b)))))
            res = self.run_command(
                format_command(
                    "harmony.generate",
                    section=self._lab_chd_section,
                    bars=bars_n,
                    spice=float(self._lab_chd_spice or "0.40"),
                    seed=self._lab_chd_seed,
                ),
                ctx=ctx,
                toast=True,
            )
            if res.ok and res.data.get("progression"):
                self._lab_chd_prog = str(res.data["progression"])
                self._lab_chd_pins.clear()
                self._lab_chd_sel_slot = 0
                self._lab_chd_last_fit = None
                self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_fill")
        def _on_lab_chd_fill(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_seed = (int(self._lab_chd_seed) + 23) % 997 + 1
            prog = self._lab_chd_prog.strip() or chord_presets_for_key(self._get_key())[0][1]
            pins_s = ",".join(str(i) for i in sorted(self._lab_chd_pins)) if self._lab_chd_pins else None
            res = self.run_command(
                format_command(
                    "harmony.inpaint",
                    prog,
                    pins=pins_s,
                    section=self._lab_chd_section,
                    spice=float(self._lab_chd_spice or "0.40"),
                    seed=self._lab_chd_seed,
                ),
                ctx=ctx,
                toast=True,
            )
            if res.ok and res.data.get("progression"):
                self._lab_chd_prog = str(res.data["progression"])
                self._lab_chd_last_fit = None
                self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_from_mel")
        def _on_lab_chd_from_mel(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            mel_id = str(self._lab_chd_mel_id or "").strip()
            if not mel_id:
                cands = self._harmony_melody_candidates()
                if not cands:
                    ctx.toast("No melody phrase with notes to harmonize")
                    return
                mel_id = cands[0].id
                self._lab_chd_mel_id = mel_id
            self._lab_chd_seed = (int(self._lab_chd_seed) + 11) % 997 + 1
            res = self.run_command(
                format_command(
                    "harmony.from_melody",
                    mel_id,
                    section=self._lab_chd_section,
                    spice=float(self._lab_chd_spice or "0.40"),
                    seed=self._lab_chd_seed,
                ),
                ctx=ctx,
                toast=True,
            )
            if res.ok and res.data.get("progression"):
                self._lab_chd_prog = str(res.data["progression"])
                self._lab_chd_bars = "auto"
                self._lab_chd_pins.clear()
                self._lab_chd_sel_slot = 0
                self._lab_chd_last_fit = res.data.get("melody_fit")
                self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_pin")
        def _on_lab_chd_pin(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            si = int(self._lab_chd_sel_slot)
            if si in self._lab_chd_pins:
                self._lab_chd_pins.discard(si)
            else:
                self._lab_chd_pins.add(si)
            self._render_studio(ctx)

        for _si in range(_MAX_CHORD_CARDS):
            def _make_slot_click(idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    self._ensure_harmony_ui_state()
                    self._lab_chd_sel_slot = idx
                    self._render_studio(ctx)
                return _h
            nb.on_click(f"btn_lab_chd_slot_{_si}")(_make_slot_click(_si))

        for _sub_i in range(_MAX_SUB_BUTTONS):
            def _make_sub_click(idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    self._ensure_harmony_ui_state()
                    subs = list(self._lab_chd_last_subs or ())
                    if idx >= len(subs):
                        return
                    chosen = subs[idx]
                    prog = self._lab_chd_prog.strip()
                    try:
                        self._lab_chd_prog = replace_progression_slot(prog, self._lab_chd_sel_slot, chosen.token)
                    except Exception:
                        return
                    ctx.toast(f"Slot {self._lab_chd_sel_slot + 1} → {chosen.token} ({chosen.sounding_name})")
                    self._render_studio(ctx)
                return _h
            nb.on_click(f"btn_lab_chd_sub_{_sub_i}")(_make_sub_click(_sub_i))

        for _p_idx, _pid_btn in enumerate(("btn_lab_chd_p1", "btn_lab_chd_p2", "btn_lab_chd_p3")):
            def _make_chd_preset(idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    self._ensure_harmony_ui_state()
                    presets = chord_presets_for_key(self._get_key())
                    self._lab_chd_prog = presets[idx][1]
                    self._lab_chd_pins.clear()
                    self._lab_chd_sel_slot = 0
                    self._lab_chd_last_fit = None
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
            cur_p = self._active_phrase()
            ts_v = str(cur_p.payload.get("time_sig") or "4/4") if cur_p is not None else "4/4"
            res = self.run_command(
                format_command(
                    "phrase.chords",
                    prog,
                    bars=bars_v,
                    octave=oct_v,
                    voicing=self._lab_chd_voicing,
                    gate=gate_v,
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

    def _render_lab_harmony_tab(
        self,
        ctx: Any,
        *,
        ix: float,
        iy: float,
        iw: float,
        max_y: float,
        sel_blk: dict[str, Any] | None,
    ) -> None:
        """Render the Functional Harmony `♫ Chd` Studio inside `ƒ Lab`'s right inspector (`SPEC-081`)."""
        self._ensure_harmony_ui_state()
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cur_key = self._get_key()

        # 1. Header + Key badge
        sc.text(ix, iy, "Harmony Studio", font_size=10.0, bold=True, color=C.from_hex(0x34D399))
        key_badge = f"Key: {cur_key}"
        sc.text(
            ix + max(106.0, iw - len(key_badge) * 5.5), iy + 1.0,
            self._trunc(key_badge, max(64.0, iw - 106.0), 8.6),
            font_size=8.6, mono=True, bold=True, color=C.from_hex(0x38BDF8),
        )

        # 2. Progression text input
        nb.text_input(
            "lab_chd_prog", "",
            value=self._lab_chd_prog,
            placeholder="I | V | vi | IV  or  vi | ? | ? | V",
            rect=(ix, iy + 15.0, iw, 24.0),
        )

        # 3. Workflow Row 1: Top-Down Section + Spice + Gen + Pin-Inpaint Fill
        ry1 = iy + 43.0
        nb.dropdown("lab_chd_section", "", _HARMONY_SECTION_OPTS, value=self._lab_chd_section, rect=(ix, ry1, 78.0, 22.0))
        nb.dropdown("lab_chd_spice", "", _HARMONY_SPICE_OPTS, value=self._lab_chd_spice, rect=(ix + 81.0, ry1, 56.0, 22.0))
        nb.button("btn_lab_chd_gen", "✦ Gen", accent=C.from_hex(0x059669), rect=(ix + 140.0, ry1, 47.0, 22.0))
        nb.button("btn_lab_chd_fill", "✦ Fill", accent=C.from_hex(0x0284C7), rect=(ix + 190.0, ry1, iw - 190.0, 22.0))

        # 4. Workflow Row 2: Bottom-Up Melody -> Chords Viterbi
        ry2 = iy + 69.0
        mel_cands = self._harmony_melody_candidates()
        mel_opts: list[tuple[str, str]] = [("", "Melody: (none)")] + [
            (m.id, self._trunc(_display_name(m), 116.0, 8.6)) for m in mel_cands[:16]
        ]
        if self._lab_chd_mel_id and not any(k == self._lab_chd_mel_id for k, _ in mel_opts):
            self._lab_chd_mel_id = ""
        if not self._lab_chd_mel_id and mel_cands:
            self._lab_chd_mel_id = mel_cands[0].id
        nb.dropdown("lab_chd_mel_sel", "", mel_opts, value=self._lab_chd_mel_id, rect=(ix, ry2, iw - 82.0, 22.0))
        nb.button("btn_lab_chd_from_mel", "♪ From Mel", accent=C.from_hex(0x7C3AED), rect=(ix + iw - 79.0, ry2, 79.0, 22.0))

        # 5. Color-Coded Interactive Functional Chord Cards (up to 8 visible slots in 1–2 rows)
        raw_prog = self._lab_chd_prog.strip()
        slots = self._harmony_safe_analyze(raw_prog, cur_key)
        if slots:
            self._lab_chd_sel_slot = max(0, min(self._lab_chd_sel_slot, len(slots) - 1))
            self._lab_chd_pins = {i for i in self._lab_chd_pins if 0 <= i < len(slots)}
        else:
            self._lab_chd_sel_slot = 0
            self._lab_chd_pins.clear()

        cur_y = iy + 96.0
        vis_slots = slots[:_MAX_CHORD_CARDS]
        if vis_slots:
            cols = min(4, max(1, len(vis_slots)))
            cw = (iw - (cols - 1) * 4.0) / float(cols)
            ch = 32.0
            for si, sl in enumerate(vis_slots):
                row_i = si // 4
                col_i = si % 4
                cx_c = ix + col_i * (cw + 4.0)
                cy_c = cur_y + row_i * (ch + 4.0)
                fcol = FUNCTION_COLORS.get(sl.function, 0x38BDF8)
                is_sel = si == self._lab_chd_sel_slot
                is_pin = si in self._lab_chd_pins
                # Crisp card label: Roman / Sounding + pin star
                pin_pfx = "★" if is_pin else ""
                f_pip = FUNCTION_SHORT.get(sl.function, "·")
                card_lbl = f"{pin_pfx}{sl.token}" if sl.sounding_name == sl.token else f"{pin_pfx}{sl.token}·{sl.sounding_name}"
                nb.button(
                    f"btn_lab_chd_slot_{si}",
                    self._trunc(card_lbl, cw - 6.0, 8.2),
                    accent=C.from_hex(fcol if is_sel else 0x131D33),
                    rect=(cx_c, cy_c, cw, ch),
                )
                # Colored top accent strip & selection ring
                sc.rounded_rect(cx_c + 1.0, cy_c + 1.0, cw - 2.0, 3.0, corner_radius=1.5, fill=C.from_hex(fcol))
                if is_sel:
                    sc.rounded_rect(cx_c, cy_c, cw, ch, corner_radius=4.0, fill=C(0, 0, 0, 0), border_width=1.4, border_color=C.from_hex(0xF8FAFC))
                sc.text(cx_c + cw - 10.0, cy_c + ch - 11.0, f_pip, font_size=7.4, mono=True, bold=True, color=C.from_hex(0x0F172A if is_sel else fcol))
            rows_used = (len(vis_slots) + 3) // 4
            cur_y += rows_used * (ch + 4.0) + 2.0
        else:
            # Fallback mode presets when empty
            chd_presets = chord_presets_for_key(cur_key)
            pw_c = (iw - 8.0) / 3.0
            for _pi, (_pbtn, (_plbl, _pprog)) in enumerate(zip(("btn_lab_chd_p1", "btn_lab_chd_p2", "btn_lab_chd_p3"), chd_presets)):
                nb.button(_pbtn, _plbl, accent=C.from_hex(0x1E293B), rect=(ix + (pw_c + 4.0) * _pi, cur_y, pw_c, 22.0))
            cur_y += 28.0

        # 6. "Why this chord?" Explanation Box + Pin Toggle
        if slots:
            sel_sl = slots[self._lab_chd_sel_slot]
            fcol = FUNCTION_COLORS.get(sel_sl.function, 0x38BDF8)
            why_h = 54.0
            sc.rounded_rect(ix, cur_y, iw, why_h, corner_radius=5.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))
            sc.rounded_rect(ix, cur_y + 2.0, 3.5, why_h - 4.0, corner_radius=1.5, fill=C.from_hex(fcol))
            fit_tag = f" · {int(round(self._lab_chd_last_fit * 100))}%" if self._lab_chd_last_fit is not None else ""
            hdr_s = f"#{self._lab_chd_sel_slot + 1} {sel_sl.token}→{sel_sl.sounding_name} · {sel_sl.role_label}{fit_tag}"
            sc.text(ix + 7.0, cur_y + 4.0, self._trunc(hdr_s, iw - 66.0, 8.2), font_size=8.2, bold=True, color=C.from_hex(fcol))
            is_pinned = self._lab_chd_sel_slot in self._lab_chd_pins
            nb.button(
                "btn_lab_chd_pin",
                "★ Pin" if is_pinned else "☆ Pin",
                accent=C.from_hex(0xD97706 if is_pinned else 0x1E293B),
                rect=(ix + iw - 54.0, cur_y + 2.0, 51.0, 18.0),
            )
            # Wrap explanation cleanly onto 2 short lines
            expl_txt = sel_sl.explanation
            split_at = 38
            if len(expl_txt) <= split_at:
                l1, l2 = expl_txt, ""
            else:
                cut = expl_txt.rfind(" ", 0, split_at)
                if cut < 16:
                    cut = split_at
                l1 = expl_txt[:cut].strip()
                l2 = expl_txt[cut:].strip()
            sc.text(ix + 7.0, cur_y + 22.0, self._trunc(l1, iw - 12.0, 8.0), font_size=8.0, color=C.from_hex(0xCBD5E1))
            if l2:
                sc.text(ix + 7.0, cur_y + 36.0, self._trunc(l2, iw - 12.0, 8.0), font_size=8.0, color=C.from_hex(0x94A3B8))
            cur_y += why_h + 5.0

            # 7. 1-Click Substitutes Strip (Functional / Modal / Borrowed / Extension)
            subs = self._harmony_safe_subs(raw_prog, self._lab_chd_sel_slot, cur_key)
            self._lab_chd_last_subs = subs
            if subs and (cur_y + 58.0 <= max_y - 98.0):
                sc.text(ix, cur_y, "Substitutes (click to swap):", font_size=8.2, mono=True, color=C.from_hex(0x94A3B8))
                cur_y += 13.0
                sw3 = (iw - 8.0) / 3.0
                for sub_i, sub in enumerate(subs[:_MAX_SUB_BUTTONS]):
                    sr = sub_i // 3
                    scol = sub_i % 3
                    sx_b = ix + scol * (sw3 + 4.0)
                    sy_b = cur_y + sr * 23.0
                    full_sub = sub.token if sub.sounding_name == sub.token else f"{sub.token}·{sub.sounding_name}"
                    lbl_sub = full_sub if len(full_sub) <= 8 else sub.sounding_name
                    nb.button(
                        f"btn_lab_chd_sub_{sub_i}",
                        self._trunc(lbl_sub, sw3 - 8.0, 8.0),
                        accent=C.from_hex(_SUB_CAT_COLORS.get(sub.category, 0x334155)),
                        rect=(sx_b, sy_b, sw3, 20.0),
                    )
                sub_rows = (min(len(subs), _MAX_SUB_BUTTONS) + 2) // 3
                cur_y += sub_rows * 23.0 + 4.0
        else:
            self._lab_chd_last_subs = []

        # 8. Compact Bars / Octave / Voicing (with `Smooth`!) / Gate + Action Buttons
        hw = (iw - 6.0) / 2.0
        prog_n = count_progression_bars(self._lab_chd_prog)
        chd_bar_opts: list[tuple[str, str]] = [
            ("auto", f"Auto ({prog_n}b)"),
            ("1", "1 bar"), ("2", "2 bars"), ("3", "3 bars"), ("4", "4 bars"),
            ("5", "5 bars"), ("6", "6 bars"), ("7", "7 bars"), ("8", "8 bars"),
            ("12", "12 bars"), ("16", "16 bars"),
        ]
        if self._lab_chd_bars and not any(k == self._lab_chd_bars for k, _ in chd_bar_opts):
            chd_bar_opts.append((self._lab_chd_bars, f"{self._lab_chd_bars} bars"))
        nb.dropdown("lab_chd_bars", "", chd_bar_opts, value=self._lab_chd_bars, rect=(ix, cur_y, hw, 23.0))
        nb.dropdown(
            "lab_chd_oct", "",
            [("2", "Oct 2"), ("3", "Oct 3"), ("4", "Oct 4"), ("5", "Oct 5")],
            value=self._lab_chd_oct,
            rect=(ix + hw + 6.0, cur_y, hw, 23.0),
        )
        cur_y += 27.0
        nb.dropdown(
            "lab_chd_voicing", "",
            [
                ("smooth", "Smooth VL"),
                ("close", "Close"),
                ("open", "Open"),
                ("drop2", "Drop2"),
                ("shell", "Shell"),
                ("power", "Power"),
                ("spread", "Spread"),
            ],
            value=self._lab_chd_voicing,
            rect=(ix, cur_y, hw, 23.0),
        )
        nb.dropdown(
            "lab_chd_gate", "",
            [("0.5", "Gate 0.50"), ("0.8", "Gate 0.80"), ("0.95", "Gate 0.95"), ("1", "Gate 1.00")],
            value=self._lab_chd_gate,
            rect=(ix + hw + 6.0, cur_y, hw, 23.0),
        )
        cur_y += 29.0
        nb.button("btn_lab_chd_create", "✦ Create + Drop on Board", accent=C.from_hex(0x10B981), rect=(ix, cur_y, iw, 26.0))
        cur_y += 30.0
        sel_src = g.get(str(sel_blk["phrase_id"])) if (sel_blk and str(sel_blk.get("phrase_id")) in g) else None
        can_upd_chd = sel_src is not None and sel_src.is_derived and getattr(sel_src.origin, "command", "") == "phrase.chords"
        if can_upd_chd and (cur_y + 24.0 <= max_y):
            nb.button("btn_lab_chd_update", "↻ Update Selected Chords", accent=C.from_hex(0x0284C7), rect=(ix, cur_y, iw, 24.0))
            cur_y += 28.0
        if cur_y + 16.0 <= max_y:
            mc_sum = mode_characteristic_summary(cur_key)
            foot = f"◆ {mc_sum}" if mc_sum else "●T Home · ●S Travel · ●D Tens · ●M Mode · ●B Borrow"
            sc.text(ix, cur_y, self._trunc(foot, iw, 7.8), font_size=7.8, mono=True, color=C.from_hex(0x64748B))

    # --- Piano Roll Harmonic Tone-Role Distinction (`SPEC-081` / `WRK-083`) ---

    def _draw_pr_key_rail_modal_pip(
        self,
        sc: Any,
        C: Any,
        *,
        px: float,
        ry: float,
        row_h: float,
        pitch: int,
        key_str: str,
        drum_lbl: str | None,
    ) -> None:
        """Draw crisp left-edge Tonic (sky) & Modal Characteristic Color (cyan) pips on Piano Roll key rail."""
        if drum_lbl:
            return
        try:
            k_pc, mode = parse_key_signature(key_str)
        except Exception:
            return
        pc = int(pitch) % 12
        if pc == k_pc:
            sc.rounded_rect(px + 1.0, ry + 1.0, 3.0, max(2.0, row_h - 3.0), corner_radius=1.0, fill=C.from_hex(0x38BDF8))
        elif mode not in ("major", "minor") and pc in modal_characteristic_pcs(key_str):
            sc.rounded_rect(px + 1.0, ry + 1.0, 3.5, max(2.0, row_h - 3.0), corner_radius=1.0, fill=C.from_hex(0x22D3EE))

    def _draw_pr_mask_tone_roles(
        self,
        sc: Any,
        C: Any,
        *,
        mask_node: Node,
        key_str: str,
        grid_x: float,
        grid_y0: float,
        grid_w: float,
        row_h: float,
        px: float,
        pw: float,
        total_beats: float,
        visible_rows: int,
    ) -> tuple[list[dict[str, Any]], float]:
        """Paint Root, Chord Tone, Modal Color, and Tension rows for active Phrase Mask (`SPEC-081`)."""
        m_spans, m_total = compute_phrase_mask_spans(mask_node.payload)
        if not m_spans or m_total <= 0.0:
            return [], 0.0
        vis_start_b = max(0.0, self.pr_left_beat)
        vis_end_b = min(total_beats, self.pr_left_beat + grid_w / max(10.0, self.pr_px_per_beat) + 1.0)
        k_start = max(0, int(math.floor(vis_start_b / m_total)))
        k_end = int(math.ceil(vis_end_b / m_total))

        # Distinct translucent harmonic layer fills
        root_exact = C(16, 185, 129, 118)
        root_oct = C(16, 185, 129, 76)
        root_bdr = C(110, 231, 183, 175)
        chd_exact = C(52, 211, 153, 86)
        chd_oct = C(16, 185, 129, 44)
        chd_bdr = C(110, 231, 183, 120)
        mod_fill = C(6, 182, 212, 54)
        mod_bdr = C(34, 211, 238, 125)
        ten_fill = C(245, 158, 11, 28)

        enriched_spans: list[dict[str, Any]] = []
        for sp in m_spans:
            ep = dict(sp)
            ep["root_pc"] = infer_chord_root_pc(sorted(sp.get("pitches") or ()))
            enriched_spans.append(ep)

        for k_rep in range(k_start, k_end + 1):
            off_b = k_rep * m_total
            if off_b >= total_beats - 1e-4:
                break
            for sp in enriched_spans:
                s_b = off_b + float(sp["start_beat"])
                e_b = min(total_beats, off_b + float(sp["end_beat"]))
                if e_b <= vis_start_b or s_b >= vis_end_b:
                    continue
                mx0 = max(grid_x, grid_x + (s_b - self.pr_left_beat) * self.pr_px_per_beat)
                mx1 = min(px + pw, grid_x + (e_b - self.pr_left_beat) * self.pr_px_per_beat)
                mw_s = mx1 - mx0
                if mw_s <= 1.0:
                    continue
                pcs_s = sp["pcs"]
                exact_ps = sp["pitches"]
                rpc = sp["root_pc"]
                for r in range(visible_rows):
                    pitch = self.pr_top_pitch - r
                    role = classify_pitch_tone_role(pitch, key=key_str, chord_pcs=pcs_s, chord_root_pc=rpc)
                    if role == "outside":
                        continue
                    ry = grid_y0 + r * row_h
                    is_exact = pitch in exact_ps
                    if role == "root":
                        fill_c = root_exact if is_exact else root_oct
                        bdr_w, bdr_c = (1.0 if is_exact else 0.6), root_bdr
                    elif role == "chord_tone":
                        fill_c = chd_exact if is_exact else chd_oct
                        bdr_w, bdr_c = (0.8 if is_exact else 0.0), chd_bdr
                    elif role == "modal_color":
                        fill_c = mod_fill
                        bdr_w, bdr_c = 0.7, mod_bdr
                    else:  # "tension" (in-scale 9th / 11th / 13th)
                        fill_c = ten_fill
                        bdr_w, bdr_c = 0.0, C(0, 0, 0, 0)
                    sc.rounded_rect(
                        mx0 + 0.5, ry + 0.5, max(2.0, mw_s - 1.0), max(2.0, row_h - 2.0),
                        corner_radius=2.0,
                        fill=fill_c,
                        border_width=bdr_w,
                        border_color=bdr_c,
                    )
        return enriched_spans, m_total

    def _pr_note_tone_role(
        self,
        *,
        enriched_spans: Sequence[Mapping[str, Any]],
        mask_total: float,
        start_beat: float,
        pitch: int,
        key_str: str,
    ) -> str | None:
        """Resolve exact tone role (`root|chord_tone|modal_color|tension|outside`) for a placed note."""
        if not enriched_spans or mask_total <= 0.0:
            return None
        t = float(start_beat) % mask_total
        for sp in enriched_spans:
            if float(sp["start_beat"]) - 1e-4 <= t < float(sp["end_beat"]) - 1e-4:
                return classify_pitch_tone_role(
                    pitch,
                    key=key_str,
                    chord_pcs=sp["pcs"],
                    chord_root_pc=sp.get("root_pc"),
                )
        return None

    def _draw_pr_tone_role_legend(
        self,
        sc: Any,
        C: Any,
        *,
        px: float,
        py: float,
        pw: float,
        grid_y0: float,
        mask_active: bool,
        key_str: str,
    ) -> None:
        """Draw a compact unobtrusive harmonic tone-role legend pill on the Piano Roll ruler bar."""
        if mask_active:
            items = [
                ("● Chd", 0x34D399),
                ("◆ Col", 0x22D3EE),
                ("▲ Ten", 0xFBBF24),
                ("○ Out", 0xC084FC),
            ]
            leg_w = 186.0
            lx = px + pw - leg_w - 6.0
            ly = grid_y0 - 17.0
            if lx < px + 140.0:
                return
            sc.rounded_rect(
                lx, ly, leg_w, 15.0, corner_radius=3.5,
                fill=C(10, 16, 30, 215), border_width=0.8, border_color=C.from_hex(0x334155),
            )
            cx_i = lx + 6.0
            for txt, hx in items:
                sc.text(cx_i, ly + 2.5, txt, font_size=8.0, mono=True, bold=True, color=C.from_hex(hx))
                cx_i += 44.5
        else:
            mc_sum = mode_characteristic_summary(key_str)
            if not mc_sum:
                return
            lbl = f"◆ {mc_sum}"
            leg_w = min(220.0, max(110.0, len(lbl) * 5.2 + 12.0))
            lx = px + pw - leg_w - 6.0
            ly = grid_y0 - 17.0
            if lx < px + 160.0:
                return
            sc.rounded_rect(
                lx, ly, leg_w, 15.0, corner_radius=3.5,
                fill=C(8, 22, 34, 210), border_width=0.8, border_color=C.from_hex(0x0E7490),
            )
            sc.text(lx + 6.0, ly + 2.5, self._trunc(lbl, leg_w - 10.0, 8.0, mono=True), font_size=8.0, mono=True, bold=True, color=C.from_hex(0x22D3EE))
