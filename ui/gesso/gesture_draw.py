"""Freehand Gesture & UPIC Canvas (`∿ Draw` Tab in Phrase Editor) (`SPEC-102` / `WRK-117`).

Gridless nocturnal gesture canvas where musicians paint:
  - `~ Arc`    : unquantized singing melodic legato contours with velocity breathing
  - `◌ Cloud`  : deterministic Xenakis/Eno stochastic droplet swarms
  - `≡ Ribbon` : sustained overlapping drone / chordal strata
  - `∿ Wave`   : live continuous `[0.0, 1.0]` WASM knob / expression automation curves
  - `× Erase`  : spatial radius eraser (also always available via right-click drag!)
"""
from __future__ import annotations

import math
import time
from typing import Any

from core.arrange import compute_phrase_mask_spans
from core.gesture_canvas import (
    StrokePoint,
    format_stroke_points,
    mask_pcs_at_beat,
    snap_pitch,
)
from core.harmony import scale_pitch_classes
from .shared import *  # noqa: F401,F403

GD_STRIP_H = 30.0
GD_LEFT_W = 36.0
GD_PAD_R = 10.0
GD_PAD_B = 18.0


def _gd_pitch_note_rgb(midi_pitch: int) -> tuple[int, int, int]:
    """Smooth, strictly clamped `[0..255]` RGB gradient: warm amber (C2) -> luminous teal-cyan (C4) -> violet (C6)."""
    t = max(0.0, min(1.0, (float(midi_pitch) - 36.0) / 48.0))
    if t <= 0.5:
        u = t * 2.0
        r = 245.0 * (1.0 - u) + 56.0 * u
        g = 158.0 * (1.0 - u) + 214.0 * u
        b = 90.0 * (1.0 - u) + 216.0 * u
    else:
        u = (t - 0.5) * 2.0
        r = 56.0 * (1.0 - u) + 168.0 * u
        g = 214.0 * (1.0 - u) + 128.0 * u
        b = 216.0 * (1.0 - u) + 250.0 * u
    return (
        max(0, min(255, int(round(r)))),
        max(0, min(255, int(round(g)))),
        max(0, min(255, int(round(b)))),
    )


