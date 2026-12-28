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


class RunnerMixMixin:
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

    def apply_fx_chain(
        self,
        graph: ProvenanceGraph,
        source_realization_id: str,
        fx_chain_id: str,
        *,
        sample_rate: int = 48000,
        node_id: str | None = None,
        name: str = "",
        label: str = "",
    ) -> RenderExecution:
        """Render an `fx_chain` onto an `AudioClip` (`realization`), preserving `lead_in_sec` & extending `tail_sec`."""
        src = graph.get(source_realization_id)
        fx_node = graph.get(fx_chain_id)
        if src.kind != "realization":
            raise TypeError(f"Expected `realization` source, got `{src.kind}` ({source_realization_id})")
        if fx_node.kind != "fx_chain":
            raise TypeError(f"Expected `fx_chain` node, got `{fx_node.kind}` ({fx_chain_id})")

        inputs = {"source": src.id, "fx_chain": fx_node.id}
        command = "fx.apply"
        recipe_params = {"sample_rate": int(sample_rate)}

        cached = graph.find_derived(command, inputs, output_key="audio", params=recipe_params)
        if cached is not None and self.blob_store.has(cached.payload["audio_sha256"]):
            return RenderExecution(
                node=cached,
                audio_path=self.blob_store.path_for(cached.payload["audio_sha256"]),
                cache_hit=True,
                warnings=(),
            )

        raw_audio, sr = self.blob_store.get_audio(str(src.payload["audio_sha256"]), target_sr=int(sample_rate))
        bpm, _key, _ = self._resolve_bpm_and_key(graph, bpm_node_id=None, key_node_id=None, song_map_id=None)
        modules = list(fx_node.payload.get("modules") or ())
        sc_bufs = self._resolve_sidechain_buffers(graph, modules, bpm=bpm, sample_rate=sr, visiting=set())
        processed, added_tail = process_fx_chain(raw_audio, sr, modules, extend_tail=True, sidechain_buffers=sc_bufs)
        sha, audio_path = self.blob_store.put_audio(processed, sr)

        src_lead = float(Decimal(src.payload.get("lead_in_sec", "0")))
        src_tail = float(Decimal(src.payload.get("tail_sec", "0")))
        total_dur = round(float(len(processed)) / float(sr), 4)
        new_tail = round(src_tail + added_tail, 4)

        payload = {
            "audio_sha256": sha,
            "sample_rate": sr,
            "duration_sec": Decimal(str(total_dur)),
            "lead_in_sec": Decimal(str(src_lead)),
            "tail_sec": Decimal(str(min(total_dur - src_lead, new_tail))),
            "section_name": src.payload.get("section_name", ""),
            "metrics": {
                "engine_id": "fx_dsp",
                "model_ref": fx_node.payload.get("preset") or fx_node.name or fx_node.id,
                "added_tail_sec": added_tail,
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
            label=label or f"FX: {src.label or src.id}",
        )
        return RenderExecution(node=node, audio_path=audio_path, cache_hit=False, warnings=())

    def _resolve_decimal_param(self, graph: ProvenanceGraph, payload: Mapping[str, Any], node_key: str, fallback_key: str, default: float) -> float:
        nid = payload.get(node_key)
        if nid:
            n = graph.get(str(nid))
            if n.kind != "decimal":
                raise TypeError(f"Parameter node `{nid}` must be `decimal`, got `{n.kind}`")
            return float(n.as_decimal())
        return float(Decimal(payload.get(fallback_key, default)))

    def _resolve_fx_modules(self, graph: ProvenanceGraph, payload: Mapping[str, Any]) -> list[dict[str, Any]]:
        fx_id = payload.get("fx_chain_node_id")
        if fx_id:
            fx_node = graph.get(str(fx_id))
            if fx_node.kind != "fx_chain":
                raise TypeError(f"FX node `{fx_id}` must be `fx_chain`, got `{fx_node.kind}`")
            return list(fx_node.payload.get("modules") or ())
        return list(payload.get("fx") or ())

    def _resolve_sidechain_buffers(
        self,
        graph: ProvenanceGraph,
        modules: Sequence[Mapping[str, Any]],
        *,
        bpm: float,
        sample_rate: int,
        visiting: set[str],
        routed_buffers: Mapping[str, tuple[np.ndarray, float, float]] | None = None,
        auto_by_target: Mapping[tuple[str, str], list[tuple[float, float, list[dict[str, Any]]]]] | None = None,
        board_channels_by_key: Mapping[str, str] | None = None,
    ) -> dict[str, np.ndarray]:
        out: dict[str, np.ndarray] = {}
        for mod in modules:
            if not mod.get("enabled", True):
                continue
            raw_sc_key = str(mod.get("sidechain_channel_key") or "").strip()
            if raw_sc_key:
                sc_key = self._norm_ch_key(raw_sc_key)
                map_k = f"key:{sc_key}"
                if map_k not in out:
                    tgt_cid = (board_channels_by_key or {}).get(sc_key)
                    if tgt_cid and tgt_cid in graph and tgt_cid not in visiting:
                        sc_arr, _lead, _tail = self._synthesize_mix_node(
                            graph,
                            tgt_cid,
                            bpm=bpm,
                            sample_rate=sample_rate,
                            send_inbox={},
                            visiting=set(visiting),
                            routed_buffers=routed_buffers,
                            auto_by_target=auto_by_target,
                            board_channels_by_key=board_channels_by_key,
                        )
                        out[map_k] = sc_arr
                    elif routed_buffers is not None and sc_key in routed_buffers:
                        out[map_k] = routed_buffers[sc_key][0]
            sc_id = str(mod.get("sidechain_node_id") or "").strip()
            if sc_id and sc_id not in out and sc_id in graph and sc_id not in visiting:
                sc_arr, _lead, _tail = self._synthesize_mix_node(
                    graph,
                    sc_id,
                    bpm=bpm,
                    sample_rate=sample_rate,
                    send_inbox={},
                    visiting=set(visiting),
                    routed_buffers=routed_buffers,
                    auto_by_target=auto_by_target,
                    board_channels_by_key=board_channels_by_key,
                )
                out[sc_id] = sc_arr
        return out

    @staticmethod
    def _mix_aligned_buffers(
        items: list[tuple[np.ndarray, float, float]], sample_rate: int
    ) -> tuple[np.ndarray, float, float]:
        """Align and sum `(stereo_audio, lead_in_sec, tail_sec)` buffers on their musical downbeat (`t=0`)."""
        if not items:
            return np.zeros((max(1, int(0.25 * sample_rate)), 2), dtype=np.float32), 0.0, 0.0
        max_lead = max(lead for _, lead, _ in items)
        max_post = 0.0
        max_core_end = 0.0
        for arr, lead, tail in items:
            dur = float(len(arr)) / float(sample_rate)
            post = max(0.0, dur - lead)
            max_post = max(max_post, post)
            max_core_end = max(max_core_end, max(0.0, post - tail))

        total_n = max(1, int(round((max_lead + max_post) * sample_rate)))
        out = np.zeros((total_n, 2), dtype=np.float64)
        for arr, lead, _tail in items:
            offset = max(0, int(round((max_lead - lead) * sample_rate)))
            end = min(total_n, offset + len(arr))
            if end > offset:
                out[offset:end] += arr[: end - offset].astype(np.float64)
        tail_sec = round(max(0.0, max_post - max_core_end), 4)
        return out.astype(np.float32), round(max_lead, 4), tail_sec

    def _synthesize_mix_node(
        self,
        graph: ProvenanceGraph,
        node_id: str,
        *,
        bpm: float,
        sample_rate: int,
        send_inbox: dict[str, list[tuple[np.ndarray, float, float]]],
        visiting: set[str],
        routed_buffers: Mapping[str, tuple[np.ndarray, float, float]] | None = None,
        auto_by_target: Mapping[tuple[str, str], list[tuple[float, float, list[dict[str, Any]]]]] | None = None,
        consumed_keys: set[str] | None = None,
        is_root_board: bool = False,
        tempo_map: Any | None = None,
        board_channels_by_key: Mapping[str, str] | None = None,
    ) -> tuple[np.ndarray, float, float]:
        """Recursively render a `mix_board`, `mix_channel`, `track`, or `realization` into aligned stereo audio."""
        if node_id in visiting:
            raise ValueError(f"Cycle encountered while rendering mix graph at `{node_id}`")
        node = graph.get(node_id)

        if node.kind == "realization":
            arr, _ = self.blob_store.get_audio(str(node.payload["audio_sha256"]), target_sr=sample_rate)
            return arr, float(Decimal(node.payload.get("lead_in_sec", "0"))), float(Decimal(node.payload.get("tail_sec", "0")))

        if node.kind == "track":
            arr, _dur, lead, tail, _ = self._synthesize_track_audio(graph, node, bpm=bpm, sample_rate=sample_rate)
            return arr, lead, tail

        visiting.add(node_id)
        autos = auto_by_target or {}
        try:
            if node.kind == "mix_channel":
                p = node.payload
                ch_key = self._norm_ch_key(str(p.get("channel_key") or p.get("name", "")))
                inputs_to_sum: list[tuple[np.ndarray, float, float]] = []
                # Track-against-Mixer routed audio arrives here by channel_key!
                if routed_buffers is not None and ch_key in routed_buffers:
                    inputs_to_sum.append(routed_buffers[ch_key])
                    if consumed_keys is not None:
                        consumed_keys.add(ch_key)
                src_id = p.get("source_node_id")
                if not src_id and p.get("placements"):
                    src_id = p["placements"][0].get("realization_id")
                if src_id:
                    inputs_to_sum.append(
                        self._synthesize_mix_node(
                            graph,
                            str(src_id),
                            bpm=bpm,
                            sample_rate=sample_rate,
                            send_inbox=send_inbox,
                            visiting=visiting,
                            routed_buffers=routed_buffers,
                            auto_by_target=auto_by_target,
                            consumed_keys=consumed_keys,
                        )
                    )
                if node_id in send_inbox:
                    inputs_to_sum.extend(send_inbox[node_id])

                raw_buf, lead, tail = self._mix_aligned_buffers(inputs_to_sum, sample_rate)
                modules = self._resolve_fx_modules(graph, p)
                sc_bufs = self._resolve_sidechain_buffers(
                    graph,
                    modules,
                    bpm=bpm,
                    sample_rate=sample_rate,
                    visiting=visiting,
                    routed_buffers=routed_buffers,
                    auto_by_target=auto_by_target,
                    board_channels_by_key=board_channels_by_key,
                )
                fx_kc = collect_fx_knob_curves(
                    autos,
                    fx_chain_id=str(p.get("fx_chain_node_id") or ""),
                    channel_key=ch_key,
                    modules=modules,
                    num_samples=len(raw_buf),
                    sample_rate=sample_rate,
                    bpm=bpm,
                    lead_in_sec=lead,
                    tempo_map=tempo_map,
                )
                proc_buf, added_tail = process_fx_chain(
                    raw_buf, sample_rate, modules, extend_tail=True, sidechain_buffers=sc_bufs, fx_knob_curves=fx_kc or None
                )
                tail = round(tail + added_tail, 4)

                base_gain = self._resolve_decimal_param(graph, p, "gain_node_id", "gain_db", 0.0)
                base_pan = self._resolve_decimal_param(graph, p, "pan_node_id", "pan", 0.0)
                g_segs = autos.get((ch_key, "gain_db"), [])
                p_segs = autos.get((ch_key, "pan"), [])
                gain_param: float | np.ndarray = (
                    evaluate_automation_samples(g_segs, num_samples=len(proc_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=base_gain, tempo_map=tempo_map)
                    if g_segs
                    else base_gain
                )
                pan_param: float | np.ndarray = (
                    evaluate_automation_samples(p_segs, num_samples=len(proc_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=base_pan, tempo_map=tempo_map)
                    if p_segs
                    else base_pan
                )
                out_buf = apply_gain_and_pan(proc_buf, gain_param, pan_param)

                # Dispatch dynamic channel-targeted Sends (including `send.<id>` automation, `SPEC-089`)!
                for s in (p.get("sends") if isinstance(p.get("sends"), list) else ()):
                    tgt = str(s["target_channel_id"])
                    lvl = self._resolve_decimal_param(graph, s, "level_node_id", "level", 0.0)
                    t_ck = self._norm_ch_key(str(graph.get(tgt).payload.get("channel_key") or tgt)) if tgt in graph else ""
                    s_segs = resolve_send_auto_segments(autos, ch_key, str(s.get("send_id") or ""), t_ck)
                    fed = render_send_feed(proc_buf if s.get("pre_fader") else out_buf, base_level=lvl, send_segs=s_segs, sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, tempo_map=tempo_map)
                    if fed is not None:
                        send_inbox.setdefault(tgt, []).append((fed, lead, tail))

                return out_buf, lead, tail

            if node.kind == "mix_board":
                p = node.payload
                board_key = "master" if is_root_board else self._norm_ch_key(str(p.get("name", "")))
                child_ids = list(p.get("channel_ids") or ())
                child_nodes = [graph.get(cid) for cid in child_ids if cid in graph]
                local_ch_map: dict[str, str] = dict(board_channels_by_key or {})
                for cn in child_nodes:
                    if cn.kind == "mix_channel":
                        local_ch_map[self._norm_ch_key(str(cn.payload.get("channel_key") or cn.payload.get("name", "")))] = cn.id
                any_solo = any(bool(cn.payload.get("solo", False)) for cn in child_nodes)

                send_targets: set[str] = set()
                for cn in child_nodes:
                    sends = cn.payload.get("sends")
                    if isinstance(sends, list):
                        for s in sends:
                            send_targets.add(str(s["target_channel_id"]))
                ordered_children = [cn for cn in child_nodes if cn.id not in send_targets] + [
                    cn for cn in child_nodes if cn.id in send_targets
                ]

                summed_items: list[tuple[np.ndarray, float, float]] = []
                if node_id in send_inbox:
                    summed_items.extend(send_inbox[node_id])

                board_muted = {str(c).strip() for c in (p.get("muted_channel_ids") or ()) if str(c).strip()}

                def _mark_consumed(sub_n: Node, vis_m: set[str]) -> None:
                    if consumed_keys is None or sub_n.id in vis_m:
                        return
                    vis_m.add(sub_n.id)
                    if sub_n.kind == "mix_channel":
                        ck_m = self._norm_ch_key(str(sub_n.payload.get("channel_key") or sub_n.payload.get("name", "")))
                        if ck_m:
                            consumed_keys.add(ck_m)
                    elif sub_n.kind == "mix_board":
                        for sc_id in sub_n.payload.get("channel_ids") or ():
                            if str(sc_id) in graph:
                                _mark_consumed(graph.get(str(sc_id)), vis_m)

                for cn in ordered_children:
                    muted = (
                        bool(cn.payload.get("mute", False))
                        or (cn.id in board_muted)
                        or (any_solo and not bool(cn.payload.get("solo", False)))
                    )
                    if muted and cn.id not in send_targets:
                        _mark_consumed(cn, set())
                        continue
                    c_buf, c_lead, c_tail = self._synthesize_mix_node(
                        graph,
                        cn.id,
                        bpm=bpm,
                        sample_rate=sample_rate,
                        send_inbox=send_inbox,
                        visiting=visiting,
                        routed_buffers=routed_buffers,
                        auto_by_target=auto_by_target,
                        consumed_keys=consumed_keys,
                        tempo_map=tempo_map,
                        board_channels_by_key=local_ch_map,
                    )
                    if not muted:
                        summed_items.append((c_buf, c_lead, c_tail))

                raw_buf, lead, tail = self._mix_aligned_buffers(summed_items, sample_rate)
                modules = self._resolve_fx_modules(graph, p)
                sc_bufs = self._resolve_sidechain_buffers(
                    graph,
                    modules,
                    bpm=bpm,
                    sample_rate=sample_rate,
                    visiting=visiting,
                    routed_buffers=routed_buffers,
                    auto_by_target=auto_by_target,
                    board_channels_by_key=board_channels_by_key,
                )
                fx_kc = collect_fx_knob_curves(
                    autos,
                    fx_chain_id=str(p.get("fx_chain_node_id") or ""),
                    channel_key=board_key,
                    modules=modules,
                    num_samples=len(raw_buf),
                    sample_rate=sample_rate,
                    bpm=bpm,
                    lead_in_sec=lead,
                    tempo_map=tempo_map,
                )
                proc_buf, added_tail = process_fx_chain(
                    raw_buf, sample_rate, modules, extend_tail=True, sidechain_buffers=sc_bufs, fx_knob_curves=fx_kc or None
                )
                tail = round(tail + added_tail, 4)
                base_gain = self._resolve_decimal_param(graph, p, "gain_node_id", "gain_db", 0.0)
                base_pan = self._resolve_decimal_param(graph, p, "pan_node_id", "pan", 0.0)
                g_segs = autos.get((board_key, "gain_db"), [])
                p_segs = autos.get((board_key, "pan"), [])
                gain_param = (
                    evaluate_automation_samples(g_segs, num_samples=len(proc_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=base_gain, tempo_map=tempo_map)
                    if g_segs
                    else base_gain
                )
                pan_param = (
                    evaluate_automation_samples(p_segs, num_samples=len(proc_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=base_pan, tempo_map=tempo_map)
                    if p_segs
                    else base_pan
                )
                out_buf = apply_gain_and_pan(proc_buf, gain_param, pan_param)

                for s in (p.get("sends") if isinstance(p.get("sends"), list) else ()):
                    tgt = str(s["target_channel_id"])
                    lvl = self._resolve_decimal_param(graph, s, "level_node_id", "level", 0.0)
                    t_ck = self._norm_ch_key(str(graph.get(tgt).payload.get("channel_key") or tgt)) if tgt in graph else ""
                    s_segs = resolve_send_auto_segments(autos, board_key, str(s.get("send_id") or ""), t_ck)
                    fed = render_send_feed(proc_buf if s.get("pre_fader") else out_buf, base_level=lvl, send_segs=s_segs, sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, tempo_map=tempo_map)
                    if fed is not None:
                        send_inbox.setdefault(tgt, []).append((fed, lead, tail))
                return out_buf, lead, tail

            raise TypeError(f"Unsupported node kind `{node.kind}` inside mix graph (`{node_id}`)")
        finally:
            visiting.discard(node_id)

    def _board_has_direct_sources(
        self,
        graph: ProvenanceGraph,
        board_id: str,
        *,
        visiting: set[str] | None = None,
    ) -> bool:
        """Return True if any channel (or nested submix board) in `board_id` has direct audio sources."""
        seen = visiting if visiting is not None else set()
        if board_id in seen or board_id not in graph:
            return False
        seen.add(board_id)
        node = graph.get(board_id)
        if node.kind == "mix_channel":
            if str(node.payload.get("source_node_id") or "").strip():
                return True
            return bool(node.payload.get("placements"))
        if node.kind == "mix_board":
            for cid in node.payload.get("channel_ids") or ():
                if self._board_has_direct_sources(graph, str(cid), visiting=seen):
                    return True
        return False

    def _find_arrangement_for_board(self, graph: ProvenanceGraph) -> Node | None:
        """Return `#project.arrangement` (or first track with clips) for unified `mixer.bounce` auto-routing."""
        arr = graph.get_tag_node("project.arrangement")
        if arr is not None and arr.kind == "track" and (arr.payload.get("clips") or ()):
            return arr
        for tr in graph.nodes(kind="track"):
            if tr.payload.get("clips"):
                return tr
        return None

    def bounce_mix_board(
        self,
        graph: ProvenanceGraph,
        board_id: str,
        *,
        bpm_node_id: str | None = None,
        sample_rate: int = 48000,
        node_id: str | None = None,
        name: str = "",
        label: str = "",
    ) -> RenderExecution:
        """Render a recursive `mix_board` (with submixes, FX chains, and dynamic channel Sends) into a `Realization`.

        When none of the board's channels bind a direct `source_node_id`, automatically routes
        `#project.arrangement` (or the first populated `track`) through the board (`WRK-047`).
        """
        board = graph.get(board_id)
        if board.kind != "mix_board":
            raise TypeError(f"Expected `mix_board` node, got `{board.kind}` ({board_id})")
        bpm, _key, ctx_inputs = self._resolve_bpm_and_key(
            graph, bpm_node_id=bpm_node_id, key_node_id=None, song_map_id=None
        )
        inputs: dict[str, str] = {"board": board.id}
        if "bpm" in ctx_inputs:
            inputs["bpm"] = ctx_inputs["bpm"]

        arr_node: Node | None = None
        if not self._board_has_direct_sources(graph, board.id):
            arr_node = self._find_arrangement_for_board(graph)
            if arr_node is not None:
                inputs["track"] = arr_node.id

        command = "mix.bounce"
        recipe_params = {"sample_rate": int(sample_rate)}
        cached = graph.find_derived(command, inputs, output_key="audio", params=recipe_params)
        if cached is not None and self.blob_store.has(cached.payload["audio_sha256"]):
            return RenderExecution(
                node=cached,
                audio_path=self.blob_store.path_for(cached.payload["audio_sha256"]),
                cache_hit=True,
                warnings=(),
            )

        warnings: tuple[str, ...] = ()
        if arr_node is not None:
            audio, lead_in_sec, tail_sec, _unmapped, warnings = self._synthesize_arrangement(
                graph, arr_node.id, board.id, bpm=bpm, sample_rate=int(sample_rate)
            )
            model_ref = f"arrangement:{arr_node.name or arr_node.id}"
        else:
            audio, lead_in_sec, tail_sec = self._synthesize_mix_node(
                graph, board.id, bpm=bpm, sample_rate=int(sample_rate), send_inbox={}, visiting=set()
            )
            model_ref = "recursive_dsp_mix"
        peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        if peak > 0.98:
            audio = (audio.astype(np.float64) * (0.98 / peak)).astype(np.float32)

        sha, audio_path = self.blob_store.put_audio(audio, int(sample_rate))
        dur_sec = round(float(len(audio)) / float(sample_rate), 4)
        payload = {
            "audio_sha256": sha,
            "sample_rate": int(sample_rate),
            "duration_sec": Decimal(str(dur_sec)),
            "lead_in_sec": Decimal(str(lead_in_sec)),
            "tail_sec": Decimal(str(min(max(0.0, dur_sec - lead_in_sec), tail_sec))),
            "section_name": board.payload["name"],
            "metrics": {
                "engine_id": "mix_board",
                "model_ref": model_ref,
                "channel_count": len(board.payload.get("channel_ids") or ()),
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
            label=label or f"Mix: {board.payload['name']}",
        )
        return RenderExecution(node=node, audio_path=audio_path, cache_hit=False, warnings=warnings)


    def _resolve_mixer_channel_key(
        self,
        graph: ProvenanceGraph,
        explicit_channel: str,
        st_label: str,
        voice: Node,
    ) -> str:
        """Pick explicit staff channel, or auto-match an existing `#project.master` channel before slug fallback."""
        ch = (explicit_channel or "").strip()
        if ch:
            return ch
        # Gather active Mixer board channels so default Piano/Vocal/Bass/Drums staves route into real faders & FX!
        board = graph.resolve_tag("project.master")
        if board is None:
            bds = graph.nodes(kind="mix_board")
            board = bds[0] if bds else None
        board_keys: list[str] = []
        if board is not None and board.kind == "mix_board":
            for cid in board.payload.get("channel_ids") or ():
                scid = str(cid)
                if scid in graph and graph.get(scid).kind == "mix_channel":
                    ck = str(graph.get(scid).payload.get("channel_key") or "").strip().lower()
                    if ck:
                        board_keys.append(ck)
        if board_keys:
            role = str(voice.payload.get("role", "instrument")).strip().lower()
            v_disp = self._node_disp(voice).lower()
            l_low = st_label.lower()
            inst = str((voice.payload.get("default_params") or {}).get("instrument", "")).lower()
            candidates = [self._norm_ch_key(st_label), self._norm_ch_key(v_disp), self._norm_ch_key(inst)]
            for cand in candidates:
                if cand and cand in board_keys:
                    return cand
            # Substring token match (e.g. `piano` in `Grand Piano (Stem Synth)` or `vocal` in `Finnish Vocal`)
            haystack = f"{l_low} {v_disp} {inst} {role}"
            for bk in board_keys:
                if bk != "room" and len(bk) >= 3 and bk in haystack:
                    return bk
        return self._norm_ch_key(st_label)

    def _build_score_track_payload(
        self,
        graph: ProvenanceGraph,
        score_id: str,
        *,
        seed: int = 42,
        track_name: str = "",
        engine_override: str | None = None,
        placeholder_only: bool = False,
    ) -> tuple[dict[str, Any], tuple[str, ...], int, int, tuple[str, ...], tuple[str, ...]]:
        """Render (or prepare async placeholders for) active staves of `score_id` and assemble canonical `track` payload (`SPEC-032`)."""
        score = graph.get(score_id)
        if score.kind != "score":
            raise TypeError(f"Expected `score` node, got `{score.kind}` ({score_id})")
        staves = list(score.payload.get("staves") or [])
        if not staves:
            raise ValueError(f"Score `{self._node_disp(score)}` has no staves to render.")

        any_solo = any(bool(s.get("solo")) for s in staves)
        active_staves = [
            s for s in staves
            if (bool(s.get("solo")) if any_solo else not bool(s.get("mute")))
        ]
        if not active_staves:
            raise ValueError(f"Score `{self._node_disp(score)}` has no audible (unmuted) staves.")

        fallback_voices = list(graph.nodes(kind="voice"))
        lanes: list[dict[str, Any]] = []
        clips: list[dict[str, Any]] = []
        real_ids: list[str] = []
        queued_ids: list[str] = []
        warnings: list[str] = []
        rendered_count = 0
        reused_count = 0
        max_bars = float(Decimal(str(score.payload.get("length_bars", 4))))

        for idx, st in enumerate(active_staves):
            pid = str(st.get("phrase_id", "")).strip()
            if not pid or pid not in graph:
                warnings.append(f"Staff `{st.get('staff_id', idx + 1)}` skipped: missing phrase `{pid}`.")
                continue
            phrase = graph.get(pid)
            if phrase.kind != "phrase":
                warnings.append(f"Staff `{st.get('staff_id', idx + 1)}` skipped: `{pid}` is `{phrase.kind}`, not `phrase`.")
                continue
            max_bars = max(max_bars, float(Decimal(str(phrase.payload.get("length_bars", 4)))))

            vid = str(st.get("voice_id", "")).strip()
            voice = graph.get(vid) if (vid and vid in graph and graph.get(vid).kind == "voice") else (fallback_voices[0] if fallback_voices else None)
            if voice is None:
                warnings.append(f"Staff `{st.get('staff_id', idx + 1)}` skipped: no voice available.")
                continue

            eng = engine_override
            if not eng:
                v_eng = str(voice.payload.get("engine_id", "guide_synth")).strip()
                eng = v_eng if v_eng in self._engines else "guide_synth"
            # Vocal voice with empty lyrics gracefully falls back to guide_synth so instrumental/sketch scores never abort
            lyrics_txt = self._extract_canonical_lyrics(graph, phrase, None)
            if str(voice.payload.get("role", "instrument")) == "vocal" and not lyrics_txt and eng != "guide_synth":
                warnings.append(f"Staff `{st.get('staff_id', idx + 1)}` has no lyrics; rendered via guide_synth.")
                eng = "guide_synth"

            if placeholder_only:
                rnode, cache_hit = self.prepare_realization_placeholder(
                    graph,
                    phrase_id=phrase.id,
                    voice_id=voice.id,
                    seed=int(seed),
                    engine_id=eng,
                )
                real_ids.append(rnode.id)
                if cache_hit and not graph.is_stale(rnode.id):
                    reused_count += 1
                else:
                    rendered_count += 1
                    if rnode.id not in queued_ids:
                        queued_ids.append(rnode.id)
                clip_src_id = rnode.id
            else:
                ex = self.render_realization(
                    graph,
                    phrase_id=phrase.id,
                    voice_id=voice.id,
                    seed=int(seed),
                    engine_id=eng,
                )
                real_ids.append(ex.node.id)
                warnings.extend(ex.warnings)
                if ex.cache_hit:
                    reused_count += 1
                else:
                    rendered_count += 1
                clip_src_id = ex.node.id

            st_label = str(st.get("label") or "").strip() or f"{self._node_disp(voice)} ({self._node_disp(phrase)})"
            ch_key = self._resolve_mixer_channel_key(graph, str(st.get("channel") or ""), st_label, voice)
            lid = f"lane_{idx + 1}"
            lanes.append({"lane_id": lid, "label": st_label, "default_channel": ch_key})
            clips.append(
                {
                    "clip_id": f"clip_{idx + 1}",
                    "source_node_id": clip_src_id,
                    "lane_id": lid,
                    "channel": ch_key,
                    "start_beat": Decimal("0"),
                    "gain_db": Decimal("0"),
                    "trim_start_sec": Decimal("0"),
                    "label": st_label,
                }
            )

        if not clips:
            raise ValueError(f"Score `{self._node_disp(score)}` produced no renderable clips.")

        t_name = (track_name or "").strip() or f"{self._node_disp(score)} (Track)"
        t_payload: dict[str, Any] = {
            "name": t_name,
            "length_bars": Decimal(str(int(round(max_bars)) if float(max_bars).is_integer() else round(max_bars, 4))),
            "lanes": lanes,
            "clips": clips,
        }
        ts = str(score.payload.get("time_sig") or "").strip()
        if ts and ts != "4/4":
            t_payload["time_sig"] = ts
        return t_payload, tuple(real_ids), rendered_count, reused_count, tuple(warnings), tuple(queued_ids)

    def _upsert_score_derived_track(
        self,
        graph: ProvenanceGraph,
        score_id: str,
        t_payload: Mapping[str, Any],
        *,
        seed: int,
        engine_override: str | None,
        track_id: str | None = None,
    ) -> Node:
        t_name = str(t_payload["name"])
        params = {"seed": int(seed), "engine_override": str(engine_override or "")}
        if track_id and track_id in graph and graph.get(track_id).kind == "track":
            tgt = graph.get(track_id)
            if tgt.is_editable:
                return graph.update_node(track_id, t_payload)
            return graph.recompute_stale(track_id, t_payload)

        # Reuse any existing derived Track for this score + engine_override (avoids duplicate Tracks on Sync!)
        existing_id: str | None = None
        for cand in graph.nodes(kind="track"):
            orig = cand.origin
            if (
                isinstance(orig, Derivation)
                and orig.command == "score.to_track"
                and orig.inputs.get("score") == (score_id,)
                and str(orig.params.get("engine_override", "")) == str(engine_override or "")
            ):
                existing_id = cand.id
                if int(orig.params.get("seed", 42)) == int(seed):
                    break
        if existing_id is not None:
            if graph.is_stale(existing_id) or graph.get(existing_id).payload != graph.registry.validate_and_normalize("track", t_payload):
                return graph.recompute_stale(existing_id, t_payload)
            return graph.get(existing_id)

        return graph.derive(
            "score.to_track",
            inputs={"score": score_id},
            kind="track",
            payload=t_payload,
            params=params,
            name=t_name,
            label=t_name,
            metadata={"source_score_id": score_id},
        )

    def render_score_to_track(
        self,
        graph: ProvenanceGraph,
        score_id: str,
        *,
        seed: int = 42,
        track_name: str = "",
        engine_override: str | None = None,
        track_id: str | None = None,
    ) -> ScoreToTrackResult:
        """Derive (or refresh) a provenance-linked multi-lane `track` node from a `score` node."""
        t_payload, real_ids, rendered_count, reused_count, warnings, _q = self._build_score_track_payload(
            graph,
            score_id,
            seed=seed,
            track_name=track_name,
            engine_override=engine_override,
            placeholder_only=False,
        )
        track_node = self._upsert_score_derived_track(
            graph, score_id, t_payload, seed=seed, engine_override=engine_override, track_id=track_id
        )
        return ScoreToTrackResult(
            track_node=track_node,
            realization_ids=real_ids,
            rendered_count=rendered_count,
            reused_count=reused_count,
            warnings=warnings,
        )

    def prepare_score_to_track_async(
        self,
        graph: ProvenanceGraph,
        score_id: str,
        *,
        seed: int = 42,
        track_name: str = "",
        engine_override: str | None = None,
        track_id: str | None = None,
    ) -> tuple[ScoreToTrackResult, tuple[str, ...]]:
        """Non-blocking `< 2 ms` Score→Track prep: creates `pending=True` staff take placeholders and derives/syncs the Track."""
        t_payload, real_ids, rendered_count, reused_count, warnings, queued_ids = self._build_score_track_payload(
            graph,
            score_id,
            seed=seed,
            track_name=track_name,
            engine_override=engine_override,
            placeholder_only=True,
        )
        track_node = self._upsert_score_derived_track(
            graph, score_id, t_payload, seed=seed, engine_override=engine_override, track_id=track_id
        )
        return (
            ScoreToTrackResult(
                track_node=track_node,
                realization_ids=real_ids,
                rendered_count=rendered_count,
                reused_count=reused_count,
                warnings=warnings,
            ),
            queued_ids,
        )

    def freeze_track_drafts(
        self,
        graph: ProvenanceGraph,
        track_id: str,
        *,
        seed: int = 42,
        engine_override: str | None = None,
        placeholder_only: bool = False,
    ) -> dict[str, Any]:
        """Convert all direct `draft_phrase` clips on `track_id` into canonical rendered `realization` clips (`SPEC-063`)."""
        tr = graph.get(track_id)
        if tr.kind != "track":
            raise TypeError(f"Expected `track` node, got `{tr.kind}` ({track_id})")
        if not tr.is_editable:
            raise ValueError(f"Track `{track_id}` is derived; thaw it before freezing drafts.")

        clips = [dict(c) for c in (tr.payload.get("clips") or ())]
        chord_lids = chord_lane_ids(tr)
        voices = graph.nodes(kind="voice")
        default_vid = voices[0].id if voices else ""
        frozen_ids: list[str] = []
        queued_ids: list[str] = []
        warnings: list[str] = []
        changed = False

        for cl in clips:
            if str(cl.get("lane_id") or "") in chord_lids:
                continue
            src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            if not src_id or src_id not in graph:
                continue
            src = graph.get(src_id)
            if src.kind != "phrase":
                continue
            vid = str(cl.get("voice_node_id") or "").strip() or default_vid
            if not vid or vid not in graph or graph.get(vid).kind != "voice":
                raise ValueError(f"Draft clip `{cl.get('clip_id')}` needs a valid voice to freeze.")
            vnode = graph.get(vid)
            eng = (engine_override or "").strip()
            if not eng:
                v_eng = str(vnode.payload.get("engine_id", "guide_synth")).strip()
                eng = v_eng if v_eng in self._engines else "guide_synth"
            lyrics_txt = self._extract_canonical_lyrics(graph, src, None)
            if str(vnode.payload.get("role", "instrument")) == "vocal" and not lyrics_txt and eng != "guide_synth":
                warnings.append(f"Draft clip `{cl.get('clip_id')}` has no lyrics; rendered via guide_synth.")
                eng = "guide_synth"

            if placeholder_only:
                rnode, cache_hit = self.prepare_realization_placeholder(
                    graph, phrase_id=src.id, voice_id=vid, seed=int(seed), engine_id=eng
                )
                rid = rnode.id
                if not cache_hit or graph.is_stale(rid):
                    if rid not in queued_ids:
                        queued_ids.append(rid)
            else:
                ex = self.render_realization(
                    graph, phrase_id=src.id, voice_id=vid, seed=int(seed), engine_id=eng
                )
                rid = ex.node.id
                warnings.extend(ex.warnings)
            cl["source_node_id"] = rid
            cl["realization_id"] = rid
            cl.pop("voice_node_id", None)
            frozen_ids.append(rid)
            changed = True

        updated = graph.update_node(track_id, {**tr.payload, "clips": clips}) if changed else tr
        return {
            "track_node": updated,
            "frozen_ids": tuple(frozen_ids),
            "queued_ids": tuple(queued_ids),
            "warnings": tuple(warnings),
        }

    def find_existing_phrase_voice_take(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        voice_id: str,
        *,
        preferred_engine_id: str | None = None,
        include_pending: bool = False,
    ) -> Node | None:
        """Find the best existing derived `realization` take matching `(phrase_id, voice_id)`."""
        pref_eng = (preferred_engine_id or "").strip()
        if not pref_eng and voice_id in graph and graph.get(voice_id).kind == "voice":
            pref_eng = str(graph.get(voice_id).payload.get("engine_id") or "").strip()

        best_node: Node | None = None
        best_score: tuple[int, int, int, int, int] = (-1, -1, -1, -1, -1)
        for idx, n in enumerate(graph.nodes(kind="realization")):
            if not n.is_derived or n.origin is None or not hasattr(n.origin, "inputs"):
                continue
            inp = n.origin.inputs
            if (inp.get("phrase") or ()) != (phrase_id,) or (inp.get("voice") or ()) != (voice_id,):
                continue
            is_pend = bool(n.payload.get("pending"))
            if is_pend and not include_pending:
                continue
            sha = str(n.payload.get("audio_sha256") or "")
            has_blob = 1 if (not is_pend and sha and self.blob_store.has(sha)) else 0
            if not is_pend and not has_blob:
                continue
            fresh = 0 if graph.is_stale(n.id) else 1
            eng_used = str((n.payload.get("metrics") or {}).get("engine_id") or (n.origin.params or {}).get("engine_id") or "")
            eng_match = 1 if (pref_eng and eng_used == pref_eng) else 0
            ready = 0 if is_pend else 1
            score = (ready, fresh, eng_match, has_blob, idx)
            if score > best_score:
                best_score = score
                best_node = n
        return best_node

    def resolve_or_render_phrase_take(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        voice_id: str,
        *,
        seed: int = 42,
        engine_override: str | None = None,
        placeholder_only: bool = False,
    ) -> dict[str, Any]:
        """Return an existing `(phrase_id, voice_id)` take if present, else render/queue one cleanly."""
        ph = graph.get(phrase_id)
        if ph.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{ph.kind}` ({phrase_id})")
        vo = graph.get(voice_id)
        if vo.kind != "voice":
            raise TypeError(f"Expected `voice` node, got `{vo.kind}` ({voice_id})")

        eng = (engine_override or "").strip()
        if not eng:
            v_eng = str(vo.payload.get("engine_id", "guide_synth")).strip()
            eng = v_eng if v_eng in self._engines else "guide_synth"

        warnings: list[str] = []
        existing = self.find_existing_phrase_voice_take(
            graph, phrase_id, voice_id, preferred_engine_id=eng, include_pending=placeholder_only
        )
        if existing is not None:
            is_pend = bool(existing.payload.get("pending"))
            queued = (existing.id,) if (placeholder_only and is_pend) else ()
            return {
                "take_node": existing,
                "reused": not is_pend,
                "queued_ids": queued,
                "warnings": tuple(warnings),
            }

        lyrics_txt = self._extract_canonical_lyrics(graph, ph, None)
        if str(vo.payload.get("role", "instrument")) == "vocal" and not lyrics_txt and eng != "guide_synth":
            warnings.append(f"Phrase `{ph.name or ph.id}` has no lyrics; rendered via guide_synth.")
            eng = "guide_synth"

        if placeholder_only:
            rnode, cache_hit = self.prepare_realization_placeholder(
                graph, phrase_id=ph.id, voice_id=vo.id, seed=int(seed), engine_id=eng
            )
            queued = () if (cache_hit and not graph.is_stale(rnode.id)) else (rnode.id,)
            return {
                "take_node": rnode,
                "reused": bool(cache_hit and not queued),
                "queued_ids": queued,
                "warnings": tuple(warnings),
            }

        ex = self.render_realization(graph, phrase_id=ph.id, voice_id=vo.id, seed=int(seed), engine_id=eng)
        warnings.extend(ex.warnings)
        return {
            "take_node": ex.node,
            "reused": bool(ex.cache_hit),
            "queued_ids": (),
            "warnings": tuple(warnings),
        }
