"""Live Track playback sync, FX/Send prep & transport start mixin (`WRK-107`)."""
from __future__ import annotations

import hashlib

from engine.mixer_dsp import extract_trimmed_faded_clip_segment, has_fx_knob_curves
from engine.runner_mix import _auto_wasm_cache_get, _auto_wasm_cache_put
from .shared import *  # noqa: F401,F403


class GessoAudioTrackMixin:
    def _sync_audio_for_track(self, *, preserve_position: bool = False, start_frame_override: int | None = None) -> bool:
        """Publish all Track clips onto Gestate `LiveAudioEngine` channels with FX chains, Sends & live Mixer settings."""
        if self.audio is None:
            return False
        track = self._playback_track()
        if track is None:
            return False
        built_tsig = self._active_track_live_sig()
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
            self._sync_live_master_dynamics(board)
            for cid in board.payload.get("channel_ids") or ():
                if str(cid) in g:
                    cn = g.get(str(cid))
                    ch_nodes_by_id[cn.id] = cn
                    ck = str(cn.payload.get("channel_key") or cn.id)
                    ch_nodes_by_key[ck] = cn

        # Live Multi-Lane Score Draft Injection (`SPEC-062` / `WRK-069`)
        draft_plan = self._active_score_draft_plan(track)
        excl_tids = draft_plan["exclude_track_ids"] if draft_plan is not None else None
        self._sc_draft_active_anchor_beat = float(draft_plan["primary_beat"]) if draft_plan is not None else None

        # Flatten nested tracks recursively (matching offline `render_track_against_mixer` 1:1!)
        try:
            flat_clips, flat_autos = self.controller.runner.flatten_track(
                g, track.id, lane_overrides=self._tr_derived_lane_ms, exclude_track_ids=excl_tids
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
        auto_sig = tuple(
            (
                k,
                tuple(
                    (
                        round(s, 3),
                        round(d, 3),
                        tuple((round(float(pt.get("beat", 0.0)), 4), round(float(pt.get("value", 0.0)), 4), str(pt.get("interp", "linear"))) for pt in p),
                    )
                    for s, d, p in v
                ),
            )
            for k, v in sorted(auto_segs.items())
        )
        need_wasm_re = (not tempo_map.is_constant) or any(pr.startswith("knob.") for _c, pr in auto_segs)

        # Batch-synthesize any tempo-mapped or knob-automated WASM clips in parallel with RAM+disk caching (`BUG-068`)
        auto_wasm_batch: dict[int, tuple[np.ndarray, str]] = {}
        if need_wasm_re:
            batch_items: list[tuple[int, Node, str, float]] = []
            for idx_cl, cl in enumerate(flat_clips):
                src_id = str(cl.get("realization_id") or "")
                if src_id in g and g.get(src_id).kind == "realization":
                    batch_items.append(
                        (idx_cl, g.get(src_id), str(cl.get("channel") or "main"), float(cl.get("start_beat", 0.0) or 0.0))
                    )
            if batch_items:
                auto_wasm_batch = self.controller.runner.batch_render_automated_wasm_clips(
                    g,
                    batch_items,
                    auto_by_target=auto_segs,
                    bpm=bpm,
                    sample_rate=sr,
                    tempo_map=tempo_map,
                    skip_eval=True,
                )

        ph_plan = self._active_phrase_draft_plan(track)
        excl_rids = ph_plan["exclude_realization_ids"] if ph_plan is not None else frozenset()
        ch_bufs: dict[str, np.ndarray] = {}
        ch_clip_sigs: dict[str, list[tuple[Any, ...]]] = {}
        max_end_frame = total_frames
        for idx_cl, cl in enumerate(flat_clips):
            if cl.get("clip_kind") == "draft_phrase":
                pid_d = str(cl.get("phrase_id") or "")
                if pid_d not in g or g.get(pid_d).kind != "phrase":
                    continue
                vid_d = str(cl.get("voice_id") or "")
                vn_d = g.get(vid_d) if (vid_d in g and g.get(vid_d).kind == "voice") else None
                pcm, lead_in_s, d_sig = self._synthesize_draft_phrase_pcm(g.get(pid_d), vn_d, bpm=bpm, sr=sr)
                sha = repr(d_sig)
                clip_tail_s = 0.0
            else:
                src_id = str(cl.get("realization_id") or "")
                if src_id in excl_rids or src_id not in g or g.get(src_id).kind != "realization":
                    continue
                src = g.get(src_id)
                sha = str(src.payload.get("audio_sha256", ""))
                auto_hit = auto_wasm_batch.get(idx_cl)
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
                clip_tail_s = float(Decimal(str(src.payload.get("tail_sec", "0"))))
                lead_in_s = float(Decimal(str(src.payload.get("lead_in_sec", "0"))))
            trim_start_s = float(cl.get("trim_start_sec", 0.0) or 0.0)
            raw_te = cl.get("trim_end_sec")
            clip_gdb = float(cl.get("gain_db", 0.0) or 0.0)
            seg, fade_in_s, fade_out_s = extract_trimmed_faded_clip_segment(
                pcm,
                sr,
                trim_start_sec=trim_start_s,
                trim_end_sec=float(raw_te) if raw_te is not None else None,
                fade_in_sec=float(cl["fade_in_sec"]) if cl.get("fade_in_sec") is not None else None,
                fade_out_sec=float(cl["fade_out_sec"]) if cl.get("fade_out_sec") is not None else None,
                gain_db=clip_gdb,
                clip_tail_sec=clip_tail_s,
            )
            if len(seg) == 0:
                continue
            eff_lead = max(0.0, lead_in_s - trim_start_s)
            cl_sb = float(cl.get("start_beat", 0.0) or 0.0)
            if not tempo_map.is_constant:
                beat_s = tempo_map.beat_to_sec(max(0.0, cl_sb)) + min(0.0, cl_sb) * sec_per_beat
            else:
                beat_s = cl_sb * sec_per_beat
            start_s = beat_s - eff_lead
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
            ch_clip_sigs.setdefault(ck, []).append((
                sha, start_f, len(seg), round(trim_start_s, 4), round(fade_in_s, 4), round(fade_out_s, 4), round(clip_gdb, 3)
            ))

        # Inject live Score draft staves, Phrase-in-Track substitutions & Chord Lane audition (`SPEC-062` / `SPEC-063` / `SPEC-088`)
        max_end_frame, total_frames = self._inject_live_draft_buffers(
            track=track,
            draft_plan=draft_plan,
            ph_plan=ph_plan,
            ch_bufs=ch_bufs,
            ch_clip_sigs=ch_clip_sigs,
            bpm=bpm,
            sr=sr,
            sec_per_beat=sec_per_beat,
            tempo_map=tempo_map,
            max_end_frame=max_end_frame,
            total_frames=total_frames,
        )

        if not ch_bufs:
            if preserve_position:
                cur_pos = max(0, int(self.audio.position)) % max(1, total_frames)
                self.audio.publish_scene(channels=[], notes=[], start_frame=cur_pos)
                self.audio.set_loop(0, max(1, total_frames))
                self.audio.seek(cur_pos)
                self._live_track_sig = built_tsig
                if self._active_track_live_sig() != built_tsig:
                    self._live_audio_sync_dirty, self._live_audio_sync_at = True, 0.0
                return True
            return False

        # Pad FX/send/master-FX channels to the Track's full `total_frames` (`BUG-062`) so adding bars (`+b`)
        # lets Tape Loop / Tape Memory 5s / Delay / Reverb ring out across the full extended arrangement!
        has_master_live_fx = board is not None and any(
            bool(mm.get("enabled", True)) and str(mm.get("type", "")).lower() in ("hpf", "eq3", "room", "delay", "drive", "stereo_width", "wasm_fx")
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
                    sc_key = str(mod.get("sidechain_channel_key") or "").strip().lower()
                    matched_ck = next((k for k in ch_bufs if k.strip().lower() == sc_key), None) if (sc_key and f"key:{sc_key}" not in sc_bufs) else None
                    if matched_ck is not None:
                        sc_bufs[f"key:{sc_key}"] = ch_bufs[matched_ck]
                        sc_sig_parts.append((f"key:{sc_key}", f"ch:{matched_ck}:{tuple(ch_clip_sigs.get(matched_ck, ()))}"))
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
                has_fx_kc = has_fx_knob_curves(auto_segs, fx_chain_id=fx_cid, channel_key=ck, modules=mods)
                has_wasm_mod = any(m.get("enabled", True) and str(m.get("type", "")).lower() == "wasm_fx" for m in mods)
                fx_key = ("ch", ck, len(raw_buf), tuple(ch_clip_sigs.get(ck, ())), fx_json, tuple(sc_sig_parts), auto_sig if has_fx_kc else (), sr)
                fx_disk_key = hashlib.sha256(repr(("live_fx_v1", fx_key)).encode("utf-8")).hexdigest() if has_wasm_mod else ""
                cached = self._live_fx_cache.get(fx_key)
                if cached is None and fx_disk_key:
                    cached = _auto_wasm_cache_get(fx_disk_key)
                if cached is not None:
                    if fx_key not in self._live_fx_cache:
                        if len(self._live_fx_cache) >= 48:
                            self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
                        self._live_fx_cache[fx_key] = cached
                    proc_bufs[ck] = cached
                    max_end_frame = max(max_end_frame, len(cached))
                else:
                    fx_kc = collect_fx_knob_curves(auto_segs, fx_chain_id=fx_cid, channel_key=ck, modules=mods, num_samples=len(raw_buf), sample_rate=sr, bpm=bpm, tempo_map=tempo_map) if has_fx_kc else {}
                    fx_jobs.append((ck, raw_buf, mods, sc_bufs, fx_kc, fx_key, fx_disk_key))
            else:
                proc_bufs[ck] = raw_buf
                max_end_frame = max(max_end_frame, len(raw_buf))

        if len(fx_jobs) == 1:
            ck, raw_buf, mods, sc_bufs, fx_kc, fx_key, fx_disk_key = fx_jobs[0]
            p_buf, _ = process_fx_chain(raw_buf, sr, mods, extend_tail=True, sidechain_buffers=sc_bufs, fx_knob_curves=fx_kc or None)
            if fx_disk_key:
                _auto_wasm_cache_put(fx_disk_key, p_buf)
            if len(self._live_fx_cache) >= 48:
                self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
            self._live_fx_cache[fx_key] = p_buf
            proc_bufs[ck] = p_buf
            max_end_frame = max(max_end_frame, len(p_buf))
        elif len(fx_jobs) > 1:
            def _run_ch_fx(job: tuple[Any, ...]) -> tuple[str, tuple[Any, ...], np.ndarray]:
                j_ck, j_raw, j_mods, j_sc, j_kc, j_key, j_dkey = job
                j_out, _ = process_fx_chain(j_raw, sr, j_mods, extend_tail=True, sidechain_buffers=j_sc, fx_knob_curves=j_kc or None)
                if j_dkey:
                    _auto_wasm_cache_put(j_dkey, j_out)
                return j_ck, j_key, j_out

            with ThreadPoolExecutor(max_workers=min(8, len(fx_jobs))) as pool:
                for j_ck, j_key, j_out in pool.map(_run_ch_fx, fx_jobs):
                    if len(self._live_fx_cache) >= 48:
                        self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
                    self._live_fx_cache[j_key] = j_out
                    proc_bufs[j_ck] = j_out
                    max_end_frame = max(max_end_frame, len(j_out))

        board_muted = {str(c).strip() for c in (board.payload.get("muted_channel_ids") or ()) if str(c).strip()} if board is not None else set()
        # Plan channel Sends (including `send.<id>` + post-fader `gain_db`/`pan` automation, `SPEC-089`)
        send_plans: dict[str, list[tuple[str, bool, float, float, float, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], tuple[Any, ...]]]] = {}
        for ck in ch_bufs:
            cn = ch_nodes_by_key.get(ck)
            if cn is None or bool(cn.payload.get("mute", False)) or (cn.id in board_muted):
                continue
            sends = cn.payload.get("sends")
            if not isinstance(sends, list) or not sends:
                continue
            base_db = self._channel_gain_db(cn)
            base_pan = self._channel_pan(cn)
            fx_json = ch_fx_json.get(ck, "")
            clip_sig_t = tuple(ch_clip_sigs.get(ck, ()))
            ck_low = ck.strip().lower()
            ch_g_segs = auto_segs.get((ck_low, "gain_db"), [])
            ch_p_segs = auto_segs.get((ck_low, "pan"), [])
            for s in sends:
                tgt_id = str(s.get("target_channel_id") or "")
                if not tgt_id or tgt_id not in ch_nodes_by_id:
                    continue
                lvl_nid = s.get("level_node_id")
                lvl = float(g.get(str(lvl_nid)).as_decimal()) if (lvl_nid and str(lvl_nid) in g and g.get(str(lvl_nid)).kind == "decimal") else float(Decimal(str(s.get("level", "0"))))
                tgt_ck_s = str(ch_nodes_by_id[tgt_id].payload.get("channel_key") or tgt_id)
                s_segs = resolve_send_auto_segments(auto_segs, ck_low, str(s.get("send_id") or ""), tgt_ck_s)
                if lvl <= 1e-4 and not s_segs:
                    continue
                pre = bool(s.get("pre_fader"))
                s_sig = (ck, clip_sig_t, fx_json, "pre" if pre else (round(base_db, 2), round(base_pan, 3), send_auto_cache_sig(ch_g_segs), send_auto_cache_sig(ch_p_segs)), round(lvl, 4), send_auto_cache_sig(s_segs))
                send_plans.setdefault(tgt_id, []).append((ck, pre, base_db, base_pan, lvl, s_segs, ch_g_segs, ch_p_segs, s_sig))

        # Render Send-return channels (e.g. `ch_room`) through their own FX chain and expose as live channels
        send_sigs_by_ck: dict[str, tuple[Any, ...]] = {}
        for tgt_id, plan_items in send_plans.items():
            tgt_cn = ch_nodes_by_id.get(tgt_id)
            if tgt_cn is None or not plan_items:
                continue
            tgt_ck = str(tgt_cn.payload.get("channel_key") or tgt_cn.id)
            if tgt_ck in proc_bufs:
                continue
            tgt_mods = self._channel_fx_modules(tgt_cn)
            s_len = max(total_frames, max(len(proc_bufs[it[0]]) for it in plan_items))
            s_cid = str(tgt_cn.payload.get("fx_chain_node_id") or "")
            has_s_kc = has_fx_knob_curves(auto_segs, fx_chain_id=s_cid, channel_key=tgt_ck, modules=tgt_mods)
            has_s_wasm = any(m.get("enabled", True) and str(m.get("type", "")).lower() == "wasm_fx" for m in tgt_mods)
            send_key = ("send", tgt_id, s_len, tuple(it[-1] for it in plan_items), json.dumps(tgt_mods, sort_keys=True), auto_sig if has_s_kc else (), sr)
            send_dkey = hashlib.sha256(repr(("live_fx_v1", send_key)).encode("utf-8")).hexdigest() if has_s_wasm else ""
            cached_send = self._live_fx_cache.get(send_key)
            if cached_send is None and send_dkey:
                cached_send = _auto_wasm_cache_get(send_dkey)
            if cached_send is not None:
                if send_key not in self._live_fx_cache:
                    if len(self._live_fx_cache) >= 48:
                        self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
                    self._live_fx_cache[send_key] = cached_send
                s_proc = cached_send
            else:
                s_kc = collect_fx_knob_curves(auto_segs, fx_chain_id=s_cid, channel_key=tgt_ck, modules=tgt_mods, num_samples=s_len, sample_rate=sr, bpm=bpm, tempo_map=tempo_map) if has_s_kc else {}
                raw_send = np.zeros((s_len, 2), dtype=np.float32)
                for ck, pre, base_db, base_pan, lvl, s_segs, ch_g_segs, ch_p_segs, _ in plan_items:
                    fed = render_send_feed(proc_bufs[ck], base_level=lvl, send_segs=s_segs, sample_rate=sr, bpm=bpm, tempo_map=tempo_map, apply_post_fader=not pre, base_gain_db=base_db, base_pan=base_pan, gain_segs=ch_g_segs, pan_segs=ch_p_segs)
                    if fed is not None:
                        raw_send[: len(fed)] += fed
                s_proc = process_fx_chain(raw_send, sr, tgt_mods, extend_tail=True, fx_knob_curves=s_kc or None)[0] if tgt_mods else raw_send
                if send_dkey:
                    _auto_wasm_cache_put(send_dkey, s_proc)
                if len(self._live_fx_cache) >= 48:
                    self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
                self._live_fx_cache[send_key] = s_proc
            proc_bufs[tgt_ck] = s_proc
            send_sigs_by_ck[tgt_ck] = send_key
            max_end_frame = max(max_end_frame, len(s_proc))

        # Include linear/creative Master Bus FX (`hpf`, `eq3`, `room`, `delay`, `drive`, `stereo_width`, `wasm_fx`) in live preview (`BUG-044` / `BUG-124`)
        master_live_mods: list[dict[str, Any]] = []
        if board is not None:
            for mm in self._channel_fx_modules(board):
                mt = str(mm.get("type", "")).lower()
                if bool(mm.get("enabled", True)) and mt in ("hpf", "eq3", "room", "delay", "drive", "stereo_width", "wasm_fx"):
                    master_live_mods.append(mm)
        if master_live_mods:
            m_fx_json = json.dumps(master_live_mods, sort_keys=True)
            for ck in list(proc_bufs.keys()):
                m_key = ("master_fx", ck, len(proc_bufs[ck]), tuple(ch_clip_sigs.get(ck, ())), send_sigs_by_ck.get(ck, ()), ch_fx_json.get(ck, ""), m_fx_json, sr)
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
                "muted": (bool(cn.payload.get("mute", False)) or (cn.id in board_muted)) if cn is not None else False,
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
        if start_frame_override is not None:
            target_frame = max(loop_f0, min(max(loop_f0, loop_f1 - 1), int(start_frame_override)))
            need_seek = True
        elif preserve_position:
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
        self._push_mixer_controls_to_live_audio()
        self.audio.set_loop(loop_f0, loop_f1)
        if need_seek:
            self.audio.seek(target_frame)
        self._live_track_sig = built_tsig
        self._warm_track_sig = built_tsig
        self._warm_melody_sig = None
        if self._active_track_live_sig() != built_tsig:
            self._live_audio_sync_dirty, self._live_audio_sync_at = True, 0.0
        return True

    def _track_cursor_start_frame(self) -> int:
        """Convert Track cursor beat (`_tr_cursor_beat`) to sample frame honoring TempoMap (`WRK-111`)."""
        cur_b = getattr(self, "_tr_cursor_beat", None)
        if cur_b is None or float(cur_b) <= 1e-4 or self.audio is None:
            return 0
        sr = self.audio.sample_rate
        tm = getattr(self, "_live_track_tempo_map", None)
        if tm is not None and not getattr(tm, "is_constant", True):
            sec = float(tm.beat_to_sec(float(cur_b)))
        else:
            sec = float(cur_b) * (60.0 / max(30.0, float(self._get_bpm())))
        return max(0, int(round(sec * sr)))

    def _start_track_playback_worker(self, req_seq: int, start_frame: int = 0, use_cursor: bool = False) -> None:
        """Prepare a cold multi-channel Track scene off the UI thread so Play shows `⏳ Loading` instantly (`BUG-038`)."""
        try:
            if req_seq != self._play_req_seq:
                return
            init_sf = self._track_cursor_start_frame() if (use_cursor and start_frame <= 0) else start_frame
            ok = self._sync_audio_for_track(start_frame_override=init_sf if init_sf > 0 else None)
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
                    eff_sf = self._track_cursor_start_frame() if (ok and use_cursor and start_frame <= 0) else start_frame
                    target_f = self._apply_track_start_loop(eff_sf) if ok else 0
                    self.audio.set_transport_gates(mix_enabled=True, notes_enabled=(not ok))
                    self.audio.advancing = True
                    self.audio.seek(target_f)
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

    def _start_playback(self, *, mode: str = "melody", start_frame: int = 0) -> None:
        self._play_req_seq += 1
        req_seq = self._play_req_seq
        self._play_loading = False
        sf = max(0, int(start_frame))
        use_track_cursor = (mode == "track" and sf == 0)
        if mode == "phrase_ctx":
            self.pr_draft_inject_enabled = True
            p_ctx, _ci, _cn = self._current_phrase_track_context()
            if p_ctx is not None and sf == 0:
                vis_b = self._phrase_visible_start_beat() if self._phrase_view_start_active() else 0.0
                if vis_b > 1e-4:
                    start_b = max(0.0, float(p_ctx.occurrence.start_beat) + vis_b)
                else:
                    start_b = max(0.0, float(p_ctx.occurrence.start_beat) - float(self._sc_draft_preroll_bars) * p_ctx.track_bpb)
                sf = max(0, int(round(start_b * (60.0 / max(30.0, float(self._get_bpm()))) * self.audio.sample_rate))) if self.audio else 0
            mode = "track"
        elif mode == "score_ctx":
            self.sc_draft_inject_enabled = True
            plan = self._resolve_score_draft_plan()
            if plan is not None:
                if sf == 0:
                    sf = self._score_ctx_start_frame(plan)
                if self._tr_loop_enabled and self._tr_loop_range is not None:
                    lb0, lb1 = self._tr_loop_range
                    sc_n = self._active_score()
                    sc_tot = self._score_total_beats(sc_n) if sc_n is not None else 16.0
                    pb = float(plan["primary_beat"])
                    if lb1 <= pb or lb0 >= pb + sc_tot:
                        self._tr_loop_enabled = False
            mode = "track"
        self.play_mode = mode
        self._live_melody_sig = None
        self._live_track_sig = None
        self._live_score_sig = None
        self._live_realization_sig = None
        if self.audio is not None:
            if mode == "track":
                if use_track_cursor:
                    sf = self._track_cursor_start_frame()
                tsig = self._active_track_live_sig()
                # Fast-path (< 1 ms): track scene is already warm in Gestate C memory!
                if tsig is not None and self._warm_track_sig == tsig:
                    target_f = self._apply_track_start_loop(sf)
                    self._push_mixer_controls_to_live_audio()
                    self.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
                    self.audio.advancing = True
                    self.audio.seek(target_f)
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
                        args=(req_seq, 0 if use_track_cursor else sf, use_track_cursor),
                        name="super-studio-track-play-prep",
                        daemon=True,
                    ).start()
                    return
                if not self._sync_audio_for_track(start_frame_override=sf if sf > 0 else None):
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
                elif use_track_cursor:
                    # Recompute after cold sync so TempoMap tracks resolve exact cursor frame
                    sf = self._track_cursor_start_frame()
            elif mode == "score":
                if self._begin_score_playback(req_seq, sf):
                    return
            elif mode == "realization" and self.selected_realization_id:
                self._warm_track_sig = None
                self._warm_score_sig = None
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
                use_phrase_view_start = (sf == 0 and self._phrase_view_start_active())
                melody_sf = self._phrase_visible_start_frame() if use_phrase_view_start else sf
                if self._begin_melody_playback(req_seq, melody_sf, is_count_in=(sf > 0)):
                    return
                if sf > 0:
                    # Starting on a MIDI Record count-in: freeze advancing briefly while the C slot
                    # crossfade completes silently so Click 1 fires at 100% full volume!
                    self.audio.advancing = False
                    self.audio.set_transport_gates(mix_enabled=False, notes_enabled=False)
                    self._sync_audio_for_melody(start_frame_override=sf)
                    self.audio.seek(sf)
                    self.audio.playing = True
                    if getattr(self.audio, "_thread", None) is not None:
                        deadline = time.monotonic() + 0.060
                        while self.audio.fading and time.monotonic() < deadline:
                            time.sleep(0.004)
                    self.audio.set_transport_gates(mix_enabled=True, notes_enabled=True)
                    self.audio.advancing = True
                    # `gestate_host_advancing(1)` must precede `seek(sf)` so the pending seek is never cleared!
                    self.audio.seek(sf)
                    self.is_playing = True
                    self._sync_shell_policy()
                    self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())
                    return
                sf = melody_sf
                self._sync_audio_for_melody(start_frame_override=sf if sf > 0 else None)
            target_f = self._apply_track_start_loop(sf) if (mode == "track" and self._live_track_sig is not None) else sf
            self.audio.set_transport_gates(mix_enabled=True, notes_enabled=(mode == "melody"))
            self.audio.advancing = True
            self.audio.seek(target_f)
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
            self._warm_melody_sig = None
            pcm, _sr = read_audio_file(p)
            self.audio.publish_scene(channels=[{"key": "voice_ref", "audio": pcm}], start_frame=0)
            self.audio.set_transport_gates(mix_enabled=True, notes_enabled=True)
            self.audio.set_loop(0, len(pcm))
            self.audio.advancing = True
            self.audio.seek(0)
            self.audio.playing = True
        self.play_mode = "realization"
        self.is_playing = True
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())
        return True

