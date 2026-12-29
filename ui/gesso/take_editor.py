"""Take Editor Interactive Waveform Trimmer, Chopper & Sample Prep (`SPEC-090` / `WRK-098`).

Keeps `editors_extra.py` and `handlers_input.py` compact (`<= 2000 L`) while providing:
  - Interactive GPU waveform canvas (`take_wave_canvas`) with swipe-to-select & draggable `[Start` / `End]` handles
  - Clickable amber Split Cursor (`✂ X.XXs`), wheel zoom around mouse cursor, and `Shift+Wheel` horizontal pan
  - Live `▶ Play Sel` audition of ONLY `[sel_start, sel_end]` with click-free raised-cosine fades
  - 1-click `⟿ Auto-Trim` silence detection, `✂ Crop`, `✂ Save Slice`, `✂ Split Here`, `⇪ Norm`, `Fade` ms & `◎ → Sampler`
"""
from __future__ import annotations

from typing import Any

from engine.audio_io import (
    MIN_TAKE_SLICE_SEC,
    detect_silence_bounds,
    read_audio_file,
    read_audio_peaks,
    trim_audio_buffer,
)

from .shared import *  # noqa: F401,F403

_TAKE_FADE_OPTS: list[tuple[str, str]] = [
    ("0", "Fade 0ms"),
    ("5", "Fade 5ms"),
    ("15", "Fade 15ms"),
    ("50", "Fade 50ms"),
]

_TAKE_STRETCH_MODE_OPTS: list[tuple[str, str]] = [
    ("pv", "PV Smooth"),
    ("wsola", "WSOLA Drums"),
    ("tape", "Tape Varispeed"),
]

_TAKE_FIT_BARS_OPTS: list[tuple[str, str]] = [
    ("1", "1 Bar"),
    ("2", "2 Bars"),
    ("4", "4 Bars"),
    ("8", "8 Bars"),
]