class GessoGestureDrawMixin:
    def _init_gesture_draw_state(self) -> None:
        self._gd_brush: str = "arc"          # "arc" | "cloud" | "ribbon" | "wave" | "erase"
        self._gd_snap: str = "free"          # "free" | "key" | "mask"
        self._gd_density: float = 0.50       # 0.25 (sparse) | 0.50 (med) | 0.85 (fluid)
        self._gd_spread: float = 5.0         # cloud pitch spread in semitones
        self._gd_harmony: str = "fifth"      # "unison" | "fifth" | "triad" | "cluster"
        self._gd_vel: int = 84
        self._gd_seed: int = 1
        self._gd_wave_param: str = "knob.cutoff"
        self._gd_pitch_lo: float = 36.0      # C2
        self._gd_pitch_hi: float = 84.0      # C6
        self._gd_canvas_rect: tuple[float, float, float, float] = (0.0, 0.0, 400.0, 300.0)
        self._gd_view_beats: tuple[float, float] = (0.0, 16.0)
        self._gd_stroke: dict[str, Any] | None = None
        self._gd_last_aud_pitch: int = -1
        self._gd_last_aud_ts: float = 0.0

    def _gd_wave_knob_options(self, voice: Node | None) -> list[tuple[str, str]]:
        """Return selectable `knob.<id>` targets for the active voice's WASM cartridge."""
        opts: list[tuple[str, str]] = []
        seen: set[str] = set()
        if voice is not None:
            try:
                from engine.wasm_cartridge import resolve_cartridge

                cid = str(
                    (voice.payload.get("default_params") or {}).get("cartridge_id")
                    or voice.payload.get("model_ref")
                    or ""
                ).strip()
                if cid:
                    cart = resolve_cartridge(cid)
                    if cart is not None:
                        for kd in cart.knobs:
                            pid = f"knob.{kd.id}"
                            if pid not in seen:
                                seen.add(pid)
                                opts.append((pid, kd.label or kd.id))
            except Exception:
                pass
        for fallback_id, fallback_lbl in (
            ("knob.cutoff", "Cutoff"),
            ("knob.morph", "Morph"),
            ("knob.resonance", "Resonance"),
            ("knob.drive_knob", "Drive"),
        ):
            if fallback_id not in seen:
                seen.add(fallback_id)
                opts.append((fallback_id, fallback_lbl))
        return opts

    def _gd_screen_to_bp(self, sx: float, sy: float) -> tuple[float, float]:
        gx, gy, gw, gh = self._gd_canvas_rect
        b0, b1 = self._gd_view_beats
        fx = max(0.0, min(1.0, (sx - gx) / max(1.0, gw)))
        fy = max(0.0, min(1.0, (sy - gy) / max(1.0, gh)))
        beat = b0 + fx * (b1 - b0)
        pitch_f = self._gd_pitch_hi - fy * (self._gd_pitch_hi - self._gd_pitch_lo)
        return beat, pitch_f

    def _gd_bp_to_screen(self, beat: float, pitch_f: float) -> tuple[float, float]:
        gx, gy, gw, gh = self._gd_canvas_rect
        b0, b1 = self._gd_view_beats
        fx = (beat - b0) / max(1e-6, b1 - b0)
        fy = (self._gd_pitch_hi - pitch_f) / max(1.0, self._gd_pitch_hi - self._gd_pitch_lo)
        return gx + fx * gw, gy + fy * gh

    def _gd_wire_handlers(self, nb: Any) -> None:
        @nb.on_change("gd_brush_tabs")
        def _on_gd_brush(ctx: Any) -> None:
            b = str(ctx.value("gd_brush_tabs")).strip().lower()
            if b in ("arc", "cloud", "ribbon", "wave", "erase"):
                self._gd_brush = b

        @nb.on_change("gd_snap_sel")
        def _on_gd_snap(ctx: Any) -> None:
            s = str(ctx.value("gd_snap_sel")).strip().lower()
            if s in ("free", "key", "mask", "mask_loose"):
                self._gd_snap = s

        @nb.on_change("gd_density_sel")
        def _on_gd_density(ctx: Any) -> None:
            try:
                self._gd_density = max(0.15, min(0.95, float(ctx.value("gd_density_sel"))))
            except (TypeError, ValueError):
                pass

        @nb.on_change("gd_harmony_sel")
        def _on_gd_harmony(ctx: Any) -> None:
            h = str(ctx.value("gd_harmony_sel")).strip().lower()
            if h in ("unison", "fifth", "triad", "cluster"):
                self._gd_harmony = h

        @nb.on_change("gd_wave_param_sel")
        def _on_gd_wave_param(ctx: Any) -> None:
            p = str(ctx.value("gd_wave_param_sel")).strip().lower()
            if p:
                self._gd_wave_param = p

        @nb.on_click("btn_gd_spread_dec")
        def _on_gd_spr_dec(_ctx: Any) -> None:
            self._gd_spread = max(1.0, round(self._gd_spread - 1.0, 1))

        @nb.on_click("btn_gd_spread_inc")
        def _on_gd_spr_inc(_ctx: Any) -> None:
            self._gd_spread = min(18.0, round(self._gd_spread + 1.0, 1))

        @nb.on_click("btn_gd_seed_next")
        def _on_gd_seed_next(_ctx: Any) -> None:
            self._gd_seed = (self._gd_seed % 999) + 1

        @nb.on_click("btn_gd_vel_dec")
        def _on_gd_vel_dec(_ctx: Any) -> None:
            self._gd_vel = max(20, self._gd_vel - 8)

        @nb.on_click("btn_gd_vel_inc")
        def _on_gd_vel_inc(_ctx: Any) -> None:
            self._gd_vel = min(124, self._gd_vel + 8)

    def _handle_gd_pointer_down(self, rid: str, btn: str, sx: float, sy: float, ctx: Any) -> bool:
        if rid != "gesture_draw_canvas":
            return False
        phrase = self._active_phrase()
        if phrase is None:
            return True
        if not phrase.is_editable:
            msg = "Derived phrase — click ☀ Thaw to draw on an editable copy"
            self.status_message = msg
            if hasattr(ctx, "toast"):
                ctx.toast(msg)
            return True
        eff_brush = "erase" if btn == "right" else self._gd_brush
        beat, pitch_f = self._gd_screen_to_bp(sx, sy)
        now = time.monotonic()
        self._gd_stroke = {
            "phrase_id": phrase.id,
            "brush": eff_brush,
            "t0": now,
            "points": [StrokePoint(beat=beat, pitch_f=pitch_f, t_sec=0.0)],
            "screen_pts": [(sx, sy)],
        }
        self._gd_audition_preview(beat, pitch_f, eff_brush)
        return True

    def _handle_gd_pointer_move(self, ev: dict[str, Any]) -> bool:
        st = self._gd_stroke
        if not st or not ev.get("dragging"):
            return False
        scr = ev.get("screen")
        if not (isinstance(scr, list) and len(scr) >= 2):
            return True
        sx, sy = float(scr[0]), float(scr[1])
        prev_sx, prev_sy = st["screen_pts"][-1]
        if math.hypot(sx - prev_sx, sy - prev_sy) < 3.5:
            return True
        beat, pitch_f = self._gd_screen_to_bp(sx, sy)
        t_rel = max(0.0, time.monotonic() - float(st["t0"]))
        st["points"].append(StrokePoint(beat=beat, pitch_f=pitch_f, t_sec=t_rel))
        st["screen_pts"].append((sx, sy))
        self._gd_audition_preview(beat, pitch_f, str(st["brush"]))
        return True

    def _handle_gd_pointer_up(self, ctx: Any) -> bool:
        st = self._gd_stroke
        if not st:
            return False
        self._gd_stroke = None
        self._gd_last_aud_pitch = -1
        pts: list[StrokePoint] = list(st.get("points") or ())
        pid = str(st.get("phrase_id") or "")
        brush = str(st.get("brush") or "arc")
        if not pid or not pts:
            return True

        pts_str = format_stroke_points(pts)
        kw: dict[str, Any] = {"brush": brush, "pts": pts_str}
        if brush == "wave":
            kw["param"] = self._gd_wave_param
            kw["y_min"] = round(self._gd_pitch_lo, 2)
            kw["y_max"] = round(self._gd_pitch_hi, 2)
        elif brush != "erase":
            kw["snap"] = self._gd_snap
            kw["vel"] = self._gd_vel
            kw["density"] = round(self._gd_density, 2)
            if brush == "cloud":
                kw["spread"] = round(self._gd_spread, 1)
                kw["seed"] = self._gd_seed
                self._gd_seed = (self._gd_seed % 999) + 1
            elif brush == "ribbon":
                kw["harmony"] = self._gd_harmony
            if self._gd_snap in ("mask", "mask_loose"):
                phr_now = self._active_phrase()
                raw_mid = str(phr_now.metadata.get("mask_phrase_id") or "").strip() if phr_now is not None else ""
                if raw_mid and raw_mid != "off":
                    kw["mask_phrase"] = raw_mid
                else:
                    m_pr = self._active_mask_phrase(phr_now)
                    if m_pr is not None:
                        kw["mask_phrase"] = m_pr.id

        cmd = format_command("phrase.gesture_draw", pid, **kw)
        self.run_command(cmd, ctx=ctx, toast=False)
        return True

    def _handle_gd_wheel(self, dx: float, dy: float, ev: dict[str, Any]) -> bool:
        mods = ev.get("modifiers") or {}
        if mods.get("ctrl"):
            # Vertical pitch-range zoom around center
            mid = 0.5 * (self._gd_pitch_lo + self._gd_pitch_hi)
            half = 0.5 * (self._gd_pitch_hi - self._gd_pitch_lo)
            half = max(12.0, min(42.0, half * (0.90 if dy > 0 else 1.12)))
            self._gd_pitch_lo = max(21.0, mid - half)
            self._gd_pitch_hi = min(108.0, mid + half)
            return True
        # Scroll pitch window vertically (or pan horizontal beats on Shift/dx)
        if mods.get("shift") or abs(dx) > 1e-6:
            step_b = -dx if abs(dx) > 1e-6 else -dy
            self._set_pr_left_beat(self.pr_left_beat + step_b * 1.5)
            return True
        shift_st = dy * 2.5
        span = self._gd_pitch_hi - self._gd_pitch_lo
        lo = max(21.0, min(108.0 - span, self._gd_pitch_lo + shift_st))
        self._gd_pitch_lo = lo
        self._gd_pitch_hi = lo + span
        return True

    def _gd_audition_preview(self, beat: float, pitch_f: float, brush: str) -> None:
        if brush in ("wave", "erase") or self.audio is None:
            return
        now = time.monotonic()
        if now - self._gd_last_aud_ts < 0.09:
            return
        snap_pcs: Sequence[int] | None = None
        if self._gd_snap in ("key", "mask", "mask_loose"):
            try:
                key_pcs = tuple(sorted(scale_pitch_classes(self._get_key())))
            except Exception:
                key_pcs = None
            if self._gd_snap in ("mask", "mask_loose"):
                m_pr = self._active_mask_phrase(self._active_phrase())
                snap_pcs = mask_pcs_at_beat(
                    beat,
                    m_pr.payload if m_pr is not None else None,
                    fallback_pcs=key_pcs,
                    loose=(self._gd_snap == "mask_loose"),
                )
            else:
                snap_pcs = key_pcs
        midi_p = snap_pitch(pitch_f, snap_pcs)
        if midi_p != self._gd_last_aud_pitch:
            self._gd_last_aud_pitch = midi_p
            self._gd_last_aud_ts = now
            self.audio.audition_note(midi_p, velocity=max(0.22, min(0.92, self._gd_vel / 127.0)), duration_sec=0.18)

    def _render_gesture_draw_body(
        self,
        ctx: Any,
        px: float,
        py: float,
        pw: float,
        ph: float,
        phrase: Node | None,
        voice: Node | None,
        notes: list[dict[str, Any]],
        length_bars: float,
    ) -> None:
        sc = ctx.screen
        nb = self.notebook
        C = self.gesso.Color

        # --- Top Gesture Brush Toolbar Strip (`GD_STRIP_H = 30px`) ---
        sy = py + PR_HEADER_H + 1.0
        sc.rounded_rect(px + 2.0, sy, pw - 4.0, GD_STRIP_H, corner_radius=0, fill=C.from_hex(0x0D1628))
        sc.rect(px + 2.0, sy + GD_STRIP_H, pw - 4.0, 1.0, fill=C.from_hex(0x1E293B))

        if pw >= 620.0:
            brush_opts = [
                ("arc", "~ Arc"),
                ("cloud", "◌ Cloud"),
                ("ribbon", "≡ Ribbon"),
                ("wave", "∿ Wave"),
                ("erase", "× Erase"),
            ]
            bt_w = 312.0
        else:
            brush_opts = [
                ("arc", "~ Arc"),
                ("cloud", "◌ Cld"),
                ("ribbon", "≡ Rib"),
                ("wave", "∿ Wav"),
                ("erase", "× Del"),
            ]
            bt_w = 242.0
        bx = px + 8.0
        nb.segmented_tabs("gd_brush_tabs", brush_opts, value=self._gd_brush, rect=(bx, sy + 4.0, bt_w, 22.0))
        bx += bt_w + 6.0

        # Context-specific brush controls (zero clutter: only show controls relevant to active brush!)
        if self._gd_brush == "wave":
            wave_opts = self._gd_wave_knob_options(voice)
            if not any(k == self._gd_wave_param for k, _ in wave_opts) and wave_opts:
                self._gd_wave_param = wave_opts[0][0]
            nb.dropdown("gd_wave_param_sel", "", wave_opts, value=self._gd_wave_param, rect=(bx, sy + 4.0, 118.0, 22.0))
            bx += 124.0
        elif self._gd_brush != "erase":
            snap_w = 68.0 if pw >= 620.0 else 58.0
            snap_opts = [("free", "Free"), ("key", "Key"), ("mask", "Mask"), ("mask_loose", "Mask+")]
            nb.dropdown("gd_snap_sel", "", snap_opts, value=self._gd_snap, rect=(bx, sy + 4.0, snap_w, 22.0))
            bx += snap_w + 5.0
            if self._gd_brush == "arc":
                dens_w = 68.0 if pw >= 620.0 else 60.0
                dens_opts = [("0.25", "Sparse"), ("0.5", "Fluid"), ("0.85", "Dense")]
                cur_d = min(("0.25", "0.5", "0.85"), key=lambda x: abs(float(x) - self._gd_density))
                nb.dropdown("gd_density_sel", "", dens_opts, value=cur_d, rect=(bx, sy + 4.0, dens_w, 22.0))
                bx += dens_w + 5.0
            elif self._gd_brush == "cloud":
                sc.text(bx, sy + 9.0, f"±{int(round(self._gd_spread))}st", font_size=9.2, mono=True, color=C.from_hex(0xCBD5E1))
                nb.button("btn_gd_spread_dec", "−", accent=C.from_hex(0x334155), rect=(bx + 36.0, sy + 4.0, 20.0, 22.0))
                nb.button("btn_gd_spread_inc", "+", accent=C.from_hex(0x334155), rect=(bx + 59.0, sy + 4.0, 20.0, 22.0))
                nb.button("btn_gd_seed_next", f"↻{self._gd_seed}", accent=C.from_hex(0x4C1D95), rect=(bx + 83.0, sy + 4.0, 44.0, 22.0))
                bx += 132.0
            elif self._gd_brush == "ribbon":
                harm_opts = [("unison", "1:1"), ("fifth", "5th"), ("triad", "Triad"), ("cluster", "Clust")]
                nb.dropdown("gd_harmony_sel", "", harm_opts, value=self._gd_harmony, rect=(bx, sy + 4.0, 68.0, 22.0))
                bx += 74.0

        # Velocity stepper on the right (when space allows and not in wave/erase)
        if self._gd_brush not in ("wave", "erase") and (px + pw - bx) >= 106.0:
            vx = px + pw - 102.0
            sc.text(vx, sy + 9.0, f"Vel {self._gd_vel}", font_size=9.2, mono=True, bold=True, color=C.from_hex(0xCBD5E1))
            nb.button("btn_gd_vel_dec", "−", accent=C.from_hex(0x334155), rect=(vx + 48.0, sy + 4.0, 21.0, 22.0))
            nb.button("btn_gd_vel_inc", "+", accent=C.from_hex(0x334155), rect=(vx + 72.0, sy + 4.0, 21.0, 22.0))

        # --- Gridless Nocturnal Gesture Canvas ---
        gx = px + GD_LEFT_W
        gy = sy + GD_STRIP_H + 4.0
        gw = max(120.0, pw - GD_LEFT_W - GD_PAD_R)
        gh = max(120.0, ph - PR_HEADER_H - GD_STRIP_H - GD_PAD_B - 8.0)
        self._gd_canvas_rect = (gx, gy, gw, gh)

        bpb = beats_per_bar(self._phrase_time_sig(phrase))
        min_b = -self._phrase_lead_beats(phrase) if phrase is not None else 0.0
        total_b = max(bpb, length_bars * bpb)
        self._gd_view_beats = (min_b, total_b)

        # Deep cosmic backdrop (no boxy 16th-note grid!)
        sc.rounded_rect(gx, gy, gw, gh, corner_radius=6.0, fill=C.from_hex(0x060B16), border_width=1.0, border_color=C.from_hex(0x1E293B))

        # Subtle key-scale or time-varying emerald/amber Phrase Mask chord-tone bands (`BUG-129`)!
        active_mask_pr = self._active_mask_phrase(phrase)
        lo_i = int(math.floor(self._gd_pitch_lo))
        hi_i = int(math.ceil(self._gd_pitch_hi))
        st_h = gh / max(1.0, self._gd_pitch_hi - self._gd_pitch_lo)
        try:
            key_pcs_tuple = tuple(sorted(scale_pitch_classes(self._get_key())))
        except Exception:
            key_pcs_tuple = ()
        if active_mask_pr is not None and self._gd_snap in ("mask", "mask_loose"):
            is_loose_m = self._gd_snap == "mask_loose"
            m_spans, m_total_b = compute_phrase_mask_spans(active_mask_pr.payload)
            if m_spans and m_total_b > 0.0:
                k0 = int(math.floor(min_b / m_total_b))
                k1 = int(math.floor((total_b - 1e-6) / m_total_b))
                for k_tile in range(k0, min(k0 + 64, k1 + 1)):
                    off_b = k_tile * m_total_b
                    for sp_m in m_spans:
                        sb_m = max(min_b, off_b + float(sp_m["start_beat"]))
                        eb_m = min(total_b, off_b + float(sp_m["end_beat"]))
                        if eb_m <= sb_m + 1e-4:
                            continue
                        x0_m, _ = self._gd_bp_to_screen(sb_m, self._gd_pitch_hi)
                        x1_m, _ = self._gd_bp_to_screen(eb_m, self._gd_pitch_hi)
                        x0_m = max(gx + 1.0, min(gx + gw - 1.0, x0_m))
                        x1_m = max(x0_m + 1.0, min(gx + gw - 1.0, x1_m))
                        chord_pcs = set(int(pc) % 12 for pc in sp_m["pcs"])
                        color_pcs: set[int] = set()
                        if is_loose_m and key_pcs_tuple:
                            for pc in key_pcs_tuple:
                                if pc not in chord_pcs and ((pc - 1) % 12) not in chord_pcs:
                                    color_pcs.add(pc)
                        for midi_p in range(lo_i, hi_i + 1):
                            pc_m = midi_p % 12
                            if pc_m in chord_pcs or pc_m in color_pcs:
                                _, cy_m = self._gd_bp_to_screen(min_b, float(midi_p))
                                ry = max(gy + 1.0, cy_m - st_h * 0.44)
                                rh = min(gy + gh - ry - 1.0, max(1.5, st_h * 0.88))
                                if rh > 0.5:
                                    fill_m = C(16, 185, 129, 32) if pc_m in chord_pcs else C(245, 158, 11, 20)
                                    sc.rect(x0_m, ry, max(1.0, x1_m - x0_m - 1.0), rh, fill=fill_m)
            mode_tag = "Mask+ (Chords + Color)" if is_loose_m else "Mask (Strict Chords)"
            sc.text(
                gx + 8.0, gy + 6.0,
                self._trunc(f"{mode_tag}: {_display_name(active_mask_pr)}", gw - 16.0, 9.2, mono=True, bold=True),
                font_size=9.2, mono=True, bold=True, color=C.from_hex(0x34D399 if not is_loose_m else 0xFBBF24),
            )
        elif self._gd_snap in ("key", "mask", "mask_loose"):
            pcs = set(key_pcs_tuple)
            for midi_p in range(lo_i, hi_i + 1):
                if (midi_p % 12) in pcs:
                    _, cy_m = self._gd_bp_to_screen(min_b, float(midi_p))
                    ry = max(gy + 1.0, cy_m - st_h * 0.45)
                    rh = min(gy + gh - ry - 1.0, max(1.5, st_h * 0.90))
                    if rh > 0.5:
                        sc.rect(gx + 1.0, ry, gw - 2.0, rh, fill=C(56, 189, 248, 12))
            if self._gd_snap in ("mask", "mask_loose"):
                sc.text(
                    gx + 8.0, gy + 6.0,
                    "Mask: None selected (using Key — pick a Mask in the header above)",
                    font_size=9.0, mono=True, color=C.from_hex(0xFBBF24),
                )

        # Subtle horizontal octave guides (C2..C6)
        for oct_midi in (36, 48, 60, 72, 84, 96):
            if self._gd_pitch_lo <= oct_midi <= self._gd_pitch_hi:
                _, oy = self._gd_bp_to_screen(min_b, float(oct_midi))
                sc.rect(gx + 1.0, oy, gw - 2.0, 1.0, fill=C(148, 163, 184, 34))
                lbl = f"C{oct_midi // 12 - 1}"
                sc.text(px + 6.0, oy - 5.0, lbl, font_size=9.0, mono=True, color=C.from_hex(0x64748B))

        # Faint bar-breath wisps (NOT a hard grid!)
        n_bars = max(1, int(math.ceil(total_b / max(0.25, bpb))))
        for bi in range(n_bars):
            bx_bar, _ = self._gd_bp_to_screen(bi * bpb, self._gd_pitch_hi)
            if gx < bx_bar < gx + gw - 4.0:
                sc.rect(bx_bar, gy + 2.0, 1.0, gh - 4.0, fill=C(148, 163, 184, 22))
            sc.text(bx_bar + 4.0, gy + gh + 3.0, f"B{bi + 1}", font_size=8.6, mono=True, color=C.from_hex(0x475569))

        # Overlay phrase automation waves (`knob.*`) directly across canvas!
        if phrase is not None:
            for au in phrase.payload.get("automations") or ():
                cid = str(au.get("curve_node_id") or "")
                a_param = str(au.get("param") or "").lower()
                if cid in self.controller.graph:
                    cv = self.controller.graph.get(cid)
                    pts_cv = list(cv.payload.get("points") or ())
                    au_sb = float(Decimal(str(au.get("start_beat", 0))))
                    is_active_wave = self._gd_brush == "wave" and a_param == self._gd_wave_param
                    w_col = C(34, 211, 238, 225 if is_active_wave else 95)
                    w_width = 2.6 if is_active_wave else 1.4
                    wave_poly: list[tuple[float, float]] = []
                    for pt in pts_cv:
                        pb = au_sb + float(Decimal(str(pt.get("beat", 0))))
                        pv = max(0.0, min(1.0, float(Decimal(str(pt.get("value", 0.5))))))
                        pf = self._gd_pitch_lo + pv * (self._gd_pitch_hi - self._gd_pitch_lo)
                        x_w, y_w = self._gd_bp_to_screen(pb, pf)
                        x_w = max(gx, min(gx + gw, x_w))
                        y_w = max(gy, min(gy + gh, y_w))
                        wave_poly.append((x_w, y_w))
                    if len(wave_poly) >= 2:
                        sc.polyline(wave_poly, stroke_width=w_width, color=w_col)
                    if is_active_wave:
                        for x_w, y_w in wave_poly:
                            sc.rounded_rect(x_w - 3.0, y_w - 3.0, 6.0, 6.0, corner_radius=3.0, fill=C.from_hex(0x22D3EE))
                        if wave_poly:
                            sc.text(gx + 8.0, gy + 6.0, f"∿ {a_param}", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x22D3EE))

        # Render existing phrase notes as glowing organic capsules + subtle legato wisps!
        sorted_notes = sorted(notes, key=lambda nt: (float(Decimal(str(nt.get("start_beat", 0)))), int(nt.get("pitch", 60))))
        # Track next same-pitch start beat so visual minimum capsule width never collides with next note (`BUG-134`)
        gd_next_same_sb: dict[int, float] = {}
        _gd_lanes: dict[int, list[tuple[float, int]]] = {}
        for _gi, _gnt in enumerate(sorted_notes):
            _gd_lanes.setdefault(int(_gnt.get("pitch", 60)), []).append((float(Decimal(str(_gnt.get("start_beat", 0)))), _gi))
        for _gl in _gd_lanes.values():
            if len(_gl) > 1:
                for _gk in range(len(_gl) - 1):
                    gd_next_same_sb[_gl[_gk][1]] = _gl[_gk + 1][0]
        prev_end_xy: tuple[float, float, float] | None = None
        for g_idx, nt in enumerate(sorted_notes):
            sb = float(Decimal(str(nt.get("start_beat", 0))))
            dur = max(0.05, float(Decimal(str(nt.get("dur_beats", nt.get("duration_beats", 0.5))))))
            mp = int(nt.get("pitch", 60))
            vel = max(1, min(127, int(nt.get("velocity", 84))))
            if mp < self._gd_pitch_lo - 1 or mp > self._gd_pitch_hi + 1:
                continue
            x0, cy_n = self._gd_bp_to_screen(sb, float(mp))
            x1, _ = self._gd_bp_to_screen(sb + dur, float(mp))
            x0c = max(gx + 1.0, min(gx + gw - 3.0, x0))
            x1c = max(x0c + 4.0, min(gx + gw - 1.0, x1))
            nxt_sb_g = gd_next_same_sb.get(g_idx)
            if nxt_sb_g is not None and nxt_sb_g > sb + 1e-6:
                nxt_x0, _ = self._gd_bp_to_screen(nxt_sb_g, float(mp))
                if x1c > nxt_x0 - 1.5:
                    x1c = max(x0c + 2.5, nxt_x0 - 1.5)
            rad = 3.2 + 3.6 * (vel / 127.0)
            # Color shifts smoothly from amber-rose (C2) -> teal-cyan (C4) -> luminous violet (C6), strictly clamped 0..255 (`BUG-132`)
            r_c, g_c, b_c = _gd_pitch_note_rgb(mp)
            alpha_halo = max(0, min(255, int(round(28 + 42 * (vel / 127.0)))))
            # Subtle legato connecting wisp between flowing consecutive notes
            if prev_end_xy is not None:
                pe_x, pe_y, pe_b = prev_end_xy
                if 0.0 <= (sb - pe_b) <= 0.35 and abs(cy_n - pe_y) <= 95.0:
                    sc.polyline([(pe_x, pe_y), (x0c, cy_n)], stroke_width=1.1, color=C(r_c, g_c, b_c, 65))
            # Soft outer velocity halo + glowing inner organic capsule
            sc.rounded_rect(
                x0c - 2.0, cy_n - rad - 2.0, (x1c - x0c) + 4.0, (rad + 2.0) * 2.0,
                corner_radius=rad + 2.0, fill=C(r_c, g_c, b_c, alpha_halo),
            )
            sc.rounded_rect(
                x0c, cy_n - rad, max(5.0, x1c - x0c), rad * 2.0,
                corner_radius=rad, fill=C(r_c, g_c, b_c, 220),
            )
            prev_end_xy = (x1c, cy_n, sb + dur)

        # Render live glowing ink trail while drawing!
        st = self._gd_stroke
        if st is not None:
            spts = st.get("screen_pts") or []
            s_brush = str(st.get("brush") or self._gd_brush)
            trail_col = (
                C.from_hex(0xFB7185) if s_brush == "erase"
                else (C.from_hex(0x22D3EE) if s_brush == "wave"
                else (C.from_hex(0xA855F7) if s_brush == "cloud"
                else (C.from_hex(0xF59E0B) if s_brush == "ribbon" else C.from_hex(0x34D399))))
            )
            if len(spts) >= 2:
                sc.polyline(spts, stroke_width=3.0 if s_brush != "erase" else 5.0, color=trail_col)
            if spts:
                lx, ly = spts[-1]
                hr = 14.0 if s_brush == "erase" else 7.0
                sc.rounded_rect(lx - hr, ly - hr, hr * 2.0, hr * 2.0, corner_radius=hr, fill=C(trail_col.r, trail_col.g, trail_col.b, 55), border_width=1.4, border_color=trail_col)

        # Empty-canvas gentle invitation whisper
        if not notes and st is None:
            hint_msg = (
                "Draw freely across the canvas — ~ Arc melody · ◌ Cloud swarm · ≡ Ribbon drone · ∿ Wave automation · Right-drag erases"
                if (phrase is None or phrase.is_editable)
                else "Derived phrase — click ☀ Thaw in the toolbar above to paint freehand gestures"
            )
            sc.text(
                gx + 14.0, gy + gh * 0.5 - 6.0,
                self._trunc(hint_msg, gw - 28.0, 10.5),
                font_size=10.5, color=C.from_hex(0x475569),
            )

        # Register scrollable/drawable hit region (`capture_wheel=True` per Trap T01!)
        sc.hit_region("gesture_draw_canvas", gx, gy, gw, gh, capture_drag=True, capture_wheel=True, cursor="crosshair")
