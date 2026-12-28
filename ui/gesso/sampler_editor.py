"""Gesso Sampler & Transient Slicer Voice Editor + Live MIDI Audition Mixin (`WRK-058` / `SPEC-064`).

Provides:
  - Interactive Waveform + Transient Slice Marker Canvas (`sampler_wave_canvas`)
  - Clickable Slice Pads (`sampler_pad:<i>`) with `< 1 ms` live audition via `SamplerLiveAuditionCache`
  - Per-slice pitch/gain/attack/release/reverse/loop/choke controls & global Slices/Chromatic settings
  - Live MIDI keyboard/pad playback + Piano Roll / Step Sequencer `SamplerEngine` preview
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from core.instrument_ranges import pitch_label
from core.sampler import default_sampler_config, normalize_sampler_config
from engine.audio_io import ensure_stereo_f32, read_audio_file
from engine.protocol import RenderRequest
from engine.sampler_engine import SamplerLiveAuditionCache, compute_waveform_peaks
from engine.wasm_audition import _pitch_shift_resample

from .shared import *  # noqa: F401,F403

_SLICE_COLORS: tuple[int, ...] = (
    0x38BDF8,
    0xA855F7,
    0x22C55E,
    0xF59E0B,
    0xEC4899,
    0x14B8A6,
    0x6366F1,
    0xFB7185,
)


class GessoSamplerEditorMixin:
    def _sampler_audition_cache(self) -> SamplerLiveAuditionCache:
        cache = getattr(self, "_sampler_audition_obj", None)
        if cache is None:
            sr = int(self.audio.sample_rate) if getattr(self, "audio", None) is not None else 48000
            cache = SamplerLiveAuditionCache(sample_rate=sr)
            self._sampler_audition_obj = cache
        return cache

    def _active_sampler_voice(self) -> tuple[Node, Path] | None:
        """Return `(voice, source_wav_path)` if active Revolver voice is `engine_id=='sampler'` with source audio."""
        v = self._active_voice()
        if v is None or str(v.payload.get("engine_id", "")).strip().lower() != "sampler":
            return None
        ref_p = self.controller.runner._resolve_timbre_ref_path(self.controller.graph, v)
        if ref_p is None or not ref_p.is_file():
            return None
        return v, ref_p

    def _sampler_waveform_peaks(self, voice: Node, num_bins: int = 220) -> tuple[list[float], float, str]:
        """Return cached `(peaks_0_to_1, duration_sec, source_label)` for a Sampler voice."""
        ref_p = self.controller.runner._resolve_timbre_ref_path(self.controller.graph, voice)
        if ref_p is None or not ref_p.is_file():
            return [], 0.0, "(no source audio)"
        cache = getattr(self, "_sampler_wave_cache", None)
        if cache is None:
            cache = {}
            self._sampler_wave_cache = cache
        key = (str(ref_p.resolve()), int(num_bins))
        hit = cache.get(key)
        if hit is None:
            try:
                pcm, sr = read_audio_file(ref_p)
                dur = max(0.01, float(pcm.shape[0]) / float(max(8000, sr)))
                peaks = compute_waveform_peaks(pcm, num_bins=num_bins)
            except Exception:
                peaks, dur = [], 0.0
            hit = (peaks, dur)
            if len(cache) >= 24:
                cache.pop(next(iter(cache)))
            cache[key] = hit
        ref_nid = str(voice.payload.get("timbre_ref_node_id") or "")
        if ref_nid and ref_nid in self.controller.graph:
            lbl = _display_name(self.controller.graph.get(ref_nid))
        elif len(ref_p.stem) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in ref_p.stem):
            lbl = f"Audio Blob ({ref_p.stem[:10]})"
        else:
            lbl = ref_p.name
        return hit[0], hit[1], lbl

    def _sampler_config_for(self, voice: Node, *, dur_sec: float | None = None) -> dict[str, Any]:
        dp = voice.payload.get("default_params") or {}
        raw = dp.get("sampler")
        max_dur = (max(float(dur_sec), 0.05) + 0.05) if (dur_sec is not None and float(dur_sec) > 0.0) else None
        if isinstance(raw, Mapping):
            try:
                return normalize_sampler_config(raw, max_dur_sec=max_dur)
            except Exception:
                pass
        return default_sampler_config(duration_sec=max(float(dur_sec or 1.0), 0.05))

    def _render_sampler_preview_pcm(
        self,
        voice: Node,
        source_path: Path,
        raw_notes: Sequence[Mapping[str, Any]],
        *,
        length_bars: float,
        bpm: float,
        bpb: float,
        sample_rate: int,
    ) -> np.ndarray | None:
        """Render Phrase / Step Sequencer preview PCM through `SamplerEngine` (`< 20 ms`)."""
        eng = self.controller.runner._engines.get("sampler")
        if eng is None or not raw_notes:
            return None
        req = RenderRequest(
            phrase_notes=tuple(dict(nt) for nt in raw_notes),
            length_bars=float(length_bars),
            beats_per_bar=float(bpb),
            bpm=float(bpm),
            key=self._get_key(),
            voice_name=_display_name(voice),
            voice_role="instrument",
            caption="",
            model_ref=str(voice.payload.get("model_ref") or "sampler_v1"),
            seed=int(self.seed_value),
            sample_rate=int(sample_rate),
            params=dict(voice.payload.get("default_params") or {}),
            reference_audio_path=source_path,
        )
        try:
            res = eng.render(req)
            return ensure_stereo_f32(res.audio)
        except Exception:
            return None

    def _sync_melody_for_sampler(
        self,
        phrase: Node,
        shifted_notes: Sequence[Mapping[str, Any]],
        *,
        span_bars: float,
        bpm: float,
        bpb: float,
        phrase_frames: int,
        loop_frames: int,
        target_frame: int,
        need_seek: bool,
        pv_sig: Any,
        rec_ci_beats: int,
        metro_extra: Sequence[dict[str, Any]],
    ) -> bool:
        """Fast path in `_sync_audio_for_melody` when chambered Voice is `engine_id=='sampler'`."""
        sv_pair = self._active_sampler_voice()
        if sv_pair is None or not shifted_notes or self.audio is None:
            return False
        sv, src_p = sv_pair
        pcm = self._render_sampler_preview_pcm(
            sv, src_p, shifted_notes, length_bars=span_bars, bpm=bpm, bpb=bpb, sample_rate=self.audio.sample_rate
        )
        if pcm is None or len(pcm) == 0:
            return False
        if rec_ci_beats > 0 and len(pcm) > phrase_frames:
            pcm = pcm[:phrase_frames].copy()
        self._publish_preview_audio(
            pcm,
            fallback_key="melody_sampler",
            trim_db=-3.0,
            start_frame=target_frame if need_seek else None,
            loop_frames=phrase_frames,
            apply_loop_taper=True,
            extra_channels=list(metro_extra) or None,
        )
        self.audio.set_loop(0, loop_frames)
        if need_seek:
            self.audio.seek(target_frame)
        self._live_melody_sig = self._active_melody_live_sig()
        self._warm_melody_sig = self._live_melody_sig if rec_ci_beats == 0 else None
        return True

    def _prewarm_sampler_midi(self, fx_spec: Mapping[str, Any] | None) -> bool:
        sv_pair = self._active_sampler_voice()
        if sv_pair is None:
            return False
        v, src_p = sv_pair
        fx_sig = fx_spec["sig"] if isinstance(fx_spec, Mapping) else ()
        sig = ("sampler", v.id, v.content_hash, str(src_p), fx_sig)
        if sig != getattr(self, "_midi_last_prewarmed_voice_sig", None):
            self._midi_last_prewarmed_voice_sig = sig
            self._sampler_audition_cache().prewarm_voice(v.payload, src_p, fx_spec=fx_spec)
        return True

    def _try_play_sampler_midi_note(
        self,
        pitch: int,
        eff_gain: float,
        bend_semi: float,
        fx_spec: Mapping[str, Any] | None,
    ) -> bool:
        """Play a Sampler slice/chromatic note in `< 1 ms` through `Key: preview` Mixer FX."""
        if self.audio is None:
            return False
        sv_pair = self._active_sampler_voice()
        if sv_pair is None:
            return False
        v, src_p = sv_pair
        hit = self._sampler_audition_cache().get_note_sample(v.payload, src_p, int(pitch), fx_spec=fx_spec)
        if hit is None:
            return False
        pcm, is_oneshot, choke_grp = hit
        if abs(float(bend_semi)) >= 0.05:
            pcm = _pitch_shift_resample(pcm, float(bend_semi))
        # Choke group cut on live MIDI pads
        choke_map: dict[int, set[int]] = getattr(self, "_sampler_choke_pitches", None)
        if choke_map is None:
            choke_map = {}
            self._sampler_choke_pitches = choke_map
        if choke_grp > 0:
            for prev_p in list(choke_map.get(choke_grp, ())):
                if prev_p != int(pitch):
                    self.audio.audition_sample_off(prev_p)
            choke_map[choke_grp] = {int(pitch)}
        self.audio.audition_sample(pcm, gain=float(eff_gain), pitch=int(pitch))
        if is_oneshot:
            self._midi_perc_pitches.add(int(pitch))
        else:
            self._midi_perc_pitches.discard(int(pitch))
        return True

    def _audition_sampler_slice(self, voice: Node, slice_idx: int) -> bool:
        """Instant `< 1 ms` audition of a single Sampler slice through `Key: preview` FX."""
        if self.audio is None:
            return False
        ref_p = self.controller.runner._resolve_timbre_ref_path(self.controller.graph, voice)
        if ref_p is None or not ref_p.is_file():
            return False
        cfg = self._sampler_config_for(voice)
        slices = cfg.get("slices") or ()
        if not slices:
            return False
        idx = max(0, min(len(slices) - 1, int(slice_idx)))
        play_mode = str(cfg.get("play_mode", "slices"))
        pitch = int(cfg.get("root_pitch", 60)) if play_mode == "chromatic" else (int(cfg.get("base_pitch", 36)) + idx)
        v_eff = voice.payload_copy()
        if play_mode == "chromatic":
            v_eff.setdefault("default_params", {}).setdefault("sampler", {})["active_slice"] = idx
        fx_spec = self._build_preview_fx_spec(include_pan_in_sig=True)
        hit = self._sampler_audition_cache().get_note_sample(v_eff, ref_p, pitch, fx_spec=fx_spec)
        if hit is None:
            return False
        pcm, _oneshot, _cg = hit
        self.audio.audition_sample(pcm, gain=0.92, pitch=pitch)
        return True

    def _audition_sampler_demo(self, voice: Node) -> bool:
        """Render & play a quick ascending demo of up to 8 slices in the Sampler Voice Editor."""
        if self.audio is None:
            return False
        ref_p = self.controller.runner._resolve_timbre_ref_path(self.controller.graph, voice)
        if ref_p is None or not ref_p.is_file():
            return False
        cfg = self._sampler_config_for(voice)
        slices = cfg.get("slices") or ()
        if not slices:
            return False
        play_mode = str(cfg.get("play_mode", "slices"))
        if play_mode == "chromatic":
            root = int(cfg.get("root_pitch", 60))
            motif = [
                {"start_beat": 0.0, "dur_beats": 0.9, "pitch": root, "velocity": 108},
                {"start_beat": 1.0, "dur_beats": 0.9, "pitch": root + 4, "velocity": 108},
                {"start_beat": 2.0, "dur_beats": 0.9, "pitch": root + 7, "velocity": 112},
                {"start_beat": 3.0, "dur_beats": 1.0, "pitch": root + 12, "velocity": 116},
            ]
        else:
            base_p = int(cfg.get("base_pitch", 36))
            n_demo = min(8, len(slices))
            step_b = 4.0 / max(1, n_demo)
            motif = [
                {"start_beat": round(i * step_b, 4), "dur_beats": max(0.25, round(step_b * 0.9, 4)), "pitch": base_p + i, "velocity": 112}
                for i in range(n_demo)
            ]
        pcm = self._render_sampler_preview_pcm(
            voice, ref_p, motif, length_bars=1.0, bpm=120.0, bpb=4.0, sample_rate=self.audio.sample_rate
        )
        if pcm is None or len(pcm) == 0:
            return False
        self._warm_track_sig = None
        self._warm_score_sig = None
        self._warm_melody_sig = None
        pub_len = self._publish_preview_audio(pcm, fallback_key="sampler_audition", trim_db=-3.0, start_frame=0)
        self.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
        self.audio.set_loop(0, max(1, pub_len))
        self.audio.seek(0)
        self.audio.advancing = True
        self.audio.playing = True
        self.play_mode = "realization"
        self.is_playing = True
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())
        return True

    # --- Voice Editor Left & Right Panels when `engine_id == "sampler"` ---

    def _render_sampler_left_panel(self, sc: Any, nb: Any, voice: Node, lx: float, ref_y: float, lw: float) -> None:
        C = self.gesso.Color
        peaks, dur_sec, src_lbl = self._sampler_waveform_peaks(voice)
        has_src = dur_sec > 0.0
        cfg = self._sampler_config_for(voice, dur_sec=max(dur_sec, 1.0))
        play_mode = str(cfg.get("play_mode", "slices"))
        loop_mode = str(cfg.get("loop_mode", "one_shot"))
        sens = float(cfg.get("sensitivity", 0.45))

        sc.rounded_rect(
            lx + 14.0, ref_y, lw - 28.0, 122.0, corner_radius=7,
            fill=C.from_hex(0x0B1220), border_width=1.2,
            border_color=C.from_hex(0x06B6D4 if has_src else 0x334155),
        )
        sc.text(
            lx + 24.0, ref_y + 9.0,
            self._trunc(f"Sampler Source · {src_lbl} ({dur_sec:.2f}s)" if has_src else "Sampler Source (Drop .WAV or pick Take)", lw - 52.0, 10.8, bold=True),
            font_size=10.8, bold=True, color=C.from_hex(0x22D3EE if has_src else 0x94A3B8),
        )
        # Source take picker
        takes = [n for n in self.controller.graph.nodes(kind="realization") if str(n.payload.get("audio_sha256", "")).strip()]
        cur_tid = str(voice.payload.get("timbre_ref_node_id") or "")
        take_opts = [("", "Bind Take…")] + [(t.id, self._trunc(_display_name(t), 160.0, 10.0)) for t in takes[:24]]
        nb.dropdown("voice_sampler_take_sel", "", take_opts, value=cur_tid if any(k == cur_tid for k, _ in take_opts) else "", rect=(lx + 24.0, ref_y + 30.0, max(120.0, lw - 196.0), 26.0))
        nb.button("btn_sampler_autoslice", "⚡ Slice", accent=C.from_hex(0x0284C7), rect=(lx + lw - 166.0, ref_y + 30.0, 68.0, 26.0))
        nb.button("btn_sampler_to_phrase", "✦ → Phr", accent=C.from_hex(0x7C3AED), rect=(lx + lw - 92.0, ref_y + 30.0, 70.0, 26.0))

        # Play Mode & Loop Mode row
        pm_w = min(158.0, max(120.0, (lw - 56.0) * 0.44))
        nb.segmented_tabs(
            "voice_sampler_mode_tabs",
            [("slices", "Slices"), ("chromatic", "Chromatic")],
            value=play_mode,
            rect=(lx + 24.0, ref_y + 62.0, pm_w, 24.0),
        )
        nb.dropdown(
            "voice_sampler_loop_sel", "",
            [("one_shot", "One-Shot"), ("gate", "Gate"), ("loop", "Loop")],
            value=loop_mode,
            rect=(lx + 30.0 + pm_w, ref_y + 62.0, min(116.0, max(84.0, lw - pm_w - 122.0)), 24.0),
        )
        # Base / Root pitch indicator + steppers
        key_val = int(cfg.get("root_pitch", 60)) if play_mode == "chromatic" else int(cfg.get("base_pitch", 36))
        key_tag = "Root" if play_mode == "chromatic" else "Base"
        nb.button("btn_sampler_pitch_dec", "−", accent=C.from_hex(0x334155), rect=(lx + 24.0, ref_y + 92.0, 24.0, 22.0))
        sc.text(lx + 52.0, ref_y + 97.0, f"{key_tag}: {pitch_label(key_val)}", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        nb.button("btn_sampler_pitch_inc", "+", accent=C.from_hex(0x334155), rect=(lx + 132.0, ref_y + 92.0, 24.0, 22.0))
        nb.slider(
            "voice_sampler_sens_sl",
            f"Sens {int(round(sens * 100))}%",
            0.0, 1.0, value=sens,
            rect=(lx + 164.0, ref_y + 84.0, max(90.0, lw - 186.0), 32.0),
        )

    def _render_sampler_right_panel(self, sc: Any, nb: Any, voice: Node, rx: float, ly: float, rw: float, lh: float) -> None:
        C = self.gesso.Color
        peaks, dur_sec, src_lbl = self._sampler_waveform_peaks(voice, num_bins=max(96, min(260, int(rw / 2.2))))
        cfg = self._sampler_config_for(voice, dur_sec=max(dur_sec, 1.0))
        slices = list(cfg.get("slices") or [])
        sel_idx = max(0, min(len(slices) - 1, int(cfg.get("active_slice", 0)))) if slices else 0
        play_mode = str(cfg.get("play_mode", "slices"))
        base_p = int(cfg.get("base_pitch", 36))

        split_mode = bool(getattr(self, "_sampler_split_mode", False))
        btn_aud_r = (rx + rw - 82.0, ly + 8.0, 70.0, 24.0)
        btn_mrg_r = (btn_aud_r[0] - 68.0, ly + 8.0, 62.0, 24.0)
        btn_spl_r = (btn_mrg_r[0] - 68.0, ly + 8.0, 62.0, 24.0)
        sc.text(
            rx + 14.0, ly + 12.0,
            self._trunc(f"Transient Slicer · {len(slices)} Slice{'s' if len(slices) != 1 else ''}", max(70.0, btn_spl_r[0] - (rx + 14.0) - 8.0), 12.0, bold=True),
            font_size=12.0, bold=True, color=C.from_hex(0xF8FAFC),
        )
        nb.button("btn_sampler_split_mode", "✂ Split", accent=C.from_hex(0xD97706 if split_mode else 0x334155), rect=btn_spl_r)
        nb.button("btn_sampler_merge_slice", "⊖ Merge", accent=C.from_hex(0x475569 if len(slices) > 1 else 0x1E293B), rect=btn_mrg_r)
        nb.button("btn_sampler_audition", "♪ Play", accent=C.from_hex(0x0284C7), rect=btn_aud_r)
        hint_txt = (
            "SPLIT MODE ON · Click waveform to add slice marker (click ✂ Split to exit)"
            if split_mode
            else "Click: audition · Shift+Click / ✂ Split: split · Right-click / ⊖ Merge: merge"
        )
        sc.text(
            rx + 14.0, ly + 31.0,
            self._trunc(hint_txt, rw - 28.0, 9.5, mono=True),
            font_size=9.5, mono=True, color=C.from_hex(0xF59E0B if split_mode else 0x64748B),
        )

        # 1. Interactive Waveform + Slice Marker Canvas
        wx, wy = rx + 14.0, ly + 48.0
        ww = max(180.0, rw - 28.0)
        wh = min(132.0, max(92.0, lh * 0.28))
        self._sampler_wave_rect = (wx, wy, ww, wh)
        sc.rounded_rect(wx, wy, ww, wh, corner_radius=6, fill=C.from_hex(0x060B14), border_width=1.0, border_color=C.from_hex(0x1E293B))
        mid_y = wy + wh * 0.5
        sc.rect(wx + 2.0, mid_y, ww - 4.0, 1.0, fill=C(71, 85, 105, 110))

        eff_dur = max(0.05, dur_sec if dur_sec > 0.0 else (float(slices[-1]["end_sec"]) if slices else 1.0))
        # Draw slice background tints first
        slice_spans: list[tuple[int, float, float, int]] = []
        for i, sl in enumerate(slices):
            s0 = max(0.0, min(eff_dur, float(sl["start_sec"])))
            s1 = max(s0, min(eff_dur, float(sl["end_sec"])))
            sx0 = wx + (s0 / eff_dur) * ww
            sx1 = wx + (s1 / eff_dur) * ww
            sw = max(2.0, sx1 - sx0)
            col_hex = _SLICE_COLORS[i % len(_SLICE_COLORS)]
            r_c, g_c, b_c = (col_hex >> 16) & 255, (col_hex >> 8) & 255, col_hex & 255
            alpha = 52 if i == sel_idx else 20
            sc.rect(sx0, wy + 1.0, sw, wh - 2.0, fill=C(r_c, g_c, b_c, alpha))
            if i == sel_idx:
                sc.rect(sx0, wy + 1.0, sw, 2.5, fill=C.from_hex(col_hex))
            slice_spans.append((i, sx0, sw, col_hex))

        # Draw waveform bars on top of slice tints
        if peaks:
            n_b = len(peaks)
            bar_w = max(1.0, (ww - 4.0) / float(n_b))
            max_half_h = max(8.0, wh * 0.40)
            for bi, pk in enumerate(peaks):
                bh = max(1.5, float(pk) * max_half_h * 2.0)
                bx = wx + 2.0 + bi * bar_w
                sc.rect(bx, mid_y - bh * 0.5, max(1.0, bar_w - 0.5), bh, fill=C(226, 232, 240, 175))
        else:
            sc.text(wx + 12.0, mid_y - 6.0, "No audio bound yet — pick a Take or drop a .WAV file", font_size=10.5, color=C.from_hex(0x64748B))

        # Draw slice boundary lines & crisp pill labels ON TOP of waveform so they never get occluded
        for i, sx0, sw, col_hex in slice_spans:
            r_c, g_c, b_c = (col_hex >> 16) & 255, (col_hex >> 8) & 255, col_hex & 255
            sc.rect(sx0, wy + 1.0, 1.5 if i == sel_idx else 1.0, wh - 2.0, fill=C(r_c, g_c, b_c, 225 if i == sel_idx else 155))
            if sw >= 26.0:
                sc.rounded_rect(sx0 + 2.0, wy + 4.0, 22.0, 13.0, corner_radius=3, fill=C(6, 11, 20, 205))
                sc.text(sx0 + 4.0, wy + 5.0, f"S{i + 1}", font_size=9.0, mono=True, bold=(i == sel_idx), color=C.from_hex(0xF8FAFC if i == sel_idx else 0xCBD5E1))
            if sw >= 42.0 and play_mode == "slices" and (base_p + i) <= 127:
                sc.rounded_rect(sx0 + 2.0, wy + wh - 16.0, 26.0, 13.0, corner_radius=3, fill=C(6, 11, 20, 205))
                sc.text(sx0 + 4.0, wy + wh - 15.0, pitch_label(base_p + i), font_size=8.5, mono=True, color=C.from_hex(0xCBD5E1))

        sc.hit_region("sampler_wave_canvas", wx, wy, ww, wh, capture_drag=False)

        # 2. Clickable Slice Pad Strip (8 pads per page)
        py = wy + wh + 10.0
        pad_page = max(0, sel_idx // 8)
        page_start = pad_page * 8
        page_slices = slices[page_start : page_start + 8]
        n_pads = max(1, len(page_slices))
        has_pager = len(slices) > 8
        pager_w = 50.0 if has_pager else 0.0
        pad_area_w = ww - pager_w
        gap = 5.0
        pw = max(36.0, (pad_area_w - gap * (n_pads - 1)) / float(n_pads))
        for local_i, sl in enumerate(page_slices):
            g_idx = page_start + local_i
            px = wx + local_i * (pw + gap)
            is_sel = g_idx == sel_idx
            col_hex = _SLICE_COLORS[g_idx % len(_SLICE_COLORS)]
            sc.rounded_rect(
                px, py, pw, 34.0, corner_radius=5,
                fill=C.from_hex(0x1E293B if is_sel else 0x0B1220),
                border_width=1.6 if is_sel else 1.0,
                border_color=C.from_hex(col_hex if is_sel else 0x334155),
            )
            sc.text(px + 5.0, py + 4.0, f"S{g_idx + 1}", font_size=9.5, mono=True, bold=True, color=C.from_hex(col_hex if is_sel else 0xE2E8F0))
            sub_lbl = pitch_label(base_p + g_idx) if (play_mode == "slices" and base_p + g_idx <= 127) else f"{float(sl['end_sec']) - float(sl['start_sec']):.2f}s"
            if sl.get("reverse"):
                sub_lbl = f"↻{sub_lbl}"
            sc.text(px + 5.0, py + 18.0, self._trunc(sub_lbl, pw - 8.0, 8.5, mono=True), font_size=8.5, mono=True, color=C.from_hex(0x94A3B8))
            sc.hit_region(f"sampler_pad:{g_idx}", px, py, pw, 34.0, capture_drag=False)

        if has_pager:
            pgx = wx + pad_area_w + 4.0
            nb.button("btn_sampler_page_prev", "<", accent=C.from_hex(0x334155), rect=(pgx, py, 21.0, 34.0))
            nb.button("btn_sampler_page_next", ">", accent=C.from_hex(0x334155), rect=(pgx + 25.0, py, 21.0, 34.0))

        # 3. Selected Slice Controls Inspector
        if slices:
            sl = slices[sel_idx]
            iy = py + 44.0
            ih = max(124.0, ly + lh - iy - 12.0)
            sc.rounded_rect(wx, iy, ww, ih, corner_radius=6, fill=C.from_hex(0x0B1220), border_width=1.0, border_color=C.from_hex(0x1E293B))
            s0, s1 = float(sl["start_sec"]), float(sl["end_sec"])
            note_txt = pitch_label(base_p + sel_idx) if (play_mode == "slices" and base_p + sel_idx <= 127) else "Chromatic"
            sc.text(
                wx + 10.0, iy + 9.0,
                self._trunc(f"Slice {sel_idx + 1} · {s0:.3f}s–{s1:.3f}s ({(s1 - s0)*1000:.0f} ms) · {note_txt}", ww - 160.0, 10.5, bold=True),
                font_size=10.5, bold=True, color=C.from_hex(0xE2E8F0),
            )
            nb.button("btn_sampler_hit_sel", "▶ Hit", accent=C.from_hex(0x22C55E), rect=(wx + ww - 144.0, iy + 6.0, 58.0, 22.0))
            nb.button("btn_sampler_del_sel", "✕ Merge", accent=C.from_hex(0x991B1B if len(slices) > 1 else 0x334155), rect=(wx + ww - 80.0, iy + 6.0, 70.0, 22.0))

            col_w = max(100.0, (ww - 30.0) * 0.5)
            nb.slider("voice_sampler_sl_pitch", f"Pitch ({float(sl['pitch_semi']):+.1f} st)", -24.0, 24.0, value=float(sl["pitch_semi"]), rect=(wx + 10.0, iy + 34.0, col_w, 34.0))
            nb.slider("voice_sampler_sl_gain", f"Gain ({float(sl['gain_db']):+.1f} dB)", -24.0, 12.0, value=float(sl["gain_db"]), rect=(wx + 20.0 + col_w, iy + 34.0, col_w, 34.0))
            nb.slider("voice_sampler_sl_atk", f"Attack ({float(sl['attack_ms']):.0f} ms)", 0.0, 250.0, value=min(250.0, float(sl["attack_ms"])), rect=(wx + 10.0, iy + 72.0, col_w, 34.0))
            nb.slider("voice_sampler_sl_rel", f"Release ({float(sl['release_ms']):.0f} ms)", 1.0, 1000.0, value=min(1000.0, float(sl["release_ms"])), rect=(wx + 20.0 + col_w, iy + 72.0, col_w, 34.0))

            by = iy + 112.0
            if by + 26.0 <= iy + ih - 4.0:
                rev_on = bool(sl.get("reverse", False))
                loop_on = bool(sl.get("loop", False))
                nb.button("btn_sampler_rev_toggle", "↻ Reverse: ON" if rev_on else "↻ Reverse", accent=C.from_hex(0x0284C7 if rev_on else 0x334155), rect=(wx + 10.0, by, 104.0, 24.0))
                nb.button("btn_sampler_loop_toggle", "Loop: ON" if loop_on else "Loop", accent=C.from_hex(0x10B981 if loop_on else 0x334155), rect=(wx + 120.0, by, 78.0, 24.0))
                nb.dropdown(
                    "voice_sampler_choke_sel", "",
                    [("0", "Choke: Off"), ("1", "Choke: G1"), ("2", "Choke: G2"), ("3", "Choke: G3"), ("4", "Choke: G4")],
                    value=str(int(sl.get("choke_group", 0))),
                    rect=(wx + 204.0, by, min(116.0, max(82.0, ww - 214.0)), 24.0),
                )

    def _wire_sampler_handlers(self, nb: Any) -> None:
        @nb.on_change("voice_sampler_take_sel")
        def _on_sampler_take(ctx: Any) -> None:
            v = self._active_voice()
            tid = str(ctx.value("voice_sampler_take_sel") or "").strip()
            if v is not None and v.is_editable and tid:
                self.run_command(format_command("sampler.bind_take", v.id, tid, reslice=True), ctx=ctx)

        @nb.on_click("btn_sampler_autoslice")
        def _on_sampler_autoslice(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                self.run_command(format_command("sampler.slice", v.id, sensitivity=cfg["sensitivity"]), ctx=ctx)

        @nb.on_click("btn_sampler_to_phrase")
        def _on_sampler_to_phrase(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None:
                res = self.run_command(format_command("sampler.to_phrase", v.id), ctx=ctx)
                if res.ok and res.data.get("node"):
                    self.run_command(format_command("view.focus", str(res.data["node"]["id"]), open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("voice_sampler_mode_tabs")
        def _on_sampler_mode(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self.run_command(format_command("sampler.update_config", v.id, play_mode=str(ctx.value("voice_sampler_mode_tabs"))), ctx=ctx)

        @nb.on_change("voice_sampler_loop_sel")
        def _on_sampler_loop_mode(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self.run_command(format_command("sampler.update_config", v.id, loop_mode=str(ctx.value("voice_sampler_loop_sel"))), ctx=ctx)

        @nb.on_click("btn_sampler_pitch_dec")
        def _on_sampler_pitch_dec(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                if cfg["play_mode"] == "chromatic":
                    self.run_command(format_command("sampler.update_config", v.id, root_pitch=max(12, int(cfg["root_pitch"]) - 12)), ctx=ctx)
                else:
                    self.run_command(format_command("sampler.update_config", v.id, base_pitch=max(12, int(cfg["base_pitch"]) - 12)), ctx=ctx)

        @nb.on_click("btn_sampler_pitch_inc")
        def _on_sampler_pitch_inc(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                if cfg["play_mode"] == "chromatic":
                    self.run_command(format_command("sampler.update_config", v.id, root_pitch=min(108, int(cfg["root_pitch"]) + 12)), ctx=ctx)
                else:
                    self.run_command(format_command("sampler.update_config", v.id, base_pitch=min(108, int(cfg["base_pitch"]) + 12)), ctx=ctx)

        @nb.on_change("voice_sampler_sens_sl")
        def _on_sampler_sens(ctx: Any) -> None:
            v = self._active_voice()
            if v is None or not v.is_editable:
                return
            val = round(float(ctx.value("voice_sampler_sens_sl")), 2)
            cfg = self._sampler_config_for(v)
            prev_val = round(float(cfg.get("sensitivity", 0.45)), 2)
            if abs(val - prev_val) < 0.015:
                return
            now = time.monotonic()
            last_t = float(getattr(self, "_sampler_sens_last_t", 0.0) or 0.0)
            last_vid = str(getattr(self, "_sampler_sens_last_vid", "") or "")
            # Throttle rapid drag ticks to ~15 Hz max while keeping final edges crisp (`BUG-118`)
            if last_vid == v.id and (now - last_t) < 0.065 and abs(val - prev_val) < 0.06 and 0.02 < val < 0.98:
                return
            self._sampler_sens_last_t = now
            self._sampler_sens_last_vid = v.id
            ref_p = self.controller.runner._resolve_timbre_ref_path(self.controller.graph, v)
            if ref_p is not None and ref_p.is_file():
                # Fast-path cached PCM + STFT feature reslice (`< 1 ms` warm!) + coalesced Undo within a drag burst
                cache = getattr(self, "_sampler_pcm_cache", None)
                if cache is None:
                    cache = {}
                    self._sampler_pcm_cache = cache
                try:
                    st = ref_p.stat()
                    ckey = (str(ref_p.resolve()), int(st.st_mtime_ns), int(st.st_size))
                except OSError:
                    ckey = (str(ref_p), 0, 0)
                cached_pcm = cache.get(ckey)
                if cached_pcm is None:
                    pcm, sr = read_audio_file(ref_p)
                    dur_s = max(0.02, float(pcm.shape[0]) / float(max(8000, sr)))
                    if len(cache) >= 8:
                        cache.clear()
                    cache[ckey] = (pcm, int(sr), dur_s)
                else:
                    pcm, sr, dur_s = cached_pcm
                from engine.sampler_engine import slice_audio_by_transients

                min_ms = float(cfg.get("min_slice_ms", 60.0))
                new_slices = slice_audio_by_transients(pcm, sr, sensitivity=val, min_slice_ms=min_ms)
                old_bounds = [(round(float(s["start_sec"]), 3), round(float(s["end_sec"]), 3)) for s in (cfg.get("slices") or ())]
                new_bounds = [(round(float(s["start_sec"]), 3), round(float(s["end_sec"]), 3)) for s in new_slices]
                vp = v.payload_copy()
                dp = dict(vp.get("default_params") or {})
                new_cfg = dict(cfg)
                new_cfg["sensitivity"] = val
                new_cfg["slices"] = new_slices
                new_cfg["active_slice"] = max(0, min(len(new_slices) - 1, int(cfg.get("active_slice", 0))))
                dp["sampler"] = normalize_sampler_config(new_cfg, max_dur_sec=dur_s + 0.01)
                vp["default_params"] = dp
                # Coalesce Undo within an active 1.0 s drag burst so Ctrl+Z undoes the whole drag cleanly
                in_burst = (last_vid == v.id) and (now - last_t) < 1.0
                with self.controller._lock:
                    self.controller.graph.update_node(v.id, payload=vp, _record_undo=(not in_burst))
                    if new_bounds != old_bounds or (now - last_t) >= 0.20:
                        self.controller._save()
                self._render_studio(ctx)
            else:
                self.run_command(format_command("sampler.update_config", v.id, sensitivity=val), ctx=ctx, toast=False)

        @nb.on_click("btn_sampler_audition")
        def _on_sampler_audition(ctx: Any) -> None:
            v = self._active_voice()
            if v is None or not self._audition_sampler_demo(v):
                ctx.toast("Bind source audio first to audition sampler")

        @nb.on_click("btn_sampler_hit_sel")
        def _on_sampler_hit_sel(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None:
                cfg = self._sampler_config_for(v)
                self._audition_sampler_slice(v, int(cfg.get("active_slice", 0)))

        @nb.on_click("btn_sampler_del_sel")
        def _on_sampler_del_sel(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                self.run_command(format_command("sampler.remove_slice", v.id, int(cfg.get("active_slice", 0))), ctx=ctx)

        @nb.on_click("btn_sampler_page_prev")
        def _on_sampler_page_prev(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                nxt = max(0, int(cfg.get("active_slice", 0)) - 8)
                self.run_command(format_command("sampler.update_config", v.id, active_slice=nxt), ctx=ctx, toast=False)

        @nb.on_click("btn_sampler_page_next")
        def _on_sampler_page_next(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                n_sl = len(cfg.get("slices") or ())
                nxt = min(max(0, n_sl - 1), int(cfg.get("active_slice", 0)) + 8)
                self.run_command(format_command("sampler.update_config", v.id, active_slice=nxt), ctx=ctx, toast=False)

        @nb.on_change("voice_sampler_sl_pitch")
        def _on_sampler_sl_pitch(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                self.run_command(format_command("sampler.update_slice", v.id, int(cfg["active_slice"]), pitch=round(float(ctx.value("voice_sampler_sl_pitch")), 1)), ctx=ctx, toast=False)

        @nb.on_change("voice_sampler_sl_gain")
        def _on_sampler_sl_gain(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                self.run_command(format_command("sampler.update_slice", v.id, int(cfg["active_slice"]), gain_db=round(float(ctx.value("voice_sampler_sl_gain")), 1)), ctx=ctx, toast=False)

        @nb.on_change("voice_sampler_sl_atk")
        def _on_sampler_sl_atk(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                self.run_command(format_command("sampler.update_slice", v.id, int(cfg["active_slice"]), attack_ms=round(float(ctx.value("voice_sampler_sl_atk")), 1)), ctx=ctx, toast=False)

        @nb.on_change("voice_sampler_sl_rel")
        def _on_sampler_sl_rel(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                self.run_command(format_command("sampler.update_slice", v.id, int(cfg["active_slice"]), release_ms=round(float(ctx.value("voice_sampler_sl_rel")), 1)), ctx=ctx, toast=False)

        @nb.on_click("btn_sampler_rev_toggle")
        def _on_sampler_rev(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                idx = int(cfg["active_slice"])
                cur = bool(cfg["slices"][idx].get("reverse", False))
                self.run_command(format_command("sampler.update_slice", v.id, idx, reverse=(not cur)), ctx=ctx)

        @nb.on_click("btn_sampler_split_mode")
        def _on_sampler_split_mode(ctx: Any) -> None:
            cur = bool(getattr(self, "_sampler_split_mode", False))
            self._sampler_split_mode = not cur
            ctx.toast("Split mode ON — click waveform to add slice markers" if self._sampler_split_mode else "Split mode OFF")
            self._render_studio(ctx)

        @nb.on_click("btn_sampler_merge_slice")
        def _on_sampler_merge_slice(ctx: Any) -> None:
            v = self._active_voice()
            if v is None or not v.is_editable:
                return
            cfg = self._sampler_config_for(v)
            slices = cfg.get("slices") or ()
            if len(slices) <= 1:
                ctx.toast("Only 1 slice left — use Shift+Click or ✂ Split to add a slice first")
                return
            idx = int(cfg.get("active_slice", 0))
            self.run_command(format_command("sampler.remove_slice", v.id, idx), ctx=ctx)

        @nb.on_click("btn_sampler_loop_toggle")
        def _on_sampler_loop_sl(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                idx = int(cfg["active_slice"])
                cur = bool(cfg["slices"][idx].get("loop", False))
                self.run_command(format_command("sampler.update_slice", v.id, idx, loop=(not cur)), ctx=ctx)

        @nb.on_change("voice_sampler_choke_sel")
        def _on_sampler_choke(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cfg = self._sampler_config_for(v)
                idx = int(cfg["active_slice"])
                self.run_command(format_command("sampler.update_slice", v.id, idx, choke=int(ctx.value("voice_sampler_choke_sel"))), ctx=ctx)

    def _handle_sampler_pointer(self, rid: str, btn: str, sx: float, sy: float, ev: Mapping[str, Any], ctx: Any) -> bool:
        if rid.startswith("sampler_pad:"):
            v = self._active_voice()
            if v is None:
                return True
            try:
                idx = int(rid[len("sampler_pad:") :])
            except ValueError:
                return True
            if btn == "right":
                self.run_command(format_command("sampler.remove_slice", v.id, idx), ctx=ctx)
            else:
                self.run_command(format_command("sampler.update_config", v.id, active_slice=idx), ctx=ctx, toast=False)
                self._audition_sampler_slice(v, idx)
            return True

        if rid == "sampler_wave_canvas":
            v = self._active_voice()
            wrect = getattr(self, "_sampler_wave_rect", None)
            if v is None or wrect is None:
                return True
            wx, _wy, ww, _wh = wrect
            _peaks, dur_sec, _lbl = self._sampler_waveform_peaks(v)
            if dur_sec <= 0.0 or ww <= 1.0:
                return True
            loc = ev.get("local")
            local_x = float(loc[0]) if (isinstance(loc, (list, tuple)) and len(loc) >= 1) else (sx - wx)
            frac = max(0.0, min(1.0, local_x / ww))
            click_sec = frac * dur_sec
            mods = ev.get("modifiers") or {}
            alt_or_shift = bool(mods.get("alt") or mods.get("shift"))
            split_mode = bool(getattr(self, "_sampler_split_mode", False))
            clicks = int(ev.get("clicks", 1) or 1)
            cfg = self._sampler_config_for(v, dur_sec=dur_sec)
            slices = cfg.get("slices") or ()
            if btn == "left" and (split_mode or alt_or_shift or clicks >= 2):
                self.run_command(format_command("sampler.add_slice", v.id, round(click_sec, 4)), ctx=ctx)
                return True
            hit_idx = -1
            for i, sl in enumerate(slices):
                if float(sl["start_sec"]) <= click_sec <= float(sl["end_sec"]) + 1e-4:
                    hit_idx = i
                    break
            if hit_idx < 0 and slices:
                # Click landed in an uncovered gap before/after/between slices -> pick nearest slice
                hit_idx = min(
                    range(len(slices)),
                    key=lambda i: min(abs(click_sec - float(slices[i]["start_sec"])), abs(click_sec - float(slices[i]["end_sec"]))),
                )
            if btn == "right":
                if len(slices) <= 1:
                    ctx.toast("Only 1 slice — use Shift+Click or ✂ Split to add a marker first")
                else:
                    self.run_command(format_command("sampler.remove_slice", v.id, hit_idx), ctx=ctx)
            elif hit_idx >= 0:
                self.run_command(format_command("sampler.update_config", v.id, active_slice=hit_idx), ctx=ctx, toast=False)
                self._audition_sampler_slice(v, hit_idx)
            return True

        return False
