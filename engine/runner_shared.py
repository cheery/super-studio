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
    compute_track_bar_grid,
    track_total_beats_from_grid,
    voicing_shape_phrase,
)

from .finnish import AlignmentReport, align_lyrics_to_notes, detect_key
from .mixer_dsp import apply_gain_and_pan, collect_fx_knob_curves, evaluate_automation_samples, extract_trimmed_faded_clip_segment, process_fx_chain, render_send_feed, resolve_send_auto_segments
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


__all__ = [
    "AlignmentReport",
    "Any",
    "AudioBlobStore",
    "AudioEngine",
    "Callable",
    "Decimal",
    "Derivation",
    "EmptyLyricsError",
    "GuideSynthEngine",
    "Mapping",
    "Node",
    "Path",
    "PreparedAsyncJob",
    "ProvenanceGraph",
    "RecomputeReport",
    "RenderExecution",
    "RenderRequest",
    "ScoreToTrackResult",
    "Sequence",
    "VoiceDesignSpec",
    "align_lyrics_to_notes",
    "apply_gain_and_pan",
    "apply_rhythm_to_phrase",
    "arpeggiate_phrase",
    "arrange_phrases",
    "beats_per_bar",
    "collect_fx_knob_curves",
    "concat_phrases",
    "dataclass",
    "detect_key",
    "evaluate_arrange_block",
    "evaluate_automation_samples",
    "extract_trimmed_faded_clip_segment",
    "generate_chord_phrase",
    "generate_euclidean_phrase",
    "harmonize_phrase",
    "humanize_phrase",
    "invert_phrase",
    "merge_phrases",
    "normalize_arrange_block",
    "np",
    "process_fx_chain",
    "render_send_feed",
    "resolve_send_auto_segments",
    "repeat_phrase",
    "retrograde_phrase",
    "scale_time_phrase",
    "slice_phrase",
    "synthesize_voice_sample",
    "compute_track_bar_grid",
    "track_total_beats_from_grid",
    "voicing_shape_phrase",
]
