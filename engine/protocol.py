"""Pluggable `AudioEngine` protocol and instant offline `GuideSynthEngine` (`engine/protocol.py`)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

import numpy as np

from .guide_synth import GuideNote, render_notes_to_guide


@dataclass(frozen=True)
class RenderRequest:
    """Engine-agnostic synthesis request derived from canonical DAG nodes."""

    phrase_notes: tuple[dict[str, Any], ...]
    length_bars: float
    bpm: float
    key: str
    voice_name: str
    voice_role: str  # "vocal" | "instrument"
    caption: str
    model_ref: str = ""
    lyrics_text: str = ""
    language: str = "fi"
    section_name: str = ""
    seed: int = 42
    sample_rate: int = 48000
    params: dict[str, Any] = field(default_factory=dict)
    reference_audio_path: Path | None = None
    prefix_audio_path: Path | None = None
    beats_per_bar: float = 4.0


@dataclass(frozen=True)
class RenderResult:
    """Normalized output returned by any `AudioEngine` implementation."""

    audio: np.ndarray  # stereo float32 (N, 2)
    sample_rate: int
    duration_sec: float
    engine_id: str
    model_ref: str
    lead_in_sec: float = 0.0
    tail_sec: float = 0.0
    resolved_params: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()


class AudioEngine(Protocol):
    """Protocol implemented by every Super Studio synthesis backend (GuideSynth, ACE-Step, SVS 2.0, Stem Synth)."""

    engine_id: str

    def render(self, request: RenderRequest) -> RenderResult:
        ...


def phrase_notes_to_guide_notes(
    notes: Sequence[Mapping[str, Any]],
    *,
    bpm: float,
    length_bars: float,
    beats_per_bar: float = 4.0,
) -> tuple[list[GuideNote], float]:
    """Convert beat-domain `Phrase` notes into time-domain `GuideNote`s and total duration in seconds."""
    sec_per_beat = 60.0 / max(1.0, float(bpm))
    guide_notes: list[GuideNote] = []
    max_end = float(length_bars) * float(beats_per_bar) * sec_per_beat
    for n in notes:
        start_s = float(n["start_beat"]) * sec_per_beat
        dur_s = float(n["dur_beats"]) * sec_per_beat
        end_s = start_s + max(0.02, dur_s)
        vel = max(0.05, min(1.0, float(n.get("velocity", 96)) / 127.0))
        shells = tuple(dict(s) for s in (n.get("shells") or ()))
        guide_notes.append(GuideNote(start_sec=start_s, end_sec=end_s, pitch=int(n["pitch"]), velocity=vel, shells=shells))
        if end_s > max_end:
            max_end = end_s
    return guide_notes, max(0.25, max_end)


class GuideSynthEngine:
    """Instant (< 50 ms) offline neutral-guide synthesizer implementing `AudioEngine`.

    Used for instant composition previews, offline unit tests, and zero-GPU dry playback.
    """

    engine_id = "guide_synth"

    def render(self, request: RenderRequest) -> RenderResult:
        guide_notes, core_dur = phrase_notes_to_guide_notes(
            request.phrase_notes,
            bpm=request.bpm,
            length_bars=request.length_bars,
            beats_per_bar=request.beats_per_bar,
        )
        tail_sec = max(0.0, float((request.params or {}).get("tail_sec", 0.0)))
        total_dur = core_dur + tail_sec
        sec_per_beat = 60.0 / max(1.0, float(request.bpm))
        t_obj = None
        if (request.params or {}).get("tuning"):
            try:
                from core.tuning import tuning_from_spec
                t_obj = tuning_from_spec((request.params or {}).get("tuning"))
            except Exception:
                t_obj = None
        audio = render_notes_to_guide(
            guide_notes, total_dur, sample_rate=request.sample_rate, sec_per_beat=sec_per_beat, tuning=t_obj
        )
        actual_dur = float(len(audio)) / float(request.sample_rate)
        actual_tail = round(max(0.0, actual_dur - core_dur), 4)
        return RenderResult(
            audio=audio,
            sample_rate=request.sample_rate,
            duration_sec=round(actual_dur, 4),
            engine_id=self.engine_id,
            model_ref="neutral_4harmonic_guide",
            tail_sec=actual_tail,
            resolved_params={"notes_count": len(guide_notes), "bpm": request.bpm, "key": request.key, "tail_sec": actual_tail},
            metrics={"notes_count": len(guide_notes)},
            warnings=(),
        )
