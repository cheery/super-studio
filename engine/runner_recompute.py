"""Stale recomputation, in-use auditing & async render placeholders mixin (`WRK-107`)."""
from __future__ import annotations

from core.tuning import resolve_effective_tuning_spec
from .runner_shared import *  # noqa: F401,F403


class RunnerRecomputeMixin:
    """Extracted recompute, staleness planning, and async snapshot/commit methods for `StudioRunner`."""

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
                output_key=orig.output_key,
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
