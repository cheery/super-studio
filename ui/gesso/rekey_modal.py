"""Diatonic Source → Target Key & Mode Remapper Modal (`SPEC-109` / `WRK-132`).

Provides:
  - `Re-Key` button in Phrase Editor Piano Roll header (and `Re-Key…` in Phrase context menu)
  - Sleek `layer=10` Source/Target Key Picker modal:
    * Source Key (`From`): Root (`C..B`) + Mode (`Major..Locrian`) + `✦ Detect` + `#key`
    * Target Key (`To`): Root (`C..B`) + Mode (`Major..Locrian`) + `⇅ Swap` + `Oct` (`-1/0/+1`)
    * Live 7-note scale-degree mapping preview (`D E F G A Bb C` -> `G A B C D E F#`)
    * 1-click `✓ Apply to Phrase` (in-place 1-step Undo) and `✦ Derive Live Copy` (`phrase.rekey` DAG node)
"""
from __future__ import annotations

from typing import Any

from core.rekey import (
    REKEY_MODES,
    REKEY_MODE_LABELS,
    REKEY_ROOTS,
    format_key_signature,
    nearest_root_shift,
    scale_note_names,
    split_key_signature,
)
from core.procedural import SCALE_INTERVALS, parse_key_signature
from engine.finnish import detect_key
from .shared import *  # noqa: F401,F403

_RK_ROOT_OPTS: list[tuple[str, str]] = [(r, r) for r in REKEY_ROOTS]
_RK_MODE_OPTS: list[tuple[str, str]] = [(m, REKEY_MODE_LABELS[m]) for m in REKEY_MODES]
_RK_OCT_OPTS: list[tuple[str, str]] = [("-1", "Oct −1"), ("0", "Oct 0"), ("1", "Oct +1")]


