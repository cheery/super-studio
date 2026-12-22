"""DAG-driven studio command orchestrator (`engine/runner.py`).

Connects `core.ProvenanceGraph` (including Named DAG Tags like `project.bpm` / `project.key`)
with `AudioBlobStore`, `engine/finnish.py`, and pluggable `AudioEngine` backends.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from core import (
    Derivation,
    EmptyLyricsError,
    Node,
    ProvenanceGraph,
    apply_rhythm_to_phrase,
    arpeggiate_phrase,
    arrange_phrases,
    beats_per_bar,
    concat_phrases,
    evaluate_arrange_block,
    generate_chord_phrase,
    generate_euclidean_phrase,
    harmonize_phrase,
    humanize_phrase,
    invert_phrase,
    merge_phrases,
    normalize_arrange_block,
    repeat_phrase,
    retrograde_phrase,
    scale_time_phrase,
    slice_phrase,
    track_total_beats_from_grid,
    voicing_shape_phrase,
)

from .finnish import AlignmentReport, align_lyrics_to_notes, detect_key
from .mixer_dsp import apply_gain_and_pan, evaluate_automation_samples, process_fx_chain
from .protocol import AudioEngine, GuideSynthEngine, RenderRequest
from .store import AudioBlobStore
from .voice_designer import VoiceDesignSpec, synthesize_voice_sample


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


@dataclass(frozen=True)
class ScoreToTrackResult:
    """Result of rendering a multi-stave `score` node into a multi-lane `track` (`SPEC-032`)."""

    track_node: Node
    realization_ids: tuple[str, ...]
    rendered_count: int
    reused_count: int
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class PreparedAsyncJob:
    """Immutable lock-free compute job snapshotted from `ProvenanceGraph` (`SPEC-023`)."""

    node_id: str
    command: str
    recipe_hash: str
    invocation_hash: str
    work_fn: Callable[[], tuple[dict[str, Any], tuple[str, ...]]]
    new_command: str | None = None
    new_params: dict[str, Any] | None = None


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
    # Live Pure-Python Derivations (`SPEC-015`: `decimal.transform`, `phrase.transpose`)
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_decimal_transform_payload(
        src: Node,
        *,
        op: str,
        factor: Decimal | None = None,
        delta: Decimal | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        if src.kind != "decimal":
            raise TypeError(f"Expected `decimal` node, got `{src.kind}` ({src.id})")
        val = src.as_decimal()
        unit = str(src.payload.get("unit", ""))
        op_norm = op.strip().lower()
        if op_norm == "scale":
            if factor is None:
                raise ValueError("`decimal.transform` with op='scale' requires `factor`")
            fac = Decimal(str(factor))
            out_val = (val * fac).normalize()
            params = {"op": "scale", "factor": str(fac)}
            suffix = f"×{fac.normalize()}"
        elif op_norm == "offset":
            if delta is None:
                raise ValueError("`decimal.transform` with op='offset' requires `delta`")
            dlt = Decimal(str(delta))
            out_val = (val + dlt).normalize()
            params = {"op": "offset", "delta": str(dlt)}
            sign = "+" if dlt >= 0 else ""
            suffix = f"{sign}{dlt.normalize()}"
        else:
            raise ValueError(f"Unsupported decimal.transform op `{op}` (expected 'scale' or 'offset')")
        if unit.lower() == "bpm" and not (Decimal("30") <= out_val <= Decimal("260")):
            raise ValueError(f"Derived BPM must be between 30 and 260 (got {out_val})")
        return {"value": out_val, "unit": unit}, params, suffix

    def derive_decimal_transform(
        self,
        graph: ProvenanceGraph,
        input_id: str,
        *,
        op: str = "scale",
        factor: Decimal | float | str | None = None,
        delta: Decimal | float | str | None = None,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a live `decimal` node via `decimal.transform` (`scale`/`offset`), optionally replacing `replace_id`."""
        src = graph.get(input_id)
        fac = Decimal(str(factor)) if factor is not None else None
        dlt = Decimal(str(delta)) if delta is not None else None
        payload, params, suffix = self._compute_decimal_transform_payload(src, op=op, factor=fac, delta=dlt)
        base_name = src.name or src.label or src.id
        derived = graph.derive(
            "decimal.transform",
            inputs={"value": src.id},
            kind="decimal",
            payload=payload,
            output_key="value",
            params=params,
            name=name or f"{base_name} ({suffix})",
            label=label or f"{base_name} ({suffix})",
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    @staticmethod
    def _compute_phrase_transpose_payload(src: Node, semitones: int) -> dict[str, Any]:
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({src.id})")
        semi = int(semitones)
        if not (-36 <= semi <= 36):
            raise ValueError(f"Transpose semitones must be in [-36, 36], got {semi}")
        out = src.payload_copy()
        sign = "+" if semi >= 0 else ""
        out["name"] = f"{src.payload.get('name') or src.name or src.id} ({sign}{semi}st)"
        new_notes: list[dict[str, Any]] = []
        for nt in out.get("notes") or ():
            nd = dict(nt)
            nd["pitch"] = max(24, min(108, int(nd.get("pitch", 60)) + semi))
            new_notes.append(nd)
        out["notes"] = new_notes
        return out

    def derive_phrase_transpose(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        semitones: int,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a live transposed `phrase` node (`phrase.transpose`), optionally replacing `replace_id`."""
        src = graph.get(phrase_id)
        semi = int(semitones)
        payload = self._compute_phrase_transpose_payload(src, semi)
        sign = "+" if semi >= 0 else ""
        base_name = src.name or src.payload.get("name") or src.id
        derived = graph.derive(
            "phrase.transpose",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={"semitones": semi},
            name=name or f"{base_name} ({sign}{semi}st)",
            label=label or f"{base_name} ({sign}{semi}st)",
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    # ------------------------------------------------------------------
    # Composable Procedural Phrase Algebra (`SPEC-020` / `WRK-016`)
    # ------------------------------------------------------------------

    def _resolve_key_only(self, graph: ProvenanceGraph, key_node_id: str | None = None) -> tuple[str, str | None]:
        k_node = graph.get(key_node_id) if key_node_id is not None else graph.get_tag_node("project.key")
        if k_node is not None:
            if k_node.kind != "text":
                raise TypeError(f"Key node `{k_node.id}` must be `text`, got `{k_node.kind}`")
            return k_node.as_text(), k_node.id
        sm_node = graph.get_tag_node("project.song_map")
        if sm_node is not None and sm_node.kind == "song_map":
            return str(sm_node.payload.get("key", "C major")), None
        return "C major", None

    def derive_phrase_chords(
        self,
        graph: ProvenanceGraph,
        progression: str | None = None,
        *,
        progression_node_id: str | None = None,
        key_node_id: str | None = None,
        bars: float | str | None = None,
        octave: int = 3,
        voicing: str = "close",
        velocity: int = 84,
        gate: float = 0.95,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a live chord-progression `phrase` node (`phrase.chords`) wired to a `text` progression + key."""
        if progression_node_id is not None:
            prog_node = graph.get(progression_node_id)
            if prog_node.kind != "text":
                raise TypeError(f"Expected `text` progression node, got `{prog_node.kind}`")
            prog_text = prog_node.as_text()
        else:
            prog_text = (progression or "").strip()
            if not prog_text:
                raise ValueError("`phrase.chords` requires a non-empty progression string (e.g. 'Am | F | C | G')")
            prog_node = graph.create_node(
                "text",
                {"value": prog_text, "language": "", "role": "chord_progression"},
                name=f"Chords: {prog_text[:20]}",
                label=f"Chords: {prog_text[:20]}",
            )

        key_str, resolved_key_id = self._resolve_key_only(graph, key_node_id=key_node_id)
        is_auto_bars = bars is None or (isinstance(bars, str) and bars.strip().lower() in ("", "auto", "none"))
        bars_param: float | str = "auto" if is_auto_bars else float(bars)
        payload = generate_chord_phrase(
            prog_text,
            key=key_str,
            bars=bars_param,
            octave=int(octave),
            voicing=str(voicing),
            velocity=int(velocity),
            gate=float(gate),
            name=name,
        )
        inputs: dict[str, str] = {"progression": prog_node.id}
        if resolved_key_id is not None:
            inputs["key"] = resolved_key_id
        params = {
            "bars": bars_param,
            "octave": int(octave),
            "voicing": str(voicing),
            "velocity": int(velocity),
            "gate": float(gate),
        }
        disp = name or payload["name"]
        return graph.derive(
            "phrase.chords",
            inputs=inputs,
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )

    def derive_phrase_euclidean(
        self,
        graph: ProvenanceGraph,
        k: int = 5,
        n: int = 8,
        *,
        rotation: int = 0,
        k_node_id: str | None = None,
        n_node_id: str | None = None,
        rot_node_id: str | None = None,
        step_beats: float = 0.25,
        bars: float = 4.0,
        pitch: int = 60,
        velocity: int = 92,
        accent_velocity: int = 116,
        accent_every: int = 4,
        swing: float = 0.0,
        gate: float = 0.8,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a live Euclidean rhythm `phrase` (`phrase.euclidean`) wired to editable `k`/`n`/`rot` decimals."""
        if k_node_id is not None:
            k_node = graph.get(k_node_id)
            k_val = int(k_node.as_decimal())
        else:
            k_val = int(k)
            k_node = graph.create_node("decimal", {"value": Decimal(k_val), "unit": "pulses"}, name=f"Euclid k={k_val}", label=f"Euclid k={k_val}")

        if n_node_id is not None:
            n_node = graph.get(n_node_id)
            n_val = int(n_node.as_decimal())
        else:
            n_val = int(n)
            n_node = graph.create_node("decimal", {"value": Decimal(n_val), "unit": "steps"}, name=f"Euclid n={n_val}", label=f"Euclid n={n_val}")

        if rot_node_id is not None:
            rot_node = graph.get(rot_node_id)
            rot_val = int(rot_node.as_decimal())
        else:
            rot_val = int(rotation)
            rot_node = graph.create_node("decimal", {"value": Decimal(rot_val), "unit": "rot"}, name=f"Euclid rot={rot_val}", label=f"Euclid rot={rot_val}")

        payload = generate_euclidean_phrase(
            k_val,
            n_val,
            rotation=rot_val,
            step_beats=float(step_beats),
            bars=float(bars),
            pitch=int(pitch),
            velocity=int(velocity),
            accent_velocity=int(accent_velocity),
            accent_every=int(accent_every),
            swing=float(swing),
            gate=float(gate),
            name=name,
        )
        params = {
            "step_beats": float(step_beats),
            "bars": float(bars),
            "pitch": int(pitch),
            "velocity": int(velocity),
            "accent_velocity": int(accent_velocity),
            "accent_every": int(accent_every),
            "swing": float(swing),
            "gate": float(gate),
        }
        disp = name or payload["name"]
        return graph.derive(
            "phrase.euclidean",
            inputs={"k": k_node.id, "n": n_node.id, "rot": rot_node.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )

    @staticmethod
    def _node_disp(node: Node) -> str:
        """Canonical current display name preferring renamed `node.name` over creation-time `payload['name']` (`BUG-037`)."""
        return node.name or node.label or str((node.payload or {}).get("name") or "") or node.id

    @classmethod
    def _named_payload(cls, node: Node, graph: ProvenanceGraph | None = None) -> dict[str, Any]:
        pl = dict(node.payload)
        pl["name"] = cls._node_disp(node)
        if graph is not None and node.kind == "phrase":
            lnid = pl.get("lyrics_node_id")
            if lnid and str(lnid) in graph:
                ln = graph.get(str(lnid))
                if ln.kind == "text":
                    pl["lyrics_text"] = ln.as_text()
        return pl

    def derive_phrase_arpeggiate(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        pattern: str = "up",
        rate_beats: float = 0.25,
        octaves: int = 1,
        gate: float = 0.85,
        seed: int = 42,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive an arpeggiated `phrase` from any chord/polyphonic `phrase` (`phrase.arpeggiate`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = arpeggiate_phrase(
            self._named_payload(src),
            pattern=str(pattern),
            rate_beats=float(rate_beats),
            octaves=int(octaves),
            gate=float(gate),
            seed=int(seed),
            name=name,
        )
        params = {
            "pattern": str(pattern),
            "rate_beats": float(rate_beats),
            "octaves": int(octaves),
            "gate": float(gate),
            "seed": int(seed),
        }
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.arpeggiate",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_apply_rhythm(
        self,
        graph: ProvenanceGraph,
        harmony_id: str,
        rhythm_id: str,
        *,
        mode: str = "chord",
        octaves: int = 1,
        gate: float = 0.9,
        seed: int = 42,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Gate/drive a harmony `phrase` using a rhythm `phrase` (`phrase.apply_rhythm`)."""
        h_node = graph.get(harmony_id)
        r_node = graph.get(rhythm_id)
        if h_node.kind != "phrase":
            raise TypeError(f"Expected harmony `phrase` node, got `{h_node.kind}` ({harmony_id})")
        if r_node.kind != "phrase":
            raise TypeError(f"Expected rhythm `phrase` node, got `{r_node.kind}` ({rhythm_id})")
        payload = apply_rhythm_to_phrase(
            self._named_payload(h_node),
            self._named_payload(r_node),
            mode=str(mode),
            octaves=int(octaves),
            gate=float(gate),
            seed=int(seed),
            name=name,
        )
        params = {"mode": str(mode), "octaves": int(octaves), "gate": float(gate), "seed": int(seed)}
        disp = name or payload["name"]
        return graph.derive(
            "phrase.apply_rhythm",
            inputs={"harmony": h_node.id, "rhythm": r_node.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )

    def derive_phrase_merge(
        self,
        graph: ProvenanceGraph,
        phrase_ids: Sequence[str],
        *,
        bars: float | None = None,
        dedupe: bool = True,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Compose 2+ `phrase` nodes into ONE single polyphonic `phrase` (`phrase.merge`)."""
        ids = tuple(str(pid) for pid in phrase_ids)
        nodes = [graph.get(pid) for pid in ids]
        for n in nodes:
            if n.kind != "phrase":
                raise TypeError(f"`phrase.merge` expects `phrase` nodes, got `{n.kind}` ({n.id})")
        payload = merge_phrases(
            [self._named_payload(n) for n in nodes],
            bars=float(bars) if bars is not None else None,
            dedupe=bool(dedupe),
            name=name,
        )
        params: dict[str, Any] = {"dedupe": bool(dedupe)}
        if bars is not None:
            params["bars"] = float(bars)
        disp = name or payload["name"]
        return graph.derive(
            "phrase.merge",
            inputs={"phrases": ids},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )

    def derive_phrase_concat(
        self,
        graph: ProvenanceGraph,
        phrase_ids: Sequence[str],
        *,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Chain 2+ `phrase` nodes sequentially into one longer `phrase` (`phrase.concat`)."""
        ids = tuple(str(pid) for pid in phrase_ids)
        nodes = [graph.get(pid) for pid in ids]
        for n in nodes:
            if n.kind != "phrase":
                raise TypeError(f"`phrase.concat` expects `phrase` nodes, got `{n.kind}` ({n.id})")
        payload = concat_phrases([self._named_payload(n) for n in nodes], name=name)
        disp = name or payload["name"]
        return graph.derive(
            "phrase.concat",
            inputs={"phrases": ids},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={},
            name=disp,
            label=label or disp,
        )

    def derive_phrase_harmonize(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        degree: int = 3,
        key_node_id: str | None = None,
        include_source: bool = False,
        velocity_scale: float = 0.88,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a diatonic harmony `phrase` locked to `#project.key` (`phrase.harmonize`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        key_str, resolved_key_id = self._resolve_key_only(graph, key_node_id=key_node_id)
        payload = harmonize_phrase(
            self._named_payload(src),
            degree=int(degree),
            key=key_str,
            include_source=bool(include_source),
            velocity_scale=float(velocity_scale),
            name=name,
        )
        inputs: dict[str, str] = {"phrase": src.id}
        if resolved_key_id is not None:
            inputs["key"] = resolved_key_id
        params = {
            "degree": int(degree),
            "include_source": bool(include_source),
            "velocity_scale": float(velocity_scale),
        }
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.harmonize",
            inputs=inputs,
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_humanize(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        timing_beats: float = 0.02,
        vel_jitter: int = 10,
        seed: int = 42,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a humanized `phrase` with seeded micro-timing & velocity variation (`phrase.humanize`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = humanize_phrase(
            self._named_payload(src),
            timing_beats=float(timing_beats),
            vel_jitter=int(vel_jitter),
            seed=int(seed),
            name=name,
        )
        params = {"timing_beats": float(timing_beats), "vel_jitter": int(vel_jitter), "seed": int(seed)}
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.humanize",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_repeat(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        times: int = 2,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a repeated `phrase` (`phrase.repeat`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = repeat_phrase(self._named_payload(src), times=int(times), name=name)
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.repeat",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={"times": int(times)},
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_slice(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        start_bar: float = 0.0,
        end_bar: float | None = None,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a bar-sliced `phrase` (`phrase.slice`, `SPEC-034`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        src_bars = max(0.25, float(Decimal(str(src.payload.get("length_bars", 4)))))
        sb = float(start_bar)
        eb = float(min(src_bars, max(sb + 0.5, src_bars * 0.5)) if end_bar is None else end_bar)
        payload = slice_phrase(self._named_payload(src), start_bar=sb, end_bar=eb, name=name)
        params: dict[str, Any] = {"start_bar": round(sb, 4), "end_bar": round(eb, 4)}
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.slice",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_invert(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        axis_pitch: int | None = None,
        key_node_id: str | None = None,
        diatonic: bool = True,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a melodically inverted `phrase` (`phrase.invert`, `SPEC-034`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        key_str, resolved_key_id = self._resolve_key_only(graph, key_node_id=key_node_id)
        payload = invert_phrase(
            self._named_payload(src),
            axis_pitch=axis_pitch,
            key=key_str,
            diatonic=bool(diatonic),
            name=name,
        )
        inputs: dict[str, str] = {"phrase": src.id}
        if resolved_key_id is not None:
            inputs["key"] = resolved_key_id
        params: dict[str, Any] = {"diatonic": bool(diatonic)}
        if axis_pitch is not None:
            params["axis_pitch"] = int(axis_pitch)
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.invert",
            inputs=inputs,
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_retrograde(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a time-reversed retrograde `phrase` (`phrase.retrograde`, `SPEC-034`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = retrograde_phrase(self._named_payload(src), name=name)
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.retrograde",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={},
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_scale_time(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        factor: float = 0.5,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a time-scaled (augmented/diminished) `phrase` (`phrase.scale_time`, `SPEC-034`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = scale_time_phrase(self._named_payload(src), factor=float(factor), name=name)
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.scale_time",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={"factor": round(float(factor), 4)},
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_voicing(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        shape: str = "open",
        octaves: Sequence[int] | str = (0,),
        bass_oct: int = 0,
        top_oct: int = 0,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a voicing/octave-shaped `phrase` via `voicing_shape_phrase` (`SPEC-036`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = voicing_shape_phrase(
            self._named_payload(src),
            shape=shape,
            octaves=octaves,
            bass_oct=int(bass_oct),
            top_oct=int(top_oct),
            name=name,
        )
        derived = graph.derive(
            "phrase.voicing",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={
                "shape": str(shape or "keep").strip().lower(),
                "octaves": list(octaves) if isinstance(octaves, (list, tuple)) else str(octaves),
                "bass_oct": int(bass_oct),
                "top_oct": int(top_oct),
            },
            name=name,
            label=label or payload["name"],
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_arrange(
        self,
        graph: ProvenanceGraph,
        blocks: Sequence[Mapping[str, Any]] = (),
        *,
        key_node_id: str | None = None,
        length_bars: float = 8.0,
        time_sig: str = "4/4",
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a focused Piano-Roll Motif Board (`phrase.arrange`, `SPEC-035` + `SPEC-036`)."""
        key_str, resolved_key_id = self._resolve_key_only(graph, key_node_id=key_node_id)
        norm_blocks: list[dict[str, Any]] = []
        used_ids: set[str] = set()
        src_ids_ordered: list[str] = []
        sources_by_id: dict[str, dict[str, Any]] = {}
        for idx, raw in enumerate(blocks):
            bid = str(raw.get("block_id") or f"b{idx + 1}").strip() or f"b{idx + 1}"
            n_try = idx + 1
            while bid in used_ids:
                n_try += 1
                bid = f"b{n_try}"
            used_ids.add(bid)
            blk = normalize_arrange_block({**dict(raw), "block_id": bid}, fallback_id=bid)
            pid = blk["phrase_id"]
            pnode = graph.get(pid)
            if pnode.kind != "phrase":
                raise TypeError(f"`phrase.arrange` block expects `phrase` node, got `{pnode.kind}` ({pid})")
            if pid not in sources_by_id:
                sources_by_id[pid] = self._named_payload(pnode)
                src_ids_ordered.append(pid)
            for fx_m in blk.get("fx") or ():
                if fx_m.get("kind") in ("rhythm", "follow_chords"):
                    rpid = str((fx_m.get("params") or {}).get("phrase_id") or "").strip()
                    if rpid and rpid in graph and rpid not in sources_by_id:
                        rpnode = graph.get(rpid)
                        if rpnode.kind == "phrase":
                            sources_by_id[rpid] = self._named_payload(rpnode)
                            src_ids_ordered.append(rpid)
            norm_blocks.append(blk)

        disp = name or f"Motif Board {len(graph.nodes(kind='phrase')) + 1}"
        payload = arrange_phrases(
            sources_by_id,
            norm_blocks,
            key=key_str,
            length_bars=float(length_bars),
            time_sig=str(time_sig or "4/4"),
            name=disp,
        )
        inputs: dict[str, Any] = {}
        if src_ids_ordered:
            inputs["phrases"] = tuple(src_ids_ordered)
        if resolved_key_id is not None:
            inputs["key"] = resolved_key_id
        params = {
            "blocks": norm_blocks,
            "length_bars": round(float(length_bars), 4),
            "time_sig": str(time_sig or "4/4"),
        }
        return graph.derive(
            "phrase.arrange",
            inputs=inputs,
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )

    @staticmethod
    def _apply_attached_lyrics(
        graph: ProvenanceGraph,
        inputs: Mapping[str, tuple[str, ...]],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Apply optional `origin.inputs['lyrics']` (`text` node) override onto any derived `phrase.*` payload (`SPEC-039`)."""
        lyr_ids = inputs.get("lyrics")
        if lyr_ids:
            lnid = str(lyr_ids[0]).strip()
            if lnid:
                lnode = graph.get(lnid)
                if lnode.kind != "text":
                    raise TypeError(f"`lyrics` input must be a `text` node, got `{lnode.kind}` ({lnid})")
                out = dict(payload)
                out["lyrics_node_id"] = lnid
                out["lyrics_text"] = lnode.as_text()
                lang = str(lnode.payload.get("language") or "").strip()
                if lang:
                    out["language"] = lang
                return out
        return payload

    def _eval_procedural_phrase_payload(
        self,
        graph: ProvenanceGraph,
        command: str,
        inputs: Mapping[str, tuple[str, ...]],
        params: Mapping[str, Any],
        *,
        custom_name: str = "",
    ) -> dict[str, Any]:
        """Evaluate any `phrase.*` procedural derivation payload from `(command, inputs, params)`."""
        payload: dict[str, Any]
        if command == "phrase.transpose":
            src = graph.get(inputs["phrase"][0])
            payload = self._compute_phrase_transpose_payload(src, int(params.get("semitones", 0)))
        elif command == "phrase.chords":
            prog_node = graph.get(inputs["progression"][0])
            key_id = inputs["key"][0] if "key" in inputs else None
            key_str, _ = self._resolve_key_only(graph, key_node_id=key_id)
            raw_bars = params.get("bars", "auto")
            bars_eval: float | str = (
                "auto"
                if raw_bars is None or (isinstance(raw_bars, str) and raw_bars.strip().lower() in ("", "auto", "none"))
                else float(raw_bars)
            )
            payload = generate_chord_phrase(
                prog_node.as_text(),
                key=key_str,
                bars=bars_eval,
                octave=int(params.get("octave", 3)),
                voicing=str(params.get("voicing", "close")),
                velocity=int(params.get("velocity", 84)),
                gate=float(params.get("gate", 0.95)),
                name=custom_name,
            )
        elif command == "phrase.euclidean":
            k_val = int(graph.get(inputs["k"][0]).as_decimal()) if "k" in inputs else int(params.get("k", 5))
            n_val = int(graph.get(inputs["n"][0]).as_decimal()) if "n" in inputs else int(params.get("n", 8))
            rot_val = int(graph.get(inputs["rot"][0]).as_decimal()) if "rot" in inputs else int(params.get("rot", 0))
            payload = generate_euclidean_phrase(
                k_val,
                n_val,
                rotation=rot_val,
                step_beats=float(params.get("step_beats", 0.25)),
                bars=float(params.get("bars", 4.0)),
                pitch=int(params.get("pitch", 60)),
                velocity=int(params.get("velocity", 92)),
                accent_velocity=int(params.get("accent_velocity", 116)),
                accent_every=int(params.get("accent_every", 4)),
                swing=float(params.get("swing", 0.0)),
                gate=float(params.get("gate", 0.8)),
                name=custom_name,
            )
        elif command == "phrase.arpeggiate":
            src = graph.get(inputs["phrase"][0])
            payload = arpeggiate_phrase(
                self._named_payload(src, graph),
                pattern=str(params.get("pattern", "up")),
                rate_beats=float(params.get("rate_beats", 0.25)),
                octaves=int(params.get("octaves", 1)),
                gate=float(params.get("gate", 0.85)),
                seed=int(params.get("seed", 42)),
                name=custom_name,
            )
        elif command == "phrase.apply_rhythm":
            h_node = graph.get(inputs["harmony"][0])
            r_node = graph.get(inputs["rhythm"][0])
            payload = apply_rhythm_to_phrase(
                self._named_payload(h_node, graph),
                self._named_payload(r_node, graph),
                mode=str(params.get("mode", "chord")),
                octaves=int(params.get("octaves", 1)),
                gate=float(params.get("gate", 0.9)),
                seed=int(params.get("seed", 42)),
                name=custom_name,
            )
        elif command == "phrase.merge":
            srcs = [self._named_payload(graph.get(pid), graph) for pid in inputs.get("phrases", ())]
            bars_p = params.get("bars")
            payload = merge_phrases(
                srcs,
                bars=float(bars_p) if bars_p is not None else None,
                dedupe=bool(params.get("dedupe", True)),
                name=custom_name,
            )
        elif command == "phrase.concat":
            srcs = [self._named_payload(graph.get(pid), graph) for pid in inputs.get("phrases", ())]
            payload = concat_phrases(srcs, name=custom_name)
        elif command == "phrase.harmonize":
            src = graph.get(inputs["phrase"][0])
            key_id = inputs["key"][0] if "key" in inputs else None
            key_str, _ = self._resolve_key_only(graph, key_node_id=key_id)
            payload = harmonize_phrase(
                self._named_payload(src, graph),
                degree=int(params.get("degree", 3)),
                key=key_str,
                include_source=bool(params.get("include_source", False)),
                velocity_scale=float(params.get("velocity_scale", 0.88)),
                name=custom_name,
            )
        elif command == "phrase.humanize":
            src = graph.get(inputs["phrase"][0])
            payload = humanize_phrase(
                self._named_payload(src, graph),
                timing_beats=float(params.get("timing_beats", 0.02)),
                vel_jitter=int(params.get("vel_jitter", 10)),
                seed=int(params.get("seed", 42)),
                name=custom_name,
            )
        elif command == "phrase.repeat":
            src = graph.get(inputs["phrase"][0])
            payload = repeat_phrase(self._named_payload(src, graph), times=int(params.get("times", 2)), name=custom_name)
        elif command == "phrase.slice":
            src = graph.get(inputs["phrase"][0])
            eb = params.get("end_bar")
            payload = slice_phrase(
                self._named_payload(src, graph),
                start_bar=float(params.get("start_bar", 0.0)),
                end_bar=float(eb) if eb is not None else None,
                name=custom_name,
            )
        elif command == "phrase.invert":
            src = graph.get(inputs["phrase"][0])
            key_id = inputs["key"][0] if "key" in inputs else None
            key_str, _ = self._resolve_key_only(graph, key_node_id=key_id)
            ap = params.get("axis_pitch")
            payload = invert_phrase(
                self._named_payload(src, graph),
                axis_pitch=int(ap) if ap is not None else None,
                key=key_str,
                diatonic=bool(params.get("diatonic", True)),
                name=custom_name,
            )
        elif command == "phrase.retrograde":
            src = graph.get(inputs["phrase"][0])
            payload = retrograde_phrase(self._named_payload(src, graph), name=custom_name)
        elif command == "phrase.scale_time":
            src = graph.get(inputs["phrase"][0])
            payload = scale_time_phrase(
                self._named_payload(src, graph),
                factor=float(params.get("factor", 0.5)),
                name=custom_name,
            )
        elif command == "phrase.voicing":
            src = graph.get(inputs["phrase"][0])
            payload = voicing_shape_phrase(
                self._named_payload(src, graph),
                shape=str(params.get("shape", "keep")),
                octaves=params.get("octaves", [0]),
                bass_oct=int(params.get("bass_oct", 0) or 0),
                top_oct=int(params.get("top_oct", 0) or 0),
                name=custom_name,
            )
        elif command == "phrase.arrange":
            key_id = inputs["key"][0] if "key" in inputs else None
            key_str, _ = self._resolve_key_only(graph, key_node_id=key_id)
            blocks = list(params.get("blocks") or ())
            sources_by_id: dict[str, dict[str, Any]] = {}
            for raw in blocks:
                pid = str(raw.get("phrase_id") or "")
                if pid and pid in graph and pid not in sources_by_id:
                    sources_by_id[pid] = self._named_payload(graph.get(pid), graph)
                for fx_m in raw.get("fx") or ():
                    if isinstance(fx_m, Mapping) and fx_m.get("kind") in ("rhythm", "follow_chords"):
                        rpid = str((fx_m.get("params") or {}).get("phrase_id") or "").strip()
                        if rpid and rpid in graph and rpid not in sources_by_id:
                            sources_by_id[rpid] = self._named_payload(graph.get(rpid), graph)
            lb = params.get("length_bars")
            payload = arrange_phrases(
                sources_by_id,
                blocks,
                key=key_str,
                length_bars=float(lb) if lb is not None else 8.0,
                time_sig=str(params.get("time_sig") or "4/4"),
                name=custom_name or "Motif Board",
            )
        else:
            raise ValueError(f"Unsupported procedural phrase command `{command}`")
        return self._apply_attached_lyrics(graph, inputs, payload)

    def update_procedural_phrase(
        self,
        graph: ProvenanceGraph,
        node_id: str,
        *,
        params: Mapping[str, Any] | None = None,
        inputs: Mapping[str, str | Sequence[str]] | None = None,
    ) -> tuple[Node, tuple[str, ...]]:
        """Edit a derived `phrase.*` node's params/inputs in place and cascade fast CPU downstream phrases (`SPEC-034`)."""
        node = graph.get(node_id)
        if node.kind != "phrase" or not isinstance(node.origin, Derivation) or not node.origin.command.startswith("phrase."):
            raise ValueError(f"Node `{node_id}` is not a derived `phrase.*` node")
        orig = node.origin
        eff_params = dict(orig.params)
        if params:
            for k, v in params.items():
                if v is None:
                    eff_params.pop(k, None)
                else:
                    eff_params[k] = v
        eff_inputs: dict[str, tuple[str, ...]] = {k: tuple(v) for k, v in orig.inputs.items()}
        inputs_changed = inputs is not None
        if inputs:
            for k, v in inputs.items():
                if v is None:
                    eff_inputs.pop(k, None)
                elif isinstance(v, str):
                    if v.strip():
                        eff_inputs[k] = (v.strip(),)
                    else:
                        eff_inputs.pop(k, None)
                else:
                    seq = tuple(str(x).strip() for x in v if str(x).strip())
                    if seq:
                        eff_inputs[k] = seq
                    else:
                        eff_inputs.pop(k, None)
        if orig.command == "phrase.chords" and "progression" in eff_params:
            prog_txt = str(eff_params.pop("progression") or "").strip()
            if prog_txt:
                cur_prog_id = eff_inputs.get("progression", ("",))[0]
                if cur_prog_id and cur_prog_id in graph and graph.get(cur_prog_id).is_editable:
                    ds_prog = graph.downstream(cur_prog_id, recursive=False)
                    if set(ds_prog) <= {node_id}:
                        graph.update_node(cur_prog_id, {"value": prog_txt, "language": "", "role": "chords"}, label=f"Chords ({prog_txt[:28]})")
                    else:
                        new_p = graph.create_node("text", {"value": prog_txt, "language": "", "role": "chords"}, name="", label=f"Chords ({prog_txt[:28]})")
                        eff_inputs["progression"] = (new_p.id,)
                        inputs_changed = True
                else:
                    new_p = graph.create_node("text", {"value": prog_txt, "language": "", "role": "chords"}, name="", label=f"Chords ({prog_txt[:28]})")
                    eff_inputs["progression"] = (new_p.id,)
                    inputs_changed = True
        if orig.command == "phrase.euclidean":
            for ek, u_lbl in (("k", "hits"), ("n", "steps"), ("rot", "rot")):
                if ek in eff_params:
                    ev = int(eff_params.pop(ek))
                    cur_eid = eff_inputs.get(ek, ("",))[0]
                    if cur_eid and cur_eid in graph and graph.get(cur_eid).is_editable and set(graph.downstream(cur_eid, recursive=False)) <= {node_id}:
                        graph.update_node(cur_eid, {"value": Decimal(str(ev)), "unit": u_lbl}, label=f"{ek}={ev}")
                    else:
                        new_en = graph.create_node("decimal", {"value": Decimal(str(ev)), "unit": u_lbl}, name="", label=f"{ek}={ev}")
                        eff_inputs[ek] = (new_en.id,)
                        inputs_changed = True
        if orig.command == "phrase.arrange" and params and "blocks" in params:
            # Automatically keep `inputs["phrases"]` synced to all block & rhythm-FX source phrases (enforces cycle safety!)
            uniq_pids: list[str] = []
            for raw_b in eff_params.get("blocks") or ():
                pid = str(raw_b.get("phrase_id") or "").strip()
                if pid and pid not in uniq_pids:
                    uniq_pids.append(pid)
                for fx_m in raw_b.get("fx") or ():
                    if isinstance(fx_m, Mapping) and fx_m.get("kind") in ("rhythm", "follow_chords"):
                        rpid = str((fx_m.get("params") or {}).get("phrase_id") or "").strip()
                        if rpid and rpid not in uniq_pids:
                            uniq_pids.append(rpid)
            if uniq_pids:
                eff_inputs["phrases"] = tuple(uniq_pids)
            else:
                eff_inputs.pop("phrases", None)
            inputs_changed = True

        new_payload = self._eval_procedural_phrase_payload(
            graph, orig.command, eff_inputs, eff_params, custom_name=str(node.name or node.payload.get("name", ""))
        )
        new_lbl = None if orig.command == "phrase.arrange" else (str(new_payload.get("name") or "") or None)
        updated = graph.update_derivation_in_place(
            node_id,
            new_payload,
            new_params=eff_params,
            new_inputs=eff_inputs if inputs_changed else None,
            new_label=new_lbl,
            record_undo=True,
        )

        cascaded = self.cascade_stale_procedural_phrases(graph, node_id)
        return graph.get(updated.id), cascaded

    def cascade_stale_procedural_phrases(
        self,
        graph: ProvenanceGraph,
        root_id: str,
    ) -> tuple[str, ...]:
        """Instant (< 2 ms) CPU recompute for stale downstream `phrase.*` nodes after an upstream edit (`SPEC-034`/`SPEC-039`)."""
        cascaded: list[str] = []
        ds_phrases = [
            did
            for did in graph.downstream(root_id, recursive=True)
            if did in graph
            and graph.is_stale(did)
            and graph.get(did).kind == "phrase"
            and isinstance(graph.get(did).origin, Derivation)
            and graph.get(did).origin.command.startswith("phrase.")
        ]
        for did in graph.topological_order(ds_phrases):
            dn = graph.get(did)
            if not isinstance(dn.origin, Derivation):
                continue
            dp = self._eval_procedural_phrase_payload(
                graph,
                dn.origin.command,
                dn.origin.inputs,
                dn.origin.params,
                custom_name=str(dn.name or dn.payload.get("name", "")),
            )
            graph.recompute_stale(did, dp, record_undo=False)
            cascaded.append(did)
        return tuple(cascaded)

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
        if cap_nid:
            cap_node = graph.get(str(cap_nid))
            if cap_node.kind != "text":
                raise TypeError(f"caption_node_id must point to a `text` node, got `{cap_node.kind}`")
            return cap_node.as_text()
        return str(voice.payload.get("caption", ""))

    def _resolve_timbre_ref_path(self, graph: ProvenanceGraph, voice: Node) -> Path | None:
        ref_nid = voice.payload.get("timbre_ref_node_id")
        if ref_nid:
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
        inputs: dict[str, str] = {"phrase": phrase.id, "voice": voice.id, **ctx_inputs}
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
        if cached is not None:
            sha = cached.payload["audio_sha256"]
            if self.blob_store.has(sha):
                return RenderExecution(
                    node=cached,
                    audio_path=self.blob_store.path_for(sha),
                    cache_hit=True,
                    warnings=(),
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

        req = RenderRequest(
            phrase_notes=tuple(phrase.payload["notes"]),
            length_bars=float(Decimal(phrase.payload["length_bars"])),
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
            params=merged_params,
            reference_audio_path=ref_path,
            prefix_audio_path=prefix_path,
            beats_per_bar=beats_per_bar(phrase.payload.get("time_sig", "4/4")),
        )
        res = engine.render(req)
        sha, audio_path = self.blob_store.put_audio(res.audio, res.sample_rate)

        lead_s = max(0.0, float(res.lead_in_sec))
        tail_s = max(0.0, float(res.tail_sec))
        core_s = max(0.0, round(float(res.duration_sec) - lead_s - tail_s, 4))
        realization_payload = {
            "audio_sha256": sha,
            "sample_rate": res.sample_rate,
            "duration_sec": Decimal(str(res.duration_sec)),
            "lead_in_sec": Decimal(str(round(lead_s, 4))),
            "core_duration_sec": Decimal(str(core_s)),
            "tail_sec": Decimal(str(round(tail_s, 4))),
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
        for ln in tr.payload.get("lanes") or ():
            lid = str(ln.get("lane_id") or "")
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
            if clid in lane_ms:
                l_mut, l_sol = lane_ms[clid]
                if l_mut or (any_lane_solo and not l_sol):
                    continue
            src_id = str(clip.get("source_node_id") or clip.get("realization_id"))
            src = graph.get(src_id)
            abs_beat = beat_offset + float(Decimal(clip["start_beat"]))
            eff_gain = gain_offset_db + float(Decimal(clip.get("gain_db", "0")))
            clip_ch = channel_override or str(clip.get("channel") or "").strip()

            if src.kind == "track":
                sub_clips, sub_autos = self.flatten_track(
                    graph,
                    src.id,
                    beat_offset=abs_beat,
                    gain_offset_db=eff_gain,
                    channel_override=clip_ch,
                    visiting=seen,
                    lane_overrides=lane_overrides,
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
            else:
                raise TypeError(
                    f"Track clip `{clip.get('clip_id')}` references `{src_id}` of kind `{src.kind}`, "
                    "expected `realization` or nested `track`."
                )

        own_autos: list[dict[str, Any]] = []
        for auto in tr.payload.get("automations") or ():
            c_node = graph.get(str(auto["curve_node_id"]))
            if c_node.kind != "curve":
                raise TypeError(f"Automation `{auto['auto_id']}` references `{c_node.id}` of kind `{c_node.kind}`, expected `curve`")
            ch_key = self._norm_ch_key(channel_override or str(auto.get("channel") or "master"))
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

    def _sum_clip_events(
        self,
        graph: ProvenanceGraph,
        events: Sequence[Mapping[str, Any]],
        *,
        bpm: float,
        sample_rate: int,
    ) -> tuple[np.ndarray, float, float]:
        """Sum a list of flat clip events into a single aligned `(stereo_f32, lead_in_sec, tail_sec)` buffer."""
        sec_per_beat = 60.0 / max(1.0, float(bpm))
        prepared: list[tuple[float, float, float, np.ndarray]] = []
        for ev in events:
            r_node = graph.get(str(ev["realization_id"]))
            sha = str(r_node.payload.get("audio_sha256", ""))
            if not sha or not self.blob_store.has(sha):
                continue
            audio, _ = self.blob_store.get_audio(sha, target_sr=sample_rate)
            clip_lead_in = float(Decimal(r_node.payload.get("lead_in_sec", "0")))
            clip_tail = float(Decimal(r_node.payload.get("tail_sec", "0")))
            trim_start_s = float(ev.get("trim_start_sec", 0.0))
            trim_start = int(round(trim_start_s * sample_rate))
            trim_end = int(round(float(ev["trim_end_sec"]) * sample_rate)) if ev.get("trim_end_sec") is not None else len(audio)
            seg = audio[max(0, trim_start) : min(len(audio), max(trim_start, trim_end))].astype(np.float64, copy=True)
            if len(seg) == 0:
                continue
            gain_db = float(ev.get("gain_db", 0.0))
            if abs(gain_db) > 1e-6:
                seg *= 10.0 ** (gain_db / 20.0)
            # Smooth half-cosine clip fades prevent section-boundary clicks and let release tails dissolve cleanly
            if ev.get("fade_in_sec") is not None:
                fade_in_s = float(ev["fade_in_sec"])
            else:
                fade_in_s = 0.015
            if ev.get("fade_out_sec") is not None:
                fade_out_s = float(ev["fade_out_sec"])
            elif clip_tail > 0.05 and ev.get("trim_end_sec") is None:
                fade_out_s = min(0.25, clip_tail * 0.45)
            elif ev.get("trim_end_sec") is not None:
                fade_out_s = 0.060
            else:
                fade_out_s = 0.025

            fade_in_n = min(int(round(fade_in_s * sample_rate)), len(seg) // 2)
            fade_out_n = min(int(round(fade_out_s * sample_rate)), len(seg) // 2)
            if fade_in_n > 1:
                t_in = np.linspace(0.0, np.pi, fade_in_n, dtype=np.float64)
                seg[:fade_in_n] *= (0.5 * (1.0 - np.cos(t_in)))[:, None]
            if fade_out_n > 1:
                t_out = np.linspace(0.0, np.pi, fade_out_n, dtype=np.float64)
                seg[-fade_out_n:] *= (0.5 * (1.0 + np.cos(t_out)))[:, None]

            eff_lead_in = max(0.0, clip_lead_in - trim_start_s)
            downbeat_sec = float(ev["start_beat"]) * sec_per_beat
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
        max_audio_end = max(p[2] for p in prepared)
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

        routed_buffers: dict[str, tuple[np.ndarray, float, float]] = {}
        for ch_key, evs in by_ch.items():
            routed_buffers[ch_key] = self._sum_clip_events(graph, evs, bpm=bpm, sample_rate=sample_rate)

        # Group automation curves by `(channel_key, param)`
        auto_by_target: dict[tuple[str, str], list[tuple[float, float, list[dict[str, Any]]]]] = {}
        for a in auto_events:
            auto_by_target.setdefault((a["channel"], a["param"]), []).append(
                (a["start_beat"], a["duration_beats"], a["points"])
            )

        if mixer_id is None:
            # Flat sum without a Mixer (still honors per-channel gain/pan automation!)
            items: list[tuple[np.ndarray, float, float]] = []
            for ch_key, (buf, lead, tail) in routed_buffers.items():
                gain_segs = auto_by_target.get((ch_key, "gain_db"), [])
                pan_segs = auto_by_target.get((ch_key, "pan"), [])
                g = (
                    evaluate_automation_samples(gain_segs, num_samples=len(buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=0.0)
                    if gain_segs
                    else 0.0
                )
                pn = (
                    evaluate_automation_samples(pan_segs, num_samples=len(buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=0.0)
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
            trim_start = int(round(trim_start_s * sample_rate))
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

            fade_n = min(int(round(0.005 * sample_rate)), len(seg) // 4)
            if fade_n > 1:
                ramp = np.linspace(0.0, 1.0, fade_n, dtype=np.float64)[:, None]
                seg[:fade_n] *= ramp
                seg[-fade_n:] *= ramp[::-1]

            # Align clip's musical downbeat (at `clip_lead_in - trim_start_s`) to `start_beat * sec_per_beat`
            eff_lead_in = max(0.0, clip_lead_in - trim_start_s)
            downbeat_sec = float(Decimal(clip["start_beat"])) * sec_per_beat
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
    ) -> dict[str, np.ndarray]:
        out: dict[str, np.ndarray] = {}
        for mod in modules:
            if not mod.get("enabled", True):
                continue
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
                )
                proc_buf, added_tail = process_fx_chain(
                    raw_buf, sample_rate, modules, extend_tail=True, sidechain_buffers=sc_bufs
                )
                tail = round(tail + added_tail, 4)

                base_gain = self._resolve_decimal_param(graph, p, "gain_node_id", "gain_db", 0.0)
                base_pan = self._resolve_decimal_param(graph, p, "pan_node_id", "pan", 0.0)
                g_segs = autos.get((ch_key, "gain_db"), [])
                p_segs = autos.get((ch_key, "pan"), [])
                gain_param: float | np.ndarray = (
                    evaluate_automation_samples(g_segs, num_samples=len(proc_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=base_gain)
                    if g_segs
                    else base_gain
                )
                pan_param: float | np.ndarray = (
                    evaluate_automation_samples(p_segs, num_samples=len(proc_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=base_pan)
                    if p_segs
                    else base_pan
                )
                out_buf = apply_gain_and_pan(proc_buf, gain_param, pan_param)

                # Dispatch dynamic channel-targeted Sends!
                sends = p.get("sends")
                if isinstance(sends, list):
                    for s in sends:
                        tgt = str(s["target_channel_id"])
                        lvl = self._resolve_decimal_param(graph, s, "level_node_id", "level", 0.0)
                        if lvl > 1e-4:
                            src_sig = proc_buf if s.get("pre_fader") else out_buf
                            send_inbox.setdefault(tgt, []).append(((src_sig.astype(np.float64) * lvl).astype(np.float32), lead, tail))

                return out_buf, lead, tail

            if node.kind == "mix_board":
                p = node.payload
                board_key = "master" if is_root_board else self._norm_ch_key(str(p.get("name", "")))
                child_ids = list(p.get("channel_ids") or ())
                child_nodes = [graph.get(cid) for cid in child_ids]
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

                for cn in ordered_children:
                    muted = bool(cn.payload.get("mute", False)) or (any_solo and not bool(cn.payload.get("solo", False)))
                    if muted and cn.id not in send_targets:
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
                )
                proc_buf, added_tail = process_fx_chain(
                    raw_buf, sample_rate, modules, extend_tail=True, sidechain_buffers=sc_bufs
                )
                tail = round(tail + added_tail, 4)
                base_gain = self._resolve_decimal_param(graph, p, "gain_node_id", "gain_db", 0.0)
                base_pan = self._resolve_decimal_param(graph, p, "pan_node_id", "pan", 0.0)
                g_segs = autos.get((board_key, "gain_db"), [])
                p_segs = autos.get((board_key, "pan"), [])
                gain_param = (
                    evaluate_automation_samples(g_segs, num_samples=len(proc_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=base_gain)
                    if g_segs
                    else base_gain
                )
                pan_param = (
                    evaluate_automation_samples(p_segs, num_samples=len(proc_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=lead, default_value=base_pan)
                    if p_segs
                    else base_pan
                )
                out_buf = apply_gain_and_pan(proc_buf, gain_param, pan_param)

                sends = p.get("sends")
                if isinstance(sends, list):
                    for s in sends:
                        tgt = str(s["target_channel_id"])
                        lvl = self._resolve_decimal_param(graph, s, "level_node_id", "level", 0.0)
                        if lvl > 1e-4:
                            src_sig = proc_buf if s.get("pre_fader") else out_buf
                            send_inbox.setdefault(tgt, []).append(((src_sig.astype(np.float64) * lvl).astype(np.float32), lead, tail))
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

            req = RenderRequest(
                phrase_notes=tuple(phrase.payload["notes"]),
                length_bars=float(Decimal(phrase.payload["length_bars"])),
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
                params=render_params,
                reference_audio_path=ref_path,
                prefix_audio_path=prefix_path,
                beats_per_bar=beats_per_bar(phrase.payload.get("time_sig", "4/4")),
            )
            res = engine.render(req)
            sha, _ = self.blob_store.put_audio(res.audio, res.sample_rate)
            lead_s = max(0.0, float(res.lead_in_sec))
            tail_s = max(0.0, float(res.tail_sec))
            core_s = max(0.0, round(float(res.duration_sec) - lead_s - tail_s, 4))
            payload = {
                "audio_sha256": sha,
                "sample_rate": res.sample_rate,
                "duration_sec": Decimal(str(res.duration_sec)),
                "lead_in_sec": Decimal(str(round(lead_s, 4))),
                "core_duration_sec": Decimal(str(core_s)),
                "tail_sec": Decimal(str(round(tail_s, 4))),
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

    @staticmethod
    def compute_in_use_ids(graph: ProvenanceGraph) -> set[str]:
        """Return node IDs actively used by `#project.master`, active tracks, or `project.*` tags."""
        roots: list[str] = []
        for tag, nid in graph.list_tags().items():
            if tag.startswith("project."):
                roots.append(nid)
        for n in graph.nodes(kind="track"):
            if n.metadata.get("active") is True:
                roots.append(n.id)
        # Also include any derived bounce whose upstream track is explicitly active
        in_use: set[str] = set()
        for r in roots:
            if r not in graph:
                continue
            in_use.add(r)
            in_use.update(graph.upstream(r, recursive=True, include_structural=True))
        # Mark tracks wired into any channel of #project.master (already covered by upstream!)
        # and mark any `track.bounce` / `arrangement.render` of an active track as in-use too
        for n in graph.nodes(kind="realization"):
            if isinstance(n.origin, Derivation) and n.origin.command in ("track.bounce", "arrangement.render"):
                tr_ids = n.origin.inputs.get("track", ())
                if any(tid in in_use for tid in tr_ids):
                    in_use.add(n.id)
                    in_use.update(graph.upstream(n.id, recursive=True, include_structural=True))
        return in_use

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

            req = RenderRequest(
                phrase_notes=tuple(phrase.payload["notes"]),
                length_bars=float(Decimal(phrase.payload["length_bars"])),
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
                params=render_params,
                reference_audio_path=ref_path,
                prefix_audio_path=prefix_path,
                beats_per_bar=beats_per_bar(phrase.payload.get("time_sig", "4/4")),
            )

            def _work_render() -> tuple[dict[str, Any], tuple[str, ...]]:
                res = engine.render(req)
                sha, _ = self.blob_store.put_audio(res.audio, res.sample_rate)
                lead_s = max(0.0, float(res.lead_in_sec))
                tail_s = max(0.0, float(res.tail_sec))
                core_s = max(0.0, round(float(res.duration_sec) - lead_s - tail_s, 4))
                payload = {
                    "audio_sha256": sha,
                    "sample_rate": res.sample_rate,
                    "duration_sec": Decimal(str(res.duration_sec)),
                    "lead_in_sec": Decimal(str(round(lead_s, 4))),
                    "core_duration_sec": Decimal(str(core_s)),
                    "tail_sec": Decimal(str(round(tail_s, 4))),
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
