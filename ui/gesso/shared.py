"""Command-Oriented Canvas-First DAG Studio UI (`SPEC-014` + `SPEC-015`).

Native Gesso Protocol v3 + Gestate Zero-GIL Audio Studio (`python3 -m ui --gesso`):
  - **Canvas-First Home (`view_mode == "canvas"`)**: The live interactive `drape-core` DAG canvas
    IS the studio home (no separate `"5 · Provenance Graph"` tab). Left-click selects any node,
    double-clicking a Phrase (or clicking `Open Editor`) opens the Focused Editor sheet, and
    right-clicking any card opens the universal `NodeContextMenu`.
  - **Focused Editor + Live Provenance Breadcrumb Bar (`view_mode == "editor"`)**:
    GPU Piano Roll (`C2..E6`, fractional smooth wheel scroll, explicit `−`/`+` zoom buttons,
    click/drag/resize/right-click delete, instant Gestate `AuditionSynthSlot`), Finnish Lyrics
    `TextArea` + live syllable/IPA guard, `⚡ Guide` / `✦ Render`, and a pinned clickable +
    right-clickable Provenance Breadcrumb Bar (`← Canvas · Upstream […] → [Active] → Downstream […]`).
  - **Universal Right-Click `NodeContextMenu`**: Right-click ANY node surface (`#bpm`, `#key`,
    Phrase/Voice/Lyrics/Take headers, Breadcrumb chips, Canvas cards) for provenance status +
    kind-aware commands (`× 0.5 / × 2 / + 10 Derive & Replace`, `Transpose ±12 & Replace`,
    `Thaw Editable Copy`, `Recompute`, `Detach`, `Focus in Canvas`, `Delete`).
  - **Command Bus & Live Command Bar + Transcript Drawer**: Every UI gesture executes a parseable
    1-line command through `ui/commands.py` (`CommandBus`) producing replayable `.ss` transcripts.

100% display-free testable via `gesso.HeadlessSession(studio.notebook, 1280, 720, software=True)`.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import queue
import random
import re
import sys
import threading
import time
from typing import Any, Mapping, Sequence

import numpy as np

from core import (
    EngravedStaff,
    ExternalSyncDiff,
    NOTE_SHELL_SPECS,
    Node,
    TIME_SIG_PRESETS,
    VALID_CLEFS,
    VALID_NOTE_SHELL_TYPES,
    beat_subdivision,
    beats_per_bar,
    compute_clip_repeat_counts,
    compute_key_change_regions,
    compute_phrase_mask_spans,
    compute_track_bar_grid,
    engrave_phrase_to_measures,
    find_note_shell,
    note_shell_badges,
    phrase_mask_is_allowed,
    phrase_mask_max_dur,
    phrase_mask_nearest_pitch,
    resolve_key_at_bar,
    resolve_key_info_at_bar,
    slide_pitch_offset_st,
    steps_per_bar,
    track_total_beats_from_grid,
)
from core.procedural import (
    SCALE_INTERVALS,
    chord_presets_for_key,
    count_progression_bars,
    format_progression_preview,
    parse_key_signature,
)
from core.rhythm_grid import (
    cell_at_beat,
    is_default_grid,
    list_ruler_badges,
    normalize_rhythm_grid,
    resolve_grid_cells,
    resolve_grid_lines,
    snap_beat_to_grid,
)
from engine.audio_io import ensure_stereo_f32, read_audio_file, read_audio_peaks
from engine.finnish import align_lyrics_to_notes, analyze_finnish_prosody, syllabify_text, text_to_ipa
from engine.gesture_schema import GESTURE_STYLES
from engine.guide_synth import render_notes_to_guide
from engine.live_audio import LiveAudioEngine
from engine.recorder import StudioSessionRecorder
from core.tempo_map import TempoMap
from engine.mixer_dsp import FX_ROLE_PRESETS, apply_gain_and_pan, collect_fx_knob_curves, evaluate_automation_samples, process_fx_chain, render_send_feed, resolve_send_auto_segments, send_auto_cache_sig
from engine.protocol import AudioEngine, RenderRequest, phrase_notes_to_guide_notes
from engine.stem_engine import DEFAULT_STEM_MODEL_REF
from engine.stem_planner import STEM_INSTRUMENTS, resolve_stem_instrument
from engine.voice_designer import VOICE_DESIGNER_PRESETS, list_voice_library
from engine.wasm_cartridge import WasmCartridge, discover_cartridges
from engine.wasm_fx import WasmFxCartridge, discover_fx_cartridges
from ..commands import AUTOMATION_PRESETS, CommandBus, CommandResult, FX_MODULE_DEFAULTS, forced_role_for_engine, format_command
from ..notation_draw import (
    StaffRenderOutput,
    compute_staff_header_width,
    draw_engraved_staff,
    recommended_staff_height,
)
from ..phrase_lab_draw import (
    LAB_MAX_PITCH,
    LAB_MIN_PITCH,
    LAB_TRIM_EDGE_PX,
    LAB_VISIBLE_PITCH_ROWS,
    MotifBlockHit,
    MotifBoardRenderResult,
    draw_motif_board,
)
from ..server import StudioApp


def _import_gesso() -> Any:
    """Import `gesso` from installed packages, `SUPER_STUDIO_GESSO_DIR`, or sibling `~/gesso/python`."""
    try:
        import gesso  # type: ignore[import-not-found]

        return gesso
    except ImportError:
        pass

    candidates: list[Path] = []
    env_dir = os.environ.get("SUPER_STUDIO_GESSO_DIR")
    if env_dir:
        p = Path(env_dir).expanduser()
        candidates.extend([p / "python", p])
    repo_root = Path(__file__).resolve().parents[2]
    candidates.extend([
        repo_root.parent / "gesso" / "python",
        Path.home() / "gesso" / "python",
    ])
    for cand in candidates:
        if (cand / "gesso" / "__init__.py").is_file():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            import gesso  # type: ignore[import-not-found]

            return gesso
    raise ImportError(
        "Could not import `gesso`. Install `~/gesso/python` (`pip install -e ~/gesso/python`) "
        "or set `SUPER_STUDIO_GESSO_DIR`."
    )


NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
GM_DRUM_MAP: dict[int, str] = {
    35: "Kick2", 36: "Kick", 37: "Rim", 38: "Snare", 39: "Clap", 40: "Snr2",
    41: "LoTom", 42: "ClHat", 43: "FlTom", 44: "PdHat", 45: "MidTm", 46: "OpHat",
    47: "HiMid", 48: "HiTom", 49: "Crash", 50: "TomHi", 51: "Ride", 53: "Bell",
}
_STEP_DRUM_ALIASES = {
    "Closed Hat": "ClHat",
    "Open Hat": "OpHat",
    "Mid Tom": "Tom",
    "Tambourine": "Tamb",
    "Tambourine Hit": "TmbHit",
    "Tambourine Shake": "TmbShk",
    "Tambourine Rim": "TmbRim",
    "Cabasa Shaker": "Cabasa",
    "Maracas Forward": "MarFwd",
    "Maracas Back": "MarBck",
    "Sleigh Bells Soft": "SlSoft",
    "Sleigh Bells Shake": "SlShk",
    "Sleigh Bells Accent": "SlAcc",
    "Half-Mute": "HfMute",
    "Muted Triangle": "MutTri",
    "Open Triangle": "OpnTri",
    "Bright Apex": "BrApex",
    "B20 Crash": "Crash",
    "Bronze Ride": "Ride",
    "Dark China": "China",
    "Heavy Crash": "HvCrsh",
}

BLACK_PCS = {1, 3, 6, 8, 10}
MAJOR_INTERVALS = {0, 2, 4, 5, 7, 9, 11}
MINOR_INTERVALS = {0, 2, 3, 5, 7, 8, 10}

MIN_PITCH = 0  # C-1 (full 0..127 MIDI range)
MAX_PITCH = 127  # G9
DEFAULT_VIEW_TOP_PITCH = 76  # E5
VISIBLE_PITCH_ROWS = 24
KEY_RAIL_W = 52.0
PR_HEADER_H = 28.0
PR_RULER_H = 18.0
PR_HSCROLL_H = 12.0
PR_VSCROLL_W = 14.0
PR_WHEEL_THRESHOLD = 0.65
PR_ZOOM_MIN = 24.0
PR_ZOOM_MAX = 120.0
OUTLINER_W = 192.0
TR_LANE_W = 136.0
TR_HEADER_H = 28.0
TR_RULER_H = 18.0
TR_HSCROLL_H = 12.0
TR_VSCROLL_W = 10.0
TR_ZOOM_MIN = 14.0
TR_ZOOM_MAX = 96.0
SC_RAIL_W = 192.0
SC_HSCROLL_H = 12.0
SC_VSCROLL_W = 10.0
SC_ZOOM_MIN = 28.0
SC_ZOOM_MAX = 120.0
SCORE_CLEF_OPTIONS: list[tuple[str, str]] = [
    ("auto", "Auto"),
    ("treble", "Treble"),
    ("bass", "Bass"),
    ("grand", "Grand"),
    ("percussion", "Perc"),
]
SCORE_DUR_OPTIONS: list[tuple[str, str]] = [
    ("4.0", "1/1"),
    ("2.0", "1/2"),
    ("1.0", "1/4"),
    ("0.5", "1/8"),
    ("0.25", "1/16"),
]
KEY_ROOT_OPTIONS: list[tuple[str, str]] = [
    ("C", "C"), ("C#", "C#"), ("D", "D"), ("Eb", "Eb"),
    ("E", "E"), ("F", "F"), ("F#", "F#"), ("G", "G"),
    ("Ab", "Ab"), ("A", "A"), ("Bb", "Bb"), ("B", "B"),
]

KEY_MODE_OPTIONS: list[tuple[str, str]] = [
    ("major", "Major"),
    ("minor", "Minor"),
    ("dorian", "Dorian"),
    ("lydian", "Lydian"),
    ("mixolydian", "Mixol."),
    ("phrygian", "Phryg."),
    ("locrian", "Locrian"),
]

SCORE_KEY_OPTIONS: list[tuple[str, str]] = [
    ("", "#key"),
    ("C major", "C maj"),
    ("G major", "G maj"),
    ("D major", "D maj"),
    ("A major", "A maj"),
    ("E major", "E maj"),
    ("F major", "F maj"),
    ("Bb major", "Bb maj"),
    ("Eb major", "Eb maj"),
    ("A minor", "A min"),
    ("E minor", "E min"),
    ("D minor", "D min"),
    ("B minor", "B min"),
    ("F# minor", "F# min"),
    ("C minor", "C min"),
    ("G minor", "G min"),
]
FX_MODULE_PARAMS: dict[str, list[tuple[str, str, str, float, float, float]]] = {
    # module_type -> [(param_key, short_label, unit_suffix, step, min_v, max_v), ...]
    "hpf": [("freq_hz", "Freq", "Hz", 15.0, 20.0, 400.0)],
    "eq3": [
        ("low_db", "Low", "dB", 1.0, -12.0, 12.0),
        ("mid_db", "Mid", "dB", 1.0, -12.0, 12.0),
        ("high_db", "High", "dB", 1.0, -12.0, 12.0),
    ],
    "comp": [
        ("threshold_db", "Thr", "dB", 2.0, -40.0, 0.0),
        ("ratio", "Ratio", ":1", 0.5, 1.0, 12.0),
        ("attack_ms", "Atk", "ms", 2.0, 1.0, 100.0),
        ("release_ms", "Rel", "ms", 20.0, 20.0, 500.0),
    ],
    "drive": [("amount", "Drive", "", 0.05, 0.0, 1.0)],
    "chorus": [
        ("wet", "Wet", "", 0.05, 0.0, 1.0),
        ("rate_hz", "Rate", "Hz", 0.2, 0.1, 6.0),
        ("depth_ms", "Depth", "ms", 1.0, 1.0, 20.0),
    ],
    "delay": [
        ("wet", "Wet", "", 0.05, 0.0, 1.0),
        ("time_ms", "Time", "ms", 25.0, 40.0, 1000.0),
        ("feedback", "Fdbk", "", 0.05, 0.0, 0.85),
    ],
    "room": [
        ("wet", "Wet", "", 0.05, 0.0, 1.0),
        ("decay_sec", "Decay", "s", 0.2, 0.3, 5.0),
    ],
    "limiter": [("ceiling_db", "Ceil", "dB", 0.5, -6.0, 0.0)],
}


def midi_name(pitch: int) -> str:
    pc = pitch % 12
    octv = (pitch // 12) - 1
    return f"{NOTE_NAMES[pc]}{octv}"


def parse_scale_pcs(key_str: str) -> set[int]:
    parts = key_str.strip().split()
    if not parts:
        return set(MAJOR_INTERVALS)
    tonic_str = (
        parts[0]
        .upper()
        .replace("DB", "C#")
        .replace("EB", "D#")
        .replace("GB", "F#")
        .replace("AB", "G#")
        .replace("BB", "A#")
    )
    try:
        tonic = NOTE_NAMES.index(tonic_str)
    except ValueError:
        return set(MAJOR_INTERVALS)
    mode = parts[1].lower() if len(parts) > 1 else "major"
    intervals = MINOR_INTERVALS if "min" in mode else MAJOR_INTERVALS
    return {(tonic + iv) % 12 for iv in intervals}


def _display_name(node: Node) -> str:
    if node.name:
        return node.name
    if node.label:
        return node.label
    if isinstance(node.payload, Mapping) and node.payload.get("name"):
        return str(node.payload["name"])
    return node.id


DAG_KIND_SORT_ORDER: dict[str, int] = {
    "phrase": 0,
    "score": 1,
    "voice": 2,
    "realization": 3,
    "track": 4,
    "mix_board": 5,
    "mix_channel": 6,
    "fx_chain": 7,
    "curve": 8,
    "text": 9,
    "decimal": 10,
}
_NAT_SPLIT_RE = re.compile(r"(\d+)")


def _natural_sort_key(text: str) -> tuple[tuple[int, Any], ...]:
    parts = _NAT_SPLIT_RE.split(text.casefold())
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts if p)


def sort_dag_nodes(nodes: Sequence[Node], mode: str = "name") -> list[Node]:
    """Order DAG nodes deterministically for canvas/outliner presentation."""
    if mode == "name":
        return sorted(nodes, key=lambda n: (_natural_sort_key(_display_name(n)), n.id))
    if mode == "kind_name":
        return sorted(
            nodes,
            key=lambda n: (
                DAG_KIND_SORT_ORDER.get(n.kind, 99),
                _natural_sort_key(_display_name(n)),
                n.id,
            ),
        )
    return list(nodes)


def _note_dur(nt: Mapping[str, Any]) -> float:
    return float(nt.get("dur_beats", nt.get("duration_beats", 0.5)))


def velocity_note_rgb(
    base_hex: int,
    velocity: int,
    *,
    selected: bool = False,
) -> tuple[int, int, int]:
    """Scale note fill brightness by MIDI velocity (`1..127`) while preserving hue.

    Blends softer notes (`vel < 96`) cleanly toward dark slate `(15, 23, 42)` and lifts
    strong accents (`vel > 105`) toward crisp highlight `(248, 250, 252)` so harmonic,
    modal, and counterpoint hues stay intact while rhythmic pulse and dynamics read immediately.
    """
    v_norm = max(1, min(127, int(velocity))) / 127.0
    lum = 0.22 + 0.98 * (v_norm ** 1.25)
    if selected:
        lum = min(1.26, lum + 0.12)
    r = (base_hex >> 16) & 0xFF
    g = (base_hex >> 8) & 0xFF
    b = base_hex & 0xFF
    if lum <= 1.0:
        sr, sg, sb = 15, 23, 42
        return (
            max(0, min(255, int(round(sr + (r - sr) * lum)))),
            max(0, min(255, int(round(sg + (g - sg) * lum)))),
            max(0, min(255, int(round(sb + (b - sb) * lum)))),
        )
    boost = min(0.30, (lum - 1.0) * 1.15)
    return (
        max(0, min(255, int(round(r + (248 - r) * boost)))),
        max(0, min(255, int(round(g + (250 - g) * boost)))),
        max(0, min(255, int(round(b + (252 - b) * boost)))),
    )


def velocity_border_rgb(
    bdr_hex: int,
    velocity: int,
    *,
    locked_bright: bool = False,
) -> tuple[int, int, int]:
    """Scale default note border luminance gently with velocity unless semantically locked."""
    r = (bdr_hex >> 16) & 0xFF
    g = (bdr_hex >> 8) & 0xFF
    b = bdr_hex & 0xFF
    if locked_bright:
        return (r, g, b)
    v_norm = max(1, min(127, int(velocity))) / 127.0
    lum = 0.42 + 0.58 * v_norm
    sr, sg, sb = 30, 41, 59
    return (
        max(0, min(255, int(round(sr + (r - sr) * lum)))),
        max(0, min(255, int(round(sg + (g - sg) * lum)))),
        max(0, min(255, int(round(sb + (b - sb) * lum)))),
    )


__all__ = [
    "AUTOMATION_PRESETS",
    "Any",
    "AudioEngine",
    "GM_DRUM_MAP",
    "_STEP_DRUM_ALIASES",
    "BLACK_PCS",
    "CommandBus",
    "CommandResult",
    "DAG_KIND_SORT_ORDER",
    "DEFAULT_STEM_MODEL_REF",
    "DEFAULT_VIEW_TOP_PITCH",
    "Decimal",
    "EngravedStaff",
    "ExternalSyncDiff",
    "FX_MODULE_DEFAULTS",
    "FX_MODULE_PARAMS",
    "FX_ROLE_PRESETS",
    "GESTURE_STYLES",
    "KEY_RAIL_W",
    "LAB_MAX_PITCH",
    "LAB_MIN_PITCH",
    "LAB_TRIM_EDGE_PX",
    "LAB_VISIBLE_PITCH_ROWS",
    "LiveAudioEngine",
    "MAJOR_INTERVALS",
    "MAX_PITCH",
    "MINOR_INTERVALS",
    "MIN_PITCH",
    "Mapping",
    "MotifBlockHit",
    "MotifBoardRenderResult",
    "NOTE_NAMES",
    "NOTE_SHELL_SPECS",
    "Node",
    "OUTLINER_W",
    "PR_HEADER_H",
    "PR_HSCROLL_H",
    "PR_RULER_H",
    "PR_VSCROLL_W",
    "PR_WHEEL_THRESHOLD",
    "PR_ZOOM_MAX",
    "PR_ZOOM_MIN",
    "Path",
    "RenderRequest",
    "SCALE_INTERVALS",
    "SCORE_CLEF_OPTIONS",
    "SCORE_DUR_OPTIONS",
    "KEY_ROOT_OPTIONS",
    "KEY_MODE_OPTIONS",
    "SCORE_KEY_OPTIONS",
    "SC_HSCROLL_H",
    "SC_RAIL_W",
    "SC_VSCROLL_W",
    "SC_ZOOM_MAX",
    "SC_ZOOM_MIN",
    "STEM_INSTRUMENTS",
    "Sequence",
    "StaffRenderOutput",
    "StudioApp",
    "StudioSessionRecorder",
    "TIME_SIG_PRESETS",
    "TempoMap",
    "TR_HEADER_H",
    "TR_HSCROLL_H",
    "TR_LANE_W",
    "TR_RULER_H",
    "TR_VSCROLL_W",
    "TR_ZOOM_MAX",
    "TR_ZOOM_MIN",
    "collect_fx_knob_curves",
    "ThreadPoolExecutor",
    "VALID_CLEFS",
    "VALID_NOTE_SHELL_TYPES",
    "VISIBLE_PITCH_ROWS",
    "VOICE_DESIGNER_PRESETS",
    "WasmCartridge",
    "WasmFxCartridge",
    "_display_name",
    "_import_gesso",
    "_natural_sort_key",
    "_note_dur",
    "align_lyrics_to_notes",
    "analyze_finnish_prosody",
    "apply_gain_and_pan",
    "beat_subdivision",
    "beats_per_bar",
    "cell_at_beat",
    "chord_presets_for_key",
    "compute_clip_repeat_counts",
    "compute_key_change_regions",
    "compute_phrase_mask_spans",
    "compute_staff_header_width",
    "compute_track_bar_grid",
    "count_progression_bars",
    "discover_cartridges",
    "discover_fx_cartridges",
    "draw_engraved_staff",
    "draw_motif_board",
    "engrave_phrase_to_measures",
    "ensure_stereo_f32",
    "evaluate_automation_samples",
    "find_note_shell",
    "forced_role_for_engine",
    "format_command",
    "format_progression_preview",
    "is_default_grid",
    "json",
    "list_ruler_badges",
    "list_voice_library",
    "math",
    "midi_name",
    "normalize_rhythm_grid",
    "note_shell_badges",
    "resolve_key_at_bar",
    "resolve_key_info_at_bar",
    "np",
    "os",
    "parse_key_signature",
    "parse_scale_pcs",
    "phrase_mask_is_allowed",
    "phrase_mask_max_dur",
    "phrase_mask_nearest_pitch",
    "phrase_notes_to_guide_notes",
    "process_fx_chain",
    "render_send_feed",
    "resolve_send_auto_segments",
    "send_auto_cache_sig",
    "queue",
    "random",
    "read_audio_file",
    "read_audio_peaks",
    "recommended_staff_height",
    "render_notes_to_guide",
    "resolve_grid_cells",
    "resolve_grid_lines",
    "resolve_stem_instrument",
    "slide_pitch_offset_st",
    "snap_beat_to_grid",
    "sort_dag_nodes",
    "steps_per_bar",
    "syllabify_text",
    "sys",
    "text_to_ipa",
    "threading",
    "time",
    "track_total_beats_from_grid",
    "velocity_border_rgb",
    "velocity_note_rgb",
]
