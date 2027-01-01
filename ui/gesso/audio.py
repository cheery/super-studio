"""Live audio sync, playback transport, WASM preview, and async render queue mixin."""
from __future__ import annotations

import hashlib

from engine.mixer_dsp import extract_trimmed_faded_clip_segment, has_fx_knob_curves
from engine.runner_mix import _auto_wasm_cache_get, _auto_wasm_cache_put
from engine.wasm_audition import apply_preview_fx_pipeline, build_preview_mixer_channels

from .shared import *  # noqa: F401,F403


def _synthesize_metronome_turnaround_pcm(
    phrase_frames: int,
    count_in_beats: int,
    bpm: float,
    sample_rate: int,
) -> np.ndarray:
    """Render a stereo dry woodblock metronome turnaround buffer (`phrase_frames + count_in_frames`).

    Silent during the phrase (`[0 .. phrase_frames)`), then plays `count_in_beats` crisp sample-accurate
    clicks (`Beat 1` accented `1568 Hz` woodblock, `Beats 2..N` warm `1046.5 Hz` clicks) right before wrap.
    """
    sr = max(8000, int(sample_rate))
    spb = 60.0 / max(30.0, float(bpm))
    n_clicks = max(1, int(count_in_beats))
    ci_frames = max(1, int(round(n_clicks * spb * sr)))
    total_frames = max(1, int(phrase_frames)) + ci_frames
    out = np.zeros((total_frames, 2), dtype=np.float32)

    click_len = max(64, int(round(0.045 * sr)))
    t = np.arange(click_len, dtype=np.float64) / float(sr)
    atk_n = max(1, int(round(0.0012 * sr)))
    atk = np.ones(click_len, dtype=np.float64)
    atk[:atk_n] = np.linspace(0.0, 1.0, atk_n, dtype=np.float64)

    env_hi = atk * np.exp(-t / 0.011)
    env_lo = atk * np.exp(-t / 0.009)
    sig_hi = (
        0.54
        * env_hi
        * (0.68 * np.sin(2.0 * math.pi * 1568.0 * t) + 0.32 * np.sin(2.0 * math.pi * 3136.0 * t))
    ).astype(np.float32)
    sig_lo = (
        0.40
        * env_lo
        * (0.72 * np.sin(2.0 * math.pi * 1046.5 * t) + 0.28 * np.sin(2.0 * math.pi * 2093.0 * t))
    ).astype(np.float32)

    for k in range(n_clicks):
        pos = int(phrase_frames) + int(round(k * spb * sr))
        end = min(total_frames, pos + click_len)
        if end > pos:
            sig = sig_hi if k == 0 else sig_lo
            n_copy = end - pos
            out[pos:end, 0] += sig[:n_copy]
            out[pos:end, 1] += sig[:n_copy]
    return out


from .audio_track import GessoAudioTrackMixin


