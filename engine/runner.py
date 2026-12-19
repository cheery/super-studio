"""DAG-driven studio command orchestrator (`engine/runner.py`).

Connects `core.ProvenanceGraph` (including Named DAG Tags like `project.bpm` / `project.key`)
with `AudioBlobStore`, `engine/finnish.py`, and pluggable `AudioEngine` backends.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from core import Derivation, EmptyLyricsError, Node, ProvenanceGraph

from .finnish import AlignmentReport, align_lyrics_to_notes, detect_key
from .protocol import AudioEngine, GuideSynthEngine, RenderRequest
from .store import AudioBlobStore


@dataclass(frozen=True)
class RenderExecution:
    """Result of executing or reusing a `Realization` node in the DAG."""

    node: Node
    audio_path: Path
    cache_hit: bool
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecomputeReport:
    """Summary of refreshing one or more stale derived nodes in topological order."""

    refreshed_ids: tuple[str, ...]
    warnings: tuple[str, ...] = ()


class StudioRunner:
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

    # ------------------------------------------------------------------
    # Linguistic & Music-Theory DAG Commands (`WRK-002` wired to DAG!)
    # ------------------------------------------------------------------

    def detect_and_derive_key(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        bind_project_key: bool = False,
    ) -> dict[str, Node]:
        """Run `finnish.detect_key` on a `phrase` node, deriving immutable `key` (`text`) + `in_scale_ratio` (`decimal`)."""
        phrase = graph.get(phrase_id)
        if phrase.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({phrase_id})")
        est = detect_key(phrase.payload["notes"])
        derived = graph.derive_many(
            "finnish.detect_key",
            inputs={"phrase": phrase_id},
            outputs={
                "key": ("text", {"value": est.key, "language": "", "role": "key"}),
                "in_scale_ratio": ("decimal", {"value": Decimal(str(est.in_scale_ratio)), "unit": "ratio"}),
            },
            labels={"key": f"Detected Key ({est.key})", "in_scale_ratio": "Diatonic Ratio"},
        )
        if bind_project_key:
            graph.bind_tag("project.key", derived["key"].id)
        return derived

    def check_phrase_alignment(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        lyrics_node_id: str | None = None,
    ) -> AlignmentReport:
        """Inspect Finnish syllable-to-note alignment for a `phrase` (and optional upstream `text` lyrics node)."""
        phrase = graph.get(phrase_id)
        if phrase.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({phrase_id})")
        lyrics = self._extract_canonical_lyrics(graph, phrase, lyrics_node_id)
        return align_lyrics_to_notes(lyrics, phrase.payload["notes"])

    # ------------------------------------------------------------------
    # Audio Rendering (Tag Resolution + Pre-GPU Idempotent Caching)
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_canonical_lyrics(
        graph: ProvenanceGraph,
        phrase: Node,
        lyrics_node_id: str | None,
    ) -> str:
        if lyrics_node_id is not None:
            lyr_node = graph.get(lyrics_node_id)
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

        return (bpm_val if bpm_val is not None else 120.0), (key_val or "C major"), extra_inputs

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
        prefix_realization_id: str | None = None,
        section_name: str = "",
        seed: int = 42,
        params: Mapping[str, Any] | None = None,
        engine_id: str | None = None,
        sample_rate: int = 48000,
        node_id: str | None = None,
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
        inputs: dict[str, str] = {"phrase": phrase.id, "voice": voice.id, **ctx_inputs}
        if lyrics_node_id is not None:
            inputs["lyrics"] = graph.get(lyrics_node_id).id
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
        if params:
            merged_params.update(params)
        recipe_params = {
            "seed": int(seed),
            "section_name": section_name,
            "sample_rate": int(sample_rate),
            "params": merged_params,
        }

        # ENG-2: Pre-GPU idempotent cache hit!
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

        ref_path: Path | None = None
        timbre_sha = voice.payload.get("timbre_ref_sha")
        if timbre_sha and self.blob_store.has(timbre_sha):
            ref_path = self.blob_store.path_for(timbre_sha)

        req = RenderRequest(
            phrase_notes=tuple(phrase.payload["notes"]),
            length_bars=float(Decimal(phrase.payload["length_bars"])),
            bpm=bpm,
            key=key,
            voice_name=str(voice.payload["name"]),
            voice_role=voice_role,
            caption=str(voice.payload.get("caption", "")),
            model_ref=str(voice.payload.get("model_ref", "")),
            lyrics_text=lyrics_text,
            language=str(phrase.payload.get("language", "fi")),
            section_name=section_name,
            seed=int(seed),
            sample_rate=int(sample_rate),
            params=merged_params,
            reference_audio_path=ref_path,
            prefix_audio_path=prefix_path,
        )
        res = engine.render(req)
        sha, audio_path = self.blob_store.put_audio(res.audio, res.sample_rate)

        realization_payload = {
            "audio_sha256": sha,
            "sample_rate": res.sample_rate,
            "duration_sec": Decimal(str(res.duration_sec)),
            "section_name": section_name,
            "metrics": {
                **res.metrics,
                "engine_id": res.engine_id,
                "model_ref": res.model_ref,
                "warnings": list(res.warnings),
            },
        }
        node = graph.derive(
            command,
            inputs=inputs,
            kind="realization",
            payload=realization_payload,
            output_key="audio",
            params=recipe_params,
            node_id=node_id,
            label=label or f"{voice.payload['name']} ({section_name or phrase.payload['name']})",
        )
        return RenderExecution(node=node, audio_path=audio_path, cache_hit=False, warnings=res.warnings)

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
    ) -> tuple[np.ndarray, float, tuple[str, ...]]:
        clips = list(track.payload.get("clips") or [])
        if not clips:
            raise ValueError(f"Track `{track.id}` has no clips to bounce.")

        sec_per_beat = 60.0 / max(1.0, float(bpm))
        placed: list[tuple[int, np.ndarray]] = []
        unique_real_ids: list[str] = []
        seen_real: set[str] = set()
        total_samples = 0

        for clip in clips:
            rid = str(clip["realization_id"])
            r_node = graph.get(rid)
            if r_node.kind != "realization":
                raise TypeError(f"Track clip `{clip['clip_id']}` references `{rid}` of kind `{r_node.kind}`, expected `realization`")
            if rid not in seen_real:
                seen_real.add(rid)
                unique_real_ids.append(rid)

            audio, _ = self.blob_store.get_audio(str(r_node.payload["audio_sha256"]), target_sr=sample_rate)
            trim_start = int(round(float(Decimal(clip.get("trim_start_sec", "0"))) * sample_rate))
            trim_end = (
                int(round(float(Decimal(clip["trim_end_sec"])) * sample_rate))
                if clip.get("trim_end_sec") is not None
                else len(audio)
            )
            seg = audio[max(0, trim_start) : min(len(audio), max(trim_start, trim_end))].astype(np.float64, copy=True)
            if len(seg) == 0:
                continue

            gain_db = float(Decimal(clip.get("gain_db", "0")))
            if abs(gain_db) > 1e-6:
                seg *= 10.0 ** (gain_db / 20.0)

            # Soft 5 ms anti-click edge fade
            fade_n = min(int(round(0.005 * sample_rate)), len(seg) // 4)
            if fade_n > 1:
                ramp = np.linspace(0.0, 1.0, fade_n, dtype=np.float64)[:, None]
                seg[:fade_n] *= ramp
                seg[-fade_n:] *= ramp[::-1]

            start_sample = int(round(float(Decimal(clip["start_beat"])) * sec_per_beat * sample_rate))
            placed.append((start_sample, seg))
            total_samples = max(total_samples, start_sample + len(seg))

        if total_samples == 0:
            raise ValueError(f"Track `{track.id}` clips produced zero audio samples after trimming.")

        mix = np.zeros((total_samples, 2), dtype=np.float64)
        for start_sample, seg in placed:
            mix[start_sample : start_sample + len(seg)] += seg

        peak = float(np.max(np.abs(mix))) if len(mix) else 0.0
        if peak > 0.98:
            mix *= 0.98 / peak

        dur_sec = round(float(len(mix)) / float(sample_rate), 4)
        return mix.astype(np.float32), dur_sec, tuple(unique_real_ids)

    def bounce_track(
        self,
        graph: ProvenanceGraph,
        track_id: str,
        *,
        bpm_node_id: str | None = None,
        song_map_id: str | None = None,
        sample_rate: int = 48000,
        node_id: str | None = None,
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
        # Keep only timing-relevant context (`bpm` / `song_map`) plus unique clip realization IDs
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

        audio, dur_sec, _ = self._synthesize_track_audio(graph, track, bpm=bpm, sample_rate=int(sample_rate))
        sha, audio_path = self.blob_store.put_audio(audio, int(sample_rate))
        real_payload = {
            "audio_sha256": sha,
            "sample_rate": int(sample_rate),
            "duration_sec": Decimal(str(dur_sec)),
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
            label=label or f"Bounce: {track.payload['name']}",
        )
        return RenderExecution(node=node, audio_path=audio_path, cache_hit=False, warnings=())

    # ------------------------------------------------------------------
    # Refresh / Recompute Stale Derived Nodes (Single or All in Topo Order)
    # ------------------------------------------------------------------

    def _recompute_single_stale(self, graph: ProvenanceGraph, node_id: str) -> tuple[bool, tuple[str, ...]]:
        node = graph.get(node_id)
        if not isinstance(node.origin, Derivation):
            raise ValueError(f"Node `{node_id}` is not a derived node and cannot be recomputed")
        if not graph.is_stale(node_id):
            return False, ()

        orig = node.origin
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

        if orig.command == "track.bounce":
            track = graph.get(orig.inputs["track"][0])
            bpm_id = orig.inputs["bpm"][0] if "bpm" in orig.inputs else None
            sm_id = orig.inputs["song_map"][0] if "song_map" in orig.inputs else None
            bpm, _key, _ = self._resolve_bpm_and_key(graph, bpm_node_id=bpm_id, key_node_id=None, song_map_id=sm_id)
            sample_rate = int(orig.params.get("sample_rate", 48000))
            audio, dur_sec, _ = self._synthesize_track_audio(graph, track, bpm=bpm, sample_rate=sample_rate)
            sha, _ = self.blob_store.put_audio(audio, sample_rate)
            payload = {
                "audio_sha256": sha,
                "sample_rate": sample_rate,
                "duration_sec": Decimal(str(dur_sec)),
                "section_name": track.payload["name"],
                "metrics": {
                    "engine_id": "track_bounce",
                    "model_ref": "lossless_summing",
                    "clip_count": len(track.payload.get("clips") or []),
                },
            }
            graph.recompute_stale(node_id, payload)
            return True, ()

        if orig.command.startswith("audio.render."):
            engine_id = orig.command[len("audio.render.") :]
            engine = self.get_engine(engine_id)
            phrase = graph.get(orig.inputs["phrase"][0])
            voice = graph.get(orig.inputs["voice"][0])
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

            ref_path: Path | None = None
            timbre_sha = voice.payload.get("timbre_ref_sha")
            if timbre_sha and self.blob_store.has(timbre_sha):
                ref_path = self.blob_store.path_for(timbre_sha)
            prefix_path: Path | None = None
            if prefix_id is not None:
                pref_node = graph.get(prefix_id)
                prefix_path = self.blob_store.path_for(pref_node.payload["audio_sha256"])

            seed = int(orig.params.get("seed", 42))
            section_name = str(orig.params.get("section_name", ""))
            sample_rate = int(orig.params.get("sample_rate", 48000))
            render_params = dict(orig.params.get("params") or {})

            req = RenderRequest(
                phrase_notes=tuple(phrase.payload["notes"]),
                length_bars=float(Decimal(phrase.payload["length_bars"])),
                bpm=bpm,
                key=key,
                voice_name=str(voice.payload["name"]),
                voice_role=voice_role,
                caption=str(voice.payload.get("caption", "")),
                model_ref=str(voice.payload.get("model_ref", "")),
                lyrics_text=lyrics_text,
                language=str(phrase.payload.get("language", "fi")),
                section_name=section_name,
                seed=seed,
                sample_rate=sample_rate,
                params=render_params,
                reference_audio_path=ref_path,
                prefix_audio_path=prefix_path,
            )
            res = engine.render(req)
            sha, _ = self.blob_store.put_audio(res.audio, res.sample_rate)
            payload = {
                "audio_sha256": sha,
                "sample_rate": res.sample_rate,
                "duration_sec": Decimal(str(res.duration_sec)),
                "section_name": section_name,
                "metrics": {
                    **res.metrics,
                    "engine_id": res.engine_id,
                    "model_ref": res.model_ref,
                    "warnings": list(res.warnings),
                },
            }
            graph.recompute_stale(node_id, payload)
            return True, res.warnings

        raise ValueError(f"No recompute handler registered for derived command `{orig.command}`")

    def recompute_node(self, graph: ProvenanceGraph, node_id: str) -> RecomputeReport:
        """Recompute a single stale derived node (plus any stale upstream derived prerequisites) in topological order."""
        node = graph.get(node_id)
        if not isinstance(node.origin, Derivation):
            raise ValueError(f"Node `{node_id}` is not a derived node")
        if not graph.is_stale(node_id):
            return RecomputeReport(refreshed_ids=(), warnings=())

        stale_deps = [uid for uid in graph.upstream(node_id, recursive=True) if graph.is_stale(uid)]
        ordered = graph.topological_order([*stale_deps, node_id])
        refreshed: list[str] = []
        warnings: list[str] = []
        for nid in ordered:
            did_refresh, warns = self._recompute_single_stale(graph, nid)
            if did_refresh:
                refreshed.append(nid)
                warnings.extend(warns)
        return RecomputeReport(refreshed_ids=tuple(refreshed), warnings=tuple(warnings))

    def recompute_all_stale(self, graph: ProvenanceGraph) -> RecomputeReport:
        """Recompute every currently stale derived node in upstream-before-downstream topological order."""
        stale = graph.stale_nodes()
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
