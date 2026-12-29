"""DAG-driven studio command orchestrator (`engine/runner.py`)."""
from __future__ import annotations

from core.tuning import resolve_effective_tuning_spec
from .runner_mix import RunnerMixMixin
from .runner_procedural import RunnerProceduralMixin
from .runner_shared import *  # noqa: F401,F403


class StudioRunner(RunnerProceduralMixin, RunnerMixMixin):
    """Executes deterministic DAG commands & audio renders with pre-GPU idempotency."""

    def __init__(
        self,
        blob_store: AudioBlobStore,
        engines: Mapping[str, AudioEngine] | None = None,
    ) -> None:
        self.blob_store = blob_store
        self._engines: dict[str, AudioEngine] = dict(engines or {})
        if "guide_synth" not in self._engines:
            self._engines["guide_synth"] = GuideSynthEngine()

    def register_engine(self, engine: AudioEngine) -> None:
        self._engines[engine.engine_id] = engine

    def get_engine(self, engine_id: str) -> AudioEngine:
        if engine_id not in self._engines:
            raise KeyError(
                f"AudioEngine `{engine_id}` is not registered (available: {', '.join(sorted(self._engines))})"
            )
        return self._engines[engine_id]

    @staticmethod
    def _resolve_wasm_base_knobs(voice: Node, params: Mapping[str, Any] | None = None) -> dict[str, float]:
        """Resolve baseline WASM knob values (cartridge defaults overlaid with voice/render knobs) for P-Lock restore."""
        out: dict[str, float] = {}
        if str(voice.payload.get("engine_id") or "").strip().lower() == "wasm_synth":
            cid = str(voice.payload.get("model_ref") or (voice.payload.get("default_params") or {}).get("cartridge_id") or "").strip()
            if cid:
                try:
                    from .wasm_cartridge import resolve_cartridge

                    out.update(resolve_cartridge(cid).default_knob_values())
                except Exception:
                    pass
        for src in ((voice.payload.get("default_params") or {}).get("knobs"), (params or {}).get("knobs")):
            if isinstance(src, Mapping):
                for k, v in src.items():
                    try:
                        out[str(k)] = float(v)
                    except (TypeError, ValueError):
                        continue
        return out

    @staticmethod
    def _prepare_phrase_render_spec(
        phrase: Node,
        *,
        bpm: float,
        seed: int = 42,
        base_knobs: Mapping[str, float] | None = None,
    ) -> tuple[tuple[dict[str, Any], ...], float, float, float, float | None]:
        """Prepare `(render_notes, req_length_bars, bpb, phrase_lead_sec, phrase_core_sec)` honoring Front/Back tails (`SPEC-052`) & Elektron steps (`SPEC-068`)."""
        from core.step_seq import evaluate_step_sequencer_phrase, has_elektron_features

        bpb = beats_per_bar(phrase.payload.get("time_sig", "4/4"))
        core_bars = float(Decimal(phrase.payload["length_bars"]))
        lead_b = float(Decimal(str(phrase.payload.get("lead_in_beats", "0"))))
        tail_b = float(Decimal(str(phrase.payload.get("tail_out_beats", "0"))))
        if has_elektron_features(phrase.payload):
            eval_notes, _pl = evaluate_step_sequencer_phrase(
                phrase.payload, seed=seed, base_knobs=base_knobs, lead_in_beats=lead_b
            )
            raw_notes = tuple(eval_notes)
        else:
            raw_notes = tuple(phrase.payload["notes"])
        if lead_b <= 1e-6 and tail_b <= 1e-6:
            return raw_notes, core_bars, bpb, 0.0, None
        spb = 60.0 / max(20.0, float(bpm))
        core_beats = core_bars * bpb
        shifted: list[dict[str, Any]] = []
        for nt in raw_notes:
            nc = dict(nt)
            sb = float(Decimal(str(nc.get("start_beat", "0")))) + lead_b
            nc["start_beat"] = str(round(max(0.0, sb), 4))
            shifted.append(nc)
        req_bars = (lead_b + core_beats + tail_b) / max(0.25, bpb)
        return tuple(shifted), req_bars, bpb, round(lead_b * spb, 4), round(core_beats * spb, 4)

    @classmethod
    def collect_effective_phrase_knob_curves(
        cls,
        graph: ProvenanceGraph,
        phrase: Node,
        voice: Node,
        *,
        seed: int = 42,
        params: Mapping[str, Any] | None = None,
    ) -> dict[str, list[tuple[float, float, list[dict[str, Any]]]]]:
        """Merge `phrase.automations` and Elektron per-step `p_locks` into WASM `knob_curves` (`SPEC-068`)."""
        from core.step_seq import evaluate_step_sequencer_phrase, has_elektron_features, merge_knob_curves

        lead_b = float(Decimal(str(phrase.payload.get("lead_in_beats", 0) or 0)))
        phr_kcurves, _cids, _sig = cls.collect_phrase_knob_curves(graph, phrase, lead_in_beats=lead_b)
        plock_curves: dict[str, list[tuple[float, float, list[dict[str, Any]]]]] = {}
        if has_elektron_features(phrase.payload):
            bk = cls._resolve_wasm_base_knobs(voice, params)
            _en, plock_curves = evaluate_step_sequencer_phrase(
                phrase.payload, seed=seed, base_knobs=bk, lead_in_beats=lead_b
            )
        return merge_knob_curves(phr_kcurves, plock_curves)

    @staticmethod
    def collect_phrase_vocal_curves(
        graph: ProvenanceGraph,
        phrase: Node,
        *,
        lead_in_beats: float = 0.0,
    ) -> tuple[dict[str, list[tuple[float, float, list[dict[str, Any]]]]], list[str]]:
        """Resolve `phrase.automations` targeting `vocal.{loudness,effort,brightness,breathiness}` (`SPEC-070`)."""
        raw_autos = phrase.payload.get("automations") or ()
        if not raw_autos:
            return {}, []
        out: dict[str, list[tuple[float, float, list[dict[str, Any]]]]] = {}
        cids: list[str] = []
        lb = float(lead_in_beats)
        for au in raw_autos:
            if not isinstance(au, Mapping):
                continue
            cid = str(au.get("curve_node_id") or "").strip()
            param = str(au.get("param") or "").strip().lower()
            if not cid or cid not in graph or not param.startswith("vocal."):
                continue
            cn = graph.get(cid)
            if cn.kind != "curve":
                continue
            pts = list(cn.payload.get("points") or ())
            if not pts:
                continue
            vk = param[6:].strip()
            if vk not in ("loudness", "effort", "brightness", "breathiness"):
                continue
            if cid not in cids:
                cids.append(cid)
            sb = float(Decimal(str(au.get("start_beat", 0)))) + lb
            dur = float(Decimal(str(au.get("duration_beats", 4))))
            out.setdefault(vk, []).append((sb, dur, [dict(pt) for pt in pts]))
        return out, cids

    def _collect_sibling_context_clips(
        self,
        graph: ProvenanceGraph,
        phrase: Node,
        voice: Node,
        *,
        target_realization_id: str | None = None,
        seed: int | None = None,
    ) -> tuple[float, list[tuple[Mapping[str, Any], Node]]]:
        """Find overlapping sibling rendered clips on the active Track for `WRK-007-full` context conditioning.

        Recursively flattens nested sub-tracks and resolves `target_beat` with strict priority:
          1. Exact `target_realization_id` placement (so distinct takes of the SAME phrase at Bar 5 vs Bar 21
             each get their own section's band context — `BUG-080`).
          2. Matching `(phrase.id, voice.id, seed)` realization placement.
          3. Matching `draft` `(phrase_id, voice_id)` placement (so even the first render gets its bar's context).
          4. First matching `(phrase.id, voice.id)` realization placement (else `0.0`).
        """
        tracks = [t for t in graph.nodes(kind="track") if t.payload.get("clips")]
        if not tracks:
            return 0.0, []

        def _flatten_track_entries(
            tr: Node,
            *,
            offset_beat: float = 0.0,
            offset_gain_db: float = 0.0,
            visited: set[str] | None = None,
        ) -> list[dict[str, Any]]:
            vis = set() if visited is None else set(visited)
            if tr.id in vis:
                return []
            vis.add(tr.id)
            lanes = {str(l.get("lane_id") or ""): l for l in (tr.payload.get("lanes") or ()) if isinstance(l, Mapping)}
            any_solo = any(bool(l.get("solo")) for l in lanes.values())
            out_entries: list[dict[str, Any]] = []
            for cl in tr.payload.get("clips") or ():
                if not isinstance(cl, Mapping):
                    continue
                lid = str(cl.get("lane_id") or "")
                lane = lanes.get(lid) or {}
                if bool(cl.get("muted")) or bool(lane.get("muted")) or (any_solo and not bool(lane.get("solo"))):
                    continue
                abs_b = offset_beat + float(Decimal(str(cl.get("start_beat", 0) or 0)))
                eff_gain = offset_gain_db + float(Decimal(str(cl.get("gain_db", 0) or 0)))
                rid = str(cl.get("source_node_id") or cl.get("realization_id") or cl.get("source_id") or "").strip()
                pid_cl = str(cl.get("phrase_id") or "").strip()
                vid_cl = str(cl.get("voice_id") or lane.get("voice_id") or "").strip()
                if rid and rid in graph:
                    src = graph.get(rid)
                    if src.kind == "track":
                        out_entries.extend(
                            _flatten_track_entries(src, offset_beat=abs_b, offset_gain_db=eff_gain, visited=vis)
                        )
                        continue
                    if src.kind == "phrase":
                        out_entries.append({
                            "abs_beat": abs_b,
                            "gain_db": eff_gain,
                            "trim_start_sec": float(Decimal(str(cl.get("trim_start_sec", 0) or 0))),
                            "trim_end_sec": float(Decimal(str(cl.get("trim_end_sec", 0) or 0))),
                            "realization_id": "",
                            "realization": None,
                            "phrase_id": src.id,
                            "voice_id": vid_cl,
                        })
                        continue
                    if src.kind == "realization":
                        out_entries.append({
                            "abs_beat": abs_b,
                            "gain_db": eff_gain,
                            "trim_start_sec": float(Decimal(str(cl.get("trim_start_sec", 0) or 0))),
                            "trim_end_sec": float(Decimal(str(cl.get("trim_end_sec", 0) or 0))),
                            "realization_id": src.id,
                            "realization": src,
                            "phrase_id": pid_cl,
                            "voice_id": vid_cl,
                        })
                        continue
                if pid_cl and pid_cl in graph and graph.get(pid_cl).kind == "phrase":
                    out_entries.append({
                        "abs_beat": abs_b,
                        "gain_db": eff_gain,
                        "trim_start_sec": 0.0,
                        "trim_end_sec": 0.0,
                        "realization_id": "",
                        "realization": None,
                        "phrase_id": pid_cl,
                        "voice_id": vid_cl,
                    })
            return out_entries

        def _entry_matches_self(ent: Mapping[str, Any]) -> bool:
            rn = ent.get("realization")
            if rn is not None:
                if target_realization_id and rn.id == target_realization_id:
                    return True
                if isinstance(rn.origin, Derivation):
                    v_in = rn.origin.inputs.get("voice", ())
                    if voice.id in v_in:
                        return True
            if ent.get("voice_id") == voice.id:
                return True
            return False

        def _resolve_target_beat_in(entries: Sequence[Mapping[str, Any]]) -> float | None:
            # Priority 1: exact target_realization_id placement
            if target_realization_id:
                for ent in entries:
                    if ent.get("realization_id") == target_realization_id:
                        return float(ent["abs_beat"])
            # Priority 2: matching (phrase, voice, seed) realization placement
            if seed is not None:
                for ent in entries:
                    rn = ent.get("realization")
                    if rn is not None and isinstance(rn.origin, Derivation):
                        if (
                            phrase.id in rn.origin.inputs.get("phrase", ())
                            and voice.id in rn.origin.inputs.get("voice", ())
                        ):
                            try:
                                if int(rn.origin.params.get("seed", -999999)) == int(seed):
                                    return float(ent["abs_beat"])
                            except (TypeError, ValueError):
                                pass
            # Priority 3: draft (phrase_id, voice_id) clip placement
            for ent in entries:
                if ent.get("realization") is None and ent.get("phrase_id") == phrase.id:
                    ev_vid = str(ent.get("voice_id") or "")
                    if ev_vid == voice.id or not ev_vid:
                        return float(ent["abs_beat"])
            # Priority 4: first matching (phrase, voice) realization placement
            for ent in entries:
                rn = ent.get("realization")
                if rn is not None and isinstance(rn.origin, Derivation):
                    if (
                        phrase.id in rn.origin.inputs.get("phrase", ())
                        and voice.id in rn.origin.inputs.get("voice", ())
                    ):
                        return float(ent["abs_beat"])
            return None

        # Choose track: prefer `project.active_track` when it contains target (or no other track holds target_realization_id)
        flat_by_track: dict[str, list[dict[str, Any]]] = {t.id: _flatten_track_entries(t) for t in tracks}
        chosen: Node | None = None
        if target_realization_id:
            for t in tracks:
                if any(e.get("realization_id") == target_realization_id for e in flat_by_track[t.id]):
                    chosen = t
                    break
        if chosen is None:
            active_tr = graph.get_tag_node("project.active_track")
            if active_tr is not None and active_tr.id in flat_by_track and flat_by_track[active_tr.id]:
                chosen = active_tr
        if chosen is None:
            for t in tracks:
                if _resolve_target_beat_in(flat_by_track[t.id]) is not None:
                    chosen = t
                    break
        if chosen is None:
            chosen = max(tracks, key=lambda t: len(flat_by_track[t.id]))

        entries = flat_by_track[chosen.id]
        tb = _resolve_target_beat_in(entries)
        target_beat = 0.0 if tb is None else tb

        siblings: list[tuple[Mapping[str, Any], Node]] = []
        for ent in entries:
            if _entry_matches_self(ent):
                continue
            rn = ent.get("realization")
            if rn is None or rn.kind != "realization":
                continue
            sha = str(rn.payload.get("audio_sha256") or "")
            if not sha or not self.blob_store.has(sha):
                continue
            cl_synth = {
                "start_beat": ent["abs_beat"],
                "gain_db": ent["gain_db"],
                "trim_start_sec": ent["trim_start_sec"],
                "trim_end_sec": ent["trim_end_sec"],
            }
            siblings.append((cl_synth, rn))
        return target_beat, siblings

    def _build_sibling_context_wav(
        self,
        graph: ProvenanceGraph,
        phrase: Node,
        voice: Node,
        *,
        bpm: float,
        total_dur_sec: float,
        lead_in_sec: float,
        sample_rate: int,
        out_path: Path,
        target_realization_id: str | None = None,
        seed: int | None = None,
    ) -> Path | None:
        """Mix time-aligned sibling band clips into a mono context WAV for Stem Synth v2 (`SPEC-072`)."""
        from .audio_io import write_audio_file

        target_beat, siblings = self._collect_sibling_context_clips(
            graph,
            phrase,
            voice,
            target_realization_id=target_realization_id,
            seed=seed,
        )
        if not siblings or total_dur_sec <= 0.05:
            return None
        spb = 60.0 / max(1.0, float(bpm))
        win_start_sec = target_beat * spb - max(0.0, float(lead_in_sec))
        n_total = max(1, int(round(total_dur_sec * sample_rate)))
        acc = np.zeros(n_total, dtype=np.float64)
        mixed_any = False

        for cl, rn in siblings:
            sha = str(rn.payload["audio_sha256"])
            aud, _sr = self.blob_store.get_audio(sha, target_sr=sample_rate)
            mono = aud.mean(axis=1).astype(np.float64) if aud.ndim == 2 else aud.astype(np.float64)
            gain_db = float(Decimal(str(cl.get("gain_db", 0) or 0)))
            if gain_db != 0.0:
                mono = mono * (10.0 ** (gain_db / 20.0))
            trim_s = max(0.0, float(Decimal(str(cl.get("trim_start_sec", 0) or 0))))
            trim_e = max(0.0, float(Decimal(str(cl.get("trim_end_sec", 0) or 0))))
            i_trim0 = min(len(mono), int(round(trim_s * sample_rate)))
            i_trim1 = max(i_trim0, len(mono) - int(round(trim_e * sample_rate)))
            seg = mono[i_trim0:i_trim1]
            if len(seg) == 0:
                continue
            cl_lead = float(Decimal(str(rn.payload.get("lead_in_sec", 0) or 0)))
            cl_start_sec = float(Decimal(str(cl.get("start_beat", 0)))) * spb - cl_lead + trim_s
            rel_samps = int(round((cl_start_sec - win_start_sec) * sample_rate))
            dst0 = max(0, rel_samps)
            src0 = max(0, -rel_samps)
            n_copy = min(n_total - dst0, len(seg) - src0)
            if n_copy > 0:
                acc[dst0 : dst0 + n_copy] += seg[src0 : src0 + n_copy]
                mixed_any = True

        if not mixed_any:
            return None
        pk = float(np.max(np.abs(acc)))
        if pk <= 1e-4:
            return None
        mono_f32 = (acc * (0.89 / pk)).astype(np.float32)
        write_audio_file(out_path, mono_f32[:, None], sample_rate, subtype="PCM_24")
        return out_path

    @staticmethod
    def collect_phrase_knob_curves(
        graph: ProvenanceGraph,
        phrase: Node,
        *,
        lead_in_beats: float = 0.0,
    ) -> tuple[dict[str, list[tuple[float, float, list[dict[str, Any]]]]], list[str], tuple[Any, ...]]:
        """Resolve `phrase.automations` targeting `knob.<id>` into `(knob_curves, curve_node_ids, sig)` (`SPEC-057`)."""
        raw_autos = phrase.payload.get("automations") or ()
        if not raw_autos:
            return {}, [], ()
        curves_out: dict[str, list[tuple[float, float, list[dict[str, Any]]]]] = {}
        curve_ids: list[str] = []
        sig_parts: list[Any] = []
        lb = float(lead_in_beats)
        for au in raw_autos:
            if not isinstance(au, Mapping):
                continue
            cid = str(au.get("curve_node_id") or "").strip()
            param = str(au.get("param") or "").strip().lower()
            if not cid or cid not in graph or not param.startswith("knob."):
                continue
            cn = graph.get(cid)
            if cn.kind != "curve":
                continue
            pts = list(cn.payload.get("points") or ())
            if not pts:
                continue
            kid = param[5:].strip()
            if not kid:
                continue
            if cid not in curve_ids:
                curve_ids.append(cid)
            sb = float(Decimal(str(au.get("start_beat", 0)))) + lb
            dur = float(Decimal(str(au.get("duration_beats", 4))))
            curves_out.setdefault(kid, []).append((sb, dur, [dict(pt) for pt in pts]))
            sig_parts.append((kid, cid, cn.content_hash, round(sb, 4), round(dur, 4)))
        return curves_out, curve_ids, tuple(sig_parts)

    @staticmethod
    def _finalize_phrase_timing(
        res: Any, *, phrase_lead_sec: float, phrase_core_sec: float | None
    ) -> tuple[float, float, float]:
        """Return `(lead_in_sec, core_duration_sec, tail_sec)` combining engine and phrase front/back tails."""
        dur_s = max(0.0, float(res.duration_sec))
        if phrase_core_sec is None:
            lead_s = max(0.0, float(res.lead_in_sec))
            tail_s = max(0.0, float(res.tail_sec))
            core_s = max(0.0, round(dur_s - lead_s - tail_s, 4))
            return round(lead_s, 4), core_s, round(tail_s, 4)
        lead_s = round(max(0.0, float(res.lead_in_sec)) + max(0.0, phrase_lead_sec), 4)
        core_s = round(min(max(0.0, dur_s - lead_s), max(0.0, phrase_core_sec)), 4)
        tail_s = round(max(0.0, dur_s - lead_s - core_s), 4)
        return lead_s, core_s, tail_s


    def synthesize_voice_reference(
        self,
        graph: ProvenanceGraph,
        voice_id: str | None = None,
        *,
        spec: VoiceDesignSpec | Mapping[str, Any],
        bind_to_voice: bool = True,
        name: str = "",
        label: str = "",
    ) -> RenderExecution:
        """Synthesize/sculpt/morph a dry 48 kHz voice reference clip, store in DAG, and optionally bind to `voice_id`."""
        s = VoiceDesignSpec(**{k: v for k, v in spec.items() if k in VoiceDesignSpec.__dataclass_fields__}).validate() if isinstance(spec, Mapping) else spec.validate()
        params = s.to_params()

        # Optional idempotent reuse if exact recipe already exists in DAG & blob store
        inputs: dict[str, str] = {}
        cached = graph.find_derived("voice.synthesize_ref", inputs, output_key="audio", params=params)
        if cached is not None and self.blob_store.has(str(cached.payload.get("audio_sha256", ""))):
            ref_node = cached
            sha = str(cached.payload["audio_sha256"])
            audio_path = self.blob_store.path_for(sha)
            cache_hit = True
        else:
            audio, sr, metrics = synthesize_voice_sample(s)
            sha, audio_path = self.blob_store.put_audio(audio, sr)
            dur_sec = round(float(len(audio)) / float(sr), 4)
            disp = name or f"Designed Voice ({s.mode}, f{s.formant_shift:+.1f} p{s.pitch_bias:+.1f})"
            payload = {
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal(str(dur_sec)),
                "section_name": disp,
                "metrics": metrics,
            }
            ref_node = graph.derive(
                "voice.synthesize_ref",
                inputs=inputs,
                kind="realization",
                payload=payload,
                output_key="audio",
                params=params,
                name=disp,
                label=label or disp,
            )
            cache_hit = False

        if bind_to_voice and voice_id is not None:
            v_node = graph.get(voice_id)
            if v_node.kind != "voice":
                raise TypeError(f"Expected `voice` node, got `{v_node.kind}` ({voice_id})")
            vp = v_node.payload_copy()
            vp["timbre_ref_node_id"] = ref_node.id
            vp["timbre_ref_sha"] = sha
            vp["reference_audio_path"] = str(audio_path)
            dp = dict(vp.get("default_params") or {})
            dp["voice_design"] = params
            vp["default_params"] = dp
            graph.update_node(voice_id, payload=vp)

        return RenderExecution(node=ref_node, audio_path=audio_path, cache_hit=cache_hit, warnings=())

    # ------------------------------------------------------------------
    # Audio Rendering (Tag Resolution + Pre-GPU Idempotent Caching)
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_canonical_lyrics(
        graph: ProvenanceGraph,
        phrase: Node,
        lyrics_node_id: str | None,
    ) -> str:
        resolved_lyr_id = lyrics_node_id or phrase.payload.get("lyrics_node_id")
        if resolved_lyr_id is not None:
            lyr_node = graph.get(str(resolved_lyr_id))
            if lyr_node.kind != "text":
                raise TypeError(f"lyrics_node_id must point to a `text` node, got `{lyr_node.kind}`")
            txt = lyr_node.as_text().strip()
            if txt:
                return txt
        txt = str(phrase.payload.get("lyrics_text", "")).strip()
        if txt:
            return txt
        syls = [str(n.get("syllable", "")).strip() for n in phrase.payload.get("notes", []) if str(n.get("syllable", "")).strip()]
        return " ".join(syls)

    def _resolve_bpm_and_key(
        self,
        graph: ProvenanceGraph,
        *,
        bpm_node_id: str | None,
        key_node_id: str | None,
        song_map_id: str | None,
    ) -> tuple[float, str, dict[str, str]]:
        """Resolve BPM & Key from explicit node IDs -> Named DAG Tags (`project.bpm`, `project.key`) -> `song_map`."""
        extra_inputs: dict[str, str] = {}
        bpm_val: float | None = None
        key_val: str | None = None

        sm_node = graph.get(song_map_id) if song_map_id is not None else graph.get_tag_node("project.song_map")
        if sm_node is not None and sm_node.kind == "song_map":
            extra_inputs["song_map"] = sm_node.id
            bpm_val = float(Decimal(sm_node.payload["bpm"]))
            key_val = str(sm_node.payload["key"])

        bpm_node = graph.get(bpm_node_id) if bpm_node_id is not None else graph.get_tag_node("project.bpm")
        if bpm_node is not None:
            if bpm_node.kind != "decimal":
                raise TypeError(f"BPM node `{bpm_node.id}` must be `decimal`, got `{bpm_node.kind}`")
            extra_inputs["bpm"] = bpm_node.id
            bpm_val = float(bpm_node.as_decimal())

        key_node = graph.get(key_node_id) if key_node_id is not None else graph.get_tag_node("project.key")
        if key_node is not None:
            if key_node.kind != "text":
                raise TypeError(f"Key node `{key_node.id}` must be `text`, got `{key_node.kind}`")
            extra_inputs["key"] = key_node.id
            key_val = key_node.as_text()

        resolved_bpm = bpm_val if bpm_val is not None else 120.0
        if not (30.0 <= resolved_bpm <= 260.0):
            raise ValueError(
                f"BPM must be between 30 and 260 (got {resolved_bpm}). "
                "Extremely low BPM values stretch short phrases into multi-minute audio."
            )
        return resolved_bpm, (key_val or "C major"), extra_inputs

    @staticmethod
    def _resolve_voice_caption(graph: ProvenanceGraph, voice: Node) -> str:
        cap_nid = voice.payload.get("caption_node_id")
        if cap_nid and str(cap_nid) in graph:
            cap_node = graph.get(str(cap_nid))
            if cap_node.kind != "text":
                raise TypeError(f"caption_node_id must point to a `text` node, got `{cap_node.kind}`")
            return cap_node.as_text()
        return str(voice.payload.get("caption", ""))

    def _resolve_timbre_ref_path(self, graph: ProvenanceGraph, voice: Node) -> Path | None:
        ref_nid = voice.payload.get("timbre_ref_node_id")
        if ref_nid and str(ref_nid) in graph:
            ref_node = graph.get(str(ref_nid))
            if ref_node.kind == "realization":
                sha = str(ref_node.payload.get("audio_sha256", ""))
                if sha and self.blob_store.has(sha):
                    return self.blob_store.path_for(sha)
        timbre_sha = voice.payload.get("timbre_ref_sha")
        if timbre_sha and self.blob_store.has(timbre_sha):
            return self.blob_store.path_for(timbre_sha)
        ref_raw = str(voice.payload.get("reference_audio_path") or "").strip()
        if not ref_raw:
            dp = voice.payload.get("default_params")
            if isinstance(dp, Mapping):
                ref_raw = str(dp.get("reference_audio_path") or "").strip()
        if ref_raw:
            project_dir = self.blob_store.root.parent
            p = Path(ref_raw).expanduser()
            # 1. Portable project-relative paths (`assets/...`, `audio/...`) resolve against `project_dir` FIRST (`SPEC-042`)
            if not p.is_absolute():
                cand = (project_dir / p).resolve()
                if cand.is_file():
                    return cand
            if p.is_file():
                return p.resolve()
            # 2. Moved-project fallback: check `project_dir/{assets,audio}/<basename>` if old absolute path moved machines
            for sub in ("assets", "audio"):
                fb = (project_dir / sub / p.name).resolve()
                if fb.is_file():
                    return fb
        return None

    def find_anchored_realization(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        voice_id: str,
        *,
        seed: int = 42,
        engine_id: str | None = None,
        bpm_node_id: str | None = None,
        key_node_id: str | None = None,
        song_map_id: str | None = None,
        lyrics_node_id: str | None = None,
        prefix_realization_id: str | None = None,
        section_name: str = "",
        params: Mapping[str, Any] | None = None,
        sample_rate: int = 48000,
    ) -> Node | None:
        """Content-addressed 'ship anchor' lookup for `(phrase, voice, seed, bpm, key, engine, params)`.

        Returns an existing non-stale derived `Realization` node whose semantic inputs & audio blob
        already match — even if triggered via a different `seed_node_id` holding the same integer seed!
        """
        if phrase_id not in graph or voice_id not in graph:
            return None
        phrase = graph.get(phrase_id)
        voice = graph.get(voice_id)
        if phrase.kind != "phrase" or voice.kind != "voice":
            return None

        bpm, key, _ctx_inputs = self._resolve_bpm_and_key(
            graph, bpm_node_id=bpm_node_id, key_node_id=key_node_id, song_map_id=song_map_id
        )
        target_engine_id = engine_id or str(voice.payload.get("engine_id", "acestep"))
        command = f"audio.render.{target_engine_id}"
        merged_params = dict(voice.payload.get("default_params") or {})
        if params:
            merged_params.update(params)

        phrase_hash = graph.effective_content_hash(phrase.id)
        voice_hash = graph.effective_content_hash(voice.id)
        lyrics_hash = graph.effective_content_hash(lyrics_node_id) if lyrics_node_id and lyrics_node_id in graph else None
        prefix_hash = graph.effective_content_hash(prefix_realization_id) if prefix_realization_id and prefix_realization_id in graph else None
        target_seed = int(seed)

        for cand in reversed(graph.nodes(kind="realization")):
            orig = cand.origin
            if not isinstance(orig, Derivation) or orig.command != command:
                continue
            if graph.is_stale(cand.id):
                continue
            sha = str(cand.payload.get("audio_sha256", ""))
            if not sha or not self.blob_store.has(sha):
                continue

            # Compare phrase & voice semantic hashes
            cand_p_ids = orig.inputs.get("phrase", ())
            cand_v_ids = orig.inputs.get("voice", ())
            if not cand_p_ids or not cand_v_ids:
                continue
            if cand_p_ids[0] not in graph or cand_v_ids[0] not in graph:
                continue
            if graph.effective_content_hash(cand_p_ids[0]) != phrase_hash:
                continue
            if graph.effective_content_hash(cand_v_ids[0]) != voice_hash:
                continue

            # Compare seed value (whether wired as a `decimal` node or inline recipe param)
            if "seed" in orig.inputs and orig.inputs["seed"]:
                sid = orig.inputs["seed"][0]
                if sid not in graph or graph.get(sid).kind != "decimal":
                    continue
                cand_seed = int(graph.get(sid).as_decimal())
            else:
                cand_seed = int(orig.params.get("seed", 42))
            if cand_seed != target_seed:
                continue

            # Compare effective BPM & Key
            c_bpm_id = orig.inputs["bpm"][0] if orig.inputs.get("bpm") else None
            c_key_id = orig.inputs["key"][0] if orig.inputs.get("key") else None
            c_sm_id = orig.inputs["song_map"][0] if orig.inputs.get("song_map") else None
            try:
                c_bpm, c_key, _ = self._resolve_bpm_and_key(
                    graph, bpm_node_id=c_bpm_id, key_node_id=c_key_id, song_map_id=c_sm_id
                )
            except Exception:
                continue
            if abs(c_bpm - bpm) > 1e-6 or c_key != key:
                continue

            # Compare optional lyrics / prefix / section / sample_rate / engine params
            c_lyr_id = orig.inputs["lyrics"][0] if orig.inputs.get("lyrics") else None
            c_lyr_hash = graph.effective_content_hash(c_lyr_id) if c_lyr_id and c_lyr_id in graph else None
            if c_lyr_hash != lyrics_hash:
                continue
            c_pref_id = orig.inputs["prefix"][0] if orig.inputs.get("prefix") else None
            c_pref_hash = graph.effective_content_hash(c_pref_id) if c_pref_id and c_pref_id in graph else None
            if c_pref_hash != prefix_hash:
                continue
            if str(orig.params.get("section_name", "")) != section_name:
                continue
            if int(orig.params.get("sample_rate", 48000)) != int(sample_rate):
                continue
            if dict(orig.params.get("params") or {}) != merged_params:
                continue

            return cand
        return None

    def render_realization(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        voice_id: str,
        *,
        bpm_node_id: str | None = None,
        key_node_id: str | None = None,
        song_map_id: str | None = None,
        lyrics_node_id: str | None = None,
        seed_node_id: str | None = None,
        prefix_realization_id: str | None = None,
        section_name: str = "",
        seed: int = 42,
        params: Mapping[str, Any] | None = None,
        engine_id: str | None = None,
        sample_rate: int = 48000,
        node_id: str | None = None,
        name: str = "",
        label: str = "",
    ) -> RenderExecution:
        """Render (or idempotently reuse) an immutable `Realization` node in `graph`."""
        phrase = graph.get(phrase_id)
        voice = graph.get(voice_id)
        if phrase.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{phrase.kind}`")
        if voice.kind != "voice":
            raise TypeError(f"Expected `voice` node, got `{voice.kind}`")

        bpm, key, ctx_inputs = self._resolve_bpm_and_key(
            graph, bpm_node_id=bpm_node_id, key_node_id=key_node_id, song_map_id=song_map_id
        )

        # Build canonical derivation inputs
        inputs: dict[str, str | tuple[str, ...]] = {"phrase": phrase.id, "voice": voice.id, **ctx_inputs}
        eff_tuning_spec, tuning_node_id = resolve_effective_tuning_spec(graph, voice.payload)
        if tuning_node_id is not None:
            inputs["tuning"] = tuning_node_id
        phr_lead_b = float(Decimal(str(phrase.payload.get("lead_in_beats", 0) or 0)))
        phr_kcurves, phr_cids, _phr_ksig = self.collect_phrase_knob_curves(graph, phrase, lead_in_beats=phr_lead_b)
        phr_vcurves, phr_vcids = self.collect_phrase_vocal_curves(graph, phrase, lead_in_beats=phr_lead_b)
        all_auto_cids = list(dict.fromkeys([*phr_cids, *phr_vcids]))
        if all_auto_cids:
            inputs["auto_curves"] = tuple(all_auto_cids)
        if lyrics_node_id is not None:
            inputs["lyrics"] = graph.get(lyrics_node_id).id
        resolved_seed = int(seed)
        if seed_node_id is not None:
            s_node = graph.get(seed_node_id)
            if s_node.kind != "decimal":
                raise TypeError(f"seed_node_id must point to a `decimal` node, got `{s_node.kind}`")
            inputs["seed"] = s_node.id
            resolved_seed = int(s_node.as_decimal())
        prefix_path: Path | None = None
        if prefix_realization_id is not None:
            pref_node = graph.get(prefix_realization_id)
            if pref_node.kind != "realization":
                raise TypeError(f"prefix_realization_id must point to `realization`, got `{pref_node.kind}`")
            inputs["prefix"] = pref_node.id
            prefix_path = self.blob_store.path_for(pref_node.payload["audio_sha256"])

        lyrics_text = self._extract_canonical_lyrics(graph, phrase, lyrics_node_id)
        voice_role = str(voice.payload["role"])
        # Fail fast BEFORE invoking GPU engine if vocal lyrics are missing (INV-6 / NEG-02)
        if voice_role == "vocal" and not lyrics_text:
            raise EmptyLyricsError(
                f"Vocal voice `{voice.payload['name']}` requires canonical lyrics on phrase `{phrase.id}` "
                "or an upstream `text` node in `lyrics_node_id`."
            )

        target_engine_id = engine_id or str(voice.payload.get("engine_id", "acestep"))
        engine = self.get_engine(target_engine_id)
        command = f"audio.render.{engine.engine_id}"
        merged_params = dict(voice.payload.get("default_params") or {})
        if eff_tuning_spec is not None and "tuning" not in merged_params:
            merged_params["tuning"] = eff_tuning_spec
        if params:
            merged_params.update(params)
        recipe_params: dict[str, Any] = {
            "section_name": section_name,
            "sample_rate": int(sample_rate),
            "params": merged_params,
        }
        if seed_node_id is None:
            recipe_params["seed"] = resolved_seed

        # ENG-2 + Ship-Anchor lookup: Pre-GPU idempotent cache hit (exact node IDs OR semantic `(phrase, voice, seed)` match)!
        cached = graph.find_derived(command, inputs, output_key="audio", params=recipe_params)
        pending_target: Node | None = None
        if cached is not None:
            sha = str(cached.payload.get("audio_sha256", ""))
            if sha and not cached.payload.get("pending") and self.blob_store.has(sha):
                return RenderExecution(
                    node=cached,
                    audio_path=self.blob_store.path_for(sha),
                    cache_hit=True,
                    warnings=(),
                )
            if bool(cached.payload.get("pending")) and not sha:
                pending_target = cached
        if pending_target is None and node_id is None:
            pending_target = self._find_pending_placeholder(
                graph, command, inputs, resolved_seed=resolved_seed, output_key="audio"
            )
        anchored = self.find_anchored_realization(
            graph,
            phrase.id,
            voice.id,
            seed=resolved_seed,
            engine_id=target_engine_id,
            bpm_node_id=bpm_node_id,
            key_node_id=key_node_id,
            song_map_id=song_map_id,
            lyrics_node_id=lyrics_node_id,
            prefix_realization_id=prefix_realization_id,
            section_name=section_name,
            params=params,
            sample_rate=sample_rate,
        )
        if anchored is not None:
            sha = anchored.payload["audio_sha256"]
            return RenderExecution(
                node=anchored,
                audio_path=self.blob_store.path_for(sha),
                cache_hit=True,
                warnings=(),
            )

        ref_path = self._resolve_timbre_ref_path(graph, voice)
        caption = self._resolve_voice_caption(graph, voice)

        ren_notes, ren_bars, ren_bpb, phr_lead_s, phr_core_s = self._prepare_phrase_render_spec(
            phrase, bpm=bpm, seed=resolved_seed
        )
        req_params = dict(merged_params)
        if target_engine_id == "wasm_synth" and "knob_curves" not in req_params:
            eff_kc = self.collect_effective_phrase_knob_curves(
                graph, phrase, voice, seed=resolved_seed, params=req_params
            )
            if eff_kc:
                req_params["knob_curves"] = eff_kc
        if target_engine_id == "finnish_svs" and phr_vcurves and "vocal_curves" not in req_params:
            req_params["vocal_curves"] = phr_vcurves
        import contextlib
        import tempfile

        ctx_cm: Any = contextlib.nullcontext()
        if (
            target_engine_id == "stem_synth"
            and bool(req_params.get("stem_context"))
            and not req_params.get("context_audio_path")
        ):
            tmp_ctx_dir = tempfile.TemporaryDirectory(prefix="super-studio-ctx-")
            ctx_cm = tmp_ctx_dir
            est_core = phr_core_s if phr_core_s is not None else (ren_bars * ren_bpb * 60.0 / max(1.0, bpm))
            est_tail = max(0.0, float(req_params.get("tail_sec", 1.5)))
            ctx_p = self._build_sibling_context_wav(
                graph,
                phrase,
                voice,
                bpm=bpm,
                total_dur_sec=phr_lead_s + est_core + est_tail,
                lead_in_sec=phr_lead_s,
                sample_rate=int(sample_rate),
                out_path=Path(tmp_ctx_dir.name) / "sibling_context.wav",
                seed=resolved_seed,
            )
            if ctx_p is not None:
                req_params["context_audio_path"] = str(ctx_p)
        with ctx_cm:
            req = RenderRequest(
                phrase_notes=ren_notes,
                length_bars=ren_bars,
                bpm=bpm,
                key=key,
                voice_name=str(voice.payload["name"]),
                voice_role=voice_role,
                caption=caption,
                model_ref=str(voice.payload.get("model_ref", "")),
                lyrics_text=lyrics_text,
                language=str(phrase.payload.get("language", "fi")),
                section_name=section_name,
                seed=resolved_seed,
                sample_rate=int(sample_rate),
                params=req_params,
                reference_audio_path=ref_path,
                prefix_audio_path=prefix_path,
                beats_per_bar=ren_bpb,
            )
            res = engine.render(req)
        sha, audio_path = self.blob_store.put_audio(res.audio, res.sample_rate)

        lead_s, core_s, tail_s = self._finalize_phrase_timing(
            res, phrase_lead_sec=phr_lead_s, phrase_core_sec=phr_core_s
        )
        realization_payload = {
            "audio_sha256": sha,
            "sample_rate": res.sample_rate,
            "duration_sec": Decimal(str(res.duration_sec)),
            "lead_in_sec": Decimal(str(lead_s)),
            "core_duration_sec": Decimal(str(core_s)),
            "tail_sec": Decimal(str(tail_s)),
            "section_name": section_name,
            "metrics": {
                **res.metrics,
                "engine_id": res.engine_id,
                "model_ref": res.model_ref,
                "warnings": list(res.warnings),
            },
        }
        is_eng_override = bool(
            str(voice.payload.get("engine_id") or "").strip()
            and engine.engine_id != str(voice.payload.get("engine_id") or "").strip()
        )
        if pending_target is not None:
            node = graph.update_derivation_in_place(
                pending_target.id,
                realization_payload,
                new_params=recipe_params,
                new_inputs=inputs,
            )
            return RenderExecution(node=node, audio_path=audio_path, cache_hit=False, warnings=res.warnings)

        node = graph.derive(
            command,
            inputs=inputs,
            kind="realization",
            payload=realization_payload,
            output_key="audio",
            params=recipe_params,
            node_id=node_id,
            name=name,
            label=label or f"{self._node_disp(voice)} ({section_name or self._node_disp(phrase)})",
            metadata=({"engine_override": True} if is_eng_override else None),
        )
        return RenderExecution(node=node, audio_path=audio_path, cache_hit=False, warnings=res.warnings)


    # ------------------------------------------------------------------
    # Refresh / Recompute Stale Derived Nodes (Single or All in Topo Order)
    # ------------------------------------------------------------------

    def _recompute_take_transform_stale(
        self,
        graph: ProvenanceGraph,
        node: Node,
    ) -> tuple[bool, tuple[str, ...]]:
        """Re-evaluate a stale derived `take.*` audio transform node (`SPEC-094` / `WRK-104`)."""
        from .audio_io import (
            MIN_TAKE_SLICE_SEC, denoise_audio_buffer, detect_silence_bounds,
            normalize_audio_buffer, read_audio_file, reverse_audio_buffer,
            stretch_audio_buffer, trim_audio_buffer,
        )

        orig = node.origin
        assert isinstance(orig, Derivation)
        src_ids = orig.inputs.get("take", ())
        if not src_ids:
            raise ValueError(f"Derived take `{node.id}` ({orig.command}) is missing `inputs['take']`")
        src = graph.get(src_ids[0])
        src_sha = str(src.payload.get("audio_sha256") or "").strip()
        if not src_sha or not self.blob_store.has(src_sha):
            raise ValueError(f"Upstream take `{src.id}` has no audio blob in AudioBlobStore")
        pcm, sr = read_audio_file(self.blob_store.path_for(src_sha))
        dur_s = float(pcm.shape[0]) / float(max(1, sr))
        params = orig.params or {}
        cmd = orig.command

        if cmd == "take.trim":
            fade_ms = max(0.0, float(params.get("fade_ms", 5.0)))
            s0 = max(0.0, min(max(0.0, dur_s - MIN_TAKE_SLICE_SEC), float(params.get("start", 0.0))))
            s1 = max(s0 + MIN_TAKE_SLICE_SEC, min(dur_s, float(params.get("end", dur_s))))
            out_pcm = trim_audio_buffer(pcm, sr, start_sec=s0, end_sec=s1, fade_ms=fade_ms)
        elif cmd == "take.trim_silence":
            fade_ms = max(0.0, float(params.get("fade_ms", 5.0)))
            thresh_db = float(params.get("threshold_db", -42.0))
            pad_ms = float(params.get("pad_ms", 15.0))
            s0, s1 = detect_silence_bounds(pcm, sr, threshold_db=thresh_db, pad_ms=pad_ms)
            out_pcm = trim_audio_buffer(pcm, sr, start_sec=s0, end_sec=s1, fade_ms=fade_ms)
        elif cmd == "take.split":
            fade_ms = max(0.0, float(params.get("fade_ms", 5.0)))
            at_sec = max(MIN_TAKE_SLICE_SEC, min(max(MIN_TAKE_SLICE_SEC, dur_s - MIN_TAKE_SLICE_SEC), float(params.get("at", dur_s * 0.5))))
            if orig.output_key == "left":
                out_pcm = trim_audio_buffer(pcm, sr, start_sec=0.0, end_sec=at_sec, fade_ms=fade_ms)
            else:
                out_pcm = trim_audio_buffer(pcm, sr, start_sec=at_sec, end_sec=dur_s, fade_ms=fade_ms)
        elif cmd == "take.normalize":
            peak_db = float(params.get("peak_db", -1.0))
            out_pcm = normalize_audio_buffer(pcm, target_peak_db=peak_db)
        elif cmd == "take.denoise":
            hpf_hz = float(params.get("hpf_hz", 140.0))
            strength = float(params.get("strength", 0.80))
            out_pcm = denoise_audio_buffer(pcm, sr, hpf_hz=hpf_hz, strength=strength)
        elif cmd == "take.reverse":
            fade_ms = max(0.0, float(params.get("fade_ms", 5.0)))
            out_pcm = reverse_audio_buffer(pcm, sr, fade_ms=fade_ms)
        elif cmd == "take.stretch":
            fade_ms = max(0.0, float(params.get("fade_ms", 5.0)))
            mode = str(params.get("mode", "pv")).strip().lower()
            semitones = float(params.get("semitones", 0.0))
            bpm_ids = orig.inputs.get("bpm", ())
            bpm_n = graph.get(bpm_ids[0]) if bpm_ids and bpm_ids[0] in graph else None
            cur_bpm = float(bpm_n.as_decimal()) if (bpm_n is not None and bpm_n.kind == "decimal") else 120.0
            if "fit_bars" in params and bpm_n is not None:
                bpb = float(beats_per_bar(str(params.get("time_sig", "4/4"))))
                rate = dur_s / max(0.02, float(params["fit_bars"]) * bpb * (60.0 / max(20.0, cur_bpm)))
            elif "src_bpm" in params and bpm_n is not None:
                rate = cur_bpm / max(1.0, float(params["src_bpm"]))
            else:
                rate = float(params.get("rate", 1.0))
            out_pcm = stretch_audio_buffer(pcm, sr, rate=rate, semitones=semitones, mode=mode, fade_ms=fade_ms)
        else:
            raise ValueError(f"Unsupported derived take command `{cmd}`")

        new_dur = float(out_pcm.shape[0]) / float(max(1, sr))
        new_sha, _ = self.blob_store.put_audio(out_pcm, sr)
        dur_d = Decimal(str(round(max(0.001, new_dur), 4)))
        payload = dict(node.payload)
        payload["audio_sha256"] = new_sha
        payload["sample_rate"] = int(sr)
        payload["duration_sec"] = dur_d
        payload["lead_in_sec"] = Decimal("0")
        payload["core_duration_sec"] = dur_d
        payload["tail_sec"] = Decimal("0")
        payload.pop("pending", None)
        graph.recompute_stale(node.id, payload)
        return True, ()

    def _recompute_single_stale(self, graph: ProvenanceGraph, node_id: str) -> tuple[bool, tuple[str, ...]]:
        node = graph.get(node_id)
        if not isinstance(node.origin, Derivation):
            raise ValueError(f"Node `{node_id}` is not a derived node and cannot be recomputed")
        if not graph.is_stale(node_id):
            return False, ()

        orig = node.origin
        if orig.command == "decimal.transform":
            src = graph.get(orig.inputs["value"][0])
            op = str(orig.params.get("op", "scale"))
            fac = Decimal(str(orig.params["factor"])) if "factor" in orig.params else None
            dlt = Decimal(str(orig.params["delta"])) if "delta" in orig.params else None
            payload, _p, _s = self._compute_decimal_transform_payload(src, op=op, factor=fac, delta=dlt)
            graph.recompute_stale(node_id, payload)
            return True, ()

        if orig.command.startswith("phrase."):
            payload = self._eval_procedural_phrase_payload(
                graph,
                orig.command,
                orig.inputs,
                orig.params,
                custom_name=str(node.name or node.payload.get("name", "")),
            )
            graph.recompute_stale(node_id, payload)
            return True, ()

        if orig.command in (
            "take.trim",
            "take.trim_silence",
            "take.split",
            "take.normalize",
            "take.denoise",
            "take.reverse",
            "take.stretch",
        ):
            return self._recompute_take_transform_stale(graph, node)

        if orig.command == "voice.synthesize_ref":
            audio, sr, metrics = synthesize_voice_sample(orig.params)
            sha, _ = self.blob_store.put_audio(audio, sr)
            dur_sec = round(float(len(audio)) / float(sr), 4)
            payload = {
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal(str(dur_sec)),
                "section_name": str(node.name or node.payload.get("section_name", "Designed Voice")),
                "metrics": metrics,
            }
            graph.recompute_stale(node_id, payload)
            return True, ()

        if orig.command == "finnish.detect_key":
            phrase_id = orig.inputs["phrase"][0]
            phrase = graph.get(phrase_id)
            est = detect_key(phrase.payload["notes"])
            if orig.output_key == "key":
                graph.recompute_stale(node_id, {"value": est.key, "language": "", "role": "key"})
                return True, ()
            if orig.output_key == "in_scale_ratio":
                graph.recompute_stale(node_id, {"value": Decimal(str(est.in_scale_ratio)), "unit": "ratio"})
                return True, ()
            raise ValueError(f"Unknown output_key `{orig.output_key}` for command `{orig.command}`")

        if orig.command == "arrangement.render":
            track = graph.get(orig.inputs["track"][0])
            mixer_id = orig.inputs["mixer"][0] if "mixer" in orig.inputs else None
            bpm_id = orig.inputs["bpm"][0] if "bpm" in orig.inputs else None
            bpm, _key, _ = self._resolve_bpm_and_key(graph, bpm_node_id=bpm_id, key_node_id=None, song_map_id=None)
            sample_rate = int(orig.params.get("sample_rate", 48000))
            audio, lead_in_sec, tail_sec, unmapped, warnings = self._synthesize_arrangement(
                graph, track.id, mixer_id, bpm=bpm, sample_rate=sample_rate
            )
            sha, _ = self.blob_store.put_audio(audio, sample_rate)
            dur_sec = round(float(len(audio)) / float(sample_rate), 4)
            mixer_label = graph.get(mixer_id).payload["name"] if mixer_id else "Dry"
            payload = {
                "audio_sha256": sha,
                "sample_rate": sample_rate,
                "duration_sec": Decimal(str(dur_sec)),
                "lead_in_sec": Decimal(str(lead_in_sec)),
                "tail_sec": Decimal(str(min(max(0.0, dur_sec - lead_in_sec), tail_sec))),
                "section_name": f"{track.payload['name']} × {mixer_label}",
                "metrics": {
                    "engine_id": "arrangement_render",
                    "model_ref": mixer_label,
                    "unmapped_channels": list(unmapped),
                    "warnings": list(warnings),
                },
            }
            graph.recompute_stale(node_id, payload)
            return True, warnings

        if orig.command == "track.bounce":
            track = graph.get(orig.inputs["track"][0])
            bpm_id = orig.inputs["bpm"][0] if "bpm" in orig.inputs else None
            sm_id = orig.inputs["song_map"][0] if "song_map" in orig.inputs else None
            bpm, _key, _ = self._resolve_bpm_and_key(graph, bpm_node_id=bpm_id, key_node_id=None, song_map_id=sm_id)
            sample_rate = int(orig.params.get("sample_rate", 48000))
            audio, dur_sec, lead_in_sec, tail_sec, _ = self._synthesize_track_audio(
                graph, track, bpm=bpm, sample_rate=sample_rate
            )
            sha, _ = self.blob_store.put_audio(audio, sample_rate)
            payload = {
                "audio_sha256": sha,
                "sample_rate": sample_rate,
                "duration_sec": Decimal(str(dur_sec)),
                "lead_in_sec": Decimal(str(lead_in_sec)),
                "tail_sec": Decimal(str(tail_sec)),
                "section_name": track.payload["name"],
                "metrics": {
                    "engine_id": "track_bounce",
                    "model_ref": "lossless_summing",
                    "clip_count": len(track.payload.get("clips") or []),
                },
            }
            graph.recompute_stale(node_id, payload)
            return True, ()

        if orig.command == "fx.apply":
            src = graph.get(orig.inputs["source"][0])
            fx_node = graph.get(orig.inputs["fx_chain"][0])
            sample_rate = int(orig.params.get("sample_rate", 48000))
            raw_audio, sr = self.blob_store.get_audio(str(src.payload["audio_sha256"]), target_sr=sample_rate)
            bpm, _key, _ = self._resolve_bpm_and_key(graph, bpm_node_id=None, key_node_id=None, song_map_id=None)
            modules = list(fx_node.payload.get("modules") or ())
            sc_bufs = self._resolve_sidechain_buffers(graph, modules, bpm=bpm, sample_rate=sr, visiting=set())
            processed, added_tail = process_fx_chain(raw_audio, sr, modules, extend_tail=True, sidechain_buffers=sc_bufs)
            sha, _ = self.blob_store.put_audio(processed, sr)
            src_lead = float(Decimal(src.payload.get("lead_in_sec", "0")))
            src_tail = float(Decimal(src.payload.get("tail_sec", "0")))
            total_dur = round(float(len(processed)) / float(sr), 4)
            payload = {
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal(str(total_dur)),
                "lead_in_sec": Decimal(str(src_lead)),
                "tail_sec": Decimal(str(min(max(0.0, total_dur - src_lead), round(src_tail + added_tail, 4)))),
                "section_name": src.payload.get("section_name", ""),
                "metrics": {
                    "engine_id": "fx_dsp",
                    "model_ref": fx_node.payload.get("preset") or fx_node.name or fx_node.id,
                    "added_tail_sec": added_tail,
                },
            }
            graph.recompute_stale(node_id, payload)
            return True, ()

        if orig.command == "mix.bounce":
            board = graph.get(orig.inputs["board"][0])
            bpm_id = orig.inputs["bpm"][0] if "bpm" in orig.inputs else None
            bpm, _key, _ = self._resolve_bpm_and_key(graph, bpm_node_id=bpm_id, key_node_id=None, song_map_id=None)
            sample_rate = int(orig.params.get("sample_rate", 48000))
            warnings_m: tuple[str, ...] = ()
            if "track" in orig.inputs and orig.inputs["track"][0] in graph:
                arr_id = orig.inputs["track"][0]
                arr_n = graph.get(arr_id)
                audio, lead_in_sec, tail_sec, _unm, warnings_m = self._synthesize_arrangement(
                    graph, arr_id, board.id, bpm=bpm, sample_rate=sample_rate
                )
                model_ref = f"arrangement:{arr_n.name or arr_n.id}"
            else:
                audio, lead_in_sec, tail_sec = self._synthesize_mix_node(
                    graph, board.id, bpm=bpm, sample_rate=sample_rate, send_inbox={}, visiting=set()
                )
                model_ref = "recursive_dsp_mix"
            peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
            if peak > 0.98:
                audio = (audio.astype(np.float64) * (0.98 / peak)).astype(np.float32)
            sha, _ = self.blob_store.put_audio(audio, sample_rate)
            dur_sec = round(float(len(audio)) / float(sample_rate), 4)
            payload = {
                "audio_sha256": sha,
                "sample_rate": sample_rate,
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
            graph.recompute_stale(node_id, payload)
            return True, warnings_m

        if orig.command == "score.to_track":
            sc_id = orig.inputs["score"][0]
            seed = int(orig.params.get("seed", 42))
            eng_ov = str(orig.params.get("engine_override", "")).strip() or None
            t_name = str(node.name or node.payload.get("name", ""))
            t_payload, _reals, _rc, _uc, warns, _q = self._build_score_track_payload(
                graph, sc_id, seed=seed, track_name=t_name, engine_override=eng_ov
            )
            graph.recompute_stale(node_id, t_payload)
            return True, warns

        if orig.command.startswith("audio.render."):
            phrase = graph.get(orig.inputs["phrase"][0])
            voice = graph.get(orig.inputs["voice"][0])
            engine_id, render_params, new_cmd, new_orig_params = self._resolve_recompute_engine_and_params(node, voice)
            engine = self.get_engine(engine_id)
            bpm_id = orig.inputs["bpm"][0] if "bpm" in orig.inputs else None
            key_id = orig.inputs["key"][0] if "key" in orig.inputs else None
            sm_id = orig.inputs["song_map"][0] if "song_map" in orig.inputs else None
            lyrics_id = orig.inputs["lyrics"][0] if "lyrics" in orig.inputs else None
            prefix_id = orig.inputs["prefix"][0] if "prefix" in orig.inputs else None

            bpm, key, _ = self._resolve_bpm_and_key(graph, bpm_node_id=bpm_id, key_node_id=key_id, song_map_id=sm_id)
            lyrics_text = self._extract_canonical_lyrics(graph, phrase, lyrics_id)
            voice_role = str(voice.payload["role"])
            if voice_role == "vocal" and not lyrics_text:
                raise EmptyLyricsError(
                    f"Cannot recompute vocal realization `{node_id}`: upstream phrase/lyrics are empty."
                )

            ref_path = self._resolve_timbre_ref_path(graph, voice)
            prefix_path: Path | None = None
            if prefix_id is not None:
                pref_node = graph.get(prefix_id)
                prefix_path = self.blob_store.path_for(pref_node.payload["audio_sha256"])

            seed = int(graph.get(orig.inputs["seed"][0]).as_decimal()) if "seed" in orig.inputs else int(orig.params.get("seed", 42))
            section_name = str(orig.params.get("section_name", ""))
            sample_rate = int(orig.params.get("sample_rate", 48000))

            ren_notes, ren_bars, ren_bpb, phr_lead_s, phr_core_s = self._prepare_phrase_render_spec(
                phrase, bpm=bpm, seed=seed
            )
            rec_params = dict(render_params)
            eff_ts_r, _tnid_r = resolve_effective_tuning_spec(graph, voice.payload)
            if eff_ts_r is not None:
                rec_params["tuning"] = eff_ts_r
            else:
                rec_params.pop("tuning", None)
            if engine.engine_id == "wasm_synth" and "knob_curves" not in rec_params:
                pkc = self.collect_effective_phrase_knob_curves(graph, phrase, voice, seed=seed, params=rec_params)
                if pkc:
                    rec_params["knob_curves"] = pkc
            if engine.engine_id == "finnish_svs" and "vocal_curves" not in rec_params:
                pvc, _ = self.collect_phrase_vocal_curves(
                    graph, phrase, lead_in_beats=float(Decimal(str(phrase.payload.get("lead_in_beats", 0) or 0)))
                )
                if pvc:
                    rec_params["vocal_curves"] = pvc
            import contextlib
            import tempfile

            ctx_cm_r: Any = contextlib.nullcontext()
            if (
                engine.engine_id == "stem_synth"
                and bool(rec_params.get("stem_context"))
                and not rec_params.get("context_audio_path")
            ):
                tmp_ctx_r = tempfile.TemporaryDirectory(prefix="super-studio-ctx-")
                ctx_cm_r = tmp_ctx_r
                est_core_r = phr_core_s if phr_core_s is not None else (ren_bars * ren_bpb * 60.0 / max(1.0, bpm))
                est_tail_r = max(0.0, float(rec_params.get("tail_sec", 1.5)))
                ctx_pr = self._build_sibling_context_wav(
                    graph,
                    phrase,
                    voice,
                    bpm=bpm,
                    total_dur_sec=phr_lead_s + est_core_r + est_tail_r,
                    lead_in_sec=phr_lead_s,
                    sample_rate=sample_rate,
                    out_path=Path(tmp_ctx_r.name) / "sibling_context.wav",
                    target_realization_id=node.id,
                    seed=seed,
                )
                if ctx_pr is not None:
                    rec_params["context_audio_path"] = str(ctx_pr)
            with ctx_cm_r:
                req = RenderRequest(
                    phrase_notes=ren_notes,
                    length_bars=ren_bars,
                    bpm=bpm,
                    key=key,
                    voice_name=self._node_disp(voice),
                    voice_role=voice_role,
                    caption=self._resolve_voice_caption(graph, voice),
                    model_ref=str(voice.payload.get("model_ref", "")),
                    lyrics_text=lyrics_text,
                    language=str(phrase.payload.get("language", "fi")),
                    section_name=section_name,
                    seed=seed,
                    sample_rate=sample_rate,
                    params=rec_params,
                    reference_audio_path=ref_path,
                    prefix_audio_path=prefix_path,
                    beats_per_bar=ren_bpb,
                )
                res = engine.render(req)
            sha, _ = self.blob_store.put_audio(res.audio, res.sample_rate)
            lead_s, core_s, tail_s = self._finalize_phrase_timing(
                res, phrase_lead_sec=phr_lead_s, phrase_core_sec=phr_core_s
            )
            payload = {
                "audio_sha256": sha,
                "sample_rate": res.sample_rate,
                "duration_sec": Decimal(str(res.duration_sec)),
                "lead_in_sec": Decimal(str(lead_s)),
                "core_duration_sec": Decimal(str(core_s)),
                "tail_sec": Decimal(str(tail_s)),
                "section_name": section_name,
                "metrics": {
                    **res.metrics,
                    "engine_id": res.engine_id,
                    "model_ref": res.model_ref,
                    "warnings": list(res.warnings),
                },
            }
            graph.recompute_stale(node_id, payload, new_command=new_cmd, new_params=new_orig_params)
            return True, res.warnings

        raise ValueError(f"No recompute handler registered for derived command `{orig.command}`")

    def recompute_node(self, graph: ProvenanceGraph, node_id: str) -> RecomputeReport:
        """Recompute a single stale derived node (plus any stale upstream derived prerequisites) in topological order."""
        node = graph.get(node_id)
        if not isinstance(node.origin, Derivation):
            raise ValueError(f"Node `{node_id}` is not a derived node")
        if not graph.is_stale(node_id):
            return RecomputeReport(refreshed_ids=(), warnings=())

        stale_deps = [uid for uid in graph.upstream(node_id, recursive=True, include_structural=True) if graph.is_stale(uid)]
        ordered = graph.topological_order([*stale_deps, node_id])
        refreshed: list[str] = []
        warnings: list[str] = []
        for nid in ordered:
            did_refresh, warns = self._recompute_single_stale(graph, nid)
            if did_refresh:
                refreshed.append(nid)
                warnings.extend(warns)
        return RecomputeReport(refreshed_ids=tuple(refreshed), warnings=tuple(warnings))


    @staticmethod
    def compute_in_use_ids(graph: ProvenanceGraph) -> set[str]:
        """Return node IDs actively used by `#project.master`, active/populated/score tracks, or `project.*` tags."""
        roots: list[str] = []
        for tag, nid in graph.list_tags().items():
            if tag.startswith("project."):
                roots.append(nid)
        for n in graph.nodes(kind="track"):
            is_score_track = isinstance(n.origin, Derivation) and n.origin.command == "score.to_track"
            has_content = bool(n.payload.get("clips") or n.payload.get("automations"))
            if n.metadata.get("active") is True or is_score_track or has_content:
                roots.append(n.id)
        # Also include any derived bounce whose upstream track is in use
        in_use: set[str] = set()
        for r in roots:
            if r not in graph:
                continue
            in_use.add(r)
            in_use.update(graph.upstream(r, recursive=True, include_structural=True))
        # Mark any `track.bounce` / `arrangement.render` of an in-use track as in-use too
        for n in graph.nodes(kind="realization"):
            if isinstance(n.origin, Derivation) and n.origin.command in ("track.bounce", "arrangement.render"):
                tr_ids = n.origin.inputs.get("track", ())
                if any(tid in in_use for tid in tr_ids):
                    in_use.add(n.id)
                    in_use.update(graph.upstream(n.id, recursive=True, include_structural=True))
        return in_use

    @classmethod
    def find_unused_take_ids(
        cls,
        graph: ProvenanceGraph,
        *,
        in_use_ids: set[str] | None = None,
    ) -> list[str]:
        """Return unnamed derived `realization` IDs safe to prune (not in-use, 0 structural owners, 0 dependents)."""
        in_use = in_use_ids if in_use_ids is not None else cls.compute_in_use_ids(graph)
        out: list[str] = []
        for n in graph.nodes(kind="realization"):
            if not n.is_derived or n.is_named or n.id in in_use:
                continue
            if graph.owner_ids(n.id) or graph.downstream(n.id, recursive=False):
                continue
            out.append(n.id)
        return out

    def recompute_all_stale(self, graph: ProvenanceGraph, *, active_only: bool = False) -> RecomputeReport:
        """Recompute stale derived nodes in upstream-before-downstream topological order.

        When `active_only=True`, only recomputes stale nodes reachable from `#project.master`,
        `project.*` tags, or explicitly active tracks — skipping abandoned test takes!
        """
        stale = list(graph.stale_nodes())
        if active_only:
            in_use = self.compute_in_use_ids(graph)
            stale = [nid for nid in stale if nid in in_use]
        if not stale:
            return RecomputeReport(refreshed_ids=(), warnings=())
        ordered = graph.topological_order(stale)
        refreshed: list[str] = []
        warnings: list[str] = []
        for nid in ordered:
            did_refresh, warns = self._recompute_single_stale(graph, nid)
            if did_refresh:
                refreshed.append(nid)
                warnings.extend(warns)
        return RecomputeReport(refreshed_ids=tuple(refreshed), warnings=tuple(warnings))

    # ------------------------------------------------------------------
    # Non-Blocking Async Placeholders & Lock-Free 3-Phase Recompute (`SPEC-023`)
    # ------------------------------------------------------------------

    def plan_stale_recompute_ids(
        self,
        graph: ProvenanceGraph,
        *,
        node_id: str | None = None,
        active_only: bool = False,
    ) -> tuple[str, ...]:
        """Return topological list of stale derived node IDs to queue without executing them."""
        if node_id is not None:
            node = graph.get(node_id)
            if not isinstance(node.origin, Derivation):
                raise ValueError(f"Node `{node_id}` is not a derived node")
            if not graph.is_stale(node_id):
                return ()
            stale_deps = [
                uid
                for uid in graph.upstream(node_id, recursive=True, include_structural=True)
                if graph.is_stale(uid)
            ]
            return tuple(graph.topological_order([*stale_deps, node_id]))
        stale = list(graph.stale_nodes())
        if active_only:
            in_use = self.compute_in_use_ids(graph)
            stale = [nid for nid in stale if nid in in_use]
        if not stale:
            return ()
        return tuple(graph.topological_order(stale))

    @staticmethod
    def _find_pending_placeholder(
        graph: ProvenanceGraph,
        command: str,
        inputs: Mapping[str, str | Sequence[str]],
        *,
        resolved_seed: int,
        output_key: str = "audio",
    ) -> Node | None:
        """Find an existing unrendered `pending=True` placeholder take for the same `(phrase, voice, seed)` so
        rendering after editing notes/lyrics fills the Track's placed take in-place without creating duplicates."""
        p_id = str(inputs.get("phrase") or "")
        v_id = str(inputs.get("voice") or "")
        if not p_id or not v_id:
            return None
        seed_nid = str(inputs.get("seed") or "")
        for n in graph.nodes(kind="realization"):
            if not n.is_derived or not isinstance(n.origin, Derivation):
                continue
            if not bool(n.payload.get("pending")) or str(n.payload.get("audio_sha256") or ""):
                continue
            if n.origin.command != command or n.origin.output_key != output_key:
                continue
            if n.origin.inputs.get("phrase") != (p_id,) or n.origin.inputs.get("voice") != (v_id,):
                continue
            if seed_nid:
                n_s = n.origin.inputs.get("seed")
                if n_s == (seed_nid,):
                    return n
                if n_s and n_s[0] in graph and graph.get(n_s[0]).kind == "decimal":
                    if int(graph.get(n_s[0]).as_decimal()) == int(resolved_seed):
                        return n
            elif int(n.origin.params.get("seed", resolved_seed)) == int(resolved_seed):
                return n
        return None

    def prepare_realization_placeholder(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        voice_id: str,
        *,
        bpm_node_id: str | None = None,
        key_node_id: str | None = None,
        song_map_id: str | None = None,
        lyrics_node_id: str | None = None,
        seed_node_id: str | None = None,
        prefix_realization_id: str | None = None,
        section_name: str = "",
        seed: int = 42,
        params: Mapping[str, Any] | None = None,
        engine_id: str | None = None,
        sample_rate: int = 48000,
        node_id: str | None = None,
        name: str = "",
        label: str = "",
        allow_empty_lyrics: bool = False,
    ) -> tuple[Node, bool]:
        """Validate recipe, check cache/anchor, or immediately create an empty `pending=True` placeholder take.

        Returns `(node, cache_hit)`. When `cache_hit` is False, `node` is a canonical `realization`
        node in `graph` ready to be filled lock-free by `snapshot_async_recompute` / `execute_async_job`.
        """
        phrase = graph.get(phrase_id)
        voice = graph.get(voice_id)
        if phrase.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{phrase.kind}`")
        if voice.kind != "voice":
            raise TypeError(f"Expected `voice` node, got `{voice.kind}`")

        bpm, _key, ctx_inputs = self._resolve_bpm_and_key(
            graph, bpm_node_id=bpm_node_id, key_node_id=key_node_id, song_map_id=song_map_id
        )
        inputs: dict[str, str] = {"phrase": phrase.id, "voice": voice.id, **ctx_inputs}
        eff_tuning_ph, tuning_nid_ph = resolve_effective_tuning_spec(graph, voice.payload)
        if tuning_nid_ph is not None:
            inputs["tuning"] = tuning_nid_ph
        if lyrics_node_id is not None:
            inputs["lyrics"] = graph.get(lyrics_node_id).id
        resolved_seed = int(seed)
        if seed_node_id is not None:
            s_node = graph.get(seed_node_id)
            if s_node.kind != "decimal":
                raise TypeError(f"seed_node_id must point to a `decimal` node, got `{s_node.kind}`")
            inputs["seed"] = s_node.id
            resolved_seed = int(s_node.as_decimal())
        if prefix_realization_id is not None:
            pref_node = graph.get(prefix_realization_id)
            if pref_node.kind != "realization":
                raise TypeError(f"prefix_realization_id must point to `realization`, got `{pref_node.kind}`")
            inputs["prefix"] = pref_node.id

        lyrics_text = self._extract_canonical_lyrics(graph, phrase, lyrics_node_id)
        voice_role = str(voice.payload["role"])
        if voice_role == "vocal" and not lyrics_text and not allow_empty_lyrics:
            raise EmptyLyricsError(
                f"Vocal voice `{voice.payload['name']}` requires canonical lyrics on phrase `{phrase.id}` "
                "or an upstream `text` node in `lyrics_node_id`."
            )

        target_engine_id = engine_id or str(voice.payload.get("engine_id", "acestep"))
        engine = self.get_engine(target_engine_id)
        command = f"audio.render.{engine.engine_id}"
        merged_params = dict(voice.payload.get("default_params") or {})
        if eff_tuning_ph is not None and "tuning" not in merged_params:
            merged_params["tuning"] = eff_tuning_ph
        if params:
            merged_params.update(params)
        recipe_params: dict[str, Any] = {
            "section_name": section_name,
            "sample_rate": int(sample_rate),
            "params": merged_params,
        }
        if seed_node_id is None:
            recipe_params["seed"] = resolved_seed

        existing = graph.find_derived(command, inputs, output_key="audio", params=recipe_params)
        if existing is not None:
            sha = str(existing.payload.get("audio_sha256", ""))
            if sha and not existing.payload.get("pending") and self.blob_store.has(sha):
                return existing, True
            return existing, False

        anchored = self.find_anchored_realization(
            graph,
            phrase.id,
            voice.id,
            seed=resolved_seed,
            engine_id=target_engine_id,
            bpm_node_id=bpm_node_id,
            key_node_id=key_node_id,
            song_map_id=song_map_id,
            lyrics_node_id=lyrics_node_id,
            prefix_realization_id=prefix_realization_id,
            section_name=section_name,
            params=params,
            sample_rate=sample_rate,
        )
        if anchored is not None:
            return anchored, True

        bpb = beats_per_bar(phrase.payload.get("time_sig", "4/4"))
        est_dur = round(max(0.5, float(Decimal(phrase.payload["length_bars"])) * bpb * 60.0 / max(1.0, bpm)), 4)
        placeholder_payload = {
            "audio_sha256": "",
            "pending": True,
            "sample_rate": int(sample_rate),
            "duration_sec": Decimal(str(est_dur)),
            "section_name": section_name,
            "metrics": {
                "status": "queued",
                "engine_id": engine.engine_id,
                "model_ref": str(voice.payload.get("model_ref", "")),
            },
        }
        if node_id is None:
            pend = self._find_pending_placeholder(
                graph, command, inputs, resolved_seed=resolved_seed, output_key="audio"
            )
            if pend is not None:
                updated_pend = graph.update_derivation_in_place(
                    pend.id,
                    placeholder_payload,
                    new_params=recipe_params,
                    new_inputs=inputs,
                    record_undo=False,
                )
                return updated_pend, False
        is_eng_override = bool(
            str(voice.payload.get("engine_id") or "").strip()
            and engine.engine_id != str(voice.payload.get("engine_id") or "").strip()
        )
        default_lbl = label or f"{self._node_disp(voice)} ({section_name or self._node_disp(phrase)})"
        node = graph.derive(
            command,
            inputs=inputs,
            kind="realization",
            payload=placeholder_payload,
            output_key="audio",
            params=recipe_params,
            node_id=node_id,
            name=name,
            label=default_lbl,
            metadata=({"engine_override": True} if is_eng_override else None),
        )
        return node, False

    def prepare_arrangement_placeholder(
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
        allow_empty_lyrics: bool = False,
    ) -> tuple[Node, bool]:
        """Validate Track×Mixer arrangement render or immediately create an empty `pending=True` placeholder."""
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
        existing = graph.find_derived(command, inputs, output_key="audio", params=recipe_params)
        if existing is not None:
            sha = str(existing.payload.get("audio_sha256", ""))
            if sha and not existing.payload.get("pending") and self.blob_store.has(sha):
                return existing, True
            return existing, False

        mixer_label = self._node_disp(mixer_node) if mixer_node else "Dry"
        track_disp = self._node_disp(track)
        tr_beats = track_total_beats_from_grid(
            float(Decimal(track.payload.get("length_bars", "8"))),
            str(track.payload.get("time_sig", "4/4")),
            track.payload.get("meter_changes") or (),
        )
        est_dur = round(max(1.0, tr_beats * 60.0 / max(1.0, bpm)), 4)
        placeholder_payload = {
            "audio_sha256": "",
            "pending": True,
            "sample_rate": int(sample_rate),
            "duration_sec": Decimal(str(est_dur)),
            "section_name": f"{track_disp} × {mixer_label}",
            "metrics": {
                "status": "queued",
                "engine_id": "arrangement_render",
                "model_ref": mixer_label,
            },
        }
        node = graph.derive(
            command,
            inputs=inputs,
            kind="realization",
            payload=placeholder_payload,
            output_key="audio",
            params=recipe_params,
            node_id=node_id,
            name=name,
            label=label or f"{track_disp} × {mixer_label}",
        )
        return node, False

    @staticmethod
    def _merge_recompute_voice_params(
        frozen_params: Mapping[str, Any] | None,
        voice: Node,
    ) -> dict[str, Any]:
        """Overlay live `voice.payload["default_params"]` onto `orig.params["params"]` during recompute (`BUG-039`)."""
        merged = dict(frozen_params or {})
        v_dp = dict(voice.payload.get("default_params") or {})
        merged.update(v_dp)
        if "knobs" not in v_dp and "knobs" in merged:
            merged.pop("knobs", None)
        return merged

    def _resolve_recompute_engine_and_params(
        self,
        node: Node,
        voice: Node,
    ) -> tuple[str, dict[str, Any], str | None, dict[str, Any] | None]:
        """Follow a `voice`'s live `engine_id` during in-place recompute when the user switches engines (`BUG-046`).

        Pending initial placeholders, explicit `guide_synth` sketch takes, and explicit per-render
        engine overrides (`metadata["engine_override"]`) keep their requested engine; all normal
        Voice takes (`stem_synth`, `wasm_synth`, `finnish_svs`, `acestep`, ...) switch seamlessly
        in place without breaking any downstream Track/Mixer/FX wiring.
        """
        orig = node.origin
        assert isinstance(orig, Derivation)
        orig_eng = orig.command[len("audio.render.") :]
        live_eng = str(voice.payload.get("engine_id") or "").strip()
        is_pending = bool(node.payload.get("pending"))
        is_override = bool(node.metadata.get("engine_override"))
        if not is_pending and not is_override and orig_eng != "guide_synth" and live_eng and live_eng in self._engines:
            eff_eng = live_eng
        else:
            eff_eng = orig_eng

        if eff_eng != orig_eng:
            render_params = dict(voice.payload.get("default_params") or {})
            new_cmd = f"audio.render.{eff_eng}"
            new_orig_params = dict(orig.params)
            new_orig_params["params"] = dict(render_params)
            return eff_eng, render_params, new_cmd, new_orig_params

        render_params = self._merge_recompute_voice_params(orig.params.get("params"), voice)
        return eff_eng, render_params, None, None

    def snapshot_async_recompute(
        self,
        graph: ProvenanceGraph,
        node_id: str,
    ) -> tuple[PreparedAsyncJob | None, bool, tuple[str, ...]]:
        """Phase 1 (under lock, `< 2 ms`): prepare a lock-free `PreparedAsyncJob` for slow audio commands,
        or execute fast pure-CPU derivations (`decimal.transform`, `phrase.*`, `key.detect`) inline.

        Returns `(prepared_job_or_none, did_inline_refresh, inline_warnings)`.
        """
        if node_id not in graph:
            return None, False, ()
        node = graph.get(node_id)
        if not isinstance(node.origin, Derivation):
            raise ValueError(f"Node `{node_id}` is not a derived node and cannot be recomputed")
        if not graph.is_stale(node_id):
            return None, False, ()

        orig = node.origin
        rec_hash, inv_hash = graph.snapshot_derivation_hashes(node_id)

        if orig.command.startswith("audio.render."):
            phrase = graph.get(orig.inputs["phrase"][0])
            voice = graph.get(orig.inputs["voice"][0])
            engine_id, render_params, new_cmd, new_orig_params = self._resolve_recompute_engine_and_params(node, voice)
            engine = self.get_engine(engine_id)
            if new_cmd is not None or new_orig_params is not None:
                rec_hash, inv_hash = graph.snapshot_derivation_hashes(
                    node_id, command=new_cmd, params=new_orig_params
                )
            bpm_id = orig.inputs["bpm"][0] if "bpm" in orig.inputs else None
            key_id = orig.inputs["key"][0] if "key" in orig.inputs else None
            sm_id = orig.inputs["song_map"][0] if "song_map" in orig.inputs else None
            lyrics_id = orig.inputs["lyrics"][0] if "lyrics" in orig.inputs else None
            prefix_id = orig.inputs["prefix"][0] if "prefix" in orig.inputs else None

            bpm, key, _ = self._resolve_bpm_and_key(graph, bpm_node_id=bpm_id, key_node_id=key_id, song_map_id=sm_id)
            lyrics_text = self._extract_canonical_lyrics(graph, phrase, lyrics_id)
            voice_role = str(voice.payload["role"])
            if voice_role == "vocal" and not lyrics_text:
                raise EmptyLyricsError(
                    f"Cannot recompute vocal realization `{node_id}`: upstream phrase/lyrics are empty."
                )

            ref_path = self._resolve_timbre_ref_path(graph, voice)
            prefix_path: Path | None = None
            if prefix_id is not None:
                pref_node = graph.get(prefix_id)
                pref_sha = str(pref_node.payload.get("audio_sha256", ""))
                if pref_sha and self.blob_store.has(pref_sha):
                    prefix_path = self.blob_store.path_for(pref_sha)

            seed = int(graph.get(orig.inputs["seed"][0]).as_decimal()) if "seed" in orig.inputs else int(orig.params.get("seed", 42))
            section_name = str(orig.params.get("section_name", ""))
            sample_rate = int(orig.params.get("sample_rate", 48000))

            ren_notes, ren_bars, ren_bpb, phr_lead_s, phr_core_s = self._prepare_phrase_render_spec(
                phrase, bpm=bpm, seed=seed
            )
            rec_params = dict(render_params)
            eff_ts_a, _tnid_a = resolve_effective_tuning_spec(graph, voice.payload)
            if eff_ts_a is not None:
                rec_params["tuning"] = eff_ts_a
            else:
                rec_params.pop("tuning", None)
            if engine.engine_id == "wasm_synth" and "knob_curves" not in rec_params:
                pkc = self.collect_effective_phrase_knob_curves(graph, phrase, voice, seed=seed, params=rec_params)
                if pkc:
                    rec_params["knob_curves"] = pkc
            if engine.engine_id == "finnish_svs" and "vocal_curves" not in rec_params:
                pvc, _ = self.collect_phrase_vocal_curves(
                    graph, phrase, lead_in_beats=float(Decimal(str(phrase.payload.get("lead_in_beats", 0) or 0)))
                )
                if pvc:
                    rec_params["vocal_curves"] = pvc
            req = RenderRequest(
                phrase_notes=ren_notes,
                length_bars=ren_bars,
                bpm=bpm,
                key=key,
                voice_name=self._node_disp(voice),
                voice_role=voice_role,
                caption=self._resolve_voice_caption(graph, voice),
                model_ref=str(voice.payload.get("model_ref", "")),
                lyrics_text=lyrics_text,
                language=str(phrase.payload.get("language", "fi")),
                section_name=section_name,
                seed=seed,
                sample_rate=sample_rate,
                params=rec_params,
                reference_audio_path=ref_path,
                prefix_audio_path=prefix_path,
                beats_per_bar=ren_bpb,
            )

            def _work_render() -> tuple[dict[str, Any], tuple[str, ...]]:
                res = engine.render(req)
                sha, _ = self.blob_store.put_audio(res.audio, res.sample_rate)
                lead_s, core_s, tail_s = self._finalize_phrase_timing(
                    res, phrase_lead_sec=phr_lead_s, phrase_core_sec=phr_core_s
                )
                payload = {
                    "audio_sha256": sha,
                    "sample_rate": res.sample_rate,
                    "duration_sec": Decimal(str(res.duration_sec)),
                    "lead_in_sec": Decimal(str(lead_s)),
                    "core_duration_sec": Decimal(str(core_s)),
                    "tail_sec": Decimal(str(tail_s)),
                    "section_name": section_name,
                    "metrics": {
                        **res.metrics,
                        "engine_id": res.engine_id,
                        "model_ref": res.model_ref,
                        "warnings": list(res.warnings),
                    },
                }
                return payload, tuple(res.warnings)

            return PreparedAsyncJob(
                node_id,
                new_cmd or orig.command,
                rec_hash,
                inv_hash,
                _work_render,
                new_command=new_cmd,
                new_params=new_orig_params,
            ), False, ()

        if orig.command == "voice.synthesize_ref":
            params_copy = dict(orig.params)
            sec_name = str(node.name or node.payload.get("section_name", "Designed Voice"))

            def _work_voice() -> tuple[dict[str, Any], tuple[str, ...]]:
                audio, sr, metrics = synthesize_voice_sample(params_copy)
                sha, _ = self.blob_store.put_audio(audio, sr)
                dur_sec = round(float(len(audio)) / float(sr), 4)
                payload = {
                    "audio_sha256": sha,
                    "sample_rate": sr,
                    "duration_sec": Decimal(str(dur_sec)),
                    "section_name": sec_name,
                    "metrics": {**metrics, "engine_id": "voice_designer"},
                }
                return payload, ()

            return PreparedAsyncJob(node_id, orig.command, rec_hash, inv_hash, _work_voice), False, ()

        if orig.command in ("arrangement.render", "track.bounce", "fx.apply", "mix.bounce", "score.to_track"):
            # Snapshot an isolated pure-Python graph copy so DSP synthesis runs 100% lock-free!
            snap = ProvenanceGraph.from_dict(graph.to_dict())

            def _work_dsp() -> tuple[dict[str, Any], tuple[str, ...]]:
                did, warns = self._recompute_single_stale(snap, node_id)
                if not did or node_id not in snap:
                    return dict(node.payload), warns
                return snap.get(node_id).payload_copy(), warns

            return PreparedAsyncJob(node_id, orig.command, rec_hash, inv_hash, _work_dsp), False, ()

        # Fast pure-CPU derivations (`decimal.transform`, `phrase.*`, `key.detect`) execute inline (< 1 ms)
        did, warns = self._recompute_single_stale(graph, node_id)
        return None, did, warns

    @staticmethod
    def execute_async_job(job: PreparedAsyncJob) -> tuple[dict[str, Any], tuple[str, ...]]:
        """Phase 2 (OUTSIDE graph lock): execute heavy audio/DSP computation."""
        return job.work_fn()

    @staticmethod
    def commit_async_job(
        graph: ProvenanceGraph,
        job: PreparedAsyncJob,
        payload: Mapping[str, Any],
    ) -> Node | None:
        """Phase 3 (under lock, `< 1 ms`): commit filled payload with exact snapshot provenance.

        Returns the refreshed `Node`, or `None` if the node was deleted while rendering.
        """
        if job.node_id not in graph:
            return None
        existing = graph.get(job.node_id)
        if not isinstance(existing.origin, Derivation):
            return None
        return graph.recompute_stale(
            job.node_id,
            payload,
            recipe_hash=job.recipe_hash,
            invocation_hash=job.invocation_hash,
            new_command=job.new_command,
            new_params=job.new_params,
            record_undo=False,
        )
