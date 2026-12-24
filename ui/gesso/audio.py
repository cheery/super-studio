"""Live audio sync, playback transport, WASM preview, and async render queue mixin."""
from __future__ import annotations

from engine.wasm_audition import apply_preview_fx_pipeline

from .shared import *  # noqa: F401,F403


class GessoAudioMixin:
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
        g = self.controller.graph
        fx_modules = [dict(m) for m in self._channel_fx_modules(cn) if bool(m.get("enabled", True))]
        gain_db = float(self._channel_gain_db(cn))
        pan = float(self._channel_pan(cn))
        muted = bool(cn.payload.get("mute", False))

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
                tgt_mute = bool(tgt_cn.payload.get("mute", False))
                sends_out.append(
                    {
                        "target_id": tgt_id,
                        "level": lvl,
                        "pre_fader": pre,
                        "modules": tgt_mods,
                        "gain_db": tgt_db,
                        "pan": tgt_pan,
                        "mute": tgt_mute,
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
            sig_parts.append((round(gain_db, 2), round(pan, 3)))
        elif include_pan_in_sig:
            sig_parts.append(round(pan, 3))

        return {
            "channel_id": cn.id,
            "channel_key": "preview",
            "name": _display_name(cn),
            "gain_db": gain_db,
            "pan": pan,
            "mute": muted,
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
    ) -> int:
        """Publish preview PCM through the `preview` Mixer channel (when present) or `fallback_key`.

        Returns the published buffer length in frames.
        """
        arr = ensure_stereo_f32(pcm)
        if abs(trim_db) > 1e-6:
            arr = np.ascontiguousarray(arr * float(10.0 ** (trim_db / 20.0)), dtype=np.float32)

        fx_spec = self._build_preview_fx_spec()
        if fx_spec is not None and arr.shape[0] > 0:
            if fx_spec["has_fx"]:
                arr = apply_preview_fx_pipeline(
                    arr,
                    self.audio.sample_rate,
                    fx_spec,
                    apply_pan=False,
                    apply_gain=False,
                    extend_tail=True,
                )
            ch_cfg: dict[str, Any] = {
                "key": "preview",
                "audio": arr,
                "gain_db": float(fx_spec["gain_db"]),
                "pan": float(fx_spec["pan"]),
                "mute": bool(fx_spec["mute"]),
                "solo": False,
            }
            self.audio.set_master_gain_db(float(fx_spec["master_gain_db"]))
        else:
            ch_cfg = {"key": fallback_key, "audio": arr, "gain_db": 0.0}

        if apply_loop_taper and loop_frames is not None and loop_frames > 512:
            out_buf = np.array(ch_cfg["audio"][: max(len(ch_cfg["audio"]), loop_frames)], dtype=np.float32, copy=True)
            if len(out_buf) >= loop_frames:
                fade_n = min(384, loop_frames // 8)
                ramp_out = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fade_n, dtype=np.float32)))
                out_buf[loop_frames - fade_n : loop_frames] *= ramp_out[:, None]
                fade_in = min(96, loop_frames // 16)
                ramp_in = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade_in, dtype=np.float32)))
                out_buf[:fade_in] *= ramp_in[:, None]
            ch_cfg["audio"] = out_buf

        self.audio.publish_scene(channels=[ch_cfg], start_frame=start_frame)
        return int(len(ch_cfg["audio"]))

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
        cache_key = (
            voice.id,
            voice.content_hash,
            cart.wasm_sha256,
            json.dumps(notes_list, sort_keys=True),
            round(float(length_bars), 4),
            round(float(bpm), 4),
            round(float(bpb), 4),
            int(sample_rate),
            knob_curves_sig,
        )
        cached = self._wasm_preview_cache.get(cache_key)
        if cached is not None:
            return cached
        dp = dict(voice.payload.get("default_params") or {})
        dp["skip_eval"] = True
        if knob_curves:
            dp["knob_curves"] = knob_curves
        req = RenderRequest(
            phrase_notes=notes_list,
            length_bars=float(length_bars),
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
        pub_len = self._publish_preview_audio(pcm, fallback_key="wasm_audition", trim_db=-6.0, start_frame=0)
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
        pv_spec = self._build_preview_fx_spec()
        pv_sig = pv_spec["sig"] if pv_spec is not None else ()
        wv_pair = self._active_wasm_voice()
        if wv_pair is not None:
            wv, cart = wv_pair
            _pkc, _pcids, p_ksig = self.controller.runner.collect_phrase_knob_curves(self.controller.graph, phrase, lead_in_beats=self._phrase_lead_beats(phrase))
            return (phrase.id, phrase.content_hash, round(float(self._get_bpm()), 4), wv.id, wv.content_hash, cart.wasm_sha256, pv_sig, p_ksig)
        return (phrase.id, phrase.content_hash, round(float(self._get_bpm()), 4), pv_sig)

    def _active_track_live_sig(self) -> tuple[Any, ...] | None:
        track = self._playback_track()
        if track is None:
            return None
        g = self.controller.graph
        bpm = round(float(self._get_bpm()), 4)
        clip_shas: list[tuple[Any, ...]] = []
        curve_hashes: list[tuple[Any, ...]] = []
        try:
            flat_clips, flat_autos = self.controller.runner.flatten_track(
                g, track.id, lane_overrides=self._tr_derived_lane_ms
            )
            for fcl in flat_clips:
                src_id = str(fcl.get("realization_id") or "")
                sha = str(g.get(src_id).payload.get("audio_sha256", "")) if (src_id in g and g.get(src_id).kind == "realization") else ""
                clip_shas.append((src_id, sha, round(float(fcl.get("start_beat", 0.0)), 4), str(fcl.get("channel") or ""), round(float(fcl.get("gain_db", 0.0)), 3)))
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
        return (track.id, track.content_hash, bpm, tuple(clip_shas), tuple(curve_hashes), board_sig)

    def _push_mixer_controls_to_live_audio(self) -> None:
        """Push current board master + per-channel gain/pan/mute/solo straight to C control block (`< 1 ms`)."""
        if self.audio is None:
            return
        board = self._active_mix_board()
        if board is None:
            return
        g = self.controller.graph
        self.audio.set_master_gain_db(self._channel_gain_db(board))
        for cid in board.payload.get("channel_ids") or ():
            scid = str(cid)
            if scid not in g:
                continue
            cn = g.get(scid)
            ck = str(cn.payload.get("channel_key") or cn.id)
            self.audio.set_channel_gain_db(ck, self._channel_gain_db(cn))
            self.audio.set_channel_pan(ck, self._channel_pan(cn))
            self.audio.set_channel_mute(ck, bool(cn.payload.get("mute", False)))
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
        if self._live_audio_sync_in_flight:
            return False
        if not force:
            if self._tr_drag is not None or self._mixer_drag is not None or self._pr_drag is not None or self._score_drag is not None:
                return False
            if (time.monotonic() - self._live_audio_sync_at) < 0.06:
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

    def _sync_audio_for_melody(self, *, preserve_position: bool = False) -> None:
        if self.audio is None:
            return
        phrase = self._active_phrase()
        if phrase is None:
            return
        raw_notes = list(phrase.payload.get("notes") or [])
        bpm = float(self._get_bpm())
        length_bars = float(phrase.payload.get("length_bars", 4.0))
        bpb = self._phrase_bpb(phrase)
        lead_b = self._phrase_lead_beats(phrase)
        tail_b = self._phrase_tail_beats(phrase)
        span_beats = lead_b + length_bars * bpb + tail_b
        span_bars = span_beats / max(0.25, bpb)
        if lead_b > 1e-6:
            shifted_notes = [
                {**nt, "start_beat": round(max(0.0, float(nt.get("start_beat", 0.0)) + lead_b), 4)}
                for nt in raw_notes
            ]
        else:
            shifted_notes = raw_notes
        loop_sec = span_beats * 60.0 / max(30.0, bpm)
        loop_frames = max(1, int(round(loop_sec * self.audio.sample_rate)))

        target_frame = 0
        need_seek = not preserve_position
        if preserve_position:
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

        # If the chambered Voice is a Gestate WASM cartridge (`SPEC-031`), render live straight through
        # that cartridge (~40-200 ms, cached) so Piano Roll & Step Sequencer play the real instrument!
        wv_pair = self._active_wasm_voice()
        if wv_pair is not None and shifted_notes:
            wv, cart = wv_pair
            p_kc, _pcids, p_ksig = self.controller.runner.collect_phrase_knob_curves(self.controller.graph, phrase, lead_in_beats=lead_b)
            pcm = self._render_wasm_preview_pcm(
                wv,
                cart,
                shifted_notes,
                length_bars=span_bars,
                bpm=bpm,
                bpb=bpb,
                sample_rate=self.audio.sample_rate,
                knob_curves=p_kc or None,
                knob_curves_sig=p_ksig,
            )
            if pcm is not None and len(pcm) > 0:
                self._publish_preview_audio(
                    pcm,
                    fallback_key="melody_wasm",
                    trim_db=-6.0,
                    start_frame=target_frame if need_seek else None,
                    loop_frames=loop_frames,
                    apply_loop_taper=True,
                )
                self.audio.set_loop(0, loop_frames)
                if need_seek:
                    self.audio.seek(target_frame)
                self._live_melody_sig = (
                    phrase.id,
                    phrase.content_hash,
                    round(bpm, 4),
                    wv.id,
                    wv.content_hash,
                    cart.wasm_sha256,
                    pv_sig,
                    p_ksig,
                )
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
                g_notes, dur, sample_rate=self.audio.sample_rate, sec_per_beat=60.0 / max(30.0, bpm)
            )
            self._publish_preview_audio(
                pcm,
                fallback_key="melody_shells",
                start_frame=target_frame if need_seek else None,
                loop_frames=loop_frames,
                apply_loop_taper=(pv_spec is not None and pv_spec["has_fx"]),
            )
            self.audio.set_loop(0, loop_frames)
            if need_seek:
                self.audio.seek(target_frame)
            self._live_melody_sig = (phrase.id, phrase.content_hash, round(bpm, 4), pv_sig)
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
            notes=norm_notes,
            bpm=bpm,
            start_frame=target_frame if need_seek else None,
        )
        self.audio.set_loop(0, loop_frames)
        if need_seek:
            self.audio.seek(target_frame)
        self._live_melody_sig = (phrase.id, phrase.content_hash, round(bpm, 4), pv_sig)

    def _active_score_live_sig(self) -> tuple[Any, ...] | None:
        sc = self._active_score()
        if sc is None:
            return None
        g = self.controller.graph
        bpm = round(float(self._get_bpm()), 4)
        st_sigs: list[tuple[Any, ...]] = []
        for st in sc.payload.get("staves") or ():
            pid = str(st.get("phrase_id", ""))
            vid = str(st.get("voice_id", ""))
            ph = g.get(pid).content_hash if (pid in g and g.get(pid).kind == "phrase") else ""
            vh = g.get(vid).content_hash if (vid in g and g.get(vid).kind == "voice") else ""
            st_sigs.append((st.get("staff_id"), pid, ph, vid, vh, bool(st.get("mute")), bool(st.get("solo"))))
        return (sc.id, sc.content_hash, bpm, tuple(st_sigs))

    def _sync_audio_for_score(self, *, preserve_position: bool = False) -> bool:
        """Render & publish all active staves of the active `score` node simultaneously (`SPEC-032`)."""
        if self.audio is None:
            return False
        sc_node = self._active_score()
        if sc_node is None:
            return False
        g = self.controller.graph
        staves = list(sc_node.payload.get("staves") or [])
        any_solo = any(bool(s.get("solo")) for s in staves)
        active = [s for s in staves if (bool(s.get("solo")) if any_solo else not bool(s.get("mute")))]
        bpm = float(self._get_bpm())
        ts = self._score_time_sig(sc_node)
        bpb = beats_per_bar(ts)
        total_beats = self._score_total_beats(sc_node)
        loop_sec = total_beats * 60.0 / max(30.0, bpm)
        sr = self.audio.sample_rate
        loop_frames = max(1, int(round(loop_sec * sr)))

        target_frame = 0
        need_seek = not preserve_position
        if preserve_position:
            cur_pos = max(0, int(self.audio.position))
            if self._live_score_sig is not None and self._live_score_sig[0] == sc_node.id:
                old_bpm = float(self._live_score_sig[2])
                if old_bpm > 0.0 and abs(old_bpm - bpm) > 1e-4:
                    cur_pos = int(round(cur_pos * (old_bpm / max(30.0, bpm))))
                    need_seek = True
            if cur_pos >= loop_frames:
                cur_pos = cur_pos % loop_frames
                need_seek = True
            target_frame = cur_pos

        channels: list[dict[str, Any]] = []
        n_act = max(1, len(active))
        gain_trim_db = -3.0 - (3.0 * math.log2(n_act) if n_act > 1 else 0.0)
        carts_by_id = {c.id: c for c in self._get_wasm_cartridges()}

        for idx, st in enumerate(active):
            pid = str(st.get("phrase_id", ""))
            if pid not in g or g.get(pid).kind != "phrase":
                continue
            phrase = g.get(pid)
            raw_notes = list(phrase.payload.get("notes") or [])
            if not raw_notes:
                continue
            p_bars = float(Decimal(str(phrase.payload.get("length_bars", 4))))
            p_bpb = self._phrase_bpb(phrase)
            vid = str(st.get("voice_id", ""))
            voice = g.get(vid) if (vid in g and g.get(vid).kind == "voice") else None

            pcm: np.ndarray | None = None
            if voice is not None and str(voice.payload.get("engine_id", "")) == "wasm_synth":
                cart = carts_by_id.get(str(voice.payload.get("model_ref", "")).strip())
                if cart is not None:
                    pcm = self._render_wasm_preview_pcm(
                        voice,
                        cart,
                        raw_notes,
                        length_bars=max(p_bars, total_beats / max(0.25, p_bpb)),
                        bpm=bpm,
                        bpb=p_bpb,
                        sample_rate=sr,
                    )
            if pcm is None:
                g_notes, core_dur = phrase_notes_to_guide_notes(
                    raw_notes, bpm=bpm, length_bars=p_bars, beats_per_bar=p_bpb
                )
                pcm = render_notes_to_guide(
                    g_notes, max(loop_sec, core_dur), sample_rate=sr, sec_per_beat=60.0 / max(30.0, bpm)
                )
            if pcm is not None and len(pcm) > 0:
                buf = ensure_stereo_f32(pcm)
                if len(buf) < loop_frames:
                    padded = np.zeros((loop_frames, 2), dtype=np.float32)
                    padded[: len(buf)] = buf
                    buf = padded
                elif len(buf) > loop_frames:
                    buf = buf[:loop_frames].copy()
                # Subtle stereo spread across staves so vertical harmony breathes
                pan = 0.0 if n_act <= 1 else round(-0.45 + 0.90 * (idx / max(1, n_act - 1)), 2)
                channels.append(
                    {
                        "key": f"score_{st.get('staff_id', idx)}",
                        "audio": buf,
                        "gain_db": gain_trim_db,
                        "pan": pan,
                    }
                )

        if not channels:
            channels = [{"key": "score_silence", "audio": np.zeros((loop_frames, 2), dtype=np.float32), "gain_db": 0.0}]
        self.audio.publish_scene(channels=channels, start_frame=target_frame if need_seek else None)
        self.audio.set_loop(0, loop_frames)
        if need_seek:
            self.audio.seek(target_frame)
        self._live_score_sig = self._active_score_live_sig()
        return True

    def _sync_audio_for_track(self, *, preserve_position: bool = False) -> bool:
        """Publish all Track clips onto Gestate `LiveAudioEngine` channels with FX chains, Sends & live Mixer settings."""
        if self.audio is None:
            return False
        track = self._playback_track()
        if track is None:
            return False
        g = self.controller.graph
        bpm = self._get_bpm()
        sr = self.audio.sample_rate
        sec_per_beat = 60.0 / max(30.0, bpm)
        total_frames = max(sr, int(round(self._tr_total_beats(track) * sec_per_beat * sr)))

        board = self._active_mix_board()
        ch_nodes_by_key: dict[str, Node] = {}
        ch_nodes_by_id: dict[str, Node] = {}
        if board is not None:
            self.audio.set_master_gain_db(self._channel_gain_db(board))
            for cid in board.payload.get("channel_ids") or ():
                if str(cid) in g:
                    cn = g.get(str(cid))
                    ch_nodes_by_id[cn.id] = cn
                    ck = str(cn.payload.get("channel_key") or cn.id)
                    ch_nodes_by_key[ck] = cn

        # Flatten nested tracks recursively (matching offline `render_track_against_mixer` 1:1!)
        try:
            flat_clips, flat_autos = self.controller.runner.flatten_track(
                g, track.id, lane_overrides=self._tr_derived_lane_ms
            )
        except Exception:
            flat_clips, flat_autos = [], []

        # Preload any missing clip WAVs in parallel across worker threads (`BUG-038`)
        missing_shas: list[str] = []
        seen_missing: set[str] = set()
        for cl in flat_clips:
            src_id = str(cl.get("realization_id") or "")
            if src_id not in g:
                continue
            src = g.get(src_id)
            if src.kind != "realization":
                continue
            sha = str(src.payload.get("audio_sha256", ""))
            if sha and (sha, sr) not in self._live_pcm_cache and sha not in seen_missing and self.controller.blob_store.has(sha):
                seen_missing.add(sha)
                missing_shas.append(sha)
        if len(missing_shas) > 1:
            def _load_one_wav(sha: str) -> tuple[str, np.ndarray]:
                raw_pcm, _ = read_audio_file(self.controller.blob_store.path_for(sha), target_sr=sr)
                return sha, ensure_stereo_f32(raw_pcm)

            with ThreadPoolExecutor(max_workers=min(8, len(missing_shas))) as pool:
                for sha, pcm_arr in pool.map(_load_one_wav, missing_shas):
                    if len(self._live_pcm_cache) >= 64:
                        self._live_pcm_cache.pop(next(iter(self._live_pcm_cache)))
                    self._live_pcm_cache[(sha, sr)] = pcm_arr

        # Collect flattened automation curves + Tempo Map BEFORE clip/FX prep (`SPEC-055` / `SPEC-056`)
        auto_segs: dict[tuple[str, str], list[tuple[float, float, list[dict[str, Any]]]]] = {}
        for au in flat_autos:
            pts = list(au.get("points") or ())
            if pts:
                key = (str(au.get("channel") or "master").strip().lower(), str(au.get("param") or "gain_db").strip().lower())
                auto_segs.setdefault(key, []).append((float(au.get("start_beat", 0.0)), float(au.get("duration_beats", 4.0)), pts))
        tempo_map = TempoMap.from_automation_segments(bpm, auto_segs.get(("master", "bpm"), ()))
        self._live_track_tempo_map = tempo_map
        if not tempo_map.is_constant:
            total_frames = max(sr, int(round(tempo_map.beat_to_sec(self._tr_total_beats(track)) * sr)))
        auto_sig = tuple((k, tuple((round(s, 3), round(d, 3), len(p), str(p[0].get("value")), str(p[-1].get("value"))) for s, d, p in v)) for k, v in sorted(auto_segs.items()))
        need_wasm_re = (not tempo_map.is_constant) or any(pr.startswith("knob.") for _c, pr in auto_segs)

        ch_bufs: dict[str, np.ndarray] = {}
        ch_clip_sigs: dict[str, list[tuple[Any, ...]]] = {}
        max_end_frame = total_frames
        for cl in flat_clips:
            src_id = str(cl.get("realization_id") or "")
            if src_id not in g or g.get(src_id).kind != "realization":
                continue
            src = g.get(src_id)
            sha = str(src.payload.get("audio_sha256", ""))
            auto_hit = (
                self.controller.runner.render_automated_wasm_clip_audio(
                    g, src, channel_key=str(cl.get("channel") or "main"), clip_start_beat=float(cl.get("start_beat", 0.0) or 0.0),
                    auto_by_target=auto_segs, bpm=bpm, sample_rate=sr, tempo_map=tempo_map, skip_eval=True,
                )
                if need_wasm_re
                else None
            )
            if auto_hit is not None:
                pcm, sha = auto_hit
            else:
                if not sha or not self.controller.blob_store.has(sha):
                    continue
                pcm_key = (sha, sr)
                pcm = self._live_pcm_cache.get(pcm_key)
                if pcm is None:
                    raw_pcm, _ = read_audio_file(self.controller.blob_store.path_for(sha), target_sr=sr)
                    pcm = ensure_stereo_f32(raw_pcm)
                    if len(self._live_pcm_cache) >= 64:
                        self._live_pcm_cache.pop(next(iter(self._live_pcm_cache)))
                    self._live_pcm_cache[pcm_key] = pcm
            trim_start_s = float(cl.get("trim_start_sec", 0.0) or 0.0)
            trim_start = max(0, int(round(trim_start_s * sr)))
            raw_te = cl.get("trim_end_sec")
            trim_end = int(round(float(raw_te) * sr)) if raw_te is not None else len(pcm)
            seg = pcm[trim_start : min(len(pcm), max(trim_start, trim_end))].copy()
            if len(seg) == 0:
                continue
            clip_gdb = float(cl.get("gain_db", 0.0) or 0.0)
            if abs(clip_gdb) > 1e-6:
                seg = (seg.astype(np.float64) * (10.0 ** (clip_gdb / 20.0))).astype(np.float32)
            # Match offline bounce (`engine/runner.py::_accumulate_clips`): smooth half-cosine
            # clip edge micro-fades prevent clicks on takes starting/ending at non-zero amplitude (`BUG-055`)
            clip_tail_s = float(Decimal(str(src.payload.get("tail_sec", "0"))))
            fade_in_s = float(cl["fade_in_sec"]) if cl.get("fade_in_sec") is not None else 0.008
            if cl.get("fade_out_sec") is not None:
                fade_out_s = float(cl["fade_out_sec"])
            elif clip_tail_s > 0.05 and raw_te is None:
                fade_out_s = min(0.25, clip_tail_s * 0.45)
            elif raw_te is not None:
                fade_out_s = 0.060
            else:
                fade_out_s = 0.025
            fade_in_n = min(int(round(fade_in_s * sr)), len(seg) // 2)
            fade_out_n = min(int(round(fade_out_s * sr)), len(seg) // 2)
            if fade_in_n > 1:
                t_in = np.linspace(0.0, np.pi, fade_in_n, dtype=np.float32)
                seg[:fade_in_n] *= (0.5 * (1.0 - np.cos(t_in)))[:, None]
            if fade_out_n > 1:
                t_out = np.linspace(0.0, np.pi, fade_out_n, dtype=np.float32)
                seg[-fade_out_n:] *= (0.5 * (1.0 + np.cos(t_out)))[:, None]
            lead_in_s = float(Decimal(str(src.payload.get("lead_in_sec", "0"))))
            eff_lead = max(0.0, lead_in_s - trim_start_s)
            cl_sb = float(cl.get("start_beat", 0.0) or 0.0)
            start_s = (tempo_map.beat_to_sec(cl_sb) if not tempo_map.is_constant else cl_sb * sec_per_beat) - eff_lead
            start_f = int(round(start_s * sr))
            if start_f < 0:
                seg = seg[-start_f:]
                start_f = 0
            if len(seg) == 0:
                continue
            end_f = start_f + len(seg)
            max_end_frame = max(max_end_frame, end_f)
            ck = str(cl.get("channel") or "main")
            buf = ch_bufs.get(ck)
            if buf is None:
                buf = np.zeros((end_f, 2), dtype=np.float32)
            elif len(buf) < end_f:
                padded = np.zeros((end_f, 2), dtype=np.float32)
                padded[: len(buf)] = buf
                buf = padded
            buf[start_f:end_f] += seg
            ch_bufs[ck] = buf
            ch_clip_sigs.setdefault(ck, []).append((sha, start_f, len(seg), round(clip_gdb, 3)))

        if not ch_bufs:
            if preserve_position:
                cur_pos = max(0, int(self.audio.position)) % max(1, total_frames)
                self.audio.publish_scene(channels=[], notes=[], start_frame=cur_pos)
                self.audio.set_loop(0, max(1, total_frames))
                self.audio.seek(cur_pos)
                self._live_track_sig = self._active_track_live_sig()
                return True
            return False

        # Pad FX/send/master-FX channels to the Track's full `total_frames` (`BUG-062`) so adding bars (`+b`)
        # lets Tape Loop / Tape Memory 5s / Delay / Reverb ring out across the full extended arrangement!
        has_master_live_fx = board is not None and any(
            bool(mm.get("enabled", True)) and str(mm.get("type", "")).lower() in ("eq3", "room", "delay", "drive", "stereo_width", "wasm_fx")
            for mm in self._channel_fx_modules(board)
        )
        proc_bufs: dict[str, np.ndarray] = {}
        fx_jobs: list[tuple[str, np.ndarray, list[dict[str, Any]], dict[str, np.ndarray], tuple[Any, ...]]] = []
        ch_fx_json: dict[str, str] = {}
        for ck, raw_buf in ch_bufs.items():
            cn = ch_nodes_by_key.get(ck)
            mods = self._channel_fx_modules(cn)
            has_sends = cn is not None and bool(cn.payload.get("sends"))
            if (mods or has_sends or has_master_live_fx) and len(raw_buf) < total_frames:
                padded_tr = np.zeros((total_frames, 2), dtype=np.float32)
                padded_tr[: len(raw_buf)] = raw_buf
                raw_buf = padded_tr
                ch_bufs[ck] = raw_buf
            fx_json = json.dumps(mods, sort_keys=True) if mods else ""
            ch_fx_json[ck] = fx_json
            if mods:
                sc_bufs: dict[str, np.ndarray] = {}
                sc_sig_parts: list[tuple[str, str]] = []
                for mod in mods:
                    if not mod.get("enabled", True):
                        continue
                    sc_id = str(mod.get("sidechain_node_id") or "").strip()
                    if sc_id and sc_id in g and sc_id not in sc_bufs:
                        sc_node = g.get(sc_id)
                        if sc_node.kind == "realization":
                            sc_sha = str(sc_node.payload.get("audio_sha256", ""))
                            if sc_sha and self.controller.blob_store.has(sc_sha):
                                sc_pcm, _ = read_audio_file(self.controller.blob_store.path_for(sc_sha), target_sr=sr)
                                sc_bufs[sc_id] = ensure_stereo_f32(sc_pcm)
                                sc_sig_parts.append((sc_id, sc_sha))
                        elif sc_node.kind == "mix_channel":
                            sc_ck = str(sc_node.payload.get("channel_key") or sc_node.id)
                            if sc_ck in ch_bufs:
                                sc_bufs[sc_id] = ch_bufs[sc_ck]
                                sc_sig_parts.append((sc_id, f"ch:{sc_ck}:{tuple(ch_clip_sigs.get(sc_ck, ()))}"))
                fx_cid = str(cn.payload.get("fx_chain_node_id") or "") if cn is not None else ""
                fx_kc = collect_fx_knob_curves(auto_segs, fx_chain_id=fx_cid, channel_key=ck, modules=mods, num_samples=len(raw_buf), sample_rate=sr, bpm=bpm, tempo_map=tempo_map)
                fx_key = ("ch", ck, len(raw_buf), tuple(ch_clip_sigs.get(ck, ())), fx_json, tuple(sc_sig_parts), auto_sig if fx_kc else (), sr)
                cached = self._live_fx_cache.get(fx_key)
                if cached is not None:
                    proc_bufs[ck] = cached
                    max_end_frame = max(max_end_frame, len(cached))
                else:
                    fx_jobs.append((ck, raw_buf, mods, sc_bufs, fx_kc, fx_key))
            else:
                proc_bufs[ck] = raw_buf
                max_end_frame = max(max_end_frame, len(raw_buf))

        if len(fx_jobs) == 1:
            ck, raw_buf, mods, sc_bufs, fx_kc, fx_key = fx_jobs[0]
            p_buf, _ = process_fx_chain(raw_buf, sr, mods, extend_tail=True, sidechain_buffers=sc_bufs, fx_knob_curves=fx_kc or None)
            if len(self._live_fx_cache) >= 48:
                self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
            self._live_fx_cache[fx_key] = p_buf
            proc_bufs[ck] = p_buf
            max_end_frame = max(max_end_frame, len(p_buf))
        elif len(fx_jobs) > 1:
            def _run_ch_fx(job: tuple[Any, ...]) -> tuple[str, tuple[Any, ...], np.ndarray]:
                j_ck, j_raw, j_mods, j_sc, j_kc, j_key = job
                j_out, _ = process_fx_chain(j_raw, sr, j_mods, extend_tail=True, sidechain_buffers=j_sc, fx_knob_curves=j_kc or None)
                return j_ck, j_key, j_out

            with ThreadPoolExecutor(max_workers=min(8, len(fx_jobs))) as pool:
                for j_ck, j_key, j_out in pool.map(_run_ch_fx, fx_jobs):
                    if len(self._live_fx_cache) >= 48:
                        self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
                    self._live_fx_cache[j_key] = j_out
                    proc_bufs[j_ck] = j_out
                    max_end_frame = max(max_end_frame, len(j_out))

        # Plan channel Sends (check `send_key` in `_live_fx_cache` BEFORE allocating `post_sig`/`raw_send`!)
        send_plans: dict[str, list[tuple[str, bool, float, float, float, tuple[Any, ...]]]] = {}
        for ck in ch_bufs:
            cn = ch_nodes_by_key.get(ck)
            if cn is None or bool(cn.payload.get("mute", False)):
                continue
            sends = cn.payload.get("sends")
            if not isinstance(sends, list) or not sends:
                continue
            base_db = self._channel_gain_db(cn)
            base_pan = self._channel_pan(cn)
            fx_json = ch_fx_json.get(ck, "")
            clip_sig_t = tuple(ch_clip_sigs.get(ck, ()))
            for s in sends:
                tgt_id = str(s.get("target_channel_id") or "")
                if not tgt_id or tgt_id not in ch_nodes_by_id:
                    continue
                lvl_nid = s.get("level_node_id")
                if lvl_nid and str(lvl_nid) in g and g.get(str(lvl_nid)).kind == "decimal":
                    lvl = float(g.get(str(lvl_nid)).as_decimal())
                else:
                    lvl = float(Decimal(str(s.get("level", "0"))))
                if lvl <= 1e-4:
                    continue
                pre = bool(s.get("pre_fader"))
                if pre:
                    s_sig = (ck, clip_sig_t, fx_json, "pre", round(lvl, 4))
                else:
                    s_sig = (ck, clip_sig_t, fx_json, round(base_db, 2), round(base_pan, 3), round(lvl, 4))
                send_plans.setdefault(tgt_id, []).append((ck, pre, base_db, base_pan, lvl, s_sig))

        # Render Send-return channels (e.g. `ch_room`) through their own FX chain and expose as live channels
        for tgt_id, plan_items in send_plans.items():
            tgt_cn = ch_nodes_by_id.get(tgt_id)
            if tgt_cn is None or not plan_items:
                continue
            tgt_ck = str(tgt_cn.payload.get("channel_key") or tgt_cn.id)
            if tgt_ck in proc_bufs:
                continue
            tgt_mods = self._channel_fx_modules(tgt_cn)
            s_len = max(total_frames, max(len(proc_bufs[ck]) for ck, _, _, _, _, _ in plan_items))
            s_kc = collect_fx_knob_curves(auto_segs, fx_chain_id=str(tgt_cn.payload.get("fx_chain_node_id") or ""), channel_key=tgt_ck, modules=tgt_mods, num_samples=s_len, sample_rate=sr, bpm=bpm, tempo_map=tempo_map)
            send_key = ("send", tgt_id, s_len, tuple(sig for _, _, _, _, _, sig in plan_items), json.dumps(tgt_mods, sort_keys=True), auto_sig if s_kc else (), sr)
            cached_send = self._live_fx_cache.get(send_key)
            if cached_send is not None:
                s_proc = cached_send
            else:
                raw_send = np.zeros((s_len, 2), dtype=np.float32)
                for ck, pre, base_db, base_pan, lvl, _ in plan_items:
                    p_buf = proc_bufs[ck]
                    src_sig = p_buf if pre else apply_gain_and_pan(p_buf, base_db, base_pan)
                    raw_send[: len(src_sig)] += src_sig * np.float32(lvl)
                if tgt_mods:
                    s_proc, _ = process_fx_chain(raw_send, sr, tgt_mods, extend_tail=True, fx_knob_curves=s_kc or None)
                else:
                    s_proc = raw_send
                if len(self._live_fx_cache) >= 48:
                    self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
                self._live_fx_cache[send_key] = s_proc
            proc_bufs[tgt_ck] = s_proc
            max_end_frame = max(max_end_frame, len(s_proc))

        # Include linear/creative Master Bus FX (`eq3`, `room`, `delay`, `drive`, `stereo_width`, `wasm_fx`) in live preview (`BUG-044`)
        master_live_mods: list[dict[str, Any]] = []
        if board is not None:
            for mm in self._channel_fx_modules(board):
                mt = str(mm.get("type", "")).lower()
                if bool(mm.get("enabled", True)) and mt in ("eq3", "room", "delay", "drive", "stereo_width", "wasm_fx"):
                    master_live_mods.append(mm)
        if master_live_mods:
            m_fx_json = json.dumps(master_live_mods, sort_keys=True)
            for ck in list(proc_bufs.keys()):
                m_key = ("master_fx", ck, len(proc_bufs[ck]), tuple(ch_clip_sigs.get(ck, ())), ch_fx_json.get(ck, ""), m_fx_json, sr)
                cached_m = self._live_fx_cache.get(m_key)
                if cached_m is not None:
                    proc_bufs[ck] = cached_m
                else:
                    m_out, _ = process_fx_chain(proc_bufs[ck], sr, master_live_mods, extend_tail=True)
                    if len(self._live_fx_cache) >= 48:
                        self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
                    self._live_fx_cache[m_key] = m_out
                    proc_bufs[ck] = m_out
                max_end_frame = max(max_end_frame, len(proc_bufs[ck]))

        master_gain_segs = auto_segs.get(("master", "gain_db"), [])
        master_auto_mult: np.ndarray | None = None
        if master_gain_segs:
            m_base_db = self._channel_gain_db(board) if board is not None else 0.0
            m_db = evaluate_automation_samples(master_gain_segs, num_samples=max_end_frame, sample_rate=sr, bpm=bpm, lead_in_sec=0.0, default_value=m_base_db, tempo_map=tempo_map)
            master_auto_mult = np.power(10.0, (m_db - m_base_db) / 20.0).astype(np.float32)

        channels_spec: list[dict[str, Any]] = []
        for ck, buf in proc_bufs.items():
            cn = ch_nodes_by_key.get(ck)
            base_db = self._channel_gain_db(cn) if cn is not None else 0.0
            base_pan = self._channel_pan(cn) if cn is not None else 0.0
            ck_low = ck.strip().lower()

            ag_arr: np.ndarray | None = None
            ch_g_segs = auto_segs.get((ck_low, "gain_db"), [])
            if ch_g_segs:
                c_db = evaluate_automation_samples(ch_g_segs, num_samples=len(buf), sample_rate=sr, bpm=bpm, lead_in_sec=0.0, default_value=base_db, tempo_map=tempo_map)
                ag_arr = np.power(10.0, (c_db - base_db) / 20.0).astype(np.float32)
            if master_auto_mult is not None:
                m_slice = master_auto_mult[: len(buf)]
                ag_arr = m_slice if ag_arr is None else (ag_arr * m_slice).astype(np.float32)

            ap_arr: np.ndarray | None = None
            ch_p_segs = auto_segs.get((ck_low, "pan"), [])
            if ch_p_segs:
                c_pan = evaluate_automation_samples(ch_p_segs, num_samples=len(buf), sample_rate=sr, bpm=bpm, lead_in_sec=0.0, default_value=base_pan, tempo_map=tempo_map)
                ap_arr = (c_pan - base_pan).astype(np.float32)

            ch_entry: dict[str, Any] = {
                "key": ck,
                "audio": buf,
                "gain_db": base_db,
                "pan": base_pan,
                "muted": bool(cn.payload.get("mute", False)) if cn is not None else False,
                "solo": bool(cn.payload.get("solo", False)) if cn is not None else False,
            }
            if ag_arr is not None:
                ch_entry["auto_gain"] = ag_arr
            if ap_arr is not None:
                ch_entry["auto_pan"] = ap_arr
            channels_spec.append(ch_entry)
        max_end_frame = max(1, max_end_frame)
        self._tr_loop_max_frames = max_end_frame
        loop_f0, loop_f1 = self._compute_track_loop_frames(max_end_frame)
        target_frame = loop_f0
        need_seek = not preserve_position
        if preserve_position:
            cur_pos = max(0, int(self.audio.position))
            if self._live_track_sig is not None and self._live_track_sig[0] == track.id:
                old_bpm = float(self._live_track_sig[2])
                if old_bpm > 0.0 and abs(old_bpm - float(bpm)) > 1e-4:
                    cur_pos = int(round(cur_pos * (old_bpm / max(30.0, float(bpm)))))
                    need_seek = True
            if cur_pos < loop_f0 or cur_pos >= loop_f1:
                cur_pos = loop_f0
                need_seek = True
            target_frame = cur_pos

        self.audio.publish_scene(channels=channels_spec, start_frame=target_frame if need_seek else None)
        self.audio.set_loop(loop_f0, loop_f1)
        if need_seek:
            self.audio.seek(target_frame)
        sig = self._active_track_live_sig()
        self._live_track_sig = sig
        self._warm_track_sig = sig
        return True

    def _start_track_playback_worker(self, req_seq: int) -> None:
        """Prepare a cold multi-channel Track scene off the UI thread so Play shows `⏳ Loading` instantly (`BUG-038`)."""
        try:
            if req_seq != self._play_req_seq:
                return
            ok = self._sync_audio_for_track()
            with self.controller._lock:
                if req_seq != self._play_req_seq:
                    return
                if not ok:
                    if self.selected_realization_id and self.selected_realization_id in self.controller.graph:
                        rn = self.controller.graph.get(self.selected_realization_id)
                        sha = str(rn.payload.get("audio_sha256", ""))
                        if sha and self.controller.blob_store.has(sha):
                            pcm, _sr = read_audio_file(self.controller.blob_store.path_for(sha))
                            self.audio.publish_scene(channels=[{"key": "take", "audio": pcm}], start_frame=0)
                            self.audio.set_loop(0, len(pcm))
                            self._live_realization_sig = (rn.id, sha)
                            self._warm_track_sig = None
                        else:
                            self._sync_audio_for_melody()
                            self._warm_track_sig = None
                    else:
                        self._sync_audio_for_melody()
                        self._warm_track_sig = None
                if self.audio is not None:
                    self.audio.set_transport_gates(mix_enabled=True, notes_enabled=(not ok))
                    self.audio.seek(0)
                    self.audio.advancing = True
                    self.audio.playing = True
                self._play_loading = False
                self.is_playing = True
                self.status_message = "Playing"
                self.notebook.shell_policy = self._policy_for_view(self.view_mode)
                self.notebook.push_overlay("live_transport", self._build_transport_overlay().commands)
                self.notebook.push_update()
        except Exception as exc:
            print(f"[super-studio] Track playback failed: {exc}", file=sys.stderr, flush=True)
            with self.controller._lock:
                if req_seq == self._play_req_seq:
                    self._play_loading = False
                    self.is_playing = False
                    self.status_message = f"Play error: {str(exc)[:32]}"
                    self.notebook.push_toast(f"Playback failed: {exc}")
                    self.notebook.push_update()

    def _start_playback(self, *, mode: str = "melody") -> None:
        self._play_req_seq += 1
        req_seq = self._play_req_seq
        self._play_loading = False
        self.play_mode = mode
        self._live_melody_sig = None
        self._live_track_sig = None
        self._live_score_sig = None
        self._live_realization_sig = None
        if self.audio is not None:
            if mode == "track":
                tsig = self._active_track_live_sig()
                # Fast-path (< 1 ms): track scene is already warm in Gestate C memory!
                if tsig is not None and self._warm_track_sig == tsig:
                    self._push_mixer_controls_to_live_audio()
                    self.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
                    self.audio.seek(0)
                    self.audio.advancing = True
                    self.audio.playing = True
                    self._live_track_sig = tsig
                    self.is_playing = True
                    self._sync_shell_policy()
                    self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())
                    return
                # Interactive desktop mode: show `⏳ Loading` immediately and prepare off-thread (`BUG-038`)
                if self._meter_thread is not None:
                    self._play_loading = True
                    self.is_playing = False
                    self.status_message = "Loading..."
                    threading.Thread(
                        target=self._start_track_playback_worker,
                        args=(req_seq,),
                        name="super-studio-track-play-prep",
                        daemon=True,
                    ).start()
                    return
                if not self._sync_audio_for_track():
                    # Fall back to active realization or melody if track has no placed clips yet
                    self._warm_track_sig = None
                    if self.selected_realization_id and self.selected_realization_id in self.controller.graph:
                        rn = self.controller.graph.get(self.selected_realization_id)
                        sha = str(rn.payload.get("audio_sha256", ""))
                        if sha and self.controller.blob_store.has(sha):
                            pcm, _sr = read_audio_file(self.controller.blob_store.path_for(sha))
                            self.audio.publish_scene(channels=[{"key": "take", "audio": pcm}], start_frame=0)
                            self.audio.set_loop(0, len(pcm))
                            self._live_realization_sig = (rn.id, sha)
                        else:
                            self._sync_audio_for_melody()
                    else:
                        self._sync_audio_for_melody()
            elif mode == "score":
                self._warm_track_sig = None
                if not self._sync_audio_for_score():
                    self._sync_audio_for_melody()
            elif mode == "realization" and self.selected_realization_id:
                self._warm_track_sig = None
                rn = self.controller.graph.get(self.selected_realization_id)
                sha = str(rn.payload.get("audio_sha256", ""))
                if sha and self.controller.blob_store.has(sha):
                    wav_path = self.controller.blob_store.path_for(sha)
                    pcm, _sr = read_audio_file(wav_path)
                    pv_spec = self._build_preview_fx_spec()
                    pv_sig = pv_spec["sig"] if pv_spec is not None else ()
                    pub_len = self._publish_preview_audio(pcm, fallback_key="take", start_frame=0)
                    self.audio.set_loop(0, max(1, pub_len))
                    self._live_realization_sig = (rn.id, sha, pv_sig)
                else:
                    self._sync_audio_for_melody()
            else:
                self._warm_track_sig = None
                self._sync_audio_for_melody()
            self.audio.set_transport_gates(mix_enabled=True, notes_enabled=(mode == "melody"))
            self.audio.seek(0)
            self.audio.advancing = True
            self.audio.playing = True
        self.is_playing = True
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())

    def _audition_audio_path(self, audio_path: str | Path) -> bool:
        """Play a WAV/FLAC reference clip immediately through Gestate `LiveAudioEngine`."""
        p = Path(str(audio_path)).expanduser()
        if not p.is_file():
            self.status_message = "Ref audio not found"
            return False
        if self.audio is not None:
            self._warm_track_sig = None
            pcm, _sr = read_audio_file(p)
            self.audio.publish_scene(channels=[{"key": "voice_ref", "audio": pcm}], start_frame=0)
            self.audio.set_transport_gates(mix_enabled=True, notes_enabled=True)
            self.audio.set_loop(0, len(pcm))
            self.audio.seek(0)
            self.audio.advancing = True
            self.audio.playing = True
        self.play_mode = "realization"
        self.is_playing = True
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())
        return True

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
        self.is_playing = False
        self._live_melody_sig = None
        self._live_track_sig = None
        self._live_score_sig = None
        self._live_realization_sig = None
        if self.audio is not None:
            self.audio.advancing = False
            self.audio.seek(0)
            if was_track:
                # Gate stem & note playback cleanly in C (< 1 us) while keeping the warm Track scene ready!
                self.audio.set_transport_gates(mix_enabled=False, notes_enabled=False)
            else:
                self._warm_track_sig = None
                self.audio.publish_scene(channels=[], notes=[], start_frame=0)
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_transport", [])

    def step_playback_headless(self, frames: int = 12000) -> dict[str, Any]:
        """Advance `LiveAudioEngine` deterministically in headless tests and return meter snapshot."""
        if self.audio is None:
            return {"position_sec": 0.0, "master_peak": 0.0}
        _ = self.audio.fill(frames)
        return self.audio.poll_meters()

    def _build_transport_overlay(self, meters: Mapping[str, Any] | None = None) -> Any:
        ov = self.gesso.ScreenCanvas()
        m = dict(meters) if meters is not None else (self.audio.poll_meters() if self.audio else {})
        peak = max(0.0, min(1.0, float(m.get("master_peak", 0.0))))
        aud_pair = m.get("audition_peak") or (0.0, 0.0)
        aud_lv = max(float(aud_pair[0]), float(aud_pair[1])) if isinstance(aud_pair, (list, tuple)) and len(aud_pair) >= 2 else 0.0
        if not self.is_playing and peak <= 0.005 and aud_lv <= 0.005:
            return ov
        pos_sec = float(m.get("position_sec", 0.0))
        bpm = self._get_bpm()
        tm_live = getattr(self, "_live_track_tempo_map", None) if self.play_mode == "track" else None
        beat = tm_live.sec_to_beat(pos_sec) if (tm_live is not None and not tm_live.is_constant) else (pos_sec * bpm / 60.0)

        # BUG-026 + BUG-057 fix: scope vertical cyan playhead strictly to the active editor AND matching `play_mode`!
        focal = self._focal_node()
        if self.is_playing and self.view_mode == "lab" and self.play_mode in ("melody", "realization") and self._lab_board_out is not None:
            bout = self._lab_board_out
            hx = bout.grid_x + (beat - bout.left_beat) * bout.px_per_beat
            if bout.grid_x <= hx <= bout.grid_x + bout.grid_w:
                ov.rounded_rect(
                    hx - 1.5,
                    bout.grid_y,
                    3.0,
                    bout.grid_h,
                    fill=self.gesso.Color.from_hex(0x22D3EE),
                )
        elif self.view_mode == "editor" and focal is not None:
            if self.is_playing and focal.kind == "phrase" and self.play_mode in ("melody", "realization"):
                if self.phrase_view_mode == "steps":
                    gx, gy, gw, gh = self._step_grid_rect
                    ts = self._phrase_time_sig(focal)
                    bpb = beats_per_bar(ts)
                    n_steps = steps_per_bar(ts)
                    cur_bar = int(beat // max(0.25, bpb))
                    if cur_bar == self.step_bar_idx and gw > 16.0:
                        step_idx = int((beat - cur_bar * bpb) / 0.25)
                        if 0 <= step_idx < n_steps:
                            cw_step = gw / float(n_steps)
                            ov.rounded_rect(
                                gx + step_idx * cw_step + 1.0,
                                gy,
                                max(4.0, cw_step - 2.0),
                                gh,
                                corner_radius=4.0,
                                fill=self.gesso.Color(34, 211, 238, 42),
                                border_width=1.5,
                                border_color=self.gesso.Color.from_hex(0x22D3EE),
                            )
                elif self.phrase_view_mode == "score" and self._phrase_score_out is not None:
                    px, py, pw, ph = self._pr_rect
                    sout = self._phrase_score_out
                    hx = sout.beat_to_x(beat)
                    if sout.measure_x0 <= hx <= sout.measure_x0 + sout.measure_w:
                        ov.rounded_rect(
                            hx - 1.5,
                            py + PR_HEADER_H,
                            3.0,
                            max(40.0, ph - PR_HEADER_H - PR_HSCROLL_H - 18.0),
                            fill=self.gesso.Color.from_hex(0x22D3EE),
                        )
                else:
                    px, py, pw, ph = self._pr_rect
                    grid_x = px + KEY_RAIL_W
                    grid_w = max(40.0, pw - KEY_RAIL_W)
                    pr_beat = beat - (self._phrase_lead_beats(focal) if self.play_mode == "melody" else 0.0)
                    hx = grid_x + (pr_beat - self.pr_left_beat) * self.pr_px_per_beat
                    if grid_x <= hx <= grid_x + grid_w:
                        ov.rounded_rect(
                            hx - 1.5,
                            py + PR_HEADER_H + PR_RULER_H,
                            3.0,
                            self._pr_grid_h(),
                            fill=self.gesso.Color.from_hex(0x22D3EE),
                        )
            elif self.is_playing and focal.kind == "score" and self.play_mode == "score":
                sx, sy, sw, sh = self._sc_rect
                mx0 = self._sc_shared_measure_x0
                mw = self._sc_shared_measure_w
                hx = mx0 + (beat - self.sc_left_beat) * self.sc_px_per_beat
                if mx0 <= hx <= mx0 + mw:
                    ov.rounded_rect(
                        hx - 1.5,
                        sy + 2.0,
                        3.0,
                        max(40.0, sh - SC_HSCROLL_H - 4.0),
                        fill=self.gesso.Color.from_hex(0x22D3EE),
                    )
            elif self.is_playing and focal.kind == "track" and self.play_mode == "track":
                tx, ty, tw, th = self._tr_rect
                grid_x = tx + TR_LANE_W
                grid_w = max(40.0, tw - TR_LANE_W)
                hx = grid_x + (beat - self.tr_left_beat) * self.tr_px_per_beat
                if grid_x <= hx <= grid_x + grid_w:
                    ov.rounded_rect(
                        hx - 1.5,
                        ty + TR_HEADER_H,
                        3.0,
                        max(40.0, th - TR_HEADER_H - TR_HSCROLL_H),
                        fill=self.gesso.Color.from_hex(0x22D3EE),
                    )
            elif focal.kind in ("mix_board", "mix_channel", "fx_chain"):
                ch_peaks = m.get("channel_peaks") or {}
                for ch_key, (mx, my, mw, mh) in self._mixer_meter_rects.items():
                    if ch_key == "__master__":
                        lv = max(peak, aud_lv)
                    elif ch_key.strip().lower() == "preview":
                        pair = ch_peaks.get(ch_key) or ch_peaks.get("preview")
                        ch_lv = max(float(pair[0]), float(pair[1])) if isinstance(pair, (list, tuple)) and len(pair) >= 2 else 0.0
                        lv = max(ch_lv, aud_lv)
                    else:
                        pair = ch_peaks.get(ch_key)
                        lv = max(float(pair[0]), float(pair[1])) if isinstance(pair, (list, tuple)) and len(pair) >= 2 else 0.0
                    lv = max(0.0, min(1.0, lv))
                    if lv > 0.005:
                        fh = max(2.0, (mh - 2.0) * lv)
                        bar_col = 0xEF4444 if lv > 0.92 else (0x2DD4BF if ch_key.strip().lower() == "preview" else 0x22C55E)
                        ov.rounded_rect(
                            mx + 1.0, my + mh - 1.0 - fh, max(2.0, mw - 2.0), fh, corner_radius=2.0,
                            fill=self.gesso.Color.from_hex(bar_col),
                        )

        # Zen Mode Pinned Track Scrubber playhead (`SPEC-046`)
        if self.is_playing and self.zen_mode and self.play_mode == "track" and self._zen_scrub_rect[2] > 10.0:
            zx, zy, zw, zh = self._zen_scrub_rect
            ptr = self._pinned_track()
            tot_b = max(4.0, self._tr_total_beats(ptr)) if ptr is not None else 16.0
            frac = max(0.0, min(1.0, beat / tot_b))
            hx = zx + frac * zw
            ov.rounded_rect(hx - 1.5, zy + 2.0, 3.0, zh - 4.0, fill=self.gesso.Color.from_hex(0x22D3EE))

        vw, _vh = self._logical_viewport()
        meter_x = min(vw - 296.0, 816.0)
        ov.rounded_rect(
            meter_x, 15.0, 74.0, 14.0, corner_radius=4.0,
            fill=self.gesso.Color.from_hex(0x0F172A),
            border_width=1.0,
            border_color=self.gesso.Color.from_hex(0x334155),
        )
        top_lv = max(peak, aud_lv)
        fill_w = max(2.0, 70.0 * top_lv)
        ov.rounded_rect(
            meter_x + 2.0, 17.0, fill_w, 10.0, corner_radius=3.0,
            fill=self.gesso.Color.from_hex(0xEF4444 if top_lv > 0.92 else 0x22C55E),
        )
        return ov

    def _build_render_overlay(self, now: float | None = None) -> Any:
        """Animated live progress bar & elapsed timer shown while an async render is running."""
        ov = self.gesso.ScreenCanvas()
        if not self.render_busy:
            return ov
        C = self.gesso.Color
        t = time.monotonic() if now is None else float(now)
        elapsed = max(0.0, t - self._render_started_at)
        phase = (elapsed * 0.55) % 1.0
        # Zen Mode Pinned Track Scrubber playhead (`SPEC-046`)
        if self.zen_mode and self.play_mode == "track" and self._zen_scrub_rect[2] > 10.0:
            zx, zy, zw, zh = self._zen_scrub_rect
            ptr = self._pinned_track()
            tot_b = max(4.0, self._tr_total_beats(ptr)) if ptr is not None else 16.0
            frac = max(0.0, min(1.0, beat / tot_b))
            hx = zx + frac * zw
            ov.rounded_rect(hx - 1.5, zy + 2.0, 3.0, zh - 4.0, fill=self.gesso.Color.from_hex(0x22D3EE))

        vw, _vh = self._logical_viewport()

        # 1. Persistent Topbar animated rendering pill (cleanly to the right of `● Rec` at x=812..886!)
        pill_x = 894.0
        pill_w = max(136.0, min(230.0, vw - pill_x - 216.0))
        ov.rounded_rect(
            pill_x, 11.0, pill_w, 28.0, corner_radius=6.0,
            fill=C.from_hex(0x1E1535), border_width=1.2, border_color=C.from_hex(0xA855F7),
        )
        # Animated sweeping progress bar inside bottom of pill
        bar_w = max(24.0, (pill_w - 12.0) * 0.34)
        bar_x = pill_x + 6.0 + (pill_w - 12.0 - bar_w) * (0.5 - 0.5 * math.cos(phase * 2.0 * math.pi))
        ov.rounded_rect(
            bar_x, 33.0, bar_w, 3.0, corner_radius=2.0,
            fill=C.from_hex(0x38BDF8),
        )
        desc = self._render_job_desc[:12]
        with self._q_lock:
            q_rem = len(self._queued_node_ids)
        q_suf = f" +{q_rem}q" if q_rem > 0 else ""
        ov.text(
            pill_x + 7.0, 16.0,
            f"RENDER {elapsed:.1f}s · {desc}{q_suf}",
            font_size=9.5, mono=True, bold=True, color=C.from_hex(0xE9D5FF),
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
            if job.get("kind") == "recompute_node":
                self._execute_node_job(str(job["node_id"]))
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
        self._sync_shell_policy()
        self.notebook.push_overlay("live_render", self._build_render_overlay().commands)
        self._push_notebook_update()

        try:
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
                self.notebook.push_overlay("live_render", [])
            else:
                self.notebook.push_overlay("live_render", self._build_render_overlay().commands)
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
                    self.notebook.push_overlay("live_render", [])
                else:
                    self.notebook.ctx.patch_overlay("live_render", [])

    # --- Piano Roll Coordinate Mapping ---

    def _pr_geometry(self, vw: float, vh: float) -> tuple[float, float, float, float]:
        cx, cw = self._content_bounds(vw)
        right_w = max(296.0, min(360.0, cw * 0.31))
        pr_x = cx
        pr_y = 124.0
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
        grid_w = max(40.0, pw - KEY_RAIL_W)
        return grid_w / max(12.0, self.pr_px_per_beat)

    def _pr_max_left_beat(self) -> float:
        return max(self._pr_min_beat(), self._pr_total_beats() - self._pr_visible_beats())

    def _set_pr_left_beat(self, val: float) -> None:
        self.pr_left_beat = max(self._pr_min_beat(), min(self._pr_max_left_beat(), float(val)))

    def _hscroll_from_local_x(self, lx: float) -> None:
        _px, _py, pw, _ph = self._pr_rect
        grid_w = max(40.0, pw - KEY_RAIL_W)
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
        """Return short drum labels `{midi: name}` when the active Voice uses a drum WASM cartridge (`SPEC-041`)."""
        wv = self._active_wasm_voice()
        if wv is None:
            return {}
        _v, cart = wv
        raw_dm = getattr(cart, "drum_map", None)
        if not isinstance(raw_dm, Mapping) or not raw_dm:
            return {}
        short_aliases = {
            "Closed Hat": "ClHat",
            "Open Hat": "OpHat",
            "Mid Tom": "Tom",
            "Tambourine": "Tamb",
        }
        out: dict[int, str] = {}
        for k, val in raw_dm.items():
            try:
                mp = int(k)
            except (TypeError, ValueError):
                continue
            lbl = str(val).strip()
            out[mp] = short_aliases.get(lbl, lbl[:6])
        return out

    def _snap(self, beat: float, phrase: Node | None = None) -> float:
        p = phrase if phrase is not None else self._active_phrase()
        rg = self._active_rhythm_grid(p)
        if rg is not None and p is not None and beat >= 0.0:
            ts = self._phrase_time_sig(p)
            bpb = beats_per_bar(ts)
            tb = max(bpb, float(p.payload.get("length_bars", 4.0)) * bpb)
            return snap_beat_to_grid(rg, beat, total_beats=tb, beats_per_bar=bpb, mode="nearest")
        s = max(0.0625, self.snap_beats)
        min_b = -self._phrase_lead_beats(p) if p is not None else self._pr_min_beat()
        return max(min_b, round(beat / s) * s)

    def _cell_dur(self, beat: float, phrase: Node | None = None) -> float:
        p = phrase if phrase is not None else self._active_phrase()
        rg = self._active_rhythm_grid(p)
        if rg is not None and p is not None and beat >= 0.0:
            ts = self._phrase_time_sig(p)
            bpb = beats_per_bar(ts)
            tb = max(bpb, float(p.payload.get("length_bars", 4.0)) * bpb)
            return round(max(0.0625, cell_at_beat(rg, beat, total_beats=tb, beats_per_bar=bpb).dur), 4)
        return max(self.snap_beats, 0.5)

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

