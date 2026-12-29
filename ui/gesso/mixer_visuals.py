"""Mixer Visual Mixing Support: Real-Time 32-Band FFT Spectrum, Analytical EQ Curve & Live LUFS (`SPEC-095` / `WRK-105`)."""
from __future__ import annotations

from typing import Any, Mapping

from core.eq_curve import (
    EQ_FREQ_TICKS,
    EQ_MAX_HZ,
    EQ_MIN_HZ,
    compute_fx_chain_eq_curve,
    freq_to_log_x,
    lufs_zone_color,
)

from .shared import *  # noqa: F401,F403

_EQ_DB_MIN = -18.0
_EQ_DB_MAX = 12.0
_SPEC_DB_MIN = -60.0
_SPEC_DB_MAX = 0.0
_LUFS_GAUGE_MIN = -36.0
_LUFS_GAUGE_MAX = 0.0


class GessoMixerVisualsMixin:
    """Dedicated Mixer Visual Scope Deck (`∿ Scope`) + 30 Hz live FFT/LUFS overlay (`SPEC-095`)."""

    def _sync_live_master_dynamics(self, board: Node | None = None) -> None:
        """Push active Master Bus `comp` & `limiter` FX straight to the lock-free C audio engine (`BUG-124`)."""
        if self.audio is None or not hasattr(self.audio, "set_master_dynamics"):
            return
        bd = board if board is not None else self._active_mix_board()
        self.audio.set_master_dynamics(self._channel_fx_modules(bd) if bd is not None else ())

    def _ensure_mixer_visual_state(self) -> None:
        if not hasattr(self, "_mix_scope_visible"):
            self._mix_scope_visible: bool = True
        if not hasattr(self, "_mix_scope_plot_rect"):
            self._mix_scope_plot_rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        if not hasattr(self, "_mix_scope_lufs_rect"):
            self._mix_scope_lufs_rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        if not hasattr(self, "_mix_scope_target_lufs"):
            self._mix_scope_target_lufs: float = -14.0

    @staticmethod
    def _eq_db_to_y(db: float, py0: float, ph: float) -> float:
        t = (max(_EQ_DB_MIN, min(_EQ_DB_MAX, float(db))) - _EQ_DB_MIN) / (_EQ_DB_MAX - _EQ_DB_MIN)
        return py0 + ph * (1.0 - t)

    def _render_mixer_scope_deck(
        self,
        sc: Any,
        nb: Any,
        C: Any,
        board: Node,
        owner_node: Node,
        fx_node: Node | None,
        cx: float,
        scope_y: float,
        cw: float,
        scope_h: float,
    ) -> None:
        """Render the static Visual Scope Deck: Log-Freq Grid + Channel EQ/HPF Curve + Master LUFS shell."""
        self._ensure_mixer_visual_state()
        sc.rounded_rect(
            cx, scope_y, cw, scope_h, corner_radius=8.0,
            fill=C.from_hex(0x090F1E), border_width=1.1, border_color=C.from_hex(0x1E293B),
        )

        lufs_w = min(244.0, max(188.0, cw * 0.24))
        lx = cx + cw - lufs_w - 6.0
        ly = scope_y + 5.0
        lh = scope_h - 10.0

        # --- Left Panel: Spectrum & Analytical EQ/HPF Curve ---
        px_card = cx + 6.0
        pw_card = max(180.0, lx - px_card - 8.0)
        owner_lbl = "MASTER BUS" if owner_node.kind == "mix_board" else _display_name(owner_node).replace("Mix: ", "")
        is_master = owner_node.kind == "mix_board"
        mods = list(fx_node.payload.get("modules") or ()) if fx_node is not None else []
        eq_res = compute_fx_chain_eq_curve(mods, num_points=68)

        sc.text(
            px_card + 6.0, scope_y + 5.0,
            self._trunc(f"∿ Spectrum + EQ · {owner_lbl}", max(120.0, pw_card * 0.45), 9.6, bold=True),
            font_size=9.6, bold=True, color=C.from_hex(0xE9D5FF if is_master else 0x38BDF8),
        )
        # Active EQ/HPF anchor summary pills on header right
        if eq_res.anchors:
            pill_txt = "  ·  ".join(str(a["label"]) for a in eq_res.anchors[:5])
            sc.text(
                px_card + pw_card - min(pw_card * 0.54, len(pill_txt) * 5.4 + 8.0),
                scope_y + 5.5,
                self._trunc(pill_txt, max(80.0, pw_card * 0.54), 8.8, mono=True, bold=True),
                font_size=8.8, mono=True, bold=True, color=C.from_hex(0xFBBF24 if is_master else 0x7DD3FC),
            )
        else:
            sc.text(
                px_card + pw_card - 178.0, scope_y + 5.5,
                "Flat 0 dB · add HPF / EQ3",
                font_size=8.6, mono=True, color=C.from_hex(0x475569),
            )

        plot_x = px_card + 28.0
        plot_y = scope_y + 20.0
        plot_w = max(120.0, pw_card - 34.0)
        plot_h = max(44.0, scope_h - 36.0)
        self._mix_scope_plot_rect = (plot_x, plot_y, plot_w, plot_h)

        sc.rounded_rect(
            plot_x, plot_y, plot_w, plot_h, corner_radius=5.0,
            fill=C.from_hex(0x060B16), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        sc.push_clip(plot_x + 1.0, plot_y + 1.0, plot_w - 2.0, plot_h - 2.0)

        # Horizontal dB grid lines (+6, 0, -6, -12 dB)
        for db_g in (6.0, 0.0, -6.0, -12.0):
            gy = self._eq_db_to_y(db_g, plot_y, plot_h)
            is_zero = abs(db_g) < 1e-6
            sc.rounded_rect(plot_x, gy, plot_w, 1.0, fill=C.from_hex(0x334155 if is_zero else 0x131E33))

        # Vertical log-frequency grid lines
        for f_hz in EQ_FREQ_TICKS:
            fx = plot_x + freq_to_log_x(f_hz, f_min=EQ_MIN_HZ, f_max=EQ_MAX_HZ) * plot_w
            sc.rounded_rect(fx, plot_y, 1.0, plot_h, fill=C.from_hex(0x131E33))

        # Analytical EQ/HPF Response Curve fill + glowing stroke
        zero_y = self._eq_db_to_y(0.0, plot_y, plot_h)
        curve_col = 0xFBBF24 if is_master else 0x38BDF8
        if eq_res.has_active_eq:
            pts_x: list[float] = []
            pts_y: list[float] = []
            for f_hz, db_v in zip(eq_res.freqs_hz, eq_res.gains_db):
                pts_x.append(plot_x + freq_to_log_x(f_hz, f_min=EQ_MIN_HZ, f_max=EQ_MAX_HZ) * plot_w)
                pts_y.append(self._eq_db_to_y(db_v, plot_y, plot_h))

            for i in range(len(pts_x) - 1):
                x0, y0 = pts_x[i], pts_y[i]
                x1, y1 = pts_x[i + 1], pts_y[i + 1]
                seg_w = max(1.5, x1 - x0 + 0.6)
                ym = 0.5 * (y0 + y1)
                # Subtle boost/cut shaded ribbon toward 0 dB
                if abs(ym - zero_y) > 1.2:
                    is_boost = ym < zero_y
                    r_top = min(ym, zero_y)
                    r_h = abs(zero_y - ym)
                    fill_rib = C(56, 189, 248, 34) if is_boost else C(245, 158, 11, 30)
                    sc.rounded_rect(x0, r_top, seg_w, r_h, fill=fill_rib)
                # Crisp piecewise curve stroke (handles steep HPF slopes cleanly)
                s_top = min(y0, y1) - 1.1
                s_h = max(2.2, abs(y1 - y0) + 2.2)
                sc.rounded_rect(x0, s_top, seg_w, s_h, corner_radius=1.0, fill=C.from_hex(curve_col))

            # Glowing control anchor nodes
            for anc in eq_res.anchors:
                ax = plot_x + freq_to_log_x(float(anc["freq_hz"]), f_min=EQ_MIN_HZ, f_max=EQ_MAX_HZ) * plot_w
                ay = self._eq_db_to_y(float(anc["curve_db"]), plot_y, plot_h)
                dot_c = 0xF59E0B if anc["kind"] == "hpf" else (0xE9D5FF if is_master else 0x7DD3FC)
                sc.rounded_rect(ax - 3.0, ay - 3.0, 6.0, 6.0, corner_radius=3.0, fill=C.from_hex(dot_c), border_width=1.0, border_color=C.from_hex(0x090F1E))
        else:
            sc.rounded_rect(plot_x, zero_y - 0.75, plot_w, 1.5, fill=C(56, 189, 248, 110))

        sc.pop_clip()

        # Left dB axis labels
        for db_lbl, db_v in (("+6", 6.0), ("0", 0.0), ("-12", -12.0)):
            gy = self._eq_db_to_y(db_v, plot_y, plot_h)
            sc.text(px_card + 2.0, gy - 4.5, db_lbl, font_size=7.8, mono=True, color=C.from_hex(0x64748B))

        # Bottom frequency tick labels
        for f_hz in (60, 125, 250, 500, 1000, 2000, 4000, 8000, 16000):
            fx = plot_x + freq_to_log_x(f_hz, f_min=EQ_MIN_HZ, f_max=EQ_MAX_HZ) * plot_w
            flbl = f"{f_hz // 1000}k" if f_hz >= 1000 else str(f_hz)
            sc.text(fx - 7.0, plot_y + plot_h + 2.5, flbl, font_size=7.8, mono=True, color=C.from_hex(0x64748B))

        # --- Right Panel: Live Master Loudness (LUFS) Card ---
        target_lufs = self._resolve_decimal_param(board, "target_lufs_node_id", "target_lufs", -14.0)
        self._mix_scope_target_lufs = float(target_lufs)
        self._mix_scope_lufs_rect = (lx, ly, lufs_w, lh)

        sc.rounded_rect(
            lx, ly, lufs_w, lh, corner_radius=6.0,
            fill=C.from_hex(0x0B1324), border_width=1.0, border_color=C.from_hex(0x334155),
        )
        sc.text(lx + 8.0, ly + 5.0, "MASTER LUFS", font_size=8.6, mono=True, bold=True, color=C.from_hex(0xC084FC))
        sc.text(lx + 92.0, ly + 5.0, f"Tgt {target_lufs:.1f}", font_size=8.2, mono=True, color=C.from_hex(0x94A3B8))
        nb.button("btn_mix_lufs_reset", "↺", accent=C.from_hex(0x334155), rect=(lx + lufs_w - 26.0, ly + 3.0, 20.0, 17.0))

        # Static idle readout (covered live during playback by 30 Hz overlay!)
        sc.text(lx + 8.0, ly + 23.0, "S  —.— LUFS", font_size=13.0, mono=True, bold=True, color=C.from_hex(0x64748B))
        sc.text(lx + 8.0, ly + 43.0, "M —.— · I —.— · PK —", font_size=8.3, mono=True, color=C.from_hex(0x64748B))

        # Horizontal Target LUFS Gauge Rail (-36 .. 0 LUFS, redline zone > -6 LUFS, `BUG-124`)
        gx, gy_g, gw = lx + 8.0, ly + lh - 26.0, lufs_w - 16.0
        sc.rounded_rect(gx, gy_g, gw, 9.0, corner_radius=3.0, fill=C.from_hex(0x060B16), border_width=1.0, border_color=C.from_hex(0x1E293B))
        hot_f = (-6.0 - _LUFS_GAUGE_MIN) / (_LUFS_GAUGE_MAX - _LUFS_GAUGE_MIN)
        hot_x = gx + hot_f * gw
        sc.rounded_rect(hot_x, gy_g + 1.0, max(2.0, gx + gw - hot_x - 1.0), 7.0, corner_radius=2.0, fill=C(239, 68, 68, 42))
        t_frac = max(0.0, min(1.0, (target_lufs - _LUFS_GAUGE_MIN) / (_LUFS_GAUGE_MAX - _LUFS_GAUGE_MIN)))
        tx_m = gx + t_frac * gw
        sc.rounded_rect(tx_m - 1.0, gy_g - 2.0, 2.0, 13.0, fill=C.from_hex(0xF8FAFC))
        for glbl, gval in (("-36", -36.0), ("-24", -24.0), ("-14", -14.0), ("-6", -6.0), ("0", 0.0)):
            tf = (gval - _LUFS_GAUGE_MIN) / (_LUFS_GAUGE_MAX - _LUFS_GAUGE_MIN)
            lbl_w = len(glbl) * 4.5
            sc.text(max(gx, min(gx + gw - lbl_w, gx + tf * gw - lbl_w * 0.5)), gy_g + 12.0, glbl, font_size=7.2, mono=True, color=C.from_hex(0xEF4444 if gval >= -6.0 else 0x64748B))

    def _draw_mixer_scope_overlay(self, ov: Any, m: Mapping[str, Any]) -> None:
        """Draw zero-rebuild 30 Hz 32-band live FFT spectrum + live LUFS telemetry onto `live_transport`."""
        self._ensure_mixer_visual_state()
        if not self._mix_scope_visible:
            return
        px, py, pw, ph = self._mix_scope_plot_rect
        lx, ly, lw, lh = self._mix_scope_lufs_rect
        if pw <= 20.0 or ph <= 16.0:
            return
        C = self.gesso.Color

        # 1. Live 32-Band Log-FFT Spectrum Bars + Peak-Hold Caps
        spec_db = m.get("spectrum_db")
        peak_db_arr = m.get("spectrum_peak_db")
        if isinstance(spec_db, (list, tuple)) and len(spec_db) >= 8:
            n_b = len(spec_db)
            slot_w = pw / float(n_b)
            bar_w = max(2.0, slot_w - 2.0)
            ov.push_clip(px + 1.0, py + 1.0, pw - 2.0, ph - 2.0)
            for k in range(n_b):
                val = max(_SPEC_DB_MIN, min(_SPEC_DB_MAX, float(spec_db[k])))
                frac = (val - _SPEC_DB_MIN) / (_SPEC_DB_MAX - _SPEC_DB_MIN)
                bx = px + k * slot_w + 1.0
                if frac > 0.015:
                    bh = max(2.0, (ph - 2.0) * frac)
                    if k < n_b * 0.25:
                        bcol = C(129, 140, 248, 128)  # Sub/Bass indigo
                    elif k < n_b * 0.62:
                        bcol = C(56, 189, 248, 132)   # Low-Mid/Mid cyan
                    else:
                        bcol = C(45, 212, 191, 132)   # Presence/Air teal
                    ov.rounded_rect(bx, py + ph - 1.0 - bh, bar_w, bh, corner_radius=1.5, fill=bcol)
                if isinstance(peak_db_arr, (list, tuple)) and k < len(peak_db_arr):
                    pk_v = max(_SPEC_DB_MIN, min(_SPEC_DB_MAX, float(peak_db_arr[k])))
                    pk_f = (pk_v - _SPEC_DB_MIN) / (_SPEC_DB_MAX - _SPEC_DB_MIN)
                    if pk_f > 0.02:
                        pky = py + ph - 2.0 - (ph - 3.0) * pk_f
                        ov.rounded_rect(bx, pky, bar_w, 1.8, fill=C(186, 230, 253, 195))
            ov.pop_clip()

        # 2. Live Master LUFS Telemetry & Gauge Bar
        if lw <= 60.0 or lh <= 40.0:
            return
        s_lufs = float(m.get("lufs_short", -70.0))
        m_lufs = float(m.get("lufs_momentary", -70.0))
        i_lufs = float(m.get("lufs_integrated", -70.0))
        pk_db = float(m.get("peak_db", -96.0))
        tgt = float(self._mix_scope_target_lufs)

        def _fmt_lu(v: float) -> str:
            return "—.—" if (not math.isfinite(v) or v <= -69.5) else f"{v:+.1f}"

        def _fmt_pk(v: float) -> str:
            return "—" if (not math.isfinite(v) or v <= -90.0) else f"{v:.1f}"

        # Repaint readout area cleanly over static idle text (clipped to card bounds, `BUG-124`)
        ov.push_clip(lx + 2.0, ly + 2.0, lw - 4.0, lh - 4.0)
        ov.rounded_rect(lx + 4.0, ly + 21.0, lw - 8.0, 38.0, corner_radius=3.0, fill=C.from_hex(0x0B1324))
        s_col = lufs_zone_color(s_lufs, target_lufs=tgt)
        ov.text(
            lx + 8.0, ly + 23.0,
            f"S  {_fmt_lu(s_lufs)} LUFS",
            font_size=13.0, mono=True, bold=True, color=C.from_hex(s_col),
        )
        # Compact delta vs Target pill on the right of the Short-Term readout
        if math.isfinite(s_lufs) and s_lufs > -69.5 and lw >= 200.0:
            diff_lu = s_lufs - tgt
            d_txt = f"{diff_lu:+.1f} LU"
            d_bg = 0x7F1D1D if (diff_lu > 1.8 or pk_db > -0.5) else (0x14532D if diff_lu >= -3.5 else 0x1E293B)
            d_fg = 0xFCA5A5 if (diff_lu > 1.8 or pk_db > -0.5) else (0x86EFAC if diff_lu >= -3.5 else 0x94A3B8)
            ov.rounded_rect(lx + lw - 58.0, ly + 23.0, 50.0, 15.0, corner_radius=3.0, fill=C.from_hex(d_bg))
            ov.text(lx + lw - 54.0, ly + 26.0, d_txt, font_size=7.6, mono=True, bold=True, color=C.from_hex(d_fg))
        pk_col = 0xEF4444 if pk_db > -1.0 else (0xF59E0B if pk_db > -3.0 else 0x94A3B8)
        sub_txt = f"M {_fmt_lu(m_lufs)} · I {_fmt_lu(i_lufs)} · PK {_fmt_pk(pk_db)}"
        ov.text(
            lx + 8.0, ly + 43.0,
            self._trunc(sub_txt, max(80.0, lw - 16.0), 8.2, mono=True),
            font_size=8.2, mono=True, color=C.from_hex(pk_col),
        )

        # Live Gauge Fill (-36 .. 0 LUFS)
        gx, gy_g, gw = lx + 8.0, ly + lh - 26.0, lw - 16.0
        if s_lufs > _LUFS_GAUGE_MIN:
            s_frac = max(0.0, min(1.0, (s_lufs - _LUFS_GAUGE_MIN) / (_LUFS_GAUGE_MAX - _LUFS_GAUGE_MIN)))
            ov.rounded_rect(gx + 1.0, gy_g + 1.0, max(2.0, (gw - 2.0) * s_frac), 7.0, corner_radius=2.0, fill=C.from_hex(s_col))
        # Re-draw crisp white Target tick on top of gauge fill
        t_frac = max(0.0, min(1.0, (tgt - _LUFS_GAUGE_MIN) / (_LUFS_GAUGE_MAX - _LUFS_GAUGE_MIN)))
        ov.rounded_rect(gx + t_frac * gw - 1.0, gy_g - 2.0, 2.0, 13.0, fill=C.from_hex(0xF8FAFC))
        ov.pop_clip()