class GessoAudioMixin(GessoAudioTrackMixin):
    # --- Preview Mixer Channel Routing (`Key: preview`) ---

    def _preview_mixer_channel(self) -> Node | None:
        """Return the active MixBoard channel whose routing key is `preview` (case-insensitive), if any."""
        board = self._active_mix_board()
        if board is None:
            return None
        g = self.controller.graph
        for cid in board.payload.get("channel_ids") or ():
            scid = str(cid)
            if scid not in g:
                continue
            cn = g.get(scid)
            if str(cn.payload.get("channel_key") or "").strip().lower() == "preview":
                return cn
        return None

    def _build_preview_fx_spec(self, *, include_pan_in_sig: bool = False) -> dict[str, Any] | None:
        """Collect the `preview` Mixer channel's FX chain, sends, Master FX, and live controls."""
        cn = self._preview_mixer_channel()
        if cn is None:
            return None
        board = self._active_mix_board()
        board_muted = {str(c).strip() for c in ((board.payload.get("muted_channel_ids") or ()) if board is not None else ()) if str(c).strip()}
        g = self.controller.graph
        fx_modules = [dict(m) for m in self._channel_fx_modules(cn) if bool(m.get("enabled", True))]
        gain_db = float(self._channel_gain_db(cn))
        pan = float(self._channel_pan(cn))
        muted = bool(cn.payload.get("mute", False)) or (cn.id in board_muted)
        soloed = bool(cn.payload.get("solo", False))

        sends_out: list[dict[str, Any]] = []
        sends_sig: list[tuple[Any, ...]] = []
        raw_sends = cn.payload.get("sends")
        if isinstance(raw_sends, list):
            for sd in raw_sends:
                tgt_id = str(sd.get("target_channel_id") or "")
                if not tgt_id or tgt_id not in g:
                    continue
                tgt_cn = g.get(tgt_id)
                lvl_nid = str(sd.get("level_node_id") or "")
                if lvl_nid and lvl_nid in g and g.get(lvl_nid).kind == "decimal":
                    lvl = float(g.get(lvl_nid).as_decimal())
                else:
                    lvl = float(Decimal(str(sd.get("level", "0"))))
                if lvl <= 1e-4:
                    continue
                pre = bool(sd.get("pre_fader", False))
                tgt_mods = [dict(m) for m in self._channel_fx_modules(tgt_cn) if bool(m.get("enabled", True))]
                tgt_db = float(self._channel_gain_db(tgt_cn))
                tgt_pan = float(self._channel_pan(tgt_cn))
                tgt_mute = bool(tgt_cn.payload.get("mute", False)) or (tgt_id in board_muted)
                tgt_solo = bool(tgt_cn.payload.get("solo", False))
                tgt_key = str(tgt_cn.payload.get("channel_key") or tgt_cn.id)
                sends_out.append(
                    {
                        "target_id": tgt_id,
                        "channel_key": tgt_key,
                        "level": lvl,
                        "pre_fader": pre,
                        "modules": tgt_mods,
                        "gain_db": tgt_db,
                        "pan": tgt_pan,
                        "mute": tgt_mute,
                        "solo": tgt_solo,
                    }
                )
                sends_sig.append(
                    (
                        tgt_id,
                        round(lvl, 4),
                        pre,
                        json.dumps(tgt_mods, sort_keys=True),
                        round(tgt_db, 2),
                        round(tgt_pan, 3),
                        tgt_mute,
                    )
                )

        master_modules: list[dict[str, Any]] = []
        master_gain_db = 0.0
        if board is not None:
            master_gain_db = float(self._channel_gain_db(board))
            for mm in self._channel_fx_modules(board):
                mt = str(mm.get("type", "")).lower()
                if bool(mm.get("enabled", True)) and mt in ("eq3", "room", "delay", "drive", "stereo_width", "wasm_fx"):
                    master_modules.append(dict(mm))

        fx_json = json.dumps(fx_modules, sort_keys=True)
        master_json = json.dumps(master_modules, sort_keys=True)
        sig_parts: list[Any] = [cn.id, fx_json, tuple(sends_sig), master_json]
        if sends_out:
            sig_parts.append((round(gain_db, 2), round(pan, 3), muted))
        elif include_pan_in_sig:
            sig_parts.append(round(pan, 3))

        return {
            "channel_id": cn.id,
            "channel_key": "preview",
            "name": _display_name(cn),
            "gain_db": gain_db,
            "pan": pan,
            "mute": muted,
            "solo": soloed,
            "master_gain_db": master_gain_db,
            "fx_modules": fx_modules,
            "sends": sends_out,
            "master_modules": master_modules,
            "fx_count": len(fx_modules),
            "send_count": len(sends_out),
            "master_fx_count": len(master_modules),
            "has_fx": bool(fx_modules or sends_out or master_modules),
            "sig": tuple(sig_parts),
        }

    def _publish_preview_audio(
        self,
        pcm: np.ndarray,
        *,
        fallback_key: str,
        trim_db: float = 0.0,
        start_frame: int | None = None,
        loop_frames: int | None = None,
        apply_loop_taper: bool = False,
        extra_channels: Sequence[dict[str, Any]] | None = None,
    ) -> int:
        """Publish preview PCM through the `preview` Mixer channel (when present) or `fallback_key`.

        Returns the published buffer length in frames.
        """
        arr = ensure_stereo_f32(pcm)
        if abs(trim_db) > 1e-6:
            arr = np.ascontiguousarray(arr * float(10.0 ** (trim_db / 20.0)), dtype=np.float32)

        fx_spec = self._build_preview_fx_spec()
        if fx_spec is not None and arr.shape[0] > 0:
            channels = build_preview_mixer_channels(
                arr,
                self.audio.sample_rate,
                fx_spec,
                loop_frames=loop_frames,
                apply_loop_taper=apply_loop_taper,
                extend_tail=True,
            )
            self.audio.set_master_gain_db(float(fx_spec["master_gain_db"]))
        else:
            if apply_loop_taper and loop_frames is not None and loop_frames > 512:
                out_buf = np.array(arr[: max(len(arr), loop_frames)], dtype=np.float32, copy=True)
                if len(out_buf) >= loop_frames:
                    fade_n = min(384, loop_frames // 8)
                    out_buf[loop_frames - fade_n : loop_frames] *= (0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fade_n, dtype=np.float32))))[:, None]
                    fade_in = min(96, loop_frames // 16)
                    out_buf[:fade_in] *= (0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade_in, dtype=np.float32))))[:, None]
                arr = out_buf
            channels = [{"key": fallback_key, "audio": arr, "gain_db": 0.0}]

        if extra_channels:
            channels.extend(extra_channels)
        self.audio.publish_scene(channels=channels, start_frame=start_frame)
        return int(max(len(c["audio"]) for c in channels))

    # --- Audio Playback & Live Overlay ---

    def _active_wasm_voice(self) -> tuple[Node, WasmCartridge] | None:
        """Return `(voice, cartridge)` if the currently chambered Voice is a valid `wasm_synth` cartridge (`SPEC-031`)."""
        v = self._active_voice()
        if v is None or str(v.payload.get("engine_id", "")) != "wasm_synth":
            return None
        cart = self._active_wasm_cartridge(v)
        if cart is None:
            return None
        return v, cart

    def _render_wasm_preview_pcm(
        self,
        voice: Node,
        cart: WasmCartridge,
        raw_notes: Sequence[Mapping[str, Any]],
        *,
        length_bars: float,
        bpm: float,
        bpb: float,
        sample_rate: int,
        knob_curves: Mapping[str, Any] | None = None,
        knob_curves_sig: tuple[Any, ...] = (),
    ) -> np.ndarray | None:
        """Fast low-latency WASM cartridge preview (`skip_eval=True`) with bounded LRU caching (`SPEC-031`)."""
        eng = self.controller.runner._engines.get("wasm_synth")
        if eng is None or not raw_notes:
            return None
        notes_list = [dict(nt) for nt in raw_notes]
        dp, t_sig = self._prepare_wasm_preview_params(voice, knob_curves)
        cache_key = (
            voice.id,
            voice.content_hash,
            cart.wasm_sha256,
            t_sig,
            json.dumps(notes_list, sort_keys=True, default=str),
            round(float(length_bars), 4),
            round(float(bpm), 4),
            round(float(bpb), 4),
            int(sample_rate),
            knob_curves_sig,
        )
        cached = self._wasm_preview_cache.get(cache_key)
        if cached is not None:
            return cached
        # BUG-069: Trim trailing silence on sparse slow-BPM WASM previews & zero-pad in NumPy.
        full_bars, eff_bars = float(length_bars), float(length_bars)
        sec_per_beat = 60.0 / max(30.0, float(bpm))
        if not knob_curves:
            last_end_beat = max((float(Decimal(str(nt.get("start_beat", 0)))) + float(Decimal(str(nt.get("dur_beats", 0.5)))) for nt in notes_list), default=0.0)
            tail_beats = max(2.0, float(getattr(cart, "default_tail_sec", 2.0)) / sec_per_beat + 0.5)
            trimmed_bars = max(1.0, (last_end_beat + tail_beats) / max(0.25, float(bpb)))
            if trimmed_bars + 0.5 < full_bars:
                eff_bars = trimmed_bars
        req = RenderRequest(
            phrase_notes=notes_list,
            length_bars=eff_bars,
            beats_per_bar=float(bpb),
            bpm=float(bpm),
            key=self._get_key(),
            voice_name=_display_name(voice),
            voice_role=str(voice.payload.get("role", "instrument")),
            caption="",
            model_ref=cart.id,
            seed=int(self.seed_value),
            sample_rate=int(sample_rate),
            params=dp,
        )
        try:
            res = eng.render(req)
            pcm = ensure_stereo_f32(res.audio)
        except Exception:
            return None
        if eff_bars < full_bars:
            target_frames = max(len(pcm), int(round(full_bars * float(bpb) * sec_per_beat * int(sample_rate))))
            if len(pcm) < target_frames:
                padded = np.zeros((target_frames, 2), dtype=np.float32)
                padded[: len(pcm)] = pcm
                pcm = padded
        if len(self._wasm_preview_cache) >= 16:
            self._wasm_preview_cache.pop(next(iter(self._wasm_preview_cache)))
        self._wasm_preview_cache[cache_key] = pcm
        return pcm

    def _audition_wasm_cartridge(self, voice: Node | None = None) -> bool:
        """Render & play a short deterministic test motif directly through the active WASM cartridge (`SPEC-031`)."""
        self._commit_pending_wasm_knobs(voice.id if voice is not None else None)
        v = voice if voice is not None else self._active_voice()
        if v is not None and v.id in self.controller.graph:
            v = self.controller.graph.get(v.id)
        if v is None or str(v.payload.get("engine_id", "")) != "wasm_synth":
            return False
        cart = self._active_wasm_cartridge(v)
        if cart is None or self.audio is None:
            return False
        if cart.drum_map:
            pitches = sorted(int(k) for k in cart.drum_map.keys())
            kick = 36 if 36 in cart.drum_map else pitches[0]
            snare = 38 if 38 in cart.drum_map else (pitches[1] if len(pitches) > 1 else kick)
            hat = 42 if 42 in cart.drum_map else (pitches[2] if len(pitches) > 2 else kick)
            crash = 49 if 49 in cart.drum_map else (pitches[-1] if pitches else kick)
            motif = [
                {"start_beat": 0.0, "dur_beats": 0.5, "pitch": kick, "velocity": 118},
                {"start_beat": 0.0, "dur_beats": 0.25, "pitch": hat, "velocity": 86},
                {"start_beat": 0.5, "dur_beats": 0.25, "pitch": hat, "velocity": 76},
                {"start_beat": 1.0, "dur_beats": 0.5, "pitch": snare, "velocity": 115},
                {"start_beat": 1.0, "dur_beats": 0.25, "pitch": hat, "velocity": 84},
                {"start_beat": 1.5, "dur_beats": 0.25, "pitch": hat, "velocity": 78},
                {"start_beat": 2.0, "dur_beats": 0.5, "pitch": kick, "velocity": 116},
                {"start_beat": 2.5, "dur_beats": 0.5, "pitch": kick, "velocity": 100},
                {"start_beat": 3.0, "dur_beats": 0.75, "pitch": snare, "velocity": 118},
                {"start_beat": 3.0, "dur_beats": 1.0, "pitch": crash, "velocity": 110},
            ]
            aud_bpm = 116.0
        elif "membrane" in cart.id.lower() or "bass" in cart.id.lower() or "timpani" in _display_name(v).lower():
            motif = [
                {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 48, "velocity": 112},
                {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 43, "velocity": 104},
                {"start_beat": 2.0, "dur_beats": 1.0, "pitch": 48, "velocity": 116},
                {"start_beat": 3.0, "dur_beats": 1.0, "pitch": 55, "velocity": 120},
            ]
            aud_bpm = 112.0
        else:
            motif = [
                {"start_beat": 0.0, "dur_beats": 0.9, "pitch": 60, "velocity": 100},
                {"start_beat": 1.0, "dur_beats": 0.9, "pitch": 64, "velocity": 104},
                {"start_beat": 2.0, "dur_beats": 0.9, "pitch": 67, "velocity": 108},
                {"start_beat": 3.0, "dur_beats": 1.0, "pitch": 72, "velocity": 112},
            ]
            aud_bpm = 124.0
        pcm = self._render_wasm_preview_pcm(
            v, cart, motif, length_bars=1.0, bpm=aud_bpm, bpb=4.0, sample_rate=self.audio.sample_rate
        )
        if pcm is None or len(pcm) == 0:
            return False
        self._warm_track_sig = None
        self._warm_score_sig = None
        self._warm_melody_sig = None
        pub_len = self._publish_preview_audio(pcm, fallback_key="wasm_audition", trim_db=-6.0, start_frame=0)
        self.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
        self.audio.set_loop(0, max(1, pub_len))
        self.audio.advancing = True
        self.audio.seek(0)
        self.audio.playing = True
        self.play_mode = "realization"
        self.is_playing = True
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())
        return True

    def _stage_wasm_slider_change(self, voice_id: str, kw_key: str, val: float, *, ctx: Any | None = None) -> None:
        """Coalesce 60 Hz WASM slider motion in memory (`< 0.01 ms/pixel`, `BUG-042`) and commit atomically on debounce."""
        if self._meter_thread is None:
            self.run_command(format_command("voice.update", voice_id, **{kw_key: val}), ctx=ctx, toast=False)
            return
        with self.controller._lock:
            self._wasm_pending_kwargs.setdefault(voice_id, {})[kw_key] = val
            self._wasm_live_dirty_voice_id = voice_id
            self._wasm_live_dirty_at = time.monotonic()

    def _commit_pending_wasm_knobs(self, voice_id: str | None = None) -> list[str]:
        """Atomically persist any staged WASM slider edits as 1 clean Undo step (`BUG-042`)."""
        with self.controller._lock:
            if voice_id is not None:
                kw = self._wasm_pending_kwargs.pop(voice_id, None)
                items = [(voice_id, kw)] if kw else []
            else:
                items = list(self._wasm_pending_kwargs.items())
                self._wasm_pending_kwargs.clear()
        committed: list[str] = []
        for vid, kw in items:
            if not kw or vid not in self.controller.graph:
                continue
            res = self.run_command(format_command("voice.update", vid, **kw), toast=False)
            if res.ok:
                committed.append(vid)
        return committed

    def _schedule_wasm_live_recompute(self, voice_id: str) -> None:
        """Schedule a 180 ms debounced live WASM preview & auto-recompute update (`SPEC-031`/`BUG-041`)."""
        g = self.controller.graph
        if voice_id not in g:
            return
        vn = g.get(voice_id)
        if vn.kind != "voice" or str(vn.payload.get("engine_id", "")) != "wasm_synth":
            return
        self._wasm_live_dirty_voice_id = voice_id
        self._wasm_live_dirty_at = time.monotonic()

    def flush_wasm_live_recompute(self, *, force: bool = False) -> list[str]:
        """Commit staged WASM sliders, enqueue stale `wasm_synth` takes after debounce, and sync live melody (`SPEC-031`/`BUG-041`/`BUG-042`)."""
        vid = self._wasm_live_dirty_voice_id
        if not vid:
            return []
        if not force and (time.monotonic() - self._wasm_live_dirty_at) < self._wasm_live_debounce_sec:
            return []
        self._wasm_live_dirty_voice_id = None
        # Commit any 60 Hz staged knob drag values into 1 clean atomic `voice.update` before recompute!
        self._commit_pending_wasm_knobs(vid)
        # Clear any re-scheduled dirty flag set by `_commit_pending_wasm_knobs`'s `run_command`
        if self._wasm_live_dirty_voice_id == vid and vid not in self._wasm_pending_kwargs:
            self._wasm_live_dirty_voice_id = None
        targets: list[str] = []
        if self.wasm_live_auto_recompute:
            with self.controller._lock:
                g = self.controller.graph
                if vid in g:
                    vn = g.get(vid)
                    if vn.kind == "voice" and str(vn.payload.get("engine_id", "")) == "wasm_synth":
                        in_use = self.controller.runner.compute_in_use_ids(g)
                        sel_rid = self.selected_realization_id
                        for nid in g.downstream(vid, recursive=False):
                            if nid not in g:
                                continue
                            dn = g.get(nid)
                            if dn.kind != "realization" or not dn.is_derived:
                                continue
                            d_cmd = str(getattr(dn.origin, "command", ""))
                            if not d_cmd.startswith("audio.render.") or d_cmd == "audio.render.guide_synth":
                                continue
                            if not g.is_stale(nid):
                                continue
                            if nid in in_use or bool(g.owner_ids(nid)) or nid == sel_rid:
                                targets.append(nid)
        if targets:
            self._hook_enqueue_nodes(targets)
        # Also apply any debounced live WASM melody preview hot-swap smoothly off the UI thread (`BUG-041`)
        if self.is_playing and self.play_mode == "melody" and self._meter_thread is not None:
            with self.controller._lock:
                self._sync_live_audio_if_needed(verb="voice.update", from_worker=True)
        return targets

    def _stage_fx_slider_change(
        self,
        fx_id: str,
        mod_idx: int,
        param_key: str,
        val: float,
        *,
        ctx: Any | None = None,
    ) -> None:
        """Coalesce 60 Hz Mixer FX slider drags in memory (`BUG-044`) and commit atomically on 180 ms debounce."""
        if self._meter_thread is None:
            self.run_command(
                format_command("fx.set_param", fx_id, idx=mod_idx, key=param_key, value=val),
                ctx=ctx,
                toast=False,
            )
            return
        with self.controller._lock:
            self._fx_pending_edits[(fx_id, int(mod_idx), str(param_key))] = float(val)
            self._fx_dirty_at = time.monotonic()

    def flush_fx_slider_edits(self, *, force: bool = False) -> int:
        """Commit staged Mixer FX slider values after drag release/debounce and smoothly hot-swap live Mix audio."""
        if not self._fx_pending_edits:
            return 0
        if not force:
            if self._mixer_drag is not None and self._mixer_drag.get("kind") == "fx_bar":
                return 0
            if (time.monotonic() - self._fx_dirty_at) < 0.18:
                return 0
        with self.controller._lock:
            items = list(self._fx_pending_edits.items())
            self._fx_pending_edits.clear()
        applied = 0
        for (fid, mi, pkey), val in items:
            if fid not in self.controller.graph:
                continue
            res = self.run_command(
                format_command("fx.set_param", fid, idx=mi, key=pkey, value=val),
                toast=False,
                from_worker=True,
            )
            if res.ok:
                applied += 1
        if applied and self._meter_thread is not None:
            with self.controller._lock:
                self.notebook.push_update()
        return applied

    def _active_melody_live_sig(self) -> tuple[Any, ...] | None:
        phrase = self._active_phrase()
        if phrase is None:
            return None
        bpm_r = round(float(self._get_bpm()), 4)
        pv_spec = self._build_preview_fx_spec()
        pv_sig = pv_spec["sig"] if pv_spec is not None else ()
        t_tbl = self._active_tuning_table()
        t_sig = t_tbl.signature() if t_tbl is not None else ()
        rec_ci_beats = (
            max(0, int(getattr(self, "_midi_rec_count_in_beats", 4)))
            if (self._midi_session is not None and self._midi_session.phrase_id == phrase.id)
            else 0
        )
        sv_pair = self._active_sampler_voice()
        if sv_pair is not None:
            return (phrase.id, phrase.content_hash, bpm_r, "sampler", sv_pair[0].id, sv_pair[0].content_hash, str(sv_pair[1]), pv_sig, rec_ci_beats)
        wv_pair = self._active_wasm_voice()
        if wv_pair is not None:
            wv, cart = wv_pair
            _pkc, _pcids, p_ksig = self.controller.runner.collect_phrase_knob_curves(self.controller.graph, phrase, lead_in_beats=self._phrase_lead_beats(phrase))
            return (phrase.id, phrase.content_hash, bpm_r, "wasm", wv.id, wv.content_hash, cart.wasm_sha256, t_sig, pv_sig, p_ksig, rec_ci_beats, int(self.seed_value))
        return (phrase.id, phrase.content_hash, bpm_r, "guide", t_sig, pv_sig, rec_ci_beats)

    def _active_track_live_sig(self) -> tuple[Any, ...] | None:
        track = self._playback_track()
        if track is None:
            return None
        g = self.controller.graph
        bpm = round(float(self._get_bpm()), 4)
        draft_plan = self._active_score_draft_plan(track)
        excl_tids = draft_plan["exclude_track_ids"] if draft_plan is not None else None
        clip_shas: list[tuple[Any, ...]] = []
        curve_hashes: list[tuple[Any, ...]] = []
        try:
            flat_clips, flat_autos = self.controller.runner.flatten_track(
                g, track.id, lane_overrides=self._tr_derived_lane_ms, exclude_track_ids=excl_tids
            )
            for fcl in flat_clips:
                if fcl.get("clip_kind") == "draft_phrase":
                    pid_d = str(fcl.get("phrase_id") or "")
                    vid_d = str(fcl.get("voice_id") or "")
                    ph_d = g.get(pid_d).content_hash if (pid_d in g and g.get(pid_d).kind == "phrase") else ""
                    vh_d = g.get(vid_d).content_hash if (vid_d in g and g.get(vid_d).kind == "voice") else ""
                    clip_shas.append(("draft", pid_d, ph_d, vid_d, vh_d, round(float(fcl.get("start_beat", 0.0)), 4), str(fcl.get("channel") or "")))
                else:
                    src_id = str(fcl.get("realization_id") or "")
                    sha = str(g.get(src_id).payload.get("audio_sha256", "")) if (src_id in g and g.get(src_id).kind == "realization") else ""
                    clip_shas.append((
                        src_id, sha, round(float(fcl.get("start_beat", 0.0)), 4), str(fcl.get("channel") or ""),
                        round(float(fcl.get("gain_db", 0.0)), 3), round(float(fcl.get("trim_start_sec", 0.0) or 0.0), 4),
                        fcl.get("trim_end_sec"), fcl.get("fade_in_sec"), fcl.get("fade_out_sec"),
                    ))
            for fau in flat_autos:
                curve_hashes.append((
                    str(fau.get("channel") or ""),
                    str(fau.get("param") or ""),
                    round(float(fau.get("start_beat", 0.0)), 4),
                    round(float(fau.get("duration_beats", 4.0)), 4),
                    json.dumps(fau.get("points") or [], sort_keys=True),
                ))
        except Exception:
            for cl in track.payload.get("clips") or ():
                src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                sha = str(g.get(src_id).payload.get("audio_sha256", "")) if (src_id in g and g.get(src_id).kind == "realization") else ""
                clip_shas.append((src_id, sha))
            for au in track.payload.get("automations") or ():
                cnid = str(au.get("curve_node_id") or "")
                ch = g.get(cnid).content_hash if (cnid in g and g.get(cnid).kind == "curve") else ""
                curve_hashes.append((cnid, ch))
        board = self._active_mix_board()
        board_sig: tuple[Any, ...] = ()
        if board is not None:
            ch_sigs: list[tuple[Any, ...]] = []
            for cid in board.payload.get("channel_ids") or ():
                scid = str(cid)
                if scid not in g:
                    continue
                cn = g.get(scid)
                ck = str(cn.payload.get("channel_key") or cn.id)
                fx_id = str(cn.payload.get("fx_chain_node_id") or "")
                fx_h = g.get(fx_id).content_hash if (fx_id and fx_id in g) else json.dumps(cn.payload.get("fx") or [], sort_keys=True)
                sends_sig: list[tuple[Any, ...]] = []
                for sd in cn.payload.get("sends") or ():
                    tgt = str(sd.get("target_channel_id") or "")
                    pre = bool(sd.get("pre_fader", False))
                    lvl_id = str(sd.get("level_node_id") or "")
                    lvl = round(float(g.get(lvl_id).as_decimal()), 4) if (lvl_id in g and g.get(lvl_id).kind == "decimal") else round(float(Decimal(str(sd.get("level", "0")))), 4)
                    sends_sig.append((tgt, pre, lvl))
                ch_sigs.append((scid, ck, fx_h, tuple(sends_sig)))
            m_fx_id = str(board.payload.get("fx_chain_node_id") or "")
            m_fx_h = g.get(m_fx_id).content_hash if (m_fx_id and m_fx_id in g) else ""
            board_sig = (board.id, m_fx_h, tuple(ch_sigs))
        draft_sig: tuple[Any, ...] = (
            (draft_plan["score_id"], draft_plan["mode"], draft_plan["anchor_beats"], self._active_score_live_sig())
            if draft_plan is not None
            else ()
        )
        ph_plan = self._active_phrase_draft_plan(track)
        ph_sig: tuple[Any, ...] = (
            (tuple(sorted(ph_plan["exclude_realization_ids"])), tuple(g.get(p).content_hash for p in sorted(ph_plan["phrase_ids"]) if p in g))
            if ph_plan is not None
            else ()
        )
        return (track.id, track.content_hash, bpm, tuple(clip_shas), tuple(curve_hashes), board_sig, draft_sig, ph_sig, self._chord_audition_live_sig(track))

    def _push_mixer_controls_to_live_audio(self) -> None:
        """Push current board master + per-channel gain/pan/mute/solo straight to C control block (`< 1 ms`)."""
        if self.audio is None:
            return
        board = self._active_mix_board()
        if board is None:
            return
        g = self.controller.graph
        self.audio.set_master_gain_db(self._channel_gain_db(board))
        board_muted = {str(c).strip() for c in (board.payload.get("muted_channel_ids") or ()) if str(c).strip()}
        for cid in board.payload.get("channel_ids") or ():
            scid = str(cid)
            if scid not in g:
                continue
            cn = g.get(scid)
            ck = str(cn.payload.get("channel_key") or cn.id)
            self.audio.set_channel_gain_db(ck, self._channel_gain_db(cn))
            self.audio.set_channel_pan(ck, self._channel_pan(cn))
            self.audio.set_channel_mute(ck, bool(cn.payload.get("mute", False)) or (scid in board_muted))
            self.audio.set_channel_solo(ck, bool(cn.payload.get("solo", False)))

    def _patch_live_transport_overlay(self, *, from_worker: bool = False) -> None:
        ov = self._build_transport_overlay()
        if from_worker:
            self.notebook.push_overlay("live_transport", ov.commands)
        elif hasattr(self.notebook, "ctx"):
            self.notebook.ctx.patch_overlay("live_transport", ov)

    def _sync_live_audio_if_needed(self, *, verb: str = "", from_worker: bool = False) -> None:
        """Keep `LiveAudioEngine` locked to the on-screen phrase/track/take during live preview (`BUG-035`/`BUG-036`/`BUG-045`).

        Heavy audio/FX rebuilds (`track`, `score`, WASM `melody`) are deferred off the UI thread during
        interactive drags or live desktop playback so dragging clips/notes/FX stays `< 16 ms` (`BUG-045`).
        """
        if not self.is_playing or self.audio is None:
            return
        active_drag = bool(self._tr_drag or self._mixer_drag or self._pr_drag or self._score_drag)
        if self.play_mode == "melody":
            sig = self._active_melody_live_sig()
            if sig is not None and sig != self._live_melody_sig:
                if not from_worker and (active_drag or (self._meter_thread is not None and (self._active_wasm_voice() is not None or self._preview_mixer_channel() is not None))):
                    self._live_audio_sync_dirty = True
                    self._live_audio_sync_at = time.monotonic()
                    return
                same_phrase = self._live_melody_sig is not None and self._live_melody_sig[0] == sig[0]
                self._sync_audio_for_melody(preserve_position=same_phrase)
                self._patch_live_transport_overlay(from_worker=from_worker)
            elif verb in ("history.undo", "history.redo", "node.set", "external.reload"):
                self._push_mixer_controls_to_live_audio()
        elif self.play_mode == "track":
            tsig = self._active_track_live_sig()
            if tsig is not None and tsig != self._live_track_sig:
                if not from_worker and (active_drag or self._meter_thread is not None):
                    self._live_audio_sync_dirty = True
                    self._live_audio_sync_at = time.monotonic()
                    return
                same_track = self._live_track_sig is not None and self._live_track_sig[0] == tsig[0]
                self._sync_audio_for_track(preserve_position=same_track)
                self._patch_live_transport_overlay(from_worker=from_worker)
            elif verb in ("history.undo", "history.redo", "node.set", "external.reload"):
                self._push_mixer_controls_to_live_audio()
        elif self.play_mode == "score":
            ssig = self._active_score_live_sig()
            if ssig is not None and ssig != self._live_score_sig:
                if not from_worker and (active_drag or self._meter_thread is not None):
                    self._live_audio_sync_dirty = True
                    self._live_audio_sync_at = time.monotonic()
                    return
                same_score = self._live_score_sig is not None and self._live_score_sig[0] == ssig[0]
                self._sync_audio_for_score(preserve_position=same_score)
                self._patch_live_transport_overlay(from_worker=from_worker)
        elif self.play_mode == "realization":
            if self.selected_realization_id and self.selected_realization_id in self.controller.graph:
                rn = self.controller.graph.get(self.selected_realization_id)
                sha = str(rn.payload.get("audio_sha256", ""))
                pv_spec = self._build_preview_fx_spec()
                pv_sig = pv_spec["sig"] if pv_spec is not None else ()
                rsig = (rn.id, sha, pv_sig)
                if sha and rsig != self._live_realization_sig and self.controller.blob_store.has(sha):
                    pcm, _sr = read_audio_file(self.controller.blob_store.path_for(sha))
                    pub_len = self._publish_preview_audio(pcm, fallback_key="take", start_frame=0)
                    self.audio.set_loop(0, max(1, pub_len))
                    self.audio.seek(0)
                    self._live_realization_sig = rsig
                    self._patch_live_transport_overlay(from_worker=from_worker)
                elif verb in ("history.undo", "history.redo", "node.set", "external.reload"):
                    self._push_mixer_controls_to_live_audio()

    def flush_live_audio_sync(self, *, force: bool = False) -> bool:
        """Execute any deferred live Track/Score/WASM audio rebuild off the UI thread once drag settles (`BUG-045`)."""
        if not self._live_audio_sync_dirty or not self.is_playing or self.audio is None:
            return False
        if getattr(self, "_lab_chd_hearing", False) or getattr(self, "_take_ed_playing_sel", False):
            return False
        if self._live_audio_sync_in_flight:
            return False
        if not force:
            if self._tr_drag is not None or self._mixer_drag is not None or self._pr_drag is not None or self._score_drag is not None:
                return False
            debounce_s = 0.18 if self.phrase_view_mode == "steps" else 0.06
            if (time.monotonic() - self._live_audio_sync_at) < debounce_s:
                return False
        self._live_audio_sync_dirty = False
        if force or self._meter_thread is None:
            self._sync_live_audio_if_needed(from_worker=True)
            return True

        self._live_audio_sync_in_flight = True

        def _worker() -> None:
            try:
                self._sync_live_audio_if_needed(from_worker=True)
            except Exception:
                pass
            finally:
                self._live_audio_sync_in_flight = False

        threading.Thread(target=_worker, name="super-studio-live-sync", daemon=True).start()
        return True

    def _sync_audio_for_melody(
        self,
        *,
        preserve_position: bool = False,
        start_frame_override: int | None = None,
    ) -> None:
        if self.audio is None:
            return
        phrase = self._active_phrase()
        if phrase is None:
            return
        built_msig = self._active_melody_live_sig()
        from core.step_seq import merge_knob_curves

        self.audio.set_tuning(self._active_tuning_table())

        bpm = float(self._get_bpm())
        length_bars = float(phrase.payload.get("length_bars", 4.0))
        bpb = self._phrase_bpb(phrase)
        lead_b = self._phrase_lead_beats(phrase)
        tail_b = self._phrase_tail_beats(phrase)
        raw_notes, plock_curves_live = self._eval_melody_elektron(phrase, lead_b)
        span_beats = lead_b + length_bars * bpb + tail_b
        span_bars = span_beats / max(0.25, bpb)
        if lead_b > 1e-6:
            shifted_notes = [{**nt, "start_beat": round(max(0.0, float(nt.get("start_beat", 0.0)) + lead_b), 4)} for nt in raw_notes]
        else:
            shifted_notes = raw_notes
        phrase_sec = span_beats * 60.0 / max(30.0, bpm)
        phrase_frames = max(1, int(round(phrase_sec * self.audio.sample_rate)))
        rec_ci_beats = max(0, int(getattr(self, "_midi_rec_count_in_beats", 4))) if (self._midi_session is not None and self._midi_session.phrase_id == phrase.id) else 0
        metro_extra: list[dict[str, Any]] = []
        if rec_ci_beats > 0:
            self._midi_rec_phrase_beats = float(span_beats)
            metro_pcm = _synthesize_metronome_turnaround_pcm(phrase_frames, rec_ci_beats, bpm, self.audio.sample_rate)
            loop_frames = len(metro_pcm)
            metro_extra = [{"key": "midi_metronome", "audio": metro_pcm, "gain_db": 0.0, "pan": 0.0}]
        else:
            loop_frames = phrase_frames
        loop_sec = phrase_sec

        target_frame = 0
        need_seek = not preserve_position
        if start_frame_override is not None:
            target_frame = max(0, min(loop_frames - 1, int(start_frame_override)))
            need_seek = True
        elif preserve_position:
            cur_pos = max(0, int(self.audio.position))
            # Scale frame proportionally when BPM changes so the playhead stays on the exact musical beat
            if self._live_melody_sig is not None and self._live_melody_sig[0] == phrase.id:
                old_bpm = float(self._live_melody_sig[2])
                if old_bpm > 0.0 and abs(old_bpm - bpm) > 1e-4:
                    cur_pos = int(round(cur_pos * (old_bpm / max(30.0, bpm))))
                    need_seek = True
            if cur_pos >= loop_frames:
                cur_pos = cur_pos % loop_frames
                need_seek = True
            target_frame = cur_pos

        pv_spec = self._build_preview_fx_spec()
        pv_sig = pv_spec["sig"] if pv_spec is not None else ()

        if self._sync_melody_for_sampler(phrase, shifted_notes, span_bars=span_bars, bpm=bpm, bpb=bpb, phrase_frames=phrase_frames, loop_frames=loop_frames, target_frame=target_frame, need_seek=need_seek, pv_sig=pv_sig, rec_ci_beats=rec_ci_beats, metro_extra=metro_extra):
            return
        # If the chambered Voice is a Gestate WASM cartridge (`SPEC-031`), render live straight through
        # that cartridge (~40-200 ms, cached) so Piano Roll & Step Sequencer play the real instrument!
        wv_pair = self._active_wasm_voice()
        if wv_pair is not None and shifted_notes:
            wv, cart = wv_pair
            p_kc, _pcids, p_ksig = self.controller.runner.collect_phrase_knob_curves(self.controller.graph, phrase, lead_in_beats=lead_b)
            eff_kc = merge_knob_curves(p_kc, plock_curves_live) if plock_curves_live else p_kc
            eff_ksig = (p_ksig, json.dumps(plock_curves_live, sort_keys=True)) if plock_curves_live else p_ksig
            pcm = self._render_wasm_preview_pcm(
                wv,
                cart,
                shifted_notes,
                length_bars=span_bars,
                bpm=bpm,
                bpb=bpb,
                sample_rate=self.audio.sample_rate,
                knob_curves=eff_kc or None,
                knob_curves_sig=eff_ksig,
            )
            if pcm is not None and len(pcm) > 0:
                if rec_ci_beats > 0 and len(pcm) > phrase_frames:
                    pcm = pcm[:phrase_frames].copy()
                self._publish_preview_audio(
                    pcm,
                    fallback_key="melody_wasm",
                    trim_db=-6.0,
                    start_frame=target_frame if need_seek else None,
                    loop_frames=phrase_frames,
                    apply_loop_taper=True,
                    extra_channels=metro_extra or None,
                )
                self.audio.set_loop(0, loop_frames)
                if need_seek:
                    self.audio.seek(target_frame)
                self._live_melody_sig = built_msig
                self._warm_melody_sig = built_msig if rec_ci_beats == 0 else None
                if self._active_melody_live_sig() != built_msig:
                    self._live_audio_sync_dirty, self._live_audio_sync_at = True, 0.0
                return

        # If any note wears composable Note Shells OR a `preview` Mixer channel exists,
        # render via instant (<15 ms) shell-aware guide synth so Piano Roll Space playback routes
        # through exact Note Shells AND the `preview` Mixer channel's FX pipeline!
        if shifted_notes and (any(nt.get("shells") for nt in shifted_notes) or pv_spec is not None):
            g_notes, core_dur = phrase_notes_to_guide_notes(
                shifted_notes, bpm=bpm, length_bars=span_bars, beats_per_bar=bpb
            )
            dur = max(loop_sec, core_dur)
            pcm = render_notes_to_guide(
                g_notes, dur, sample_rate=self.audio.sample_rate, sec_per_beat=60.0 / max(30.0, bpm), tuning=self._active_tuning_table()
            )
            if rec_ci_beats > 0 and len(pcm) > phrase_frames:
                pcm = pcm[:phrase_frames].copy()
            self._publish_preview_audio(
                pcm,
                fallback_key="melody_shells",
                start_frame=target_frame if need_seek else None,
                loop_frames=phrase_frames,
                apply_loop_taper=(pv_spec is not None and pv_spec["has_fx"]) or (rec_ci_beats > 0),
                extra_channels=metro_extra or None,
            )
            self.audio.set_loop(0, loop_frames)
            if need_seek:
                self.audio.seek(target_frame)
            self._live_melody_sig = built_msig
            self._warm_melody_sig = built_msig if rec_ci_beats == 0 else None
            if self._active_melody_live_sig() != built_msig:
                self._live_audio_sync_dirty, self._live_audio_sync_at = True, 0.0
            return
        norm_notes = [
            {
                "start_beat": float(nt.get("start_beat", 0.0)),
                "duration_beats": _note_dur(nt),
                "pitch": float(nt.get("pitch", 60)),
                "velocity": float(nt.get("velocity", 96)) / 127.0,
            }
            for nt in shifted_notes
        ]
        self.audio.publish_scene(
            channels=metro_extra,
            notes=norm_notes,
            bpm=bpm,
            start_frame=target_frame if need_seek else None,
        )
        self.audio.set_loop(0, loop_frames)
        if need_seek:
            self.audio.seek(target_frame)
        self._live_melody_sig = built_msig
        self._warm_melody_sig = built_msig if rec_ci_beats == 0 else None
        if self._active_melody_live_sig() != built_msig:
            self._live_audio_sync_dirty, self._live_audio_sync_at = True, 0.0

    def _hydrate_voice_designer_from_voice(self, voice: Node | None) -> None:
        lib = list_voice_library()
        if lib:
            if not self._vd_source_a:
                self._vd_source_a = lib[0][0]
            if not self._vd_source_b:
                self._vd_source_b = lib[min(1, len(lib) - 1)][0]
        if voice is None:
            return
        dp = dict(voice.payload.get("default_params") or {})
        vd = dp.get("voice_design")
        if isinstance(vd, Mapping):
            self._vd_mode = str(vd.get("mode", self._vd_mode))
            if vd.get("source_a"):
                self._vd_source_a = str(vd["source_a"])
            if vd.get("source_b"):
                self._vd_source_b = str(vd["source_b"])
            self._vd_morph = float(vd.get("morph", self._vd_morph))
            self._vd_formant = float(vd.get("formant_shift", self._vd_formant))
            self._vd_pitch = float(vd.get("pitch_bias", self._vd_pitch))
            self._vd_breath = float(vd.get("breathiness", self._vd_breath))
            self._vd_grit = float(vd.get("grit", self._vd_grit))
            self._vd_bright = float(vd.get("brightness", self._vd_bright))
            self._vd_nasal = float(vd.get("nasality", self._vd_nasal))
            self._vd_warmth = float(vd.get("warmth", self._vd_warmth))
            self._vd_vib = float(vd.get("vibrato_depth", self._vd_vib))

    def toggle_playback(self, *, mode: str = "melody", force_stop_any: bool = False) -> None:
        if self._play_loading:
            self.run_command("transport.stop", toast=False)
            return
        if self.is_playing:
            if force_stop_any or self.play_mode == mode:
                self.run_command("transport.stop", toast=False)
            else:
                # Clicking a mode-specific Play button (`▶ Track`, `▶ Score`) while a different mode
                # is playing switches straight into that mode instead of eating the click (`BUG-043`)!
                self.run_command(format_command("transport.play", mode), toast=False)
        else:
            self.run_command(format_command("transport.play", mode), toast=False)

    def stop_playback(self) -> None:
        self._play_req_seq += 1
        self._play_loading = False
        was_track = self.play_mode == "track" and self._live_track_sig is not None
        was_score = self.play_mode == "score" and self._live_score_sig is not None
        was_melody = self.play_mode == "melody" and self._live_melody_sig is not None and getattr(self, "_warm_melody_sig", None) is not None
        self.is_playing = False
        self._live_melody_sig = None
        self._live_track_sig = None
        self._live_score_sig = None
        self._live_realization_sig = None
        if self.audio is not None:
            self.audio.advancing = False
            self.audio.seek(0)
            if was_track or was_score or was_melody:
                self.audio.set_transport_gates(mix_enabled=False, notes_enabled=False)
            else:
                self._warm_track_sig = None
                self._warm_score_sig = None
                self._warm_melody_sig = None
                self.audio.publish_scene(channels=[], notes=[], start_frame=0)
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_transport", [])
        self.notebook.ctx.patch_overlay("live_end_cue", [], z_layer=6)

    def step_playback_headless(self, frames: int = 12000) -> dict[str, Any]:
        """Advance `LiveAudioEngine` deterministically in headless tests and return meter snapshot."""
        if self.audio is None:
            return {"position_sec": 0.0, "master_peak": 0.0}
        _ = self.audio.fill(frames)
        return self.audio.poll_meters()

    def _render_pill_rect(self, vw: float) -> tuple[float, float, float, float]:
        """Dedicated non-overlapping secondary-bar rect `(x, y, w, h)` for the animated `live_render` pill (`BUG-071`)."""
        if self.zen_mode:
            right_lim, y0, h0, max_w = vw - 128.0, 53.0, 24.0, 220.0
        elif self.view_mode == "canvas":
            right_lim, y0, h0, max_w = vw - 18.0, 56.0, 28.0, 220.0
        elif self.view_mode == "lab":
            right_lim, y0, h0, max_w = vw - 116.0, 56.0, 28.0, 210.0
        else:
            right_lim, y0, h0, max_w = vw - 88.0, 53.0, 24.0, 220.0
        pill_w = min(max_w, max(160.0, right_lim - 890.0))
        return (max(890.0, right_lim - pill_w), y0, pill_w, h0)

    def _build_render_overlay(self, now: float | None = None) -> Any:
        """Animated live progress bar & elapsed timer shown while an async render is running."""
        ov = self.gesso.ScreenCanvas()
        if not self.render_busy:
            return ov
        C = self.gesso.Color
        t = time.monotonic() if now is None else float(now)
        elapsed = max(0.0, t - self._render_started_at)
        phase = (elapsed * 0.55) % 1.0
        vw, _vh = self._logical_viewport()

        # 1. Dedicated non-overlapping animated rendering pill in the secondary bar (`BUG-071`, `z_layer=5`)
        pill_x, pill_y, pill_w, pill_h = self._render_pill_rect(vw)
        ov.rounded_rect(
            pill_x, pill_y, pill_w, pill_h, corner_radius=6.0,
            fill=C.from_hex(0x1E1535), border_width=1.2, border_color=C.from_hex(0xA855F7),
        )
        # Animated sweeping progress bar inside bottom of pill
        bar_w = max(24.0, (pill_w - 12.0) * 0.34)
        bar_x = pill_x + 6.0 + (pill_w - 12.0 - bar_w) * (0.5 - 0.5 * math.cos(phase * 2.0 * math.pi))
        bar_h = 2.5 if pill_h <= 24.5 else 3.0
        ov.rounded_rect(
            bar_x, pill_y + pill_h - bar_h - 2.5, bar_w, bar_h, corner_radius=2.0,
            fill=C.from_hex(0x38BDF8),
        )
        raw_desc = str(self._render_job_desc or "")
        tag_lbl, desc = (raw_desc.split(":", 1) if raw_desc.startswith(("BOUNCE:", "EXPORT:")) else ("RENDER", raw_desc))
        with self._q_lock:
            q_rem = len(self._queued_node_ids)
        q_suf = f" +{q_rem}q" if q_rem > 0 else ""
        pill_txt = self._trunc(f"{tag_lbl} {elapsed:.1f}s · {desc[:12]}{q_suf}", max(80.0, pill_w - 14.0), 9.2, mono=True)
        ov.text(
            pill_x + 7.0, pill_y + (4.0 if pill_h <= 24.5 else 5.0),
            pill_txt,
            font_size=9.2, mono=True, bold=True, color=C.from_hex(0xE9D5FF),
        )

        # 2. Editor Take Bar sweeping progress bar ONLY when Phrase Editor is open (`BUG-026`)
        focal = self._focal_node()
        if self.view_mode == "editor" and focal is not None and focal.kind == "phrase":
            px, py, pw, ph = self._pr_rect
            bar_y = py + ph + 6.0
            ov.rounded_rect(
                px + 2.0, bar_y + 27.0, pw - 4.0, 4.0, corner_radius=2.0,
                fill=C.from_hex(0x1E293B),
            )
            sweep_w = max(60.0, (pw - 8.0) * 0.28)
            sweep_x = px + 4.0 + (pw - 8.0 - sweep_w) * (0.5 - 0.5 * math.cos(phase * 2.0 * math.pi))
            ov.rounded_rect(
                sweep_x, bar_y + 27.0, sweep_w, 4.0, corner_radius=2.0,
                fill=C.from_hex(0xA855F7),
            )
        return ov

    # --- Background Serialized Render Worker (Trap T06) ---

    def enqueue_render(self, *, engine_id: str | None = None, async_mode: bool = True) -> None:
        self._commit_pending_wasm_knobs()
        phrase = self._active_phrase()
        voice = self._active_voice()
        if phrase is None or voice is None:
            self.notebook.ctx.toast("Select a phrase and voice first")
            return
        seed_node = self._ensure_seed_node()
        self.run_command(
            format_command(
                "render.run",
                phrase.id,
                voice.id,
                seed=int(seed_node.as_decimal()),
                seed_node_id=seed_node.id,
                engine=engine_id,
                **({"async": True} if async_mode else {}),
            )
        )

    def _render_worker_loop(self) -> None:
        while True:
            job = self._render_queue.get()
            if job is None:
                return
            kind = job.get("kind")
            if kind == "recompute_node":
                self._execute_node_job(str(job["node_id"]))
            elif kind == "export_job":
                self._execute_export_job(job)
            else:
                self._execute_render_job(job, push=True)

    def _execute_node_job(self, node_id: str) -> None:
        with self._q_lock:
            if node_id in self._queued_node_ids:
                self._queued_node_ids.remove(node_id)
            self._rendering_node_id = node_id
            self._q_idle_ev.clear()
            rem = len(self._queued_node_ids)
        with self.controller._lock:
            node = self.controller.graph.get(node_id) if node_id in self.controller.graph else None
            desc = _display_name(node) if node is not None else node_id
        self._render_started_at = time.monotonic()
        self._render_job_desc = desc
        self.render_status = f"Rendering {desc}..." + (f" (+{rem} queued)" if rem else "")

        try:
            self._sync_shell_policy()
            self.notebook.push_overlay("live_render", self._build_render_overlay().commands, z_layer=5)
            self._push_notebook_update()
            res = self.controller.execute_async_recompute_node(node_id)
            self._anchor_cache_key = None
            if not res.get("deleted") and res.get("node"):
                node_d = res["node"]
                self._last_render_error = None
                stale_note = " (edited mid-render → STALE)" if res.get("stale_after_commit") else ""
                if self.selected_realization_id == node_id:
                    self.render_status = "Ready" if not stale_note else "Stale (re-edited)"
                with self.controller._lock:
                    self._sync_live_audio_if_needed(from_worker=True)
                self.notebook.push_toast(f"Ready: {node_d.get('label') or node_d['id']}{stale_note}")
        except Exception as exc:
            msg = f"Render failed ({desc}): {exc}"
            self.render_status = f"Error: {str(exc)[:48]}"
            self._last_render_error = msg
            self.notebook.push_toast(msg)
        finally:
            with self._q_lock:
                if self._rendering_node_id == node_id:
                    self._rendering_node_id = None
                still_busy = bool(self._queued_node_ids)
                if not still_busy:
                    self._q_idle_ev.set()
            if not still_busy:
                if self.render_status.startswith(("Rendering", "Queued")):
                    self.render_status = "Ready"
                self._sync_shell_policy()
                self.notebook.push_overlay("live_render", [], z_layer=5)
            else:
                self.notebook.push_overlay("live_render", self._build_render_overlay().commands, z_layer=5)
            self._push_notebook_update()

    def _execute_render_job(self, job: dict[str, Any], *, push: bool) -> None:
        try:
            res = self.controller.command_render(job)
            self._hook_rendered(res)
            node_d = res["node"]
            hit = " (anchored)" if res.get("cache_hit") else ""
            self._last_render_error = None
            if push:
                self.notebook.push_toast(f"Ready: {node_d.get('label') or node_d['id']}{hit}")
                self._push_notebook_update()
            else:
                self.notebook.ctx.toast(f"Ready: {node_d.get('label') or node_d['id']}{hit}")
        except Exception as exc:
            msg = f"Render failed: {exc}"
            self.render_status = f"Error: {str(exc)[:48]}"
            self._last_render_error = msg
            if push:
                self.notebook.push_toast(msg)
                self._push_notebook_update()
            else:
                self.notebook.ctx.toast(msg)
        finally:
            self._sync_shell_policy()
            if not self.render_busy:
                if push:
                    self.notebook.push_overlay("live_render", [], z_layer=5)
                else:
                    self.notebook.ctx.patch_overlay("live_render", [], z_layer=5)

    # --- Piano Roll Coordinate Mapping ---

    def _pr_geometry(self, vw: float, vh: float) -> tuple[float, float, float, float]:
        cx, cw = self._content_bounds(vw)
        right_w = max(296.0, min(360.0, cw * 0.31))
        pr_x = cx
        cur_p = self._active_phrase()
        show_fx_bar = self._phrase_has_live_fx_bar(cur_p) and getattr(self, "phrase_view_mode", "piano") != "board"
        pr_y = 162.0 if show_fx_bar else 124.0
        pr_w = max(320.0, cw - right_w - 12.0)
        pr_h = max(230.0, vh - pr_y - 84.0)
        self._pr_rect = (pr_x, pr_y, pr_w, pr_h)
        return self._pr_rect

    def _pr_grid_h(self) -> float:
        _px, _py, _pw, ph = self._pr_rect
        return max(40.0, ph - PR_HEADER_H - PR_RULER_H - PR_HSCROLL_H)

    @staticmethod
    def _phrase_time_sig(phrase: Node | None) -> str:
        if phrase is None:
            return "4/4"
        return str(phrase.payload.get("time_sig") or "4/4")

    def _phrase_bpb(self, phrase: Node | None) -> float:
        return beats_per_bar(self._phrase_time_sig(phrase))

    def _pr_total_beats(self) -> float:
        phrase = self._active_phrase()
        bpb = self._phrase_bpb(phrase)
        total = self._pr_core_beats() + self._phrase_tail_beats(phrase)
        if phrase is not None:
            for nt in phrase.payload.get("notes") or []:
                end_b = float(nt.get("start_beat", 0.0)) + _note_dur(nt)
                if end_b > total:
                    total = math.ceil(end_b / bpb) * bpb
        return total

    def _pr_visible_beats(self) -> float:
        _px, _py, pw, _ph = self._pr_rect
        grid_w = max(40.0, pw - KEY_RAIL_W - PR_VSCROLL_W)
        return grid_w / max(12.0, self.pr_px_per_beat)

    def _pr_max_left_beat(self) -> float:
        return max(self._pr_min_beat(), self._pr_total_beats() - self._pr_visible_beats())

    def _set_pr_left_beat(self, val: float) -> None:
        self.pr_left_beat = max(self._pr_min_beat(), min(self._pr_max_left_beat(), float(val)))

    def _phrase_view_start_active(self) -> bool:
        """True when Phrase Editor's horizontally scrolled timeline should anchor playback (`WRK-126`)."""
        if self.view_mode != "editor":
            return False
        focal = self._focal_node()
        if focal is None or focal.kind != "phrase":
            return False
        return self.phrase_view_mode in ("piano", "steps")

    def _phrase_visible_start_beat(self, phrase: Node | None = None) -> float:
        """Return the beat of the leftmost bar completely visible in Phrase Editor (`WRK-126`)."""
        p = phrase if phrase is not None else self._active_phrase()
        if p is None:
            return 0.0
        bpb = max(0.25, float(self._phrase_bpb(p)))
        core_beats = max(bpb, float(p.payload.get("length_bars", 4.0)) * bpb)
        total_beats = max(core_beats, self._pr_total_beats())
        if self.phrase_view_mode == "steps":
            sb = max(0, int(getattr(self, "step_bar_idx", 0))) * bpb
            return round(sb, 4) if 1e-4 < sb < total_beats - 1e-4 else 0.0
        left_b = float(self.pr_left_beat)
        if left_b <= 1e-4:
            return 0.0
        vis_beats = self._pr_visible_beats()
        right_b = left_b + vis_beats
        bar_idx = int(math.ceil((left_b - 1e-4) / bpb))
        cand_b = bar_idx * bpb
        if cand_b < total_beats - 1e-4 and cand_b + bpb <= right_b + 1e-4:
            return round(cand_b, 4)
        if cand_b < total_beats - 1e-4:
            return round(cand_b, 4)
        fb = max(0.0, int(math.floor(left_b / bpb)) * bpb)
        return round(fb, 4) if fb < total_beats - 1e-4 else 0.0

    def _phrase_visible_start_frame(self, phrase: Node | None = None) -> int:
        """Convert `_phrase_visible_start_beat()` into a safe audio frame in the melody buffer (`WRK-126`)."""
        if self.audio is None:
            return 0
        p = phrase if phrase is not None else self._active_phrase()
        if p is None:
            return 0
        vis_b = self._phrase_visible_start_beat(p)
        if vis_b <= 1e-4:
            return 0
        bpm = max(30.0, float(self._get_bpm()))
        bpb = max(0.25, float(self._phrase_bpb(p)))
        lead_b = self._phrase_lead_beats(p)
        tail_b = self._phrase_tail_beats(p)
        length_bars = float(p.payload.get("length_bars", 4.0))
        span_beats = lead_b + length_bars * bpb + tail_b
        max_frames = max(1, int(round(span_beats * (60.0 / bpm) * self.audio.sample_rate)))
        frame = int(round((lead_b + vis_b) * (60.0 / bpm) * self.audio.sample_rate))
        return max(0, min(max_frames - 1, frame))

    def _hscroll_from_local_x(self, lx: float) -> None:
        _px, _py, pw, _ph = self._pr_rect
        grid_w = max(40.0, pw - KEY_RAIL_W - PR_VSCROLL_W)
        min_b = self._pr_min_beat()
        total_beats = self._pr_total_beats()
        span_beats = max(0.01, total_beats - min_b)
        vis_beats = self._pr_visible_beats()
        max_travel_b = max(0.0, span_beats - vis_beats)
        if max_travel_b <= 1e-6:
            self.pr_left_beat = min_b
            return
        frac_w = min(1.0, vis_beats / span_beats)
        thumb_w = max(28.0, (grid_w - 4.0) * frac_w)
        max_travel = max(1.0, (grid_w - 4.0) - thumb_w)
        ratio = max(0.0, min(1.0, (lx - 2.0 - thumb_w * 0.5) / max_travel))
        self.pr_left_beat = min_b + ratio * max_travel_b

    def _local_to_beat_pitch(self, lx: float, ly: float) -> tuple[float, int]:
        """Map `piano_roll` hit-region local coords (`ly=0` at top of pitch row 0) to `(beat, pitch)`."""
        row_h = max(12.0, self._pr_grid_h() / VISIBLE_PITCH_ROWS)
        beat = max(self._pr_min_beat(), self.pr_left_beat + (lx - KEY_RAIL_W) / max(12.0, self.pr_px_per_beat))
        row_idx = int(math.floor(ly / row_h))
        pitch = max(MIN_PITCH, min(MAX_PITCH, self.pr_top_pitch - row_idx))
        return beat, pitch

    def _active_rhythm_grid(self, phrase: Node | None = None) -> dict[str, Any] | None:
        """Return canonical per-phrase hierarchical rhythm grid (`SPEC-041`), or `None` when default."""
        p = phrase if phrase is not None else self._active_phrase()
        if p is None:
            return None
        raw = p.metadata.get("rhythm_grid")
        if not raw or not isinstance(raw, Mapping):
            return None
        try:
            g = normalize_rhythm_grid(raw)
            return None if is_default_grid(g) else g
        except Exception:
            return None

    def _active_drum_map(self) -> dict[int, str]:
        """Return short drum labels `{midi: name}` for drum WASM cartridges, Stem Synth v2 drums, or Kit phrases."""
        wv = self._active_wasm_voice()
        if wv is not None:
            raw_dm = getattr(wv[1], "drum_map", None)
            if isinstance(raw_dm, Mapping) and raw_dm:
                return {int(k): _STEP_DRUM_ALIASES.get(str(v).strip(), str(v).strip()[:6]) for k, v in raw_dm.items() if str(k).lstrip("-").isdigit()}
        v = self._active_voice()
        if v is not None and str(v.payload.get("engine_id") or "") == "stem_synth":
            if str((v.payload.get("default_params") or {}).get("instrument") or "").strip().lower() == "drums":
                return dict(GM_DRUM_MAP)
        p = self._active_phrase()
        if p is not None and str(p.payload.get("view_mode") or "") == "steps" and self._resolve_step_lane_mode(p, v) == "kit":
            return dict(GM_DRUM_MAP)
        return {}

    def _snap(self, beat: float, phrase: Node | None = None) -> float:
        p = phrase if phrase is not None else self._active_phrase()
        rg = self._active_rhythm_grid(p)
        min_b = -self._phrase_lead_beats(p) if p is not None else self._pr_min_beat()
        if rg is not None and p is not None:
            ts = self._phrase_time_sig(p)
            bpb = beats_per_bar(ts)
            tb = max(bpb, float(p.payload.get("length_bars", 4.0)) * bpb) + self._phrase_tail_beats(p)
            return snap_beat_to_grid(rg, beat, total_beats=tb, beats_per_bar=bpb, mode="nearest", min_beat=min_b)
        s = max(0.0625, self.snap_beats)
        return max(min_b, round(beat / s) * s)

    def _cell_dur(self, beat: float, phrase: Node | None = None) -> float:
        p = phrase if phrase is not None else self._active_phrase()
        rg = self._active_rhythm_grid(p)
        if rg is not None and p is not None:
            ts = self._phrase_time_sig(p)
            bpb = beats_per_bar(ts)
            min_b = -self._phrase_lead_beats(p)
            tb = max(bpb, float(p.payload.get("length_bars", 4.0)) * bpb) + self._phrase_tail_beats(p)
            return round(max(0.0625, cell_at_beat(rg, beat, total_beats=tb, beats_per_bar=bpb, min_beat=min_b).dur), 4)
        return round(max(0.0625, float(self.snap_beats)), 4)

    def _slide_handle_coords(
        self, nt: Mapping[str, Any], row_h: float, grid_h: float
    ) -> tuple[tuple[float, float], tuple[float, float], float, float, float] | None:
        """Return `((hin_x, hin_y), (hout_x, hout_y), kin_x, kout_x, mid_y)` in local Piano Roll coords if note wears `slide`."""
        sl = find_note_shell(nt.get("shells"), "slide")
        if sl is None:
            return None
        pitch = int(nt.get("pitch", 60))
        row = self.pr_top_pitch - pitch
        if not (0 <= row < VISIBLE_PITCH_ROWS):
            return None
        nx = KEY_RAIL_W + (float(nt.get("start_beat", 0.0)) - self.pr_left_beat) * self.pr_px_per_beat
        nw = max(10.0, _note_dur(nt) * self.pr_px_per_beat)
        mid_y = row * row_h + row_h * 0.5
        in_st = float(sl.get("in_st", 0.0))
        out_st = float(sl.get("out_st", 0.0))
        in_b = max(0.0, float(sl.get("in_beats", 0.25)))
        out_b = max(0.0, float(sl.get("out_beats", 0.25)))
        hin_x = nx + 2.0
        hin_y = max(5.0, min(grid_h - 5.0, mid_y - in_st * row_h))
        hout_x = nx + nw - 2.0
        hout_y = max(5.0, min(grid_h - 5.0, mid_y - out_st * row_h))
        kin_x = min(nx + nw * 0.82, nx + max(4.0, in_b * self.pr_px_per_beat))
        kout_x = max(nx + nw * 0.18, nx + nw - max(4.0, out_b * self.pr_px_per_beat))
        return (hin_x, hin_y), (hout_x, hout_y), kin_x, kout_x, mid_y

    def _hit_test_note(
        self, notes: list[dict[str, Any]], lx: float, ly: float
    ) -> tuple[int, str] | None:
        grid_h = self._pr_grid_h()
        row_h = max(12.0, grid_h / VISIBLE_PITCH_ROWS)
        # Pass 1 (zero collision on plain notes!): check slide handles ONLY on notes wearing `slide` shell
        # Check selected notes first so focused slide handles always win when notes are close.
        order = sorted(
            range(len(notes) - 1, -1, -1),
            key=lambda i: (0 if i in self.selected_note_indices else 1),
        )
        for idx in order:
            coords = self._slide_handle_coords(notes[idx], row_h, grid_h)
            if coords is None:
                continue
            (hin_x, hin_y), (hout_x, hout_y), _, _, _ = coords
            if hin_x >= KEY_RAIL_W - 6.0 and math.hypot(lx - hin_x, ly - hin_y) <= 9.5:
                return idx, "slide_in"
            if hout_x >= KEY_RAIL_W - 6.0 and math.hypot(lx - hout_x, ly - hout_y) <= 9.5:
                return idx, "slide_out"

        # Pass 2: normal note rectangles (move / right-edge resize)
        for idx in range(len(notes) - 1, -1, -1):
            nt = notes[idx]
            pitch = int(nt.get("pitch", 60))
            row = self.pr_top_pitch - pitch
            if not (0 <= row < VISIBLE_PITCH_ROWS):
                continue
            ny = row * row_h
            nx = KEY_RAIL_W + (float(nt.get("start_beat", 0.0)) - self.pr_left_beat) * self.pr_px_per_beat
            nw = max(10.0, _note_dur(nt) * self.pr_px_per_beat)
            if nx + nw < KEY_RAIL_W:
                continue
            if nx <= lx <= nx + nw and ny <= ly <= ny + row_h:
                mode = "resize" if (nx + nw - lx) <= min(12.0, nw * 0.35) else "move"
                return idx, mode
        return None