class GessoRekeyModalMixin:
    def _init_rekey_modal_state(self) -> None:
        self.show_rekey_modal: bool = False
        self._rk_from_root: str = "C"
        self._rk_from_mode: str = "major"
        self._rk_to_root: str = "G"
        self._rk_to_mode: str = "major"
        self._rk_oct_shift: int = 0
        self._rk_detect_hint: str = ""
        self._rk_user_picked_to: bool = False

    def _prefill_rekey_from_phrase(self, phrase: Node | None) -> None:
        """Seed `From` (and default `To` if untouched) from the active phrase or `#project.key`."""
        self._rk_detect_hint = ""
        src_key = ""
        dst_key = ""
        if phrase is not None:
            if phrase.is_derived and phrase.origin is not None and phrase.origin.command == "phrase.rekey":
                p = phrase.origin.params or {}
                src_key = str(p.get("from_key") or "").strip()
                dst_key = str(p.get("to_key") or "").strip()
                self._rk_oct_shift = max(-1, min(1, int(p.get("octave_shift", 0) or 0)))
            else:
                kcs = phrase.payload.get("key_changes") or ()
                for kc in kcs:
                    if isinstance(kc, Mapping) and int(kc.get("bar", 0)) == 1 and str(kc.get("key") or "").strip():
                        src_key = str(kc["key"]).strip()
                        break
        if not src_key:
            src_key = self._get_key() or "C major"
        try:
            self._rk_from_root, self._rk_from_mode = split_key_signature(src_key)
        except Exception:
            self._rk_from_root, self._rk_from_mode = "C", "major"

        if dst_key:
            try:
                self._rk_to_root, self._rk_to_mode = split_key_signature(dst_key)
            except Exception:
                pass
        elif not self._rk_user_picked_to:
            # Suggest opposite mode (minor <-> major) on same root if untouched, so preview immediately shows a real transform.
            self._rk_to_root = self._rk_from_root
            self._rk_to_mode = "major" if self._rk_from_mode != "major" else "minor"

    def _open_rekey_modal_for_phrase(self, phrase_id: str | None = None, *, ctx: Any = None) -> None:
        if phrase_id and phrase_id in self.controller.graph:
            if self.focal_node_id != phrase_id or self.view_mode != "editor":
                self.run_command(format_command("view.focus", phrase_id, open_editor=True), ctx=ctx, toast=False)
        phrase = self._active_phrase()
        self._context_menu = None
        self.show_help = False
        self.show_compose = False
        self.show_song_info = False
        self.show_song_form = False
        self._prefill_rekey_from_phrase(phrase)
        self.show_rekey_modal = True

    def _wire_rekey_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_pr_rekey")
        def _on_open_rekey(ctx: Any) -> None:
            if self.show_rekey_modal:
                self.show_rekey_modal = False
                return
            self._open_rekey_modal_for_phrase(ctx=ctx)

        @nb.on_click("btn_rk_close")
        def _on_rk_close(_ctx: Any) -> None:
            self.show_rekey_modal = False

        @nb.on_click("btn_rk_cancel")
        def _on_rk_cancel(_ctx: Any) -> None:
            self.show_rekey_modal = False

        @nb.on_change("rk_from_root")
        def _on_rk_from_root(ctx: Any) -> None:
            val = str(ctx.value("rk_from_root") or "").strip()
            if val in REKEY_ROOTS:
                self._rk_from_root = val
                self._rk_detect_hint = ""

        @nb.on_change("rk_from_mode")
        def _on_rk_from_mode(ctx: Any) -> None:
            val = str(ctx.value("rk_from_mode") or "").strip().lower()
            if val in REKEY_MODES:
                self._rk_from_mode = val
                self._rk_detect_hint = ""

        @nb.on_change("rk_to_root")
        def _on_rk_to_root(ctx: Any) -> None:
            val = str(ctx.value("rk_to_root") or "").strip()
            if val in REKEY_ROOTS:
                self._rk_to_root = val
                self._rk_user_picked_to = True

        @nb.on_change("rk_to_mode")
        def _on_rk_to_mode(ctx: Any) -> None:
            val = str(ctx.value("rk_to_mode") or "").strip().lower()
            if val in REKEY_MODES:
                self._rk_to_mode = val
                self._rk_user_picked_to = True

        @nb.on_change("rk_oct_sel")
        def _on_rk_oct_sel(ctx: Any) -> None:
            try:
                self._rk_oct_shift = max(-1, min(1, int(str(ctx.value("rk_oct_sel") or "0"))))
            except ValueError:
                self._rk_oct_shift = 0

        @nb.on_click("btn_rk_detect")
        def _on_rk_detect(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            notes = list(phrase.payload.get("notes") or ())
            if not notes:
                self._rk_detect_hint = "No notes in phrase to detect"
                ctx.toast("No notes in phrase to detect key")
                return
            est = detect_key(notes)
            try:
                self._rk_from_root, self._rk_from_mode = split_key_signature(est.key)
                pct = int(round(float(est.in_scale_ratio) * 100.0))
                self._rk_detect_hint = f"Detected {est.key} ({pct}% in scale)"
                ctx.toast(self._rk_detect_hint)
            except Exception as exc:
                self._rk_detect_hint = str(exc)

        @nb.on_click("btn_rk_from_proj")
        def _on_rk_from_proj(_ctx: Any) -> None:
            pk = self._get_key() or "C major"
            try:
                self._rk_from_root, self._rk_from_mode = split_key_signature(pk)
                self._rk_detect_hint = f"Loaded #project.key ({pk})"
            except Exception:
                pass

        @nb.on_click("btn_rk_swap")
        def _on_rk_swap(_ctx: Any) -> None:
            self._rk_from_root, self._rk_to_root = self._rk_to_root, self._rk_from_root
            self._rk_from_mode, self._rk_to_mode = self._rk_to_mode, self._rk_from_mode
            self._rk_oct_shift = -self._rk_oct_shift
            self._rk_user_picked_to = True
            self._rk_detect_hint = ""

        @nb.on_click("btn_rk_apply")
        def _on_rk_apply(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            if not phrase.is_editable:
                ctx.toast("Derived phrase is read-only — click ✦ Derive Live Copy (or Thaw first)")
                return
            fk = format_key_signature(self._rk_from_root, self._rk_from_mode)
            tk = format_key_signature(self._rk_to_root, self._rk_to_mode)
            res = self.run_command(
                format_command(
                    "phrase.rekey",
                    phrase.id,
                    from_key=fk,
                    to_key=tk,
                    octave_shift=self._rk_oct_shift if self._rk_oct_shift else None,
                    in_place=True,
                ),
                ctx=ctx,
            )
            if res.ok:
                self.show_rekey_modal = False

        @nb.on_click("btn_rk_derive")
        def _on_rk_derive(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            fk = format_key_signature(self._rk_from_root, self._rk_from_mode)
            tk = format_key_signature(self._rk_to_root, self._rk_to_mode)
            res = self.run_command(
                format_command(
                    "phrase.rekey",
                    phrase.id,
                    from_key=fk,
                    to_key=tk,
                    octave_shift=self._rk_oct_shift if self._rk_oct_shift else None,
                ),
                ctx=ctx,
            )
            if res.ok:
                self.show_rekey_modal = False
                nid = str((res.data.get("node") or {}).get("id") or "")
                if nid and nid in self.controller.graph:
                    self.run_command(format_command("view.focus", nid, open_editor=True), ctx=ctx, toast=False)

    def _render_rekey_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        phrase = self._active_phrase()
        notes_n = len(phrase.payload.get("notes") or ()) if phrase is not None else 0
        is_ed = bool(phrase is not None and phrase.is_editable)

        mw = min(564.0, max(480.0, vw - 40.0))
        mh = 358.0
        mx = max(14.0, (vw - mw) * 0.5)
        my = max(36.0, (vh - mh) * 0.44)

        sc.hit_region("rekey_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)
        ov = self.gesso.ScreenCanvas()
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(2, 6, 23, 148))
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=10.0,
            fill=C.from_hex(0x0B1222), border_width=1.5, border_color=C.from_hex(0x6366F1),
        )
        ov.rounded_rect(mx + 1.0, my + 1.0, mw - 2.0, 38.0, corner_radius=9.0, fill=C.from_hex(0x111B33))
        ov.text(
            mx + 14.0, my + 11.5,
            "⇄ Re-Key Phrase  ·  Scale & Mode Remap",
            font_size=12.5, bold=True, color=C.from_hex(0xF8FAFC),
        )
        nb.button("btn_rk_close", "×", accent=C.from_hex(0x475569), rect=(mx + mw - 36.0, my + 7.0, 26.0, 24.0), layer=10)

        # Phrase subtitle + optional detection hint
        y = my + 48.0
        p_lbl = f"{_display_name(phrase)} · {notes_n} notes" if phrase is not None else "No active phrase"
        if phrase is not None and not is_ed:
            p_lbl += " (Derived · Read-Only)"
        ov.text(
            mx + 16.0, y,
            self._trunc(p_lbl, mw - 32.0, 10.0),
            font_size=10.0, bold=True, color=C.from_hex(0xCBD5E1),
        )
        if self._rk_detect_hint:
            ov.text(
                mx + mw - 224.0, y,
                self._trunc(self._rk_detect_hint, 208.0, 9.2, mono=True),
                font_size=9.2, mono=True, color=C.from_hex(0xA5B4FC),
            )

        # Row 1: FROM (Source Key)
        y = my + 74.0
        ov.text(mx + 16.0, y + 6.0, "FROM KEY", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x94A3B8))
        fx = mx + 98.0
        nb.dropdown("rk_from_root", "", _RK_ROOT_OPTS, value=self._rk_from_root, rect=(fx, y, 76.0, 28.0), layer=10)
        nb.dropdown("rk_from_mode", "", _RK_MODE_OPTS, value=self._rk_from_mode, rect=(fx + 82.0, y, 134.0, 28.0), layer=10)
        nb.button("btn_rk_detect", "✦ Detect", accent=C.from_hex(0x6366F1), rect=(fx + 224.0, y, 76.0, 28.0), layer=10)
        nb.button("btn_rk_from_proj", "#key", accent=C.from_hex(0x334155), rect=(fx + 306.0, y, 72.0, 28.0), layer=10)

        # Row 2: TO (Target Key) + Swap + Octave
        y = my + 114.0
        ov.text(mx + 16.0, y + 6.0, "TO KEY", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x38BDF8))
        nb.dropdown("rk_to_root", "", _RK_ROOT_OPTS, value=self._rk_to_root, rect=(fx, y, 76.0, 28.0), layer=10)
        nb.dropdown("rk_to_mode", "", _RK_MODE_OPTS, value=self._rk_to_mode, rect=(fx + 82.0, y, 134.0, 28.0), layer=10)
        nb.button("btn_rk_swap", "⇅ Swap", accent=C.from_hex(0x475569), rect=(fx + 224.0, y, 76.0, 28.0), layer=10)
        nb.dropdown("rk_oct_sel", "", _RK_OCT_OPTS, value=str(self._rk_oct_shift), rect=(fx + 306.0, y, 72.0, 28.0), layer=10)

        # Row 3: Live 7-note scale degree mapping preview card
        fk = format_key_signature(self._rk_from_root, self._rk_from_mode)
        tk = format_key_signature(self._rk_to_root, self._rk_to_mode)
        src_pc, src_m = parse_key_signature(fk)
        dst_pc, dst_m = parse_key_signature(tk)
        semi_shift = nearest_root_shift(src_pc, dst_pc) + self._rk_oct_shift * 12
        src_notes = scale_note_names(fk)
        dst_notes = scale_note_names(tk)
        src_ivs = SCALE_INTERVALS[src_m]
        dst_ivs = SCALE_INTERVALS[dst_m]

        py0 = my + 158.0
        ph0 = 114.0
        ov.rounded_rect(
            mx + 16.0, py0, mw - 32.0, ph0, corner_radius=7.0,
            fill=C.from_hex(0x0E182E), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        shift_tag = f"{semi_shift:+d} st"
        ov.text(
            mx + 26.0, py0 + 10.0,
            f"SCALE DEGREE MAP:  {fk}  →  {tk}   ({shift_tag})",
            font_size=9.8, mono=True, bold=True, color=C.from_hex(0x7DD3FC),
        )
        deg_w = (mw - 60.0) / 7.0
        for deg in range(7):
            cx_d = mx + 30.0 + deg * deg_w
            mode_changed = src_ivs[deg] != dst_ivs[deg]
            ov.text(cx_d + 10.0, py0 + 30.0, str(deg + 1), font_size=8.8, mono=True, color=C.from_hex(0x64748B))
            ov.text(cx_d + 6.0, py0 + 46.0, src_notes[deg], font_size=11.0, mono=True, bold=True, color=C.from_hex(0xCBD5E1))
            ov.text(
                cx_d + 10.0, py0 + 64.0,
                "↓",
                font_size=10.0, mono=True, bold=mode_changed,
                color=C.from_hex(0xFBBF24 if mode_changed else 0x475569),
            )
            ov.text(
                cx_d + 6.0, py0 + 82.0,
                dst_notes[deg],
                font_size=11.5, mono=True, bold=True,
                color=C.from_hex(0x34D399 if mode_changed else 0x38BDF8),
            )

        # Subtle helper line
        ov.text(
            mx + 16.0, my + 282.0,
            "Apply edits notes in place (1-step Ctrl+Z Undo) · Derive keeps both keys live in DAG.",
            font_size=9.2, color=C.from_hex(0x94A3B8),
        )

        # Row 4: Action Buttons
        by = my + 308.0
        nb.button(
            "btn_rk_apply",
            "✓ Apply to Phrase" if is_ed else "Read-Only (Use Derive)",
            accent=C.from_hex(0x059669 if is_ed else 0x334155),
            rect=(mx + 16.0, by, 196.0, 32.0),
            layer=10,
        )
        nb.button(
            "btn_rk_derive",
            "✦ Derive Live Copy",
            accent=C.from_hex(0x0284C7),
            rect=(mx + 220.0, by, 196.0, 32.0),
            layer=10,
        )
        nb.button(
            "btn_rk_cancel",
            "Cancel",
            accent=C.from_hex(0x334155),
            rect=(mx + mw - 104.0, by, 88.0, 32.0),
            layer=10,
        )
        ctx.patch_overlay("modal_popover", ov, z_layer=10)