class GessoTakeEditorMixin:
    def _ensure_take_editor_state(self) -> None:
        if not hasattr(self, "_take_ed_id"):
            self._take_ed_id: str | None = None
            self._take_ed_sha: str = ""
            self._take_ed_dur: float = 0.0
            self._take_ed_sel_start: float = 0.0
            self._take_ed_sel_end: float = 0.0
            self._take_ed_cut_sec: float = 0.0
            self._take_ed_view_start: float = 0.0
            self._take_ed_view_end: float = 0.0
            self._take_ed_fade_ms: str = "5"
            self._take_ed_stretch_rate: float = 1.0
            self._take_ed_stretch_st: int = 0
            self._take_ed_stretch_mode: str = "pv"
            self._take_ed_fit_bars: str = "2"
            self._take_ed_drag: dict[str, Any] | None = None
            self._take_ed_rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
            self._take_ed_peaks_cache: dict[tuple[str, int], list[float]] = {}
            self._take_ed_playing_sel: bool = False

    def _sync_take_editor_for_node(self, real: Node) -> tuple[str, float]:
        """Reset selection/zoom bounds whenever the focused Take or its audio blob changes."""
        self._ensure_take_editor_state()
        sha = str(real.payload.get("audio_sha256") or "").strip()
        dur_s = max(0.0, float(real.payload.get("duration_sec") or 0.0))
        if self._take_ed_id != real.id or self._take_ed_sha != sha:
            self._take_ed_id = real.id
            self._take_ed_sha = sha
            self._take_ed_dur = dur_s
            self._take_ed_sel_start = 0.0
            self._take_ed_sel_end = dur_s
            self._take_ed_cut_sec = round(dur_s * 0.5, 4)
            self._take_ed_view_start = 0.0
            self._take_ed_view_end = dur_s
            self._take_ed_drag = None
            self._take_ed_playing_sel = False
        else:
            self._take_ed_dur = dur_s
            if self._take_ed_view_end <= self._take_ed_view_start + 1e-4 or self._take_ed_view_end > dur_s + 1e-4:
                self._take_ed_view_start = 0.0
                self._take_ed_view_end = dur_s
            self._take_ed_sel_start = max(0.0, min(dur_s, self._take_ed_sel_start))
            self._take_ed_sel_end = max(self._take_ed_sel_start, min(dur_s, self._take_ed_sel_end))
            self._take_ed_cut_sec = max(0.0, min(dur_s, self._take_ed_cut_sec))
        return sha, dur_s

    def _take_wave_peaks(self, sha: str, bins: int = 360) -> list[float]:
        self._ensure_take_editor_state()
        if not sha or not self.controller.blob_store.has(sha):
            return []
        key = (sha, int(bins))
        hit = self._take_ed_peaks_cache.get(key)
        if hit is not None:
            return hit
        peaks = read_audio_peaks(self.controller.blob_store.path_for(sha), bins=int(bins))
        if len(self._take_ed_peaks_cache) >= 24:
            self._take_ed_peaks_cache.clear()
        self._take_ed_peaks_cache[key] = peaks
        return peaks

    def _take_sec_to_x(self, sec: float) -> float:
        wx, _wy, ww, _wh = self._take_ed_rect
        v0 = float(self._take_ed_view_start)
        v1 = max(v0 + 0.01, float(self._take_ed_view_end))
        return wx + ((float(sec) - v0) / (v1 - v0)) * ww

    def _take_x_to_sec(self, sx: float) -> float:
        wx, _wy, ww, _wh = self._take_ed_rect
        v0 = float(self._take_ed_view_start)
        v1 = max(v0 + 0.01, float(self._take_ed_view_end))
        frac = max(0.0, min(1.0, (float(sx) - wx) / max(1.0, ww)))
        return max(0.0, min(float(self._take_ed_dur), v0 + frac * (v1 - v0)))

    def _take_zoom_by(self, factor: float, anchor_sec: float | None = None) -> None:
        self._ensure_take_editor_state()
        dur = float(self._take_ed_dur)
        if dur <= MIN_TAKE_SLICE_SEC:
            return
        v0 = float(self._take_ed_view_start)
        v1 = max(v0 + 0.02, float(self._take_ed_view_end))
        span = v1 - v0
        anchor = float(anchor_sec) if anchor_sec is not None else 0.5 * (v0 + v1)
        rel = max(0.0, min(1.0, (anchor - v0) / max(1e-6, span)))
        new_span = max(min(dur, 0.08), min(dur, span * float(factor)))
        nv0 = max(0.0, min(dur - new_span, anchor - rel * new_span))
        self._take_ed_view_start = nv0
        self._take_ed_view_end = min(dur, nv0 + new_span)

    def _take_pan_by(self, delta_sec: float) -> None:
        self._ensure_take_editor_state()
        dur = float(self._take_ed_dur)
        v0 = float(self._take_ed_view_start)
        v1 = max(v0 + 0.02, float(self._take_ed_view_end))
        span = v1 - v0
        nv0 = max(0.0, min(max(0.0, dur - span), v0 + float(delta_sec)))
        self._take_ed_view_start = nv0
        self._take_ed_view_end = min(dur, nv0 + span)

    def _toggle_play_take_selection(self, ctx: Any) -> None:
        self._ensure_take_editor_state()
        if self.audio is None:
            return
        if self.is_playing and self._take_ed_playing_sel:
            self._take_ed_playing_sel = False
            self.stop_playback()
            self._render_studio(ctx)
            return
        real = self._focal_node()
        if real is None or real.kind != "realization":
            return
        sha = str(real.payload.get("audio_sha256") or "").strip()
        if not sha or not self.controller.blob_store.has(sha):
            ctx.toast("Take has no audio file to audition")
            return
        pcm, sr = read_audio_file(self.controller.blob_store.path_for(sha), target_sr=self.audio.sample_rate)
        s0 = float(self._take_ed_sel_start)
        s1 = float(self._take_ed_sel_end)
        fade_ms = float(self._take_ed_fade_ms or "5")
        try:
            seg = trim_audio_buffer(pcm, sr, start_sec=s0, end_sec=s1, fade_ms=fade_ms)
        except ValueError as exc:
            ctx.toast(str(exc))
            return
        pub_len = self._publish_preview_audio(seg, fallback_key="take_sel", start_frame=0)
        self.audio.set_loop(0, max(1, pub_len))
        self.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
        self.audio.playing = True
        self.audio.advancing = True
        self.audio.seek(0)
        self.play_mode = "realization"
        self.is_playing = True
        self._take_ed_playing_sel = True
        self._live_audio_sync_dirty = False
        self._render_studio(ctx)

    def _render_take_waveform_chopper(
        self,
        ctx: Any,
        real: Node,
        px: float,
        cy: float,
        pw: float,
        max_y: float,
    ) -> float:
        """Render interactive GPU waveform trimmer & sample chopper inside Take Inspector (`SPEC-090`)."""
        sha, dur_s = self._sync_take_editor_for_node(real)
        if not self.is_playing:
            self._take_ed_playing_sel = False
        if not sha or dur_s <= 0.0 or not self.controller.blob_store.has(sha):
            return cy

        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color

        card_x = px + 18.0
        card_w = max(320.0, pw - 36.0)
        wave_h = min(152.0, max(96.0, max_y - cy - 144.0))
        card_h = 34.0 + wave_h + 78.0
        sc.rounded_rect(
            card_x, cy, card_w, card_h, corner_radius=8.0,
            fill=C.from_hex(0x090F1E), border_width=1.1, border_color=C.from_hex(0x1E293B),
        )

        # Header row: title + live range readout + provenance mode + zoom controls
        sel_len = max(0.0, self._take_ed_sel_end - self._take_ed_sel_start)
        prov_hint = "  ·  ƒ Derived (derives live child · Thaw to edit)" if not real.is_editable else ""
        hdr = (
            f"Sample Chopper  ·  Sel: {self._take_ed_sel_start:.2f}s – {self._take_ed_sel_end:.2f}s "
            f"({sel_len:.2f}s)  ·  Cut: {self._take_ed_cut_sec:.2f}s{prov_hint}"
        )
        sc.text(
            card_x + 12.0, cy + 9.0,
            self._trunc(hdr, max(160.0, card_w - 150.0), 10.5, mono=True, bold=True),
            font_size=10.5, mono=True, bold=True, color=C.from_hex(0xFBBF24 if not real.is_editable else 0x38BDF8),
        )
        zx = card_x + card_w - 118.0
        nb.button("btn_take_zoom_out", "−", accent=C.from_hex(0x334155), rect=(zx, cy + 5.0, 26.0, 22.0))
        nb.button("btn_take_zoom_in", "+", accent=C.from_hex(0x334155), rect=(zx + 30.0, cy + 5.0, 26.0, 22.0))
        nb.button("btn_take_zoom_fit", "Fit", accent=C.from_hex(0x1E293B), rect=(zx + 60.0, cy + 5.0, 46.0, 22.0))

        # Waveform Canvas
        wx = card_x + 10.0
        wy = cy + 32.0
        ww = max(120.0, card_w - 20.0)
        wh = wave_h
        self._take_ed_rect = (wx, wy, ww, wh)

        sc.rounded_rect(wx, wy, ww, wh, corner_radius=5.0, fill=C.from_hex(0x060B16), border_width=1.0, border_color=C.from_hex(0x1E293B))
        sc.push_clip(wx + 1.0, wy + 1.0, ww - 2.0, wh - 2.0)

        # Center zero-crossing hairline & time grid ticks
        mid_y = wy + wh * 0.5 + 6.0
        sc.rounded_rect(wx, mid_y, ww, 1.0, fill=C.from_hex(0x1E293B))
        v0 = float(self._take_ed_view_start)
        v1 = max(v0 + 0.01, float(self._take_ed_view_end))
        span = v1 - v0
        step_s = 0.05 if span <= 0.5 else (0.1 if span <= 1.2 else (0.25 if span <= 3.0 else (0.5 if span <= 7.0 else (1.0 if span <= 16.0 else 2.0))))
        t_tick = math.floor(v0 / step_s) * step_s
        while t_tick <= v1 + 1e-6:
            tx = self._take_sec_to_x(t_tick)
            if wx <= tx <= wx + ww:
                sc.rounded_rect(tx, wy, 1.0, wh, fill=C(30, 41, 59, 130))
                sc.text(tx + 3.0, wy + 3.0, f"{t_tick:.2f}s" if step_s < 0.5 else f"{t_tick:.1f}s", font_size=8.2, mono=True, color=C.from_hex(0x64748B))
            t_tick += step_s

        # Waveform mirrored bars
        peaks = self._take_wave_peaks(sha, bins=360)
        if peaks:
            n_p = len(peaks)
            b0 = max(0, int(math.floor((v0 / max(1e-6, dur_s)) * n_p)))
            b1 = min(n_p, max(b0 + 1, int(math.ceil((v1 / max(1e-6, dur_s)) * n_p))))
            vis_p = peaks[b0:b1]
            bar_w = max(1.5, ww / float(max(1, len(vis_p))))
            max_amp = max(16.0, (wh - 28.0) * 0.48)
            for i, amp in enumerate(vis_p):
                t_bar = ((b0 + i + 0.5) / float(n_p)) * dur_s
                bx = self._take_sec_to_x(t_bar)
                if bx < wx - bar_w or bx > wx + ww:
                    continue
                bh = max(2.0, float(amp) * max_amp)
                in_sel = self._take_ed_sel_start <= t_bar <= self._take_ed_sel_end
                col = C.from_hex(0x38BDF8 if in_sel else 0x334155)
                sc.rounded_rect(bx, mid_y - bh, max(1.2, bar_w - 0.5), bh * 2.0, fill=col)

        # Dimmed outside-selection curtains + bright selection highlight
        sx0 = max(wx, min(wx + ww, self._take_sec_to_x(self._take_ed_sel_start)))
        sx1 = max(wx, min(wx + ww, self._take_sec_to_x(self._take_ed_sel_end)))
        if sx0 > wx + 1.0:
            sc.rounded_rect(wx, wy, sx0 - wx, wh, fill=C(2, 6, 23, 145))
        if sx1 < wx + ww - 1.0:
            sc.rounded_rect(sx1, wy, (wx + ww) - sx1, wh, fill=C(2, 6, 23, 145))
        if sx1 > sx0 + 2.0:
            sc.rounded_rect(sx0, wy + 15.0, sx1 - sx0, wh - 15.0, fill=C(16, 185, 129, 26))

        # Draggable Left `[` (emerald) and Right `]` (sky) Trim Handles
        sc.rounded_rect(sx0 - 1.0, wy, 2.5, wh, fill=C.from_hex(0x10B981))
        sc.rounded_rect(max(wx, sx0 - 1.0), wy + 16.0, 14.0, 18.0, corner_radius=3.0, fill=C.from_hex(0x10B981))
        sc.text(max(wx, sx0 - 1.0) + 3.5, wy + 18.5, "[", font_size=10.5, mono=True, bold=True, color=C.from_hex(0x022C22))

        sc.rounded_rect(sx1 - 1.5, wy, 2.5, wh, fill=C.from_hex(0x0EA5E9))
        rx_tab = min(wx + ww - 14.0, sx1 - 13.0)
        sc.rounded_rect(rx_tab, wy + 16.0, 14.0, 18.0, corner_radius=3.0, fill=C.from_hex(0x0EA5E9))
        sc.text(rx_tab + 3.5, wy + 18.5, "]", font_size=10.5, mono=True, bold=True, color=C.from_hex(0x082F49))

        # Amber Split Cursor line & pill
        cx_cut = self._take_sec_to_x(self._take_ed_cut_sec)
        if wx <= cx_cut <= wx + ww:
            sc.rounded_rect(cx_cut - 1.0, wy, 2.0, wh, fill=C.from_hex(0xF59E0B))
            pill_txt = f"✂ {self._take_ed_cut_sec:.2f}s"
            pill_w = len(pill_txt) * 6.2 + 10.0
            pill_x = max(wx + 2.0, min(wx + ww - pill_w - 2.0, cx_cut - pill_w * 0.5))
            sc.rounded_rect(pill_x, wy + wh - 20.0, pill_w, 17.0, corner_radius=4.0, fill=C.from_hex(0xD97706))
            sc.text(pill_x + 5.0, wy + wh - 17.5, pill_txt, font_size=8.8, mono=True, bold=True, color=C.from_hex(0xFFFBEB))

        sc.pop_clip()
        sc.hit_region("take_wave_canvas", wx, wy, ww, wh, capture_drag=True, capture_wheel=True, cursor="col-resize")

        # Bottom Action Toolbar (responsive compact fit; `ƒ` prefix on derived takes signals live DAG child derivation)
        ay = wy + wh + 8.0
        ax = card_x + 10.0
        is_psel = bool(self.is_playing and self._take_ed_playing_sel)
        compact = card_w < 860.0
        is_ed = bool(real.is_editable)
        crop_lbl = ("✂ Crop" if is_ed else ("ƒ Crop" if compact else "ƒ Derive Crop"))
        btns = [
            ("btn_take_play_sel", ("■ Stop" if compact else "■ Stop Sel") if is_psel else ("▶ Sel" if compact else "▶ Play Sel"), 0xEF4444 if is_psel else 0x10B981, 66.0 if compact else 86.0),
            ("btn_take_auto_trim", "⟿ Trim" if compact else "⟿ Auto-Trim", 0x0D9488, 70.0 if compact else 92.0),
            ("btn_take_crop", crop_lbl, 0xD97706, (64.0 if compact else 78.0) if is_ed else (66.0 if compact else 98.0)),
            ("btn_take_save_slice", "ƒ Slice" if compact else ("✂ Save Slice" if is_ed else "ƒ Save Slice"), 0x0284C7, 68.0 if compact else 92.0),
            ("btn_take_split", "ƒ Split" if compact else ("✂ Split Here" if is_ed else "ƒ Split Here"), 0x7C3AED, 68.0 if compact else 92.0),
            ("btn_take_denoise", ("✦ Clean" if is_ed else "ƒ Clean") if compact else ("✦ Denoise" if is_ed else "ƒ Denoise"), 0x0891B2, 68.0 if compact else 82.0),
            ("btn_take_norm", "⇪ Norm" if is_ed else "ƒ Norm", 0x475569, 58.0 if compact else 64.0),
            ("btn_take_reverse", "⇄ Rev" if is_ed else "ƒ Rev", 0x6366F1, 56.0 if compact else 64.0),
        ]
        gap_b = 4.0 if compact else 5.0
        for wid, lbl, acc, bw in btns:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=(ax, ay, bw, 28.0))
            ax += bw + gap_b
        fade_w = 72.0 if compact else 82.0
        nb.dropdown("take_fade_sel", "", _TAKE_FADE_OPTS, value=self._take_ed_fade_ms, rect=(ax, ay, fade_w, 28.0))
        ax += fade_w + gap_b
        samp_w = 88.0 if compact else 104.0
        if ax + samp_w <= card_x + card_w - 6.0:
            nb.button("btn_take_to_sampler", "◎ Sampler" if compact else "◎ → Sampler", accent=C.from_hex(0x9333EA), rect=(card_x + card_w - samp_w - 10.0, ay, samp_w, 28.0))

        # Second Strip: Non-Destructive Time-Stretch, Pitch-Shift & Project BPM Fit (`SPEC-096` / `WRK-106`)
        sy = ay + 34.0
        sx = card_x + 10.0
        sc.rounded_rect(card_x + 8.0, sy - 2.0, card_w - 16.0, 30.0, corner_radius=5.0, fill=C.from_hex(0x0B1528), border_width=0.9, border_color=C.from_hex(0x1E293B))
        lbl_w = 54.0 if compact else 64.0
        sc.text(sx + 4.0, sy + 6.0, "↔ Warp" if compact else "↔ Stretch", font_size=9.2, bold=True, color=C.from_hex(0x38BDF8))
        sx += lbl_w

        # Rate stepper (`0.25x .. 4.00x`)
        nb.button("btn_take_rate_dec", "-", accent=C.from_hex(0x334155), rect=(sx, sy + 1.0, 22.0, 24.0))
        sx += 24.0
        r_pill_w = 48.0 if compact else 54.0
        sc.rounded_rect(sx, sy + 1.0, r_pill_w, 24.0, corner_radius=4.0, fill=C.from_hex(0x060B16), border_width=1.0, border_color=C.from_hex(0x1E293B))
        sc.text(sx + 6.0, sy + 6.5, f"{self._take_ed_stretch_rate:.2f}x", font_size=9.2, mono=True, bold=True, color=C.from_hex(0x7DD3FC))
        sx += r_pill_w + 2.0
        nb.button("btn_take_rate_inc", "+", accent=C.from_hex(0x334155), rect=(sx, sy + 1.0, 22.0, 24.0))
        sx += 28.0

        # Pitch stepper (`-24 .. +24 st`)
        nb.button("btn_take_pitch_dec", "-", accent=C.from_hex(0x334155), rect=(sx, sy + 1.0, 22.0, 24.0))
        sx += 24.0
        p_pill_w = 46.0 if compact else 52.0
        sc.rounded_rect(sx, sy + 1.0, p_pill_w, 24.0, corner_radius=4.0, fill=C.from_hex(0x060B16), border_width=1.0, border_color=C.from_hex(0x1E293B))
        st_lbl = f"{self._take_ed_stretch_st:+d}st" if self._take_ed_stretch_st != 0 else "0 st"
        sc.text(sx + 7.0, sy + 6.5, st_lbl, font_size=9.2, mono=True, bold=True, color=C.from_hex(0xC084FC if self._take_ed_stretch_st != 0 else 0x94A3B8))
        sx += p_pill_w + 2.0
        nb.button("btn_take_pitch_inc", "+", accent=C.from_hex(0x334155), rect=(sx, sy + 1.0, 22.0, 24.0))
        sx += 28.0

        # DSP Algorithm dropdown (`pv`, `wsola`, `tape`)
        mode_w = 96.0 if compact else 118.0
        nb.dropdown("take_stretch_mode_sel", "", _TAKE_STRETCH_MODE_OPTS, value=self._take_ed_stretch_mode, rect=(sx, sy + 1.0, mode_w, 24.0))
        sx += mode_w + 6.0

        # Apply Stretch button
        st_btn_w = 72.0 if compact else 86.0
        st_btn_lbl = ("↔ Stretch" if is_ed else "ƒ Stretch") if not compact else ("↔ Go" if is_ed else "ƒ Warp")
        nb.button("btn_take_stretch", st_btn_lbl, accent=C.from_hex(0x0284C7), rect=(sx, sy + 1.0, st_btn_w, 24.0))
        sx += st_btn_w + 8.0

        # Right-aligned 1-click BPM Fit (`Fit Bars @ #project.bpm` with live DAG BPM link)
        cur_bpm = int(round(self._get_bpm()))
        fit_btn_w = 88.0 if compact else 104.0
        fit_dd_w = 64.0 if compact else 72.0
        if sx + fit_dd_w + fit_btn_w + 6.0 <= card_x + card_w - 8.0:
            fx_r = card_x + card_w - 12.0 - fit_btn_w
            nb.dropdown("take_fit_bars_sel", "", _TAKE_FIT_BARS_OPTS, value=self._take_ed_fit_bars, rect=(fx_r - fit_dd_w - 4.0, sy + 1.0, fit_dd_w, 24.0))
            nb.button("btn_take_fit_bpm", f"♪ Fit @{cur_bpm}", accent=C.from_hex(0x0D9488), rect=(fx_r, sy + 1.0, fit_btn_w, 24.0))

        return cy + card_h + 14.0

    # --- Pointer & Wheel Interaction on `take_wave_canvas` ---

    def _handle_take_wave_pointer_down(self, btn: str, sx: float, sy: float, ctx: Any) -> bool:
        self._ensure_take_editor_state()
        if btn != "left" or self._take_ed_dur <= 0.0:
            return False
        t_click = self._take_x_to_sec(sx)
        sx0 = self._take_sec_to_x(self._take_ed_sel_start)
        sx1 = self._take_sec_to_x(self._take_ed_sel_end)
        if abs(sx - sx0) <= 13.0:
            mode = "left"
        elif abs(sx - sx1) <= 13.0:
            mode = "right"
        else:
            mode = "swipe"
        self._take_ed_drag = {
            "mode": mode,
            "anchor_x": float(sx),
            "anchor_sec": float(t_click),
            "moved": False,
        }
        self._render_studio(ctx)
        return True

    def _handle_take_wave_pointer_move(self, sx: float, ctx: Any) -> bool:
        self._ensure_take_editor_state()
        drag = self._take_ed_drag
        if drag is None or self._take_ed_dur <= 0.0:
            return False
        t_cur = self._take_x_to_sec(sx)
        if abs(float(sx) - float(drag["anchor_x"])) >= 4.0:
            drag["moved"] = True
        mode = drag["mode"]
        if mode == "left":
            self._take_ed_sel_start = max(0.0, min(self._take_ed_sel_end - MIN_TAKE_SLICE_SEC, t_cur))
        elif mode == "right":
            self._take_ed_sel_end = max(self._take_ed_sel_start + MIN_TAKE_SLICE_SEC, min(self._take_ed_dur, t_cur))
        elif drag["moved"]:
            a = float(drag["anchor_sec"])
            lo, hi = (a, t_cur) if a <= t_cur else (t_cur, a)
            if hi - lo >= MIN_TAKE_SLICE_SEC:
                self._take_ed_sel_start = round(lo, 4)
                self._take_ed_sel_end = round(hi, 4)
                self._take_ed_cut_sec = round(t_cur, 4)
        self._render_studio(ctx)
        return True

    def _handle_take_wave_pointer_up(self, ctx: Any) -> bool:
        self._ensure_take_editor_state()
        drag = self._take_ed_drag
        if drag is None:
            return False
        self._take_ed_drag = None
        if drag["mode"] == "swipe" and not drag.get("moved"):
            # Clean click without drag moves the Split Cursor!
            self._take_ed_cut_sec = round(float(drag["anchor_sec"]), 4)
            self._render_studio(ctx)
        return True

    def _handle_take_wave_wheel(self, dx: float, dy: float, ev: dict[str, Any], ctx: Any) -> bool:
        self._ensure_take_editor_state()
        if self._take_ed_dur <= MIN_TAKE_SLICE_SEC:
            return False
        mods = ev.get("modifiers") or {}
        if abs(dx) > 1e-6 or mods.get("shift"):
            span = max(0.05, self._take_ed_view_end - self._take_ed_view_start)
            delta = (-dx if abs(dx) > 1e-6 else -dy) * span * 0.16
            self._take_pan_by(delta)
        elif abs(dy) > 1e-6:
            scr = ev.get("screen")
            anchor = self._take_x_to_sec(float(scr[0])) if (isinstance(scr, list) and len(scr) >= 1) else None
            self._take_zoom_by(0.80 if dy > 0 else 1.25, anchor_sec=anchor)
        self._render_studio(ctx)
        return True

    # --- Widget Handlers ---

    def _wire_take_editor_handlers(self, nb: Any) -> None:
        self._ensure_take_editor_state()

        @nb.on_click("btn_take_zoom_in")
        def _on_tz_in(ctx: Any) -> None:
            self._take_zoom_by(0.65)
            self._render_studio(ctx)

        @nb.on_click("btn_take_zoom_out")
        def _on_tz_out(ctx: Any) -> None:
            self._take_zoom_by(1.55)
            self._render_studio(ctx)

        @nb.on_click("btn_take_zoom_fit")
        def _on_tz_fit(ctx: Any) -> None:
            self._ensure_take_editor_state()
            self._take_ed_view_start = 0.0
            self._take_ed_view_end = float(self._take_ed_dur)
            self._render_studio(ctx)

        @nb.on_change("take_fade_sel")
        def _on_take_fade(ctx: Any) -> None:
            self._ensure_take_editor_state()
            self._take_ed_fade_ms = str(ctx.value("take_fade_sel") or "5").strip()

        @nb.on_click("btn_take_play_sel")
        def _on_take_play_sel(ctx: Any) -> None:
            self._toggle_play_take_selection(ctx)

        @nb.on_click("btn_take_auto_trim")
        def _on_take_auto_trim(ctx: Any) -> None:
            self._ensure_take_editor_state()
            real = self._focal_node()
            if real is None or real.kind != "realization":
                return
            sha = str(real.payload.get("audio_sha256") or "").strip()
            if not sha or not self.controller.blob_store.has(sha):
                return
            pcm, sr = read_audio_file(self.controller.blob_store.path_for(sha))
            s0, s1 = detect_silence_bounds(pcm, sr, threshold_db=-42.0, pad_ms=15.0)
            self._take_ed_sel_start = s0
            self._take_ed_sel_end = s1
            self._take_ed_cut_sec = round(0.5 * (s0 + s1), 4)
            ctx.toast(f"Auto-Trim selected {s0:.2f}s – {s1:.2f}s ({s1 - s0:.2f}s) — click ✂ Crop or ▶ Play Sel")
            self._render_studio(ctx)

        @nb.on_click("btn_take_crop")
        def _on_take_crop(ctx: Any) -> None:
            self._ensure_take_editor_state()
            real = self._focal_node()
            if real is None or real.kind != "realization":
                return
            self._take_ed_playing_sel = False
            self.run_command(
                format_command(
                    "take.trim",
                    real.id,
                    start=round(self._take_ed_sel_start, 4),
                    end=round(self._take_ed_sel_end, 4),
                    fade_ms=float(self._take_ed_fade_ms or "5"),
                ),
                ctx=ctx,
            )

        @nb.on_click("btn_take_save_slice")
        def _on_take_save_slice(ctx: Any) -> None:
            self._ensure_take_editor_state()
            real = self._focal_node()
            if real is None or real.kind != "realization":
                return
            self._take_ed_playing_sel = False
            self.run_command(
                format_command(
                    "take.trim",
                    real.id,
                    start=round(self._take_ed_sel_start, 4),
                    end=round(self._take_ed_sel_end, 4),
                    fade_ms=float(self._take_ed_fade_ms or "5"),
                    as_new=True,
                ),
                ctx=ctx,
            )

        @nb.on_click("btn_take_split")
        def _on_take_split(ctx: Any) -> None:
            self._ensure_take_editor_state()
            real = self._focal_node()
            if real is None or real.kind != "realization":
                return
            self._take_ed_playing_sel = False
            self.run_command(
                format_command(
                    "take.split",
                    real.id,
                    at=round(self._take_ed_cut_sec, 4),
                    fade_ms=float(self._take_ed_fade_ms or "5"),
                ),
                ctx=ctx,
            )

        @nb.on_click("btn_take_denoise")
        def _on_take_denoise(ctx: Any) -> None:
            self._ensure_take_editor_state()
            real = self._focal_node()
            if real is None or real.kind != "realization":
                return
            self._take_ed_playing_sel = False
            self.run_command(format_command("take.denoise", real.id, hpf_hz=140, strength=0.80), ctx=ctx)

        @nb.on_click("btn_take_norm")
        def _on_take_norm(ctx: Any) -> None:
            self._ensure_take_editor_state()
            real = self._focal_node()
            if real is None or real.kind != "realization":
                return
            self._take_ed_playing_sel = False
            self.run_command(format_command("take.normalize", real.id, peak_db=-1.0), ctx=ctx)

        @nb.on_click("btn_take_reverse")
        def _on_take_reverse(ctx: Any) -> None:
            self._ensure_take_editor_state()
            real = self._focal_node()
            if real is None or real.kind != "realization":
                return
            self._take_ed_playing_sel = False
            self.run_command(
                format_command("take.reverse", real.id, fade_ms=float(self._take_ed_fade_ms or "5")),
                ctx=ctx,
            )

        @nb.on_click("btn_take_rate_dec")
        def _on_take_rate_dec(ctx: Any) -> None:
            self._ensure_take_editor_state()
            self._take_ed_stretch_rate = round(max(0.25, self._take_ed_stretch_rate - 0.05), 2)
            self._render_studio(ctx)

        @nb.on_click("btn_take_rate_inc")
        def _on_take_rate_inc(ctx: Any) -> None:
            self._ensure_take_editor_state()
            self._take_ed_stretch_rate = round(min(4.0, self._take_ed_stretch_rate + 0.05), 2)
            self._render_studio(ctx)

        @nb.on_click("btn_take_pitch_dec")
        def _on_take_pitch_dec(ctx: Any) -> None:
            self._ensure_take_editor_state()
            self._take_ed_stretch_st = max(-24, int(self._take_ed_stretch_st) - 1)
            self._render_studio(ctx)

        @nb.on_click("btn_take_pitch_inc")
        def _on_take_pitch_inc(ctx: Any) -> None:
            self._ensure_take_editor_state()
            self._take_ed_stretch_st = min(24, int(self._take_ed_stretch_st) + 1)
            self._render_studio(ctx)

        @nb.on_change("take_stretch_mode_sel")
        def _on_take_stretch_mode(ctx: Any) -> None:
            self._ensure_take_editor_state()
            self._take_ed_stretch_mode = str(ctx.value("take_stretch_mode_sel") or "pv").strip().lower()

        @nb.on_change("take_fit_bars_sel")
        def _on_take_fit_bars(ctx: Any) -> None:
            self._ensure_take_editor_state()
            self._take_ed_fit_bars = str(ctx.value("take_fit_bars_sel") or "2").strip()

        @nb.on_click("btn_take_stretch")
        def _on_take_stretch(ctx: Any) -> None:
            self._ensure_take_editor_state()
            real = self._focal_node()
            if real is None or real.kind != "realization":
                return
            self._take_ed_playing_sel = False
            self.run_command(
                format_command(
                    "take.stretch",
                    real.id,
                    rate=round(float(self._take_ed_stretch_rate), 4),
                    semitones=int(self._take_ed_stretch_st),
                    mode=str(self._take_ed_stretch_mode or "pv"),
                    fade_ms=float(self._take_ed_fade_ms or "5"),
                ),
                ctx=ctx,
            )

        @nb.on_click("btn_take_fit_bpm")
        def _on_take_fit_bpm(ctx: Any) -> None:
            self._ensure_take_editor_state()
            real = self._focal_node()
            if real is None or real.kind != "realization":
                return
            self._take_ed_playing_sel = False
            self.run_command(
                format_command(
                    "take.stretch",
                    real.id,
                    fit_bars=float(self._take_ed_fit_bars or "2"),
                    semitones=int(self._take_ed_stretch_st),
                    mode=str(self._take_ed_stretch_mode or "pv"),
                    follow_bpm=True,
                    fade_ms=float(self._take_ed_fade_ms or "5"),
                ),
                ctx=ctx,
            )

        @nb.on_click("btn_take_to_sampler")
        def _on_take_to_sampler(ctx: Any) -> None:
            real = self._focal_node()
            if real is None or real.kind != "realization":
                return
            res = self.run_command(format_command("sampler.from_take", real.id), ctx=ctx)
            if res.ok and res.data.get("node"):
                vid = str(res.data["node"]["id"])
                self.selected_voice_id = vid
                self.focal_node_id = vid
                self.view_mode = "editor"
                self._render_studio(ctx)
