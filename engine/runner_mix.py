"""Track flattening, arrangement synthesis, mix board bouncing, FX chains, and score-to-track rendering."""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import math
import os
import threading

from core.tempo_map import TempoMap
from core.track_harmony import chord_lane_ids, is_chord_lane
from .audio_io import ensure_stereo_f32
from .runner_shared import *  # noqa: F401,F403

_AUTO_WASM_RAM_CACHE: OrderedDict[str, np.ndarray] = OrderedDict()
_AUTO_WASM_RAM_LOCK = threading.Lock()
_AUTO_WASM_RAM_MAX = 96
_AUTO_WASM_DISK_MAX_BYTES = 512 * 1024 * 1024


def _auto_wasm_cache_dir() -> Path:
    env = os.environ.get("SUPER_STUDIO_WASM_AUTO_CACHE_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    return Path.home() / ".cache" / "super-studio" / "wasm_auto"


def _auto_wasm_cache_get(cache_key: str) -> np.ndarray | None:
    with _AUTO_WASM_RAM_LOCK:
        hit = _AUTO_WASM_RAM_CACHE.get(cache_key)
        if hit is not None:
            _AUTO_WASM_RAM_CACHE.move_to_end(cache_key)
            return hit
    try:
        fp = _auto_wasm_cache_dir() / f"{cache_key}.f32"
        if fp.is_file():
            raw = np.fromfile(fp, dtype=np.float32)
            n_fr = len(raw) // 2
            if n_fr > 0:
                arr = raw[: n_fr * 2].reshape(n_fr, 2).copy()
                with _AUTO_WASM_RAM_LOCK:
                    _AUTO_WASM_RAM_CACHE[cache_key] = arr
                    _AUTO_WASM_RAM_CACHE.move_to_end(cache_key)
                    while len(_AUTO_WASM_RAM_CACHE) > _AUTO_WASM_RAM_MAX:
                        _AUTO_WASM_RAM_CACHE.popitem(last=False)
                return arr
    except Exception:
        pass
    return None


def _auto_wasm_cache_put(cache_key: str, audio: np.ndarray) -> None:
    arr = np.ascontiguousarray(ensure_stereo_f32(audio), dtype=np.float32)
    with _AUTO_WASM_RAM_LOCK:
        _AUTO_WASM_RAM_CACHE[cache_key] = arr
        _AUTO_WASM_RAM_CACHE.move_to_end(cache_key)
        while len(_AUTO_WASM_RAM_CACHE) > _AUTO_WASM_RAM_MAX:
            _AUTO_WASM_RAM_CACHE.popitem(last=False)
    try:
        cdir = _auto_wasm_cache_dir()
        cdir.mkdir(parents=True, exist_ok=True)
        dst = cdir / f"{cache_key}.f32"
        if not dst.is_file():
            tmp = cdir / f"{cache_key}.{os.getpid()}.{threading.get_ident()}.tmp"
            arr.tofile(tmp)
            os.replace(tmp, dst)
            # Lazy disk size pruning (~512 MB cap)
            entries = list(cdir.glob("*.f32"))
            if len(entries) > 64:
                sized = [(p.stat().st_mtime, p.stat().st_size, p) for p in entries if p.is_file()]
                tot_b = sum(s for _m, s, _p in sized)
                if tot_b > _AUTO_WASM_DISK_MAX_BYTES:
                    sized.sort(key=lambda x: x[0])
                    for _m, sz, p in sized:
                        if tot_b <= _AUTO_WASM_DISK_MAX_BYTES * 0.75:
                            break
                        try:
                            p.unlink(missing_ok=True)
                            tot_b -= sz
                        except Exception:
                            pass
    except Exception:
        pass


from .runner_mix_graph import RunnerMixGraphMixin


class RunnerMixMixin(RunnerMixGraphMixin):
    # ------------------------------------------------------------------
    # Track Flattening & Decoupled Track-Against-Mixer Rendering (`Spec 007`)
    # ------------------------------------------------------------------

    @staticmethod
    def _norm_ch_key(name: str) -> str:
        cleaned = "".join(ch if ch.isalnum() else "_" for ch in name.strip().lower())
        parts = [p for p in cleaned.split("_") if p]
        return "_".join(parts) or "main"

    def flatten_track(
        self,
        graph: ProvenanceGraph,
        track_id: str,
        *,
        beat_offset: float = 0.0,
        gain_offset_db: float = 0.0,
        channel_override: str = "",
        visiting: set[str] | None = None,
        lane_overrides: Mapping[str, Mapping[str, tuple[bool, bool]]] | None = None,
        exclude_track_ids: Collection[str] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Recursively flatten a `track` (and any nested `track`s) into routed clip & automation events.

        Outer-track automation events appear AFTER inner-track ones so outer curves override inner curves.
        Honors per-lane `mute` / `solo` flags (`WRK-041`, matching Mixer precedence: silenced if muted or
        when another lane in the same track is soloed).
        """
        seen = set(visiting or ())
        if track_id in seen:
            raise ValueError(f"Cycle detected while flattening track `{track_id}`")
        seen.add(track_id)

        tr = graph.get(track_id)
        if tr.kind != "track":
            raise TypeError(f"Expected `track` node, got `{tr.kind}` ({track_id})")

        ov_for_tr = (lane_overrides or {}).get(track_id) or {}
        lane_ms: dict[str, tuple[bool, bool]] = {}
        chord_lids: set[str] = set()
        for ln in tr.payload.get("lanes") or ():
            lid = str(ln.get("lane_id") or "")
            if is_chord_lane(ln):
                chord_lids.add(lid)
                continue
            if lid in ov_for_tr:
                m_f, s_f = ov_for_tr[lid]
                lane_ms[lid] = (bool(m_f), bool(s_f))
            else:
                lane_ms[lid] = (bool(ln.get("mute", False)), bool(ln.get("solo", False)))
        any_lane_solo = any(s for _m, s in lane_ms.values())

        clips_out: list[dict[str, Any]] = []
        inner_autos: list[dict[str, Any]] = []

        for clip in tr.payload.get("clips") or ():
            clid = str(clip.get("lane_id") or "")
            if clid in chord_lids:
                continue
            if clid in lane_ms:
                l_mut, l_sol = lane_ms[clid]
                if l_mut or (any_lane_solo and not l_sol):
                    continue
            src_id = str(clip.get("source_node_id") or clip.get("realization_id"))
            src = graph.get(src_id)
            abs_beat = beat_offset + float(Decimal(clip["start_beat"])) + float(Decimal(str(clip.get("offset_beats", "0") or "0")))
            eff_gain = gain_offset_db + float(Decimal(clip.get("gain_db", "0")))
            clip_ch = channel_override or str(clip.get("channel") or "").strip()

            if src.kind == "track":
                if exclude_track_ids and src.id in exclude_track_ids:
                    continue
                sub_clips, sub_autos = self.flatten_track(
                    graph,
                    src.id,
                    beat_offset=abs_beat,
                    gain_offset_db=eff_gain,
                    channel_override=clip_ch,
                    visiting=seen,
                    lane_overrides=lane_overrides,
                    exclude_track_ids=exclude_track_ids,
                )
                clips_out.extend(sub_clips)
                inner_autos.extend(sub_autos)
            elif src.kind == "realization":
                clips_out.append(
                    {
                        "realization_id": src.id,
                        "channel": self._norm_ch_key(clip_ch) if clip_ch else self._norm_ch_key(tr.payload["name"]),
                        "start_beat": abs_beat,
                        "gain_db": eff_gain,
                        "trim_start_sec": float(Decimal(clip.get("trim_start_sec", "0"))),
                        "trim_end_sec": float(Decimal(clip["trim_end_sec"])) if clip.get("trim_end_sec") is not None else None,
                        "fade_in_sec": float(Decimal(clip["fade_in_sec"])) if clip.get("fade_in_sec") is not None else None,
                        "fade_out_sec": float(Decimal(clip["fade_out_sec"])) if clip.get("fade_out_sec") is not None else None,
                    }
                )
            elif src.kind == "phrase":
                vid = str(clip.get("voice_node_id") or "").strip()
                clips_out.append(
                    {
                        "clip_kind": "draft_phrase",
                        "realization_id": "",
                        "source_node_id": src.id,
                        "phrase_id": src.id,
                        "voice_id": vid,
                        "track_id": tr.id,
                        "clip_id": str(clip.get("clip_id") or ""),
                        "channel": self._norm_ch_key(clip_ch) if clip_ch else self._norm_ch_key(tr.payload["name"]),
                        "start_beat": abs_beat,
                        "gain_db": eff_gain,
                        "trim_start_sec": float(Decimal(clip.get("trim_start_sec", "0"))),
                        "trim_end_sec": float(Decimal(clip["trim_end_sec"])) if clip.get("trim_end_sec") is not None else None,
                        "fade_in_sec": float(Decimal(clip["fade_in_sec"])) if clip.get("fade_in_sec") is not None else None,
                        "fade_out_sec": float(Decimal(clip["fade_out_sec"])) if clip.get("fade_out_sec") is not None else None,
                    }
                )
            else:
                raise TypeError(
                    f"Track clip `{clip.get('clip_id')}` references `{src_id}` of kind `{src.kind}`, "
                    "expected `realization`, `phrase`, or nested `track`."
                )

        own_autos: list[dict[str, Any]] = []
        for auto in tr.payload.get("automations") or ():
            c_node = graph.get(str(auto["curve_node_id"]))
            if c_node.kind != "curve":
                raise TypeError(f"Automation `{auto['auto_id']}` references `{c_node.id}` of kind `{c_node.kind}`, expected `curve`")
            raw_auto_ch = str(auto.get("channel") or "master").strip()
            if not channel_override and raw_auto_ch.lower().startswith(("voice:", "fx:")):
                ch_key = raw_auto_ch.lower()
            else:
                ch_key = self._norm_ch_key(channel_override or raw_auto_ch)
            own_autos.append(
                {
                    "channel": ch_key,
                    "param": str(auto.get("param", "gain_db")).strip().lower(),
                    "start_beat": beat_offset + float(Decimal(auto["start_beat"])),
                    "duration_beats": float(Decimal(auto["duration_beats"])),
                    "points": list(c_node.payload.get("points") or ()),
                }
            )
        return clips_out, inner_autos + own_autos

    def _plan_automated_wasm_clip(
        self,
        graph: ProvenanceGraph,
        realization_node: Node,
        *,
        channel_key: str,
        clip_start_beat: float,
        auto_by_target: Mapping[tuple[str, str], Sequence[tuple[float, float, Sequence[Mapping[str, Any]]]]],
        bpm: float,
        sample_rate: int,
        tempo_map: Any | None = None,
        skip_eval: bool = True,
    ) -> tuple[str, str, RenderRequest, Any] | None:
        """Compute deterministic cache key + `RenderRequest` when a WASM clip needs re-synthesis (`BUG-068`).

        Returns `None` when the static cached take WAV on disk is already exact (constant local tempo
        matching take BPM and no overlapping Track `knob.*` curves).
        """
        if not realization_node.is_derived or not hasattr(realization_node.origin, "inputs"):
            return None
        ins = realization_node.origin.inputs
        pids = ins.get("phrase") or ()
        vids = ins.get("voice") or ()
        if not pids or not vids:
            return None
        pid, vid = str(pids[0]), str(vids[0])
        if pid not in graph or vid not in graph:
            return None
        phrase = graph.get(pid)
        voice = graph.get(vid)
        if phrase.kind != "phrase" or voice.kind != "voice":
            return None
        if str(voice.payload.get("engine_id") or "") != "wasm_synth":
            return None
        eng = self._engines.get("wasm_synth")
        if eng is None:
            return None

        ch_low = self._norm_ch_key(channel_key)
        v_ch = f"voice:{voice.id.lower()}"
        p_bars = float(Decimal(str(phrase.payload.get("length_bars", 4))))
        bpb = beats_per_bar(str(phrase.payload.get("time_sig") or "4/4"))
        lead_b = float(Decimal(str(phrase.payload.get("lead_in_beats", 0) or 0)))
        tail_b = float(Decimal(str(phrase.payload.get("tail_out_beats", 0) or 0)))
        clip_s = float(clip_start_beat)
        clip_e = clip_s + p_bars * bpb + tail_b

        phr_curves, _phr_cids, phr_ksig = self.collect_phrase_knob_curves(graph, phrase, lead_in_beats=lead_b)
        shifted_curves: dict[str, list[tuple[float, float, list[dict[str, Any]]]]] = {
            k: list(v) for k, v in phr_curves.items()
        }
        sig_parts: list[Any] = [phr_ksig] if phr_ksig else []
        track_has_curves = False
        if auto_by_target:
            for (a_ch, a_pr), segs in auto_by_target.items():
                if not segs or a_ch not in (v_ch, ch_low) or not a_pr.startswith("knob."):
                    continue
                kid = a_pr[5:].strip()
                if not kid:
                    continue
                hit_segs: list[tuple[float, float, list[dict[str, Any]]]] = []
                for sb, dur, pts in segs:
                    se = float(sb) + float(dur)
                    if se <= clip_s - lead_b or float(sb) >= clip_e:
                        continue
                    local_sb = float(sb) - clip_s + lead_b
                    hit_segs.append((local_sb, float(dur), [dict(pt) for pt in pts]))
                    sig_parts.append(
                        (
                            kid,
                            round(local_sb, 4),
                            round(float(dur), 4),
                            tuple((round(float(pt.get("beat", 0.0)), 4), str(pt.get("value")), str(pt.get("interp", "linear"))) for pt in pts),
                        )
                    )
                if hit_segs:
                    shifted_curves.setdefault(kid, []).extend(hit_segs)
                    track_has_curves = True

        # Resolve the BPM the static take was rendered at so constant-tempo regions skip re-synthesis (`BUG-068`)
        take_bpm = float(bpm)
        bids = ins.get("bpm") or ()
        if bids and str(bids[0]) in graph:
            try:
                take_bpm = float(Decimal(str(graph.get(str(bids[0])).payload.get("value", bpm))))
            except Exception:
                take_bpm = float(bpm)

        local_tempo_sig: Any = None
        need_tempo = False
        if tempo_map is not None and not getattr(tempo_map, "is_constant", True):
            if hasattr(tempo_map, "clip_local_signature"):
                local_tempo_sig = tempo_map.clip_local_signature(clip_s - lead_b, clip_e, ref_bpm=take_bpm)
                need_tempo = local_tempo_sig is not None
            else:
                local_tempo_sig = getattr(tempo_map, "sig", "")
                need_tempo = True

        if not track_has_curves and not need_tempo:
            return None

        prep_notes, eff_bars, _bpb_r, _lead_s, _core_s = self._prepare_phrase_render_spec(phrase, bpm=bpm)
        params = dict(voice.payload.get("default_params") or {})
        params["skip_eval"] = bool(skip_eval)
        if shifted_curves:
            params["knob_curves"] = shifted_curves
        if need_tempo:
            params["tempo_map"] = tempo_map
            params["tempo_map_offset_beat"] = clip_s - lead_b
        seed_val = int(realization_node.payload.get("seed", 0) or 0)
        req = RenderRequest(
            phrase_notes=prep_notes,
            length_bars=eff_bars,
            beats_per_bar=bpb,
            bpm=float(bpm),
            key="C major",
            voice_name=str(voice.payload.get("name") or voice.id),
            voice_role=str(voice.payload.get("role") or "instrument"),
            caption=str(voice.payload.get("caption") or ""),
            model_ref=str(voice.payload.get("model_ref") or ""),
            seed=seed_val,
            sample_rate=int(sample_rate),
            params=params,
        )
        metrics = realization_node.payload.get("metrics") or {}
        wasm_sha = str(metrics.get("wasm_sha256") or params.get("wasm_sha256") or req.model_ref)
        key_payload = repr((
            "wauto_v2",
            wasm_sha,
            voice.content_hash,
            phrase.content_hash,
            int(sample_rate),
            seed_val,
            bool(skip_eval),
            tuple(sig_parts),
            local_tempo_sig,
        ))
        cache_key = hashlib.sha256(key_payload.encode("utf-8")).hexdigest()
        sig = f"wauto:{cache_key[:24]}"
        return cache_key, sig, req, eng

    def render_automated_wasm_clip_audio(
        self,
        graph: ProvenanceGraph,
        realization_node: Node,
        *,
        channel_key: str,
        clip_start_beat: float,
        auto_by_target: Mapping[tuple[str, str], Sequence[tuple[float, float, Sequence[Mapping[str, Any]]]]],
        bpm: float,
        sample_rate: int,
        tempo_map: Any | None = None,
        skip_eval: bool = True,
    ) -> tuple[np.ndarray, str] | None:
        """If `auto_by_target` contains `knob.<id>` curves for a `wasm_synth` take (or a `tempo_map` alters tempo),
        re-synthesize (with RAM + persistent disk caching, `BUG-068`) using per-block `knob_curves` / `tempo_map`.
        Returns `(stereo_f32, cache_sig)` or `None` when static cached audio is already exact.
        """
        plan = self._plan_automated_wasm_clip(
            graph,
            realization_node,
            channel_key=channel_key,
            clip_start_beat=clip_start_beat,
            auto_by_target=auto_by_target,
            bpm=bpm,
            sample_rate=sample_rate,
            tempo_map=tempo_map,
            skip_eval=skip_eval,
        )
        if plan is None:
            return None
        cache_key, sig, req, eng = plan
        cached = _auto_wasm_cache_get(cache_key)
        if cached is not None:
            return cached, sig
        res = eng.render(req)
        audio = ensure_stereo_f32(res.audio)
        _auto_wasm_cache_put(cache_key, audio)
        return audio, sig

    def batch_render_automated_wasm_clips(
        self,
        graph: ProvenanceGraph,
        clip_items: Sequence[tuple[int, Node, str, float]],
        *,
        auto_by_target: Mapping[tuple[str, str], Sequence[tuple[float, float, Sequence[Mapping[str, Any]]]]],
        bpm: float,
        sample_rate: int,
        tempo_map: Any | None = None,
        skip_eval: bool = True,
    ) -> dict[int, tuple[np.ndarray, str]]:
        """Deduplicate, cache-check, and parallel-synthesize automated/tempo-mapped WASM clips (`BUG-068`)."""
        results: dict[int, tuple[np.ndarray, str]] = {}
        key_to_indices: dict[str, list[int]] = {}
        key_to_meta: dict[str, tuple[str, RenderRequest, Any]] = {}

        for idx, r_node, ch_key, sb in clip_items:
            plan = self._plan_automated_wasm_clip(
                graph,
                r_node,
                channel_key=ch_key,
                clip_start_beat=sb,
                auto_by_target=auto_by_target,
                bpm=bpm,
                sample_rate=sample_rate,
                tempo_map=tempo_map,
                skip_eval=skip_eval,
            )
            if plan is None:
                continue
            cache_key, sig, req, eng = plan
            cached = _auto_wasm_cache_get(cache_key)
            if cached is not None:
                results[idx] = (cached, sig)
                continue
            key_to_indices.setdefault(cache_key, []).append(idx)
            if cache_key not in key_to_meta:
                key_to_meta[cache_key] = (sig, req, eng)

        if not key_to_meta:
            return results

        def _render_one(item: tuple[str, tuple[str, RenderRequest, Any]]) -> tuple[str, str, np.ndarray]:
            ck, (sg, rq, en) = item
            rr = en.render(rq)
            aud = ensure_stereo_f32(rr.audio)
            _auto_wasm_cache_put(ck, aud)
            return ck, sg, aud

        items = list(key_to_meta.items())
        if len(items) == 1:
            ck, sg, aud = _render_one(items[0])
            for idx in key_to_indices[ck]:
                results[idx] = (aud, sg)
        else:
            max_w = max(2, min(8, os.cpu_count() or 4, len(items)))
            with ThreadPoolExecutor(max_workers=max_w) as pool:
                for ck, sg, aud in pool.map(_render_one, items):
                    for idx in key_to_indices[ck]:
                        results[idx] = (aud, sg)
        return results

    def _render_draft_phrase_audio(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        voice_id: str,
        *,
        bpm: float,
        sample_rate: int,
    ) -> tuple[np.ndarray, float, float]:
        """Synthesize fast offline/bounce stereo audio for an unfrozen `draft_phrase` Track clip (`SPEC-063`)."""
        from .guide_synth import render_notes_to_guide
        from .protocol import phrase_notes_to_guide_notes

        if phrase_id not in graph:
            return np.zeros((max(1, int(0.1 * sample_rate)), 2), dtype=np.float32), 0.0, 0.0
        from core.step_seq import evaluate_step_sequencer_phrase, has_elektron_features

        phrase = graph.get(phrase_id)
        notes = (
            evaluate_step_sequencer_phrase(phrase.payload, seed=42)[0]
            if has_elektron_features(phrase.payload)
            else list(phrase.payload.get("notes") or [])
        )
        ts = str(phrase.payload.get("time_sig") or "4/4")
        bpb = max(0.25, beats_per_bar(ts))
        bars = float(Decimal(str(phrase.payload.get("length_bars", "4"))))
        lead_b = max(0.0, float(Decimal(str(phrase.payload.get("lead_in_beats", "0")))))
        tail_b = max(0.0, float(Decimal(str(phrase.payload.get("tail_out_beats", "0")))))
        spb = 60.0 / max(30.0, float(bpm))
        lead_s = lead_b * spb
        tail_s = tail_b * spb

        voice = graph.get(voice_id) if (voice_id and voice_id in graph and graph.get(voice_id).kind == "voice") else None
        v_eng = str(voice.payload.get("engine_id", "")) if voice is not None else ""
        if voice is not None and v_eng in ("wasm_synth", "sampler") and v_eng in self._engines:
            try:
                ex = self.render_realization(graph, phrase_id=phrase.id, voice_id=voice.id, seed=42, engine_id=v_eng)
                arr, _ = self.blob_store.get_audio(str(ex.node.payload["audio_sha256"]), target_sr=sample_rate)
                return (
                    ensure_stereo_f32(arr),
                    float(Decimal(str(ex.node.payload.get("lead_in_sec", "0")))),
                    float(Decimal(str(ex.node.payload.get("tail_sec", "0")))),
                )
            except Exception:
                pass

        shifted = (
            [{**nt, "start_beat": round(max(0.0, float(Decimal(str(nt.get("start_beat", "0")))) + lead_b), 4)} for nt in notes]
            if lead_b > 1e-6
            else notes
        )
        from core.tuning import resolve_effective_tuning_spec, tuning_from_spec
        eff_t_spec, _ = resolve_effective_tuning_spec(graph, voice.payload if voice is not None else None)
        eff_t_obj = tuning_from_spec(eff_t_spec) if eff_t_spec else None
        span_bars = (lead_b + bars * bpb + tail_b) / bpb
        g_notes, core_dur = phrase_notes_to_guide_notes(shifted, bpm=bpm, length_bars=span_bars, beats_per_bar=bpb)
        pcm = render_notes_to_guide(g_notes, max(0.25, core_dur), sample_rate=sample_rate, sec_per_beat=spb, tuning=eff_t_obj)
        return ensure_stereo_f32(pcm), round(lead_s, 4), round(tail_s, 4)

    def _sum_clip_events(
        self,
        graph: ProvenanceGraph,
        events: Sequence[Mapping[str, Any]],
        *,
        bpm: float,
        sample_rate: int,
        min_duration_sec: float = 0.0,
        auto_by_target: Mapping[tuple[str, str], Sequence[tuple[float, float, Sequence[Mapping[str, Any]]]]] | None = None,
        tempo_map: Any | None = None,
    ) -> tuple[np.ndarray, float, float]:
        """Sum a list of flat clip events into a single aligned `(stereo_f32, lead_in_sec, tail_sec)` buffer."""
        sec_per_beat = 60.0 / max(1.0, float(bpm))
        prepared: list[tuple[float, float, float, np.ndarray]] = []
        auto_batch: dict[int, tuple[np.ndarray, str]] = {}
        if auto_by_target or (tempo_map is not None and not getattr(tempo_map, "is_constant", True)):
            batch_items = [
                (idx_ev, graph.get(str(ev["realization_id"])), str(ev.get("channel") or "main"), float(ev["start_beat"]))
                for idx_ev, ev in enumerate(events)
                if ev.get("clip_kind") != "draft_phrase" and str(ev.get("realization_id") or "") in graph
            ]
            if batch_items:
                auto_batch = self.batch_render_automated_wasm_clips(
                    graph,
                    batch_items,
                    auto_by_target=auto_by_target or {},
                    bpm=bpm,
                    sample_rate=sample_rate,
                    tempo_map=tempo_map,
                    skip_eval=True,
                )
        for idx_ev, ev in enumerate(events):
            if ev.get("clip_kind") == "draft_phrase":
                audio, clip_lead_in, clip_tail = self._render_draft_phrase_audio(
                    graph,
                    str(ev.get("phrase_id") or ""),
                    str(ev.get("voice_id") or ""),
                    bpm=bpm,
                    sample_rate=sample_rate,
                )
            else:
                r_node = graph.get(str(ev["realization_id"]))
                sha = str(r_node.payload.get("audio_sha256", ""))
                auto_hit = auto_batch.get(idx_ev)
                if auto_hit is not None:
                    audio = auto_hit[0]
                else:
                    if not sha or not self.blob_store.has(sha):
                        continue
                    audio, _ = self.blob_store.get_audio(sha, target_sr=sample_rate)
                clip_lead_in = float(Decimal(r_node.payload.get("lead_in_sec", "0")))
                clip_tail = float(Decimal(r_node.payload.get("tail_sec", "0")))
            trim_start_s = float(ev.get("trim_start_sec", 0.0))
            seg_f32, _fi_s, _fo_s = extract_trimmed_faded_clip_segment(
                audio,
                sample_rate,
                trim_start_sec=trim_start_s,
                trim_end_sec=float(ev["trim_end_sec"]) if ev.get("trim_end_sec") is not None else None,
                fade_in_sec=float(ev["fade_in_sec"]) if ev.get("fade_in_sec") is not None else None,
                fade_out_sec=float(ev["fade_out_sec"]) if ev.get("fade_out_sec") is not None else None,
                gain_db=float(ev.get("gain_db", 0.0)),
                clip_tail_sec=clip_tail,
            )
            if len(seg_f32) == 0:
                continue
            seg = seg_f32.astype(np.float64, copy=False)

            eff_lead_in = max(0.0, clip_lead_in - trim_start_s)
            downbeat_sec = (
                float(tempo_map.beat_to_sec(float(ev["start_beat"])))
                if (tempo_map is not None and not tempo_map.is_constant)
                else float(ev["start_beat"]) * sec_per_beat
            )
            audio_start_sec = downbeat_sec - eff_lead_in
            seg_dur_sec = float(len(seg)) / float(sample_rate)
            audio_end_sec = audio_start_sec + seg_dur_sec
            core_end_sec = max(downbeat_sec, audio_end_sec - clip_tail)
            prepared.append((audio_start_sec, core_end_sec, audio_end_sec, seg))

        if not prepared:
            return np.zeros((max(1, int(0.25 * sample_rate)), 2), dtype=np.float32), 0.0, 0.0

        min_audio_start = min(p[0] for p in prepared)
        lead_in_sec = round(max(0.0, -min_audio_start), 4)
        max_core_end = max(p[1] for p in prepared)
        max_audio_end = max(max(p[2] for p in prepared), float(min_duration_sec))
        tail_sec = round(max(0.0, max_audio_end - max_core_end), 4)

        total_samples = max(1, int(round((max_audio_end + lead_in_sec) * sample_rate)))
        mix = np.zeros((total_samples, 2), dtype=np.float64)
        for audio_start_sec, _core_end, _audio_end, seg in prepared:
            idx0 = max(0, int(round((audio_start_sec + lead_in_sec) * sample_rate)))
            end_idx = min(total_samples, idx0 + len(seg))
            if end_idx > idx0:
                mix[idx0:end_idx] += seg[: end_idx - idx0]
        return mix.astype(np.float32), lead_in_sec, tail_sec

    def _synthesize_arrangement(
        self,
        graph: ProvenanceGraph,
        track_id: str,
        mixer_id: str | None,
        *,
        bpm: float,
        sample_rate: int,
    ) -> tuple[np.ndarray, float, float, tuple[str, ...], tuple[str, ...]]:
        """Render `track_id` against `mixer_id`, returning `(audio, lead_in, tail, unmapped_channels, warnings)`."""
        clip_events, auto_events = self.flatten_track(graph, track_id)
        if not clip_events:
            raise ValueError(f"Track `{track_id}` has no clips to render.")

        # Build per-channel routed buffers from Track
        by_ch: dict[str, list[dict[str, Any]]] = {}
        for ev in clip_events:
            by_ch.setdefault(ev["channel"], []).append(ev)

        # Pad channels with time-based FX / sends to the Track's full `length_bars` (`BUG-062`)
        # so Tape Loop / Tape Memory / Delay / Reverb ring out identically in offline WAV bounce and live Play!
        tr_node = graph.get(track_id)
        tr_p = tr_node.payload
        tr_bars = max(1.0, float(Decimal(str(tr_p.get("length_bars", 8)))))
        tr_dur_sec = track_total_beats_from_grid(
            tr_bars, str(tr_p.get("time_sig") or "4/4"), tr_p.get("meter_changes") or ()
        ) * (60.0 / max(1.0, float(bpm)))
        time_fx_keys: set[str] = set()
        pad_all_channels = False
        if mixer_id is not None and mixer_id in graph:
            m_node = graph.get(mixer_id)
            if any(
                bool(m.get("enabled", True)) and str(m.get("type", "")).lower() in ("delay", "room", "wasm_fx")
                for m in self._resolve_fx_modules(graph, m_node.payload)
            ):
                pad_all_channels = True
            for cid in (m_node.payload.get("channel_ids") or ()):
                scid = str(cid)
                if scid not in graph:
                    continue
                cn = graph.get(scid)
                if cn.kind != "mix_channel":
                    continue
                ck_norm = self._norm_ch_key(str(cn.payload.get("channel_key") or cn.id))
                c_mods = self._resolve_fx_modules(graph, cn.payload)
                if bool(cn.payload.get("sends")) or any(
                    bool(m.get("enabled", True)) and str(m.get("type", "")).lower() in ("delay", "room", "wasm_fx")
                    for m in c_mods
                ):
                    time_fx_keys.add(ck_norm)

        # Group automation curves by `(channel_key, param)` BEFORE clip summing so WASM synth knob curves & Tempo Map apply!
        auto_by_target: dict[tuple[str, str], list[tuple[float, float, list[dict[str, Any]]]]] = {}
        for a in auto_events:
            auto_by_target.setdefault((a["channel"], a["param"]), []).append(
                (a["start_beat"], a["duration_beats"], a["points"])
            )
        tempo_map = TempoMap.from_automation_segments(bpm, auto_by_target.get(("master", "bpm"), ()))
        if not tempo_map.is_constant:
            tr_total_b = track_total_beats_from_grid(
                tr_bars, str(tr_p.get("time_sig") or "4/4"), tr_p.get("meter_changes") or ()
            )
            tr_dur_sec = float(tempo_map.beat_to_sec(tr_total_b))

        routed_buffers: dict[str, tuple[np.ndarray, float, float]] = {}
        for ch_key, evs in by_ch.items():
            min_dur = tr_dur_sec if (pad_all_channels or self._norm_ch_key(ch_key) in time_fx_keys) else 0.0
            routed_buffers[ch_key] = self._sum_clip_events(
                graph,
                evs,
                bpm=bpm,
                sample_rate=sample_rate,
                min_duration_sec=min_dur,
                auto_by_target=auto_by_target,
                tempo_map=tempo_map,
            )

        if mixer_id is None:
            # Flat sum without a Mixer (still honors per-channel gain/pan automation!)
            items: list[tuple[np.ndarray, float, float]] = []
            for ch_key, (buf, lead, tail) in routed_buffers.items():
                gain_segs = auto_by_target.get((ch_key, "gain_db"), [])
                pan_segs = auto_by_target.get((ch_key, "pan"), [])
                g = (
                    evaluate_automation_samples(gain_segs, num_samples=len(buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=0.0, tempo_map=tempo_map)
                    if gain_segs
                    else 0.0
                )
                pn = (
                    evaluate_automation_samples(pan_segs, num_samples=len(buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=0.0, tempo_map=tempo_map)
                    if pan_segs
                    else 0.0
                )
                items.append((apply_gain_and_pan(buf, g, pn), lead, tail))
            audio, lead, tail = self._mix_aligned_buffers(items, sample_rate)
            return audio, lead, tail, (), ()

        consumed_keys: set[str] = set()
        audio, lead, tail = self._synthesize_mix_node(
            graph,
            mixer_id,
            bpm=bpm,
            sample_rate=sample_rate,
            send_inbox={},
            visiting=set(),
            routed_buffers=routed_buffers,
            auto_by_target=auto_by_target,
            consumed_keys=consumed_keys,
            is_root_board=True,
            tempo_map=tempo_map,
        )

        # Pass any unmapped Track channels cleanly through to Master at 0 dB + emit warning (TM-3)
        unmapped = tuple(sorted(k for k in routed_buffers if k not in consumed_keys))
        warnings: list[str] = []
        if unmapped:
            extra_items: list[tuple[np.ndarray, float, float]] = [(audio, lead, tail)]
            for uk in unmapped:
                u_buf, u_lead, u_tail = routed_buffers[uk]
                g_segs = auto_by_target.get((uk, "gain_db"), [])
                p_segs = auto_by_target.get((uk, "pan"), [])
                g = (
                    evaluate_automation_samples(g_segs, num_samples=len(u_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=u_lead, default_value=0.0)
                    if g_segs
                    else 0.0
                )
                pn = (
                    evaluate_automation_samples(p_segs, num_samples=len(u_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=u_lead, default_value=0.0)
                    if p_segs
                    else 0.0
                )
                extra_items.append((apply_gain_and_pan(u_buf, g, pn), u_lead, u_tail))
                warnings.append(
                    f"Unmapped track channel `{uk}` passed through to Master at 0 dB (add a `{uk}` strip in Mixer for FX/Sends)."
                )
            audio, lead, tail = self._mix_aligned_buffers(extra_items, sample_rate)

        peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        if peak > 0.98:
            audio = (audio.astype(np.float64) * (0.98 / peak)).astype(np.float32)
        return audio, lead, tail, unmapped, tuple(warnings)

    def render_track_against_mixer(
        self,
        graph: ProvenanceGraph,
        track_id: str,
        mixer_id: str | None = None,
        *,
        bpm_node_id: str | None = None,
        sample_rate: int = 48000,
        node_id: str | None = None,
        name: str = "",
        label: str = "",
    ) -> RenderExecution:
        """Render a `track` (with nested tracks & automation curves) against a `mix_board` into an immutable `AudioClip`."""
        track = graph.get(track_id)
        if track.kind != "track":
            raise TypeError(f"Expected `track` node, got `{track.kind}` ({track_id})")
        mixer_node = graph.get(mixer_id) if mixer_id is not None else None
        if mixer_node is not None and mixer_node.kind != "mix_board":
            raise TypeError(f"Expected `mix_board` node, got `{mixer_node.kind}` ({mixer_id})")

        bpm, _key, ctx_inputs = self._resolve_bpm_and_key(
            graph, bpm_node_id=bpm_node_id, key_node_id=None, song_map_id=None
        )
        inputs: dict[str, str] = {"track": track.id}
        if mixer_node is not None:
            inputs["mixer"] = mixer_node.id
        if "bpm" in ctx_inputs:
            inputs["bpm"] = ctx_inputs["bpm"]

        command = "arrangement.render"
        recipe_params = {"sample_rate": int(sample_rate)}
        cached = graph.find_derived(command, inputs, output_key="audio", params=recipe_params)
        if cached is not None and self.blob_store.has(cached.payload["audio_sha256"]):
            warns = tuple(str(w) for w in (cached.payload.get("metrics", {}).get("warnings") or ()))
            return RenderExecution(
                node=cached,
                audio_path=self.blob_store.path_for(cached.payload["audio_sha256"]),
                cache_hit=True,
                warnings=warns,
            )

        audio, lead_in_sec, tail_sec, unmapped, warnings = self._synthesize_arrangement(
            graph, track.id, mixer_node.id if mixer_node else None, bpm=bpm, sample_rate=int(sample_rate)
        )
        sha, audio_path = self.blob_store.put_audio(audio, int(sample_rate))
        dur_sec = round(float(len(audio)) / float(sample_rate), 4)
        mixer_label = self._node_disp(mixer_node) if mixer_node else "Dry"
        track_disp = self._node_disp(track)
        payload = {
            "audio_sha256": sha,
            "sample_rate": int(sample_rate),
            "duration_sec": Decimal(str(dur_sec)),
            "lead_in_sec": Decimal(str(lead_in_sec)),
            "tail_sec": Decimal(str(min(max(0.0, dur_sec - lead_in_sec), tail_sec))),
            "section_name": f"{track_disp} × {mixer_label}",
            "metrics": {
                "engine_id": "arrangement_render",
                "model_ref": mixer_label,
                "unmapped_channels": list(unmapped),
                "warnings": list(warnings),
            },
        }
        node = graph.derive(
            command,
            inputs=inputs,
            kind="realization",
            payload=payload,
            output_key="audio",
            params=recipe_params,
            node_id=node_id,
            name=name,
            label=label or f"{track_disp} × {mixer_label}",
        )
        return RenderExecution(node=node, audio_path=audio_path, cache_hit=False, warnings=warnings)

    # ------------------------------------------------------------------
    # Track Arrangement Bounce (Lossless 48 kHz Stereo Summing -> Realization)
    # ------------------------------------------------------------------

    def _synthesize_track_audio(
        self,
        graph: ProvenanceGraph,
        track: Node,
        *,
        bpm: float,
        sample_rate: int,
    ) -> tuple[np.ndarray, float, float, float, tuple[str, ...]]:
        """Sum placed clips honoring each clip's `lead_in_sec` (etuhäntä) and `tail_sec` (häntä).

        Returns `(stereo_f32, total_dur_sec, track_lead_in_sec, track_tail_sec, unique_real_ids)`.
        """
        clips = list(track.payload.get("clips") or [])
        if not clips:
            raise ValueError(f"Track `{track.id}` has no clips to bounce.")

        sec_per_beat = 60.0 / max(1.0, float(bpm))
        prepared: list[tuple[float, float, float, np.ndarray]] = []  # (audio_start_sec, core_end_sec, tail_end_sec, seg)
        unique_real_ids: list[str] = []
        seen_real: set[str] = set()

        for clip in clips:
            rid = str(clip["realization_id"])
            r_node = graph.get(rid)
            if r_node.kind != "realization":
                raise TypeError(f"Track clip `{clip['clip_id']}` references `{rid}` of kind `{r_node.kind}`, expected `realization`")
            if rid not in seen_real:
                seen_real.add(rid)
                unique_real_ids.append(rid)

            sha = str(r_node.payload.get("audio_sha256", ""))
            if not sha or not self.blob_store.has(sha):
                continue
            audio, _ = self.blob_store.get_audio(sha, target_sr=sample_rate)
            clip_lead_in = float(Decimal(r_node.payload.get("lead_in_sec", "0")))
            clip_tail = float(Decimal(r_node.payload.get("tail_sec", "0")))
            trim_start_s = float(Decimal(clip.get("trim_start_sec", "0")))
            seg_f32, _fi_s, _fo_s = extract_trimmed_faded_clip_segment(
                audio,
                sample_rate,
                trim_start_sec=trim_start_s,
                trim_end_sec=float(Decimal(clip["trim_end_sec"])) if clip.get("trim_end_sec") is not None else None,
                fade_in_sec=float(Decimal(clip["fade_in_sec"])) if clip.get("fade_in_sec") is not None else None,
                fade_out_sec=float(Decimal(clip["fade_out_sec"])) if clip.get("fade_out_sec") is not None else None,
                gain_db=float(Decimal(clip.get("gain_db", "0"))),
                clip_tail_sec=clip_tail,
            )
            if len(seg_f32) == 0:
                continue
            seg = seg_f32.astype(np.float64, copy=False)

            # Align clip's musical downbeat (at `clip_lead_in - trim_start_s`) to `(start_beat + offset_beats) * sec_per_beat`
            eff_lead_in = max(0.0, clip_lead_in - trim_start_s)
            eff_beat = float(Decimal(clip["start_beat"])) + float(Decimal(str(clip.get("offset_beats", "0") or "0")))
            downbeat_sec = eff_beat * sec_per_beat
            audio_start_sec = downbeat_sec - eff_lead_in
            seg_dur_sec = float(len(seg)) / float(sample_rate)
            audio_end_sec = audio_start_sec + seg_dur_sec
            core_end_sec = max(downbeat_sec, audio_end_sec - clip_tail)
            prepared.append((audio_start_sec, core_end_sec, audio_end_sec, seg))

        if not prepared:
            raise ValueError(f"Track `{track.id}` clips produced zero audio samples after trimming.")

        min_audio_start = min(p[0] for p in prepared)
        track_lead_in_sec = round(max(0.0, -min_audio_start), 4)
        max_core_end = max(p[1] for p in prepared)
        max_audio_end = max(p[2] for p in prepared)
        track_tail_sec = round(max(0.0, max_audio_end - max_core_end), 4)

        total_samples = max(1, int(round((max_audio_end + track_lead_in_sec) * sample_rate)))
        mix = np.zeros((total_samples, 2), dtype=np.float64)
        for audio_start_sec, _core_end, _audio_end, seg in prepared:
            idx0 = max(0, int(round((audio_start_sec + track_lead_in_sec) * sample_rate)))
            end_idx = min(total_samples, idx0 + len(seg))
            if end_idx > idx0:
                mix[idx0:end_idx] += seg[: end_idx - idx0]

        peak = float(np.max(np.abs(mix))) if len(mix) else 0.0
        if peak > 0.98:
            mix *= 0.98 / peak

        dur_sec = round(float(len(mix)) / float(sample_rate), 4)
        return mix.astype(np.float32), dur_sec, track_lead_in_sec, track_tail_sec, tuple(unique_real_ids)

    def bounce_track(
        self,
        graph: ProvenanceGraph,
        track_id: str,
        *,
        bpm_node_id: str | None = None,
        song_map_id: str | None = None,
        sample_rate: int = 48000,
        node_id: str | None = None,
        name: str = "",
        label: str = "",
    ) -> RenderExecution:
        """Bounce a `track` node into an immutable derived `realization` (with pre-bounce idempotency)."""
        track = graph.get(track_id)
        if track.kind != "track":
            raise TypeError(f"Expected `track` node, got `{track.kind}` ({track_id})")
        clips = list(track.payload.get("clips") or [])
        if not clips:
            raise ValueError(f"Track `{track.id}` has no clips to bounce.")

        bpm, _key, ctx_inputs = self._resolve_bpm_and_key(
            graph, bpm_node_id=bpm_node_id, key_node_id=None, song_map_id=song_map_id
        )
        inputs: dict[str, str | list[str]] = {"track": track.id}
        if "bpm" in ctx_inputs:
            inputs["bpm"] = ctx_inputs["bpm"]
        if "song_map" in ctx_inputs:
            inputs["song_map"] = ctx_inputs["song_map"]
        unique_clip_ids: list[str] = []
        for clip in clips:
            rid = str(clip["realization_id"])
            graph.get(rid)
            if rid not in unique_clip_ids:
                unique_clip_ids.append(rid)
        inputs["clips"] = unique_clip_ids

        command = "track.bounce"
        recipe_params = {"sample_rate": int(sample_rate)}

        cached = graph.find_derived(command, inputs, output_key="audio", params=recipe_params)
        if cached is not None:
            sha = cached.payload["audio_sha256"]
            if self.blob_store.has(sha):
                return RenderExecution(
                    node=cached,
                    audio_path=self.blob_store.path_for(sha),
                    cache_hit=True,
                    warnings=(),
                )

        audio, dur_sec, lead_in_sec, tail_sec, _ = self._synthesize_track_audio(
            graph, track, bpm=bpm, sample_rate=int(sample_rate)
        )
        sha, audio_path = self.blob_store.put_audio(audio, int(sample_rate))
        real_payload = {
            "audio_sha256": sha,
            "sample_rate": int(sample_rate),
            "duration_sec": Decimal(str(dur_sec)),
            "lead_in_sec": Decimal(str(lead_in_sec)),
            "tail_sec": Decimal(str(tail_sec)),
            "section_name": track.payload["name"],
            "metrics": {
                "engine_id": "track_bounce",
                "model_ref": "lossless_summing",
                "clip_count": len(clips),
            },
        }
        node = graph.derive(
            command,
            inputs=inputs,
            kind="realization",
            payload=real_payload,
            output_key="audio",
            params=recipe_params,
            node_id=node_id,
            name=name,
            label=label or f"Bounce: {track.payload['name']}",
        )
        return RenderExecution(node=node, audio_path=audio_path, cache_hit=False, warnings=())

    # ------------------------------------------------------------------
    # FX Chain Rendering (`fx.apply`) & Recursive MixBoard Bounce (`mix.bounce`)
    # ------------------------------------------------------------------

